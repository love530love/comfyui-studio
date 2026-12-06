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

    def write_verdict(self, sid, verdict, findings, name=None, age=0.0, takes=None):
        """takes=None 沿用 `{sid}_h3.mp4`（视频 take 记录）；takes=[] 模拟只指到关键帧的 G3 记录。"""
        path = self.logs / (name or f"{sid}_verdict.json")
        data = {"jid": f"{sid}_h3", "verdict": verdict, "decision": "ship", "findings": findings}
        if takes is None:
            takes = [f"{sid}_h3.mp4"]
        if takes:
            data["takes"] = takes
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        t = time.time() - age
        os.utime(path, (t, t))
        return path

    def write_manifest(self, sid, video=None):
        """videos_manifest_ep04.json 的一条交付 take 记录，返回成片文件名。"""
        name = video or f"{sid}_h3.mp4"
        path = self.logs / "videos_manifest_ep04.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        data[sid] = {"video": str(self.video / name), "video_sha256": f"sha_{sid}",
                     "prompt_id": f"pid_{sid}"}
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return name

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

    def make_g3_evidence(self, name):
        (self.kf / "_qc_g3").mkdir(exist_ok=True)
        (self.kf / "_qc_g3" / name).write_bytes(b"PNG fake")
        return f"_qc_g3/{name}"

    def write_still(self, sid, put_frame=True):
        """shotlist 里的 video:false 镜：交付物是 canonical 静帧，不是 04_video 成片。"""
        shot = {"id": sid, "duration": 2.0, "video": False,
                "keyframe": f"03_keyframes/ep04/{sid}.png"}
        (self.tmp / "shotlist" / "ep04.yaml").write_text(
            yaml.safe_dump({"episode": 4, "scenes": [{"id": "S1", "shots": [shot]}]},
                           allow_unicode=True), encoding="utf-8")
        if put_frame:
            (self.kf / f"{sid}.png").write_bytes(b"PNG fake")

    def write_g3_rows(self, rows):
        """rows: [(镜短号, 判定, 依据)] → G3_QC.md 的逐镜判定表。"""
        lines = ["# G3", "", "## 逐镜判定", "", "| 镜 | 判定 | 依据 / 注 |", "|---|---|---|"]
        lines += [f"| {sid} | {verdict} | {note} |" for sid, verdict, note in rows]
        (self.kf / "G3_QC.md").write_text(chr(10).join(lines) + chr(10), encoding="utf-8")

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


