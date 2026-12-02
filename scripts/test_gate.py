#!/usr/bin/env python3
"""scripts/lift/gate.py's live steps with what they start replaced: no game, compiler, slot or live.exe is needed.

The run step replays the recorded input (milestones.LADDER_RUN_ARGS) on the binaries the build step made, in a slot it
takes only after the build; it fails on a rung the committed ladder reached or compared and the run does not, reports
a gained one, and writes the ladder and the run's status only under --record and only when nothing is lost. The entry
step checks the result compare_orig.py --entry has just written. The self-test steps pass on the runner's own lines
only. A failed build fails the steps after it without running them; --quick and a checkout without the built tier
skip them visibly. A run that changed the desktop's display mode fails the run step and is not recorded, and a mode that
differs at the gate's end from its start fails the gate's last step. Under GITHUB_ACTIONS a NOT CHECKED line becomes a
warning annotation, and docs/continuous_integration.md names every step.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import gate  # noqa: E402
import milestones  # noqa: E402

LADDER = json.loads(milestones.LADDER.read_text(encoding="utf-8"))
# The fields entry_check reads, as compare_orig.py --entry writes them (scripts/test_live_milestones.py's).
ENTRY = {"calls": {"original_calls": 61263, "lifted_calls": 61263, "identical": True, "first_difference": None},
         "memory": {"dwords": 2098567, "different": 0}, "engine_heap": {"dwords": 966656, "different": 0},
         "stop": {"address": "100ed3c0", "reached": {"original": True, "lifted": True},
                  "called_from": {"original": "100edf2d", "lifted": "100edf2d"}},
         "profile_files": {"same": True}}
# compare_orig.py --entry 1169b63d's, the first-thread step's (the caller of _beginthreadex: 0x100fcb98's call).
FIRST_THREAD = {**ENTRY, "stop": {"address": "1169b63d", "reached": {"original": True, "lifted": True},
                                  "called_from": {"original": "100fcb9d", "lifted": "100fcb9d"}}}
# live_main.c's lines (eh_selftest, eh_check, the budget's stop(), main, launch()).
BUDGET = "STOP: instruction budget reached at 1012abcd\n"
EH_PASSED = ("REACHED: DLL entry returned 1 for DLL_PROCESS_ATTACH (CRT start-up and static initializers ran)\n"
             "exception self-test at 100ee5a1 (thread 4)\nexception self-test: fs:[0] is as it was after the call\n"
             "exception self-test: the catch block ran once\nexception self-test passed\n" + BUDGET)
REENTERED = ("REACHED: DLL entry returned 1 for DLL_PROCESS_ATTACH (CRT start-up and static initializers ran)\n"
             "launcher: blocks 12240000 (0x14a00000 bytes), 26c40000 (0x392c0000 bytes)\n" + BUDGET)


# run_log.desktop_modes's form; OTHER is the desktop as a run switched it (NVIDIA App's log, 2026-11-30 22:11 to 22:13).
DESKTOP = r"\\.\DISPLAY1 3840x2160 240 Hz 32 bpp; \\.\DISPLAY2 1920x1080 60 Hz 32 bpp"
OTHER = r"\\.\DISPLAY1 2560x1440 240 Hz 32 bpp; \\.\DISPLAY2 1920x1080 60 Hz 32 bpp"


def ladder(battle_reached: bool = True, entry_compared: bool = True) -> dict:
    out = copy.deepcopy(LADDER)
    for rung in out["rungs"]:
        if rung["id"] == "battle":
            rung["reached"] = battle_reached
        if rung["id"] == "entry_point":
            rung["compared"] = entry_compared
    return out


class GateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.live = self.tmp / "generated" / "lifted" / "live"
        (self.live / "core").mkdir(parents=True)
        self.events: list[str] = []
        self.ladder_file = self.tmp / "milestones.json"
        self.ladder_file.write_text(json.dumps(LADDER), encoding="utf-8")
        for patch in (mock.patch.object(gate, "LIVE", self.live), mock.patch.object(gate, "GENERATED", self.live.parent),
                      mock.patch.object(gate, "FRESH_STARTUP", self.live / "verify_init.json"),
                      mock.patch.object(gate, "FRESH_ENTRY", self.live / "verify_entry.json"),
                      mock.patch.object(gate, "FRESH_FIRST_THREAD", self.live / "verify_first_thread.json"),
                      mock.patch.object(gate, "STATUS", self.live / "status.json"),
                      mock.patch.object(gate, "RECORDED_STATUS", self.tmp / "recorded_status.json"),
                      mock.patch.object(gate.milestones, "LADDER", self.ladder_file),
                      mock.patch.object(gate.live_lock, "acquire", self.acquire),
                      mock.patch.object(gate, "compat_layer", lambda exe: ""),
                      mock.patch.object(gate.run_log, "desktop_modes", lambda: DESKTOP)):
            patch.start()
            self.addCleanup(patch.stop)

    @contextlib.contextmanager
    def acquire(self, what, timeout=None, **kw):
        self.events.append(f"acquire {what}")
        yield
        self.events.append("release")

    def run_command(self, log: str = "REACHED: guest address 1018583f, first at 359.830 s, thread 1\n", changed: str | None = None):
        """gate.command replaced: build_live.py --run writes a log and its status, compare_orig.py --entry its result.
        changed: the status's display_mode_changed (build_live.write_status)."""
        def command(*args: str):
            name = Path(args[0]).name
            self.events.append(" ".join([name, *args[1:]]))
            if name == "build_live.py" and "--run" in args:
                (self.live / "last_run.txt").write_text(log, encoding="utf-8")
                digest = hashlib.sha256((self.live / "last_run.txt").read_bytes()).hexdigest()
                (self.live / "status.json").write_text(json.dumps({"log_sha256": digest, "client_area": "3840x2160",
                                                                   "compat_layer": "none", "display_mode_before": DESKTOP,
                                                                   "display_mode_after": DESKTOP if changed is None else OTHER,
                                                                   "display_mode_changed": changed}), encoding="utf-8")
            if name == "compare_orig.py" and "--entry" in args:
                first_thread = gate.FIRST_THREAD_STOP in args
                (self.live / ("verify_first_thread.json" if first_thread else "verify_entry.json")).write_text(
                    json.dumps(FIRST_THREAD if first_thread else ENTRY), encoding="utf-8")
            return True, f"{name} done"
        return command


