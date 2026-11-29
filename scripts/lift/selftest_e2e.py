"""End-to-end self-test of the lifted tier: both sides on the same synthetic images.

    python scripts/lift/selftest_e2e.py

No game image is needed. Hand-encoded snippets are lifted and built into a
runner, and the same job file goes through the reference debugger and the
runner. For every trial that is comparable the two result lines must be the
same text (terminal, digest, steps), and the two traces must be the same apart
from page lines. Six suites run:

  events    snippets written for this test: one per kind of event, terminal
            and memory record, including the cases that once differed between
            the sides;
  overrides one snippet per kind of per-trial input override (lift_model.h,
            LM_OVR_*), checked against what the override must produce;
  core, fp, avx, x87env
            the lifted side's own synthetic suites (selftest_lift.py), here
            checked against the reference instead of against expectations.

Every fast trial also runs in step mode. At the end the test requires that
each kind was actually seen in a trial that matched, so a suite that silently
stopped exercising something fails instead of passing vacuously.

A further stage runs the directed search (search.py, batch_verify.directed_search)
on snippets no seed reaches in full: the search has to find input overrides
that reach every instruction, find the same ones when it runs again, and the
reference has to confirm every trial it found.
The last stage, canary, runs the driver's own batch_verify.verify_batch on a
small image twice: once as it is, and once with the reference given a copy of
the image in which five functions differ by one byte from what was lifted.
The first run must verify them, the second must report exactly those five as
mismatches, each through a different part of the record, and a function whose
trials the lifted side gives up must be "uncomparable" in both. One of the
five runs longer than the step-mode re-run of a differing trial is given, so
that re-run stops at its budget with equal states and must clear nothing.
Two more functions differ in something the record does not hold, a status
flag at a call and memory that only a callee could read; they come out
verified, which pins the two gaps of the model that docs/lifted_tier.md
describes.

Everything is written under generated/lifted/selftest_e2e/.
"""
from __future__ import annotations

import collections
import dataclasses
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import batch_verify as bv  # noqa: E402
import build_batch  # noqa: E402
import build_ref  # noqa: E402
import flow as flow_mod  # noqa: E402
import search as search_mod  # noqa: E402
import selftest_lift as sl  # noqa: E402
from image import GENERATED  # noqa: E402
from meta import override_id, seed_for, trial_token  # noqa: E402
from selftest_lift import FAST, SENTINEL, STACK_TOP, STEP, T_EXC, T_FAULT, T_LEAVE, T_STEP, Checker, Suite, le32  # noqa: E402

WORK = GENERATED / "selftest_e2e"
S_OK, S_FOREIGN, S_UNSUPPORTED, S_HARNESS = 0, 2, 4, 5
STEP_TWIN_BUDGET = 100000
MODEL_TEB = sl.MODEL_TEB
GP_ADDRESS = 0xFFFFFFFF
LOW_ZONE_END = 0x1000000
EXC_NAMES = {1: "div", 2: "bkpt", 3: "ill", 4: "priv", 5: "fp", 6: "trap"}
TERMINAL_NAMES = {T_LEAVE: "leave", T_FAULT: "fault", T_EXC: "exc", T_STEP: "step"}

# Trials that are excluded by the protocol, by function name: (reference status, lifted status).
# None stands for LM_S_OK with whatever terminal that side reports.
BY_DESIGN = {
    "high_zone": (None, S_FOREIGN),        # the address is in the zone that is always foreign
    "fs_access": (S_HARNESS, None),        # reaches the TEB page by flat address
    "self_modify": (None, S_UNSUPPORTED),  # rewrites an instruction of its own body
    "ovr_refused": (S_HARNESS, S_HARNESS),  # a memory override the model does not allow
}

# Kinds that must be seen in at least one matching trial.
REQUIRED = (
    ["fast:" + k for k in ("leave", "fault", "exc")]
    + ["step:" + k for k in ("leave", "fault", "exc", "step")]
    + ["exc:" + k for k in EXC_NAMES.values()]
    + ["fault:gp", "leave:sentinel", "leave:elsewhere", "call", "call:fp_ret", "call:fast", "call:step"]
    + [f"insn:{k}" for k in (1, 2, 4, 5)]
    + ["mem:arena", "mem:image", "mem:teb"]
    + ["model:ymm", "model:x87env", "call:ymmh", "term:ymmh"]
    + ["ovr:" + k for k in "rmcixsf"]
    + ["ovr:straddling page", "ovr:image page", "ovr:stack", "ovr:fault becomes return", "ovr:later one wins",
       "ovr:call st0", "ovr:fast", "ovr:step"]
)


