#!/usr/bin/env python3
"""scripts/lift/session.py without a run: the route's command line for battle_ticks.py run, and the check of a log's
markers in order, its STOP line and live.exe's exit code. The log lines are in the runner's forms
(port/lifted_live/live_main.c, as scripts/lift/gameplay_ladder.py reads them); the times and thread ids are made up.
The kept-run tests read the lane's run folders in generated/lifted/battle_ticks and are skipped without them."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import session  # noqa: E402

RUNS = ROOT / "generated" / "lifted" / "battle_ticks"
TEST_ROUTE = session.Route(
    about="test", mode="battle", mode_arg=None, force_exit=False, ticks=10,
    steps=(session.Step("first", ("on:TIME TO FIRST FRAME", "10:click:1,2@3840x2160"), "test"),
           session.Step("second", ("5:key:ESCAPE",), "test")),
    markers=(session.Marker("conflict", session.probe(0x1018583F)), session.Marker("over", session.probe(0x102224D8, 0x10222516)),
             session.Marker("front end", session.probe(0x11056DBA)), *session.QUIT_MARKERS),
    limit=100, stall=50, screenshots="5,6")
WHOLE = """REACHED: guest address 1018583f, first at 349.832 s, thread 6624
guest text 0MREACHED: guest address 10222516, first at 900.000 s, thread 6624
REACHED: guest address 11056dba, first at 950.000 s, thread 1 (main)
[quit] PostQuitMessage(0) called from 100ed7d4 (thread 1)
REACHED: entry_point returned 0
REACHED: DLL entry returned 1 for DLL_PROCESS_DETACH (lpReserved 1)
REACHED: process exit, code 0
"""


class CommandTests(unittest.TestCase):
    def test_the_command(self) -> None:
        cmd = session.command("s1", TEST_ROUTE, lock_wait=60)
        self.assertEqual(cmd[2:4], ["run", "s1"])
        args = cmd[4:]
        self.assertEqual(args[args.index("--input") + 1], "on:TIME TO FIRST FRAME;10:click:1,2@3840x2160;5:key:ESCAPE")
        for flag, value in (("--mode", "battle"), ("--max-frames", "0"), ("--limit", "100"), ("--stall", "50"),
                            ("--ticks", "10"), ("--screenshots", "5,6"), ("--lock-wait", "60")):
            self.assertEqual(args[args.index(flag) + 1], value, flag)
        self.assertIn("--no-force-exit", args)
        self.assertNotIn("--mode-arg", args)
        self.assertEqual(session.command("s1", TEST_ROUTE, limit=7)[session.command("s1", TEST_ROUTE, limit=7).index("--limit") + 1], "7")
        self.assertNotIn("--exclusive", args)  # a shared live-run slot, as battle_ticks.py run's
        self.assertEqual(session.command("s1", TEST_ROUTE, exclusive=True)[-1], "--exclusive")


class CheckTests(unittest.TestCase):
    def test_a_whole_session(self) -> None:
        found, problems = session.check(WHOLE, {"exit_code": 0}, TEST_ROUTE)
        self.assertEqual(problems, [])
        self.assertTrue(all(line for _, line in found))
        self.assertEqual(found[1][1], "guest text 0MREACHED: guest address 10222516, first at 900.000 s, thread 6624")

    def test_markers_out_of_order(self) -> None:
        lines = WHOLE.splitlines()
        swapped = "\n".join([lines[2], lines[0], lines[1], *lines[3:]]) + "\n"
        found, _ = session.check(swapped, {"exit_code": 0}, TEST_ROUTE)
        self.assertEqual([name for name, line in found if line is None], ["front end"])

    def test_what_keeps_it_from_being_whole(self) -> None:
        _, problems = session.check(WHOLE + "STOP: import without a shim: X.dll!Y (called from 10000000)\n", {"exit_code": 0}, TEST_ROUTE)
        self.assertEqual(problems, ["STOP line: STOP: import without a shim: X.dll!Y (called from 10000000)"])
        _, problems = session.check(WHOLE, {"exit_code": 1, "verdict": "v"}, TEST_ROUTE)
        self.assertEqual(problems, ["live.exe's exit code is 1, not 0 (v)"])
        _, problems = session.check(WHOLE, None, TEST_ROUTE)
        self.assertEqual(len(problems), 1)
        close = "[wm] WM_CLOSE for the game's window at frame 628, thread 14268; foreground window: the game's\n"
        _, problems = session.check(close + WHOLE, {"exit_code": 0}, TEST_ROUTE)
        self.assertEqual(problems, [f"a WM_CLOSE for the game's window: {close.strip()}"], "the quit is not the game's own")

    def test_the_run_record_must_be_the_log_s(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "run.txt").write_text(WHOLE, encoding="utf-8", newline="\n")
        digest = hashlib.sha256((folder / "run.txt").read_bytes()).hexdigest()
        (folder / "summary.json").write_text(json.dumps({"log_sha256": digest, "exit_code": 0}), encoding="utf-8")
        self.assertEqual(session.read_run(folder)[1], {"log_sha256": digest, "exit_code": 0})
        (folder / "summary.json").write_text(json.dumps({"log_sha256": "0" * 64, "exit_code": 0}), encoding="utf-8")
        self.assertIsNone(session.read_run(folder / "run.txt")[1])


class RouteTests(unittest.TestCase):
    def test_frontend_pydna(self) -> None:
        route = session.ROUTES["frontend_pydna"]
        self.assertEqual(next(iter(session.ROUTES)), "frontend_pydna", "the default route")
        groups: list[list[int]] = []
        for event in session.events_of(route).split(";"):
            if event.startswith("on:"):
                groups.append([])
            else:
                groups[-1].append(int(event.split(":", 1)[0]))
                self.assertTrue(event.endswith(session.CLIENT) or ":key:" in event, event)
        self.assertEqual([e for e in session.events_of(route).split(";") if e.startswith("on:")],
                         ["on:TIME TO FIRST FRAME", "on:Imposter quality"])
        self.assertTrue(all(g == sorted(g) for g in groups))
        self.assertEqual(len(session.events_of(route).split(";")), 26)
        names = [m.name for m in route.markers]
        self.assertLess(names.index("front end"), names.index("conflict"))
        self.assertLess(names.index("battle over"), names.index("front end again: its Quit"))
        self.assertLess(names.index("front end again: its Quit"), names.index("PostQuitMessage(0)"))
        self.assertEqual(route.phases, ("7", "C", "D"))
        args = session.command("s", route)
        self.assertEqual(args[args.index("--mode") + 1], "front_end")
        self.assertNotIn("--mode-arg", args)

    def test_the_battle_steps_are_shared(self) -> None:
        """pydna_concede's events are frontend_pydna's battle steps 100 frames later (its frames count from the start)."""
        concede = [s.events for s in session.ROUTES["pydna_concede"].steps]
        self.assertEqual(concede, [s.events for s in session.shifted(session.CONCEDE, 100)])
        self.assertEqual(concede[0], ("400:click:1920,147@3840x2160", "450:click:1920,147@3840x2160"))
        self.assertEqual(session.shifted((session.Step("a", ("on:X", "5:key:A"), "s"),), 3)[0].events, ("on:X", "8:key:A"))

    def test_pydna_concede(self) -> None:
        route = session.ROUTES["pydna_concede"]
        events = session.events_of(route).split(";")
        self.assertEqual(len(events), 7)
        frames = [int(e.split(":", 1)[0]) for e in events]
        self.assertEqual(frames, sorted(frames))
        self.assertTrue(all(e.endswith(session.CLIENT) for e in events if ":click:" in e))
        self.assertEqual(route.phases, ("C", "D"))
        self.assertFalse(route.force_exit)
        args = session.command("s", route)
        self.assertIn("--no-force-exit", args)
        self.assertEqual(args[args.index("--ticks") + 1], "8000")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(session.main(["run", "s", "--route", "pydna_concede", "--dry-run"]), 0)
        self.assertIn(" run s --mode battle ", out.getvalue())

    def test_pydna_ai_has_no_input(self) -> None:
        route = session.ROUTES["pydna_ai"]
        args = session.command("s", route)
        self.assertNotIn("--input", args)
        self.assertNotIn("--no-force-exit", args)
        self.assertEqual(args[args.index("--mode") + 1], "battle_logger")
        self.assertNotIn("--mode-arg", args)  # battle_ticks.switches' default words, 0 false and the battle

    def test_campaign_battle(self) -> None:
        """Two groups of events, each counted from its on: line in order; the run starts from t2_end_turn's profile and
        stops 90 s after BattleCompleted, with on:-relative screenshots and the last frame."""
        route = session.ROUTES["campaign_battle"]
        events = session.events_of(route).split(";")
        self.assertEqual([e for e in events if e.startswith("on:")], ["on:TIME TO FIRST FRAME", "on:Imposter quality"])
        cut = events.index("on:Imposter quality")
        for group in (events[1:cut], events[cut + 1:]):
            frames = [int(e.split(":", 1)[0]) for e in group]
            self.assertEqual(frames, sorted(frames))
            self.assertTrue(all(e.endswith(session.CLIENT) for e in group))
        args = session.command("c", route)
        for flag, value in (("--mode", "campaign_load"), ("--mode-arg", "auto_save"), ("--profile-from", "t2_end_turn"),
                            ("--stop-after", "10753e83+90")):
            self.assertEqual(args[args.index(flag) + 1], value, flag)
        self.assertIn("--last-frame", args)
        self.assertIn("--no-force-exit", args)
        self.assertTrue(all(s.startswith(("on1+", "on2+")) for s in route.screenshots.split(",")))
        self.assertEqual([m.name for m in route.markers][-1], "campaign tick: BattleCompleted")

    def test_campaign_save(self) -> None:
        route = session.ROUTES["campaign_save"]
        events = session.events_of(route).split(";")
        self.assertEqual(events[0], "on:rom_politics_rome_council")
        frames = [int(e.split(":", 1)[0]) for e in events[1:]]
        self.assertEqual(frames, sorted(frames))
        self.assertEqual(sum(e.endswith(":key:BACK") for e in events), 40)
        self.assertEqual("".join(e[-1] for e in events if e[-2:-1] == ":" and ":key:" in e), "CSAVE")
        self.assertEqual(events[-1], f"860:click:1880,1165{session.CLIENT}")
        args = session.command("s", route)
        for flag, value in (("--mode", "campaign"), ("--mode-arg", "main_rome"), ("--stop-after", "107e6da0+40")):
            self.assertEqual(args[args.index(flag) + 1], value, flag)
        self.assertIn("--last-frame", args)
        self.assertNotIn("--ticks", args)
        self.assertNotIn("--profile-from", args)
        self.assertEqual([m.name for m in route.markers], ["first tick", "save panel's OK", "saving"])
        self.assertEqual(route.markers[1].pattern, session.probe(0x111CE72D))

    def test_frontend_load(self) -> None:
        route = session.ROUTES["frontend_load"]
        events = session.events_of(route).split(";")
        self.assertEqual(events[0], "on:TIME TO FIRST FRAME")
        frames = [int(e.split(":", 1)[0]) for e in events[1:]]
        self.assertEqual(frames, sorted(frames))
        self.assertTrue(all(e.endswith(session.CLIENT) for e in events[1:]))
        args = session.command("s", route)
        for flag, value in (("--mode", "front_end"), ("--profile-from", "manual_save"), ("--stop-after", "106c3a92+20")):
            self.assertEqual(args[args.index(flag) + 1], value, flag)
        self.assertNotIn("--mode-arg", args)
        self.assertEqual([m.pattern for m in route.markers],
                         [session.probe(a) for a in (0x11056DBA, 0x1125F65E, 0x107E4301, 0x106C3A92)])

    def test_phases_are_checked(self) -> None:
        route = session.ROUTES["pydna_concede"]
        _, problems = session.check("", {"exit_code": 0, "phases": [{"value": "7"}, {"value": "C"}]}, route)
        self.assertEqual(problems, ["battle phase D is not in the run's tick logs (summary.json phases: 7, C)"])


def kept(label: str):
    return unittest.skipUnless((RUNS / label / "run.txt").is_file(), f"no {label} run folder in generated/lifted/battle_ticks")


class KeptRunTests(unittest.TestCase):
    @kept("m_esc")
    def test_the_esc_run_reaches_the_conflict_only(self) -> None:
        """m_esc (2026-12-01, adbd131): Start Battle clicked, the cinematic skipped, stopped at --max-frames 640."""
        text, run = session.read_run(RUNS / "m_esc")
        found, problems = session.check(text, run, TEST_ROUTE)
        self.assertIsNotNone(found[0][1])
        self.assertEqual([line for _, line in found[1:]], [None] * (len(found) - 1))
        self.assertEqual(problems, [])

    @kept("m_session1")
    def test_m_session1_is_a_whole_session(self) -> None:
        """m_session1 (2026-12-01, aea18d0): the route's events; End Battle at frame 834, DestroyWindow at 839."""
        text, run = session.read_run(RUNS / "m_session1")
        found, problems = session.check(text, run, session.ROUTES["pydna_concede"])
        self.assertEqual([name for name, line in found if line is None], [])
        self.assertEqual(problems, [])

    @kept("m_logger")
    def test_m_logger_is_a_whole_session(self) -> None:
        """m_logger (2026-12-01, debb76e): battle_logger, no input; phase 8 at tick 3422, C and D at 3525-3526."""
        text, run = session.read_run(RUNS / "m_logger")
        found, problems = session.check(text, run, session.ROUTES["pydna_ai"])
        self.assertEqual([name for name, line in found if line is None], [])
        self.assertEqual(problems, [])

    @kept("m_fe_battle")
    def test_m_fe_battle_ends_on_the_results_screen(self) -> None:
        """m_fe_battle (2026-12-01, e19ebcb): front end into the Pydna battle and through it; Continue not clicked, the
        results screen up until the stop file at 1075 s."""
        text, run = session.read_run(RUNS / "m_fe_battle")
        found, problems = session.check(text, run, session.ROUTES["frontend_pydna"])
        self.assertEqual([name for name, line in found if line is None][:1], ["results dismissed"])
        self.assertEqual([name for name, line in found if line is not None], ["front end", "conflict", "quit dialog", "battle over"])
        self.assertEqual(problems, [])

    @kept("m_fe_sess")
    def test_m_fe_sess_is_the_whole_session(self) -> None:
        """m_fe_sess (2026-12-01, 716c6b1, session.py run --route frontend_pydna): front end, battle, results, front
        end, quit; the front end's Quit at 515.0 s, DestroyWindow at frame 3459."""
        text, run = session.read_run(RUNS / "m_fe_sess")
        found, problems = session.check(text, run, session.ROUTES["frontend_pydna"])
        self.assertEqual([name for name, line in found if line is None], [])
        self.assertEqual(problems, [])
        self.assertEqual((run["mode"], run["source_commit"][:7], run["source_changed"]), ("front_end", "716c6b1", False))
        self.assertEqual(found[5], ("front end again: its Quit", "REACHED: guest address 11049c35, first at 514.990 s, thread 21812 (main)"))

    @kept("cb7_route")
    def test_cb7_route_is_a_whole_campaign_battle(self) -> None:
        """cb7_route (2026-12-01, 08e6743, session.py run --route campaign_battle): the campaign map, the attack, the
        battle fought to its conflict and conceded, back on the campaign map; BattleCompleted at 888.997 s, the run
        stopped 90 s later."""
        text, run = session.read_run(RUNS / "cb7_route")
        found, problems = session.check(text, run, session.ROUTES["campaign_battle"])
        self.assertEqual([name for name, line in found if line is None], [])
        self.assertEqual(problems, [])
        self.assertEqual((run["mode"], run["source_commit"][:7], run["source_changed"]), ("campaign_load", "08e6743", False))
        self.assertEqual(found[-1], ("campaign tick: BattleCompleted",
                                     "REACHED: guest address 10753e83, first at 888.997 s, thread 30036 (main)"))

    @kept("m_concede5")
    def test_m_concede5_ends_at_the_defeat_panel(self) -> None:
        """m_concede5 (2026-12-01, aea18d0): no End Battle click; stopped at --max-frames 2000 with the panel up."""
        text, run = session.read_run(RUNS / "m_concede5")
        found, problems = session.check(text, run, session.ROUTES["pydna_concede"])
        self.assertEqual([name for name, line in found if line is None][:1], ["DestroyWindow"])
        self.assertEqual(problems, ["battle phase D is not in the run's tick logs (summary.json phases: 1, 2, 3, 7, C)"])
