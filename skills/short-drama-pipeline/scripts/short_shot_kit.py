#!/usr/bin/env python3
"""Short-shot factory kit: manifest, handoff, text layers, visual QC, pacing.

An episode is generated shot by shot, so every defect is either a contract
problem (state/anchor/duration), a handoff problem (tail frame, end state,
cross-episode asset drift), a text problem (readable text baked by the model)
or a pacing problem (static shots held too long). Each subcommand measures one
of those and writes the report named on the command line.

Read-only against production files except for explicit outputs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import wave
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_continuity import Checker, as_list, find_video  # noqa: E402

SCHEMA_MANIFEST = "short-shot-manifest-v1"
SCHEMA_HANDOFF = "short-shot-handoff-v1"
SCHEMA_TEXT = "short-shot-text-v1"
SCHEMA_QC = "short-shot-qc-v1"
SCHEMA_PACE = "short-shot-pace-v1"
MOTION_WORDS = ("推近", "横移", "跟拍", "俯拍", "pan", "push", "track", "tilt", "dolly", "handheld")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(f"{path} 不是 YAML 映射")
    return data


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(command: list[str], **kwargs) -> None:
    subprocess.run(command, check=True, **kwargs)


def probe_duration(path: Path) -> float | None:
    command = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)]
    try:
        result = subprocess.run(command, check=True, capture_output=True, timeout=60)
        return round(float(json.loads(result.stdout.decode("utf-8", errors="replace"))["format"]["duration"]), 3)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError):
        return None


class AudioError(RuntimeError):
    pass


def wav_stats(path: Path, loud: float = 0.05, window_ms: int = 50) -> dict:
    """RMS, peak and loud windows of a PCM WAV, read through `wave`.

    F45: ffmpeg writes a LIST/INFO chunk before `data`, so `read_bytes()[44:]` parses the comment block as
    samples and inflates RMS about 55x (measured 2026-12-06 on 09_logs/_s018_qc/metrics.json: 0.18238
    reported for a track whose true RMS is 0.00333). `wave` skips the chunk, so the header layout stops
    mattering. A file that is not parsable WAV raises instead of reporting silence.
    """
    from array import array

    try:
        with wave.open(str(path), "rb") as handle:
            rate, width, channels, count = (handle.getframerate(), handle.getsampwidth(),
                                            handle.getnchannels(), handle.getnframes())
            raw = handle.readframes(count)
    except (wave.Error, EOFError) as exc:
        raise AudioError(f"{path}: 不是可解析的 WAV（{exc}）") from exc
    if width != 2:
        raise AudioError(f"{path}: 只支持 16-bit PCM，这是 {width * 8}-bit")
    samples = array("h")
    samples.frombytes(raw[: (len(raw) // 2) * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    if not len(samples):
        raise AudioError(f"{path}: data 段为空")
    scale = 32768.0
    rms = (sum(v * v for v in samples) / len(samples)) ** 0.5 / scale
    peak = max(abs(min(samples)), abs(max(samples))) / scale
    step = max(1, int(rate * window_ms / 1000) * channels)
    segments, open_at = [], None
    for start in range(0, len(samples), step):
        block = samples[start:start + step]
        value = (sum(v * v for v in block) / len(block)) ** 0.5 / scale
        if value >= loud and open_at is None:
            open_at = start / channels / rate
        elif value < loud and open_at is not None:
            segments.append([round(open_at, 2), round(start / channels / rate, 2)])
            open_at = None
    if open_at is not None:
        segments.append([round(open_at, 2), round(len(samples) / channels / rate, 2)])
    return {"file": str(path), "rate": rate, "channels": channels,
            "duration_s": round(len(samples) / channels / rate, 3), "rms": round(rms, 5),
            "peak": round(peak, 5), "loud_threshold": loud, "loud_segments": segments}


def format_audio_row(row: dict) -> str:
    """One QC line, naming the decode format the numbers came from.

    F46: rms and peak belong to a sample rate and channel count. The same mp4 measured as 16 kHz mono
    downmix and as a native 32 kHz stereo decode gives s004 peak 0.66818 vs 0.87384, so a figure without
    its口径 is not comparable to a previous run.
    """
    if "error" in row:
        return f"{row.get('shot', '?')}: ERROR {row['error']}"
    return (f"{row['shot']}: rms={row['rms']:.5f} peak={row['peak']:.5f} {row['duration_s']}s "
            f"{row['rate']}Hz/{row['channels']}ch loud={row['loud_segments'] or 'none'}")


def cmd_audio(args) -> int:
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    rows = []
    for sid in sorted(manifest):
        if args.only and sid not in {x.strip() for x in args.only.split(",")}:
            continue
        video = Path(manifest[sid].get("video") or "")
        if not video.exists():
            rows.append({"shot": sid, "error": f"成片缺失 {video}"})
            continue
        out = Path(args.wav_dir) / f"{sid}_audio.wav" if args.wav_dir else video.with_suffix(".wav")
        out.parent.mkdir(parents=True, exist_ok=True)
        run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", str(video), "-vn",
             "-acodec", "pcm_s16le", str(out)])
        row = wav_stats(out, loud=args.loud)
        row["shot"] = sid
        row["video"] = str(video)
        rows.append(row)
        print(format_audio_row(row))
    report = {"schema": SCHEMA_QC, "tool": "wav_stats",
              "decode": "ffmpeg -vn -acodec pcm_s16le, native rate/channels (no -ar, no -ac)",
              "rows": rows}
    if args.out:
        write_json(Path(args.out), report)
        print(f"report -> {args.out}")
    return 0


def state_diff(before: dict, after: dict) -> dict:
    diffs: dict[str, dict] = {}
    for char in sorted(set(before) | set(after)):
        left = before.get(char) or {}
        right = after.get(char) or {}
        for key in sorted(set(left) | set(right)):
            if left.get(key) != right.get(key):
                diffs.setdefault(char, {})[key] = [left.get(key), right.get(key)]
    return diffs


# --------------------------------------------------------------------------
# manifest


def compile_manifest(project: Path, episode: int, shotlist_path: Path, contracts_path: Path,
                     strict: bool, video_dir: Path | None = None) -> dict:
    checker = Checker(project, shotlist_path, contracts_path, strict, True)
    report = checker.run()
    shots = []
    cursor = 0.0
    previous_state: dict = {}
    for scene in checker.shotlist.get("scenes") or []:
        defaults = scene.get("state_defaults") or {}
        for shot in scene.get("shots") or []:
            sid = shot.get("id") or "<missing>"
            duration = float(shot.get("duration") or 0)
            state = checker.effective_state(defaults, shot)
            transition = shot.get("transition") or {}
            video_path = find_video(project, episode, sid, video_dir)
            shots.append({
                "id": sid,
                "scene": scene.get("scene"),
                "location": scene.get("location"),
                "start": round(cursor, 3),
                "end": round(cursor + duration, 3),
                "duration": duration,
                "shot_type": shot.get("shot_type"),
                "camera": shot.get("camera"),
                "keyframe": shot.get("keyframe"),
                "last_frame": shot.get("last_frame"),
                "video": bool(shot.get("video")),
                "video_file": str(video_path) if video_path else None,
                "seed": shot.get("seed"),
                "state_in": previous_state,
                "state_out": state,
                "state_declared": bool(shot.get("state")),
                "state_delta": state_diff(previous_state, state),
                "transition": transition.get("type"),
                "motivated_by": transition.get("motivated_by"),
                "chain_from": transition.get("chain_from") or shot.get("chain_from"),
                "props": shot.get("props") or {},
                "refs": as_list(shot.get("refs")),
                "acceptance": as_list(shot.get("acceptance")),
                "dialogue": shot.get("dialogue") or "",
            })
            previous_state = state
            cursor += duration

    total = round(cursor, 3)
    target = checker.shotlist.get("duration_target")
    if target is not None and abs(total - float(target)) > 1e-6:
        report.error(f"ep{episode}", f"累计时长 {total:.3f}s 与 duration_target {float(target):.3f}s 不闭合")

    assets = asset_report(project, checker.contracts, shots, report)
    return {
        "schema": SCHEMA_MANIFEST,
        "episode": episode,
        "generated_at": now(),
        "project": str(project),
        "shotlist": {"path": str(shotlist_path), "sha256": sha256_file(shotlist_path)},
        "contracts": {"path": str(contracts_path), "sha256": sha256_file(contracts_path)},
        "total_duration": total,
        "duration_target": target,
        "shot_count": len(shots),
        "video_shot_count": sum(1 for s in shots if s["video"]),
        "first_state": shots[0]["state_out"] if shots else {},
        "end_state": shots[-1]["state_out"] if shots else {},
        "asset_locks": assets,
        "errors": report.errors,
        "warnings": report.warnings,
        "shots": shots,
    }


def asset_report(project: Path, contracts: dict, shots: list[dict], report) -> dict:
    locks = contracts.get("asset_locks") or {}
    resolved: dict[str, dict] = {}
    for name, lock in locks.items():
        path = (project / str(lock.get("path") or "")).resolve()
        entry = {"path": str(path), "exists": path.exists(), "sha256": None, "declared_sha256": lock.get("sha256")}
        if path.exists():
            entry["sha256"] = sha256_file(path)
            if lock.get("sha256") and entry["sha256"] != lock["sha256"]:
                report.error(f"asset_locks/{name}", "文件哈希与契约不符（资产被替换或契约过期）")
        else:
            report.error(f"asset_locks/{name}", f"锁定资产不存在: {lock.get('path')}")
        for shot in shots:
            if str((shot.get("props") or {}).get(name, "")).lower() != "present":
                continue
            if lock.get("path") and lock["path"] not in shot["refs"]:
                report.warn(shot["id"], f"使用道具 {name} 但 refs 未引用锁定资产 {lock['path']}")
        resolved[name] = entry
    return resolved


def compare_previous(previous: dict, current: dict, report) -> None:
    prev_episode = previous.get("episode")
    if prev_episode != current["episode"] - 1:
        report.warn(f"ep{current['episode']}", f"上一集清单是 ep{prev_episode}，与 ep{current['episode'] - 1} 不相邻")
    end_state = previous.get("end_state") or {}
    first = (current.get("shots") or [{}])[0]
    if not end_state:
        report.warn(f"ep{prev_episode}", "上一集没有显式 state，无法校验跨集状态继承（补录 state 后重跑）")
    else:
        diff = state_diff(end_state, first.get("state_out") or {})
        if diff:
            transition = first.get("transition")
            if transition == "time_jump" and first.get("motivated_by"):
                report.warn(f"ep{current['episode']}/{first.get('id')}",
                            f"跨集状态跳变已由 time_jump 说明: {json.dumps(diff, ensure_ascii=False)}")
            else:
                report.error(f"ep{current['episode']}/{first.get('id')}",
                             f"跨集状态不继承且不是 time_jump: {json.dumps(diff, ensure_ascii=False)}")
    prev_assets = previous.get("asset_locks") or {}
    for name, entry in (current.get("asset_locks") or {}).items():
        old = (prev_assets.get(name) or {}).get("sha256")
        if old and entry.get("sha256") and old != entry["sha256"]:
            report.error(f"asset_locks/{name}", f"跨集资产漂移: ep{prev_episode}={old[:12]}… ep{current['episode']}={entry['sha256'][:12]}…")


def cmd_manifest(args) -> int:
    project = Path(args.project).expanduser().resolve()
    shotlist = Path(args.shotlist).expanduser().resolve() if args.shotlist else project / "shotlist" / f"ep{args.episode:02d}.yaml"
    contracts = Path(args.contracts).expanduser().resolve() if args.contracts else project / "01_series" / "continuity" / "contracts.yaml"
    out = Path(args.out).expanduser().resolve() if args.out else project / "09_logs" / f"short_shot_manifest_ep{args.episode:02d}.json"
    try:
        manifest = compile_manifest(project, args.episode, shotlist, contracts, args.strict,
                                    Path(args.video_dir).expanduser().resolve() if args.video_dir else None)
    except (FileNotFoundError, ValueError) as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2

    if args.prev:
        previous = json.loads(Path(args.prev).expanduser().resolve().read_text(encoding="utf-8"))
        class _Report:
            errors: list[str] = []
            warnings: list[str] = []
            def error(self, where, message): self.errors.append(f"{where}: {message}")
            def warn(self, where, message): self.warnings.append(f"{where}: {message}")
        report = _Report()
        compare_previous(previous, manifest, report)
        manifest["errors"].extend(report.errors)
        manifest["warnings"].extend(report.warnings)

    write_json(out, manifest)
    print(f"EP{args.episode}: {manifest['shot_count']} 镜（视频 {manifest['video_shot_count']}）"
          f" {manifest['total_duration']:.2f}s -> {out}")
    print(f"  state_declared={sum(1 for s in manifest['shots'] if s['state_declared'])}/{manifest['shot_count']}"
          f" chain={sum(1 for s in manifest['shots'] if s['chain_from'])}"
          f" asset_locks={len(manifest['asset_locks'])}")
    for line in manifest["errors"]:
        print(f"  ERROR   {line}")
    for line in manifest["warnings"]:
        print(f"  WARNING {line}")
    return 1 if manifest["errors"] else 0


# --------------------------------------------------------------------------
# handoff


def find_export(project: Path, episode: int) -> Path | None:
    exports = sorted((project / "07_exports").glob(f"ep{episode:02d}_v*.mp4"),
                     key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    for path in exports:
        if not path.stem.endswith("_ai"):
            return path
    return None


def existing_manifest(args, episode: int, project: Path, strict: bool) -> dict:
    if args.manifest:
        return json.loads(Path(args.manifest).expanduser().resolve().read_text(encoding="utf-8"))
    shotlist = project / "shotlist" / f"ep{episode:02d}.yaml"
    contracts = project / "01_series" / "continuity" / "contracts.yaml"
    return compile_manifest(project, episode, shotlist, contracts, strict)


def cmd_handoff(args) -> int:
    project = Path(args.project).expanduser().resolve()
    source = Path(args.from_export).expanduser().resolve() if args.from_export else find_export(project, args.from_episode)
    if source is None or not source.exists():
        print(f"找不到 ep{args.from_episode} 成片；用 --from-export 指定", file=sys.stderr)
        return 2
    manifest = existing_manifest(args, args.from_episode, project, args.strict)
    handoff_dir = project / "01_series" / "continuity" / "handoff"
    handoff_dir.mkdir(parents=True, exist_ok=True)
    tail = handoff_dir / f"ep{args.from_episode:02d}_tail.png"
    run(["ffmpeg", "-y", "-loglevel", "error", "-sseof", "-0.1", "-i", str(source),
         "-frames:v", "1", str(tail)])

    end_state = manifest.get("end_state") or {}
    last_shot = (manifest.get("shots") or [{}])[-1]
    record = {
        "schema": SCHEMA_HANDOFF,
        "generated_at": now(),
        "from_episode": args.from_episode,
        "tail_frame": str(tail),
        "tail_sha256": sha256_file(tail),
        "source": {"path": str(source), "duration": probe_duration(source), "sha256": sha256_file(source)},
        "last_shot": last_shot.get("id"),
        "end_state": end_state,
        "asset_locks": manifest.get("asset_locks") or {},
        "warnings": [],
        "errors": [],
    }
    if not end_state:
        record["warnings"].append("上一集没有显式 state；尾帧只能作为画面参考，不能机检状态继承")

    if args.to_episode:
        next_manifest = existing_manifest(args, args.to_episode, project, args.strict) if not args.next_manifest else \
            json.loads(Path(args.next_manifest).expanduser().resolve().read_text(encoding="utf-8"))
        first = (next_manifest.get("shots") or [{}])[0]
        if end_state:
            diff = state_diff(end_state, first.get("state_out") or {})
            if diff:
                if first.get("transition") == "time_jump" and first.get("motivated_by"):
                    record["warnings"].append(f"跨集状态跳变由 time_jump 说明: {json.dumps(diff, ensure_ascii=False)}")
                else:
                    record["errors"].append(f"ep{args.to_episode}/{first.get('id')} 初始状态不继承: {json.dumps(diff, ensure_ascii=False)}")
        for name, entry in (record["asset_locks"] or {}).items():
            other = (next_manifest.get("asset_locks") or {}).get(name) or {}
            if entry.get("sha256") and other.get("sha256") and entry["sha256"] != other["sha256"]:
                record["errors"].append(f"asset_locks/{name} 跨集漂移")
        record["to_episode"] = args.to_episode
        record["next_first_shot"] = first.get("id")
        declared = Path(first.get("last_frame") or "")
        if first.get("last_frame"):
            record["warnings"].append(f"下一集首镜声明了 last_frame={first['last_frame']}；接力应以本集尾帧为源")

    out = Path(args.out).expanduser().resolve() if args.out else handoff_dir / f"ep{args.from_episode:02d}_handoff.json"
    write_json(out, record)
    print(f"尾帧 {tail}  sha256={record['tail_sha256'][:12]}…  来源 {source.name}")
    for line in record["errors"]:
        print(f"  ERROR   {line}")
    for line in record["warnings"]:
        print(f"  WARNING {line}")
    return 1 if record["errors"] else 0


# --------------------------------------------------------------------------
# text layers


def resolve_layers(spec: dict, timeline: dict, spec_dir: Path) -> list[dict]:
    starts = {shot["id"]: float(shot["start"]) for shot in timeline.get("shots") or []}
    resolved = []
    for index, layer in enumerate(spec.get("layers") or []):
        shot = layer.get("shot")
        if shot not in starts:
            raise SystemExit(f"layers[{index}] 镜头 {shot!r} 不在时间轴")
        image = Path(layer.get("image") or "")
        if not image.is_absolute():
            image = (spec_dir / image).resolve()
        if not image.exists():
            raise SystemExit(f"layers[{index}] 图片不存在: {image}")
        quad = layer.get("quad")
        if not quad or len(quad) != 4:
            raise SystemExit(f"layers[{index}] quad 必须是四个角点")
        start = float(layer.get("start", 0.0))
        end = float(layer.get("end", 0.0))
        if end <= start:
            raise SystemExit(f"layers[{index}] end 必须大于 start")
        base = starts[shot]
        resolved.append({
            "shot": shot,
            "image": image,
            "quad": [[float(x), float(y)] for x, y in quad],
            "start": round(base + start, 3),
            "end": round(base + end, 3),
            "opacity": float(layer.get("opacity", 1.0)),
        })
    return resolved


def warp_layer(image_path: Path, quad: list[list[float]], size: tuple[int, int], opacity: float):
    import cv2
    import numpy as np
    width, height = size
    ss = 2
    patch = cv2.imread(str(image_path), cv2.IMREAD_UNCHANGED)
    if patch is None:
        raise SystemExit(f"无法读取图层: {image_path}")
    if patch.shape[2] == 3:
        patch = cv2.cvtColor(patch, cv2.COLOR_BGR2BGRA)
    source = np.float32([[0, 0], [patch.shape[1], 0], [patch.shape[1], patch.shape[0]], [0, patch.shape[0]]])
    target = np.float32([(x * ss, y * ss) for x, y in quad])
    matrix = cv2.getPerspectiveTransform(source, target)
    big = cv2.warpPerspective(patch, matrix, (width * ss, height * ss), flags=cv2.INTER_LANCZOS4)
    warped = cv2.resize(big, (width, height), interpolation=cv2.INTER_AREA)
    warped[:, :, 3] = (warped[:, :, 3].astype(np.float32) * max(0.0, min(1.0, opacity))).astype(np.uint8)
    return warped


def cmd_text(args) -> int:
    project = Path(args.project).expanduser().resolve()
    timeline_path = Path(args.timeline).expanduser().resolve()
    spec_path = Path(args.layers).expanduser().resolve()
    base = Path(args.base).expanduser().resolve()
    out = Path(args.out).expanduser().resolve()
    if not base.exists():
        print(f"缺少底片: {base}", file=sys.stderr)
        return 2
    timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
    spec = load_yaml(spec_path)
    layers = resolve_layers(spec, timeline, spec_path.parent)
    if not layers:
        print("layers 为空", file=sys.stderr)
        return 2
    duration = probe_duration(base)
    if duration is None:
        print(f"无法读取底片时长: {base}", file=sys.stderr)
        return 2
    fps = int(timeline.get("fps") or 24)
    width, height = int(timeline.get("width") or 768), int(timeline.get("height") or 1344)
    work = Path(args.work).expanduser().resolve() if args.work else project / "06_edit" / f"ep{args.episode:02d}_text"
    work.mkdir(parents=True, exist_ok=True)

    pngs = []
    for index, layer in enumerate(layers):
        png = work / f"layer_{index:02d}.png"
        cv2_image = warp_layer(layer["image"], layer["quad"], (width, height), layer["opacity"])
        import cv2
        cv2.imwrite(str(png), cv2_image)
        layer["png"] = png
        pngs.append(png)

    command = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(base)]
    for png in pngs:
        command += ["-loop", "1", "-framerate", str(fps), "-i", str(png)]
    filters, last = [], "0:v"
    for index, layer in enumerate(layers, start=1):
        filters.append(f"[{index}:v]format=rgba[l{index}]")
        filters.append(
            f"[{last}][l{index}]overlay=0:0:format=auto:"
            f"enable='between(t,{layer['start']:.3f},{layer['end']:.3f})'[v{index}]")
        last = f"v{index}"
    command += [
        "-filter_complex", ";".join(filters), "-map", f"[{last}]", "-map", "0:a?",
        "-t", f"{duration:.3f}",
        "-c:v", "libx264", "-crf", str(args.crf), "-preset", "slow", "-pix_fmt", "yuv420p",
        "-c:a", "copy", "-movflags", "+faststart", str(out),
    ]
    if args.dry_run:
        print(" ".join(command))
        return 0
    run(command)
    written = probe_duration(out)
    if written is None or abs(written - duration) > 0.2:
        print(f"输出时长 {written} 与底片 {duration}s 不符（-loop 图片输入没有截断？）", file=sys.stderr)
        return 1
    payload = {
        "schema": SCHEMA_TEXT,
        "generated_at": now(),
        "base": str(base),
        "out": str(out),
        "timeline": str(timeline_path),
        "layers": [{k: (str(v) if isinstance(v, Path) else v) for k, v in layer.items()} for layer in layers],
        "duration": probe_duration(out),
        "sha256": sha256_file(out),
    }
    write_json(work / "text_layers_applied.json", payload)
    print(f"写入 {out}  {len(layers)} 层  {payload['duration']}s  sha256={payload['sha256'][:12]}…")
    return 0


# --------------------------------------------------------------------------
# visual QC


def frame_at(video: Path, seconds: float, out: Path) -> bool:
    command = ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{seconds:.3f}", "-i", str(video),
               "-frames:v", "1", str(out)]
    try:
        subprocess.run(command, check=True, timeout=60)
        return out.exists()
    except (subprocess.SubprocessError, OSError):
        return False


def match_template(frame, template, region, scales):
    import cv2
    import numpy as np
    if region:
        x, y, w, h = [int(v) for v in region]
        search = frame[y:y + h, x:x + w]
        offset_x, offset_y = x, y
    else:
        search = frame
        offset_x = offset_y = 0
    if search.size == 0:
        return None
    gray_search = cv2.cvtColor(search, cv2.COLOR_BGR2GRAY) if search.ndim == 3 else search
    gray_template = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY) if template.ndim == 3 else template
    best = None
    for scale in scales:
        size = (max(4, int(gray_template.shape[1] * scale)), max(4, int(gray_template.shape[0] * scale)))
        if size[0] > gray_search.shape[1] or size[1] > gray_search.shape[0]:
            continue
        resized = cv2.resize(gray_template, size, interpolation=cv2.INTER_AREA)
        scores = cv2.matchTemplate(gray_search, resized, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(scores)
        if best is None or score > best["score"]:
            best = {"score": round(float(score), 4), "scale": round(scale, 3),
                    "box": [int(offset_x + loc[0]), int(offset_y + loc[1]), size[0], size[1]]}
    return best


def edge_density(frame, box) -> float:
    import cv2
    x, y, w, h = [int(v) for v in box]
    crop = frame[max(0, y):y + h, max(0, x):x + w]
    if crop.size == 0:
        return 0.0
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    edges = cv2.Canny(gray, 40, 120)
    return round(float((edges > 0).mean()), 5)


def cmd_qc(args) -> int:
    import cv2
    project = Path(args.project).expanduser().resolve()
    spec_path = Path(args.spec).expanduser().resolve()
    spec = load_yaml(spec_path)
    video_dir = Path(args.video_dir).expanduser().resolve() if args.video_dir else None
    episode = int(args.episode or spec.get("episode") or 0)
    rows, errors = [], 0
    with tempfile.TemporaryDirectory(prefix="ssk_qc_") as tmp:
        tmp_dir = Path(tmp)
        for check in spec.get("checks") or []:
            sid = check.get("shot")
            video = find_video(project, episode, sid, video_dir)
            if video is None:
                rows.append({"check": check.get("name") or sid, "shot": sid, "verdict": "MISSING",
                             "detail": "找不到镜头视频"})
                errors += 1
                continue
            template = None
            if check.get("template"):
                template_path = Path(check["template"]["image"])
                if not template_path.is_absolute():
                    template_path = (spec_path.parent / template_path).resolve()
                template = cv2.imread(str(template_path), cv2.IMREAD_COLOR)
                if template is None:
                    raise SystemExit(f"模板读取失败: {template_path}")
            for time_value in check.get("times") or [0.0]:
                frame_path = tmp_dir / f"{sid}_{float(time_value):.2f}.png"
                if not frame_at(video, float(time_value), frame_path):
                    rows.append({"check": check.get("name") or sid, "shot": sid, "time": time_value,
                                 "verdict": "FRAME_FAIL"})
                    errors += 1
                    continue
                frame = cv2.imread(str(frame_path), cv2.IMREAD_COLOR)
                if template is not None:
                    tpl = check["template"]
                    found = match_template(frame, template, tpl.get("region"), tpl.get("scales") or
                                           [0.25, 0.35, 0.5, 0.7, 0.9, 1.1, 1.4, 1.8, 2.3, 2.8])
                    threshold = float(tpl.get("min_score", 0.55))
                    verdict = "PASS" if found and found["score"] >= threshold else "FAIL"
                    if verdict == "FAIL":
                        errors += 1
                    rows.append({"check": check.get("name") or sid, "shot": sid, "time": time_value,
                                 "kind": "template", "verdict": verdict, "min_score": threshold,
                                 "match": found})
                for blank in check.get("blank") or []:
                    density = edge_density(frame, blank["box"])
                    limit = float(blank.get("max_edge", 0.02))
                    verdict = "PASS" if density <= limit else "FAIL"
                    if verdict == "FAIL":
                        errors += 1
                    rows.append({"check": check.get("name") or sid, "shot": sid, "time": time_value,
                                 "kind": "blank", "region": blank.get("name"), "verdict": verdict,
                                 "edge_density": density, "max_edge": limit})
    payload = {"schema": SCHEMA_QC, "generated_at": now(), "episode": episode,
               "spec": str(spec_path), "rows": rows,
               "pass": sum(1 for r in rows if r["verdict"] == "PASS"),
               "fail": sum(1 for r in rows if r["verdict"] in {"FAIL", "MISSING", "FRAME_FAIL"})}
    out = Path(args.out).expanduser().resolve() if args.out else project / "09_logs" / f"short_shot_qc_ep{episode:02d}.json"
    write_json(out, payload)
    for row in rows:
        extra = ""
        if row.get("kind") == "template":
            match = row.get("match") or {}
            extra = f" score={match.get('score')} scale={match.get('scale')} box={match.get('box')}"
        elif row.get("kind") == "blank":
            extra = f" edge={row.get('edge_density')} limit={row.get('max_edge')}"
        print(f"  {row['verdict']:6} {row['shot']} t={row.get('time')} {row.get('check')}{extra}")
    print(f"QC: {payload['pass']} PASS / {payload['fail']} FAIL -> {out}")
    return 1 if payload["fail"] else 0


# --------------------------------------------------------------------------
# pacing


def is_moving(camera: str) -> bool:
    text = (camera or "").lower()
    return any(word in text for word in MOTION_WORDS)


def pace_report(timeline: dict, static_cap: float, shot_cap: float, run_cap: float,
                hook_window: float) -> dict:
    shots = timeline.get("shots") or []
    findings = []
    trims = []
    new_total = 0.0
    static_run = 0.0
    run_start = None
    for shot in shots:
        duration = float(shot.get("duration") or 0)
        static = (not shot.get("video")) and not is_moving(shot.get("camera"))
        target = duration
        if static and duration > static_cap:
            findings.append({"type": "long_static", "shot": shot["id"], "duration": duration,
                             "cap": static_cap})
            target = min(target, static_cap)
        if duration > shot_cap:
            findings.append({"type": "long_shot", "shot": shot["id"], "duration": duration,
                             "cap": shot_cap})
            target = min(target, shot_cap)
        if not (shot.get("beat") or "").strip():
            findings.append({"type": "beat_missing", "shot": shot["id"]})
        if static:
            if static_run == 0.0:
                run_start = shot["id"]
            static_run += duration
            if static_run > run_cap + 1e-6:
                findings.append({"type": "still_run", "shot": shot["id"], "from": run_start,
                                 "run": round(static_run, 2), "cap": run_cap})
                static_run = 0.0
        else:
            static_run = 0.0
        if target < duration - 1e-6:
            trims.append({"shot": shot["id"], "old": duration, "new": round(target, 3),
                          "saved": round(duration - target, 3)})
        new_total += target
    overlays = [o for o in timeline.get("overlays") or [] if float(o.get("start", 99)) < hook_window]
    hook_motion = any(float(s.get("start", 99)) < hook_window and (s.get("video") or is_moving(s.get("camera")))
                      for s in shots)
    if not overlays and not hook_motion:
        findings.append({"type": "hook_gap", "window": hook_window})
    return {
        "schema": SCHEMA_PACE,
        "generated_at": now(),
        "total": timeline.get("total"),
        "shot_count": len(shots),
        "caps": {"static": static_cap, "shot": shot_cap, "still_run": run_cap, "hook": hook_window},
        "findings": findings,
        "trims": trims,
        "trim_saved": round(sum(t["saved"] for t in trims), 3),
        "trimmed_total": round(new_total, 3),
        "verdict": "PASS" if not findings else "WARN",
    }


def cmd_pace(args) -> int:
    timeline = json.loads(Path(args.timeline).expanduser().resolve().read_text(encoding="utf-8"))
    payload = pace_report(timeline, args.static_cap, args.shot_cap, args.run_cap, args.hook_window)
    out = Path(args.out).expanduser().resolve() if args.out else \
        Path(args.timeline).resolve().with_name(Path(args.timeline).stem + "_pace.json")
    write_json(out, payload)
    print(f"{payload['verdict']} total={payload['total']}s shots={payload['shot_count']} "
          f"trim_saved={payload['trim_saved']}s -> {payload['trimmed_total']}s")
    for finding in payload["findings"]:
        print(f"  {finding['type']:12} {json.dumps(finding, ensure_ascii=False)}")
    return 0


# --------------------------------------------------------------------------


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="短镜头工厂工具：清单/接力/文字层/机检/节奏")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("manifest", help="编译并校验逐镜清单")
    p.add_argument("--project", required=True)
    p.add_argument("--episode", required=True, type=int)
    p.add_argument("--shotlist")
    p.add_argument("--contracts")
    p.add_argument("--video-dir")
    p.add_argument("--prev", help="上一集清单 JSON，用于跨集状态/资产比对")
    p.add_argument("--strict", action="store_true")
    p.add_argument("--out")
    p.set_defaults(func=cmd_manifest)

    p = sub.add_parser("handoff", help="抽取尾帧并校验下一集继承")
    p.add_argument("--project", required=True)
    p.add_argument("--from-episode", required=True, type=int)
    p.add_argument("--to-episode", type=int)
    p.add_argument("--from-export")
    p.add_argument("--manifest")
    p.add_argument("--next-manifest")
    p.add_argument("--strict", action="store_true")
    p.add_argument("--out")
    p.set_defaults(func=cmd_handoff)

    p = sub.add_parser("text", help="把透明文字层确定性地合成到成片")
    p.add_argument("--project", required=True)
    p.add_argument("--episode", required=True, type=int)
    p.add_argument("--timeline", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--layers", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--work")
    p.add_argument("--crf", type=int, default=17)
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_text)

    p = sub.add_parser("qc", help="模板匹配/空屏检测")
    p.add_argument("--project", required=True)
    p.add_argument("--episode", type=int)
    p.add_argument("--spec", required=True)
    p.add_argument("--video-dir")
    p.add_argument("--out")
    p.set_defaults(func=cmd_qc)

    p = sub.add_parser("audio", help="逐 take 真实 RMS/峰值/响声段（wave 解析，见 F45）")
    p.add_argument("--manifest", required=True)
    p.add_argument("--only", default="")
    p.add_argument("--loud", type=float, default=0.05)
    p.add_argument("--wav-dir")
    p.add_argument("--out")
    p.set_defaults(func=cmd_audio)

    p = sub.add_parser("pace", help="节奏审计与裁剪建议")
    p.add_argument("--timeline", required=True)
    p.add_argument("--static-cap", type=float, default=3.0)
    p.add_argument("--shot-cap", type=float, default=4.5)
    p.add_argument("--run-cap", type=float, default=6.0)
    p.add_argument("--hook-window", type=float, default=3.0)
    p.add_argument("--out")
    p.set_defaults(func=cmd_pace)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())