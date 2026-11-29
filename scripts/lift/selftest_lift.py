"""Self-test of the lifted side: runtime, runner, thunks and lifter.

    python scripts/lift/selftest_lift.py                 every stage
    python scripts/lift/selftest_lift.py --no-real       the stages that need no game image
    python scripts/lift/selftest_lift.py --only vectors  one stage: flags, vectors, synthetic or real

No reference debugger is involved. The stages:

  flags      lift_flagtest.exe runs every integer flag helper of lift_rt.c
             against the real instruction on the host CPU.
  vectors    random register-only instruction encodings are lifted, compiled
             and run; registers and flags must equal those of the same bytes
             executed on the host. This checks the lifter's operand decoding
             and its use of the helpers end to end. Every SETcc, CMOVcc and
             Jcc is added under every combination of the flags it can read.
  synthetic  hand-encoded snippets in a synthetic image, with expected
             terminals, registers, memory bytes, call/stub events, coverage and
             step counts: fault atomicity, rep strings, x87/SIMD thunks, FS,
             step mode, bodies in several ranges, VEX-encoded instructions
             with the YMM upper halves, x87 environment images. Every digest
             is recomputed from the trace with the Python port of
             lift_model.h below. Encodings the lifter must refuse are checked
             to come out as untranslated.
  real       a spread of functions of the game image, several seeds each:
             no harness failures, two identical runs; reports lifting and
             compile speed and, over the whole inventory, which instructions
             the lifter does not translate; every thunk around a VEX-encoded
             or x87 environment instruction of the image must be one the
             synthetic suites run.

Everything is written under generated/lifted/selftest/.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import json
import random
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import capstone  # noqa: E402

import build_batch  # noqa: E402
import image as image_mod  # noqa: E402
import lifter as lifter_mod  # noqa: E402
import meta as meta_mod  # noqa: E402
import search as search_mod  # noqa: E402
import toolchain  # noqa: E402
from image import GENERATED, Function  # noqa: E402

WORK = GENERATED / "selftest"
M32 = 0xFFFFFFFF
PAGE = 4096
IMAGE_BASE = 0x10000000
ARENA_LO, ARENA_HI = 0x20000000, 0x60000000
STACK_TOP = 0x5FF00000
SENTINEL = 0xDEAD
REGS = ("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi")
T_LEAVE, T_FAULT, T_EXC, T_STEP = 1, 2, 3, 4
S_OK, S_FOREIGN, S_BUDGET, S_UNSUPPORTED, S_HARNESS = 0, 2, 3, 4, 5
X_DIV, X_BKPT, X_ILL, X_PRIV, X_FP, X_TRAP = 1, 2, 3, 4, 5, 6
FAST, STEP = 0, 1
STATUS_FLAGS = 0x8D5  # CF PF AF ZF SF OF in an EFLAGS image

# The environment the reference debugger gives every trial (tests/lift_ref/ref_dbg.c).
MODEL_TEB = 0x7EFDD000
MODEL_TEB_FIELDS = {0x00: 0xFFFFFFFF, 0x04: ARENA_HI, 0x08: STACK_TOP - 0x100000, 0x18: MODEL_TEB,
                    0x20: 0x1000, 0x24: 0x1004, 0x2C: 0x5FD00000, 0x30: 0x5FC00000}
FOREIGN_ZONES = ((0x10000, 0x1000000), (0x7E000000, 0x80000000))


# ---- Python port of lift_model.h ---------------------------------------------------


def mix32(x: int) -> int:
    x &= M32
    x ^= x >> 16
    x = (x * 0x85EBCA6B) & M32
    x ^= x >> 13
    x = (x * 0xC2B2AE35) & M32
    return x ^ (x >> 16)


def hash2(a: int, b: int) -> int:
    return mix32(((a * 0x9E3779B1) & M32) ^ mix32((b + 0x7F4A7C15) & M32))


def shape_ptr(h: int) -> int:
    return 0x20000000 + (((h >> 3) % (0x30000000 >> 4)) << 4)


SHAPE_FLOATS = (0x3F800000, 0x3F000000, 0x40000000, 0xBF800000, 0x42C80000, 0x3E800000, 0x40400000, 0x41200000)


def shape(h: int) -> int:
    k = h & 7
    if k <= 2:
        return shape_ptr(h)
    if k == 3:
        return 0
    if k == 4:
        return (h >> 3) & 0x3F
    if k == 5:
        return (h >> 3) & 3
    if k == 6:
        return SHAPE_FLOATS[(h >> 3) & 7]
    return mix32(h ^ 0xA5A5A5A5)


def fill_dword(seed: int, addr: int) -> int:
    return SENTINEL if addr == STACK_TOP else shape(hash2(seed, addr >> 2))


def init_gpr(seed: int) -> list[int]:
    r = [shape(hash2(seed ^ 0x52454753, i)) for i in range(8)]
    r[1] = shape_ptr(hash2(seed ^ 0x52454753, 0x100))
    r[4] = STACK_TOP
    return r


def init_fx(seed: int) -> bytearray:
    fx = bytearray(512)
    struct.pack_into("<H", fx, 0, 0x027F)
    struct.pack_into("<I", fx, 24, 0x1F80)
    for i in range(32):
        struct.pack_into("<I", fx, 160 + 4 * i, shape(hash2(seed ^ 0x584D4D30, i)))
    return fx


def init_ymm_hi(seed: int) -> bytes:
    """Upper halves of YMM0..7 at the start of a trial of a function with VEX code."""
    return b"".join(struct.pack("<I", shape(hash2(seed ^ 0x594D4D48, i))) for i in range(32))


def stub_call_regs(seed: int, n: int) -> tuple[int, int, int]:
    return tuple(shape(hash2(seed ^ 0x43414C4C, 4 * n + k)) for k in range(3))


STUB_ST0_FLOATS = (1.0, 0.5, 2.0, 0.0, -1.0, 100.0, 0.25, 3.0)


def stub_call_st0(seed: int, n: int) -> float:
    return STUB_ST0_FLOATS[hash2(seed ^ 0x43414C4C, 4 * n + 3) & 7]


def stub_insn_regs(seed: int, n: int) -> list[int]:
    return [mix32(hash2(seed ^ 0x494E534E, 4 * n + k)) for k in range(4)]


class Digest:
    """lm_hash and the records built on it."""

    def __init__(self) -> None:
        self.h = 0xCBF29CE484222325

    def raw(self, data: bytes) -> None:
        h = self.h
        for b in data:
            h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
        self.h = h

    def u32(self, v: int) -> None:
        self.raw(struct.pack("<I", v & M32))

    def fx(self, fx: bytes) -> None:
        self.raw(fx[0:5])
        for i in range(8):
            self.raw(fx[32 + 16 * i:42 + 16 * i])
        self.raw(fx[24:28])
        self.raw(fx[160:288])

    def state(self, regs: list[int], df: int, fx: bytes) -> None:
        for v in regs:
            self.u32(v)
        self.u32(df)
        self.fx(fx)

    def call(self, target: int, site: int, regs: list[int], df: int, fx: bytes, stack: list[int]) -> None:
        for v in (0x43, target, site):
            self.u32(v)
        self.state(regs, df, fx)
        for w in stack:
            self.u32(w)

    def insn(self, kind: int, addr: int) -> None:
        for v in (0x49, kind, addr):
            self.u32(v)

    def terminal(self, kind: int, a: int, b: int, regs: list[int], df: int, fx: bytes) -> None:
        for v in (0x54, kind, a, b):
            self.u32(v)
        self.state(regs, df, fx)

    def ymm_hi(self, hi: bytes) -> None:
        """Follows a call or terminal record of a function with VEX code."""
        self.u32(0x59)
        self.raw(hi)

    def mem(self, changed: dict[int, int]) -> None:
        self.u32(0x4D)
        for addr in sorted(changed):
            self.u32(addr)
            self.raw(bytes((changed[addr],)))
        self.u32(0x45)
        self.u32(len(changed))


def fx_hash(fx: bytes) -> int:
    d = Digest()
    d.fx(fx)
    return d.h


def raw_hash(data: bytes) -> int:
    d = Digest()
    d.raw(data)
    return d.h


# ---- bookkeeping ----------------------------------------------------------------------


class Checker:
    def __init__(self) -> None:
        self.checks = 0
        self.failures: list[str] = []

    def eq(self, what: str, got, want) -> bool:
        self.checks += 1
        if got != want:
            show = (lambda v: f"{v:#x}" if isinstance(v, int) and not isinstance(v, bool) else repr(v))
            self.failures.append(f"{what}: got {show(got)}, want {show(want)}")
            return False
        return True

    def ok(self, what: str, cond: bool) -> bool:
        return self.eq(what, bool(cond), True)

    def report(self, stage: str, since: int) -> bool:
        new = self.failures[since:]
        for line in new[:40]:
            print(f"  FAIL {line}")
        if len(new) > 40:
            print(f"  ... and {len(new) - 40} more")
        print(f"[{stage}] {'ok' if not new else f'{len(new)} FAILED'}")
        return not new


def run(cmd: list, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)


def write_env(path: Path, image_size: int) -> bytes:
    """The reference's environment file for an image of image_size bytes; returns the TEB page."""
    teb = bytearray(PAGE)
    for off, value in MODEL_TEB_FIELDS.items():
        struct.pack_into("<I", teb, off, value)
    lines = [f"fs_base {MODEL_TEB:x}", f"image_size {image_size:x}", f"teb {teb.hex()}"]
    lines += [f"foreign {lo:x} {hi:x}" for lo, hi in FOREIGN_ZONES]
    path.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")
    return bytes(teb)


# ---- synthetic images -------------------------------------------------------------------

LINE = re.compile(r"^(?:(@\w+):)?\s*([^|]*)\|\s*(.*)$")
PLACEHOLDER_SIZE = {"rel32": 4, "abs32": 4, "rel8": 1}


class Fn:
    """One hand-encoded function: lines of `[@label:] <hex bytes> | <disassembly>`.

    A byte position may be {rel32:NAME}, {rel8:NAME} or {abs32:NAME}, where
    NAME is a local @label, another function or a table; the disassembly text
    names the same address as {NAME}. The text is compared with capstone's
    reading of the bytes, so a mis-encoded test fails loudly instead of
    testing something else.
    """

    def __init__(self, name: str, addr: int, text: str, pop_bytes: int, fp_ret: bool) -> None:
        self.name, self.addr, self.pop_bytes, self.fp_ret = name, addr, pop_bytes, fp_ret
        self.lines = []  # (offset, tokens, size, disassembly)
        self.labels: dict[str, int] = {}
        offset = 0
        for raw in text.strip().splitlines():
            raw = raw.strip()
            if not raw or raw.startswith(";"):
                continue
            m = LINE.match(raw)
            if m is None:
                raise ValueError(f"{name}: bad line {raw!r}")
            label, tokens, asm = m.group(1), m.group(2).split(), m.group(3).strip()
            if label:
                self.labels[label] = addr + offset
            size = sum(PLACEHOLDER_SIZE[t[1:].split(":")[0]] if t.startswith("{") else 1 for t in tokens)
            self.lines.append((offset, tokens, size, asm))
            offset += size
        self.size = offset
        self.insn_addrs = [addr + off for off, _, _, _ in self.lines]
        self.chunks: list[Fn] = []  # further ranges of this function

    def at(self, label: str) -> int:
        return self.labels[label]

    def index_of(self, label: str) -> int:
        return self.insn_addrs.index(self.labels[label])

    def encode(self, resolve) -> bytes:
        out = bytearray()
        for offset, tokens, size, _ in self.lines:
            end = self.addr + offset + size
            for t in tokens:
                if not t.startswith("{"):
                    out.append(int(t, 16))
                    continue
                kind, name = t[1:-1].split(":")
                target = self.labels[name] if name.startswith("@") else resolve(name)
                if kind == "abs32":
                    out += struct.pack("<I", target)
                elif kind == "rel32":
                    out += struct.pack("<i", target - end)
                else:
                    out += struct.pack("<b", target - end)
        return bytes(out)

    def expected_text(self, resolve) -> list[str]:
        def sub(m):
            name = m.group(1)
            return f"{self.labels[name] if name.startswith('@') else resolve(name):#x}"
        return [re.sub(r"\{([@\w]+)\}", sub, asm) for _, _, _, asm in self.lines]


class Synth:
    """A flat image made of Fn bodies and data tables, and its function inventory."""

    def __init__(self, name: str, size: int = 0x40000) -> None:
        self.name = name
        self.buf = bytearray(size)
        self.cursor = IMAGE_BASE + 0x1000
        self.data_cursor = IMAGE_BASE + size - 0x8000
        self.fns: dict[str, Fn] = {}
        self.chunks: list[Fn] = []
        self.symbols: dict[str, int] = {}
        self.path = WORK / f"{name}.bin"

    def fn(self, name: str, text: str, pop_bytes: int = 0, fp_ret: bool = False, chunk_of: Fn | None = None) -> Fn:
        """A new function, or with chunk_of a further body range of that function."""
        f = Fn(name, self.cursor, text, pop_bytes, fp_ret)
        if chunk_of is None:
            self.fns[name] = f
        else:
            chunk_of.chunks.append(f)
            self.chunks.append(f)
        self.symbols[name] = f.addr
        self.cursor = (f.addr + f.size + 16) & ~15  # at least one byte between bodies
        if self.cursor >= self.data_cursor:
            raise ValueError("synthetic image is full")
        return f

    def table(self, name: str, dwords: list[int]) -> int:
        addr = self.data_cursor
        self.symbols[name] = addr
        self.put(addr, b"".join(struct.pack("<I", v) for v in dwords))
        self.data_cursor += (4 * len(dwords) + 15) & ~15
        return addr

    def put(self, addr: int, data: bytes) -> None:
        self.buf[addr - IMAGE_BASE:addr - IMAGE_BASE + len(data)] = data

    def finish(self, c: Checker) -> None:
        """Encodes every function, checks the encodings against capstone, writes the image."""
        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        for f in [*self.fns.values(), *self.chunks]:
            code = f.encode(self.symbols.__getitem__)
            self.put(f.addr, code)
            got = [" ".join(f"{i.mnemonic} {i.op_str}".split()) for i in md.disasm(code, f.addr)]
            want = [" ".join(t.split()) for t in f.expected_text(self.symbols.__getitem__)]
            if got != want:
                for g, w in zip(got + ["<nothing>"] * len(want), want + ["<nothing>"] * len(got)):
                    if g != w:
                        c.eq(f"{self.name}/{f.name} encoding", g, w)
                        break
        WORK.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(self.buf)

    def functions(self) -> tuple[Function, ...]:
        return tuple(Function(addr=f.addr, name=f.name,
                              ranges=tuple(sorted((g.addr, g.addr + g.size) for g in (f, *f.chunks))), sha256="",
                              pop_bytes=f.pop_bytes, fp_ret=f.fp_ret)
                     for f in sorted(self.fns.values(), key=lambda f: f.addr))

    @contextlib.contextmanager
    def installed(self):
        """Makes meta.py see this image and inventory instead of the game's."""
        saved = (meta_mod.load_image, meta_mod.load_functions, meta_mod.function_index)
        functions = self.functions()
        index = {f.addr: f for f in functions}
        image = bytes(self.buf)
        meta_mod.load_image = lambda: image
        meta_mod.load_functions = lambda: functions
        meta_mod.function_index = lambda: index
        meta_mod._starts.cache_clear()
        meta_mod._range_starts.cache_clear()
        try:
            yield lambda entry: meta_mod.build_meta(index[entry])
        finally:
            meta_mod.load_image, meta_mod.load_functions, meta_mod.function_index = saved
            meta_mod._starts.cache_clear()
            meta_mod._range_starts.cache_clear()

    def pristine(self, seed: int, addr: int, teb: bytes | None) -> int:
        if IMAGE_BASE <= addr < IMAGE_BASE + len(self.buf):
            return self.buf[addr - IMAGE_BASE]
        if ARENA_LO <= addr < ARENA_HI:
            return (fill_dword(seed, addr & ~3) >> (8 * (addr & 3))) & 0xFF
        if teb is not None and MODEL_TEB <= addr < MODEL_TEB + PAGE:
            return teb[addr - MODEL_TEB]
        raise ValueError(f"{addr:#x} is not model memory")


# ---- running a batch and reading its trace ----------------------------------------------


def parse_trace(text: str) -> list[dict]:
    trials, cur = [], None
    for line in text.splitlines():
        tok = line.split()
        if not tok:
            continue
        kv = dict(t.split("=", 1) for t in tok[1:] if "=" in t)
        kind = tok[0]
        if kind == "trial":
            cur = {"entry": int(tok[1], 16), "seed": int(tok[2], 16), "mode": int(tok[3]), "events": [], "mem": {},
                   "pages": [], "step_lines": [], "term": None, "fx": None, "ymmh": None, "end": None}
            trials.append(cur)
        elif cur is None:
            raise ValueError(f"trace line outside a trial: {line}")
        elif kind == "call":
            cur["events"].append({"type": "call", "n": int(tok[1]), "target": int(kv["target"], 16),
                                  "site": int(kv["site"], 16), "regs": [int(kv[r], 16) for r in REGS],
                                  "df": int(kv["df"]), "fx": int(kv["fx"], 16),
                                  "ymmh": int(kv["ymmh"], 16) if "ymmh" in kv else None,
                                  "stack": [int(w, 16) for w in kv["stack"].split(",")]})
        elif kind == "insn":
            cur["events"].append({"type": "insn", "n": int(tok[1]), "kind": int(kv["kind"]), "addr": int(kv["addr"], 16)})
        elif kind == "step":
            cur["step_lines"].append((int(tok[1]), int(tok[2], 16)))
        elif kind == "page":
            cur["pages"].append(int(tok[1], 16))
        elif kind == "term":
            cur["term"] = {"kind": int(kv["kind"]), "a": int(kv["a"], 16), "b": int(kv["b"], 16),
                           "regs": [int(kv[r], 16) for r in REGS], "df": int(kv["df"])}
            cur["fx"] = bytearray(512)
        elif kind == "fx":
            struct.pack_into("<HHB", cur["fx"], 0, int(kv["fcw"], 16), int(kv["fsw"], 16), int(kv["ftw"], 16))
            struct.pack_into("<I", cur["fx"], 24, int(kv["mxcsr"], 16))
        elif kind.startswith("st") and kind[2:].isdigit():
            cur["fx"][32 + 16 * int(kind[2:]):42 + 16 * int(kind[2:])] = bytes.fromhex(tok[1])
        elif kind.startswith("xmm"):
            cur["fx"][160 + 16 * int(kind[3:]):176 + 16 * int(kind[3:])] = bytes.fromhex(tok[1])
        elif kind.startswith("ymmh"):  # functions with VEX code only
            if cur["ymmh"] is None:
                cur["ymmh"] = bytearray(128)
            cur["ymmh"][16 * int(kind[4:]):16 * int(kind[4:]) + 16] = bytes.fromhex(tok[1])
        elif kind == "mem":
            cur["mem"][int(tok[1], 16)] = int(tok[2], 16)
        elif kind == "end":
            cur["end"] = {"status": int(kv["status"]), "digest": int(kv["digest"], 16), "steps": int(kv["steps"])}
        else:
            raise ValueError(f"unknown trace line: {line}")
    return trials


