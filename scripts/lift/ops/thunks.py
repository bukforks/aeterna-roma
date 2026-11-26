"""x87 and SIMD instructions: executed on the host through byte thunks.

These instructions are not re-expressed in C. Each becomes a call to a small
leaf routine made of the original instruction bytes, so its semantics are the
host CPU's on both sides of the differential test. Thunks are identified by
their bytes (the name is derived from them), which deduplicates them within a
batch and keeps a function's generated C independent of the batch it is in.

Two thunk shapes (calling conventions in lift_rt.h):

  lx_*  "plain": the instruction with its memory operand rewritten to [rcx],
        then ret. Used for x87 and for MMX/control forms that touch neither
        XMM nor general registers. Variants: ``_a`` returns AX (fnstsw ax),
        ``_f`` loads the guest status flags first and returns them after
        (fcomi family, fcmovcc).

  ls_*  "context": rcx = lift_ctx, edx = packed flags, r8 = memory operand.
        Saves the host's xmm6/xmm7 and any callee-saved general register it
        borrows into the context, loads guest XMM0..7 and the general-register
        operands into the same-numbered host registers, runs the instruction
        with its memory operand rewritten to [r8], stores everything back and
        returns the packed flags.

  lv_*  "context" for a VEX-encoded instruction: the same convention, with
        guest YMM0..7 assembled from the context's XMM and upper-half arrays
        and split back into them, and vzeroupper before the host's legacy SSE
        code runs again.

Thunks never touch rsp. A host fault inside one is caught by the runtime's
vectored handler, which restores the saved registers named by the thunk's
LIFT_TF_* flags.

The x87 environment and state instructions (FNSTENV, FLDENV, FNSAVE, FRSTOR)
run as plain thunks too, but the last-instruction fields of their images are
the guest's, which the runtime keeps (lift_x87_track and friends): a function
that stores an image reports every x87 instruction that is not a control
instruction to the runtime.
"""
from __future__ import annotations

from capstone import x86_const as X

from .base import GPR, MMX, OP_MEM, OP_REG, XMM, YMM, Unsupported, ea, op

LEGACY_PREFIXES = frozenset((0x26, 0x2E, 0x36, 0x3E, 0x64, 0x65, 0x66, 0x67, 0xF0, 0xF2, 0xF3))
# Segment and address-size prefixes belong to the original memory operand,
# which the thunk replaces with a host pointer.
DROPPED_PREFIXES = frozenset((0x26, 0x2E, 0x36, 0x3E, 0x64, 0x65, 0x67))
NO_MODRM = frozenset((b"\x0f\x77", b"\x0f\x0e", b"\x9b"))  # emms, femms, wait

TF_XMM, TF_RBX, TF_RBP, TF_RSI, TF_RDI = 0x01, 0x02, 0x04, 0x08, 0x10
TF_YMM = 0x20
CALLEE_SAVED = {3: (TF_RBX, 0xE0), 5: (TF_RBP, 0xE8), 6: (TF_RSI, 0xF0), 7: (TF_RDI, 0xF8)}  # gpr -> (flag, save slot)
OFF_R, OFF_XMM, OFF_SAVE_XMM = 0x00, 0x40, 0xC0
OFF_YMM_HI = 0x100

FLAGS_IN = bytes((0x89, 0xD0, 0x04, 0x7F, 0x9E))  # mov eax, edx; add al, 7fh (OF); sahf
FLAGS_OUT = bytes((0x0F, 0x90, 0xC0, 0x9F))       # seto al; lahf
RET = b"\xc3"

# Memory operand size of x87 instructions by (opcode, ModRM reg field). The
# environment/state forms are absent: they have their own handler (_x87_env).
X87_MEM_SIZE = {}
for _reg in range(8):
    X87_MEM_SIZE[(0xD8, _reg)] = 4
    X87_MEM_SIZE[(0xDA, _reg)] = 4
    X87_MEM_SIZE[(0xDC, _reg)] = 8
    X87_MEM_SIZE[(0xDE, _reg)] = 2