def build_events_suite() -> Suite:
    """One snippet per kind of event, terminal and memory record."""
    s = Suite("events")

    def each(f, **exp):
        for seed in (1, 2, 3):
            s.expect(f, seed=seed, **exp)

    callee = s.fn("ev_callee", "c3 | ret")
    callee_fp = s.fn("ev_callee_fp", "c2 04 00 | ret 4", pop_bytes=4, fp_ret=True)

    f = s.fn("clean_return", """
        b8 2a 00 00 00    | mov eax, 0x2a
        c3                | ret
    """)
    each(f, kind=T_LEAVE, a=SENTINEL, b=0)

    f = s.fn("jmp_register", "ff e1 | jmp ecx")
    for seed in (1, 2, 3):
        s.expect(f, seed=seed, kind=T_LEAVE, a=sl.init_gpr(seed)[1], b=0)

    f = s.fn("direct_call", """
        6a 07                           | push 7
        e8 {rel32:ev_callee_fp}         | call {ev_callee_fp}
        dd d8                           | fstp st(0)
        c3                              | ret
    """)
    each(f, kind=T_LEAVE, a=SENTINEL)

    # An indirect call has no contract row: its stub pops nothing and returns a
    # float because the instruction after it consumes ST(0).
    f = s.fn("indirect_call", """
        bf 00 01 00 30                  | mov edi, 0x30000100
        ff 15 {abs32:EV_PTRS}           | call dword ptr [{EV_PTRS}]
        d9 1f                           | fstp dword ptr [edi]
        ff d0                           | call eax
        c3                              | ret
    """)
    s.synth.table("EV_PTRS", [callee.addr])
    each(f, kind=T_LEAVE, a=SENTINEL)

    # A ret that leaves the body with a call site on top of the stack is a call
    # event like any other: only the target and [ESP] decide.
    f = s.fn("ret_as_call", """
        31 db                           | xor ebx, ebx
        e8 {rel32:ev_callee}            | call {ev_callee}
        @a: 43                          | inc ebx
        83 fb 02                        | cmp ebx, 2
        74 {rel8:@done}                 | je {@done}
        68 {abs32:@a}                   | push {@a}
        68 {abs32:ev_callee}            | push {ev_callee}
        c3                              | ret
        @done: c3                       | ret
    """)
    each(f, kind=T_LEAVE, a=SENTINEL)

    # The call is the last instruction and its return address is the jump table
    # behind the body, which is a data window: the stub returns outside the
    # body and the trial ends there without executing table bytes.
    f = s.fn("return_into_window", """
        31 c0                           | xor eax, eax
        ff 24 85 {abs32:EV_WINDOW}      | jmp dword ptr [eax*4 + {EV_WINDOW}]
        @c: e8 {rel32:ev_callee}        | call {ev_callee}
    """)
    window = f.addr + f.size
    s.synth.symbols["EV_WINDOW"] = window
    s.synth.put(window, le32(f.at("@c")))
    s.synth.cursor += 16
    each(f, kind=T_LEAVE, a=window, b=0)

    f = s.fn("stubbed_all", """
        0f a2             | cpuid
        89 c6             | mov esi, eax
        0f 31             | rdtsc
        89 d7             | mov edi, edx
        0f 01 f9          | rdtscp
        89 cb             | mov ebx, ecx
        31 c9             | xor ecx, ecx
        0f 01 d0          | xgetbv
        c3                | ret
    """)
    each(f, kind=T_LEAVE, a=SENTINEL)

    f = s.fn("trap_insn", """
        40                | inc eax
        @f: cd 29         | int 0x29
        c3                | ret
    """)
    each(f, kind=T_EXC, a=f.at("@f"), b=6)
    for name, code, text, cls in (("bkpt", "cc", "int3", 2), ("illegal", "0f 0b", "ud2", 3), ("privileged", "f4", "hlt", 4)):
        f = s.fn(name, f"40 | inc eax\n @f: {code} | {text}\n c3 | ret")
        each(f, kind=T_EXC, a=f.at("@f"), b=cls)

    f = s.fn("divide_error", """
        31 c9             | xor ecx, ecx
        @f: f7 f1         | div ecx
        c3                | ret
    """)
    each(f, kind=T_EXC, a=f.at("@f"), b=1)

    f = s.fn("x87_exception", """
        6a 00                   | push 0
        66 c7 04 24 7b 02       | mov word ptr [esp], 0x27b
        d9 2c 24                | fldcw word ptr [esp]
        d9 e8                   | fld1
        d9 ee                   | fldz
        de f9                   | fdivp st(1)
        @w: 9b                  | wait
        c3                      | ret
    """)
    each(f, kind=T_EXC, a=f.at("@w"), b=5)

    f = s.fn("fault_read", """
        b8 00 00 00 70    | mov eax, 0x70000000
        @f: 8b 00         | mov eax, dword ptr [eax]
        c3                | ret
    """)
    each(f, kind=T_FAULT, a=f.at("@f"), b=0x70000000)

    f = s.fn("fault_gp", """
        bf 01 00 00 30    | mov edi, 0x30000001
        @f: 0f 28 07      | movaps xmm0, xmmword ptr [edi]
        c3                | ret
    """)
    each(f, kind=T_FAULT, a=f.at("@f"), b=GP_ADDRESS)

    f = s.fn("stores", """
        bf 00 02 00 30                      | mov edi, 0x30000200
        c7 07 44 33 22 11                   | mov dword ptr [edi], 0x11223344
        50                                  | push eax
        c7 05 {abs32:EV_DATA} 78 56 34 12   | mov dword ptr [{EV_DATA}], 0x12345678
        c6 05 {abs32:EV_TAIL} 5a            | mov byte ptr [{EV_TAIL}], 0x5a
        58                                  | pop eax
        c3                                  | ret
    """)
    s.synth.table("EV_DATA", [0])
    s.synth.symbols["EV_TAIL"] = f.addr + f.size + 3  # on the body's own page, outside the body
    s.synth.cursor += 16
    each(f, kind=T_LEAVE, a=SENTINEL)

    # FS-relative accesses only; reaching the TEB page by flat address is excluded on the reference.
    f = s.fn("teb", """
        64 a1 30 00 00 00           | mov eax, dword ptr fs:[0x30]
        64 89 0d 00 07 00 00        | mov dword ptr fs:[0x700], ecx
        64 8b 1d 00 07 00 00        | mov ebx, dword ptr fs:[0x700]
        64 ff 05 04 07 00 00        | inc dword ptr fs:[0x704]
        c3                          | ret
    """)
    each(f, kind=T_LEAVE, a=SENTINEL)

    # PUSHFD must not show the reference's trap flag in step mode; POPFD sets DF for the terminal.
    f = s.fn("flags_image", """
        9c                | pushfd
        58                | pop eax
        68 02 06 00 00    | push 0x602
        9d                | popfd
        c3                | ret
    """)
    each(f, kind=T_LEAVE, a=SENTINEL)

    f = s.fn("rep_string", """
        bf 00 03 00 30    | mov edi, 0x30000300
        b9 06 00 00 00    | mov ecx, 6
        b0 a5             | mov al, 0xa5
        f3 aa             | rep stosb byte ptr es:[edi], al
        c3                | ret
    """)
    each(f, kind=T_LEAVE, a=SENTINEL)
    s.expect(f, seed=1, mode=STEP, budget=5, kind=T_STEP)

    # A page-straddling operand that a thunk only reads must not be written
    # back later: the integer store between the two SSE instructions stays.
    f = s.fn("straddling_load", """
        bf fe 0f 00 30                  | mov edi, 0x30000ffe
        f3 0f 10 07                     | movss xmm0, dword ptr [edi]
        c7 07 44 33 22 11               | mov dword ptr [edi], 0x11223344
        f3 0f 11 05 00 20 00 30         | movss dword ptr [0x30002000], xmm0
        8b 07                           | mov eax, dword ptr [edi]
        c3                              | ret
    """)
    each(f, kind=T_LEAVE, a=SENTINEL)

    # Shared user data: real memory in the reference child, outside the model.
    f = s.fn("high_zone", """
        a1 00 00 fe 7f    | mov eax, dword ptr [0x7ffe0000]
        c3                | ret
    """)
    each(f)

    # The original runs the byte it stored (a nop where inc eax was); the
    # translation cannot, so the lifted side gives the trial up.
    f = s.fn("self_modify", """
        c6 05 {abs32:@p} 90     | mov byte ptr [{@p}], 0x90
        @p: 40                  | inc eax
        c3                      | ret
    """)
    each(f)

    f = s.fn("endless", """
        @l: 40            | inc eax
        eb {rel8:@l}      | jmp {@l}
    """)
    s.expect(f, seed=1, mode=STEP, budget=50, kind=T_STEP, a=f.at("@l"))
    s.expect(f, seed=1, mode=STEP, budget=51, kind=T_STEP)
    return s


