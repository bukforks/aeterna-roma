"""Tests of scripts/lift/watch_lifted.py's parts that need no run: copying the original's records next to the lifted
side's (only records their sidecars vouch for), the log record made from a run log, and keeping a run's records.
The records here are made up for the test (their contents are not the game's); what is checked is only what is
copied, refused and written.

    python -m unittest scripts/test_watch_lifted.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import watch_lifted  # noqa: E402


def sidecar(folder: Path, name: str, records: dict[str, bytes]) -> None:
    for record, data in records.items():
        (folder / record).write_bytes(data)
    (folder / name).write_text(json.dumps({"records": {r: hashlib.sha256(d).hexdigest() for r, d in records.items()}}),
                               encoding="utf-8")


class CopyOriginalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.source = Path(self.tmp.name) / "canonical"
        self.records = Path(self.tmp.name) / "checkout"
        self.source.mkdir()
        sidecar(self.source, "original_provenance.json", {"original.txt": b"1 d3d\n", "original_files.txt": b"1 data\\a.pack\n"})
        sidecar(self.source, "original_rungs_provenance.json", {"original_windows.txt": b"1 class=x\n"})
        (self.source / "original_20261130_210657.txt").write_bytes(b"a dated copy: not a role record\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_vouched_records_and_their_sidecars_are_copied_byte_for_byte(self):
        said = watch_lifted.copy_original(self.source, self.records)
        copied = sorted(p.name for p in self.records.iterdir())
        self.assertEqual(copied, ["original.txt", "original_files.txt", "original_provenance.json",
                                  "original_rungs_provenance.json", "original_windows.txt"])
        for name in copied:
            self.assertEqual((self.records / name).read_bytes(), (self.source / name).read_bytes())
        self.assertTrue(said[0].startswith(f"copied from {self.source}"))

    def test_a_record_that_is_not_the_one_its_sidecar_vouches_for_stops_the_copy(self):
        (self.source / "original_files.txt").write_bytes(b"1 data\\b.pack\n")
        said = watch_lifted.copy_original(self.source, self.records)
        self.assertFalse(self.records.exists())
        self.assertIn("NOT COPIED", said[0])
        self.assertIn("original_files.txt", said[0])

    def test_nothing_is_copied_over_records_of_the_original_already_there(self):
        self.records.mkdir()
        (self.records / "original.txt").write_bytes(b"the checkout's own\n")
        said = watch_lifted.copy_original(self.source, self.records)
        self.assertEqual((self.records / "original.txt").read_bytes(), b"the checkout's own\n")
        self.assertEqual(sorted(p.name for p in self.records.iterdir()), ["original.txt"])
        self.assertIn("none copied", said[0])


class KeepRunTests(unittest.TestCase):
    RUN_LOG = ("launcher: a line of the runner\n"
               "guest: first message\nguest: second, with a back\\slash\n"
               "live: a runner line on stderr\n")

    def test_the_run_is_kept_with_its_log_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            records, live = Path(tmp) / "d3d_watch", Path(tmp) / "live"
            records.mkdir()
            live.mkdir()
            for name in ("lifted.txt", "lifted_windows.txt", "lifted_provenance.json", "original.txt"):
                (records / name).write_text(name, encoding="utf-8")
            (live / "last_run.txt").write_text(self.RUN_LOG, encoding="utf-8")
            (live / "status.json").write_text("{}", encoding="utf-8")
            folder = watch_lifted.keep_run(records, "20261201_000000", live)
            self.assertEqual(folder, records / "runs" / "20261201_000000" / "records")
            self.assertEqual(sorted(p.name for p in folder.iterdir()),
                             ["lifted.txt", "lifted_log.txt", "lifted_provenance.json", "lifted_windows.txt"])
            self.assertEqual((folder / "lifted_log.txt").read_text(encoding="utf-8"),
                             "first message\\n\nsecond, with a back\\\\slash\\n\n")
            self.assertEqual((folder.parent / "last_run.txt").read_text(encoding="utf-8"), self.RUN_LOG)
            self.assertTrue((folder.parent / "status.json").is_file())


class ArgumentTests(unittest.TestCase):
    def test_the_menu_run_is_the_protocols(self):
        self.assertEqual(watch_lifted.MENU_ARGS,
                         ("--max-insns", "0", "--max-seconds", "480", "--stop-after", "log:TIME TO FIRST FRAME+15"))

    def test_the_conditions_reach_live_exe(self):
        text = Path(watch_lifted.__file__).read_text(encoding="utf-8")
        self.assertIn('("--dpi-aware", args.dpi_aware)', text)
        self.assertIn('("--front", args.front)', text)
        main = (ROOT / "port" / "lifted_live" / "live_main.c").read_text(encoding="utf-8")
        self.assertIn('strcmp(argv[i], "--front") == 0', main)
        self.assertIn("if (g_front_ask) {", main)


if __name__ == "__main__":
    unittest.main()
