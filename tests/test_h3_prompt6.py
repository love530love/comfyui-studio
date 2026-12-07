import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "h3_prompt6.py"

ANCHORS = {
    "schema": "h3-prompt6-anchors/v1",
    "characters": {
        "hero": {
            "appearance": "28-year-old man, short black hair, pale skin, one old pale healed scar on his left cheek"
        }
    },
    "props": {"bag": "transparent bag of ice cubes, plain, no print, meltwater dripping"},
}


def make_plan(**overrides):
    plan = {
        "schema": "h3-prompt6-plan/v1",
        "shot": "ep99_s001",
        "task_types": ["keyframe completion"],
        "trim_seconds": 4.0,
        "length_frames": 124,
        "pictures": [
            {"n": 1, "role": "first_frame", "file": "03_keyframes/ep99/ep99_s001.png",
             "description": "medium shot of the man at the doorway, bag on the floor"},
        ],
        "subjects": [
            {"n": 1, "anchor": "hero", "noun": "young man", "appears_in": ["Shot 1"],
             "features": "yellow delivery raincoat"},
            {"n": 2, "anchor": "bag", "noun": "ice bag", "appears_in": ["Shot 1"]},
        ],
        "summary_text": "Convert the keyframe into a five-second hold at the doorway.",
        "retention": [
            {"label": "<Picture 1>", "context": "[Shot 1] first frame", "marker": "fully_preserved",
             "note": "the composition and prop placement hold for the whole shot"},
            {"label": "<Subject 1>", "marker": "fully_preserved",
             "note": "identity and wardrobe stay unchanged"},
            {"label": "<Subject 2>", "marker": "partially_preserved",
             "note": "meltwater may drip, the bag stays on the floor"},
        ],
        "style": "Cold teal night light, shallow depth of field.",
        "shots": [
            {"text": "He stands just inside the threshold and does not step out. The bag stays on the floor the whole shot.",
             "camera": "The camera pushes in very slowly, a small steady amplitude, no pan, no tilt, no cut.",
             "beats": [{"end_s": 1.5}, {"end_s": 3.6}]},
        ],
        "soundscape": "door hinge creak, water dripping, faint fluorescent buzz",
        "music": "N/A",
        "visible_text": [],
        "single_person": True,
        "invariants": ["the bag stays on the floor the whole shot"],
    }
    plan.update(overrides)
    return plan


def run_compiler(tmp: Path, plan: dict, anchors: dict = None) -> subprocess.CompletedProcess:
    plan_path = tmp / "plan.yaml"
    anchors_path = tmp / "anchors.yaml"
    plan_path.write_text(yaml.safe_dump(plan, allow_unicode=True, sort_keys=False), encoding="utf-8")
    anchors_path.write_text(yaml.safe_dump(anchors or ANCHORS, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--plan", str(plan_path), "--anchors", str(anchors_path),
         "--out-dir", str(tmp / "out")],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )


