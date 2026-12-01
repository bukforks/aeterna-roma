#!/usr/bin/env python3
"""scripts/lift/battle_ticks.py without a run: the phase timeline, the comparison of two tick-log folders (tick 0, the
first difference, the engine's desync report, both sides' conditions, the record milestones.py reads), the tick logs'
provenance, and the switches both launchers write.

The tick logs the tests write are in the form the engine writes them (lines copied from the salvaged lifted run
generated/lifted/battle_ticks/I_click/ticks: the heading, and the MANAGER::set_battle_phase entry of its tick 276); their
values and sums are made up here and are not the game's. The salvage tests read that folder and are skipped without
it. The image tests, skipped without capstone or the game's DLL, read the phase setter, the notifier and its
predicates that PHASES names.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import battle_ticks  # noqa: E402
import provenance  # noqa: E402

try:
    import capstone
    from image import IMAGE_BASE, IMAGE_PATH, load_image
except ImportError as error:  # capstone is not installed everywhere
    capstone = None
    IMPORT_ERROR = str(error)
else:
    IMPORT_ERROR = ""

SALVAGED = ROOT / "generated" / "lifted" / "battle_ticks"
PHASE = battle_ticks.PHASE_ENTRY
SQUAD = "SQUAD::update"


def tick_text(tick: int, entries: list[tuple[str, str]], total: int) -> str:
    """One tick log as the engine writes it (CRLF): the heading, then 'i: NAME\\t\\tV\\t0\\t0\\t\\tLINE n\\t\\tentry ...'."""
    lines = [f"log tick {tick}", "", "", f"LOG FOR TICK {tick} (sum {total:X}, {len(entries)} items logged, stored last {len(entries)}) "
                                         "Destroyed: false Log fails: 0"]
    lines += [f"{i}: {name}\t\t{value}\t0\t0\t\tLINE 7683\t\tentry {i} ({i})     checksum 1DE03" for i, (name, value) in enumerate(entries)]
    return "\r\n".join(lines) + "\r\n"


def write_ticks(folder: Path, ticks: dict[int, list[tuple[str, str]]], replay: bool = True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for tick, entries in ticks.items():
        (folder / f"sync_logger_tick_{tick}{'_replay' if replay else ''}.txt").write_bytes(
            tick_text(tick, entries, 0x1000 + tick + len(entries)).encode("latin1"))
    return folder


def battle(n: int, phases: dict[int, int], squads: int = 2) -> dict[int, list[tuple[str, str]]]:
    """n ticks: the phase entries given (tick -> value), and squad entries from the first conflict value on."""
    out, moving = {}, False
    for tick in range(n):
        entries = []
        if tick in phases:
            entries.append((PHASE, f"{phases[tick]:X}"))
            moving = moving or phases[tick] in battle_ticks.CONFLICT
        if moving:
            entries += [(SQUAD, f"{0xC9EE0000 + 16 * tick + k:X}") for k in range(squads)]
        out[tick] = entries
    return out


PYDNA_LIKE = {3: 1, 5: 2, 7: 3, 276: 7}  # the phase entries the salvaged Pydna logs hold (module text)


class PhaseTests(unittest.TestCase):
    def phases(self, folder: Path) -> tuple[int, str]:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = battle_ticks.phases(argparse.Namespace(dir=str(folder)))
        return code, out.getvalue()

    def test_an_unfinished_battle(self) -> None:
        folder = write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())), battle(300, PYDNA_LIKE))
        code, text = self.phases(folder)
        self.assertEqual(code, 2)
        self.assertEqual(text.splitlines(), ["tick 3: 1 PrebattleWeather", "tick 5: 2 PrebattleCinematic", "tick 7: 3 Deployment",
                                             "tick 276: 7 Deployed", "battle not complete: last phase 7 at tick 276"])

    def test_a_finished_battle(self) -> None:
        folder = write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())), battle(320, {**PYDNA_LIKE, 300: 8, 310: 12}), replay=False)
        code, text = self.phases(folder)
        self.assertEqual(code, 0)
        self.assertIn("tick 300: 8 VictoryCountdown", text)
        self.assertIn("tick 310: C Complete", text)
        self.assertTrue(text.endswith("battle complete at tick 310\n"), text)
        code, text = self.phases(write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())), battle(20, {3: 1, 9: 13})))
        self.assertEqual((code, text.splitlines()[-1]), (0, "battle complete at tick 9"), "D is Complete too")

    def test_values_without_a_name(self) -> None:
        code, text = self.phases(write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())), battle(20, {2: 4, 4: 11, 6: 0})))
        self.assertEqual(code, 2)
        self.assertEqual(text.splitlines()[:3], ["tick 2: 4", "tick 4: B", "tick 6: 0"])

    def test_no_phase_and_no_logs(self) -> None:
        folder = write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())), {0: [], 1: []})
        self.assertEqual(self.phases(folder), (2, f"battle not complete: no {PHASE} entry in 2 ticks\n"))
        self.assertEqual(self.phases(folder / "absent")[0], 2)

    def test_the_names(self) -> None:
        self.assertEqual({v: n for v, (n, _, _) in battle_ticks.PHASES.items()},
                         {1: "PrebattleWeather", 2: "PrebattleCinematic", 3: "Deployment", 5: "Deployment", 6: "Deployed", 7: "Deployed",
                          8: "VictoryCountdown", 9: "Deployed", 10: "Deployed", 12: "Complete", 13: "Complete"})
        self.assertEqual(battle_ticks.COMPLETE, (12, 13))


@unittest.skipUnless((SALVAGED / "I_click" / "ticks").is_dir(), "no salvaged Pydna tick logs in generated/lifted/battle_ticks")
class SalvageTests(unittest.TestCase):
    def test_the_pydna_click_run_s_phases(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = battle_ticks.phases(argparse.Namespace(dir=str(SALVAGED / "I_click" / "ticks")))
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue().splitlines(), ["tick 3: 1 PrebattleWeather", "tick 5: 2 PrebattleCinematic", "tick 7: 3 Deployment",
                                                       "tick 276: 7 Deployed", "battle not complete: last phase 7 at tick 276"])

    @unittest.skipUnless((SALVAGED / "J_replay" / "profile").is_dir(), "no salvaged replay run")
    def test_the_replay_run_writes_what_switches_gives(self) -> None:
        script = SALVAGED / "J_replay" / "profile" / "The Creative Assembly" / "Rome2" / "scripts" / "user.script.txt"
        self.assertEqual(battle_ticks.script_bytes(battle_ticks.switches(388, replay=True)), script.read_bytes())


class SwitchTests(unittest.TestCase):
    def test_switches(self) -> None:
        self.assertEqual(battle_ticks.script_bytes(battle_ticks.switches(388, replay=True)),
                         b"constant_random_seed true;\r\nDUMP_TICKLOGS 388;\r\nforce_exit_after_battle true;\r\ngame_startup_mode replay det_input;\r\n")
        self.assertEqual(battle_ticks.switches(200), ["constant_random_seed true", "DUMP_TICKLOGS 200", "force_exit_after_battle true",
                                                      "game_startup_mode battle script\\py_pydna\\py_battle.xml"])
        self.assertIn("ALWAYS_SAVE_BATTLE_REPLAY true", battle_ticks.switches(600, save_replay=True))


class Sides:
    """Two run folders laid out as the launchers leave them: <run>/ticks and <run>/profile (run_original.py's layout)."""

    def __init__(self, root: Path, n: int = 12, phases: dict[int, int] | None = None, replay: bytes = b"a stand-in replay") -> None:
        self.root = root
        self.dirs = {}
        for role in ("original", "lifted"):
            run = root / role
            profile = run / "profile"
            (profile / "scripts").mkdir(parents=True)
            (profile / "scripts" / "user.script.txt").write_bytes(battle_ticks.script_bytes(battle_ticks.switches(n, replay=True)))
            (profile / "replays").mkdir()
            (profile / "replays" / "det_input.replay").write_bytes(replay)
            (profile / "logs").mkdir()
            (profile / "logs" / "mods.log.txt").write_bytes(b"data.pack\r\n\tthis is a RELEASE pack\r\n")
            self.dirs[role] = write_ticks(run / "ticks", battle(n, phases or {1: 1, 3: 3, 8: 7}))

    def vouch(self, role: str, image: dict, dll: str, prefs: str = "none") -> None:
        battle_ticks.write_tick_provenance(self.dirs[role], role, [{"pid": 1, "image": image, "dll": {"sha256": dll}, "layer": ""}],
                                           game_arguments=[], preferences_at_start=prefs)

    def compare(self, record: Path | None = None) -> tuple[int, str]:
        args = argparse.Namespace(a=str(self.dirs["original"]), b=str(self.dirs["lifted"]), record=str(record) if record else None)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = battle_ticks.compare(args)
        return code, out.getvalue()


PINNED = {"path": r"X:\decompilation\Total War Rome II\Rome2.exe", "sha256": provenance.PINNED_EXE_SHA256}


class CompareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_identical_sides(self) -> None:
        sides = Sides(self.root)
        sides.vouch("original", PINNED, provenance.PINNED_DLL_SHA256)
        sides.vouch("lifted", {"path": "live.exe", "sha256": "1" * 64}, "2" * 64)
        code, text = sides.compare(self.root / "record.json")
        self.assertEqual(code, 0, text)
        lines = text.splitlines()
        self.assertEqual(lines[:4], ["ticks: A 12, B 12, both 12, identical 12", "identical ticks with entries: 6 (11 entries)", "tick 0: identical",
                                     "conflict phase: MANAGER::set_battle_phase 7 at tick 8 on both, every tick through it identical"])
        self.assertTrue(lines[4].startswith("conditions: the same; replay "), lines[4])
        self.assertEqual(lines[-1], "no differing tick")
        record = json.loads((self.root / "record.json").read_text(encoding="utf-8"))
        self.assertTrue(record["conditions"]["same"])
        self.assertEqual((record["ticks"]["both"], record["ticks"]["identical"], record["ticks"]["tick0"]), (12, 12, "identical"))
        self.assertEqual(record["ticks"]["conflict"], {"tick": 8, "value": "7", "identical_through": True})
        self.assertEqual(record["sides"]["original"]["provenance"]["records_vouched"], 12)
        self.assertNotIn("records", record["sides"]["original"]["provenance"], "the hashes stay beside the logs")
        self.assertIsNone(record["sides"]["lifted"]["unvouched"])

    def test_a_differing_tick(self) -> None:
        sides = Sides(self.root)
        moved = sides.dirs["lifted"] / "sync_logger_tick_10_replay.txt"
        moved.write_bytes(moved.read_bytes().replace(b"C9EE00A1", b"C9EE00A2"))
        code, text = sides.compare()
        self.assertEqual(code, 1)
        self.assertIn("FIRST DIFFERING TICK 10: A sum 100C (2 items), B sum 100C (2 items); 1 ticks differ", text,
                      "the same sum: a stand-in file whose heading was not changed with its entry")
        self.assertIn(f"  first differing entry 1:\n    A {SQUAD}\tC9EE00A1\t0\t0\t7683\n    B {SQUAD}\tC9EE00A2\t0\t0\t7683", text)

    def test_tick_0_is_named(self) -> None:
        sides = Sides(self.root)
        zero = sides.dirs["lifted"] / "sync_logger_tick_0_replay.txt"
        zero.write_bytes(zero.read_bytes().replace(b"sum 1000", b"sum 1001"))
        code, text = sides.compare()
        self.assertEqual(code, 1)
        self.assertIn("tick 0: different", text)
        zero.unlink()
        self.assertIn("tick 0: not logged on B", sides.compare()[1])

    def test_the_engine_s_desync_report(self) -> None:
        sides = Sides(self.root)
        (sides.dirs["original"] / battle_ticks.DESYNC).write_text("desync at tick 5", encoding="utf-8")
        self.assertIn("REPLAY DESYNC reported by the engine on A", sides.compare()[1])

    def test_conditions(self) -> None:
        sides = Sides(self.root)
        code, text = sides.compare()
        self.assertIn("conditions: NOT ALL RECORDED, the comparison is not established", text)
        self.assertIn("not recorded: preferences_at_start: not recorded for A or B (preferences.script.txt after the run: A none, B none)", text)
        sides.vouch("original", PINNED, provenance.PINNED_DLL_SHA256)
        sides.vouch("lifted", {"path": "live.exe", "sha256": "1" * 64}, "2" * 64)
        (self.root / "lifted" / "profile" / "replays" / "det_input.replay").write_bytes(b"another replay")
        script = self.root / "lifted" / "profile" / "scripts" / "user.script.txt"
        script.write_bytes(script.read_bytes().replace(b"constant_random_seed true;\r\n", b""))
        code, text = sides.compare(self.root / "record.json")
        self.assertEqual(code, 0, "the ticks are still compared and reported")
        self.assertIn("conditions: DIFFERENT, the comparison is void", text)
        self.assertIn("  DIFFERENT: replay: A ", text)
        self.assertIn("  DIFFERENT: switches: A ['constant_random_seed true', ", text)
        record = json.loads((self.root / "record.json").read_text(encoding="utf-8"))
        self.assertFalse(record["conditions"]["same"])
        self.assertEqual(len(record["conditions"]["different"]), 2)

    def test_a_battle_without_a_replay_names_its_mode(self) -> None:
        sides = Sides(self.root)
        script = self.root / "original" / "profile" / "scripts" / "user.script.txt"
        script.write_bytes(battle_ticks.script_bytes(battle_ticks.switches(12)))
        self.assertEqual(battle_ticks.conditions(sides.dirs["original"])["replay"], "none: game_startup_mode battle script\\py_pydna\\py_battle.xml")

    def test_battle_ticks_run_s_layout(self) -> None:
        run = self.root / "J"
        rome2 = run / "profile" / "The Creative Assembly" / "Rome2"
        (rome2 / "logs").mkdir(parents=True)
        (rome2 / "logs" / "mods.log.txt").write_bytes(b"x\r\n")
        self.assertEqual(battle_ticks.run_profile(write_ticks(run / "ticks", {0: []})), rome2)
        self.assertIsNone(battle_ticks.run_profile(write_ticks(self.root / "bare" / "ticks", {0: []})))


class ProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ticks = write_ticks(Path(self.enterContext(tempfile.TemporaryDirectory())) / "ticks", battle(5, {1: 1}))

    def side(self, role: str, image: dict, dll: str) -> dict:
        battle_ticks.write_tick_provenance(self.ticks, role, [{"pid": 7, "image": image, "dll": {"sha256": dll}}])
        return battle_ticks.read_tick_provenance(self.ticks)

    def test_the_logs_are_vouched_for(self) -> None:
        found = self.side("original", PINNED, provenance.PINNED_DLL_SHA256)
        self.assertEqual(sorted(found["records"]), sorted(f.name for f in self.ticks.glob("sync_logger_tick_*.txt")))
        self.assertIsNone(battle_ticks.unvouched(self.ticks, found))
        (self.ticks / "sync_logger_tick_2_replay.txt").write_bytes(b"changed")
        self.assertIn("1 tick logs in", battle_ticks.unvouched(self.ticks, found))
        (self.ticks / battle_ticks.DESYNC).write_text("later", encoding="utf-8")
        self.assertIn("2 tick logs in", battle_ticks.unvouched(self.ticks, found), "a desync report written later is not vouched for")

    def test_only_the_pinned_original_stands_for_the_original(self) -> None:
        self.assertIsNone(battle_ticks.side_refusal(self.side("original", PINNED, provenance.PINNED_DLL_SHA256), "original", None))
        steam = {"path": r"C:\Program Files (x86)\Steam\steamapps\common\Total War Rome II\Rome2.exe", "sha256": provenance.PINNED_EXE_SHA256}
        self.assertTrue(battle_ticks.side_refusal(self.side("original", steam, provenance.PINNED_DLL_SHA256), "original", None)
                        .endswith("the Steam install, not the pinned 2023 build"))
        other = {"path": "Rome2.exe", "sha256": "0" * 64}
        self.assertTrue(battle_ticks.side_refusal(self.side("original", other, provenance.PINNED_DLL_SHA256), "original", None)
                        .endswith("not the pinned 2023 build"))
        lifted = self.side("lifted", {"path": "live.exe", "sha256": "1" * 64}, "2" * 64)
        self.assertEqual(battle_ticks.side_refusal(lifted, "original", None),
                         "not compared: the original game's tick logs are of a lifted run, not of the original")
        self.assertIn("(no ticks_provenance.json)", battle_ticks.side_refusal(None, "original", None))

    def test_the_lifted_side_is_this_checkout_s_build(self) -> None:
        live = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (live / "live.exe").write_bytes(b"a live.exe")
        (live / "lifted.dll").write_bytes(b"a lifted.dll")
        ours = self.side("lifted", {"path": str(live / "live.exe"), "sha256": provenance.sha256(live / "live.exe")},
                         provenance.sha256(live / "lifted.dll"))
        self.assertIsNone(battle_ticks.side_refusal(ours, "lifted", live))
        older = self.side("lifted", {"path": "live.exe", "sha256": "1" * 64}, provenance.sha256(live / "lifted.dll"))
        self.assertTrue(battle_ticks.side_refusal(older, "lifted", live).endswith("not this checkout's build"))
        self.assertIsNone(battle_ticks.side_refusal(older, "lifted", None), "without a build to tie it to, any lifted build")


class BenchTests(unittest.TestCase):
    """bench on a made-up run folder: tick logs whose times are set, and run.txt lines in the launcher's form."""
    STARTED = 1_000_000.0

    def run_dir(self, start_line: bool) -> Path:
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write_ticks(d / "ticks", battle(21, {3: 1, 5: 2, 7: 3, 10: 7}))
        for tick in range(21):  # tick k logged 100 + k/2 s after the start: the conflict (tick 10) at 105 s, tick 20 at 110 s
            t = self.STARTED + 100.0 + 0.5 * tick
            os.utime(d / "ticks" / f"sync_logger_tick_{tick}_replay.txt", (t, t))
        lines = ["  104.000 [fps] frames 1-50: 1.00 fps, run 104.000 s", "  104.500 guest: TIME TO FIRST FRAME 4500",
                 "  106.000 [fps] frames 50-100: 25.00 fps, run 106.000 s", "  109.000 [fps] frames 100-130: 10.00 fps, run 109.000 s",
                 "  111.000 [fps] frames 130-150: 10.00 fps, run 111.000 s",
                 "  112.000 frames in the background:     2 of them made while the game's window was not the foreground one"]
        if start_line:
            lines.insert(0, f"launcher: live.exe started at {self.STARTED + 0.0:.3f} (an ISO time), the 0 of this file's times")
        (d / "run.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        os.utime(d / "run.txt", (self.STARTED + 112.0, self.STARTED + 112.0))
        return d

    def bench(self, d: Path, from_tick: int | None = None) -> tuple[int, list[str]]:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = battle_ticks.bench(argparse.Namespace(dir=str(d), from_tick=from_tick))
        return code, out.getvalue().splitlines()

    def test_exe_needs_its_dll_and_image(self) -> None:
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (d / "live.exe").write_bytes(b"")
        (d / "lifted.dll").write_bytes(b"")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = battle_ticks.run(argparse.Namespace(exe=str(d / "live.exe"), label="unused"))
        self.assertEqual(code, 2)
        self.assertTrue(out.getvalue().strip().endswith("not a live.exe beside its lifted.dll and image.bin (image.bin absent)"))
        self.assertFalse((battle_ticks.OUT / "unused").exists(), "refused before the lock and the run folder")

    def test_from_a_later_tick(self) -> None:
        d = self.run_dir(True)
        code, text = self.bench(d, 13)  # tick 13 at 106.5 s, tick 20 at 110 s: of the [fps] lines only the one at 109 s inside
        self.assertEqual(code, 0)
        self.assertEqual(text[2:5], ["  conflict phase: MANAGER::set_battle_phase 7 at tick 10, logged at 105.0 s",
                                     "ticks (--from-tick) 13-20: 7 ticks in 3.5 s, 2.000 ticks a second; tick to tick: median 0.500 s, longest 0.500 s",
                                     "frames: 1 [fps] line(s) in that span, too few to time"])
        self.assertEqual(self.bench(d, 5)[1][3][:15], "conflict ticks ", "a tick before the conflict phase changes nothing")
        self.assertEqual(self.bench(d, 20), (2, self.bench(d, 20)[1]))
        self.assertTrue(self.bench(d, 20)[1][-1].startswith("  --from-tick 20: no tick log of it, or not before tick 20"))

    def test_the_conflict_span(self) -> None:
        for start_line in (True, False):
            code, text = self.bench(self.run_dir(start_line))
            self.assertEqual(code, 0)
            self.assertEqual(text[1:], [
                "  tick 0 logged at 100.0 s; first frame (TIME TO FIRST FRAME line) at 104.5 s; tick 20 logged at 110.0 s",
                "  conflict phase: MANAGER::set_battle_phase 7 at tick 10, logged at 105.0 s",
                "conflict ticks 10-20: 10 ticks in 5.0 s, 2.000 ticks a second; tick to tick: median 0.500 s, longest 0.500 s",
                "frames 100-130 (the [fps] lines in that span): 10.00 frames a second over 3.0 s",
                "foreground: not recorded by the launcher; live.exe: 2 of them made while the game's window was not the foreground one"])
            self.assertIn("the launcher's start line" if start_line else "run.txt's last write", text[0])

    def test_no_conflict_phase(self) -> None:
        d = self.run_dir(True)
        for tick in range(10, 21):
            (d / "ticks" / f"sync_logger_tick_{tick}_replay.txt").unlink()
        code, text = self.bench(d)
        self.assertEqual((code, text[-1]), (2, "  no conflict phase (MANAGER::set_battle_phase 6-A) in the tick logs"))


@unittest.skipIf(capstone is None or not IMAGE_PATH.exists(), f"needs capstone and the game's DLL {IMPORT_ERROR}")
class ImageTests(unittest.TestCase):
    """PHASES and PHASE_ENTRY against empire.retail.dll."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.image = load_image()
        cls.md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)

    def code(self, addr: int, size: int) -> list:
        return list(self.md.disasm(self.image[addr - IMAGE_BASE:addr - IMAGE_BASE + size], addr))

    def text(self, addr: int) -> bytes:
        return self.image[addr - IMAGE_BASE:].split(b"\0", 1)[0]

    # Each predicate and the values it compares the dword at [ecx+0x14] with (0x1018ddd0: 6-A, 8 among them).
    PREDICATES = {0x1018EB50: {1}, 0x1018EB40: {2}, 0x1018DE90: {3, 5}, 0x1018DDD0: {6, 7, 8, 9, 10}, 0x1018F0B0: {8},
                  0x1018ECD0: {12}, 0x1018DB90: {13}}

    def test_the_predicates(self) -> None:
        for predicate, values in self.PREDICATES.items():
            body = []
            for ins in self.code(predicate, 0x40):
                if ins.mnemonic == "int3":
                    break
                body.append(ins)
            self.assertEqual(len([ins for ins in body if "dword ptr [ecx + 0x14]" in ins.op_str]), 1, f"{predicate:08x} reads it once")
            self.assertEqual({int(ins.op_str.split(", ")[1], 16) for ins in body if ins.mnemonic == "cmp"}, values, f"{predicate:08x}")
        for value, (_, predicate, _) in battle_ticks.PHASES.items():
            self.assertIn(value, self.PREDICATES[predicate], f"{value} is a value of {predicate:08x}")

    def test_the_notifier_calls_each_predicate_before_pushing_its_name(self) -> None:
        """In 0x10222380 the name a value gets is pushed after its predicate's call, before the next call."""
        insns = self.code(0x10222380, 0x10222535 - 0x10222380)
        named: dict[int, set[int]] = {}
        for i, ins in enumerate(insns):
            if ins.mnemonic == "call" and int(ins.op_str, 16) in self.PREDICATES:
                after = []
                for nxt in insns[i + 1:]:
                    if nxt.mnemonic == "call":
                        break
                    after.append(nxt)
                named.setdefault(int(ins.op_str, 16), set()).update(int(n.op_str, 16) for n in after if n.mnemonic == "push")
        db90 = next(i for i, ins in enumerate(insns) if ins.mnemonic == "call" and ins.op_str == "0x1018db90")
        self.assertEqual((insns[db90 + 2].mnemonic, insns[db90 + 2].op_str), ("jne", "0x10222516"), "13 jumps to the Complete push")
        named[0x1018DB90] = {int(next(ins for ins in insns if ins.address == 0x10222516).op_str, 16)}
        for value, (name, predicate, string) in battle_ticks.PHASES.items():
            self.assertEqual(self.text(string), name.encode(), f"{string:08x}")
            self.assertIn(string, named[predicate], f"{value:X}: {name} after {predicate:08x}")

    def test_the_setter_logs_the_value_it_stores(self) -> None:
        insns = {ins.address: ins for ins in self.code(0x101ACCE0, 0x5A)}
        self.assertEqual(insns[0x101ACCE9].op_str, "dword ptr [ecx + 0x14], esi")
        self.assertEqual((insns[0x101ACD25].mnemonic, insns[0x101ACD25].op_str), ("push", "esi"))
        self.assertEqual(insns[0x101ACD26].op_str, "0x1174f8d0")
        self.assertEqual(self.text(0x1174F8D0), PHASE.encode())
        self.assertEqual(insns[0x101ACD1C].op_str, "0x1e03", "LINE 7683 of the logs")
        self.assertEqual(insns[0x101ACD2B].op_str, "ecx, 0x11f843f4")
        self.assertEqual(insns[0x101ACD30].op_str, "0x10c87f30")
        self.assertEqual(struct.unpack_from("<I", self.image, 0x101ACD27 - IMAGE_BASE)[0], 0x1174F8D0)


if __name__ == "__main__":
    unittest.main()
