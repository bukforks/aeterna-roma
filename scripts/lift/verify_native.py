"""The admission gate of the native stand-ins (live_ops.NATIVE, port/native/): port/native/admitted.json.

A stand-in is admitted when all of these hold for the sources it is built from:
  (a) ledger    the lifted function it hands calls to is verified and is what the build compiles: its inventory
                ledger row (port/lifted/ledger_part*.tsv) and its hot row (live_hot_ledger.tsv, form exact) say
                verified, the build's lifting is the inventory row's (core/functions.tsv's lift_sha256) and the
                hot form lifted now is the hot row's (live_verify.live_form);
  (b) original  port/native/test_native32.c: the function's original bytes against the native core, on randomised
                calls and on the calls recorded from the replay run of (d) (live.exe --native-capture);
  (c) lifted    port/native/test_native64.c: the stand-in against the lifted function under the live runner's
                protocol (return registers, flags, XMM, MXCSR, x87 state, every guest byte written), on the same
                two sets of calls;
  (d) replay    the Pydna replay's 388 ticks are identical with the stand-ins off and on: two battle_ticks.py runs
                of this checkout's build, the first with --native 0 --native-capture (the recorded calls), the
                second with the stand-ins on, and every tick and the conditions of both the same.

    python scripts/lift/verify_native.py replay [--lock-wait S] [--no-run]
    python scripts/lift/verify_native.py admit [--iterations N]
    python scripts/lift/verify_native.py check [--quick]
    python scripts/lift/verify_native.py measure ENTRY [--pairs N] [--lock-wait S] [--no-run]

replay   builds (build_live.py), runs (d) and writes generated/lifted/native_check/replay_identity.json; the
         recorded calls go to generated/lifted/native_check/cases.bin and a copy named by its SHA-256 to
         %LOCALAPPDATA%\\aeterna\\native_cases (other checkouts' check finds them there). --no-run writes the record
         from the two runs already on disk. Exit 0 when the ticks are identical.
admit    (a)-(c) now, (d) from replay_identity.json, which must be of this build (lifted.dll's SHA-256) and of
         these sources; writes port/native/admitted.json when every stand-in passes, else exit 1 and nothing written.
check    admitted.json against this checkout: every NATIVE entry admitted, the sources (SHA-256 of the file with LF
         line ends) and ledger rows the admission recorded, its counts. Without --quick also (a)'s build and lifting
         and (b)/(c) on the recorded calls again, when the recorded file is on this machine (else a NOT CHECKED
         line). gate.py's native-admit step. Exit 1 on a failure. It also prints port/native/measured.json's
         effects; a measurement of other sources than the admitted ones, or of a stand-in no longer on by default,
         is a NOT CURRENT line, one of a stand-in that is not admitted a failure.
measure  an admitted stand-in's speed effect: builds, then with this checkout's lock and the machine to itself
         (every live-run slot) for all of it, N pairs (default 3) of Pydna replay runs (battle_ticks.py run), the
         stand-in as live.exe runs it by default (--native-on for one off by default) and with --native-skip ENTRY
         (the others as by default), alternating on/off, off/on, on/off, ... Each run's battle timing is
         battle_ticks.py bench --from-tick 280: the battle load (tick 0 to the game's first frame), the time to the
         last tick, ticks 280-387 a second and frames a second over them. Rules: every run clean with the 388 ticks
         and conditions of the first run, of one build (lifted.dll, live.exe) and slot mode exclusive, no Present
         answered DXGI_STATUS_OCCLUDED, the display mode unchanged, the stand-in run natively in each on run and
         never in an off run, and the window in front at every look of every run or behind at every look of every
         run (rates behind another window are not comparable with rates in front). Writes
         generated/lifted/native_check/measure_<entry>.json, and when the rules hold the entry's block of
         port/native/measured.json (the others kept), each run's log kept by run_archive.py in
         %LOCALAPPDATA%\\aeterna\\runs; else exit 1 and measured.json untouched. --no-run writes the
         record from the runs already on disk (labels measure_<entry>_<on|off>_<k>).
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from image import GENERATED, IMAGE_PATH, ROOT  # noqa: E402

LIFT = Path(__file__).resolve().parent
NATIVE_DIR = ROOT / "port" / "native"
ADMITTED = NATIVE_DIR / "admitted.json"
LEDGER_DIR = ROOT / "port" / "lifted"
INVENTORY_LEDGERS = ("ledger_part1.tsv", "ledger_part2.tsv")
HOT_LEDGER = "live_hot_ledger.tsv"
OUT = GENERATED / "native_check"
IDENTITY = OUT / "replay_identity.json"
CASES = OUT / "cases.bin"
CASE_STORE = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "aeterna" / "native_cases"
LIVE_OUT = GENERATED / "live"
BATTLE_OUT = GENERATED / "battle_ticks"
REPLAY = BATTLE_OUT / "pydna_I.replay"
REPLAY_SHA256 = "9371485c6b4c1aca53802f814e739f13c2e332f1d2243f141cac8b7670b4eff8"  # battle_ticks.KNOWN_REPLAYS
TICKS = 388
LIMIT = 1500  # seconds a replay run may take (live.exe --max-seconds)
RUNS = {"off": "native_admit_off", "on": "native_admit_on"}  # battle_ticks.py run labels
# Each stand-in's core: the header live_native.c includes for it.
CORES = {0x1156A650: "port/native/dxt1_strip.h", 0x1018CE70: "port/native/grid_cells.h",
         0x1156D710: "port/native/tile_feedback.h"}
COMMON = ("port/native/live_native.c", "port/native/native_guest.h")
HARNESS = ("port/native/native_cases.h", "port/native/test_native32.c", "port/native/test_native64.c")

RANDOM_LINE = re.compile(r"^\s*0x([0-9a-f]{8}): (\d+) cases, (\d+) mismatches(.*)$", re.M)
RESULT_LINE = re.compile(r"^RESULT (original|lifted) recorded ([0-9a-f]{8}) (.*)$", re.M)
# live.exe's report lines: one "<entry> ran N, handed back M" / "<entry> N calls, N recorded, N not recorded" per stand-in
NATIVE_LINE = re.compile(r"^native stand-ins:\s+(on|off \(--native 0\)): (.*?) \(calls at their entry while on\)$", re.M)
NATIVE_ITEM = re.compile(r"([0-9a-f]{8}) ran (\d+), handed back (\d+)")
CAPTURE_LINE = re.compile(r"^native capture:\s+(.*)$", re.M)
CAPTURE_ITEM = re.compile(r"([0-9a-f]{8}) (\d+) calls, (\d+) recorded, (\d+) not recorded")
INDEX = {0x1156A650: 0, 0x1018CE70: 1, 0x1156D710: 2}  # the stand-ins' order in live.exe's report lines
# Counts of a recorded-calls run that depend on where the 32-bit process has free memory (its build and layout),
# not on the calls: how many went to their own addresses and how many were moved.
PLACEMENT = ("own", "moved")


def hexa(entry: int) -> str:
    return f"{entry:08x}"


def lf_sha256(path: Path) -> str:
    """SHA-256 of the file with CRLF line ends read as LF (a working copy with either gives the same)."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def native_entries(root: Path = ROOT) -> list[int]:
    """live_ops.NATIVE, read from the file (live_ops imports the lifter)."""
    m = re.search(r"^NATIVE = frozenset\(\{([^}]*)\}\)", (root / "scripts" / "lift" / "live_ops.py").read_text(encoding="utf-8"), re.M)
    if m is None:
        raise SystemExit("scripts/lift/live_ops.py: no NATIVE = frozenset({...})")
    return sorted(int(x, 16) for x in re.findall(r"0x[0-9A-Fa-f]+", m.group(1)))


