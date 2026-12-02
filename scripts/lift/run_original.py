r"""Starts the pinned 2023 Rome2.exe unattended, with every watcher armed, and ends it at the main menu.

    python scripts/lift/run_original.py --check [--records DIR]      every pre-flight check; launches nothing
    python scripts/lift/run_original.py menu [--records DIR]         one launch to the main menu (an elevated prompt)
    python scripts/lift/run_original.py menu --reference             the same, its records also the rungs' reference
    --lock-wait S    exit 3, nothing started, when the machine's live-run slots are not all free within S seconds
    python scripts/lift/run_original.py replay --replay FILE --ticks N    one replay played, its first N ticks logged
    python scripts/lift/run_original.py battle [--battle XML] --ticks N   one battle started, its first N ticks logged
    python scripts/lift/run_original.py manifest                     rewrite STATE/MANIFEST.tsv; launches nothing

--records defaults to the canonical records folder X:\Sandbox\aeterna-k\records (STATE). Whatever it names, the stop
note run_original.blocked and the last look at the owner's profile are kept in STATE, so one note stops a launch from
every checkout and with any --records; a note in the --records folder also stops it. A launch to the menu takes about
200 s and up to about 20 min (the settle look, the monitor's wait): start it as a background task. A launcher ended on
the way (a closed console, a shell's time limit) leaves its note behind: the note is written when the launch begins and
taken away only after the last look found nothing.

The owner's approval (2026-11-30): unattended launches of X:\decompilation\Total War Rome II\Rome2.exe (SHA-256
332de1aa..., with empire.retail.dll d0d9805f..., scripts/lift/provenance.py pins both) with "-sptest", watched from
outside only: Windows' event tracing, the OutputDebugString listener, the window list, and the files it writes. No
injection, no proxy DLL, no debugger, no reading of the game's memory. The Steam copy is never started.

WHAT THE 2023 BUILD READS AND WRITES OUTSIDE ITS FOLDER, from the image (Rome2.exe at 0x400000, empire.retail.dll at
0x10000000, read with a disassembler; nothing was run to find it):
  - HKCU\Software\The Creative Assembly (the key a run's reg export covers):
      Rome2.exe 0x40423b: RegOpenKeyExW of that key, RegQueryValueExW of BreakAtAllocID (read only).
      Rome2.exe 0x402525-0x40257a, after entry_point has returned: RegOpenKeyA of ...\Launcher\214950 when that key
        exists, else ...\Rome2, and RegSetValueExA last_game_version = REG_DWORD 0x20004. Before that, when entry_point
        returned non-zero, CreateProcessW(NULL, GetCommandLineW(), ...) at 0x4024ff starts Rome2.exe again.
      empire.retail.dll 0x11303e70, which the VFS calls for each pack: its first call (a static initializer guarded by
        0x120351c0; skipped only when the command line holds process_campaign_startpos, or when Rome2.exe has no IMAGE
        resource 140, which the pinned one has) reads last_game_version from the same key and DELETES it
        (RegDeleteValueA at 0x1130485d). So the value is gone while the game runs, and comes back only through
        Rome2.exe's own write above: a run ended by a kill, or by an ExitProcess inside the DLL, leaves it deleted.
      0x113048b0: show_new_options_notification set to 0x20004 unless it is that already.
      0x11303db0, 0x11303a90 (allow_unknown_movie_packs, allow_user_script_packs, LoadOutOfDateMods; or a helper
        %TEMP%\_tw_reg_setter.exe when the parent process's image ends in launcher.exe): only behind the
        mod_question_dlg window (0x11304667), which the game shows for packs it does not know.
      ...\"Rome2"\ and its Preferences, EULA and Battles keys: read and written through the wrappers 0x1011e5a0,
        0x1011e620, 0x1011f3d0 and 0x1011f490 (RegSetValueExW); ...\Rome2\LastKeySet through RegCreateKeyExW (0x100f11f0)
        from 0x10cc3590 at start-up. Which of these a run to the menu writes is not established from the image: the
        exports before and after each run say it.
      ...\"Rome2"\Preferences\LoadingScreenQuotes (L"...", 0x117e1108, pushed at 0x10ca7cbc): the loading screen's
        quote picker 0x10ca7c90 reads last_quote_was_advice (0x117e1198, pushed at 0x10ca7ce9) and writes it back as
        (old value == 0) through 0x1011e620 (0x10ca7d1d-0x10ca7d34); when it was 0 it also takes quote_index (0x117e11c4,
        0x10ca7d4b) one up (0x10ca7d90), when it was 1 an advice_<...>_index one up (0x10ca7e39, through 0x1011e5a0).
        It skips all of that when the tweak OVERRIDE_QUOTE_SOURCE
        (0x117dbfb0; registered by 0x1008d480 for the object 0x11f846f0, its value [0x11f84738] set to -1 at 0x1008d4b5)
        is 0 to 2 (test, js, cmp eax 2, jbe at 0x10ca7cae-0x10ca7cb5). The replay launch 20261201_212129 changed
        last_quote_was_advice 0 -> 1 and quote_index 0xd -> 0xe; a run to the menu, with no loading screen, changed
        neither. So every battle or replay launch changes a value there: accepted and logged since the owner's answer
        (THE LOADING SCREEN'S VALUES, below). Whether user.script.txt can set OVERRIDE_QUOTE_SOURCE (its registration is
        not DUMP_TICKLOGS's 0x100df0d0 but 0x112a93b0) is not established.
    Both Rome2 keys are the ones the Steam install's game uses too.
  - Folders: SHGetFolderPathW is called once (0x101018c0 in 0x101016c0: CSIDL_APPDATA | CSIDL_FLAG_CREATE), then
    "The Creative Assembly\" and the game's folder "Rome2\", which "-sptest" anywhere in the command line (strstr at
    0x1010183b) turns into "Rome2_autotest\". The owner's own profile, ...\Rome2, is not named in such a run.
  - Not the game, but seen on the first launch (2026-11-30, game pid 22508 from 21:06:59 to about 21:07:40.7): the
    owner's ...\Rome2\scripts\preferences.script.txt was rewritten twice, while the game's own file opens
    (watch_game.py, no event lost) hold no open of it. At 21:07:02.566 (4093 -> 4070 bytes): in the same second NVIDIA
    App added the folder as a new game (InitialTimeISO of its entry in %LOCALAPPDATA%\NVIDIA Corporation\NVIDIA
    App\NvBackend\ApplicationStorage.json; backend.log 21:07:02.574 "Automatic OPS apply succeeded for new app ...
    (rome_2_total_war)"). At 21:08:22.611 (4070 bytes again), 42 s after the game's exit and 26 s after this
    launcher's look of step 8: backend.log 21:08:22.322 "Application 0x378276cf(rome_2_total_war) has finished
    execution". NvBackend looks at the process list once a minute (its "OnActiveProcessCountChanged called" lines at
    21:07:22 and 21:08:22), so it acts on an exit up to about 60 s late; hence step 8's second look. The times
    coincide; which process wrote the file is not recorded.

THE OWNER'S PREFERENCES. The owner, 2026-12-01: "let it change the rome II settings at will". A change of the owner's
...\Rome2\scripts\preferences.script.txt (OWNER_PREFERENCES; NVIDIA App's "optimal settings", above) is accepted and
LOGGED, not refused: the pre-flight's comparison with the last look, and each look of a launch (before, after,
settled), give its size, modification time and SHA-256; the text at each look of a launch is copied to
runs/<stamp>/owner_preferences/<look>.preferences.script.txt; what changed goes into launch.json ("owner_preferences")
and one line into each provenance the run's watchers wrote ("owner_preferences"). Every other change in the owner's
profile is refused as before (a folder's changed time among them), and so is any registry difference but the loading
screen's values (next) and any change of the desktop's display mode (below). A stop note written for anything else
stays until the owner removes it.

THE LOADING SCREEN'S VALUES. The owner, 2026-12-01 ~23:15, asked whether the original may change the values of
...\"Rome2"\Preferences\LoadingScreenQuotes it writes during a battle or replay: "Yes, allow and log them". Accepted
and LOGGED, not refused, is exactly this (QUOTE_KEY, QUOTE_VALUES, quote_write): in the key
HKEY_CURRENT_USER\Software\The Creative Assembly\"Rome2"\Preferences\LoadingScreenQuotes, as reg.exe exports it,
and in no other, a value named last_quote_was_advice, quote_index, or advice_<type>_index with <type> one of
Frontend, Battle, Naval, Campaign, Multiplayer_battle, whose data after is a REG_DWORD (reg.exe's "dword:") and before
a REG_DWORD or none. The image says so: the quote picker 0x10ca7c90 opens that key under HKEY_CURRENT_USER (0x100f1280:
RegCreateKeyExW with 0x80000001), writes through 0x1011e620 and 0x1011e5a0 (both RegSetValueExW with REG_DWORD, 4
bytes), and builds the advice name as "advice_" (0x117e11e4, pushed at 0x10ca7db7) + the game type's name, read from
the table 0x11970cf4 by its argument (mov esi, [ebp*4+0x11970cf4] at 0x10ca7dac) + "_index" (0x117e11dc, 0x10ca7dc1);
that table's names, in order: Frontend, Battle, Naval, Campaign, Multiplayer_battle, then EOL_NUM_GAME_TYPES, the end
of the list, which is not accepted. The picker writes a value it does not find, hence "or none" before. Each accepted
value's data before and after goes into launch.json ("loading_screen_quotes", by look), into launch.txt (one
"registry: ... accepted ... and logged" line each), into conditions_<stamp>.json and, as one line, into each provenance
the run's watchers wrote ("loading_screen_quotes"). Everything else in the exports stays a BLOCKER: another value of
that key, a value removed there, data of another type, that key added or removed, and any difference in any other key
(the owner: any other registry change refuses).

WINDOWED, AND THE DISPLAY MODE. Left to itself the 2023 build asks for an exclusive full-screen swap chain: run
20261130_210657's Direct3D record has IDXGIFactory::CreateSwapChain with Width=2560 Height=1440 ... Windowed=0, then
SetFullscreenState(bFullscreen=1) = 887a0022; its window record has dpiawareness=0 (not DPI aware), window=3840x2160.
So that no launch can change the desktop's display mode, each launch's own -sptest profile (Rome2_autotest, never the
owner's) gets, just before the start, scripts\preferences.script.txt holding the one line (WINDOWED)
    gfx_fullscreen false;
The name and its words are the game's: the static initializer 0x100072d0 registers the preference "gfx_fullscreen"
(0x11739e18) with the default true (the byte 1 stored at 0x100072f2), the variable 0x119f29b0 (its bool at +0x48),
preference 0x46 of the table 0x119f2f10; the file the game wrote at that run's exit
(runs/20261130_210657/profile/scripts/preferences.script.txt) has "gfx_fullscreen true; # gfx_fullscreen <bool>, Run
the application in fullscreen or not #" and writes every bool as true or false, each line "<name> <value>;" ending
in CR LF. The start-up handler 0x100e9490 reads it at 0x100e96a5 (the preferences object at [0x119f3140]+0x874, its
slot +0x1c with 0x46: the bool's address, read at 0x100e96c0) and passes it as the last argument of the call at
0x100e96ea, before it reads gfx_first_run (0x47) at 0x100e9778. That this call makes the window and the swap chain
windowed is not established from the image: the run's own records say what the game did. Before the start the
launcher reads the file back and starts nothing unless it holds exactly what was written, with gfx_fullscreen false.
The display mode of every display attached to the desktop (run_log.desktop_modes, in pixels) is read before the
start, every DISPLAY_POLL (0.25 s) while the game runs and until the restart window after it is over, after the run,
and at the settle look. A reading that differs from the first ends the game at once (taskkill /F /T) and puts the
change into the run's stop note, which then stays: the next launch waits for the owner. The launcher's lines:
"display mode: <modes> before the launch", "display mode: unchanged during the run (N readings every 0.25 s)" or
"DISPLAY MODE CHANGED ...", "display mode: <modes> after the run (unchanged|CHANGED)" and the same at the settle look.
runs/<stamp>/launch.json ("display_mode") and <records>/conditions_<stamp>.json keep the readings and the run's
conditions: the command line and its folder, the preferences written and read back, the game's windows as the
window record has them (style, what it says of WS_POPUP and WS_CAPTION, position, window and client size, DPI
awareness, dpi), the foreground window sampled with each display reading (the game's or another program's), the
swap chain's lines of the Direct3D record (CreateSwapChain with its Windowed=, SetFullscreenState, ResizeTarget,
ResizeBuffers), and the -sptest profile's files at the start and at the end with the display lines of the
preferences.script.txt the game wrote at its exit.

WHAT A LAUNCH DOES, in order (menu):
  1. The checks of --check; any failure ends it before anything is started. Among them: both hashes; no Rome2.exe
     running (a live.exe or orig32.exe is a note here: step 2 waits for it); no compatibility layer for the exe's path; no watch session or monitor of Rome2.exe
     open elsewhere; the OutputDebugString listener free; no Rome2_autotest folder (each run starts on an empty one);
     no run_original.blocked in STATE or in the records folder; the owner's profile as the last look saw it
     (STATE/owner_profile_last_look.json, else the last run's launch.json), but for OWNER_PREFERENCES, whose change
     is said and accepted (above); the desktop's display mode readable. A `menu` refused for another change there
     adds it to STATE/run_original.blocked and takes the list now as the last look: the owner's removal of the note
     is what accepts it.
  2. The machine, exclusively (scripts/lift/live_lock.py: every live-run slot): no live.exe or orig32.exe runs beside
     Rome2.exe, whose records and timings the lifted runs are compared with. With the
     slot held, the checks once more, then this run's note STATE/run_original.blocked, "NOT COMPLETE", before anything
     else: it stays if the launcher ends before step 9 is done. A launch that ends before the game is started (a
     watcher that did not arm) takes it away.
  3. reg export of HKCU\Software\The Creative Assembly (reg.exe; read only) to the run's folder, and the first one
     also to --reg-backup; a list (name, size, modification time) of every file of the owner's profile
     %APPDATA%\The Creative Assembly\Rome2 and of the game's folder. The owner's files of at most 1 MiB (preferences,
     logs; not the saves) are copied to runs/<stamp>/owner_profile_before/, so that a change can be undone by hand.
  4. The watchers: scripts/lift/watch_game.py wait --out runs/<stamp>/records (Direct3D record and file opens;
     elevated), and, in this process, watch_rungs.py's window and OutputDebugString recorders, writing there too.
     (menu --reference: --out <records>, the records folder's top level, below.)
  5. Rome2_autotest\scripts\preferences.script.txt (WINDOWED, above), read back; then the display mode, read; then
     Rome2.exe -sptest, its folder as the working directory, this process's environment unchanged, its standard
     handles on NUL; the right to take the foreground passed on (run_log.allow_foreground). From the start the
     display mode and the foreground window are read every 0.25 s.
  6. Waits for the game's "***  TIME TO FIRST FRAME" line, then --menu-seconds more, then posts WM_CLOSE to its
     top-level windows and waits --close-seconds for it to end; then taskkill /T, then taskkill /F /T. The same
     after --max-seconds without the line, or at once when the game shows a dialog (window class #32770 or
     mod_question_dlg). A Rome2.exe that appears within 15 s after (the restart above) is ended the same way. A
     changed display mode ends it at once with taskkill /F /T.
  7. The records: windows and log (watch_rungs), the monitor's (it is ended once it has written them, and its re-armed
     empty session stopped and its trace deleted), the game's mods.log.txt and gfx.log.txt (watch_rungs vfs-log). Each
     provenance the watchers wrote for the run then gets the launch: its stamp, mode, arguments, switches and replay
     (provenance.LAUNCH), and the comparisons refuse an original record of any launch but one to the menu.
  8. reg export again and its differences; the lists again and theirs; the display mode again. Any registry
     difference but the loading screen's values (logged; above), the keys the Steam install uses (...\Rome2,
     ...\"Rome2", ...\Launcher) among them, any change in the owner's profile but
     OWNER_PREFERENCES (logged), a changed display mode, a dialog or a second Rome2.exe is a BLOCKER. The blockers so far go into the note (still NOT COMPLETE) and into runs/<stamp>/launch.json before
     anything else is done; only then does the list after the run become STATE/owner_profile_last_look.json and the
     Rome2_autotest folder move into the run's folder (the next run starts on an empty one and the owner's
     application data is left as it was).
  9. --settle-seconds after the game ended (150 by default: NvBackend acts on an exit up to a minute late, see above),
     the registry and the owner's profile once more; its blockers go into the note before its list becomes the last
     look. Each look's whole list is kept: runs/<stamp>/owner_profile_{before,after,settled}.json, and the latest as
     the last look, which the next pre-flight compares (step 1): a change after the last look is caught there. Then
     launch.json once more, with every record's size, <records>/conditions_<stamp>.json, the owner_preferences line
     in the provenances, and the note: with a blocker it stays, saying the blockers, and no later launch starts until
     the owner has looked and removed it; with none it is taken away (unless another hand changed it). Nothing here
     writes to the registry.
 10. STATE/MANIFEST.tsv anew: every file of the records folder with its size and SHA-256, the run it belongs to, the
     build and the run's conditions (`manifest` rewrites it alone).

BATTLE AND REPLAY. `battle` and `replay` do the same with the switches scripts/lift/battle_ticks.py gives a lifted run
(battle_ticks.switches: constant_random_seed, DUMP_TICKLOGS N, force_exit_after_battle, game_startup_mode battle XML or
replay det_input), written as Rome2_autotest\scripts\user.script.txt, and for `replay` the file as
Rome2_autotest\replays\det_input.replay, just before the start (step 5): the profile is otherwise new but for the
preferences.script.txt of WINDOWED, which a lifted run's profile holds only when `battle_ticks.py run` is given
--windowed (ticks_provenance.json's preferences_at_start says it on both sides, in battle_ticks.preferences_at_start's
words; compare voids a pair whose preferences at the start differ). Step 6 then waits, instead of the menu line, for the game's
logs\sync_logger_tick_<N-1>(_replay).txt (the last tick asked for; the end of a replay cut off at its last tick is not
known, so the game is ended there) and --after-ticks-seconds more, or for the game to leave by itself. A game ended by
taskkill skips Rome2.exe's write of last_game_version (see above): the export after the run shows it, and it is a
BLOCKER. Before Rome2_autotest moves, its tick logs and any replay_desync.txt are copied to runs/<stamp>/ticks with
ticks_provenance.json (the image, its DLL, the switches; battle_ticks.write_tick_provenance), the original side of
`battle_ticks.py compare <runs/<stamp>/ticks> <lifted ticks>`.

WHERE THE RECORDS GO. The watchers of a launch write their records (original.txt, original_files.txt, ..., their
provenance, the monitor's trace and monitor.log) to runs/<stamp>/records. The records folder's top level holds the
reference the rungs compare by default (compare_rungs.py, gate.py and milestones.py; --records names another folder,
a runs/<stamp>/records among them): only `menu --reference` writes there, and copies its records to
runs/<stamp>/records as well. Every launch since WINDOWED starts on that preferences.script.txt, which run
20261130_210657, the reference at the top level, and the lifted runs did not: their records can differ by it, and
which run is the reference is the rungs' decision, not a launch's. Two runs' records can be compared with each other
(scripts/lift/rung_noise.py, which refuses two runs whose launches differ, the preferences of the launch among them).
"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import battle_ticks  # noqa: E402
import provenance  # noqa: E402

LIFT = Path(__file__).resolve().parent
GAME = Path(r"X:\decompilation\Total War Rome II")
EXE = GAME / "Rome2.exe"
ARGS = ("-sptest",)
PROFILE_ROOT = Path(os.environ.get("APPDATA", "")) / "The Creative Assembly"
OWN_PROFILE, RUN_PROFILE = "Rome2", "Rome2_autotest"  # the owner's and the -sptest one (0x101016c0)
REG_KEY = r"HKCU\Software\The Creative Assembly"
REG_ROOT = r"HKEY_CURRENT_USER\Software\The Creative Assembly"
SHARED_KEYS = (REG_ROOT + "\\Rome2", REG_ROOT + '\\"Rome2"', REG_ROOT + "\\Launcher")  # the Steam install's game uses these too
# The values the loading screen's quote picker 0x10ca7c90 writes, accepted and logged (the module text, THE LOADING
# SCREEN'S VALUES): its key (0x117e1108 under HKEY_CURRENT_USER), its two names (0x117e1198, 0x117e11c4) and
# "advice_" + each name of the game-type table 0x11970cf4 before EOL_NUM_GAME_TYPES + "_index".
QUOTE_KEY = REG_ROOT + '\\"Rome2"\\Preferences\\LoadingScreenQuotes'
GAME_TYPES = ("Frontend", "Battle", "Naval", "Campaign", "Multiplayer_battle")
QUOTE_VALUES = ("last_quote_was_advice", "quote_index") + tuple(f"advice_{name}_index" for name in GAME_TYPES)
QUOTE_ANSWER = "the owner, 2026-12-01 ~23:15: \"Yes, allow and log them\""
RUNNERS = ("rome2.exe", "live.exe", "orig32.exe")
MENU = "TIME TO FIRST FRAME"
DIALOG_CLASSES = ("#32770", "mod_question_dlg")
STATE = Path(r"X:\Sandbox\aeterna-k\records")  # the canonical records folder; the stop note and the last look are kept here
BLOCKED = "run_original.blocked"
LAST_LOOK = "owner_profile_last_look.json"  # in STATE: the latest list of the owner's profile a look took
SMALL_FILE = 1 << 20  # the owner's files up to this size are copied before each launch
SETTLE_SECONDS = 150.0  # the second look after the game's exit: NvBackend acts on an exit at its next look, once a minute
SESSION, MONITOR = "aeterna_watch_rome2", "Global\\aeterna_watch_rome2_monitor"  # watch_game.Watch("Rome2.exe")
WM_CLOSE = 0x0010
RELAUNCH_SECONDS = 15.0
MANIFEST = "MANIFEST.tsv"  # in STATE: every record with its SHA-256, run, build and conditions
ROLE_RECORDS = tuple(provenance.RECORD[k].format(role="original") for k in provenance.RECORD) + tuple(
    f"original_{name}.json" for name in sorted(set(provenance.SIDECARS.values())))  # a run's records, copied to runs/<stamp>/records
PREFERENCES = os.path.join("scripts", "preferences.script.txt")  # in a profile folder, as snapshot() names it
OWNER_PREFERENCES = PREFERENCES  # the owner's file whose changes are logged, not refused (the owner, 2026-12-01)
WINDOWED = battle_ticks.WINDOWED  # the run profile's preferences.script.txt (the module text, WINDOWED): gfx_fullscreen false
DISPLAY_POLL = 0.25  # seconds between two readings of the display mode while the game runs
# The lines of the preferences.script.txt the game writes at its exit that say how it showed itself (names of the game's
# own file of run 20261130_210657), kept in conditions_<stamp>.json.
DISPLAY_PREFERENCES = ("gfx_fullscreen", "x_res", "y_res", "x_pos", "y_pos", "fix_res", "fix_window_pos", "gfx_first_run", "gfx_vsync")
SWAP_CHAIN_CALLS = ("SwapChain(", "SetFullscreenState(", "ResizeTarget(", "ResizeBuffers(")  # the Direct3D record's lines kept
WS_POPUP, WS_CAPTION = 0x80000000, 0x00C00000


def seed_profile(run_profile: Path, lines: list[str], replay: Path | None) -> None:
    """A new Rome2_autotest with only the run's switches (and the replay to play): as a lifted run's profile."""
    (run_profile / "scripts").mkdir(parents=True)
    (run_profile / "scripts" / "user.script.txt").write_bytes(battle_ticks.script_bytes(lines))
    if replay is not None:
        (run_profile / "replays").mkdir()
        shutil.copy2(replay, run_profile / "replays" / "det_input.replay")


def seed_preferences(run_profile: Path, lines: tuple[str, ...] = WINDOWED) -> bytes:
    """The run profile's scripts\\preferences.script.txt with these lines, written as the game writes its own; returns
    the bytes written. Refuses the owner's profile."""
    if os.path.normcase(os.path.abspath(run_profile)) == os.path.normcase(os.path.abspath(PROFILE_ROOT / OWN_PROFILE)):
        raise ValueError(f"{run_profile} is the owner's profile: preferences are written only to the run's own")
    (run_profile / "scripts").mkdir(parents=True, exist_ok=True)
    written = battle_ticks.script_bytes(list(lines))
    (run_profile / PREFERENCES).write_bytes(written)
    return written


