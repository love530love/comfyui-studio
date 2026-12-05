#!/usr/bin/env python3
"""Detect hard cuts inside a generated shot with adjacent-frame mean absolute difference.

Why this exists: ep04 s013 and s017 both failed take 2 the same way. MiniMax H3 escapes a motion it
cannot render at the requested scale by cutting to a different composition mid-shot (s013 cut from
the square-on two-shot into a top-down pen insert at n16, s017 cut the other way at n51). A cut like
that is invisible in a thumbnail strip and it corrupts every other measurement: ORB then reports
scale 0.005-1.4130 and rot +/-176 degrees, which look like catastrophic camera drift but are the
fingerprint of the cut. So this check runs BEFORE any camera-lock or drift measurement.

Reading the numbers: measured on the 13 ep04 take-2 shots (09_logs/take2_cutdiff_all.log), an accepted
continuous shot peaks between 1.7 and 8.6 inside the delivered window — s022 8.6, s021 7.2, s003 5.1 are
the three above 5 — while a real cut is a single isolated spike, 87.8 on s017 and 105.4 on s013. The default
threshold of 20 sits 2.3x above the worst accepted peak and 4.4x below the mildest cut. A spike inside the
used window means the trim is invalid; the longest cut-free trim is (spike frame - 1) / fps.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np


def frame_diffs(video: str) -> tuple[int, list[tuple[int, float]]]:
    """Return the frame count and the mean absolute gray difference between each adjacent pair."""
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise SystemExit(f"cannot open {video}")
    prev = None
    rows: list[tuple[int, float]] = []
    n = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.int16)
        if prev is not None:
            rows.append((n, float(np.abs(gray - prev).mean())))
        prev = gray
        n += 1
    cap.release()
    return n, rows


def report(name: str, video: str, fps: float, trim: float, start: int, threshold: float) -> dict:
    frames, rows = frame_diffs(video)
    end = min(int(round(trim * fps)), frames - 1)
    used = rows[start:end + 1]
    if not used:
        raise SystemExit(f"{name}: used window [{start},{end}] is empty for a {frames} frame video")
    spikes = [(n, d) for n, d in rows if d > threshold]
    inside = [n for n, _ in spikes if start <= n <= end]
    used_peak = max(used, key=lambda r: r[1])
    whole_peak = max(rows, key=lambda r: r[1])
    result = {
        "shot": name,
        "frames": frames,
        "used": [start, end],
        "used_max_frame": used_peak[0],
        "used_max": round(used_peak[1], 2),
        "used_mean": round(float(np.mean([r[1] for r in used])), 3),
        "whole_max_frame": whole_peak[0],
        "whole_max": round(whole_peak[1], 2),
        "spikes": [{"frame": n, "diff": round(d, 1)} for n, d in spikes],
        "cut_in_used": bool(inside),
        "max_cut_free_trim_s": round((min(inside) - 1) / fps, 3) if inside else round((frames - 1) / fps, 3),
    }
    verdict = "FAIL hard cut inside delivered window" if inside else "ok"
    print(f"{name} frames={frames} used=[{start},{end}] "
          f"used_max=d@n{result['used_max_frame']}={result['used_max']:.1f} "
          f"used_mean={result['used_mean']:.2f} "
          f"whole_max=d@n{result['whole_max_frame']}={result['whole_max']:.1f} -> {verdict}")
    print(f"   spikes>{threshold:g}: "
          + (", ".join(f"n{n}={d:.1f}" for n, d in spikes) if spikes else "none"))
    if inside:
        print(f"   longest cut-free trim from frame {start}: {result['max_cut_free_trim_s']}s")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("video", nargs="*", help="mp4 files; with --manifest, the shots named by --only instead")
    ap.add_argument("--manifest", help="videos manifest json keyed by shot id, each entry holding video/fps/trim_seconds")
    ap.add_argument("--only", default="", help="comma separated shot ids to take from the manifest")
    ap.add_argument("--fps", type=float, default=24.0)
    ap.add_argument("--trim", type=float, default=0.0, help="delivered window in seconds; default per entry in the manifest")
    ap.add_argument("--start", type=int, default=2, help="first delivered frame, 0-based")
    ap.add_argument("--threshold", type=float, default=20.0)
    ap.add_argument("--json", help="write every report into this json file")
    args = ap.parse_args()

    jobs: list[tuple[str, str, float]] = []
    if args.manifest:
        man = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        wanted = [s.strip() for s in args.only.split(",") if s.strip()] or sorted(man)
        for sid in wanted:
            entry = man[sid]
            jobs.append((sid, entry["video"], args.trim or float(entry["trim_seconds"])))
    for path in args.video:
        jobs.append((Path(path).stem, path, args.trim or 0.0))
    if not jobs:
        ap.error("give video paths or --manifest")

    bad = 0
    reports = []
    for name, video, trim in jobs:
        if not trim:
            raise SystemExit(f"{name}: no trim window given; pass --trim or use --manifest")
        result = report(name, video, args.fps, trim, args.start, args.threshold)
        reports.append(result)
        bad += result["cut_in_used"]
    if args.json:
        payload = {"threshold": args.threshold, "start": args.start, "fps": args.fps, "shots": reports}
        Path(args.json).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
