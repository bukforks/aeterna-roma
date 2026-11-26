"""Measures what stops the differential trials short of full instruction coverage.

    python scripts/lift/frontier.py --probe --workers 8
    python scripts/lift/frontier.py --entries 10001000 --verbose
    python scripts/lift/frontier.py --json generated/lifted/frontier.json

Reads the batch results of the current tools (generated/lifted/batches) and,
for every verified function that matching trials do not reach in full, puts
each instruction they do not reach into one class (docs/lifted_tier.md,
"Coverage frontier"):

  excluded   a trial reached it, but that trial was excluded from comparison
             (reference timeout, lifted budget, foreign address, ...). With
             --probe the trials the reference gave up are run on the lifted
             side alone, in step mode, to see what they would have reached.
  frontier   no trial reached it and it is the static successor of an
             instruction matching trials did reach. The class says what kept
             the trials from going on: a conditional branch whose other side
             was never taken (by what its condition is computed from), a jump
             table entry that was never selected, a fault or an exception at
             the instruction before it (by faulting address and by where the
             pointer came from), the step budget.
  behind     reachable from a frontier instruction through other unreached
             instructions; counted for the class of the nearest one.
  detached   not reachable from the entry along static edges: padding, table
             data decoded as instructions, and code only exception tables or
             unrecovered indirect transfers lead to.

The classes of a branch condition and of a faulting pointer come from a
backward scan over straight-line code: it names where the deciding value was
defined (a call stub's result, a load through a pointer, a stack slot, a
global, an initial register, an x87/SSE comparison). It is a classification
for planning, not a proof; "unknown" is what it could not follow.

Every matching trial of a batch counts, the extra trials included, so the
table is about what is left after them. --first-trials leaves the extra trials
out and classifies what a function's first trials alone do not reach, which is
the measurement to compare a run with extra trials against.

Nothing here feeds the ledger. The tool only reads batch results; --probe
additionally builds runners under each batch directory. A trial with input
overrides that the reference gave up is not probed.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from capstone import x86_const as X  # noqa: E402

import batch_verify as bv  # noqa: E402
import build_batch  # noqa: E402
import driver  # noqa: E402
from image import IMAGE_BASE, flat_image_path, function_index, load_image  # noqa: E402
from meta import STUB_KINDS, build_meta  # noqa: E402

PROBE_BUDGET = 2_000_000  # steps a probed trial may run on the lifted side
SCAN_LIMIT = 96           # instructions a backward scan looks at
TRACE_DEPTH = 8

COND_IDS = frozenset(getattr(X, "X86_INS_" + n) for n in (
    "JAE", "JA", "JBE", "JB", "JCXZ", "JECXZ", "JE", "JGE", "JG", "JLE", "JL", "JNE", "JNO", "JNP", "JNS", "JO", "JP",
    "JS", "LOOP", "LOOPE", "LOOPNE"))
ECX_COND_IDS = frozenset(getattr(X, "X86_INS_" + n) for n in ("JCXZ", "JECXZ", "LOOP", "LOOPE", "LOOPNE"))
END_IDS = frozenset(getattr(X, "X86_INS_" + n) for n in (
    "RET", "RETF", "RETFQ", "IRET", "IRETD", "INT3", "UD2", "HLT", "INT", "INT1", "INTO", "SYSCALL", "SYSENTER"))
PADDING_IDS = frozenset(getattr(X, "X86_INS_" + n) for n in ("INT3", "NOP"))
FP_COMPARE = frozenset({"comiss", "ucomiss", "comisd", "ucomisd", "fcomi", "fcomip", "fucomi", "fucomip", "fcompi",
                        "fucompi", "sahf", "fnstsw", "ptest"})
REG32 = {}
for _full, _names in (("eax", ("EAX", "AX", "AL", "AH")), ("ecx", ("ECX", "CX", "CL", "CH")),
                      ("edx", ("EDX", "DX", "DL", "DH")), ("ebx", ("EBX", "BX", "BL", "BH")), ("esp", ("ESP", "SP")),
                      ("ebp", ("EBP", "BP")), ("esi", ("ESI", "SI")), ("edi", ("EDI", "DI"))):
    for _name in _names:
        REG32[getattr(X, "X86_REG_" + _name)] = _full
STUB_REGS = ("eax", "ecx", "edx")
COPIES = frozenset({"mov", "movzx", "movsx", "cmove", "cmovne", "cmova", "cmovae", "cmovb", "cmovbe", "cmovg",
                    "cmovge", "cmovl", "cmovle", "cmovs", "cmovns", "cmovo", "cmovno", "cmovp", "cmovnp", "xchg"})
# Most external first: the class reported for a comparison of two values.
SOURCE_RANK = ("call result", "stub insn result", "field of call result", "field via loaded pointer",
               "field via stack argument", "field via register argument", "field via global pointer",
               "field (pointer unknown)", "stack argument", "stack local", "stack slot", "global", "teb",
               "register argument", "x87/SSE comparison", "flags", "unknown", "stack address", "constant")
FIELD_VIA = {"call result": "field of call result", "register argument": "field via register argument",
             "stack argument": "field via stack argument", "global": "field via global pointer",
             "unknown": "field (pointer unknown)", "flags": "field (pointer unknown)",
             "x87/SSE comparison": "field (pointer unknown)", "stub insn result": "field (pointer unknown)"}
EXCLUSION_RANK = ("ref_timeout", "lift_budget", "lift_foreign", "lift_unsupported", "ref_harness", "lift_harness")
EXC_NAMES = {1: "divide error", 2: "breakpoint", 3: "illegal instruction", 4: "privileged instruction",
             5: "fp exception", 6: "trap instruction", 7: "other exception"}
FIRST_TAGS = ("fast", "step")  # the result files of a function's first trials; extra trials are extra*


def mnemonic(ins) -> str:
    m = ins.mnemonic
    return m.rsplit(" ", 1)[1] if " " in m else m


# ---- static control flow ------------------------------------------------------------


class Flow:
    """Instructions of one function with their static successors."""

    def __init__(self, meta) -> None:
        self.meta = meta
        self.insns = meta.insns
        self.addrs = [ins.address for ins in self.insns]
        self.index = {a: k for k, a in enumerate(self.addrs)}
        self.n = len(self.insns)
        image = load_image()
        tables = sorted({op.mem.disp & 0xFFFFFFFF for ins in self.insns if ins.id == X.X86_INS_JMP
                         for op in ins.operands if op.type == X.X86_OP_MEM and op.mem.scale == 4 and op.mem.index})
        self.table_targets: dict[int, list[int]] = {}
        self.table_bytes: set[int] = set()
        for t, disp in enumerate(tables):
            end = tables[t + 1] if t + 1 < len(tables) else disp + 4 * 4096
            targets = []
            for a in range(disp, end, 4):
                off = a - IMAGE_BASE
                if off < 0 or off + 4 > len(image):
                    break
                v = int.from_bytes(image[off:off + 4], "little")
                if v not in self.index:
                    break
                targets.append(self.index[v])
                self.table_bytes.update(range(a, a + 4))
            self.table_targets[disp] = targets
        for lo, hi in meta.windows:
            self.table_bytes.update(range(lo, hi))
        self.succ: list[tuple[int, ...]] = []
        self.kind: list[str] = []  # "cond", "switch", "jmp", "call", "end", "flow"
        for k, ins in enumerate(self.insns):
            nxt = self.index.get(ins.address + ins.size)
            fall = (nxt,) if nxt is not None else ()
            ops = ins.operands
            if ins.id in COND_IDS:
                target = self.index.get(ops[0].imm & 0xFFFFFFFF) if ops and ops[0].type == X.X86_OP_IMM else None
                self.kind.append("cond")
                self.succ.append(fall + ((target,) if target is not None and (target,) != fall else ()))
            elif ins.id == X.X86_INS_JMP:
                if ops[0].type == X.X86_OP_IMM:
                    target = self.index.get(ops[0].imm & 0xFFFFFFFF)
                    self.kind.append("jmp")
                    self.succ.append((target,) if target is not None else ())
                elif ops[0].type == X.X86_OP_MEM and (ops[0].mem.disp & 0xFFFFFFFF) in self.table_targets:
                    self.kind.append("switch")
                    self.succ.append(tuple(dict.fromkeys(self.table_targets[ops[0].mem.disp & 0xFFFFFFFF])))
                else:
                    self.kind.append("end")
                    self.succ.append(())
            elif ins.id == X.X86_INS_CALL:
                # The stub returns to the next instruction; a call into the body runs for real.
                inner = self.index.get(ops[0].imm & 0xFFFFFFFF) if ops[0].type == X.X86_OP_IMM else None
                self.kind.append("call")
                self.succ.append(fall + ((inner,) if inner is not None and (inner,) != fall else ()))
            elif ins.id in END_IDS:
                self.kind.append("end")
                self.succ.append(())
            else:
                self.kind.append("flow")
                self.succ.append(fall)
        self.pred: list[list[int]] = [[] for _ in range(self.n)]
        for k, ss in enumerate(self.succ):
            for s in ss:
                self.pred[s].append(k)
        self.entry = self.index.get(meta.fn.addr)
        self._acc: dict[int, tuple[frozenset, frozenset]] = {}
        self.stack = self._stack_offsets()

    def _stack_offsets(self) -> list[tuple[int | None, int | None] | None]:
        """(ESP, EBP) before each instruction, relative to ESP at the entry; None where not
        known. The model's call stubs decide what a call does to ESP, so this follows them."""
        out: list = [None] * self.n
        if self.entry is None:
            return out
        out[self.entry] = (0, None)
        todo = [self.entry]
        esp_id, ebp_id = X.X86_REG_ESP, X.X86_REG_EBP
        while todo:
            k = todo.pop()
            esp, ebp = out[k]
            ins = self.insns[k]
            m = mnemonic(ins)
            ops = ins.operands
            first = ops[0] if ops else None
            dst = first.reg if first is not None and first.type == X.X86_OP_REG else 0
            if m == "push":
                esp = esp - first.size if esp is not None else None
            elif m == "pop":
                esp = esp + first.size if esp is not None else None
                if dst == ebp_id:
                    ebp = None
                elif dst == esp_id:
                    esp = None
            elif m in ("pushfd", "popfd"):
                esp = None if esp is None else esp - 4 if m == "pushfd" else esp + 4
            elif m == "call":
                pop = self.meta.calls.get(ins.address + ins.size, (0, False))[0]
                esp = esp + pop if esp is not None else None
            elif m == "leave":
                esp, ebp = (ebp + 4 if ebp is not None else None), None
            elif dst == esp_id:
                src = ops[1] if len(ops) > 1 else None
                if m in ("add", "sub") and src is not None and src.type == X.X86_OP_IMM and esp is not None:
                    esp = esp + src.imm if m == "add" else esp - src.imm
                elif m == "mov" and src is not None and src.type == X.X86_OP_REG and src.reg == ebp_id:
                    esp = ebp
                elif m == "lea" and src is not None and src.mem.index == 0 and src.mem.base in (esp_id, ebp_id):
                    base = esp if src.mem.base == esp_id else ebp
                    esp = base + src.mem.disp if base is not None else None
                else:
                    esp = None
            elif dst == ebp_id and m not in ("cmp", "test"):
                src = ops[1] if len(ops) > 1 else None
                ebp = esp if m == "mov" and src is not None and src.type == X.X86_OP_REG and src.reg == esp_id else None
            for s in self.succ[k]:
                if out[s] is None:
                    out[s] = (esp, ebp)
                    todo.append(s)
        return out

    def slot_offset(self, k: int, op) -> int | None:
        """Offset from the entry ESP of an ESP- or EBP-relative memory operand without index."""
        state = self.stack[k]
        mem = op.mem
        if state is None or mem.index != 0:
            return None
        base = state[0] if mem.base == X.X86_REG_ESP else state[1] if mem.base == X.X86_REG_EBP else None
        return base + mem.disp if base is not None else None

    def falls_into(self, k: int) -> bool:
        """The instruction before k in address order runs on into k."""
        return k > 0 and self.kind[k - 1] in ("flow", "cond", "call") and k in self.succ[k - 1]

    def access(self, k: int) -> tuple[frozenset, frozenset]:
        got = self._acc.get(k)
        if got is None:
            try:
                read, written = self.insns[k].regs_access()
            except Exception:  # capstone has no access data for a few instructions
                read, written = (), ()
            got = (frozenset(REG32.get(r, r) for r in read), frozenset(REG32.get(r, r) for r in written))
            self._acc[k] = got
        return got

    def reachable(self, roots) -> set[int]:
        seen = set(roots)
        todo = list(roots)
        while todo:
            for s in self.succ[todo.pop()]:
                if s not in seen:
                    seen.add(s)
                    todo.append(s)
        return seen

    def cyclic(self) -> set[int]:
        """Instructions that lie on a static cycle."""
        index: dict[int, int] = {}
        low: dict[int, int] = {}
        on: set[int] = set()
        stack: list[int] = []
        out: set[int] = set()
        for root in range(self.n):
            if root in index:
                continue
            work = [(root, 0)]
            index[root] = low[root] = len(index)
            stack.append(root)
            on.add(root)
            while work:
                v, i = work[-1]
                if i < len(self.succ[v]):
                    work[-1] = (v, i + 1)
                    w = self.succ[v][i]
                    if w not in index:
                        index[w] = low[w] = len(index)
                        stack.append(w)
                        on.add(w)
                        work.append((w, 0))
                    elif w in on:
                        low[v] = min(low[v], index[w])
                else:
                    work.pop()
                    if work:
                        low[work[-1][0]] = min(low[work[-1][0]], low[v])
                    if low[v] == index[v]:
                        comp = []
                        while True:
                            w = stack.pop()
                            on.discard(w)
                            comp.append(w)
                            if w == v:
                                break
                        if len(comp) > 1 or v in self.succ[v]:
                            out.update(comp)
        return out


