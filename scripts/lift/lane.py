r"""Lanes: worktrees of the repository in which one agent changes, builds and runs the lifted tier beside others.

    python scripts/lift/lane.py create NAME [--base origin/main] [--seed-from CHECKOUT] [--public-inputs] [--no-build]
    python scripts/lift/lane.py list
    python scripts/lift/lane.py remove NAME [--force]

create: the worktree X:\Sandbox\aeterna-NAME on a new branch lane/NAME from --base (git -C X:\decompilation worktree
add), refused when that path exists (even empty) or that branch does. Its "Total War Rome II" is a junction to the main
checkout's game folder; with --public-inputs also src_canonical_out, out and work\indirect_call_cache (the local inputs
of scripts/run_public_tests.py), each only where the main checkout has it. --seed-from copies another checkout's built
tier (its generated\lifted, without runs' outputs) with SEED's robocopy, so that the first build_live.py there reuses
the copied objects instead of compiling them; then python scripts/lift/build_live.py runs in the lane and its timing
line is printed. As reported by the seed experiment of 2026-11-30 (a scratch worktree of 6af1a57 seeded from
X:\Sandbox\aeterna-k-found, not re-run since): the copy 3.756 GB in 1.6 s, the first build 22.6 s with "compile 0.0s"
and no relift, --exe-only then 0.7 s, 1.4 GB on disk.
The original game's records need no copy: gate.py and milestones.py fall back to the canonical records folder
(milestones.default_records).

list: each worktree of the repository at X:\Sandbox\aeterna-*: its branch, commits ahead of and behind origin/main,
whether it has changes, the time of its last run's log, whether a live-run slot's holder runs from it, and the
compatibility layer Windows gives its live.exe path (run_log.compat_layer: a run there gets that layer).

remove: refused while the worktree has changes (commit or discard them first: whatever force, nothing of a lane's own
work is deleted here), while a live-run slot's holder runs from it, and while its branch has commits that --base does
not (unless --force). Every junction and symbolic link in the worktree is then deleted on its own, without following
it (os.rmdir of the link: the folder it points to keeps its files), and the folder each pointed to is checked to be
still there; the tree is searched without entering any link. Only then git worktree remove (which deletes the ignored
generated\ folder) and git branch -D. Never rm -rf or Remove-Item -Recurse a lane: either follows the junction into
the game install.

Several git worktree add or fetch commands at once can collide on ref locks: create lanes one at a time.
"""
from __future__ import annotations

import argparse
import datetime
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_lock  # noqa: E402
import run_log  # noqa: E402

REPO = Path(r"X:\decompilation")  # the main checkout: the game folder and the public inputs are its
SANDBOX = Path(r"X:\Sandbox")
PREFIX = "aeterna-"
BASE = "origin/main"
GAME = "Total War Rome II"
PUBLIC = ("src_canonical_out", "out", r"work\indirect_call_cache")
# The seed copy (infra-seed-build): everything a build reuses, without what runs write.
SEED = ["/E", "/COPY:DAT", "/DCOPY:T", "/MT:16", "/XD", "profile", "live_private", "live_profile",
        "/XF", "last_run.txt", "*.bmp", "*.mem", "*.heap", "*.trace"]
NAME = re.compile(r"[a-z0-9][a-z0-9.-]*")
TIMING = re.compile(r"total \d+\.\d+s$")


class LaneError(Exception):
    pass


def git(*args: str, cwd: Path, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, errors="replace")
    if check and done.returncode != 0:
        raise LaneError(f"git {' '.join(args)} in {cwd}: {(done.stderr or done.stdout).strip()}")
    return done.stdout


def lane_path(name: str, sandbox: Path = SANDBOX) -> Path:
    if not NAME.fullmatch(name):
        raise LaneError(f"lane name {name!r}: lower-case letters, digits, '.' and '-' only")
    return sandbox / f"{PREFIX}{name}"


