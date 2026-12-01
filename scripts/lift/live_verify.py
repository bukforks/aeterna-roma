"""Differential tests of the code the live build runs beyond what the inventory ledger tests.

driver.py verifies the trial tier's C of the inventory functions, compiled /Od
(port/lifted/ledger_part*.tsv). build_live.py links more than that into
lifted.dll. This script tests it with the same harness and rules
(batch_verify.verify_batch, tests/lift_ref; docs/lifted_tier.md, "Live build"):

extra      the functions of port/lifted_live/extra_functions.tsv, which have no
           inventory row: verified like inventory functions (first trials, second
           round, extra trials, directed search).
hot        the functions of port/lifted_live/hot_functions.tsv in the form the
           live build compiles: lifted with live_ops.fast_sse() and built with
           build_live.LIVE_GEN_CFLAGS (/O2) against port/lifted_live/fast_inc/lift_rt.h
           and live_sse.h. Each runs the trials its ledger row stands on (its seeds
           and the trials listed for it); nothing is explored, because fast_inc's
           inline paths do not report to the exploration hooks.
ledger     writes port/lifted/live_extra_ledger.tsv, live_extra_trials.tsv,
           live_hot_ledger.tsv and live_manifest.json. The inventory ledger and its
           manifest are not touched.
coverage   splits the lifted processor time of a profiled live run by what tests the
           code that ran (port/lifted_live/startup_profile.tsv unless --samples).

    python scripts/lift/live_verify.py extra [--workers N]
    python scripts/lift/live_verify.py hot
    python scripts/lift/live_verify.py ledger
    python scripts/lift/live_verify.py coverage [--samples generated/lifted/live_profile/samples.tsv --write-profile]

A hot function that build_live.py lifts with live_ops.atomic() forms (LOCK-prefixed
instructions, XCHG with memory, VEX, calls to the inlined leafs) is checked without
them, as the trial tier lifts those instructions: the atomic and VEX forms call
live_rt.c helpers that assume the live build's contiguous guest memory, and an
inlined call is no call event, which the trial model stubs. Its row says so
(`form` no-atomic).
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import contextlib
import csv
import hashlib
import json
import sys
import time
from dataclasses import asdict, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import batch_verify as bv  # noqa: E402
import build_batch  # noqa: E402
import build_live  # noqa: E402
import driver  # noqa: E402
import lifter  # noqa: E402
import live_extra  # noqa: E402
import live_ops  # noqa: E402
import toolchain  # noqa: E402
from image import GENERATED, ROOT, function_index, load_functions  # noqa: E402
from meta import build_meta, parse_trial_token  # noqa: E402

LIVE_BATCHES = GENERATED / "live_batches"
LEDGER_DIR = driver.LEDGER_DIR
MANIFEST = LEDGER_DIR / "live_manifest.json"
EXTRA_LEDGER, EXTRA_TRIALS, HOT_LEDGER = "live_extra_ledger.tsv", "live_extra_trials.tsv", "live_hot_ledger.tsv"
EXTRA_TABLE = "port/lifted_live/extra_functions.tsv"
HOT_LIST = "port/lifted_live/hot_functions.tsv"
PROFILE = ROOT / "port" / "lifted_live" / "startup_profile.tsv"
EXTRA_COLUMNS = ("address", "body_ranges", "found_by", "bytes_sha256", "lift_sha256", "live_form", "status", "mode",
                 "trials", "matched", "insn_total", "insn_covered", "extra", "insn_static", "insn_covered_static", "note")
HOT_COLUMNS = ("address", "source", "form", "live_sha256", "checked_sha256", "status", "mode", "trials", "matched",
               "insn_total", "insn_covered", "ledger_insn_covered", "extra", "note")
# What the hot check builds with besides the tier's own tools; its batches are reused while these are unchanged.
HOT_SOURCES = ("port/lifted_live/fast_inc/lift_rt.h", "port/lifted_live/live_sse.h", "scripts/lift/live_ops.py")
# build_live.compile_core's flags for core/live_hot_NN.c. The shards include live_sse.h after batch.h; here the two
# headers are forced in that order, and batch.h's own include of "lift_rt.h" then finds fast_inc's first.
HOT_CFLAGS = [*build_live.LIVE_GEN_CFLAGS, f"/I{build_live.FAST_INC}", f"/I{build_live.LIVE_DIR}",
              "/FIlift_rt.h", "/FIlive_sse.h"]


def ranges_text(fn) -> str:
    """Body ranges as extra_functions.tsv writes them."""
    return ";".join(f"{lo:08x}-{hi - 1:08x}" for lo, hi in fn.ranges)


def hot_sources() -> dict[str, str]:
    out = {name: bv._file_digest(ROOT / name) for name in HOT_SOURCES}
    out["LIVE_GEN_CFLAGS"] = " ".join(build_live.LIVE_GEN_CFLAGS)
    return out


def hot_digest() -> str:
    return hashlib.sha256(json.dumps(hot_sources(), sort_keys=True).encode()).hexdigest()


# ---- the two forms of a hot function ------------------------------------------------------


def checked_form(meta):
    """What the hot check compiles: the live build's lifting without live_ops.atomic() (see the module text)."""
    with live_ops.fast_sse():
        return lifter.lift_function(meta)


