"""The live-run slots every launcher of live.exe and orig32.exe takes: a few ordinary runs may share the machine; a
speed measurement, a record compared with the original, the gate and a launch of the original have it to themselves.

    with live_lock.acquire("gate.py run"):             wait for the machine to itself (exclusive: the default); hold
        ...                                             it while the run lasts
    with live_lock.acquire("build_live.py --run", exclusive=False):   wait for one shared slot; hold it
    slot = live_lock.acquire("...")                     the same, released by slot.release() or when the process ends

    python scripts/lift/live_lock.py                    the slot count, which slots are held, by whom and in which
                                                        mode, who waits, and which live.exe / orig32.exe run
    python scripts/lift/live_lock.py run [--exclusive] -- <command>   run a command (live.exe by hand) in one shared
                                                        slot, or with --exclusive with the machine to itself
    python scripts/lift/live_lock.py wait [--timeout S] exit 0 as soon as a slot is free, 1 after S seconds; takes none

The owner's rules: at most one live.exe or orig32.exe run at a time, across all worktrees and sessions (2026-11-28);
from 2026-12-01 up to N ordinary runs share the machine, while speed measurements, records compared with the original,
full gate runs and launches of the original keep it to themselves. N is the "slots" of slots.json in the record folder,
%LOCALAPPDATA%\\aeterna\\live_lock\\slots.json: {"slots": N, "decided": "<who decided it, when>"}, N from 1 to
MAX_SLOTS (3). The orchestrator writes it; these tools never do. Without the file, or when it gives no such N, N is 1.
No environment variable sets it: a variable more in a launcher's environment reaches live.exe's guest.

A slot is a named mutex, Global\\aeterna-live-run-<k>. A shared holder takes any one free slot below N. An exclusive
holder takes every slot, 0 to MAX_SLOTS - 1 whatever N is (so a run left in a slot above a lowered N still excludes it),
one at a time in index order: of two exclusive takers the one that has slot 0 gets the others, and neither can hold a
slot the other needs first. A shared taker waits behind every exclusive taker recorded in waiting\\ (below) that began
to wait before it, so a stream of shared runs cannot starve an exclusive one; a shared taker that came first may still
take a slot. Exclusive is acquire's default; each launcher's docstring says which mode it takes and why. A launcher
started by a holder runs in its holder's slot(s), in its holder's mode (a warning when it asked for the machine to
itself and its holder is shared).

An older checkout's live_lock.py knows slot 0 only (Global\\aeterna-live-run-0, a record without a mode). An exclusive
taker needs slot 0, so an old holder still excludes it. But an old holder can share the machine with new shared runs
in slots 1 and 2 (taking slot 0, it waits for their live.exe to end, to it runs outside any slot, but not for those
started after it): that is why a lane merges this before it measures.

Windows releases a mutex whose owner ends without releasing it, so a killed launcher frees its slots, and the next
holder is told. The holder's pid, command, checkout, start and mode are in a JSON file per slot in
%LOCALAPPDATA%\\aeterna\\live_lock (AETERNA_LIVE_LOCK_DIR overrides it): a waiter prints them, again each time they
change, and goes on waiting. Waiters open the record with delete sharing, so a read never stops the holder
replacing or removing it; a holder that still cannot write it (another program keeps it open) gives the slot back and
fails, as its launchers would not find it. A launcher started by a holder (gate.py's compare_orig.py and build_live.py
--run) runs in that holder's slot. Nothing is added to the environment: live.exe hands its own to the guest, and a
variable more makes the game's start-up allocate differently (gate.py compat_layer).

What a holder starts ends with it: the first time a process really takes a slot it puts itself in a job object of its
own that kills every process in it when its last handle closes (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE), and the handle is
the holder's alone. Every process it starts from then on (a launcher, live.exe, orig32.exe, live_profile.exe) is in
the job, so a holder killed alone (a tool call's time limit, taskkill without /T) takes them with it, and so does one
that ends normally. Should Windows refuse the job, the holder says so and holds the slot without it. A new holder that
finds a live.exe or orig32.exe running that no holder started (started by hand, or left by a launcher of an older
version) waits for it to end, saying which, within acquire's timeout; acquire(ignore_strays=True) and "live_lock.py
run --ignore-strays" only warn, as before. Only the machine's slots (NAME) account for live.exe and orig32.exe: the
slots of a mutex name of tests' own (AETERNA_LIVE_LOCK_NAME) account only for the image names that
AETERNA_LIVE_LOCK_RUNNERS lists (none when it is not set), so a test's holder never waits for a real run (runners()).
A waiter for a slot leaves a record in <record folder>\\waiting\\<pid>.json (what, mode, checkout, since, command)
while it waits; status() lists the live ones, oldest first, and removes the records of ended ones. The only order
enforced is a shared taker's behind an earlier exclusive waiter; otherwise which waiter gets a freed slot is Windows'
choice.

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
DIR_ENV, NAME_ENV = "AETERNA_LIVE_LOCK_DIR", "AETERNA_LIVE_LOCK_NAME"  # NAME_ENV: tests
RUNNERS_ENV = "AETERNA_LIVE_LOCK_RUNNERS"  # tests: the runner image names of a NAME_ENV namespace (runners())
MAX_SLOTS = 3  # slots.json's N is 1..MAX_SLOTS; an exclusive holder takes all of them
SLOTS_FILE = "slots.json"  # in lock_dir(): {"slots": N, "decided": "<text>"} (module text)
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


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", w.LARGE_INTEGER), ("PerJobUserTimeLimit", w.LARGE_INTEGER), ("LimitFlags", w.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", w.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD),
                ("SchedulingClass", w.DWORD)]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", ctypes.c_ulonglong * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JOB_EXTENDED_LIMIT_INFORMATION = 9
k32.CreateJobObjectW.restype = w.HANDLE
k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, w.LPCWSTR)
k32.SetInformationJobObject.argtypes = (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD)
k32.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
k32.GetCurrentProcess.restype = w.HANDLE
_SA: list = []
_OWN: dict = {}  # slot -> the Slot this process holds
_JOB: list = []  # [the job handle, or None when Windows refused it]: this process's kill-on-close job (_join_job)


def _security() -> SECURITY_ATTRIBUTES | None:
    """Everyone may wait on and release a slot, at any integrity level: an elevated launcher and a normal one share them."""
    if not _SA:
        sd = ctypes.c_void_p()
        ok = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW("D:(A;;GA;;;WD)S:(ML;;NW;;;LW)", 1, ctypes.byref(sd), None)
        _SA.append(SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), sd, False) if ok else None)
    return _SA[0]


def slots_decision() -> tuple[int, str]:
    """N, the shared slots, and where it comes from: lock_dir()'s slots.json when it gives "slots" as a whole number
    from 1 to MAX_SLOTS, else 1 (module text)."""
    path = lock_dir() / SLOTS_FILE
    try:
        with open_shared(path) as f:
            data = json.loads(f.read().lstrip("\ufeff"))  # a byte order mark (PowerShell 5's Out-File) is no error
    except FileNotFoundError:
        return 1, f"no {path}: 1"
    except (OSError, ValueError) as error:
        return 1, f"{path} is not readable JSON ({error}): 1"
    n = data.get("slots") if isinstance(data, dict) else None
    if type(n) is not int or not 1 <= n <= MAX_SLOTS:
        return 1, f"{path} gives no \"slots\" from 1 to {MAX_SLOTS} ({json.dumps(data)[:200]}): 1"
    return n, f"{path}, decided: {data.get('decided')}"


def slots() -> int:
    return slots_decision()[0]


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
    mode = f" ({info['mode']})" if info.get("mode") else ""
    return (f"pid {info.get('pid')}, {info.get('what')}{mode}, since {info.get('since')}, checkout {info.get('checkout')}: "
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


def runners() -> tuple[str, ...]:
    """The image names of the runs the slots of name() account for: live.exe and orig32.exe for the machine's slots;
    for a mutex name of tests' own only those RUNNERS_ENV lists, comma-separated (none when it is not set)."""
    if name() == NAME:
        return RUNNERS
    return tuple(n.strip().lower() for n in os.environ.get(RUNNERS_ENV, "").split(",") if n.strip())


