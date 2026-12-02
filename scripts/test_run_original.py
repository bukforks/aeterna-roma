#!/usr/bin/env python3
r"""scripts/lift/run_original.py's pure logic, without starting anything: the pinned build and the refusal of any
other, the command line Rome2.exe is started with, the registry exports' differences and which of them the Steam
install's game shares, the loading screen's values accepted and logged (the owner, 2026-12-01 ~23:15) and every other
registry difference refused, with the image bytes their names come from, the lists of a profile's files, the looks at the owner's profile kept from one run to the next
(a write after a run's last look is found at the next pre-flight), the copy of its small files, the menu line among the
game's messages, the stop note and the last look kept in STATE whatever --records names, and the order of a launch's
writes after the run (Launch.after() on stand-ins: no game, no registry): the note is on disk from the launch's start
and holds the first look's blockers before the list after the run becomes the last look, so a launcher ended in the
settle wait leaves a stop. For replay and battle: the new profile holds only the switches battle_ticks.py gives a
lifted run and the replay, the game is ended after the last tick log, the tick logs are collected with their
provenance, the watchers' records of a battle or replay launch are written to its own folder only (the menu run's
records at the records folder's top level, the rungs' reference, are left as they were), a run to the menu's records
are copied to its folder, each provenance of a run names its launch and a replay's is refused as the menu reference,
and the records manifest names each file's run and build.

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
QUOTES = f'{KEY}\\"Rome2"\\Preferences\\LoadingScreenQuotes'
# That key's values in the exports before and after the replay launch 20261201_212129 (its reg_before.reg, reg_after.reg).
QUOTES_BEFORE = {"last_quote_was_advice": "dword:00000000", "quote_index": "dword:0000000d", "advice_Campaign_index": "dword:00000006",
                 "advice_Battle_index": "dword:00000006"}
QUOTES_AFTER = {**QUOTES_BEFORE, "last_quote_was_advice": "dword:00000001", "quote_index": "dword:0000000e"}
WRITES_OF_20261201_212129 = [
    {"key": QUOTES, "value": "last_quote_was_advice", "before": "dword:00000000", "after": "dword:00000001"},
    {"key": QUOTES, "value": "quote_index", "before": "dword:0000000d", "after": "dword:0000000e"}]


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

    def test_the_loading_screen_s_writes_are_accepted(self) -> None:
        """The owner's answer of 2026-12-01 ~23:15: the values the quote picker 0x10ca7c90 writes, and only those."""
        self.assertEqual(run_original.QUOTE_KEY, QUOTES)
        found = lambda before, after: run_original.registry_findings(run_original.reg_changes(before, after))  # noqa: E731
        self.assertEqual(found({QUOTES: QUOTES_BEFORE}, {QUOTES: QUOTES_AFTER}), (WRITES_OF_20261201_212129, []))
        for name in ("advice_Frontend_index", "advice_Battle_index", "advice_Naval_index", "advice_Campaign_index",
                     "advice_Multiplayer_battle_index"):
            for then in (None, "dword:00000006"):  # the picker writes a value it does not find
                before = {QUOTES: {k: v for k, v in QUOTES_BEFORE.items() if k != name} | ({name: then} if then else {})}
                accepted, other = found(before, {QUOTES: {**before[QUOTES], name: "dword:00000007"}})
                self.assertEqual((accepted, other), ([{"key": QUOTES, "value": name, "before": then, "after": "dword:00000007"}], []), name)
        self.assertIn("quote_index: dword:0000000d -> dword:0000000e: written by the loading screen's quote picker 0x10ca7c90; accepted "
                      "(the owner, 2026-12-01 ~23:15: \"Yes, allow and log them\") and logged", run_original.quote_line(WRITES_OF_20261201_212129[1]))

    def test_every_other_registry_difference_is_refused(self) -> None:
        """Another value of that key, a value removed there, data of another type, the key removed or added, and any
        difference in any other key, shared with the Steam install or not."""
        found = lambda before, after: run_original.registry_findings(run_original.reg_changes(before, after))  # noqa: E731
        warhammer = f"{KEY}\\Warhammer3\\Preferences\\LoadingScreenQuotes"
        campaigns = f'{KEY}\\"Rome2"\\Preferences\\Campaigns'
        cases = {
            "another value of the key": ({QUOTES: QUOTES_BEFORE}, {QUOTES: {**QUOTES_AFTER, "quote_source": "dword:00000001"}},
                                         [(QUOTES, "quote_source: (none) -> dword:00000001")]),
            "the table's end of list": ({QUOTES: QUOTES_BEFORE}, {QUOTES: {**QUOTES_BEFORE, "advice_EOL_NUM_GAME_TYPES_index": "dword:00000001"}},
                                        [(QUOTES, "advice_EOL_NUM_GAME_TYPES_index: (none) -> dword:00000001")]),
            "another letter case": ({QUOTES: QUOTES_BEFORE}, {QUOTES: {**QUOTES_BEFORE, "Quote_Index": "dword:00000001"}},
                                    [(QUOTES, "Quote_Index: (none) -> dword:00000001")]),
            "an accepted name removed": ({QUOTES: QUOTES_BEFORE}, {QUOTES: {k: v for k, v in QUOTES_BEFORE.items() if k != "quote_index"}},
                                         [(QUOTES, "quote_index: dword:0000000d -> (removed)")]),
            "another type": ({QUOTES: QUOTES_BEFORE}, {QUOTES: {**QUOTES_BEFORE, "quote_index": '"14"'}},
                             [(QUOTES, 'quote_index: dword:0000000d -> "14"')]),
            "the key removed": ({QUOTES: QUOTES_BEFORE, KEY: {}}, {KEY: {}}, [(QUOTES, "key removed")]),
            "the key added": ({KEY: {}}, {KEY: {}, QUOTES: {"quote_index": "dword:00000000"}}, [(QUOTES, "key added; quote_index = dword:00000000")]),
            "the same names in another game's key": ({warhammer: {"quote_index": "dword:00000001"}}, {warhammer: {"quote_index": "dword:00000002"}},
                                                     [(warhammer, "quote_index: dword:00000001 -> dword:00000002")]),
            "a value in another key the Steam install shares": ({campaigns: {"main_rome": "dword:00000001"}}, {campaigns: {"main_rome": "dword:00000002"}},
                                                                [(campaigns, "main_rome: dword:00000001 -> dword:00000002")]),
        }
        for case, (before, after, refused) in cases.items():
            accepted, other = found(before, after)
            self.assertEqual(other, refused, case)
            self.assertTrue(all(entry["value"] in ("last_quote_was_advice", "quote_index") for entry in accepted), case)
        self.assertEqual(run_original.registry_blocker(QUOTES, "quote_source: (none) -> dword:00000001"),
                         f"the run changed a value the Steam install's game also reads: {QUOTES}: quote_source: (none) -> dword:00000001")
        self.assertEqual(run_original.registry_blocker(warhammer, "key removed"), f"the run changed the registry: {warhammer}: key removed")
        self.assertEqual(run_original.registry_blocker(warhammer, "key removed", later=True),
                         f"after the first look, the registry changed: {warhammer}: key removed")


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
        self.other_file = self.own / "logs" / "stand_in.txt"  # any other file of the owner's profile
        self.other_file.parent.mkdir()
        self.other_file.write_bytes(b"a\r\n")
        self.records = root / "records"
        (self.records / "runs").mkdir(parents=True)
        self.enterContext(mock.patch.object(run_original, "STATE", self.records))

    def rewrite(self, seconds: float) -> None:
        """The owner's preferences, the same number of bytes written again later, as the second write of the first
        launch was (4070 bytes): accepted and logged since the owner's answer of 2026-12-01."""
        self.prefs.write_bytes(b"x_res 3840;\r\n")
        later = time.time() + seconds
        os.utime(self.prefs, (later, later))

    def rewrite_other(self, seconds: float) -> None:
        """Another file of the owner's profile written again later: still refused."""
        self.other_file.write_bytes(b"b\r\n")
        later = time.time() + seconds
        os.utime(self.other_file, (later, later))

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
        self.assertEqual(run_original.look_changes(run_original.last_look(self.records), run_original.snapshot(self.own)), (changed, []),
                         "the owner's preferences apart from the rest")
        self.rewrite_other(90)
        prefs, rest = run_original.look_changes(run_original.last_look(self.records), run_original.snapshot(self.own))
        self.assertEqual((prefs, len(rest)), (changed, 1))
        self.assertTrue(rest[0].startswith("changed " + os.path.join("logs", "stand_in.txt") + ": size 3 -> 3, modified"), rest)

    def test_a_change_of_the_owner_s_preferences_alone_is_not_noted(self) -> None:
        """The owner, 2026-12-01: "let it change the rome II settings at will"."""
        self.keep("20261130_210657", "after")
        self.rewrite(80)
        self.assertEqual(run_original.note_profile_change(self.records, "20261201_090000", "pre-flight"), [])
        self.assertFalse((self.records / run_original.BLOCKED).exists())
        self.assertEqual(run_original.last_look(self.records)["run"], "20261130_210657", "the last look stays as it was")

    def test_a_change_is_noted_once_and_the_owner_s_removal_of_the_note_accepts_it(self) -> None:
        self.keep("20261130_210657", "after")
        (self.records / run_original.BLOCKED).write_text("run 20261130_210657:\nan earlier blocker\n", encoding="utf-8")
        self.rewrite_other(80)
        changed = run_original.note_profile_change(self.records, "20261201_090000", "pre-flight of run 20261201_090000 (refused)")
        self.assertEqual(len(changed), 1)
        note = (self.records / run_original.BLOCKED).read_text(encoding="utf-8")
        self.assertTrue(note.startswith("run 20261130_210657:\nan earlier blocker\n"), "the earlier text stays")
        self.assertIn("pre-flight of run 20261201_090000 (refused): the owner's profile changed after the last look (after, run 20261130_210657", note)
        self.assertIn(changed[0], note)
        self.assertEqual(run_original.last_look(self.records)["run"], "20261201_090000", "the list now is the last look")
        self.assertEqual(run_original.last_look(self.records)["preferences"]["sha256"], run_original.file_sha256(self.prefs),
                         "the look keeps the owner's preferences' state")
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
        self.assertEqual(run_original.copy_small(self.own, to, limit=32), (2, 13 + 3, []), "the preferences and the other stand-in file")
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
        self.elsewhere = self.records  # a --records folder that is not STATE

    def test_a_note_in_state_stops_a_launch_with_any_records_folder(self) -> None:
        (self.state / run_original.BLOCKED).write_text("run 20261130_210657:\nthe owner's profile changed\n", encoding="utf-8")
        refusals, _ = run_original.stop_checks(self.elsewhere)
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
            code = run_original.main(["--check", "--records", str(self.elsewhere), "--exe", str(exe)])
        self.assertEqual(code, 1)
        self.assertIn(f"REFUSED {self.state / run_original.BLOCKED} exists", out.getvalue())

    def test_the_default_records_folder_is_state(self) -> None:
        seen = []
        with mock.patch.object(run_original, "checks", lambda exe, records, elevation, waiting=False: (seen.append(records), ([], []))[1]), \
                mock.patch.object(run_original, "elevated", lambda: True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_original.main(["--check"]), 0)
        self.assertEqual(seen, [self.state.resolve()])

    def test_a_note_in_the_records_folder_also_stops_it(self) -> None:
        (self.elsewhere / run_original.BLOCKED).write_text("a note\n", encoding="utf-8")
        refusals, _ = run_original.stop_checks(self.elsewhere)
        self.assertEqual([r.split(" exists")[0] for r in refusals], [str(self.elsewhere / run_original.BLOCKED)])
        self.assertEqual(run_original.stop_checks(self.state)[0], [], "with --records STATE only STATE is looked at")

    def test_the_last_look_in_state_is_compared_with_any_records_folder(self) -> None:
        run_original.write_look(self.state / run_original.LAST_LOOK, run_original.look(run_original.snapshot(self.own), "20261130_210657", "settled"))
        refusals, notes = run_original.stop_checks(self.elsewhere)
        self.assertEqual(refusals, [])
        self.assertTrue(any("as the last look saw it (settled, run 20261130_210657)" in n for n in notes), notes)
        self.rewrite(80)
        refusals, notes = run_original.stop_checks(self.elsewhere)
        self.assertEqual(refusals, [], "the owner's preferences changed: logged, not refused")
        said = [n for n in notes if n.startswith("the owner's " + os.path.join("scripts", "preferences.script.txt") + " changed")]
        self.assertEqual(len(said), 1, notes)
        self.assertIn(f"{run_original.NOT_KEPT} -> 13 bytes, modified ", said[0])
        self.assertIn(f"SHA-256 {run_original.file_sha256(self.prefs)}; accepted (the owner, 2026-12-01", said[0])
        self.assertTrue(any(n.endswith("(settled, run 20261130_210657) but for its preferences") for n in notes), notes)
        self.rewrite_other(80)
        refusals, _ = run_original.stop_checks(self.elsewhere)
        self.assertEqual(len(refusals), 1, refusals)
        self.assertIn("changed after the last look (settled, run 20261130_210657", refusals[0])
        self.assertIn("stand_in.txt", refusals[0])
        self.assertNotIn("preferences.script.txt", refusals[0])

    def test_a_change_is_noted_in_state(self) -> None:
        run_original.write_look(self.state / run_original.LAST_LOOK, run_original.look(run_original.snapshot(self.own), "20261130_210657", "after"))
        self.rewrite_other(80)
        self.assertEqual(len(run_original.note_profile_change(self.elsewhere, "20261201_090000", "pre-flight")), 1)
        self.assertTrue((self.state / run_original.BLOCKED).exists())
        self.assertFalse((self.elsewhere / run_original.BLOCKED).exists())
        self.assertFalse((self.elsewhere / run_original.LAST_LOOK).exists())
        self.assertEqual(run_original.last_look(self.elsewhere)["run"], "20261201_090000")

    def test_a_last_look_that_cannot_be_read_refuses(self) -> None:
        (self.state / run_original.LAST_LOOK).write_text("{not json", encoding="utf-8")
        refusals, _ = run_original.stop_checks(self.elsewhere)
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
        self.mode = r"\\.\DISPLAY1 3840x2160 240 Hz 32 bpp"  # the form run_log.desktop_modes gives (a stand-in reading)
        self.enterContext(mock.patch.object(run_original, "display_modes", lambda: self.mode))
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
        with mock.patch.object(run_original, "checks", lambda *a, **k: ([], [])), mock.patch("live_lock.acquire", return_value=slot), \
                mock.patch.object(run_original.Launch, "launch", lambda launch: at_launch.append(self.note()) or 0):
            self.assertEqual(self.launch.go(), 0)
        self.assertEqual(len(at_launch), 1)
        self.assertIn("NOT COMPLETE", at_launch[0])
        slot.release.assert_called_once()
        refusals, _ = run_original.stop_checks(self.records)
        self.assertEqual(len(refusals), 1, "a launcher that ends here leaves a stop")
        self.assertIn("NOT COMPLETE", refusals[0])

    def test_a_change_between_the_pre_flight_and_the_launch_s_first_look(self) -> None:
        """The owner's preferences changed since the last look are logged at the launch's first look; any other change
        there starts nothing and leaves the note."""
        self.keep("20261130_222304", "pre-flight")
        self.rewrite(80)
        self.rewrite_other(90)
        self.launch.write_note("the launch began")
        self.assertEqual(self.launch.launch(), 2)
        entry = self.launch.report["owner_preferences"]["before"]
        self.assertEqual((entry["since"], len(entry["changes"]), entry["then"]), ("last look", 1, run_original.NOT_KEPT))
        self.assertEqual(entry["now"]["sha256"], run_original.file_sha256(self.prefs))
        note = self.note()
        self.assertIn("the owner's profile changed after the last look, before the launch", note)
        self.assertNotIn("NOT COMPLETE", note)
        self.assertNotIn("preferences.script.txt", note.split("before the launch")[1])
        self.assertFalse((run_original.PROFILE_ROOT / run_original.RUN_PROFILE / "scripts").exists(), "nothing was seeded")

    def test_a_launch_waits_for_the_machine_and_gives_up_after_lock_wait(self) -> None:
        """A live.exe of another lane is waited for (the launch takes every slot), a Rome2.exe is refused; with
        --lock-wait the wait ends with exit 3 and no note."""
        with mock.patch.object(run_original, "running", lambda images=None: [(11, "live.exe"), (12, "Rome2.exe")]), \
                mock.patch.object(run_original, "image_of", lambda pid: ""):
            refusals, notes = run_original.runner_checks(waiting=True)
            self.assertEqual(len(refusals), 1)
            self.assertTrue(refusals[0].startswith("Rome2.exe pid 12 runs"), refusals)
            self.assertEqual(notes, ["live.exe pid 11 runs (path not readable): the launch waits until it has ended (it takes every live-run slot)"])
            refusals, notes = run_original.runner_checks(waiting=False)
            self.assertEqual((len(refusals), notes), (2, []))
        self.launch.lock_wait = 5
        asked = []

        def busy(what, timeout=None, **kw):
            asked.append(timeout)
            raise TimeoutError("no live-run slot free within 5 s")

        with mock.patch.object(run_original, "checks", lambda *a, **k: ([], [])), mock.patch("live_lock.acquire", busy):
            self.assertEqual(self.launch.go(), 3)
        self.assertEqual(asked, [5])
        self.assertIsNone(self.note(), "nothing started, no note")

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
            self.after(lambda: self.rewrite_other(5))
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

        def another(seconds):  # another file of the owner's written while the launcher waits
            self.rewrite_other(80)

        self.launch.game_end = time.monotonic()
        with mock.patch.object(run_original, "write_look", spy_look), mock.patch.object(run_original.time, "sleep", another):
            self.assertEqual(self.after(), 1)
        self.assertIn("changed after the first look after the run", seen["note"])
        note = self.note()
        self.assertNotIn("NOT COMPLETE", note)
        self.assertIn("changed after the first look after the run", note)
        self.assertEqual(self.report()["complete"], True)

    def test_the_owner_s_preferences_changed_in_the_run_are_logged_not_refused(self) -> None:
        """NVIDIA App's two writes of 2026-11-30, while the game runs and in the settle wait: no blocker, and each look's
        state of the file, its texts and the change are kept."""
        texts = [self.prefs.read_bytes()]

        def nvbackend(seconds):  # the second write, while the launcher waits for the second look
            self.prefs.write_bytes(b"x_res 1920;\r\n")
            later = time.time() + 160
            os.utime(self.prefs, (later, later))
            texts.append(self.prefs.read_bytes())

        self.launch.take_preferences("before")
        self.launch.game_end = time.monotonic()
        with mock.patch.object(run_original.time, "sleep", nvbackend):
            self.assertEqual(self.after(lambda: (self.rewrite(5), texts.append(self.prefs.read_bytes()))), 0)
        self.assertIsNone(self.note(), "no stop note")
        report = self.report()
        self.assertEqual(report["blockers"], [])
        found = report["owner_preferences"]
        self.assertEqual([(look, len(found[look]["changes"])) for look in ("after", "settled")], [("after", 1), ("settled", 1)])
        copies = self.launch.run / "owner_preferences"
        for look, text in zip(("before", "after", "settled"), texts):
            self.assertEqual((copies / f"{look}.preferences.script.txt").read_bytes(), text, look)
            self.assertEqual(self.launch.owner_states[look]["sha256"], run_original.hashlib.sha256(text).hexdigest(), look)
        self.assertEqual(found["after"]["then"]["sha256"], run_original.hashlib.sha256(texts[0]).hexdigest())
        self.assertIn("CHANGED (at the looks after, settled), accepted (the owner, 2026-12-01) and logged", report["owner_preferences_line"])
        self.assertEqual(run_original.last_look(self.records)["preferences"]["sha256"], run_original.hashlib.sha256(texts[2]).hexdigest())
        self.assertEqual(run_original.stop_checks(self.records)[0], [])

    def test_the_loading_screen_s_values_are_logged_not_refused(self) -> None:
        """The two writes of the replay launch 20261201_212129: no blocker and no note; each value's data before and after
        in launch.json, launch.txt, the conditions and each provenance of the run."""
        self.reg_before = {self.SHARED: {"last_game_version": "dword:00020004"}, QUOTES: dict(QUOTES_BEFORE)}
        self.reg_now = {self.SHARED: {"last_game_version": "dword:00020004"}, QUOTES: dict(QUOTES_AFTER)}
        self.assertEqual(self.watched(self.launch, "replay"), 0)
        self.assertIsNone(self.note(), "no stop note")
        report = self.report()
        self.assertEqual(report["blockers"], [])
        self.assertEqual(report["loading_screen_quotes"], {"key": QUOTES, "accepted": run_original.QUOTE_ANSWER,
                                                           "after the run": WRITES_OF_20261201_212129, "at the second look": []})
        self.assertEqual(len(report["registry_differences"]), 2)
        line = report["loading_screen_quotes_line"]
        self.assertIn("last_quote_was_advice dword:00000000 -> dword:00000001 (after the run); quote_index dword:0000000d -> dword:0000000e "
                      "(after the run); written by the loading screen's quote picker 0x10ca7c90, accepted (the owner, 2026-12-01 ~23:15", line)
        stamped = sorted((self.launch.run / "records").glob("original*provenance.json"))
        self.assertEqual(len(stamped), 6)
        for path in stamped:
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["loading_screen_quotes"], line, path.name)
        conditions = json.loads((self.records / f"conditions_{self.launch.stamp}.json").read_text(encoding="utf-8"))
        self.assertEqual((conditions["loading_screen_quotes"], conditions["blockers"]), (line, []))
        said = (self.launch.run / "launch.txt").read_text(encoding="utf-8")
        for entry in WRITES_OF_20261201_212129:
            self.assertIn(f"registry: {run_original.quote_line(entry)}", said)
        self.assertEqual(run_original.stop_checks(self.records)[0], [], "the next launch is not stopped")

    def test_a_run_with_no_registry_difference_says_so_in_its_provenances(self) -> None:
        self.assertEqual(self.watched(self.launch, "menu"), 0)
        for path in (self.launch.run / "records").glob("original*provenance.json"):
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["loading_screen_quotes"],
                             f"{QUOTES}: no value changed at the looks of run {self.launch.stamp}", path.name)

    def test_another_value_of_the_key_beside_them_is_refused(self) -> None:
        self.reg_before = {QUOTES: dict(QUOTES_BEFORE)}
        self.reg_now = {QUOTES: {**QUOTES_AFTER, "quote_source": "dword:00000001"}}
        self.launch.game_end = time.monotonic() - run_original.SETTLE_SECONDS - 1
        self.assertEqual(self.after(), 1)
        note = self.note()
        self.assertIn(f"the run changed a value the Steam install's game also reads: {QUOTES}: quote_source: (none) -> dword:00000001", note)
        self.assertNotIn("quote_index", note, "the accepted writes are logged, not noted")
        self.assertEqual(self.report()["loading_screen_quotes"]["after the run"], WRITES_OF_20261201_212129)

    def test_a_value_under_another_key_is_refused(self) -> None:
        """The same names in another game's key, and a value of a key the Steam install does not share: blockers."""
        warhammer = f"{KEY}\\Warhammer3\\Preferences\\LoadingScreenQuotes"
        self.reg_before = {QUOTES: dict(QUOTES_BEFORE), warhammer: {"quote_index": "dword:00000001"}, f"{KEY}\\Warhammer3": {}}
        self.reg_now = {QUOTES: dict(QUOTES_BEFORE), warhammer: {"quote_index": "dword:00000002"}, f"{KEY}\\Warhammer3": {"new": "dword:00000001"}}
        self.launch.game_end = time.monotonic() - run_original.SETTLE_SECONDS - 1
        self.assertEqual(self.after(), 1)
        note = self.note()
        self.assertIn(f"the run changed the registry: {warhammer}: quote_index: dword:00000001 -> dword:00000002", note)
        self.assertIn(f"the run changed the registry: {KEY}\\Warhammer3: new: (none) -> dword:00000001", note)
        self.assertEqual(self.report()["loading_screen_quotes"]["after the run"], [])
        self.assertEqual(len(run_original.stop_checks(self.records)[0]), 1, "the next launch is stopped")

    def test_deleted_keys_are_refused(self) -> None:
        self.reg_before = {self.SHARED: {"last_game_version": "dword:00020004"}, QUOTES: dict(QUOTES_BEFORE), f"{KEY}\\Warhammer3": {}}
        self.reg_now = {self.SHARED: {"last_game_version": "dword:00020004"}}
        self.launch.game_end = time.monotonic() - run_original.SETTLE_SECONDS - 1
        self.assertEqual(self.after(), 1)
        note = self.note()
        self.assertIn(f"the run changed a value the Steam install's game also reads: {QUOTES}: key removed", note)
        self.assertIn(f"the run changed the registry: {KEY}\\Warhammer3: key removed", note)
        self.assertEqual(self.report()["loading_screen_quotes"]["after the run"], [])

    def test_the_second_look_logs_the_loading_screen_s_values_and_refuses_the_rest(self) -> None:
        warhammer = f"{KEY}\\Warhammer3"
        self.reg_before = {QUOTES: dict(QUOTES_BEFORE), warhammer: {}}
        exports = {"reg_after.reg": dict(self.reg_before),
                   "reg_settled.reg": {QUOTES: {**QUOTES_BEFORE, "advice_Battle_index": "dword:00000007"}, warhammer: {"new": "dword:00000001"}}}
        self.launch.reg_export = lambda name: exports[name]
        self.launch.game_end = time.monotonic() - run_original.SETTLE_SECONDS - 1
        self.assertEqual(self.after(), 1)
        report = self.report()
        self.assertEqual(report["loading_screen_quotes"]["at the second look"],
                         [{"key": QUOTES, "value": "advice_Battle_index", "before": "dword:00000006", "after": "dword:00000007"}])
        self.assertEqual(report["blockers"], [f"after the first look, the registry changed: {warhammer}: new: (none) -> dword:00000001"])
        self.assertIn("advice_Battle_index dword:00000006 -> dword:00000007 (at the second look)", report["loading_screen_quotes_line"])

    def test_a_changed_display_mode_after_the_run_is_a_blocker(self) -> None:
        self.launch.display = run_original.DisplayWatch(lambda: self.mode, lambda *a: None)
        self.launch.game_end = time.monotonic() - run_original.SETTLE_SECONDS - 1
        self.assertEqual(self.after(lambda: setattr(self, "mode", r"\\.\DISPLAY1 2560x1440 240 Hz 32 bpp")), 1)
        self.assertEqual(self.report()["display_mode"]["after the run"], r"\\.\DISPLAY1 2560x1440 240 Hz 32 bpp")
        self.assertIn(r"the desktop's display mode after the run is \\.\DISPLAY1 2560x1440 240 Hz 32 bpp, not \\.\DISPLAY1 3840x2160 240 Hz 32 bpp",
                      self.note())

    def test_a_display_mode_change_while_the_game_runs_ends_it_at_once(self) -> None:
        self.launch.game_pid = 4242
        self.launch.write_note("the launch began")
        done = []
        with mock.patch.object(run_original.subprocess, "run", lambda argv, **kw: done.append(argv) or mock.Mock(stdout="ended", stderr="")):
            self.launch.display_changed(r"\\.\DISPLAY1 3840x2160 240 Hz 32 bpp", r"\\.\DISPLAY1 2560x1440 240 Hz 32 bpp", 1.25)
        self.assertEqual(done, [["taskkill", "/F", "/T", "/PID", "4242"]])
        note = self.note()
        self.assertIn("NOT COMPLETE: the launch began", note, "the note says the run is not complete")
        self.assertIn("the desktop's display mode changed during the run, 1.25 s after the start", note)
        self.assertEqual(len(self.launch.blockers), 1)

    PINNED = {"pid": 1, "image": {"path": r"X:\decompilation\Total War Rome II\Rome2.exe", "sha256": provenance.PINNED_EXE_SHA256},
              "dll": {"sha256": provenance.PINNED_DLL_SHA256}, "layer": ""}

    def watched(self, launch: run_original.Launch, tag: str) -> int:
        """Launch.after() with stand-in watchers that write their records and provenances where they are told, as
        watch_rungs.write_watched and vfs_log do; the monitor's records are written into launch.out first, as
        collect_monitor leaves them."""
        def write_watched(folder, exe, program, kinds):
            for kind, lines in kinds.items():
                (folder / f"original_{kind}.txt").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8", newline="\n")
            return provenance.write(folder, "original", "rungs_provenance", [self.PINNED], list(kinds), stamp="t")[:1]

        def vfs_log(exe, profile, folder, game_folder, image):
            for kind in ("mods.log", "gfx.log"):
                (folder / f"original_{kind}.txt").write_text(f"{tag} {kind}\n", encoding="utf-8", newline="\n")
            provenance.write(folder, "original", "profile_provenance", [self.PINNED], ["mods.log", "gfx.log"], stamp="t")
            return 0

        watchers = mock.Mock(write_watched=write_watched, vfs_log=vfs_log)
        launch.reg_export = lambda name: self.reg_now
        launch.wall0, launch.game_end = time.time(), time.monotonic() - run_original.SETTLE_SECONDS - 1
        launch.out.mkdir(parents=True, exist_ok=True)
        (launch.out / "original.txt").write_text(f"1 {tag} Direct3D\n", encoding="utf-8", newline="\n")
        (launch.out / "original_files.txt").write_text(f"1 data\\{tag}.pack\n", encoding="utf-8", newline="\n")
        provenance.write(launch.out, "original", "provenance", [self.PINNED], ["d3d", "files"], stamp="t")
        (run_original.PROFILE_ROOT / run_original.RUN_PROFILE / "logs").mkdir(parents=True, exist_ok=True)  # the game's -sptest profile
        own_before, game_before = run_original.snapshot(self.own), run_original.snapshot(self.exe.parent)
        launch.write_note("the launch began")
        return launch.after(mock.Mock(returncode=0), "ended after WM_CLOSE", {"result": ([f"1 {tag} window"], [f"{tag} message"], 0)}, None,
                            self.reg_before, own_before, game_before, watchers)

    def reference_launch(self) -> run_original.Launch:
        """menu --reference: its records are the records folder's top level."""
        launch = run_original.Launch(self.exe, self.records, None, 600, 30, 90, 900, reference=True)
        launch.run.mkdir(parents=True, exist_ok=True)
        launch.reg_export = lambda name: self.reg_now
        return launch

    def test_a_replay_launch_leaves_the_menu_reference_as_it_was(self) -> None:
        """The reviewer's case: menu runs, then a battle or replay launch; the records folder's top level must still be
        the menu run's afterwards, and the replay's records must say what launch they are of."""
        self.assertEqual(self.watched(self.reference_launch(), "menu"), 0)
        top = {p.name: p.read_bytes() for p in self.records.iterdir() if p.is_file() and p.name.startswith("original")}
        self.assertIn("original_log.txt", top)
        self.assertIsNone(provenance.original_refusal(self.records, "log"))
        time.sleep(1.1)  # another stamp, so another run folder
        lines = run_original.battle_ticks.switches(3, True)
        replay_file = self.records.parent / "pydna_I.replay"
        replay_file.write_bytes(b"a stand-in replay")
        replay = run_original.Launch(self.exe, self.records, None, 600, 30, 90, 900, mode="replay", lines=lines, replay=replay_file, ticks=3)
        replay.run.mkdir(parents=True)
        self.assertEqual(self.watched(replay, "replay"), 0)
        self.assertEqual({p.name: p.read_bytes() for p in self.records.iterdir() if p.is_file() and p.name.startswith("original")}, top,
                         "a replay launch writes nothing into the records folder's top level")
        self.assertIsNone(provenance.original_refusal(self.records, "log"), "the menu reference is still compared")
        out = replay.run / "records"
        self.assertEqual((out / "original_log.txt").read_text(encoding="utf-8"), "replay message\n")
        for kind in provenance.RECORD:
            self.assertTrue((out / provenance.RECORD[kind].format(role="original")).is_file(), kind)
            self.assertEqual(provenance.original_refusal(out, kind),
                             f"not compared: {provenance.sidecar('original', kind)} says the original record is of a replay launch (run "
                             f"{replay.stamp}; arguments -sptest; switches {'; '.join(lines)}), not of a launch to the main menu, which the "
                             "rungs compare", kind)
        stamped = sorted(p.name for p in out.glob("original*provenance.json"))
        self.assertEqual(len(stamped), 6, "each provenance and its dated copy")
        for name in stamped:
            block = json.loads((out / name).read_text(encoding="utf-8"))[provenance.LAUNCH]
            self.assertEqual((block["mode"], block["run"], block["switches"], block["replay_sha256"]),
                             ("replay", replay.stamp, lines, run_original.file_sha256(replay_file)), name)
        report = json.loads((replay.run / "launch.json").read_text(encoding="utf-8"))
        conditions = f"conditions_{replay.stamp}.json"
        self.assertTrue(report["records_written"] and all(k.startswith(f"runs/{replay.stamp}/records/") for k in report["records_written"]
                                                          if k != conditions), report["records_written"])
        self.assertIn(conditions, report["records_written"], "the run's conditions, beside the records it names")
        self.assertEqual(report["provenances_with_the_launch"], stamped)

    def test_a_menu_run_s_provenances_say_the_launch(self) -> None:
        earlier = self.records / "original_20261130_210753_provenance.json"
        earlier.write_text('{"processes": []}\n', encoding="utf-8")
        os.utime(earlier, (time.time() - 600, time.time() - 600))
        launch = self.reference_launch()
        self.assertEqual(self.watched(launch, "menu"), 0)
        self.assertEqual(earlier.read_text(encoding="utf-8"), '{"processes": []}\n', "an earlier run's provenance is not this run's")
        for folder in (self.records, launch.run / "records"):
            for name in ("original_provenance.json", "original_rungs_provenance.json", "original_profile_provenance.json"):
                body = json.loads((folder / name).read_text(encoding="utf-8"))
                block = body[provenance.LAUNCH]
                self.assertEqual((block["mode"], block["run"], block["arguments"], block["switches"], block["replay_sha256"], block["preferences"]),
                                 ("menu", launch.stamp, ["-sptest"], [], None, ["gfx_fullscreen false"]), folder / name)
                self.assertTrue(body["owner_preferences"].startswith("the owner's " + os.path.join("scripts", "preferences.script.txt")),
                                folder / name)
                self.assertIn("; unchanged; texts in ", body["owner_preferences"])
        for kind in provenance.RECORD:
            self.assertIsNone(provenance.original_refusal(self.records, kind), kind)

    def test_a_menu_run_s_records_stay_in_its_folder_unless_it_is_the_reference(self) -> None:
        """The records folder's top level is the rungs' reference: a launch to the menu without --reference leaves it."""
        (self.records / "original_log.txt").write_text("the reference's\n", encoding="utf-8")
        self.assertEqual(self.watched(self.launch, "menu"), 0)
        self.assertEqual((self.records / "original_log.txt").read_text(encoding="utf-8"), "the reference's\n")
        self.assertEqual((self.launch.run / "records" / "original_log.txt").read_text(encoding="utf-8"), "menu message\n")
        self.assertIsNone(provenance.original_refusal(self.launch.run / "records", "log"), "a menu launch's own records can be compared")
        conditions = json.loads((self.records / f"conditions_{self.launch.stamp}.json").read_text(encoding="utf-8"))
        self.assertEqual((conditions["records"], conditions["reference"], conditions["command_line"]),
                         (str(self.launch.run / "records"), False, subprocess.list2cmdline([str(self.exe), "-sptest"])))
        self.assertEqual(conditions["preferences_written"]["lines"], ["gfx_fullscreen false"])
        self.assertEqual(conditions["swap_chain"]["lines"], [], "the stand-in Direct3D record has no swap chain line")

    def test_a_note_another_hand_changed_stays(self) -> None:
        self.launch.write_note("the launch began")
        with open(run_original.STATE / run_original.BLOCKED, "a", encoding="utf-8", newline="\n") as note:
            note.write("the owner: keep this\n")
        self.launch.take_note_away("the looks after the run found nothing")
        self.assertIn("the owner: keep this", self.note())


