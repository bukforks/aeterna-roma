#!/usr/bin/env python3
"""Tests for the lifted tier's directed search and static reachability.

They exercise scripts/lift/search.py and scripts/lift/flow.py on hand-encoded
code and hand-written exploration records, with a small image of their own in
place of the game's: neither the game image nor a compiler is needed. That the
runner writes such records, and that the trials the search proposes reach what
they are meant to reach on both sides, is covered by scripts/lift/selftest_lift.py
(stage explore) and scripts/lift/selftest_e2e.py (stage search).
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "lift"))

try:
    import capstone
    import flow
    import search
    from image import IMAGE_BASE
except ImportError as error:  # capstone is not installed everywhere
    capstone = flow = search = None
    IMAGE_BASE = 0
    IMPORT_ERROR = str(error)
else:
    IMPORT_ERROR = ""

M32 = 0xFFFFFFFF
BASE = IMAGE_BASE + 0x1000   # where the code under test lies
TABLE = IMAGE_BASE + 0x2000  # where its jump table lies
STACK_TOP = 0x5FF00000
POINTER = 0x30000000
# Initial registers of a record: no value is zero, small or near another.
INIT = (0x11110000, POINTER, 0x33330000, 0x44440000, STACK_TOP, 0x66660000, 0x77770000, 0x88880000)
EAX, ECX, EDX, EBX, ESP, EBP, ESI, EDI = range(8)


def hexes(*values: int) -> str:
    return " ".join(f"{v & M32:x}" for v in values)


def regs(**changed: int) -> tuple:
    names = ("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi")
    return tuple(changed.get(name, INIT[n]) for n, name in enumerate(names))


def record(status=0, tkind=1, a=0xDEAD, b=0, end=INIT, cells=(), stubs=(), branches=(), init=INIT) -> "search.Record":
    """One exploration record, through the parser. cells: (addr, size, value); stubs: (n, site,
    eax, ecx, edx, cells before); branches: (addr, type, cc, taken, not taken, flag eip, flag
    kind, bits, a, b, cells before, stubs before, registers)."""
    lines = [f"X {BASE:x} 1 1 {status} {tkind} {a:x} {b:x} 10 {len(stubs)} 2 0",
             "I " + hexes(*init), "E " + hexes(*end),
             "M 0" + "".join(f" {addr:x}:{size:x}:{value:x}" for addr, size, value in cells),
             "S 0" + "".join(f" {n:x}:0:{site:x}:{v0:x}:{v1:x}:{v2:x}:0:{before:x}"
                             for n, site, v0, v1, v2, before in stubs)]
    for addr, kind, cc, taken, not_taken, f_eip, f_kind, bits, x, y, n_cells, n_stubs, at in branches:
        lines.append(f"B {addr:x} {kind} {cc:x} {taken} {not_taken} {int(taken > 0)} {f_eip:x} {f_kind | bits << 8:x} "
                     f"{x:x} {y:x} 0 0 {n_cells} {n_stubs} " + hexes(*at))
    return search.parse_records(lines)[0]


@unittest.skipIf(search is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class CodeTest(unittest.TestCase):
    """Base of the tests that need a function: hand-encoded bytes in an image of their own."""

    def setUp(self) -> None:
        self.image = bytearray(0x3000)
        self.elsewhere: tuple[int, int] = (0, 0)  # the range of another function's code
        patchers = [mock.patch.object(module, "load_image", lambda: bytes(self.image)) for module in (flow, search)]
        patchers.append(mock.patch.object(flow, "in_any_function",
                                          lambda addr: self.elsewhere[0] <= addr < self.elsewhere[1]))
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        # search.seed_for only names the trial's fill, which these tests do not read.

    def flow_of(self, code: str, table=(), windows=()) -> "flow.Flow":
        data = bytes.fromhex(code)
        self.image[BASE - IMAGE_BASE:BASE - IMAGE_BASE + len(data)] = data
        for n, target in enumerate(table):
            self.image[TABLE - IMAGE_BASE + 4 * n:TABLE - IMAGE_BASE + 4 * n + 4] = target.to_bytes(4, "little")
        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        md.detail = True
        insns = list(md.disasm(data, BASE))
        self.assertEqual(sum(ins.size for ins in insns), len(data), "the test's code does not decode")
        fn = types.SimpleNamespace(addr=BASE, ranges=((BASE, BASE + len(data)),))
        return flow.Flow(types.SimpleNamespace(fn=fn, insns=insns, calls={}, stubs={}, windows=list(windows)))

    def tokens(self, targets: list, key: tuple) -> list:
        found = [t.tokens for t in targets if t.key == key]
        self.assertEqual(len(found), 1, f"{key}: targets are {[t.key for t in targets]}")
        return found[0]


@unittest.skipIf(search is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class ArithmeticTest(unittest.TestCase):
    VALUES = (0, 1, 2, 5, 0x7F, 0x80, 0xFF, 0x100, 0x7FFFFFFF, 0x80000000, 0x80000001, 0xFFFFFFFE, 0xFFFFFFFF,
              0x12345678)

    def branch(self, cc: int, kind: int = 1) -> "search.Branch":
        return search.Branch(BASE, kind, cc, 0, 0, 0, BASE, 0, 0, 0, 0, 0, 0, 0, 0, INIT)

    def test_unscale(self) -> None:
        for factor in (1, 3, 4, 12, 0x10000, -1 & M32, 5 << 28):
            for x in (0, 1, 7, 0x1234, 0x0FFFFFFF):
                product = factor * x & M32
                got = search.unscale(product, factor)
                self.assertIsNotNone(got, (factor, x))
                self.assertEqual(factor * got[0] & M32, product, (factor, x))
                self.assertEqual(got[1], bool(factor & 1), (factor, x))
        self.assertEqual(search.unscale(12, 4), (3, False))
        self.assertIsNone(search.unscale(6, 4))
        self.assertIsNone(search.unscale(1, 0))

    def test_a_comparison_decides_every_condition_as_the_processor_does(self) -> None:
        for bits in (8, 16, 32):
            mask, sign = (1 << bits) - 1, 1 << (bits - 1)
            for a in self.VALUES:
                for b in self.VALUES:
                    a &= mask
                    b &= mask
                    sa, sb = a - (a & sign) * 2, b - (b & sign) * 2
                    diff = (a - b) & mask
                    want = {0x2: a < b, 0x3: a >= b, 0x4: a == b, 0x5: a != b, 0x6: a <= b, 0x7: a > b,
                            0x8: bool(diff & sign), 0x9: not diff & sign, 0xC: sa < sb, 0xD: sa >= sb, 0xE: sa <= sb,
                            0xF: sa > sb, 0x0: not -sign <= sa - sb < sign, 0x1: -sign <= sa - sb < sign}
                    for cc, value in want.items():
                        self.assertIs(search.taken(self.branch(cc), search.XF_SUB, bits, a, b), bool(value),
                                      (bits, hex(a), hex(b), cc))

    def test_an_addition_sets_carry_zero_sign_and_overflow(self) -> None:
        for a in self.VALUES:
            for b in self.VALUES:
                total = a + b
                sa, sb = search.signed(a), search.signed(b)
                want = {0x2: total > M32, 0x4: total & M32 == 0, 0x8: bool(total & 0x80000000),
                        0x0: not -0x80000000 <= sa + sb < 0x80000000}
                for cc, value in want.items():
                    self.assertIs(search.taken(self.branch(cc), search.XF_ADD, 32, a, b), bool(value), (a, b, cc))

    def test_logic_increment_and_decrement(self) -> None:
        for a in self.VALUES:
            self.assertIs(search.taken(self.branch(4), search.XF_LOGIC, 32, a, 0), a == 0)
            self.assertIs(search.taken(self.branch(8), search.XF_LOGIC, 32, a, 0), a >= 0x80000000)
            self.assertIs(search.taken(self.branch(6), search.XF_LOGIC, 32, a, 0), a == 0)  # CF is clear
            self.assertIs(search.taken(self.branch(4), search.XF_DEC, 32, a, 0), a == 1)
            self.assertIs(search.taken(self.branch(4), search.XF_INC, 32, a, 0), a == M32)
            self.assertIs(search.taken(self.branch(0), search.XF_INC, 32, a, 0), a == 0x7FFFFFFF)
            self.assertIs(search.taken(self.branch(0), search.XF_DEC, 32, a, 0), a == 0x80000000)
            # INC and DEC leave CF as it was, which the record does not say.
            self.assertIsNone(search.taken(self.branch(2), search.XF_INC, 32, a, 0))

    def test_what_is_not_modelled_is_unknown(self) -> None:
        self.assertIsNone(search.taken(self.branch(0xA), search.XF_SUB, 32, 1, 2))  # parity
        for kind in (search.XF_NONE, search.XF_ADC, search.XF_SBB, search.XF_SHIFT, search.XF_MUL, search.XF_BIT,
                     search.XF_SCAN, search.XF_LOAD):
            self.assertIsNone(search.taken(self.branch(4), kind, 32, 1, 2), kind)

    def test_jecxz_and_loop_look_at_ecx(self) -> None:
        for ecx in (0, 1, 2, M32):
            self.assertIs(search.taken(self.branch(3, search.XB_JECXZ), search.XF_ECX, 32, ecx, 0), ecx == 0)
            self.assertIs(search.taken(self.branch(2, search.XB_LOOP), search.XF_ECX, 32, ecx, 0), ecx != 1)

    def test_every_value_to_try_sends_the_branch_the_wanted_way(self) -> None:
        tried = 0
        for kind in (search.XF_SUB, search.XF_ADD, search.XF_LOGIC, search.XF_INC, search.XF_DEC):
            for bits in (8, 32):
                mask = (1 << bits) - 1
                for cc in (0x2, 0x3, 0x4, 0x5, 0x6, 0x7, 0x8, 0x9, 0xC, 0xD, 0xE, 0xF):
                    for a, b in ((5, 9), (9, 5), (7, 7), (0, 0x80000000), (0xFFFFFFF0, 3)):
                        a &= mask
                        b &= mask
                        br = self.branch(cc)
                        for want in (True, False):
                            got = search.values_to_try(br, kind, bits, a, b, want)
                            for side, values in got.items():
                                self.assertEqual(len(values), len(set(values)))
                                for value in values:
                                    v = search.FRESH_BASE if value == search.POINTER else value
                                    self.assertNotEqual(v, a if side == "a" else b)
                                    x, y = (v, b) if side == "a" else (a, v)
                                    self.assertIs(search.taken(br, kind, bits, x, y), want,
                                                  (kind, bits, cc, a, b, want, side, value))
                                    tried += 1
        self.assertGreater(tried, 1000)

    def test_an_equality_is_met_by_the_other_operand_first(self) -> None:
        got = search.values_to_try(self.branch(5), search.XF_SUB, 32, 0x40400000, 0x12345678, False)
        self.assertEqual((got["a"][0], got["b"][0]), (0x12345678, 0x40400000))
        # A null test is left through a pointer before any other non-zero value.
        got = search.values_to_try(self.branch(4), search.XF_LOGIC, 32, 0, 0, False)
        self.assertEqual(got["a"][0], search.POINTER)


@unittest.skipIf(search is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class TieTest(unittest.TestCase):
    def cell(self, size: int = 4, value: int = 0x11223344) -> "search.Cell":
        return search.Cell("m", POINTER, 0, size, value, 0)

    def test_a_plain_tie(self) -> None:
        tie = search.Tie(self.cell())
        self.assertTrue(tie.plain)
        self.assertEqual((tie.operand(7), tie.solve(7)), (7, 7))

    def test_an_added_constant_is_taken_off(self) -> None:
        tie = search.Tie(self.cell(), 0x1900)
        self.assertFalse(tie.plain)
        self.assertEqual(tie.solve(search.FRESH_BASE), search.FRESH_BASE - 0x1900)
        self.assertEqual(tie.operand(tie.solve(5)), 5)
        self.assertEqual(tie.solve(0), -0x1900 & M32)

    def test_a_scaled_cell_takes_only_values_the_scale_divides(self) -> None:
        tie = search.Tie(self.cell(), 0x10, 4)
        self.assertEqual(tie.solve(0x30), 8)
        self.assertEqual(tie.operand(8), 0x30)
        self.assertIsNone(tie.solve(0x31))

    def test_the_low_part_of_a_cell_keeps_the_rest(self) -> None:
        self.assertEqual(search.Tie(self.cell()).solve(0xAB, 8), 0x112233AB)
        self.assertEqual(search.Tie(self.cell()).solve(0xABCD, 16), 0x1122ABCD)

    def test_a_narrow_cell_cannot_hold_a_wide_value(self) -> None:
        tie = search.Tie(self.cell(1, 0x44))
        self.assertEqual(tie.solve(0x7F), 0x7F)
        self.assertIsNone(tie.solve(0x100))


@unittest.skipIf(search is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class RecordTest(unittest.TestCase):
    TEXT = """X 10001040 3d87d3e 1 0 2 10001047 85900005 87 2 6 5e8391ff714d1a52