def unaccounted_runners(procs: dict[int, tuple[int, str]], holders: set[int]) -> list[tuple[int, str]]:
    """The runner processes (runners(): live.exe and orig32.exe for the machine's slots) no slot holder started."""
    images = runners()
    return [(pid, image) for pid, (_, image) in sorted(procs.items())
            if image.lower() in images and alive(pid) and not holders & set(ancestors(pid, procs))]


class Slot:
    """A held slot (nested_in is None), with the others an exclusive holder took in .more (released with it); or the
    slot of a holder that started this process (nested_in its record; nothing to release). mode: "exclusive" or
    "shared", a nested one's its holder's; None for a checkout lock or an older live_lock.py's record."""

    def __init__(self, index: int | str, handle: int | None, nested_in: dict | None = None, mode: str | None = None):
        self.index, self._handle, self.nested_in = index, handle, nested_in
        self.mode = (nested_in or {}).get("mode") if handle is None else mode
        self.more: list[Slot] = []
        if handle is not None:
            _OWN[index] = self
            atexit.register(self.release)

    @property
    def indices(self) -> list:
        return [self.index, *(s.index for s in self.more)]

    def release(self) -> None:
        for more in reversed(self.more):  # an exclusive holder gives slot 0 back last
            more.release()
        self.more = []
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


