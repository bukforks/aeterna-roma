"""A child's output in its log file as it is printed, so that a kill or a hang leaves the log whole up to the last line.

    code, out, err = run_log.run(command, log, cwd=..., env=..., timeout=...)

The command's stdout and stderr each go to a pipe of their own; every line is written to the log the moment it comes,
the two streams in the order their lines come, and flushed. When the command ends, or is ended (timeout, Ctrl+C:
it and its children are killed and the exception goes on), the log is rewritten as all of stdout and then all of
stderr: the form the run logs had when they were written only at the end (scripts/lift/compare_rungs.py reads the
game's messages, which live.exe prints to stderr, as the text after its stdout). When the launcher itself is killed,
the log stays as the lines came. Text is decoded as subprocess.run(text=True, errors="replace") decodes it.
"""
from __future__ import annotations

import subprocess
import threading
from pathlib import Path

JOIN_SECONDS = 30  # after the command ends: a child of it that keeps the pipes open is not waited for longer


def kill_tree(proc: subprocess.Popen) -> None:
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def run(command, log: Path, *, cwd=None, env=None, timeout: float | None = None) -> tuple[int, str, str]:
    """Returns the exit code, stdout and stderr; raises subprocess.TimeoutExpired after the timeout, the log written."""
    parts: dict[str, list[str]] = {"out": [], "err": []}
    guard = threading.Lock()
    sink = open(log, "w", encoding="utf-8", newline="\n")

    def pump(stream, key: str) -> None:
        for line in stream:
            with guard:
                parts[key].append(line)
                if not sink.closed:
                    sink.write(line)
                    sink.flush()

    try:
        proc = subprocess.Popen([str(c) for c in command], cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, errors="replace")
    except BaseException:
        sink.close()
        raise
    pumps = [threading.Thread(target=pump, args=(proc.stdout, "out"), daemon=True),
             threading.Thread(target=pump, args=(proc.stderr, "err"), daemon=True)]
    for thread in pumps:
        thread.start()
    try:
        proc.wait(timeout=timeout)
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
            out, err = "".join(parts["out"]), "".join(parts["err"])
        Path(log).write_text(out + err, encoding="utf-8", newline="\n")
    return proc.returncode, out, err
