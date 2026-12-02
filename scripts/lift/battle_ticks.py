"""Gameplay identity: run a session of the game in the live x64 build and compare its per-tick sync logs.

The engine keeps its own per-tick fingerprint of the battle simulation: a sync logger (global 0x11f843f4, entry
0x10c87f30) sums a few entries every tick (player and setup checksums at tick 0, the x/z position bits of every
squad from SQUAD::update, MANAGER::set_battle_phase). DUMP_TICKLOGS <n> writes tick k < n of it to
logs\\sync_logger_tick_<k>.txt (_replay.txt when a replay plays), and replay playback compares the recorded sum of
every tick with the simulated one, writing logs\\replay_desync.txt at the first mismatch (0x10306a90; a mismatch
at tick 0 switches the check off without a report, 0x102d7dfc). Only squad positions and the phase feed the sum:
a difference in anything else shows once it moves a squad.

    python scripts/lift/battle_ticks.py run <label> [--mode MODE] [--mode-arg WORDS] [--ticks N] [--battle XML | --replay FILE]
                                         [--set NAME=VALUE ...] [--click F:X,Y] [--input EVENTS] [--screenshots F,F,...]
                                         [--stop-on-line REGEX ...] [--stop-after SPEC[+S]] [--save-replay] [--native [0|1]]
                                         [--native-capture FILE]
                                         [--max-frames N] [--limit S] [--lock-wait S] [--exclusive] [--live-args ARGS] [--report]
                                         [--exe PATH] [--last-frame] [--survey] [--profile-from LABEL] [--windowed]
    python scripts/lift/battle_ticks.py compare <dir A> <dir B> [--record PATH]
    python scripts/lift/battle_ticks.py phases <dir>
    python scripts/lift/battle_ticks.py bench <run dir> [--from-tick N]

run: live.exe gives entry_point an empty command line, so the switches go in the run's fresh copy of the build's
profile (an empty one when the build has none yet; with --profile-from LABEL, of run LABEL's profile folder, the
saves it wrote among it: summary.json's "profile_from" names that run, the save_games and replays files of the copy
by SHA-256 and how many tick logs the copy left out). The copy leaves out the engine's tick logs and desync report,
which an earlier run wrote (its ticks/ keeps them): the run's watch and its ticks/ take every one in the profile as
the run's. The switches go there as scripts\\user.script.txt (read after preferences.script.txt):
    constant_random_seed true;              battle seed 0x6394 instead of timeGetTime() (0x10caec30); not in front_end
    ALWAYS_SAVE_BATTLE_REPLAY true;         with --save-replay: replays\\battle_live.replay, written as it plays
    DUMP_TICKLOGS N;                        with --ticks N
    force_exit_after_battle true;           in the modes that start a battle (BATTLE_MODES), unless --no-force-exit
    game_startup_mode <MODE> <WORDS>;       not in front_end, the mode the game starts in without one (0x100e3202)
    NAME VALUE;                             each --set NAME=VALUE, last
--windowed also writes scripts\\preferences.script.txt as every launch of the original has it (WINDOWED, the one line
"gfx_fullscreen false;"; run_original.py's module text), and ticks_provenance.json's preferences_at_start says it in
the original's words (preferences_at_start()), so that a compare with the original's ticks starts on the same
preferences; without it the profile's own file (or none) is the run's.
force_exit_after_battle is a command (0x1000df30 registers it with the handler 0x10189e80, which reads a true/false word
into the byte 0x11afa8e4) whose help text is "Exit from battle after it is finished without showing results screen.
Useful for automated replay runs." (0x117474e0). The battle manager's phase update 0x101b35f0 reads the byte in phase C
(Complete): set, it goes on to phase D (0x101b3aca-0x101b3ad3).
--mode is one of MODES, start-up modes the image's start-up function 0x100e6f50 compares the mode word with: battle
(0x100e71dc; benchmark joins its call 0x100e5ab0 with a 1 pushed, 0x100e73b0), battle_logger (0x100e7265), replay (0x100e730a), campaign (0x100e71a8),
campaign_load (0x100e7372, the save at +0x60 handed to 0x106c5640 at 0x100e7492) and front_end (0x100e7296). The
command's handler 0x100e7c20 keeps the mode word at +0x4c of the launch options and the next word at +0x60
(0x100e7d40-0x100e7d51); battle_logger reads two values before it (0x100e7c93, 0x100e7ca4), replay a flag word after it
(loop_replay, continue_past_replay_end). --mode-arg is those words as the switch line carries them: by default battle's
is --battle, battle_logger's "0 false" and --battle, and replay's det_input, with --replay FILE copied to
replays\\det_input.replay; the other modes have none. battle_logger's words are N FLAG BATTLE. N is read as a number
into +0x5c (0x11346530); when it is not 0, the battle's set-up 0x102d6f50 keeps it as a count and appends
"TEST_AI_BUILD LAUNCHED" to output_test_ai_build.txt in the game's current directory, which live.exe sets to the game
folder (0x102d764c-0x102d769c), and 0x102fc5ef takes the count down and sets up another battle while it is above 0
(0x102fc60e-0x102fc6a8), so switches() refuses an N other than 0. FLAG is a true/false word, read by 0x11346830 as the bool switches are (it sets
three flags at 0x100e7cb0-0x100e7ccc when [0x119f3478] is set; what they do is not established). Its handler 0x100e5f50
makes its two players with 0x100df640 as battle's 0x100e5ab0 does, with "AI 1" and "AI 2" (0x1173fdf4, 0x1173fe00)
for "Lee" and "CPU": 0x100df640 stores its third argument as a byte at +0x10 of the player record and its complement
at +0x2c; battle passes 1 for "Lee" and 0 for "CPU", battle_logger 0 for both. That the byte makes a player the
person's is not established from the image.
campaign's is the folder of data/campaigns/<folder>/startpos.esf (main_rome: Rome's grand campaign). campaign_load's
is a save's file name: the load object 0x100e7492 makes (0x106c5640: the name at +4, its 8th argument, 0, at +0x44)
hands it to 0x106ba2e0 (0x106c59e3) with no campaign folder, that byte and its last argument 0, and 0x106ba2e0 then
takes a name with no / or \\ as a file of the save_games folder (0x106ba8c4-0x106ba8ee: 0x10121350 with type 0, the folder, the name, and .save
(0x117453d0) after it unless the name ends with it, 0x101213ab-0x101214ea) and any other as a path. The game's
end-of-turn autosave is save_games\\auto_save.save: --mode campaign_load --mode-arg auto_save --profile-from LABEL loads
the one run LABEL wrote (2026-12-01, t3_load from t2_end_turn).
A battle waits in deployment until "Start Battle" is pressed: --click F:X,Y clicks it at presented frame F, X,Y in
pixels of the game window's client area as live.exe sees it (in a 3840x2160 one the button is at 1920,147; a
live.exe that Windows scales for DPI sees a smaller one, so F:1920,147@3840x2160 names the size they are in).
--input EVENTS adds more of live.exe's scripted events after the click (its usage text has the format: keys such
as F:key:ESCAPE, mouse buttons, on:TEXT to wait for a log line). Frames are not ticks (host clocks pace the model),
so two live runs with the same click can start the battle at different ticks; a replay is what repeats one battle
exactly.
--screenshots F,F,... saves the frames presented as F to shots/frame_<F>.bmp (an entry onK+F: F frames after the line
of --input's K-th on: entry came, shots/frame_onK+F.bmp; at most 48 entries); --last-frame the frame presented as
the run is made to end (--stop-after, the stop file, --limit) to shots/last_frame.bmp. --stop-after SPEC[+S] is
live.exe's: the run ends S seconds after a probe built into lifted.dll is first executed, or after the game first logs
a line holding log:TEXT. --survey is live.exe's with build_live.py's table: an import without a shim returns 0 and the
run goes on; summary.json's "survey" lists them in first-call order, and such a run is never clean (what follows the
first of them did not happen in the real program). live.exe lists them only in its report: for a --survey run whose
log has not the report (killed, or live.exe crashed) "survey" is null, not known, and the run is not clean.
The run ends as the game ends it (its own quit: live.exe reports entry_point returned, or the guest's ExitProcess),
or cleanly from outside: once tick N-1 is logged or a line of live.exe's output matches a --stop-on-line expression,
the driver creates the stop file live.exe was given (--stop-file), and live.exe prints its report and exits within a
second; live.exe itself ends it after --limit seconds (--max-seconds) or --max-frames frames (0: no limit), or S
seconds after a probe built into lifted.dll is first executed or the game first logs a line holding TEXT
(--stop-after ADDR+S or log:TEXT+S, live.exe's own option: an end for a run that reaches what it was for). When
neither output nor a new tick log has come for --stall seconds, every guest thread is dumped (guest_threads.py) and
the run killed; so is a run that the stop file has not ended in STOP_GRACE seconds, or that outlives --limit by
KILL_GRACE seconds. The run waits for this checkout's lock and then for a live-run slot (scripts/lift/live_lock.py),
each at most --lock-wait seconds when given: exit code 3, with nothing run, when one is not free in time. The slot is a
shared one (an ordinary run may share the machine with other ordinary runs, the owner's decision of 2026-12-01) unless
--exclusive takes every slot: a run whose tick or frame rates are a speed figure (bench) has the machine to itself.
summary.json's live_slot says which the run had.
Output: generated/lifted/battle_ticks/<label>/ run.txt (run_log.py: as it comes, then stdout and stderr),
line_times.tsv, summary.json (the verdict, live.exe's exit code, its REACHED, STOP, [exit], [launcher], [module] and
display mode lines, each probe's first hit and count, the frames presented, the tick logs and their phase timeline, the
files the game wrote into the run's profile, the screenshots), ticks/, replays/ (the profile's replays at the end but
those its copy brought unchanged), shots/, stall_dump_*.txt. Exit 0 for a run that
ended as the game or the driver ended it, 1 for a STOP, a kill, a changed display mode or the engine's desync report.
The driver prints the launcher's lines (compatibility layer, environment variables handed on, whether live.exe was
given the right to take the foreground window). Every 3 s from the first tick log on it looks whether the foreground
window is live.exe's; summary.json ("foreground") and ticks_provenance.json say at how many looks it was and from which
second of the run (line_times.tsv's times, within milliseconds) it was in front or behind (frame and tick rates of a
window in the background are not comparable); summary.json's started_at is the wall-clock time of live.exe's start.
--live-args passes more arguments to live.exe (with "--import-times F" its report times the imports from frame F on).
--native 0 runs live.exe with the native stand-ins of port/native/ off (live.exe --native 0; on is the default, and
--native alone says it); --native-capture FILE records sampled calls at their entries (scripts/lift/verify_native.py).
The launcher hands live.exe this process's environment unchanged.
--report is kept for the commands that name it: every run now ends at the last tick through the stop file, so run.txt
ends with live.exe's report (frames, frames in the background, imports called). --exe PATH runs a live.exe that lies
beside its own lifted.dll and image.bin (a build saved elsewhere, so that runs of two builds can alternate without a
rebuild) instead of this checkout's; the profile is still this checkout's, and summary.json names the exe.

compare: ticks both sides logged, how many are identical, and the first differing tick and entry. Exit 1 on a
difference. Tick 0 is named on a line of its own (a tick-0 mismatch switches the engine's own replay check off), and
so is a replay_desync.txt beside either side's tick logs. Then each side's conditions, from the run's profile folder
beside its ticks/ (battle_ticks.py run's <label>/profile/The Creative Assembly/Rome2, run_original.py's
runs/<stamp>/profile) and from ticks/ticks_provenance.json, which both launchers write: the replay played (SHA-256),
the switches of scripts\\user.script.txt (constant_random_seed among them), the packs (the game's logs\\mods.log.txt),
preferences.script.txt at the start, and gfx.log.txt. A difference in the first four, or one not recorded, voids the
comparison: it is printed, and --record says so. --record PATH (compare <original ticks> <lifted ticks>) writes the
result as port/lifted_live/verify_battle.json's form, which milestones.py's battle check reads: both sides'
provenance (the images that wrote the logs) and conditions, the tick counts, tick 0, the first difference, and the
first tick at which MANAGER::set_battle_phase takes a value of 6-A (the conflict phase) on both sides.

phases: the battle's phase timeline, from its MANAGER::set_battle_phase entries: the tick, the value (hex, as the
logs print it) and the name the image gives it (PHASES). Exit 0 when the battle reached Complete (C or D), else 2.

bench: a run's battle timing, the benchmark of a replay: from live.exe's start (summary.json's started_at with the
times of line_times.tsv; for a run.txt with times in front, the launcher's start line in it, or for an older one its
last write) when tick 0, the first frame, the conflict phase (the first MANAGER::set_battle_phase
of 6-A) and the last tick were logged (the tick logs' file times), the conflict phase's ticks a second and its tick
to tick times, the frames a second over the same span from live.exe's [fps] lines, and whether the window was in front.
A run whose summary.json says it had a shared live-run slot (live_slot) is NOT VALID FOR TIMING: other runs may have
shared the machine (exit 1; battle_ticks.py run --exclusive for a speed figure).
"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_lock  # noqa: E402
import provenance  # noqa: E402
import run_archive  # noqa: E402
import run_log  # noqa: E402
from image import GENERATED, IMAGE_PATH, ROOT  # noqa: E402

LIVE = GENERATED / "live"
OUT = GENERATED / "battle_ticks"
HEAD = re.compile(r"LOG FOR TICK (\d+) \(sum ([0-9A-F]+), (\d+) items logged")
ENTRY = re.compile(r"^(\d+): (.*?)\t\t(\S+)\t(\S+)\t(\S+)\t\tLINE (\d+)")
TICK_LOG = re.compile(r"^sync_logger_tick_(\d+)(_replay)?\.txt$")
DESYNC = "replay_desync.txt"
ENGINE_LOGS = ("sync_logger_tick_", "replay_desync")  # the names a run copies from the profile's logs to its ticks/
TICK_PROVENANCE = "ticks_provenance.json"  # in a ticks/ folder: which program wrote these logs, and how it was started

# The phase entry. 0x101acce0 stores its argument at [ecx+0x14] and, when it differs from the value there, passes it
# (push esi at 0x101acd25) with the label "MANAGER::set_battle_phase" (0x1174f8d0) and LINE 0x1e03 to the sync logger
# 0x11f843f4 (call 0x10c87f30 at 0x101acd30): the entry's first value is the new phase, in hex.
PHASE_ENTRY = "MANAGER::set_battle_phase"
# The names the battle script's notifier 0x10222380 passes to 0x102222f0 when one of its one-line predicates holds for
# the dword at +0x14 of the object at [[[this+0x324]+0x68]+0xc0]: value -> (name, predicate, name string). 0x1018ddd0
# holds for 6-A, 8 among them; in its state 5 the notifier tests 0x1018f0b0 (8) and names that VictoryCountdown. That
# the setter's object above is this object is not established from the image here: the offset and the label agree.
# Values no predicate tests (0, 4, B and above D) have no name.
PHASES = {1: ("PrebattleWeather", 0x1018EB50, 0x117574BC), 2: ("PrebattleCinematic", 0x1018EB40, 0x117574D0),
          3: ("Deployment", 0x1018DE90, 0x117574E4), 5: ("Deployment", 0x1018DE90, 0x117574E4),
          **{v: ("Deployed", 0x1018DDD0, 0x117574F0) for v in (6, 7, 9, 10)},
          8: ("VictoryCountdown", 0x1018F0B0, 0x11757508),
          12: ("Complete", 0x1018ECD0, 0x117574FC), 13: ("Complete", 0x1018DB90, 0x117574FC)}
COMPLETE = (12, 13)
CONFLICT = range(6, 11)  # 0x1018ddd0's values; 0x10185780 passes BattleConflictPhaseCommenced on for the same (milestones.py)
# Replays by SHA-256, as the repository's records name them (generated/lifted/battle_ticks/README.txt, the salvage MANIFEST.tsv).
KNOWN_REPLAYS = {"9371485c6b4c1aca53802f814e739f13c2e332f1d2243f141cac8b7670b4eff8":
                 "the Pydna replay (pydna_I.replay: saved by the lifted run I_click of script\\py_pydna\\py_battle.xml, cut off at its 388th tick)"}
# Conditions that void a comparison when they differ or are not recorded on a side; gfx.log.txt is reported only.
VOIDING = ("replay", "switches", "packs", "preferences_at_start")
# The lines of the preferences.script.txt every launch of the original starts with (run_original.py, WINDOWED), and
# --windowed a lifted run's.
WINDOWED = ("gfx_fullscreen false",)
# The start-up modes run takes (module text): each is a mode word 0x100e6f50 compares with.
MODES = ("battle", "battle_logger", "replay", "campaign", "campaign_load", "front_end", "benchmark")
BATTLE_MODES = ("battle", "battle_logger", "replay", "benchmark")  # they start a battle: force_exit_after_battle
DEFAULT_BATTLE = "script\\py_pydna\\py_battle.xml"
REPLAY_NAME = "det_input"  # --replay FILE is copied to replays\det_input.replay
STOP_FILE = "stop.request"  # in the run's folder: live.exe --stop-file
LAST_FRAME = "last_frame.bmp"  # in shots/: live.exe --last-frame, the frame presented as the run is made to end
STOP_GRACE = 60.0  # seconds live.exe has to end once the stop file is there
KILL_GRACE = 120.0  # seconds past --limit before the driver kills live.exe (live.exe's --max-seconds ends it first)
FOREGROUND_EVERY = 3.0  # seconds between the driver's looks at the foreground window, from the first tick log on
SWITCH_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def switches(ticks: int | None, replay: bool = False, battle: str = DEFAULT_BATTLE, save_replay: bool = False,
             mode: str | None = None, mode_arg: str | None = None, extra: tuple[str, ...] | list[str] = (),
             force_exit: bool = True) -> list[str]:
    """The lines of scripts\\user.script.txt for a run (each written with ';' and CRLF); the original's launcher
    (run_original.py) writes the same for a battle or a replay. mode None is replay or battle as `replay` says; extra
    are "NAME VALUE" lines, written last; force_exit False leaves force_exit_after_battle out."""
    mode = mode or ("replay" if replay else "battle")
    if mode not in MODES:
        raise ValueError(f"not a start-up mode: {mode} (one of {', '.join(MODES)})")
    arg = mode_arg if mode_arg is not None else {"battle": battle, "battle_logger": f"0 false {battle}", "replay": REPLAY_NAME}.get(mode)
    if mode == "campaign_load" and not arg:
        raise ValueError("campaign_load needs the save to load (--mode-arg)")
    if mode == "battle_logger" and (arg or "").split()[:1] != ["0"]:
        raise ValueError(f"battle_logger's first word must be 0 (any other count writes output_test_ai_build.txt into the game folder): {arg!r}")
    for text in (arg or "", *extra):
        if ";" in text or "\n" in text or "\r" in text:
            raise ValueError(f"a switch cannot hold ';' or a line break: {text!r}")
    lines = [] if mode == "front_end" else ["constant_random_seed true"]
    if save_replay:
        lines.append("ALWAYS_SAVE_BATTLE_REPLAY true")
    if ticks is not None:
        lines.append(f"DUMP_TICKLOGS {ticks}")
    if mode in BATTLE_MODES and force_exit:
        lines.append("force_exit_after_battle true")
    if mode != "front_end":
        lines.append(f"game_startup_mode {mode} {arg}" if arg else f"game_startup_mode {mode}")
    return lines + list(extra)


def set_lines(settings: list[str] | None) -> list[str]:
    """--set NAME=VALUE ... as switch lines "NAME VALUE"."""
    out = []
    for item in settings or []:
        name, sep, value = item.partition("=")
        if not sep or not SWITCH_NAME.fullmatch(name.strip()) or not value.strip():
            raise ValueError(f"--set takes NAME=VALUE, NAME a switch's name: {item!r}")
        out.append(f"{name.strip()} {value.strip()}")
    return out


def script_bytes(lines: list[str]) -> bytes:
    return "".join(line + ";\r\n" for line in lines).encode("ascii")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def preferences_at_start(written: bytes, lines: tuple[str, ...] | list[str]) -> str:
    """ticks_provenance.json's preferences_at_start for a profile seeded with these preferences lines, the bytes
    written: both launchers (run_original.py, run --windowed) say it in these words."""
    return f"sha256 {hashlib.sha256(written).hexdigest()} ({'; '.join(lines)})"


def tick_logs(d: Path) -> list[Path]:
    """The engine's tick logs and its desync report in a folder, by name."""
    return sorted(f for f in d.iterdir() if f.is_file() and (TICK_LOG.match(f.name) or f.name == DESYNC)) if d.is_dir() else []