def build_overrides_suite() -> Suite:
    """One snippet per kind of input override. An expectation's `overrides` is the trial's
    list, `regs` what the terminal must hold, `tag` a name to count the case under."""
    s = Suite("overrides")
    stub = s.fn("ov_callee", "c3 | ret")
    s.fn("ov_callee_fp", "c2 04 00 | ret 4", pop_bytes=4, fp_ret=True)
    del stub

    def seed_where(pred) -> int:
        return next(seed for seed in range(1, 4000) if pred(seed))

    # A general register. Without the override the load faults for this seed; with it the
    # same trial returns.
    f = s.fn("ovr_reg", """
        @f: 8b 06         | mov eax, dword ptr [esi]
        c3                | ret
    """)
    seed = seed_where(lambda x: sl.init_gpr(x)[6] == 0)
    s.expect(f, seed=seed, kind=T_FAULT, a=f.at("@f"), b=0)
    s.expect(f, seed=seed, kind=T_LEAVE, a=SENTINEL, overrides=[("r", 6, 0, 0x30000400)],
             regs={"eax": sl.fill_dword(seed, 0x30000400), "esi": 0x30000400}, tag="fault becomes return")
    s.expect(f, seed=seed, kind=T_FAULT, a=f.at("@f"), b=0x70000000, overrides=[("r", 6, 0, 0x70000000)])
    # ESP itself: the return address is then whatever the arena holds there.
    f = s.fn("ovr_esp", "c3 | ret")
    s.expect(f, seed=3, kind=T_LEAVE, a=sl.fill_dword(3, 0x30008000), overrides=[("r", 4, 0, 0x30008000)],
             regs={"esp": 0x30008004})
    # The same input twice: the later override wins. An override that repeats the seed's own
    # value changes nothing the function does, but the trial is another trial (see main).
    s.expect(f, seed=3, kind=T_LEAVE, a=SENTINEL, overrides=[("r", 0, 0, 1), ("r", 0, 0, 2)], regs={"eax": 2},
             tag="later one wins")
    s.expect(f, seed=3, kind=T_LEAVE, a=SENTINEL)
    s.expect(f, seed=3, kind=T_LEAVE, a=SENTINEL, overrides=[("r", 0, 0, sl.init_gpr(3)[0])],
             regs={"eax": sl.init_gpr(3)[0]})

    # A memory dword in the arena: the pointer the seed left null becomes valid.
    f = s.fn("ovr_mem", """
        a1 00 05 00 30    | mov eax, dword ptr [0x30000500]
        @f: 8b 00         | mov eax, dword ptr [eax]
        c3                | ret
    """)
    seed = seed_where(lambda x: sl.fill_dword(x, 0x30000500) == 0)
    s.expect(f, seed=seed, kind=T_FAULT, a=f.at("@f"), b=0)
    s.expect(f, seed=seed, kind=T_LEAVE, a=SENTINEL, overrides=[("m", 0x30000500, 0, 0x30000600)],
             regs={"eax": sl.fill_dword(seed, 0x30000600)}, tag="fault becomes return")
    s.expect(f, seed=seed, kind=T_LEAVE, a=SENTINEL,
             overrides=[("m", 0x30000500, 0, 0x30000600), ("m", 0x30000600, 0, 0x89ABCDEF)], regs={"eax": 0x89ABCDEF})

    # A dword across two pages. The second page materialises first (the byte load), the first
    # one with the dword load: each page gets its bytes whenever it comes into being.
    f = s.fn("ovr_straddle", """
        0f b6 05 00 10 00 30    | movzx eax, byte ptr [0x30001000]
        89 c3                   | mov ebx, eax
        a1 fe 0f 00 30          | mov eax, dword ptr [0x30000ffe]
        c7 05 fe 0f 00 30 dd cc bb aa | mov dword ptr [0x30000ffe], 0xaabbccdd
        c3                      | ret
    """)
    for seed in (1, 2):
        s.expect(f, seed=seed, kind=T_LEAVE, a=SENTINEL, overrides=[("m", 0x30000FFE, 0, 0x11223344)],
                 regs={"eax": 0x11223344, "ebx": 0x22}, tag="straddling page")
    # Overlapping dwords, one of them unaligned: bytes of the later one replace the earlier one's.
    s.expect(f, seed=1, kind=T_LEAVE, a=SENTINEL,
             overrides=[("m", 0x30000FFE, 0, 0x11223344), ("m", 0x30000FFF, 0, 0xA1A2A3A4)],
             regs={"eax": 0xA2A3A444, "ebx": 0xA3})

    # A dword on an image page that is not a page of the body. The store shows in the memory
    # record relative to the overridden value, and the next trial sees the image again.
    f = s.fn("ovr_image", """
        a1 {abs32:OV_DATA}          | mov eax, dword ptr [{OV_DATA}]
        ff 05 {abs32:OV_DATA}       | inc dword ptr [{OV_DATA}]
        c3                          | ret
    """)
    data = s.synth.table("OV_DATA", [0x00000007])
    s.expect(f, seed=1, kind=T_LEAVE, a=SENTINEL, overrides=[("m", data, 0, 0x100000FF)], regs={"eax": 0x100000FF},
             mem={data: 0x00, data + 1: 0x01}, tag="image page")
    s.expect(f, seed=1, kind=T_LEAVE, a=SENTINEL, regs={"eax": 7}, mem={data: 0x08})
    s.expect(f, seed=2, kind=T_LEAVE, a=SENTINEL, overrides=[("m", data + 2, 0, 0x55AA0000)], regs={"eax": 7},
             mem={data: 0x08})

    # Stack memory: an argument and the return address.
    f = s.fn("ovr_stack", """
        8b 44 24 04       | mov eax, dword ptr [esp + 4]
        c3                | ret
    """)
    s.expect(f, seed=1, kind=T_LEAVE, a=SENTINEL, overrides=[("m", STACK_TOP + 4, 0, 0xDEADBEEF)],
             regs={"eax": 0xDEADBEEF}, tag="stack")
    s.expect(f, seed=1, kind=T_LEAVE, a=0x12345678, overrides=[("m", STACK_TOP, 0, 0x12345678)],
             regs={"eax": sl.fill_dword(1, STACK_TOP + 4)}, tag="stack")

    # Call stubs: the three registers of one event, then only the second event's EAX.
    f = s.fn("ovr_call", """
        e8 {rel32:ov_callee}    | call {ov_callee}
        01 c8                   | add eax, ecx
        01 d0                   | add eax, edx
        c3                      | ret
    """)
    s.expect(f, seed=1, kind=T_LEAVE, a=SENTINEL,
             overrides=[("c", 0, 0, 0x1000), ("c", 0, 1, 0x200), ("c", 0, 2, 0x30)],
             regs={"eax": 0x1230, "ecx": 0x200, "edx": 0x30})
    f = s.fn("ovr_call_second", """
        e8 {rel32:ov_callee}    | call {ov_callee}
        89 c3                   | mov ebx, eax
        e8 {rel32:ov_callee}    | call {ov_callee}
        c3                      | ret
    """)
    s.expect(f, seed=2, kind=T_LEAVE, a=SENTINEL, overrides=[("c", 1, 0, 5), ("c", 7, 0, 9)],
             regs={"eax": 5, "ebx": sl.stub_call_regs(2, 0)[0], "ecx": sl.stub_call_regs(2, 1)[1]})
    # A floating-point stub's ST(0): 2.5, then only its sign and exponent replaced.
    f = s.fn("ovr_call_st0", """
        6a 00                   | push 0
        e8 {rel32:ov_callee_fp} | call {ov_callee_fp}
        d9 1d 00 07 00 30       | fstp dword ptr [0x30000700]
        a1 00 07 00 30          | mov eax, dword ptr [0x30000700]
        c3                      | ret
    """)
    s.expect(f, seed=1, kind=T_LEAVE, a=SENTINEL,
             overrides=[("c", 0, 3, 0), ("c", 0, 4, 0xA0000000), ("c", 0, 5, 0x4000)], regs={"eax": 0x40200000},
             tag="call st0")
    seed = seed_where(lambda x: sl.stub_call_st0(x, 0) == 3.0)
    s.expect(f, seed=seed, kind=T_LEAVE, a=SENTINEL, overrides=[("c", 0, 5, 0xC001)], regs={"eax": 0xC0C00000},
             tag="call st0")

    # Stubbed instructions: all four registers of CPUID, one of RDTSC (event 1).
    f = s.fn("ovr_insn", """
        0f a2             | cpuid
        89 c6             | mov esi, eax
        89 d7             | mov edi, edx
        0f 31             | rdtsc
        c3                | ret
    """)
    s.expect(f, seed=1, kind=T_LEAVE, a=SENTINEL,
             overrides=[("i", 0, 0, 0x11), ("i", 0, 1, 0x22), ("i", 0, 2, 0x33), ("i", 0, 3, 0x44), ("i", 1, 3, 0x55),
                        ("i", 1, 1, 0x66)],
             regs={"esi": 0x11, "ebx": 0x22, "ecx": 0x33, "edi": 0x44, "edx": 0x55, "eax": sl.stub_insn_regs(1, 1)[0]})

    # Initial XMM dwords: the first of XMM0 and the last of XMM7.
    f = s.fn("ovr_xmm", """
        66 0f 7e c3       | movd ebx, xmm0
        66 0f 70 c7 ff    | pshufd xmm0, xmm7, 0xff
        66 0f 7e c0       | movd eax, xmm0
        c3                | ret
    """)
    s.expect(f, seed=1, kind=T_LEAVE, a=SENTINEL, overrides=[("x", 0, 0, 0xCAFEF00D), ("x", 31, 0, 0x0BADF00D)],
             regs={"ebx": 0xCAFEF00D, "eax": 0x0BADF00D})

    # Initial x87 registers: ST(0) = 2.5 and ST(1) = -1.0, both in use at entry.
    f = s.fn("ovr_st", """
        de c1                   | faddp st(1)
        d9 1d 00 07 00 30       | fstp dword ptr [0x30000700]
        a1 00 07 00 30          | mov eax, dword ptr [0x30000700]
        c3                      | ret
    """)
    s.expect(f, seed=1, kind=T_LEAVE, a=SENTINEL,
             overrides=[("s", 0, 1, 0xA0000000), ("s", 0, 2, 0x4000), ("s", 1, 1, 0x80000000), ("s", 1, 2, 0xBFFF)],
             regs={"eax": 0x3FC00000})

    # Initial flags: the six status flags and DF.
    f = s.fn("ovr_flags", """
        9c                | pushfd
        58                | pop eax
        c3                | ret
    """)
    s.expect(f, seed=1, kind=T_LEAVE, a=SENTINEL, overrides=[("f", 0, 0, 0xFFFFFFFF)], regs={"eax": 0xED7})
    s.expect(f, seed=1, kind=T_LEAVE, a=SENTINEL, overrides=[("f", 0, 0, 0x41)], regs={"eax": 0x243})

    # Refused: bytes outside arena and image, the TEB page, and a page of the body itself
    # (also when only the dword's last byte reaches it).
    f = s.fn("ovr_refused", "c3 | ret")
    for addr in (0x70000000, MODEL_TEB + 0x30, f.addr, (f.addr & ~0xFFF) - 1, 0x5FFFFFFD):
        s.expect(f, seed=1, overrides=[("m", addr, 0, 1)])
    return s