def live_form(meta):
    """What build_live.write_extra compiles for a hot function."""
    with live_ops.atomic(), live_ops.fast_sse():
        return lifter.lift_function(meta)


def atomic_text(meta) -> str:
    """What build_live.write_extra compiles for a cold extra or an inventory override."""
    with live_ops.atomic():
        return lifter.lift_function(meta).code


@contextlib.contextmanager
def installed(fns, hot: bool):
    """In a worker: verify_batch finds these functions (extras have no inventory row) and, for the hot check,
    lifts and compiles them in the live build's hot form. The runtime the runner links stays the trial tier's."""
    index = {f.addr: f for f in fns}
    saved = (bv.function_index, build_batch.lift_function, toolchain.GENERATED_CFLAGS)
    bv.function_index = lambda: index
    if hot:
        build_batch.lift_function = checked_form
        toolchain.GENERATED_CFLAGS = HOT_CFLAGS
    try:
        yield
    finally:
        bv.function_index, build_batch.lift_function, toolchain.GENERATED_CFLAGS = saved


# ---- batches ----------------------------------------------------------------------------


def _worker(task):
    kind, name, fns, out_dir, params, key, tools, keep, named, digest = task
    with installed(fns, kind == "hot"):
        result = bv.verify_batch(name, [f.addr for f in fns], Path(out_dir), params, key, tools, keep=keep,
                                 recorded=named)
    result.update(kind=kind, bodies={f"{f.addr:08x}": ranges_text(f) for f in fns}, hot_sources=digest)
    bv._write(Path(out_dir) / bv.RESULT_NAME, json.dumps(result, indent=1) + "\n")
    return result


