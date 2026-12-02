#!/usr/bin/env python3
"""scripts/lift/battle_ticks.py without a run: the phase timeline, the comparison of two tick-log folders (tick 0, the
first difference, the engine's desync report, both sides' conditions, the record milestones.py reads), the tick logs'
provenance, the switches both launchers write, and run's driver (drive, with a Python stand-in for live.exe: the stop
file written on a line or the last tick, the game's own end, the kills), its summary.json, and run itself over that
stand-in (the run's profile copied without an earlier run's tick logs, desync report and replays as the run's).

The tick logs the tests write are in the form the engine writes them (lines copied from the salvaged lifted run
generated/lifted/battle_ticks/I_click/ticks: the heading, and the MANAGER::set_battle_phase entry of its tick 276); their
values and sums are made up here and are not the game's. The salvage tests read that folder and are skipped without
it. The image tests, skipped without capstone or the game's DLL, read the phase setter, the notifier and its
predicates that PHASES names.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import struct
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import battle_ticks  # noqa: E402
import provenance  # noqa: E402

try:
    import capstone
    from image import IMAGE_BASE, IMAGE_PATH, load_image
except ImportError as error:  # capstone is not installed everywhere
    capstone = None
    IMPORT_ERROR = str(error)
else:
    IMPORT_ERROR = ""

SALVAGED = ROOT / "generated" / "lifted" / "battle_ticks"
PHASE = battle_ticks.PHASE_ENTRY
SQUAD = "SQUAD::update"


def tick_text(tick: int, entries: list[tuple[str, str]], total: int) -> str:
    """One tick log as the engine writes it (CRLF): the heading, then 'i: NAME\\t\\tV\\t0\\t0\\t\\tLINE n\\t\\tentry ...'."""
    lines = [f"log tick {tick}", "", "", f"LOG FOR TICK {tick} (sum {total:X}, {len(entries)} items logged, stored last {len(entries)}) "
                                         "Destroyed: false Log fails: 0"]
    lines += [f"{i}: {name}\t\t{value}\t0\t0\t\tLINE 7683\t\tentry {i} ({i})     checksum 1DE03" for i, (name, value) in enumerate(entries)]
    return "\r\n".join(lines) + "\r\n"


def write_ticks(folder: Path, ticks: dict[int, list[tuple[str, str]]], replay: bool = True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for tick, entries in ticks.items():
        (folder / f"sync_logger_tick_{tick}{'_replay' if replay else ''}.txt").write_bytes(
            tick_text(tick, entries, 0x1000 + tick + len(entries)).encode("latin1"))
    return folder


def battle(n: int, phases: dict[int, int], squads: int = 2) -> dict[int, list[tuple[str, str]]]:
    """n ticks: the phase entries given (tick -> value), and squad entries from the first conflict value on."""
    out, moving = {}, False
    for tick in range(n):
        entries = []
        if tick in phases:
            entries.append((PHASE, f"{phases[tick]:X}"))
            moving = moving or phases[tick] in battle_ticks.CONFLICT
        if moving:
            entries += [(SQUAD, f"{0xC9EE0000 + 16 * tick + k:X}") for k in range(squads)]
        out[tick] = entries
    return out


PYDNA_LIKE = {3: 1, 5: 2, 7: 3, 276: 7}  # the phase entries the salvaged Pydna logs hold (module text)


class PhaseTests(unittest.TestCase):
    def phases(self, folder: Path) -> tuple[int, str]:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = battle_ticks.phases(argparse.Namespace(dir=str(folder)))
        return code, out.getvalue()

    def test_an_unfinished_battle(self) -> None:
        folder = write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())), battle(300, PYDNA_LIKE))
        code, text = self.phases(folder)
        self.assertEqual(code, 2)
        self.assertEqual(text.splitlines(), ["tick 3: 1 PrebattleWeather", "tick 5: 2 PrebattleCinematic", "tick 7: 3 Deployment",
                                             "tick 276: 7 Deployed", "battle not complete: last phase 7 at tick 276"])

    def test_a_finished_battle(self) -> None:
        folder = write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())), battle(320, {**PYDNA_LIKE, 300: 8, 310: 12}), replay=False)
        code, text = self.phases(folder)
        self.assertEqual(code, 0)
        self.assertIn("tick 300: 8 VictoryCountdown", text)
        self.assertIn("tick 310: C Complete", text)
        self.assertTrue(text.endswith("battle complete at tick 310\n"), text)
        code, text = self.phases(write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())), battle(20, {3: 1, 9: 13})))
        self.assertEqual((code, text.splitlines()[-1]), (0, "battle complete at tick 9"), "D is Complete too")

    def test_values_without_a_name(self) -> None:
        code, text = self.phases(write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())), battle(20, {2: 4, 4: 11, 6: 0})))
        self.assertEqual(code, 2)
        self.assertEqual(text.splitlines()[:3], ["tick 2: 4", "tick 4: B", "tick 6: 0"])

    def test_no_phase_and_no_logs(self) -> None:
        folder = write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())), {0: [], 1: []})
        self.assertEqual(self.phases(folder), (2, f"battle not complete: no {PHASE} entry in 2 ticks\n"))
        self.assertEqual(self.phases(folder / "absent")[0], 2)

    def test_the_names(self) -> None:
        self.assertEqual({v: n for v, (n, _, _) in battle_ticks.PHASES.items()},
                         {1: "PrebattleWeather", 2: "PrebattleCinematic", 3: "Deployment", 5: "Deployment", 6: "Deployed", 7: "Deployed",
                          8: "VictoryCountdown", 9: "Deployed", 10: "Deployed", 12: "Complete", 13: "Complete"})
        self.assertEqual(battle_ticks.COMPLETE, (12, 13))


@unittest.skipUnless((SALVAGED / "I_click" / "ticks").is_dir(), "no salvaged Pydna tick logs in generated/lifted/battle_ticks")
class SalvageTests(unittest.TestCase):
    def test_the_pydna_click_run_s_phases(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = battle_ticks.phases(argparse.Namespace(dir=str(SALVAGED / "I_click" / "ticks")))
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue().splitlines(), ["tick 3: 1 PrebattleWeather", "tick 5: 2 PrebattleCinematic", "tick 7: 3 Deployment",
                                                       "tick 276: 7 Deployed", "battle not complete: last phase 7 at tick 276"])

    @unittest.skipUnless((SALVAGED / "J_replay" / "profile").is_dir(), "no salvaged replay run")
    def test_the_replay_run_writes_what_switches_gives(self) -> None:
        script = SALVAGED / "J_replay" / "profile" / "The Creative Assembly" / "Rome2" / "scripts" / "user.script.txt"
        self.assertEqual(battle_ticks.script_bytes(battle_ticks.switches(388, replay=True)), script.read_bytes())


class SwitchTests(unittest.TestCase):
    def test_switches(self) -> None:
        self.assertEqual(battle_ticks.script_bytes(battle_ticks.switches(388, replay=True)),
                         b"constant_random_seed true;\r\nDUMP_TICKLOGS 388;\r\nforce_exit_after_battle true;\r\ngame_startup_mode replay det_input;\r\n")
        self.assertEqual(battle_ticks.switches(200), ["constant_random_seed true", "DUMP_TICKLOGS 200", "force_exit_after_battle true",
                                                      "game_startup_mode battle script\\py_pydna\\py_battle.xml"])
        self.assertIn("ALWAYS_SAVE_BATTLE_REPLAY true", battle_ticks.switches(600, save_replay=True))
        self.assertEqual(battle_ticks.switches(None, force_exit=False), ["constant_random_seed true",
                                                                         "game_startup_mode battle script\\py_pydna\\py_battle.xml"])

    def test_modes(self) -> None:
        sw = battle_ticks.switches
        self.assertEqual(sw(None, mode="front_end"), [], "the front end is the mode without a switch (0x100e3202)")
        self.assertEqual(sw(None, mode="front_end", extra=["constant_random_seed true"]), ["constant_random_seed true"])
        self.assertEqual(sw(None, mode="campaign"), ["constant_random_seed true", "game_startup_mode campaign"])
        self.assertEqual(sw(None, mode="campaign_load", mode_arg="save_games\\a.save"),
                         ["constant_random_seed true", "game_startup_mode campaign_load save_games\\a.save"])
        self.assertEqual(sw(50, mode="benchmark"), ["constant_random_seed true", "DUMP_TICKLOGS 50", "force_exit_after_battle true",
                                                    "game_startup_mode benchmark"])
        self.assertEqual(sw(None, mode="replay")[-1], "game_startup_mode replay det_input")
        self.assertEqual(sw(None, mode="battle", mode_arg="x.xml")[-1], "game_startup_mode battle x.xml")
        self.assertEqual(sw(None, mode="battle_logger", mode_arg="0 true x.xml")[-2:],
                         ["force_exit_after_battle true", "game_startup_mode battle_logger 0 true x.xml"])
        self.assertEqual(sw(None, mode="battle_logger")[-1], "game_startup_mode battle_logger 0 false script\\py_pydna\\py_battle.xml")
        for bad in ({"mode": "naval"}, {"mode": "campaign_load"}, {"mode": "battle", "mode_arg": "a;b"},
                    {"mode": "battle", "extra": ["x\ny"]}, {"mode": "battle_logger", "mode_arg": "1 false x.xml"},
                    {"mode": "battle_logger", "mode_arg": "x.xml"}, {"mode": "battle_logger", "mode_arg": ""}):
            with self.assertRaises(ValueError, msg=str(bad)):
                sw(None, **bad)
        self.assertEqual(set(battle_ticks.BATTLE_MODES) - set(battle_ticks.MODES), set())

    def test_set_lines(self) -> None:
        self.assertEqual(battle_ticks.set_lines(["DUMP_TICKLOGS=5", " x_y = 1 2 "]), ["DUMP_TICKLOGS 5", "x_y 1 2"])
        self.assertEqual(battle_ticks.set_lines(None), [])
        for bad in ("novalue", "=1", "a b=1", "a="):
            with self.assertRaises(ValueError, msg=bad):
                battle_ticks.set_lines([bad])

    def test_screenshot_paths(self) -> None:
        folder = Path("shots")
        self.assertEqual(battle_ticks.screenshot_paths("150, 300;500", folder),
                         {150: folder / "frame_150.bmp", 300: folder / "frame_300.bmp", 500: folder / "frame_500.bmp"})
        self.assertEqual(battle_ticks.screenshot_paths(None, folder), {})
        self.assertEqual(battle_ticks.screenshot_paths("on2+300,40", folder),
                         {"on2+300": folder / "frame_on2+300.bmp", 40: folder / "frame_40.bmp"})
        for bad in ("0", "a", "1.5", "on0+5", "on2", "on1+x"):
            with self.assertRaises(SystemExit, msg=bad):
                battle_ticks.screenshot_paths(bad, folder)


# A stand-in for live.exe in drive()'s tests: it prints the lines it is given, writes tick logs, and ends as its
# arguments say; given --stop-file it looks for that file every 0.1 s and ends as live.exe does when it appears.
FAKE_LIVE = r'''
import sys, time, pathlib
args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
stop = pathlib.Path(args["--stop-file"])
for line in filter(None, args.get("--lines", "").split("|")):
    print(line, flush=True)
    time.sleep(0.1)
logs = pathlib.Path(args["--logs"])
for k in range(int(args.get("--ticks", "0"))):
    logs.mkdir(exist_ok=True)
    (logs / f"sync_logger_tick_{k}.txt").write_text("tick", encoding="ascii")
    time.sleep(0.2)
if args.get("--end") == "exit":
    print("REACHED: entry_point returned 0", flush=True)
    sys.exit(0)
t0 = time.monotonic()
while time.monotonic() - t0 < float(args.get("--wait", "30")):
    if stop.exists() and args.get("--end") != "ignore":
        print("REACHED: stop file seen after 1.000 s, 0 frames presented (--stop-file x)", flush=True)
        sys.exit(0)
    time.sleep(0.1)
sys.exit(3)
'''


class DriveTests(unittest.TestCase):
    """battle_ticks.drive with a stand-in for live.exe: the clean stop by stop file, by line and by tick, the game's own
    end, and the kills."""

    def setUp(self) -> None:
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fake = self.dir / "fake_live.py"
        self.fake.write_text(FAKE_LIVE, encoding="utf-8")
        self.logs, self.stop = self.dir / "logs", self.dir / battle_ticks.STOP_FILE

    def drive(self, *fake_args: str, ticks: int | None = None, lines: list[str] | None = None, stall: float = 60.0,
              limit: float = 60.0) -> dict:
        cmd = [sys.executable, "-I", self.fake, "--stop-file", self.stop, "--logs", self.logs, *fake_args]
        return battle_ticks.drive(cmd, self.dir, self.logs, self.stop, ticks=ticks, stop_lines=lines or [], stall=stall,
                                  limit=limit, poll=0.2)

    def test_a_line_stops_the_run_by_the_stop_file(self) -> None:
        r = self.drive("--lines", "guest: one|***  TIME TO FIRST FRAME: 9seconds|guest: two", lines=[r"TIME TO FIRST FRAME"])
        self.assertEqual(r["verdict"], "line matched /TIME TO FIRST FRAME/: ***  TIME TO FIRST FRAME: 9seconds")
        self.assertEqual((r["exit_code"], r["killed"], r["stop_requested"]), (0, None, True))
        self.assertIn("REACHED: stop file seen", r["out"])
        self.assertTrue(self.stop.is_file())
        times = (self.dir / "line_times.tsv").read_text(encoding="utf-8").splitlines()
        self.assertEqual([t.split("\t")[1:] for t in times[:2]], [["out", "guest: one"], ["out", "***  TIME TO FIRST FRAME: 9seconds"]])
        self.assertEqual((self.dir / "run.txt").read_text(encoding="utf-8").splitlines()[0], "guest: one")

    def test_the_last_tick_stops_the_run(self) -> None:
        r = self.drive("--ticks", "3", ticks=3)
        self.assertEqual((r["verdict"], r["exit_code"]), ("reached tick 2", 0))

    def test_the_game_s_own_end(self) -> None:
        r = self.drive("--lines", "guest: x", "--end", "exit", lines=[r"never"])
        self.assertEqual((r["verdict"], r["exit_code"], r["stop_requested"]), ("live.exe ended by itself, exit code 0", 0, False))
        self.assertFalse(self.stop.exists())

    def test_a_stop_file_left_unanswered_is_a_kill(self) -> None:
        with unittest.mock.patch.object(battle_ticks, "STOP_GRACE", 1.0):
            r = self.drive("--lines", "go", "--end", "ignore", lines=["go"])
        self.assertEqual((r["verdict"], r["exit_code"]), ("killed: the stop file did not end it in 1 s", None))

    def test_a_stall_is_dumped_and_killed(self) -> None:
        dumped = []
        with unittest.mock.patch.object(battle_ticks, "dump_guest_threads", lambda pid, d: dumped.append(pid)):
            r = self.drive("--wait", "30", stall=1.0)
        self.assertEqual((r["verdict"], r["exit_code"]), ("killed: no output and no new tick for 1 s", None))
        self.assertEqual(dumped, [r["pid"]])

    def test_the_time_limit_is_a_kill(self) -> None:
        r = self.drive("--wait", "30", limit=1.5)
        self.assertEqual((r["verdict"], r["exit_code"]), ("killed: over 2 s", None))


class SummaryTests(unittest.TestCase):
    def summary(self, out: str, code: int | None = 0, killed: str | None = None, change: str = "", run_dir: Path | None = None,
                profile_before: dict | None = None, command: tuple = ("live.exe",)) -> dict:
        result = {"verdict": "v", "stop_requested": False, "killed": killed, "exit_code": code, "out": out, "err": "", "pid": 1,
                  "seconds": 2.04}
        run_dir = run_dir or Path(self.enterContext(tempfile.TemporaryDirectory()))
        return battle_ticks.summarize(result, run_dir, mode="front_end", switch_lines=[], command=list(command), shots={},
                                      display_change=change, profile_before=profile_before)

    def test_probes_frames_and_phases(self) -> None:
        """The item's fixture: 'REACHED: guest address 1018583f' and 'probe hits: 1018583f=2' give those values; the
        first-hit line also after unfinished guest output (live.exe's report lines are in the form live_main.c prints)."""
        out = ("Opening database: Done Recruitable unit fixups (10ms delta, 79271ms total, 0MREACHED: guest address 1018583f, "
               "first at 134.006 s, thread 12636 (main)\nREACHED: guest address 11056dba, first at 135.176 s, thread 9\n"
               "frames presented:             728, 0 of them answered DXGI_STATUS_OCCLUDED (the window's content not visible)\n"
               "probe hits:                   1018583f=2 101857d0=0 11056dba=1\n")
        run_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write_ticks(run_dir / "ticks", battle(12, {3: 1, 9: 6, 11: 4}), replay=False)
        s = self.summary(out, run_dir=run_dir)
        self.assertEqual(s["reached"], ["REACHED: guest address 1018583f, first at 134.006 s, thread 12636 (main)",
                                        "REACHED: guest address 11056dba, first at 135.176 s, thread 9"])
        self.assertEqual(s["probes_first"], {"1018583f": 134.006, "11056dba": 135.176})
        self.assertEqual(s["probe_hits"], {"1018583f": 2, "101857d0": 0, "11056dba": 1})
        self.assertEqual((s["frames_presented"], s["tick_logs"]), (728, 12))
        self.assertEqual(s["phases"], [{"tick": 3, "value": "1", "name": "PrebattleWeather"}, {"tick": 9, "value": "6", "name": "Deployed"},
                                       {"tick": 11, "value": "4", "name": None}])
        bare = self.summary("")
        self.assertEqual((bare["probe_hits"], bare["probes_first"], bare["frames_presented"], bare["phases"]), (None, {}, None, []))
        self.assertEqual(self.summary("probe hits:                   none built in\n")["probe_hits"], {})

    @unittest.skipUnless((SALVAGED / "m_fe_quit" / "run.txt").is_file(), "no front-end run of 2026-12-01 02:09 in this checkout")
    def test_the_front_end_run_s_probes(self) -> None:
        """The review's case: run.txt line 1406 has the FrontendScreenTransition probe's first hit after guest output."""
        text = (SALVAGED / "m_fe_quit" / "run.txt").read_text(encoding="utf-8", errors="replace")
        s = self.summary(text)
        self.assertIn("REACHED: guest address 11056dba, first at 134.006 s, thread 12636 (main)", s["reached"])
        self.assertEqual((s["probe_hits"]["11056dba"], s["probe_hits"]["10eba53b"], s["frames_presented"]), (1, 1, 728))

    def test_the_files_the_game_wrote(self) -> None:
        run_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        rome2 = run_dir / "profile" / "The Creative Assembly" / "Rome2"
        (rome2 / "scripts").mkdir(parents=True)
        (rome2 / "scripts" / "preferences.script.txt").write_bytes(b"a")
        (rome2 / "scripts" / "user.script.txt").write_bytes(b"")
        before = battle_ticks.profile_files(run_dir / "profile")
        self.assertEqual(sorted(before), ["The Creative Assembly/Rome2/scripts/preferences.script.txt",
                                          "The Creative Assembly/Rome2/scripts/user.script.txt"])
        (rome2 / "scripts" / "preferences.script.txt").write_bytes(b"bb")
        (rome2 / "save_games").mkdir()
        (rome2 / "save_games" / "a.save").write_bytes(b"ccc")
        write_ticks(rome2 / "logs", {0: []})
        s = self.summary("", run_dir=run_dir, profile_before=before)
        self.assertEqual([(f["path"], f["bytes"], f["new"]) for f in s["profile_written"]],
                         [("The Creative Assembly/Rome2/save_games/a.save", 3, True),
                          ("The Creative Assembly/Rome2/scripts/preferences.script.txt", 2, False)])
        self.assertIsNone(self.summary("")["profile_written"], "not read")

    def test_the_saves_a_run_starts_from(self) -> None:
        """--profile-from: the save_games and replays files of the copy at the start, by SHA-256; other files are
        neither; and how many tick logs the copy left out."""
        before = {"The Creative Assembly/Rome2/save_games/a.save": "11", "The Creative Assembly/Rome2/save_games/sub/b.save": "22",
                  "The Creative Assembly/Rome2/scripts/user.script.txt": "33", "save_games": "44",
                  "The Creative Assembly/Rome2/replays/r.replay": "55"}
        self.assertEqual(battle_ticks.profile_from("t1", before, 3),
                         {"run": "t1", "save_games": {"The Creative Assembly/Rome2/save_games/a.save": "11",
                                                      "The Creative Assembly/Rome2/save_games/sub/b.save": "22"},
                          "replays": {"The Creative Assembly/Rome2/replays/r.replay": "55"}, "engine_logs_left_out": 3})

    def test_the_game_s_quit(self) -> None:
        out = ("[module] GetModuleHandleW(\"mscoree.dll\") from 1168d2ff: not loaded, NULL\nREACHED: guest address 10eba53b, first at 1 s\n"
               "REACHED: entry_point returned 0\n[launcher] WinMain returns 0\nREACHED: process exit, code 0\n"
               "display mode: \\\\.\\DISPLAY1 3840x2160 60 Hz 32 bpp at the start and at the end\n")
        s = self.summary(out)
        self.assertTrue(s["clean"])
        self.assertEqual(s["end"], ["REACHED: entry_point returned 0", "[launcher] WinMain returns 0", "REACHED: process exit, code 0"])
        self.assertEqual(s["modules"], ["[module] GetModuleHandleW(\"mscoree.dll\") from 1168d2ff: not loaded, NULL"])
        self.assertEqual(len(s["reached"]), 3)
        self.assertTrue(s["display_mode"].startswith("display mode: "))

    def test_a_guest_exit_code_is_its_own(self) -> None:
        out = "REACHED: guest ExitProcess(3), called from 1168d2a7 on thread 5 at frame 9\n"
        self.assertTrue(self.summary(out, code=3)["clean"])
        self.assertFalse(self.summary(out, code=1)["clean"])

    def test_the_survey_and_the_last_frame(self) -> None:
        """live.exe --survey's report (its imports in first-call order) makes a run not clean; --last-frame's screenshot
        line is kept. A survey run that called no import without a shim prints no SURVEY lines in its report and stays
        clean."""
        survey = ("SURVEY RUN, NOT EXECUTION: 4 calls to 2 imports without a shim returned 0. In first-call order:\n"
                  "  KERNEL32.dll!GetFileTime x3\n  WS2_32.dll!WSAIoctl x1\nimports called: Sleep=4\n")
        s = self.summary(survey)
        self.assertEqual((s["survey"], s["clean"]), (["KERNEL32.dll!GetFileTime x3", "WS2_32.dll!WSAIoctl x1"], False))
        shot = "REACHED: saved screenshot X:\\a b\\shots\\last_frame.bmp (3840x2160 fmt=28) at frame 548\n"
        s = self.summary(shot)
        self.assertEqual((s["survey"], s["clean"], s["last_frame"]), ([], True, shot.rstrip("\n")))
        self.assertIsNone(self.summary("REACHED: saved screenshot X:\\shots\\frame_300.bmp (3840x2160 fmt=28) at frame 300\n")["last_frame"])

    def test_a_survey_run_without_the_report(self) -> None:
        """An import without a shim returns 0 without a line; live.exe lists them only in its report. The report's lines
        are c1_main_rome's (battle_ticks.py run --survey of 2026-12-01 04:12, run.txt lines 1643 and 1652, the second cut
        after its first entry); the probe line is in the runner's form with its time made up."""
        hit = "REACHED: guest address 107b34ba, first at 12.345 s, thread 7\n"
        first, last = "static imports with a shim:   379 of 615\n", "imports called: RegOpenKeyExA=9\n"
        surveyed = ("live.exe", "--stop-after", "107b34ba+60", "--survey", "stack_bytes.tsv")
        s = self.summary(hit + first + last, command=surveyed)
        self.assertEqual((s["survey"], s["clean"]), ([], True), "the report, with no SURVEY lines: none was called")
        killed = self.summary(hit, code=None, killed="no output and no new tick for 900 s", command=surveyed)
        self.assertEqual((killed["survey"], killed["clean"]), (None, False), "the review's case: --stall killed it")
        for out in (hit, hit + first, hit + last, hit + last + first):
            s = self.summary(out, command=surveyed)
            self.assertEqual((s["survey"], s["clean"]), (None, False), f"no whole report, exit code 0: {out!r}")
        self.assertEqual(self.summary(hit)["survey"], [], "not a --survey run: an import without a shim is a STOP")

    def test_what_is_not_clean(self) -> None:
        self.assertFalse(self.summary("STOP: unimplemented import\n")["clean"])
        glued = self.summary("Opening database: Done (10ms delta, 0MSTOP: unimplemented import\n")
        self.assertEqual((glued["clean"], glued["stop"]), (False, ["STOP: unimplemented import"]))
        self.assertFalse(self.summary("", code=None, killed="over 9 s")["clean"])
        self.assertFalse(self.summary("", change="the launcher read a before the run and b after it")["clean"])
        self.assertFalse(self.summary("", code=1)["clean"])


class RunTests(unittest.TestCase):
    """battle_ticks.run itself, from its command line, with FAKE_LIVE in live.exe's place (run_log.run is handed the
    stand-in's command, its logs the run's profile's) and the checkout lock, the slot, git, the launcher line, the
    display readings and the image description stood in: what the run's profile starts with and what the run keeps."""

    def setUp(self) -> None:
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.live, self.out = self.dir / "live", self.dir / "battle_ticks"
        self.live.mkdir()
        for name in ("live.exe", "lifted.dll", "image.bin"):
            (self.live / name).write_bytes(f"a stand-in {name}".encode())
        fake = self.dir / "fake_live.py"
        fake.write_text(FAKE_LIVE, encoding="utf-8")
        self.fake_args: list[str] = []
        real = battle_ticks.run_log.run

        def run(cmd: list, log: Path, **kw):
            logs = Path(cmd[cmd.index("--profile") + 1]) / "The Creative Assembly" / "Rome2" / "logs"
            return real([sys.executable, "-I", str(fake), "--stop-file", cmd[cmd.index("--stop-file") + 1], "--logs", str(logs),
                         *self.fake_args], log, **kw)

        slot = unittest.mock.Mock(mode="shared")
        self.asked: list[bool] = []  # acquire's exclusive

        def acquire(*a, exclusive=True, **k):
            self.asked.append(exclusive)
            slot.mode = "exclusive" if exclusive else "shared"
            return slot

        for target, name, value in ((battle_ticks, "OUT", self.out), (battle_ticks, "LIVE", self.live),
                                    (battle_ticks.live_lock, "checkout_lock", lambda *a, **k: slot),
                                    (battle_ticks.live_lock, "acquire", acquire),
                                    (battle_ticks.run_archive, "commit", lambda *a, **k: ("0" * 40, False)),
                                    (battle_ticks.run_log, "run", run), (battle_ticks.run_log, "launcher_line", lambda *a, **k: "launcher: x"),
                                    (battle_ticks.run_log, "desktop_modes", lambda: "one mode"),
                                    (battle_ticks.provenance, "describe_image", lambda exe, pid, bits: {"pid": pid, "image": {"path": str(exe)}})):
            self.enterContext(unittest.mock.patch.object(target, name, value))

    def run_it(self, *argv: str) -> tuple[int, Path, dict]:
        args = battle_ticks.parser().parse_args(["run", "R", *argv, "--limit", "30"])
        with contextlib.redirect_stdout(io.StringIO()):
            code = battle_ticks.run(args)
        run_dir = self.out / "R"
        return code, run_dir, json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))

    def earlier_run(self, folder: Path) -> Path:
        """A profile as a battle run leaves it: its tick logs 0-4 and a desync report, a replay, a save, a game log."""
        rome2 = folder / "The Creative Assembly" / "Rome2"
        write_ticks(rome2 / "logs", battle(5, {1: 1}), replay=False)
        (rome2 / "logs" / battle_ticks.DESYNC).write_text("desync at tick 3", encoding="utf-8")
        (rome2 / "logs" / "mods.log.txt").write_bytes(b"data.pack\r\n")
        (rome2 / "replays").mkdir()
        (rome2 / "replays" / "battle_live.replay").write_bytes(b"the earlier run's replay")
        (rome2 / "save_games").mkdir()
        (rome2 / "save_games" / "a.save").write_bytes(b"a save")
        return rome2

    def test_a_profile_from_another_run_brings_its_saves_not_its_tick_logs(self) -> None:
        """The review's case (--mode replay --mode-arg battle_live --profile-from I_click --ticks N): the earlier run's
        last tick log does not stop the run, and its logs, desync report and replay are not taken as the run's. The
        stand-in writes ticks 0 and 1 and waits 3 s for a stop file that tick 4 would have made."""
        self.earlier_run(self.out / "I" / "profile")
        self.fake_args = ["--ticks", "2", "--wait", "3"]
        code, run_dir, s = self.run_it("--mode", "replay", "--mode-arg", "battle_live", "--profile-from", "I", "--ticks", "5")
        self.assertEqual((s["verdict"], s["exit_code"], code), ("live.exe ended by itself, exit code 3", 3, 1))
        self.assertEqual(sorted(f.name for f in (run_dir / "ticks").iterdir()),
                         ["sync_logger_tick_0.txt", "sync_logger_tick_1.txt", battle_ticks.TICK_PROVENANCE])
        self.assertEqual({f.read_text(encoding="ascii") for f in (run_dir / "ticks").glob("sync_logger_tick_*.txt")}, {"tick"})
        self.assertEqual(sorted(battle_ticks.read_tick_provenance(run_dir / "ticks")["records"]),
                         ["sync_logger_tick_0.txt", "sync_logger_tick_1.txt"])
        self.assertEqual((s["tick_logs"], s["desync"]), (2, False))
        self.assertEqual(list((run_dir / "replays").iterdir()), [], "the earlier run's replay is not the run's")
        rome2 = run_dir / "profile" / "The Creative Assembly" / "Rome2"
        self.assertTrue((rome2 / "replays" / "battle_live.replay").is_file(), "the replay mode's replay is in the profile")
        self.assertFalse((rome2 / "logs" / battle_ticks.DESYNC).exists())
        self.assertEqual(s["profile_from"],
                         {"run": "I", "save_games": {"The Creative Assembly/Rome2/save_games/a.save": battle_ticks.sha256(rome2 / "save_games" / "a.save")},
                          "replays": {"The Creative Assembly/Rome2/replays/battle_live.replay": battle_ticks.sha256(rome2 / "replays" / "battle_live.replay")},
                          "engine_logs_left_out": 6})
        self.assertEqual(len(battle_ticks.tick_logs(self.out / "I" / "profile" / "The Creative Assembly" / "Rome2" / "logs")), 6,
                         "the earlier run's folder is not changed")

    def test_the_build_s_profile_and_the_launcher_s_replay(self) -> None:
        """The build's profile is copied the same way, and a --replay FILE is still kept in replays/."""
        self.earlier_run(self.live / "profile")
        replay = self.dir / "input.replay"
        replay.write_bytes(b"a replay to play")
        self.fake_args = ["--lines", "guest: one", "--end", "exit"]
        code, run_dir, s = self.run_it("--replay", str(replay), "--ticks", "5")
        self.assertEqual((s["verdict"], s["clean"], code), ("live.exe ended by itself, exit code 0", True, 0))
        self.assertEqual((s["tick_logs"], s["desync"], "profile_from" in s), (0, False, False))
        self.assertEqual(sorted(f.name for f in (run_dir / "replays").iterdir()), ["det_input.replay"])
        self.assertEqual((run_dir / "replays" / "det_input.replay").read_bytes(), b"a replay to play")

    def test_the_launcher_s_replay_is_kept_when_the_copied_profile_held_the_same(self) -> None:
        """A --replay FILE whose bytes the copied profile already holds under the launcher's name (a run of the same
        replay left it there) is still kept in replays/: it is this run's input, not a replay the copy brought."""
        rome2 = self.earlier_run(self.live / "profile")
        replay = self.dir / "input.replay"
        replay.write_bytes(b"a replay to play")
        (rome2 / "replays" / f"{battle_ticks.REPLAY_NAME}.replay").write_bytes(b"a replay to play")
        self.fake_args = ["--lines", "guest: one", "--end", "exit"]
        code, run_dir, s = self.run_it("--replay", str(replay), "--ticks", "5")
        self.assertEqual((s["verdict"], code), ("live.exe ended by itself, exit code 0", 0))
        self.assertEqual(sorted(f.name for f in (run_dir / "replays").iterdir()), ["det_input.replay"])
        self.assertEqual((run_dir / "replays" / "det_input.replay").read_bytes(), b"a replay to play")

    def test_windowed_starts_on_the_original_s_preferences(self) -> None:
        """--windowed: the run's profile starts with the preferences.script.txt of every launch of the original, in
        place of the build profile's own, and ticks_provenance.json says it in the original's words (the string
        test_run_original's TickPreferencesTests holds the original's launcher to); without it the build profile's file
        is the run's."""
        rome2 = self.live / "profile" / "The Creative Assembly" / "Rome2"
        (rome2 / "scripts").mkdir(parents=True)
        (rome2 / "scripts" / "preferences.script.txt").write_bytes(b"gfx_fullscreen true;\r\n")
        self.fake_args = ["--lines", "guest: one", "--end", "exit"]
        code, run_dir, _ = self.run_it("--windowed")
        self.assertEqual(code, 0)
        written = run_dir / "profile" / "The Creative Assembly" / "Rome2" / "scripts" / "preferences.script.txt"
        self.assertEqual(written.read_bytes(), b"gfx_fullscreen false;\r\n")
        self.assertEqual(battle_ticks.read_tick_provenance(run_dir / "ticks")["preferences_at_start"],
                         f"sha256 {hashlib.sha256(b'gfx_fullscreen false;' + bytes([13, 10])).hexdigest()} (gfx_fullscreen false)")
        code, run_dir, _ = self.run_it()
        self.assertEqual(battle_ticks.read_tick_provenance(run_dir / "ticks")["preferences_at_start"],
                         f"sha256 {hashlib.sha256(b'gfx_fullscreen true;' + bytes([13, 10])).hexdigest()} (from {self.live / 'profile'})")
        self.assertEqual((rome2 / "scripts" / "preferences.script.txt").read_bytes(), b"gfx_fullscreen true;\r\n", "the build's profile is not changed")

    def test_a_shared_slot_unless_exclusive(self) -> None:
        """An ordinary run takes a shared live-run slot, --exclusive every slot; summary.json's live_slot says which."""
        self.fake_args = ["--lines", "guest: one", "--end", "exit"]
        self.assertEqual(self.run_it()[2]["live_slot"], "shared")
        self.assertEqual(self.run_it("--exclusive")[2]["live_slot"], "exclusive")
        self.assertEqual(self.asked, [False, True])