def run_tool(cmd: list) -> subprocess.CompletedProcess:
    return subprocess.run([str(x) for x in cmd], capture_output=True, text=True)


def split_trace(text: str) -> list[list[str]]:
    """Trace output -> one list of lines per trial, page lines left out."""
    trials: list[list[str]] = []
    for line in text.splitlines():
        if line.startswith("trial "):
            trials.append([])
        if trials and not line.startswith("page "):
            trials[-1].append(line)
    return trials


def fixed_environment(path: Path) -> list[str]:
    """Environment file lines without the low-zone foreign ranges, which describe one child."""
    return [line for line in path.read_text(encoding="ascii").splitlines()
            if not (line.startswith("foreign ") and int(line.split()[1], 16) < LOW_ZONE_END)]


def call_sites(job_file: Path) -> dict[int, int]:
    """Return address -> fp_ret, over the whole job file."""
    out = {}
    for line in job_file.read_text(encoding="ascii").splitlines():
        if line.startswith("C "):
            _, site, _, fp_ret = line.split()
            out[int(site, 16)] = int(fp_ret)
    return out


def job_features(job_file: Path) -> dict[int, int]:
    """Model features (M line) of each function of a job file, by entry."""
    out = {}
    entry = 0
    for line in job_file.read_text(encoding="ascii").splitlines():
        if line.startswith("F "):
            entry = int(line.split()[1], 16)
        elif line.startswith("M "):
            out[entry] = int(line.split()[1], 16)
    return out


