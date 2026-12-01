#!/usr/bin/env python3
r"""scripts/lift/run_original.py's pure logic, without starting anything: the pinned build and the refusal of any
other, the command line Rome2.exe is started with, the registry exports' differences and which of them the Steam
install's game shares, the lists of a profile's files, the looks at the owner's profile kept from one run to the next
(a write after a run's last look is found at the next pre-flight), the copy of its small files, the menu line among the
game's messages, the stop note and the last look kept in STATE whatever --records names, and the order of a launch's
writes after the run (Launch.after() on stand-ins: no game, no registry): the note is on disk from the launch's start
and holds the first look's blockers before the list after the run becomes the last look, so a launcher ended in the
settle wait leaves a stop.

The registry lines below are in reg.exe's export format; the value names last_game_version and
show_new_options_notification and the data 0x20004 are the ones Rome2.exe (0x402564) and empire.retail.dll
(0x11304951) write. The files the tests hash are made here and are not the game's.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import provenance  # noqa: E402
import run_original  # noqa: E402

KEY = r"HKEY_CURRENT_USER\Software\The Creative Assembly"
EXPORT = "\r\n".join([
    "Windows Registry Editor Version 5.00",
    "",
    f"[{KEY}]",
    "",
    f'[{KEY}\\"Rome2"]',
    '"settings_changed"=dword:00000000',
    "",
    f'[{KEY}\\"Rome2"\\Preferences\\LoadingScreenQuotes]',
    '"quote_index"=dword:0000000d',
    "",
    f"[{KEY}\\Rome2]",
    '"show_new_options_notification"=dword:00020004',
    '"last_game_version"=dword:00020004',
    '"a \\"quoted\\" name"=hex:01,02,03,\\',
    "  04,05",
    "@=\"default\"",
    "",
    f"[{KEY}\\Warhammer3]",
    '"settings_changed"=dword:00000001',
    "",
])


class PinTests(unittest.TestCase):
    def test_the_pins_are_the_repository_s(self) -> None:
        audit = (ROOT / "scripts" / "gen_startup_audit.py").read_text(encoding="utf-8")
        self.assertIn(f'DLL_SHA256 = "{provenance.PINNED_DLL_SHA256}"', audit, "one DLL hash across the repository")
        self.assertEqual(run_original.EXE, Path(r"X:\decompilation\Total War Rome II\Rome2.exe"))

    def test_another_build_is_refused(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        exe = folder / "Rome2.exe"
        exe.write_bytes(b"MZ not the pinned launcher")
        refusals = run_original.pin_refusals(exe)
        self.assertEqual(len(refusals), 2, refusals)
        self.assertIn("SHA-256", refusals[0])
        self.assertIn(f"not the pinned {provenance.PINNED_EXE_SHA256}", refusals[0])
        self.assertTrue(refusals[1].endswith("empire.retail.dll: no such file"), refusals[1])

    def test_the_steam_install_is_never_started(self) -> None:
        steam = Path(r"C:\Program Files (x86)\Steam\steamapps\common\Total War Rome II\Rome2.exe")
        refusals = run_original.pin_refusals(steam)
        self.assertTrue(refusals[0].startswith(f"{steam} is under the Steam folder"), refusals)
        self.assertTrue(run_original.pin_refusals(Path(str(steam).upper()))[0].endswith("is never started"), "in any letter case")

    @unittest.skipUnless(run_original.EXE.is_file(), "the pinned game folder is not on this machine")
    def test_the_pinned_build_is_accepted(self) -> None:
        self.assertEqual(run_original.pin_refusals(run_original.EXE), [])


class CommandTests(unittest.TestCase):
    def test_the_command_line(self) -> None:
        argv = run_original.command(run_original.EXE)
        self.assertEqual(argv, [r"X:\decompilation\Total War Rome II\Rome2.exe", "-sptest"])
        self.assertEqual(subprocess.list2cmdline(argv), r'"X:\decompilation\Total War Rome II\Rome2.exe" -sptest',
                         "argv[0] quoted, as Windows builds it for CreateProcessW")
        self.assertEqual(run_original.command(Path(r"C:\games\Rome2.exe"), ()), [r"C:\games\Rome2.exe"])

    def test_the_menu_line_split_over_messages(self) -> None:
        seen, tail = run_original.menu_seen("", "\n\n****\n***  TIME TO FI")
        self.assertFalse(seen)
        seen, tail = run_original.menu_seen(tail, "RST FRAME: 186seconds\n")
        self.assertTrue(seen)
        self.assertLessEqual(len(tail), 200)


class RegistryTests(unittest.TestCase):
    def test_an_export_is_read(self) -> None:
        keys = run_original.parse_reg(EXPORT)
        self.assertEqual(keys[f"{KEY}\\Rome2"], {"show_new_options_notification": "dword:00020004", "last_game_version": "dword:00020004",
                                                  'a \\"quoted\\" name': "hex:01,02,03,04,05", "@": '"default"'})
        self.assertEqual(keys[KEY], {})
        self.assertEqual(keys[f'{KEY}\\"Rome2"'], {"settings_changed": "dword:00000000"})

    def test_differences(self) -> None:
        before = run_original.parse_reg(EXPORT)
        after = run_original.parse_reg(EXPORT.replace('"last_game_version"=dword:00020004\r\n', "")
                                       .replace('"quote_index"=dword:0000000d', '"quote_index"=dword:0000000e')
                                       .replace(f"[{KEY}\\Warhammer3]", f"[{KEY}\\Warhammer3]\r\n\"new\"=dword:00000001"))
        self.assertEqual(run_original.reg_diff(before, after), [
            (f'{KEY}\\"Rome2"\\Preferences\\LoadingScreenQuotes', "quote_index: dword:0000000d -> dword:0000000e"),
            (f"{KEY}\\Rome2", "last_game_version: dword:00020004 -> (removed)"),
            (f"{KEY}\\Warhammer3", "new: (none) -> dword:00000001"),
        ])
        self.assertEqual(run_original.reg_diff(before, before), [])
        self.assertEqual(run_original.reg_diff(before, {k: v for k, v in before.items() if "Warhammer3" not in k}),
                         [(f"{KEY}\\Warhammer3", "key removed")])

    def test_the_keys_the_steam_install_shares(self) -> None:
        for key in (f"{KEY}\\Rome2", f"{KEY}\\Rome2\\LastKeySet", f'{KEY}\\"Rome2"', f'{KEY}\\"Rome2"\\Preferences\\Campaigns',
                    f"{KEY}\\Launcher", f"{KEY}\\launcher\\214950"):
            self.assertTrue(run_original.shared(key), key)
        for key in (KEY, f"{KEY}\\Warhammer3", f"{KEY}\\Rome2_other"):
            self.assertFalse(run_original.shared(key), key)


class SnapshotTests(unittest.TestCase):
    def test_a_folder_s_files_and_their_changes(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "logs").mkdir()
        (folder / "logs" / "mods.log.txt").write_bytes(b"a\n")
        (folder / "keep.txt").write_bytes(b"k")
        before = run_original.snapshot(folder)
        self.assertEqual({k: v[0] for k, v in before.items()}, {"logs": -1, os.path.join("logs", "mods.log.txt"): 2, "keep.txt": 1})
        self.assertEqual(run_original.snapshot_diff(before, run_original.snapshot(folder)), [])
        self.assertEqual(run_original.snapshot_digest(before), run_original.snapshot_digest(dict(reversed(list(before.items())))))
        (folder / "logs" / "mods.log.txt").write_bytes(b"abc\n")
        later = time.time() + 5
        os.utime(folder / "logs" / "mods.log.txt", (later, later))
        (folder / "keep.txt").unlink()
        (folder / "new.txt").write_bytes(b"nn")
        diff = run_original.snapshot_diff(before, run_original.snapshot(folder))
        self.assertEqual([re.sub(r"modified .*", "modified ...", d) for d in diff if not d.startswith("changed logs:")],
                         ["removed keep.txt", "changed " + os.path.join("logs", "mods.log.txt") + ": size 2 -> 4, modified ...", "added new.txt (2 bytes)"])
        self.assertEqual(run_original.snapshot(folder / "absent"), {})


class StandInProfile(unittest.TestCase):
    """A stand-in owner's profile and records folder (STATE) in a temporary folder; no tests of its own."""

    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(run_original, "PROFILE_ROOT", root / "The Creative Assembly"))
        self.own = root / "The Creative Assembly" / run_original.OWN_PROFILE
        (self.own / "scripts").mkdir(parents=True)
        self.prefs = self.own / "scripts" / "preferences.script.txt"
        self.prefs.write_bytes(b"x_res 2560;\r\n")
        self.records = root / "records"
        (self.records / "runs").mkdir(parents=True)
        self.enterContext(mock.patch.object(run_original, "STATE", self.records))

    def rewrite(self, seconds: float) -> None:
        """The same number of bytes written again later, as the second write of the first launch was (4070 bytes)."""
        self.prefs.write_bytes(b"x_res 3840;\r\n")
        later = time.time() + seconds
        os.utime(self.prefs, (later, later))

    def keep(self, run: str, what: str) -> None:
        run_original.write_look(self.records / run_original.LAST_LOOK, run_original.look(run_original.snapshot(self.own), run, what))


