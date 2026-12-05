#!/usr/bin/env python3
"""Overlay an upstream ComfyUI source zip onto a local deployment, never touching local-only paths.

A source-zip deployment is updated by copying, not by `git pull`. This script copies every
top-level entry of the upstream Source zip except the paths the local machine owns (plugins, venv,
user data, assets, governance patches, dependency snapshots). Overlay replaces files and never
deletes them, so modules upstream removed stay on disk and are still imported at startup; clean
those leftovers after the first ImportError instead of expecting this script to do it.

Usage:
    python overlay_core.py --zip <ComfyUI-vX.Y.Z.zip> --dry-run
    python overlay_core.py --zip <ComfyUI-vX.Y.Z.zip> [--root <dir>] [--protect NAME]...

`--root` defaults to `comfyui_dir` in ~/.comfyui-studio/config.json (COMFYUI_STUDIO_CONFIG).
Exit codes: 0 overlaid, 1 refused or protection violated.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

PROTECT = {
    "custom_nodes", ".venv", "venv", "user", "userdata", "models", "input", "output",
    "extra_model_paths.yaml", "comfy_kitchen_patcher.py", "comfyui_post_update.py",
    "overlay_core.py", "start_comfy.bat", "kill_comfyui.py", "mediapipe_patch.py",
    ".update_backup", ".git", ".idea", ".vscode", "__pycache__", "web_custom_packages",
}

BACKUP_SUFFIXES = (".comfy_kitchen_backup", ".post_update_backup", ".update_backup")


def config_root() -> Path | None:
    raw = os.environ.get("COMFYUI_STUDIO_CONFIG", "~/.comfyui-studio/config.json")
    path = Path(raw).expanduser()
    if not path.is_file():
        return None
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    dir_ = cfg.get("comfyui_dir")
    return Path(dir_).expanduser() if dir_ else None


def protected(name: str, extra: frozenset[str] = frozenset()) -> bool:
    if name in PROTECT or name in extra:
        return True
    if name.endswith(BACKUP_SUFFIXES):
        return True
    # requirements<date>.txt are local dependency snapshots; requirements.txt is upstream's.
    return name.startswith("requirements") and name.endswith(".txt") and name != "requirements.txt"


def overlay(zip_path: Path, root: Path, dry_run: bool, extra: frozenset[str] = frozenset()) -> tuple[int, set[str]]:
    copied = 0
    skipped: set[str] = set()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            parts = Path(info.filename).parts
            if len(parts) < 2:
                continue
            if protected(parts[1], extra):
                skipped.add(parts[1])
                continue
            dst = root.joinpath(*parts[1:])
            if info.is_dir():
                if not dry_run:
                    dst.mkdir(parents=True, exist_ok=True)
                continue
            if not dry_run:
                dst.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(dst, "wb") as out:
                    shutil.copyfileobj(src, out)
                os.utime(dst, (time.mktime(info.date_time + (0, 0, -1)),) * 2)
            copied += 1
    return copied, skipped


def count_entries(plugins: Path) -> int:
    return len(list(plugins.iterdir())) if plugins.exists() else -1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--zip", required=True, help="upstream ComfyUI source zip")
    ap.add_argument("--root", help="deployment root (default: comfyui_dir from studio config)")
    ap.add_argument("--dry-run", action="store_true", help="count only, write nothing")
    ap.add_argument("--protect", action="append", default=[],
                    help="extra top-level entry to leave alone (repeatable)")
    args = ap.parse_args()

    zip_path = Path(args.zip).expanduser()
    if not zip_path.is_file():
        print(f"[FAIL] zip not found: {zip_path}", file=sys.stderr)
        return 1
    if args.root:
        root = Path(args.root).expanduser().resolve()
    else:
        root = config_root()
        if root is None:
            print("[FAIL] no --root and no comfyui_dir in studio config; run scripts/setup.py",
                  file=sys.stderr)
            return 1
    extra = frozenset(args.protect)

    plugins = root / "custom_nodes"
    before = count_entries(plugins)
    copied, skipped = overlay(zip_path, root, args.dry_run, extra)
    print(f"[{'DRY-RUN' if args.dry_run else 'OK'}] copied_files={copied}")
    if skipped:
        print(f"[PROTECT] skipped: {', '.join(sorted(skipped))}")
    if args.dry_run:
        return 0

    version_file = root / "comfyui_version.py"
    if not version_file.is_file():
        print(f"[FAIL] comfyui_version.py missing after overlay: {root}", file=sys.stderr)
        return 1
    print(f"[VERSION] {version_file.read_text(encoding='utf-8').strip()}")
    if before >= 0:
        after = count_entries(plugins)
        print(f"[CHECK] custom_nodes entries before={before} after={after}")
        if after != before:
            print("[FAIL] custom_nodes was written to, protection failed", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
