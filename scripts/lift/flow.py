"""Static control flow of one function (docs/lifted_tier.md, "Static reachability").

Flow lists the static successors of every instruction of a body: fall-through,
direct branches, the instruction after a call (the stub returns there) and a
direct call's target when it lies in the body, and the targets of jump tables
recovered from the image. static_reach marks the instructions a path of such
edges leads to from the entry and names what the others are. That set is the
ledger's second denominator, so this file is part of the batch key;
frontier.py and the directed search use the same graph.
"""
from __future__ import annotations

from capstone import x86_const as X

from image import IMAGE_BASE, load_image
from meta import in_any_function

COND_IDS = frozenset(getattr(X, "X86_INS_" + n) for n in (
    "JAE", "JA", "JBE", "JB", "JCXZ", "JECXZ", "JE", "JGE", "JG", "JLE", "JL", "JNE", "JNO", "JNP", "JNS", "JO", "JP",
    "JS", "LOOP", "LOOPE", "LOOPNE"))
ECX_COND_IDS = frozenset(getattr(X, "X86_INS_" + n) for n in ("JCXZ", "JECXZ", "LOOP", "LOOPE", "LOOPNE"))
END_IDS = frozenset(getattr(X, "X86_INS_" + n) for n in (
    "RET", "RETF", "RETFQ", "IRET", "IRETD", "INT3", "UD2", "HLT", "INT", "INT1", "INTO", "SYSCALL", "SYSENTER"))
PADDING_IDS = frozenset(getattr(X, "X86_INS_" + n) for n in ("INT3", "NOP"))
REG32 = {}
for _full, _names in (("eax", ("EAX", "AX", "AL", "AH")), ("ecx", ("ECX", "CX", "CL", "CH")),
                      ("edx", ("EDX", "DX", "DL", "DH")), ("ebx", ("EBX", "BX", "BL", "BH")), ("esp", ("ESP", "SP")),
                      ("ebp", ("EBP", "BP")), ("esi", ("ESI", "SI")), ("edi", ("EDI", "DI"))):
    for _name in _names:
        REG32[getattr(X, "X86_REG_" + _name)] = _full
# What an instruction is that no static path from the entry leads to.
OUTSIDE_CLASSES = ("padding", "table data", "no static path")


def mnemonic(ins) -> str:
    m = ins.mnemonic
    return m.rsplit(" ", 1)[1] if " " in m else m


def is_filler(ins) -> bool:
    """mov/xchg reg, reg and lea reg, [reg]: the multi-byte fillers between functions."""
    if mnemonic(ins) not in ("lea", "mov", "xchg") or len(ins.operands) != 2:
        return False
    a, b = ins.operands
    if a.type != X.X86_OP_REG:
        return False
    if b.type == X.X86_OP_REG:
        return a.reg == b.reg
    return b.type == X.X86_OP_MEM and b.mem.base == a.reg and b.mem.index == 0 and b.mem.disp == 0 \
        and mnemonic(ins) == "lea"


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
        # Per table, case by case: the instruction the case jumps to, None for a case that
        # leaves the body (the tail of another function). A table ends before the next table
        # of the function and at the first dword that is not the address of code.
        self.table_targets: dict[int, list[int | None]] = {}
        self.table_bytes: set[int] = set()
        for t, disp in enumerate(tables):
            end = tables[t + 1] if t + 1 < len(tables) else disp + 4 * 4096
            targets: list[int | None] = []
            for a in range(disp, end, 4):
                off = a - IMAGE_BASE
                if off < 0 or off + 4 > len(image):
                    break
                v = int.from_bytes(image[off:off + 4], "little")
                if v not in self.index and not in_any_function(v):
                    break
                targets.append(self.index.get(v))
            while targets and targets[-1] is None:
                targets.pop()  # what follows the last case of the body is not known to be a case
            self.table_bytes.update(range(disp, disp + 4 * len(targets)))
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
                    cases = self.table_targets[ops[0].mem.disp & 0xFFFFFFFF]
                    self.succ.append(tuple(dict.fromkeys(k for k in cases if k is not None)))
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
        self._stack: list | None = None

    @property
    def stack(self) -> list[tuple[int | None, int | None] | None]:
        if self._stack is None:
            self._stack = self._stack_offsets()
        return self._stack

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

    def outside_class(self, k: int) -> str:
        """Class (OUTSIDE_CLASSES) of an instruction no static path from the entry leads to."""
        ins = self.insns[k]
        if self.addrs[k] in self.table_bytes:
            return "table data"
        if ins.id in PADDING_IDS or is_filler(ins):
            return "padding"
        return "no static path"


def static_reach(flow: Flow) -> tuple[int, dict[str, int]]:
    """(bitmap, outside): bit k of the bitmap is set when a path of static edges leads from
    the entry to the function's k-th instruction; outside counts the other instructions by
    class. Static edges are fall-through, direct jumps and conditional branches inside the
    body, the instruction after every call, a direct call's target inside the body, and the
    targets of jump tables recovered from the image."""
    reached = flow.reachable([flow.entry]) if flow.entry is not None else set()
    bitmap = 0
    for k in reached:
        bitmap |= 1 << k
    outside = {name: 0 for name in OUTSIDE_CLASSES}
    for k in range(flow.n):
        if k not in reached:
            outside[flow.outside_class(k)] += 1
    return bitmap, outside
