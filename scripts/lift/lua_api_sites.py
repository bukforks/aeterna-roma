"""Engine calls into the image's statically linked Lua, by API entry.

The work list for binding an upstream x64 Lua 5.1 at its API entries
(docs/lua_binding_audit.md). It decodes the image and reports:

  * every direct call/jmp from engine code (anything outside the two Lua
    blocks below) into Lua, grouped by target entry, with the marshalling the
    entry needs across the 32-bit-guest / x64-native boundary;
  * engine calls that land on a Lua function that is not a public entry
    (none today: a binding would have to keep such a function lifted);
  * engine instructions whose immediate or displacement points into Lua code;
  * Lua instructions that reference writable data (today only the print hook
    pointer 0x11fb5b30, a Creative Assembly addition).

    python scripts/lift/lua_api_sites.py                 table to stdout
    python scripts/lift/lua_api_sites.py --tsv out.tsv   and write it as TSV
    python scripts/lift/lua_api_sites.py --image PATH    binary elsewhere (a worktree has none)

Exit status 1 when an engine call targets a Lua function missing from ENTRIES.
Indirect calls (function pointers, vtables) are not followed.
"""
from __future__ import annotations

import argparse
import bisect
import re
import sys
from collections import defaultdict
from pathlib import Path

from capstone import x86_const as X

import image as image_mod
from image import IMAGE_BASE, load_functions, load_image
from live_extra import load_extra
from meta import _decoder

# Lua code in the image: core (lapi .. lcode) and libraries (linit .. bit).
# Bounds: first/last function of each run whose callers and callees are Lua or
# CRT only; see the audit document for the evidence at each edge.
LUA_BLOCKS = ((0x10F43BE0, 0x10F54AC0), (0x116CFA80, 0x116D703C))

