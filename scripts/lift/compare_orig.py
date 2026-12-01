"""Compares the lifted DLL start-up with the original DLL's.

    python scripts/lift/compare_orig.py [--record] [arguments for live.exe]

Arguments are for checking a runner option against the original (--selftest-reenter 1); with any, the result files
are left alone. --record, as the first argument, also writes the result to the committed record in port/lifted_live/
(what the milestone ladder reads); without it the result goes to generated/lifted/live/ only.

Runs DLL_PROCESS_ATTACH twice: the game's own 32-bit empire.retail.dll in
port/lifted_live/orig32.c, and the lifted code in live.exe (build it first:
build_live.py). Compares

  calls   every call through the import table, in order: which import and
          from which return address
  memory  the image's writable sections afterwards, dword by dword. Values
          that differ are explained only when both are addresses of the same
          kind (heap/stack on both sides, or another module on both sides),
          or the process or thread id; everything else is counted as a
          difference and listed.

Two more rules, each counted apart, explain a dword only after all of those
have failed, and only at the addresses the disassembly names in ENCODED and
ENVIRONMENT below:

  encoded pointer pair  the C runtime keeps the dword encoded with its own
          __security_cookie; decoded with each side's cookie, the two values
          are the same, or the same image address rebased, or addresses of
          the same kind (the records hold the decoded value's kind too)
  environment answer    the dword holds what the process chose and the code
          only stored: a heap or kernel handle, an FLS or TLS index, a clock
          reading; both values pass that entry's own check

The result goes to generated/lifted/live/verify_init.json, and with --record to
port/lifted_live/verify_init.json. Exit status 0 means the comparison ran, not
that the two agree: read the report.

    python scripts/lift/compare_orig.py [--record] --entry [<stop address>] [arguments for live.exe]

compares entry_point the same way, from inside: both runs go on past the DLL
entry, call entry_point as Rome2.exe's WinMain does (orig32.c, live_main.c's
launch()), and stop when the main thread gets to the stop address, ENTRY_STOP
unless one is given (then the committed result file is left alone). The calls
are compared from the DLL entry to there, the memory there, with the rules
above and one more, last of all:

  other thread attach   threads Windows starts in orig32's process run the
          DLL's thread-attach code there, which makes each a C runtime
          per-thread data block; the lifted run has no such threads. orig32
          records their import calls (<prefix>.others), and at the addresses
          REFCOUNTS and VCRT_CACHE name a dword is explained by what those
          calls show was done: a refcount higher by the blocks made, a cache
          slot filled by one of their GetProcAddress calls

Both runs answer as Rome2.exe started from the game folder with no
arguments, and both have one profile folder for the user's application data,
OUT/entry_profile, empty at the start of each: what the original writes there
is kept in OUT/entry_profile_original, and the files the two wrote are
compared too. orig32 stops the original where live.exe stops the lifted code:
at a write outside the profile folder, and also at a registry write, a window,
a thread or a process (orig32.c). The result goes to
generated/lifted/live/verify_entry.json, and with --record to
port/lifted_live/verify_entry.json.

Either way orig32.exe and live.exe run one after the other in one live-run
slot (scripts/lift/live_lock.py), and the launcher prints the compatibility
layer of each first (run_log.launcher_line). When Windows gives
generated/lifted/live/live.exe's path a compatibility layer, the lifted side
runs from hard links of live.exe and lifted.dll in
generated/lifted/live/unlayered/, a path without one (lifted_exe), so that
both processes have the same environment.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from array import array
from pathlib import Path

import live_lock
import run_log
import toolchain
from build_live import LIVE_DIR, OUT
from image import IMAGE_PATH

PREFERRED = 0x10000000
RESULT = LIVE_DIR / "verify_init.json"
ENTRY_RESULT = LIVE_DIR / "verify_entry.json"
CLASS = ("not an address", "image", "heap/stack", "other module")
# --entry's stop: the entry of the game's main function, which entry_point (0x100edd70) calls at 0x100edf28 (or
# 0x100edf7b with -no_exception_handler) once its own start-up is done: 0x112f6190 (memory and data folders),
# 0x100e2980 (the game folder against modified.log), CoInitialize, the launcher's first block freed, Game Explorer's
# VerifyAccess. After it, 0x100df270 (called at 0x100ed463) calls SystemParametersInfoW (returning to 0x100df339) and the run's first thread follows (CreateThread, returning to 0x1169b68c): orig32 stops on both.
ENTRY_STOP = 0x100ed3c0


def import_names(image: bytes) -> dict[int, str]:
    """Import-table slot RVA -> dll!name, from the mapped image."""
    u32 = lambda off: struct.unpack_from("<I", image, off)[0]
    text = lambda off: image[off:image.index(b"\0", off)].decode("ascii")
    names, desc = {}, u32(u32(0x3C) + 24 + 96 + 8)
    while u32(desc + 12):
        dll, lookup, iat = text(u32(desc + 12)), u32(desc) or u32(desc + 16), u32(desc + 16)
        while value := u32(lookup):
            names[iat] = f"{dll}!{'#%d' % (value & 0xFFFF) if value >> 31 else text(value + 2)}"
            lookup, iat = lookup + 4, iat + 4
        desc += 20
    return names


def read_trace(path) -> array:
    words = array("I")
    words.frombytes(path.read_bytes())
    return words


def read_mem(path) -> dict:
    data = path.read_bytes()
    magic, base, result, pid, tid, count = struct.unpack_from("<4sIIIII", data, 0)
    if magic != b"LMEM":
        raise SystemExit(f"{path} is not a memory record")
    table = [struct.unpack_from("<II", data, 24 + 8 * i) for i in range(count)]
    off, sections = 24 + 8 * count, []
    low, high = bytes(b & 3 for b in range(256)), bytes(b >> 2 & 3 for b in range(256))
    for rva, size in table:
        words = array("I")
        words.frombytes(data[off:off + size])
        classes = data[off + size:off + size + size // 4]
        # One class byte per dword: the value's kind of address, and in bits 2-3 that of the value decoded.
        sections.append((rva, words, classes.translate(low), classes.translate(high)))
        off += size + size // 4
    return {"base": base, "result": result, "ids": {pid, tid}, "sections": sections}


def compare_calls(orig: array, lifted: array, names: dict[int, str]) -> dict:
    n_orig, n_lifted = len(orig) // 2, len(lifted) // 2
    same = min(len(orig), len(lifted))
    first = next((i // 2 for i in range(0, same, 2) if orig[i] != lifted[i] or orig[i + 1] != lifted[i + 1]), None)
    if first is None and n_orig != n_lifted:
        first = same // 2
    out = {"original_calls": n_orig, "lifted_calls": n_lifted, "identical": first is None, "first_difference": first}
    print(f"calls through the import table: original {n_orig}, lifted {n_lifted}")
    if first is None:
        print("  identical: same imports, same order, same return addresses")
        return out
    pairs = lambda t: [(t[i], t[i + 1]) for i in range(0, len(t), 2)]
    # Matched past the common beginning and end only: SequenceMatcher is slow on two long records.
    a, b = pairs(orig), pairs(lifted)
    tail = next((k for k in range(min(len(a), len(b)) - first) if a[-1 - k] != b[-1 - k]), min(len(a), len(b)) - first)
    blocks = [(tag, i1 + first, i2 + first, j1 + first, j2 + first) for tag, i1, i2, j1, j2 in
              difflib.SequenceMatcher(None, a[first:len(a) - tail], b[first:len(b) - tail], autojunk=False).get_opcodes() if tag != "equal"]
    out["differing_stretches"] = len(blocks)
    out["calls_in_differing_stretches"] = {"original": sum(b[2] - b[1] for b in blocks), "lifted": sum(b[4] - b[3] for b in blocks)}
    print(f"  {len(blocks)} differing stretches: {out['calls_in_differing_stretches']['original']} original calls, "
          f"{out['calls_in_differing_stretches']['lifted']} lifted calls")
    print(f"  FIRST DIFFERENCE at call {first}")
    show = lambda t, i: f"{names.get(t[2 * i], hex(t[2 * i]))} from {t[2 * i + 1]:08x}" if i < len(t) // 2 else "(end)"
    for i in range(max(0, first - 4), first + 5):
        mark = "  " if i < first else "!="
        print(f"  {i:8d} {mark} original {show(orig, i):58s} lifted {show(lifted, i)}")
    out["context"] = [{"call": i, "original": show(orig, i), "lifted": show(lifted, i)} for i in range(max(0, first - 4), first + 5)]
    return out


def dword(mem: dict, rva: int) -> int | None:
    for base, words, _, _ in mem["sections"]:
        if base <= rva < base + 4 * len(words):
            return words[(rva - base) // 4]
    return None


def stack_cookie(orig: dict, lifted: dict, cookie_rva: int) -> tuple[set, set]:
    """The loader's random stack cookie and its complement, as each side holds them."""
    def values(mem):
        v = dword(mem, cookie_rva)
        return set() if v is None else {v, v ^ 0xFFFFFFFF}
    return values(orig), values(lifted)


