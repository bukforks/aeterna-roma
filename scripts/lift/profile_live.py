"""Profiles a live run: which lifted functions, shims and modules the time goes to.

    python scripts/lift/profile_live.py [--root <checkout>] [--seconds N] [--top N] [--phase TEXT ...] [-- arguments for live.exe]

Samples a live.exe of its own (scripts/lift/live_private.py) on a copy of <checkout>'s lifted.dll (default: this
checkout) with port/lifted_live/live_profile.c, so the working build can be rebuilt and run meanwhile: <checkout>'s
lock (live_lock.checkout_lock) is held only while its build is copied and linked against. The run
takes the machine exclusively (scripts/lift/live_lock.py: every live-run slot): its samples are a speed measurement,
which another run on the machine would skew. The
copy, the game's profile folder for this run and the results are in generated/lifted/live_profile/:

    samples.tsv         one line per look at a running thread (live_profile.c describes it)
    last_run.txt        what live.exe printed (stdout, then stderr: scripts/lift/run_log.py)
    line_times.tsv      each line of it as it came: milliseconds since the profiler was started, stream, line
    hot_functions.tsv   lifted functions by processor time: guest address, cycles, of those in helpers, cumulative share

Every share is of processor time (the cycles of the lines), so a thread that only waits counts for nothing.

--phase TEXT (repeatable, in order) also reports the run in parts: a part ends at the first line of the run's output
that contains TEXT and comes after the end of the part before it, and the last part runs to the end. The milliseconds
of samples.tsv count from just after live_profile.exe started live.exe, those of line_times.tsv from just before the
launcher started live_profile.exe: the two clocks are apart by that start (tens of milliseconds) and line_times.tsv
has a line when the launcher read it, which live.exe prints unbuffered. For example, start-up to the game's first
frame and the prologue battle's load to its conflict phase:

    --phase "TIME TO FIRST FRAME" --phase "msg=0x201" --phase "REACHED: guest address 1018583f"

Each part, and the whole run, is also summed by the source file of the lifted functions (core/batch_fNNN.c of the
inventory at /Od, core/live_hot_NN.c of port/lifted_live/hot_functions.tsv at /O2, core/live_extra_NN.c, the probed
copies of core/live_probes.c, port/native/live_native.c for live_ops.NATIVE: the form <checkout>'s build links in) and
by the module work/module_map/function_modules.tsv gives each function (an inference from naming tables, its
summary.md says how far it goes).

    python scripts/lift/profile_live.py --report [--phase TEXT ...]    sum up the samples.tsv that is there, without running

The live.exe is passed the launcher's right to take the foreground window, when it has one (run_log.allow_foreground,
then live_profile.c, which starts live.exe).

A thread a look finds blocked in a wait (kind W in samples.tsv) used its cycles before it blocked, at a place the look
cannot see: they are reported apart, not as the wait's. H lines name the helper's function in lifted.dll by its rva;
the run's copy gets run/lifted.map from a link of the same objects with /MAP when that link's .text is the copy's
(link_map), and the report names the helpers by it: lift_leave and its longjmp (a transfer leaving a lifted function)
apart from the other helpers. An H line whose "helper" is a lifted body itself (atomic_<entry> or lifted_<entry> in the
map: the atomic form a native stand-in's wrapper in live_native.c runs when the stand-in is off, as with --native 0)
counts as that function's own instructions, in the source file the map gives that body's object.

--replay FILE [--ticks N] plays a battle replay the way battle_ticks.py run --replay does (a fresh profile folder from
the build's, scripts\\user.script.txt with battle_ticks.switches, live.exe --native 0), ends live.exe through its
--stop-file once the last tick (N-1) is logged, and keeps the tick logs in
generated/lifted/live_profile/ticks with a ticks_provenance.json that says the run was profiled: battle_ticks.py
compare checks them against a reference. --window-ticks A B (repeatable) reports the time from tick A's tick log to
tick B's, --window-ms FROM TO the time between two milliseconds of samples.tsv: by thread (named by live.exe's
"[thread]" lines), by category (lifted code /O2 and /Od, transfers, helpers, the Direct3D 11 and DirectSound bridges,
import shims, other modules, before a wait), by item, and by lifted function with the helpers and transfers it was found
in (all threads, then the main thread). Processor time is given in seconds by the time-stamp counter's
rate that samples.tsv's last line gives.

A look is one samples.tsv line: one thread looked at. A look round looks at every thread that ran since the round
before, and its lines share one millisecond; rounds come INTERVAL_MS (live_profile.c, 4 ms) apart plus the time a round
takes, and the reports give their number and spacing.

--write-window PATH [--note TEXT ...] also writes the first window's tables to PATH as tab-separated rows whose first
field names the table (thread: its processor time by kind G/H/R/M/W; category and item: all threads, then the main
thread; function: every lifted function sampled with its helpers, tier and module; import: live.exe's --import-times
lines of last_run.txt, over that report's own window), after "#" lines naming the run (samples.tsv's start, live.exe's
arguments from ticks/ticks_provenance.json), the build (SHA-256 of the run's live.exe and lifted.dll), the window and
the columns: port/lifted_live/battle_profile.tsv is one.
"""
from __future__ import annotations

import argparse
import ast
import bisect
import collections
import hashlib
import json
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_lock  # noqa: E402
import live_ops  # noqa: E402
import live_private  # noqa: E402
import run_log  # noqa: E402
import toolchain  # noqa: E402
from image import GENERATED, ROOT  # noqa: E402

