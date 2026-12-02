#!/usr/bin/env python3
"""scripts/lift/gameplay_ladder.py: the rules on run logs (in order, with absent lines and run conditions), the record
it writes (its logs kept in a run archive, a rung never lost), its check, and the committed record
port/lifted_live/gameplay_ladder.json.

QUIT_LOG's lines are copied from a real run log: build_live.py --run of 2026-12-01 01:56 in the m-session worktree
(input "on:TIME TO FIRST FRAME;600:close"), whose generated/lifted/live/last_run.txt had the SHA-256 fe3dfb32...; the
[input] line of its close is in the form of the front-end run of 02:09 (line 1448 of its run.txt). GAME_END is that
log's end without the window close: the form the rules ask of a front-end Quit, not a log any run has written. The
probe lines are in the runner's form (live_probes.reached_line) with times made up here, and so are the run records'
hashes and the save file's name. REPORT_HEAD and REPORT_END are lines 1643 and 1652 of c1_main_rome's run.txt
(battle_ticks.py run --survey of 2026-12-01 04:12 in the m-campaign worktree, SHA-256 4a4fa381...), the second cut
after its first entry.
"""
from __future__ import annotations

import gzip
import json
import re
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import gameplay_ladder  # noqa: E402
import live_probes  # noqa: E402
import run_archive  # noqa: E402

CLOSE = """\
[input] frame=628 msg=0x10 wp=0x0 lp=0x0 client=(35,1240) of 3840x2160 screen=(35,1240) taken at 101061ca
[wm] WM_CLOSE for the game's window at frame 628, thread 14268; foreground window: the game's; sent while a scripted message is dispatched
"""
GAME_END = """\
[wm] WM_DESTROY for the game's window at frame 628, thread 14268; foreground window: of class "CASCADIA_HOSTING_WINDOW_CLASS"; sent while a scripted message is dispatched
[quit] PostQuitMessage(0) called from 100ed7d4 on thread 14268 at frame 628
REACHED: entry_point returned 0
[launcher] FreeLibrary of the game DLL (Rome2.exe 0x4024c6): 1 module references left, 1 guest worker threads running
[exit] Rome2.exe's ExitProcess(0): 0 of 1 other guest threads stopped at their next transfer, the rest wait inside a call; DLL_PROCESS_DETACH (lpReserved 1) on thread 14268, module references 1
REACHED: DLL entry returned 1 for DLL_PROCESS_DETACH (process exit, lpReserved 1)
REACHED: process exit, code 0
"""
BANNER = """\
guest: \n\n*******************************************
***  TIME TO FIRST FRAME: 135seconds
*******************************************
"""
# m_rec_quit's line 1405: the probe's runner line glued to the guest's unfinished one, before the banner.
FRONTEND = ("Opening database: Done Recruitable unit fixups (9ms delta, 78878ms total, 0MB allo"
            "REACHED: guest address 11056dba, first at 134.395 s, thread 19884 (main)\n")
MENU = FRONTEND + BANNER
START = "REACHED: DLL entry returned 1 for DLL_PROCESS_ATTACH (CRT start-up and static initializers ran)\n"
QUIT_LOG = START + CLOSE + GAME_END + MENU
QUIT_EVIDENCE = ["[quit] PostQuitMessage(0) called from 100ed7d4 on thread 14268 at frame 628", "REACHED: entry_point returned 0",
                 "REACHED: DLL entry returned 1 for DLL_PROCESS_DETACH (process exit, lpReserved 1)", "REACHED: process exit, code 0"]
REPORT_HEAD = "static imports with a shim:   379 of 615\n"
REPORT_END = "imports called: RegOpenKeyExA=9\n"
SURVEY_ARGS = ["--stop-after", "107b34ba+60", "--survey", "stack_bytes.tsv"]
STALLED = "no output and no new tick for 900 s"  # battle_ticks.py's --stall kill
# A status table in the README's form: the record's row goes under the start-up ladder's.
README_TABLE = ("| Axis | Current state | What it means |\n| --- | ---: | --- |\n| Live x64 run milestones | 2 / 9 rungs (22.2%) | x |\n"
                "| Playable/game-equivalent reconstruction | <1% (planning estimate) | y |\n")


def hit(addr: int) -> str:
    return f"{live_probes.reached_line(addr)}12.345 s, thread 7\n"


def summary(log: Path, **fields) -> Path:
    """A battle_ticks.py run summary.json beside the log, the record of that log, naming a build."""
    body = {"log_sha256": gameplay_ladder.sha256(log), "live_exe_sha256": "e" * 64, "lifted_dll_sha256": "d" * 64,
            "source_commit": "c" * 40, "source_changed": False, "mode": "front_end", "switches": [],
            "command": [str(log.parent / "live.exe"), "--profile", str(log.parent / "profile"), "--max-seconds", "900"], **fields}
    path = log.parent / "summary.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


class RuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def log(self, name: str, text: str) -> Path:
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def test_the_game_s_quit_and_the_menu(self) -> None:
        found = gameplay_ladder.assess([self.log("a.txt", QUIT_LOG)])
        self.assertEqual(sorted(found), ["menu", "quit"])
        self.assertEqual(found["quit"]["evidence"], QUIT_EVIDENCE)
        self.assertIsNone(found["quit"]["build"], "no status.json or summary.json beside the log")

    def test_the_menu_needs_the_front_end(self) -> None:
        self.assertEqual(gameplay_ladder.assess([self.log("a.txt", START + MENU)])["menu"]["evidence"],
                         [FRONTEND.rstrip("\n"), "***  TIME TO FIRST FRAME: 135seconds"])
        for name, text, why in (
                ("b.txt", START + BANNER + GAME_END, "the banner alone: a battle start-up mode logs it with no front end"),
                ("c.txt", START + BANNER + FRONTEND, "the front end's event after the banner"),
                ("d.txt", START + FRONTEND, "no banner")):
            self.assertNotIn("menu", gameplay_ladder.assess([self.log(name, text)]), why)

    def test_the_quit_s_lines_in_order(self) -> None:
        lines = GAME_END.splitlines(keepends=True)
        swapped = "".join(lines[:2] + [lines[6], lines[3], lines[4], lines[5], lines[2]])
        self.assertNotIn("quit", gameplay_ladder.assess([self.log("a.txt", swapped)]))
        self.assertNotIn("quit", gameplay_ladder.assess([self.log("b.txt", GAME_END.replace("returned 0\n", "returned 1\n"))]),
                         "entry_point's nonzero return asks Rome2.exe to start the game again")

    def test_a_stop_rules_out_the_quit_rungs_only(self) -> None:
        found = gameplay_ladder.assess([self.log("a.txt", QUIT_LOG + "STOP: guest called TerminateProcess(ffffffff, 1) from 1168d295\n")])
        self.assertEqual(sorted(found), ["menu"])
        glued = QUIT_LOG + "Opening database: Done (10ms delta, 0MSTOP: unimplemented import\n"
        self.assertEqual(sorted(gameplay_ladder.assess([self.log("b.txt", glued)])), ["menu"], "a STOP line after guest output")

    def test_the_front_end_s_quit(self) -> None:
        quit_ = hit(0x11049C35)
        self.assertEqual(gameplay_ladder.assess([self.log("a.txt", START + quit_ + GAME_END)])["frontend_quit"]["evidence"],
                         [quit_.rstrip("\n"), *QUIT_EVIDENCE])
        for name, text, why in (
                ("b.txt", START + quit_ + CLOSE + GAME_END, "the game ended by the scripted close, not by its Quit"),
                ("c.txt", START + quit_ + CLOSE.splitlines(keepends=True)[1] + GAME_END, "a WM_CLOSE that no script gave"),
                ("d.txt", START + quit_ + CLOSE.splitlines(keepends=True)[0] + GAME_END, "a scripted close the window never got"),
                ("e.txt", QUIT_LOG + quit_, "the review's case: run 2's log with the probe line added after its quit"),
                ("f.txt", START + GAME_END + quit_, "the probe after the quit"),
                ("g.txt", START + quit_, "the dialog opened, and no quit"),
                ("h.txt", START + hit(0x11211180) + GAME_END, "another quit dialog's builder")):
            self.assertNotIn("frontend_quit", gameplay_ladder.assess([self.log(name, text)]), why)

    def test_a_probe_line_after_guest_output(self) -> None:
        """As in the front-end run of 2026-12-01 02:09: the runner's line glued to the guest's unfinished one."""
        text = ("Opening database: Done Recruitable unit fixups (10ms delta, 79271ms total, 0M"
                + hit(0x1018583F))
        self.assertEqual(gameplay_ladder.assess([self.log("a.txt", text)])["battle"]["evidence"], [text.rstrip("\n")])

    def test_probe_rungs_and_alternatives(self) -> None:
        text = hit(0x10222516) + hit(0x106BC09B) + hit(0x106C3A92) + hit(0x107B34BA)
        self.assertEqual(sorted(gameplay_ladder.assess([self.log("a.txt", text)])), ["battle_end", "campaign", "turn"])
        self.assertNotIn("campaign", gameplay_ladder.assess([self.log("b.txt", hit(0x106BA23E))]), "needs the first tick too")
        self.assertNotIn("campaign", gameplay_ladder.assess([self.log("c.txt", hit(0x106C3A92) + hit(0x106BA23E))]),
                         "the first tick before the world")

    def test_a_survey_that_called_an_import_without_a_shim_is_no_evidence(self) -> None:
        """live.exe --survey's report (live_main.c report) after an import without a shim returned 0: no rung."""
        text = hit(0x106BC09B) + hit(0x106C3A92)
        surveyed = text + REPORT_HEAD + ("SURVEY RUN, NOT EXECUTION: 3 calls to 1 imports without a shim returned 0. In "
                                         "first-call order:\n  KERNEL32.dll!GetFileTime x3\n") + REPORT_END
        self.assertEqual(sorted(gameplay_ladder.assess([self.log("a.txt", text)])), ["campaign"], "no run record: read as it is")
        self.assertEqual(gameplay_ladder.assess([self.log("b.txt", surveyed)]), {})
        log = self.log("c/run.txt", surveyed)
        summary(log, mode="campaign", command=["live.exe", *SURVEY_ARGS])
        self.assertEqual(gameplay_ladder.assess([log]), {}, "with its run record")

    def test_a_survey_run_needs_live_exe_s_report(self) -> None:
        """An import without a shim returns 0 without a line, and live.exe lists those only in its report: a --survey
        run's log without the report (killed, or live.exe crashed) is evidence for no rung. The review's case: an End
        Turn run with --survey that --stall killed after FactionTurnEnd."""
        text = hit(0x106BC09B) + hit(0x106C3A92) + hit(0x107B34BA)
        log = self.log("k/run.txt", text)
        summary(log, mode="campaign", command=["live.exe", *SURVEY_ARGS], killed=STALLED, survey=[])
        self.assertEqual(gameplay_ladder.assess([log]), {})
        for body, why in ((text + REPORT_HEAD, "cut inside the report"), (text + REPORT_END, "no report head"),
                          (text + REPORT_END + REPORT_HEAD, "the report's lines out of order")):
            log.write_text(body, encoding="utf-8", newline="\n")
            summary(log, mode="campaign", command=["live.exe", *SURVEY_ARGS])
            self.assertEqual(gameplay_ladder.assess([log]), {}, why)
        log.write_text(text + REPORT_HEAD + REPORT_END, encoding="utf-8", newline="\n")
        summary(log, mode="campaign", command=["live.exe", *SURVEY_ARGS])
        self.assertEqual(sorted(gameplay_ladder.assess([log])), ["campaign", "turn"], "the report with no SURVEY lines: none called")
        log.write_text(text, encoding="utf-8", newline="\n")
        summary(log, mode="campaign", killed=STALLED)
        self.assertEqual(sorted(gameplay_ladder.assess([log])), ["campaign", "turn"],
                         "not a --survey run: an import without a shim is a STOP, so the lines before the kill were executed")
        (log.parent / "summary.json").unlink()
        (log.parent / "status.json").write_text(json.dumps({"log_sha256": gameplay_ladder.sha256(log), "live_args": SURVEY_ARGS}),
                                                encoding="utf-8")
        self.assertEqual(gameplay_ladder.assess([log]), {}, "build_live.py's status.json, --survey given after --")

    def test_the_save_needs_its_file(self) -> None:
        log = self.log("s/run.txt", hit(0x107E6DA0))
        self.assertNotIn("save", gameplay_ladder.assess([log]), "no run record")
        written = {"path": "The Creative Assembly/Rome2/save_games/auto.save", "bytes": 120, "sha256": "a" * 64, "new": True}
        summary(log, profile_written=[written])
        self.assertEqual(gameplay_ladder.assess([log])["save"]["evidence"],
                         [hit(0x107E6DA0).rstrip("\n"), f"summary.json: wrote {written['path']} (120 bytes, sha256 {'a' * 64})"])
        for other in ({**written, "bytes": 0}, {**written, "path": "The Creative Assembly/Rome2/scripts/preferences.script.txt"},
                      {**written, "path": "save_games"}):
            summary(log, profile_written=[other])
            self.assertNotIn("save", gameplay_ladder.assess([log]), other)
        summary(log, profile_written=[written], log_sha256="0" * 64)
        self.assertNotIn("save", gameplay_ladder.assess([log]), "the record of another log")
        log.write_text(hit(0x107E6DA0) + "STOP: unimplemented import\n", encoding="utf-8", newline="\n")
        summary(log, profile_written=[written])
        self.assertNotIn("save", gameplay_ladder.assess([log]), "a STOP")

    def test_the_load_needs_a_campaign_load_run(self) -> None:
        log = self.log("l/run.txt", hit(0x107E4301) + hit(0x106C3A92))
        summary(log, mode="campaign_load")
        self.assertEqual(gameplay_ladder.assess([log])["load"]["evidence"],
                         [hit(0x107E4301).rstrip("\n"), hit(0x106C3A92).rstrip("\n"), "summary.json: mode campaign_load"])
        summary(log, mode="campaign")
        self.assertNotIn("load", gameplay_ladder.assess([log]), "not a campaign_load run")
        log.write_text(hit(0x106C3A92) + hit(0x107E4301), encoding="utf-8", newline="\n")
        summary(log, mode="campaign_load")
        self.assertNotIn("load", gameplay_ladder.assess([log]), "the first tick before the load")

    def test_a_campaign_battle_and_the_return(self) -> None:
        world = hit(0x106BC09B) + hit(0x106C3A92)
        fought = world + hit(0x107897FB) + hit(0x110E9F04) + hit(0x1018583F)
        found = gameplay_ladder.assess([self.log("a.txt", fought + hit(0x10753E83))])
        self.assertEqual(found["campaign_battle"]["evidence"], fought.splitlines())
        self.assertEqual(found["campaign_battle_return"]["evidence"], (fought + hit(0x10753E83)).splitlines())
        self.assertNotIn("battle_end", found, "a campaign battle's end is not the battle script's Complete")
        self.assertEqual(sorted(gameplay_ladder.assess([self.log("b.txt", fought)])),
                         ["battle", "campaign", "campaign_battle"], "no BattleCompleted: not back")
        for name, text, why in (
                ("c.txt", hit(0x107897FB) + hit(0x110E9F04) + hit(0x1018583F), "no campaign world"),
                ("d.txt", world + hit(0x110E9F04) + hit(0x1018583F), "no pending battle"),
                ("e.txt", world + hit(0x107897FB) + hit(0x1018583F), "the panel's Attack not taken (auto-resolve or none)"),
                ("f.txt", world + hit(0x107897FB) + hit(0x1018583F) + hit(0x110E9F04), "the conflict before the Attack"),
                ("g.txt", fought + "STOP: unimplemented import\n", "a STOP")):
            self.assertNotIn("campaign_battle", gameplay_ladder.assess([self.log(name, text)]), why)
        for name, text, why in (
                ("h.txt", world + hit(0x10753E83) + hit(0x107897FB) + hit(0x110E9F04) + hit(0x1018583F),
                 "BattleCompleted before this battle"),
                ("i.txt", world + hit(0x107897FB) + hit(0x110E9F04) + hit(0x10753E83) + hit(0x1018583F),
                 "BattleCompleted before the conflict"),
                ("j.txt", fought + hit(0x10753E83) + "STOP: unimplemented import\n", "a STOP")):
            self.assertNotIn("campaign_battle_return", gameplay_ladder.assess([self.log(name, text)]), why)

    def test_the_manual_save_needs_the_panel_s_ok_and_its_file(self) -> None:
        log = self.log("ms/run.txt", hit(0x111CE72D) + hit(0x107E6DA0))
        written = {"path": "The Creative Assembly/Rome2/save_games/named.save", "bytes": 120, "sha256": "a" * 64, "new": True}
        summary(log, mode="campaign", profile_written=[written])
        self.assertEqual(gameplay_ladder.assess([log])["manual_save"]["evidence"],
                         [hit(0x111CE72D).rstrip("\n"), hit(0x107E6DA0).rstrip("\n"),
                          f"summary.json: wrote {written['path']} (120 bytes, sha256 {'a' * 64})"])
        self.assertIn("save", gameplay_ladder.assess([log]))
        log.write_text(hit(0x107E6DA0), encoding="utf-8", newline="\n")
        summary(log, mode="campaign", profile_written=[written])
        self.assertNotIn("manual_save", gameplay_ladder.assess([log]), "an autosave: no OK of the save panel")
        log.write_text(hit(0x107E6DA0) + hit(0x111CE72D), encoding="utf-8", newline="\n")
        summary(log, mode="campaign", profile_written=[written])
        self.assertNotIn("manual_save", gameplay_ladder.assess([log]), "the save before the OK")
        log.write_text(hit(0x111CE72D) + hit(0x107E6DA0), encoding="utf-8", newline="\n")
        summary(log, mode="campaign", profile_written=[])
        self.assertNotIn("manual_save", gameplay_ladder.assess([log]), "no file written")

    def test_the_manual_load_needs_a_front_end_run_from_one_save(self) -> None:
        text = hit(0x1125F65E) + hit(0x107E4301) + hit(0x106C3A92)
        log = self.log("ml/run.txt", text)
        save = "The Creative Assembly/Rome2/save_games/named.save"
        start = {"run": "ms", "save_games": {save: "b" * 64}, "replays": {}, "engine_logs_left_out": 0}
        summary(log, mode="front_end", profile_from=start)
        lines = gameplay_ladder.assess([log])["manual_load"]["evidence"]
        self.assertEqual(lines, [*text.splitlines(), "summary.json: mode front_end",
                                 f"summary.json: started from run ms's profile, whose one file in save_games is {save} (sha256 {'b' * 64})"])
        self.assertTrue(gameplay_ladder.ok_condition("from=save_games", lines[-1]))
        self.assertFalse(gameplay_ladder.ok_condition("from=replays", lines[-1]))
        self.assertNotIn("load", gameplay_ladder.assess([log]), "the load rung is the campaign_load start-up mode's")
        for fields, why in (({"mode": "campaign_load", "profile_from": start}, "not a front_end run"),
                            ({"mode": "front_end"}, "no profile copied from a run"),
                            ({"mode": "front_end", "profile_from": {**start, "save_games": {}}}, "no save"),
                            ({"mode": "front_end", "profile_from": {**start, "save_games": {save: "b" * 64, "x.save": "c" * 64}}},
                             "two saves: which one loaded is not shown")):
            summary(log, **fields)
            self.assertNotIn("manual_load", gameplay_ladder.assess([log]), why)
        for body, why in ((hit(0x107E4301) + hit(0x106C3A92), "no Load button"),
                          (text + hit(0x106BC068), "a new campaign"),
                          (hit(0x1125F65E) + hit(0x106C3A92) + hit(0x107E4301), "the first tick before the load")):
            log.write_text(body, encoding="utf-8", newline="\n")
            summary(log, mode="front_end", profile_from=start)
            self.assertNotIn("manual_load", gameplay_ladder.assess([log]), why)

    def test_the_battle_results_screen_between_the_battle_and_the_front_end(self) -> None:
        front, fought, over = hit(0x11056DBA), hit(0x1018583F), hit(0x10222516)
        shown, cont, quit_ = hit(0x110A47C9), hit(0x110A4CA6), hit(0x11049C35)
        text = front + fought + over + shown + cont + quit_
        log = self.log("br/run.txt", text)
        summary(log, mode="front_end")
        found = gameplay_ladder.assess([log])
        self.assertEqual(found["battle_results"]["evidence"], [*text.splitlines(), "summary.json: mode front_end"])
        self.assertNotIn("battle_results", gameplay_ladder.assess([self.log("br2/run.txt", text)]),
                         "no run record: the start-up mode is not known")
        summary(log, mode="battle")
        self.assertNotIn("battle_results", gameplay_ladder.assess([log]), "not a front_end run")
        for body, why in (
                (fought + over + shown + cont + quit_, "no front end before the battle"),
                (front + over + shown + cont + quit_, "no conflict phase"),
                (front + fought + shown + cont + quit_, "the battle not over"),
                (front + fought + over + cont + quit_, "no results screen"),
                (front + fought + over + shown + quit_, "the results screen not left by its Continue"),
                (front + fought + over + shown + cont, "no front end after it"),
                (front + fought + shown + over + cont + quit_, "the results screen before the battle's end"),
                (front + fought + over + cont + shown + quit_, "the Continue before the results screen"),
                (front + fought + over + shown + quit_ + cont, "the front end's Quit before the Continue"),
                (front + fought + over + shown + hit(0x110C986C) + quit_, "another loading screen's dismissal (m_fe_sess's build had no 110a4ca6)"),
                (text + "STOP: guest called TerminateProcess(ffffffff, 1) from 1168d295\n", "a STOP")):
            log.write_text(body, encoding="utf-8", newline="\n")
            summary(log, mode="front_end")
            self.assertNotIn("battle_results", gameplay_ladder.assess([log]), why)

    def test_the_first_log_given_that_shows_a_rung(self) -> None:
        a, b = self.log("a.txt", "nothing\n"), self.log("b.txt", QUIT_LOG)
        c = self.log("c.txt", QUIT_LOG + hit(0x1018583F))
        found = gameplay_ladder.assess([a, b, c])
        self.assertEqual((found["quit"]["log"], found["battle"]["log"]), (b, c))

    def test_the_build_beside_the_log(self) -> None:
        log = self.log("last_run.txt", QUIT_LOG)
        (self.dir / "status.json").write_text(json.dumps({
            "log_sha256": gameplay_ladder.sha256(log), "live_exe_sha256": "e" * 64, "source_commit": "abc", "source_changed": True,
            "live_args": ["--screenshots", f"150:{self.dir}\\generated\\shots\\frame_150.bmp"], "other": 1}), encoding="utf-8")
        path, run = gameplay_ladder.run_record(log)
        self.assertEqual(path.name, "status.json")
        self.assertEqual(gameplay_ladder.build_of(run, self.dir), {"live_exe_sha256": "e" * 64, "source_commit": "abc", "source_changed": True,
                                                                  "arguments": ["--screenshots", "150:generated\\shots\\frame_150.bmp"]})
        summary(log)
        (self.dir / "status.json").write_text(json.dumps({"log_sha256": "0" * 64}), encoding="utf-8")
        path, run = gameplay_ladder.run_record(log)
        self.assertEqual(path.name, "summary.json", "the status.json is of another log")
        self.assertEqual(gameplay_ladder.build_of(run, self.dir)["arguments"], ["--profile", "profile", "--max-seconds", "900"])
        (self.dir / "summary.json").unlink()
        self.assertIsNone(gameplay_ladder.run_record(log))

    def test_every_probe_of_a_rule_is_a_default_probe(self) -> None:
        defaults = {f"{a:08x}" for a in live_probes.load_defaults()}
        for rung_id, _, _, rule, absent, _ in gameplay_ladder.RUNGS:
            for line in rule + absent:
                for addr in re.findall(r"guest address ([0-9a-f]{8})", line.replace("\\ ", " ")):
                    self.assertIn(addr, defaults, f"{rung_id}: {addr} is in port/lifted_live/probes.tsv")


class RecordTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.archive = self.dir / "archive"
        self.enterContext(unittest.mock.patch.object(gameplay_ladder, "ROOT", self.dir))
        self.record_path = self.dir / "port" / "gameplay_ladder.json"
        self.enterContext(unittest.mock.patch.object(gameplay_ladder, "RECORD", self.record_path))
        self.readme = self.dir / "README.md"
        self.readme.write_text(README_TABLE, encoding="utf-8", newline="\n")
        self.enterContext(unittest.mock.patch.object(gameplay_ladder, "README", self.readme))

    def run_log(self, name: str, text: str, **fields) -> Path:
        log = self.dir / "generated" / name / "run.txt"
        log.parent.mkdir(parents=True)
        log.write_text(text, encoding="utf-8", newline="\n")
        summary(log, **fields)
        return log

    def recorded(self, *logs: Path, old: dict | None = None) -> dict:
        found = gameplay_ladder.assess(list(logs))
        gameplay_ladder.keep(found, self.archive, ["test"])
        return gameplay_ladder.record(found, old)

    def test_a_record_keeps_its_logs_and_what_it_had(self) -> None:
        log = self.run_log("a", QUIT_LOG + hit(0x1018583F))
        first = self.recorded(log)
        self.assertEqual((first["reached"], first["rungs"]), (3, len(gameplay_ladder.RUNGS)))
        self.assertEqual(gameplay_ladder.check(first, self.archive), ([], []))
        quit_ = next(r for r in first["rung"] if r["id"] == "quit")
        self.assertEqual((quit_["log"], quit_["log_sha256"]), ("generated/a/run.txt", gameplay_ladder.sha256(log)))
        self.assertEqual(quit_["build"]["arguments"], ["--profile", "generated\\a\\profile", "--max-seconds", "900"])
        folder = self.archive / quit_["archive"]
        self.assertEqual(gzip.decompress((folder / "last_run.txt.gz").read_bytes()), log.read_bytes())
        self.assertEqual(json.loads(gzip.decompress((folder / "summary.json.gz").read_bytes()))["log_sha256"], quit_["log_sha256"])
        log.write_text("only this\n", encoding="utf-8", newline="\n")
        second = gameplay_ladder.record(gameplay_ladder.assess([log]), first)
        self.assertEqual([r["status"] for r in second["rung"]], [r["status"] for r in first["rung"]])
        self.assertEqual(next(r for r in second["rung"] if r["id"] == "battle")["evidence"], [hit(0x1018583F).rstrip("\n")])

    def test_another_checkout_s_log_read_where_it_lies(self) -> None:
        """An integrator records from a lane's log in the lane's checkout: that checkout's paths are cut, not this one's."""
        lane = self.dir.parent / f"{self.dir.name}-lane"
        self.addCleanup(lambda: __import__("shutil").rmtree(lane, ignore_errors=True))
        log = lane / "generated" / "lifted" / "battle_ticks" / "b" / "run.txt"
        log.parent.mkdir(parents=True)
        log.write_text(QUIT_LOG, encoding="utf-8", newline="\n")
        summary(log)
        self.assertEqual(gameplay_ladder.run_checkout(log), lane.resolve())
        self.assertEqual(gameplay_ladder.run_checkout(self.dir / "elsewhere" / "run.txt"), self.dir, "no generated folder")
        rec = self.recorded(log)
        quit_ = next(r for r in rec["rung"] if r["id"] == "quit")
        self.assertEqual(quit_["log"], "generated/lifted/battle_ticks/b/run.txt")
        self.assertEqual(quit_["build"]["arguments"],
                         ["--profile", "generated\\lifted\\battle_ticks\\b\\profile", "--max-seconds", "900"])
        self.assertEqual(gameplay_ladder.check(rec, self.archive), ([], []))

    def test_the_check(self) -> None:
        rec = gameplay_ladder.record({}, None)
        self.assertEqual(gameplay_ladder.check(rec), ([], []))
        good = self.recorded(self.run_log("a", QUIT_LOG))
        quit_ = next(r for r in good["rung"] if r["id"] == "quit")

        def problems(change) -> list[str]:
            bad = json.loads(json.dumps(good))
            change(next(r for r in bad["rung"] if r["id"] == "quit"))
            return gameplay_ladder.check(bad, self.archive)[0]

        self.assertEqual(problems(lambda r: r.update(evidence=QUIT_EVIDENCE[1:])), ["quit: its evidence lines do not satisfy its rule"])
        self.assertEqual(problems(lambda r: r.update(evidence=QUIT_EVIDENCE[1:2] + QUIT_EVIDENCE[:1] + QUIT_EVIDENCE[2:])),
                         ["quit: its evidence lines do not satisfy its rule"], "out of order")
        self.assertIn("quit: its rule is not the module's", problems(lambda r: r.update(absent=[])))
        self.assertEqual(problems(lambda r: r.pop("archive")), ["quit: it names no archive"])
        self.assertEqual(problems(lambda r: r["build"].pop("source_commit")), ["quit: it names no source_commit"])
        self.assertEqual(problems(lambda r: r["build"].update(source_changed=None)), ["quit: it names no source_changed"])
        self.assertEqual(problems(lambda r: r.update(log_sha256="0" * 64)),
                         [f"quit: the log in {self.archive / quit_['archive']} is not the one recorded (sha256 {quit_['log_sha256']})"])
        self.assertEqual(problems(lambda r: r["build"]["arguments"].append("X:\\Sandbox\\lane\\x.bmp")),
                         ["it holds absolute paths: 'X:\\\\Sandbox\\\\lane\\\\x.bmp'"])
        moved = self.dir / "elsewhere"
        self.assertEqual(gameplay_ladder.check(good, moved),
                         ([], [f"{r}: its log's archive folder {quit_['archive']} is not in {moved} on this machine; not read again"
                               for r in ("menu", "quit")]))
        (self.archive / quit_["archive"] / "last_run.txt.gz").write_bytes(gzip.compress(START.encode()))
        self.assertEqual([p.split(": the log in ")[0] for p in gameplay_ladder.check(good, self.archive)[0]], ["menu", "quit"])

    def test_the_command_line(self) -> None:
        bare = self.dir / "bare.txt"
        bare.write_text(QUIT_LOG, encoding="utf-8", newline="\n")
        with unittest.mock.patch("sys.stdout"):
            self.assertEqual(gameplay_ladder.main([str(bare), "--record", "--archive", str(self.archive)]), 1)
        self.assertFalse(self.record_path.exists(), "a log without a run record naming its build is not recorded from")
        log = self.run_log("a", QUIT_LOG)
        self.record_path.parent.mkdir()
        with unittest.mock.patch("sys.stdout"):
            self.assertEqual(gameplay_ladder.main([str(log), "--record", "--archive", str(self.archive)]), 0)
            self.assertEqual(gameplay_ladder.main(["--check", "--archive", str(self.archive)]), 0)
        rec = json.loads(self.record_path.read_text(encoding="utf-8"))
        self.assertEqual(rec["reached"], 2)
        lines = self.readme.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[3], gameplay_ladder.row(rec), "--record writes the row, under the start-up ladder's")
        self.assertEqual(len(lines), 5)

    def test_the_readme_row_and_its_check(self) -> None:
        """--check fails while the README's row is not the record's (none, or another), and --readme writes it once."""
        self.record_path.parent.mkdir()
        self.record_path.write_text(json.dumps(self.recorded(self.run_log("a", QUIT_LOG))), encoding="utf-8")
        rec = json.loads(self.record_path.read_text(encoding="utf-8"))
        with unittest.mock.patch("sys.stdout") as out:
            self.assertEqual(gameplay_ladder.main(["--check", "--archive", str(self.archive)]), 1)
        self.assertIn("README.md has no 'Live gameplay record' row", str(out.mock_calls))
        with unittest.mock.patch("sys.stdout"):
            self.assertEqual(gameplay_ladder.main(["--readme"]), 0)
            self.assertEqual(gameplay_ladder.main(["--readme"]), 0)
            self.assertEqual(gameplay_ladder.main(["--check", "--archive", str(self.archive)]), 0)
        text = self.readme.read_text(encoding="utf-8")
        self.assertEqual(text.count("| Live gameplay record |"), 1)
        self.assertEqual(text.splitlines()[3], gameplay_ladder.row(rec))
        total = len(gameplay_ladder.RUNGS)
        wrong = text.replace(f"| {rec['reached']} / {total} rungs |", f"| {rec['reached'] + 1} / {total} rungs |")
        self.assertNotEqual(wrong, text, "the row's count is changed")
        self.readme.write_text(wrong, encoding="utf-8", newline="\n")
        with unittest.mock.patch("sys.stdout") as out:
            self.assertEqual(gameplay_ladder.main(["--check", "--archive", str(self.archive)]), 1)
        self.assertIn("the 'Live gameplay record' row is not the one", str(out.mock_calls))
        self.readme.write_text("| Axis | Current state | What it means |\n", encoding="utf-8", newline="\n")
        with unittest.mock.patch("sys.stdout"):
            self.assertEqual(gameplay_ladder.main(["--readme"]), 1, "no row and no start-up ladder's row to put it under")

    def test_the_row(self) -> None:
        """The counts, the reached rungs by the start-up mode of their run, and the rungs not established."""
        rec = self.recorded(self.run_log("a", QUIT_LOG + hit(0x1018583F)),
                            self.run_log("c", hit(0x106BC09B) + hit(0x106C3A92), mode="campaign"))
        text = gameplay_ladder.row(rec)
        self.assertTrue(text.startswith(f"| Live gameplay record | 4 / {len(gameplay_ladder.RUNGS)} rungs | "), text)
        self.assertIn("Reached, by the start-up mode of the run that shows it: `front_end`: menu, the game's own quit, "
                      "battle conflict; `campaign`: campaign world (2 run logs). ", text)
        rest = [name for rung, name, *_ in gameplay_ladder.RUNGS if rung not in {"menu", "quit", "battle", "campaign"}]
        self.assertEqual(rest[:6], ["the front end's Quit", "battle over", "BattleCompleted", "campaign turn end", "save", "load"])
        self.assertIn(f"Not established: {', '.join(rest)}. ", text)
        self.assertNotIn("%", text.split(" | ")[1], "nothing is compared: no percentage")
        self.assertTrue(gameplay_ladder.row(gameplay_ladder.record({}, None)).startswith(
            f"| Live gameplay record | 0 / {len(gameplay_ladder.RUNGS)} rungs | "))
        self.assertIn("Reached: none. ", gameplay_ladder.row(gameplay_ladder.record({}, None)))

    def test_only_the_rungs_named(self) -> None:
        """--only: a campaign start-up run's TIME TO FIRST FRAME (no front end) does not replace the menu rung's log."""
        quit_log = self.run_log("a", QUIT_LOG)
        self.record_path.parent.mkdir()
        with unittest.mock.patch("sys.stdout"):
            self.assertEqual(gameplay_ladder.main([str(quit_log), "--record", "--archive", str(self.archive)]), 0)
        first = json.loads(self.record_path.read_text(encoding="utf-8"))
        camp = self.run_log("c", START + MENU + hit(0x106BC09B) + hit(0x106C3A92), mode="campaign")
        self.assertEqual(sorted(gameplay_ladder.assess([camp])), ["campaign", "menu"], "the menu rule matches it too")
        with unittest.mock.patch("sys.stdout"):
            self.assertEqual(gameplay_ladder.main([str(camp), "--record", "--only", "campaign", "--archive", str(self.archive)]), 0)
            self.assertEqual(gameplay_ladder.main(["--check", "--archive", str(self.archive)]), 0)
        rec = {r["id"]: r for r in json.loads(self.record_path.read_text(encoding="utf-8"))["rung"]}
        self.assertEqual(rec["menu"], next(r for r in first["rung"] if r["id"] == "menu"))
        self.assertEqual((rec["campaign"]["status"], rec["campaign"]["log"]), ("REACHED", "generated/c/run.txt"))
        self.assertNotEqual(rec["campaign"]["archive"], rec["menu"]["archive"])

    def test_a_killed_survey_run_records_no_rung(self) -> None:
        """The review's case through the command line: --record --only turn from a --survey run that --stall killed
        after FactionTurnEnd writes no turn rung and keeps no log; the same run with live.exe's report is recorded, and
        --check reads it again from the archive with its run record."""
        text = hit(0x106BC09B) + hit(0x106C3A92) + hit(0x107B34BA)
        killed = self.run_log("k", text, mode="campaign", command=["live.exe", *SURVEY_ARGS], killed=STALLED, survey=[])
        self.record_path.parent.mkdir()
        with unittest.mock.patch("sys.stdout"):
            self.assertEqual(gameplay_ladder.main([str(killed), "--record", "--only", "turn", "--archive", str(self.archive)]), 0)
        rec = {r["id"]: r for r in json.loads(self.record_path.read_text(encoding="utf-8"))["rung"]}
        self.assertEqual(rec["turn"]["status"], "not established")
        self.assertFalse(self.archive.exists() and any(self.archive.iterdir()), "no log kept")
        reported = self.run_log("r", text + REPORT_HEAD + REPORT_END, mode="campaign", command=["live.exe", *SURVEY_ARGS])
        with unittest.mock.patch("sys.stdout"):
            self.assertEqual(gameplay_ladder.main([str(reported), "--record", "--only", "turn", "--archive", str(self.archive)]), 0)
            self.assertEqual(gameplay_ladder.main(["--check", "--archive", str(self.archive)]), 0)
        rec = {r["id"]: r for r in json.loads(self.record_path.read_text(encoding="utf-8"))["rung"]}
        self.assertEqual((rec["turn"]["status"], rec["turn"]["build"]["arguments"]), ("REACHED", SURVEY_ARGS))