# Where the C runtime keeps pointers encoded: stored as rol(p, c & 31) ^ c by 0x1168781e and decoded as
# ror(v ^ c, c & 31) at 0x116a84e6..0x116a84f6, c the value of __security_cookie (0x119ebda4). (first, end, what)
ENCODED = (
    (0x12125d90, 0x12125da8, "onexit tables (atexit, at_quick_exit): _first, _last, _end; set encoded by 0x116a1825 "
                             "at 0x116a1920, 0x116a1930, 0x116a193f"),
    (0x12126170, 0x121261f8, "try_get_function's 34 cached functions: the cookie (encoded null) at 0x116a8bc1, an "
                             "encoded GetProcAddress result at 0x116a8531, the encoded -1 at 0x116a854c"),
    (0x12125c24, 0x12125c28, "the handler 0x11687a4a keeps: encoded by 0x1168781e and stored at 0x11687a6b; entry_point "
                             "calls it with 0x100ee5d0 (pushed at 0x100edf05, the call at 0x100edf0a)"),
)

# --entry: threads Windows starts in orig32's process (the loader's, COM's) run the DLL's thread-attach code there,
# which makes each its C runtime per-thread data; the lifted run has no such threads. orig32 records their import calls
# (<prefix>.others: thread id, import-table slot, return address), and these addresses take what that code left:
#   0x119ec210  refcount of the initial multibyte data: construct_ptd (0x116a4434) points the block at it (0x116a445f)
#               and adds 1 (0x116a42ed)
#   0x119ebf4c  refcount of the initial locale data 0x119ebf40 (+0xc): construct_ptd adds 1 through 0x116a45fe, 0x116b5ca6
#   0x12126464..0x12126474  vcruntime's try_get_function (0x116c2078) cache, one slot per id (0 FlsAlloc .. 4
#               InitializeCriticalSectionEx, 0x116c20cf..0x116c21c3), filled at 0x116c20b5 with what GetProcAddress
#               (0x116c20a9) returned
# A block made is __acrt_getptd_noexit's GetLastError (returning to 0x116a4794), its calloc's HeapAlloc (0x116ab77b),
# then its SetLastError (0x116a4832), on one thread.
PTD_ENTER, PTD_CALLOC, PTD_LEAVE, VCRT_LOOKUP = 0x116a4794, 0x116ab77b, 0x116a4832, 0x116c20af
REFCOUNTS = {0x119ec210: "refcount of the initial multibyte data, + 1 by construct_ptd (0x116a4434) at 0x116a42ed",
             0x119ebf4c: "refcount of the initial locale data 0x119ebf40, + 1 by construct_ptd (0x116a4434) via 0x116b5ca6"}
