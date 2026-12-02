"""Frame rates of a live run, read from its log: live.exe prints "[fps] frames A-B: X.XX fps, run T.TTT s" after every
50th Present (A's Present to B's, on its own clock).

    python scripts/lift/fps_report.py [<last_run.txt>] [--times <line_times.tsv>]

    menu      from the frame the game logged "TIME TO FIRST FRAME" at to the first scripted message ("[input] frame=")
              or the end of the run
    battle    from the battle rung's probe ("REACHED: guest address 1018583f", milestones.BATTLE_CONFLICT) to the end
    also      the backbuffer size of a saved screenshot, the client area and the frame times live.exe reported, and
              how many Presents were answered DXGI_STATUS_OCCLUDED

A rate is (B2 - B1) / (T2 - T1) between the first and the last "[fps]" line of the part. The frame of the "TIME TO
FIRST FRAME" line is the one an "[input] on:" or "[stop-after]" line gives for it; without one, the first "[fps]" line
that came after it in line_times.tsv (written beside the log by build_live.py --run; the log itself is stdout, then
stderr, where the game's lines are). The log defaults to generated/lifted/live/last_run.txt.

Exit 1 when the run is not valid for timing: a Present was answered DXGI_STATUS_OCCLUDED (the window's content was not
visible, so the game's frames were not all drawn); a Present was made while the game's window was not the foreground
one ("frames in the background" line; in a log without it, live.exe's "window:" line saying that the foreground
stayed with another window, or with none): the rate is then not comparable with a run in front (two menu runs of
2026-11-30: 30.00 fps with the window behind another program's, 153.91 fps in front); the log has no "frames
presented" line (the run did not end with its report); or its launcher's record beside it, the one whose log_sha256 is
the log's (build_live.py's status.json, battle_ticks.py run's summary.json), says the run had a shared live-run slot
(live_slot: other runs may have shared the machine; scripts/lift/live_lock.py). A speed figure comes from a run that
had the machine to itself: build_live.py --run --exclusive, battle_ticks.py run --exclusive, or a gate run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from image import GENERATED  # noqa: E402
from milestones import BATTLE_CONFLICT  # noqa: E402

FPS = re.compile(r"^\[fps\] frames (\d+)-(\d+): ([\d.]+) fps, run ([\d.]+) s$")
MENU_TEXT = "TIME TO FIRST FRAME"
# "[stop-after]" can follow guest text that had no line end yet (both print to the one stdout)
MENU_FRAME = re.compile(r"(?:^\[input\] on:|\[stop-after\] ).*TIME TO FIRST FRAME.* (?:came at frame|frame) (\d+)", re.M)
FIRST_INPUT = re.compile(r"^\[input\] frame=(\d+) msg=", re.M)
SHOT = re.compile(r"^REACHED: saved screenshot .+? \((\d+x\d+) fmt=\d+\) at frame \d+$", re.M)
CLIENT = re.compile(r"^client area:\s+(.*)$", re.M)
TIMES = re.compile(r"^frame times:\s+(.*)$", re.M)
PRESENTED = re.compile(r"^frames presented:\s+(\d+), (\d+) of them answered DXGI_STATUS_OCCLUDED", re.M)
BACKGROUND = re.compile(r"^frames in the background:\s+(\d+) of them made while the game's window was not the foreground", re.M)
# live_input.c inp_front_text, printed once when the game first brings its window to the top; can follow guest text
WINDOW_BEHIND = re.compile(r"window: ((?:the foreground stays with|no window has the foreground)[^\n]*)")


def points(lines: list[str]) -> list[tuple[int, int, float]]:
    """(line index, frame B, run seconds T) of each [fps] line."""
    return [(i, int(m.group(2)), float(m.group(4))) for i, line in enumerate(lines) if (m := FPS.match(line))]


def rate(part: list[tuple[int, int, float]]) -> str | None:
    if len(part) < 2 or part[-1][2] <= part[0][2]:
        return None
    (_, b1, t1), (_, b2, t2) = part[0], part[-1]
    return f"{(b2 - b1) / (t2 - t1):.2f} fps over frames {b1}-{b2} ({t2 - t1:.1f} s, run {t1:.1f}-{t2:.1f} s)"


def menu_start(text: str, pts, times: str | None) -> tuple[int | None, str]:
    """The frame the menu part starts at, and where it came from."""
    hit = MENU_FRAME.search(text)
    if hit:
        return int(hit.group(1)), "its frame in the log"
    if times is None:
        return None, "no line gives its frame and there is no line_times.tsv"
    rows = [row.split("\t", 2) for row in times.splitlines() if row.count("\t") >= 2]
    at = next((int(ms) for ms, _, line in rows if MENU_TEXT in line), None)
    if at is None:
        return None, "not in line_times.tsv"
    after = next((FPS.match(line) for ms, _, line in rows if int(ms) > at and FPS.match(line)), None)
    if after is None:
        return None, "no [fps] line came after it"
    return int(after.group(2)), "the first [fps] line after it (line_times.tsv)"


def report(text: str, times: str | None = None, live_slot: str | None = None) -> tuple[list[str], int]:
    """The report's lines and the exit code. live_slot: the run's slot mode, when its launcher recorded it."""
    lines = text.splitlines()
    pts = points(lines)
    out = [f"[fps] lines: {len(pts)}" + (f" (frames {pts[0][1]}-{pts[-1][1]})" if pts else "")]
    if MENU_TEXT not in text:
        out.append(f"menu: the game logged no \"{MENU_TEXT}\" line")
    else:
        start, source = menu_start(text, pts, times)
        click = FIRST_INPUT.search(text)
        end = int(click.group(1)) if click else None
        if start is None:
            out.append(f"menu: the frame of \"{MENU_TEXT}\" is not known ({source})")
        else:
            part = [p for p in pts if p[1] >= start and (end is None or p[1] <= end)]
            shown = rate(part)
            until = f"the first scripted message (frame {end})" if end is not None else "the end of the run"
            out.append(f"menu: {shown}, from \"{MENU_TEXT}\" (frame {start}, {source}) to {until}" if shown else
                       f"menu: fewer than two [fps] lines between \"{MENU_TEXT}\" (frame {start}) and {until}")
    probe = f"REACHED: guest address {BATTLE_CONFLICT:08x}"
    at = next((i for i, line in enumerate(lines) if line.startswith(probe)), None)
    if at is None:
        out.append(f"battle: no \"{probe}\" line")
    else:
        shown = rate([p for p in pts if p[0] > at])
        out.append(f"battle: {shown}, from the battle rung's probe to the end" if shown
                   else "battle: fewer than two [fps] lines after the battle rung's probe")
    shots = SHOT.findall(text)
    out.append(f"backbuffer: {', '.join(sorted(set(shots)))} (saved screenshots)" if shots else "backbuffer: no screenshot saved")
    for name, pattern in (("client area", CLIENT), ("frame times", TIMES)):
        hit = pattern.search(text)
        out.append(f"{name}: {hit.group(1)}" if hit else f"{name}: not in the log")
    presented = PRESENTED.search(text)
    if presented is None:
        out.append("NOT VALID FOR TIMING: no \"frames presented\" line (the run did not end with its report)")
        return out, 1
    n, occluded = int(presented.group(1)), int(presented.group(2))
    if occluded:
        out.append(f"NOT VALID FOR TIMING: {occluded} of {n} Presents were answered DXGI_STATUS_OCCLUDED (the window's "
                   "content was not visible)")
        return out, 1
    background = BACKGROUND.search(text)
    if background is not None and int(background.group(1)):
        out.append(f"NOT VALID FOR TIMING: {background.group(1)} of {n} Presents were made while the game's window was "
                   "not the foreground one (the rate is not comparable with a run in front)")
        return out, 1
    behind = WINDOW_BEHIND.search(text)
    if background is None and behind is not None:
        out.append(f"NOT VALID FOR TIMING: the game's window did not get the foreground (\"window: {behind.group(1)[:90]}"
                   "...\"), and the log does not count the Presents made in the background")
        return out, 1
    if live_slot == "shared":
        out.append("NOT VALID FOR TIMING: the run had a shared live-run slot (its launcher's live_slot), so other runs may "
                   "have shared the machine: a speed figure needs a run with every slot (--exclusive)")
        return out, 1
    out.append(f"frames presented: {n}, none answered DXGI_STATUS_OCCLUDED"
               + (", none made in the background" if background is not None else "")
               + (", the machine to itself (every live-run slot)" if live_slot == "exclusive" else "") + ": valid for timing")
    return out, 0


def live_slot_of(log: Path) -> str | None:
    """The live-run slot mode ("shared" or "exclusive") the launcher's record beside log gives, when that record is
    log's (its log_sha256); None when none does (a launcher before slot modes, when one run at a time was the rule)."""
    digest = hashlib.sha256(log.read_bytes()).hexdigest()
    for name in ("status.json", "summary.json"):
        try:
            record = json.loads(log.with_name(name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("log_sha256") == digest:
            return record.get("live_slot")
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("log", nargs="?", type=Path, default=GENERATED / "live" / "last_run.txt")
    ap.add_argument("--times", type=Path, default=None, help="line_times.tsv of the run (default: beside the log)")
    args = ap.parse_args(argv)
    times = args.times or args.log.with_name("line_times.tsv")
    text = args.log.read_text(encoding="utf-8", errors="replace")
    lines, code = report(text, times.read_text(encoding="utf-8", errors="replace") if times.exists() else None,
                         live_slot_of(args.log))
    print(f"fps_report: {args.log}")
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
