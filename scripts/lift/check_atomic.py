"""The live build's atomic helpers (port/lifted_live/live_rt.c, live_lock_*) against the processor's locked
instructions, and under contention.

    python scripts/lift/check_atomic.py          every check
    python scripts/lift/check_atomic.py --long   ten times the contention iterations

Builds port/lifted_live/test_live_atomic.c with live_rt.c itself: live_rt.c with the flags build_live.py compiles it
with for lifted.dll (toolchain.RUNTIME_CFLAGS), the test with live.exe's (build_live.py's EXE_CFLAGS) and warnings as
errors, and runs it: each helper at 8, 16 and 32 bits against the same locked instruction run from a code buffer
(memory, result register, status flags), then eight threads on shared cells (totals, every xadd result once, ZF of
every cmpxchg, bits set and cleared by OR and AND, xchg tokens kept). Needs neither the game nor the built tier.
Build output goes to generated/lifted/atomic_check/. Exit code 1 when a check fails or the build does.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_sync  # noqa: E402
import toolchain  # noqa: E402
from image import GENERATED, ROOT  # noqa: E402

LIVE_DIR = ROOT / "port" / "lifted_live"
OUT = GENERATED / "atomic_check"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--long", action="store_true", help="ten times the contention iterations")
    args = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    rt, exe = OUT / "live_rt.obj", OUT / "test_live_atomic.exe"
    try:
        toolchain.run_tool(["cl", *toolchain.RUNTIME_CFLAGS, "/c", f"/I{toolchain.RUNTIME_DIR}", f"/Fo{rt}",
                            str(LIVE_DIR / "live_rt.c")], cwd=OUT)
        toolchain.run_tool(["cl", *check_sync.exe_cflags(), "/WX", f"/I{toolchain.RUNTIME_DIR}", f"/I{LIVE_DIR}",
                            f"/Fo{OUT}\\", f"/Fe{exe}", str(LIVE_DIR / "test_live_atomic.c"), "/link", str(rt)],
                           cwd=OUT)  # the object after /link: /TC would read it as C
    except toolchain.BuildError as error:
        print(f"check_atomic: build FAILED\n{error}"[-3000:])
        return 1
    proc = subprocess.run([str(exe), *(["--long"] if args.long else [])], cwd=OUT, capture_output=True, text=True,
                          errors="replace")
    print((proc.stdout + proc.stderr).rstrip())
    if proc.returncode not in (0, 1):  # a crash, not a verdict
        print(f"check_atomic: test_live_atomic.exe ended with exit code {proc.returncode:#x}")
    return 0 if proc.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