class H3Prompt6Test(unittest.TestCase):
    def test_compile_full_plan(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, make_plan())
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            prompt = (tmp / "out" / "ep99_s001.prompt.txt").read_text(encoding="utf-8").rstrip("\n")
            headers = ["subject_definitions:", "summary:", "retention_analysis:",
                       "detailed_description:", "overall_soundscape:", "non_diegetic_music:"]
            positions = [prompt.index(header) for header in headers]
            self.assertEqual(positions, sorted(positions))
            self.assertIn("<Subject 1> is the young man whose appearance comes from <Picture 1>", prompt)
            self.assertIn("[Shot 1] The shot begins exactly from <Picture 1>.", prompt)
            self.assertIn("no readable text anywhere in frame", prompt)
            spec = json.loads((tmp / "out" / "ep99_s001.spec.json").read_text(encoding="utf-8"))
            self.assertEqual(spec["prompt_sha256"], hashlib.sha256(prompt.encode()).hexdigest())
            check = json.loads((tmp / "out" / "ep99_s001.check.json").read_text(encoding="utf-8"))
            self.assertEqual(check["block"], 0, [item for item in check["results"] if item["status"] == "FAIL"])

    def test_anchor_injection_changes_prompt(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, make_plan())
            self.assertEqual(result.returncode, 0)
            first = json.loads((tmp / "out" / "ep99_s001.spec.json").read_text(encoding="utf-8"))["prompt_sha256"]
            swapped = json.loads(json.dumps(ANCHORS))
            swapped["characters"]["hero"]["appearance"] = "40-year-old man, grey hair, no scars"
            second_dir = tmp / "second"
            second_dir.mkdir()
            result = run_compiler(second_dir, make_plan(), anchors=swapped)
            self.assertEqual(result.returncode, 0)
            second = json.loads((second_dir / "out" / "ep99_s001.spec.json").read_text(encoding="utf-8"))["prompt_sha256"]
            self.assertNotEqual(first, second)

    def test_side_claim_blocks(self):
        plan = make_plan()
        plan["subjects"][0]["features"] = "yellow raincoat, scar on the right side of the image"
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, plan)
            self.assertEqual(result.returncode, 1, result.stdout)
            check = json.loads((tmp / "out" / "ep99_s001.check.json").read_text(encoding="utf-8"))
            failed = {item["id"] for item in check["results"] if item["status"] == "FAIL"}
            self.assertIn("DD-14", failed)

    def test_text_claim_conflict_blocks(self):
        anchors = json.loads(json.dumps(ANCHORS))
        anchors["characters"]["hero"]["appearance"] += ", yellow raincoat #037"
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, make_plan(), anchors=anchors)
            self.assertEqual(result.returncode, 1, result.stdout)
            check = json.loads((tmp / "out" / "ep99_s001.check.json").read_text(encoding="utf-8"))
            failed = {item["id"] for item in check["results"] if item["status"] == "FAIL"}
            self.assertIn("DD-13", failed)

    def test_visible_text_exception_passes(self):
        plan = make_plan()
        plan["subjects"][0]["features"] = "yellow delivery raincoat #037"
        plan["visible_text"] = ["#037"]
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, plan)
            self.assertEqual(result.returncode, 0, result.stdout)
            prompt = (tmp / "out" / "ep99_s001.prompt.txt").read_text(encoding="utf-8")
            self.assertIn("only readable text in the frame is exactly", prompt)
            self.assertNotIn("no readable text anywhere in frame", prompt)

    def test_beat_overrun_blocks(self):
        plan = make_plan()
        plan["shots"][0]["beats"] = [{"end_s": 4.5}]
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, plan)
            self.assertEqual(result.returncode, 1, result.stdout)
            check = json.loads((tmp / "out" / "ep99_s001.check.json").read_text(encoding="utf-8"))
            failed = {item["id"] for item in check["results"] if item["status"] == "FAIL"}
            self.assertIn("DD-15", failed)

    def test_retention_coverage_error(self):
        plan = make_plan()
        plan["retention"] = plan["retention"][:2]
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, plan)
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn("PLAN-ERROR", result.stderr)

    def test_spoken_line_plan_compiles(self):
        plan = make_plan()
        plan["audio"] = [{"n": 1, "is": "the man's speaking voice (S1), low and flat, Mandarin"}]
        plan["retention"].append({"label": "<Audio 1>", "marker": "reference",
                                  "note": "one short line in the same low flat register"})
        plan["shots"][0]["text"] = (
            "He stands just inside the threshold and does not step out. (S1) says, without lifting "
            "his face, \"<d>[zh] 我没点。</d>\" The bag stays on the floor the whole shot."
        )
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, plan)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            check = json.loads((tmp / "out" / "ep99_s001.check.json").read_text(encoding="utf-8"))
            self.assertEqual(check["block"], 0, [item for item in check["results"] if item["status"] == "FAIL"])
            prompt = (tmp / "out" / "ep99_s001.prompt.txt").read_text(encoding="utf-8")
            self.assertIn("<d>[zh] 我没点。</d>", prompt)

    def test_cjk_line_ending_counts_as_terminated(self):
        plan = make_plan()
        plan["audio"] = [{"n": 1, "is": "the man's speaking voice (S1), low and flat, Mandarin"}]
        plan["retention"].append({"label": "<Audio 1>", "marker": "reference",
                                  "note": "one short line in the same low flat register"})
        plan["shots"][0]["text"] = (
            "He stands just inside the threshold. (S1) says \"<d>[zh] 我没点。</d>\" "
            "The bag stays on the floor the whole shot."
        )
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, plan)
            check = json.loads((tmp / "out" / "ep99_s001.check.json").read_text(encoding="utf-8"))
            warned = {item["id"] for item in check["results"] if item["status"] == "FAIL"}
            self.assertNotIn("DD-18", warned, check["results"])


