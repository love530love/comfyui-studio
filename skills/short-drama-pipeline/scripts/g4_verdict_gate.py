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
  4. `video: false` 的镜按交付物判读，不看 04_video：canonical 静帧要在盘上，G3_QC.md 的逐镜判定
     要 PASS 且依据非空，依据里点名了证据文件就得能在盘上找到。实测 ep04 24 镜有 12 镜是静帧，
     按视频口径会被整批误判成「尚未产出」（F35）。
  5. verdict JSON 只有**点名了该镜成片**才算视频 take 判读。G3 关键帧候选裁决用的是同一套
     `{jid, verdict, findings}` schema，jid 折叠到镜号后两路撞进同一组：实测盘上 64 份 verdict
     JSON 没有一份点名 mp4，于是旧的关键帧 FAIL 盖掉了 ep03 s003/s008/s009 已签字的视频 PASS，
     反向一个关键帧 PASS 能把从未签核的视频镜直接放行（F37）。绑不上的记录只警告，不进采信面。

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
# G3_QC.md 的逐镜判定表行：`| s013 | PASS(注) | …证据：_qc_g3/ep04_s013__slips_blank.png… |`
G3_ROW_RE = re.compile(r"^\|\s*(s\d{3})\s*\|\s*([^|]+?)\s*\|\s*(.*?)\s*\|?\s*$")
VERDICT_WORD_RE = re.compile(r"(PASS_NOTE|PASS|FAIL_REGEN|FAIL_FIX|FAIL)", re.I)
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv"}
TAKE_REF_RE = re.compile(r"(ep\d{2}_s\d{3}[A-Za-z0-9._-]*\.(?:mp4|mov|webm|mkv))", re.I)


def shot_key(jid: str) -> str:
    parts = str(jid).split("_")
    return "_".join(parts[:2]) if len(parts) >= 2 else str(jid)


def load_takes(project: Path, nn: str) -> dict[str, set[str]]:
    """videos_manifest → {sid: 交付 take 的可绑标识}（成片名 / sha256 / prompt_id）。

    ep 专属清单覆盖通用清单。没有清单时返回空表，绑定退化为「点名了本镜的任何成片」。
    """
    takes: dict[str, set[str]] = {}
    for name in ("videos_manifest.json", f"videos_manifest_ep{nn}.json"):
        path = project / "09_logs" / name
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        for key, entry in data.items():
            sid = shot_key(str(key))
            if not sid.startswith(f"ep{nn}_s") or not isinstance(entry, dict):
                continue
            ids = set()
            for field in ("video", "video_sha256", "prompt_id"):
                val = str(entry.get(field) or "").strip().lower()
                if val:
                    ids.add(Path(val).name if field == "video" else val)
            if ids:
                takes[sid] = ids
    return takes


def load_verdicts(root: Path, nn: str,
                  takes: dict[str, set[str]]) -> tuple[dict[str, list[dict]], dict[str, list[str]]]:
    """按镜归组可采信的 verdict JSON（每组 mtime 新到旧），外加被剔除记录的说明。

    schema 一样不等于口径一样：G3 关键帧候选裁决和 G4 视频 take 裁决共用 `{jid, verdict,
    findings}`，jid 折叠到镜号后两路撞进同一组（F37）。所以采信只看记录有没有点名交付 take
    （videos_manifest 里的成片名 / sha256 / prompt_id），mtime 只在绑上的记录之间排序。
    """
    by_shot: dict[str, list[dict]] = {}
    ignored: dict[str, list[str]] = {}
    if not root.exists():
        return by_shot, ignored
    for path in root.rglob(f"ep{nn}_s*.json"):
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or not {"jid", "verdict", "findings"} <= data.keys():
            continue
        key = shot_key(data["jid"])
        if not key.startswith(f"ep{nn}_s"):
            continue
        text = raw.lower()
        ids = takes.get(key) or set()
        named = {tok for tok in TAKE_REF_RE.findall(text)
                 if Path(tok).stem == key or Path(tok).stem.startswith(f"{key}_")}
        if named & ids or {i for i in ids if i in text} or (not ids and named):
            data["_path"] = path
            data["_mtime"] = path.stat().st_mtime
            by_shot.setdefault(key, []).append(data)
            continue
        if named and ids:
            why = f"点名的是 {'、'.join(sorted(named))}，非交付 take"
        else:
            why = ("没点名本镜任何成片，疑为 G3 关键帧候选裁决"
                   + ("" if ids else "，且该镜不在 videos_manifest 里，无从核对交付版本"))
        ignored.setdefault(key, []).append(
            f"{key}: {path.name} 判 {data.get('verdict')!r} {why}，不作为 G4 视频判读依据")
    for rows in by_shot.values():
        rows.sort(key=lambda r: r["_mtime"], reverse=True)
    return by_shot, ignored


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


def parse_g3_stills(path: Path, nn: str) -> dict[str, dict]:
    """G3_QC.md 的「逐镜判定」表 → {epNN_sNNN: {verdict, body, line}}，同镜重复留最后一次。

    shotlist 里 `video: false` 的镜，交付物是 canonical 静帧而不是视频 take，它们的判读只落在这张表里。
    """
    rows: dict[str, dict] = {}
    if not path.exists():
        return rows
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        m = G3_ROW_RE.match(line)
        if not m:
            continue
        word = VERDICT_WORD_RE.search(m.group(2))
        if not word:
            continue
        rows[f"ep{nn}_{m.group(1)}"] = {"verdict": word.group(1).upper(),
                                        "body": m.group(3), "line": n}
    return rows


