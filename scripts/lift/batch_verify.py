"""Verifies one batch of functions end to end (docs/lifted_tier.md, "Driver and ledger").

verify_batch lifts the functions, builds their runner, runs the reference
debugger and then the runner on the same job file, compares the result lines
and classifies every function. driver.py runs it in a worker pool; everything
that decides a function's status lives here, so this file is part of the hash
that keys finished batches.

Trial comparison:

  comparable  both sides report LM_S_OK
  matched     comparable, and terminal kind, a, b, digest and steps are equal
  excluded    any other status pair (the documented exclusion rules)

The runner is only given the trials the reference finished with LM_S_OK; the
others are excluded whatever the lifted side would report.

Step mode is used twice. A function with fewer than MIN_COMPARABLE comparable
fast trials has all its seeds re-run in step mode. A fast trial that does not
match is re-run in step mode as well: the reference's fast mode has documented
differences from the model (bytes outside the body on the body's own pages),
which step mode does not have. When the step trial of the same seed ends at a
real terminal, not at the step budget, and matches, the fast difference is the
reference's and the trial counts as matched in step mode. Otherwise the
mismatch stands.

Extra trials (docs/lifted_tier.md, "Extra trials") raise the instruction
coverage of a verified function that its first trials do not reach in full.
Many more seeds are run on the lifted side only, a small set of them that adds
coverage is chosen (choose_trials), and exactly those are run on the reference
and compared like every other trial. Only an extra trial that matches counts;
one that does not match makes the function a mismatch. With `recorded` the
exploration is left out and exactly the given trials are run, which is how the
trials named in port/lifted/trials_part*.tsv are run again.
"""
from __future__ import annotations

import collections
import csv
import hashlib
import json
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import build_batch
import search
import toolchain
from flow import Flow, static_reach
from image import ROOT, flat_image_path, function_index
from meta import build_meta, override_id, seed_for, trial_lines, trial_token

FAST, STEP = 0, 1
S_OK, S_TIMEOUT, S_FOREIGN, S_BUDGET, S_UNSUPPORTED, S_HARNESS = range(6)
T_LEAVE, T_FAULT, T_EXC, T_STEP = 1, 2, 3, 4
TERMINAL_NAMES = {T_LEAVE: "leave", T_FAULT: "fault", T_EXC: "exc", T_STEP: "step"}
EXCLUSIONS = {
    ("ref", S_TIMEOUT): "ref_timeout",
    ("ref", S_HARNESS): "ref_harness",
    ("lift", S_FOREIGN): "lift_foreign",
    ("lift", S_BUDGET): "lift_budget",
    ("lift", S_UNSUPPORTED): "lift_unsupported",
    ("lift", S_HARNESS): "lift_harness",
}
MIN_COMPARABLE = 8
RESULT_NAME = "result.json"
EXTRA_ROUNDS = 3        # choose-and-confirm rounds of extra trials per batch
EXTRA_COST_MAX = 4000   # call events + stubbed instructions + pages of an extra trial at most
SEARCH_ROUND_TRIALS = 256  # trials the directed search proposes per function in one round
SEARCH_WINNERS = 8      # proposals of one round a function keeps and searches on from

REF_DIR = ROOT / "generated" / "lifted" / "ref"
REF_DBG = REF_DIR / "ref_dbg.exe"

# Sources whose content decides a batch result. A finished batch is reused only
# while all of them, the image and the contract tables are unchanged.
TOOL_SOURCES = (
    "port/lifted_runtime/lift_model.h",
    "port/lifted_runtime/lift_rt.h",
    "port/lifted_runtime/lift_rt.c",
    "port/lifted_runtime/lift_main.c",
    "tests/lift_ref/ref_dbg.c",
    "tests/lift_ref/ref_child.c",
    "scripts/lift/image.py",
    "scripts/lift/meta.py",
    "scripts/lift/flow.py",
    "scripts/lift/search.py",
    "scripts/lift/lifter.py",
    "scripts/lift/build_batch.py",
    "scripts/lift/build_ref.py",
    "scripts/lift/toolchain.py",
    "scripts/lift/batch_verify.py",
    "scripts/lift/ops/*.py",
)
TOOL_INPUTS = (
    "work/binary_contracts/function_contracts_part1.tsv",
    "work/binary_contracts/function_contracts_part2.tsv",
)
# The columns of the contract tables this tier reads (image.load_functions). The
# other columns change with every handwritten layer and decide nothing here.
TOOL_INPUT_COLUMNS = ("address", "body_ranges", "sha256", "callee_pop_bytes", "return_type")