VCRT_CACHE = range(0x12126464, 0x12126478, 4)


def other_thread_calls(path: Path, names: dict[int, str]) -> tuple[int | None, int]:
    """From orig32's .others record: the C runtime per-thread data blocks other threads made (None when one of those
    threads freed heap memory, which a block's end does), and the GetProcAddress calls of vcruntime's try_get_function
    they made."""
    data = path.read_bytes() if path.exists() else b""
    made, open_, lookups, freed = 0, {}, 0, False
    for tid, slot, ret in struct.iter_unpack("<III", data):
        name = names.get(slot, "").rpartition("!")[2]
        if name == "GetLastError" and ret == PTD_ENTER:
            open_[tid] = False
        elif name == "HeapAlloc" and ret == PTD_CALLOC and tid in open_:
            open_[tid] = True
        elif name == "SetLastError" and ret == PTD_LEAVE and tid in open_:
            made += open_.pop(tid)
        elif name == "GetProcAddress" and ret == VCRT_LOOKUP:
            lookups += 1
        elif name == "HeapFree":
            freed = True
    return (None if freed else made), lookups


def thread_attach(made: int | None, lookups: int) -> dict:
    """The rule for the addresses above: address -> (what, check(original, lifted, original's address class))."""
    left = [lookups]

    def looked_up(va, vb, ca):  # each lookup another thread made fills one slot the lifted run has not filled
        if vb == 0 and ca == 3 and left[0] > 0:
            left[0] -= 1
            return True
        return False
    rules = {a: (f"{what}; {made} blocks made by other threads", lambda va, vb, ca: bool(made) and (va - vb) & 0xFFFFFFFF == made)
             for a, what in REFCOUNTS.items()}
    for a in VCRT_CACHE:
        rules[a] = (f"vcruntime's try_get_function (0x116c2078) cache, id {(a - VCRT_CACHE.start) // 4}, filled at 0x116c20b5 by "
                    f"another thread's GetProcAddress ({lookups} such calls)", looked_up)
    return rules