def write_tick_provenance(ticks: Path, role: str, processes: list[dict], **extra) -> Path:
    """ticks/ticks_provenance.json: the role (original or lifted), the processes that wrote the logs (as
    provenance.describe_image names them), what else the launcher knows of the run, and the SHA-256 of every tick log
    and desync report in the folder now: a log changed or added later is not vouched for."""
    body = {"role": role, "written": datetime.datetime.now().isoformat(timespec="seconds"), "processes": processes, **extra,
            "records": {f.name: sha256(f) for f in tick_logs(ticks)}}
    path = ticks / TICK_PROVENANCE
    path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return path


def read_tick_provenance(ticks: Path) -> dict | None:
    try:
        return json.loads((ticks / TICK_PROVENANCE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def unvouched(ticks: Path, found: dict) -> str | None:
    """Why the folder's tick logs are not the ones its provenance was written for; None when they are."""
    want, now = found.get("records") or {}, {f.name: sha256(f) for f in tick_logs(ticks)}
    if not want:
        return f"not compared: {TICK_PROVENANCE} in {ticks} vouches for no tick log"
    changed = sorted(name for name in set(want) | set(now) if want.get(name) != now.get(name))
    return f"not compared: {len(changed)} tick logs in {ticks} are not as its {TICK_PROVENANCE} says ({changed[0]}, ...)" if changed else None


def side_refusal(found: dict | None, role: str, live: Path | None) -> str | None:
    """None when a side's provenance (as ticks_provenance.json holds it) is of the role's build: the pinned 2023
    Rome2.exe and empire.retail.dll for the original, the live.exe and lifted.dll in `live` for the lifted side (live
    None: any lifted build); else why the side is not compared. A lifted run never stands for the original."""
    who = "the original game's" if role == "original" else "the lifted run's"
    if not found:
        return f"not compared: {who} tick logs do not say which build wrote them (no {TICK_PROVENANCE})"
    if found.get("role") != role:
        return f"not compared: {who} tick logs are of a {found.get('role') or 'unnamed'} run, not of the {role}"
    processes = found.get("processes") or []
    if not processes:
        return f"not compared: {who} {TICK_PROVENANCE} names no program"
    for p in processes:
        image, dll = p.get("image") or {}, p.get("dll") or {}
        named = f"{image.get('path', '?')} (SHA-256 {(image.get('sha256') or '?')[:16]}, DLL {(dll.get('sha256') or '?')[:16]})"
        if role == "original":
            if str(image.get("path", "")).lower().startswith(provenance.STEAM):
                return f"not compared: the original's tick logs are of {named}, the Steam install, not the pinned 2023 build"
            if image.get("sha256") != provenance.PINNED_EXE_SHA256 or dll.get("sha256") != provenance.PINNED_DLL_SHA256:
                return f"not compared: the original's tick logs are of {named}, not the pinned 2023 build"
        elif live is not None:
            exe, lifted = live / "live.exe", live / "lifted.dll"
            if not (exe.is_file() and lifted.is_file()):
                return f"not compared: no {exe} and {lifted.name} to tie the lifted tick logs to"
            if (image.get("sha256"), dll.get("sha256")) != (provenance.sha256(exe), provenance.sha256(lifted)):
                return f"not compared: the lifted tick logs are of {named}, not this checkout's build"
    return None


def run_profile(ticks: Path) -> Path | None:
    """The game's profile folder of the run that wrote these tick logs: battle_ticks.py run's <label>/profile/The
    Creative Assembly/Rome2, or run_original.py's runs/<stamp>/profile (Rome2_autotest, moved there after the run)."""
    for folder in (ticks.parent / "profile" / "The Creative Assembly" / "Rome2", ticks.parent / "profile"):
        if (folder / "scripts").is_dir() or (folder / "logs").is_dir():
            return folder
    return None


def lines_of(path: Path) -> list[str] | None:
    return path.read_text(encoding="latin1").replace("\r\n", "\n").splitlines() if path.is_file() else None


def conditions(ticks: Path) -> dict:
    """What a side's run was given, as far as its folder and provenance say; None for what is not recorded."""
    found = read_tick_provenance(ticks) or {}
    profile = run_profile(ticks)
    script = lines_of(profile / "scripts" / "user.script.txt") if profile else None
    said = [s.strip() for s in ";".join(script).split(";") if s.strip()] if script is not None else None
    replay = None
    mode = next((s.split(None, 2)[1:] for s in said or [] if s.startswith("game_startup_mode ")), None)
    if mode and mode[0] == "replay" and len(mode) > 1 and profile and (profile / "replays" / f"{mode[1]}.replay").is_file():
        replay = sha256(profile / "replays" / f"{mode[1]}.replay")
    elif mode and mode[0] != "replay":
        replay = "none: game_startup_mode " + " ".join(mode)
    packs = lines_of(profile / "logs" / "mods.log.txt") if profile else None
    prefs = profile / "scripts" / "preferences.script.txt" if profile else None
    return {"profile": str(profile) if profile else None, "replay": replay, "switches": said,
            "packs": hashlib.sha256("\n".join(packs).encode("latin1")).hexdigest() if packs else None,
            "packs_lines": len(packs) if packs else None,
            "preferences_at_start": found.get("preferences_at_start"),
            "preferences_after_run": None if prefs is None else f"sha256 {sha256(prefs)}" if prefs.is_file() else "none",
            "gfx": lines_of(profile / "logs" / "gfx.log.txt") if profile else None,
            "game_arguments": found.get("game_arguments")}


def condition_differences(a: dict, b: dict) -> tuple[list[str], list[str], list[str]]:
    """(differences, conditions not recorded on a side, other differences to report) between two sides' conditions.
    A difference voids a comparison; one not recorded leaves it not established."""
    different, unrecorded, others = [], [], []
    for key in VOIDING:
        x, y = a.get(key), b.get(key)
        if x is None or y is None:
            unrecorded.append(f"{key}: not recorded for " + " or ".join(s for s, v in (("A", x), ("B", y)) if v is None)
                              + (f" (preferences.script.txt after the run: A {a.get('preferences_after_run')}, B {b.get('preferences_after_run')})"
                                 if key == "preferences_at_start" else ""))
        elif x != y:
            different.append(f"{key}: A {x} | B {y}")
    if a.get("gfx") != b.get("gfx"):
        others.append(f"gfx.log.txt: A {a.get('gfx')} | B {b.get('gfx')}")
    if a.get("game_arguments") != b.get("game_arguments"):
        others.append(f"the game's command line arguments: A {a.get('game_arguments')} | B {b.get('game_arguments')}")
    return different, unrecorded, others


def foreground_pid() -> int:
    """The process id of the foreground window's owner, 0 when there is no foreground window."""
    user32 = ctypes.WinDLL("user32")
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    pid = ctypes.c_uint32(0)
    window = user32.GetForegroundWindow()
    if window:
        user32.GetWindowThreadProcessId(ctypes.c_void_p(window), ctypes.byref(pid))
    return pid.value


def not_run(label: str, error: TimeoutError) -> int:
    """--lock-wait passed: the checkout's lock or a live-run slot was not free in time."""
    print(f"battle_ticks.py run {label}: not run: {error}")
    return 3


def run(args: argparse.Namespace) -> int:
    exe = Path(args.exe).resolve() if getattr(args, "exe", None) else LIVE / "live.exe"
    absent = [p.name for p in (exe, exe.with_name("lifted.dll"), exe.with_name("image.bin")) if not p.is_file()]
    if exe.name.lower() != "live.exe" or absent:
        print(f"--exe {exe}: not a live.exe beside its lifted.dll and image.bin" + (f" ({', '.join(absent)} absent)" if absent else ""))
        return 2
    lock_wait = getattr(args, "lock_wait", None)
    try:
        live_lock.checkout_lock(f"battle_ticks.py run {args.label}", timeout=lock_wait)  # this checkout's live.exe and profile; before the slot
    except TimeoutError as error:
        return not_run(args.label, error)
    # The checkout's commit and whether tracked files other than the records differ from it, read once its lock is held:
    # no build changes live.exe or lifted.dll from here on, while the slot wait and the run may last long enough for an
    # edit or a commit (summary.json's source_commit and source_changed).
    head, changed = run_archive.commit(ROOT, run_archive.RECORDS)
    source = LIVE / "profile"
    if args.profile_from is not None:
        source = OUT / args.profile_from / "profile"
        if args.profile_from == args.label or not source.is_dir():
            raise SystemExit(f"--profile-from {args.profile_from}: no profile of another run at {source}")
    run_dir = OUT / args.label
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    profile = run_dir / "profile"
    left_out = seed_profile(source, profile)
    if left_out:
        print(f"{args.label}: {left_out} tick logs and desync reports of an earlier run in {source} left out of the run's profile")
    rome2 = profile / "The Creative Assembly" / "Rome2"
    carried = replays_in(rome2)
    prefs = rome2 / "scripts" / "preferences.script.txt"
    if getattr(args, "windowed", False):
        prefs.parent.mkdir(parents=True, exist_ok=True)
        prefs.write_bytes(script_bytes(list(WINDOWED)))
        prefs_at_start = preferences_at_start(prefs.read_bytes(), WINDOWED)
    else:
        prefs_at_start = f"sha256 {sha256(prefs)} (from {source})" if prefs.is_file() else "none"
    mode = args.mode or ("replay" if args.replay else "battle")
    if args.replay and mode != "replay":
        raise SystemExit("--replay FILE is for --mode replay")
    if mode == "replay" and not args.replay and args.mode_arg is None:
        raise SystemExit("--mode replay plays --replay FILE (or a replay the profile has, named by --mode-arg)")
    try:
        lines = switches(args.ticks, mode == "replay", args.battle, args.save_replay, mode, args.mode_arg, set_lines(args.set),
                         force_exit=not getattr(args, "no_force_exit", False))
    except ValueError as error:
        raise SystemExit(str(error)) from None
    if args.replay:
        (rome2 / "replays").mkdir(parents=True, exist_ok=True)
        shutil.copy2(args.replay, rome2 / "replays" / f"{REPLAY_NAME}.replay")
        carried.pop(f"{REPLAY_NAME}.replay", None)  # the launcher's, kept in replays/ as before
    (rome2 / "scripts").mkdir(parents=True, exist_ok=True)
    (rome2 / "scripts" / "user.script.txt").write_bytes(script_bytes(lines))
    profile_before = profile_files(profile)
    stop_file = run_dir / STOP_FILE
    cmd = [str(exe), "--image", str(exe.with_name("image.bin")), "--game-dir", str(IMAGE_PATH.parent),
           "--profile", str(profile), "--max-insns", "0", "--max-frames", str(args.max_frames),
           "--max-seconds", str(int(args.limit)), "--stop-file", str(stop_file)]
    events = ([args.click.replace(":", ":click:", 1)] if args.click else []) + ([args.input] if args.input else [])
    if events:
        cmd += ["--input", ";".join(events)]
    if getattr(args, "stop_after", None):
        cmd += ["--stop-after", args.stop_after]
    shots = screenshot_paths(args.screenshots, run_dir / "shots")
    if shots or args.last_frame:
        (run_dir / "shots").mkdir()
    if shots:
        cmd += ["--screenshots", ";".join(f"{f}:{p}" for f, p in shots.items())]
    if args.last_frame:
        cmd += ["--last-frame", str(run_dir / "shots" / LAST_FRAME)]
    if args.survey:
        cmd += ["--survey", str(survey_table())]
    cmd += args.live_args.split() if getattr(args, "live_args", None) else []
    cmd += ["--native", args.native]  # live.exe's option, not an environment variable: the guest gets live.exe's environment
    if getattr(args, "native_capture", None):
        cmd += ["--native-capture", str(Path(args.native_capture).resolve())]
    env = None  # this process's environment, unchanged
    print(run_log.launcher_line(exe, env))
    try:
        slot = live_lock.acquire(f"live.exe (battle_ticks.py run {args.label})", timeout=lock_wait,
                                 exclusive=getattr(args, "exclusive", False))  # released after the run, or at exit
    except TimeoutError as error:
        return not_run(args.label, error)
    try:
        modes_before = run_log.desktop_modes()
        watch = Watch(run_dir, rome2 / "logs", stop_file, ticks=args.ticks, stop_lines=args.stop_on_line or [], stall=args.stall)
        try:
            code, out, err = run_log.run(cmd, run_dir / "run.txt", cwd=exe.parent, env=env, timeout=args.limit + KILL_GRACE,
                                         started=watch.started, times=watch.times)
        except subprocess.TimeoutExpired:
            code, out, err = watch.over(args.limit + KILL_GRACE)
        result = watch.result(code, out, err)
        modes_after = run_log.desktop_modes()
    finally:
        slot.release()
    collect(rome2, run_dir, carried)
    write_tick_provenance(run_dir / "ticks", "lifted", [provenance.describe_image(exe, result["pid"], 64)], command=cmd,
                          game_arguments=[], native=args.native == "1", preferences_at_start=prefs_at_start, verdict=result["verdict"],
                          foreground=result["foreground"])
    summary = summarize(result, run_dir, mode=mode, switch_lines=lines, command=cmd, shots=shots,
                        display_change=run_log.display_mode_change(result["out"] + result["err"], modes_before, modes_after),
                        profile_before=profile_before)
    own = exe.resolve() == (LIVE / "live.exe").resolve()  # --exe: a build saved elsewhere, not this checkout's commit
    summary.update(log_sha256=sha256(run_dir / "run.txt"), live_exe_sha256=provenance.sha256(exe),
                   lifted_dll_sha256=provenance.sha256(exe.with_name("lifted.dll")), source_commit=head if own else None,
                   source_changed=changed if own else None, exe=str(exe), started_at=result["started_at"],
                   foreground=result["foreground"], live_slot=slot.mode)
    if args.profile_from is not None:
        summary["profile_from"] = profile_from(args.profile_from, profile_before, left_out)
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"{args.label}: {summary['verdict']} at {summary['seconds']:.0f} s, live.exe exit code {summary['exit_code']}, "
          f"{summary['tick_logs']} tick logs" + (", REPLAY DESYNC reported by the engine" if summary["desync"] else ""))
    for line in summary["stop"] + summary["end"]:
        print(f"  {line}")
    print(f"  {result['foreground']}")
    if summary["display_mode_changed"]:
        print(f"  DISPLAY MODE CHANGED: {summary['display_mode_changed']}")
    print(f"  {run_dir}")
    return 0 if summary["clean"] else 1


def seed_profile(source: Path, profile: Path) -> int:
    """A run's profile folder at its start: a copy of source (the build's profile, or --profile-from's run's), or an
    empty folder when there is none, without the engine's tick logs and desync report (ENGINE_LOGS). An earlier run
    wrote those, while the run's Watch and collect() take every one in the profile as the run's: copied, run LABEL's
    sync_logger_tick_<N-1>.txt would stop a run given --ticks N at the Watch's first look. Returns how many were left out."""
    left = []

    def engine_logs(folder: str, names: list[str]) -> list[str]:
        out = [n for n in names if n.startswith(ENGINE_LOGS) and os.path.isfile(os.path.join(folder, n))]
        left.extend(out)
        return out

    if source.is_dir():
        shutil.copytree(source, profile, ignore=engine_logs)
    else:  # a lane seeded by robocopy /XD profile (docs/parallel_lanes.md step 3) has none until build_live.py --run
        profile.mkdir()
    return len(left)


def replays_in(rome2: Path) -> dict[str, str]:
    """The files of the profile's replays folder: name -> SHA-256."""
    folder = rome2 / "replays"
    return {f.name: sha256(f) for f in folder.iterdir() if f.is_file()} if folder.is_dir() else {}


def collect(rome2: Path, run_dir: Path, carried: dict[str, str]) -> None:
    """After the run: the engine's tick logs and desync report in the profile's logs folder to ticks/ (seed_profile left
    none of an earlier run there), and to replays/ the profile's replays but those carried (replays_in at the start)
    that are unchanged: those another run or the build left, not this run's."""
    for sub, dst in (("logs", run_dir / "ticks"), ("replays", run_dir / "replays")):
        dst.mkdir(exist_ok=True)
        if (rome2 / sub).is_dir():
            for f in (rome2 / sub).iterdir():
                if f.is_file() and (f.name.startswith(ENGINE_LOGS) if sub == "logs" else carried.get(f.name) != sha256(f)):
                    shutil.copy2(f, dst / f.name)


def survey_table() -> Path:
    """--survey: build_live.py's table of the stdcall argument bytes of Win32 functions (made once, from the SDK)."""
    import build_live  # noqa: PLC0415 (the compiler's environment, only for a survey)
    return build_live.stack_bytes_table()


def screenshot_paths(frames: str | None, folder: Path) -> dict[int | str, Path]:
    """--screenshots F,F,...: frame -> folder/frame_<F>.bmp. An entry onK+F (live.exe's) is F frames after the line of
    --input's K-th on: entry came: "onK+F" -> folder/frame_onK+F.bmp."""
    out: dict[int | str, Path] = {}
    for word in (frames or "").replace(";", ",").split(","):
        word = word.strip()
        if not word:
            continue
        relative = re.fullmatch(r"on([1-9]\d*)\+(\d+)", word)
        if relative is not None:
            out[f"on{int(relative.group(1))}+{int(relative.group(2))}"] = folder / f"frame_on{int(relative.group(1))}+{int(relative.group(2))}.bmp"
            continue
        if not word.isdigit() or int(word) == 0:
            raise SystemExit(f"--screenshots takes presented frame numbers from 1, or onK+F: {word!r}")
        out[int(word)] = folder / f"frame_{int(word)}.bmp"
    return out


class Watch:
    """The driver's watch over a run of live.exe given --stop-file stop_file, whose output run_log.run writes to run.txt
    and line_times.tsv in run_dir (started=watch.started, times=watch.times). It creates the stop file once tick
    ticks-1 is in logs or a line matches one of stop_lines, kills the run when the stop file has not ended it in
    STOP_GRACE s, and dumps the guest threads and kills it when neither a line nor a new tick log has come for stall s.
    From the first tick log on it looks every FOREGROUND_EVERY s whether the foreground window is live.exe's."""

    def __init__(self, run_dir: Path, logs: Path, stop_file: Path, *, ticks: int | None, stop_lines: list[str], stall: float,
                 poll: float = 1.0):
        self.run_dir, self.logs, self.stop_file, self.ticks, self.stall, self.poll = run_dir, logs, stop_file, ticks, stall, poll
        self.patterns = [re.compile(p) for p in stop_lines]
        self.last_tick = None if ticks is None else {f"sync_logger_tick_{ticks - 1}.txt", f"sync_logger_tick_{ticks - 1}_replay.txt"}
        self.times = run_dir / "line_times.tsv"
        self.verdict = self.requested = self.killed = self.pid = self.thread = None
        self.done = threading.Event()
        self.t0 = time.monotonic()
        self.t_start = self.started_at = self.looked = None  # live.exe's start (monotonic, wall clock); the last look
        self.looks, self.front = 0, 0
        self.changes: list[tuple[float, bool]] = []  # (second of the run, in front) whenever that changed

    def request(self, why: str) -> None:
        if self.requested is None:
            self.verdict, self.requested = why, time.monotonic()
            self.stop_file.write_text(why + "\n", encoding="utf-8", newline="\n")

    def started(self, proc: subprocess.Popen) -> None:
        self.pid = proc.pid
        self.t_start, self.started_at = time.monotonic(), time.time()
        print(run_log.allow_foreground(proc.pid), flush=True)
        self.thread = threading.Thread(target=self.watch, args=(proc,), daemon=True)
        self.thread.start()

    def look(self, pid: int) -> None:
        """One look at the foreground window: is it live.exe's (frame and tick rates behind another are not comparable)."""
        now = time.monotonic()
        front = foreground_pid() == pid
        self.looked, self.looks, self.front = now, self.looks + 1, self.front + front
        if not self.changes or self.changes[-1][1] != front:
            self.changes.append((round(now - (self.t_start or self.t0), 1), front))

    def foreground(self) -> str:
        if not self.looks:
            return "live.exe's window: no look at the foreground window (no tick log came)"
        return (f"live.exe's window in the foreground at {self.front} of {self.looks} looks (every {FOREGROUND_EVERY:.0f} s from "
                "the first tick log); " + ", ".join(f"{'in front' if now else 'behind'} from {t:.1f} s" for t, now in self.changes))

    def watch(self, proc: subprocess.Popen) -> None:
        read, n_ticks, last = 0, -1, time.monotonic()
        while not self.done.wait(self.poll) and proc.poll() is None:
            chunk = b""
            if self.times.is_file():
                with open(self.times, "rb") as f:
                    f.seek(read)
                    chunk = f.read()
            cut = chunk.rfind(b"\n") + 1  # whole lines only
            new, read = chunk[:cut].decode("utf-8", errors="replace"), read + cut
            found = sorted(f.name for f in self.logs.glob("sync_logger_tick_*.txt")) if self.logs.is_dir() else []
            if new or len(found) != n_ticks:  # a battle prints nothing while it runs: a new tick log is a sign of life
                n_ticks, last = len(found), time.monotonic()
            if found and (self.looked is None or time.monotonic() - self.looked >= FOREGROUND_EVERY):
                self.look(proc.pid)
            for row in new.splitlines():
                said = row.split("\t", 2)[-1]
                hit = next((p.pattern for p in self.patterns if p.search(said)), None)
                if hit is not None:
                    self.request(f"line matched /{hit}/: {said.strip()}")
                    break
            if self.last_tick and self.last_tick & set(found):
                self.request(f"reached tick {self.ticks - 1}")
            if self.requested is not None and time.monotonic() - self.requested > STOP_GRACE:
                self.killed = f"the stop file did not end it in {STOP_GRACE:.0f} s"
                run_log.kill_tree(proc)
            elif self.requested is None and time.monotonic() - last > self.stall:
                self.killed = f"no output and no new tick for {self.stall:.0f} s"
                dump_guest_threads(proc.pid, self.run_dir)
                run_log.kill_tree(proc)

    def over(self, limit: float) -> tuple[None, str, str]:
        """run_log.run's timeout: it has killed the run."""
        self.killed = f"over {limit:.0f} s"
        return None, *log_parts(self.run_dir / "run.txt")

    def result(self, code: int | None, out: str, err: str) -> dict:
        """The verdict, the exit code (None when killed), the output, the process id and the seconds. The watch has
        ended first: it reads line_times.tsv, which a caller may move or delete next."""
        self.done.set()
        if self.thread is not None:
            self.thread.join()
        code = None if self.killed else code
        verdict = f"killed: {self.killed}" if self.killed else self.verdict or f"live.exe ended by itself, exit code {code}"
        return {"verdict": verdict, "stop_requested": self.requested is not None, "killed": self.killed, "exit_code": code,
                "out": out, "err": err, "pid": self.pid, "seconds": time.monotonic() - self.t0,
                "started_at": self.started_at, "foreground": self.foreground()}


def drive(cmd: list, run_dir: Path, logs: Path, stop_file: Path, *, ticks: int | None, stop_lines: list[str], stall: float,
          limit: float, cwd: Path | None = None, env: dict | None = None, poll: float = 1.0) -> dict:
    """cmd under a Watch, as run() runs live.exe (run() makes the same calls itself: the live-run slot's coverage test,
    scripts/test_live_launch.py, reads the launch in the function that names live.exe); run_log.run kills it after limit s."""
    watch = Watch(run_dir, logs, stop_file, ticks=ticks, stop_lines=stop_lines, stall=stall, poll=poll)
    try:
        code, out, err = run_log.run(cmd, run_dir / "run.txt", cwd=cwd, env=env, timeout=limit, started=watch.started, times=watch.times)
    except subprocess.TimeoutExpired:
        code, out, err = watch.over(limit)
    return watch.result(code, out, err)


def dump_guest_threads(pid: int, run_dir: Path) -> None:
    """Three dumps of every guest thread, 5 s apart (which threads move): stall_dump_<k>.txt."""
    for k in range(3):
        dump = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "guest_threads.py"), str(pid), "24"],
                              capture_output=True, text=True, errors="replace")
        (run_dir / f"stall_dump_{k}.txt").write_text(dump.stdout + dump.stderr, encoding="utf-8", newline="\n")
        time.sleep(5)