@dataclass(frozen=True)
class Params:
    seeds: int = 16             # fast trials per function, seed_for(address, 0..seeds-1)
    step_budget: int = 4000     # step-mode retry of a function with too few comparable fast trials
    confirm_budget: int = 100000  # step-mode re-run of a fast trial that did not match
    timeout_ms: int = 50        # reference wall-clock limit per fast trial
    explore_seeds: int = 4096   # further seeds tried on the lifted side only, per function not reached in full
    explore_budget: int = 20000  # step budget of such a lifted-only trial
    extra_max: int = 64         # extra trials run on the reference at most, per function
    extra_timeout_ms: int = 2000  # reference wall-clock limit per extra trial
    search_rounds: int = 32     # rounds of the directed search (0: no directed search)
    search_trials: int = 4096   # trials the directed search runs on the lifted side at most, per function
    search_max: int = 64        # trials of the directed search run on the reference at most, per function


def _file_digest(path: Path) -> str:
    # Line endings are normalised so a CRLF working copy hashes like an LF one.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _table_digest(path: Path) -> str:
    """sha256 over TOOL_INPUT_COLUMNS of a contract table, one tab-joined line per row."""
    h = hashlib.sha256()
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            h.update(("\t".join(row[c] for c in TOOL_INPUT_COLUMNS) + "\n").encode())
    return h.hexdigest()


def source_hashes() -> dict[str, str]:
    """sha256 of every tool source and, over the columns read, of every input table, by repository path."""
    out = {}
    for pattern in TOOL_SOURCES:
        for path in sorted(ROOT.glob(pattern)):
            out[path.relative_to(ROOT).as_posix()] = _file_digest(path)
    for name in TOOL_INPUTS:
        out[name] = _table_digest(ROOT / name)
    return out


def tool_hash(image_sha256: str) -> str:
    h = hashlib.sha256()
    for name, digest in sorted(source_hashes().items()):
        h.update(f"{name} {digest}\n".encode())
    h.update(f"image {image_sha256}\n".encode())
    return h.hexdigest()


def batch_key(tools: str, entries: list[int], params: Params, recorded: dict[int, list[tuple]] | None = None) -> str:
    h = hashlib.sha256()
    h.update(tools.encode())
    h.update(json.dumps(asdict(params), sort_keys=True).encode())
    h.update(",".join(f"{e:x}" for e in entries).encode())
    if recorded is not None:
        h.update(b" recorded")
        for e in entries:
            h.update((f" {e:x}:" + ",".join(trial_token(*t) for t in recorded.get(e, ()))).encode())
    return h.hexdigest()


# ---- result lines -------------------------------------------------------------


@dataclass(frozen=True)
class Line:
    status: int
    tkind: int
    a: int
    b: int
    digest: str
    steps: int
    text: str

    @property
    def record(self) -> tuple:
        return self.tkind, self.a, self.b, self.digest, self.steps


def trial_key(entry: int, trial: tuple) -> tuple:
    """Key of the trial (seed, mode, budget[, overrides]) in what read_results and read_coverage return:
    (entry, seed, mode), and the identity of the override list as a fourth item when there is one."""
    overrides = trial[3] if len(trial) > 3 else ()
    return (entry, trial[0], trial[1], override_id(overrides)) if overrides else (entry, trial[0], trial[1])


def parse_result(text: str) -> tuple[tuple, Line]:
    """One result line -> (key, Line). A trial with overrides has a tenth field, their identity."""
    p = text.split()
    entry, seed, mode, status, tkind, a, b, digest, steps = p[:9]
    key = (int(entry, 16), int(seed, 16), int(mode)) + ((int(p[9], 16),) if len(p) > 9 else ())
    return key, Line(int(status), int(tkind), int(a, 16), int(b, 16), digest, int(steps), text)


def read_results(path: Path) -> dict[tuple, Line]:
    """Result file -> {trial_key: Line}."""
    return dict(parse_result(text) for text in path.read_text(encoding="ascii").splitlines())


def compare(ref: Line | None, lift: Line | None) -> str:
    """'match', 'mismatch', or the exclusion reason of one trial."""
    if ref is None:
        return "ref_missing"
    if ref.status != S_OK:
        return EXCLUSIONS.get(("ref", ref.status), "ref_status")
    if lift is None:
        return "lift_missing"
    if lift.status != S_OK:
        return EXCLUSIONS.get(("lift", lift.status), "lift_status")
    return "match" if ref.record == lift.record else "mismatch"


@dataclass(frozen=True)
class Coverage:
    """What the runner's coverage file says about one trial."""
    bitmap: int   # bit k = the function's k-th instruction was reached
    insns: int    # instructions completed
    events: int   # call events and stubbed instructions
    pages: int    # guest pages materialised

    @property
    def cost(self) -> int:
        """What the trial costs the reference besides running it: its debugger round trips."""
        return self.events + self.pages


def parse_coverage(text: str) -> tuple[tuple, Coverage]:
    """One T line of a coverage file -> (key, Coverage)."""
    p = text.split()
    key = (int(p[1], 16), int(p[2], 16), int(p[3])) + ((int(p[9], 16),) if len(p) > 9 else ())
    bitmap = 0 if p[6] == "-" else int.from_bytes(bytes.fromhex(p[6]), "little")
    return key, Coverage(bitmap, int(p[4]), int(p[7]), int(p[8]))