# Public entries the engine calls. Marshalling tags:
#   ptr-ret   returns a pointer the guest dereferences (must be < 4 GiB)
#   static    may return a pointer into the native Lua image (copy to low memory)
#   size_t    a size_t / size_t* parameter or result (8 bytes native, 4 guest)
#   integer   lua_Integer (ptrdiff_t upstream; the image's is 32-bit)
#   float-arg lua_Number argument passed as a 4-byte float on the guest stack
#   x87-ret   lua_Number result returned in x87 ST(0) to the guest
#   varargs   C varargs read from the guest stack (format-driven)
#   cfunc     takes or returns a guest lua_CFunction address
#   reg-table reads a guest luaL_Reg array {char*, lua_CFunction} of 8-byte rows
#   debug     reads/writes a guest lua_Debug (0x128 bytes, LUA_IDSIZE 255)
#   state     takes or returns a lua_State* the guest keeps (< 4 GiB)
#   alloc     takes the guest lua_Alloc 0x10102c60
#   raises    always raises a Lua error (longjmp across guest frames)
ENTRIES = {
    0x10F43CD0: ("lua_call", ""),
    0x10F43D10: ("lua_checkstack", ""),
    0x10F43DF0: ("lua_createtable", ""),
    0x10F43E70: ("lua_error", "raises"),
    0x10F43FE0: ("lua_getfield", ""),
    0x10F44040: ("lua_getmetatable", ""),
    0x10F44090: ("lua_gettable", ""),
    0x10F440C0: ("lua_gettop", ""),
    0x10F440D0: ("lua_getupvalue", "static"),
    0x10F44160: ("lua_insert", ""),
    0x10F441B0: ("lua_iscfunction", ""),
    0x10F441E0: ("lua_isnumber", ""),
    0x10F44220: ("lua_isstring", ""),
    0x10F44250: ("lua_isuserdata", ""),
    0x10F44310: ("lua_newthread", "state"),
    0x10F44350: ("lua_newuserdata", "ptr-ret size_t"),
    0x10F443B0: ("lua_next", ""),
    0x10F443F0: ("lua_objlen", "size_t"),
    0x10F44460: ("lua_pcall", ""),
    0x10F444E0: ("lua_pushboolean", ""),
    0x10F44500: ("lua_pushcclosure", "cfunc"),
    0x10F445A0: ("lua_pushfstring", "ptr-ret varargs"),
    0x10F445D0: ("lua_pushinteger", "integer"),
    0x10F445F0: ("lua_pushlightuserdata", ""),
    0x10F44610: ("lua_pushlstring", "size_t"),
    0x10F44650: ("lua_pushnil", ""),
    0x10F44670: ("lua_pushnumber", "float-arg"),
    0x10F44690: ("lua_pushstring", ""),
    0x10F44720: ("lua_pushvalue", ""),
    0x10F44780: ("lua_rawequal", ""),
    0x10F447C0: ("lua_rawget", ""),
    0x10F447F0: ("lua_rawgeti", ""),
    0x10F44890: ("lua_rawseti", ""),
    0x10F44900: ("lua_remove", ""),
    0x10F44940: ("lua_replace", ""),
    0x10F449F0: ("lua_setfenv", ""),
    0x10F44A70: ("lua_setfield", ""),
    0x10F44AD0: ("lua_setmetatable", ""),
    0x10F44B80: ("lua_settable", ""),
    0x10F44BB0: ("lua_settop", ""),
    0x10F44CD0: ("lua_toboolean", ""),
    0x10F44D00: ("lua_tocfunction", "cfunc"),
    0x10F44D30: ("lua_tointeger", "integer"),
    0x10F44D70: ("lua_tolstring", "ptr-ret size_t"),
    0x10F44DF0: ("lua_tonumber", "x87-ret"),
    0x10F44EC0: ("lua_touserdata", "ptr-ret"),
    0x10F44EF0: ("lua_type", ""),
    0x10F44F10: ("lua_typename", "static"),
    0x10F451B0: ("luaL_argerror", "raises"),
    0x10F45380: ("luaL_checkinteger", "integer"),
    0x10F453F0: ("luaL_checklstring", "ptr-ret size_t"),
    0x10F45680: ("luaL_error", "raises varargs"),
    0x10F45800: ("luaL_getmetafield", ""),
    0x10F45860: ("luaL_gsub", "ptr-ret"),
    0x10F45990: ("luaL_loadbuffer", "size_t"),
    0x10F459C0: ("luaL_loadfile", ""),
    0x10F45BC0: ("luaL_newmetatable", ""),
    0x10F45CA0: ("luaL_optlstring", "ptr-ret size_t"),
    0x10F45E20: ("luaL_ref", ""),
    0x10F45ED0: ("luaL_register", "reg-table"),
    0x10F45FB0: ("luaL_typerror", "raises"),
    0x10F45FF0: ("luaL_unref", ""),
    0x10F460D0: ("print_hook_set (CA addition)", "cfunc"),
    0x10F46A80: ("lua_close", "state"),
    0x10F46AE0: ("lua_newstate", "state alloc"),
    0x10F475E0: ("lua_getinfo", "debug static"),
    0x10F47720: ("lua_getlocal", "debug static"),
    0x10F47770: ("lua_getstack", "debug"),
    0x10F488A0: ("lua_resume", ""),
    0x116CFA80: ("luaL_openlibs", ""),
}
PRINT_HOOK = 0x11FB5B30  # .data pointer read by base.print 0x116cfac0, set by 0x10f460d0


def in_lua(addr: int) -> bool:
    return any(lo <= addr < hi for lo, hi in LUA_BLOCKS)


