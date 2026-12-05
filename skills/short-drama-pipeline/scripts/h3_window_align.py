#!/usr/bin/env python3
"""Cross-check every place a shot's delivered window is written down.

Why this exists: the same trim lives in up to five files that nothing keeps in sync. The plan
(`trim_seconds`) is what the prompt compiler reads; the spec (`trim_seconds`, `prompt_sha256`) is the
compiled artifact the renderer submits against; the videos manifest (`trim_seconds`) records what the
render was told; the shotlist (`duration`) is the ONLY thing build_timeline.py consumes; and the
timeline repeats the shotlist. ep04 measured drift in two shots at once: s018 plan 4.8s against
shotlist 3.5s, s017 plan 2.0s against shotlist 3.0s. Both were invisible until the QC read, because a
zero-GPU trim edit touches the plan and nothing downstream. The delivered cut is the timeline number,
so a drift here silently ships the wrong window.

Severity: a plan/spec mismatch means the spec was never recompiled; a shotlist/plan or timeline/plan
mismatch means the edit wins on the render side and loses on the cut side; a manifest prompt_sha256
that differs from the spec means the mp4 on disk was rendered from a different prompt than the plan
now compiles to, so no pixel verdict on it transfers to the current plan. A manifest trim mismatch
alone is expected after a trim-only edit (generate_videos_ep04.py copies the raw 124 frame file and
only records the number), so it is a WARN, not a FAIL.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml


def load_plans(dirn: Path) -> dict[str, dict]:
    out = {}
    for f in sorted(dirn.glob("*.yaml")):
        d = yaml.safe_load(f.read_text(encoding="utf-8"))
        if isinstance(d, dict) and "trim_seconds" in d:
            out[d.get("shot", f.stem)] = {"trim": float(d["trim_seconds"])}
    return out


def load_specs(dirn: Path) -> dict[str, dict]:
    out = {}
    for f in sorted(dirn.glob("*.spec.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        out[d.get("shot", f.stem[:-len(".spec")])] = {
            "trim": float(d["trim_seconds"]),
            "psha": d.get("prompt_sha256", ""),
            "last_beat": d.get("beats_last_end_s"),
            "frames": d.get("length_frames"),
        }
    return out


def load_shotlist(f: Path) -> dict[str, dict]:
    data = yaml.safe_load(f.read_text(encoding="utf-8"))
    out = {}
    for scene in data.get("scenes", []):
        for shot in scene.get("shots", []):
            out[shot["id"]] = {"dur": float(shot["duration"])}
    return out


def load_manifest(f: Path) -> dict[str, dict]:
    man = json.loads(f.read_text(encoding="utf-8"))
    return {
        sid: {"trim": float(e["trim_seconds"]), "psha": e.get("prompt_sha256", "")}
        for sid, e in man.items()
    }


def load_timeline(f: Path) -> dict[str, dict]:
    tl = json.loads(f.read_text(encoding="utf-8"))
    return {s["id"]: {"dur": float(s["duration"])} for s in tl.get("shots", [])}


def check(sid: str, plan, spec, shot, man, tl, spec_meta: dict, fps: float, tol: float) -> tuple[list[str], list[str]]:
    """Return (fails, warns) for one shot's window row."""
    fails: list[str] = []
    warns: list[str] = []
    truth = plan if plan is not None else spec
    if truth is None:
        return fails, warns

    def off(a, b):
        return a is not None and b is not None and abs(a - b) > tol

    if off(plan, spec):
        fails.append(f"spec trim {spec} != plan {plan}: spec was not recompiled")
    if off(shot, truth):
        fails.append(f"shotlist cut {shot}s but the render window is {truth}s")
    if off(tl, truth):
        fails.append(f"timeline {tl}s != plan {truth}s")
    if off(man, truth):
        warns.append(f"manifest trim {man} predates the plan value {truth} (the copy is raw frames, re-cutting is free)")
    psha = spec_meta.get("psha", "")
    if psha and man and spec_meta.get("man_psha") and psha != spec_meta["man_psha"]:
        fails.append(f"rendered prompt_sha256 {spec_meta['man_psha'][:12]} != compiled {psha[:12]}")
    frames = spec_meta.get("frames")
    if frames and truth * fps > float(frames) + 0.001:
        fails.append(f"trim {truth}s exceeds {frames} frames = {float(frames) / fps:.3f}s")
    lb = spec_meta.get("last_beat")
    if lb is not None and not float(lb) < truth:
        fails.append(f"DD-15: last beat ends at {lb} but trim is {truth}; trim must be strictly greater")
    return fails, warns


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--shotlist", help="shotlist yaml (scenes[].shots[].duration)")
    ap.add_argument("--plans", help="prompt6 plans dir holding <shot>.yaml")
    ap.add_argument("--specs", help="prompt6 spec dir holding <shot>.spec.json")
    ap.add_argument("--manifest", help="videos manifest json keyed by shot id")
    ap.add_argument("--timeline", help="built timeline json (shots[].duration)")
    ap.add_argument("--only", default="", help="comma separated shot ids; default every shot in --shotlist")
    ap.add_argument("--fps", type=float, default=24.0)
    ap.add_argument("--tol", type=float, default=0.001, help="seconds of allowed disagreement")
    ap.add_argument("--json", help="write the whole table into this json file")
    args = ap.parse_args()

    if not any([args.shotlist, args.plans, args.specs, args.manifest, args.timeline]):
        ap.error("give at least one source")

    sources = []
    if args.plans:
        sources.append(("plan", load_plans(Path(args.plans))))
    if args.specs:
        sources.append(("spec", load_specs(Path(args.specs))))
    if args.shotlist:
        sources.append(("shotlist", load_shotlist(Path(args.shotlist))))
    if args.manifest:
        sources.append(("manifest", load_manifest(Path(args.manifest))))
    if args.timeline:
        sources.append(("timeline", load_timeline(Path(args.timeline))))

    wanted = [s.strip() for s in args.only.split(",") if s.strip()]
    order = list(sources[0][1]) if wanted else next(
        (ids for name, ids in sources if name == "shotlist"), sorted({k for _, ids in sources for k in ids}))
    if wanted:
        order = wanted

    vals: dict[str, dict] = {sid: {} for sid in order}
    loaded = {name for name, _ in sources}
    for name, table in sources:
        for sid in order:
            if sid in table:
                vals[sid][name] = table[sid]

    header = f"{'shot':<12} {'plan':>6} {'spec':>6} {'shotlist':>9} {'manifest':>9} {'timeline':>9}  verdict"
    print(header)
    print("-" * len(header))
    bad = 0
    reports = []
    for sid in order:
        got = vals[sid]
        plan = got.get("plan", {}).get("trim")
        spec = got.get("spec", {}).get("trim")
        shot = got.get("shotlist", {}).get("dur")
        man = got.get("manifest", {}).get("trim")
        tl = got.get("timeline", {}).get("dur")
        meta = got.get("spec", {})
        meta = {**meta, "man_psha": got.get("manifest", {}).get("psha", "")}
        fails, warns = check(sid, plan, spec, shot, man, tl, meta, args.fps, args.tol)
        if plan is not None or spec is not None:
            if "shotlist" in loaded and shot is None:
                fails.append("in the plan but absent from the shotlist; build_cut reads duration and would raise")
            if man is not None:
                a, b = meta.get("psha", ""), meta.get("man_psha", "")
                if not a and not b:
                    fails.append("prompt_sha256 recorded in neither spec nor manifest, so nothing backs the pixel")
                elif not a or not b:
                    fails.append(f"only one side records prompt_sha256 (spec {a[:12] or '-'}, manifest {b[:12] or '-'})")
        verdict = "FAIL " + "; ".join(fails) if fails else ("warn" if warns else "ok")
        for w in warns:
            print(f"{sid:<12}   warn: {w}")
        bad += bool(fails)
        cells = [("-" if v is None else f"{v:g}") for v in (plan, spec, shot, man, tl)]
        print(f"{sid:<12} {cells[0]:>6} {cells[1]:>6} {cells[2]:>9} {cells[3]:>9} {cells[4]:>9}  {verdict}")
        reports.append({"shot": sid, "plan": plan, "spec": spec, "shotlist": shot, "manifest": man,
                        "timeline": tl, "fails": fails, "warns": warns})
    print(f"\nshots={len(order)} drift={bad} sources=" + ",".join(name for name, _ in sources))
    if args.json:
        Path(args.json).write_text(json.dumps({"tol": args.tol, "fps": args.fps, "shots": reports},
                                              ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
