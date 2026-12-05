import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "comfyui-upgrade" / "scripts" / "upgrade_gates.py"

spec = importlib.util.spec_from_file_location("upgrade_gates_mod", SCRIPT)
gates = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gates)

GOOD_LOG = """\
[INFO] Found comfy_kitchen backend eager: {'available': True, 'disabled': False}
[INFO] Found comfy_kitchen backend cuda: {'available': True, 'disabled': False}
[INFO] Found comfy_kitchen backend triton: {'available': True, 'disabled': False}
[INFO] Using Flash Attention
[INFO] DynamicVRAM support detected and enabled
[INFO] comfy-aimdo inited for GPU: RTX 3090 (VRAM: 24575 MB)
All plugins loaded
"""

BAD_LOG = GOOD_LOG.replace("disabled': False", "disabled': True") + (
    "IMPORT FAILED: ComfyUI-Foo\n"
    "Traceback (most recent call last):\n  ModuleNotFoundError: No module named 'gone'\n"
)


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


class NormalizeTests(unittest.TestCase):
    def test_normalize_flattens_noise(self):
        line = "[2026-12-05 20:10:12.536] \x1b[32m[INFO]\x1b[0m took 7.49 s at 0x7ffd12ab for 1f0a55c8-9d3b-4a1e-8a1b-2c3d4e5f6a7b"
        out = gates.normalize_line(line)
        self.assertNotIn("2026", out)
        self.assertIn("N", out)
        self.assertIn("PTR", out)
        self.assertIn("UUID", out)

    def test_log_diff(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        old = write(tmp / "old.log", "startup line A\nonly in old 12\n")
        new = write(tmp / "new.log", "startup line A\nonly in new 34\n")
        diff = gates.log_diff(old, new)
        self.assertEqual(diff["new"], ["only in new N"])
        self.assertEqual(diff["gone"], ["only in old N"])


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_clean_log(self):
        scan = gates.scan_startup_log(write(self.tmp / "new.log", GOOD_LOG))
        self.assertEqual((scan["import_failed"], scan["errors"], scan["tracebacks"]), (0, 0, 0))
        self.assertTrue(scan["flash_attention"] and scan["dynamic_vram"] and scan["aimdo"])
        self.assertEqual(scan["backends"]["cuda"], {"available": True, "disabled": False})

    def test_broken_log(self):
        scan = gates.scan_startup_log(write(self.tmp / "bad.log", BAD_LOG))
        self.assertEqual(scan["import_failed"], 1)
        self.assertEqual(scan["tracebacks"], 1)
        self.assertEqual(scan["unclassified_tracebacks"], 1)
        self.assertEqual(scan["traceback_tails"], ["ModuleNotFoundError: No module named 'gone'"])
        self.assertTrue(scan["backends"]["cuda"]["disabled"])

    def test_classified_traceback(self):
        log = GOOD_LOG + ("Traceback (most recent call last):\n"
                          '  File "AiHelper.py", line 120, in start\n'
                          "OSError: [Errno 10048] error while attempting to bind on address\n")
        path = write(self.tmp / "known.log", log)
        self.assertEqual(gates.scan_startup_log(path)["unclassified_tracebacks"], 1)
        scan = gates.scan_startup_log(path, {"AiHelper.py": "orphan holds the helper port"})
        self.assertEqual((scan["tracebacks"], scan["unclassified_tracebacks"]), (1, 0))


class PatchAndRequirementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_patch_state(self):
        write(self.tmp / "main.py", "import mediapipe_patch  # proxy\nif torch_version_numeric < (2, 7):\n")
        write(self.tmp / "AGENTS.md", "> **本机治理入口（非上游内容）**：先读 UPGRADE_RULES.md\n")
        state = gates.patch_state(self.tmp)
        self.assertEqual(state["mediapipe_imports"], 1)
        self.assertTrue(state["vram_threshold_patched"])
        self.assertFalse(state["vram_threshold_upstream"])
        self.assertTrue(state["agents_pointer"])

    def test_missing_files_read_as_unpatched(self):
        state = gates.patch_state(self.tmp)
        self.assertEqual(state["mediapipe_imports"], 0)
        self.assertFalse(state["agents_pointer"])

    def test_kitchen_state(self):
        root = self.tmp / "deploy"
        (root / "comfy").mkdir(parents=True)
        pkg = self.tmp / "comfy_kitchen"
        (pkg / "backends" / "cuda").mkdir(parents=True)
        write(root / "comfy" / "quant_ops.py", "# PATCHED: cu130 check off\n")
        for rel in ("registry.py", "backends/cuda/__init__.py"):
            write(pkg / rel, "# PATCHED: bypass check\n")
        self.assertTrue(gates.kitchen_state(root, pkg)["patched"])
        write(pkg / "registry.py", "# plain\n")
        self.assertFalse(gates.kitchen_state(root, pkg)["patched"])
        self.assertIsNone(gates.kitchen_state(root, self.tmp / "absent")["patched"])
        self.assertIsNone(gates.kitchen_state(self.tmp / "no-core", pkg)["files"]["comfy/quant_ops.py"])

    def test_requirement_parsing_and_diff(self):
        old = write(self.tmp / "before.txt", "torch==2.7.1+cu126\nAv==17.0.1\nnumpy==2.4.4\n# comment\n-r other.txt\ngone==1.0\n")
        new = write(self.tmp / "after.txt", "torch==2.7.1+cu126\nAV==17.1.0\nnumpy==2.4.5\nnew_pkg==0.3.8\n")
        diff = gates.requirement_diff(gates.parse_requirements(old), gates.parse_requirements(new))
        self.assertEqual(sorted(c["package"] for c in diff["changed"]), ["av", "numpy"])
        self.assertTrue([c for c in diff["changed"] if c["package"] == "av"][0]["frozen"])
        self.assertEqual(diff["added"], {"new-pkg": "0.3.8"})
        self.assertEqual(diff["removed"], ["gone"])
        self.assertNotIn("comment", gates.parse_requirements(old))


class GateAggregationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "deploy"
        self.root.mkdir()
        write(self.root / "comfyui_version.py", '__version__ = "0.47.3"\n')
        write(self.root / "main.py", "import mediapipe_patch\nif torch_version_numeric < (2, 7):\n")
        write(self.root / "AGENTS.md", "本机治理入口（非上游内容）\n")
        self.log = write(self.tmp / "new.err.log", GOOD_LOG)
        self.baseline = write(self.tmp / "old.err.log", GOOD_LOG + "legacy line\n")

    def statuses(self, **kw):
        merged = {"root": self.root, "expected": "0.47.3", "log": self.log, "baseline": self.baseline,
                  "stats_source": None, "old_req": None, "new_req": None, "kitchen": None,
                  "allow_changed": frozenset(), "classify": {}}
        merged.update(kw)
        built = gates.build_gates(**merged)
        return {g["id"]: g["status"] for g in built}, built

    def test_all_green(self):
        status, _ = self.statuses()
        self.assertEqual(set(status.values()), {"PASS", "SKIP"})
        self.assertEqual(status["G1-version-file"], "PASS")
        self.assertEqual(status["G6-log-diff"], "PASS")

    def test_wrong_version_fails(self):
        status, _ = self.statuses(expected="0.99.9")
        self.assertEqual(status["G1-version-file"], "FAIL")

    def test_stats_reads_runtime_version(self):
        stats = write(self.tmp / "stats.json", json.dumps({"system": {"comfyui_version": "0.47.3"}}))
        status, _ = self.statuses(stats_source=str(stats))
        self.assertEqual(status["G1b-version-runtime"], "PASS")
        bad = write(self.tmp / "bad.json", json.dumps({"system": {"version": "0.47.3"}}))
        status, _ = self.statuses(stats_source=str(bad))
        self.assertEqual(status["G1b-version-runtime"], "FAIL")

    def test_frozen_dependency_change_fails(self):
        old = write(self.tmp / "before.txt", "torch==2.7.1+cu126\nnumpy==2.4.4\n")
        new = write(self.tmp / "after.txt", "torch==2.8.0+cu128\nnumpy==2.4.4\n")
        status, _ = self.statuses(old_req=old, new_req=new)
        self.assertEqual(status["D5-dependency-diff"], "FAIL")

    def test_added_package_is_warn(self):
        old = write(self.tmp / "before.txt", "numpy==2.4.4\n")
        new = write(self.tmp / "after.txt", "numpy==2.4.4\nnh3==0.3.8\n")
        status, _ = self.statuses(old_req=old, new_req=new)
        self.assertEqual(status["D5-dependency-diff"], "WARN")

    def test_broken_log_fails_g4_g5_g6(self):
        bad = write(self.tmp / "bad.err.log", BAD_LOG)
        status, _ = self.statuses(log=bad)
        self.assertEqual(status["G4-plugins"], "FAIL")
        self.assertEqual(status["G5-hard-errors"], "FAIL")
        self.assertEqual(status["G3-backend-flags"], "WARN")
        self.assertEqual(status["G6-log-diff"], "FAIL")

    def test_errors_without_traceback_warn(self):
        log = write(self.tmp / "warn.err.log", GOOD_LOG + "[ERROR] optional dep missing: foo\n")
        status, built = self.statuses(log=log)
        self.assertEqual(status["G5-hard-errors"], "WARN")
        g5 = [g for g in built if g["id"] == "G5-hard-errors"][0]
        self.assertEqual(g5["detail"]["errors"], 1)
        self.assertIn("optional dep missing", g5["detail"]["error_samples"][0])

    def test_classified_traceback_downgrades_g5_g6(self):
        log = write(self.tmp / "orphan.err.log", GOOD_LOG + (
            "Traceback (most recent call last):\n"
            '  File "AiHelper.py", line 120, in start\n'
            "OSError: [Errno 10048] error while attempting to bind on address\n"))
        self.assertEqual(self.statuses(log=log)[0]["G5-hard-errors"], "FAIL")
        status, _ = self.statuses(log=log, classify={"AiHelper.py": "orphan holds the helper port"})
        self.assertEqual((status["G5-hard-errors"], status["G6-log-diff"]), ("WARN", "WARN"))

    def test_foreign_backends_absent_still_pass_g3(self):
        log = write(self.tmp / "amd-free.log", GOOD_LOG + (
            "Found comfy_kitchen backend hip: {'available': False, 'disabled': False}\n"
            "Found comfy_kitchen backend ascend: {'available': False, 'disabled': False}\n"))
        status, _ = self.statuses(log=log)
        self.assertEqual(status["G3-backend-flags"], "PASS")

    def test_approved_frozen_change_warns(self):
        old = write(self.tmp / "before.txt", "av==17.0.1\nnumpy==2.4.4\n")
        new = write(self.tmp / "after.txt", "av==17.1.0\nnumpy==2.4.4\n")
        status, _ = self.statuses(old_req=old, new_req=new)
        self.assertEqual(status["D5-dependency-diff"], "FAIL")
        status, _ = self.statuses(old_req=old, new_req=new, allow_changed=frozenset({"av"}))
        self.assertEqual(status["D5-dependency-diff"], "WARN")

    def test_removal_never_allowed(self):
        old = write(self.tmp / "before.txt", "numpy==2.4.4\ngone==1.0\n")
        new = write(self.tmp / "after.txt", "numpy==2.4.4\n")
        status, _ = self.statuses(old_req=old, new_req=new, allow_changed=frozenset({"gone"}))
        self.assertEqual(status["D5-dependency-diff"], "FAIL")


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "deploy"
        self.root.mkdir()
        write(self.root / "comfyui_version.py", '__version__ = "0.47.3"\n')
        write(self.root / "main.py", "import mediapipe_patch\nif torch_version_numeric < (2, 7):\n")
        write(self.root / "AGENTS.md", "本机治理入口（非上游内容）\n")
        self.log = write(self.tmp / "new.err.log", GOOD_LOG)

    def run_cli(self, *extra):
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root),
                               "--expected-version", "0.47.3", *extra],
                              capture_output=True, text=True)

    def test_classify_needs_reason(self):
        rc = self.run_cli("--log", str(self.log), "--classify", "no-reason-here")
        self.assertEqual(rc.returncode, 30)
        self.assertIn("--classify wants", rc.stderr)

    def test_green_run_exit_zero(self):
        out_file = self.tmp / "report.json"
        rc = self.run_cli("--log", str(self.log), "--json", str(out_file))
        self.assertEqual(rc.returncode, 0, rc.stdout + rc.stderr)
        report = json.loads(out_file.read_text(encoding="utf-8"))
        self.assertEqual(report["summary"]["FAIL"], 0)
        self.assertIn("G1-version-file", json.dumps(report))

    def test_missing_input_exit_30(self):
        rc = self.run_cli("--log", str(self.tmp / "absent.log"))
        self.assertEqual(rc.returncode, 30)
        self.assertIn("log not found", rc.stderr)

    def test_fail_exit_20(self):
        rc = self.run_cli("--expected-version", "0.99.9")
        self.assertEqual(rc.returncode, 20)
        self.assertIn("[SUMMARY]", rc.stdout)

    def test_allow_change_flag_reaches_d5(self):
        old = write(self.tmp / "before.txt", "av==17.0.1\nnumpy==2.4.4\n")
        new = write(self.tmp / "after.txt", "av==17.1.0\nnumpy==2.4.4\n")
        common = ("--log", str(self.log), "--old-req", str(old), "--new-req", str(new))
        rc = self.run_cli(*common)
        self.assertEqual(rc.returncode, 20, rc.stdout + rc.stderr)
        out_file = self.tmp / "report.json"
        rc = self.run_cli(*common, "--allow-change", "AV,av", "--json", str(out_file))
        self.assertEqual(rc.returncode, 0, rc.stdout + rc.stderr)
        report = json.loads(out_file.read_text(encoding="utf-8"))
        d5 = [g for g in report["gates"] if g["id"] == "D5-dependency-diff"][0]
        self.assertEqual(d5["status"], "WARN")
        self.assertEqual(d5["detail"]["allow_changed"], ["av"])


if __name__ == "__main__":
    unittest.main()
