#!/usr/bin/env python3
"""Resolve a body-side mark against the declared face orientation.

An anchor pins a mark anatomically ("scar on his left cheek"), a shotlist or a plan often pins it in
image space ("疤在画面右侧"). The two vocabularies only agree for one orientation, and nothing in the
pipeline checked which one a shot had. Measured on the ten delivered ep05 keyframes
(09_logs/_qc_ep05_g4/ep05_scar_side_sheet.png, 2026-12-06): with the nose toward image-left the camera
sees the LEFT cheek (s004, s009 — both rendered correctly), with the nose toward image-right it sees the
RIGHT cheek (s016, s018, s020 — the model drew the scar on whichever cheek faced the lens, three retakes
for a wording bug). The rule is the one already signed for ep04 in 04_video/ep04/G4_QC.md:80.

The tool turns one direction into the two derived statements: which cheek the lens sees, and what the
prompt must therefore say (mark on the lens-side cheek, or lens-side cheek clean). It never guesses the
orientation — a shot with no declared facing gets MS-02, not a default, because either guess produces a
rendered mark on the wrong cheek.

For a subject facing the camera the standard mirror applies (their left is image right); that is optics,
not a measurement from this project, so `front` names both the anatomy and the image position instead of
picking one.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

FACINGS = ("image-left", "image-right", "front", "back")
LENS_SIDE = {"image-left": "left", "image-right": "right", "front": "both", "back": "none"}
MIRROR = {"left": "right", "right": "left"}
IMAGE_SIDE_RE = re.compile(
    r"(?:on|to|at)\s+the\s+(?:left|right)\s+(?:side|edge)\s+of\s+the\s+(?:image|frame)"
    r"|image[-\s](?:left|right)|frame[-\s](?:left|right)|(?:画面|镜头)(?:左|右)",
    re.I,
)
PLAN_TEXT_KEYS = ("summary_text", "invariants", "shots", "style", "subjects", "retention")
_SCAR_TOKEN = r"(?:\bscar(?:red|s)?\b|疤)"
_CHEEK = r"(?:\bcheekbone\b|\bcheeks?\b|颊)"
_MARKISH = r"(?:" + _SCAR_TOKEN + r"|\bmarks?\b|\bbare\b|\bclean\b|\bsmooth\b|\bskin\b|痕|光滑|干净)"
# A cheek and a mark have to share a sentence. ep05 s010 says "no mark of any kind" about a document
# pouch and "his cheeks and jaw" about rain, two sentences apart; pairing them across a period asked
# that shot for a facing no cheek in it can use.
_CLAUSE = r"[^.\n]{0,140}?"
MARK_REF_RE = re.compile(
    _SCAR_TOKEN + r"|" + _CHEEK + _CLAUSE + _MARKISH + r"|" + _MARKISH + _CLAUSE + _CHEEK, re.I)


class MarkSideError(ValueError):
    pass


def lens_side(facing: str) -> str:
    facing = (facing or "").strip().lower()
    if facing not in LENS_SIDE:
        raise MarkSideError(f"未知朝向 {facing!r}，可用：{', '.join(FACINGS)}")
    return LENS_SIDE[facing]


def prescribe(feature: dict, facing: str) -> dict:
    side = str(feature.get("side") or "").strip().lower()
    if side not in MIRROR:
        raise MarkSideError(f"标记必须挂在解剖学侧别上（left/right），得到 {side!r}")
    noun = feature.get("noun") or "mark"
    where = f", {feature['path']}" if feature.get("path") else ""
    seen = lens_side(facing)
    visible = seen == "both" or seen == side
    if facing == "front":
        image_side = MIRROR[side]
    elif facing == "back":
        image_side = "none"
    else:
        image_side = facing.split("-")[1] if visible else "none"
    if facing == "front":
        clause = (f"the {noun} sits on the subject's {side} cheek, the cheek on the {image_side} "
                  f"of the frame{where}")
    elif facing == "back":
        clause = f"no cheek faces the lens, the {noun} stays hidden{where}"
    elif visible:
        clause = (f"the {noun} sits on the cheek turned toward the lens{where}; the far cheek stays "
                  "hidden behind the head")
    else:
        clause = (f"the cheek turned toward the lens is clean skin with no {noun}, no line and no "
                  f"shadow; the {noun} stays on the far side, hidden from the lens")
    return {"side": side, "noun": noun, "facing": facing, "lens_side": seen,
            "mark_visible": visible, "image_side": image_side, "clause": clause}


def _plan_text(plan: dict) -> str:
    chunks = []
    for key in PLAN_TEXT_KEYS:
        value = plan.get(key)
        chunks.append(value if isinstance(value, str) else json.dumps(value or [], ensure_ascii=False))
    return "\n".join(chunks)


def in_scope(text: str, features: list[dict], anchor_texts: dict) -> bool:
    """Does this shot actually claim the mark? A global --mark must not invent a claim.

    Two ways in: the plan names the mark outright, or it puts a cheek and a mark word in the same
    sentence ("the cheek shown to camera keeps no mark"); a cheek mentioned beside rain does not
    claim anything. The other way is a subject anchored to a character whose own appearance carries
    the mark noun — the compiler pastes that text into the prompt, so the rendered shot claims the
    mark even when the plan never mentions it.
    """
    if MARK_REF_RE.search(text or ""):
        return True
    nouns = {str(f.get("noun") or "mark").lower() for f in features}
    return any(noun in (body or "").lower() for body in anchor_texts.values() for noun in nouns)


def audit(text: str, features: list[dict], shot_id: str, facing: str | None,
          anchor_texts: dict | None = None) -> list[dict]:
    """Flag image-space wording about a body-side mark; without a facing nothing was resolved."""
    if not features or not in_scope(text, features, anchor_texts or {}):
        return []
    image_wording = bool(IMAGE_SIDE_RE.search(text or ""))
    if not facing:
        detail = ("文本用画面侧向描述身体标记，但该镜没有声明朝向，无法判定镜头看到哪一侧" if image_wording
                  else "该镜带身体标记但没有声明朝向，镜头看到哪一侧未经判定，标记侧别不构成通过证据")
        return [{"shot": shot_id, "id": "MS-02", "severity": "block",
                 "detail": detail,
                 "fix": "在 plan 里加 face_facing: image-left|image-right|front|back"}]
    if not image_wording:
        return []
    findings = []
    for feature in features:
        out = prescribe(feature, facing)
        findings.append({"shot": shot_id, "id": "MS-01", "severity": "block",
                         "detail": f"{out['noun']} 锚定在解剖学 {out['side']}，朝向 {facing} 时镜头看到的是 "
                                   f"{out['lens_side']}；画面侧向措辞会画到错的颊",
                         "fix": out["clause"]})
    return findings


def load_marks(anchors: dict, keys: list[str]) -> list[dict]:
    marks = []
    for group in ("characters", "props", "scenes"):
        for name, entry in (anchors.get(group) or {}).items():
            if keys and name not in keys:
                continue
            if isinstance(entry, dict):
                marks.extend(entry.get("marks") or [])
    return marks


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("plans", nargs="+", help="plan yaml 文件（可多个）")
    ap.add_argument("--anchors", help="prompt6 anchors yaml，读取 characters.*.marks")
    ap.add_argument("--mark", action="append", default=[],
                    help="side=noun[/path=...]，如 left=scar/path=below the eye toward the jaw")
    ap.add_argument("--json", help="把逐镜结论写到这里")
    args = ap.parse_args()

    marks = []
    for item in args.mark:
        side, _, rest = item.partition("=")
        noun, _, path = rest.partition("/path=")
        marks.append({"side": side.strip(), "noun": noun.strip(), "path": path.strip()})
    anchors = {}
    if args.anchors:
        raw = yaml.safe_load(Path(args.anchors).read_text(encoding="utf-8")) or {}
        for group in ("characters", "props", "scenes"):
            for name, entry in (raw.get(group) or {}).items():
                if isinstance(entry, dict):
                    anchors[name] = str(entry.get("appearance") or entry.get("description") or "")
        marks = marks + load_marks(raw, [])
    if not marks:
        raise SystemExit("没有身体标记可核对：anchors 里没有 marks: 块，也没传 --mark")

    reports, blocked = [], 0
    for path in args.plans:
        plan = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        shot = plan.get("shot") or Path(path).stem
        used = {s.get("anchor") for s in plan.get("subjects") or [] if s.get("anchor")}
        scope_text = {k: v for k, v in anchors.items() if k in used}
        findings = audit(_plan_text(plan), marks, shot, plan.get("face_facing"), scope_text)
        blocked += bool(findings)
        reports.append({"shot": shot, "file": str(path), "facing": plan.get("face_facing"),
                        "clauses": [prescribe(m, plan["face_facing"])["clause"]
                                    for m in marks] if plan.get("face_facing") else [],
                        "findings": findings})
        print(f"{shot}: facing={plan.get('face_facing') or '-'} "
              f"{'OK' if not findings else ' / '.join(f['id'] for f in findings)}")
        for finding in findings:
            print(f"  {finding['id']} {finding['detail']}\n  fix: {finding['fix']}")
    print(f"\nplans={len(reports)} blocked={blocked}")
    if args.json:
        Path(args.json).write_text(json.dumps({"marks": marks, "plans": reports},
                                             ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
