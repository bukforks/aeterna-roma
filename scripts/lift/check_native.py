"""Checks of the native stand-ins in port/native/ (live_ops.NATIVE) and of what they are compared with.

    python scripts/lift/check_native.py           every check
    python scripts/lift/check_native.py --quick   only the checks that need neither the game image nor the built tier

    sse-compare  port/lifted_live/test_live_sse_compare.c, built like a hot shard: live_sse.h's comiss / ucomiss /
                 comisd / ucomisd helpers against the instructions (flags and MXCSR), NaNs and denormals included
    original     port/native/test_native32.c, a 32-bit program: the original bytes of each NATIVE function, mapped
                 at their own addresses, against its native core on randomised inputs (needs the game image)
    lifted       port/native/test_native64.c, linked against lifted.dll: each live_native_<entry> against the
                 lifted atomic_<entry> it replaces, under the live runner's protocol (needs the built tier)

Build output goes to generated/lifted/native_check/. Exit code 1 when a check fails.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import toolchain  # noqa: E402
from image import GENERATED, IMAGE_PATH, ROOT, flat_image_path  # noqa: E402

LIVE_DIR = ROOT / "port" / "lifted_live"
NATIVE_DIR = ROOT / "port" / "native"
LIVE_OUT = GENERATED / "live"
OUT = GENERATED / "native_check"
# What a hot shard is compiled with (build_live.py LIVE_GEN_CFLAGS), warnings on.
HOT_CFLAGS = ["/nologo", "/std:c17", "/TC", "/W3", "/O2", "/guard:cf-", "/GS-"]
TEST_CFLAGS = ["/nologo", "/TC", "/W4", "/O2", "/GS-", "/D_CRT_SECURE_NO_WARNINGS"]


def run_exe(exe: Path, *args: str, path_extra: Path | None = None) -> tuple[bool, str]:
    env = dict(os.environ)
    if path_extra is not None:
        env["PATH"] = f"{path_extra}{os.pathsep}{env.get('PATH', '')}"
    proc = subprocess.run([str(exe), *args], cwd=OUT, env=env, capture_output=True, text=True, errors="replace")
    return proc.returncode == 0, (proc.stderr + proc.stdout).strip()  # the summary (stdout) last


def check_sse_compare() -> tuple[bool, str]:
    exe = OUT / "test_live_sse_compare.exe"
    toolchain.run_tool(["cl", *HOT_CFLAGS, f"/I{LIVE_DIR / 'fast_inc'}", f"/I{toolchain.RUNTIME_DIR}", f"/I{LIVE_DIR}",
                        f"/Fo{OUT}\\", f"/Fe{exe}", str(LIVE_DIR / "test_live_sse_compare.c")], cwd=OUT)
    return run_exe(exe)


def build_original() -> Path:
    """port/native/test_native32.c, built 32-bit; large-address-aware, so that recorded guest addresses up to 4 GiB
    can be mapped (verify_native.py's cases)."""
    exe = OUT / "test_native32.exe"
    obj_dir = OUT / "x86"
    obj_dir.mkdir(exist_ok=True)
    toolchain.run_tool(["cl", *TEST_CFLAGS, f"/I{NATIVE_DIR}", f"/Fo{obj_dir}\\", f"/Fe{exe}",
                        str(NATIVE_DIR / "test_native32.c"), "/link", "/LARGEADDRESSAWARE"], cwd=OUT, arch="x86")
    return exe


def build_lifted() -> Path:
    """port/native/test_native64.c, linked against this checkout's lifted.dll."""
    exe = OUT / "test_native64.exe"
    toolchain.run_tool(["cl", "/std:c17", *TEST_CFLAGS, f"/I{toolchain.RUNTIME_DIR}", f"/I{LIVE_DIR}", f"/I{NATIVE_DIR}",
                        f"/Fo{OUT}\\", f"/Fe{exe}", str(NATIVE_DIR / "test_native64.c"), "/link",
                        # loaded at the first call, after the test has mapped its guest addresses
                        "/DELAYLOAD:lifted.dll", "delayimp.lib", str(LIVE_OUT / "lifted.lib")], cwd=OUT)
    return exe


def check_original(iterations: str | None) -> tuple[bool, str]:
    return run_exe(build_original(), str(flat_image_path()), *([iterations] if iterations else []))


def check_lifted(iterations: str | None) -> tuple[bool, str]:
    return run_exe(build_lifted(), str(flat_image_path()), *([iterations] if iterations else []), path_extra=LIVE_OUT)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--quick", action="store_true", help="only the checks that need neither the game image nor the built tier")
    ap.add_argument("--iterations", help="cases per function for the original and lifted checks")
    args = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    no_image = "--quick" if args.quick else "" if IMAGE_PATH.exists() else "no game image in this checkout"
    no_tier = no_image or ("" if (LIVE_OUT / "lifted.lib").exists() else "no built tier (generated/lifted/live/lifted.lib)")
    checks = [("sse-compare", check_sse_compare, ""),
              ("original", lambda: check_original(args.iterations), no_image),
              ("lifted", lambda: check_lifted(args.iterations), no_tier)]
    failed = []
    for name, fn, skip in checks:
        if skip:
            print(f"SKIPPED  {name}: {skip}", flush=True)
            continue
        try:
            ok, text = fn()
        except toolchain.BuildError as error:
            ok, text = False, str(error)[-3000:]
        print(f"{'ok      ' if ok else 'FAILED  '} {name}\n" + "\n".join("    " + line for line in text.splitlines()[-24:]), flush=True)
        if not ok:
            failed.append(name)
    print("check_native: " + (f"FAILED: {', '.join(failed)}" if failed else "passed"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
