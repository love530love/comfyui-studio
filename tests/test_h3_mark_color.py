import contextlib
import io
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "short-drama-pipeline" / "scripts"
sys.path.insert(0, str(SCRIPTS))

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None

import h3_mark_color as mc

BOX = (0, 0, 60, 60)


def patch(skin, marks=(), size=(60, 60)):
    """A flat skin field with rectangular Lab marks stamped into it."""
    lab = np.zeros((size[1], size[0], 3), np.uint8)
    lab[:, :] = skin
    for (x0, y0, x1, y1, value) in marks:
        lab[y0:y1, x0:x1] = value
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


SKIN = (150, 130, 142)
# Lab triples (OpenCV stores a*/b* offset by 128). A crease "level with the skin" sits a few a* units
# above the surrounding tone; a dark-red slash is a saturated blot, tens of units away.
CREASE = (122, 133, 137)
SLASH = (92, 168, 122)
# A gouge: same hue as the skin, far less light. s005's measured deviation was this, not the slash.
GOUGE = (95, 131, 141)


@unittest.skipIf(cv2 is None, "cv2 needed for colour patches")
class StatsTests(unittest.TestCase):
    def test_a_muted_crease_barely_leaves_the_skin_tone(self):
        img = patch(SKIN, [(28, 6, 31, 54, CREASE)])
        self.assertLess(mc.cheek_stats(img, BOX)["excess_a"], 8.0)

    def test_a_saturated_slash_pulls_the_red_end_far_up(self):
        img = patch(SKIN, [(26, 6, 34, 54, SLASH)])
        self.assertGreater(mc.cheek_stats(img, BOX)["excess_a"], 20.0)

    def test_a_mark_wider_than_a_crease_occupies_more_of_the_box(self):
        thin = mc.cheek_stats(patch(SKIN, [(28, 6, 31, 54, SLASH)]), BOX)
        wide = mc.cheek_stats(patch(SKIN, [(20, 6, 40, 54, SLASH)]), BOX)
        self.assertGreater(wide["band_frac"], thin["band_frac"] + 0.05)

    def test_stats_are_reported_in_signed_lab_units(self):
        stats = mc.cheek_stats(patch(SKIN), BOX)
        self.assertAlmostEqual(stats["median_a"], 2.0, delta=1.5)
        self.assertAlmostEqual(stats["median_l"], 150.0, delta=3.0)


@unittest.skipIf(cv2 is None, "cv2 needed for colour patches")
class ToneTests(unittest.TestCase):
    def test_a_muted_beige_crease_is_not_a_saturated_mark(self):
        img = patch(SKIN, [(28, 6, 31, 54, CREASE)])
        self.assertEqual(mc.tone(mc.cheek_stats(img, BOX)), "muted")

    def test_a_dark_red_slash_is_a_saturated_mark(self):
        img = patch(SKIN, [(26, 6, 34, 54, SLASH)])
        self.assertEqual(mc.tone(mc.cheek_stats(img, BOX)), "saturated")

    def test_bare_skin_without_any_mark_is_unmarked(self):
        self.assertEqual(mc.tone(mc.cheek_stats(patch(SKIN), BOX)), "clean")


@unittest.skipIf(cv2 is None, "cv2 needed for colour patches")
class StepTests(unittest.TestCase):
    def test_a_blurred_band_hides_its_edge(self):
        img = patch(SKIN, [(26, 6, 34, 54, SLASH)])
        blurred = cv2.GaussianBlur(img, (0, 0), 4.0)
        self.assertLess(mc.edge_step(cv2.cvtColor(blurred, cv2.COLOR_BGR2GRAY), BOX),
                        mc.edge_step(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), BOX) - 5.0)

    def test_a_sharp_edge_measures_a_hard_step(self):
        img = patch(SKIN, [(26, 6, 34, 54, SLASH)])
        self.assertGreater(mc.edge_step(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), BOX), 30.0)


