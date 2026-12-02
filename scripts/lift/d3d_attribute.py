r"""Which call of the program each line of a watched Direct3D record was made in, from the trace the record was made of.

    python scripts/lift/d3d_attribute.py lines <trace.etl> --pid N [--bits 32|64] [--record <role>.txt] [--through TEXT]
    python scripts/lift/d3d_attribute.py present <original.etl> <pid> <lifted.etl> <pid> [--original-record F] [--lifted-record F]

A watched record (scripts/lift/watch_d3d.py record) has one line per DXGI call the program made, written when the call
returns, and one line per object Direct3D 11 or DXGI created ("create Texture2D(...)"), written when it is created. The
trace it is made of has more: each DXGI call is an event when it begins and one when it returns, and the calls DXGI
makes itself while it answers one (IDXGIAdapter::EnumOutputs inside IDXGIFactory::CreateSwapChain, say) are there
too; record() leaves those out. So each line of the record can be given the DXGI call that was open on its thread
when it was written: for an object, the call it was created inside ("made in IDXGIFactory::CreateSwapChain", or
"made in no DXGI call" when none was open: a Direct3D 11 call such as ID3D11Device::CreateBuffer, which the providers
do not report as a call, or another program part's work on that thread); for a call, the DXGI calls made inside it.
This reads only the trace, which watches the program from outside: it holds for the original's trace as for a
lifted run's.

`lines` prints a record's lines so, through the first line holding --through when given. With --record it first checks
that the lines made from the trace are that record's, line for line, and refuses otherwise: the attribution is then of
the very lines the comparisons read. `present` does that for both sides through the first "IDXGISwapChain::Present("
line and prints the parts that differ (difflib's opcodes over the calls, as compare_d3d.py compares them per thread),
each line with what it was made in.

tracerpt decodes the trace to XML beside it (watch_d3d.events); the trace is copied to a temporary folder first, so
nothing is written beside a record of another checkout or of the canonical records folder.

Exit status: 0, 1 when a --record differs from the lines made from the trace, 2 when the process has no event.
"""
from __future__ import annotations

import argparse
import collections
import difflib
import re
import shutil
import sys
import tempfile
from pathlib import Path

import watch_d3d as wd

PRESENT = "IDXGISwapChain::Present("
NO_CALL = "no DXGI call"


def attributed(events, pid: str, types: dict, bits: int) -> list[tuple[str, str]]:
    """The record lines of one process as watch_d3d.record makes them, each with what it was made in: for a create
    line the DXGI calls open on its thread, outermost first ("A > B"), or NO_CALL; for a call line the DXGI calls made
    inside it, in order ("" for none). events: the trace's events as watch_d3d.events gives them."""
    threads: dict[str, int] = {}
    open_calls: dict[str, list[list]] = collections.defaultdict(list)  # thread -> [name, args, calls made inside it]
    out: list[tuple[str, str]] = []
    mine = f'ProcessID="{pid}"'
    for event in events:
        if mine not in event:
            continue
        provider = re.search(r'<Provider Name="([^"]+)"', event)
        where = re.search(r'<Execution ProcessID="(\d+)" ThreadID="(\d+)"', event)
        if not provider or provider.group(1) not in wd.PROVIDERS or not where or where.group(1) != pid:
            continue
        known = types.get((provider.group(1), wd.field(event, "EventID"), wd.field(event, "Version")))
        if known is None:
            continue
        task, kinds = known
        opcode, tid = wd.field(event, "Opcode"), where.group(2)
        data = wd.DATA.findall(event)
        if bits == 32 and task in wd.MERGED and opcode == "1":
            low, high = wd.MERGED[task]
            merged = int(dict(data)[low])
            data = [pair for pair in data if pair[0] not in (low, high)] + [
                (low, str(merged & 0xFFFFFFFF)), (high, f"{merged >> 32:#x}" if kinds[high] == "Pointer" else str(merged >> 32))]
        args = " ".join(f"{name}={wd.shown(task, name, kinds.get(name, ''), value, bits)}" for name, value in data
                        if name != "pThis" and (task, name) not in wd.UNALIKE)
        number = lambda: threads.setdefault(tid, len(threads) + 1)  # noqa: E731
        stack = open_calls[tid]
        if "_" in task or task.startswith("CreateDXGIFactory"):
            name = task.replace("_", "::", 1)
            if opcode == "1":
                if stack:
                    stack[0][2].append(name)
                stack.append([name, args, []])
            elif opcode == "2" and stack:
                begun = stack.pop()
                if not stack:
                    result = dict(data).get("m_Ret", "").strip()
                    line = f"{number()} {begun[0]}({begun[1]})" + (f" = {int(result):x}" if result.isdigit() else "")
                    out.append((line, ", ".join(begun[2])))
        elif task in wd.OBJECTS and opcode == "1":
            out.append((f"{number()} create {task}({args})", " > ".join(call[0] for call in stack) or NO_CALL))
    return out