def note_kinds(seen: collections.Counter, mode: int, fields: list[str], trace: list[str], sites: dict[int, int],
               image_range: tuple[int, int], exp: dict) -> None:
    tkind, a, b = int(fields[4]), int(fields[5], 16), int(fields[6], 16)
    prefix = "fast" if mode == FAST else "step"
    for kind in {o[0] for o in exp.get("overrides", ())}:
        seen[f"ovr:{kind}"] += 1
        seen[f"ovr:{prefix}"] += 1
    if "tag" in exp:
        seen["ovr:" + exp["tag"]] += 1
    seen[f"{prefix}:{TERMINAL_NAMES[tkind]}"] += 1
    if tkind == T_EXC:
        seen[f"exc:{EXC_NAMES.get(b, b)}"] += 1
    if tkind == T_FAULT and b == GP_ADDRESS:
        seen["fault:gp"] += 1
    if tkind == T_LEAVE:
        seen["leave:sentinel" if a == SENTINEL else "leave:elsewhere"] += 1
    for line in trace:
        tok = line.split()
        if tok[0] == "call":
            site = int(dict(t.split("=", 1) for t in tok[2:])["site"], 16)
            seen["call"] += 1
            seen[f"call:{prefix}"] += 1
            if sites.get(site):
                seen["call:fp_ret"] += 1
            if any(t.startswith("ymmh=") for t in tok[2:]):
                seen["call:ymmh"] += 1
        elif tok[0] == "ymmh0":
            seen["term:ymmh"] += 1
        elif tok[0] == "insn":
            seen["insn:" + tok[2].split("=")[1]] += 1
        elif tok[0] == "mem":
            addr = int(tok[1], 16)
            if image_range[0] <= addr < image_range[1]:
                seen["mem:image"] += 1
            elif addr & ~0xFFF == MODEL_TEB:
                seen["mem:teb"] += 1
            else:
                seen["mem:arena"] += 1


def run_suite(c: Checker, suite: Suite, ref_dbg: Path, seen: collections.Counter) -> dict:
    synth = suite.synth
    name = synth.name
    work = WORK / name
    work.mkdir(parents=True, exist_ok=True)
    synth.path = work / "image.bin"
    synth.finish(c)

    trials: dict[int, list] = {}
    expectations: dict[int, list] = {}
    names = {f.addr: f.name for f in synth.fns.values()}
    for f, seed, mode, budget, exp in suite.cases:
        overrides = tuple(exp.get("overrides", ()))
        trials.setdefault(f.addr, []).append((seed, mode, budget, overrides))
        expectations.setdefault(f.addr, []).append(exp)
        if mode == FAST:  # the same trial, stepped
            trials[f.addr].append((seed, STEP, STEP_TWIN_BUDGET, overrides))
            expectations[f.addr].append({k: v for k, v in exp.items()
                                         if k in ("kind", "a", "b", "status", "overrides", "regs", "mem", "tag")})
    with synth.installed() as meta_for:
        batch = build_batch.build_batch(list(trials), work, trials, meta_for=meta_for)
    for info in batch.functions.values():
        c.eq(f"{name} {names[info.entry]}: untranslated instructions", info.unsupported, [])
    order = [(entry, t, exp) for entry in sorted(trials) for t, exp in zip(trials[entry], expectations[entry])]
    sites = call_sites(batch.job_file)
    features = job_features(batch.job_file)

    env = work / "env.txt"
    common = ["--image", synth.path, "--jobs", batch.job_file]
    runs = {
        "ref": run_tool([ref_dbg, *common, "--out", work / "ref.out", "--env", env]),
        "ref_traced": run_tool([ref_dbg, *common, "--out", work / "ref_traced.out", "--env", work / "env_traced.txt",
                                "--trace", "0", "0"]),
    }
    if not c.eq(f"{name}: ref_dbg exit status", (runs["ref"].returncode, runs["ref_traced"].returncode), (0, 0)):
        print(runs["ref"].stderr[-2000:], runs["ref_traced"].stderr[-2000:])
        return {}
    # Each runner run takes the environment of the reference run it is compared with.
    runs["lift"] = run_tool([batch.runner, *common, "--env", env, "--out", work / "lift.out"])
    runs["lift_traced"] = run_tool([batch.runner, *common, "--env", work / "env_traced.txt",
                                    "--out", work / "lift_traced.out", "--trace", "0", "0"])
    if not c.eq(f"{name}: runner exit status", (runs["lift"].returncode, runs["lift_traced"].returncode), (0, 0)):
        print(runs["lift"].stderr[-2000:], runs["lift_traced"].stderr[-2000:])
        return {}
    c.eq(f"{name}: the environment is the same for every reference run", fixed_environment(env),
         fixed_environment(work / "env_traced.txt"))
    (work / "ref.trace").write_text(runs["ref_traced"].stdout, encoding="ascii", newline="\n")
    (work / "lift.trace").write_text(runs["lift_traced"].stdout, encoding="ascii", newline="\n")

    lines = {k: (work / f"{k}.out").read_text(encoding="ascii").splitlines()
             for k in ("ref", "ref_traced", "lift", "lift_traced")}
    for k, got in lines.items():
        c.eq(f"{name}: {k} result lines", len(got), len(order))
    c.eq(f"{name}: reference results do not depend on tracing", lines["ref"], lines["ref_traced"])
    c.eq(f"{name}: lifted results do not depend on tracing", lines["lift"], lines["lift_traced"])
    traces = {"ref": split_trace(runs["ref_traced"].stdout), "lift": split_trace(runs["lift_traced"].stdout)}
    c.eq(f"{name}: traced trials", (len(traces["ref"]), len(traces["lift"])), (len(order), len(order)))
    if any(len(got) != len(order) for got in lines.values()) or any(len(t) != len(order) for t in traces.values()):
        return {}

    image_range = (sl.IMAGE_BASE, sl.IMAGE_BASE + len(synth.buf))
    stats = collections.Counter()
    digests: dict[tuple, str] = {}
    for n, (entry, (seed, mode, budget, overrides), exp) in enumerate(order):
        what = f"{name}/{names[entry]} seed {seed:x} mode {mode} budget {budget}"
        if overrides:
            what += " overrides " + ",".join(f"{k}{a:x}.{b:x}={v:x}" for k, a, b, v in overrides)
        ref, lift = lines["ref"][n].split(), lines["lift"][n].split()
        key = [f"{entry:x}", f"{seed:x}", str(mode)]
        # A trial with overrides is named by its seed and the identity of its override list.
        name_of = [f"{override_id(overrides):016x}"] if overrides else []
        c.eq(f"{what}: reference line is this trial's", ref[:3] + ref[9:], key + name_of)
        c.eq(f"{what}: lifted line is this trial's", lift[:3] + lift[9:], key + name_of)
        c.eq(f"{what}: trace header", traces["ref"][n][0].split()[4:], name_of)
        statuses = (int(ref[3]), int(lift[3]))
        if names[entry] in BY_DESIGN:
            want = BY_DESIGN[names[entry]]
            c.eq(f"{what}: excluded by design, statuses", statuses, tuple(w if w is not None else S_OK for w in want))
            stats["excluded by design"] += 1
            continue
        if not c.eq(f"{what}: both sides finished the trial", statuses, (S_OK, S_OK)):
            continue
        same = c.eq(f"{what}: result line", " ".join(lift), " ".join(ref))
        c.eq(f"{what}: trace", traces["lift"][n], traces["ref"][n])
        for field, index in (("kind", 4), ("a", 5), ("b", 6)):
            if field in exp:
                c.eq(f"{what}: terminal {field}", int(ref[index], 16), exp[field])
        if name == "overrides" and ("regs" in exp or "mem" in exp):
            # What the override must produce, read from the reference's trace (the lifted
            # side's is the same text). `mem` is the image part of the memory record.
            tr = sl.parse_trace("\n".join(traces["ref"][n]))[0]
            for reg, want in exp.get("regs", {}).items():
                c.eq(f"{what}: {reg}", tr["term"]["regs"][sl.REGS.index(reg)], want & sl.M32)
            if "mem" in exp:
                c.eq(f"{what}: changed memory", {f"{a:x}": v for a, v in sorted(tr["mem"].items())
                                                 if image_range[0] <= a < image_range[1]},
                     {f"{a:x}": v for a, v in sorted(exp["mem"].items())})
        if same:
            stats["matched"] += 1
            digests[(entry, seed, mode, overrides)] = ref[7]
            note_kinds(seen, mode, ref, traces["ref"][n], sites, image_range, exp)
            for bit, kind in ((sl.meta_mod.F_YMM, "model:ymm"), (sl.meta_mod.F_X87_ENV, "model:x87env")):
                if features.get(entry, 0) & bit:
                    seen[kind] += 1
    if name == "overrides":
        # The digest covers the overrides: a list that repeats the seed's own value leaves
        # every event and the terminal as they are, and is still another trial.
        entry = synth.fns["ovr_esp"].addr
        plain = digests.get((entry, 3, FAST, ()))
        same_value = digests.get((entry, 3, FAST, (("r", 0, 0, sl.init_gpr(3)[0]),)))
        c.ok(f"{name}: both ovr_esp trials of seed 3 matched", plain is not None and same_value is not None)
        c.ok(f"{name}: the digest of a trial with overrides differs from its seed's", plain != same_value)
    return dict(stats)


