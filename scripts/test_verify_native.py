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


# battle_ticks.py bench's lines in the form it prints them (numbers made up)
BENCH = """times from live.exe's start (by summary.json's started_at and line_times.tsv):
  tick 0 logged at 118.9 s; first frame (TIME TO FIRST FRAME line) at 215.7 s; tick 387 logged at 230.6 s
  conflict phase: MANAGER::set_battle_phase 7 at tick 276, logged at 213.0 s
ticks (--from-tick) 280-387: 107 ticks in 13.0 s, 8.226 ticks a second; tick to tick: median 0.099 s, longest 0.252 s
frames 150-250 (the [fps] lines in that span): 10.52 frames a second over 9.5 s
foreground: live.exe's window in the foreground at 38 of 38 looks (every 3 s from the first tick log); in front from 119.1 s
machine: the run had every live-run slot (summary.json live_slot: exclusive)
"""


def measured_run(side: str, pair: int, **over) -> dict:
    """A run of measure's record that passes its rules (numbers made up)."""
    run = {"side": side, "pair": pair, "verdict": "reached tick 387", "clean": True, "desync": False, "display_mode_changed": "",
           "live_slot": "exclusive", "live_exe_sha256": "e" * 64, "lifted_dll_sha256": "d" * 64, "in_front": [30, 30],
           "presented": 300, "occluded": 0, "skipped": ["1018ce70"] if side == "off" else [],
           "native": {"mode": "on", "1018ce70": {"ran": 0 if side == "off" else 500, "handed_back": 0}},
           "ticks": {"a": 388, "b": 388, "both": 388, "identical": 388, "differing": 0, "first_difference": None},
           "conditions": {"same": True, "different": [], "not_recorded": []},
           "load_s": 60.0, "last_tick_s": 190.0, "ticks_per_s": 8.0, "fps": 10.0, "bench_exit": 0}
    run.update(over)
    return run


