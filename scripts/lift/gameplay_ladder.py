"""The live gameplay completion record: what scripted sessions of the lifted build have done in the game, rung by rung.

    python scripts/lift/gameplay_ladder.py <run log> [<run log> ...]            each rung: REACHED in which log, or not
    python scripts/lift/gameplay_ladder.py <run log> [...] --record             and write port/lifted_live/gameplay_ladder.json
    python scripts/lift/gameplay_ladder.py --check                              the record holds to its rules, and the
                                                                                README row is the one the record gives
    python scripts/lift/gameplay_ladder.py --readme                             write the README row from the record

It is a record of its own, beside the start-up ladder (scripts/lift/milestones.py, port/lifted_live/milestones.json),
which it neither reads nor changes: that ladder ends at the battle's conflict phase and counts rungs compared with the
original; this one counts what a lifted run has done, compared with nothing. A run log is the output of live.exe
(build_live.py --run's last_run.txt, battle_ticks.py run's run.txt); its run record is the status.json (build_live.py)
or summary.json (battle_ticks.py run) beside it whose log_sha256 is the log's. A rung is REACHED by a log that has a
line for each of its rule's lines, in that order (each line a regular expression; | separates alternatives), has no
line matching one of its absent lines nor live.exe --survey's "SURVEY RUN, NOT EXECUTION" report (an import without a
shim returned 0 there), and whose run record satisfies its run conditions:
    mode=M           the run's start-up mode was M (summary.json "mode")
    wrote=FOLDER     the game wrote a non-empty file into a folder named FOLDER of the run's profile
                     (summary.json "profile_written")
    from=FOLDER      the run started from a copy of another run's profile (battle_ticks.py --profile-from) whose
                     folders named FOLDER held one file, and one only (summary.json "profile_from"): the save a
                     load screen of that run could list
A log whose run record shows a --survey run (--survey in summary.json's command or status.json's live_args) must also
hold live.exe's report as far as its "imports called:" line: in such a run an import without a shim returns 0 and
prints nothing, and live.exe lists those imports only in its report (port/lifted_live/live_main.c report(), between
its "static imports with a shim:" and "imports called:" lines), so the log of a --survey run that was killed or
crashed does not say whether what it shows was executed. A log without a run record is read as it is: how it ran is not known, and
--record does not record from it.
The probe lines are the runner's first-hit lines of port/lifted_live/probes.tsv (scripts/lift/live_probes.py), whose
rows say what each address is in the image (scripts/test_live_probes.py reads them there). None of the patterns is
anchored at a line's start: the runner's line can follow guest output that has no line end yet on the same stream (a
run of 2026-12-01 had "...0MREACHED: guest address 11056dba, ...").

--record keeps each log it records a rung from in the run archive (scripts/lift/run_archive.py: %LOCALAPPDATA%\\aeterna\\
runs, or --archive DIR) with its run record beside it, and writes for the rung its evidence lines, the archive folder's
name, the log's SHA-256 and the build from the run record: live.exe's and lifted.dll's SHA-256, the source commit and
whether tracked files differed from it, the mode, the switches and live.exe's arguments, the checkout's own paths cut
to paths from the checkout. The checkout is the run's: the folder that holds the log's generated folder (another
checkout's log, read where it lies, as an integrator does), else this one. --record writes nothing when a rung's log has no run record naming its build and source
commit, or when the record it would write fails --check. A rung the committed record has and the logs given do not
show stays as it is: a record never loses a rung. --only RUNG (repeatable) records only those rungs from the logs and
leaves the others as the record has them: a rule can match a log that does not show what the rung says (a campaign
start-up run logs TIME TO FIRST FRAME at the campaign map, with no front end).

--check: the rungs and their rules are the module's, the counts are the rungs', each REACHED rung's evidence lines
satisfy its rule in order (and its run conditions), it names its archive folder, log SHA-256, binaries and source
commit, and the record holds no absolute path. When a rung's archive folder is on this machine, its log is read
again: its SHA-256 must be the recorded one and the rung must be REACHED by it with the same evidence; a folder not on
this machine is named in a note, not as a problem.

The record is one row of the README status table, "Live gameplay record", under the start-up ladder's row: "N / M
rungs" (rungs reached of all, no percentage: nothing is compared), the reached rungs by the start-up mode of the run
that shows each, and the rungs not established (row). --record writes the row with the record, --readme writes it
from the committed record, and --check fails while the README's row is not the one the record gives (as
milestones.py --check does for its row); scripts/test_gameplay_ladder.py holds the row to the file, and
scripts/gen_status_site.py reads both.
"""
from __future__ import annotations

