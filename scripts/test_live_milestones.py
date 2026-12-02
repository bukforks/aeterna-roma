#!/usr/bin/env python3
"""The live-run milestone ladder (scripts/lift/milestones.py) and its README row.

Needs neither the game nor a compiler: the committed ladder must be well formed, a ladder (no rung held above
one that is not), and the README must hold exactly the row the ladder gives. The rules and the Direct3D comparison
are run on a small log and small records written to a temporary folder, and so is a rewrite of the ladder (refused
when it would lose a rung; the log it is made from kept in an archive folder). The battle check is run on records in
the form battle_ticks.py compare --record writes, and on one it writes from two small tick-log folders
(test_battle_ticks.py).
"""
from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
sys.path.insert(1, str(ROOT / "scripts"))  # test_battle_ticks's tick-folder stand-ins
import battle_ticks  # noqa: E402
import compare_rungs  # noqa: E402
import live_probes  # noqa: E402
import milestones  # noqa: E402
import provenance  # noqa: E402

# A run log that shows every rung with a rule. The runner's lines are cut short; the game's lines (VFS, the first-frame
# banner, whose text begins with newlines, and a checksum heading) are copied from a real generated/lifted/live/last_run.txt.
LOG = ("REACHED: DLL entry returned 1 for DLL_PROCESS_ATTACH (x)\nlauncher: blocks 1\n"
       "imports called: CreateWindowExW=1 IDXGIFactory1#12=16 ID3D11Device#10=16 IDXGISwapChain#8=232\n"
       "guest: PRE_DB_APP_INIT: Done Finished VFS load_release (32006ms delta, 32041ms total, 0MB allocated total, 0 bytes delta allocated, "
       "total UniStrings:0)\n"
       "guest: \n\n*******************************************\n***  TIME TO FIRST FRAME: 161seconds\n"
       "*******************************************\n\n\nguest: - BMD checksum -----------------------------------\n")
# The runner's lines for the first hit of the two battle probes (port/lifted_live/probes.tsv), in live_main.c's form.
CONFLICT = "REACHED: guest address 1018583f, first at 812.470 s, thread 10244 (main)\n"
DEPLOYMENT = "REACHED: guest address 101857d0, first at 790.015 s, thread 10244 (main)\n"

# Record lines copied from real records in generated/lifted/d3d_watch/ (scripts/lift/watch_d3d.py's): lifted_partial.txt of a
# lifted run (lifted_menu.txt has the same lines but for PRESENT), PRESENT_COUNT and the two Buffer lines from test_1.txt and
# test_2.txt of a test program. Only the lines are real: the records the tests write are short arrangements of them.
FACTORY = "1 create Factory(pIDXGIFactory=* Mode=1 BlockedAdapters=0 PnPID= DriverVersion= EffectsPreference=h)"
ADAPTER_DESC = "1 IDXGIAdapter::GetDesc(pDesc=304 bytes) = 0"
DEVICE = ("1 create Device(pID3D11Device=* pIDXGIDevice=* pIDXGIAdapter=* CreationFlags=1 FeatureLevel=49408 FeatureSupport=15 hKMAdapter=h "
          "hUMAdapter=* UMAdapterVersion=h hKMDevice=h hUMDevice=* UMDeviceVersion=h UMDeviceFlags=16)")
CONTEXT = "1 create Context(pID3D11Device=* pID3D11DeviceContext=* ContextType=0 ContextFlags=0)"
ASSOCIATION = "1 IDXGIFactory::MakeWindowAssociation(hWnd=h Flags=6) = 0"
FULLSCREEN = "1 IDXGISwapChain::SetFullscreenState(bFullscreen=1 pTarget=*) = 887a0022"
PRESENT = "1 IDXGISwapChain::Present(SyncInterval=0 dwFlags=0) = 0"
PRESENT_COUNT = "1 IDXGISwapChain::GetLastPresentCount(pLastPresentCount=*) = 0"
BUFFER_2, BUFFER_3 = (
    f"{thread} create Buffer(pID3D11Resource=* pIDXGISurface=* pID3D11Device=* Dimension=1 Usage=0 Width=64 Height=1 Depth=1 MipLevels=1 "
    "ArraySize=1 Format=0 SampleCount=1 SampleQuality=0 BindFlags=1 CPUAccessFlags=0 MiscFlags=0 StructureByteStride=0 hKMResource=0x0 "
    "hUMResource=* UMResourceMiscFlags=0)" for thread in "23")
ADAPTER = "1 create Adapter(pIDXGIAdapter=* pIDXGIFactory=* KMTAdapterHandle=h ThunkDLLHandle=* SharedResources=true)"
TO_DEVICE = [FACTORY, ADAPTER, DEVICE, CONTEXT]
D3D_RUNGS = ("adapters", "device", "present")
# Lines of the gfx.log.txt the pinned 2023 build wrote in a -sptest run on 2026-11-30 (scripts/lift/run_original.py).
GFX = ['device_description = "NVIDIA GeForce RTX 4090"', "vendor_id = 0x10de", "final_quality = 0", "sixty_four_bit_OS = tRUE"]


KNOWN = battle_ticks.KNOWN_REPLAYS["9371485c6b4c1aca53802f814e739f13c2e332f1d2243f141cac8b7670b4eff8"]


def battle_record(live: Path, original: dict | None = None, lifted: dict | None = None, ticks: dict | None = None,
                  conditions: dict | None = None) -> dict:
    """port/lifted_live/verify_battle.json as battle_ticks.py compare --record writes it, for the Pydna replay played 388
    ticks by the pinned original and by live's build, with every tick identical (the counts of identical ticks with entries
    and of entries are those of the salvaged lifted replay logs); the arguments change parts of it."""
    switches = battle_ticks.switches(388, replay=True)
    said = {"replay": "9371485c6b4c1aca53802f814e739f13c2e332f1d2243f141cac8b7670b4eff8", "switches": switches, "packs": "68" * 32,
            "preferences_at_start": "none"}

    def side(role: str, image: dict, dll: str) -> dict:
        return {"dir": f"{role}/ticks", "ticks": 388, "first": 0, "last": 387, "desync": False, "unvouched": None, "conditions": said,
                "provenance": {"role": role, "processes": [{"pid": 1, "image": image, "dll": {"sha256": dll}}], "records_vouched": 388}}
    record = {"sides": {"original": side("original", {"path": r"X:\decompilation\Total War Rome II\Rome2.exe", "sha256": provenance.PINNED_EXE_SHA256},
                                         provenance.PINNED_DLL_SHA256),
                        "lifted": side("lifted", {"path": str(live / "live.exe"), "sha256": provenance.sha256(live / "live.exe")},
                                       provenance.sha256(live / "lifted.dll"))},
              "replay": {"sha256": said["replay"], "known_as": KNOWN},
              "conditions": {"same": True, "different": [], "not_recorded": [], "other_differences": []},
              "ticks": {"a": 388, "b": 388, "both": 388, "identical": 388, "identical_with_entries": 117, "entries": 5738, "one_side_only": [],
                        "differing": 0, "tick0": "identical", "first_difference": None,
                        "conflict": {"tick": 276, "value": "7", "identical_through": True}}}
    for key, change in (("original", original), ("lifted", lifted)):
        record["sides"][key].update(change or {})
    record["ticks"].update(ticks or {})
    record["conditions"].update(conditions or {})
    return record