def read_trial_coverage(path: Path) -> dict[tuple, Coverage]:
    """Coverage file -> {trial_key: Coverage}."""
    if not path.exists():
        return {}
    return dict(parse_coverage(text) for text in path.read_text(encoding="ascii").splitlines() if text.startswith("T "))


def read_coverage(path: Path) -> dict[tuple, int]:
    """Coverage file -> {trial_key: bitmap as an integer, bit k = k-th instruction}."""
    return {key: row.bitmap for key, row in read_trial_coverage(path).items()}


# ---- job files ------------------------------------------------------------------


def split_jobs(text: str) -> dict[int, list[str]]:
    """Job file -> {entry: its description lines, without trials and the closing E}."""
    out: dict[int, list[str]] = {}
    cur = None
    for line in text.splitlines():
        if line.startswith("F "):
            cur = out.setdefault(int(line.split()[1], 16), [line])
        elif line and line[0] not in "TPE" and cur is not None:
            cur.append(line)
    return out


def job_text(heads: dict[int, list[str]], trials: dict[int, list[tuple]]) -> str:
    """Job file of the trials (seed, mode, budget[, overrides]) of every entry, entries ascending."""
    out = []
    for entry in sorted(trials):
        if trials[entry]:
            out += heads[entry]
            for trial in trials[entry]:
                out += trial_lines(trial)
            out.append("E")
    return "".join(line + "\n" for line in out)


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="ascii", newline="\n")


class ToolError(RuntimeError):
    pass


def _run(cmd: list, what: str) -> tuple[str, float]:
    t0 = time.perf_counter()
    proc = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if proc.returncode != 0:
        raise ToolError(f"{what} exited with {proc.returncode}: {proc.stderr.strip()[-600:]}")
    return proc.stderr, time.perf_counter() - t0


def run_lifted(out_dir: Path, tag: str, runner: Path, heads: dict[int, list[str]], trials: dict[int, list[tuple]],
               timings: dict[str, float] | None = None, records: bool = False) -> tuple[Path, Path]:
    """Runs the trials on the lifted side only. out_dir/env.txt must exist: the reference
    writes it (run_pair, or ref_dbg with a job file without functions). Returns the result
    file and the coverage file, which have one line per trial in job order. With `records`
    the runner also writes an exploration record per trial to out_dir/lift_<tag>.rec."""
    jobs, out, cov = out_dir / f"jobs_{tag}_lift.txt", out_dir / f"lift_{tag}.out", out_dir / f"lift_{tag}.cov"
    _write(jobs, job_text(heads, trials))
    more = ["--explore", out_dir / f"lift_{tag}.rec"] if records else []
    _, seconds = _run([runner, "--image", flat_image_path(), "--jobs", jobs, "--env", out_dir / "env.txt", "--out", out,
                       "--cov", cov, *more], "runner")
    if timings is not None:
        timings[f"lift_{tag}"] = timings.get(f"lift_{tag}", 0.0) + seconds
    return out, cov


def run_pair(out_dir: Path, tag: str, runner: Path, heads: dict[int, list[str]],
             trials: dict[int, list[tuple]], timeout_ms: int, timings: dict[str, float]):
    """Runs the reference, then the runner on the trials the reference finished.

    Returns (reference lines, lifted lines, coverage), each keyed by trial_key.
    """
    image = flat_image_path()
    jobs, env = out_dir / f"jobs_{tag}.txt", out_dir / "env.txt"
    ref_out = out_dir / f"ref_{tag}.out"
    _write(jobs, job_text(heads, trials))
    _, timings[f"ref_{tag}"] = _run([REF_DBG, "--image", image, "--jobs", jobs, "--out", ref_out, "--env", env,
                                    "--timeout-ms", timeout_ms], "ref_dbg")
    ref = read_results(ref_out)
    todo = {entry: [t for t in ts if (line := ref.get(trial_key(entry, t))) is not None and line.status == S_OK]
            for entry, ts in trials.items()}
    lift_out, cov = run_lifted(out_dir, tag, runner, heads, todo, timings)
    return ref, read_results(lift_out), read_coverage(cov)


# ---- extra trials -------------------------------------------------------------------
#
# A trial is named by a token (seed index, overrides): the seed is seed_for(entry, index),
# the overrides are the trial's input overrides (meta.py), none for a plain seed.


def choose_trials(candidates: dict[int, tuple[int, tuple]], covered: int, limit: int) -> list[tuple]:
    """Greedy set cover. candidates maps a coverage bitmap to (cost, token) of the trial
    that showed it. Picks, at most `limit` times, the trial that adds the most
    instructions to `covered`; among equals the cheapest, then the lowest token."""
    pool = list(candidates.items())
    chosen = []
    while len(chosen) < limit:
        scored = [((bitmap & ~covered).bit_count(), bitmap, cost, token) for bitmap, (cost, token) in pool]
        scored = [s for s in scored if s[0]]
        if not scored:
            break
        _, bitmap, _, token = min(scored, key=lambda s: (-s[0], s[2], s[3]))
        chosen.append(token)
        covered |= bitmap
        pool = [(b, (c, t)) for _, b, c, t in scored if t != token]
    return chosen