# --- `video: false` 的镜按交付物判读：静帧就是它的像素，找不成片（F35） ---

    def test_still_ships_on_keyframe_and_g3_pass(self):
        self.write_still("ep04_s013")
        self.write_g3_rows([("s013", "PASS(注)", "四手两笔，两张纸面素白")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("交付静帧 ep04_s013.png", out.stdout)
        self.assertIn("未点名证据文件", out.stdout)

    def test_still_with_resolvable_evidence(self):
        self.write_still("ep04_s016")
        rel = self.make_g3_evidence("ep04_s016__thumb_box.png")
        self.write_g3_rows([("s016", "PASS", f"指腹压在空框上缘；证据 `{rel}`")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("证据可核 1 张", out.stdout)

    def test_still_without_g3_row_is_unjudged(self):
        self.write_still("ep04_s002")
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("交付物未判读", out.stdout)

    def test_still_missing_keyframe_blocks(self):
        self.write_still("ep04_s004", put_frame=False)
        self.write_g3_rows([("s004", "PASS", "黑连帽衫、记录仪居中")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("canonical 静帧不在盘上", out.stdout)

    def test_still_empty_basis_column_blocks(self):
        self.write_still("ep04_s009")
        self.write_g3_rows([("s009", "PASS", "")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("依据列为空", out.stdout)

    def test_still_dangling_evidence_blocks(self):
        self.write_still("ep04_s007")
        self.write_g3_rows([("s007", "PASS", "证据 `_qc_g3/ep04_s007__gone.png`")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("点名的证据文件在盘上都找不到", out.stdout)

    def test_still_g3_fail_blocks(self):
        self.write_still("ep04_s015")
        self.write_g3_rows([("s015", "FAIL_REGEN", "拇指没压到纸面")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("静帧未过", out.stdout)

    def test_still_ignores_failed_video_take(self):
        """视频 take 判 FAIL 但交付的是静帧：只警告，不把 G4 变红。"""
        self.write_still("ep04_s006")
        self.write_g3_rows([("s006", "PASS(注)", "单条疤在图左，右颊干净")])
        self.write_signoff([("ep04_s006", "FAIL（take 3）", "内部硬切")])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("但另有视频判读记录", out.stdout)


# --- verdict JSON 必须绑定到交付 take，否则关键帧裁决会污染视频口径（F37） ---

    def test_keyframe_verdict_cannot_clear_an_unsigned_video_shot(self):
        """反向漏判：G3 关键帧候选判 PASS，被 G4 当成该镜视频 take 已过 → 假绿灯。"""
        self.write_shotlist(["ep04_s016"])
        self.make_take("ep04_s016")
        rel = self.make_evidence("ep04_s016__kf.png")
        self.write_verdict("ep04_s016", "PASS", [{"item": "胸印字形", "ok": True, "evidence": rel}],
                           name="ep04_s016_regen2_verdict.json", takes=[])
        out = self.run_gate()
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("ep04_s016_regen2_verdict.json", out.stdout)
        self.assertIn("关键帧", out.stdout)

    def test_keyframe_verdict_cannot_override_a_signed_video_pass(self):
        """正向误伤：已签字的视频 PASS 被更早落盘的关键帧 FAIL 盖掉 → ep03 s003/s008/s009 实测形态。"""
        self.write_shotlist(["ep04_s003"])
        self.make_take("ep04_s003")
        rel = self.make_evidence("ep04_s003__win.png")
        self.write_signoff([("ep04_s003", "PASS（take 3）", f"交付窗无硬切，见 {rel}")])
        self.write_manifest("ep04_s003")
        self.write_verdict("ep04_s003", "FAIL_FIX",
                           [{"item": "胸印", "ok": False, "evidence": ""}],
                           name="ep04_s003_fix6_verdict.json", takes=[])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("ep04_s003_fix6_verdict.json", out.stdout)
        self.assertIn("不作为", out.stdout)

    def test_verdict_bound_to_delivered_take_authorizes(self):
        """绑定成立时 JSON 仍然是一等记录面：不能把修复做成「一律只认 md」。"""
        self.write_shotlist(["ep04_s011"])
        rel = self.make_evidence("ep04_s011__take.png")
        self.write_manifest("ep04_s011")
        self.write_verdict("ep04_s011", "PASS", [{"item": "手指数量", "ok": True, "evidence": rel}])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("verdict JSON 1 镜", out.stdout)

    def test_verdict_for_a_superseded_take_does_not_block_the_delivered_one(self):
        """manifest 已换到 regen3，旧的 regen2 FAIL 记录不得再把交付件判红。"""
        self.write_shotlist(["ep04_s018"])
        rel = self.make_evidence("ep04_s018__regen3.png")
        self.write_manifest("ep04_s018", video="ep04_s018_regen3.mp4")
        self.write_verdict("ep04_s018", "FAIL_REGEN", [{"item": "手", "ok": False, "evidence": ""}],
                           name="ep04_s018_regen2_verdict.json", takes=["ep04_s018_regen2.mp4"],
                           age=-300)
        self.write_verdict("ep04_s018", "PASS", [{"item": "手", "ok": True, "evidence": rel}],
                           name="ep04_s018_regen3_verdict.json", takes=["ep04_s018_regen3.mp4"])
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("ep04_s018_regen2_verdict.json", out.stdout)

    def test_manifest_prompt_id_counts_as_a_take_binding(self):
        """机读记录常用 prompt_id 指代 take，不写文件名，也算绑定。"""
        self.write_shotlist(["ep04_s024"])
        rel = self.make_evidence("ep04_s024__pid.png")
        self.write_manifest("ep04_s024")
        path = self.logs / "ep04_s024_verdict.json"
        path.write_text(json.dumps(
            {"jid": "ep04_s024_h3", "verdict": "PASS", "decision": "ship", "prompt_id": "pid_ep04_s024",
             "findings": [{"item": "疤", "ok": True, "evidence": rel}]}, ensure_ascii=False),
            encoding="utf-8")
        out = self.run_gate()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()