def _join_job(say) -> None:
    """Puts this process, once, in a job object of its own that kills every process in it when its handle (this
    process's alone, not inheritable) closes: what a slot holder starts ends with it (module text)."""
    if _JOB:
        return
    job = k32.CreateJobObjectW(None, None)
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (job and k32.SetInformationJobObject(job, JOB_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info))
            and k32.AssignProcessToJobObject(job, k32.GetCurrentProcess())):
        _JOB.append(job)
        return
    error = ctypes.get_last_error()
    if job:
        k32.CloseHandle(job)
    _JOB.append(None)
    say(f"live_lock: WARNING: Windows did not put this slot holder in a kill-on-close job (error {error}): what it starts "
        f"can outlive it")


def _settle(held: Slot, what: str, say, end: float | None = None, ignore_strays: bool = False) -> Slot:
    """held, once no live.exe or orig32.exe runs that no slot holder started (module text), unless ignore_strays."""
    _join_job(say)
    label = "every slot (exclusive)" if held.mode == "exclusive" else f"slot {held.index}"
    shown = None
    while True:
        holders = {os.getpid()} | {i.get("pid") for k in range(MAX_SLOTS) if k not in held.indices and (i := read_info(k))}
        strays = ", ".join(f"{image} pid {pid}" for pid, image in unaccounted_runners(processes(), holders))
        if not strays:
            return held
        if ignore_strays:
            say(f"live_lock: WARNING: {strays} runs outside any slot (started by hand, or its launcher was killed)")
            return held
        if strays != shown:
            say(f"live_lock: {what} holds {label} and waits for {strays}, which runs outside any slot (started by "
                f"hand, or its launcher was killed): end it with taskkill /F /T /PID <pid>, or let it end")
            shown = strays
        if end is not None and time.monotonic() >= end:
            held.release()
            raise TimeoutError(f"{strays} runs outside any slot and did not end within the wait")
        time.sleep(POLL_MS / 1000)


def _hold(slot: int | str, handle: int, what: str, abandoned: bool, say, checkout: Path = CHECKOUT,
          mode: str | None = None) -> Slot:
    """Writes the record of the lock this process has just got (a slot, with its mode, or a checkout lock: a str)."""
    label = f"slot {slot}" if isinstance(slot, int) else f"the lock of {checkout}"
    old = read_info(slot)  # a release removes it; when the last handle went with a killed holder, so did the mutex
    if abandoned or (old and old.get("pid") != os.getpid()):
        say(f"live_lock: the last holder of {label} ended without releasing it ({describe(old)})")
    info = {"pid": os.getpid(), "what": what, "since": time.strftime("%Y-%m-%d %H:%M:%S"), "checkout": str(checkout),
            "command": subprocess.list2cmdline([Path(sys.executable).name, *sys.argv]), **({"mode": mode} if mode else {})}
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
    return Slot(slot, handle, mode=mode)


