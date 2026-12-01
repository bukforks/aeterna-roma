"""The live gameplay completion record: what scripted sessions of the lifted build have done in the game, rung by rung.

    python scripts/lift/gameplay_ladder.py <run log> [<run log> ...]            each rung: REACHED in which log, or not
    python scripts/lift/gameplay_ladder.py <run log> [...] --record             and write port/lifted_live/gameplay_ladder.json
    python scripts/lift/gameplay_ladder.py --check                              the record's evidence satisfies its rules

It is a record of its own, beside the start-up ladder (scripts/lift/milestones.py, port/lifted_live/milestones.json),
which it neither reads nor changes: that ladder ends at the battle's conflict phase and counts rungs compared with the
original; this one counts what a lifted run has done, compared with nothing. A run log is the output of live.exe
(build_live.py --run's last_run.txt, battle_ticks.py run's run.txt). A rung is REACHED by a log that has every line its
rule names (each one of the rule's alternatives) and, for the quit rungs, no STOP line. The probe lines are the
runner's first-hit lines of port/lifted_live/probes.tsv (scripts/lift/live_probes.py), whose rows say what each
address is in the image (scripts/test_live_probes.py reads them there).

--record writes every rung the logs given show, with the log's path and SHA-256 and, when a status.json or summary.json
beside the log is the record of that same log (its log_sha256), the build: live.exe's and lifted.dll's SHA-256, the
source commit and whether the source differed from it. A rung the committed record has and the logs given do not
show stays as it is: a record never loses a rung.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_probes  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
RECORD = ROOT / "port" / "lifted_live" / "gameplay_ladder.json"
STOP = re.compile(r"^STOP", re.M)


def probe(*addrs: int) -> str:
    """A rule line: the first hit of any of these probes. Not anchored at the line's start: the runner's line can follow
    guest output that has no line end yet on the same stream (a run of 2026-12-01 had "...0MREACHED: guest address
    11056dba, ...")."""
    return "|".join(re.escape(live_probes.reached_line(a)) for a in addrs)


# live.exe's lines for the game's PostQuitMessage, entry_point's return and the process's end; not anchored either.
QUIT = (r"\[quit\] PostQuitMessage\(0\) called from [0-9a-f]{8} ",
        r"REACHED: entry_point returned \d+$",
        r"REACHED: DLL entry returned \d+ for DLL_PROCESS_DETACH ",
        r"REACHED: process exit, code 0$|REACHED: guest ExitProcess\(\d+\)")
# (id, name, what it shows, rule lines (regexes, each must match a line), no STOP line in the log)
RUNGS = (
    ("menu", "menu", "the front end is up: the game logs its TIME TO FIRST FRAME banner",
     (r"^\*\*\*  TIME TO FIRST FRAME: \d+seconds$",), False),
    ("quit", "the game's own quit", "the game ends itself: it calls PostQuitMessage(0), entry_point returns, the game DLL "
     "gets DLL_PROCESS_DETACH and the process ends with code 0 or the guest's ExitProcess", QUIT, True),
    # 0x11049b70 builds the front end's quit dialog itself (quit_game_main in ui\Common UI\dialogue_box, 0x11049c51-
    # 0x11049c8e) once past the probe; 0x11211180 (another builder of a quit dialog) is not needed on this path.
    ("frontend_quit", "the front end's Quit", "the front end's Quit button is taken (probe 0x11049c35, where 0x11049b70 "
     "goes on to build its quit dialog), and the game ends itself as in the rung above", (probe(0x11049C35), *QUIT), True),
    ("battle", "battle conflict", "a battle's conflict phase starts (probe 0x1018583f, milestones.py's battle rung)",
     (probe(0x1018583F),), False),
    ("battle_end", "battle over", "the battle script names the phase Complete (probe 0x102224d8 or 0x10222516)",
     (probe(0x102224D8, 0x10222516),), False),
    ("battle_completed", "BattleCompleted", "the BattleCompleted event is passed on (probe 0x10753e83)", (probe(0x10753E83),), False),
    ("campaign", "campaign world", "a campaign world is created (WorldCreated: probe 0x106ba23e or 0x106bc09b) and its "
     "first tick runs (FirstTickAfterWorldCreated: 0x106c3a92)", (probe(0x106BA23E, 0x106BC09B), probe(0x106C3A92)), False),
    ("turn", "campaign turn end", "a faction's turn ends (FactionTurnEnd: probe 0x107b34ba)", (probe(0x107B34BA),), False),
    ("save", "save", "the game saves (SavingGame: probe 0x107e6da0)", (probe(0x107E6DA0),), False),
    ("load", "load", "the game loads a save (LoadingGame: probe 0x107e4301)", (probe(0x107E4301),), False),
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evidence(text: str, rule: tuple[str, ...], no_stop: bool) -> list[str] | None:
    """The first line matching each of the rule's lines, or None when one has none (or a STOP line rules the log out)."""
    if no_stop and STOP.search(text):
        return None
    found = []
    for pattern in rule:
        hit = re.search(pattern, text, re.M)
        if hit is None:
            return None
        start = text.rfind("\n", 0, hit.start()) + 1
        end = text.find("\n", hit.start())
        found.append(text[start:end if end != -1 else len(text)].rstrip("\r"))
    return found


def build_of(log: Path) -> dict | None:
    """The build that wrote the log, from a status.json (build_live.py) or summary.json (battle_ticks.py run) beside it
    that is the record of that same log; None when there is none."""
    digest = sha256(log)
    for name in ("status.json", "summary.json"):
        try:
            found = json.loads((log.parent / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if found.get("log_sha256") == digest:
            return {k: found.get(k) for k in ("live_exe_sha256", "lifted_dll_sha256", "source_commit", "source_changed",
                                              "live_args", "command", "mode", "switches") if k in found}
    return None


def assess(logs: list[Path]) -> dict[str, dict]:
    """Each rung the logs show: its evidence lines and the first log (in the order given) that has them."""
    out = {}
    texts = [(log, log.read_text(encoding="utf-8", errors="replace")) for log in logs]
    for rung_id, name, shows, rule, no_stop in RUNGS:
        for log, text in texts:
            lines = evidence(text, rule, no_stop)
            if lines is not None:
                out[rung_id] = {"status": "REACHED", "evidence": lines, "log": str(log), "log_sha256": sha256(log),
                                "build": build_of(log)}
                break
    return out


def record(found: dict[str, dict], old: dict | None) -> dict:
    """The record: every rung, REACHED (found now, or kept from the old record) or not established."""
    kept = {r["id"]: r for r in (old or {}).get("rung", []) if r.get("status") == "REACHED"}
    rungs = []
    for rung_id, name, shows, rule, no_stop in RUNGS:
        entry = {"id": rung_id, "name": name, "shows": shows, "rule": list(rule), "no_stop": no_stop}
        if rung_id in found:
            entry.update(found[rung_id], recorded=datetime.date.today().isoformat())
        elif rung_id in kept:
            entry.update({k: v for k, v in kept[rung_id].items() if k not in entry})
        else:
            entry["status"] = "not established"
        rungs.append(entry)
    return {"tool": "scripts/lift/gameplay_ladder.py --record", "about": "what scripted sessions of the lifted x64 build have done "
            "in the game; compared with nothing (the start-up ladder is port/lifted_live/milestones.json)",
            "reached": sum(r["status"] == "REACHED" for r in rungs), "rungs": len(rungs), "rung": rungs}


def check(rec: dict) -> list[str]:
    """What is wrong with a record: a REACHED rung whose evidence does not satisfy its rule now, a rule that is not the
    module's, a count that is not the rungs'."""
    problems = []
    rules = {rung_id: (list(rule), no_stop) for rung_id, _, _, rule, no_stop in RUNGS}
    ids = [r["id"] for r in rec.get("rung", [])]
    if ids != [r[0] for r in RUNGS]:
        problems.append(f"the rungs are {ids}, not {[r[0] for r in RUNGS]}")
    for r in rec.get("rung", []):
        if (r.get("rule"), r.get("no_stop")) != rules.get(r["id"]):
            problems.append(f"{r['id']}: its rule is not the module's")
        if r.get("status") == "REACHED" and evidence("\n".join(r.get("evidence", [])), tuple(r.get("rule", ())), False) is None:
            problems.append(f"{r['id']}: its evidence lines do not satisfy its rule")
    if rec.get("reached") != sum(r.get("status") == "REACHED" for r in rec.get("rung", [])) or rec.get("rungs") != len(RUNGS):
        problems.append("the counts are not the rungs'")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("logs", nargs="*", type=Path)
    ap.add_argument("--record", action="store_true", help=f"write {RECORD.relative_to(ROOT)}")
    ap.add_argument("--check", action="store_true", help="check the committed record against the rules")
    args = ap.parse_args()
    if args.check:
        problems = check(json.loads(RECORD.read_text(encoding="utf-8")))
        for p in problems:
            print(f"gameplay_ladder: {p}")
        return 1 if problems else 0
    if not args.logs:
        ap.error("give run logs, or --check")
    found = assess(args.logs)
    for rung_id, name, shows, _, _ in RUNGS:
        hit = found.get(rung_id)
        print(f"{name}: " + (f"REACHED in {hit['log']}" if hit else "not established"))
        for line in (hit or {}).get("evidence", []):
            print(f"    {line}")
    if args.record:
        old = json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.is_file() else None
        rec = record(found, old)
        RECORD.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print(f"written {RECORD}: {rec['reached']} of {rec['rungs']} rungs reached")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
