"""One command for the live tier's checks.

    python scripts/lift/gate.py            every step
    python scripts/lift/gate.py --quick    the steps that need neither the game nor the built tier (what CI runs)
    python scripts/lift/gate.py --record   also write the ladder the run gives (port/lifted_live/milestones.json, README),
                                           the run's status (port/lifted_live/status.json) and the start-up,
                                           entry_point and first-thread comparisons (port/lifted_live/verify_init.json,
                                           verify_entry.json, verify_first_thread.json)
    python scripts/lift/gate.py --lock-wait S   wait at most S seconds for this checkout's lock and for the live-run
                                           slot; exit code 3 when one is not free by then
    python scripts/lift/gate.py --records <dir>   compare the run's rungs by the watched records in <dir> (default
                                           milestones.default_records: generated/lifted/d3d_watch when it holds a record
                                           of the original game, else the canonical X:\\Sandbox\\aeterna-k\\records)

Steps, cheapest first; a failed step does not keep the later ones from running, and the exit code is 1 when any
failed:

    ledger    python -m unittest scripts/test_lift_ledger.py scripts/test_lift_live_ledger.py scripts/test_live_milestones.py
              scripts/test_build_live_core.py
              the committed lifted-tier ledgers and milestone ladder agree with the README and with the files they test,
              and build_live.py refuses an inventory the ledger did not verify
    bridge    scripts/lift/gen_d3d11_bridge.py --test
              the Direct3D bridge against the SDK headers and, end to end, against WARP
    input     port/lifted_live/test_live_input.c, built and run
              the live runner's scripted keyboard and mouse (--input, port/lifted_live/live_input.c), without the game
    fast-rt   scripts/lift/check_fast_rt.py
              the inline runtime header the live build gives its hottest functions (port/lifted_live/fast_inc/lift_rt.h)
              against lift_rt.c: every function it replaces, run on the same inputs, must leave the same state
    live-rt   scripts/lift/check_live_rt.py (--quick: without the inline leaves, which need the game image)
              the live runtime's own code (port/lifted_live/live_rt.c), which neither ledger runs, against what it
              stands in for: live_lock_* against the host's LOCK instructions, lift_leave (live_jump),
              lift_stub_insn, live_access_fault, live_env_access_fault, and live_ops.INLINE_LEAFS against the lifted
              callees; mutants of live_rt.c must each be caught
    native   scripts/lift/check_native.py (--quick: only its sse-compare check)
              the native stand-ins of port/native/ against the original bytes and against the lifted functions they
              replace, and live_sse.h's compare helpers against the instructions
    native-admit  scripts/lift/verify_native.py check (--quick: without the build's lifting and the recorded calls)
              port/native/admitted.json is of the stand-ins live_ops.NATIVE lists, of their sources now and of their
              lifted functions' ledger rows now, and its counts admit them; without --quick also the build's
              lifting of those functions and both harnesses on the recorded calls again (when on this machine)
    sync      scripts/lift/check_sync.py
              the runner's synchronisation shims (port/lifted_live/live_sync.c) against the Windows functions they
              stand for, many threads at once: results, last errors, stress totals, and a time limit per scenario
    atomic    scripts/lift/check_atomic.py
              the live build's atomic helpers (port/lifted_live/live_rt.c, live_lock_*) against the locked
              instructions (result, memory, flags), then eight threads on shared cells: totals, no lost update
    heap      scripts/lift/check_heap.py
              the runner's process heap (port/lifted_live/live_heap.c) on its own: where blocks go, whole-page runs
              joined and reused, the two ends meeting, random requests on one thread and on eight
    audio     scripts/lift/check_audio_bridge.py
              the DirectSound bridge against the x86 SDK layout and the host's DirectSound 8, linked and included
              as live_main.c does (NOT CHECKED on a machine without an audio output device)
    openssl   scripts/lift/check_openssl_shims.py
              port/lifted_live/openssl_shims.c against the installed OpenSSL DLLs' exports and the image's exit path
    build     scripts/lift/build_live.py
              builds lifted.dll and live.exe from this checkout, outside the live-run slot and before the steps
              that run them; when it fails, those steps fail without running
    start-up  scripts/lift/compare_orig.py (--record under --record)
              the lifted DLL start-up against the original DLL in a 32-bit process; fails when the import calls or
              the DLL entry result differ in the result it has just written (generated/lifted/live/verify_init.json)
    entry     scripts/lift/compare_orig.py --entry (--record --entry under --record)
              both runs on from the DLL entry through entry_point to the call of the game's main function
              (0x100ed3c0); fails when milestones.entry_check fails on the result it has just written
              (generated/lifted/live/verify_entry.json): import calls, memory, the engine's VirtualAlloc regions,
              the files written to the profile folder
    first-thread  scripts/lift/compare_orig.py --entry 1169b63d (--record --entry 1169b63d under --record)
              the same, on to the main thread's first call of the C runtime's _beginthreadex (0x1169b63d), before
              the run's first thread; the result generated/lifted/live/verify_first_thread.json. A comparison of its
              own beside the ladder: no rung counts it
    eh        live.exe --selftest-eh CreateMutexW --max-insns SELFTEST_INSNS (its log: last_eh_run.txt)
              at the first CreateMutexW call, real throw and fault paths of the image through the runner's guest SEH
              (live_main.c eh_selftest); fails unless the run says "exception self-test passed" and ends at the
              instruction budget
    re-entry  live.exe --selftest-reenter 1 --max-insns SELFTEST_INSNS (its log: last_re-entry_run.txt)
              a nested guest call before every import call; fails unless the run gets through the DLL entry to
              entry_point with no re-entry failure and ends at the instruction budget
    run       scripts/lift/build_live.py --run --run-only -- <milestones.LADDER_RUN_ARGS>
              runs the game from entry_point with the scripted input the ladder is recorded from (the click on the
              front end's Start Prologue button, then on the loading screen's "Press any key to continue" bar at the
              same place every 50 frames) until 10 s after the battle's conflict-phase probe (0x1018583f), at
              the latest after 900 s; --max-insns 0 lifts the default budget of 200e9 instructions per guest thread.
              The step fails when a rung of the committed milestone
              ladder is no longer reached or compared, and when the run changed the desktop's display mode
              (status.json display_mode_changed: live.exe's report or build_live.py's readings before and after);
              it shows the client area, the compatibility layer and the display mode the run had, since the click
              is given for a 3840x2160 client area and scaled to the real one, and the watched records' folder.
    display   the desktop's display mode when the gate began and when it ended (run_log.desktop_modes); fails when
              they differ: no step may change it

start-up, entry and first-thread say first when live.exe runs under a Windows compatibility layer (run_log.compat_layer):
compare_orig.py then runs the lifted side from a path without one (compare_orig.lifted_exe), and only a layer on that
path too makes the result not comparable. build, start-up, entry, first-thread, eh, re-entry and run need the game
image and the built tier and are skipped, visibly, without them; openssl reads the game's files and is skipped
under --quick and without them; fast-rt needs neither and is skipped the same way in a checkout that has no such
header. start-up, entry, first-thread, eh, re-entry and run each take the machine
exclusively (scripts/lift/live_lock.py: every live-run slot) while they last, waiting for the slots when another run
has one: they compare with the original's records and the ladder the run step writes is one, so no other run shares
the machine with them. Two runs of the same checkout must not overlap either: they share its last_run.txt and
profile, so the gate holds the lock of its checkout (live_lock.checkout_lock) for all its steps, and a build or run of
the same checkout started meanwhile waits for it.

Under GitHub Actions (GITHUB_ACTIONS set) each distinct NOT CHECKED line of a step is also printed as a warning
annotation (annotations()); the verdict and the last line are the same as without it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_fast_rt  # noqa: E402
import live_lock  # noqa: E402
import milestones  # noqa: E402
import run_log  # noqa: E402
from image import GENERATED, IMAGE_PATH, ROOT  # noqa: E402

LIFT = Path(__file__).resolve().parent


def command(*args: str) -> tuple[bool, str]:
    proc = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True, errors="replace")
    text = (proc.stdout + proc.stderr).strip()
    return proc.returncode == 0, text


def step_ledger() -> tuple[bool, str]:
    ok, text = command("-m", "unittest", "scripts/test_lift_ledger.py", "scripts/test_lift_live_ledger.py",
                       "scripts/test_live_milestones.py", "scripts/test_build_live_core.py")
    return ok, text.splitlines()[-1] if ok else text[-3000:]


def step_bridge() -> tuple[bool, str]:
    ok, text = command(str(LIFT / "gen_d3d11_bridge.py"), "--test")
    return ok, "\n".join(line for line in text.splitlines() if "checks passed" in line or "NOT CHECKED" in line) if ok else text[-3000:]


def step_input() -> tuple[bool, str]:
    from toolchain import BuildError, run_tool
    out = GENERATED / "input_check"
    out.mkdir(parents=True, exist_ok=True)
    exe = out / "test_live_input.exe"
    try:
        run_tool(["cl", "/nologo", "/W4", "/WX", "/std:c17", "/TC", f"/Fo{out}\\", f"/Fe{exe}",
                  str(ROOT / "port" / "lifted_live" / "test_live_input.c")], cwd=out)
    except BuildError as e:
        return False, str(e)[-3000:]
    proc = subprocess.run([str(exe)], capture_output=True, text=True, errors="replace")
    text = (proc.stdout + proc.stderr).strip()
    return proc.returncode == 0, text.splitlines()[-1] if proc.returncode == 0 and text else text[-3000:]


def step_audio() -> tuple[bool, str]:
    ok, text = command(str(LIFT / "check_audio_bridge.py"))
    return ok, "\n".join(line for line in text.splitlines() if "checks passed" in line or "NOT CHECKED" in line) if ok else text[-3000:]


def step_openssl() -> tuple[bool, str]:
    ok, text = command(str(LIFT / "check_openssl_shims.py"))
    return ok, text[-3000:]


def step_fast_rt() -> tuple[bool, str]:
    ok, text = command(str(LIFT / "check_fast_rt.py"))
    return ok, text.splitlines()[-1] if ok else "\n".join(line for line in text.splitlines() if ": checked " not in line)[-3000:]


def step_live_rt(quick: bool) -> tuple[bool, str]:
    ok, text = command(str(LIFT / "check_live_rt.py"), *(["--quick"] if quick else []))
    return ok, text.splitlines()[-1] if ok else "\n".join(line for line in text.splitlines() if " 0 mismatches" not in line)[-3000:]


def step_native(quick: bool) -> tuple[bool, str]:
    ok, text = command(str(LIFT / "check_native.py"), *(["--quick"] if quick else []))
    return ok, "\n".join(line for line in text.splitlines() if not line.startswith("    ") or "cases" in line)[-3000:]


def step_native_admit(quick: bool) -> tuple[bool, str]:
    """verify_native.py check: port/native/admitted.json is of this checkout's stand-ins, their sources and their
    lifted functions' ledger rows; without --quick also the build's lifting and the recorded calls again."""
    ok, text = command(str(LIFT / "verify_native.py"), "check", *(["--quick"] if quick else []))
    return ok, text[-3000:]


def step_sync() -> tuple[bool, str]:
    ok, text = command(str(LIFT / "check_sync.py"))
    return ok, text.splitlines()[-1] if ok else "\n".join(line for line in text.splitlines() if not line.startswith(("same", "note", "    info")))[-3000:]


def step_atomic() -> tuple[bool, str]:
    ok, text = command(str(LIFT / "check_atomic.py"))
    return ok, text.splitlines()[-1] if ok else "\n".join(line for line in text.splitlines() if not line.startswith("ok "))[-3000:]


def step_heap() -> tuple[bool, str]:
    ok, text = command(str(LIFT / "check_heap.py"))
    return ok, text.splitlines()[-1] if ok else "\n".join(line for line in text.splitlines() if not line.startswith("ok "))[-3000:]


compat_layer = run_log.compat_layer  # moved to run_log.py: every launcher prints it (run_log.launcher_line)
LIVE = GENERATED / "live"
FRESH_STARTUP = LIVE / "verify_init.json"  # compare_orig.py's result of this gate's run (--record: also committed)
FRESH_ENTRY = LIVE / "verify_entry.json"  # compare_orig.py --entry's, the same way
FRESH_FIRST_THREAD = LIVE / "verify_first_thread.json"  # compare_orig.py --entry FIRST_THREAD_STOP's, the same way
FIRST_THREAD_STOP = "1169b63d"  # compare_orig.FIRST_THREAD_STOP: _beginthreadex, first called before the run's first thread
STATUS = LIVE / "status.json"  # build_live.py's status of the last run (--record: also committed, as RECORDED_STATUS)
RECORDED_STATUS = ROOT / "port" / "lifted_live" / "status.json"
LOCK_WAIT: list = [None]  # --lock-wait: seconds the slot is waited for (None: no limit)
# The self-tests' instruction budget, per guest thread: past the first CreateMutexW call (the exception self-test's
# place) and past the start of entry_point.
SELFTEST_INSNS = "30000000000"
NEEDS_BUILD = ("start-up", "entry", "first-thread", "eh", "re-entry", "run")  # the steps that run what the build step builds


def step_build() -> tuple[bool, str]:
    ok, text = command(str(LIFT / "build_live.py"))  # outside the slot: a run of another checkout goes on meanwhile
    return ok, "\n".join(line for line in text.splitlines() if ", total " in line) if ok else text[-3000:]


def comparison_layers() -> tuple[str, str]:
    """The compatibility layer of live.exe's path, and that of the path compare_orig.py runs the lifted side from:
    live.exe's, or while it has one, unlayered\\live.exe's (compare_orig.lifted_exe). Read in the comparison's slot."""
    exe = LIVE / "live.exe"
    own = compat_layer(exe)
    return own, compat_layer(exe.parent / "unlayered" / "live.exe") if own else own


