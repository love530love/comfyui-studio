import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "consistency_ledger.py"
FFMPEG = shutil.which("ffmpeg")

try:
    from PIL import Image
except ImportError:
    Image = None


CONTRACTS = {
    "characters": {
        "hero": {
            "anchor": "hero anchor",
            "forbidden_positive": [],
            "states": {"held_right": ["none", "bag"]},
        }
    },
    "props": {},
}


def write_keyframe(path: Path, size=(384, 672)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (40, 40, 40)).save(path)


def shot(shot_id, duration, keyframe, video=False, strict=False):
    data = {
        "id": shot_id,
        "duration": duration,
        "shot_type": "CU",
        "camera": "fixed",
        "beat": "beat",
        "characters": ["hero"],
        "prompt": "hero anchor, held still",
        "negative": "low quality",
        "seed": 1,
        "keyframe": keyframe,
        "video": video,
        "status": "keyframe_ok",
        "state": {"hero": {"held_right": "none"}},
    }
    if strict:
        data["transition"] = {"type": "open"}
        data["acceptance"] = ["目检"]
    return data


def write_episode(project: Path, episode: int, shots, target=None):
    shotlist = {
        "episode": episode,
        "duration_target": target if target is not None else sum(s["duration"] for s in shots),
        "scenes": [{"scene": 1, "axis": "fixed axis", "shots": shots}],
    }
    path = project / "shotlist" / f"ep{episode:02d}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(shotlist, allow_unicode=True), encoding="utf-8")


def make_video(path: Path, seconds: float):
    path.parent.mkdir(parents=True, exist_ok=True)
    command = ["ffmpeg", "-y", "-loglevel", "error",
               "-f", "lavfi", "-i", f"color=c=black:s=384x672:r=24",
               "-t", str(seconds), "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(command, check=True, timeout=120)


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ledger_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        contracts = self.tmp / "01_series" / "continuity" / "contracts.yaml"
        contracts.parent.mkdir(parents=True)
        contracts.write_text(yaml.safe_dump(CONTRACTS, allow_unicode=True), encoding="utf-8")

    def run_ledger(self, *extra):
        command = [sys.executable, str(SCRIPT), "--project", str(self.tmp),
                   "--episodes", "1,2", "--json", str(self.tmp / "out" / "ledger.json"), *extra]
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=300)

    @unittest.skipUnless(Image, "需要 Pillow")
    def test_two_episodes_keyframe_ledger(self):
        write_keyframe(self.tmp / "kf" / "s1.png")
        write_keyframe(self.tmp / "kf" / "s2.png")
        write_episode(self.tmp, 1, [shot("e1_s1", 3.0, "kf/s1.png")])
        write_episode(self.tmp, 2, [shot("e2_s1", 4.0, "kf/s2.png", strict=True)])
        result = self.run_ledger()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        ledger = json.loads((self.tmp / "out" / "ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(len(ledger["episodes"]), 2)
        facts = ledger["episodes"][1]["shots"][0]["keyframe"]
        self.assertEqual((facts["width"], facts["height"]), (384, 672))
        self.assertEqual(len(facts["sha256"]), 64)
        md = (self.tmp / "out" / "ledger.md").read_text(encoding="utf-8")
        self.assertIn("跨集一致性台账", md)
        self.assertEqual(ledger["errors"], [])

    @unittest.skipUnless(Image, "需要 Pillow")
    def test_ledger_states_the_basis_of_every_number(self):
        write_keyframe(self.tmp / "kf" / "s1.png")
        write_keyframe(self.tmp / "kf" / "s2.png")
        write_episode(self.tmp, 1, [shot("e1_s1", 3.0, "kf/s1.png")])
        write_episode(self.tmp, 2, [shot("e2_s1", 4.0, "kf/s2.png", strict=True)])
        self.run_ledger()
        md = (self.tmp / "out" / "ledger.md").read_text(encoding="utf-8")
        basis = md.split("## 口径", 1)
        self.assertEqual(len(basis), 2, md)
        block = basis[1]
        self.assertIn("声明值", block, "分镜合计 comes from the shotlist, not from a probe")
        self.assertIn("ffprobe", block, "fps/frames/duration are stream facts")
        self.assertIn("SHA256", block)
        self.assertIn("原图", block, "keyframe size means the canonical file, not a contact-sheet tile")
        self.assertIn("换算", block, "frames falls back to duration*fps when nb_frames is absent")
        self.assertIn("分母", block, "the export deviation is relative to the declared sum")
        self.assertLess(md.index("| 集 | 镜头数"), md.index("## 口径"),
                        "the basis comes after the numbers it explains and before the findings")

    @unittest.skipUnless(Image and FFMPEG, "需要 Pillow 与 ffmpeg")
    def test_short_video_blocks(self):
        write_keyframe(self.tmp / "kf" / "s1.png")
        write_keyframe(self.tmp / "kf" / "s2.png")
        write_episode(self.tmp, 1, [shot("e1_s1", 3.0, "kf/s1.png")])
        write_episode(self.tmp, 2, [shot("e2_s1", 3.0, "kf/s2.png", video=True, strict=True)])
        make_video(self.tmp / "04_video" / "ep02" / "e2_s1.mp4", 1.0)
        result = self.run_ledger()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        ledger = json.loads((self.tmp / "out" / "ledger.json").read_text(encoding="utf-8"))
        checks = ledger["episodes"][1]["shots"][0]["checks"]
        levels = {c["metric"]: c["level"] for c in checks}
        self.assertEqual(levels["video.coverage"], "BLOCK")

    @unittest.skipUnless(Image and FFMPEG, "需要 Pillow 与 ffmpeg")
    def test_export_duration_block(self):
        write_keyframe(self.tmp / "kf" / "s1.png")
        write_keyframe(self.tmp / "kf" / "s2.png")
        write_episode(self.tmp, 1, [shot("e1_s1", 3.0, "kf/s1.png")])
        write_episode(self.tmp, 2, [shot("e2_s1", 3.0, "kf/s2.png", strict=True)])
        make_video(self.tmp / "07_exports" / "ep02.mp4", 5.0)
        result = self.run_ledger("--export", "ep02=07_exports/ep02.mp4")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        ledger = json.loads((self.tmp / "out" / "ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(ledger["exports"][0]["level"], "BLOCK")


if __name__ == "__main__":
    unittest.main()