import argparse
import datetime
import gzip
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_probes  # noqa: E402
import run_archive  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
RECORD = ROOT / "port" / "lifted_live" / "gameplay_ladder.json"
README = ROOT / "README.md"
ROW = re.compile(r"(?m)^\| Live gameplay record \|.*$")
AFTER = re.compile(r"(?m)^\| Live x64 run milestones \|.*$")  # the row goes under the start-up ladder's (milestones.py)
RUN_RECORDS = ("status.json", "summary.json")  # build_live.py --run's, battle_ticks.py run's: beside the log
BUILD_KEYS = ("live_exe_sha256", "lifted_dll_sha256", "source_commit", "source_changed", "mode", "switches")
ABSOLUTE = re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\[^\\\s]")  # a drive path or a UNC path in a string


def probe(*addrs: int) -> str:
    """A rule line: the first hit of any of these probes."""
    return "|".join(re.escape(live_probes.reached_line(a)) for a in addrs)


STOP = r"STOP: "  # live.exe's STOP line (port/lifted_live/live_main.c report)
# live.exe --survey's report when an import without a shim was called and returned 0: what followed did not happen in
# the real program, so such a log is evidence for no rung (a survey run that called none is a real run).
NOT_EXECUTION = r"SURVEY RUN, NOT EXECUTION: "
# live.exe's report lines before and after the place of that list (live_main.c report(), which each way a run ends
# calls after the lines the rules read: the guest's ExitProcess, --record-stop, main's end): a log with both, in
# order, has the whole list, and no list there means no import without a shim was called.
REPORT = (r"static imports with a shim: +\d+ of \d+", r"imports called:")
# live.exe's lines for the game's PostQuitMessage, entry_point's return 0 (a nonzero one asks Rome2.exe to start the
# game again: [launcher] line), the DLL's DLL_PROCESS_DETACH and the end of the process with code 0, in that order
# (port/lifted_live/live_main.c: launcher_end, process_exit).
QUIT = (r"\[quit\] PostQuitMessage\(0\) called from [0-9a-f]{8} ",
        r"REACHED: entry_point returned 0$",
        r"REACHED: DLL entry returned \d+ for DLL_PROCESS_DETACH ",
        r"REACHED: process exit, code 0$")