def sweep(out_dir: Path, tag: str, runner: Path, heads: dict[int, list[str]], params: Params,
          wanted: dict[int, list[tuple]], timings: dict[str, float], keep: bool, records: bool = False):
    """Runs the wanted tokens of every entry on the lifted side only, in step mode, and
    yields (entry, token, result line, coverage) of each, entries ascending and tokens in
    the order given. The output files are removed when the generator is exhausted."""
    trials = {e: [(seed_for(e, i), STEP, params.explore_budget, ov) for i, ov in tokens] for e, tokens in wanted.items()}
    out, cov = run_lifted(out_dir, tag, runner, heads, trials, timings, records)
    # Both files have one line per trial in job order; they are read side by side, not kept.
    order = ((e, token, trial_key(e, trial)) for e in sorted(wanted) for token, trial in zip(wanted[e], trials[e]))
    with open(out, encoding="ascii") as f_out, open(cov, encoding="ascii") as f_cov:
        t_lines = (text for text in f_cov if text.startswith("T "))
        for (e, token, key), res_text, cov_text in zip(order, f_out, t_lines, strict=True):
            res_key, line = parse_result(res_text)
            cov_key, row = parse_coverage(cov_text)
            if res_key != key or cov_key != key:
                raise ToolError(f"exploration output is out of step at {e:x} {trial_token(*token)}")
            yield e, token, line, row
    if not keep:  # one line per explored trial: by far the largest files of a batch
        for path in (out, cov, out_dir / f"jobs_{tag}_lift.txt"):
            path.unlink(missing_ok=True)


def usable(line: Line, row: Coverage) -> bool:
    """A lifted-only trial the reference can be asked to confirm: it ended at a real terminal,
    not at the step budget (the reference would run it in fast mode, without a budget), and
    within the cost limit."""
    return line.status == S_OK and line.tkind != T_STEP and row.cost <= EXTRA_COST_MAX


def explore(out_dir: Path, runner: Path, heads: dict[int, list[str]], params: Params,
            wanted: dict[int, list[tuple]], timings: dict[str, float], keep: bool) -> dict[int, dict[int, tuple]]:
    """Runs the wanted tokens of every entry on the lifted side only, in step mode.

    Returns per entry {bitmap: (cost, token)}: for every distinct coverage, the cheapest
    usable trial.
    """
    found: dict[int, dict[int, tuple]] = {e: {} for e in wanted}
    for e, token, line, row in sweep(out_dir, "explore", runner, heads, params, wanted, timings, keep):
        if usable(line, row):
            best = found[e].get(row.bitmap)
            if best is None or (row.cost, token) < best:
                found[e][row.bitmap] = (row.cost, token)
    return found


def directed_search(out_dir: Path, runner: Path, heads: dict[int, list[str]], params: Params, base: dict[int, int],
                    parents: dict[int, list[tuple]], flows: dict[int, Flow], timings: dict[str, float],
                    counts: dict[str, int], keep: bool) -> tuple[dict[int, dict[int, tuple]], dict[int, int]]:
    """Directed input search (search.py) for the entries of `base`, on the lifted side only.

    base maps an entry to the coverage bitmap of its trials so far, parents to those trials
    as tokens. Each round the trials found last are run again with exploration records, the
    planner proposes trials that differ from them by one more override, the proposals are
    run, and of those that reach an instruction nothing reached before the best
    SEARCH_WINNERS per function are kept and searched on from. Returns per entry
    {bitmap: (cost, token)} of the kept trials the reference can confirm, and per entry the
    number of proposals run.
    """
    planners = {e: search.Planner(flows[e]) for e in base}
    seen = dict(base)
    beyond = dict(base)  # ... and what trials reached that the reference cannot be asked to confirm
    found: dict[int, dict[int, tuple]] = {e: {} for e in base}
    spent: collections.Counter = collections.Counter()
    fresh = {e: list(parents.get(e, ())) for e in base}
    for _ in range(params.search_rounds):
        fresh = {e: tokens for e, tokens in fresh.items() if tokens and spent[e] < params.search_trials}
        if not fresh:
            break
        # The new trials once more, with records of what they consumed and compared.
        ran = list(sweep(out_dir, "search_parents", runner, heads, params, fresh, timings, keep, records=True))
        rec_path = out_dir / "lift_search_parents.rec"
        targets: dict[int, list] = {e: [] for e in fresh}
        for (e, token, _, _), rec in zip(ran, search.read_records(rec_path), strict=True):
            if rec.entry != e or rec.seed != seed_for(e, token[0]):
                raise ToolError(f"exploration records are out of step at {e:x} {trial_token(*token)}")
            try:
                targets[e] += planners[e].plan(rec, token, seen[e])
            except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
                # Planning only proposes trials: a record it cannot read costs proposals, no result.
                counts["search_plan_errors"] += 1
        if not keep:
            rec_path.unlink(missing_ok=True)
        counts["lift_search_parents"] += len(ran)
        wanted = {e: search.interleave(found_targets, min(SEARCH_ROUND_TRIALS, params.search_trials - spent[e]))
                  for e, found_targets in targets.items()}
        wanted = {e: tokens for e, tokens in wanted.items() if tokens}
        if not wanted:
            break
        gains: dict[int, dict[int, tuple]] = {e: {} for e in wanted}
        stones: dict[int, dict[int, tuple]] = {e: {} for e in wanted}
        for e, token, line, row in sweep(out_dir, "search", runner, heads, params, wanted, timings, keep):
            if line.status not in (S_OK, S_FOREIGN) or not row.bitmap & ~seen[e]:
                continue
            # A trial the reference cannot confirm can still be searched on from.
            pool = gains if usable(line, row) else stones
            best = pool[e].get(row.bitmap)
            if best is None or (row.cost, token) < best:
                pool[e][row.bitmap] = (row.cost, token)
        fresh = {}
        for e, tokens in wanted.items():
            spent[e] += len(tokens)
            counts["lift_search"] += len(tokens)
            by_token = {ct[1]: (bitmap, ct) for bitmap, ct in gains[e].items()}
            fresh[e] = choose_trials(gains[e], seen[e], SEARCH_WINNERS)
            for token in fresh[e]:
                bitmap, ct = by_token[token]
                seen[e] |= bitmap
                found[e][bitmap] = ct
            beyond[e] |= seen[e]
            left = {b: ct for b, ct in stones[e].items() if b & ~beyond[e]}
            by_token = {ct[1]: bitmap for bitmap, ct in left.items()}
            for token in choose_trials(left, beyond[e], 2):
                beyond[e] |= by_token[token]
                fresh[e].append(token)
    return found, dict(spent)


