#!/usr/bin/env python3
"""scripts/lift/gameplay_ladder.py: the rules on run logs, the record it writes (a rung is never lost), its check, and
the committed record port/lifted_live/gameplay_ladder.json.

QUIT_LOG's lines are copied from a real run log: build_live.py --run of 2026-12-01 01:56 in the m-session worktree
(input "on:TIME TO FIRST FRAME;600:close"), whose generated/lifted/live/last_run.txt had the SHA-256 fe3dfb32... The probe
lines of the other logs are in the runner's form (live_probes.reached_line) with times made up here.
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import gameplay_ladder  # noqa: E402
import live_probes  # noqa: E402

QUIT_LOG = """\
REACHED: DLL entry returned 1 for DLL_PROCESS_ATTACH (CRT start-up and static initializers ran)
[wm] WM_CLOSE for the game's window at frame 628, thread 14268; foreground window: the game's; sent while a scripted message is dispatched
[wm] WM_DESTROY for the game's window at frame 628, thread 14268; foreground window: of class "CASCADIA_HOSTING_WINDOW_CLASS"; sent while a scripted message is dispatched
[quit] PostQuitMessage(0) called from 100ed7d4 on thread 14268 at frame 628
REACHED: entry_point returned 0
[launcher] FreeLibrary of the game DLL (Rome2.exe 0x4024c6): 1 module references left, 1 guest worker threads running
[exit] Rome2.exe's ExitProcess(0): 0 of 1 other guest threads stopped at their next transfer, the rest wait inside a call; DLL_PROCESS_DETACH (lpReserved 1) on thread 14268, module references 1
REACHED: DLL entry returned 1 for DLL_PROCESS_DETACH (process exit, lpReserved 1)
REACHED: process exit, code 0
guest: \n\n*******************************************
***  TIME TO FIRST FRAME: 135seconds
*******************************************
"""


def hit(addr: int) -> str:
    return f"{live_probes.reached_line(addr)}12.345 s, thread 7\n"


class RuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def log(self, name: str, text: str) -> Path:
        path = self.dir / name
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def test_the_game_s_quit_and_the_menu(self) -> None:
        found = gameplay_ladder.assess([self.log("a.txt", QUIT_LOG)])
        self.assertEqual(sorted(found), ["menu", "quit"])
        self.assertEqual(found["quit"]["evidence"], ["[quit] PostQuitMessage(0) called from 100ed7d4 on thread 14268 at frame 628",
                                                     "REACHED: entry_point returned 0",
                                                     "REACHED: DLL entry returned 1 for DLL_PROCESS_DETACH (process exit, lpReserved 1)",
                                                     "REACHED: process exit, code 0"])
        self.assertIsNone(found["quit"]["build"], "no status.json beside the log")

    def test_a_stop_rules_out_the_quit_rungs_only(self) -> None:
        found = gameplay_ladder.assess([self.log("a.txt", QUIT_LOG + "STOP: guest called TerminateProcess(ffffffff, 1) from 1168d295\n")])
        self.assertEqual(sorted(found), ["menu"])

    def test_the_front_end_s_quit_needs_its_probes(self) -> None:
        self.assertNotIn("frontend_quit", gameplay_ladder.assess([self.log("a.txt", QUIT_LOG + hit(0x11211180))]))
        self.assertNotIn("frontend_quit", gameplay_ladder.assess([self.log("b.txt", hit(0x11049C35))]), "and the quit")
        self.assertIn("frontend_quit", gameplay_ladder.assess([self.log("c.txt", QUIT_LOG + hit(0x11049C35))]))

    def test_a_probe_line_after_guest_output(self) -> None:
        """As in the front-end run of 2026-12-01 02:09: the runner's line glued to the guest's unfinished one."""
        text = ("Opening database: Done Recruitable unit fixups (10ms delta, 79271ms total, 0M"
                + hit(0x1018583F))
        self.assertEqual(gameplay_ladder.assess([self.log("a.txt", text)])["battle"]["evidence"], [text.rstrip("\n")])

    def test_probe_rungs_and_alternatives(self) -> None:
        text = hit(0x10222516) + hit(0x106BC09B) + hit(0x106C3A92) + hit(0x107E6DA0)
        found = gameplay_ladder.assess([self.log("a.txt", text)])
        self.assertEqual(sorted(found), ["battle_end", "campaign", "save"])
        self.assertNotIn("campaign", gameplay_ladder.assess([self.log("b.txt", hit(0x106BA23E))]), "needs the first tick too")

    def test_the_first_log_given_that_shows_a_rung(self) -> None:
        a, b = self.log("a.txt", "nothing\n"), self.log("b.txt", QUIT_LOG)
        c = self.log("c.txt", QUIT_LOG + hit(0x1018583F))
        found = gameplay_ladder.assess([a, b, c])
        self.assertEqual((found["quit"]["log"], found["battle"]["log"]), (str(b), str(c)))

    def test_the_build_beside_the_log(self) -> None:
        log = self.log("last_run.txt", QUIT_LOG)
        (self.dir / "status.json").write_text(json.dumps({"log_sha256": gameplay_ladder.sha256(log), "live_exe_sha256": "e" * 64,
                                                          "source_commit": "abc", "source_changed": True, "other": 1}), encoding="utf-8")
        self.assertEqual(gameplay_ladder.build_of(log), {"live_exe_sha256": "e" * 64, "source_commit": "abc", "source_changed": True})
        (self.dir / "status.json").write_text(json.dumps({"log_sha256": "0" * 64}), encoding="utf-8")
        self.assertIsNone(gameplay_ladder.build_of(log), "a status of another log")

    def test_every_probe_of_a_rule_is_a_default_probe(self) -> None:
        defaults = {f"{a:08x}" for a in live_probes.load_defaults()}
        for rung_id, _, _, rule, _ in gameplay_ladder.RUNGS:
            for line in rule:
                for addr in re.findall(r"guest address ([0-9a-f]{8})", line):
                    self.assertIn(addr, defaults, f"{rung_id}: {addr} is in port/lifted_live/probes.tsv")


class RecordTests(unittest.TestCase):
    def test_a_record_keeps_what_it_had(self) -> None:
        log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "a.txt"
        log.write_text(QUIT_LOG + hit(0x1018583F), encoding="utf-8", newline="\n")
        first = gameplay_ladder.record(gameplay_ladder.assess([log]), None)
        self.assertEqual((first["reached"], first["rungs"]), (3, len(gameplay_ladder.RUNGS)))
        self.assertEqual(gameplay_ladder.check(first), [])
        log.write_text("only this\n", encoding="utf-8", newline="\n")
        second = gameplay_ladder.record(gameplay_ladder.assess([log]), first)
        self.assertEqual([r["status"] for r in second["rung"]], [r["status"] for r in first["rung"]])
        self.assertEqual(next(r for r in second["rung"] if r["id"] == "battle")["evidence"], [hit(0x1018583F).rstrip("\n")])

    def test_the_check(self) -> None:
        rec = gameplay_ladder.record({}, None)
        self.assertEqual(gameplay_ladder.check(rec), [])
        rec["rung"][1].update(status="REACHED", evidence=["REACHED: entry_point returned 0"])
        rec["reached"] = 1
        self.assertEqual(gameplay_ladder.check(rec), ["quit: its evidence lines do not satisfy its rule"])
        rec["rung"][1]["rule"] = ["x"]
        self.assertIn("quit: its rule is not the module's", gameplay_ladder.check(rec))

    @unittest.skipUnless(gameplay_ladder.RECORD.is_file(), "no committed record")
    def test_the_committed_record(self) -> None:
        self.assertEqual(gameplay_ladder.check(json.loads(gameplay_ladder.RECORD.read_text(encoding="utf-8"))), [])


if __name__ == "__main__":
    unittest.main()
