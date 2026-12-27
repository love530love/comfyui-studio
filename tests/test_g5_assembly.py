"""G5 assembly tools promoted out of the episode folder (retro R00 §4-17).

The originals (`order37/09_logs/build_cut.py`, `mix_v2.py`) load a timeline at import time and
hard-code one episode's paths, so they cannot be imported or unit-tested anywhere else. The
promoted copies keep the measured constants but expose pure graph builders, take every path as an
argument, and refuse to overwrite a master unless told to. These tests are the contract for that.
"""

import contextlib
import io
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "short-drama-pipeline" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import g5_build_cut  # noqa: E402
import g5_mix  # noqa: E402

TIMELINE = {
    "width": 720,
    "height": 1280,
    "fps": 24,
    "total": 40.0,
    "shots": [
        {"id": "s001", "start": 0.0, "duration": 4.0, "camera": "缓慢推近", "video": True},
        {"id": "s002", "start": 4.0, "duration": 6.0, "camera": "locked-off", "video": True},
        {"id": "s003", "start": 10.0, "duration": 5.0, "camera": "缓慢横移", "video": False},
    ],
    "subtitles": [
        # ep03 splits a shot into line ids (s009a/s009b); ep01/02/04 key the line by shot only.
        {"id": "s001a", "shot": "s001", "start": 4.2, "end": 6.5},
        {"shot": "s003", "start": 11.0, "end": 13.0},
    ],    "overlays": [
        {"shot": "s001", "start": 0.5, "end": 3.0},
        {"shot": "s002", "start": 2.0, "end": 20.0},
        {"shot": "s003", "start": 20.0, "end": 21.0},
    ],
}