@unittest.skipIf(cv2 is None, "cv2 needed for colour patches")
class GradeTests(unittest.TestCase):
    def test_a_frame_matching_the_signed_still_raises_nothing(self):
        key = patch(SKIN, [(28, 6, 31, 54, CREASE)])
        self.assertEqual(mc.grade(key, key, BOX)["verdict"], "PASS")

    def test_a_video_more_saturated_than_the_signed_still_is_a_finding(self):
        key = patch(SKIN, [(28, 6, 31, 54, CREASE)])
        vid = patch(SKIN, [(26, 6, 34, 54, SLASH)])
        report = mc.grade(key, vid, BOX)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertIn("MC-01", [f["code"] for f in report["findings"]])

    def test_a_painted_band_that_becomes_a_hard_step_is_a_finding(self):
        key = cv2.GaussianBlur(patch(SKIN, [(26, 6, 34, 54, SLASH)]), (0, 0), 4.0)
        vid = patch(SKIN, [(26, 6, 34, 54, SLASH)])
        report = mc.grade(key, vid, BOX)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertIn("MC-02", [f["code"] for f in report["findings"]])

    def test_a_muted_mark_that_stays_muted_never_calls_a_redo(self):
        key = patch(SKIN, [(28, 6, 31, 54, CREASE)])
        vid = patch(SKIN, [(27, 6, 32, 54, CREASE)])
        self.assertEqual(mc.grade(key, vid, BOX)["verdict"], "PASS")


@unittest.skipIf(cv2 is None, "cv2 needed for colour patches")
class AnchorTests(unittest.TestCase):
    def test_a_box_falling_outside_the_frame_cannot_be_graded(self):
        img = patch(SKIN, [(28, 6, 31, 54, CREASE)], size=(40, 40))
        report = mc.grade(img, img, (300, 300, 40, 40))
        self.assertEqual(report["verdict"], "UNKNOWN")
        self.assertIn("MC-03", [f["code"] for f in report["findings"]])

    def test_a_box_too_small_to_hold_a_cheek_cannot_be_graded(self):
        img = patch(SKIN, [(28, 6, 31, 54, CREASE)])
        self.assertEqual(mc.grade(img, img, (20, 20, 6, 6))["verdict"], "UNKNOWN")

    def test_a_frame_of_the_wrong_dtype_is_rejected_not_silently_zeroed(self):
        img = patch(SKIN, [(28, 6, 31, 54, CREASE)])
        with self.assertRaises(mc.MarkColorError):
            mc.cheek_stats(img.astype(np.float32), BOX)


def rep(*codes, relief_gain=None, step_gain=None, frame=None, verdict=None, relief_ratio=None):
    """A per-frame report shaped like grade()'s, carrying only what decide() reads."""
    out = {"findings": [{"code": c} for c in codes], "verdict": verdict or ("FAIL" if codes else "PASS")}
    if relief_gain is not None:
        out["relief_gain"] = relief_gain
    if step_gain is not None:
        out["step_gain"] = step_gain
    if relief_ratio is not None:
        out["relief_ratio"] = relief_ratio
    if frame is not None:
        out["frame"] = frame
    return out