def _waiting_path(pid: int) -> Path:
    return lock_dir() / "waiting" / f"{pid}.json"


def _record_waiter(what: str, mode: str, since: float) -> Path | None:
    """This process's waiter record (module text), since the time its acquire began; None when it cannot be written
    (the wait goes on unlisted)."""
    path = _waiting_path(os.getpid())
    info = {"pid": os.getpid(), "what": what, "mode": mode, "since": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(since)),
            "since_s": since, "created": _created(os.getpid()), "checkout": str(CHECKOUT),
            "command": subprocess.list2cmdline([Path(sys.executable).name, *sys.argv])}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp")
        tmp.write_text(json.dumps(info) + "\n", encoding="utf-8", newline="\n")
        _retry(lambda: _replace(tmp, path))
        return path
    except OSError:
        return None


def waiters() -> list[dict]:
    """The records of the processes waiting for a live-run slot, the longest waiting first. A record whose process has
    ended (or whose pid another process has now) is removed."""
    folder, out = lock_dir() / "waiting", []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            with open_shared(path) as f:
                info = json.loads(f.read())
        except (OSError, ValueError):  # removed meanwhile (records are replaced whole, never written in place)
            continue
        pid = info.get("pid")
        if isinstance(pid, int) and alive(pid) and _created(pid) == info.get("created"):
            out.append(info)
        else:
            with contextlib.suppress(OSError):
                path.unlink()
    return sorted(out, key=lambda i: (i.get("since_s", 0.0), i.get("pid", 0)))


def exclusive_ahead(since: float) -> list[dict]:
    """The exclusive takers recorded as waiting (waiters()) since no later than since: a shared taker whose acquire
    began at since waits behind them (module text)."""
    return [i for i in waiters() if i.get("mode") == "exclusive" and i.get("pid") != os.getpid() and i.get("since_s", 0.0) <= since]


def _held_text(n: int) -> str:
    """A waiter's view of the slots: the records of slots 0..n-1, and of any slot above that has one."""
    shown = [(k, read_info(k)) for k in range(MAX_SLOTS)]
    return "\n".join(f"  slot {k}: {describe(info) if info else 'no holder recorded'}" for k, info in shown if k < n or info)


def _nested(slot: Slot, exclusive: bool, what: str, say) -> Slot:
    """The slot of this process's holder (itself, or the holder that started it), said when it is not what was asked."""
    if exclusive and slot.mode != "exclusive":
        how = "shared" if slot.mode == "shared" else "with an older live_lock.py, which knows slot 0 only"
        say(f"live_lock: WARNING: {what} asks for the machine to itself but runs in slot {slot.index} of its holder, "
            f"held {how} ({describe(slot.nested_in)}): other runs may share the machine")
    return slot


def _wait_failed() -> OSError:
    return OSError(ctypes.get_last_error(), "waiting for the live-run lock failed")