def log_parts(log: Path) -> tuple[str, str]:
    """A killed run's log as run_log.run leaves it: all of it, as stdout."""
    return (log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""), ""


# The lines of live.exe (port/lifted_live/live_main.c) that summary.json keeps, from the first of these marks in a line
# on: not anchored at the line's start, since a runner line printed while the guest's stdout line is unfinished follows
# it on the same line (the front-end run of 2026-12-01 02:09: "...79271ms total, 0MREACHED: guest address 11056dba,
# first at 134.006 s, ..."). Guest text holding "STOP: " would be read as a STOP, which makes a run not clean.
RUNNER_LINE = re.compile(r"REACHED: |STOP: |\[(?:exit|launcher|module|wm|quit)\] |display mode: ")
# live.exe --survey's report: the imports without a shim that returned 0, in first-call order ("  DLL!name xN" rows).
SURVEY = re.compile(r"SURVEY RUN, NOT EXECUTION: [^\n]*\n((?:  \S+![^\n]* x\d+\r?\n)*)")
# The report's lines before and after the place of that list (live_main.c report()). An import without a shim returns
# 0 without a line, so a --survey run's log without both (the run killed, or live.exe crashed) does not say which were.
REPORT = (re.compile(r"static imports with a shim: +\d+ of \d+"), re.compile(r"imports called:"))
LAST_FRAME_SAVED = re.compile(rf"REACHED: saved screenshot [^\n]*?{re.escape(LAST_FRAME)}[ ]\(\d+x\d+ fmt=\d+\) at frame \d+")
PROBE_FIRST = re.compile(r"^REACHED: guest address ([0-9a-f]{8}), first at (\d+\.\d+) s")
PROBE_HITS = re.compile(r"probe hits:[ \t]+(.*)$", re.M)  # the report's counts: "probe hits: 1018583f=2 101857d0=0 ..."
PROBE_COUNT = re.compile(r"\b([0-9a-f]{8})=(-?\d+)")
FRAMES = re.compile(r"frames presented:[ \t]+(\d+)", re.M)
# How a run ended, as live.exe's report says (port/lifted_live/live_main.c): the game's own end, or a limit or stop.
END_LINES = ("REACHED: entry_point returned", "REACHED: guest ExitProcess", "REACHED: process exit", "REACHED: stop file seen",
             "REACHED: stopped", "REACHED: ran ", "REACHED: rendered ", "[exit]", "[launcher]")
