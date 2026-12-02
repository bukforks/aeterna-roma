"""The runner's process heap (port/lifted_live/live_heap.c) on its own.

    python scripts/lift/check_heap.py          every check
    python scripts/lift/check_heap.py --long   ten times the random operations

Builds port/lifted_live/test_live_heap.c, which includes live_heap.c the way live_main.c does, with the flags
build_live.py builds live.exe with (warnings as errors), and runs it (see the test's own text). Needs neither the game
nor the built tier. Build output goes to generated/lifted/heap_check/. Exit code 1 when a check fails or the build does.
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
OUT = GENERATED / "heap_check"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--long", action="store_true", help="ten times the random operations")
    args = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    exe = OUT / "test_live_heap.exe"
    try:
        toolchain.run_tool(["cl", *check_sync.exe_cflags(), "/WX", f"/I{LIVE_DIR}", f"/Fo{OUT}\\", f"/Fe{exe}",
                            str(LIVE_DIR / "test_live_heap.c")], cwd=OUT)
    except toolchain.BuildError as error:
        print(f"check_heap: build FAILED\n{error}"[-3000:])
        return 1
    proc = subprocess.run([str(exe), *(["--long"] if args.long else [])], cwd=OUT, capture_output=True, text=True,
                          errors="replace")
    print((proc.stdout + proc.stderr).rstrip())
    if proc.returncode not in (0, 1):  # a crash, not a verdict
        print(f"check_heap: test_live_heap.exe ended with exit code {proc.returncode:#x}")
    return 0 if proc.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
