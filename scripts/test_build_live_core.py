#!/usr/bin/env python3
"""build_live.py's guard on the inventory it links: core/functions.tsv against the verified ledger
(port/lifted/ledger_part*.tsv), and untranslated instructions.

Needs neither the game nor a compiler: the tables are small synthetic ones in a temporary folder, the stamp of the
lifting tools is a fixed one, and nothing is lifted.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
from image import Function  # noqa: E402

HASH = {0x10001000: "a" * 64, 0x10002000: "b" * 64, 0x10003000: "c" * 64}
STAMP = {"files": {"lifter.py": "1" * 64}, "capstone": "5.0.7", "image": "2" * 64, "inventory": "3" * 64}
LEDGER_HEAD = "address\tbytes_sha256\tlift_sha256\tstatus\n"


class CoreGuardTest(unittest.TestCase):
    def setUp(self):
        try:
            import build_live
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"build_live does not import: {error}")
        self.build_live = build_live
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.core = self.tmp / "core"
        self.core.mkdir()
        self.ledgers = (self.tmp / "ledger_part1.tsv", self.tmp / "ledger_part2.tsv")
        rows = [f"{a:08x}\t{'0' * 64}\t{h}\tverified\n" for a, h in sorted(HASH.items())]
        self.ledgers[0].write_text(LEDGER_HEAD + "".join(rows[:2]), encoding="utf-8", newline="\n")
        self.ledgers[1].write_text(LEDGER_HEAD + "".join(rows[2:]), encoding="utf-8", newline="\n")
        (self.core / ".lift_stamp").write_text(json.dumps(STAMP), encoding="utf-8")
        for patch in (mock.patch.object(build_live, "CORE", self.core), mock.patch.object(build_live, "LEDGERS", self.ledgers),
                      mock.patch.object(build_live, "lift_stamp", lambda functions: STAMP)):
            patch.start()
            self.addCleanup(patch.stop)
        self.functions = [Function(a, f"f_{a:08x}", ((a, a + 16),), "0" * 64, 0, False) for a in sorted(HASH)]

    def core_table(self, changed: dict[int, str] | None = None, unsupported: dict[int, int] | None = None) -> None:
        """core/functions.tsv as build_batch writes it: the ledger's hashes but for changed, no untranslated instruction
        but for unsupported."""
        rows = [f"{a:08x}\t10\t{(changed or {}).get(a, h)}\t{(unsupported or {}).get(a, 0)}\n" for a, h in sorted(HASH.items())]
        (self.core / "functions.tsv").write_text("entry\tn_insn\tlift_sha256\tn_unsupported\n" + "".join(rows),
                                                  encoding="ascii", newline="\n")

    def ensure(self, allow_untranslated: bool = False) -> str:
        args = argparse.Namespace(relift=False, jobs=None, allow_untranslated=allow_untranslated)
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.build_live.ensure_core(self.functions, args, {})
        return printed.getvalue()

    def check(self) -> tuple[int, str]:
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), mock.patch.object(self.build_live, "load_functions", lambda: tuple(self.functions)):
            code = self.build_live.check_core(argparse.Namespace(slice=None))
        return code, printed.getvalue()

    def test_matching_core_is_linked(self):
        self.core_table()
        self.assertEqual(self.build_live.core_mismatch(), ([], []))
        self.assertEqual(self.ensure(), "")
        code, text = self.check()
        self.assertEqual(code, 0, text)
        self.assertIn("ledger: 0 of 3 functions differ", text)
        self.assertIn("untranslated: 0 functions", text)

    def test_a_stale_hash_stops_the_build(self):
        self.core_table(changed={0x10002000: "d" * 64})
        self.assertEqual(self.build_live.core_mismatch(), ([0x10002000], []))
        with self.assertRaisesRegex(self.build_live.toolchain.BuildError, r"differs from the verified ledger .* in 1 functions: "
                                                                          r"10002000; use --relift"):
            self.ensure()
        code, text = self.check()
        self.assertEqual(code, 1)
        self.assertIn("ledger: 1 of 3 functions differ from port/lifted/ledger_part*.tsv: 10002000", text)

    def test_a_function_the_ledger_lacks_differs(self):
        self.core_table()
        self.ledgers[1].write_text(LEDGER_HEAD, encoding="utf-8", newline="\n")
        self.assertEqual(self.build_live.core_mismatch(), ([0x10003000], []))

    def test_untranslated_instructions_stop_the_build_unless_allowed(self):
        self.core_table(unsupported={0x10003000: 2})
        self.assertEqual(self.build_live.core_mismatch(), ([], [0x10003000]))
        with self.assertRaisesRegex(self.build_live.toolchain.BuildError, r"1 inventory functions have untranslated instructions "
                                                                          r"\(core/unsupported.tsv\): 10003000; --allow-untranslated"):
            self.ensure()
        self.assertEqual(self.ensure(allow_untranslated=True), "")
        self.assertEqual(self.check()[0], 1)

    def test_a_slice_compares_only_its_entries(self):
        self.core_table(changed={0x10003000: "d" * 64}, unsupported={0x10003000: 1})
        self.assertEqual(self.build_live.core_mismatch([0x10001000, 0x10002000]), ([], []))
        self.assertEqual(self.build_live.core_mismatch([0x10003000]), ([0x10003000], [0x10003000]))

    def test_check_core_without_a_stamp_says_the_next_build_lifts(self):
        self.core_table()
        (self.core / ".lift_stamp").unlink()
        code, text = self.check()
        self.assertEqual(code, 1)
        self.assertIn("core/: lifted again by the next build: no core/.lift_stamp", text)


if __name__ == "__main__":
    unittest.main()
