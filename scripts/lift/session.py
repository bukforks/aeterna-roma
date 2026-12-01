"""One scripted session of the lifted build, from a battle to the front end and the game's own quit, and its check.

    python scripts/lift/session.py run <label> [--route ROUTE] [--limit S] [--lock-wait S] [--dry-run]
    python scripts/lift/session.py check <run folder or run.txt> [--route ROUTE]
    python scripts/lift/session.py routes

run: a session as battle_ticks.py run makes a run (scripts/lift/battle_ticks.py: a fresh copy of the build's profile
with the route's switches in scripts\\user.script.txt, this checkout's lock and a live-run slot, live.exe with
--max-insns 0 and a wall-clock limit, its output written as it comes to generated/lifted/battle_ticks/<label>/run.txt,
the stall watch with guest thread dumps, summary.json). The route gives the start-up mode, the switches and live.exe's
scripted input (--input): its steps, each a few events at frames counted from a line the game logs (on:TEXT), with
where each position comes from. --dry-run prints battle_ticks.py's command line and runs nothing.

check: the route's markers in the run's log, each after the one before (the runner's lines: probe first hits of
port/lifted_live/probes.tsv and the quit lines of scripts/lift/gameplay_ladder.py), no STOP line, and live.exe's exit
code 0 (summary.json beside the log, when it is the record of that log). Exit 0 when the session is whole, 1 when not.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import battle_ticks  # noqa: E402
import gameplay_ladder  # noqa: E402


@dataclass(frozen=True)
class Step:
    name: str
    events: tuple[str, ...]  # live.exe --input events, in order (live_input.c INP_USAGE)
    source: str              # where the positions and frames come from


@dataclass(frozen=True)
class Marker:
    name: str
    pattern: str             # a regular expression on the run's log (not anchored: see gameplay_ladder.py)


@dataclass(frozen=True)
class Route:
    about: str
    mode: str
    mode_arg: str | None
    force_exit: bool
    ticks: int | None
    steps: tuple[Step, ...]
    markers: tuple[Marker, ...]
    limit: float             # live.exe --max-seconds
    stall: float
    screenshots: str = ""


probe = gameplay_ladder.probe
QUIT_MARKERS = tuple(Marker(name, pattern) for name, pattern in zip(
    ("PostQuitMessage(0)", "entry_point returned 0", "DLL_PROCESS_DETACH", "process exit code 0"), gameplay_ladder.QUIT))

ROUTES: dict[str, Route] = {}


def events_of(route: Route) -> str:
    """The route's steps as one live.exe --input argument."""
    return ";".join(e for step in route.steps for e in step.events)


def command(label: str, route: Route, limit: float | None = None, lock_wait: float | None = None) -> list[str]:
    """battle_ticks.py run's command line for the route."""
    cmd = [sys.executable, str(Path(battle_ticks.__file__)), "run", label, "--mode", route.mode, "--max-frames", "0",
           "--limit", str(int(limit or route.limit)), "--stall", str(int(route.stall)), "--input", events_of(route)]
    if route.mode_arg is not None:
        cmd += ["--mode-arg", route.mode_arg]
    if not route.force_exit:
        cmd.append("--no-force-exit")
    if route.ticks is not None:
        cmd += ["--ticks", str(route.ticks)]
    if route.screenshots:
        cmd += ["--screenshots", route.screenshots]
    if lock_wait is not None:
        cmd += ["--lock-wait", str(int(lock_wait))]
    return cmd


def check(text: str, run: dict | None, route: Route) -> tuple[list[tuple[str, str | None]], list[str]]:
    """Each marker with the log line that shows it (None: not found after the marker before), and what else keeps the
    session from being whole (a STOP line, live.exe's exit code, a run record that is not this log's)."""
    found, at, problems = [], 0, []
    for marker in route.markers:
        hit = re.compile(marker.pattern, re.M).search(text, at)
        if hit is None:
            found.append((marker.name, None))
            continue
        start, end = text.rfind("\n", 0, hit.start()) + 1, text.find("\n", hit.start())
        end = len(text) if end == -1 else end
        found.append((marker.name, text[start:end].rstrip("\r")))
        at = end
    stop = re.search(gameplay_ladder.STOP + ".*", text)
    if stop:
        problems.append(f"STOP line: {stop.group(0).strip()}")
    if run is None:
        problems.append("no summary.json beside the log that is its record (log_sha256): live.exe's exit code is not known")
    elif run.get("exit_code") != 0:
        problems.append(f"live.exe's exit code is {run.get('exit_code')}, not 0 ({run.get('verdict')})")
    return found, problems


def read_run(path: Path) -> tuple[str, dict | None]:
    log = path / "run.txt" if path.is_dir() else path
    text = log.read_text(encoding="utf-8", errors="replace")
    digest = hashlib.sha256(log.read_bytes()).hexdigest()
    try:
        run = json.loads((log.parent / "summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        run = None
    return text, run if run is not None and run.get("log_sha256") == digest else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="what", required=True)
    r = sub.add_parser("run")
    r.add_argument("label")
    r.add_argument("--route", default=next(iter(ROUTES), None), choices=sorted(ROUTES))
    r.add_argument("--limit", type=float, help="seconds: live.exe --max-seconds (default: the route's)")
    r.add_argument("--lock-wait", type=float, help="wait at most S s for this checkout's lock and a live-run slot (exit 3)")
    r.add_argument("--dry-run", action="store_true")
    c = sub.add_parser("check")
    c.add_argument("run", type=Path)
    c.add_argument("--route", default=next(iter(ROUTES), None), choices=sorted(ROUTES))
    sub.add_parser("routes")
    args = ap.parse_args(argv)
    if args.what == "routes":
        for name, route in ROUTES.items():
            print(f"{name}: {route.about}")
            for step in route.steps:
                print(f"    {step.name}: {';'.join(step.events)}  ({step.source})")
            print("    markers: " + ", ".join(m.name for m in route.markers))
        return 0
    if args.route is None:
        ap.error("no route is defined")
    route = ROUTES[args.route]
    if args.what == "run":
        cmd = command(args.label, route, args.limit, args.lock_wait)
        print(subprocess.list2cmdline(cmd))
        if args.dry_run:
            return 0
        code = subprocess.call(cmd, cwd=str(battle_ticks.ROOT))
        if code == 3:
            return 3
        return main(["check", str(battle_ticks.OUT / args.label), "--route", args.route])
    text, run = read_run(args.run)
    found, problems = check(text, run, route)
    for name, line in found:
        print(f"{name}: " + (line if line is not None else "NOT FOUND after the marker before"))
    for problem in problems:
        print(problem)
    whole = all(line is not None for _, line in found) and not problems
    print("session: whole" if whole else "session: not whole")
    return 0 if whole else 1


if __name__ == "__main__":
    raise SystemExit(main())
