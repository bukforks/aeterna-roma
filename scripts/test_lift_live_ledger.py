#!/usr/bin/env python3
"""Consistency of the committed live-build ledgers (scripts/lift/live_verify.py; docs/lifted_tier.md, "Live build").

Like scripts/test_lift_ledger.py these need neither the game image nor a
compiler. They check that the extra ledger covers port/lifted_live/extra_functions.tsv
row for row and the hot ledger port/lifted_live/hot_functions.tsv, that the
counts are the manifest's, and that both were made from the files in this tree:
a new extra row, a new hot function, or a change to fast_inc/lift_rt.h,
live_sse.h or live_ops.py without a new run fails here.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "port" / "lifted"
LIVE = ROOT / "port" / "lifted_live"
EXTRA_COLUMNS = ["address", "body_ranges", "found_by", "bytes_sha256", "lift_sha256", "live_form", "status", "mode",
                 "trials", "matched", "insn_total", "insn_covered", "extra", "insn_static", "insn_covered_static", "note"]
HOT_COLUMNS = ["address", "source", "form", "live_sha256", "checked_sha256", "status", "mode", "trials", "matched",
               "insn_total", "insn_covered", "ledger_insn_covered", "extra", "note"]
STATUSES = ("verified", "mismatch", "unsupported", "uncomparable", "untested")
MIN_COMPARABLE = 8


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def read_tsv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader((line for line in fh if not line.startswith("#")), delimiter="\t"))


class LiveLedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = json.loads((LEDGER / "live_manifest.json").read_text(encoding="ascii"))
        cls.extra = read_tsv(LEDGER / "live_extra_ledger.tsv")
        cls.hot = read_tsv(LEDGER / "live_hot_ledger.tsv")

    def test_files_match_manifest(self) -> None:
        for name, part in self.manifest["files"].items():
            data = (LEDGER / name).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), part["sha256"], name)
            lines = data.decode("ascii").splitlines()
            self.assertEqual(len(lines) - 1, part["rows"], name)
            self.assertFalse(any(line != line.rstrip() or "\t\t" in line for line in lines), name)
        self.assertEqual(list(self.extra[0]), EXTRA_COLUMNS)
        self.assertEqual(list(self.hot[0]), HOT_COLUMNS)

    def test_extra_rows_are_the_extra_table(self) -> None:
        table = read_tsv(LIVE / "extra_functions.tsv")
        self.assertEqual([(r["address"], r["body_ranges"], r["found_by"]) for r in self.extra],
                         [(r["address"], r["body_ranges"], r["found_by"]) for r in table])
        self.assertEqual(self.manifest["extra"]["table_sha256"], digest(LIVE / "extra_functions.tsv"))
        self.assertEqual(self.manifest["extra"]["functions"], len(table))

    def test_hot_rows_are_the_hot_list(self) -> None:
        listed = sorted(f"{int(line.split()[0], 16):08x}" for line in
                        (LIVE / "hot_functions.tsv").read_text(encoding="ascii").splitlines()
                        if line.split("#", 1)[0].strip() and not line.startswith("entry"))
        self.assertEqual([r["address"] for r in self.hot], listed)
        self.assertEqual(self.manifest["hot"]["list_sha256"], digest(LIVE / "hot_functions.tsv"))
        extra = {r["address"] for r in self.extra}
        for row in self.hot:
            self.assertEqual(row["source"], "extra" if row["address"] in extra else "inventory", row["address"])

    def test_made_by_these_tools(self) -> None:
        """The tier's tools are the inventory ledger's; the hot form's own sources are the ones in this tree."""
        main = json.loads((LEDGER / "manifest.json").read_text(encoding="ascii"))
        self.assertEqual(self.manifest["tool_hash"], main["tool_hash"])
        self.assertEqual(self.manifest["model_version"], main["model_version"])
        for name, value in self.manifest["hot"]["sources"].items():
            if name == "LIVE_GEN_CFLAGS":
                text = (ROOT / "scripts" / "lift" / "build_live.py").read_text(encoding="utf-8")
                m = re.search(r"^LIVE_GEN_CFLAGS = \[(.*)\]$", text, re.M)
                self.assertIsNotNone(m)
                self.assertEqual(" ".join(re.findall(r'"([^"]*)"', m.group(1))), value)
                continue
            self.assertEqual(digest(ROOT / name), value, name)

    def check_fields(self, row: dict) -> None:
        trials, matched = int(row["trials"]), int(row["matched"])
        total, covered = int(row["insn_total"]), int(row["insn_covered"])
        self.assertIn(row["status"], STATUSES, row["address"])
        self.assertLessEqual(matched, trials, row["address"])
        self.assertLessEqual(covered, total, row["address"])
        if row["status"] == "verified":
            self.assertGreaterEqual(trials, MIN_COMPARABLE, row["address"])
            self.assertEqual(matched, trials, row["address"])
            self.assertIn(row["mode"], ("fast", "step"), row["address"])

    def test_extra_row_fields(self) -> None:
        for row in self.extra:
            self.check_fields(row)
            static, in_static = int(row["insn_static"]), int(row["insn_covered_static"])
            self.assertLessEqual(in_static, min(static, int(row["insn_covered"])), row["address"])
            self.assertIn(row["live_form"], ("same", "atomic", "hot") if row["status"] != "untested" else ("-",))

    def test_hot_row_fields(self) -> None:
        for row in self.hot:
            self.check_fields(row)
            self.assertRegex(row["live_sha256"], r"^[0-9a-f]{64}$", row["address"])
            if row["status"] == "untested":
                self.assertEqual(row["form"], "-", row["address"])
                continue
            # exact: the C that was checked is the C the live build compiles.
            self.assertEqual(row["form"] == "exact", row["checked_sha256"] == row["live_sha256"], row["address"])
            self.assertIn(row["form"], ("exact", "no-atomic"), row["address"])

    def test_counts_match_manifest(self) -> None:
        for kind, rows in (("extra", self.extra), ("hot", self.hot)):
            part = self.manifest[kind]
            verified = [r for r in rows if r["status"] == "verified"]
            self.assertEqual(part["status_counts"], {s: sum(1 for r in rows if r["status"] == s) for s in STATUSES})
            self.assertEqual(part["instructions"], {
                "total": sum(int(r["insn_total"]) for r in rows),
                "covered_in_verified": sum(int(r["insn_covered"]) for r in verified),
                "verified_functions_fully_covered": sum(r["insn_covered"] == r["insn_total"] for r in verified)})
            self.assertEqual(part["verified_trials"], {"comparable": sum(int(r["trials"]) for r in verified),
                                                       "matched": sum(int(r["matched"]) for r in verified)})
        self.assertEqual(self.manifest["extra"]["live_form"],
                         {k: sum(r["live_form"] == k for r in self.extra) for k in ("same", "atomic", "hot", "-")})
        self.assertEqual(self.manifest["hot"]["form"],
                         {k: sum(r["form"] == k for r in self.hot) for k in ("exact", "no-atomic", "-")})
        self.assertEqual(self.manifest["hot"]["reach_what_their_od_row_reaches"],
                         sum(r["insn_covered"] == r["ledger_insn_covered"] for r in self.hot if r["status"] == "verified"))

    def test_extra_trials_are_the_ones_the_ledger_counts(self) -> None:
        lines = (LEDGER / "live_extra_trials.tsv").read_text(encoding="ascii").splitlines()
        self.assertEqual(lines[0].split("\t"), ["address", "trials"])
        listed = {address: trials.split(" ") for address, trials in (line.split("\t") for line in lines[1:])}
        self.assertEqual(list(listed), sorted(listed))
        self.assertEqual({r["address"]: int(r["extra"]) for r in self.extra if r["extra"] != "0"},
                         {address: len(trials) for address, trials in listed.items()})
        trials = self.manifest["extra"]["trials"]
        self.assertEqual((trials["functions"], trials["trials"], trials["with_overrides"]),
                         (len(listed), sum(map(len, listed.values())), sum("/" in t for v in listed.values() for t in v)))

    def test_profile_is_well_formed(self) -> None:
        """port/lifted_live/startup_profile.tsv, what `live_verify.py coverage` weighs by: one row per sampled
        function, heaviest first, and the processor time of every sample kind."""
        lines = (LIVE / "startup_profile.tsv").read_text(encoding="ascii").splitlines()
        kinds = {line.split("\t")[1]: int(line.split("\t")[2]) for line in lines if line.startswith("# kind\t")}
        self.assertLessEqual({"G", "H", "R"}, set(kinds))
        rows = [line.split("\t") for line in lines if not line.startswith(("#", "entry"))]
        cycles = [int(n) for _, n in rows]
        self.assertEqual(cycles, sorted(cycles, reverse=True))
        self.assertEqual(sum(cycles), kinds["G"] + kinds["H"])
        self.assertEqual(len({entry for entry, _ in rows}), len(rows))

    def test_battle_profile_is_well_formed(self) -> None:
        """port/lifted_live/battle_profile.tsv, battle_profile_hot.tsv and battle_profile_hot2.tsv (scripts/lift/profile_live.py
        --write-window): a header naming the run and the build, at least 1,000 look rounds in its window, and tables
        that add up: a thread's kinds to its cycles, the threads to the categories, the lifted functions to the
        categories of lifted code, helpers and lift_leave's transfers, heaviest function first."""
        for name in ("battle_profile.tsv", "battle_profile_hot.tsv", "battle_profile_hot2.tsv"):
            with self.subTest(name):
                self.check_window_profile(LIVE / name)

    def check_window_profile(self, path: Path) -> None:
        lines = path.read_text(encoding="ascii").splitlines()
        head = "\n".join(line for line in lines if line.startswith("#"))
        self.assertRegex(head, r"(?m)^# run: live_profile\.exe started live\.exe at \d{4}-\d\d-\d\d \d\d:\d\d:\d\d")
        self.assertRegex(head, r"(?m)^# build: live\.exe sha256 [0-9a-f]{64} .*, lifted\.dll sha256 [0-9a-f]{64} ")
        self.assertNotIn("WRITTEN AFTER THE RUN STARTED", head)
        window = re.search(r"(?m)^# window: .*; (\d+) looks at threads in (\d+) look rounds", head)
        self.assertGreaterEqual(int(window.group(2)), 1000)
        tables: dict[str, list[list[str]]] = {}
        for line in lines:
            if not line.startswith("#"):
                fields = line.split("\t")
                tables.setdefault(fields[0], []).append(fields[1:])
        for thread in tables["thread"]:
            self.assertEqual(int(thread[2]), sum(int(n) for n in thread[4:9]))
        everything = {r[1]: int(r[2]) for r in tables["category"] if r[0] == "all"}
        self.assertEqual(sum(int(r[2]) for r in tables["thread"]), sum(everything.values()))
        main = next(int(r[2]) for r in tables["thread"] if r[1] == "main thread")
        self.assertEqual(main, sum(int(r[2]) for r in tables["category"] if r[0] == "main"))
        functions = [int(r[1]) for r in tables["function"]]
        self.assertEqual(functions, sorted(functions, reverse=True))
        self.assertEqual(sum(functions), sum(n for cat, n in everything.items()
                                             if cat.startswith(("lifted code", "runtime helpers", "helpers",
                                                                "transfers: lift_leave"))))
        self.assertEqual(len({r[0] for r in tables["function"]}), len(functions))


if __name__ == "__main__":
    unittest.main()
