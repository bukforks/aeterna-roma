#!/usr/bin/env python3
"""The live runner's launch tools: run_log.py (a log that survives a kill, a stall limit, the compatibility-layer line),
live_lock.py (one live run at a time on the machine, a kill-on-close job per holder, waits for strays, listed waiters),
live_deps.py (core objects recompiled when a header they include changes), build_live.py's lift stamp (core/ lifted
again when the lifting tools change, recompiling only the shards whose text changed), lock coverage of every launcher,
fps_report.py, and source checks of live_main.c's --stop-after, [fps], [quit] and [wm] output.

Needs neither the game nor a compiler. The children are small Python programs; the lock tests use a mutex name and a
record folder of their own (AETERNA_LIVE_LOCK_NAME, AETERNA_LIVE_LOCK_DIR), whose slots take no live.exe or orig32.exe
for a run of theirs (live_lock.runners), so they neither wait for nor block a real run.
"""
from __future__ import annotations

import array
import ast
import contextlib
import gzip
import hashlib
import io
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
LIFT = ROOT / "scripts" / "lift"
sys.path.insert(0, str(LIFT))
import live_deps  # noqa: E402
import live_lock  # noqa: E402
import run_log  # noqa: E402

# Prints its pid, a stdout line, a stderr message without a line end and one with, then "ready"; sleeps argv[1] s.
CHILD = r"""
import os, sys, time
print(os.getpid(), flush=True)
print("REACHED: one", flush=True)
sys.stderr.write("guest: no line end"); sys.stderr.flush()
sys.stderr.write("guest: two\n"); sys.stderr.flush()
print("ready", flush=True)
time.sleep(float(sys.argv[1]))
print("done", flush=True)
"""
OUT_LINES = ["REACHED: one", "ready"]
ERR_LINE = "guest: no line endguest: two"
# run_log.desktop_modes's form, and the desktop as a lifted run switched it (NVIDIA App's log, 2026-11-30 22:11-22:13).
DESKTOP = r"\\.\DISPLAY1 3840x2160 240 Hz 32 bpp; \\.\DISPLAY2 1920x1080 60 Hz 32 bpp"
OTHER = r"\\.\DISPLAY1 2560x1440 240 Hz 32 bpp; \\.\DISPLAY2 1920x1080 60 Hz 32 bpp"


