"""Watches a program from outside for records the live-run rungs compare (scripts/lift/compare_rungs.py): its top-level
windows, the messages it sends to OutputDebugString (where empire.retail.dll writes its log), and, once it has run, a
copy of the mods.log.txt the game writes.

    python scripts/lift/watch_rungs.py watch --windows --log    start this first, then the game: it records until the game has ended
    python scripts/lift/watch_rungs.py vfs-log                  after the game has run: copies the mods.log.txt and gfx.log.txt it wrote
    python scripts/lift/watch_rungs.py selftest                 the whole flow on a stand-in program

    --exe live.exe   another program than Rome2.exe (live.exe is the lifted runner)
    --windows        record the program's top-level windows
    --log            record its OutputDebugString messages (at least one of the two)
    --seconds N      stop after N seconds, the program running or not (default: when it has ended)
    --records DIR    the folder the records go to (default generated/lifted/d3d_watch/)
    --profile DIR    vfs-log: the folder that stands for the application data (default %APPDATA%; for live.exe
                     generated/lifted/live/profile, the --profile build_live.py runs it with)
    --game-folder N  vfs-log: the game's folder under The Creative Assembly (default Rome2; Rome2_autotest for a run
                     with -sptest, scripts/lift/run_original.py)
    --image EXE      vfs-log: the program that wrote the files, named with its hashes in the provenance

Beside the records each verb writes a provenance (scripts/lift/provenance.py): <role>_rungs_provenance.json (watch:
the images of the processes it saw) and <role>_profile_provenance.json (vfs-log: the folder, the files' times and
--image). A record of the original without one, or of another build than the pinned 2023 one, is not compared.

No elevated prompt is needed. Standard library only. This is run by hand, for one launch, and ends with it:
scripts/lift/watch_game.py's monitor does not start it and is not changed by it. The files the program opens, which
the VFS rung compares, are recorded by that monitor, not here. It takes no live-run slot (it starts no program): the
records compared with the original are made by run_original.py and watch_lifted.py, which hold the machine
exclusively (scripts/lift/live_lock.py), so that the one Rome2.exe or live.exe watched is the only run.

THE RECORDS, in generated/lifted/d3d_watch/ beside the Direct3D ones, each also kept as <role>_<date>_<time>_<kind>.txt,
which no later run overwrites. <role> is "original" for Rome2.exe and "lifted" for live.exe, as in watch_game.py.
  <role>_windows.txt  one line each time a top-level window of the program is first seen or seen changed, in the
                      order seen: "<window> class=... classstyle=0x... style=0x... exstyle=0x... pos=X,Y window=WxH
                      client=WxH dpiawareness=N dpi=N visible=0|1 iconic=0|1 title=...", windows numbered by their
                      first line; "<window> gone" when it is no longer listed. Positions and sizes are in pixels of
                      the screen (this tool reads them per-monitor DPI aware). A program that is not DPI aware (its
                      window's dpiawareness 0, as GetAwarenessFromDpiAwarenessContext gives it) is scaled by Windows:
                      a stand-in that asked for 640x480 at 10,20 showed as 960x720 at 15,30 at 150% scaling.
  <role>_log.txt      one line per OutputDebugString message of the program, in the order Windows passed them on,
                      a backslash, a line feed and a carriage return written as \\\\, \\n and \\r.
  <role>_mods.log.txt (vfs-log) a copy of the mods.log.txt the game writes to <application data>\\The Creative
                      Assembly\\Rome2\\logs\\ while its VFS looks at the packs (compare_rungs.py says where in the DLL),
                      read after the run and nothing else done: the file is the game's own, in the user's folder, not
                      in the game's.
  <role>_gfx.log.txt  (vfs-log) a copy of the gfx.log.txt the game writes to the same folder: its own account of the
                      adapter it found and the settings it chose (compare_rungs.py, gfx).

WHERE THE GAME'S LOG GOES. In empire.retail.dll each line of the game's log (the "PRE_DB_APP_INIT: Done Finished VFS
load_release" and "TIME TO FIRST FRAME" lines among them) goes through 0x10103450, which makes a wide copy
(0x10103ec0) and hands it to 0x101034b0. That calls a hook when the pointer at 0x119f3f4c is set, and ends there when
the hook says so; else it calls OutputDebugStringW (0x10103553) and then, unless the stderr stream's error flag is
set (ferror, 0x11687aa6, on __acrt_iob_func(2), 0x11699f33), prints the line, each % turned into &, to stdout
(0x1011f6b0: __acrt_iob_func(1) and the CRT's formatted output at 0x1168c02e). The pointer at 0x119f3f4c is in .data,
0 in the file; no instruction of .text writes it and no dword of the image points to it. So the hook is never set and
no flag, preference or command line turns the log on or off. The narrow printf-style logger 0x101136e0 writes to the
FILE* at 0x119f3f48 when it is set (never, the same way) and calls OutputDebugStringA (0x1011374d). Rome2.exe is a
GUI program (subsystem 2): its stdout goes to whatever the program that starts it gives it, and seeing that would
mean starting the game differently, which this tool does not do. OutputDebugString can be seen from outside: Windows
hands each message to a debugger of the program, or, when there is none, to a listener in the same session (as
DebugView is one), or drops it. live.exe does not pass the messages on to Windows: its shims of OutputDebugStringA/W
print each as "guest: <text>" to stderr (port/lifted_live/live_main.c), and compare_rungs.py reads them from the run
log. The stdout copy is in the run log too, before them, cut short where the game's buffer was never written out.

WHAT IT DOES TO THE WATCHED PROGRAM.
  --windows  Every 20 ms it lists the top-level windows (EnumWindows) and asks the window manager, for each of the
             program's, its class name and class style, style and extended style, rectangles, text
             (InternalGetWindowText), and whether it is visible or minimised. None of these sends the window a message
             or reaches into the program's process. Every 0.25 s it looks at the process list for the name and holds a
             handle to each such process that allows waiting for its end and asking its image path, nothing else (no
             access to its memory), until the record is written, so that Windows gives the id to no other process
             meanwhile. Whether a program can tell that its windows are being read is not known here.
  --log      It becomes the session's OutputDebugString listener: it creates the two events DBWIN_BUFFER_READY and
             DBWIN_DATA_READY and the 4,096-byte section DBWIN_BUFFER, under the names OutputDebugString looks for. From
             then on each OutputDebugString call of every program of this session that has no debugger is handed to
             this listener and waits for it: the caller waits until the buffer is free, copies its text in and signals.
             Measured with a stand-in (`selftest`, Windows 11 build 26300): see MEASURED below. A program can see that a
             listener is there (the names are known ones), so the game could tell; whether it looks is not checked. The
             messages of other programs are read and dropped (only their number is told). One listener per session:
             when another (DebugView, say) holds the names, `watch --log` says so and ends. The objects let this user,
             SYSTEM and the Administrators group in, at medium integrity and above. The process id in a message is
             written by the program that sends it, as Windows does it: a program could send lines in another's name.
  vfs-log    Reads one file of the user's application data after the run (the game's own log of its packs) and
             writes a copy here. It does nothing to the game; while Rome2.exe runs it copies nothing.
  Turning a collector on switches no ETW provider on; the files the VFS rung needs from watch_game.py's monitor are
  its own provider (Microsoft-Windows-Kernel-File), as before.

MEASURED (`selftest`, 2026-11-28, Windows 11 build 26300, this machine; a Python stand-in making 2,000
OutputDebugStringW calls of about a dozen characters, its own loop included; microseconds per call, mean / longest):
  no listener                          2.74 / 41
  this listener, keeping the messages  9.58 / 137
  a bare listener, dropping them       9.17 / 117
  after the listener closed            2.67 / 28
  so about 7 µs more per call while `--log` runs; the lifted run's log (2,786 messages to the menu, in its run log of
  2026-11-28) would take some 20 ms more over a start-up of minutes. A sender with a medium-integrity token (Administrators
  deny-only, made with CreateRestrictedToken) had its message taken by this listener, as Rome2.exe started from
  Explorer or Steam would be; so it was with the objects made with default security.
"""
from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