def preference_values(text: str) -> dict[str, list[str]]:
    """Each "<name> <value>;" line of a preferences script (a "# ... #" comment after the semicolon): name -> its
    values, in the order of the lines."""
    found: dict[str, list[str]] = {}
    for line in text.splitlines():
        statement = line.split(";", 1)[0].strip() if ";" in line else ""
        if statement and not statement.startswith("#"):
            name, _, value = statement.partition(" ")
            found.setdefault(name, []).append(value.strip())
    return found


def windowed_refusal(run_profile: Path, written: bytes) -> str | None:
    """Why windowed mode is not established by the run profile's preferences.script.txt as read back now: not what
    was written, or gfx_fullscreen not false once and only once. None when it is."""
    path = run_profile / PREFERENCES
    try:
        back = path.read_bytes()
    except OSError as error:
        return f"{path} could not be read back: {error}"
    if back != written:
        return f"{path} read back is not what was written ({len(back)} bytes, {len(written)} written)"
    values = preference_values(back.decode("ascii", errors="replace")).get("gfx_fullscreen")
    if values != ["false"]:
        return f"{path}: gfx_fullscreen is {values or 'not set'}, not false once"
    return None


def preferences_state(profile: Path) -> dict | None:
    """The size, modification time and SHA-256 of a profile's preferences.script.txt; None when it has none."""
    path = profile / PREFERENCES
    try:
        st = path.stat()
        return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": file_sha256(path)}
    except OSError:
        return None