def wait_for(condition, seconds: float = 30.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return bool(condition())


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def alive(pid: int) -> bool:
    return live_lock.alive(pid)


def child_pid(text: str) -> int:
    """The pid CHILD prints first. While it runs, the log holds the lines as the two pipes' readers got them, so its
    stderr line can come before the pid."""
    return int(next(line for line in text.splitlines() if line.isdigit()))


class RunLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.log = self.tmp / "last_run.txt"
        self.child = [sys.executable, "-c", CHILD]

    def streamed(self) -> bool:
        text = read(self.log)
        return all(line in text for line in OUT_LINES) and ERR_LINE in text

    def test_normal_end_keeps_the_old_form(self):
        code, out, err = run_log.run([*self.child, "0"], self.log)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[1:], [*OUT_LINES, "done"])
        self.assertEqual(err, ERR_LINE + "\n")
        self.assertEqual(read(self.log), out + err)  # stdout, then stderr, as when the log was written at the end

    def test_child_killed_mid_run(self):
        result = {}
        thread = threading.Thread(target=lambda: result.update(r=run_log.run([*self.child, "60"], self.log)), daemon=True)
        thread.start()
        self.assertTrue(wait_for(self.streamed), f"lines not in the log while the child runs: {read(self.log)!r}")
        pid = child_pid(read(self.log))
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        thread.join(30)
        self.assertFalse(thread.is_alive())
        code, out, err = result["r"]
        self.assertNotEqual(code, 0)
        self.assertEqual(out.splitlines(), [str(pid), *OUT_LINES])
        self.assertEqual(read(self.log), out + err)
        self.assertNotIn("done", read(self.log))

    def test_launcher_killed_mid_run(self):
        launcher = subprocess.Popen([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import run_log; "
                                     "run_log.run(sys.argv[3:], sys.argv[2])", str(LIFT), str(self.log), *self.child, "60"])
        self.addCleanup(run_log.kill_tree, launcher)
        self.assertTrue(wait_for(self.streamed), f"lines not in the log while the child runs: {read(self.log)!r}")
        pid = child_pid(read(self.log))
        run_log.kill_tree(launcher)  # the launcher and the child with it
        self.assertTrue(wait_for(lambda: not alive(pid), 10))
        lines = read(self.log).splitlines()
        self.assertEqual([line for line in lines if line != ERR_LINE], [str(pid), *OUT_LINES])  # as they came
        self.assertIn(ERR_LINE, lines)

    def test_timeout_kills_and_keeps_the_log(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            run_log.run([*self.child, "60"], self.log, timeout=3)
        text = read(self.log)
        pid = int(text.split("\n", 1)[0])
        self.assertFalse(alive(pid))
        self.assertEqual(text, "\n".join([str(pid), *OUT_LINES]) + "\n" + ERR_LINE + "\n")

    def test_started_gets_the_child_and_times_stamp_each_line(self):
        """started is called with the child's Popen while it runs (build_live.py passes it the foreground right then);
        times gets every line of both streams with the milliseconds since the start, in the order they came."""
        seen = []
        times = self.tmp / "line_times.tsv"
        t0 = time.perf_counter()
        code, out, err = run_log.run([*self.child, "1"], self.log, times=times,
                                     started=lambda proc: seen.append((proc.pid, proc.poll())))
        took = int((time.perf_counter() - t0) * 1000)
        self.assertEqual(code, 0)
        self.assertEqual(seen, [(int(out.splitlines()[0]), None)])  # the child's own pid, not yet ended
        rows = [line.split("\t", 2) for line in times.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(sorted((stream, line) for _, stream, line in rows),
                         sorted([("out", line) for line in out.splitlines()] + [("err", ERR_LINE)]))
        stamps = [int(ms) for ms, _, _ in rows]
        self.assertEqual(stamps, sorted(stamps))
        self.assertTrue(all(0 <= ms <= took for ms in stamps))
        done = next(int(ms) for ms, _, line in rows if line == "done")
        ready = next(int(ms) for ms, _, line in rows if line == "ready")
        self.assertGreaterEqual(done - ready, 900)  # CHILD sleeps 1 s between them

    def test_allow_foreground_says_what_windows_did(self):
        """allow_foreground's line follows AllowSetForegroundWindow's result, whichever it is where the test runs: a
        launcher may pass the right only when it may set the foreground window itself."""
        child = subprocess.Popen([*self.child, "5"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(run_log.kill_tree, child)
        with mock.patch("ctypes.WinDLL") as dll, mock.patch("ctypes.get_last_error", return_value=5):
            dll.return_value.AllowSetForegroundWindow.return_value = 0
            refused = run_log.allow_foreground(child.pid)
            dll.return_value.AllowSetForegroundWindow.return_value = 1
            granted = run_log.allow_foreground(child.pid)
        self.assertIn("could not pass", refused)
        self.assertIn("error 5", refused)
        self.assertIn(f"passed process {child.pid} the right", granted)
        line = run_log.allow_foreground(child.pid)  # the real call
        self.assertTrue(line.startswith("launcher: ") and str(child.pid) in line)

    def test_behind_passes_no_right_and_locks_only_when_it_could_set_the_foreground(self):
        """run_log.behind (build_live.py --run --behind): a launcher that may not set the foreground window is the
        original's condition and locks nothing; one that may holds LockSetForegroundWindow(LSFW_LOCK) for the run and
        unlocks it at the end, also when the run fails; a refused lock is said."""
        with mock.patch("ctypes.WinDLL") as dll, mock.patch("ctypes.get_last_error", return_value=5):
            user32 = dll.return_value
            user32.AllowSetForegroundWindow.return_value = 0
            with run_log.behind() as line:
                self.assertIn("this launcher may not set it either (AllowSetForegroundWindow of its own process: Windows error 5), "
                              "the original's condition", line)
            user32.AllowSetForegroundWindow.assert_called_once()
            self.assertEqual(user32.AllowSetForegroundWindow.call_args.args[0].value, os.getpid(), "asked for itself, not for the run")
            user32.LockSetForegroundWindow.assert_not_called()
            user32.AllowSetForegroundWindow.return_value = 1
            user32.LockSetForegroundWindow.return_value = 1
            with self.assertRaises(RuntimeError):
                with run_log.behind() as line:
                    self.assertIn("it holds LockSetForegroundWindow(LSFW_LOCK) until the run has ended", line)
                    self.assertEqual([c.args for c in user32.LockSetForegroundWindow.call_args_list], [(run_log.LSFW_LOCK,)])
                    raise RuntimeError("the run failed")
            self.assertEqual([c.args for c in user32.LockSetForegroundWindow.call_args_list], [(run_log.LSFW_LOCK,), (run_log.LSFW_UNLOCK,)])
            user32.LockSetForegroundWindow.reset_mock()
            user32.LockSetForegroundWindow.return_value = 0
            with run_log.behind() as line:
                self.assertIn("which Windows refused (error 5): the game's window may come to the front", line)
            self.assertEqual([c.args for c in user32.LockSetForegroundWindow.call_args_list], [(run_log.LSFW_LOCK,)], "nothing to unlock")
        self.assertIsInstance(run_log.can_set_foreground()[0], bool)  # the real call


class DisplayModeTest(unittest.TestCase):
    """No run may change the desktop's display mode: run_log.desktop_modes reads it in live.exe's form, and
    display_mode_change says a run changed it by live.exe's report line or by the launcher's readings. live_main.c
    reads it at the start and in its report and makes a change the exit status 1 (checks of the source)."""

    MODE = r"\\\\\.\\DISPLAY\d+ (?:\d+x\d+ \d+ Hz \d+ bpp|mode not readable)"

    def test_desktop_modes_reads_every_attached_display(self):
        self.assertRegex(run_log.desktop_modes(), rf"^(?:{self.MODE}(?:; {self.MODE})*|no display attached to the desktop)$")

    def test_a_change_by_the_report_or_by_the_readings(self):
        same = f"x\ndisplay mode:                 {DESKTOP} at the start and at the end\ny\n"
        changed = f"display mode:                 CHANGED during the run: {DESKTOP} at the start, {OTHER} at the end\n"
        self.assertEqual(run_log.display_mode_change(same, DESKTOP, DESKTOP), "")
        self.assertEqual(run_log.display_mode_change("", DESKTOP, DESKTOP), "")  # a log cut before its report
        self.assertEqual(run_log.display_mode_change(changed, DESKTOP, DESKTOP),
                         f"live.exe's report: {DESKTOP} at the start, {OTHER} at the end")
        self.assertEqual(run_log.display_mode_change(changed, DESKTOP, OTHER),
                         f"live.exe's report: {DESKTOP} at the start, {OTHER} at the end; "
                         f"the launcher read {DESKTOP} before the run and {OTHER} after it")
        self.assertEqual(run_log.DISPLAY_LINE.search(same).group(4), DESKTOP)

    def test_live_main_reads_reports_and_fails_on_a_change(self):
        text = (ROOT / "port" / "lifted_live" / "live_main.c").read_text(encoding="utf-8", errors="replace")
        main = text[text.index("\nint main(int argc, char **argv) {"):]
        self.assertLess(main.index("setvbuf(stdout, NULL, _IONBF, 0);"), main.index("display_start();"))
        self.assertIn("SetProcessDPIAware()", text[text.index("static void display_start(void) {"):])
        self.assertIn('"display mode:                 CHANGED during the run: %s at the start, %s at the end\\n"', text)
        self.assertIn('"display mode:                 %s at the start and at the end\\n"', text)
        self.assertIn("if (g_display_changed) {\n        return 1;", main)
        self.assertIn("return stopped || g_display_changed;", main)  # the --record-stop path
        self.assertIn("TerminateProcess(GetCurrentProcess(), g_display_changed ? 1u : 0u);", text)


class RunnerOutputTest(unittest.TestCase):
    def test_live_exe_stdout_is_unbuffered_before_it_prints(self):
        """In a pipe or a file the CRT buffers stdout fully, so a killed live.exe would lose its last REACHED lines from
        the log; live_main.c's main turns the buffer off first. (A check of the source: this test builds nothing.)"""
        text = (ROOT / "port" / "lifted_live" / "live_main.c").read_text(encoding="utf-8", errors="replace")
        main = text[text.index("\nint main(int argc, char **argv) {"):]
        call = main.find("setvbuf(stdout, NULL, _IONBF, 0);")
        self.assertNotEqual(call, -1, "live_main.c main() no longer makes stdout unbuffered")
        printed = [i for i in (main.find("printf("), main.find("puts("), main.find("fwrite(")) if i != -1]
        self.assertLess(call, min(printed))

    def source(self) -> str:
        return (ROOT / "port" / "lifted_live" / "live_main.c").read_text(encoding="utf-8", errors="replace")

    def between(self, text: str, start: str, end: str) -> str:
        return text[text.index(start):text.index(end, text.index(start))]

    def test_stop_after_is_an_option_with_a_clean_end(self):
        """--stop-after SPEC[+S] (live_input.c parses it; test_live_input.c tests the parser): armed by the probe hook
        and by the game's log lines, ended by a host thread like --max-seconds, reported as REACHED, exit code 0."""
        text = self.source()
        self.assertIn('strcmp(argv[i], "--stop-after") == 0', text)
        self.assertIn("inp_parse_stop_after(argv[i + 1], &g_stop_after)", text)
        self.assertIn("stop_after_arm(", self.between(text, "static void probe_first_hit(", "static void probes_init("))
        self.assertIn("stop_after_arm(", self.between(text, "static void input_log(", "SHIM(OutputDebugStringA)"))
        thread = self.between(text, "static DWORD WINAPI stop_after_thread(", "static void stop_after_arm(")
        self.assertIn("_InterlockedExchange(&g_event_stop_hit, 1);", thread)
        self.assertIn("_InterlockedExchange(&g_stopping, 1);", thread)
        self.assertIn('printf("REACHED: stopped %u s after %s, %llu frames presented (--stop-after)\\n"', text)
        main = text[text.index("\nint main(int argc, char **argv) {"):]
        self.assertIn("g_event_stop_hit != 0", main[main.rindex("return (stopped"):])
        self.assertIn("INP_STOP_USAGE", self.between(main, 'die("usage: live', ");"))

    def test_every_run_prints_frame_rates_and_thread_counts(self):
        text = self.source()
        present = self.between(text, "LONGLONG n = _InterlockedIncrement64(&g_present_count);", "DXGI_STATUS_OCCLUDED")
        self.assertIn("fps_line((uint64_t)n);", present)  # not under inp_active, as the [frame] line is
        self.assertNotIn("inp_active", present)
        self.assertIn('printf("[fps] frames %llu-%llu: %llu.%02llu fps, run %llu.%03llu s\\n"', text)
        counted = self.between(text, "DXGI_STATUS_OCCLUDED */", "if (g_max_frames != 0ull && (uint64_t)n >= g_max_frames)")
        self.assertIn("GetForegroundWindow() != g_main_hwnd", counted)  # every Present, not under inp_active either
        self.assertIn("_InterlockedIncrement64(&g_present_background);", counted)
        self.assertNotIn("inp_active", counted)
        report = self.between(text, "static void report(int stopped) {", "\n}\n")
        self.assertIn('printf("frames in the background:     %llu of them made while the game\'s window was not the '
                      'foreground one\\n"', report)
        self.assertIn("report_frame_times();", report)
        self.assertIn('printf("instructions by thread:', report)
        self.assertIn("running_steps += g_workers[running]->steps;", report)
        worker = self.between(text, "static DWORD WINAPI worker_thread_proc(", "\n}\n")
        self.assertIn("worker_track(g_c, 1);", worker)
        self.assertIn("worker_track(g_c, 0);", worker)

    def test_quits_name_their_caller(self):
        text = self.source()
        self.assertIn('printf("[quit] PostQuitMessage(%d) called from %08x on thread %lu at frame %llu\\n"',
                      self.between(text, "SHIM(PostQuitMessage) {", "\n}\n"))
        self.assertIn("wm_line(hwnd, msg);", self.between(text, "static LRESULT CALLBACK host_wndproc_trampoline(", "switch (msg)"))
        self.assertIn('printf("[wm] DestroyWindow of the game\'s window called from %08x', self.between(text, "SHIM(DestroyWindow) {", "\n}\n"))


class CompatLayerTest(unittest.TestCase):
    """run_log.launcher_line with the registry replaced: the layer a path has, or none."""

    def test_the_launcher_line_shows_the_layer_of_the_path(self):
        values = {r"X:\with\live.exe": "~ HIGHDPIAWARE"}
        opened = []

        @contextlib.contextmanager
        def open_key(hive, path):
            opened.append(path)
            yield hive

        def query(key, name):
            if key == run_log.winreg.HKEY_CURRENT_USER and name in values:
                return values[name], 1
            raise FileNotFoundError(name)

        with mock.patch.object(run_log.winreg, "OpenKey", open_key), mock.patch.object(run_log.winreg, "QueryValueEx", query), \
                mock.patch.dict(os.environ):
            os.environ.pop("__COMPAT_LAYER", None)
            self.assertEqual(run_log.launcher_line(Path(r"X:\with\live.exe"), {"A": "1", "B": "2"}),
                             r"launcher: compatibility layer of X:\with\live.exe: HKCU AppCompatFlags\Layers: ~ HIGHDPIAWARE; "
                             "2 environment variables handed on (Windows adds __COMPAT_LAYER to them)")
            self.assertEqual(run_log.launcher_line(Path(r"X:\without\live.exe"), {"A": "1"}),
                             r"launcher: compatibility layer of X:\without\live.exe: none; 1 environment variables handed on")
            os.environ["__COMPAT_LAYER"] = "HighDpiAware"
            self.assertIn("inherited __COMPAT_LAYER=HighDpiAware", run_log.launcher_line(Path(r"X:\without\live.exe")))
        self.assertEqual(set(opened), {run_log.LAYERS})


class FakeSlot:
    mode = "shared"

    def __init__(self, events: list):
        self.events = events

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()

    def release(self):
        self.events.append("release")


class CompareOrigLockTest(unittest.TestCase):
    """compare_orig.py --entry with the compiler, orig32.exe and live.exe replaced: both runs happen in a live-run slot."""

    def setUp(self):
        try:
            import compare_orig
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"compare_orig does not import: {error}")
        self.compare_orig = compare_orig
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.events: list = []

    def acquire(self, what, *args, **kw):
        self.events.append(f"acquire {what}")
        return FakeSlot(self.events)

    def subprocess_run(self, command, **kw):
        name = Path(command[0]).name
        self.events.append(f"start {name}")
        if name == "orig32.exe":  # its record: <prefix>.mem, the prefix its second argument
            Path(f"{command[2]}.mem").write_bytes(b"")
        return subprocess.CompletedProcess(command, 0, "", "")

    def run_log_run(self, command, log, **kw):
        self.events.append(f"start {Path(command[0]).name}")
        return 0, "", ""

    def main(self, *argv: str) -> int:
        co = self.compare_orig
        with mock.patch.object(co, "OUT", self.tmp), mock.patch.object(co.toolchain, "run_tool", lambda *a, **kw: ""), \
                mock.patch.object(co.subprocess, "run", self.subprocess_run), mock.patch.object(co.run_log, "run", self.run_log_run), \
                mock.patch.object(co.live_lock, "acquire", self.acquire), \
                mock.patch.object(co.live_lock, "checkout_lock", lambda *a, **kw: mock.MagicMock()), \
                mock.patch.object(sys, "argv", ["compare_orig.py", *argv]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return co.main()

    def test_entry_runs_inside_the_slot(self):
        self.assertEqual(self.main("--entry"), 1)  # live.exe "wrote no record"
        self.assertEqual(self.events, ["acquire orig32.exe, then live.exe (compare_orig.py --entry)", "start orig32.exe",
                                       "start live.exe", "release"])

    def test_the_dll_entry_comparison_runs_inside_the_slot(self):
        self.main()
        self.assertEqual(self.events[:3], ["acquire orig32.exe, then live.exe (compare_orig.py)", "start orig32.exe", "start live.exe"])

    def test_repeat_runs_orig32_twice_inside_the_slot(self):
        """--repeat: orig32's threads form twice, each with its own empty profile folder; no live.exe."""
        commands = []

        def subprocess_run(command, **kw):
            commands.append(command)
            self.events.append(f"start {Path(command[0]).name}")
            return subprocess.CompletedProcess(command, 0, "", "")

        with mock.patch.object(self, "subprocess_run", subprocess_run):
            self.assertEqual(self.main("--repeat", "100e8e69"), 1)  # the stand-in writes no .trace: "a run wrote no record"
        self.assertEqual(self.events, ["acquire orig32.exe, twice (compare_orig.py --repeat)", "start orig32.exe",
                                       "start orig32.exe", "release"])
        self.assertEqual([c[3:] for c in commands], [["100e8e69", str(self.tmp / "orig_repeat1_profile"), "threads"],
                                                     ["100e8e69", str(self.tmp / "orig_repeat2_profile"), "threads"]])

    def test_a_layered_live_exe_is_run_from_a_path_without_one(self):
        """While Windows gives OUT/live.exe's path a compatibility layer, both comparisons run hard links of live.exe and
        lifted.dll in OUT/unlayered/ (the layer adds __COMPAT_LAYER to the environment: one HeapAlloc more)."""
        (self.tmp / "live.exe").write_bytes(b"MZ live")
        (self.tmp / "lifted.dll").write_bytes(b"MZ lifted")
        started, read = [], []

        def run_log_run(command, log, **kw):
            started.append(Path(command[0]))
            return 0, "", ""

        def compat_layer(exe):
            read.append((Path(exe).parent.name, self.events[-1] if self.events else None))
            return r"HKCU AppCompatFlags\Layers: HIGHDPIAWARE" if Path(exe) == self.tmp / "live.exe" else ""

        with mock.patch.object(self.compare_orig.run_log, "compat_layer", compat_layer):
            for argv in (("--entry",), ()):
                with mock.patch.object(self, "run_log_run", run_log_run):
                    self.main(*argv)
        unlayered = self.tmp / "unlayered"
        self.assertEqual(started, [unlayered / "live.exe"] * 2)
        self.assertEqual({p.name: p.read_bytes() for p in unlayered.iterdir()}, {"live.exe": b"MZ live", "lifted.dll": b"MZ lifted"})
        self.assertTrue(all(why and why.startswith("acquire") for _, why in read[::3]), read)  # read in the slot
        with mock.patch.object(self.compare_orig.run_log, "compat_layer", lambda exe: ""), \
                mock.patch.object(self.compare_orig, "OUT", self.tmp):
            self.assertEqual(self.compare_orig.lifted_exe(), self.tmp / "live.exe")  # no layer: live.exe itself


class RepeatHelpersTest(unittest.TestCase):
    """compare_orig.py --repeat's helpers on records of the shape orig32 writes. The import slots and return addresses
    are the image's and the measured runs': each thread the DLL starts calls GetLastError from 0x116c106e, then
    HeapAlloc from 0x116ab77b; the engine allocator's VirtualAlloc returns to 0x10123fbb, a C runtime lock's
    EnterCriticalSection to 0x116a24f2."""

    GET_LAST_ERROR, HEAP_ALLOC, VIRTUAL_ALLOC, ENTER = 0x172F1D8, 0x172F0E8, 0x172F23C, 0x172F1F0
    NAMES = {GET_LAST_ERROR: "KERNEL32.dll!GetLastError", HEAP_ALLOC: "KERNEL32.dll!HeapAlloc",
             VIRTUAL_ALLOC: "KERNEL32.dll!VirtualAlloc", ENTER: "KERNEL32.dll!EnterCriticalSection"}

    def setUp(self):
        try:
            import compare_orig
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"compare_orig does not import: {error}")
        self.co = compare_orig
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_thread_calls_are_read_by_ordinal_in_order(self):
        path = self.tmp / "orig_repeat1.threads"
        rows = [(2, self.GET_LAST_ERROR, 0x116C106E), (1, self.GET_LAST_ERROR, 0x116C106E), (1, self.HEAP_ALLOC, 0x116AB77B)]
        path.write_bytes(b"".join(struct.pack("<III", *row) for row in rows))
        self.assertEqual(self.co.thread_calls(path), {1: [(self.GET_LAST_ERROR, 0x116C106E), (self.HEAP_ALLOC, 0x116AB77B)],
                                                      2: [(self.GET_LAST_ERROR, 0x116C106E)]})
        self.assertEqual(self.co.thread_calls(self.tmp / "none.threads"), {})

    def test_threads_are_compared_by_ordinal(self):
        first = (self.GET_LAST_ERROR, 0x116C106E)
        a = {1: [first, (self.HEAP_ALLOC, 0x116AB77B)], 2: [first]}
        b = {1: [first], 2: [first]}
        out = self.co.compare_threads(a, b, self.NAMES)
        self.assertIsNone(out[2]["first_difference"])
        self.assertEqual(out[1], {"calls": [2, 1], "first_difference": 1, "at": ["KERNEL32.dll!HeapAlloc from 116ab77b", "(end)"]})

    def test_the_allocator_call_is_left_out(self):
        """Only the VirtualAlloc calls returning to 0x10123fbb: the main thread's others return to 0x10123ed8."""
        trace = array.array("I", [self.ENTER, 0x116A24F2, self.VIRTUAL_ALLOC, 0x10123FBB, self.VIRTUAL_ALLOC, 0x10123ED8])
        self.assertEqual(self.co.without_call(trace, self.NAMES, self.co.ALLOCATOR_CALL),
                         [(self.ENTER, 0x116A24F2), (self.VIRTUAL_ALLOC, 0x10123ED8)])


class RecordedResultsTest(unittest.TestCase):
    """The imports whose results orig32.c and live_main.c record (<record>.results, compare_orig.import_results) are
    the same list on both sides."""

    def test_the_results_lists_match(self):
        lists = [re.findall(r'static const char \*const RESULTS\[\] = \{([^}]*)\}', (ROOT / "port" / "lifted_live" / name)
                            .read_text(encoding="utf-8")) for name in ("orig32.c", "live_main.c")]
        self.assertEqual([len(found) for found in lists], [1, 1])
        self.assertEqual(lists[0], lists[1])


class StoredResultsTest(unittest.TestCase):
    """compare_orig's rules for what an import returned: in the writable sections only at the addresses the code stores
    a result at (STORED_RESULTS, TIME_US), the result of the last call that stores there; in the VirtualAlloc regions
    only a result of a call from a site IMPORT_SITES names. The import slots are the image's (0x1172f278
    CreateSemaphoreA, 0x1172f2c4 TlsAlloc, 0x1172f7c0 timeGetTime); the calls are the main thread's, in the order of
    compare_orig.py --entry 1169b63d's record (timeGetTime returning to 0x112dca04, 0x112e2cb6 and 0x112dcafd, TlsAlloc
    to 0x112e1863 and 0x112e186a, CreateSemaphoreA to 0x100f12d7 and 0x101144f0), with that record's values."""

    CREATE_SEMAPHORE, TLS_ALLOC, TIME = 0x172F278, 0x172F2C4, 0x172F7C0
    NAMES = {CREATE_SEMAPHORE: "KERNEL32.dll!CreateSemaphoreA", TLS_ALLOC: "KERNEL32.dll!TlsAlloc", TIME: "WINMM.dll!timeGetTime"}
    CALLS = [(TIME, 0x112DCA04), (TIME, 0x112E2CB6), (TIME, 0x112DCAFD), (TLS_ALLOC, 0x112E1863), (TLS_ALLOC, 0x112E186A),
             (CREATE_SEMAPHORE, 0x100F12D7), (CREATE_SEMAPHORE, 0x101144F0)]
    ORIGINAL = [0x01824919, 0x01824919, 0x01824919, 0x17, 0x18, 0x3D0, 0x3D4]
    LIFTED = [0x01824E1A, 0x01824E1B, 0x01824E1B, 0x3, 0x4, 0x340, 0x34C]
    TLS_INDEX = 0x12125644  # not in the regions below

    def setUp(self):
        try:
            import compare_orig
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"compare_orig does not import: {error}")
        self.co = compare_orig
        self.trace = array.array("I", [w for call in self.CALLS for w in call])

    def sections(self, values: dict[int, int]) -> dict:
        """A record of the writable sections from 0x11af4230 and from 0x12031ad0, the dwords not given 0."""
        regions = []
        for start, count in ((0x11AF4230, 1), (0x12031AD0, 12)):
            words = array.array("I", [values.get(start + 4 * k, 0) for k in range(count)])
            regions.append((start - self.co.PREFERRED, words, bytes(count), bytes(count)))
        return {"base": self.co.PREFERRED, "result": 0, "ids": set(), "sections": regions}

    def compare(self, orig: dict, lifted: dict, same: int | None = None, lifted_trace=None) -> dict:
        calls = (self.trace, lifted_trace or self.trace, dict(enumerate(self.ORIGINAL)), dict(enumerate(self.LIFTED)),
                 len(self.CALLS) if same is None else same, self.NAMES)
        env = self.co.environment(self.TLS_INDEX, calls)
        with contextlib.redirect_stdout(io.StringIO()):
            return self.co.compare_memory("sections", self.sections(orig), self.sections(lifted), (set(), set()),
                                          self.co.PREFERRED, ((0, 0), env, 10.0))

    def as_recorded(self, side: list[int]) -> dict[int, int]:
        us = side[1] * 1000
        return {0x11AF4230: side[6], 0x12031AD0: side[3], 0x12031AD4: side[4], 0x12031AE8: us & 0xFFFFFFFF,
                0x12031AEC: us >> 32, 0x12031AF0: side[0], 0x12031AF4: side[2]}

    def test_the_stored_results_are_explained_by_the_call_that_stored_them(self):
        out = self.compare(self.as_recorded(self.ORIGINAL), self.as_recorded(self.LIFTED))
        self.assertEqual((out["different"], out["environment_answer"]), (0, 6))  # the qword's high halves are the same
        what = {e["address"]: e["what"] for e in out["explained_last"]}
        self.assertTrue(what["12031af4"].endswith("; call 2"), what["12031af4"])  # the call returning to 0x112dcafd
        self.assertTrue(what["12031af0"].endswith("; call 0"))
        self.assertTrue(what["12031ae8"].endswith("; call 1"))
        self.assertTrue(what["11af4230"].endswith("; call 6"))

    def test_an_earlier_call_s_result_is_a_difference(self):
        """0x12031af4 holding the result of the call returning to 0x112dca04 (stored at 0x112dca12) while a later call
        returning to 0x112dcafd was made: a store at 0x112dcec7 lost. The original's two calls returned the same."""
        lifted = {**self.as_recorded(self.LIFTED), 0x12031AF4: self.LIFTED[0]}
        out = self.compare(self.as_recorded(self.ORIGINAL), lifted)
        self.assertEqual(out["different"], 1)
        self.assertEqual(out["first_runs"][0]["address"], "12031af4")

    def test_a_result_pair_at_another_address_is_a_difference(self):
        """TlsAlloc's pair (0x17, 3) at a dword no instruction stores a TlsAlloc result to."""
        out = self.compare({0x12031AD8: 0x17}, {0x12031AD8: 0x3})
        self.assertEqual((out["different"], out["first_runs"][0]["address"]), (1, "12031ad8"))

    def test_a_call_past_the_common_part_explains_nothing(self):
        """The last TlsAlloc returning to 0x112e1863 is not in the part of the two call records that is the same."""
        out = self.compare({0x12031AD0: 0x17}, {0x12031AD0: 0x3}, same=3)
        self.assertEqual(out["different"], 1)
        later = array.array("I", [*self.trace, self.TLS_ALLOC, 0x112E1863])  # the lifted run called it once more
        out = self.compare({0x12031AD0: 0x17}, {0x12031AD0: 0x3}, lifted_trace=later)
        self.assertEqual(out["different"], 1)

    def test_the_allocations_take_only_the_named_sites_results(self):
        results = self.co.import_results(self.trace, dict(enumerate(self.ORIGINAL)), dict(enumerate(self.LIFTED)), self.NAMES,
                                         len(self.CALLS))
        self.assertEqual(results, {(0x3D0, 0x340): [("KERNEL32.dll!CreateSemaphoreA", 0x100F12D7, 5)]})
        region = lambda *words: {"base": self.co.PREFERRED, "result": 0, "ids": set(),
                                 "sections": [(0x0AC628A4, array.array("I", words), bytes(len(words)), bytes(len(words)))]}
        with contextlib.redirect_stdout(io.StringIO()):
            out = self.co.compare_memory("regions", region(0x3D0, 0x17, 0x3D4), region(0x340, 0x3, 0x34C), (set(), set()), 0,
                                         results=results)
        self.assertEqual((out["import_result"], out["different"]), (1, 2))
        self.assertEqual(out["explained_last"][0]["address"], "0ac628a4")

    def test_compare_records_gives_the_value_rule_to_the_allocations_only(self):
        """The start-up and --entry comparisons alike: a result pair at a section address no entry names is a
        difference, in the VirtualAlloc regions a named site's result is explained."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        image = bytearray(0x400)  # only what compare_records reads of the image's headers
        struct.pack_into("<I", image, 0x3C, 0x80)
        struct.pack_into("<I", image, 0x80 + 24 + 96 + 8 * 9, 0x200)  # TLS directory
        struct.pack_into("<I", image, 0x80 + 24 + 96 + 8 * 10, 0x300)  # load configuration
        struct.pack_into("<I", image, 0x200 + 8, self.TLS_INDEX)  # AddressOfIndex
        struct.pack_into("<I", image, 0x300 + 60, 0x119EBDA4)  # SecurityCookie
        (tmp / "image.bin").write_bytes(bytes(image))
        region = lambda word: {"base": self.co.PREFERRED, "result": 0, "ids": set(),
                               "sections": [(0x0AC628A4, array.array("I", [word]), bytes(1), bytes(1))]}
        mems = {"orig.mem": self.sections({0x12031AD8: 0x17}), "lifted.mem": self.sections({0x12031AD8: 0x3}),
                "orig.heap": region(0x3D0), "lifted.heap": region(0x340)}
        with mock.patch.object(self.co, "read_mem", lambda path: mems[path.name]), \
                mock.patch.object(self.co, "read_trace", lambda path: self.trace), \
                mock.patch.object(self.co, "read_results", lambda path: dict(enumerate(self.ORIGINAL if path.name.startswith("orig")
                                                                                      else self.LIFTED))), \
                mock.patch.object(self.co, "import_names", lambda image: self.NAMES), contextlib.redirect_stdout(io.StringIO()):
            result = self.co.compare_records(tmp, 10.0)
        self.assertNotIn("import_result", result["memory"])
        self.assertEqual((result["memory"]["different"], result["memory"]["first_runs"][0]["address"]), (1, "12031ad8"))
        self.assertEqual((result["engine_heap"]["import_result"], result["engine_heap"]["different"]), (1, 0))


class LockCoverageTest(unittest.TestCase):
    """Every function in scripts/lift/*.py that starts live.exe, orig32.exe or live_profile.exe (it names one and starts
    a process with subprocess or run_log) takes the live-run slot itself (live_lock.acquire), or is listed here with
    the reason it need not."""

    LAUNCH = {("subprocess", name) for name in ("run", "Popen", "call", "check_call", "check_output")} | {("run_log", "run")}
    RUNNERS = ("live.exe", "orig32.exe", "live_profile.exe")
    ALLOWED: dict[str, str] = {}

    def units(self, tree: ast.Module):
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield node.name, node
            elif isinstance(node, ast.ClassDef):
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        yield f"{node.name}.{sub.name}", sub

    @staticmethod
    def call_of(node, pairs) -> bool:
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                and (node.func.value.id, node.func.attr) in pairs)

    def launchers(self) -> dict[str, bool]:
        """file:function -> whether it calls live_lock.acquire, for each function that starts a runner."""
        found = {}
        for path in sorted(LIFT.glob("*.py")):
            for name, fn in self.units(ast.parse(path.read_text(encoding="utf-8"))):
                nodes = list(ast.walk(fn))
                names = any(isinstance(n, ast.Constant) and isinstance(n.value, str)  # a path whose file is a runner
                            and re.split(r"[\\/ ]", n.value)[-1].lower() in self.RUNNERS for n in nodes)
                names = names or any(isinstance(n, ast.arg) and "orig32" in n.arg for n in nodes)
                if names and any(self.call_of(n, self.LAUNCH) for n in nodes):
                    found[f"{path.name}:{name}"] = any(self.call_of(n, {("live_lock", "acquire")}) for n in nodes)
        return found

    def test_every_launcher_takes_the_slot(self):
        found = self.launchers()
        self.assertEqual(sorted(k for k, takes in found.items() if not takes and k not in self.ALLOWED), [])
        self.assertEqual(sorted(k for k in self.ALLOWED if k not in found), [])  # no stale entries
        for known in ("build_live.py:run_live", "compare_orig.py:run_entry", "compare_orig.py:main", "profile_live.py:main",
                      "battle_ticks.py:run"):
            self.assertIn(known, found)  # the scan sees the launchers there are

    def test_only_the_ordinary_launchers_can_take_a_shared_slot(self):
        """live_lock.acquire is exclusive unless exclusive= says otherwise: only build_live.py --run, battle_ticks.py
        run (and session.py run through it) and live_lock.py run pass it, each its --exclusive option's value. The
        others (gate.py, compare_orig.py, profile_live.py, run_original.py, watch_lifted.py) take the machine."""
        passing, exclusive_sites = {}, []
        for path in sorted(LIFT.glob("*.py")):
            for name, fn in self.units(ast.parse(path.read_text(encoding="utf-8"))):
                for node in ast.walk(fn):
                    own = path.name == "live_lock.py" and isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                        and node.func.id == "acquire"  # live_lock.py's run verb calls its own acquire
                    if own or self.call_of(node, {("live_lock", "acquire")}):
                        given = [k for k in node.keywords if k.arg == "exclusive"]
                        if given:
                            passing[f"{path.name}:{name}"] = ast.unparse(given[0].value)
                        else:
                            exclusive_sites.append(f"{path.name}:{name}")
        self.assertEqual(passing, {"battle_ticks.py:run": "getattr(args, 'exclusive', False)", "build_live.py:run_live": "exclusive",
                                   "live_lock.py:main": "args.exclusive"})
        for known in ("gate.py:step_run", "gate.py:step_startup", "gate.py:selftest", "compare_orig.py:main", "profile_live.py:main",
                      "run_original.py:Launch.go", "watch_lifted.py:watched_run"):
            self.assertIn(known, exclusive_sites)


class StallTest(unittest.TestCase):
    """run_log.run(stall=...): no line for that long calls on_stall once with the pid, ends the run, raises Stalled."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.log = self.tmp / "last_run.txt"

    def test_a_silent_child_is_dumped_once_and_ended(self):
        calls: list[int] = []
        t0 = time.monotonic()
        with self.assertRaises(run_log.Stalled) as caught:
            run_log.run([sys.executable, "-c", "import os, time; print(os.getpid(), flush=True); time.sleep(60)"], self.log,
                        stall=2, on_stall=calls.append)
        took = time.monotonic() - t0
        pid = int(read(self.log).split()[0])
        self.assertEqual(calls, [pid])
        self.assertFalse(alive(pid))
        self.assertTrue(2 <= took < 30, took)
        self.assertEqual((caught.exception.out, caught.exception.seconds), (f"{pid}\n", 2))

    def test_a_child_that_keeps_printing_is_not_stalled(self):
        code, out, _ = run_log.run([sys.executable, "-c", "import time\nfor k in range(8):\n    print(k, flush=True)\n    time.sleep(0.5)"],
                                   self.log, stall=2, on_stall=lambda pid: self.fail("stalled"))
        self.assertEqual((code, out.split()), (0, [str(k) for k in range(8)]))


# The memory lines of the gate's battle run at f9c5eb0 (2026-12-01, lane m-mem; its last_run.txt, sha256 d8f21d0d...):
# the three [memory] lines, then the report's from "guest virtual memory:" to "host process:".
MEMORY_LOG = "\n".join([
    "[memory] menu (the game's TIME TO FIRST FRAME line): guest 1144.4 MiB reserved, 1143.2 MiB committed; 2951.5 MiB of "
    "4095.8 MiB free, the largest free run 1436.9 MiB; runner heap 32.4 MiB carved of 240.0 MiB (32.4 MiB at most), 31.8 MiB "
    "held; Direct3D shadows 29.4 MiB; file views 27890, 1282.8 MiB copied, 858 ms in MapViewOfFile(Ex) under g_lock",
    "REACHED: guest address 101857d0, first at 306.390 s, thread 6128",
    "[memory] probe 101857d0: guest 1309.2 MiB reserved, 1308.0 MiB committed; 2786.7 MiB of 4095.8 MiB free, the largest "
    "free run 1532.6 MiB; runner heap 90.8 MiB carved of 240.0 MiB (92.8 MiB at most), 89.7 MiB held; Direct3D shadows "
    "86.5 MiB; file views 40901, 2791.5 MiB copied, 1795 ms in MapViewOfFile(Ex) under g_lock",
    "REACHED: guest address 1018583f, first at 307.447 s, thread 6128",
    "[memory] probe 1018583f: guest 1307.8 MiB reserved, 1306.6 MiB committed; 2788.0 MiB of 4095.8 MiB free, the largest "
    "free run 1532.6 MiB; runner heap 91.0 MiB carved of 240.0 MiB (92.8 MiB at most), 89.9 MiB held; Direct3D shadows "
    "86.5 MiB; file views 40930, 2793.1 MiB copied, 1800 ms in MapViewOfFile(Ex) under g_lock",
    "guest virtual memory:         1305 MiB reserved, 1304 MiB committed",
    "guest virtual memory peak:    1524 MiB reserved, 1320 MiB committed (the most at any time)",
    "guest address space free:     2790.2 MiB of 4095.8 MiB (00010000-fffe0000), the largest free run 1532.6 MiB",
    "runner heap:                  92.1 MiB carved of 240.0 MiB (60000000-6f000000): 2.4 MiB in classes from the bottom, "
    "89.7 MiB in whole pages from the top; 94.0 MiB carved at most, 146.0 MiB never carved; 90.9 MiB held at the end, "
    "92.9 MiB at most",
    "runner heap pages:            57 blocks in use 89.5 MiB, 2 free runs 0.2 MiB (blocks over 65536 bytes with the header)",
    "runner heap blocks:           2^4 6624 in use, 1 free; 2^5 1040 in use, 2 free; 2^6 114 in use, 1 free; 2^7 39 in "
    "use, 1 free; 2^8 20 in use, 3 free; 2^9 4 in use, 1 free; 2^10 36 in use, 4 free; 2^11 16 in use, 2 free; 2^12 5 in "
    "use, 2 free; 2^13 10 in use, 1 free; 2^14 94 in use, 2 free; 2^15 13 in use, 2 free; 2^16 0 in use, 1 free",
    "runner heap free lists:       0.2 MiB in 23 blocks of the classes, 0.2 MiB in 2 runs of pages",
    "Direct3D shadows:             203 mirrors 87.5 MiB, at most 87.5 MiB; maps' own 0.0 MiB, at most 18.0 MiB",
    "file views:                   41009 mapped, 2796.5 MiB copied in 1682 ms; MapViewOfFile(Ex) 1815 ms in all, under "
    "g_lock; 0.0 MiB mapped at the end, 11.8 MiB at most",
    "host process:                 3895.5 MiB committed, at most 3958.6 MiB; working set at most 1750.9 MiB",
]) + "\n"


class MemoryStatusTest(unittest.TestCase):
    """build_live.py's status.json "memory": the report's memory figures and the [memory] lines by where they were
    printed, read from MEMORY_LOG."""

    def setUp(self):
        try:
            import build_live
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"build_live does not import: {error}")
        self.build_live = build_live

    def test_the_report_figures(self):
        memory = self.build_live.memory_status(MEMORY_LOG)
        self.assertEqual({key: value for key, value in memory.items() if key != "at"}, {
            "guest_reserved_mib": 1305.0, "guest_committed_mib": 1304.0, "guest_reserved_peak_mib": 1524.0,
            "guest_committed_peak_mib": 1320.0, "guest_free_mib": 2790.2, "guest_largest_free_mib": 1532.6,
            "runner_heap_carved_mib": 92.1, "runner_heap_carved_peak_mib": 94.0, "runner_heap_held_peak_mib": 92.9,
            "runner_heap_parked_mib": 0.2, "runner_heap_free_pages_mib": 0.2, "d3d_mirrors_peak_mib": 87.5,
            "d3d_maps_peak_mib": 18.0, "file_views": 41009, "file_view_copy_ms": 1682, "file_view_shim_ms": 1815,
            "host_committed_peak_mib": 3958.6})

    def test_the_memory_lines_by_place(self):
        at = self.build_live.memory_status(MEMORY_LOG)["at"]
        self.assertEqual(list(at), ["menu", "101857d0", "1018583f"])
        self.assertEqual(at["1018583f"], {
            "reserved_mib": 1307.8, "committed_mib": 1306.6, "free_mib": 2788.0, "largest_free_mib": 1532.6,
            "heap_carved_mib": 91.0, "heap_carved_peak_mib": 92.8, "heap_held_mib": 89.9, "d3d_shadows_mib": 86.5,
            "file_views": 40930, "file_views_copied_mib": 2793.1, "file_view_ms": 1800})
        self.assertEqual((at["menu"]["heap_carved_mib"], at["101857d0"]["free_mib"]), (32.4, 2786.7))

    def test_a_log_without_them(self):
        memory = self.build_live.memory_status("REACHED: DLL entry returned 1\n")
        self.assertEqual(memory.pop("at"), {})
        self.assertEqual(set(memory.values()), {None})

    def test_write_status_keeps_them(self):
        out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        with mock.patch.object(self.build_live, "OUT", out):
            self.build_live.write_status(MEMORY_LOG, {"display_mode_before": DESKTOP, "display_mode_after": DESKTOP})
        status = json.loads(read(out / "status.json"))
        self.assertEqual(status["memory"], self.build_live.memory_status(MEMORY_LOG))
        self.assertEqual(status["reached"], ["guest address 101857d0, first at 306.390 s, thread 6128",
                                             "guest address 1018583f, first at 307.447 s, thread 6128"])


class LockWaitOptionTest(unittest.TestCase):
    """--lock-wait: build_live.py and gate.py hand the limit to the locks and exit 3 when it passes."""

    def test_build_live(self):
        """... and a launcher that gets no slot leaves the last run's files alone (OUT a temporary folder here)."""
        try:
            import build_live
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"build_live does not import: {error}")
        asked = []
        out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        (out / "stall_dump.txt").write_text("== dump 1 of 3\n", encoding="utf-8")

        def busy(what, timeout=None, **kw):
            asked.append(timeout)
            raise TimeoutError("no live-run slot free within 7.0 s; held by\n  slot 0: pid 1, a run")

        with mock.patch.object(build_live, "OUT", out), mock.patch.object(build_live, "build_exe", lambda: None), \
                mock.patch.object(build_live.live_lock, "acquire", busy), \
                mock.patch.object(build_live.live_lock, "checkout_lock", lambda what, **kw: asked.append(kw) or mock.MagicMock()), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(build_live.main(["--exe-only", "--run", "--lock-wait", "7"]), 3)
        self.assertEqual(asked, [{"timeout": 7.0}, 7.0])
        self.assertIn("held by\n  slot 0: pid 1, a run", err.getvalue())
        self.assertEqual(read(out / "stall_dump.txt"), "== dump 1 of 3\n")  # the stalled run's dump outlives a wait
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["stall_dump.txt"])

    def test_build_live_s_slot_mode(self):
        """build_live.py --run takes a shared slot; --exclusive and --record the machine (every slot)."""
        try:
            import build_live
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"build_live does not import: {error}")
        modes = []
        out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)

        def busy(what, timeout=None, exclusive=True, **kw):
            modes.append(exclusive)
            raise TimeoutError("no live-run slot free within 1.0 s")

        with mock.patch.object(build_live, "OUT", out), mock.patch.object(build_live, "build_exe", lambda: None), \
                mock.patch.object(build_live.live_lock, "acquire", busy), \
                mock.patch.object(build_live.live_lock, "checkout_lock", lambda what, **kw: mock.MagicMock()), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            for extra in ([], ["--exclusive"], ["--record"]):
                self.assertEqual(build_live.main(["--exe-only", "--run", "--lock-wait", "1", *extra]), 3)
            with self.assertRaises(SystemExit):
                build_live.main(["--exe-only", "--exclusive"])  # not without --run
        self.assertEqual(modes, [False, True, True])

    def test_gate(self):
        import gate

        def busy(what, timeout=None, **kw):
            raise TimeoutError(f"the lock of checkout X is not free within {timeout} s; held by pid 1")

        with mock.patch.object(gate.live_lock, "checkout_lock", busy), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(gate.main(["--quick", "--lock-wait", "1.5"]), 3)
        self.assertIn("not free within 1.5 s; held by pid 1", out.getvalue())


class RunLiveTest(unittest.TestCase):
    """build_live.run_live with the slot, the registry and live.exe replaced (OUT a temporary folder): live.exe's
    compatibility layer is read in the slot just before live.exe starts, which is what status.json records, and again
    when it has ended; an earlier run's stall_dump.txt is removed only once the slot is held. gate.py's start-up step
    likewise."""

    def setUp(self):
        try:
            import build_live
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"build_live does not import: {error}")
        self.build_live = build_live
        self.out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.out, ignore_errors=True)
        (self.out / "stall_dump.txt").write_text("an earlier run's dump\n", encoding="utf-8")
        self.events: list = []

    def acquire(self, what, timeout=None, **kw):
        self.events.append("acquire")
        return FakeSlot(self.events)

    def run_live(self, layers: list[str], modes: tuple[str, str] = (DESKTOP, DESKTOP)):
        values, readings = iter(layers), iter(modes)

        def compat_layer(exe):
            self.events.append(f"layer of {Path(exe).name}")
            return next(values)

        def desktop_modes():
            self.events.append("display mode")
            return next(readings)

        def run(command, log, **kw):
            kept = (self.out / "stall_dump.txt").exists()
            self.events.append(f"start {Path(command[0]).name}, earlier stall dump {'kept' if kept else 'removed'}")
            self.command, self.cov_kept = command, (self.out / "live_cov.txt").exists()
            return 0, "out\n", "err\n"

        bl, printed = self.build_live, io.StringIO()
        with mock.patch.object(bl, "OUT", self.out), mock.patch.object(bl.live_lock, "acquire", self.acquire), \
                mock.patch.object(bl.run_log, "compat_layer", compat_layer), mock.patch.object(bl.run_log, "run", run), \
                mock.patch.object(bl.run_log, "desktop_modes", desktop_modes), contextlib.redirect_stdout(printed):
            result = bl.run_live(["--max-frames", "1"])
        return result, printed.getvalue()

    def test_the_layer_the_run_started_with_is_the_recorded_one(self):
        """As in a run of 2026-11-30: no layer when live.exe started, HIGHDPIAWARE for its path by the time it ended."""
        layer = r"HKCU AppCompatFlags\Layers: HIGHDPIAWARE"
        (code, text, layers), printed = self.run_live(["", layer])
        self.assertEqual((code, text), (0, "out\nerr\n"))
        self.assertEqual(self.events, ["acquire", "layer of live.exe", "display mode", "start live.exe, earlier stall dump removed",
                                       "layer of live.exe", "display mode", "release"])
        self.assertEqual(layers, {"compat_layer": "none", "compat_layer_at_end": layer, "display_mode_before": DESKTOP,
                                  "display_mode_after": DESKTOP, "live_slot": "shared"})
        self.assertIn(f"launcher: compatibility layer of {self.out / 'live.exe'}: none; ", printed)
        self.assertIn(f"changed during the run: none when it started, {layer} when it ended", printed)
        self.assertIn(f"launcher: display mode before the run: {DESKTOP}\n", printed)
        self.assertIn(f"launcher: display mode after the run: {DESKTOP}\n", printed)

    def test_behind_passes_no_right_and_says_so(self):
        """--behind: run_log.behind in place of allow_foreground (no started callback), its line printed and returned."""
        kept: dict = {}

        @contextlib.contextmanager
        def behind():
            self.events.append("behind")
            yield "launcher: the right to take the foreground window is not passed on (--behind); a test"
            self.events.append("behind ended")

        def run(command, log, **kw):
            kept.update(kw)
            self.events.append("start live.exe")
            return 0, "", ""

        bl, printed = self.build_live, io.StringIO()
        with mock.patch.object(bl, "OUT", self.out), mock.patch.object(bl.live_lock, "acquire", self.acquire), \
                mock.patch.object(bl.run_log, "compat_layer", lambda exe: ""), mock.patch.object(bl.run_log, "run", run), \
                mock.patch.object(bl.run_log, "desktop_modes", lambda: DESKTOP), mock.patch.object(bl.run_log, "behind", behind), \
                contextlib.redirect_stdout(printed):
            _, _, layers = bl.run_live(["--front", "0"], behind=True)
        self.assertIsNone(kept["started"])
        self.assertEqual(self.events, ["acquire", "behind", "start live.exe", "behind ended", "release"])
        self.assertEqual(layers["foreground"], "launcher: the right to take the foreground window is not passed on (--behind); a test")
        self.assertIn("(--behind); a test\n", printed.getvalue())

    def test_a_layer_that_stays_is_not_remarked(self):
        layer = r"HKCU AppCompatFlags\Layers: HIGHDPIAWARE"
        (_, _, layers), printed = self.run_live([layer, layer])
        self.assertEqual(layers, {"compat_layer": layer, "compat_layer_at_end": layer, "display_mode_before": DESKTOP,
                                  "display_mode_after": DESKTOP, "live_slot": "shared"})
        self.assertIn(f"{layer}; ", printed)
        self.assertNotIn("changed during the run", printed)

    def test_the_display_mode_is_read_in_the_slot_before_and_after(self):
        """As the run of 2026-11-30 22:11 left it while it lasted: the readings differ when the run switched the mode."""
        (_, _, layers), printed = self.run_live(["", ""], (DESKTOP, OTHER))
        self.assertEqual((layers["display_mode_before"], layers["display_mode_after"]), (DESKTOP, OTHER))
        self.assertEqual(self.build_live.run_log.display_mode_change("", DESKTOP, OTHER),
                         f"the launcher read {DESKTOP} before the run and {OTHER} after it")

    def test_the_run_writes_its_coverage_file_in_place_of_an_earlier_one(self):
        """live.exe --cov-out: what live_verify.py live-gaps reads; an earlier run's file is gone once the slot is held."""
        (self.out / "live_cov.txt").write_text("an earlier run's coverage\n", encoding="utf-8")
        self.run_live(["", ""])
        at = [str(a) for a in self.command].index("--cov-out")
        self.assertEqual(Path(self.command[at + 1]), self.out / "live_cov.txt")
        self.assertFalse(self.cov_kept)

    def test_no_slot_no_change(self):
        def busy(what, timeout=None, **kw):
            raise TimeoutError("no live-run slot free within 1 s")

        (self.out / "live_cov.txt").write_text("an earlier run's coverage\n", encoding="utf-8")
        with mock.patch.object(self.build_live, "OUT", self.out), mock.patch.object(self.build_live.live_lock, "acquire", busy), \
                mock.patch.object(self.build_live.run_log, "compat_layer", lambda exe: self.fail("read without a slot")):
            with self.assertRaises(TimeoutError):
                self.build_live.run_live([], lock_wait=1)
        self.assertEqual(read(self.out / "stall_dump.txt"), "an earlier run's dump\n")
        self.assertEqual(read(self.out / "live_cov.txt"), "an earlier run's coverage\n")

    def test_gate_start_up_does_the_same(self):
        """gate.py's start-up step: the layer it reports and the removal of the last verify_init.json are in its slot."""
        import gate
        fresh = self.out / "verify_init.json"
        fresh.write_text("{}\n", encoding="utf-8")

        def compat_layer(exe):
            self.events.append(f"layer, last result {'kept' if fresh.exists() else 'removed'}")
            return ""

        def command(*args):
            self.events.append(f"start {Path(args[0]).name}")
            return False, "compare_orig.py failed"

        def busy(what, timeout=None, **kw):
            raise TimeoutError("no live-run slot free within 1 s")

        with mock.patch.object(gate, "FRESH_STARTUP", fresh), mock.patch.object(gate, "compat_layer", compat_layer), \
                mock.patch.object(gate, "command", command):
            with mock.patch.object(gate.live_lock, "acquire", busy), self.assertRaises(TimeoutError):
                gate.step_startup(False)
            self.assertEqual((self.events, read(fresh)), ([], "{}\n"))
            with mock.patch.object(gate.live_lock, "acquire", self.acquire):
                self.assertEqual(gate.step_startup(False), (False, "compare_orig.py failed"))
        self.assertEqual(self.events, ["acquire", "layer, last result removed", "start compare_orig.py", "release"])


FPS_LOG = """image x, 1 lifted functions (0 in their atomic form), DLL entry 10000000
window: the game's window has the foreground (given by SetForegroundWindow after the game's own BringWindowToTop)
[fps] frames 1-50: 20.00 fps, run 100.000 s
[fps] frames 50-100: 20.00 fps, run 102.500 s
[stop-after] the log line "***  TIME TO FIRST FRAME: 101seconds" came at 103.000 s, frame 120: the run ends 15 s later
[fps] frames 100-150: 25.00 fps, run 104.500 s
[fps] frames 150-200: 25.00 fps, run 106.500 s
[fps] frames 200-250: 25.00 fps, run 108.500 s
[input] frame=240 msg=0x200 wp=0x0 lp=0x0 client=(1,1) of 2560x1440 screen=(1,1) taken at 100ed000
[fps] frames 250-300: 25.00 fps, run 110.500 s
REACHED: guest address 1018583f, first at 111.000 s, thread 7
[fps] frames 300-350: 5.00 fps, run 120.500 s
[fps] frames 350-400: 5.00 fps, run 130.500 s
[fps] frames 400-450: 5.00 fps, run 140.500 s
REACHED: saved screenshot X:\\shot.bmp (3840x2160 fmt=87) at frame 420
REACHED: stopped 15 s after the log line "***  TIME TO FIRST FRAME: 101seconds", 450 frames presented (--stop-after)
frames presented:             450, {occluded} of them answered DXGI_STATUS_OCCLUDED (the window's content not visible)
frames in the background:     {background} of them made while the game's window was not the foreground one
frame times:                  450 frames, median 40.00 ms, 95th percentile 200.00 ms (Present to Present)
client area:                  2560x1440 at the first Present, 2560x1440 at the end
guest:
***  TIME TO FIRST FRAME: 101seconds
"""
# live_input.c inp_front_text's line when Windows refused the game's window the foreground: a run of 2026-11-30
WINDOW_BEHIND = ("window: the foreground stays with a window of class \"SDL_app\" of bg3.exe: Windows refused the game's "
                 "window the foreground (SetForegroundWindow), so it is not active; this live.exe may not take the "
                 "foreground (it was not started from the foreground window, or its launcher did not pass it the right)")


def fps_log(occluded: int = 0, background: int = 0) -> str:
    return FPS_LOG.format(occluded=occluded, background=background)


class FpsReportTest(unittest.TestCase):
    """scripts/lift/fps_report.py on a made-up log in live.exe's format."""

    def setUp(self):
        import fps_report
        self.fps = fps_report

    def test_menu_and_battle_rates(self):
        lines, code = self.fps.report(fps_log())
        text = "\n".join(lines)
        self.assertEqual(code, 0, text)
        # menu: from frame 120 (the [stop-after] line) to the first scripted message (frame 240): points 150..200
        self.assertIn("menu: 25.00 fps over frames 150-200 (2.0 s, run 104.5-106.5 s)", text)
        self.assertIn("to the first scripted message (frame 240)", text)
        # battle: the [fps] lines after the probe: 350-450, 100 frames in 20 s
        self.assertIn("battle: 5.00 fps over frames 350-450 (20.0 s", text)
        self.assertIn("backbuffer: 3840x2160 (saved screenshots)", text)
        self.assertIn("client area: 2560x1440 at the first Present", text)
        self.assertIn("frame times: 450 frames, median 40.00 ms", text)
        self.assertIn("valid for timing", text)

    def test_occluded_presents_make_it_invalid(self):
        lines, code = self.fps.report(fps_log(occluded=3))
        self.assertEqual(code, 1)
        self.assertIn("NOT VALID FOR TIMING: 3 of 450 Presents", "\n".join(lines))
        lines, code = self.fps.report("[fps] frames 1-50: 20.00 fps, run 1.000 s\n")
        self.assertEqual(code, 1)
        self.assertIn("NOT VALID FOR TIMING: no \"frames presented\" line", "\n".join(lines))

    def test_presents_in_the_background_make_it_invalid(self):
        """A window behind another program's ran the menu at 30.00 fps, in front at 153.91 (two runs of 2026-11-30)."""
        lines, code = self.fps.report(fps_log(background=12))
        self.assertEqual(code, 1)
        self.assertIn("NOT VALID FOR TIMING: 12 of 450 Presents were made while the game's window was not the foreground one",
                      "\n".join(lines))
        lines, code = self.fps.report(fps_log())
        self.assertEqual(code, 0)
        self.assertIn("none answered DXGI_STATUS_OCCLUDED, none made in the background: valid for timing", "\n".join(lines))

    def test_a_run_with_a_shared_slot_is_not_valid(self):
        """Other runs may have shared the machine: its launcher's record beside the log says so (live_slot)."""
        lines, code = self.fps.report(fps_log(), live_slot="shared")
        self.assertEqual(code, 1)
        self.assertIn("NOT VALID FOR TIMING: the run had a shared live-run slot", "\n".join(lines))
        lines, code = self.fps.report(fps_log(), live_slot="exclusive")
        self.assertEqual(code, 0)
        self.assertIn("none made in the background, the machine to itself (every live-run slot): valid for timing", lines[-1])
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        log = tmp / "last_run.txt"
        log.write_text(fps_log(), encoding="utf-8", newline="\n")
        self.assertIsNone(self.fps.live_slot_of(log))  # no record beside it
        digest = hashlib.sha256(log.read_bytes()).hexdigest()
        (tmp / "status.json").write_text(json.dumps({"log_sha256": "0" * 64, "live_slot": "shared"}), encoding="utf-8")
        self.assertIsNone(self.fps.live_slot_of(log))  # another run's record
        (tmp / "summary.json").write_text(json.dumps({"log_sha256": digest, "live_slot": "shared"}), encoding="utf-8")
        self.assertEqual(self.fps.live_slot_of(log), "shared")
        (tmp / "status.json").write_text(json.dumps({"log_sha256": digest, "live_slot": "exclusive"}), encoding="utf-8")
        self.assertEqual(self.fps.live_slot_of(log), "exclusive")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.fps.main([str(log)]), 0)
        self.assertIn("the machine to itself", out.getvalue())

    def test_without_the_count_the_window_line_decides(self):
        """A log of a live.exe that does not count the Presents made in the background (before 2026-11-30)."""
        old = "\n".join(line for line in fps_log().splitlines() if not line.startswith("frames in the background:")) + "\n"
        lines, code = self.fps.report(old)
        self.assertEqual(code, 0, lines)  # the window had the foreground
        self.assertIn("none answered DXGI_STATUS_OCCLUDED: valid for timing", "\n".join(lines))
        behind = re.sub(r"(?m)^window: .*$", lambda m: "guest: no line end" + WINDOW_BEHIND, old)  # behind guest text too
        lines, code = self.fps.report(behind)
        self.assertEqual(code, 1)
        self.assertIn("NOT VALID FOR TIMING: the game's window did not get the foreground (\"window: the foreground stays "
                      "with a window of class \"SDL_app\" of bg3.exe", "\n".join(lines))

    def test_the_menu_frame_from_line_times(self):
        """Without a line that gives its frame, the first [fps] line that came after the game's line in line_times.tsv."""
        log = fps_log().replace("[stop-after]", "[note]")
        rows = [(100000, "out", "[fps] frames 1-50: 20.00 fps, run 100.000 s"), (102500, "out", "[fps] frames 50-100: 20.00 fps, run 102.500 s"),
                (103000, "err", "***  TIME TO FIRST FRAME: 101seconds"), (104500, "out", "[fps] frames 100-150: 25.00 fps, run 104.500 s")]
        times = "".join(f"{ms}\t{stream}\t{line}\n" for ms, stream, line in rows)
        text = "\n".join(self.fps.report(log, times)[0])
        self.assertIn("menu: 25.00 fps over frames 150-200", text)
        self.assertIn("(frame 150, the first [fps] line after it (line_times.tsv))", text)
        self.assertIn("menu: the frame of \"TIME TO FIRST FRAME\" is not known", "\n".join(self.fps.report(log)[0]))

    def test_a_stop_after_line_behind_guest_text(self):
        """live.exe's [stop-after] line can follow guest text that had no line end yet, as in a run of 2026-11-30."""
        log = fps_log().replace("\n[stop-after]", "\nguest: Opening database: Done (11ms delta, 85365m[stop-after]")
        text = "\n".join(self.fps.report(log)[0])
        self.assertIn("menu: 25.00 fps over frames 150-200", text)


class Child:
    """A Python child whose stdout lines are read as they come."""

    def __init__(self, code: str, *args: str):
        self.proc = subprocess.Popen([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(LIFT)!r}); import live_lock\n" + code, *args],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.lines: queue.Queue = queue.Queue()
        self.err: list[str] = []
        threading.Thread(target=lambda: [self.lines.put(line.rstrip("\n")) for line in self.proc.stdout], daemon=True).start()
        threading.Thread(target=lambda: [self.err.append(line) for line in self.proc.stderr], daemon=True).start()

    def line(self, seconds: float = 30.0) -> str | None:
        try:
            return self.lines.get(timeout=seconds)
        except queue.Empty:
            return None

    def finish(self) -> None:  # stdin closed: a holder releases its slot and ends normally
        with contextlib.suppress(OSError):
            self.proc.stdin.close()
        self.proc.wait(30)

    def kill(self) -> None:
        run_log.kill_tree(self.proc)
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            with contextlib.suppress(OSError):
                stream.close()


HOLD = """
slot = live_lock.acquire(sys.argv[1])
print("held", slot.index, flush=True)
sys.stdin.read()
"""
WAIT = """
slot = live_lock.acquire("second run")
print("got", slot.index, "nested" if slot.nested_in else "own", flush=True)
"""
HOLD_THEN_CHILD = """
import subprocess
slot = live_lock.acquire("parent run")
print("held", slot.index, flush=True)
child = subprocess.run([sys.executable, "-c", sys.argv[1]], capture_output=True, text=True, timeout=60)
print(child.stdout.strip(), flush=True)
sys.stdin.read()
"""
NESTED = f"""
import sys; sys.path.insert(0, {str(LIFT)!r}); import live_lock
slot = live_lock.acquire("child run", timeout=10)
print("child", slot.index, "nested" if slot.nested_in else "own")
"""
PROBE = f"""
import sys; sys.path.insert(0, {str(LIFT)!r}); import live_lock
try:
    live_lock.acquire("probe", timeout=2, say=lambda text: None).release()
    print("got")
except TimeoutError:
    print("held")
"""
HOLD_THEN_SLEEPER = """
import os, subprocess
slot = live_lock.acquire("holder with a child")
sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
print("pids", os.getpid(), sleeper.pid, flush=True)
sys.stdin.read()
"""
SLEEPER = "import time; time.sleep(120)"


class LiveLockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = {live_lock.NAME_ENV: rf"Global\aeterna-live-run-test-{uuid.uuid4().hex}", live_lock.DIR_ENV: str(self.tmp)}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.said: list[str] = []

    def holder(self, what: str = "test holder") -> Child:
        child = Child(HOLD, what)
        self.addCleanup(child.kill)
        self.assertEqual(child.line(), "held 0", "".join(child.err))
        return child

    def test_a_waiter_sees_the_holder_and_gets_the_slot_when_it_is_killed(self):
        holder = self.holder()
        info = live_lock.read_info(0)
        self.assertEqual((info["pid"], info["what"], info["checkout"]), (holder.proc.pid, "test holder", str(ROOT)))
        with self.assertRaises(TimeoutError):
            live_lock.acquire("waiter", timeout=1.5, say=self.said.append)
        self.assertIn(f"pid {holder.proc.pid}, test holder", self.said[0])
        holder.kill()
        with live_lock.acquire("waiter", timeout=10, say=self.said.append) as slot:
            self.assertEqual((slot.index, slot.nested_in), (0, None))
            self.assertTrue(any("ended without releasing it" in s for s in self.said), self.said)
            self.assertEqual(live_lock.read_info(0)["pid"], os.getpid())
        self.assertIsNone(live_lock.read_info(0))  # a release removes the record

    def test_two_processes_take_turns(self):
        holder = self.holder()
        second = Child(WAIT)
        self.addCleanup(second.kill)
        self.assertIsNone(second.line(2.0), "the second process ran while the first held the only slot")
        self.assertTrue(wait_for(lambda: any("waits for a live-run slot" in e for e in second.err)), "".join(second.err))
        self.assertIn(f"pid {holder.proc.pid}, test holder", "".join(second.err))
        holder.finish()  # released normally: not reported as abandoned
        self.assertEqual(second.line(), "got 0 own")
        second.proc.wait(30)
        self.assertNotIn("ended without releasing", "".join(second.err))

    def test_a_launcher_started_by_the_holder_runs_in_its_slot(self):
        parent = Child(HOLD_THEN_CHILD, NESTED)
        self.addCleanup(parent.kill)
        self.assertEqual(parent.line(), "held 0", "".join(parent.err))
        self.assertEqual(parent.line(), "child 0 nested", "".join(parent.err))
        with self.assertRaises(TimeoutError):  # this process did not start the holder
            live_lock.acquire("outsider", timeout=1, say=self.said.append)

    def test_a_second_acquire_in_the_holder_is_nested(self):
        with live_lock.acquire("outer", timeout=2, say=self.said.append) as outer:
            with live_lock.acquire("inner", timeout=2, say=self.said.append) as inner:
                self.assertIsNotNone(inner.nested_in)
            self.assertEqual(live_lock.read_info(outer.index)["what"], "outer")  # the inner release left it alone
            self.assertIn("held by this process", live_lock.status())

    def test_status_names_the_holder(self):
        holder = self.holder()
        self.assertIn(f"slot 0: held by pid {holder.proc.pid}", live_lock.status())
        holder.finish()
        self.assertIn("slot 0: free", live_lock.status())

    def free_for_another_process(self) -> bool:
        probe = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, timeout=60)
        return probe.stdout.strip() == "got"

    def stale_record(self) -> Path:  # what a holder killed alone leaves
        path = live_lock._info_path(0)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"pid": 999999, "what": "killed holder"}\n', encoding="utf-8")
        return path

    def leftovers(self) -> list[str]:
        return sorted(p.name for p in self.tmp.iterdir() if p.name.endswith(".tmp"))

    def test_a_waiter_reading_the_record_does_not_stop_the_holder(self):
        slot = live_lock.acquire("holder", timeout=2, say=self.said.append)
        with live_lock.open_shared(live_lock._info_path(0)):  # how a waiter's read_info opens it
            slot.release()
            self.assertFalse(live_lock._info_path(0).exists())
            self.assertTrue(self.free_for_another_process())
            with live_lock.open_shared(self.stale_record()):
                with live_lock.acquire("next holder", timeout=2, say=self.said.append):
                    self.assertEqual(live_lock.read_info(0)["what"], "next holder")
                    self.assertEqual(self.leftovers(), [])
                    nested = subprocess.run([sys.executable, "-c", NESTED], capture_output=True, text=True, timeout=60)
                    self.assertEqual(nested.stdout.strip(), "child 0 nested", nested.stderr)

    def test_a_program_that_keeps_the_record_open_a_moment_is_waited_for(self):
        def hold_open(path: Path, seconds: float = 0.5) -> None:
            f = open(path, encoding="utf-8")  # Python's open: no delete sharing
            threading.Timer(seconds, f.close).start()

        slot = live_lock.acquire("holder", timeout=2, say=self.said.append)
        hold_open(live_lock._info_path(0))
        slot.release()
        self.assertFalse(live_lock._info_path(0).exists())
        hold_open(self.stale_record())
        with live_lock.acquire("next holder", timeout=2, say=self.said.append):
            self.assertEqual(live_lock.read_info(0)["what"], "next holder")
            self.assertEqual(self.leftovers(), [])

    def test_a_record_kept_open_for_good_still_frees_the_slot(self):
        with mock.patch.object(live_lock, "RETRY_S", 0.3):
            slot = live_lock.acquire("holder", timeout=2, say=self.said.append)
            with open(live_lock._info_path(0), encoding="utf-8"), contextlib.redirect_stderr(io.StringIO()) as said:
                slot.release()  # does not raise: the slot goes, the record stays for the next holder to replace
            self.assertIn("cannot remove the record of slot 0", said.getvalue())
            self.assertTrue(self.free_for_another_process())
            with open(self.stale_record(), encoding="utf-8"):
                with self.assertRaisesRegex(OSError, "cannot record the holder of slot 0"):
                    live_lock.acquire("next holder", timeout=2, say=self.said.append)
                self.assertEqual(self.leftovers(), [])
                self.assertNotIn(0, live_lock._OWN)
            self.assertTrue(self.free_for_another_process())  # it gave the slot back

    def sleeper(self) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-c", SLEEPER])
        self.addCleanup(run_log.kill_tree, proc)
        return proc

    def test_what_a_holder_starts_ends_with_it(self):
        """The holder is in a kill-on-close job: killed alone (taskkill without /T), it takes its child with it."""
        holder = Child(HOLD_THEN_SLEEPER)
        self.addCleanup(holder.kill)
        line = holder.line()
        self.assertTrue(line and line.startswith("pids "), f"{line!r} {''.join(holder.err)}")
        holder_pid, sleeper_pid = map(int, line.split()[1:])
        self.addCleanup(subprocess.run, ["taskkill", "/F", "/PID", str(sleeper_pid)], capture_output=True)
        self.assertTrue(alive(sleeper_pid))
        subprocess.run(["taskkill", "/F", "/PID", str(holder_pid)], capture_output=True, check=True)
        self.assertTrue(wait_for(lambda: not alive(holder_pid), 10))
        self.assertTrue(wait_for(lambda: not alive(sleeper_pid), 5), "the holder's child outlived it")
        self.assertNotIn("WARNING", "".join(holder.err))

    def test_a_new_holder_waits_for_a_run_no_holder_started(self):
        stray = self.sleeper()
        runner = f"aeterna-test-runner-{uuid.uuid4().hex[:8]}.exe"  # no real process has it (the probe child's scan)
        os.environ[live_lock.RUNNERS_ENV] = runner
        procs = {stray.pid: (0, runner)}  # a runner whose launcher is gone
        with mock.patch.object(live_lock, "processes", lambda: procs):
            with self.assertRaises(TimeoutError) as caught:
                live_lock.acquire("next run", timeout=1, say=self.said.append)
            self.assertIn(f"{runner} pid {stray.pid} runs outside any slot", str(caught.exception))
            self.assertIn(f"next run holds every slot (exclusive) and waits for {runner} pid {stray.pid}", "\n".join(self.said))
            self.assertEqual([live_lock.read_info(k) for k in range(live_lock.MAX_SLOTS)], [None] * live_lock.MAX_SLOTS)
            self.assertIsNone(live_lock.read_info(0))  # it gave the slot back
            self.assertTrue(self.free_for_another_process())
            with live_lock.acquire("forced run", timeout=1, say=self.said.append, ignore_strays=True):
                self.assertIn(f"WARNING: {runner} pid {stray.pid} runs outside any slot", self.said[-1])
            run_log.kill_tree(stray)
            with live_lock.acquire("next run", timeout=5, say=self.said.append) as slot:
                self.assertEqual((slot.index, slot.nested_in), (0, None))

    def test_a_real_run_is_not_waited_for_in_a_test_namespace(self):
        """A live.exe or orig32.exe of the machine's slots (another lane's run) is no stray of the tests' slots: they
        take theirs at once and say nothing of it. The machine's slots still account for both, whatever RUNNERS_ENV is."""
        real = self.sleeper()
        procs = {real.pid: (0, "live.exe"), real.pid + 1: (0, "ORIG32.EXE")}  # alive() is asked of real.pid only
        with mock.patch.object(live_lock, "processes", lambda: procs), \
                mock.patch.object(live_lock, "alive", lambda pid: pid == real.pid):
            self.assertEqual(live_lock.runners(), ())
            self.assertEqual(live_lock.unaccounted_runners(procs, set()), [])
            with live_lock.acquire("test run", timeout=1, say=self.said.append) as slot:
                self.assertEqual((slot.index, slot.nested_in), (0, None))
            self.assertEqual(self.said, [])
            for real_name in (None, live_lock.NAME):  # the machine's slots
                with mock.patch.dict(os.environ, {live_lock.RUNNERS_ENV: "other.exe"}):
                    os.environ.pop(live_lock.NAME_ENV)
                    if real_name:
                        os.environ[live_lock.NAME_ENV] = real_name
                    self.assertEqual(live_lock.runners(), ("live.exe", "orig32.exe"))
                    self.assertEqual(live_lock.unaccounted_runners(procs, set()), [(real.pid, "live.exe")])

    def wait_verb(self, timeout: str = "1") -> tuple[int, str, float]:
        t0 = time.monotonic()
        proc = subprocess.run([sys.executable, str(LIFT / "live_lock.py"), "wait", "--timeout", timeout], capture_output=True,
                              text=True, timeout=60)
        return proc.returncode, proc.stdout + proc.stderr, time.monotonic() - t0

    def test_the_wait_verb(self):
        code, text, _ = self.wait_verb()
        self.assertEqual(code, 0, text)
        holder = self.holder()
        code, text, took = self.wait_verb()
        self.assertEqual(code, 1, text)
        self.assertLess(took, 10)
        self.assertIn(f"pid {holder.proc.pid}, test holder", text)
        self.assertIsNotNone(live_lock.read_info(0))  # the wait took nothing
        waiter = subprocess.Popen([sys.executable, str(LIFT / "live_lock.py"), "wait", "--timeout", "30"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(run_log.kill_tree, waiter)
        time.sleep(1.5)
        self.assertIsNone(waiter.poll())
        holder.finish()
        self.assertEqual(waiter.wait(30), 0)

    def test_waiters_are_listed_while_they_wait(self):
        holder = self.holder()
        second = Child(WAIT)
        self.addCleanup(second.kill)
        record = self.tmp / "waiting" / f"{second.proc.pid}.json"
        self.assertTrue(wait_for(record.exists), "".join(second.err))
        listed = live_lock.status()
        self.assertIn(f"waiting for a slot: pid {second.proc.pid}, second run (exclusive), since ", listed)
        self.assertEqual([i["pid"] for i in live_lock.waiters()], [second.proc.pid])
        with self.assertRaises(TimeoutError):  # a waiter that gives up takes its record with it
            live_lock.acquire("third run", timeout=1, say=self.said.append)
        self.assertFalse(_waiting(self.tmp, os.getpid()).exists())
        dead = _waiting(self.tmp, 999999)
        dead.write_text('{"pid": 999999, "what": "ended waiter", "created": 1}\n', encoding="utf-8")
        self.assertEqual([i["pid"] for i in live_lock.waiters()], [second.proc.pid])
        self.assertFalse(dead.exists())  # the listing removed the record of an ended waiter
        holder.finish()
        self.assertEqual(second.line(), "got 0 own")
        self.assertTrue(wait_for(lambda: not record.exists()))
        self.assertNotIn("waiting for a slot", live_lock.status())


def _waiting(folder: Path, pid: int) -> Path:
    return folder / "waiting" / f"{pid}.json"


HOLD_SHARED = """
slot = live_lock.acquire(sys.argv[1], exclusive=False)
print("held", slot.index, flush=True)
sys.stdin.read()
"""
# A holder as the live_lock.py of 3907fb5 and before took a slot: the mutex <name>-0 only (it knew no other slot with
# AETERNA_LIVE_SLOTS unset) and a record with no mode, left behind when it ends without releasing.
OLD_HOLD = """
import json, os
handle = live_lock._mutex(0)
live_lock.k32.WaitForSingleObject(handle, 0xFFFFFFFF)
live_lock._info_path(0).parent.mkdir(parents=True, exist_ok=True)
live_lock._info_path(0).write_text(json.dumps({"pid": os.getpid(), "what": "old holder", "since": "2026-11-30 00:00:00",
                                               "checkout": "X", "command": "python.exe old"}) + "\\n", encoding="utf-8")
print("held", flush=True)
sys.stdin.read()
"""


class SlotModesTest(unittest.TestCase):
    """Shared and exclusive takers (the owner's decision of 2026-12-01), on a mutex name and a record folder of the
    test's own (AETERNA_LIVE_LOCK_NAME, AETERNA_LIVE_LOCK_DIR), the slot count in slots.json in that folder. A taker in
    this process is never one of a child's ancestors' slots: the children are its children, not its holders."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = {live_lock.NAME_ENV: rf"Global\aeterna-live-run-test-{uuid.uuid4().hex}", live_lock.DIR_ENV: str(self.tmp)}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.said: list[str] = []

    def slots_json(self, text: str) -> None:
        (self.tmp / live_lock.SLOTS_FILE).write_text(text, encoding="utf-8")

    def child(self, code: str, *args: str, first: str | None = None) -> Child:
        child = Child(code, *args)
        self.addCleanup(child.kill)
        if first is not None:
            self.assertEqual(child.line(), first, "".join(child.err))
        return child

    def records(self) -> list:
        return [live_lock.read_info(k) for k in range(live_lock.MAX_SLOTS)]

    def pids(self) -> list:
        return [(i or {}).get("pid") for i in self.records()]

    def test_the_slot_count_comes_from_slots_json(self):
        self.assertEqual(live_lock.slots_decision(), (1, f"no {self.tmp / 'slots.json'}: 1"))
        with mock.patch.dict(os.environ, {"AETERNA_LIVE_SLOTS": "3"}):
            self.assertEqual(live_lock.slots(), 1)  # no environment variable sets it
        for text, n in (('{"slots": 1, "decided": "t"}', 1), ('{"slots": 3, "decided": "t"}', 3), ('{"slots": 2}', 2),
                        ('\ufeff{"slots": 2}', 2), ("garbage", 1), ("", 1), ('{"slots": 4}', 1), ('{"slots": 0}', 1),
                        ('{"slots": true}', 1), ('{"slots": "3"}', 1), ('{"slots": 2.0}', 1), ("[3]", 1)):
            self.slots_json(text)
            self.assertEqual(live_lock.slots(), n, text)
        self.slots_json('{"slots": 3, "decided": "the owner, 2026-12-01"}')
        self.assertTrue(live_lock.status().startswith(f"live-run slots: 3 ({self.tmp / 'slots.json'}, decided: the owner, "
                                                      "2026-12-01); a shared holder takes one, an exclusive holder all 3\n"))
        self.slots_json('{"slots": 9}')
        self.assertIn('gives no "slots" from 1 to 3 ({"slots": 9}): 1', live_lock.status().splitlines()[0])

    def test_shared_takers_share_up_to_n(self):
        for n in (3, 2, 1):
            self.slots_json(f'{{"slots": {n}, "decided": "test"}}')
            holders = [self.child(HOLD_SHARED, f"shared {k}") for k in range(n)]
            held = [int(h.line().split()[1]) for h in holders]
            self.assertEqual(sorted(held), list(range(n)), [h.err for h in holders])
            self.assertEqual(self.pids()[:n], [h.proc.pid for _, h in sorted(zip(held, holders))])
            self.assertEqual([i["mode"] for i in self.records()[:n]], ["shared"] * n)
            listed = live_lock.status()
            for j, (k, h) in enumerate(zip(held, holders)):
                self.assertIn(f"slot {k}: held by pid {h.proc.pid}, shared {j} (shared), since ", listed)
            self.said.clear()
            with self.assertRaises(TimeoutError):
                live_lock.acquire("one more", timeout=1, say=self.said.append, exclusive=False)
            self.assertIn(f"one more waits for a live-run slot (shared, {n} on this machine); held by", self.said[0])
            freed = held[-1]
            holders[-1].finish()
            with live_lock.acquire("one more", timeout=10, say=self.said.append, exclusive=False) as slot:
                self.assertEqual((slot.index, slot.mode, live_lock.read_info(freed)["mode"]), (freed, "shared", "shared"))
            for h in holders:
                h.finish()
            self.assertEqual(self.records(), [None] * live_lock.MAX_SLOTS)

    def test_exclusive_and_shared_wait_for_each_other(self):
        self.slots_json('{"slots": 3, "decided": "test"}')
        first = self.child(HOLD_SHARED, "shared A", first="held 0")
        second = self.child(HOLD_SHARED, "shared B", first="held 1")
        first.finish()  # slot 0 free, slot 1 held
        with self.assertRaises(TimeoutError) as caught:
            live_lock.acquire("measurement", timeout=1.5, say=self.said.append)
        self.assertIn("for an exclusive holder (slot 1 not free; the 1 slot(s) taken before it are given back)", str(caught.exception))
        self.assertIn("measurement waits for a live-run slot (exclusive: it takes all 3 in index order, holds 1 and waits for "
                      "slot 1)", self.said[0])
        self.assertEqual(self.pids(), [None, second.proc.pid, None])  # slot 0 given back, slot 2 never taken
        self.assertEqual([k for k in live_lock._OWN if isinstance(k, int)], [])
        with live_lock.acquire("ordinary run", timeout=2, say=self.said.append, exclusive=False) as slot:
            self.assertEqual(slot.index, 0)
        second.finish()
        holder = self.child(HOLD, "measurement", first="held 0")
        self.assertEqual(self.pids(), [holder.proc.pid] * 3)
        self.assertEqual([i["mode"] for i in self.records()], ["exclusive"] * 3)
        listed = live_lock.status()
        for k in range(3):
            self.assertIn(f"slot {k}: held by pid {holder.proc.pid}, measurement (exclusive), since ", listed)
        with self.assertRaises(TimeoutError):  # shared waits for exclusive
            live_lock.acquire("ordinary run", timeout=1, say=self.said.append, exclusive=False)
        with self.assertRaises(TimeoutError):  # and so does exclusive
            live_lock.acquire("another measurement", timeout=1, say=self.said.append)
        holder.finish()
        with live_lock.acquire("measurement", timeout=10, say=self.said.append) as slot:
            self.assertEqual((slot.indices, slot.mode), ([0, 1, 2], "exclusive"))
            self.assertEqual(self.pids(), [os.getpid()] * 3)
        self.assertEqual(self.records(), [None] * 3)
        self.assertEqual([k for k in live_lock._OWN if isinstance(k, int)], [])

    def test_two_exclusive_takers_go_in_index_order(self):
        """N=2: an exclusive taker still takes all three slots, one at a time from slot 0, so the second waits for
        slot 0 holding nothing while the first, with slot 0, waits for slot 1."""
        self.slots_json('{"slots": 2, "decided": "test"}')
        first = self.child(HOLD_SHARED, "shared A", first="held 0")
        second = self.child(HOLD_SHARED, "shared B", first="held 1")
        first.finish()
        a = self.child(HOLD, "exclusive A")
        self.assertTrue(wait_for(lambda: self.pids()[0] == a.proc.pid and _waiting(self.tmp, a.proc.pid).exists()), "".join(a.err))
        b = self.child(HOLD, "exclusive B")
        self.assertTrue(wait_for(lambda: _waiting(self.tmp, b.proc.pid).exists()), "".join(b.err))
        self.assertTrue(wait_for(lambda: any("waits for a live-run slot" in e for e in b.err)), "".join(b.err))
        self.assertEqual(self.pids(), [a.proc.pid, second.proc.pid, None])  # A has slot 0 and waits for 1; B has none
        self.assertEqual([i["pid"] for i in live_lock.waiters()], [a.proc.pid, b.proc.pid])
        self.assertIn(f"waiting for a slot: pid {b.proc.pid}, exclusive B (exclusive), since ", live_lock.status())
        second.finish()
        self.assertEqual(a.line(), "held 0", "".join(a.err))
        self.assertEqual(self.pids(), [a.proc.pid] * 3)
        self.assertIsNone(b.line(1.0))
        a.finish()
        self.assertEqual(b.line(), "held 0", "".join(b.err))
        self.assertEqual(self.pids(), [b.proc.pid] * 3)

    def test_a_shared_taker_waits_behind_an_earlier_exclusive_waiter(self):
        """Slots 1 and 2 are free, but an exclusive taker waits for slot 0: a new shared taker waits behind it."""
        self.slots_json('{"slots": 3, "decided": "test"}')
        ordinary = self.child(HOLD_SHARED, "ordinary run", first="held 0")
        measurement = self.child(HOLD, "measurement")
        record = _waiting(self.tmp, measurement.proc.pid)
        self.assertTrue(wait_for(record.exists), "".join(measurement.err))
        with self.assertRaises(TimeoutError) as caught:
            live_lock.acquire("new run", timeout=1.5, say=self.said.append, exclusive=False)
        self.assertIn(f"behind an exclusive taker that waits since ", str(caught.exception))
        self.assertIn(f"(pid {measurement.proc.pid}, measurement (exclusive), since ", self.said[0])
        self.assertEqual(self.pids(), [ordinary.proc.pid, None, None])  # it took no free slot
        since = json.loads(record.read_text(encoding="utf-8"))["since_s"]
        self.assertEqual([i["pid"] for i in live_lock.exclusive_ahead(time.time())], [measurement.proc.pid])
        self.assertEqual(live_lock.exclusive_ahead(since - 1), [])  # a shared taker that came first is not held back
        ordinary.finish()
        self.assertEqual(measurement.line(), "held 0", "".join(measurement.err))
        measurement.finish()
        with live_lock.acquire("new run", timeout=10, say=self.said.append, exclusive=False) as slot:
            self.assertEqual(slot.index, 0)

    def test_an_older_live_lock_s_holder_of_slot_0(self):
        """It knows slot 0 only: an exclusive taker waits for it, a shared one shares the machine with it."""
        self.slots_json('{"slots": 3, "decided": "test"}')
        old = self.child(OLD_HOLD, first="held")
        with self.assertRaises(TimeoutError):
            live_lock.acquire("measurement", timeout=1, say=self.said.append)
        self.assertEqual(self.pids(), [old.proc.pid, None, None])
        self.assertIn(f"slot 0: held by pid {old.proc.pid}, old holder, since 2026-11-30 00:00:00, checkout X: python.exe old "
                      "(no mode recorded: an older live_lock.py, which knows slot 0 only)", live_lock.status())
        with live_lock.acquire("ordinary run", timeout=2, say=self.said.append, exclusive=False) as slot:
            self.assertEqual(slot.index, 1)  # the documented limit: an old holder shares the machine with shared runs
        old.kill()
        self.assertTrue(wait_for(lambda: not alive(old.proc.pid), 10))
        self.said.clear()
        with live_lock.acquire("measurement", timeout=10, say=self.said.append) as slot:
            self.assertEqual(slot.indices, [0, 1, 2])
        self.assertIn(f"the last holder of slot 0 ended without releasing it (pid {old.proc.pid}, old holder, ", self.said[0])

    def test_nested_takers_run_in_their_holder_s_mode(self):
        with live_lock.acquire("ordinary run", timeout=2, say=self.said.append, exclusive=False) as outer:
            inner = live_lock.acquire("inner measurement", timeout=2, say=self.said.append)
            self.assertEqual((inner.index, inner.mode, inner.nested_in["what"]), (outer.index, "shared", "ordinary run"))
            self.assertIn("WARNING: inner measurement asks for the machine to itself but runs in slot 0 of its holder, "
                          "held shared (pid", self.said[-1])
        self.said.clear()
        with live_lock.acquire("measurement", timeout=2, say=self.said.append) as outer:
            inner = live_lock.acquire("inner run", timeout=2, say=self.said.append, exclusive=False)
            self.assertEqual((inner.index, inner.mode, inner.nested_in["what"]), (0, "exclusive", "measurement"))
            inner.release()  # nested: gives nothing back
            self.assertEqual(self.pids(), [os.getpid()] * 3)
        self.assertEqual(self.said, [])


HOLD_CHECKOUT = """
from pathlib import Path
held = live_lock.checkout_lock(sys.argv[1], Path(sys.argv[2]))
print("held", flush=True)
sys.stdin.read()
"""
WAIT_CHECKOUT = """
from pathlib import Path
held = live_lock.checkout_lock("second build", Path(sys.argv[1]))
print("got", "nested" if held.nested_in else "own", flush=True)
"""
HOLD_CHECKOUT_THEN_CHILD = """
import subprocess
from pathlib import Path
held = live_lock.checkout_lock("parent build", Path(sys.argv[2]))
print("held", flush=True)
child = subprocess.run([sys.executable, "-c", sys.argv[1], sys.argv[2]], capture_output=True, text=True, timeout=60)
print((child.stdout.strip() + " " + child.stderr.strip()[-300:]).strip(), flush=True)
sys.stdin.read()
"""
NESTED_CHECKOUT = f"""
import sys; sys.path.insert(0, {str(LIFT)!r}); import live_lock
from pathlib import Path
held = live_lock.checkout_lock("child launcher", Path(sys.argv[1]), timeout=10)
print("child", "nested" if held.nested_in else "own")
"""


class CheckoutLockTest(unittest.TestCase):
    """live_lock.checkout_lock on a checkout path of each test's own (so a mutex name of its own) and a record folder of
    its own (AETERNA_LIVE_LOCK_DIR): a second holder waits and names the first; a launcher the holder starts nests."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.checkout = self.tmp / "checkout"
        self.checkout.mkdir()
        env = {live_lock.NAME_ENV: rf"Global\aeterna-live-run-test-{uuid.uuid4().hex}", live_lock.DIR_ENV: str(self.tmp / "records")}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.said: list[str] = []

    def test_the_name_is_the_checkout_s(self):
        name = live_lock.checkout_name(self.checkout)
        self.assertRegex(name, r"^Local\\aeterna-checkout-[0-9a-f]{16}$")
        self.assertEqual(live_lock.checkout_name(Path(str(self.checkout).upper())), name)  # Windows paths ignore case
        self.assertNotEqual(live_lock.checkout_name(self.tmp), name)
        self.assertEqual(live_lock.checkout_name(), live_lock.checkout_name(ROOT))

    def test_a_second_holder_waits_and_names_the_first(self):
        holder = Child(HOLD_CHECKOUT, "first build", str(self.checkout))
        self.addCleanup(holder.kill)
        self.assertEqual(holder.line(), "held", "".join(holder.err))
        info = live_lock.read_info(live_lock.checkout_name(self.checkout))
        self.assertEqual((info["pid"], info["what"], info["checkout"]), (holder.proc.pid, "first build", str(self.checkout)))
        second = Child(WAIT_CHECKOUT, str(self.checkout))
        self.addCleanup(second.kill)
        self.assertIsNone(second.line(2.0), "the second build ran while the first held the checkout")
        self.assertTrue(wait_for(lambda: any(f"held by pid {holder.proc.pid}, first build" in e for e in second.err)), "".join(second.err))
        self.assertIn(f"second build waits for the lock of checkout {self.checkout}", "".join(second.err))
        with self.assertRaises(TimeoutError):
            live_lock.checkout_lock("third", self.checkout, timeout=1, say=self.said.append)
        holder.finish()
        self.assertEqual(second.line(), "got own")

    def test_a_launcher_started_by_the_holder_nests(self):
        parent = Child(HOLD_CHECKOUT_THEN_CHILD, NESTED_CHECKOUT, str(self.checkout))
        self.addCleanup(parent.kill)
        self.assertEqual(parent.line(), "held", "".join(parent.err))
        self.assertEqual(parent.line(), "child nested", "".join(parent.err))
        with self.assertRaises(TimeoutError):  # this process did not start the holder
            live_lock.checkout_lock("outsider", self.checkout, timeout=1, say=self.said.append)

    def test_in_one_process_it_nests_and_is_not_a_live_slot(self):
        with live_lock.checkout_lock("outer", self.checkout, timeout=2, say=self.said.append) as outer:
            self.assertIsNone(outer.nested_in)
            with live_lock.checkout_lock("inner", self.checkout, timeout=2, say=self.said.append) as inner:
                self.assertIsNotNone(inner.nested_in)
            self.assertEqual(live_lock.read_info(live_lock.checkout_name(self.checkout))["what"], "outer")
            with live_lock.acquire("run", timeout=2, say=self.said.append) as slot:  # the checkout lock first, then a slot
                self.assertEqual((slot.index, slot.nested_in), (0, None))
        self.assertIsNone(live_lock.read_info(live_lock.checkout_name(self.checkout)))
        self.assertEqual(self.said, [])


class LiveDepsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, rel: str, text: str, mtime: float | None = None) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def tree(self, mtime: float) -> tuple[Path, Path, list[Path]]:
        """core/a.c -> "x.h" (inc) -> "y.h" (inc), "z.h" (core: the includer's directory), <w.h> (inc2); comments and
        a header found nowhere left out."""
        source = self.write("core/a.c", '#include "x.h"\n#include <stdio.h>\n// #include "nope.h"\n/*\n * #include "nope.h"\n */\n'
                                       'int a;\n', mtime)
        self.write("inc/x.h", '#pragma once\n  #  include "y.h"\n#include "z.h"\n', mtime)
        self.write("inc/y.h", "#include <w.h>\n", mtime)
        self.write("core/z.h", "/* z */\n", mtime)
        self.write("inc2/w.h", "/* w */\n", mtime)
        self.write("inc/nope.h", "", mtime)
        obj = self.write("core/a.obj", "", mtime + 10)
        return source, obj, [self.tmp / "inc", self.tmp / "inc2"]

    def test_the_scan_resolves_as_cl_does(self):
        source, _, dirs = self.tree(time.time() - 100)
        found = sorted(Path(p).relative_to(Path(os.path.normcase(self.tmp))).as_posix() for p in live_deps.includes(source, dirs))
        self.assertEqual(found, ["core/z.h", "inc/x.h", "inc/y.h", "inc2/w.h"])

    def test_a_changed_header_makes_the_object_stale(self):
        source, obj, dirs = self.tree(time.time() - 100)
        record = self.tmp / "core" / ".live_deps.json"
        deps = live_deps.Deps(record)
        self.assertEqual(deps.reason(source, obj, dirs), [])  # no record, headers older than the object: taken as built
        deps.save()
        self.assertEqual(live_deps.Deps(record).reason(source, obj, dirs), [])
        self.write("inc/y.h", "#include <w.h>\n#define MORE 1\n", time.time() - 200)  # an older time does not hide it
        deps = live_deps.Deps(record)
        self.assertEqual(deps.reason(source, obj, dirs), ["y.h changed"])
        deps.will_compile(source, dirs)
        deps.compiled()
        self.assertEqual(live_deps.Deps(record).reason(source, obj, dirs), [])
        (self.tmp / "core" / "z.h").unlink()
        self.assertEqual(live_deps.Deps(record).reason(source, obj, dirs), ["z.h changed"])

    def test_a_forced_header_counts_as_included_first(self):
        """A /FI name (build_live.LIVE_ONLY_CFLAGS; Deps' forced): found as a quoted include of the source, its own
        includes in turn; a change to it, or to what it includes, makes the object stale."""
        source, obj, dirs = self.tree(time.time() - 100)
        self.write("inc2/f.h", '#include "x.h"\n#include "g.h"\n', time.time() - 100)
        self.write("inc2/g.h", "/* g */\n", time.time() - 100)
        found = sorted(Path(p).relative_to(Path(os.path.normcase(self.tmp))).as_posix()
                       for p in live_deps.includes(source, dirs, forced=("f.h",)))
        self.assertEqual(found, ["core/z.h", "inc/x.h", "inc/y.h", "inc2/f.h", "inc2/g.h", "inc2/w.h"])
        record = self.tmp / "core" / ".live_deps.json"
        deps = live_deps.Deps(record, forced=("f.h",))
        self.assertEqual(deps.reason(source, obj, dirs), [])
        deps.save()
        self.write("inc2/g.h", "/* g, changed */\n", time.time() - 200)
        self.assertEqual(live_deps.Deps(record, forced=("f.h",)).reason(source, obj, dirs), ["g.h changed"])
        self.write("inc2/f.h", '#include "g.h"\n', time.time() - 200)
        self.assertEqual(live_deps.Deps(record, forced=("f.h",)).reason(source, obj, dirs), ["f.h changed", "g.h changed"])

    def test_without_a_record_a_newer_header_makes_the_object_stale(self):
        source, obj, dirs = self.tree(time.time() - 100)
        os.utime(self.tmp / "inc2" / "w.h")
        self.assertEqual(live_deps.Deps(self.tmp / "core" / ".live_deps.json").reason(source, obj, dirs), ["w.h newer"])
        self.assertEqual(live_deps.Deps(self.tmp / "core" / ".live_deps.json").reason(source, obj, dirs, adopt=True), [])

    def test_a_copied_folder_is_checked_against_its_own_headers(self):
        source, obj, dirs = self.tree(time.time() - 100)
        deps = live_deps.Deps(self.tmp / "core" / ".live_deps.json")
        deps.reason(source, obj, dirs)
        deps.save()
        copy = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, copy, ignore_errors=True)
        shutil.copytree(self.tmp, copy / "tree")
        moved = copy / "tree"
        moved_dirs = [moved / "inc", moved / "inc2"]
        reason = lambda: live_deps.Deps(moved / "core" / ".live_deps.json").reason(moved / "core" / "a.c", moved / "core" / "a.obj", moved_dirs)  # noqa: E731
        self.assertEqual(reason(), [])
        (moved / "inc" / "x.h").write_text('#include "y.h"\n', encoding="utf-8")
        self.assertEqual(reason(), ["x.h changed"])
        self.assertEqual(live_deps.Deps(self.tmp / "core" / ".live_deps.json").reason(source, obj, dirs), [])