def layer_note(own: str, layer: str) -> str:
    # With a layer the guest's environment has __COMPAT_LAYER, which its CRT copies like any variable: the lifted
    # start-up makes one HeapAlloc (from 0x116ab77b) more than the original's. Not a code difference.
    if layer:
        return (f"NOT COMPARABLE on this path: live.exe runs with a compatibility layer ({layer}), so the lifted start-up "
                "has one environment variable (and one HeapAlloc, from 0x116ab77b) more than the original's. The comparison:\n")
    return (f"live.exe's path has a compatibility layer ({own}): the lifted side ran from unlayered\\live.exe, whose path "
            "has none, as orig32.exe's has none\n") if own else ""


def step_startup(record: bool) -> tuple[bool, str]:
    with live_lock.acquire("gate.py start-up", timeout=LOCK_WAIT[0]):  # compare_orig.py runs in this slot; a wait is shown here
        FRESH_STARTUP.unlink(missing_ok=True)  # a result an earlier run left is not this run's (gone only once one starts)
        own, layer = comparison_layers()  # the run's, read in its slot (build_live.run_live)
        ok, text = command(str(LIFT / "compare_orig.py"), *(["--record"] if record else []))
    head = layer_note(own, layer)
    if not ok:
        return False, head + text[-3000:]
    ok, text = milestones.startup_check(ROOT, FRESH_STARTUP)
    return ok, head + text


