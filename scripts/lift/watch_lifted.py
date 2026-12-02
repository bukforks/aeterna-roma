r"""Runs this checkout's live.exe once under the rung watchers, in one live-run slot, and keeps the lifted side's records
next to the original's, so that compare_rungs.py and milestones.py compare the two.

    python scripts/lift/watch_lifted.py [--lock-wait S] [--fresh-profile] -- <live.exe arguments>
    python scripts/lift/watch_lifted.py --menu [--dpi-aware 0] [--front 0] [--fresh-profile]     a run to the menu (MENU_ARGS)

Needs an elevated prompt (watch_game.py's trace sessions). In this order, all inside the checkout's lock and with the
machine to itself (scripts/lift/live_lock.py: every live-run slot, exclusive), so that no other checkout's live.exe can
be what the watchers see and the records compared with the original's are of a run alone on the machine:

  1. The original's records. The comparisons read both sides from one folder (compare_rungs.py, milestones.d3d_check,
     provenance.refusal), generated/lifted/d3d_watch/. When it holds no record of the original, the role files of
     --original (default milestones.CANONICAL_RECORDS) are copied in, byte for byte: each record a provenance sidecar
     there vouches for, checked against the SHA-256 the sidecar gives, and the sidecar. Nothing is copied when a
     sidecar's record does not match it.
  2. --fresh-profile: generated/lifted/live/profile, the folder build_live.py gives live.exe for the user's application
     data, is renamed to profile_<stamp> first, so that the run starts on an empty profile as run_original.py's runs of
     the original do (it moves Rome2_autotest away and refuses a run when one exists).
  3. The watchers: `watch_game.py wait --exe live.exe` (Direct3D record lifted.txt and file opens lifted_files.txt,
     with lifted_provenance.json), and in this process watch_rungs.py's window recorder (lifted_windows.txt, with
     lifted_rungs_provenance.json). No OutputDebugString listener: live.exe's shims print the guest's messages to its
     run log, which compare_rungs.log_check reads.
  4. The run: `build_live.py --run --run-only -- <arguments>`, which runs in this slot (live_lock.py: a launcher
     started by a holder).
  5. After it: the monitor's records (it is ended once it has written them, then `watch_game.py disarm` and `collect
     --no-rearm`, as run_original.py does), the window record, and `watch_rungs.py vfs-log --exe live.exe --image
     <live.exe>` (lifted_mods.log.txt, lifted_gfx.log.txt, lifted_profile_provenance.json).
  6. A copy of this run's records under generated/lifted/d3d_watch/runs/<stamp>/records/ with their role names, the
     form scripts/lift/rung_noise.py compares two runs in, with the run log, status.json and lifted_log.txt: the
     guest's OutputDebugString messages taken from the run log (compare_rungs.guest_messages), one per line as
     watch_rungs.py writes a log record. That file is made from the run log, not watched; only rung_noise.py reads it.
     Only this run's records are kept: a record is copied when a provenance sidecar written after the run began
     vouches for it with the SHA-256 it still has, and the run log when it was written after the run began. A record
     an earlier run left in the folder (a watcher that failed, a Direct3D decode that wrote nothing) is not kept, and
     each record of KINDS this run has not is said on a "MISSING:" line.

MENU_ARGS is the run to the menu of docs/parallel_lanes.md step 11: --stop-after 15 s after the game's first-frame line,
at most 480 s. The original's record of 2026-11-30 is a run to the menu (run_original.py menu).

Exit status: build_live.py's when it is not 0; else 1 when a record of KINDS or the run log of this run is missing;
2 when refused, 3 when it gave up waiting for the lock or a slot.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import compare_rungs
import etw_scope as etw
import live_lock
import milestones
import provenance
import watch_d3d
import watch_game
import watch_rungs

LIFT = Path(__file__).resolve().parent
ROOT = LIFT.parents[1]
LIVE = ROOT / "generated" / "lifted" / "live"
RECORDS = watch_d3d.OUT  # generated/lifted/d3d_watch
EXE = "live.exe"
ROLE = "lifted"
MENU_ARGS = ("--max-insns", "0", "--max-seconds", "480", "--stop-after", "log:TIME TO FIRST FRAME+15")
MONITOR_SECONDS = 900.0  # how long the monitor may take to decode and write its records after the run
KINDS = ("d3d", "files", "windows", "mods.log", "gfx.log")  # the records a watched run writes (provenance.RECORD)


def say(text: str) -> None:
    print(f"watch_lifted: {text}", flush=True)


def original_files(folder: Path) -> tuple[list[Path], list[str]]:
    """The original's role records and sidecars in folder that may be copied (each record checked against the SHA-256
    its sidecar gives), and what is wrong with the others."""
    files, wrong = [], []
    for sidecar in sorted(set(provenance.SIDECARS.values())):
        path = folder / f"original_{sidecar}.json"
        if not path.is_file():
            continue
        try:
            vouched = json.loads(path.read_text(encoding="utf-8")).get("records") or {}
        except ValueError as error:
            wrong.append(f"{path.name}: not read ({error})")
            continue
        bad = [name for name, sha in vouched.items()
               if not (folder / name).is_file() or hashlib.sha256((folder / name).read_bytes()).hexdigest() != sha]
        if bad:
            wrong.append(f"{path.name}: {', '.join(bad)} missing or not the record it vouches for")
            continue
        files += [path, *(folder / name for name in vouched)]
    return files, wrong


def copy_original(source: Path, records: Path) -> list[str]:
    """Step 1: the original's records copied from source when records holds none. Returns what was done."""
    if any((records / name.format(role="original")).is_file() for name in provenance.RECORD.values()):
        return [f"{records} holds records of the original already: none copied"]
    files, wrong = original_files(source)
    if wrong:
        return [f"NOT COPIED from {source}: {'; '.join(wrong)}"]
    if not files:
        return [f"{source} holds no record of the original with its provenance: none copied"]
    records.mkdir(parents=True, exist_ok=True)
    for path in files:
        shutil.copy2(path, records / path.name)
    return [f"copied from {source}: {', '.join(p.name for p in files)}"]