class MeasureTest(unittest.TestCase):
    def record(self, runs: list[dict]) -> dict:
        return {"entry": "1018ce70", "runs": runs, "window": vn.window_of(runs)}

    def test_order_alternates(self):
        self.assertEqual(vn.measure_order(3), [("on", 1), ("off", 1), ("off", 2), ("on", 2), ("on", 3), ("off", 3)])
        self.assertEqual(vn.measure_label(0x1018CE70, "off", 2), "measure_1018ce70_off_2")

    def test_live_args_of_each_side(self):
        self.assertEqual(vn.measure_args(0x1018CE70, "off", False), ["--live-args", "--native-skip 1018ce70"])
        self.assertEqual(vn.measure_args(0x1018CE70, "on", False), [])
        self.assertEqual(vn.measure_args(0x1156D710, "on", True), ["--live-args", "--native-on 1156d710"])
        self.assertEqual(vn.measure_args(0x1156D710, "off", True), ["--live-args", "--native-skip 1156d710"])

    def test_default_off_from_live_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "port" / "lifted_live").mkdir(parents=True)
            (Path(tmp) / "port" / "lifted_live" / "live_main.c").write_text(
                "static const uint32_t g_native_default_off[] = {0x1156d710u, 0x11357E10u};\n", encoding="utf-8")
            self.assertEqual(vn.default_off(Path(tmp)), {0x1156D710, 0x11357E10})

    def test_bench_lines(self):
        f = vn.bench_figures(BENCH)
        self.assertEqual((f["tick0_s"], f["first_frame_s"], f["load_s"], f["last_tick"], f["last_tick_s"]), (118.9, 215.7, 96.8, 387, 230.6))
        self.assertEqual((f["from_tick"], f["ticks"], f["ticks_per_s"], f["tick_median_s"]), (280, 107, 8.226, 0.099))
        self.assertEqual((f["frames"], f["fps"]), (100, 10.52))
        self.assertIsNone(vn.bench_figures("no tick logs in x")["ticks_per_s"])

    def test_alternating_clean_runs_pass(self):
        runs = [measured_run(s, k) for s, k in vn.measure_order(2)]
        self.assertEqual(vn.measure_problems(self.record(runs)), [])
        behind = [measured_run(s, k, in_front=[0, 30]) for s, k in vn.measure_order(2)]
        self.assertEqual(vn.window_of(behind), "behind another window at every look of every run")
        self.assertEqual(vn.measure_problems(self.record(behind)), [])

    def test_each_failure_is_named(self):
        for change, words in ((dict(occluded=3), "DXGI_STATUS_OCCLUDED"), (dict(live_slot="shared"), "not the machine to itself"),
                              (dict(display_mode_changed="3840x2160 -> 2560x1440"), "display mode"),
                              (dict(display_mode_changed=None), "display mode"), (dict(clean=False), "clean False"),
                              (dict(ticks={"a": 388, "b": 388, "both": 388, "identical": 387, "differing": 1}), "387 of its 388"),
                              (dict(conditions={"same": False, "different": ["replay"], "not_recorded": []}), "conditions"),
                              (dict(lifted_dll_sha256="f" * 64), "different builds"), (dict(in_front=[20, 30]), "window"),
                              (dict(fps=None), "no fps"), (dict(native={"mode": "off"}), "stand-ins off")):
            runs = [measured_run("on", 1), measured_run("off", 1, **change)]
            problems = vn.measure_problems(self.record(runs))
            self.assertTrue(any(words in p for p in problems), (change, problems))
        off_ran = [measured_run("on", 1), measured_run("off", 1, native={"mode": "on", "1018ce70": {"ran": 4}})]
        self.assertTrue(any("ran natively 4 times" in p for p in vn.measure_problems(self.record(off_ran))))
        on_idle = [measured_run("on", 1, native={"mode": "on", "1018ce70": {"ran": 0}}), measured_run("off", 1)]
        self.assertTrue(any("never ran natively" in p for p in vn.measure_problems(self.record(on_idle))))
        self.assertIn("no off run", vn.measure_problems(self.record([measured_run("on", 1)])))

    def test_spread_and_effect_text(self):
        self.assertEqual(vn.spread([60.0, 62.0]), {"values": [60.0, 62.0], "mean": 61.0, "min": 60.0, "max": 62.0})
        self.assertIsNone(vn.spread([60.0, None])["mean"])
        m = {"default": "on", "pairs": 2, "window": "in front at every look of every run", "from_tick": 280,
             "build": {"lifted_dll_sha256": "d" * 64},
             "sides": {"on": {f: {"mean": 1.0} for f in vn.FIGURES}, "off": {f: {"mean": 2.0} for f in vn.FIGURES}},
             "effect": {f: {"on_minus_off": -1.0, "on_over_off": 0.5} for f in vn.FIGURES}}
        text = vn.effect_text(m)
        self.assertIn("battle load 1.0 s on, 2.0 s off (-1.0 s, x0.5)", text)
        self.assertIn("ticks 280-387 1.000/s on, 2.000/s off", text)

    def test_check_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "port" / "lifted_live").mkdir(parents=True)
            (root / "port" / "lifted_live" / "live_main.c").write_text(
                "static const uint32_t g_native_default_off[] = {0x1156d710u};\n", encoding="utf-8")
            admitted = {"functions": [{"entry": "1018ce70", "sources": {"a": "1"}}]}
            m = {"entry": "1018ce70", "default": "on", "sources": {"a": "1"}, "pairs": 1, "sides": {}, "effect": {}}
            lines, failed = vn.measured_lines({"functions": [m]}, admitted, root)
            self.assertEqual(failed, [])
            self.assertTrue(lines[0].startswith("measured 1018ce70: on by default"))
            self.assertFalse(any("NOT CHECKED" in x for x in lines))
            lines, _ = vn.measured_lines({"functions": [{**m, "sources": {"a": "2"}}]}, admitted, root)
            self.assertTrue(any("NOT CHECKED" in x and "other sources" in x for x in lines))
            lines, _ = vn.measured_lines({"functions": [{**m, "entry": "1156d710"}]}, {"functions": [{"entry": "1156d710", "sources": {"a": "1"}}]}, root)
            self.assertTrue(any("NOT CHECKED" in x and "off by default now" in x for x in lines))
            _, failed = vn.measured_lines({"functions": [{**m, "entry": "11448aa0"}]}, admitted, root)
            self.assertEqual(failed, ["11448aa0: measured (measured.json) but not admitted"])
            lines, failed = vn.measured_lines(None, admitted, root)
            self.assertTrue(lines[0].startswith("NOT CHECKED: no measured effect") and not failed)


if __name__ == "__main__":
    unittest.main()