X87_MEM_SIZE.update({
    (0xD9, 0): 4, (0xD9, 2): 4, (0xD9, 3): 4, (0xD9, 5): 2, (0xD9, 7): 2,
    (0xDB, 0): 4, (0xDB, 1): 4, (0xDB, 2): 4, (0xDB, 3): 4, (0xDB, 5): 10, (0xDB, 7): 10,
    (0xDD, 0): 8, (0xDD, 1): 8, (0xDD, 2): 8, (0xDD, 3): 8, (0xDD, 7): 2,
    (0xDF, 0): 2, (0xDF, 1): 2, (0xDF, 2): 2, (0xDF, 3): 2, (0xDF, 4): 10, (0xDF, 5): 8, (0xDF, 6): 10, (0xDF, 7): 8,
})

# Not translated: the FXSAVE and XSAVE images expose the last instruction and
# operand pointers, which are host addresses in a thunk, and their 64-bit
# layout differs. MASKMOV addresses memory through EDI implicitly.
NOT_TRANSLATED = frozenset((
    "fxsave", "fxrstor", "fxsave64", "fxrstor64", "xsave", "xrstor",
    "xsaveopt", "xsavec", "xsaves", "xrstors", "maskmovq", "maskmovdqu",
))
# x87 environment/state instructions: mnemonic -> (image size, stores the image, reinitialises the FPU).
X87_ENV = {"fnstenv": (28, True, False), "fnsave": (108, True, True), "fldenv": (28, False, False),
           "frstor": (108, False, False)}
# VEX-encoded instructions that are translated, each form checked against the
# reference by selftest_e2e.py: mnemonic -> (opcode map, pp, opcodes, VEX.W
# (None: ignored), VEX.L values, VEX.vvvv names an operand, memory operand
# allowed). Every memory operand is the full vector (16 << L bytes) and none
# requires alignment.
VEX_FORMS = {
    "vmovdqu": (1, 2, (0x6F, 0x7F), None, (0, 1), False, True),
    "vpshufd": (1, 1, (0x70,), None, (0, 1), False, True),
    "vpcmpeqb": (1, 1, (0x74,), None, (0, 1), True, True),
    "vpcmpeqw": (1, 1, (0x75,), None, (0, 1), True, True),
    "vpxor": (1, 1, (0xEF,), None, (0, 1), True, True),
    "vpmovmskb": (1, 1, (0xD7,), None, (0, 1), False, False),
    "vpermq": (3, 1, (0x00,), 1, (1,), False, True),
    "vzeroupper": (1, 0, (0x77,), None, (0,), False, False),
}
# Instructions that write EFLAGS; the thunk loads the guest flags first, so
# flags the instruction preserves stay correct whatever the CPU does.
FLAG_WRITERS = frozenset((
    "comiss", "comisd", "ucomiss", "ucomisd", "ptest", "pcmpestri", "pcmpestrm", "pcmpistri", "pcmpistrm",
))
IMPLICIT_GPR = {"pcmpestri": (0, 1, 2), "pcmpestrm": (0, 2), "pcmpistri": (1,)}
# Capstone reports the wrong memory operand size for these.
MEM_SIZE_FIX = {"comisd": 8}
# 16-byte memory operands that do not require alignment.
UNALIGNED_OK = frozenset(("movups", "movupd", "movdqu", "lddqu", "pcmpestri", "pcmpestrm", "pcmpistri", "pcmpistrm"))
SIMD_GROUPS = frozenset((X.X86_GRP_MMX, X.X86_GRP_SSE1, X.X86_GRP_SSE2, X.X86_GRP_SSE3, X.X86_GRP_SSSE3,
                         X.X86_GRP_SSE41, X.X86_GRP_SSE42, X.X86_GRP_3DNOW, X.X86_GRP_AES, X.X86_GRP_PCLMUL,
                         X.X86_GRP_SHA))


def _split(raw: bytes):
    """-> (legacy prefixes, opcode bytes, rest)"""
    n = 0
    while n < len(raw) and raw[n] in LEGACY_PREFIXES:
        n += 1
    first = raw[n]
    if first in (0xC4, 0xC5, 0x62, 0x8F):
        raise Unsupported("VEX/EVEX/XOP encoding")
    if first == 0x0F:
        oplen = 3 if raw[n + 1] in (0x38, 0x3A) else 2
    else:
        oplen = 1
    return raw[:n], raw[n:n + oplen], raw[n + oplen:]


def _modrm_len(rest: bytes, addr16: bool) -> int:
    modrm = rest[0]
    mod, rm = modrm >> 6, modrm & 7
    if mod == 3:
        return 1
    if addr16:
        return 1 + (2 if (mod == 0 and rm == 6) else (0, 1, 2)[mod])
    n = 1 + (0, 1, 4)[mod]
    if rm == 4:
        n += 1
        if mod == 0 and (rest[1] & 7) == 5:
            n += 4
    elif mod == 0 and rm == 5:
        n += 4
    return n