def vouched(records: Path, live: Path, original: dict | None = None, launch: dict | None = None) -> None:
    """Provenances that vouch for every record now in the folder: the original's as of the pinned 2023 build (or the
    image `original` names, and the launch run_original.py writes into them when given), the lifted run's as of live's
    live.exe and lifted.dll."""
    pinned = {"path": r"X:\decompilation\Total War Rome II\Rome2.exe", "sha256": provenance.PINNED_EXE_SHA256}
    for role, image, dll in (("original", original or pinned, provenance.PINNED_DLL_SHA256),
                             ("lifted", {"path": str(live / "live.exe"), "sha256": provenance.sha256(live / "live.exe")},
                              provenance.sha256(live / "lifted.dll"))):
        process = {"pid": 1, "image": image, "dll": {"sha256": dll}, "layer": ""}
        extra = {provenance.LAUNCH: launch} if launch is not None and role == "original" else {}
        for kinds in (["d3d", "files"], ["windows", "log"], ["mods.log", "gfx.log"]):
            provenance.write(records, role, provenance.SIDECARS[kinds[0]], [process], kinds, stamp="test", **extra)


class LadderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ladder = json.loads(milestones.LADDER.read_text(encoding="utf-8"))

    def test_rungs_are_the_declared_ones(self) -> None:
        self.assertEqual([(r["id"], r["title"]) for r in self.ladder["rungs"]], [(r[0], r[1]) for r in milestones.RUNGS])

    def test_it_is_a_ladder(self) -> None:
        reached = [r["reached"] for r in self.ladder["rungs"]]
        self.assertEqual(reached, sorted(reached, reverse=True), "a rung is reached above one that is not")
        for r in self.ladder["rungs"]:
            self.assertEqual(r["reached"], r["reached"] and r["evidence"] is not None, r["id"])
            self.assertFalse(r["compared"] and not r["reached"], r["id"])

    def test_a_rung_without_a_rule_is_not_reached(self) -> None:
        for (key, _, _, rule, _), r in zip(milestones.RUNGS, self.ladder["rungs"]):
            if rule is None:
                self.assertFalse(r["reached"] or r["compared"], key)

    def test_a_rung_compared_by_records_has_its_evidence(self) -> None:
        """A rung the committed ladder has compared by watched records has its entry in port/lifted_live/verify_rungs.json."""
        evidence = json.loads(milestones.VERIFY_RUNGS.read_text(encoding="utf-8")) if milestones.VERIFY_RUNGS.exists() else None
        self.assertEqual(milestones.missing_evidence(self.ladder, evidence), [])

    def test_the_committed_evidence_has_its_schemas_form(self) -> None:
        """port/lifted_live/verify_rungs.json, when there is one, has the keys, rung names, hashes and pinned original
        verify_rungs.schema.json gives."""
        if not milestones.VERIFY_RUNGS.exists():
            self.skipTest("no verify_rungs.json")
        schema = json.loads((milestones.VERIFY_RUNGS.parent / "verify_rungs.schema.json").read_text(encoding="utf-8"))
        evidence = json.loads(milestones.VERIFY_RUNGS.read_text(encoding="utf-8"))
        self.assertLessEqual(set(schema["required"]), set(evidence))
        self.assertLessEqual(set(evidence), set(schema["properties"]))
        self.assertLessEqual(set(evidence["rungs"]), set(schema["properties"]["rungs"]["propertyNames"]["enum"]))
        for entry in [*evidence["rungs"].values(), *evidence.get("conditions", {}).values()]:
            self.assertEqual(set(entry), {"compared", "comparison", "records"})
            for sha in entry["records"].values():
                self.assertRegex(sha, "^[0-9a-f]{64}$")
        if evidence["original"] is not None:
            for key, rule in schema["properties"]["original"]["properties"].items():
                self.assertEqual(evidence["original"][key], rule["const"], key)

    def test_readme_row(self) -> None:
        found = milestones.ROW.search(milestones.README.read_text(encoding="utf-8"))
        self.assertIsNotNone(found, "README.md has no 'Live x64 run milestones' row")
        self.assertEqual(found.group(0), milestones.row(self.ladder))

    def test_rules(self) -> None:
        log = ("REACHED: DLL entry returned 1 for DLL_PROCESS_ATTACH (x)\nlauncher: blocks 1\n"
               "imports called: CreateWindowExW=1 IDXGIFactory1#12=2 ID3D11Device#3=0\nSTOP: here\n")
        calls = {"CreateWindowExW": 1, "IDXGIFactory1#12": 2, "ID3D11Device#3": 0}
        got = {key: rule(log, calls) for key, _, _, rule, _ in milestones.RUNGS if rule}
        self.assertTrue(got["dll_init"] and got["entry_point"] and got["adapters"] and got["window"])
        self.assertIsNone(got["vfs"])
        self.assertIsNone(got["device"], "a slot counted 0 times is not a call")
        self.assertIsNone(got["present"])
        self.assertIsNone(got["menu"])
        self.assertIsNone(got["battle"])

    def test_the_battle_probe_is_built_by_default(self) -> None:
        self.assertIn(milestones.BATTLE_CONFLICT, live_probes.load_defaults())

    def test_the_ladder_run_ends_at_the_battle_probe(self) -> None:
        """gate.py's run: the recorded click, then the loading screen's bar at the same place until it is dismissed, a
        stop 10 s after the battle rung's probe, a wall-clock limit, no budget."""
        args = list(milestones.LADDER_RUN_ARGS)
        self.assertEqual(args[args.index("--stop-after") + 1], f"{milestones.BATTLE_CONFLICT:08x}+10")
        events = args[args.index("--input") + 1].split(";")
        self.assertEqual(events[:3], ["on:TIME TO FIRST FRAME", "250:click:1920,2118@3840x2160", "300:click:1920,2118@3840x2160"])
        self.assertEqual((len(events), events[-1]), (27, "1500:click:1920,2118@3840x2160"))
        self.assertLessEqual(4 * (len(events) - 1), 256)  # a click is 4 events; live_input.c holds INP_EVENTS (256)
        self.assertEqual(args[args.index("--max-insns") + 1], "0")
        self.assertGreater(int(args[args.index("--max-seconds") + 1]), 360)  # the recorded probe came at 359.8 s