GUEST_EXIT = re.compile(r"^REACHED: guest ExitProcess\((\d+)\)")  # live.exe then exits with the guest's code


def runner_lines(text: str) -> list[str]:
    """live.exe's lines that summary.json keeps (RUNNER_LINE), each from its mark on."""
    return [line[m.start():].rstrip("\r") for line in text.splitlines() for m in [RUNNER_LINE.search(line)] if m]


def profile_files(profile: Path) -> dict[str, str]:
    """Every file in a run's profile folder but the engine's tick logs and desync report (ticks/ keeps those): path
    from the folder, with /, -> SHA-256."""
    return {f.relative_to(profile).as_posix(): sha256(f) for f in sorted(profile.rglob("*"))
            if f.is_file() and not (TICK_LOG.match(f.name) or f.name == DESYNC)} if profile.is_dir() else {}


def profile_from(label: str, before: dict[str, str], left_out: int = 0) -> dict:
    """summary.json "profile_from" of a run started from a copy of run `label`'s profile: that run, the files in a
    save_games folder (the saves the game can load) and in a replays folder (those a replay mode can play) of the copy
    at the start (path -> SHA-256), and how many of the engine's tick logs and desync reports the copy left out."""
    def under(folder: str) -> dict[str, str]:
        return {path: digest for path, digest in before.items() if folder in path.split("/")[:-1]}
    return {"run": label, "save_games": under("save_games"), "replays": under("replays"), "engine_logs_left_out": left_out}