FLS_MAXIMUM_AVAILABLE = 4080  # winnt.h; above TlsAlloc's 1,088 indexes, the fallback of 0x116a86a5 and 0x116c20c1
QPC_FREQUENCY, QPC_START = 0x12125c68, 0x12125c70  # 64-bit each, stored by 0x116a07ec
TICK_SEED, TICK_MASK, TICK_SLACK = 0x11afa6e4, 0x55555550, 32  # ms: 4 bits lost in the seed, and the timer's step


def environment(tls_index: int) -> dict:
    """Image address -> (what stores it, check(orig, lifted, window)). orig and lifted read a dword of that side's
    record by image address; window is how many seconds the two runs took together, which bounds two clock readings."""
    def same_heap(sites):
        return lambda o, l, w: all(o(s) == o(sites[0]) != 0 and l(s) == l(sites[0]) != 0 for s in sites)
    heap = same_heap((0x119f3ec4, 0x119f3f34, 0x12126328))

    def qpc(o, l, w):
        q = lambda get, a: get(a) | get(a + 4) << 32
        f = q(o, QPC_FREQUENCY)
        return f == q(l, QPC_FREQUENCY) != 0 and 0 <= q(l, QPC_START) - q(o, QPC_START) <= w * f

    def tick(at):
        def check(o, l, w):
            if any(get(at) != get(TICK_SEED) or get(TICK_SEED) & 0xF != 8 for get in (o, l)):
                return False
            ms = ((l(TICK_SEED) ^ TICK_MASK) - (o(TICK_SEED) ^ TICK_MASK) + 0x80000000 & 0xFFFFFFFF) - 0x80000000
            return -TICK_SLACK <= ms <= w * 1000 + TICK_SLACK
        return check

    fls = lambda a: lambda o, l, w: o(a) < FLS_MAXIMUM_AVAILABLE and l(a) < FLS_MAXIMUM_AVAILABLE
    return {
        0x119ebf38: ("FLS index from FlsAlloc (0x116a86a5), stored at 0x116a4848", fls(0x119ebf38)),
        0x119ec750: ("FLS index from FlsAlloc (0x116c20c1), stored at 0x116c10f6", fls(0x119ec750)),
        tls_index: ("the TLS index the loader stores (the TLS directory's AddressOfIndex)",
                    lambda o, l, w: o(tls_index) < 0x10000 and l(tls_index) < 0x10000),
        0x119f3ec4: ("GetProcessHeap (0x100fcda7), stored at 0x100fcdb3", heap),
        0x119f3f34: ("GetProcessHeap (0x100fcda7), stored at 0x100fcdb8", heap),
        0x12126328: ("GetProcessHeap (0x116b5734), stored at 0x116b573c", heap),
        0x11af4034: ("CreateSemaphoreA's handle (0x1000bac8), stored at 0x1000bace",
                     lambda o, l, w: o(0x11af4034) not in (0, 0xFFFFFFFF) and l(0x11af4034) not in (0, 0xFFFFFFFF)),
        TICK_SEED: ("GetTickCount (0x101236c5) ^ 0x55555550, & ~7, | 8, stored at 0x101236d6", tick(TICK_SEED)),
        0x11afa724: ("the copy of 0x11afa6e4 stored at 0x1012403f", tick(0x11afa724)),
        QPC_START: ("QueryPerformanceCounter (0x116a0806), low half, stored at 0x116a081f", qpc),
        QPC_START + 4: ("QueryPerformanceCounter (0x116a0806), high half, stored at 0x116a0847", qpc),
    }