class BattleModeTests(StandInProfile):
    """replay and battle: the profile the game is started on, the end after the last tick log, the tick logs collected
    with their provenance, each run's records and the manifest (stand-ins: nothing is started)."""

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        root = self.records.parent
        self.exe = root / "game" / "Rome2.exe"
        self.exe.parent.mkdir()
        self.exe.write_bytes(b"MZ a stand-in")
        self.replay = root / "pydna_I.replay"
        self.replay.write_bytes(b"a stand-in replay")
        self.autotest = run_original.PROFILE_ROOT / run_original.RUN_PROFILE

    def launch(self, **kw) -> run_original.Launch:
        launch = run_original.Launch(self.exe, self.records, None, 600, 30, 90, 900, mode="replay", lines=run_original.battle_ticks.switches(3, True),
                                     replay=self.replay, ticks=3, **kw)
        launch.run.mkdir(parents=True, exist_ok=True)  # two launches in one second have one stamp
        return launch

    def test_the_profile_is_a_lifted_run_s(self) -> None:
        lines = run_original.battle_ticks.switches(388, replay=True)
        run_original.seed_profile(self.autotest, lines, self.replay)
        self.assertEqual((self.autotest / "scripts" / "user.script.txt").read_bytes(),
                         b"constant_random_seed true;\r\nDUMP_TICKLOGS 388;\r\nforce_exit_after_battle true;\r\ngame_startup_mode replay det_input;\r\n")
        self.assertEqual((self.autotest / "replays" / "det_input.replay").read_bytes(), self.replay.read_bytes())
        self.assertEqual(sorted(p.relative_to(self.autotest).as_posix() for p in self.autotest.rglob("*") if p.is_file()),
                         ["replays/det_input.replay", "scripts/user.script.txt"], "no preferences.script.txt at the start")
        with self.assertRaises(FileExistsError):
            run_original.seed_profile(self.autotest, lines, None)

    def test_the_last_tick_log(self) -> None:
        self.assertEqual(run_original.last_tick(388, True), "sync_logger_tick_387_replay.txt")
        self.assertEqual(run_original.last_tick(200, False), "sync_logger_tick_199.txt")

    def test_a_replay_needs_its_ticks_and_its_file(self) -> None:
        for argv in (["replay", "--ticks", "388"], ["replay", "--replay", str(self.replay)], ["battle"],
                     ["replay", "--replay", str(self.replay.with_name("absent.replay")), "--ticks", "388"]):
            with self.assertRaises(SystemExit, msg=argv), contextlib.redirect_stderr(io.StringIO()):
                run_original.main(argv + ["--records", str(self.records)])

    def test_the_game_is_ended_after_the_last_tick_log(self) -> None:
        launch = self.launch(after_ticks_seconds=0)
        (self.autotest / "logs").mkdir(parents=True)
        (self.autotest / "logs" / "sync_logger_tick_2_replay.txt").write_bytes(b"log tick 2\r\n")
        ended = []
        proc = mock.Mock(pid=4242)
        proc.poll.return_value = None
        launch.t0 = time.monotonic()
        with mock.patch.object(run_original, "windows_of", lambda pids: []), mock.patch.object(run_original.Launch, "children", lambda s, pid: None), \
                mock.patch.object(run_original.Launch, "end", lambda s, p, why, close=True: ended.append(why) or "ended"):
            self.assertEqual(launch.wait_menu(proc), "ended")
        self.assertEqual(ended, ["0 s after sync_logger_tick_2_replay.txt"])
        launch = self.launch()
        launch.max_seconds, launch.t0 = 0, time.monotonic()
        (self.autotest / "logs" / "sync_logger_tick_2_replay.txt").unlink()
        with mock.patch.object(run_original, "windows_of", lambda pids: []), mock.patch.object(run_original.Launch, "children", lambda s, pid: None), \
                mock.patch.object(run_original.Launch, "end", lambda s, p, why, close=True: ended.append(why) or "ended"):
            launch.wait_menu(proc)
        self.assertEqual(ended[-1], "--max-seconds 0 without the last tick log")

    def test_the_tick_logs_are_collected_with_their_provenance(self) -> None:
        launch = self.launch()
        launch.game_pid = 4242
        (self.autotest / "logs").mkdir(parents=True)
        for name in ("sync_logger_tick_0_replay.txt", "sync_logger_tick_1_replay.txt", "sync_logger_tick_2_replay.txt", "replay_desync.txt",
                     "mods.log.txt"):
            (self.autotest / "logs" / name).write_bytes(name.encode())
        launch.collect_ticks("ended after WM_CLOSE")
        ticks = launch.run / "ticks"
        self.assertEqual(sorted(p.name for p in ticks.iterdir()), ["replay_desync.txt", "sync_logger_tick_0_replay.txt", "sync_logger_tick_1_replay.txt",
                                                                    "sync_logger_tick_2_replay.txt", "ticks_provenance.json"])
        found = run_original.battle_ticks.read_tick_provenance(ticks)
        self.assertEqual((found["role"], found["game_arguments"], found["preferences_at_start"], found["switches"]),
                         ("original", ["-sptest"], "none", run_original.battle_ticks.switches(3, True)))
        self.assertEqual(found["processes"][0]["image"]["sha256"], run_original.file_sha256(self.exe))
        self.assertEqual(len(found["records"]), 4)
        self.assertEqual(launch.report["ticks"]["logs"], 4)
        self.assertTrue(launch.report["ticks"]["desync"] and launch.report["ticks"]["last_written"])
        self.assertIsNone(run_original.battle_ticks.unvouched(ticks, found))

    def test_the_watchers_folder(self) -> None:
        """The records folder's top level for menu --reference only; every other launch's own folder."""
        menu = run_original.Launch(self.exe, self.records, None, 600, 30, 90, 900, reference=True)
        replay = self.launch()
        self.assertEqual(menu.out, self.records)
        self.assertEqual(run_original.Launch(self.exe, self.records, None, 600, 30, 90, 900).out, menu.run / "records")
        self.assertEqual(replay.out, replay.run / "records")
        with self.assertRaises(ValueError):
            self.launch(reference=True)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            run_original.main(["battle", "--ticks", "3", "--reference", "--records", str(self.records)])
        self.assertEqual(menu.monitor_command("wait")[-3:], ["wait", "--out", str(self.records)])
        self.assertEqual(replay.monitor_command("collect", "--no-rearm")[-4:], ["collect", "--no-rearm", "--out", str(replay.run / "records")])
        self.assertEqual(replay.report["records_folder"], str(replay.run / "records"))

    def test_a_menu_run_s_records_are_copied(self) -> None:
        launch = run_original.Launch(self.exe, self.records, None, 600, 30, 90, 900, reference=True)
        launch.run.mkdir(parents=True, exist_ok=True)
        launch.wall0 = time.time()
        for name in ("original.txt", "original_log.txt", "original_rungs_provenance.json", "lifted.txt"):
            (self.records / name).write_text(name, encoding="utf-8")
        old = self.records / "original_files.txt"
        old.write_text("an earlier run's", encoding="utf-8")
        os.utime(old, (launch.wall0 - 60, launch.wall0 - 60))
        launch.copy_records()
        self.assertEqual(sorted(p.name for p in (launch.run / "records").iterdir()), ["original.txt", "original_log.txt", "original_rungs_provenance.json"])

    def test_a_replay_launch_copies_nothing_from_the_records_folder(self) -> None:
        launch = self.launch()
        launch.wall0 = time.time()
        (self.records / "original_log.txt").write_text("written in the replay's time by another hand", encoding="utf-8")
        launch.out.mkdir()
        (launch.out / "original_log.txt").write_text("the replay's", encoding="utf-8")
        launch.copy_records()
        self.assertEqual(sorted(p.name for p in launch.out.iterdir()), ["original_log.txt"])
        self.assertEqual((launch.out / "original_log.txt").read_text(encoding="utf-8"), "the replay's")
        self.assertEqual(launch.report["records_copied"], [])

    def test_the_manifest(self) -> None:
        build = {"exe_sha256": "1" * 64, "dll_sha256": "2" * 64}
        menu, replay = self.records / "runs" / "20261201_090000", self.records / "runs" / "20261201_091000"
        (replay / "records").mkdir(parents=True)
        menu.mkdir()
        (menu / "launch.json").write_text(json.dumps({"mode": "menu", "arguments": ["-sptest"], "switches": [], "replay_sha256": None, "build": build,
                                                      "records_written": {"original_log.txt": 5}}), encoding="utf-8")
        (replay / "launch.json").write_text(json.dumps({"mode": "replay", "arguments": ["-sptest"], "switches": ["DUMP_TICKLOGS 3"], "replay_sha256": "ab" * 32,
                                                        "build": build, "records_written": {"runs/20261201_091000/records/original_log.txt": 3}}),
                                            encoding="utf-8")
        (self.records / "original_log.txt").write_bytes(b"12345")
        (replay / "records" / "original_log.txt").write_bytes(b"123")
        (self.records / "loose.txt").write_bytes(b"x")
        path = run_original.write_manifest(self.records)
        rows = {r.split("\t")[0]: r.split("\t") for r in path.read_text(encoding="utf-8").splitlines()[1:]}
        self.assertEqual(rows["original_log.txt"][1:4], ["5", "5994471abb01112afcc18159f6cc74b4f511b99806da59b3caf5a9c173cacfc5", "20261201_090000"])
        self.assertEqual(rows["original_log.txt"][4:], ["Rome2.exe 1111111111111111, empire.retail.dll 2222222222222222", "menu, arguments -sptest"])
        self.assertEqual(rows["runs/20261201_091000/records/original_log.txt"][3:],
                         ["20261201_091000", "Rome2.exe 1111111111111111, empire.retail.dll 2222222222222222",
                          f"replay, arguments -sptest, switches DUMP_TICKLOGS 3, replay sha256 {'ab' * 32}"])
        self.assertEqual(rows["runs/20261201_090000/launch.json"][3], "20261201_090000")
        self.assertEqual(rows["loose.txt"][3:], ["", "", ""])
        self.assertNotIn(run_original.MANIFEST, rows)