def profile_written(before: dict[str, str], profile: Path) -> list[dict]:
    """The files of the profile folder that are new or changed since `before` (profile_files): the game's own writes
    (preferences, caches, saves)."""
    return [{"path": path, "bytes": (profile / path).stat().st_size, "sha256": digest, "new": path not in before}
            for path, digest in profile_files(profile).items() if before.get(path) != digest]


def summarize(result: dict, run_dir: Path, *, mode: str, switch_lines: list[str], command: list, shots: dict,
              display_change: str, profile_before: dict[str, str] | None = None) -> dict:
    """summary.json: what the run was and how it ended, from drive()'s result, live.exe's report lines (the probes'
    first hits and counts, the frames presented), the tick logs' phase timeline and, given profile_before, the files
    the game wrote into the run's profile folder (run_dir/profile)."""
    text = result["out"] + result["err"]
    lines = runner_lines(text)
    stop = [line for line in lines if line.startswith("STOP")]
    end = [line for line in lines if line.startswith(END_LINES) or "DLL_PROCESS_DETACH" in line and line.startswith("REACHED: ")]
    ticks = run_dir / "ticks"
    n = len(list(ticks.glob("sync_logger_tick_*.txt"))) if ticks.is_dir() else 0
    desync = (ticks / DESYNC).is_file()
    guest_exit = next((int(m.group(1)) for m in map(GUEST_EXIT.match, end) if m), None)
    surveyed = SURVEY.search(text)
    head = REPORT[0].search(text)
    reported = head is not None and REPORT[1].search(text, head.end()) is not None
    if surveyed:
        survey = [row.strip() for row in surveyed.group(1).splitlines() if row.strip()]
    else:
        survey = None if "--survey" in [str(c) for c in command] and not reported else []
    clean = (not stop and result["killed"] is None and not display_change and not desync and survey == []
             and result["exit_code"] in ({0} if guest_exit is None else {guest_exit}))
    hits = PROBE_HITS.search(text)
    frames = FRAMES.search(text)
    return {"written": datetime.datetime.now().isoformat(timespec="seconds"), "tool": "scripts/lift/battle_ticks.py run",
            "mode": mode, "switches": switch_lines, "command": [str(c) for c in command], "verdict": result["verdict"],
            "stop_requested": result["stop_requested"], "killed": result["killed"], "exit_code": result["exit_code"],
            "seconds": round(result["seconds"], 1), "clean": clean, "stop": stop, "end": end,
            "reached": [line for line in lines if line.startswith("REACHED: ")],
            "probes_first": {m.group(1): float(m.group(2)) for m in map(PROBE_FIRST.match, lines) if m},
            "probe_hits": {a: int(k) for a, k in PROBE_COUNT.findall(hits.group(1))} if hits else None,
            "frames_presented": int(frames.group(1)) if frames else None,
            "modules": [line for line in lines if line.startswith("[module]")],
            "display_mode": next((line for line in lines if line.startswith("display mode: ")), None),
            "display_mode_changed": display_change, "tick_logs": n, "desync": desync,
            "phases": [{"tick": t, "value": f"{v:X}", "name": PHASES[v][0] if v in PHASES else None} for t, v in phases_of(load(ticks))],
            "profile_written": None if profile_before is None else profile_written(profile_before, run_dir / "profile"),
            "screenshots": {str(f): str(p) for f, p in shots.items() if p.is_file()},
            "last_frame": next((m.group(0) for m in [LAST_FRAME_SAVED.search(text)] if m), None),
            "survey": survey}


