#!/usr/bin/env python3
"""Compliance marks and AIGC metadata for CN publishing.

Burns the two pixel marks described in compliance-cn.md §2 — a 0-3 s intro band
with the regulation sentence plus title / episode / code / credit lines, and a
persistent corner badge — and stamps the container tags (comment / AIGC /
AIGC_Provider / AIGC_ContentID) without re-encoding the audio. An optional
cover mode draws the same sentence on a JPG. Every build is verified: duration,
fps, size and the audio stream must be unchanged, the tags must be present.

ffmpeg only: no GPU, no network. Layout ratios come from the ORDER-13 candidate
package validated on 768x1344 / 24 fps (2026-11-29); values scale with the
frame so the same recipe works for other vertical sizes.

Exit codes: 0 PASS | 20 VERIFY FAIL | 30 ERROR.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

BAND_TOP = 0.78          # 1048/1344: bottom safe zone 78%-86%
BAND_HEIGHT = 0.08
REG_TEXT = "本作品含AI生成内容"
REG_FONT = 36 / 768      # 4.69% of width
REG_Y = 0.804            # 1080/1344
BADGE_TEXT = "AI生成"
BADGE_FONT = 27 / 768    # 3.52% of width
BADGE_MARGIN = 24 / 768
BADGE_Y = 24 / 1344
BOTTOM_LINE_Y = 0.748    # lowest info line, 1005/1344
LINE_SPACING = 0.0298    # ~40 px at 1344
INFO_FONTS = [30 / 768, 26 / 768, 24 / 768]
COVER_BAND_Y = 0.9286    # ih-96 on 1344
COVER_BAND_H = 0.0595
COVER_TEXT_Y = 0.9464
COVER_FONT = 28 / 768

META_KEYS = ("comment", "AIGC", "AIGC_Provider", "AIGC_ContentID")


def find_ffmpeg(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise SystemExit(f"{name} not found on PATH")
    return path


def default_font() -> str | None:
    win = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
    candidates = []
    if win:
        candidates += [Path(win) / "Fonts" / n for n in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf")]
    candidates.append(Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"))
    for path in candidates:
        if path.exists():
            return str(path)
    return None


def escape_font_path(path: str) -> str:
    # filtergraph consumes one escape level, then the option parser consumes a
    # second one, so a Windows drive colon needs two backslashes before it.
    return path.replace("\\", "/").replace(":", "\\\\:")


def escape_text(text: str) -> str:
    out = text.replace("\\", r"\\")
    for ch in (":", "'", ",", "[", "]", ";", "%"):
        out = out.replace(ch, "\\" + ch)
    return out


def info_lines(title: str | None, episode: str | None, code: str | None, credit: str | None) -> list[tuple[int, str]]:
    lines: list[tuple[int, str]] = []
    head = " ".join(part for part in (title, episode) if part)
    if head:
        lines.append((0, head))
    if code:
        lines.append((1, code))
    if credit:
        lines.append((2, credit))
    return lines


def video_filter(width: int, height: int, font: str, intro_seconds: float,
                 title: str | None, episode: str | None, code: str | None,
                 credit: str | None, badge_text: str | None = BADGE_TEXT) -> str:
    font = escape_font_path(font)
    parts = [
        f"drawbox=x=0:y=ih*{BAND_TOP:.4f}:w=iw:h=ih*{BAND_HEIGHT:.4f}:color=black@0.55:t=fill:"
        f"enable='lt(t,{intro_seconds:g})'"
    ]
    lines = info_lines(title, episode, code, credit)
    for index, (slot, text) in enumerate(lines):
        size = max(10, round(INFO_FONTS[slot] * width))
        y = BOTTOM_LINE_Y - (len(lines) - 1 - index) * LINE_SPACING
        parts.append(
            f"drawtext=fontfile={font}:text={escape_text(text)}:fontcolor=white:fontsize={size}:"
            f"x=(w-tw)/2:y=h*{y:.4f}:enable='lt(t,{intro_seconds:g})'"
        )
    parts.append(
        f"drawtext=fontfile={font}:text={escape_text(REG_TEXT)}:fontcolor=white:"
        f"fontsize={max(10, round(REG_FONT * width))}:x=(w-tw)/2:y=h*{REG_Y:.4f}:"
        f"enable='lt(t,{intro_seconds:g})'"
    )
    if badge_text:
        parts.append(
            f"drawtext=fontfile={font}:text={escape_text(badge_text)}:fontcolor=white@0.7:"
            f"fontsize={max(8, round(BADGE_FONT * width))}:"
            f"x=w-tw-{max(4, round(BADGE_MARGIN * width))}:y={max(2, round(BADGE_Y * height))}:"
            f"borderw=1:bordercolor=black"
        )
    return ",".join(parts)


def cover_filter(width: int, font: str, text: str) -> str:
    font = escape_font_path(font)
    return (
        f"drawbox=x=0:y=ih*{COVER_BAND_Y:.4f}:w=iw:h=ih*{COVER_BAND_H:.4f}:color=black@0.5:t=fill,"
        f"drawtext=fontfile={font}:text={escape_text(text)}:fontcolor=white:"
        f"fontsize={max(10, round(COVER_FONT * width))}:x=(w-tw)/2:y=h*{COVER_TEXT_Y:.4f}"
    )


def probe(path: Path) -> dict:
    cmd = [find_ffmpeg("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise SystemExit(f"ffprobe failed for {path}: {proc.stderr[-2000:]}")
    return json.loads(proc.stdout)


def probe_image_size(path: Path) -> tuple[int, int]:
    info = probe(path)
    video = next(s for s in info["streams"] if s.get("codec_type") == "video")
    return int(video["width"]), int(video["height"])


def video_stream(info: dict) -> dict:
    return next(s for s in info["streams"] if s.get("codec_type") == "video")


def audio_stream(info: dict) -> dict | None:
    return next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)


def run(cmd: list[str], dry_run: bool) -> None:
    if dry_run:
        print(" ".join(cmd))
        return
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise SystemExit(f"ffmpeg failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr[-4000:]}")


def tags_of(info: dict) -> dict:
    return dict(info["format"].get("tags", {}))


def placeholder_problems(code: str | None, credit: str | None,
                         provider_code: str, content_id: str) -> list[str]:
    problems = []
    if not code:
        problems.append("code missing: 发布构建必须提供节目编号")
    if not credit:
        problems.append("credit missing: 发布构建必须提供署名行（首集片头 / 末集片尾）")
    for label, value in (("code", code), ("credit", credit),
                         ("AIGC_Provider", provider_code), ("AIGC_ContentID", content_id)):
        if value and ("PLACEHOLDER" in value.upper() or "待" in value or "〔" in value):
            problems.append(f"{label} still placeholder: {value}")
    return problems


def build_video(args, font: str, dry_run: bool) -> dict:
    ffmpeg = find_ffmpeg("ffmpeg")
    source = args.input.resolve()
    target = args.output.resolve()
    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
    before = probe(source)
    vs = video_stream(before)
    width, height = int(vs["width"]), int(vs["height"])
    overlay = video_filter(width, height, font, args.intro_seconds,
                           args.title, args.episode, args.code, args.credit, args.badge_text)
    intermediate = target.with_name(target.stem + ".overlay.tmp" + target.suffix)
    run([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(source),
        "-vf", overlay,
        "-map", "0:v:0", "-map", "0:a:0",
        "-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf), "-pix_fmt", "yuv420p",
        "-r", str(args.fps), "-fps_mode", "cfr",
        "-c:a", "copy",
        "-map_metadata", "0",
        "-movflags", "+faststart",
        str(intermediate),
    ], dry_run)
    if args.metadata:
        tags = {
            "comment": f"{REG_TEXT}（AI生成合成）",
            "AIGC": "1",
            "AIGC_Provider": args.provider_code,
            "AIGC_ContentID": args.content_id,
        }
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(intermediate),
            "-map", "0", "-map_metadata", "0", "-c", "copy",
            # MP4 keeps arbitrary keys only with use_metadata_tags; blanking the
            # three standard brand keys prevents mdta duplication like isom;isom.
            "-movflags", "+use_metadata_tags",
            "-metadata", "major_brand=",
            "-metadata", "minor_version=",
            "-metadata", "compatible_brands=",
        ]
        for key, value in tags.items():
            cmd += ["-metadata", f"{key}={value}"]
        cmd.append(str(target))
        run(cmd, dry_run)
        if not dry_run:
            intermediate.unlink(missing_ok=True)
    else:
        if dry_run:
            print(f"# {intermediate} -> {target}")
        else:
            intermediate.replace(target)
    return {"before": before, "tags": {} if not args.metadata else tags}


def build_metadata_only(args, dry_run: bool) -> dict:
    ffmpeg = find_ffmpeg("ffmpeg")
    source = args.input.resolve()
    target = args.output.resolve()
    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
    before = probe(source)
    tags = {
        "comment": f"{REG_TEXT}（AI生成合成）",
        "AIGC": "1",
        "AIGC_Provider": args.provider_code,
        "AIGC_ContentID": args.content_id,
    }
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(source),
        "-map", "0", "-map_metadata", "0", "-c", "copy",
        "-movflags", "+use_metadata_tags",
        "-metadata", "major_brand=",
        "-metadata", "minor_version=",
        "-metadata", "compatible_brands=",
    ]
    for key, value in tags.items():
        cmd += ["-metadata", f"{key}={value}"]
    cmd.append(str(target))
    run(cmd, dry_run)
    return {"before": before, "tags": tags}


def build_cover(args, font: str, dry_run: bool) -> None:
    ffmpeg = find_ffmpeg("ffmpeg")
    source = args.cover.resolve()
    target = args.cover_output.resolve()
    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
    width, _ = probe_image_size(source)
    run([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(source), "-vf", cover_filter(width, font, args.cover_text),
        "-frames:v", "1", "-q:v", "2", str(target),
    ], dry_run)


def verify(before: dict, after: dict, tags: dict, source_fps: float | None) -> list[str]:
    problems = []
    bv, av = video_stream(before), video_stream(after)
    bdur, adur = float(before["format"]["duration"]), float(after["format"]["duration"])
    tolerance = (0.5 / source_fps + 0.01) if source_fps else 0.05
    if abs(adur - bdur) > tolerance:
        problems.append(f"duration changed: {bdur:.3f} -> {adur:.3f}")
    if (bv["width"], bv["height"]) != (av["width"], av["height"]):
        problems.append(f"size changed: {bv['width']}x{bv['height']} -> {av['width']}x{av['height']}")
    if bv.get("r_frame_rate") != av.get("r_frame_rate"):
        problems.append(f"fps changed: {bv.get('r_frame_rate')} -> {av.get('r_frame_rate')}")
    ba, aa = audio_stream(before), audio_stream(after)
    if (ba is None) != (aa is None):
        problems.append("audio stream presence changed")
    elif ba is not None:
        for field in ("codec_name", "sample_rate", "channels", "bit_rate"):
            if ba.get(field) != aa.get(field):
                problems.append(f"audio {field} changed: {ba.get(field)} -> {aa.get(field)}")
    after_tags = tags_of(after)
    for key, value in tags.items():
        if after_tags.get(key) != value:
            problems.append(f"tag {key} = {after_tags.get(key)!r}, expected {value!r}")
    return problems


def summarize(info: dict) -> dict:
    vs = video_stream(info)
    aus = audio_stream(info)
    data = {
        "duration": info["format"].get("duration"),
        "width": vs["width"],
        "height": vs["height"],
        "r_frame_rate": vs.get("r_frame_rate"),
        "video_codec": vs.get("codec_name"),
        "video_bit_rate": vs.get("bit_rate"),
        "format_bit_rate": info["format"].get("bit_rate"),
    }
    if aus:
        data["audio"] = {k: aus.get(k) for k in ("codec_name", "sample_rate", "channels", "bit_rate")}
    return data


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Burn CN compliance marks and stamp AIGC metadata.")
    ap.add_argument("--input", type=Path, help="source episode mp4")
    ap.add_argument("--output", type=Path, help="overlaid mp4 (video mode) or remuxed mp4 (--metadata-only)")
    ap.add_argument("--metadata-only", action="store_true", help="skip the overlay, only remux tags")
    ap.add_argument("--no-metadata", action="store_true", help="skip the tag remux in video mode")
    ap.add_argument("--title", default=None, help="剧名，如 《第37单》")
    ap.add_argument("--episode", default=None, help="集号，如 EP01")
    ap.add_argument("--code", default="〔节目编号：待平台下发〕", help="片头编号行；未下发时保留占位")
    ap.add_argument("--credit", default=None, help="署名行（首集片头 / 末集片尾）")
    ap.add_argument("--intro-seconds", type=float, default=3.0)
    ap.add_argument("--badge-text", default=BADGE_TEXT, help="常驻角标文本；给空串则不加角标")
    ap.add_argument("--provider-code", default="PLACEHOLDER-provider-code")
    ap.add_argument("--content-id", default="PLACEHOLDER-content-id")
    ap.add_argument("--font", default=None, help="字体文件；缺省自动找系统 CJK 字体")
    ap.add_argument("--cover", type=Path, default=None, help="封面源 JPG")
    ap.add_argument("--cover-output", type=Path, default=None)
    ap.add_argument("--cover-text", default=REG_TEXT)
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--crf", type=int, default=20)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--report", type=Path, default=None, help="JSON 报告输出路径")
    ap.add_argument("--require-real-ids", action="store_true",
                    help="发布构建：编号/署名缺失、提供者/内容编号仍占位时判 FAIL（--dry-run 下同样生效）")
    ap.add_argument("--dry-run", action="store_true", help="只打印 ffmpeg 命令")
    args = ap.parse_args()
    args.metadata = not args.no_metadata

    if args.cover and not args.cover_output:
        ap.error("--cover 需要 --cover-output")
    if not args.cover and not (args.input and args.output):
        ap.error("需要 --input/--output（视频或 --metadata-only），或 --cover/--cover-output")

    font = args.font or default_font()
    if not font:
        raise SystemExit("找不到可用 CJK 字体，请用 --font 指定")

    report = {
        "schema": "compliance-overlay-v1",
        "params": {
            "intro_seconds": args.intro_seconds,
            "code": args.code,
            "provider_code": args.provider_code,
            "content_id": args.content_id,
            "font": font,
        },
        "checks": {},
    }

    try:
        if args.cover:
            build_cover(args, font, args.dry_run)
            report["cover"] = {"input": str(args.cover), "output": str(args.cover_output)}
        if args.input and args.output:
            built = build_metadata_only(args, args.dry_run) if args.metadata_only \
                else build_video(args, font, args.dry_run)
            report["input"] = str(args.input)
            report["output"] = str(args.output)
            id_problems = placeholder_problems(args.code, args.credit,
                                               args.provider_code, args.content_id) \
                if args.require_real_ids else []
            if args.dry_run:
                report["checks"] = {"problems": id_problems,
                                    "verdict": "PASS" if not id_problems else "FAIL"}
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 0 if not id_problems else 20
            after = probe(args.output)
            fps = None
            try:
                num, den = video_stream(built["before"]).get("r_frame_rate", "0/1").split("/")
                fps = float(num) / float(den) if float(den) else None
            except (ValueError, ZeroDivisionError):
                pass
            problems = verify(built["before"], after, built["tags"], fps) + id_problems
            report["probes"] = {"before": summarize(built["before"]), "after": summarize(after)}
            report["tags_after"] = tags_of(after)
            report["checks"] = {"problems": problems, "verdict": "PASS" if not problems else "FAIL"}
            if args.report:
                args.report.parent.mkdir(parents=True, exist_ok=True)
                args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps(report["checks"], ensure_ascii=False))
            return 0 if not problems else 20
        if args.report and not args.dry_run:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 0
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 30


if __name__ == "__main__":
    sys.exit(main())