import compare_rungs
import etw_scope as etw
import provenance
import watch_d3d

ROLES = {"rome2.exe": "original", "live.exe": "lifted"}  # as in watch_game.py
POLL = 0.25          # seconds between two looks at the process list
WINDOW_POLL = 0.02   # seconds between two looks at the windows
QUIET = 10.0         # seconds without a process of the name before a run is over
BUFFER = 4096        # DBWIN_BUFFER: the sender's process id, then its text, NUL-terminated
SDDL_REVISION_1 = 1
ERROR_ALREADY_EXISTS = 183
PAGE_READWRITE, FILE_MAP_READ = 0x04, 0x0004
TOKEN_QUERY, TOKEN_USER = 0x0008, 1
GWL_STYLE, GWL_EXSTYLE, GCL_STYLE = -16, -20, -26
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
LIVE_PROFILE = watch_d3d.ROOT / "generated" / "lifted" / "live" / "profile"  # build_live.py runs live.exe with --profile here

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetClassNameW.argtypes = user32.InternalGetWindowText.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.GetClassLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetClassLongW.restype = wintypes.DWORD
user32.GetWindowRect.argtypes = user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsWindowVisible.argtypes = user32.IsIconic.argtypes = [wintypes.HWND]
user32.SetThreadDpiAwarenessContext.argtypes = user32.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetThreadDpiAwarenessContext.restype = user32.GetWindowDpiAwarenessContext.restype = ctypes.c_void_p
user32.GetWindowDpiAwarenessContext.argtypes = user32.GetDpiForWindow.argtypes = [wintypes.HWND]
user32.GetDpiForWindow.restype = wintypes.UINT
kernel32.CreateEventW.argtypes = [ctypes.POINTER(SECURITY_ATTRIBUTES), wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.CreateFileMappingW.argtypes = [wintypes.HANDLE, ctypes.POINTER(SECURITY_ATTRIBUTES), wintypes.DWORD, wintypes.DWORD,
                                        wintypes.DWORD, wintypes.LPCWSTR]
kernel32.CreateFileMappingW.restype = wintypes.HANDLE
kernel32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
kernel32.MapViewOfFile.restype = ctypes.c_void_p
kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
kernel32.SetEvent.argtypes = kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.LocalFree.argtypes = [ctypes.c_void_p]
advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                                                                          ctypes.POINTER(wintypes.DWORD)]