def trace_digest(tr: dict) -> int | None:
    """Digest recomputed from a trial's trace, or None when a call event's
    x87/SSE state or YMM upper halves are not the initial ones (the trace only
    carries their hashes)."""
    d = Digest()
    fx0 = init_fx(tr["seed"])
    hi0 = init_ymm_hi(tr["seed"])
    for ev in tr["events"]:
        if ev["type"] == "insn":
            d.insn(ev["kind"], ev["addr"])
        elif ev["fx"] != fx_hash(fx0) or ev["ymmh"] not in (None, raw_hash(hi0)):
            return None
        else:
            d.call(ev["target"], ev["site"], ev["regs"], ev["df"], fx0, ev["stack"])
            if ev["ymmh"] is not None:
                d.ymm_hi(hi0)
    t = tr["term"]
    d.terminal(t["kind"], t["a"], t["b"], t["regs"], t["df"], tr["fx"])
    if tr["ymmh"] is not None:
        d.ymm_hi(bytes(tr["ymmh"]))
    d.mem(tr["mem"])
    return d.h


def run_traced(c: Checker, label: str, synth: Synth, trials: dict[int, list], env: Path | None, cov: bool = False):
    """Builds a batch from a synthetic image, runs every trial with tracing and
    returns (traces in job order, batch, coverage lines). Result lines must
    agree with the trace and every digest with the Python model."""
    out_dir = WORK / label
    with synth.installed() as meta_for:
        batch = build_batch.build_batch(list(trials), out_dir, trials, meta_for=meta_for)
    cmd = [batch.runner, "--image", synth.path, "--jobs", batch.job_file, "--out", out_dir / "results.txt",
           "--trace", "0", "0"]
    if env is not None:
        cmd += ["--env", env]
    if cov:
        cmd += ["--cov", out_dir / "cov.txt"]
    proc = run(cmd)
    if not c.eq(f"{label}: runner exit status", proc.returncode, 0):
        print(proc.stderr[-2000:])
        return [], batch, []
    traces = parse_trace(proc.stdout)
    results = [line.split() for line in (out_dir / "results.txt").read_text().splitlines()]
    order = [(entry, t) for entry in sorted(trials) for t in trials[entry]]
    c.eq(f"{label}: traced trials", len(traces), len(order))
    c.eq(f"{label}: result lines", len(results), len(order))
    for (entry, (seed, mode, _)), tr, res in zip(order, traces, results):
        what = f"{label} {entry:x}/{seed:x}/{mode}"
        c.eq(f"{what}: trial header", (tr["entry"], tr["seed"], tr["mode"]), (entry, seed, mode))
        end, term = tr["end"], tr["term"]
        want = [f"{entry:x}", f"{seed:x}", str(mode), str(end["status"])]
        if end["status"] == S_OK:
            want += [str(term["kind"]), f"{term['a']:x}", f"{term['b']:x}", f"{end['digest']:016x}", str(end["steps"])]
            c.eq(f"{what}: result line", res, want)
            digest = trace_digest(tr)
            if digest is not None:
                c.eq(f"{what}: digest against the model port", end["digest"], digest)
        else:
            c.eq(f"{what}: result line", res[:5] + res[7:8], want + ["0", f"{0:016x}"])
    cov_lines = [line.split() for line in (out_dir / "cov.txt").read_text().splitlines()] if cov else []
    return traces, batch, cov_lines


# ---- stage: flags ----------------------------------------------------------------------------


def flagtest_exe() -> Path:
    out = WORK / "flagtest"
    objs = toolchain.build_runtime_objs(out, ("lift_rt.c", "lift_flagtest.c"))
    exe = out / "lift_flagtest.exe"
    if not exe.exists() or any(o.stat().st_mtime > exe.stat().st_mtime for o in objs):
        toolchain.link_exe(exe, objs)
    return exe


def stage_flags(c: Checker, args, report: dict) -> None:
    proc = run([flagtest_exe(), "--iters", str(args.flag_iters)])
    tail = (proc.stdout.strip().splitlines() or ["<no output>"])[-1]
    print(f"  {tail}")
    m = re.search(r"(\d+) comparisons, (\d+) mismatches", tail)
    c.ok("flagtest ran", m is not None and proc.returncode in (0, 1))
    if m:
        report["flag_comparisons"] = int(m.group(1))
        c.eq("flag helper mismatches against the host CPU", int(m.group(2)), 0)
        if int(m.group(2)):
            print("\n".join(proc.stdout.splitlines()[:30]))


# ---- stage: vectors --------------------------------------------------------------------------

R32 = (0, 1, 2, 3, 6, 7)  # the registers the host harness carries: no esp, no ebp
EDGES = (0, 1, 2, 3, 0xF, 0x10, 0x1F, 0x20, 0x7F, 0x80, 0xFF, 0x100, 0x7FFF, 0x8000, 0xFFFF, 0x10000, 0x7FFFFFFF,
         0x80000000, 0xFFFFFFFF, 0xFFFFFFFE, 0x55555555, 0xAAAAAAAA)


def value(rng) -> int:
    k = rng.randrange(4)
    if k == 0:
        return rng.choice(EDGES)
    if k == 1:
        return rng.randrange(64)
    return rng.getrandbits(32)


def mrm(reg: int, rm: int) -> bytes:
    return bytes((0xC0 | (reg << 3) | rm,))


def imm(rng, size: int) -> bytes:
    return (value(rng) & ((1 << (8 * size)) - 1)).to_bytes(size, "little")


def p66(rng) -> tuple[bytes, int]:
    """Operand-size prefix or nothing, and the immediate size that goes with it."""
    return (b"\x66", 2) if rng.random() < 0.3 else (b"", 4)


def g_alu(rng):
    base, form = 8 * rng.randrange(8), rng.randrange(9)
    r, m, r8, m8 = rng.choice(R32), rng.choice(R32), rng.randrange(8), rng.randrange(8)
    pre, isz = p66(rng)
    if form == 0:
        return bytes((base,)) + mrm(r8, m8)
    if form == 1:
        return pre + bytes((base + 1,)) + mrm(r, m)
    if form == 2:
        return bytes((base + 2,)) + mrm(r8, m8)
    if form == 3:
        return pre + bytes((base + 3,)) + mrm(r, m)
    if form == 4:
        return bytes((base + 4,)) + imm(rng, 1)
    if form == 5:
        return pre + bytes((base + 5,)) + imm(rng, isz)
    if form == 6:
        return b"\x80" + mrm(base >> 3, m8) + imm(rng, 1)
    if form == 7:
        return pre + b"\x81" + mrm(base >> 3, m) + imm(rng, isz)
    return pre + b"\x83" + mrm(base >> 3, m) + imm(rng, 1)


def g_test(rng):
    form = rng.randrange(6)
    r, m = rng.choice(R32), rng.choice(R32)
    pre, isz = p66(rng)
    if form == 0:
        return b"\x84" + mrm(rng.randrange(8), rng.randrange(8))
    if form == 1:
        return pre + b"\x85" + mrm(r, m)
    if form == 2:
        return b"\xa8" + imm(rng, 1)
    if form == 3:
        return pre + b"\xa9" + imm(rng, isz)
    if form == 4:
        return b"\xf6" + mrm(0, rng.randrange(8)) + imm(rng, 1)
    return pre + b"\xf7" + mrm(0, m) + imm(rng, isz)


def g_group3(rng):
    """not, neg, mul, imul, div, idiv. Divides get operands that often do not trap."""
    op = rng.randrange(2, 8)
    pre, _ = p66(rng)
    wide = rng.random() < 0.7
    code = (pre + b"\xf7" + mrm(op, rng.choice(R32))) if wide else (b"\xf6" + mrm(op, rng.randrange(8)))
    fix = {}
    if op >= 6 and rng.random() < 0.8:
        if not wide:
            fix[0] = rng.randrange(0x4000)  # AX / r8
        elif op == 6:
            fix[2] = rng.randrange(4)
        else:
            fix[0] = value(rng)
            fix[2] = 0xFFFFFFFF if fix[0] & (0x8000 if pre else 0x80000000) else 0
    return code, fix


def g_incdec(rng):
    pre, _ = p66(rng)
    op = rng.randrange(2)
    return b"\xfe" + mrm(op, rng.randrange(8)) if rng.random() < 0.4 else pre + b"\xff" + mrm(op, rng.choice(R32))


def g_shift(rng):
    op, form = rng.randrange(8), rng.randrange(3)
    pre, _ = p66(rng)
    wide = rng.random() < 0.6
    rm = mrm(op, rng.choice(R32) if wide else rng.randrange(8))
    opcode = (0xC0, 0xD0, 0xD2)[form] + wide
    return (pre if wide else b"") + bytes((opcode,)) + rm + (imm(rng, 1) if form == 0 else b"")


def g_double_shift(rng):
    pre, _ = p66(rng)
    opcode = rng.choice((0xA4, 0xA5, 0xAC, 0xAD))
    return pre + bytes((0x0F, opcode)) + mrm(rng.choice(R32), rng.choice(R32)) + (imm(rng, 1) if opcode & 1 == 0 else b"")


def g_imul(rng):
    pre, isz = p66(rng)
    form = rng.randrange(3)
    rm = mrm(rng.choice(R32), rng.choice(R32))
    if form == 0:
        return pre + b"\x0f\xaf" + rm
    if form == 1:
        return pre + b"\x69" + rm + imm(rng, isz)
    return pre + b"\x6b" + rm + imm(rng, 1)


def g_extend(rng):
    opcode = rng.choice((0xB6, 0xB7, 0xBE, 0xBF))
    if opcode & 1:
        return bytes((0x0F, opcode)) + mrm(rng.choice(R32), rng.choice(R32))
    return p66(rng)[0] + bytes((0x0F, opcode)) + mrm(rng.choice(R32), rng.randrange(8))


def g_mov(rng):
    form = rng.randrange(8)
    pre, isz = p66(rng)
    r, m = rng.choice(R32), rng.choice(R32)
    if form == 0:
        return bytes((rng.choice((0x88, 0x8A)),)) + mrm(rng.randrange(8), rng.randrange(8))
    if form == 1:
        return pre + bytes((rng.choice((0x89, 0x8B)),)) + mrm(r, m)
    if form == 2:
        return bytes((0xB0 | rng.randrange(8),)) + imm(rng, 1)
    if form == 3:
        return pre + bytes((0xB8 | r,)) + imm(rng, isz)
    if form == 4:
        return b"\xc6" + mrm(0, rng.randrange(8)) + imm(rng, 1)
    if form == 5:
        return pre + b"\xc7" + mrm(0, m) + imm(rng, isz)
    if form == 6:
        return rng.choice((b"\x86" + mrm(rng.randrange(8), rng.randrange(8)), pre + b"\x87" + mrm(r, m)))
    return pre + bytes((0x90 | rng.choice((1, 2, 3, 6, 7)),))


def g_lea(rng):
    pre, _ = p66(rng)
    reg, base, index, scale = rng.choice(R32), rng.choice(R32), rng.choice(R32), rng.randrange(4)
    form = rng.randrange(5)
    if form == 0:
        return pre + b"\x8d" + bytes((reg << 3 | base,))
    if form == 1:
        return pre + b"\x8d" + bytes((0x40 | reg << 3 | base,)) + imm(rng, 1)
    if form == 2:
        return pre + b"\x8d" + bytes((0x80 | reg << 3 | base,)) + imm(rng, 4)
    if form == 3:
        return pre + b"\x8d" + bytes((0x44 | reg << 3, scale << 6 | index << 3 | base)) + imm(rng, 1)
    return pre + b"\x8d" + bytes((0x04 | reg << 3, scale << 6 | index << 3 | 5)) + imm(rng, 4)


def g_cond(rng):
    cc, form = rng.randrange(16), rng.randrange(4)
    if form == 0:
        return bytes((0x0F, 0x90 | cc)) + mrm(0, rng.randrange(8))
    if form == 1:
        return p66(rng)[0] + bytes((0x0F, 0x40 | cc)) + mrm(rng.choice(R32), rng.choice(R32))
    skipped = bytes((0xB0 | rng.randrange(8),)) + imm(rng, 1)  # mov r8, imm8
    if form == 2:
        return bytes((0x70 | cc, len(skipped))) + skipped
    return bytes((rng.choice((0xE0, 0xE1, 0xE2, 0xE3)), len(skipped))) + skipped  # loopne, loope, loop, jecxz


def g_bit(rng):
    pre, _ = p66(rng)
    form = rng.randrange(4)
    rm = mrm(rng.choice(R32), rng.choice(R32))
    if form == 0:
        return pre + bytes((0x0F, rng.choice((0xA3, 0xAB, 0xB3, 0xBB)))) + rm
    if form == 1:
        return pre + b"\x0f\xba" + mrm(rng.randrange(4, 8), rng.choice(R32)) + imm(rng, 1)
    if form == 2:
        return pre + bytes((0x0F, rng.choice((0xBC, 0xBD)))) + rm
    return bytes((0x0F, 0xC8 | rng.choice(R32)))


def g_exchange(rng):
    pre, _ = p66(rng)
    opcode = rng.choice((0xC0, 0xC1, 0xB0, 0xB1))  # xadd, cmpxchg
    if opcode & 1:
        return pre + bytes((0x0F, opcode)) + mrm(rng.choice(R32), rng.choice(R32))
    return bytes((0x0F, opcode)) + mrm(rng.randrange(8), rng.randrange(8))


def g_single(rng):
    return rng.choice((b"\x99", b"\x98", b"\x66\x98", b"\x66\x99", b"\x9f", b"\x9e", b"\xf8", b"\xf9", b"\xf5",
                       b"\x90", b"\x0f\x1f\xc0", b"\x66\x90"))


GENERATORS = (g_alu, g_alu, g_alu, g_test, g_group3, g_group3, g_incdec, g_shift, g_shift, g_shift, g_double_shift,
              g_imul, g_extend, g_mov, g_lea, g_cond, g_cond, g_bit, g_bit, g_exchange, g_single)


def condition_vectors() -> list[tuple[bytes, list[int], int]]:
    """Every condition code in SETcc, CMOVcc and Jcc under every combination of CF, PF, ZF, SF and OF.

    The random vectors reach each of the 48 instructions only a few times, so
    one wrong entry in a condition table could pass them by chance.
    """
    out = []
    regs = [0x11111100, 0x22222222, 0x33333333, 0x44444444, 0x66666666, 0x77777777]
    for cc in range(16):
        for bits in range(32):
            eflags = 0x202 | (bits & 1) | ((bits >> 1 & 1) << 2) | ((bits >> 2 & 1) << 6) | ((bits >> 3 & 1) << 7) \
                | ((bits >> 4 & 1) << 11)
            for code in (bytes((0x0F, 0x90 | cc, 0xC0)),         # setcc al
                         bytes((0x0F, 0x40 | cc, 0xC1)),         # cmovcc eax, ecx
                         bytes((0x70 | cc, 0x02, 0xB0, 0x01))):  # jcc over "mov al, 1"
                out.append((code, regs, eflags))
    return out


def packed_flags(eflags: int) -> int:
    """EFLAGS image -> the LAHF/SETO form lift_flagtest --exec takes and prints."""
    return ((eflags & 0xD5) << 8) | ((eflags >> 11) & 1)


def stage_vectors(c: Checker, args, report: dict) -> None:
    rng = random.Random(0x11F7)
    plan = []
    for n in range(args.vectors):
        made = GENERATORS[n % len(GENERATORS)](rng)
        code, fix = made if isinstance(made, tuple) else (made, {})
        regs = [value(rng) for _ in range(6)]
        for index, v in fix.items():
            regs[index] = v
        plan.append((code, regs, 0x202 | (rng.getrandbits(12) & STATUS_FLAGS)))
    plan += condition_vectors()
    synth = Synth("vectors", size=0x10000 + 0x60 * len(plan) + 0x10000)
    vectors, trials = [], {}
    for n, (code, regs, eflags) in enumerate(plan):
        prologue = b"".join(bytes((0xB8 | r,)) + struct.pack("<I", v) for r, v in zip(R32, regs))
        prologue += b"\x68" + struct.pack("<I", eflags) + b"\x9d"                 # push imm32; popfd
        body = prologue + code + b"\x9c\x5d\xc3"                                  # pushfd; pop ebp; ret
        f = synth.fn(f"v{n}", "")
        f.size = len(body)
        synth.put(f.addr, body)
        synth.cursor = (f.addr + f.size + 16) & ~15
        vectors.append((f.addr, f.addr + len(prologue), code, regs, eflags))
        trials[f.addr] = [(1, FAST, 0)]
    WORK.mkdir(parents=True, exist_ok=True)
    synth.path.write_bytes(synth.buf)

    vec_file = WORK / "vectors.txt"
    vec_file.write_text("".join(
        f"{code.hex()} {' '.join(f'{v:x}' for v in regs)} {packed_flags(eflags):x}\n"
        for _, _, code, regs, eflags in vectors), encoding="ascii", newline="\n")
    host = run([flagtest_exe(), "--exec", vec_file])
    host_lines = host.stdout.split("\n")
    if not c.eq("host executions", (host.returncode, len(host_lines) - 1), (0, len(vectors))):
        return

    traces, batch, _ = run_traced(c, "vectors", synth, trials, None)
    unsupported = [u for f in batch.functions.values() for u in f.unsupported]
    c.eq("vector instructions the lifter refused", [f"{m} {raw}" for _, m, raw, _ in unsupported][:10], [])
    faults = 0
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    for (entry, insn_addr, code, regs, eflags), line, tr in zip(vectors, host_lines, traces):
        text = "; ".join(f"{i.mnemonic} {i.op_str}".strip() for i in md.disasm(code, insn_addr))
        what = f"vector {code.hex()} ({text}) regs {' '.join(f'{v:x}' for v in regs)} eflags {eflags:x}"
        term = tr["term"]
        if term is None:
            c.ok(f"{what}: trial has a terminal (status {tr['end']['status']})", False)
            continue
        got = [term["regs"][r] for r in R32]
        if line.strip() == "FAULT":
            faults += 1
            c.eq(f"{what}: divide error", (term["kind"], term["a"], term["b"], got), (T_EXC, insn_addr, X_DIV, regs))
            continue
        fields = [int(v, 16) for v in line.split()]
        want_flags = fields[6]
        c.eq(f"{what}: terminal", (term["kind"], term["a"]), (T_LEAVE, SENTINEL))
        c.eq(f"{what}: registers", " ".join(f"{v:08x}" for v in got), " ".join(f"{v:08x}" for v in fields[:6]))
        c.eq(f"{what}: flags", packed_flags(term["regs"][5]), want_flags)
    report["vectors"] = len(vectors)
    report["vector_divide_errors"] = faults
    print(f"  {len(vectors)} instruction vectors against the host ({faults} divide errors)")


# ---- stage: synthetic ------------------------------------------------------------------------