def build_search_suite() -> Suite:
    """Snippets with an instruction that no seed reaches: each needs the input the search is
    meant to find."""
    s = Suite("search")
    s.fn("s_callee", "c3 | ret")
    # A field compared with a constant no fill value equals.
    s.fn("s_field", """
        8b 41 08                | mov eax, dword ptr [ecx + 8]
        3d 78 56 34 12          | cmp eax, 0x12345678
        75 {rel8:@out}          | jne {@out}
        40                      | inc eax
        @out: c3                | ret
    """)
    # Three pointers in a row, then a field. No fill value plus the constant is a pointer, so
    # every link faults (in the zone that is always foreign, for most values) until it is repaired.
    s.fn("s_chain", """
        8b 46 10                | mov eax, dword ptr [esi + 0x10]
        05 00 00 00 60          | add eax, 0x60000000
        8b 58 04                | mov ebx, dword ptr [eax + 4]
        81 c3 00 00 00 60       | add ebx, 0x60000000
        8b 0b                   | mov ecx, dword ptr [ebx]
        81 f9 ef be 00 00       | cmp ecx, 0xbeef
        75 {rel8:@out}          | jne {@out}
        41                      | inc ecx
        @out: c3                | ret
    """)
    # A pointer plus a constant, and two fields that have to agree up to a constant.
    s.fn("s_offset", """
        8b 01                   | mov eax, dword ptr [ecx]
        05 00 00 00 30          | add eax, 0x30000000
        8b 10                   | mov edx, dword ptr [eax]
        81 c2 67 45 23 01       | add edx, 0x1234567
        3b 50 04                | cmp edx, dword ptr [eax + 4]
        75 {rel8:@out}          | jne {@out}
        42                      | inc edx
        @out: c3                | ret
    """)
    # A table jump behind a range check on an argument minus a constant.
    f = s.fn("s_switch", """
        8b 44 24 04                 | mov eax, dword ptr [esp + 4]
        2d 00 10 00 00              | sub eax, 0x1000
        83 f8 03                    | cmp eax, 3
        77 {rel8:@def}              | ja {@def}
        ff 24 85 {abs32:ST}         | jmp dword ptr [eax*4 + {ST}]
        @c0: b8 0a 00 00 00         | mov eax, 0xa
        c3                          | ret
        @c1: b8 0b 00 00 00         | mov eax, 0xb
        c3                          | ret
        @c2: b8 0c 00 00 00         | mov eax, 0xc
        c3                          | ret
        @c3: b8 0d 00 00 00         | mov eax, 0xd
        c3                          | ret
        @def: 31 c0                 | xor eax, eax
        c3                          | ret
    """)
    s.synth.table("ST", [f.at("@c0"), f.at("@c1"), f.at("@c2"), f.at("@c3")])
    # The result of the second of two calls.
    s.fn("s_stub", """
        e8 {rel32:s_callee}     | call {s_callee}
        e8 {rel32:s_callee}     | call {s_callee}
        3d 77 07 00 00          | cmp eax, 0x777
        75 {rel8:@out}          | jne {@out}
        40                      | inc eax
        @out: c3                | ret
    """)
    return s