def say(text: str) -> None:
    print(text, flush=True)


def user_sid() -> str:
    """This process's user, as a SID string."""
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, TOKEN_USER, None, 0, ctypes.byref(size))
        info = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, TOKEN_USER, info, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        text = ctypes.c_void_p()
        if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p.from_buffer(info).value, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.wstring_at(text.value)
        finally:
            kernel32.LocalFree(text)
    finally:
        kernel32.CloseHandle(token)


class Busy(Exception):
    """Another listener holds the names."""


class Listener:
    """The session's OutputDebugString listener. keep(pid, text) is called for each message, on the listener's own
    thread, after the buffer has been handed back: what it costs does not make the sender wait."""

    def __init__(self, keep):
        self.keep, self.handles, self.view, self.messages = keep, [], None, 0
        descriptor = ctypes.c_void_p()
        sddl = f"D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;{user_sid()})S:(ML;;NW;;;ME)"
        if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1, ctypes.byref(descriptor), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), descriptor, False)
            self.ready = self._made(lambda: kernel32.CreateEventW(ctypes.byref(sa), False, False, "DBWIN_BUFFER_READY"), "DBWIN_BUFFER_READY")
            self.data = self._made(lambda: kernel32.CreateEventW(ctypes.byref(sa), False, False, "DBWIN_DATA_READY"), "DBWIN_DATA_READY")
            section = self._made(lambda: kernel32.CreateFileMappingW(INVALID_HANDLE_VALUE, ctypes.byref(sa), PAGE_READWRITE, 0, BUFFER,
                                                                     "DBWIN_BUFFER"), "DBWIN_BUFFER")
        finally:
            kernel32.LocalFree(descriptor)
        self.view = kernel32.MapViewOfFile(section, FILE_MAP_READ, 0, 0, BUFFER)
        if not self.view:
            error = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(error)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="dbwin", daemon=True)
        self.thread.start()

    def _made(self, create, name: str) -> int:
        ctypes.set_last_error(0)
        handle = create()
        error = ctypes.get_last_error()
        if handle:
            self.handles.append(handle)
        if not handle or error == ERROR_ALREADY_EXISTS:
            self.close()
            if handle:
                raise Busy(f"{name} exists already: another OutputDebugString listener (DebugView, say) runs in this session")
            raise ctypes.WinError(error)
        return handle

    def _run(self) -> None:
        kernel32.SetEvent(self.ready)
        while not self.stop.is_set():
            if kernel32.WaitForSingleObject(self.data, 100) != 0:
                continue
            raw = ctypes.string_at(self.view, BUFFER)
            kernel32.SetEvent(self.ready)  # the sender waits until here, and no longer
            self.messages += 1
            self.keep(int.from_bytes(raw[:4], "little"), raw[4:].split(b"\0", 1)[0].decode("mbcs", errors="replace"))

    def close(self) -> None:
        """Ends the thread and lets go of the names: Windows removes the objects when no handle is left."""
        if getattr(self, "thread", None):
            self.stop.set()
            self.thread.join()
            self.thread = None
        if self.view:
            kernel32.UnmapViewOfFile(self.view)
            self.view = None
        for handle in self.handles:
            kernel32.CloseHandle(handle)
        self.handles = []


