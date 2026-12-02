"""Gameplay identity: run a battle in the live x64 build and compare its per-tick sync logs.

The engine keeps its own per-tick fingerprint of the battle simulation: a sync logger (global 0x11f843f4, entry
0x10c87f30) sums a few entries every tick (player and setup checksums at tick 0, the x/z position bits of every
squad from SQUAD::update, MANAGER::set_battle_phase). DUMP_TICKLOGS <n> writes tick k < n of it to
logs\\sync_logger_tick_<k>.txt (_replay.txt when a replay plays), and replay playback compares the recorded sum of
every tick with the simulated one, writing logs\\replay_desync.txt at the first mismatch (0x10306a90; a mismatch
at tick 0 switches the check off without a report, 0x102d7dfc). Only squad positions and the phase feed the sum:
a difference in anything else shows once it moves a squad.

    python scripts/lift/battle_ticks.py run <label> --ticks N [--battle XML | --replay FILE] [--click F:X,Y]
                                         [--input EVENTS] [--save-replay] [--native] [--max-frames N] [--limit S]
                                         [--live-args ARGS] [--report]
    python scripts/lift/battle_ticks.py compare <dir A> <dir B> [--record PATH]
    python scripts/lift/battle_ticks.py phases <dir>
    python scripts/lift/battle_ticks.py bench <run dir> [--from-tick N]

run: live.exe gives entry_point an empty command line, so the switches go in the run's fresh copy of the build's
profile, as scripts\\user.script.txt (read after preferences.script.txt):
    constant_random_seed true;              battle seed 0x6394 instead of timeGetTime() (0x10caec30)
    ALWAYS_SAVE_BATTLE_REPLAY true;         with --save-replay: replays\\battle_live.replay, written as it plays
    DUMP_TICKLOGS N;
    force_exit_after_battle true;
    game_startup_mode battle <XML>;         default script\\py_pydna\\py_battle.xml (the Pydna historical battle)
    game_startup_mode replay det_input;     with --replay FILE, copied to replays\\det_input.replay
A battle waits in deployment until "Start Battle" is pressed: --click F:X,Y clicks it at presented frame F, X,Y in
pixels of the game window's client area as live.exe sees it (in a 3840x2160 one the button is at 1920,147; a
live.exe that Windows scales for DPI sees a smaller one, so F:1920,147@3840x2160 names the size they are in).
--input EVENTS adds more of live.exe's scripted events after the click (its usage text has the format: keys such
as F:key:ESCAPE, mouse buttons, on:TEXT to wait for a log line). Frames are not ticks (host clocks pace the model),
so two live runs with the same click can start the battle at different ticks; a replay is what repeats one battle
exactly.
The run ends when tick N-1 is logged, when live.exe exits, after --limit seconds, or when neither output nor a new
tick log has come for --stall seconds; then every guest thread is dumped (guest_threads.py) and the run killed.
Output: generated/lifted/battle_ticks/<label>/ run.txt, ticks/, replays/, stall_dump_*.txt. run.txt starts with the
launcher's lines (compatibility layer, environment variables handed on, whether live.exe was given the right to take
the foreground window); every 3 s from the first tick log on the launcher looks whether the foreground window is
live.exe's, and the result line and ticks_provenance.json say at how many looks it was and from which second of
run.txt's times it was in front or behind (frame and tick rates of a window in the background are not comparable). --live-args passes more arguments to live.exe. --report ends live.exe
at the last tick through its --stop-file instead of killing it, so run.txt ends with live.exe's report (frames,
frames in the background, imports called; with --live-args "--import-times F" the window from frame F).
--exe PATH runs a live.exe that lies beside its own lifted.dll and image.bin (a build saved elsewhere, so that runs of
two builds can alternate without a rebuild) instead of this checkout's; the profile is still this checkout's.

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

bench: a run's battle timing, the benchmark of a replay: from live.exe's start (the launcher's start line in run.txt;
for an older run.txt its last write) when tick 0, the first frame, the conflict phase (the first MANAGER::set_battle_phase
of 6-A) and the last tick were logged (the tick logs' file times), the conflict phase's ticks a second and its tick
to tick times, the frames a second over the same span from live.exe's [fps] lines, and whether the window was in front.
"""
from __future__ import annotations

import argparse
import atexit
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
import run_log  # noqa: E402
from image import GENERATED, IMAGE_PATH  # noqa: E402

LIVE = GENERATED / "live"
OUT = GENERATED / "battle_ticks"
HEAD = re.compile(r"LOG FOR TICK (\d+) \(sum ([0-9A-F]+), (\d+) items logged")
ENTRY = re.compile(r"^(\d+): (.*?)\t\t(\S+)\t(\S+)\t(\S+)\t\tLINE (\d+)")
TICK_LOG = re.compile(r"^sync_logger_tick_(\d+)(_replay)?\.txt$")
DESYNC = "replay_desync.txt"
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