def load(d: Path) -> dict[int, tuple[str, int, list]]:
    ticks = {}
    for f in d.glob("sync_logger_tick_*.txt"):
        text = f.read_text(encoding="latin1").splitlines()
        head = next((m for m in map(HEAD.search, text) if m), None)
        if head is not None:
            ticks[int(head.group(1))] = (head.group(2), int(head.group(3)), [m.groups()[1:] for m in map(ENTRY.match, text) if m])
    return ticks


def entry_text(entry) -> str:
    return "\t".join(entry) if entry is not None else "(no more entries)"


def first_entry(x: list, y: list) -> int | None:
    """The index of the first entry that differs between two ticks' entries (or where one runs out); None when equal."""
    i = next((i for i, (p, q) in enumerate(zip(x, y)) if p != q), min(len(x), len(y)))
    return None if x == y else i


def phases_of(ticks: dict) -> list[tuple[int, int]]:
    """(tick, value) of every MANAGER::set_battle_phase entry, in tick order."""
    return [(t, int(e[1], 16)) for t in sorted(ticks) for e in ticks[t][2] if e[0] == PHASE_ENTRY and re.fullmatch(r"[0-9A-Fa-f]+", e[1])]


def compared(a: dict, b: dict) -> dict:
    """The tick-by-tick result of two loaded folders (load())."""
    common = sorted(set(a) & set(b))
    same = {t for t in common if a[t] == b[t]}
    full = [t for t in same if a[t][1] > 0]
    diff = [t for t in common if a[t] != b[t]]
    out = {"a": len(a), "b": len(b), "both": len(common), "identical": len(same), "identical_with_entries": len(full),
           "entries": sum(a[t][1] for t in full), "one_side_only": sorted(set(a) ^ set(b)), "differing": len(diff),
           "tick0": ("identical" if a[0] == b[0] else "different") if 0 in a and 0 in b else
                    "not logged on " + " or ".join(side for side, d in (("A", a), ("B", b)) if 0 not in d),
           "first_difference": None, "conflict": None}
    if diff:
        t = diff[0]
        i = first_entry(a[t][2], b[t][2])
        out["first_difference"] = {"tick": t, "a_sum": a[t][0], "a_items": a[t][1], "b_sum": b[t][0], "b_items": b[t][1], "entry": i,
                                   "a_entry": entry_text(a[t][2][i]) if i is not None and i < len(a[t][2]) else None,
                                   "b_entry": entry_text(b[t][2][i]) if i is not None and i < len(b[t][2]) else None}
    conflicts = [next(((t, v) for t, v in phases_of(d) if v in CONFLICT), None) for d in (a, b)]
    if conflicts[0] and conflicts[0] == conflicts[1]:
        out["conflict"] = {"tick": conflicts[0][0], "value": f"{conflicts[0][1]:X}", "identical_through": conflicts[0][0] in same
                           and all(t in same for t in range(conflicts[0][0] + 1))}
    return out