def image_bytes(path: Path, va: int, size: int) -> bytes:
    """`size` bytes of a PE file at a virtual address, through its section table (standard library only)."""
    raw = path.read_bytes()
    pe = int.from_bytes(raw[0x3C:0x40], "little")
    count, optional = int.from_bytes(raw[pe + 6:pe + 8], "little"), int.from_bytes(raw[pe + 20:pe + 22], "little")
    base = int.from_bytes(raw[pe + 52:pe + 56], "little")
    for i in range(count):
        at = pe + 24 + optional + 40 * i
        rva, length, offset = (int.from_bytes(raw[at + k:at + k + 4], "little") for k in (12, 16, 20))
        if rva <= va - base < rva + length:
            return raw[offset + va - base - rva:offset + va - base - rva + size]
    raise ValueError(f"{va:#x} is in no section of {path}")


def import_name(path: Path, slot: int) -> str:
    """The DLL and function an import address slot of a PE file is bound to, through its import directory."""
    raw = path.read_bytes()
    pe = int.from_bytes(raw[0x3C:0x40], "little")
    base = int.from_bytes(raw[pe + 52:pe + 56], "little")
    directory = int.from_bytes(raw[pe + 24 + 104:pe + 24 + 108], "little")
    word = lambda va: int.from_bytes(image_bytes(path, va, 4), "little")  # noqa: E731
    text = lambda va: image_bytes(path, va, 128).split(b"\0")[0].decode("ascii")  # noqa: E731
    for entry in range(0, 1 << 16, 20):
        names, dll, thunks = word(base + directory + entry), word(base + directory + entry + 12), word(base + directory + entry + 16)
        if not thunks:
            break
        for k in range(0, 1 << 16, 4):
            thunk = word(base + (names or thunks) + k)
            if not thunk:
                break
            if base + thunks + k == slot:
                return f"{text(base + dll)} {text(base + thunk + 2)}"
    raise ValueError(f"{slot:#x} is no import slot of {path}")