def branch_exists(repo: Path, branch: str) -> bool:
    return subprocess.run(["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=repo).returncode == 0


def junction(link: Path, target: Path) -> None:
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


def seed(source: Path, lane: Path) -> float:
    """robocopy <source>\\generated\\lifted <lane>\\generated\\lifted with SEED; its seconds. Exit codes 8 and up are
    robocopy's failures."""
    src, dst = source / "generated" / "lifted", lane / "generated" / "lifted"
    if not src.is_dir():
        raise LaneError(f"--seed-from {source}: no generated\\lifted there")
    t0 = time.perf_counter()
    done = subprocess.run(["robocopy", str(src), str(dst), *SEED, "/NFL", "/NDL", "/NJH", "/NP"], capture_output=True,
                          text=True, errors="replace")
    seconds = time.perf_counter() - t0
    if done.returncode >= 8:
        raise LaneError(f"robocopy {src} {dst} failed (exit {done.returncode}):\n{done.stdout[-3000:]}")
    return seconds


def create(name: str, base: str = BASE, seed_from: Path | None = None, public_inputs: bool = False, build: bool = True,
           repo: Path = REPO, sandbox: Path = SANDBOX, say=print) -> Path:
    path, branch = lane_path(name, sandbox), f"lane/{name}"
    if os.path.lexists(path):
        raise LaneError(f"{path} exists: a lane needs a path of its own (an old shell may still hold junctions there)")
    if branch_exists(repo, branch):
        raise LaneError(f"the branch {branch} exists: pick another lane name")
    git("worktree", "add", str(path), "-b", branch, base, cwd=repo)
    say(f"lane: worktree {path} on {branch} from {base} ({git('rev-parse', '--short', 'HEAD', cwd=path).strip()})")
    for rel in (GAME, *(PUBLIC if public_inputs else ())):
        target = repo / rel
        if not target.is_dir():
            say(f"lane: no {target}: {rel} not linked")
            continue
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        junction(path / rel, target)
        say(f"lane: junction {path / rel} -> {target}")
    if seed_from is not None:
        seconds = seed(Path(seed_from), path)
        say(f"lane: generated\\lifted copied from {seed_from} in {seconds:.1f} s")
    say(run_log.launcher_line(path / "generated" / "lifted" / "live" / "live.exe"))
    if build:
        line = build_live(path)
        say(f"lane: build_live.py: {line}")
    return path


def build_live(path: Path) -> str:
    """python scripts/lift/build_live.py in the lane, its output shown as it comes; its timing line."""
    proc = subprocess.Popen([sys.executable, str(path / "scripts" / "lift" / "build_live.py")], cwd=path,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    timing = ""
    for line in proc.stdout:
        print(line, end="", flush=True)
        if TIMING.search(line.rstrip()):
            timing = line.strip()
    if proc.wait() != 0:
        raise LaneError(f"build_live.py in {path} failed (exit {proc.returncode})")
    return timing or "no timing line"


def links(root: Path) -> list[Path]:
    """Every junction or symbolic link under root, found without entering one."""
    found, stack = [], [root]
    while stack:
        with os.scandir(stack.pop()) as entries:
            for entry in entries:
                attrs = entry.stat(follow_symlinks=False).st_file_attributes
                if entry.is_junction() or entry.is_symlink() or attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    found.append(Path(entry.path))
                elif entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
    return sorted(found)


def unlink(link: Path, say=print) -> None:
    """Deletes the link alone (RemoveDirectoryW on a junction or a directory link removes the link, not what it points
    to) and checks that what it pointed to is still there."""
    target = os.readlink(link)
    plain = target[4:] if target.startswith("\\\\?\\") else target
    there = os.path.exists(target)
    if os.lstat(link).st_file_attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
        os.rmdir(link)
    else:
        os.unlink(link)
    if os.path.lexists(link):
        raise LaneError(f"{link} is still there after its removal")
    if there and not os.path.exists(target):
        raise LaneError(f"{plain}, which {link} pointed to, is gone")
    say(f"lane: link {link} removed; {plain} {'is still there' if there else 'was not there before either'}")


def worktrees(repo: Path) -> dict[Path, str]:
    """Each worktree of repo: its branch ('' when detached)."""
    found, path = {}, None
    for line in git("worktree", "list", "--porcelain", cwd=repo).splitlines():
        if line.startswith("worktree "):
            path = Path(line[9:])
            found[path] = ""
        elif line.startswith("branch ") and path is not None:
            found[path] = line[7:].removeprefix("refs/heads/")
    return found


def same(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def changes(path: Path, skip: list[Path]) -> list[str]:
    """git status of the worktree, without the links lane.py made (git lists an untracked junction as a folder).
    --no-optional-locks: another agent may be working in it, and status would otherwise refresh its index."""
    out = []
    for line in git("--no-optional-locks", "status", "--porcelain", cwd=path).splitlines():
        rel = line[3:].strip('"').rstrip("/")
        if not any(same(path / rel, link) for link in skip):
            out.append(line)
    return out


def slot_holders(path: Path) -> list[str]:
    held = []
    for slot in range(live_lock.MAX_SLOTS):  # an exclusive holder's, or one left above a lowered slot count
        info = live_lock.read_info(slot)
        if info and info.get("checkout") and same(Path(info["checkout"]), path):
            held.append(f"slot {slot}: {live_lock.describe(info)}")
    return held


def remove(name: str, force: bool = False, base: str = BASE, repo: Path = REPO, sandbox: Path = SANDBOX, say=print) -> None:
    path, branch = lane_path(name, sandbox), f"lane/{name}"
    if not any(same(path, wt) for wt in worktrees(repo)):
        raise LaneError(f"{path} is not a worktree of {repo}")
    found = links(path)
    dirty = changes(path, found)
    if dirty:
        raise LaneError(f"{path} has changes; commit or discard them first:\n  " + "\n  ".join(dirty[:20]))
    held = slot_holders(path)
    if held:
        raise LaneError(f"a live run of {path} holds a slot: " + "; ".join(held))
    ahead = int(git("rev-list", "--count", f"{base}..{branch}", cwd=repo).strip())
    if ahead and not force:
        raise LaneError(f"{branch} has {ahead} commits that {base} does not: merge them, or --force to drop them")
    for link in found:
        unlink(link, say)
    git("worktree", "remove", str(path), cwd=repo)
    # -D: whether it is merged was checked against base above (git branch -d would ask the main checkout's HEAD instead)
    git("branch", "-D", branch, cwd=repo)
    say(f"lane: worktree {path} and branch {branch} removed")


def describe(path: Path, branch: str, base: str = BASE) -> str:
    if not path.is_dir():
        return f"{path}  {branch or '(detached)'}\n    the folder is missing (git worktree prune drops the record)"
    counts = git("rev-list", "--left-right", "--count", f"{base}...HEAD", cwd=path, check=False).split()
    position = f"{counts[1]} ahead, {counts[0]} behind {base}" if len(counts) == 2 else f"not comparable with {base}"
    dirty = changes(path, [path / GAME, *(path / rel for rel in PUBLIC)])
    log = path / "generated" / "lifted" / "live" / "last_run.txt"
    last = (datetime.datetime.fromtimestamp(log.stat().st_mtime).strftime("%Y-%m-%d %H:%M") if log.is_file() else "none")
    held = slot_holders(path)
    layer = run_log.compat_layer(path / "generated" / "lifted" / "live" / "live.exe") or "none"
    return (f"{path}  {branch or '(detached)'}\n    {position}; {'changed: ' + str(len(dirty)) + ' paths' if dirty else 'clean'}; "
            f"last run {last}; {'; '.join(held) if held else 'no live-run slot'}; compatibility layer {layer}")


def list_lanes(repo: Path = REPO, sandbox: Path = SANDBOX, base: str = BASE) -> list[str]:
    return [describe(path, branch, base) for path, branch in worktrees(repo).items()
            if same(path.parent, sandbox) and path.name.startswith(PREFIX)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("create", help="a new lane: worktree, junctions, seed copy, build")
    c.add_argument("name")
    c.add_argument("--base", default=BASE, help="what the lane's branch starts from (default %(default)s)")
    c.add_argument("--seed-from", type=Path, default=None, metavar="CHECKOUT",
                   help="copy this checkout's generated\\lifted (robocopy, without runs' outputs) before the build")
    c.add_argument("--public-inputs", action="store_true",
                   help="also junction src_canonical_out, out and work\\indirect_call_cache (scripts/run_public_tests.py)")
    c.add_argument("--no-build", action="store_true", help="do not run build_live.py")
    sub.add_parser("list", help="the lanes, their branch state, last run, slot and compatibility layer")
    r = sub.add_parser("remove", help="links first, then the worktree and the branch")
    r.add_argument("name")
    r.add_argument("--base", default=BASE, help="a branch with commits this does not have is kept (default %(default)s)")
    r.add_argument("--force", action="store_true", help="remove a lane whose branch has commits --base does not have")
    args = ap.parse_args(argv)
    try:
        if args.command == "create":
            create(args.name, args.base, args.seed_from, args.public_inputs, not args.no_build)
        elif args.command == "list":
            print("\n".join(list_lanes()) or f"no worktrees at {SANDBOX}\\{PREFIX}*")
        else:
            remove(args.name, args.force, args.base)
    except LaneError as error:
        print(f"lane.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
