#!/usr/bin/env python3
"""Probes of the live build (scripts/lift/live_probes.py): where build_live.py puts live_probe_hit in the lifted C.

The text tests need neither the game nor capstone nor a compiler. The lifter tests lift a few instructions written
here (a test input, not code of the game) and are skipped without capstone. The image tests, skipped without
capstone or the game's DLL, lift the functions that hold the default probes and read the code of the battle
probes and of the gameplay probes (events, the battle script's phase names, the front end's Quit, the campaign turn's
sync logger call and end-turn warning dialog, the save and load buttons, the post-battle results screen and its
Continue). Building and running are not tested here: the commit that added this file records a short functional run.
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

    EVENT_ROW = re.compile(r"^0x([0-9a-f]{8}) passes the (\w+) event \(vtable 0x([0-9a-f]{8})\) to 0x([0-9a-f]{8})$")
    PHASE_ROW = re.compile(r"^the battle script's notifier 0x10222380 names the phase (\w+) \(push 0x([0-9a-f]{8})\)")

    def test_the_gameplay_probes_are_what_probes_tsv_says(self) -> None:
        """Each "passes the X event" row: a call of the dispatcher in that function, the 16 instructions before it store
        the vtable, whose slot 2 returns the text X. Each phase row: the push of the phase's name in the notifier. The
        Quit rows: the instruction after 0x11049c1f-0x11049c2f's button_quit test, the quit dialog's entry."""
        image = load_image()
        dword = lambda a: struct.unpack_from("<I", image, a - IMAGE_BASE)[0]  # noqa: E731
        text = lambda a: image[a - IMAGE_BASE:].split(b"\0", 1)[0]  # noqa: E731
        functions = {f.addr: f for f in load_functions()}
        rows = dict(row.split("\t", 1) for row in live_probes.DEFAULTS.read_text(encoding="utf-8").splitlines()[1:])
        events = phases = 0
        for key, what in rows.items():
            addr = int(key, 16)
            if (m := self.EVENT_ROW.match(what)) is not None:
                fn, name, vtable, target = int(m.group(1), 16), m.group(2), int(m.group(3), 16), int(m.group(4), 16)
                insns = meta.build_meta(functions[fn]).insns
                k = next(i for i, ins in enumerate(insns) if ins.address == addr)
                self.assertEqual((insns[k].mnemonic, insns[k].op_str), ("call", f"0x{target:08x}"), key)
                self.assertTrue(any(ins.mnemonic == "mov" and ins.op_str.endswith(f", 0x{vtable:08x}") for ins in insns[k - 16:k]), key)
                slot2 = dword(vtable + 8)
                ret = list(meta._decoder().disasm(image[slot2 - IMAGE_BASE:slot2 - IMAGE_BASE + 6], slot2))
                self.assertEqual((ret[0].mnemonic, ret[1].mnemonic), ("mov", "ret"), f"{vtable:08x} slot 2")
                self.assertEqual(text(int(ret[0].op_str.split(", ")[1], 16)), name.encode(), key)
                events += 1
            elif (m := self.PHASE_ROW.match(what)) is not None:
                ins = next(meta._decoder().disasm(image[addr - IMAGE_BASE:addr - IMAGE_BASE + 5], addr))
                self.assertEqual((ins.mnemonic, ins.op_str), ("push", f"0x{m.group(2)}"), key)
                self.assertEqual(text(int(m.group(2), 16)), m.group(1).encode(), key)
                phases += 1
        self.assertEqual((events, phases), (17, 3))
        quit_test = {ins.address: ins for ins in meta.build_meta(functions[0x11049B70]).insns}
        self.assertEqual(quit_test[0x11049C1F].op_str, "0x11860068")
        self.assertEqual(text(0x11860068), b"button_quit")
        self.assertEqual((quit_test[0x11049C25].op_str, quit_test[0x11049C2F].mnemonic), ("0x100f28e0", "je"))
        self.assertIn(0x11049C35, quit_test)
        self.assertEqual([text(int(quit_test[a].op_str, 16)) for a in (0x11049C51, 0x11049C8E)],
                         [b"quit_game_main", b"ui\\Common UI\\dialogue_box"], "the front end's own quit dialog")
        self.assertIn(0x11211180, functions, "the quit dialog's builder is an inventory function")
        dialog = {ins.address: ins for ins in meta.build_meta(functions[0x11211180]).insns}
        self.assertEqual([text(int(dialog[a].op_str.split(", ")[1], 16)) for a in (0x112111A8, 0x112111B2, 0x112111B7)],
                         [b"quit_warning", b"quit_battle", b"quit_game_main"])
        self.assertEqual(text(0x1186022C), b"ui\\Common UI\\dialogue_box")

    def test_the_campaign_battle_probes_are_what_probes_tsv_says(self) -> None:
        """The pre-battle panel's Attack row: the instruction after 0x110e9ea0's button_attack test, which comes before its
        button_autoresolve test. BattleCompleted (0x10753e83) is passed on inside the campaign tick only: 0x107503c0 is
        reached by two direct calls in 0x1078d920 and 0x1078d920 by one in the tick 0x106c38f0 (gameplay_identity.md,
        step 3), with no other call, jump or stored pointer to either in the image."""
        image = load_image()
        text = lambda a: image[a - IMAGE_BASE:].split(b"\0", 1)[0]  # noqa: E731
        functions = {f.addr: f for f in load_functions()}
        rows = dict(row.split("\t", 1) for row in live_probes.DEFAULTS.read_text(encoding="utf-8").splitlines()[1:])
        self.assertIn("110e9f04", rows)
        listener = meta.build_meta(functions[0x110E9EA0]).insns
        at = {ins.address: ins for ins in listener}
        self.assertEqual([(at[a].mnemonic, at[a].op_str) for a in (0x110E9EEE, 0x110E9EF4, 0x110E9EFE)],
                         [("push", "0x1186d7d8"), ("call", "0x100f28e0"), ("je", "0x110e9f9a")])
        self.assertEqual(listener[listener.index(at[0x110E9EFE]) + 1].address, 0x110E9F04)
        self.assertEqual((at[0x110E9F9F].op_str, at[0x110E9FA5].op_str), ("0x1186d7e8", "0x100f28e0"))
        self.assertEqual((text(0x1186D7D8), text(0x1186D7E8)), (b"button_attack", b"button_autoresolve"))
        for addr in ("0x110e9ea0", "0x110e9ef4", "0x1186d7d8", "0x1186d7e8"):
            self.assertIn(addr, rows["110e9f04"])

        def reached_from(target: int) -> list[int]:
            """Every rel32 call, jump or conditional jump to target, every rel8 jump to it, and every dword equal to it."""
            out = []
            for o in range(len(image) - 6):
                op = image[o]
                if op in (0xE8, 0xE9) and (IMAGE_BASE + o + 5 + struct.unpack_from("<i", image, o + 1)[0]) & 0xFFFFFFFF == target:
                    out.append(IMAGE_BASE + o)
                elif op == 0x0F and 0x80 <= image[o + 1] <= 0x8F and \
                        (IMAGE_BASE + o + 6 + struct.unpack_from("<i", image, o + 2)[0]) & 0xFFFFFFFF == target:
                    out.append(IMAGE_BASE + o)
            for o in range(max(0, target - IMAGE_BASE - 130), target - IMAGE_BASE + 130):
                if (image[o] == 0xEB or 0x70 <= image[o] <= 0x7F) and IMAGE_BASE + o + 2 + struct.unpack_from("<b", image, o + 1)[0] == target:
                    out.append(IMAGE_BASE + o)
            out += [IMAGE_BASE + m.start() for m in re.finditer(re.escape(struct.pack("<I", target)), image)]
            return sorted(out)

        self.assertEqual(reached_from(0x107503C0), [0x1078E345, 0x1078E8A4])
        self.assertEqual(reached_from(0x1078D920), [0x106C3A2A])
        tick = {ins.address: ins for ins in meta.build_meta(functions[0x106C38F0]).insns}
        self.assertEqual((tick[0x106C3A2A].mnemonic, tick[0x106C3A2A].op_str), ("call", "0x1078d920"))
        inner = {ins.address: ins for ins in meta.build_meta(functions[0x1078D920]).insns}
        for site in (0x1078E345, 0x1078E8A4):
            self.assertEqual((inner[site].mnemonic, inner[site].op_str), ("call", "0x107503c0"))
        self.assertEqual([f.addr for f in live_probes.holders([0x10753E83], list(functions.values()))], [0x107503C0])

    SYNC_ROW = re.compile(r"^the sync logger call \(0x10c87f30, ecx 0x11f843f4\) in 0x([0-9a-f]{8}) with the label (\S+) "
                          r"\(push 0x([0-9a-f]{8})\) and LINE 0x([0-9a-f]+)$")

    def test_the_campaign_turn_probes_are_what_probes_tsv_says(self) -> None:
        """The sync logger row (scripts/test_sync_logger_sites.py has the logger's twelve calls): the call of the entry
        in that function, the label pushed last and its text, the line pushed. The end-turn warning row: the
        instruction after 0x111b2a20's 0x107aa0d0 test, in a function that pushes the dialog's strings it names."""
        image = load_image()
        text = lambda a: image[a - IMAGE_BASE:].split(b"\0", 1)[0]  # noqa: E731
        functions = {f.addr: f for f in load_functions()}
        rows = dict(row.split("\t", 1) for row in live_probes.DEFAULTS.read_text(encoding="utf-8").splitlines()[1:])
        m = self.SYNC_ROW.match(rows["10774150"])
        self.assertIsNotNone(m, rows["10774150"])
        fn, name, label, line = int(m.group(1), 16), m.group(2), int(m.group(3), 16), int(m.group(4), 16)
        insns = meta.build_meta(functions[fn]).insns
        k = next(i for i, ins in enumerate(insns) if ins.address == 0x10774150)
        self.assertEqual((insns[k].mnemonic, insns[k].op_str), ("call", "0x10c87f30"))
        self.assertEqual([(i.mnemonic, i.op_str) for i in (insns[k - 1], insns[k - 2])],
                         [("mov", "ecx, 0x11f843f4"), ("push", f"0x{label:08x}")])
        self.assertIn(("push", f"0x{line:x}"), [(i.mnemonic, i.op_str) for i in insns[k - 8:k]])
        self.assertEqual(text(label), name.encode())
        self.assertIn("111b2a4a", rows)
        warn = meta.build_meta(functions[0x111B2A20]).insns
        at = {ins.address: ins for ins in warn}
        self.assertEqual((at[0x111B2A3A].mnemonic, at[0x111B2A3A].op_str), ("call", "0x107aa0d0"))
        self.assertEqual((at[0x111B2A44].mnemonic, at[0x111B2A44].op_str), ("je", "0x111b2be8"))
        self.assertEqual(warn[warn.index(at[0x111B2A44]) + 1].address, 0x111B2A4A)
        pushed = {int(i.op_str, 16) for i in warn if i.mnemonic == "push" and i.op_str.startswith("0x1")}
        for addr, want in ((0x1187F278, b"campaign_localised_strings_string_end_turn_warning_dialog_title"),
                           (0x1187F2B8, b"campaign_localised_strings_string_end_turn_warning_dialog_message"),
                           (0x1186021C, b"dialogue_box")):
            self.assertIn(addr, pushed, f"{addr:08x}")
            self.assertEqual(text(addr), want)
            self.assertIn(f"push 0x{addr:08x}", rows["111b2a4a"])

    def test_the_save_and_load_button_probes_are_what_probes_tsv_says(self) -> None:
        """111ce72d: in the campaign Game Menu's handler 0x111ce540, button_save sets the mode 6 and opens the load-save
        panel; the probe is the instruction after the button_ok test and the mode-6 test, before the call that reads
        the panel's input_name. 1125f65e: the instruction after 0x1125f440's button_load test; 0x1125f440 is the second
        slot of the vtable that 0x100be6d0 registers under the name LoadGame."""
        image = load_image()
        dword = lambda a: struct.unpack_from("<I", image, a - IMAGE_BASE)[0]  # noqa: E731
        text = lambda a: image[a - IMAGE_BASE:].split(b"\0", 1)[0]  # noqa: E731
        functions = {f.addr: f for f in load_functions()}
        rows = dict(row.split("\t", 1) for row in live_probes.DEFAULTS.read_text(encoding="utf-8").splitlines()[1:])
        at = lambda fn: {ins.address: (ins.mnemonic, ins.op_str) for ins in meta.build_meta(functions[fn]).insns}  # noqa: E731
        menu = at(0x111CE540)
        self.assertEqual([menu[a] for a in (0x111CE5A0, 0x111CE5A6, 0x111CE5B5, 0x111CE5C0)],
                         [("push", "0x1186d3b4"), ("call", "0x100f28e0"), ("mov", "dword ptr [edi + 0x3c], 6"), ("call", "0x112112e0")])
        self.assertEqual([menu[a] for a in (0x111CE5DB, 0x111CE5E1, 0x111CE5EB, 0x111CE5F1, 0x111CE5F4, 0x111CE724, 0x111CE727)],
                         [("push", "0x1185e014"), ("call", "0x100f28e0"), ("je", "0x111ce74d"), ("mov", "eax, dword ptr [edi + 0x3c]"),
                          ("cmp", "eax, 7"), ("cmp", "eax, 6"), ("jne", "0x111ce831")])
        self.assertEqual((menu[0x111CE72D], menu[0x111CE736]), (("mov", "ecx, dword ptr [edi + 0x64]"), ("call", "0x1129c8b0")))
        self.assertEqual([text(a) for a in (0x1186D3B4, 0x1185E014)], [b"button_save", b"button_ok"])
        self.assertIn(("push", "0x11887644"), at(0x112112E0).values())
        self.assertEqual(text(0x11887644), b"ui\\Campaign UI\\load-save_game")
        self.assertIn(("push", "0x11879528"), at(0x1129C8C0).values())
        self.assertEqual(text(0x11879528), b"input_name")
        for addr in (0x1186D3B4, 0x1185E014, 0x111CE5B5, 0x111CE724, 0x112112E0, 0x1129C8B0, 0x11879528):
            self.assertIn(f"0x{addr:08x}", rows["111ce72d"])
        load = at(0x1125F440)
        self.assertEqual([load[a] for a in (0x1125F64C, 0x1125F652, 0x1125F65C)],
                         [("push", "0x1188647c"), ("call", "0x100f28e0"), ("je", "0x1125f6c0")])
        self.assertIn(0x1125F65E, load)
        self.assertEqual(text(0x1188647C), b"button_load")
        self.assertEqual(dword(0x11890178 + 4), 0x1125F440)
        register = at(0x100BE6D0)
        self.assertEqual(register[0x100BE6D1], ("push", "0x118907a4"))
        self.assertEqual(text(0x118907A4), b"LoadGame")
        self.assertIn(("mov", "dword ptr [0x1202f4dc], 0x11890178"), register.values())
        for addr in (0x11890178, 0x100BE6D1, 0x1125F652, 0x1188647C):
            self.assertIn(f"0x{addr:08x}", rows["1125f65e"])

    def test_the_results_screen_probes_are_what_probes_tsv_says(self) -> None:
        """110a47c9 and 110a4ca6: 0x110a4e50 makes a PostBattleLoadingScreenPanel with the vtables 0x118695a0 (at +0)
        and 0x118696a4 (at +0x68), whose second slots are 0x110a4450 and 0x110a4c90. 110a47c9: the instruction after
        0x110a4450's test of [edi+0x90] (0x10fa72c0's value), before the allies_results lookup. 110a4ca6: the instruction
        after 0x110a4c90's test of the clicked component against the panel's button_continue (kept at [edi+0x44] by
        0x110a4450; edi-0x24 is +0x44 of the panel from its +0x68), the call of 0x110c9810, which holds the
        LoadingScreenDismissed probe 110c986c."""
        image = load_image()
        dword = lambda a: struct.unpack_from("<I", image, a - IMAGE_BASE)[0]  # noqa: E731
        text = lambda a: image[a - IMAGE_BASE:].split(b"\0", 1)[0]  # noqa: E731
        functions = {f.addr: f for f in load_functions()}
        rows = dict(row.split("\t", 1) for row in live_probes.DEFAULTS.read_text(encoding="utf-8").splitlines()[1:])
        at = lambda fn: {ins.address: (ins.mnemonic, ins.op_str) for ins in meta.build_meta(functions[fn]).insns}  # noqa: E731
        make = at(0x110A4E50)
        self.assertEqual([make[a] for a in (0x110A4E54, 0x110A4E76, 0x110A4EAF, 0x110A4ED7)],
                         [("push", "0xac"), ("push", "0x118697a8"), ("mov", "dword ptr [ebp], 0x118695a0"),
                          ("mov", "dword ptr [ebp + 0x68], 0x118696a4")])
        self.assertEqual(text(0x118697A8), b"PostBattleLoadingScreenPanel")
        self.assertEqual((dword(0x118695A0 + 4), dword(0x118696A4 + 4)), (0x110A4450, 0x110A4C90))
        setup = at(0x110A4450)
        self.assertEqual([setup[a] for a in (0x110A4484, 0x110A4489, 0x110A44A4, 0x110A44BE, 0x110A44D7, 0x110A44E4)],
                         [("call", "0x10fa72c0"), ("mov", "dword ptr [edi + 0x90], eax"), ("push", "0x11867644"),
                          ("mov", "dword ptr [edi + 0x44], eax"), ("lea", "eax, [edi + 0x68]"), ("call", "0x10ccc5a0")])
        self.assertEqual([setup[a] for a in (0x110A47BB, 0x110A47C1, 0x110A47C3)],
                         [("mov", "ecx, dword ptr [edi + 0x90]"), ("test", "ecx, ecx"), ("je", "0x110a49a1")])
        self.assertIn(0x110A47C9, setup)
        self.assertEqual([setup[a] for a in (0x110A483A, 0x110A484A, 0x110A4856)],
                         [("call", "0x110d2e50"), ("call", "0x110d2e50"), ("push", "0x1186eea4")])
        self.assertEqual([text(a) for a in (0x11867644, 0x1186EEA4)], [b"button_continue", b"allies_results"])
        cont = at(0x110A4C90)
        self.assertEqual([cont[a] for a in (0x110A4CA1, 0x110A4CA4, 0x110A4CA6, 0x110A4CA9)],
                         [("cmp", "eax, dword ptr [edi - 0x24]"), ("jne", "0x110a4cb6"), ("lea", "ecx, [edi - 0x68]"),
                          ("call", "0x110c9810")])
        self.assertTrue(functions[0x110C9810].contains(0x110C986C))
        self.assertIn("110c986c", rows)
        for addr in (0x110A4E50, 0x118695A0, 0x118697A8, 0x110A4489, 0x110A47C3, 0x1186EEA4, 0x110A4856):
            self.assertIn(f"0x{addr:08x}", rows["110a47c9"])
        for addr in (0x118696A4, 0x11867644, 0x110A44BE, 0x10CCC5A0, 0x110A4CA1, 0x110C9810):
            self.assertIn(f"0x{addr:08x}", rows["110a4ca6"])


if __name__ == "__main__":
    unittest.main()