class WindowedTests(StandInProfile):
    """The run profile's preferences.script.txt that keeps the game windowed, its reading back, and the image bytes
    the module text cites for it."""

    def setUp(self) -> None:
        super().setUp()
        self.run_profile = run_original.PROFILE_ROOT / run_original.RUN_PROFILE

    def test_the_preferences_written_and_read_back(self) -> None:
        written = run_original.seed_preferences(self.run_profile)
        self.assertEqual(written, b"gfx_fullscreen false;\r\n")
        self.assertEqual((self.run_profile / "scripts" / "preferences.script.txt").read_bytes(), written)
        self.assertIsNone(run_original.windowed_refusal(self.run_profile, written))
        self.assertEqual(self.prefs.read_bytes(), b"x_res 2560;\r\n", "the owner's file is not touched")

    def test_windowed_mode_not_established_is_refused(self) -> None:
        written = run_original.seed_preferences(self.run_profile)
        path = self.run_profile / "scripts" / "preferences.script.txt"
        for text, said in ((b"gfx_fullscreen true;\r\n", "not what was written"), (b"", "not what was written")):
            path.write_bytes(text)
            self.assertIn(said, run_original.windowed_refusal(self.run_profile, written))
        for text in (b"gfx_fullscreen true;\r\n", b"gfx_fullscreen false;\r\ngfx_fullscreen false;\r\n", b"x_res 2560;\r\n"):
            path.write_bytes(text)
            self.assertIn("not false once", run_original.windowed_refusal(self.run_profile, text), text)
        path.unlink()
        self.assertIn("could not be read back", run_original.windowed_refusal(self.run_profile, written))
        with self.assertRaises(ValueError):
            run_original.seed_preferences(self.own)

    def test_the_game_s_own_lines_are_read(self) -> None:
        """Lines as the game wrote them at the exit of run 20261130_210657 (runs/20261130_210657/profile/scripts/
        preferences.script.txt, lines 4 and 12)."""
        text = ("x_res 2560; # x_res <int32>, Fixed window width #\r\n"
                "gfx_fullscreen true; # gfx_fullscreen <bool>, Run the application in fullscreen or not #\r\n")
        self.assertEqual(run_original.preference_values(text), {"x_res": ["2560"], "gfx_fullscreen": ["true"]})

    @unittest.skipUnless(run_original.EXE.with_name("empire.retail.dll").is_file(), "the pinned game folder is not on this machine")
    def test_the_image_bytes_the_module_text_cites(self) -> None:
        dll = run_original.EXE.with_name("empire.retail.dll")
        self.assertEqual(image_bytes(dll, 0x11739E18, 15), b"gfx_fullscreen\0", "the preference's name")
        self.assertEqual(image_bytes(dll, 0x100072C8, 11), bytes.fromhex("cc" * 8 + "83ec20"),
                         "int3 padding, then sub esp, 0x20: the static initializer's entry 0x100072d0")
        self.assertEqual(image_bytes(dll, 0x100072F2, 5), bytes.fromhex("c644241b01"), "mov byte ptr [esp+0x1b], 1: the default true")
        self.assertEqual(image_bytes(dll, 0x100072F8, 5), bytes.fromhex("68189e7311"), "push 0x11739e18: its registration")
        self.assertEqual(image_bytes(dll, 0x100E96A5, 2), bytes.fromhex("6a46"), "push 0x46: the start-up handler's read")
        self.assertEqual(image_bytes(dll, 0x100E96AF, 3), bytes.fromhex("ff501c"), "call [eax+0x1c]: the bool's address")
        self.assertEqual(image_bytes(dll, 0x100E96C0, 2), bytes.fromhex("8a18"), "mov bl, [eax]: the value")
        self.assertEqual(image_bytes(dll, 0x100E9778, 2), bytes.fromhex("6a47"), "push 0x47: gfx_first_run, read after")
        self.assertEqual(image_bytes(dll, 0x11739E5C, 14), b"gfx_first_run\0")
        self.assertEqual(run_original.WINDOWED, ("gfx_fullscreen false",))

    @unittest.skipUnless(run_original.EXE.with_name("empire.retail.dll").is_file(), "the pinned game folder is not on this machine")
    def test_the_loading_screen_s_registry_writes_the_module_text_cites(self) -> None:
        """0x10ca7c90, the loading screen's quote picker: the key, the two value names, the read of OVERRIDE_QUOTE_SOURCE
        and the jump past the registry block when it is 0 to 2, and the write-back through 0x1011e620."""
        dll = run_original.EXE.with_name("empire.retail.dll")
        key = 'Software\\The Creative Assembly\\"Rome2"\\Preferences\\LoadingScreenQuotes\0'.encode("utf-16-le")
        self.assertEqual(image_bytes(dll, 0x117E1108, len(key)), key)
        self.assertEqual(image_bytes(dll, 0x117E1198, 44), "last_quote_was_advice\0".encode("utf-16-le"))
        self.assertEqual(image_bytes(dll, 0x117E11C4, 24), "quote_index\0".encode("utf-16-le"))
        self.assertEqual(image_bytes(dll, 0x10CA7C93, 5), bytes.fromhex("a13847f811"), "mov eax, [0x11f84738]")
        self.assertEqual(image_bytes(dll, 0x10CA7CAE, 13), bytes.fromhex("85c0" "7809" "83f802" "0f868c010000"),
                         "test eax, eax; js; cmp eax, 2; jbe 0x10ca7e47: past the registry block")
        self.assertEqual(image_bytes(dll, 0x10CA7CBC, 5), bytes.fromhex("6808117e11"), "push 0x117e1108: the key")
        for at in (0x10CA7CE9, 0x10CA7D1D):
            self.assertEqual(image_bytes(dll, at, 5), bytes.fromhex("6898117e11"), "push 0x117e1198: last_quote_was_advice")
        self.assertEqual(image_bytes(dll, 0x10CA7D34, 5), bytes.fromhex("e8e76847ff"), "call 0x1011e620: the write-back")
        self.assertEqual(image_bytes(dll, 0x10CA7D4B, 5), bytes.fromhex("68c4117e11"), "push 0x117e11c4: quote_index")
        self.assertEqual(image_bytes(dll, 0x117DBFB0, 22), b"OVERRIDE_QUOTE_SOURCE\0")
        self.assertEqual(image_bytes(dll, 0x1008D48B, 5), bytes.fromhex("68b0bf7d11"), "push 0x117dbfb0: its registration")
        self.assertEqual(image_bytes(dll, 0x1008D4B5, 10), bytes.fromhex("c7053847f811ffffffff"), "mov [0x11f84738], -1: its default")

    @unittest.skipUnless(run_original.EXE.with_name("empire.retail.dll").is_file(), "the pinned game folder is not on this machine")
    def test_the_names_the_loading_screen_writes_are_the_image_s(self) -> None:
        """QUOTE_KEY and QUOTE_VALUES (the module text, THE LOADING SCREEN'S VALUES): the key under HKEY_CURRENT_USER,
        REG_DWORD writes, and the advice names built from "advice_", the game-type table 0x11970cf4 and "_index"."""
        dll = run_original.EXE.with_name("empire.retail.dll")
        self.assertEqual(image_bytes(dll, 0x100F129A, 5), bytes.fromhex("6801000080"), "push 0x80000001: HKEY_CURRENT_USER")
        self.assertEqual(image_bytes(dll, 0x100F128C, 5), bytes.fromhex("683f000f00"), "push KEY_ALL_ACCESS")
        self.assertEqual(image_bytes(dll, 0x100F129F, 6), bytes.fromhex("ff150cf07211"), "call [0x1172f00c]")
        self.assertEqual(import_name(dll, 0x1172F00C), "ADVAPI32.dll RegCreateKeyExW")
        self.assertEqual(import_name(dll, 0x1172F018), "ADVAPI32.dll RegSetValueExW")
        # 0x1011e5a0 and 0x1011e620: push 4 (cbData), push ecx/edx (&data), push 4 (REG_DWORD), push 0, ..., then the call
        # through the import slot 0x1172f018, ADVAPI32's RegSetValueExW.
        for pushes, call in ((0x1011E5C4, 0x1011E5D0), (0x1011E628, 0x1011E634)):
            self.assertEqual(image_bytes(dll, pushes, 7), bytes.fromhex("6a04" + ("51" if pushes == 0x1011E5C4 else "52") + "6a046a00"), hex(pushes))
            self.assertEqual(image_bytes(dll, call, 6), bytes.fromhex("ff1518f07211"), hex(call))
        self.assertEqual(image_bytes(dll, 0x10CA7D90, 5), bytes.fromhex("e88b6847ff"), "call 0x1011e620: quote_index + 1")
        self.assertEqual(image_bytes(dll, 0x10CA7DAC, 7), bytes.fromhex("8b34adf40c9711"), "mov esi, [ebp*4+0x11970cf4]: the type's name")
        self.assertEqual(image_bytes(dll, 0x10CA7DB7, 5), bytes.fromhex("68e4117e11"), "push 0x117e11e4")
        self.assertEqual(image_bytes(dll, 0x10CA7DC1, 5), bytes.fromhex("68dc117e11"), "push 0x117e11dc")
        self.assertEqual(image_bytes(dll, 0x117E11E4, 8), b"advice_\0")
        self.assertEqual(image_bytes(dll, 0x117E11DC, 7), b"_index\0")
        self.assertEqual(image_bytes(dll, 0x10CA7E39, 5), bytes.fromhex("e8626747ff"), "call 0x1011e5a0: advice_<type>_index + 1")
        names = []
        for i in range(6):
            at = int.from_bytes(image_bytes(dll, 0x11970CF4 + 4 * i, 4), "little")
            names.append(image_bytes(dll, at, 64).split(b"\0")[0].decode("ascii"))
        self.assertEqual(names, [*run_original.GAME_TYPES, "EOL_NUM_GAME_TYPES"], "the table's names, then its end of list")
        self.assertEqual(run_original.QUOTE_VALUES, ("last_quote_was_advice", "quote_index", *(f"advice_{n}_index" for n in names[:5])))
        self.assertEqual(run_original.QUOTE_KEY,
                         KEY + "\\" + image_bytes(dll, 0x117E1108, 140).decode("utf-16-le").split("\0")[0].removeprefix("Software\\The Creative Assembly\\"))