class Program:
    """The processes watched: those named exe, or (pids) the given ones. Each found is held by a handle until close(),
    so that its id stays its own."""

    def __init__(self, exe: str | None = None, pids: set[int] | None = None):
        self.exe, self.pids = exe, pids
        self.handles: dict[int, int] = {}
        self.ended: set[int] = set()
        self.images: dict[int, tuple[str, int | None, float | None]] = {}  # for the provenance: path, bitness, start
        self.lock = threading.Lock()

    def has(self, pid: int) -> bool:
        """Whether the process is one watched; a process of the name not seen before is taken on."""
        with self.lock:
            if pid in self.handles:
                return True
            if self.pids is not None and pid not in self.pids:
                return False
            handle = (etw.open_process(pid, self.exe) if self.exe
                      else etw.kernel32.OpenProcess(etw.SYNCHRONIZE | etw.PROCESS_QUERY_LIMITED_INFORMATION, False, pid))
            if handle:
                self.handles[pid] = handle
                try:
                    self.images[pid] = (provenance.dos_path(etw.image_path(handle), etw.drive_devices()), etw.process_bits(handle),
                                        time.time() - etw.process_age(handle))
                except OSError:
                    self.images[pid] = (provenance.dos_path(etw.image_path(handle), etw.drive_devices()), None, None)
            return bool(handle)

    def poll(self) -> None:
        for pid in etw.find_processes(self.exe) if self.exe else sorted(self.pids):
            self.has(pid)
        with self.lock:
            self.ended |= {pid for pid, handle in self.handles.items() if pid not in self.ended and etw.wait_exit(handle, 0)}

    def alive(self) -> set[int]:
        with self.lock:
            return set(self.handles) - self.ended

    def close(self) -> None:
        with self.lock:
            for handle in self.handles.values():
                etw.close_handle(handle)
            self.handles = {}


def describe(hwnd: int) -> str:
    """A window as a state line shows it."""
    text = ctypes.create_unicode_buffer(1024)
    user32.GetClassNameW(hwnd, text, len(text))
    name = text.value
    user32.InternalGetWindowText(hwnd, text, len(text))
    rect, client = wintypes.RECT(), wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    user32.GetClientRect(hwnd, ctypes.byref(client))
    return (f"class={name} classstyle={user32.GetClassLongW(hwnd, GCL_STYLE):#010x} style={user32.GetWindowLongW(hwnd, GWL_STYLE) & 0xFFFFFFFF:#010x} "
            f"exstyle={user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF:#010x} pos={rect.left},{rect.top} "
            f"window={rect.right - rect.left}x{rect.bottom - rect.top} client={client.right}x{client.bottom} "
            f"dpiawareness={user32.GetAwarenessFromDpiAwarenessContext(user32.GetWindowDpiAwarenessContext(hwnd))} dpi={user32.GetDpiForWindow(hwnd)} "
            f"visible={int(bool(user32.IsWindowVisible(hwnd)))} iconic={int(bool(user32.IsIconic(hwnd)))} title={text.value}")


