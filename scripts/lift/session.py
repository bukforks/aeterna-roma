"""One scripted session of the lifted build, a battle played to its end and the game's own quit, and its check.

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
code 0 (summary.json beside the log, when it is the record of that log), with the battle phases the route names among
summary.json's (the sync logs' MANAGER::set_battle_phase entries). Exit 0 when the session is whole, 1 when not.

pydna_ai (no input): the Pydna battle of the battle_logger start-up mode, both sides computer players; it goes into
its conflict phase by itself and is fought to the end (phases 8 VictoryCountdown, B, C and D), and
force_exit_after_battle then ends the game the same way (m_logger: 1931 s).

pydna_concede (the default): the Pydna battle of the battle start-up mode, Start Battle, the opening cinematic
skipped, the Game Menu from the HUD, Concede Defeat and its tick (phases C then D, Complete, in the sync log), End
Battle on the defeat panel, after which the game destroys its window and quits (PostQuitMessage(0), entry_point
returns 0, process exit code 0). The start-up mode loads no front end, so the session does not pass through one; a
route from the front end's menus into a battle is not made yet. The frames are counted from the run's start: after its
TIME TO FIRST FRAME banner the game logs no line in the battle (m_concede5) for an on: entry to wait for.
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
    phases: tuple[str, ...] = ()  # battle phases (battle_ticks.PHASES, by value) summary.json must list


probe = gameplay_ladder.probe
QUIT_MARKERS = tuple(Marker(name, pattern) for name, pattern in zip(
    ("PostQuitMessage(0)", "entry_point returned 0", "DLL_PROCESS_DETACH", "process exit code 0"), gameplay_ladder.QUIT))

CLIENT = "@3840x2160"  # the positions are those of a 3840x2160 client area, the screenshots' size (live.exe scales them)

ROUTES: dict[str, Route] = {
    "pydna_concede": Route(
        about="the Pydna battle (battle start-up mode) started, conceded in its conflict phase, ended from the defeat panel; "
              "the game then quits by itself (no front end: the start-up mode never loaded one)",
        mode="battle", mode_arg=None, force_exit=False, ticks=8000,
        steps=(
            Step("start battle", (f"400:click:1920,147{CLIENT}", f"450:click:1920,147{CLIENT}"),
                 "the deployment screen's Start Battle bar (m_esc frame_380); twice, since m_esc2 and m_concede2 lost the "
                 "click at 400 (their runs had 8 and 20 frames made in the background, the others none; why is not "
                 "established), and a click in the opening cinematic leaves it playing (m_concede3 frame_470)"),
            Step("skip the cinematic", ("540:key:ESCAPE",), "ESC skips the opening cinematic (m_esc; m_concede3 frame_580)"),
            Step("game menu", (f"600:click:22,20{CLIENT}",),
                 "the laurel, first of the HUD's four buttons at the top left (m_concede3 frame_650), opens the Game Menu "
                 "(m_concede4 frame_630); ESC 80 frames after the skip did not (m_concede3 frame_650)"),
            Step("concede", (f"670:click:1920,853{CLIENT}",),
                 "Concede Defeat, the Game Menu's third button (m_esc2 frame_590); the quit dialog builder 0x11211180 "
                 "runs (m_concede4)"),
            Step("confirm", (f"740:click:1882,1036{CLIENT}",),
                 "the tick of the dialog \"You are about to quit this battle.  Are you sure?\" (m_concede4 frame_700); "
                 "phase C and probe 102224d8 follow (m_concede5)"),
            Step("end battle", (f"830:click:1920,1106{CLIENT}",),
                 "End Battle on the Decisive Defeat panel (m_concede5 frame_1990); the game then destroys its window and "
                 "quits (m_session1)"),
        ),
        markers=(
            Marker("conflict", probe(0x1018583F)),
            Marker("quit dialog", probe(0x11211180)),
            Marker("battle over", probe(0x102224D8, 0x10222516)),
            Marker("DestroyWindow", r"\[wm\] DestroyWindow of the game's window called from [0-9a-f]{8} "),
            *QUIT_MARKERS,
        ),
        limit=1200, stall=600, screenshots="380,470,630,700,800", phases=("C", "D")),
    "pydna_ai": Route(
        about="the Pydna battle with both sides computer players (battle_logger start-up mode, its words 0 false and the "
              "battle), no input: fought to its end, then force_exit_after_battle ends the game",
        mode="battle_logger", mode_arg=None, force_exit=True, ticks=30000,
        steps=(),
        markers=(
            Marker("conflict", probe(0x1018583F)),
            Marker("victory countdown", probe(0x102224C1)),
            Marker("battle over", probe(0x102224D8, 0x10222516)),
            Marker("DestroyWindow", r"\[wm\] DestroyWindow of the game's window called from [0-9a-f]{8} "),
            *QUIT_MARKERS,
        ),
        # m_logger: 1930.9 s, conflict from tick 10, phase 8 at tick 3422, C and D at 3525-3526
        limit=3600, stall=900, screenshots="300,1000,2000,4000,8000,12000", phases=("8", "C", "D")),
}


def events_of(route: Route) -> str:
    """The route's steps as one live.exe --input argument."""
    return ";".join(e for step in route.steps for e in step.events)


def command(label: str, route: Route, limit: float | None = None, lock_wait: float | None = None) -> list[str]:
    """battle_ticks.py run's command line for the route."""
    cmd = [sys.executable, str(Path(battle_ticks.__file__)), "run", label, "--mode", route.mode, "--max-frames", "0",
           "--limit", str(int(limit or route.limit)), "--stall", str(int(route.stall))]
    if route.steps:
        cmd += ["--input", events_of(route)]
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
        return found, problems
    if run.get("exit_code") != 0:
        problems.append(f"live.exe's exit code is {run.get('exit_code')}, not 0 ({run.get('verdict')})")
    seen = [p.get("value") for p in run.get("phases") or []]
    for value in route.phases:
        if value not in seen:
            problems.append(f"battle phase {value} is not in the run's tick logs (summary.json phases: {', '.join(map(str, seen)) or 'none'})")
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
