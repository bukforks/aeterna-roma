"""One command for the live tier's checks.

    python scripts/lift/gate.py            every step
    python scripts/lift/gate.py --quick    the steps that need neither the game nor the built tier (what CI runs)
    python scripts/lift/gate.py --record   also write the ladder the run gives (port/lifted_live/milestones.json, README)
                                           and the start-up comparison (port/lifted_live/verify_init.json)
    python scripts/lift/gate.py --lock-wait S   wait at most S seconds for this checkout's lock and for the live-run
                                           slot; exit code 3 when one is not free by then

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
    native    scripts/lift/check_native.py (--quick: only its sse-compare check)
              the native stand-ins of port/native/ against the original bytes and against the lifted functions they
              replace, and live_sse.h's compare helpers against the instructions
    sync      scripts/lift/check_sync.py
              the runner's synchronisation shims (port/lifted_live/live_sync.c) against the Windows functions they
              stand for, many threads at once: results, last errors, stress totals, and a time limit per scenario
    audio     scripts/lift/check_audio_bridge.py
              the DirectSound bridge against the x86 SDK layout and the host's DirectSound 8, linked and included
              as live_main.c does (NOT CHECKED on a machine without an audio output device)
    openssl   scripts/lift/check_openssl_shims.py
              port/lifted_live/openssl_shims.c against the installed OpenSSL DLLs' exports and the image's exit path
    start-up  scripts/lift/compare_orig.py (--record under --record)
              the lifted DLL start-up against the original DLL in a 32-bit process; fails when the import calls or
              the DLL entry result differ in the result it has just written (generated/lifted/live/verify_init.json)
    run       scripts/lift/build_live.py --run
              builds and runs the game from entry_point. The run ends at a STOP until the port is complete, so its
              exit code is not the verdict: the step fails when a rung of the committed milestone ladder is no
              longer reached.

start-up warns when live.exe runs under a Windows compatibility layer (see compat_layer). start-up and run need the
game image and the built tier and are skipped, visibly, without them; openssl reads the game's files and is skipped
under --quick and without them; fast-rt needs neither and is skipped the same way in a checkout that has no such
header. start-up and run each hold the machine's
live-run slot (scripts/lift/live_lock.py) while they last, waiting for it when another run has it. With more than one
slot (AETERNA_LIVE_SLOTS), two runs of the same checkout still must not overlap: they share its last_run.txt and
profile, so the gate holds the lock of its checkout (live_lock.checkout_lock) for all its steps, and a build or run of
the same checkout started meanwhile waits for it.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_fast_rt  # noqa: E402
import live_lock  # noqa: E402
import milestones  # noqa: E402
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


def step_native(quick: bool) -> tuple[bool, str]:
    ok, text = command(str(LIFT / "check_native.py"), *(["--quick"] if quick else []))
    return ok, "\n".join(line for line in text.splitlines() if not line.startswith("    ") or "cases" in line)[-3000:]


def step_sync() -> tuple[bool, str]:
    ok, text = command(str(LIFT / "check_sync.py"))
    return ok, text.splitlines()[-1] if ok else "\n".join(line for line in text.splitlines() if not line.startswith(("same", "note", "    info")))[-3000:]


def compat_layer(exe: Path) -> str:
    """The application-compatibility layer Windows gives exe: a value named by its path under the AppCompatFlags
    Layers keys, or an inherited __COMPAT_LAYER. Windows puts it in the process environment as __COMPAT_LAYER,
    which the GetEnvironmentStringsW shim hands the guest: one variable more than the original's process has."""
    import os
    import winreg
    found = [f"inherited __COMPAT_LAYER={os.environ['__COMPAT_LAYER']}"] if os.environ.get("__COMPAT_LAYER") else []
    for hive, name in ((winreg.HKEY_CURRENT_USER, "HKCU"), (winreg.HKEY_LOCAL_MACHINE, "HKLM")):
        try:
            with winreg.OpenKey(hive, r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers") as key:
                found.append(f"{name} AppCompatFlags\\Layers: {winreg.QueryValueEx(key, str(exe))[0]}")
        except OSError:
            pass
    return "; ".join(found)


FRESH_STARTUP = GENERATED / "live" / "verify_init.json"  # compare_orig.py's result of this gate's run (--record: also committed)
LOCK_WAIT: list = [None]  # --lock-wait: seconds the slot is waited for (None: no limit)


def step_startup(record: bool) -> tuple[bool, str]:
    FRESH_STARTUP.unlink(missing_ok=True)  # a result an earlier run left is not this run's
    with live_lock.acquire("gate.py start-up", timeout=LOCK_WAIT[0]):  # compare_orig.py runs in this slot; a wait is shown here
        ok, text = command(str(LIFT / "compare_orig.py"), *(["--record"] if record else []))
    layer = compat_layer(GENERATED / "live" / "live.exe")
    note = (f"\nWARNING: live.exe runs with a compatibility layer ({layer}). Its environment then has __COMPAT_LAYER, "
            "which the guest's CRT copies like any variable: the lifted start-up makes one HeapAlloc (from 0x116ab77b) "
            "more than the original's. Not a code difference; a renamed copy of live.exe has no layer.") if layer else ""
    if not ok:
        return False, text[-3000:] + note
    ok, text = milestones.startup_check(ROOT, FRESH_STARTUP)
    return ok, text + note


def step_run(record: bool) -> tuple[bool, str]:
    with live_lock.acquire("gate.py run", timeout=LOCK_WAIT[0]):
        _, text = command(str(LIFT / "build_live.py"), "--run")  # ends at a STOP: see the module text
    before = json.loads(milestones.LADDER.read_text(encoding="utf-8"))
    after = milestones.build(ROOT, startup=FRESH_STARTUP)
    lost, gained = milestones.lost_and_gained(before, after)
    if record and not lost:
        milestones.main([])
    report = [f"stopped at: {after['run']['stopped_at']}", f"reached: {', '.join(r['title'] for r in after['rungs'] if r['reached']) or 'nothing'}"]
    report += [f"new: {', '.join(gained)}" + ("" if record else " (not recorded: run with --record)")] if gained else []
    report += [f"LOST: {', '.join(lost)}"] if lost else []
    return not lost, "\n".join(report) if after["run"]["stopped_at"] or after["rungs"][0]["reached"] else text[-3000:]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--quick", action="store_true", help="only the steps that need neither the game nor the built tier")
    ap.add_argument("--record", action="store_true", help="write the milestone ladder the run gives")
    ap.add_argument("--lock-wait", type=float, default=None, metavar="SECONDS",
                    help="wait at most this long for this checkout's lock and for a live-run slot (exit 3 after)")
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
             ("fast-rt", step_fast_rt, no_header), ("native", lambda: step_native(bool(why)), ""), ("sync", step_sync, ""),
             ("audio", step_audio, ""),
             ("openssl", step_openssl, "--quick" if args.quick else "" if IMAGE_PATH.exists() else "no game image in this checkout"),
             ("start-up", lambda: step_startup(args.record), why), ("run", lambda: step_run(args.record), why)]
    failed = []
    for name, fn, skip in steps:
        if skip:
            print(f"SKIPPED  {name}: {skip}", flush=True)
            continue
        t0 = time.perf_counter()
        ok, text = fn()
        print(f"{'ok      ' if ok else 'FAILED  '} {name} ({time.perf_counter() - t0:.0f} s)\n" + "\n".join("    " + line for line in text.splitlines()),
              flush=True)
        if not ok:
            failed.append(name)
    print("gate: " + (f"FAILED: {', '.join(failed)}" if failed else "passed" + (" (steps skipped)" if why or no_header else "")))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
