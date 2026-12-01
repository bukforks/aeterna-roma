"""The live x64 run's milestone ladder: how far into the game the lifted process gets, and how much of that
is compared with the original.

    python scripts/lift/milestones.py [--root <checkout>] [--records <dir>]   rewrite the ladder from <checkout>'s last run
    python scripts/lift/milestones.py --check                                 the README row is the one the ladder gives

A rewrite that would lose a rung the committed ladder has reached or compared writes nothing and exits 1, naming the
rungs ("would lose: ...") and the log; --allow-loss writes it anyway. A rewrite keeps the log it was made from outside
the checkout (scripts/lift/run_archive.py: %LOCALAPPDATA%\\aeterna\\runs, or --archive DIR) and puts the log's sha256,
the archive folder's name, the binaries' sha256 and, when generated/lifted/live/status.json is the record of that same
log, the command that made the run and the run's conditions (RUN_CONDITIONS: live.exe's arguments, among them the
scripted input; the client area; live.exe's compatibility layer; the checkout's commit and whether tracked files other
than the records differed from it) into the ladder's "run" block. LADDER_RUN_ARGS are the arguments of the run gate.py
records the ladder from.

A rung is REACHED when the last run of live.exe (build_live.py --run: generated/lifted/live/last_run.txt) shows
what the rung's rule below names: a line the runner prints, a line the game prints, or a count in the runner's
"imports called" list. A rung is COMPARED when it is reached and a check of the lifted run against the original
32-bit game passes there. The axis counts compared rungs: a rung the run merely gets to is not held.

DLL init is checked by compare_orig.py's record of start-up. The three Direct3D rungs (adapter enumeration, device,
first Present) are checked by two records of DXGI calls and Direct3D 11 resources watched from outside, in the form
scripts/lift/watch_d3d.py writes: original.txt of the original game and lifted.txt of the lifted run, in the folder
--records names, by default generated/lifted/d3d_watch/ of the checkout when it holds a record of the original game,
else the canonical records folder X:\\Sandbox\\aeterna-k\\records (default_records). Each rung takes the lines of both records
up to its marker line and compare_d3d.py compares them thread by thread. Without both records, without the marker in
both, or (adapter enumeration) without an adapter before the device in both, the rung is not compared and says why.
The VFS, window and menu rungs are checked by scripts/lift/compare_rungs.py, on records in the same folder: the game's
mods.log.txt (<role>_mods.log.txt, copied by watch_rungs.py vfs-log) and the first opens of the data folder's .pack
files (<role>_files.txt of watch_game.py's monitor), the program's windows as first
seen (<role>_windows.txt of watch_rungs.py) and the game's log through its first-frame banner (original_log.txt of
watch_rungs.py, against the lifted run's own log). entry_point is checked from inside by compare_orig.py --entry's
record of both runs to the call of the game's main function (port/lifted_live/verify_entry.json).

The adapter enumeration and device rungs also need the game's own gfx.log.txt (<role>_gfx.log.txt, copied by
watch_rungs.py vfs-log) to be the same on both sides: the adapter the game found and the settings it chose
(compare_rungs.gfx_check). Every watched record is compared only when its provenance says it is of the pinned 2023
build (the original's) or of <checkout>/generated/lifted/live's live.exe and lifted.dll (the lifted run's):
scripts/lift/provenance.py.

The ladder is port/lifted_live/milestones.json and one row of the README status table. It is an axis of its
own: nothing it says moves another row. scripts/test_live_milestones.py holds the row to the file.

Rules are only written for what a run is known to show. The battle rung counts when the battle's conflict phase
starts (the user's choice of 2026-11-28; the start of deployment was the other candidate): the run log shows the
runner's line for the probe at 0x1018583f (scripts/lift/live_probes.py; every build has the probes of
port/lifted_live/probes.tsv). What the code there is, from the image (empire.retail.dll, TimeDateStamp 0x6480e696):

  - 0x10185780 (ecx = this) reads the dword at [[[this]+0x68]+0xc0]+0x14. While the byte at this+0x66 is 0 and that
    dword is 0, 3 or 5, it builds an event on its stack with the vtable 0x1174da24, passes it to 0x1016d9f0 (the call
    at 0x101857d0) and sets the byte to 1. While the byte at this+0x67 is 0 and the dword is 6, 7, 8, 9 or 10, it does
    the same with the vtable 0x1174dae8 (the call at 0x1018583f) and sets this+0x67 to 1. So each call runs once per
    object.
  - Slot 2 of 0x1174dae8 is 0x10185710 (mov eax, 0x11746d4c; ret): the string "BattleConflictPhaseCommenced". The
    static initializer 0x1000bdd0 (an entry of the table 0x1172fa04..0x1173942c that the CRT start-up hands to
    0x116a23ed at 0x11683f8c, which calls each entry) passes that string, "Fired once at the start of conflict"
    (0x11746d98) and "BATTLE_CONFLICT_PHASE_COMMENCED" (0x11746dbc) to 0x10c987f0.
  - Slot 2 of 0x1174da24 is 0x10185720: "BattleDeploymentPhaseCommenced" (0x11746ccc). The initializer 0x1000be00
    (the entry before 0x1000bdd0) passes it, "Fired once at the start of deployment" and
    "BATTLE_DEPLOYMENT_PHASE_COMMENCED" to 0x10c987f0. The probe at 0x101857d0 shows a battle in deployment, which
    does not count. The checksum lines the game prints while a battle is loading ("- BMD checksum ---", text at
    0x117e4754) do not count either.

The battle rung is checked by the engine's own per-tick sync logs of one replay played by both sides
(port/lifted_live/verify_battle.json, written by `battle_ticks.py compare <original ticks> <lifted ticks> --record`):
it passes when the original's logs are of the pinned 2023 build (scripts/lift/run_original.py writes their
provenance) and the lifted run's of this checkout's live.exe and lifted.dll (battle_ticks.py run writes theirs), both
were given the same replay, switches, packs and preferences, every tick 0 to DUMP_TICKLOGS-1 is logged on both sides
and identical, tick 0 included, MANAGER::set_battle_phase takes a conflict value (6-A) at the same tick on both, and
neither side has the engine's replay_desync.txt. A record of one side, or of two lifted runs, is not a comparison.
The battle compared is the replay's, not the prologue battle whose conflict phase the rung's rule names: the
comparison sentence names it.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import battle_ticks
import compare_d3d
import compare_rungs
import live_probes
import provenance
import run_archive
import run_original

ROOT = Path(__file__).resolve().parents[2]
BATTLE_CONFLICT = 0x1018583F  # the battle rung's probe (module text); port/lifted_live/probes.tsv lists it
BATTLE_RECORD = Path("port") / "lifted_live" / "verify_battle.json"  # battle_ticks.py compare --record's result (module text)
# The live.exe arguments of the run the ladder is recorded from (gate.py's run step: build_live.py --run -- <these>).
# The input (live_input.c) clicks the front end's Start Prologue button 250 frames after the game logs its first frame,
# the click that started the prologue in the battle run of commit 0beb4cd, given in a 3840x2160 client area (live_input.c's
# usage example). The battle's loading screen then waits on "Press any key to continue", in a bar at the same place
# (a run of 2026-11-30 that clicked only once reached the deployment probe 0x101857d0 and stayed on that screen until
# its limit); it is clicked every 50 frames from frame 300 after the first frame's line, while the loading lasts a
# number of frames that varies (in a run of these arguments the click of frame 400 came between the deployment and
# the conflict probe). 0beb4cd's run had both probes 1.3 s apart before its next scripted click (frame 450)
# and no such wait (why is not known: TODO). Its client area was
# 3840x2160 (its live.exe path had the HIGHDPIAWARE compatibility layer). A path without a layer got the DPI-scaled
# 2560x1440 one until live.exe declared itself DPI-aware at its start (live_main.c display_start); a run to the menu
# from such a path since (2026-12-01) had 3840x2160, but no battle run has been made from one. The ladder's "run" block records the
# client area, the layer and the arguments of the run it was written from. The run ends 10 s after the battle probe is
# first executed (--stop-after), at the latest after 900 s; --max-insns 0 lifts the default budget of 200e9
# instructions per guest thread.
LADDER_CLICK = "click:1920,2118@3840x2160"
LADDER_RUN_ARGS = ("--max-insns", "0", "--max-seconds", "900", "--stop-after", f"{BATTLE_CONFLICT:08x}+10",
                   "--input", ";".join(["on:TIME TO FIRST FRAME", f"250:{LADDER_CLICK}",
                                        *(f"{frame}:{LADDER_CLICK}" for frame in range(300, 1501, 50))]))
# What the ladder's "run" block takes from build_live.py's status of the run (generated/lifted/live/status.json), when
# that status is the record of the log the ladder is written from: the conditions the run had.
RUN_CONDITIONS = ("live_args", "client_area", "compat_layer", "source_commit", "source_changed")
LADDER = ROOT / "port" / "lifted_live" / "milestones.json"
README = ROOT / "README.md"
ROW = re.compile(r"(?m)^\| Live x64 run milestones \|.*$")
AFTER = re.compile(r"(?m)^\| Lifted C differential tests \|.*$")  # the row goes under the lifted tier's own

# The two watched records the Direct3D rungs are compared by (<records>/<name>.txt), and what records them.
RECORDS = ROOT / "generated" / "lifted" / "d3d_watch"
# The records folder outside the repository that every checkout reads (run_original.py's STATE): the original game's
# records are kept there, so a lane or the integration checkout finds them without a copy (default_records).
CANONICAL_RECORDS = run_original.STATE
WATCHED = (("original", "the original game"), ("lifted", "the lifted run"))
WATCH = "python scripts/lift/watch_game.py"

# A Direct3D rung's part of a watched record: the lines of the file before (False) or through (True) the first line
# whose call begins with the marker, as scripts/lift/watch_d3d.py writes it. The parts are nested, as the rungs are.
BEFORE_DEVICE, THROUGH_DEVICE = ("create Device(", False), ("create Device(", True)
THROUGH_PRESENT = ("IDXGISwapChain::Present(", True)
ADAPTER = "create Adapter("  # what the part before the device must hold in both records to stand for the enumeration


def line(pattern: str):
    """A line of the run log."""
    def rule(log: str, calls: dict[str, int]) -> str | None:
        found = re.search(pattern, log, re.M)
        return found.group(0).strip()[:160] if found else None
    return rule


def called(*names: str, prefix: str = ""):
    """Imports or COM slots (interface#slot) the guest called, by the runner's count."""
    def rule(log: str, calls: dict[str, int]) -> str | None:
        hits = {n: c for n, c in calls.items() if c and (n in names or (prefix and n.startswith(prefix)))}
        return ", ".join(f"{n} called {c:,} times" for n, c in sorted(hits.items())[:4]) or None
    return rule


# (id, title, what reaching it means, rule, comparison check)
RUNGS = (
    ("dll_init", "DLL init", "the lifted DLL entry returns 1 for DLL_PROCESS_ATTACH: CRT start-up and the static initializers ran",
     line(r"^REACHED: DLL entry returned 1 for DLL_PROCESS_ATTACH.*$"), "start-up"),
    ("entry_point", "entry_point", "the runner, standing in for Rome2.exe, calls the DLL's entry_point export (0x100edd70)",
     line(r"^launcher: blocks .*$"), "entry_point"),
    ("vfs", "VFS", "the game logs \"Finished VFS load_release\" (its own wording)",
     line(r"^guest: PRE_DB_APP_INIT: Done Finished VFS load_release.*$"), "vfs"),
    ("adapters", "adapter enumeration", "the game enumerates display adapters through DXGI",
     called("IDXGIFactory#7", "IDXGIFactory1#12"), BEFORE_DEVICE),
    ("device", "device", "the game calls methods of a Direct3D 11 device",
     called(prefix="ID3D11Device#"), THROUGH_DEVICE),
    ("window", "window", "the game creates its window",
     called("CreateWindowExA", "CreateWindowExW"), "window"),
    ("present", "first Present", "the game presents a frame (IDXGISwapChain::Present, slot 8)",
     called("IDXGISwapChain#8"), THROUGH_PRESENT),
    # The game's banner, printed once, when a pass of its main loop first runs to the end (0x100ec9e2 in the loop's function 0x100ec5c0,
    # behind a flag byte cleared there; the text begins with newlines, so "guest: " stays on the line above). That pass has opened the
    # start-up state (0x100d81c0) and returned with it on the state stack. The banner itself is blind to which state that is: it is the
    # front end (built by 0x10eb2740, named L"Front end") because the start-up mode is L"front_end" unless a game_startup_mode command
    # changes it (default set at 0x100e3202), and the runner passes no command line. It does not show the menu drawn: a saved frame does.
    ("menu", "menu", "the front end is up", line(r"^\*\*\*  TIME TO FIRST FRAME: \d+seconds$"), "menu"),
    # The game's "- BMD checksum ---" lines (text at 0x117e4754) are not the rule: the runs that print them have clicked the menu's
    # Start Prologue and the last frame they save is a loading screen. That is a battle being loaded, not one running. The rule is
    # the conflict phase's event (see the module text).
    ("battle", "battle", "the battle's conflict phase starts: 0x10185780 passes the game's BattleConflictPhaseCommenced event on (the call at 0x1018583f)",
     line(rf"^{re.escape(live_probes.reached_line(BATTLE_CONFLICT))}.*$"), "battle"),
)


def startup_check(root: Path, path: Path | None = None) -> tuple[bool, str]:
    """Rung 1's comparison: compare_orig.py's record of the lifted start-up against the original DLL's, the committed
    one (compare_orig.py --record) unless path names another: gate.py reads the result compare_orig.py has just written
    to generated/lifted/live/."""
    path = path or root / "port" / "lifted_live" / "verify_init.json"
    if not path.exists():
        return False, "compare_orig.py has not been run"
    v = json.loads(path.read_text(encoding="utf-8"))
    calls, entry, memory = v["calls"], v["entry_result"], v["memory"]
    passed = bool(calls["identical"]) and entry["original"] == entry["lifted"]
    return passed, (f"compare_orig.py: {calls['lifted_calls']:,} import calls against the original's {calls['original_calls']:,}, "
                    f"{'identical' if calls['identical'] else 'different'}; DLL entry result {entry['lifted']} against {entry['original']}; "
                    f"{memory['different']:,} of {memory['dwords']:,} dwords of the writable sections differ unexplained")


def entry_check(root: Path, path: Path | None = None) -> tuple[bool, str]:
    """entry_point's comparison: compare_orig.py --entry's record of both runs from the DLL entry to its stop address,
    the committed one (compare_orig.py --record --entry) unless path names another: gate.py reads the result
    compare_orig.py --entry has just written to generated/lifted/live/."""
    path = path or root / "port" / "lifted_live" / "verify_entry.json"
    if not path.exists():
        return False, "not compared: no result of compare_orig.py --entry (port/lifted_live/verify_entry.json)"
    v = json.loads(path.read_text(encoding="utf-8"))
    calls, stop, memory, heap, files = v["calls"], v["stop"], v["memory"], v["engine_heap"], v["profile_files"]
    reached = all(stop["reached"].values()) and stop["called_from"]["original"] == stop["called_from"]["lifted"]
    passed = reached and bool(calls["identical"]) and memory["different"] == 0 and heap["different"] == 0 and bool(files["same"])
    return passed, (f"compare_orig.py --entry, to 0x{stop['address']} "
                    + (f"(called from 0x{stop['called_from']['lifted']}) on both sides" if reached else
                       f"(original: {stop['called_from']['original'] or 'not reached'}, lifted: {stop['called_from']['lifted'] or 'not reached'})")
                    + f": {calls['lifted_calls']:,} import calls against the original's {calls['original_calls']:,}, "
                    f"{'identical' if calls['identical'] else 'different'}; {memory['different']:,} of {memory['dwords']:,} dwords of the "
                    f"writable sections and {heap['different']:,} of {heap['dwords']:,} of the VirtualAlloc regions differ unexplained; "
                    f"files written to the profile folder {'the same' if files['same'] else 'different'}")


def battle_check(root: Path, live: Path | None = None) -> tuple[bool, str]:
    """The battle rung's comparison: one replay's per-tick sync logs, the pinned original's against the lifted build's
    (module text). live: the build the lifted logs must be of (None: any lifted build)."""
    path = root / BATTLE_RECORD
    if not path.exists():
        return False, ("not compared: no record of one replay played by both the original game and the lifted build "
                       f"({BATTLE_RECORD.as_posix()}: python scripts/lift/battle_ticks.py compare <original ticks> <lifted ticks> --record)")
    v = json.loads(path.read_text(encoding="utf-8"))
    original, lifted = v["sides"]["original"], v["sides"]["lifted"]
    refused = (battle_ticks.side_refusal(original.get("provenance"), "original", None)
               or battle_ticks.side_refusal(lifted.get("provenance"), "lifted", live)
               or next((s["unvouched"] for s in (original, lifted) if s.get("unvouched")), None))
    if refused:
        return False, refused
    c = v["conditions"]
    if not c["same"]:
        return False, ("not compared: the two runs' conditions differ, so the comparison is void: " + "; ".join(c["different"]) if c["different"] else
                       "not compared: the two runs' conditions are not all recorded: " + "; ".join(c["not_recorded"]))
    sha = (v.get("replay") or {}).get("sha256") or ""
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        return False, f"not compared: the runs played no replay ({sha or 'none recorded'}), so their ticks need not be the same"
    t = v["ticks"]
    dump = next((int(s.split()[1]) for s in original["conditions"]["switches"] if re.fullmatch(r"DUMP_TICKLOGS \d+", s)), None)
    text = (f"battle_ticks.py compare of {v['replay'].get('known_as') or 'a replay'}, SHA-256 {sha[:16]}...: {t['both']:,} ticks logged on both "
            f"sides (original {t['a']:,}, lifted {t['b']:,}), {t['identical']:,} identical ({t['entries']:,} entries), tick 0 {t['tick0']}")
    problems = []
    if not dump:
        problems.append("no DUMP_TICKLOGS among the switches")
    elif any((s["ticks"], s["first"], s["last"]) != (dump, 0, dump - 1) for s in (original, lifted)):
        problems.append(f"not every tick 0-{dump - 1} (DUMP_TICKLOGS {dump}) logged on both sides")
    d = t.get("first_difference")
    if d:
        problems.append(f"FIRST DIFFERING TICK {d['tick']}" + (f", entry {d['entry']}: original {d['a_entry'] or '(no more entries)'} | lifted "
                                                              f"{d['b_entry'] or '(no more entries)'}" if d.get("entry") is not None else ""))
    desync = [role for role, s in (("original", original), ("lifted", lifted)) if s["desync"]]
    if desync:
        problems.append(f"the engine reported a replay desync ({battle_ticks.DESYNC}) on the {' and the '.join(desync)} side")
    conflict = t.get("conflict")
    if not conflict or not conflict.get("identical_through"):
        problems.append("no conflict phase (MANAGER::set_battle_phase 6-A) at the same tick on both sides with every tick through it identical")
    if problems:
        return False, text + "; " + "; ".join(problems)
    return True, text + f"; the conflict phase (MANAGER::set_battle_phase {conflict['value']}) at tick {conflict['tick']} on both; no replay desync"


def part(lines: list[str], marker: str, through: bool) -> list[str] | None:
    """The lines of a record before, or through, the first whose call begins with the marker; None without one."""
    for i, text in enumerate(lines):
        if text.partition(" ")[2].startswith(marker):
            return lines[:i + 1 if through else i]
    return None


def d3d_check(records: Path, marker: str, through: bool, live: Path | None = None) -> tuple[bool, str]:
    """A Direct3D rung's comparison: its part of the lifted run's watched record against the same part of the original's.
    The part is cut in the order of the file and compared thread by thread, so a line another thread writes before the
    marker in one run and after it in the other counts as a difference. live: the build the lifted record must be of
    (provenance.py); None does not check the lifted side's."""
    paths = [(records / f"{name}.txt", f"{who} ({name}.txt)") for name, who in WATCHED]
    missing = [whose for path, whose in paths if not path.is_file()]
    if missing:
        return False, f"not compared: no watched record of {' or of '.join(missing)}; to record one: {WATCH}"
    refused = provenance.refusal(records, "d3d", live)
    if refused:
        return False, refused
    parts = [part(path.read_text(encoding="utf-8", errors="replace").splitlines(), marker, through) for path, _ in paths]
    unmarked = [whose for (_, whose), lines in zip(paths, parts) if lines is None]
    if unmarked:
        return False, f"not compared: no \"{marker}\" line in the watched record of {' or of '.join(unmarked)}"
    original, lifted = parts
    if not through:  # the part before the device is the adapter enumeration only if it shows an adapter: a trace begun late does not
        blind = [whose for (_, whose), lines in zip(paths, parts) if not any(t.partition(" ")[2].startswith(ADAPTER) for t in lines)]
        if blind:
            return False, f"not compared: no \"{ADAPTER}\" line before the first \"{marker}\" line in the watched record of {' or of '.join(blind)}"
    text = (f"compare_d3d.py on the watched records {'through' if through else 'before'} the first \"{marker}\" line: "
            f"{len(lifted):,} lines of the lifted run against the original's {len(original):,}, ")
    different = compare_d3d.differences(compare_d3d.by_thread(original), compare_d3d.by_thread(lifted))
    note = provenance.layer_note(records, "d3d")
    if not different:
        return True, text + "every thread's the same" + note
    thread, at, x, y = different[0]
    call = lambda calls: calls[at] if at < len(calls) else "(no more calls)"  # noqa: E731
    return False, text + (f"threads that differ: {len(different)}; thread {thread} is the same for {at:,} calls, "
                          f"then original: {call(x)} | lifted: {call(y)}") + note


def default_records(root: Path = ROOT) -> Path:
    """The folder of watched records a ladder of <root> is compared by when none is named: <root>'s
    generated/lifted/d3d_watch when it holds a record of the original game (an original_* record of provenance.RECORD),
    else CANONICAL_RECORDS."""
    here = root / "generated" / "lifted" / "d3d_watch"
    if any((here / name.format(role="original")).is_file() for name in provenance.RECORD.values()):
        return here
    return CANONICAL_RECORDS


def build(root: Path, records: Path | None = None, startup: Path | None = None, entry: Path | None = None) -> dict:
    """The ladder <root>'s last run gives; records: the watched records' folder (default_records(root) when None);
    startup, entry: the start-up and entry_point comparisons to read (startup_check, entry_check)."""
    records = default_records(root) if records is None else records
    live = root / "generated" / "lifted" / "live"  # the build the lifted records must be of
    log_path = live / "last_run.txt"
    log = log_path.read_text(encoding="utf-8", errors="replace")
    calls: dict[str, int] = {}
    for listing in re.findall(r"^imports called: (.*)$", log, re.M):
        for name, count in re.findall(r"(\S+)=(\d+)", listing):
            calls[name] = calls.get(name, 0) + int(count)
    stop = re.search(r"^STOP: (.*)$", log, re.M)
    insns = re.search(r"^instructions executed:\s+(\d+)", log, re.M)
    rungs, held = [], True
    for key, title, meaning, rule, check in RUNGS:
        evidence = rule(log, calls) if rule else None
        reached = held and evidence is not None  # a ladder: nothing counts above the first rung not reached
        held = reached
        passed, comparison = False, "none yet"
        if check == "start-up":
            passed, comparison = startup_check(root, startup)
        elif check == "entry_point":
            passed, comparison = entry_check(root, entry)
        elif check == "battle":
            passed, comparison = battle_check(root, live)
        elif check in compare_rungs.CHECKS:
            passed, comparison = compare_rungs.CHECKS[check](records, log, live)
        elif check:
            passed, comparison = d3d_check(records, *check, live)
            if passed and check in (BEFORE_DEVICE, THROUGH_DEVICE):  # the game's own account of the adapter it found
                passed, said = compare_rungs.gfx_check(records, log, live)
                comparison += f"; {said}"
        if passed and not reached:
            comparison += "; not counted: the last run does not reach this rung"
        rungs.append({"id": key, "title": title, "means": meaning,
                      "rule": "none yet: what in a run shows this is not identified" if rule is None else "see scripts/lift/milestones.py",
                      "reached": reached, "evidence": evidence, "compared": passed and reached, "comparison": comparison})
    return {"run": {"instructions_executed": int(insns.group(1)) if insns else None, "stopped_at": stop.group(1) if stop else None},
            "rungs": rungs}


VERIFY_RUNGS = ROOT / "port" / "lifted_live" / "verify_rungs.json"  # the evidence of the rungs compared by watched records
# The records each such rung's check reads (compare_rungs.py, d3d_check), by kind (provenance.RECORD); "run log" is the lifted
# run's own log, which the menu check reads in place of a watched record of the lifted side.
RUNG_RECORDS = {"vfs": ("mods.log", "files"), "adapters": ("d3d", "gfx.log"), "device": ("d3d", "gfx.log"), "window": ("windows",),
                "present": ("d3d",), "menu": ("log", "run log")}
CONDITION_RECORDS = {"gfx": ("gfx.log",)}


def side_build(records: Path, role: str, kinds) -> dict | None:
    """The build a side's records are of, as the first of their provenances that names a process says it
    (verify_rungs.schema.json, build); None when none does."""
    for kind in kinds:
        found = provenance.read(records, role, kind) if kind in provenance.SIDECARS else None
        for p in (found or {}).get("processes") or []:
            image, dll = p.get("image") or {}, p.get("dll") or {}
            if image.get("sha256") and dll.get("sha256"):
                return {"image": image.get("path", ""), "sha256": image["sha256"], "timestamp": image.get("timestamp"),
                        "dll_sha256": dll["sha256"], "dll_timestamp": dll.get("timestamp"), "layer": p.get("layer") or ""}
    return None


def verify_rungs(ladder: dict, records: Path, root: Path) -> dict:
    """port/lifted_live/verify_rungs.json (its schema beside it): each rung checked by watched records with the ladder's
    result and sentence for it, the SHA-256 of the records it read, and the builds they are of."""
    import datetime
    import hashlib

    log = root / "generated" / "lifted" / "live" / "last_run.txt"

    def files(kinds) -> dict[str, str]:
        out = {}
        for kind in kinds:
            paths = [log] if kind == "run log" else [records / provenance.RECORD[kind].format(role=role) for role in ("original", "lifted")
                                                      if not (kind == "log" and role == "lifted")]
            out.update({p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.is_file()})
        return out

    watched = [kind for row in RUNG_RECORDS.values() for kind in row if kind != "run log"]
    rungs = {r["id"]: r for r in ladder["rungs"]}
    conditions = {key: compare_rungs.CONDITIONS[key](records, "", root / "generated" / "lifted" / "live") for key in CONDITION_RECORDS}
    return {"written": datetime.datetime.now().isoformat(timespec="seconds"), "records": str(records),
            "original": side_build(records, "original", watched), "lifted": side_build(records, "lifted", watched),
            "rungs": {key: {"compared": rungs[key]["compared"], "comparison": rungs[key]["comparison"], "records": files(kinds)}
                      for key, kinds in RUNG_RECORDS.items() if key in rungs},
            "conditions": {key: {"compared": ok, "comparison": said, "records": files(CONDITION_RECORDS[key])}
                           for key, (ok, said) in conditions.items()}}


def missing_evidence(ladder: dict, evidence: dict | None) -> list[str]:
    """The rungs the ladder has compared by watched records for which verify_rungs.json (evidence; None when there is
    none) has no compared entry naming the records of both sides."""
    entries = (evidence or {}).get("rungs") or {}
    out = []
    for r in ladder["rungs"]:
        if r["compared"] and r["id"] in RUNG_RECORDS:
            entry = entries.get(r["id"]) or {}
            names = set(entry.get("records") or {})
            if not (entry.get("compared") and any(n.startswith("original") for n in names)
                    and any(n.startswith("lifted") or n == "last_run.txt" for n in names)):
                out.append(r["id"])
    return out


def lost_and_gained(before: dict, after: dict) -> tuple[list[str], list[str]]:
    """The rungs of before that after no longer reaches or compares ('<title> (reached before)' or '(compared
    before)'), and the titles of the rungs after reaches that before did not."""
    old = {r["id"]: r for r in before["rungs"]}
    new = {r["id"]: r for r in after["rungs"]}
    none = {"reached": False, "compared": False}
    lost = [f"{b['title']} ({'compared' if b['compared'] and not a['compared'] else 'reached'} before)"
            for b in before["rungs"] for a in [new.get(b["id"], none)]
            if (b["reached"] and not a["reached"]) or (b["compared"] and not a["compared"])]
    gained = [a["title"] for a in after["rungs"] if a["reached"] and not old.get(a["id"], none)["reached"]]
    return lost, gained


def keep_run(root: Path, archive: Path, ladder: dict, argv: list[str]) -> Path:
    """Keeps the log the ladder was built from (run_archive.py) and names it, with the binaries, in ladder['run'].
    argv: this script's arguments, for the archive's command.txt."""
    live = root / "generated" / "lifted" / "live"
    log = live / "last_run.txt"
    log_sha256 = run_archive.sha256(log)
    try:  # build_live.py's record of its last run, when it is the run of this log
        status = json.loads((live / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = {}
    if status.get("log_sha256") != log_sha256:
        status = {}
    binaries = {name: status.get(key) or run_archive.sha256(live / name)
                for name, key in (("live.exe", "live_exe_sha256"), ("lifted.dll", "lifted_dll_sha256")) if status.get(key) or (live / name).exists()}
    run_command = (f"run: {status['command']}\nbinaries: as the run used them (generated/lifted/live/status.json)" if status else
                   "run: not known (generated/lifted/live/status.json is not the record of this log)\nbinaries: those in the checkout when the ladder was written")
    folder = run_archive.keep(log, archive, root, f"{run_command}\nladder written by: milestones.py {subprocess.list2cmdline(argv)}", binaries)
    ladder["run"].update({"log_sha256": log_sha256, "archive": folder.name, "command": status.get("command"),
                          **{f"{name.replace('.', '_')}_sha256": digest for name, digest in binaries.items()},
                          **{key: status.get(key) for key in RUN_CONDITIONS}})
    return folder


def row(ladder: dict) -> str:
    rungs = ladder["rungs"]
    reached, compared = [r for r in rungs if r["reached"]], [r for r in rungs if r["compared"]]
    names = lambda rs: ", ".join(r["title"] for r in rs) if rs else "none"  # noqa: E731
    next_up = next((r["title"] for r in rungs if not r["reached"]), None)
    return (
        f"| Live x64 run milestones | {len(compared)} / {len(rungs)} rungs ({100 * len(compared) / len(rungs):.1f}%) | "
        f"The lifted tier run as a real x64 process (`port/lifted_live/`), on a ladder of its own: "
        f"{' → '.join(r['title'] for r in rungs)}. A rung counts when the run reaches it and a comparison with the original "
        f"32-bit game passes there. Compared: {names(compared)}. Reached by the last run without a comparison yet: "
        f"{names([r for r in reached if not r['compared']])}. "
        + (f"Next rung: {next_up}. " if next_up else "")
        + "See `port/lifted_live/milestones.json` and `scripts/lift/milestones.py`. |"
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=ROOT, help="checkout whose last run and start-up comparison are read")
    ap.add_argument("--records", type=Path, default=None,
                    help="folder of the watched records original.txt and lifted.txt (default: the checkout's "
                         f"generated/lifted/d3d_watch when it holds a record of the original, else {CANONICAL_RECORDS})")
    ap.add_argument("--check", action="store_true", help="only check that the README row is the ladder's")
    ap.add_argument("--allow-loss", "--allow-regress", dest="allow_loss", action="store_true",
                    help="write the ladder even when it loses a rung the committed one has reached or compared")
    ap.add_argument("--archive", type=Path, default=run_archive.DEFAULT_ROOT,
                    help="folder that keeps the logs ladders are written from (default: %(default)s)")
    args = ap.parse_args(argv)
    readme = README.read_text(encoding="utf-8")
    if args.check:
        ladder = json.loads(LADDER.read_text(encoding="utf-8"))
        found = ROW.search(readme)
        if not found or found.group(0) != row(ladder):
            print("README.md: the 'Live x64 run milestones' row is not the one port/lifted_live/milestones.json gives", file=sys.stderr)
            return 1
        return 0
    root = args.root.resolve()
    records = default_records(root) if args.records is None else args.records
    ladder = build(root, records)
    lost, _ = lost_and_gained(json.loads(LADDER.read_text(encoding="utf-8")), ladder) if LADDER.exists() else ([], [])
    if lost and not args.allow_loss:
        print(f"would lose: {', '.join(lost)}\nnot written: {LADDER.name} and the README row stay as they are; the run log "
              f"{root / 'generated' / 'lifted' / 'live' / 'last_run.txt'} does not reach that far (--allow-loss writes it)", file=sys.stderr)
        return 1
    print(f"run log kept in {keep_run(root, args.archive, ladder, sys.argv[1:] if argv is None else list(argv))}")
    LADDER.write_text(json.dumps(ladder, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    VERIFY_RUNGS.write_text(json.dumps(verify_rungs(ladder, records, root), indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
                            newline="\n")
    text = row(ladder)
    if ROW.search(readme):
        readme = ROW.sub(lambda _: text, readme)
    else:
        under = AFTER.search(readme)
        if not under:
            print("README.md: no status row to put the ladder under", file=sys.stderr)
            return 1
        readme = readme[:under.end()] + "\n" + text + readme[under.end():]
    README.write_text(readme, encoding="utf-8", newline="\n")
    for r in ladder["rungs"]:
        print(f"{'compared' if r['compared'] else 'reached ' if r['reached'] else '-       '}  {r['title']:20s} {r['evidence'] or ''}"[:150])
    return 0


if __name__ == "__main__":
    sys.exit(main())