def run_search(c: Checker, ref_dbg: Path) -> dict:
    """The directed search end to end: seeds, search on the lifted side, confirmation on the reference."""
    suite = build_search_suite()
    synth = suite.synth
    work = WORK / "search"
    work.mkdir(parents=True, exist_ok=True)
    synth.path = work / "image.bin"
    synth.finish(c)
    names = {f.addr: f.name for f in synth.fns.values() if f.name != "s_callee"}
    entries = sorted(names)
    params = bv.Params()
    image = bytes(synth.buf)
    stats: collections.Counter = collections.Counter()
    saved = (bv.flat_image_path, bv.REF_DBG, flow_mod.load_image, search_mod.load_image)
    bv.flat_image_path, bv.REF_DBG = (lambda: synth.path), ref_dbg
    flow_mod.load_image = search_mod.load_image = lambda: image
    try:
        fast = {e: [(seed_for(e, i), FAST, 0) for i in range(params.seeds)] for e in entries}
        with synth.installed() as meta_for:
            batch = build_batch.build_batch(entries, work, fast, meta_for=meta_for)
            flows = {e: flow_mod.Flow(meta_for(e)) for e in entries}
        heads = bv.split_jobs(batch.job_file.read_text(encoding="ascii"))
        timings: dict[str, float] = {}
        # The limit of an extra trial for the first trials too: a busy machine must not fail the test.
        ref, lift, cov = bv.run_pair(work, "fast", batch.runner, heads, fast, params.extra_timeout_ms, timings)
        base = {}
        for e in entries:
            covered = 0
            for trial in fast[e]:
                key = bv.trial_key(e, trial)
                c.eq(f"search {names[e]} seed {trial[0]:x}: the seed's trial", bv.compare(ref.get(key), lift.get(key)),
                     "match")
                covered |= cov.get(key, 0)
            base[e] = covered
            c.ok(f"search {names[e]}: the seeds leave an instruction unreached", covered.bit_count() < flows[e].n)
        parents = {e: [(i, ()) for i in range(params.seeds)] for e in entries}
        found = []
        for _ in range(2):
            counts: collections.Counter = collections.Counter()
            got, spent = bv.directed_search(work, batch.runner, heads, params, base, parents, flows, timings, counts,
                                            keep=False)
            found.append(({e: sorted((bitmap, cost, trial_token(*token)) for bitmap, (cost, token) in got[e].items())
                           for e in entries}, spent))
            c.eq("search: records the planner could not read", counts["search_plan_errors"], 0)
        c.ok("search: a second search finds the same trials after the same number of proposals", found[0] == found[1])
        counts = collections.Counter()
        state = bv.extra_stage(work, batch.runner, heads, params, base, got, None, timings, counts, kind="directed",
                               limit=params.search_max)
        for e in entries:
            st = state[e]
            what = f"search {names[e]}"
            reach, outside = flow_mod.static_reach(flows[e])
            c.eq(f"{what}: instructions on a static path from the entry", (reach.bit_count(), sum(outside.values())),
                 (flows[e].n, 0))
            c.eq(f"{what}: instructions reached by matching trials", st["covered"].bit_count(), flows[e].n)
            c.eq(f"{what}: directed trials that differ on the reference", st["mismatches"], [])
            c.eq(f"{what}: directed trials the reference excluded", dict(st["excluded"]), {})
            c.ok(f"{what}: every directed trial has overrides", st["used"] and all(token[1] for token in st["used"]))
            c.eq(f"{what}: directed trials that matched", st["matched"], len(st["tried"]))
            stats["directed trials"] += len(st["used"])
            stats["proposals"] += spent.get(e, 0)
            print(f"    {names[e]}: " + " ".join(trial_token(*token) for token in st["used"]))
            if names[e] == "s_chain":
                c.ok(f"{what}: reached through two repaired pointers and a field",
                     any(len(token[1]) >= 3 for token in st["used"]))
        stats["functions"] = len(entries)
    finally:
        bv.flat_image_path, bv.REF_DBG, flow_mod.load_image, search_mod.load_image = saved
    return dict(stats)


# ---- canary: verify_batch must tell a wrong translation from a right one ----------------------

# name -> (lines lifted, the same lines with one byte changed, what differs between the two)
CANARY = {
    "same": ("""
        b8 2a 00 00 00              | mov eax, 0x2a
        c3                          | ret
    """, None, None),
    "state": ("""
        b8 2a 00 00 00              | mov eax, 0x2a
        c3                          | ret
    """, """
        b8 2b 00 00 00              | mov eax, 0x2b
        c3                          | ret
    """, "a register of the terminal record"),
    # The stub overwrites EAX, ECX and EDX, so only the call event carries the difference.
    "event": ("""
        b9 01 00 00 00              | mov ecx, 1
        e8 {rel32:canary_callee}    | call {canary_callee}
        c3                          | ret
    """, """
        b9 02 00 00 00              | mov ecx, 2
        e8 {rel32:canary_callee}    | call {canary_callee}
        c3                          | ret
    """, "a register at a call event"),
    "memory": ("""
        c6 05 00 01 00 30 01        | mov byte ptr [0x30000100], 1
        c3                          | ret
    """, """
        c6 05 00 01 00 30 02        | mov byte ptr [0x30000100], 2
        c3                          | ret
    """, "one byte of changed memory"),
    "terminal": ("""
        b8 00 00 00 70              | mov eax, 0x70000000
        8b 00                       | mov eax, dword ptr [eax]
        c3                          | ret
    """, """
        b8 04 00 00 70              | mov eax, 0x70000004
        8b 00                       | mov eax, dword ptr [eax]
        c3                          | ret
    """, "the fault address"),
    # The step-mode re-run of the differing fast trials stops at CANARY_CONFIRM_BUDGET, inside the
    # loop, where both sides are still equal. A trial that stops at its budget clears nothing.
    "long": ("""
        b9 00 04 00 00              | mov ecx, 0x400
        @L: 49                      | dec ecx
        75 {rel8:@L}                | jne {@L}
        b8 2a 00 00 00              | mov eax, 0x2a
        c3                          | ret
    """, """
        b9 00 04 00 00              | mov ecx, 0x400
        @L: 49                      | dec ecx
        75 {rel8:@L}                | jne {@L}
        b8 2b 00 00 00              | mov eax, 0x2b
        c3                          | ret
    """, "a register, after more steps than the step-mode re-run is given"),
    # Shared user data: the reference reads it, the lifted side gives every trial up.
    "given_up": ("""
        a1 00 00 fe 7f              | mov eax, dword ptr [0x7ffe0000]
        c3                          | ret
    """, None, None),
}
CANARY_CONFIRM_BUDGET = 1000  # steps; "long" takes 2051

