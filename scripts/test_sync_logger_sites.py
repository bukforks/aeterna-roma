#!/usr/bin/env python3
"""The engine's sync logger as docs/gameplay_identity.md describes it, read from empire.retail.dll.

Skipped without capstone or the game's DLL. Checks: the twelve calls of the logger's entry 0x10c87f30 (each after
'mov ecx, 0x11f843f4', a push of its label and of its line, mode 0), the sum getter, the campaign tick's ring advance,
events and MULTIMODEL hand-over, the one instruction that names each file a tick record can be written to and the
function that holds it, and the readers of the DUMP_TICKLOGS and output_sync_logs switches.
"""
from __future__ import annotations

import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))

try:
    import capstone  # noqa: F401
    import meta
    from image import IMAGE_BASE, IMAGE_PATH, load_functions, load_image
except ImportError:  # capstone is not installed everywhere
    capstone = None
    IMAGE_PATH = Path("")

LOGGER, ENTRY = 0x11F843F4, 0x10C87F30
# call, the inventory function holding it, label address, label, line pushed
SITES = (
    (0x101ACD30, 0x101ACCE0, 0x1174F8D0, "MANAGER::set_battle_phase", 0x1E03),
    (0x102D7808, 0x102D6F50, 0x11765C94, "BATTLE_ENV::BATTLE_ENV (battle setup checksum)", 0x2FE),
    (0x102D7AA2, 0x102D6F50, 0x11765CC4, "BATTLE_ENV::BATTLE_ENV (battle map definition)", 0x349),
    (0x1063D9BA, 0x1063D620, 0x1178BEA8, "SQUAD::update", 0x346),
    (0x106BA291, 0x106B9630, 0x11792D84, "CAMPAIGN_ENV::CAMPAIGN_ENV", 0x3ED),
    (0x106BC269, 0x106BA2E0, 0x11792D84, "CAMPAIGN_ENV::CAMPAIGN_ENV", 0x718),
    (0x1075FFD7, 0x1075DA00, 0x1179E000, "CAMPAIGN_MODEL::CAMPAIGN_MODEL", 0x841),
    (0x107614D6, 0x10760050, 0x1179E000, "CAMPAIGN_MODEL::CAMPAIGN_MODEL", 0x579),
    (0x10774150, 0x107740F0, 0x1179E118, "CAMPAIGN_MODEL::advance_turn_after_all_end_turn_phases_handled", 0xC56),
    (0x1078B21A, 0x1078B110, 0x1179E1BC, "CAMPAIGN_MODEL::report_pre_battle()", 0x1515),
    (0x107CFF8B, 0x107CF120, 0x117A1420, "WORLD::WORLD", 0x3CF),
    (0x107D0B1B, 0x107CFFD0, 0x117A1420, "WORLD::WORLD", 0x18B),
)
# file name (string address, UTF-16 or narrow), the one place in the image that holds the address, its function
WRITERS = (
    (0x11765D90, "w", "sync_logger_tick_0.txt", 0x102D7D3C, 0x102D6F50),
    (0x11765D2C, "w", "sync_logger_tick_0_replay.txt", 0x102D7CD5, 0x102D6F50),
    (0x11766044, "w", "sync_logger_tick_%d.txt", 0x10306C2B, 0x10306A90),
    (0x11765FEC, "w", "sync_logger_tick_%d_replay.txt", 0x10306B7E, 0x10306A90),
    (0x117660A8, "w", "replay_desync.txt", 0x10306D59, 0x10306A90),
    (0x11766290, "a", "logs/mm_battle_desync_original.txt", 0x102FBA51, 0x102FBA50),
    (0x117662B4, "a", "logs/mm_battle_desync_copy.txt", 0x102FB9A1, 0x102FB9A0),
    (0x117A4230, "a", "logs/mm_campaign_desync_original.txt", 0x107EFC11, 0x107EFC10),
    (0x117A4258, "a", "logs/mm_campaign_desync_copy.txt", 0x107EFBD1, 0x107EFBD0),
    (0x118493AC, "w", "desync_report.txt", 0x10FBD3D7, 0x10FBCE40),
)
SYNC_LOG = (0x11765E04, "sync_log%d.txt", (0x102D7E8F, 0x10306E27))  # BATTLE_ENV constructor and battle tick end
# switch value -> the only places that hold its address
READERS = {0x11BCEBB0: (0x102D7CAF, 0x10306B25),               # DUMP_TICKLOGS: BATTLE_ENV constructor, battle tick end
           0x11BCEAEF: (0x10305B16, 0x10305B26, 0x10306DAC)}   # output_sync_logs: its handler (2), battle tick end