# ---- where a value comes from ----------------------------------------------------------


class Tracer:
    def __init__(self, flow: Flow) -> None:
        self.f = flow

    def reg(self, k: int, reg: str, depth: int = 0) -> str:
        """Class of the value `reg` holds just before instruction k."""
        f = self.f
        if depth > TRACE_DEPTH:
            return "unknown"
        if reg in ("esp", "ebp"):
            return "stack address"
        j = k
        for _ in range(SCAN_LIMIT):
            if not f.falls_into(j):
                break
            j -= 1
            ins = f.insns[j]
            if ins.id == X.X86_INS_CALL:
                if reg in STUB_REGS:
                    return "call result"
                continue
            if ins.id in STUB_KINDS:
                if reg in f.access(j)[1]:
                    return "stub insn result"
                continue
            if reg in f.access(j)[1]:
                return self.definition(j, reg, depth)
        else:
            return "unknown"
        if j == f.entry:
            return "register argument"
        return "unknown"

    def definition(self, j: int, reg: str, depth: int) -> str:
        ins = self.f.insns[j]
        m = mnemonic(ins)
        ops = ins.operands
        if m == "fnstsw":
            return "x87/SSE comparison"
        if m in COPIES and len(ops) == 2:
            return self.operand(j, ops[1], depth)
        if m == "lea" and len(ops) == 2:
            mem = ops[1].mem
            base = REG32.get(mem.base) or REG32.get(mem.index)
            return self.reg(j, base, depth + 1) if base else "constant"
        if m == "pop":
            return "stack slot"
        if m.startswith("set"):
            return "flags"
        if m in ("xor", "sub", "sbb") and len(ops) == 2 and ops[0].type == ops[1].type == X.X86_OP_REG \
                and ops[0].reg == ops[1].reg:
            return "constant" if m != "sbb" else "flags"
        if m == "imul" and len(ops) == 3:
            return self.operand(j, ops[1], depth)
        if m in ("movd", "cvttss2si", "cvttsd2si", "cvtss2si", "cvtsd2si", "movmskps", "movmskpd", "pmovmskb"):
            return "x87/SSE comparison" if "movmsk" in m else self.operand(j, ops[1], depth)
        if len(ops) >= 1 and ops[0].type == X.X86_OP_REG and REG32.get(ops[0].reg) == reg:
            # Arithmetic on the register: what it held before, or what was combined into it.
            before = self.reg(j, reg, depth + 1)
            if len(ops) == 2 and before in ("constant", "unknown"):
                other = self.operand(j, ops[1], depth)
                return other if other != "constant" else before
            return before
        return "unknown"

    def operand(self, j: int, op, depth: int) -> str:
        if op.type == X.X86_OP_IMM:
            return "constant"
        if op.type == X.X86_OP_REG:
            reg = REG32.get(op.reg)
            return self.reg(j, reg, depth + 1) if reg else "unknown"
        if op.type == X.X86_OP_MEM:
            return self.memory(j, op, depth)
        return "unknown"

    def pointer(self, j: int, op, depth: int = 0) -> str:
        """Class of the register a memory operand is addressed through."""
        mem = op.mem
        if mem.segment == X.X86_REG_FS:
            return "teb"
        base, index = REG32.get(mem.base), REG32.get(mem.index)
        if base in ("esp", "ebp"):
            return "stack address"
        if base is None and index is None:
            return "constant"
        if base is None and mem.disp & 0xFFFFFFFF >= IMAGE_BASE:
            return "constant"  # table in the image, indexed
        return self.reg(j, base or index, depth + 1)

    def memory(self, j: int, op, depth: int) -> str:
        via = self.pointer(j, op, depth)
        if via == "teb":
            return "teb"
        if via == "stack address":
            return self.slot(j, op, depth)
        if via == "constant":
            return "global"
        return FIELD_VIA.get(via, "field via loaded pointer")

    def slot(self, j: int, op, depth: int) -> str:
        """Class of a stack slot: an argument, or what the function stored there."""
        f = self.f
        off = f.slot_offset(j, op)
        if off is None:
            return "stack slot"
        if off >= 4:
            return "stack argument"
        if off >= 0 or depth > TRACE_DEPTH:
            return "stack slot"
        k = j
        for _ in range(SCAN_LIMIT):
            if not f.falls_into(k):
                break
            k -= 1
            ins = f.insns[k]
            ops = ins.operands
            if (len(ops) == 2 and ops[0].type == X.X86_OP_MEM and mnemonic(ins) == "mov"
                    and f.slot_offset(k, ops[0]) == off):
                found = self.operand(k, ops[1], depth + 1)
                return found if found != "stack address" else "constant"
        return "stack local"

    def condition(self, k: int) -> str:
        """Class of the value a conditional branch at k decides on."""
        f = self.f
        ins = f.insns[k]
        if ins.id in ECX_COND_IDS:
            return self.reg(k, "ecx")
        j = k
        for _ in range(SCAN_LIMIT):
            if not f.falls_into(j):
                return "unknown"
            j -= 1
            setter = f.insns[j]
            if setter.id == X.X86_INS_CALL:
                return "unknown"  # flags left by a callee
            if X.X86_REG_EFLAGS in f.access(j)[1]:
                break
        else:
            return "unknown"
        m = mnemonic(setter)
        if m in FP_COMPARE:
            return "x87/SSE comparison"
        found = [self.operand(j, op, 0) for op in setter.operands[:2]]
        found = [s if s != "stack address" else "constant" for s in found] or ["unknown"]
        return min(found, key=SOURCE_RANK.index)

    def fault_pointer(self, k: int) -> str:
        """Class of the pointer the instruction at k dereferences."""
        ins = self.f.insns[k]
        for op in ins.operands:
            if op.type == X.X86_OP_MEM:
                return self.pointer(k, op)
        m = mnemonic(ins)
        for prefix, reg in (("movs", "esi"), ("cmps", "esi"), ("lods", "esi"), ("stos", "edi"), ("scas", "edi"),
                            ("xlat", "ebx"), ("outs", "esi"), ("ins", "edi")):
            if m.startswith(prefix):
                return self.reg(k, reg)
        return "stack address"  # push, pop, call, ret, leave, enter


