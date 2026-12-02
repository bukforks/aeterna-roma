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

replay   builds (build_live.py), runs (d) and writes generated/lifted/native_check/replay_identity.json; the
         recorded calls go to generated/lifted/native_check/cases.bin and a copy named by its SHA-256 to
         %LOCALAPPDATA%\\aeterna\\native_cases (other checkouts' check finds them there). --no-run writes the record
         from the two runs already on disk. Exit 0 when the ticks are identical.
admit    (a)-(c) now, (d) from replay_identity.json, which must be of this build (lifted.dll's SHA-256) and of
         these sources; writes port/native/admitted.json when every stand-in passes, else exit 1 and nothing written.
check    admitted.json against this checkout: every NATIVE entry admitted, the sources (SHA-256 of the file with LF
         line ends) and ledger rows the admission recorded, its counts. Without --quick also (a)'s build and lifting
         and (b)/(c) on the recorded calls again, when the recorded file is on this machine (else a NOT CHECKED
         line). gate.py's native-admit step. Exit 1 on a failure.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import hashlib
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
    args = ap.parse_args(argv)
    return {"replay": cmd_replay, "admit": cmd_admit, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
