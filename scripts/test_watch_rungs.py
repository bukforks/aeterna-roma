#!/usr/bin/env python3
r"""scripts/lift/compare_rungs.py and the records of scripts/lift/watch_rungs.py, as far as they can be tested without a
running program: the lifted game's log read from a run log, the log as compared, the data files of a file record, the
windows as first seen, and each rung's comparison on records in a temporary folder. `watch_rungs.py selftest` runs the
collectors themselves on a stand-in.

Where the lines come from. No record of the original game's log, windows or file opens exists yet; a test that needs
one makes it from a lifted record, says so, and changes one line where it needs a difference.
  - RUN_LOG: lines of a real run log, X:\decompilation\generated\lifted\live\last_run.txt of 2026-11-28 12:10 (191 s,
    to the menu), shortened: the start of the stdout copy of the game's log, two of the runner's own lines, then guest
    lines of stderr: the first six, one message split over three calls, three of the slowest-sections report, the last
    five and the banner. One line of the runner's own ("live: TLS callbacks present and not run", a text of
    port/lifted_live/live_main.c) is put among the guest lines in one test, to show that it ends a message: no real run
    log has one there.
  - MODS_LIFTED: the first lines of that run's mods.log.txt (its --profile, 2026-11-28 12:07). MODS_ORIGINAL: the first
    lines of the original game's, from this user's application data (2026-09-06, a run with mod packs).
  - FILES_LIFTED: lines 148-163 of lifted_files.txt of a lifted run watched for this test (2026-11-28 14:19, the lane's
    own build of live.exe, --max-frames 30, to the menu in 351 s; scripts/lift/watch_game.py's write_files on a
    Microsoft-Windows-Kernel-File trace of its first 120 s). FILES_ORIGINAL: those lines with the game folder taken off,
    as watch_game.py names a file under the program's own folder (relative to it): what a record of Rome2.exe, which is
    in the game folder, would hold if it opened the same files. Where a test changes their order, it says so.
  - PROBE_WINDOWS: the window record `watch_rungs.py selftest` wrote of its stand-in (2026-11-28, Windows 11 build
    26300, 150% scaling). LIFTED_WINDOWS: lifted_windows.txt of that lifted run, whole.
  The menu, VFS and window checks are also run with one line of a record changed, as the test says.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import compare_rungs  # noqa: E402
import provenance  # noqa: E402

STAT = "ms delta, {}ms total, 0MB allocated total, 0 bytes delta allocated, total UniStrings:0)"
RUN_LOG = (
    "PRE_DB_APP_INIT: section timings initialised\n"
    "PRE_DB_APP_INIT: Done Finished run_vars (0ms delta, 0ms total, 0MB allocated total, 0 bytes delta allocated, total UniStrings:0)\n"
    "REACHED: DLL entry returned 1 for DLL_PROCESS_ATTACH (CRT start-up and static initializers ran)\n"
    "launcher: blocks 12240000 (0x14a00000 bytes), 26c40000 (0x392c0000 bytes)\n"
    "guest: Verifying heaps...guest:  : duration 0ms\n"
    "guest: PRE_DB_APP_INIT: section timings initialised\n"
    "guest: PRE_DB_APP_INIT: Done Finished run_vars (0ms delta, 0ms total, 0MB allocated total, 0 bytes delta allocated, total UniStrings:0)\n"
    "guest: PRE_DB_APP_INIT: Done VFS started (37ms delta, 37ms total, 0MB allocated total, 0 bytes delta allocated, total UniStrings:0)\n"
    "guest: PRE_DB_APP_INIT: Done Finished VFS load_release (34164ms delta, 34201ms total, 0MB allocated total, 0 bytes delta allocated, "
    "total UniStrings:0)\n"
    "guest: PRE_DB_APP_INIT: Done Finished ws_create (3028ms delta, 37229ms total, 0MB allocated total, 0 bytes delta allocated, total UniStrings:0)\n"
    "guest: Opening database: Done marriage_types_tableguest:  (5 records) guest: 32ms delta, 14110ms total, 0MB allocated total, 0 bytes delta "
    "allocated, total UniStrings:0)\n"
    "guest: Opening database: Top 10 took 75174 ms (65.2%)\n"
    "guest:   0: building_levels_table, 29243 ms (25.4%) guest:  (4239 records) guest: \n"
    "guest:   2: Done m_vfs.load_mods, 12358 ms (10.7%)\n"
    "guest: Opening database: Done Init completed (2ms delta, 115383ms total, 0MB allocated total, 0 bytes delta allocated, total UniStrings:0)\n"
    "guest: WS_LOADING_SCREEN_IMP::pf_on_destroy()\n"
    "guest: d3d call failed (0x80070057) : E_INVALIDARG\n"
    "guest: \n\n*******************************************\n***  TIME TO FIRST FRAME: 186seconds\n*******************************************\n\n\n")
MASKED = "(#ms delta, #ms total, #MB allocated total, # bytes delta allocated, total UniStrings:#)"
LINES = [  # the log of RUN_LOG as compared
    "Verifying heaps... : duration #ms",
    "PRE_DB_APP_INIT: section timings initialised",
    f"PRE_DB_APP_INIT: Done Finished run_vars {MASKED}",
    f"PRE_DB_APP_INIT: Done VFS started {MASKED}",
    f"PRE_DB_APP_INIT: Done Finished VFS load_release {MASKED}",
    f"PRE_DB_APP_INIT: Done Finished ws_create {MASKED}",
    "Opening database: Done marriage_types_table (5 records) #ms delta, #ms total, #MB allocated total, # bytes delta allocated, total UniStrings:#)",
    f"Opening database: Done Init completed {MASKED}",
    "WS_LOADING_SCREEN_IMP::pf_on_destroy()",
    "d3d call failed (0x80070057) : E_INVALIDARG",
    "*******************************************",
    "***  TIME TO FIRST FRAME: #seconds",
    "*******************************************",
]
MODS_LIFTED = ["blood_rome2.pack", "\tthis is a PATCH pack", "\tthis pack is of the original game packs; accepting it",
               "boot.pack", "\tthis is a BOOT pack", "\tthis pack is of the original game packs; accepting it"]
MODS_ORIGINAL = ["@minion_dei_wonders.pack", "\tthis is a MOD pack",
                 "\tthis mod pack was not specified in the command line or any user script; rejecting it"]
PROBE_WINDOWS = [
    "1 class=aeterna_rungs_probe classstyle=0x0000000b style=0x04cf0000 exstyle=0x00000100 pos=10,20 window=640x480 client=618x424 "
    "dpiawareness=2 dpi=144 visible=0 iconic=0 title=probe window",
    "2 class=IME classstyle=0x00004000 style=0x8c000000 exstyle=0x00000000 pos=0,0 window=0x0 client=0x0 dpiawareness=2 dpi=144 visible=0 "
    "iconic=0 title=Default IME",
    "1 class=aeterna_rungs_probe classstyle=0x0000000b style=0x04cf0000 exstyle=0x00000100 pos=10,20 window=800x600 client=778x544 "
    "dpiawareness=2 dpi=144 visible=0 iconic=0 title=probe window",
    "1 gone",
    "2 gone",
]
PROBE_FIRST = ("class=aeterna_rungs_probe classstyle=0x0000000b style=0x04cf0000 exstyle=0x00000100 window=640x480 client=618x424 "
               "dpiawareness=2 title=probe window")
LIFTED_WINDOWS = [
    "1 class=ROME 2 classstyle=0x0000000b style=0x94000000 exstyle=0x00000000 pos=0,0 window=3840x2160 client=3840x2160 dpiawareness=0 dpi=96 "
    "visible=1 iconic=0 title=",
    "2 class=MSCTFIME UI classstyle=0x00014000 style=0x8c000000 exstyle=0x00000000 pos=0,0 window=0x0 client=0x0 dpiawareness=0 dpi=96 "
    "visible=0 iconic=0 title=MSCTFIME UI",
    "3 class=IME classstyle=0x00004000 style=0x8c000000 exstyle=0x00000000 pos=0,0 window=0x0 client=0x0 dpiawareness=0 dpi=96 visible=0 "
    "iconic=0 title=Default IME",
    "1 gone",
    "2 gone",
    "3 gone",
]
LIFTED_FIRST = "class=ROME 2 classstyle=0x0000000b style=0x84000000 exstyle=0x00000000 window=3840x2160 client=3840x2160 dpiawareness=0 title="
# lines 148-163 of the record: the game folder through a junction of the worktree, as asked, in another case, and where it
# leads; the profile's mods.log.txt opened again between two packs
GAME = "X:\\Sandbox\\aeterna-lane-rungcmp\\Total War Rome II\\"
LOWER = "X:\\sandbox\\aeterna-lane-rungcmp\\total war rome ii\\"
LEADS = "X:\\decompilation\\Total War Rome II\\"
MODS = "X:\\Sandbox\\aeterna-lane-rungcmp\\generated\\lifted\\live\\profile\\The Creative Assembly\\Rome2\\logs\\mods.log.txt"
FILES_LIFTED = [
    "1 X:\\Sandbox\\aeterna-lane-rungcmp\\generated\\lifted\\live\\profile\\The Creative Assembly\\Rome2\\ui_cache\\",
    "1 X:\\Sandbox\\aeterna-lane-rungcmp\\generated\\lifted\\live\\profile\\The Creative Assembly\\Rome2\\temp\\",
    f"1 {GAME}data\\boot.pack",
    f"1 {LOWER}raw_data\\empiredesigndata\\",
    f"1 {LOWER}data\\",
    f"1 {LEADS}data",
    f"1 {MODS}",
    f"1 {LOWER}data\\blood_rome2.pack",
    f"1 {LEADS}data\\blood_rome2.pack",
    f"1 {MODS}",
    f"1 {LOWER}data\\boot.pack",
    f"1 {LEADS}data\\boot.pack",
    f"1 {MODS}",
    f"1 {LOWER}data\\data.pack",
    f"1 {LEADS}data\\data.pack",
    f"1 {MODS}",
]
FILES_ORIGINAL = [line.replace(GAME, "").replace(LOWER, "").replace(LEADS, "") for line in FILES_LIFTED]


def written(folder: Path, name: str, lines: list[str]) -> None:
    (folder / name).write_text("".join(f"{line}\n" for line in lines), encoding="utf-8", newline="\n")


class LogTests(unittest.TestCase):
    def test_the_guest_messages_of_a_run_log(self) -> None:
        messages = compare_rungs.guest_messages(RUN_LOG)
        self.assertEqual(messages[:2], ["Verifying heaps...", " : duration 0ms\n"], "the runner's stdout and its own lines before them are not")
        self.assertEqual(messages[7:10], ["Opening database: Done marriage_types_table", " (5 records) ", f"32{STAT.format(14110)}\n"],
                         "one call, one message")
        self.assertEqual(messages[-1], "\n\n*******************************************\n***  TIME TO FIRST FRAME: 186seconds\n"
                                       "*******************************************\n\n\n", "the banner's own lines are its message's")
        self.assertEqual(compare_rungs.guest_messages("REACHED: DLL entry returned 1\n"), [])

    def test_a_line_of_the_runner_s_own_ends_a_message(self) -> None:
        log = RUN_LOG.replace("guest: WS_LOADING", "live: TLS callbacks present and not run\nguest: WS_LOADING")
        messages = compare_rungs.guest_messages(log)
        self.assertEqual(messages[-4:-2], [f"Opening database: Done Init completed (2{STAT.format(115383)}\n", "WS_LOADING_SCREEN_IMP::pf_on_destroy()\n"])

    def test_the_log_as_compared(self) -> None:
        self.assertEqual(compare_rungs.log_lines(compare_rungs.guest_messages(RUN_LOG)), LINES,
                         "joined, cut into lines, times and memory masked, the slowest-sections report and empty lines left out")
        self.assertEqual(compare_rungs.through(LINES, compare_rungs.VFS_MARKER), LINES[:5])
        self.assertEqual(compare_rungs.through(LINES, compare_rungs.MENU_MARKER), LINES[:12])
        self.assertIsNone(compare_rungs.through(LINES[:5], compare_rungs.MENU_MARKER))

    def test_a_message_reads_back_from_its_line(self) -> None:
        for message in compare_rungs.guest_messages(RUN_LOG) + ["a \\ b\\n c\r\n", "\\"]:
            line = compare_rungs.escape(message)
            self.assertNotIn("\n", line)
            self.assertEqual(compare_rungs.unescape(line), message)


# The original's message as its log record of 2026-11-30 holds it (X:\Sandbox\aeterna-k\records\original_log.txt line 5,
# escaped as watch_rungs.py writes a record line): one OutputDebugString call of steam_api.dll, two lines of the log.
STEAM_RECORD_LINE = ("[S_API FAIL] SteamAPI_Init() failed; no appID found.\\nEither launch the game from Steam, or put the file "
                     "steam_appid.txt containing the correct appID in your game folder.\\n")


class SteamApiRuleTests(unittest.TestCase):
    """STEAM_API_RULE (the owner's decision of 2026-12-01) leaves out the pair and nothing else."""
    PAIR = list(compare_rungs.STEAM_API_LINES)

    def test_the_pair_is_the_record_s_message(self) -> None:
        self.assertEqual(compare_rungs.log_lines([compare_rungs.unescape(STEAM_RECORD_LINE)]), self.PAIR,
                         "the record's message is the two lines the rule names, as compared")

    def test_the_pair_left_out_where_it_is(self) -> None:
        lines = LINES[:3] + self.PAIR + LINES[3:]
        self.assertEqual(compare_rungs.leave_out_steam_api(lines), (LINES, [3, 4]))
        self.assertEqual(compare_rungs.leave_out_steam_api(self.PAIR + LINES[:2] + self.PAIR), (LINES[:2], [0, 1, 4, 5]), "each time it appears")
        self.assertEqual(compare_rungs.leave_out_steam_api(LINES), (LINES, []), "a log without it is left whole")

    def test_nothing_else_is_left_out(self) -> None:
        first, second = self.PAIR
        for lines, why in (([first], "the first line alone"), ([second], "the second line alone"), ([second, first], "the two in the other order"),
                           ([first, LINES[0], second], "the two apart"), ([first + " ", second], "a line holding more than the first"),
                           ([first, "x" + second], "a line holding more than the second"), ([first.lower(), second], "another spelling"),
                           ([f"{first}{second}"], "the two in one line")):
            self.assertEqual(compare_rungs.leave_out_steam_api(LINES[:2] + lines), (LINES[:2] + lines, []), why)
        self.assertEqual(compare_rungs.leave_out_steam_api([first, *self.PAIR, second]), ([first, second], [1, 2]),
                         "only the pair itself; a first line before it and a second line after it stay")

    def test_the_note_counts_and_places_what_was_left_out(self) -> None:
        self.assertEqual(compare_rungs.steam_api_note([]), "")
        self.assertEqual(compare_rungs.steam_api_note([3, 4, 1210, 1211]),
                         "; left out of the original's log by the rule \"steam_api.dll's own message (the owner's decision of 2026-12-01)\": "
                         "4 lines (2 time(s) the pair \"[S_API FAIL] SteamAPI_Init() failed; no appID found.\" and its second line, "
                         "at its compared lines 4-5, 1,211-1,212)")


class FileTests(unittest.TestCase):
    def test_a_path_from_its_data_folder(self) -> None:
        for line in FILES_LIFTED[2:3] + FILES_LIFTED[10:12] + FILES_ORIGINAL[10:11]:
            self.assertEqual(compare_rungs.data_path(line[2:]), "data\\boot.pack", "any spelling of the folder, and relative to it")
        self.assertEqual(compare_rungs.data_path(f"{LOWER}data\\"), "data\\")
        for line in FILES_LIFTED[:2] + FILES_LIFTED[3:4] + FILES_LIFTED[5:7]:
            self.assertIsNone(compare_rungs.data_path(line[2:]), line)

    def test_the_first_open_of_each_data_file_in_order(self) -> None:
        packs = ["data\\boot.pack", "data\\blood_rome2.pack", "data\\data.pack"]
        self.assertEqual(compare_rungs.data_files(FILES_LIFTED), ["data\\boot.pack", "data\\", "data\\blood_rome2.pack", "data\\data.pack"])
        self.assertEqual([f for f in compare_rungs.data_files(FILES_ORIGINAL) if f.endswith(".pack")], packs)


class WindowTests(unittest.TestCase):
    def test_each_window_as_first_seen(self) -> None:
        self.assertEqual(compare_rungs.first_windows(PROBE_WINDOWS), [PROBE_FIRST], "the IME window is left out, later states and the end too")
        self.assertEqual(compare_rungs.first_windows(LIFTED_WINDOWS), [LIFTED_FIRST], "a class name with a space; the text input windows left out")
        self.assertEqual(compare_rungs.first_windows(["1 class=x"]), ["unread: class=x"], "a line in another form is kept as it is")

    def test_what_is_compared_of_a_window(self) -> None:
        shown = PROBE_WINDOWS[0].replace("style=0x04cf0000", "style=0x14cf0000").replace("pos=10,20", "pos=0,0").replace("dpi=144", "dpi=96")
        self.assertEqual(compare_rungs.first_windows([shown.replace("visible=0", "visible=1")]), [PROBE_FIRST],
                         "WS_VISIBLE, where it is, the screen's DPI and whether it is shown are not compared")
        self.assertNotEqual(compare_rungs.first_windows([PROBE_WINDOWS[0].replace("dpiawareness=2", "dpiawareness=0")]), [PROBE_FIRST])


PINNED = {"path": r"X:\decompilation\Total War Rome II\Rome2.exe", "sha256": provenance.PINNED_EXE_SHA256}
# Lines of the gfx.log.txt the pinned 2023 build wrote in a -sptest run on 2026-11-30 (scripts/lift/run_original.py).
GFX = ['device_description = "NVIDIA GeForce RTX 4090"', "vendor_id = 0x10de", "final_quality = 0", "sixty_four_bit_OS = tRUE"]


class CheckTests(unittest.TestCase):
    """Each rung's comparison on records in a temporary folder, with provenances that vouch for them (vouch)."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.records = Path(folder.name)
        self.live = self.records / "live"  # stands for a checkout's generated/lifted/live
        self.live.mkdir()
        (self.live / "live.exe").write_bytes(b"a live.exe")
        (self.live / "lifted.dll").write_bytes(b"a lifted.dll")

    def vouch(self, original: dict = PINNED, dll: str = provenance.PINNED_DLL_SHA256, lifted_dll: str | None = None,
              layers: tuple[str, str] = ("", ""), launch: dict | None = None) -> None:
        """Provenances for every record now in the folder: the original's as of `original` and `dll` (and the launch
        run_original.py writes into them, when given), the lifted run's as of self.live's live.exe and lifted.dll (or
        lifted_dll)."""
        lifted = {"path": str(self.live / "live.exe"), "sha256": provenance.sha256(self.live / "live.exe")}
        for role, image, companion, layer in (("original", original, dll, layers[0]),
                                              ("lifted", lifted, lifted_dll or provenance.sha256(self.live / "lifted.dll"), layers[1])):
            process = {"pid": 1, "image": image, "dll": {"sha256": companion}, "layer": layer}
            extra = {provenance.LAUNCH: launch} if launch is not None and role == "original" else {}
            for kinds in (["d3d", "files"], ["windows", "log"], ["mods.log", "gfx.log"]):
                provenance.write(self.records, role, provenance.SIDECARS[kinds[0]], [process], kinds, stamp="test", **extra)

    def check(self, name: str, *args) -> tuple[bool, str]:
        self.vouch()
        return getattr(compare_rungs, name)(self.records, *args)

    def test_menu(self) -> None:
        ok, text = self.check("log_check", RUN_LOG)
        self.assertFalse(ok)
        self.assertEqual(text, "not compared: no record of the original game's log (original_log.txt); to record one: "
                               "python scripts/lift/watch_rungs.py watch --log")
        messages = [compare_rungs.escape(m) for m in compare_rungs.guest_messages(RUN_LOG)]
        written(self.records, "original_log.txt", messages)  # an "original" made from the lifted run's messages
        self.assertEqual(self.check("log_check", RUN_LOG),
                         (True, "the game's log through the first \"***  TIME TO FIRST FRAME:\" line: 12 lines of the lifted run against the original's 12, "
                                "the same"))
        written(self.records, "original_log.txt", [m.replace("Done VFS started", "Done VFS begun") for m in messages])
        ok, text = self.check("log_check", RUN_LOG)
        self.assertFalse(ok)
        self.assertIn(f"the same for 3 lines, then original: PRE_DB_APP_INIT: Done VFS begun {MASKED} | lifted: PRE_DB_APP_INIT: Done VFS started", text)
        written(self.records, "original_log.txt", messages[:6])
        self.assertEqual(self.check("log_check", RUN_LOG),
                         (False, "not compared: no \"***  TIME TO FIRST FRAME:\" line in the log of the original game (original_log.txt)"))

    def test_menu_with_steam_api_s_message(self) -> None:
        """The original's log with steam_api.dll's message where the record of 2026-11-30 has it (after run_vars): left
        out and said; the same message in the lifted run's log is a difference."""
        messages = [compare_rungs.escape(m) for m in compare_rungs.guest_messages(RUN_LOG)]
        written(self.records, "original_log.txt", messages[:4] + [STEAM_RECORD_LINE] + messages[4:])
        note = ("; left out of the original's log by the rule \"steam_api.dll's own message (the owner's decision of 2026-12-01)\": 2 lines "
                "(1 time(s) the pair \"[S_API FAIL] SteamAPI_Init() failed; no appID found.\" and its second line, at its compared lines 4-5)")
        self.assertEqual(self.check("log_check", RUN_LOG),
                         (True, "the game's log through the first \"***  TIME TO FIRST FRAME:\" line: 12 lines of the lifted run against the original's 12, "
                                "the same" + note))
        lifted = RUN_LOG.replace("guest: PRE_DB_APP_INIT: Done VFS started",
                                 "guest: " + compare_rungs.unescape(STEAM_RECORD_LINE) + "guest: PRE_DB_APP_INIT: Done VFS started")
        ok, text = self.check("log_check", lifted)
        self.assertFalse(ok, "the rule leaves nothing out of the lifted run's log")
        self.assertIn("14 lines of the lifted run against the original's 12, the same for 3 lines, then original: PRE_DB_APP_INIT: Done VFS started", text)
        written(self.records, "original_log.txt", messages[:4] + [STEAM_RECORD_LINE.replace("found.", "found!")] + messages[4:])
        ok, text = self.check("log_check", RUN_LOG)
        self.assertFalse(ok, "another text is not left out")
        self.assertIn("12 lines of the lifted run against the original's 14, the same for 3 lines, then original: [S_API FAIL] SteamAPI_Init() "
                      "failed; no appID found! | lifted: PRE_DB_APP_INIT: Done VFS started", text)
        self.assertNotIn("left out", text)

    def test_vfs(self) -> None:
        ok, text = self.check("vfs_check", "", self.live)
        self.assertFalse(ok)
        self.assertEqual(text, "not compared: no copy of the mods.log.txt of the original game (original_mods.log.txt); to make one, after a run: "
                               "python scripts/lift/watch_rungs.py vfs-log; no copy of the mods.log.txt of the lifted run (lifted_mods.log.txt); to "
                               "make one, after a run: python scripts/lift/watch_rungs.py vfs-log --exe live.exe; no record of the files opened by the "
                               "original game (original_files.txt); to make one, python scripts/lift/watch_game.py wait; no record of the files opened "
                               "by the lifted run (lifted_files.txt); to make one, python scripts/lift/watch_game.py wait --exe live.exe")
        for name, lines in (("original_mods.log.txt", MODS_LIFTED), ("lifted_mods.log.txt", MODS_LIFTED), ("lifted_files.txt", FILES_LIFTED),
                            ("original_files.txt", FILES_ORIGINAL)):
            written(self.records, name, lines)  # the original's records made from the lifted run's
        self.assertEqual(self.check("vfs_check", "", self.live),
                         (True, "the game's mods.log.txt: 6 lines of the lifted run against the original's 6, the same; "
                                "the first opens of the data folder's .pack files: 3 files of the lifted run against the original's 3, the same"))
        written(self.records, "original_mods.log.txt", MODS_ORIGINAL)
        written(self.records, "original_files.txt", FILES_ORIGINAL[7:9] + FILES_ORIGINAL[2:3])  # blood_rome2.pack opened before boot.pack
        ok, text = self.check("vfs_check", "", self.live)
        self.assertFalse(ok)
        self.assertEqual(text, "the game's mods.log.txt: 6 lines of the lifted run against the original's 3, the same for 0, then original: "
                               "@minion_dei_wonders.pack | lifted: blood_rome2.pack; the first opens of the data folder's .pack files: 3 files of the "
                               "lifted run against the original's 2, the same for 0, then original: data\\blood_rome2.pack | lifted: data\\boot.pack")
        written(self.records, "original_files.txt", FILES_ORIGINAL[:3])
        self.assertTrue(self.check("vfs_check", "", self.live)[1].endswith(
            "3 files of the lifted run against the original's 1, the same for 1, then original: (no more) | lifted: data\\blood_rome2.pack; "
            "the shorter is the beginning of the other"))
        written(self.records, "lifted_files.txt", FILES_LIFTED[:2])
        self.assertEqual(self.check("vfs_check", "", self.live),
                         (False, "not compared: nothing in the record of the files opened by the lifted run (lifted_files.txt)"))

    def test_window(self) -> None:
        ok, text = self.check("window_check", "", self.live)
        self.assertEqual((ok, text), (False, "not compared: no record of the windows of the original game (original_windows.txt) or of the lifted run "
                                             "(lifted_windows.txt); to record one: python scripts/lift/watch_rungs.py watch --windows"))
        written(self.records, "original_windows.txt", PROBE_WINDOWS)
        written(self.records, "lifted_windows.txt", PROBE_WINDOWS[1:2])
        self.assertEqual(self.check("window_check", "", self.live),
                         (False, "not compared: no window of the program in the record of the lifted run (lifted_windows.txt)"))
        written(self.records, "lifted_windows.txt", PROBE_WINDOWS)
        self.assertEqual(self.check("window_check", "", self.live), (True, "the program's windows as first seen: 1 in the lifted run against the original's 1, the same"))
        written(self.records, "lifted_windows.txt", [PROBE_WINDOWS[0].replace("title=probe window", "title=")])
        ok, text = self.check("window_check", "", self.live)
        self.assertFalse(ok)
        self.assertEqual(text, f"the program's windows as first seen: 1 in the lifted run against the original's 1, the same for 0, then original: {PROBE_FIRST} | "
                               f"lifted: {PROBE_FIRST.replace('title=probe window', 'title=')}")

    def test_gfx(self) -> None:
        self.assertEqual(self.check("gfx_check", "", self.live),
                         (False, "not compared: no copy of the gfx.log.txt of the original game (original_gfx.log.txt); to make one, after a "
                                 "run: python scripts/lift/watch_rungs.py vfs-log; no copy of the gfx.log.txt of the lifted run (lifted_gfx.log.txt); "
                                 "to make one, after a run: python scripts/lift/watch_rungs.py vfs-log --exe live.exe"))
        written(self.records, "original_gfx.log.txt", GFX)
        written(self.records, "lifted_gfx.log.txt", GFX)
        self.assertEqual(self.check("gfx_check", "", self.live), (True, "the game's gfx.log.txt: 4 lines of the lifted run against the original's 4, the same"))
        written(self.records, "lifted_gfx.log.txt", GFX[:3] + ["sixty_four_bit_OS = FaLSe"])
        self.assertEqual(self.check("gfx_check", "", self.live)[1], "the game's gfx.log.txt: 4 lines of the lifted run against the original's 4, the same "
                                                                    "for 3, then original: sixty_four_bit_OS = tRUE | lifted: sixty_four_bit_OS = FaLSe")

    def test_a_record_of_another_build_is_not_compared(self) -> None:
        written(self.records, "original_windows.txt", PROBE_WINDOWS)
        written(self.records, "lifted_windows.txt", PROBE_WINDOWS)
        window = lambda: compare_rungs.window_check(self.records, "", self.live)  # noqa: E731
        self.assertEqual(window(), (False, "not compared: the original game's record does not say which build it is of (no "
                                           "original_rungs_provenance.json); record it with scripts/lift/run_original.py"))
        steam = {"path": r"C:\Program Files (x86)\Steam\steamapps\common\Total War Rome II\Rome2.exe", "sha256": provenance.PINNED_EXE_SHA256}
        self.vouch(original=steam)
        self.assertEqual(window()[1], f"not compared: the original record is of {steam['path']}, DLL {provenance.PINNED_DLL_SHA256[:16]}, the "
                                      "Steam install, not the pinned 2023 build")
        self.vouch(dll="0" * 64)
        self.assertEqual(window()[1], f"not compared: the original record is of {PINNED['path']}, DLL {'0' * 16}, not the pinned 2023 build")
        self.vouch(lifted_dll="1" * 64)
        self.assertTrue(window()[1].startswith(f"not compared: the lifted record is of live.exe {provenance.sha256(self.live / 'live.exe')[:16]}, "
                                               f"lifted.dll {'1' * 16}, not this checkout's build"), window()[1])
        self.vouch()
        self.assertTrue(window()[0])
        written(self.records, "original_windows.txt", PROBE_WINDOWS[:1])  # rewritten after the provenance: another run's, or by hand
        self.assertEqual(window(), (False, "not compared: original_windows.txt has changed since original_rungs_provenance.json was written for it"))
        provenance.write(self.records, "original", "rungs_provenance", [], ["windows", "log"], stamp="test")
        self.assertEqual(window()[1], "not compared: original_rungs_provenance.json names no program (the watcher did not see it alive), so the "
                                      "record is not known to be of the pinned 2023 build")

    def test_only_a_launch_to_the_menu_is_the_original(self) -> None:
        """A record whose provenance says it is of a battle or replay launch (run_original.py's launch block) is not the
        menu reference; one of a launch to the menu, or one whose provenance names no launch, is compared."""
        for name, lines in (("original_windows.txt", PROBE_WINDOWS), ("lifted_windows.txt", PROBE_WINDOWS), ("original_gfx.log.txt", GFX),
                            ("lifted_gfx.log.txt", GFX), ("original_log.txt", ["a message"])):
            written(self.records, name, lines)
        switches = ["constant_random_seed true;", "DUMP_TICKLOGS 388;", "force_exit_after_battle true;", "game_startup_mode replay det_input;"]
        replay = {"by": "scripts/lift/run_original.py", "run": "20261201_100000", "mode": "replay", "arguments": ["-sptest"], "switches": switches,
                  "replay_sha256": "ab" * 32}
        self.vouch(launch=replay)
        said = ("says the original record is of a replay launch (run 20261201_100000; arguments -sptest; switches constant_random_seed true;; "
                "DUMP_TICKLOGS 388;; force_exit_after_battle true;; game_startup_mode replay det_input;), not of a launch to the main menu, which "
                "the rungs compare")
        self.assertEqual(compare_rungs.window_check(self.records, "", self.live), (False, f"not compared: original_rungs_provenance.json {said}"))
        self.assertEqual(compare_rungs.gfx_check(self.records, "", self.live), (False, f"not compared: original_profile_provenance.json {said}"))
        self.assertEqual(compare_rungs.log_check(self.records, RUN_LOG), (False, f"not compared: original_rungs_provenance.json {said}"))
        self.vouch(launch={**replay, "mode": "battle"})
        self.assertIn("is of a battle launch", compare_rungs.window_check(self.records, "", self.live)[1])
        self.vouch(launch={"mode": None})
        self.assertIn("is of a launch of no mode (run ?; arguments none; switches none)",compare_rungs.window_check(self.records, "", self.live)[1])
        self.vouch(launch="menu")
        self.assertEqual(compare_rungs.window_check(self.records, "", self.live)[1],
                         "not compared: original_rungs_provenance.json says the original record is of menu, not of a launch to the main menu, "
                         "which the rungs compare", "a launch block that is not one run_original.py writes")
        self.vouch(launch={**replay, "mode": "menu", "switches": []})
        self.assertEqual(compare_rungs.window_check(self.records, "", self.live),
                         (True, "the program's windows as first seen: 1 in the lifted run against the original's 1, the same"))
        self.vouch()
        self.assertTrue(compare_rungs.window_check(self.records, "", self.live)[0], "a provenance that names no launch")

    def test_different_compatibility_layers_are_said(self) -> None:
        written(self.records, "original_windows.txt", PROBE_WINDOWS)
        written(self.records, "lifted_windows.txt", PROBE_WINDOWS)
        self.vouch(layers=("", "HIGHDPIAWARE"))
        self.assertEqual(compare_rungs.window_check(self.records, "", self.live),
                         (True, "the program's windows as first seen: 1 in the lifted run against the original's 1, the same; the two ran under "
                                "different compatibility layers (original: none; lifted: HIGHDPIAWARE)"))


class SchemaTests(unittest.TestCase):
    def test_verify_rungs_schema(self) -> None:
        import json
        schema = json.loads((ROOT / "port" / "lifted_live" / "verify_rungs.schema.json").read_text(encoding="utf-8"))
        pinned = schema["properties"]["original"]["properties"]
        self.assertEqual((pinned["sha256"]["const"], pinned["timestamp"]["const"], pinned["dll_sha256"]["const"], pinned["dll_timestamp"]["const"]),
                         (provenance.PINNED_EXE_SHA256, provenance.PINNED_EXE_TIMESTAMP, provenance.PINNED_DLL_SHA256, provenance.PINNED_DLL_TIMESTAMP))
        self.assertEqual(set(schema["properties"]["rungs"]["propertyNames"]["enum"]), set(compare_rungs.CHECKS) | {"adapters", "device", "present"})
        self.assertEqual(set(schema["properties"]["conditions"]["propertyNames"]["enum"]), set(compare_rungs.CONDITIONS))


if __name__ == "__main__":
    unittest.main()