OUT = GENERATED / "live_profile"
RUN = OUT / "run"
MODULES = ROOT / "work" / "module_map" / "function_modules.tsv"
DEFINITION = re.compile(rb"^void (?:lifted|atomic|probed)_([0-9a-f]{8})\(lift_ctx \*c\) \{", re.M)
# The form the runner's table takes for an entry: probed copies over hot and extra forms over the inventory's.
SOURCE_ORDER = (("batch_f*.c", "inventory, /Od"), ("live_extra_*.c", "extra and atomic forms, /Od"),
                ("live_hot_*.c", "hot, /O2"), ("live_probes.c", "probed copies"))


def build_profiler(root: Path) -> Path:
    exe = OUT / "live_profile.exe"
    toolchain.run_tool(["cl", *toolchain.RUNTIME_CFLAGS, f"/I{root / 'port' / 'lifted_live'}", f"/I{root / 'port' / 'lifted_runtime'}",
                        f"/Fo{OUT}\\", f"/Fe{exe}", str(ROOT / "port" / "lifted_live" / "live_profile.c"), "/link", "/INCREMENTAL:NO"],
                       cwd=OUT)
    return exe


def sources(root: Path) -> dict[str, tuple[str, str]]:
    """Guest entry (as samples.tsv writes it) -> (source file, kind) of the form root's live build links in."""
    core = root / "generated" / "lifted" / "live" / "core"
    found: dict[str, tuple[str, str]] = {}
    for pattern, kind in SOURCE_ORDER:  # later kinds replace earlier ones, as the runner's table does
        for path in sorted(core.glob(pattern)):
            for hit in DEFINITION.finditer(path.read_bytes()):
                found[hit.group(1).decode()] = (path.name, kind)
    for addr in live_ops.NATIVE:
        found[f"{addr:08x}"] = ("live_native.c", "native stand-ins (port/native/)")
    return found


def modules() -> dict[str, str]:
    if not MODULES.exists():
        return {}
    rows = MODULES.read_text(encoding="utf-8").splitlines()[1:]
    return {f"{int(r.split(chr(9))[0], 16):08x}": r.split("\t")[1] for r in rows if r.strip()}


def load_samples() -> list[tuple]:
    rows = []
    for line in (OUT / "samples.tsv").read_text(encoding="utf-8", errors="replace").splitlines():
        fields = line.split("\t")
        if len(fields) not in (5, 7) or not fields[4].isdigit() or not fields[0].isdigit():
            continue  # the "#" lines, and the line being written when the run was ended
        rows.append((int(fields[0]), fields[1], fields[2], fields[3], int(fields[4]), *fields[5:]))
    return rows


def sample_clock() -> tuple[float | None, float | None]:
    """(the POSIX time of samples.tsv's millisecond 0, the time-stamp counter's ticks a second): from its first and
    last "#" lines (live_profile.c), None for one it lacks (an older file, or a run whose profiler was killed)."""
    start = hz = None
    for line in (OUT / "samples.tsv").read_text(encoding="utf-8", errors="replace").splitlines():
        fields = line.split("\t")
        if fields[0] != "#" or not all(f.isdigit() for f in fields[1:]):
            continue
        if len(fields) == 2:
            start = (int(fields[1]) - 116444736000000000) / 1e7  # FILETIME: 100 ns since 1601
        elif len(fields) == 5 and int(fields[3]):
            hz = int(fields[2]) / (int(fields[3]) / int(fields[4]))
    return start, hz


def thread_names() -> dict[str, str]:
    """Host thread id -> what live.exe's "[thread]" lines in last_run.txt say it runs."""
    names = {}
    path = OUT / "last_run.txt"
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []:
        hit = re.match(r"\[thread\] host thread (\d+) (?:runs guest thread ([0-9a-f]{8})|is the main thread)", line)
        if hit:
            names[hit.group(1)] = f"guest thread {hit.group(2)}" if hit.group(2) else "main thread"
    return names


def helper_names() -> list[tuple[int, str, str]]:
    """(rva, name, object) of lifted.dll's functions, ascending, from the map of the copy (lifted.map; link_map())."""
    path = RUN / "lifted.map"
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    base = re.search(r"Preferred load address is ([0-9a-fA-F]+)", text)
    if base is None:
        return []
    out = []
    for hit in re.finditer(r"^\s*[0-9a-fA-F]{4}:[0-9a-fA-F]{8}\s+(\S+)\s+([0-9a-fA-F]{16})\s+(?:f\s+)?(?:i\s+)?(\S+)\s*$", text, re.M):
        out.append((int(hit.group(2), 16) - int(base.group(1), 16), hit.group(1), hit.group(3)))
    return sorted(out)


def link_map(root: Path) -> str:
    """Links root's lifted.dll objects again, as build_live.link_dll does, with /MAP, into RUN/map/: the map names
    the helpers of H lines (their functions' rvas). Kept as RUN/lifted.map only when that DLL's .text is the one of
    the copy that runs, byte for byte; says which."""
    live = root / "generated" / "lifted" / "live"
    rsp, work = live / "lifted.rsp", RUN / "map"
    work.mkdir(parents=True, exist_ok=True)
    text = (root / "scripts" / "lift" / "build_live.py").read_text(encoding="utf-8")
    exports = re.search(r"^EXPORTS = (\(.*?\))$", text, re.M | re.S)
    if not rsp.exists() or exports is None:
        return "no map: no lifted.rsp or EXPORTS in build_live.py"
    repro = re.findall(r'^LINK_REPRO = "(/Brepro)"$', text, re.M)  # build_live.link_dll's flag: it changes the .text
    toolchain.run_tool(["link", "/nologo", "/DLL", "/INCREMENTAL:NO", "/GUARD:NO", *repro, f"/OUT:{work / 'lifted.dll'}",
                        f"/IMPLIB:{work / 'lifted.lib'}", *[f"/EXPORT:{name}" for name in ast.literal_eval(exports.group(1))],
                        f"/MAP:{work / 'lifted.map'}", f"@{rsp}"], cwd=work)
    same = text_section(work / "lifted.dll") == text_section(RUN / "lifted.dll")
    (RUN / "lifted.map").unlink(missing_ok=True)
    if same:
        shutil.copyfile(work / "lifted.map", RUN / "lifted.map")
    for name in ("lifted.dll", "lifted.lib", "lifted.exp"):
        (work / name).unlink(missing_ok=True)
    return ("map: lifted.map from a link of the same objects, its .text identical to the copy's" if same else
            "no map: a link of the same objects has another .text than the copy's")


