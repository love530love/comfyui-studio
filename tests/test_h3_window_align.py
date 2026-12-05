import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "h3_window_align.py"


class WindowAlignTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.plans = self.tmp / "plans"
        self.specs = self.tmp / "specs"
        self.plans.mkdir()
        self.specs.mkdir()
        self.shotlist = self.tmp / "ep04.yaml"
        self.manifest = self.tmp / "videos_manifest_ep04.json"

    def write(self, sid, plan=None, spec=None, shotlist=None, manifest=None, psha="a" * 64,
              last_beat=1.9, frames=124):
        if plan is not None:
            (self.plans / f"{sid}.yaml").write_text(
                yaml.safe_dump({"shot": sid, "trim_seconds": plan}), encoding="utf-8")
        if spec is not None:
            (self.specs / f"{sid}.spec.json").write_text(json.dumps(
                {"shot": sid, "trim_seconds": spec, "prompt_sha256": psha,
                 "beats_last_end_s": last_beat, "length_frames": frames}), encoding="utf-8")
        self._shotlist(sid, shotlist)
        self._manifest(sid, manifest, psha)

    def _shotlist(self, sid, dur):
        data = {"episode": 4, "scenes": [{"id": "S1", "shots": [{"id": sid, "duration": dur}]}]}
        self.shotlist.write_text(yaml.safe_dump(data), encoding="utf-8")

    def _manifest(self, sid, trim, psha):
        prev = json.loads(self.manifest.read_text(encoding="utf-8")) if self.manifest.exists() else {}
        prev[sid] = {"trim_seconds": trim, "prompt_sha256": psha}
        self.manifest.write_text(json.dumps(prev), encoding="utf-8")

    def run_gate(self, extra=()):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--shotlist", str(self.shotlist), "--plans", str(self.plans),
             "--specs", str(self.specs), "--manifest", str(self.manifest), *extra],
            capture_output=True, text=True, encoding="utf-8")

    def test_aligned_is_a_pass(self):
        self.write("ep04_s017", plan=2.0, spec=2.0, shotlist=2.0, manifest=2.0)
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("drift=0", out.stdout)

    def test_shotlist_drift_fails(self):
        self.write("ep04_s018", plan=4.8, spec=4.8, shotlist=3.5, manifest=4.8)
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("shotlist cut 3.5s", out.stdout)

    def test_stale_spec_fails(self):
        self.write("ep04_s017", plan=2.0, spec=3.0, shotlist=2.0, manifest=2.0)
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("not recompiled", out.stdout)

    def test_manifest_trim_only_warns(self):
        self.write("ep04_s017", plan=2.0, spec=2.0, shotlist=2.0, manifest=3.0, last_beat=1.9)
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("predates the plan value", out.stdout)

    def test_rendered_prompt_mismatch_fails(self):
        self.write("ep04_s017", plan=2.0, spec=2.0, shotlist=2.0, manifest=2.0,
                   psha="b" * 64)
        self._manifest("ep04_s017", 2.0, "a" * 64)
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("prompt_sha256", out.stdout)

    def test_shot_absent_from_a_loaded_shotlist_fails(self):
        self.write("ep04_s017", plan=2.0, spec=2.0, shotlist=2.0, manifest=2.0)
        self._shotlist("ep04_s099", 2.0)
        out = self.run_gate(extra=("--only", "ep04_s017"))
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertIn("absent from the shotlist", out.stdout)

    def test_missing_prompt_sha_fails(self):
        self.write("ep04_s017", plan=2.0, spec=2.0, shotlist=2.0, manifest=2.0, psha="")
        out = self.run_gate()
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertIn("recorded in neither", out.stdout)

    def test_dd15_last_beat_not_before_trim(self):
        self.write("ep04_s017", plan=2.0, spec=2.0, shotlist=2.0, manifest=2.0, last_beat=2.0)
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("DD-15", out.stdout)

    def test_trim_beyond_generated_frames(self):
        self.write("ep04_s020", plan=5.3, spec=5.3, shotlist=5.3, manifest=5.3, last_beat=5.0)
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("exceeds 124 frames", out.stdout)

    def test_shot_without_plan_is_silent(self):
        self._shotlist("ep04_s002", 2.5)
        self._manifest("ep04_s002", 2.5, "c" * 64)
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("drift=0", out.stdout)


if __name__ == "__main__":
    unittest.main()