def run(kind: str, fns: list, params: bv.Params, tools: str, args, recorded: dict | None = None) -> list[dict]:
    """Verifies fns in batches of args.batch_size. Returns every error-free result, reused or new."""
    digest = hot_digest() if kind == "hot" else ""
    tasks, done = [], []
    for n in range(0, len(fns), args.batch_size):
        chunk = fns[n:n + args.batch_size]
        entries = [f.addr for f in chunk]
        named = {e: recorded.get(e, []) for e in entries} if recorded is not None else None
        # The tier's tool hash, plus what decides the result here and is not part of it: the body ranges
        # of an extra function and the hot form's sources.
        keyed = "\n".join([tools, kind, digest] + [f"{f.addr:08x} {ranges_text(f)}" for f in chunk])
        key = bv.batch_key(hashlib.sha256(keyed.encode()).hexdigest(), entries, params, named)
        out_dir = LIVE_BATCHES / f"{kind}-{key[:16]}"
        previous = out_dir / bv.RESULT_NAME
        if previous.exists() and not args.force:
            try:
                result = json.loads(previous.read_text(encoding="ascii"))
            except ValueError:
                result = {}
            if result.get("key") == key and result.get("kind") == kind and not result.get("error"):
                done.append(result)
                continue
        tasks.append((kind, f"{kind} {entries[0]:08x}+{len(entries)}", chunk, str(out_dir), params, key, tools,
                      args.keep, named, digest))
    print(f"{kind}: {len(fns)} functions in {len(tasks) + len(done)} batches; {len(done)} already finished, "
          f"{len(tasks)} to run with {args.workers} workers", flush=True)
    fresh = []
    if tasks:
        with concurrent.futures.ProcessPoolExecutor(max_workers=min(args.workers, len(tasks))) as pool:
            for k, future in enumerate(concurrent.futures.as_completed([pool.submit(_worker, t) for t in tasks]), 1):
                result = future.result()
                fresh.append(result)
                counts = collections.Counter(row["status"] for row in result["functions"])
                state = result["error"] or ", ".join(f"{s} {counts[s]}" for s in driver.STATUSES if counts[s])
                print(f"[{k}/{len(tasks)}] {result['name']} {result['timings']['total']:.1f}s: {state}", flush=True)
    for r in fresh:
        if r["error"]:
            print(f"batch {r['name']} failed: {r['error'][:600]}", file=sys.stderr)
    return [r for r in done + fresh if not r["error"]]


def current_rows(kind: str, tools: str, params: bv.Params, retry_seeds: int, fns: list) -> dict[int, dict]:
    """The rows of fns in the batch results of the current tools, parameters and, for an extra function, body.
    A row carries the seeds its batch ran with (driver.rows_by_address)."""
    wanted = [asdict(p) for p in (params, driver.retry_params(params, retry_seeds)) if p is not None]
    digest = hot_digest() if kind == "hot" else ""
    bodies = {f"{f.addr:08x}": ranges_text(f) for f in fns}
    results = []
    for path in LIVE_BATCHES.glob(f"{kind}-*/{bv.RESULT_NAME}"):
        try:
            result = json.loads(path.read_text(encoding="ascii"))
        except (OSError, ValueError):
            continue
        if (result.get("kind") != kind or result.get("tool_hash") != tools or result.get("params") not in wanted
                or result.get("error") or result.get("hot_sources") != digest):
            continue
        result["functions"] = [row for row in result["functions"]
                               if result["bodies"].get(row["address"]) == bodies.get(row["address"])]
        results.append(result)
    return driver.rows_by_address(driver.merge_order(results))


def trial_tokens(row: dict) -> list[str]:
    """The trials behind a row besides the first ones, in the order `driver.py ledger` lists them."""
    tokens = [token for kind in ("extra", "search") for token in row.get(kind, {}).get("used", ())]
    return tokens + [token for kind in ("extra", "search") for token in row.get(kind, {}).get("mismatched", ())]


def tier_tools() -> str:
    driver.prepare_tools()
    return bv.tool_hash(driver.image_sha256())


def print_rows(kind: str, rows: dict[int, dict], fns: list) -> None:
    status = collections.Counter(rows[f.addr]["status"] if f.addr in rows else "untested" for f in fns)
    verified = [rows[f.addr] for f in fns if f.addr in rows and rows[f.addr]["status"] == "verified"]
    total = sum(rows[f.addr]["insn_total"] for f in fns if f.addr in rows)
    covered = sum(r["insn_covered"] for r in verified)
    print(f"{kind}: {len(fns)} functions: " + ", ".join(f"{s} {status[s]}" for s in driver.STATUSES if status[s])
          + f"; instructions reached by matching trials of verified functions {covered} of {total}, "
          f"{sum(r['insn_covered'] == r['insn_total'] for r in verified)} functions in full")