def address_class(b: int) -> str:
    if b == 0xFFFFFFFF:
        return "general protection (alignment)"
    if b < 0x10000:
        return "null or small integer"
    if b < IMAGE_BASE:
        return "below the image"
    if b < 0x20000000:
        return "image to arena gap"
    if 0xBF800000 <= b < 0xBF810000:
        return "float pattern (-1.0)"
    if b >= 0x80000000:
        return "upper half (unshaped value)"
    return "above the arena (unshaped value)"


# ---- one function ------------------------------------------------------------------------


def classify_function(meta, covered: int, excluded: dict[str, int], terminals: dict[int, list[tuple[int, int, int]]],
                      step_cut: set[int]) -> dict:
    """Classes of the instructions matching trials do not reach.

    covered: bitmap of the instructions matching trials reached. excluded: bitmap per exclusion
    reason of what excluded trials reached. terminals: instruction address -> [(tkind, a, b)] of
    matching trials that ended there. step_cut: addresses at which a matching trial hit its step
    budget. Returns {"classes": Counter of (group, class, detail), "frontier": [...]}.
    """
    flow = Flow(meta)
    tracer = Tracer(flow)
    n = flow.n
    cov = [(covered >> k) & 1 for k in range(n)]
    classes: collections.Counter = collections.Counter()
    examples: dict[tuple, int] = {}
    assigned: dict[int, tuple] = {}

    def put(k: int, key: tuple) -> None:
        assigned[k] = key
        classes[key] += 1
        examples.setdefault(key, flow.addrs[k])

    for k in range(n):
        if cov[k]:
            continue
        for reason in EXCLUSION_RANK:
            if (excluded.get(reason, 0) >> k) & 1:
                put(k, ("excluded", reason, ""))
                break

    cyclic = flow.cyclic()
    sources: list[tuple[int, tuple]] = []
    for k in range(n):
        if cov[k] or k in assigned:
            continue
        addr = flow.addrs[k]
        if addr in step_cut:
            sources.append((k, ("frontier", "step budget", "")))
            continue
        preds = [p for p in flow.pred[k] if cov[p]]
        if not preds:
            continue
        best = None
        for p in preds:
            kind = flow.kind[p]
            if kind == "switch":
                key = ("frontier", "switch target never selected", tracer.reg(
                    p, REG32.get(flow.insns[p].operands[0].mem.index) or "eax"))
            elif kind == "cond":
                loop = "loop exit" if p in cyclic and k not in cyclic else "loop entry or back edge" if (
                    k in cyclic or p in cyclic) else "branch"
                key = ("frontier", "conditional " + loop, tracer.condition(p))
            else:
                ends = terminals.get(flow.addrs[p], [])
                faults = [t for t in ends if t[0] == bv.T_FAULT]
                excs = [t for t in ends if t[0] == bv.T_EXC]
                if faults:
                    kinds = collections.Counter(address_class(t[2]) for t in faults)
                    key = ("frontier", "fault: " + kinds.most_common(1)[0][0], tracer.fault_pointer(p))
                elif excs:
                    key = ("frontier", "exception: " + EXC_NAMES.get(excs[0][2], "other exception"), "")
                elif kind == "call":
                    key = ("frontier", "call into the body does not come back", "")
                else:
                    key = ("frontier", "other", "")
            if best is None or key < best:
                best = key
        sources.append((k, best))

    # Nearest first: breadth-first from all frontier instructions at once, then from what only
    # excluded trials reached (what lies behind those is counted with their exclusion).
    queue = collections.deque()
    seeds_excluded = sorted(assigned)
    for k, key in sources:
        put(k, key)
        queue.append(k)
    queue.extend(seeds_excluded)
    frontier_count = collections.Counter(key for _, key in sources)
    while queue:
        k = queue.popleft()
        for s in flow.succ[k]:
            if not cov[s] and s not in assigned:
                put(s, assigned[k])
                queue.append(s)

    from_entry = flow.reachable([flow.entry]) if flow.entry is not None else set()
    for k in range(n):
        if cov[k] or k in assigned:
            continue
        ins = flow.insns[k]
        if flow.addrs[k] in flow.table_bytes:
            put(k, ("detached", "table data decoded as instructions", ""))
        elif k in from_entry:
            # Reachable from the entry, but only past instructions no trial reached and that
            # have no reached predecessor themselves (the entry itself was never matched).
            put(k, ("detached", "behind an unreached entry", ""))
        elif ins.id in PADDING_IDS or (mnemonic(ins) in ("lea", "mov", "xchg") and len(ins.operands) == 2
                                        and _is_filler(ins)):
            put(k, ("detached", "padding", ""))
        else:
            put(k, ("detached", "no static path from the entry", ""))
    return {"classes": classes, "frontier": frontier_count, "examples": examples}