class Windows:
    """The record of the program's top-level windows."""

    def __init__(self):
        self.lines: list[str] = []
        self.last: dict[int, tuple[int, str]] = {}  # hwnd -> (its number, its last state)
        self.number = 0

    def look(self, pids: set[int]) -> None:
        found: dict[int, str] = {}

        def each(hwnd, _):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids:
                found[hwnd] = describe(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(each), 0)
        for hwnd in [h for h in self.last if h not in found]:
            self.lines.append(f"{self.last.pop(hwnd)[0]} gone")
        for hwnd, state in found.items():
            if hwnd not in self.last:
                self.number += 1
                self.last[hwnd] = (self.number, "")
            number, before = self.last[hwnd]
            if state != before:
                self.lines.append(f"{number} {state}")
                self.last[hwnd] = (number, state)


def watch(program: Program, windows: bool, log: bool, seconds: float = 0.0, quiet: float = QUIET, on_message=None,
          stop: threading.Event | None = None) -> tuple[list[str], list[str], int]:
    """Records until the program has run and ended and none of it has been there for `quiet` seconds, or `seconds`
    have passed (0: no limit), or `stop` is set, or Ctrl+C. Returns the window lines, the messages (each a line of the
    log record) and how many messages of other programs were dropped. on_message(text) is called on the listener's
    thread for each of the program's messages (scripts/lift/run_original.py waits for the menu line so)."""
    messages: list[str] = []
    dropped = [0]

    def keep(pid: int, text: str) -> None:
        if program.has(pid):
            messages.append(compare_rungs.escape(text))
            if on_message:
                on_message(text)
        else:
            dropped[0] += 1

    if windows:
        user32.SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
    listener = Listener(keep) if log else None
    record = Windows()
    start, last_alive, seen, next_poll = time.monotonic(), 0.0, False, 0.0
    try:
        program.poll()
        if program.alive():
            say(f"warning: the program is running already (pid {', '.join(map(str, sorted(program.alive())))}): "
                "what it did before now is not recorded")
        while True:
            now = time.monotonic()
            if now >= next_poll:
                program.poll()
                next_poll = now + POLL
            alive = program.alive()
            if alive:
                last_alive, seen = now, True
            if windows and (alive or record.last):
                record.look(alive)
            if (seen and not alive and now - last_alive >= quiet) or (seconds and now - start >= seconds) or (stop and stop.is_set()):
                break
            time.sleep(WINDOW_POLL if windows and alive else POLL)
    except KeyboardInterrupt:
        say("interrupted: the record holds what was seen until now")
    finally:
        if listener:
            listener.close()
    return record.lines, messages, dropped[0]


def write(folder: Path, role: str, kinds: dict[str, list[str]]) -> list[Path]:
    """<role>_<kind>.txt and the dated copy of each, under a name no record has yet."""
    folder.mkdir(parents=True, exist_ok=True)
    stamp, n = time.strftime("%Y%m%d_%H%M%S"), 1
    base = f"{role}_{stamp}"
    while any((folder / f"{base}_{kind}.txt").exists() for kind in kinds):
        n += 1
        base = f"{role}_{stamp}_{n}"
    written = []
    for kind, lines in kinds.items():
        for path in (folder / f"{role}_{kind}.txt", folder / f"{base}_{kind}.txt"):
            path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8", newline="\n")
        written.append(folder / f"{role}_{kind}.txt")
    return written


def write_watched(folder: Path, exe: str, program: Program, kinds: dict[str, list[str]]) -> list[Path]:
    """The records of a watch and their provenance (<role>_rungs_provenance.json): the images of the processes seen."""
    role = ROLES.get(exe.lower(), exe[:-4].lower())
    written = write(folder, role, kinds)
    written += provenance.write(folder, role, "rungs_provenance", provenance.processes_of(program.images), list(kinds),
                                watcher="scripts/lift/watch_rungs.py watch")[:1]
    return written


