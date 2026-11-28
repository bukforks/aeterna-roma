"""Compares the lifted DLL start-up with the original DLL's.

    python scripts/lift/compare_orig.py [arguments for live.exe]

Arguments are for checking a runner option against the original (--selftest-reenter 1); with any, the committed
result file is left alone.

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

The result goes to port/lifted_live/verify_init.json. Exit status 0 means the
comparison ran, not that the two agree: read the report.
"""
from __future__ import annotations

import difflib
import json
import struct
import subprocess
import sys
import time
from array import array

import toolchain
from build_live import LIVE_DIR, OUT
from image import IMAGE_PATH

PREFERRED = 0x10000000
RESULT = LIVE_DIR / "verify_init.json"
CLASS = ("not an address", "image", "heap/stack", "other module")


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
    blocks = [op for op in difflib.SequenceMatcher(None, pairs(orig), pairs(lifted), autojunk=False).get_opcodes() if op[0] != "equal"]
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
)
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


def compare_memory(title: str, orig: dict, lifted: dict, cookies: tuple[set, set], origin: int, explain=None) -> dict:
    """origin: what a region's key is relative to (the image base for sections, 0 for allocations). explain, for the
    sections: (cookie value on each side, environment(), window in seconds) for the two rules that come last."""
    counts = {"equal": 0, "image_address_rebased": 0, "image_address_partly_overwritten": 0, "heap_or_stack_address_pair": 0,
              "other_module_address_pair": 0, "process_or_thread_id": 0, "stack_cookie": 0, "encoded_pointer_pair": 0,
              "environment_answer": 0, "different": 0}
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
        print("  explained by the last two rules:")
        for kind, addr, va, vb, what in explained:
            print(f"    {addr:08x} original {va:08x}, lifted {vb:08x}: {kind.replace('_', ' ')}, {what}")
        out["explained_last"] = [{"address": f"{addr:08x}", "rule": kind, "original": f"{va:08x}", "lifted": f"{vb:08x}", "what": what}
                                 for kind, addr, va, vb, what in explained]
    return out


def compare_records(out, window: float) -> dict:
    """Compares the records the two runs left in out; window: the seconds both runs took."""
    orig, lifted = read_mem(out / "orig.mem"), read_mem(out / "lifted.mem")
    image = (out / "image.bin").read_bytes()
    u32 = lambda off: struct.unpack_from("<I", image, off)[0]
    cookie_rva = u32(u32(u32(0x3C) + 24 + 96 + 8 * 10) + 60) - PREFERRED  # load configuration: SecurityCookie
    tls_index = u32(u32(u32(0x3C) + 24 + 96 + 8 * 9) + 8)  # TLS directory: AddressOfIndex
    print(f"DLL entry returned: original {orig['result']}, lifted {lifted['result']}; original loaded at {orig['base']:08x}")
    result = {"entry_result": {"original": orig["result"], "lifted": lifted["result"]},
              "original_base": f"{orig['base']:08x}",
              "calls": compare_calls(read_trace(out / "orig.trace"), read_trace(out / "lifted.trace"), import_names(image))}
    cookies = stack_cookie(orig, lifted, cookie_rva)
    keys = (dword(orig, cookie_rva), dword(lifted, cookie_rva))
    result["memory"] = compare_memory("writable sections after start-up", orig, lifted, cookies, PREFERRED,
                                      (keys, environment(tls_index), window))
    result["engine_heap"] = compare_memory("VirtualAlloc regions after start-up", read_mem(out / "orig.heap"),
                                           read_mem(out / "lifted.heap"), cookies, 0)
    return result


def main() -> int:
    game_dir = IMAGE_PATH.parent
    orig32 = OUT / "orig32.exe"
    try:
        toolchain.run_tool(["cl", "/nologo", "/TC", "/W3", "/O2", "/arch:IA32", "/guard:cf-", "/GS-", "/D_CRT_SECURE_NO_WARNINGS",
                            f"/Fo{OUT / 'orig32.obj'}", f"/Fe{orig32}", str(LIVE_DIR / "orig32.c"),
                            # At 0x00400000 like Rome2.exe, so that range is taken in both processes.
                            "/link", "/DYNAMICBASE:NO", "/FIXED"], cwd=OUT, arch="x86")
    except toolchain.BuildError as error:
        print(str(error)[-4000:], file=sys.stderr)
        return 1
    for name in ("orig.trace", "orig.mem", "orig.heap", "orig.env", "orig.valloc", "lifted.trace", "lifted.mem", "lifted.heap"):
        (OUT / name).unlink(missing_ok=True)
    started = time.perf_counter()
    ref = subprocess.run([str(orig32), str(game_dir), str(OUT / "orig")], capture_output=True, text=True, errors="replace", timeout=600)
    print((ref.stdout + ref.stderr).strip())
    if ref.returncode != 0 or not (OUT / "orig.mem").exists():
        print(f"orig32 failed (exit {ref.returncode})", file=sys.stderr)
        return 1
    run = subprocess.run([str(OUT / "live.exe"), "--image", str(OUT / "image.bin"), "--game-dir", str(game_dir),
                          "--record", str(OUT / "lifted"), "--mirror", str(OUT / "orig.env"),
                          "--place", str(OUT / "orig.valloc"), *sys.argv[1:]],
                         capture_output=True, text=True, errors="replace", timeout=1800)
    window = time.perf_counter() - started  # both runs, and so any two clock readings of theirs, lie in it
    (OUT / "last_compare_run.txt").write_text(run.stdout + run.stderr, encoding="utf-8", newline="\n")
    print("\n".join(line for line in (run.stdout + run.stderr).splitlines() if line.startswith(("STOP", "  eip", "instructions exec"))))
    if not (OUT / "lifted.mem").exists():
        print("live.exe wrote no record", file=sys.stderr)
        return 1
    result = compare_records(OUT, window)
    if not sys.argv[1:]:
        RESULT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