def _is_filler(ins) -> bool:
    a, b = ins.operands
    if a.type != X.X86_OP_REG:
        return False
    if b.type == X.X86_OP_REG:
        return a.reg == b.reg
    return b.type == X.X86_OP_MEM and b.mem.base == a.reg and b.mem.index == 0 and b.mem.disp == 0 \
        and mnemonic(ins) == "lea"


# ---- batch results -----------------------------------------------------------------------


def winners(results: list[dict]) -> dict[int, tuple[dict, str]]:
    """Function row and batch directory per address, merged like driver.rows_by_address."""
    rows: dict[int, tuple[dict, str]] = {}
    for result in results:
        for row in result["functions"]:
            addr = int(row["address"], 16)
            if addr not in rows or rows[addr][0]["status"] != "mismatch":
                rows[addr] = ({**row, "seeds": result["params"]["seeds"]}, result["dir"])
    return rows


def read_tag(directory: Path, tag: str):
    ref_path, lift_path = directory / f"ref_{tag}.out", directory / f"lift_{tag}.out"
    if not ref_path.exists() or not lift_path.exists():
        return {}, {}, {}
    return bv.read_results(ref_path), bv.read_results(lift_path), bv.read_coverage(directory / f"lift_{tag}.cov")


def probe(directory: Path, wanted: dict[int, list[int]]) -> dict[tuple[int, int], tuple[int, bv.Line]]:
    """Lifted-only step-mode run of trials the reference gave up: {(entry, seed): (bitmap, line)}."""
    work = directory / "probe"
    out, cov, jobs = work / "lift.out", work / "lift.cov", work / "jobs.txt"
    trials = {e: [(s, bv.STEP, PROBE_BUDGET) for s in seeds] for e, seeds in sorted(wanted.items())}
    # An earlier probe of the same directory is reused when it ran exactly these trials.
    ran: dict[int, list[int]] = {}
    if out.exists() and cov.exists() and jobs.exists():
        for line in jobs.read_text(encoding="ascii").splitlines():
            if line.startswith("F "):
                cur = ran.setdefault(int(line.split()[1], 16), [])
            elif line.startswith("T "):
                cur.append(int(line.split()[1], 16))
    if ran != {e: [t[0] for t in ts] for e, ts in trials.items()}:
        batch = build_batch.build_batch(list(trials), work, trials, jobs=1)
        bv._run([batch.runner, "--image", flat_image_path(), "--jobs", batch.job_file, "--env", directory / "env.txt",
                 "--out", out, "--cov", cov], "runner")
        for pattern in ("batch*.c", "batch*.obj", "batch.h", "runner.exe", "runner.pdb"):
            for path in work.glob(pattern):
                path.unlink(missing_ok=True)
    lines, bitmaps = bv.read_results(out), bv.read_coverage(cov)
    return {(e, s): (bitmaps.get((e, s, bv.STEP), 0), lines[(e, s, bv.STEP)])
            for e, seeds in wanted.items() for s in seeds if (e, s, bv.STEP) in lines}


