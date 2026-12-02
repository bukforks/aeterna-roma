"""Run-to-run noise of the rung records: two runs of the same build, compared record by record as the rungs compare them.

    python scripts/lift/rung_noise.py <records A> <records B> [--role original] [--json PATH]

Each folder holds one run's watched records under their role names, as run_original.py keeps them in
runs/<stamp>/records (<role>.txt, <role>_files.txt, <role>_windows.txt, <role>_log.txt, <role>_mods.log.txt,
<role>_gfx.log.txt). Each record is cut and reduced as its rung's check does (milestones.d3d_check and
compare_d3d.differences for the Direct3D parts, compare_rungs for the rest), so a difference here is one that the
original-against-lifted comparison would also report: the floor below which a difference there says nothing of the
lifting. Each kind is classed by what the two reduced records show, nothing else:

  same              the reduced records are equal
  order only        the same lines, as many of each, in another order
  thread numbering  (Direct3D) the threads' call sequences are the same, under other thread numbers
  thread assignment (Direct3D) the same calls in the same file order, some of them on other threads
  repeat count      equal once each run of one line repeated is taken as one line (a loop that ran more or fewer times)
  content           lines one run has and the other has not (counted, and the first few of each)

Noise is measured between two runs launched alike. The launch each run_original.py run writes into its provenances
(provenance.LAUNCH: mode, arguments, switches, replay, the preferences its profile started with; a launch made before
run_original.py wrote them says none) is compared first, without the run's stamp: two runs whose
launches differ (a run to the menu and a replay, say), or a folder whose provenances name different launches, are not
compared. A folder whose provenances name no launch is compared, and its launch is said to be not recorded. Two folders whose provenances name the same process (its process
id, start time and image hash) hold records of one run, not of two, and are not compared.

Exit 0 when every record that both folders hold is the same, 1 otherwise, 2 when a folder holds none, the launches
differ or the two hold records of one run.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

import compare_d3d
import compare_rungs
import milestones
import provenance

SAMPLES = 3  # lines of each side shown for a content difference
LAUNCH_KEYS = ("mode", "arguments", "switches", "replay_sha256", "preferences")  # what two runs' launches must share (not the stamp)


def launches(folder: Path, role: str) -> list[dict]:
    """The launches the folder's provenances name, each once, without the run's stamp; [] when none names one."""
    seen: list[dict] = []
    for name in sorted(set(provenance.SIDECARS.values())):
        try:
            block = json.loads((folder / f"{role}_{name}.json").read_text(encoding="utf-8")).get(provenance.LAUNCH)
        except (OSError, ValueError, AttributeError):
            continue
        said = {key: block.get(key) for key in LAUNCH_KEYS} if isinstance(block, dict) else {"unread": block}
        if block is not None and said not in seen:
            seen.append(said)
    return seen


def described(launch: list[dict]) -> str:
    if not launch:
        return "not recorded"
    value = lambda v: (" ".join(map(str, v)) if isinstance(v, list) else "" if v is None else str(v)) or "none"  # noqa: E731
    return " AND ".join(", ".join(f"{key} {value(v)}" for key, v in one.items()) for one in launch)


def launch_refusal(a: Path, b: Path, role: str) -> str | None:
    """Why the two runs are not compared for their launches; None when they may be."""
    la, lb = launches(a, role), launches(b, role)
    mixed = [str(f) for f, launch in ((a, la), (b, lb)) if len(launch) > 1]
    if mixed:
        return f"not compared: the provenances in {' and in '.join(mixed)} name different launches"
    if la and lb and la != lb:
        return f"not compared: the two runs were launched differently: A {described(la)} | B {described(lb)}"
    return None


def processes(folder: Path, role: str) -> set[tuple]:
    """(process id, start, image SHA-256) of each process the folder's provenances name."""
    out = set()
    for name in sorted(set(provenance.SIDECARS.values())):
        try:
            listed = json.loads((folder / f"{role}_{name}.json").read_text(encoding="utf-8")).get("processes") or []
        except (OSError, ValueError, AttributeError):
            continue
        out |= {(p.get("pid"), p.get("started"), (p.get("image") or {}).get("sha256")) for p in listed
                if isinstance(p, dict) and p.get("pid") is not None}
    return out


def same_run_refusal(a: Path, b: Path, role: str) -> str | None:
    """Why the two folders are not two runs: their provenances name the same process; None when they do not."""
    shared = sorted(processes(a, role) & processes(b, role), key=str)
    if shared:
        pid, started, _ = shared[0]
        return f"not compared: {a} and {b} hold records of the same run (pid {pid} started {started})"
    return None


def collapse(lines: list[str]) -> list[str]:
    """Each run of one repeated line as one line."""
    return [x for i, x in enumerate(lines) if i == 0 or lines[i - 1] != x]


def classify(a: list[str], b: list[str]) -> dict:
    """The class of two reduced records (a sequence of lines each) and what tells it."""
    out = {"lines": [len(a), len(b)]}
    if a == b:
        return out | {"class": "same"}
    i = compare_rungs.first_difference(a, b)
    out["first_difference"] = {"index": i, "a": compare_rungs.at(a, i), "b": compare_rungs.at(b, i)}
    x, y = collections.Counter(a), collections.Counter(b)
    if x == y:
        return out | {"class": "order only"}
    if collapse(a) == collapse(b):
        return out | {"class": "repeat count"}
    only_a, only_b = x - y, y - x
    return out | {"class": "content", "only_a": sum(only_a.values()), "only_b": sum(only_b.values()),
                  "samples_a": [line for line, _ in only_a.most_common(SAMPLES)], "samples_b": [line for line, _ in only_b.most_common(SAMPLES)]}


