import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "delivery_qc.py"
sys.path.insert(0, str(SCRIPT.parent))

import delivery_qc  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")

LOUDNORM_STDERR = """
[Parsed_loudnorm_0 @ 000001] 
{
	"input_i" : "-21.09",
	"input_tp" : "-4.39",
	"input_lra" : "1.20",
	"input_thresh" : "-31.15",
	"output_i" : "-16.00",
	"output_tp" : "-2.00",
	"output_lra" : "1.20",
	"output_thresh" : "-26.15",
	"normalization_type" : "dynamic",
	"target_offset" : "0.09"
}
"""


class ParsingTests(unittest.TestCase):
    def test_loudnorm_takes_last_block(self):
        stderr = 'junk {"input_i" : "-99.00"} more\n' + LOUDNORM_STDERR
        values = delivery_qc.parse_loudnorm(stderr)
        self.assertAlmostEqual(values["input_i"], -21.09)
        self.assertAlmostEqual(values["input_tp"], -4.39)
        self.assertAlmostEqual(values["input_lra"], 1.20)

    def test_loudnorm_garbage(self):
        self.assertEqual(delivery_qc.parse_loudnorm("no json here"), {})

    def test_blackdetect(self):
        stderr = (
            "[blackdetect @ 000001] black_start:0 black_end:0.5 black_duration:0.5\n"
            "[blackdetect @ 000001] black_start:10.2 black_end:12.4 black_duration:2.2\n"
        )
        segments = delivery_qc.parse_blackdetect(stderr)
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[1], {"start": 10.2, "end": 12.4, "duration": 2.2})

    def test_freezedetect(self):
        stderr = (
            "[freezedetect @ 000001] lavfi.freezedetect.freeze_start: 4.5\n"
            "[freezedetect @ 000001] lavfi.freezedetect.freeze_end: 6.0 | freeze_duration: 1.5\n"
        )
        segments = delivery_qc.parse_freezedetect(stderr)
        self.assertEqual(segments, [{"start": 4.5, "end": 6.0, "duration": 1.5}])

    def test_freezedetect_closes_the_format_ffmpeg_actually_prints(self):
        # Captured 2026-12-15 from `ffmpeg -vf freezedetect=n=0.002:d=0.5` on order37 ep03_v4.mp4:
        # one key per line, duration printed before end. The combined form above never appears in
        # this output, and against it every segment stayed open, so longest_s was always 0.0 and
        # freeze_frames could not fail - 13 measured freezes of 2.08-3.08 s passed the 0.5 s limit.
        stderr = (
            "[Parsed_freezedetect_0 @ 000001] lavfi.freezedetect.freeze_start: 0.541667\n"
            "[Parsed_freezedetect_0 @ 000001] lavfi.freezedetect.freeze_duration: 3.083333\n"
            "[Parsed_freezedetect_0 @ 000001] lavfi.freezedetect.freeze_end: 3.625\n"
            "[Parsed_freezedetect_0 @ 000001] lavfi.freezedetect.freeze_start: 4\n"
            "[Parsed_freezedetect_0 @ 000001] lavfi.freezedetect.freeze_duration: 3\n"
            "[Parsed_freezedetect_0 @ 000001] lavfi.freezedetect.freeze_end: 7\n"
        )
        segments = delivery_qc.parse_freezedetect(stderr)
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[0], {"start": 0.541667, "end": 3.625, "duration": 3.083333})
        self.assertEqual(segments[1], {"start": 4.0, "end": 7.0, "duration": 3.0})

    def test_silencedetect(self):
        stderr = (
            "[silencedetect @ 000001] silence_start: 0\n"
            "[silencedetect @ 000001] silence_end: 1.8 | silence_duration: 1.8\n"
        )
        segments = delivery_qc.parse_silencedetect(stderr)
        self.assertEqual(segments, [{"start": 0.0, "end": 1.8, "duration": 1.8}])

    def test_fraction(self):
        self.assertAlmostEqual(delivery_qc.fraction("24000/1001"), 23.976, places=3)
        self.assertEqual(delivery_qc.fraction("0/0"), None)
        self.assertEqual(delivery_qc.fraction(None), None)


    def test_freeze_check_flags_unparsed_segments_instead_of_passing(self):
        # F143: max(..., default=0.0) folded "the parser saw a freeze_start it could not finish"
        # into "the longest freeze is 0.0 s", so a truncated or unexpected log reads as PASS.
        unfinalized = [{"start": 5.0, "end": None, "duration": None}]
        status, longest, detail = delivery_qc.freeze_check(unfinalized, 0.5)
        self.assertEqual(status, "WARN")
        self.assertEqual(longest, 0.0)
        self.assertEqual(detail, "1 freeze_start line(s) without a parsed duration")
        self.assertEqual(delivery_qc.freeze_check([], 0.5), ("PASS", 0.0, ""))
        self.assertEqual(delivery_qc.freeze_check([{"start": 1.0, "end": 4.5, "duration": 3.5}], 0.5),
                         ("WARN", 3.5, ""))


