#!/usr/bin/env python3
"""Build a cross-episode consistency ledger from shotlists, keyframes and videos.

Aggregates check_continuity results for several episodes, records media facts
(dimensions, fps, duration, sha256), diffs production specs across episodes and
optionally checks final exports against the shotlist duration sum. Read-only:
the only writes are the JSON/Markdown outputs requested on the command line.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_continuity import Checker, find_video  # noqa: E402

ASPECT_DRIFT_WARN = 0.02
EXPORT_DURATION_WARN = 0.01
EXPORT_DURATION_BLOCK = 0.05

BASIS_LINES = [
    "## 口径",
    "",
    "| 数字 | 怎么量出来的 |",
    "|---|---|",
    "| 分镜合计 | shotlist `duration` 求和，是**声明值**，不是任何探针实测 |",
    "| 关键帧尺寸 / SHA256 | 直接读 canonical 原图（非接触表瓦片、非缩略图）；哈希是整文件 SHA256 |",
    "| 视频 fps / 尺寸 | ffprobe `stream=r_frame_rate`（基帧率，不是 avg_frame_rate） |",
    "| 视频时长 | ffprobe `format.duration`，容器时长 |",
    "| 视频帧数 | ffprobe `nb_frames`；该字段缺失时按 时长 × fps 换算，换算值不是实测计数 |",
    "| 字节数 | 文件在盘上的实际大小（未压容器，不含按需分块） |",
    "| 画幅 | width/height 比值取众数，保留 3 位 |",
    "| 成片时长偏差 | 绝对偏差 ÷ 分镜合计，**分母是声明值**；target 为 0 时按 0 处理，会静默放行 |",
    "",
    "凡引用渲染器计数须同时写「实例化面数/帧」与唯一几何量，二者可差一个数量级（X 批 48 实测 5.3M 对 70 万）。",
]


def norm_label(value) -> str:
    return f"ep{int(value):02d}"


def ratio_level(dev: float, warn: float, block: float) -> str:
    if dev > block:
        return "BLOCK"
    if dev > warn:
        return "WARN"
    return "PASS"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def image_facts(path: Path) -> dict:
    from PIL import Image
    with Image.open(path) as image:
        width, height = image.size
        mode = image.mode
    return {"width": width, "height": height, "mode": mode, "bytes": path.stat().st_size,
            "sha256": sha256_file(path)}


def _parse_fraction(value: str) -> float:
    if "/" in value:
        numerator, denominator = value.split("/", 1)
        return float(numerator) / float(denominator) if float(denominator) else 0.0
    return float(value)


def video_facts(path: Path) -> dict | None:
    command = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,nb_frames",
        "-show_entries", "format=duration",
        "-of", "json", str(path),
    ]
    try:
        result = subprocess.run(command, check=True, capture_output=True, timeout=60)
        payload = json.loads(result.stdout.decode("utf-8", errors="replace") or "{}")
    except (subprocess.SubprocessError, OSError, ValueError):
        return None
    streams = payload.get("streams") or [{}]
    stream = streams[0]
    duration = float((payload.get("format") or {}).get("duration") or 0)
    fps = _parse_fraction(str(stream.get("r_frame_rate") or "0/1"))
    frames = int(stream.get("nb_frames") or 0) or round(duration * fps)
    return {"width": int(stream.get("width") or 0), "height": int(stream.get("height") or 0),
            "fps": round(fps, 3), "frames": frames, "duration": round(duration, 3),
            "bytes": path.stat().st_size, "sha256": sha256_file(path)}


def episode_shots(shotlist: dict):
    for scene in shotlist.get("scenes") or []:
        for shot in scene.get("shots") or []:
            yield scene, shot


def state_matrix(episode_label: str, shotlist: dict) -> dict[str, dict[str, dict[str, list[str]]]]:
    """character -> var -> value -> [episode/shot] declarations."""
    matrix: dict[str, dict[str, dict[str, list[str]]]] = {}
    for scene, shot in episode_shots(shotlist):
        merged = Checker.effective_state(scene.get("state_defaults") or {}, shot)
        ref = f"{episode_label}/{shot.get('id') or '<missing>'}"
        for char, values in merged.items():
            for var, value in (values or {}).items():
                matrix.setdefault(char, {}).setdefault(var, {}).setdefault(str(value), []).append(ref)
    return matrix


def check_episode(project: Path, episode_arg: str, contracts_path: Path) -> dict:
    shotlist_path = project / "shotlist" / f"{episode_arg}.yaml"
    raw = yaml.safe_load(shotlist_path.read_text(encoding="utf-8"))
    strict = int((raw or {}).get("episode") or 1) >= 2
    checker = Checker(project, shotlist_path, contracts_path, strict=strict, check_files=False)
    report = checker.run()
    shotlist = checker.shotlist
    label = norm_label(shotlist.get("episode"))
    shots = []
    aspects = []
    durations_total = 0.0
    for scene, shot in episode_shots(shotlist):
        shot_id = shot.get("id") or "<missing>"
        status = shot.get("status") or ""
        target_duration = float(shot.get("duration") or 0)
        durations_total += target_duration
        checks = []
        row = {"id": shot_id, "scene": scene.get("scene"), "status": status,
               "duration_target": target_duration, "keyframe": None, "video": None,
               "checks": checks}
        keyframe_rel = shot.get("keyframe")
        if keyframe_rel:
            path = (project / keyframe_rel).resolve()
            if path.exists():
                try:
                    facts = image_facts(path)
                    row["keyframe"] = {"path": keyframe_rel, **facts}
                    aspects.append(facts["width"] / facts["height"])
                    checks.append({"metric": "keyframe", "level": "PASS",
                                   "detail": f"{facts['width']}x{facts['height']} {facts['bytes']}B"})
                except OSError as exc:
                    checks.append({"metric": "keyframe", "level": "BLOCK",
                                   "detail": f"无法读取 {keyframe_rel}: {exc}"})
            elif status == "todo":
                checks.append({"metric": "keyframe", "level": "SKIP", "detail": "todo，尚未生产"})
            else:
                checks.append({"metric": "keyframe", "level": "BLOCK",
                               "detail": f"status={status} 但文件缺失 {keyframe_rel}"})
        else:
            checks.append({"metric": "keyframe", "level": "WARN", "detail": "未声明 keyframe"})
        if shot.get("video"):
            video = find_video(project, shotlist.get("episode", 0), shot_id, None)
            if video is None:
                if status == "todo":
                    checks.append({"metric": "video", "level": "SKIP", "detail": "todo，尚未生产"})
                else:
                    checks.append({"metric": "video", "level": "BLOCK", "detail": "status 已生产但缺视频"})
            else:
                facts = video_facts(video)
                if facts is None:
                    checks.append({"metric": "video", "level": "BLOCK",
                                   "detail": f"ffprobe 无法解码 {video.name}"})
                else:
                    row["video"] = {"path": video.name, **facts}
                    if target_duration > 0 and facts["duration"] + 0.05 < target_duration:
                        checks.append({"metric": "video.coverage", "level": "BLOCK",
                                       "detail": f"{facts['duration']}s 不足以覆盖目标 {target_duration:.2f}s"})
                    elif target_duration > 0:
                        slack = facts["duration"] - target_duration
                        checks.append({"metric": "video.coverage", "level": "PASS",
                                       "detail": f"{facts['duration']}s ≥ 目标 {target_duration:.2f}s（余 {slack:.2f}s，剪辑内裁切）"})
                    checks.append({"metric": "video.fps", "level": "PASS", "detail": f"{facts['fps']}fps {facts['frames']}帧"})
        shots.append(row)
    return {
        "episode": shotlist.get("episode"),
        "label": label,
        "strict": strict,
        "shotlist": str(shotlist_path),
        "duration_sum": round(durations_total, 3),
        "aspects": aspects,
        "shots": shots,
        "errors": report.errors,
        "warnings": report.warnings,
        "state_matrix": state_matrix(label, shotlist),
    }


def modal(values: list[float], digits: int = 3) -> float | None:
    if not values:
        return None
    counts = Counter(round(value, digits) for value in values)
    return counts.most_common(1)[0][0]


def apply_cross_episode(episodes: list[dict]) -> dict:
    series_aspect = modal([aspect for ep in episodes for aspect in ep["aspects"]])
    series_fps = modal([shot["video"]["fps"] for ep in episodes
                        for shot in ep["shots"] if shot.get("video")])
    cross = {"series_aspect": series_aspect, "series_fps": series_fps, "findings": []}
    for ep in episodes:
        ep_aspect = modal(ep["aspects"])
        if ep_aspect and series_aspect and abs(ep_aspect - series_aspect) > ASPECT_DRIFT_WARN:
            cross["findings"].append({"level": "WARN", "where": ep["label"],
                                      "metric": "aspect",
                                      "detail": f"{ep_aspect:.3f} 偏离全系列 {series_aspect:.3f}"})
        for shot in ep["shots"]:
            facts = shot.get("keyframe")
            if facts and ep_aspect and abs(facts["width"] / facts["height"] - ep_aspect) > ASPECT_DRIFT_WARN:
                cross["findings"].append({"level": "WARN", "where": f"{ep['label']}/{shot['id']}",
                                          "metric": "aspect",
                                          "detail": f"{facts['width']}x{facts['height']} 偏离本集 {ep_aspect:.3f}"})
            video = shot.get("video")
            if video and series_fps and abs(video["fps"] - series_fps) > 0.01:
                shot["checks"].append({"metric": "video.fps_drift", "level": "WARN",
                                       "detail": f"{video['fps']}fps vs 全系列 {series_fps}fps"})
    merged: dict[str, dict[str, dict[str, dict[str, list[str]]]]] = {}
    for ep in episodes:
        for char, vars_ in ep["state_matrix"].items():
            for var, values in vars_.items():
                for value, refs in values.items():
                    target = merged.setdefault(char, {}).setdefault(var, {}).setdefault(value, [])
                    target.extend(refs)
    cross["state_matrix"] = merged
    return cross


def check_exports(project: Path, exports: list[str], episodes: list[dict]) -> list[dict]:
    by_label = {ep["label"]: ep for ep in episodes}
    findings = []
    for item in exports:
        if "=" not in item:
            raise ValueError(f"--export 需要 epNN=路径 格式: {item}")
        label, rel = item.split("=", 1)
        path = (project / rel).resolve()
        episode = by_label.get(label)
        if episode is None:
            findings.append({"level": "WARN", "where": label, "metric": "export",
                             "detail": "该集不在本次 --episodes 内，未核对时长"})
            continue
        if not path.exists():
            findings.append({"level": "BLOCK", "where": rel, "metric": "export",
                            "detail": "成片文件不存在"})
            continue
        facts = video_facts(path)
        if facts is None:
            findings.append({"level": "BLOCK", "where": rel, "metric": "export",
                            "detail": "ffprobe 无法解码"})
            continue
        target = episode["duration_sum"]
        dev = abs(facts["duration"] - target) / target if target else 0.0
        findings.append({"level": ratio_level(dev, EXPORT_DURATION_WARN, EXPORT_DURATION_BLOCK),
                         "where": rel, "metric": "export.duration",
                         "detail": f"{facts['duration']}s vs 分镜合计 {target:.3f}s（{dev:.2%}）",
                         "facts": facts})
    return findings


def render_markdown(ledger: dict) -> str:
    lines = [f"# 跨集一致性台账 {ledger['generated_at']}", ""]
    lines.append("| 集 | 镜头数 | 分镜合计 | BLOCK | WARN | 契约 error/warning |")
    lines.append("|---|---|---|---|---|---|")
    for ep in ledger["episodes"]:
        contract_cell = f"{len(ep['errors'])}/{len(ep['warnings'])}" if ep["strict"] else "跳过(legacy)"
        lines.append(f"| {ep['label']} | {len(ep['shots'])} | {ep['duration_sum']}s | "
                     f"{ep['block']} | {ep['warn']} | {contract_cell} |")
    lines.append("")
    lines.extend(BASIS_LINES)
    lines.append("")
    cross = ledger["cross_episode"]
    lines.append(f"全系列画幅：{cross['series_aspect']}；视频 fps：{cross['series_fps']}")
    lines.append("")
    for finding in cross["findings"] + ledger["exports"]:
        lines.append(f"- {finding['level']} {finding['where']} {finding['metric']}：{finding['detail']}")
    if cross["findings"] or ledger["exports"]:
        lines.append("")
    for name, var in [("视频覆盖", "video.coverage"), ("关键帧", "keyframe"), ("视频", "video")]:
        rows = [(ep["label"], shot["id"], check["level"], check["detail"])
                for ep in ledger["episodes"] for shot in ep["shots"]
                for check in shot["checks"] if check["metric"] == var and check["level"] not in ("PASS", "SKIP")]
        if not rows:
            continue
        lines.append(f"## {name}异常")
        lines.append("")
        lines.append("| 集 | 镜头 | 级别 | 说明 |")
        lines.append("|---|---|---|---|")
        for row in rows:
            lines.append("| " + " | ".join(str(bit) for bit in row) + " |")
        lines.append("")
    matrix = cross["state_matrix"]
    if matrix:
        lines.append("## 角色状态跨集矩阵")
        lines.append("")
        lines.append("| 角色 | 状态变量 | 取值 | 出现集/镜 |")
        lines.append("|---|---|---|---|")
        for char, vars_ in matrix.items():
            for var, values in vars_.items():
                for value, refs in values.items():
                    shown = ", ".join(refs[:4]) + ("…" if len(refs) > 4 else "")
                    lines.append(f"| {char} | {var} | {value} | {shown} |")
        lines.append("")
    if ledger["errors"]:
        lines.append("## 契约 error")
        lines.append("")
        for line in ledger["errors"]:
            lines.append(f"- {line}")
    return "\n".join(lines) + "\n"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="生成跨集一致性台账（只读聚合）")
    parser.add_argument("--project", required=True, help="项目根目录（含 shotlist/ 与 01_series/continuity/）")
    parser.add_argument("--episodes", required=True,
                        help="逗号分隔的集，如 1,2 或 ep01,ep02")
    parser.add_argument("--contracts", help="显式指定契约文件，默认 <project>/01_series/continuity/contracts.yaml")
    parser.add_argument("--export", action="append", default=[],
                        help="成片时长闭合核对，epNN=相对路径，可重复")
    parser.add_argument("--json", help="台账 JSON 输出路径，默认 <project>/09_logs/consistency_ledger.json")
    parser.add_argument("--md", help="台账 Markdown 输出路径，默认与 JSON 同目录同名 .md")
    parser.add_argument("--no-case", action="store_true", help="跳过各集 check_continuity 契约检查，只做媒体台账")
    args = parser.parse_args()

    project = Path(args.project).expanduser().resolve()
    contracts_path = Path(args.contracts).expanduser().resolve() if args.contracts else project / "01_series" / "continuity" / "contracts.yaml"
    episodes = []
    for raw in args.episodes.split(","):
        label = raw.strip()
        if not label:
            continue
        if label.isdigit() or (label.lower().startswith("ep") and label[2:].isdigit()):
            episodes.append(f"ep{int(label.lower().lstrip('ep')):02d}")
        else:
            print(f"配置错误: 无法解析集标识 {raw!r}", file=sys.stderr)
            return 2
    if not episodes:
        print("配置错误: --episodes 为空", file=sys.stderr)
        return 2

    ledger = {"schema": "short-drama-consistency-ledger-v1",
              "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "project": str(project), "contracts": str(contracts_path),
              "episodes": [], "cross_episode": {}, "exports": [], "errors": []}
    try:
        for label in episodes:
            ledger["episodes"].append(check_episode(project, label, contracts_path))
    except (FileNotFoundError, ValueError) as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2

    ledger["cross_episode"] = apply_cross_episode(ledger["episodes"])
    try:
        ledger["exports"] = check_exports(project, args.export, ledger["episodes"])
    except ValueError as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2
    for ep in ledger["episodes"]:
        if not args.no_case and ep["strict"]:
            ledger["errors"].extend(ep["errors"])
    for ep in ledger["episodes"]:
        ep["block"] = sum(1 for shot in ep["shots"] for check in shot["checks"] if check["level"] == "BLOCK")
        ep["warn"] = sum(1 for shot in ep["shots"] for check in shot["checks"] if check["level"] == "WARN")

    json_path = Path(args.json).expanduser().resolve() if args.json else project / "09_logs" / "consistency_ledger.json"
    md_path = Path(args.md).expanduser().resolve() if args.md else json_path.with_suffix(".md")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=1), encoding="utf-8")
    md_path.write_text(render_markdown(ledger), encoding="utf-8")

    export_blocks = [item for item in ledger["exports"] if item["level"] == "BLOCK"]
    blocks = sum(ep["block"] for ep in ledger["episodes"]) + len(export_blocks)
    warns = sum(ep["warn"] for ep in ledger["episodes"]) + len(ledger["exports"]) - len(export_blocks)
    print(f"台账: {len(ledger['episodes'])} 集 / {sum(len(ep['shots']) for ep in ledger['episodes'])} 镜 / "
          f"{blocks} BLOCK / {warns} WARN / 契约 error {len(ledger['errors'])}")
    print(f"[json] {json_path}")
    print(f"[md] {md_path}")
    return 1 if blocks or ledger["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())