class ReproducibleLinkTest(unittest.TestCase):
    """lifted.dll and live.exe are built reproducibly (build_live.LINK_REPRO), and live.exe's link starts without the
    previous live.pdb: a watched record names the SHA-256 of the build it was made with, and gate.py builds before it
    runs, so a rebuild of the same sources has to give the same files. The 2026-12-01 integration's gate run rebuilt
    them with other hashes and refused the records a watched run of the same commit had made minutes before."""

    def setUp(self):
        try:
            import build_live
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"build_live does not import: {error}")
        self.build_live = build_live
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.calls: list[tuple[list[str], bool]] = []

    def fake_tool(self, args, cwd, arch="x64"):
        self.calls.append((list(args), (self.tmp / "live.pdb").exists()))
        return ""

    def test_both_links_and_the_exe_compile_are_reproducible(self):
        (self.tmp / "live.pdb").write_bytes(b"an earlier build's")
        with mock.patch.object(self.build_live, "OUT", self.tmp), \
                mock.patch.object(self.build_live.toolchain, "run_tool", self.fake_tool):
            self.build_live.link_dll([])
            self.build_live.build_exe()
        self.assertEqual(self.build_live.LINK_REPRO, "/Brepro")
        links = [args for args, _ in self.calls if args[0] == "link"]
        self.assertEqual(len(links), 1, self.calls)
        self.assertIn("/Brepro", links[0])
        exe = [(args, pdb) for args, pdb in self.calls if any(a.startswith("/Fe") for a in args)]
        self.assertEqual(len(exe), 1, self.calls)
        args, pdb_there = exe[0]
        self.assertIn("/Brepro", args[:args.index("/link")], "the compile of live_main.c")
        self.assertIn("/Brepro", args[args.index("/link"):], "the link of live.exe")
        self.assertFalse(pdb_there, "live.exe was linked over the previous live.pdb")