# A WM_CLOSE for the game's window (live.exe's [wm] line, whoever sent it) and a scripted one (--input F:close: the
# [input] line of the message taken). The game's code sends none: PostMessageA/W are not imported and SendMessageW is
# called only at 0x100fe34e and 0x100fe607 (in 0x100fd1d0, with 0x31 and 0x28), so a WM_CLOSE comes from a script, a
# person or Windows. Without one, the game's window is destroyed only by its own teardown: DestroyWindow at 0x100fd120
# (in 0x100fd0e0, called from 0x100e0810 at 0x100e0fcb).
CLOSES = (r"\[wm\] WM_CLOSE for the game's window ", r"\[input\] frame=\d+ msg=0x10 ")
# The campaign rung's rule lines: a campaign world is created (WorldCreated), then its first tick runs.
CAMPAIGN_WORLD = (probe(0x106BA23E, 0x106BC09B), probe(0x106C3A92))
# (id, name, what it shows, rule lines in order, absent lines, run conditions)
RUNGS = (
    # The banner alone is not the front end: a battle or battle_logger start-up mode logs it too and never loads a
    # front end (m_sess2, m_logger: 11056dba=0). Front-end runs pass FrontendScreenTransition first (m_rec_quit at
    # 134.395 s, banner 135 s; m_fe_tick at 200.166 s, banner 201 s).
    ("menu", "menu", "the front end is up: the game passes its FrontendScreenTransition event (probe 0x11056dba) and "
     "then logs its TIME TO FIRST FRAME banner", (probe(0x11056DBA), r"^\*\*\*  TIME TO FIRST FRAME: \d+seconds$"), (), ()),
    ("quit", "the game's own quit", "the game ends itself: it calls PostQuitMessage(0), entry_point returns 0, the game "
     "DLL gets DLL_PROCESS_DETACH and the process ends with code 0, with no STOP", QUIT, (STOP,), ()),
    # 0x11049b70 builds the front end's quit dialog itself (quit_game_main in ui\Common UI\dialogue_box, 0x11049c51-
    # 0x11049c8e) once past the probe; 0x11211180 (another builder of a quit dialog) is not needed on this path.
    ("frontend_quit", "the front end's Quit", "the front end's Quit button is taken (probe 0x11049c35, where 0x11049b70 "
     "goes on to build its quit dialog), then the game ends itself as in the rung above, with no WM_CLOSE for its window "
     "in the run (none scripted, none sent) and no STOP", (probe(0x11049C35), *QUIT), (STOP, *CLOSES), ()),
    ("battle", "battle conflict", "a battle's conflict phase starts (probe 0x1018583f, milestones.py's battle rung)",
     (probe(0x1018583F),), (), ()),
    ("battle_end", "battle over", "the battle script names the phase Complete (probe 0x102224d8 or 0x10222516)",
     (probe(0x102224D8, 0x10222516),), (), ()),
    ("battle_completed", "BattleCompleted", "the BattleCompleted event is passed on (probe 0x10753e83)",
     (probe(0x10753E83),), (), ()),
    ("campaign", "campaign world", "a campaign world is created (WorldCreated: probe 0x106ba23e or 0x106bc09b) and then "
     "its first tick runs (FirstTickAfterWorldCreated: 0x106c3a92)", (probe(0x106BA23E, 0x106BC09B), probe(0x106C3A92)), (), ()),
    ("turn", "campaign turn end", "a faction's turn ends (FactionTurnEnd: probe 0x107b34ba)", (probe(0x107B34BA),), (), ()),
    # save_games\ is the folder name the image holds at 0x117453dc (UTF-16).
    ("save", "save", "the game saves (SavingGame: probe 0x107e6da0) and a non-empty file is new or changed in a "
     "save_games folder of the run's profile, with no STOP", (probe(0x107E6DA0),), (STOP,), ("wrote=save_games",)),
    ("load", "load", "a campaign_load run loads its save (LoadingGame: probe 0x107e4301) and then the loaded world's "
     "first tick runs (FirstTickAfterWorldCreated: 0x106c3a92), with no STOP", (probe(0x107E4301), probe(0x106C3A92)),
     (STOP,), ("mode=campaign_load",)),
    # A campaign's battle: the probes of probes.tsv in the order the battle comes (cb runs of lane p-cbattle). The
    # pending battle is 0x10789650's PendingBattle, the pre-battle panel's Attack 0x110e9f04 (auto-resolve is the
    # listener's next test, so a battle past it is fought); the conflict probe is the battle rung's.
    ("campaign_battle", "campaign battle", "a battle of a campaign is fought: the campaign's world is created and ticks "
     "(as the campaign rung), a battle is pending in it (PendingBattle: probe 0x107897fb), the pre-battle panel's Attack "
     "is taken, not auto-resolve (0x110e9f04), and the battle's conflict phase starts (0x1018583f), with no STOP",
     (*CAMPAIGN_WORLD, probe(0x107897FB), probe(0x110E9F04), probe(0x1018583F)), (STOP,), ()),
    # BattleCompleted is passed on only inside the campaign tick: 0x106c38f0 calls 0x1078d920, which alone calls
    # 0x107503c0, the function of 0x10753e83 (scripts/test_live_probes.py), so its first hit after the battle is the
    # campaign's tick running after that battle. The battle rungs' Complete probes are no rule here: the battle
    # script's notifier 0x10222380 is not reached in this battle (cb4_battle, cb6_route: 102224d8=0 and 10222516=0, with
    # phases C and D in the sync log, D after End Battle).
    ("campaign_battle_return", "back on the campaign map", "after a campaign battle's conflict phase (as the rung "
     "above) the campaign's tick runs again: it passes BattleCompleted on (0x10753e83, which only the campaign tick "
     "0x106c38f0 reaches), with no STOP",
     (*CAMPAIGN_WORLD, probe(0x107897FB), probe(0x110E9F04), probe(0x1018583F), probe(0x10753E83)), (STOP,), ()),
    # The Game Menu's Save opens ui\Campaign UI\load-save_game in save mode; its OK reads the name typed into the
    # panel's input_name and saves under it (port/lifted_live/probes.tsv, 111ce72d). An autosave passes no OK.
    ("manual_save", "manual save", "the campaign Game Menu's save panel is confirmed with its OK (probe 0x111ce72d), the "
     "game saves (SavingGame: probe 0x107e6da0) and a non-empty file is new or changed in a save_games folder of the "
     "run's profile, with no STOP", (probe(0x111CE72D), probe(0x107E6DA0)), (STOP,), ("wrote=save_games",)),
    # A front_end run loads no campaign unless one is chosen there: LoadingGame, WorldCreated and the first tick have
    # no hit in the front-end sessions (m_fe_sess: 107e4301=0, 106bc09b=0, 106c3a92=0). A new campaign passes
    # NewCampaignStarted (0x106bc068); a loaded save does not (t3_load).
    ("manual_load", "manual load", "a front_end run that starts with one save in its profile takes a load screen's Load "
     "button (probe 0x1125f65e), loads the save (LoadingGame: probe 0x107e4301) and the loaded world's first tick runs "
     "(FirstTickAfterWorldCreated: 0x106c3a92), with no NewCampaignStarted (0x106bc068) and no STOP",
     (probe(0x1125F65E), probe(0x107E4301), probe(0x106C3A92)), (STOP, probe(0x106BC068)),
     ("mode=front_end", "from=save_games")),
    # End Battle on the defeat panel brings up the post-battle loading screen, a PostBattleLoadingScreenPanel
    # (0x110a4e50) with both armies, the battle's duration and a Continue (m_fe_sess frame_2800); its set-up 0x110a4450
    # fills it from the battle's results (0x110a47c9) and its Continue goes through 0x110a4c90 (0x110a4ca6) to the
    # LoadingScreenDismissed event (port/lifted_live/probes.tsv). The probes report a first hit only, and the front
    # end's own events are first passed at its start (11056dba, 10eba53b), so the front end again is its Quit taken
    # after the results (0x11049c35, the frontend_quit rung's probe; the battle's concede dialog is built by 0x11211180).
    ("battle_results", "battle results", "in a front_end run, a battle started from the front end (FrontendScreenTransition: "
     "probe 0x11056dba, then the conflict phase: 0x1018583f) is over (the battle script's Complete: 0x102224d8 or "
     "0x10222516), its post-battle results screen is filled with the battle's results (0x110a47c9) and left by its "
     "Continue (0x110a4ca6), and the front end takes its Quit (0x11049c35), with no STOP",
     (probe(0x11056DBA), probe(0x1018583F), probe(0x102224D8, 0x10222516), probe(0x110A47C9), probe(0x110A4CA6),
      probe(0x11049C35)), (STOP,), ("mode=front_end",)),
)
WROTE_LINE = re.compile(r"^summary\.json: wrote (.+) \((\d+) bytes, sha256 [0-9a-f]{64}\)$")
FROM_LINE = re.compile(r"^summary\.json: started from run (\S+)'s profile, whose one file in (\S+) is (.+) \(sha256 [0-9a-f]{64}\)$")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evidence(text: str, rule: tuple[str, ...], absent: tuple[str, ...] = ()) -> list[str] | None:
    """The lines matching the rule's lines in turn, each after the one before; None when one has none, or when a line
    matches one of absent."""
    if any(re.search(pattern, text, re.M) for pattern in absent):
        return None
    found, at = [], 0
    for pattern in rule:
        hit = re.compile(pattern, re.M).search(text, at)
        if hit is None:
            return None
        start = text.rfind("\n", 0, hit.start()) + 1
        end = text.find("\n", hit.start())
        end = len(text) if end == -1 else end
        found.append(text[start:end].rstrip("\r"))
        at = end
    return found