def owner_parts(snap: dict[str, tuple[int, int]]) -> tuple[dict, dict]:
    """(the owner's preferences.script.txt's entry, every other entry) of a profile list."""
    return ({k: v for k, v in snap.items() if k == OWNER_PREFERENCES}, {k: v for k, v in snap.items() if k != OWNER_PREFERENCES})


def look_changes(last: dict | None, now: dict[str, tuple[int, int]]) -> tuple[list[str], list[str]]:
    """(changes of OWNER_PREFERENCES, every other change) since that look. A look that kept only its digest cannot
    tell them apart: its change is another one."""
    if not last:
        return [], []
    if "list" not in last:
        return [], since_look(last, now)
    then = {name: tuple(entry) for name, entry in last["list"].items()}
    (prefs_then, rest_then), (prefs_now, rest_now) = owner_parts(then), owner_parts(now)
    return snapshot_diff(prefs_then, prefs_now), snapshot_diff(rest_then, rest_now)


def state_text(state: dict | None | str) -> str:
    if isinstance(state, str):
        return state
    return "no such file" if not state else f"{state['size']} bytes, modified {state['mtime_ns']} ns, SHA-256 {state.get('sha256') or 'not kept'}"


def window_conditions(lines: list[str]) -> list[dict]:
    """The windows of a window record (watch_rungs.py): each window's first and last state, its style read for
    WS_POPUP and WS_CAPTION. Windows of no size (the IME's) are left out."""
    states: dict[str, list[str]] = {}
    for line in lines:
        number, _, state = line.partition(" ")
        if state and state != "gone":
            states.setdefault(number, []).append(state)
    out = []
    for number, seen in states.items():
        fields = [dict(part.split("=", 1) for part in s.split(" title=")[0].split() if "=" in part) for s in seen]
        if all(f.get("window") in ("0x0", None) for f in fields):
            continue
        style = int(fields[-1].get("style", "0"), 16)
        out.append({"window": number, "first": seen[0], "last": seen[-1], "states": len(seen),
                    "popup": bool(style & WS_POPUP), "caption": (style & WS_CAPTION) == WS_CAPTION,
                    "client": fields[-1].get("client"), "dpiawareness": fields[-1].get("dpiawareness"), "dpi": fields[-1].get("dpi")})
    return out


def swap_chain_conditions(lines: list[str]) -> dict:
    """The swap chain's lines of a Direct3D record (SWAP_CHAIN_CALLS) and what they say: the Windowed= the game asked
    for (IDXGIFactory::CreateSwapChain's description, 0 or 1), the one DXGI made (its "create SwapChain(" event, true or
    false), and its calls of SetFullscreenState(TRUE) with their results. windowed: every swap chain asked and made
    windowed, and no SetFullscreenState(TRUE) that returned 0."""
    kept = [line for line in lines if any(call in line for call in SWAP_CHAIN_CALLS) and "Present(" not in line]

    def values(which) -> list[str]:
        return [part.split("=", 1)[1] for line in kept if which(line.partition(" ")[2])
                for part in line.replace("}", " ").replace("{", " ").split() if part.startswith("Windowed=")]

    asked = values(lambda call: "::CreateSwapChain" in call)
    made = values(lambda call: call.startswith("create SwapChain("))
    full = [line for line in kept if "SetFullscreenState(bFullscreen=1" in line]
    yes = lambda found: bool(found) and all(v.lower() in ("1", "true") for v in found)  # noqa: E731
    return {"lines": kept[:50], "lines_total": len(kept), "windowed_asked": asked, "windowed_made": made, "set_fullscreen_true": full,
            "windowed": yes(asked) and yes(made) and not any(line.endswith(" = 0") for line in full)}


def last_tick(ticks: int, replay: bool) -> str:
    """The tick log the game writes last for DUMP_TICKLOGS ticks (_replay while a replay plays)."""
    return f"sync_logger_tick_{ticks - 1}{'_replay' if replay else ''}.txt"


def copy_ticks(logs: Path, to: Path) -> int:
    """The game's tick logs and desync report from its logs folder to `to`; returns how many."""
    to.mkdir(parents=True, exist_ok=True)
    found = battle_ticks.tick_logs(logs)
    for f in found:
        shutil.copy2(f, to / f.name)
    return len(found)


