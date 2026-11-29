#!/usr/bin/env python3
"""The tracked module map (work/module_map/) is current, complete and reconciled.

These tests need neither the game image nor anything outside the standard
library. They regenerate the map in memory from the tracked inputs and require
the three files on disk to be those bytes, then recount the files on disk
against the function inventory, the handwritten registry and the lifted ledger
with code that shares nothing with the generator.

A handwritten layer or a lifted run moves the typed and lifted columns, so
these tests fail after either until the map is regenerated:

    python scripts/build_module_map.py
"""
from __future__ import annotations

import collections
import contextlib
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import build_module_map as generator

ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "work" / "module_map"
CONTRACTS = ROOT / "work" / "binary_contracts"
LIFTED = ROOT / "port" / "lifted"
COUNTS = ("functions", "bytes", "instructions", "typed_by_hand", "lifted_verified", "lifted_insn_covered", "exports",
          "vtable_slot_functions")
REGENERATE = ("work/module_map/ is out of date or was edited by hand. A handwritten layer, a lifted run or a change "
              "to the naming tables moves it. Run `python scripts/build_module_map.py` and commit the three files.")


def read_tsv(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def function(name: str, table: str, subsystem: str, evidence: str = "", *, address: str = "10200000",
             is_export: bool = False) -> generator.Function:
    made = generator.Function(address, name, table, subsystem, evidence, is_export=is_export)
    generator.assign(made)
    return made


class ModuleMapFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.built = generator.build()
        cls.inventory = [row for part in sorted(CONTRACTS.glob("function_contracts_part*.tsv"))
                         for row in read_tsv(part)]
        cls.ledger = {row["address"]: row for part in sorted(LIFTED.glob("ledger_part*.tsv"))
                      for row in read_tsv(part)}
        cls.manifest = json.loads((LIFTED / "manifest.json").read_text(encoding="utf-8"))
        registry = json.loads((ROOT / "port" / "recovered_types" / "contracts.json").read_text(encoding="utf-8"))
        cls.registered = [int(entry["address"], 16) for entry in registry["functions"]]
        cls.function_rows = read_tsv(MAP / "function_modules.tsv")
        cls.module_rows = read_tsv(MAP / "modules.tsv")
        summary = MAP / "summary.md"
        cls.summary = summary.read_text(encoding="utf-8") if summary.is_file() else ""

    def test_files_on_disk_are_current(self) -> None:
        self.assertEqual(sorted(self.built), sorted(generator.OUTPUTS))
        stale = generator.stale(self.built, MAP)
        self.assertEqual(stale, [], f"stale: {', '.join(stale)}. {REGENERATE}")

    def test_files_are_plain_lf_ascii(self) -> None:
        for name, data in self.built.items():
            text = data.decode("ascii")
            self.assertNotIn("\r", text, name)
            self.assertTrue(text.endswith("\n") and not text.endswith("\n\n"), name)
            lines = text.split("\n")[:-1]
            self.assertFalse([line for line in lines if line != line.rstrip()], name)
            if name.endswith(".tsv"):
                width = len(lines[0].split("\t"))
                self.assertFalse([line for line in lines if len(line.split("\t")) != width or "\t\t" in line], name)

    def test_every_canonical_function_appears_exactly_once(self) -> None:
        inventory = [row["address"] for row in self.inventory]
        self.assertEqual(len(inventory), self.manifest["functions"])
        self.assertEqual(len(set(inventory)), len(inventory))
        self.assertTrue(all(len(address) == 8 and address == address.lower() for address in inventory))
        self.assertEqual(list(self.function_rows[0]) if self.function_rows else [], list(generator.FUNCTION_COLUMNS),
                         REGENERATE)
        # One list comparison says all of it: every function, no other row, no repeat, ascending by address.
        self.assertEqual([row["address"] for row in self.function_rows], sorted(inventory), REGENERATE)

    def test_address_bands_start_and_end_on_functions(self) -> None:
        # A band runs from the first to the last function of its library's run, so both ends are function starts
        # that the map puts in a third-party module.
        group_of = {row["address"]: row["group"] for row in self.function_rows}
        for low, high in (generator.BAND_FACEFX, *generator.BANDS_LUA, generator.BAND_LZMA, generator.BAND_WWISE):
            for end in (low, high):
                self.assertEqual(group_of.get(f"{end:08x}"), "third-party", f"band end {end:#x}")

    def test_function_rows_name_a_known_group_module_and_rule(self) -> None:
        rules = {rule.id: rule for rule in generator.RULES}
        self.assertEqual(len(rules), len(generator.RULES))
        group_of = {row["module"]: row["group"] for row in self.module_rows}
        self.assertEqual(len(group_of), len(self.module_rows), "a module is listed twice in modules.tsv")
        for row in self.function_rows:
            rule = rules.get(row["rule"])
            self.assertIsNotNone(rule, row)
            self.assertEqual(row["group"], rule.group, row)
            self.assertEqual(row["group"], group_of.get(row["module"]), row)
            if rule.module is None:
                self.assertIn(row["module"], generator.ENGINE_MODULES, row)
            else:
                self.assertEqual(row["module"], rule.module, row)
        self.assertLessEqual(set(group_of.values()), set(generator.GROUPS))

    def test_module_rows_are_the_sums_of_their_functions(self) -> None:
        self.assertEqual(list(self.module_rows[0]) if self.module_rows else [], list(generator.MODULE_COLUMNS),
                         REGENERATE)
        module_of = {row["address"]: row["module"] for row in self.function_rows}
        registered = set(self.registered)
        expected: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        for row in self.inventory:
            lifted = self.ledger[row["address"]]
            verified = lifted["status"] == "verified"
            count = expected[module_of.get(row["address"], "(not in function_modules.tsv)")]
            count["functions"] += 1
            count["bytes"] += int(row["bytes"])
            count["instructions"] += int(lifted["insn_total"])
            count["typed_by_hand"] += int(row["address"], 16) in registered
            count["lifted_verified"] += verified
            count["lifted_insn_covered"] += int(lifted["insn_covered"]) if verified else 0
            count["exports"] += row["is_export"] == "true"
            count["vtable_slot_functions"] += int(row["vtable_count"]) > 0
        self.assertEqual({row["module"]: {column: int(row[column]) for column in COUNTS} for row in self.module_rows},
                         {module: {column: count[column] for column in COUNTS} for module, count in expected.items()},
                         REGENERATE)

    def test_module_rows_sum_to_the_inventory_totals(self) -> None:
        total = {column: sum(int(row[column]) for row in self.module_rows) for column in COUNTS}
        self.assertEqual(total["functions"], len(self.inventory), REGENERATE)
        self.assertEqual(total["bytes"], sum(int(row["bytes"]) for row in self.inventory), REGENERATE)
        self.assertEqual(total["instructions"], self.manifest["instructions"]["total"], REGENERATE)
        self.assertEqual(total["exports"], sum(row["is_export"] == "true" for row in self.inventory), REGENERATE)
        self.assertEqual(total["vtable_slot_functions"], sum(int(row["vtable_count"]) > 0 for row in self.inventory),
                         REGENERATE)

    def test_typed_and_lifted_columns_reconcile(self) -> None:
        self.assertEqual(len(set(self.registered)), len(self.registered))
        in_inventory = set(self.registered) & {int(row["address"], 16) for row in self.inventory}
        total = {column: sum(int(row[column]) for row in self.module_rows) for column in COUNTS}
        self.assertEqual(total["typed_by_hand"], len(in_inventory), REGENERATE)
        self.assertEqual(total["lifted_verified"], self.manifest["status_counts"]["verified"], REGENERATE)
        self.assertEqual(total["lifted_insn_covered"], self.manifest["instructions"]["covered_in_verified"],
                         REGENERATE)
        # The summary states the registry count and the inventory count side by side; neither may drift.
        for line in (f"| functions registered in `contracts.json` | {len(self.registered):,} |",
                     f"| ... that are inventory rows (typed by hand) | {len(in_inventory):,} |",
                     f"| ... that are outside the inventory | {len(self.registered) - len(in_inventory):,} |",
                     f"| lifted verified | {self.manifest['status_counts']['verified']:,} |"):
            self.assertIn(line, self.summary, REGENERATE)

    def test_summary_opens_with_the_regeneration_note(self) -> None:
        opening = self.summary.split("\n## ")[0]
        self.assertIn(generator.COMMAND, opening, REGENERATE)
        self.assertIn("Regenerate", opening, REGENERATE)
        self.assertIn("every handwritten layer", opening, REGENERATE)
        self.assertIn("every lifted-tier run", opening, REGENERATE)
        for rule in generator.RULES:
            self.assertIn(f"| {rule.id} | {rule.when} | {rule.group} |", self.summary, REGENERATE)

    def test_check_passes_under_another_hash_seed(self) -> None:
        # setUpClass built the map with this process's hash seed; a second process with a fixed one must agree.
        run = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_module_map.py"), "--check"],
                             env=dict(os.environ, PYTHONHASHSEED="20261125"), capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr + REGENERATE)

    def test_check_reports_a_stale_file_and_names_the_command(self) -> None:
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(generator, "build", return_value=self.built):
            out = Path(folder)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(generator.main(["--out-dir", folder]), 0)
            self.assertEqual({name: (out / name).read_bytes() for name in generator.OUTPUTS}, self.built)
            self.assertEqual(generator.main(["--check", "--out-dir", folder]), 0)
            # A copy with CRLF line endings is not the generated file, and neither is a missing one.
            (out / "modules.tsv").write_bytes(self.built["modules.tsv"].replace(b"\n", b"\r\n"))
            (out / "summary.md").unlink()
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                self.assertEqual(generator.main(["--check", "--out-dir", folder]), 1)
            self.assertIn("modules.tsv is stale: run " + generator.COMMAND, errors.getvalue())
            self.assertIn("summary.md is stale: run " + generator.COMMAND, errors.getvalue())
            self.assertNotIn("function_modules.tsv", errors.getvalue())
            self.assertFalse((out / "summary.md").exists(), "--check must not write")


