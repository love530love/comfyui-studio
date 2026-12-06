import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "g4_verdict_gate.py"


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "shotlist").mkdir()
        self.logs = self.tmp / "09_logs"
        self.logs.mkdir()
        self.video = self.tmp / "04_video" / "ep04"
        self.video.mkdir(parents=True)
        self.kf = self.tmp / "03_keyframes" / "ep04"
        self.kf.mkdir(parents=True)

    def write_shotlist(self, ids):
        scenes = [{"id": "S1", "shots": [{"id": i, "duration": 3.5} for i in ids]}]
        (self.tmp / "shotlist" / "ep04.yaml").write_text(
            yaml.safe_dump({"episode": 4, "scenes": scenes}, allow_unicode=True), encoding="utf-8")

    def write_verdict(self, sid, verdict, findings, name=None, age=0.0):
        path = self.logs / (name or f"{sid}_verdict.json")
        path.write_text(json.dumps(
            {"jid": f"{sid}_h3", "verdict": verdict, "decision": "ship", "findings": findings},
            ensure_ascii=False), encoding="utf-8")
        t = time.time() - age
        os.utime(path, (t, t))
        return path

    def write_signoff(self, sections):
        """sections: [(sid, verdict_line, body)]，按出现顺序即 take 顺序。"""
        blocks = ["# G4"]
        for sid, verdict, body in sections:
            blocks.append(f"## {sid}（seed 4001，trim 3.5s）— {verdict}\n\n{body}\n")
        (self.video / "G4_QC.md").write_text("\n".join(blocks), encoding="utf-8")

    def make_evidence(self, name="ep04_s011__hand.png"):
        (self.kf / "_qc_g4").mkdir(exist_ok=True)
        (self.kf / "_qc_g4" / name).write_bytes(b"\x89PNG\r\n")
        return f"_qc_g4/{name}"

    def make_take(self, sid):
        (self.video / f"{sid}_h3.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return self.video / f"{sid}_h3.mp4"

    def run_gate(self, episode="04"):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--project", str(self.tmp), "--episode", episode],
            capture_output=True, text=True, encoding="utf-8")

    def test_pass_with_resolvable_evidence(self):
        self.write_shotlist(["ep04_s011"])
        rel = self.make_evidence()
        self.write_verdict("ep04_s011", "PASS", [{"item": "手指数量", "ok": True, "evidence": rel}])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_pass_without_evidence_file_fails(self):
        self.write_shotlist(["ep04_s011"])
        self.write_verdict("ep04_s011", "PASS",
                           [{"item": "手指数量", "ok": True, "evidence": "放大后看是五根"}])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("没有可核证的落盘证据", out.stdout)

    def test_unmeasured_evidence_is_not_a_pass(self):
        self.write_shotlist(["ep04_s011"])
        rel = self.make_evidence()
        self.write_verdict("ep04_s011", "PASS",
                           [{"item": "疤走向", "ok": True, "evidence": f"{rel}，ORB 测不出"}])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("not measured 不是 pass", out.stdout)

    def test_unknown_verdict_word_blocks(self):
        self.write_shotlist(["ep04_s011"])
        self.make_evidence()
        self.write_verdict("ep04_s011", "看起来还行", [{"item": "a", "ok": True, "evidence": "x.png"}])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("不在词表", out.stdout)

    def test_latest_take_fail_overrides_earlier_pass(self):
        self.write_shotlist(["ep04_s011"])
        rel = self.make_evidence()
        self.write_verdict("ep04_s011", "PASS", [{"item": "a", "ok": True, "evidence": rel}],
                           name="ep04_s011_verdict.json", age=600)
        self.write_verdict("ep04_s011", "FAIL_REGEN", [{"item": "a", "ok": False, "evidence": ""}],
                           name="ep04_s011_regen2_verdict.json")
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("已过期，不得复用", out.stdout)

    def test_no_record_but_take_exists_is_an_unsigned_shot(self):
        self.write_shotlist(["ep04_s007"])
        self.make_take("ep04_s007")
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("有成片（ep04_s007_h3.mp4）但无判读记录", out.stdout)

    def test_no_record_and_no_take_is_unproduced(self):
        self.write_shotlist(["ep04_s007"])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("尚未产出", out.stdout)

    def test_empty_signoff_surface_is_announced_once(self):
        self.write_shotlist(["ep04_s002", "ep04_s003"])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("两个记录面都空", out.stdout)
        self.assertIn("按「未记录」计", out.stdout)

    def test_md_section_counts_as_a_signoff(self):
        self.write_shotlist(["ep04_s018"])
        rel = self.make_evidence("ep04_s018__key.png")
        self.write_signoff([("ep04_s018", "**PASS**（take 4，机制路线兑现）", f"钥匙转半圈见 {rel}")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_md_last_section_wins(self):
        self.write_shotlist(["ep04_s013"])
        rel = self.make_evidence("ep04_s013__a.png")
        self.write_signoff([
            ("ep04_s013", "FAIL（take 1，严重）", "整帧塌了"),
            ("ep04_s013", "PASS(注)（take 2）", f"见 {rel}"),
            ("ep04_s013", "FAIL（take 3，决定性 = 硬切）", "候选首帧不晋升"),
        ])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("最新判定 FAIL", out.stdout)

    def test_md_pass_without_readable_evidence_fails(self):
        self.write_shotlist(["ep04_s012"])
        self.write_signoff([("ep04_s012", "PASS", "整帧看没有畸变，无需裁图")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("没有任何可核证的", out.stdout)

    def test_non_verdict_json_is_ignored(self):
        self.write_shotlist(["ep04_s005"])
        (self.logs / "ep04_s005_runlog.json").write_text(
            json.dumps({"jid": "ep04_s005_h3", "frames": 124}), encoding="utf-8")
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("无判读记录", out.stdout)

    def test_both_surfaces_warns(self):
        self.write_shotlist(["ep04_s011"])
        rel = self.make_evidence()
        self.write_verdict("ep04_s011", "PASS", [{"item": "a", "ok": True, "evidence": rel}])
        self.write_signoff([("ep04_s011", "PASS", f"见 {rel}")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("两个记录面", out.stdout)

    def test_missing_shotlist_is_a_config_error(self):
        out = self.run_gate()
        self.assertEqual(out.returncode, 2)


if __name__ == "__main__":
    unittest.main()
