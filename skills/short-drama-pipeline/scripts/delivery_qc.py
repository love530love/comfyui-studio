#!/usr/bin/env python3
"""Pre-delivery QC for finished episodes.

Measures stream specs, loudness (ITU-R BS.1770 / EBU R128), true peak, black
frames, frozen frames and silence with ffmpeg/ffprobe, then reports PASS / WARN
/ FAIL against a named delivery profile. Read-only: the only writes are the
JSON / Markdown reports requested on the command line.

Exit codes: 0 PASS | 10 WARN | 20 FAIL | 30 ERROR.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# Numeric targets are house defaults unless a public standard is named. The
# profile "source" strings travel into the report so every number is auditable.
PROFILES = {
    "house_vertical": {
        "label": "house vertical master (4:7, 24 fps, SDR)",
        "aspect": 768 / 1344,
        "aspect_tolerance": 0.005,
        "fps": 24.0,
        "fps_tolerance": 0.01,
        "loudness_lufs": -16.0,
        "loudness_tolerance": 2.0,
        "true_peak_dbtp": -1.0,
        "max_black_seconds": 0.5,
        "max_trailing_black_seconds": 2.0,
        "max_freeze_seconds": 0.5,
        "max_leading_silence_seconds": 1.0,
        "video_codecs": ["h264"],
        "pix_fmt": "yuv420p",
        "audio_codecs": ["aac"],
        "sample_rate": 48000,
        "channels": [1, 2],
        "color_tags": {"color_primaries": "bt709", "color_transfer": "bt709", "color_space": "bt709"},
        "source": {
            "loudness": "house target -16 LUFS / TP -1 dBTP; EBU R128 is -23 LUFS, streaming platforms normalize near -14 LUFS",
            "black_freeze": "house tolerance; mid-black > 0.5 s or trailing black > 2.0 s flagged",
            "color": "BT.709 SDR; missing tags flagged",
        },
    },
    "platform_9x16": {
        "label": "vertical platform delivery (9:16)",
        "aspect": 9 / 16,
        "aspect_tolerance": 0.01,
        "fps": 30.0,
        "fps_tolerance": 0.5,
        "loudness_lufs": -14.0,
        "loudness_tolerance": 2.0,
        "true_peak_dbtp": -1.0,
        "max_black_seconds": 0.5,
        "max_trailing_black_seconds": 2.0,
        "max_freeze_seconds": 0.5,
        "max_leading_silence_seconds": 1.0,
        "video_codecs": ["h264", "hevc"],
        "pix_fmt": "yuv420p",
        "audio_codecs": ["aac"],
        "sample_rate": 48000,
        "channels": [1, 2],
        "color_tags": {"color_primaries": "bt709", "color_transfer": "bt709", "color_space": "bt709"},
        "source": {
            "loudness": "house default -14 LUFS / TP -1 dBTP; no published Douyin loudness spec as of 2026-11, value follows common streaming normalization",
            "black_freeze": "house tolerance",
            "color": "BT.709 SDR; missing tags flagged",
        },
    },
    "broadcast_r128": {
        "label": "broadcast EBU R128 (16:9)",
        "aspect": 16 / 9,
        "aspect_tolerance": 0.005,
        "fps": 25.0,
        "fps_tolerance": 0.05,
        "loudness_lufs": -23.0,
        "loudness_tolerance": 0.5,
        "true_peak_dbtp": -1.0,
        "max_black_seconds": 0.5,
        "max_trailing_black_seconds": 2.0,
        "max_freeze_seconds": 0.5,
        "max_leading_silence_seconds": 1.0,
        "video_codecs": ["h264", "mpeg2video", "prores"],
        "pix_fmt": None,
        "audio_codecs": ["aac", "pcm_s24le"],
        "sample_rate": 48000,
        "channels": [1, 2, 6],
        "color_tags": {"color_primaries": "bt709", "color_transfer": "bt709", "color_space": "bt709"},
        "source": {
            "loudness": "EBU R128: -23 LUFS integrated, true peak <= -1 dBTP (public EBU spec)",
            "black_freeze": "house tolerance",
            "color": "BT.709 SDR",
        },
    },
}

BLACK_RE = re.compile(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)\s+black_duration:\s*([\d.]+)")
FREEZE_START_RE = re.compile(r"freeze_start:\s*([\d.]+)")
FREEZE_END_RE = re.compile(r"freeze_end:\s*([\d.]+)")
FREEZE_DURATION_RE = re.compile(r"freeze_duration:\s*([\d.]+)")
SILENCE_START_RE = re.compile(r"silence_start:\s*([\d.]+)")
SILENCE_END_RE = re.compile(r"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)")


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def which_tool(name: str, override: str | None) -> str:
    path = override or shutil.which(name)
    if not path:
        raise FileNotFoundError(f"{name} not found on PATH; pass --{name}")
    return path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fraction(text: str | None) -> float | None:
    if not text or text in {"0/0", "N/A"}:
        return None
    if "/" in text:
        num, den = text.split("/", 1)
        try:
            return float(num) / float(den)
        except (ValueError, ZeroDivisionError):
            return None
    try:
        return float(text)
    except ValueError:
        return None


def probe(ffprobe: str, path: Path) -> dict:
    proc = run([ffprobe, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)])
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {proc.stderr.strip()[:400]}")
    return json.loads(proc.stdout)


def pick_stream(data: dict, kind: str) -> dict | None:
    for stream in data.get("streams", []):
        if stream.get("codec_type") == kind:
            return stream
    return None


def parse_loudnorm(stderr: str) -> dict:
    matches = re.findall(r"\{[\s\S]*?\"input_i\"[\s\S]*?\}", stderr)
    if not matches:
        return {}
    try:
        data = json.loads(matches[-1])
    except json.JSONDecodeError:
        return {}
    out = {}
    for key in ("input_i", "input_tp", "input_lra", "input_thresh"):
        try:
            out[key] = float(data[key])
        except (KeyError, TypeError, ValueError):
            pass
    return out


def parse_blackdetect(stderr: str) -> list[dict]:
    return [{"start": float(a), "end": float(b), "duration": float(c)} for a, b, c in BLACK_RE.findall(stderr)]


def parse_freezedetect(stderr: str) -> list[dict]:
    segments = []
    current = None
    for line in stderr.splitlines():
        start = FREEZE_START_RE.search(line)
        if start:
            current = {"start": float(start.group(1)), "end": None, "duration": None}
            segments.append(current)
        duration = FREEZE_DURATION_RE.search(line)
        if duration and current is not None:
            current["duration"] = float(duration.group(1))
        end = FREEZE_END_RE.search(line)
        if not end or current is None:
            continue
        current["end"] = float(end.group(1))
        if current["duration"] is None:
            current["duration"] = current["end"] - current["start"]
        current = None
    return segments


def parse_silencedetect(stderr: str) -> list[dict]:
    segments = []
    current = None
    for line in stderr.splitlines():
        start = SILENCE_START_RE.search(line)
        if start:
            current = {"start": float(start.group(1)), "end": None, "duration": None}
            segments.append(current)
            continue
        end = SILENCE_END_RE.search(line)
        if end and current is not None:
            current["end"] = float(end.group(1))
            current["duration"] = float(end.group(2))
            current = None
    return segments


def check(check_id: str, status: str, measured, expected, detail: str = "", source: str = "") -> dict:
    return {"id": check_id, "status": status, "measured": measured, "expected": expected, "detail": detail, "source": source}


def spec_checks(video: dict | None, audio: dict | None, profile: dict, duration: float | None) -> list[dict]:
    checks = []
    if video is None:
        checks.append(check("video_stream", "FAIL", None, "present", "no video stream found"))
        return checks
    fps = fraction(video.get("avg_frame_rate")) or fraction(video.get("r_frame_rate"))
    width, height = video.get("width"), video.get("height")
    aspect = (width / height) if width and height else None

    codec = video.get("codec_name")
    checks.append(check("video_codec", "PASS" if codec in profile["video_codecs"] else "WARN",
                        codec, "/".join(profile["video_codecs"]), source="profile"))

    if profile["pix_fmt"]:
        pix = video.get("pix_fmt")
        checks.append(check("pix_fmt", "PASS" if pix == profile["pix_fmt"] else "WARN", pix, profile["pix_fmt"], source="profile"))

    if aspect is not None:
        deviation = abs(aspect - profile["aspect"]) / profile["aspect"]
        if deviation <= profile["aspect_tolerance"]:
            status = "PASS"
        elif deviation <= profile["aspect_tolerance"] * 2:
            status = "WARN"
        else:
            status = "FAIL"
        checks.append(check("aspect_ratio", status, f"{width}x{height} ({aspect:.4f})",
                            f"target {profile['aspect']:.4f} ±{profile['aspect_tolerance']:.1%}",
                            "platform re-frames or pads off-spec ratio" if status != "PASS" else "",
                            source="profile"))
    else:
        checks.append(check("aspect_ratio", "FAIL", None, "decodable dimensions", "video stream has no width/height"))

    if fps is not None:
        deviation = abs(fps - profile["fps"]) / profile["fps"]
        checks.append(check("fps", "PASS" if deviation <= profile["fps_tolerance"] else "WARN",
                            f"{fps:.3f}", f"{profile['fps']} ±{profile['fps_tolerance']:.1%}", source="profile"))
    else:
        checks.append(check("fps", "WARN", None, f"{profile['fps']}", "frame rate not declared", source="profile"))

    missing_tags = [key for key, want in profile["color_tags"].items() if video.get(key) != want]
    checks.append(check("color_tags", "PASS" if not missing_tags else "WARN",
                        {key: video.get(key) for key in profile["color_tags"]},
                        profile["color_tags"], "missing/mismatched: " + ", ".join(missing_tags) if missing_tags else "",
                        source=profile["source"]["color"]))

    if audio is None:
        checks.append(check("audio_stream", "FAIL", None, "present",
                            "no audio stream: a silent master is not deliverable"))
        return checks

    codec = audio.get("codec_name")
    checks.append(check("audio_codec", "PASS" if codec in profile["audio_codecs"] else "WARN",
                        codec, "/".join(profile["audio_codecs"]), source="profile"))
    try:
        rate = int(audio.get("sample_rate"))
    except (TypeError, ValueError):
        rate = None
    checks.append(check("sample_rate", "PASS" if rate == profile["sample_rate"] else "WARN",
                        rate, profile["sample_rate"], source="profile"))
    channels = audio.get("channels")
    checks.append(check("channels", "PASS" if channels in profile["channels"] else "WARN",
                        channels, "/".join(str(c) for c in profile["channels"]), source="profile"))
    return checks


def loudness_check(ffmpeg: str, path: Path, profile: dict) -> tuple[dict, dict]:
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-i", str(path), "-vn",
           "-af", f"loudnorm=I={profile['loudness_lufs']}:TP={profile['true_peak_dbtp']}:LRA=11:print_format=json",
           "-f", "null", "-"]
    proc = run(cmd)
    measured = parse_loudnorm(proc.stderr)
    if proc.returncode != 0 or "input_i" not in measured:
        return check("loudness", "SKIP", None, f"{profile['loudness_lufs']} LUFS",
                     "loudnorm measurement failed: " + proc.stderr.strip()[-200:], source=profile["source"]["loudness"]), {}
    delta = measured["input_i"] - profile["loudness_lufs"]
    status = "PASS" if abs(delta) <= profile["loudness_tolerance"] else "WARN"
    loudness = check("loudness", status, f"{measured['input_i']:.2f} LUFS",
                     f"{profile['loudness_lufs']} ±{profile['loudness_tolerance']} LUFS",
                     f"delta {delta:+.2f} LU" + ("; platforms normalize, but quiet masters invite gain noise" if status != "PASS" else ""),
                     source=profile["source"]["loudness"])
    peak = measured.get("input_tp")
    if peak is None:
        peak_check = check("true_peak", "SKIP", None, f"<= {profile['true_peak_dbtp']} dBTP", "true peak unavailable",
                           source=profile["source"]["loudness"])
    else:
        peak_status = "PASS" if peak <= profile["true_peak_dbtp"] + 1e-6 else "FAIL"
        peak_check = check("true_peak", peak_status, f"{peak:.2f} dBTP", f"<= {profile['true_peak_dbtp']} dBTP",
                           "clipping risk" if peak_status == "FAIL" else "", source=profile["source"]["loudness"])
    return loudness, peak_check


def freeze_check(segments: list[dict], max_seconds: float) -> tuple[str, float, str]:
    longest = max((seg["duration"] for seg in segments if seg["duration"] is not None), default=0.0)
    unfinalized = sum(1 for seg in segments if seg["duration"] is None)
    if unfinalized:
        return "WARN", longest, f"{unfinalized} freeze_start line(s) without a parsed duration"
    return ("PASS" if longest <= max_seconds else "WARN"), longest, ""


def segment_checks(ffmpeg: str, path: Path, has_audio: bool, duration: float | None, profile: dict) -> tuple[list[dict], dict]:
    filters = "blackdetect=d=0.15:pix_th=0.10,freezedetect=n=0.002:d=0.5"
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:v:0", "-vf", filters]
    if has_audio:
        cmd += ["-map", "0:a:0", "-af", "silencedetect=noise=-50dB:d=1.0"]
    cmd += ["-f", "null", "-"]
    proc = run(cmd)
    black = parse_blackdetect(proc.stderr)
    freeze = parse_freezedetect(proc.stderr)
    silence = parse_silencedetect(proc.stderr) if has_audio else []

    checks = []
    mid_black = []
    trailing_black = 0.0
    for seg in black:
        if duration and seg["end"] >= duration - 0.05:
            trailing_black = max(trailing_black, seg["duration"])
        elif seg["start"] <= 0.05 and seg["duration"] <= 1.0:
            pass  # short head black leading into picture is normal
        else:
            mid_black.append(seg["duration"])
    longest_mid = max(mid_black, default=0.0)
    status = "PASS" if longest_mid <= profile["max_black_seconds"] and trailing_black <= profile["max_trailing_black_seconds"] else "WARN"
    checks.append(check("black_frames", status,
                        {"segments": len(black), "longest_mid_s": round(longest_mid, 2), "trailing_s": round(trailing_black, 2)},
                        {"mid_max_s": profile["max_black_seconds"], "trailing_max_s": profile["max_trailing_black_seconds"]},
                        source=profile["source"]["black_freeze"]))

    status, longest_freeze, detail = freeze_check(freeze, profile["max_freeze_seconds"])
    checks.append(check("freeze_frames", status,
                        {"segments": len(freeze), "longest_s": round(longest_freeze, 2)},
                        {"max_s": profile["max_freeze_seconds"]}, detail, source=profile["source"]["black_freeze"]))

    if has_audio:
        leading = next((seg["duration"] or 0.0 for seg in silence if seg["start"] <= 0.05), 0.0)
        checks.append(check("leading_silence", "PASS" if leading <= profile["max_leading_silence_seconds"] else "WARN",
                            round(leading, 2), f"<= {profile['max_leading_silence_seconds']} s",
                            f"{len(silence)} silence segment(s) >= 1.0 s", source="house tolerance"))
    return checks, {"black": black, "freeze": freeze, "silence": silence}


def build_report(path: Path, profile_name: str, ffmpeg: str, ffprobe: str) -> dict:
    profile = PROFILES[profile_name]
    data = probe(ffprobe, path)
    video = pick_stream(data, "video")
    audio = pick_stream(data, "audio")
    duration_text = data.get("format", {}).get("duration")
    duration = float(duration_text) if duration_text else None

    checks = spec_checks(video, audio, profile, duration)
    loudness, peak = loudness_check(ffmpeg, path, profile)
    checks.append(loudness)
    if peak:
        checks.append(peak)
    seg_checks, segments = segment_checks(ffmpeg, path, audio is not None, duration, profile)
    checks.extend(seg_checks)

    counts = {"PASS": 0, "WARN": 0, "FAIL": 0, "SKIP": 0}
    for item in checks:
        counts[item["status"]] += 1
    if counts["FAIL"]:
        result = "FAIL"
    elif counts["WARN"]:
        result = "WARN"
    else:
        result = "PASS"

    return {
        "tool": "delivery_qc",
        "version": 1,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input": str(path),
        "sha256": sha256_file(path),
        "size_bytes": path.stat().st_size,
        "duration_s": round(duration, 3) if duration is not None else None,
        "profile": profile_name,
        "profile_label": profile["label"],
        "result": result,
        "summary": counts,
        "video": {key: video.get(key) for key in ("codec_name", "profile", "pix_fmt", "width", "height", "avg_frame_rate",
                                                   "color_primaries", "color_transfer", "color_space", "color_range")} if video else None,
        "audio": {key: audio.get(key) for key in ("codec_name", "sample_rate", "channels", "channel_layout")} if audio else None,
        "checks": checks,
        "segments": segments,
        "notes": profile["source"],
    }


def render_markdown(report: dict) -> str:
    lines = [
        f"# Delivery QC — {Path(report['input']).name}",
        "",
        f"- profile: `{report['profile']}` ({report['profile_label']})",
        f"- result: **{report['result']}** — PASS {report['summary']['PASS']} / WARN {report['summary']['WARN']} / FAIL {report['summary']['FAIL']} / SKIP {report['summary']['SKIP']}",
        f"- duration: {report['duration_s']} s | size: {report['size_bytes']} B",
        f"- sha256: `{report['sha256']}`",
        f"- generated: {report['generated_at']}",
        "",
        "| id | status | measured | expected | detail |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in report["checks"]:
        measured = json.dumps(item["measured"], ensure_ascii=False) if isinstance(item["measured"], dict) else item["measured"]
        expected = json.dumps(item["expected"], ensure_ascii=False) if isinstance(item["expected"], dict) else item["expected"]
        lines.append(f"| {item['id']} | {item['status']} | {measured} | {expected} | {item['detail']} |")

    for key in ("black", "freeze", "silence"):
        segments = report["segments"].get(key) or []
        if segments:
            lines += ["", f"## {key} segments", "```json", json.dumps(segments, ensure_ascii=False), "```"]

    lines += ["", "## Sources", ""]
    for key, value in report["notes"].items():
        lines.append(f"- {key}: {value}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pre-delivery QC for finished episodes (read-only). "
                                                 "Exit codes: 0 PASS | 10 WARN | 20 FAIL | 30 ERROR.")
    parser.add_argument("--input", required=True, help="finished media file")
    parser.add_argument("--profile", default="house_vertical", choices=sorted(PROFILES))
    parser.add_argument("--json", help="write JSON report here")
    parser.add_argument("--md", help="write Markdown report here")
    parser.add_argument("--ffmpeg", help="ffmpeg executable (default: PATH)")
    parser.add_argument("--ffprobe", help="ffprobe executable (default: PATH)")
    args = parser.parse_args(argv)

    path = Path(args.input)
    if not path.is_file():
        print(f"ERROR: input not found: {path}", file=sys.stderr)
        return 30
    try:
        ffmpeg = which_tool("ffmpeg", args.ffmpeg)
        ffprobe = which_tool("ffprobe", args.ffprobe)
        report = build_report(path, args.profile, ffmpeg, ffprobe)
    except Exception as exc:  # measurement failure must be loud, not a fake PASS
        print(f"ERROR: {exc}", file=sys.stderr)
        return 30

    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.md:
        Path(args.md).write_text(render_markdown(report), encoding="utf-8")
    if not args.json:
        print(json.dumps({k: report[k] for k in ("result", "summary", "profile", "duration_s", "sha256")}, ensure_ascii=False, indent=2))
    if args.json or args.md:
        print(f"{report['result']}: {report['summary']} -> {args.json or args.md}")

    return {"PASS": 0, "WARN": 10, "FAIL": 20}[report["result"]]


if __name__ == "__main__":
    sys.exit(main())