def sources(entry: int, root: Path = ROOT) -> dict[str, str]:
    """The stand-in's sources and the harnesses', by path: SHA-256 with LF line ends."""
    if entry not in CORES:
        raise SystemExit(f"{hexa(entry)}: no core header named for it in verify_native.CORES")
    return {name: lf_sha256(root / name) for name in (*COMMON, CORES[entry], *HARNESS)}


def all_sources(root: Path = ROOT) -> dict[str, str]:
    out = {}
    for entry in native_entries(root):
        out.update(sources(entry, root))
    return dict(sorted(out.items()))


def read_tsv(path: Path) -> dict[int, dict]:
    with open(path, newline="", encoding="ascii") as fh:
        return {int(r["address"], 16): r for r in csv.DictReader(fh, delimiter="\t")}


def ledger_rows(entry: int, ledger_dir: Path = LEDGER_DIR) -> dict:
    """The lifted function's inventory and hot ledger rows, as admitted.json keeps them."""
    out = {"inventory": None, "hot": None}
    for name in INVENTORY_LEDGERS:
        row = read_tsv(ledger_dir / name).get(entry)
        if row is not None:
            out["inventory"] = {"file": f"port/lifted/{name}", "status": row["status"], "bytes_sha256": row["bytes_sha256"],
                                "lift_sha256": row["lift_sha256"], "trials": int(row["trials"]), "matched": int(row["matched"]),
                                "insn_total": int(row["insn_total"]), "insn_covered": int(row["insn_covered"])}
    row = read_tsv(ledger_dir / HOT_LEDGER).get(entry)
    if row is not None:
        out["hot"] = {"file": f"port/lifted/{HOT_LEDGER}", "status": row["status"], "form": row["form"],
                      "live_sha256": row["live_sha256"], "checked_sha256": row["checked_sha256"], "trials": int(row["trials"]),
                      "matched": int(row["matched"]), "insn_total": int(row["insn_total"]), "insn_covered": int(row["insn_covered"])}
    return out


def ledger_problems(rows: dict) -> list[str]:
    """(a)'s rules over the ledger rows."""
    inv, hot = rows["inventory"], rows["hot"]
    out = []
    if inv is None:
        out.append("no inventory ledger row")
    elif inv["status"] != "verified" or inv["trials"] == 0 or inv["matched"] != inv["trials"]:
        out.append(f"inventory row {inv['status']}, {inv['matched']} of {inv['trials']} trials matched")
    if hot is None:
        out.append("no hot ledger row (the fallback atomic_<entry> is compiled in the hot form)")
    elif hot["status"] != "verified" or hot["form"] != "exact" or hot["live_sha256"] != hot["checked_sha256"] \
            or hot["trials"] == 0 or hot["matched"] != hot["trials"]:
        out.append(f"hot row {hot['status']}, form {hot['form']}, {hot['matched']} of {hot['trials']} trials matched")
    return out


def built_lifting(entry: int) -> dict:
    """What this checkout's build compiles for the lifted function: core/functions.tsv's lift_sha256 (the inventory
    form, which build_live.py links only when the ledger has it) and the hot form lifted now (needs the image)."""
    import live_verify  # noqa: PLC0415 (imports the lifter)
    from image import function_index  # noqa: PLC0415
    from meta import build_meta  # noqa: PLC0415
    core = None
    functions = LIVE_OUT / "core" / "functions.tsv"
    if functions.is_file():
        for line in functions.read_text(encoding="ascii").splitlines()[1:]:
            cells = line.split("\t")
            if int(cells[0], 16) == entry:
                core = cells[2]
    hot = hashlib.sha256(live_verify.live_form(build_meta(function_index()[entry])).code.encode("ascii")).hexdigest()
    return {"core_lift_sha256": core, "hot_live_sha256": hot}


def lifting_problems(rows: dict, built: dict) -> list[str]:
    out = []
    if rows["inventory"] and built["core_lift_sha256"] != rows["inventory"]["lift_sha256"]:
        out.append(f"core/functions.tsv lift_sha256 {built['core_lift_sha256']} is not the ledger's {rows['inventory']['lift_sha256']}")
    if rows["hot"] and built["hot_live_sha256"] != rows["hot"]["live_sha256"]:
        out.append(f"the hot form lifted now ({built['hot_live_sha256']}) is not the hot ledger's {rows['hot']['live_sha256']}")
    return out


# ---- the harnesses ---------------------------------------------------------------------------------------------


def parse_random(text: str) -> dict[str, dict]:
    """A random run's summary lines: {entry: {cases, mismatches, ...}} (compared, delegated, handed_back when said)."""
    out = {}
    for m in RANDOM_LINE.finditer(text):
        rest = m.group(4)
        row = {"cases": int(m.group(2)), "mismatches": int(m.group(3))}
        for key, pattern in (("compared", r"(\d+) compared"), ("delegated", r"(\d+) delegated"),
                             ("handed_back", r"(\d+) handed to the lifted body")):
            found = re.search(pattern, rest)
            if found:
                row[key] = int(found.group(1))
        out[m.group(1)] = row
    return out