def text_section(dll: Path) -> str:
    """SHA-256 of a PE file's .text section as it is in the file."""
    with open(dll, "rb") as f:
        head = f.read(4096)
        pe = struct.unpack_from("<I", head, 0x3C)[0]
        sections, optional = struct.unpack_from("<H", head, pe + 6)[0], struct.unpack_from("<H", head, pe + 20)[0]
        for k in range(sections):
            at = pe + 24 + optional + 40 * k
            name, raw_size, raw_at = head[at:at + 8].rstrip(b"\0"), *struct.unpack_from("<II", head, at + 16)
            if name == b".text":
                f.seek(raw_at)
                digest, left = hashlib.sha256(), raw_size
                while left:
                    chunk = f.read(min(left, 64 << 20))
                    digest.update(chunk)
                    left -= len(chunk)
                return digest.hexdigest()
    return ""


def phase_bounds(texts: list[str]) -> list[tuple[str, int | None]]:
    """(text, milliseconds of the line that ends the part, None when no such line came) for each --phase."""
    path = OUT / "line_times.tsv"
    lines = []
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            ms, _, rest = line.partition("\t")
            if ms.isdigit():
                lines.append((int(ms), rest.partition("\t")[2]))
    lines.sort(key=lambda x: x[0])
    out, after = [], -1
    for text in texts:
        hit = next((ms for ms, line in lines if ms > after and text in line), None) if after is not None else None
        out.append((text, hit))
        after = hit
    return out


def summarise(rows: list[tuple], top: int, src: dict, mods: dict, write: Path | None = None, helpers: list | None = None) -> None:
    by_kind: collections.Counter = collections.Counter()
    by_thread: collections.Counter = collections.Counter()
    guest: collections.Counter = collections.Counter()
    helper: collections.Counter = collections.Counter()
    other: collections.Counter = collections.Counter()
    via: collections.Counter = collections.Counter()
    waited: collections.Counter = collections.Counter()
    ran: collections.Counter = collections.Counter()  # (entry, source file, kind) of the form that ran
    tiers = {path: tier for path, tier in src.values()}
    for ms, tid, kind, name, weight, *rest in rows:
        if rest and kind == "R":
            via[(name, rest[0], rest[1])] += weight
        form = lifted_form(rest[0], helpers, tiers) if kind == "H" and rest and helpers else None
        if form is not None:  # a lifted body below its wrapper: the function's own instructions
            kind, name = "G", form[0]
            ran[form] += weight
        elif kind in "GH":
            ran[(name, *src.get(name, ("(no source found)", "(no source found)")))] += weight
        by_kind[kind] += weight
        by_thread[tid] += weight
        if kind in "GH":
            guest[name] += weight
            helper[name] += weight if kind == "H" else 0
        elif kind == "W":
            waited[(name, rest[0] if rest else "-", rest[1] if len(rest) > 1 else "-")] += weight
        else:
            other[(kind, name)] += weight
    total = sum(by_kind.values())
    if not total:
        print("no samples")
        return
    share = lambda n: f"{100.0 * n / total:5.1f}%"  # noqa: E731
    span = (rows[-1][0] - rows[0][0]) / 1000.0
    print(f"{look_rounds(rows, None)} over {span:.0f} s ({rows[0][0] / 1000.0:.1f} s to {rows[-1][0] / 1000.0:.1f} s), "
          f"{len(by_thread)} threads; the busiest used " + ", ".join(f"{share(n).strip()}" for _, n in by_thread.most_common(4))
          + " of the processor time")
    print(f"lifted code {share(by_kind['G'] + by_kind['H'])} (its own instructions {share(by_kind['G'])}, helpers it calls "
          f"{share(by_kind['H'])}), runner and shims {share(by_kind['R'])}, elsewhere {share(by_kind['M'])}, used before a wait "
          f"the look found the thread blocked in (where is not seen) {share(by_kind['W'])}")
    if waited:
        print(f"top {min(top, 10)} waits the looks found threads blocked in (the cycles before them, the runner function, the lifted caller):")
        for (name, runner, entry), n in waited.most_common(min(top, 10)):
            print(f"  {share(n)}  {name} <- {runner} <- {entry}")
    rows_out, running = [], 0
    for name, n in guest.most_common():
        running += n
        rows_out.append((name, n, helper[name], running))
    lifted = sum(guest.values())
    if write is not None:
        write.write_text("entry\tcycles\tin_helpers\tcumulative_share_of_lifted\n"
                         + "".join(f"{name}\t{n}\t{h}\t{cum / max(1, lifted):.4f}\n" for name, n, h, cum in rows_out),
                         encoding="utf-8", newline="\n")
    for limit in (10, 100, 1000):
        print(f"  the {limit} busiest lifted functions: {100.0 * sum(n for _, n in guest.most_common(limit)) / max(1, lifted):.1f}% of "
              f"lifted time" + (f" ({len(guest)} functions sampled)" if limit == 1000 else ""))
    form_of: dict[str, str] = {}  # entry -> the source its time ran in most
    for (name, path, _), n in sorted(ran.items(), key=lambda kv: kv[1]):
        form_of[name] = path
    print(f"top {top} lifted functions (share of all processor time, of it in helpers, source of the form that ran, module):")
    for name, n, h, _ in rows_out[:top]:
        print(f"  {name}  {share(n)}  {100.0 * h / n:3.0f}%  {form_of.get(name, '?')}  {mods.get(name, '(not in the module map)')}")
    print(f"top {top} outside lifted code:")
    for (kind, name), n in other.most_common(top):
        print(f"  {share(n)}  {'runner ' if kind == 'R' else 'module '}{name}")
    if via:
        print(f"top {top} runner functions by their caller in live.exe and the lifted function above it:")
        for (name, caller, entry), n in via.most_common(top):
            print(f"  {share(n)}  {name} <- {caller} <- {entry}")
    if src:
        kinds: collections.Counter = collections.Counter()
        files: collections.Counter = collections.Counter()
        for (name, path, kind), n in ran.items():
            kinds[kind] += n
            files[path] += n
        print("lifted time by the source of the form that ran (share of lifted time, of all processor time):")
        for kind, n in kinds.most_common():
            print(f"  {100.0 * n / max(1, lifted):5.1f}%  {share(n)}  {kind}")
        ordered = [n for _, n in files.most_common()]
        for part in (0.5, 0.8, 0.9, 0.95):
            need, run = part * lifted, 0
            for count, n in enumerate(ordered, 1):
                run += n
                if run >= need:
                    print(f"  {count} of the {len(ordered)} source files sampled hold {100 * part:.0f}% of lifted time")
                    break
        print("  busiest: " + ", ".join(f"{path} {100.0 * n / max(1, lifted):.1f}%" for path, n in files.most_common(10)))
    if mods:
        by_mod: collections.Counter = collections.Counter()
        for name, n in guest.items():
            by_mod[mods.get(name, "(not in the module map: outside the inventory)")] += n
        print("lifted time by module (work/module_map; share of lifted time):")
        print("  " + ", ".join(f"{m} {100.0 * n / max(1, lifted):.1f}%" for m, n in by_mod.most_common(12)))