def only(args, fns: list) -> list:
    """fns, or those of them --entries names."""
    if not args.entries:
        return fns
    named = {int(e, 16) for e in args.entries}
    return [f for f in fns if f.addr in named]


def cmd_extra(args) -> int:
    fns = only(args, live_extra.load_extra())
    clash = [f.addr for f in fns if f.addr in function_index()]
    if clash:
        raise SystemExit("extra functions that are inventory entries: " + " ".join(f"{e:08x}" for e in clash[:20]))
    params = driver.params_of(args)
    tools = tier_tools()
    LIVE_BATCHES.mkdir(parents=True, exist_ok=True)
    results = run("extra", fns, params, tools, args)
    again = driver.retry_params(params, args.retry_seeds)
    rows = driver.rows_by_address(driver.merge_order(results))
    short = [f for f in fns if rows.get(f.addr, {}).get("status") == "uncomparable"]
    if again is not None and short:
        print(f"second round with {again.seeds} seeds for {len(short)} functions short of comparable trials",
              flush=True)
        run("extra", short, again, tools, args)
    print_rows("extra", current_rows("extra", tools, params, args.retry_seeds, fns), fns)
    return 0


def read_ledger(name: str) -> dict[int, dict]:
    with open(LEDGER_DIR / name, newline="", encoding="ascii") as fh:
        return {int(r["address"], 16): r for r in csv.DictReader(fh, delimiter="\t")}


def ledger_rows() -> dict[int, dict]:
    """The inventory ledger's rows by entry."""
    return {**read_ledger("ledger_part1.tsv"), **read_ledger("ledger_part2.tsv")}


def hot_plan(tools: str, params: bv.Params, retry_seeds: int):
    """(hot functions, {entry: verified /Od row}, {entry: recorded trials}, {entry: seeds}) for the hot check:
    an inventory function's row is its ledger row, an extra function's the current extra result."""
    index = function_index()
    extras = {f.addr: f for f in live_extra.load_extra()}
    hot = sorted(build_live.load_hot())
    missing = [e for e in hot if e not in index and e not in extras]
    if missing:
        raise SystemExit("hot functions that are not lifted: " + " ".join(f"{e:08x}" for e in missing[:20]))
    fns = [index.get(e) or extras[e] for e in hot]
    inventory = ledger_rows()
    recorded = driver.read_recorded()
    extra_rows = current_rows("extra", tools, params, retry_seeds, [extras[e] for e in hot if e in extras])
    base, seeds = {}, {}
    for e in hot:
        if e in index:
            row = inventory[e]
            base[e] = {"status": row["status"], "insn_covered": int(row["insn_covered"])}
            seeds[e] = retry_seeds if row["note"].startswith(f"{retry_seeds} seeds") else params.seeds
        elif e in extra_rows:
            row = extra_rows[e]
            base[e] = {"status": row["status"], "insn_covered": row["insn_covered"]}
            seeds[e] = row["seeds"]
            recorded[e] = [parse_trial_token(t) for t in trial_tokens(row)]
    return fns, base, recorded, seeds


def cmd_hot(args) -> int:
    params = driver.params_of(args)
    tools = tier_tools()
    fns, base, recorded, seeds = hot_plan(tools, params, args.retry_seeds)
    fns = only(args, fns)
    LIVE_BATCHES.mkdir(parents=True, exist_ok=True)
    skipped = [f for f in fns if base.get(f.addr, {}).get("status") != "verified"]
    if skipped:
        print("not checked, their /Od form is not verified: " + " ".join(f"{f.addr:08x}" for f in skipped))
    for n in sorted({seeds[f.addr] for f in fns if f not in skipped}):
        chosen = [f for f in fns if f not in skipped and seeds[f.addr] == n]
        run("hot", chosen, replace(params, seeds=n), tools, args, recorded)
    rows = current_rows("hot", tools, params, args.retry_seeds, fns)
    print_rows("hot", rows, fns)
    same = sum(1 for f in fns if f.addr in rows and rows[f.addr]["insn_covered"] == base[f.addr]["insn_covered"])
    print(f"hot: {same} of {len(fns)} reach the instructions their /Od row reaches")
    return 0