def step_entry(record: bool, name: str = "entry", stop: tuple[str, ...] = (), fresh: Path | None = None) -> tuple[bool, str]:
    """The entry step, and with name, stop and fresh the comparison to another named stop of compare_orig.py --entry
    (first-thread) and the result file it writes."""
    fresh = fresh or FRESH_ENTRY
    with live_lock.acquire(f"gate.py {name}", timeout=LOCK_WAIT[0]):  # compare_orig.py --entry runs in this slot
        fresh.unlink(missing_ok=True)
        own, layer = comparison_layers()
        ok, text = command(str(LIFT / "compare_orig.py"), *(["--record"] if record else []), "--entry", *stop)
    head = layer_note(own, layer)
    if not ok:
        return False, head + text[-3000:]
    ok, text = milestones.entry_check(ROOT, fresh)
    return ok, head + text


def step_first_thread(record: bool) -> tuple[bool, str]:
    return step_entry(record, "first-thread", (FIRST_THREAD_STOP,), FRESH_FIRST_THREAD)


def selftest(name: str, *args: str) -> str:
    """live.exe with the arguments build_live.run_live gives it and args, in a slot of its own; its log is
    generated/lifted/live/last_<name>_run.txt and its profile folder selftest_profile. Returns the output."""
    exe = LIVE / "live.exe"
    with live_lock.acquire(f"gate.py {name}", timeout=LOCK_WAIT[0]):
        layer = compat_layer(exe)
        _, out, err = run_log.run([exe, "--image", LIVE / "image.bin", "--game-dir", IMAGE_PATH.parent,
                                   "--profile", LIVE / "selftest_profile", *args], LIVE / f"last_{name}_run.txt",
                                  timeout=1800)
    return f"launcher: compatibility layer of {exe}: {layer or 'none'}\n" + out + err