I 0 4ac0d4f0 3b95f1d0 2 5ff00000 6c59bf4b b 0
E 85900001 4ac0d4f0 1 2 5fefffc0 6c59bf4b b 0
M 3 30000008:4:40400000 30000010:1:7f 30000014:104:bf800000
S 1 0:0:10001045:1:0:2b:0:1 1:1:10001050:a:b:c:d:3
B 10001047 1 5 2 0 1 10001045 2003 40400000 100 40400001 100 3 1 1 2 3 4 5 6 7 8
L 4
X 10001040 3d87d3f 0 2 0 10001047 85900005 0 0 0 0
I 0 0 0 0 5ff00000 0 0 0
E 0 0 0 0 5ff00000 0 0 0
M 0
S 0
"""

    def test_a_record_is_read_field_by_field(self) -> None:
        first, second = search.parse_records(self.TEXT.splitlines())
        self.assertEqual((first.entry, first.seed, first.mode, first.status, first.tkind, first.ta, first.tb),
                         (0x10001040, 0x3D87D3E, 1, 0, 2, 0x10001047, 0x85900005))
        self.assertEqual((first.insns, first.events, first.pages, first.ovr_id), (87, 2, 6, 0x5E8391FF714D1A52))
        self.assertEqual(first.key, (0x10001040, 0x3D87D3E, 1, 0x5E8391FF714D1A52))
        self.assertEqual(second.key, (0x10001040, 0x3D87D3F, 0))
        self.assertEqual(first.init[1], 0x4AC0D4F0)
        self.assertEqual(first.end[:5], (0x85900001, 0x4AC0D4F0, 1, 2, 0x5FEFFFC0))
        self.assertEqual([(c.kind, c.a, c.size, c.value, c.thunk) for c in first.cells],
                         [("m", 0x30000008, 4, 0x40400000, False), ("m", 0x30000010, 1, 0x7F, False),
                          ("m", 0x30000014, 4, 0xBF800000, True)])
        self.assertEqual([[(c.kind, c.a, c.b, c.value, c.site) for c in group] for group in first.stubs],
                         [[("c", 0, 0, 1, 0x10001045), ("c", 0, 1, 0, 0x10001045), ("c", 0, 2, 0x2B, 0x10001045)],
                          [("i", 1, 0, 0xA, 0x10001050), ("i", 1, 1, 0xB, 0x10001050), ("i", 1, 2, 0xC, 0x10001050),
                           ("i", 1, 3, 0xD, 0x10001050)]])
        self.assertEqual(first.lost, 3 + 1 + 4)
        (br,) = first.branches
        self.assertEqual((br.addr, br.type, br.cc, br.n_taken, br.n_not, br.first, br.f_eip, br.f_kind, br.f_bits),
                         (0x10001047, 1, 5, 2, 0, 1, 0x10001045, search.XF_SUB, 32))
        self.assertEqual((br.a, br.b, br.a2, br.b2, br.n_cells, br.n_stubs, br.regs),
                         (0x40400000, 0x100, 0x40400001, 0x100, 3, 1, (1, 2, 3, 4, 5, 6, 7, 8)))
        self.assertEqual((second.status, second.cells, second.stubs, second.branches), (2, [], [], []))

    def test_cells_and_stubs_are_ordered_as_the_trial_consumed_them(self) -> None:
        first = search.parse_records(self.TEXT.splitlines())[0]
        order = sorted([c for c in first.cells] + [group[0] for group in first.stubs], key=lambda c: c.order)
        # One memory cell, the call, two memory cells, the stubbed instruction.
        self.assertEqual([(c.kind, c.a) for c in order],
                         [("m", 0x30000008), ("c", 0), ("m", 0x30000010), ("m", 0x30000014), ("i", 1)])
        # Stubs between the same two memory cells keep their own order.
        lines = ["X 1 1 1 0 1 dead 0 1 3 1 0", "I 0 0 0 0 0 0 0 0", "E 0 0 0 0 0 0 0 0", "M 0 20000000:4:5",
                 "S 0 0:0:10:1:1:1:0:1 1:0:20:2:2:2:0:1 2:0:30:3:3:3:0:1"]
        rec = search.parse_records(lines)[0]
        self.assertEqual(sorted(group[0].order for group in rec.stubs), [group[0].order for group in rec.stubs])
        self.assertEqual(len({group[0].order for group in rec.stubs}), 3)
        self.assertTrue(all(rec.cells[0].order < group[0].order for group in rec.stubs))


class PlannerTest(CodeTest):
    def test_a_fault_through_a_loaded_pointer_plus_a_constant(self) -> None:
        f = self.flow_of("8b01" "0500190000" "8b10" "c3")  # mov eax,[ecx]; add eax,0x1900; mov edx,[eax]; ret
        fault = BASE + 7
        rec = record(tkind=2, a=fault, b=0x1907, end=regs(eax=0x1907), cells=[(POINTER, 4, 7)])
        targets = search.Planner(f).plan(rec, (0, ()), 0b0111)
        self.assertEqual(self.tokens(targets, ("fault", fault)),
                         [(0, (("m", POINTER, 0, search.FRESH_BASE - 0x1900),))])

    def test_a_fault_through_a_register_of_the_entry(self) -> None:
        f = self.flow_of("8b4610" "c3")  # mov eax,[esi+0x10]; ret
        rec = record(tkind=2, a=BASE, b=0x77770010)
        targets = search.Planner(f).plan(rec, (3, ()), 0b01)
        self.assertEqual(self.tokens(targets, ("fault", BASE)), [(3, (("r", ESI, 0, search.FRESH_BASE),))])

    def test_a_foreign_fault_is_repaired_like_any_other(self) -> None:
        f = self.flow_of("8b4610" "c3")
        rec = record(status=search.S_FOREIGN, tkind=0, a=BASE, b=0x77770010)
        targets = search.Planner(f).plan(rec, (3, ()), 0b01)
        self.assertEqual(self.tokens(targets, ("fault", BASE)), [(3, (("r", ESI, 0, search.FRESH_BASE),))])

    def test_a_second_pointer_gets_a_block_of_its_own(self) -> None:
        f = self.flow_of("8b4610" "0500000060" "8b5804" "c3")  # mov eax,[esi+0x10]; add eax,0x60000000; mov ebx,[eax+4]
        fault = BASE + 8
        cell = 0x20000010
        rec = record(tkind=2, a=fault, b=0x60000009, init=regs(esi=0x20000000),
                     end=regs(eax=0x60000005, esi=0x20000000), cells=[(cell, 4, 5)])
        # An earlier repair of the same kind holds the first block, 0x60000000 short of it.
        first = (("m", 0x20000040, 0, search.FRESH_BASE - 0x60000000 & M32),)
        targets = search.Planner(f).plan(rec, (0, first), 0b0111)
        second = (search.FRESH_BASE + search.FRESH_STEP - 0x60000000) & M32
        self.assertEqual(self.tokens(targets, ("fault", fault)), [(0, first + (("m", cell, 0, second),))])

    def test_a_value_the_function_stored_itself_names_no_cell(self) -> None:
        # mov dword ptr [ecx+8], 0; mov eax, [ecx+8]; mov edx, [eax]; ret
        f = self.flow_of("c7410800000000" "8b4108" "8b10" "c3")
        rec = record(tkind=2, a=BASE + 10, b=0, end=regs(eax=0))
        self.assertEqual(search.Planner(f).plan(rec, (0, ()), 0b0111), [])

    def test_a_field_compared_with_a_constant(self) -> None:
        f = self.flow_of("8b4108" "3d78563412" "7501" "40" "c3")  # mov eax,[ecx+8]; cmp eax,0x12345678; jne; inc; ret
        cmp_at, jne_at = BASE + 3, BASE + 8
        at = regs(eax=0x40400000)
        rec = record(cells=[(POINTER + 8, 4, 0x40400000), (STACK_TOP, 4, 0xDEAD)],
                     branches=[(jne_at, 1, 5, 1, 0, cmp_at, search.XF_SUB, 32, 0x40400000, 0x12345678, 1, 0, at)])
        targets = search.Planner(f).plan(rec, (2, ()), 0b10111)
        self.assertEqual(self.tokens(targets, ("br", jne_at, False))[0], (2, (("m", POINTER + 8, 0, 0x12345678),)))
        # Nothing is proposed for a side that has been reached.
        self.assertEqual(search.Planner(f).plan(rec, (2, ()), 0b11111), [])

    def test_the_earlier_overrides_of_a_trial_are_kept(self) -> None:
        f = self.flow_of("8b4108" "3d78563412" "7501" "40" "c3")
        at = regs(eax=0x40400000)
        rec = record(cells=[(POINTER + 8, 4, 0x40400000)],
                     branches=[(BASE + 8, 1, 5, 1, 0, BASE + 3, search.XF_SUB, 32, 0x40400000, 0x12345678, 1, 0, at)])
        before = (("r", ECX, 0, POINTER), ("m", POINTER + 8, 0, 0x40400000))
        tokens = self.tokens(search.Planner(f).plan(rec, (2, before), 0b10111), ("br", BASE + 8, False))
        # An override of the same cell is replaced, not repeated.
        self.assertEqual(tokens[0], (2, (("r", ECX, 0, POINTER), ("m", POINTER + 8, 0, 0x12345678))))

    def test_the_result_of_the_call_before_the_comparison(self) -> None:
        # call x; call x; cmp eax, 0x777; jne; inc eax; ret
        f = self.flow_of("e8f6000000" "e8f1000000" "3d77070000" "7501" "40" "c3")
        cmp_at, jne_at = BASE + 10, BASE + 15
        at = regs(eax=5, ecx=6, edx=7)
        rec = record(stubs=[(0, BASE + 5, 5, 9, 9, 0), (1, BASE + 10, 5, 6, 7, 0)],
                     branches=[(jne_at, 1, 5, 1, 0, cmp_at, search.XF_SUB, 32, 5, 0x777, 0, 2, at)])
        targets = search.Planner(f).plan(rec, (0, ()), 0b101111)
        # Both calls returned 5: the cell is the result of the call the value came from.
        self.assertEqual(self.tokens(targets, ("br", jne_at, False))[0], (0, (("c", 1, 0, 0x777),)))

    def test_the_low_byte_of_a_call_result(self) -> None:
        f = self.flow_of("e8fb000000" "84c0" "7401" "40" "c3")  # call x; test al, al; je; inc eax; ret
        test_at, je_at = BASE + 5, BASE + 7
        at = regs(eax=0x3B95F100, ecx=6, edx=7)
        rec = record(stubs=[(0, BASE + 5, 0x3B95F100, 6, 7, 0)],
                     branches=[(je_at, 1, 4, 1, 0, test_at, search.XF_LOGIC, 8, 0, 0, 0, 1, at)])
        tokens = self.tokens(search.Planner(f).plan(rec, (0, ()), 0b10111), ("br", je_at, False))
        self.assertTrue(tokens)
        for index, overrides in tokens:
            ((kind, a, b, value),) = overrides
            self.assertEqual((index, kind, a, b), (0, "c", 0, 0))
            self.assertNotEqual(value & 0xFF, 0)
            self.assertEqual(value & ~0xFF, 0x3B95F100)  # the rest of the register stays

    def test_a_table_jump_gets_every_case_not_reached(self) -> None:
        # mov eax,[esp+4]; sub eax,0x1000; cmp eax,3; ja def; jmp [eax*4+T]; 4 x (mov eax,n; ret); def: xor eax,eax; ret
        code = ("8b442404" "2d00100000" "83f803" "771f" "ff2485" + TABLE.to_bytes(4, "little").hex()
                + "b80a000000c3" "b80b000000c3" "b80c000000c3" "b80d000000c3" "31c0" "c3")
        cases = [BASE + 21 + 6 * n for n in range(4)]
        f = self.flow_of(code, table=cases)
        self.assertEqual(f.table_targets[TABLE], [5, 7, 9, 11])
        cmp_at, ja_at, jmp_at = BASE + 9, BASE + 12, BASE + 14
        at = regs(eax=0)
        rec = record(cells=[(STACK_TOP + 4, 4, 0x1000), (TABLE, 4, cases[0]), (STACK_TOP, 4, 0xDEAD)],
                     branches=[(ja_at, 1, 7, 0, 1, cmp_at, search.XF_SUB, 32, 0, 3, 1, 0, at),
                               (jmp_at, search.XB_SWITCH, 0, 1, 0, jmp_at, search.XF_NONE, 0, 0, 0, 1, 0, at)])
        seen = 0b1111111  # the first five instructions and case 0
        targets = search.Planner(f).plan(rec, (0, ()), seen)
        self.assertEqual(self.tokens(targets, ("switch", jmp_at)),
                         [(0, (("m", STACK_TOP + 4, 0, 0x1000 + case),)) for case in (1, 2, 3)])
        above = self.tokens(targets, ("br", ja_at, True))
        self.assertEqual(above[0], (0, (("m", STACK_TOP + 4, 0, 0x1004),)))

    def test_a_divide_error_gets_divisors_that_divide(self) -> None:
        f = self.flow_of("8b4c2404" "31d2" "f7f1" "c3")  # mov ecx,[esp+4]; xor edx,edx; div ecx; ret
        div_at = BASE + 6
        rec = record(tkind=3, a=div_at, b=search.X_DIV, end=regs(ecx=0, edx=0), cells=[(STACK_TOP + 4, 4, 0)])
        targets = search.Planner(f).plan(rec, (0, ()), 0b0111)
        self.assertEqual(self.tokens(targets, ("exc", div_at)),
                         [(0, (("m", STACK_TOP + 4, 0, v),)) for v in (1, 2, 16, M32)])

    def test_a_loop_that_ran_into_the_budget_is_cut(self) -> None:
        f = self.flow_of("8b4c2404" "31c0" "40" "39c8" "72fb" "c3")  # mov ecx,[esp+4]; xor eax,eax; inc; cmp eax,ecx; jb; ret
        cmp_at, jb_at = BASE + 7, BASE + 9
        at = regs(eax=1, ecx=0x40000000)
        branch = (jb_at, 1, 2, 5000, 0, cmp_at, search.XF_SUB, 32, 1, 0x40000000, 1, 0, at)
        rec = record(tkind=search.T_STEP, a=jb_at, cells=[(STACK_TOP + 4, 4, 0x40000000)], branches=[branch])
        seen = 0b011111  # everything but the ret
        tokens = self.tokens(search.Planner(f).plan(rec, (0, ()), seen), ("br", jb_at, False))
        # The bound becomes what the counter is, so the loop ends at once.
        self.assertEqual(tokens[0], (0, (("m", STACK_TOP + 4, 0, 1),)))
        # Reached in full, the busy branch of a budget-bound trial is still cut.
        targets = search.Planner(f).plan(rec, (0, ()), 0b111111)
        self.assertEqual([t.key for t in targets], [("loop", jb_at, False)])
        # ... but not that of a trial that ended.
        rec = record(cells=[(STACK_TOP + 4, 4, 0x40000000)], branches=[branch])
        self.assertEqual(search.Planner(f).plan(rec, (0, ()), 0b111111), [])

    def test_planning_is_deterministic_and_never_repeats_a_trial(self) -> None:
        code = "8b4108" "3d78563412" "7501" "40" "c3"
        at = regs(eax=0x40400000)
        rec = record(cells=[(POINTER + 8, 4, 0x40400000)],
                     branches=[(BASE + 8, 1, 5, 1, 0, BASE + 3, search.XF_SUB, 32, 0x40400000, 0x12345678, 1, 0, at)])
        plans = []
        for _ in range(2):
            planner = search.Planner(self.flow_of(code))
            plans.append([(t.key, t.tokens) for t in planner.plan(rec, (2, ()), 0b10111)])
        self.assertEqual(plans[0], plans[1])
        self.assertTrue(plans[0])
        # The same record once more: everything it suggests has been proposed.
        self.assertEqual(planner.plan(rec, (2, ()), 0b10111), [])
        tokens = [token for _, tokens in plans[0] for token in tokens]
        self.assertEqual(len(tokens), len(set(tokens)))
        self.assertLessEqual(len(tokens), search.TOKENS_PER_TARGET)

    def test_cells_the_tools_would_refuse_are_not_overridden(self) -> None:
        f = self.flow_of("8b4108" "3d78563412" "7501" "40" "c3")
        planner = search.Planner(f)
        self.assertFalse(planner.overridable(search.Cell("m", BASE + 4, 0, 4, 0, 0)))      # the function's own page
        self.assertFalse(planner.overridable(search.Cell("m", 0x7EFDD000, 0, 4, 0, 0)))    # neither arena nor image
        self.assertFalse(planner.overridable(search.Cell("r", ESP, 0, 4, STACK_TOP, 0)))   # the stack pointer
        self.assertTrue(planner.overridable(search.Cell("m", TABLE, 0, 4, 0, 0)))          # image data
        self.assertTrue(planner.overridable(search.Cell("m", POINTER, 0, 4, 0, 0)))
        self.assertTrue(planner.overridable(search.Cell("c", 0, 1, 4, 0, 0)))

    def test_interleave_takes_the_best_of_every_target_first(self) -> None:
        targets = [search.Target(("a",), [1, 2, 3]), search.Target(("b",), [4]), search.Target(("c",), [5, 6])]
        self.assertEqual(search.interleave(targets, 10), [1, 4, 5, 2, 6, 3])
        self.assertEqual(search.interleave(targets, 4), [1, 4, 5, 2])
        self.assertEqual(search.interleave([], 4), [])


class StaticReachTest(CodeTest):
    def test_padding_and_code_without_a_path_are_outside(self) -> None:
        # jmp +2; int3; int3; je +1; ret; ret; mov edi, edi; mov eax, 1; ret
        f = self.flow_of("eb02" "cc" "cc" "7401" "c3" "c3" "8bff" "b801000000" "c3")
        reach, outside = flow.static_reach(f)
        self.assertEqual(reach, 0b000111001)
        self.assertEqual(outside, {"padding": 3, "table data": 0, "no static path": 2})
        self.assertEqual(reach.bit_count() + sum(outside.values()), f.n)

    def test_the_targets_of_a_recovered_table_are_reached(self) -> None:
        # mov eax,[esp+4]; cmp eax,1; ja def; jmp [eax*4+T]; ret; ret; def: ret
        code = ("8b442404" "83f801" "7709" "ff2485" + TABLE.to_bytes(4, "little").hex() + "c3" "c3" "c3")
        cases = [BASE + 16, BASE + 17]
        reach, outside = flow.static_reach(self.flow_of(code, table=cases))
        self.assertEqual((reach, outside), (0b1111111, {"padding": 0, "table data": 0, "no static path": 0}))
        # Without the table in the image only the branch around the jump leads on.
        self.image[TABLE - IMAGE_BASE:TABLE - IMAGE_BASE + 8] = bytes(8)
        reach, outside = flow.static_reach(self.flow_of(code))
        self.assertEqual((reach, outside), (0b1001111, {"padding": 0, "table data": 0, "no static path": 2}))

    def test_a_case_that_leaves_the_body_does_not_end_the_table(self) -> None:
        # The same switch with three cases, the second of them the tail of another function.
        code = ("8b442404" "83f802" "7709" "ff2485" + TABLE.to_bytes(4, "little").hex() + "c3" "c3" "c3")
        self.elsewhere = (BASE + 0x400, BASE + 0x500)
        f = self.flow_of(code, table=[BASE + 16, BASE + 0x410, BASE + 17, 0xCCCCCCCC])
        self.assertEqual(f.table_targets[TABLE], [4, None, 5])
        reach, outside = flow.static_reach(f)
        self.assertEqual((reach, sum(outside.values())), (0b1111111, 0))
        # A table that ends in such cases ends at the last case of the body.
        f = self.flow_of(code, table=[BASE + 16, BASE + 17, BASE + 0x410, BASE + 0x420])
        self.assertEqual(f.table_targets[TABLE], [4, 5])
        # The search asks for the cases of the body only.
        self.elsewhere = (BASE + 0x400, BASE + 0x500)
        f = self.flow_of(code, table=[BASE + 16, BASE + 0x410, BASE + 17, 0xCCCCCCCC])
        at = regs(eax=0)
        rec = record(cells=[(STACK_TOP + 4, 4, 0)],
                     branches=[(BASE + 9, search.XB_SWITCH, 0, 1, 0, BASE + 9, search.XF_NONE, 0, 0, 0, 1, 0, at)])
        targets = search.Planner(f).plan(rec, (0, ()), 0b0011111)
        self.assertEqual(self.tokens(targets, ("switch", BASE + 9)), [(0, (("m", STACK_TOP + 4, 0, 2),))])

    def test_bytes_of_a_data_window_are_table_data(self) -> None:
        f = self.flow_of("ffe0" "90909090" "c3", windows=[(BASE + 2, BASE + 6)])  # jmp eax; four data bytes; ret
        reach, outside = flow.static_reach(f)
        self.assertEqual((reach, outside), (0b000001, {"padding": 0, "table data": 4, "no static path": 1}))

    def test_a_call_into_the_body_and_the_instruction_after_a_call_are_reached(self) -> None:
        # call +1 (the last instruction); ret; ret
        f = self.flow_of("e801000000" "c3" "c3")
        reach, outside = flow.static_reach(f)
        self.assertEqual((reach, sum(outside.values())), (0b111, 0))


if __name__ == "__main__":
    unittest.main()
