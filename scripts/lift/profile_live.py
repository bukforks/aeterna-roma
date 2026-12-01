"""Profiles a live run: which lifted functions, shims and modules the time goes to.

    python scripts/lift/profile_live.py [--root <checkout>] [--seconds N] [--top N] [--phase TEXT ...] [-- arguments for live.exe]

Samples a live.exe of its own (scripts/lift/live_private.py) on a copy of <checkout>'s lifted.dll (default: this
checkout) with port/lifted_live/live_profile.c, so the working build can be rebuilt and run meanwhile: <checkout>'s
lock (live_lock.checkout_lock) is held only while its build is copied and linked against. The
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
"""
from __future__ import annotations

import argparse
import collections
import re
import shutil
import subprocess
import sys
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
            continue  # the line being written when the run was ended
        rows.append((int(fields[0]), fields[1], fields[2], fields[3], int(fields[4]), *fields[5:]))
    return rows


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


def summarise(rows: list[tuple], top: int, src: dict, mods: dict, write: Path | None = None) -> None:
    by_kind: collections.Counter = collections.Counter()
    by_thread: collections.Counter = collections.Counter()
    guest: collections.Counter = collections.Counter()
    helper: collections.Counter = collections.Counter()
    other: collections.Counter = collections.Counter()
    via: collections.Counter = collections.Counter()
    for ms, tid, kind, name, weight, *rest in rows:
        if rest:
            via[(name, rest[0], rest[1])] += weight
        by_kind[kind] += weight
        by_thread[tid] += weight
        if kind in "GH":
            guest[name] += weight
            helper[name] += weight if kind == "H" else 0
        else:
            other[(kind, name)] += weight
    total = sum(by_kind.values())
    if not total:
        print("no samples")
        return
    share = lambda n: f"{100.0 * n / total:5.1f}%"  # noqa: E731
    span = (rows[-1][0] - rows[0][0]) / 1000.0
    print(f"{len(rows)} looks at running threads over {span:.0f} s ({rows[0][0] / 1000.0:.1f} s to {rows[-1][0] / 1000.0:.1f} s), "
          f"{len(by_thread)} threads; the busiest used " + ", ".join(f"{share(n).strip()}" for _, n in by_thread.most_common(4))
          + " of the processor time")
    print(f"lifted code {share(by_kind['G'] + by_kind['H'])} (its own instructions {share(by_kind['G'])}, helpers it calls "
          f"{share(by_kind['H'])}), runner and shims {share(by_kind['R'])}, elsewhere {share(by_kind['M'])}")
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
    print(f"top {top} lifted functions (share of all processor time, of it in helpers, source, module):")
    for name, n, h, _ in rows_out[:top]:
        print(f"  {name}  {share(n)}  {100.0 * h / n:3.0f}%  {src.get(name, ('?', ''))[0]}  {mods.get(name, '(not in the module map)')}")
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
        for name, n in guest.items():
            path, kind = src.get(name, ("(no source found)", "(no source found)"))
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


def report(top: int, phases: list[str], root: Path) -> None:
    rows = load_samples()
    if not rows:
        print("no samples")
        return
    src, mods = sources(root), modules()
    summarise(rows, top, src, mods, write=OUT / "hot_functions.tsv")
    if not phases:
        return
    start, label = 0, "the start"
    for n, (text, end) in enumerate([*phase_bounds(phases), (None, None)], 1):
        part = [r for r in rows if r[0] >= start and (end is None or r[0] < end)]
        until = "the end" if text is None else f"\"{text}\"" + ("" if end is not None else " (no such line came: to the end)")
        print(f"\n== part {n}: from {label} ({start / 1000.0:.1f} s) to {until}" + (f" ({end / 1000.0:.1f} s)" if end is not None else ""))
        summarise(part, top, src, mods)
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
    ap.add_argument("live_args", nargs="*", help="arguments passed to live.exe (after --)")
    args = ap.parse_args(argv)
    root = args.root.resolve()
    if args.report:
        report(args.top, args.phase, root)
        return 0
    try:
        # <root>'s lock while its build is copied and linked against: not for the run, which uses the copy (module text)
        with live_lock.checkout_lock("profile_live.py (copying and linking against this checkout's build)", root):
            OUT.mkdir(parents=True, exist_ok=True)
            live_private.snapshot(root, RUN)
            live_private.build(root, RUN)
            profiler = build_profiler(root)
    except toolchain.BuildError as error:
        print(str(error)[-4000:], file=sys.stderr)
        return 1
    command = [str(profiler), str(OUT / "samples.tsv"), str(RUN / "lifted.dll"), str(RUN / "live.exe"), "--image", str(RUN / "image.bin"),
               "--game-dir", str(root / "Total War Rome II"), "--profile", str(OUT / "profile"), *args.live_args]
    if not (OUT / "profile").exists():  # start from the preferences the build's own runs use
        shutil.copytree(root / "generated" / "lifted" / "live" / "profile", OUT / "profile")
    with live_lock.acquire("live.exe (profile_live.py)"):
        print(run_log.launcher_line(RUN / "live.exe"), flush=True)
        try:
            run_log.run(command, OUT / "last_run.txt", timeout=args.seconds, times=OUT / "line_times.tsv",
                        started=lambda proc: print(run_log.allow_foreground(proc.pid), flush=True))
        except subprocess.TimeoutExpired:  # run_log ended live_profile.exe and live.exe with it
            print(f"the run was ended after {args.seconds} s")
    report(args.top, args.phase, root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
