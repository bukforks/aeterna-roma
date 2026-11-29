#!/usr/bin/env python3
"""Probes of the live build (scripts/lift/live_probes.py): where build_live.py puts live_probe_hit in the lifted C.

The text tests need neither the game nor capstone nor a compiler. The lifter tests lift a few instructions written
here (a test input, not code of the game) and are skipped without capstone. The image tests, skipped without
capstone or the game's DLL, lift the functions that hold the default probes and read the code of the battle
probes. Building and running are not tested here: the commit that added this file records a short functional run.
"""
from __future__ import annotations

import re
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import live_probes  # noqa: E402

try:
    import capstone
    import lifter
    import meta
    from image import IMAGE_BASE, IMAGE_PATH, Function, load_functions, load_image
except ImportError as error:  # capstone is not installed everywhere
    capstone = None
    IMPORT_ERROR = str(error)
else:
    IMPORT_ERROR = ""

# Lines in the form lifter.py writes (its module text), for the tests that need no lifter.
TEXT = ("void lifted_00401000(lift_ctx *c) {\n"
        "dispatch:\n"
        "    switch (c->eip) {\n"
        "    case 0x00401000u: goto L_00401000;\n"
        "    case 0x00401002u: goto L_00401002;\n"
        "    default: goto leave;\n"
        "    }\n"
        "leave:\n"
        "    lift_leave(c);\n"
        "    goto dispatch;\n"
        "L_00401000: LIFT_I(0x00401000u, 0) c->r[0] = c->r[1];\n"
        "L_00401002: LIFT_I(0x00401002u, 1) { uint32_t t = lift_r32(c, c->r[4]); c->r[4] += 0x4u; c->eip = t; goto dispatch; }\n"
        "}\n")
CALL = re.compile(r"live_probe_hit\(c, (\d+)u\); ")


class TextTests(unittest.TestCase):
    def test_parse(self) -> None:
        self.assertEqual(live_probes.parse("0x1018583f, 101857D0,"), [0x1018583F, 0x101857D0])
        for bad in ("", " , ", "0x1g", "100000000", "-1"):
            with self.assertRaises(ValueError, msg=bad):
                live_probes.parse(bad)

    def test_merge_keeps_the_first_index(self) -> None:
        self.assertEqual(live_probes.merge([3, 1], [1, 2, 3]), [3, 1, 2])

    def test_insert_after_lift_i(self) -> None:
        code, held = live_probes.insert(TEXT, [0x00401002, 0x00401001, 0x00401000])
        self.assertEqual(held, [0x00401002, 0x00401000], "0x00401001 is no label of the function")
        self.assertIn("L_00401002: LIFT_I(0x00401002u, 1) live_probe_hit(c, 0u); { uint32_t t", code)
        self.assertIn("L_00401000: LIFT_I(0x00401000u, 0) live_probe_hit(c, 2u); c->r[0] = c->r[1];", code)
        self.assertEqual(CALL.sub("", code), TEXT, "nothing else changes")
        self.assertNotIn("case 0x00401002u: goto L_00401002; live_probe", code)

    def test_insert_nothing(self) -> None:
        self.assertEqual(live_probes.insert(TEXT, []), (TEXT, []))
        self.assertEqual(live_probes.insert(TEXT, [0x0040100A]), (TEXT, []))

    def test_table(self) -> None:
        text = live_probes.table([0x1018583F, 0x101857D0], ["void probed_10185780(lift_ctx *c) {\n}\n"])
        self.assertIn("const uint32_t live_probe_addrs[] = {0x1018583fu, 0x101857d0u};", text)
        self.assertIn("const uint32_t live_probe_count = 2u;", text)
        self.assertIn("volatile int64_t live_probe_hits[2];", text)
        self.assertIn('#include "live_extra.h"', text)
        self.assertTrue(text.endswith("void probed_10185780(lift_ctx *c) {\n}\n\n"))
        empty = live_probes.table([], [])
        self.assertIn("live_probe_addrs[] = {0u};", empty)
        self.assertIn("live_probe_count = 0u;", empty)
        self.assertIn("live_probe_hits[1];", empty, "a C array has at least one element")

    def test_defaults_file(self) -> None:
        rows = live_probes.DEFAULTS.read_text(encoding="utf-8").splitlines()
        self.assertTrue(rows[0].startswith("address\t"))
        addrs = live_probes.load_defaults()
        self.assertEqual(len(addrs), len(set(addrs)))
        for row in rows[1:]:
            self.assertRegex(row, r"^[0-9a-f]{8}\t\S")

    def test_the_runner_prints_the_line(self) -> None:
        """live_main.c's line for a first hit begins with what live_probes.reached_line gives (milestones.py reads it)."""
        source = (ROOT / "port" / "lifted_live" / "live_main.c").read_text(encoding="utf-8")
        self.assertIn('printf("' + live_probes.reached_line(0).replace("00000000", "%08x"), source)
        self.assertIn('printf("probe hits:', source)