def parse_recorded(text: str) -> dict[tuple[str, str], dict]:
    """RESULT lines of a cases run: {(original|lifted, entry): {key: int}}."""
    return {(m.group(1), m.group(2)): {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", m.group(3))}
            for m in RESULT_LINE.finditer(text)}


def run_harnesses(iterations: int, cases: Path | None) -> tuple[dict, list[str]]:
    """Builds both harnesses and runs them: {"original"|"lifted": {"random": {...}, "recorded": {...}, "ok": {...}}}."""
    import check_native  # noqa: PLC0415
    image = str(check_native.flat_image_path())
    OUT.mkdir(parents=True, exist_ok=True)
    out, texts = {}, []
    for side, build, extra in (("original", check_native.build_original, None), ("lifted", check_native.build_lifted, LIVE_OUT)):
        exe = build()
        part = {"ok": {}}
        if iterations:
            ok, text = check_native.run_exe(exe, image, str(iterations), path_extra=extra)
            part["random"], part["ok"]["random"] = parse_random(text), ok
            texts.append(f"{side} random:\n{text}")
        if cases is not None:
            ok, text = check_native.run_exe(exe, image, "cases", str(cases), path_extra=extra)
            part["recorded"] = {entry: row for (s, entry), row in parse_recorded(text).items() if s == side}
            part["ok"]["recorded"] = ok
            texts.append(f"{side} recorded:\n" + "\n".join(line for line in text.splitlines()
                                                          if not line.startswith(("RESULT", "  ")))[-6000:])
        out[side] = part
    return out, texts


def trial_problems(entry: str, harness: dict, iterations: int | None, recorded: bool) -> list[str]:
    """(b) and (c)'s rules over the harnesses' counts for one stand-in."""
    out = []
    for side in ("original", "lifted"):
        part = harness.get(side, {})
        if iterations is not None:
            row = part.get("random", {}).get(entry)
            if row is None:
                out.append(f"{side}: no randomised result")
            elif row["mismatches"] or row["cases"] != iterations:
                out.append(f"{side}: {row['mismatches']} mismatches in {row['cases']} randomised calls (of {iterations})")
        if recorded:
            row = part.get("recorded", {}).get(entry)
            if row is None:
                out.append(f"{side}: no result on the recorded calls")
                continue
            if row.get("mismatches", 1) or row.get("unmapped", 1) or row.get("image_differs", 1) or not row.get("cases"):
                out.append(f"{side}: recorded calls " + " ".join(f"{k}={v}" for k, v in row.items()))
            if side == "original" and not row.get("compared"):
                out.append("original: no recorded call ran natively (every one handed back)")
    o, l = (harness.get(s, {}).get("recorded", {}).get(entry) for s in ("original", "lifted"))
    if recorded and o and l and o.get("cases") != l.get("cases"):
        out.append(f"the harnesses read {o.get('cases')} and {l.get('cases')} recorded calls")
    return out


# ---- (d) the replay ---------------------------------------------------------------------------------------------


def run_lines(run_dir: Path) -> dict:
    """live.exe's native report lines in a run's run.txt (the last of each)."""
    text = (run_dir / "run.txt").read_text(encoding="utf-8", errors="replace") if (run_dir / "run.txt").is_file() else ""
    native = NATIVE_LINE.findall(text)
    capture = CAPTURE_LINE.findall(text)
    out = {"native": None, "capture": None}
    if native:
        mode, items = native[-1]
        out["native"] = {"mode": "on" if mode == "on" else "off",
                         **{e: {"ran": int(ran), "handed_back": int(back)} for e, ran, back in NATIVE_ITEM.findall(items)}}
    if capture:
        out["capture"] = {e: {"calls": int(c), "recorded": int(w), "not_recorded": int(n)}
                          for e, c, w, n in CAPTURE_ITEM.findall(capture[-1])}
    return out


def identity_record(runs: dict[str, Path], cases: Path | None, sources_at_start: dict) -> dict:
    """(d)'s record from the two runs' folders."""
    import battle_ticks  # noqa: PLC0415
    sides, loaded = {}, {}
    for name, run_dir in runs.items():
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8")) if (run_dir / "summary.json").is_file() else {}
        loaded[name] = battle_ticks.load(run_dir / "ticks")
        sides[name] = {"run": str(run_dir), **{k: summary.get(k) for k in (
            "verdict", "clean", "exit_code", "seconds", "tick_logs", "desync", "live_exe_sha256", "lifted_dll_sha256",
            "source_commit", "source_changed", "started_at")}, **run_lines(run_dir),
            "conditions": battle_ticks.conditions(run_dir / "ticks")}
    ticks = battle_ticks.compared(loaded["off"], loaded["on"])
    different, unrecorded, others = battle_ticks.condition_differences(sides["off"]["conditions"], sides["on"]["conditions"])
    record = {"written": datetime.datetime.now().isoformat(timespec="seconds"), "tool": "scripts/lift/verify_native.py replay",
              "replay": {"path": str(REPLAY), "sha256": REPLAY_SHA256, "ticks": TICKS}, "sources": sources_at_start,
              "sides": sides, "ticks": ticks,
              "conditions": {"same": not different and not unrecorded, "different": different, "not_recorded": unrecorded,
                             "other_differences": others}}
    if cases is not None and cases.is_file():
        record["cases"] = {"file": str(cases), "sha256": file_sha256(cases), "bytes": cases.stat().st_size}
    record["problems"] = identity_problems(record)
    record["identical"] = not record["problems"]
    return record


def identity_problems(r: dict) -> list[str]:
    """(d)'s rules over a replay record."""
    out = []
    t = r.get("ticks") or {}
    if not (t.get("a") == t.get("b") == t.get("both") == t.get("identical") == TICKS) or t.get("one_side_only") or t.get("differing"):
        out.append(f"ticks: off {t.get('a')}, on {t.get('b')}, both {t.get('both')}, identical {t.get('identical')} (of {TICKS})")
    if not (r.get("conditions") or {}).get("same"):
        out.append("conditions not the same or not recorded: " + "; ".join((r.get("conditions") or {}).get("different", []) +
                                                                           (r.get("conditions") or {}).get("not_recorded", [])))
    sides = r.get("sides") or {}
    for name in ("off", "on"):
        s = sides.get(name)
        if s is None:
            out.append(f"no {name} run")
            continue
        if not s.get("clean") or s.get("desync"):
            out.append(f"{name} run: verdict {s.get('verdict')}, clean {s.get('clean')}, desync {s.get('desync')}")
        native = s.get("native") or {}
        if native.get("mode") != name:
            out.append(f"{name} run: live.exe reports the stand-ins {native.get('mode')}")
    if sides.get("off") and sides.get("on") and sides["off"].get("lifted_dll_sha256") != sides["on"].get("lifted_dll_sha256"):
        out.append("the two runs are of different builds (lifted.dll)")
    for entry in INDEX:
        on = ((sides.get("on") or {}).get("native") or {}).get(hexa(entry)) or {}
        if not on.get("ran"):
            out.append(f"on run: {hexa(entry)} never ran natively")
        cap = ((sides.get("off") or {}).get("capture") or {}).get(hexa(entry)) or {}
        if not cap.get("recorded"):
            out.append(f"off run: no call of {hexa(entry)} recorded")
    return out


def store_cases(cases: Path, sha: str) -> Path:
    CASE_STORE.mkdir(parents=True, exist_ok=True)
    kept = CASE_STORE / f"{sha}.bin"
    if not kept.is_file() or kept.stat().st_size != cases.stat().st_size:
        shutil.copyfile(cases, kept)
    return kept


def find_cases(sha: str) -> Path | None:
    for path in (CASES, CASE_STORE / f"{sha}.bin"):
        if path.is_file() and file_sha256(path) == sha:
            return path
    return None


def cmd_replay(args) -> int:
    py = sys.executable
    at_start = all_sources()
    if not args.no_run:
        if not REPLAY.is_file() or file_sha256(REPLAY) != REPLAY_SHA256:
            print(f"replay: {REPLAY} is not the Pydna replay ({REPLAY_SHA256})")
            return 2
        wait = ["--lock-wait", str(args.lock_wait)] if args.lock_wait is not None else []
        code = subprocess.run([py, str(LIFT / "build_live.py"), *wait], cwd=ROOT).returncode
        if code:
            print(f"replay: build_live.py exit code {code}")
            return 2
        OUT.mkdir(parents=True, exist_ok=True)
        CASES.unlink(missing_ok=True)
        # the on side runs every stand-in, also those live.exe leaves off by default (--native-on; live_main.c
        # g_native_default_off): an admission is of the native body running
        every_on = " ".join(f"--native-on {hexa(e)}" for e in native_entries(ROOT))
        for name, native in (("off", ["--native", "0", "--native-capture", str(CASES)]),
                             ("on", ["--native", "1", "--live-args", every_on])):
            # --exclusive: a record two runs are compared for keeps the machine to itself (live_lock.py)
            cmd = [py, str(LIFT / "battle_ticks.py"), "run", RUNS[name], "--replay", str(REPLAY), "--ticks", str(TICKS),
                   "--limit", str(args.limit), "--report", "--exclusive", *native, *wait]
            print("replay: " + " ".join(cmd[1:]), flush=True)
            code = subprocess.run(cmd, cwd=ROOT).returncode
            if code == 3:
                print("replay: not run (no slot in --lock-wait)")
                return 3
    record = identity_record({name: BATTLE_OUT / label for name, label in RUNS.items()}, CASES, at_start)
    if all_sources() != at_start:
        record["problems"].append("the stand-ins' or harnesses' sources changed during the runs")
        record["identical"] = False
    if "cases" in record:
        record["cases"]["kept"] = str(store_cases(CASES, record["cases"]["sha256"]))
    OUT.mkdir(parents=True, exist_ok=True)
    IDENTITY.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    t = record["ticks"]
    print(f"ticks: off {t['a']}, on {t['b']}, both {t['both']}, identical {t['identical']}; conditions "
          + ("the same" if record["conditions"]["same"] else "NOT the same"))
    for name in ("off", "on"):
        s = record["sides"][name]
        print(f"  {name}: {s.get('verdict')} in {s.get('seconds')} s, native {json.dumps(s.get('native'))}"
              + (f", capture {json.dumps(s['capture'])}" if s.get("capture") else ""))
    for problem in record["problems"]:
        print(f"  PROBLEM: {problem}")
    print(f"written {IDENTITY}")
    return 0 if record["identical"] else 1


# ---- admit / check ---------------------------------------------------------------------------------------------


def cmd_admit(args) -> int:
    if not IDENTITY.is_file():
        print(f"admit: no {IDENTITY}: run verify_native.py replay first")
        return 1
    identity = json.loads(IDENTITY.read_text(encoding="utf-8"))
    problems = list(identity_problems(identity))
    now = all_sources()
    if identity.get("sources") != now:
        problems.append("replay_identity.json is of other sources: " + ", ".join(
            k for k in sorted(set(now) | set(identity.get("sources") or {})) if now.get(k) != (identity.get("sources") or {}).get(k)))
    dll = LIVE_OUT / "lifted.dll"
    built = file_sha256(dll) if dll.is_file() else None
    if built is None or any(s.get("lifted_dll_sha256") != built for s in (identity.get("sides") or {}).values()):
        problems.append(f"replay_identity.json's runs are not of this build's lifted.dll ({built})")
    cases = find_cases((identity.get("cases") or {}).get("sha256", "")) if identity.get("cases") else None
    if cases is None:
        problems.append("the recorded calls of replay_identity.json are not on this machine")
    harness, texts = run_harnesses(args.iterations, cases)
    for text in texts:
        print(text)
    functions, failed = [], []
    for entry in native_entries():
        rows = ledger_rows(entry)
        lifting = built_lifting(entry)
        mine = ledger_problems(rows) + lifting_problems(rows, lifting) + trial_problems(hexa(entry), harness, args.iterations, cases is not None)
        print(f"{'ok      ' if not mine and not problems else 'FAILED  '} {hexa(entry)}")
        for p in mine:
            print(f"    {p}")
        if mine:
            failed.append(hexa(entry))
        functions.append({
            "entry": hexa(entry), "core": CORES[entry], "sources": sources(entry), "ledger": rows, "built": lifting,
            "original": {"randomised": harness["original"].get("random", {}).get(hexa(entry)),
                         "recorded": harness["original"].get("recorded", {}).get(hexa(entry))},
            "lifted": {"randomised": harness["lifted"].get("random", {}).get(hexa(entry)),
                       "recorded": harness["lifted"].get("recorded", {}).get(hexa(entry))},
            "replay": {"on": ((identity.get("sides") or {}).get("on") or {}).get("native", {}).get(hexa(entry)),
                       "recorded": (((identity.get("sides") or {}).get("off") or {}).get("capture") or {}).get(hexa(entry))}})
    for p in problems:
        print(f"    {p}")
    if failed or problems:
        print("admit: FAILED" + (f": {', '.join(failed)}" if failed else "") + "; port/native/admitted.json not written")
        return 1
    sides = identity["sides"]
    record = {
        "written": datetime.datetime.now().isoformat(timespec="seconds"), "tool": "scripts/lift/verify_native.py admit",
        "rules": __doc__.split("\n\n")[1].strip(),
        "functions": functions,
        "trials": {"randomised_per_function": args.iterations, "recorded_calls": {k: identity["cases"][k] for k in ("sha256", "bytes")}},
        "replay": {"replay_sha256": identity["replay"]["sha256"], "ticks": identity["ticks"], "conditions_same": identity["conditions"]["same"],
                   "written": identity["written"],
                   "sides": {name: {k: sides[name].get(k) for k in ("verdict", "clean", "seconds", "tick_logs", "desync", "live_exe_sha256",
                                                                     "lifted_dll_sha256", "source_commit", "source_changed", "native", "capture")}
                             for name in ("off", "on")}}}
    ADMITTED.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"admit: {len(functions)} admitted; written {ADMITTED.relative_to(ROOT).as_posix()}")
    return 0