def side(ticks: Path, loaded: dict) -> dict:
    """One side as a record keeps it: its provenance without the list of hashes, and whether the logs are still the
    ones that list vouches for (unvouched: None when they are)."""
    found = read_tick_provenance(ticks)
    kept = {k: v for k, v in found.items() if k != "records"} | {"records_vouched": len(found.get("records") or {})} if found else None
    return {"dir": str(ticks), "ticks": len(loaded), "first": min(loaded) if loaded else None, "last": max(loaded) if loaded else None,
            "desync": (ticks / DESYNC).is_file(), "provenance": kept,
            "unvouched": unvouched(ticks, found) if found else f"no {TICK_PROVENANCE}", "conditions": conditions(ticks)}


def compare(args: argparse.Namespace) -> int:
    a, b = load(Path(args.a)), load(Path(args.b))
    r = compared(a, b)
    print(f"ticks: A {r['a']}, B {r['b']}, both {r['both']}, identical {r['identical']}")
    only = r["one_side_only"]
    if only:
        print(f"ticks on one side only: {len(only)} ({only[0]}..{only[-1]})")
    print(f"identical ticks with entries: {r['identical_with_entries']} ({r['entries']} entries)")
    print(f"tick 0: {r['tick0']}")
    sides = {"A": side(Path(args.a), a), "B": side(Path(args.b), b)}
    for name, s in sides.items():
        if s["desync"]:
            print(f"REPLAY DESYNC reported by the engine on {name}: {Path(s['dir']) / DESYNC}")
    if r["conflict"]:
        print(f"conflict phase: MANAGER::set_battle_phase {r['conflict']['value']} at tick {r['conflict']['tick']} on both"
              + (", every tick through it identical" if r["conflict"]["identical_through"] else ""))
    different, unrecorded, others = condition_differences(sides["A"]["conditions"], sides["B"]["conditions"])
    replay = sides["A"]["conditions"]["replay"]
    print("conditions: " + ("DIFFERENT, the comparison is void" if different else "NOT ALL RECORDED, the comparison is not established"
                            if unrecorded else "the same")
          + (f"; replay {replay[:16]}... ({KNOWN_REPLAYS.get(replay, 'not a replay the records name')})"
             if replay and not replay.startswith("none") and replay == sides["B"]["conditions"]["replay"] else ""))
    for label, lines in (("DIFFERENT", different), ("not recorded", unrecorded), ("also", others)):
        for line in lines:
            print(f"  {label}: {line}")
    for name, s in sides.items():
        if s["unvouched"]:
            print(f"  provenance of {name}: {s['unvouched']}")
    if args.record:
        write_record(Path(args.record), r, sides, different, unrecorded, others)
        print(f"written {args.record}")
    d = r["first_difference"]
    if d is None:
        print("no differing tick")
        return 0 if r["both"] else 1
    print(f"FIRST DIFFERING TICK {d['tick']}: A sum {d['a_sum']} ({d['a_items']} items), B sum {d['b_sum']} ({d['b_items']} items); "
          f"{r['differing']} ticks differ")
    if d["entry"] is not None:
        print(f"  first differing entry {d['entry']}:\n    A {d['a_entry'] or '(no more entries)'}\n    B {d['b_entry'] or '(no more entries)'}")
    return 1


def write_record(path: Path, r: dict, sides: dict, different: list[str], unrecorded: list[str], others: list[str]) -> None:
    """The comparison as milestones.py's battle check reads it: A is the original, B the lifted run."""
    roles = {"original": sides["A"], "lifted": sides["B"]}
    replay = sides["A"]["conditions"]["replay"]
    body = {"written": datetime.datetime.now().isoformat(timespec="seconds"), "tool": "scripts/lift/battle_ticks.py compare --record",
            "sides": roles, "replay": {"sha256": replay, "known_as": KNOWN_REPLAYS.get(replay) if replay else None},
            "conditions": {"same": not different and not unrecorded, "different": different, "not_recorded": unrecorded,
                           "other_differences": others}, "ticks": r}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def phases(args: argparse.Namespace) -> int:
    ticks = load(Path(args.dir))
    if not ticks:
        print(f"no tick logs in {args.dir}")
        return 2
    found = phases_of(ticks)
    for tick, value in found:
        print(f"tick {tick}: {value:X}" + (f" {PHASES[value][0]}" if value in PHASES else ""))
    done = next(((t, v) for t, v in found if v in COMPLETE), None)
    if done:
        print(f"battle complete at tick {done[0]}")
        return 0
    print(f"battle not complete: last phase {found[-1][1]:X} at tick {found[-1][0]}" if found else
          f"battle not complete: no {PHASE_ENTRY} entry in {len(ticks)} ticks")
    return 2


FPS = re.compile(r"^\s*([\d.]+) \[fps\] frames (\d+)-(\d+): ([\d.]+) fps, run ([\d.]+) s")
STARTED = re.compile(r"launcher: live\.exe started at ([\d.]+)")


