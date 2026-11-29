"""Mutation audit of the lifted tier's tests (docs/lifted_tier.md, "Mutation audit").

    python scripts/lift/mutation_audit.py list                  the mutants, checked against the sources
    python scripts/lift/mutation_audit.py baseline              driver sample and form index on the unmutated tools
    python scripts/lift/mutation_audit.py run [--only ID ...]   apply, run the layers, record, restore
    python scripts/lift/mutation_audit.py report                kill matrix from the recorded results
    python scripts/lift/mutation_audit.py restore               put back a mutant that a killed run left applied
    python scripts/lift/mutation_audit.py boundary-flags        image scan: status flags read across a call or return
    python scripts/lift/mutation_audit.py overwritten-stores    image scan: stores only a callee could read

A mutant is one small semantic change to a tool source: (file, exact old text,
new text). `run` applies one mutant at a time and records which layer notices:

  unit       scripts/test_lift_driver.py
  gate       scripts/test_lift_ledger.py. It fails for every change to a tool
             source, because the committed ledger names the source hashes; that
             is a change detector, not a test of behaviour, and is recorded
             apart from the kills.
  flags, vectors, synthetic, real
             the stages of selftest_lift.py. The real stage has no expected
             values (it checks that two runs agree and that no trial is a
             harness failure), so it is run only for mutants the other stages
             and selftest_e2e.py let through.
  e2e        selftest_e2e.py
  sample     driver.py run --smallest 4000 --stride 3000 --workers 8: how many
             of the sampled functions turn to mismatch, or leave "verified" in
             another way.
  targeted   the same driver run over up to 400 functions of the whole
             inventory that contain the mutated form, when the sample holds
             fewer than 40 of them.

For every mutant the audit also says which instructions carry the mutated
form. For a change to the lifter these are the instructions whose generated C
(with the bytes of the thunks it names) differs from the unmutated lifter's,
optionally narrowed by a pattern; for a change to the runtime they are the
instructions whose generated C matches a pattern or predicate given with the
mutant. From that and the coverage bitmaps of the unmutated run come, per
mutant: the functions that contain the form, the functions in which a matching
trial of the unmutated run executes it, and the functions that detect it.

The mutated file is restored in a finally block. A journal under
generated/lifted/mutation/ lets the next start restore it when the process was
killed, and after every mutant "git diff --quiet HEAD" over the tool sources
must hold. Results are written to generated/lifted/mutation/.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import pickle
import re
import shutil
import subprocess
import sys
import time
import zlib
from dataclasses import dataclass
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from capstone import CS_AC_READ, CS_AC_WRITE  # noqa: E402
from capstone import x86_const as X  # noqa: E402

import batch_verify as bv  # noqa: E402
import driver  # noqa: E402
from build_batch import RUNTIME_OBJ_DIR, default_meta  # noqa: E402
from image import GENERATED, ROOT, function_index, load_functions  # noqa: E402
from lifter import lift_function  # noqa: E402
from meta import decode, job_lines  # noqa: E402

WORK = GENERATED / "mutation"
JOURNAL = WORK / "applied.json"
BACKUP = WORK / "applied.orig"
FORMS_BASE = WORK / "forms_base.pkl"
FORMS_CRC = WORK / "forms_crc.pkl"
SAMPLE_ARGS = ["--smallest", "4000", "--stride", "3000"]
WORKERS = "8"
PARAMS = bv.Params()
TARGET_MAX = 400       # functions in a targeted run
TARGET_BELOW = 40      # a targeted run is made when the sample holds fewer functions with the form
LIFTER_FILES = ("scripts/lift/ops/", "scripts/lift/lifter.py", "scripts/lift/meta.py")
RT_C = "port/lifted_runtime/lift_rt.c"
RT_H = "port/lifted_runtime/lift_rt.h"
OPS = "scripts/lift/ops/"
BV = "scripts/lift/batch_verify.py"
ANY_ACCESS = r"lift_[rw](8|16|32)\(|lift_mptr|lift_push|lift_pop|lift_(movs|stos|lods|scas|cmps)\("
SZP_WRITERS = (r"lift_(add|adc|sub|sbb|logic|inc|dec|neg|shl|shr|sar|shld|shrd|imul|imul1_|mul|bsf|bsr)(8|16|32)\("
               r"|lift_(scas|cmps)\(")


@dataclass(frozen=True)
class Mutant:
    id: str
    family: str
    file: str
    old: str
    new: str
    what: str
    # Which instructions carry the form: None = the instructions whose generated C changes (lifter
    # mutants only); ("re", pattern) = the statements match; ("fn", name) = FORM_FUNCS[name];
    # "all" = every instruction. For a lifter mutant a pattern or predicate narrows the changed
    # instructions and is applied to the C the mutated lifter emits.
    form: object = None

    @property
    def lifter(self) -> bool:
        return self.file.startswith(LIFTER_FILES)


M = Mutant
MUTANTS = (
    # ---- operands of mov, lea and everything that addresses memory or registers ----
    M("ea_scale_as_shift", "operands", OPS + "base.py",
      '        parts.append(reg_rd(m.index) + (f" * {m.scale}u" if m.scale != 1 else ""))',
      '        parts.append(f"({reg_rd(m.index)} << {m.scale}u)" if m.scale != 1 else reg_rd(m.index))',
      "memory operand: index shifted by the scale factor instead of multiplied (lea too)"),
    M("ea_disp8_zero_extended", "operands", OPS + "base.py",
      "    disp = m.disp & 0xFFFFFFFF\n    if disp or not parts:",
      "    disp = m.disp & (0xFF if -0x80 <= m.disp < 0 else 0xFFFFFFFF)\n    if disp or not parts:",
      "memory operand: a negative 8-bit displacement is zero extended"),
    M("ea_fs_base_dropped", "operands", OPS + "base.py",
      '    if segment and m.segment == X.X86_REG_FS:\n        expr += " + LIFT_FS"',
      '    if segment and m.segment == X.X86_REG_GS:\n        expr += " + LIFT_FS"',
      "FS override: the segment base is not added"),
    M("reg16_write_zero_extends", "operands", RT_H,
      "#define LIFT_W16(i, v) (c->r[i] = (c->r[i] & 0xffff0000u) | ((uint32_t)(v) & 0xffffu))",
      "#define LIFT_W16(i, v) (c->r[i] = (uint32_t)(v) & 0xffffu)",
      "16-bit register write clears bits 16..31", ("re", r"LIFT_W16\(")),
    M("reg8h_read_as_low", "operands", OPS + "base.py",
      '    return {"w": "LIFT_R16", "l": "LIFT_R8L", "h": "LIFT_R8H"}[kind] + f"({n})"',
      '    return {"w": "LIFT_R16", "l": "LIFT_R8L", "h": "LIFT_R8L"}[kind] + f"({n})"',
      "AH/CH/DH/BH read as AL/CL/DL/BL"),
    M("reg8h_write_clears_upper", "operands", RT_H,
      "#define LIFT_W8H(i, v) (c->r[i] = (c->r[i] & 0xffff00ffu) | (((uint32_t)(v) & 0xffu) << 8))",
      "#define LIFT_W8H(i, v) (c->r[i] = (c->r[i] & 0x000000ffu) | (((uint32_t)(v) & 0xffu) << 8))",
      "write to AH/CH/DH/BH clears bits 16..31", ("re", r"LIFT_W8H\(")),
    M("fault_addr_first_byte", "memory", RT_C,
      "    if (lm_access_fault(&c->env, addr, len, &fault_addr)) {\n        lift_fault(c, fault_addr);\n    }",
      "    if (lm_access_fault(&c->env, addr, len, &fault_addr)) {\n        lift_fault(c, addr);\n    }",
      "fault that straddles a page reports the access's first byte, not the first invalid byte",
      ("re", ANY_ACCESS)),
    # ---- extensions ----
    M("movsx_as_movzx", "extension", OPS + "move.py",
      '    e.line(reg_wr(dst.reg, f"LIFT_SX{src.size * 8}({rd(i, src)})"))',
      "    e.line(reg_wr(dst.reg, rd(i, src)))",
      "movsx zero extends"),
    M("movzx_as_movsx", "extension", OPS + "move.py",
      "    dst, src = i.ops\n    e.line(reg_wr(dst.reg, rd(i, src)))",
      '    dst, src = i.ops\n    e.line(reg_wr(dst.reg, f"LIFT_SX{src.size * 8}({rd(i, src)})"))',
      "movzx sign extends"),
    M("cdq_as_zero", "extension", OPS + "move.py",
      '    e.line(f"c->r[{EDX}] = (c->r[{EAX}] & 0x80000000u) ? 0xffffffffu : 0u;")',
      '    e.line(f"c->r[{EDX}] = 0u;")',
      "cdq clears edx instead of sign extending eax"),
    M("cwde_as_zero_ext", "extension", OPS + "move.py",
      '    e.line(f"c->r[{EAX}] = LIFT_SX16(c->r[{EAX}]);")',
      '    e.line(f"c->r[{EAX}] = LIFT_R16({EAX});")',
      "cwde zero extends ax"),
    # ---- stack ----
    M("push_moves_esp_first", "stack", OPS + "control.py",
      '    e.line(f"lift_push{sz(size)}(c, {rd(i, src)});")',
      '    e.line(f"c->r[{ESP}] -= {size}u; lift_w{sz(size)}(c, c->r[{ESP}], {rd(i, src)});")',
      "push decrements esp before it evaluates its operand (push esp, push [esp+n], a faulting push [mem])",
      ("re", r"lift_w32\(c, c->r\[4\], [^;]*(c->r\[4\]|lift_r32\()")),
    M("push_fault_esp_moved", "stack", RT_C,
      "    uint32_t sp = c->r[LM_ESP] - 4u;\n    lift_w32(c, sp, v);\n    c->r[LM_ESP] = sp;",
      "    uint32_t sp = c->r[LM_ESP] - 4u;\n    c->r[LM_ESP] = sp;\n    lift_w32(c, sp, v);",
      "push moves esp before the store, so a faulting push or call leaves esp changed",
      ("re", r"lift_push32\(")),
    M("push_imm8_zero_extended", "stack", OPS + "control.py",
      '    e.line(f"lift_push{sz(size)}(c, {rd(i, src)});")',
      '    e.line(f"lift_push{sz(size)}(c, {rd(i, src, 1) if src.type == OP_IMM and i.size == 2 else rd(i, src)});")',
      "push imm8 zero extends the immediate"),
    M("push_esp_new_value", "stack", OPS + "control.py",
      '    e.line(f"lift_push{sz(size)}(c, {rd(i, src)});")',
      '    e.line(f"lift_push{sz(size)}(c, {rd(i, src)}" + (" - 4u" if rd(i, src) == f"c->r[{ESP}]" else "") + ");")',
      "push esp stores the decremented value"),
    M("push_mem_esp_after_decrement", "stack", OPS + "control.py",
      '    e.line(f"lift_push{sz(size)}(c, {rd(i, src)});")',
      '    e.line(f"lift_push{sz(size)}(c, " + (rd(i, src).replace(f"c->r[{ESP}]", f"(c->r[{ESP}] - 4u)")'
      ' if src.type == OP_MEM else rd(i, src)) + ");")',
      "push [esp+n] addresses its source with the decremented esp"),
    M("pop_mem_addr_before_pop", "stack", OPS + "control.py",
      '        e.line(f"c->r[{ESP}] = sp + {size}u;")\n        e.line(f"ea = {ea(i, dst)};")\n'
      '        e.line(f"c->r[{ESP}] = sp;")\n',
      '        e.line(f"ea = {ea(i, dst)};")\n',
      "pop [mem] computes an esp-relative destination with esp before the pop",
      ("re", r"ea = [^;]*c->r\[4\]")),
    M("ret_n_ignored", "stack", OPS + "control.py",
      '    e.line(f"c->r[{ESP}] += 0x{4 + extra:x}u;")',
      '    e.line(f"c->r[{ESP}] += 0x4u;")',
      "ret n releases only the return address"),
    M("leave_pops_from_esp", "stack", OPS + "control.py",
      '    e.decl("uint32_t v = lift_r32(c, bp);")',
      '    e.decl(f"uint32_t v = lift_r32(c, c->r[{ESP}]);")',
      "leave takes the saved ebp from [esp] instead of [ebp]"),
    M("pushfd_if_clear", "stack", RT_C,
      "    c->eflags_other = eflags & ~EFLAGS_MODELLED;",
      "    c->eflags_other = 0x2u;",
      "pushfd image has IF clear", ("re", r"lift_eflags_get\(")),
    M("lahf_bit1_clear", "stack", RT_C,
      "           0x200u | ((uint32_t)c->cf << 8) | c->of;",
      "           ((uint32_t)c->cf << 8) | c->of;",
      "lahf image lacks the always-one bit 1", ("re", r"lift_flags_pack\(c\) >> 8")),
    M("popfd_id_bit_fixed", "stack", RT_C,
      "#define EFLAGS_USER_OTHER 0x00244000u /* NT, AC, ID */",
      "#define EFLAGS_USER_OTHER 0x00044000u /* NT, AC, ID */",
      "popfd cannot change the ID flag", ("re", r"lift_eflags_set(16)?\(")),
    # ---- calls, stubs, events ----
    M("stub_pop_bytes_ignored", "call/stub", RT_C,
      "    c->r[LM_ESP] = esp + 4u + cs->pop_bytes;",
      "    c->r[LM_ESP] = esp + 4u;",
      "call stub does not release the callee's stack arguments", ("fn", "call_pops")),
    M("stub_ecx_edx_swapped", "call/stub", RT_C,
      "    lm_stub_call_regs(c->seed, c->stub_n, &c->r[LM_EAX], &c->r[LM_ECX], &c->r[LM_EDX]);",
      "    lm_stub_call_regs(c->seed, c->stub_n, &c->r[LM_EAX], &c->r[LM_EDX], &c->r[LM_ECX]);",
      "call stub writes its ecx and edx results the wrong way round", ("fn", "call")),
    M("stub_counter_stuck", "call/stub", RT_C,
      "    c->eip = site;\n    c->stub_n++;",
      "    c->eip = site;",
      "call stub does not advance the stub counter: every call returns the first call's values",
      ("fn", "call")),
    M("stub_fp_push_not_loaded", "call/stub", RT_C,
      "        lm_fx_push(c->fx, st0);\n        x87_load(c->fx);",
      "        lm_fx_push(c->fx, st0);",
      "float-returning stub edits the saved image but never loads it: ST(0) is not pushed",
      ("fn", "call_fp")),
    M("call_stack_words_shifted", "call/stub", RT_C,
      "        stack[i] = peek32(c, esp + 4u + 4u * i);",
      "        stack[i] = peek32(c, esp + 4u * i);",
      "call event records the stack from the return address instead of above it", ("fn", "call")),
    M("call_fx_not_captured", "call/stub", RT_C,
      "    fx_capture(c);\n    lm_hash_call(&c->hash, target, site, c->r, eflags, c->fx, stack);",
      "    lm_hash_call(&c->hash, target, site, c->r, eflags, c->fx, stack);",
      "call event hashes a stale x87/SSE image", ("fn", "call")),
    M("call_target_read_after_push", "call/stub", OPS + "control.py",
      '        e.decl(f"uint32_t t = {rd(i, target)};")\n        e.line(f"lift_push32(c, 0x{i.next:08x}u);")\n'
      '        e.dispatch("t")',
      '        e.line(f"lift_push32(c, 0x{i.next:08x}u);")\n        e.decl(f"uint32_t t = {rd(i, target)};")\n'
      '        e.dispatch("t")',
      "indirect call pushes the return address before it reads its target from memory (esp-relative target, "
      "faulting read)",
      ("re", r"lift_push32\(c, 0x[0-9a-f]+u\); uint32_t t = [^;]*(c->r\[4\]|lift_r32\()")),
    M("cpuid_ecx_not_written", "call/stub", RT_C,
      "    if (kind == LM_INSN_CPUID || kind == LM_INSN_RDTSCP) {",
      "    if (kind == LM_INSN_RDTSCP) {",
      "cpuid stub does not write ecx", ("re", r"lift_stub_insn\(c, 1u\)")),
    M("meta_pop_bytes_zero", "metadata", "scripts/lift/meta.py",
      "                meta.calls[site] = (callee.pop_bytes, callee.fp_ret)",
      "                meta.calls[site] = (0, callee.fp_ret)",
      "job file: every direct call gets pop_bytes 0 (both sides read the same table)"),
    M("fallthrough_goto_missing", "control flow", "scripts/lift/lifter.py",
      "        if e.fallthrough and (k == last or insns[k + 1].address != end):",
      "        if e.fallthrough and k == last:",
      "an instruction that falls off the end of a body range continues in the next range"),
    M("jmp_indirect_no_dispatch", "control flow", OPS + "control.py",
      "        e.dispatch(rd(i, target))",
      '        e.line(f"c->eip = {rd(i, target)}; goto leave;")\n        e.fallthrough = False',
      "indirect jmp never re-enters the dispatch: a jump-table target inside the body is given up",
      ("fn", "jump_table")),
    # ---- integer arithmetic and flags ----
    M("adc_ignores_carry", "arith/flags", RT_C,
      "DEF_BINARY(adc, add_n(c, a, b, c->cf, BITS))",
      "DEF_BINARY(adc, add_n(c, a, b, 0u, BITS))",
      "adc adds without the carry", ("re", r"lift_adc(8|16|32)\(")),
    M("sbb_ignores_borrow", "arith/flags", RT_C,
      "DEF_BINARY(sbb, sub_n(c, a, b, c->cf, BITS))",
      "DEF_BINARY(sbb, sub_n(c, a, b, 0u, BITS))",
      "sbb subtracts without the borrow", ("re", r"lift_sbb(8|16|32)\(")),
    M("inc_sets_cf", "arith/flags", RT_C,
      "DEF_UNARY(inc, inc_n(c, a, BITS))",
      "DEF_UNARY(inc, add_n(c, a, 1u, 0u, BITS))",
      "inc updates CF like add 1", ("re", r"lift_inc(8|16|32)\(")),
    M("dec_sets_cf", "arith/flags", RT_C,
      "DEF_UNARY(dec, dec_n(c, a, BITS))",
      "DEF_UNARY(dec, sub_n(c, a, 1u, 0u, BITS))",
      "dec updates CF like sub 1", ("re", r"lift_dec(8|16|32)\(")),
    M("neg_keeps_cf", "arith/flags", RT_C,
      "DEF_UNARY(neg, sub_n(c, 0u, a, 0u, BITS))",
      "DEF_UNARY(neg, inc_n(c, ~a, BITS))",
      "neg computed as not+inc: CF is not updated (AF differs too)", ("re", r"lift_neg(8|16|32)\(")),
    M("add_af_cleared", "arith/flags", RT_C,
      "    c->cf = (uint8_t)((wide >> bits) & 1u);\n    c->af = (uint8_t)(((a ^ b ^ r) >> 4) & 1u);\n"
      "    c->of = (uint8_t)((((a ^ r) & (b ^ r)) >> (bits - 1u)) & 1u);",
      "    c->cf = (uint8_t)((wide >> bits) & 1u);\n    c->af = 0u;\n"
      "    c->of = (uint8_t)((((a ^ r) & (b ^ r)) >> (bits - 1u)) & 1u);",
      "add/adc clear the adjust flag", ("re", r"lift_(add|adc)(8|16|32)\(")),
    M("parity_low_nibble", "arith/flags", RT_C,
      "    x ^= x >> 4;\n    return (uint8_t)((0x9669u >> (x & 15u)) & 1u);",
      "    return (uint8_t)((0x9669u >> (x & 15u)) & 1u);",
      "parity flag computed from the low four bits only", ("re", SZP_WRITERS)),
    M("sub_of_as_add", "arith/flags", RT_C,
      "    c->of = (uint8_t)((((a ^ b) & (a ^ r)) >> (bits - 1u)) & 1u);",
      "    c->of = (uint8_t)((((a ^ r) & (b ^ r)) >> (bits - 1u)) & 1u);",
      "sub/cmp/sbb/neg compute OF with the formula of add",
      ("re", r"lift_(sub|sbb|neg)(8|16|32)\(|lift_(scas|cmps)\(")),
    M("logic_cf_not_cleared", "arith/flags", RT_C,
      "    r &= mask_of(bits);\n    c->cf = 0u;\n    c->of = 0u;\n    c->af = 0u;",
      "    r &= mask_of(bits);\n    c->of = 0u;\n    c->af = 0u;",
      "and/or/xor/test leave CF unchanged", ("re", r"lift_logic(8|16|32)\(")),
    # ---- multiply and divide ----
    M("imul3_uses_dst", "mul/div", OPS + "arith.py",
      "        a, b = rd(i, ops[1], size), rd(i, ops[2], size)",
      "        a, b = rd(i, dst), rd(i, ops[2], size)",
      "three-operand imul multiplies the destination instead of the source"),
    M("imul_flags_never_overflow", "mul/div", RT_C,
      "    mul_flags(c, r, 32u, wide != (int64_t)(int32_t)r);",
      "    mul_flags(c, r, 32u, 0u);",
      "two/three-operand imul never sets CF and OF", ("re", r"lift_imul32\(")),
    M("mul32_edx_not_written", "mul/div", RT_C,
      "    c->r[LM_EAX] = (uint32_t)wide;\n    c->r[LM_EDX] = (uint32_t)(wide >> 32);\n"
      "    mul_flags(c, (uint32_t)wide, 32u, (wide >> 32) != 0u);",
      "    c->r[LM_EAX] = (uint32_t)wide;\n"
      "    mul_flags(c, (uint32_t)wide, 32u, (wide >> 32) != 0u);",
      "mul r/m32 does not write the high half to edx", ("re", r"lift_mul32\(")),
    M("div32_ignores_edx", "mul/div", RT_C,
      "    uint64_t n = ((uint64_t)c->r[LM_EDX] << 32) | c->r[LM_EAX], q;",
      "    uint64_t n = c->r[LM_EAX], q;",
      "div r/m32 divides eax alone, not edx:eax", ("re", r"lift_div32\(")),
    M("div32_zero_check_missing", "mul/div", RT_C,
      "    if (src == 0u || (q = n / src) > 0xffffffffu) {",
      "    if ((q = n / src) > 0xffffffffu) {",
      "div r/m32 has no zero-divisor check: the host divide faults inside the runner",
      ("re", r"lift_div32\(")),
    M("idiv32_negative_overflow_unchecked", "mul/div", RT_C,
      "(q = n / d) > INT32_MAX || q < INT32_MIN) {",
      "(q = n / d) > INT32_MAX) {",
      "idiv r/m32 raises no divide error for a quotient below -2^31", ("re", r"lift_idiv32\(")),
    # ---- shifts and rotates ----
    M("sar_as_shr", "shift/rotate", RT_C,
      "DEF_BINARY(sar, sar_n(c, a, b, BITS))",
      "DEF_BINARY(sar, shr_n(c, a, b, BITS))",
      "sar shifts in zeros", ("re", r"lift_sar(8|16|32)\(")),
    M("shl_count_mask_63", "shift/rotate", RT_C,
      "static __forceinline uint32_t shl_n(lift_ctx *c, uint32_t a, uint32_t n, uint32_t bits) {\n"
      "    uint32_t m = mask_of(bits), r;\n    uint64_t wide;\n    a &= m;\n    n &= 31u;",
      "static __forceinline uint32_t shl_n(lift_ctx *c, uint32_t a, uint32_t n, uint32_t bits) {\n"
      "    uint32_t m = mask_of(bits), r;\n    uint64_t wide;\n    a &= m;\n    n &= 63u;",
      "shl masks its count to six bits", ("re", r"lift_shl(8|16|32)\(c, [^;]*, LIFT_R8L\(1\)\)")),
    M("shr_cf_off_by_one", "shift/rotate", RT_C,
      "    r = a >> n;\n    c->cf = (uint8_t)((a >> (n - 1u)) & 1u);",
      "    r = a >> n;\n    c->cf = (uint8_t)((a >> n) & 1u);",
      "shr takes CF from the bit above the last one shifted out", ("re", r"lift_shr(8|16|32)\(")),
    M("shr_zero_count_sets_flags", "shift/rotate", RT_C,
      "    if (n == 0u) {\n        return a;\n    }\n    r = a >> n;",
      "    if (n == 0u) {\n        set_szp(c, a, bits);\n        return a;\n    }\n    r = a >> n;",
      "shr by a zero count updates SF, ZF and PF",
      ("re", r"lift_shr(8|16|32)\(c, [^;]*, LIFT_R8L\(1\)\)")),
    M("rol_as_ror", "shift/rotate", OPS + "logic.py",
      'op("rol")(_shift("rol", "roli"))',
      'op("rol")(_shift("ror", "rori"))',
      "rol rotates right"),
    M("rol_cf_from_msb", "shift/rotate", RT_C,
      "    r = k != 0u ? ((a << k) | (a >> (bits - k))) & m : a;\n    c->cf = (uint8_t)(r & 1u);",
      "    r = k != 0u ? ((a << k) | (a >> (bits - k))) & m : a;\n    c->cf = (uint8_t)((r >> (bits - 1u)) & 1u);",
      "rol takes CF from the top bit of the result instead of the bottom one",
      ("re", r"lift_roli?(8|16|32)\(")),
    M("shld_fills_from_low_bits", "shift/rotate", RT_C,
      "    r = (a << n) | (b >> (32u - n));",
      "    r = (a << n) | (b & ((1u << n) - 1u));",
      "shld shifts in the low bits of the source instead of the high ones", ("re", r"lift_shld32\(")),
    # ---- bit operations, exchanges ----
    M("bt_mem_index_wraps", "bit/exchange", OPS + "logic.py",
      '            e.decl(f"uint32_t ea = {ea(i, dst)} + {size}u * (uint32_t)({ext}off >> {shift});")',
      '            e.decl(f"uint32_t ea = {ea(i, dst)};")',
      "bt/bts/btr/btc [mem], reg: the bit index wraps inside the addressed word"),
    M("bsr_zero_clears_dst", "bit/exchange", RT_C,
      "        _BitScanReverse(&index, src);\n        dst = index;\n    }",
      "        _BitScanReverse(&index, src);\n    }\n    dst = index;",
      "bsr of zero writes 0 to the destination", ("re", r"lift_bsr(16|32)\(")),
    M("xchg_one_sided", "bit/exchange", OPS + "move.py",
      '    e.line(write("y"))\n    e.line(wr(i, b, "x"))',
      '    e.line(write("y"))',
      "xchg does not write the second operand"),
    M("xadd_src_gets_sum", "bit/exchange", OPS + "arith.py",
      '    e.line(reg_wr(src.reg, "a"))',
      '    e.line(reg_wr(src.reg, "r"))',
      "xadd leaves the sum, not the old destination, in the source register"),
    M("cmpxchg_no_acc_load", "bit/exchange", OPS + "arith.py",
      """    e.line(f"if (c->zf) {{ {write(reg_rd(src.reg))} }} else {{ {reg_wr(acc, 'd')} }}")""",
      """    e.line(f"if (c->zf) {{ {write(reg_rd(src.reg))} }}")""",
      "cmpxchg does not load the accumulator when the comparison fails"),
    # ---- conditions ----
    M("jcc_ja_as_jae", "condition", OPS + "control.py",
      '    op("j" + _name)(_jcc(_name))',
      '    op("j" + _name)(_jcc("ae" if _name == "a" else _name))',
      "ja translated as jae"),
    M("setcc_a_as_ae", "condition", OPS + "logic.py",
      '    op("set" + _name)(_setcc(_name))',
      '    op("set" + _name)(_setcc("ae" if _name == "a" else _name))',
      "seta translated as setae"),
    M("cmov_l_as_le", "condition", OPS + "move.py",
      '    op("cmov" + _name)(_cmov(_name))',
      '    op("cmov" + _name)(_cmov("le" if _name == "l" else _name))',
      "cmovl translated as cmovle"),
    M("cc_l_ignores_of", "condition", RT_H,
      "#define LIFT_CC_L (c->sf != c->of)",
      "#define LIFT_CC_L (c->sf)",
      "condition L (jl, setl, cmovl) tests SF alone", ("re", r"LIFT_CC_L\b")),
    M("cc_be_ignores_zf", "condition", RT_H,
      "#define LIFT_CC_BE (c->cf | c->zf)",
      "#define LIFT_CC_BE (c->cf)",
      "condition BE (jbe, setbe, cmovbe) tests CF alone", ("re", r"LIFT_CC_BE\b")),
    M("cmov_reads_when_taken", "condition", OPS + "move.py",
      """        e.decl(f"uint32_t v = {rd(i, src)};")\n        e.line(f"if ({cc_expr(name)}) {reg_wr(dst.reg, 'v')}")""",
      """        e.line(f"if ({cc_expr(name)}) {reg_wr(dst.reg, rd(i, src))}")""",
      "cmovcc reads a memory source only when the move happens (no fault otherwise)",
      ("re", r"if \(LIFT_CC_\w+\) [^;]*lift_r(8|16|32)\(")),
    # ---- string instructions ----
    M("movs_ignores_df", "string", RT_C,
      "void lift_movs(lift_ctx *c, uint32_t size, uint32_t rep, uint32_t seg_base) {\n"
      "    uint32_t delta = c->df ? 0u - size : size;",
      "void lift_movs(lift_ctx *c, uint32_t size, uint32_t rep, uint32_t seg_base) {\n"
      "    uint32_t delta = size;",
      "movs always moves upward, whatever DF says", ("re", r"lift_movs\(")),
    M("rep_movs_zero_count_runs", "string", RT_C,
      "    if (rep != LIFT_REP_NONE && c->r[LM_ECX] == 0u) {\n        return;\n    }\n    for (;;) {\n"
      "        uint32_t v = rd_n(c, seg_base + c->r[LM_ESI], size);\n        wr_n(c, c->r[LM_EDI], v, size);",
      "    for (;;) {\n"
      "        uint32_t v = rd_n(c, seg_base + c->r[LM_ESI], size);\n        wr_n(c, c->r[LM_EDI], v, size);",
      "rep movs tests ecx only after the first iteration", ("re", r"lift_movs\(c, \du, LIFT_REP_E")),
    M("movs_fault_esi_advanced", "string", RT_C,
      "        wr_n(c, c->r[LM_EDI], v, size);\n        c->r[LM_ESI] += delta;\n        c->r[LM_EDI] += delta;",
      "        c->r[LM_ESI] += delta;\n        wr_n(c, c->r[LM_EDI], v, size);\n        c->r[LM_EDI] += delta;",
      "movs advances esi before the store, so a faulting store leaves esi changed", ("re", r"lift_movs\(")),
    M("string_opsize16_ignored", "string", OPS + "string.py",
      "    size = 1 if opcode % 2 == 0 else (2 if i.opsize16 else 4)",
      "    size = 1 if opcode % 2 == 0 else 4",
      "movsw/stosw (66 prefix) translated as the dword form"),
    M("rep_iteration_not_a_step", "string", RT_C,
      "        lift_step_limit(c, c->eip);\n    }\n    c->steps++;\n}",
      "        lift_step_limit(c, c->eip);\n    }\n}",
      "a rep instruction counts one step whatever its count (step mode)",
      ("re", r"lift_(movs|stos|lods|scas|cmps)\(c, \du, LIFT_REP_(E|NE)")),
    M("cld_noop", "string", OPS + "misc.py",
      'def cld(e, i):\n    e.line("c->df = 0u;")',
      "def cld(e, i):\n    pass",
      "cld does not clear DF"),
    # ---- x87 and SSE thunks ----
    M("comiss_flags_not_written", "x87/SSE thunk", OPS + "thunks.py",
      '    "comiss", "comisd", "ucomiss", "ucomisd", "ptest",',
      '    "comisd", "ucomiss", "ucomisd", "ptest",',
      "comiss thunk does not write the flags back"),
    M("fcompi_flags_not_written", "x87/SSE thunk", OPS + "thunks.py",
      "(first in (0xDB, 0xDF) and 0xE8 <= modrm <= 0xF7)",
      "(first == 0xDB and 0xE8 <= modrm <= 0xF7)",
      "fcomip/fucomip thunks do not write the flags back"),
    M("simd_gpr_result_not_stored", "x87/SSE thunk", OPS + "thunks.py",
      "    code += insn\n    for g in gprs:\n        code += b\"\\x41\\x89\" + _r9(g, OFF_R + 4 * g)"
      "                   # mov [r9+4g], r32\n    if flags:\n",
      "    code += insn\n    for g in ():\n        code += b\"\\x41\\x89\" + _r9(g, OFF_R + 4 * g)"
      "                   # mov [r9+4g], r32\n    if flags:\n",
      "SIMD thunk does not store a general-register result (cvttss2si, movd r32, pextrw, ...)"),
    M("sse_align_after_page_check", "x87/SSE thunk", RT_C,
      "    if ((addr & 15u) != 0u) {\n        lift_fault_gp(c);\n    }\n    return lift_mptr(c, addr, len);",
      "    uint8_t *p = lift_mptr(c, addr, len);\n    if ((addr & 15u) != 0u) {\n        lift_fault_gp(c);\n    }\n"
      "    return p;",
      "aligned SSE operand: the page check comes before the alignment check",
      ("re", r"lift_mptr_a16\(")),
    M("comisd_mem_size_16", "x87/SSE thunk", OPS + "thunks.py",
      'MEM_SIZE_FIX = {"comisd": 8}',
      "MEM_SIZE_FIX = {}",
      "comisd m64 treated as a 16-byte aligned operand"),
    M("fld_qword_probe_4", "x87/SSE thunk", OPS + "thunks.py",
      "    (0xDD, 0): 8, (0xDD, 1): 8,",
      "    (0xDD, 0): 4, (0xDD, 1): 8,",
      "fld qword probes four bytes of its eight-byte operand"),
    M("x87_store_not_committed", "x87/SSE thunk", OPS + "thunks.py",
      "    _x87_track(e, i, first, modrm, mem)\n    e.line(\"LIFT_MDONE();\")",
      "    _x87_track(e, i, first, modrm, mem)",
      "x87 memory operand that straddles a page is not written back"),
    M("xmm7_not_written_back", "x87/SSE thunk", OPS + "thunks.py",
      '    if xmm:\n        for n in range(8):\n            code += b"\\x41\\x0f\\x11" + _r9(n, OFF_XMM + 16 * n)',
      '    if xmm:\n        for n in range(7):\n            code += b"\\x41\\x0f\\x11" + _r9(n, OFF_XMM + 16 * n)',
      "context thunk does not store XMM7 back", ("fn", "xmm7_dst")),
    # ---- comparison ----
    M("compare_ignores_digest", "comparison", BV,
      "        return self.tkind, self.a, self.b, self.digest, self.steps",
      "        return self.tkind, self.a, self.b, self.steps",
      "trial comparison leaves the digest out", "all"),
    M("classify_excluded_as_matched", "comparison", BV,
      '    fast_matched = sum(1 for s in seeds if fast.get(s) == "match")',
      '    fast_matched = sum(1 for s in seeds if fast.get(s) != "mismatch")',
      "classify() counts every fast trial that is not a mismatch as matched", "all"),
    M("step_compare_ref_with_ref", "comparison", BV,
      "            step = {s: compare(ref_s.get((e, s, STEP)), lift_s.get((e, s, STEP))) for s in stepped}",
      "            step = {s: compare(ref_s.get((e, s, STEP)), ref_s.get((e, s, STEP))) for s in stepped}",
      "the step-mode re-run compares the reference with itself, so it clears every fast mismatch", "all"),
    M("fast_compare_ref_with_ref", "comparison", BV,
      "        fast = {e: {s: compare(ref.get((e, s, FAST)), lift.get((e, s, FAST))) for s in seeds[e]} for e in entries}",
      "        fast = {e: {s: compare(ref.get((e, s, FAST)), ref.get((e, s, FAST))) for s in seeds[e]} for e in entries}",
      "the fast comparison compares the reference with itself", "all"),
    M("step_budget_end_not_recognised", "comparison", BV,
      "                         and line.tkind == T_STEP}",
      "                         and line.tkind == T_STEP and False}",
      "a step trial that stops at its budget is taken for a complete one, so it can clear a fast mismatch", "all"),
)
BY_ID = {m.id: m for m in MUTANTS}

# What the audit found out about the mutants that no self-test noticed in the
# first pass (docs/lifted_tier.md, "Mutation audit"), and the case added for each.
# Shown in the report.
SURVIVOR_NOTES: dict[str, str] = {
    "push_esp_new_value": "no self-test pushed ESP; added core/push_esp_forms",
    "push_mem_esp_after_decrement": "no self-test pushed an ESP-relative operand; added core/push_esp_forms",
    "popfd_id_bit_fixed": "no self-test changed the ID flag; added core/flags_id_bit",
    "call_target_read_after_push": "no self-test called through a memory operand that is ESP-relative or unreadable; "
                                   "added core/call_esp_slot",
    "fallthrough_goto_missing": "every self-test function had one body range; added core/split_body and "
                                "core/split_body_taken",
    "cmov_l_as_le": "the random vectors met cmovl only in states where L and LE agree; added every condition code "
                    "under every combination of the flags it reads (1536 vectors)",
    "cmov_reads_when_taken": "needs a false condition and an unreadable source at once, which no trial of the driver "
                             "produced; added core/fault_cmov_not_taken",
    "movs_ignores_df": "no self-test ran movs with DF set, and DF is clear at every entry (three functions of the "
                       "image set it); added core/rep_movs_down and core/strings_down",
    "movs_fault_esi_advanced": "no self-test made the store of a movs fault; added core/rep_movs_store_fault",
    "cld_noop": "no self-test ran cld with DF set; added core/strings_down",
    "sse_align_after_page_check": "no self-test had an operand both misaligned and unmapped; added "
                                  "fp/sse_misaligned_unmapped",
    "fld_qword_probe_4": "no self-test loaded an x87 operand that starts on a valid page and ends on an invalid one, "
                         "and no trial of the driver did; added fp/x87_load_fault",
    "step_compare_ref_with_ref": "nothing ran verify_batch on a wrong translation, and a weaker comparison shows in a "
                                 "driver run only as fewer mismatches; added the canary stage of selftest_e2e.py",
    "fast_compare_ref_with_ref": "as step_compare_ref_with_ref; added the canary stage of selftest_e2e.py",
    "step_budget_end_not_recognised": "as step_compare_ref_with_ref; added canary/long",
}


# ---- which instructions carry a form ------------------------------------------------------


def _call_out(meta, cs) -> bool:
    """A call instruction whose target is outside the body (a call event followed by the stub)."""
    if cs.id != X.X86_INS_CALL:
        return False
    op = cs.operands[0]
    return op.type != X.X86_OP_IMM or not meta.fn.contains(op.imm & 0xFFFFFFFF)


def _form_call(meta, cs, text) -> bool:
    return _call_out(meta, cs)


def _form_call_pops(meta, cs, text) -> bool:
    return _call_out(meta, cs) and meta.calls[cs.address + cs.size][0] > 0


def _form_call_fp(meta, cs, text) -> bool:
    return _call_out(meta, cs) and bool(meta.calls[cs.address + cs.size][1])


def _form_xmm7_dst(meta, cs, text) -> bool:
    ops = cs.operands
    return bool(ops) and ops[0].type == X.X86_OP_REG and ops[0].reg == X.X86_REG_XMM7


def _form_jump_table(meta, cs, text) -> bool:
    """jmp [index * 4 + table]: the indirect jumps whose targets are in the body."""
    op = cs.operands[0] if cs.id == X.X86_INS_JMP else None
    return op is not None and op.type == X.X86_OP_MEM and op.mem.index != 0 and op.mem.scale == 4


FORM_FUNCS = {"call": _form_call, "call_pops": _form_call_pops, "call_fp": _form_call_fp,
              "xmm7_dst": _form_xmm7_dst, "jump_table": _form_jump_table}
THUNK_NAME = re.compile(r"\bl[xs]_\w+")
_scan_state: dict = {}


def _matcher(form):
    if form is None or form == "all":
        return lambda meta, cs, text: True
    kind, arg = form
    if kind == "re":
        pattern = re.compile(arg)
        return lambda meta, cs, text: pattern.search(text) is not None
    return FORM_FUNCS[arg]


def _function_lines(entry: int):
    """(meta, per-instruction statement text with the bytes of the thunks it names, crc of the job lines)."""
    meta = default_meta(entry)
    lifted = lift_function(meta)
    lines = [line.split(") ", 1)[1] for line in lifted.code.split("\n") if line.startswith("L_")]
    if len(lines) != len(meta.insns):
        raise AssertionError(f"{entry:x}: {len(lines)} instruction lines for {len(meta.insns)} instructions")
    texts = []
    for text in lines:
        names = THUNK_NAME.findall(text)
        if names:
            text += "|" + "|".join(f"{lifted.thunks[n][0].hex()}:{lifted.thunks[n][1]}" for n in names if n in lifted.thunks)
        texts.append(text)
    return meta, texts, zlib.crc32("\n".join(job_lines(meta, [])).encode())


def _scan_base(entry: int):
    """Unmutated tools: line hashes, and the instructions matching each static form, as bit masks."""
    meta, texts, job = _function_lines(entry)
    crcs = b"".join(zlib.crc32(t.encode()).to_bytes(4, "little") for t in texts)
    masks = {}
    for mid, match in _scan_state["static"].items():
        mask = 0
        for k, (cs, text) in enumerate(zip(meta.insns, texts)):
            if match(meta, cs, text):
                mask |= 1 << k
        if mask:
            masks[mid] = mask
    return entry, crcs, job, masks


def _scan_init_base() -> None:
    _scan_state["static"] = {m.id: _matcher(m.form) for m in MUTANTS if not m.lifter and m.form != "all"}


def _scan_diff(entry: int):
    """Mutated lifter: the instructions whose statements differ from the unmutated lifter's."""
    meta, texts, job = _function_lines(entry)
    base = _scan_state["crc"][entry]
    match = _scan_state["match"]
    mask = 0
    for k, (cs, text) in enumerate(zip(meta.insns, texts)):
        if zlib.crc32(text.encode()).to_bytes(4, "little") != base[4 * k:4 * k + 4] and match(meta, cs, text):
            mask |= 1 << k
    return entry, mask, job != _scan_state["job"][entry]