# A transfer between lifted functions (call, return, a jump out of a function, an import call) leaves the function by
# lift_leave, whose longjmp lands in the dispatch loop run() of live.exe, which finds the next function (find_fn).
TRANSFER = ("lift_leave", "longjmp", "__longjmp_internal")
RUNNER_TRANSFER = ("run", "find_fn", "guest_call")
FORM = re.compile(r"(?:lifted|atomic)_([0-9a-f]{8}) \((\S+)\.obj\)")


def lifted_form(where: str, helpers: list, tiers: dict[str, str]) -> tuple[str, str, str] | None:
    """(guest entry, source file, kind) when an H line's "helper" is itself a lifted body, lifted_<entry> or
    atomic_<entry> in the map: the atomic form that a native stand-in's wrapper (live_native.c) runs when the stand-in
    is off (live.exe --native 0), found below the wrapper, which is the registered entry. None for a real helper.
    tiers: source file name -> its kind (sources())."""
    hit = FORM.match(helper_name(where, helpers)) if helpers else None
    if hit is None:
        return None
    path = hit.group(2) + ".c"
    return hit.group(1), path, tiers.get(path, "(no source found)")


def tier_category(tier: str) -> str:
    return "lifted code, hot list (/O2)" if "/O2" in tier else "lifted code, cold (/Od)" if "/Od" in tier else f"lifted code, {tier}"


def helper_name(where: str, helpers: list[tuple[int, str, str]]) -> str:
    """An H line's helper by name: lifted.dll!<rva> or lifted.dll@<rva> looked up in the map, else as it is."""
    hit = re.fullmatch(r"lifted\.dll[!@]([0-9a-f]+)", where)
    if hit is None or not helpers:
        return where
    rva = int(hit.group(1), 16)
    k = bisect.bisect_right(helpers, (rva, "￿", "")) - 1
    if k < 0:
        return where
    at, name, obj = helpers[k]
    return f"{name} ({obj})" + ("" if at == rva else f"+{rva - at:x}")


def classify(row: tuple, src: dict, helpers: list, tiers: dict[str, str] | None = None) -> tuple[str, str]:
    """(category, item) of a samples line, for window_report."""
    _, _, kind, name, _, *rest = row
    if kind == "G":
        path, tier = src.get(name, ("?", "(no source found)"))
        return tier_category(tier), f"lifted {name} ({path})"
    if kind == "H":
        if not rest:
            return "helpers (not located: a samples.tsv of an older live_profile.c)", f"helpers of {name}"
        form = lifted_form(rest[0], helpers, tiers or {})
        if form is not None:
            return tier_category(form[2]), f"lifted {form[0]} ({form[1]})"
        found = helper_name(rest[0], helpers)
        if found.split(" ")[0] in TRANSFER:
            return "transfers: lift_leave and its longjmp", found
        if found.startswith("lifted.dll") or "(" in found:
            return "runtime helpers in lifted.dll", found
        return "helpers outside lifted.dll", found
    if kind == "R":
        caller = rest[0].split(":")[0] if rest else "-"
        for fn in (name, caller):
            if fn.startswith(("m_", "b11_")):
                return "Direct3D 11 bridge", fn
            if fn.startswith("ab_"):
                return "DirectSound bridge", fn
            if fn.startswith(("sh_", "ossl_")):
                return "import shims", fn
        if name in RUNNER_TRANSFER:
            return "transfers: dispatch loop (run, find_fn, guest_call)", name
        return "runner, other", f"{name} <- {caller}"
    if kind == "W":
        return "used before a wait it was found blocked in (where is not seen)", f"{name} <- {rest[0] if rest else '-'}"
    return "other modules (no live.exe or lifted frame: driver and system threads)", name