class DefaultRecordsTests(unittest.TestCase):
    """The watched records a ladder is compared by when no folder is named: the checkout's generated/lifted/d3d_watch
    when it holds a record of the original game, else the canonical folder every checkout reads (run_original.STATE),
    so a lane or the integration checkout finds the original's records without a copy."""

    def test_the_canonical_folder_is_run_original_s(self) -> None:
        import run_original
        self.assertEqual(milestones.CANONICAL_RECORDS, run_original.STATE)
        self.assertEqual(milestones.CANONICAL_RECORDS, Path(r"X:\Sandbox\aeterna-k\records"))

    def test_the_checkout_s_folder_only_with_a_record_of_the_original(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        here = root / "generated" / "lifted" / "d3d_watch"
        self.assertEqual(milestones.default_records(root), milestones.CANONICAL_RECORDS)  # no folder
        here.mkdir(parents=True)
        for name in ("lifted.txt", "lifted_log.txt", "original_20261128_230604.etl", "monitor.log"):  # the main checkout's kind
            (here / name).write_text("x", encoding="utf-8")
        self.assertEqual(milestones.default_records(root), milestones.CANONICAL_RECORDS)
        for name in provenance.RECORD.values():
            record = here / name.format(role="original")
            record.write_text("x", encoding="utf-8")
            self.assertEqual(milestones.default_records(root), here, record.name)
            record.unlink()

    def test_build_and_main_use_it_when_no_folder_is_named(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        live = root / "generated" / "lifted" / "live"
        live.mkdir(parents=True)
        (live / "last_run.txt").write_text(LOG, encoding="utf-8", newline="\n")
        asked = []

        def default_records(where: Path) -> Path:
            asked.append(where)
            return root
        with mock.patch.object(milestones, "default_records", default_records):
            vfs = {r["id"]: r for r in milestones.build(root)["rungs"]}["vfs"]
        self.assertEqual(asked, [root])
        self.assertIn("original_mods.log.txt", vfs["comparison"])  # looked for in the folder default_records gave


class BuildTests(unittest.TestCase):
    """The ladder milestones.build gives for a run log and two watched records."""

    def ladder(self, log: str = LOG, original: list[str] | None = None, lifted: list[str] | None = None, image: dict | None = None,
               battle=None, launch: dict | None = None, **others: list[str]) -> dict[str, dict]:
        """others: more records of the folder, by name (original_log for original_log.txt); both sides' gfx.log.txt are
        GFX unless others names them. image: the original's image as its provenance names it (default the pinned one).
        battle: a function of the live folder giving port/lifted_live/verify_battle.json's content. launch: the launch
        block run_original.py writes into the original's provenances (none by default)."""
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        live = root / "generated" / "lifted" / "live"
        live.mkdir(parents=True)
        (live / "last_run.txt").write_text(log, encoding="utf-8", newline="\n")
        (live / "live.exe").write_bytes(b"a live.exe")
        (live / "lifted.dll").write_bytes(b"a lifted.dll")
        if battle is not None:
            (root / milestones.BATTLE_RECORD).parent.mkdir(parents=True)
            (root / milestones.BATTLE_RECORD).write_text(json.dumps(battle(live)), encoding="utf-8")
        others = {"original_gfx.log": GFX, "lifted_gfx.log": GFX, **others}
        for name, lines in (("original", original), ("lifted", lifted), *others.items()):
            if lines is not None:
                (root / f"{name}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        vouched(root, live, image, launch)
        return {r["id"]: r for r in milestones.build(root, root)["rungs"]}

    def test_menu_rule(self) -> None:
        rungs = self.ladder()
        self.assertTrue(rungs["menu"]["reached"])
        self.assertEqual(rungs["menu"]["evidence"], "***  TIME TO FIRST FRAME: 161seconds")
        self.assertFalse(rungs["menu"]["compared"])
        self.assertFalse(rungs["battle"]["reached"], "the checksum lines of a battle being loaded are not a battle running")
        self.assertFalse(self.ladder(LOG.replace(" IDXGISwapChain#8=232", ""))["menu"]["reached"], "the banner above a rung not reached")
        self.assertFalse(self.ladder(LOG.replace("***  TIME TO FIRST FRAME: 161seconds\n", ""))["menu"]["reached"])
        for joined in (LOG.replace("\n***  TIME", "***  TIME"), LOG.replace("161seconds\n", "161seconds")):  # to the asterisks above, or below
            self.assertFalse(self.ladder(joined)["menu"]["reached"], "the banner's text inside a longer line")

    def test_battle_rule(self) -> None:
        rungs = self.ladder(DEPLOYMENT + LOG + CONFLICT + "probe hits:                   1018583f=1 101857d0=1\n")
        self.assertTrue(rungs["battle"]["reached"])
        self.assertEqual(rungs["battle"]["evidence"], CONFLICT.strip())
        self.assertFalse(rungs["battle"]["compared"])
        self.assertFalse(self.ladder(LOG + DEPLOYMENT)["battle"]["reached"], "deployment is not the conflict phase")
        self.assertFalse(self.ladder(LOG + "probe hits:                   1018583f=0 101857d0=1\n")["battle"]["reached"])
        self.assertFalse(self.ladder(LOG + "guest: " + CONFLICT)["battle"]["reached"], "the runner's line inside a longer one")
        self.assertFalse(self.ladder(LOG.replace(" IDXGISwapChain#8=232", "") + CONFLICT)["battle"]["reached"],
                         "the probe above a rung not reached")

    def test_records_that_differ_after_the_marker(self) -> None:
        rungs = self.ladder(original=TO_DEVICE + [ASSOCIATION, PRESENT, PRESENT_COUNT, PRESENT],
                            lifted=TO_DEVICE + [ASSOCIATION, PRESENT, FULLSCREEN, PRESENT])  # a part ends at the first marker line
        self.assertEqual([rungs[key]["compared"] for key in D3D_RUNGS], [True, True, True])
        self.assertIn("before the first \"create Device(\" line: 2 lines of the lifted run against the original's 2", rungs["adapters"]["comparison"])
        self.assertIn("through the first \"create Device(\" line: 3 lines", rungs["device"]["comparison"])
        self.assertIn("through the first \"IDXGISwapChain::Present(\" line: 6 lines", rungs["present"]["comparison"])
        self.assertEqual(rungs["window"]["comparison"], "not compared: no record of the windows of the original game (original_windows.txt) or of "
                                                        "the lifted run (lifted_windows.txt); to record one: python scripts/lift/watch_rungs.py watch --windows")
        self.assertEqual(rungs["entry_point"]["comparison"], "not compared: no result of compare_orig.py --entry (port/lifted_live/verify_entry.json)")
        self.assertTrue(rungs["vfs"]["comparison"].startswith("not compared: no copy of the mods.log.txt of the original game"))
        self.assertTrue(rungs["menu"]["comparison"].startswith("not compared: no record of the original game's log (original_log.txt)"))

    def test_the_adapter_and_device_rungs_need_the_same_gfx_log(self) -> None:
        records = {"original": TO_DEVICE + [PRESENT], "lifted": TO_DEVICE + [PRESENT]}
        rungs = self.ladder(**records)
        self.assertIn("; the game's gfx.log.txt: 4 lines of the lifted run against the original's 4, the same", rungs["device"]["comparison"])
        self.assertEqual([rungs[key]["compared"] for key in D3D_RUNGS], [True, True, True])
        rungs = self.ladder(**records, **{"lifted_gfx.log": [GFX[0], "vendor_id = 0x1002", *GFX[2:]]})
        self.assertEqual([rungs[key]["compared"] for key in D3D_RUNGS], [False, False, True], "the present rung does not read it")
        self.assertTrue(rungs["adapters"]["comparison"].endswith("the same for 1, then original: vendor_id = 0x10de | lifted: vendor_id = 0x1002"))
        rungs = self.ladder(**records, **{"lifted_gfx.log": None})
        self.assertFalse(rungs["device"]["compared"])
        self.assertIn("not compared: no copy of the gfx.log.txt of the lifted run (lifted_gfx.log.txt)", rungs["device"]["comparison"])

    def test_only_the_pinned_original_is_compared(self) -> None:
        records = {"original": TO_DEVICE + [PRESENT], "lifted": TO_DEVICE + [PRESENT]}
        steam = {"path": r"C:\Program Files (x86)\Steam\steamapps\common\Total War Rome II\Rome2.exe", "sha256": provenance.PINNED_EXE_SHA256}
        for image, why in ((steam, "the Steam install, not the pinned 2023 build"), ({"path": "Rome2.exe", "sha256": "0" * 64}, "not the pinned 2023 build")):
            rungs = self.ladder(**records, image=image)
            for key in D3D_RUNGS:
                self.assertFalse(rungs[key]["compared"], key)
                self.assertTrue(rungs[key]["comparison"].startswith("not compared: the original record is of "), rungs[key]["comparison"])
                self.assertTrue(rungs[key]["comparison"].endswith(why), rungs[key]["comparison"])

    def test_only_a_launch_to_the_menu_is_compared(self) -> None:
        """An original record whose provenance says it is of a battle or replay launch is never the reference of the
        Direct3D rungs, however alike the records are."""
        records = {"original": TO_DEVICE + [PRESENT], "lifted": TO_DEVICE + [PRESENT]}
        battle = {"by": "scripts/lift/run_original.py", "run": "20261201_100000", "mode": "battle", "arguments": ["-sptest"],
                  "switches": ["constant_random_seed true;", "DUMP_TICKLOGS 200;"], "replay_sha256": None}
        rungs = self.ladder(**records, launch=battle)
        for key in D3D_RUNGS:
            self.assertFalse(rungs[key]["compared"], key)
            self.assertEqual(rungs[key]["comparison"], "not compared: original_provenance.json says the original record is of a battle launch "
                                                       "(run 20261201_100000; arguments -sptest; switches constant_random_seed true;; DUMP_TICKLOGS 200;), "
                                                       "not of a launch to the main menu, which the rungs compare")
        rungs = self.ladder(**records, launch={**battle, "mode": "menu", "switches": []})
        self.assertEqual([rungs[key]["compared"] for key in D3D_RUNGS], [True, True, True])

    def test_records_that_differ_before_the_marker(self) -> None:
        rungs = self.ladder(original=TO_DEVICE + [ASSOCIATION, PRESENT], lifted=TO_DEVICE + [FULLSCREEN, FULLSCREEN, PRESENT])
        self.assertEqual([rungs[key]["compared"] for key in D3D_RUNGS], [True, True, False])
        text = rungs["present"]["comparison"]
        self.assertIn("7 lines of the lifted run against the original's 6, threads that differ: 1; thread 1 is the same for 4 calls, "
                      f"then original: {ASSOCIATION[2:]} | lifted: {FULLSCREEN[2:]}", text)
        self.assertNotIn("\n", text)

    def test_threads_are_compared_each_on_its_own(self) -> None:
        rungs = self.ladder(original=[FACTORY, BUFFER_2, BUFFER_3, DEVICE], lifted=[FACTORY, BUFFER_3, BUFFER_2, DEVICE])
        self.assertTrue(rungs["device"]["compared"], rungs["device"]["comparison"])
        rungs = self.ladder(original=[FACTORY, BUFFER_2, BUFFER_3, DEVICE], lifted=[FACTORY, BUFFER_3, DEVICE, BUFFER_2])
        self.assertFalse(rungs["device"]["compared"])
        self.assertIn(f"thread 2 is the same for 0 calls, then original: {BUFFER_2[2:]} | lifted: (no more calls)", rungs["device"]["comparison"])

    def test_a_thread_is_compared_call_by_call(self) -> None:
        for original, lifted, differs in (
                ([FACTORY, ADAPTER_DESC, DEVICE], [ADAPTER_DESC, FACTORY, DEVICE],  # the same calls in another order
                 f"thread 1 is the same for 0 calls, then original: {FACTORY[2:]} | lifted: {ADAPTER_DESC[2:]}"),
                ([FACTORY, DEVICE], [FACTORY, BUFFER_2, DEVICE],  # a thread only the lifted run has
                 f"thread 2 is the same for 0 calls, then original: (no more calls) | lifted: {BUFFER_2[2:]}"),
                ([FACTORY, BUFFER_2, BUFFER_2, DEVICE], [FACTORY, BUFFER_2, DEVICE],  # a call the lifted run does not make
                 f"thread 2 is the same for 1 calls, then original: {BUFFER_2[2:]} | lifted: (no more calls)")):
            rungs = self.ladder(original=original, lifted=lifted)
            self.assertFalse(rungs["adapters"]["compared"] or rungs["device"]["compared"], differs)
            self.assertIn(differs, rungs["device"]["comparison"])

    def test_no_adapter_before_the_device_is_not_the_enumeration(self) -> None:
        late = [FACTORY, ADAPTER_DESC, DEVICE, CONTEXT]  # as a trace begun after the adapters were made
        for records, blind in (({"original": [DEVICE, CONTEXT], "lifted": [DEVICE, CONTEXT]}, "the original game (original.txt) or of the lifted run (lifted.txt)"),
                               ({"original": late, "lifted": late}, "the original game (original.txt) or of the lifted run (lifted.txt)"),
                               ({"original": TO_DEVICE, "lifted": late}, "the lifted run (lifted.txt)")):
            rungs = self.ladder(**records)
            self.assertFalse(rungs["adapters"]["compared"], blind)
            self.assertEqual(rungs["adapters"]["comparison"],
                             f"not compared: no \"create Adapter(\" line before the first \"create Device(\" line in the watched record of {blind}")
        rungs = self.ladder(original=[DEVICE, CONTEXT], lifted=[DEVICE, CONTEXT])
        self.assertTrue(rungs["device"]["compared"])
        self.assertIn("1 lines of the lifted run against the original's 1, every thread's the same", rungs["device"]["comparison"])

    def test_a_missing_record(self) -> None:
        for records, missing in (({"original": TO_DEVICE + [PRESENT]}, "the lifted run (lifted.txt)"),
                                 ({"lifted": TO_DEVICE + [PRESENT]}, "the original game (original.txt)"),
                                 ({}, "the original game (original.txt) or of the lifted run (lifted.txt)")):
            rungs = self.ladder(**records)
            for key in D3D_RUNGS:
                self.assertFalse(rungs[key]["compared"], key)
                self.assertEqual(rungs[key]["comparison"],
                                 f"not compared: no watched record of {missing}; to record one: python scripts/lift/watch_game.py")

    def test_a_missing_marker(self) -> None:
        rungs = self.ladder(original=TO_DEVICE + [PRESENT], lifted=TO_DEVICE + [PRESENT_COUNT])
        self.assertEqual([rungs[key]["compared"] for key in D3D_RUNGS], [True, True, False])
        self.assertEqual(rungs["present"]["comparison"],
                         "not compared: no \"IDXGISwapChain::Present(\" line in the watched record of the lifted run (lifted.txt)")
        rungs = self.ladder(original=[FACTORY, ADAPTER_DESC], lifted=TO_DEVICE)
        self.assertFalse(rungs["adapters"]["compared"] or rungs["device"]["compared"])
        self.assertEqual(rungs["adapters"]["comparison"],
                         "not compared: no \"create Device(\" line in the watched record of the original game (original.txt)")

    def test_the_menu_is_compared_by_the_game_s_log(self) -> None:
        # an "original" log made from the lifted run's own messages, so the two are alike; then one with a changed line
        messages = [compare_rungs.escape(m) for m in compare_rungs.guest_messages(LOG)]
        rungs = self.ladder(original_log=messages)
        self.assertTrue(rungs["menu"]["compared"], rungs["menu"]["comparison"])
        self.assertEqual(rungs["menu"]["comparison"], "the game's log through the first \"***  TIME TO FIRST FRAME:\" line: 3 lines of the lifted run "
                                                      "against the original's 3, the same")
        rungs = self.ladder(original_log=[m.replace("VFS load_release", "VFS load_debug") for m in messages])
        self.assertFalse(rungs["menu"]["compared"])
        self.assertFalse(self.ladder(LOG.replace(" IDXGISwapChain#8=232", ""), original_log=messages)["menu"]["compared"],
                         "the same log, but the run does not reach the rung")

    def test_entry_point_is_compared_from_inside(self) -> None:
        # The fields entry_check reads, as compare_orig.py --entry wrote them for a real run (the stop: the game's main function).
        result = {"calls": {"original_calls": 61263, "lifted_calls": 61263, "identical": True, "first_difference": None},
                  "memory": {"dwords": 2098567, "different": 0}, "engine_heap": {"dwords": 966656, "different": 0},
                  "stop": {"address": "100ed3c0", "reached": {"original": True, "lifted": True},
                           "called_from": {"original": "100edf2d", "lifted": "100edf2d"}},
                  "profile_files": {"same": True}}
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "port" / "lifted_live").mkdir(parents=True)

        def check(**changed: dict) -> tuple[bool, str]:
            (root / "port" / "lifted_live" / "verify_entry.json").write_text(json.dumps({**result, **changed}), encoding="utf-8")
            return milestones.entry_check(root)
        self.assertEqual(check(), (True, "compare_orig.py --entry, to 0x100ed3c0 (called from 0x100edf2d) on both sides: 61,263 import calls "
                                         "against the original's 61,263, identical; 0 of 2,098,567 dwords of the writable sections and 0 of "
                                         "966,656 of the VirtualAlloc regions differ unexplained; files written to the profile folder the same"))
        self.assertFalse(check(memory={"dwords": 2098567, "different": 1})[0])
        self.assertFalse(check(engine_heap={"dwords": 966656, "different": 1})[0])
        self.assertFalse(check(profile_files={"same": False})[0])
        self.assertFalse(check(calls={**result["calls"], "identical": False})[0])
        ok, text = check(stop={"address": "100ed3c0", "reached": {"original": True, "lifted": False},
                               "called_from": {"original": "100edf2d", "lifted": None}})
        self.assertFalse(ok)
        self.assertIn("to 0x100ed3c0 (original: 100edf2d, lifted: not reached):", text)
        fresh = root / "verify_entry_fresh.json"  # gate.py reads the result compare_orig.py --entry has just written
        fresh.write_text(json.dumps(result), encoding="utf-8")
        self.assertTrue(milestones.entry_check(root, fresh)[0])
        (root / "generated" / "lifted" / "live").mkdir(parents=True)
        (root / "generated" / "lifted" / "live" / "last_run.txt").write_text(LOG, encoding="utf-8", newline="\n")
        self.assertFalse(milestones.build(root, root)["rungs"][1]["compared"])  # the committed one: lifted not reached
        self.assertTrue(milestones.build(root, root, entry=fresh)["rungs"][1]["compared"])

    def test_the_start_up_comparison_read_can_be_another(self) -> None:
        """gate.py reads the result compare_orig.py has just written (generated/lifted/live/verify_init.json), the
        ladder the committed one (port/lifted_live/verify_init.json, compare_orig.py --record)."""
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "generated" / "lifted" / "live").mkdir(parents=True)
        (root / "generated" / "lifted" / "live" / "last_run.txt").write_text(LOG, encoding="utf-8", newline="\n")
        fresh = root / "generated" / "lifted" / "live" / "verify_init.json"
        fresh.write_text(json.dumps({"calls": {"identical": True, "lifted_calls": 5, "original_calls": 5},
                                     "entry_result": {"original": 1, "lifted": 1}, "memory": {"different": 0, "dwords": 9}}), encoding="utf-8")
        self.assertFalse(milestones.build(root, root)["rungs"][0]["compared"])  # no committed result in root
        rung = milestones.build(root, root, startup=fresh)["rungs"][0]
        self.assertTrue(rung["compared"])
        self.assertEqual(rung["comparison"], "compare_orig.py: 5 import calls against the original's 5, identical; DLL entry result 1 "
                                             "against 1; 0 of 9 dwords of the writable sections differ unexplained")

    def test_the_battle_rung_without_a_record_of_both_sides(self) -> None:
        rungs = self.ladder(LOG + CONFLICT)
        self.assertTrue(rungs["battle"]["reached"])
        self.assertFalse(rungs["battle"]["compared"])
        self.assertEqual(rungs["battle"]["comparison"], "not compared: no record of one replay played by both the original game and the lifted "
                                                        "build (port/lifted_live/verify_battle.json: python scripts/lift/battle_ticks.py "
                                                        "compare <original ticks> <lifted ticks> --record)")

    def test_the_battle_rung_compared_by_a_replay_s_ticks(self) -> None:
        rungs = self.ladder(LOG + CONFLICT, battle=battle_record)
        self.assertTrue(rungs["battle"]["compared"], rungs["battle"]["comparison"])
        self.assertEqual(rungs["battle"]["comparison"],
                         f"battle_ticks.py compare of {KNOWN}, SHA-256 9371485c6b4c1aca...: 388 ticks logged on both sides (original 388, "
                         "lifted 388), 388 identical (5,738 entries), tick 0 identical; the conflict phase (MANAGER::set_battle_phase 7) at "
                         "tick 276 on both; no replay desync")
        rungs = self.ladder(LOG, battle=battle_record)
        self.assertFalse(rungs["battle"]["compared"])
        self.assertTrue(rungs["battle"]["comparison"].endswith("no replay desync; not counted: the last run does not reach this rung"))

    def test_the_battle_rung_fails_on_a_difference(self) -> None:
        cases = (
            ({"ticks": {"identical": 300, "differing": 88, "first_difference": {
                "tick": 300, "entry": 4, "a_entry": "SQUAD::update\tC9EE5FFE\t0\t0\t838", "b_entry": "SQUAD::update\tC9EE5FFF\t0\t0\t838"}}},
             "FIRST DIFFERING TICK 300, entry 4: original SQUAD::update\tC9EE5FFE\t0\t0\t838 | lifted SQUAD::update\tC9EE5FFF\t0\t0\t838"),
            ({"original": {"desync": True}}, "the engine reported a replay desync (replay_desync.txt) on the original side"),
            ({"lifted": {"ticks": 200, "last": 199}}, "not every tick 0-387 (DUMP_TICKLOGS 388) logged on both sides"),
            ({"ticks": {"conflict": None}}, "no conflict phase (MANAGER::set_battle_phase 6-A) at the same tick on both sides"),
            ({"ticks": {"tick0": "different", "identical": 387, "first_difference": {"tick": 0, "entry": None}}}, "FIRST DIFFERING TICK 0"),
        )
        for changes, why in cases:
            rungs = self.ladder(LOG + CONFLICT, battle=lambda live, c=changes: battle_record(live, **c))
            self.assertFalse(rungs["battle"]["compared"], why)
            self.assertIn(why, rungs["battle"]["comparison"])

    def test_one_side_alone_or_two_lifted_runs_are_not_a_comparison(self) -> None:
        other = {"role": "lifted", "processes": [{"image": {"path": "live.exe", "sha256": "1" * 64}, "dll": {"sha256": "2" * 64}}]}
        for changes, why in (
                ({"original": {"provenance": None}}, "not compared: the original game's tick logs do not say which build wrote them"),
                ({"original": {"provenance": other}}, "not compared: the original game's tick logs are of a lifted run, not of the original"),
                ({"lifted": {"provenance": other}}, "not compared: the lifted tick logs are of live.exe (SHA-256 1111111111111111, DLL "
                                                    "2222222222222222), not this checkout's build"),
                ({"lifted": {"unvouched": "not compared: 3 tick logs in x are not as its ticks_provenance.json says (a, ...)"}},
                 "not compared: 3 tick logs in x"),
                ({"conditions": {"same": False, "different": ["replay: A 93 | B 00"], "not_recorded": []}},
                 "not compared: the two runs' conditions differ, so the comparison is void: replay: A 93 | B 00"),
                ({"conditions": {"same": False, "different": [], "not_recorded": ["preferences_at_start: not recorded for B"]}},
                 "not compared: the two runs' conditions are not all recorded: preferences_at_start: not recorded for B")):
            rungs = self.ladder(LOG + CONFLICT, battle=lambda live, c=changes: battle_record(live, **c))
            self.assertFalse(rungs["battle"]["compared"], why)
            self.assertTrue(rungs["battle"]["comparison"].startswith(why), rungs["battle"]["comparison"])

    def test_the_record_battle_ticks_writes(self) -> None:
        """battle_ticks.py compare --record on two tick folders, read by the battle check."""
        import test_battle_ticks as tb
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        live = root / "live"
        live.mkdir()
        (live / "live.exe").write_bytes(b"a live.exe")
        (live / "lifted.dll").write_bytes(b"a lifted.dll")
        sides = tb.Sides(root / "runs", n=12)
        sides.vouch("original", tb.PINNED, provenance.PINNED_DLL_SHA256)
        sides.vouch("lifted", {"path": str(live / "live.exe"), "sha256": provenance.sha256(live / "live.exe")}, provenance.sha256(live / "lifted.dll"))
        self.assertEqual(sides.compare(root / milestones.BATTLE_RECORD)[0], 0)
        passed, text = milestones.battle_check(root, live)
        self.assertTrue(passed, text)
        self.assertIn("12 ticks logged on both sides (original 12, lifted 12), 12 identical (11 entries), tick 0 identical; the conflict phase "
                      "(MANAGER::set_battle_phase 7) at tick 8 on both", text)
        self.assertIn("compare of a replay, SHA-256", text, "a replay the records do not name is not given a name")
        ours = [{"pid": 1, "image": {"path": str(live / "live.exe"), "sha256": provenance.sha256(live / "live.exe")},
                 "dll": {"sha256": provenance.sha256(live / "lifted.dll")}}]
        sides = tb.Sides(root / "lifted_twice", n=12)
        for folder in sides.dirs.values():  # two lifted runs, the first given as the original's
            battle_ticks.write_tick_provenance(folder, "lifted", ours, game_arguments=[], preferences_at_start="none")
        self.assertEqual(sides.compare(root / milestones.BATTLE_RECORD)[0], 0, "their ticks are the same")
        self.assertEqual(milestones.battle_check(root, live), (False, "not compared: the original game's tick logs are of a lifted run, not of the original"))
        battle_ticks.write_tick_provenance(sides.dirs["original"], "original", ours, game_arguments=[], preferences_at_start="none")
        sides.compare(root / milestones.BATTLE_RECORD)
        self.assertTrue(milestones.battle_check(root, live)[1].endswith("not the pinned 2023 build"), "a lifted run named the original")

    def test_a_rung_not_reached_is_not_compared(self) -> None:
        rungs = self.ladder(LOG.replace(" IDXGISwapChain#8=232", ""), original=TO_DEVICE + [PRESENT], lifted=TO_DEVICE + [PRESENT])
        self.assertEqual([rungs[key]["compared"] for key in D3D_RUNGS], [True, True, False])
        self.assertTrue(rungs["present"]["comparison"].endswith("every thread's the same; not counted: the last run does not reach this rung"))


class WriteTests(unittest.TestCase):
    """milestones.main writing the ladder, in a temporary checkout with its own ladder, README and archive folder: it
    writes nothing when a rung reached before would be lost, and keeps the log it writes a ladder from."""

    def setUp(self) -> None:
        # resolve(), as milestones.main resolves --root: GitHub's runners give TEMP as an 8.3 short path (RUNNER~1)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.live = self.root / "generated" / "lifted" / "live"
        self.live.mkdir(parents=True)
        self.archive = self.root / "runs"
        self.readme = self.root / "README.md"
        self.readme.write_text("| Status | x |\n| Lifted C differential tests | x |\n", encoding="utf-8", newline="\n")
        self.enterContext(mock.patch.object(milestones, "LADDER", self.root / "milestones.json"))
        self.enterContext(mock.patch.object(milestones, "README", self.readme))
        self.enterContext(mock.patch.object(milestones, "VERIFY_RUNGS", self.root / "verify_rungs.json"))

    def log(self, text: str) -> Path:
        path = self.live / "last_run.txt"
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def main(self, *extra: str) -> tuple[int, str]:
        said = io.StringIO()
        with contextlib.redirect_stderr(said), contextlib.redirect_stdout(io.StringIO()):
            code = milestones.main(["--root", str(self.root), "--records", str(self.root), "--archive", str(self.archive), *extra])
        return code, said.getvalue()

    def files(self) -> tuple[bytes, bytes]:
        return milestones.LADDER.read_bytes(), self.readme.read_bytes()

    def kept(self) -> list[Path]:
        return sorted(p for p in self.archive.iterdir() if p.is_dir()) if self.archive.exists() else []

    def test_a_ladder_that_loses_a_rung_is_not_written(self) -> None:
        self.log(LOG + CONFLICT)
        self.assertEqual(self.main(), (0, ""))
        written = self.files()
        self.assertTrue(json.loads(written[0])["rungs"][-1]["reached"])
        self.log(LOG)  # a menu run: no 1018583f line
        code, said = self.main()
        self.assertEqual(code, 1)
        self.assertIn("would lose: battle (reached before)", said)
        self.assertIn(str(self.live / "last_run.txt"), said)
        self.assertEqual(self.files(), written)
        self.assertEqual(len(self.kept()), 1, "nothing is kept for a ladder not written")
        self.assertEqual(self.main("--check")[0], 0)

    def test_allow_loss_writes_it(self) -> None:
        self.log(LOG + CONFLICT)
        self.main()
        self.log(LOG)
        for flag in ("--allow-loss", "--allow-regress"):
            self.assertEqual(self.main(flag)[0], 0)
            self.assertFalse(json.loads(milestones.LADDER.read_text(encoding="utf-8"))["rungs"][-1]["reached"])
            self.log(LOG + CONFLICT)
            self.main()
            self.log(LOG)

    def test_a_log_that_keeps_every_rung_is_written_and_kept(self) -> None:
        self.log(LOG)
        self.assertEqual(self.main()[0], 0)
        log = self.log(LOG + CONFLICT)
        (self.live / "live.exe").write_bytes(b"MZ live")
        self.assertEqual(self.main()[0], 0)
        self.assertEqual(self.main("--check")[0], 0)
        ladder = json.loads(milestones.LADDER.read_text(encoding="utf-8"))
        folder = self.archive / ladder["run"]["archive"]
        self.assertIn(folder, self.kept())
        unpacked = gzip.decompress((folder / "last_run.txt.gz").read_bytes())
        self.assertEqual(hashlib.sha256(unpacked).hexdigest(), ladder["run"]["log_sha256"])
        self.assertEqual(unpacked, log.read_bytes())
        self.assertIn("stopped_at", ladder["run"])  # gate.py reads it
        self.assertEqual(ladder["run"]["live_exe_sha256"], hashlib.sha256(b"MZ live").hexdigest())
        self.assertIsNone(ladder["run"]["command"])
        self.assertIn("run: not known", (folder / "command.txt").read_text(encoding="utf-8"))
        self.assertEqual((folder / "sha256.txt").read_text(encoding="utf-8"),
                         f"{ladder['run']['log_sha256']}  last_run.txt\n{ladder['run']['live_exe_sha256']}  live.exe\n")
        self.assertEqual(self.main()[0], 0)  # the same log again: kept once
        self.assertEqual(len(self.kept()), 2)

    def test_the_run_s_own_status_names_its_command_and_binaries(self) -> None:
        log = self.log(LOG + CONFLICT)
        shot = self.root / "f120.bmp"
        shot.write_bytes(b"BM" + bytes(64))
        log = self.log(LOG + f"REACHED: saved screenshot {shot} (8x8 fmt=28) at frame 120\n"
                       f"REACHED: saved screenshot {self.root / 'gone.bmp'} (8x8 fmt=28) at frame 130\n" + CONFLICT)
        conditions = {"live_args": ["--max-frames", "9", "--input", "on:TIME TO FIRST FRAME;250:click:1920,2118@3840x2160"],
                      "client_area": "3840x2160", "compat_layer": r"HKCU AppCompatFlags\Layers: HIGHDPIAWARE",
                      "source_commit": "c" * 40, "source_changed": False}
        status = {"log_sha256": hashlib.sha256(log.read_bytes()).hexdigest(), "command": "build_live.py --run -- --max-frames 9",
                  "live_exe_sha256": "e" * 64, "lifted_dll_sha256": "d" * 64, **conditions}
        (self.live / "status.json").write_text(json.dumps(status), encoding="utf-8")
        self.assertEqual(self.main()[0], 0)
        run = json.loads(milestones.LADDER.read_text(encoding="utf-8"))["run"]
        self.assertEqual((run["command"], run["live_exe_sha256"], run["lifted_dll_sha256"]), (status["command"], "e" * 64, "d" * 64))
        self.assertEqual({key: run[key] for key in milestones.RUN_CONDITIONS}, conditions)  # the run's conditions, kept with it
        folder = self.archive / run["archive"]
        self.assertEqual(gzip.decompress((folder / "f120.bmp.gz").read_bytes()), shot.read_bytes())
        command = (folder / "command.txt").read_text(encoding="utf-8")
        self.assertIn("run: build_live.py --run -- --max-frames 9", command)
        self.assertIn("screenshots kept: 1 of 2", command)
        log.write_text(LOG + CONFLICT + "one more line\n", encoding="utf-8")  # another log: the status is not its record
        self.assertEqual(self.main()[0], 0)
        run = json.loads(milestones.LADDER.read_text(encoding="utf-8"))["run"]
        self.assertIsNone(run["command"])
        self.assertEqual({key: run[key] for key in milestones.RUN_CONDITIONS}, dict.fromkeys(milestones.RUN_CONDITIONS))

    def test_the_evidence_of_the_rungs_compared_by_records(self) -> None:
        """verify_rungs.json, written with the ladder: each rung checked by watched records with the ladder's result and
        sentence, the SHA-256 of the records read, and the builds the provenances name."""
        self.log(LOG)
        (self.live / "live.exe").write_bytes(b"a live.exe")
        (self.live / "lifted.dll").write_bytes(b"a lifted.dll")
        for name, lines in (("original", TO_DEVICE), ("lifted", TO_DEVICE), ("original_gfx.log", GFX), ("lifted_gfx.log", GFX)):
            (self.root / f"{name}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        vouched(self.root, self.live)
        self.assertEqual(self.main()[0], 0)
        ladder = json.loads(milestones.LADDER.read_text(encoding="utf-8"))
        evidence = json.loads(milestones.VERIFY_RUNGS.read_text(encoding="utf-8"))
        rungs = {r["id"]: r for r in ladder["rungs"]}
        self.assertEqual(set(evidence["rungs"]), set(milestones.RUNG_RECORDS))
        for key, entry in evidence["rungs"].items():
            self.assertEqual((entry["compared"], entry["comparison"]), (rungs[key]["compared"], rungs[key]["comparison"]), key)
        self.assertEqual([key for key, entry in evidence["rungs"].items() if entry["compared"]], ["adapters", "device"])
        sha = {name: hashlib.sha256((self.root / name).read_bytes()).hexdigest()
               for name in ("original.txt", "lifted.txt", "original_gfx.log.txt", "lifted_gfx.log.txt")}
        self.assertEqual(evidence["rungs"]["device"]["records"], sha)
        self.assertEqual(evidence["rungs"]["menu"]["records"], {"last_run.txt": hashlib.sha256((self.live / "last_run.txt").read_bytes()).hexdigest()})
        self.assertEqual((evidence["original"]["sha256"], evidence["original"]["dll_sha256"]), (provenance.PINNED_EXE_SHA256, provenance.PINNED_DLL_SHA256))
        self.assertEqual((evidence["lifted"]["sha256"], evidence["lifted"]["dll_sha256"]),
                         (provenance.sha256(self.live / "live.exe"), provenance.sha256(self.live / "lifted.dll")))
        self.assertEqual(evidence["conditions"]["gfx"]["compared"], True)
        self.assertEqual(milestones.missing_evidence(ladder, evidence), [])
        self.assertEqual(milestones.missing_evidence(ladder, None), ["adapters", "device"])
        del evidence["rungs"]["device"]
        evidence["rungs"]["adapters"]["records"] = {"original.txt": "0" * 64}
        self.assertEqual(milestones.missing_evidence(ladder, evidence), ["adapters", "device"], "a compared rung without both sides' records")

    def test_lost_and_gained(self) -> None:
        def ladder(*states: tuple[bool, bool]) -> dict:
            return {"rungs": [{"id": f"r{i}", "title": f"rung {i}", "reached": r, "compared": c} for i, (r, c) in enumerate(states)]}
        before = ladder((True, True), (True, False), (False, False))
        self.assertEqual(milestones.lost_and_gained(before, before), ([], []))
        self.assertEqual(milestones.lost_and_gained(before, ladder((True, False), (True, False), (True, False))),
                         (["rung 0 (compared before)"], ["rung 2"]))
        self.assertEqual(milestones.lost_and_gained(before, ladder((True, True), (False, False), (False, False))),
                         (["rung 1 (reached before)"], []))


if __name__ == "__main__":
    unittest.main()