class LookTests(StandInProfile):
    """The looks at the owner's profile kept between runs."""

    def test_no_look_yet_finds_nothing(self) -> None:
        self.assertIsNone(run_original.last_look(self.records))
        self.assertEqual(run_original.since_look(None, run_original.snapshot(self.own)), [])

    def test_a_write_after_the_last_look_is_found(self) -> None:
        self.keep("20261130_210657", "settled")
        self.assertEqual(run_original.since_look(run_original.last_look(self.records), run_original.snapshot(self.own)), [])
        self.rewrite(80)
        changed = run_original.since_look(run_original.last_look(self.records), run_original.snapshot(self.own))
        self.assertEqual(len(changed), 1, changed)
        self.assertTrue(changed[0].startswith("changed " + os.path.join("scripts", "preferences.script.txt") + ": size 13 -> 13, modified"), changed)

    def test_a_change_is_noted_once_and_the_owner_s_removal_of_the_note_accepts_it(self) -> None:
        self.keep("20261130_210657", "after")
        (self.records / run_original.BLOCKED).write_text("run 20261130_210657:\nan earlier blocker\n", encoding="utf-8")
        self.rewrite(80)
        changed = run_original.note_profile_change(self.records, "20261201_090000", "pre-flight of run 20261201_090000 (refused)")
        self.assertEqual(len(changed), 1)
        note = (self.records / run_original.BLOCKED).read_text(encoding="utf-8")
        self.assertTrue(note.startswith("run 20261130_210657:\nan earlier blocker\n"), "the earlier text stays")
        self.assertIn("pre-flight of run 20261201_090000 (refused): the owner's profile changed after the last look (after, run 20261130_210657", note)
        self.assertIn(changed[0], note)
        self.assertEqual(run_original.last_look(self.records)["run"], "20261201_090000", "the list now is the last look")
        self.assertEqual(run_original.note_profile_change(self.records, "20261201_090100", "again"), [], "noted once")
        self.assertEqual((self.records / run_original.BLOCKED).read_text(encoding="utf-8"), note)

    def test_a_run_whose_look_kept_only_its_digest(self) -> None:
        run = self.records / "runs" / "20261130_210657"
        run.mkdir()
        digest = run_original.snapshot_digest(run_original.snapshot(self.own))
        (run / "launch.json").write_text(json.dumps({"owner_profile_after": {"files": 2, "digest": digest}}), encoding="utf-8")
        last = run_original.last_look(self.records)
        self.assertEqual((last["run"], last["digest"]), ("20261130_210657", digest))
        self.assertEqual(run_original.since_look(last, run_original.snapshot(self.own)), [])
        self.rewrite(80)
        changed = run_original.since_look(last, run_original.snapshot(self.own))
        self.assertEqual(len(changed), 1)
        self.assertTrue(changed[0].startswith(f"list digest {digest[:16]} -> ") and changed[0].endswith("(that look kept no list)"), changed)
        self.keep("20261201_090000", "settled")
        self.assertEqual(run_original.last_look(self.records)["run"], "20261201_090000", "the kept last look goes before launch.json")

    def test_the_small_files_are_copied_and_the_profile_is_only_read(self) -> None:
        (self.own / "save_games").mkdir()
        (self.own / "save_games" / "big.save").write_bytes(b"s" * 64)
        before = run_original.snapshot(self.own)
        to = self.records / "runs" / "20261201_090000" / "owner_profile_before"
        self.assertEqual(run_original.copy_small(self.own, to, limit=32), (1, 13, []))
        copy = to / "scripts" / "preferences.script.txt"
        self.assertEqual(copy.read_bytes(), self.prefs.read_bytes())
        self.assertEqual(copy.stat().st_mtime_ns, self.prefs.stat().st_mtime_ns, "the time is kept")
        self.assertFalse((to / "save_games" / "big.save").exists())
        self.assertEqual(run_original.snapshot(self.own), before)

    def test_the_second_look_waits_longer_than_nvbackend_s_minute(self) -> None:
        self.assertGreater(run_original.SETTLE_SECONDS, 60 * 2)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            run_original.main(["menu", "--settle-seconds", "30", "--records", str(self.records)])