def look_rounds(part: list[tuple], main: str | None) -> str:
    """How many looks samples lines are and how often they came. live_profile.c looks at every thread that ran since
    the round before in one round and writes that round's lines with one millisecond, so the distinct milliseconds are
    the rounds that wrote a line; a round waits INTERVAL_MS (4 ms) after the one before, plus the time it takes."""
    rounds = sorted({r[0] for r in part})
    gaps = sorted(b - a for a, b in zip(rounds, rounds[1:]))
    text = f"{len(part)} looks at threads in {len(rounds)} look rounds"
    if gaps:
        text += (f" (a round every {statistics.median(gaps):g} ms at the median, {statistics.fmean(gaps):.1f} ms on "
                 f"average, {gaps[int(0.9 * (len(gaps) - 1))]} ms at the 90th percentile)")
    if main is not None:
        text += f", {sum(r[1] == main for r in part)} of the looks at the main thread"
    return text


def window_tables(part: list[tuple], src: dict, helpers: list, names: dict[str, str]) -> dict:
    """The sums of window_report and write_window over the samples lines of a window: by category, item and thread,
    by thread and kind, and by lifted function with the helpers and transfers it was found in."""
    tiers = {path: tier for path, tier in src.values()}
    w = {"main": next((tid for tid, name in names.items() if name == "main thread"), None),
         "cats": collections.Counter(), "items": collections.Counter(), "main_items": collections.Counter(), "item_cat": {},
         "per": collections.defaultdict(collections.Counter),    # thread -> category -> cycles
         "kinds": collections.defaultdict(collections.Counter),  # thread -> kind (G H R M W) -> cycles
         # each lifted function with the helpers and transfers it was found in (H lines), all threads and the main one
         "fn": {"all": collections.Counter(), "main": collections.Counter()},
         "fn_helped": {"all": collections.Counter(), "main": collections.Counter()}, "fn_tier": {}}
    for row in part:
        cat, item = classify(row, src, helpers, tiers)
        w["cats"][cat] += row[4]
        w["items"][item] += row[4]
        w["main_items"][item] += row[4] if row[1] == w["main"] else 0
        w["item_cat"][item] = cat
        w["per"][row[1]][cat] += row[4]
        w["kinds"][row[1]]["G" if cat.startswith("lifted code") else row[2]] += row[4]  # an atomic body is G
        if row[2] in "GH":
            entry, helped = (item.split(" ")[1], False) if cat.startswith("lifted code") else (row[3], True)
            if not helped:
                w["fn_tier"][entry] = item.split("(")[-1].rstrip(")")  # the source of the form that ran
            for who in ("all", "main") if row[1] == w["main"] else ("all",):
                w["fn"][who][entry] += row[4]
                w["fn_helped"][who][entry] += row[4] if helped else 0
    return w


