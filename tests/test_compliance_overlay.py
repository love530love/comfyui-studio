import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "compliance_overlay.py"
sys.path.insert(0, str(SCRIPT.parent))

import compliance_overlay as co  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
FONT = co.default_font()


class EscapeTests(unittest.TestCase):
    def test_font_path_windows_escape(self):
        self.assertEqual(co.escape_font_path("C:/Windows/Fonts/msyh.ttc"), r"C\\:/Windows/Fonts/msyh.ttc")

    def test_font_path_posix(self):
        self.assertEqual(co.escape_font_path("/usr/share/fonts/x.ttc"), "/usr/share/fonts/x.ttc")

    def test_text_escape(self):
        self.assertEqual(co.escape_text("a:b,c"), r"a\:b\,c")
        self.assertEqual(co.escape_text("〔编号：待下发〕"), "〔编号：待下发〕")


class PlaceholderTests(unittest.TestCase):
    def test_placeholders_detected(self):
        # four placeholder *strings*; the empty-value branch is the two test_missing_* cases below
        problems = co.placeholder_problems("〔节目编号：待平台下发〕", "编剧：〔待填〕",
                                           "PLACEHOLDER-provider-code", "PLACEHOLDER-content-id")
        self.assertEqual(len(problems), 4, problems)

    def test_real_values_pass(self):
        problems = co.placeholder_problems("GZ-2026-0037-01", "编剧：某某",
                                           "abc123", "cid-0001")
        self.assertEqual(problems, [])

    def test_missing_code_fails(self):
        problems = co.placeholder_problems("", "编剧：某某", "abc123", "cid-0001")
        self.assertEqual(len(problems), 1)
        self.assertIn("code missing", problems[0])

    def test_missing_credit_fails(self):
        problems = co.placeholder_problems("GZ-2026-0037-01", "", "abc123", "cid-0001")
        self.assertEqual(len(problems), 1)
        self.assertIn("credit missing", problems[0])


class FilterTests(unittest.TestCase):
    def test_info_line_order(self):
        lines = co.info_lines("《测试》", "EP01", "占位编号", "编剧：某")
        self.assertEqual([slot for slot, _ in lines], [0, 1, 2])
        self.assertEqual(lines[0][1], "《测试》 EP01")

    def test_info_line_without_credit(self):
        lines = co.info_lines("《测试》", "EP02", "占位编号", None)
        self.assertEqual([slot for slot, _ in lines], [0, 1])

    def test_video_filter_geometry(self):
        vf = co.video_filter(768, 1344, "/f.ttc", 3, "《测试》", "EP01", "占位", "编剧：某")
        self.assertIn("drawbox=x=0:y=ih*0.7800:w=iw:h=ih*0.0800", vf)
        self.assertIn("enable='lt(t,3)'", vf)
        self.assertIn("text=本作品含AI生成内容", vf)
        self.assertIn("fontsize=36:x=(w-tw)/2:y=h*0.8040", vf)
        self.assertIn("fontsize=27:x=w-tw-24:y=24:borderw=1", vf)
        self.assertIn("fontsize=30", vf)
        self.assertIn("fontsize=26:", vf)
        self.assertIn("fontsize=24:", vf)

    def test_badge_can_be_disabled(self):
        vf = co.video_filter(768, 1344, "/f.ttc", 3, "《测试》", None, None, None, badge_text="")
        self.assertNotIn("borderw=1", vf)
        self.assertEqual(vf.count("drawtext"), 2)

    def test_cover_filter(self):
        vf = co.cover_filter(768, "/f.ttc", "本作品含AI生成内容")
        self.assertIn("drawbox=x=0:y=ih*0.9286:w=iw:h=ih*0.0595", vf)
        self.assertIn("fontsize=28:x=(w-tw)/2:y=h*0.9464", vf)


