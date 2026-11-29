import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "delivery_master.py"
sys.path.insert(0, str(SCRIPT.parent))

import delivery_qc  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not on PATH")
class DeliveryMasterTests(unittest.TestCase):
    def test_quiet_untagged_clip_becomes_platform_ready_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "quiet.mp4"
            subprocess.run([
                FFMPEG, "-y", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=768x1344:rate=24:duration=2",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                "-filter:a", "volume=0.05",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(source),
            ], check=True, capture_output=True)
            output = Path(tmp) / "platform.mp4"
            report_path = Path(tmp) / "qc.json"
            proc = subprocess.run([sys.executable, str(SCRIPT), "--input", str(source), "--output", str(output),
                                   "--json", str(report_path)], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace")
            self.assertIn(proc.returncode, (0, 10), proc.stderr)
            self.assertTrue(output.is_file())

            report = json.loads(report_path.read_text(encoding="utf-8"))
            checks = {item["id"]: item for item in report["checks"]}
            self.assertEqual(checks["color_tags"]["status"], "PASS")
            self.assertEqual(checks["loudness"]["status"], "PASS")
            before = float(checks["loudness"]["measured"].split()[0])
            self.assertAlmostEqual(before, -14.0, delta=2.0)

            probe = delivery_qc.probe(FFPROBE, output)
            video = delivery_qc.pick_stream(probe, "video")
            self.assertEqual((video["width"], video["height"]), (768, 1344))
            self.assertEqual(video["codec_name"], "h264")


if __name__ == "__main__":
    unittest.main()