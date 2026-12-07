"""Keyframe-vs-frame framing check (F47).

The regression this file exists for: ep05 s007 rendered 1.696x tighter than its G3 keyframe while
`h3_cutdiff.py` read ok and `h3_camera_lock.py` read locked, because both only compare delivered frames
with each other. So the tests pin the three ways that gap reopens: a fit that is trusted although it has
too few inliers, a missing keyframe that gets silently skipped, and a probe spread that is printed as if
it were a constant framing.
"""
import contextlib
import importlib.util
import io
import unittest
from pathlib import Path

try:
    import cv2  # noqa: F401
    import numpy as np  # noqa: F401
except ImportError:  # the script needs both at module scope, so without them nothing here can run
    cv2 = np = None

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "h3_frame_match.py"
needs_cv = unittest.skipIf(cv2 is None or np is None, "cv2/numpy not installed")

if cv2 is not None and np is not None:
    spec = importlib.util.spec_from_file_location("h3_frame_match_mod", SCRIPT)
    fm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fm)
else:
    fm = None


@needs_cv
class DecideTests(unittest.TestCase):
    def test_matches_the_keyframe(self):
        """The six kept shots of ep05 measured scale 0.999-1.000 with 396-1941 inliers."""
        self.assertEqual(fm.decide({"scale": 1.0, "rot_deg": 0.02, "inliers": 902}, 0.05, 1.0, 100),
                         {"verdict": "kept", "why": []})

    def test_zoomed_render_is_reframed(self):
        r = fm.decide({"scale": 1.696, "rot_deg": 1.38, "dx": -232.1, "dy": -535.8, "inliers": 200},
                      0.05, 1.0, 100)
        self.assertEqual(r["verdict"], "reframed")
        self.assertIn("scale_dev 0.696", r["why"])
        self.assertIn("rot +1.38deg", r["why"])

    def test_weak_fit_is_unmeasured_not_kept(self):
        """s007 fitted with 58 inliers. A thin fit must not be allowed to claim a lock, and it must not be
        reported as a reframe either - the number itself is not trustworthy."""
        r = fm.decide({"scale": 1.696, "rot_deg": 1.38, "inliers": 58}, 0.05, 1.0, 100)
        self.assertEqual(r["verdict"], "unmeasured")
        self.assertIn("inliers 58", " ".join(r["why"]))

    def test_shift_alone_is_not_a_reframe(self):
        """A render may sit a few pixels off without recomposing; only scale and rotation are framing."""
        self.assertEqual(fm.decide({"scale": 1.001, "rot_deg": 0.1, "dx": -40.0, "dy": -90.0,
                                    "inliers": 500}, 0.05, 1.0, 100)["verdict"], "kept")


@needs_cv
class PathTests(unittest.TestCase):
    def test_derives_the_keyframe_from_the_video_layout(self):
        got = fm.keyframe_for(Path("/drama/04_video/ep05/ep05_s007_h3.mp4"))
        self.assertEqual(got, Path("/drama/03_keyframes/ep05/ep05_s007.png"))

    def test_returns_none_outside_the_layout(self):
        self.assertIsNone(fm.keyframe_for(Path("C:/tmp/whatever.mp4")))