def window_report(rows: list[tuple], lo: int, hi: int, label: str, top: int, src: dict, hz: float | None,
                  write: Path | None = None, mods: dict | None = None, notes: list[str] | None = None) -> None:
    """Where the processor time of the window [lo, hi) ms goes: by thread and category, then the busiest items.
    write: also write the window's tables there (write_window)."""
    part = [r for r in rows if lo <= r[0] < hi]
    wall = (hi - lo) / 1000.0
    helpers, names = helper_names(), thread_names()
    w = window_tables(part, src, helpers, names)
    main = w["main"]
    print(f"\n== window {label}: {lo / 1000.0:.1f} s to {hi / 1000.0:.1f} s ({wall:.1f} s), {look_rounds(part, main)}")
    if not part or wall <= 0:
        return
    cats, items, item_cat, per = w["cats"], w["items"], w["item_cat"], w["per"]
    fn, fn_helped, fn_tier = w["fn"], w["fn_helped"], w["fn_tier"]
    total = sum(cats.values())
    if write is not None:
        write_window(write, w, part, lo, hi, label, top, src, mods or {}, hz, names, notes or [])
        print(f"wrote {write}")
    seconds = (lambda n: f"{n / hz:7.2f} s") if hz else (lambda n: f"{n / 1e9:7.2f} Gcycles")  # noqa: E731
    print("threads (processor time in the window" + (f", time-stamp counter {hz / 1e9:.3f} GHz" if hz else ", no clock rate: cycles")
          + "; share of the window's wall time it ran; its three largest categories):")
    for tid, c in sorted(per.items(), key=lambda kv: -sum(kv[1].values()))[:16]:
        n = sum(c.values())
        busy = f"{100.0 * n / hz / wall:5.1f}% of the window" if hz else ""
        print(f"  {tid:>6} {names.get(tid, '(no [thread] line)'):24} {seconds(n)} {busy}  "
              + "; ".join(f"{k} {100.0 * v / n:.0f}%" for k, v in c.most_common(3)))
    print("categories (share of all threads' processor time in the window):")
    for cat, n in cats.most_common():
        print(f"  {100.0 * n / total:5.1f}%  {seconds(n)}  {cat}")
    if main in per:
        n = sum(per[main].values())
        print(f"the main thread ({main}): " + (f"ran {100.0 * n / hz / wall:.1f}% of the window; " if hz else "") + "its time by category:")
        for cat, v in per[main].most_common():
            print(f"  {100.0 * v / n:5.1f}%  {seconds(v)}  {cat}")
    print(f"top {top} items (share of all threads' processor time in the window, category):")
    for item, n in items.most_common(top):
        print(f"  {100.0 * n / total:5.1f}%  {item}  [{item_cat[item]}]")
    for who, of in (("all", "all threads'"), ("main", "the main thread's")):
        n_of = total if who == "all" else sum(per[main].values()) if main in per else 0
        if not fn[who] or not n_of:
            continue
        print(f"top {top} lifted functions with the helpers and transfers they were found in ({of} processor time in the window; "
              "of it in helpers; the form's source):")
        for entry, n in fn[who].most_common(top):
            print(f"  {100.0 * n / n_of:5.1f}%  {seconds(n)}  {entry}  {100.0 * fn_helped[who][entry] / n:3.0f}%  "
                  f"{fn_tier.get(entry) or src.get(entry, ('?', ''))[0]}")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(64 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_header() -> list[str]:
    """Header lines naming the run samples.tsv is of and the build it ran: its start and length from its "#" lines;
    live.exe and lifted.dll of the run's copy (RUN) by SHA-256, flagged when written after that start (a later run
    replaced them); live.exe's arguments and conditions from ticks/ticks_provenance.json (a --replay run) when it
    names that live.exe."""
    start, _ = sample_clock()
    with open(OUT / "samples.tsv", "rb") as f:
        f.seek(max(0, f.seek(0, 2) - 512))
        last = f.read().decode("utf-8", "replace").splitlines()[-1].split("\t")
    ended = f", ended {int(last[1]) / 1000.0:.1f} s later (its last line)" if last[0] == "#" and len(last) == 5 else \
        ", no end recorded (the profiler was ended)"
    lines = [f"# run: live_profile.exe started live.exe at "
             + (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(start)) if start is not None else "(no start recorded)")
             + f" (samples.tsv's first line){ended}"]
    built, exe_sha = [], None
    for name in ("live.exe", "lifted.dll"):
        path = RUN / name
        if not path.is_file():
            built.append(f"{name} not found")
            continue
        sha = file_sha256(path)
        exe_sha = sha if name == "live.exe" else exe_sha
        late = start is None or path.stat().st_mtime >= start
        built.append(f"{name} sha256 {sha} ({path.stat().st_size} bytes)"
                     + (", WRITTEN AFTER THE RUN STARTED: not what ran" if late else ""))
    lines.append(f"# build: {', '.join(built)}: the run's copy in "
                 + (RUN.relative_to(ROOT).as_posix() if RUN.is_relative_to(ROOT) else str(RUN)))
    prov = OUT / "ticks" / "ticks_provenance.json"
    data = json.loads(prov.read_text(encoding="utf-8")) if prov.is_file() else {}
    image = (data.get("processes") or [{}])[0].get("image", {})
    if exe_sha is not None and image.get("sha256") == exe_sha:
        command = data.get("command", [])
        args = command[command.index(image["path"]) + 1:] if image.get("path") in command else command
        lines.append(f"# run: live.exe's arguments (ticks/ticks_provenance.json, written {data.get('written')}): "
                     + " ".join(args))
        lines.append(f"# run: native stand-ins {'on' if data.get('native') else 'off (--native 0)'}; preferences at "
                     f"start {data.get('preferences_at_start')}; {data.get('profiled', '')}; verdict: {data.get('verdict')}")
    else:
        lines.append("# run: live.exe's arguments not recorded (no ticks/ticks_provenance.json of this live.exe)")
    return lines


def import_times() -> tuple[list[str], list[list[str]]]:
    """live.exe's --import-times report in last_run.txt: its "window:" line and the Direct3D 11 bridge's copies,
    and a row (name, calls, main_ms, others_ms, us_per_call) per [import-time] line."""
    path = OUT / "last_run.txt"
    text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    window = re.search(r"^window:\s+(from frame \d+.*)$", text, re.M)  # not "window: the game's window has ..."
    copies = re.search(r"^window d3d11 bridge copies:\s+(.*)$", text, re.M)
    rows = [list(hit.groups()) for hit in re.finditer(
        r"^\[import-time\] (\S+) calls=(\d+) main_ms=([\d.]+) others_ms=([\d.]+) us_per_call=([\d.]+)$", text, re.M)]
    if window is None or not rows:
        return [], []
    head = [f"# imports: live.exe's --import-times report in last_run.txt, over its own window (\"{window.group(1)}\"), "
            "not the one above"]
    if copies is not None:
        head.append(f"# imports: the Direct3D 11 bridge's copies in that window: {copies.group(1)}")
    head.append("# columns of import: name, calls, milliseconds in the shim on the main thread, on the other threads, "
                "microseconds a call (a shim's time includes guest code it calls back)")
    return head, rows