def log_record(run_log: str) -> list[str]:
    """The guest's OutputDebugString messages of a run log, as lines of a <role>_log.txt (watch_rungs.py's form)."""
    return [compare_rungs.escape(message) for message in compare_rungs.guest_messages(run_log)]


def written_since(path: Path, since: float) -> bool:
    return path.is_file() and path.stat().st_mtime >= since


def keep_run(records: Path, stamp: str, since: float, live: Path = LIVE) -> tuple[Path, list[str]]:
    """Step 6: this run's records, run log and status under records/runs/<stamp>/records/. since: when the run began
    (time.time()). A record is kept with its sidecar when a sidecar written since then vouches for it and it still has
    the SHA-256 the sidecar gives; the run log and status.json when written since then. Returns the folder and, for
    each record of KINDS and for the run log this run has not, what is missing and why."""
    folder = records / "runs" / stamp / "records"
    folder.mkdir(parents=True, exist_ok=True)
    why: dict[str, str] = {}
    for kind in KINDS:
        name, sidecar = provenance.RECORD[kind].format(role=ROLE), records / provenance.sidecar(ROLE, kind)
        if not written_since(sidecar, since):
            why[name] = f"{sidecar.name} was not written in this run"
            continue
        try:
            sha = (json.loads(sidecar.read_text(encoding="utf-8")).get("records") or {}).get(name)
        except ValueError as error:
            why[name] = f"{sidecar.name} not read ({error})"
            continue
        path = records / name
        if sha is None:
            why[name] = f"{sidecar.name} of this run does not vouch for it"
        elif not written_since(path, since) or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            why[name] = f"not the record {sidecar.name} of this run vouches for"
        else:
            shutil.copy2(sidecar, folder / sidecar.name)
            shutil.copy2(path, folder / name)
    log = live / "last_run.txt"
    if written_since(log, since):
        shutil.copy2(log, folder.parent / "last_run.txt")
        text = log.read_text(encoding="utf-8", errors="replace")
        (folder / f"{ROLE}_log.txt").write_text("".join(f"{line}\n" for line in log_record(text)), encoding="utf-8", newline="\n")
    else:
        why[f"{ROLE}_log.txt"] = f"{log} was not written in this run"
    if written_since(live / "status.json", since):
        shutil.copy2(live / "status.json", folder.parent / "status.json")
    return folder, [f"{name}: {reason}" for name, reason in why.items()]


def exit_code(run_code: int, missing: list[str]) -> int:
    """build_live.py's exit code when it is not 0, else 1 when a record of the run is missing."""
    return run_code if run_code != 0 else 1 if missing else 0


def elevated() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def wait_records(monitor: subprocess.Popen, log: Path, start: int, seconds: float) -> str:
    """Until the monitor has written its records of the run (its provenance line, or that it wrote none), it has
    ended, or seconds have passed. Returns what it did."""
    end = time.monotonic() + seconds
    while True:
        text = log.read_text(encoding="utf-8", errors="replace")[start:] if log.exists() else ""
        if "the build of the" in text:
            return "wrote its records"
        if watch_game.NOTHING_VOUCHED in text or "this run was not collected" in text:
            return "wrote no record of this run"
        if monitor.poll() is not None:
            return f"ended, exit code {monitor.returncode}"
        if time.monotonic() >= end:
            return f"DID NOT write its records within {seconds:.0f} s"
        time.sleep(2)


