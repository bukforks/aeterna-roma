#!/usr/bin/env python3
"""Tests for the lifted tier's batch comparison and driver helpers.

They exercise the pure decision logic (trial comparison, function status,
job-file handling, trace differences) and need neither the game image nor a
compiler. The end-to-end behaviour is covered by scripts/lift/selftest_e2e.py.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lift"))

try:
    import batch_verify as bv
    import driver
    import meta
    from build_batch import FunctionInfo
except ImportError as error:  # capstone is not installed everywhere
    bv = driver = meta = FunctionInfo = None
    IMPORT_ERROR = str(error)
else:
    IMPORT_ERROR = ""

SEEDS = list(range(100, 116))


def line(status=0, tkind=1, a=0xDEAD, b=0, digest="00000000000000aa", steps=0) -> "bv.Line":
    text = f"10001000 1 0 {status} {tkind} {a:x} {b:x} {digest} {steps}"
    return bv.Line(status, tkind, a, b, digest, steps, text)


@unittest.skipIf(bv is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class CompareTest(unittest.TestCase):
    def test_equal_records_match(self) -> None:
        self.assertEqual(bv.compare(line(), line()), "match")

    def test_every_field_of_the_record_is_compared(self) -> None:
        for change in ({"tkind": 2}, {"a": 0xBEEF}, {"b": 1}, {"digest": "00000000000000ab"}, {"steps": 3}):
            with self.subTest(change=change):
                self.assertEqual(bv.compare(line(), line(**change)), "mismatch")

    def test_reference_exclusions_come_first(self) -> None:
        self.assertEqual(bv.compare(line(status=bv.S_TIMEOUT), line(status=bv.S_FOREIGN)), "ref_timeout")
        self.assertEqual(bv.compare(line(status=bv.S_HARNESS), None), "ref_harness")

    def test_lifted_exclusions(self) -> None:
        for status, reason in ((bv.S_FOREIGN, "lift_foreign"), (bv.S_BUDGET, "lift_budget"),
                               (bv.S_UNSUPPORTED, "lift_unsupported"), (bv.S_HARNESS, "lift_harness")):
            self.assertEqual(bv.compare(line(), line(status=status)), reason)

    def test_a_missing_line_is_not_a_match(self) -> None:
        self.assertEqual(bv.compare(None, line()), "ref_missing")
        self.assertEqual(bv.compare(line(), None), "lift_missing")


@unittest.skipIf(bv is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class ClassifyTest(unittest.TestCase):
    def info(self, unsupported=()) -> "FunctionInfo":
        return FunctionInfo(entry=0x10001000, n_insn=10, lift_sha256="ab" * 32, unsupported=list(unsupported))

    def classify(self, fast, step=None, at_budget=(), unsupported=()):
        return bv.classify(0x10001000, self.info(unsupported), SEEDS, fast, step or {}, set(at_budget))

    def test_all_fast_trials_match(self) -> None:
        row = self.classify({s: "match" for s in SEEDS})
        self.assertEqual((row["status"], row["mode"], row["trials"], row["matched"]), ("verified", "fast", 16, 16))

    def test_eight_comparable_trials_are_enough(self) -> None:
        fast = {s: "match" if i < 8 else "ref_timeout" for i, s in enumerate(SEEDS)}
        row = self.classify(fast)
        self.assertEqual((row["status"], row["trials"]), ("verified", 8))
        self.assertEqual(row["excluded_fast"], {"ref_timeout": 8})

    def test_seven_comparable_trials_are_not(self) -> None:
        fast = {s: "match" if i < 7 else "lift_foreign" for i, s in enumerate(SEEDS)}
        step = {s: "lift_foreign" for s in SEEDS}
        row = self.classify(fast, step)
        self.assertEqual(row["status"], "uncomparable")
        self.assertIn("lift_foreign=16", row["note"])

    def test_step_retry_verifies(self) -> None:
        fast = {s: "ref_timeout" for s in SEEDS}
        step = {s: "match" for s in SEEDS}
        row = self.classify(fast, step, at_budget=SEEDS)
        self.assertEqual((row["status"], row["mode"], row["trials"], row["matched"]), ("verified", "step", 16, 16))

    def test_one_fast_mismatch_is_a_mismatch(self) -> None:
        fast = {s: "match" for s in SEEDS}
        fast[SEEDS[3]] = "mismatch"
        row = self.classify(fast, {SEEDS[3]: "mismatch"})
        self.assertEqual((row["status"], row["trials"], row["matched"]), ("mismatch", 16, 15))

    def test_fast_difference_resolved_by_a_complete_step_trial(self) -> None:
        fast = {s: "match" for s in SEEDS}
        fast[SEEDS[0]] = "mismatch"
        row = self.classify(fast, {SEEDS[0]: "match"})
        self.assertEqual((row["status"], row["mode"], row["trials"], row["matched"]), ("verified", "fast", 16, 16))
        self.assertEqual(row["resolved_in_step"], 1)

    def test_step_trial_that_stops_at_its_budget_resolves_nothing(self) -> None:
        fast = {s: "match" for s in SEEDS}
        fast[SEEDS[0]] = "mismatch"
        row = self.classify(fast, {SEEDS[0]: "match"}, at_budget=[SEEDS[0]])
        self.assertEqual(row["status"], "mismatch")
        self.assertEqual(row["resolved_in_step"], 0)

    def test_excluded_step_trial_resolves_nothing(self) -> None:
        fast = {s: "match" for s in SEEDS}
        fast[SEEDS[0]] = "mismatch"
        self.assertEqual(self.classify(fast, {SEEDS[0]: "lift_foreign"})["status"], "mismatch")

    def test_step_mismatch_overrides_matching_fast_trials(self) -> None:
        fast = {s: "match" if i < 4 else "ref_timeout" for i, s in enumerate(SEEDS)}
        step = {s: "match" for s in SEEDS}
        step[SEEDS[9]] = "mismatch"
        self.assertEqual(self.classify(fast, step, at_budget=SEEDS)["status"], "mismatch")

    def test_untranslated_instruction_wins_over_matching_trials(self) -> None:
        row = self.classify({s: "match" for s in SEEDS},
                            unsupported=[(0x10001004, "vpxor", "c5f9efc0", "VEX encoding")])
        self.assertEqual(row["status"], "unsupported")
        self.assertIn("vpxor", row["note"])


@unittest.skipIf(bv is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class FilesTest(unittest.TestCase):
    JOB = ("F 10001000 1 1 0 0\nR 10001000 10001010\nC 10001008 4 1\nT 5 0 0\nT 6 0 0\nE\n"
           "F 10002000 1 0 1 1\nR 10002000 10002004\nI 10002000 2 1\nW 10002004 10002010\nT 7 0 0\nE\n")

    def test_job_round_trip_with_new_trials(self) -> None:
        heads = bv.split_jobs(self.JOB)
        self.assertEqual(sorted(heads), [0x10001000, 0x10002000])
        self.assertEqual(bv.job_text(heads, {0x10001000: [(5, 0, 0), (6, 0, 0)], 0x10002000: [(7, 0, 0)]}), self.JOB)
        step = bv.job_text(heads, {0x10002000: [(7, 1, 4000)], 0x10001000: []})
        self.assertEqual(step, "F 10002000 1 0 1 1\nR 10002000 10002004\nI 10002000 2 1\nW 10002004 10002010\n"
                               "T 7 1 4000\nE\n")

    def test_results_and_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "r.out"
            out.write_text("10001000 5 0 0 1 dead 0 00000000000000aa 0\n10001000 6 1 1 0 0 0 0000000000000000 0\n",
                           encoding="ascii")
            got = bv.read_results(out)
            self.assertEqual(got[(0x10001000, 5, 0)].record, (1, 0xDEAD, 0, "00000000000000aa", 0))
            self.assertEqual(got[(0x10001000, 6, 1)].status, bv.S_TIMEOUT)
            cov = Path(tmp) / "r.cov"
            cov.write_text("T 10001000 5 0 9 3 0502 4 7\nF 10001000 10 3 0502\nT 10001000 6 0 0 0 - 0 0\n",
                           encoding="ascii")
            bitmaps = bv.read_coverage(cov)
            self.assertEqual(bitmaps[(0x10001000, 5, 0)], 0b10_0000_0101)
            self.assertEqual(bitmaps[(0x10001000, 6, 0)], 0)
            row = bv.read_trial_coverage(cov)[(0x10001000, 5, 0)]
            self.assertEqual((row.insns, row.events, row.pages, row.cost), (9, 4, 7, 11))

    def test_a_trial_with_overrides_is_keyed_by_their_identity(self) -> None:
        overrides = (("r", 6, 0, 0x30000400), ("m", 0x30000500, 0, 1))
        ident = meta.override_id(overrides)
        key = bv.trial_key(0x10001000, (5, 0, 0, overrides))
        self.assertEqual(key, (0x10001000, 5, 0, ident))
        self.assertEqual(bv.trial_key(0x10001000, (5, 0, 0)), (0x10001000, 5, 0))
        self.assertEqual(bv.trial_key(0x10001000, (5, 0, 0, ())), (0x10001000, 5, 0))
        self.assertNotEqual(ident, meta.override_id(overrides[::-1]))
        self.assertNotEqual(ident, meta.override_id(overrides[:1]))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "r.out"
            out.write_text("10001000 5 0 0 1 dead 0 00000000000000aa 0\n"
                           f"10001000 5 0 0 2 1234 0 00000000000000bb 0 {ident:016x}\n", encoding="ascii")
            got = bv.read_results(out)
            self.assertEqual(got[(0x10001000, 5, 0)].tkind, 1)
            self.assertEqual(got[key].tkind, 2)
            cov = Path(tmp) / "r.cov"
            cov.write_text(f"T 10001000 5 0 9 3 0502 4 7\nT 10001000 5 0 2 1 0100 0 1 {ident:016x}\n", encoding="ascii")
            self.assertEqual(bv.read_coverage(cov), {(0x10001000, 5, 0): 0x205, key: 1})

    def test_job_text_with_overrides(self) -> None:
        heads = bv.split_jobs(self.JOB)
        text = bv.job_text(heads, {0x10002000: [(7, 0, 0, (("r", 6, 0, 0x30000400), ("c", 1, 2, 0xFFFFFFFF))),
                                                (7, 0, 0)]})
        self.assertEqual(text, "F 10002000 1 0 1 1\nR 10002000 10002004\nI 10002000 2 1\nW 10002004 10002010\n"
                               "T 7 0 0\nP r 6 0 30000400\nP c 1 2 ffffffff\nT 7 0 0\nE\n")
        # The lines of a function without its trials: P lines belong to the trials.
        self.assertEqual(bv.split_jobs(text), {0x10002000: heads[0x10002000]})

    def test_malformed_overrides_are_refused(self) -> None:
        for bad in (("q", 0, 0, 0), ("r", 8, 0, 0), ("r", 0, 1, 0), ("c", 0, 6, 0), ("i", 0, 4, 0), ("x", 32, 0, 0),
                    ("s", 0, 3, 0), ("s", 0, 2, 0x10000), ("c", 0, 5, 0x10000), ("f", 1, 0, 0), ("m", 1 << 32, 0, 0),
                    ("m", 0, 0, 1 << 32)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                meta.trial_lines((1, 0, 0, (bad,)))
        with self.assertRaises(ValueError):
            meta.trial_lines((1, 0, 0, (("r", 0, 0, 0),) * (meta.OVERRIDE_MAX + 1)))

    def test_trial_tokens(self) -> None:
        overrides = (("r", 6, 0, 0x30000400), ("c", 1, 2, 5), ("m", 0x5FF00004, 0, 0), ("f", 0, 0, 0x41))
        self.assertEqual(meta.trial_token(17), "17")
        self.assertEqual(meta.trial_token(17, overrides), "17/r6=30000400,c1.2=5,m5ff00004=0,f0=41")
        self.assertEqual(meta.parse_trial_token("17"), (17, ()))
        self.assertEqual(meta.parse_trial_token("17/r6=30000400,c1.2=5,m5ff00004=0,f0=41"), (17, overrides))
        with self.assertRaises(ValueError):
            meta.parse_trial_token("17/r9=0")

    def test_batch_key_depends_on_every_input(self) -> None:
        base = bv.batch_key("t", [1, 2], bv.Params())
        self.assertEqual(base, bv.batch_key("t", [1, 2], bv.Params()))
        self.assertNotEqual(base, bv.batch_key("u", [1, 2], bv.Params()))
        self.assertNotEqual(base, bv.batch_key("t", [1, 3], bv.Params()))
        self.assertNotEqual(base, bv.batch_key("t", [1, 2], bv.Params(seeds=8)))
        self.assertNotEqual(base, bv.batch_key("t", [1, 2], bv.Params(explore_seeds=8)))
        for changed in ({"search_rounds": 0}, {"search_trials": 8}, {"search_max": 8}):
            self.assertNotEqual(base, bv.batch_key("t", [1, 2], bv.Params(**changed)), changed)
        # A replay is another batch than an exploring run, and so is one of other trials.
        replay = bv.batch_key("t", [1, 2], bv.Params(), {})
        named = bv.batch_key("t", [1, 2], bv.Params(), {1: [(16, ())]})
        self.assertEqual(len({base, replay, named, bv.batch_key("t", [1, 2], bv.Params(), {2: [(16, ())]}),
                              bv.batch_key("t", [1, 2], bv.Params(), {1: [(16, (("r", 0, 0, 1),))]})}), 5)


@unittest.skipIf(bv is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class ChooseTest(unittest.TestCase):
    """Greedy choice of extra trials: candidates map a coverage bitmap to (cost, token)."""

    def test_largest_gain_first_and_nothing_without_gain(self) -> None:
        candidates = {0b0111_0000: (5, (20, ())), 0b0011_1111: (5, (21, ())), 0b0000_0011: (1, (22, ()))}
        # Bits 0 and 1 are covered already: 21 adds four, then 20 adds one, 22 adds nothing.
        self.assertEqual(bv.choose_trials(candidates, 0b11, 8), [(21, ()), (20, ())])

    def test_equal_gain_goes_to_the_cheaper_then_the_lower_token(self) -> None:
        self.assertEqual(bv.choose_trials({0b0011: (9, (20, ())), 0b1100: (2, (30, ()))}, 0, 1), [(30, ())])
        self.assertEqual(bv.choose_trials({0b0011: (2, (40, ())), 0b1100: (2, (30, ()))}, 0, 1), [(30, ())])

    def test_the_limit_bounds_the_choice(self) -> None:
        candidates = {1 << k: (1, (k, ())) for k in range(10)}
        self.assertEqual(bv.choose_trials(candidates, 0, 3), [(0, ()), (1, ()), (2, ())])
        self.assertEqual(bv.choose_trials(candidates, 0, 0), [])
        self.assertEqual(bv.choose_trials(candidates, (1 << 10) - 1, 3), [])

    def test_a_chosen_trial_is_not_chosen_again(self) -> None:
        self.assertEqual(bv.choose_trials({0b1: (1, (7, ()))}, 0, 5), [(7, ())])

    def test_only_a_trial_the_reference_can_confirm_is_a_candidate(self) -> None:
        cheap = bv.Coverage(0b1, 10, 3, 2)
        self.assertTrue(bv.usable(line(), cheap))
        self.assertTrue(bv.usable(line(tkind=bv.T_FAULT), cheap))
        # Ended by the step budget: the reference would run it without one.
        self.assertFalse(bv.usable(line(tkind=bv.T_STEP), cheap))
        self.assertFalse(bv.usable(line(status=bv.S_FOREIGN), cheap))
        self.assertTrue(bv.usable(line(), bv.Coverage(0b1, 10, bv.EXTRA_COST_MAX - 2, 2)))
        self.assertFalse(bv.usable(line(), bv.Coverage(0b1, 10, bv.EXTRA_COST_MAX - 1, 2)))

    def test_the_search_and_the_static_set_are_parts_of_the_tool_hash(self) -> None:
        for name in ("scripts/lift/search.py", "scripts/lift/flow.py", "port/lifted_runtime/lift_rt.c"):
            self.assertIn(name, bv.TOOL_SOURCES)


@unittest.skipIf(driver is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class MergeTest(unittest.TestCase):
    def result(self, seeds: int, finished: float, status: str) -> dict:
        return {"params": {"seeds": seeds}, "finished": finished,
                "functions": [{"address": "10001000", "status": status}]}

    def merged(self, *results: dict) -> dict:
        return driver.rows_by_address(driver.merge_order(list(results)))[0x10001000]

    def test_second_round_replaces_the_first(self) -> None:
        row = self.merged(self.result(64, 1.0, "verified"), self.result(16, 2.0, "uncomparable"))
        self.assertEqual((row["status"], row["seeds"]), ("verified", 64))

    def test_newer_result_of_the_same_round_wins(self) -> None:
        row = self.merged(self.result(16, 2.0, "verified"), self.result(16, 1.0, "uncomparable"))
        self.assertEqual(row["status"], "verified")

    def test_a_mismatch_is_never_replaced(self) -> None:
        row = self.merged(self.result(64, 1.0, "verified"), self.result(16, 2.0, "mismatch"))
        self.assertEqual((row["status"], row["seeds"]), ("mismatch", 16))

    def test_second_round_needs_more_seeds_than_the_first(self) -> None:
        self.assertEqual(driver.retry_params(bv.Params(), 64), bv.Params(seeds=64))
        self.assertIsNone(driver.retry_params(bv.Params(), 0))
        self.assertIsNone(driver.retry_params(bv.Params(seeds=64), 64))


@unittest.skipIf(driver is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class SummaryTest(unittest.TestCase):
    """Coverage is counted three ways (first trials, seeds, with the directed search) and
    against two denominators (every instruction, the statically reachable ones)."""

    def row(self, address: str, status: str = "verified", **fields) -> dict:
        row = {"address": address, "status": status, "mode": "fast", "unsupported": [], "excluded_fast": {},
               "resolved_in_step": 0, "insn_total": 10, "insn_covered": 10, "insn_covered_base": 4,
               "insn_covered_extra": 7, "insn_static": 10, "insn_covered_static": 10, "outside": {},
               "extra": {"used": ["16", "40"], "mismatched": [], "tried": 3, "matched": 3, "excluded": {}},
               "search": {"used": ["0/m5ff00004=1"], "mismatched": [], "tried": 2, "matched": 1,
                          "excluded": {"ref_timeout": 1}, "lift_trials": 30}}
        row.update(fields)
        return row

    def summary(self, *rows: dict) -> dict:
        return driver.summarize([{"params": {"seeds": 16}, "finished": 1.0, "functions": list(rows)}])

    def test_instructions_by_stage_and_by_denominator(self) -> None:
        partial = self.row("10002000", insn_total=20, insn_covered=12, insn_covered_base=5, insn_covered_extra=5,
                           insn_static=16, insn_covered_static=12, outside={"padding": 3, "no static path": 1},
                           extra={}, search={})
        got = self.summary(self.row("10001000"), partial)
        insn = got["instructions"]
        self.assertEqual((insn["total"], insn["static"], insn["static_in_verified"]), (30, 26, 26))
        self.assertEqual((insn["covered_by_first_trials"], insn["covered_by_seeds"], insn["covered"]), (9, 12, 22))
        self.assertEqual(insn["covered_static"], 22)
        self.assertEqual((insn["fully_covered_by_first_trials"], insn["fully_covered_by_seeds"],
                          insn["verified_functions_fully_covered"]), (0, 0, 1))
        self.assertEqual(insn["verified_functions_static_fully_covered"], 1)
        self.assertEqual(got["instructions_outside_static"], {"padding": 3, "table data": 0, "no static path": 1})

    def test_extra_and_directed_trials_are_counted_apart(self) -> None:
        got = self.summary(self.row("10001000"))
        self.assertEqual({k: got["extra_trials"][k] for k in ("tried", "matched", "mismatched", "used", "functions")},
                         {"tried": 3, "matched": 3, "mismatched": 0, "used": 2, "functions": 1})
        directed = got["directed_trials"]
        self.assertEqual({k: directed[k] for k in ("tried", "matched", "mismatched", "used", "functions", "lift_trials")},
                         {"tried": 2, "matched": 1, "mismatched": 0, "used": 1, "functions": 1, "lift_trials": 30})
        self.assertEqual(directed["excluded"], {"ref_timeout": 1})

    def test_a_function_that_is_not_verified_adds_to_the_totals_only(self) -> None:
        got = self.summary(self.row("10001000", status="mismatch",
                                    search={"used": [], "mismatched": ["0/c1=5"], "tried": 1, "matched": 0}))
        insn = got["instructions"]
        self.assertEqual((insn["total"], insn["static"], insn.get("covered", 0), insn.get("static_in_verified", 0)),
                         (10, 10, 0, 0))
        self.assertEqual((got["directed_trials"]["mismatched"], got["directed_trials"].get("used", 0)), (1, 0))

    def test_ledger_columns(self) -> None:
        self.assertEqual(driver.LEDGER_COLUMNS[-4:], ("extra", "insn_static", "insn_covered_static", "note"))


@unittest.skipIf(driver is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class TraceTest(unittest.TestCase):
    REF = ("trial 10001000 00000005 1\npage 5feff000\nstep 0 10001000 eax=00000001 df=0\n"
           "step 1 10001002 eax=00000002 df=0\nterm kind=1 a=0000dead b=00000000 eax=00000002 df=0\n"
           "mem 30000000 11\nend status=0 digest=00000000000000aa steps=2\n")

    def test_page_lines_are_not_part_of_a_trace(self) -> None:
        sections = driver.trace_sections(self.REF)
        self.assertEqual(list(sections), [1])
        self.assertFalse(any(text.startswith("page ") for text in sections[1]))

    def test_first_difference(self) -> None:
        ref = driver.trace_sections(self.REF)[1]
        self.assertIsNone(driver.first_difference(ref, list(ref)))
        lift = [text.replace("eax=00000002 df=0", "eax=00000003 df=0") for text in ref]
        self.assertEqual(driver.first_difference(ref, lift), 2)
        self.assertEqual(driver.first_difference(ref, ref[:4]), 4)

    def test_differing_field(self) -> None:
        self.assertEqual(driver.differing_field("step 1 10001002 eax=00000002 df=0",
                                                "step 1 10001002 eax=00000003 df=0"), "step.eax")
        self.assertEqual(driver.differing_field("step 1 10001002 eax=1 df=0", "step 1 10001004 eax=1 df=0"), "step.eip")
        self.assertEqual(driver.differing_field("term kind=1 a=0000dead b=0", "term kind=2 a=0000dead b=0"), "term.kind")
        self.assertEqual(driver.differing_field("mem 30000000 11", "mem 30000004 11"), "mem")
        self.assertEqual(driver.differing_field("xmm3 00", "xmm3 01"), "xmm3")
        self.assertEqual(driver.differing_field("mem 30000000 11", "end status=0"), "mem vs end")
        self.assertEqual(driver.differing_field("end status=0", ""), "missing line")

    def test_coverage_buckets(self) -> None:
        self.assertEqual(driver.coverage_bucket(10, 10), "100%")
        self.assertEqual(driver.coverage_bucket(0, 10), "0-9%")
        self.assertEqual(driver.coverage_bucket(99, 100), "90-99%")
        self.assertEqual(driver.coverage_bucket(55, 100), "50-59%")
        self.assertEqual(driver.coverage_bucket(0, 0), "100%")


@unittest.skipIf(bv is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class FeaturesTest(unittest.TestCase):
    """The per-function model features (LM_F_* in lift_model.h) and their job line."""

    @staticmethod
    def features(code: str) -> int:
        import capstone
        import meta
        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        md.detail = True
        return meta.features_of(list(md.disasm(bytes.fromhex(code), 0x10001000)))

    def test_vex_code_makes_the_ymm_state_part_of_the_trial(self) -> None:
        self.assertEqual(self.features("c5 fe 6f 00 c3"), 1)                 # vmovdqu ymm0, [eax]
        self.assertEqual(self.features("c4 e3 fd 00 c8 1b c3"), 1)           # vpermq ymm1, ymm0, 0x1b
        self.assertEqual(self.features("90 c5 f8 77 c3"), 1)                 # vzeroupper
        self.assertEqual(self.features("64 c5 fe 6f 05 00 07 00 00 c3"), 1)  # behind a segment prefix
        self.assertEqual(self.features("c4 00 c5 00 c3"), 0)                 # les and lds share the first byte
        self.assertEqual(self.features("0f 28 c1 66 0f ef c0 c3"), 0)        # legacy SSE cannot reach the upper halves

    def test_storing_an_environment_image_is_a_feature(self) -> None:
        self.assertEqual(self.features("d9 30 c3"), 2)        # fnstenv [eax]
        self.assertEqual(self.features("dd 30 c3"), 2)        # fnsave [eax]
        self.assertEqual(self.features("d9 20 dd 20 c3"), 0)  # fldenv, frstor: nothing shows what they loaded
        self.assertEqual(self.features("d9 e8 d9 38 c3"), 0)  # fld1; fnstcw [eax]
        self.assertEqual(self.features("c5 f8 77 d9 30 c3"), 3)

    def test_features_line_follows_the_function_line(self) -> None:
        import meta
        from image import Function
        fn = Function(addr=0x10001000, name="f", ranges=((0x10001000, 0x10001010),), sha256="", pop_bytes=0, fp_ret=False)
        self.assertEqual(meta.job_lines(meta.Meta(fn=fn, insns=[], features=3), [(5, 0, 0)]),
                         ["F 10001000 1 0 0 0", "M 3", "R 10001000 10001010", "T 5 0 0", "E"])
        self.assertEqual(meta.job_lines(meta.Meta(fn=fn, insns=[]), [(5, 0, 0)]),
                         ["F 10001000 1 0 0 0", "R 10001000 10001010", "T 5 0 0", "E"])

    def test_features_line_survives_new_trials(self) -> None:
        job = ("F 10001000 1 0 0 0\nM 1\nR 10001000 10001010\nT 5 0 0\nE\n"
               "F 10002000 1 0 0 0\nR 10002000 10002004\nT 7 0 0\nE\n")
        heads = bv.split_jobs(job)
        self.assertEqual(bv.job_text(heads, {0x10001000: [(5, 0, 0)], 0x10002000: [(7, 0, 0)]}), job)
        self.assertEqual(bv.job_text(heads, {0x10001000: [(5, 1, 4000)], 0x10002000: []}),
                         "F 10001000 1 0 0 0\nM 1\nR 10001000 10001010\nT 5 1 4000\nE\n")


if __name__ == "__main__":
    unittest.main()