class RuleOrderTests(unittest.TestCase):
    """The rules on made-up naming rows: which rule wins when more than one would hold."""

    def assertAssigned(self, made: generator.Function, rule: str, group: str, module: str) -> None:
        self.assertEqual((made.rule, made.group, made.module), (rule, group, module), made.name)

    def test_unassigned_rules_come_first(self) -> None:
        self.assertAssigned(function("unknown_calls_strtol", "funcid_batch1.tsv", "crt", "call:named:_strtol"),
                            "R0", "unassigned", generator.U_SUPERSEDED)
        self.assertAssigned(function("game_false", "funcid_batch1_final.tsv", "unknown", 'str:"FALSE"'),
                            "R1", "unassigned", generator.U_UNKNOWN)
        self.assertAssigned(function("helper", "funcid_w2_agents.tsv", "", "[M] helper"),
                            "R1", "unassigned", generator.U_UNKNOWN)
        self.assertAssigned(function("crt_static_init_or_dtor_chain", "funcid_batch1_final.tsv", "crt", "call:atexit"),
                            "R2", "unassigned", generator.U_ATEXIT)
        self.assertAssigned(function("getter_off_0xc_10200000", "funcid_solo.tsv", "core(accessor)", "read field"),
                            "R3", "unassigned", generator.U_SHAPE)

    def test_mechanical_crt_default_rows(self) -> None:
        symbol = "mechanical: Ghidra library/analysis symbol "
        for name, evidence in (("seh_catch_10200000", symbol + "Catch@10200000"),
                               ("seh_catch_all_10200000", symbol + "Catch_All@10200000"),
                               ("switch_case_10200000", symbol + "switchD_10200000::caseD_1")):
            self.assertAssigned(function(name, "funcid_w2_library.tsv", "crt", evidence),
                                "R2b", "unassigned", generator.U_CRT_DEFAULT)
        self.assertAssigned(function("entry_point", "funcid_w2_library.tsv", "crt", symbol + "entry", is_export=True),
                            "R2b", "unassigned", generator.U_CRT_DEFAULT)
        # A runtime symbol that merely starts with "Catch", an ordinary runtime symbol, and a `crt` row that an
        # analyst wrote stay in the runtime module.
        self.assertAssigned(function("CatchIt", "funcid_w2_library.tsv", "crt", symbol + "CatchIt"),
                            "R16", "third-party", generator.CRT)
        self.assertAssigned(function("fread", "funcid_w2_library.tsv", "crt", symbol + "_fread"),
                            "R16", "third-party", generator.CRT)
        self.assertAssigned(function("crt_helper", "funcid_w2_agents.tsv", "crt", "[H] helper", is_export=True),
                            "R16", "third-party", generator.CRT)
        self.assertAssigned(function("imp_thunk_free", "funcid_w2_library.tsv", "crt",
                                     "mechanical: Ghidra import thunk -> MSVCR.DLL::free"),
                            "R15", "third-party", "Import thunks")

    def test_facefx_rows_split_three_ways(self) -> None:
        tag = "middleware-facefx"
        self.assertAssigned(function("facefx_node", "funcid_master.tsv", tag, "read", address="10ed3000"),
                            "R4a", "third-party", generator.FACEFX)
        self.assertAssigned(function("facefx_export", "funcid_master.tsv", tag, "read", is_export=True),
                            "R4a", "third-party", generator.FACEFX)
        self.assertAssigned(function("facefx_bridge", "funcid_w2_agents.tsv", tag, "[M] bridge"),
                            "R4b", "engine", generator.GLUE)
        self.assertAssigned(function("facefx_getnameentry", "funcid_batch1_final.tsv", tag, "call:GetNameEntry"),
                            "R4c", "unassigned", generator.U_FACEFX_CALLER)

    def test_libraries_inside_an_engine_tag(self) -> None:
        agents = "funcid_w2_agents.tsv"
        self.assertAssigned(function("lua_gettop", agents, "script", "[H] api", address="10f44000"),
                            "R8", "third-party", "Lua")
        self.assertAssigned(function("lua_gettop", agents, "script-lua", "[H] api", address="116d0000"),
                            "R8", "third-party", "Lua")
        # The last function of the second Lua run (bitlib's opener, luaL_register of "bit" at 0x116d7010).
        self.assertAssigned(function("luaopen_bit", agents, "script", "[H] bitlib", address="116d7000"),
                            "R8", "third-party", "Lua")
        self.assertAssigned(function("lua_binding", agents, "script", "[H] binding"), "R18", "engine", "script")
        self.assertAssigned(function("zlib_inflate", agents, "core", "[H] inflate"), "R9", "third-party", "zlib")
        self.assertAssigned(function("zlib_inflate", "funcid_master.tsv", "core", "read"), "R18", "engine", "core")
        self.assertAssigned(function("vorbis_decode", agents, "audio", "[M] decode", address="115d0000"),
                            "R13b", "third-party", "Wwise Vorbis decoder")
        self.assertAssigned(function("mixer_step", agents, "audio", "[M] mixer", address="115d0000"),
                            "R13a", "third-party", generator.WWISE)
        self.assertAssigned(function("ak_sound_engine_init", agents, "audio", "[M] init"),
                            "R13a", "third-party", generator.WWISE)
        self.assertAssigned(function("sound_event_post", agents, "audio", "[M] post"), "R18", "engine", "audio")
        self.assertAssigned(function("dlmalloc_free", agents, "crt", "[H] free"), "R14", "third-party", "dlmalloc")
        self.assertAssigned(function("std_vector_grow", agents, "crt", "[M] grow"),
                            "R16", "third-party", generator.CRT)
        self.assertAssigned(function("std_vector_grow", agents, "core", "[M] grow"),
                            "R17", "third-party", generator.STL)

    def test_engine_module_is_the_folded_subsystem_tag(self) -> None:
        agents = "funcid_w2_agents.tsv"
        for tag, module in (("campaign", "campaign"), ("os(win32)", "os"), ("core(math)", "core-math"),
                            ("unit", "battle"), ("video", "cine")):
            self.assertAssigned(function("engine_routine", agents, tag, "[M] routine"), "R18", "engine", module)
        with self.assertRaises(generator.ModuleMapError):
            function("engine_routine", agents, "gameplay", "[M] routine")


if __name__ == "__main__":
    unittest.main()