# ---- ledger ------------------------------------------------------------------------------


def _write_tsv(name: str, columns, lines: list[str]) -> dict:
    text = "\t".join(columns) + "\n" + "".join(line + "\n" for line in lines)
    (LEDGER_DIR / name).write_text(text, encoding="ascii", newline="\n")
    return {"rows": len(lines), "sha256": hashlib.sha256(text.encode("ascii")).hexdigest()}


def _fields(row: dict | None, params: bv.Params) -> tuple[list[str], str]:
    """status .. insn_covered_static and the note of a batch row (driver.cmd_ledger's rules)."""
    if row is None:
        return ["untested", "", "0", "0", "0", "0", "0", "0", "0"], ""
    note = " ".join(row["note"].split())
    if row["seeds"] != params.seeds:
        note = "; ".join(filter(None, [f"{row['seeds']} seeds", note]))
    return [row["status"], row["mode"], str(row["trials"]), str(row["matched"]), str(row["insn_total"]),
            str(row["insn_covered"]), str(len(trial_tokens(row))), str(row.get("insn_static", row["insn_total"])),
            str(row.get("insn_covered_static", row["insn_covered"]))], note


def _totals(rows: list[dict]) -> dict:
    """Counts over ledger rows given as dicts of EXTRA_COLUMNS or HOT_COLUMNS."""
    verified = [r for r in rows if r["status"] == "verified"]
    return {"status_counts": {s: sum(1 for r in rows if r["status"] == s) for s in driver.STATUSES},
            "verified_trials": {"comparable": sum(int(r["trials"]) for r in verified),
                                "matched": sum(int(r["matched"]) for r in verified)},
            "instructions": {"total": sum(int(r["insn_total"]) for r in rows),
                             "covered_in_verified": sum(int(r["insn_covered"]) for r in verified),
                             "verified_functions_fully_covered": sum(r["insn_covered"] == r["insn_total"]
                                                                     for r in verified)}}


