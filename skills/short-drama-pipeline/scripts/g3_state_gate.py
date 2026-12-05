#!/usr/bin/env python3
"""Require pixel evidence for every state-type G3 acceptance item.

Why this exists: ep04 s011 / s018 were signed `PASS` at G3 on 依据 text that merely restated the
shotlist acceptance items ("纸折两次", "对折两次/上锁/钥匙转一圈"), and neither keyframe actually
showed the folded sheet or the key in the lock. H3 cannot invent a manipulation state that is
absent from the first frame, so both shots failed their G4 take 1 and the rework landed one stage
later than it should have.

The distinction the gate enforces: an object claim ("a paper slip", "one hand") can be read off the
frame at a glance, but a state claim ("folded twice", "locked", "turned a quarter turn") is a claim
about a specific region at a specific scale. A state claim without a crop that shows that region is
an unevidenced claim, so PASS is not allowed on it.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

STATE_PATTERNS = [
    r"折.{0,3}(次|过|痕|叠)", r"对折", r"叠.{0,3}(次|好)",
    r"上锁", r"开锁", r"锁(上|住|好|死)", r"(转|拧)锁",
    r"转.{0,3}(圈|半|一格|到位)", r"拧", r"拉(开|上|出|住)", r"推(开|入|进|一寸|到位)", r"滑(入|出|开|上)",
    r"抽(出|开|起)", r"插(入|进)", r"盖(上|好|住)", r"翻(开|页|到)", r"按(下|住|压|紧|停)", r"撕",
    r"剪(开|断|掉|好)",
    r"卷(起|好)", r"扣(上|好|住)", r"拔(出|开)", r"展开", r"收(拢|起|好)",
    r"fold", r"unfol", r"lock", r"unlock", r"turn(ed|s)?\b", r"slide", r"pull", r"push",
    r"insert", r"open(ed|s)?\b", r"clos(e|ed|ing)", r"press", r"tear", r"twist", r"grip",
]
STATE_RE = re.compile("|".join(STATE_PATTERNS), re.I)

# 这些是「不成状态」的措辞：否定式、或只描述静态外观，要求证据没有意义。
SKIP_RE = re.compile(r"不(拦|动|要|得)|never|no\s+\w")

VERDICT_RE = re.compile(r"^(PASS|FAIL|OK|N/A|降级|待判|待批|待)", re.I)

CLAUSE_SPLIT = re.compile(r"[、；;，,/\n]|；")
EVIDENCE_RE = re.compile(r"([^\s、，；：:()（）\[\]`|\"']+\.(?:png|jpe?g))", re.I)


def clauses(text: str) -> list[str]:
    return [c.strip() for c in CLAUSE_SPLIT.split(str(text)) if len(str(c).strip()) >= 2]


def state_clauses(acceptance: list) -> list[str]:
    out = []
    for item in acceptance or []:
        for c in clauses(item):
            if STATE_RE.search(c) and not SKIP_RE.search(c):
                out.append(c)
    return out


def parse_signoff(path: Path) -> dict[str, str]:
    """G3_QC.md 的 `| 镜 | 判定 | 依据 / 注 |` 表。返回 {sNNN: '判定 || 依据'}。

    只认「逐镜判定」小节：确定性手术表的列序是 镜|手术|备份文件，备份 png 会被误读成证据而放行。
    """
    rows: dict[str, str] = {}
    if not path.exists():
        return rows
    in_table = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            in_table = "逐镜判定" in line
            continue
        if not in_table:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 3:
            continue
        m = re.match(r"^s?(\d{3})$", cells[0])
        if not m or not VERDICT_RE.match(cells[1]):
            continue
        rows[f"s{m.group(1)}"] = " || ".join(cells[1:])
    return rows


def evidence_targets(text: str) -> list[str]:
    found = []
    for m in EVIDENCE_RE.finditer(text or ""):
        tok = m.group(1) or m.group(0)
        tok = tok.strip("()（）,，")
        if tok not in found:
            found.append(tok)
    return found


def resolve(tok: str, roots: list[Path]) -> Path | None:
    name = Path(tok).name
    for root in roots:
        if not root.exists():
            continue
        if root.is_file() and root.name == name:
            return root
        hit = next((p for p in root.rglob(name) if p.is_file()), None)
        if hit:
            return hit
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True, help="order37 project root")
    ap.add_argument("--episode", required=True, help="episode number, e.g. 04")
    ap.add_argument("--signoff", help="override G3_QC.md path")
    ap.add_argument("--json", help="write machine-readable report here")
    args = ap.parse_args()

    project = Path(args.project).expanduser().resolve()
    nn = args.episode.zfill(2)
    shotlist = project / "shotlist" / f"ep{nn}.yaml"
    signoff = project / "03_keyframes" / f"ep{nn}" / "G3_QC.md"
    if args.signoff:
        signoff = Path(args.signoff).expanduser().resolve()
    if not shotlist.exists():
        print(f"[error] missing shotlist {shotlist}", file=sys.stderr)
        return 2

    data = yaml.safe_load(shotlist.read_text(encoding="utf-8"))
    rows = parse_signoff(signoff)
    roots = [project / "03_keyframes" / f"ep{nn}", project / "04_video" / f"ep{nn}"]

    errors: list[str] = []
    warnings: list[str] = []
    if not signoff.exists():
        errors.append(f"G3 签核文件不存在：{signoff}")
    checked = 0

    for scene in data.get("scenes", []):
        for shot in scene.get("shots", []):
            sid = str(shot.get("id", ""))
            key = sid.split("_")[-1] if "_" in sid else sid
            states = state_clauses(shot.get("acceptance"))
            if not states:
                continue
            checked += 1
            row = rows.get(key)
            if row is None:
                errors.append(f"{sid}: 有状态类验收项，但 G3_QC.md 无该镜行 → 未签核")
                continue
            verdict = row.split(" || ")[0]
            if verdict.startswith("FAIL"):
                continue
            toks = evidence_targets(row)
            resolved = []
            for tok in toks:
                p = resolve(tok, roots)
                if p:
                    resolved.append(str(p.relative_to(project)))
                else:
                    warnings.append(f"{sid}: 证据路径找不到文件 {tok}")
            if not resolved:
                errors.append(f"{sid}: 判定 {verdict}，但状态类验收项无落盘证据 "
                              f"({len(states)} 条: {' / '.join(states)})；需 qc 裁图坐标")
            else:
                print(f"[ok] {sid} {verdict} 证据 {len(resolved)} 张覆盖状态项 {len(states)} 条")

    print(f"\n[summary] ep{nn} 状态类验收镜头 {checked} 个，缺证据 {len(errors)} 个，警告 {len(warnings)} 条")
    for e in errors:
        print(f"  ERROR {e}")
    for w in warnings[:12]:
        print(f"  WARN  {w}")

    if args.json:
        Path(args.json).write_text(json.dumps(
            {"episode": nn, "shotlist": str(shotlist), "signoff": str(signoff),
             "state_shots": checked, "errors": errors, "warnings": warnings},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[json] {args.json}")

    return 1 if errors else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
