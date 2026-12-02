"""Builds and runs the live runner: every lifted function linked into one x64 DLL, plus the runner that drives it.

    python scripts/lift/build_live.py              lift everything, build lifted.dll and live.exe
    python scripts/lift/build_live.py --exe-only   rebuild live.exe (loader, dispatch loop, import shims)
    python scripts/lift/build_live.py --run        build, then run once (in a shared live-run slot)
    python scripts/lift/build_live.py --run --exclusive   the same with the machine to the run alone (a speed figure)
    python scripts/lift/build_live.py --run --run-only   run the live.exe and lifted.dll there are, building nothing
                                                   (gate.py builds before it takes the live-run slot)
    python scripts/lift/build_live.py --run --discover   code the run reaches outside the inventory is added to
                                                   port/lifted_live/extra_functions.tsv (live_extra.py) and the run
                                                   repeated, at most --max-rounds times
    python scripts/lift/build_live.py --run --record     the status also goes to port/lifted_live/status.json, and
                                                   the run's log is kept outside the checkout (run_archive.py)
    python scripts/lift/build_live.py --log-at 0x100edd70[,...]   also probe these guest addresses (live_probes.py)
    python scripts/lift/build_live.py --run --lock-wait 600   wait at most 600 s for this checkout's lock and the
                                                   live-run slot; exit code 3 when one is not free by then
    python scripts/lift/build_live.py --run --stall 900  no line from live.exe for 900 s: its guest threads are
                                                   dumped (guest_threads.py) and the run ended
    python scripts/lift/build_live.py --run --run-only --exe <folder>/live.exe   run a copy of live.exe and
                                                   lifted.dll at another path (Windows keeps a compatibility layer by
                                                   path); its log and status are this folder's as for any run

Output in generated/lifted/live/ (git-ignored):

    core/batch*.c, batch.h   the inventory's lifted functions and thunks (scripts/lift/build_batch.py)
    core/live_extra.c        lifted functions of port/lifted_live/extra_functions.tsv
    core/live_ranges.c       address range -> owning function
    core/live_probes.c       the probe table and probed copies of inventory functions (live_probes.py)
    lifted.dll               the lifted functions and port/lifted_live/live_rt.c
    live.exe                 port/lifted_live/live_main.c
    image.bin                the mapped image the runner loads
    last_run.txt             output of the last run, written as it comes (run_log.py)
    live_cov.txt             the functions and instructions the last run executed (live.exe --cov-out; read by
                             live_verify.py live-gaps)
    line_times.tsv           each line of it with the milliseconds since the start (scripts/lift/fps_report.py)
    stall_dump.txt           with --stall, the guest threads of a run that stalled (kept until a run has the slot)
    status.json              the last run's status: counts, REACHED lines, the log's and binaries' sha256, the command
                             and live.exe's arguments, the client area and live.exe's compatibility layer when the run
                             started and when it ended (run_log.compat_layer, read in the slot; the launcher prints the
                             first before the run), the checkout's commit and whether tracked files other than the
                             records (run_archive.RECORDS) differed from it (the committed port/lifted_live/status.json
                             is written only with --record, and by gate.py --record), and the desktop's display mode
                             before and after the run (display_mode_before, display_mode_after, read in the slot) with
                             display_mode_changed: why the run counts as one that changed it, or null

No run may change the desktop's display mode. --run reads it before and after the run, live.exe's report says whether it
changed (run_log.display_mode_change), and a run that changed it makes the exit code 1 with a "FAILED:" line.

The inventory's lifted sources are reused while core/.lift_stamp says the tools that wrote them are this checkout's
(LIFT_SOURCES, the capstone version, the image and the inventory rows read); otherwise, and with --relift, they are
lifted again, and a source whose text comes out the same keeps its object and its time, so only changed shards
recompile. Before anything is linked, core/functions.tsv must give every inventory function the lift_sha256 the
verified ledger (port/lifted/ledger_part*.tsv) has, and no function, inventory or extra, may have untranslated
instructions (--allow-untranslated lets those through); --check-core shows that comparison without building. A core
object is recompiled when its source, its flags (core/.live_cflags) or a header it includes (core/.live_deps.json,
live_deps.py) changes. Each run holds a live-run slot (live_lock.py) while it lasts, and a build or run holds the lock
of this checkout (live_lock.checkout_lock) for all it does: a second one in the same checkout waits. The slot is a
shared one: an ordinary functional run may share the machine with other ordinary runs (the owner's decision of
2026-12-01). --exclusive, and --record, take the machine to the run alone (every slot): a run whose times are a speed
figure, or whose status is recorded. status.json's live_slot says which the run had ("shared" or "exclusive"; a run
started by a holder, such as gate.py's, has its holder's), and fps_report.py takes a shared run's rates as not valid
for timing.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import hashlib
import heapq
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import capstone
import live_deps
import live_extra
import live_lock
import live_ops
import live_probes
import run_archive
import run_log
import toolchain
from build_batch import _thunk_definition, _write, build_batch
from image import GENERATED, IMAGE_PATH, ROOT, flat_image_path, load_functions
from lifter import function_name, lift_function
from meta import build_meta

LIVE_DIR = ROOT / "port" / "lifted_live"
NATIVE_DIR = ROOT / "port" / "native"
FAST_INC = LIVE_DIR / "fast_inc"
HOT_PATH = LIVE_DIR / "hot_functions.tsv"
OUT = GENERATED / "live"
CORE = OUT / "core"
EXPORTS = (
    "lift_ctx_create", "lift_set_image", "lift_set_env", "lift_set_thunks",
    "lift_leave", "live_core_get", "live_fp_enter",
    "live_ctx_create_worker", "live_ctx_destroy_worker", "live_native_set",
    "live_probe_set", "live_native_counts", "live_native_capture_open", "live_native_capture_counts",
    "live_native_tiles_stats", "live_native_skip",
)
LIVE_GEN_CFLAGS = ["/nologo", "/std:c17", "/TC", "/W0", "/O2", "/guard:cf-", "/GS-", "/bigobj"]
EXTRA_SHARD_FUNCS = 600
HOT_SHARD_FUNCS = 16
HOT_SHARD_CHARS = 180_000
EXE_CFLAGS = ["/nologo", "/std:c17", "/TC", "/W3", "/O2", "/Z7", "/guard:cf-", "/GS-", "/D_CRT_SECURE_NO_WARNINGS"]
STACK = 64 << 20
# Both links, and the compile of live_main.c (whose /Z7 debug information the link takes in), are reproducible: the same
# sources give the same lifted.dll, lifted.lib and live.exe, byte for byte (the PE timestamp and the debug record's GUID
# are hashes of the output, not the time). A watched record names the SHA-256 of
# the live.exe and lifted.dll it was made with (provenance.py), and gate.py builds before its run, so without this a
# record made of one commit's build stopped matching at the next build of the same commit.
LINK_REPRO = "/Brepro"
# What writes core/batch*.c: build_batch.py and the modules it lifts with (build_batch.py's imports, lifter.py's, meta.py's).
# Not toolchain.py (compiler flags: core/.live_cflags), nor live_ops.py and live_probes.py (they shape only the forms
# write_extra lifts again on every build).
LIFT = Path(__file__).resolve().parent
LIFT_SOURCES = ("lifter.py", "meta.py", "image.py", "build_batch.py", "ops/*.py")
LEDGERS = tuple(ROOT / "port" / "lifted" / f"ledger_part{n}.tsv" for n in (1, 2))
MISSING_CODE = re.compile(r"^STOP: (?:no lifted code at ([0-9a-f]{8})|([0-9a-f]{8}) is not an instruction of the function)", re.M)


def flatten_ranges(functions) -> list[tuple[int, int, int]]:
    """Disjoint (lo, hi, function index) ascending. Where bodies overlap, the range that starts last owns the bytes."""
    spans = sorted((lo, hi, i) for i, f in enumerate(functions) for lo, hi in f.ranges)
    points = sorted({p for lo, hi, _ in spans for p in (lo, hi)})
    out: list[list[int]] = []
    active: list[tuple[int, int, int]] = []  # (-lo, function index, hi)
    k = 0
    for a, b in zip(points, points[1:]):
        while k < len(spans) and spans[k][0] <= a:
            heapq.heappush(active, (-spans[k][0], spans[k][2], spans[k][1]))
            k += 1
        while active and active[0][2] <= a:
            heapq.heappop(active)
        if not active:
            continue
        owner = active[0][1]
        if out and out[-1][2] == owner and out[-1][1] == a:
            out[-1][1] = b
        else:
            out.append([a, b, owner])
    return [tuple(r) for r in out]


def write_ranges(functions) -> int:
    """functions: every linked function, ascending by entry (the order of the runner's merged table)."""
    ranges = flatten_ranges(functions)
    lines = ["/* Generated by scripts/lift/build_live.py. */", '#include "live.h"', "", "const live_range live_ranges[] = {"]
    lines += [f"    {{0x{lo:08x}u, 0x{hi:08x}u, {fn}u}}," for lo, hi, fn in ranges] or ["    {0u, 0u, 0u},"]
    lines += ["};", f"const uint32_t live_range_count = {len(ranges)}u;"]
    _write_if_changed(CORE / "live_ranges.c", "\n".join(lines) + "\n")
    return len(ranges)


def atomic_functions(functions, extras) -> list:
    """The inventory functions that need an atomic/live-only form (live_ops.py); cached in core/atomic.tsv."""
    path = CORE / "atomic.tsv"
    ops_path = Path(live_ops.__file__)
    if not path.exists() or path.stat().st_mtime < ops_path.stat().st_mtime:
        entries, unhandled = live_ops.scan([*functions, *extras])
        if unhandled:
            raise toolchain.BuildError("LOCK-prefixed instructions without an atomic form:\n" + "\n".join(unhandled[:40]))
        _write(path, "".join(f"{entry:08x}\n" for entry in entries))
    wanted = {int(line, 16) for line in path.read_text().split()}
    return [f for f in functions if f.addr in wanted]


def _write_if_changed(path: Path, text: str) -> None:
    if path.exists() and path.read_text(encoding="ascii", errors="replace") == text:
        return
    _write(path, text)


def load_hot() -> set[int]:
    if not HOT_PATH.exists():
        return set()
    out = set()
    for line in HOT_PATH.read_text(encoding="ascii").splitlines():
        s = line.split("#", 1)[0].strip()
        if not s or s.startswith("entry"):
            continue
        out.add(int(s.split()[0], 16))
    return out


def _cleanup_shards(prefix: str, keep_count: int, keep_exact: set[str] = frozenset()) -> None:
    pat = re.compile(rf"^{re.escape(prefix)}_(\d+)\.c$")
    for old in list(CORE.glob(f"{prefix}*.c")):
        if old.name in keep_exact:
            continue
        m = pat.fullmatch(old.name)
        if not m or int(m.group(1)) >= keep_count:
            old.unlink(missing_ok=True)
            old.with_suffix(".obj").unlink(missing_ok=True)


def _shard_text(chunks, declared: set[str], *includes: str) -> str:
    """A live_extra_NN.c or live_hot_NN.c: batch.h, live.h, the thunks its functions use that batch.h does not declare,
    includes, the functions. Not live_extra.h, which declares every extra function and so changes in each --run round
    that adds one: a shard that included it would recompile then (live_deps.py) though its text is the same, and the
    lifted functions call no other by name (they go through c->eip and the dispatch), so only the table needs it."""
    used = sorted({name for _, names in chunks for name in names} - declared)
    head = ["/* Generated by scripts/lift/build_live.py. */", '#include "batch.h"', '#include "live.h"']
    head += [f"LIFT_THUNK_DECL({name});" for name in used] + [*includes, ""]
    return "\n".join(head + [text for text, _ in chunks]) + "\n"


def write_extra(functions, extras, atomic, hot_set, probes=()) -> tuple[list[int], int, dict[int, list[int]]]:
    """Lifts into sharded core/live_extra_NN.c (/Od), core/live_hot_NN.c (/O2 + fast_inc), live_extra_table.c and
    live_probes.c (live_probes.py). Returns (extra entries with untranslated instructions, hot_count, probe address ->
    entries that hold it)."""
    declared = set(re.findall(r"LIFT_THUNK_DECL\((\w+)\)", (CORE / "batch.h").read_text()))
    inv_map = {f.addr: f for f in functions}
    extra_map = {f.addr: f for f in extras}
    hot_active = {a for a in hot_set if a in inv_map or a in extra_map}
    targets = {f.addr: f for f in [*extras, *atomic]}
    for a in hot_active:
        targets[a] = inv_map[a] if a in inv_map else extra_map[a]
    for a in live_ops.NATIVE:
        if a not in inv_map:
            raise toolchain.BuildError(f"live_ops.NATIVE {a:08x} is not an inventory function (or not in --slice)")
        targets[a] = inv_map[a]
    probed = {f.addr for f in live_probes.holders(list(probes), functions) if f.addr not in targets}
    for a in probed:
        targets[a] = inv_map[a]

    thunks: dict[str, tuple[bytes, int]] = {}
    cold_code, hot_code, probe_code, decls, table, bad = [], [], [], [], [], []
    where: dict[int, list[int]] = {}
    for fn in sorted(targets.values(), key=lambda f: f.addr):
        sse_ctx = live_ops.fast_sse() if fn.addr in hot_active else contextlib.nullcontext()
        with live_ops.atomic(), sse_ctx:
            lifted = lift_function(build_meta(fn))
        name, text = function_name(fn.addr), lifted.code
        text, held = live_probes.insert(text, list(probes))
        for a in held:
            where.setdefault(a, []).append(fn.addr)
        if fn.addr in probed and not held:
            continue  # the range holds a probe address that is not an instruction of this function
        is_override = fn.addr in inv_map
        if is_override:
            prefix = "probed" if fn.addr in probed else "atomic"
            text = text.replace(f"void {name}(", f"void {prefix}_{fn.addr:08x}(", 1)
            name = f"{prefix}_{fn.addr:08x}"
        elif lifted.unsupported:
            bad.append(fn.addr)
        if fn.addr in live_ops.NATIVE:
            # A native stand-in hands calls to this form and is not returned to (live_native.c): the form leaves through
            # lift_leave itself, called as (lift_leave)(c), which live_only.h's macro does not take.
            if text.count(LEAVE) != 1:
                raise toolchain.BuildError(f"atomic_{fn.addr:08x}: not one '{LEAVE!r}' to keep for live_native.c")
            text = text.replace(LEAVE, LEAVE.replace("lift_leave(c)", "(lift_leave)(c)"))
        thunks.update(lifted.thunks)
        if fn.addr in probed:
            probe_code.append(text)
        elif fn.addr in hot_active:
            hot_code.append((text, set(lifted.thunks)))
        else:
            cold_code.append((text, set(lifted.thunks)))
        decls.append(f"void {name}(lift_ctx *c);")
        row_fn = name
        if fn.addr in live_ops.NATIVE:  # port/native/live_native.c; n_insn stays the lifted body's (its coverage)
            row_fn = f"live_native_{fn.addr:08x}"
            decls.append(f"void {row_fn}(lift_ctx *c);")
        table.append(f"    {{0x{fn.addr:08x}u, {row_fn}, {lifted.n_insn}u}},")
    missing = [f"{a:08x}" for a in probes if a not in where]
    if missing:
        raise toolchain.BuildError("probes at no instruction of a linked function (not in the inventory, --slice or "
                                   "port/lifted_live/extra_functions.tsv, or inside an instruction): " + " ".join(missing))

    names = sorted(thunks)
    hdr = ["/* Generated by scripts/lift/build_live.py. */", '#include "batch.h"', '#include "live.h"', ""]
    hdr += [f"LIFT_THUNK_DECL({n});" for n in names if n not in declared] + [""] + decls
    _write_if_changed(CORE / "live_extra.h", "\n".join(hdr) + "\n")

    extra_idx = 0
    for start in range(0, len(cold_code), EXTRA_SHARD_FUNCS):
        shard = _shard_text(cold_code[start:start + EXTRA_SHARD_FUNCS], declared)
        _write_if_changed(CORE / f"live_extra_{extra_idx:02d}.c", shard)
        extra_idx += 1

    hot_idx = 0
    cur_hot, cur_chars = [], 0
    for chunk in hot_code:
        if cur_hot and (len(cur_hot) >= HOT_SHARD_FUNCS or cur_chars + len(chunk[0]) > HOT_SHARD_CHARS):
            _write_if_changed(CORE / f"live_hot_{hot_idx:02d}.c", _shard_text(cur_hot, declared, '#include "live_sse.h"'))
            hot_idx += 1
            cur_hot, cur_chars = [], 0
        cur_hot.append(chunk)
        cur_chars += len(chunk[0])
    if cur_hot:
        _write_if_changed(CORE / f"live_hot_{hot_idx:02d}.c", _shard_text(cur_hot, declared, '#include "live_sse.h"'))
        hot_idx += 1

    tbl = ["/* Generated by scripts/lift/build_live.py. */", '#include "live_extra.h"', ""]
    tbl += [_thunk_definition(n, thunks[n][0]) for n in names if n not in declared] + [""]
    tbl += ["const lift_fn_entry live_extra_fns[] = {"] + (table or ["    {0u, 0, 0u},"])
    tbl += ["};", f"const uint32_t live_extra_fn_count = {len(table)}u;", "", "const lift_thunk_desc live_extra_thunks[] = {"]
    tbl += [f"    {{{n}, {len(thunks[n][0])}u, 0x{thunks[n][1]:02x}u}}," for n in names] or ["    {0, 0u, 0u},"]
    tbl += ["};", f"const uint32_t live_extra_thunk_count = {len(names)}u;"]
    _write_if_changed(CORE / "live_extra_table.c", "\n".join(tbl) + "\n")
    _write_if_changed(CORE / "live_probes.c", live_probes.table(list(probes), probe_code))

    _cleanup_shards("live_extra", extra_idx, {"live_extra_table.c"})
    _cleanup_shards("live_hot", hot_idx)
    (CORE / "live_extra.obj").unlink(missing_ok=True)
    return bad, len(hot_code), where


COLD_INC = (toolchain.RUNTIME_DIR, LIVE_DIR)  # a core object's /I directories, in cl's order
HOT_INC = (FAST_INC, *COLD_INC)
# Both compiles of compile_core, and only those (not LIVE_GEN_CFLAGS or toolchain.GENERATED_CFLAGS, which the ledgers
# key): port/lifted_live/live_only.h, found through the /I path, makes a lifted function leave by return.
LIVE_ONLY = "live_only.h"
LIVE_ONLY_CFLAGS = [f"/FI{LIVE_ONLY}"]
LEAVE = "\nleave:\n    lift_leave(c);\n"  # where every generated function leaves (lifter.py)


def _core_cflags_stamp() -> str:
    return (f"hot={' '.join([*LIVE_GEN_CFLAGS, *LIVE_ONLY_CFLAGS])}\n"
            f"cold={' '.join([*toolchain.GENERATED_CFLAGS, *LIVE_ONLY_CFLAGS])}\n")


def compile_core(adopt_headers: bool = False) -> list[Path]:
    """Compiles the core sources whose object is missing or older than the source, was compiled with other flags
    (.live_cflags) or with other headers (.live_deps.json, live_deps.py). adopt_headers: an object without a record
    of its headers is taken to match the headers there are now."""
    sources = sorted(CORE.glob("*.c"))
    stamp_path = CORE / ".live_cflags"
    stamp = _core_cflags_stamp()
    old_lines = dict(line.split("=", 1) for line in stamp_path.read_text(encoding="ascii", errors="replace").splitlines() if "=" in line) if stamp_path.exists() else {}
    cur_lines = dict(line.split("=", 1) for line in stamp.splitlines() if "=" in line)
    force_hot = old_lines.get("hot") != cur_lines.get("hot")
    force_cold = old_lines.get("cold") != cur_lines.get("cold")
    deps = live_deps.Deps(CORE / ".live_deps.json", forced=(LIVE_ONLY,))
    deps.forget_missing(s.name for s in sources)
    include = lambda s: HOT_INC if s.name.startswith("live_hot_") else COLD_INC  # noqa: E731
    stale, for_headers, n_headers = [], collections.Counter(), 0
    for s in sources:
        obj = s.with_suffix(".obj")
        if (force_hot if s.name.startswith("live_hot_") else force_cold) or not obj.exists() or obj.stat().st_mtime < s.stat().st_mtime:
            stale.append(s)
        elif why := deps.reason(s, obj, include(s), adopt_headers):
            stale.append(s)
            for_headers.update(why)
            n_headers += 1
    if n_headers:
        print(f"{n_headers} core objects recompile for their headers ("
              + ", ".join(f"{why}: {n}" for why, n in for_headers.most_common()) + ")", flush=True)
    deps.save()
    if stale:
        for s in stale:
            deps.will_compile(s, include(s))
        stale_hot = [s for s in stale if s.name.startswith("live_hot_")]
        stale_cold = [s for s in stale if not s.name.startswith("live_hot_")]
        if stale_cold:
            mp = ["/MP"] if len(stale_cold) > 4 else []
            toolchain.run_tool(
                ["cl", *toolchain.GENERATED_CFLAGS, *LIVE_ONLY_CFLAGS, *mp, "/c", *[f"/I{d}" for d in COLD_INC],
                 *[s.name for s in stale_cold]],
                cwd=CORE,
            )
        if stale_hot:
            mp = ["/MP"] if len(stale_hot) > 4 else []
            toolchain.run_tool(
                ["cl", *LIVE_GEN_CFLAGS, *LIVE_ONLY_CFLAGS, *mp, "/c", *[f"/I{d}" for d in HOT_INC],
                 *[s.name for s in stale_hot]],
                cwd=CORE,
            )
        _write_if_changed(stamp_path, stamp)
        deps.compiled()
    return [s.with_suffix(".obj") for s in sources]


def link_dll(objs: list[Path]) -> None:
    rt = OUT / "live_rt.obj"
    toolchain.run_tool(["cl", *toolchain.RUNTIME_CFLAGS, "/c", f"/I{toolchain.RUNTIME_DIR}", f"/Fo{rt}",
                        str(LIVE_DIR / "live_rt.c")], cwd=OUT)
    native = OUT / "live_native.obj"
    toolchain.run_tool(["cl", *toolchain.RUNTIME_CFLAGS, "/c", f"/I{toolchain.RUNTIME_DIR}", f"/Fo{native}",
                        str(NATIVE_DIR / "live_native.c")], cwd=OUT)
    rsp = OUT / "lifted.rsp"
    _write(rsp, "\n".join(f'"{o}"' for o in [rt, native, *objs]) + "\n")
    toolchain.run_tool(["link", "/nologo", "/DLL", "/INCREMENTAL:NO", "/GUARD:NO", LINK_REPRO, f"/OUT:{OUT / 'lifted.dll'}",
                        f"/IMPLIB:{OUT / 'lifted.lib'}", *[f"/EXPORT:{name}" for name in EXPORTS], f"@{rsp}"], cwd=OUT)


def build_exe() -> None:
    # link updates a live.pdb that is there, and /Brepro's hash then takes in what the old one held: removed first, the
    # same sources give the same live.exe (the PDB itself still differs from build to build; live.exe names it by path).
    (OUT / "live.pdb").unlink(missing_ok=True)
    toolchain.run_tool(["cl", *EXE_CFLAGS, LINK_REPRO, f"/I{toolchain.RUNTIME_DIR}", f"/Fo{OUT / 'live_main.obj'}",
                        f"/Fe{OUT / 'live.exe'}", str(LIVE_DIR / "live_main.c"), "/link", "/INCREMENTAL:NO", "/DEBUG", LINK_REPRO,
                        f"/STACK:{STACK}", str(OUT / "lifted.lib")], cwd=OUT)


def _digest(path: Path) -> str:
    """sha256 with line ends made LF, as batch_verify hashes the tool sources: a CRLF working copy stamps like an LF one."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def lift_stamp(functions) -> dict:
    """What decides the text of core/batch*.c: the lifting modules (LIFT_SOURCES), capstone, the image, and the
    inventory rows lifted (the columns image.load_functions reads)."""
    rows = "".join(f"{f.addr:08x} {f.ranges} {f.sha256} {f.pop_bytes} {f.fp_ret}\n" for f in functions)
    return {"files": {p.relative_to(LIFT).as_posix(): _digest(p) for pattern in LIFT_SOURCES for p in sorted(LIFT.glob(pattern))},
            "capstone": capstone.__version__,
            "image": hashlib.sha256(IMAGE_PATH.read_bytes()).hexdigest(),
            "inventory": hashlib.sha256(rows.encode("utf-8")).hexdigest()}


def relift_reason(relift: bool, stamp: dict) -> str | None:
    """Why core/ must be lifted again before it is linked, or None when it was lifted by the tools of the stamp given."""
    if relift:
        return "--relift"
    if not (CORE / "functions.tsv").exists():
        return "no core/functions.tsv"
    try:
        old = json.loads((CORE / ".lift_stamp").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "no core/.lift_stamp: the tools that lifted core/ are not known"
    old_files = old.get("files", {})
    changed = [n for n in sorted(old_files.keys() | stamp["files"].keys()) if old_files.get(n) != stamp["files"].get(n)]
    changed += [key for key in stamp if key != "files" and old.get(key) != stamp[key]]
    return f"core/ was lifted by other tools ({', '.join(changed)} changed)" if changed else None


def relift(entries, jobs) -> tuple:
    """build_batch into core/. A source that comes out byte for byte as it was gets its time back, and its object
    (build_batch removes every batch*.obj), so compile_core recompiles only the shards whose text changed. Returns
    the batch and how many sources kept their objects."""
    aside = CORE / ".relift_objs"
    shutil.rmtree(aside, ignore_errors=True)
    before = {}
    if CORE.exists():
        aside.mkdir()
        for src in [CORE / "batch.h", *CORE.glob("batch*.c")]:
            if src.exists():
                before[src.name] = (hashlib.sha256(src.read_bytes()).hexdigest(), src.stat().st_mtime_ns)
        for obj in CORE.glob("batch*.obj"):
            os.replace(obj, aside / obj.name)
    batch = build_batch(entries, CORE, None, jobs=jobs, build=False)
    kept = 0
    for name, (digest, mtime) in before.items():
        src = CORE / name
        if src.exists() and hashlib.sha256(src.read_bytes()).hexdigest() == digest:
            os.utime(src, ns=(mtime, mtime))
            if (aside / src.with_suffix(".obj").name).exists():
                os.replace(aside / src.with_suffix(".obj").name, src.with_suffix(".obj"))
                kept += 1
    shutil.rmtree(aside, ignore_errors=True)
    return batch, kept


def core_mismatch(entries=None) -> tuple[list[int], list[int]]:
    """Of the entries given (default: all of core/functions.tsv): those whose lift_sha256 is not the one the verified
    ledger (LEDGERS) has for them, or that the ledger lacks; and those with untranslated instructions."""
    ledger = {}
    for path in LEDGERS:
        with open(path, encoding="utf-8") as fh:
            columns = fh.readline().rstrip("\n").split("\t")
            at, digest = columns.index("address"), columns.index("lift_sha256")
            for line in fh:
                cells = line.rstrip("\n").split("\t")
                ledger[int(cells[at], 16)] = cells[digest]
    wanted = None if entries is None else set(entries)
    differ, unsupported = [], []
    for line in (CORE / "functions.tsv").read_text(encoding="ascii").splitlines()[1:]:
        entry, _, lift_sha256, n_unsupported = line.split("\t")
        addr = int(entry, 16)
        if wanted is not None and addr not in wanted:
            continue
        if ledger.get(addr) != lift_sha256:
            differ.append(addr)
        if int(n_unsupported):
            unsupported.append(addr)
    return differ, unsupported


def _first(entries, n: int = 12) -> str:
    return " ".join(f"{e:08x}" for e in entries[:n]) + (" ..." if len(entries) > n else "")


def inventory(args) -> list:
    functions = list(load_functions())
    return functions[args.slice[0]:args.slice[0] + args.slice[1]] if args.slice else functions


def ensure_core(functions, args, timings) -> None:
    """core/ holds the inventory as this checkout's lifter writes it (lifted again when relift_reason says so) and as
    the ledger verified it, with no untranslated instructions unless args.allow_untranslated."""
    entries = [f.addr for f in functions]
    stamp = lift_stamp(functions)
    reason = relift_reason(args.relift, stamp)
    if reason:
        print(f"lifting the inventory again: {reason}", flush=True)
        (CORE / "atomic.tsv").unlink(missing_ok=True)
        (CORE / ".lift_stamp").unlink(missing_ok=True)  # a lift that fails leaves none: the next build lifts again
        t0 = time.perf_counter()
        batch, kept = relift(entries, args.jobs)
        timings["lift"] = timings.get("lift", 0.0) + time.perf_counter() - t0
        bad = sum(1 for f in batch.functions.values() if f.unsupported)
        print(f"lifted {len(batch.functions)} functions, {sum(f.n_insn for f in batch.functions.values())} "
              f"instructions, {batch.n_thunks} thunks, {bad} with untranslated instructions; {kept} sources came out "
              f"the same and keep their objects", flush=True)
        _write(CORE / ".lift_stamp", json.dumps(stamp, indent=1, sort_keys=True) + "\n")
        args.relift = False
    listed = [int(line.split("\t")[0], 16) for line in (CORE / "functions.tsv").read_text().splitlines()[1:]]
    if listed != entries:
        raise toolchain.BuildError("core/functions.tsv lists other functions than requested; use --relift")
    differ, unsupported = core_mismatch(entries)
    if differ:
        raise toolchain.BuildError(
            f"core/functions.tsv differs from the verified ledger (port/lifted/ledger_part*.tsv) in {len(differ)} functions: "
            + _first(differ) + ("; core/ was just lifted, so this checkout's lifter writes other C than the ledger verified: "
                                "verify it again (scripts/lift/batch_verify.py)" if reason else "; use --relift"))
    if unsupported and not args.allow_untranslated:
        raise toolchain.BuildError(f"{len(unsupported)} inventory functions have untranslated instructions (core/unsupported.tsv): "
                                   + _first(unsupported) + "; --allow-untranslated links them as they are")


def check_core(args) -> int:
    """--check-core: what the next build would do with core/, without building. 0 when it links core/ as it is."""
    functions = inventory(args)
    reason = relift_reason(False, lift_stamp(functions))
    print(f"core/: {'lifted again by the next build: ' + reason if reason else 'lifted by the tools of this checkout (core/.lift_stamp)'}")
    if not (CORE / "functions.tsv").exists():
        return 1
    differ, unsupported = core_mismatch([f.addr for f in functions])
    print(f"ledger: {len(differ)} of {len(functions)} functions differ from port/lifted/ledger_part*.tsv"
          + (f": {_first(differ, 40)}" if differ else ""))
    print(f"untranslated: {len(unsupported)} functions" + (f": {_first(unsupported, 40)}" if unsupported else ""))
    return 1 if reason or differ or unsupported else 0


def build_dll(args, timings) -> None:
    def timed(name, fn, *a, **kw):
        t0 = time.perf_counter()
        result = fn(*a, **kw)
        timings[name] = timings.get(name, 0.0) + time.perf_counter() - t0
        return result

    functions = inventory(args)
    ensure_core(functions, args, timings)
    extras = live_extra.load_extra()
    hot_set = load_hot()
    atomic = timed("atomic scan", atomic_functions, functions, extras)
    bad, n_hot, where = timed("extra", write_extra, functions, extras, atomic, hot_set, args.probes)
    n_ranges = write_ranges(sorted(functions + extras, key=lambda f: f.addr))
    print(f"{len(extras)} extra functions ({len(bad)} with untranslated instructions), {len(atomic)} atomic, "
          f"{n_hot} hot (/O2), {n_ranges} ranges, probes: "
          + (", ".join(f"{a:08x} (in {' '.join(f'{e:08x}' for e in where[a])})" for a in args.probes) or "none"), flush=True)
    if bad and not args.allow_untranslated:
        raise toolchain.BuildError(f"{len(bad)} extra functions have untranslated instructions: {_first(bad)}; "
                                   "--allow-untranslated links them as they are")
    timed("compile", compile_core, args.adopt_headers)
    timed("link", link_dll, sorted(CORE.glob("*.obj")))
    flat_image_path()
    if not (OUT / "image.bin").exists():
        (OUT / "image.bin").write_bytes((GENERATED / "image.bin").read_bytes())


SDK_LIBS = ("kernel32", "user32", "gdi32", "advapi32", "ws2_32", "winmm", "ole32", "oleaut32", "shell32", "version",
            "comdlg32", "shlwapi", "rpcrt4", "wldap32", "opengl32")


def stack_bytes_table() -> Path:
    """name -> argument bytes of the stdcall Win32 functions, read from the SDK's 32-bit import libraries."""
    path = OUT / "stack_bytes.tsv"
    if not path.exists():
        env = {k.upper(): v for k, v in toolchain.msvc_env("x64").items()}
        lib_dir = Path(env["WINDOWSSDKDIR"]) / "Lib" / env["WINDOWSSDKLIBVERSION"].strip("\\") / "um" / "x86"
        rows: dict[str, str] = {}
        for lib in SDK_LIBS:
            listing = toolchain.run_tool(["dumpbin", "/nologo", "/linkermember:1", str(lib_dir / f"{lib}.lib")], cwd=OUT)
            for name, size in re.findall(r"__imp__(\w+)@(\d+)\s", listing):
                rows.setdefault(name, size)
        _write(path, "".join(f"{name}\t{size}\n" for name, size in sorted(rows.items())))
    return path


def dump_threads(pid: int) -> None:
    """--stall: every guest thread of the stalled live.exe (guest_threads.py), three times 5 s apart (which threads
    move), into OUT/stall_dump.txt beside the run's log."""
    parts = []
    for k in range(3):
        dump = subprocess.run([sys.executable, str(LIFT / "guest_threads.py"), str(pid), "24"], capture_output=True,
                              text=True, errors="replace")
        parts.append(f"== dump {k + 1} of 3, {time.strftime('%H:%M:%S')}\n{dump.stdout}{dump.stderr}")
        if k < 2:
            time.sleep(5)
    (OUT / "stall_dump.txt").write_text("\n".join(parts), encoding="utf-8", newline="\n")
    print(f"guest threads dumped to {OUT / 'stall_dump.txt'}", flush=True)


def run_live(extra_args, lock_wait: float | None = None, stall: float | None = None, exe: Path | None = None,
             exclusive: bool = False, behind: bool = False) -> tuple[int, str, dict]:
    """last_run.txt grows as live.exe prints (run_log.py) and is stdout then stderr once it ends; line_times.tsv
    beside it has each line's time (fps_report.py). live.exe is passed this launcher's right to take the foreground
    window, when it has one (run_log.allow_foreground). stall: no line for that long ends the run (dump_threads).
    Returns the exit code, the output and live.exe's compatibility layer when the run started (read in the slot, just
    before it) and when it ended: the value can appear while a run goes on, with the slot's mode (live_slot). An
    earlier run's stall_dump.txt is removed only once this run has the slot. exe: a copy of live.exe at another path
    (--exe), OUT/live.exe by default. exclusive: the machine to this run alone (module text), else a shared slot.
    behind (--behind): the original's foreground condition, run_log.behind, in place of allow_foreground; the returned
    dict then has its line as "foreground"."""
    exe = OUT / "live.exe" if exe is None else Path(exe)
    with live_lock.acquire("live.exe (build_live.py --run)", timeout=lock_wait, exclusive=exclusive) as slot:
        layer = run_log.compat_layer(exe)
        (OUT / "stall_dump.txt").unlink(missing_ok=True)
        print(run_log.launcher_line(exe, layer=layer), flush=True)
        before = run_log.desktop_modes()
        print(f"launcher: display mode before the run: {before}", flush=True)
        foreground = None
        try:
            (OUT / "live_cov.txt").unlink(missing_ok=True)  # an earlier run's is not this one's
            with run_log.behind() if behind else contextlib.nullcontext() as foreground:
                if foreground:
                    print(foreground, flush=True)
                code, out, err = run_log.run([exe, "--image", OUT / "image.bin", "--game-dir", IMAGE_PATH.parent,
                                              "--profile", OUT / "profile", "--cov-out", OUT / "live_cov.txt", *extra_args],
                                             OUT / "last_run.txt",
                                             started=None if behind else lambda proc: print(run_log.allow_foreground(proc.pid), flush=True),
                                             times=OUT / "line_times.tsv", stall=stall, on_stall=dump_threads)
        except run_log.Stalled as stalled:
            print(f"live.exe printed nothing for {stalled.seconds:.0f} s (--stall): it was ended", flush=True)
            code, out, err = 1, stalled.out, stalled.err
        at_end = run_log.compat_layer(exe)
        after = run_log.desktop_modes()
    print(f"launcher: display mode after the run: {after}", flush=True)
    if at_end != layer:
        print(f"launcher: the compatibility layer of {exe} changed during the run: {layer or 'none'} when it started, "
              f"{at_end or 'none'} when it ended (status.json records both)", flush=True)
    return code, out + err, {"compat_layer": layer or "none", "compat_layer_at_end": at_end or "none",
                             "display_mode_before": before, "display_mode_after": after, "live_slot": slot.mode,
                             **({"foreground": foreground} if behind else {})}


STATUS = LIVE_DIR / "status.json"  # the recorded status (--record); every run's is OUT/status.json
COUNTERS = {
    "instructions_executed": r"^instructions executed:\s+(\d+)",
    "functions_executed": r"^functions executed:\s+(\d+) of \d+",
    "functions_linked": r"^functions executed:\s+\d+ of (\d+)",
    "distinct_instructions_reached": r"^distinct instructions reached:\s+(\d+) of \d+",
    "instructions_linked": r"^distinct instructions reached:\s+\d+ of (\d+)",
    "static_imports_with_shim": r"^static imports with a shim:\s+(\d+) of \d+",
    "static_imports": r"^static imports with a shim:\s+\d+ of (\d+)",
}
# The memory figures of live.exe's report (live_main.c report_memory): MiB unless the key says otherwise.
MEMORY = {
    "guest_reserved_mib": r"^guest virtual memory:\s+(\d+) MiB reserved",
    "guest_committed_mib": r"^guest virtual memory:\s+\d+ MiB reserved, (\d+) MiB committed",
    "guest_reserved_peak_mib": r"^guest virtual memory peak:\s+(\d+) MiB reserved",
    "guest_committed_peak_mib": r"^guest virtual memory peak:\s+\d+ MiB reserved, (\d+) MiB committed",
    "guest_free_mib": r"^guest address space free:\s+([\d.]+) MiB of",
    "guest_largest_free_mib": r"^guest address space free:.*, the largest free run ([\d.]+) MiB",
    "runner_heap_carved_mib": r"^runner heap:\s+([\d.]+) MiB carved",
    "runner_heap_carved_peak_mib": r"^runner heap:.*; ([\d.]+) MiB carved at most",
    "runner_heap_held_peak_mib": r"^runner heap:.*, ([\d.]+) MiB at most$",
    "runner_heap_parked_mib": r"^runner heap free lists:\s+([\d.]+) MiB",
    "runner_heap_free_pages_mib": r"^runner heap free lists:.*, ([\d.]+) MiB in \d+ runs of pages",
    "d3d_mirrors_peak_mib": r"^Direct3D shadows:.* mirrors [\d.]+ MiB, at most ([\d.]+) MiB",
    "d3d_maps_peak_mib": r"^Direct3D shadows:.*maps' own [\d.]+ MiB, at most ([\d.]+) MiB",
    "file_views": r"^file views:\s+(\d+) mapped",
    "file_view_copy_ms": r"^file views:.* copied in (\d+) ms",
    "file_view_shim_ms": r"^file views:.*MapViewOfFile\(Ex\) (\d+) ms in all",
    "host_committed_peak_mib": r"^host process:.* committed, at most ([\d.]+) MiB",
}
# mem_line's "[memory]" lines: at the game's first TIME TO FIRST FRAME line ("menu") and at each probe's first hit.
MEMORY_AT = re.compile(r"^\[memory\] (menu|probe [0-9a-f]{8})[^:]*: guest ([\d.]+) MiB reserved, ([\d.]+) MiB committed; "
                       r"([\d.]+) MiB of [\d.]+ MiB free, the largest free run ([\d.]+) MiB; runner heap ([\d.]+) MiB "
                       r"carved of [\d.]+ MiB \(([\d.]+) MiB at most\), ([\d.]+) MiB held; Direct3D shadows ([\d.]+) MiB; "
                       r"file views (\d+), ([\d.]+) MiB copied, (\d+) ms in MapViewOfFile\(Ex\) under g_lock$", re.M)
MEMORY_AT_KEYS = ("reserved_mib", "committed_mib", "free_mib", "largest_free_mib", "heap_carved_mib", "heap_carved_peak_mib",
                  "heap_held_mib", "d3d_shadows_mib", "file_views", "file_views_copied_mib", "file_view_ms")


def memory_status(text: str) -> dict:
    """The run's memory figures: MEMORY's (None when the log has no such line), and "at": the [memory] lines by where
    they were printed ("menu", or the probe's address), the first of each."""
    out = {}
    for key, pattern in MEMORY.items():
        hit = re.search(pattern, text, re.M)
        out[key] = None if hit is None else float(hit.group(1)) if key.endswith("_mib") else int(hit.group(1))
    out["at"] = {}
    for hit in MEMORY_AT.finditer(text):
        out["at"].setdefault(hit.group(1).removeprefix("probe "),
                             {key: float(v) if key.endswith("_mib") else int(v) for key, v in zip(MEMORY_AT_KEYS, hit.groups()[1:])})
    return out


def run_record(argv: list[str]) -> dict:
    """What a run's status names besides its counts, taken right after the run (a --discover round rebuilds): the
    log's sha256, the command, the sha256 of the binaries it ran, and the checkout's commit and whether tracked files
    other than the records differ from it (the binaries are this checkout's last build)."""
    head, changed = run_archive.commit(ROOT, run_archive.RECORDS)
    return {"log_sha256": run_archive.sha256(OUT / "last_run.txt"),
            "command": "python scripts/lift/build_live.py " + subprocess.list2cmdline(argv),
            "live_exe_sha256": run_archive.sha256(OUT / "live.exe"), "lifted_dll_sha256": run_archive.sha256(OUT / "lifted.dll"),
            "source_commit": head, "source_changed": changed}


def write_status(text: str, run: dict, record: bool = False, archive: Path = run_archive.DEFAULT_ROOT) -> None:
    """The status of the last real run (never a survey) in generated/lifted/live/status.json. With record also in
    port/lifted_live/status.json, the run's log kept (run_archive.py) and its folder named there."""
    stop = re.search(r"^STOP: (.*)$", text, re.M)
    reached = re.findall(r"^REACHED: (.*)$", text, re.M)
    status = {"reached": reached, "stopped_at": stop.group(1) if stop else None,
              "extra_functions": len(live_extra.load_rows())}
    for key, pattern in COUNTERS.items():
        hit = re.search(pattern, text, re.M)
        status[key] = int(hit.group(1)) if hit else None
    client = re.search(r"^client area:\s+(\d+x\d+) at the first Present", text, re.M)
    status["client_area"] = client.group(1) if client else None
    status["memory"] = memory_status(text)
    status.update(run)  # with compat_layer and compat_layer_at_end, display_mode_before and display_mode_after (run_live)
    status["display_mode_changed"] = run_log.display_mode_change(text, run.get("display_mode_before", ""),
                                                                 run.get("display_mode_after", "")) or None
    if record:
        folder = run_archive.keep(OUT / "last_run.txt", archive, ROOT, f"run: {run['command']}\nrecorded by: the same command",
                                  {"live.exe": run["live_exe_sha256"], "lifted.dll": run["lifted_dll_sha256"]})
        status["archive"] = folder.name
        print(f"run log kept in {folder}")
    for path in (OUT / "status.json", STATUS) if record else (OUT / "status.json",):
        path.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8", newline="\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--slice", nargs=2, type=int, metavar=("START", "COUNT"), help="only these inventory rows")
    ap.add_argument("--relift", action="store_true", help="regenerate the inventory's lifted sources")
    ap.add_argument("--check-core", action="store_true",
                    help="only say whether core/ is lifted by this checkout's tools and as the ledger verified it (exit 1 if not)")
    ap.add_argument("--allow-untranslated", action="store_true",
                    help="link functions with untranslated instructions (a build stops at them otherwise)")
    ap.add_argument("--exe-only", action="store_true", help="rebuild live.exe only")
    ap.add_argument("--jobs", type=int, default=None, help="lifter processes")
    ap.add_argument("--run", action="store_true", help="run once after building")
    ap.add_argument("--run-only", action="store_true",
                    help="with --run: build nothing, run the live.exe and lifted.dll there are (an error when one is missing)")
    ap.add_argument("--discover", action="store_true",
                    help="with --run: add code the run reaches outside the inventory to port/lifted_live/extra_functions.tsv, "
                         "rebuild and run again")
    ap.add_argument("--max-rounds", type=int, default=200, help="runs a --run --discover may do")
    ap.add_argument("--exe", type=Path, default=None, metavar="PATH",
                    help="with --run --run-only: run this copy of live.exe, with the same lifted.dll beside it, instead of "
                         "generated/lifted/live/live.exe (a path of its own: Windows keeps compatibility layers by path); "
                         "the log and the status go to generated/lifted/live as for any run")
    ap.add_argument("--behind", action="store_true",
                    help="with --run: the original's foreground condition (run_log.behind): the right to take the foreground "
                         "window is not passed to live.exe, and while this launcher may set it, LockSetForegroundWindow is held; "
                         "give live.exe --front 0 too")
    ap.add_argument("--record", action="store_true",
                    help="with --run: also write port/lifted_live/status.json and keep the run's log (run_archive.py)")
    ap.add_argument("--archive", type=Path, default=run_archive.DEFAULT_ROOT,
                    help="with --record: folder that keeps the logs (default: %(default)s)")
    ap.add_argument("--lock-wait", type=float, default=None, metavar="SECONDS",
                    help="wait at most this long for this checkout's lock and for a live-run slot (exit 3 after); "
                         "default: no limit")
    ap.add_argument("--exclusive", action="store_true",
                    help="with --run: take every live-run slot, the machine to this run alone (a speed figure; --record "
                         "does too); default: one shared slot")
    ap.add_argument("--stall", type=float, default=None, metavar="SECONDS",
                    help="with --run: when live.exe prints nothing for this long, dump its guest threads to "
                         "generated/lifted/live/stall_dump.txt and end the run (off by default; long silent load "
                         "steps exist, so give minutes)")
    ap.add_argument("--adopt-headers", action="store_true",
                    help="core objects without a record of their headers (core/.live_deps.json) are taken to match "
                         "the headers there are now, not recompiled when one is newer: for a generated/ folder copied "
                         "from a checkout with the same headers")
    ap.add_argument("--survey", action="store_true",
                    help="with --run: imports without a shim return 0 so one run lists many (not execution)")
    ap.add_argument("--log-at", type=live_probes.parse, default=[], metavar="ADDR[,ADDR...]",
                    help="also report the first execution of these guest addresses (hex), besides those of "
                         "port/lifted_live/probes.tsv; built into lifted.dll, so not with --exe-only")
    ap.add_argument("live_args", nargs="*", help="arguments passed to live.exe (after --)")
    args = ap.parse_args(argv)
    if args.exe_only and args.log_at:
        ap.error("--log-at builds probes into lifted.dll; --exe-only does not build it")
    if (args.record or args.discover or args.run_only or args.exclusive) and not args.run:
        ap.error("--record, --discover, --run-only and --exclusive are about a run: use them with --run")
    if args.exe is not None and not (args.run_only and not args.discover):
        ap.error("--exe runs a copy of the last build as it is: use it with --run --run-only, without --discover")
    args.probes = live_probes.merge(live_probes.load_defaults(), args.log_at)
    if args.check_core:
        return check_core(args)
    try:
        held = live_lock.checkout_lock(subprocess.list2cmdline(["build_live.py", *(sys.argv[1:] if argv is None else argv)]),
                                       timeout=args.lock_wait)
        try:
            return build_and_run(args, argv)
        finally:
            held.release()
    except TimeoutError as error:  # --lock-wait
        print(f"build_live.py: {error}", file=sys.stderr, flush=True)
        return 3


def build_and_run(args, argv) -> int:
    """main's work, in the lock of this checkout (live_lock.checkout_lock): no other build or run of it meanwhile."""
    timings: dict[str, float] = {}
    t_start = time.perf_counter()
    try:
        if args.run_only:
            missing = [name for name in ("live.exe", "lifted.dll") if not (OUT / name).exists()]
            if missing:
                raise toolchain.BuildError(f"--run-only: no {' and no '.join(missing)} in {OUT}: build them first (build_live.py)")
            if args.exe is not None:
                args.exe = args.exe.resolve()
                other = [name for name in ("live.exe", "lifted.dll") if not (args.exe.parent / name).exists()
                         or run_archive.sha256(args.exe.parent / name) != run_archive.sha256(OUT / name)]
                if args.exe.name != "live.exe" or other:
                    raise toolchain.BuildError(f"--exe {args.exe}: not a live.exe beside a lifted.dll that are copies of "
                                               f"{OUT}'s ({', '.join(other) or 'the name'} differs)")
        else:
            if not args.exe_only:
                build_dll(args, timings)
            build_exe()
        if args.survey:
            args.live_args += ["--survey", str(stack_bytes_table())]
        code, text, found, run, missing, layer = 0, "", [], {}, None, {}
        for _ in range(args.max_rounds if args.run else 0):
            code, text, layer = run_live(args.live_args, args.lock_wait, args.stall, args.exe, args.exclusive or args.record,
                                         **({"behind": True} if args.behind else {}))
            if not args.survey:
                run = {**run_record(sys.argv[1:] if argv is None else list(argv)), "live_args": list(args.live_args), **layer}
            hit = MISSING_CODE.search(text)
            # A survey run goes on after calls that did nothing, so where it ends up is not evidence of real code.
            missing = int(hit.group(1) or hit.group(2), 16) if hit and not args.survey else None
            added = live_extra.add([missing], "run") if missing is not None and args.discover else []
            if not added:
                break
            found += added
            build_dll(args, timings)
    except toolchain.BuildError as error:
        print(str(error)[-6000:], file=sys.stderr)
        return 1
    print(", ".join(f"{k} {v:.1f}s" for k, v in timings.items()) + f", total {time.perf_counter() - t_start:.1f}s")
    if args.run and not args.survey:
        write_status(text, run, args.record, args.archive)
    changed = run_log.display_mode_change(text, layer.get("display_mode_before", ""), layer.get("display_mode_after", ""))
    if args.run:
        if found:
            print(f"added {len(found)} functions outside the inventory: " + " ".join(f"{e:08x}" for e in found[:40])
                  + (" ..." if len(found) > 40 else ""))
        if missing is not None and not args.discover:
            print(f"the run stopped at code outside the inventory ({missing:08x}): --discover adds it to "
                  "port/lifted_live/extra_functions.tsv, rebuilds and runs again")
        shown = [line for line in text.splitlines() if not line.startswith(("imports called:", "-> "))]
        print("\n".join(line[:460] for line in shown[-14:]))
        if changed:
            print(f"FAILED: the run changed the desktop's display mode, which no run may: {changed}")
            return 1
        return code
    print(OUT / "live.exe")
    return 0


if __name__ == "__main__":
    sys.exit(main())