def check_record(record: dict, root: Path = ROOT, ledger_dir: Path = LEDGER_DIR) -> list[str]:
    """--quick's rules: the admission is of this checkout's stand-ins, sources and ledger rows, and its counts hold."""
    out = []
    admitted = {f["entry"]: f for f in record.get("functions", [])}
    entries = [hexa(e) for e in native_entries(root)]
    for e in entries:
        if e not in admitted:
            out.append(f"{e}: in live_ops.NATIVE, not admitted")
    for e in admitted:
        if e not in entries:
            out.append(f"{e}: admitted, not in live_ops.NATIVE")
    iterations = (record.get("trials") or {}).get("randomised_per_function")
    for e in entries:
        f = admitted.get(e)
        if f is None:
            continue
        now = sources(int(e, 16), root)
        changed = [k for k in sorted(set(now) | set(f.get("sources", {}))) if now.get(k) != f.get("sources", {}).get(k)]
        if changed:
            out.append(f"{e}: changed since its admission: {', '.join(changed)}")
        rows = ledger_rows(int(e, 16), ledger_dir)
        if rows != f.get("ledger"):
            out.append(f"{e}: its ledger rows are not the ones admitted")
        out += [f"{e}: {p}" for p in ledger_problems(rows)]
        out += [f"{e}: {p}" for p in lifting_problems(f.get("ledger") or rows, f.get("built") or {})] if f.get("built") else [f"{e}: no build record"]
        harness = {side: {"random": {e: (f.get(side) or {}).get("randomised")} if (f.get(side) or {}).get("randomised") else {},
                          "recorded": {e: (f.get(side) or {}).get("recorded")} if (f.get(side) or {}).get("recorded") else {}}
                   for side in ("original", "lifted")}
        out += [f"{e}: {p}" for p in trial_problems(e, harness, iterations, True)]
        if not ((f.get("replay") or {}).get("on") or {}).get("ran"):
            out.append(f"{e}: never ran natively in the replay")
    replay = record.get("replay") or {}
    out += identity_problems({"ticks": replay.get("ticks"), "conditions": {"same": replay.get("conditions_same")},
                              "sides": replay.get("sides")})
    return out