class DecideTests(unittest.TestCase):
    def test_one_frame_out_of_six_cannot_indict_the_shot(self):
        reports = [rep("MC-01")] + [rep() for _ in range(5)]
        got = mc.decide(reports, 2)
        self.assertEqual(got["verdict"], "PASS")
        self.assertEqual(got["codes"], [])
        self.assertEqual(got["fail_frames"], 1)

    def test_a_finding_that_survives_the_floor_is_a_finding(self):
        reports = [rep("MC-01"), rep("MC-01")] + [rep() for _ in range(4)]
        got = mc.decide(reports, 2)
        self.assertEqual(got["verdict"], "FAIL")
        self.assertEqual(got["codes"], ["MC-01"])

    def test_a_finding_spread_over_the_window_outranks_an_isolated_one(self):
        reports = [rep("MC-01"), rep("MC-02"), rep("MC-02"), rep("MC-02")]
        got = mc.decide(reports, 2)
        self.assertEqual(got["codes"], ["MC-02"])
        self.assertEqual(got["worst"]["findings"][0]["code"], "MC-02")

    def test_a_window_that_never_decoded_is_unknown_not_clean(self):
        reports = [{"verdict": "UNKNOWN", "findings": [{"code": "MC-03"}]} for _ in range(3)]
        self.assertEqual(mc.decide(reports, 2)["verdict"], "UNKNOWN")

    def test_a_shot_whose_boxes_left_the_mark_is_unknown_not_clean(self):
        reports = [rep("MC-05", verdict="UNKNOWN", frame=i, relief_ratio=0.41) for i in range(4)] \
            + [rep(frame=i) for i in range(4, 6)]
        got = mc.decide(reports, 2)
        self.assertEqual(got["verdict"], "UNKNOWN")
        self.assertEqual(got["codes"], ["MC-05"])

    def test_a_collapse_outranks_a_rise_measured_in_the_same_boxes(self):
        reports = [rep("MC-04", frame=i, relief_gain=2.0) for i in range(4)] \
            + [rep("MC-05", verdict="UNKNOWN", frame=i, relief_ratio=0.4) for i in range(4, 6)]
        got = mc.decide(reports, 2)
        self.assertEqual(got["verdict"], "UNKNOWN")

    def test_the_worst_frame_is_the_biggest_drift_even_when_nothing_indicts(self):
        """A clean window still has to name the frame a reviewer should look at.

        Measured 2026-12-07 on ep05 s020: the same twelve frames printed relief 38.0->75.0 with an anatomy
        control and 38.0->44.4 with a cheek control, because the FAIL line quoted the first indicted frame
        while the PASS line quoted frame 0. The two numbers were never the same frame, which read like a
        contradiction between two runs instead of a difference between two boxes.
        """
        reports = [rep(frame=0, relief_gain=1.10), rep(frame=8, relief_gain=1.20),
                   rep(frame=15, relief_gain=4.00), rep(frame=23, relief_gain=1.05)]
        got = mc.decide(reports, 2)
        self.assertEqual(got["verdict"], "PASS")
        self.assertEqual(got["worst"]["frame"], 15)

    def test_among_indicted_frames_the_worst_is_the_strongest(self):
        reports = [rep("MC-04", frame=0, relief_gain=1.40), rep("MC-04", frame=8, relief_gain=3.20)]
        got = mc.decide(reports, 2)
        self.assertEqual(got["verdict"], "FAIL")
        self.assertEqual(got["worst"]["frame"], 8)


class FloorTests(unittest.TestCase):
    def test_the_floor_grows_with_the_sample_count(self):
        self.assertEqual(mc.default_floor(6), 2)
        self.assertEqual(mc.default_floor(12), 4)
        self.assertEqual(mc.default_floor(21), 7)

    def test_the_floor_never_allows_a_single_frame_to_decide(self):
        self.assertGreaterEqual(mc.default_floor(3), 2)


class GuardTests(unittest.TestCase):
    def test_the_default_tolerances_are_numbers_not_none(self):
        for key in ("sat_a", "sat_c", "mark_k", "step"):
            self.assertIsInstance(mc.TOL[key], float)

    def test_the_canon_wording_is_carried_into_the_finding_text(self):
        self.assertIn("beige", mc.FINDING_TEXT["MC-01"])

    def test_the_control_gains_have_a_tolerance_of_their_own(self):
        for key in ("step_gain", "relief_gain"):
            self.assertIsInstance(mc.TOL[key], float)

    def test_the_collapse_has_a_tolerance_of_its_own(self):
        for key in ("relief_collapse", "relief_floor"):
            self.assertIsInstance(mc.TOL[key], float)

    def test_an_unmeasurable_window_does_not_exit_clean(self):
        """A caller that only checks `$?` must not read "nothing was measured" as "nothing was wrong"."""
        self.assertEqual(mc.EXIT["PASS"], 0)
        self.assertEqual(mc.EXIT["FAIL"], 1)
        self.assertNotEqual(mc.EXIT["UNKNOWN"], 0)