def analyse_batch(task) -> dict:
    directory, entries, do_probe, first_only = task
    directory = Path(directory)
    index = function_index()
    tags = sorted(path.name[4:-4] for path in directory.glob("ref_*.out"))
    data = {tag: read_tag(directory, tag) for tag in tags if tag in FIRST_TAGS or not first_only}
    per_fn: dict[int, dict] = {e: {"covered": 0, "excluded": collections.Counter(), "terminals": {}, "cut": set(),
                                   "given_up": []} for e in entries}
    wanted = set(entries)
    for tag, (ref, lift, cov) in data.items():
        for key, ref_line in ref.items():
            entry, seed, mode = key[0], key[1], key[2]
            if entry not in wanted:
                continue
            fn = per_fn[entry]
            outcome = bv.compare(ref_line, lift.get(key))
            bitmap = cov.get(key, 0)
            if outcome == "match":
                fn["covered"] |= bitmap
                line = lift[key]
                if line.tkind == bv.T_STEP:
                    fn["cut"].add(line.a)
                elif line.tkind in (bv.T_FAULT, bv.T_EXC):
                    fn["terminals"].setdefault(line.a, []).append((line.tkind, line.a, line.b))
            elif outcome != "mismatch":
                fn["excluded"][outcome] |= bitmap
                if outcome.startswith("ref_") and mode == bv.FAST and len(key) == 3:
                    fn["given_up"].append((seed, outcome))
    probed = 0
    if do_probe:
        todo = {e: sorted({s for s, _ in fn["given_up"]}) for e, fn in per_fn.items() if fn["given_up"]}
        if todo:
            got = probe(directory, todo)
            for e, fn in per_fn.items():
                for seed, outcome in fn["given_up"]:
                    hit = got.get((e, seed))
                    if hit is not None:
                        fn["excluded"][outcome] |= hit[0]
                        probed += 1
    out = {"classes": collections.Counter(), "frontier": collections.Counter(), "examples": {}, "functions": 0,
           "uncovered": 0, "probed_trials": probed, "check_failed": []}
    for e in entries:
        fn = per_fn[e]
        meta = build_meta(index[e])
        got = classify_function(meta, fn["covered"], fn["excluded"], fn["terminals"], fn["cut"])
        out["functions"] += 1
        out["uncovered"] += len(meta.insns) - fn["covered"].bit_count()
        out["classes"].update(got["classes"])
        out["frontier"].update(got["frontier"])
        for key, addr in got["examples"].items():
            out["examples"].setdefault(key, []).append((e, addr))
        if fn["covered"].bit_count() != entries[e]:
            out["check_failed"].append((e, fn["covered"].bit_count(), entries[e]))
    return out


