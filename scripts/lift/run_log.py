"""A child's output in its log file as it is printed, so that a kill or a hang leaves the log whole up to the last line.

    code, out, err = run_log.run(command, log, cwd=..., env=..., timeout=..., started=..., times=...)

The command's stdout and stderr each go to a pipe of their own; every line is written to the log the moment it comes,
the two streams in the order their lines come, and flushed. When the command ends, or is ended (timeout, Ctrl+C:
it and its children are killed and the exception goes on), the log is rewritten as all of stdout and then all of
stderr: the form the run logs had when they were written only at the end (scripts/lift/compare_rungs.py reads the
game's messages, which live.exe prints to stderr, as the text after its stdout). When the launcher itself is killed,
the log stays as the lines came. Text is decoded as subprocess.run(text=True, errors="replace") decodes it.

started, when given, is called with the Popen as soon as the command has been started (its output may be coming).
times, when given, is a file that gets one line per line of output as it comes: the milliseconds since just before
the command was started, "out" or "err", and the line (scripts/lift/profile_live.py lines its samples up by it).

stall, when given, is a number of seconds: when the command prints no line for that long, on_stall (when given) is
called once with its process id (build_live.py --stall dumps the guest threads then), the command and its children are
killed and Stalled is raised, the log written.

allow_foreground(pid) passes this launcher's right to take the foreground window on to a process it started
(AllowSetForegroundWindow), and says whether Windows let it: see port/lifted_live/live_input.c, THE WINDOW IN FRONT.

compat_layer(exe) and launcher_line(exe) say which Windows compatibility layer a run of exe gets (launchers print the
line before each run).
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import threading
import time
import winreg
from pathlib import Path

JOIN_SECONDS = 30  # after the command ends: a child of it that keeps the pipes open is not waited for longer
LAYERS = r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"


class Stalled(subprocess.SubprocessError):
    """No output for the stall limit: the command was killed. out and err are what it printed."""

    def __init__(self, seconds: float, out: str, err: str):
        super().__init__(f"no output for {seconds:.0f} s: the run was ended")
        self.seconds, self.out, self.err = seconds, out, err


def compat_layer(exe: Path) -> str:
    """The application-compatibility layer Windows gives exe: a value named by its path under the AppCompatFlags
    Layers keys, or an inherited __COMPAT_LAYER ("" when none). Windows puts it in the process environment as
    __COMPAT_LAYER, which the GetEnvironmentStringsW shim hands the guest: one variable more than the original's
    process has, and the client area of a DPI-aware run (HIGHDPIAWARE) is not the scaled one. Only read here."""
    found = [f"inherited __COMPAT_LAYER={os.environ['__COMPAT_LAYER']}"] if os.environ.get("__COMPAT_LAYER") else []
    for hive, name in ((winreg.HKEY_CURRENT_USER, "HKCU"), (winreg.HKEY_LOCAL_MACHINE, "HKLM")):
        try:
            with winreg.OpenKey(hive, LAYERS) as key:
                found.append(f"{name} AppCompatFlags\\Layers: {winreg.QueryValueEx(key, str(exe))[0]}")
        except OSError:
            pass
    return "; ".join(found)


def launcher_line(exe: Path, env: dict | None = None, layer: str | None = None) -> str:
    """What a launcher prints before it starts exe: its compatibility layer (layer, as compat_layer gave it, or read
    now) and how many environment variables it hands on (env, or this process's)."""
    layer = compat_layer(exe) if layer is None else layer
    count = len(os.environ if env is None else env)
    return (f"launcher: compatibility layer of {exe}: {layer or 'none'}; {count} environment variables handed on"
            + (" (Windows adds __COMPAT_LAYER to them)" if layer and "inherited" not in layer else ""))


def kill_tree(proc: subprocess.Popen) -> None:
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def allow_foreground(pid: int) -> str:
    """AllowSetForegroundWindow(pid): Windows grants it only when this process may set the foreground window itself
    (started from the foreground window, or it had the last input, ...). Returns the launcher's line saying which."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    if user32.AllowSetForegroundWindow(ctypes.c_uint32(pid)):
        return f"launcher: passed process {pid} the right to take the foreground window (AllowSetForegroundWindow)"
    return (f"launcher: could not pass process {pid} the right to take the foreground window (AllowSetForegroundWindow: "
            f"Windows error {ctypes.get_last_error()}): this launcher may not set it either, so the game's window will "
            f"stay behind the foreground one")


def run(command, log: Path, *, cwd=None, env=None, timeout: float | None = None, started=None,
        times: Path | None = None, stall: float | None = None, on_stall=None) -> tuple[int, str, str]:
    """Returns the exit code, stdout and stderr; raises subprocess.TimeoutExpired after the timeout, Stalled after
    stall seconds without a line, the log written."""
    parts: dict[str, list[str]] = {"out": [], "err": []}
    guard = threading.Lock()
    sink = open(log, "w", encoding="utf-8", newline="\n")
    stamps = open(times, "w", encoding="utf-8", newline="\n") if times is not None else None
    t0 = 0.0
    last = [time.monotonic()]

    def pump(stream, key: str) -> None:
        for line in stream:
            with guard:
                last[0] = time.monotonic()
                parts[key].append(line)
                if not sink.closed:
                    sink.write(line)
                    sink.flush()
                if stamps is not None and not stamps.closed:
                    stamps.write(f"{int((time.perf_counter() - t0) * 1000)}\t{key}\t{line.rstrip(chr(10))}\n")
                    stamps.flush()

    try:
        t0 = time.perf_counter()
        proc = subprocess.Popen([str(c) for c in command], cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, errors="replace")
    except BaseException:
        sink.close()
        if stamps is not None:
            stamps.close()
        raise
    pumps = [threading.Thread(target=pump, args=(proc.stdout, "out"), daemon=True),
             threading.Thread(target=pump, args=(proc.stderr, "err"), daemon=True)]
    for thread in pumps:
        thread.start()
    stalled = False
    try:
        if started is not None:
            started(proc)
        if stall is None:
            proc.wait(timeout=timeout)
        else:
            end = None if timeout is None else time.monotonic() + timeout
            while proc.poll() is None:
                if end is not None and time.monotonic() >= end:
                    raise subprocess.TimeoutExpired(proc.args, timeout)
                with guard:
                    stalled = time.monotonic() - last[0] >= stall
                if stalled:
                    if on_stall is not None:
                        on_stall(proc.pid)
                    kill_tree(proc)
                    break
                time.sleep(min(1.0, stall / 4))
    except BaseException:
        kill_tree(proc)
        raise
    finally:
        for thread, stream in zip(pumps, (proc.stdout, proc.stderr)):
            thread.join(JOIN_SECONDS)
            if not thread.is_alive():
                stream.close()
        with guard:
            sink.close()
            if stamps is not None:
                stamps.close()
            out, err = "".join(parts["out"]), "".join(parts["err"])
        Path(log).write_text(out + err, encoding="utf-8", newline="\n")
    if stalled:
        raise Stalled(stall, out, err)
    return proc.returncode, out, err
