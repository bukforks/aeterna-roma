#!/usr/bin/env python3
"""scripts/lift/profile_live.py without a run: how a samples.tsv line is put in a category (classify), the helper names
a lifted.map gives, the whole-run sums (summarise) when a native stand-in's wrapper runs its atomic form, the look
rounds, and the tables --write-window writes; and the two readers of samples.tsv (profile_live.load_samples and
live_verify.read_profile) on the file live_profile.c writes, whose first and last lines are "#" lines. The tests
are skipped without capstone: profile_live imports live_ops, and live_verify the lifter, which both need it.

The map lines are in the linker's /MAP form (the "Preferred load address" line and the "Start Name Rva+Base Lib:Object"
rows), the live.exe lines in the form live_main.c prints them; their names, addresses, objects and numbers are made up
here for the test, as are the samples' cycles, entries and threads.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
try:
    import live_verify
    import profile_live
except ImportError as error:  # capstone is not installed everywhere (the CI Python jobs install no packages)
    live_verify = profile_live = None
    IMPORT_ERROR = str(error)
else:
    IMPORT_ERROR = ""
NEEDS_CAPSTONE = unittest.skipIf(profile_live is None, f"profile_live and live_verify need capstone: {IMPORT_ERROR}")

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


@NEEDS_CAPSTONE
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


def filetime(posix: float) -> int:
    return int(posix * 1e7) + 116444736000000000


def samples_text(start: float) -> str:
    """A samples.tsv as live_profile.c writes it: the "#" start line, G/H/R/W/M lines, a line cut short when the run
    was ended, and the closing "#" line (milliseconds, time-stamp counter ticks, performance counter ticks and its
    frequency: five fields, the fifth a number)."""
    return "\n".join([
        f"#\t{filetime(start)}",
        "100\t1\tG\t10000010\t40",
        "100\t2\tH\t10000010\t20\tlifted.dll!2000\t-",
        "105\t1\tH\t10000020\t30\tlifted.dll!21000\t-",
        "105\t2\tW\tNtWaitForSingleObject\t10\tsh_WaitForSingleObject\t00000000",
        "110\t1\tR\tm_ID3D11DeviceContext_Unmap\t25\tb11_w_x:d3d11_bridge.c:1\t10000010",
        "120\t1\tG\t10000030\t5",
        "121\t1\tG\t1000",
        "#\t200\t3000\t20\t10",
    ]) + "\n"


@NEEDS_CAPSTONE
class SamplesFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.out / "samples.tsv").write_text(samples_text(time.time()), encoding="utf-8", newline="\n")
        self.enterContext(mock.patch.object(profile_live, "OUT", self.out))

    def test_live_verify_reads_no_sample_from_the_hash_lines(self) -> None:
        cycles, kinds, notes = live_verify.read_profile(self.out / "samples.tsv")
        self.assertEqual(kinds, {"G": 45, "H": 50, "R": 25, "W": 10})
        self.assertEqual(cycles, {0x10000010: 60, 0x10000020: 30, 0x10000030: 5})
        self.assertEqual(notes, [])

    def test_profile_live_reads_the_same_lines(self) -> None:
        rows = profile_live.load_samples()
        self.assertEqual([(r[0], r[1], r[2], r[4]) for r in rows],
                         [(100, "1", "G", 40), (100, "2", "H", 20), (105, "1", "H", 30), (105, "2", "W", 10),
                          (110, "1", "R", 25), (120, "1", "G", 5)])
        self.assertEqual(profile_live.sample_clock()[1], 1500.0)  # 3000 ticks in 20 / 10 seconds

    def test_look_rounds(self) -> None:
        rows = profile_live.load_samples()
        self.assertEqual(profile_live.look_rounds(rows, "1"),
                         "6 looks at threads in 4 look rounds (a round every 5 ms at the median, 6.7 ms on average, "
                         "5 ms at the 90th percentile), 4 of the looks at the main thread")
        self.assertEqual(profile_live.look_rounds(rows[:1], None), "1 looks at threads in 1 look rounds")


@NEEDS_CAPSTONE
class WriteWindowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        run = self.out / "run"
        (run / "map").mkdir(parents=True)
        (run / "lifted.map").write_text(MAP, encoding="utf-8", newline="\n")
        (run / "live.exe").write_bytes(b"exe")
        (run / "lifted.dll").write_bytes(b"dll")
        (self.out / "ticks").mkdir()
        (self.out / "ticks" / "ticks_provenance.json").write_text(json.dumps({
            "written": "2026-01-01T00:00:00", "processes": [{"image": {"path": "R\\live.exe", "sha256": sha(b"exe")}}],
            "command": ["live_profile.exe", "samples.tsv", "R\\lifted.dll", "R\\live.exe", "--max-insns", "0"],
            "native": False, "preferences_at_start": "none", "verdict": "live.exe ended",
            "profiled": "under live_profile.exe (pid 1)"}), encoding="utf-8")
        (self.out / "last_run.txt").write_text("\n".join([
            "[thread] host thread 1 is the main thread",
            "[thread] host thread 2 runs guest thread 1169b4e1",
            "window: the game's window has the foreground",
            "window:                       from frame 150, 35.894 s, 218 frames, 6.07 fps",
            "window d3d11 bridge copies:   Map fills 1 (2 bytes), Unmap whole 3 (4 bytes), Unmap written pages 5 (6 bytes)",
            "[import-time] com!ID3D11DeviceContext#15 calls=7 main_ms=1.500 others_ms=0.000 us_per_call=214.286",
        ]) + "\n", encoding="utf-8")
        self.enterContext(mock.patch.object(profile_live, "OUT", self.out))
        self.enterContext(mock.patch.object(profile_live, "RUN", run))

    def write(self, start: float) -> list[str]:
        (self.out / "samples.tsv").write_text(samples_text(start), encoding="utf-8", newline="\n")
        path = self.out / "window.tsv"
        with contextlib.redirect_stdout(io.StringIO()):
            profile_live.window_report(profile_live.load_samples(), 100, 120, "ms 100-120", 5, SRC,
                                       profile_live.sample_clock()[1], write=path, mods={"10000010": "core"},
                                       notes=["a note"])
        return path.read_text(encoding="utf-8").splitlines()

    def test_the_tables(self) -> None:
        lines = self.write(time.time() + 60.0)
        rows = [line.split("\t") for line in lines if not line.startswith("#")]
        self.assertEqual([r for r in rows if r[0] == "thread"],
                         [["thread", "1", "main thread", "95", "3.1667", "70", "0", "25", "0", "0"],
                          ["thread", "2", "guest thread 1169b4e1", "30", "1.0000", "0", "20", "0", "0", "10"]])
        self.assertEqual([r[1:] for r in rows if r[0] == "function"],
                         [["10000010", "60", "20", "0.4800", "40", "0", "batch_f001.c", "inventory, /Od", "core"],
                          ["10000020", "30", "0", "0.2400", "30", "0", "live_hot_01.c", "hot, /O2", "(not in the module map)"]])
        self.assertEqual([r[1:5] for r in rows if r[0] == "category" and r[1] == "main"],
                         [["main", "lifted code, cold (/Od)", "40", "0.4211"],
                          ["main", "lifted code, hot list (/O2)", "30", "0.3158"],
                          ["main", "Direct3D 11 bridge", "25", "0.2632"]])
        self.assertIn(["item", "all", "m_ID3D11DeviceContext_Unmap", "Direct3D 11 bridge", "25", "0.2000", "0.8333"], rows)
        self.assertEqual([r for r in rows if r[0] == "import"],
                         [["import", "com!ID3D11DeviceContext#15", "7", "1.500", "0.000", "214.286"]])
        self.assertIn("# window: ms 100-120: 100 ms to 120 ms of samples.tsv (0.020 s); 5 looks at threads in 3 look rounds "
                      "(a round every 5 ms at the median, 5.0 ms on average, 5 ms at the 90th percentile), 3 of the looks at "
                      "the main thread", lines)
        self.assertIn(f"# build: live.exe sha256 {sha(b'exe')} (3 bytes), lifted.dll sha256 {sha(b'dll')} (3 bytes): the "
                      f"run's copy in {self.out / 'run'}", lines)
        self.assertIn("# run: live.exe's arguments (ticks/ticks_provenance.json, written 2026-01-01T00:00:00): --max-insns 0", lines)
        self.assertIn("# note: a note", lines)
        self.assertTrue(any(line.startswith("# imports:") and "(\"from frame 150, 35.894 s, 218 frames, 6.07 fps\")" in line
                            for line in lines))

    def test_a_copy_written_after_the_start_is_not_named_as_the_build(self) -> None:
        build = next(line for line in self.write(time.time() - 3600.0) if line.startswith("# build:"))
        self.assertEqual(build.count("WRITTEN AFTER THE RUN STARTED: not what ran"), 2)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


if __name__ == "__main__":
    unittest.main()