# ---- report ---------------------------------------------------------------------------------


def measure(args) -> dict:
    params = driver.params_of(args)
    tools = bv.tool_hash(driver.image_sha256())
    results = driver.current_results(tools, params, args.retry_seeds)
    if not results:
        raise SystemExit("no batch results for the current tools and parameters")
    rows = winners(results)
    only = {int(e, 16) for e in args.entries} if args.entries else None
    by_dir: dict[str, dict[int, int]] = collections.defaultdict(dict)
    summary = collections.Counter()
    for addr, (row, directory) in sorted(rows.items()):
        summary["functions"] += 1
        summary["instructions"] += row["insn_total"]
        if row["status"] != "verified":
            summary["functions not verified"] += 1
            summary["instructions in functions not verified"] += row["insn_total"]
            continue
        summary["verified functions"] += 1
        summary["instructions reached"] += row["insn_covered"]
        if row["insn_covered"] == row["insn_total"]:
            summary["verified functions reached in full"] += 1
        elif only is None or addr in only:
            by_dir[directory][addr] = row["insn_covered"]
    if args.first_trials:
        # What the first trials alone reach: the functions the extra trials completed are back.
        by_dir.clear()
        summary["instructions reached"] = summary["verified functions reached in full"] = 0
        for addr, (row, directory) in sorted(rows.items()):
            if row["status"] == "verified":
                reached = row.get("insn_covered_base", row["insn_covered"])
                summary["instructions reached"] += reached
                if reached == row["insn_total"]:
                    summary["verified functions reached in full"] += 1
                elif only is None or addr in only:
                    by_dir[directory][addr] = reached
    tasks = [(d, entries, args.probe, args.first_trials) for d, entries in sorted(by_dir.items())]
    total = {"classes": collections.Counter(), "frontier": collections.Counter(), "examples": {}, "functions": 0,
             "uncovered": 0, "probed_trials": 0, "check_failed": []}
    with concurrent.futures.ProcessPoolExecutor(max_workers=max(1, min(args.workers, len(tasks) or 1))) as pool:
        for k, got in enumerate(pool.map(analyse_batch, tasks), 1):
            for name in ("classes", "frontier"):
                total[name].update(got[name])
            for key, where in got["examples"].items():
                total["examples"].setdefault(key, [])
                total["examples"][key] += where[:max(0, args.examples - len(total["examples"][key]))]
            for name in ("functions", "uncovered", "probed_trials"):
                total[name] += got[name]
            total["check_failed"] += got["check_failed"]
            if args.verbose:
                print(f"[{k}/{len(tasks)}] {total['functions']} functions", file=sys.stderr, flush=True)
    total["summary"] = dict(summary)
    total["tool_hash"] = tools
    return total