def watch_verb(exe: str, windows: bool, log: bool, seconds: float, folder: Path = watch_d3d.OUT) -> int:
    program = Program(exe)
    try:
        say(f"watching for {exe}: " + " and ".join(what for what, on in (("its windows", windows), ("its OutputDebugString messages", log)) if on)
            + ("; every program's OutputDebugString call in this session now waits for this listener" if log else ""))
        lines, messages, dropped = watch(program, windows, log, seconds)
        seen = sorted(program.handles)
    except Busy as error:
        say(str(error))
        return 1
    finally:
        program.close()
    if not seen:
        say(f"no process named {exe} was seen: nothing written")
        return 1
    kinds = {kind: got for kind, got, on in (("windows", lines, windows), ("log", messages, log)) if on}
    for path in write_watched(folder, exe, program, kinds):
        say(f"{path}: " + (f"{len(kinds[path.stem.rsplit('_', 1)[1]]):,} lines" if path.suffix == ".txt" else "the build of the processes seen"))
    say(f"pid {', '.join(map(str, seen))}" + (f"; OutputDebugString messages of other programs dropped: {dropped:,}" if log else ""))
    return 0


PROFILE_LOGS = ("mods.log", "gfx.log")  # the game's own logs vfs-log copies: <profile>\The Creative Assembly\<folder>\logs\<kind>.txt


def vfs_log(exe: str, profile: Path | None, folder: Path = watch_d3d.OUT, game_folder: str = "Rome2", image: Path | None = None) -> int:
    """Copies the mods.log.txt and gfx.log.txt the game wrote last (scripts/lift/compare_rungs.py, vfs and gfx) to
    <role>_mods.log.txt and <role>_gfx.log.txt, and writes <role>_profile_provenance.json: the folder, each file's time,
    and the image named by `image` (this tool cannot see which program wrote the files; without it the provenance names
    none, and the original's copies are not compared)."""
    base = profile or (Path(os.environ["APPDATA"]) if exe.lower() == "rome2.exe" else LIVE_PROFILE)
    logs = base / "The Creative Assembly" / game_folder / "logs"
    running = etw.find_processes(exe)
    if running and exe.lower() == "rome2.exe":
        say(f"{exe} is running (pid {', '.join(map(str, running))}): its logs may not be whole yet; copy them once the program has ended")
        return 1
    if running:  # live.exe runs are many at a time here, each with its own --profile
        say(f"warning: {exe} is running (pid {', '.join(map(str, running))}): if one of them writes to {base}, the copy may not be whole")
    kinds, times = {}, {}
    for kind in PROFILE_LOGS:
        source = logs / f"{kind}.txt"
        if not source.is_file():
            say(f"{source}: no such file")
            continue
        kinds[kind] = source.read_text(encoding="utf-8", errors="replace").splitlines()
        times[kind] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(source.stat().st_mtime))
    if not kinds:
        return 1
    role = ROLES.get(exe.lower(), exe[:-4].lower())
    written = write(folder, role, kinds)
    for path, kind in zip(written, kinds):
        say(f"{logs / (kind + '.txt')}, written {times[kind]}: {len(kinds[kind]):,} lines to {path}")
    processes = [provenance.describe_image(image)] if image else []
    say(f"{provenance.write(folder, role, 'profile_provenance', processes, list(kinds), watcher='scripts/lift/watch_rungs.py vfs-log', profile=str(logs), file_times=times)[0]}"
        + (f": the files' writer named as {image}" if image else ": no --image, so no writer is named"))
    say("They are the files of the last run of a program that writes them there: the game rewrites them at every start.")
    return 0 if len(kinds) == len(PROFILE_LOGS) else 1


