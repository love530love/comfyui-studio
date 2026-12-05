#!/usr/bin/env python3
"""顺序解码取帧、定点裁图放大，并导出带原生坐标网格的整帧用于量裁框。

为什么要有这个工具：`cap.set(CAP_PROP_POS_FRAMES)` 定点 seek 与顺序解码不同源，会给错位帧甚至假帧，
ep04 s018 take 4 就因为用它而误判过一次 PASS/FAIL。所以这里只走单趟顺序解码。

裁图前必须先跑 --grid：两次凭整帧缩略图目测坐标，分别裁到了墙面挂图和柜体面板加手肘，坐标口径是
"显示像素"而非"原生像素"。网格图给出每 96px 的数字标签，框要从它上面读，不能靠眼睛估。

越界的框会被夹进帧内并打出 CLAMPED 警告（ep04 s018 第 3 次目测 x1=1490、第 4 次 x1=800 都超过宽 768，
连"正确"那次也是），空框直接报错。夹框只证明坐标读错了，不会把裁错位置的内容纠正回来，所以 --grid
仍是唯一可靠的读坐标方式。

用法:
  python h3_seq_crop.py <video> <out.png> --grid [n ...]
  python h3_seq_crop.py <video> <out.png> --box x0 y0 x1 y1 [--zoom 4] n1 n2 ...
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np


def read_frames(video: str, want: set[int]) -> tuple[dict[int, np.ndarray], int]:
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise SystemExit(f"cannot open {video}")
    got, i = {}, -1
    while True:
        ok, f = cap.read()
        if not ok:
            break
        i += 1
        if i in want:
            got[i] = f
            if len(got) == len(want):
                break
    cap.release()
    if len(got) != len(want):
        print("MISSING", sorted(want - set(got)), f"video has {i + 1} frames")
    return got, i + 1


def clamp_box(box, w, h):
    """Return (clamped box, notes). A box read off a scaled preview is in display pixels, so it routinely
    lands partly outside the native frame; silently cropping to whatever remains looks like a clean result."""
    c = tuple(max(0, min(v, lim)) for v, lim in zip(box, (w, h, w, h)))
    notes = [f"{name} {v}->{cv}" for name, v, cv in zip(("x0", "y0", "x1", "y1"), box, c) if v != cv]
    return c, notes


def grid(frame: np.ndarray, step: int) -> np.ndarray:
    h, w = frame.shape[:2]
    out = frame.copy()
    for x in range(0, w, step):
        cv2.line(out, (x, 0), (x, h), (0, 255, 0), 1)
        cv2.putText(out, str(x), (x + 3, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)
    for y in range(0, h, step):
        cv2.line(out, (0, y), (w, y), (0, 255, 0), 1)
        cv2.putText(out, str(y), (4, y + 30), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("video")
    ap.add_argument("out")
    ap.add_argument("--grid", action="store_true", help="导出原生整帧 + 带数字标签的坐标网格")
    ap.add_argument("--box", nargs=4, type=int, metavar=("X0", "Y0", "X1", "Y1"), help="原生像素裁框")
    ap.add_argument("--zoom", type=float, default=4.0)
    ap.add_argument("--step", type=int, default=96, help="网格间距，单位原生像素")
    ap.add_argument("frames", nargs="*", type=int)
    args = ap.parse_args()

    if not args.frames:
        ap.error("give at least one frame index")
    if not args.grid and not args.box:
        ap.error("give --grid or --box")

    got, total = read_frames(args.video, set(args.frames))
    tiles = []
    for n in args.frames:
        if n not in got:
            continue
        tile = grid(got[n], args.step) if args.grid else got[n]
        if not args.grid:
            h, w = tile.shape[:2]
            (x0, y0, x1, y1), notes = clamp_box(args.box, w, h)
            if notes:
                print(f"n{n}: BOX OUT OF {w}x{h}, CLAMPED: " + ", ".join(notes))
            crop = tile[y0:y1, x0:x1]
            if crop.size == 0:
                raise SystemExit(f"n{n}: box {args.box} selects nothing in a {w}x{h} native frame")
            tile = cv2.resize(crop, (int(crop.shape[1] * args.zoom), int(crop.shape[0] * args.zoom)),
                              interpolation=cv2.INTER_LANCZOS4)
        cv2.putText(tile, f"n{n}", (10, 34), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 255), 2)
        tiles.append(tile)
    if not tiles:
        raise SystemExit(f"none of {args.frames} exist in a {total} frame video")
    row = np.hstack(tiles) if len({t.shape[0] for t in tiles}) == 1 else np.vstack(tiles)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(args.out, row)
    print(args.out, row.shape, "grid" if args.grid else args.box, "frames", args.frames)
    return 0


if __name__ == "__main__":
    sys.exit(main())
