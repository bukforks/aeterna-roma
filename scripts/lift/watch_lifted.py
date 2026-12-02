r"""Runs this checkout's live.exe once under the rung watchers, in one live-run slot, and keeps the lifted side's records
next to the original's, so that compare_rungs.py and milestones.py compare the two.

    python scripts/lift/watch_lifted.py [--lock-wait S] [--fresh-profile] -- <live.exe arguments>
    python scripts/lift/watch_lifted.py --menu [--dpi-aware 0] [--front 0] [--fresh-profile]     a run to the menu (MENU_ARGS)
    python scripts/lift/watch_lifted.py --menu --original-conditions                             the same, in the original's conditions
    python scripts/lift/watch_lifted.py --menu --original-conditions --preferences-from <records>\conditions_<stamp>.json
                                                                       and on the preferences that launch of the original had

--original-conditions is --dpi-aware 0 --behind --game-mirror --fresh-profile: the conditions of the original's record
of 2026-11-30 (X:\Sandbox\aeterna-k\records\runs\20261130_210657\launch.json and launch.txt) that a lifted run can take:
  - no DPI declaration (Rome2.exe makes none; its window has DPI awareness 0): live.exe --dpi-aware 0;
  - the window behind the foreground one (its launcher could not pass the right to take the foreground window,
    "AllowSetForegroundWindow: Windows error 5"): --behind, build_live.py --run --behind (run_log.behind) and live.exe
    --front 0;
  - the game folder itself, not a junction to it (launch.json "cwd"): --game-mirror, live.exe --game-dir of the
    mirror scripts/lift/game_mirror.py makes, which must pass its check first; --allow-writes is refused with it. The
    game folder (X:\decompilation\Total War Rome II, whose files the mirror's hard links are) is listed before and after
    the run as run_original.py lists it (size and modification time of every file and folder, its digest is launch.json's
    "game_folder_before"): a change fails the run;
  - an empty profile (run_original.py moves Rome2_autotest away first): --fresh-profile.
The command line stays a condition of every lifted run (no -sptest; docs/live_import_policy.md, GetCommandLineA).
What the run had is written to runs/<stamp>/conditions.json, and the launcher's lines to runs/<stamp>/launcher.txt.

--preferences-from <records>\conditions_<stamp>.json (with --fresh-profile): the preferences an original launch started
on. Since 2026-12-01 run_original.py gives each launch's empty -sptest profile a scripts\preferences.script.txt
(its WINDOWED: "gfx_fullscreen false;") and writes what it wrote into that file ("preferences_written": its lines, the
SHA-256 of the file, "read_back"). The same bytes go into the empty profile of the lifted run, at
<profile>\The Creative Assembly\Rome2\scripts\preferences.script.txt: the game's folder there is "Rome2", not
"Rome2_autotest", because a lifted run has no -sptest, and that is the path live.exe's run D opened for it
(runs/20261201_184349/records/lifted_files.txt line 42). The file is made from the lines, each "<line>;" and CR LF as
the game writes its own, and nothing is run unless those bytes have the SHA-256 the conditions give, the original's
launch read them back as written, and they read back as written here. conditions.json says what was written
("preferences_at_start") and what the file held when the run ended ("preferences_at_end").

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
import game_mirror
import live_lock
import milestones
import provenance
import run_original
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
PREFERENCES = Path("The Creative Assembly") / "Rome2" / "scripts" / "preferences.script.txt"  # in the profile (--preferences-from)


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


def original_preferences(conditions: Path) -> tuple[bytes, dict]:
    """The preferences.script.txt an original launch started on, from its conditions_<stamp>.json (module text,
    --preferences-from): the bytes and what conditions.json says of them. ValueError when the conditions give no such
    file, the launch did not read it back as written, or the bytes made from its lines have another SHA-256."""
    said = json.loads(conditions.read_text(encoding="utf-8")).get("preferences_written") or {}
    lines, sha = said.get("lines"), said.get("sha256")
    if not lines or not sha:
        raise ValueError(f"{conditions}: no preferences_written with its lines and SHA-256")
    if not str(said.get("read_back", "")).startswith("as written"):
        raise ValueError(f"{conditions}: the launch read its preferences back as {said.get('read_back')!r}, not as written")
    data = "".join(f"{line};\r\n" for line in lines).encode("ascii")
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError(f"{conditions}: the lines {lines}, each '<line>;' and CR LF, do not have the SHA-256 {sha}")
    return data, {"from": str(conditions), "lines": lines, "sha256": sha}

def seed_preferences(profile: Path, data: bytes, said: dict) -> dict:
    """Writes the preferences into the empty profile (PREFERENCES) and reads them back; what conditions.json says
    (preferences_at_start). ValueError when they do not read back as written."""
    path = profile / PREFERENCES
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if path.read_bytes() != data:
        raise ValueError(f"{path} did not read back as written")
    return {**said, "path": str(path), "read_back": "as written"}

def preferences_state(profile: Path) -> dict | None:
    """The size and SHA-256 of the profile's preferences.script.txt, None when it has none (preferences_at_end)."""
    path = profile / PREFERENCES
    if not path.is_file():
        return None
    data = path.read_bytes()
    return {"path": str(path), "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}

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


def tee(command: list[str], path: Path) -> int:
    """Runs command with its output printed and written to path as it comes. Returns its exit code."""
    with open(path, "w", encoding="utf-8", newline="\n") as kept:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", bufsize=1)
        for line in proc.stdout:
            print(line, end="", flush=True)
            kept.write(line)
            kept.flush()
        return proc.wait()


def read_status(path: Path, since: float) -> dict:
    """status.json of this run (build_live.py --run writes it), {} when this run wrote none."""
    try:
        return json.loads(path.read_text(encoding="utf-8")) if written_since(path, since) else {}
    except ValueError:
        return {}


def watched_run(live_args: list[str], records: Path, fresh_profile: bool, lock_wait: float | None, behind: bool = False,
                mirror: Path | None = None, preferences: tuple[bytes, dict] | None = None) -> int:
    w = watch_game.Watch(EXE)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    run_dir = records / "runs" / stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    with live_lock.checkout_lock("watch_lifted.py", timeout=lock_wait), live_lock.acquire("live.exe (watch_lifted.py)", timeout=lock_wait):
        if etw.query_session(w.session) is not None or etw.claimed(w.monitor):
            say(f"REFUSED: the session {w.session} or a monitor of {EXE} is open; end it (`python scripts/lift/watch_game.py "
                f"disarm --exe {EXE}`) and start again")
            return 2
        game, mirror_said = game_mirror.game_folder(), []
        if mirror is not None:
            ok, mirror_said = game_mirror.check(game, mirror)
            for line in mirror_said:
                say(f"game_mirror.py check: {line}")
            if not ok:
                say("REFUSED: the game mirror does not pass its check (python scripts/lift/game_mirror.py build); nothing was run")
                return 2
            live_args = [*live_args, "--game-dir", str(mirror)]  # live.exe takes the last --game-dir: after build_live.py's
        game_before = run_original.snapshot(game)
        say(f"the game folder {game}: {len(game_before):,} files and folders, digest {run_original.snapshot_digest(game_before)}")
        since = time.time()  # what this run's watchers and runner write is newer than this (keep_run)
        profile = LIVE / "profile"
        if fresh_profile and profile.exists():
            aside = LIVE / f"profile_{stamp}"
            profile.rename(aside)
            say(f"{profile} renamed to {aside.name}: the run starts on an empty profile")
        at_start = None
        if preferences is not None:
            try:
                at_start = seed_preferences(profile, *preferences)
            except (OSError, ValueError) as error:
                say(f"REFUSED: the preferences of {preferences[1]['from']} were not written: {error}; nothing was run")
                return 2
            say(f"{at_start['path']}: {'; '.join(at_start['lines'])} (SHA-256 {at_start['sha256']}), read back as written, "
                f"the preferences of {at_start['from']}")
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
            command = [sys.executable, str(LIFT / "build_live.py"), "--run", "--run-only", *(("--behind",) if behind else ()), "--", *live_args]
            say("run: " + subprocess.list2cmdline(command))
            code = tee(command, run_dir / "launcher.txt")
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
        game_after = run_original.snapshot(game)
    changed = run_original.snapshot_diff(game_before, game_after)
    say(f"the game folder {game}: " + (f"unchanged by the run" if not changed else f"FAILED: CHANGED during the run, {len(changed)} difference(s): {changed[:10]}"))
    status = read_status(LIVE / "status.json", since)
    game_dir = mirror if mirror is not None else game_mirror.CHECKOUT_GAME
    conditions = {"stamp": stamp, "live_args": live_args, "behind": behind, "foreground": status.get("foreground"),
                  "game_dir": str(game_dir), "game_dir_reparse_point": any(game_mirror.reparse(p) for p in (game_dir, *game_dir.parents)),
                  "game_mirror_check": mirror_said, "game_folder": str(game),
                  "game_folder_before": {"files": len(game_before), "digest": run_original.snapshot_digest(game_before)},
                  "game_folder_differences": changed, "preferences_at_start": at_start, "preferences_at_end": preferences_state(profile),
                  **{key: status.get(key) for key in ("compat_layer", "compat_layer_at_end", "display_mode_before", "display_mode_after",
                                                      "live_slot")}}
    (run_dir / "conditions.json").write_text(json.dumps(conditions, indent=2) + "\n", encoding="utf-8", newline="\n")
    (run_dir / "monitor_lines.txt").write_text(log.read_text(encoding="utf-8", errors="replace")[start:] if log.exists() else "",
                                               encoding="utf-8", newline="\n")
    folder, missing = keep_run(records, stamp, since)
    say(f"this run's records kept in {folder}")
    for line in missing:
        say(f"MISSING: {line}")
    if exit_code(code, missing) != code:
        say(f"exit code 1: {len(missing)} record(s) of this run missing")
    return exit_code(code, missing) or (1 if changed else 0)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--menu", action="store_true", help=f"run to the menu: {' '.join(MENU_ARGS)}")
    ap.add_argument("--dpi-aware", choices=("0", "1"), default=None, help="passed to live.exe (0: no DPI declaration, the original's condition)")
    ap.add_argument("--front", choices=("0", "1"), default=None,
                    help="passed to live.exe (0: the runner does not ask for the foreground, the original's condition)")
    ap.add_argument("--fresh-profile", action="store_true", help="start on an empty profile (the one there is renamed)")
    ap.add_argument("--behind", action="store_true",
                    help="the original's foreground condition: build_live.py --run --behind (run_log.behind) and live.exe --front 0")
    ap.add_argument("--game-mirror", type=Path, nargs="?", const=game_mirror.MIRROR, default=None, metavar="DIR",
                    help="run from the game mirror (default %(const)s), which must pass game_mirror.py check; --allow-writes is refused")
    ap.add_argument("--original-conditions", action="store_true",
                    help="--dpi-aware 0 --behind --game-mirror --fresh-profile (the module text)")
    ap.add_argument("--preferences-from", type=Path, default=None, metavar="CONDITIONS",
                    help="with --fresh-profile: the preferences.script.txt the original's launch of this conditions_<stamp>.json started on")
    ap.add_argument("--original", type=Path, default=milestones.CANONICAL_RECORDS,
                    help="where the original's records are copied from when the checkout has none (default: %(default)s)")
    ap.add_argument("--lock-wait", type=float, default=None, metavar="SECONDS", help="give up waiting for the lock or a slot after this long")
    ap.add_argument("live_args", nargs="*", help="live.exe's arguments (after --)")
    args = ap.parse_args(argv)
    if args.original_conditions:
        args.dpi_aware, args.behind, args.fresh_profile = "0", True, True
        args.game_mirror = args.game_mirror or game_mirror.MIRROR
    if args.behind and args.front == "1":
        ap.error("--behind gives live.exe --front 0")
    live_args = [*(MENU_ARGS if args.menu else ()), *args.live_args, *(("--dpi-aware", args.dpi_aware) if args.dpi_aware else ()),
                 *(("--front", "0") if args.behind else ("--front", args.front) if args.front else ())]
    if not live_args:
        ap.error("give live.exe's arguments after --, or --menu")
    if args.preferences_from is not None and not args.fresh_profile:
        ap.error("--preferences-from needs --fresh-profile: the original's launch started on a profile holding only that file")
    if args.game_mirror is not None and "--allow-writes" in live_args:
        say("REFUSED: --allow-writes with --game-mirror: the mirror's files are the game folder's (game_mirror.py)")
        return 2
    preferences = None
    if args.preferences_from is not None:
        try:
            preferences = original_preferences(args.preferences_from.absolute())
        except (OSError, ValueError) as error:
            say(f"REFUSED: {error}")
            return 2
    if not elevated():
        say("REFUSED: watch_game.py's trace sessions need an elevated prompt")
        return 2
    for line in copy_original(args.original, RECORDS):
        say(line)
    try:
        return watched_run(live_args, RECORDS, args.fresh_profile, args.lock_wait, args.behind,
                           None if args.game_mirror is None else Path(args.game_mirror).absolute(), preferences)
    except TimeoutError as error:
        say(f"gave up waiting: {error}")
        return 3


if __name__ == "__main__":
    sys.exit(main())