# The stand-in: commands on stdin, one per line. "burst <tag> <n>": n OutputDebugStringW calls, then a line on stdout with
# the mean and the longest call in microseconds; "say": the messages the selftest looks for; "window": a window, hidden
# (never shown on the screen), resized, destroyed; "quit".
PROBE = r"""
import ctypes, sys, time
from ctypes import wintypes
k32, u32 = ctypes.WinDLL("kernel32"), ctypes.WinDLL("user32")
u32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor aware: its window is as large on the screen as it asks
k32.OutputDebugStringW.argtypes = [wintypes.LPCWSTR]
k32.OutputDebugStringA.argtypes = [ctypes.c_char_p]
k32.GetModuleHandleW.restype = wintypes.HMODULE
PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u32.DefWindowProcW.restype = ctypes.c_ssize_t
u32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD] + [ctypes.c_int] * 4 + [wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
u32.CreateWindowExW.restype = wintypes.HWND
u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", PROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]
proc = PROC(lambda h, m, w, l: u32.DefWindowProcW(h, m, w, l))
for line in sys.stdin:
    word = line.split()
    if word[0] == "burst":
        worst, begun = 0.0, time.perf_counter()
        for i in range(int(word[2])):
            t = time.perf_counter()
            k32.OutputDebugStringW(f"{word[1]} {i}\n")
            worst = max(worst, time.perf_counter() - t)
        print(f"{(time.perf_counter() - begun) / int(word[2]) * 1e6:.2f} {worst * 1e6:.0f}", flush=True)
    elif word[0] == "say":
        k32.OutputDebugStringW("probe: wide, then a narrow one ")
        k32.OutputDebugStringA(b"probe: narrow\n")
        k32.OutputDebugStringW("probe: two lines\nand a backslash \\ in the second\n")
        print("said", flush=True)
    elif word[0] == "window":
        wc = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0xB, proc, 0, 0, k32.GetModuleHandleW(None), None, None, None, None, "aeterna_rungs_probe", None)
        u32.RegisterClassExW(ctypes.byref(wc))
        hwnd = u32.CreateWindowExW(0, "aeterna_rungs_probe", "probe window", 0xCF0000, 10, 20, 640, 480, None, None, wc.hInstance, None)
        time.sleep(0.5)
        u32.SetWindowPos(hwnd, None, 0, 0, 800, 600, 0x16)  # SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE
        time.sleep(0.5)
        u32.DestroyWindow(hwnd)
        time.sleep(0.5)
        print("window", flush=True)
    elif word[0] == "quit":
        break
"""