class RunStepTest(GateTest):
    def step(self, after: dict, record: bool = False, main=None, changed: str | None = None):
        printed = io.StringIO()
        with mock.patch.object(gate, "command", self.run_command(changed=changed)), \
                mock.patch.object(gate.milestones, "build", lambda *a, **kw: after), \
                mock.patch.object(gate.milestones, "main", main or (lambda argv: self.fail("the ladder written"))), \
                contextlib.redirect_stdout(printed):
            return gate.step_run(record)

    def test_the_run_replays_the_recorded_input_in_the_slot(self):
        ok, text = self.step(ladder())
        self.assertTrue(ok, text)
        run = f"build_live.py --run --run-only -- {' '.join(milestones.LADDER_RUN_ARGS)}"
        self.assertEqual(self.events, ["acquire gate.py run", run, "release"])
        args = milestones.LADDER_RUN_ARGS
        self.assertTrue(args[args.index("--input") + 1].startswith("on:TIME TO FIRST FRAME;250:click:1920,2118@3840x2160;"))
        self.assertEqual(args[args.index("--stop-after") + 1], "1018583f+10")
        self.assertEqual((args[args.index("--max-insns") + 1], args[args.index("--max-seconds") + 1]), ("0", "900"))
        self.assertIn("reached: DLL init, entry_point, VFS, adapter enumeration, device, window, first Present, menu, battle", text)
        self.assertIn("client area 3840x2160, compatibility layer none; live.exe --max-insns 0", text)
        self.assertIn("REACHED: guest address 1018583f, first at 359.830 s", text)
        self.assertIn(f"display mode: {DESKTOP} before the run, {DESKTOP} after it", text)
        self.assertNotIn("LOST", text)
        self.assertNotIn("DISPLAY MODE CHANGED", text)

    def test_a_run_that_changed_the_display_mode_fails_and_is_not_recorded(self):
        why = f"the launcher read {DESKTOP} before the run and {OTHER} after it"
        ok, text = self.step(ladder(), record=True, changed=why)
        self.assertFalse(ok)
        self.assertIn(f"DISPLAY MODE CHANGED by the run, which no run may: {why}", text)
        self.assertIn(f"display mode: {DESKTOP} before the run, {OTHER} after it", text)
        self.assertFalse((self.tmp / "recorded_status.json").exists())

    def test_a_lost_rung_fails_the_step_and_nothing_is_recorded(self):
        ok, text = self.step(ladder(battle_reached=False), record=True)
        self.assertFalse(ok)
        self.assertIn("LOST: battle (reached before)", text)
        self.assertFalse((self.tmp / "recorded_status.json").exists())
        ok, text = self.step(ladder(entry_compared=False))
        self.assertIn("LOST: entry_point (compared before)", text)

    def test_a_gained_rung_is_reported(self):
        self.ladder_file.write_text(json.dumps(ladder(battle_reached=False)), encoding="utf-8")
        ok, text = self.step(ladder())
        self.assertTrue(ok)
        self.assertIn("new: battle (not recorded: run with --record)", text)

    def test_record_writes_the_ladder_and_the_run_s_status(self):
        def main(argv):
            self.events.append("milestones.main")
            written = ladder()
            written["run"] = {"log_sha256": json.loads((self.live / "status.json").read_text(encoding="utf-8"))["log_sha256"],
                              "archive": "20261130-230000-abc"}
            self.ladder_file.write_text(json.dumps(written), encoding="utf-8")
            return 0
        ok, text = self.step(ladder(), record=True, main=main)
        self.assertTrue(ok, text)
        self.assertEqual(self.events[-1], "milestones.main")
        status = json.loads((self.tmp / "recorded_status.json").read_text(encoding="utf-8"))
        self.assertEqual((status["archive"], status["client_area"]), ("20261130-230000-abc", "3840x2160"))
        self.assertIn("recorded: milestones.json, recorded_status.json", text)

    def test_the_build_s_other_status_is_not_recorded(self):
        def main(argv):
            self.ladder_file.write_text(json.dumps({**ladder(), "run": {"log_sha256": "0" * 64, "archive": "x"}}), encoding="utf-8")
            return 0
        ok, text = self.step(ladder(), record=True, main=main)
        self.assertIn("not recorded: ", text)
        self.assertFalse((self.tmp / "recorded_status.json").exists())

    def test_the_records_folder_is_the_one_compared_and_recorded(self):
        """--records: the run's rungs are compared by the watched records there, and the ladder is written from them."""
        records, built, written = self.tmp / "records", [], []

        def build(*args, **kw):
            built.append((args, kw))
            return ladder()

        def main(argv):
            written.append(argv)
            return 1
        with mock.patch.object(gate, "command", self.run_command()), mock.patch.object(gate.milestones, "build", build), \
                mock.patch.object(gate.milestones, "main", main), contextlib.redirect_stdout(io.StringIO()):
            gate.step_run(True, records)
        self.assertEqual(built, [((gate.ROOT, records), {"startup": self.live / "verify_init.json", "entry": self.live / "verify_entry.json"})])
        self.assertEqual(written, [["--records", str(records)]])

    def test_without_records_the_default_folder_is_used_and_named(self):
        """milestones.default_records: this checkout's d3d_watch when it holds a record of the original, else the
        canonical folder; the run step's report names the one used."""
        canonical, built = self.tmp / "canonical", []

        def build(*args, **kw):
            built.append(args)
            return ladder()
        with mock.patch.object(gate.milestones, "default_records", lambda root: canonical):
            with mock.patch.object(gate, "command", self.run_command()), mock.patch.object(gate.milestones, "build", build), \
                    contextlib.redirect_stdout(io.StringIO()):
                ok, text = gate.step_run(False)
        self.assertEqual(built, [(gate.ROOT, canonical)])
        self.assertIn(f"watched records: {canonical}", text)