def extra_stage(out_dir: Path, runner: Path, heads: dict[int, list[str]], params: Params, base: dict[int, int],
                candidates: dict[int, dict[int, tuple]] | None, recorded: dict[int, list[tuple]] | None,
                timings: dict[str, float], counts: dict[str, int], kind: str = "extra",
                limit: int | None = None) -> dict[int, dict]:
    """Chooses extra trials, runs them on both sides and keeps the ones that match.

    base maps an entry to the coverage its trials gave it so far. With `recorded` the tokens
    listed there are run, in one round; otherwise up to EXTRA_ROUNDS rounds choose among
    `candidates`, at most `limit` (default params.extra_max) per function, a later round
    making up for trials the reference excluded. `kind` names the stage in file names,
    timings and counts. Returns per entry: covered (bitmap), used (matching tokens that
    added coverage, in the order they were run), tried, matched, resolved, excluded
    (reason -> count) and mismatches.
    """
    limit = params.extra_max if limit is None else limit
    state = {e: {"covered": covered, "used": [], "tried": [], "matched": 0, "resolved": 0,
                 "excluded": collections.Counter(), "mismatches": []} for e, covered in base.items()}
    for round_no in range(1, (1 if recorded is not None else EXTRA_ROUNDS) + 1):
        picks: dict[int, list[tuple]] = {}
        for e, st in state.items():
            if recorded is not None:
                picks[e] = list(recorded.get(e, ()))
            else:
                left = {b: ct for b, ct in candidates.get(e, {}).items() if ct[1] not in st["tried"]}
                picks[e] = choose_trials(left, st["covered"], limit - len(st["tried"]))
        picks = {e: tokens for e, tokens in picks.items() if tokens}
        if not picks:
            break
        trials = {e: [(seed_for(e, i), FAST, 0, ov) for i, ov in tokens] for e, tokens in picks.items()}
        seconds: dict[str, float] = {}
        tag = f"{kind}{round_no}"
        ref, lift, cov = run_pair(out_dir, tag, runner, heads, trials, params.extra_timeout_ms, seconds)
        outcome = {(e, token): compare(ref.get(k := trial_key(e, trial)), lift.get(k))
                   for e, tokens in picks.items() for token, trial in zip(tokens, trials[e])}
        again = {e: [(t[0], STEP, params.confirm_budget, t[3]) for token, t in zip(tokens, trials[e])
                     if outcome[(e, token)] == "mismatch"] for e, tokens in picks.items()}
        again = {e: ts for e, ts in again.items() if ts}
        ref_s: dict = {}
        lift_s: dict = {}
        cov_s: dict = {}
        if again:
            ref_s, lift_s, cov_s = run_pair(out_dir, f"{kind}_step{round_no}", runner, heads, again,
                                            params.extra_timeout_ms, seconds)
        for name, value in seconds.items():
            name = name.replace(str(round_no), "")
            timings[name] = timings.get(name, 0.0) + value
        counts[f"ref_{kind}"] += len(ref)
        counts[f"lift_{kind}"] += len(lift)
        counts[f"ref_{kind}_step"] += len(ref_s)
        counts[f"lift_{kind}_step"] += len(lift_s)
        counts[f"ref_{kind}_timeouts"] += sum(1 for v in ref.values() if v.status == S_TIMEOUT)
        for e, tokens in picks.items():
            st = state[e]
            for token, trial in zip(tokens, trials[e]):
                k = trial_key(e, trial)
                st["tried"].append(token)
                bitmap = None
                if outcome[(e, token)] == "match":
                    bitmap = cov.get(k, 0)
                elif outcome[(e, token)] == "mismatch":
                    ks = trial_key(e, (trial[0], STEP, 0, trial[3]))
                    # The same rule as for a function's first trials: the fast difference is the
                    # reference's when the stepped trial reaches a real terminal and matches.
                    if compare(ref_s.get(ks), lift_s.get(ks)) == "match" and ref_s[ks].tkind != T_STEP:
                        bitmap = cov_s.get(ks, 0)
                        st["resolved"] += 1
                    else:
                        st["mismatches"].append({
                            "seed": f"{trial[0]:x}", "mode": FAST, "trial": trial_token(*token), "ref": ref[k].text,
                            "lift": lift[k].text, "what": f"ref {describe(ref[k])} lift {describe(lift[k])}"})
                else:
                    st["excluded"][outcome[(e, token)]] += 1
                if bitmap is not None:
                    st["matched"] += 1
                    if bitmap & ~st["covered"]:
                        st["covered"] |= bitmap
                        st["used"].append(token)
    return state


