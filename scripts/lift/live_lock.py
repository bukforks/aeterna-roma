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
time they change, and goes on waiting. Waiters open the record with delete sharing, so a read never stops the holder
replacing or removing it; a holder that still cannot write it (another program keeps it open) gives the slot back and
fails, as its launchers would not find it. A launcher started by a holder (gate.py's compare_orig.py and build_live.py
--run) runs in that holder's slot. Nothing is added to the environment: live.exe hands its own to the guest, and a
variable more makes the game's start-up allocate differently (gate.py compat_layer).

Not covered: a live.exe whose launcher was killed alone runs on without a slot. A new holder warns when a live.exe or
orig32.exe runs that no holder started.

    with live_lock.checkout_lock("build_live.py"):    wait for this checkout's lock; hold it

One checkout's builds and runs share generated/lifted/live (lifted.dll, live.exe, last_run.txt, the profile): a build
must not relink what a run of the same checkout is waiting to start, and two runs must not share a log. The checkout
lock is a named mutex of its own, Local\\aeterna-checkout-<first 16 hex digits of the SHA-1 of the checkout's
normalised path>, with a record and nesting as a slot's (a launcher started by the holder runs under its lock). It is
taken before the live-run slot, never while holding one: build_live.py, gate.py, compare_orig.py and battle_ticks.py
run hold it for all they do, profile_live.py while it copies and builds from a checkout, and "live_lock.py run" before
it takes the slot. live_private.py does not take it: it only reads a checkout's build, and it is the compile check
that may run while that checkout's run waits for a slot.
"""
from __future__ import annotations

import argparse
import atexit
import contextlib
import ctypes
import ctypes.wintypes as w
import hashlib
import json
import msvcrt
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
RETRY_S = 2.0  # how long a holder retries writing or removing its record while another program has it open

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
k32.CreateFileW.restype = w.HANDLE
k32.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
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


def checkout_name(root: Path = CHECKOUT) -> str:
    """The mutex name of a checkout's lock (checkout_lock)."""
    key = hashlib.sha1(os.path.normcase(str(Path(root).resolve())).encode("utf-8")).hexdigest()[:16]
    return f"Local\\aeterna-checkout-{key}"


def _full_name(slot: int | str) -> str:
    """A live-run slot's mutex name; a checkout lock's (a str) is its own name."""
    return slot if isinstance(slot, str) else f"{name()}-{slot}"


def _mutex(slot: int | str) -> int:
    sa = _security()
    handle = k32.CreateMutexW(ctypes.byref(sa) if sa else None, False, _full_name(slot))
    if not handle:
        raise OSError(ctypes.get_last_error(), f"cannot open the lock {_full_name(slot)}")
    return handle


def _info_path(slot: int | str) -> Path:
    return lock_dir() / f"{_full_name(slot).replace(chr(92), '_')}.json"


def open_shared(path: Path):
    """path opened for reading with read, write and delete sharing. Python's open() shares no delete access: a waiter
    reading the record with it would make the holder's os.replace or unlink of the record fail (a sharing violation)."""
    handle = k32.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x80, None)  # GENERIC_READ, all sharing, OPEN_EXISTING
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())  # FileNotFoundError when there is none
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY)
    except OSError:
        k32.CloseHandle(handle)
        raise
    return open(fd, encoding="utf-8")


def _replace(src: Path, dst: Path) -> None:
    """os.replace, also while a waiter has dst open (open_shared): MoveFileEx cannot replace a file that is open, but a
    file open with delete sharing can be removed (its name goes at once) and the name used again."""
    try:
        os.replace(src, dst)
    except PermissionError:
        dst.unlink(missing_ok=True)
        os.rename(src, dst)


def _retry(action):
    """action(), again while it fails because another program has the file open without delete sharing (or, on a file
    system without POSIX deletes, a removed file's name lingers while it is open), for at most RETRY_S seconds."""
    end = time.monotonic() + RETRY_S
    while True:
        try:
            return action()
        except (PermissionError, FileExistsError):
            if time.monotonic() >= end:
                raise
            time.sleep(0.02)


def read_info(slot: int) -> dict | None:
    for _ in range(10):
        try:
            with open_shared(_info_path(slot)) as f:
                return json.loads(f.read())
        except FileNotFoundError:
            return None
        except (OSError, ValueError):  # being removed (delete pending), or another program has it open without sharing
            time.sleep(0.01)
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
        handle, self._handle = self._handle, None
        try:
            if (read_info(self.index) or {}).get("pid") == os.getpid():
                _retry(lambda: _info_path(self.index).unlink(missing_ok=True))
        except OSError as error:  # the next holder replaces it
            _say(f"live_lock: cannot remove the record of slot {self.index} ({error}); the slot is released")
        finally:
            k32.ReleaseMutex(handle)
            k32.CloseHandle(handle)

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
    held = _hold(slot, handles[slot], what, abandoned, say)
    procs = processes()
    holders = {os.getpid()} | {i.get("pid") for k in range(slots()) if k != slot and (i := read_info(k))}
    for pid, image in unaccounted_runners(procs, holders):
        say(f"live_lock: WARNING: {image} pid {pid} runs outside any slot (started by hand, or its launcher was killed)")
    return held


