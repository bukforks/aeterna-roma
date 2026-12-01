"""Adds the trials a run with other trial parameters found to the trials files, for `driver.py run --replay`.

    python scripts/lift/merge_trials.py [trial parameters of driver.py run] [--list FILE] [--dry-run]

A `driver.py run` with parameters other than the defaults (a longer directed search, more seeds explored) writes
its batches under keys of their own, which `driver.py ledger` does not read. This takes the batch results of the
current tools made with the parameters given (not replays), and for every function verified there appends the
trials that added coverage (`used`, extra trials first, then directed ones) and that its row in
port/lifted/trials_part{1,2}.tsv does not list yet. Nothing counts until `driver.py run --all --replay` has run
them on both sides with the default parameters and `driver.py ledger` has merged that, by the ledger's own rules.

A function the run did not verify gets nothing: its mismatching trials are printed (address, trial, both sides'
result lines) and left for a fix of the lifter; adding coverage to a function known to differ on some input would
hide it.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import batch_verify as bv  # noqa: E402
import driver  # noqa: E402


def read_tokens() -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for name in driver.TRIALS_PARTS:
        lines = (driver.LEDGER_DIR / name).read_text(encoding="ascii").splitlines()
        if lines[:1] != ["\t".join(driver.TRIALS_COLUMNS)]:
            raise SystemExit(f"{driver.LEDGER_DIR / name}: not a trials file")
        for line in lines[1:]:
            address, tokens = line.split("\t")
            out[int(address, 16)] = tokens.split(" ")
    return out


def write_tokens(tokens: dict[int, list[str]]) -> None:
    boundary = driver.part_boundary()
    for n, name in enumerate(driver.TRIALS_PARTS):
        rows = [f"{a:08x}\t" + " ".join(t) for a, t in sorted(tokens.items()) if t and (a < boundary) == (n == 0)]
        text = "\t".join(driver.TRIALS_COLUMNS) + "\n" + "".join(row + "\n" for row in rows)
        (driver.LEDGER_DIR / name).write_text(text, encoding="ascii", newline="\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    driver.add_params(ap)
    ap.add_argument("--list", type=Path, metavar="FILE", help="only the functions this file names (as driver.py --list)")
    ap.add_argument("--dry-run", action="store_true", help="count, write nothing")
    args = ap.parse_args(argv)
    params = driver.params_of(args)
    if params == bv.Params():
        raise SystemExit("these are the default parameters: driver.py ledger merges such results itself")
    tools = bv.tool_hash(driver.image_sha256())
    results = [r for r in driver.current_results(tools, params, args.retry_seeds) if not r.get("replay")]
    rows = driver.rows_by_address(results)
    if args.list:
        wanted = {int(line.split("#")[0].split()[0], 16) for line in args.list.read_text(encoding="ascii").splitlines()
                  if line.split("#")[0].strip()}
        rows = {a: row for a, row in rows.items() if a in wanted}
    if not rows:
        raise SystemExit("no batch results of the current tools with these parameters")

    tokens = read_tokens()
    added = functions = 0
    not_verified = []
    for addr, row in sorted(rows.items()):
        if row["status"] != "verified":
            not_verified.append((addr, row))
            continue
        have = tokens.setdefault(addr, [])
        new = [t for kind in ("extra", "search") for t in row[kind]["used"] if t not in have]
        if new:
            have += new
            added += len(new)
            functions += 1
    print(f"{len(results)} batch results, {len(rows)} functions: {added} trials added to {functions} functions; "
          f"{len(not_verified)} functions not verified there")
    for addr, row in not_verified:
        print(f"{addr:08x} {row['status']}: {row['note']}")
        for m in row.get("mismatches", []):
            print(f"  trial {m.get('trial', m['seed'])} (seed {m['seed']}, mode {m['mode']}):")
            print(f"    ref  {m['ref']}")
            print(f"    lift {m['lift']}")
    if not args.dry_run:
        write_tokens(tokens)
    return 0


if __name__ == "__main__":
    sys.exit(main())