def _r9(reg: int, disp: int) -> bytes:
    """ModRM (+disp) for [r9 + disp] with the given reg field; the caller supplies REX.B."""
    if disp < 0x80:
        return bytes((0x41 | (reg << 3), disp))
    return bytes((0x81 | (reg << 3),)) + disp.to_bytes(4, "little")


def _context_thunk(insn: bytes, xmm: bool, gprs: tuple[int, ...], flags: bool) -> tuple[bytes, int]:
    code = bytearray(b"\x49\x89\xc9")                                 # mov r9, rcx
    desc = 0
    if xmm:
        desc |= TF_XMM
        code += b"\x41\x0f\x11" + _r9(6, OFF_SAVE_XMM)                # movups [r9+save], xmm6
        code += b"\x41\x0f\x11" + _r9(7, OFF_SAVE_XMM + 16)           # movups [r9+save+16], xmm7
    for g in gprs:
        if g in CALLEE_SAVED:
            flag, slot = CALLEE_SAVED[g]
            desc |= flag
            code += b"\x49\x89" + _r9(g, slot)                        # mov [r9+slot], r64
    if xmm:
        for n in range(8):
            code += b"\x41\x0f\x10" + _r9(n, OFF_XMM + 16 * n)        # movups xmmN, [r9+xmm+16n]
    if flags:
        code += FLAGS_IN
    for g in gprs:
        code += b"\x41\x8b" + _r9(g, OFF_R + 4 * g)                   # mov r32, [r9+4g]
    code += insn
    for g in gprs:
        code += b"\x41\x89" + _r9(g, OFF_R + 4 * g)                   # mov [r9+4g], r32
    if flags:
        code += FLAGS_OUT
    if xmm:
        for n in range(8):
            code += b"\x41\x0f\x11" + _r9(n, OFF_XMM + 16 * n)        # movups [r9+xmm+16n], xmmN
        code += b"\x41\x0f\x10" + _r9(6, OFF_SAVE_XMM)                # movups xmm6, [r9+save]
        code += b"\x41\x0f\x10" + _r9(7, OFF_SAVE_XMM + 16)
    for g in gprs:
        if g in CALLEE_SAVED:
            code += b"\x49\x8b" + _r9(g, CALLEE_SAVED[g][1])          # mov r64, [r9+slot]
    code += RET
    return bytes(code), desc


def _vex_thunk(insn: bytes, gprs: tuple[int, ...]) -> tuple[bytes, int]:
    """Context thunk around a VEX-encoded instruction: guest YMM0..7 are whole while it runs."""
    code = bytearray(b"\x49\x89\xc9")                                 # mov r9, rcx
    desc = TF_XMM | TF_YMM
    code += b"\x41\x0f\x11" + _r9(6, OFF_SAVE_XMM)                    # movups [r9+save], xmm6
    code += b"\x41\x0f\x11" + _r9(7, OFF_SAVE_XMM + 16)               # movups [r9+save+16], xmm7
    for g in gprs:
        if g in CALLEE_SAVED:
            flag, slot = CALLEE_SAVED[g]
            desc |= flag
            code += b"\x49\x89" + _r9(g, slot)                        # mov [r9+slot], r64
    for n in range(8):
        code += b"\xc4\xc1\x78\x10" + _r9(n, OFF_XMM + 16 * n)        # vmovups xmmN, [r9+xmm+16n]
        code += bytes((0xC4, 0xC3, 0x05 | ((n ^ 0xF) << 3), 0x18)) + _r9(n, OFF_YMM_HI + 16 * n) + b"\x01"
        #                                                               vinsertf128 ymmN, ymmN, [r9+hi+16n], 1
    for g in gprs:
        code += b"\x41\x8b" + _r9(g, OFF_R + 4 * g)                   # mov r32, [r9+4g]
    code += insn
    for g in gprs:
        code += b"\x41\x89" + _r9(g, OFF_R + 4 * g)                   # mov [r9+4g], r32
    for n in range(8):
        code += b"\xc4\xc1\x78\x11" + _r9(n, OFF_XMM + 16 * n)        # vmovups [r9+xmm+16n], xmmN
        code += b"\xc4\xc3\x7d\x19" + _r9(n, OFF_YMM_HI + 16 * n) + b"\x01"  # vextractf128 [r9+hi+16n], ymmN, 1
    code += b"\xc5\xf8\x77"                                           # vzeroupper
    code += b"\x41\x0f\x10" + _r9(6, OFF_SAVE_XMM)                    # movups xmm6, [r9+save]
    code += b"\x41\x0f\x10" + _r9(7, OFF_SAVE_XMM + 16)
    for g in gprs:
        if g in CALLEE_SAVED:
            code += b"\x49\x8b" + _r9(g, CALLEE_SAVED[g][1])          # mov r64, [r9+slot]
    code += RET
    return bytes(code), desc


