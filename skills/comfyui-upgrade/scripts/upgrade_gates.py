#!/usr/bin/env python3
"""Read-only acceptance gates for a ComfyUI source-zip upgrade.

Run this after step 6 of an upgrade. It never writes to the deployment: it reads the version file,
the governance patches, the startup log, the previous startup log and the two dependency snapshots,
then prints one PASS/FAIL table and a JSON report.

Exit codes: 0 all gates pass, 20 at least one FAIL, 30 a required input is missing or unreadable.

Usage:
    python upgrade_gates.py --root <ComfyUI root> --expected-version 0.47.3 \
        --log <new.err.log> [--baseline-log <old.err.log>] \
        [--stats-file <system_stats.json>] [--old-req <before.txt>] [--new-req <after.txt>] \
        [--kitchen-dir <site-packages/comfy_kitchen>] [--allow-change av] \
        [--classify "<needle in a traceback block>=<why it is pre-existing>"] --json <report.json>

Gate ids follow the local UPGRADE_RULES.md table: G1/G1b version truth, G2 kitchen backend,
G3 startup flags, G4 plugin imports, G5 hard errors, G6 log diff, P1-P3 governance patches.
The dependency audit is D5 (it belongs to that doc's section 5), not G7: G7 is a real image
generation and this script never runs a workflow.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
TS_RE = re.compile(r"\[20\d\d-\d\d-\d\d [\d:.]+\]")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f-]{20,}")
PTR_RE = re.compile(r"0x[0-9a-f]+", re.I)
NUM_RE = re.compile(r"\d+(\.\d+)*")
VERSION_RE = re.compile(r"['\"](\d+\.\d+\.\d+)['\"]")
BACKEND_RE = re.compile(r"Found comfy_kitchen backend (\w+):.*?'available':\s*(True|False).*?'disabled':\s*(True|False)")

# A dependency move here means the CUDA/decode stack was touched; that is an incident, not an upgrade.
FROZEN_PACKAGES = re.compile(r"^(torch|torchvision|torchaudio|torchdata|numpy|av|cudnn|nvidia-|triton)", re.I)
POINTER_MARK = "本机治理入口（非上游内容）"
ACCELERATOR_BACKENDS = ("cuda", "hip", "ascend", "sdaap", "mlu", "musa", "xpu")


def normalize_line(line: str) -> str:
    s = ANSI_RE.sub("", line)
    s = TS_RE.sub("", s)
    s = UUID_RE.sub("UUID", s)
    s = PTR_RE.sub("PTR", s)
    s = NUM_RE.sub("N", s)
    return s.strip()[:160]


def normalized_lines(path: Path) -> set[str]:
    return {n for n in (normalize_line(ln) for ln in path.read_text(encoding="utf-8", errors="replace").splitlines()) if n}


def log_diff(old: Path, new: Path) -> dict:
    before, after = normalized_lines(old), normalized_lines(new)
    return {"new": sorted(after - before), "gone": sorted(before - after)}


def traceback_tail(block: str) -> str:
    for ln in reversed(block.splitlines()):
        s = ln.strip()
        if ":" in s and not s.startswith(("File ", "Traceback", "^", "#", "During handling")):
            return s[:200]
    return ""


def scan_startup_log(path: Path, classify: dict[str, str] = {}) -> dict:
    text = ANSI_RE.sub("", path.read_text(encoding="utf-8", errors="replace"))
    lines = text.splitlines()
    blocks = text.split("Traceback (most recent call last)")[1:]
    unclassified = [traceback_tail(b) for b in blocks if not any(needle in b for needle in classify)]
    return {
        "import_failed": sum(1 for ln in lines if "IMPORT FAILED" in ln),
        "errors": sum(1 for ln in lines if "ERROR" in ln),
        "error_samples": [ln.strip()[:200] for ln in lines if "ERROR" in ln][:5],
        "tracebacks": len(blocks),
        "unclassified_tracebacks": len(unclassified),
        "traceback_tails": [traceback_tail(b) for b in blocks][:5],
        "all_plugins_loaded": "所有插件加载成功" in text or "All plugins loaded" in text,
        "backends": {name: {"available": av == "True", "disabled": dis == "True"}
                     for name, av, dis in BACKEND_RE.findall(text)},
        "flash_attention": "Flash Attention" in text,
        "dynamic_vram": "DynamicVRAM support detected" in text or "Dynamic VRAM support detected" in text,
        "aimdo": "comfy-aimdo inited" in text,
    }


def patch_state(root: Path) -> dict:
    main_py = root / "main.py"
    text = main_py.read_text(encoding="utf-8", errors="replace") if main_py.is_file() else ""
    agents = root / "AGENTS.md"
    agents_text = agents.read_text(encoding="utf-8", errors="replace") if agents.is_file() else ""
    return {
        "mediapipe_imports": text.count("import mediapipe_patch"),
        "vram_threshold_patched": "torch_version_numeric < (2, 7)" in text,
        "vram_threshold_upstream": "torch_version_numeric < (2, 8)" in text,
        "agents_pointer": POINTER_MARK in agents_text,
    }


def kitchen_state(root: Path, pkg_dir: Path) -> dict:
    """The three markers do not share a directory: quant_ops.py belongs to ComfyUI core, the
    other two to the installed comfy_kitchen package (comfy_kitchen_patcher.py is the source
    of truth for those paths)."""
    targets = {"comfy/quant_ops.py": root / "comfy" / "quant_ops.py",
               "registry.py": pkg_dir / "registry.py",
               "backends/cuda/__init__.py": pkg_dir / "backends" / "cuda" / "__init__.py"}
    markers = {name: ("PATCHED" in path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None)
               for name, path in targets.items()}
    return {"files": markers, "patched": all(v for v in markers.values()) if all(v is not None for v in markers.values()) else None}


def parse_requirements(path: Path) -> dict:
    pinned = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if "==" not in line or line.startswith(("#", "-")):
            continue
        name, _, version = line.partition("==")
        pinned[name.strip().lower().replace("_", "-")] = version.strip()
    return pinned


def requirement_diff(old: dict, new: dict) -> dict:
    common = set(old) & set(new)
    changed = sorted(({"package": k, "before": old[k], "after": new[k],
                       "frozen": bool(FROZEN_PACKAGES.match(k))} for k in common if old[k] != new[k]),
                     key=lambda item: item["package"])
    return {"changed": changed,
            "added": {k: new[k] for k in sorted(set(new) - set(old))},
            "removed": sorted(set(old) - set(new))}


def read_stats(source: str) -> dict:
    if source.startswith("http://") or source.startswith("https://"):
        with urllib.request.urlopen(source, timeout=20) as resp:
            return json.loads(resp.read())
    return json.loads(Path(source).expanduser().read_text(encoding="utf-8"))


def stats_version(payload: dict) -> str:
    return payload.get("system", {}).get("comfyui_version", "")


def build_gates(root: Path, expected: str, log: Path | None, baseline: Path | None,
                stats_source: str | None, old_req: Path | None, new_req: Path | None,
                kitchen: Path | None, allow_changed: frozenset[str] = frozenset(),
                classify: dict[str, str] = {}) -> list[dict]:
    gates: list[dict] = []

    def add(gate_id: str, status: str, detail, note: str = "") -> None:
        gates.append({"id": gate_id, "status": status, "detail": detail, "note": note})

    version_file = root / "comfyui_version.py"
    if not version_file.is_file():
        add("G1-version-file", "FAIL", None, f"missing {version_file}")
        file_version = ""
    else:
        found = VERSION_RE.search(version_file.read_text(encoding="utf-8", errors="replace"))
        file_version = found.group(1) if found else ""
        add("G1-version-file", "PASS" if file_version == expected else "FAIL", file_version,
            f"expected {expected}")

    if stats_source:
        try:
            running = stats_version(read_stats(stats_source))
        except Exception as exc:
            running = ""
            add("G1b-version-runtime", "FAIL", None, f"cannot read stats: {exc}")
        else:
            add("G1b-version-runtime", "PASS" if running == expected else "FAIL", running,
                f"expected {expected}; key is system.comfyui_version")
    else:
        add("G1b-version-runtime", "SKIP", None, "no --stats-file/--stats-url")

    patches = patch_state(root)
    add("P1-mediapipe-import", "PASS" if patches["mediapipe_imports"] == 1 else "FAIL",
        patches["mediapipe_imports"], "main.py must import the proxy exactly once")
    if patches["vram_threshold_patched"] and not patches["vram_threshold_upstream"]:
        add("P2-vram-threshold", "PASS", "2.7", "dynamic VRAM threshold lowered")
    else:
        add("P2-vram-threshold", "FAIL", patches, "comfyui_post_update.py step not applied")
    add("P3-agents-pointer", "PASS" if patches["agents_pointer"] else "FAIL", patches["agents_pointer"],
        "AGENTS.md ships in the zip; the local pointer must be re-injected")

    if kitchen:
        state = kitchen_state(root, Path(kitchen))
        if state["patched"] is None:
            add("G2-kitchen-backend", "FAIL", state,
                "a marker file is missing: --kitchen-dir must be the installed comfy_kitchen package")
        else:
            add("G2-kitchen-backend", "PASS" if state["patched"] else "FAIL", state,
                "comfy/quant_ops.py, registry.py and backends/cuda/__init__.py must carry PATCHED")
    else:
        add("G2-kitchen-backend", "SKIP", None, "no --kitchen-dir")

    scan = scan_startup_log(Path(log), classify) if log else None
    if scan:
        add("G4-plugins", "PASS" if scan["import_failed"] == 0 else "FAIL", scan["import_failed"],
            "IMPORT FAILED count")
        counts = {"errors": scan["errors"], "tracebacks": scan["tracebacks"],
                  "unclassified_tracebacks": scan["unclassified_tracebacks"],
                  "traceback_tails": scan["traceback_tails"]}
        if scan["unclassified_tracebacks"]:
            add("G5-hard-errors", "FAIL", counts,
                "a Traceback in the startup stream is never harmless; classify it with --classify '<needle>=<reason>' only after proving it is pre-existing")
        elif scan["tracebacks"] or scan["errors"]:
            add("G5-hard-errors", "WARN", {**counts, "error_samples": scan["error_samples"],
                                           "classified": classify},
                "every remaining Traceback matched a --classify needle; the reason is part of the report")
        else:
            add("G5-hard-errors", "PASS", counts, "")
        gpu_backends = {k: v for k, v in scan["backends"].items() if k in ACCELERATOR_BACKENDS}
        backend_ok = bool(scan["backends"]) and all(
            scan["backends"].get(b, {}).get("available") and not scan["backends"].get(b, {}).get("disabled")
            for b in ("eager", "triton")) and any(
            b["available"] and not b["disabled"] for b in gpu_backends.values())
        add("G3-backend-flags", "PASS" if backend_ok and scan["flash_attention"] and scan["dynamic_vram"] else "WARN",
            {"backends": scan["backends"], "flash_attention": scan["flash_attention"],
             "dynamic_vram": scan["dynamic_vram"], "aimdo": scan["aimdo"]},
            "eager + triton + one accelerator backend available and un-disabled; foreign backends (hip/ascend) may be absent")
    else:
        add("G4-plugins", "SKIP", None, "no --log")
        add("G5-hard-errors", "SKIP", None, "no --log")
        add("G3-backend-flags", "SKIP", None, "no --log")

    if log and baseline:
        diff = log_diff(Path(baseline), Path(log))
        unexplained = [ln for ln in diff["new"] if "Traceback" in ln or "IMPORT FAILED" in ln]
        hard = [ln for ln in unexplained if "IMPORT FAILED" in ln]
        if scan and scan["unclassified_tracebacks"]:
            hard.append(f"{scan['unclassified_tracebacks']} unclassified Traceback block(s)")
        add("G6-log-diff", "FAIL" if hard else ("WARN" if unexplained or diff["new"] else "PASS"),
            {"new_count": len(diff["new"]), "gone_count": len(diff["gone"]),
             "hard": hard[:10], "new_lines": diff["new"][:20], "unexplained": unexplained[:10]},
            "classify every new line; only a new unclassified Traceback or IMPORT FAILED is a hard failure")
    else:
        add("G6-log-diff", "SKIP", None, "needs --log and --baseline-log")

    if old_req and new_req:
        diff = requirement_diff(parse_requirements(Path(old_req)), parse_requirements(Path(new_req)))
        blocked = [c["package"] for c in diff["changed"] if c["frozen"] and c["package"] not in allow_changed]
        removed = diff["removed"]
        detail = {"changed": diff["changed"], "added": diff["added"], "removed": removed,
                  "blocked_frozen_changes": blocked, "allow_changed": sorted(allow_changed)}
        if blocked or removed:
            add("D5-dependency-diff", "FAIL", detail,
                "a removal is always a failure; a frozen-stack move needs --allow-change")
        else:
            add("D5-dependency-diff", "WARN" if diff["added"] or diff["changed"] else "PASS", detail,
                "attribute every change and addition before accepting")
    else:
        add("D5-dependency-diff", "SKIP", None, "needs --old-req and --new-req snapshots")

    return gates


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True, help="ComfyUI deployment root")
    ap.add_argument("--expected-version", required=True, help="target version, e.g. 0.47.3")
    ap.add_argument("--log", help="new startup log (.err.log)")
    ap.add_argument("--baseline-log", help="previous version's startup log on the same machine")
    ap.add_argument("--stats-file", help="saved /system_stats JSON, or http://host:port/system_stats")
    ap.add_argument("--old-req", help="requirements snapshot before the upgrade")
    ap.add_argument("--new-req", help="requirements snapshot after the upgrade")
    ap.add_argument("--kitchen-dir", help="installed comfy_kitchen package directory")
    ap.add_argument("--allow-change", action="append", default=[],
                    help="package whose frozen-stack version move the user already approved (repeatable)")
    ap.add_argument("--classify", action="append", default=[],
                    help='prove a startup Traceback pre-existing: "<needle in the traceback block>=<reason>" (repeatable)')
    ap.add_argument("--json", help="write the full report here")
    args = ap.parse_args()

    root = Path(args.root).expanduser()
    if not root.is_dir():
        print(f"[FAIL] root not found: {root}", file=sys.stderr)
        return 30
    for label, raw in (("log", args.log), ("baseline-log", args.baseline_log),
                       ("old-req", args.old_req), ("new-req", args.new_req)):
        if raw and not Path(raw).expanduser().is_file():
            print(f"[FAIL] {label} not found: {raw}", file=sys.stderr)
            return 30

    allow = frozenset(name.strip().lower().replace("_", "-")
                      for chunk in args.allow_change for name in chunk.split(",") if name.strip())
    classify = {}
    for item in args.classify:
        needle, sep, reason = item.partition("=")
        if not sep or not needle.strip() or not reason.strip():
            print(f'[FAIL] --classify wants "<needle>=<reason>", got: {item}', file=sys.stderr)
            return 30
        classify[needle.strip()] = reason.strip()
    gates = build_gates(root, args.expected_version, args.log and Path(args.log),
                        args.baseline_log and Path(args.baseline_log), args.stats_file,
                        args.old_req and Path(args.old_req), args.new_req and Path(args.new_req),
                        args.kitchen_dir and Path(args.kitchen_dir), allow, classify)
    for gate in gates:
        print(f"{gate['id']:24} {gate['status']:4}  {json.dumps(gate['detail'], ensure_ascii=False, default=str) if gate['detail'] is not None else '-'}  | {gate['note']}")
    report = {"root": str(root), "expected_version": args.expected_version, "gates": gates,
              "summary": {s: sum(1 for g in gates if g["status"] == s) for s in ("PASS", "FAIL", "WARN", "SKIP")}}
    if args.json:
        Path(args.json).expanduser().write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[SUMMARY] {report['summary']}")
    if report["summary"]["FAIL"]:
        return 20
    return 0


if __name__ == "__main__":
    sys.exit(main())