class Sides:
    """Two run folders laid out as the launchers leave them: <run>/ticks and <run>/profile (run_original.py's layout)."""

    def __init__(self, root: Path, n: int = 12, phases: dict[int, int] | None = None, replay: bytes = b"a stand-in replay") -> None:
        self.root = root
        self.dirs = {}
        for role in ("original", "lifted"):
            run = root / role
            profile = run / "profile"
            (profile / "scripts").mkdir(parents=True)
            (profile / "scripts" / "user.script.txt").write_bytes(battle_ticks.script_bytes(battle_ticks.switches(n, replay=True)))
            (profile / "replays").mkdir()
            (profile / "replays" / "det_input.replay").write_bytes(replay)
            (profile / "logs").mkdir()
            (profile / "logs" / "mods.log.txt").write_bytes(b"data.pack\r\n\tthis is a RELEASE pack\r\n")
            self.dirs[role] = write_ticks(run / "ticks", battle(n, phases or {1: 1, 3: 3, 8: 7}))

    def vouch(self, role: str, image: dict, dll: str, prefs: str = "none") -> None:
        battle_ticks.write_tick_provenance(self.dirs[role], role, [{"pid": 1, "image": image, "dll": {"sha256": dll}, "layer": ""}],
                                           game_arguments=[], preferences_at_start=prefs)

    def compare(self, record: Path | None = None) -> tuple[int, str]:
        args = argparse.Namespace(a=str(self.dirs["original"]), b=str(self.dirs["lifted"]), record=str(record) if record else None)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = battle_ticks.compare(args)
        return code, out.getvalue()