def budget_stop(text: str) -> tuple[bool, str]:
    """Whether the run ended at the instruction budget and nowhere else, and its STOP line."""
    stop = re.search(r"^STOP: (.*)$", text, re.M)
    return bool(stop) and stop.group(1).startswith("instruction budget reached"), stop.group(0) if stop else "no STOP line"


def step_eh() -> tuple[bool, str]:
    text = selftest("eh", "--selftest-eh", "CreateMutexW", "--max-insns", SELFTEST_INSNS)
    checks = re.findall(r"^exception self-test: .*$", text, re.M)
    passed = re.search(r"^exception self-test passed$", text, re.M) is not None
    at_budget, stop = budget_stop(text)
    lines = [f"exception self-test {'passed' if passed else 'NOT passed'}: {len(checks)} checks passed", stop]
    return passed and at_budget, "\n".join(lines) if passed and at_budget else "\n".join(lines) + "\n" + text[-3000:]


def step_reentry() -> tuple[bool, str]:
    text = selftest("re-entry", "--selftest-reenter", "1", "--max-insns", SELFTEST_INSNS)
    reached = [line for line in re.findall(r"^(?:REACHED: DLL entry returned 1 .*|launcher: blocks .*)$", text, re.M)]
    at_budget, stop = budget_stop(text)
    ok = at_budget and len(reached) == 2 and "re-entry self-test failed" not in text
    return ok, "\n".join([*reached, stop]) if ok else "\n".join([*reached, stop]) + "\n" + text[-3000:]


