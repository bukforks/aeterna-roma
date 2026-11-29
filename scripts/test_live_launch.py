#!/usr/bin/env python3
"""The live runner's launch tools: run_log.py (a log that survives a kill), live_lock.py (one live run at a time on the
machine) and live_deps.py (core objects recompiled when a header they include changes).

Needs neither the game nor a compiler. The children are small Python programs; the lock tests use a mutex name and a
record folder of their own (AETERNA_LIVE_LOCK_NAME, AETERNA_LIVE_LOCK_DIR), so they neither wait for nor block a real
run.
"""
from __future__ import annotations

import contextlib
import io
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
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


class LiveLockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = {live_lock.NAME_ENV: rf"Global\aeterna-live-run-test-{uuid.uuid4().hex}", live_lock.DIR_ENV: str(self.tmp)}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(live_lock.SLOTS_ENV, None)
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

    def test_more_slots(self):
        os.environ[live_lock.SLOTS_ENV] = "2"
        self.holder()
        with live_lock.acquire("second", timeout=2, say=self.said.append) as slot:
            self.assertEqual(slot.index, 1)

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


if __name__ == "__main__":
    unittest.main()
