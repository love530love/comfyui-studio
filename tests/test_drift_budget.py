"""Drift-budget ledger (F147).

The regression this file exists for: a shot's numeric tolerance lives in prose
(`shotlist/epNN.yaml` → `acceptance: ["横摇 ≤1.25x，不越轴"]`) while the ruler that
measures it lives in a script whose thresholds are CLI defaults. Nothing binds the two,
so "G4 passed" cannot be traced back to "which tolerance was in force", and a variable
with no ruler at all disappears instead of being reported as uninstrumented. ep05 s007 is
the worked case: `h3_frame_match.py` measured 1.696x framing drift that two other gates
had already passed.

Every test below names the code change that would break it.
"""
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "drift_budget.py"

spec = importlib.util.spec_from_file_location("drift_budget_mod", SCRIPT)
db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db)


def frame_match_evidence(shot="ep05_s007", verdict="kept", scale=1.0012, tol=None):
    root = {"probe_frames": [2, 30, 60], "shots": [{"shot": shot, "verdict": verdict,
                                                    "probes": [{"frame": 30, "scale": scale,
                                                               "rot_deg": 0.1, "inliers": 400}]}]}
    if tol is not None:
        root["tolerances"] = tol
    return root


class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, obj):
        p = self.dir / name
        p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return str(p)

    # --- the four ways a "pass" can be fake -----------------------------------

    def test_unbound_variable_is_not_a_pass(self):
        """If evaluating a variable to a default PASS, an empty `ruler` reads PASS — it must read UNBOUND."""
        rows = db.assess_shot("ep05_s015", {"framing": {}}, {})
        self.assertEqual(rows["framing"]["verdict"], "UNBOUND")

    def test_unmeasured_is_not_a_pass(self):
        """If `unmeasured` were folded into the FAIL bucket by omission only, the count is right but the
        reason is lost; if it were left in PASS_WORDS the F28 hole reopens."""
        ev = {"framing": {"h3_frame_match": frame_match_evidence(verdict="unmeasured")}}
        rows = db.assess_shot("ep05_s007", {"framing": {"ruler": "h3_frame_match"}}, ev)
        self.assertEqual(rows["framing"]["verdict"], "UNMEASURED")

    def test_missing_evidence_is_not_a_pass(self):
        """If a shot absent from the gate report fell through to PASS, a gate that never ran would clear."""
        rows = db.assess_shot("ep05_s007", {"framing": {"ruler": "h3_frame_match"}}, {})
        self.assertEqual(rows["framing"]["verdict"], "NO_EVIDENCE")

    def test_loosened_ruler_threshold_is_tool_drift(self):
        """If pinned tolerances were advisory, passing a run that used --max-scale-dev 0.5 against a
        budget pinned at 0.05 would read PASS."""
        ev = {"framing": {"h3_frame_match": frame_match_evidence(
            tol={"max_scale_dev": 0.5, "max_rot_dev": 1.0, "min_inliers": 100, "spread_tol": 0.1})}}
        budget = {"framing": {"ruler": "h3_frame_match",
                              "pinned": {"max_scale_dev": 0.05, "max_rot_dev": 1.0,
                                         "min_inliers": 100, "spread_tol": 0.1}}}
        rows = db.assess_shot("ep05_s007", budget, ev)
        self.assertEqual(rows["framing"]["verdict"], "TOOL_DRIFT")
        self.assertTrue(any("max_scale_dev" in w for w in rows["framing"]["why"]), rows["framing"]["why"])

    def test_pinned_but_unrecorded_counts_as_tool_drift(self):
        """If an evidence file lacking `tolerances` were treated as agreeing, the pin could never fail."""
        ev = {"framing": {"h3_frame_match": frame_match_evidence()}}
        budget = {"framing": {"ruler": "h3_frame_match", "pinned": {"max_scale_dev": 0.05}}}
        rows = db.assess_shot("ep05_s007", budget, ev)
        self.assertEqual(rows["framing"]["verdict"], "TOOL_DRIFT")

    # --- the positive control: the instrument must see a real drift ------------

    def test_positive_control_sees_the_s007_drift_and_passes_the_clean_shot(self):
        """A ruler that cannot distinguish 1.696x from 1.0012 measures nothing; if the tolerance compare
        inverted or clamped, both assertions here collapse to one verdict."""
        budget = {"framing": {"ruler": "h3_frame_match", "tol": {"scale": [0.95, 1.05]}}}
        drifted = db.assess_shot("ep05_s007", budget,
                                 {"framing": {"h3_frame_match": frame_match_evidence(
                                     verdict="reframed", scale=1.696)}})
        clean = db.assess_shot("ep05_s007", budget,
                               {"framing": {"h3_frame_match": frame_match_evidence(scale=1.0012)}})
        self.assertEqual(drifted["framing"]["verdict"], "FAIL")
        self.assertAlmostEqual(drifted["framing"]["residual"], 0.646, places=3)
        self.assertEqual(clean["framing"]["verdict"], "PASS")

    def test_over_budget_blocks_and_clean_shot_does_not(self):
        """If `max_drift` were ignored, the rollup would report PASS for a shot carrying failures."""
        shots = [{"id": "ep05_s007", "budget": {"max_drift": 0,
                                                "framing": {"ruler": "h3_frame_match",
                                                            "tol": {"scale": [0.95, 1.05]}}}},
                 {"id": "ep05_s010", "budget": {"max_drift": 1,
                                                "framing": {"ruler": "h3_frame_match"}}}]
        ev = {"ep05_s007": {"framing": {"h3_frame_match": frame_match_evidence(
                verdict="reframed", scale=1.696)}},
              "ep05_s010": {"framing": {"h3_frame_match": frame_match_evidence(
                verdict="reframed", scale=1.696)}}}
        out = db.build_ledger(shots, ev)
        by = {r["shot"]: r for r in out["shots"]}
        self.assertEqual(by["ep05_s007"]["status"], "OVER_BUDGET")
        self.assertEqual(by["ep05_s010"]["status"], "WITHIN_BUDGET")

    def test_shot_without_budget_is_recorded_not_silently_skipped(self):
        """If shots lacking a `budget:` block were filtered out, the ledger would read as full coverage."""
        out = db.build_ledger([{"id": "ep05_s001"}], {})
        self.assertEqual(out["shots"][0]["status"], "NO_BUDGET")
        self.assertEqual(out["summary"]["no_budget"], 1)

    def test_cli_writes_json_and_md_and_exit_code(self):
        """If the exit code stayed 0 on a blocking ledger, the gate could not be wired into G5."""
        shot = self.write("frame_match.json", frame_match_evidence(verdict="reframed", scale=1.696))
        out_json = str(self.dir / "ledger.json")
        out_md = str(self.dir / "ledger.md")
        shots = [{"id": "ep05_s007", "budget": {"max_drift": 0,
               "framing": {"ruler": "h3_frame_match", "tol": {"scale": [0.95, 1.05]}}}}]
        import yaml
        sl = self.dir / "ep05.yaml"
        sl.write_text(yaml.safe_dump(shots, allow_unicode=True), encoding="utf-8")
        rc = db.main([str(sl), "--gates", f"h3_frame_match={shot}",
                      "--out-json", out_json, "--out-md", out_md])
        self.assertEqual(rc, 1)
        self.assertIn("OVER_BUDGET", Path(out_json).read_text(encoding="utf-8"))
        self.assertIn("ep05_s007", Path(out_md).read_text(encoding="utf-8"))


    def test_real_shotlist_nesting_and_take_suffix_are_understood(self):
        """If shots were only read off a bare list, or `ep05_s007_h3` never folded to `ep05_s007`,
        the tool would report shots=0 against the factory's own ep05.yaml and look clean."""
        doc = {"episode": 5, "scenes": [{"shots": [{"id": "ep05_s007",
                "budget": {"max_drift": 0, "framing": {"ruler": "h3_frame_match",
                                                       "tol": {"scale": [0.95, 1.05]}}}}]}]}
        root = {"shots": [{"shot": "ep05_s007_h3", "verdict": "reframed",
                           "probes": [{"frame": 30, "scale": 1.696}]}]}
        out = db.build_ledger(db.iter_shots(doc), {"ep05_s007": {"framing": {"h3_frame_match": root}}})
        self.assertEqual([r["shot"] for r in out["shots"]], ["ep05_s007"])
        self.assertEqual(out["shots"][0]["vars"]["framing"]["verdict"], "FAIL")
        self.assertEqual(out["shots"][0]["vars"]["framing"]["take"], "ep05_s007_h3")

    def test_two_takes_in_one_report_are_not_resolved_by_luck(self):
        """If folding picked the first or the best row, a re-shoot that fixed the shot could be masked
        by an old failing take (or the reverse) with nothing saying so."""
        root = {"shots": [{"shot": "ep05_s007_take1", "verdict": "reframed",
                           "probes": [{"frame": 30, "scale": 1.696}]},
                          {"shot": "ep05_s007_take2", "verdict": "kept",
                           "probes": [{"frame": 30, "scale": 1.001}]}]}
        rows = db.assess_shot("ep05_s007", {"framing": {"ruler": "h3_frame_match"}},
                              {"framing": {"h3_frame_match": root}})
        self.assertEqual(rows["framing"]["verdict"], "AMBIGUOUS_TAKE")
        self.assertEqual(sorted(rows["framing"]["takes"]), ["ep05_s007_take1", "ep05_s007_take2"])
        single = db.assess_shot("ep05_s007", {"framing": {"ruler": "h3_frame_match", "take": "take2"}},
                               {"framing": {"h3_frame_match": root}})
        self.assertEqual(single["framing"]["verdict"], "PASS")


