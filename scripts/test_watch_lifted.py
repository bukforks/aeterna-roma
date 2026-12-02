"""Tests of scripts/lift/watch_lifted.py's parts that need no run: copying the original's records next to the lifted
side's (only records their sidecars vouch for), the log record made from a run log, and keeping a run's records
(only those of this run: a sidecar written since the run began vouches for each) with its exit status.
The records here are made up for the test (their contents are not the game's); what is checked is only what is
copied, refused and written.

    python -m unittest scripts/test_watch_lifted.py
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import game_mirror  # noqa: E402
import rung_noise  # noqa: E402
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
    RECORDS = {"lifted_provenance.json": {"lifted.txt": b"1 d3d\n", "lifted_files.txt": b"1 data\\a.pack\n"},
               "lifted_rungs_provenance.json": {"lifted_windows.txt": b"1 class=x\n"},
               "lifted_profile_provenance.json": {"lifted_mods.log.txt": b"a.pack\n", "lifted_gfx.log.txt": b"gfx\n"}}
    ALL = ["lifted.txt", "lifted_files.txt", "lifted_gfx.log.txt", "lifted_log.txt", "lifted_mods.log.txt",
           "lifted_profile_provenance.json", "lifted_provenance.json", "lifted_rungs_provenance.json", "lifted_windows.txt"]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.records, self.live = Path(self.tmp.name) / "d3d_watch", Path(self.tmp.name) / "live"
        self.records.mkdir()
        self.live.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_writes(self, sidecars=RECORDS, log=True) -> None:
        """What a watched run writes: each sidecar with the records it vouches for, the run log and status.json."""
        for name, records in sidecars.items():
            sidecar(self.records, name, records)
        if log:
            (self.live / "last_run.txt").write_text(self.RUN_LOG, encoding="utf-8")
            (self.live / "status.json").write_text("{}", encoding="utf-8")

    def age(self, seconds: float) -> None:
        """Every file there is made older by seconds: what an earlier run left."""
        for folder in (self.records, self.live):
            for path in folder.iterdir():
                if path.is_file():
                    then = path.stat().st_mtime - seconds
                    os.utime(path, (then, then))

    def test_the_run_is_kept_with_its_log_record(self):
        since = time.time() - 1
        self.run_writes()
        (self.records / "original.txt").write_text("the original's", encoding="utf-8")
        folder, missing = watch_lifted.keep_run(self.records, "20261201_000000", since, self.live)
        self.assertEqual(folder, self.records / "runs" / "20261201_000000" / "records")
        self.assertEqual(missing, [])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), self.ALL)
        self.assertEqual((folder / "lifted_log.txt").read_text(encoding="utf-8"),
                         "first message\\n\nsecond, with a back\\\\slash\\n\n")
        self.assertEqual((folder.parent / "last_run.txt").read_text(encoding="utf-8"), self.RUN_LOG)
        self.assertTrue((folder.parent / "status.json").is_file())
        self.assertEqual(watch_lifted.exit_code(0, missing), 0)

    def test_records_an_earlier_run_left_are_not_kept(self):
        """The Direct3D decode of this run failed: the monitor wrote lifted_files.txt and a provenance for it alone, and
        the window recorder and vfs-log wrote nothing. The earlier run's lifted.txt and the rest stay in the folder."""
        self.run_writes()
        self.age(600)
        since = time.time() - 1
        self.run_writes({"lifted_provenance.json": {"lifted_files.txt": b"1 data\\b.pack\n"}}, log=False)
        folder, missing = watch_lifted.keep_run(self.records, "20261201_000100", since, self.live)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["lifted_files.txt", "lifted_provenance.json"])
        self.assertEqual((folder / "lifted_files.txt").read_bytes(), b"1 data\\b.pack\n")
        self.assertEqual(missing, [
            "lifted.txt: lifted_provenance.json of this run does not vouch for it",
            "lifted_windows.txt: lifted_rungs_provenance.json was not written in this run",
            "lifted_mods.log.txt: lifted_profile_provenance.json was not written in this run",
            "lifted_gfx.log.txt: lifted_profile_provenance.json was not written in this run",
            f"lifted_log.txt: {self.live / 'last_run.txt'} was not written in this run"])
        self.assertFalse((folder.parent / "last_run.txt").exists())
        self.assertFalse((folder.parent / "status.json").exists())
        self.assertEqual(watch_lifted.exit_code(0, missing), 1)
        self.assertEqual(watch_lifted.exit_code(3, missing), 3)

    def test_a_record_changed_after_its_sidecar_was_written_is_not_kept(self):
        since = time.time() - 1
        self.run_writes()
        (self.records / "lifted_windows.txt").write_bytes(b"1 class=y\n")
        folder, missing = watch_lifted.keep_run(self.records, "20261201_000200", since, self.live)
        self.assertNotIn("lifted_windows.txt", [p.name for p in folder.iterdir()])
        self.assertNotIn("lifted_rungs_provenance.json", [p.name for p in folder.iterdir()])
        self.assertEqual(missing, ["lifted_windows.txt: not the record lifted_rungs_provenance.json of this run vouches for"])

    def test_two_keeps_of_one_run_do_not_make_a_noise_floor(self):
        """The failure this guards against: a second noise run whose watchers wrote nothing, filed with the first run's
        records, so that rung_noise.py compares one record with itself and finds every part the same."""
        since = time.time() - 1
        self.run_writes()
        first, missing = watch_lifted.keep_run(self.records, "20261201_000300", since, self.live)
        self.assertEqual(missing, [])
        self.age(600)
        second, missing = watch_lifted.keep_run(self.records, "20261201_000400", time.time() - 1, self.live)
        self.assertEqual(sorted(p.name for p in second.iterdir()), [])
        self.assertEqual(len(missing), 6)
        result = rung_noise.noise(first, second, "lifted")
        self.assertEqual({r["class"] for r in result.values()}, {"not compared"})