# Differences the record does not hold (docs/lifted_tier.md, "What the differential test does not
# see"): the reference runs bytes that differ from the lifted ones and every trial matches. These
# two pin the model as it is. When the model starts to record what differs here, the function
# turns into a mismatch and its entry moves up into CANARY.
CANARY_UNSEEN = {
    # CF differs at the call event and at the return; no register and no memory byte does.
    "unseen_flags": ("""
        f9                          | stc
        e8 {rel32:canary_callee}    | call {canary_callee}
        c3                          | ret
    """, """
        f8                          | clc
        e8 {rel32:canary_callee}    | call {canary_callee}
        c3                          | ret
    """, "a status flag at a call event and at the return"),
    # The first store is replaced after the call, so only the callee could have read it.
    "unseen_store": ("""
        c7 05 00 01 00 30 01 00 00 00   | mov dword ptr [0x30000100], 1
        e8 {rel32:canary_callee}        | call {canary_callee}
        c7 05 00 01 00 30 03 00 00 00   | mov dword ptr [0x30000100], 3
        c3                              | ret
    """, """
        c7 05 00 01 00 30 02 00 00 00   | mov dword ptr [0x30000100], 2
        e8 {rel32:canary_callee}        | call {canary_callee}
        c7 05 00 01 00 30 03 00 00 00   | mov dword ptr [0x30000100], 3
        c3                              | ret
    """, "memory at a call event that is overwritten before the trial ends"),
}


def canary_image(altered: bool) -> sl.Synth:
    synth = sl.Synth("canary_b" if altered else "canary_a")
    synth.fn("canary_callee", "c3 | ret")
    for name, (text, other, _) in {**CANARY, **CANARY_UNSEEN}.items():
        synth.fn(name, other if altered and other else text)
    return synth


def run_canary(c: Checker) -> dict:
    """verify_batch with the translation of one image and the reference on another."""
    work = WORK / "canary"
    work.mkdir(parents=True, exist_ok=True)
    lifted, changed = canary_image(False), canary_image(True)
    for synth in (lifted, changed):
        synth.path = work / f"{synth.name}.bin"
        synth.finish(c)
    c.eq("canary: both images have the same layout", {n: (f.addr, f.size) for n, f in changed.fns.items()},
         {n: (f.addr, f.size) for n, f in lifted.fns.items()})
    names = {f.addr: n for n, f in lifted.fns.items()}
    entries = sorted(names)
    stats = collections.Counter()
    lifted_bytes = bytes(lifted.buf)
    saved = (bv.flat_image_path, bv.function_index, build_batch.default_meta, flow_mod.load_image,
             search_mod.load_image)
    try:
        for label, image in (("control", lifted), ("altered", changed)):
            with lifted.installed() as meta_for:
                build_batch.default_meta = meta_for
                # verify_batch reads the inventory and the control flow itself: the lifted image's.
                bv.function_index = sl.meta_mod.function_index
                flow_mod.load_image = search_mod.load_image = lambda: lifted_bytes
                bv.flat_image_path = lambda image=image: image.path
                # What is checked here is the comparison of first trials and their step-mode
                # re-runs, so no extra trials and no directed search.
                params = dataclasses.replace(bv.Params(), confirm_budget=CANARY_CONFIRM_BUDGET, explore_seeds=0,
                                             search_rounds=0)
                result = bv.verify_batch(label, entries, work / label, params, "canary", "canary")
            if not c.eq(f"canary {label}: verify_batch finished", result["error"], ""):
                continue
            rows = {names[int(row["address"], 16)]: row for row in result["functions"]}
            for name, (_, other, what) in {**CANARY, **CANARY_UNSEEN}.items():
                row = rows[name]
                note = ""
                if name == "given_up":
                    want = "uncomparable"
                elif label == "altered" and name in CANARY_UNSEEN:
                    want, note = "verified", f" (known gap: {what} is not in the record)"
                elif label == "altered" and other:
                    want, note = "mismatch", f" ({what} differs)"
                else:
                    want = "verified"
                c.eq(f"canary {label}/{name}: status{note}", row["status"], want)
                stats[f"{label} {row['status']}"] += 1
                if want == "verified":
                    c.ok(f"canary {label}/{name}: every comparable trial matched",
                         row["matched"] == row["trials"] >= bv.MIN_COMPARABLE)
                elif want == "mismatch":
                    c.eq(f"canary {label}/{name}: matched trials", row["matched"], 0)
                    modes = {m["mode"] for m in row["mismatches"]}
                    if name == "long":
                        c.eq(f"canary {label}/{name}: the step-mode re-run stopped at its budget and cleared nothing",
                             (modes, row["resolved_in_step"]), ({FAST}, 0))
                    else:
                        c.eq(f"canary {label}/{name}: the mismatch stands in both modes", modes, {FAST, STEP})
                else:
                    c.eq(f"canary {label}/{name}: comparable trials", row["trials"], 0)
                    c.ok(f"canary {label}/{name}: the lifted side gave the trials up",
                         row["excluded_fast"].get("lift_foreign", 0) >= bv.MIN_COMPARABLE)
            # The reference ran the altered bytes and the runner the translation of the others.
            if label == "altered" and rows["terminal"]["mismatches"]:
                first = rows["terminal"]["mismatches"][0]
                c.eq("canary altered/terminal: fault addresses (reference, lifted)",
                     (first["ref"].split()[6], first["lift"].split()[6]), ("70000004", "70000000"))
    finally:
        (bv.flat_image_path, bv.function_index, build_batch.default_meta, flow_mod.load_image,
         search_mod.load_image) = saved
    return dict(stats)


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    ref_dbg, _ = build_ref.build()
    c = Checker()
    seen: collections.Counter = collections.Counter()
    for build in (build_events_suite, build_overrides_suite, sl.build_core_suite, sl.build_fp_suite,
                  sl.build_avx_suite, sl.build_x87env_suite):
        since = len(c.failures)
        suite = build()
        stats = run_suite(c, suite, ref_dbg, seen)
        print(f"  {suite.synth.name}: {len(suite.synth.fns)} functions; "
              + ", ".join(f"{k} {v}" for k, v in sorted(stats.items())))
        c.report(suite.synth.name, since)
    since = len(c.failures)
    stats = run_search(c, ref_dbg)
    print("  search: " + ", ".join(f"{k} {v}" for k, v in sorted(stats.items())))
    c.report("search", since)
    since = len(c.failures)
    for kind in REQUIRED:
        c.ok(f"kind {kind} seen in a matching trial", seen[kind] > 0)
    print("  kinds seen in matching trials: " + ", ".join(f"{k} {seen[k]}" for k in sorted(seen)))
    c.report("kinds", since)
    since = len(c.failures)
    stats = run_canary(c)
    print("  canary: " + ", ".join(f"{k} {v}" for k, v in sorted(stats.items())))
    c.report("canary", since)
    print(f"{c.checks} checks, {len(c.failures)} failures")
    return 1 if c.failures else 0


if __name__ == "__main__":
    sys.exit(main())