def _mem_operand(i):
    mems = [o for o in i.ops if o.type == OP_MEM]
    if len(mems) != 1:
        raise Unsupported("memory operand not explicit")
    return mems[0]


def _parse(i):
    """-> (kept prefixes, opcode, modrm or None, tail after modrm/sib/disp)"""
    raw = bytes(i.cs.bytes)
    prefixes, opcode, rest = _split(raw)
    kept = bytes(p for p in prefixes if p not in DROPPED_PREFIXES)
    if opcode in NO_MODRM:
        return kept, opcode, None, rest
    if not rest:
        raise Unsupported("truncated instruction")
    mlen = _modrm_len(rest, i.addr16)
    offset = i.cs.modrm_offset
    if offset and offset != len(prefixes) + len(opcode):
        raise Unsupported("ModRM position disagrees with the decoder")
    return kept, opcode, rest[0], rest[mlen:]


def _x87_track(e, i, first: int, modrm: int, mem=None) -> None:
    """In a function that stores an environment image: keeps the runtime's
    last-instruction state right after the x87 instruction just emitted (the
    rules are at the environment image in lift_model.h)."""
    if not e.x87_env:
        return
    if modrm >= 0xC0:
        if first == 0xDB and modrm == 0xE3:  # fninit
            e.line("c->x87_fip = c->x87_fdp = c->x87_fop = 0u;")
            return
        if (first == 0xDF and modrm == 0xE0) or (first == 0xDB and 0xE0 <= modrm <= 0xE4):
            return  # fnstsw ax, feni, fdisi, fnclex, fsetpm: control instructions
        if first == 0xDB and modrm <= 0xE7 and modrm >= 0xE5:
            raise Unsupported("undefined x87 opcode in a function that stores an environment image")
    elif (first == 0xD9 and (modrm >> 3) & 7 in (5, 7)) or (first == 0xDD and (modrm >> 3) & 7 == 7):
        return  # fldcw, fnstcw, fnstsw m16: control instructions
    fop = ((first & 7) << 8) | modrm
    if mem is None:
        e.line(f"lift_x87_track(c, 0x{fop:03x}u, 0u, 0u);")
    else:
        e.line(f"lift_x87_track(c, 0x{fop:03x}u, 1u, {ea(i, mem, segment=False)});")


def _x87(e, i):
    kept, opcode, modrm, tail = _parse(i)
    if modrm is None:  # wait
        e.line(f"LIFT_TX({e.thunk('lx_' + opcode.hex(), kept + opcode + RET)})(0);")
        return
    first = opcode[0]
    if modrm >= 0xC0:
        insn = kept + opcode + bytes((modrm,))
        stem = "lx_" + insn.hex()
        if first == 0xDF and modrm == 0xE0:  # fnstsw ax
            e.line(f"LIFT_W16(0, LIFT_TXR({e.thunk(stem + '_a', insn + RET)})(0, 0u));")
        elif (first in (0xDA, 0xDB) and modrm < 0xE0) or (first in (0xDB, 0xDF) and 0xE8 <= modrm <= 0xF7):
            # fcmovcc reads EFLAGS; fcomi/fcomip/fucomi/fucomip write them.
            name = e.thunk(stem + "_f", FLAGS_IN + insn + FLAGS_OUT + RET)
            e.line(f"lift_flags_unpack(c, LIFT_TXR({name})(0, lift_flags_pack(c)));")
        else:
            e.line(f"LIFT_TX({e.thunk(stem, insn + RET)})(0);")
        _x87_track(e, i, first, modrm)
        return
    size = X87_MEM_SIZE.get((first, (modrm >> 3) & 7))
    if size is None:
        raise Unsupported("x87 environment/state instruction")
    insn = kept + opcode + bytes(((modrm & 0x38) | 0x01,))  # mod=00 rm=001: [rcx]
    mem = _mem_operand(i)
    e.decl(f"uint8_t *m = lift_mptr(c, {ea(i, mem)}, {size}u);")
    e.line(f"LIFT_TX({e.thunk('lx_' + insn.hex(), insn + RET)})(m);")
    _x87_track(e, i, first, modrm, mem)
    e.line("LIFT_MDONE();")