class CompileCoreTest(unittest.TestCase):
    """build_live.compile_core with the compiler replaced by one that writes empty objects."""

    def setUp(self):
        try:
            import build_live
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"build_live does not import: {error}")
        self.build_live = build_live
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.core, inc, fast = self.tmp / "core", self.tmp / "runtime", self.tmp / "fast_inc"
        for d in (self.core, inc, fast):
            d.mkdir()
        old = time.time() - 100
        for path, text in ((self.core / "batch_f000.c", '#include "batch.h"\n'), (self.core / "batch.h", '#include "lift_rt.h"\n'),
                           (self.core / "live_hot_00.c", '#include "batch.h"\n'), (self.core / "live_extra.h", '#include "batch.h"\n'),
                           (self.core / "live_extra_table.c", '#include "live_extra.h"\n'),
                           (inc / "lift_rt.h", "/* rt */\n"), (fast / "lift_rt.h", '#include "../runtime/lift_rt.h"\n')):
            path.write_text(text, encoding="utf-8")
            os.utime(path, (old, old))
        self.compiled: list[str] = []
        for patch in (mock.patch.object(build_live, "CORE", self.core), mock.patch.object(build_live, "COLD_INC", (inc,)),
                      mock.patch.object(build_live, "HOT_INC", (fast, inc)),
                      mock.patch.object(build_live.toolchain, "run_tool", self.fake_cl)):
            patch.start()
            self.addCleanup(patch.stop)

    def fake_cl(self, args, cwd, arch="x64"):
        for name in args:
            if name.endswith(".c"):
                (Path(cwd) / name).with_suffix(".obj").write_bytes(b"")
                self.compiled.append(name)
        return ""

    def compile(self) -> tuple[list[str], str]:
        self.compiled.clear()
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.build_live.compile_core()
        return sorted(self.compiled), printed.getvalue()

    def test_headers_decide_what_recompiles(self):
        everything = ["batch_f000.c", "live_extra_table.c", "live_hot_00.c"]
        self.assertEqual(self.compile()[0], everything)  # no objects yet
        self.assertEqual(self.compile(), ([], ""))
        (self.tmp / "runtime" / "lift_rt.h").write_text("/* rt, changed */\n", encoding="utf-8")
        compiled, printed = self.compile()
        self.assertEqual(compiled, everything)
        self.assertIn("3 core objects recompile for their headers (lift_rt.h changed: 3)", printed)
        (self.core / "live_extra.h").write_text('#include "batch.h"\n/* one more */\n', encoding="utf-8")
        self.assertEqual(self.compile()[0], ["live_extra_table.c"])  # what a --run round that adds a function changes
        (self.tmp / "fast_inc" / "lift_rt.h").write_text('#include "../runtime/lift_rt.h"\n/* hot only */\n', encoding="utf-8")
        self.assertEqual(self.compile()[0], ["live_hot_00.c"])
        self.assertEqual(self.compile(), ([], ""))

    def test_a_shard_declares_only_its_own_thunks(self):
        """A shard does not include live_extra.h, so a --run round that adds a function elsewhere leaves its text, and
        so its object, as they were."""
        one = ("void lifted_00000001(lift_ctx *c) { LIFT_TX(t_a); LIFT_TX(t_b); }\n", {"t_a", "t_b"})
        two = ("void lifted_00000002(lift_ctx *c) { LIFT_TX(t_c); }\n", {"t_c"})
        text = self.build_live._shard_text([one, two], {"t_b"}, '#include "live_sse.h"')
        self.assertEqual(text.splitlines()[1:6], ['#include "batch.h"', '#include "live.h"', "LIFT_THUNK_DECL(t_a);",
                                                   "LIFT_THUNK_DECL(t_c);", '#include "live_sse.h"'])
        self.assertNotIn("live_extra.h", text)
        self.assertTrue(text.endswith(one[0] + "\n" + two[0] + "\n"))
        self.assertNotIn("live_sse.h", self.build_live._shard_text([one], set()))