def cmd_ledger(args) -> int:
    params = driver.params_of(args)
    tools = tier_tools()
    extras = live_extra.load_extra()
    table = live_extra.load_rows()
    hot = build_live.load_hot()
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)

    rows = current_rows("extra", tools, params, args.retry_seeds, extras)
    lines, named, as_dicts = [], [], []
    forms = collections.Counter()
    for fn in extras:
        row = rows.get(fn.addr)
        fields, note = _fields(row, params)
        if row is None:
            form = "-"
        elif fn.addr in hot:
            form = "hot"
        else:
            same = hashlib.sha256(atomic_text(build_meta(fn)).encode("ascii")).hexdigest() == row["lift_sha256"]
            form = "same" if same else "atomic"
        forms[form] += 1
        tokens = trial_tokens(row) if row is not None else []
        if tokens:
            named.append(f"{fn.addr:08x}\t" + " ".join(tokens))
        values = [f"{fn.addr:08x}", ranges_text(fn), table[fn.addr][1], fn.sha256, row["lift_sha256"] if row else "",
                  form, *fields, note]
        as_dicts.append(dict(zip(EXTRA_COLUMNS, values)))
        lines.append("\t".join(v or "-" for v in values))
    files = {EXTRA_LEDGER: _write_tsv(EXTRA_LEDGER, EXTRA_COLUMNS, lines),
             EXTRA_TRIALS: _write_tsv(EXTRA_TRIALS, driver.TRIALS_COLUMNS, named)}
    extra_seeds = collections.Counter(str(rows[f.addr]["seeds"]) for f in extras if f.addr in rows)

    fns, base, _, seeds = hot_plan(tools, params, args.retry_seeds)
    hrows = current_rows("hot", tools, params, args.retry_seeds, fns)
    index = function_index()
    lines, hot_dicts = [], []
    for fn in fns:
        row = hrows.get(fn.addr)
        fields, note = _fields(row, params)
        live = hashlib.sha256(live_form(build_meta(fn)).code.encode("ascii")).hexdigest()
        checked = row["lift_sha256"] if row else ""
        form = "-" if row is None else "exact" if checked == live else "no-atomic"
        values = [f"{fn.addr:08x}", "inventory" if fn.addr in index else "extra", form, live, checked,
                  *fields[:6], str(base.get(fn.addr, {}).get("insn_covered", 0)), fields[6], note]
        hot_dicts.append(dict(zip(HOT_COLUMNS, values)))
        lines.append("\t".join(v or "-" for v in values))
    files[HOT_LEDGER] = _write_tsv(HOT_LEDGER, HOT_COLUMNS, lines)

    verified_hot = [r for r in hot_dicts if r["status"] == "verified"]
    manifest = {
        "model_version": driver.model_version(),
        "tool_hash": tools,
        "extra": {"table": EXTRA_TABLE, "table_sha256": bv._file_digest(ROOT / EXTRA_TABLE),
                  "functions": len(extras), **_totals(as_dicts),
                  "live_form": {k: forms[k] for k in ("same", "atomic", "hot", "-")},
                  "functions_by_seeds": dict(sorted(extra_seeds.items())),
                  "trials": {"functions": len(named), "trials": sum(len(line.split("\t")[1].split(" ")) for line in named),
                             "with_overrides": sum(line.count("/") for line in named)}},
        "hot": {"list": HOT_LIST, "list_sha256": bv._file_digest(ROOT / HOT_LIST), "functions": len(fns),
                **_totals(hot_dicts),
                "form": {k: sum(1 for r in hot_dicts if r["form"] == k) for k in ("exact", "no-atomic", "-")},
                "functions_by_seeds": dict(sorted(collections.Counter(str(seeds[f.addr]) for f in fns).items())),
                "reach_what_their_od_row_reaches": sum(r["insn_covered"] == r["ledger_insn_covered"]
                                                       for r in verified_hot),
                "sources": hot_sources()},
        "trial_parameters": {**asdict(params), "second_round_seeds": args.retry_seeds},
        "files": files,
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="ascii", newline="\n")
    for kind in ("extra", "hot"):
        part = manifest[kind]
        print(f"{kind}: " + ", ".join(f"{s} {n}" for s, n in part["status_counts"].items() if n)
              + f"; instructions {part['instructions']['covered_in_verified']} of {part['instructions']['total']}")
    return 0


# ---- coverage of a profiled run ------------------------------------------------------------

# What tested the code a live run executed, best first. "verified" means the code that ran is the C that
# matched the reference on every comparable trial, compiled as it was compiled there.
CLASSES = (
    ("cold verified, reached in full", "cold C that is the verified C; the trials reach every instruction"),
    ("cold verified, reached in part", "cold C that is the verified C; the trials reach some instructions"),
    ("hot /O2 form verified", "hot: the /O2 live form itself matched the reference (live_hot_ledger.tsv)"),
    ("hot /O2 form verified but atomic forms", "hot: as above, with its live_ops.atomic() instructions as in the "
                                               "trial tier"),
    ("hot /O2 form untested", "hot: only the /Od trial form was verified"),
    ("atomic forms untested", "cold with live_ops.atomic() forms: only the trial form was verified"),
    ("native stand-in", "hand-written C (live_ops.NATIVE), compared with the original bytes by check_native.py"),
    ("no differential trials", "an extra function without a verified row"),
)