@unittest.skipIf(cv2 is None, "cv2 needed for colour patches")
class CollapseTests(unittest.TestCase):
    """A box that stops holding the mark reads clean, and a clean read is not a pass.

    Measured 2026-12-07 on ep05 s018 take 4: the head turned out of the boxes and the scar box's relief fell
    43.0 -> 17.5..26.5 while every finding in this ruler fires only on a *rise*, so the shot printed PASS.
    Four frames still indicted, split across two codes, so nothing reached the floor. The same shape is in
    take 3 (min ratio 0.30), so it is the shot, not the take. Measured on the other ep05 boxes so the
    threshold would not invent a finding: s005 min 0.74, s020 1.17, s016 0.54, s007 0.40 against a keyframe
    that carries no mark at all (relief 5.0).
    """

    SCAR = (0, 0, 60, 60)
    CTRL = (60, 0, 60, 60)

    def test_a_box_that_loses_the_mark_it_was_signed_with_is_not_graded(self):
        key = patch(SKIN, [(28, 6, 31, 54, GOUGE), (88, 6, 91, 54, GOUGE)], size=(120, 60))
        vid = patch(SKIN, [(88, 6, 91, 54, GOUGE)], size=(120, 60))
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertEqual(report["verdict"], "UNKNOWN")
        self.assertIn("MC-05", [f["code"] for f in report["findings"]])

    def test_a_collapse_shared_with_the_control_still_cannot_certify_the_mark(self):
        """The control flattening too is not a clean read; it is a scene the ruler can no longer score."""
        key = patch(SKIN, [(28, 6, 31, 54, GOUGE), (88, 6, 91, 54, GOUGE)], size=(120, 60))
        vid = patch(SKIN, size=(120, 60))
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertEqual(report["control_relief_gain"], 0.0)
        self.assertIn("MC-05", [f["code"] for f in report["findings"]])

    def test_a_collapse_needs_a_mark_in_the_keyframe_to_claim(self):
        """s007's box holds no mark at all (key relief 5.0) and reads 0.40x on ordinary exposure drift."""
        faint = (140, 131, 141)
        key = patch(SKIN, [(28, 6, 31, 54, faint), (88, 6, 91, 54, faint)], size=(120, 60))
        vid = patch(SKIN, size=(120, 60))
        self.assertGreater(mc.relief_depth(key, self.SCAR), 0.0)
        self.assertLess(mc.relief_depth(key, self.SCAR), mc.TOL["relief_floor"])
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertNotIn("MC-05", [f["code"] for f in report["findings"]])

    def test_a_collapse_is_claimed_without_needing_a_control_box(self):
        key = patch(SKIN, [(28, 6, 31, 54, GOUGE)], size=(120, 60))
        vid = patch(SKIN, size=(120, 60))
        self.assertIn("MC-05", [f["code"] for f in mc.grade(key, vid, self.SCAR)["findings"]])

    def test_a_mark_that_stays_where_it_was_raises_no_collapse(self):
        key = patch(SKIN, [(28, 6, 31, 54, GOUGE), (88, 6, 91, 54, GOUGE)], size=(120, 60))
        vid = patch(SKIN, [(28, 6, 31, 54, GOUGE), (88, 6, 91, 54, GOUGE)], size=(120, 60))
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertEqual(report["verdict"], "PASS")
        self.assertGreater(report["relief_ratio"], mc.TOL["relief_collapse"])

    def test_the_collapse_is_reported_as_a_ratio_a_reviewer_can_check(self):
        key = patch(SKIN, [(28, 6, 31, 54, GOUGE), (88, 6, 91, 54, GOUGE)], size=(120, 60))
        vid = patch(SKIN, [(88, 6, 91, 54, GOUGE)], size=(120, 60))
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertLessEqual(report["relief_ratio"], mc.TOL["relief_collapse"])