def partial_image_address(va: int, vb: int, delta: int) -> bool:
    """The upper 1-3 bytes are what is left of an image address whose lower bytes were overwritten with the same
    data on both sides (a short string stored over an old pointer): the lifted value's upper bytes lie in the image
    and the original's are those bytes rebased."""
    for low in (1, 2, 3):
        shift = 8 * low
        if (va ^ vb) & ((1 << shift) - 1) == 0:
            hi_o, hi_l, moved = va >> shift, vb >> shift, (-delta & 0xFFFFFFFF) >> shift
            if PREFERRED >> shift <= hi_l <= (PREFERRED + 0x2300000) >> shift and hi_o - hi_l in (moved, moved + 1):
                return True
    return False


def decode(v: int, cookie: int) -> int:
    """The C runtime's pointer decoding (0x116a84e6..0x116a84f6)."""
    v, r = v ^ cookie, cookie & 31
    return (v >> r | v << 32 - r) & 0xFFFFFFFF


def compare_memory(title: str, orig: dict, lifted: dict, cookies: tuple[set, set], origin: int, explain=None,
                   threads: dict | None = None) -> dict:
    """origin: what a region's key is relative to (the image base for sections, 0 for allocations). explain, for the
    sections: (cookie value on each side, environment(), window in seconds) for the two rules that come last. threads,
    for --entry's sections: thread_attach()'s rule, which comes after them."""
    counts = {"equal": 0, "image_address_rebased": 0, "image_address_partly_overwritten": 0, "heap_or_stack_address_pair": 0,
              "other_module_address_pair": 0, "process_or_thread_id": 0, "stack_cookie": 0, "encoded_pointer_pair": 0,
              "environment_answer": 0, **({"other_thread_attach": 0} if threads is not None else {}), "different": 0}
    delta, different, explained = PREFERRED - orig["base"], [], []
    cookie_o, cookie_l = cookies
    if explain:
        (key_o, key_l), answers, window = explain
        get_o, get_l = (lambda va: dword(orig, va - PREFERRED)), (lambda va: dword(lifted, va - PREFERRED))

    def decoded_pair(va, vb, dca, dcb) -> bool:
        da, db = decode(va, key_o), decode(vb, key_l)
        return da == db or dca == dcb == 1 and (da + delta) & 0xFFFFFFFF == db or dca == dcb in (2, 3)

    if len(orig["sections"]) != len(lifted["sections"]):
        raise SystemExit(f"{title}: the two records list different regions")
    for (rva, a, ca, da), (rva_l, b, cb, db) in zip(orig["sections"], lifted["sections"]):
        if rva != rva_l or len(a) != len(b):
            raise SystemExit(f"{title}: the two records list different regions")
        for i, (va, vb) in enumerate(zip(a, b)):
            if va == vb:
                counts["equal"] += 1
            elif ca[i] == cb[i] == 1 and (va + delta) & 0xFFFFFFFF == vb:
                counts["image_address_rebased"] += 1  # the original was loaded at another base
            elif va in cookie_o and vb in cookie_l:
                counts["stack_cookie"] += 1
            elif partial_image_address(va, vb, delta):
                counts["image_address_partly_overwritten"] += 1
            elif ca[i] == cb[i] == 2:
                counts["heap_or_stack_address_pair"] += 1
            elif ca[i] == cb[i] == 3:
                counts["other_module_address_pair"] += 1
            elif va in orig["ids"] and vb in lifted["ids"]:
                counts["process_or_thread_id"] += 1
            elif explain and (where := next((w for lo, hi, w in ENCODED if lo <= origin + rva + 4 * i < hi), None)) \
                    and decoded_pair(va, vb, da[i], db[i]):
                counts["encoded_pointer_pair"] += 1
                explained.append(("encoded_pointer_pair", origin + rva + 4 * i, va, vb, where))
            elif explain and (entry := answers.get(origin + rva + 4 * i)) and entry[1](get_o, get_l, window):
                counts["environment_answer"] += 1
                explained.append(("environment_answer", origin + rva + 4 * i, va, vb, entry[0]))
            elif threads and (entry := threads.get(origin + rva + 4 * i)) and entry[1](va, vb, ca[i]):
                counts["other_thread_attach"] += 1
                explained.append(("other_thread_attach", origin + rva + 4 * i, va, vb, entry[0]))
            else:
                counts["different"] += 1
                different.append((origin + rva + 4 * i, va, vb, ca[i], cb[i]))
    runs = []
    for item in different:  # a run: differing dwords at most 16 bytes apart
        if runs and item[0] - runs[-1][-1][0] <= 16:
            runs[-1].append(item)
        else:
            runs.append([item])
    total = sum(counts.values())
    print(f"{title}: {total} dwords in {len(orig['sections'])} regions")
    for key, value in counts.items():
        print(f"  {key.replace('_', ' '):28s} {value:9d}")
    print(f"  the differing dwords form {len(runs)} runs; first 30:")
    for run in runs[:30]:
        addr, va, vb, ca, cb = run[0]
        print(f"    {addr:08x} x{len(run):<5d} original {va:08x} ({CLASS[ca]}), lifted {vb:08x} ({CLASS[cb]})")
    out = {"dwords": total, **counts, "difference_runs": len(runs),
           "first_runs": [{"address": f"{r[0][0]:08x}", "dwords": len(r), "original": f"{r[0][1]:08x}", "lifted": f"{r[0][2]:08x}"}
                          for r in runs[:40]]}
    if explain:
        print(f"  explained by the last {'three' if threads is not None else 'two'} rules:")
        for kind, addr, va, vb, what in explained:
            print(f"    {addr:08x} original {va:08x}, lifted {vb:08x}: {kind.replace('_', ' ')}, {what}")
        out["explained_last"] = [{"address": f"{addr:08x}", "rule": kind, "original": f"{va:08x}", "lifted": f"{vb:08x}", "what": what}
                                 for kind, addr, va, vb, what in explained]
    return out


