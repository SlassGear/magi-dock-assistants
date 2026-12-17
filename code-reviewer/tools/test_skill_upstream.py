#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Tests for skill_upstream.py, with a stand-in for gh (no network).

Run: uv run tools/test_skill_upstream.py  or  python3 tools/test_skill_upstream.py
"""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("su", Path(__file__).with_name("skill_upstream.py"))
su = importlib.util.module_from_spec(spec)
spec.loader.exec_module(su)

OLD, NEW = "a" * 40, "b" * 40


class FakeGh:
    def __init__(self, commits, files):
        self.commits, self.files, self.calls = commits, files, []

    def __call__(self, *args):
        self.calls.append(args)
        url = args[-1]
        if "/commits?" in url:
            return json.dumps([{"sha": s, "commit": {"committer": {"date": "2026-12-01T00:00:00Z"},
                                                     "message": f"change {s[:3]}\n\nbody"}}
                               for s in self.commits])
        path, ref = url.split("/contents/")[1].split("?ref=")
        return self.files[(path, ref)]


def pin(text="old\n"):
    return {"repo": "o/skills", "branch": "main", "path": "skills/x/SKILL.md",
            "license": "LICENSE", "commit": OLD, "sha256": su.sha256(text)}


class Check(unittest.TestCase):
    def test_nothing_new_prints_nothing(self):
        self.assertEqual(su.check(pin(), FakeGh([OLD, "c" * 40], {})), [])

    def test_lists_commits_newer_than_pin(self):
        lines = su.check(pin(), FakeGh([NEW, OLD], {}))
        self.assertEqual(lines, ["- o/skills skills/x/SKILL.md: bbbbbbb 2026-12-01 change bbb"])

    def test_pin_not_found_is_still_reported(self):
        lines = su.check(pin(), FakeGh([NEW], {}))
        self.assertIn("pinned commit not found", lines[0])


class Update(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / su.COPY).write_text("old\n")

    def test_writes_copy_license_and_pin(self):
        fake = FakeGh([NEW, OLD], {("skills/x/SKILL.md", NEW): "new\n", ("LICENSE", NEW): "MIT\n"})
        diff = su.update(pin(), "2026-12-01", fake, self.dir)
        self.assertIn("-old\n+new\n", diff)
        self.assertEqual((self.dir / su.COPY).read_text(), "new\n")
        self.assertEqual((self.dir / su.LICENSE).read_text(), "MIT\n")
        p = su.load_pin(self.dir / su.PIN.name)
        self.assertEqual((p["commit"], p["sha256"], p["updated"]), (NEW, su.sha256("new\n"), "2026-12-01"))

    def test_current_changes_nothing(self):
        self.assertEqual(su.update(pin(), "2026-12-01", FakeGh([OLD], {}), self.dir), "")
        self.assertFalse((self.dir / su.PIN.name).exists())

    def test_refuses_hand_edited_copy(self):
        (self.dir / su.COPY).write_text("edited\n")
        with self.assertRaises(SystemExit):
            su.update(pin(), "2026-12-01", FakeGh([NEW, OLD], {}), self.dir)
        self.assertEqual((self.dir / su.COPY).read_text(), "edited\n")


if __name__ == "__main__":
    unittest.main()