def watched_run(live_args: list[str], records: Path, fresh_profile: bool, lock_wait: float | None) -> int:
    w = watch_game.Watch(EXE)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    run_dir = records / "runs" / stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    with live_lock.checkout_lock("watch_lifted.py", timeout=lock_wait), live_lock.acquire("live.exe (watch_lifted.py)", timeout=lock_wait):
        if etw.query_session(w.session) is not None or etw.claimed(w.monitor):
            say(f"REFUSED: the session {w.session} or a monitor of {EXE} is open; end it (`python scripts/lift/watch_game.py "
                f"disarm --exe {EXE}`) and start again")
            return 2
        since = time.time()  # what this run's watchers and runner write is newer than this (keep_run)
        profile = LIVE / "profile"
        if fresh_profile and profile.exists():
            aside = LIVE / f"profile_{stamp}"
            profile.rename(aside)
            say(f"{profile} renamed to {aside.name}: the run starts on an empty profile")
        log = records / "monitor.log"
        start = log.stat().st_size if log.exists() else 0
        with open(run_dir / "monitor_stdout.txt", "w", encoding="utf-8", newline="\n") as out:
            monitor = subprocess.Popen([sys.executable, str(LIFT / "watch_game.py"), "wait", "--exe", EXE], stdout=out,
                                       stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
            ready = time.monotonic() + 30
            while not (etw.query_session(w.session) is not None and etw.claimed(w.monitor)) and time.monotonic() < ready \
                    and monitor.poll() is None:
                time.sleep(0.25)
            if monitor.poll() is not None or etw.query_session(w.session) is None:
                say(f"REFUSED: watch_game.py's monitor did not arm within 30 s (see {run_dir / 'monitor_stdout.txt'}); nothing was run")
                if monitor.poll() is None:
                    monitor.terminate()
                return 2
            program, stop, held = watch_rungs.Program(EXE), threading.Event(), {}

            def windows() -> None:
                try:
                    held["result"] = watch_rungs.watch(program, True, False, stop=stop)
                except Exception as error:  # noqa: BLE001 - said below, the run goes on
                    held["error"] = f"{type(error).__name__}: {error}"

            recorder = threading.Thread(target=windows, name="watch_rungs", daemon=True)
            recorder.start()
            time.sleep(1.0)
            say(f"watchers armed: {w.session} with its monitor, the window recorder; records in {records}")
            command = [sys.executable, str(LIFT / "build_live.py"), "--run", "--run-only", "--", *live_args]
            say("run: " + subprocess.list2cmdline(command))
            code = subprocess.run(command).returncode
            say(f"build_live.py --run: exit code {code}")
            say(f"watch_game.py's monitor: {wait_records(monitor, log, start, MONITOR_SECONDS)}")
            if monitor.poll() is None:
                monitor.terminate()
                monitor.wait(30)
        for verb in (["disarm"], ["collect", "--no-rearm"]):
            done = subprocess.run([sys.executable, str(LIFT / "watch_game.py"), *verb, "--exe", EXE], capture_output=True, text=True,
                                  errors="replace")
            say(f"watch_game.py {' '.join(verb)}: " + " | ".join((done.stdout + done.stderr).strip().splitlines()[-3:]))
        recorder.join(watch_rungs.QUIET + 30)
        stop.set()
        recorder.join(30)
        program.close()
        if "result" in held:
            for path in watch_rungs.write_watched(records, EXE, program, {"windows": held["result"][0]}):
                say(f"written {path}")
        else:
            say(f"no window record: {held.get('error', 'the recorder did not end')}")
        say(f"watch_rungs.py vfs-log: exit code {watch_rungs.vfs_log(EXE, None, records, image=LIVE / EXE)}")
    (run_dir / "monitor_lines.txt").write_text(log.read_text(encoding="utf-8", errors="replace")[start:] if log.exists() else "",
                                               encoding="utf-8", newline="\n")
    folder, missing = keep_run(records, stamp, since)
    say(f"this run's records kept in {folder}")
    for line in missing:
        say(f"MISSING: {line}")
    if exit_code(code, missing) != code:
        say(f"exit code 1: {len(missing)} record(s) of this run missing")
    return exit_code(code, missing)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--menu", action="store_true", help=f"run to the menu: {' '.join(MENU_ARGS)}")
    ap.add_argument("--dpi-aware", choices=("0", "1"), default=None, help="passed to live.exe (0: no DPI declaration, the original's condition)")
    ap.add_argument("--front", choices=("0", "1"), default=None,
                    help="passed to live.exe (0: the runner does not ask for the foreground, the original's condition)")
    ap.add_argument("--fresh-profile", action="store_true", help="start on an empty profile (the one there is renamed)")
    ap.add_argument("--original", type=Path, default=milestones.CANONICAL_RECORDS,
                    help="where the original's records are copied from when the checkout has none (default: %(default)s)")
    ap.add_argument("--lock-wait", type=float, default=None, metavar="SECONDS", help="give up waiting for the lock or a slot after this long")
    ap.add_argument("live_args", nargs="*", help="live.exe's arguments (after --)")
    args = ap.parse_args(argv)
    live_args = [*(MENU_ARGS if args.menu else ()), *args.live_args, *(("--dpi-aware", args.dpi_aware) if args.dpi_aware else ()),
                 *(("--front", args.front) if args.front else ())]
    if not live_args:
        ap.error("give live.exe's arguments after --, or --menu")
    if not elevated():
        say("REFUSED: watch_game.py's trace sessions need an elevated prompt")
        return 2
    for line in copy_original(args.original, RECORDS):
        say(line)
    try:
        return watched_run(live_args, RECORDS, args.fresh_profile, args.lock_wait)
    except TimeoutError as error:
        say(f"gave up waiting: {error}")
        return 3


if __name__ == "__main__":
    sys.exit(main())