def write_window(path: Path, w: dict, part: list[tuple], lo: int, hi: int, label: str, top: int, src: dict, mods: dict,
                 hz: float | None, names: dict[str, str], notes: list[str]) -> None:
    """The window's tables as one tab-separated file: "#" lines (the run, the build, the window, the columns), then
    rows whose first field names their table (thread, category, item, function, import)."""
    wall = (hi - lo) / 1000.0
    main, total = w["main"], sum(w["cats"].values())
    procs = (lambda n: f"{n / hz / wall:.4f}") if hz else (lambda n: "-")  # noqa: E731
    tiers = {p: tier for p, tier in src.values()}
    imports_head, imports = import_times()
    lines = [f"# where the processor time of a window of a profiled live run went: scripts/lift/profile_live.py --report "
             f"with the window first given and --write-window {path.name}",
             *run_header(),
             f"# window: {label}: {lo} ms to {hi} ms of samples.tsv ({wall:.3f} s); {look_rounds(part, main)}",
             (f"# clock: the time-stamp counter's {hz / 1e9:.6f} GHz (samples.tsv's last line): the cycles of a second"
              if hz else "# clock: no rate recorded (samples.tsv has no last line): cycles only"),
             *[f"# note: {note}" for note in notes],
             "# kinds: G lifted code, its own instructions (an atomic form a native stand-in's wrapper ran counts as its "
             "own), H helpers and transfers it called, R live.exe (the runner, import shims and bridges), M other "
             "modules, W used before a wait the look found the thread blocked in (where is not seen)",
             "# processors: processor seconds a second of the window; for one thread, the share of the window it ran",
             "# columns of thread: thread, name ([thread] lines of last_run.txt), cycles, processors, G, H, R, M, W",
             "# columns of category: threads (all, or main: the main thread), category, cycles, share of those threads' "
             "processor time, processors",
             f"# columns of item (the {top} busiest of all threads, then of the main thread): threads, item, category, "
             "cycles, share, processors",
             "# columns of function (every lifted function sampled, busiest first): entry, cycles of all threads with the "
             "helpers and transfers it was found in, of them in helpers, share of all threads' processor time, the main "
             "thread's cycles, of them in helpers, source of the form that ran, its tier, module (work/module_map)",
             *imports_head]
    for tid, c in sorted(w["kinds"].items(), key=lambda kv: (-sum(kv[1].values()), kv[0])):
        n = sum(c.values())
        lines.append("\t".join(["thread", tid, names.get(tid, "(no [thread] line)"), str(n), procs(n),
                                *(str(c[k]) for k in "GHRMW")]))
    groups = [("all", w["cats"], w["items"], total)]
    if main in w["per"]:
        groups.append(("main", w["per"][main], w["main_items"], sum(w["per"][main].values())))
    for who, cats, _, of in groups:
        for cat, n in sorted(cats.items(), key=lambda kv: (-kv[1], kv[0])):
            lines.append("\t".join(["category", who, cat, str(n), f"{n / of:.4f}", procs(n)]))
    for who, _, items, of in groups:
        for item, n in sorted(((i, n) for i, n in items.items() if n), key=lambda kv: (-kv[1], kv[0]))[:top]:
            lines.append("\t".join(["item", who, item, w["item_cat"][item], str(n), f"{n / of:.4f}", procs(n)]))
    fn, helped = w["fn"], w["fn_helped"]
    for entry, n in sorted(fn["all"].items(), key=lambda kv: (-kv[1], kv[0])):
        source = w["fn_tier"].get(entry) or src.get(entry, ("?", ""))[0]
        lines.append("\t".join(["function", entry, str(n), str(helped["all"][entry]), f"{n / total:.4f}",
                                str(fn["main"][entry]), str(helped["main"][entry]), source,
                                tiers.get(source, "(no source found)"), mods.get(entry, "(not in the module map)")]))
    lines += ["\t".join(["import", *row]) for row in imports]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def tick_ms(ticks: Path, tick: int, start: float) -> int | None:
    """The millisecond of samples.tsv's clock at which the tick log of tick was last written, None when there is none."""
    for name in (f"sync_logger_tick_{tick}_replay.txt", f"sync_logger_tick_{tick}.txt"):
        if (ticks / name).is_file():
            return int(((ticks / name).stat().st_mtime - start) * 1000.0)
    return None