def run_lines(run: dict | None, conditions: tuple[str, ...]) -> list[str] | None:
    """An evidence line for each run condition from the run record, or None when one does not hold."""
    found = []
    for condition in conditions:
        key, _, value = condition.partition("=")
        if key == "mode" and (run or {}).get("mode") == value:
            found.append(f"summary.json: mode {value}")
        elif key == "wrote":
            hit = next((f for f in (run or {}).get("profile_written") or []
                        if value in PureWindowsPath(f["path"]).parts[:-1] and f["bytes"] > 0), None)
            if hit is None:
                return None
            found.append(f"summary.json: wrote {hit['path']} ({hit['bytes']} bytes, sha256 {hit['sha256']})")
        elif key == "from":
            start = (run or {}).get("profile_from") or {}
            held = start.get(value) if isinstance(start.get(value), dict) else {}
            if len(held) != 1 or not start.get("run"):
                return None
            (path, digest), = held.items()
            found.append(f"summary.json: started from run {start['run']}'s profile, whose one file in {value} is {path} "
                         f"(sha256 {digest})")
        else:
            return None
    return found


def run_record(log: Path) -> tuple[Path, dict] | None:
    """The status.json or summary.json beside the log that is the record of that same log (its log_sha256)."""
    digest = sha256(log)
    for name in RUN_RECORDS:
        try:
            found = json.loads((log.parent / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if found.get("log_sha256") == digest:
            return log.parent / name, found
    return None


def run_checkout(log: Path) -> Path:
    """The checkout a log's run was made in: the folder that holds the log's generated folder, else this checkout."""
    found = next((p.parent for p in Path(log).resolve().parents if p.name.lower() == "generated"), None)
    return found if found is not None else ROOT


def checkout_relative(value, root: Path | None = None):
    """value (a string, or lists and dicts of them) with the checkout's own path cut: paths from the checkout."""
    root = root or ROOT
    if isinstance(value, str):
        return re.sub(re.escape(str(root)) + r"[\\/]?", "", value, flags=re.I)
    if isinstance(value, list):
        return [checkout_relative(v, root) for v in value]
    if isinstance(value, dict):
        return {k: checkout_relative(v, root) for k, v in value.items()}
    return value


def live_arguments(run: dict | None) -> list | None:
    """live.exe's arguments a run record names: summary.json's command without the program, or status.json's live_args."""
    if run is None:
        return None
    return run["command"][1:] if isinstance(run.get("command"), list) else run.get("live_args")


def build_of(run: dict | None, root: Path | None = None) -> dict | None:
    """The build and launch a run record names: BUILD_KEYS, and live.exe's arguments (live_arguments), paths from the
    checkout."""
    if run is None:
        return None
    out = {k: run[k] for k in BUILD_KEYS if k in run}
    args = live_arguments(run)
    if args is not None:
        out["arguments"] = args
    return checkout_relative(out, root)


def reached_by(text: str, run: dict | None, rule, absent, conditions) -> list[str] | None:
    if "--survey" in (live_arguments(run) or []) and evidence(text, REPORT) is None:
        return None  # a --survey run's log without the report: whether an import without a shim returned 0 is not known
    lines = evidence(text, tuple(rule), tuple(absent) + (NOT_EXECUTION,))
    extra = run_lines(run, tuple(conditions)) if lines is not None else None
    return None if extra is None else lines + extra


def assess(logs: list[Path]) -> dict[str, dict]:
    """Each rung the logs show: its evidence lines and the first log (in the order given) that has them."""
    out = {}
    runs = [(log, log.read_text(encoding="utf-8", errors="replace"), run_record(log)) for log in logs]
    for rung_id, _, _, rule, absent, conditions in RUNGS:
        for log, text, found in runs:
            lines = reached_by(text, found[1] if found else None, rule, absent, conditions)
            if lines is not None:
                out[rung_id] = {"status": "REACHED", "evidence": lines, "log": log, "log_sha256": sha256(log),
                                "run_record": found[0] if found else None,
                                "build": build_of(found[1] if found else None, run_checkout(log))}
                break
    return out


def keep(found: dict[str, dict], archive: Path, argv: list[str]) -> None:
    """Keeps each log the found rungs come from in the run archive, with its run record (gzipped, as <name>.gz), and
    names the archive folder in each rung."""
    kept: dict[Path, str] = {}
    for hit in found.values():
        log = hit["log"]
        if log not in kept:
            build = hit["build"] or {}
            binaries = {name: build[key] for name, key in (("live.exe", "live_exe_sha256"), ("lifted.dll", "lifted_dll_sha256"))
                        if build.get(key)}
            folder = run_archive.keep(log, archive, ROOT, f"run: {subprocess.list2cmdline(build.get('arguments') or [])}\n"
                                      f"run's source: {build.get('source_commit')}" + (" (tracked files changed)" if build.get("source_changed") else "")
                                      + f"\nrecorded by: gameplay_ladder.py {subprocess.list2cmdline(argv)}", binaries)
            if hit["run_record"] is not None and not (folder / f"{hit['run_record'].name}.gz").exists():
                with open(hit["run_record"], "rb") as f, gzip.open(folder / f"{hit['run_record'].name}.gz", "wb") as g:
                    shutil.copyfileobj(f, g)
            kept[log] = folder.name
        hit["archive"] = kept[log]


def record(found: dict[str, dict], old: dict | None) -> dict:
    """The record: every rung, REACHED (found now, or kept from the old record) or not established."""
    kept = {r["id"]: r for r in (old or {}).get("rung", []) if r.get("status") == "REACHED"}
    rungs = []
    for rung_id, name, shows, rule, absent, conditions in RUNGS:
        entry = {"id": rung_id, "name": name, "shows": shows, "rule": list(rule), "absent": list(absent), "run": list(conditions)}
        if rung_id in found:
            hit = found[rung_id]
            log, home = Path(hit["log"]), run_checkout(Path(hit["log"]))
            entry.update(status="REACHED", evidence=hit["evidence"], archive=hit.get("archive"), log_sha256=hit["log_sha256"],
                         log=log.resolve().relative_to(home).as_posix() if log.resolve().is_relative_to(home) else log.name,
                         build=hit["build"], recorded=datetime.date.today().isoformat())
        elif rung_id in kept:
            entry.update({k: v for k, v in kept[rung_id].items() if k not in entry})
        else:
            entry["status"] = "not established"
        rungs.append(entry)
    return {"tool": "scripts/lift/gameplay_ladder.py --record", "about": "what scripted sessions of the lifted x64 build have done "
            "in the game; compared with nothing (the start-up ladder is port/lifted_live/milestones.json)",
            "reached": sum(r["status"] == "REACHED" for r in rungs), "rungs": len(rungs), "rung": rungs}


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from strings(v)


def archived(folder: Path) -> tuple[str, str, dict | None]:
    """An archive folder's log: its SHA-256, its text, and the run record kept beside it (None when none was kept)."""
    data = gzip.decompress((folder / "last_run.txt.gz").read_bytes())
    run = next((json.loads(gzip.decompress((folder / f"{name}.gz").read_bytes())) for name in RUN_RECORDS
                if (folder / f"{name}.gz").is_file()), None)
    return hashlib.sha256(data).hexdigest(), data.decode("utf-8", errors="replace"), run


def check(rec: dict, archive: Path | None = None) -> tuple[list[str], list[str]]:
    """(problems, notes) of a record: see the module text. archive: the run archive's folder (None: not read)."""
    problems, notes = [], []
    rules = {rung_id: (list(rule), list(absent), list(conditions)) for rung_id, _, _, rule, absent, conditions in RUNGS}
    ids = [r.get("id") for r in rec.get("rung", [])]
    if ids != [r[0] for r in RUNGS]:
        problems.append(f"the rungs are {ids}, not {[r[0] for r in RUNGS]}")
    for r in rec.get("rung", []):
        rid = r.get("id")
        if (r.get("rule"), r.get("absent"), r.get("run")) != rules.get(rid):
            problems.append(f"{rid}: its rule is not the module's")
            continue
        if r.get("status") != "REACHED":
            continue
        rule, absent, conditions = rules[rid]
        lines = r.get("evidence") or []
        n = len(lines) - len(conditions)
        if n < 0 or evidence("\n".join(lines[:n]), tuple(rule)) != lines[:n] or not all(
                ok_condition(c, line) for c, line in zip(conditions, lines[n:])):
            problems.append(f"{rid}: its evidence lines do not satisfy its rule")
            continue
        build = r.get("build") or {}
        missing = [k for k in ("archive", "log_sha256") if not r.get(k)] + [
            k for k in ("live_exe_sha256", "lifted_dll_sha256", "source_commit") if not build.get(k)] + (
            [] if isinstance(build.get("source_changed"), bool) else ["source_changed"])
        if missing:
            problems.append(f"{rid}: it names no {', '.join(missing)}")
        elif archive is not None:
            folder = archive / r["archive"]
            if not (folder / "last_run.txt.gz").is_file():
                notes.append(f"{rid}: its log's archive folder {r['archive']} is not in {archive} on this machine; not read again")
            else:
                digest, text, run = archived(folder)
                if digest != r["log_sha256"]:
                    problems.append(f"{rid}: the log in {folder} is not the one recorded (sha256 {digest})")
                elif reached_by(text, run, rule, absent, conditions) != lines:
                    problems.append(f"{rid}: the log in {folder} does not reach it with the recorded evidence")
    if rec.get("reached") != sum(r.get("status") == "REACHED" for r in rec.get("rung", [])) or rec.get("rungs") != len(RUNGS):
        problems.append("the counts are not the rungs'")
    paths = sorted({s for s in strings(rec) if ABSOLUTE.search(s)})
    if paths:
        problems.append(f"it holds absolute paths: {paths[0]!r}" + (f" and {len(paths) - 1} more" if len(paths) > 1 else ""))
    return problems, notes


def ok_condition(condition: str, line: str) -> bool:
    """Whether an evidence line is the one run_lines gives for the condition."""
    key, _, value = condition.partition("=")
    if key == "mode":
        return line == f"summary.json: mode {value}"
    if key == "from":
        hit = FROM_LINE.match(line)
        return hit is not None and hit.group(2) == value
    hit = WROTE_LINE.match(line)
    return key == "wrote" and hit is not None and value in PureWindowsPath(hit.group(1)).parts[:-1] and int(hit.group(2)) > 0


def row(rec: dict) -> str:
    """The README status table's row for a record (module text)."""
    rungs = rec["rung"]
    reached = [r for r in rungs if r.get("status") == "REACHED"]
    modes: dict[str, list[str]] = {}
    for r in reached:
        mode = (r.get("build") or {}).get("mode")
        modes.setdefault(f"`{mode}`" if mode else "mode not recorded", []).append(r["name"])
    logs = len({r.get("archive") for r in reached})
    by_mode = "; ".join(mode + ": " + ", ".join(names) for mode, names in modes.items())
    rest = [r["name"] for r in rungs if r.get("status") != "REACHED"]
    return (
        f"| Live gameplay record | {len(reached)} / {len(rungs)} rungs | "
        "What scripted sessions of the lifted x64 build have done in the game, rung by rung: a record of its own beside "
        "the start-up ladder above, compared with nothing. A rung counts when a run log kept in the run archive satisfies "
        "its rule and the run record beside the log names the build and its source commit. "
        + (f"Reached, by the start-up mode of the run that shows it: {by_mode} ({logs} run log{'' if logs == 1 else 's'}). "
           if reached else "Reached: none. ")
        + f"Not established: {', '.join(rest) if rest else 'none'}. "
        "See `port/lifted_live/gameplay_ladder.json` and `scripts/lift/gameplay_ladder.py`. |"
    )


def with_row(text: str, rec: dict) -> str | None:
    """README text with the record's row in place of the old one, or under the start-up ladder's row when it has none;
    None when it has neither."""
    new = row(rec)
    if ROW.search(text):
        return ROW.sub(lambda _: new, text, count=1)
    under = AFTER.search(text)
    return None if under is None else text[:under.end()] + "\n" + new + text[under.end():]


def readme_problem(rec: dict, text: str) -> str | None:
    """Why the README text's row is not the record's (None when it is)."""
    found = ROW.search(text)
    if found is None:
        return "README.md has no 'Live gameplay record' row (python scripts/lift/gameplay_ladder.py --readme writes it)"
    if found.group(0) != row(rec):
        return ("README.md: the 'Live gameplay record' row is not the one port/lifted_live/gameplay_ladder.json gives "
                "(python scripts/lift/gameplay_ladder.py --readme writes it)")
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("logs", nargs="*", type=Path)
    ap.add_argument("--record", action="store_true", help=f"write {RECORD.relative_to(ROOT)}")
    ap.add_argument("--check", action="store_true",
                    help="check the committed record against the rules, and the README row against the record")
    ap.add_argument("--readme", action="store_true", help="write the README row from the committed record")
    ap.add_argument("--archive", type=Path, default=run_archive.DEFAULT_ROOT,
                    help="the run archive: where --record keeps the logs and --check reads them again (default: %(default)s)")
    ap.add_argument("--only", action="append", choices=[r[0] for r in RUNGS], metavar="RUNG",
                    help="--record only this rung from the logs (repeatable); the others stay as the record has them")
    args = ap.parse_args(argv)
    if args.check:
        rec = json.loads(RECORD.read_text(encoding="utf-8"))
        problems, notes = check(rec, args.archive)
        said = readme_problem(rec, README.read_text(encoding="utf-8"))
        problems += [said] if said else []
        for line in [f"gameplay_ladder: {p}" for p in problems] + [f"gameplay_ladder: note: {n}" for n in notes]:
            print(line)
        return 1 if problems else 0
    if args.readme:
        text = README.read_text(encoding="utf-8")
        new = with_row(text, json.loads(RECORD.read_text(encoding="utf-8")))
        if new is None:
            print("README.md has no 'Live gameplay record' row and no 'Live x64 run milestones' row to put it under")
            return 1
        README.write_text(new, encoding="utf-8", newline="\n")
        print("README.md row " + ("updated" if new != text else "already current"))
        return 0
    if not args.logs:
        ap.error("give run logs, --check or --readme")
    found = assess(args.logs)
    for rung_id, name, *_ in RUNGS:
        hit = found.get(rung_id)
        unknown = "" if not hit or hit["run_record"] else " (no run record beside it: how it ran is not known)"
        print(f"{name}: " + (f"REACHED in {hit['log']}{unknown}" if hit else "not established"))
        for line in (hit or {}).get("evidence", []):
            print(f"    {line}")
    if args.record:
        found = {k: v for k, v in found.items() if not args.only or k in args.only}
        unbuilt = sorted({str(h["log"]) for h in found.values() if not (h["build"] or {}).get("source_commit")})
        if unbuilt:
            print(f"not written: no run record beside {', '.join(unbuilt)} names the build and its source commit")
            return 1
        text = README.read_text(encoding="utf-8")
        if not (ROW.search(text) or AFTER.search(text)):
            print("not written: README.md has no 'Live gameplay record' row and no 'Live x64 run milestones' row to put it under")
            return 1
        old = json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.is_file() else None
        keep(found, args.archive, sys.argv[1:] if argv is None else list(argv))
        rec = record(found, old)
        problems, _ = check(rec, args.archive)
        if problems:
            print("not written: " + "; ".join(problems))
            return 1
        RECORD.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        README.write_text(with_row(text, rec), encoding="utf-8", newline="\n")
        print(f"written {RECORD} and its README.md row: {rec['reached']} of {rec['rungs']} rungs reached; logs kept in "
              f"{args.archive}: " + ", ".join(sorted({h['archive'] for h in found.values()})))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
