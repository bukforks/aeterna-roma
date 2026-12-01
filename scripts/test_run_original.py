#!/usr/bin/env python3
r"""scripts/lift/run_original.py's pure logic, without starting anything: the pinned build and the refusal of any
other, the command line Rome2.exe is started with, the registry exports' differences and which of them the Steam
install's game shares, the lists of a profile's files, and the menu line among the game's messages.

The registry lines below are in reg.exe's export format; the value names last_game_version and
show_new_options_notification and the data 0x20004 are the ones Rome2.exe (0x402564) and empire.retail.dll
(0x11304951) write. The files the tests hash are made here and are not the game's.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