def _x87_env(e, i):
    """FNSTENV, FNSAVE, FLDENV, FRSTOR with the 32-bit protected-mode image."""
    size, stores, reinit = X87_ENV[i.mnem]
    kept, opcode, modrm, tail = _parse(i)
    if kept or modrm is None or modrm >= 0xC0:
        raise Unsupported("x87 environment instruction with a 16-bit image or without a memory operand")
    insn = opcode + bytes(((modrm & 0x38) | 0x01,))  # [rcx]
    e.decl(f"uint8_t *m = lift_mptr_env(c, {ea(i, _mem_operand(i))}, {size}u);")
    e.line(f"LIFT_TX({e.thunk('lx_' + insn.hex(), insn + RET)})(m);")
    if stores:
        e.line(f"lift_x87_env_stored(c, m, {int(reinit)}u);")
        e.line("LIFT_MDONE();")
    else:
        e.line("lift_x87_env_loaded(c, m);")


def _vex(e, i):
    """A VEX-encoded instruction of VEX_FORMS, re-encoded for the 64-bit host."""
    form = VEX_FORMS.get(i.mnem)
    if form is None:
        raise Unsupported("VEX-encoded instruction outside the translated set")
    want_map, want_pp, opcodes, want_w, l_values, uses_vvvv, mem_ok = form
    raw = bytes(i.cs.bytes)
    n = 0
    while raw[n] in LEGACY_PREFIXES:
        if raw[n] not in DROPPED_PREFIXES:
            raise Unsupported("operand-size, repeat or lock prefix before VEX")  # #UD on the CPU
        n += 1
    if raw[n] == 0xC5:
        b = raw[n + 1]
        plain, vmap, w, rest = bool(b & 0x80), 1, 0, raw[n + 2:]
    else:
        b = raw[n + 2]
        plain, vmap, w, rest = (raw[n + 1] & 0xE0) == 0xE0, raw[n + 1] & 0x1F, b >> 7, raw[n + 3:]
    vvvv, vl, pp = (b >> 3) & 0xF, (b >> 2) & 1, b & 3  # vvvv as encoded: inverted
    # In 32-bit code the CPU ignores VEX.B and the top bit of vvvv; the same
    # bytes mean other registers on the host, so only the plain encoding is taken.
    if not plain or not vvvv & 8:
        raise Unsupported("VEX prefix names a register above 7")
    if (vmap, pp) != (want_map, want_pp) or rest[0] not in opcodes or vl not in l_values or \
            (want_w is not None and w != want_w) or (not uses_vvvv and vvvv != 0xF):
        raise Unsupported("VEX form disagrees with the decoder")
    gprs = set()
    for o in i.ops:
        if o.type != OP_REG or o.reg in XMM or o.reg in YMM:
            continue
        index, _, kind = GPR.get(o.reg, (4, 0, ""))
        if kind != "d" or index == 4:
            raise Unsupported("register operand of a VEX-encoded instruction")
        gprs.add(index)
    b2 = ((w if want_w is not None else 0) << 7) | (vvvv << 3) | (vl << 2) | pp
    mems = [o for o in i.ops if o.type == OP_MEM]
    store = False
    if len(rest) == 1:  # vzeroupper: no ModRM
        if i.ops:
            raise Unsupported("VEX form disagrees with the decoder")
        insn = bytes((0xC4, 0xE0 | vmap, b2)) + rest
    else:
        modrm = rest[1]
        tail = rest[1 + _modrm_len(rest[1:], i.addr16):]
        if i.cs.modrm_offset != len(raw) - len(rest) + 1 or len(tail) != sum(o.type == X.X86_OP_IMM for o in i.ops):
            raise Unsupported("ModRM position disagrees with the decoder")
        if modrm >= 0xC0:
            if mems:
                raise Unsupported("implicit memory operand")
            insn = bytes((0xC4, 0xE0 | vmap, b2, rest[0], modrm)) + tail
        else:
            size = 16 << vl
            if not mem_ok or len(mems) != 1 or mems[0].size != size:
                raise Unsupported("memory operand of a VEX-encoded instruction")
            store = i.ops[0].type == OP_MEM
            e.decl(f"uint8_t *m = lift_mptr(c, {ea(i, mems[0])}, {size}u);")
            insn = bytes((0xC4, 0xC0 | vmap, b2, rest[0], modrm & 0x38)) + tail  # VEX.B: [r8]
    order = tuple(sorted(gprs))
    code, desc = _vex_thunk(insn, order)
    name = e.thunk(f"lv_{insn.hex()}" + ("_" + "".join(str(g) for g in order) if order else ""), code, desc)
    e.line(f"(void)LIFT_TS({name})(c, 0u, {'m' if mems else '0'});")
    if store:
        e.line("LIFT_MDONE();")