class CommittedRecordTests(unittest.TestCase):
    @unittest.skipUnless(gameplay_ladder.RECORD.is_file(), "no committed record")
    def test_the_committed_record(self) -> None:
        """Its logs are read again where the run archive of this machine has them (notes name those it has not)."""
        rec = json.loads(gameplay_ladder.RECORD.read_text(encoding="utf-8"))
        self.assertEqual(gameplay_ladder.check(rec, run_archive.DEFAULT_ROOT)[0], [])

    @unittest.skipUnless(gameplay_ladder.RECORD.is_file(), "no committed record")
    def test_the_battle_results_in_the_order_of_their_times(self) -> None:
        """The battle_results rung's probe lines, in the order its rule asks, have rising first-hit times: the battle's
        end, the results screen, its Continue and the front end's Quit came in that order in the run."""
        rung = next(r for r in json.loads(gameplay_ladder.RECORD.read_text(encoding="utf-8"))["rung"] if r["id"] == "battle_results")
        if rung["status"] != "REACHED":
            self.skipTest("battle_results not established")
        times = [float(m.group(1)) for line in rung["evidence"] if (m := re.search(r"guest address [0-9a-f]{8}, first at ([0-9.]+) s", line))]
        self.assertEqual(len(times), len(rung["rule"]))
        self.assertEqual(times, sorted(times))
        self.assertEqual(len(set(times)), len(times))

    @unittest.skipUnless(gameplay_ladder.RECORD.is_file(), "no committed record")
    def test_the_readme_row(self) -> None:
        """The README's 'Live gameplay record' row is the one the committed record gives (gameplay_ladder.py --readme)."""
        rec = json.loads(gameplay_ladder.RECORD.read_text(encoding="utf-8"))
        self.assertIsNone(gameplay_ladder.readme_problem(rec, gameplay_ladder.README.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