class Suite:
    def __init__(self, name: str, min_thunks: int = 0) -> None:
        self.synth = Synth(name)
        self.min_thunks = min_thunks
        self.cases = []  # (fn, seed, mode, budget, expectations)

    def fn(self, name: str, text: str, **kw) -> Fn:
        return self.synth.fn(name, text, **kw)

    def expect(self, f: Fn, *, seed: int = 1, mode: int = FAST, budget: int = 0, **exp) -> None:
        self.cases.append((f, seed, mode, budget, exp))

    def run(self, c: Checker, env: Path | None, teb: bytes | None) -> None:
        self.synth.finish(c)
        trials: dict[int, list] = {}
        for f, seed, mode, budget, _ in self.cases:
            trials.setdefault(f.addr, []).append((seed, mode, budget))
        traces, batch, cov = run_traced(c, self.synth.name, self.synth, trials, env, cov=True)
        if not traces:
            return
        for info in batch.functions.values():
            c.eq(f"{self.synth.name} {info.entry:x}: untranslated instructions", info.unsupported, [])
        self.check_thunks(c, batch)
        by_key = collections.defaultdict(list)
        for tr in traces:
            by_key[(tr["entry"], tr["seed"], tr["mode"])].append(tr)
        cov_by_key = collections.defaultdict(list)
        for row in cov:
            if row[0] == "T":  # T entry seed mode insns n_covered bitmap
                cov_by_key[(int(row[1], 16), int(row[2], 16), int(row[3]))].append(
                    (int(row[4]), row[6] if len(row) > 6 else ""))
        for f, seed, mode, budget, exp in self.cases:
            key = (f.addr, seed, mode)
            self.check(c, f, seed, mode, budget, exp, by_key[key].pop(0), cov_by_key[key].pop(0), teb)

    def check_thunks(self, c: Checker, batch) -> None:
        """Every thunk of the batch must be straight-line x64 code ending in ret that never names rsp."""
        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        text = (batch.out_dir / "batch.c").read_text()
        thunks = re.findall(r"LIFT_THUNK\((\w+)\) = \{([^}]*)\};", text)
        c.ok(f"{self.synth.name}: batch has at least {self.min_thunks} thunks", len(thunks) >= self.min_thunks)
        for name, body in thunks:
            code = bytes(int(b, 16) for b in body.split(","))
            insns = list(md.disasm(code, 0))
            c.eq(f"thunk {name}: decodes completely", sum(i.size for i in insns), len(code))
            c.eq(f"thunk {name}: ends in ret", insns[-1].mnemonic if insns else "", "ret")
            c.ok(f"thunk {name}: leaves rsp alone", not any("sp" in i.op_str for i in insns))
            c.ok(f"thunk {name}: is straight-line", not any(i.mnemonic[0] == "j" or i.mnemonic == "call" for i in insns))

    def check(self, c: Checker, f: Fn, seed: int, mode: int, budget: int, exp: dict, tr: dict, cov: tuple, teb) -> None:
        what = f"{self.synth.name}/{f.name} seed {seed:x} mode {mode} budget {budget}"
        end, term = tr["end"], tr["term"]
        insns, cov = cov
        if not c.eq(f"{what}: status", end["status"], exp.get("status", S_OK)) or end["status"] != S_OK:
            return
        for key in ("kind", "a", "b"):
            if key in exp:
                c.eq(f"{what}: terminal {key}", term[key], exp[key])
        # The result line carries the step count in step mode only; the
        # coverage file has the number of completed instructions in both.
        c.eq(f"{what}: reported steps", end["steps"], insns if mode == STEP else 0)
        if "steps" in exp:
            c.eq(f"{what}: steps", insns, exp["steps"])
        if "df" in exp:
            c.eq(f"{what}: df", term["df"], exp["df"])
        for name, want in exp.get("regs", {}).items():
            c.eq(f"{what}: {name}", term["regs"][REGS.index(name)], want & M32)
        if "mem" in exp:
            want = {}
            for addr, data in exp["mem"].items():
                for i, b in enumerate(data):
                    if b != self.synth.pristine(seed, addr + i, teb):
                        want[addr + i] = b
            c.eq(f"{what}: changed memory", {f"{a:x}": b for a, b in sorted(tr["mem"].items())},
                 {f"{a:x}": b for a, b in sorted(want.items())})
        if "calls" in exp or "insns" in exp:
            calls = [e for e in tr["events"] if e["type"] == "call"]
            insns = [(e["kind"], e["addr"]) for e in tr["events"] if e["type"] == "insn"]
            c.eq(f"{what}: stubbed instructions", insns, exp.get("insns", []))
            c.eq(f"{what}: call events", len(calls), len(exp.get("calls", [])))
            for n, (got, want) in enumerate(zip(calls, exp.get("calls", []))):
                c.eq(f"{what}: call {n} target/site", (got["target"], got["site"]), (want["target"], want["site"]))
                if "stack" in want:
                    c.eq(f"{what}: call {n} stack", got["stack"][:len(want["stack"])], want["stack"])
                for name, v in want.get("regs", {}).items():
                    c.eq(f"{what}: call {n} {name}", got["regs"][REGS.index(name)], v & M32)
        for key, want in exp.get("fx", {}).items():
            fx = tr["fx"]
            if key in ("fcw", "fsw"):
                got = struct.unpack_from("<H", fx, 0 if key == "fcw" else 2)[0]
            elif key == "ftw":
                got = fx[4]
            elif key == "mxcsr":
                got = struct.unpack_from("<I", fx, 24)[0]
            elif key.startswith("st"):
                got, want = bytes(fx[32 + 16 * int(key[2:]):42 + 16 * int(key[2:])]).hex(), want.replace(" ", "")
            else:
                got, want = bytes(fx[160 + 16 * int(key[3:]):176 + 16 * int(key[3:])]).hex(), want.replace(" ", "")
            c.eq(f"{what}: {key}", got, want)
        if "ymmh" in exp:  # register index -> hex of its upper half; the function must have VEX code
            if c.ok(f"{what}: the trace has the YMM upper halves", tr["ymmh"] is not None):
                for n, want in exp["ymmh"].items():
                    c.eq(f"{what}: ymmh{n}", bytes(tr["ymmh"][16 * n:16 * n + 16]).hex(), want.replace(" ", ""))
        if "covered" in exp:
            bits = bytes.fromhex(cov)
            got = [k for k in range(len(f.lines)) if bits[k // 8] >> (k % 8) & 1]
            c.eq(f"{what}: covered instructions", got, sorted(f.index_of(x) if isinstance(x, str) else x for x in exp["covered"]))
        if mode == STEP and tr["step_lines"]:
            c.eq(f"{what}: step trace numbering", [n for n, _ in tr["step_lines"]], list(range(len(tr["step_lines"]))))


def le32(*values: int) -> bytes:
    return b"".join(struct.pack("<I", v & M32) for v in values)


def f32(value: float) -> bytes:
    return struct.pack("<f", value)


def build_core_suite() -> Suite:
    """Integer, control-flow, memory, event and step-mode behaviour (run with the model environment)."""
    s = Suite("core")
    seed = 1
    gpr = init_gpr(seed)

    f = s.fn("arith_ret", """
        31 c9             | xor ecx, ecx
        b8 78 56 34 12    | mov eax, 0x12345678
        05 88 a9 cb ed    | add eax, 0xedcba988
        0f 94 c1          | sete cl
        0f 92 c5          | setb ch
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, b=0, steps=6, mem={}, calls=[], covered=range(6),
             regs={"eax": 0, "ecx": 0x0101, "esp": STACK_TOP + 4, "ebx": gpr[3], "esi": gpr[6], "edi": gpr[7]},
             fx={"fcw": 0x027F, "fsw": 0, "ftw": 0, "mxcsr": 0x1F80, "xmm3": bytes(init_fx(seed)[208:224]).hex()})

    f = s.fn("ret_imm", "c2 08 00 | ret 8")
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=1, regs={"esp": STACK_TOP + 12, "eax": gpr[0]})

    f = s.fn("mem_rw", """
        bf 00 00 00 30          | mov edi, 0x30000000
        c7 07 44 33 22 11       | mov dword ptr [edi], 0x11223344
        66 c7 47 06 cd ab       | mov word ptr [edi + 6], 0xabcd
        c6 47 09 7f             | mov byte ptr [edi + 9], 0x7f
        8b 07                   | mov eax, dword ptr [edi]
        0f b7 5f 06             | movzx ebx, word ptr [edi + 6]
        0f be 4f 09             | movsx ecx, byte ptr [edi + 9]
        8d 54 87 10             | lea edx, [edi + eax*4 + 0x10]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=9,
             regs={"eax": 0x11223344, "ebx": 0xABCD, "ecx": 0x7F, "edx": 0x7488CD20},
             mem={0x30000000: le32(0x11223344), 0x30000006: b"\xcd\xab", 0x30000009: b"\x7f"})

    f = s.fn("straddle", """
        c7 05 fe 0f 00 30 dd cc bb aa   | mov dword ptr [0x30000ffe], 0xaabbccdd
        a1 fe 0f 00 30                  | mov eax, dword ptr [0x30000ffe]
        66 8b 1d ff 0f 00 30            | mov bx, word ptr [0x30000fff]
        c3                              | ret
    """)
    s.expect(f, kind=T_LEAVE, regs={"eax": 0xAABBCCDD, "ebx": (gpr[3] & 0xFFFF0000) | 0xBBCC},
             mem={0x30000FFE: le32(0xAABBCCDD)})

    f = s.fn("frame", """
        55                      | push ebp
        89 e5                   | mov ebp, esp
        83 ec 10                | sub esp, 0x10
        c7 45 fc 2a 00 00 00    | mov dword ptr [ebp - 4], 0x2a
        8b 45 fc                | mov eax, dword ptr [ebp - 4]
        c9                      | leave
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=7, regs={"eax": 0x2A, "ebp": gpr[5], "esp": STACK_TOP + 4},
             mem={STACK_TOP - 4: le32(gpr[5]), STACK_TOP - 8: le32(0x2A)})

    f = s.fn("stack_forms", """
        68 44 33 22 11          | push 0x11223344
        6a ff                   | push -1
        66 6a 05                | push 5
        66 5b                   | pop bx
        59                      | pop ecx
        8f 04 24                | pop dword ptr [esp]
        9c                      | pushfd
        58                      | pop eax
        c3                      | ret
    """)
    # pop [esp] stores the popped dword at the new top of stack, which the ret then takes.
    s.expect(f, kind=T_LEAVE, a=0x11223344, steps=9,
             regs={"ecx": 0xFFFFFFFF, "ebx": (gpr[3] & 0xFFFF0000) | 5, "eax": 0x202, "esp": STACK_TOP + 4},
             mem={STACK_TOP - 4: le32(0x202), STACK_TOP - 8: le32(0xFFFFFFFF), STACK_TOP - 10: b"\x05\x00",
                  STACK_TOP: le32(0x11223344)})

    # POPFD can set the ID flag (bit 21), and PUSHFD shows it.
    f = s.fn("flags_id_bit", """
        68 02 02 20 00          | push 0x200202
        9d                      | popfd
        9c                      | pushfd
        58                      | pop eax
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=5, df=0, regs={"eax": 0x200202, "esp": STACK_TOP + 4},
             mem={STACK_TOP - 4: le32(0x200202)})

    # push esp stores the value ESP had before the push, and an ESP-relative
    # source is addressed with that value too.
    f = s.fn("push_esp_forms", """
        54                      | push esp
        ff 34 24                | push dword ptr [esp]
        ff 74 24 04             | push dword ptr [esp + 4]
        58                      | pop eax
        5b                      | pop ebx
        59                      | pop ecx
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=7,
             regs={"eax": STACK_TOP, "ebx": STACK_TOP, "ecx": STACK_TOP, "esp": STACK_TOP + 4},
             mem={STACK_TOP - 4: le32(STACK_TOP), STACK_TOP - 8: le32(STACK_TOP), STACK_TOP - 12: le32(STACK_TOP)})

    # ---- faults leave the pre-instruction state --------------------------------------
    f = s.fn("fault_rmw", """
        b8 01 00 00 00    | mov eax, 1
        bb 00 00 00 70    | mov ebx, 0x70000000
        @f: 01 03         | add dword ptr [ebx], eax
        c3                | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x70000000, steps=2, regs={"eax": 1, "esp": STACK_TOP}, mem={},
             covered=[0, 1, 2])

    f = s.fn("fault_push", """
        bc 00 00 00 20    | mov esp, 0x20000000
        @f: 50            | push eax
        c3                | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x1FFFFFFC, steps=1, regs={"esp": 0x20000000}, mem={})

    f = s.fn("fault_straddle", """
        b8 44 33 22 11          | mov eax, 0x11223344
        @f: a3 fe ff ff 5f      | mov dword ptr [0x5ffffffe], eax
        c3                      | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x60000000, steps=1, mem={})

    f = s.fn("fault_pop_mem", """
        bb 00 00 00 70    | mov ebx, 0x70000000
        @f: 8f 03         | pop dword ptr [ebx]
        c3                | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x70000000, steps=1, regs={"esp": STACK_TOP}, mem={})

    f = s.fn("fault_xchg", """
        b9 05 00 00 00    | mov ecx, 5
        bb fe ff ff 5f    | mov ebx, 0x5ffffffe
        @f: 87 0b         | xchg dword ptr [ebx], ecx
        c3                | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x60000000, regs={"ecx": 5}, mem={})

    f = s.fn("fault_low", """
        31 c0             | xor eax, eax
        @f: 8b 40 08      | mov eax, dword ptr [eax + 8]
        c3                | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=8, steps=1, regs={"eax": 0})

    f = s.fn("fault_ret", """
        bc 00 00 00 70    | mov esp, 0x70000000
        @f: c3            | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x70000000, steps=1, regs={"esp": 0x70000000})

    # A conditional move reads its memory source whether or not it moves.
    f = s.fn("fault_cmov_not_taken", """
        31 c0             | xor eax, eax
        bb 00 00 00 70    | mov ebx, 0x70000000
        @f: 0f 45 03      | cmovne eax, dword ptr [ebx]
        c3                | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x70000000, steps=2, regs={"eax": 0})

    f = s.fn("foreign", """
        @f: a1 00 00 40 00    | mov eax, dword ptr [0x400000]
        c3                    | ret
    """)
    s.expect(f, status=S_FOREIGN)

    f = s.fn("addr16", """
        bb 78 56 34 12    | mov ebx, 0x12345678
        @f: 67 8b 07      | mov eax, dword ptr [bx]
        c3                | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x5678, steps=1)

    # ---- string instructions ----------------------------------------------------------
    f = s.fn("rep_movs_fault", """
        be f8 ff ff 5f    | mov esi, 0x5ffffff8
        bf 00 00 00 30    | mov edi, 0x30000000
        b9 04 00 00 00    | mov ecx, 4
        @f: f3 a5         | rep movsd dword ptr es:[edi], dword ptr [esi]
        c3                | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x60000000, steps=5,
             regs={"ecx": 2, "esi": 0x60000000, "edi": 0x30000008},
             mem={0x30000000: le32(fill_dword(seed, 0x5FFFFFF8), fill_dword(seed, 0x5FFFFFFC))})

    # A faulting store leaves ESI, EDI and ECX as they were before that iteration.
    f = s.fn("rep_movs_store_fault", """
        be 00 04 00 30    | mov esi, 0x30000400
        bf f8 ff ff 5f    | mov edi, 0x5ffffff8
        b9 04 00 00 00    | mov ecx, 4
        @f: f3 a5         | rep movsd dword ptr es:[edi], dword ptr [esi]
        c3                | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x60000000, steps=5,
             regs={"ecx": 2, "esi": 0x30000408, "edi": 0x60000000},
             mem={0x5FFFFFF8: le32(fill_dword(seed, 0x30000400), fill_dword(seed, 0x30000404))})

    f = s.fn("rep_movs_down", """
        fd                | std
        be 08 04 00 30    | mov esi, 0x30000408
        bf 08 05 00 30    | mov edi, 0x30000508
        b9 03 00 00 00    | mov ecx, 3
        f3 a5             | rep movsd dword ptr es:[edi], dword ptr [esi]
        a4                | movsb byte ptr es:[edi], byte ptr [esi]
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=9, df=1, regs={"esi": 0x300003FB, "edi": 0x300004FB, "ecx": 0},
             mem={0x30000500: le32(*(fill_dword(seed, 0x30000400 + 4 * k) for k in range(3))),
                  0x300004FC: le32(fill_dword(seed, 0x300003FC))[:1]})

    f = s.fn("strings_down", """
        fd                      | std
        be 10 04 00 30          | mov esi, 0x30000410
        bf 10 04 00 30          | mov edi, 0x30000410
        ad                      | lodsd eax, dword ptr [esi]
        af                      | scasd eax, dword ptr es:[edi]
        a7                      | cmpsd dword ptr [esi], dword ptr es:[edi]
        fc                      | cld
        ab                      | stosd dword ptr es:[edi], eax
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=9, df=0,
             regs={"eax": fill_dword(seed, 0x30000410), "esi": 0x30000408, "edi": 0x3000040C},
             mem={0x30000408: le32(fill_dword(seed, 0x30000410))})

    f = s.fn("rep_stos_down", """
        fd                | std
        bf 0c 00 00 30    | mov edi, 0x3000000c
        b8 dd cc bb aa    | mov eax, 0xaabbccdd
        b9 03 00 00 00    | mov ecx, 3
        f3 ab             | rep stosd dword ptr es:[edi], eax
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=8, df=1, regs={"edi": 0x30000000, "ecx": 0},
             mem={0x30000004: le32(0xAABBCCDD) * 3})

    f = s.fn("strlen", """
        bf 00 01 00 30          | mov edi, 0x30000100
        c7 07 61 62 63 64       | mov dword ptr [edi], 0x64636261
        c7 47 04 65 00 66 67    | mov dword ptr [edi + 4], 0x67660065
        30 c0                   | xor al, al
        b9 ff ff ff ff          | mov ecx, 0xffffffff
        f2 ae                   | repne scasb al, byte ptr es:[edi]
        f7 d1                   | not ecx
        49                      | dec ecx
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=14, regs={"ecx": 5, "edi": 0x30000106})

    f = s.fn("memcmp", """
        31 c0                   | xor eax, eax
        be 00 02 00 30          | mov esi, 0x30000200
        bf 00 03 00 30          | mov edi, 0x30000300
        c7 06 41 42 43 44       | mov dword ptr [esi], 0x44434241
        c7 07 41 42 58 44       | mov dword ptr [edi], 0x44584241
        b9 04 00 00 00          | mov ecx, 4
        f3 a6                   | repe cmpsb byte ptr [esi], byte ptr es:[edi]
        0f 97 c0                | seta al
        0f 92 c4                | setb ah
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=12, regs={"eax": 0x0100, "ecx": 1, "esi": 0x30000203, "edi": 0x30000303})

    f = s.fn("rep_zero", """
        31 c9             | xor ecx, ecx
        f3 a4             | rep movsb byte ptr es:[edi], byte ptr [esi]
        f3 ab             | rep stosd dword ptr es:[edi], eax
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=4, mem={}, regs={"esi": gpr[6], "edi": gpr[7]})

    f = s.fn("lods", """
        be 00 04 00 30          | mov esi, 0x30000400
        c7 06 78 56 34 12       | mov dword ptr [esi], 0x12345678
        31 c0                   | xor eax, eax
        ac                      | lodsb al, byte ptr [esi]
        66 ad                   | lodsw ax, word ptr [esi]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, regs={"eax": 0x3456, "esi": 0x30000403})

    f = s.fn("movs_single", """
        be 00 04 00 30          | mov esi, 0x30000400
        bf 00 05 00 30          | mov edi, 0x30000500
        c7 06 78 56 34 12       | mov dword ptr [esi], 0x12345678
        a5                      | movsd dword ptr es:[edi], dword ptr [esi]
        66 a5                   | movsw word ptr es:[edi], word ptr [esi]
        a4                      | movsb byte ptr es:[edi], byte ptr [esi]
        c3                      | ret
    """)
    tail = le32(fill_dword(seed, 0x30000404))
    s.expect(f, kind=T_LEAVE, steps=7, regs={"esi": 0x30000407, "edi": 0x30000507},
             mem={0x30000400: le32(0x12345678), 0x30000500: le32(0x12345678) + tail[:3]})

    # ---- control flow and events --------------------------------------------------------
    f = s.fn("inbody_call", """
        e8 {rel32:@L}           | call {@L}
        c3                      | ret
        @L: b8 05 00 00 00      | mov eax, 5
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=4, calls=[], regs={"eax": 5, "esp": STACK_TOP + 4},
             mem={STACK_TOP - 4: le32(f.addr + 5)}, covered=[0, 1, 2, 3])

    callee = s.fn("callee_stdcall_fp", "c2 08 00 | ret 8", pop_bytes=8, fp_ret=True)
    f = s.fn("call_events", """
        bf 00 05 00 30          | mov edi, 0x30000500
        68 22 22 00 00          | push 0x2222
        68 11 11 00 00          | push 0x1111
        e8 {rel32:callee_stdcall_fp} | call {callee_stdcall_fp}
        @r1: d9 1f              | fstp dword ptr [edi]
        89 c6                   | mov esi, eax
        ff d1                   | call ecx
        @r2: c3                 | ret
    """)
    for sd in (1, 2, 3):
        stub0, stub1 = stub_call_regs(sd, 0), stub_call_regs(sd, 1)
        stack0 = [0x1111, 0x2222, SENTINEL] + [fill_dword(sd, STACK_TOP + 4 * k) for k in range(1, 6)]
        stack1 = [SENTINEL] + [fill_dword(sd, STACK_TOP + 4 * k) for k in range(1, 8)]
        s.expect(f, seed=sd, kind=T_LEAVE, a=SENTINEL, steps=8,
                 calls=[{"target": callee.addr, "site": f.at("@r1"), "stack": stack0,
                         "regs": {"esp": STACK_TOP - 12, "edi": 0x30000500, "eax": init_gpr(sd)[0]}},
                        {"target": stub0[1], "site": f.at("@r2"), "stack": stack1,
                         "regs": {"esp": STACK_TOP - 4, "esi": stub0[0], "ecx": stub0[1], "edx": stub0[2]}}],
                 regs={"eax": stub1[0], "ecx": stub1[1], "edx": stub1[2], "esi": stub0[0], "esp": STACK_TOP + 4},
                 mem={0x30000500: f32(stub_call_st0(sd, 0)), STACK_TOP - 4: le32(f.at("@r2")),
                      STACK_TOP - 8: le32(0x1111), STACK_TOP - 12: le32(f.at("@r1"))},
                 fx={"ftw": 0, "fsw": 0})

    # call [esp + n] takes its target from the stack as it was before the return address went on.
    f = s.fn("call_esp_slot", """
        68 {abs32:callee_stdcall_fp}    | push {callee_stdcall_fp}
        6a 07                           | push 7
        ff 54 24 04                     | call dword ptr [esp + 4]
        @r: 83 c4 08                    | add esp, 8
        c3                              | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=5, regs={"esp": STACK_TOP + 4},
             calls=[{"target": callee.addr, "site": f.at("@r"), "stack": [7, callee.addr, SENTINEL]}])

    f = s.fn("tail_jmp", "e9 {rel32:callee_stdcall_fp} | jmp {callee_stdcall_fp}")
    s.expect(f, kind=T_LEAVE, a=callee.addr, steps=1, calls=[], regs={"esp": STACK_TOP})

    f = s.fn("jump_table", """
        b8 01 00 00 00              | mov eax, 1
        ff 24 85 {abs32:JT}         | jmp dword ptr [eax*4 + {JT}]
        @c0: bb 0a 00 00 00         | mov ebx, 0xa
        c3                          | ret
        @c1: bb 0b 00 00 00         | mov ebx, 0xb
        c3                          | ret
    """)
    s.synth.table("JT", [f.at("@c0"), f.at("@c1")])
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=4, regs={"ebx": 0xB}, covered=[0, 1, 4, 5])

    # A body in two ranges. The jump at the end of the first range is not taken,
    # so control runs off that range: the trial ends at the address behind it
    # and the second range, which follows in the generated C, does not run.
    f = s.fn("split_body", """
        b8 01 00 00 00              | mov eax, 1
        85 c0                       | test eax, eax
        74 {rel8:split_body_tail}   | je {split_body_tail}
    """)
    s.fn("split_body_tail", """
        b8 02 00 00 00              | mov eax, 2
        c3                          | ret
    """, chunk_of=f)
    s.expect(f, kind=T_LEAVE, a=f.addr + f.size, b=0, steps=3, regs={"eax": 1, "esp": STACK_TOP}, covered=[0, 1, 2])
    f = s.fn("split_body_taken", """
        31 c0                           | xor eax, eax
        74 {rel8:split_body_taken_tail} | je {split_body_taken_tail}
    """)
    s.fn("split_body_taken_tail", """
        b8 02 00 00 00              | mov eax, 2
        c3                          | ret
    """, chunk_of=f)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=4, regs={"eax": 2, "esp": STACK_TOP + 4})

    f = s.fn("stubbed_insns", """
        0f a2             | cpuid
        89 c6             | mov esi, eax
        @t: 0f 31         | rdtsc
        c3                | ret
    """)
    first, second = stub_insn_regs(seed, 0), stub_insn_regs(seed, 1)
    s.expect(f, kind=T_LEAVE, steps=4, insns=[(1, f.addr), (2, f.at("@t"))],
             regs={"eax": second[0], "edx": second[3], "ebx": first[1], "ecx": first[2], "esi": first[0]})

    f = s.fn("trap", """
        90                | nop
        @f: cd 2e         | int 0x2e
        c3                | ret
    """)
    s.expect(f, kind=T_EXC, a=f.at("@f"), b=X_TRAP, steps=1, insns=[])
    for name, code, text, cls in (("int3", "cc", "int3", X_BKPT), ("ud2", "0f 0b", "ud2", X_ILL), ("hlt", "f4", "hlt", X_PRIV)):
        f = s.fn(name, f"90 | nop\n @f: {code} | {text}\n c3 | ret")
        s.expect(f, kind=T_EXC, a=f.at("@f"), b=cls, steps=1, regs={"esp": STACK_TOP})

    f = s.fn("div_zero", """
        b8 0a 00 00 00    | mov eax, 0xa
        31 d2             | xor edx, edx
        31 c9             | xor ecx, ecx
        @f: f7 f1         | div ecx
        c3                | ret
    """)
    s.expect(f, kind=T_EXC, a=f.at("@f"), b=X_DIV, steps=3, regs={"eax": 10, "edx": 0})

    f = s.fn("idiv_overflow", """
        b8 00 00 00 80    | mov eax, 0x80000000
        ba ff ff ff ff    | mov edx, 0xffffffff
        b9 ff ff ff ff    | mov ecx, 0xffffffff
        @f: f7 f9         | idiv ecx
        c3                | ret
    """)
    s.expect(f, kind=T_EXC, a=f.at("@f"), b=X_DIV, regs={"eax": 0x80000000, "edx": 0xFFFFFFFF})

    f = s.fn("bit_and_atomic", """
        31 db                   | xor ebx, ebx
        bf 00 0d 00 30          | mov edi, 0x30000d00
        c7 07 01 00 00 00       | mov dword ptr [edi], 1
        b8 20 00 00 00          | mov eax, 0x20
        0f ab 07                | bts dword ptr [edi], eax
        0f 92 c3                | setb bl
        b9 05 00 00 00          | mov ecx, 5
        87 0f                   | xchg dword ptr [edi], ecx
        f0 0f c1 0f             | lock xadd dword ptr [edi], ecx
        b8 06 00 00 00          | mov eax, 6
        ba 09 00 00 00          | mov edx, 9
        f0 0f b1 17             | lock cmpxchg dword ptr [edi], edx
        c3                      | ret
    """)
    word1 = fill_dword(seed, 0x30000D04)
    s.expect(f, kind=T_LEAVE, steps=13, regs={"ebx": word1 & 1, "ecx": 5, "eax": 6, "edx": 9},
             mem={0x30000D00: le32(9, word1 | 1)})

    # ---- FS and the TEB page --------------------------------------------------------------
    f = s.fn("fs_access", """
        b9 44 33 22 11              | mov ecx, 0x11223344
        64 a1 18 00 00 00           | mov eax, dword ptr fs:[0x18]
        64 8b 1d 30 00 00 00        | mov ebx, dword ptr fs:[0x30]
        64 89 0d 00 07 00 00        | mov dword ptr fs:[0x700], ecx
        64 8b 35 00 07 00 00        | mov esi, dword ptr fs:[0x700]
        8d 78 04                    | lea edi, [eax + 4]
        8b 3f                       | mov edi, dword ptr [edi]
        c3                          | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=8, regs={"eax": MODEL_TEB, "ebx": 0x5FC00000, "esi": 0x11223344, "edi": ARENA_HI},
             mem={MODEL_TEB + 0x700: le32(0x11223344)})

    # Segment registers read as the selectors of a 32-bit thread on 64-bit Windows.
    f = s.fn("segment_read", """
        8c d8             | mov eax, ds
        8c cb             | mov ebx, cs
        66 8c e1          | mov cx, fs
        bf 00 0e 00 30    | mov edi, 0x30000e00
        8c 17             | mov word ptr [edi], ss
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=6, regs={"eax": 0x2B, "ebx": 0x23, "ecx": (gpr[1] & 0xFFFF0000) | 0x53},
             mem={0x30000E00: b"\x2b\x00"})

    # ---- step mode --------------------------------------------------------------------------
    f = s.fn("loop", """
        b9 03 00 00 00    | mov ecx, 3
        @L: 49            | dec ecx
        @J: 75 {rel8:@L}  | jne {@L}
        @R: c3            | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=8, regs={"ecx": 0})
    s.expect(f, mode=STEP, budget=100, kind=T_LEAVE, a=SENTINEL, steps=8)
    s.expect(f, mode=STEP, budget=8, kind=T_LEAVE, a=SENTINEL, steps=8)
    s.expect(f, mode=STEP, budget=7, kind=T_STEP, a=f.at("@R"), b=0, steps=7, regs={"ecx": 0, "esp": STACK_TOP})
    s.expect(f, mode=STEP, budget=4, kind=T_STEP, a=f.at("@J"), steps=4, regs={"ecx": 1})
    s.expect(f, mode=STEP, budget=1, kind=T_STEP, a=f.at("@L"), steps=1, regs={"ecx": 3})
    # The budget is looked at after a step, so a budget of 0 behaves like 1.
    s.expect(f, mode=STEP, budget=0, kind=T_STEP, a=f.at("@L"), steps=1, regs={"ecx": 3})

    f = s.fn("rep_steps", """
        bf 00 06 00 30    | mov edi, 0x30000600
        b9 05 00 00 00    | mov ecx, 5
        b0 5a             | mov al, 0x5a
        @S: f3 aa         | rep stosb byte ptr es:[edi], al
        @R: c3            | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=9, mem={0x30000600: b"\x5a" * 5})
    s.expect(f, mode=STEP, budget=5, kind=T_STEP, a=f.at("@S"), steps=5, regs={"ecx": 3, "edi": 0x30000602},
             mem={0x30000600: b"\x5a" * 2})
    s.expect(f, mode=STEP, budget=8, kind=T_STEP, a=f.at("@R"), steps=8, regs={"ecx": 0}, mem={0x30000600: b"\x5a" * 5})

    f = s.fn("step_call", """
        e8 {rel32:callee_stdcall_fp}  | call {callee_stdcall_fp}
        @r: c3                        | ret
    """)
    stub0 = stub_call_regs(seed, 0)
    one_call = [{"target": callee.addr, "site": f.at("@r")}]
    # The stub pops the return address and the callee's 8 bytes, so the ret takes the dword at STACK_TOP + 8.
    after = fill_dword(seed, STACK_TOP + 8)
    s.expect(f, mode=STEP, budget=1, kind=T_STEP, a=f.at("@r"), steps=1, calls=one_call,
             regs={"eax": stub0[0], "esp": STACK_TOP + 8}, fx={"ftw": 0x80, "fsw": 0x3800})
    s.expect(f, mode=STEP, budget=2, kind=T_LEAVE, a=after, steps=2, calls=one_call, regs={"esp": STACK_TOP + 12})

    f = s.fn("step_fault", """
        bb 00 00 00 70    | mov ebx, 0x70000000
        @f: 8b 03         | mov eax, dword ptr [ebx]
        c3                | ret
    """)
    s.expect(f, mode=STEP, budget=5, kind=T_FAULT, a=f.at("@f"), b=0x70000000, steps=1)
    return s


def build_fp_suite() -> Suite:
    """x87, MMX and SSE instructions through host thunks."""
    s = Suite("fp", min_thunks=40)
    seed = 1
    gpr = init_gpr(seed)

    f = s.fn("x87_basic", """
        bf 00 07 00 30    | mov edi, 0x30000700
        d9 e8             | fld1
        d9 e8             | fld1
        de c1             | faddp st(1)
        db 1f             | fistp dword ptr [edi]
        d9 e8             | fld1
        d9 5f 04          | fstp dword ptr [edi + 4]
        d9 eb             | fldpi
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=9, mem={0x30000700: le32(2) + f32(1.0)},
             fx={"fcw": 0x027F, "fsw": 0x3800, "ftw": 0x80, "st0": "35c26821a2da0fc90040", "st1": "00" * 10})

    f = s.fn("x87_straddle", """
        d9 e8                   | fld1
        dd 1d fc 0f 00 30       | fstp qword ptr [0x30000ffc]
        dd 05 fc 0f 00 30       | fld qword ptr [0x30000ffc]
        d9 1d 00 20 00 30       | fstp dword ptr [0x30002000]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, mem={0x30000FFC: struct.pack("<d", 1.0), 0x30002000: f32(1.0)}, fx={"ftw": 0, "fsw": 0})

    f = s.fn("x87_fault", """
        d9 e8                   | fld1
        @f: dd 1d fc ff ff 5f   | fstp qword ptr [0x5ffffffc]
        c3                      | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x60000000, steps=1, mem={}, fx={"ftw": 0x80, "fsw": 0x3800})

    # Only the first half of the operand is readable.
    f = s.fn("x87_load_fault", """
        @f: dd 05 fc ff ff 5f   | fld qword ptr [0x5ffffffc]
        c3                      | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x60000000, steps=0, fx={"ftw": 0, "fsw": 0})

    f = s.fn("x87_compare", """
        31 c0             | xor eax, eax
        d9 e8             | fld1
        d9 ee             | fldz
        df f1             | fcompi st(1)
        0f 92 c0          | setb al
        0f 94 c4          | sete ah
        dd d8             | fstp st(0)
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, regs={"eax": 0x0001}, fx={"ftw": 0, "fsw": 0})

    f = s.fn("x87_status", """
        31 c0             | xor eax, eax
        d9 e8             | fld1
        d9 ee             | fldz
        d8 d1             | fcom st(1)
        df e0             | fnstsw ax
        9b                | wait
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, regs={"eax": 0x3100}, fx={"ftw": 0xC0, "fsw": 0x3100})

    f = s.fn("x87_cmov", """
        d9 e8             | fld1
        d9 ee             | fldz
        f9                | stc
        da c1             | fcmovb st(0), st(1)
        bf 00 07 00 30    | mov edi, 0x30000700
        d9 1f             | fstp dword ptr [edi]
        f8                | clc
        d9 ee             | fldz
        da c1             | fcmovb st(0), st(1)
        d9 5f 04          | fstp dword ptr [edi + 4]
        dd d8             | fstp st(0)
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, mem={0x30000700: f32(1.0) + f32(0.0)}, fx={"ftw": 0})

    f = s.fn("x87_unmasked", """
        bf 00 08 00 30          | mov edi, 0x30000800
        66 c7 07 7b 02          | mov word ptr [edi], 0x27b
        d9 2f                   | fldcw word ptr [edi]
        d9 e8                   | fld1
        d9 ee                   | fldz
        de f9                   | fdivp st(1)
        @w: d9 e8               | fld1
        c3                      | ret
    """)
    s.expect(f, kind=T_EXC, a=f.at("@w"), b=X_FP, steps=6, fx={"fcw": 0x027B, "ftw": 0xC0})

    callee = s.fn("callee_fp", "c3 | ret", fp_ret=True)
    f = s.fn("fp_return", """
        bf 00 09 00 30          | mov edi, 0x30000900
        d9 e8                   | fld1
        e8 {rel32:callee_fp}    | call {callee_fp}
        @r: de c1               | faddp st(1)
        d9 1f                   | fstp dword ptr [edi]
        c3                      | ret
    """)
    for sd in (1, 2, 3, 4):
        s.expect(f, seed=sd, kind=T_LEAVE, a=SENTINEL, steps=6, mem={0x30000900: f32(1.0 + stub_call_st0(sd, 0)),
                                                                  STACK_TOP - 4: le32(f.at("@r"))}, fx={"ftw": 0})

    f = s.fn("mmx", """
        b8 03 00 00 00    | mov eax, 3
        0f 6e c0          | movd mm0, eax
        0f fe c0          | paddd mm0, mm0
        0f 7e c3          | movd ebx, mm0
        bf 00 0a 00 30    | mov edi, 0x30000a00
        0f 7f 07          | movq qword ptr [edi], mm0
        0f fe 07          | paddd mm0, qword ptr [edi]
        0f 7e c1          | movd ecx, mm0
        0f 77             | emms
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, regs={"ebx": 6, "ecx": 12}, mem={0x30000A00: le32(6, 0)}, fx={"ftw": 0})

    f = s.fn("sse_scalar", """
        31 c9             | xor ecx, ecx
        b8 00 00 80 3f    | mov eax, 0x3f800000
        66 0f 6e c0       | movd xmm0, eax
        b8 00 00 00 40    | mov eax, 0x40000000
        66 0f 6e c8       | movd xmm1, eax
        f3 0f 58 c1       | addss xmm0, xmm1
        66 0f 7e c3       | movd ebx, xmm0
        0f 2f c1          | comiss xmm0, xmm1
        0f 97 c1          | seta cl
        0f 9a c5          | setp ch
        f3 0f 2c f0       | cvttss2si esi, xmm0
        0f 50 e8          | movmskps ebp, xmm0
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=13, regs={"ebx": 0x40400000, "ecx": 1, "esi": 3, "ebp": 0, "edi": gpr[7]},
             fx={"xmm0": "00004040" + "00" * 12, "xmm1": "00000040" + "00" * 12, "mxcsr": 0x1F80,
                 "xmm7": bytes(init_fx(seed)[272:288]).hex()})

    f = s.fn("sse_unordered", """
        31 c9             | xor ecx, ecx
        b8 00 00 c0 7f    | mov eax, 0x7fc00000
        66 0f 6e c0       | movd xmm0, eax
        f9                | stc
        0f 2e c0          | ucomiss xmm0, xmm0
        0f 9a c1          | setp cl
        0f 94 c5          | sete ch
        0f 92 c2          | setb dl
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, regs={"ecx": 0x0101, "edx": (gpr[2] & 0xFFFFFF00) | 1}, fx={"mxcsr": 0x1F80})

    f = s.fn("sse_gprs", """
        b8 01 00 00 00    | mov eax, 1
        66 0f 6e c0       | movd xmm0, eax
        66 0f 7e c1       | movd ecx, xmm0
        41                | inc ecx
        66 0f 6e c9       | movd xmm1, ecx
        66 0f 7e ca       | movd edx, xmm1
        42                | inc edx
        66 0f 6e d2       | movd xmm2, edx
        66 0f 7e d3       | movd ebx, xmm2
        43                | inc ebx
        66 0f 6e db       | movd xmm3, ebx
        66 0f 7e dd       | movd ebp, xmm3
        45                | inc ebp
        66 0f 6e e5       | movd xmm4, ebp
        66 0f 7e e6       | movd esi, xmm4
        46                | inc esi
        66 0f 6e ee       | movd xmm5, esi
        66 0f 7e ef       | movd edi, xmm5
        47                | inc edi
        66 0f 6e f7       | movd xmm6, edi
        66 0f 6e f8       | movd xmm7, eax
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=22,
             regs={"eax": 1, "ecx": 2, "edx": 3, "ebx": 4, "ebp": 5, "esi": 6, "edi": 7, "esp": STACK_TOP + 4},
             fx={f"xmm{n}": le32(v, 0, 0, 0).hex() for n, v in enumerate((1, 2, 3, 4, 5, 6, 7, 1))})

    f = s.fn("sse_memory", """
        b8 44 33 22 11          | mov eax, 0x11223344
        66 0f 6e c0             | movd xmm0, eax
        66 0f 70 c0 00          | pshufd xmm0, xmm0, 0
        bf 00 0b 00 30          | mov edi, 0x30000b00
        0f 29 07                | movaps xmmword ptr [edi], xmm0
        0f 11 05 fa 0f 00 30    | movups xmmword ptr [0x30000ffa], xmm0
        0f 10 0d fa 0f 00 30    | movups xmm1, xmmword ptr [0x30000ffa]
        66 0f 7e cb             | movd ebx, xmm1
        66 0f fe 07             | paddd xmm0, xmmword ptr [edi]
        66 0f 7e c1             | movd ecx, xmm0
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, regs={"ebx": 0x11223344, "ecx": 0x22446688},
             mem={0x30000B00: le32(0x11223344) * 4, 0x30000FFA: le32(0x11223344) * 4})

    f = s.fn("sse_misaligned", """
        bf 01 00 00 30    | mov edi, 0x30000001
        @f: 0f 28 07      | movaps xmm0, xmmword ptr [edi]
        c3                | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0xFFFFFFFF, steps=1, regs={"edi": 0x30000001},
             fx={"xmm0": bytes(init_fx(seed)[160:176]).hex()})

    f = s.fn("sse_misaligned_store", """
        bf 08 00 00 30    | mov edi, 0x30000008
        @f: 66 0f 7f 07   | movdqa xmmword ptr [edi], xmm0
        c3                | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0xFFFFFFFF, steps=1, mem={})

    # Misaligned and unmapped: the alignment fault comes first.
    f = s.fn("sse_misaligned_unmapped", """
        @f: 0f 28 05 01 00 00 70    | movaps xmm0, xmmword ptr [0x70000001]
        c3                          | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0xFFFFFFFF, steps=0)

    f = s.fn("sse_page_fault", """
        @f: 0f 10 05 f8 ff ff 5f    | movups xmm0, xmmword ptr [0x5ffffff8]
        c3                          | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x60000000, steps=0)

    f = s.fn("sse_convert_memory", """
        bf 00 0c 00 30          | mov edi, 0x30000c00
        c7 07 00 00 20 41       | mov dword ptr [edi], 0x41200000
        f3 0f 2c 37             | cvttss2si esi, dword ptr [edi]
        f3 0f 2c 1f             | cvttss2si ebx, dword ptr [edi]
        f3 0f 2a 07             | cvtsi2ss xmm0, dword ptr [edi]
        66 0f 2f 47 02          | comisd xmm0, xmmword ptr [edi + 2]
        f3 0f 2c 3f             | cvttss2si edi, dword ptr [edi]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=8, regs={"esi": 10, "ebx": 10, "edi": 10},
             fx={"xmm0": (struct.pack("<f", float(0x41200000)) + bytes(init_fx(seed)[164:176])).hex()})

    f = s.fn("sse_unmasked", """
        bf 00 0d 00 30          | mov edi, 0x30000d00
        c7 07 80 1d 00 00       | mov dword ptr [edi], 0x1d80
        0f ae 17                | ldmxcsr dword ptr [edi]
        b8 00 00 80 3f          | mov eax, 0x3f800000
        66 0f 6e c0             | movd xmm0, eax
        0f 57 c9                | xorps xmm1, xmm1
        @f: f3 0f 5e c1         | divss xmm0, xmm1
        c3                      | ret
    """)
    s.expect(f, kind=T_EXC, a=f.at("@f"), b=X_FP, steps=6, fx={"xmm0": "0000803f" + "00" * 12, "xmm1": "00" * 16})

    f = s.fn("mxcsr", """
        bf 00 0e 00 30          | mov edi, 0x30000e00
        0f ae 1f                | stmxcsr dword ptr [edi]
        c7 47 04 00 00 01 00    | mov dword ptr [edi + 4], 0x10000
        @f: 0f ae 57 04         | ldmxcsr dword ptr [edi + 4]
        c3                      | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0xFFFFFFFF, steps=3,
             mem={0x30000E00: le32(0x1F80, 0x10000)}, fx={"mxcsr": 0x1F80})

    # The trial after the faulting ones must start from a clean host state again.
    f = s.fn("after_faults", """
        d9 e8             | fld1
        d9 e8             | fld1
        de c1             | faddp st(1)
        bf 00 0f 00 30    | mov edi, 0x30000f00
        d9 1f             | fstp dword ptr [edi]
        0f ae 5f 04       | stmxcsr dword ptr [edi + 4]
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, mem={0x30000F00: f32(2.0) + le32(0x1F80)}, fx={"fcw": 0x027F, "fsw": 0, "ftw": 0})
    return s


def arena(seed: int, addr: int, n: int) -> bytes:
    """Pristine arena bytes."""
    return bytes((fill_dword(seed, (addr + k) & ~3) >> (8 * ((addr + k) & 3))) & 0xFF for k in range(n))


def xor_bytes(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


def pshufd(v: bytes, order: int) -> bytes:
    """PSHUFD/VPSHUFD: within each 16-byte lane, dword j comes from dword (order >> 2j) & 3."""
    out = b""
    for lane in range(0, len(v), 16):
        out += b"".join(v[lane + 4 * ((order >> (2 * j)) & 3):][:4] for j in range(4))
    return out


def permq(v: bytes, order: int) -> bytes:
    """VPERMQ: qword j comes from qword (order >> 2j) & 3."""
    return b"".join(v[8 * ((order >> (2 * j)) & 3):][:8] for j in range(4))


def build_avx_suite() -> Suite:
    """VEX-encoded instructions (the forms of thunks.VEX_FORMS) and the YMM upper halves."""
    s = Suite("avx", min_thunks=40)
    seed = 1
    gpr = init_gpr(seed)
    fx0, hi0 = init_fx(seed), init_ymm_hi(seed)
    lo = [bytes(fx0[160 + 16 * n:176 + 16 * n]) for n in range(8)]
    hi = [hi0[16 * n:16 * n + 16] for n in range(8)]
    ymm = [lo[n] + hi[n] for n in range(8)]
    zero = bytes(16)
    ones = b"\xff" * 16

    def state(**regs: bytes) -> dict:
        """Expectations for whole registers given as ymmN=<32 bytes> (the others keep their initial halves)."""
        want = {n: ymm[n] for n in range(8)}
        want.update({int(name[3:]): value for name, value in regs.items()})
        return {"fx": {f"xmm{n}": v[:16].hex() for n, v in want.items()}, "ymmh": {n: v[16:].hex() for n, v in want.items()}}

    # The initial upper halves are the model's, in every trial, and the store forms see them.
    f = s.fn("ymm_initial", """
        bf 00 01 00 30    | mov edi, 0x30000100
        c5 fe 7f 07       | vmovdqu ymmword ptr [edi], ymm0
        c5 fe 7f 7f 20    | vmovdqu ymmword ptr [edi + 0x20], ymm7
        c5 fa 7f 5f 40    | vmovdqu xmmword ptr [edi + 0x40], xmm3
        c3                | ret
    """)
    for sd in (1, 2, 3):
        fx, up = init_fx(sd), init_ymm_hi(sd)
        s.expect(f, seed=sd, kind=T_LEAVE, a=SENTINEL, steps=5,
                 mem={0x30000100: bytes(fx[160:176]) + up[0:16] + bytes(fx[272:288]) + up[112:128] + bytes(fx[208:224])},
                 ymmh={n: up[16 * n:16 * n + 16].hex() for n in range(8)})

    f = s.fn("vmovdqu_load", """
        bf 00 02 00 30          | mov edi, 0x30000200
        c7 07 11 22 33 44       | mov dword ptr [edi], 0x44332211
        c7 47 10 55 66 77 88    | mov dword ptr [edi + 0x10], 0x88776655
        c7 47 1c 99 aa bb cc    | mov dword ptr [edi + 0x1c], 0xccbbaa99
        c5 fe 6f 0f             | vmovdqu ymm1, ymmword ptr [edi]
        c5 fa 6f 17             | vmovdqu xmm2, xmmword ptr [edi]
        c4 e1 7e 6f 1f          | vmovdqu ymm3, ymmword ptr [edi]
        c4 e1 fe 6f 67 10       | vmovdqu ymm4, ymmword ptr [edi + 0x10]
        c3                      | ret
    """)
    m = bytearray(arena(seed, 0x30000200, 48))
    m[0:4], m[0x10:0x14], m[0x1C:0x20] = le32(0x44332211), le32(0x88776655), le32(0xCCBBAA99)
    m = bytes(m)
    s.expect(f, kind=T_LEAVE, steps=9, **state(ymm1=m[:32], ymm2=m[:16] + zero, ymm3=m[:32], ymm4=m[16:48]))

    f = s.fn("vmovdqu_regs", """
        c5 fe 6f e3       | vmovdqu ymm4, ymm3
        c5 fe 7f fe       | vmovdqu ymm6, ymm7
        c5 fa 6f c1       | vmovdqu xmm0, xmm1
        c5 fa 7f d5       | vmovdqu xmm5, xmm2
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=5, **state(ymm4=ymm[3], ymm6=ymm[7], ymm0=lo[1] + zero, ymm5=lo[2] + zero))

    f = s.fn("vpxor", """
        c5 f1 ef c9       | vpxor xmm1, xmm1, xmm1
        c5 e5 ef d4       | vpxor ymm2, ymm3, ymm4
        bf 00 03 00 30    | mov edi, 0x30000300
        c5 dd ef 2f       | vpxor ymm5, ymm4, ymmword ptr [edi]
        c5 c9 ef 37       | vpxor xmm6, xmm6, xmmword ptr [edi]
        c3                | ret
    """)
    m = arena(seed, 0x30000300, 32)
    s.expect(f, kind=T_LEAVE, steps=6, mem={},
             **state(ymm1=zero + zero, ymm2=xor_bytes(ymm[3], ymm[4]), ymm5=xor_bytes(ymm[4], m),
                     ymm6=xor_bytes(lo[6], m[:16]) + zero))

    # Compare and mask, with every general register VPMOVMSKB can name as its destination.
    f = s.fn("vpcmpeq_mask", """
        bf 00 04 00 30    | mov edi, 0x30000400
        c5 fe 7f 07       | vmovdqu ymmword ptr [edi], ymm0
        80 77 03 ff       | xor byte ptr [edi + 3], 0xff
        80 77 1e ff       | xor byte ptr [edi + 0x1e], 0xff
        89 f9             | mov ecx, edi
        c5 fd 74 09       | vpcmpeqb ymm1, ymm0, ymmword ptr [ecx]
        c5 fd d7 c1       | vpmovmskb eax, ymm1
        c5 fd 75 17       | vpcmpeqw ymm2, ymm0, ymmword ptr [edi]
        c5 fd d7 da       | vpmovmskb ebx, ymm2
        c5 f9 74 d8       | vpcmpeqb xmm3, xmm0, xmm0
        c5 f9 d7 f3       | vpmovmskb esi, xmm3
        c5 fd 75 e0       | vpcmpeqw ymm4, ymm0, ymm0
        c5 fd d7 ec       | vpmovmskb ebp, ymm4
        c5 fd d7 fc       | vpmovmskb edi, ymm4
        c5 fd d7 d1       | vpmovmskb edx, ymm1
        c5 fd d7 c9       | vpmovmskb ecx, ymm1
        c3                | ret
    """)
    m = bytearray(ymm[0])
    m[3] ^= 0xFF
    m[0x1E] ^= 0xFF
    eq_b = bytes(0xFF if k not in (3, 30) else 0 for k in range(32))
    eq_w = bytes(0xFF if k // 2 not in (1, 15) else 0 for k in range(32))
    s.expect(f, kind=T_LEAVE, steps=17, mem={0x30000400: bytes(m)},
             regs={"eax": 0xBFFFFFF7, "ebx": 0x3FFFFFF3, "esi": 0xFFFF, "ebp": 0xFFFFFFFF, "edi": 0xFFFFFFFF,
                   "edx": 0xBFFFFFF7, "ecx": 0xBFFFFFF7, "esp": STACK_TOP + 4},
             **state(ymm1=eq_b, ymm2=eq_w, ymm3=ones + zero, ymm4=ones + ones))

    # The remaining register/memory and width combinations of the two compares.
    f = s.fn("vpcmpeq_forms", """
        bf 00 04 00 30    | mov edi, 0x30000400
        c5 fe 7f 0f       | vmovdqu ymmword ptr [edi], ymm1
        c6 47 05 00       | mov byte ptr [edi + 5], 0
        c5 f5 74 d1       | vpcmpeqb ymm2, ymm1, ymm1
        c5 f1 74 1f       | vpcmpeqb xmm3, xmm1, xmmword ptr [edi]
        c5 f1 75 27       | vpcmpeqw xmm4, xmm1, xmmword ptr [edi]
        c5 d1 75 ee       | vpcmpeqw xmm5, xmm5, xmm6
        c4 e1 75 74 37    | vpcmpeqb ymm6, ymm1, ymmword ptr [edi]
        c4 e1 f5 75 3f    | vpcmpeqw ymm7, ymm1, ymmword ptr [edi]
        c3                | ret
    """)
    changed = ymm[1][5] != 0  # the shaped byte may be zero already
    eq_b = bytes(0 if k == 5 and changed else 0xFF for k in range(32))
    eq_w = bytes(0 if k // 2 == 2 and changed else 0xFF for k in range(32))
    s.expect(f, kind=T_LEAVE, steps=10,
             **state(ymm2=ones + ones, ymm3=eq_b[:16] + zero, ymm4=eq_w[:16] + zero,
                     ymm5=b"".join(b"\xff\xff" if lo[5][k:k + 2] == lo[6][k:k + 2] else b"\0\0" for k in range(0, 16, 2)) + zero,
                     ymm6=eq_b, ymm7=eq_w))

    f = s.fn("vpshufd", """
        c5 fd 70 c8 1b    | vpshufd ymm1, ymm0, 0x1b
        bf 00 05 00 30    | mov edi, 0x30000500
        c5 fd 70 17 4e    | vpshufd ymm2, ymmword ptr [edi], 0x4e
        c5 f9 70 df 93    | vpshufd xmm3, xmm7, 0x93
        c5 f9 70 27 00    | vpshufd xmm4, xmmword ptr [edi], 0
        c3                | ret
    """)
    m = arena(seed, 0x30000500, 32)
    s.expect(f, kind=T_LEAVE, steps=6, mem={},
             **state(ymm1=pshufd(ymm[0], 0x1B), ymm2=pshufd(m, 0x4E), ymm3=pshufd(lo[7], 0x93) + zero,
                     ymm4=pshufd(m[:16], 0) + zero))

    f = s.fn("vpermq", """
        ba 00 06 00 30          | mov edx, 0x30000600
        c4 e3 fd 00 02 4e       | vpermq ymm0, ymmword ptr [edx], 0x4e
        c4 e3 fd 00 c8 1b       | vpermq ymm1, ymm0, 0x1b
        c4 e3 fd 00 52 20 1b    | vpermq ymm2, ymmword ptr [edx + 0x20], 0x1b
        c3                      | ret
    """)
    m = arena(seed, 0x30000600, 64)
    s.expect(f, kind=T_LEAVE, steps=5, mem={},
             **state(ymm0=permq(m[:32], 0x4E), ymm1=permq(permq(m[:32], 0x4E), 0x1B), ymm2=permq(m[32:], 0x1B)))

    f = s.fn("vzeroupper", """
        c5 f8 77          | vzeroupper
        c3                | ret
    """)
    for sd in (1, 2, 3):
        fx = init_fx(sd)
        s.expect(f, seed=sd, kind=T_LEAVE, steps=2, ymmh={n: zero.hex() for n in range(8)},
                 fx={f"xmm{n}": bytes(fx[160 + 16 * n:176 + 16 * n]).hex() for n in range(8)})

    f = s.fn("vzeroupper_3byte", """
        c4 e1 78 77       | vzeroupper
        c5 fe 7f 05 00 07 00 30 | vmovdqu ymmword ptr [0x30000700], ymm0
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=3, mem={0x30000700: lo[0] + zero}, ymmh={n: zero.hex() for n in range(8)})

    # Legacy SSE instructions leave the upper halves alone.
    f = s.fn("sse_keeps_upper", """
        0f 28 c1          | movaps xmm0, xmm1
        66 0f ef d2       | pxor xmm2, xmm2
        bf 00 08 00 30    | mov edi, 0x30000800
        c5 fe 7f 07       | vmovdqu ymmword ptr [edi], ymm0
        c5 fe 7f 57 20    | vmovdqu ymmword ptr [edi + 0x20], ymm2
        c3                | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=6, mem={0x30000800: lo[1] + hi[0] + zero + hi[2]},
             **state(ymm0=lo[1] + hi[0], ymm2=zero + hi[2]))

    # The AVX2 paths of the image's functions, instruction for instruction.
    f = s.fn("real_reverse_dwords", """
        ba 00 09 00 30          | mov edx, 0x30000900
        be 40 09 00 30          | mov esi, 0x30000940
        c4 e3 fd 00 02 4e       | vpermq ymm0, ymmword ptr [edx], 0x4e
        c5 fd 70 c8 1b          | vpshufd ymm1, ymm0, 0x1b
        c4 e3 fd 00 06 4e       | vpermq ymm0, ymmword ptr [esi], 0x4e
        c5 fd 70 c0 1b          | vpshufd ymm0, ymm0, 0x1b
        c5 fe 7f 02             | vmovdqu ymmword ptr [edx], ymm0
        c5 fe 7f 0e             | vmovdqu ymmword ptr [esi], ymm1
        c5 f8 77                | vzeroupper
        c3                      | ret
    """)
    for sd in (1, 2, 3):
        a, b = arena(sd, 0x30000900, 32), arena(sd, 0x30000940, 32)
        s.expect(f, seed=sd, kind=T_LEAVE, steps=10,
                 mem={0x30000900: pshufd(permq(b, 0x4E), 0x1B), 0x30000940: pshufd(permq(a, 0x4E), 0x1B)},
                 ymmh={n: zero.hex() for n in range(8)})

    f = s.fn("real_reverse_qwords", """
        be 00 0a 00 30          | mov esi, 0x30000a00
        bf 40 0a 00 30          | mov edi, 0x30000a40
        c4 e3 fd 00 0e 1b       | vpermq ymm1, ymmword ptr [esi], 0x1b
        c4 e3 fd 00 07 1b       | vpermq ymm0, ymmword ptr [edi], 0x1b
        c5 fe 7f 06             | vmovdqu ymmword ptr [esi], ymm0
        c5 fe 7f 0f             | vmovdqu ymmword ptr [edi], ymm1
        c3                      | ret
    """)
    a, b = arena(seed, 0x30000A00, 32), arena(seed, 0x30000A40, 32)
    s.expect(f, kind=T_LEAVE, steps=7, mem={0x30000A00: permq(b, 0x1B), 0x30000A40: permq(a, 0x1B)},
             **state(ymm0=permq(b, 0x1B), ymm1=permq(a, 0x1B)))

    f = s.fn("real_strnlen", """
        b9 00 0b 00 30          | mov ecx, 0x30000b00
        c6 41 15 00             | mov byte ptr [ecx + 0x15], 0
        c5 f1 ef c9             | vpxor xmm1, xmm1, xmm1
        c5 f5 74 01             | vpcmpeqb ymm0, ymm1, ymmword ptr [ecx]
        c5 fd d7 c0             | vpmovmskb eax, ymm0
        c5 f8 77                | vzeroupper
        c3                      | ret
    """)
    m = bytearray(arena(seed, 0x30000B00, 32))
    m[0x15] = 0
    s.expect(f, kind=T_LEAVE, steps=7, regs={"eax": sum(1 << k for k in range(32) if m[k] == 0)},
             ymmh={n: zero.hex() for n in range(8)})

    f = s.fn("real_wcslen", """
        bf 00 0c 00 30          | mov edi, 0x30000c00
        66 c7 47 0a 00 00       | mov word ptr [edi + 0xa], 0
        c5 f1 ef c9             | vpxor xmm1, xmm1, xmm1
        c5 f5 75 07             | vpcmpeqw ymm0, ymm1, ymmword ptr [edi]
        c5 fd d7 c0             | vpmovmskb eax, ymm0
        c5 f8 77                | vzeroupper
        c3                      | ret
    """)
    m = bytearray(arena(seed, 0x30000C00, 32))
    m[10:12] = b"\0\0"
    s.expect(f, kind=T_LEAVE, steps=7,
             regs={"eax": sum(3 << (2 * k) for k in range(16) if m[2 * k:2 * k + 2] == b"\0\0")})

    # Operands that straddle a page: stores go through the bounce buffer and are written back.
    f = s.fn("ymm_straddle", """
        c5 fe 7f 05 f0 0f 00 30         | vmovdqu ymmword ptr [0x30000ff0], ymm0
        c5 fe 6f 0d f0 0f 00 30         | vmovdqu ymm1, ymmword ptr [0x30000ff0]
        c5 fa 7f 15 f8 2f 00 30         | vmovdqu xmmword ptr [0x30002ff8], xmm2
        c5 ed 74 1d ff 4f 00 30         | vpcmpeqb ymm3, ymm2, ymmword ptr [0x30004fff]
        c5 fd d7 c3                     | vpmovmskb eax, ymm3
        c4 e3 fd 00 25 e1 6f 00 30 1b   | vpermq ymm4, ymmword ptr [0x30006fe1], 0x1b
        c5 fd 70 2d f0 8f 00 30 4e      | vpshufd ymm5, ymmword ptr [0x30008ff0], 0x4e
        c5 cd ef 35 fc af 00 30         | vpxor ymm6, ymm6, ymmword ptr [0x3000affc]
        c5 c5 75 3d fe cf 00 30         | vpcmpeqw ymm7, ymm7, ymmword ptr [0x3000cffe]
        c3                              | ret
    """)
    for sd in (1, 2, 3):
        fx, up = init_fx(sd), init_ymm_hi(sd)
        y = [bytes(fx[160 + 16 * n:176 + 16 * n]) + up[16 * n:16 * n + 16] for n in range(8)]
        m = arena(sd, 0x30004FFF, 32)
        eq = [y[2][k] == m[k] for k in range(32)]
        w = arena(sd, 0x3000CFFE, 32)
        want = {1: y[0], 3: bytes(0xFF if e else 0 for e in eq), 4: permq(arena(sd, 0x30006FE1, 32), 0x1B),
                5: pshufd(arena(sd, 0x30008FF0, 32), 0x4E), 6: xor_bytes(y[6], arena(sd, 0x3000AFFC, 32)),
                7: b"".join(b"\xff\xff" if y[7][k:k + 2] == w[k:k + 2] else b"\0\0" for k in range(0, 32, 2))}
        s.expect(f, seed=sd, kind=T_LEAVE, steps=10, mem={0x30000FF0: y[0], 0x30002FF8: y[2][:16]},
                 regs={"eax": sum(1 << k for k in range(32) if eq[k])},
                 fx={f"xmm{n}": v[:16].hex() for n, v in want.items()}, ymmh={n: v[16:].hex() for n, v in want.items()})

    # A straddling operand that was only read is not written back over a later store.
    f = s.fn("ymm_straddling_load", """
        bf f0 0f 00 30                  | mov edi, 0x30000ff0
        c5 fe 6f 07                     | vmovdqu ymm0, ymmword ptr [edi]
        c7 07 44 33 22 11               | mov dword ptr [edi], 0x11223344
        c5 fe 7f 05 00 20 00 30         | vmovdqu ymmword ptr [0x30002000], ymm0
        8b 07                           | mov eax, dword ptr [edi]
        c3                              | ret
    """)
    m = arena(seed, 0x30000FF0, 32)
    s.expect(f, kind=T_LEAVE, steps=6, regs={"eax": 0x11223344}, mem={0x30000FF0: le32(0x11223344), 0x30002000: m})

    # A VEX-encoded access through FS reaches the TEB page.
    f = s.fn("ymm_fs", """
        64 89 0d 00 07 00 00            | mov dword ptr fs:[0x700], ecx
        64 c5 fe 6f 05 00 07 00 00      | vmovdqu ymm0, ymmword ptr fs:[0x700]
        c3                              | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=3, **state(ymm0=le32(gpr[1]) + bytes(28)))

    # Faults: nothing is stored and the state is the one before the instruction.
    for name, code, text, addr in (
            ("load_far_page", "c5 fe 6f 05 f0 ff ff 5f", "vmovdqu ymm0, ymmword ptr [0x5ffffff0]", 0x60000000),
            ("store_far_page", "c5 fe 7f 05 f0 ff ff 5f", "vmovdqu ymmword ptr [0x5ffffff0], ymm0", 0x60000000),
            ("load_near_page", "c5 fe 6f 05 f0 ff ff 1f", "vmovdqu ymm0, ymmword ptr [0x1ffffff0]", 0x1FFFFFF0),
            ("store_near_page", "c5 fe 7f 05 f0 ff ff 1f", "vmovdqu ymmword ptr [0x1ffffff0], ymm0", 0x1FFFFFF0),
            ("load_both_pages", "c5 fe 6f 05 f0 ff ff 6f", "vmovdqu ymm0, ymmword ptr [0x6ffffff0]", 0x6FFFFFF0),
            ("store_both_pages", "c5 fe 7f 05 f0 ff ff 6f", "vmovdqu ymmword ptr [0x6ffffff0], ymm0", 0x6FFFFFF0),
            ("store_one_over", "c5 fe 7f 05 e1 ff ff 5f", "vmovdqu ymmword ptr [0x5fffffe1], ymm0", 0x60000000),
            ("xmm_load", "c5 fa 6f 05 f8 ff ff 5f", "vmovdqu xmm0, xmmword ptr [0x5ffffff8]", 0x60000000),
            ("xmm_store", "c5 fa 7f 05 f8 ff ff 5f", "vmovdqu xmmword ptr [0x5ffffff8], xmm0", 0x60000000),
            ("vpcmpeqb", "c5 f5 74 05 f0 ff ff 5f", "vpcmpeqb ymm0, ymm1, ymmword ptr [0x5ffffff0]", 0x60000000),
            ("vpcmpeqw", "c5 f5 75 05 ff ff ff 1f", "vpcmpeqw ymm0, ymm1, ymmword ptr [0x1fffffff]", 0x1FFFFFFF),
            ("vpermq", "c4 e3 fd 00 05 f0 ff ff 5f 4e", "vpermq ymm0, ymmword ptr [0x5ffffff0], 0x4e", 0x60000000),
            ("vpshufd", "c5 fd 70 05 f0 ff ff 5f 1b", "vpshufd ymm0, ymmword ptr [0x5ffffff0], 0x1b", 0x60000000),
            ("vpxor", "c5 f5 ef 05 f0 ff ff 5f", "vpxor ymm0, ymm1, ymmword ptr [0x5ffffff0]", 0x60000000)):
        f = s.fn("ymm_fault_" + name, f"""
            c5 f1 ef c9     | vpxor xmm1, xmm1, xmm1
            @f: {code}      | {text}
            c3              | ret
        """)
        s.expect(f, kind=T_FAULT, a=f.at("@f"), b=addr, steps=1, mem={}, **state(ymm1=zero + zero))
    # A 16-bit address: the prefix belongs to the original operand, not to the thunk's.
    f = s.fn("ymm_fault_addr16", """
        66 bb 00 02         | mov bx, 0x200
        @f: 67 c5 fe 6f 07  | vmovdqu ymm0, ymmword ptr [bx]
        c3                  | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x200, steps=1, mem={}, **state())
    f = s.fn("ymm_store_fits", """
        c5 fe 7f 05 e0 ff ff 5f     | vmovdqu ymmword ptr [0x5fffffe0], ymm0
        c3                          | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=2, mem={0x5FFFFFE0: ymm[0]})

    # Call events carry the upper halves; stubs leave them alone.
    callee = s.fn("avx_callee", "c3 | ret")
    s.fn("avx_callee_fp", "c3 | ret", fp_ret=True)
    f = s.fn("ymm_call_first", """
        bf 00 0d 00 30              | mov edi, 0x30000d00
        e8 {rel32:avx_callee}       | call {avx_callee}
        @r: c5 fe 7f 0f             | vmovdqu ymmword ptr [edi], ymm1
        c3                          | ret
    """)
    for sd in (1, 2, 3):
        fx, up = init_fx(sd), init_ymm_hi(sd)
        s.expect(f, seed=sd, kind=T_LEAVE, a=SENTINEL, steps=4,
                 calls=[{"target": callee.addr, "site": f.at("@r")}],
                 mem={0x30000D00: bytes(fx[176:192]) + up[16:32], STACK_TOP - 4: le32(f.at("@r"))})
    f = s.fn("ymm_calls", """
        bf 00 0e 00 30              | mov edi, 0x30000e00
        c5 fd 70 c8 1b              | vpshufd ymm1, ymm0, 0x1b
        e8 {rel32:avx_callee}       | call {avx_callee}
        @r: c5 fe 7f 0f             | vmovdqu ymmword ptr [edi], ymm1
        c5 f8 77                    | vzeroupper
        e8 {rel32:avx_callee_fp}    | call {avx_callee_fp}
        @s: dd d8                   | fstp st(0)
        c5 fe 7f 57 20              | vmovdqu ymmword ptr [edi + 0x20], ymm2
        c3                          | ret
    """)
    s.expect(f, kind=T_LEAVE, a=SENTINEL, steps=9,
             mem={0x30000E00: pshufd(ymm[0], 0x1B), 0x30000E20: lo[2] + zero, STACK_TOP - 4: le32(f.at("@s"))},
             ymmh={n: zero.hex() for n in range(8)})
    return s


def env_image(fcw: int, fsw: int, ftw: int, fip: int = 0, fop: int = 0, fdp: int = 0) -> bytes:
    """The 28-byte x87 environment image as lift_model.h defines it."""
    return struct.pack("<HHHHHHIHHIHH", fcw, 0xFFFF, fsw, 0xFFFF, ftw, 0xFFFF, fip, 0, fop, fdp, 0, 0xFFFF)


ST_ONE = bytes.fromhex("0000000000000080ff3f")


def build_x87env_suite() -> Suite:
    """FNSTENV, FLDENV, FNSAVE and FRSTOR, and the last-instruction fields of their images."""
    s = Suite("x87env", min_thunks=20)
    seed = 1
    gpr = init_gpr(seed)
    setup = """
        bf 00 01 00 30          | mov edi, 0x30000100
        be 00 04 00 30          | mov esi, 0x30000400
    """

    def unmask(cw: int) -> str:
        return f"""
        66 c7 46 40 {cw & 0xFF:02x} {cw >> 8:02x}   | mov word ptr [esi + 0x40], {cw:#x}
        d9 6e 40                | fldcw word ptr [esi + 0x40]
        """

    f = s.fn("env_start", """
        bf 00 01 00 30    | mov edi, 0x30000100
        d9 37             | fnstenv [edi]
        c3                | ret
    """)
    for sd in (1, 2, 3):
        s.expect(f, seed=sd, kind=T_LEAVE, a=SENTINEL, steps=3, mem={0x30000100: env_image(0x027F, 0, 0xFFFF)},
                 fx={"fcw": 0x027F, "fsw": 0, "ftw": 0})

    # FIP follows every x87 instruction that is not a control instruction; FOP and FDP stay.
    f = s.fn("env_fip", setup + """
        c7 06 00 00 80 3f       | mov dword ptr [esi], 0x3f800000
        d9 e8                   | fld1
        @a: 3e d9 06            | fld dword ptr ds:[esi]
        d9 7e 40                | fnstcw word ptr [esi + 0x40]
        df e0                   | fnstsw ax
        9b                      | wait
        dd 7e 44                | fnstsw word ptr [esi + 0x44]
        d9 6e 40                | fldcw word ptr [esi + 0x40]
        db e2                   | fnclex
        d9 37                   | fnstenv [edi]
        @b: d9 d0               | fnop
        d9 77 20                | fnstenv [edi + 0x20]
        @c: dd c0               | ffree st(0)
        d9 77 40                | fnstenv [edi + 0x40]
        @d: d9 f7               | fincstp
        d9 77 60                | fnstenv [edi + 0x60]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=19, regs={"eax": (gpr[0] & 0xFFFF0000) | 0x3000},
             mem={0x30000100: env_image(0x027F, 0x3000, 0x0FFF, f.at("@a")),
                  0x30000120: env_image(0x027F, 0x3000, 0x0FFF, f.at("@b")),
                  0x30000140: env_image(0x027F, 0x3000, 0x3FFF, f.at("@c")),
                  0x30000160: env_image(0x027F, 0x3800, 0x3FFF, f.at("@d")),
                  0x30000400: f32(1.0), 0x30000440: b"\x7f\x02", 0x30000444: b"\x00\x30"},
             fx={"fcw": 0x027F, "fsw": 0x3800, "ftw": 0x80})

    # An instruction that leaves an unmasked exception pending sets FOP and FDP; they stay afterwards.
    f = s.fn("env_unmasked", setup + unmask(0x27B) + """
        c7 46 10 00 00 00 00    | mov dword ptr [esi + 0x10], 0
        d9 e8                   | fld1
        @d: d8 76 10            | fdiv dword ptr [esi + 0x10]
        d9 37                   | fnstenv [edi]
        @n: d9 e8               | fld1
        d9 77 20                | fnstenv [edi + 0x20]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=11,
             mem={0x30000100: env_image(0x027B, 0xB884, 0x3FFF, f.at("@d"), 0x076, 0x30000410),
                  0x30000120: env_image(0x027F, 0x3004, 0x0FFF, f.at("@n"), 0x076, 0x30000410),
                  0x30000410: le32(0), 0x30000440: b"\x7b\x02"},
             fx={"fcw": 0x027F, "fsw": 0x3004, "ftw": 0xC0})

    f = s.fn("env_unmasked_register", setup + unmask(0x27B) + """
        d9 e8                   | fld1
        d9 ee                   | fldz
        @d: de f9               | fdivp st(1)
        d9 37                   | fnstenv [edi]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=9,
             mem={0x30000100: env_image(0x027B, 0xB084, 0x1FFF, f.at("@d"), 0x6F9, 0), 0x30000440: b"\x7b\x02"},
             fx={"fcw": 0x027F, "fsw": 0x3004, "ftw": 0xC0})

    # A register form that raises replaces FOP and leaves the FDP of an earlier instruction.
    f = s.fn("env_unmasked_register_keeps_fdp", setup + unmask(0x27B) + """
        c7 46 10 00 00 00 00    | mov dword ptr [esi + 0x10], 0
        d9 e8                   | fld1
        d8 76 10                | fdiv dword ptr [esi + 0x10]
        db e2                   | fnclex
        d9 ee                   | fldz
        @d: de f9               | fdivp st(1)
        d9 37                   | fnstenv [edi]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=12,
             mem={0x30000100: env_image(0x027B, 0xB084, 0x1FFF, f.at("@d"), 0x6F9, 0x30000410),
                  0x30000410: le32(0), 0x30000440: b"\x7b\x02"},
             fx={"fcw": 0x027F, "fsw": 0x3004, "ftw": 0xC0})

    # FDP is the operand's offset, without the segment base.
    f = s.fn("env_unmasked_fs", setup + unmask(0x27B) + """
        d9 e8                           | fld1
        @d: 64 d8 35 00 07 00 00        | fdiv dword ptr fs:[0x700]
        d9 37                           | fnstenv [edi]
        c3                              | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=8,
             mem={0x30000100: env_image(0x027B, 0xB884, 0x3FFF, f.at("@d"), 0x035, 0x700), 0x30000440: b"\x7b\x02"})

    # An unmasked invalid operation keeps the store from happening.
    f = s.fn("env_unmasked_store", setup + unmask(0x27E) + """
        @s: dd 5e 20            | fstp qword ptr [esi + 0x20]
        d9 37                   | fnstenv [edi]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=7,
             mem={0x30000100: env_image(0x027E, 0x80C1, 0xFFFF, f.at("@s"), 0x55E, 0x30000420), 0x30000440: b"\x7e\x02"},
             fx={"fcw": 0x027F, "fsw": 0x0041, "ftw": 0})

    # Precision is raised after the result is delivered: the instruction completes and is recorded.
    f = s.fn("env_unmasked_precision", setup + unmask(0x25F) + """
        c7 46 08 03 00 00 00    | mov dword ptr [esi + 8], 3
        d9 e8                   | fld1
        @i: da 76 08            | fidiv dword ptr [esi + 8]
        d9 37                   | fnstenv [edi]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=9,
             mem={0x30000100: env_image(0x025F, 0xB8A0, 0x3FFF, f.at("@i"), 0x276, 0x30000408),
                  0x30000408: le32(3), 0x30000440: b"\x5f\x02"})
    f = s.fn("env_unmasked_twice", setup + unmask(0x25F) + """
        c7 46 08 03 00 00 00    | mov dword ptr [esi + 8], 3
        d9 e8                   | fld1
        da 76 08                | fidiv dword ptr [esi + 8]
        db e2                   | fnclex
        @s: d9 5e 30            | fstp dword ptr [esi + 0x30]
        d9 37                   | fnstenv [edi]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=11,
             mem={0x30000100: env_image(0x025F, 0x82A0, 0xFFFF, f.at("@s"), 0x15E, 0x30000430),
                  0x30000408: le32(3), 0x30000430: f32(1.0 / 3.0), 0x30000440: b"\x5f\x02"},
             fx={"fcw": 0x027F, "fsw": 0x0220, "ftw": 0})

    # FLDENV loads the three fields (FOP from 11 bits) and drops the selectors.
    image = le32(0x12340A7F, 0x56782800, 0x9ABCFFFF, 0x12345678, 0xFFFFABCD, 0x9ABCDEF0, 0x87654321)
    load = """
        c7 06 7f 0a 34 12               | mov dword ptr [esi], 0x12340a7f
        c7 46 04 00 28 78 56            | mov dword ptr [esi + 4], 0x56782800
        c7 46 08 ff ff bc 9a            | mov dword ptr [esi + 8], 0x9abcffff
        c7 46 0c 78 56 34 12            | mov dword ptr [esi + 0xc], 0x12345678
        c7 46 10 cd ab ff ff            | mov dword ptr [esi + 0x10], 0xffffabcd
        c7 46 14 f0 de bc 9a            | mov dword ptr [esi + 0x14], 0x9abcdef0
        c7 46 18 21 43 65 87            | mov dword ptr [esi + 0x18], 0x87654321
        d9 26                           | fldenv [esi]
    """
    f = s.fn("env_fldenv", setup + load + """
        d9 37                           | fnstenv [edi]
        @n: d9 e8                       | fld1
        d9 77 20                        | fnstenv [edi + 0x20]
        c3                              | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=14,
             mem={0x30000400: image, 0x30000100: env_image(0x0A7F, 0x2800, 0xFFFF, 0x12345678, 0x7FF, 0x9ABCDEF0),
                  0x30000120: env_image(0x0A7F, 0x2000, 0xFCFF, f.at("@n"), 0x7FF, 0x9ABCDEF0)},
             fx={"fcw": 0x0A7F, "fsw": 0x2000, "ftw": 0x10})

    # MMX instructions, EMMS and callee stubs leave the fields alone.
    s.fn("env_callee", "c3 | ret")
    s.fn("env_callee_fp", "c3 | ret", fp_ret=True)
    f = s.fn("env_fldenv_mmx_call", setup + load + """
        0f 6f 46 60                     | movq mm0, qword ptr [esi + 0x60]
        0f 77                           | emms
        e8 {rel32:env_callee}           | call {env_callee}
        @r: bf 00 01 00 30              | mov edi, 0x30000100
        d9 37                           | fnstenv [edi]
        c3                              | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=16,
             mem={0x30000400: image, 0x30000100: env_image(0x0A7F, 0x0000, 0xFFFF, 0x12345678, 0x7FF, 0x9ABCDEF0),
                  STACK_TOP - 4: le32(f.at("@r"))})

    f = s.fn("env_mmx", setup + """
        @a: d9 e8               | fld1
        0f 6f 06                | movq mm0, qword ptr [esi]
        d9 37                   | fnstenv [edi]
        0f 77                   | emms
        d9 77 20                | fnstenv [edi + 0x20]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=8,
             mem={0x30000100: env_image(0x027F, 0, 0x1556, f.at("@a")), 0x30000120: env_image(0x027F, 0, 0xFFFF, f.at("@a"))},
             fx={"fsw": 0, "ftw": 0})

    f = s.fn("env_call_fp", """
        bf 00 01 00 30                  | mov edi, 0x30000100
        @a: d9 e8                       | fld1
        e8 {rel32:env_callee_fp}        | call {env_callee_fp}
        @r: bf 00 01 00 30              | mov edi, 0x30000100
        d9 37                           | fnstenv [edi]
        c3                              | ret
    """)
    for sd in (1, 2, 3, 4):
        tag = 1 if stub_call_st0(sd, 0) == 0.0 else 0
        s.expect(f, seed=sd, kind=T_LEAVE, a=SENTINEL, steps=6,
                 mem={0x30000100: env_image(0x027F, 0x3000, 0x0FFF | (tag << 12), f.at("@a")),
                      STACK_TOP - 4: le32(f.at("@r"))})

    # Loading an image whose exception is unmasked makes it pending at once.
    pending = """
        c7 06 7b 02 ff ff               | mov dword ptr [esi], 0xffff027b
        c7 46 04 04 00 ff ff            | mov dword ptr [esi + 4], 0xffff0004
        c7 46 08 ff ff ff ff            | mov dword ptr [esi + 8], 0xffffffff
        c7 46 0c 11 11 00 00            | mov dword ptr [esi + 0xc], 0x1111
        c7 46 10 00 00 23 01            | mov dword ptr [esi + 0x10], 0x1230000
        c7 46 14 22 22 00 00            | mov dword ptr [esi + 0x14], 0x2222
        c7 46 18 00 00 00 00            | mov dword ptr [esi + 0x18], 0
        d9 26                           | fldenv [esi]
    """
    pending_image = le32(0xFFFF027B, 0xFFFF0004, 0xFFFFFFFF, 0x1111, 0x1230000, 0x2222, 0)
    f = s.fn("env_fldenv_pending", setup + pending + """
        d9 37                           | fnstenv [edi]
        d9 e8                           | fld1
        c3                              | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=13,
             mem={0x30000400: pending_image, 0x30000100: env_image(0x027B, 0x8084, 0xFFFF, 0x1111, 0x123, 0x2222)},
             fx={"fcw": 0x027F, "fsw": 0x3804, "ftw": 0x80})
    f = s.fn("env_fldenv_raises", setup + pending + """
        @w: d9 e8                       | fld1
        c3                              | ret
    """)
    s.expect(f, kind=T_EXC, a=f.at("@w"), b=X_FP, steps=10, mem={0x30000400: pending_image},
             fx={"fcw": 0x027B, "fsw": 0x8084, "ftw": 0})

    # FNSAVE stores the registers too and reinitialises the FPU, fields included.
    f = s.fn("env_fnsave", """
        bf 00 01 00 30          | mov edi, 0x30000100
        d9 e8                   | fld1
        @z: d9 ee               | fldz
        dd 37                   | fnsave dword ptr [edi]
        d9 b7 80 00 00 00       | fnstenv [edi + 0x80]
        @o: d9 e8               | fld1
        d9 b7 a0 00 00 00       | fnstenv [edi + 0xa0]
        c3                      | ret
    """)
    saved = env_image(0x027F, 0x3000, 0x1FFF, f.at("@z")) + bytes(10) + ST_ONE + bytes(60)
    s.expect(f, kind=T_LEAVE, steps=8,
             mem={0x30000100: saved, 0x30000180: env_image(0x037F, 0, 0xFFFF),
                  0x300001A0: env_image(0x037F, 0x3800, 0x3FFF, f.at("@o"))},
             fx={"fcw": 0x037F, "fsw": 0x3800, "ftw": 0x80})

    f = s.fn("env_fninit", """
        bf 00 01 00 30          | mov edi, 0x30000100
        d9 e8                   | fld1
        db e3                   | fninit
        d9 37                   | fnstenv [edi]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=5, mem={0x30000100: env_image(0x037F, 0, 0xFFFF)})

    # FRSTOR loads the fields from the image, also after the program changed them.
    f = s.fn("env_frstor", """
        bf 00 01 00 30          | mov edi, 0x30000100
        d9 e8                   | fld1
        @z: d9 ee               | fldz
        dd 37                   | fnsave dword ptr [edi]
        dd 27                   | frstor dword ptr [edi]
        d9 b7 80 00 00 00       | fnstenv [edi + 0x80]
        c7 47 0c 22 22 11 11    | mov dword ptr [edi + 0xc], 0x11112222
        c7 47 14 44 44 33 33    | mov dword ptr [edi + 0x14], 0x33334444
        c7 47 10 00 00 ad fb    | mov dword ptr [edi + 0x10], 0xfbad0000
        dd 27                   | frstor dword ptr [edi]
        d9 b7 a0 00 00 00       | fnstenv [edi + 0xa0]
        @s: d9 c0               | fld st(0)
        d9 b7 c0 00 00 00       | fnstenv [edi + 0xc0]
        c3                      | ret
    """)
    saved = bytearray(env_image(0x027F, 0x3000, 0x1FFF, f.at("@z")) + bytes(10) + ST_ONE + bytes(60))
    saved[12:24] = le32(0x11112222, 0xFBAD0000, 0x33334444)
    s.expect(f, kind=T_LEAVE, steps=14,
             mem={0x30000100: bytes(saved), 0x30000180: env_image(0x027F, 0x3000, 0x1FFF, f.at("@z")),
                  0x300001A0: env_image(0x027F, 0x3000, 0x1FFF, 0x11112222, 0x3AD, 0x33334444),
                  0x300001C0: env_image(0x027F, 0x2800, 0x17FF, f.at("@s"), 0x3AD, 0x33334444)},
             fx={"fcw": 0x027F, "fsw": 0x2800, "ftw": 0xE0})

    # With an unmasked exception pending, the loading instructions raise it
    # and the storing ones do not: they record it in the image.
    pending_divide = setup + unmask(0x27B) + """
        c7 46 10 00 00 00 00    | mov dword ptr [esi + 0x10], 0
        d9 e8                   | fld1
        @d: d8 76 10            | fdiv dword ptr [esi + 0x10]
    """
    for name, code, text in (("fldenv", "d9 26", "fldenv [esi]"), ("frstor", "dd 26", "frstor dword ptr [esi]")):
        f = s.fn("env_pending_" + name, pending_divide + f"""
            @f: {code}              | {text}
            c3                      | ret
        """)
        s.expect(f, kind=T_EXC, a=f.at("@f"), b=X_FP, steps=7, fx={"fcw": 0x027B, "fsw": 0xB884, "ftw": 0x80})
    f = s.fn("env_pending_fnsave", pending_divide + """
        dd 37                   | fnsave dword ptr [edi]
        d9 e8                   | fld1
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=10,
             mem={0x30000100: env_image(0x027B, 0xB884, 0x3FFF, f.at("@d"), 0x076, 0x30000410) + ST_ONE + bytes(70),
                  0x30000410: le32(0), 0x30000440: b"\x7b\x02"},
             fx={"fcw": 0x037F, "fsw": 0x3800, "ftw": 0x80})

    # Images that straddle a page.
    f = s.fn("env_straddle", """
        @a: d9 e8                       | fld1
        d9 35 f0 0f 00 30               | fnstenv [0x30000ff0]
        d9 25 f0 0f 00 30               | fldenv [0x30000ff0]
        @b: d9 ee                       | fldz
        dd 35 c0 2f 00 30               | fnsave dword ptr [0x30002fc0]
        dd 25 c0 2f 00 30               | frstor dword ptr [0x30002fc0]
        d9 35 00 50 00 30               | fnstenv [0x30005000]
        c3                              | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=8,
             mem={0x30000FF0: env_image(0x027F, 0x3800, 0x3FFF, f.at("@a")),
                  0x30002FC0: env_image(0x027F, 0x3000, 0x1FFF, f.at("@b")) + bytes(10) + ST_ONE + bytes(60),
                  0x30005000: env_image(0x027F, 0x3000, 0x1FFF, f.at("@b"))},
             fx={"fcw": 0x027F, "fsw": 0x3000, "ftw": 0xC0})

    # The sequence of the image's pow(): save, call, restore, go on.
    f = s.fn("real_pow_save_restore", """
        d9 e8                   | fld1
        d9 ee                   | fldz
        83 ec 74                | sub esp, 0x74
        8b cc                   | mov ecx, esp
        51                      | push ecx
        83 ec 10                | sub esp, 0x10
        dd 1c 24                | fstp qword ptr [esp]
        @p: dd 5c 24 08         | fstp qword ptr [esp + 8]
        9b                      | wait
        dd 71 08                | fnsave dword ptr [ecx + 8]
        e8 {rel32:env_callee}   | call {env_callee}
        @r: 83 c4 10            | add esp, 0x10
        59                      | pop ecx
        dd 61 08                | frstor dword ptr [ecx + 8]
        d9 35 00 02 00 30       | fnstenv [0x30000200]
        dd 01                   | fld qword ptr [ecx]
        83 c4 74                | add esp, 0x74
        c3                      | ret
    """)
    for sd in (1, 2, 3):
        restored = env_image(0x027F, 0, 0xFFFF, f.at("@p"))
        s.expect(f, seed=sd, kind=T_LEAVE, a=SENTINEL, steps=18,
                 mem={STACK_TOP - 0x6C: restored + bytes(70) + ST_ONE, 0x30000200: restored,
                      STACK_TOP - 0x78: le32(STACK_TOP - 0x74), STACK_TOP - 0x88: struct.pack("<dd", 0.0, 1.0),
                      STACK_TOP - 0x8C: le32(f.at("@r"))})

    # Faults. The image's last byte is checked first: with only the far page
    # missing, that is the address reported. Nothing is stored and FNSAVE has
    # not reinitialised anything.
    for name, code, text, addr in (
            ("fnstenv_far_page", "d9 35 f0 ff ff 5f", "fnstenv [0x5ffffff0]", 0x6000000B),
            ("fnsave_far_page", "dd 35 c0 ff ff 5f", "fnsave dword ptr [0x5fffffc0]", 0x6000002B),
            ("fldenv_far_page", "d9 25 f0 ff ff 5f", "fldenv [0x5ffffff0]", 0x6000000B),
            ("frstor_far_page", "dd 25 c0 ff ff 5f", "frstor dword ptr [0x5fffffc0]", 0x6000002B),
            ("fnstenv_one_over", "d9 35 e5 ff ff 5f", "fnstenv [0x5fffffe5]", 0x60000000),
            ("fnstenv_near_page", "d9 35 f0 ff ff 1f", "fnstenv [0x1ffffff0]", 0x1FFFFFF0),
            ("fnsave_near_page", "dd 35 c0 ff ff 1f", "fnsave dword ptr [0x1fffffc0]", 0x1FFFFFC0),
            ("fldenv_near_page", "d9 25 f0 ff ff 1f", "fldenv [0x1ffffff0]", 0x1FFFFFF0),
            ("frstor_near_page", "dd 25 c0 ff ff 1f", "frstor dword ptr [0x1fffffc0]", 0x1FFFFFC0),
            ("fnstenv_both_pages", "d9 35 f0 ff ff 6f", "fnstenv [0x6ffffff0]", 0x6FFFFFF0),
            ("fnsave_both_pages", "dd 35 c0 ff ff 6f", "fnsave dword ptr [0x6fffffc0]", 0x6FFFFFC0),
            ("fldenv_both_pages", "d9 25 f0 ff ff 6f", "fldenv [0x6ffffff0]", 0x6FFFFFF0),
            ("frstor_both_pages", "dd 25 c0 ff ff 6f", "frstor dword ptr [0x6fffffc0]", 0x6FFFFFC0),
            ("fnstenv_one_page", "d9 35 00 00 00 70", "fnstenv [0x70000000]", 0x70000000)):
        f = s.fn("env_fault_" + name, f"""
            d9 e8           | fld1
            @f: {code}      | {text}
            c3              | ret
        """)
        s.expect(f, kind=T_FAULT, a=f.at("@f"), b=addr, steps=1, mem={}, fx={"fcw": 0x027F, "fsw": 0x3800, "ftw": 0x80})
    f = s.fn("env_fits", """
        @a: d9 e8               | fld1
        d9 35 e4 ff ff 5f       | fnstenv [0x5fffffe4]
        c3                      | ret
    """)
    s.expect(f, kind=T_LEAVE, steps=3, mem={0x5FFFFFE4: env_image(0x027F, 0x3800, 0x3FFF, f.at("@a"))})
    return s


# Encodings the lifter must refuse: (bytes, why the CPU or the model does not take them as translated).
UNTRANSLATED_FORMS = (
    ("66 d9 37", "FNSTENV with the 14-byte image"),
    ("66 dd 37", "FNSAVE with the 94-byte image"),
    ("66 d9 27", "FLDENV with the 14-byte image"),
    ("66 dd 27", "FRSTOR with the 94-byte image"),
    ("0f ae 07", "FXSAVE"),
    ("c5 fc 77", "VZEROALL"),
    ("66 c5 fe 6f 00", "operand-size prefix before VEX"),
    ("f3 c5 fe 6f 00", "repeat prefix before VEX"),
    ("c4 c1 7e 6f 00", "VEX.B set"),
    ("c5 fd d7 e0", "VPMOVMSKB into ESP"),
    ("c5 fd fe c1", "VPADDD: outside the translated set"),
    ("c5 fd 6f c1", "VMOVDQA: outside the translated set"),
    ("c5 fc 28 00", "VMOVAPS: outside the translated set"),
    ("c4 e2 7d 18 00", "VBROADCASTSS: outside the translated set"),
    ("c4 e2 71 f7 c2", "SHLX: VEX-encoded general-register instruction"),
)


def check_untranslated_forms(c: Checker) -> None:
    """Each form above must come out of the lifter as unsupported, and mark its function as VEX code where it is."""
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    md.detail = True
    for hexbytes, what in UNTRANSLATED_FORMS:
        code = bytes.fromhex(hexbytes.replace(" ", "")) + b"\xc3"
        insns = list(md.disasm(code, IMAGE_BASE + 0x1000))
        if not c.ok(f"untranslated form {what}: decodes as one instruction", len(insns) == 2 and insns[1].mnemonic == "ret"):
            continue
        fn = Function(addr=IMAGE_BASE + 0x1000, name="probe", ranges=((IMAGE_BASE + 0x1000, IMAGE_BASE + 0x1000 + len(code)),),
                      sha256="", pop_bytes=0, fp_ret=False)
        meta = meta_mod.Meta(fn=fn, insns=insns, features=meta_mod.features_of(insns))
        lifted = lifter_mod.lift_function(meta)
        c.eq(f"untranslated form {what} ({hexbytes}): reported unsupported", [u[0] for u in lifted.unsupported], [fn.addr])
        c.ok(f"untranslated form {what}: the function body stops there", "LIFT_UNSUPPORTED" in lifted.code)


def build_noenv_suite() -> Suite:
    """Without an environment file there is no TEB page and nothing is foreign."""
    s = Suite("noenv")
    f = s.fn("fs_fault", """
        @f: 64 a1 18 00 00 00    | mov eax, dword ptr fs:[0x18]
        c3                       | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x18, steps=0)
    f = s.fn("low_fault", """
        @f: a1 00 00 40 00    | mov eax, dword ptr [0x400000]
        c3                    | ret
    """)
    s.expect(f, kind=T_FAULT, a=f.at("@f"), b=0x400000, steps=0)
    return s


ENV_THUNKS = frozenset(("lx_d921", "lx_d931", "lx_dd21", "lx_dd31"))  # fldenv, fnstenv, frstor, fnsave at [rcx]


def is_new_state_thunk(name: str) -> bool:
    """A thunk around a VEX-encoded or an x87 environment instruction."""
    return name.startswith("lv_") or name in ENV_THUNKS


def suite_thunks(c: Checker, suite: Suite) -> set[str]:
    """Names of the thunks the lifter makes for a suite's functions. A thunk is
    named after its bytes, so equal names are the same host code."""
    suite.synth.finish(c)
    names: set[str] = set()
    with suite.synth.installed() as meta_for:
        for f in suite.synth.fns.values():
            names.update(lifter_mod.lift_function(meta_for(f.addr)).thunks)
    return names


def stage_synthetic(c: Checker, args, report: dict) -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    n_cases = 0
    for build, with_env in ((build_core_suite, True), (build_fp_suite, True), (build_avx_suite, True),
                            (build_x87env_suite, True), (build_noenv_suite, False)):
        suite = build()
        env = WORK / f"{suite.synth.name}.env"
        teb = write_env(env, len(suite.synth.buf)) if with_env else None
        suite.run(c, env if with_env else None, teb)
        n_cases += len(suite.cases)
        print(f"  {suite.synth.name}: {len(suite.synth.fns)} functions, {len(suite.cases)} trials")
    check_untranslated_forms(c)
    report["synthetic_trials"] = n_cases


# ---- stage: explore --------------------------------------------------------------------------------


def run_explored(c: Checker, label: str, runner: Path, image: Path, jobs: Path, env: Path, out_dir: Path) -> list:
    """Runs a job file without and with exploration records (runner --explore) and returns
    the records, after checking that asking for them changes neither a result line nor a
    coverage line and that every record is headed by its trial's result."""
    outputs = {}
    for tag, more in (("plain", []), ("explored", ["--explore", out_dir / "explore.rec"])):
        proc = run([runner, "--image", image, "--jobs", jobs, "--env", env, "--out", out_dir / f"{tag}.out",
                    "--cov", out_dir / f"{tag}.cov", *more])
        if not c.eq(f"{label}: {tag} run, exit status", proc.returncode, 0):
            print(proc.stderr[-2000:])
            return []
        outputs[tag] = ((out_dir / f"{tag}.out").read_bytes(), (out_dir / f"{tag}.cov").read_bytes())
    c.ok(f"{label}: exploration records leave the result file as it is", outputs["plain"][0] == outputs["explored"][0])
    c.ok(f"{label}: exploration records leave the coverage file as it is",
         outputs["plain"][1] == outputs["explored"][1])
    records = search_mod.read_records(out_dir / "explore.rec")
    rows = [line.split() for line in outputs["plain"][0].decode("ascii").splitlines()]
    c.eq(f"{label}: one exploration record per trial", len(records), len(rows))
    for rec, row in zip(records, rows):
        c.eq(f"{label} {row[0]}/{row[1]}/{row[2]}: record header",
             (rec.entry, rec.seed, rec.mode, rec.status, rec.tkind, rec.ta, rec.tb, rec.ovr_id),
             (int(row[0], 16), int(row[1], 16), int(row[2]), int(row[3]), int(row[4]), int(row[5], 16),
              int(row[6], 16), int(row[9], 16) if len(row) > 9 else 0))
    return records


def stage_explore(c: Checker, args, report: dict) -> None:
    """Exploration records against what hand-encoded functions must consume and compare."""
    synth = Synth("explore")
    callee = synth.fn("x_callee", "c3 | ret")
    cells = synth.fn("x_cells", """
        b9 00 00 00 30          | mov ecx, 0x30000000
        8b 41 08                | mov eax, dword ptr [ecx + 8]
        89 41 0c                | mov dword ptr [ecx + 0xc], eax
        8b 51 0c                | mov edx, dword ptr [ecx + 0xc]
        0f b6 59 10             | movzx ebx, byte ptr [ecx + 0x10]
        8b 59 10                | mov ebx, dword ptr [ecx + 0x10]
        8b 41 08                | mov eax, dword ptr [ecx + 8]
        @cmp: 3d 00 01 00 00    | cmp eax, 0x100
        @jb: 72 {rel8:@out}     | jb {@out}
        40                      | inc eax
        @out: c3                | ret
    """)
    stubs = synth.fn("x_stub", """
        e8 {rel32:x_callee}     | call {x_callee}
        @r: 85 c0               | test eax, eax
        @set: 0f 94 c1          | sete cl
        @cmov: 0f 45 d0         | cmovne edx, eax
        @loop: e2 {rel8:@jecxz} | loop {@jecxz}
        @jecxz: e3 {rel8:@out}  | jecxz {@out}
        @out: c3                | ret
    """)
    fault = synth.fn("x_fault", """
        b8 00 00 00 70          | mov eax, 0x70000000
        @f: 8b 58 04            | mov ebx, dword ptr [eax + 4]
        c3                      | ret
    """)
    switch = synth.fn("x_switch", """
        b8 01 00 00 00              | mov eax, 1
        @j: ff 24 85 {abs32:XT}     | jmp dword ptr [eax*4 + {XT}]
        @c0: c3                     | ret
        @c1: c3                     | ret
    """)
    table = synth.table("XT", [switch.at("@c0"), switch.at("@c1")])
    floats = synth.fn("x_float", """
        b9 00 00 00 30          | mov ecx, 0x30000000
        d9 41 08                | fld dword ptr [ecx + 8]
        dd 41 10                | fld qword ptr [ecx + 0x10]
        de c1                   | faddp st(1)
        dd d8                   | fstp st(0)
        c3                      | ret
    """)
    synth.finish(c)

    seed = 1
    moved = (("m", 0x30000008, 0, 0x50),)
    tested = (cells, stubs, fault, switch, floats)
    trials: dict[int, list] = {f.addr: [(seed, FAST, 0), (seed, STEP, 100)] for f in tested}
    trials[cells.addr].append((seed, FAST, 0, moved))
    out_dir = WORK / "explore"
    with synth.installed() as meta_for:
        batch = build_batch.build_batch(sorted(trials), out_dir, trials, meta_for=meta_for)
    env = WORK / "explore.env"
    write_env(env, len(synth.buf))
    records = run_explored(c, "explore", batch.runner, synth.path, batch.job_file, env, out_dir)
    report["explore_records"] = len(records)
    if len(records) != sum(len(t) for t in trials.values()):
        return
    by = {(r.entry, r.mode, r.ovr_id): r for r in records}
    gpr = init_gpr(seed)
    v8, v10, v14 = (fill_dword(seed, a) for a in (0x30000008, 0x30000010, 0x30000014))
    xf = search_mod

    def cell_list(rec) -> list:
        return [(x.a, x.size, x.value, x.thunk) for x in rec.cells]

    def branch_list(rec) -> list:
        return [(b.addr, b.type, b.cc, b.n_taken, b.n_not, b.first, b.f_eip, b.f_kind, b.f_bits, b.a, b.b,
                 b.n_cells, b.n_stubs) for b in rec.branches]

    def regs(**changed) -> list[int]:
        return [changed.get(name, gpr[n]) for n, name in enumerate(REGS)]

    for mode in (FAST, STEP):
        what = f"explore mode {mode}"
        # x_cells: a location is a cell when the trial reads it before writing it, once; a
        # wider read of a location read in part is one more cell.
        for value, ovr in ((v8, 0), (0x50, meta_mod.override_id(moved))):
            if ovr and mode == STEP:
                continue
            rec = by[(cells.addr, mode, ovr)]
            below = value < 0x100
            c.eq(f"{what} x_cells {value:x}: initial registers", list(rec.init), gpr)
            c.eq(f"{what} x_cells {value:x}: cells", cell_list(rec),
                 [(0x30000008, 4, value, False), (0x30000010, 1, v10 & 0xFF, False), (0x30000010, 4, v10, False),
                  (STACK_TOP, 4, SENTINEL, False)])
            c.eq(f"{what} x_cells {value:x}: stubs and lost entries", (rec.stubs, rec.lost), ([], 0))
            c.eq(f"{what} x_cells {value:x}: conditional instructions", branch_list(rec),
                 [(cells.at("@jb"), xf.XB_JCC, 2, int(below), int(not below), int(below), cells.at("@cmp"), xf.XF_SUB,
                   32, value, 0x100, 3, 0)])
            if rec.branches:
                c.eq(f"{what} x_cells {value:x}: registers at the branch", list(rec.branches[0].regs),
                     regs(eax=value, ecx=0x30000000, edx=value, ebx=v10))
            c.eq(f"{what} x_cells {value:x}: registers at the end", list(rec.end),
                 regs(eax=value + (not below), ecx=0x30000000, edx=value, ebx=v10, esp=STACK_TOP + 4))

        # x_stub: the stub's result is a cell of its own; SETcc, CMOVcc, LOOP and JECXZ are noted.
        rec = by[(stubs.addr, mode, 0)]
        got = stub_call_regs(seed, 0)
        ecx = (got[1] & ~0xFF) | (got[0] == 0)
        less = (ecx - 1) & M32
        want = [(stubs.at("@set"), xf.XB_SETCC, 4, int(got[0] == 0), int(got[0] != 0), int(got[0] == 0), stubs.at("@r"),
                 xf.XF_LOGIC, 32, got[0], 0, 0, 1),
                (stubs.at("@cmov"), xf.XB_CMOV, 5, int(got[0] != 0), int(got[0] == 0), int(got[0] != 0), stubs.at("@r"),
                 xf.XF_LOGIC, 32, got[0], 0, 0, 1),
                (stubs.at("@loop"), xf.XB_LOOP, 2, int(less != 0), int(less == 0), int(less != 0), stubs.at("@loop"),
                 xf.XF_ECX, 32, ecx, 0, 0, 1),
                (stubs.at("@jecxz"), xf.XB_JECXZ, 3, int(less == 0), int(less != 0), int(less == 0), stubs.at("@jecxz"),
                 xf.XF_ECX, 32, less, 0, 0, 1)]
        c.eq(f"{what} x_stub: stub results", [[(x.kind, x.a, x.b, x.value, x.site) for x in group] for group in rec.stubs],
             [[("c", 0, part, got[part], stubs.at("@r")) for part in range(3)]])
        c.ok(f"{what} x_stub: the stub comes before the cell read after it",
             rec.stubs and rec.cells and rec.stubs[0][0].order < rec.cells[0].order)
        c.eq(f"{what} x_stub: cells", cell_list(rec), [(STACK_TOP, 4, SENTINEL, False)])
        c.eq(f"{what} x_stub: conditional instructions", branch_list(rec), want)

        # x_fault: the registers of the faulting instruction.
        rec = by[(fault.addr, mode, 0)]
        c.eq(f"{what} x_fault: terminal", (rec.tkind, rec.ta, rec.tb), (T_FAULT, fault.at("@f"), 0x70000004))
        c.eq(f"{what} x_fault: registers at the fault", list(rec.end), regs(eax=0x70000000))
        c.eq(f"{what} x_fault: cells and conditional instructions", (cell_list(rec), branch_list(rec)), ([], []))

        # x_switch: the table jump with its selector; the table entry it read is a cell.
        rec = by[(switch.addr, mode, 0)]
        c.eq(f"{what} x_switch: table jump", branch_list(rec),
             [(switch.at("@j"), xf.XB_SWITCH, 0, 1, 0, 1, switch.at("@j"), xf.XF_NONE, 0, 1, 0, 0, 0)])
        c.eq(f"{what} x_switch: cells", cell_list(rec),
             [(table + 4, 4, switch.at("@c1"), False), (STACK_TOP, 4, SENTINEL, False)])

        # x_float: the memory operands of x87 thunks, dword by dword.
        rec = by[(floats.addr, mode, 0)]
        c.eq(f"{what} x_float: cells", cell_list(rec),
             [(0x30000008, 4, v8, True), (0x30000010, 4, v10, True), (0x30000014, 4, v14, True),
              (STACK_TOP, 4, SENTINEL, False)])
    print(f"  explore: {len(tested)} functions, {len(records)} records")


# ---- stage: real image -----------------------------------------------------------------------------


def stage_real(c: Checker, args, report: dict) -> None:
    functions = image_mod.load_functions()
    step = max(1, len(functions) // args.functions)
    entries = [f.addr for f in functions[::step]][:args.functions]
    trials = {e: [(meta_mod.seed_for(e, n), FAST, 0) for n in range(args.seeds)] for e in entries}
    out_dir = WORK / "real"
    batch = build_batch.build_batch(entries, out_dir, trials)
    n_insn = sum(f.n_insn for f in batch.functions.values())
    t = batch.timings
    report["real"] = {
        "functions": len(entries), "instructions": n_insn, "thunks": batch.n_thunks, "trials": len(entries) * args.seeds,
        "lift_seconds": round(t["lift"], 2), "lift_functions_per_s": round(len(entries) / t["lift"]),
        "lift_instructions_per_s": round(n_insn / t["lift"]), "compile_seconds": round(t["compile"], 2),
        "link_seconds": round(t["link"], 2),
        "fully_translated": sum(1 for f in batch.functions.values() if not f.unsupported),
    }
    print(f"  batch: {len(entries)} functions, {n_insn} instructions, {batch.n_thunks} thunks; lift {t['lift']:.2f}s, "
          f"compile {t['compile']:.2f}s, link {t['link']:.2f}s")

    image = image_mod.flat_image_path()
    env = WORK / "real.env"
    write_env(env, (image.stat().st_size + PAGE - 1) & ~(PAGE - 1))
    outputs = []
    for n in (1, 2):
        out = out_dir / f"results{n}.txt"
        t0 = time.perf_counter()
        proc = run([batch.runner, "--image", image, "--jobs", batch.job_file, "--env", env, "--out", out,
                    "--cov", out_dir / f"cov{n}.txt"])
        seconds = time.perf_counter() - t0
        if not c.eq(f"real run {n}: exit status", proc.returncode, 0):
            print(proc.stderr[-2000:])
            return
        outputs.append(out.read_bytes())
        print(f"  run {n}: {proc.stderr.strip().splitlines()[-1]}")
        report["real"][f"run{n}_seconds"] = round(seconds, 2)
    c.ok("real: two runs give identical result files", outputs[0] == outputs[1])
    # The same job once more with exploration records: nothing a trial produces may change,
    # and what a record says a trial was given is what the model gives it.
    records = run_explored(c, "real", batch.runner, image, batch.job_file, env, out_dir)
    c.ok("real: the explored run gives the result file of the plain runs",
         (out_dir / "explored.out").read_bytes() == outputs[0])
    n_cells = n_stub_results = 0
    for rec in records:
        what = f"real {rec.entry:x}/{rec.seed:x}"
        c.eq(f"{what}: initial registers", list(rec.init), init_gpr(rec.seed))
        for group in rec.stubs:
            first = group[0]
            want = stub_call_regs(rec.seed, first.a) if first.kind == "c" else stub_insn_regs(rec.seed, first.a)
            c.eq(f"{what}: result of stub {first.a}", [x.value for x in group], list(want))
            n_stub_results += 1
        n_cells += len(rec.cells)
    report["real"].update(explore_records=len(records), explore_cells=n_cells, explore_stub_results=n_stub_results)
    print(f"  exploration records: {len(records)}, with {n_cells} memory cells and {n_stub_results} stub results")
    c.ok("real: two runs give identical coverage files",
         (out_dir / "cov1.txt").read_bytes() == (out_dir / "cov2.txt").read_bytes())
    rows = [line.split() for line in outputs[0].decode().splitlines()]
    c.eq("real: result lines", len(rows), len(entries) * args.seeds)
    status = collections.Counter(int(r[3]) for r in rows)
    kinds = collections.Counter(int(r[4]) for r in rows if r[3] == "0")
    c.eq("real: harness failures", status[S_HARNESS], 0)
    covered = total = executed = 0
    for row in (line.split() for line in (out_dir / "cov1.txt").read_text().splitlines()):
        if row[0] == "F":
            total += int(row[2])
            covered += int(row[3])
        else:
            executed += int(row[4])
    report["real"].update(status={str(k): v for k, v in sorted(status.items())},
                          terminal_kinds={str(k): v for k, v in sorted(kinds.items())},
                          instruction_coverage=round(covered / max(total, 1), 4), instructions_executed=executed)
    print(f"  status {dict(sorted(status.items()))}, terminal kinds {dict(sorted(kinds.items()))}, "
          f"instructions reached {covered}/{total}, executed {executed}")

    # Which instructions the lifter does not translate, over the whole inventory.
    t0 = time.perf_counter()
    hist, reasons = collections.Counter(), collections.Counter()
    n_insn = clean = 0
    thunks = set()
    for lifted, _ in build_batch.lift_many([f.addr for f in functions], keep_code=False):
        n_insn += lifted.n_insn
        clean += not lifted.unsupported
        thunks.update(lifted.thunks)
        for _, mnemonic, _, reason in lifted.unsupported:
            hist[mnemonic] += 1
            reasons[reason] += 1
    seconds = time.perf_counter() - t0
    report["population"] = {
        "functions": len(functions), "instructions": n_insn, "seconds": round(seconds, 1),
        "functions_per_s": round(len(functions) / seconds), "instructions_per_s": round(n_insn / seconds),
        "fully_translated": clean, "fully_translated_fraction": round(clean / len(functions), 6),
        "distinct_thunks": len(thunks), "unsupported_mnemonics": dict(hist.most_common()),
        "unsupported_reasons": dict(reasons.most_common()),
    }
    print(f"  inventory: {len(functions)} functions, {n_insn} instructions lifted in {seconds:.1f}s; "
          f"{clean} ({100.0 * clean / len(functions):.3f}%) fully translated")
    print(f"  not translated: {dict(hist.most_common())}")

    # Seeded trials rarely reach the image's VEX-encoded and x87 environment
    # instructions (they sit behind CPU-feature globals and special operands),
    # so each of their thunks must be one that a synthetic case runs.
    in_image = {name for name in thunks if is_new_state_thunk(name)}
    in_suites = suite_thunks(c, build_avx_suite()) | suite_thunks(c, build_x87env_suite())
    c.eq("real: VEX and environment thunks of the image that no synthetic case runs", sorted(in_image - in_suites), [])
    report["population"]["vex_and_environment_thunks"] = sorted(in_image)
    print(f"  VEX and environment thunks of the image: {len(in_image)}, all in the synthetic suites: "
          f"{in_image <= in_suites}")


STAGES = {"flags": stage_flags, "vectors": stage_vectors, "synthetic": stage_synthetic, "explore": stage_explore,
          "real": stage_real}


def main() -> int:
    ap = argparse.ArgumentParser(description="Self-test of the lifted side.")
    ap.add_argument("--only", choices=sorted(STAGES), action="append", help="run only this stage (repeatable)")
    ap.add_argument("--no-real", action="store_true", help="skip the stage that needs the game image")
    ap.add_argument("--flag-iters", type=int, default=20000, help="random operand sets per flag-helper family")
    ap.add_argument("--vectors", type=int, default=6000, help="random instruction vectors against the host")
    ap.add_argument("--functions", type=int, default=2000, help="functions of the game image in the real stage")
    ap.add_argument("--seeds", type=int, default=4, help="trials per function in the real stage")
    args = ap.parse_args()
    stages = args.only or [s for s in STAGES if not (args.no_real and s == "real")]
    if "real" in stages and not image_mod.IMAGE_PATH.exists():
        print("game image not present: skipping the real stage")
        stages.remove("real")

    c = Checker()
    report: dict = {}
    ok = True
    for name in STAGES:
        if name not in stages:
            continue
        since = len(c.failures)
        t0 = time.perf_counter()
        try:
            STAGES[name](c, args, report)
        except toolchain.BuildError as error:
            c.ok(f"{name}: build\n{str(error)[:3000]}", False)
        ok &= c.report(f"{name} {time.perf_counter() - t0:.1f}s", since)
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "report.json").write_text(json.dumps(report, indent=1) + "\n", encoding="ascii", newline="\n")
    print(f"{c.checks} checks, {len(c.failures)} failures")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
