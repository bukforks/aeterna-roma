"""Tests of scripts/lift/game_mirror.py on folders made in a temporary folder: a mirror of real folders and hard links,
copies for WRITTEN, the checks that make it fail, and that building never writes into a file of the game folder.
The game folders here are made up for the test.

    python -m unittest scripts/test_game_mirror.py
"""
from __future__ import annotations

import _winapi
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import game_mirror  # noqa: E402

FILES = {"Rome2.exe": b"exe", "empire.retail.dll": b"dll" * 10, "data\\boot.pack": b"boot", "data\\db\\x.bin": b"",
         "launcher\\locales\\et.pak": b"pak"}


class MirrorTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.game = self.base / "game"
        for rel, data in FILES.items():
            (self.game / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.game / rel).write_bytes(data)
        (self.game / "empty folder").mkdir()
        self.mirror = self.base / "checkout" / "generated" / "game_mirror" / "Total War Rome II"

    def build(self, written=()) -> tuple[int, list[str]]:
        return game_mirror.build(self.game, self.mirror, written)

    def test_real_folders_and_hard_links(self) -> None:
        code, said = self.build()
        self.assertEqual(code, 0, said)
        self.assertEqual(said[0], "folders made 5, linked 5, copied 0, kept 0, made again 0, removed 0")
        self.assertEqual(said[-1], "the same files and sizes; every folder real, every file linked or copied as it should be")
        for rel in FILES:
            self.assertTrue(os.path.samefile(self.game / rel, self.mirror / rel), rel)
            self.assertFalse(game_mirror.reparse(self.mirror / rel))
        for folder in ("data", "data\\db", "launcher\\locales", "empty folder"):
            self.assertTrue((self.mirror / folder).is_dir() and not game_mirror.reparse(self.mirror / folder), folder)
        self.assertTrue(said[1].endswith(": 5 files, 5 folders, 40 bytes"), said[1])
        self.assertTrue(said[2].endswith(": 5 files (5 hard links to the game folder's, 0 copies), 5 folders, 40 bytes"), said[2])
        self.assertEqual(self.build()[1][0], "folders made 0, linked 0, copied 0, kept 5, made again 0, removed 0", "a second build keeps all")

    def test_written_files_are_copies(self) -> None:
        code, said = self.build(("data\\boot.pack",))
        self.assertEqual(code, 0, said)
        self.assertFalse(os.path.samefile(self.game / "data\\boot.pack", self.mirror / "data\\boot.pack"))
        self.assertEqual((self.mirror / "data\\boot.pack").read_bytes(), b"boot")
        (self.mirror / "data\\boot.pack").write_bytes(b"BOOT")  # what a run may do to a copy
        self.assertEqual((self.game / "data\\boot.pack").read_bytes(), b"boot", "a copy is not the game's file")
        self.assertIn("4 hard links to the game folder's, 1 copies", game_mirror.check(self.game, self.mirror, ("data\\boot.pack",))[1][1])
        ok, said = game_mirror.check(self.game, self.mirror, ())
        self.assertFalse(ok)
        self.assertIn("a copy where a hard link to the game folder's file belongs: data\\boot.pack", said)

    def test_a_written_file_that_is_a_link_is_a_danger(self) -> None:
        self.build()
        ok, said = game_mirror.check(self.game, self.mirror, ("Rome2.exe",))
        self.assertFalse(ok)
        self.assertIn("DANGER: Rome2.exe is a file a lifted run writes (WRITTEN) and a hard link to the game folder's", said)
        code, said = self.build(("Rome2.exe",))
        self.assertEqual(code, 0, said)
        self.assertIn("made again 1", said[0], "the link is replaced by a copy")
        self.assertFalse(os.path.samefile(self.game / "Rome2.exe", self.mirror / "Rome2.exe"))
        self.assertEqual(self.build(("nothing.txt",))[0], 2, "WRITTEN names only files the game folder has")

    def test_differences_fail_the_check(self) -> None:
        self.build()
        (self.mirror / "launcher\\locales\\et.pak").unlink()
        (self.mirror / "extra.txt").write_bytes(b"x")
        ok, said = game_mirror.check(self.game, self.mirror)
        self.assertFalse(ok)
        self.assertIn("not in the mirror: launcher\\locales\\et.pak", said)
        self.assertIn("not in the game folder: extra.txt", said)
        code, said = self.build()
        self.assertEqual(code, 0, said)
        self.assertIn("linked 1", said[0])
        self.assertIn("removed 1", said[0])

    def test_build_never_writes_into_an_existing_file(self) -> None:
        self.build()
        (self.mirror / "Rome2.exe").unlink()
        (self.mirror / "Rome2.exe").write_bytes(b"something else, longer")
        ok, said = game_mirror.check(self.game, self.mirror)
        self.assertFalse(ok)
        self.assertIn("another size: Rome2.exe (3 bytes in the game folder, 22 in the mirror)", said)
        code, said = self.build()
        self.assertEqual(code, 0, said)
        self.assertEqual((self.game / "Rome2.exe").read_bytes(), b"exe", "the game's file is untouched")
        self.assertTrue(os.path.samefile(self.game / "Rome2.exe", self.mirror / "Rome2.exe"))

    def test_reparse_points_are_refused(self) -> None:
        self.build()
        _winapi.CreateJunction(str(self.game / "data"), str(self.mirror / "junction"))
        ok, said = game_mirror.check(self.game, self.mirror)
        self.assertFalse(ok)
        self.assertIn("a reparse point in the mirror: junction", said)
        code, said = self.build()
        self.assertEqual(code, 2)
        self.assertIn("REFUSED: the mirror holds reparse points", said[0])
        self.assertTrue((self.game / "data\\boot.pack").is_file(), "nothing was deleted through the junction")
        os.rmdir(self.mirror / "junction")
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        _winapi.CreateJunction(str(elsewhere), str(self.base / "through"))
        code, said = game_mirror.build(self.game, self.base / "through" / "mirror")
        self.assertEqual(code, 2)
        self.assertTrue(any("reparse point" in line for line in said), said)
        os.rmdir(self.base / "through")
        self.assertEqual(game_mirror.build(self.game, self.game / "mirror")[0], 2, "not inside the game folder")
        self.assertEqual(game_mirror.build(self.base / "no such folder", self.mirror)[0], 2)

    def test_a_short_name_on_the_way_is_not_a_reparse_point(self) -> None:
        """A GitHub runner's temporary folder is C:\\Users\\RUNNER~1\\...: an 8.3 short name, which realpath writes
        out in full. The mirror under it is made, and a junction on the way is still refused."""
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        if not ctypes.windll.kernel32.GetShortPathNameW(str(self.base), buf, len(buf)):
            self.skipTest("GetShortPathNameW failed")
        short = Path(buf.value)
        if os.path.normcase(str(short)) == os.path.normcase(str(self.base)):
            (self.base / "a folder with a long name").mkdir()
            ctypes.windll.kernel32.GetShortPathNameW(str(self.base / "a folder with a long name"), buf, len(buf))
            short = Path(buf.value)
            if short.name.lower() == "a folder with a long name":
                self.skipTest("this volume makes no 8.3 short names")
        mirror = short / "checkout" / "generated" / "game_mirror" / "Total War Rome II"
        self.assertNotEqual(Path(os.path.realpath(short)), short, "the test needs a path realpath rewrites")
        self.assertEqual(game_mirror.refusals(game_mirror.game_folder(self.game), mirror), [])
        code, said = game_mirror.build(self.game, mirror)
        self.assertEqual(code, 0, said)
        short_game = short / "game"
        self.assertEqual(game_mirror.build(short_game, short_game / "mirror")[0], 2, "not inside the game folder")
        self.assertEqual(game_mirror.build(short_game, self.game / "mirror")[0], 2, "not inside it by its long name")
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        _winapi.CreateJunction(str(elsewhere), str(self.base / "through"))
        self.addCleanup(os.rmdir, self.base / "through")
        self.assertTrue(any("is a reparse point" in line for line in game_mirror.refusals(self.game, short / "through" / "m")))

    def test_the_game_folder_followed_through_its_junction(self) -> None:
        _winapi.CreateJunction(str(self.game), str(self.base / "Total War Rome II"))
        self.assertEqual(game_mirror.game_folder(self.base / "Total War Rome II"), Path(os.path.realpath(self.game)))
        os.rmdir(self.base / "Total War Rome II")


if __name__ == "__main__":
    unittest.main()