def from_trace(etl: Path, pid: str, bits: int) -> list[tuple[str, str]]:
    """attributed() of a trace, decoded from a copy in a temporary folder."""
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / etl.name
        shutil.copy2(etl, copy)
        return attributed(wd.events(copy), pid, wd.schema(), bits)


def through(lines: list[tuple[str, str]], text: str | None) -> list[tuple[str, str]]:
    """The lines through the first holding text (all of them without text or without such a line)."""
    if text:
        for i, (line, _) in enumerate(lines):
            if text in line:
                return lines[:i + 1]
    return lines


def checked(lines: list[tuple[str, str]], record: Path | None) -> str:
    """"" when record is None or holds the same lines at the start; else where they part."""
    if record is None:
        return ""
    kept = record.read_text(encoding="utf-8", errors="replace").splitlines()
    made = [line for line, _ in lines]
    i = next((k for k, (x, y) in enumerate(zip(kept, made)) if x != y), min(len(kept), len(made)))
    if i == len(made) and len(kept) >= len(made):
        return ""
    return (f"{record} is not the record of this trace: the same for {i:,} lines, then record: {kept[i] if i < len(kept) else '(no more)'} "
            f"| trace: {made[i] if i < len(made) else '(no more)'}")


def shown_line(index: int, line: str, made_in: str) -> str:
    kind = "made in" if line.partition(" ")[2].startswith("create ") else "calls made inside it"
    return f"{index:6d}  {line}" + (f"\n          {kind}: {made_in}" if made_in else "")


def differences(original: list[tuple[str, str]], lifted: list[tuple[str, str]]) -> list[str]:
    """The parts of two attributed records that differ, thread 1's calls as compare_d3d.py compares them (the record
    without its thread number), each line with what it was made in."""
    out = []
    calls = lambda lines: [line.partition(" ")[2] for line, _ in lines]  # noqa: E731
    matcher = difflib.SequenceMatcher(None, calls(original), calls(lifted), autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            continue
        out.append(f"{op} original[{i1}:{i2}] lifted[{j1}:{j2}]")
        out += [f"  original {shown_line(k, *original[k])}" for k in range(i1, i2)]
        out += [f"  lifted   {shown_line(k, *lifted[k])}" for k in range(j1, j2)]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="verb", required=True)
    one = sub.add_parser("lines")
    one.add_argument("etl", type=Path)
    one.add_argument("--pid", required=True)
    one.add_argument("--bits", type=int, choices=(32, 64), default=64)
    one.add_argument("--record", type=Path, default=None, help="the record made of this trace: the lines must be its")
    one.add_argument("--through", default=None, help="stop after the first line holding this text")
    two = sub.add_parser("present")
    two.add_argument("original", type=Path)
    two.add_argument("original_pid")
    two.add_argument("lifted", type=Path)
    two.add_argument("lifted_pid")
    two.add_argument("--original-record", type=Path, default=None)
    two.add_argument("--lifted-record", type=Path, default=None)
    args = ap.parse_args(argv)
    if args.verb == "lines":
        lines = through(from_trace(args.etl, args.pid, args.bits), args.through)
        if not lines:
            print(f"no record line of pid {args.pid} in {args.etl}")
            return 2
        wrong = checked(lines, args.record)
        if wrong:
            print(f"REFUSED: {wrong}")
            return 1
        for index, (line, made_in) in enumerate(lines):
            print(shown_line(index, line, made_in))
        return 0
    sides = []
    for etl, pid, bits, record in ((args.original, args.original_pid, 32, args.original_record), (args.lifted, args.lifted_pid, 64, args.lifted_record)):
        lines = through(from_trace(etl, pid, bits), PRESENT)
        if not lines:
            print(f"no record line of pid {pid} in {etl}")
            return 2
        wrong = checked(lines, record)
        if wrong:
            print(f"REFUSED: {wrong}")
            return 1
        sides.append(lines)
        print(f"{etl}: pid {pid}, {len(lines):,} lines through the first \"{PRESENT}\" line" + (f", the record {record}'s" if record else ""))
    for line in differences(*sides):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