def manifest_rows(state: Path) -> list[list[str]]:
    """MANIFEST.tsv's rows: every file under the records folder but the manifest, with its size and SHA-256, the run
    it belongs to (its runs/<stamp> folder, else the latest run whose launch.json lists it among the records written,
    at that size), and that run's build and conditions as its launch.json says them."""
    runs = {}
    for launch in sorted(state.glob("runs/*/launch.json")):
        try:
            runs[launch.parent.name] = json.loads(launch.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            runs[launch.parent.name] = {}
    rows = []
    for path in sorted(p for p in state.rglob("*") if p.is_file() and p.name != MANIFEST):
        rel = path.relative_to(state)
        size = path.stat().st_size
        run = rel.parts[1] if len(rel.parts) > 2 and rel.parts[0] == "runs" else next(
            (stamp for stamp, r in sorted(runs.items(), reverse=True) if (r.get("records_written") or {}).get(rel.as_posix()) == size), "")
        r = runs.get(run) or {}
        build = r.get("build") or ({"exe_sha256": provenance.PINNED_EXE_SHA256, "dll_sha256": provenance.PINNED_DLL_SHA256} if r else {})
        build_text = f"Rome2.exe {build['exe_sha256'][:16]}, empire.retail.dll {build['dll_sha256'][:16]}" if build else ""
        said = [r.get("mode", "menu"), "arguments " + " ".join(r.get("arguments") or [])] if r else []
        if r.get("switches"):
            said.append("switches " + "; ".join(r["switches"]))
        if r.get("replay_sha256"):
            said.append(f"replay sha256 {r['replay_sha256']}")
        if r.get("preferences"):
            said.append("preferences " + "; ".join(r["preferences"]))
        rows.append([rel.as_posix(), str(size), file_sha256(path), run, build_text, ", ".join(said)])
    return rows


def write_manifest(state: Path) -> Path:
    head = ["path", "bytes", "sha256", "run", "build", "conditions"]
    text = "\n".join("\t".join(row) for row in [head] + manifest_rows(state)) + "\n"
    (state / MANIFEST).write_text(text, encoding="utf-8", newline="\n")
    return state / MANIFEST


# --- pure logic ------------------------------------------------------------------------------------------------

def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            digest.update(block)
    return digest.hexdigest()


def pin_refusals(exe: Path) -> list[str]:
    """Why this exe may not be started as the original: not the pinned Rome2.exe, not beside the pinned
    empire.retail.dll, or under the Steam folder. Empty when it may."""
    out = []
    if str(exe).lower().startswith(provenance.STEAM):
        out.append(f"{exe} is under the Steam folder: the Steam install is another build and is never started")
    dll = exe.with_name("empire.retail.dll")
    for path, want in ((exe, provenance.PINNED_EXE_SHA256), (dll, provenance.PINNED_DLL_SHA256)):
        if not path.is_file():
            out.append(f"{path}: no such file")
            continue
        got = file_sha256(path)
        if got != want:
            out.append(f"{path}: SHA-256 {got}, not the pinned {want}")
    return out


def command(exe: Path, args: tuple[str, ...] = ARGS) -> list[str]:
    """The argument list Rome2.exe is started with; subprocess quotes argv[0] (the path has spaces)."""
    return [str(exe), *args]


def parse_reg(text: str) -> dict[str, dict[str, str]]:
    """A reg export (its text) as key -> value name -> data as written; continuation lines joined."""
    keys: dict[str, dict[str, str]] = {}
    current = None
    pending = ""
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = pending + raw.strip() if pending else raw.rstrip()
        if line.endswith("\\") and current is not None and not line.startswith("["):
            pending = line[:-1]
            continue
        pending = ""
        if line.startswith("[") and line.endswith("]"):
            current = keys.setdefault(line[1:-1], {})
        elif current is not None and "=" in line and (line.startswith('"') or line.startswith("@")):
            if line.startswith("@"):
                name, data = "@", line.split("=", 1)[1]
            else:
                end = 1
                while end < len(line) and not (line[end] == '"' and line[end - 1] != "\\"):
                    end += 1
                name, data = line[1:end], line[end + 2:]
            current[name] = data
    return keys


def reg_changes(before: dict[str, dict[str, str]], after: dict[str, dict[str, str]]) -> list[tuple[str, str | None, str | None, str | None, str]]:
    """(key, value name, data before, data after, what changed) for every key and value that differs; a key added or
    removed is one change with no value name."""
    out = []
    for key in sorted(set(before) | set(after)):
        if key not in after:
            out.append((key, None, None, None, "key removed"))
        elif key not in before:
            out.append((key, None, None, None, "key added" + "".join(f"; {n} = {d}" for n, d in sorted(after[key].items()))))
        else:
            for name in sorted(set(before[key]) | set(after[key])):
                x, y = before[key].get(name), after[key].get(name)
                if x != y:
                    out.append((key, name, x, y, f"{name}: {x if x is not None else '(none)'} -> {y if y is not None else '(removed)'}"))
    return out


def reg_diff(before: dict[str, dict[str, str]], after: dict[str, dict[str, str]]) -> list[tuple[str, str]]:
    """(key, what changed) for every key and value that differs."""
    return [(key, what) for key, _, _, _, what in reg_changes(before, after)]


def quote_write(key: str, name: str | None, x: str | None, y: str | None) -> bool:
    """Whether a value's difference is one the loading screen's quote picker writes (the module text, THE LOADING
    SCREEN'S VALUES): in QUOTE_KEY exactly, a name of QUOTE_VALUES exactly, a REG_DWORD after and a REG_DWORD or none
    before. A key added or removed (no name) and a value removed are not."""
    return (key == QUOTE_KEY and name in QUOTE_VALUES and y is not None and y.startswith("dword:")
            and (x is None or x.startswith("dword:")))


def registry_findings(changes: list[tuple[str, str | None, str | None, str | None, str]]) -> tuple[list[dict], list[tuple[str, str]]]:
    """Of reg_changes' list: (the quote picker's writes, each {key, value, before, after}: accepted and logged; every
    other difference, as reg_diff gives it: a blocker)."""
    accepted, other = [], []
    for key, name, x, y, what in changes:
        if quote_write(key, name, x, y):
            accepted.append({"key": key, "value": name, "before": x, "after": y})
        else:
            other.append((key, what))
    return accepted, other


def quote_line(found: dict) -> str:
    """What one accepted write of the quote picker is logged as."""
    return (f"{found['key']}: {found['value']}: {found['before'] if found['before'] is not None else '(none)'} -> {found['after']}: "
            f"written by the loading screen's quote picker 0x10ca7c90; accepted ({QUOTE_ANSWER}) and logged")


def registry_blocker(key: str, what: str, later: bool = False) -> str:
    """A registry difference that is not the quote picker's, as the note says it (later: one the second look found)."""
    where = "a value the Steam install's game also reads" if shared(key) else "the registry"
    return f"after the first look, {where} changed: {key}: {what}" if later else f"the run changed {where}: {key}: {what}"


def shared(key: str) -> bool:
    """Whether the Steam install's game uses this key (or one under it)."""
    return any(key.lower() == k.lower() or key.lower().startswith(k.lower() + "\\") for k in SHARED_KEYS)


def snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    """Every file and folder under `folder`: relative path -> (size, modification time in ns); a folder's size is -1."""
    out: dict[str, tuple[int, int]] = {}
    if not folder.is_dir():
        return out
    for here, dirs, files in os.walk(folder):
        for name in dirs + files:
            path = Path(here) / name
            try:
                st = path.stat()
            except OSError:
                continue
            out[str(path.relative_to(folder))] = (-1 if name in dirs else st.st_size, st.st_mtime_ns)
    return out


def snapshot_digest(snap: dict[str, tuple[int, int]]) -> str:
    return hashlib.sha256("\n".join(f"{k}\t{s}\t{m}" for k, (s, m) in sorted(snap.items())).encode("utf-8")).hexdigest()


def snapshot_diff(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> list[str]:
    out = []
    for name in sorted(set(before) | set(after)):
        x, y = before.get(name), after.get(name)
        if x == y:
            continue
        if x is None:
            out.append(f"added {name} ({y[0]} bytes)" if y[0] >= 0 else f"added folder {name}")
        elif y is None:
            out.append(f"removed {name}")
        else:
            out.append(f"changed {name}: size {x[0]} -> {y[0]}, modified {x[1]} -> {y[1]} (ns)")
    return out


NOT_KEPT = "not kept by that look"  # a look made before the looks kept the owner's preferences' state


def look(snap: dict[str, tuple[int, int]], run: str, what: str, preferences: dict | None | str = NOT_KEPT) -> dict:
    """One look at the owner's profile as it is kept: when, by which run, its digest and its whole list, and the
    state of its preferences.script.txt (preferences_state; null: no such file) when the look took it."""
    return {"run": run, "look": what, "time": datetime.datetime.now().isoformat(timespec="milliseconds"), "files": len(snap),
            "digest": snapshot_digest(snap), "list": {name: list(entry) for name, entry in sorted(snap.items())},
            **({"preferences": preferences} if preferences != NOT_KEPT else {})}


def since_look(last: dict | None, now: dict[str, tuple[int, int]]) -> list[str]:
    """What changed since that look (snapshot_diff). A look that kept only its digest (launch.json of a run before the
    lists were kept) says only that something changed. Empty when there was no look."""
    if not last:
        return []
    if "list" in last:
        return snapshot_diff({name: tuple(entry) for name, entry in last["list"].items()}, now)
    digest = snapshot_digest(now)
    return [] if last.get("digest") == digest else [f"list digest {str(last.get('digest'))[:16]} -> {digest[:16]} (that look kept no list)"]


def stop_folders(records: Path) -> list[Path]:
    """Where the stop note and the last look are looked for: STATE, whatever --records names, and the records folder
    too when it is another one (a note there stops a launch as well). Notes and looks are written to STATE only."""
    same = os.path.normcase(os.path.abspath(records)) == os.path.normcase(os.path.abspath(STATE))
    return [STATE] if same else [STATE, records]


def last_look(records: Path) -> dict | None:
    """The latest look at the owner's profile: owner_profile_last_look.json in STATE (then in the records folder), else
    the look after the latest run in its launch.json (its digest only); None when no run has looked. A last look that
    exists but cannot be read is a look whose digest nothing matches, so the pre-flight refuses."""
    folders = stop_folders(records)
    for folder in folders:
        path = folder / LAST_LOOK
        if not path.exists():
            continue
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            return {"run": "?", "look": f"{path}, which could not be read ({type(error).__name__}: {error})", "digest": ""}
    for folder in folders:
        for launch in sorted((folder / "runs").glob("*/launch.json"), reverse=True):
            try:
                after = json.loads(launch.read_text(encoding="utf-8")).get("owner_profile_after")
            except (OSError, ValueError):
                continue
            if after and after.get("digest"):
                return {"run": launch.parent.name, "look": "after the run (launch.json)", "digest": after["digest"]}
    return None


def write_look(path: Path, seen: dict) -> None:
    path.write_text(json.dumps(seen, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def note_profile_change(records: Path, run: str, what: str) -> list[str]:
    """A change in the owner's profile since the last look, OWNER_PREFERENCES's left out (accepted and logged): added
    to STATE/run_original.blocked, and the list now becomes the last look, so that the owner's removal of the note is
    what accepts it. Returns the change (empty: none)."""
    now = snapshot(PROFILE_ROOT / OWN_PROFILE)
    last = last_look(records)
    _, changed = look_changes(last, now)
    if changed:
        STATE.mkdir(parents=True, exist_ok=True)
        with open(STATE / BLOCKED, "a", encoding="utf-8", newline="\n") as note:
            note.write(f"{datetime.datetime.now().isoformat(timespec='seconds')}, {what}: the owner's profile changed after the last look "
                       f"({last.get('look')}, run {last.get('run')}, {last.get('time', 'time not kept')}):\n" + "".join(f"  {line}\n" for line in changed))
        write_look(STATE / LAST_LOOK, look(now, run, what, preferences_state(PROFILE_ROOT / OWN_PROFILE)))
    return changed


def preferences_line(changes: list[str], then: dict | None, now: dict | None) -> str:
    """What a change of the owner's preferences.script.txt is logged as."""
    return (f"the owner's {OWNER_PREFERENCES} changed ({'; '.join(changes)}): {state_text(then)} -> {state_text(now)}; accepted "
            "(the owner, 2026-12-01: \"let it change the rome II settings at will\") and logged")


def stop_checks(records: Path) -> tuple[list[str], list[str]]:
    """(refusals, notes) of the stop note and the last look: a run_original.blocked in STATE or in the records folder,
    and a change in the owner's profile since the last look (a change of OWNER_PREFERENCES is a note, not a refusal)."""
    refusals, notes = [], []
    folders = stop_folders(records)
    for folder in folders:
        blocked = folder / BLOCKED
        if blocked.exists():
            refusals.append(f"{blocked} exists: an earlier run changed what the owner must look at first, or did not complete its looks:\n"
                            + blocked.read_text(encoding="utf-8", errors="replace").strip())
    if not refusals:
        notes.append(f"no {BLOCKED} in " + " or ".join(str(folder) for folder in folders))
    own = PROFILE_ROOT / OWN_PROFILE
    now, last = snapshot(own), last_look(records)
    preferences, changed = look_changes(last, now)
    if changed:
        refusals.append(f"the owner's profile {own} changed after the last look ({last.get('look')}, run {last.get('run')}, "
                        f"{last.get('time', 'time not kept')}): {changed[:10]}; the owner must look at it first")
    if preferences:
        notes.append(preferences_line(preferences, last.get("preferences", NOT_KEPT), preferences_state(own))
                     + f" (since the last look: {last.get('look')}, run {last.get('run')}, {last.get('time', 'time not kept')})")
    notes.append((f"the owner's profile {own}: {len(now)} files and folders" if own.is_dir() else f"no {own}")
                 + (f", as the last look saw it ({last.get('look')}, run {last.get('run')})" + (" but for its preferences" if preferences else "")
                    if last and not changed else "; no earlier look" if not last else ""))
    return refusals, notes


def copy_small(folder: Path, to: Path, limit: int = SMALL_FILE) -> tuple[int, int, list[str]]:
    """Copies every file of at most `limit` bytes under folder to `to` (same relative paths, times kept); returns
    (files, bytes, what could not be copied). Reads the folder only."""
    files, size, failed = 0, 0, []
    for here, _, names in os.walk(folder):
        for name in names:
            source = Path(here) / name
            try:
                length = source.stat().st_size
                if length > limit:
                    continue
                target = to / source.relative_to(folder)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            except OSError as error:
                failed.append(f"{source.relative_to(folder)}: {error}")
                continue
            files, size = files + 1, size + length
    return files, size, failed


def menu_seen(tail: str, text: str) -> tuple[bool, str]:
    """Whether the game's first-frame banner is in the messages so far; tail: the end of the earlier ones."""
    joined = tail + text
    return MENU in joined, joined[-200:]


# --- Windows ---------------------------------------------------------------------------------------------------

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumChildWindows.argtypes = [wintypes.HWND, WNDENUMPROC, wintypes.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetClassNameW.argtypes = user32.InternalGetWindowText.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetForegroundWindow.restype = wintypes.HWND


def foreground_of(pids: set[int]) -> str:
    """Whose the foreground window is: the game's (its class), another program's (its process id), or none."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "no foreground window"
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value not in pids:
        return f"another program's window (pid {pid.value})"
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, len(buf))
    return f"the game's window class={buf.value}"


def windows_of(pids: set[int]) -> list[tuple[int, str, str, bool]]:
    """The top-level windows of these processes: (handle, class, text, visible). No message is sent to them."""
    found = []

    def each(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            buf = ctypes.create_unicode_buffer(512)
            user32.GetClassNameW(hwnd, buf, len(buf))
            name = buf.value
            user32.InternalGetWindowText(hwnd, buf, len(buf))
            found.append((hwnd, name, buf.value, bool(user32.IsWindowVisible(hwnd))))
        return True

    user32.EnumWindows(WNDENUMPROC(each), 0)
    return found


def child_texts(hwnd: int) -> list[str]:
    """The texts of a window's children (a dialog's message), read from the window manager without a message."""
    texts = []

    def each(child, _):
        buf = ctypes.create_unicode_buffer(1024)
        user32.InternalGetWindowText(child, buf, len(buf))
        if buf.value.strip():
            texts.append(buf.value.strip())
        return True

    user32.EnumChildWindows(hwnd, WNDENUMPROC(each), 0)
    return texts


def elevated() -> bool:
    try:
        return bool(shell32.IsUserAnAdmin())
    except OSError:
        return False


def running(images: tuple[str, ...] = RUNNERS) -> list[tuple[int, str]]:
    import live_lock
    return [(pid, image) for pid, (_, image) in sorted(live_lock.processes().items()) if image.lower() in images and live_lock.alive(pid)]


def image_of(pid: int) -> str:
    """The process's image path with its drive letter; empty when Windows does not tell."""
    import etw_scope as etw
    handle = etw.kernel32.OpenProcess(etw.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        return provenance.dos_path(etw.image_path(handle), etw.drive_devices())
    finally:
        etw.close_handle(handle)


# --- the checks ------------------------------------------------------------------------------------------------

def runner_checks(waiting: bool) -> tuple[list[str], list[str]]:
    """(refusals, notes) of the runs on the machine. A Rome2.exe is always a refusal (the game allows one instance
    of itself; it may be the owner's). A live.exe or orig32.exe is one too once the slots are held; before (waiting),
    it is a note: the launch takes the machine exclusively (live_lock.acquire) and so waits for it to end."""
    refusals, notes = [], []
    for pid, image in running():
        said = f"{image} pid {pid} runs ({image_of(pid) or 'path not readable'})"
        if waiting and image.lower() != "rome2.exe":
            notes.append(f"{said}: the launch waits until it has ended (it takes every live-run slot)")
        else:
            refusals.append(f"{said}: at most one of Rome2.exe, live.exe and orig32.exe on the machine, and the game allows one "
                            "instance of itself")
    return refusals, notes


def checks(exe: Path, records: Path, need_elevation: bool, waiting: bool = False) -> tuple[list[str], list[str]]:
    """(refusals, notes): any refusal keeps the launch from starting. waiting: before the slots are taken
    (runner_checks)."""
    import etw_scope as etw
    import live_lock
    import watch_rungs
    refusals, notes = pin_refusals(exe), []
    if not refusals:
        notes.append(f"pinned: {exe} SHA-256 {provenance.PINNED_EXE_SHA256[:16]}..., {exe.with_name('empire.retail.dll').name} "
                     f"SHA-256 {provenance.PINNED_DLL_SHA256[:16]}...")
    runner_refusals, runner_notes = runner_checks(waiting)
    refusals += runner_refusals
    notes += runner_notes
    layer = provenance.layer(exe)
    (refusals if layer else notes).append(f"compatibility layer for {exe}: {layer or 'none'}")
    steam = running(("steam.exe",))
    notes.append("steam.exe runs (pid " + ", ".join(str(p) for p, _ in steam) + "); Rome2.exe is started without it" if steam
                 else "steam.exe does not run")
    if need_elevation and not elevated():
        refusals.append("this prompt is not elevated: watch_game.py's trace sessions need one")
    try:
        if etw.query_session(SESSION) or etw.claimed(MONITOR):
            refusals.append(f"a watch of Rome2.exe is open elsewhere (session {SESSION} or its monitor): its records would go to another "
                            "folder; end that monitor and run `python scripts/lift/watch_game.py disarm` with its --out")
        else:
            notes.append(f"no session {SESSION} and no monitor of Rome2.exe open")
    except OSError as error:
        (refusals if need_elevation else notes).append(f"the watch session could not be queried: {error}")
    try:
        watch_rungs.Listener(lambda pid, text: None).close()
        notes.append("the OutputDebugString listener names are free")
    except watch_rungs.Busy as error:
        refusals.append(str(error))
    run_profile = PROFILE_ROOT / RUN_PROFILE
    if run_profile.exists():
        refusals.append(f"{run_profile} exists: each run starts on an empty profile; it is a previous run's (move it into that run's folder)")
    else:
        notes.append(f"no {run_profile}: the run starts on an empty profile")
    stop_refusals, stop_notes = stop_checks(records)
    refusals += stop_refusals
    notes += stop_notes
    modes = display_modes()
    (refusals if display_unreadable(modes) else notes).append(
        f"display mode: {modes}" + (": a change could not be seen, so the game is not started" if display_unreadable(modes) else ""))
    notes.append("live-run slot: " + live_lock.status().replace("\n", "; "))
    return refusals, notes


def display_modes() -> str:
    import run_log
    return run_log.desktop_modes()


def display_unreadable(modes: str) -> bool:
    """Whether a reading of run_log.desktop_modes says no mode (no display, or one not readable)."""
    return modes.startswith("no display") or "not readable" in modes


class DisplayWatch:
    """Reads the display mode (read) and the foreground window (foreground) every `interval` seconds on its own
    thread, from start() until stop(). The first reading is the one compared with: the first that differs is handed
    to on_change(first, now, seconds since start) once, at once. Keeps how many readings it made and each change of
    the foreground's answer with its time."""

    def __init__(self, read, on_change, foreground=lambda: "", interval: float = DISPLAY_POLL):
        self.read, self.on_change, self.foreground, self.interval = read, on_change, foreground, interval
        self.first = read()
        self.readings, self.changed = 1, None
        self.foregrounds: list[tuple[float, str]] = []
        self.errors: list[str] = []
        self.halt = threading.Event()
        self.thread = threading.Thread(target=self._run, name="display_watch", daemon=True)
        self.t0 = 0.0

    def start(self) -> None:
        self.t0 = time.monotonic()
        self.thread.start()

    def _run(self) -> None:
        while not self.halt.wait(self.interval):
            try:
                self.look()
            except Exception as error:  # a failed reading is kept and the next one tried
                self.errors.append(f"{type(error).__name__}: {error}")

    def look(self) -> None:
        now, seconds = self.read(), round(time.monotonic() - self.t0, 2)
        self.readings += 1
        front = self.foreground()
        if not self.foregrounds or self.foregrounds[-1][1] != front:
            self.foregrounds.append((seconds, front))
        if now != self.first and self.changed is None:
            self.changed = (seconds, now)
            self.on_change(self.first, now, seconds)

    def stop(self) -> None:
        self.halt.set()
        if self.thread.is_alive():
            self.thread.join(10)


# --- one launch ------------------------------------------------------------------------------------------------

class Launch:
    def __init__(self, exe: Path, records: Path, reg_backup: Path | None, max_seconds: float, menu_seconds: float, close_seconds: float,
                 monitor_seconds: float, settle_seconds: float = SETTLE_SECONDS, mode: str = "menu", lines: list[str] | None = None,
                 replay: Path | None = None, ticks: int = 0, after_ticks_seconds: float = 30.0, reference: bool = False,
                 lock_wait: float | None = None):
        self.exe, self.records, self.reg_backup = exe, records, reg_backup
        self.lock_wait = lock_wait  # seconds to wait for the machine (None: no limit)
        self.max_seconds, self.menu_seconds, self.close_seconds, self.monitor_seconds = max_seconds, menu_seconds, close_seconds, monitor_seconds
        self.settle_seconds = settle_seconds
        self.mode, self.lines, self.replay, self.ticks, self.after_ticks_seconds = mode, lines or [], replay, ticks, after_ticks_seconds
        self.game_end = 0.0  # time.monotonic() when the game had ended
        self.stamp = time.strftime("%Y%m%d_%H%M%S")
        self.run = records / "runs" / self.stamp
        # The folder the watchers write this run's records to: the records folder's top level is the menu reference the
        # rungs compare (compare_rungs.py, gate.py, milestones.py), so only `menu --reference` writes there; every other
        # launch writes to its own runs/<stamp>/records (the module text, WHERE THE RECORDS GO).
        if reference and mode != "menu":
            raise ValueError("only a launch to the menu can be the rungs' reference")
        self.reference = reference
        self.out = records if reference else self.run / "records"
        self.t0 = self.wall0 = 0.0
        self.events: list[tuple[float, str]] = []
        self.preferences = battle_ticks.script_bytes(list(WINDOWED))  # the run profile's preferences.script.txt
        self.report: dict = {"stamp": self.stamp, "exe": str(exe), "arguments": list(ARGS), "cwd": str(exe.parent), "mode": mode,
                             "switches": self.lines, "replay": str(replay) if replay else None,
                             "replay_sha256": file_sha256(replay) if replay else None, "records_folder": str(self.out),
                             "reference": reference, "preferences": list(WINDOWED)}
        self.display: DisplayWatch | None = None
        self.owner_line = ""  # the owner_preferences line of the provenances, once a look has found a change or none
        self.quotes_line = ""  # the loading_screen_quotes line of the provenances, once both registry looks are done
        self.owner_states: dict[str, dict | None] = {}  # look -> preferences_state of the owner's file
        self.menu = threading.Event()
        self.tail = ""
        self.blockers: list[str] = []
        self.lock = threading.Lock()
        self.started: dict[int, str] = {}  # the processes the game started
        self.game_pid = 0
        self.note_text = ""  # this run's text in STATE/run_original.blocked, as last written
        self.note_lock = threading.Lock()  # the display watch writes the note from its own thread
        self.pending: str | None = None  # what the note last said is not yet done (write_note)

    def say(self, text: str) -> None:
        with self.lock:
            line = f"[{time.monotonic() - self.t0:8.2f} s] {text}" if self.t0 else text
            print(line, flush=True)
            with open(self.run / "launch.txt", "a", encoding="utf-8", newline="\n") as log:
                log.write(line + "\n")

    def event(self, text: str) -> None:
        self.events.append((round(time.monotonic() - self.t0, 2), text))
        self.say(text)

    def on_message(self, text: str) -> None:
        """The listener's thread: each of the game's OutputDebugString messages."""
        seen, self.tail = menu_seen(self.tail, text)
        if "Finished VFS load_release" in text:
            self.event("the game's log: " + text.strip()[:160])
        if seen and not self.menu.is_set():
            self.menu.set()
            self.event("the game's log: " + next((ln.strip() for ln in self.tail.splitlines() if MENU in ln), MENU))

    def reg_export(self, name: str) -> dict:
        path = self.run / name
        done = subprocess.run(["reg", "export", REG_KEY, str(path), "/y"], capture_output=True, text=True, errors="replace")
        if done.returncode != 0:
            raise RuntimeError(f"reg export failed ({done.returncode}): {(done.stdout + done.stderr).strip()}")
        return parse_reg(path.read_bytes().decode("utf-16"))

    def ours(self) -> list[int]:
        """The running processes of the pinned exe's path (a Steam Rome2.exe is never touched)."""
        return [pid for pid, _ in running(("rome2.exe",)) if image_of(pid).lower() == str(self.exe).lower()]

    def end(self, proc: subprocess.Popen, why: str, close: bool = True) -> str:
        """WM_CLOSE to its top-level windows (unless close is False: a dialog is not answered), then taskkill /T, then
        taskkill /F /T. Returns how it ended."""
        self.event(f"ending pid {proc.pid}: {why}")
        posted = 0
        for hwnd, name, text, visible in windows_of({proc.pid}) if close else []:
            if visible and name not in ("IME", "MSCTFIME UI"):
                posted += bool(user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))
                self.say(f"  WM_CLOSE posted to window class={name} title={text!r}")
        if posted:
            try:
                proc.wait(self.close_seconds)
                return f"ended {time.monotonic() - self.t0:.1f} s after start, after WM_CLOSE, exit code {proc.returncode}"
            except subprocess.TimeoutExpired:
                self.event(f"still running {self.close_seconds:.0f} s after WM_CLOSE")
        for force in ([], ["/F"]) if close else (["/F"],):
            done = subprocess.run(["taskkill", *force, "/T", "/PID", str(proc.pid)], capture_output=True, text=True, errors="replace")
            self.say(f"  taskkill {' '.join(force + ['/T'])}: {(done.stdout + done.stderr).strip()}")
            try:
                proc.wait(20)
                return f"ended by taskkill {' '.join(force + ['/T'])}, exit code {proc.returncode}"
            except subprocess.TimeoutExpired:
                continue
        return "STILL RUNNING after taskkill /F /T"

    def dialog(self, pid: int) -> str | None:
        for hwnd, name, text, visible in windows_of({pid}):
            if visible and name in DIALOG_CLASSES:
                return f"a dialog: class={name} title={text!r} text={child_texts(hwnd)!r}"
        return None

    def monitor_command(self, *verb: str) -> list[str]:
        """watch_game.py with this run's records folder (self.out): its traces, records and monitor.log go there."""
        return [sys.executable, str(LIFT / "watch_game.py"), *verb, "--out", str(self.out)]

    def launch_block(self) -> dict:
        """What each provenance of this run says of the launch (provenance.LAUNCH)."""
        return {"by": "scripts/lift/run_original.py", "run": self.stamp, "mode": self.mode, "arguments": list(ARGS),
                "switches": self.lines, "replay_sha256": self.report.get("replay_sha256"), "preferences": list(WINDOWED)}

    def stamp_launch(self) -> list[str]:
        """Adds the launch block to each provenance the watchers wrote in self.out for this run (written since its
        start), the dated copies too, so that a record of a battle or replay launch is refused as the menu reference
        wherever it is put (provenance.original_refusal); and, once the looks have said it, the owner_preferences
        line."""
        stamped = []
        for path in sorted(self.out.glob("original*provenance.json")) if self.wall0 else []:
            if path.stat().st_mtime < self.wall0 - 5:
                continue
            try:
                body = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                self.say(f"{path}: not read ({error}), so it does not say the launch")
                continue
            body[provenance.LAUNCH] = self.launch_block()
            if self.owner_line:
                body["owner_preferences"] = self.owner_line
            if self.quotes_line:
                body["loading_screen_quotes"] = self.quotes_line
            path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
            stamped.append(path.name)
        self.say(f"the launch ({self.mode}, run {self.stamp})" + (" and the owner_preferences line" if self.owner_line else "")
                 + (" and the loading_screen_quotes line" if self.quotes_line else "")
                 + f" written into {', '.join(stamped) or 'no provenance'} in {self.out}")
        return stamped

    def go(self) -> int:
        import live_lock
        self.run.mkdir(parents=True, exist_ok=True)
        refusals, notes = checks(self.exe, self.records, True, waiting=True)
        for note in notes:
            self.say(f"check: {note}")
        for refusal in refusals:
            self.say(f"REFUSED: {refusal}")
        if refusals:
            return self.refused()
        try:
            slot = live_lock.acquire(f"run_original.py {self.mode} (Rome2.exe)", timeout=self.lock_wait)
        except TimeoutError as error:
            self.say(f"NOT STARTED: {error}")
            return 3
        try:
            refusals, _ = checks(self.exe, self.records, True)  # again, now that the slot is held
            for refusal in refusals:
                self.say(f"REFUSED: {refusal}")
            if refusals:
                return self.refused()
            self.write_note(f"the launch began at {datetime.datetime.now().isoformat(timespec='seconds')}; nothing has been looked at "
                            "after the run yet")
            self.say(f"written {STATE / BLOCKED} (NOT COMPLETE): it stays until the last look after the run found nothing")
            return self.launch()
        finally:
            slot.release()

    def refused(self) -> int:
        """A refused launch: a change in the owner's profile among the reasons goes into STATE/run_original.blocked."""
        if note_profile_change(self.records, self.stamp, f"pre-flight of run {self.stamp} (refused)"):
            self.say(f"the change in the owner's profile is added to {STATE / BLOCKED}, and the list now is the last look")
        return 2

    def write_note(self, pending: str | None) -> None:
        """This run's stop note, STATE/run_original.blocked, as things stand: with `pending` (what is not yet done) it
        says NOT COMPLETE, so that a launcher ended on the way leaves a stop and not a pass; then the blockers so far.
        The pre-flight refused any earlier note, so the file is this run's own."""
        with self.note_lock:
            self.pending = pending
            lines = [f"run {self.stamp} ({self.run}):"]
            if pending is not None:
                lines.append(f"NOT COMPLETE: {pending}. This note stays when the launcher ends before its last look after the run: "
                             f"the registry (compare {self.run / 'reg_before.reg'} with a fresh export) and the owner's profile "
                             f"({self.run / 'owner_profile_before.json'}; its small files in {self.run / 'owner_profile_before'}) are "
                             f"then not known to be as before. {self.run / 'launch.txt'} says how far the run came.")
            lines += self.blockers
            text = "\n".join(lines) + "\n"
            STATE.mkdir(parents=True, exist_ok=True)
            (STATE / BLOCKED).write_text(text, encoding="utf-8", newline="\n")
            self.note_text = text

    def display_changed(self, first: str, now: str, seconds: float) -> None:
        """The display watch's thread: the desktop's display mode is not the one read before the start. The game is
        ended at once and the change goes into the run's stop note, which then stays for the owner."""
        self.event(f"DISPLAY MODE CHANGED {seconds:.2f} s after the start: {first} before the launch, {now} now; ending the game at once")
        if self.game_pid:
            done = subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.game_pid)], capture_output=True, text=True, errors="replace")
            self.say(f"  taskkill /F /T: {(done.stdout + done.stderr).strip()}")
        self.blockers.append(f"the desktop's display mode changed during the run, {seconds:.2f} s after the start: {first} before the "
                             f"launch, {now} then; the game was ended at once (taskkill /F /T)")
        self.write_note(self.pending)

    def take_note_away(self, why: str) -> None:
        """Removes this run's note: only when it is as this run wrote it (another hand's text stays)."""
        note = STATE / BLOCKED
        try:
            text = note.read_text(encoding="utf-8")
        except OSError:
            text = None
        if text is not None and text == self.note_text:
            note.unlink()
            self.say(f"{note} taken away: {why}")
        elif text is not None:
            self.say(f"{note} is NOT taken away ({why}): it is not as this run wrote it")

    def take_preferences(self, what: str) -> dict | None:
        """The owner's preferences.script.txt copied now to runs/<stamp>/owner_preferences/<what>.preferences.script.txt,
        and the copy's size, modification time and SHA-256 (None when there is no such file), kept for the look."""
        source = PROFILE_ROOT / OWN_PROFILE / PREFERENCES
        state = None
        if source.is_file():
            copy = self.run / "owner_preferences" / f"{what}.preferences.script.txt"
            copy.parent.mkdir(exist_ok=True)
            shutil.copy2(source, copy)
            st = copy.stat()
            state = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": file_sha256(copy), "copy": str(copy)}
        self.owner_states[what] = state
        return state

    def look_at_profile(self, what: str, snap: dict) -> None:
        """Keeps a look's whole list in the run's folder and as the last look (STATE), with the state of the owner's
        preferences.script.txt that take_preferences took for it (taken now if it took none)."""
        state = self.owner_states[what] if what in self.owner_states else self.take_preferences(what)
        seen = look(snap, self.stamp, what, state)
        write_look(self.run / f"owner_profile_{what}.json", seen)
        write_look(STATE / LAST_LOOK, seen)

    def owner_changes(self, look_now: str, since: str, then: dict, now: dict) -> list[str]:
        """The changes between two lists of the owner's profile: OWNER_PREFERENCES's are logged (launch.txt,
        launch.json's owner_preferences, later the provenances' line); every other one is returned (a blocker)."""
        (prefs_then, rest_then), (prefs_now, rest_now) = owner_parts(then), owner_parts(now)
        prefs = snapshot_diff(prefs_then, prefs_now)
        entry = {"since": since, "changes": prefs, "then": self.owner_states.get(since), "now": self.owner_states.get(look_now)}
        self.report.setdefault("owner_preferences", {})[look_now] = entry
        if prefs:
            self.say(preferences_line(prefs, entry["then"], entry["now"]) + f" (between the looks {since} and {look_now}; the texts "
                     f"in {self.run / 'owner_preferences'})")
        return snapshot_diff(rest_then, rest_now)

    def owner_summary(self) -> str:
        """The owner_preferences line of the run's provenances: the owner's file at each look and whether it changed."""
        found = self.report.get("owner_preferences") or {}
        changed = [look_now for look_now, entry in found.items() if entry.get("changes")]
        states = "; ".join(f"{look_now}: {state_text(state)}" for look_now, state in self.owner_states.items())
        return (f"the owner's {OWNER_PREFERENCES} ({PROFILE_ROOT / OWN_PROFILE}) at the looks of run {self.stamp}: {states}; "
                + (f"CHANGED (at the looks {', '.join(changed)}), accepted (the owner, 2026-12-01) and logged in launch.json"
                   if changed else "unchanged") + f"; texts in {self.run / 'owner_preferences'}")

    def log_quotes(self, when: str, accepted: list[dict]) -> None:
        """The quote picker's writes a registry look found (registry_findings), accepted: a launch.txt line each, and
        launch.json's loading_screen_quotes[when] with each value's data before and after."""
        self.report.setdefault("loading_screen_quotes", {"key": QUOTE_KEY, "accepted": QUOTE_ANSWER})[when] = accepted
        for found in accepted:
            self.say(f"registry{'' if when == 'after the run' else ', second look'}: {quote_line(found)}")

    def quotes_summary(self) -> str:
        """The loading_screen_quotes line of the run's provenances: the quote picker's writes the looks found."""
        found = self.report.get("loading_screen_quotes") or {}
        writes = [(when, entry) for when in ("after the run", "at the second look") for entry in found.get(when) or []]
        if not writes:
            return f"{QUOTE_KEY}: no value changed at the looks of run {self.stamp}"
        return (f"{QUOTE_KEY} at the looks of run {self.stamp}: "
                + "; ".join(f"{entry['value']} {entry['before'] if entry['before'] is not None else '(none)'} -> {entry['after']} ({when})"
                            for when, entry in writes)
                + f"; written by the loading screen's quote picker 0x10ca7c90, accepted ({QUOTE_ANSWER}) and logged in launch.json")

    def launch(self) -> int:
        import etw_scope as etw
        import run_log
        import watch_rungs
        reg_before = self.reg_export("reg_before.reg")
        self.say(f"registry export: {self.run / 'reg_before.reg'} ({sum(len(v) for v in reg_before.values())} values in {len(reg_before)} keys)")
        if self.reg_backup:
            self.reg_backup.mkdir(parents=True, exist_ok=True)
            backup = self.reg_backup / f"creative_assembly_before_{self.stamp}.reg"
            shutil.copy2(self.run / "reg_before.reg", backup)
            self.say(f"registry backup: {backup}")
        own = PROFILE_ROOT / OWN_PROFILE
        own_before, game_before = snapshot(own), snapshot(self.exe.parent)
        last = last_look(self.records)
        self.look_at_profile("before", own_before)
        if last and "list" in last:  # the pre-flight let a change of the owner's preferences through: logged here
            self.owner_states = {"last look": last.get("preferences", NOT_KEPT), **self.owner_states}
            rest = self.owner_changes("before", "last look", {name: tuple(entry) for name, entry in last["list"].items()}, own_before)
            self.report["owner_preferences"]["before"]["last_look"] = f"{last.get('look')}, run {last.get('run')}, {last.get('time', 'time not kept')}"
            if rest:  # after the pre-flight's look and before this one: nothing is started, and the note stays
                self.blockers.append(f"the owner's profile changed after the last look, before the launch: {rest[:10]}")
                self.say(f"REFUSED: {self.blockers[-1]}; nothing was started")
                self.write_note(None)
                return 2
        copied, size, failed = copy_small(own, self.run / "owner_profile_before")
        self.report["owner_profile_before"] = {"files": len(own_before), "digest": snapshot_digest(own_before), "copied": [copied, size],
                                               "not_copied": failed}
        self.report["game_folder_before"] = {"files": len(game_before), "digest": snapshot_digest(game_before)}
        self.say(f"the owner's profile: {len(own_before)} files and folders, list digest {snapshot_digest(own_before)[:16]}; "
                 f"the game's folder: {len(game_before)}")
        self.say(f"the owner's files of at most {SMALL_FILE:,} bytes: {copied} ({size:,} bytes) copied to {self.run / 'owner_profile_before'}"
                 + (f"; NOT copied: {failed}" if failed else ""))
        self.out.mkdir(parents=True, exist_ok=True)
        monitor_log = self.out / "monitor.log"
        log_start = monitor_log.stat().st_size if monitor_log.exists() else 0
        monitor_out = open(self.run / "monitor_stdout.txt", "w", encoding="utf-8", newline="\n")
        monitor = subprocess.Popen(self.monitor_command("wait"), stdout=monitor_out, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        program = watch_rungs.Program("Rome2.exe")
        stop = threading.Event()
        held: dict = {}

        def watcher() -> None:
            try:
                held["result"] = watch_rungs.watch(program, True, True, on_message=self.on_message, stop=stop)
            except Exception as error:  # Busy among them
                held["error"] = f"{type(error).__name__}: {error}"

        rungs = threading.Thread(target=watcher, name="watch_rungs", daemon=True)
        proc = None
        ended = "not started"
        try:
            ready = time.monotonic() + 30
            armed = lambda: etw.query_session(SESSION) is not None and etw.claimed(MONITOR)  # noqa: E731
            while not armed() and time.monotonic() < ready and monitor.poll() is None:
                time.sleep(0.25)
            if not armed():
                self.say("REFUSED: watch_game.py's monitor did not arm within 30 s; nothing was started")
                self.take_note_away("the game was not started")
                return 2
            rungs.start()
            time.sleep(1.0)
            try:
                watch_rungs.Listener(lambda pid, text: None).close()
                listening = False
            except watch_rungs.Busy:
                listening = "error" not in held  # the names are held, and by this process's recorder
            if not listening:
                self.say(f"REFUSED: the OutputDebugString listener did not start ({held.get('error')}); nothing was started")
                self.take_note_away("the game was not started")
                return 2
            self.say(f"watchers armed: {SESSION} with its monitor (records in {self.out}), the window and OutputDebugString recorders")
            self.report["build"] = {"exe_sha256": file_sha256(self.exe), "dll_sha256": file_sha256(self.exe.with_name("empire.retail.dll"))}
            run_profile = PROFILE_ROOT / RUN_PROFILE
            if self.mode != "menu":
                seed_profile(run_profile, self.lines, self.replay)
                self.say(f"{run_profile}: scripts\\user.script.txt = {'; '.join(self.lines)}"
                         + (f"; replays\\det_input.replay = {self.replay} (SHA-256 {self.report['replay_sha256'][:16]}...)" if self.replay else ""))
            written = seed_preferences(run_profile)
            refused = windowed_refusal(run_profile, written)
            self.report["preferences_read_back"] = refused or "as written: gfx_fullscreen false"
            self.report["run_profile_at_start"] = {k: v[0] for k, v in sorted(snapshot(run_profile).items())}
            if refused:
                self.say(f"REFUSED: windowed mode is not established: {refused}; nothing was started")
                shutil.move(str(run_profile), str(self.run / "profile"))
                self.take_note_away("the game was not started")
                return 2
            self.say(f"{run_profile / PREFERENCES} = {written!r} (SHA-256 {hashlib.sha256(written).hexdigest()[:16]}...), read back: "
                     "gfx_fullscreen false, windowed")
            self.display = DisplayWatch(display_modes, self.display_changed, lambda: foreground_of({self.game_pid}))
            self.say(f"display mode: {self.display.first} before the launch")
            if display_unreadable(self.display.first):
                self.say("REFUSED: the display mode is not readable, so a change could not be seen; nothing was started")
                shutil.move(str(run_profile), str(self.run / "profile"))
                self.take_note_away("the game was not started")
                return 2
            self.t0, self.wall0 = time.monotonic(), time.time()
            self.report["started"] = datetime.datetime.now().isoformat(timespec="seconds")
            # Standard handles to NUL: the DLL prints each log line to stdout too (0x1011f6b0), and that must not reach this
            # launcher's output; a start from Explorer gives a GUI program none.
            proc = subprocess.Popen(command(self.exe), cwd=str(self.exe.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, close_fds=True)
            self.game_pid = proc.pid
            self.display.start()
            self.event(f"started pid {proc.pid}: {subprocess.list2cmdline(command(self.exe))} in {self.exe.parent}")
            self.say(run_log.allow_foreground(proc.pid))
            ended = self.wait_menu(proc)
            self.game_end = time.monotonic()
            self.event(ended)
            relaunched = self.relaunched()
            if relaunched:
                self.blockers.append(relaunched)
            self.stop_display()
        finally:
            if proc is not None and proc.poll() is None:
                self.event("ending the game: the launcher is stopping")
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            self.stop_display()
            if proc is None:
                stop.set()
            if rungs.is_alive():
                rungs.join(60)
                if rungs.is_alive():
                    stop.set()
                    rungs.join(10)
            self.collect_monitor(monitor, monitor_out, monitor_log, log_start, proc is not None)
        return self.after(proc, ended, held, program, reg_before, own_before, game_before, watch_rungs)

    def stop_display(self) -> None:
        """Ends the display watch (once) and says what it read."""
        watch = self.display
        if watch is None or watch.halt.is_set():
            return
        watch.stop()
        self.report["display_mode"] = {"before": watch.first, "readings": watch.readings, "interval_seconds": watch.interval,
                                       "changed": list(watch.changed) if watch.changed else None, "foreground": watch.foregrounds,
                                       "failed_readings": watch.errors}
        if watch.errors:
            self.say(f"display mode: {len(watch.errors)} readings FAILED, the first: {watch.errors[0]}")
        if watch.changed is None:
            self.say(f"display mode: unchanged during the run ({watch.readings} readings every {watch.interval} s)")
        else:
            self.say(f"display mode: CHANGED during the run, {watch.changed[0]:.2f} s after the start: {watch.changed[1]}")
        self.say("foreground window: " + "; ".join(f"{seconds:.2f} s {who}" for seconds, who in watch.foregrounds))

    def children(self, pid: int) -> None:
        """Notes each process the game starts (by its parent id), once."""
        import live_lock
        for child, (parent, image) in live_lock.processes().items():
            if parent == pid and child not in self.started:
                self.started[child] = image
                self.event(f"the game started {image} pid {child}")

    def wait_menu(self, proc: subprocess.Popen) -> str:
        seen_windows: set[str] = set()
        menu_at = None
        while proc.poll() is None:
            now = time.monotonic() - self.t0
            self.children(proc.pid)
            for hwnd, name, text, visible in windows_of({proc.pid}):
                key = f"{name}|{text}|{visible}"
                if key not in seen_windows and name not in ("IME", "MSCTFIME UI"):
                    seen_windows.add(key)
                    self.event(f"window class={name} title={text!r} visible={int(visible)}")
            found = self.dialog(proc.pid)
            if found:
                self.blockers.append(f"the game showed {found} instead of the menu")
                return self.end(proc, found, close=False)
            if self.mode == "menu":
                if self.menu.is_set() and menu_at is None:
                    menu_at = now
                if menu_at is not None and now - menu_at >= self.menu_seconds:
                    return self.end(proc, f"{self.menu_seconds:.0f} s after the menu line")
            else:  # battle or replay: the last tick log asked for, then --after-ticks-seconds
                last = last_tick(self.ticks, self.replay is not None)
                logs = PROFILE_ROOT / RUN_PROFILE / "logs"
                if int(now) // 30 != int(now - 0.5) // 30:
                    self.say(f"tick logs so far: {len(battle_ticks.tick_logs(logs))}")
                if menu_at is None and (logs / last).exists():
                    menu_at = now
                    self.event(f"the game wrote {last}")
                if menu_at is not None and now - menu_at >= self.after_ticks_seconds:
                    return self.end(proc, f"{self.after_ticks_seconds:.0f} s after {last}")
            if now >= self.max_seconds:
                return self.end(proc, f"--max-seconds {self.max_seconds:.0f}" + (
                    "" if menu_at is not None else " without the menu line" if self.mode == "menu" else " without the last tick log"))
            time.sleep(0.5)
        return f"the game ended by itself {time.monotonic() - self.t0:.1f} s after start, exit code {proc.returncode}"

    def relaunched(self) -> str | None:
        """A Rome2.exe of the pinned path that appears within RELAUNCH_SECONDS after the game ended (Rome2.exe starts
        itself again at 0x4024ff when entry_point returned non-zero) is ended too."""
        end = time.monotonic() + RELAUNCH_SECONDS
        while time.monotonic() < end:
            again = self.ours()
            if again:
                self.event(f"Rome2.exe pid {again} of {self.exe} runs after the game ended: it started itself again")
                for pid in again:
                    subprocess.run(["taskkill", "/T", "/PID", str(pid)], capture_output=True)
                    time.sleep(10)
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
                left = self.ours()
                return f"Rome2.exe started itself again after the run (pid {again}); ended with taskkill" + (f"; STILL RUNNING: {left}" if left else "")
            time.sleep(0.5)
        import live_lock
        procs = live_lock.processes()  # pid -> (parent, image): a pid Windows gave another program since has another entry
        left = [(pid, image) for pid, image in self.started.items() if procs.get(pid) == (self.game_pid, image) and live_lock.alive(pid)]
        for pid, image in left:
            self.event(f"{image} pid {pid}, started by the game, still runs: taskkill /F /T")
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
        self.report["started_by_the_game"] = {str(pid): image for pid, image in self.started.items()}
        others = running(("rome2.exe",))
        self.event("no Rome2.exe runs" if not others else f"Rome2.exe runs: {[(pid, image_of(pid)) for pid, _ in others]}")
        return f"a Rome2.exe still runs after the run: {[(pid, image_of(pid)) for pid, _ in others]}" if others else None

    def collect_monitor(self, monitor: subprocess.Popen, out, log: Path, start: int, ran: bool) -> None:
        """Waits until the monitor has written its records and provenance for this run (not at all when nothing ran),
        then ends it, stops the session it armed again and deletes that session's empty trace (watch_game.py disarm,
        then collect --no-rearm, which deletes a trace that holds nothing of the program)."""
        import watch_game
        end = time.monotonic() + (self.monitor_seconds if ran else 0)
        text = ""
        while True:
            text = log.read_text(encoding="utf-8", errors="replace")[start:] if log.exists() else ""
            if any(mark in text for mark in ("the build of the", watch_game.NOTHING_VOUCHED, "this run was not collected", "write_provenance failed")) \
                    or monitor.poll() is not None or time.monotonic() >= end:
                break
            time.sleep(2)
        if ran:
            self.say("watch_game.py's monitor: " + ("wrote its records" if "the build of the" in text else
                                                     "wrote no record of this run" if watch_game.NOTHING_VOUCHED in text else
                                                     f"ended, exit code {monitor.returncode}" if monitor.poll() is not None
                                                     else f"DID NOT write its records within {self.monitor_seconds:.0f} s"))
        if monitor.poll() is None:
            monitor.terminate()
            monitor.wait(30)
        out.close()
        for verb in (["disarm"], ["collect", "--no-rearm"]):
            done = subprocess.run(self.monitor_command(*verb), capture_output=True, text=True, errors="replace")
            self.say(f"watch_game.py {' '.join(verb)}: " + " | ".join((done.stdout + done.stderr).strip().splitlines()[-3:]))
        (self.run / "monitor_lines.txt").write_text(log.read_text(encoding="utf-8", errors="replace")[start:] if log.exists() else "",
                                                    encoding="utf-8", newline="\n")

    def after(self, proc, ended: str, held: dict, program, reg_before: dict, own_before: dict, game_before: dict, watch_rungs) -> int:
        self.report["ended"] = ended
        self.report["exit_code"] = proc.returncode if proc is not None else None
        self.report["events"] = self.events
        if self.mode != "menu" and proc is not None:
            self.collect_ticks(ended)
        if "result" in held:
            lines, messages, dropped = held["result"]
            for path in watch_rungs.write_watched(self.out, "Rome2.exe", program, {"windows": lines, "log": messages}):
                self.say(f"written {path}")
            self.report["dropped_debug_messages_of_other_programs"] = dropped
        else:
            self.say(f"the window and log recorders failed: {held.get('error')}")
        self.say(f"watch_rungs.py vfs-log: exit code {watch_rungs.vfs_log('Rome2.exe', None, self.out, RUN_PROFILE, self.exe)}")
        self.report["provenances_with_the_launch"] = self.stamp_launch()
        self.copy_records()
        reg_after = self.reg_export("reg_after.reg")
        diff = reg_diff(reg_before, reg_after)
        self.report["registry_differences"] = [f"{key}: {what}" for key, what in diff]
        accepted, other = registry_findings(reg_changes(reg_before, reg_after))
        self.log_quotes("after the run", accepted)
        for key, what in other:
            self.say(f"registry: {key}: {what}")
            self.blockers.append(registry_blocker(key, what))
        self.say(f"registry: {len(diff)} differences, {len(accepted)} of them the loading screen's (logged)" if diff
                 else "registry: no difference between the exports before and after")
        self.look_at_display("after the run")
        own = PROFILE_ROOT / OWN_PROFILE
        own_after = snapshot(own)
        self.take_preferences("after")
        all_diff = snapshot_diff(own_before, own_after)
        own_diff = self.owner_changes("after", "before", own_before, own_after)
        self.report["owner_profile_after"] = {"files": len(own_after), "digest": snapshot_digest(own_after), "differences": all_diff}
        self.say(f"the owner's profile {own}: " + ("unchanged (names, sizes, modification times)" if not all_diff else
                                                   f"{len(own_diff)} CHANGES" + (f" and its {OWNER_PREFERENCES} changed (logged)"
                                                                                 if len(all_diff) > len(own_diff) else "")
                                                   if own_diff else f"only its {OWNER_PREFERENCES} changed (logged)"))
        if own_diff:
            self.blockers.append(f"the owner's profile changed: {own_diff[:10]}")
        game_after = snapshot(self.exe.parent)
        game_diff = snapshot_diff(game_before, game_after)
        self.report["game_folder_differences"] = game_diff
        self.say(f"the game's folder {self.exe.parent}: " + ("unchanged" if not game_diff else f"{len(game_diff)} changes: {game_diff[:10]}"))
        run_profile = PROFILE_ROOT / RUN_PROFILE
        created = snapshot(run_profile)
        self.report["run_profile"] = {"path": str(run_profile), "files": {k: v[0] for k, v in sorted(created.items())}}
        # The first look's blockers on disk (the note, then launch.json) before anything else: only then does the list
        # after the run become the last look and Rome2_autotest move away, the two things the next pre-flight would
        # otherwise refuse on.
        self.write_note(f"the first look after the run is done (its blockers below, if any); the second look, "
                        f"{self.settle_seconds:.0f} s after the game ended, is not")
        self.write_report(complete=False)
        self.look_at_profile("after", own_after)
        if run_profile.is_dir() and not running(("rome2.exe",)):
            try:
                shutil.move(str(run_profile), str(self.run / "profile"))
                self.say(f"{run_profile} ({len(created)} files and folders) moved to {self.run / 'profile'}")
            except OSError as error:
                self.blockers.append(f"{run_profile} could not be moved away: {error}")
        try:
            self.settled(reg_before, diff, own_before, own_after)
        except (Exception, KeyboardInterrupt) as error:  # the blockers found so far must still be written
            self.blockers.append(f"the second look after the run did not complete ({type(error).__name__}: {error}): the owner's profile and "
                                 "the registry are not known to be as the first look saw them")
        self.owner_line = self.owner_summary()
        self.report["owner_preferences_line"] = self.owner_line
        self.quotes_line = self.quotes_summary()
        self.report["loading_screen_quotes_line"] = self.quotes_line
        self.report["provenances_with_the_launch"] = self.stamp_launch()
        self.copy_records()
        self.write_conditions()
        if self.blockers:
            self.write_note(None)
            for blocker in self.blockers:
                self.say(f"BLOCKER: {blocker}")
            self.say(f"written {STATE / BLOCKED}: no later launch starts until it is removed")
        self.write_report(complete=True)
        if not self.blockers:
            self.take_note_away("the looks after the run found nothing")
        self.say(f"written {write_manifest(self.records)}")
        return 1 if self.blockers else 0

    def collect_ticks(self, ended: str) -> None:
        """The game's tick logs to runs/<stamp>/ticks, with their provenance: the original side of battle_ticks.py
        compare. Read from Rome2_autotest before it moves."""
        ticks = self.run / "ticks"
        n = copy_ticks(PROFILE_ROOT / RUN_PROFILE / "logs", ticks)
        image = provenance.describe_image(self.exe, self.game_pid, 32, self.wall0 or None)
        seeded = self.report.get("run_profile_at_start") is not None  # seed_preferences wrote the profile's preferences
        at_start = battle_ticks.preferences_at_start(self.preferences, WINDOWED) if seeded else "none"
        battle_ticks.write_tick_provenance(ticks, "original", [image], command=command(self.exe), game_arguments=list(ARGS),
                                           preferences_at_start=at_start, profile=str(PROFILE_ROOT / RUN_PROFILE), mode=self.mode,
                                           switches=self.lines, verdict=ended, run=self.stamp)
        self.report["ticks"] = {"folder": str(ticks), "logs": n, "desync": (ticks / battle_ticks.DESYNC).exists(),
                                "last_asked": last_tick(self.ticks, self.replay is not None),
                                "last_written": (ticks / last_tick(self.ticks, self.replay is not None)).exists()}
        self.say(f"{n} tick logs copied to {ticks}" + (", with the engine's REPLAY DESYNC report" if self.report["ticks"]["desync"] else ""))

    def copy_records(self) -> None:
        """This run's records of the watchers (written since the start) in runs/<stamp>/records, under their names: a
        run to the menu wrote them in the records folder and they are copied; a battle or replay launch wrote them there
        in the first place, and the records folder's own (a run to the menu's) are left as they were."""
        to = self.run / "records"
        if self.out != self.records:
            kept = [name for name in ROLE_RECORDS if (self.out / name).is_file()]
            self.report["records_copied"] = []
            self.say(f"this {self.mode} launch's records are only in {self.out}: {', '.join(kept) or 'none'}; the records "
                     f"folder's own are not touched")
            return
        copied = []
        for name in ROLE_RECORDS:
            path = self.records / name
            if path.is_file() and self.wall0 and path.stat().st_mtime >= self.wall0 - 5:
                to.mkdir(exist_ok=True)
                shutil.copy2(path, to / name)
                copied.append(name)
        self.report["records_copied"] = copied
        self.say(f"this run's records copied to {to}: {', '.join(copied) or 'none'}")

    def write_report(self, complete: bool) -> None:
        """runs/<stamp>/launch.json as things stand; complete is False until the second look is done. records_written:
        the files of the watchers' folder (self.out) written since the start, by their path in the records folder."""
        records = {}
        for path in sorted(self.out.iterdir()) if self.out.is_dir() else []:
            if path.is_file() and self.wall0 and path.stat().st_mtime >= self.wall0 - 5:
                records[path.relative_to(self.records).as_posix()] = path.stat().st_size
        conditions = self.records / str(self.report.get("conditions"))
        if self.report.get("conditions") and conditions.is_file():
            records[conditions.name] = conditions.stat().st_size
        self.report["records_written"] = records
        self.report["blockers"] = self.blockers
        self.report["complete"] = complete
        (self.run / "launch.json").write_text(json.dumps(self.report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        self.say(f"{self.run / 'launch.json'}" + ("" if complete else " (the second look is not done yet)"))

    def settled(self, reg_before: dict, reg_diff_after: list, own_before: dict, own_after: dict) -> None:
        """The second look, --settle-seconds after the game ended: what another program does on the game's exit comes
        later than the first look (NvBackend: up to a minute later). The registry and the owner's profile again; their
        blockers go into the note before the list becomes the last look."""
        wait = (self.game_end or time.monotonic()) + self.settle_seconds - time.monotonic()
        if wait > 0:
            self.say(f"waiting {wait:.0f} s, until {self.settle_seconds:.0f} s after the game ended, for the second look")
            time.sleep(wait)
        reg_settled = self.reg_export("reg_settled.reg")
        changes = [change for change in reg_changes(reg_before, reg_settled) if (change[0], change[4]) not in reg_diff_after]
        later = [(key, what) for key, _, _, _, what in changes]
        self.report["registry_differences_settled"] = [f"{key}: {what}" for key, what in later]
        accepted, other = registry_findings(changes)
        self.log_quotes("at the second look", accepted)
        for key, what in other:
            self.say(f"registry, second look: {key}: {what}")
            self.blockers.append(registry_blocker(key, what, later=True))
        self.say(f"registry, second look: {len(later)} differences the first look did not see" if later else
                 "registry, second look: no difference the first look did not see")
        self.look_at_display("at the second look")
        own = PROFILE_ROOT / OWN_PROFILE
        own_settled = snapshot(own)
        self.take_preferences("settled")
        all_later = snapshot_diff(own_after, own_settled)
        later_own = self.owner_changes("settled", "after", own_after, own_settled)
        self.report["owner_profile_settled"] = {"files": len(own_settled), "digest": snapshot_digest(own_settled),
                                                "seconds_after_the_game_ended": round(time.monotonic() - self.game_end, 1) if self.game_end else None,
                                                "differences_since_the_first_look": all_later,
                                                "differences_since_before": snapshot_diff(own_before, own_settled)}
        self.say(f"the owner's profile {own}, second look: " + ("as at the first look" if not all_later else
                                                                f"{len(later_own)} CHANGES since the first look" if later_own else
                                                                f"only its {OWNER_PREFERENCES} changed since the first look (logged)"))
        if later_own:
            self.blockers.append(f"the owner's profile changed after the first look after the run: {later_own[:10]}")
        self.write_note("the second look is done; launch.json is not yet complete")
        self.look_at_profile("settled", own_settled)

    def look_at_display(self, when: str) -> None:
        """The display mode read once more, against the reading before the launch: another is a blocker."""
        now = display_modes()
        first = self.display.first if self.display is not None else None
        self.report.setdefault("display_mode", {})[when] = now
        self.say(f"display mode: {now} {when} (" + ("unchanged" if now == first else "no reading before the launch to compare with"
                                                   if first is None else "CHANGED") + ")")
        if first is not None and now != first:
            self.blockers.append(f"the desktop's display mode {when} is {now}, not {first} as before the launch")

    def write_conditions(self) -> Path:
        """<records>/conditions_<stamp>.json: the conditions the run's records were made under (the module text,
        WINDOWED, AND THE DISPLAY MODE), from the launcher's own readings and the run's records."""
        def lines_of(path: Path) -> list[str] | None:
            return path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else None

        moved = self.run / "profile"
        game_prefs = (moved if moved.is_dir() else PROFILE_ROOT / RUN_PROFILE) / PREFERENCES
        if game_prefs.is_file():
            values = preference_values(game_prefs.read_bytes().decode("latin-1"))
            at_exit = {"path": str(game_prefs), "sha256": file_sha256(game_prefs),
                       "lines": {name: values[name] for name in DISPLAY_PREFERENCES if name in values}}
        else:
            at_exit = f"no {game_prefs}"
        windows, d3d = lines_of(self.out / "original_windows.txt"), lines_of(self.out / "original.txt")
        found_windows = window_conditions(windows) if windows is not None else None
        swap = swap_chain_conditions(d3d) if d3d is not None else None
        display = self.report.get("display_mode") or {}
        summary = [f"display mode {display.get('before')} before the launch, "
                   + ("unchanged during the run" if display.get("readings") and not display.get("changed") else
                      f"CHANGED during the run: {display.get('changed')}" if display.get("changed") else "not read during the run")
                   + f" ({display.get('readings', 0)} readings), {display.get('after the run')} after it, {display.get('at the second look')} at the second look"]
        if swap is not None:
            summary.append(f"swap chain: Windowed= asked {', '.join(swap['windowed_asked']) or 'not in the record'}, made "
                           f"{', '.join(swap['windowed_made']) or 'not in the record'}; SetFullscreenState(TRUE) called "
                           f"{len(swap['set_fullscreen_true'])} times; {'windowed' if swap['windowed'] else 'NOT windowed throughout'}")
        for w in found_windows or []:
            summary.append(f"window {w['window']}: {'WS_POPUP' if w['popup'] else 'no WS_POPUP'}, {'WS_CAPTION' if w['caption'] else 'no WS_CAPTION'}, "
                           f"client {w['client']}, dpiawareness {w['dpiawareness']}, dpi {w['dpi']}")
        body = {"run": self.stamp, "mode": self.mode, "reference": self.reference, "records": str(self.out), "summary": summary,
                "command_line": subprocess.list2cmdline(command(self.exe)), "cwd": str(self.exe.parent),
                "environment_variables_handed_on": len(os.environ), "build": self.report.get("build"), "display_mode": display,
                "preferences_written": {"path": str(PROFILE_ROOT / RUN_PROFILE / PREFERENCES), "lines": list(WINDOWED),
                                        "sha256": hashlib.sha256(self.preferences).hexdigest(), "read_back": self.report.get("preferences_read_back")},
                "windows": found_windows if found_windows is not None else f"no {self.out / 'original_windows.txt'}",
                "foreground": display.get("foreground"),
                "swap_chain": swap if swap is not None else f"no {self.out / 'original.txt'}",
                "run_profile_at_start": self.report.get("run_profile_at_start"),
                "run_profile_at_end": (self.report.get("run_profile") or {}).get("files"),
                "preferences_at_exit": at_exit, "owner_preferences": self.owner_line, "loading_screen_quotes": self.quotes_line,
                "blockers": self.blockers}
        path = self.records / f"conditions_{self.stamp}.json"
        path.write_text(json.dumps(body, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        self.report["conditions"] = path.name
        for line in summary:
            self.say(f"conditions: {line}")
        self.say(f"written {path}")
        return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("verb", nargs="?", choices=("menu", "replay", "battle", "manifest"),
                    help="menu: one launch to the main menu; replay, battle: one launch that logs ticks (module text); "
                         "manifest: rewrite the records folder's MANIFEST.tsv (without a verb: --check)")
    ap.add_argument("--replay", type=Path, help="replay: the .replay file to play (copied as det_input.replay)")
    ap.add_argument("--battle", default="script\\py_pydna\\py_battle.xml", help="battle: the battle to start (game_startup_mode battle)")
    ap.add_argument("--ticks", type=int, help="replay, battle: DUMP_TICKLOGS, the ticks to log; the game is ended after the last")
    ap.add_argument("--after-ticks-seconds", type=float, default=30.0, help="replay, battle: end the game this long after the last tick log")
    ap.add_argument("--check", action="store_true", help="the pre-flight checks only; nothing is started")
    ap.add_argument("--exe", type=Path, default=EXE, help="the Rome2.exe to start; refused unless it and its empire.retail.dll are the pinned ones")
    ap.add_argument("--records", type=Path, default=STATE,
                    help=f"the records folder (default {STATE}); the stop note and the last look are kept in {STATE} whatever it names")
    ap.add_argument("--reg-backup", type=Path, help="a folder that also gets the registry export made before the launch")
    ap.add_argument("--max-seconds", type=float, default=600.0, help="end the game this long after its start, menu or not")
    ap.add_argument("--menu-seconds", type=float, default=30.0, help="end it this long after the menu line")
    ap.add_argument("--close-seconds", type=float, default=90.0, help="wait this long after WM_CLOSE before taskkill")
    ap.add_argument("--monitor-seconds", type=float, default=900.0, help="wait this long for the monitor's records after the game ended")
    ap.add_argument("--settle-seconds", type=float, default=SETTLE_SECONDS,
                    help="the second look at the registry and the owner's profile, this long after the game ended (NvBackend acts on an exit up to 60 s late)")
    ap.add_argument("--reference", action="store_true",
                    help="menu: write the records to the records folder's top level, the rungs' reference, as well (module text, WHERE THE RECORDS GO)")
    ap.add_argument("--lock-wait", type=float, help="give up, exit code 3, when the machine is not free within this many seconds (default: no limit)")
    args = ap.parse_args(argv)
    if args.settle_seconds < SETTLE_SECONDS:
        ap.error(f"--settle-seconds is at least {SETTLE_SECONDS:.0f}: NvBackend looks at the process list once a minute")
    if args.reference and args.verb != "menu":
        ap.error("--reference is for menu: only a launch to the menu is the rungs' reference")
    records = args.records.resolve()
    if args.verb == "manifest":
        print(f"written {write_manifest(records)}")
        return 0
    lines = None
    if args.verb in ("replay", "battle"):
        if not args.ticks or args.ticks < 1:
            ap.error(f"{args.verb} needs --ticks N (DUMP_TICKLOGS): the game is ended after the last tick log")
        if args.verb == "replay" and not (args.replay and args.replay.is_file()):
            ap.error("replay needs --replay FILE, an existing .replay file")
        lines = battle_ticks.switches(args.ticks, args.verb == "replay", args.battle)
    if args.check or not args.verb:
        refusals, notes = checks(args.exe, records, False, waiting=True)
        for note in notes:
            print(f"ok      {note}")
        for refusal in refusals:
            print(f"REFUSED {refusal}")
        print("elevated prompt: " + ("yes" if elevated() else "NO (a launch needs one)"))
        print("run_original: " + ("a launch would be refused" if refusals else "a launch would start") + "; nothing was started")
        return 1 if refusals else 0
    records.mkdir(parents=True, exist_ok=True)
    STATE.mkdir(parents=True, exist_ok=True)
    launch = Launch(args.exe, records, args.reg_backup, args.max_seconds, args.menu_seconds, args.close_seconds, args.monitor_seconds,
                    args.settle_seconds, args.verb, lines, args.replay.resolve() if args.verb == "replay" else None, args.ticks or 0,
                    args.after_ticks_seconds, args.reference, args.lock_wait)
    launch.report["launcher_arguments"] = list(sys.argv[1:] if argv is None else argv)  # this launcher's own, to repeat the run
    return launch.go()


if __name__ == "__main__":
    sys.exit(main())