def print_report(total: dict, examples: int) -> None:
    s = total["summary"]
    print(f"functions {s.get('functions', 0)}, verified {s.get('verified functions', 0)}, reached in full "
          f"{s.get('verified functions reached in full', 0)}; instructions {s.get('instructions', 0)}, reached by "
          f"matching trials of verified functions {s.get('instructions reached', 0)}")
    print(f"analysed: {total['functions']} verified functions not reached in full, {total['uncovered']} unreached "
          f"instructions; {s.get('instructions in functions not verified', 0)} instructions are in "
          f"{s.get('functions not verified', 0)} functions that are not verified; "
          f"{total['probed_trials']} given-up trials probed on the lifted side")
    if total["check_failed"]:
        print(f"WARNING: coverage recomputed from the batch files differs from result.json for "
              f"{len(total['check_failed'])} functions, e.g. "
              + ", ".join(f"{e:x} ({a} vs {b})" for e, a, b in total["check_failed"][:5]))
    groups = collections.Counter()
    by_class = collections.Counter()
    for (group, name, detail), count in total["classes"].items():
        groups[group] += count
        by_class[(group, name)] += count
    uncovered = max(1, total["uncovered"])
    print("\nunreached instructions by class (frontier classes include what lies behind them):")
    for group in ("frontier", "excluded", "detached"):
        print(f"  {group:9} {groups[group]:9d} {100 * groups[group] / uncovered:5.1f}%")
    print("\n   count   share  frontier-instructions  class / where the deciding value comes from")
    front_by_class = collections.Counter()
    for (group, name, detail), count in total["frontier"].items():
        front_by_class[(group, name)] += count
    for (group, name), count in by_class.most_common():
        print(f"{count:8d}  {100 * count / uncovered:5.1f}%  {front_by_class[(group, name)]:8d}  {group}: {name}")
        details = [(d, c) for (g, n, d), c in total["classes"].items() if (g, n) == (group, name) and d]
        for detail, c in sorted(details, key=lambda kv: -kv[1]):
            where = ", ".join(f"{e:x}@{a:x}" for e, a in total["examples"].get((group, name, detail), [])[:examples])
            print(f"{c:8d}  {100 * c / uncovered:5.1f}%  {total['frontier'][(group, name, detail)]:8d}"
                  f"      {detail}" + (f"   e.g. {where}" if where else ""))
        if not details and examples:
            where = ", ".join(f"{e:x}@{a:x}" for e, a in total["examples"].get((group, name, ""), [])[:examples])
            if where:
                print(f"{'':27}      e.g. {where}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    driver.add_params(ap)
    ap.add_argument("--entries", nargs="+", metavar="HEX", help="only these functions")
    ap.add_argument("--probe", action="store_true",
                    help="run the trials the reference gave up on the lifted side (builds runners)")
    ap.add_argument("--first-trials", action="store_true",
                    help="leave the extra trials out: classify what the first trials alone do not reach")
    ap.add_argument("--workers", type=int, default=8, help="batch directories analysed in parallel (default 8)")
    ap.add_argument("--examples", type=int, default=2, help="example function@instruction pairs per class (default 2)")
    ap.add_argument("--json", type=Path, help="also write the counts to this file")
    ap.add_argument("--verbose", action="store_true", help="progress on standard error")
    args = ap.parse_args(argv)
    if args.probe:
        driver.prepare_tools()
    total = measure(args)
    print_report(total, args.examples)
    if args.json:
        payload = {
            "tool_hash": total["tool_hash"], "summary": total["summary"], "functions_analysed": total["functions"],
            "unreached_instructions": total["uncovered"], "probed_trials": total["probed_trials"],
            "classes": [{"group": g, "class": n, "detail": d, "instructions": c,
                         "frontier_instructions": total["frontier"][(g, n, d)],
                         "examples": [f"{e:x}@{a:x}" for e, a in total["examples"].get((g, n, d), [])]}
                        for (g, n, d), c in total["classes"].most_common()],
        }
        args.json.write_text(json.dumps(payload, indent=1) + "\n", encoding="ascii", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
