"""Builds and runs port/lifted_live/test_audio_bridge.c: the DirectSound bridge against the host's DirectSound 8.

    python scripts/lift/check_audio_bridge.py

    - audio_bridge.c compiled for x86 (syntax only): its 32-bit DSBUFFERDESC against the x86 SDK's own, by
      static assertions;
    - test_audio_bridge.exe: the test linked with audio_bridge.c, the bridge as a source of its own;
    - test_audio_bridge_live.exe: the test built with TEST_LIVE, which includes audio_bridge.c the way
      live_main.c does (AUDIO_BRIDGE_LIVE, through shim_modules.h) and reaches every bridge function through
      its row of AUDIO_BRIDGE_SHIMS.

Each exe is run; on a machine without an audio output device (a CI runner) both say "NOT CHECKED" and pass.
live_main.c itself, with every module of shim_modules.h, is compiled by scripts/lift/gen_d3d11_bridge.py --test
(the gate's bridge step), not here. Output goes to generated/lifted/audio_bridge/.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from image import GENERATED  # noqa: E402
from toolchain import RUNTIME_CFLAGS, BuildError, run_tool  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "port" / "lifted_live" / "audio_bridge.c"
TEST = BRIDGE.with_name("test_audio_bridge.c")


def main() -> int:
    out = GENERATED / "audio_bridge"
    out.mkdir(parents=True, exist_ok=True)
    run_tool(["cl", "/nologo", "/std:c17", "/TC", "/W4", "/WX", "/Zs", "/D_CRT_SECURE_NO_WARNINGS", str(BRIDGE)], cwd=out, arch="x86")
    print("audio_bridge.c: 32-bit DSBUFFERDESC matches the x86 SDK headers", flush=True)
    builds = (
        ("test_audio_bridge.exe", [str(TEST), str(BRIDGE)]),  # the bridge as a source of its own
        ("test_audio_bridge_live.exe", ["/DTEST_LIVE", str(TEST)]),  # the bridge included, as in live_main.c
    )
    for name, sources in builds:
        exe = out / name
        objs = out / exe.stem  # the two builds compile the same test source: keep their objects apart
        objs.mkdir(exist_ok=True)
        run_tool(["cl", *RUNTIME_CFLAGS, f"/Fo{objs}\\", f"/Fe{exe}", *sources, "/link", "/INCREMENTAL:NO"], cwd=out)
        proc = subprocess.run([str(exe)], cwd=out, capture_output=True, text=True, errors="replace")
        text = proc.stdout + proc.stderr
        print(text.rstrip(), flush=True)
        if proc.returncode != 0 or ("checks passed" not in text and "NOT CHECKED" not in text):
            print(f"{name} failed: exit code {proc.returncode & 0xffffffff:#x}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BuildError as e:
        print(f"check_audio_bridge: {e}", file=sys.stderr)
        sys.exit(1)