class EntryStepTest(GateTest):
    def test_the_entry_comparison_just_made_is_the_one_checked(self):
        (self.live / "verify_entry.json").write_text(json.dumps({**ENTRY, "calls": {**ENTRY["calls"], "identical": False}}), encoding="utf-8")
        with mock.patch.object(gate, "command", self.run_command()):
            ok, text = gate.step_entry(True)
        self.assertTrue(ok, text)
        self.assertEqual(self.events, ["acquire gate.py entry", "compare_orig.py --record --entry", "release"])
        self.assertTrue(text.startswith("compare_orig.py --entry, to 0x100ed3c0 (called from 0x100edf2d) on both sides: "
                                        "61,263 import calls against the original's 61,263, identical"), text)

    def test_a_different_result_fails_it(self):
        def command(*args):
            self.events.append(" ".join(Path(a).name for a in args))
            (self.live / "verify_entry.json").write_text(json.dumps({**ENTRY, "calls": {**ENTRY["calls"], "identical": False}}),
                                                       encoding="utf-8")
            return True, ""
        with mock.patch.object(gate, "command", command):
            ok, text = gate.step_entry(False)
        self.assertFalse(ok)
        self.assertEqual(self.events[1], "compare_orig.py --entry")
        self.assertIn("different", text)

    def test_a_layer_on_live_exe_s_path_is_said(self):
        layers = {"live.exe": r"HKCU AppCompatFlags\Layers: HIGHDPIAWARE"}
        with mock.patch.object(gate, "command", self.run_command()), \
                mock.patch.object(gate, "compat_layer", lambda exe: layers.get(f"{Path(exe).parent.name}/{Path(exe).name}"
                                                                               if Path(exe).parent.name == "unlayered" else Path(exe).name, "")):
            ok, text = gate.step_entry(False)
        self.assertTrue(ok)
        self.assertTrue(text.startswith(r"live.exe's path has a compatibility layer (HKCU AppCompatFlags\Layers: HIGHDPIAWARE): "
                                        r"the lifted side ran from unlayered\live.exe"), text)
        layers["unlayered/live.exe"] = "HIGHDPIAWARE"
        with mock.patch.object(gate, "command", self.run_command()), \
                mock.patch.object(gate, "compat_layer", lambda exe: layers.get(f"{Path(exe).parent.name}/{Path(exe).name}"
                                                                               if Path(exe).parent.name == "unlayered" else Path(exe).name, "")):
            ok, text = gate.step_entry(False)
        self.assertTrue(text.startswith("NOT COMPARABLE on this path"), text)


