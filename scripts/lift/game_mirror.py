r"""A game folder for lifted comparison runs that is not a junction: real folders, hard links to the game folder's files.

    python scripts/lift/game_mirror.py build [--game DIR] [--mirror DIR]    make the mirror, or bring it to the game folder
    python scripts/lift/game_mirror.py check [--game DIR] [--mirror DIR]    its files and sizes against the game folder's

Why. A lane's checkout reaches the game through a junction (<checkout>\Total War Rome II, made by lane.py), and Windows'
record of file opens (Microsoft-Windows-Kernel-File event 12, scripts/lift/watch_game.py) shows a junction: an open
through it is two lines and an attribute query one line, where on a real folder they are one line and none (lane
m-rungs' probe of 2026-12-01, docs/live_import_policy.md). The original's record was made in the game folder itself,
so the VFS rung of a lifted run made through the junction differs at data\boot.pack (compare_rungs.py, vfs). A run
whose --game-dir is this mirror opens every file by a path with no reparse point in it.

What it is. --mirror (default <checkout>\generated\game_mirror\Total War Rome II, ignored by git) holds, for the game
folder --game (default: the folder the checkout's "Total War Rome II" names, followed through its junction: the
canonical install X:\decompilation\Total War Rome II):
  - a real folder (not a junction, not a symbolic link) for each of its folders;
  - a hard link to the game folder's file for each file the game only reads: the same file under a second name, on the
    same volume, no bytes copied. A hard link is the file itself: anything written through it is written into the game
    folder. So:
  - a real copy for each file of WRITTEN, the files a lifted run writes or opens for writing.

WRITTEN is empty, from these facts (2026-12-01):
  - live.exe stops the run before the guest writes outside --profile (its profile folder, generated\lifted\live\profile):
    CreateFileA/W asked for any write access or for any disposition but OPEN_EXISTING (is_write), CreateDirectoryW,
    DeleteFileW, MoveFileExW, SetFileAttributesW, GetTempFileNameW and SHCreateDirectoryExW each go through
    write_allowed (port/lifted_live/live_main.c), which ends the run with "... wants to write ... (outside --profile;
    pass --allow-writes 1 to permit)" unless --allow-writes 1 is given. No launcher in scripts/ passes --allow-writes,
    and watch_lifted.py refuses it with --game-mirror. WriteFile, SetEndOfFile and CreateFileMapping take a handle,
    which outside --profile is only ever one opened OPEN_EXISTING without write access.
  - No run log on disk has a "wants to write" line (the last_run.txt of every lane checkout under X:\Sandbox and lane
    m-rungs' kept runs 20261201_014647, 20261201_020155, 20261201_022424).
  - The records of file opens cannot name a file opened for writing: event 12 holds the path, not the access asked
    for (watch_game.py). They name the files a lifted run opens in the game folder, and each of those is one of the
    game's files or a path the game probes that is not there (loose files the VFS looks for, DLLs looked for along
    the search path).
  - The game folder itself, which every lifted run so far reached through a junction, has 7,130 files, the newest
    modified 2026-08-23 14:38, each with one link before the first mirror was made: no run wrote a file of it. (Its
    listing's digest, run_original.snapshot_digest, was 3f55246b... before and after that mirror was made, the digest
    run_original.py recorded before the original's run of 2026-11-30.)
A file that a later run writes belongs in WRITTEN (a copy) before any run from the mirror writes it.

How it is kept safe. build never writes into an existing file of the mirror: a file that is not what it should be is
removed (which removes only that name) and made again, with os.link or shutil.copy2 to a new name. check fails when a
file of WRITTEN is a hard link to the game folder's, when any folder or file of the mirror is a reparse point, and
when the two lists of files or their sizes differ. scripts/lift/watch_lifted.py --game-mirror runs only from a mirror
check passes, refuses --allow-writes, and compares the game folder's list of files, sizes and modification times
before and after the run (run_original.py's snapshot), failing the run when it changed.

Exit status: 0 when the mirror is the game folder's (check) or was made so (build), 1 when it differs, 2 when refused.
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
from pathlib import Path

LIFT = Path(__file__).resolve().parent
ROOT = LIFT.parents[1]
CHECKOUT_GAME = ROOT / "Total War Rome II"  # image.IMAGE_PATH's folder: in a lane, a junction to the canonical install
MIRROR = ROOT / "generated" / "game_mirror" / "Total War Rome II"
WRITTEN: tuple[str, ...] = ()  # relative paths of the files a lifted run writes or opens for writing (module text): copies


def say(text: str) -> None:
    print(f"game_mirror: {text}", flush=True)


def game_folder(path: Path = CHECKOUT_GAME) -> Path:
    """The game folder itself: path with every junction and link on its way followed."""
    return Path(os.path.realpath(path))


def reparse(path: Path) -> bool:
    """path itself (not what it names) is a reparse point: a junction, a symbolic link or another."""
    try:
        return bool(os.lstat(path).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return False


def listing(folder: Path) -> tuple[dict[str, int], list[str]]:
    """Every folder and file under folder: relative path -> size (-1 for a folder); and the reparse points found, which
    are listed and not entered."""
    out, points = {}, []
    for here, dirs, files in os.walk(folder):
        base = Path(here)
        for name in list(dirs):
            rel = str((base / name).relative_to(folder))
            if reparse(base / name):
                points.append(rel)
                dirs.remove(name)
            else:
                out[rel] = -1
        for name in files:
            rel = str((base / name).relative_to(folder))
            if reparse(base / name):
                points.append(rel)
            else:
                out[rel] = os.lstat(base / name).st_size
    return out, points


def same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def refusals(game: Path, mirror: Path) -> list[str]:
    """Why a mirror may not be made or used: a reparse point on the mirror's way from the checkout's root (an ancestor
    that is a junction would put the mirror somewhere else), a mirror inside the game folder or the game folder inside
    it, folders on different volumes (no hard link between them), or a game folder that is not there."""
    out = []
    if not game.is_dir():
        return [f"no game folder {game}"]
    real_mirror = Path(os.path.realpath(mirror))
    # Each folder on the way is asked whether it is a reparse point. Comparing realpath's answer with the path as
    # given is no test: realpath also writes out 8.3 short names (C:\Users\RUNNER~1, a CI runner's temporary folder)
    # and letter case, so a path with neither junction nor link differed from it.
    for path in (Path(os.path.abspath(mirror)), *Path(os.path.abspath(mirror)).parents):
        if path.exists() and reparse(path):
            out.append(f"{path} is a reparse point")
    real_game = Path(os.path.realpath(game))  # both written out the same way (8.3 short names, case), or a test misses
    if real_mirror == real_game or real_game in real_mirror.parents or real_mirror in real_game.parents:
        out.append(f"the mirror {real_mirror} and the game folder {real_game} hold one another")
    if real_mirror.drive.lower() != real_game.drive.lower():
        out.append(f"the mirror ({real_mirror.drive}) is not on the game folder's volume ({real_game.drive}): no hard link can be made")
    return out


def build(game: Path, mirror: Path, written: tuple[str, ...] = WRITTEN) -> tuple[int, list[str]]:
    """Makes the mirror, or brings an existing one to the game folder: folders made, files linked (copied for
    `written`), a name that is not what it should be removed and made again, names the game folder lacks removed.
    Never writes into a file that exists. Returns the exit status and what was done."""
    refused = refusals(game, mirror)
    if refused:
        return 2, [f"REFUSED: {why}" for why in refused]
    files, points = listing(game)
    if points:
        return 2, [f"REFUSED: the game folder holds reparse points, which a mirror would not have: {points[:5]}"]
    wanted = {name.lower() for name in written}
    unknown = sorted(name for name in wanted if name not in {rel.lower() for rel in files})
    if unknown:
        return 2, [f"REFUSED: WRITTEN names files the game folder has not: {unknown}"]
    done = {"folders made": 0, "linked": 0, "copied": 0, "kept": 0, "made again": 0, "removed": 0}
    mirror.mkdir(parents=True, exist_ok=True)
    have, mirror_points = listing(mirror)
    if mirror_points:  # not removed here: a tool that deletes through a junction deletes the game's files
        return 2, [f"REFUSED: the mirror holds reparse points; remove each by its own name (os.rmdir of a junction): {mirror_points[:5]}"]
    for rel in sorted((r for r in have if r not in files), key=len, reverse=True):
        target = mirror / rel
        if have[rel] < 0:
            shutil.rmtree(target)  # a folder the game folder lacks: holds no reparse point (listing), so nothing is followed
        elif target.exists():
            target.unlink()
        done["removed"] += 1
    for rel, size in sorted(files.items()):
        source, target = game / rel, mirror / rel
        if size < 0:
            if not target.is_dir():
                target.mkdir(parents=True)
                done["folders made"] += 1
            continue
        copy = rel.lower() in wanted
        if target.exists():
            linked = same_file(source, target)
            mine, theirs = target.stat(), source.stat()
            if (not copy and linked) or (copy and not linked and (mine.st_size, mine.st_mtime_ns) == (theirs.st_size, theirs.st_mtime_ns)):
                done["kept"] += 1
                continue
            target.unlink()  # removes this name only; a hard link's file stays in the game folder
            done["made again"] += 1
        target.parent.mkdir(parents=True, exist_ok=True)
        if copy:
            shutil.copy2(source, target)
            done["copied"] += 1
        else:
            os.link(source, target)
            done["linked"] += 1
    ok, said = check(game, mirror, written)
    return (0 if ok else 1), [", ".join(f"{k} {v:,}" for k, v in done.items()), *said]


def check(game: Path, mirror: Path, written: tuple[str, ...] = WRITTEN) -> tuple[bool, list[str]]:
    """The mirror against the game folder: the same folders and files with the same sizes; every file of `written` a
    copy, every other file a hard link to the game folder's; no reparse point. Returns whether it passes and what it
    found."""
    refused = refusals(game, mirror)
    if refused or not mirror.is_dir():
        return False, [f"not a mirror: {why}" for why in refused or [f"no folder {mirror}"]]
    a, game_points = listing(game)
    b, points = listing(mirror)
    wanted = {name.lower() for name in written}
    problems = [f"a reparse point in the mirror: {rel}" for rel in points] + [f"a reparse point in the game folder: {rel}" for rel in game_points]
    missing, extra = sorted(set(a) - set(b)), sorted(set(b) - set(a))
    problems += [f"not in the mirror: {rel}" for rel in missing[:20]] + [f"not in the game folder: {rel}" for rel in extra[:20]]
    sizes = [rel for rel in sorted(set(a) & set(b)) if a[rel] != b[rel]]
    problems += [f"another size: {rel} ({a[rel]:,} bytes in the game folder, {b[rel]:,} in the mirror)" for rel in sizes[:20]]
    kinds = [rel for rel in sorted(set(a) & set(b)) if (a[rel] >= 0) != (b[rel] >= 0)]
    problems += [f"a folder on one side and a file on the other: {rel}" for rel in kinds]
    linked = copied = 0
    for rel in sorted(r for r in set(a) & set(b) if a[r] >= 0 and b[r] >= 0):
        same = same_file(game / rel, mirror / rel)
        if rel.lower() in wanted:
            copied += not same
            if same:
                problems.append(f"DANGER: {rel} is a file a lifted run writes (WRITTEN) and a hard link to the game folder's")
        else:
            linked += same
            if not same:
                problems.append(f"a copy where a hard link to the game folder's file belongs: {rel}")
    folders = sum(1 for v in a.values() if v < 0)
    count = len(a) - folders
    said = [f"game folder {game}: {count:,} files, {folders:,} folders, {sum(v for v in a.values() if v > 0):,} bytes",
            f"mirror {mirror}: {len(b) - sum(1 for v in b.values() if v < 0):,} files ({linked:,} hard links to the game folder's, "
            f"{copied:,} copies), {sum(1 for v in b.values() if v < 0):,} folders, {sum(v for v in b.values() if v > 0):,} bytes"]
    if len(missing) > 20 or len(extra) > 20 or len(sizes) > 20:
        said.append(f"differences: {len(missing):,} not in the mirror, {len(extra):,} not in the game folder, {len(sizes):,} of another size")
    said += problems
    said.append("the same files and sizes; every folder real, every file linked or copied as it should be" if not problems
                else f"DIFFERS: {len(problems):,} problem(s)")
    return not problems, said


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("action", choices=("build", "check"))
    ap.add_argument("--game", type=Path, default=None, help="the game folder (default: what the checkout's \"Total War Rome II\" names)")
    ap.add_argument("--mirror", type=Path, default=MIRROR, help="the mirror (default: %(default)s)")
    args = ap.parse_args(argv)
    game = game_folder(args.game or CHECKOUT_GAME)
    mirror = Path(os.path.abspath(args.mirror))
    if args.action == "build":
        code, said = build(game, mirror)
    else:
        ok, said = check(game, mirror)
        code = 0 if ok else 1
    for line in said:
        say(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