class StopFolderTests(StandInProfile):
    """The stop note and the last look are kept in STATE whatever --records names (stand-ins in a temporary folder:
    STATE is not the records folder here)."""

    def setUp(self) -> None:
        super().setUp()
        self.state = self.records.parent / "state"
        self.state.mkdir()
        self.enterContext(mock.patch.object(run_original, "STATE", self.state))
        self.other = self.records  # a --records folder that is not STATE

    def test_a_note_in_state_stops_a_launch_with_any_records_folder(self) -> None:
        (self.state / run_original.BLOCKED).write_text("run 20261130_210657:\nthe owner's profile changed\n", encoding="utf-8")
        refusals, _ = run_original.stop_checks(self.other)
        self.assertEqual(len(refusals), 1, refusals)
        self.assertTrue(refusals[0].startswith(f"{self.state / run_original.BLOCKED} exists"), refusals)
        self.assertIn("the owner's profile changed", refusals[0])

    def test_check_with_another_records_folder_refuses(self) -> None:
        (self.state / run_original.BLOCKED).write_text("run 20261130_210657:\nthe owner's profile changed\n", encoding="utf-8")
        exe = self.records.parent / "game" / "Rome2.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"MZ a stand-in")
        listener = mock.MagicMock()  # the OutputDebugString listener's names are not taken by a test
        with mock.patch("watch_rungs.Listener", listener), contextlib.redirect_stdout(io.StringIO()) as out:
            code = run_original.main(["--check", "--records", str(self.other), "--exe", str(exe)])
        self.assertEqual(code, 1)
        self.assertIn(f"REFUSED {self.state / run_original.BLOCKED} exists", out.getvalue())

    def test_the_default_records_folder_is_state(self) -> None:
        seen = []
        with mock.patch.object(run_original, "checks", lambda exe, records, elevation: (seen.append(records), ([], []))[1]), \
                mock.patch.object(run_original, "elevated", lambda: True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_original.main(["--check"]), 0)
        self.assertEqual(seen, [self.state.resolve()])

    def test_a_note_in_the_records_folder_also_stops_it(self) -> None:
        (self.other / run_original.BLOCKED).write_text("a note\n", encoding="utf-8")
        refusals, _ = run_original.stop_checks(self.other)
        self.assertEqual([r.split(" exists")[0] for r in refusals], [str(self.other / run_original.BLOCKED)])
        self.assertEqual(run_original.stop_checks(self.state)[0], [], "with --records STATE only STATE is looked at")

    def test_the_last_look_in_state_is_compared_with_any_records_folder(self) -> None:
        run_original.write_look(self.state / run_original.LAST_LOOK, run_original.look(run_original.snapshot(self.own), "20261130_210657", "settled"))
        refusals, notes = run_original.stop_checks(self.other)
        self.assertEqual(refusals, [])
        self.assertTrue(any("as the last look saw it (settled, run 20261130_210657)" in n for n in notes), notes)
        self.rewrite(80)
        refusals, _ = run_original.stop_checks(self.other)
        self.assertEqual(len(refusals), 1, refusals)
        self.assertIn("changed after the last look (settled, run 20261130_210657", refusals[0])

    def test_a_change_is_noted_in_state(self) -> None:
        run_original.write_look(self.state / run_original.LAST_LOOK, run_original.look(run_original.snapshot(self.own), "20261130_210657", "after"))
        self.rewrite(80)
        self.assertEqual(len(run_original.note_profile_change(self.other, "20261201_090000", "pre-flight")), 1)
        self.assertTrue((self.state / run_original.BLOCKED).exists())
        self.assertFalse((self.other / run_original.BLOCKED).exists())
        self.assertFalse((self.other / run_original.LAST_LOOK).exists())
        self.assertEqual(run_original.last_look(self.other)["run"], "20261201_090000")

    def test_a_last_look_that_cannot_be_read_refuses(self) -> None:
        (self.state / run_original.LAST_LOOK).write_text("{not json", encoding="utf-8")
        refusals, _ = run_original.stop_checks(self.other)
        self.assertEqual(len(refusals), 1, refusals)
        self.assertIn("which could not be read", refusals[0])