def cmd_check(args) -> int:
    if not ADMITTED.is_file():
        print(f"FAILED   no {ADMITTED.relative_to(ROOT).as_posix()}: verify_native.py replay, then admit")
        return 1
    record = json.loads(ADMITTED.read_text(encoding="utf-8"))
    problems = check_record(record)
    names = ", ".join(f["entry"] for f in record.get("functions", []))
    t = (record.get("replay") or {}).get("ticks") or {}
    print(f"admitted {names}: sources and ledger rows as admitted; replay ticks identical {t.get('identical')} of {t.get('both')}")
    lines, failed = measured_lines(json.loads(MEASURED.read_text(encoding="utf-8")) if MEASURED.is_file() else None, record)
    for line in lines:
        print(line)
    problems += failed
    if not args.quick and not problems:
        if not IMAGE_PATH.exists():
            print("NOT CHECKED: the build's lifting and the recorded calls: no game image in this checkout")
        else:
            for f in record["functions"]:
                problems += [f"{f['entry']}: {p}" for p in lifting_problems(f["ledger"], built_lifting(int(f["entry"], 16)))]
            sha = record["trials"]["recorded_calls"]["sha256"]
            cases = find_cases(sha)
            if cases is None:
                print(f"NOT CHECKED: the recorded calls ({sha}) are not on this machine ({CASES}, {CASE_STORE})")
            elif not (LIVE_OUT / "lifted.lib").is_file():
                print("NOT CHECKED: the recorded calls: no built tier (generated/lifted/live/lifted.lib)")
            else:
                harness, _ = run_harnesses(0, cases)
                for f in record["functions"]:
                    problems += [f"{f['entry']}: now {p}" for p in trial_problems(f["entry"], harness, None, True)]
                    for side in ("original", "lifted"):
                        then, now = (f.get(side) or {}).get("recorded"), harness[side].get("recorded", {}).get(f["entry"])
                        then, now = ({k: v for k, v in (d or {}).items() if k not in PLACEMENT} for d in (then, now))
                        if then != now:
                            problems.append(f"{f['entry']}: {side} on the recorded calls now {now}, admitted {then}")
                print("recorded calls: " + "; ".join(f"{f['entry']} {harness['original']['recorded'].get(f['entry'], {}).get('cases')} "
                                                     f"calls, both harnesses as admitted" for f in record["functions"]))
    for p in problems:
        print(f"FAILED   {p}")
    print("verify_native: " + ("FAILED" if problems else "passed"))
    return 1 if problems else 0


# ---- measure: a stand-in's speed effect ---------------------------------------------------------------------------

MEASURED = NATIVE_DIR / "measured.json"
PAIRS = 3
FROM_TICK = 280  # battle_ticks.py bench's window: the replay's ticks 280-387, past the conflict phase's start (276)
DEFAULT_OFF = re.compile(r"g_native_default_off\[\]\s*=\s*\{([^}]*)\}")
SKIPPED_LINE = re.compile(r"^native stand-ins skipped:\s+(.*?) \(--native-skip\)$", re.M)
PRESENTED_LINE = re.compile(r"^frames presented:\s+(\d+), (\d+) of them answered DXGI_STATUS_OCCLUDED", re.M)
LOOKS = re.compile(r"in the foreground at (\d+) of (\d+) looks")
# battle_ticks.py bench's lines
BENCH_TIMES = re.compile(r"tick 0 logged at ([\d.]+) s; first frame \(TIME TO FIRST FRAME line\) at ([\d.]+) s; "
                         r"tick (\d+) logged at ([\d.]+) s")
