"""Camera-lock routing: the thresholds and the low-texture switch are calibrated on ep04, so the
regression that matters is that s012-style blank frames go to the corner route and known movers fail."""
import contextlib
import importlib.util
import io
import unittest
from pathlib import Path

try:
    import cv2
    import numpy as np
except ImportError:  # the script needs both at module scope, so without them nothing here can run
    cv2 = np = None

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "h3_camera_lock.py"
needs_cv = unittest.skipIf(cv2 is None or np is None, "cv2/numpy not installed")

if cv2 is not None and np is not None:
    spec = importlib.util.spec_from_file_location("h3_camera_lock_mod", SCRIPT)
    lock = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lock)
else:
    lock = None


def textured(seed=7, size=320):
    rng = np.random.default_rng(seed)
    img = rng.integers(0, 255, (size, size, 3), dtype=np.uint8)
    return cv2.GaussianBlur(img, (5, 5), 0)


@needs_cv
class ParseTests(unittest.TestCase):
    def test_parse_row_reads_the_affine_fields(self):
        d = lock.parse_row("scale=0.9991 dx=+0.45 dy=+7.59 rot=+0.01deg")
        self.assertEqual((d["scale"], d["dx"], d["dy"], d["rot"]), ("0.9991", "+0.45", "+7.59", "+0.01deg"))

    def test_ranges_quote_spread_without_naming_a_shape(self):
        parsed = [(11, lock.parse_row("scale=1.0284 dx=-16.34 dy=-3.83 rot=+0.17deg"), 400),
                  (82, lock.parse_row("scale=1.9800 dx=-578.90 dy=-389.31 rot=-3.73deg"), 400)]
        out = lock.ranges(parsed)
        self.assertIn("scale 1.028-1.980", out)
        self.assertIn("|dx| up to 579", out)
        for shape_word in ("zoom", "cut", "monotone", "erratic"):
            self.assertNotIn(shape_word, out)

    def test_probes_carry_the_numbers_a_budget_can_bind(self):
        """drift_budget reads `probes`; a report that keeps only the display string cannot be reconciled."""
        rows = [(11, "scale=0.9998 dx=-0.09 dy=+0.22 rot=-0.01deg", 400),
                (20, "insufficient_matches", 3),
                (30, "scale=1.0445 dx=-22.82 dy=-17.98 rot=+0.03deg", 400)]
        probes = lock.probes_of(rows)
        self.assertEqual([p["frame"] for p in probes], [11, 30])
        self.assertEqual((probes[0]["scale"], probes[0]["dx"], probes[0]["dy"], probes[0]["rot_deg"]),
                         (0.9998, -0.09, 0.22, -0.01))
        self.assertEqual(probes[1]["matches"], 400)

    def test_anchor_route_is_a_probe_for_shift_only(self):
        anchor = {"rows": [(11, "dx=+3 dy=-41 conf=0.912"), (20, "dx=-2 dy=+5 conf=0.884")]}
        probes = lock.probes_of([], anchor)
        self.assertEqual([p["frame"] for p in probes], [11, 20])
        self.assertEqual((probes[0]["dx"], probes[0]["dy"]), (3.0, -41.0))
        self.assertNotIn("scale", probes[0])


@needs_cv
class RoutingTests(unittest.TestCase):
    def test_rows_without_an_affine_fit_route_to_the_anchor(self):
        self.assertTrue(lock.low_texture([], 60))
        self.assertTrue(lock.low_texture([(20, "insufficient_matches", 9)], 60))
        self.assertTrue(lock.low_texture([(20, "no_descriptors", 0)], 60))
        self.assertTrue(lock.low_texture([(20, "ransac_failed", 300)], 60))

    def test_few_matches_is_low_texture_even_when_every_frame_fit(self):
        rows = [(i, "scale=2.5 dx=-1086 dy=-1150 rot=-0.7deg", c)
                for i, c in ((11, 22), (20, 23), (28, 24), (37, 28), (46, 26))]
        self.assertTrue(lock.low_texture(rows, 60))

    def test_dense_matches_stay_on_the_orb_route(self):
        rows = [(i, "scale=0.999 dx=+1 dy=+2 rot=+0.0deg", 400) for i in (16, 30, 44, 58)]
        self.assertFalse(lock.low_texture(rows, 60))

    def test_one_usable_fit_leaves_the_orb_route(self):
        """The ep04 s013 take 3 shape: two dense fits that pass, plus a 189px jump the fit list never sees."""
        self.assertTrue(lock.prefer_anchor(False, [(25, lock.parse_row("scale=0.9994 dx=+0.6 dy=-18.2 rot=-0.21deg"), 400)]))
        self.assertFalse(lock.prefer_anchor(False, [(25, {"scale": "1.0"}), (82, {"scale": "1.0"})]))
        self.assertTrue(lock.prefer_anchor(True, [(25, {"scale": "1.0"}), (82, {"scale": "1.0"})]))


@needs_cv
class AnchorClaimTests(unittest.TestCase):
    """A blank corner self-matches at conf 1.000 with zero shift, so the anchor route needs to know when it
    measured nothing rather than reporting the shot locked."""

    def test_measured_s012_numbers_may_claim_a_lock(self):
        self.assertEqual(lock.anchor_claimable(23.95, 8, 9, 9, 3.0, 2), [])

    def test_flat_template_cannot_claim(self):
        why = lock.anchor_claimable(0.0, 8, 9, 9, 3.0, 2)
        self.assertEqual(len(why), 1)
        self.assertIn("平板", why[0])

    def test_single_row_cannot_claim(self):
        self.assertIn("只有 1 个可比采样 < 2", lock.anchor_claimable(20.0, 1, 9, 9, 3.0, 2))

    def test_decode_shortfall_cannot_claim(self):
        self.assertIn("解码缺帧 5", lock.anchor_claimable(20.0, 8, 9, 4, 3.0, 2))

    def test_empty_window_lists_every_reason(self):
        self.assertEqual(len(lock.anchor_claimable(0.0, 0, 9, 2, 3.0, 2)), 3)

    def test_flattest_real_ep04_corner_clears_the_default_floor(self):
        # s021's chosen corner is the weakest on the episode; the floor must not silence a real shot.
        self.assertEqual(lock.anchor_claimable(8.59, 8, 9, 9, 3.0, 2), [])