def compare_records(out, window: float, names: tuple[str, str] = ("orig", "lifted"), threads: dict | None = None) -> dict:
    """Compares the records the two runs left in out under the two names; window: the seconds both runs took;
    threads: --entry's thread_attach()."""
    o_name, l_name = names
    orig, lifted = read_mem(out / f"{o_name}.mem"), read_mem(out / f"{l_name}.mem")
    image = (out / "image.bin").read_bytes()
    u32 = lambda off: struct.unpack_from("<I", image, off)[0]
    cookie_rva = u32(u32(u32(0x3C) + 24 + 96 + 8 * 10) + 60) - PREFERRED  # load configuration: SecurityCookie
    tls_index = u32(u32(u32(0x3C) + 24 + 96 + 8 * 9) + 8)  # TLS directory: AddressOfIndex
    if names == ("orig", "lifted"):  # --entry's records hold the stop's caller there (compare_entry)
        print(f"DLL entry returned: original {orig['result']}, lifted {lifted['result']}; original loaded at {orig['base']:08x}")
    result = {"entry_result": {"original": orig["result"], "lifted": lifted["result"]},
              "original_base": f"{orig['base']:08x}",
              "calls": compare_calls(read_trace(out / f"{o_name}.trace"), read_trace(out / f"{l_name}.trace"), import_names(image))}
    cookies = stack_cookie(orig, lifted, cookie_rva)
    keys = (dword(orig, cookie_rva), dword(lifted, cookie_rva))
    result["memory"] = compare_memory("writable sections after start-up", orig, lifted, cookies, PREFERRED,
                                      (keys, environment(tls_index), window), threads)
    result["engine_heap"] = compare_memory("VirtualAlloc regions after start-up", read_mem(out / f"{o_name}.heap"),
                                           read_mem(out / f"{l_name}.heap"), cookies, 0)
    return result


def written_files(folder: Path) -> dict[str, str]:
    """The files under a profile folder: relative path -> size and SHA-256 of the bytes."""
    return {p.relative_to(folder).as_posix(): f"{p.stat().st_size} bytes, sha256 {hashlib.sha256(p.read_bytes()).hexdigest()[:16]}"
            for p in sorted(folder.rglob("*")) if p.is_file()}


