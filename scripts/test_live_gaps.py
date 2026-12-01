"""scripts/lift/live_verify.py live-gaps on synthetic input: no game image, compiler, batch result or live run needed.

A live.exe --cov-out file (port/lifted_live/live_main.c, cov_write) lists, for every function that ran, an F line with
its instruction count, the number it executed and the bitmap in the trial runner's bit order (bit k = byte k / 8,
bit k % 8 = the k-th instruction in ascending address order), then an E line with the times it was entered; its
header line repeats the report's "functions executed" and "distinct instructions reached". The reader must return
exactly those bitmaps and refuse a file whose lines do not hold together. The live C of a relifted function is
compared with the checked C instruction by instruction (its labelled lines), the runner's probe calls left out.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lift"))

HEAD = ("# live.exe --cov-out; bitmaps as the trial runner's coverage file (docs/lifted_tier.md)\n"
        "# functions executed 3 of 93107; distinct instructions reached 10 of 6839732\n")
# 10004c00: 7 instructions, all executed; 10004c20: 10 instructions, 0, 1 and 9 executed (0b10_0000_0011 = 03 02);
# no instruction ran in 10006000 but it was entered (a native stand-in leaves its bytes alone).
BODY = ("F 10004c00 7 7 7f\nE 10004c00 3\n"
        "F 10004c20 10 3 0302\nE 10004c20 78\n"
        "F 10006000 4 0 00\nE 10006000 5\n")


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text, encoding="ascii", newline="\n")
    return path


class LiveGapsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import live_verify
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            raise unittest.SkipTest(f"live_verify does not import: {error}")
        cls.lv = live_verify

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def test_reads_bitmaps_in_the_trial_runners_bit_order(self):
        cov, head = self.lv.read_live_cov(write(self.dir, "cov.txt", HEAD + BODY))
        self.assertEqual(cov, {0x10004c00: (7, 0x7f, 3), 0x10004c20: (10, 0b10_0000_0011, 78), 0x10006000: (4, 0, 5)})
        self.assertEqual(head, {"functions": 3, "functions_linked": 93107, "instructions": 10,
                                "instructions_linked": 6839732})
        self.assertEqual(self.lv.cov_totals(cov), (3, 10))

    def test_totals_count_entered_functions_and_executed_instructions(self):
        cov, _ = self.lv.read_live_cov(write(self.dir, "cov.txt", HEAD + "F 10005000 2 1 01\nE 10005000 0\n"
                                             "F 10004c00 7 7 7f\nE 10004c00 3\n"))
        self.assertEqual(self.lv.cov_totals(cov), (1, 8))  # the wrapped count is no entered function

    def test_refuses_lines_that_do_not_hold_together(self):
        bad = {"a count the bitmap does not have": "F 10004c00 7 6 7f\nE 10004c00 3\n",
               "a bit past the last instruction": "F 10004c00 7 8 ff\nE 10004c00 3\n",
               "an E line of another function": "F 10004c00 7 7 7f\nE 10004c20 3\n",
               "an F line without its E line": "F 10004c00 7 7 7f\n",
               "two F lines": "F 10004c00 7 7 7f\nF 10004c20 10 3 0302\nE 10004c20 78\n"}
        for what, body in bad.items():
            with self.subTest(what), self.assertRaises(ValueError):
                self.lv.read_live_cov(write(self.dir, "cov.txt", HEAD + body))
        with self.assertRaises(ValueError):
            self.lv.read_live_cov(write(self.dir, "cov.txt", BODY))  # no totals line

    def test_a_function_without_instructions(self):
        cov, _ = self.lv.read_live_cov(write(self.dir, "cov.txt", HEAD + "F 10007000 0 0 -\nE 10007000 1\n"))
        self.assertEqual(cov, {0x10007000: (0, 0, 1)})

    def test_live_texts_are_read_from_the_shards(self):
        core = self.dir / "core"
        core.mkdir()
        f1 = "void atomic_10001000(lift_ctx *c) {\ndispatch:\n    switch (c->eip) {\n    }\nL_10001000: LIFT_I(0x10001000u, 0) x;\n}\n"
        f2 = "void lifted_10002000(lift_ctx *c) {\nL_10002000: LIFT_I(0x10002000u, 0) y;\n}\n"
        f3 = "void probed_10003000(lift_ctx *c) {\nL_10003000: LIFT_I(0x10003000u, 0) live_probe_hit(c, 0u); z;\n}\n"
        write(core, "live_extra_00.c", '#include "batch.h"\n' + f1 + "\n" + f2)
        write(core, "live_extra_table.c", "void lifted_10009000(lift_ctx *c) {\n}\n")  # not a shard
        write(core, "live_probes.c", "const uint32_t live_probe_count = 1u;\n" + f3)
        self.assertEqual(self.lv.live_texts(core), {0x10001000: f1, 0x10002000: f2, 0x10003000: f3})

    def test_differing_lines_are_the_live_only_instructions(self):
        checked = ("void lifted_10001000(lift_ctx *c) {\n"
                   "L_10001000: LIFT_I(0x10001000u, 0) a;\n"
                   "L_10001003: LIFT_I(0x10001003u, 1) lift_thunk_call(c);\n"
                   "L_10001008: LIFT_I(0x10001008u, 2) b;\n}\n")
        live = (checked.replace("void lifted_", "void atomic_").replace("lift_thunk_call(c);", "c->r[0] = 1;")
                .replace("LIFT_I(0x10001008u, 2) ", "LIFT_I(0x10001008u, 2) live_probe_hit(c, 1u); "))
        addrs = [0x10001000, 0x10001003, 0x10001008]
        self.assertEqual(self.lv.differing(live, checked, addrs), 0b010)
        self.assertEqual(self.lv.differing(checked, checked, addrs), 0)
        self.assertEqual(self.lv.first_bits(0b101, addrs), ["10001000", "10001008"])
        self.assertEqual(self.lv.first_bits(0b110, None, 1), ["#1"])

    def test_replay_differences(self):
        rows = {1: ({"insn_covered": 5}, "d"), 2: ({"insn_covered": 7}, "d")}
        ledger = {1: {"insn_covered": "5"}, 2: {"insn_covered": "6"}}
        self.assertEqual(self.lv.replay_differences(rows, ledger, [1, 2, 3]), [(2, 7, 6)])


if __name__ == "__main__":
    unittest.main()