class RunOutputsTest(unittest.TestCase):
    """build_live.main --run with the build and live.exe replaced (OUT a temporary folder): a run changes no tracked
    file unless asked: its status goes to OUT/status.json, port/lifted_live/status.json only with --record (which also
    keeps the log), and code outside the inventory goes to extra_functions.tsv only with --discover."""

    LOG = ("REACHED: DLL entry returned 1 for DLL_PROCESS_ATTACH (x)\ninstructions executed:      10\n"
           "STOP: no lifted code at 12345678\n")
    LAYERS = {"compat_layer": "none", "compat_layer_at_end": r"HKCU AppCompatFlags\Layers: HIGHDPIAWARE"}  # RunLiveTest's

    def setUp(self):
        try:
            import build_live
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"build_live does not import: {error}")
        self.build_live = build_live
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.out = self.tmp / "live"
        self.out.mkdir()
        (self.out / "live.exe").write_bytes(b"MZ live")
        (self.out / "lifted.dll").write_bytes(b"MZ lifted")
        for tracked in (build_live.STATUS, build_live.live_extra.TABLE):  # put back should a broken build_live write them
            self.addCleanup(lambda path=tracked, kept=tracked.read_bytes(): path.read_bytes() == kept or path.write_bytes(kept))
        self.runs, self.builds = [], 0
        for patch in (mock.patch.object(build_live, "OUT", self.out), mock.patch.object(build_live, "run_live", self.fake_run),
                      mock.patch.object(build_live, "build_dll", self.fake_build), mock.patch.object(build_live, "build_exe", lambda: None),
                      mock.patch.object(build_live.live_lock, "checkout_lock", lambda what, **kw: mock.MagicMock()),  # CheckoutLockTest's
                      mock.patch.object(build_live.run_log, "compat_layer", lambda exe: self.fail("the layer read after the run"))):
            patch.start()
            self.addCleanup(patch.stop)

    def fake_run(self, extra_args, lock_wait=None, stall=None, exe=None, exclusive=False):
        self.runs.append(list(extra_args) + ([f"exe {exe}"] if exe is not None else []) + (["exclusive"] if exclusive else []))
        (self.out / "last_run.txt").write_text(self.LOG + f"run {len(self.runs)}\n", encoding="utf-8", newline="\n")
        return 3, self.LOG, dict(self.LAYERS)

    def fake_build(self, args, timings):
        self.builds += 1

    def porcelain(self) -> str:
        return subprocess.run(["git", "status", "--porcelain", "--untracked-files=all", "port/lifted_live"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout

    def main(self, *argv: str) -> tuple[int, str]:
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
            code = self.build_live.main(list(argv))
        return code, printed.getvalue()

    def test_an_exploratory_run_changes_no_tracked_file(self):
        before, status, table = self.porcelain(), self.build_live.STATUS.read_bytes(), self.build_live.live_extra.TABLE.read_bytes()
        code, printed = self.main("--run", "--max-rounds", "5", "--", "--max-frames", "1")
        self.assertEqual(code, 3)
        self.assertEqual((self.porcelain(), self.build_live.STATUS.read_bytes(), self.build_live.live_extra.TABLE.read_bytes()),
                         (before, status, table))
        self.assertEqual((self.runs, self.builds), ([["--max-frames", "1"]], 1))
        self.assertIn("the run stopped at code outside the inventory (12345678): --discover adds it", printed)
        fresh = json.loads((self.out / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(fresh["stopped_at"], "no lifted code at 12345678")
        self.assertEqual(fresh["instructions_executed"], 10)
        self.assertEqual(fresh["log_sha256"], hashlib.sha256((self.out / "last_run.txt").read_bytes()).hexdigest())
        self.assertEqual(fresh["lifted_dll_sha256"], hashlib.sha256(b"MZ lifted").hexdigest())
        self.assertEqual(fresh["command"], "python scripts/lift/build_live.py --run --max-rounds 5 -- --max-frames 1")
        self.assertNotIn("archive", fresh)
        self.assertIsNone(fresh["client_area"])  # the log has no client area line
        self.assertEqual({k: fresh[k] for k in self.LAYERS}, self.LAYERS)  # as run_live read them, not read again
        self.assertEqual(fresh["live_args"], ["--max-frames", "1"])
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(fresh["source_commit"], head)
        self.assertIsInstance(fresh["source_changed"], bool)

    def test_run_only_builds_nothing(self):
        """gate.py builds before it takes the slot and then runs with --run-only."""
        with mock.patch.object(self.build_live, "build_exe", lambda: self.fail("live.exe built")):
            code, _ = self.main("--run", "--run-only", "--", "--max-frames", "1")
        self.assertEqual((code, self.builds, self.runs), (3, 0, [["--max-frames", "1"]]))
        (self.out / "lifted.dll").unlink()
        self.runs.clear()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.build_live.main(["--run", "--run-only"]), 1)
        self.assertEqual(self.runs, [])
        self.assertIn("--run-only: no lifted.dll in", err.getvalue())
        with self.assertRaises(SystemExit):
            self.main("--run-only")

    def test_the_source_state_leaves_out_the_records(self):
        """source_changed: tracked files other than those a recording rewrites (run_archive.RECORDS)."""
        porcelain = (" M port/lifted_live/verify_init.json\n M port/lifted_live/verify_first_thread.json\n"
                     " M port/lifted_live/repeat_100e8e69.json\n M README.md\n")
        with mock.patch.object(self.build_live.run_archive.subprocess, "run",
                               lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "abc123\n" if "rev-parse" in cmd else porcelain, "")):
            self.assertEqual(self.build_live.run_archive.commit(ROOT, self.build_live.run_archive.RECORDS), ("abc123", False))
            porcelain += "M  scripts/lift/gate.py\n"
            self.assertEqual(self.build_live.run_archive.commit(ROOT, self.build_live.run_archive.RECORDS), ("abc123", True))
            self.assertEqual(self.build_live.run_archive.commit(ROOT), ("abc123", True))

    def test_every_committed_comparison_is_a_record(self):
        """The files compare_orig.py --record writes (its result files, the committed repeat_<stop>.json) are records."""
        try:
            import compare_orig
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"compare_orig does not import: {error}")
        names = {compare_orig.RESULT.name, *compare_orig.ENTRY_STOPS.values(),
                 *(p.name for p in (ROOT / "port" / "lifted_live").glob("repeat_*.json"))}
        self.assertIn("verify_first_thread.json", names)
        for name in sorted(names):
            self.assertIn(f"port/lifted_live/{name}", self.build_live.run_archive.RECORDS)

    def test_record_writes_the_committed_status_and_keeps_the_log(self):
        recorded = self.tmp / "recorded_status.json"
        with mock.patch.object(self.build_live, "STATUS", recorded):
            code, printed = self.main("--run", "--record", "--archive", str(self.tmp / "runs"))
        self.assertEqual(code, 3)
        self.assertEqual(self.runs, [["exclusive"]])  # a recorded run has the machine to itself
        status = json.loads(recorded.read_text(encoding="utf-8"))
        self.assertEqual(status, json.loads((self.out / "status.json").read_text(encoding="utf-8")))
        folder = self.tmp / "runs" / status["archive"]
        self.assertIn(f"run log kept in {folder}", printed)
        self.assertEqual(gzip.decompress((folder / "last_run.txt.gz").read_bytes()), (self.out / "last_run.txt").read_bytes())
        self.assertIn("run: python scripts/lift/build_live.py --run --record", (folder / "command.txt").read_text(encoding="utf-8"))

    def test_discover_adds_the_code_and_runs_again(self):
        added = iter([[0x12345678], []])
        with mock.patch.object(self.build_live.live_extra, "add", lambda entries, why: next(added)):
            code, printed = self.main("--run", "--discover", "--max-rounds", "5")
        self.assertEqual((code, len(self.runs), self.builds), (3, 2, 2))
        self.assertIn("added 1 functions outside the inventory: 12345678", printed)
        self.assertNotIn("--discover adds it", printed)

    def test_record_and_discover_need_a_run(self):
        for flag in ("--record", "--discover"):
            with self.assertRaises(SystemExit):
                self.main(flag)

    def test_exe_runs_a_copy_of_the_build_at_another_path(self):
        """--exe: Windows keeps a compatibility layer by path, so a run without one needs live.exe at a path of its own."""
        copy = self.tmp / "unlayered"
        copy.mkdir()
        for name in ("live.exe", "lifted.dll"):
            shutil.copyfile(self.out / name, copy / name)
        code, _ = self.main("--run", "--run-only", "--exe", str(copy / "live.exe"), "--", "--max-frames", "1")
        self.assertEqual((code, self.builds, self.runs), (3, 0, [["--max-frames", "1", f"exe {copy / 'live.exe'}"]]))
        self.runs.clear()
        (copy / "lifted.dll").write_bytes(b"MZ another build")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.build_live.main(["--run", "--run-only", "--exe", str(copy / "live.exe")]), 1)
        self.assertEqual(self.runs, [])
        self.assertIn("lifted.dll differs", err.getvalue())
        for argv in (["--run", "--exe", str(copy / "live.exe")], ["--run", "--run-only", "--discover", "--exe", str(copy / "live.exe")]):
            with self.assertRaises(SystemExit):
                self.main(*argv)

    def test_a_run_that_changed_the_display_mode_fails(self):
        """By live.exe's report (live_main.c report()) or by the launcher's readings before and after the run."""
        same = f"display mode:                 {DESKTOP} at the start and at the end\n"
        changed = f"display mode:                 CHANGED during the run: {DESKTOP} at the start, {OTHER} at the end\n"
        for log, after, failed in ((same, DESKTOP, None), (changed, DESKTOP, f"live.exe's report: {DESKTOP} at the start, {OTHER} at the end"),
                                   (same, OTHER, f"the launcher read {DESKTOP} before the run and {OTHER} after it")):
            with mock.patch.object(self, "LOG", self.LOG.replace("STOP: no lifted code at 12345678\n", log)), \
                    mock.patch.object(self, "LAYERS", {**self.LAYERS, "display_mode_before": DESKTOP, "display_mode_after": after}):
                code, printed = self.main("--run", "--run-only")
            status = json.loads((self.out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["display_mode_changed"], failed)
            self.assertEqual((status["display_mode_before"], status["display_mode_after"]), (DESKTOP, after))
            if failed:
                self.assertEqual(code, 1)
                self.assertIn(f"FAILED: the run changed the desktop's display mode, which no run may: {failed}", printed)
            else:
                self.assertEqual(code, 3)
                self.assertNotIn("FAILED", printed)


class LiftStampTest(unittest.TestCase):
    """build_live.ensure_core with the lifting tools, the image and build_batch replaced by small ones: core/ is lifted
    again when core/.lift_stamp is missing or names other tools, and a source that comes out the same keeps its time and
    its object, so compile_core (with the compiler of CompileCoreTest) recompiles only what changed."""

    def setUp(self):
        try:
            import build_live
        except ImportError as error:  # the lifter's packages (capstone) are not installed
            self.skipTest(f"build_live does not import: {error}")
        self.build_live = build_live
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.core, self.lift, inc = self.tmp / "core", self.tmp / "lift", self.tmp / "runtime"
        for d in (self.lift / "ops", inc):
            d.mkdir(parents=True)
        for name in ("lifter.py", "meta.py", "image.py", "build_batch.py", "ops/misc.py", "ops/base.py"):
            (self.lift / name).write_text(f"# {name}\n", encoding="utf-8", newline="\n")
        (self.lift / "live_ops.py").write_text("# not a lifting module\n", encoding="utf-8", newline="\n")
        (inc / "lift_rt.h").write_text("/* rt */\n", encoding="utf-8")
        image = self.tmp / "empire.retail.dll"
        image.write_bytes(b"MZ image")
        self.shard1 = "void lifted_10002000(lift_ctx *c) {}\n"
        self.lifts: list[list[int]] = []
        self.compiled: list[str] = []
        for patch in (mock.patch.object(build_live, "CORE", self.core), mock.patch.object(build_live, "LIFT", self.lift),
                      mock.patch.object(build_live, "IMAGE_PATH", image), mock.patch.object(build_live, "COLD_INC", (inc,)),
                      mock.patch.object(build_live, "build_batch", self.fake_build_batch),
                      mock.patch.object(build_live, "core_mismatch", lambda entries=None: ([], [])),
                      mock.patch.object(build_live.toolchain, "run_tool", self.fake_cl)):
            patch.start()
            self.addCleanup(patch.stop)
        from image import Function
        self.functions = [Function(a, f"f_{a:08x}", ((a, a + 16),), "0" * 64, 0, False) for a in (0x10001000, 0x10002000)]

    def fake_build_batch(self, entries, out_dir, trials, *, jobs=None, build=True):
        """As build_batch writes core/: the old shards and every batch*.obj removed, then each file written anew."""
        self.lifts.append(list(entries))
        out_dir.mkdir(parents=True, exist_ok=True)
        for stale in [*out_dir.glob("batch_f*.c"), *out_dir.glob("batch*.obj")]:
            stale.unlink()
        texts = {"batch.h": '#include "lift_rt.h"\n', "batch.c": '#include "batch.h"\n',
                 "batch_f000.c": '#include "batch.h"\nvoid lifted_10001000(lift_ctx *c) {}\n',
                 "batch_f001.c": '#include "batch.h"\n' + self.shard1,
                 "functions.tsv": "entry\tn_insn\tlift_sha256\tn_unsupported\n" + "".join(f"{e:08x}\t1\t{'0' * 64}\t0\n" for e in entries)}
        for name, text in texts.items():
            (out_dir / name).write_text(text, encoding="ascii", newline="\n")
        info = types.SimpleNamespace(n_insn=1, unsupported=[])
        return types.SimpleNamespace(functions={e: info for e in entries}, n_thunks=0)

    def fake_cl(self, args, cwd, arch="x64"):
        for name in args:
            if name.endswith(".c"):
                (Path(cwd) / name).with_suffix(".obj").write_bytes(b"")
                self.compiled.append(name)
        return ""

    def ensure(self, relift: bool = False) -> str:
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.build_live.ensure_core(self.functions, types.SimpleNamespace(relift=relift, jobs=None, allow_untranslated=False), {})
        return printed.getvalue()

    def compile(self) -> list[str]:
        self.compiled.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            self.build_live.compile_core()
        return sorted(self.compiled)

    def age(self) -> dict[str, int]:
        """Every core file made an hour older (as a build of an hour ago left it); their times."""
        old = time.time() - 3600
        for path in self.core.iterdir():
            if path.is_file():
                os.utime(path, (old, old + (1 if path.suffix == ".obj" else 0)))
        return {p.name: p.stat().st_mtime_ns for p in self.core.iterdir() if p.is_file()}

    def test_a_stale_stamp_lifts_again_and_only_changed_shards_recompile(self):
        self.assertIn("lifting the inventory again: no core/functions.tsv", self.ensure())
        self.assertEqual(len(self.lifts), 1)
        self.assertEqual(self.compile(), ["batch.c", "batch_f000.c", "batch_f001.c"])
        self.assertEqual(self.ensure(), "")  # the stamp matches: core/ is linked as it is
        self.assertEqual(len(self.lifts), 1)

        times = self.age()
        with open(self.lift / "ops" / "misc.py", "a", encoding="utf-8", newline="\n") as f:
            f.write("# a comment: the lifted C stays the same\n")
        printed = self.ensure()
        self.assertIn("core/ was lifted by other tools (ops/misc.py changed)", printed)
        self.assertIn("3 sources came out the same and keep their objects", printed)  # and batch.h, which has none
        self.assertEqual(len(self.lifts), 2)
        for name in ("batch.h", "batch.c", "batch_f000.c", "batch_f001.c", "batch.obj", "batch_f000.obj", "batch_f001.obj"):
            self.assertEqual((self.core / name).stat().st_mtime_ns, times[name], name)
        self.assertEqual(self.compile(), [])
        self.assertFalse((self.core / ".relift_objs").exists())

        self.age()
        (self.lift / "lifter.py").write_text("# lifter.py, changed\n", encoding="utf-8", newline="\n")
        self.shard1 = "void lifted_10002000(lift_ctx *c) { c->eax = 0; }\n"
        self.assertIn("(lifter.py changed)", self.ensure())
        self.assertFalse((self.core / "batch_f001.obj").exists())
        self.assertEqual(self.compile(), ["batch_f001.c"])

    def test_what_is_stamped(self):
        self.ensure()
        stamp = json.loads((self.core / ".lift_stamp").read_text(encoding="utf-8"))
        self.assertEqual(sorted(stamp["files"]), ["build_batch.py", "image.py", "lifter.py", "meta.py", "ops/base.py", "ops/misc.py"])
        self.assertEqual(self.ensure(), "")
        (self.lift / "live_ops.py").write_text("# changed: lifts only what write_extra lifts on every build\n", encoding="utf-8")
        self.assertEqual(self.ensure(), "")
        (self.lift / "meta.py").write_text("# meta.py\r\n", encoding="utf-8", newline="")  # a CRLF copy of the same text
        self.assertEqual(self.ensure(), "")
        self.build_live.IMAGE_PATH.write_bytes(b"MZ another image")
        self.assertIn("(image changed)", self.ensure())
        self.functions = self.functions[:1]
        self.assertIn("(inventory changed)", self.ensure())
        (self.core / ".lift_stamp").unlink()
        self.assertIn("no core/.lift_stamp", self.ensure())
        self.assertIn("lifting the inventory again: --relift", self.ensure(relift=True))
        self.assertEqual(len(self.lifts), 5)


if __name__ == "__main__":
    unittest.main()