def compare_entry(out, window: float, stop: int, profiles: tuple[Path, Path], other_threads: int | None) -> dict:
    """--entry: the two records at the stop address, and the files the two runs wrote to their profile folder."""
    made, lookups = other_thread_calls(out / "orig_entry.others", import_names((out / "image.bin").read_bytes()))
    print(f"the original's other threads: {other_threads} import calls; C runtime per-thread data blocks made "
          f"{'unknown (one freed heap memory)' if made is None else made}, vcruntime lookups {lookups}")
    result = compare_records(out, window, ("orig_entry", "lifted_entry"), thread_attach(made, lookups))
    result["original_other_threads"] = {"calls": other_threads, "runtime_blocks_made": made, "vcruntime_lookups": lookups}
    callers = result.pop("entry_result")
    reached = {side: callers[side] != 0xFFFFFFFF for side in ("original", "lifted")}
    result["stop"] = {"address": f"{stop:08x}", "reached": reached,
                      "called_from": {side: f"{v:08x}" if reached[side] else None for side, v in callers.items()}}
    print(f"stop address {stop:08x}: original {'reached it, called from %08x' % callers['original'] if reached['original'] else 'did not get there'}, "
          f"lifted {'reached it, called from %08x' % callers['lifted'] if reached['lifted'] else 'did not get there'}")
    files = [written_files(p) for p in profiles]
    result["profile_files"] = {"original": files[0], "lifted": files[1], "same": files[0] == files[1]}
    print(f"files written to the profile folder: original {len(files[0])}, lifted {len(files[1])}, "
          f"{'the same' if files[0] == files[1] else 'different'}")
    return result


def write_result(result: dict, name: str, record: bool) -> None:
    """generated/lifted/live/<name>, and with record the committed port/lifted_live/<name>."""
    for folder in (OUT, LIVE_DIR) if record else (OUT,):
        (folder / name).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")


UNLAYERED = "unlayered"  # OUT/<this>/live.exe: the lifted side's path while OUT/live.exe's has a compatibility layer


def lifted_exe() -> Path:
    """The live.exe a comparison runs, called in its slot: OUT/live.exe, or while Windows gives that path a
    compatibility layer (run_log.compat_layer: a value under the AppCompatFlags Layers keys, which nothing here
    writes), hard links of live.exe and lifted.dll (copies where links fail) in OUT/unlayered/. Windows hands a
    process under a layer __COMPAT_LAYER in its environment, which the guest's CRT copies like any variable: one
    HeapAlloc (from 0x116ab77b) more than orig32.exe's start-up, which has no layer."""
    exe = OUT / "live.exe"
    layer = run_log.compat_layer(exe)
    if not layer:
        return exe
    folder = OUT / UNLAYERED
    folder.mkdir(exist_ok=True)
    for name in ("live.exe", "lifted.dll"):
        (folder / name).unlink(missing_ok=True)
        try:
            os.link(OUT / name, folder / name)
        except OSError:
            shutil.copy2(OUT / name, folder / name)
    print(f"compare_orig: {exe} has a compatibility layer ({layer}); the lifted side runs {folder / 'live.exe'} "
          "(hard links of live.exe and lifted.dll), whose path has its own", flush=True)
    return folder / "live.exe"


def run_entry(orig32: Path, game_dir: Path, stop: int, live_args: list[str], record: bool = False) -> int:
    profile, kept = OUT / "entry_profile", OUT / "entry_profile_original"
    for name in ("orig_entry", "lifted_entry"):
        for kind in ("trace", "mem", "heap", "env", "valloc", "others"):
            (OUT / f"{name}.{kind}").unlink(missing_ok=True)
    for folder in (profile, kept):
        shutil.rmtree(folder, ignore_errors=True)
    profile.mkdir()
    with live_lock.acquire("orig32.exe, then live.exe (compare_orig.py --entry)"):  # both runs in one slot
        exe = lifted_exe()
        print(run_log.launcher_line(orig32) + "\n" + run_log.launcher_line(exe), flush=True)
        started = time.perf_counter()
        ref = subprocess.run([str(orig32), str(game_dir), str(OUT / "orig_entry"), f"{stop:x}", str(profile)],
                             capture_output=True, text=True, errors="replace", timeout=600)
        print((ref.stdout + ref.stderr).strip())
        if ref.returncode not in (0, 4, 5) or not (OUT / "orig_entry.mem").exists():
            print(f"orig32 failed (exit {ref.returncode})", file=sys.stderr)
            return 1
        profile.rename(kept)
        profile.mkdir()
        _, out, err = run_log.run([exe, "--image", OUT / "image.bin", "--game-dir", game_dir,
                                   "--record", OUT / "lifted_entry", "--record-stop", f"{stop:x}", "--mirror", OUT / "orig_entry.env",
                                   "--place", OUT / "orig_entry.valloc", "--profile", profile, *live_args],
                                  OUT / "last_compare_entry_run.txt", timeout=1800)
        window = time.perf_counter() - started
    print("\n".join(line for line in (out + err).splitlines()
                    if line.startswith(("REACHED: --record-stop", "STOP", "  eip", "instructions exec"))))
    if not (OUT / "lifted_entry.mem").exists():
        print("live.exe wrote no record", file=sys.stderr)
        return 1
    threads = re.search(r"calls recorded, (\d+) from other threads", ref.stdout)
    result = compare_entry(OUT, window, stop, (kept, profile), int(threads.group(1)) if threads else None)
    result["original_exit"] = ref.returncode
    if not live_args and stop == ENTRY_STOP:
        write_result(result, ENTRY_RESULT.name, record)
    return 0


