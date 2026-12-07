#!/usr/bin/env python3
"""Refuse an H3 render up front when the card is not free.

H3 fills this card: across the 75 takes recorded in 09_logs/videos_manifest_ep0*.json the sampled total
used lands between 23783 and 24131 MiB of a 24576 MiB device, and every one of those takes started from
a pre-submit reading near 900 MiB. Nothing else can coexist with that, and the render driver had no way
to notice: four ep05 takes (s001/s003/s007/s008) were lost on 2026-12-06 to `wait(prompt_id, 2400)`
sitting through 40 minutes on a card held by another app's model server, then failing without naming the
holder. This script answers one question before the submit - is there `need + headroom` free right now -
and prints the numbers either way.

Run it while ComfyUI is idle. If ComfyUI still holds weights from the previous take the reading includes
them and the verdict is `refuse`; free the card or wait, do not lower `--need-mib` to make it pass.

Holders are reported as pids only, never as bytes: this driver returns `[N/A]` for used_memory on every
compute-app row, so per-process attribution is unavailable and the honest signal is free memory plus the
list of who else has a context on the device. A go verdict with holders is still a go; the pid list is
for naming the process if the render then fails.

An unusable nvidia-smi reply is `unknown` with exit 2, never `go` - treating a silent zero as free would
green-light a render into an occupied card. An empty compute-apps table is the exception: no row means
no holder, which is the state every successful take started from.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

NUM_RE = re.compile(r"(\d+)")


class PreflightError(RuntimeError):
    pass


def parse_mib(text: str) -> int:
    match = NUM_RE.search(text or "")
    if not match:
        raise PreflightError(f"nvidia-smi 输出读不出数字：{text!r}")
    value = int(match.group(1))
    return value // 1024 if "KiB" in text else value


def parse_pids(text: str) -> list[int]:
    pids = []
    for line in (text or "").splitlines():
        head = line.split(",")[0].strip()
        if head.isdigit():
            pids.append(int(head))
    return pids


def decide(total_mib: int, used_mib: int, need_mib: int, headroom_mib: int = 0,
           pids: list[int] | None = None) -> dict:
    free = total_mib - used_mib
    want = need_mib + headroom_mib
    verdict = "go" if free >= want else "refuse"
    relation = ">=" if verdict == "go" else "<"
    return {"verdict": verdict, "total_mib": total_mib, "used_mib": used_mib, "free_mib": free,
            "need_mib": need_mib, "headroom_mib": headroom_mib, "holders": list(pids or []),
            "reason": f"used {used_mib} leaves free {free} {relation} need {need_mib} + headroom {want - need_mib}"}


def _smi(*flags: str, allow_empty: bool = False) -> str:
    try:
        proc = subprocess.run(["nvidia-smi", *flags], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PreflightError(f"nvidia-smi 不可用：{exc}") from exc
    if proc.returncode != 0 or (not proc.stdout.strip() and not allow_empty):
        raise PreflightError(f"nvidia-smi 返回 {proc.returncode}：{(proc.stderr or proc.stdout).strip()[:160]}")
    return proc.stdout


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--need-mib", type=int, default=23000,
                    help="本次渲染需要空出的显存；75 个已记录 take 的峰值区间是 23783-24131")
    ap.add_argument("--headroom-mib", type=int, default=512)
    ap.add_argument("--json", help="把结论写到这里")
    args = ap.parse_args()

    try:
        row = _smi("--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits").splitlines()[0]
        used_s, _, total_s = row.partition(",")
        apps = _smi("--query-compute-apps=pid,used_memory", "--format=csv,noheader", allow_empty=True)
        holders = parse_pids(apps)
        out = decide(parse_mib(total_s), parse_mib(used_s), args.need_mib, args.headroom_mib, holders)
    except PreflightError as exc:
        print(f"[preflight] UNKNOWN: {exc}")
        return 2

    print(f"[preflight] {out['verdict'].upper()}: {out['reason']}  holders={out['holders'] or 'none'}")
    if out["verdict"] == "refuse":
        print("  先释放显存再渲染；本脚本不会终止任何进程。")
    if args.json:
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if out["verdict"] == "go" else 1


if __name__ == "__main__":
    sys.exit(main())