class NoteOrderTests(StandInProfile):
    """The order of a launch's writes, with stand-ins for the game, the registry and the watchers (nothing is started
    and the registry is not read): the note is on disk from the launch's start, and the first look's blockers are on
    disk before the list after the run becomes the last look; a launcher ended in the settle wait leaves a stop."""

    SHARED = KEY + "\\Rome2"

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        root = self.records.parent
        self.exe = root / "game" / "Rome2.exe"
        self.exe.parent.mkdir()
        self.exe.write_bytes(b"MZ a stand-in")
        (root / "The Creative Assembly" / run_original.RUN_PROFILE / "logs").mkdir(parents=True)
        self.launch = run_original.Launch(self.exe, self.records, None, 600, 30, 90, 900)
        self.launch.run.mkdir(parents=True)
        self.enterContext(mock.patch.object(run_original, "running", lambda images=None: []))
        self.reg_before = {self.SHARED: {"last_game_version": "dword:00020004"}}
        self.reg_now = dict(self.reg_before)
        self.launch.reg_export = lambda name: self.reg_now
        self.stand_in = mock.MagicMock()
        self.stand_in.vfs_log.return_value = 0

    def note(self) -> str | None:
        path = run_original.STATE / run_original.BLOCKED
        return path.read_text(encoding="utf-8") if path.exists() else None

    def report(self) -> dict | None:
        path = self.launch.run / "launch.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def after(self, during=None) -> int:
        """Launch.after() on lists taken here; `during` stands for what happens while the game runs."""
        own_before, game_before = run_original.snapshot(self.own), run_original.snapshot(self.exe.parent)
        self.launch.write_note("the launch began")  # as go() does before launch()
        if during:
            during()
        return self.launch.after(mock.Mock(returncode=0), "ended after WM_CLOSE", {"error": "stand-in"}, None, self.reg_before,
                                 own_before, game_before, self.stand_in)

    def test_the_note_is_written_before_the_launch(self) -> None:
        at_launch = []
        slot = mock.MagicMock()
        with mock.patch.object(run_original, "checks", lambda *a: ([], [])), mock.patch("live_lock.acquire", return_value=slot), \
                mock.patch.object(run_original.Launch, "launch", lambda launch: at_launch.append(self.note()) or 0):
            self.assertEqual(self.launch.go(), 0)
        self.assertEqual(len(at_launch), 1)
        self.assertIn("NOT COMPLETE", at_launch[0])
        slot.release.assert_called_once()
        refusals, _ = run_original.stop_checks(self.records)
        self.assertEqual(len(refusals), 1, "a launcher that ends here leaves a stop")
        self.assertIn("NOT COMPLETE", refusals[0])

    def test_the_launcher_ended_in_the_settle_wait_leaves_the_first_look_s_blockers(self) -> None:
        """The reviewer's case: a shared registry value and the owner's profile change in the run, and the launcher is
        ended (not by an exception it can catch) while it waits for the second look."""
        self.reg_now = {self.SHARED: {}}
        seen = {}
        write_look, move = run_original.write_look, run_original.shutil.move

        def spy_look(path, look):
            if path.name == run_original.LAST_LOOK and look["look"] == "after":
                seen["note at the last look"], seen["report at the last look"] = self.note(), self.report()
            write_look(path, look)

        def spy_move(source, target):
            seen["note at the move"] = self.note()
            return move(source, target)

        def ended(seconds):
            raise SystemExit("the launcher's console was closed")

        self.launch.game_end = time.monotonic()
        with mock.patch.object(run_original, "write_look", spy_look), mock.patch.object(run_original.shutil, "move", spy_move), \
                mock.patch.object(run_original.time, "sleep", ended), self.assertRaises(SystemExit):
            self.after(lambda: self.rewrite(5))
        for when in ("note at the last look", "note at the move"):
            self.assertIn("last_game_version: dword:00020004 -> (removed)", seen[when], when)
            self.assertIn("the owner's profile changed", seen[when], when)
            self.assertIn("NOT COMPLETE", seen[when], when)
        self.assertEqual(seen["report at the last look"]["complete"], False)
        self.assertEqual(len(seen["report at the last look"]["blockers"]), 2)
        self.assertFalse((run_original.PROFILE_ROOT / run_original.RUN_PROFILE).exists(), "Rome2_autotest was moved away")
        refusals, _ = run_original.stop_checks(self.records)
        self.assertEqual(len(refusals), 1, "the next pre-flight refuses")
        self.assertIn("last_game_version: dword:00020004 -> (removed)", refusals[0])
        self.assertEqual(self.report()["complete"], False)

    def test_a_clean_run_takes_its_note_away(self) -> None:
        self.launch.game_end = time.monotonic() - run_original.SETTLE_SECONDS - 1
        self.assertEqual(self.after(), 0)
        self.assertIsNone(self.note())
        self.assertEqual((self.report()["complete"], self.report()["blockers"]), (True, []))
        self.assertEqual(run_original.last_look(self.records)["look"], "settled")
        self.assertEqual(run_original.stop_checks(self.records)[0], [])

    def test_a_change_at_the_second_look_is_noted_before_it_becomes_the_last_look(self) -> None:
        seen = {}
        write_look = run_original.write_look

        def spy_look(path, look):
            if path.name == run_original.LAST_LOOK and look["look"] == "settled":
                seen["note"] = self.note()
            write_look(path, look)

        def nvbackend(seconds):  # the owner's file written again while the launcher waits
            self.rewrite(80)

        self.launch.game_end = time.monotonic()
        with mock.patch.object(run_original, "write_look", spy_look), mock.patch.object(run_original.time, "sleep", nvbackend):
            self.assertEqual(self.after(), 1)
        self.assertIn("changed after the first look after the run", seen["note"])
        note = self.note()
        self.assertNotIn("NOT COMPLETE", note)
        self.assertIn("changed after the first look after the run", note)
        self.assertEqual(self.report()["complete"], True)

    def test_a_note_another_hand_changed_stays(self) -> None:
        self.launch.write_note("the launch began")
        with open(run_original.STATE / run_original.BLOCKED, "a", encoding="utf-8", newline="\n") as note:
            note.write("the owner: keep this\n")
        self.launch.take_note_away("the looks after the run found nothing")
        self.assertIn("the owner: keep this", self.note())


if __name__ == "__main__":
    unittest.main()