class SelfTestStepTest(GateTest):
    def selftest(self, text: str):
        def run(command, log, **kw):
            self.events.append(" ".join(str(c) for c in command[5:]))
            return 1, text, ""
        return mock.patch.object(gate.run_log, "run", run)

    def test_eh_passes_on_the_runner_s_lines(self):
        with self.selftest(EH_PASSED):
            ok, text = gate.step_eh()
        self.assertTrue(ok, text)
        self.assertEqual(text, "exception self-test passed: 2 checks passed\n" + BUDGET.strip())
        self.assertEqual(self.events, ["acquire gate.py eh",
                                       f"--profile {self.live / 'selftest_profile'} --selftest-eh CreateMutexW --max-insns {gate.SELFTEST_INSNS}",
                                       "release"])

    def test_eh_fails_without_the_pass_line_or_on_another_stop(self):
        for text in (EH_PASSED.replace("exception self-test passed\n", ""),
                     EH_PASSED.replace(BUDGET, "STOP: exception self-test failed: the catch block ran once\n"),
                     EH_PASSED.replace(BUDGET, "")):
            with self.selftest(text):
                self.assertFalse(gate.step_eh()[0], text)

    def test_re_entry(self):
        with self.selftest(REENTERED):
            ok, text = gate.step_reentry()
        self.assertTrue(ok, text)
        self.assertIn("--selftest-reenter 1", self.events[1])
        for bad in (REENTERED.replace(BUDGET, "STOP: re-entry self-test failed before CreateMutexW (eax 0, ecx 1000)\n"),
                    REENTERED.replace("launcher: blocks", "launcher: no blocks")):
            with self.selftest(bad):
                self.assertFalse(gate.step_reentry()[0], bad)