def check_still(sid: str, shot: dict, project: Path, g3: dict | None,
                roots: list[Path]) -> tuple[list[str], list[str]]:
    """`video: false` 的镜按交付物判读：canonical 静帧本身就是像素证据，G3 行只要写明依据。

    G4 的视频口径（找 04_video 成片）对静帧镜永远不成立，硬套会把已交付的镜整批误判成未产出。
    这里改成：静帧必须在盘上，G3_QC.md 的逐镜判定必须是词表里的 PASS 且依据列非空；行里点名了
    证据文件就必须能在盘上找到，一个都没点到时只警告，因为 G3 的证据文档规范归 g3_state_gate 管。
    """
    rel = str(shot.get("keyframe") or "")
    if not rel:
        return [f"{sid}: shotlist 标记 video:false，但没有 keyframe 字段 → 无交付物可判"], []
    frame = project / rel
    if not frame.exists():
        return [f"{sid}: shotlist 标记 video:false，但 canonical 静帧不在盘上（{rel}）"], []
    row = (g3 or {}).get(sid)
    if row is None:
        return [f"{sid}: 交付静帧 {frame.name}，但 G3_QC.md 无该镜逐镜判定 → 交付物未判读"], []
    verdict = row["verdict"]
    tag = f"G3_QC.md:{row['line']}"
    if verdict not in PASS_WORDS | FAIL_WORDS:
        return [f"{sid}: {tag} 的判定词 {verdict!r} 不在词表，不能当放行依据"], []
    if verdict in FAIL_WORDS:
        return [f"{sid}: {tag} 最新判定 {verdict}，静帧未过"], []
    if not row["body"].strip():
        return [f"{sid}: {tag} 判 {verdict}，依据列为空 → 没有任何人读过这一帧（F28）"], []

    errors: list[str] = []
    warnings: list[str] = []
    toks = evidence_tokens(row["body"])
    hits = [p for tok in toks if (p := resolve(tok, roots))]
    if toks and not hits:
        names = ", ".join(Path(t).name for t in toks[:3])
        errors.append(f"{sid}: {tag} 判 {verdict}，点名的证据文件在盘上都找不到（{names}）")
    if UNMEASURED_RE.search(row["body"]):
        warnings.append(f"{sid}: {tag} 判 {verdict}，依据出现「测不出」类措辞，请人工确认该结论不是"
                        "由量测失败背书")
    if not errors:
        if hits:
            print(f"[ok] {sid} {verdict} 交付静帧 {frame.name} + 证据可核 {len(hits)} 张（{tag}）")
        else:
            warnings.append(f"{sid}: {tag} 判 {verdict} 未点名证据文件，仅以交付静帧 {frame.name} 背书")
            print(f"[ok] {sid} {verdict} 交付静帧 {frame.name}（{tag}）")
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
    video_root = project / "04_video" / f"ep{nn}"
    roots = [verdict_root, video_root, project / "03_keyframes" / f"ep{nn}"]
    g3_signoff = project / "03_keyframes" / f"ep{nn}" / "G3_QC.md"

    data = yaml.safe_load(shotlist.read_text(encoding="utf-8"))
    shots = [s for scene in data.get("scenes", []) for s in scene.get("shots", [])]
    n_still = sum(1 for s in shots if not s.get("video", True))
    by_shot, unbound = load_verdicts(verdict_root, nn, load_takes(project, nn))
    by_md = parse_signoff(signoff)
    by_g3 = parse_g3_stills(g3_signoff, nn)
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
        dropped = unbound.get(sid, [])
        if not shot.get("video", True):
            e, w = check_still(sid, shot, project, by_g3, roots)
            if sid in by_g3:
                sources[sid] = "g3_qc_md"
            if rows or sid in by_md:
                w = w + [f"{sid}: video:false 但另有视频判读记录，本闸按静帧交付判读；"
                         "请确认剪辑没有引用该镜的视频 take"]
        elif rows:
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
            warnings += dropped
            continue
        errors += e
        warnings += w + dropped
        if not e:
            cleared.append(sid)

    print(f"\n[summary] ep{nn} 镜 {len(shots)}（视频 {len(shots) - n_still} / 静帧 {n_still}），"
          f"放行 {len(cleared)}，阻断 {len(errors)}，警告 {len(warnings)}；记录来源 "
          f"verdict JSON {sum(1 for v in sources.values() if v == 'verdict_json')} 镜 / "
          f"G4_QC.md {sum(1 for v in sources.values() if v == 'g4_qc_md')} 镜 / "
          f"G3_QC.md {sum(1 for v in sources.values() if v == 'g3_qc_md')} 镜")
    n_unbound = sum(len(v) for k, v in unbound.items() if k in {str(s.get("id", "")) for s in shots})
    if n_unbound:
        print(f"[note] {n_unbound} 份 verdict JSON 未绑定该镜交付 take，未采信（F37，逐条见 WARN）")
    for e in errors:
        print(f"  ERROR {e}")
    for w in warnings[:12]:
        print(f"  WARN  {w}")

    if args.json:
        Path(args.json).write_text(json.dumps(
            {"episode": nn, "shotlist": str(shotlist), "verdict_root": str(verdict_root),
             "signoff": str(signoff), "g3_signoff": str(g3_signoff),
             "shots": len(shots), "still_shots": n_still, "cleared": cleared,
             "sources": sources, "unbound_verdicts": unbound,
             "errors": errors, "warnings": warnings},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[json] {args.json}")

    return 1 if errors else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
