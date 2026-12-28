#!/usr/bin/env python3
"""Measure camera lock across a delivered window, with a low-texture fallback.

Two mechanisms, chosen by the match count: ORB + RANSAC affine gives scale / dx / dy / rot against a
reference frame, which is what a locked-off shot should pin near 1 / 0 / 0 / 0. On low-texture frames
(blank paper, flat counter tops) ORB returns garbage such as rot -100 degrees with 22 matches, so below
`--low-matches` the ORB numbers are discarded and the script reports four 240px corner template
displacements instead — corner blocks are usually static background. A shot with fewer than two usable fits
takes the same route even when every match count is high: a single frame has no spread, and a loop over
nothing is how a shot that visibly jumps reports locked.

Order matters: this tool says a shot is not locked, it does not say why, and it deliberately does not
guess. Extreme scale or rotation has two opposite fixes — a real push-in is accepted as PASS(注), a cut
needs a new take — and the only cheap discriminator is adjacent-frame difference, which is
h3_cutdiff.py. Corner-template stability is not that discriminator, see the measured spread below. Run
cutdiff first; this script only prints the ranges to interpret.

Defaults come from the accepted ep04 batch, measured in 09_logs/camera_lock_ep04.json and re-read 2026-12-05.
ORB route, the nine accepted high-texture shots (s001/s003/s008/s010/s011/s018/s020/s022/s024): scale
deviation <=0.0176, |dx| <=12.9, |dy| <=26.9, |rot| <=0.36; the limits add margin. Vertical wander is much
larger than horizontal because H3 lets a locked frame creep downward.
Anchor route has one accepted sample, s012 (blank paper): |dx| <=1, |dy| <=3 at conf 0.997, while the three
movers measure |dx| 321-502 (s013/s017/s021), so `--anchor-shift 40` sits between the two clusters. The route
is looser than the ORB fit because a corner can read conf 0.995 and still shift 26px (s017 n32).
`--anchor-texture 3` exists because a flat block self-matches: a solid-color test video reports eight rows
of `dx=+0 dy=+0 conf=1.000`, which is a perfect score for measuring nothing. The flattest real ep04 corner
measures std 8.6, so the floor separates the two without touching a real shot; unmeasurable shots exit 1 as
`unmeasured`, never as locked.

Cut versus push-in: corner-template confidence spread is NOT a discriminator and this script does not try.
Measured 2026-12-05 on 09_logs/anchor_spread_ep04.txt: the confirmed cut s017 spreads 0.054 while the
confirmed push-in s021 spreads 0.102, i.e. the ordering is even inverted, and the accepted static s012
spreads 0.002. Run h3_cutdiff.py to tell the two apart; this script only prints the ranges to interpret.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np


def frames(video: str, want: list[int]) -> dict[int, np.ndarray]:
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise SystemExit(f"cannot open {video}")
    want_set, got, n = set(want), {}, 0
    while True:
        ok, f = cap.read()
        if not ok:
            break
        if n in want_set:
            got[n] = f
            if len(got) == len(want_set):
                break
        n += 1
    cap.release()
    return got


def roi_mask(shape, roi) -> np.ndarray | None:
    """All-or-nothing detection mask for --roi: ORB only sees keypoints inside the rectangle, so a subject
    who fills a close frame stops dragging the affine fit."""
    if roi is None:
        return None
    x, y, w, h = roi
    m = np.zeros(shape[:2], np.uint8)
    m[y:y + h, x:x + w] = 255
    return m


def orb_drift(fr: dict, idxs: list[int], top: int, min_matches: int,
              roi: tuple[int, int, int, int] | None = None) -> list[tuple[int, str, int]]:
    ref = fr.get(idxs[0])
    if ref is None:
        return []
    orb = cv2.ORB_create(3000)
    mask = roi_mask(ref.shape, roi)
    g0 = cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY)
    k0, d0 = orb.detectAndCompute(g0, mask)
    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    rows: list[tuple[int, str, int]] = []
    for i in idxs[1:]:
        f = fr.get(i)
        if f is None:
            continue
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        k, d = orb.detectAndCompute(g, mask)
        if d is None:
            rows.append((i, "no_descriptors", 0))
            continue
        m = sorted(bf.match(d0, d), key=lambda x: x.distance)[:top]
        if len(m) < min_matches:
            rows.append((i, "insufficient_matches", len(m)))
            continue
        p0 = np.float32([k0[a.queryIdx].pt for a in m]).reshape(-1, 1, 2)
        p1 = np.float32([k[b.trainIdx].pt for b in m]).reshape(-1, 1, 2)
        M, _ = cv2.estimateAffinePartial2D(p0, p1, method=cv2.RANSAC, ransacReprojThreshold=3.0)
        if M is None:
            rows.append((i, "ransac_failed", len(m)))
            continue
        s = float(np.hypot(M[0, 0], M[0, 1]))
        rot = float(np.degrees(np.arctan2(M[1, 0], M[0, 0])))
        rows.append((i, f"scale={s:.4f} dx={M[0, 2]:+.2f} dy={M[1, 2]:+.2f} rot={rot:+.2f}deg", len(m)))
    return rows


def parse_row(row: str) -> dict:
    return {kv.split("=")[0]: kv.split("=")[1] for kv in row.split()}


def probes_of(rows: list[tuple[int, str, int]], anchor: dict | None = None) -> list[dict]:
    """Per-frame numbers as data, not as the display string.

    drift_budget can only bind a tolerance to a field it can read; `orb[].row` kept the affine in text,
    so every camera variable settled UNMEASURED even on shots the tool had judged locked.
    """
    fits = [(i, r, c) for i, r, c in rows if r.startswith("scale=")]
    src = fits or [(i, r, 0) for i, r in (anchor or {}).get("rows") or []]
    probes = []
    for i, r, c in src:
        d = parse_row(r)
        probe = {"frame": i, "matches": c}
        for field, name in (("scale", "scale"), ("dx", "dx"), ("dy", "dy"), ("rot", "rot_deg")):
            if field in d:
                probe[name] = float(d[field].replace("deg", ""))
        probes.append(probe)
    return probes


def low_texture(rows: list[tuple[int, str, int]], threshold: int) -> bool:
    """Any frame that failed to produce an affine fit, or whose best fit used too few matches, makes the
    ORB numbers meaningless. Trusting them reported the accepted, blank-paper s012 as not locked."""
    counts = [c for _, r, c in rows if r.startswith("scale=")]
    return not rows or any(not r.startswith("scale=") for _, r, _ in rows) or min(counts, default=0) < threshold


def ranges(parsed: list[tuple[int, dict, int]]) -> str:
    """Factual spread only. Naming a shape here would be a guess: see the docstring on cut vs zoom."""
    scale = [float(d["scale"]) for _, d, _ in parsed]
    rot = [abs(float(d["rot"].replace("deg", ""))) for _, d, _ in parsed]
    dx = [abs(float(d["dx"])) for _, d, _ in parsed]
    dy = [abs(float(d["dy"])) for _, d, _ in parsed]
    return (f"scale {min(scale):.3f}-{max(scale):.3f}, |rot| up to {max(rot):.2f}deg, "
            f"|dx| up to {max(dx):.0f}, |dy| up to {max(dy):.0f}")


def prefer_anchor(low: bool, parsed: list) -> bool:
    """A single usable fit has no spread, so the ORB branch would compare nothing and print locked. It fires
    when the delivered window collapses to one or two decodable samples; `anchor_claimable` then refuses the
    claim instead. Reproduced by --trim 0.08 on ep04 s012 (used=[2,2], samples=1) and by
    tests/test_h3_camera_lock.py::test_one_usable_fit_leaves_the_orb_route."""
    return low or len(parsed) < 2


def anchor_lock(fr: dict, idxs: list[int], corner: int) -> tuple[str, float, float, list[tuple[int, str]]]:
    """Four corner templates from the reference frame, matched into every later sampled frame.

    Also returns the chosen template's own gray-level standard deviation, which is the honesty check: a flat
    block (blank paper, dark wall) self-matches at conf 1.000 with dx=dy=0 in every frame, so it reads as a
    perfectly locked camera while measuring nothing. Mean confidence is taken over the later frames only;
    including the reference frame injects a constant 1.0 and inflates a weak corner.
    """
    ref = fr[idxs[0]]
    h, w = ref.shape[:2]
    s = min(corner, w // 2, h // 2)
    g0 = cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY)
    boxes = {"tl": (0, 0), "tr": (w - s, 0), "bl": (0, h - s), "br": (w - s, h - s)}
    cands = {k: (g0[y:y + s, x:x + s], (x, y)) for k, (x, y) in boxes.items()}
    maps = {i: {k: cv2.matchTemplate(cv2.cvtColor(fr[i], cv2.COLOR_BGR2GRAY), t, cv2.TM_CCOEFF_NORMED)
                for k, (t, _) in cands.items()} for i in idxs if i in fr}
    later = [i for i in idxs[1:] if i in maps]
    # A collapsed window has nothing to match into; the empty mean would be NaN, which is not even valid JSON.
    scores = {k: float(np.mean([maps[i][k].max() for i in later])) if later else 0.0 for k in cands}
    best = max(scores, key=lambda k: scores[k])
    x0, y0 = cands[best][1]
    rows = []
    for i in idxs[1:]:
        if i not in maps:
            continue
        _, mx, _, loc = cv2.minMaxLoc(maps[i][best])
        rows.append((i, f"dx={loc[0] - x0:+d} dy={loc[1] - y0:+d} conf={mx:.3f}"))
    return best, scores[best], float(cands[best][0].std()), rows


def anchor_claimable(std: float, rows: int, sampled: int, decoded: int, texture: float,
                     min_rows: int) -> list[str]:
    """Reasons the corner route may not claim a lock; empty means it may. One flat corner or one row proves
    nothing, and missing frames mean the window that was asked for was never looked at."""
    why = []
    if std < texture:
        why.append(f"模板灰度标准差 {std:.2f} < {texture:g}（近平板，自匹配恒为满分）")
    if rows < min_rows:
        why.append(f"只有 {rows} 个可比采样 < {min_rows}")
    if decoded < sampled:
        why.append(f"解码缺帧 {sampled - decoded}")
    return why


def emit(text: str) -> None:
    """Print without dying on a console that cannot encode the advisory (F54).

    The Chinese lines are the ones that explain a failure, and a redirected stdout falls back to cp1252
    on Windows, so print() raised UnicodeEncodeError exactly when h3_camera_lock reported s007 as
    not_locked. Unencodable text goes out as UTF-8 bytes instead of killing the run.
    """
    try:
        print(text)
    except UnicodeEncodeError:
        sys.stdout.buffer.write((text + "\n").encode("utf-8", "replace"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("video", nargs="*", help="mp4 files; with --manifest, the shots named by --only instead")
    ap.add_argument("--manifest", help="videos manifest json keyed by shot id, each holding video/fps/trim_seconds")
    ap.add_argument("--only", default="", help="comma separated shot ids to take from the manifest")
    ap.add_argument("--fps", type=float, default=24.0)
    ap.add_argument("--trim", type=float, default=0.0, help="delivered window in seconds; default per manifest entry")
    ap.add_argument("--start", type=int, default=2, help="reference frame index")
    ap.add_argument("--samples", type=int, default=9)
    ap.add_argument("--corner", type=int, default=240, help="anchor template edge in native pixels")
    ap.add_argument("--top", type=int, default=400, help="best ORB matches fed to RANSAC")
    ap.add_argument("--min-matches", type=int, default=12)
    ap.add_argument("--roi", help="x,y,w,h in native pixels: fit the affine only inside a region known to be "
                                  "static, for close shots whose subject covers most of the frame")
    ap.add_argument("--low-matches", type=int, default=60,
                    help="below this ORB match count the frame is low texture and only the anchor route counts")
    ap.add_argument("--max-scale-dev", type=float, default=0.05)
    ap.add_argument("--max-rot-dev", type=float, default=1.0)
    ap.add_argument("--max-shift-x", type=float, default=20.0)
    ap.add_argument("--max-shift-y", type=float, default=30.0)
    ap.add_argument("--anchor-shift", type=float, default=40.0,
                    help="per-axis px limit for the low-texture corner route, which is noisier than an ORB fit")
    ap.add_argument("--anchor-texture", type=float, default=3.0,
                    help="corner template gray std below this cannot prove a lock; the flattest corner chosen "
                         "on any ep04 shot measures 8.6 (s021), a solid-color block measures 0")
    ap.add_argument("--min-rows", type=int, default=2,
                    help="anchor comparisons needed before the route may claim anything; one row has no spread")
    ap.add_argument("--json", help="write every report into this json file")
    args = ap.parse_args()
    if args.samples < 3:
        ap.error("--samples must be >= 3, otherwise a shot can be reported locked with nothing measured")

    if args.roi:
        parts = [p.strip() for p in args.roi.split(",")]
        if len(parts) != 4 or not all(p.lstrip("-").isdigit() for p in parts):
            ap.error("--roi needs x,y,w,h in native pixels")
        roi = tuple(int(p) for p in parts)
    else:
        roi = None

    jobs: list[tuple[str, str, float]] = []
    if args.manifest:
        man = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        for sid in ([s.strip() for s in args.only.split(",") if s.strip()] or sorted(man)):
            jobs.append((sid, man[sid]["video"], args.trim or float(man[sid]["trim_seconds"])))
    for path in args.video:
        jobs.append((Path(path).stem, path, args.trim or 0.0))
    if not jobs:
        ap.error("give video paths or --manifest")

    bad = 0
    unverified = 0
    reports = []
    for name, video, trim in jobs:
        if not trim:
            raise SystemExit(f"{name}: no trim window given; pass --trim or use --manifest")
        cap = cv2.VideoCapture(video)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        cap.release()
        end = min(int(round(trim * args.fps)), total - 1)
        idxs = sorted({int(round(v)) for v in np.linspace(args.start, end, args.samples)})
        fr = frames(video, idxs)
        rows = orb_drift(fr, idxs, args.top, args.min_matches, roi)
        low = low_texture(rows, args.low_matches)
        emit(f"{name} frames={total} ref=n{idxs[0]} used=[{idxs[0]},{end}] samples={len(idxs)}")
        for i, r, c in rows:
            emit(f"  n{i:<4} matches={c:<4} {r}")
        anchor = None
        moved = []
        unmeasured = []
        parsed = [(i, parse_row(r), c) for i, r, c in rows if r.startswith("scale=")]
        use_anchor = prefer_anchor(low, parsed)
        if len(fr) < len(idxs):
            emit(f"  DECODE SHORTFALL: asked {len(idxs)} frames, got {len(fr)} "
                  f"({sorted(set(idxs) - set(fr))})")
        if idxs[0] not in fr:
            # Without the reference frame there is nothing to measure against, and anchor_lock would KeyError.
            unmeasured.append(f"参考帧 n{idxs[0]} 未能解码，两条路线都无从比对")
            emit(f"  UNMEASURED: {unmeasured[-1]}")
        elif use_anchor:
            emit(f"  ORB 数值不可用（可信仿射拟合 {len(parsed)} 帧，<{args.low_matches} 匹配点或拟合失败，"
                  "见逐行标注），改用四角模板锚点：")
            k, conf, std, arows = anchor_lock(fr, idxs, args.corner)
            anchor = {"corner": k, "mean_conf": round(conf, 3), "template_std": round(std, 2), "rows": []}
            for i, r in arows:
                d = parse_row(r)
                dx, dy = abs(float(d["dx"])), abs(float(d["dy"]))
                if dx > args.anchor_shift or dy > args.anchor_shift:
                    moved.append({"frame": i, "over": [f"anchor_shift {dx:.0f},{dy:.0f}"], "matches": 0})
                    emit(f"    n{i:<4} anchor={k} {r}  NOT LOCKED")
                else:
                    emit(f"    n{i:<4} anchor={k} {r}")
                anchor["rows"].append({"frame": i, "row": r})
            why = anchor_claimable(std, len(arows), len(idxs), len(fr), args.anchor_texture, args.min_rows)
            if why:
                unmeasured.append("锚点路线测不出机位：" + "；".join(why) + "，本报告不判 locked")
                emit(f"  UNMEASURED: {unmeasured[-1]}")
            elif moved:
                emit(f"  锚点位移越界 {len(moved)}/{len(arows)} 个采样（限 {args.anchor_shift:.0f}px）。"
                      " 锚点法只看单块背景，判不了切还是推镜，先跑 h3_cutdiff.py。")
        else:
            for i, d, c in parsed:
                s, rot = float(d["scale"]), float(d["rot"].replace("deg", ""))
                dx, dy = abs(float(d["dx"])), abs(float(d["dy"]))
                why = []
                if abs(s - 1.0) > args.max_scale_dev:
                    why.append(f"scale_dev {abs(s - 1.0):.3f}")
                if abs(rot) > args.max_rot_dev:
                    why.append(f"rot {rot:+.2f}deg")
                if dx > args.max_shift_x or dy > args.max_shift_y:
                    why.append(f"shift {dx:.0f},{dy:.0f}")
                if why:
                    moved.append({"frame": i, "over": why, "matches": c})
            if moved:
                for m in moved:
                    emit(f"  NOT LOCKED n{m['frame']}: " + ", ".join(m["over"]))
                extreme = any(o.startswith(("scale_dev", "rot")) for m in moved for o in m["over"])
                note = f" 幅度={ranges(parsed)}。"
                if extreme:
                    note += " 是推镜还是硬切本脚本判不了（两者修法相反），先跑 h3_cutdiff.py 定性。"
                emit(f"  机位未锁定，{len(moved)}/{len(parsed)} 采样越界。{note}")
                if roi is None:
                    emit("  先复核再重渲：close 镜头里主体占画面大半时，多数特征点在人身上，仿射解会跟着呼吸走。"
                          f" 用 --roi 只量已知静止的一块背景（ep05 s020 全帧报 shift 32，门边列实测 1px）。")
            if len(fr) < len(idxs):
                unmeasured.append(f"ORB 路线解码缺帧 {len(idxs) - len(fr)}，采样不足")
                emit(f"  UNMEASURED: {unmeasured[-1]}")
        verdict = ("unmeasured" if unmeasured and not moved
                   else "not_locked" if moved else ("anchor_locked" if anchor else "locked"))
        bad += bool(moved)
        unverified += bool(unmeasured)
        reports.append({"shot": name, "video": video, "frames": total, "used": [idxs[0], end],
                        "reference": idxs[0], "low_texture": low, "decoded": len(fr), "sampled": len(idxs),
                        "orb": [{"frame": i, "row": r, "matches": c} for i, r, c in rows],
                        "probes": probes_of(rows, anchor),
                        "anchor": anchor, "moved": moved, "unmeasured": unmeasured, "verdict": verdict})
        emit(f"  -> {verdict}")
    emit(f"\nshots={len(jobs)} not_locked={bad} unmeasured={unverified}")
    if args.json:
        Path(args.json).write_text(json.dumps({"fps": args.fps, "shots": reports,
                                              "tolerances": {"max_scale_dev": args.max_scale_dev,
                                                             "max_rot_dev": args.max_rot_dev,
                                                             "max_shift_x": args.max_shift_x,
                                                             "max_shift_y": args.max_shift_y,
                                                             "low_matches": args.low_matches,
                                                             "anchor_shift": args.anchor_shift}},
                                              ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if bad or unverified else 0


if __name__ == "__main__":
    sys.exit(main())
