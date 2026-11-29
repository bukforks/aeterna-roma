"""One live run at a time on this machine: the lock every launcher of live.exe and orig32.exe takes.

    with live_lock.acquire("build_live.py --run"):     wait for a slot; hold it while the run lasts
        ...
    slot = live_lock.acquire("...")                     the same, released by slot.release() or when the process ends

    python scripts/lift/live_lock.py                    which slots are held, by whom, and which live.exe / orig32.exe run
    python scripts/lift/live_lock.py run -- <command>   run a command (live.exe by hand) in a slot

The user's rule (2026-11-28): at most one live.exe or orig32.exe run at a time, across all worktrees and sessions. A
slot is a named mutex, Global\\aeterna-live-run-<k> for k below AETERNA_LIVE_SLOTS (default 1; a larger number lets
that many runs share the machine). Windows releases a mutex whose owner ends without releasing it, so a killed
launcher frees its slot, and the next holder is told. The holder's pid, command, checkout and start are in a JSON file
per slot in %LOCALAPPDATA%\\aeterna\\live_lock (AETERNA_LIVE_LOCK_DIR overrides it): a waiter prints them, again each
time they change, and goes on waiting. A launcher started by a holder (gate.py's compare_orig.py and build_live.py
--run) runs in that holder's slot. Nothing is added to the environment: live.exe hands its own to the guest, and a
variable more makes the game's start-up allocate differently (gate.py compat_layer).

Not covered: a live.exe whose launcher was killed alone runs on without a slot. A new holder warns when a live.exe or
orig32.exe runs that no holder started.
"""
from __future__ import annotations

import argparse
import atexit
import ctypes
import ctypes.wintypes as w
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parents[2]
NAME = r"Global\aeterna-live-run"
SLOTS_ENV, DIR_ENV, NAME_ENV = "AETERNA_LIVE_SLOTS", "AETERNA_LIVE_LOCK_DIR", "AETERNA_LIVE_LOCK_NAME"  # NAME_ENV: tests
RUNNERS = ("live.exe", "orig32.exe")
WAIT_OBJECT_0, WAIT_ABANDONED_0, WAIT_TIMEOUT = 0x0, 0x80, 0x102
POLL_MS = 500

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi = ctypes.WinDLL("advapi32", use_last_error=True)
k32.CreateMutexW.restype = w.HANDLE
k32.CreateMutexW.argtypes = (ctypes.c_void_p, w.BOOL, w.LPCWSTR)
k32.WaitForSingleObject.restype = w.DWORD
k32.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
k32.WaitForMultipleObjects.restype = w.DWORD
k32.WaitForMultipleObjects.argtypes = (w.DWORD, ctypes.POINTER(w.HANDLE), w.BOOL, w.DWORD)
k32.ReleaseMutex.argtypes = (w.HANDLE,)
k32.CloseHandle.argtypes = (w.HANDLE,)
k32.OpenProcess.restype = w.HANDLE
k32.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
k32.GetProcessTimes.argtypes = (w.HANDLE, *[ctypes.POINTER(w.FILETIME)] * 4)
k32.GetExitCodeProcess.argtypes = (w.HANDLE, ctypes.POINTER(w.DWORD))
k32.CreateToolhelp32Snapshot.restype = w.HANDLE
k32.CreateToolhelp32Snapshot.argtypes = (w.DWORD, w.DWORD)
advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (w.LPCWSTR, w.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p)


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", w.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", w.BOOL)]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", w.DWORD), ("cntThreads", w.DWORD), ("th32ParentProcessID", w.DWORD), ("pcPriClassBase", w.LONG),
                ("dwFlags", w.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = (w.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
_SA: list = []
_OWN: dict = {}  # slot -> the Slot this process holds


def _security() -> SECURITY_ATTRIBUTES | None:
    """Everyone may wait on and release a slot, at any integrity level: an elevated launcher and a normal one share them."""
    if not _SA:
        sd = ctypes.c_void_p()
        ok = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW("D:(A;;GA;;;WD)S:(ML;;NW;;;LW)", 1, ctypes.byref(sd), None)
        _SA.append(SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), sd, False) if ok else None)
    return _SA[0]