def _take_shared(what: str, say, end: float | None, timeout: float | None, since: float) -> Slot:
    """One free slot below N (slots(), read again at every look), once no exclusive taker that came first waits."""
    handles = [_mutex(k) for k in range(MAX_SLOTS)]
    shown, record, got_k, abandoned = None, None, None, False
    try:
        while True:
            n, ahead = slots(), exclusive_ahead(since)
            if ahead:
                time.sleep(POLL_MS / 1000)
            else:
                got = k32.WaitForMultipleObjects(n, (w.HANDLE * n)(*handles[:n]), False, POLL_MS)
                if WAIT_OBJECT_0 <= got < WAIT_OBJECT_0 + n:
                    got_k = got - WAIT_OBJECT_0
                    break
                if WAIT_ABANDONED_0 <= got < WAIT_ABANDONED_0 + n:
                    got_k, abandoned = got - WAIT_ABANDONED_0, True
                    break
                if got != WAIT_TIMEOUT:
                    raise _wait_failed()
            if record is None:
                record = _record_waiter(what, "shared", since) or False
            behind = f" behind an exclusive taker that waits since {ahead[0].get('since')} ({describe(ahead[0])})" if ahead else ""
            held = _held_text(n)
            if (behind, held) != shown:
                say(f"live_lock: {what} waits for a live-run slot (shared, {n} on this machine){behind}; held by\n{held}")
                shown = behind, held
            if end is not None and time.monotonic() >= end:
                raise TimeoutError(f"no live-run slot free within {timeout} s{behind}; held by\n{held}")
    finally:
        for k, handle in enumerate(handles):
            if k != got_k:
                k32.CloseHandle(handle)
        if record:
            with contextlib.suppress(OSError):
                _retry(lambda: record.unlink(missing_ok=True))
    return _hold(got_k, handles[got_k], what, abandoned, say, mode="shared")


def _take_exclusive(what: str, say, end: float | None, timeout: float | None, since: float) -> Slot:
    """Every slot, 0 to MAX_SLOTS - 1 in index order (module text); on a timeout or an error the slots taken so far are
    given back."""
    handles = [_mutex(k) for k in range(MAX_SLOTS)]
    taken: list[Slot] = []
    shown, record = None, None
    try:
        for k in range(MAX_SLOTS):
            while True:
                got = k32.WaitForSingleObject(handles[k], 0 if record is None else POLL_MS)
                if got in (WAIT_OBJECT_0, WAIT_ABANDONED_0):
                    handle, handles[k] = handles[k], None  # _hold closes it when it cannot write the record
                    taken.append(_hold(k, handle, what, got == WAIT_ABANDONED_0, say, mode="exclusive"))
                    break
                if got != WAIT_TIMEOUT:
                    raise _wait_failed()
                if record is None:
                    record = _record_waiter(what, "exclusive", since) or False
                    continue
                held = _held_text(slots())
                if held != shown:
                    say(f"live_lock: {what} waits for a live-run slot (exclusive: it takes all {MAX_SLOTS} in index order, "
                        f"holds {k} and waits for slot {k}); held by\n{held}")
                    shown = held
                if end is not None and time.monotonic() >= end:
                    raise TimeoutError(f"no live-run slot free within {timeout} s for an exclusive holder (slot {k} not "
                                       f"free; the {k} slot(s) taken before it are given back); held by\n{held}")
    except BaseException:
        for slot in reversed(taken):
            slot.release()
        raise
    finally:
        for handle in handles:
            if handle is not None:
                k32.CloseHandle(handle)
        if record:
            with contextlib.suppress(OSError):
                _retry(lambda: record.unlink(missing_ok=True))
    taken[0].more = taken[1:]
    return taken[0]


def acquire(what: str, timeout: float | None = None, say=_say, ignore_strays: bool = False, exclusive: bool = True) -> Slot:
    """Waits for the machine to itself (exclusive, the default: every slot) or, exclusive=False, for one shared slot,
    at most timeout seconds (TimeoutError), and holds it. what says what it is for. Taken, it also waits for live.exe
    and orig32.exe runs that no holder started (module text) unless ignore_strays. In a process that holds a slot, or
    that a holder started, it takes nothing: the run is in that holder's slot(s) and mode (module text)."""
    for held in [s for s in _OWN.values() if isinstance(s.index, int)]:  # this process holds a slot already
        nested = Slot(held.index, None, read_info(held.index))
        nested.mode = held.mode
        return _nested(nested, exclusive, what, say)
    since = time.time()
    end = None if timeout is None else time.monotonic() + timeout
    mine = set(ancestors(os.getpid(), processes()))
    for k in range(MAX_SLOTS):
        info = read_info(k)
        if info and info.get("pid") in mine:
            handle = _mutex(k)
            got = k32.WaitForSingleObject(handle, 0)
            if got in (WAIT_OBJECT_0, WAIT_ABANDONED_0):  # that holder has gone: slots are taken below as by any taker
                k32.ReleaseMutex(handle)
            k32.CloseHandle(handle)
            if got == WAIT_TIMEOUT:  # still held by the holder that started this process
                return _nested(Slot(k, None, info), exclusive, what, say)
    held = (_take_exclusive if exclusive else _take_shared)(what, say, end, timeout, since)
    return _settle(held, what, say, end, ignore_strays)