def read_profile(samples: Path | None) -> tuple[dict[int, int], dict[str, int], list[str]]:
    """({guest entry: cycles in lifted code}, {sample kind: cycles}, provenance lines) of a samples.tsv of
    profile_live.py, or of a per-function profile this script wrote (--write-profile)."""
    cycles: collections.Counter = collections.Counter()
    kinds: collections.Counter = collections.Counter()
    notes = []
    if samples is not None:
        for line in samples.read_text(encoding="utf-8", errors="replace").splitlines():
            fields = line.split("\t")
            if len(fields) not in (5, 7) or not fields[0].isdigit() or not fields[4].isdigit():
                continue  # the "#" lines (the last has five fields), and the line being written when the run was ended
            kinds[fields[2]] += int(fields[4])
            if fields[2] in "GH":
                cycles[int(fields[3], 16)] += int(fields[4])
        return dict(cycles), dict(kinds), notes
    for line in PROFILE.read_text(encoding="ascii").splitlines():
        if line.startswith("# kind\t"):
            _, kind, n = line.split("\t")
            kinds[kind] = int(n)
        elif line.startswith("#"):
            notes.append(line[1:].strip())
        elif not line.startswith("entry"):
            entry, n = line.split("\t")[:2]
            cycles[int(entry, 16)] = int(n)
    return dict(cycles), dict(kinds), notes


def classify_live(use_live_ledgers: bool, extras: list, atomic: set[int],
                  hot: set[int]) -> tuple[dict[int, str], set[int]]:
    """({entry: class} for every function the live build links, the entries whose deciding row's trials reach
    every instruction). atomic: the inventory functions build_live.py lifts again with live_ops.atomic() forms
    (live_ops.scan); a cold extra is lifted that way whatever it holds, so its ledger row says whether that
    changed its C (live_form)."""
    inventory = ledger_rows()
    extra_rows = hot_rows = {}
    if use_live_ledgers and MANIFEST.exists():
        extra_rows, hot_rows = read_ledger(EXTRA_LEDGER), read_ledger(HOT_LEDGER)
    out, full = {}, set()
    for addr, row in [*inventory.items(), *((f.addr, extra_rows.get(f.addr)) for f in extras)]:
        verified = row is not None and row["status"] == "verified"
        if addr in live_ops.NATIVE:
            out[addr] = "native stand-in"
        elif not verified:
            out[addr] = "no differential trials"
        elif addr in hot:
            h = hot_rows.get(addr)
            out[addr] = ("hot /O2 form untested" if h is None or h["status"] != "verified" else
                         "hot /O2 form verified" if h["form"] == "exact" else "hot /O2 form verified but atomic forms")
            row = h or row
        elif addr in atomic if addr in inventory else row["live_form"] != "same":
            out[addr] = "atomic forms untested"
        else:
            out[addr] = ("cold verified, reached in full" if row["insn_covered"] == row["insn_total"]
                         else "cold verified, reached in part")
        if row is not None and row["insn_covered"] == row["insn_total"]:
            full.add(addr)
    return out, full


def write_profile(path: Path, cycles: dict[int, int], kinds: dict[str, int], source: Path, note: str) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(source.stat().st_mtime))
    lines = [f"# per-function lifted processor time of a samples.tsv of scripts/lift/profile_live.py (last written "
             f"{stamp}), summed by live_verify.py coverage --write-profile"] + [f"# {note}"] * bool(note)
    lines += ["# kinds: G lifted code, H helpers it calls, R runner and shims, M elsewhere, W used before a wait the look "
              "found the thread blocked in (where is not seen)"]
    lines += [f"# kind\t{k}\t{kinds[k]}" for k in sorted(kinds)]
    lines += ["entry\tcycles"] + [f"{e:08x}\t{n}" for e, n in sorted(cycles.items(), key=lambda kv: (-kv[1], kv[0]))]
    path.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")


