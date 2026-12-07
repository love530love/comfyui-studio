import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "short-drama-pipeline" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import h3_mark_side as mark


class LensSideTests(unittest.TestCase):
    """Profile rule from the signed ep04 G4_QC.md: nose to image-left shows the left cheek."""

    def test_nose_to_image_left_shows_left_cheek(self):
        self.assertEqual(mark.lens_side("image-left"), "left")

    def test_nose_to_image_right_shows_right_cheek(self):
        self.assertEqual(mark.lens_side("image-right"), "right")

    def test_front_shows_both_cheeks(self):
        self.assertEqual(mark.lens_side("front"), "both")

    def test_back_shows_neither_cheek(self):
        self.assertEqual(mark.lens_side("back"), "none")

    def test_unknown_facing_is_rejected(self):
        with self.assertRaises(mark.MarkSideError):
            mark.lens_side("sideways")


class PrescribeTests(unittest.TestCase):
    def setUp(self):
        self.feature = {"side": "left", "noun": "scar", "path": "below the eye toward the jaw"}

    def test_far_side_facing_must_be_clean(self):
        # ep05 s016/s018/s020: anchor puts the scar on the left cheek, nose to image-right
        # shows the right cheek, so the rendered cheek has to be unmarked.
        out = mark.prescribe(self.feature, "image-right")
        self.assertFalse(out["mark_visible"])
        self.assertIn("the cheek turned toward the lens is clean", out["clause"])
        self.assertIn("the cheek turned toward the lens is clean", out["clause"])

    def test_lens_side_facing_puts_the_mark_on_the_visible_cheek(self):
        out = mark.prescribe(self.feature, "image-left")
        self.assertTrue(out["mark_visible"])
        self.assertIn("scar", out["clause"])
        self.assertIn("cheek turned toward the lens", out["clause"])
        self.assertIn("below the eye toward the jaw", out["clause"])

    def test_front_uses_the_mirror_position_and_names_the_anatomy(self):
        out = mark.prescribe(self.feature, "front")
        self.assertTrue(out["mark_visible"])
        self.assertEqual(out["image_side"], "right")
        self.assertIn("subject's left cheek", out["clause"])
        self.assertIn("right of the frame", out["clause"])

    def test_back_hides_the_mark(self):
        out = mark.prescribe(self.feature, "back")
        self.assertFalse(out["mark_visible"])
        self.assertEqual(out["image_side"], "none")

    def test_feature_without_anatomical_side_is_rejected(self):
        with self.assertRaises(mark.MarkSideError):
            mark.prescribe({"side": "middle", "noun": "scar"}, "front")


class AuditTests(unittest.TestCase):
    def test_image_space_wording_for_a_body_mark_is_flagged(self):
        # shotlist/ep05.yaml s020 wording, the defect that produced three retakes.
        text = "疤在画面右侧；指节发白；不哭"
        findings = mark.audit(text, [self_feature()], shot_id="ep05_s020", facing="image-right")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["id"], "MS-01")
        self.assertIn("the cheek turned toward the lens is clean", findings[0]["fix"])

    def test_anatomy_wording_with_a_declared_facing_passes(self):
        text = "one old pale healed scar on his left cheek running from below the eye toward the jaw"
        findings = mark.audit(text, [self_feature()], shot_id="ep05_s009", facing="image-left")
        self.assertEqual(findings, [])

    def test_unfaced_shot_is_not_audited_silently(self):
        text = "疤在画面右侧"
        findings = mark.audit(text, [self_feature()], shot_id="ep05_s020", facing=None)
        self.assertEqual([f["id"] for f in findings], ["MS-02"])

    def test_anatomy_wording_without_a_facing_is_still_unresolved(self):
        # ep05 measured 2026-12-07: all 14 plans write the mark anatomically and none declares
        # face_facing, so the old early return reported OK without ever resolving orientation.
        text = "one old pale healed scar on his left cheek running from below the eye toward the jaw"
        findings = mark.audit(text, [self_feature()], shot_id="ep05_s018", facing=None)
        self.assertEqual([f["id"] for f in findings], ["MS-02"])
        self.assertIn("face_facing", findings[0]["fix"])

    def test_no_marks_never_needs_a_facing(self):
        findings = mark.audit("a clear plastic cup with no straw", [], "ep05_s002", None)
        self.assertEqual(findings, [])

    def test_mark_not_visible_never_asks_for_a_drawn_mark(self):
        clause = mark.prescribe(self_feature(), "image-right")["clause"]
        self.assertNotIn("running from", clause)


def self_feature():
    return {"side": "left", "noun": "scar", "path": "running from below the eye toward the jaw"}


if __name__ == "__main__":
    unittest.main()