class SpecCheckTests(unittest.TestCase):
    def video(self, **overrides):
        base = {
            "codec_name": "h264", "pix_fmt": "yuv420p", "width": 768, "height": 1344,
            "avg_frame_rate": "24/1", "color_primaries": "bt709", "color_transfer": "bt709", "color_space": "bt709",
        }
        base.update(overrides)
        return base

    def audio(self, **overrides):
        base = {"codec_name": "aac", "sample_rate": "48000", "channels": 2}
        base.update(overrides)
        return base

    def statuses(self, checks):
        return {item["id"]: item["status"] for item in checks}

    def test_house_master_all_pass(self):
        checks = delivery_qc.spec_checks(self.video(), self.audio(), delivery_qc.PROFILES["house_vertical"], 80.0)
        statuses = self.statuses(checks)
        self.assertEqual(statuses["aspect_ratio"], "PASS")
        self.assertEqual(statuses["color_tags"], "PASS")
        self.assertEqual(statuses["fps"], "PASS")
        self.assertEqual(statuses["audio_codec"], "PASS")

    def test_square_kf_fails_house_aspect(self):
        checks = delivery_qc.spec_checks(self.video(width=1024, height=1024), self.audio(),
                                         delivery_qc.PROFILES["house_vertical"], 80.0)
        self.assertEqual(self.statuses(checks)["aspect_ratio"], "FAIL")

    def test_1080x1920_is_platform_pass_house_fail(self):
        checks = delivery_qc.spec_checks(self.video(width=1080, height=1920), self.audio(),
                                         delivery_qc.PROFILES["platform_9x16"], 80.0)
        self.assertEqual(self.statuses(checks)["aspect_ratio"], "PASS")
        checks = delivery_qc.spec_checks(self.video(width=1080, height=1920), self.audio(),
                                         delivery_qc.PROFILES["house_vertical"], 80.0)
        self.assertEqual(self.statuses(checks)["aspect_ratio"], "FAIL")

    def test_missing_color_tags_warn(self):
        checks = delivery_qc.spec_checks(self.video(color_primaries=None, color_transfer=None, color_space=None),
                                         self.audio(), delivery_qc.PROFILES["house_vertical"], 80.0)
        self.assertEqual(self.statuses(checks)["color_tags"], "WARN")

    def test_missing_audio_fails(self):
        checks = delivery_qc.spec_checks(self.video(), None, delivery_qc.PROFILES["house_vertical"], 80.0)
        self.assertEqual(self.statuses(checks)["audio_stream"], "FAIL")


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not on PATH")
class IntegrationTests(unittest.TestCase):
    def test_synthetic_clip_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "clip.mp4"
            subprocess.run([
                FFMPEG, "-y", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=768x1344:rate=24:duration=2",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-profile:v", "high",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-c:a", "aac", "-b:a", "128k", "-shortest", str(media),
            ], check=True, capture_output=True)
            report_json = Path(tmp) / "report.json"
            report_md = Path(tmp) / "report.md"
            proc = subprocess.run([sys.executable, str(SCRIPT), "--input", str(media),
                                   "--json", str(report_json), "--md", str(report_md)],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertIn(proc.returncode, (0, 10), proc.stderr)
            report = json.loads(report_json.read_text(encoding="utf-8"))
            ids = {item["id"] for item in report["checks"]}
            self.assertTrue({"aspect_ratio", "loudness", "black_frames", "freeze_frames"} <= ids)
            self.assertEqual(report["result"], "WARN" if proc.returncode == 10 else "PASS")
            self.assertTrue(report_md.read_text(encoding="utf-8").startswith("# Delivery QC"))


if __name__ == "__main__":
    unittest.main()