BENCH_TICKS = re.compile(r"^(?:conflict ticks|ticks \(--from-tick\)) (\d+)-(\d+): (\d+) ticks in ([\d.]+) s, ([\d.]+) ticks a "
                         r"second; tick to tick: median ([\d.]+) s, longest ([\d.]+) s$", re.M)
BENCH_FPS = re.compile(r"^frames (\d+)-(\d+) \(the \[fps\] lines in that span\): ([\d.]+) frames a second over ([\d.]+) s$", re.M)
# what the record compares, on against off: the battle load (tick 0 to the first frame), the last tick's time from
# live.exe's start, ticks a second and frames a second from FROM_TICK to the last tick
FIGURES = ("load_s", "last_tick_s", "ticks_per_s", "fps")


def default_off(root: Path = ROOT) -> set[int]:
    """live_main.c's g_native_default_off: the admitted stand-ins live.exe leaves off unless --native-on names them."""
    m = DEFAULT_OFF.search((root / "port" / "lifted_live" / "live_main.c").read_text(encoding="utf-8"))
    if m is None:
        raise SystemExit("port/lifted_live/live_main.c: no g_native_default_off[] = {...}")
    return {int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]+)", m.group(1))}


def measure_order(pairs: int) -> list[tuple[str, int]]:
    """(side, pair) of the runs in their order: on/off, off/on, on/off, ..., so a drift over the hold falls on both."""
    out = []
    for k in range(1, pairs + 1):
        out += [("on", k), ("off", k)] if k % 2 else [("off", k), ("on", k)]
    return out


def measure_label(entry: int, side: str, k: int) -> str:
    return f"measure_{hexa(entry)}_{side}_{k}"


def measure_args(entry: int, side: str, off_by_default: bool) -> list[str]:
    """battle_ticks.py run's arguments for a side: off skips the stand-in, on runs it as live.exe does by default
    (named with --native-on when it is off by default); the other stand-ins as by default on both."""
    if side == "off":
        return ["--live-args", f"--native-skip {hexa(entry)}"]
    return ["--live-args", f"--native-on {hexa(entry)}"] if off_by_default else []


def bench_figures(text: str) -> dict:
    """battle_ticks.py bench's figures from its lines (None where a line is missing)."""
    out = dict.fromkeys(("tick0_s", "first_frame_s", "last_tick", "last_tick_s", "load_s", "from_tick", "ticks", "span_s",
                         "ticks_per_s", "tick_median_s", "tick_longest_s", "frames", "fps", "fps_span_s"))
    m = BENCH_TIMES.search(text)
    if m:
        out.update(tick0_s=float(m.group(1)), first_frame_s=float(m.group(2)), last_tick=int(m.group(3)),
                   last_tick_s=float(m.group(4)), load_s=round(float(m.group(2)) - float(m.group(1)), 1))
    m = BENCH_TICKS.search(text)
    if m:
        out.update(from_tick=int(m.group(1)), ticks=int(m.group(3)), span_s=float(m.group(4)), ticks_per_s=float(m.group(5)),
                   tick_median_s=float(m.group(6)), tick_longest_s=float(m.group(7)))
    m = BENCH_FPS.search(text)
    if m:
        out.update(frames=int(m.group(2)) - int(m.group(1)), fps=float(m.group(3)), fps_span_s=float(m.group(4)))
    return out


def measure_run(run_dir: Path) -> dict:
    """One run: its summary.json, live.exe's report lines and battle_ticks.py bench's figures."""
    import battle_ticks  # noqa: PLC0415
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8")) if (run_dir / "summary.json").is_file() else {}
    text = (run_dir / "run.txt").read_text(encoding="utf-8", errors="replace") if (run_dir / "run.txt").is_file() else ""
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        code = battle_ticks.bench(argparse.Namespace(dir=str(run_dir), from_tick=FROM_TICK)) if summary else None
    looks = LOOKS.search(summary.get("foreground") or "")
    presented = PRESENTED_LINE.findall(text)
    skipped = SKIPPED_LINE.findall(text)
    return {"run": str(run_dir), **{k: summary.get(k) for k in (
        "verdict", "clean", "exit_code", "seconds", "tick_logs", "desync", "display_mode_changed", "live_slot",
        "live_exe_sha256", "lifted_dll_sha256", "source_commit", "source_changed", "started_at", "foreground")},
        "in_front": [int(looks.group(1)), int(looks.group(2))] if looks else None,
        "presented": int(presented[-1][0]) if presented else None, "occluded": int(presented[-1][1]) if presented else None,
        "native": run_lines(run_dir)["native"], "skipped": skipped[-1].split() if skipped else [],
        "bench_exit": code, **bench_figures(printed.getvalue())}


def spread(values: list) -> dict:
    known = [v for v in values if v is not None]
    if not known or len(known) != len(values):
        return {"values": values, "mean": None, "min": None, "max": None}
    return {"values": values, "mean": round(sum(known) / len(known), 3), "min": min(known), "max": max(known)}


def window_of(runs: list[dict]) -> str:
    looks = [r.get("in_front") for r in runs]
    if not looks or any(x is None or not x[1] for x in looks):
        return "not looked at in every run"
    if all(x[0] == x[1] for x in looks):
        return "in front at every look of every run"
    if all(x[0] == 0 for x in looks):
        return "behind another window at every look of every run"
    return "in front at some looks and behind at others"