def bench(args: argparse.Namespace) -> int:
    """The run's battle timing: when tick 0, the first frame, the conflict phase and the last tick came, conflict
    ticks a second, and frames a second over the same span from live.exe's [fps] lines."""
    run_dir = Path(args.dir)
    stamped, lines, anchor, how = run_dir / "run.txt", [], None, "the launcher's start line"
    if (run_dir / "line_times.tsv").is_file():  # the session driver's run: run.txt as live.exe wrote it, the times beside it
        stamped = run_dir / "line_times.tsv"
        rows = (row.split("\t", 2) for row in stamped.read_text(encoding="utf-8", errors="replace").splitlines())
        lines = [f"{int(row[0]) / 1000:9.3f} {row[2]}" for row in rows if len(row) == 3 and row[0].isdigit()]
        try:
            anchor = json.loads((run_dir / "summary.json").read_text(encoding="utf-8")).get("started_at")
        except (OSError, ValueError):
            anchor = None
        how = "summary.json's started_at and line_times.tsv"
    else:
        lines = stamped.read_text(encoding="utf-8", errors="replace").splitlines()
        anchor = next((float(m.group(1)) for m in map(STARTED.search, lines) if m), None)
    if anchor is None:  # an older run: its last line was written when its file was last written
        last = next((float(x.split()[0]) for x in reversed(lines) if x.split() and re.fullmatch(r"[\d.]+", x.split()[0])), None)
        if last is None:
            print(f"no time-stamped line in {stamped}")
            return 2
        anchor, how = stamped.stat().st_mtime - last, f"{stamped.name}'s last write and its last line (no start line)"
    times = {}
    for f in (run_dir / "ticks").iterdir() if (run_dir / "ticks").is_dir() else []:
        hit = TICK_LOG.match(f.name)
        if hit:
            times[int(hit.group(1))] = f.stat().st_mtime - anchor
    if not times:
        print(f"no tick logs in {run_dir / 'ticks'}")
        return 2
    ticks = load(run_dir / "ticks")
    conflict = next(((t, v) for t, v in phases_of(ticks) if v in CONFLICT), None)
    first = next((float(x.split()[0]) for x in lines if "TIME TO FIRST FRAME" in x), None)
    last = max(times)
    print(f"times from live.exe's start (by {how}):")
    print(f"  tick 0 logged at {times.get(0, float('nan')):.1f} s; first frame (TIME TO FIRST FRAME line) at "
          + (f"{first:.1f} s" if first is not None else "(no such line)") + f"; tick {last} logged at {times[last]:.1f} s")
    if conflict is None:
        print("  no conflict phase (MANAGER::set_battle_phase 6-A) in the tick logs")
        return 2
    c = conflict[0]
    print(f"  conflict phase: MANAGER::set_battle_phase {conflict[1]:X} at tick {c}, logged at {times[c]:.1f} s")
    what = "conflict ticks"
    if getattr(args, "from_tick", None) is not None and args.from_tick > c:  # a later start: past the first frame
        if args.from_tick not in times or args.from_tick >= last:
            print(f"  --from-tick {args.from_tick}: no tick log of it, or not before tick {last}")
            return 2
        c, what = args.from_tick, "ticks (--from-tick)"
    span = times[last] - times[c]
    gaps = sorted(times[t] - times[t - 1] for t in range(c + 1, last + 1) if t in times and t - 1 in times)
    if span > 0 and gaps:
        print(f"{what} {c}-{last}: {last - c} ticks in {span:.1f} s, {(last - c) / span:.3f} ticks a second; tick to tick: "
              f"median {gaps[len(gaps) // 2]:.3f} s, longest {gaps[-1]:.3f} s")
    fps = [(float(m.group(1)), int(m.group(2)), int(m.group(3)), float(m.group(5))) for m in map(FPS.match, lines) if m]
    inside = [f for f in fps if times[c] <= f[0] <= times[last]]
    if len(inside) >= 2:
        (_, _, b0, r0), (_, _, b1, r1) = inside[0], inside[-1]
        print(f"frames {b0}-{b1} (the [fps] lines in that span): {(b1 - b0) / (r1 - r0):.2f} frames a second over {r1 - r0:.1f} s")
    else:
        print(f"frames: {len(inside)} [fps] line(s) in that span, too few to time")
    found = read_tick_provenance(run_dir / "ticks") or {}
    background = next((x for x in lines if "frames in the background:" in x), None)
    print("foreground: " + (found.get("foreground") or "not recorded by the launcher")
          + (f"; live.exe: {background.split(':', 1)[1].strip()}" if background else ""))
    try:
        live_slot = json.loads((run_dir / "summary.json").read_text(encoding="utf-8")).get("live_slot")
    except (OSError, ValueError):
        live_slot = None  # no summary, or one of a launcher before live-run slot modes (one run at a time)
    if live_slot == "shared":
        print("NOT VALID FOR TIMING: the run had a shared live-run slot (summary.json live_slot), so other runs may have "
              "shared the machine: battle_ticks.py run --exclusive for a speed figure")
        return 1
    if live_slot == "exclusive":
        print("machine: the run had every live-run slot (summary.json live_slot: exclusive)")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="what", required=True)
    r = sub.add_parser("run")
    r.add_argument("label")
    r.add_argument("--mode", choices=MODES, help="the start-up mode (default: replay with --replay, else battle)")
    r.add_argument("--mode-arg", help="the words after the mode on its switch line (module text)")
    r.add_argument("--ticks", type=int, help="DUMP_TICKLOGS N; the run is stopped once tick N-1 is logged")
    r.add_argument("--battle", default=DEFAULT_BATTLE, help="battle's mode word when --mode-arg is not given")
    r.add_argument("--replay", help="a .replay file to play instead of starting a battle")
    r.add_argument("--set", action="append", metavar="NAME=VALUE", help="one more switch line, NAME VALUE (repeatable)")
    r.add_argument("--profile-from", metavar="LABEL", help="start from a copy of run LABEL's profile folder instead of "
                   "the build's (its saves: --mode campaign_load), less its tick logs; summary.json profile_from names it and its saves")
    r.add_argument("--click", help="F:X,Y  click at presented frame F, client position X,Y (or X,Y@WxH)")
    r.add_argument("--input", help="more live.exe --input events, after the click (live.exe's usage text)")
    r.add_argument("--screenshots", metavar="F,F,...", help="save the frames presented as F to shots/frame_<F>.bmp")
    r.add_argument("--last-frame", action="store_true", help=f"live.exe --last-frame shots/{LAST_FRAME}: the frame "
                   "presented as --stop-after, the stop file or --limit ends the run")
    r.add_argument("--survey", action="store_true", help="live.exe --survey: an import without a shim returns 0 and the "
                   "run goes on (a SURVEY RUN line lists them; what follows the first is not real execution)")
    r.add_argument("--stop-on-line", action="append", metavar="REGEX", help="stop the run cleanly at a matching output line (repeatable)")
    r.add_argument("--stop-after", metavar="SPEC[+S]", help="live.exe --stop-after: end cleanly S s after a probe's first hit (ADDR) or a game log line (log:TEXT)")
    r.add_argument("--lock-wait", type=float, metavar="S", help="wait at most S s for this checkout's lock and for a live-run slot (exit 3)")
    r.add_argument("--exclusive", action="store_true", help="take every live-run slot, the machine to this run alone (a speed "
                                                            "figure); default: one shared slot")
    r.add_argument("--save-replay", action="store_true")
    r.add_argument("--windowed", action="store_true", help="scripts\\preferences.script.txt 'gfx_fullscreen false;', as every "
                                                           "launch of the original starts with (module text)")
    r.add_argument("--no-force-exit", action="store_true", help="no force_exit_after_battle line: the game shows its results screen after a battle")
    r.add_argument("--native", nargs="?", const="1", default="1", choices=("0", "1"),
                   help="live.exe --native: the native stand-ins of port/native/ on (1, the default; --native alone) or off (0)")
    r.add_argument("--native-capture", metavar="FILE", help="live.exe --native-capture FILE: record sampled calls at the "
                                                            "stand-ins' entries (scripts/lift/verify_native.py)")
    r.add_argument("--max-frames", type=int, default=0, help="live.exe --max-frames (0: no limit)")
    r.add_argument("--live-args", help="more arguments for live.exe, split at spaces (--import-times F: its report times the "
                                       "imports from frame F on)")
    r.add_argument("--report", action="store_true", help="kept for the commands that name it: every run ends at the last "
                                                         "tick through --stop-file, so live.exe prints its report")
    r.add_argument("--limit", type=float, default=3000.0, help="seconds: live.exe --max-seconds")
    r.add_argument("--stall", type=float, default=300.0)
    r.add_argument("--exe", help="a live.exe beside its own lifted.dll and image.bin to run instead of this checkout's build")
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--record", help="write the result here (A the original's ticks, B the lifted run's): port/lifted_live/verify_battle.json")
    f = sub.add_parser("phases")
    f.add_argument("dir")
    b = sub.add_parser("bench")
    b.add_argument("dir", help="a run's folder: run.txt and ticks/")
    b.add_argument("--from-tick", type=int, help="time the span from this tick instead of the conflict phase's first "
                                                 "(a later one, past the first frame)")
    return p


def main() -> int:
    args = parser().parse_args()
    return {"run": run, "compare": compare, "phases": phases, "bench": bench}[args.what](args)


if __name__ == "__main__":
    raise SystemExit(main())
