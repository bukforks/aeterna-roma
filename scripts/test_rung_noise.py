#!/usr/bin/env python3
"""scripts/lift/rung_noise.py: two runs' records compared as the rungs compare them, and each difference classed.

The record lines are in the forms the watchers write (Direct3D lines as in test_live_milestones.py, copied from real
records); the arrangements are made here. Needs neither the game nor a run.
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import compare_rungs  # noqa: E402
import rung_noise  # noqa: E402

FACTORY = "create Factory(pIDXGIFactory=* Mode=1 BlockedAdapters=0 PnPID= DriverVersion= EffectsPreference=h)"
ADAPTER = "create Adapter(pIDXGIAdapter=* pIDXGIFactory=* KMTAdapterHandle=h ThunkDLLHandle=* SharedResources=true)"
DEVICE = "create Device(pID3D11Device=* pIDXGIDevice=* pIDXGIAdapter=* CreationFlags=1 FeatureLevel=49408)"
PRESENT = "IDXGISwapChain::Present(SyncInterval=0 dwFlags=0) = 0"
COUNT = "IDXGISwapChain::GetLastPresentCount(pLastPresentCount=*) = 0"
BUFFER = "create Buffer(pID3D11Resource=* Width=64)"
TEXTURE = "create Texture2D(pID3D11Resource=* Width=64)"


class ClassTests(unittest.TestCase):
    def test_lines(self) -> None:
        self.assertEqual(rung_noise.classify(["a", "b"], ["a", "b"])["class"], "same")
        self.assertEqual(rung_noise.classify(["a", "b", "c"], ["a", "c", "b"])["class"], "order only")
        self.assertEqual(rung_noise.classify(["a", "b", "b", "c"], ["a", "b", "c"])["class"], "repeat count")
        content = rung_noise.classify(["a", "b", "x"], ["a", "b", "y", "y"])
        self.assertEqual((content["class"], content["only_a"], content["only_b"], content["samples_b"]), ("content", 1, 2, ["y"]))
        self.assertEqual(content["first_difference"], {"index": 2, "a": "x", "b": "y"})

    def test_threads(self) -> None:
        same = [f"1 {FACTORY}", f"1 {DEVICE}", f"2 {BUFFER}"]
        self.assertEqual(rung_noise.classify_threads(same, [f"1 {FACTORY}", f"2 {BUFFER}", f"1 {DEVICE}"])["class"], "same",
                         "another interleaving of the threads is no difference to compare_d3d")
        renumbered = rung_noise.classify_threads([f"1 {FACTORY}", f"2 {BUFFER}", f"3 {TEXTURE}"], [f"1 {FACTORY}", f"2 {TEXTURE}", f"3 {BUFFER}"])
        self.assertEqual(renumbered["class"], "thread numbering")
        self.assertEqual(renumbered["first_difference"]["thread"], "2")
        moved = rung_noise.classify_threads([f"1 {FACTORY}", f"2 {BUFFER}", f"2 {TEXTURE}"], [f"1 {FACTORY}", f"2 {BUFFER}", f"3 {TEXTURE}"])
        self.assertEqual(moved["class"], "thread assignment")
        presents = rung_noise.classify_threads([f"1 {PRESENT}", f"1 {PRESENT}", f"1 {COUNT}"], [f"1 {PRESENT}", f"1 {COUNT}"])
        self.assertEqual(presents["class"], "repeat count")
        other = rung_noise.classify_threads([f"1 {FACTORY}", f"1 {DEVICE}"], [f"1 {FACTORY}", f"1 {BUFFER}"])
        self.assertEqual((other["class"], other["only_a"], other["only_b"]), ("content", 1, 1))


class FolderTests(unittest.TestCase):
    def folder(self, d3d: list[str], log: list[str], windows: list[str] | None = None) -> Path:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "original.txt").write_text("\n".join(d3d) + "\n", encoding="utf-8")
        (folder / "original_log.txt").write_text("\n".join(compare_rungs.escape(m) for m in log) + "\n", encoding="utf-8")
        (folder / "original_gfx.log.txt").write_text('device_description = "a GPU"\n', encoding="utf-8")
        if windows is not None:
            (folder / "original_windows.txt").write_text("\n".join(windows) + "\n", encoding="utf-8")
        return folder

    def test_two_runs(self) -> None:
        log = ["PRE_DB_APP_INIT: Done Finished VFS load_release (1609ms delta, 2536ms total, 0MB allocated total, 0 bytes delta allocated, "
               "total UniStrings:0)\n", "\n***  TIME TO FIRST FRAME: 9seconds\n", "after the menu\n"]
        a = self.folder([f"1 {FACTORY}", f"1 {ADAPTER}", f"1 {DEVICE}", f"1 {PRESENT}", f"1 {PRESENT}"], log)
        b = self.folder([f"1 {FACTORY}", f"1 {ADAPTER}", f"1 {DEVICE}", f"1 {PRESENT}"],
                        [log[0].replace("1609ms", "1700ms"), log[1].replace("9seconds", "10seconds"), "other text after the menu\n"])
        result = rung_noise.noise(a, b)
        self.assertEqual(result["d3d before the device (adapters)"]["class"], "same")
        self.assertEqual(result["d3d through the first Present (present)"]["class"], "same")
        self.assertEqual(result["d3d (whole record)"]["class"], "repeat count")
        self.assertEqual(result["log through the first-frame banner (menu)"]["class"], "same", "times are masked as the menu check masks them")
        self.assertEqual(result["log, whole record"]["class"], "content")
        self.assertEqual(result["gfx.log.txt (adapters, device)"]["class"], "same")
        self.assertEqual(result["windows as first seen (window)"], {"class": "not compared", "missing": [str(a), str(b)]})
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rung_noise.main([str(a), str(b)]), 1)
        self.assertIn("d3d (whole record): repeat count, 5 lines against 4 on 1 and 1 threads; first difference at thread 1 call 4: "
                      f"A {PRESENT} | B (no more)", out.getvalue())

    def test_runs_launched_differently_are_not_compared(self) -> None:
        """Noise is between two runs launched alike: a run to the menu against a replay is refused, whatever the records."""
        log = ["\n***  TIME TO FIRST FRAME: 9seconds\n"]
        a, b = self.folder([f"1 {FACTORY}"], log), self.folder([f"1 {FACTORY}"], log)
        menu = {"by": "scripts/lift/run_original.py", "run": "20261201_090000", "mode": "menu", "arguments": ["-sptest"], "switches": [],
                "replay_sha256": None}
        replay = {**menu, "run": "20261201_100000", "mode": "replay", "switches": ["DUMP_TICKLOGS 388;", "game_startup_mode replay det_input;"],
                  "replay_sha256": "ab" * 32}
        for folder, launch in ((a, menu), (b, replay)):
            for name in ("provenance", "rungs_provenance"):
                (folder / f"original_{name}.json").write_text(json.dumps({"processes": [], "launch": launch}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rung_noise.main([str(a), str(b)]), 2)
        self.assertEqual(out.getvalue(), "not compared: the two runs were launched differently: A mode menu, arguments -sptest, switches none, "
                                         "replay_sha256 none, preferences none | B mode replay, arguments -sptest, switches DUMP_TICKLOGS 388; "
                                         f"game_startup_mode replay det_input;, replay_sha256 {'ab' * 32}, preferences none\n")
        (b / "original_rungs_provenance.json").write_text(json.dumps({"processes": [], "launch": {**menu, "run": "20261201_093000"}}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rung_noise.main([str(a), str(b)]), 2)
        self.assertEqual(out.getvalue(), f"not compared: the provenances in {b} name different launches\n")
        (b / "original_provenance.json").write_text(json.dumps({"processes": [], "launch": {**menu, "run": "20261201_093000"}}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rung_noise.main([str(a), str(b)]), 0, "two runs to the menu: another stamp is no other launch")
        self.assertTrue(out.getvalue().startswith("launch: A mode menu, arguments -sptest, switches none, replay_sha256 none, preferences none "
                                                  "| B mode menu,"), out.getvalue())
        for name in ("provenance", "rungs_provenance"):
            (b / f"original_{name}.json").unlink()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rung_noise.main([str(a), str(b)]), 0)
        self.assertIn("| B not recorded\n", out.getvalue())

    def test_runs_started_on_other_preferences_are_not_compared(self) -> None:
        """A run to the menu whose profile started on run_original.py's windowed preferences.script.txt against one that
        started on none: launched differently."""
        log = ["\n***  TIME TO FIRST FRAME: 9seconds\n"]
        a, b = self.folder([f"1 {FACTORY}"], log), self.folder([f"1 {FACTORY}"], log)
        menu = {"by": "scripts/lift/run_original.py", "run": "20261201_090000", "mode": "menu", "arguments": ["-sptest"], "switches": [],
                "replay_sha256": None}
        windowed = {**menu, "run": "20261201_100000", "preferences": ["gfx_fullscreen false"]}
        for folder, launch in ((a, menu), (b, windowed)):
            for name in ("provenance", "rungs_provenance"):
                (folder / f"original_{name}.json").write_text(json.dumps({"processes": [], "launch": launch}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rung_noise.main([str(a), str(b)]), 2)
        self.assertTrue(out.getvalue().endswith("preferences none | B mode menu, arguments -sptest, switches none, replay_sha256 none, "
                                                "preferences gfx_fullscreen false\n"), out.getvalue())
        for name in ("provenance", "rungs_provenance"):
            (a / f"original_{name}.json").write_text(json.dumps({"processes": [], "launch": {**windowed, "run": "20261201_110000"}}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rung_noise.main([str(a), str(b)]), 0, "two windowed runs to the menu are launched alike")

    def test_records_of_one_run_in_two_folders_are_not_compared(self) -> None:
        """Two folders whose provenances name the same process hold one run's records twice: no noise floor."""
        log = ["\n***  TIME TO FIRST FRAME: 9seconds\n"]
        a, b = self.folder([f"1 {FACTORY}"], log), self.folder([f"1 {FACTORY}"], log)
        one = {"pid": 16380, "started": "2026-12-01T02:24:38", "image": {"sha256": "1c" * 32}}
        other = {**one, "pid": 22044, "started": "2026-12-01T02:20:45"}
        (a / "original_provenance.json").write_text(json.dumps({"processes": [one]}), encoding="utf-8")
        (b / "original_rungs_provenance.json").write_text(json.dumps({"processes": [other, one]}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rung_noise.main([str(a), str(b)]), 2)
        self.assertEqual(out.getvalue(), f"not compared: {a} and {b} hold records of the same run (pid 16380 started 2026-12-01T02:24:38)\n")
        (b / "original_rungs_provenance.json").write_text(json.dumps({"processes": [other]}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rung_noise.main([str(a), str(b)]), 0, "two processes: two runs")

    def test_no_records(self) -> None:
        empty = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rung_noise.main([str(empty), str(empty)]), 2)


if __name__ == "__main__":
    unittest.main()