class DisplayTests(unittest.TestCase):
    """The display watch and the conditions read from a run's records."""

    def test_a_change_is_handed_on_once_at_once(self) -> None:
        readings = iter(["A", "A", "B", "A", "B"])
        changes = []
        fronts = iter(["the game's window class=ROME 2"] * 2 + ["another program's window (pid 7)"] * 3)
        watch = run_original.DisplayWatch(lambda: next(readings), lambda *a: changes.append(a), lambda: next(fronts), interval=0.01)
        self.assertEqual(watch.first, "A")
        for _ in range(4):
            watch.look()
        self.assertEqual(watch.readings, 5)
        self.assertEqual([(first, now) for first, now, _ in changes], [("A", "B")], "once")
        self.assertEqual([who for _, who in watch.foregrounds], ["the game's window class=ROME 2", "another program's window (pid 7)"])

    def test_the_thread_reads_until_stopped(self) -> None:
        count = [0]

        def read() -> str:
            count[0] += 1
            return "A"

        watch = run_original.DisplayWatch(read, lambda *a: None, interval=0.01)
        watch.start()
        time.sleep(0.2)
        watch.stop()
        self.assertFalse(watch.thread.is_alive())
        self.assertGreater(watch.readings, 2)
        self.assertEqual(watch.readings, count[0])
        self.assertIsNone(watch.changed)

    def test_an_unreadable_mode_is_refused(self) -> None:
        self.assertTrue(run_original.display_unreadable("no display attached to the desktop"))
        self.assertTrue(run_original.display_unreadable(r"\\.\DISPLAY1 mode not readable"))
        self.assertFalse(run_original.display_unreadable(r"\\.\DISPLAY1 3840x2160 240 Hz 32 bpp; \\.\DISPLAY2 1920x1080 60 Hz 32 bpp"))

    def test_the_conditions_of_run_20261130_210657(self) -> None:
        """Lines of that run's records (X:\\Sandbox\\aeterna-k\\records\\runs\\20261130_210657\\records): its window record
        and the swap chain's lines of its Direct3D record, shortened where marked."""
        windows = ["1 class=ROME 2 classstyle=0x0000000b style=0x94000000 exstyle=0x00000000 pos=0,0 window=3840x2160 client=3840x2160 "
                   "dpiawareness=0 dpi=96 visible=1 iconic=0 title=Total War: ROME 2",
                   "2 class=MSCTFIME UI classstyle=0x00014000 style=0x8c000000 exstyle=0x00000000 pos=0,0 window=0x0 client=0x0 "
                   "dpiawareness=0 dpi=96 visible=0 iconic=0 title=MSCTFIME UI", "1 gone", "2 gone"]
        found = run_original.window_conditions(windows)
        self.assertEqual(len(found), 1, "the IME's window of no size is left out")
        self.assertEqual((found[0]["popup"], found[0]["caption"], found[0]["client"], found[0]["dpiawareness"], found[0]["dpi"]),
                         (True, False, "3840x2160", "0", "96"))
        d3d = ["1 create SwapChain(pIDXGISwapChain=* Width=2560 Height=1440 Usage=32 OutputWindow=* Windowed=true SwapEffect=0 Flags=2)",  # shortened
               "1 IDXGIFactory::CreateSwapChain(pDevice=* pDesc={Width=2560 Height=1440 RefreshNumerator=0 RefreshDenominator=0 Format=28 "
               "ScanlineOrdering=0 Scaling=0 SampleCount=1 SampleQuality=0 BufferUsage=32 BufferCount=2 Windowed=0 SwapEffect=0 Flags=2} "
               "ppSwapChain=0) = 87a0001",
               "1 IDXGISwapChain::SetFullscreenState(bFullscreen=1 pTarget=*) = 887a0022",
               "1 IDXGISwapChain::Present(SyncInterval=0 dwFlags=0) = 0",
               "1 IDXGISwapChain::SetFullscreenState(bFullscreen=0 pTarget=0) = 0"]
        swap = run_original.swap_chain_conditions(d3d)
        self.assertEqual((swap["windowed_asked"], swap["windowed_made"], swap["windowed"]), (["0"], ["true"], False))
        self.assertEqual(swap["set_fullscreen_true"], [d3d[2]])
        self.assertEqual(swap["lines_total"], 4, "Present is not a swap chain line kept")
        asked_windowed = [line.replace("Windowed=0", "Windowed=1") for line in d3d if "bFullscreen=1" not in line]
        self.assertTrue(run_original.swap_chain_conditions(asked_windowed)["windowed"])


class TickPreferencesTests(StandInProfile):
    def test_a_battle_launch_s_ticks_say_the_preferences_it_started_on(self) -> None:
        exe = self.records.parent / "game" / "Rome2.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"MZ a stand-in")
        launch = run_original.Launch(exe, self.records, None, 600, 30, 90, 900, mode="battle", lines=run_original.battle_ticks.switches(3, False),
                                     ticks=3)
        launch.run.mkdir(parents=True)
        (run_original.PROFILE_ROOT / run_original.RUN_PROFILE / "logs").mkdir(parents=True)
        launch.report["run_profile_at_start"] = {"scripts": -1}
        with contextlib.redirect_stdout(io.StringIO()):
            launch.collect_ticks("ended")
        found = run_original.battle_ticks.read_tick_provenance(launch.run / "ticks")
        self.assertEqual(found["preferences_at_start"],
                         f"sha256 {run_original.hashlib.sha256(b'gfx_fullscreen false;' + bytes([13, 10])).hexdigest()} (gfx_fullscreen false)")


if __name__ == "__main__":
    unittest.main()