# ---- classification ---------------------------------------------------------------


def describe(line: Line | None) -> str:
    if line is None:
        return "none"
    if line.status != S_OK:
        return f"status{line.status}"
    return f"{TERMINAL_NAMES.get(line.tkind, line.tkind)}({line.a:x},{line.b:x})"


def classify(entry: int, info: build_batch.FunctionInfo, seeds: list[int], fast: dict[int, str], step: dict[int, str],
             step_ended_at_budget: set[int]) -> dict:
    """Status of one function from its per-seed comparison outcomes.

    fast and step map a seed to 'match', 'mismatch' or an exclusion reason;
    step holds only the seeds that were run in step mode.
    """
    # A fast difference is the reference's when the same seed, stepped to a real terminal, matches.
    resolved = {s for s in seeds if fast.get(s) == "mismatch" and step.get(s) == "match" and s not in step_ended_at_budget}
    fast_mismatch = [s for s in seeds if fast.get(s) == "mismatch" and s not in resolved]
    step_mismatch = [s for s in seeds if step.get(s) == "mismatch"]
    fast_matched = sum(1 for s in seeds if fast.get(s) == "match")
    step_matched = sum(1 for s in seeds if step.get(s) == "match")
    step_comparable = step_matched + len(step_mismatch)
    excluded = collections.Counter(v for v in fast.values() if v not in ("match", "mismatch"))
    excluded_step = collections.Counter(v for v in step.values() if v not in ("match", "mismatch"))

    notes = []
    if info.unsupported:
        status = "unsupported"
        names = sorted({mnemonic for _, mnemonic, _, _ in info.unsupported})
        notes.append("untranslated: " + ",".join(names))
    elif fast_mismatch or step_mismatch:
        status = "mismatch"
    elif fast_matched + len(resolved) >= MIN_COMPARABLE:
        status = "verified"
    elif step_matched >= MIN_COMPARABLE:
        status = "verified"
    else:
        status = "uncomparable"

    # The mode whose trials carry the claim: fast unless too few fast trials were comparable.
    if fast_matched + len(resolved) + len(fast_mismatch) >= MIN_COMPARABLE or not step:
        mode = "fast"
        trials = fast_matched + len(resolved) + len(fast_mismatch)
        matched = fast_matched + len(resolved)
    else:
        mode = "step"
        trials, matched = step_comparable, step_matched
    if resolved:
        notes.append(f"{len(resolved)} fast trials differ only in the reference's fast mode (equal in step mode)")
    if status in ("mismatch", "unsupported") and (fast_mismatch or step_mismatch):
        notes.append(f"mismatching trials: fast {len(fast_mismatch)}, step {len(step_mismatch)}")
    if status == "uncomparable":
        why = excluded_step if step else excluded
        notes.append("excluded: " + ",".join(f"{k}={n}" for k, n in sorted(why.items())))
    return {
        "address": f"{entry:08x}",
        "lift_sha256": info.lift_sha256,
        "status": status,
        "mode": mode,
        "trials": trials,
        "matched": matched,
        "insn_total": info.n_insn,
        "insn_covered": 0,
        "note": "; ".join(notes),
        "excluded_fast": dict(sorted(excluded.items())),
        "excluded_step": dict(sorted(excluded_step.items())),
        "resolved_in_step": len(resolved),
        "unsupported": [[f"{addr:08x}", mnemonic, reason] for addr, mnemonic, _, reason in info.unsupported],
        "mismatches": [],
        "_resolved": resolved,
    }


