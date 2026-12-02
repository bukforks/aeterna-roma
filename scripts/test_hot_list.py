#!/usr/bin/env python3
"""scripts/lift/hot_list.py on made-up profile rows (the cycles here are not a run's) and on the committed hot list."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import hot_list  # noqa: E402


def row(entry: int, main: int, all_: int, tier: str = hot_list.COLD) -> dict:
    return {"entry": entry, "main": main, "all": all_, "source": "batch_f000.c", "tier": tier}


class ChooseTests(unittest.TestCase):
    ROWS = [row(0x10, 600, 600), row(0x20, 0, 300), row(0x30, 50, 50), row(0x40, 340, 40, hot_list.COLD_EXTRA),
            row(0x50, 5, 5), row(0x60, 5, 5, "hot, /O2")]  # main 1000 in all, all threads 1000

    def test_share_of_either_thread_set(self) -> None:
        status = {e: "verified" for e in (0x10, 0x20, 0x30, 0x40, 0x50)}
        chosen, unverified = hot_list.choose(self.ROWS, set(), status, 0.05)
        self.assertEqual([r["entry"] for r in chosen], [0x10, 0x30, 0x20], "main thread's busiest first; 0x20 by all threads")
        self.assertEqual(unverified, [])
        chosen, _ = hot_list.choose(self.ROWS, {0x10}, status, 0.05, (hot_list.COLD, hot_list.COLD_EXTRA))
        self.assertEqual([r["entry"] for r in chosen], [0x40, 0x30, 0x20], "listed rows are left out; --extra takes 0x40")

    def test_unverified_rows_are_not_chosen(self) -> None:
        chosen, unverified = hot_list.choose(self.ROWS, set(), {0x10: "verified", 0x30: "mismatch"}, 0.05)
        self.assertEqual(([r["entry"] for r in chosen], [r["entry"] for r in unverified]), ([0x10], [0x30, 0x20]))


class SectionTests(unittest.TestCase):
    LINES = ["entry\tn_insn\tsteps\tentries", "0x00000001\t1\t2\t3", "# battle-load profile additions", "0x00000002\t1\t2\t0",
             hot_list.SECTION, "# from x by y", "0x00000003\t1\t2\t3", "# later additions", "0x00000004\t1\t2\t3"]

    def test_replaces_only_its_section(self) -> None:
        kept, at = hot_list.without_section(self.LINES, hot_list.SECTION)
        self.assertEqual(kept, self.LINES[:4] + self.LINES[7:])
        self.assertEqual(at, 4)
        self.assertEqual(hot_list.listed(kept), {1, 2, 4})
        self.assertEqual(hot_list.without_section(self.LINES, "# other additions"), (self.LINES, len(self.LINES)))

    def test_rows_and_note(self) -> None:
        lines = hot_list.section([row(0x1156d710, 7, 9)], {0x1156d710: "207"}, ROOT / "p.tsv", 0.001, extra=True)
        self.assertEqual(lines, [hot_list.SECTION, "# from p.tsv by scripts/lift/hot_list.py --share 0.001 --extra: entry, "
                                 "n_insn, the main thread's cycles, all threads' cycles in its window", "0x1156d710\t207\t7\t9"])

    def test_committed_list_parses_as_build_live_reads_it(self) -> None:
        lines = hot_list.HOT.read_text(encoding="ascii").splitlines()
        self.assertEqual(hot_list.listed(lines), {int(line.split()[0], 16) for line in lines
                                                  if line.strip() and not line.startswith(("#", "entry"))})
        for line in lines:
            if line.startswith("# ") and not line.startswith("# from "):
                self.assertTrue(hot_list.is_heading(line), line)


if __name__ == "__main__":
    unittest.main()
