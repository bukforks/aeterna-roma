"""Checks port/lifted_live/openssl_shims.c against the game's own files, which it only reads.

    python scripts/lift/check_openssl_shims.py

- The rows as the runner holds them come from test_openssl_shims.c, which includes the module the way
  live_main.c does: each is a LIBEAY32.dll or SSLEAY32.dll import by ordinal ("#n"), with 0 stack dwords
  (cdecl: the caller removes the arguments) and SH_FREE.
- Every row's ordinal is the export it is written for in the libeay32.dll / ssleay32.dll beside
  empire.retail.dll, and empire.retail.dll imports that ordinal from that DLL.
- The exit path has a row for every OpenSSL import it calls: the functions curl_global_cleanup (0x10f10990)
  reaches through direct calls and jumps, and the OpenSSL imports they call, directly or through an import
  thunk (jmp dword ptr [slot]).

Needs the game install (Total War Rome II/), the function inventory (work/binary_contracts/) and the x64
compiler. Output goes to generated/lifted/openssl_shims/.
"""
from __future__ import annotations

import re
import struct
import subprocess
import sys
from collections import deque
from pathlib import Path

import capstone
import pefile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import image  # noqa: E402
from toolchain import RUNTIME_CFLAGS, BuildError, run_tool  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TEST = ROOT / "port" / "lifted_live" / "test_openssl_shims.c"
DLLS = ("LIBEAY32", "SSLEAY32")
EXIT_ROOT = 0x10f10990  # curl_global_cleanup: from 0x100d61eb in 0x100d5f80, which the destructor 0x100e18c0 calls


def rows() -> list[tuple[str, int, str, str]]:
    """(DLL, ordinal, export name, EAX) of every row, from test_openssl_shims.exe."""
    out = image.GENERATED / "openssl_shims"
    out.mkdir(parents=True, exist_ok=True)
    exe = out / "test_openssl_shims.exe"
    run_tool(["cl", *RUNTIME_CFLAGS, f"/Fo{out}\\", f"/Fe{exe}", str(TEST), "/link", "/INCREMENTAL:NO"], cwd=out)
    proc = subprocess.run([str(exe)], cwd=out, capture_output=True, text=True, check=True)
    found = []
    for line in proc.stdout.splitlines():
        dll, name, nargs, flags, eax, export = line.split("\t")
        m = re.fullmatch(r"(LIBEAY32|SSLEAY32)\.dll", dll)
        if m is None or re.fullmatch(r"#\d+", name) is None or nargs != "0" or flags != "1":
            raise SystemExit(f"FAIL: row {line!r} is not a cdecl, free OpenSSL import by ordinal")
        found.append((m.group(1), int(name[1:]), export, eax))
    if not found:
        raise SystemExit("FAIL: openssl_shims.c has no rows")
    return found


def exports(dll: str) -> dict[int, str]:
    pe = pefile.PE(str(image.IMAGE_PATH.with_name(f"{dll.lower()}.dll")), fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXPORT"]])
    names = {e.ordinal: e.name.decode() for e in pe.DIRECTORY_ENTRY_EXPORT.symbols if e.name}
    pe.close()
    return names


def openssl_slots() -> dict[int, tuple[str, int]]:
    """Import-table slot VA -> (DLL, ordinal) of the image's OpenSSL imports."""
    pe = pefile.PE(str(image.IMAGE_PATH), fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
    slots = {}
    for d in pe.DIRECTORY_ENTRY_IMPORT:
        dll = d.dll.decode().rsplit(".", 1)[0].upper()
        if dll in DLLS:
            for imp in d.imports:
                if imp.import_by_ordinal is False:
                    raise SystemExit(f"{d.dll.decode()}!{imp.name.decode()} is imported by name, not by ordinal")
                slots[imp.address] = (dll, imp.ordinal)
    pe.close()
    return slots


def exit_path_imports(slots: dict[int, tuple[str, int]]) -> tuple[int, dict[tuple[str, int], int]]:
    """Functions reached from EXIT_ROOT, and each OpenSSL import they call with the first call site found."""
    img = image.load_image()
    index = image.function_index()
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    thunks = {}  # thunk VA -> slot VA
    for slot in slots:
        needle = b"\xff\x25" + struct.pack("<I", slot)
        at = img.find(needle)
        while at >= 0:
            thunks[image.IMAGE_BASE + at] = slot
            at = img.find(needle, at + 1)
    seen, queue, called = {EXIT_ROOT}, deque([EXIT_ROOT]), {}
    while queue:
        f = index[queue.popleft()]
        for lo, hi in f.ranges:
            for ins in md.disasm(img[lo - image.IMAGE_BASE:hi - image.IMAGE_BASE], lo):
                if ins.mnemonic not in ("call", "jmp"):
                    continue
                target = None
                if ins.op_str.startswith("0x"):
                    target = int(ins.op_str, 16)
                    slot = thunks.get(target)
                elif ins.op_str.startswith("dword ptr [0x") and ins.op_str.endswith("]"):
                    slot = int(ins.op_str[len("dword ptr ["):-1], 16)
                else:
                    continue
                if slot in slots:
                    called.setdefault(slots[slot], ins.address)
                elif target is not None and target in index and not f.contains(target) and target not in seen:
                    seen.add(target)
                    queue.append(target)
    return len(seen), called


def main() -> int:
    table = rows()
    names = {dll: exports(dll) for dll in DLLS}
    slots = openssl_slots()
    imported = set(slots.values())
    bad = []
    for dll, ordinal, name, _ in table:
        if names[dll].get(ordinal) != name:
            bad.append(f"{dll} #{ordinal} is {names[dll].get(ordinal)!r} in the installed {dll.lower()}.dll, not {name}")
        if (dll, ordinal) not in imported:
            bad.append(f"empire.retail.dll does not import {dll} #{ordinal}")
    if len({(d, o) for d, o, _, _ in table}) != len(table):
        bad.append("a DLL and ordinal has two rows")
    reached, called = exit_path_imports(slots)
    have = {(d, o) for d, o, _, _ in table}
    for (dll, ordinal), at in sorted(called.items(), key=lambda kv: kv[1]):
        if (dll, ordinal) not in have:
            bad.append(f"the exit path calls {dll} #{ordinal} ({names[dll].get(ordinal)}) at {at:#010x}, which has no row")
    for line in bad:
        print(f"FAIL: {line}", file=sys.stderr)
    if bad:
        return 1
    print(f"openssl_shims.c: {len(table)} rows, cdecl and free; each ordinal is the export it is written for in the "
          f"installed DLL and an import of empire.retail.dll ({len(slots)} OpenSSL imports in all)")
    print("  " + ", ".join(f"{d} #{o} {n} = {eax}" for d, o, n, eax in table))
    print(f"exit path from {EXIT_ROOT:#010x} ({reached} functions) calls "
          + ", ".join(f"{d} #{o} {names[d][o]} at {at:#010x}" for (d, o), at in sorted(called.items(), key=lambda kv: kv[1]))
          + ": all have a row")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BuildError as e:
        print(f"check_openssl_shims: {e}", file=sys.stderr)
        sys.exit(1)