def verify_batch(name: str, entries: list[int], out_dir: Path, params: Params, key: str, tools: str,
                 keep: bool = False, recorded: dict[int, list[tuple]] | None = None) -> dict:
    """Runs the whole pipeline for one batch and writes out_dir/result.json. Returns the result.

    recorded, when given, maps an entry to the extra trials to run for it, as tokens
    (seed index, overrides); nothing is explored or searched then. The tokens without
    overrides are the further seeds, the tokens with overrides the directed trials: the two
    stages run them in that order, as the run that found them did.
    """
    out_dir = Path(out_dir)
    t_start = time.perf_counter()
    result = {"name": name, "key": key, "tool_hash": tools, "params": asdict(params), "n_functions": len(entries),
              "replay": recorded is not None, "error": "", "functions": []}
    timings: dict[str, float] = {}
    try:
        seeds = {e: [seed_for(e, i) for i in range(params.seeds)] for e in entries}
        fast_trials = {e: [(s, FAST, 0) for s in seeds[e]] for e in entries}
        index = function_index()
        metas: dict = {}

        def meta_for(e: int):
            if e not in metas:
                metas[e] = build_meta(index[e])
            return metas[e]

        batch = build_batch.build_batch(entries, out_dir, fast_trials, jobs=1, meta_for=meta_for)
        timings.update(batch.timings)
        heads = split_jobs(batch.job_file.read_text(encoding="ascii"))

        ref, lift, cov = run_pair(out_dir, "fast", batch.runner, heads, fast_trials, params.timeout_ms, timings)
        fast = {e: {s: compare(ref.get((e, s, FAST)), lift.get((e, s, FAST))) for s in seeds[e]} for e in entries}

        step_trials: dict[int, list[tuple[int, int, int]]] = {}
        for e in entries:
            outcome = fast[e]
            differing = [s for s in seeds[e] if outcome[s] == "mismatch"]
            comparable = sum(1 for v in outcome.values() if v in ("match", "mismatch"))
            retry = seeds[e] if comparable < MIN_COMPARABLE else differing
            if retry:
                step_trials[e] = [(s, STEP, params.confirm_budget if s in differing else params.step_budget)
                                  for s in retry]
        ref_s: dict = {}
        lift_s: dict = {}
        cov_s: dict = {}
        if step_trials:
            ref_s, lift_s, cov_s = run_pair(out_dir, "step", batch.runner, heads, step_trials, params.timeout_ms,
                                            timings)

        rows: dict[int, dict] = {}
        base: dict[int, int] = {}
        for e in entries:
            stepped = [s for s, _, _ in step_trials.get(e, [])]
            step = {s: compare(ref_s.get((e, s, STEP)), lift_s.get((e, s, STEP))) for s in stepped}
            at_budget = {s for s in stepped if (line := ref_s.get((e, s, STEP))) is not None and line.status == S_OK
                         and line.tkind == T_STEP}
            row = classify(e, batch.functions[e], seeds[e], fast[e], step, at_budget)
            resolved = row.pop("_resolved")
            covered = 0
            for s in seeds[e]:
                if fast[e][s] == "match":
                    covered |= cov.get((e, s, FAST), 0)
                elif fast[e][s] == "mismatch" and s not in resolved:
                    row["mismatches"].append({"seed": f"{s:x}", "mode": FAST, "ref": ref[(e, s, FAST)].text,
                                              "lift": lift[(e, s, FAST)].text})
                if step.get(s) == "match":
                    covered |= cov_s.get((e, s, STEP), 0)
                elif step.get(s) == "mismatch":
                    row["mismatches"].append({"seed": f"{s:x}", "mode": STEP, "ref": ref_s[(e, s, STEP)].text,
                                              "lift": lift_s[(e, s, STEP)].text})
            row["insn_covered"] = covered.bit_count()
            if row["mismatches"] and row["status"] == "mismatch":
                first = row["mismatches"][0]
                k = (e, int(first["seed"], 16), first["mode"])
                r, l = (ref, lift) if first["mode"] == FAST else (ref_s, lift_s)
                row["note"] = "; ".join(filter(None, [
                    f"seed {first['seed']} {'fast' if first['mode'] == FAST else 'step'}: "
                    f"ref {describe(r[k])} lift {describe(l[k])}", row["note"]]))
            rows[e] = row
            base[e] = covered

        # Extra trials, for verified functions only: what a function has to show to be
        # verified stays what it is.
        counts = collections.Counter()
        candidates = None
        named = None
        if recorded is not None:
            named = {e: [t for t in recorded.get(e, ()) if not t[1]] for e in entries}
            todo = {e: base[e] for e in entries if rows[e]["status"] == "verified" and named[e]}
        else:
            todo = {e: base[e] for e in entries if params.explore_seeds > 0 and rows[e]["status"] == "verified"
                    and rows[e]["insn_covered"] < rows[e]["insn_total"]}
            # The seeds not yet tried and, with the longer limit of an extra trial, the first
            # seeds on which the reference ran out of time.
            wanted = {e: [(i, ()) for i, s in enumerate(seeds[e]) if fast[e][s] == "ref_timeout"]
                      + [(i, ()) for i in range(params.seeds, params.seeds + params.explore_seeds)] for e in todo}
            if wanted:
                candidates = explore(out_dir, batch.runner, heads, params, wanted, timings, keep)
                counts["lift_explore"] = sum(len(tokens) for tokens in wanted.values())
        extra = extra_stage(out_dir, batch.runner, heads, params, todo, candidates, named, timings, counts)
        final = {e: extra[e]["covered"] if e in extra else base[e] for e in entries}
        flows = {e: Flow(meta_for(e)) for e in entries}

        # Directed search, for verified functions the seeds leave short of full coverage: what
        # it finds is confirmed like any extra trial.
        found: dict[int, dict[int, tuple]] = {}
        spent: dict[int, int] = {}
        directed: dict[int, dict] = {}
        clean = [e for e in entries if rows[e]["status"] == "verified" and not (e in extra and extra[e]["mismatches"])]
        if recorded is not None:
            named = {e: [t for t in recorded.get(e, ()) if t[1]] for e in clean}
            short = {e: final[e] for e in clean if named[e]}
            directed = extra_stage(out_dir, batch.runner, heads, params, short, None, named, timings, counts,
                                   kind="directed")
            for e, got in directed.items():
                final[e] = got["covered"]
        elif params.search_rounds > 0:
            short = {e: final[e] for e in clean if final[e].bit_count() < rows[e]["insn_total"]}
            if short:
                parents = {e: [(i, ()) for i in range(params.seeds)] + (extra[e]["used"] if e in extra else [])
                           for e in short}
                found, spent = directed_search(out_dir, batch.runner, heads, params, short, parents, flows, timings,
                                               counts, keep)
                directed = extra_stage(out_dir, batch.runner, heads, params, short, found, None, timings, counts,
                                       kind="directed", limit=params.search_max)
                for e, got in directed.items():
                    final[e] = got["covered"]

        for e in entries:
            row = rows[e]
            row["insn_covered_base"] = row["insn_covered"]
            row["extra"] = {"used": [], "mismatched": [], "tried": 0, "matched": 0, "resolved_in_step": 0,
                            "excluded": {}, "candidates": len(candidates.get(e, ())) if candidates else 0}
            row["search"] = {"used": [], "mismatched": [], "tried": 0, "matched": 0, "resolved_in_step": 0,
                             "excluded": {}, "candidates": len(found.get(e, ())), "lift_trials": spent.get(e, 0)}
            for kind, got in (("extra", extra.get(e)), ("search", directed.get(e))):
                if got is None:
                    continue
                row[kind].update(used=[trial_token(*t) for t in got["used"]], tried=len(got["tried"]),
                                 matched=got["matched"], resolved_in_step=got["resolved"],
                                 excluded=dict(sorted(got["excluded"].items())))
                if kind == "extra":
                    row["insn_covered_extra"] = got["covered"].bit_count()
                if got["mismatches"]:
                    first = got["mismatches"][0]
                    name = "extra trial" if kind == "extra" else "directed trial"
                    row["status"] = "mismatch"
                    row["mismatches"] += got["mismatches"]
                    row[kind]["mismatched"] = [m["trial"] for m in got["mismatches"]]
                    row["note"] = "; ".join(filter(None, [
                        f"{name} {first['trial']} (seed {first['seed']}) fast: {first['what']}", row["note"],
                        f"mismatching {name}s: {len(got['mismatches'])}"]))
            row.setdefault("insn_covered_extra", row["insn_covered"])
            row["insn_covered"] = final[e].bit_count()
            # The second denominator: what a static path from the entry leads to.
            reach, outside = static_reach(flows[e])
            row["insn_static"] = reach.bit_count()
            row["insn_covered_static"] = (final[e] & reach).bit_count()
            row["outside"] = {name: n for name, n in outside.items() if n}
            result["functions"].append(row)
        result["trials"] = {"ref_fast": len(ref), "lift_fast": len(lift), "ref_step": len(ref_s),
                            "lift_step": len(lift_s),
                            "ref_fast_timeouts": sum(1 for v in ref.values() if v.status == S_TIMEOUT),
                            **{name: counts[name] for name in (
                                "lift_explore", "ref_extra", "lift_extra", "ref_extra_step", "lift_extra_step",
                                "ref_extra_timeouts", "lift_search_parents", "lift_search", "search_plan_errors",
                                "ref_directed",
                                "lift_directed", "ref_directed_step", "lift_directed_step", "ref_directed_timeouts")}}
    except (toolchain.BuildError, ToolError, OSError, ValueError, KeyError) as error:
        result["error"] = f"{type(error).__name__}: {str(error)[:2000]}"
    timings["total"] = time.perf_counter() - t_start
    result["timings"] = {k: round(v, 3) for k, v in timings.items()}
    result["finished"] = time.time()
    if not keep:
        for pattern in ("batch*.c", "batch*.obj", "batch.h", "runner.exe", "runner.pdb"):
            for path in out_dir.glob(pattern):
                path.unlink(missing_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    _write(out_dir / RESULT_NAME, json.dumps(result, indent=1) + "\n")
    return result