def _simd(e, i):
    mnem = i.mnem
    kept, opcode, modrm, tail = _parse(i)
    xmm = False
    gprs = set(IMPLICIT_GPR.get(mnem, ()))
    high_byte = False
    for o in i.ops:
        if o.type != OP_REG:
            continue
        if o.reg in XMM:
            xmm = True
        elif o.reg in GPR:
            index, _, kind = GPR[o.reg]
            gprs.add(index)
            high_byte |= kind == "h"
        elif o.reg not in MMX:
            raise Unsupported("register outside XMM0..7/MM0..7/general registers")
    if 4 in gprs:
        raise Unsupported("esp as an operand of a thunked instruction")
    flags = mnem in FLAG_WRITERS
    has_mem = modrm is not None and modrm < 0xC0
    plain = not xmm and not gprs and not flags

    if has_mem:
        mem = _mem_operand(i)
        size = MEM_SIZE_FIX.get(mnem, mem.size)
        if not 1 <= size <= 16:
            raise Unsupported(f"memory operand size {size}")
        if high_byte:
            raise Unsupported("high-byte register with a rewritten memory operand")
        aligned = size == 16 and mnem not in UNALIGNED_OK
        e.decl(f"uint8_t *m = lift_mptr{'_a16' if aligned else ''}(c, {ea(i, mem)}, {size}u);")
        if plain:
            insn = kept + opcode + bytes(((modrm & 0x38) | 0x01,)) + tail          # [rcx]
        else:
            insn = kept + b"\x41" + opcode + bytes(((modrm & 0x38),)) + tail      # REX.B, [r8]
    else:
        if any(o.type == OP_MEM for o in i.ops):
            raise Unsupported("implicit memory operand")
        insn = kept + opcode + (bytes((modrm,)) if modrm is not None else b"") + tail
    arg = "m" if has_mem else "0"

    if plain:
        e.line(f"LIFT_TX({e.thunk('lx_' + insn.hex(), insn + RET)})({arg});")
    else:
        order = tuple(sorted(gprs))
        code, desc = _context_thunk(insn, xmm, order, flags)
        suffix = ("x" if xmm else "") + ("f" if flags else "") + "".join(str(g) for g in order)
        name = e.thunk(f"ls_{insn.hex()}_{suffix}", code, desc)
        if flags:
            e.line(f"lift_flags_unpack(c, LIFT_TS({name})(c, lift_flags_pack(c), {arg}));")
        else:
            e.line(f"(void)LIFT_TS({name})(c, 0u, {arg});")
    if has_mem and i.ops[0].type == OP_MEM:
        e.line("LIFT_MDONE();")  # the memory operand is the destination


def lift_thunk(e, i):
    """Fallback for every instruction without a C handler."""
    if i.mnem in NOT_TRANSLATED:
        raise Unsupported("state image instruction")
    raw = i.cs.bytes
    n = 0
    while n < len(raw) and raw[n] in LEGACY_PREFIXES:
        n += 1
    if n < len(raw) and raw[n] in (0xC4, 0xC5) and i.mnem not in ("les", "lds"):
        _vex(e, i)
    elif n < len(raw) and (0xD8 <= raw[n] <= 0xDF or raw[n] == 0x9B):
        _x87(e, i)
    elif any(o.type == OP_REG and (o.reg in XMM or o.reg in MMX) for o in i.ops) or \
            not SIMD_GROUPS.isdisjoint(i.cs.groups):
        _simd(e, i)
    else:
        raise Unsupported("no handler")


op("wait")(_x87)
op(*X87_ENV)(_x87_env)
