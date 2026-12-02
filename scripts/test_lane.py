#!/usr/bin/env python3
"""scripts/lift/lane.py on stand-in folders: a temporary git repository with its own "origin/main", a stand-in game
folder holding a sentinel file, stand-in public inputs and a stand-in seed checkout. create makes the worktree, the
junctions and the seed copy (runs' outputs left out); remove deletes the junctions alone and the sentinel survives,
the worktree is pruned and the branch deleted; remove refuses a worktree with changes, a branch with commits origin/main
does not have (unless --force) and a lane whose run holds a live-run slot; create refuses a path or a branch that
exists. Needs git and robocopy; builds nothing and starts nothing.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "lift"))
import lane  # noqa: E402

SENTINEL = "stand-in for the game install: must survive every removal\n"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


class LaneTest(unittest.TestCase):
    def setUp(self):
        # resolve(): git names a worktree by its long path; GitHub's runners give TEMP as an 8.3 short one (RUNNER~1)
        self.tmp = Path(tempfile.mkdtemp(prefix="lane_test_")).resolve()
        self.addCleanup(self.cleanup)
        self.repo, self.sandbox, self.base = self.tmp / "main", self.tmp / "sandbox", self.tmp / "base"
        self.repo.mkdir()
        self.sandbox.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "lane-test@example.invalid")
        git(self.repo, "config", "user.name", "lane test")
        (self.repo / ".gitignore").write_text("Total War Rome II/\ngenerated/\nout/\n", encoding="utf-8", newline="\n")
        (self.repo / "README.md").write_text("stand-in\n", encoding="utf-8", newline="\n")
        (self.repo / "work").mkdir()
        (self.repo / "work" / "notes.md").write_text("tracked\n", encoding="utf-8", newline="\n")  # work\ has tracked files
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "stand-in")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.game = self.repo / lane.GAME / "empire.retail.dll"
        self.game.parent.mkdir()
        self.game.write_text(SENTINEL, encoding="utf-8")
        for rel in lane.PUBLIC:
            (self.repo / rel).mkdir(parents=True)
            (self.repo / rel / "input.txt").write_text(SENTINEL, encoding="utf-8")
        live = self.base / "generated" / "lifted" / "live"
        (live / "profile").mkdir(parents=True)
        (self.base / "generated" / "lifted" / "core").mkdir()
        for rel in ("live/live.exe", "live/lifted.dll", "live/image.bin", "core/batch0.obj", "core/.live_deps.json",
                    "live/last_run.txt", "live/frame.bmp", "live/orig.trace", "live/orig.mem", "live/orig.heap",
                    "live/profile/kept.txt"):
            (self.base / "generated" / "lifted" / rel).write_text(rel, encoding="utf-8")
        self.said: list[str] = []
        for patch in (mock.patch.object(lane.live_lock, "slots", lambda: 1),
                      mock.patch.object(lane.live_lock, "read_info", lambda slot: None),
                      mock.patch.object(lane.run_log, "compat_layer", lambda exe: "")):
            patch.start()
            self.addCleanup(patch.stop)

    def cleanup(self):
        """Links first, as lane.py does, so that the folder's removal cannot reach through one."""
        for link in lane.links(self.tmp):
            if os.lstat(link).st_file_attributes & 0x10:
                os.rmdir(link)
            else:
                os.unlink(link)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def create(self, name: str = "demo", **kw) -> Path:
        kw = {"base": "origin/main", "seed_from": self.base, "public_inputs": True, "build": False, **kw}
        return lane.create(name, repo=self.repo, sandbox=self.sandbox, say=self.said.append, **kw)

    def remove(self, name: str = "demo", **kw) -> None:
        lane.remove(name, repo=self.repo, sandbox=self.sandbox, say=self.said.append, **kw)

    def worktree_listed(self, path: Path) -> bool:
        return any(lane.same(path, wt) for wt in lane.worktrees(self.repo))

    def assert_inputs_intact(self):
        self.assertEqual(self.game.read_text(encoding="utf-8"), SENTINEL)
        for rel in lane.PUBLIC:
            self.assertEqual((self.repo / rel / "input.txt").read_text(encoding="utf-8"), SENTINEL)

    def test_create_then_remove(self):
        path = self.create()
        self.assertEqual(path, self.sandbox / "aeterna-demo")
        self.assertEqual(git(path, "rev-parse", "--abbrev-ref", "HEAD").strip(), "lane/demo")
        for rel in (lane.GAME, *lane.PUBLIC):
            self.assertTrue(os.path.isjunction(path / rel), rel)
        self.assertEqual((path / lane.GAME / "empire.retail.dll").read_text(encoding="utf-8"), SENTINEL)
        copied = sorted(p.relative_to(path / "generated" / "lifted").as_posix()
                        for p in (path / "generated" / "lifted").rglob("*") if p.is_file())
        self.assertEqual(copied, ["core/.live_deps.json", "core/batch0.obj", "live/image.bin", "live/lifted.dll", "live/live.exe"])
        self.assertIn("compatibility layer of", "\n".join(self.said))
        listed = lane.list_lanes(self.repo, self.sandbox)
        self.assertEqual(len(listed), 1)
        self.assertIn("lane/demo", listed[0])
        self.assertIn("0 ahead, 0 behind origin/main; clean; last run none; no live-run slot; compatibility layer none", listed[0])

        self.remove()
        self.assert_inputs_intact()
        self.assertFalse(os.path.lexists(path))
        self.assertFalse(self.worktree_listed(path))
        self.assertFalse(lane.branch_exists(self.repo, "lane/demo"))
        said = "\n".join(self.said)
        self.assertIn(f"link {path / lane.GAME} removed; ", said)
        self.assertIn("is still there", said)

    def test_remove_refuses_a_worktree_with_changes(self):
        path = self.create()
        (path / "scratch.txt").write_text("not committed\n", encoding="utf-8")
        with self.assertRaisesRegex(lane.LaneError, "has changes"):
            self.remove()
        (path / "scratch.txt").unlink()
        (path / "README.md").write_text("edited\n", encoding="utf-8")
        with self.assertRaisesRegex(lane.LaneError, "has changes"):
            self.remove(force=True)  # --force never drops a lane's uncommitted work
        self.assertTrue(os.path.isjunction(path / lane.GAME))  # nothing was unlinked before the refusal
        self.assertTrue(self.worktree_listed(path))
        self.assert_inputs_intact()
        git(path, "checkout", "--", "README.md")
        self.remove()
        self.assertFalse(self.worktree_listed(path))
        self.assert_inputs_intact()

    def test_remove_keeps_a_branch_with_unmerged_commits_unless_forced(self):
        path = self.create(public_inputs=False)
        (path / "README.md").write_text("lane work\n", encoding="utf-8", newline="\n")
        git(path, "commit", "-q", "-am", "lane work")
        with self.assertRaisesRegex(lane.LaneError, "1 commits that origin/main does not"):
            self.remove()
        self.assertTrue(self.worktree_listed(path))
        self.remove(force=True)
        self.assertFalse(self.worktree_listed(path))
        self.assertFalse(lane.branch_exists(self.repo, "lane/demo"))
        self.assert_inputs_intact()

    def test_remove_refuses_a_lane_whose_run_holds_a_slot(self):
        path = self.create(seed_from=None)
        info = {"pid": 1, "what": "live.exe (build_live.py --run)", "since": "2026-12-01 00:00:00", "checkout": str(path)}
        with mock.patch.object(lane.live_lock, "read_info", lambda slot: info):
            with self.assertRaisesRegex(lane.LaneError, "holds a slot"):
                self.remove()
            self.assertIn("slot 0:", lane.list_lanes(self.repo, self.sandbox)[0])
        self.assertTrue(os.path.isjunction(path / lane.GAME))
        self.remove()

    def test_create_refuses_a_path_or_branch_that_exists(self):
        (self.sandbox / "aeterna-taken").mkdir()
        with self.assertRaisesRegex(lane.LaneError, "exists"):
            self.create("taken")
        git(self.repo, "branch", "lane/other")
        with self.assertRaisesRegex(lane.LaneError, "the branch lane/other exists"):
            self.create("other")
        self.assertFalse((self.sandbox / "aeterna-other").exists())
        with self.assertRaisesRegex(lane.LaneError, "lane name"):
            self.create("../escape")
        self.assertEqual([wt for wt in lane.worktrees(self.repo) if not lane.same(wt, self.repo)], [])

    def test_links_are_found_without_entering_them(self):
        """A junction inside a linked folder is not listed (the search does not go in), nor are the linked files."""
        target, root = self.tmp / "target", self.tmp / "tree"
        (target / "deep").mkdir(parents=True)
        (root / "a" / "b").mkdir(parents=True)
        lane.junction(target / "deep" / "inner", self.repo / lane.GAME)
        lane.junction(root / "a" / "b" / "outer", target)
        self.assertEqual(lane.links(root), [root / "a" / "b" / "outer"])
        lane.unlink(root / "a" / "b" / "outer", self.said.append)
        self.assertTrue(os.path.isjunction(target / "deep" / "inner"))
        self.assert_inputs_intact()

    def test_the_seed_command_is_the_recorded_one(self):
        self.assertEqual(lane.SEED, ["/E", "/COPY:DAT", "/DCOPY:T", "/MT:16", "/XD", "profile", "live_private", "live_profile",
                                     "/XF", "last_run.txt", "*.bmp", "*.mem", "*.heap", "*.trace"])


if __name__ == "__main__":
    unittest.main()