class MotionTests(unittest.TestCase):
    def test_named_table_wins_over_fuzzy_match(self):
        self.assertEqual(g5_build_cut.motion_for("固定"), ("in", 0.03))
        self.assertEqual(g5_build_cut.motion_for("缓慢推近"), ("in", 0.07))

    def test_english_fallbacks(self):
        self.assertEqual(g5_build_cut.motion_for("slow push-in, 24mm"), ("in", 0.07))
        self.assertEqual(g5_build_cut.motion_for("left Pan"), ("pan", 0.03))
        self.assertEqual(g5_build_cut.motion_for("Over-the-shoulder"), ("in", 0.0))

    def test_unknown_move_fails_loudly(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(buf):
            g5_build_cut.motion_for("crane jib lift")
        self.assertIn("crane jib lift", buf.getvalue())


class ClipFilterTests(unittest.TestCase):
    def test_overlay_windows_convert_absolute_to_clip_local(self):
        win = g5_build_cut.overlay_windows(TIMELINE)
        self.assertEqual(win["s001"], (0.5, 3.0))

    def test_overlay_window_is_clamped_to_the_shot(self):
        win = g5_build_cut.overlay_windows(TIMELINE)
        self.assertEqual(win["s002"], (0.0, 5.96))

    def test_overlay_fully_outside_a_shot_is_dropped(self):
        win = g5_build_cut.overlay_windows(TIMELINE)
        self.assertNotIn("s003", win)

    def test_still_zoompan_keeps_the_2x_headroom_and_frame_count(self):
        shot = TIMELINE["shots"][0]
        vf = g5_build_cut.still_vf(shot, 720, 1280, 24)
        self.assertIn("scale=1440:2560", vf)
        self.assertIn("d=1:s=720x1280:fps=24", vf)
        self.assertIn("min(1+0.07*on/96,1+0.07)", vf)

    def test_pan_uses_constant_zoom_and_linear_x(self):
        shot = TIMELINE["shots"][2]
        vf = g5_build_cut.still_vf(shot, 720, 1280, 24)
        self.assertIn("zoompan=z='1.06'", vf)
        self.assertIn("x='(iw-iw/zoom)*on/120'", vf)

    def test_locked_shot_and_declared_static_shot_get_a_plain_scale(self):
        locked = g5_build_cut.still_vf(TIMELINE["shots"][1], 720, 1280, 24)
        self.assertEqual(locked, "scale=720:1280:flags=lanczos,format=yuv420p")
        forced = g5_build_cut.still_vf(TIMELINE["shots"][0], 720, 1280, 24, static_ids={"s001"})
        self.assertEqual(forced, "scale=720:1280:flags=lanczos,format=yuv420p")

    def test_bt709_is_written_via_x264_params_only(self):
        # Emitting -colorspace/-color_primaries/-color_trc on the output makes swscale silently
        # convert bt601->bt709 (measured on ep03 v5/v6: 167 frames, 99.4% of pixels changed).
        cmd = g5_build_cut.final_command("c.mp4", "out.mp4", total=40.0, fps=24, ass="ep.x.ass")
        joined = " ".join(cmd)
        self.assertIn("colorprim=bt709:transfer=bt709:colormatrix=bt709", joined)
        self.assertNotIn("-colorspace", joined)
        self.assertIn("-x264-params", cmd)
        self.assertIn("-an", cmd)


class MixGraphTests(unittest.TestCase):
    def test_native_gain_is_clamped_both_ways(self):
        self.assertEqual(g5_mix.native_gain(-8.0, -30.0), 15.0)
        self.assertEqual(g5_mix.native_gain(-8.0, 2.0), -6.0)
        self.assertEqual(g5_mix.native_gain(-8.0, -10.0), 2.0)

    def test_native_duck_is_added_on_top_of_normalisation(self):
        self.assertAlmostEqual(g5_mix.native_gain(-8.0, -10.0, -4.0), -2.0)

    def test_voice_gain_is_clamped(self):
        self.assertEqual(g5_mix.voice_gain(-5.0, -40.0), 12.0)
        self.assertEqual(g5_mix.voice_gain(-5.0, 6.0), -9.0)
        self.assertEqual(g5_mix.voice_gain(-5.0, 1.0), -6.0)

    def test_parse_duck_accepts_shot_colon_db(self):
        self.assertEqual(g5_mix.parse_duck(" s005:-3.5 ,s011: 2 "), {"s005": -3.5, "s011": 2.0})
        self.assertEqual(g5_mix.parse_duck(""), {})

    def test_line_windows_prefer_the_line_id_then_the_shot(self):
        starts, ends = g5_mix.line_windows(TIMELINE)
        self.assertEqual((starts["s001a"], ends["s001a"]), (4.2, 6.5))
        self.assertNotIn("s001", starts)
        self.assertEqual(ends["s003"], 13.0)

    def test_malformed_duck_entry_names_the_entry_instead_of_tracebacking(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(buf):
            g5_mix.parse_duck("s005 -3.5")
        self.assertIn("s005 -3.5", buf.getvalue())

    def test_voice_fx_splits_on_semicolons_so_filters_keep_their_commas(self):
        # An ffmpeg filter chain is comma-separated, so pairs cannot be too, or
        # "s009:highpass=f=300,lowpass=f=3400" loses its second stage.
        fx = g5_mix.parse_fx("s009:highpass=f=300,lowpass=f=3400; s011:treble=g=5 ")
        self.assertEqual(fx["s009"], "highpass=f=300,lowpass=f=3400")
        self.assertEqual(fx["s011"], "treble=g=5")
        self.assertEqual(g5_mix.parse_fx(""), {})

    def test_fit_caps_tempo_at_130_percent(self):
        self.assertIsNone(g5_mix.fit_plan(1.0, 2.0))
        self.assertEqual(g5_mix.fit_plan(3.0, 2.0), 1.3)

    def test_native_clip_chain_delays_fades_and_resamples(self):
        chain = g5_mix.native_chain(index=3, duration=4.0, start=10.0, gain=2.0, hp_hz=0.0)
        self.assertTrue(chain.startswith("[3:a]atrim=0:4.000"))
        self.assertIn("aresample=48000", chain)
        self.assertIn("volume=2.0dB", chain)
        self.assertIn("adelay=10000|10000", chain)
        self.assertIn("afade=t=out:st=3.94:d=0.06", chain)
        self.assertNotIn("highpass", chain)
        self.assertTrue(chain.endswith("[n3]"))

    def test_native_high_pass_only_appears_when_asked(self):
        chain = g5_mix.native_chain(index=0, duration=4.0, start=0.0, gain=0.0, hp_hz=120.0)
        self.assertIn("highpass=f=120", chain)

    def test_master_graph_ducks_ambience_from_the_voice_bus(self):
        fc = g5_mix.master_graph(amb_gain=0.55, master_gain=0.0, threshold=0.03, ratio=5.0,
                                 release=300.0, limit=0.89)
        self.assertIn("[3:a]asplit=2[vo][sc]", fc)
        self.assertIn("[amb][sc]sidechaincompress=threshold=0.03:ratio=5.0:attack=20:release=300[ad]", fc)
        self.assertIn("[ad][2:a][vo]amix=inputs=3:normalize=0", fc)
        self.assertIn("alimiter=limit=0.89:level=disabled", fc)

    def test_reusing_an_existing_master_needs_an_explicit_flag(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(buf):
            g5_mix.guard_output(Path(__file__), force=False)
        self.assertIn("--force", buf.getvalue())
        g5_mix.guard_output(Path("does/not/exist.mp4"), force=True)


class DryRunTests(unittest.TestCase):
    def test_dry_run_touches_nothing(self):
        out = subprocess.run(
            [sys.executable, str(SCRIPTS / "g5_build_cut.py"), "--timeline", "/nonexistent/x.json",
             "--video-dir", "/nonexistent", "--keyframe-dir", "/nonexistent", "--ui-dir", "/nonexistent",
             "--work", "/nonexistent/work", "--project", "/nonexistent", "--output", "ep99_video_v9.mp4",
             "--dry-run"],
            capture_output=True, text=True,
        )
        self.assertEqual(out.returncode, 2, out.stderr[-400:])
        self.assertIn("no such", out.stderr.lower())
        self.assertFalse(Path("/nonexistent/work").exists())

    def test_mix_dry_run_runs_end_to_end_and_writes_nothing(self):
        # The mix tool takes four inputs and builds three ffmpeg graphs; a dry run must reach the
        # end without executing anything. Import-level bugs (a clobbered argparse value, a missing
        # helper) only show up here, not in the pure-builder tests.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tl.json").write_text(json.dumps(TIMELINE), encoding="utf-8")
            (root / "tts.json").write_text(
                json.dumps({"s001a": {"wav": str(root / "s001.wav"),
                                      "voice_fx": "highpass=f=120,treble=g=4"},
                            "s002": {"wav": str(root / "s002.wav")}}), encoding="utf-8")
            (root / "master.mp4").write_bytes(b"x")
            (root / "amb.wav").write_bytes(b"x")
            (root / "native").mkdir()
            out = subprocess.run(
                [sys.executable, str(SCRIPTS / "g5_mix.py"), "--timeline", str(root / "tl.json"),
                 "--tts-manifest", str(root / "tts.json"), "--video", str(root / "master.mp4"),
                 "--amb", str(root / "amb.wav"), "--native-dir", str(root / "native"),
                 "--native-out", str(root / "native_bed.wav"), "--voice-out", str(root / "voice.wav"),
                 "--out", str(root / "final.mp4"), "--voice-fx", "s002:lowpass=f=3400,highpass=f=200",
                 "--dry-run"],
                capture_output=True, text=True,
            )
            self.assertEqual(out.returncode, 0, out.stderr[-600:])
            self.assertIn("would write", out.stdout)
            self.assertIn("highpass=f=120,treble=g=4", out.stdout)
            self.assertIn("lowpass=f=3400,highpass=f=200", out.stdout)
            self.assertEqual({p.name for p in root.iterdir() if p.is_file()},
                             {"tl.json", "tts.json", "master.mp4", "amb.wav"})
            self.assertFalse(any(p.is_dir() and p.name != "native" for p in root.iterdir()))

    def test_missing_ffmpeg_names_the_tool_instead_of_tracebacking(self):
        empty = {"PATH": str(Path(sys.executable).parent)} if shutil.which("ffmpeg") else {}
        if shutil.which("ffmpeg"):
            found = shutil.which("ffmpeg", path=empty.get("PATH"))
            if found:
                self.skipTest("ffmpeg sits next to the interpreter, PATH cannot be emptied")
        buf = io.StringIO()
        with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(buf):
            g5_mix.require_tools(path=empty.get("PATH", ""))
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("ffmpeg", buf.getvalue())


class VoiceHeadroomTests(unittest.TestCase):
    """ep03 forensics (order37 ledger v2026.12.27-9): the voice bus was lifted ~10 dB ahead of
    `alimiter=limit=0.95`, which pinned all eight delivered dialogue windows at -0.4 dBFS. The mix
    finished green and the loss only showed up twelve days later, so the ceiling has to be reported
    where it is hit."""

    def test_ceiling_is_the_db_equivalent_of_the_bus_limiter(self):
        self.assertAlmostEqual(g5_mix.BUS_CEILING_DBFS, 20 * math.log10(0.95), places=3)
        self.assertIn(f"alimiter=limit={g5_mix.BUS_LIMIT}", g5_mix.bus_graph(["x"], ["[a]"], 40.0))

    def test_windows_pinned_at_the_ceiling_are_all_flagged(self):
        peaks = {f"s{i:03d}": -0.4 for i in range(8)}
        pinned, margin = g5_mix.headroom_census(peaks)
        self.assertEqual(len(pinned), 8)
        self.assertAlmostEqual(margin, 0.0, delta=0.1)

    def test_a_bus_with_headroom_flags_nothing_and_reports_the_smallest_margin(self):
        peaks = {"s001": -11.2, "s002": -6.8, "s003": -5.1}
        pinned, margin = g5_mix.headroom_census(peaks)
        self.assertEqual(pinned, [])
        self.assertAlmostEqual(margin, 4.65, delta=0.05)

    def test_tolerance_catches_a_peak_a_hair_under_the_ceiling(self):
        self.assertEqual(g5_mix.headroom_census({"s001": -0.6})[0], ["s001"])
        self.assertEqual(g5_mix.headroom_census({"s001": -1.5})[0], [])

    def test_no_lines_gives_no_verdict_instead_of_dividing_nothing(self):
        self.assertEqual(g5_mix.headroom_census({}), ([], None))


if __name__ == "__main__":
    unittest.main()
