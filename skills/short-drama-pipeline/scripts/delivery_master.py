#!/usr/bin/env python3
"""Build a delivery derivative of a finished episode.

Copies the video stream untouched, normalizes audio loudness to the profile
target with a two-pass loudnorm, stamps BT.709 colour tags and writes a
faststart MP4. The result is then re-measured with delivery_qc so the report
and the file always travel together.

Exit codes: 0 PASS | 10 WARN | 20 FAIL | 30 ERROR.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import delivery_qc  # noqa: E402

COLOR = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
# AAC encoding overshoots true peak by up to ~1 dB; normalize below the profile
# ceiling so the measured file (not the float mix) meets it.
PEAK_HEADROOM = 1.0


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def measure(ffmpeg: str, source: Path, profile: dict) -> dict:
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-i", str(source), "-vn",
           "-af", f"loudnorm=I={profile['loudness_lufs']}:TP={profile['true_peak_dbtp'] - PEAK_HEADROOM}:LRA=11:print_format=json",
           "-f", "null", "-"]
    proc = run(cmd)
    values = delivery_qc.parse_loudnorm(proc.stderr)
    if proc.returncode != 0 or "input_i" not in values:
        raise RuntimeError("first-pass loudnorm measurement failed: " + proc.stderr.strip()[-300:])
    return values


def build(ffmpeg: str, source: Path, output: Path, profile: dict, measured: dict) -> None:
    loudnorm = (
        f"loudnorm=I={profile['loudness_lufs']}:TP={profile['true_peak_dbtp'] - PEAK_HEADROOM}:LRA=11"
        f":measured_I={measured['input_i']:.2f}:measured_TP={measured['input_tp']:.2f}"
        f":measured_LRA={measured.get('input_lra', 0.0):.2f}:measured_thresh={measured.get('input_thresh', -70.0):.2f}"
        ":offset=0:linear=false:print_format=summary"
    )
    # Write to a .part file so an interrupted encode can never be mistaken for a deliverable.
    part = output.with_name(output.stem + ".part" + output.suffix)
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
           "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", *COLOR,
           "-af", loudnorm, "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-movflags", "+faststart", str(part)]
    proc = run(cmd)
    if proc.returncode != 0:
        part.unlink(missing_ok=True)
        raise RuntimeError("delivery encode failed: " + proc.stderr.strip()[-500:])
    part.replace(output)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a delivery derivative: video copied, audio normalized, BT.709 tagged. "
                                                 "Exit codes: 0 PASS | 10 WARN | 20 FAIL | 30 ERROR.")
    parser.add_argument("--input", required=True, help="finished media file")
    parser.add_argument("--output", required=True, help="delivery MP4 to write")
    parser.add_argument("--profile", default="platform_9x16", choices=sorted(delivery_qc.PROFILES))
    parser.add_argument("--json", help="write the verification QC JSON here")
    parser.add_argument("--md", help="write the verification QC Markdown here")
    parser.add_argument("--ffmpeg", help="ffmpeg executable (default: PATH)")
    parser.add_argument("--ffprobe", help="ffprobe executable (default: PATH)")
    args = parser.parse_args(argv)

    source = Path(args.input)
    output = Path(args.output)
    if not source.is_file():
        print(f"ERROR: input not found: {source}", file=sys.stderr)
        return 30
    if output.suffix.lower() != ".mp4":
        print("ERROR: --output must be .mp4", file=sys.stderr)
        return 30
    try:
        ffmpeg = delivery_qc.which_tool("ffmpeg", args.ffmpeg)
        ffprobe = delivery_qc.which_tool("ffprobe", args.ffprobe)
        data = delivery_qc.probe(ffprobe, source)
        if delivery_qc.pick_stream(data, "video") is None or delivery_qc.pick_stream(data, "audio") is None:
            raise RuntimeError("input needs both a video and an audio stream")
        profile = delivery_qc.PROFILES[args.profile]
        output.parent.mkdir(parents=True, exist_ok=True)
        measured = measure(ffmpeg, source, profile)
        build(ffmpeg, source, output, profile, measured)
        report = delivery_qc.build_report(output, args.profile, ffmpeg, ffprobe)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 30

    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.md:
        Path(args.md).write_text(delivery_qc.render_markdown(report), encoding="utf-8")
    loudness_after = next((c["measured"] for c in report["checks"] if c["id"] == "loudness"), None)
    print(f"{report['result']}: {output} | before {measured['input_i']:.2f} LUFS -> after {loudness_after} | {report['summary']}")
    return {"PASS": 0, "WARN": 10, "FAIL": 20}[report["result"]]


if __name__ == "__main__":
    sys.exit(main())