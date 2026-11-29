#!/usr/bin/env python3
"""The live runner's launch tools: run_log.py (a log that survives a kill) and live_lock.py (one live run at a time
on the machine).

Needs neither the game nor a compiler. The children are small Python programs; the lock tests use a mutex name and a
record folder of their own (AETERNA_LIVE_LOCK_NAME, AETERNA_LIVE_LOCK_DIR), so they neither wait for nor block a real
run.
"""
from __future__ import annotations

import contextlib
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
        pid = int(read(self.log).split("\n", 1)[0])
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
        pid = int(read(self.log).split("\n", 1)[0])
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


if __name__ == "__main__":
    unittest.main()
