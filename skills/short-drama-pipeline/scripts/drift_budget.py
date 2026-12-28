#!/usr/bin/env python3
"""Reconcile per-shot drift budgets against the gate reports that measured them (F147).

Why this exists: a shot's numeric tolerance is written as prose (`acceptance: ["横摇 ≤1.25x，不越轴"]`)
while the ruler that measures it takes its thresholds as CLI defaults, so a recorded PASS cannot be traced
back to which tolerance was in force. ep05 s007 showed the shape of the hole: `h3_frame_match.py` measured
1.696x framing drift on a shot that two other gates had already passed.

This script binds the three together. It reads the `budget:` block of each shot, the `--json` reports the
gates already emit, and the thresholds the budget pins. It invents no new measurement: a variable with no
ruler is reported `UNBOUND`, a gate that never produced a row is `NO_EVIDENCE`, a gate that says it could
not measure stays `UNMEASURED`, and a run whose thresholds differ from the pinned ones is `TOOL_DRIFT`.
None of those four is a pass. Read-only apart from the two output files.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

PASS_WORDS = {"kept", "locked", "anchor_locked", "ok", "pass", "within_budget"}
UNMEASURED_WORDS = {"unmeasured", "unreadable", "unverified", "insufficient"}


def emit(text: str) -> None:
    """Print without dying on a cp1252 console (F54,复发在本脚本身上).

    The ledger rows are Chinese, and a redirected Windows stdout falls back to cp1252, so the tool died on
    the line naming the over-budget shot - the one moment it has to speak. Same fallback as h3_frame_match.
    """
    try:
        print(text)
    except UnicodeEncodeError:
        sys.stdout.buffer.write((text + "\n").encode("utf-8", "replace"))


def shot_rows(root):
    """Gate reports key their per-shot rows as `shots`; `verdict` is the column all of them share."""
    out = {}
    for row in (root.get("shots") or []) if isinstance(root, dict) else []:
        if isinstance(row, dict) and row.get("shot"):
            out[row["shot"]] = row
    return out


def iter_shots(doc):
    """order37 shotlists key shots under `scenes[].shots`; a bare list and a `shots:` root also work."""
    if isinstance(doc, list):
        return doc
    if not isinstance(doc, dict):
        return []
    for key in ("shots", "list"):
        if isinstance(doc.get(key), list):
            return doc[key]
    out = []
    for scene in doc.get("scenes") or []:
        out.extend(iter_shots(scene))
    return out


def fold_rows(root, shot_id, take=None):
    """Gate reports key rows per delivered take (`ep05_s007_h3`); budgets are written per shot.

    Folding without a named take is what makes a re-shoot invisible, so more than one hit stays a finding.
    """
    hits = []
    for key, row in shot_rows(root).items():
        if key != shot_id and not key.startswith(shot_id + "_"):
            continue
        suffix = "" if key == shot_id else key[len(shot_id) + 1:]
        if take and suffix != take:
            continue
        hits.append((key, row))
    return hits


def worst_deviation(row, tol):
    """Largest signed distance outside the tolerance band over every probe that carries the field."""
    worst, seen = 0.0, False
    for probe in row.get("probes") or []:
        for field, band in (tol or {}).items():
            value = probe.get(field)
            if not isinstance(value, (int, float)) or not isinstance(band, (list, tuple)) or len(band) != 2:
                continue
            seen = True
            lo, hi = float(band[0]), float(band[1])
            worst = max(worst, value - hi if value > hi else lo - value if value < lo else 0.0)
    return round(worst, 6) if seen else None


def check_pins(spec, root, why):
    """A pinned threshold must be echoed by the run that produced the report, or it is unproven."""
    pinned = spec.get("pinned") or {}
    if not pinned:
        return True
    echo = root.get("tolerances") or {}
    if not echo:
        why.append("预算钉了阈值，但报告里没有 tolerances 回声，无法证明当时用的是哪一版")
        return False
    for key, want in pinned.items():
        if key not in echo:
            why.append(f"报告未回声阈值 {key}（预算钉在 {want}）")
        elif echo[key] != want:
            why.append(f"{key}: 预算 {want} ≠ 实测运行 {echo[key]}")
    return not why


def assess_shot(shot_id, budget, evidence):
    """One row per budgeted variable, ordered so the least informative failure is what gets reported."""
    rows = {}
    for var, spec in budget.items():
        if var == "max_drift" or not isinstance(spec, dict):
            continue
        why = []
        ruler = spec.get("ruler")
        if not ruler:
            rows[var] = {"verdict": "UNBOUND", "why": ["该变量没有绑定尺子"]}
            continue
        root = (evidence.get(var) or {}).get(ruler)
        if root is None:
            rows[var] = {"verdict": "NO_EVIDENCE", "ruler": ruler, "residual": None,
                         "why": [f"{ruler} 没有本镜的机检报告"]}
            continue
        hits = fold_rows(root, shot_id, spec.get("take"))
        if not hits:
            rows[var] = {"verdict": "NO_EVIDENCE", "ruler": ruler, "residual": None,
                         "why": [f"{ruler} 的报告里没有 {shot_id}"
                                 + (f" 的 take `{spec['take']}`" if spec.get("take") else "")]}
            continue
        if len(hits) > 1:
            rows[var] = {"verdict": "AMBIGUOUS_TAKE", "ruler": ruler, "residual": None,
                         "takes": sorted(k for k, _ in hits),
                         "why": [f"{ruler} 一份报告里 {shot_id} 有 {len(hits)} 个 take，"
                                 f"budget 未写 take: 判定不猜哪一个"]}
            continue
        take_key, row = hits[0]
        verdict = str(row.get("verdict", "")).lower()
        residual = None
        if spec.get("tol"):
            residual = worst_deviation(row, spec["tol"])
            if residual is None:
                verdict = "unmeasured"
                why.append(f"tol 要读 {sorted(spec['tol'])}，但报告的 probes 里没有这些字段")
            elif residual > 0:
                why.append(f"最坏偏离 {residual} 出容差 {spec['tol']}")
        pins_ok = check_pins(spec, root, why)
        if verdict in UNMEASURED_WORDS:
            outcome = "UNMEASURED"
            why.append("机检自报测不出，按本厂律「测不出 ≠ 通过」不计通过")
        elif not pins_ok:
            outcome = "TOOL_DRIFT"
        elif verdict in PASS_WORDS:
            outcome = "PASS"
        else:
            outcome = "FAIL"
            why.append(f"机检判读 {row.get('verdict')}")
        rows[var] = {"verdict": outcome, "ruler": ruler, "raw": row.get("verdict"),
                     "take": take_key, "residual": residual if outcome == "FAIL" else None,
                     "why": [w.strip() for w in why if w.strip()]}
    return rows


def build_ledger(shots, evidence_by_shot):
    records, vtally = [], {}
    for shot in shots:
        shot_id = shot.get("id") or shot.get("jid") or ""
        budget = shot.get("budget")
        if not isinstance(budget, dict) or not budget:
            records.append({"shot": shot_id, "status": "NO_BUDGET", "vars": {}, "blocked": []})
            continue
        var_rows = assess_shot(shot_id, budget, evidence_by_shot.get(shot_id) or {})
        blocked = [v for v, r in var_rows.items() if r["verdict"] != "PASS"]
        for v in blocked:
            key = var_rows[v]["verdict"]
            vtally[key] = vtally.get(key, 0) + 1
        max_drift = int(budget.get("max_drift") or 0)
        records.append({"shot": shot_id, "max_drift": max_drift, "blocked": blocked,
                        "status": "OVER_BUDGET" if len(blocked) > max_drift else "WITHIN_BUDGET",
                        "vars": var_rows})
    tally = {}
    for rec in records:
        tally[rec["status"]] = tally.get(rec["status"], 0) + 1
    return {"summary": {"shots": len(records), "over_budget": tally.get("OVER_BUDGET", 0),
                        "within_budget": tally.get("WITHIN_BUDGET", 0),
                        "no_budget": tally.get("NO_BUDGET", 0),
                        "blocked_vars": dict(sorted(vtally.items()))},
            "shots": records}


def render_md(ledger):
    s = ledger["summary"]
    lines = ["# 漂移预算对账", "",
             f"镜头 {s['shots']} · 超预算 {s['over_budget']} · 预算内 {s['within_budget']} · "
             f"无预算 {s['no_budget']}",
             f"未通过变量合计：{s['blocked_vars'] or '无'}", "",
             "| 镜头 | 状态 | 变量 | 判定 | 尺子 | 残差 | 依据 |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for rec in ledger["shots"]:
        if not rec["vars"]:
            lines.append(f"| {rec['shot']} | {rec['status']} | — | — | — | — | 分镜表未写 `budget:` |")
            continue
        for var, row in rec["vars"].items():
            why = list(row["why"])
            if row.get("take") and row["take"] != rec["shot"]:
                why.insert(0, f"take {row['take']}")
            lines.append(f"| {rec['shot']} | {rec['status']} | {var} | {row['verdict']} | "
                         f"{row.get('ruler') or '—'} | {row.get('residual')} | "
                         f"{'；'.join(why) or '—'} |")
    return "\n".join(lines) + "\n"


def load_gates(pairs):
    roots = {}
    for pair in pairs or []:
        ruler, sep, path = pair.partition("=")
        if not sep:
            raise SystemExit(f"--gates 要写成 ruler=path，收到 {pair}")
        roots[ruler.strip()] = json.loads(Path(path).read_text(encoding="utf-8"))
    return roots


def variable_rulers(shots):
    wanted = {}
    for shot in shots:
        for var, spec in (shot.get("budget") or {}).items():
            if isinstance(spec, dict) and spec.get("ruler"):
                wanted.setdefault(var, spec["ruler"])
    return wanted


def key_evidence(shots, roots, wanted):
    by_shot = {}
    for shot in shots:
        shot_id = shot.get("id") or shot.get("jid") or ""
        slice_ = {var: {ruler: roots[ruler]} for var, ruler in wanted.items() if ruler in roots}
        if slice_:
            by_shot[shot_id] = slice_
    return by_shot


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("shotlist", nargs="?", help="shotlist/epNN.yaml")
    ap.add_argument("--gates", action="append", metavar="RULER=PATH",
                    help="一份机检 --json 报告，前缀写清是哪把尺产的；可重复")
    ap.add_argument("--out-json", help="对账 json 落这里")
    ap.add_argument("--out-md", help="对账 md 落这里")
    ap.add_argument("--require-budget", action="store_true",
                    help="没写 budget 的镜头也算阻塞（默认否，ep01–ep04 历史件仍可过）")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not args.shotlist:
        raise SystemExit("需要 shotlist/epNN.yaml")
    shots = iter_shots(yaml.safe_load(Path(args.shotlist).read_text(encoding="utf-8")))
    roots = load_gates(args.gates)
    ledger = build_ledger(shots, key_evidence(shots, roots, variable_rulers(shots)))
    text = render_md(ledger)
    if args.out_json:
        Path(args.out_json).write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.out_md:
        Path(args.out_md).write_text(text, encoding="utf-8")
    s = ledger["summary"]
    emit(f"shots={s['shots']} over_budget={s['over_budget']} within_budget={s['within_budget']} "
         f"no_budget={s['no_budget']} blocked_vars={s['blocked_vars']}")
    for line in text.splitlines():
        if line.startswith("|"):
            emit(line)
    return 1 if s["over_budget"] + (s["no_budget"] if args.require_budget else 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