def measure_record(entry: int, off_by_default: bool, runs: list[tuple[str, int, Path]]) -> dict:
    """measure's record from the runs' folders (side, pair, folder), in their order; ticks against the first run's."""
    import battle_ticks  # noqa: PLC0415
    rows = [{"side": side, "pair": k, **measure_run(run_dir)} for side, k, run_dir in runs]
    first = runs[0][2] / "ticks"
    base, base_conditions = battle_ticks.load(first), battle_ticks.conditions(first)
    for row, (_, _, run_dir) in zip(rows, runs):
        t = battle_ticks.compared(base, battle_ticks.load(run_dir / "ticks"))
        different, unrecorded, _ = battle_ticks.condition_differences(base_conditions, battle_ticks.conditions(run_dir / "ticks"))
        row["ticks"] = {k: t.get(k) for k in ("a", "b", "both", "identical", "differing", "first_difference")}
        row["conditions"] = {"same": not different and not unrecorded, "different": different, "not_recorded": unrecorded}
    sides = {side: {f: spread([r.get(f) for r in rows if r["side"] == side]) for f in FIGURES} for side in ("on", "off")}
    effect = {}
    for f in FIGURES:
        on, off = sides["on"][f]["mean"], sides["off"][f]["mean"]
        effect[f] = None if on is None or off is None else {"on_minus_off": round(on - off, 3),
                                                             "on_over_off": round(on / off, 4) if off else None}
    record = {"written": datetime.datetime.now().isoformat(timespec="seconds"), "tool": "scripts/lift/verify_native.py measure",
              "entry": hexa(entry), "core": CORES.get(entry), "default": "off" if off_by_default else "on",
              "sources": sources(entry), "replay": {"path": str(REPLAY), "sha256": REPLAY_SHA256, "ticks": TICKS},
              "from_tick": FROM_TICK, "pairs": max((k for _, k, _ in runs), default=0),
              "order": [f"{side} {k}" for side, k, _ in runs],
              "build": {k: rows[0].get(k) for k in ("lifted_dll_sha256", "live_exe_sha256", "source_commit", "source_changed")},
              "window": window_of(rows), "sides": sides, "effect": effect, "runs": rows}
    record["problems"] = measure_problems(record)
    return record


def measure_problems(r: dict) -> list[str]:
    """measure's rules over its record (the module text)."""
    out = []
    runs, entry = r.get("runs") or [], r.get("entry")
    for side in ("on", "off"):
        if not any(x.get("side") == side for x in runs):
            out.append(f"no {side} run")
    for x in runs:
        name = f"{x.get('side')} run {x.get('pair')}"
        t, native = x.get("ticks") or {}, x.get("native") or {}
        if not x.get("clean") or x.get("desync"):
            out.append(f"{name}: verdict {x.get('verdict')}, clean {x.get('clean')}, desync {x.get('desync')}")
        if not (t.get("a") == t.get("b") == t.get("both") == t.get("identical") == TICKS) or t.get("differing"):
            out.append(f"{name}: {t.get('identical')} of its {t.get('b')} ticks identical with the first run's {t.get('a')} (of {TICKS})")
        if not (x.get("conditions") or {}).get("same"):
            out.append(f"{name}: conditions not the first run's or not recorded: "
                       + "; ".join((x.get("conditions") or {}).get("different", []) + (x.get("conditions") or {}).get("not_recorded", [])))
        if x.get("live_slot") != "exclusive":
            out.append(f"{name}: live-run slot {x.get('live_slot')}, not the machine to itself")
        if x.get("display_mode_changed") is None or x.get("display_mode_changed"):  # "" when the mode stayed
            out.append(f"{name}: display mode changed: {x.get('display_mode_changed') or 'not recorded'}")
        if x.get("occluded") != 0:
            out.append(f"{name}: {x.get('occluded')} of {x.get('presented')} Presents answered DXGI_STATUS_OCCLUDED")
        if native.get("mode") != "on":
            out.append(f"{name}: live.exe reports the stand-ins {native.get('mode')}")
        ran = (native.get(entry) or {}).get("ran")
        if x.get("side") == "on" and not ran:
            out.append(f"{name}: {entry} never ran natively")
        if x.get("side") == "off" and (ran or entry not in x.get("skipped", [])):
            out.append(f"{name}: {entry} ran natively {ran} times, skipped {' '.join(x.get('skipped', [])) or 'none'}")
        for f in FIGURES:
            if x.get(f) is None:
                out.append(f"{name}: no {f} from battle_ticks.py bench (exit {x.get('bench_exit')})")
    for key in ("lifted_dll_sha256", "live_exe_sha256"):
        if len({x.get(key) for x in runs}) > 1:
            out.append(f"the runs are of different builds ({key})")
    if r.get("window") not in ("in front at every look of every run", "behind another window at every look of every run"):
        out.append(f"window {r.get('window')}: " + ", ".join(f"{x.get('side')} {x.get('pair')} in front at "
                                                             f"{(x.get('in_front') or ['?', '?'])[0]} of {(x.get('in_front') or ['?', '?'])[1]}"
                                                             for x in runs))
    return out


def effect_text(m: dict) -> str:
    """A measured block in one line."""
    s, e = m.get("sides") or {}, m.get("effect") or {}

    def pair(f: str, unit: str, fmt: str) -> str:
        on, off = (s.get("on") or {}).get(f, {}).get("mean"), (s.get("off") or {}).get(f, {}).get("mean")
        if on is None or off is None:
            return f"{f} not measured"
        d = e.get(f) or {}
        return f"{on:{fmt}}{unit} on, {off:{fmt}}{unit} off ({d.get('on_minus_off'):+{fmt}}{unit}, x{d.get('on_over_off')})"
    return (f"{m.get('default')} by default; means of {m.get('pairs')} pairs, window {m.get('window')}: battle load "
            f"{pair('load_s', ' s', '.1f')}; last tick at {pair('last_tick_s', ' s', '.1f')}; ticks {m.get('from_tick')}-{TICKS - 1} "
            f"{pair('ticks_per_s', '/s', '.3f')}; frames {pair('fps', '/s', '.2f')}; lifted.dll "
            f"{str((m.get('build') or {}).get('lifted_dll_sha256'))[:8]}")


def measured_lines(measured: dict | None, admitted: dict, root: Path = ROOT) -> tuple[list[str], list[str]]:
    """check's lines for port/native/measured.json and its failures: a measured stand-in that is not admitted."""
    if measured is None:
        return [f"NOT CHECKED: no measured effect ({MEASURED.relative_to(ROOT).as_posix()}: verify_native.py measure ENTRY)"], []
    lines, failed = [], []
    entries = {f["entry"]: f for f in admitted.get("functions", [])}
    off = {hexa(e) for e in default_off(root)}
    for m in measured.get("functions", []):
        e = m.get("entry")
        if e not in entries:
            failed.append(f"{e}: measured ({MEASURED.name}) but not admitted")
            continue
        lines.append(f"measured {e}: {effect_text(m)}")
        if m.get("sources") != entries[e].get("sources"):
            lines.append(f"NOT CHECKED: {e}'s measured effect is of other sources than its admission (verify_native.py measure {e})")
        if (e in off) != (m.get("default") == "off"):
            lines.append(f"NOT CHECKED: {e} was measured {m.get('default')} by default and is "
                         f"{'off' if e in off else 'on'} by default now (verify_native.py measure {e})")
    return lines, failed