class StepsTest(GateTest):
    """run_steps: the order, the build before any slot, and what is skipped."""

    def steps(self, *argv: str, build_ok: bool = True, image: bool = True, said: dict | None = None) -> tuple[int, str]:
        """said: the text a quiet step returns, by step function name (default "fine")."""
        image_path = self.tmp / "empire.retail.dll"
        if image:
            image_path.write_bytes(b"MZ")
        else:
            image_path.unlink(missing_ok=True)
        inner = self.run_command()

        def command(*args):
            if Path(args[0]).name == "build_live.py" and "--run" not in args:
                self.events.append("build_live.py")
                return build_ok, "atomic scan 0.0s, extra 5.9s, compile 0.0s, link 14.7s, total 21.9s" if build_ok else "link failed"
            return inner(*args)
        printed = io.StringIO()
        quiet = {name: mock.patch.object(gate, name, lambda *a, t=(said or {}).get(name, "fine"): (True, t)) for name in
                 ("step_ledger", "step_bridge", "step_input", "step_fast_rt", "step_live_rt", "step_native", "step_native_admit", "step_sync",
                  "step_atomic", "step_heap", "step_audio", "step_openssl")}
        with mock.patch.object(gate, "IMAGE_PATH", image_path), mock.patch.object(gate, "command", command), \
                mock.patch.object(gate, "selftest", lambda name, *a: (self.events.append(f"selftest {name}"),
                                                                      EH_PASSED if name == "eh" else REENTERED)[1]), \
                mock.patch.object(gate.milestones, "startup_check", lambda root, path: (True, "identical")), \
                mock.patch.object(gate.milestones, "build", lambda *a, **kw: ladder()), \
                mock.patch.object(gate.live_lock, "checkout_lock", lambda *a, **kw: mock.MagicMock()), \
                contextlib.ExitStack() as stack, contextlib.redirect_stdout(printed):
            for patch in quiet.values():
                stack.enter_context(patch)
            code = gate.main(list(argv))
        return code, printed.getvalue()

    def test_the_build_comes_first_and_outside_any_slot(self):
        code, printed = self.steps()
        self.assertEqual(code, 0, printed)
        self.assertEqual(self.events, ["build_live.py", "acquire gate.py start-up", "compare_orig.py", "release",
                                       "acquire gate.py entry", "compare_orig.py --entry", "release",
                                       "acquire gate.py first-thread", "compare_orig.py --entry 1169b63d", "release", "selftest eh",
                                       "selftest re-entry", "acquire gate.py run",
                                       f"build_live.py --run --run-only -- {' '.join(milestones.LADDER_RUN_ARGS)}", "release"])
        self.assertIn("ok       build (", printed)
        self.assertIn("total 21.9s", printed)
        self.assertTrue(printed.rstrip().endswith("gate: passed"), printed)

    def test_the_display_mode_is_the_last_step(self):
        code, printed = self.steps()
        self.assertEqual(code, 0, printed)
        self.assertIn(f"ok       display (0 s)\n    {DESKTOP} when the gate began and at its end", printed)
        modes = iter([DESKTOP, OTHER])
        with mock.patch.object(gate.run_log, "desktop_modes", lambda: next(modes)):
            code, printed = self.steps("--quick")
        self.assertEqual(code, 1, printed)
        self.assertIn(f"FAILED   display (0 s)\n    CHANGED while the gate ran, which no step may: {DESKTOP} when it began, "
                      f"{OTHER} at its end", printed)
        self.assertTrue(printed.rstrip().endswith("gate: FAILED: display"), printed)

    def test_a_failed_build_fails_the_live_steps_without_running_them(self):
        code, printed = self.steps(build_ok=False)
        self.assertEqual(code, 1)
        self.assertEqual(self.events, ["build_live.py"])
        for name in ("build", *gate.NEEDS_BUILD):
            self.assertIn(f"FAILED   {name} (", printed)
        self.assertEqual(printed.count("not run: the build step failed"), len(gate.NEEDS_BUILD))
        self.assertIn("gate: FAILED: build, start-up, entry, first-thread, eh, re-entry, run", printed)

    def test_quick_and_no_built_tier_skip_them(self):
        for argv, image, why in ((("--quick",), True, "--quick"), ((), False, "no game image or no built tier in this checkout")):
            self.events.clear()
            code, printed = self.steps(*argv, image=image)
            self.assertEqual((code, self.events), (0, []), printed)
            for name in ("build", *gate.NEEDS_BUILD):
                self.assertIn(f"SKIPPED  {name}: {why}", printed)
            self.assertIn("gate: passed (steps skipped)", printed)

    def test_not_checked_lines_are_warnings_under_github_actions_only(self):
        said = {"step_bridge": "\n".join([BRIDGE_NOT_CHECKED, "d3d11 bridge, linked: 599 checks passed", BRIDGE_NOT_CHECKED]),
                "step_audio": AUDIO_NOT_CHECKED}
        warnings = [f"::warning title=gate bridge::{BRIDGE_NOT_CHECKED}", f"::warning title=gate audio::{AUDIO_NOT_CHECKED}"]
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            code, printed = self.steps("--quick", said=said)
        self.assertEqual(code, 0, printed)
        self.assertEqual([line for line in printed.splitlines() if line.startswith("::")], warnings)
        self.assertTrue(printed.rstrip().endswith("gate: passed (steps skipped)"), printed)
        with mock.patch.dict(os.environ):
            os.environ.pop("GITHUB_ACTIONS", None)
            code, printed = self.steps("--quick", said=said)
        self.assertEqual(code, 0, printed)
        self.assertNotIn("::warning", printed)
        self.assertIn(f"    {AUDIO_NOT_CHECKED}", printed)


