#!/usr/bin/env python3
"""Consistency of the committed lifted-tier ledger (docs/lifted_tier.md).

These tests need neither the game image nor a compiler. They check that the
ledger covers the function inventory row for row, that its counts are the ones
the manifest and the README state, and that it was produced by the tool sources
in this tree: a change to the lifter, the runtime or the reference without a
new run fails here.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "port" / "lifted"
CONTRACTS = ROOT / "work" / "binary_contracts"
COLUMNS = ["address", "bytes_sha256", "lift_sha256", "status", "mode", "trials", "matched", "insn_total",
           "insn_covered", "extra", "insn_static", "insn_covered_static", "note"]
OUTSIDE = ("padding", "table data", "no static path")
TRIAL = r"\d+(/[rmcixsf][0-9a-f]+(\.[0-9a-f]+)?=[0-9a-f]+(,[rmcixsf][0-9a-f]+(\.[0-9a-f]+)?=[0-9a-f]+)*)?"
STATUSES = {"verified", "mismatch", "unsupported", "uncomparable", "untested"}
MIN_COMPARABLE = 8
INPUT_COLUMNS = ("address", "body_ranges", "sha256", "callee_pop_bytes", "return_type")


def read_tsv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


class LedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = json.loads((LEDGER / "manifest.json").read_text(encoding="ascii"))
        cls.rows = [row for name in sorted(cls.manifest["ledger"]) for row in read_tsv(LEDGER / name)]

    def test_parts_match_manifest(self) -> None:
        for name, part in self.manifest["ledger"].items():
            data = (LEDGER / name).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), part["sha256"], name)
            lines = data.decode("ascii").splitlines()
            self.assertEqual(lines[0].split("\t"), COLUMNS)
            self.assertEqual(len(lines) - 1, part["rows"])
            self.assertFalse(any(line != line.rstrip() or "\t\t" in line for line in lines), name)

    def test_rows_are_the_inventory(self) -> None:
        inventory = [row for part in ("function_contracts_part1.tsv", "function_contracts_part2.tsv")
                     for row in read_tsv(CONTRACTS / part)]
        self.assertEqual(len(self.rows), self.manifest["functions"])
        self.assertEqual([(r["address"], r["bytes_sha256"]) for r in self.rows],
                         sorted((r["address"], r["sha256"]) for r in inventory))

    def test_row_fields(self) -> None:
        for row in self.rows:
            trials, matched = int(row["trials"]), int(row["matched"])
            total, covered = int(row["insn_total"]), int(row["insn_covered"])
            self.assertIn(row["status"], STATUSES, row["address"])
            self.assertLessEqual(matched, trials, row["address"])
            self.assertLessEqual(covered, total, row["address"])
            static, in_static = int(row["insn_static"]), int(row["insn_covered_static"])
            self.assertLessEqual(static, total, row["address"])
            self.assertLessEqual(in_static, min(static, covered), row["address"])
            if row["status"] == "verified":
                self.assertGreaterEqual(trials, MIN_COMPARABLE, row["address"])
                self.assertEqual(matched, trials, row["address"])
                self.assertIn(row["mode"], ("fast", "step"), row["address"])
                self.assertRegex(row["lift_sha256"], r"^[0-9a-f]{64}$", row["address"])

    def test_counts_match_manifest(self) -> None:
        counts = {status: sum(1 for r in self.rows if r["status"] == status) for status in STATUSES}
        self.assertEqual(counts, self.manifest["status_counts"])
        verified = [r for r in self.rows if r["status"] == "verified"]
        self.assertEqual(self.manifest["instructions"], {
            "total": sum(int(r["insn_total"]) for r in self.rows),
            "covered_in_verified": sum(int(r["insn_covered"]) for r in verified),
            "verified_functions_fully_covered": sum(1 for r in verified if r["insn_covered"] == r["insn_total"]),
        })
        self.assertEqual(self.manifest["verified_trials"], {
            "comparable": sum(int(r["trials"]) for r in verified),
            "matched": sum(int(r["matched"]) for r in verified),
        })

    def test_static_reachability_matches_manifest(self) -> None:
        """The second denominator: both coverage figures are those of the rows, and the
        instructions outside the static set are all accounted for by class."""
        static = self.manifest["static_reachability"]
        verified = [r for r in self.rows if r["status"] == "verified"]
        self.assertEqual({k: static[k] for k in ("reachable", "reachable_in_verified", "covered_in_verified",
                                                 "verified_functions_fully_covered")}, {
            "reachable": sum(int(r["insn_static"]) for r in self.rows),
            "reachable_in_verified": sum(int(r["insn_static"]) for r in verified),
            "covered_in_verified": sum(int(r["insn_covered_static"]) for r in verified),
            "verified_functions_fully_covered": sum(1 for r in verified if r["insn_covered_static"] == r["insn_static"]),
        })
        self.assertEqual(list(static["outside"]), list(OUTSIDE))
        self.assertEqual(sum(static["outside"].values()), self.manifest["instructions"]["total"] - static["reachable"])
        self.assertEqual(sum(static["coverage_histogram_of_verified"].values()), len(verified))
        self.assertEqual(sum(self.manifest["coverage_histogram_of_verified"].values()), len(verified))

    def test_extra_trials_are_the_ones_the_ledger_counts(self) -> None:
        """Every function's `extra` count is the number of trials listed for it in the trials files."""
        extra = self.manifest["extra_trials"]
        listed: dict[str, list[str]] = {}
        for name, part in extra["files"].items():
            data = (LEDGER / name).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), part["sha256"], name)
            lines = data.decode("ascii").splitlines()
            self.assertEqual(lines[0].split("\t"), ["address", "trials"])
            self.assertEqual(len(lines) - 1, part["rows"])
            for line in lines[1:]:
                address, trials = line.split("\t")
                self.assertNotIn(address, listed)
                listed[address] = trials.split(" ")
                self.assertEqual(len(set(listed[address])), len(listed[address]), address)
                for trial in listed[address]:
                    self.assertRegex(trial, f"^{TRIAL}$", address)
        self.assertEqual(list(listed), sorted(listed))
        self.assertEqual({r["address"]: int(r["extra"]) for r in self.rows if r["extra"] != "0"},
                         {address: len(trials) for address, trials in listed.items()})
        self.assertEqual((extra["functions"], extra["trials"]), (len(listed), sum(map(len, listed.values()))))
        # A trial with overrides is one the directed search found.
        directed = {address: sum("/" in trial for trial in trials) for address, trials in listed.items()}
        self.assertEqual((extra["functions_with_overrides"], extra["with_overrides"]),
                         (sum(1 for n in directed.values() if n), sum(directed.values())))
        for trials in listed.values():
            # The further seeds first, then the directed trials: `run --replay` runs them in two stages.
            kinds = ["/" in trial for trial in trials]
            self.assertEqual(kinds, sorted(kinds))
        by_status = {r["address"]: r["status"] for r in self.rows}
        self.assertLessEqual({by_status[address] for address in listed}, {"verified", "mismatch"})
        first = self.manifest["instructions_covered_by_first_trials"]
        seeds = self.manifest["instructions_covered_without_directed_search"]
        self.assertLessEqual(first, seeds)
        self.assertLessEqual(seeds, self.manifest["instructions"]["covered_in_verified"])

    def test_ledger_was_made_by_these_sources(self) -> None:
        for name, digest in self.manifest["tool_sources"].items():
            if name.endswith(".tsv"):
                # Contract tables are pinned over the columns the tier reads; the
                # others change with every handwritten layer (batch_verify.py).
                h = hashlib.sha256()
                for row in read_tsv(ROOT / name):
                    h.update(("\t".join(row[c] for c in INPUT_COLUMNS) + "\n").encode())
                self.assertEqual(h.hexdigest(), digest, name)
                continue
            data = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest, name)
        tracked = {p.relative_to(ROOT).as_posix() for p in (ROOT / "scripts" / "lift" / "ops").glob("*.py")}
        self.assertLessEqual(tracked, self.manifest["tool_sources"].keys())

    def test_readme_row_states_the_manifest(self) -> None:
        sys.path.insert(0, str(ROOT / "scripts" / "lift"))
        import readme_row
        self.assertIn(readme_row.row(self.manifest), (ROOT / "README.md").read_text(encoding="utf-8").splitlines())


if __name__ == "__main__":
    unittest.main()