@unittest.skipIf(capstone is None, f"lifted-tier modules unavailable: {IMPORT_ERROR}")
class LifterTests(unittest.TestCase):
    """Probes in the C the lifter writes."""

    def lift(self, addr: int, code: bytes) -> str:
        fn = Function(addr=addr, name="test", ranges=((addr, addr + len(code)),), sha256="", pop_bytes=0, fp_ret=False)
        insns = list(meta._decoder().disasm(code, addr))
        return lifter.lift_function(meta.Meta(fn=fn, insns=insns)).code

    def test_probes_in_lifted_code(self) -> None:
        # mov eax, ecx; inc eax; ret
        text = self.lift(0x00401000, bytes.fromhex("8bc140c3"))
        code, held = live_probes.insert(text, [0x00401003, 0x00401001, 0x00401002])
        self.assertEqual(held, [0x00401003, 0x00401002], "0x00401001 is inside mov eax, ecx")
        self.assertEqual([int(i) for i in CALL.findall(code)], [2, 0], "one call per probe, in the order of the code")
        self.assertRegex(code, r"(?m)^L_00401003: LIFT_I\(0x00401003u, 2\) live_probe_hit\(c, 0u\); ")
        self.assertRegex(code, r"(?m)^L_00401002: LIFT_I\(0x00401002u, 1\) live_probe_hit\(c, 2u\); ")
        self.assertEqual(CALL.sub("", code), text)


@unittest.skipIf(capstone is None or not IMAGE_PATH.exists(), "needs capstone and the game's DLL")
class ImageTests(unittest.TestCase):
    def test_default_probes_are_instructions_of_the_image(self) -> None:
        """Each default probe is an instruction of every inventory function whose body holds it."""
        probes = live_probes.load_defaults()
        holders = live_probes.holders(probes, load_functions())
        found: dict[int, int] = {}
        for fn in holders:
            _, held = live_probes.insert(lifter.lift_function(meta.build_meta(fn)).code, probes)
            for addr in held:
                found[addr] = found.get(addr, 0) + 1
        self.assertEqual(sorted(found), sorted(probes))

    def test_the_battle_probes_are_the_calls_that_pass_the_phase_events_on(self) -> None:
        """0x1018583f and 0x101857d0 (milestones.py's module text): both are call 0x1016d9f0 in 0x10185780."""
        fn = next(f for f in load_functions() if f.addr == 0x10185780)
        by_addr = {i.address: i for i in meta.build_meta(fn).insns}
        for addr in (0x1018583F, 0x101857D0):
            self.assertEqual((by_addr[addr].mnemonic, by_addr[addr].op_str), ("call", "0x1016d9f0"), f"{addr:08x}")
        self.assertEqual(by_addr[0x1018582F].op_str, "dword ptr [esp + 4], 0x1174dae8")
        self.assertEqual(by_addr[0x101857C0].op_str, "dword ptr [esp + 4], 0x1174da24")
        image = load_image()
        dword = lambda a: struct.unpack_from("<I", image, a - IMAGE_BASE)[0]  # noqa: E731
        for vtable, name in ((0x1174DAE8, b"BattleConflictPhaseCommenced\0"), (0x1174DA24, b"BattleDeploymentPhaseCommenced\0")):
            slot2 = dword(vtable + 8)
            ins = next(meta._decoder().disasm(image[slot2 - IMAGE_BASE:slot2 - IMAGE_BASE + 5], slot2))
            self.assertEqual(ins.mnemonic, "mov")
            text = int(ins.op_str.split(", ")[1], 16)
            self.assertEqual(image[text - IMAGE_BASE:text - IMAGE_BASE + len(name)], name, f"{vtable:08x} slot 2")


if __name__ == "__main__":
    unittest.main()