def selftest() -> int:
    """The whole flow on the stand-in PROBE, run by this Python, watched by its process id. Reports each step; 1 when
    one failed. Writes its records to generated/lifted/rung_watch_selftest/ (emptied first), never to the real folder."""
    folder = watch_d3d.OUT.with_name("rung_watch_selftest")
    shutil.rmtree(folder, ignore_errors=True)
    failed: list[str] = []

    def check(what: str, ok, detail: str = "") -> None:
        say(f"{'ok    ' if ok else 'FAILED'}  {what}" + (f": {detail}" if detail and not ok else ""))
        if not ok:
            failed.append(what)

    def probe() -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-I", "-c", PROBE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                creationflags=subprocess.CREATE_NO_WINDOW)

    def ask(child: subprocess.Popen, command: str) -> str:
        child.stdin.write(command + "\n")
        child.stdin.flush()
        return child.stdout.readline().strip()

    n = 2000
    child = probe()
    alone = ask(child, f"burst alone {n}")
    held: dict[str, object] = {}
    program = Program(pids={child.pid})
    runner = threading.Thread(target=lambda: held.update(zip(("windows", "log", "dropped"), watch(program, True, True, quiet=1.0))))
    runner.start()
    time.sleep(1.0)  # the listener is up and the first look at the process list is done
    try:
        Listener(lambda pid, text: None).close()
        check("a second listener is refused while one runs", False)
    except Busy:
        check("a second listener is refused while one runs", True)
    watched = ask(child, f"burst watched {n}")
    ask(child, "say")
    ask(child, "window")
    ask(child, "quit")
    child.wait(30)
    runner.join(60)
    program.close()
    check("the watch ends once the program has ended", not runner.is_alive())
    log = [compare_rungs.unescape(line) for line in held.get("log", [])]
    expected = [f"watched {i}\n" for i in range(n)] + ["probe: wide, then a narrow one ", "probe: narrow\n",
                                                        "probe: two lines\nand a backslash \\ in the second\n"]
    check(f"the log holds the stand-in's {len(expected):,} messages in order, wide and narrow, and nothing before the listener",
          log == expected, f"{len(log)} messages, first {log[:2]}, last {log[-3:]}")
    check("they read back through the record's escaping",
          compare_rungs.log_lines(log)[-3:] == ["probe: wide, then a narrow one probe: narrow", "probe: two lines", "and a backslash \\ in the second"])
    lines = held.get("windows", [])
    states = [line.split(" ", 1)[1] for line in lines if line.startswith("1 ")]
    client = states[0].split("client=")[1].split()[0] if states else ""
    # WS_OVERLAPPEDWINDOW as asked; Windows adds WS_CLIPSIBLINGS (0x04000000) and WS_EX_WINDOWEDGE (0x100) to such a window
    check("the window record: the stand-in's window as created, as resized, then gone",
          len(states) == 3 and states[0].startswith("class=aeterna_rungs_probe classstyle=0x0000000b style=0x04cf0000 exstyle=0x00000100 "
                                                    "pos=10,20 window=640x480 ")
          and " dpiawareness=2 " in states[0] and " visible=0 iconic=0 title=probe window" in states[0]
          and "window=800x600" in states[1] and states[2] == "gone", "\n".join(lines))
    check("compare_rungs.first_windows takes its first state, the default IME window left out",
          compare_rungs.first_windows(lines) == ["class=aeterna_rungs_probe classstyle=0x0000000b style=0x04cf0000 exstyle=0x00000100 "
                                                  f"window=640x480 client={client} dpiawareness=2 title=probe window"],
          str(compare_rungs.first_windows(lines)))
    written = write(folder, "probe", {"windows": lines, "log": held.get("log", [])})
    check("the records are written and read back", compare_rungs.read_messages(written[1]) == log
          and written[0].read_text(encoding="utf-8").splitlines() == lines)

    child = probe()
    listener = Listener(lambda pid, text: None)
    during = ask(child, f"burst during {n}")
    listener.close()
    after = ask(child, f"burst after {n}")
    ask(child, "quit")
    child.wait(30)
    check("a program that called OutputDebugString while a listener ran is not slowed once it has closed",
          float(after.split()[0]) < 2 * float(alone.split()[0]) + 1, f"{after} against {alone} alone")
    say(f"OutputDebugStringW of the stand-in, mean and longest call in microseconds over {n:,} calls:\n"
        f"  no listener: {alone}\n  this listener, keeping the messages: {watched}\n  this listener, dropping them: {during}\n"
        f"  after the listener closed: {after}")
    say(f"selftest: {len(failed)} of its checks failed" + "".join(f"\n  {what}" for what in failed) if failed else "selftest: every check passed")
    return 1 if failed else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("verb", choices=("watch", "vfs-log", "selftest"))
    ap.add_argument("--exe", default="Rome2.exe", help="the watched program's file name (default Rome2.exe; live.exe is the lifted runner)")
    ap.add_argument("--windows", action="store_true", help="record the program's top-level windows")
    ap.add_argument("--log", action="store_true", help="record its OutputDebugString messages (it then waits for this listener)")
    ap.add_argument("--seconds", type=float, default=0.0, help="stop after this many seconds (default: when the program has ended)")
    ap.add_argument("--profile", type=Path, help="vfs-log: the folder standing for the application data (default: %%APPDATA%% for Rome2.exe, "
                                                 "generated/lifted/live/profile for live.exe)")
    ap.add_argument("--game-folder", default="Rome2", help="vfs-log: the game's folder under The Creative Assembly (Rome2_autotest for a run "
                                                           "with -sptest)")
    ap.add_argument("--image", type=Path, help="vfs-log: the program that wrote the files, named in the provenance (its hashes)")
    ap.add_argument("--records", type=Path, default=watch_d3d.OUT, help="the folder the records go to (default generated/lifted/d3d_watch)")
    args = ap.parse_args(argv)
    if args.verb == "selftest":
        return selftest()
    if args.verb == "vfs-log":
        return vfs_log(args.exe, args.profile, args.records, args.game_folder, args.image)
    if not (args.windows or args.log):
        ap.error("watch needs --windows, --log or both")
    return watch_verb(args.exe, args.windows, args.log, args.seconds, args.records)


if __name__ == "__main__":
    sys.exit(main())
