#!/usr/bin/env python3
"""scripts/lift/profile_live.py without a run: how a samples.tsv line is put in a category (classify), the helper names
a lifted.map gives, and the whole-run sums (summarise) when a native stand-in's wrapper runs its atomic form.

The map lines are in the linker's /MAP form (the "Preferred load address" line and the "Start Name Rva+Base Lib:Object"
rows); their names, addresses and objects are made up here for the test, as are the samples' cycles and entries.
"""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import profile_live  # noqa: E402

MAP = """ lifted

 Preferred load address is 0000000180000000

  Address         Publics by Value              Rva+Base               Lib:Object

 0001:00001000       lift_r32                   0000000180002000 f   live_rt.obj
 0001:00001100       lift_leave                 0000000180002100 f   live_rt.obj
 0001:00002000       __longjmp_internal         0000000180003000 f   libvcruntime:longjmp.obj
 0001:00010000       lifted_10000010            0000000180011000 f   batch_f001.obj
 0001:00020000       atomic_10000020            0000000180021000 f   live_hot_01.obj
 0001:00030000       live_native_10000020       0000000180031000 f   live_native.obj
"""
SRC = {"10000010": ("batch_f001.c", "inventory, /Od"), "10000020": ("live_native.c", "native stand-ins (port/native/)"),
       "10000030": ("live_hot_01.c", "hot, /O2")}


class ClassifyTests(unittest.TestCase):
    def setUp(self) -> None:
        run = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (run / "lifted.map").write_text(MAP, encoding="utf-8", newline="\n")
        self.enterContext(mock.patch.object(profile_live, "RUN", run))
        self.helpers = profile_live.helper_names()
        self.tiers = {path: tier for path, tier in SRC.values()}

    def kind(self, row: tuple) -> tuple[str, str]:
        return profile_live.classify(row, SRC, self.helpers, self.tiers)

    def test_the_map(self) -> None:
        self.assertEqual(self.helpers[0], (0x2000, "lift_r32", "live_rt.obj"))
        self.assertEqual(profile_live.helper_name("lifted.dll!2000", self.helpers), "lift_r32 (live_rt.obj)")
        self.assertEqual(profile_live.helper_name("lifted.dll@2010", self.helpers), "lift_r32 (live_rt.obj)+10")
        self.assertEqual(profile_live.helper_name("ucrtbase.dll", self.helpers), "ucrtbase.dll")

    def test_lifted_code_by_tier(self) -> None:
        self.assertEqual(self.kind((0, "1", "G", "10000010", 5)), ("lifted code, cold (/Od)", "lifted 10000010 (batch_f001.c)"))
        self.assertEqual(self.kind((0, "1", "G", "10000030", 5)), ("lifted code, hot list (/O2)", "lifted 10000030 (live_hot_01.c)"))

    def test_helpers_and_transfers(self) -> None:
        self.assertEqual(self.kind((0, "1", "H", "10000010", 5, "lifted.dll!2000", "-")),
                         ("runtime helpers in lifted.dll", "lift_r32 (live_rt.obj)"))
        self.assertEqual(self.kind((0, "1", "H", "10000010", 5, "lifted.dll!2100", "-"))[0], "transfers: lift_leave and its longjmp")
        self.assertEqual(self.kind((0, "1", "H", "10000010", 5, "lifted.dll!3000", "-"))[0], "transfers: lift_leave and its longjmp")
        self.assertEqual(self.kind((0, "1", "H", "10000010", 5, "ucrtbase.dll", "-")), ("helpers outside lifted.dll", "ucrtbase.dll"))

    def test_an_atomic_form_below_its_wrapper_is_lifted_code(self) -> None:
        self.assertEqual(self.kind((0, "1", "H", "10000020", 5, "lifted.dll!21000", "-")),
                         ("lifted code, hot list (/O2)", "lifted 10000020 (live_hot_01.c)"))

    def test_runner_and_waits(self) -> None:
        self.assertEqual(self.kind((0, "1", "R", "m_ID3D11DeviceContext_Unmap", 5, "b11_w_x:d3d11_bridge.c:1", "10000010"))[0],
                         "Direct3D 11 bridge")
        self.assertEqual(self.kind((0, "1", "R", "sh_Sleep", 5, "run:live_main.c:1", "0"))[0], "import shims")
        self.assertEqual(self.kind((0, "1", "R", "find_fn", 5, "run:live_main.c:1", "0"))[0],
                         "transfers: dispatch loop (run, find_fn, guest_call)")
        self.assertEqual(self.kind((0, "1", "W", "NtWaitForMultipleObjects", 5, "sh_WaitForSingleObject", "0"))[0],
                         "used before a wait it was found blocked in (where is not seen)")

    def test_the_whole_run_counts_the_atomic_form_where_it_ran(self) -> None:
        rows = [(0, "1", "H", "10000020", 30, "lifted.dll!21000", "-"), (1, "1", "G", "10000020", 10),
                (2, "1", "G", "10000010", 40), (3, "1", "H", "10000010", 20, "lifted.dll!2000", "-")]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            profile_live.summarise(rows, 5, SRC, {}, helpers=self.helpers)
        text = out.getvalue()
        self.assertIn("lifted code 100.0% (its own instructions  80.0%, helpers it calls  20.0%)", text)
        self.assertIn("   60.0%   60.0%  inventory, /Od", text)
        self.assertIn("   30.0%   30.0%  hot, /O2", text)
        self.assertIn("   10.0%   10.0%  native stand-ins (port/native/)", text)
        self.assertIn("  10000020   40.0%    0%  live_hot_01.c", text)


if __name__ == "__main__":
    unittest.main()