class PreferencesTests(unittest.TestCase):
    """--preferences-from: the original launch's preferences.script.txt, made again from its conditions file and
    written into the lifted run's empty profile."""
    CONDITIONS = Path(r"X:\Sandbox\aeterna-k\records\conditions_20261201_195137.json")  # run_original.py's run A of 2026-12-01

    def conditions(self, folder: str, **said) -> Path:
        path = Path(folder) / "conditions_x.json"
        path.write_text(json.dumps({"preferences_written": said}), encoding="utf-8")
        return path

    def test_the_lines_each_with_a_semicolon_and_cr_lf(self):
        with tempfile.TemporaryDirectory() as folder:
            data = b"a 1;\r\nb false;\r\n"
            got, said = watch_lifted.original_preferences(self.conditions(folder, lines=["a 1", "b false"],
                                                                          sha256=hashlib.sha256(data).hexdigest(), read_back="as written: a 1; b false"))
            self.assertEqual(got, data)
            self.assertEqual(said["lines"], ["a 1", "b false"])

    def test_what_cannot_be_made_again_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            sha = hashlib.sha256(b"a 1;\r\n").hexdigest()
            for said in ({}, {"lines": ["a 1"]}, {"lines": ["a 1"], "sha256": sha, "read_back": "differs"},
                         {"lines": ["a 1"], "sha256": hashlib.sha256(b"a 1;\n").hexdigest(), "read_back": "as written"}):
                with self.assertRaises(ValueError, msg=said):
                    watch_lifted.original_preferences(self.conditions(folder, **said))

    def test_run_a_of_2026_12_01(self):
        """The conditions run_original.py wrote for run 20261201_195137: the 23 bytes "gfx_fullscreen false;" CR LF."""
        if not self.CONDITIONS.is_file():
            self.skipTest(f"no {self.CONDITIONS}")
        data, said = watch_lifted.original_preferences(self.CONDITIONS)
        self.assertEqual(data, b"gfx_fullscreen false;\r\n")
        self.assertEqual(said["sha256"], "ff9e95d4cef3c5b50f4297836cdf5919433b19222326ef2c38da7abe87de698a")

    def test_written_where_the_lifted_game_reads_them(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder) / "profile"
            self.assertIsNone(watch_lifted.preferences_state(profile))
            said = watch_lifted.seed_preferences(profile, b"a 1;\r\n", {"from": "x", "lines": ["a 1"], "sha256": "s"})
            path = profile / "The Creative Assembly" / "Rome2" / "scripts" / "preferences.script.txt"
            self.assertEqual((said["path"], said["read_back"], path.read_bytes()), (str(path), "as written", b"a 1;\r\n"))
            self.assertEqual(watch_lifted.preferences_state(profile),
                             {"path": str(path), "size": 6, "sha256": hashlib.sha256(b"a 1;\r\n").hexdigest()})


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
        self.assertIn('strcmp(argv[i], "--game-dir") == 0', main, "the mirror reaches live.exe as its last --game-dir")

    def run_main(self, argv: list[str]) -> tuple[int, dict, str]:
        seen: dict = {}

        def watched_run(live_args, records, fresh_profile, lock_wait, behind=False, mirror=None, preferences=None):
            seen.update(live_args=live_args, fresh_profile=fresh_profile, behind=behind, mirror=mirror,
                        **({"preferences": preferences} if preferences is not None else {}))
            return 0

        with mock.patch.object(watch_lifted, "watched_run", watched_run), mock.patch.object(watch_lifted, "elevated", lambda: True), \
                mock.patch.object(watch_lifted, "copy_original", lambda source, records: []), contextlib.redirect_stdout(io.StringIO()) as out:
            code = watch_lifted.main(argv)
        return code, seen, out.getvalue()

    def test_the_original_s_conditions(self):
        """--original-conditions: no DPI declaration, the window behind (the launcher's --behind and live.exe --front 0),
        the game mirror, an empty profile."""
        code, seen, _ = self.run_main(["--menu", "--original-conditions"])
        self.assertEqual(code, 0)
        self.assertEqual(seen, {"live_args": [*watch_lifted.MENU_ARGS, "--dpi-aware", "0", "--front", "0"], "fresh_profile": True,
                                "behind": True, "mirror": game_mirror.MIRROR.absolute()})
        code, seen, _ = self.run_main(["--menu", "--behind", "--game-mirror", r"X:\elsewhere\Total War Rome II"])
        self.assertEqual((seen["live_args"][-2:], seen["behind"], seen["mirror"], seen["fresh_profile"]),
                         (["--front", "0"], True, Path(r"X:\elsewhere\Total War Rome II"), False))
        code, seen, _ = self.run_main(["--menu"])
        self.assertEqual((seen["live_args"], seen["behind"], seen["mirror"]), (list(watch_lifted.MENU_ARGS), False, None), "as before")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_main(["--menu", "--behind", "--front", "1"])

    def test_the_preferences_of_an_original_launch(self):
        """--preferences-from needs an empty profile and passes the original launch's preferences on; a conditions file
        whose preferences cannot be made again byte for byte runs nothing."""
        with tempfile.TemporaryDirectory() as folder:
            good, bad = Path(folder) / "conditions_good.json", Path(folder) / "conditions_bad.json"
            data = b"gfx_fullscreen false;\r\n"
            good.write_text(json.dumps({"preferences_written": {"lines": ["gfx_fullscreen false"], "sha256": hashlib.sha256(data).hexdigest(),
                                                                "read_back": "as written: gfx_fullscreen false"}}), encoding="utf-8")
            bad.write_text(json.dumps({"preferences_written": {"lines": ["gfx_fullscreen false"], "sha256": "0" * 64,
                                                               "read_back": "as written: gfx_fullscreen false"}}), encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_main(["--menu", "--preferences-from", str(good)])
            code, seen, _ = self.run_main(["--menu", "--original-conditions", "--preferences-from", str(good)])
            self.assertEqual((code, seen["fresh_profile"], seen["preferences"][0]), (0, True, data))
            self.assertEqual(seen["preferences"][1]["lines"], ["gfx_fullscreen false"])
            code, seen, out = self.run_main(["--menu", "--original-conditions", "--preferences-from", str(bad)])
            self.assertEqual((code, seen), (2, {}))
            self.assertIn("REFUSED: ", out)

    def test_no_writes_from_the_mirror(self):
        code, seen, out = self.run_main(["--game-mirror", "--", "--max-frames", "1", "--allow-writes", "1"])
        self.assertEqual((code, seen), (2, {}))
        self.assertIn("REFUSED: --allow-writes with --game-mirror", out)

    def test_tee_keeps_what_it_prints(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as out:
            path = Path(folder) / "launcher.txt"
            code = watch_lifted.tee([sys.executable, "-c", "import sys; print('one'); print('two', file=sys.stderr); sys.exit(3)"], path)
            self.assertEqual(code, 3)
            self.assertEqual(sorted(path.read_text(encoding="utf-8").splitlines()), ["one", "two"])
        self.assertEqual(sorted(out.getvalue().splitlines()), ["one", "two"])


if __name__ == "__main__":
    unittest.main()
