import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "g3_state_gate.py"


def shot(shot_id, acceptance):
    return {"id": shot_id, "duration": 3.5, "acceptance": acceptance}


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "shotlist").mkdir()
        self.kfdir = self.tmp / "03_keyframes" / "ep04"
        self.kfdir.mkdir(parents=True)

    def write_shotlist(self, shots):
        data = {"episode": 4, "duration_target": 80.0, "scenes": [{"id": "S1", "shots": shots}]}
        (self.tmp / "shotlist" / "ep04.yaml").write_text(
            yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    def write_signoff(self, rows, section="## 逐镜判定"):
        body = "\n".join(f"| {r[0]} | {r[1]} | {r[2]} |" for r in rows)
        (self.kfdir / "G3_QC.md").write_text(
            f"# G3\n\n{section}\n\n| 镜 | 判定 | 依据 / 注 |\n| --- | --- | --- |\n{body}\n",
            encoding="utf-8")

    def make_evidence(self, name="ep04_s011__fold.png"):
        (self.kfdir / "_qc_g3").mkdir(exist_ok=True)
        (self.kfdir / "_qc_g3" / name).write_bytes(b"\x89PNG\r\n")
        return f"_qc_g3/{name}"

    def run_gate(self, episode="04"):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--project", str(self.tmp), "--episode", episode],
            capture_output=True, text=True, encoding="utf-8")

    def test_no_state_items_is_a_pass(self):
        self.write_shotlist([shot("ep04_s001", ["台面有一只封口杯", "无雨痕"])])
        self.write_signoff([("s001", "PASS", "杯在台面")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_state_pass_without_evidence_fails(self):
        self.write_shotlist([shot("ep04_s011", ["纸折两次后塞进袋底"])])
        self.write_signoff([("s011", "PASS", "画面里纸折两次，与验收一致")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("无落盘证据", out.stdout)

    def test_state_pass_with_existing_crop_passes(self):
        self.write_shotlist([shot("ep04_s011", ["纸折两次后塞进袋底"])])
        rel = self.make_evidence()
        self.write_signoff([("s011", "PASS", f"折痕见 {rel}")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_missing_row_for_state_shot_fails(self):
        self.write_shotlist([shot("ep04_s018", ["钥匙转半圈上锁"])])
        self.write_signoff([("s001", "PASS", "无关镜")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("无该镜行", out.stdout)

    def test_fail_verdict_needs_no_evidence(self):
        self.write_shotlist([shot("ep04_s018", ["钥匙转半圈上锁"])])
        self.write_signoff([("s018", "FAIL", "锁孔里没有钥匙")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_negated_state_wording_is_not_a_state_item(self):
        self.write_shotlist([shot("ep04_s003", ["门不要关上", "never folded"])])
        self.write_signoff([("s003", "PASS", "门开着")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_surgery_table_crop_does_not_count_as_evidence(self):
        self.write_shotlist([shot("ep04_s011", ["纸折两次后塞进袋底"])])
        self.make_evidence("ep04_s011__before.png")
        self.write_signoff([("s011", "PASS", "整帧见 ep04_s011__before.png")], section="## 确定性手术")
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("无该镜行", out.stdout)

    def test_unresolvable_evidence_path_warns(self):
        self.write_shotlist([shot("ep04_s011", ["纸折两次后塞进袋底"])])
        self.write_signoff([("s011", "PASS", "折痕见 _qc_g3/ep04_s011__gone.png")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("找不到文件", out.stdout)

    def test_episode_zero_padding(self):
        self.write_shotlist([shot("ep04_s011", ["纸折两次后塞进袋底"])])
        self.write_signoff([("s011", "PASS", "整帧，无裁图")])
        out = self.run_gate(episode="4")
        self.assertEqual(out.returncode, 1)
        self.assertIsNone(re.search(r"ep4[^0-9]", out.stdout + out.stderr), out.stdout + out.stderr)

    def test_missing_shotlist_is_a_config_error(self):
        out = self.run_gate()
        self.assertEqual(out.returncode, 2)


if __name__ == "__main__":
    unittest.main()
