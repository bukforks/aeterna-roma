#!/usr/bin/env python3
"""scripts/lift/verify_native.py without a run: the harnesses' lines it reads, live.exe's report lines, the rules of
(a) on the repository's ledger rows, (d) on a replay record, and check's rules on an admission record over a
checkout made here (its files and ledger rows made up here, not the repository's).

The harness lines are the forms port/native/test_native32.c and test_native64.c print (the randomised lines copied
from a check_native.py run of 2026-12-01); the report lines the forms port/lifted_live/live_main.c prints. Their
numbers are not a record of any run.
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import verify_native as vn  # noqa: E402

RANDOM_ORIGINAL = """ok       original
    0x1156a650: 20000 cases, 0 mismatches, 18046 compared (14641 ran blocks: 961941 blocks), 1954 delegated (434 plan_make=0)
    0x1018ce70: 20000 cases, 0 mismatches, 15435 compared (1751 no rows), 4565 delegated (970 ST7 in use)
"""
RANDOM_LIFTED = """    0x1156a650: 20000 cases, 0 mismatches, 211 handed to the lifted body, 13492 wrote memory
    0x1018ce70: 20000 cases, 2 mismatches, 5325 handed to the lifted body, 2655 wrote memory
"""
RECORDED = """recorded 0x1156a650: 5 cases, 0 mismatches, 4 compared, 1 handed back to the lifted body, 5 at their own addresses, 0 moved, 0 not mapped
RESULT original recorded 1156a650 cases=5 mismatches=0 compared=4 handed_back=1 own=5 moved=0 unmapped=0 image_differs=0 with_blocks=4 blocks=96 grows=0 appends=0
RESULT lifted recorded 1018ce70 cases=7 mismatches=0 handed_back=2 unmapped=0 image_differs=0
"""
REPORT = ("[t] native stand-ins: on\n"
          "native stand-ins:             on: 1156a650 ran 12, handed back 1; 1018ce70 ran 345, handed back 6; "
          "1156d710 ran 40, handed back 2 (calls at their entry while on)\n"
          "native 1156d710 runs:         ended 30 at the last row, 9 at a push the array grows for, 0 at a push the checks "
          "refused, 1 at a count the checks refused; 5000 texels read, 77 pushes made\n"
          "native capture:               1156a650 13 calls, 10 recorded, 3 not recorded; 1018ce70 351 calls, 300 recorded, "
          "0 not recorded; 1156d710 42 calls, 42 recorded, 0 not recorded; X:\\c.bin\n")
INVENTORY_COLUMNS = "address\tbytes_sha256\tlift_sha256\tstatus\tmode\ttrials\tmatched\tinsn_total\tinsn_covered\textra\tinsn_static\tinsn_covered_static\tnote\n"
HOT_COLUMNS = "address\tsource\tform\tlive_sha256\tchecked_sha256\tstatus\tmode\ttrials\tmatched\tinsn_total\tinsn_covered\tledger_insn_covered\textra\tnote\n"


class LinesTest(unittest.TestCase):
    def test_randomised_lines(self):
        o, l = vn.parse_random(RANDOM_ORIGINAL), vn.parse_random(RANDOM_LIFTED)
        self.assertEqual(o["1156a650"], {"cases": 20000, "mismatches": 0, "compared": 18046, "delegated": 1954})
        self.assertEqual(l["1018ce70"], {"cases": 20000, "mismatches": 2, "handed_back": 5325})

    def test_recorded_lines(self):
        r = vn.parse_recorded(RECORDED)
        self.assertEqual(set(r), {("original", "1156a650"), ("lifted", "1018ce70")})
        self.assertEqual(r[("original", "1156a650")]["compared"], 4)
        self.assertEqual(r[("lifted", "1018ce70")], {"cases": 7, "mismatches": 0, "handed_back": 2, "unmapped": 0, "image_differs": 0})

    def test_report_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "run.txt").write_text(REPORT, encoding="utf-8")
            got = vn.run_lines(Path(tmp))
        self.assertEqual(got["native"], {"mode": "on", "1156a650": {"ran": 12, "handed_back": 1},
                                         "1018ce70": {"ran": 345, "handed_back": 6}, "1156d710": {"ran": 40, "handed_back": 2}})
        self.assertEqual(got["capture"]["1156a650"], {"calls": 13, "recorded": 10, "not_recorded": 3})
        self.assertEqual(got["capture"]["1156d710"], {"calls": 42, "recorded": 42, "not_recorded": 0})

    def test_the_rules_admitted_json_quotes(self):
        rules = vn.__doc__.split("\n\n")[1].strip()
        self.assertTrue(rules.startswith("A stand-in is admitted when"))
        self.assertIn("(d) replay", rules)

    def test_lf_sha256_ignores_crlf(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            a.write_bytes(b"x\r\ny\r\n")
            b.write_bytes(b"x\ny\n")
            self.assertEqual(vn.lf_sha256(a), vn.lf_sha256(b))


class TrialRulesTest(unittest.TestCase):
    def harness(self) -> dict:
        row = {"cases": 9, "mismatches": 0, "unmapped": 0, "image_differs": 0}
        return {"original": {"random": {"1156a650": {"cases": 100, "mismatches": 0}}, "recorded": {"1156a650": {**row, "compared": 7}}},
                "lifted": {"random": {"1156a650": {"cases": 100, "mismatches": 0}}, "recorded": {"1156a650": dict(row)}}}

    def test_clean_counts_admit(self):
        self.assertEqual(vn.trial_problems("1156a650", self.harness(), 100, True), [])

    def test_each_failure_is_named(self):
        for side, part, key, value in (("lifted", "random", "mismatches", 1), ("original", "random", "cases", 99),
                                       ("original", "recorded", "unmapped", 1), ("lifted", "recorded", "mismatches", 3),
                                       ("original", "recorded", "compared", 0), ("lifted", "recorded", "cases", 8)):
            h = self.harness()
            h[side][part]["1156a650"][key] = value
            self.assertTrue(vn.trial_problems("1156a650", h, 100, True), (side, part, key))

    def test_no_recorded_result_fails(self):
        h = self.harness()
        del h["lifted"]["recorded"]["1156a650"]
        self.assertIn("lifted: no result on the recorded calls", vn.trial_problems("1156a650", h, 100, True))


class LedgerTest(unittest.TestCase):
    def test_repository_rows_of_the_stand_ins(self):
        for entry in vn.native_entries():
            rows = vn.ledger_rows(entry)
            self.assertEqual(vn.ledger_problems(rows), [], hex(entry))

    def test_unverified_or_inexact_rows_fail(self):
        rows = vn.ledger_rows(0x1156A650)
        bad = copy.deepcopy(rows)
        bad["inventory"]["status"] = "mismatch"
        self.assertTrue(vn.ledger_problems(bad))
        bad = copy.deepcopy(rows)
        bad["hot"]["form"] = "no-atomic"
        self.assertTrue(vn.ledger_problems(bad))
        self.assertTrue(vn.ledger_problems({"inventory": None, "hot": rows["hot"]}))


def identity(**over) -> dict:
    sides = {name: {"verdict": "ended", "clean": True, "desync": False, "lifted_dll_sha256": "d" * 64,
                    "native": {"mode": name, "1156a650": {"ran": 5 if name == "on" else 0, "handed_back": 0},
                               "1018ce70": {"ran": 9 if name == "on" else 0, "handed_back": 1},
                               "1156d710": {"ran": 3 if name == "on" else 0, "handed_back": 0}},
                    "capture": {"1156a650": {"calls": 5, "recorded": 5, "not_recorded": 0},
                                "1018ce70": {"calls": 9, "recorded": 9, "not_recorded": 0},
                                "1156d710": {"calls": 3, "recorded": 3, "not_recorded": 0}} if name == "off" else None}
             for name in ("off", "on")}
    r = {"ticks": {"a": vn.TICKS, "b": vn.TICKS, "both": vn.TICKS, "identical": vn.TICKS, "one_side_only": [], "differing": 0},
         "conditions": {"same": True, "different": [], "not_recorded": []}, "sides": sides}
    r.update(over)
    return r


class IdentityTest(unittest.TestCase):
    def test_identical_runs(self):
        self.assertEqual(vn.identity_problems(identity()), [])

    def test_failures(self):
        r = identity()
        r["ticks"]["identical"] = vn.TICKS - 1
        r["ticks"]["differing"] = 1
        self.assertTrue(vn.identity_problems(r))
        r = identity()
        r["sides"]["on"]["native"]["1018ce70"]["ran"] = 0
        self.assertIn("on run: 1018ce70 never ran natively", vn.identity_problems(r))
        r = identity()
        r["sides"]["on"]["lifted_dll_sha256"] = "e" * 64
        self.assertIn("the two runs are of different builds (lifted.dll)", vn.identity_problems(r))
        r = identity()
        r["sides"]["off"]["native"]["mode"] = "on"
        self.assertTrue(vn.identity_problems(r))
        r = identity(conditions={"same": False, "different": ["replay"], "not_recorded": []})
        self.assertTrue(vn.identity_problems(r))


class CheckRecordTest(unittest.TestCase):
    """check's rules over a checkout made in a temporary folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "scripts" / "lift").mkdir(parents=True)
        (self.root / "scripts" / "lift" / "live_ops.py").write_text("NATIVE = frozenset({0x1156A650})\n", encoding="utf-8")
        (self.root / "port" / "native").mkdir(parents=True)
        for name in (*vn.COMMON, vn.CORES[0x1156A650], *vn.HARNESS):
            (self.root / name).write_bytes(f"/* {name} */\n".encode())
        self.ledgers = self.root / "port" / "lifted"
        self.ledgers.mkdir()
        (self.ledgers / "ledger_part1.tsv").write_text(INVENTORY_COLUMNS, encoding="ascii")
        (self.ledgers / "ledger_part2.tsv").write_text(
            INVENTORY_COLUMNS + f"1156a650\t{'b' * 64}\t{'c' * 64}\tverified\tfast\t15\t15\t521\t421\t2\t521\t421\t-\n", encoding="ascii")
        (self.ledgers / vn.HOT_LEDGER).write_text(
            HOT_COLUMNS + f"1156a650\tinventory\texact\t{'e' * 64}\t{'e' * 64}\tverified\tfast\t15\t15\t521\t421\t421\t2\t-\n", encoding="ascii")
        h = TrialRulesTest().harness()
        self.record = {
            "functions": [{"entry": "1156a650", "sources": vn.sources(0x1156A650, self.root),
                           "ledger": vn.ledger_rows(0x1156A650, self.ledgers),
                           "built": {"core_lift_sha256": "c" * 64, "hot_live_sha256": "e" * 64},
                           "original": {"randomised": h["original"]["random"]["1156a650"], "recorded": h["original"]["recorded"]["1156a650"]},
                           "lifted": {"randomised": h["lifted"]["random"]["1156a650"], "recorded": h["lifted"]["recorded"]["1156a650"]},
                           "replay": {"on": {"ran": 5, "handed_back": 0}}}],
            "trials": {"randomised_per_function": 100},
            "replay": {k: v for k, v in identity().items() if k in ("ticks", "sides")} | {"conditions_same": True}}

    def tearDown(self):
        self.tmp.cleanup()

    def problems(self, record=None) -> list[str]:
        return vn.check_record(record or self.record, self.root, self.ledgers)

    def test_admitted_checkout_passes(self):
        self.assertEqual(self.problems(), [])

    def test_a_changed_source_fails(self):
        (self.root / vn.CORES[0x1156A650]).write_bytes(b"/* changed */\n")
        self.assertEqual(self.problems(), [f"1156a650: changed since its admission: {vn.CORES[0x1156A650]}"])

    def test_a_crlf_working_copy_does_not(self):
        path = self.root / vn.COMMON[0]
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(self.problems(), [])

    def test_a_new_stand_in_is_not_admitted(self):
        (self.root / "scripts" / "lift" / "live_ops.py").write_text("NATIVE = frozenset({0x1156A650, 0x1018CE70})\n", encoding="utf-8")
        (self.root / vn.CORES[0x1018CE70]).write_text("/* core */\n", encoding="utf-8")
        self.assertIn("1018ce70: in live_ops.NATIVE, not admitted", self.problems())

    def test_a_changed_ledger_row_fails(self):
        path = self.ledgers / vn.HOT_LEDGER
        path.write_text(path.read_text(encoding="ascii").replace("e" * 64, "f" * 64), encoding="ascii")
        self.assertIn("1156a650: its ledger rows are not the ones admitted", self.problems())

    def test_counts_that_do_not_admit_fail(self):
        r = json.loads(json.dumps(self.record))
        r["functions"][0]["lifted"]["recorded"]["mismatches"] = 1
        self.assertTrue(self.problems(r))
        r = json.loads(json.dumps(self.record))
        r["replay"]["ticks"]["identical"] = 300
        self.assertTrue(self.problems(r))
        r = json.loads(json.dumps(self.record))
        r["functions"][0]["built"]["hot_live_sha256"] = "0" * 64
        self.assertTrue(self.problems(r))


if __name__ == "__main__":
    unittest.main()
