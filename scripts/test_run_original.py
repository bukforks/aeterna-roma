#!/usr/bin/env python3
r"""scripts/lift/run_original.py's pure logic, without starting anything: the pinned build and the refusal of any
other, the command line Rome2.exe is started with, the registry exports' differences and which of them the Steam
install's game shares, the lists of a profile's files, the looks at the owner's profile kept from one run to the next
(a write after a run's last look is found at the next pre-flight), the copy of its small files, and the menu line
among the game's messages.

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


class LookTests(unittest.TestCase):
    """The looks at the owner's profile kept between runs, on a stand-in profile in a temporary folder."""

    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(run_original, "PROFILE_ROOT", root / "The Creative Assembly"))
        self.own = root / "The Creative Assembly" / run_original.OWN_PROFILE
        (self.own / "scripts").mkdir(parents=True)
        self.prefs = self.own / "scripts" / "preferences.script.txt"
        self.prefs.write_bytes(b"x_res 2560;\r\n")
        self.records = root / "records"
        (self.records / "runs").mkdir(parents=True)

    def rewrite(self, seconds: float) -> None:
        """The same number of bytes written again later, as the second write of the first launch was (4070 bytes)."""
        self.prefs.write_bytes(b"x_res 3840;\r\n")
        later = time.time() + seconds
        os.utime(self.prefs, (later, later))

    def keep(self, run: str, what: str) -> None:
        run_original.write_look(self.records / run_original.LAST_LOOK, run_original.look(run_original.snapshot(self.own), run, what))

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


if __name__ == "__main__":
    unittest.main()