@needs_cv
class ProbeSpreadTests(unittest.TestCase):
    """The regression here is a self-contradiction: ep05 s005 measured n2 1.0001, n30 1.0143, n60 1.0479,
    n84 1.0779, so `decide` returned `reframed` for the last probe while the spread line, judged only by a
    0.10 tolerance, printed 与关键帧同取景，无运镜 on the same output line. The note therefore reads the
    per-probe verdicts rather than re-deriving a claim from the numbers, and it distinguishes where the
    deviation sits: a reframe is present in the first probe, a move is absent there and appears later.
    """

    def test_scale_ramp_after_a_matching_start_is_not_static(self):
        probes = [{"frame": 2, "scale": 1.0001, "verdict": "kept"},
                  {"frame": 30, "scale": 1.0143, "verdict": "kept"},
                  {"frame": 60, "scale": 1.0479, "verdict": "kept"},
                  {"frame": 84, "scale": 1.0779, "verdict": "reframed"}]
        note = fm.spread_note(probes, 0.10)
        self.assertIn("后段偏离", note)
        self.assertIn("h3_cutdiff", note)
        self.assertNotIn("无运镜", note)

    def test_deviation_in_the_first_probe_is_a_reframe(self):
        probes = [{"frame": 2, "scale": 1.6965, "verdict": "reframed"},
                  {"frame": 84, "scale": 1.6755, "verdict": "reframed"}]
        note = fm.spread_note(probes, 0.10)
        self.assertIn("起点即另一景别", note)
        self.assertNotIn("无运镜", note)

    def test_all_matching_probes_are_called_static(self):
        probes = [{"frame": 2, "scale": 0.999, "verdict": "kept"},
                  {"frame": 84, "scale": 1.0, "verdict": "kept"}]
        self.assertIn("全程与关键帧同取景", fm.spread_note(probes, 0.10))

    def test_thin_fits_support_no_interpretation(self):
        """s007 measured 1.646-1.696 with 23-58 inliers, so every verdict is unmeasured. A blank-paper frame
        also measures a perfectly constant scale, which is what --min-inliers exists to refuse; the spread
        line must not smuggle the rejected numbers back in as a conclusion."""
        probes = [{"frame": 2, "scale": 1.6965, "verdict": "unmeasured"},
                  {"frame": 30, "scale": 1.6926, "verdict": "unmeasured"},
                  {"frame": 60, "scale": 1.6457, "verdict": "unmeasured"},
                  {"frame": 84, "scale": 1.6755, "verdict": "unmeasured"}]
        note = fm.spread_note(probes, 0.10)
        self.assertIn("不据此判定", note)
        self.assertNotIn("重新取景", note)
        self.assertNotIn("运镜", note)

    def test_single_probe_has_no_spread(self):
        self.assertEqual(fm.spread_note([{"frame": 2, "scale": 1.0, "verdict": "kept"}], 0.10), "")


@needs_cv
class ShotVerdictTests(unittest.TestCase):
    """One verdict per shot. The 2-fit floor is the rule h3_camera_lock already uses for the same reason: a
    single frame has no spread, so it cannot tell a locked camera from a frame that happens to match."""

    def test_thin_later_frames_do_not_void_two_matching_fits(self):
        """ep05 s009: n2 1.0000/660 and n30 0.9993/110 fit, n60/n84 fell to 43/46 inliers at 1.001. The
        framing is evidenced; refusing the claim would be refusing real data."""
        self.assertEqual(fm.shot_verdict(["kept", "kept", "unmeasured", "unmeasured"], 2), "kept")

    def test_one_fit_is_not_enough(self):
        self.assertEqual(fm.shot_verdict(["kept", "unmeasured", "unmeasured", "unmeasured"], 2), "unmeasured")

    def test_a_reframe_outranks_the_matching_probes(self):
        self.assertEqual(fm.shot_verdict(["kept", "kept", "kept", "reframed"], 2), "reframed")

    def test_nothing_trusted_is_unmeasured(self):
        self.assertEqual(fm.shot_verdict(["unmeasured"] * 4, 2), "unmeasured")


class DefaultProbeFloorTests(unittest.TestCase):
    """F55: 默认 --at 只有 n2 一个探针，而默认 --min-kept 是 2，直接 ap.error 退出——照文档敲的命令
    永远跑不起来。默认值必须自洽。"""

    def test_default_probes_can_satisfy_the_default_min_kept_floor(self):
        args = fm.build_parser().parse_args(["04_video/ep05/ep05_s007_h3.mp4"])
        self.assertGreaterEqual(len(fm.parse_probes(args.at)), args.min_kept)

    def test_an_explicit_single_probe_still_reports_the_floor_instead_of_running(self):
        args = fm.build_parser().parse_args(["--at", "2", "shot.mp4"])
        self.assertEqual(fm.parse_probes(args.at), [2])


class EmitEncodingTests(unittest.TestCase):
    """F54: 报告越界的那行是中文，Windows 管道回退到 cp1252 时 print 直接抛 UnicodeEncodeError，
    工具在说出问题的瞬间死掉。"""

    def test_chinese_advisory_survives_a_cp1252_stdout(self):
        buf = io.BytesIO()
        stream = io.TextIOWrapper(buf, encoding="cp1252", errors="strict")
        with contextlib.redirect_stdout(stream):
            fm.emit("取景恒定（0.999-1.000）= 全程与关键帧同取景，无运镜")
        stream.flush()
        self.assertIn("取景恒定", buf.getvalue().decode("utf-8"))

    def test_encodable_text_still_goes_through_the_console_encoding(self):
        buf = io.BytesIO()
        stream = io.TextIOWrapper(buf, encoding="cp1252", errors="strict")
        with contextlib.redirect_stdout(stream):
            fm.emit("kept n2 scale=0.9989")
        stream.flush()
        self.assertEqual(buf.getvalue().decode("cp1252").strip(), "kept n2 scale=0.9989")


if __name__ == "__main__":
    unittest.main()
