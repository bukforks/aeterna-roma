"""Directed input search (docs/lifted_tier.md, "Directed search").

The seeds reach what random inputs reach. This module reads the exploration
records the runner writes for a trial (runner --explore: the input cells the
trial consumed, the operands behind every conditional instruction, the state
at a fault) and proposes trials that differ from it by one more input
override, chosen so that the trial should go where no trial went yet:

  fault repair   the trial faulted through a register whose value an input
                 cell supplied: that cell gets a fresh arena pointer;
  branch flip    a conditional branch one side of which is not reached: the
                 cell behind an operand of the comparison gets a value for
                 which the comparison goes the other way;
  switch         a table jump with cases not reached: the selector's cell
                 gets each of those cases;
  loop           a trial that ran into the step budget: a branch that went
                 one way many times is made to go the other way at once;
  divide error   the divisor's cell gets a value that divides.

Which cell is behind a register is found by following the register back over
straight-line code to the load, the call or the function entry that gave it
its value, through the additions and scalings in between (Planner.trace); a
cell of equal value is the fallback.

Everything here is planning. A proposed trial is an ordinary trial (seed plus
overrides); batch_verify runs it on the lifted side, keeps it when it reaches
something new, and only counts it after the reference has run it too and the
two results are equal. Nothing depends on time or on random numbers: the same
records give the same proposals in the same order.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from capstone import x86_const as X

from flow import REG32, Flow, mnemonic
from image import IMAGE_BASE, PAGE, load_image
from meta import check_overrides, mix32, seed_for

M32 = 0xFFFFFFFF
S_OK, S_FOREIGN = 0, 2
T_LEAVE, T_FAULT, T_EXC, T_STEP = 1, 2, 3, 4
X_DIV = 1  # lift_model.h: LM_X_DIV
ARENA_LO, ARENA_HI, STACK_TOP, RET_SENTINEL = 0x20000000, 0x60000000, 0x5FF00000, 0xDEAD
# lift_rt.h: LIFT_XF_* (what set the flags) and LIFT_XB_* (kind of conditional instruction)
XF_NONE, XF_ADD, XF_ADC, XF_SUB, XF_SBB, XF_LOGIC, XF_INC, XF_DEC, XF_SHIFT, XF_MUL, XF_BIT, XF_SCAN, XF_LOAD, \
    XF_ECX = range(14)
XB_JCC, XB_JECXZ, XB_LOOP, XB_SETCC, XB_CMOV, XB_SWITCH = range(1, 7)
THUNK_CELL = 0x100
REG_INDEX = {name: n for n, name in enumerate(("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi"))}
HIGH_BYTES = (X.X86_REG_AH, X.X86_REG_CH, X.X86_REG_DH, X.X86_REG_BH)
ESP = 4
STUB_PART = {"eax": 0, "ecx": 1, "edx": 2}  # what a call stub sets, and the part of its result that sets it

# Fresh pointers lie above everything lm_shape_ptr produces and below the stack, one per
# 64 KiB so that offsets of either sign stay inside a block of their own.
FRESH_BASE, FRESH_STEP, FRESH_COUNT = 0x50008000, 0x10000, 0xE00
NEAR = 0x40           # an operand may differ from the cell it is guessed to come from by this much
NEAR_POINTER = 0x400  # ... a faulting pointer by this much
CELLS_PER_OPERAND = 3
VALUES_PER_CELL = 3
MOVES_PER_TARGET = 12
TOKENS_PER_TARGET = 3 * MOVES_PER_TARGET  # proposals one target gets over the whole search of a function
HOT_BRANCH = 32       # executions that make a one-sided branch of a budget-bound trial a loop to cut
SWITCH_CASES = 48     # cases of one table jump proposed per parent
TARGETS_PER_TRIAL = 128  # one-sided branches of one trial that get proposals
TRACE_STEPS = 600     # instructions one register trace looks at
TRACE_LEAVES = 6      # sources one register trace follows a value to
FLOATS = (0x3F800000, 0x3F000000, 0x40000000, 0xBF800000, 0x42C80000, 0x3E800000, 0x40400000, 0x41200000)


def signed(v: int) -> int:
    v &= M32
    return v - (1 << 32) if v & 0x80000000 else v


def unscale(v: int, factor: int) -> tuple[int, bool] | None:
    """(x, whether x is the only one) with factor * x == v (mod 2**32); None when there is
    none. Of several, the one with the high bits clear."""
    if factor == 0:
        return None
    twos = (factor & -factor).bit_length() - 1
    if v & ((1 << twos) - 1):
        return None
    odd = (factor >> twos) & M32
    return (((v & M32) >> twos) * pow(odd, -1, 1 << 32)) & (M32 >> twos), twos == 0


# ---- the model's fill (lift_model.h), for the bytes around a cell narrower than a dword ----


def hash2(a: int, b: int) -> int:
    return mix32(((a * 0x9E3779B1) & M32) ^ mix32((b + 0x7F4A7C15) & M32))


def shape(h: int) -> int:
    kind = h & 7
    if kind < 3:
        return 0x20000000 + (((h >> 3) % (0x30000000 >> 4)) << 4)
    if kind == 3:
        return 0
    if kind == 4:
        return (h >> 3) & 0x3F
    if kind == 5:
        return (h >> 3) & 3
    if kind == 6:
        return FLOATS[(h >> 3) & 7]
    return mix32(h ^ 0xA5A5A5A5)


def fill_dword(seed: int, addr: int) -> int:
    """lm_fill_dword: the pristine dword at a 4-aligned arena address."""
    return RET_SENTINEL if addr == STACK_TOP else shape(hash2(seed, addr >> 2))


def pristine_byte(seed: int, overrides, addr: int) -> int | None:
    """The byte at addr before the trial runs, or None outside arena and image."""
    value = None
    if ARENA_LO <= addr < ARENA_HI:
        value = (fill_dword(seed, addr & ~3) >> (8 * (addr & 3))) & 0xFF
    else:
        image = load_image()
        if 0 <= addr - IMAGE_BASE < len(image):
            value = image[addr - IMAGE_BASE]
        elif 0 <= addr - IMAGE_BASE < (len(image) + PAGE - 1 & ~(PAGE - 1)):
            value = 0
    if value is None:
        return None
    for kind, a, _, v in overrides:
        if kind == "m" and 0 <= addr - a < 4:
            value = (v >> (8 * (addr - a))) & 0xFF
    return value


# ---- exploration records ---------------------------------------------------------------------


@dataclass(frozen=True)
class Cell:
    """One input a trial consumed, and how to override it."""
    kind: str    # "r" register, "m" memory, "c" call stub result, "i" stubbed instruction result
    a: int       # register number, address, stub counter
    b: int       # part of a stub result
    size: int    # bytes
    value: int
    order: float  # memory cells consumed before it
    site: int = 0  # a stub result: where the stub returned to (call) or stood (instruction)
    thunk: bool = False  # a memory cell first read as the operand of an x87/SSE thunk

    @property
    def ident(self) -> tuple:
        return self.kind, self.a, self.b


@dataclass
class Branch:
    addr: int
    type: int
    cc: int
    n_taken: int
    n_not: int
    first: int
    f_eip: int
    f_kind: int
    f_bits: int
    a: int
    b: int
    a2: int
    b2: int
    n_cells: int
    n_stubs: int
    regs: tuple


@dataclass
class Record:
    entry: int
    seed: int
    mode: int
    status: int
    tkind: int
    ta: int
    tb: int
    insns: int
    events: int
    pages: int
    ovr_id: int
    init: tuple = ()
    end: tuple = ()
    cells: list = field(default_factory=list)    # memory cells, in the order of their first read
    stubs: list = field(default_factory=list)    # (cells of one stub, in stub order)
    branches: list = field(default_factory=list)
    lost: int = 0
    partners: list | None = None  # Planner.partners

    @property
    def key(self) -> tuple:
        return (self.entry, self.seed, self.mode) + ((self.ovr_id,) if self.ovr_id else ())


def parse_records(lines) -> list[Record]:
    """Exploration records of a runner --explore file, in file order."""
    out: list[Record] = []
    cur = None
    for line in lines:
        tag = line[:1]
        p = line.split()
        if tag == "X":
            cur = Record(int(p[1], 16), int(p[2], 16), int(p[3]), int(p[4]), int(p[5]), int(p[6], 16), int(p[7], 16),
                         int(p[8]), int(p[9]), int(p[10]), int(p[11], 16))
            out.append(cur)
        elif tag == "I":
            cur.init = tuple(int(v, 16) for v in p[1:9])
        elif tag == "E":
            cur.end = tuple(int(v, 16) for v in p[1:9])
        elif tag == "M":
            cur.lost += int(p[1])
            for n, item in enumerate(p[2:]):
                addr, size, value = (int(v, 16) for v in item.split(":"))
                cur.cells.append(Cell("m", addr, 0, size & 0xFF, value, n, 0, bool(size & THUNK_CELL)))
        elif tag == "S":
            cur.lost += int(p[1])
            for item in p[2:]:
                n, kind, site, v0, v1, v2, v3, before = (int(v, 16) for v in item.split(":"))
                letter, values = ("c", (v0, v1, v2)) if kind == 0 else ("i", (v0, v1, v2, v3))
                # Between the memory cells read before and after it, in the order of the stubs.
                order = before - 0.5 + min(len(cur.stubs), 4095) / 8192.0
                cur.stubs.append([Cell(letter, n, part, 4, v, order, site) for part, v in enumerate(values)])
        elif tag == "B":
            cur.branches.append(Branch(int(p[1], 16), int(p[2]), int(p[3], 16), int(p[4]), int(p[5]), int(p[6]),
                                       int(p[7], 16), int(p[8], 16) & 0xFF, (int(p[8], 16) >> 8) & 0xFF,
                                       int(p[9], 16), int(p[10], 16), int(p[11], 16), int(p[12], 16), int(p[13]),
                                       int(p[14]), tuple(int(v, 16) for v in p[15:23])))
        elif tag == "L":
            cur.lost += int(p[1])
    return out


def read_records(path) -> list[Record]:
    with open(path, encoding="ascii") as fh:
        return parse_records(fh)


# ---- flag arithmetic ---------------------------------------------------------------------------


def flags_of(kind: int, bits: int, a: int, b: int):
    """(CF, ZF, SF, OF) the flag source leaves for operands a and b; None for a flag it does
    not define here."""
    mask = (1 << bits) - 1
    sign = 1 << (bits - 1)
    a &= mask
    b &= mask
    if kind == XF_SUB:
        r = (a - b) & mask
        return a < b, r == 0, bool(r & sign), bool((a ^ b) & (a ^ r) & sign)
    if kind == XF_ADD:
        r = (a + b) & mask
        return a + b > mask, r == 0, bool(r & sign), bool((a ^ r) & (b ^ r) & sign)
    if kind == XF_LOGIC:
        return False, a == 0, bool(a & sign), False
    if kind == XF_INC:
        r = (a + 1) & mask
        return None, r == 0, bool(r & sign), r == sign
    if kind == XF_DEC:
        r = (a - 1) & mask
        return None, r == 0, bool(r & sign), r == sign - 1
    return None, None, None, None


def condition(cc: int, cf, zf, sf, of):
    """Value of condition code cc (the low nibble of Jcc), or None when a flag it needs is unknown."""
    def both(x, y, fn):
        return None if x is None or y is None else fn(x, y)
    base = cc & 14
    if base == 0:
        got = of
    elif base == 2:
        got = cf
    elif base == 4:
        got = zf
    elif base == 6:
        got = both(cf, zf, lambda x, y: x or y)
    elif base == 8:
        got = sf
    elif base == 10:
        got = None  # parity
    elif base == 12:
        got = both(sf, of, lambda x, y: x != y)
    else:
        lt = both(sf, of, lambda x, y: x != y)
        got = both(zf, lt, lambda x, y: x or y)
    if got is None:
        return None
    return bool(got) != bool(cc & 1)


def taken(br: Branch, kind: int, bits: int, a: int, b: int):
    """Whether the conditional instruction of a record would go its 'taken' way for these operands."""
    if kind == XF_ECX:
        if br.type == XB_JECXZ:
            return a & M32 == 0
        return (a - 1) & M32 != 0  # LOOP; LOOPE/LOOPNE also look at ZF, which is left alone
    return condition(br.cc, *flags_of(kind, bits, a, b))


POINTER = -1  # stands for a fresh pointer in a list of values to try


def values_to_try(br: Branch, kind: int, bits: int, a: int, b: int, want: bool, more=()) -> dict[str, list[int]]:
    """Per operand ("a", "b"): values for which the instruction goes the wanted way while the
    other operand stays, nearest to the comparison's boundary first. `more` lists further
    (side, value) pairs to consider first."""
    mask = (1 << bits) - 1
    sign = 1 << (bits - 1)
    basic = [0, 1, mask, sign, sign - 1, 2]
    pointer = [POINTER] if bits == 32 else []
    probe = FRESH_BASE
    out: dict[str, list[int]] = {"a": [], "b": []}

    def keep(side: str, values, other: int) -> None:
        for v in values:
            real = probe if v == POINTER else v & mask
            if real == ((a if side == "a" else b) & mask):
                continue
            got = taken(br, kind, bits, real, other) if side == "a" else taken(br, kind, bits, other, real)
            if got is want and (v if v == POINTER else real) not in out[side]:
                out[side].append(v if v == POINTER else real)

    keep("a", [v for side, v in more if side == "a"], b)
    keep("b", [v for side, v in more if side == "b"], a)
    if kind == XF_SUB:
        zero_test = (b & mask) == 0
        keep("a", ([POINTER] if zero_test and pointer else []) + [b, b - 1, b + 1] + pointer + basic, b)
        keep("b", [a, a + 1, a - 1] + basic, a)
    elif kind == XF_ADD:
        keep("a", [-b, 1 - b, -1 - b] + basic + pointer, b)
        keep("b", [-a, 1 - a, -1 - a] + basic, a)
    elif kind == XF_LOGIC:
        keep("a", pointer + basic, 0)
    elif kind in (XF_INC, XF_DEC):
        keep("a", [1, 0, 2, mask, sign, sign - 1, sign + 1], 0)
    elif kind == XF_ECX:
        keep("a", [0, 1, 2, 3], 0)
    return out


# ---- planning ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Leaf:
    """Where a register trace ends: the traced value is coef * source + acc (mod 2**32)."""
    total: int         # the traced value
    coef: int
    acc: int
    value: int         # what the source held
    exact: bool        # ... for certain: no scaling by a power of two lies between
    kind: str          # "m" a load, "c" a call stub's result, "r" a register at the entry
    where: int | None  # address of the load when known, return address of the call, register number
    size: int = 4      # bytes loaded
    part: int = 0      # part of the stub result


@dataclass(frozen=True)
class Tie:
    """An operand tied to an input cell: operand = coef * cell + acc (mod 2**32)."""
    cell: Cell
    acc: int = 0
    coef: int = 1

    @property
    def plain(self) -> bool:
        return self.coef == 1 and self.acc == 0

    def operand(self, x: int) -> int:
        """The operand when the cell holds x."""
        return (self.coef * x + self.acc) & M32

    def solve(self, value: int, bits: int = 32) -> int | None:
        """What the cell must hold for the operand (of `bits` bits) to be `value`."""
        width = 8 * self.cell.size
        if self.coef == 1:
            mask = (1 << bits) - 1
            new = (value - self.acc) & mask
            if width > bits:
                return (self.cell.value & ~mask & ((1 << width) - 1)) | new
            return new if new < (1 << width) else None
        if bits != 32:
            return None
        quotient, rest = divmod(signed(value - self.acc), self.coef)
        quotient &= M32
        return quotient if rest == 0 and quotient < (1 << width) else None


@dataclass
class Target:
    key: tuple          # what the proposals are meant to reach: ("br", addr, want), ("fault", eip), ...
    tokens: list        # trials to try, best first


class Planner:
    """Proposes trials for one function from the exploration records of its trials."""

    def __init__(self, flow: Flow) -> None:
        meta = flow.meta
        self.entry = meta.fn.addr
        self.flow = flow
        self.pages = {a & ~(PAGE - 1) for lo, hi in meta.fn.ranges for a in range(lo & ~(PAGE - 1), hi, PAGE)}
        self.image_end = IMAGE_BASE + (len(load_image()) + PAGE - 1 & ~(PAGE - 1))
        self.moved: set[tuple] = set()  # (target key, operands, cell, value) already proposed
        self.served: dict[tuple, int] = {}  # target key -> proposals made for it
        self.tried: set[tuple] = set()  # tokens already proposed

    # -- cells --

    def overridable(self, cell: Cell) -> bool:
        if cell.kind != "m":
            return cell.kind != "r" or cell.a != ESP
        for addr in (cell.a, cell.a + 3):
            page = addr & ~(PAGE - 1)
            if page in self.pages or not (ARENA_LO <= addr < ARENA_HI or IMAGE_BASE <= addr < self.image_end):
                return False
        return True

    def eligible(self, rec: Record, n_cells: int | None = None, n_stubs: int | None = None) -> list[Cell]:
        """Cells consumed before a point of the trial, most recent first; the registers last."""
        cells = rec.cells if n_cells is None else [c for c in rec.cells if c.order < n_cells]
        stubs = rec.stubs if n_stubs is None else rec.stubs[:n_stubs]
        out = [c for c in cells if self.overridable(c)]
        out += [c for group in stubs for c in group]
        out.sort(key=lambda c: -c.order)
        out += [Cell("r", n, 0, 4, v, -1.0) for n, v in enumerate(rec.init) if n != ESP]
        return out

    @staticmethod
    def match(cells: list[Cell], value: int, bits: int, near: int = NEAR) -> list[Tie]:
        """A guess at the cells an operand of `bits` bits with this value came from: equal
        cells first, then cells whose low part is the operand, then near ones."""
        mask = (1 << bits) - 1
        value &= mask
        exact, low, close = [], [], []
        for c in cells:
            width = 8 * c.size
            if width == bits or (bits == 32 and width < 32):
                extended = c.value | (-1 << width if c.value >> (width - 1) & 1 else 0)
                if c.value == value or (width < bits and extended & mask == value):
                    exact.append(Tie(c))
                elif bits == 32 and width == 32 and near:
                    delta = (value - c.value) & M32
                    if delta <= near or delta >= (-near & M32):
                        close.append(Tie(c, delta))
            elif width > bits and c.value & mask == value:
                low.append(Tie(c))
        return (exact or low or close[:2])[:CELLS_PER_OPERAND]

    def override(self, seed: int, overrides: tuple, cell: Cell, value: int) -> tuple | None:
        """The override list with one more override that makes `cell` hold `value`."""
        if cell.kind == "m":
            addr, v = cell.a, value & ((1 << (8 * cell.size)) - 1)
            if cell.size < 4:
                # The override is a dword: the bytes above the cell keep what they hold.
                rest = [pristine_byte(seed, overrides, cell.a + k) for k in range(cell.size, 4)]
                if None in rest or (cell.a + 3) & ~(PAGE - 1) in self.pages:
                    return None
                for k, byte in enumerate(rest, cell.size):
                    v |= byte << (8 * k)
            new = ("m", addr, 0, v & M32)
        else:
            new = (cell.kind, cell.a, cell.b, value & M32)
        return tuple(o for o in overrides if o[:3] != new[:3]) + (new,)

    @staticmethod
    def fresh(overrides: tuple, shift: int = 0) -> int:
        """A pointer of the fresh range that no override of the trial holds yet, neither as it
        stands nor `shift` further on (a cell that reaches its use through an added constant)."""
        used = {o[3] for o in overrides} | {(o[3] + shift) & M32 for o in overrides}
        for k in range(FRESH_COUNT):
            if FRESH_BASE + k * FRESH_STEP not in used:
                return FRESH_BASE + k * FRESH_STEP
        return FRESH_BASE

    def partners(self, rec: Record) -> list[tuple[int, Cell, Cell, int]]:
        """The equalities the trial went through, as far as both sides are tied to input
        cells: (index of the branch record, cell, other cell, other cell minus cell), both
        ways. A cell that moves takes its partners along, or the trial leaves its path."""
        if rec.partners is None:
            found: list[tuple[int, Cell, Cell, int]] = []
            flow = self.flow
            for i, br in enumerate(rec.branches):
                if len(found) >= 32:
                    break
                if br.type != XB_JCC or br.cc & 14 != 4 or br.f_kind != XF_SUB or br.f_bits != 32 or br.a != br.b:
                    continue
                k = flow.index.get(br.f_eip)
                if k is None or mnemonic(flow.insns[k]) != "cmp" or len(flow.insns[k].operands) != 2:
                    continue
                cells = self.eligible(rec, br.n_cells, br.n_stubs)
                left, right = self.both_operands(k, br, flow.insns[k].operands, 32, cells, guess=False)
                left = [t for t in left if t.coef == 1 and t.cell.size == 4]
                right = [t for t in right if t.coef == 1 and t.cell.size == 4]
                if left and right and left[0].cell.ident != right[0].cell.ident:
                    one, two = left[0], right[0]
                    found.append((i, one.cell, two.cell, (one.acc - two.acc) & M32))
                    found.append((i, two.cell, one.cell, (two.acc - one.acc) & M32))
            rec.partners = found
        return rec.partners

    def propose(self, target: tuple, operands: tuple, rec: Record, token: tuple, moves,
                upto: int | None = None, limit: int = MOVES_PER_TARGET) -> list[tuple]:
        """Tokens for the moves (cell, value) not proposed before for this target and operands.
        A cell that an equality before branch record `upto` ties to another cell is also
        proposed together with that cell."""
        index, overrides = token
        seed = seed_for(self.entry, index)
        out = []
        limit = min(limit, 3 * limit - self.served.get(target, 0))  # TOKENS_PER_TARGET for the usual limit
        for cell, value in moves:
            if len(out) >= limit:
                break
            if value is None or value == cell.value or (value == POINTER and cell.size != 4):
                continue
            memo = (target, operands, cell.ident, value)
            if memo in self.moved:
                continue
            self.moved.add(memo)
            if value == POINTER:
                value = self.fresh(overrides)
            new = self.override(seed, overrides, cell, value)
            if new is None or len(new) > 1000:
                continue
            both = new
            for i, first, other, shift in self.partners(rec):
                if first.ident == cell.ident and (upto is None or i < upto) and both is not None:
                    both = self.override(seed, both, other, (value + shift) & M32)
            for candidate in ((index, both), (index, new)) if both is not None and both != new else ((index, new),):
                if candidate in self.tried:
                    continue
                self.tried.add(candidate)
                try:
                    check_overrides(candidate[1])
                except ValueError:
                    continue  # nothing the tools would run
                out.append(candidate)
        self.served[target] = self.served.get(target, 0) + len(out)
        return out

    # -- where a register's value came from --

    def effective_address(self, op, regs: tuple) -> int | None:
        mem = op.mem
        if mem.segment in (X.X86_REG_FS, X.X86_REG_GS):
            return None
        addr = mem.disp
        for reg, scale in ((mem.base, 1), (mem.index, mem.scale)):
            if reg:
                name = REG32.get(reg)
                if name is None or name not in REG_INDEX:
                    return None
                addr += regs[REG_INDEX[name]] * scale
        return addr & M32

    def written_between(self, first: int, last: int) -> set[str] | None:
        """Registers written by instructions first..last-1 when they run one after the other
        in that order; None when they do not."""
        flow = self.flow
        out: set[str] = set()
        if first > last:
            return None
        for j in range(first, last):
            if j + 1 not in flow.succ[j] or flow.kind[j] not in ("flow", "cond", "call"):
                return None
            out.update(r for r in flow.access(j)[1] if r in REG_INDEX)
            if flow.kind[j] == "call":
                out.update(STUB_PART)
        return out

    def trace(self, k: int, reg: str, value: int, regs: tuple | None, written=()) -> list[Leaf]:
        """Follows the value `reg` holds before instruction k back over straight-line code to
        where it came from: a load, a call stub's result or a register at the entry. On the
        way it accounts for constants added, scalings and other registers added in; a second
        register is held at the value it has in `regs` (the registers at a later point, with
        `written` the registers changed between k and that point) and then followed in its
        turn. An empty list when the value was computed in a way this does not follow."""
        flow = self.flow
        leaves: list[Leaf] = []
        total = value & M32
        work = [(k, reg, 1, 0, total, True, frozenset(written))]
        steps = 0
        while work and len(leaves) < TRACE_LEAVES:
            j, reg, coef, acc, xv, exact, done = work.pop()
            written = set(done)
            while True:
                steps += 1
                if steps > TRACE_STEPS:
                    return leaves
                if j == flow.entry:
                    leaves.append(Leaf(total, coef, acc, xv, exact, "r", REG_INDEX[reg]))
                    break
                if j == 0 or not flow.falls_into(j):
                    break
                j -= 1
                ins = flow.insns[j]
                name = mnemonic(ins)
                wrote = {r for r in flow.access(j)[1] if r in REG_INDEX}
                if name == "call":
                    if reg in STUB_PART:
                        leaves.append(Leaf(total, coef, acc, xv, exact, "c", ins.address + ins.size, 4,
                                           STUB_PART[reg]))
                        break
                    written.update(STUB_PART)
                    continue
                if reg not in wrote:
                    written |= wrote
                    continue
                ops = ins.operands
                if name == "pop":
                    leaves.append(Leaf(total, coef, acc, xv, exact, "m", None))
                    break
                if not ops or ops[0].type != X.X86_OP_REG or ops[0].size != 4 or REG32.get(ops[0].reg) != reg:
                    break  # a partial or an implicit write

                def held(r: str | None) -> int | None:
                    """What another register holds before this instruction, when `regs` still says."""
                    if regs is None or r is None or r == reg or r in written:
                        return None
                    return regs[REG_INDEX[r]]

                src = ops[1] if len(ops) > 1 else None
                src_reg = REG32.get(src.reg) if src is not None and src.type == X.X86_OP_REG and src.size == 4 else None
                if name in ("inc", "dec"):
                    step = 1 if name == "inc" else -1
                    acc, xv = acc + coef * step, (xv - step) & M32
                elif name == "neg":
                    coef, xv = -coef, -xv & M32
                elif src is None:
                    break
                elif name in ("add", "sub") and src.type == X.X86_OP_IMM:
                    step = src.imm if name == "add" else -src.imm
                    acc, xv = acc + coef * step, (xv - step) & M32
                elif name in ("add", "sub") and src_reg in REG_INDEX and src_reg != reg:
                    sign = 1 if name == "add" else -1
                    other = held(src_reg)
                    if other is None:
                        break
                    before = (xv - sign * other) & M32
                    work.append((j, src_reg, sign * coef, acc + coef * before, other, True,
                                 frozenset(written | wrote)))
                    acc, xv = acc + coef * sign * other, before
                elif name == "mov" and src_reg in REG_INDEX:
                    reg = src_reg
                elif name in ("mov", "movzx") and src.type == X.X86_OP_MEM:
                    if src.mem.segment in (X.X86_REG_FS, X.X86_REG_GS):
                        break
                    where: int | None = src.mem.disp
                    for r, scale in ((src.mem.base, 1), (src.mem.index, src.mem.scale)):
                        if r and where is not None:
                            v = held(REG32.get(r))
                            where = None if v is None else where + v * scale
                    leaves.append(Leaf(total, coef, acc, xv, exact, "m", None if where is None else where & M32,
                                       src.size))
                    break
                elif name == "lea":
                    mem = src.mem
                    base = REG32.get(mem.base) if mem.base else None
                    index = REG32.get(mem.index) if mem.index else None
                    if (mem.base and base not in REG_INDEX) or (mem.index and index not in REG_INDEX):
                        break
                    scale, disp = mem.scale, mem.disp
                    if base is None and index is None:
                        break
                    if index is None or base is None or base == index:
                        # One register: scale * register + disp.
                        factor = 1 if index is None else scale if base is None else scale + 1
                        got = unscale(xv - disp, factor)
                        if got is None:
                            break
                        acc, coef, xv, reg = acc + coef * disp, coef * factor, got[0], base or index
                        exact = exact and got[1]
                    else:
                        bv, iv = held(base), held(index)
                        if bv is None and iv is None:
                            break
                        index_exact = True
                        if iv is None:
                            got = unscale(xv - bv - disp, scale)
                            if got is None:
                                break
                            iv, index_exact = got
                        if bv is None:
                            bv = (xv - scale * iv - disp) & M32
                        # The index with the base held, later; the base with the index held, now.
                        work.append((j, index, coef * scale, acc + coef * (bv + disp), iv, index_exact,
                                     frozenset(written | wrote)))
                        acc, xv, reg = acc + coef * (scale * iv + disp), bv, base
                elif name == "shl" and src.type == X.X86_OP_IMM:
                    n = src.imm & 31
                    if xv & ((1 << n) - 1):
                        break
                    coef, xv, exact = coef << n, xv >> n, exact and n == 0
                elif name == "imul" and ops[-1].type == X.X86_OP_IMM and ops[-1].imm and \
                        (len(ops) == 2 or REG32.get(ops[1].reg if ops[1].type == X.X86_OP_REG else 0) in REG_INDEX):
                    got = unscale(xv, ops[-1].imm)
                    if got is None:
                        break
                    coef, xv, exact = coef * ops[-1].imm, got[0], exact and got[1]
                    reg = REG32[ops[1].reg] if len(ops) == 3 else reg
                else:
                    break
                written |= wrote
        return leaves

    def ties(self, leaves: list[Leaf], cells: list[Cell]) -> list[Tie]:
        """The input cells the leaves of a trace name. A load from an address the trial did
        not take from an input cell (the function stored there itself) names none."""
        out: list[Tie] = []
        seen: set[tuple] = set()
        for leaf in leaves:
            if leaf.kind == "r":
                found = [c for c in cells if c.kind == "r" and c.a == leaf.where]
            elif leaf.kind == "c":
                found = [c for c in cells if c.kind == "c" and c.site == leaf.where and c.b == leaf.part][:1]
            elif leaf.where is not None:
                found = [c for c in cells if c.kind == "m" and c.a == leaf.where and c.size == leaf.size]
            else:
                found = [c for c in cells if c.kind == "m" and c.size == leaf.size
                         and (c.value == leaf.value or not leaf.exact)]
            found = [c for c in found if (leaf.coef * c.value + leaf.acc) & M32 == leaf.total]
            for c in found[:CELLS_PER_OPERAND]:
                if c.ident not in seen:
                    seen.add(c.ident)
                    out.append(Tie(c, leaf.acc & M32, leaf.coef))
        return out

    def register_ties(self, k: int, reg: str, value: int, regs: tuple | None, cells: list[Cell],
                      written=()) -> list[Tie]:
        return self.ties(self.trace(k, reg, value, regs, written), cells)

    # -- operands of the instruction that set the flags --

    def cell_at(self, op, regs: tuple, cells: list[Cell]) -> Cell | None:
        """The cell a memory operand names, when the trial took the operand from an input cell."""
        addr = self.effective_address(op, regs)
        for c in cells:
            if c.kind == "m" and c.a == addr and c.size == op.size:
                return c
        return None

    def operand_cells(self, k: int, br: Branch, op, value: int, bits: int, cells: list[Cell],
                      guess: bool = True) -> list[Tie]:
        """The cells behind one operand of the flag source (instruction k): the cell at a
        memory operand's address when the trial took it from there, the cells a register
        operand is traced back to, else (with `guess`) cells of equal value."""
        if op.type == X.X86_OP_IMM:
            return []
        if op.type == X.X86_OP_MEM:
            # The input cell at the operand's address, unless the function stored there since.
            cell = self.cell_at(op, br.regs, cells)
            if cell is not None and (cell.value ^ value) & ((1 << bits) - 1) == 0:
                return [Tie(cell)]
        elif op.type == X.X86_OP_REG and REG32.get(op.reg) in REG_INDEX and op.reg not in HIGH_BYTES:
            reg = REG32[op.reg]
            at = self.flow.index.get(br.addr)
            written = self.written_between(k, at) if at is not None else None
            found: list[Tie] = []
            if op.size == 4:
                found = self.register_ties(k, reg, value, br.regs if written is not None else None, cells,
                                           written or ())
            elif written is not None and reg not in written:
                # The low part of a register: the cell the whole register is, if it is one.
                found = [t for t in self.register_ties(k, reg, br.regs[REG_INDEX[reg]], br.regs, cells, written)
                         if t.plain]
            if found:
                return found
        return self.match(cells, value, bits) if guess else []

    def both_operands(self, k: int, br: Branch, ops, bits: int, cells: list[Cell], guess: bool = True) -> list:
        """operand_cells of the two operands of a flag source. The cell one operand names in
        memory is not also taken for the other operand, whatever its value."""
        named = [self.cell_at(op, br.regs, cells) if op.type == X.X86_OP_MEM else None for op in ops]
        out = []
        for n, (op, value) in enumerate(zip(ops, (br.a, br.b))):
            other = named[1 - n]
            found = self.operand_cells(k, br, op, value, bits, cells, guess)
            out.append([t for t in found if other is None or t.cell.ident != other.ident])
        return out

    def flip_moves(self, rec: Record, br: Branch, want: bool, cut: bool = False) -> list[tuple[Cell, int]]:
        """Moves that should send the conditional instruction the wanted way. With `cut` the
        instruction is the busy branch of a loop: values that end the loop one or two rounds
        later are tried too."""
        kind, bits = br.f_kind, br.f_bits or 32
        mask = (1 << bits) - 1
        cells = self.eligible(rec, br.n_cells, br.n_stubs)
        k = self.flow.index.get(br.f_eip)
        setter = self.flow.insns[k] if k is not None else None
        ops = setter.operands if setter is not None else ()
        name = mnemonic(setter) if setter is not None else ""
        sides: dict[str, list[Tie]] = {}
        moves: list[tuple[Cell, int]] = []
        if kind == XF_ECX:
            sides["a"] = self.match(cells, br.a, 32)
        elif kind == XF_SUB and name in ("cmp", "sub") and len(ops) == 2:
            sides["a"], sides["b"] = self.both_operands(k, br, ops, bits, cells)
        elif kind == XF_SUB and name == "neg" and ops:
            sides["b"] = self.operand_cells(k, br, ops[0], br.b, bits, cells)
        elif kind == XF_SUB:
            sides["a"] = self.match(cells, br.a, bits)
            sides["b"] = self.match(cells, br.b, bits)
        elif kind == XF_ADD and len(ops) == 2:
            sides["a"], sides["b"] = self.both_operands(k, br, ops, bits, cells)
        elif kind in (XF_INC, XF_DEC) and ops:
            sides["a"] = self.operand_cells(k, br, ops[0], br.a, bits, cells)
        elif kind == XF_LOGIC and name in ("test", "and", "or") and len(ops) == 2:
            if ops[1].type == X.X86_OP_IMM and name != "or":
                # Bits of one operand under a constant mask: the cell keeps its other bits.
                bit_mask = ops[1].imm & mask
                at = self.cell_at(ops[0], br.regs, cells) if ops[0].type == X.X86_OP_MEM else None
                found = [at] if at is not None else \
                    [c for c in cells if 8 * c.size >= bits and c.value & bit_mask == br.a]
                tries = values_to_try(br, kind, bits, br.a, 0, want)["a"]
                for c in found[:CELLS_PER_OPERAND]:
                    for v in [t & bit_mask for t in tries if t != POINTER][:VALUES_PER_CELL] + [bit_mask, 0]:
                        if taken(br, kind, bits, v, 0) is want:
                            moves.append((c, (c.value & ~bit_mask) | v))
                return moves
            if ops[0].type == ops[1].type == X.X86_OP_REG and ops[0].reg == ops[1].reg:
                sides["a"] = self.operand_cells(k, br, ops[0], br.a, bits, cells)
            else:
                moves = self.mask_moves(k, br, ops, name, bits, cells, want)
                if moves:
                    return moves
                sides["a"] = self.match(cells, br.a, bits, near=0)
        more = []
        if cut and kind == XF_SUB and br.n_taken + br.n_not >= 2:
            # The loop's own step, from the first two rounds: the bound one and two steps on.
            step_a, step_b = (br.a2 - br.a) & mask, (br.b2 - br.b) & mask
            if step_b == 0 and step_a:
                more = [("b", br.a + step_a), ("b", br.a + 2 * step_a), ("a", br.b - step_a)]
            elif step_a == 0 and step_b:
                more = [("a", br.b + step_b), ("a", br.b + 2 * step_b), ("b", br.a - step_b)]
        tries = values_to_try(br, kind, bits, br.a, br.b, want, more)
        # Best cell of each operand with its best values first, then the next cells.
        for rank in range(CELLS_PER_OPERAND):
            for side in ("a", "b"):
                found = sides.get(side, ())
                if rank >= len(found):
                    continue
                tie = found[rank]
                other = br.b if side == "a" else br.a
                count = 0
                for v in tries[side]:
                    if count == VALUES_PER_CELL:
                        break
                    x = POINTER if v == POINTER and tie.plain else tie.solve(FRESH_BASE if v == POINTER else v, bits)
                    if x is not None:
                        moves.append((tie.cell, x))
                        count += 1
                if tie.coef != 1 and bits == 32:
                    # A scaled cell (a count, an index): small values of the cell itself.
                    for x in (0, 1, 2, tie.cell.value + 1, tie.cell.value - 1):
                        operand = tie.operand(x)
                        got = taken(br, kind, bits, operand, other) if side == "a" else \
                            taken(br, kind, bits, other, operand)
                        if got is want and 0 <= x < (1 << (8 * tie.cell.size)):
                            moves.append((tie.cell, x))
        if not moves:
            moves = self.generic_moves(rec, br, cells)
        return moves

    def mask_moves(self, k: int, br: Branch, ops, name: str, bits: int, cells: list[Cell],
                   want: bool) -> list[tuple[Cell, int]]:
        """test/and of two different operands: each operand's cell gets the other operand's
        value, all ones or zero, whichever sends the branch the wanted way."""
        mask = (1 << bits) - 1
        at = self.flow.index.get(br.addr)
        written = self.written_between(k, at) if at is not None else None
        if name == "or" or bits != 32 or written is None:
            return []
        values = []
        for op in ops:
            if op.type == X.X86_OP_REG and REG32.get(op.reg) in REG_INDEX and \
                    (name == "test" or REG32[op.reg] not in written):
                values.append(br.regs[REG_INDEX[REG32[op.reg]]])
            elif op.type == X.X86_OP_MEM and (cell := self.cell_at(op, br.regs, cells)) is not None:
                values.append(cell.value)
            else:
                return []
        if values[0] & values[1] & mask != br.a:
            return []
        moves: list[tuple[Cell, int]] = []
        for n, op in enumerate(ops):
            other = values[1 - n]
            for tie in self.operand_cells(k, br, op, values[n], bits, cells, guess=False)[:CELLS_PER_OPERAND]:
                for value in (other, mask, 0, 1):
                    if taken(br, XF_LOGIC, bits, value & other, 0) is want:
                        moves.append((tie.cell, tie.solve(value, bits)))
        return moves

    def generic_moves(self, rec: Record, br: Branch, cells: list[Cell]) -> list[tuple[Cell, int]]:
        """No cell could be tied to the comparison: common values in the cells consumed last
        before it, and for a floating-point comparison in the operands of the thunks."""
        moves: list[tuple[Cell, int]] = []
        recent = [c for c in cells if c.kind != "r"][:3]
        for c in recent:
            full = (1 << (8 * c.size)) - 1
            for v in (0, 1, POINTER if c.size == 4 else 2, full):
                moves.append((c, v))
        if br.f_kind == XF_LOAD:
            # The operands of the last thunks: single-precision values, or the high half of a double.
            floats = [c for c in rec.cells if c.thunk and c.order < br.n_cells and c.size == 4 and self.overridable(c)]
            where = {c.a for c in floats}
            for c in reversed(floats[-4:]):
                if c.a + 4 in where:
                    continue  # low half of a double
                values = (0x3FF00000, 0xBFF00000, 0, 0x412E8480, 0xC12E8480) if c.a - 4 in where else \
                    (0x3F800000, 0xBF800000, 0, 0x49742400, 0xC9742400)
                moves += [(c, v) for v in values]
        return moves

    # -- targets --

    def fault_target(self, rec: Record, token: tuple) -> Target | None:
        k = self.flow.index.get(rec.ta)
        if k is None or not rec.end:
            return None
        ins = self.flow.insns[k]
        regs = rec.end
        culprits: list[tuple[int, str, str]] = []  # (register value, "pointer" or "index", register)

        def near(value: int) -> bool:
            return rec.tb == M32 or (rec.tb - value) & M32 < 0x2000 or (value - rec.tb) & M32 < 0x2000

        for op in ins.operands:
            if op.type != X.X86_OP_MEM or op.mem.segment in (X.X86_REG_FS, X.X86_REG_GS):
                continue
            base, index = REG32.get(op.mem.base), REG32.get(op.mem.index)
            bv = regs[REG_INDEX[base]] if base in REG_INDEX else None
            iv = regs[REG_INDEX[index]] if index in REG_INDEX else None
            if bv is not None and iv is not None:
                good = ARENA_LO <= bv < ARENA_HI or IMAGE_BASE <= bv < self.image_end
                both = [(bv, "pointer", base), (iv, "index", index)]
                culprits += both[::-1] if good else both
            elif bv is not None:
                culprits.append((bv, "pointer", base))
            elif iv is not None:
                culprits.append((iv, "index", index))
        if not culprits:
            name = mnemonic(ins)
            implicit = []
            if name[:4] in ("movs", "cmps", "lods"):
                implicit.append("esi")
            if name[:4] in ("movs", "cmps", "stos", "scas"):
                implicit.append("edi")
            if name == "xlatb":
                implicit.append("ebx")
            if name == "leave":
                implicit.append("ebp")
            culprits = [(regs[REG_INDEX[r]], "pointer", r) for r in implicit if near(regs[REG_INDEX[r]])]
        cells = self.eligible(rec)
        tokens: list[tuple] = []
        for value, role, reg in culprits:
            found = self.register_ties(k, reg, value, regs, cells) or self.match(cells, value, 32, near=NEAR_POINTER)
            moves: list[tuple[Cell, int]] = []
            for tie in found:
                if role == "index" or tie.coef != 1:
                    # An index, or a count that scales into the pointer: small values.
                    wanted = (0, 1, 2) if role == "index" else ()
                    moves += [(tie.cell, tie.solve(v)) for v in wanted]
                    if tie.coef != 1:
                        moves += [(tie.cell, x) for x in (0, 1, 2)]
                elif tie.acc == 0:
                    moves.append((tie.cell, POINTER))
                else:
                    moves.append((tie.cell, tie.solve(self.fresh(token[1], tie.acc))))
            tokens += self.propose(("fault", rec.ta), (value, role), rec, token, moves)
        return Target(("fault", rec.ta), tokens) if tokens else None

    def divide_target(self, rec: Record, token: tuple) -> Target | None:
        """A divide error: the divisor's cell gets values that divide."""
        k = self.flow.index.get(rec.ta)
        if k is None or not rec.end or mnemonic(self.flow.insns[k]) not in ("div", "idiv"):
            return None
        op = self.flow.insns[k].operands[0]
        bits = 8 * op.size
        cells = self.eligible(rec)
        found: list[Tie] = []
        if op.type == X.X86_OP_MEM:
            # The input cell at the divisor's address, when it can still be what divides: a
            # divisor of zero is not a cell that held something else.
            cell = self.cell_at(op, rec.end, cells)
            found = [Tie(cell)] if cell is not None and cell.value == 0 else []
        elif op.type == X.X86_OP_REG and REG32.get(op.reg) in REG_INDEX:
            value = rec.end[REG_INDEX[REG32[op.reg]]]
            if op.size == 4:
                found = self.register_ties(k, REG32[op.reg], value, rec.end, cells) or \
                    self.match(cells, value, 32, near=0)
            elif op.reg not in HIGH_BYTES:
                found = self.match(cells, value, bits, near=0)
        moves = [(t.cell, t.solve(v, bits)) for t in found for v in (1, 2, 16, (1 << bits) - 1)]
        tokens = self.propose(("exc", rec.ta), (bits,), rec, token, moves)
        return Target(("exc", rec.ta), tokens) if tokens else None

    def branch_targets(self, rec: Record, token: tuple, seen: int, cut_loops: bool) -> list[Target]:
        flow = self.flow
        out = []
        hot = []
        for at, br in enumerate(rec.branches):
            k = flow.index.get(br.addr)
            if k is None:
                continue
            if br.type == XB_SWITCH:
                target = self.switch_target(rec, br, at, k, token, seen)
                if target is not None:
                    out.append(target)
                continue
            if br.type not in (XB_JCC, XB_JECXZ, XB_LOOP):
                continue
            ins = flow.insns[k]
            if br.n_taken and br.n_not:
                continue
            want = br.n_taken == 0
            if want:
                op = ins.operands[0] if ins.operands else None
                goal = flow.index.get(op.imm & M32) if op is not None and op.type == X.X86_OP_IMM else None
            else:
                goal = flow.index.get(ins.address + ins.size)
            if goal is not None and not (seen >> goal) & 1:
                key = ("br", br.addr, want)
                if self.served.get(key, 0) < TOKENS_PER_TARGET and len(out) < TARGETS_PER_TRIAL:
                    tokens = self.propose(key, (br.f_kind, br.a, br.b), rec, token, self.flip_moves(rec, br, want), at)
                    if tokens:
                        out.append(Target(key, tokens))
            elif cut_loops and br.n_taken + br.n_not >= HOT_BRANCH:
                hot.append((br, want, at))
        # A trial that ran into the step budget: leave its busiest one-sided branches at once.
        for br, want, at in sorted(hot, key=lambda item: -(item[0].n_taken + item[0].n_not))[:3]:
            key = ("loop", br.addr, want)
            if self.served.get(key, 0) >= TOKENS_PER_TARGET:
                continue
            tokens = self.propose(key, (br.f_kind, br.a, br.b), rec, token, self.flip_moves(rec, br, want, True), at)
            if tokens:
                out.append(Target(key, tokens))
        return out

    def switch_target(self, rec: Record, br: Branch, at: int, k: int, token: tuple, seen: int) -> Target | None:
        flow = self.flow
        ins = flow.insns[k]
        op = ins.operands[0]
        table = flow.table_targets.get(op.mem.disp & M32) if op.type == X.X86_OP_MEM else None
        if not table:
            return None
        wanted = [case for case, goal in enumerate(table) if goal is not None and not (seen >> goal) & 1]
        # One case per target not reached yet.
        first: dict[int, int] = {}
        for case in wanted:
            first.setdefault(table[case], case)
        cases = sorted(first.values())[:SWITCH_CASES]
        if not cases:
            return None
        key = ("switch", br.addr)
        cells = self.eligible(rec, br.n_cells, br.n_stubs)
        selector = br.a
        at_insn, register = k, REG32.get(op.mem.index)
        values = {case: case for case in cases}
        # Two-level table: the jump index was looked up in a byte table by the real selector.
        prev = flow.insns[k - 1] if k > 0 and flow.falls_into(k) else None
        if prev is not None and mnemonic(prev) == "movzx" and prev.operands[1].type == X.X86_OP_MEM \
                and prev.operands[1].size == 1 and prev.operands[1].mem.disp & M32 >= IMAGE_BASE:
            # The range check before it compared the real selector with the last valid one.
            guards = [b for b in rec.branches if b.f_kind == XF_SUB and 0 < br.addr - b.addr <= 24]
            if not guards:
                return None
            guard = max(guards, key=lambda b: b.addr)
            image = load_image()
            base = (prev.operands[1].mem.disp & M32) - IMAGE_BASE
            lookup: dict[int, int] = {}
            for s in range(min(guard.b, 255) + 1):
                if 0 <= base + s < len(image):
                    lookup.setdefault(image[base + s], s)
            values = {case: lookup[case] for case in cases if case in lookup}
            selector = guard.a
            at_insn, register = k - 1, REG32.get(prev.operands[1].mem.base or prev.operands[1].mem.index)
        found: list[Tie] = []
        if register in REG_INDEX:
            written = self.written_between(at_insn, k)
            found = self.register_ties(at_insn, register, selector, br.regs if written is not None else None, cells,
                                       written or ())
        found = found or self.match(cells, selector, 32, near=0x100)
        moves = [(t.cell, t.solve(v)) for t in found for v in values.values()]
        tokens = self.propose(key, (selector,), rec, token, moves[:SWITCH_CASES * 2], at, SWITCH_CASES)
        return Target(key, tokens) if tokens else None

    def plan(self, rec: Record, token: tuple, seen: int) -> list[Target]:
        """What to try next from one explored trial. `seen` is the bitmap of the instructions
        reached so far; `token` is the trial (seed index, overrides) the record is of."""
        if rec.status not in (S_OK, S_FOREIGN):
            return []
        targets = []
        # A fault at a foreign address is excluded from comparison, but repaired like any other.
        target = None
        if rec.status == S_FOREIGN or rec.tkind == T_FAULT:
            target = self.fault_target(rec, token)
        elif rec.tkind == T_EXC and rec.tb == X_DIV:
            target = self.divide_target(rec, token)
        if target is not None:
            targets.append(target)
        targets += self.branch_targets(rec, token, seen, cut_loops=rec.status == S_OK and rec.tkind == T_STEP)
        return targets


def interleave(targets: list[Target], limit: int) -> list[tuple]:
    """Up to `limit` tokens: the best of every target, then the second best of every target, ..."""
    out = []
    rank = 0
    while len(out) < limit:
        row = [t.tokens[rank] for t in targets if rank < len(t.tokens)]
        if not row:
            break
        out += row[:limit - len(out)]
        rank += 1
    return out