class ShotSizeRecordTests(unittest.TestCase):
    """DD-19 (F56): ep05 s007 的 plan 三处写 medium，G3 已签关键帧实为双人全身 wide。H3 只能靠运镜兑现
    措辞：take1 全程 1.696x 重新取景，take2 从 1.042 递增到 1.656 推镜，两代都破 locked-off。景别词与
    关键帧实测对不上时，代价是一次 15 分钟的渲染，所以记录过就必须对上。"""

    def test_size_word_conflicting_with_the_recorded_keyframe_size_blocks(self):
        plan = make_plan(keyframe_shot_size="WS")
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, plan)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            check = json.loads((tmp / "out" / "ep99_s001.check.json").read_text(encoding="utf-8"))
            failed = {item["id"] for item in check["results"] if item["status"] == "FAIL"}
            self.assertIn("DD-19", failed)

    def test_size_word_agreeing_with_the_recorded_keyframe_size_passes(self):
        plan = make_plan(keyframe_shot_size="MS")
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, plan)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            check = json.loads((tmp / "out" / "ep99_s001.check.json").read_text(encoding="utf-8"))
            failed = {item["id"] for item in check["results"] if item["status"] == "FAIL"}
            self.assertNotIn("DD-19", failed)

    def test_a_record_without_any_size_word_is_not_a_conflict(self):
        plan = make_plan(keyframe_shot_size="CU")
        plan["pictures"][0]["description"] = "the man at the doorway, bag on the floor"
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, plan)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_two_size_words_in_one_plan_block_a_single_record(self):
        plan = make_plan(keyframe_shot_size="MS")
        plan["style"] = "Cold teal night light, the shot opens wide and settles."
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, plan)
            check = json.loads((tmp / "out" / "ep99_s001.check.json").read_text(encoding="utf-8"))
            failed = {item["id"] for item in check["results"] if item["status"] == "FAIL"}
            self.assertIn("DD-19", failed)

    def test_missing_record_leaves_the_gate_reviewed_not_failed(self):
        """现有 8 集 plan 都没有这个字段；缺记录只能是提醒，不能把全部历史镜头挡在 G4 外。"""
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, make_plan())
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            check = json.loads((tmp / "out" / "ep99_s001.check.json").read_text(encoding="utf-8"))
            rows = {item["id"]: item["status"] for item in check["results"]}
            self.assertEqual(rows.get("DD-19"), "REVIEW")


class NegatedFeatureTests(unittest.TestCase):
    """DD-20 (F57): ep05 take 2 里三条把颊侧伤疤写进否定句的镜头（s016/s018/s020，scarNeg 2–3）全部因疤失
    败，同批把 print/helmet/hand 否到 4 次的 11 条全部通过。文本编码器不解析否定，每多一次否定就多注入一次
    该特征。皮肤级特征被否定两次即封禁；粗道具的否定是安全措辞，不能一起拦。"""

    def rows(self, plan):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            result = run_compiler(tmp, plan)
            check = json.loads((tmp / "out" / "ep99_s001.check.json").read_text(encoding="utf-8"))
            return {item["id"]: item for item in check["results"]}, result

    def test_two_negations_of_a_skin_feature_block(self):
        plan = make_plan()
        plan["shots"][0]["text"] += (" His right cheek shows no scar, and no scar line runs toward the jaw"
                                     " for the whole shot.")
        rows, result = self.rows(plan)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(rows["DD-20"]["status"], "FAIL", rows["DD-20"])

    def test_one_negation_is_reviewed_not_blocked(self):
        plan = make_plan()
        plan["shots"][0]["text"] += " His right cheek shows no scar."
        rows, result = self.rows(plan)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(rows["DD-20"]["status"], "REVIEW", rows["DD-20"])

    def test_affirmative_mention_without_negation_passes(self):
        """锚点本身写着 one old pale healed scar——陈述特征存在是正常措辞，不是注入。"""
        rows, result = self.rows(make_plan())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(rows["DD-20"]["status"], "PASS", rows["DD-20"])

    def test_negations_of_coarse_props_do_not_fire(self):
        """s007/s009 各把 print 否定 4 次仍通过，s008 否定 helmet 3 次也通过：控件词不在封禁类里。"""
        plan = make_plan()
        plan["shots"][0]["text"] += (" The bag shows no print, and no logo appears on it. The fabric is not"
                                     " printed, and the panel carries no print of its own.")
        rows, result = self.rows(plan)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(rows["DD-20"]["status"], "PASS", rows["DD-20"])

    def test_locked_off_camera_language_never_counts(self):
        """DD-06 强制写 no pan/no zoom/no tilt/no cut——若把 cut 当伤疤类词，每条合格 plan 都会自己封死。"""
        plan = make_plan()
        plan["shots"][0]["camera"] = ("The camera stays locked off on a tripod, no pan, no zoom, no tilt,"
                                      " no cut, and no cropped frame edge.")
        rows, result = self.rows(plan)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(rows["DD-20"]["status"], "PASS", rows["DD-20"])


    def test_the_house_fresh_wound_clause_never_blocks(self):
        """ep05 s009 通过，却把「never a second mark and never a fresh wound」在两处各写一遍——这是本管线
        的标准防新伤条款（s004/s005/s007/s008/s009 都有）。封禁 wound 等于封禁自家模板措辞，所以 wound 类
        粗标记不进词表，F57 只对细白疤痕有实测支撑。"""
        plan = make_plan()
        clause = (" exactly one old pale healed mark stays on his face, never a second mark and never a"
                  " fresh wound.")
        plan["subjects"][0]["features"] += clause
        plan["shots"][0]["text"] += clause
        rows, result = self.rows(plan)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(rows["DD-20"]["status"], "PASS", rows["DD-20"])


if __name__ == "__main__":
    unittest.main()