@needs_cv
class GeometryTests(unittest.TestCase):
    def test_orb_recovers_a_known_translation(self):
        base = textured()
        shifted = np.roll(np.roll(base, 24, axis=1), 9, axis=0)
        fr = {2: base, 40: shifted}
        rows = lock.orb_drift(fr, [2, 40], 400, 12)
        self.assertEqual(len(rows), 1)
        d = lock.parse_row(rows[0][1])
        self.assertAlmostEqual(float(d["dx"]), 24, delta=2.0)
        self.assertAlmostEqual(float(d["dy"]), 9, delta=2.0)
        self.assertAlmostEqual(float(d["scale"]), 1.0, delta=0.02)

    def test_blank_frames_give_orb_nothing_to_fit(self):
        flat = np.full((200, 200, 3), 128, np.uint8)
        rows = lock.orb_drift({2: flat, 40: flat.copy()}, [2, 40], 400, 12)
        self.assertTrue(all(not r.startswith("scale=") for _, r, _ in rows))

    def test_anchor_measures_corner_displacement(self):
        base = textured()
        shifted = np.roll(base, 37, axis=1)
        k, conf, std, rows = lock.anchor_lock({2: base, 40: shifted}, [2, 40], 96)
        self.assertGreater(conf, 0.9)
        self.assertGreater(std, 3.0)
        d = lock.parse_row(rows[0][1])
        self.assertEqual(abs(int(d["dx"])), 37)

    def test_anchor_on_identical_frames_reports_no_motion(self):
        base = textured()
        _, conf, std, rows = lock.anchor_lock({2: base, 40: base.copy()}, [2, 40], 96)
        self.assertGreater(std, 3.0)
        for _, r in rows:
            d = lock.parse_row(r)
            self.assertEqual((int(d["dx"]), int(d["dy"])), (0, 0))

    def test_roi_keeps_a_moving_subject_out_of_the_affine_fit(self):
        """The ep05 s020 shape: the man fills the close frame, so most ORB points sit on him, the fit follows
        his breath, and a camera the door edge proves is pinned (<1px over 3.4s) reports NOT LOCKED."""
        rng = np.random.default_rng(5)
        still = textured(seed=11)
        busy = rng.integers(0, 255, (320, 160, 3), dtype=np.uint8)
        fr = {}
        for k, dx in ((2, 0), (40, 70), (78, 70)):
            f = still.copy()
            f[:, :160] = np.roll(busy, dx, axis=1)
            fr[k] = f
        whole = lock.orb_drift(fr, [2, 40, 78], 400, 12)
        self.assertGreater(abs(float(lock.parse_row(whole[1][1])["dx"])), 20)
        limited = lock.orb_drift(fr, [2, 40, 78], 400, 12, roi=(160, 0, 160, 320))
        self.assertEqual(len(limited), 2)
        for _, r, _ in limited:
            d = lock.parse_row(r)
            self.assertLess(abs(float(d["dx"])), 3)
            self.assertLess(abs(float(d["dy"])), 3)

    def test_flat_corner_scores_perfectly_while_measuring_nothing(self):
        """The hole this closes: a solid-color frame matches itself at conf 1.000 with zero shift, so score
        alone cannot tell a locked camera from a blank wall."""
        blank = {i: np.full((320, 320, 3), 90, np.uint8) for i in (2, 40, 78)}
        k, conf, std, rows = lock.anchor_lock(blank, [2, 40, 78], 96)
        self.assertEqual(std, 0.0)
        self.assertTrue(all("dx=+0 dy=+0" in r for _, r in rows))
        self.assertIn("平板", lock.anchor_claimable(std, len(rows), 3, 3, 3.0, 2)[0])


class EmitEncodingTests(unittest.TestCase):
    """F54: 2026-12-07 ep05 take-2 质检时，s007 判 not_locked 后打印中文建议，管道编码回退 cp1252，
    脚本在报告缺陷的那一行抛 UnicodeEncodeError 死掉——越是需要它说话的时候越说不出。"""

    def test_chinese_advisory_survives_a_cp1252_stdout(self):
        buf = io.BytesIO()
        stream = io.TextIOWrapper(buf, encoding="cp1252", errors="strict")
        with contextlib.redirect_stdout(stream):
            lock.emit("  机位未锁定，12/8 采样越界。是推镜还是硬切本脚本判不了，先跑 h3_cutdiff.py 定性。")
        stream.flush()
        self.assertIn("机位未锁定", buf.getvalue().decode("utf-8"))

    def test_encodable_text_still_goes_through_the_console_encoding(self):
        buf = io.BytesIO()
        stream = io.TextIOWrapper(buf, encoding="cp1252", errors="strict")
        with contextlib.redirect_stdout(stream):
            lock.emit("  n12 scale=1.1501 dx=-72.86 dy=-104.82 matches=400")
        stream.flush()
        self.assertEqual(buf.getvalue().decode("cp1252").strip(),
                         "n12 scale=1.1501 dx=-72.86 dy=-104.82 matches=400")


if __name__ == "__main__":
    unittest.main()