# The two NOT CHECKED lines of the "Live tier gate" job of Tests run 46607506359 (ebbe18b), as gate.py --quick printed them.
BRIDGE_NOT_CHECKED = ("d3dx11_42.dll is not installed: the bridge stops the run at a D3DX11 call. "
                      "NOT CHECKED: the four D3DX11 functions")
AUDIO_NOT_CHECKED = ("test_audio_bridge: NOT CHECKED: no audio output device (IDirectSound8::Initialize returned 88780078); "
                     "18 checks passed before it")


class AnnotationTest(unittest.TestCase):
    def test_one_warning_per_distinct_not_checked_line(self):
        self.assertEqual(gate.annotations("bridge", f"{BRIDGE_NOT_CHECKED}\nd3d11 bridge: 599 checks passed\n{BRIDGE_NOT_CHECKED}"),
                         [f"::warning title=gate bridge::{BRIDGE_NOT_CHECKED}"])
        self.assertEqual(gate.annotations("audio", f"  {AUDIO_NOT_CHECKED}"), [f"::warning title=gate audio::{AUDIO_NOT_CHECKED}"])
        self.assertEqual(gate.annotations("sync", "test_live_sync: 31 scenarios, 394 values compared with Windows, passed"), [])
        self.assertEqual(gate.annotations("audio", "NOT CHECKED: 100% of it"), ["::warning title=gate audio::NOT CHECKED: 100%25 of it"])


class CiDocTest(unittest.TestCase):
    """docs/continuous_integration.md names every step of gate.py, so that a step added to the gate is described there:
    which run in the public live-tier job (gate.py --quick) and which only in a checkout with the game."""

    def test_every_gate_step_is_named_in_the_ci_doc(self):
        source = (ROOT / "scripts" / "lift" / "gate.py").read_text(encoding="utf-8")
        steps = re.findall(r'\("([a-z-]+)", (?:step_|lambda)', source[source.index("def run_steps"):])
        self.assertEqual((steps[0], steps[-1], len(steps)), ("ledger", "display", len(set(steps))), steps)
        doc = (ROOT / "docs" / "continuous_integration.md").read_text(encoding="utf-8")
        self.assertEqual([name for name in steps if f"`{name}`" not in doc], [], "gate steps not named in the CI doc")


if __name__ == "__main__":
    unittest.main()