def main() -> int:
    game_dir = IMAGE_PATH.parent
    orig32 = OUT / "orig32.exe"
    live_lock.checkout_lock(subprocess.list2cmdline(["compare_orig.py", *sys.argv[1:]]))  # before the slot; released at exit
    try:
        toolchain.run_tool(["cl", "/nologo", "/TC", "/W3", "/O2", "/arch:IA32", "/guard:cf-", "/GS-", "/D_CRT_SECURE_NO_WARNINGS",
                            f"/Fo{OUT / 'orig32.obj'}", f"/Fe{orig32}", str(LIVE_DIR / "orig32.c"),
                            # At 0x00400000 like Rome2.exe, so that range is taken in both processes.
                            "/link", "/DYNAMICBASE:NO", "/FIXED"], cwd=OUT, arch="x86")
    except toolchain.BuildError as error:
        print(str(error)[-4000:], file=sys.stderr)
        return 1
    argv = sys.argv[1:]
    record = argv[:1] == ["--record"]  # this script's, before live.exe's arguments (live.exe has a --record PREFIX)
    argv = argv[1:] if record else argv
    if argv[:1] == ["--entry"]:
        rest = argv[1:]
        stop = int(rest.pop(0), 16) if rest and re.fullmatch(r"(0x)?[0-9a-fA-F]{8}", rest[0]) else ENTRY_STOP
        return run_entry(orig32, game_dir, stop, rest, record)
    for name in ("orig.trace", "orig.mem", "orig.heap", "orig.env", "orig.valloc", "lifted.trace", "lifted.mem", "lifted.heap"):
        (OUT / name).unlink(missing_ok=True)
    slot = live_lock.acquire("orig32.exe, then live.exe (compare_orig.py)")  # released at exit if not before
    exe = lifted_exe()
    print(run_log.launcher_line(orig32) + "\n" + run_log.launcher_line(exe), flush=True)
    started = time.perf_counter()
    ref = subprocess.run([str(orig32), str(game_dir), str(OUT / "orig")], capture_output=True, text=True, errors="replace", timeout=600)
    print((ref.stdout + ref.stderr).strip())
    if ref.returncode != 0 or not (OUT / "orig.mem").exists():
        print(f"orig32 failed (exit {ref.returncode})", file=sys.stderr)
        return 1
    _, out, err = run_log.run([exe, "--image", OUT / "image.bin", "--game-dir", game_dir,
                               "--record", OUT / "lifted", "--mirror", OUT / "orig.env",
                               "--place", OUT / "orig.valloc", *argv], OUT / "last_compare_run.txt", timeout=1800)
    window = time.perf_counter() - started  # both runs, and so any two clock readings of theirs, lie in it
    slot.release()
    print("\n".join(line for line in (out + err).splitlines() if line.startswith(("STOP", "  eip", "instructions exec"))))
    if not (OUT / "lifted.mem").exists():
        print("live.exe wrote no record", file=sys.stderr)
        return 1
    result = compare_records(OUT, window)
    if not argv:
        write_result(result, RESULT.name, record)
    return 0


if __name__ == "__main__":
    sys.exit(main())
