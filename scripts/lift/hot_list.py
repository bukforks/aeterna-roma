"""The battle phase's rows of port/lifted_live/hot_functions.tsv, chosen from a window profile.

    python scripts/lift/hot_list.py [--profile port/lifted_live/battle_profile.tsv] [--share 0.001] [--extra]
                                    [--section TEXT] [--write]

The profile is a window's tables as profile_live.py --report --write-window writes them; its function rows give
each lifted function's cycles with the helpers and transfers it was found in, for all threads and for the main
thread, and the form that ran. Chosen: functions that ran cold (tier "inventory, /Od", with --extra also "extra and
atomic forms, /Od"), are not in hot_functions.tsv already, and whose cycles reach --share of the lifted cycles (the
sum of the function rows) of the main thread or of all threads. A function whose /Od row is not verified (an
inventory function's in port/lifted/ledger_part*.tsv, an extra function's in port/lifted/live_extra_ledger.tsv) is
listed apart and not chosen: live_verify.py hot checks a hot form only against a verified /Od row. Prints the chosen
rows, the main thread's busiest first, and the shares they hold. --write puts them in hot_functions.tsv as the
section headed --section (default SECTION): it replaces that section, from its heading to the next "# ... additions"
heading, or is appended. Columns of those rows: entry, n_insn (the ledger row's insn_total, which is
core/functions.tsv's n_insn), the main thread's cycles and all threads' cycles in the profile's window.
build_live.py reads only the entry.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOT = ROOT / "port" / "lifted_live" / "hot_functions.tsv"
PROFILE = ROOT / "port" / "lifted_live" / "battle_profile.tsv"
LEDGERS = [ROOT / "port" / "lifted" / f"ledger_part{n}.tsv" for n in (1, 2)]
EXTRA_LEDGER = ROOT / "port" / "lifted" / "live_extra_ledger.tsv"
SECTION = "# battle-phase profile additions"
COLD, COLD_EXTRA = "inventory, /Od", "extra and atomic forms, /Od"


def listed(lines: list[str]) -> set[int]:
    """The entries hot_functions.tsv lists (build_live.load_hot's reading)."""
    out = set()
    for line in lines:
        s = line.split("#", 1)[0].strip()
        if s and not s.startswith("entry"):
            out.add(int(s.split()[0], 16))
    return out


def is_heading(line: str) -> bool:
    return line.startswith("# ") and line.rstrip().endswith("additions")


def without_section(lines: list[str], title: str) -> tuple[list[str], int]:
    """The lines without the section headed title, and where it stood (the end when it is not there)."""
    if title not in lines:
        return lines, len(lines)
    start = lines.index(title)
    end = next((k for k in range(start + 1, len(lines)) if is_heading(lines[k])), len(lines))
    return lines[:start] + lines[end:], start


def function_rows(profile: Path) -> list[dict]:
    rows = []
    for line in profile.read_text(encoding="utf-8").splitlines():
        f = line.split("\t")
        if f[0] == "function" and len(f) >= 10:
            rows.append({"entry": int(f[1], 16), "all": int(f[2]), "main": int(f[5]), "source": f[7], "tier": f[8]})
    return rows


def read_column(paths: list[Path], key: str, column: str) -> dict[int, str]:
    out = {}
    for path in paths:
        with open(path, newline="", encoding="ascii") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                out[int(row[key], 16)] = row[column]
    return out


def choose(rows: list[dict], hot: set[int], status: dict[int, str], share: float,
           tiers: tuple[str, ...] = (COLD,)) -> tuple[list[dict], list[dict]]:
    """(chosen rows, the main thread's busiest first; rows that qualify but whose /Od row is not verified)."""
    main_total, all_total = sum(r["main"] for r in rows), sum(r["all"] for r in rows)
    over = [r for r in rows if r["tier"] in tiers and r["entry"] not in hot
            and (r["main"] >= share * main_total or r["all"] >= share * all_total)]
    over.sort(key=lambda r: (-r["main"], -r["all"], r["entry"]))
    return ([r for r in over if status.get(r["entry"]) == "verified"],
            [r for r in over if status.get(r["entry"]) != "verified"])


def section(chosen: list[dict], n_insn: dict[int, str], profile: Path, share: float, title: str = SECTION,
            extra: bool = False) -> list[str]:
    note = (f"# from {profile.relative_to(ROOT).as_posix() if profile.is_relative_to(ROOT) else profile} by "
            f"scripts/lift/hot_list.py --share {share:g}{' --extra' if extra else ''}: entry, n_insn, the main "
            "thread's cycles, all threads' cycles in its window")
    return [title, note] + [f"0x{r['entry']:08x}\t{n_insn[r['entry']]}\t{r['main']}\t{r['all']}" for r in chosen]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--profile", type=Path, default=PROFILE)
    ap.add_argument("--share", type=float, default=0.001, help="of the main thread's or all threads' lifted cycles")
    ap.add_argument("--extra", action="store_true", help="also functions that ran as an extra or atomic form")
    ap.add_argument("--section", default=SECTION, help="the heading line of the section the rows go in")
    ap.add_argument("--write", action="store_true", help=f"put the rows in {HOT.relative_to(ROOT).as_posix()}")
    args = ap.parse_args(argv)
    if not is_heading(args.section):
        print(f"--section {args.section!r}: a heading is a line '# ... additions'")
        return 2
    profile = args.profile.resolve()
    kept, at = without_section(HOT.read_text(encoding="ascii").splitlines(), args.section)
    rows = function_rows(profile)
    if not rows:
        print(f"no function rows in {profile}")
        return 2
    status = read_column([*LEDGERS, EXTRA_LEDGER], "address", "status")
    n_insn = read_column([*LEDGERS, EXTRA_LEDGER], "address", "insn_total")
    chosen, unverified = choose(rows, listed(kept), status, args.share, (COLD, COLD_EXTRA) if args.extra else (COLD,))
    main_total, all_total = sum(r["main"] for r in rows), sum(r["all"] for r in rows)
    for r in chosen:
        print(f"{r['entry']:08x}\t{n_insn[r['entry']]}\t{r['main'] / main_total:.4f}\t{r['all'] / all_total:.4f}\t{r['source']}")
    if unverified:
        print("their /Od row is not verified, not chosen: " + " ".join(f"{r['entry']:08x}" for r in unverified))
    print(f"{len(chosen)} functions, {sum(int(n_insn[r['entry']]) for r in chosen)} instructions: "
          f"{sum(r['main'] for r in chosen) / main_total:.1%} of the main thread's lifted cycles in the window, "
          f"{sum(r['all'] for r in chosen) / all_total:.1%} of all threads'")
    if args.write:
        lines = kept[:at] + section(chosen, n_insn, profile, args.share, args.section, args.extra) + kept[at:]
        HOT.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")
        print(f"written {HOT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