PINNED = {"path": r"X:\decompilation\Total War Rome II\Rome2.exe", "sha256": provenance.PINNED_EXE_SHA256}


class CompareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_identical_sides(self) -> None:
        sides = Sides(self.root)
        sides.vouch("original", PINNED, provenance.PINNED_DLL_SHA256)
        sides.vouch("lifted", {"path": "live.exe", "sha256": "1" * 64}, "2" * 64)
        code, text = sides.compare(self.root / "record.json")
        self.assertEqual(code, 0, text)
        lines = text.splitlines()
        self.assertEqual(lines[:4], ["ticks: A 12, B 12, both 12, identical 12", "identical ticks with entries: 6 (11 entries)", "tick 0: identical",
                                     "conflict phase: MANAGER::set_battle_phase 7 at tick 8 on both, every tick through it identical"])
        self.assertTrue(lines[4].startswith("conditions: the same; replay "), lines[4])
        self.assertEqual(lines[-1], "no differing tick")
        record = json.loads((self.root / "record.json").read_text(encoding="utf-8"))
        self.assertTrue(record["conditions"]["same"])
        self.assertEqual((record["ticks"]["both"], record["ticks"]["identical"], record["ticks"]["tick0"]), (12, 12, "identical"))
        self.assertEqual(record["ticks"]["conflict"], {"tick": 8, "value": "7", "identical_through": True})
        self.assertEqual(record["sides"]["original"]["provenance"]["records_vouched"], 12)
        self.assertNotIn("records", record["sides"]["original"]["provenance"], "the hashes stay beside the logs")
        self.assertIsNone(record["sides"]["lifted"]["unvouched"])

    def test_a_differing_tick(self) -> None:
        sides = Sides(self.root)
        moved = sides.dirs["lifted"] / "sync_logger_tick_10_replay.txt"
        moved.write_bytes(moved.read_bytes().replace(b"C9EE00A1", b"C9EE00A2"))
        code, text = sides.compare()
        self.assertEqual(code, 1)
        self.assertIn("FIRST DIFFERING TICK 10: A sum 100C (2 items), B sum 100C (2 items); 1 ticks differ", text,
                      "the same sum: a stand-in file whose heading was not changed with its entry")
        self.assertIn(f"  first differing entry 1:\n    A {SQUAD}\tC9EE00A1\t0\t0\t7683\n    B {SQUAD}\tC9EE00A2\t0\t0\t7683", text)

    def test_tick_0_is_named(self) -> None:
        sides = Sides(self.root)
        zero = sides.dirs["lifted"] / "sync_logger_tick_0_replay.txt"
        zero.write_bytes(zero.read_bytes().replace(b"sum 1000", b"sum 1001"))
        code, text = sides.compare()
        self.assertEqual(code, 1)
        self.assertIn("tick 0: different", text)
        zero.unlink()
        self.assertIn("tick 0: not logged on B", sides.compare()[1])

    def test_the_engine_s_desync_report(self) -> None:
        sides = Sides(self.root)
        (sides.dirs["original"] / battle_ticks.DESYNC).write_text("desync at tick 5", encoding="utf-8")
        self.assertIn("REPLAY DESYNC reported by the engine on A", sides.compare()[1])

    def test_conditions(self) -> None:
        sides = Sides(self.root)
        code, text = sides.compare()
        self.assertIn("conditions: NOT ALL RECORDED, the comparison is not established", text)
        self.assertIn("not recorded: preferences_at_start: not recorded for A or B (preferences.script.txt after the run: A none, B none)", text)
        sides.vouch("original", PINNED, provenance.PINNED_DLL_SHA256)
        sides.vouch("lifted", {"path": "live.exe", "sha256": "1" * 64}, "2" * 64)
        (self.root / "lifted" / "profile" / "replays" / "det_input.replay").write_bytes(b"another replay")
        script = self.root / "lifted" / "profile" / "scripts" / "user.script.txt"
        script.write_bytes(script.read_bytes().replace(b"constant_random_seed true;\r\n", b""))
        code, text = sides.compare(self.root / "record.json")
        self.assertEqual(code, 0, "the ticks are still compared and reported")
        self.assertIn("conditions: DIFFERENT, the comparison is void", text)
        self.assertIn("  DIFFERENT: replay: A ", text)
        self.assertIn("  DIFFERENT: switches: A ['constant_random_seed true', ", text)
        record = json.loads((self.root / "record.json").read_text(encoding="utf-8"))
        self.assertFalse(record["conditions"]["same"])
        self.assertEqual(len(record["conditions"]["different"]), 2)

    def test_a_battle_without_a_replay_names_its_mode(self) -> None:
        sides = Sides(self.root)
        script = self.root / "original" / "profile" / "scripts" / "user.script.txt"
        script.write_bytes(battle_ticks.script_bytes(battle_ticks.switches(12)))
        self.assertEqual(battle_ticks.conditions(sides.dirs["original"])["replay"], "none: game_startup_mode battle script\\py_pydna\\py_battle.xml")

    def test_battle_ticks_run_s_layout(self) -> None:
        run = self.root / "J"
        rome2 = run / "profile" / "The Creative Assembly" / "Rome2"
        (rome2 / "logs").mkdir(parents=True)
        (rome2 / "logs" / "mods.log.txt").write_bytes(b"x\r\n")
        self.assertEqual(battle_ticks.run_profile(write_ticks(run / "ticks", {0: []})), rome2)
        self.assertIsNone(battle_ticks.run_profile(write_ticks(self.root / "bare" / "ticks", {0: []})))


class ProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ticks = write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())) / "ticks", battle(5, {1: 1}))

    def side(self, role: str, image: dict, dll: str) -> dict:
        battle_ticks.write_tick_provenance(self.ticks, role, [{"pid": 7, "image": image, "dll": {"sha256": dll}}])
        return battle_ticks.read_tick_provenance(self.ticks)

    def test_the_logs_are_vouched_for(self) -> None:
        found = self.side("original", PINNED, provenance.PINNED_DLL_SHA256)
        self.assertEqual(sorted(found["records"]), sorted(f.name for f in self.ticks.glob("sync_logger_tick_*.txt")))
        self.assertIsNone(battle_ticks.unvouched(self.ticks, found))
        (self.ticks / "sync_logger_tick_2_replay.txt").write_bytes(b"changed")
        self.assertIn("1 tick logs in", battle_ticks.unvouched(self.ticks, found))
        (self.ticks / battle_ticks.DESYNC).write_text("later", encoding="utf-8")
        self.assertIn("2 tick logs in", battle_ticks.unvouched(self.ticks, found), "a desync report written later is not vouched for")

    def test_only_the_pinned_original_stands_for_the_original(self) -> None:
        self.assertIsNone(battle_ticks.side_refusal(self.side("original", PINNED, provenance.PINNED_DLL_SHA256), "original", None))
        steam = {"path": r"C:\Program Files (x86)\Steam\steamapps\common\Total War Rome II\Rome2.exe", "sha256": provenance.PINNED_EXE_SHA256}
        self.assertTrue(battle_ticks.side_refusal(self.side("original", steam, provenance.PINNED_DLL_SHA256), "original", None)
                        .endswith("the Steam install, not the pinned 2023 build"))
        other = {"path": "Rome2.exe", "sha256": "0" * 64}
        self.assertTrue(battle_ticks.side_refusal(self.side("original", other, provenance.PINNED_DLL_SHA256), "original", None)
                        .endswith("not the pinned 2023 build"))
        lifted = self.side("lifted", {"path": "live.exe", "sha256": "1" * 64}, "2" * 64)
        self.assertEqual(battle_ticks.side_refusal(lifted, "original", None),
                         "not compared: the original game's tick logs are of a lifted run, not of the original")
        self.assertIn("(no ticks_provenance.json)", battle_ticks.side_refusal(None, "original", None))

    def test_the_lifted_side_is_this_checkout_s_build(self) -> None:
        live = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (live / "live.exe").write_bytes(b"a live.exe")
        (live / "lifted.dll").write_bytes(b"a lifted.dll")
        ours = self.side("lifted", {"path": str(live / "live.exe"), "sha256": provenance.sha256(live / "live.exe")},
                         provenance.sha256(live / "lifted.dll"))
        self.assertIsNone(battle_ticks.side_refusal(ours, "lifted", live))
        older = self.side("lifted", {"path": "live.exe", "sha256": "1" * 64}, provenance.sha256(live / "lifted.dll"))
        self.assertTrue(battle_ticks.side_refusal(older, "lifted", live).endswith("not this checkout's build"))
        self.assertIsNone(battle_ticks.side_refusal(older, "lifted", None), "without a build to tie it to, any lifted build")


