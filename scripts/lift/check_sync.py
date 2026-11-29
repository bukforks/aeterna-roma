"""The runner's synchronisation shims (port/lifted_live/live_sync.c) against the Windows functions they stand for.

    python scripts/lift/check_sync.py              every scenario
    python scripts/lift/check_sync.py --long       ten times the stress iterations
    python scripts/lift/check_sync.py <scenario>   the scenarios whose name contains <scenario> ("stop": the stop check)

Builds port/lifted_live/test_live_sync.c, which includes live_sync.c the way live_main.c does, with the flags
build_live.py builds live.exe with (warnings as errors), and runs it: each scenario on Windows and on the shims,
many threads at once, the two records compared (see the test's own text). Needs neither the game nor the built
tier. Build output goes to generated/lifted/sync_check/. Exit code 1 when a scenario fails or the build does.
"""
from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import toolchain  # noqa: E402
from image import GENERATED, ROOT  # noqa: E402

LIVE_DIR = ROOT / "port" / "lifted_live"
OUT = GENERATED / "sync_check"


def exe_cflags() -> list[str]:
    """build_live.py's EXE_CFLAGS, read from its text (importing it would need the lifter's packages)."""
    found = re.search(r"^EXE_CFLAGS = (\[.*\])$", (ROOT / "scripts" / "lift" / "build_live.py").read_text(encoding="utf-8"), re.M)
    if found is None:
        raise toolchain.BuildError("scripts/lift/build_live.py has no EXE_CFLAGS line")
    return ast.literal_eval(found.group(1))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--long", action="store_true", help="ten times the stress iterations")
    ap.add_argument("scenario", nargs="?", help="only the scenarios whose name contains this")
    args = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    exe = OUT / "test_live_sync.exe"
    try:
        toolchain.run_tool(["cl", *exe_cflags(), "/WX", f"/I{LIVE_DIR}", f"/Fo{OUT}\\", f"/Fe{exe}",
                            str(LIVE_DIR / "test_live_sync.c")], cwd=OUT)
    except toolchain.BuildError as error:
        print(f"check_sync: build FAILED\n{error}"[-3000:])
        return 1
    run = [str(exe), *(["--long"] if args.long else []), *([args.scenario] if args.scenario else [])]
    proc = subprocess.run(run, cwd=OUT, capture_output=True, text=True, errors="replace")
    print((proc.stdout + proc.stderr).rstrip())
    if proc.returncode not in (0, 1):  # a crash, not a verdict
        print(f"check_sync: test_live_sync.exe ended with exit code {proc.returncode:#x}")
    return 0 if proc.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
