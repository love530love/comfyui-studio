import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "short-drama-pipeline" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import gpu_preflight as pre

# Measured on this box: nvidia-smi returns one row per GPU; the compute-apps table on this
# driver reports used_memory as [N/A], so the decision must not depend on per-pid bytes.
USED = "882 MiB\n"
TOTAL = "24576 MiB\n"
APPS = """37456, [N/A]
19388, [N/A]
"""


class ParseTests(unittest.TestCase):
    def test_parses_mib_rows(self):
        self.assertEqual(pre.parse_mib(USED), 882)

    def test_parses_kib_rows(self):
        self.assertEqual(pre.parse_mib("1024 KiB\n"), 1)

    def test_parses_bare_numbers(self):
        self.assertEqual(pre.parse_mib("882\n"), 882)

    def test_unparseable_output_is_not_read_as_zero(self):
        with self.assertRaises(pre.PreflightError):
            pre.parse_mib("nan\n")

    def test_parses_compute_app_pids(self):
        self.assertEqual(pre.parse_pids(APPS), [37456, 19388])

    def test_empty_app_table_means_no_holder(self):
        self.assertEqual(pre.parse_pids("\n"), [])


class DecideTests(unittest.TestCase):
    def test_free_vram_above_need_is_go(self):
        # 882 MiB pre-used is where every successful ep02-ep05 take started; it must not be refused.
        d = pre.decide(total_mib=24576, used_mib=882, need_mib=23000, headroom_mib=512)
        self.assertEqual(d["verdict"], "go")
        self.assertEqual(d["free_mib"], 23694)

    def test_a_foreign_holder_blocks_the_run(self):
        # ep05 s001/s003/s007/s008: llama-server held the card, the driver waited 2400s and
        # never said why. The preflight has to refuse up front with the numbers.
        d = pre.decide(total_mib=24576, used_mib=12000, need_mib=23000, headroom_mib=512)
        self.assertEqual(d["verdict"], "refuse")
        self.assertIn("12000", d["reason"])
        self.assertIn("23000", d["reason"])

    def test_headroom_is_part_of_the_requirement(self):
        without = pre.decide(total_mib=24576, used_mib=0, need_mib=24000, headroom_mib=0)
        with_gap = pre.decide(total_mib=24576, used_mib=0, need_mib=24000, headroom_mib=600)
        self.assertEqual(without["verdict"], "go")
        self.assertEqual(with_gap["verdict"], "refuse")

    def test_holders_are_reported_whatever_the_verdict(self):
        d = pre.decide(total_mib=24576, used_mib=882, need_mib=23000, headroom_mib=512,
                       pids=[19388])
        self.assertEqual(d["holders"], [19388])
        self.assertEqual(d["verdict"], "go")


if __name__ == "__main__":
    unittest.main()