class BenchTests(unittest.TestCase):
    """bench on a made-up run folder: tick logs whose times are set, and run.txt lines in the launcher's form."""
    STARTED = 1_000_000.0

    def run_dir(self, start_line: bool) -> Path:
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write_ticks(d / "ticks", battle(21, {3: 1, 5: 2, 7: 3, 10: 7}))
        for tick in range(21):  # tick k logged 100 + k/2 s after the start: the conflict (tick 10) at 105 s, tick 20 at 110 s
            t = self.STARTED + 100.0 + 0.5 * tick
            os.utime(d / "ticks" / f"sync_logger_tick_{tick}_replay.txt", (t, t))
        lines = ["  104.000 [fps] frames 1-50: 1.00 fps, run 104.000 s", "  104.500 guest: TIME TO FIRST FRAME 4500",
                 "  106.000 [fps] frames 50-100: 25.00 fps, run 106.000 s", "  109.000 [fps] frames 100-130: 10.00 fps, run 109.000 s",
                 "  111.000 [fps] frames 130-150: 10.00 fps, run 111.000 s",
                 "  112.000 frames in the background:     2 of them made while the game's window was not the foreground one"]
        if start_line:
            lines.insert(0, f"launcher: live.exe started at {self.STARTED + 0.0:.3f} (an ISO time), the 0 of this file's times")
        (d / "run.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        os.utime(d / "run.txt", (self.STARTED + 112.0, self.STARTED + 112.0))
        return d

    def bench(self, d: Path, from_tick: int | None = None) -> tuple[int, list[str]]:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = battle_ticks.bench(argparse.Namespace(dir=str(d), from_tick=from_tick))
        return code, out.getvalue().splitlines()

    def test_exe_needs_its_dll_and_image(self) -> None:
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (d / "live.exe").write_bytes(b"")
        (d / "lifted.dll").write_bytes(b"")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = battle_ticks.run(argparse.Namespace(exe=str(d / "live.exe"), label="unused"))
        self.assertEqual(code, 2)
        self.assertTrue(out.getvalue().strip().endswith("not a live.exe beside its lifted.dll and image.bin (image.bin absent)"))
        self.assertFalse((battle_ticks.OUT / "unused").exists(), "refused before the lock and the run folder")

    def test_from_a_later_tick(self) -> None:
        d = self.run_dir(True)
        code, text = self.bench(d, 13)  # tick 13 at 106.5 s, tick 20 at 110 s: of the [fps] lines only the one at 109 s inside
        self.assertEqual(code, 0)
        self.assertEqual(text[2:5], ["  conflict phase: MANAGER::set_battle_phase 7 at tick 10, logged at 105.0 s",
                                     "ticks (--from-tick) 13-20: 7 ticks in 3.5 s, 2.000 ticks a second; tick to tick: median 0.500 s, longest 0.500 s",
                                     "frames: 1 [fps] line(s) in that span, too few to time"])
        self.assertEqual(self.bench(d, 5)[1][3][:15], "conflict ticks ", "a tick before the conflict phase changes nothing")
        self.assertEqual(self.bench(d, 20), (2, self.bench(d, 20)[1]))
        self.assertTrue(self.bench(d, 20)[1][-1].startswith("  --from-tick 20: no tick log of it, or not before tick 20"))

    def test_the_conflict_span(self) -> None:
        for start_line in (True, False):
            code, text = self.bench(self.run_dir(start_line))
            self.assertEqual(code, 0)
            self.assertEqual(text[1:], [
                "  tick 0 logged at 100.0 s; first frame (TIME TO FIRST FRAME line) at 104.5 s; tick 20 logged at 110.0 s",
                "  conflict phase: MANAGER::set_battle_phase 7 at tick 10, logged at 105.0 s",
                "conflict ticks 10-20: 10 ticks in 5.0 s, 2.000 ticks a second; tick to tick: median 0.500 s, longest 0.500 s",
                "frames 100-130 (the [fps] lines in that span): 10.00 frames a second over 3.0 s",
                "foreground: not recorded by the launcher; live.exe: 2 of them made while the game's window was not the foreground one"])
            self.assertIn("the launcher's start line" if start_line else "run.txt's last write", text[0])

    def test_a_shared_run_is_not_valid_for_timing(self) -> None:
        d = self.run_dir(True)
        (d / "summary.json").write_text(json.dumps({"live_slot": "shared"}), encoding="utf-8")
        code, text = self.bench(d)
        self.assertEqual(code, 1)
        self.assertEqual(text[3], "conflict ticks 10-20: 10 ticks in 5.0 s, 2.000 ticks a second; tick to tick: median 0.500 s, "
                                  "longest 0.500 s")  # the figures are still shown
        self.assertTrue(text[-1].startswith("NOT VALID FOR TIMING: the run had a shared live-run slot"), text[-1])
        (d / "summary.json").write_text(json.dumps({"live_slot": "exclusive"}), encoding="utf-8")
        code, text = self.bench(d)
        self.assertEqual((code, text[-1]), (0, "machine: the run had every live-run slot (summary.json live_slot: exclusive)"))

    def test_no_conflict_phase(self) -> None:
        d = self.run_dir(True)
        for tick in range(10, 21):
            (d / "ticks" / f"sync_logger_tick_{tick}_replay.txt").unlink()
        code, text = self.bench(d)
        self.assertEqual((code, text[-1]), (2, "  no conflict phase (MANAGER::set_battle_phase 6-A) in the tick logs"))


@unittest.skipIf(capstone is None or not IMAGE_PATH.exists(), f"needs capstone and the game's DLL {IMPORT_ERROR}")
class ImageTests(unittest.TestCase):
    """PHASES and PHASE_ENTRY against empire.retail.dll."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.image = load_image()
        cls.md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)

    def code(self, addr: int, size: int) -> list:
        return list(self.md.disasm(self.image[addr - IMAGE_BASE:addr - IMAGE_BASE + size], addr))

    def text(self, addr: int) -> bytes:
        return self.image[addr - IMAGE_BASE:].split(b"\0", 1)[0]

    # Each predicate and the values it compares the dword at [ecx+0x14] with (0x1018ddd0: 6-A, 8 among them).
    PREDICATES = {0x1018EB50: {1}, 0x1018EB40: {2}, 0x1018DE90: {3, 5}, 0x1018DDD0: {6, 7, 8, 9, 10}, 0x1018F0B0: {8},
                  0x1018ECD0: {12}, 0x1018DB90: {13}}

    def test_the_predicates(self) -> None:
        for predicate, values in self.PREDICATES.items():
            body = []
            for ins in self.code(predicate, 0x40):
                if ins.mnemonic == "int3":
                    break
                body.append(ins)
            self.assertEqual(len([ins for ins in body if "dword ptr [ecx + 0x14]" in ins.op_str]), 1, f"{predicate:08x} reads it once")
            self.assertEqual({int(ins.op_str.split(", ")[1], 16) for ins in body if ins.mnemonic == "cmp"}, values, f"{predicate:08x}")
        for value, (_, predicate, _) in battle_ticks.PHASES.items():
            self.assertIn(value, self.PREDICATES[predicate], f"{value} is a value of {predicate:08x}")

    def test_the_notifier_calls_each_predicate_before_pushing_its_name(self) -> None:
        """In 0x10222380 the name a value gets is pushed after its predicate's call, before the next call."""
        insns = self.code(0x10222380, 0x10222535 - 0x10222380)
        named: dict[int, set[int]] = {}
        for i, ins in enumerate(insns):
            if ins.mnemonic == "call" and int(ins.op_str, 16) in self.PREDICATES:
                after = []
                for nxt in insns[i + 1:]:
                    if nxt.mnemonic == "call":
                        break
                    after.append(nxt)
                named.setdefault(int(ins.op_str, 16), set()).update(int(n.op_str, 16) for n in after if n.mnemonic == "push")
        db90 = next(i for i, ins in enumerate(insns) if ins.mnemonic == "call" and ins.op_str == "0x1018db90")
        self.assertEqual((insns[db90 + 2].mnemonic, insns[db90 + 2].op_str), ("jne", "0x10222516"), "13 jumps to the Complete push")
        named[0x1018DB90] = {int(next(ins for ins in insns if ins.address == 0x10222516).op_str, 16)}
        for value, (name, predicate, string) in battle_ticks.PHASES.items():
            self.assertEqual(self.text(string), name.encode(), f"{string:08x}")
            self.assertIn(string, named[predicate], f"{value:X}: {name} after {predicate:08x}")

    def test_the_setter_logs_the_value_it_stores(self) -> None:
        insns = {ins.address: ins for ins in self.code(0x101ACCE0, 0x5A)}
        self.assertEqual(insns[0x101ACCE9].op_str, "dword ptr [ecx + 0x14], esi")
        self.assertEqual((insns[0x101ACD25].mnemonic, insns[0x101ACD25].op_str), ("push", "esi"))
        self.assertEqual(insns[0x101ACD26].op_str, "0x1174f8d0")
        self.assertEqual(self.text(0x1174F8D0), PHASE.encode())
        self.assertEqual(insns[0x101ACD1C].op_str, "0x1e03", "LINE 7683 of the logs")
        self.assertEqual(insns[0x101ACD2B].op_str, "ecx, 0x11f843f4")
        self.assertEqual(insns[0x101ACD30].op_str, "0x10c87f30")
        self.assertEqual(struct.unpack_from("<I", self.image, 0x101ACD27 - IMAGE_BASE)[0], 0x1174F8D0)


if __name__ == "__main__":
    unittest.main()
