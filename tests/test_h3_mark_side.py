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


class ScopeTests(unittest.TestCase):
    """A shot is only auditable if something in it actually claims the mark.

    Measured on ep05 (2026-12-07): forcing one global --mark across all 14 plans reported
    blocked=12, but most of those plans never claim a mark at all — s001 is akai's back, s003
    laozhou's pen ink, s011 a hand and a coin, s012 a chenmo_body view with no face. Scoping on
    a cheek token anywhere in the plan took it to 8 and still blocked s010, a single_person shot
    of akai in the rain. Scoping on a cheek and a mark inside one sentence takes it to 7.
    Conversely s009 mentions neither word in its own text and still renders the scar, because
    the clause arrives through the chenmo anchor.
    """

    def test_no_mark_wording_and_no_marked_anchor_is_out_of_scope(self):
        self.assertFalse(mark.in_scope("a coin lies on an open palm, no face in frame",
                                       [self_feature()], {}))

    def test_cheek_wording_with_a_skin_claim_is_in_scope(self):
        # s016 wording: asserts bare skin on a cheek without ever saying "scar".
        self.assertTrue(mark.in_scope("that cheek is smooth bare skin from below the eye to the jaw",
                                      [self_feature()], {}))

    def test_a_marked_anchor_pulls_the_shot_into_scope_without_plan_wording(self):
        # s009: the plan text says neither "scar" nor "cheek"; the compiled prompt carries
        # the scar clause because the subject is anchored to chenmo.
        anchors = {"chenmo": "28-year-old man, one old pale healed scar on his left cheek"}
        self.assertTrue(mark.in_scope("he stands in left profile looking down",
                                      [self_feature()], anchors))

    def test_an_anchor_without_the_mark_does_not_create_scope(self):
        anchors = {"akai": "25-year-old man in an oversized yellow raincoat"}
        self.assertFalse(mark.in_scope("he crouches and wipes the shell", [self_feature()], anchors))

    def test_unrelated_use_of_the_word_mark_is_not_scope_but_a_cheek_is(self):
        # s003: "pale blurred marks already written" is pen ink on paper, not a body mark.
        self.assertFalse(mark.in_scope("one short line of pale blurred marks already written",
                                       [self_feature()], {}))

    def test_audit_skips_an_unmarked_shot_even_with_a_global_mark(self):
        findings = mark.audit("a coin lies on an open palm, no face in frame",
                             [self_feature()], "ep05_s011", None)
        self.assertEqual(findings, [])

    def test_audit_still_blocks_an_unfaced_shot_that_does_claim_the_mark(self):
        findings = mark.audit("the scar stays a hairline crease on his left cheek",
                             [self_feature()], "ep05_s004", None)
        self.assertEqual([f["id"] for f in findings], ["MS-02"])


class PlanTextTests(unittest.TestCase):
    def test_subject_appearance_reaches_the_audit(self):
        # s016 puts "that cheek is smooth bare skin" in the subject block, not in summary/shots,
        # and its subject carries no anchor — so only the text scope can see the claim.
        plan = {"shot": "ep05_s016",
                "subjects": [{"n": 1, "noun": "the man in the doorway",
                              "features": "that cheek is smooth bare skin, unbroken and even in tone"}]}
        self.assertTrue(mark.MARK_REF_RE.search(mark._plan_text(plan)))
        self.assertEqual([f["id"] for f in mark.audit(mark._plan_text(plan), [self_feature()],
                                                     "ep05_s016", None)], ["MS-02"])

    def test_retention_notes_reach_the_audit(self):
        plan = {"retention": [{"label": "<Subject 1>",
                               "note": "his right cheek stays smooth bare skin"}]}
        self.assertTrue(mark.MARK_REF_RE.search(mark._plan_text(plan)))


class ClauseScopeTests(unittest.TestCase):
    """A cheek word only claims the mark when its own sentence also speaks of a mark.

    Measured on ep05 (2026-12-07), after the first scope fix took blocked from 12 to 8: s010 is a
    single_person shot of akai, who carries no mark. Its only cheek sentence is "water runs down his
    forehead and along his cheeks and jaw", and its "no mark of any kind" lines describe the document
    pouch, not a face. The cheek-alone rule blocked it for a facing that decides nothing. s003 is
    laozhou, whose "no mark added" speaks of a face with no cheeked mark anywhere. Both must read out
    of scope, while s007's "the cheek shown to camera keeps no mark" stays in — that is the negative
    form of the same side claim, and DD-20 is what makes the negation the dangerous part.
    """

    def test_rain_on_cheeks_without_a_mark_word_is_out_of_scope(self):
        text = ("Rain falls in slanted streaks the whole shot, water runs down his forehead and "
                "along his cheeks and jaw, and the wet strands of hair stay plastered across his brow.")
        self.assertFalse(mark.in_scope(text, [self_feature()], {}))

    def test_a_mark_word_far_from_any_cheek_does_not_reach_across_the_plan(self):
        text = ("both bare hands raised to his chest, held square to the lens with no lettering and "
                "no mark of any kind anywhere on it. Water runs down his forehead and along his "
                "cheeks and jaw, and the wet strands stay plastered across his brow.")
        self.assertFalse(mark.in_scope(text, [self_feature()], {}))

    def test_bare_and_skin_alone_never_open_a_scope(self):
        # Each vocabulary piece is an alternation; if the pieces are composed without grouping, the
        # tail alternatives (bare, clean, smooth, skin, 痕) match on their own and every plan in the
        # episode becomes in scope. Measured 2026-12-07: ungrouped composition took ep05 blocked back
        # to 12, re-including s001, s011 and s012, which have no cheeked mark anywhere.
        for text in ("both bare hands raised to his chest",
                     "visible fabric weave and skin texture, cinematic film still",
                     "the pen barrel staying slim, black and unmarked",
                     "a coin lies on an open palm, with no clean line anywhere"):
            self.assertFalse(mark.in_scope(text, [self_feature()], {}), text)

    def test_a_face_claim_without_a_cheek_is_out_of_scope(self):
        # s003 / laozhou: no cheeked mark exists on this character.
        text = "his face keeps its single set of features with no mark added"
        self.assertFalse(mark.in_scope(text, [self_feature()], {}))

    def test_a_cheek_that_keeps_no_mark_is_in_scope(self):
        # s007: the negative is the side claim.
        text = "the cheek shown to camera keeps no mark"
        self.assertTrue(mark.in_scope(text, [self_feature()], {}))

    def test_a_cheek_described_as_bare_skin_is_in_scope(self):
        text = "that cheek is smooth bare skin, unbroken and even in tone"
        self.assertTrue(mark.in_scope(text, [self_feature()], {}))

    def test_a_named_mark_is_in_scope_without_any_cheek_word(self):
        text = "one old pale healed scar running from below the eye toward the jaw"
        self.assertTrue(mark.in_scope(text, [self_feature()], {}))

    def test_s010_is_not_blocked_for_a_facing_it_cannot_use(self):
        findings = mark.audit(
            "Water runs down his forehead and along his cheeks and jaw. Both of his bare hands "
            "are raised to his chest, square to the lens with no mark of any kind anywhere on it.",
            [self_feature()], "ep05_s010", None)
        self.assertEqual(findings, [])


def self_feature():
    return {"side": "left", "noun": "scar", "path": "running from below the eye toward the jaw"}


if __name__ == "__main__":
    unittest.main()