def switches(ticks: int, replay: bool = False, battle: str = "script\\py_pydna\\py_battle.xml", save_replay: bool = False) -> list[str]:
    """The lines of scripts\\user.script.txt for a battle or a replay run (each written with ';' and CRLF); the
    original's launcher (run_original.py) writes the same."""
    lines = ["constant_random_seed true"]
    if save_replay:
        lines.append("ALWAYS_SAVE_BATTLE_REPLAY true")
    lines += [f"DUMP_TICKLOGS {ticks}", "force_exit_after_battle true"]
    lines.append("game_startup_mode replay det_input" if replay else f"game_startup_mode battle {battle}")
    return lines


def script_bytes(lines: list[str]) -> bytes:
    return "".join(line + ";\r\n" for line in lines).encode("ascii")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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


def run(args: argparse.Namespace) -> int:
    exe = Path(args.exe).resolve() if args.exe else LIVE / "live.exe"
    absent = [p.name for p in (exe, exe.with_name("lifted.dll"), exe.with_name("image.bin")) if not p.is_file()]
    if exe.name.lower() != "live.exe" or absent:
        print(f"--exe {exe}: not a live.exe beside its lifted.dll and image.bin" + (f" ({', '.join(absent)} absent)" if absent else ""))
        return 2
    live_lock.checkout_lock(f"battle_ticks.py run {args.label}")  # this checkout's live.exe and profile; before the slot
    run_dir = OUT / args.label
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    profile = run_dir / "profile"
    shutil.copytree(LIVE / "profile", profile)
    rome2 = profile / "The Creative Assembly" / "Rome2"
    prefs = rome2 / "scripts" / "preferences.script.txt"
    prefs_at_start = f"sha256 {sha256(prefs)} (from {LIVE / 'profile'})" if prefs.is_file() else "none"
    lines = switches(args.ticks, bool(args.replay), args.battle, args.save_replay)
    if args.replay:
        (rome2 / "replays").mkdir(parents=True, exist_ok=True)
        shutil.copy2(args.replay, rome2 / "replays" / "det_input.replay")
    (rome2 / "scripts").mkdir(parents=True, exist_ok=True)
    (rome2 / "scripts" / "user.script.txt").write_bytes(script_bytes(lines))
    cmd = [str(exe), "--image", str(exe.with_name("image.bin")), "--game-dir", str(IMAGE_PATH.parent),
           "--profile", str(profile), "--max-insns", "0", "--max-frames", str(args.max_frames)]
    events = ([args.click.replace(":", ":click:", 1)] if args.click else []) + ([args.input] if args.input else [])
    if events:
        cmd += ["--input", ";".join(events)]
    cmd += args.live_args.split() if args.live_args else []
    stop_file = run_dir / "stop_at_last_tick"
    if args.report:
        cmd += ["--stop-file", str(stop_file)]
    env = dict(os.environ, LIVE_NATIVE="1" if args.native else "0")
    slot = live_lock.acquire(f"live.exe (battle_ticks.py run {args.label})")  # released after the kill, or at exit
    t0 = time.perf_counter()
    proc = subprocess.Popen(cmd, cwd=exe.parent, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            errors="replace", bufsize=1)
    kill = lambda: (subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True), proc.wait())  # noqa: E731
    atexit.register(kill)  # the watch below raising (Ctrl+C): live.exe is killed before the slot goes (last in, first out)
    seen = {"last": t0, "ticks": 0, "looks": 0, "front": 0}
    changes: list[tuple[float, bool]] = []
    log = open(run_dir / "run.txt", "w", encoding="utf-8")
    started = time.time() - (time.perf_counter() - t0)
    for line in (run_log.launcher_line(exe, env), run_log.allow_foreground(proc.pid),
                 f"launcher: live.exe started at {started:.3f} ({datetime.datetime.fromtimestamp(started).isoformat(timespec='milliseconds')}),"
                 " the 0 of this file's times"):
        print(line, flush=True)
        log.write(f"{time.perf_counter() - t0:9.3f} {line}\n")

    def pump() -> None:
        for line in proc.stdout:
            seen["last"] = time.perf_counter()
            log.write(f"{seen['last'] - t0:9.3f} {line.rstrip()}\n")
            log.flush()

    th = threading.Thread(target=pump, daemon=True)
    th.start()
    last_tick = {f"sync_logger_tick_{args.ticks - 1}.txt", f"sync_logger_tick_{args.ticks - 1}_replay.txt"}
    verdict = None
    while verdict is None:
        time.sleep(3)
        files = list((rome2 / "logs").glob("sync_logger_tick_*.txt")) if (rome2 / "logs").is_dir() else []
        if len(files) != seen["ticks"]:  # a battle prints nothing while it runs: a new tick log is a sign of life
            seen["ticks"], seen["last"] = len(files), time.perf_counter()
        if seen["ticks"]:  # from the first tick log on: is the foreground window live.exe's (frame rates are not comparable otherwise)
            seen["looks"] += 1
            front_now = foreground_pid() == proc.pid
            seen["front"] += front_now
            if not changes or changes[-1][1] != front_now:  # when it came to the front or went behind, in run.txt's seconds
                changes.append((round(time.perf_counter() - t0, 1), front_now))
        if any(f.name in last_tick for f in files):
            if args.report:  # live.exe ends its run and prints its report once the file is there
                stop_file.write_bytes(b"")
                try:
                    proc.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    pass
            else:
                time.sleep(3)
            verdict = f"reached tick {args.ticks - 1}"
        elif proc.poll() is not None:
            verdict = f"live.exe exited {proc.returncode}"
        elif time.perf_counter() - t0 > args.limit:
            verdict = f"over {args.limit:.0f} s"
        elif time.perf_counter() - seen["last"] > args.stall:
            verdict = f"no output and no new tick for {args.stall:.0f} s"
            for k in range(3):  # three dumps 5 s apart: which threads move
                dump = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "guest_threads.py"),
                                       str(proc.pid), "24"], capture_output=True, text=True, errors="replace")
                (run_dir / f"stall_dump_{k}.txt").write_text(dump.stdout + dump.stderr, encoding="utf-8")
                time.sleep(5)
    atexit.unregister(kill)
    kill()
    slot.release()
    th.join(timeout=10)
    log.close()
    for sub in ("logs", "replays"):
        dst = run_dir / ("ticks" if sub == "logs" else "replays")
        dst.mkdir(exist_ok=True)
        if (rome2 / sub).is_dir():
            for f in (rome2 / sub).iterdir():
                if f.is_file() and (sub == "replays" or f.name.startswith(("sync_logger_tick_", "replay_desync"))):
                    shutil.copy2(f, dst / f.name)
    front = (f"live.exe's window in the foreground at {seen['front']} of {seen['looks']} looks (every 3 s from the first tick log); "
             + ", ".join(f"{'in front' if now else 'behind'} from {t:.1f} s" for t, now in changes))
    write_tick_provenance(run_dir / "ticks", "lifted", [provenance.describe_image(exe, proc.pid, 64)], command=cmd,
                          game_arguments=[], native=bool(args.native), preferences_at_start=prefs_at_start, verdict=verdict,
                          foreground=front)
    n = len(list((run_dir / "ticks").glob("sync_logger_tick_*.txt")))
    desync = (run_dir / "ticks" / "replay_desync.txt").exists()
    print(f"{args.label}: {verdict} at {time.perf_counter() - t0:.0f} s, {n} tick logs"
          + (", REPLAY DESYNC reported by the engine" if desync else ""))
    print(f"  {front}")
    print(f"  {run_dir}")
    return 1 if desync else 0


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
    lines = (run_dir / "run.txt").read_text(encoding="utf-8", errors="replace").splitlines()
    anchor = next((float(m.group(1)) for m in map(STARTED.search, lines) if m), None)
    how = "the launcher's start line"
    if anchor is None:  # an older run.txt: its last line was written when run.txt was last written
        last = next((float(x.split()[0]) for x in reversed(lines) if x.split() and re.fullmatch(r"[\d.]+", x.split()[0])), None)
        if last is None:
            print(f"no time-stamped line in {run_dir / 'run.txt'}")
            return 2
        anchor, how = (run_dir / "run.txt").stat().st_mtime - last, "run.txt's last write and its last line (no start line)"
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
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="what", required=True)
    r = sub.add_parser("run")
    r.add_argument("label")
    r.add_argument("--ticks", type=int, required=True)
    r.add_argument("--battle", default="script\\py_pydna\\py_battle.xml")
    r.add_argument("--replay", help="a .replay file to play instead of starting a battle")
    r.add_argument("--click", help="F:X,Y  click at presented frame F, client position X,Y (or X,Y@WxH)")
    r.add_argument("--input", help="more live.exe --input events, after the click (live.exe's usage text)")
    r.add_argument("--save-replay", action="store_true")
    r.add_argument("--native", action="store_true", help="LIVE_NATIVE=1: the native stand-ins of port/native/")
    r.add_argument("--max-frames", type=int, default=6000)
    r.add_argument("--live-args", help="more arguments for live.exe, split at spaces (--import-times F: its report times the "
                                       "imports from frame F on)")
    r.add_argument("--report", action="store_true", help="at the last tick, end live.exe through --stop-file (it prints its "
                                                         "report, waited for 120 s) instead of killing it")
    r.add_argument("--limit", type=float, default=3000.0)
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
    args = p.parse_args()
    return {"run": run, "compare": compare, "phases": phases, "bench": bench}[args.what](args)


if __name__ == "__main__":
    raise SystemExit(main())
