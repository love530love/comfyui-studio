#!/usr/bin/env python3
"""Grade a skin mark's *appearance* against the signed still, not its position.

h3_mark_side.py answers which cheek the lens sees. It cannot answer what the cheek looks like there, and
2026-12-07 showed why that needs its own ruler: ep05 s005 carries a bold dark-red slash where the ratified
canon says "a muted beige-grey crease level with the skin". Two absolute colour measurements both failed
to isolate it (whole-face red-pixel fraction 9.33% against an akai control at 18.19%, and +3.3 excess
redness in a box that turned out to be sitting on the ceiling), because scene lighting and rain dominate
any fixed threshold.

So this ruler only compares a frame against the keyframe that was signed for the same shot, inside the same
anchored box. Illumination, colour grade and rain are common to both, and what is left is the mark itself:
how far the reddest pixels pull away from the surrounding skin tone (Lab a*), how much of the cheek that
band covers, and how hard its edge is. A keyframe painted as a soft low-frequency band can still render as
a hard step in the video, which is why the gradient term is separate from the colour term.

A mark box alone is not enough, and 2026-12-07 measured how badly it misleads. On ep05 s005 the delivered
frame's p95 gradient rose 1.89x inside the scar box — an obvious MC-02 — while a clean-skin box 40px away in
the same frame pair rose 9.67x. The shot is a turning head in rain: every box in it gains edges, and only
the box that gains *more* than its neighbour says something about the mark. So `--control` is mandatory at
the CLI and every finding is a difference against the control's own change. The redness term subtracts the
control's redness gain; the step and relief terms subtract the control's ratio.

The relief term (MC-04) exists because s005's real deviation turned out to be darkness, not hue: the mark
measured excess_a 4.5 against a saturation line of 12, i.e. the signed keyframe already satisfies "muted",
while the visible gouge sits in the luminance band. "level with the skin" is a relief claim, so it needs a
relief measurement.

Both boxes are inputs, never guesses. The face band has to be placed per shot — a fixed window measures an
ear or an eyebrow once the subject turns, and a wrong box silently reports a clean cheek; that failure ate a
whole calibration round when a box meant for the scar landed on the eyebrow-temple-ear band and passed.
Place boxes on a coordinate grid over the actual frames first. The `--trim` window is mandatory too: a box
anchored to the keyframe stops being on the anatomy once the head has moved out of frame, and averaging
those frames in measures nothing.

A control box carries the same hazard one level up, and ep05 s020 showed it on 2026-12-07. The same twelve
frames of the same shot gave FAIL MC-04 at 11/12 against an eye-corner/nose-bridge control and PASS at 1/12
against a bare-cheek box, because the nose bridge does not soften and sharpen the way skin does while the
cheek box rose *higher* than the scar box (relief gain 3.3-5.7 against 1.2-3.3) once the mouth swept into it.
A control that is clean in the keyframe is not necessarily clean at frame 83. So check the control's own
`control_relief_gain` series before trusting either verdict, and treat a control-sensitive MC-04 as
undecidable by this ruler: fall back to the rulers that need no reference, i.e. count the elongated dark
ridge inside the corridor directly (`medianBlur` shade field, per-shot) and gate on that.

The third way a box lies is by leaving the mark behind, and until 2026-12-07 this ruler read that as a pass.
Every finding above fires on a *rise*, so when the head turned onto the temple on ep05 s018 take 4 the scar
box went 43.0 -> 17.5 and the shot printed PASS. A control cannot rescue that either: the control flattens
with the head too (0.34-0.46x on the same frames). MC-05 fires on the collapse itself — box relief at or below
half the signed keyframe — and yields UNKNOWN, never PASS. `relief_floor` keeps a box over clean skin from
being blamed for a mark it never held (s007: key relief 5.0, ordinary exposure drift to 0.40x), and the
shot-level floor keeps a single soft-lit frame from voiding a shot. UNKNOWN exits 3 so a caller that only
checks `$?` cannot read "nothing was measured" as "nothing was wrong".
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

TOL = {"sat_a": 12.0, "sat_c": 14.0, "mark_k": 2.5, "step": 8.0, "sat_delta": 6.0, "frac_delta": 0.06,
       "step_gain": 1.0, "relief_gain": 1.0, "relief_collapse": 0.5, "relief_floor": 20.0}
MIN_AREA = 400
EXIT = {"PASS": 0, "FAIL": 1, "UNKNOWN": 3}
FINDING_TEXT = {
    "MC-01": "成片颊部红度显著超过已签关键帧（口径是 muted beige-grey crease level with the skin），且对照盒没有同样变红",
    "MC-02": "关键帧的低频涂抹带在成片里变成硬台阶（梯度跳变），且涨幅明显高于对照盒",
    "MC-03": "盒内可用像素不足，无法判定外观",
    "MC-04": "成片颊部暗度/浮雕显著超过已签关键帧（口径是 crease level with the skin），且对照盒没有同样变深",
    "MC-05": "盒内浮雕塌到关键帧的一半以下：该盒已量不到关键帧上的那条带，常见于主体转出盒外"
             "（颊→颞/耳），此报告不判，不得当作 PASS",
}
KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))


class MarkColorError(ValueError):
    pass


def lab(bgr: np.ndarray) -> np.ndarray:
    if bgr.dtype != np.uint8 or bgr.ndim != 3 or bgr.shape[2] != 3:
        raise MarkColorError(f"需要 BGR uint8 图像，得到 dtype={bgr.dtype} shape={bgr.shape}")
    out = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    out[..., 1:] -= 128.0
    return out


def crop_box(shape, box):
    """Clip a box to the frame and return (x0, y0, x1, y1), or None when nothing usable is left."""
    x, y, w, h = (int(v) for v in box)
    x0, y0 = max(x, 0), max(y, 0)
    x1, y1 = min(x + w, shape[1]), min(y + h, shape[0])
    if x1 <= x0 or y1 <= y0:
        return None
    if (x1 - x0) * (y1 - y0) < MIN_AREA:
        return None
    return x0, y0, x1, y1


def cheek_stats(bgr: np.ndarray, box, tol: dict = TOL) -> dict:
    """Tone of the reddest mark pixels in the box, measured against the skin tone of the same box."""
    cl = crop_box(bgr.shape, box)
    if cl is None:
        return {"n": 0}
    x0, y0, x1, y1 = cl
    region = lab(bgr[y0:y1, x0:x1])
    a0, b0 = region[..., 1], region[..., 2]
    med_a, med_b, med_l = float(np.median(a0)), float(np.median(b0)), float(np.median(region[..., 0]))
    band = a0 >= med_a + tol["mark_k"]
    if not band.any():
        return {"n": int(a0.size), "median_l": med_l, "median_a": med_a, "median_b": med_b,
                "band_a": med_a, "excess_a": 0.0, "band_frac": 0.0, "chroma": 0.0}
    excess_a = float(a0[band].mean() - med_a)
    chroma = float(np.sqrt((a0[band] - med_a) ** 2 + (b0[band] - med_b) ** 2).mean())
    return {"n": int(a0.size), "median_l": med_l, "median_a": med_a, "median_b": med_b,
            "band_a": float(a0[band].mean()), "excess_a": excess_a,
            "band_frac": float(band.mean()), "chroma": chroma}


def tone(stats: dict, tol: dict = TOL) -> str:
    if not stats.get("n"):
        return "unknown"
    if stats["band_frac"] < 0.015:
        return "clean"
    if stats["excess_a"] >= tol["sat_a"] and stats["chroma"] >= tol["sat_c"]:
        return "saturated"
    return "muted"


def edge_step(gray: np.ndarray, box) -> float:
    """95th-percentile gradient magnitude in the box: a level crease hides, a painted-on edge does not."""
    cl = crop_box(gray.shape, box)
    if cl is None:
        return 0.0
    x0, y0, x1, y1 = cl
    g = gray[y0:y1, x0:x1]
    if g.dtype != np.uint8:
        raise MarkColorError(f"需要灰度 uint8，得到 dtype={g.dtype}")
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    return float(np.percentile(np.sqrt(gx * gx + gy * gy), 95))


def relief_depth(bgr: np.ndarray, box) -> float:
    """99th-percentile local lightness deviation: a gouge or a ridge shows here while hue stays put.

    p99 and not p95 because a mark is small by definition. Measured on a synthetic 3x48px gouge in a 60x60
    box: 4% of the pixels carry the deviation, so the 95th percentile lands on flat skin and reports 0.0 —
    a clean read for a frame with a gouge in it. ep05 s005's scar line covers 250 of 4900 box pixels, which
    sits on that same boundary.
    """
    cl = crop_box(bgr.shape, box)
    if cl is None:
        return 0.0
    x0, y0, x1, y1 = cl
    L = cv2.cvtColor(bgr[y0:y1, x0:x1], cv2.COLOR_BGR2LAB)[..., 0]
    resp = np.maximum(cv2.morphologyEx(L, cv2.MORPH_TOPHAT, KERNEL),
                      cv2.morphologyEx(L, cv2.MORPH_BLACKHAT, KERNEL))
    return float(np.percentile(resp, 99))


def _gain(vid: float, key: float) -> float:
    """Change relative to the signed still, floored so a flat box cannot divide by zero."""
    return vid / max(key, 1.0)


def grade(key_bgr: np.ndarray, vid_bgr: np.ndarray, box, tol: dict = TOL, control=None) -> dict:
    """Compare one delivered frame with the signed keyframe over the same cheek box.

    With `control`, every finding becomes a difference against the same change measured in a nearby box
    that holds no mark, which is the only way to tell the mark from the shot.
    """
    cl = crop_box(vid_bgr.shape, box)
    if cl is None or crop_box(key_bgr.shape, box) is None:
        return {"verdict": "UNKNOWN", "box": [int(v) for v in box], "findings": [
            {"code": "MC-03", "text": FINDING_TEXT["MC-03"], "box": [int(v) for v in box]}]}
    if control is not None and (crop_box(vid_bgr.shape, control) is None
                                or crop_box(key_bgr.shape, control) is None):
        return {"verdict": "UNKNOWN", "box": [int(v) for v in box], "findings": [
            {"code": "MC-03", "text": "对照盒不在画面内或可用像素不足，本报告不判", "box": [int(v) for v in control]}]}
    key = cheek_stats(key_bgr, box, tol)
    cur = cheek_stats(vid_bgr, box, tol)
    step_key = edge_step(cv2.cvtColor(key_bgr, cv2.COLOR_BGR2GRAY), box)
    step_vid = edge_step(cv2.cvtColor(vid_bgr, cv2.COLOR_BGR2GRAY), box)
    relief_key = relief_depth(key_bgr, box)
    relief_vid = relief_depth(vid_bgr, box)
    findings = []
    ctl = ctl_step = ctl_relief = relief_gain = None
    if control is not None:
        ctl = {"key": cheek_stats(key_bgr, control, tol), "video": cheek_stats(vid_bgr, control, tol)}
        ctl_step = _gain(edge_step(cv2.cvtColor(vid_bgr, cv2.COLOR_BGR2GRAY), control),
                         edge_step(cv2.cvtColor(key_bgr, cv2.COLOR_BGR2GRAY), control))
        ctl_relief = _gain(relief_depth(vid_bgr, control), relief_depth(key_bgr, control))
        red_gain = (cur["excess_a"] - key["excess_a"]) - (ctl["video"]["excess_a"] - ctl["key"]["excess_a"])
        escalated = (tone(cur, tol) == "saturated" and tone(key, tol) != "saturated"
                     and not (tone(ctl["video"], tol) == "saturated" and tone(ctl["key"], tol) != "saturated"))
        step_gain = _gain(step_vid, step_key) - ctl_step
        relief_gain = _gain(relief_vid, relief_key) - ctl_relief
    else:
        red_gain = cur["excess_a"] - key["excess_a"]
        escalated = tone(cur, tol) == "saturated" and tone(key, tol) != "saturated"
        step_gain = step_vid - step_key
    if red_gain >= tol["sat_delta"] or escalated:
        findings.append({"code": "MC-01", "text": FINDING_TEXT["MC-01"],
                         "key_excess_a": round(key["excess_a"], 2), "video_excess_a": round(cur["excess_a"], 2),
                         "key_chroma": round(key["chroma"], 2), "video_chroma": round(cur["chroma"], 2),
                         "key_band_frac": round(key["band_frac"], 4), "video_band_frac": round(cur["band_frac"], 4)})
    if step_gain >= (tol["step_gain"] if control is not None else tol["step"]):
        findings.append({"code": "MC-02", "text": FINDING_TEXT["MC-02"],
                         "key_step": round(step_key, 1), "video_step": round(step_vid, 1)})
    # A luminance deviation without a control box cannot be blamed on the mark: scene light, rain and a
    # colour grade all move it, which is exactly how s005's "dark red slash" turned out to be a turning head.
    if relief_gain is not None and relief_gain >= tol["relief_gain"]:
        findings.append({"code": "MC-04", "text": FINDING_TEXT["MC-04"],
                         "key_relief": round(relief_key, 1), "video_relief": round(relief_vid, 1)})
    # Every finding above fires on a *rise*. A box that stops containing the mark reads flat, and a flat read
    # looks clean: ep05 s018 take 4 printed PASS after the head turned onto the temple (relief 43.0 -> 17.5).
    # A control box cannot rescue this — measured on the same frames the control flattens with the head too
    # (0.34-0.46x), so the only defensible claim is that this box no longer measures what the signed still
    # put in it. The floor keeps a box that never held a mark out of it: s007's clean-cheek box carries
    # relief 5.0 and drifts to 0.40x on ordinary exposure change.
    relief_ratio = relief_vid / relief_key if relief_key > 0 else None
    collapsed = (relief_key >= tol["relief_floor"] and relief_ratio is not None
                 and relief_ratio <= tol["relief_collapse"])
    if collapsed:
        findings.append({"code": "MC-05", "text": FINDING_TEXT["MC-05"],
                         "key_relief": round(relief_key, 1), "video_relief": round(relief_vid, 1),
                         "relief_ratio": round(relief_ratio, 3),
                         "control_relief_gain": None if ctl_relief is None else round(ctl_relief, 3)})
    return {"verdict": "UNKNOWN" if collapsed else ("FAIL" if findings else "PASS"),
            "box": [int(v) for v in box],
            "control_box": [int(v) for v in control] if control else None,
            "key": key, "video": cur, "key_tone": tone(key, tol), "video_tone": tone(cur, tol),
            "key_step": round(step_key, 1), "video_step": round(step_vid, 1),
            "key_relief": round(relief_key, 1), "video_relief": round(relief_vid, 1),
            "red_gain": round(red_gain, 3), "step_gain": round(step_gain, 3),
            "relief_gain": None if relief_gain is None else round(relief_gain, 3),
            "relief_ratio": None if relief_ratio is None else round(relief_ratio, 3),
            "control": ctl, "control_step_gain": None if ctl_step is None else round(ctl_step, 3),
            "control_relief_gain": None if ctl_relief is None else round(ctl_relief, 3),
            "findings": findings}


def read_frames(video: str, want: list[int]) -> dict[int, np.ndarray]:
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


def sample_idxs(trim: float, fps: float, count: int) -> list[int]:
    last = max(int(round(trim * fps)) - 1, 0)
    if count <= 1:
        return [0]
    return sorted({round(i * last / (count - 1)) for i in range(count)})


def default_floor(samples: int) -> int:
    """Frames that must carry a finding before it can indict the shot.

    Measured on ep05 s005: the same boxes and the same 3.5s window gave FAIL at 12 samples and PASS at 21,
    because one frame whose control box had slid into shadow subtracted into a redness gain. Camera lock
    takes worst-frame-wins because one jump is one cut; appearance drift has no such guarantee, so an
    isolated frame is treated as a streak, not as a mark.
    """
    return max(2, round(samples / 3))


def decide(reports: list[dict], floor: int) -> dict:
    """Fold the per-frame reports into one verdict; MC-03 never fails, it only means nothing was measured.

    The reported frame is the biggest drift among the indicted frames, or among all frames when nothing
    indicts, so two runs over the same frames name the same frame even when one of them passes. Picking the
    first indicted frame instead made a FAIL line and a PASS line print different frames as if they were one
    measurement (see DecideTests, ep05 s020).
    """
    counts: dict[str, int] = {}
    for r in reports:
        for code in {f["code"] for f in r["findings"]} - {"MC-03"}:
            counts[code] = counts.get(code, 0) + 1
    codes = sorted(c for c, n in counts.items() if n >= floor)
    indicted = [r for r in reports if any(f["code"] in codes for f in r["findings"])]
    if "MC-05" in codes:
        # The claim is the box leaving the mark, so the frame that carries it is the flattest read, not the
        # biggest rise; naming another frame would print a near-normal relief next to an unmeasurable verdict.
        worst = min(indicted, key=lambda r: r["relief_ratio"] if r.get("relief_ratio") is not None else 9e9)
    else:
        pick = indicted or [r for r in reports if r["verdict"] == "UNKNOWN"] or reports
        worst = max(pick, key=lambda r: max(r.get("relief_gain") or 0.0, r.get("step_gain") or 0.0))
    verdict = ("UNKNOWN" if "MC-05" in codes else
               "FAIL" if codes else
               "UNKNOWN" if all(r["verdict"] == "UNKNOWN" for r in reports) else "PASS")
    return {"verdict": verdict, "codes": codes, "worst": worst,
            "fail_frames": sum(1 for r in reports if any(f["code"] != "MC-03" for f in r["findings"]))}


def emit(text: str) -> None:
    """Print without dying on a console that cannot encode the advisory (F54)."""
    try:
        print(text)
    except UnicodeEncodeError:
        sys.stdout.buffer.write((text + "\n").encode("utf-8", "replace"))


def parse_box(text: str, opt: str):
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 4 or not all(p.lstrip("-").isdigit() for p in parts):
        raise SystemExit(f"{opt} wants x,y,w,h in native pixels")
    return [int(p) for p in parts]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("keyframe", help="the signed still for this shot")
    ap.add_argument("video", help="the delivered mp4")
    ap.add_argument("--box", required=True, help="x,y,w,h in native pixels over the mark")
    ap.add_argument("--control", required=True, help="x,y,w,h on reference anatomy with no mark in it; it "
                                                     "carries the same box hazard one level up, so read its "
                                                     "control_relief_gain series before trusting either verdict")
    ap.add_argument("--fps", type=float, default=24.0)
    ap.add_argument("--trim", type=float, required=True,
                    help="delivered window in seconds, only where the keyframe framing still holds")
    ap.add_argument("--samples", type=int, default=6)
    ap.add_argument("--min-frames", type=int, help="frames that must carry a finding; default is a third of "
                                                   "--samples, never fewer than 2")
    ap.add_argument("--sat-a", type=float, default=TOL["sat_a"])
    ap.add_argument("--step", type=float, default=TOL["step"])
    ap.add_argument("--json", help="write the per-frame reports here")
    args = ap.parse_args(argv)
    if args.trim <= 0:
        ap.error("--trim wants the verified window in seconds; sampling the whole file averages frames the "
                 "keyframe box is no longer sitting on")
    if args.samples < 3:
        ap.error("--samples must be >= 3, one frame cannot show a drift")

    tol = dict(TOL)
    tol["sat_a"], tol["step"] = args.sat_a, args.step
    box = parse_box(args.box, "--box")
    control = parse_box(args.control, "--control")
    key = cv2.imread(args.keyframe)
    if key is None:
        raise SystemExit(f"cannot read {args.keyframe}")
    want = sample_idxs(args.trim, args.fps, args.samples)
    got = read_frames(args.video, want)
    reports = []
    for idx in want:
        fr = got.get(idx)
        if fr is None:
            reports.append({"frame": idx, "verdict": "UNKNOWN", "findings": [
                {"code": "MC-03", "text": "该帧未能解码"}]})
            continue
        rep = grade(key, fr, box, tol, control)
        rep["frame"] = idx
        reports.append(rep)
    floor = args.min_frames or default_floor(args.samples)
    folded = decide(reports, floor)
    worst = folded["worst"]
    emit(f"{Path(args.video).name} box={box} control={control} frames={want} → {folded['verdict']}"
         f" frame={worst.get('frame')} tone={worst.get('video_tone')}/{worst.get('key_tone')}"
         f" excess_a key/video {worst.get('key', {}).get('excess_a', 0):.1f}/"
         f"{worst.get('video', {}).get('excess_a', 0):.1f}"
         f" step {worst.get('key_step', 0):.1f}/{worst.get('video_step', 0):.1f}"
         f" relief {worst.get('key_relief', 0):.1f}/{worst.get('video_relief', 0):.1f}"
         f" 净涨幅(已减对照) red={worst.get('red_gain')} step={worst.get('step_gain')}"
         f" relief={worst.get('relief_gain')}"
         f" 对照自身 relief={worst.get('control_relief_gain')}"
         f" 盒内浮雕比={worst.get('relief_ratio')}"
         f" findings={','.join(folded['codes']) or '无'}"
         f" 越界帧={folded['fail_frames']}/{len(reports)}（判据需 ≥{floor}）")
    if args.json:
        Path(args.json).write_text(json.dumps({"keyframe": args.keyframe, "video": args.video,
                                               "box": box, "control": control, "trim": args.trim,
                                               "tol": tol, "floor": floor, "verdict": folded["verdict"],
                                               "codes": folded["codes"], "reports": reports},
                                              ensure_ascii=False, indent=1), encoding="utf-8")
    return EXIT[folded["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