def cmd_measure(args) -> int:
    entry = int(args.entry, 16)
    if entry not in native_entries():
        print(f"measure: {hexa(entry)} is not a stand-in (live_ops.NATIVE)")
        return 2
    admitted = json.loads(ADMITTED.read_text(encoding="utf-8")) if ADMITTED.is_file() else {}
    block = next((f for f in admitted.get("functions", []) if f.get("entry") == hexa(entry)), None)
    if block is None or block.get("sources") != sources(entry):
        print(f"measure: {hexa(entry)} is not admitted with these sources (verify_native.py replay, then admit)")
        return 2
    off_by_default = entry in default_off()
    runs = [(side, k, BATTLE_OUT / measure_label(entry, side, k)) for side, k in measure_order(args.pairs)]
    if not args.no_run:
        if not REPLAY.is_file() or file_sha256(REPLAY) != REPLAY_SHA256:
            print(f"measure: {REPLAY} is not the Pydna replay ({REPLAY_SHA256})")
            return 2
        import live_lock  # noqa: PLC0415
        py = sys.executable
        try:
            with live_lock.checkout_lock("verify_native.py measure", timeout=args.lock_wait):
                code = subprocess.run([py, str(LIFT / "build_live.py")], cwd=ROOT).returncode  # under this checkout's lock
                if code:
                    print(f"measure: build_live.py exit code {code}")
                    return 2
                for _, _, run_dir in runs:  # a run that does not come leaves no folder of an earlier measure behind
                    shutil.rmtree(run_dir, ignore_errors=True)
                # every run under one hold of every slot: the pairs alternate with nothing else on the machine
                with live_lock.acquire("verify_native.py measure", timeout=args.lock_wait):
                    for side, k, run_dir in runs:
                        cmd = [py, str(LIFT / "battle_ticks.py"), "run", run_dir.name, "--replay", str(REPLAY), "--ticks", str(TICKS),
                               "--limit", str(args.limit), "--report", "--exclusive", *measure_args(entry, side, off_by_default)]
                        print("measure: " + " ".join(cmd[1:]), flush=True)
                        code = subprocess.run(cmd, cwd=ROOT).returncode
                        print(f"measure: {run_dir.name} exit code {code}", flush=True)
                        if code:
                            break
        except TimeoutError as error:
            print(f"measure: not run: {error}")
            return 3
    missing = [run_dir.name for _, _, run_dir in runs if not (run_dir / "summary.json").is_file()]
    if missing:
        print(f"measure: no run {', '.join(missing)}: nothing written")
        return 1
    record = measure_record(entry, off_by_default, runs)
    if sources(entry) != record["sources"] or (entry in default_off()) != off_by_default:
        record["problems"].append("the stand-in's sources or its default changed during the runs")
    OUT.mkdir(parents=True, exist_ok=True)
    raw = OUT / f"measure_{hexa(entry)}.json"
    raw.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    for row in record["runs"]:
        print(f"  {row['side']:3} {row['pair']}: load {row.get('load_s')} s, last tick at {row.get('last_tick_s')} s, ticks "
              f"{row.get('ticks_per_s')}/s, frames {row.get('fps')}/s, in front at {row.get('in_front')}, "
              f"{hexa(entry)} ran {((row.get('native') or {}).get(hexa(entry)) or {}).get('ran')}")
    print(f"measured {hexa(entry)}: {effect_text(record)}")
    for problem in record["problems"]:
        print(f"  PROBLEM: {problem}")
    print(f"written {raw}")
    if record["problems"]:
        print(f"measure: {MEASURED.relative_to(ROOT).as_posix()} not written")
        return 1
    import run_archive  # noqa: PLC0415
    for row in record["runs"]:  # each run's log kept outside the checkout (run_archive.py), named in the record
        summary = json.loads((Path(row["run"]) / "summary.json").read_text(encoding="utf-8"))
        row["kept"] = str(run_archive.keep(
            Path(row["run"]) / "run.txt", run_archive.DEFAULT_ROOT, ROOT,
            f"run: {subprocess.list2cmdline(summary.get('command') or [])}\nrecorded by: verify_native.py measure {hexa(entry)} "
            f"(the {row['side']} run of pair {row['pair']})",
            {"live.exe": row.get("live_exe_sha256"), "lifted.dll": row.get("lifted_dll_sha256")}))
        print(f"  {row['side']:3} {row['pair']}: log kept in {row['kept']}")
    measured = json.loads(MEASURED.read_text(encoding="utf-8")) if MEASURED.is_file() else {}
    block = {k: v for k, v in record.items() if k not in ("problems", "written", "tool")}
    block["written"] = record["written"]
    functions = sorted([f for f in measured.get("functions", []) if f.get("entry") != hexa(entry)] + [block], key=lambda f: f["entry"])
    rules = __doc__.split("\nmeasure  ", 1)[1].split("\n\n")[0]
    MEASURED.write_text(json.dumps({"tool": "scripts/lift/verify_native.py measure", "rules": "measure  " + rules.strip(),
                                    "functions": functions}, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"written {MEASURED.relative_to(ROOT).as_posix()}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("replay", help="(d): the Pydna replay with the stand-ins off (recording calls) and on")
    r.add_argument("--lock-wait", type=float, default=None, metavar="SECONDS", help="for the build and each run")
    r.add_argument("--limit", type=int, default=LIMIT, help=f"seconds a run may take (default {LIMIT})")
    r.add_argument("--no-run", action="store_true", help="write the record from the runs already on disk")
    a = sub.add_parser("admit", help="(a)-(c) now and (d)'s record: writes port/native/admitted.json")
    a.add_argument("--iterations", type=int, default=20000, help="randomised calls per stand-in and harness (default 20000)")
    c = sub.add_parser("check", help="admitted.json against this checkout")
    c.add_argument("--quick", action="store_true", help="only what needs neither the game image nor the built tier")
    m = sub.add_parser("measure", help="an admitted stand-in's speed effect, on against --native-skip: port/native/measured.json")
    m.add_argument("entry", help="the stand-in's entry, hex (e.g. 1018ce70)")
    m.add_argument("--pairs", type=int, default=PAIRS, help=f"pairs of runs, on and off (default {PAIRS})")
    m.add_argument("--lock-wait", type=float, default=None, metavar="SECONDS", help="for this checkout's lock and the slots")
    m.add_argument("--limit", type=int, default=LIMIT, help=f"seconds a run may take (default {LIMIT})")
    m.add_argument("--no-run", action="store_true", help="write the record from the runs already on disk")
    args = ap.parse_args(argv)
    return {"replay": cmd_replay, "admit": cmd_admit, "check": cmd_check, "measure": cmd_measure}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