def record_status() -> str:
    """--record, once the ladder is written: the run's status (build_live.py's) beside it, naming the folder the ladder's
    log is kept in, as build_live.py --run --record names its own. Nothing when the status is not that log's."""
    status, run = json.loads(STATUS.read_text(encoding="utf-8")), json.loads(milestones.LADDER.read_text(encoding="utf-8"))["run"]
    if status.get("log_sha256") != run.get("log_sha256"):
        return f"not recorded: {STATUS} is not the status of the run the ladder was written from"
    status["archive"] = run.get("archive")
    RECORDED_STATUS.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8", newline="\n")
    return f"recorded: {milestones.LADDER.name}, {RECORDED_STATUS.name}"


def step_run(record: bool, records: Path | None = None) -> tuple[bool, str]:
    records = milestones.default_records(ROOT) if records is None else records
    with live_lock.acquire("gate.py run", timeout=LOCK_WAIT[0]):
        STATUS.unlink(missing_ok=True)  # an earlier run's is not this one's (gone only once this one has the slot)
        _, text = command(str(LIFT / "build_live.py"), "--run", "--run-only", "--", *milestones.LADDER_RUN_ARGS)
    before = json.loads(milestones.LADDER.read_text(encoding="utf-8"))
    after = milestones.build(ROOT, records, startup=FRESH_STARTUP, entry=FRESH_ENTRY)
    lost, gained = milestones.lost_and_gained(before, after)
    status = json.loads(STATUS.read_text(encoding="utf-8")) if STATUS.exists() else {}
    log = (LIVE / "last_run.txt").read_text(encoding="utf-8", errors="replace") if status else ""
    report = [f"stopped at: {after['run']['stopped_at']}", f"reached: {', '.join(r['title'] for r in after['rungs'] if r['reached']) or 'nothing'}",
              f"compared: {', '.join(r['title'] for r in after['rungs'] if r['compared']) or 'nothing'}",
              f"client area {status.get('client_area') or 'not known'}, compatibility layer {status.get('compat_layer') or 'not known'}; "
              f"live.exe {subprocess.list2cmdline(milestones.LADDER_RUN_ARGS)}", f"watched records: {records}"]
    report += re.findall(r"^(?:REACHED: guest address .*|REACHED: stopped .*|REACHED: ran .*|window: .*)$", log, re.M)
    report += [f"new: {', '.join(gained)}" + ("" if record else " (not recorded: run with --record)")] if gained else []
    report += [f"LOST: {', '.join(lost)}"] if lost else []
    report += [f"display mode: {status.get('display_mode_before') or 'not read'} before the run, "
               f"{status.get('display_mode_after') or 'not read'} after it"] if status else []
    changed = status.get("display_mode_changed") or ""
    report += [f"DISPLAY MODE CHANGED by the run, which no run may: {changed}"] if changed else []
    if record and not lost and not changed:
        written = milestones.main(["--records", str(records)]) == 0
        report += [record_status() if written and status else
                   "not recorded: " + ("milestones.py wrote no ladder" if not written else f"no {STATUS} of this run")]
    return not lost and not changed, ("\n".join(report) if after["run"]["stopped_at"] or after["rungs"][0]["reached"]
                                      else text[-3000:] + ("\n" + report[-1] if changed else ""))