@unittest.skipUnless(FFMPEG and FFPROBE and FONT, "ffmpeg/ffprobe or CJK font unavailable")
class BuildTests(unittest.TestCase):
    def make_clip(self, folder: Path) -> Path:
        clip = folder / "in.mp4"
        subprocess.run([
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=192x336:rate=24",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", "1", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(clip),
        ], check=True)
        return clip

    def run_script(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")

    def probe(self, path: Path) -> dict:
        proc = subprocess.run([FFPROBE, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
        return json.loads(proc.stdout)

    def test_video_build_and_metadata_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = self.make_clip(folder)
            out = folder / "out.mp4"
            report = folder / "report.json"
            proc = self.run_script(
                "--input", str(clip), "--output", str(out),
                "--title", "《测试》", "--episode", "EP01",
                "--code", "〔编号：待下发〕", "--credit", "编剧：测试",
                "--intro-seconds", "0.5", "--preset", "ultrafast", "--report", str(report),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            payload = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(payload["checks"]["verdict"], "PASS", payload["checks"])
            before, after = self.probe(clip), self.probe(out)
            self.assertAlmostEqual(float(before["format"]["duration"]),
                                   float(after["format"]["duration"]), delta=0.05)
            tags = after["format"].get("tags", {})
            self.assertEqual(tags.get("AIGC"), "1")
            self.assertEqual(tags.get("AIGC_Provider"), "PLACEHOLDER-provider-code")
            self.assertEqual(tags.get("AIGC_ContentID"), "PLACEHOLDER-content-id")
            self.assertIn("AI生成合成", tags.get("comment", ""))
            audio_before = next(s for s in before["streams"] if s["codec_type"] == "audio")
            audio_after = next(s for s in after["streams"] if s["codec_type"] == "audio")
            for field in ("codec_name", "sample_rate", "channels", "bit_rate"):
                self.assertEqual(audio_before.get(field), audio_after.get(field), field)

            remux = folder / "remux.mp4"
            proc = self.run_script("--input", str(clip), "--output", str(remux), "--metadata-only")
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            self.assertEqual(self.probe(remux)["format"]["tags"].get("AIGC"), "1")

    def test_cover_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            src = folder / "cover.jpg"
            subprocess.run([
                FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=192x336", "-frames:v", "1", str(src),
            ], check=True)
            dst = folder / "cover_ai.jpg"
            proc = self.run_script("--cover", str(src), "--cover-output", str(dst))
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            self.assertTrue(dst.is_file())

    def test_require_real_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = self.make_clip(folder)
            base = ["--input", str(clip), "--output", str(folder / "out.mp4"),
                    "--title", "《测试》", "--episode", "EP01",
                    "--intro-seconds", "0.5", "--preset", "ultrafast", "--require-real-ids"]
            denied = self.run_script(*base)
            self.assertEqual(denied.returncode, 20, denied.stderr[-1000:])
            self.assertIn("placeholder", denied.stdout)
            allowed = self.run_script(
                *base, "--code", "GZ-2026-0037-01", "--credit", "编剧：某某",
                "--provider-code", "abc123", "--content-id", "cid-0001",
            )
            self.assertEqual(allowed.returncode, 0, allowed.stderr[-1000:] + allowed.stdout[-1000:])

    def test_dry_run_still_gates_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = self.make_clip(folder)
            out = folder / "sub" / "out.mp4"
            base = ["--input", str(clip), "--output", str(out),
                    "--title", "《测试》", "--episode", "EP01", "--dry-run", "--require-real-ids"]
            denied = self.run_script(*base)
            self.assertEqual(denied.returncode, 20, denied.stdout[-1000:] + denied.stderr[-1000:])
            payload = json.loads(denied.stdout[denied.stdout.index("{"):])
            self.assertEqual(payload["checks"]["verdict"], "FAIL")
            self.assertTrue(any("code" in p for p in payload["checks"]["problems"]))
            self.assertTrue(any("credit" in p for p in payload["checks"]["problems"]))
            self.assertFalse(out.parent.exists(), "dry-run must not create the output directory")
            allowed = self.run_script(*base, "--code", "GZ-2026-0037-01", "--credit", "编剧：某某",
                                      "--provider-code", "abc123", "--content-id", "cid-0001")
            self.assertEqual(allowed.returncode, 0, allowed.stdout[-1000:] + allowed.stderr[-1000:])
            self.assertEqual(json.loads(allowed.stdout[allowed.stdout.index("{"):])["checks"]["verdict"], "PASS")

    def test_video_and_cover_in_one_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = self.make_clip(folder)
            cover_src = folder / "cover.jpg"
            subprocess.run([
                FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=192x336", "-frames:v", "1", str(cover_src),
            ], check=True)
            out = folder / "out.mp4"
            cover_out = folder / "cover_ai.jpg"
            proc = self.run_script(
                "--input", str(clip), "--output", str(out),
                "--cover", str(cover_src), "--cover-output", str(cover_out),
                "--title", "《测试》", "--episode", "EP01", "--intro-seconds", "0.5",
                "--preset", "ultrafast",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            self.assertEqual(json.loads(proc.stdout)["verdict"], "PASS", proc.stdout[-500:])
            self.assertTrue(out.is_file())
            self.assertTrue(cover_out.is_file())


if __name__ == "__main__":
    unittest.main()