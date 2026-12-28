#!/usr/bin/env python3
"""Measure the framing of a render against the keyframe it was conditioned on (F47).

`h3_cutdiff.py` and `h3_camera_lock.py` both compare delivered frames with each other, so a take that is
internally rock-steady while being a different shot than its input reads `ok` + `locked`. ep05 s007 is
exactly that case: the G3 keyframe is a wide two-man counter shot, the render sits 1.696x tighter, and
cutdiff (max 2.21 inside the window) plus camera_lock (scale 0.9995-1.0012) both passed it.

The ruler is one ORB + RANSAC partial-affine from the keyframe to a delivered frame. Six other ep05 shots
measure scale 0.999-1.000 with 396-1941 inliers, so the kept cluster is tight and far from the one
reframe. s007 fitted with only 58 inliers, which is why a weak fit is reported `unmeasured` rather than
being allowed to claim either verdict - the same 58-point fit is what a genuinely fine blank-paper frame
returns.

Thresholds: `--max-scale-dev 0.05` and `--max-rot-dev 1.0` reuse the h3_camera_lock defaults so the two
tools cannot disagree about what "same framing" means. `--min-inliers 100` sits well below the kept
cluster (396 minimum) and above the only measured reframe (58). `--min-kept 2` is the agreeing-fit floor.
`--spread-tol 0.10` only words the reported range; the split between a one-off recomposition and a camera
move comes from where the deviation sits, because s007 already measured 1.6965 at n2 (then
1.6926/1.6457/1.6755, a spread of 0.051) while ep05 s005 started at 1.0001 and ramped to 1.0779 by n84 -
a tolerance applied to the spread alone called that ramp static.

That inlier floor also means s007 itself exits `unmeasured`, not `reframed`. The reframe is visible on the
side-by-side sheet; the 23-58 point fits are not the evidence for it, so the spread line prints the range
without interpreting it. Either way the shot blocks a `kept` requirement, which is what the G4 step needs.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np


def keyframe_for(video: Path) -> Path | None:
    """04_video/epNN/<shot>_h3.mp4 -> 03_keyframes/epNN/<shot>.png, the layout the pipeline writes.

    Returns None instead of searching: a keyframe found by glob could be a superseded take, and comparing
    a render against the wrong still is worse than not measuring.
    """
    ep = video.parent.name
    if video.parent.parent.name != "04_video" or not ep.startswith("ep"):
        return None
    stem = video.stem
    for suffix in ("_h3", "_v2", "_v3"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    return video.parent.parent.parent / "03_keyframes" / ep / f"{stem}.png"


def orb_affine(ref: np.ndarray, frame: np.ndarray) -> dict:
    g0 = cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY)
    g1 = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    det = cv2.ORB_create(4000)
    k0, d0 = det.detectAndCompute(g0, None)
    k1, d1 = det.detectAndCompute(g1, None)
    if d0 is None or d1 is None:
        return {"note": "no descriptors"}
    good = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False).knnMatch(d0, d1, k=2)
    pts0, pts1 = [], []
    for pair in good:
        if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance:
            pts0.append(k0[pair[0].queryIdx].pt)
            pts1.append(k1[pair[0].trainIdx].pt)
    if len(pts0) < 8:
        return {"matches": len(pts0), "note": "too few matches for an affine"}
    m, inliers = cv2.estimateAffinePartial2D(np.float32(pts0), np.float32(pts1),
                                             method=cv2.RANSAC, ransacReprojThreshold=3.0)
    if m is None:
        return {"matches": len(pts0), "note": "affine estimate failed"}
    return {"matches": len(pts0), "inliers": int(inliers.sum()),
            "scale": round(float(np.hypot(m[0, 0], m[0, 1])), 4),
            "dx": round(float(m[0, 2]), 1), "dy": round(float(m[1, 2]), 1),
            "rot_deg": round(float(np.degrees(np.arctan2(m[1, 0], m[0, 0]))), 2)}


def decide(r: dict, max_scale_dev: float, max_rot_dev: float, min_inliers: int) -> dict:
    if "scale" not in r:
        return {"verdict": "unmeasured", "why": [r.get("note", "no affine fit")]}
    if r["inliers"] < min_inliers:
        return {"verdict": "unmeasured",
                "why": [f"inliers {r['inliers']} < {min_inliers}，拟合点太少，scale {r['scale']:.3f} 不可信"]}
    why = []
    if abs(r["scale"] - 1.0) > max_scale_dev:
        why.append(f"scale_dev {abs(r['scale'] - 1.0):.3f}")
    if abs(r["rot_deg"]) > max_rot_dev:
        why.append(f"rot {r['rot_deg']:+.2f}deg")
    return {"verdict": "reframed" if why else "kept", "why": why}


def shot_verdict(verdicts: list[str], min_kept: int) -> str:
    """Collapse per-probe verdicts into one. A reframe anywhere wins; otherwise the shot needs `min_kept`
    trusted fits that agree, because a single frame has no spread - the same floor h3_camera_lock uses."""
    if "reframed" in verdicts:
        return "reframed"
    return "kept" if verdicts.count("kept") >= min_kept else "unmeasured"


def spread_note(probes: list[dict], spread_tol: float) -> str:
    """Report the scale range and say what its shape means, using the probe verdicts as the only authority.

    Re-deriving a claim from the numbers is what made this tool contradict itself: ep05 s005 probed
    1.0001/1.0143/1.0479/1.0779, a spread under the 0.10 tolerance, so a tolerance-only rule called it
    static while the same line's verdict said `reframed`. Where the deviation sits separates the two shapes
    without a new threshold - a recomposition is already wrong in the first probe, a camera move starts
    correct and drifts. Thin fits are excluded from the claim entirely: a blank-paper frame also measures a
    beautifully constant scale.
    """
    scales = [p["scale"] for p in probes if "scale" in p]
    if len(scales) < 2:
        return ""
    trusted = [p for p in probes if "scale" in p and p["verdict"] != "unmeasured"]
    span = f"{min(scales):.3f}-{max(scales):.3f}，跨度 {max(scales) - min(scales):.3f}"
    if len(trusted) < 2:
        return f"scale {span}（可用仿射拟合只有 {len(trusted)} 帧，<2，不据此判定，见逐行 verdict）"
    if not any(p["verdict"] == "reframed" for p in trusted):
        return f"scale 取景恒定（{span}）= 全程与关键帧同取景，无运镜"
    if trusted[0]["verdict"] == "reframed":
        return f"scale 取景恒定（{span}）= 起点即另一景别：一次性重新取景，不是运镜"
    tail = "逐帧变化" if max(scales) - min(scales) > spread_tol else "后段偏离"
    return (f"scale {tail}（{span}）= n2 与关键帧同景别、后段偏离：过程中有运镜或漂移，"
            "先跑 h3_cutdiff.py 定性")


def read_frame(video: str, idx: int):
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise SystemExit(f"cannot open {video}")
    cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
    ok, frame = cap.read()
    cap.release()
    return frame if ok else None


def emit(text: str) -> None:
    """Print without dying on a console that cannot encode the advisory (F54).

    The Chinese lines are the ones that explain a verdict, and a redirected stdout falls back to cp1252
    on Windows, so print() raised UnicodeEncodeError while h3_camera_lock was reporting s007 as
    not_locked. Unencodable text goes out as UTF-8 bytes instead of killing the run.
    """
    try:
        print(text)
    except UnicodeEncodeError:
        sys.stdout.buffer.write((text + "\n").encode("utf-8", "replace"))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("video", nargs="+", help="rendered mp4 files")
    ap.add_argument("--at", default="2,30,60,90",
                    help="comma separated frame indices to probe (default: n2,n30,n60,n90, which is the "
                         "minimum that can satisfy the --min-kept 2 floor)")
    ap.add_argument("--sheet-dir", help="write <shot>_kf_vs_n<frame>.png side-by-side sheets here")
    ap.add_argument("--max-scale-dev", type=float, default=0.05)
    ap.add_argument("--max-rot-dev", type=float, default=1.0)
    ap.add_argument("--min-inliers", type=int, default=100)
    ap.add_argument("--min-kept", type=int, default=2,
                    help="trusted agreeing probes needed before the shot may be called kept; one fit has no "
                         "spread, which is the same floor h3_camera_lock uses for its anchor route")
    ap.add_argument("--spread-tol", type=float, default=0.10)
    ap.add_argument("--json", help="write every report into this json file")
    return ap


def parse_probes(at: str) -> list[int]:
    return sorted({int(p) for p in at.split(",") if p.strip()})


def main() -> int:
    ap = build_parser()
    args = ap.parse_args()

    probes = parse_probes(args.at)
    if not probes or min(probes) < 0:
        ap.error("--at needs non-negative frame indices")
    if args.min_kept > len(probes):
        ap.error(f"--min-kept {args.min_kept} exceeds the {len(probes)} probes from --at; "
                 "no shot could ever be called kept")

    reports, blocked = [], 0
    for video in args.video:
        vpath = Path(video)
        shot = vpath.stem
        kf_path = keyframe_for(vpath)
        if kf_path is None or not kf_path.exists():
            emit(f"{shot}: UNMEASURED 找不到交付关键帧（期望 "
                  f"{kf_path or '04_video/epNN/../03_keyframes 布局'}），不做 glob 猜测")
            reports.append({"shot": shot, "video": str(vpath), "verdict": "unmeasured",
                            "why": ["keyframe not found"], "probes": []})
            blocked += 1
            continue
        kf = cv2.imread(str(kf_path))
        if kf is None:
            emit(f"{shot}: UNMEASURED 关键帧无法解码 {kf_path}")
            reports.append({"shot": shot, "video": str(vpath), "keyframe": str(kf_path),
                            "verdict": "unmeasured", "why": ["keyframe undecodable"], "probes": []})
            blocked += 1
            continue
        rows = []
        for idx in probes:
            frame = read_frame(str(vpath), idx)
            if frame is None or kf is None:
                rows.append({"frame": idx, "verdict": "unmeasured", "note": "unreadable"})
                continue
            r = orb_affine(kf, frame)
            v = decide(r, args.max_scale_dev, args.max_rot_dev, args.min_inliers)
            rows.append({"frame": idx, **r, **v})
            if "scale" in r:
                emit(f"  n{idx:<4} scale={r['scale']:.4f} dx={r['dx']:+.1f} dy={r['dy']:+.1f} "
                      f"rot={r['rot_deg']:+.2f}deg inliers={r['inliers']} -> {v['verdict']}"
                      + (f" {' '.join(v['why'])}" if v["why"] else ""))
                if v["verdict"] != "kept" and args.sheet_dir:
                    out = Path(args.sheet_dir)
                    out.mkdir(parents=True, exist_ok=True)
                    h, w = frame.shape[:2]
                    pair = np.hstack([cv2.resize(kf, (w // 2, h // 2)), cv2.resize(frame, (w // 2, h // 2))])
                    sheet = str(out / f"{shot}_kf_vs_n{idx}.png")
                    cv2.imwrite(sheet, pair)
                    emit(f"    sheet -> {sheet}")
            else:
                emit(f"  n{idx:<4} UNMEASURED {r.get('note')}")
        verdict = shot_verdict([row["verdict"] for row in rows], args.min_kept)
        note = spread_note(rows, args.spread_tol)
        emit(f"{shot} keyframe={kf_path.name} -> {verdict}" + (f"  {note}" if note else ""))
        blocked += verdict != "kept"
        reports.append({"shot": shot, "video": str(vpath), "keyframe": str(kf_path),
                        "verdict": verdict,
                        "trusted_fits": sum(1 for row in rows
                                            if "scale" in row and row["verdict"] != "unmeasured"),
                        "spread_note": note, "probes": rows})
    emit(f"\nshots={len(reports)} kept={sum(1 for r in reports if r['verdict'] == 'kept')} "
          f"not_kept={blocked}")
    if args.json:
        Path(args.json).write_text(json.dumps({"probe_frames": probes, "shots": reports,
                                              "tolerances": {"max_scale_dev": args.max_scale_dev,
                                                             "max_rot_dev": args.max_rot_dev,
                                                             "min_inliers": args.min_inliers,
                                                             "min_kept": args.min_kept,
                                                             "spread_tol": args.spread_tol}},
                                             ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