def annotations(name: str, text: str) -> list[str]:
    """A GitHub Actions warning for each distinct line of a step's text that says NOT CHECKED, so that a step passing
    with parts it could not check (bridge without d3dx11_42.dll, audio without an output device) shows as one on the
    run's page. Printed only under GITHUB_ACTIONS; the step's verdict is unchanged."""
    return [f"::warning title=gate {name}::{line.strip().replace('%', '%25')}"
            for line in dict.fromkeys(text.splitlines()) if "NOT CHECKED" in line]


def display_check(at_start: str) -> tuple[bool, str]:
    """The last step: the desktop's display mode as the gate began (at_start) and now."""
    now = run_log.desktop_modes()
    if now != at_start:
        return False, f"CHANGED while the gate ran, which no step may: {at_start} when it began, {now} at its end"
    return True, f"{now} when the gate began and at its end"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--quick", action="store_true", help="only the steps that need neither the game nor the built tier")
    ap.add_argument("--record", action="store_true", help="write the milestone ladder the run gives")
    ap.add_argument("--lock-wait", type=float, default=None, metavar="SECONDS",
                    help="wait at most this long for this checkout's lock and for a live-run slot (exit 3 after)")
    ap.add_argument("--records", type=Path, default=None,
                    help="folder of the watched records the run's rungs are compared by (milestones.py --records; "
                         "default: milestones.default_records)")
    args = ap.parse_args(argv)
    LOCK_WAIT[0] = args.lock_wait
    try:
        live_lock.checkout_lock("gate.py" + (" --quick" if args.quick else "") + (" --record" if args.record else ""),
                                timeout=args.lock_wait)  # released at exit
        return run_steps(args)
    except TimeoutError as error:
        print(f"gate: {error}", flush=True)
        return 3


def run_steps(args) -> int:
    """main's work, in the lock of this checkout."""
    built = IMAGE_PATH.exists() and (GENERATED / "live" / "core").exists()
    why = "--quick" if args.quick else "" if built else "no game image or no built tier in this checkout"
    no_header = "" if check_fast_rt.header_path(ROOT).exists() else f"no {check_fast_rt.HEADER.as_posix()} in this checkout"
    steps = [("ledger", step_ledger, ""), ("bridge", step_bridge, ""), ("input", step_input, ""),
             ("fast-rt", step_fast_rt, no_header), ("live-rt", lambda: step_live_rt(bool(why)), ""),
             ("native", lambda: step_native(bool(why)), ""),
             ("native-admit", lambda: step_native_admit(bool(why)), ""), ("sync", step_sync, ""),
             ("atomic", step_atomic, ""), ("heap", step_heap, ""), ("audio", step_audio, ""),
             ("openssl", step_openssl, "--quick" if args.quick else "" if IMAGE_PATH.exists() else "no game image in this checkout"),
             ("build", step_build, why), ("start-up", lambda: step_startup(args.record), why),
             ("entry", lambda: step_entry(args.record), why), ("first-thread", lambda: step_first_thread(args.record), why),
             ("eh", step_eh, why), ("re-entry", step_reentry, why),
             ("run", lambda: step_run(args.record, args.records.resolve() if args.records else None), why)]
    display_at_start = run_log.desktop_modes()
    steps.append(("display", lambda: display_check(display_at_start), ""))
    failed = []
    for name, fn, skip in steps:
        if skip:
            print(f"SKIPPED  {name}: {skip}", flush=True)
            continue
        t0 = time.perf_counter()
        ok, text = (False, "not run: the build step failed") if name in NEEDS_BUILD and "build" in failed else fn()
        print(f"{'ok      ' if ok else 'FAILED  '} {name} ({time.perf_counter() - t0:.0f} s)\n" + "\n".join("    " + line for line in text.splitlines()),
              flush=True)
        for line in annotations(name, text) if os.environ.get("GITHUB_ACTIONS") else []:
            print(line, flush=True)
        if not ok:
            failed.append(name)
    print("gate: " + (f"FAILED: {', '.join(failed)}" if failed else "passed" + (" (steps skipped)" if why or no_header else "")))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