def free_slot(timeout: float | None = None, say=_say) -> bool:
    """True as soon as a live-run slot is free (taken and given back at once, as status() looks), False when none
    has been within timeout seconds. Takes no slot."""
    end = None if timeout is None else time.monotonic() + timeout
    shown = None
    while True:
        for k in range(slots()):
            handle = _mutex(k)
            got = k32.WaitForSingleObject(handle, 0)
            if got in (WAIT_OBJECT_0, WAIT_ABANDONED_0):
                k32.ReleaseMutex(handle)
            k32.CloseHandle(handle)
            if got in (WAIT_OBJECT_0, WAIT_ABANDONED_0) and k not in _OWN:
                return True
        held = "\n".join(f"  slot {k}: {describe(read_info(k))}" for k in range(slots()))
        if held != shown:
            say(f"live_lock: waiting for a free live-run slot; held by\n{held}")
            shown = held
        if end is not None and time.monotonic() >= end:
            say(f"live_lock: no live-run slot free within {timeout} s")
            return False
        time.sleep(POLL_MS / 1000)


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
    n, why = slots_decision()
    lines = [f"live-run slots: {n} ({why}); a shared holder takes one, an exclusive holder all {MAX_SLOTS}"]
    for k in range(MAX_SLOTS):
        info = read_info(k)
        if k in _OWN:
            line = f"held by this process, {describe(info)}"
        else:
            handle = _mutex(k)
            got = k32.WaitForSingleObject(handle, 0)
            if got in (WAIT_OBJECT_0, WAIT_ABANDONED_0):
                k32.ReleaseMutex(handle)
            k32.CloseHandle(handle)
            line = "held by " + describe(info) if got == WAIT_TIMEOUT else "free"
        if k >= n and (line == "free" or (info or {}).get("mode") == "exclusive"):
            continue  # above N: shown when a shared holder (left from a larger N) or an older live_lock.py has it
        if line != "free" and info and not info.get("mode"):
            line += " (no mode recorded: an older live_lock.py, which knows slot 0 only)"
        lines.append(f"slot {k}{' (above N)' if k >= n else ''}: {line}")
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
    lines += [f"waiting for a slot: {describe(info)}" for info in waiters()]
    procs = processes()
    runners = [(pid, image) for pid, (_, image) in sorted(procs.items()) if image.lower() in RUNNERS and alive(pid)]
    lines += [f"{image} pid {pid} runs" for pid, image in runners] or ["no live.exe or orig32.exe runs"]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="verb")
    run = sub.add_parser("run", help="run a command in one shared slot (an ordinary run), or with --exclusive in all")
    run.add_argument("--ignore-strays", action="store_true",
                     help="only warn about a live.exe or orig32.exe that runs outside any slot; do not wait for it")
    run.add_argument("--exclusive", action="store_true",
                     help="take every slot: the machine to this command alone (a speed figure, a record compared with "
                          "the original); default: one shared slot")
    run.add_argument("command", nargs=argparse.REMAINDER)
    wait = sub.add_parser("wait", help="exit 0 as soon as a live-run slot is free, 1 at the timeout; takes no slot")
    wait.add_argument("--timeout", type=float, default=None, help="seconds (default: no limit)")
    args = ap.parse_args(argv)
    if args.verb == "wait":
        return 0 if free_slot(args.timeout) else 1
    if args.verb != "run":
        print(status())
        return 0
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        ap.error("run needs a command")
    with checkout_lock("live_lock.py run"), acquire("live_lock.py run", ignore_strays=args.ignore_strays,
                                                    exclusive=args.exclusive):
        return subprocess.call(command)


if __name__ == "__main__":
    sys.exit(main())
