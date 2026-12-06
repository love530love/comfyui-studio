#!/usr/bin/env python3
"""Block the cut until every shot's G4 verdict has pixel evidence behind it.

G4 判读早就结构化成了 verdict JSON（`jid` / `verdict` / `decision` / `findings`），
但「哪一镜可以进 G5」仍然靠人读 G4_QC.md。已实测的两类漏判正好都在这个空档里：
F27（判 PASS 的窗口不等于交付窗口）与 F28（机检「测不出」被当成通过）。本闸只做三件事：

  1. shotlist 里每一镜都要有判读记录（verdict JSON，或 G4_QC.md 的 `## epNN_sNNN（…）— 判定`
     小节；实测 ep04 的 24 镜只有 2 镜有 JSON，其余只活在 md 小节标题里），且**最新 take**
     的 verdict 属于 PASS 词表；
  2. 每个 `ok: true` 的 finding / md 小节正文都要引用至少一个真实落盘的证据文件；
  3. `ok: true` 的 evidence 里出现「测不出 / 无法判定 / unmeasured」即否决。

Read-only：唯一的写出是 --json 报告。
Exit codes: 0 全部放行 | 1 有阻断项 | 2 输入缺失。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

PASS_WORDS = {"PASS", "PASS_NOTE"}
FAIL_WORDS = {"FAIL", "FAIL_FIX", "FAIL_REGEN"}

EVIDENCE_RE = re.compile(
    r"([^\s、，；：:()（）\[\]`|\"'<>]+\.(?:png|jpe?g|mp4|wav|json|csv))", re.I)
UNMEASURED_RE = re.compile(r"测不出|无法判定|无法核实|未量测|unmeasured|not measured", re.I)

# G4_QC.md 的判读小节标题：`## ep04_s018（seed 4018, trim 4.8s）— **PASS**（take 4，…）`
SECTION_RE = re.compile(r"^##\s+(ep\d{2}_s\d{3})（[^）]*）\s*—+\s*(.+)$")
VERDICT_WORD_RE = re.compile(r"(PASS_NOTE|PASS|FAIL_REGEN|FAIL_FIX|FAIL)", re.I)
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv"}


def shot_key(jid: str) -> str:
    parts = str(jid).split("_")
    return "_".join(parts[:2]) if len(parts) >= 2 else str(jid)


def load_verdicts(root: Path, nn: str) -> dict[str, list[dict]]:
    """按镜归组 verdict JSON，每组按 mtime 从新到旧。文件名不作判据，只认 schema。"""
    by_shot: dict[str, list[dict]] = {}
    if not root.exists():
        return by_shot
    for path in root.rglob(f"ep{nn}_s*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or not {"jid", "verdict", "findings"} <= data.keys():
            continue
        key = shot_key(data["jid"])
        if not key.startswith(f"ep{nn}_s"):
            continue
        data["_path"] = path
        data["_mtime"] = path.stat().st_mtime
        by_shot.setdefault(key, []).append(data)
    for rows in by_shot.values():
        rows.sort(key=lambda r: r["_mtime"], reverse=True)
    return by_shot


def normalize_verdict(value) -> str:
    return re.sub(r"[^A-Z_]", "", str(value).upper().replace("(", "_").replace("）", "_"))


def parse_signoff(path: Path) -> dict[str, dict]:
    """G4_QC.md 的判读小节 → {sid: {verdict, body, line}}，同镜多次出现时留最后一次（take 递增）。

    这是 verdict JSON 之外的现实记录面：ep04 的 24 镜里只有 2 镜有 verdict JSON，其余判读
    只活在 md 小节标题里。没有这一路，闸会对已签字的镜一律报「未判读」。
    """
    rows: dict[str, dict] = {}
    if not path.exists():
        return rows
    current: dict | None = None
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        m = SECTION_RE.match(line)
        if m:
            word = VERDICT_WORD_RE.search(m.group(2))
            if not word:
                continue
            current = {"verdict": word.group(1).upper(), "body": [], "line": n}
            rows[m.group(1)] = current
            continue
        if line.startswith("## "):
            current = None
        elif current is not None:
            current["body"].append(line)
    for row in rows.values():
        row["body"] = "\n".join(row["body"])
    return rows


def check_signoff(sid: str, row: dict, roots: list[Path]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    verdict = row["verdict"]
    if verdict not in PASS_WORDS | FAIL_WORDS:
        errors.append(f"{sid}: G4_QC.md:{row['line']} 的判定词 {verdict!r} 不在词表")
        return errors, warnings
    if verdict in FAIL_WORDS:
        errors.append(f"{sid}: G4_QC.md:{row['line']} 最新判定 {verdict}，该镜未过")
        return errors, warnings
    hits = [p for tok in evidence_tokens(row["body"]) if (p := resolve(tok, roots))]
    if not hits:
        errors.append(f"{sid}: G4_QC.md:{row['line']} 判 {verdict}，但小节正文没有任何可核证的"
                      "落盘证据文件（F28 同源：绿灯必须指向看得见的像素）")
        return errors, warnings
    if UNMEASURED_RE.search(row["body"]):
        warnings.append(f"{sid}: G4_QC.md:{row['line']} 判 {verdict}，正文出现「测不出」类措辞，"
                        "请人工确认该结论不是由量测失败背书")
    print(f"[ok] {sid} {verdict} 证据可核 {len(hits)} 张（G4_QC.md:{row['line']}）")
    return errors, warnings


def evidence_tokens(text: str) -> list[str]:
    out: list[str] = []
    for m in EVIDENCE_RE.finditer(text or ""):
        tok = m.group(1).strip("()（）,，")
        if tok not in out:
            out.append(tok)
    return out


def resolve(tok: str, roots: list[Path]) -> Path | None:
    """证据串里常用 `.../` 省略中间目录，所以按文件名递归找，和 g3_state_gate 同一口径。"""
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


def find_takes(sid: str, video_root: Path) -> list[Path]:
    """该镜在 04_video 下有没有成片。用来区分「产出后漏签」和「根本没产出」。"""
    if not video_root.exists():
        return []
    return sorted(p for p in video_root.rglob(f"{sid}*")
                  if p.is_file() and p.suffix.lower() in VIDEO_EXT)


def check_shot(sid: str, rows: list[dict], roots: list[Path]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    latest = rows[0]
    verdict = normalize_verdict(latest.get("verdict"))
    src = latest["_path"].name
    if verdict not in PASS_WORDS | FAIL_WORDS:
        errors.append(f"{sid}: {src} 的 verdict={latest.get('verdict')!r} 不在词表 "
                      f"{sorted(PASS_WORDS | FAIL_WORDS)}，不能当放行依据")
        return errors, warnings
    if verdict in FAIL_WORDS:
        older = [r["_path"].name for r in rows[1:]
                 if normalize_verdict(r.get("verdict")) in PASS_WORDS]
        errors.append(f"{sid}: 最新 take 判 {verdict}（{src}）"
                      + (f"，更早的 PASS {older[0]} 已过期，不得复用" if older else "，该镜未过"))
        return errors, warnings

    cleared = 0
    for finding in latest.get("findings") or []:
        item = str(finding.get("item", ""))[:40]
        if not finding.get("ok"):
            continue
        text = str(finding.get("evidence", ""))
        if UNMEASURED_RE.search(text):
            errors.append(f"{sid}: finding「{item}」记 ok=true，但证据写的是测不出"
                          "（F28：not measured 不是 pass）")
            continue
        hits = [p for tok in evidence_tokens(text) if (p := resolve(tok, roots))]
        if not hits:
            errors.append(f"{sid}: finding「{item}」ok=true 但没有可核证的落盘证据文件")
            continue
        cleared += 1
    if not (latest.get("findings") or []):
        errors.append(f"{sid}: {src} 判 {verdict} 却没有任何 findings 条目，闸无从核对")
    elif cleared:
        print(f"[ok] {sid} {verdict} 证据可核 {cleared} 条（{src}）")
    return errors, warnings


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True, help="order37 project root")
    ap.add_argument("--episode", required=True, help="episode number, e.g. 04")
    ap.add_argument("--verdicts", help="verdict JSON 根目录，默认 <project>/09_logs")
    ap.add_argument("--signoff", help="G4_QC.md 路径，默认 <project>/04_video/ep<NN>/G4_QC.md")
    ap.add_argument("--json", help="写机器可读报告到这里")
    args = ap.parse_args()

    project = Path(args.project).expanduser().resolve()
    nn = args.episode.zfill(2)
    shotlist = project / "shotlist" / f"ep{nn}.yaml"
    if not shotlist.exists():
        print(f"[error] missing shotlist {shotlist}", file=sys.stderr)
        return 2
    verdict_root = Path(args.verdicts).expanduser().resolve() if args.verdicts else project / "09_logs"
    signoff = Path(args.signoff).expanduser().resolve() if args.signoff \
        else project / "04_video" / f"ep{nn}" / "G4_QC.md"
    roots = [verdict_root, project / "04_video" / f"ep{nn}", project / "03_keyframes" / f"ep{nn}"]
    video_root = project / "04_video" / f"ep{nn}"

    data = yaml.safe_load(shotlist.read_text(encoding="utf-8"))
    shots = [s for scene in data.get("scenes", []) for s in scene.get("shots", [])]
    by_shot = load_verdicts(verdict_root, nn)
    by_md = parse_signoff(signoff)
    if not signoff.exists() and not by_shot:
        print(f"[note] 两个记录面都空：{signoff} 不存在，{verdict_root.name} 下也没有 ep{nn} 的 "
              "verdict JSON。ep01–ep03 早于逐镜签核约定（判读只落在 closeout 脚本与边界接触表里），"
              "下面的缺失按「未记录」计，不是逐镜返工项。")

    errors: list[str] = []
    warnings: list[str] = []
    cleared: list[str] = []
    sources: dict[str, str] = {}
    for shot in shots:
        sid = str(shot.get("id", ""))
        if not sid:
            continue
        rows = by_shot.get(sid)
        if rows:
            sources[sid] = "verdict_json"
            e, w = check_shot(sid, rows, roots)
            if sid in by_md:
                w = w + [f"{sid}: verdict JSON 与 G4_QC.md 都有判读，本闸以 JSON 为准；"
                         "请人工确认两个记录面没有互相矛盾的判定"]
        elif sid in by_md:
            sources[sid] = "g4_qc_md"
            e, w = check_signoff(sid, by_md[sid], roots)
        else:
            takes = find_takes(sid, video_root)
            if takes:
                errors.append(f"{sid}: 有成片（{takes[0].name}）但无判读记录 → 该镜未签核")
            else:
                errors.append(f"{sid}: 无判读记录且 {video_root.name} 下无该镜成片 → 尚未产出")
            continue
        errors += e
        warnings += w
        if not e:
            cleared.append(sid)

    print(f"\n[summary] ep{nn} 镜 {len(shots)}，放行 {len(cleared)}，阻断 {len(errors)}，"
          f"警告 {len(warnings)}；记录来源 verdict JSON {sum(1 for v in sources.values() if v == 'verdict_json')} 镜 / "
          f"G4_QC.md {sum(1 for v in sources.values() if v == 'g4_qc_md')} 镜")
    for e in errors:
        print(f"  ERROR {e}")
    for w in warnings[:12]:
        print(f"  WARN  {w}")

    if args.json:
        Path(args.json).write_text(json.dumps(
            {"episode": nn, "shotlist": str(shotlist), "verdict_root": str(verdict_root),
             "signoff": str(signoff), "shots": len(shots), "cleared": cleared,
             "sources": sources, "errors": errors, "warnings": warnings},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[json] {args.json}")

    return 1 if errors else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