@unittest.skipIf(capstone is None or not IMAGE_PATH.exists(), "needs capstone and the game's DLL")
class SyncLoggerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.image = load_image()
        cls.functions = {f.addr: f for f in load_functions()}

    def dword_places(self, value: int) -> list[int]:
        pat, out, o = struct.pack("<I", value), [], 0
        while (o := self.image.find(pat, o)) >= 0:
            out.append(IMAGE_BASE + o)
            o += 1
        return out

    def text(self, addr: int, kind: str) -> str:
        o = addr - IMAGE_BASE
        if kind == "a":
            return self.image[o:self.image.index(b"\0", o)].decode("latin1")
        end = o
        while self.image[end:end + 2] != b"\0\0":
            end += 2
        return self.image[o:end].decode("utf-16-le")

    def insns(self, fn: int) -> list:
        return meta.build_meta(self.functions[fn]).insns

    def owner(self, addr: int) -> list[int]:
        return [f.addr for f in self.functions.values() if f.contains(addr)]

    def test_twelve_calls_of_the_entry(self) -> None:
        calls = [IMAGE_BASE + o for o in range(0x1000, len(self.image) - 5) if self.image[o] == 0xE8
                 and IMAGE_BASE + o + 5 + struct.unpack_from("<i", self.image, o + 1)[0] == ENTRY]
        self.assertEqual(calls, [site[0] for site in SITES])

    def test_each_site_names_its_label(self) -> None:
        for call, fn, label, name, line in SITES:
            with self.subTest(f"{call:08x}"):
                insns = self.insns(fn)
                k = next(i for i, ins in enumerate(insns) if ins.address == call)
                self.assertEqual((insns[k].mnemonic, insns[k].op_str), ("call", f"0x{ENTRY:08x}"))
                before = [(ins.mnemonic, ins.op_str) for ins in insns[k - 24:k]]
                self.assertIn(("mov", f"ecx, 0x{LOGGER:08x}"), before)
                pushes = [op for mnemonic, op in before if mnemonic == "push"]
                self.assertEqual(pushes[-1], f"0x{label:08x}", "the label is the last push")
                self.assertIn(f"0x{line:x}", pushes)
                self.assertEqual(pushes[pushes.index(f"0x{line:x}") - 1], "0", "mode 0, pushed before the line")
                self.assertEqual(self.text(label, "a"), name)

    def test_the_sum_and_the_ring(self) -> None:
        dec = meta._decoder()
        getter = [(i.mnemonic, i.op_str) for i in dec.disasm(self.image[0xC80300:0xC80307], 0x10C80300)]
        self.assertEqual(getter, [("mov", "eax, dword ptr [ecx + 0x38004]"), ("ret", "")])
        writer = {i.address: (i.mnemonic, i.op_str) for i in self.insns(0x10C87DB0)}
        self.assertEqual(writer[0x10C87E52], ("mov", "dword ptr [edi + 0x38004], ebx"))
        self.assertEqual(writer[0x10C87E68], ("and", "ecx, 0x1fff"))
        ring = {i.address: (i.mnemonic, i.op_str) for i in self.insns(0x10C89410)}
        self.assertEqual(ring[0x10C89419], ("imul", "ecx, esi, 0x38018"))
        self.assertEqual(ring[0x10C89466], ("mov", "dword ptr [ecx + 0x38008], eax"))
        self.assertEqual(ring[0x10C89470], ("mov", "byte ptr [ecx + 0x38015], al"))

    def test_the_campaign_tick(self) -> None:
        """0x106c38f0: ring advance with flag 0, the two first-tick events, the recorder, the silent replay check, the
        MULTIMODEL hand-over; the battle's tick start advances its ring with flag 1."""
        t = {i.address: (i.mnemonic, i.op_str) for i in self.insns(0x106C38F0)}
        self.assertEqual([t[a] for a in (0x106C39F9, 0x106C39FB, 0x106C3A01)],
                         [("push", "0"), ("push", "dword ptr [edi + 0x104]"), ("call", "0x10c89410")])
        self.assertEqual(t[0x106C3A1D], ("call", "0x10c76260"))
        self.assertEqual((t[0x106C3A51], t[0x106C3A5E]), (("mov", "dword ptr [esp + 0x14], 0x11792c1c"), ("call", "0x10cb8880")))
        self.assertEqual((t[0x106C3A85], t[0x106C3A92]), (("mov", "dword ptr [esp + 0x14], 0x11792a9c"), ("call", "0x10cb8880")))
        self.assertEqual((t[0x106C3AB6], t[0x106C3AC4]), (("call", "0x10c80300"), ("call", "0x10c8f750")))
        self.assertEqual((t[0x106C3AEF], t[0x106C3AF8]), (("call", "0x10c80300"), ("mov", "byte ptr [edi + 0x10d], 0")))
        self.assertEqual(t[0x106C3BD4], ("call", "0x10c910c0"))
        b = {i.address: (i.mnemonic, i.op_str) for i in self.insns(0x103074A0)}
        self.assertEqual([b[a] for a in (0x10307616, 0x1030761E)], [("push", "1"), ("call", "0x10c89410")])

    def test_every_file_writer_and_its_function(self) -> None:
        for addr, kind, name, place, fn in WRITERS:
            with self.subTest(name):
                self.assertEqual(self.text(addr, kind), name)
                self.assertEqual(self.dword_places(addr), [place])
                self.assertEqual(self.owner(place), [fn])
        addr, name, places = SYNC_LOG
        self.assertEqual((self.text(addr, "w"), self.dword_places(addr)), (name, list(places)))
        self.assertEqual([self.owner(p) for p in places], [[0x102D6F50], [0x10306A90]])

    def test_the_switches_are_read_by_battle_code_only(self) -> None:
        for value, places in READERS.items():
            with self.subTest(f"{value:08x}"):
                self.assertEqual(self.dword_places(value), list(places))
        self.assertEqual(self.dword_places(0x11BD14B0), [0x102D7E16], "the tick-0 SYNC LOG gate: read once, never written")
        self.assertEqual((self.dword_places(0x119F39A5), self.dword_places(0x119F39A6)), ([], []),
                         "the MULTIMODEL launch-option bytes are never named by address")


if __name__ == "__main__":
    unittest.main()