def report(top: int, phases: list[str], root: Path, windows: list[tuple[str, str, str]] | None = None,
           write: Path | None = None, notes: list[str] | None = None) -> None:
    """write: the first window's tables go there (write_window); notes: "# note:" lines of that file."""
    rows = load_samples()
    if not rows:
        print("no samples")
        return
    src, mods, helpers = sources(root), modules(), helper_names()
    summarise(rows, top, src, mods, write=OUT / "hot_functions.tsv", helpers=helpers)
    start, hz = sample_clock()
    for n, (kind, a, b) in enumerate(windows or []):
        out = dict(write=write, mods=mods, notes=notes) if n == 0 else {}
        if kind == "ms":
            window_report(rows, int(a), int(b), f"ms {a}-{b}", top, src, hz, **out)
            continue
        bounds = [tick_ms(OUT / "ticks", int(t), start) if start is not None else None for t in (a, b)]
        if None in bounds:
            print(f"\n== window ticks {a}-{b}: " + ("samples.tsv has no start time" if start is None else
                                                  f"no tick log of tick {a if bounds[0] is None else b} in {OUT / 'ticks'}")
                  + (f"; {write} not written" if n == 0 and write is not None else ""))
            continue
        window_report(rows, bounds[0], bounds[1], f"ticks {a}-{b} (their tick logs' times)", top, src, hz, **out)
    if not phases:
        return
    start, label = 0, "the start"
    for n, (text, end) in enumerate([*phase_bounds(phases), (None, None)], 1):
        part = [r for r in rows if r[0] >= start and (end is None or r[0] < end)]
        until = "the end" if text is None else f"\"{text}\"" + ("" if end is not None else " (no such line came: to the end)")
        print(f"\n== part {n}: from {label} ({start / 1000.0:.1f} s) to {until}" + (f" ({end / 1000.0:.1f} s)" if end is not None else ""))
        summarise(part, top, src, mods, helpers=helpers)
        if end is None:
            break
        start, label = end, f"\"{text}\""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=ROOT, help="checkout whose generated/lifted/live build is profiled")
    ap.add_argument("--seconds", type=int, default=900, help="end the run after this long")
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--phase", action="append", default=[], metavar="TEXT", help="also report the run in parts (see above)")
    ap.add_argument("--report", action="store_true", help="only sum up the samples already taken")
    ap.add_argument("--replay", type=Path, help="play this battle replay, as battle_ticks.py run --replay does (a fresh profile "
                                                "folder; the tick logs and their provenance go to generated/lifted/live_profile/ticks)")
    ap.add_argument("--ticks", type=int, default=388, help="with --replay: DUMP_TICKLOGS (default 388)")
    ap.add_argument("--window-ticks", nargs=2, action="append", default=[], metavar=("A", "B"),
                    help="also report the time from tick A's tick log to tick B's (needs ticks/ and a samples.tsv with its start)")
    ap.add_argument("--window-ms", nargs=2, action="append", default=[], metavar=("FROM", "TO"),
                    help="also report the time between these milliseconds of samples.tsv")
    ap.add_argument("--write-window", type=Path, metavar="PATH",
                    help="write the first window's tables (the first --window-ticks, else the first --window-ms) to PATH")
    ap.add_argument("--note", action="append", default=[], metavar="TEXT", help="a '# note:' line of --write-window's file")
    ap.add_argument("live_args", nargs="*", help="arguments passed to live.exe (after --)")
    args = ap.parse_args(argv)
    root = args.root.resolve()
    windows = [("ticks", a, b) for a, b in args.window_ticks] + [("ms", a, b) for a, b in args.window_ms]
    if args.write_window is not None and not windows:
        ap.error("--write-window needs --window-ticks or --window-ms")
    if args.report:
        report(args.top, args.phase, root, windows, args.write_window, args.note)
        return 0
    try:
        # <root>'s lock while its build is copied and linked against: not for the run, which uses the copy (module text)
        with live_lock.checkout_lock("profile_live.py (copying and linking against this checkout's build)", root):
            OUT.mkdir(parents=True, exist_ok=True)
            live_private.snapshot(root, RUN)
            live_private.build(root, RUN)
            profiler = build_profiler(root)
            print(link_map(root), flush=True)
    except toolchain.BuildError as error:
        print(str(error)[-4000:], file=sys.stderr)
        return 1
    command = [str(profiler), str(OUT / "samples.tsv"), str(RUN / "lifted.dll"), str(RUN / "live.exe"), "--image", str(RUN / "image.bin"),
               "--game-dir", str(root / "Total War Rome II"), "--profile", str(OUT / "profile"), "--native", "0",
               *args.live_args]  # the stand-ins off, as before they were on by default (--live-args --native 1: on)
    env, prefs_at_start = None, None
    if args.replay:  # a fresh profile, as battle_ticks.py run makes it, and the same environment it gives live.exe
        import battle_ticks
        shutil.rmtree(OUT / "profile", ignore_errors=True)
        shutil.rmtree(OUT / "ticks", ignore_errors=True)
        battle_ticks.seed_profile(root / "generated" / "lifted" / "live" / "profile", OUT / "profile")
        rome2 = OUT / "profile" / "The Creative Assembly" / "Rome2"
        prefs = rome2 / "scripts" / "preferences.script.txt"
        prefs_at_start = (f"sha256 {battle_ticks.sha256(prefs)} (from {root / 'generated' / 'lifted' / 'live' / 'profile'})"
                          if prefs.is_file() else "none")
        (rome2 / "replays").mkdir(parents=True, exist_ok=True)
        shutil.copy2(args.replay, rome2 / "replays" / "det_input.replay")
        (rome2 / "scripts").mkdir(parents=True, exist_ok=True)
        (rome2 / "scripts" / "user.script.txt").write_bytes(battle_ticks.script_bytes(battle_ticks.switches(args.ticks, True)))
        stop = OUT / "stop_at_last_tick"  # live.exe ends its run, with its report, once the last tick is logged
        stop.unlink(missing_ok=True)
        command += ["--stop-file", str(stop)]
        last = (rome2 / "logs" / f"sync_logger_tick_{args.ticks - 1}_replay.txt", rome2 / "logs" / f"sync_logger_tick_{args.ticks - 1}.txt")

        def watch() -> None:
            while not any(p.exists() for p in last):
                time.sleep(2)
            stop.write_bytes(b"")

        threading.Thread(target=watch, daemon=True).start()
    elif not (OUT / "profile").exists():  # start from the preferences the build's own runs use
        shutil.copytree(root / "generated" / "lifted" / "live" / "profile", OUT / "profile")
    pids: list[int] = []
    with live_lock.acquire("live.exe (profile_live.py)"):
        print(run_log.launcher_line(RUN / "live.exe", env), flush=True)
        try:
            run_log.run(command, OUT / "last_run.txt", timeout=args.seconds, times=OUT / "line_times.tsv", env=env,
                        started=lambda proc: (pids.append(proc.pid), print(run_log.allow_foreground(proc.pid), flush=True)))
            verdict = "live.exe ended"
        except subprocess.TimeoutExpired:  # run_log ended live_profile.exe and live.exe with it
            print(f"the run was ended after {args.seconds} s")
            verdict = f"ended after {args.seconds} s"
    if args.replay:
        import battle_ticks
        import provenance
        ticks = OUT / "ticks"
        ticks.mkdir(exist_ok=True)
        logs = OUT / "profile" / "The Creative Assembly" / "Rome2" / "logs"
        for f in logs.iterdir() if logs.is_dir() else []:
            if f.is_file() and f.name.startswith(("sync_logger_tick_", "replay_desync")):
                shutil.copy2(f, ticks / f.name)
        battle_ticks.write_tick_provenance(ticks, "lifted", [provenance.describe_image(RUN / "live.exe", None, 64)], command=command,
                                           game_arguments=[], native=False, preferences_at_start=prefs_at_start, verdict=verdict,
                                           profiled=f"under live_profile.exe (pid {pids[0] if pids else '?'}), a private build of {root}")
        print(f"{len(list(ticks.glob('sync_logger_tick_*.txt')))} tick logs in {ticks}"
              + (", REPLAY DESYNC reported by the engine" if (ticks / battle_ticks.DESYNC).exists() else ""))
    report(args.top, args.phase, root, windows, args.write_window, args.note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