class Console(unittest.TestCase):
    """F54 recurring inside this very tool: the ledger body is Chinese, and on a redirected Windows
    stdout Python falls back to cp1252, so `print` raised UnicodeEncodeError on the line that names the
    over-budget shot. Both windows CI legs caught it (ubuntu passed, so it is not a locale accident);
    a local `-X utf8` run hides it. If `emit` were dropped, the first assertion dies in the tool that is
    supposed to report the failure; if the fallback were unconditional, ASCII lines would leave the
    console in a different encoding than the caller expects."""

    def test_chinese_ledger_lines_survive_a_cp1252_stdout(self):
        buf = io.BytesIO()
        stream = io.TextIOWrapper(buf, encoding="cp1252", errors="strict")
        with contextlib.redirect_stdout(stream):
            db.emit("| ep05_s007 | OVER_BUDGET | framing | FAIL | 最坏偏离 0.646 出容差 |")
        stream.flush()
        self.assertIn("OVER_BUDGET", buf.getvalue().decode("utf-8"))

    def test_ascii_lines_still_use_the_console_encoding(self):
        buf = io.BytesIO()
        stream = io.TextIOWrapper(buf, encoding="cp1252", errors="strict")
        with contextlib.redirect_stdout(stream):
            db.emit("shots=1 over_budget=1 within_budget=0 no_budget=0")
        stream.flush()
        self.assertEqual(buf.getvalue().decode("cp1252").strip(),
                         "shots=1 over_budget=1 within_budget=0 no_budget=0")


if __name__ == "__main__":
    unittest.main()