def writable(addr: int, image: bytes) -> bool:
    pe = int.from_bytes(image[0x3C:0x40], "little")
    n = int.from_bytes(image[pe + 6:pe + 8], "little")
    table = pe + 24 + int.from_bytes(image[pe + 20:pe + 22], "little")
    for i in range(n):
        s = table + 40 * i
        vsize, rva = (int.from_bytes(image[s + 8 + k:s + 12 + k], "little") for k in (0, 4))
        flags = int.from_bytes(image[s + 36:s + 40], "little")
        if IMAGE_BASE + rva <= addr < IMAGE_BASE + rva + vsize:
            return bool(flags & 0x80000000)
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tsv", help="write the per-entry table here")
    ap.add_argument("--image", type=Path, help="path of empire.retail.dll (default: the checkout's copy)")
    args = ap.parse_args(argv)
    if args.image:
        image_mod.IMAGE_PATH = args.image

    image = load_image()
    md = _decoder()
    fns = {f.addr: f for f in load_functions()}
    for f in load_extra():
        fns.setdefault(f.addr, f)
    spans = sorted((lo, hi, f.addr) for f in fns.values() for lo, hi in f.ranges)

    def owner(addr: int):
        i = bisect.bisect_right(spans, (addr, 1 << 40, 0)) - 1
        while i >= 0 and addr - spans[i][0] < 0x200000:
            if spans[i][0] <= addr < spans[i][1]:
                return spans[i][2]
            i -= 1
        return None

    # Candidate engine functions: a call/jmp rel32 or an absolute dword that
    # lands in a Lua block. Confirmed below by decoding the owning function.
    cand = set()
    for m in re.finditer(rb"[\xe8\xe9]", image):
        off = m.start()
        if off + 5 > len(image):
            break
        tgt = (IMAGE_BASE + off + 5 + int.from_bytes(image[off + 1:off + 5], "little", signed=True)) & 0xFFFFFFFF
        if in_lua(tgt):
            cand.add(IMAGE_BASE + off)
    for pat in (rb"(?=(..[\xf4\xf5]\x10))", rb"(?=(..[\x6c\x6d]\x11))"):
        for m in re.finditer(pat, image, re.S):
            if in_lua(int.from_bytes(m.group(1), "little")):
                cand.add(IMAGE_BASE + m.start())
    owners = {o for o in map(owner, cand) if o is not None and not in_lua(o)}

    sites = defaultdict(list)       # target -> [(function, site)]
    refs = []                       # (function, insn, value)
    for fa in sorted(owners):
        for lo, hi in fns[fa].ranges:
            for ins in md.disasm(image[lo - IMAGE_BASE:hi - IMAGE_BASE], lo):
                for op in ins.operands:
                    if op.type == X.X86_OP_IMM:
                        v = op.imm & 0xFFFFFFFF
                        if not in_lua(v):
                            continue
                        if ins.id in (X.X86_INS_CALL, X.X86_INS_JMP):
                            sites[v].append((fa, ins.address))
                        elif ins.group(X.X86_GRP_JUMP):
                            continue
                        else:
                            refs.append((fa, ins.address, v))
                    elif op.type == X.X86_OP_MEM and op.mem.base == 0 and in_lua(op.mem.disp & 0xFFFFFFFF):
                        refs.append((fa, ins.address, op.mem.disp & 0xFFFFFFFF))

    data_refs = defaultdict(list)   # writable address -> [Lua instruction]
    for fa, f in fns.items():
        if not in_lua(fa):
            continue
        for lo, hi in f.ranges:
            for ins in md.disasm(image[lo - IMAGE_BASE:hi - IMAGE_BASE], lo):
                for op in ins.operands:
                    v = None
                    if op.type == X.X86_OP_MEM and op.mem.base == 0:
                        v = op.mem.disp & 0xFFFFFFFF
                    elif op.type == X.X86_OP_IMM and ins.id not in (X.X86_INS_CALL, X.X86_INS_JMP):
                        v = op.imm & 0xFFFFFFFF
                    if v is not None and IMAGE_BASE <= v < IMAGE_BASE + len(image) and writable(v, image):
                        data_refs[v].append(ins.address)

    rows = []
    for tgt in sorted(sites, key=lambda t: (-len(sites[t]), t)):
        name, tags = ENTRIES.get(tgt, ("NOT AN API ENTRY", ""))
        s = sites[tgt]
        rows.append((tgt, name, tags, len(s), len({f for f, _ in s}), " ".join(f"{a:08x}" for _, a in s[:3])))
    unknown = [r for r in rows if r[0] not in ENTRIES]
    print(f"{'entry':8}  {'name':30} {'sites':>5} {'funcs':>5}  marshalling / example sites")
    for tgt, name, tags, n, nf, ex in rows:
        print(f"{tgt:08x}  {name:30} {n:5} {nf:5}  {tags or '-'} | {ex}")
    print(f"entries {len(rows)}, call sites {sum(r[3] for r in rows)}, "
          f"engine functions {len({f for s in sites.values() for f, _ in s})}")
    print(f"engine immediates/displacements into Lua code: {len(refs)}")
    for fa, ia, v in refs[:20]:
        print(f"  {fa:08x} @ {ia:08x} -> {v:08x}")
    print("Lua references to writable data: " + (", ".join(
        f"{v:08x} ({len(a)}x, e.g. {a[0]:08x})" for v, a in sorted(data_refs.items())) or "none"))
    if set(data_refs) - {PRINT_HOOK}:
        print("  note: writable data other than the print hook pointer")
    if args.tsv:
        with open(args.tsv, "w", newline="\n", encoding="utf-8") as fh:
            fh.write("entry\tname\tmarshalling\tengine_sites\tengine_functions\texample_sites\n")
            for tgt, name, tags, n, nf, ex in rows:
                fh.write(f"{tgt:08x}\t{name}\t{tags}\t{n}\t{nf}\t{ex}\n")
    if unknown:
        print("engine calls into Lua functions that are not public entries:", ", ".join(f"{r[0]:08x}" for r in unknown))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
