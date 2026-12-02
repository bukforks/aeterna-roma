"""The logs of the live runs a record is made from, kept outside the checkout so they outlive its worktree.

    folder = run_archive.keep(log, root, checkout, command, binaries)

milestones.py keeps the log a ladder is written from, build_live.py --run --record the log of the run whose status it
records. Each such run gets a folder <root>/<YYYYMMDD-HHMMSS>-<short commit of the checkout>/:

    last_run.txt.gz   the run log, gzip-compressed
    <name>.bmp.gz     the screenshots the log's "REACHED: saved screenshot" lines name, those still on disk
    command.txt       the commands (the run's, when known, and the recording's), the checkout, its commit and whether
                      tracked files had uncommitted changes
    sha256.txt        sha256sum lines: the log (as unpacked), and the binaries named (live.exe, lifted.dll)

A log already kept (the same sha256) is not kept twice: its folder is returned. <root> is DEFAULT_ROOT,
%LOCALAPPDATA%\\aeterna\\runs, beside the live-run lock's records (live_lock.py), unless a caller names another. The logs
hold this machine's paths, so the archive stays on the machine and out of git.
"""
from __future__ import annotations

import gzip
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

DEFAULT_ROOT = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "aeterna" / "runs"
SCREENSHOT = re.compile(r"^REACHED: saved screenshot (.+?) \(\d+x\d+ fmt=\d+\) at frame \d+$", re.M)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


# What recording a run rewrites (build_live.py --record, compare_orig.py --record, milestones.py): not sources of a build.
RECORDS = ("port/lifted_live/status.json", "port/lifted_live/milestones.json", "port/lifted_live/verify_init.json",
           "port/lifted_live/verify_entry.json", "port/lifted_live/verify_first_thread.json",
           "port/lifted_live/repeat_100e8e69.json", "README.md")


def commit(checkout: Path, ignore: tuple[str, ...] = ()) -> tuple[str, bool]:
    """The checkout's HEAD and whether tracked files other than those ignore names (paths from the checkout's root,
    with /) differ from it; ('unknown', False) outside git."""
    def git(*args: str) -> str | None:
        proc = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, errors="replace")
        return proc.stdout.strip() if proc.returncode == 0 else None
    head = git("rev-parse", "HEAD")
    changed = [re.sub(r"^\s*\S+\s+", "", line) for line in (git("status", "--porcelain", "--untracked-files=no") or "").splitlines()]
    return (head, any(path not in ignore for path in changed)) if head else ("unknown", False)


def find(root: Path, log_sha256: str) -> Path | None:
    """The folder that keeps a log with this sha256 already."""
    for folder in sorted(root.glob("*/sha256.txt")):
        if folder.read_text(encoding="utf-8", errors="replace").startswith(f"{log_sha256}  last_run.txt\n"):
            return folder.parent
    return None


def _gzip(src: Path, dst: Path) -> None:
    with open(src, "rb") as f, gzip.open(dst, "wb", compresslevel=6) as g:
        shutil.copyfileobj(f, g, 1 << 22)


def keep(log: Path, root: Path, checkout: Path, command: str, binaries: dict[str, str]) -> Path:
    """Keeps log (and its screenshots) under root; returns the folder. command: what to write about how the run was
    made and recorded; binaries: file name -> sha256 of the binaries the run used."""
    digest = sha256(log)
    found = find(root, digest)
    if found:
        return found
    head, dirty = commit(checkout)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    root.mkdir(parents=True, exist_ok=True)
    for n in range(1, 100):
        folder = root / (f"{stamp}-{head[:10]}" + (f"-{n}" if n > 1 else ""))
        try:
            folder.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError(f"no free folder name for {stamp} under {root}")
    _gzip(log, folder / "last_run.txt.gz")
    text = log.read_text(encoding="utf-8", errors="replace")
    shots = [Path(p) for p in SCREENSHOT.findall(text)]
    for shot in shots:
        if shot.is_file():
            _gzip(shot, folder / f"{shot.name}.gz")
    (folder / "command.txt").write_text(
        f"{command.rstrip()}\ncheckout: {checkout}\ncommit: {head}" + (" (tracked files changed)" if dirty else "")
        + f"\nscreenshots kept: {sum(s.is_file() for s in shots)} of {len(shots)}\n", encoding="utf-8", newline="\n")
    (folder / "sha256.txt").write_text(f"{digest}  last_run.txt\n" + "".join(f"{v}  {k}\n" for k, v in binaries.items()),
                                       encoding="utf-8", newline="\n")
    return folder