def cmd_coverage(args) -> int:
    cycles, kinds, notes = read_profile(args.samples)
    if args.write_profile:
        if args.samples is None:
            raise SystemExit("--write-profile needs --samples")
        write_profile(PROFILE, cycles, kinds, args.samples, args.note)
    lifted = sum(cycles.values())
    everything = sum(kinds.values()) or lifted
    for note in notes:
        print(note)
    print(f"lifted code {100.0 * lifted / everything:.1f}% of the profiled processor time; {len(cycles)} lifted "
          "functions sampled. Shares below are of the lifted time.")
    hot = build_live.load_hot()
    extras = live_extra.load_extra()
    atomic = set(live_ops.scan(load_functions())[0])
    share = {}
    for label, use in (("inventory ledger only", False), ("with the live ledgers", True)):
        classes, full = classify_live(use, extras, atomic, hot)
        by = collections.Counter()
        fns = collections.Counter()
        for entry, n in cycles.items():
            cls = classes.get(entry, "no differential trials")
            by[cls] += n
            fns[cls] += 1
            by[cls, "full"] += n if entry in full else 0
        share[label] = (by, fns)
    print(f"{'':42s} {'inventory ledger only':>24s} {'with the live ledgers':>24s}")
    for cls, _ in CLASSES:
        cells = [f"{100.0 * by[cls] / max(1, lifted):6.2f}% {fns[cls]:6d} fns" for by, fns in share.values()]
        print(f"{cls:42s} " + " ".join(f"{c:>24s}" for c in cells))
    for label, (by, _) in share.items():
        kept = ("cold verified, reached in full", "cold verified, reached in part", "hot /O2 form verified")
        exact = sum(by[c] for c in kept)
        in_full = sum(by[c, "full"] for c in kept)
        print(f"{label}: the code that ran matched the reference itself for {100.0 * exact / max(1, lifted):.1f}% "
              f"of the lifted time ({100.0 * exact / everything:.1f}% of all processor time; "
              f"{100.0 * in_full / max(1, lifted):.1f}% in functions the trials reach in full); with the hot "
              f"functions checked but their atomic forms "
              f"{100.0 * (exact + by['hot /O2 form verified but atomic forms']) / max(1, lifted):.1f}%")
    print(f"hot functions: {sum(n for e, n in cycles.items() if e in hot) * 100.0 / max(1, lifted):.1f}% of the "
          f"lifted time")
    for cls, text in CLASSES:
        print(f"  {cls}: {text}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    for name, fn, text in (("extra", cmd_extra, "verify the extra functions"),
                           ("hot", cmd_hot, "run the hot functions' /O2 live form on their recorded trials"),
                           ("ledger", cmd_ledger, "write port/lifted/live_*.tsv and live_manifest.json")):
        p = sub.add_parser(name, help=text)
        driver.add_params(p)
        if name != "ledger":
            p.add_argument("--batch-size", type=int, default=400 if name == "extra" else 25,
                           help="functions per batch (default 400 for extra, 25 for hot)")
            p.add_argument("--workers", type=int, default=16, help="batches verified in parallel (default 16)")
            p.add_argument("--force", action="store_true", help="run batches again even when they are finished")
            p.add_argument("--keep", action="store_true", help="keep the generated C, objects and runner of every batch")
            p.add_argument("--entries", nargs="+", metavar="HEX", help="only these functions (a trial run)")
        p.set_defaults(fn=fn)
    cov = sub.add_parser("coverage", help="share of a profiled live run's lifted time by what tests the code")
    cov.add_argument("--samples", type=Path, help="samples.tsv of profile_live.py (default: the committed "
                                                 "port/lifted_live/startup_profile.tsv)")
    cov.add_argument("--write-profile", action="store_true",
                     help="with --samples: store the per-function sums as port/lifted_live/startup_profile.tsv")
    cov.add_argument("--note", default="", help="with --write-profile: a line saying what run the samples are of")
    cov.set_defaults(fn=cmd_coverage)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
