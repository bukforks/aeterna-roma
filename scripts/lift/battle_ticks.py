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
    python scripts/lift/battle_ticks.py compare <dir A> <dir B>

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
Output: generated/lifted/battle_ticks/<label>/ run.txt, ticks/, replays/, stall_dump_*.txt.

compare: ticks both sides logged, how many are identical, and the first differing tick and entry. Exit 1 on a
difference.
"""
from __future__ import annotations

import argparse
import atexit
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
from image import GENERATED, IMAGE_PATH  # noqa: E402

LIVE = GENERATED / "live"
OUT = GENERATED / "battle_ticks"
HEAD = re.compile(r"LOG FOR TICK (\d+) \(sum ([0-9A-F]+), (\d+) items logged")
ENTRY = re.compile(r"^(\d+): (.*?)\t\t(\S+)\t(\S+)\t(\S+)\t\tLINE (\d+)")


def run(args: argparse.Namespace) -> int:
    live_lock.checkout_lock(f"battle_ticks.py run {args.label}")  # this checkout's live.exe and profile; before the slot
    run_dir = OUT / args.label
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    profile = run_dir / "profile"
    shutil.copytree(LIVE / "profile", profile)
    rome2 = profile / "The Creative Assembly" / "Rome2"
    lines = ["constant_random_seed true"]
    if args.save_replay:
        lines.append("ALWAYS_SAVE_BATTLE_REPLAY true")
    lines += [f"DUMP_TICKLOGS {args.ticks}", "force_exit_after_battle true"]
    if args.replay:
        (rome2 / "replays").mkdir(parents=True, exist_ok=True)
        shutil.copy2(args.replay, rome2 / "replays" / "det_input.replay")
        lines.append("game_startup_mode replay det_input")
    else:
        lines.append(f"game_startup_mode battle {args.battle}")
    (rome2 / "scripts").mkdir(parents=True, exist_ok=True)
    (rome2 / "scripts" / "user.script.txt").write_bytes("".join(l + ";\r\n" for l in lines).encode("ascii"))
    cmd = [str(LIVE / "live.exe"), "--image", str(LIVE / "image.bin"), "--game-dir", str(IMAGE_PATH.parent),
           "--profile", str(profile), "--max-insns", "0", "--max-frames", str(args.max_frames)]
    events = ([args.click.replace(":", ":click:", 1)] if args.click else []) + ([args.input] if args.input else [])
    if events:
        cmd += ["--input", ";".join(events)]
    env = dict(os.environ, LIVE_NATIVE="1" if args.native else "0")
    slot = live_lock.acquire(f"live.exe (battle_ticks.py run {args.label})")  # released after the kill, or at exit
    t0 = time.perf_counter()
    proc = subprocess.Popen(cmd, cwd=LIVE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            errors="replace", bufsize=1)
    kill = lambda: (subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True), proc.wait())  # noqa: E731
    atexit.register(kill)  # the watch below raising (Ctrl+C): live.exe is killed before the slot goes (last in, first out)
    seen = {"last": t0, "ticks": 0}
    log = open(run_dir / "run.txt", "w", encoding="utf-8")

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
        if any(f.name in last_tick for f in files):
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
    n = len(list((run_dir / "ticks").glob("sync_logger_tick_*.txt")))
    desync = (run_dir / "ticks" / "replay_desync.txt").exists()
    print(f"{args.label}: {verdict} at {time.perf_counter() - t0:.0f} s, {n} tick logs"
          + (", REPLAY DESYNC reported by the engine" if desync else ""))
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


def compare(args: argparse.Namespace) -> int:
    a, b = load(Path(args.a)), load(Path(args.b))
    common = sorted(set(a) & set(b))
    same = [t for t in common if a[t] == b[t]]
    print(f"ticks: A {len(a)}, B {len(b)}, both {len(common)}, identical {len(same)}")
    only = sorted(set(a) ^ set(b))
    if only:
        print(f"ticks on one side only: {len(only)} ({only[0]}..{only[-1]})")
    full = [t for t in same if a[t][1] > 0]
    print(f"identical ticks with entries: {len(full)} ({sum(a[t][1] for t in full)} entries)")
    diff = [t for t in common if a[t] != b[t]]
    if not diff:
        print("no differing tick")
        return 0 if common else 1
    t = diff[0]
    print(f"FIRST DIFFERING TICK {t}: A sum {a[t][0]} ({a[t][1]} items), B sum {b[t][0]} ({b[t][1]} items); "
          f"{len(diff)} ticks differ")
    for i, (x, y) in enumerate(zip(a[t][2], b[t][2])):
        if x != y:
            print(f"  first differing entry {i}:\n    A {x}\n    B {y}")
            break
    return 1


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
    r.add_argument("--limit", type=float, default=3000.0)
    r.add_argument("--stall", type=float, default=300.0)
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    args = p.parse_args()
    return run(args) if args.what == "run" else compare(args)


if __name__ == "__main__":
    raise SystemExit(main())