def slots() -> int:
    try:
        return max(1, int(os.environ.get(SLOTS_ENV, "1")))
    except ValueError:
        return 1


def name() -> str:
    return os.environ.get(NAME_ENV) or NAME


def lock_dir() -> Path:
    if os.environ.get(DIR_ENV):
        return Path(os.environ[DIR_ENV])
    return Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "aeterna" / "live_lock"


def _mutex(slot: int) -> int:
    sa = _security()
    handle = k32.CreateMutexW(ctypes.byref(sa) if sa else None, False, f"{name()}-{slot}")
    if not handle:
        raise OSError(ctypes.get_last_error(), f"cannot open the live-run lock {name()}-{slot}")
    return handle


def _info_path(slot: int) -> Path:
    return lock_dir() / f"{name().replace(chr(92), '_')}-{slot}.json"


def read_info(slot: int) -> dict | None:
    try:
        return json.loads(_info_path(slot).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def describe(info: dict | None) -> str:
    if not info:
        return "a holder that left no record"
    return (f"pid {info.get('pid')}, {info.get('what')}, since {info.get('since')}, checkout {info.get('checkout')}: "
            f"{info.get('command')}")


def processes() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, image name) of every running process."""
    snap = k32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return {}
    out, entry = {}, PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    ok = k32.Process32FirstW(snap, ctypes.byref(entry))
    while ok:
        out[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
        ok = k32.Process32NextW(snap, ctypes.byref(entry))
    k32.CloseHandle(snap)
    return out


def _created(pid: int) -> int | None:
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    times = [w.FILETIME() for _ in range(4)]
    ok = k32.GetProcessTimes(handle, *map(ctypes.byref, times))
    k32.CloseHandle(handle)
    return (times[0].dwHighDateTime << 32 | times[0].dwLowDateTime) if ok else None


def alive(pid: int) -> bool:
    """pid runs (a process that has ended stays listed while a handle to it is open)."""
    handle = k32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    code = w.DWORD()
    ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
    k32.CloseHandle(handle)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def ancestors(pid: int, procs: dict[int, tuple[int, str]]) -> list[int]:
    """The processes that started pid, its parent first. A parent created after its child is a reused pid: the walk ends."""
    out, born = [], _created(pid)
    while pid in procs and len(out) < 64:
        parent = procs[pid][0]
        parent_born = _created(parent)
        if parent in out or parent_born is None or born is None or parent_born > born:
            break
        out.append(parent)
        pid, born = parent, parent_born
    return out


def unaccounted_runners(procs: dict[int, tuple[int, str]], holders: set[int]) -> list[tuple[int, str]]:
    """The live.exe and orig32.exe processes no slot holder started."""
    return [(pid, image) for pid, (_, image) in sorted(procs.items())
            if image.lower() in RUNNERS and alive(pid) and not holders & set(ancestors(pid, procs))]


class Slot:
    """A held slot (nested_in is None) or the slot of a holder that started this process (nothing to release)."""

    def __init__(self, index: int, handle: int | None, nested_in: dict | None = None):
        self.index, self._handle, self.nested_in = index, handle, nested_in
        if handle is not None:
            _OWN[index] = self
            atexit.register(self.release)

    def release(self) -> None:
        if self._handle is None:
            return
        atexit.unregister(self.release)
        _OWN.pop(self.index, None)
        if (read_info(self.index) or {}).get("pid") == os.getpid():
            _info_path(self.index).unlink(missing_ok=True)
        k32.ReleaseMutex(self._handle)
        k32.CloseHandle(self._handle)
        self._handle = None

    def __enter__(self) -> "Slot":
        return self

    def __exit__(self, *exc) -> None:
        self.release()


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _take(slot: int, handles: list[int], what: str, abandoned: bool, say) -> Slot:
    for k, handle in enumerate(handles):
        if k != slot:
            k32.CloseHandle(handle)
    old = read_info(slot)  # a release removes it; when the last handle went with a killed holder, so did the mutex
    if abandoned or (old and old.get("pid") != os.getpid()):
        say(f"live_lock: the last holder of slot {slot} ended without releasing it ({describe(old)})")
    info = {"pid": os.getpid(), "what": what, "since": time.strftime("%Y-%m-%d %H:%M:%S"), "checkout": str(CHECKOUT),
            "command": subprocess.list2cmdline([Path(sys.executable).name, *sys.argv])}
    path = _info_path(slot)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(info) + "\n", encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    except OSError as error:
        say(f"live_lock: cannot record the holder of slot {slot} in {path} ({error}); waiters will not see who holds it")
    procs = processes()
    holders = {os.getpid()} | {i.get("pid") for k in range(slots()) if k != slot and (i := read_info(k))}
    for pid, image in unaccounted_runners(procs, holders):
        say(f"live_lock: WARNING: {image} pid {pid} runs outside any slot (started by hand, or its launcher was killed)")
    return Slot(slot, handles[slot])


def acquire(what: str, timeout: float | None = None, say=_say) -> Slot:
    """Waits for a free slot (at most timeout seconds: TimeoutError) and holds it. what says what the slot is for."""
    for held in _OWN.values():  # this process holds one already
        return Slot(held.index, None, read_info(held.index))
    n = slots()
    handles = [_mutex(k) for k in range(n)]
    mine = set(ancestors(os.getpid(), processes()))
    for k in range(n):
        info = read_info(k)
        if info and info.get("pid") in mine:
            got = k32.WaitForSingleObject(handles[k], 0)
            if got == WAIT_TIMEOUT:  # still held by the holder that started this process
                for handle in handles:
                    k32.CloseHandle(handle)
                return Slot(k, None, info)
            if got in (WAIT_OBJECT_0, WAIT_ABANDONED_0):
                return _take(k, handles, what, got == WAIT_ABANDONED_0, say)
    array = (w.HANDLE * n)(*handles)
    end = None if timeout is None else time.monotonic() + timeout
    shown = None
    while True:
        got = k32.WaitForMultipleObjects(n, array, False, POLL_MS)
        if WAIT_OBJECT_0 <= got < WAIT_OBJECT_0 + n:
            return _take(got - WAIT_OBJECT_0, handles, what, False, say)
        if WAIT_ABANDONED_0 <= got < WAIT_ABANDONED_0 + n:
            return _take(got - WAIT_ABANDONED_0, handles, what, True, say)
        if got != WAIT_TIMEOUT:
            error = ctypes.get_last_error()
            for handle in handles:
                k32.CloseHandle(handle)
            raise OSError(error, "waiting for the live-run lock failed")
        held = "\n".join(f"  slot {k}: {describe(read_info(k))}" for k in range(n))
        if held != shown:
            say(f"live_lock: {what} waits for a live-run slot ({n} on this machine, {SLOTS_ENV}); held by\n{held}")
            shown = held
        if end is not None and time.monotonic() >= end:
            for handle in handles:
                k32.CloseHandle(handle)
            raise TimeoutError(f"no live-run slot free within {timeout} s; held by\n{held}")


def status() -> str:
    lines = []
    for k in range(slots()):
        if k in _OWN:
            lines.append(f"slot {k}: held by this process, {describe(read_info(k))}")
            continue
        handle = _mutex(k)
        got = k32.WaitForSingleObject(handle, 0)
        if got in (WAIT_OBJECT_0, WAIT_ABANDONED_0):
            k32.ReleaseMutex(handle)
        lines.append(f"slot {k}: " + ("held by " + describe(read_info(k)) if got == WAIT_TIMEOUT else "free"))
        k32.CloseHandle(handle)
    procs = processes()
    runners = [(pid, image) for pid, (_, image) in sorted(procs.items()) if image.lower() in RUNNERS and alive(pid)]
    lines += [f"{image} pid {pid} runs" for pid, image in runners] or ["no live.exe or orig32.exe runs"]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="verb")
    run = sub.add_parser("run", help="run a command in a slot")
    run.add_argument("command", nargs=argparse.REMAINDER)
    args = ap.parse_args(argv)
    if args.verb != "run":
        print(status())
        return 0
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        ap.error("run needs a command")
    with acquire("live_lock.py run"):
        return subprocess.call(command)


if __name__ == "__main__":
    sys.exit(main())