def classify_threads(a: list[str], b: list[str]) -> dict:
    """A Direct3D record (or part): compared thread by thread, as compare_d3d does; classed on the threads' sequences."""
    ta, tb = compare_d3d.by_thread(a), compare_d3d.by_thread(b)
    differing = compare_d3d.differences(ta, tb)
    out = {"lines": [len(a), len(b)], "threads": [len(ta), len(tb)]}
    if not differing:
        return out | {"class": "same"}
    thread, at, x, y = differing[0]
    out["first_difference"] = {"thread": thread, "index": at, "a": compare_rungs.at(x, at), "b": compare_rungs.at(y, at),
                               "threads_differing": len(differing)}
    if sorted(map(tuple, ta.values())) == sorted(map(tuple, tb.values())):
        return out | {"class": "thread numbering"}
    merged = classify([line.partition(" ")[2] for line in a], [line.partition(" ")[2] for line in b])
    if merged["class"] == "same":
        return out | {"class": "thread assignment"}
    if merged["class"] in ("order only", "repeat count"):
        return out | {"class": merged["class"]}
    return out | {k: v for k, v in merged.items() if k not in ("lines", "first_difference")}


def read(path: Path) -> list[str] | None:
    return path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else None


def reductions(folder: Path, role: str) -> dict[str, tuple[str, list[str]] | None]:
    """Each kind's record as its rung reduces it: (how it is compared, the lines); None without the record."""
    d3d, files, windows = read(folder / f"{role}.txt"), read(folder / f"{role}_files.txt"), read(folder / f"{role}_windows.txt")
    log = folder / f"{role}_log.txt"
    lines = compare_rungs.log_lines(compare_rungs.read_messages(log)) if log.is_file() else None
    out: dict[str, tuple[str, list[str]] | None] = {"d3d (whole record)": ("threads", d3d) if d3d is not None else None}
    for name, (marker, through) in (("d3d before the device (adapters)", milestones.BEFORE_DEVICE),
                                    ("d3d through the device (device)", milestones.THROUGH_DEVICE),
                                    ("d3d through the first Present (present)", milestones.THROUGH_PRESENT)):
        cut = milestones.part(d3d, marker, through) if d3d is not None else None
        out[name] = ("threads", cut) if cut is not None else None
    out["first opens of the .pack files (vfs)"] = (
        "lines", [f for f in compare_rungs.data_files(files) if f.endswith(".pack")]) if files is not None else None
    out["mods.log.txt (vfs)"] = ("lines", read(folder / f"{role}_mods.log.txt")) if (folder / f"{role}_mods.log.txt").is_file() else None
    out["gfx.log.txt (adapters, device)"] = ("lines", read(folder / f"{role}_gfx.log.txt")) if (folder / f"{role}_gfx.log.txt").is_file() else None
    out["windows as first seen (window)"] = ("lines", compare_rungs.first_windows(windows)) if windows is not None else None
    menu = compare_rungs.through(lines, compare_rungs.MENU_MARKER) if lines is not None else None
    out["log through the first-frame banner (menu)"] = ("lines", menu) if menu is not None else None
    out["log, whole record"] = ("lines", lines) if lines is not None else None
    return out


def noise(a: Path, b: Path, role: str = "original") -> dict[str, dict]:
    ra, rb = reductions(a, role), reductions(b, role)
    result = {}
    for kind in ra:
        if ra[kind] is None or rb[kind] is None:
            result[kind] = {"class": "not compared", "missing": [str(f) for f, r in ((a, ra[kind]), (b, rb[kind])) if r is None]}
            continue
        how, x = ra[kind]
        y = rb[kind][1]
        result[kind] = classify_threads(x, y) if how == "threads" else classify(x, y)
    return result


def describe(kind: str, r: dict) -> str:
    text = f"{kind}: {r['class']}"
    if r["class"] == "not compared":
        return text + f" (no record in {' or in '.join(r['missing'])})"
    text += f", {r['lines'][0]:,} lines against {r['lines'][1]:,}" + (f" on {r['threads'][0]} and {r['threads'][1]} threads" if "threads" in r else "")
    d = r.get("first_difference")
    if d:
        text += (f"; first difference at {'thread ' + d['thread'] + ' call ' if 'thread' in d else 'line '}{d['index']:,}: "
                 f"A {str(d['a'])[:140]} | B {str(d['b'])[:140]}")
    if r["class"] == "content":
        text += f"; lines only in A: {r['only_a']:,}, only in B: {r['only_b']:,}"
    return text


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("a", type=Path)
    ap.add_argument("b", type=Path)
    ap.add_argument("--role", default="original", help="the records' role prefix (original or lifted)")
    ap.add_argument("--json", type=Path, help="also write the result here")
    args = ap.parse_args(argv)
    refused = launch_refusal(args.a, args.b, args.role) or same_run_refusal(args.a, args.b, args.role)
    if refused:
        print(refused)
        return 2
    print(f"launch: A {described(launches(args.a, args.role))} | B {described(launches(args.b, args.role))}")
    result = noise(args.a, args.b, args.role)
    if all(r["class"] == "not compared" for r in result.values()):
        print(f"no {args.role} record in both {args.a} and {args.b}")
        return 2
    for kind, r in result.items():
        print(describe(kind, r))
    if args.json:
        args.json.write_text(json.dumps({"a": str(args.a), "b": str(args.b), "role": args.role, "kinds": result,
                                         "launch": {"a": launches(args.a, args.role), "b": launches(args.b, args.role)}}, indent=1,
                                        ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return 0 if all(r["class"] in ("same", "not compared") for r in result.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