def _scan_init_diff(mutant_id: str) -> None:
    with open(FORMS_CRC, "rb") as fh:
        data = pickle.load(fh)
    _scan_state["crc"], _scan_state["job"] = data["crc"], data["job"]
    _scan_state["match"] = _matcher(BY_ID[mutant_id].form)


def cmd_forms_base(args) -> int:
    entries = [f.addr for f in load_functions()]
    crc, job, static = {}, {}, collections.defaultdict(dict)
    with Pool(args.jobs, initializer=_scan_init_base) as pool:
        for entry, crcs, jobcrc, masks in pool.imap_unordered(_scan_base, entries, chunksize=64):
            crc[entry], job[entry] = crcs, jobcrc
            for mid, mask in masks.items():
                static[mid][entry] = mask
    WORK.mkdir(parents=True, exist_ok=True)
    with open(FORMS_CRC, "wb") as fh:
        pickle.dump({"crc": crc, "job": job}, fh)
    with open(FORMS_BASE, "wb") as fh:
        pickle.dump({"static": dict(static), "n_insn": {e: len(v) // 4 for e, v in crc.items()},
                     "forms": static_form_specs(), "tool_hash": bv.tool_hash(driver.image_sha256())}, fh)
    print(f"form index: {len(crc)} functions, {sum(len(v) for v in crc.values()) // 4} instructions")
    return 0


def cmd_forms_diff(args) -> int:
    entries = [f.addr for f in load_functions()]
    masks, job_changed = {}, []
    with Pool(args.jobs, initializer=_scan_init_diff, initargs=(args.mutant,)) as pool:
        for entry, mask, changed in pool.imap_unordered(_scan_diff, entries, chunksize=64):
            if mask:
                masks[entry] = mask
            if changed:
                job_changed.append(entry)
    with open(args.out, "wb") as fh:
        pickle.dump({"masks": masks, "job_changed": sorted(job_changed)}, fh)
    return 0


def static_form_specs() -> dict:
    return {m.id: repr(m.form) for m in MUTANTS if not m.lifter and m.form != "all"}


# ---- applying and restoring ------------------------------------------------------------------


def tool_paths() -> list[str]:
    return sorted(bv.source_hashes())


def git_clean() -> bool:
    return subprocess.run(["git", "diff", "--quiet", "HEAD", "--", *tool_paths()], cwd=ROOT).returncode == 0


def purge_build_caches() -> None:
    """Nothing built from a mutated source may outlive it."""
    for cache in (ROOT / "scripts" / "lift").rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    for folder in (RUNTIME_OBJ_DIR, GENERATED / "selftest" / "flagtest"):
        if folder.exists():
            for path in folder.iterdir():
                if path.suffix in (".obj", ".exe", ".pdb"):
                    path.unlink(missing_ok=True)


def restore() -> bool:
    """Puts back the file a journal names. Returns True when there was one."""
    if not JOURNAL.exists():
        return False
    name = json.loads(JOURNAL.read_text(encoding="ascii"))["file"]
    (ROOT / name).write_bytes(BACKUP.read_bytes())
    JOURNAL.unlink()
    BACKUP.unlink()
    purge_build_caches()
    return True


class Applied:
    """Context manager: the mutant is in the tree inside the block and gone after it, whatever happens."""

    def __init__(self, mutant: Mutant) -> None:
        self.mutant = mutant

    def __enter__(self):
        m = self.mutant
        path = ROOT / m.file
        original = path.read_bytes()
        text = original.decode("utf-8")
        if text.count(m.old) != 1 or m.old == m.new:
            raise ValueError(f"{m.id}: the old text occurs {text.count(m.old)} times in {m.file}")
        WORK.mkdir(parents=True, exist_ok=True)
        BACKUP.write_bytes(original)
        JOURNAL.write_text(json.dumps({"file": m.file, "mutant": m.id}) + "\n", encoding="ascii", newline="\n")
        path.write_bytes(text.replace(m.old, m.new).encode("utf-8"))
        purge_build_caches()
        return self

    def __exit__(self, *exc) -> None:
        restore()
        if not git_clean():
            raise SystemExit(f"{self.mutant.id}: tool sources differ from HEAD after the restore")


# ---- running the layers ----------------------------------------------------------------------


def run_cmd(cmd: list, timeout: float) -> tuple[int | None, str, float]:
    """(exit status or None after a timeout, output, seconds). A timed-out process tree is killed."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    t0 = time.perf_counter()
    proc = subprocess.Popen([str(c) for c in cmd], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    try:
        out, _ = proc.communicate(timeout=timeout)
        status = proc.returncode
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        out, _ = proc.communicate()
        status = None
    return status, out, time.perf_counter() - t0


def py(*args) -> list:
    return [sys.executable, *args]


def failing_lines(out: str, limit: int = 4) -> list[str]:
    lines = [line.strip()[:300] for line in out.splitlines() if re.match(r"\s*(FAIL|ERROR)\b", line)]
    return lines[:limit]


def layer_unittest(pattern: str) -> dict:
    status, out, seconds = run_cmd(py("-m", "unittest", "discover", "-s", "scripts", "-p", pattern, "-t", "scripts"), 300)
    return {"detected": status != 0, "detail": failing_lines(out), "seconds": round(seconds, 1)}


STAGE_LINE = re.compile(r"^\[(\w+)(?: [\d.]+s)?\] (ok|\d+ FAILED)", re.M)


def layer_selftest(script: str, extra: list, stages: tuple, timeout: float) -> dict:
    status, out, seconds = run_cmd(py(f"scripts/lift/{script}", *extra), timeout)
    seen = {name: verdict == "ok" for name, verdict in STAGE_LINE.findall(out)}
    # "no result": the run ended before the stage, or this version of the script has no such stage.
    result = {name: ("ok" if seen[name] else "FAILED") if name in seen else "no result" for name in stages}
    detected = status != 0 or any(v == "FAILED" for v in result.values())
    tail = [] if status == 0 else [line[:300] for line in out.strip().splitlines()[-3:]]
    return {"detected": detected, "stages": result, "detail": failing_lines(out) or tail, "seconds": round(seconds, 1),
            "exit": status}


def compiles(mutant: Mutant) -> str:
    """Empty when the mutated source builds, otherwise the error."""
    if mutant.file.endswith(".py"):
        status, out, _ = run_cmd(py("-m", "py_compile", mutant.file), 120)
    else:
        code = ("import sys; sys.path.insert(0, 'scripts/lift'); import toolchain, build_batch; "
                "toolchain.build_runtime_objs(build_batch.RUNTIME_OBJ_DIR); "
                "toolchain.build_runtime_objs(build_batch.RUNTIME_OBJ_DIR.parent / 'selftest' / 'flagtest', "
                "('lift_rt.c', 'lift_flagtest.c'))")
        status, out, _ = run_cmd(py("-c", code), 600)
    return "" if status == 0 else out[-1500:]


def sample_sets() -> tuple[list[int], set[int]]:
    """(the sampled entries, the ones the stride picked)."""
    blank = dict(all=False, index=None, addr=None, list=None, entries=None, smallest=None, stride=None)
    stride = set(driver.select(argparse.Namespace(**{**blank, "stride": 3000})))
    small = set(driver.select(argparse.Namespace(**{**blank, "smallest": 4000})))
    return sorted(stride | small), stride


def rows_for(tools: str) -> dict[int, dict]:
    return driver.rows_by_address(driver.current_results(tools, PARAMS, driver.RETRY_SEEDS))


def batch_errors(tools: str) -> list[str]:
    out = []
    for path in driver.BATCHES.glob(f"*/{bv.RESULT_NAME}"):
        try:
            result = json.loads(path.read_text(encoding="ascii"))
        except (OSError, ValueError):
            continue
        if result.get("tool_hash") == tools and result.get("error"):
            out.append(f"{result.get('name')}: {result['error'][:300]}")
    return out


_coverage_cache: dict[str, dict[int, int]] = {}


def baseline_coverage(base_tools: str) -> dict[int, int]:
    """entry -> instructions reached by matching trials of the unmutated tools, as a bit mask."""
    out: dict[int, int] = collections.defaultdict(int)
    for result in driver.current_results(base_tools, PARAMS, driver.RETRY_SEEDS):
        folder = Path(result["dir"])
        if result["dir"] not in _coverage_cache:
            per: dict[int, int] = collections.defaultdict(int)
            for tag in ("fast", "step"):
                ref_path, lift_path = folder / f"ref_{tag}.out", folder / f"lift_{tag}.out"
                if not (ref_path.exists() and lift_path.exists()):
                    continue
                ref, lift = bv.read_results(ref_path), bv.read_results(lift_path)
                cov = bv.read_coverage(folder / f"lift_{tag}.cov")
                for key, line in ref.items():
                    if bv.compare(line, lift.get(key)) == "match":
                        per[key[0]] |= cov.get(key, 0)
            _coverage_cache[result["dir"]] = dict(per)
        for entry, bitmap in _coverage_cache[result["dir"]].items():
            out[entry] |= bitmap
    return out


def run_driver(selection: list, timeout: float) -> dict:
    status, out, seconds = run_cmd(py("scripts/lift/driver.py", "run", *selection, "--workers", WORKERS), timeout)
    tail = [line[:300] for line in out.strip().splitlines()[-4:]]
    return {"exit": status, "timed_out": status is None, "seconds": round(seconds, 1),
            "tail": tail if status != 0 else []}


def set_stats(entries, base_rows: dict, rows: dict, masks, coverage: dict, n_insn: dict) -> dict:
    """Counts over one set of functions. masks is None when every instruction carries the form."""
    out = collections.Counter()
    other = collections.Counter()
    examples = []
    lift_excluded = collections.Counter()
    base_excluded = collections.Counter()
    for entry in entries:
        base, row = base_rows.get(entry), rows.get(entry)
        mask = ((1 << n_insn.get(entry, 0)) - 1) if masks is None else masks.get(entry, 0)
        contains, executed = mask != 0, (mask & coverage.get(entry, 0)) != 0
        out["functions"] += 1
        out["contain"] += contains
        out["executed"] += executed
        if base is None or base["status"] != "verified":
            out["baseline_not_verified"] += 1
            continue
        out["contain_verified"] += contains
        out["executed_verified"] += executed
        for reason, n in base["excluded_fast"].items():
            base_excluded[reason] += n
        if row is None:
            out["no_result"] += 1
            continue
        for reason, n in row["excluded_fast"].items():
            lift_excluded[reason] += n
        out["base_trials"] += base["trials"]
        out["trials"] += row["trials"]
        if row["status"] == "mismatch":
            out["mismatch"] += 1
            out["mismatch_contain"] += contains
            out["mismatch_executed"] += executed
            if len(examples) < 3:
                examples.append(f"{entry:08x}: {row['note'][:160]}")
        elif row["status"] != "verified":
            other[row["status"]] += 1
            out["other_contain"] += contains
        else:
            out["still_verified"] += 1
            out["verified_fewer_trials"] += row["trials"] < base["trials"]
            # Trials the lifted side gave up under the mutant and not without it: a wrong translation
            # that ends in a give-up is excluded, and the function keeps its status on the other trials.
            more = sum(max(0, n - base["excluded_fast"].get(reason, 0)) for reason, n in row["excluded_fast"].items()
                       if reason.startswith("lift_"))
            out["verified_more_given_up"] += more > 0
            out["verified_more_given_up_executed"] += more > 0 and executed
            out["given_up_trials_in_verified"] += more
    result = dict(out)
    result["other_status"] = dict(other)
    result["excluded_fast"] = dict(sorted(lift_excluded.items()))
    result["excluded_fast_baseline"] = dict(sorted(base_excluded.items()))
    result["examples"] = examples
    return result


def write_list(path: Path, entries) -> None:
    path.write_text("".join(f"{e:x}\n" for e in entries), encoding="ascii", newline="\n")


def audit_one(m: Mutant, ctx: dict, args) -> dict:
    t_start = time.perf_counter()
    layers = set(args.layers.split(","))
    sample, stride = ctx["sample"], ctx["stride"]
    rec = {"id": m.id, "family": m.family, "file": m.file, "what": m.what, "form": repr(m.form), "valid": True}
    masks: dict | None = None if m.form == "all" else ctx["static"].get(m.id, {})
    job_changed: list[int] = []
    targets: list[int] = []
    rows: dict = {}
    target_rows: dict = {}
    with Applied(m):
        rec["tool_hash"] = tools = bv.tool_hash(ctx["image_sha"])
        error = compiles(m)
        if error:
            rec.update(valid=False, error=error)
            return rec
        if m.lifter and layers & {"sample", "targeted"}:
            out = WORK / f"forms_{m.id}.pkl"
            status, text, seconds = run_cmd(py("scripts/lift/mutation_audit.py", "forms-diff", "--mutant", m.id,
                                               "--out", out), 900)
            if status != 0:
                rec.update(valid=False, error="form scan failed: " + text[-1500:])
                return rec
            with open(out, "rb") as fh:
                data = pickle.load(fh)
            masks, job_changed = data["masks"], data["job_changed"]
            out.unlink()
            # A change of the job description alone marks the whole function.
            for entry in job_changed:
                masks.setdefault(entry, (1 << ctx["n_insn"][entry]) - 1)
            rec["form_scan_seconds"] = round(seconds, 1)
        if "unit" in layers:
            rec["unit"] = layer_unittest("test_lift_driver.py")
            rec["gate"] = layer_unittest("test_lift_ledger.py")
        if "lift" in layers:
            rec["lift"] = layer_selftest("selftest_lift.py", ["--no-real"], ("flags", "vectors", "synthetic"), 1200)
        if "e2e" in layers:
            rec["e2e"] = layer_selftest("selftest_e2e.py", [], ("events", "core", "fp", "kinds", "canary"), 900)
        quiet = not any(rec.get(k, {}).get("detected") for k in ("lift", "e2e"))
        if "real" in layers and (quiet or args.real_always):
            real = layer_selftest("selftest_lift.py", ["--only", "real"], ("real",), 1800)
            rec["real"] = {k: real[k] for k in ("detected", "detail", "seconds")}
        if "sample" in layers:
            scope = sample
            if args.narrow and m.lifter:
                # Functions whose generated C, thunks and job description are unchanged have the
                # same inputs on both sides as in the unmutated run; only the others are run.
                scope = [e for e in sample if e in masks]
            rec["sample_scope"] = "changed functions only" if scope is not sample else "full"
            if scope is sample:
                rec["sample_run"] = run_driver(SAMPLE_ARGS, args.driver_timeout)
            elif scope:
                listing = WORK / "scope.txt"
                write_list(listing, scope)
                rec["sample_run"] = run_driver(["--list", listing], args.driver_timeout)
            else:
                rec["sample_run"] = {"exit": 0, "timed_out": False, "seconds": 0.0, "tail": [], "skipped": True}
            rows = rows_for(tools)
            if scope is not sample:
                rows = {**{e: ctx["base_rows"][e] for e in sample if e in ctx["base_rows"]}, **rows}
            rec["sample_errors"] = batch_errors(tools)[:5]
        if "targeted" in layers and masks is not None:
            in_sample = sum(1 for e in sample if masks.get(e))
            pool = sorted(e for e, mask in masks.items() if mask)
            if in_sample < TARGET_BELOW and len(pool) > in_sample:
                n = min(TARGET_MAX, len(pool))
                targets = sorted({pool[k * len(pool) // n] for k in range(n)})
                listing = WORK / f"targets_{m.id}.txt"
                write_list(listing, targets)
                rec["targeted_run"] = run_driver(["--list", listing], args.driver_timeout)
                target_rows = rows_for(tools)
                rec["targeted_errors"] = batch_errors(tools)[:5]
    # The mutant is gone again (Applied checked "git diff" on the way out; the record says so too).
    rec["sources_restored"] = git_clean()
    # A targeted run needs the same functions on the unmutated tools.
    if targets:
        listing = WORK / f"targets_{m.id}.txt"
        base_run = run_driver(["--list", listing], args.driver_timeout)
        if base_run["exit"] != 0:
            rec["targeted_baseline_run"] = base_run
        ctx["base_rows"] = rows_for(ctx["base_tools"])
    coverage = baseline_coverage(ctx["base_tools"])
    n_insn = ctx["n_insn"]
    if not layers & {"sample", "targeted"}:
        pass
    elif masks is not None:
        rec["image"] = {"functions": sum(1 for v in masks.values() if v),
                        "instructions": sum(v.bit_count() for v in masks.values()),
                        "job_description_changed": len(job_changed)}
    else:
        rec["image"] = {"functions": len(n_insn), "instructions": sum(n_insn.values()), "job_description_changed": 0}
    if "sample" in layers:
        rec["sample"] = set_stats(sample, ctx["base_rows"], rows, masks, coverage, n_insn)
        rec["sample_stride"] = set_stats(sorted(stride), ctx["base_rows"], rows, masks, coverage, n_insn)
    if targets:
        rec["targeted"] = set_stats(targets, ctx["base_rows"], target_rows, masks, coverage, n_insn)
    if layers & {"sample", "targeted"}:
        run_cmd(py("scripts/lift/driver.py", "clean"), 600)
    rec["seconds"] = round(time.perf_counter() - t_start, 1)
    return rec


def load_results(path: Path) -> dict:
    return json.loads(path.read_text(encoding="ascii")) if path.exists() else {}


def save_results(path: Path, results: dict) -> None:
    path.write_text(json.dumps(results, indent=1) + "\n", encoding="ascii", newline="\n")


def context(need_sample: bool = True) -> dict:
    """Everything `run` reads from the unmutated tools."""
    if not git_clean():
        raise SystemExit("tool sources differ from HEAD; a mutation audit starts from the committed tools")
    image_sha = driver.image_sha256()
    base_tools = bv.tool_hash(image_sha)
    with open(FORMS_BASE, "rb") as fh:
        forms = pickle.load(fh)
    if forms["tool_hash"] != base_tools or forms["forms"] != static_form_specs():
        raise SystemExit("the form index is stale; run: python scripts/lift/mutation_audit.py baseline")
    sample, stride = sample_sets()
    base_rows = rows_for(base_tools)
    missing = [e for e in sample if e not in base_rows]
    if need_sample and missing:
        raise SystemExit(f"{len(missing)} sampled functions have no result on the unmutated tools; run: "
                         "python scripts/lift/mutation_audit.py baseline")
    return {"image_sha": image_sha, "base_tools": base_tools, "static": forms["static"], "n_insn": forms["n_insn"],
            "sample": sample, "stride": stride, "base_rows": base_rows}


# ---- commands ----------------------------------------------------------------------------------


def cmd_list(args) -> int:
    bad = 0
    for m in MUTANTS:
        text = (ROOT / m.file).read_text(encoding="utf-8")
        n = text.count(m.old)
        bad += n != 1
        print(f"{'ok ' if n == 1 else f'{n}x!'} {m.id:30s} {m.family:14s} {m.file.rsplit('/', 1)[-1]:16s} {m.what}")
    counts = collections.Counter(m.family for m in MUTANTS)
    print(f"{len(MUTANTS)} mutants: " + ", ".join(f"{k} {v}" for k, v in counts.most_common()))
    return 1 if bad else 0


def cmd_baseline(args) -> int:
    if restore():
        print("restored a mutant left applied by an earlier run")
    if not git_clean():
        raise SystemExit("tool sources differ from HEAD")
    purge_build_caches()
    status, out, seconds = run_cmd(py("scripts/lift/driver.py", "run", *SAMPLE_ARGS, "--workers", WORKERS), 3600)
    print(out.strip().splitlines()[-12:] and "\n".join(out.strip().splitlines()[-12:]))
    if status != 0:
        return 1
    status, out, seconds = run_cmd(py("scripts/lift/mutation_audit.py", "forms-base"), 1800)
    print(out.strip())
    if status != 0:
        return 1
    # What the unmutated run leaves out of its claim: trials the lifted side gave up.
    sample, stride = sample_sets()
    rows = rows_for(bv.tool_hash(driver.image_sha256()))
    given_up = collections.Counter()
    trials = collections.Counter()
    for entry in sample:
        row = rows.get(entry)
        if row is None or row["status"] != "verified":
            continue
        given_up["verified"] += 1
        reasons = [r for r in row["excluded_fast"] if r.startswith("lift_")]
        given_up["verified with trials the lifted side gave up"] += bool(reasons)
        for reason in reasons:
            given_up["verified with " + reason] += 1
            trials[reason] += row["excluded_fast"][reason]
    summary = {"sample_functions": len(sample), "stride_functions": len(stride), "functions": dict(given_up),
               "fast_trials_given_up": dict(trials)}
    (WORK / "baseline.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="ascii", newline="\n")
    print(json.dumps(summary))
    return 0


def cmd_run(args) -> int:
    if restore():
        print("restored a mutant left applied by an earlier run")
    ctx = context()
    path = WORK / args.results
    results = load_results(path)
    todo = [BY_ID[i] for i in args.only] if args.only else list(MUTANTS)
    for n, m in enumerate(todo, 1):
        if m.id in results and not args.force:
            continue
        print(f"[{n}/{len(todo)}] {m.id}: {m.what}", flush=True)
        rec = audit_one(m, ctx, args)
        results = load_results(path)
        results[m.id] = rec
        save_results(path, results)
        print("    " + one_line(rec), flush=True)
    return 0


def killers(rec: dict) -> list[str]:
    out = []
    if rec.get("unit", {}).get("detected"):
        out.append("unit")
    for layer in ("lift", "e2e"):
        part = rec.get(layer, {})
        failed = [stage for stage, verdict in part.get("stages", {}).items() if verdict == "FAILED"]
        out += [stage if layer == "lift" else f"e2e:{stage}" for stage in failed]
        if part.get("detected") and not failed:
            out.append(f"{layer} (did not finish)")
    if rec.get("real", {}).get("detected"):
        out.append("real")
    return out


def driver_cell(stats: dict | None) -> str:
    if not stats:
        return "-"
    found = found_with_form(stats)
    cell = f"{found} / {stats.get('contain_verified', 0)} ({stats.get('executed_verified', 0)})"
    if stats.get("other_contain"):
        cell += f", {stats['other_contain']} of them " + "/".join(sorted(stats.get("other_status", {})))
    if left_verified(stats) > found:
        cell += f" +{left_verified(stats) - found} without the form"
    if stats.get("no_result"):
        cell += f" +{stats['no_result']} no result"
    return cell


def one_line(rec: dict) -> str:
    if not rec.get("valid", True):
        return "INVALID: " + rec.get("error", "")[-200:].replace("\n", " ")
    return (f"killed by [{', '.join(killers(rec)) or 'no self-test'}]; sample {driver_cell(rec.get('sample'))}; "
            f"targeted {driver_cell(rec.get('targeted'))}; image {rec.get('image', {}).get('functions', '?')} functions; "
            f"{rec.get('seconds', 0)} s")


def found_with_form(stats: dict | None) -> int:
    """Functions that contain the mutated form and that a driver run no longer calls verified."""
    return (stats.get("mismatch_contain", 0) + stats.get("other_contain", 0)) if stats else 0


def left_verified(stats: dict | None) -> int:
    """Functions a driver run no longer calls verified."""
    return (stats.get("mismatch", 0) + sum(stats.get("other_status", {}).values())) if stats else 0


def verdict(m: Mutant, rec: dict, again: dict | None) -> str:
    tests = killers(rec)
    driver_sees = found_with_form(rec.get("sample")) + found_with_form(rec.get("targeted")) > 0
    if tests and driver_sees:
        text = "killed: self-tests and driver"
    elif tests:
        text = "killed: self-tests only"
    elif driver_sees:
        text = "killed: driver only"
    else:
        text = "SURVIVED"
    if not tests and again is not None:
        text += "; now killed by " + ", ".join(killers(again)) if killers(again) else "; still no self-test"
    return text


def ratio(a: int, b: int) -> str:
    return f"{a} / {b} = {100.0 * a / b:.1f}%" if b else f"{a} / {b}"


def detection_summary(results: dict, key: str) -> dict:
    """The driver's sensitivity over the mutants that change a translation: per-mutant and pooled."""
    per = []
    pooled = collections.Counter()
    for m in MUTANTS:
        stats = results.get(m.id, {}).get(key)
        if m.form == "all" or not stats or not stats.get("contain_verified"):
            continue
        contain, executed = stats["contain_verified"], stats.get("executed_verified", 0)
        found = stats.get("mismatch_contain", 0) + stats.get("other_contain", 0)
        found_executed = stats.get("mismatch_executed", 0)
        per.append((m.id, contain, executed, found))
        pooled.update(mutants=1, contain=contain, executed=executed, found=found, found_executed=found_executed,
                      mutants_found=found > 0)
    fractions = sorted(found / contain for _, contain, _, found in per)
    middle = len(fractions) // 2
    median = (fractions[middle] if len(fractions) % 2 else (fractions[middle - 1] + fractions[middle]) / 2) if fractions \
        else 0.0
    return {"per_mutant": per, "pooled": dict(pooled), "median_fraction": median,
            "mean_fraction": sum(fractions) / len(fractions) if fractions else 0.0}


def cmd_report(args) -> int:
    results = load_results(WORK / args.results)
    after = load_results(WORK / args.after) if args.after else {}
    lines = ["| mutant | family | self-tests that fail | with the added cases | sample: left verified / contain "
             "(execute) | stride part | targeted | image functions | verdict |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    tally = collections.Counter()
    for m in MUTANTS:
        rec = results.get(m.id)
        if rec is None:
            continue
        if not rec.get("valid", True):
            lines.append(f"| {m.id} | {m.family} | INVALID | | | | | | |")
            continue
        again = after.get(m.id)
        text = verdict(m, rec, again)
        tally[text.split(";")[0].split(" (")[0]] += 1
        tally["mutants"] += 1
        tally["self-tests before"] += bool(killers(rec))
        tally["self-tests after"] += bool(killers(again) if again else killers(rec))
        for layer in killers(rec):
            tally["stage " + layer] += 1
        lines.append(f"| {m.id} | {m.family} | {', '.join(killers(rec)) or 'none'} | "
                     f"{(', '.join(killers(again)) or 'none') if again else ''} | {driver_cell(rec.get('sample'))} | "
                     f"{driver_cell(rec.get('sample_stride'))} | {driver_cell(rec.get('targeted'))} | "
                     f"{rec.get('image', {}).get('functions', '')} | {text} |")
    families: dict = collections.defaultdict(collections.Counter)
    for m in MUTANTS:
        rec = results.get(m.id)
        if rec is None or not rec.get("valid", True):
            continue
        again, f = after.get(m.id), families[m.family]
        sample, targeted = rec.get("sample") or {}, rec.get("targeted") or {}
        f["mutants"] += 1
        f["tests"] += bool(killers(rec))
        f["tests_after"] += bool(killers(again) if again else killers(rec))
        f["driver"] += found_with_form(sample) + found_with_form(targeted) > 0
        if m.form != "all":
            f["contain"] += sample.get("contain_verified", 0)
            f["found"] += found_with_form(sample)
    table = ["| family | mutants | fail a self-test | with the added cases | noticed by a driver run | sample functions "
             "with the form that leave verified |", "| --- | --- | --- | --- | --- | --- |"]
    for family, f in families.items():
        table.append(f"| {family} | {f['mutants']} | {f['tests']} | {f['tests_after']} | {f['driver']} | "
                     f"{ratio(f['found'], f['contain']) if f['contain'] else '-'} |")
    total = collections.Counter()
    for f in families.values():
        total.update(f)
    table.append(f"| all | {total['mutants']} | {total['tests']} | {total['tests_after']} | {total['driver']} | "
                 f"{ratio(total['found'], total['contain'])} |")
    notes = [f"- {m.id}: {SURVIVOR_NOTES[m.id]}" for m in MUTANTS if m.id in SURVIVOR_NOTES and m.id in results]
    out = ["\n".join(lines), "", "\n".join(table), "", "mutants no self-test noticed in the first pass:", *notes, "",
           "counts: " + ", ".join(f"{k} {v}" for k, v in sorted(tally.items())), ""]
    summary = {"counts": dict(tally), "families": {k: dict(v) for k, v in families.items()}}
    for key, label in (("sample", "whole sample"), ("sample_stride", "stride part of the sample"),
                       ("targeted", "targeted runs")):
        s = detection_summary(results, key)
        p = s["pooled"]
        if not p:
            continue
        summary[key] = {k: v for k, v in s.items() if k != "per_mutant"}
        out.append(f"{label}: {p['mutants']} mutants with the form in a verified function, {p['mutants_found']} of them "
                   f"noticed by at least one function")
        out.append(f"  functions that contain the form and leave verified: {ratio(p['found'], p['contain'])} pooled, "
                   f"median over mutants {100.0 * s['median_fraction']:.1f}%, mean {100.0 * s['mean_fraction']:.1f}%")
        out.append(f"  functions in which a matching trial executes the form: {ratio(p['executed'], p['contain'])}; "
                   f"of those, mismatching: {ratio(p['found_executed'], p['executed'])}")
    text = "\n".join(out) + "\n"
    (WORK / "matrix.md").write_text(text, encoding="ascii", newline="\n")
    (WORK / "summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="ascii", newline="\n")
    print(text)
    return 0


# ---- flags across function boundaries ------------------------------------------------------------

STATUS = ("OF", "SF", "ZF", "PF", "CF", "AF")
FLAG_TEST = {f: getattr(X, f"X86_EFLAGS_TEST_{f}") for f in STATUS}
FLAG_WRITE = {f: sum(getattr(X, f"X86_EFLAGS_{k}_{f}", 0) for k in ("MODIFY", "SET", "RESET", "UNDEFINED"))
              for f in STATUS}
STRAIGHT_LINE = 24  # instructions followed from an entry or a return address


def _flag_use(cs) -> tuple[set, set]:
    reads = {f for f in STATUS if cs.eflags & FLAG_TEST[f]}
    writes = {f for f in STATUS if cs.eflags & FLAG_WRITE[f]}
    if cs.mnemonic in ("pushfd", "pushf"):
        reads = set(STATUS)
    elif cs.mnemonic == "lahf":
        reads = set(STATUS) - {"OF"}
    elif cs.mnemonic in ("popfd", "popf"):
        writes = set(STATUS)
    elif cs.mnemonic == "sahf":
        writes = set(STATUS) - {"OF"}
    return reads, writes


def _flags_read_first(insns, k: int) -> set:
    """Status flags read from instruction k on before anything writes them, on the straight-line path."""
    unwritten, live = set(STATUS), set()
    for cs in insns[k:k + STRAIGHT_LINE]:
        reads, writes = _flag_use(cs)
        live |= reads & unwritten
        unwritten -= writes
        if not unwritten or cs.id in (X.X86_INS_CALL, X.X86_INS_RET, X.X86_INS_JMP) or cs.group(X.X86_GRP_JUMP):
            break
    return live


def _boundary_flags(k: int):
    index = function_index()
    at_entry, after_return = {}, collections.defaultdict(lambda: [0, set()])
    entered = collections.defaultdict(set)  # function -> (site, function the site is in) of direct calls and jumps
    sites = 0
    for fn in load_functions()[k::8]:
        insns, _ = decode(fn)
        by_addr = {cs.address: n for n, cs in enumerate(insns)}
        if fn.addr in by_addr and (live := _flags_read_first(insns, by_addr[fn.addr])):
            at_entry[fn.addr] = sorted(live)
        for cs in insns:
            is_call = cs.id == X.X86_INS_CALL
            if not is_call and not cs.group(X.X86_GRP_JUMP):
                continue
            op = cs.operands[0]
            target = op.imm & 0xFFFFFFFF if op.type == X.X86_OP_IMM else None
            if target not in index or (not is_call and fn.contains(target)):
                continue
            entered[target].add((cs.address, fn.addr))
            if not is_call:
                continue
            sites += 1
            nxt = by_addr.get(cs.address + cs.size)
            if nxt is not None and (live := _flags_read_first(insns, nxt)):
                rec = after_return[target]
                rec[0] += 1
                rec[1] |= live
    return at_entry, {a: (n, sorted(flags)) for a, (n, flags) in after_return.items()}, sites, dict(entered)


def cmd_boundary_flags(args) -> int:
    """Where arithmetic flags cross a function boundary: the state the digest does not carry."""
    at_entry, after_return, sites = {}, {}, 0
    entered = collections.defaultdict(set)
    with Pool(8) as pool:
        for a, b, n, into in pool.map(_boundary_flags, range(8)):
            at_entry.update(a)
            sites += n
            for callee, (count, flags) in b.items():
                old = after_return.get(callee, (0, []))
                after_return[callee] = (old[0] + count, sorted(set(old[1]) | set(flags)))
            for target, where in into.items():
                entered[target] |= where
    into_readers = set().union(*(entered[a] for a in at_entry)) if at_entry else set()
    out = {"functions": len(load_functions()), "direct_call_sites": sites,
           "functions_reading_a_status_flag_before_writing_it": len(at_entry),
           "direct_calls_and_jumps_into_those_functions": len(into_readers),
           "functions_holding_such_a_call_or_jump": len({fn for _, fn in into_readers}),
           "callees_with_a_status_flag_read_after_their_return": len(after_return),
           "call_sites_reading_a_status_flag_after_the_return": sum(n for n, _ in after_return.values()),
           "at_entry": {f"{a:08x}": {"flags": v, "entered_from": len(entered[a])} for a, v in sorted(at_entry.items())},
           "after_return": {f"{a:08x}": {"sites": n, "flags": v} for a, (n, v) in sorted(after_return.items())}}
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "boundary_flags.json").write_text(json.dumps(out, indent=1) + "\n", encoding="ascii", newline="\n")
    print("\n".join(f"{k}: {v}" for k, v in out.items() if not isinstance(v, dict)))
    return 0


# ---- memory a callee can read that the record does not hold ------------------------------------------

_FULL_REG = {name: full for names, full in (
    (("al", "ah", "ax", "eax"), "eax"), (("cl", "ch", "cx", "ecx"), "ecx"), (("dl", "dh", "dx", "edx"), "edx"),
    (("bl", "bh", "bx", "ebx"), "ebx"), (("si", "esi"), "esi"), (("di", "edi"), "edi"), (("bp", "ebp"), "ebp"),
    (("sp", "esp"), "esp")) for name in names}
_STUB_WRITES = {"eax", "ecx", "edx"}


def _overwritten_stores(k: int):
    """Per function: stores that a later store to the same operand replaces, with a call in between.

    In address order, with the operand's registers unwritten and the operand unread between the two
    stores. The record holds memory once, at the end of the trial, so such a store is live for the
    callee only. By kind of operand: frame (EBP or ESP based), global (absolute), object (the rest).
    """
    out = {}
    for fn in load_functions()[k::8]:
        insns, _ = decode(fn)
        last: dict = {}  # (base, index, scale, displacement, size) -> a call came after the store
        found = collections.Counter()
        for cs in insns:
            if cs.id == X.X86_INS_CALL:
                last = {key: True for key in last if key[0] not in _STUB_WRITES and key[1] not in _STUB_WRITES}
                continue
            for op in cs.operands:
                # LEA does not access its operand, and a branch only reads its own.
                if op.type != X.X86_OP_MEM or op.mem.segment != 0 or cs.id == X.X86_INS_LEA:
                    continue
                base = _FULL_REG.get(cs.reg_name(op.mem.base), "") if op.mem.base else ""
                index = _FULL_REG.get(cs.reg_name(op.mem.index), "") if op.mem.index else ""
                key = (base, index, op.mem.scale, op.mem.disp & 0xFFFFFFFF, op.size)
                if op.access & CS_AC_READ:
                    for other in [o for o in last if o[:3] == key[:3]
                                  and abs(((o[3] - key[3] + 0x80000000) & 0xFFFFFFFF) - 0x80000000) < 16]:
                        del last[other]
                elif op.access & CS_AC_WRITE:
                    if last.get(key):
                        found["frame" if base in ("ebp", "esp") else "object" if base or index else "global"] += 1
                    last[key] = False
            written = {_FULL_REG.get(cs.reg_name(r), "") for r in cs.regs_access()[1]}
            if written:
                last = {key: v for key, v in last.items() if key[0] not in written and key[1] not in written}
        if found:
            out[fn.addr] = dict(found)
    return out


def cmd_overwritten_stores(args) -> int:
    hits: dict = {}
    with Pool(8) as pool:
        for part in pool.map(_overwritten_stores, range(8)):
            hits.update(part)
    stores, functions = collections.Counter(), collections.Counter()
    for found in hits.values():
        stores.update(found)
        functions.update(found.keys())
    out = {"functions": len(load_functions()), "functions_with_such_a_store": len(hits),
           "functions_with_one_outside_the_frame": sum(1 for v in hits.values() if "object" in v or "global" in v),
           "functions_by_kind": dict(sorted(functions.items())), "stores_by_kind": dict(sorted(stores.items())),
           "per_function": {f"{a:08x}": v for a, v in sorted(hits.items())}}
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "overwritten_stores.json").write_text(json.dumps(out, indent=1) + "\n", encoding="ascii", newline="\n")
    print("\n".join(f"{k}: {v}" for k, v in out.items() if k != "per_function"))
    return 0


def cmd_restore(args) -> int:
    print("restored" if restore() else "nothing to restore")
    return 0 if git_clean() else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="list the mutants and check that each old text occurs exactly once").set_defaults(fn=cmd_list)
    sub.add_parser("baseline", help="driver sample and form index on the unmutated tools").set_defaults(fn=cmd_baseline)
    run = sub.add_parser("run", help="audit mutants")
    run.add_argument("--only", nargs="+", metavar="ID", choices=sorted(BY_ID), help="these mutants only")
    run.add_argument("--layers", default="unit,lift,e2e,real,sample,targeted",
                     help="comma-separated layers (default: unit,lift,e2e,real,sample,targeted)")
    run.add_argument("--real-always", action="store_true", help="run the real stage for every mutant")
    run.add_argument("--narrow", action="store_true",
                     help="lifter mutants: run the driver only on the sampled functions whose generated C changed")
    run.add_argument("--force", action="store_true", help="run mutants again that already have a result")
    run.add_argument("--results", default="results.json", help="result file under generated/lifted/mutation/")
    run.add_argument("--driver-timeout", type=float, default=2400.0, help="seconds one driver run may take")
    run.set_defaults(fn=cmd_run)
    report = sub.add_parser("report", help="print the kill matrix")
    report.add_argument("--results", default="results.json")
    report.add_argument("--after", default="", metavar="FILE",
                        help="results of a later run of the self-test layers, shown next to the first")
    report.set_defaults(fn=cmd_report)
    sub.add_parser("boundary-flags", help="count where status flags cross a function boundary in the image"
                   ).set_defaults(fn=cmd_boundary_flags)
    sub.add_parser("overwritten-stores", help="count stores that only a callee could read before they are replaced"
                   ).set_defaults(fn=cmd_overwritten_stores)
    sub.add_parser("restore", help="restore a mutant left applied").set_defaults(fn=cmd_restore)
    for name, fn in (("forms-base", cmd_forms_base), ("forms-diff", cmd_forms_diff)):
        p = sub.add_parser(name)
        p.add_argument("--jobs", type=int, default=8)
        p.add_argument("--mutant")
        p.add_argument("--out", type=Path)
        p.set_defaults(fn=fn)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
