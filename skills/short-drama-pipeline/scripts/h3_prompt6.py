#!/usr/bin/env python3
"""Compile MiniMax H3 six-section prompts from structured shot plans.

A shot plan carries summary text, retention rows, shot beats and camera moves;
series anchors carry the appearance blocks injected into every shot so identity
wording cannot drift. The compiler emits the six-section prompt text, a JSON
spec for the video manifest (prompt_spec + prompt_sha256) and a checklist run
against the vendored H3 six-section checklist. Read-only with respect to the
project: the only writes are the files requested on the command line.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import yaml

DEFAULT_CHECKLIST = Path(__file__).resolve().parent.parent / "references" / "h3_prompt6_checklist.json"

SECTIONS = [
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
]
TASK_TYPES = {
    "keyframe completion",
    "reference generation",
    "video editing",
    "video continuation",
    "audio reuse",
    "audio reference",
}
VISUAL_MARKERS = {"fully_preserved", "partially_preserved", "attribute_transfer", "weak_reference"}
AUDIO_MARKERS = {"fully_copy", "partially_copy", "reference", "weak_reference"}
NO_TEXT_CLAIM = "no readable text anywhere in frame"
TEXT_EXCEPTION = "only readable text in the frame is exactly"
LENGTH_FRAMES = 124
FPS = 24

SIDE_CLAIM_RE = re.compile(
    r"(?:on|to|at)\s+the\s+(?:left|right)\s+(?:side|edge)\s+of\s+the\s+(?:image|frame)"
    r"|image[-\s](?:left|right)|frame[-\s](?:left|right)",
    re.I,
)
LABEL_RE = re.compile(r"<(Subject|Picture|Video|Audio)\s+(\d+)>")
ANY_TOKEN_RE = re.compile(r"<[^<>]+>")
DIALOGUE_RE = re.compile(r"<d>(?:\[[A-Za-z-]+\])?[^<]*</d>")
HASHTAG_RE = re.compile(r"#[0-9]{2,}\b")
SPEAKER_RE = re.compile(r"\(S(\d+)\)")
SHOT_RE = re.compile(r"^\[Shot (\d+)\](\s+At (\d{2}):(\d{2})\.(\d{3}),)?\s*(.*)$")
RETENTION_ROW_RE = re.compile(
    r"^<(Subject|Picture|Video|Audio)\s+(\d+)>(?: \(([^)]*)\))?:\s*([A-Za-z_]+)(?:\s*-\s*(.*))?$"
)
LABEL_ROW_RE = re.compile(r"^<(Subject|Picture|Video|Audio)\s+(\d+)>\s+(?:is|are)\s+(.*)$")
DEFINITION_HEAD_RE = re.compile(r"<(?:Subject|Picture|Video|Audio) \d+> (?:is|are) ")

# Ordered narrowest-first: an "extreme close-up" must not also be counted as a CU.
SIZE_CLASSES = [
    ("ECU", re.compile(r"extreme[- ]close(?:[- ]up)?|x[- ]?close[- ]up", re.I)),
    ("CU", re.compile(r"\bclose[- ](?:up|shot|framing)|\bmacro shot\b", re.I)),
    ("MS", re.compile(r"\bmedium[- ](?:shot|framing|two-shot)|\bmid[- ]shot\b", re.I)),
    ("WS", re.compile(r"\bwide[- ](?:shot|framing|two-shot)|\bfull[- ](?:shot|body)|\blong shot\b"
                      r"|\b(?:opens|starts|begins|framed)\s+wide\b", re.I)),
]
RECORDED_SIZES = {name for name, _ in SIZE_CLASSES}

# A negated skin feature is an injected skin feature: the text encoder does not parse negation, so every
# "no scar" raises the mark's conditioning weight instead of lowering it. Measured on ep05 take 2 — the three
# shots whose compiled prompt put the cheek mark under a negation at least twice (s016=2, s018=3, s020=2) are
# exactly the three that failed the cheek, while 8 of the 12 shots that negated print/logo/helmet/label 2-12
# times passed (order37/09_logs/qc_ep05_take3/take2_scar_density.log, propneg_take3.log). The vocabulary stays
# inside the class F57 actually measured — fine pale skin marks. `wound` and `bruise` are out: three passing
# ep05 plans carry the house clause "never a fresh wound" (s004 x1, s005 x1, s009 x2), so blocking it would block
# the pipeline's own template wording. `print`/`logo`/`helmet` are out for the same reason, and `cut` is out
# because DD-06 mandates the locked-off "no cut" clause in every compliant plan.
NEGATED_SKIN_FEATURE_RE = re.compile(
    r"\b(?:no|not|neither|never|without)\b[^.;]{0,70}?\b"
    r"(scar|scars|blemish|blemishes|mole|moles|freckle|freckles|birthmark|birthmarks"
    r"|scratch|scratches)\b",
    re.I,
)


class PlanError(ValueError):
    pass


def declared_sizes(text: str) -> set[str]:
    """Shot-size words a plan uses about the frame, normalised to the G3 vocabulary.

    A plan that says "medium shot" while the signed keyframe is a full-body wide is not a style problem:
    measured on ep05 s007, H3 reconciled the contradiction by moving the camera instead of trusting the
    first frame, which breaks a locked-off contract. take-1 reframed to 1.696x for the whole window and
    take-2 pushed in from 1.042 to 1.656, with the lock language present in both prompts unchanged.
    """
    found = set()
    rest = text
    for name, pattern in SIZE_CLASSES:
        if pattern.search(rest):
            found.add(name)
            rest = pattern.sub(" ", rest)
    return found


def framing_text(plan: dict) -> str:
    """The three places a plan is allowed to describe its own framing: the first-frame description, the
    <Picture 1> retention note, and the style line. Shot prose is excluded — it describes motion, not the
    frame H3 starts from."""
    parts = [str(pic.get("description") or "") for pic in plan.get("pictures") or []
             if pic.get("role") == "first_frame"]
    parts += [str(row.get("note") or "") for row in plan.get("retention") or []
              if row.get("label") == "<Picture 1>"]
    parts.append(str(plan.get("style") or ""))
    return " ".join(parts)


def load_document(path: Path) -> dict:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise PlanError(f"{path} 不是 YAML 映射")
    return payload


def resolve_anchor(anchors: dict, key: str) -> str:
    for group in ("characters", "props", "scenes"):
        entry = (anchors.get(group) or {}).get(key)
        if entry:
            text = entry if isinstance(entry, str) else entry.get("appearance") or entry.get("anchor")
            if text:
                return " ".join(str(text).split())
    raise PlanError(f"anchors 中找不到 {key!r}（characters/props/scenes）")


def picture_phrase(role: str, shot_no: int) -> str:
    if role == "first_frame":
        return f"is the first frame of [Shot {shot_no}]"
    if role == "keyframe_anchor":
        return f"is the keyframe anchor for [Shot {shot_no}]"
    if role == "end_frame":
        return f"is the end frame of [Shot {shot_no}]"
    if role == "storyboard":
        return f"is a storyboard reference for [Shot {shot_no}]"
    raise PlanError(f"未知 picture role: {role!r}")


def build_subject_definitions(plan: dict, anchors: dict) -> tuple[list[str], list[dict]]:
    rows, meta = [], []
    for picture in plan.get("pictures") or []:
        number = picture.get("n")
        role = picture.get("role")
        if not isinstance(number, int) or not role:
            raise PlanError("pictures[] 需要 n 与 role")
        phrase = picture_phrase(role, int(picture.get("shot", 1)))
        body = " ".join(str(picture.get("description") or "").split())
        if not body:
            raise PlanError(f"<Picture {number}> 缺少 description")
        rows.append(f"<Picture {number}> {phrase}: {body}.")
        meta.append({"label": f"<Picture {number}>", "kind": "Picture", "role": role,
                     "file": picture.get("file")})
    source_picture = next((p.get("n") for p in plan.get("pictures") or [] if p.get("role") == "first_frame"), None)
    for subject in plan.get("subjects") or []:
        number = subject.get("n")
        noun = subject.get("noun")
        appears = subject.get("appears_in") or []
        if not isinstance(number, int) or not noun or not appears:
            raise PlanError("subjects[] 需要 n / noun / appears_in")
        if subject.get("anchor"):
            appearance = resolve_anchor(anchors, subject["anchor"])
        else:
            appearance = " ".join(str(subject.get("appearance") or "").split())
        if not appearance:
            raise PlanError(f"<Subject {number}> 缺少 appearance 或 anchor")
        features = " ".join(str(subject.get("features") or "").split())
        source = subject.get("source_picture", source_picture)
        shots = ", ".join(appears)
        if source:
            line = f"<Subject {number}> is the {noun} whose appearance comes from <Picture {int(source)}>, seen in {shots}: {appearance}"
        else:
            line = f"<Subject {number}> is the {noun} seen in {shots}: {appearance}"
        if features:
            line += f"; {features}"
        rows.append(line + ".")
        meta.append({"label": f"<Subject {number}>", "kind": "Subject", "noun": noun, "shots": shots})
    for audio in plan.get("audio") or []:
        number = audio.get("n")
        body = " ".join(str(audio.get("is") or "").split())
        if not isinstance(number, int) or not body:
            raise PlanError("audio[] 需要 n 与 is")
        rows.append(f"<Audio {number}> is {body}.")
        meta.append({"label": f"<Audio {number}>", "kind": "Audio"})
    if not rows:
        raise PlanError("plan 没有任何 subject_definitions 行")
    return rows, meta


def build_summary(plan: dict, defined: set[str]) -> str:
    task_types = plan.get("task_types") or []
    if not task_types:
        raise PlanError("task_types 不能为空")
    unknown = [t for t in task_types if t not in TASK_TYPES]
    if unknown:
        raise PlanError(f"非法 task_types: {unknown}")
    body = " ".join(str(plan.get("summary_text") or "").split())
    if not body:
        raise PlanError("summary_text 不能为空")
    summary = f"[{' + '.join(task_types)}] {body}"
    stray = {f"<{k} {n}>" for k, n in LABEL_RE.findall(summary)} - defined
    if stray:
        raise PlanError(f"summary 引入了未定义标签: {sorted(stray)}")
    if "\n" in summary:
        raise PlanError("summary 必须是单段")
    return summary


def build_retention(plan: dict, meta: list[dict]) -> list[str]:
    defined = [item["label"] for item in meta]
    entries = plan.get("retention") or []
    by_label = {}
    rows = []
    for entry in entries:
        label = str(entry.get("label") or "").strip()
        marker = str(entry.get("marker") or "").strip()
        if label not in defined:
            raise PlanError(f"retention 引用未定义标签: {label}")
        if label in by_label:
            raise PlanError(f"retention 重复标签: {label}")
        kind = next(item["kind"] for item in meta if item["label"] == label)
        legal = AUDIO_MARKERS if kind == "Audio" else VISUAL_MARKERS
        if marker not in legal:
            raise PlanError(f"{label} 的 marker {marker!r} 非法，允许: {sorted(legal)}")
        note = " ".join(str(entry.get("note") or "").split())
        if not note:
            raise PlanError(f"{label} 的 retention 缺少 note")
        context = entry.get("context")
        prefix = f"{label} ({context})" if context else label
        by_label[label] = True
        rows.append(f"{prefix}: {marker} - {note}")
    missing = [label for label in defined if label not in by_label]
    if missing:
        raise PlanError(f"retention 缺行: {missing}")
    return rows


def build_detailed(plan: dict) -> tuple[str, dict]:
    style = " ".join(str(plan.get("style") or "").split())
    if not style:
        raise PlanError("style 不能为空")
    shots = plan.get("shots") or []
    if not shots:
        raise PlanError("shots 不能为空")
    picture_first = any(p.get("role") == "first_frame" for p in plan.get("pictures") or [])
    lines = [style if style.endswith(".") else style + "."]
    times = []
    for index, shot in enumerate(shots):
        text = " ".join(str(shot.get("text") or "").split())
        if not text:
            raise PlanError(f"shots[{index}] 缺少 text")
        camera = " ".join(str(shot.get("camera") or "").split())
        if index == 0 and picture_first and "begins" not in text.lower():
            text = "The shot begins exactly from <Picture 1>. " + text
        if camera:
            text += " " + (camera if camera.endswith(".") else camera + ".")
        if index == 0:
            at = shot.get("at")
            if at:
                raise PlanError("[Shot 1] 不得带时间戳")
            lines.append(f"[Shot 1] {text}")
        else:
            at = str(shot.get("at") or "").strip()
            if not re.fullmatch(r"\d{2}:\d{2}\.\d{3}", at):
                raise PlanError(f"shots[{index}] 需要 MM:SS.mmm 时间戳")
            lines.append(f"[Shot {index + 1}] At {at}, {text}")
        times.append(at)
    visible = [str(item) for item in plan.get("visible_text") or []]
    if visible:
        quoted = ", ".join(f"\"{item}\"" for item in visible)
        lines.append(f"The {TEXT_EXCEPTION} {quoted}; no other lettering, characters or insignia anywhere.")
    else:
        lines.append(f"There is {NO_TEXT_CLAIM}.")
    if plan.get("single_person"):
        lines.append("Exactly one person appears in the frame; no second figure, no duplicate, no reflection.")
    body = "\n".join(lines)
    last_beat = 0.0
    for shot in shots:
        for beat in shot.get("beats") or []:
            last_beat = max(last_beat, float(beat.get("end_s") or 0.0))
    return body, {"times": times, "last_beat": last_beat}


def assemble(plan: dict, anchors: dict) -> tuple[str, dict]:
    subject_rows, meta = build_subject_definitions(plan, anchors)
    defined = {item["label"] for item in meta}
    summary = build_summary(plan, defined)
    retention = build_retention(plan, meta)
    detailed, timing = build_detailed(plan)
    soundscape = " ".join(str(plan.get("soundscape") or "").split())
    if not soundscape:
        raise PlanError("soundscape 不能为空")
    music = " ".join(str(plan.get("music") or "N/A").split()) or "N/A"
    sections = {
        "subject_definitions": "\n".join(subject_rows),
        "summary": summary,
        "retention_analysis": "\n".join(retention),
        "detailed_description": detailed,
        "overall_soundscape": soundscape,
        "non_diegetic_music": music,
    }
    prompt = "\n\n".join(f"{name}:\n{sections[name]}" for name in SECTIONS)
    spec = {
        "schema": "h3-prompt6-spec/v1",
        "shot": plan.get("shot"),
        "task_types": plan.get("task_types"),
        "labels": [item["label"] for item in meta],
        "retention": plan.get("retention"),
        "trim_seconds": plan.get("trim_seconds"),
        "length_frames": int(plan.get("length_frames") or LENGTH_FRAMES),
        "beats_last_end_s": timing["last_beat"],
        "visible_text": [str(item) for item in plan.get("visible_text") or []],
        "single_person": bool(plan.get("single_person")),
        "invariants": plan.get("invariants") or [],
        "keyframe_sha256": plan.get("keyframe_sha256"),
        "prompt": prompt,
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
    }
    return prompt, spec


def split_sections(prompt: str) -> tuple[dict, list[str]]:
    headers = {f"{name}:" for name in SECTIONS}
    found, order, current = {}, [], None
    for line in prompt.split("\n"):
        if line.strip() in headers:
            current = line.strip()[:-1]
            found[current] = []
            order.append(current)
        elif current is not None:
            found[current].append(line)
    return {name: "\n".join(body).strip() for name, body in found.items()}, order


def parse_labels(text: str) -> set[str]:
    return {f"<{kind} {number}>" for kind, number in LABEL_RE.findall(text)}


def non_ascii_outside_dialogue(body: str) -> list[str]:
    stripped = DIALOGUE_RE.sub("", body)
    return sorted({ch for ch in stripped if ord(ch) > 126 or (ord(ch) < 32 and ch not in "\n\t")})


def run_checks(prompt: str, spec: dict, plan: dict) -> dict:
    sections, order = split_sections(prompt)
    results = []

    def add(check_id: str, level: str, status: str, detail: str) -> None:
        results.append({"id": check_id, "level": level, "status": status, "detail": detail})

    def check(check_id: str, level: str, ok: bool, detail: str = "", review: bool = False) -> None:
        add(check_id, level, "REVIEW" if review else ("PASS" if ok else "FAIL"), detail)

    subject_body = sections.get("subject_definitions", "")
    summary_body = sections.get("summary", "")
    retention_body = sections.get("retention_analysis", "")
    detailed_body = sections.get("detailed_description", "")
    sound_body = sections.get("overall_soundscape", "")
    music_body = sections.get("non_diegetic_music", "")

    definition_rows = [line for line in subject_body.split("\n") if line.strip()]
    defined = set()
    for row in definition_rows:
        match = LABEL_ROW_RE.match(row)
        if match:
            defined.add(f"<{match.group(1)} {match.group(2)}>")
    retention_rows = []
    for line in retention_body.split("\n"):
        match = RETENTION_ROW_RE.match(line.strip())
        if match:
            retention_rows.append({"kind": match.group(1), "n": int(match.group(2)),
                                   "ctx": match.group(3), "marker": match.group(4),
                                   "note": match.group(5) or ""})
    used = parse_labels(detailed_body)
    summary_labels = parse_labels(summary_body)
    speaker_usage = SPEAKER_RE.findall(detailed_body)

    # global
    check("GR-01", "block", order == SECTIONS and all(sections.get(name) for name in SECTIONS),
          f"顺序={order}")
    bad_chars = non_ascii_outside_dialogue(prompt)
    check("GR-02", "block", not bad_chars, f"非英文/非 ASCII 字符: {''.join(bad_chars[:10])}" if bad_chars else "")
    empty = [name for name in SECTIONS if name != "non_diegetic_music" and not sections.get(name)]
    check("GR-03", "block", not empty and bool(music_body), f"空段: {empty}" if empty else "")
    check("GR-04", "warn", order == SECTIONS, "")

    # subject_definitions
    check("SD-01", "block", bool(definition_rows), f"{len(definition_rows)} 行")
    definition_counts = [len(DEFINITION_HEAD_RE.findall(row)) for row in definition_rows]
    check("SD-02", "block", all(count == 1 for count in definition_counts), f"每行定义数={definition_counts}")
    malformed = [row for row in definition_rows if not LABEL_ROW_RE.match(row)]
    check("SD-03", "block", not malformed, malformed[0] if malformed else "")
    leading = [(match.group(1), int(match.group(2))) for row in definition_rows if (match := LABEL_ROW_RE.match(row))]
    numbers = {}
    for kind, number in leading:
        numbers.setdefault(kind, []).append(number)
    contiguous = all(sorted(values) == list(range(1, len(values) + 1)) for values in numbers.values())
    check("SD-04", "warn", contiguous, f"{numbers}")
    labels_list = [f"<{kind} {number}>" for kind, number in leading]
    check("SD-05", "block", len(labels_list) == len(set(labels_list)), f"标签数={len(labels_list)}")
    files = [entry.get("file") for entry in (plan.get("pictures") or []) if entry.get("file")]
    check("SD-06", "block", len(files) == len(set(files)), f"图片文件={files}")
    picture_rows = [row for row in definition_rows if row.startswith("<Picture ")]
    check("SD-07", "block", all(re.search(r"\b(first frame|keyframe anchor|end frame|storyboard)\b", row) for row in picture_rows) if picture_rows else True, "")
    check("SD-08", "block", True, "由编译器生成：图片均以帧/分镜锚点条目出现", review=True)
    check("SD-09", "block", used <= defined, f"未定义: {sorted(used - defined)}" if used - defined else "")
    audio_speakers = [SPEAKER_RE.findall(row) for row in definition_rows if row.startswith("<Audio ")]
    bound = [sp for row in audio_speakers for sp in row]
    check("SD-10", "block", all(sp in speaker_usage for sp in bound), f"绑定说话人={bound}")
    short_rows = [row for row in definition_rows if len(row.split()) < 8]
    check("SD-11", "warn", not short_rows, f"过短定义={len(short_rows)}")
    video_rows = [row for row in definition_rows if row.startswith("<Video ")]
    check("SD-12", "block", all(re.search(r"(edit|continuation|pacing|cut)", row, re.I) for row in video_rows) if video_rows else True, "")

    # summary
    check("SM-01", "block", "\n" not in summary_body and summary_body.strip() != "", "")
    check("SM-02", "block", summary_body.startswith("["), "")
    types = re.match(r"^\[(.+?)\]", summary_body)
    listed = [item.strip() for item in types.group(1).split("+")] if types else []
    check("SM-03", "block", bool(listed) and all(item in TASK_TYPES for item in listed), f"{listed}")
    check("SM-04", "block", len(listed) == len(set(listed)), f"{listed}")
    check("SM-05", "block", summary_labels <= defined, f"未定义: {sorted(summary_labels - defined)}" if summary_labels - defined else "")
    editing = "video editing" in (spec.get("task_types") or [])
    check("SM-06", "warn", (not editing) or "edited version of <Video" in summary_body, "")
    mentioned = {label for label in defined if label in summary_body}
    check("SM-07", "warn", len(mentioned) >= max(1, len(defined) // 3), f"summary 提及标签 {len(mentioned)}/{len(defined)}", review=len(mentioned) < len(defined) // 3)

    # retention_analysis
    check("RT-01", "block", bool(retention_rows), f"{len(retention_rows)} 行")
    row_labels = [f"<{row['kind']} {row['n']}>" for row in retention_rows]
    check("RT-02", "block", sorted(row_labels) == sorted(defined), f"行={row_labels}")
    visual_ok = all(row["marker"] in VISUAL_MARKERS for row in retention_rows if row["kind"] != "Audio")
    check("RT-03", "block", visual_ok, "")
    audio_ok = all(row["marker"] in AUDIO_MARKERS for row in retention_rows if row["kind"] == "Audio")
    check("RT-04", "block", audio_ok, "")
    check("RT-05", "block", not SPEAKER_RE.search(retention_body), "")
    check("RT-06", "block", all(re.fullmatch(r"[a-z_]+", row["marker"]) for row in retention_rows), "")
    change_words = re.compile(r"(becomes|turns into|may move|allowed to|changes)", re.I)
    conflicts = [row for row in retention_rows if row["marker"] == "fully_preserved" and change_words.search(row["note"])]
    check("RT-07", "warn", not conflicts, f"{len(conflicts)} 条 fully_preserved 含变化措辞")
    thin = [row for row in retention_rows if row["marker"] == "partially_preserved" and len(row["note"].split()) < 4]
    check("RT-08", "warn", not thin, f"{len(thin)} 条 partially_preserved 未写边界")

    # detailed_description
    check("DD-01", "block", bool(detailed_body), "")
    first_shot = re.search(r"^\[Shot 1\]", detailed_body, re.M)
    style_before = bool(first_shot) and detailed_body[: first_shot.start()].strip() != ""
    check("DD-02", "block", style_before, "")
    check("DD-03", "block", bool(re.search(r"^\[Shot 1\](?! At )", detailed_body, re.M)), "")
    stamps = re.findall(r"^\[Shot (\d+)\] At (\d{2}):(\d{2})\.(\d{3})", detailed_body, re.M)
    monotonic = True
    previous = -1.0
    for _, minutes, seconds, millis in stamps:
        value = int(minutes) * 60 + int(seconds) + int(millis) / 1000
        monotonic = monotonic and value > previous
        previous = value
    shots_emitted = len(re.findall(r"^\[Shot \d+\]", detailed_body, re.M))
    extra_shot_lines = [line for line in detailed_body.split("\n") if line.startswith("[Shot ") and not SHOT_RE.match(line)]
    check("DD-04", "block", monotonic and not extra_shot_lines, f"时间戳={len(stamps)}")
    check("DD-05", "warn", shots_emitted == len(plan.get("shots") or []), f"{shots_emitted} 镜")
    locked_rows = [line for line in detailed_body.split("\n") if re.search(r"locked off", line, re.I)]
    four_zeros = re.compile(r"no pan.*no zoom.*no tilt.*no cut", re.I | re.S)
    camera_ok = all(four_zeros.search(line) or "no pan" not in line for line in locked_rows) if locked_rows else True
    check("DD-06", "block", camera_ok, "locked off 镜头须显式四零" if not camera_ok else "")
    words = len(re.findall(r"[A-Za-z][A-Za-z'-]*", detailed_body))
    check("DD-07", "warn", 350 <= words <= 500, f"{words} 词")
    check("DD-08", "warn", True, "首用位置人工复核", review=True)
    check("DD-09", "block", (not any(p.get("role") == "first_frame" for p in plan.get("pictures") or []))
          or bool(re.search(r"begins (exactly )?from <Picture 1>", detailed_body)), "")
    dialogues = re.findall(r"<d>([^<]*)</d>", detailed_body)
    bad_dialogue = [item for item in dialogues if not re.match(r"^\[[A-Za-z-]+\]", item)]
    check("DD-10", "block", not bad_dialogue, f"{len(bad_dialogue)} 条对白缺语言标注")
    if speaker_usage:
        first_order = []
        for match in SPEAKER_RE.finditer(detailed_body):
            if match.group(1) not in first_order:
                first_order.append(match.group(1))
        check("DD-11", "block", first_order == sorted(first_order), f"首次出现顺序={first_order}")
    else:
        check("DD-11", "block", not dialogues, "无对白")
    check("DD-12", "warn", all("off-screen" in detailed_body for _ in plan.get("off_screen") or []), "")
    declares_empty = NO_TEXT_CLAIM in detailed_body.lower()
    has_visible = bool(HASHTAG_RE.search(prompt)) or bool(spec.get("visible_text"))
    check("DD-13", "block", not (declares_empty and has_visible), "同时声明无文字与可见文字" if declares_empty and has_visible else "")
    side_hits = SIDE_CLAIM_RE.findall(prompt)
    check("DD-14", "block", not side_hits, f"画面侧向断言: {side_hits[:3]}" if side_hits else "")
    trim = spec.get("trim_seconds")
    if trim:
        max_frames_seconds = spec.get("length_frames", LENGTH_FRAMES) / FPS + 0.001
        closed = spec.get("beats_last_end_s", 0.0) < float(trim) <= max_frames_seconds
        check("DD-15", "block", closed, f"末拍={spec.get('beats_last_end_s')}s trim={trim}s 片长={max_frames_seconds:.3f}s")
    else:
        check("DD-15", "block", False, "缺少 trim_seconds")
    if spec.get("single_person"):
        check("DD-16", "warn", bool(re.search(r"(exactly one person|no second figure|no duplicate|no reflection)", detailed_body, re.I)), "")
    else:
        check("DD-16", "warn", True, "非单人镜头")
    invariants = spec.get("invariants") or []
    missing_invariants = [item for item in invariants if " ".join(item.lower().split()) not in " ".join(detailed_body.lower().split())]
    check("DD-17", "warn", not missing_invariants, f"缺失不变式: {missing_invariants[:2]}" if missing_invariants else "")
    punctuation = [item for item in dialogues if not re.search(r"[.?!。？！]\s*$", item.strip())]
    check("DD-18", "warn", not punctuation, f"{len(punctuation)} 条对白缺终止符")

    recorded = str(plan.get("keyframe_shot_size") or "").strip().upper()
    if recorded in RECORDED_SIZES:
        sizes = declared_sizes(framing_text(plan))
        check("DD-19", "block", not sizes or sizes == {recorded},
              f"plan 景别词={sorted(sizes)} 关键帧记录={recorded}")
    else:
        check("DD-19", "warn", True, "未记录 keyframe_shot_size，景别与提示词无法比对", review=True)

    negated_features = {}
    for match in NEGATED_SKIN_FEATURE_RE.finditer(prompt):
        word = match.group(1).lower().rstrip("s")
        negated_features[word] = negated_features.get(word, 0) + 1
    stacked = {word: count for word, count in negated_features.items() if count >= 2}
    check("DD-20", "block", not stacked,
          f"否定堆叠 {stacked}：删掉该词或改正向描述，no/not 只会把特征画上去" if stacked
          else f"单次否定 {sorted(negated_features)}：只记不挡" if negated_features else "",
          review=bool(negated_features) and not stacked)

    # sound / music / cross
    check("OS-01", "block", bool(sound_body), "")
    overlap = [item for item in dialogues if item.strip() and item.strip() in sound_body]
    check("OS-02", "block", not overlap, "")
    check("OS-03", "warn", sound_body.count(",") >= 2, "拟音项偏少")
    check("NM-01", "block", bool(music_body), "")
    check("NM-02", "block", not any(item.strip() and item.strip() in music_body for item in dialogues), "")
    check("NM-03", "warn", music_body.strip().upper() == "N/A" or len(music_body.split()) >= 6, "")
    check("CX-01", "block", used <= defined, "")
    tokens = set(ANY_TOKEN_RE.findall(DIALOGUE_RE.sub("", prompt)))
    illegal = sorted(token for token in tokens if token not in defined)
    check("CX-02", "block", not illegal, f"未定义标签={illegal[:5]}" if illegal else "")
    check("CX-03", "warn", bool(spec.get("prompt_sha256")), "")
    check("CX-04", "warn", bool(spec.get("keyframe_sha256")), "建议给 picture file 记 sha256", review=not spec.get("keyframe_sha256"))

    block = sum(1 for item in results if item["level"] == "block" and item["status"] == "FAIL")
    warn = sum(1 for item in results if item["level"] == "warn" and item["status"] == "FAIL")
    review = sum(1 for item in results if item["status"] == "REVIEW")
    return {"schema": "h3-prompt6-check/v1", "shot": spec.get("shot"),
            "block": block, "warn": warn, "review": review, "results": results}


def render_report(check: dict) -> str:
    lines = [f"# {check['shot']}: block={check['block']} warn={check['warn']} review={check['review']}", ""]
    for item in check["results"]:
        if item["status"] == "PASS":
            continue
        detail = f" — {item['detail']}" if item["detail"] else ""
        lines.append(f"- [{item['level']}/{item['status']}] {item['id']}{detail}")
    return "\n".join(lines)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="编译 H3 六段式 prompt 并跑六段检查表")
    ap.add_argument("--plan", required=True, help="镜头 plan（YAML/JSON）")
    ap.add_argument("--anchors", help="系列锚点文件（characters/props/scenes）")
    ap.add_argument("--checklist", default=str(DEFAULT_CHECKLIST))
    ap.add_argument("--out-dir", help="写出 <shot>.prompt.txt / .spec.json / .check.json")
    ap.add_argument("--print", dest="print_prompt", action="store_true", help="把 prompt 打到 stdout")
    args = ap.parse_args()

    plan_path = Path(args.plan)
    plan = load_document(plan_path)
    anchors = load_document(Path(args.anchors)) if args.anchors else {}
    try:
        prompt, spec = assemble(plan, anchors)
    except PlanError as error:
        print(f"PLAN-ERROR: {error}", file=sys.stderr)
        return 2
    checklist = json.loads(Path(args.checklist).read_text(encoding="utf-8"))
    spec["checklist"] = {"schema": checklist.get("schema"), "generated": checklist.get("generated")}
    check = run_checks(prompt, spec, plan)

    if args.out_dir:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        shot = spec.get("shot") or plan_path.stem
        (out / f"{shot}.prompt.txt").write_text(prompt + "\n", encoding="utf-8")
        (out / f"{shot}.spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / f"{shot}.check.json").write_text(json.dumps(check, ensure_ascii=False, indent=2), encoding="utf-8")
        report = render_report(check)
        (out / f"{shot}.check.md").write_text(report + "\n", encoding="utf-8")
        print(report)
    if args.print_prompt:
        print(prompt)
    if not args.out_dir and not args.print_prompt:
        print(prompt)
    return 1 if check["block"] else 0


if __name__ == "__main__":
    sys.exit(main())