@unittest.skipIf(cv2 is None, "cv2 needed for colour patches")
class ControlTests(unittest.TestCase):
    """A control box is what separates the mark from the shot.

    Measured 2026-12-07 on ep05 s005: the delivered frame's p95 gradient rose 1.89x inside the scar box and
    9.67x inside a clean-skin box a few centimetres away, so the uncontrolled MC-02 was reporting the head
    turning, not the mark being painted on harder. These tests pin that a change shared by both boxes buys
    nothing.
    """

    SCAR = (0, 0, 60, 60)
    CTRL = (60, 0, 60, 60)
    SCAR_STAMP = [(26, 6, 34, 54, SLASH)]
    CTRL_STAMP = [(86, 6, 94, 54, SLASH)]

    def test_a_hard_step_appearing_everywhere_is_not_attributed_to_the_mark(self):
        key = cv2.GaussianBlur(patch(SKIN, self.SCAR_STAMP + self.CTRL_STAMP, size=(120, 60)), (0, 0), 4.0)
        vid = patch(SKIN, self.SCAR_STAMP + self.CTRL_STAMP, size=(120, 60))
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertNotIn("MC-02", [f["code"] for f in report["findings"]])

    def test_a_hard_step_only_on_the_mark_is_still_a_finding(self):
        key = cv2.GaussianBlur(patch(SKIN, self.SCAR_STAMP + self.CTRL_STAMP, size=(120, 60)), (0, 0), 4.0)
        vid = cv2.GaussianBlur(patch(SKIN, self.SCAR_STAMP + self.CTRL_STAMP, size=(120, 60)), (0, 0), 4.0)
        vid[:, :60] = patch(SKIN, self.SCAR_STAMP, size=(120, 60))[:, :60]
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertIn("MC-02", [f["code"] for f in report["findings"]])

    def test_a_redness_gain_shared_with_the_control_box_is_not_a_finding(self):
        key = patch(SKIN, [(28, 6, 31, 54, CREASE), (88, 6, 91, 54, CREASE)], size=(120, 60))
        vid = patch(SKIN, [(26, 6, 34, 54, SLASH), (86, 6, 94, 54, SLASH)], size=(120, 60))
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertNotIn("MC-01", [f["code"] for f in report["findings"]])

    def test_a_redness_gain_only_on_the_mark_is_a_finding(self):
        key = patch(SKIN, [(28, 6, 31, 54, CREASE), (88, 6, 91, 54, CREASE)], size=(120, 60))
        vid = patch(SKIN, [(26, 6, 34, 54, SLASH), (88, 6, 91, 54, CREASE)], size=(120, 60))
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertIn("MC-01", [f["code"] for f in report["findings"]])

    def test_a_dark_gouge_is_caught_as_relief_and_not_as_colour(self):
        key = patch(SKIN, size=(120, 60))
        vid = patch(SKIN, [(28, 6, 31, 54, GOUGE)], size=(120, 60))
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertIn("MC-04", [f["code"] for f in report["findings"]])
        self.assertNotIn("MC-01", [f["code"] for f in report["findings"]])

    def test_a_darkening_that_hits_the_whole_frame_is_not_the_mark(self):
        key = patch(SKIN, size=(120, 60))
        vid = patch(SKIN, [(28, 6, 31, 54, GOUGE), (88, 6, 91, 54, GOUGE)], size=(120, 60))
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertEqual(report["verdict"], "PASS")

    def test_the_control_box_is_reported_so_a_reviewer_can_check_it(self):
        img = patch(SKIN, size=(120, 60))
        report = mc.grade(img, img, self.SCAR, control=self.CTRL)
        self.assertEqual(report["control_box"], list(self.CTRL))
        self.assertIn("control", report)

    def test_the_gain_that_indicted_is_on_the_report_not_only_in_the_threshold(self):
        key = patch(SKIN, size=(120, 60))
        vid = patch(SKIN, [(28, 6, 31, 54, GOUGE)], size=(120, 60))
        hit = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertIn("MC-04", [f["code"] for f in hit["findings"]])
        self.assertGreaterEqual(hit["relief_gain"], mc.TOL["relief_gain"])
        miss = mc.grade(key, key, self.SCAR, control=self.CTRL)
        self.assertLess(miss["relief_gain"], mc.TOL["relief_gain"])

    def test_the_step_gain_that_indicted_is_on_the_report_too(self):
        key = cv2.GaussianBlur(patch(SKIN, self.SCAR_STAMP + self.CTRL_STAMP, size=(120, 60)), (0, 0), 4.0)
        vid = cv2.GaussianBlur(patch(SKIN, self.SCAR_STAMP + self.CTRL_STAMP, size=(120, 60)), (0, 0), 4.0)
        vid[:, :60] = patch(SKIN, self.SCAR_STAMP, size=(120, 60))[:, :60]
        report = mc.grade(key, vid, self.SCAR, control=self.CTRL)
        self.assertIn("MC-02", [f["code"] for f in report["findings"]])
        self.assertGreaterEqual(report["step_gain"], mc.TOL["step_gain"])


@unittest.skipIf(cv2 is None, "cv2 needed for colour patches")
class CliTests(unittest.TestCase):
    def _run(self, argv):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                mc.main(argv)
        return ctx.exception.code

    def test_the_cli_refuses_to_gate_without_a_control_box(self):
        self.assertEqual(self._run(["key.png", "vid.mp4", "--box", "0,0,60,60", "--trim", "3"]), 2)

    def test_the_cli_refuses_to_sample_a_window_it_was_not_given(self):
        self.assertEqual(self._run(["key.png", "vid.mp4", "--box", "0,0,60,60", "--control", "60,0,60,60"]), 2)


if __name__ == "__main__":
    unittest.main()