def _hold(slot: int | str, handle: int, what: str, abandoned: bool, say, checkout: Path = CHECKOUT) -> Slot:
    """Writes the record of the lock this process has just got (a slot, or a checkout lock: a str)."""
    label = f"slot {slot}" if isinstance(slot, int) else f"the lock of {checkout}"
    old = read_info(slot)  # a release removes it; when the last handle went with a killed holder, so did the mutex
    if abandoned or (old and old.get("pid") != os.getpid()):
        say(f"live_lock: the last holder of {label} ended without releasing it ({describe(old)})")
    info = {"pid": os.getpid(), "what": what, "since": time.strftime("%Y-%m-%d %H:%M:%S"), "checkout": str(checkout),
            "command": subprocess.list2cmdline([Path(sys.executable).name, *sys.argv])}
    path = _info_path(slot)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(info) + "\n", encoding="utf-8", newline="\n")
        _retry(lambda: _replace(tmp, path))
    except OSError as error:
        # A launcher this process starts finds its slot by the record: without one it would wait for this slot for ever.
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        k32.ReleaseMutex(handle)
        k32.CloseHandle(handle)
        raise OSError(f"live_lock: cannot record the holder of {label} in {path} ({error}); the {label} is not taken "
                      f"(another program holding the file open? {DIR_ENV} names another folder)") from error
    return Slot(slot, handle)


def acquire(what: str, timeout: float | None = None, say=_say) -> Slot:
    """Waits for a free slot (at most timeout seconds: TimeoutError) and holds it. what says what the slot is for."""
    for held in [s for s in _OWN.values() if isinstance(s.index, int)]:  # this process holds a slot already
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


def checkout_lock(what: str, root: Path = CHECKOUT, timeout: float | None = None, say=_say) -> Slot:
    """Waits for the lock of the checkout root (at most timeout seconds: TimeoutError) and holds it; nested, holding
    nothing more, in a process that holds it already or that its holder started. Take it before a live-run slot."""
    key = checkout_name(root)
    if key in _OWN:
        return Slot(key, None, read_info(key))
    handle = _mutex(key)
    info = read_info(key)
    if info and info.get("pid") in set(ancestors(os.getpid(), processes())):
        got = k32.WaitForSingleObject(handle, 0)
        if got == WAIT_TIMEOUT:  # still held by the holder that started this process
            k32.CloseHandle(handle)
            return Slot(key, None, info)
        if got in (WAIT_OBJECT_0, WAIT_ABANDONED_0):
            return _hold(key, handle, what, got == WAIT_ABANDONED_0, say, root)
    end = None if timeout is None else time.monotonic() + timeout
    shown = None
    while True:
        got = k32.WaitForSingleObject(handle, POLL_MS)
        if got in (WAIT_OBJECT_0, WAIT_ABANDONED_0):
            return _hold(key, handle, what, got == WAIT_ABANDONED_0, say, root)
        if got != WAIT_TIMEOUT:
            error = ctypes.get_last_error()
            k32.CloseHandle(handle)
            raise OSError(error, "waiting for the checkout lock failed")
        held = describe(read_info(key))
        if held != shown:
            say(f"live_lock: {what} waits for the lock of checkout {root} ({key}); held by {held}")
            shown = held
        if end is not None and time.monotonic() >= end:
            k32.CloseHandle(handle)
            raise TimeoutError(f"the lock of checkout {root} is not free within {timeout} s; held by {held}")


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
    key = checkout_name()
    if key in _OWN:
        lines.append(f"lock of this checkout ({CHECKOUT}): held by this process")
    else:
        handle = _mutex(key)
        got = k32.WaitForSingleObject(handle, 0)
        if got in (WAIT_OBJECT_0, WAIT_ABANDONED_0):
            k32.ReleaseMutex(handle)
        lines.append(f"lock of this checkout ({CHECKOUT}): " + ("held by " + describe(read_info(key)) if got == WAIT_TIMEOUT else "free"))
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
    with checkout_lock("live_lock.py run"), acquire("live_lock.py run"):
        return subprocess.call(command)


if __name__ == "__main__":
    sys.exit(main())
