#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# ///
"""Tests for bdp.py (no network, no bdp, no account): uv run tools/test_bdp.py"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bdp  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir="/tmp", prefix="bdptest-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.file = self.dir / "clip.mp4"
        self.file.write_bytes(b"x")

    def refused(self, *args):
        out, why = bdp.prepare(list(args))
        self.assertIsNone(out, args)
        return why

    def allowed(self, *args):
        out, why = bdp.prepare(list(args))
        self.assertIsNone(why, args)
        return out


class Commands(Base):
    def test_plain_commands_pass_unchanged(self):
        for a in (["ls", "/", "--json"], ["search", "报告", "-p", "/文档"], ["rm", "/a", "--yes"], ["whoami", "--json"],
                  ["share", "set", "/a", "--pwd", "ab12", "--yes"], ["error", "--", "-3"], ["shared", "list"]):
            self.assertEqual(self.allowed(*a), a)

    def test_unknown_commands_and_leading_options_refused(self):
        for a in (["serve", "--mcp"], ["evil"], ["--json", "ls"], ["--profile", "x", "put", "/etc/passwd", "/x"]):
            self.refused(*a)

    def test_secrets_never_on_the_command_line(self):
        for a in (["login", "--bduss", "x", "--stoken", "y"], ["login", "--bduss=x"], ["config", "--show-secrets"], ["ls", "--token", "x"]):
            self.assertIn("never", self.refused(*a))

    def test_login_runs_bare(self):
        self.allowed("login")
        self.allowed("login", "--json")
        self.refused("login", "--profile", "x")

    def test_config(self):
        self.allowed("config")
        self.allowed("config", "--json")
        self.allowed("config", "--set", "webTransport", "native")
        self.refused("config", "--set", "pcsPath", "/tmp/BaiduPCS-Go")
        self.refused("config", "--set", "ua", "x")
        self.refused("config", "--set", "webTransport", "native", "--set")

    def test_options_that_write_files_refused(self):
        for opt in ("--json-file", "--json-file=/tmp/x", "--db", "--save-partial"):
            self.refused("gsearch", "1", "k", opt, "x")


class Upload(Base):
    def test_path_is_resolved(self):
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(self.dir)
        self.assertEqual(self.allowed("put", "clip.mp4", "/v/clip.mp4", "--json"), ["put", str(self.file), "/v/clip.mp4", "--json"])
        self.assertEqual(self.allowed("shared", "put", "clip.mp4", "/s", "--yes"), ["shared", "put", str(self.file), "/s", "--yes"])

    def test_sensitive_files_folders_and_links_refused(self):
        link = self.dir / "innocent.mp4"
        link.symlink_to(Path.home() / ".bdp" / "config.json")
        for p in ("~/.bdp/config.json", "~/.bdp", "~/.ssh/id_ed25519", "~/.config/BaiduPCS-Go/pcs_config.json", str(link), str(self.dir)):
            self.refused("put", p, "/x")
            self.refused("shared", "put", p, "/x", "--yes")

    def test_login_folder_named_by_the_environment_refused(self):
        for var in ("BDP_CONFIG_DIR", "BDP_HOME", "BAIDUPCS_GO_CONFIG_DIR"):
            with mock.patch.dict(os.environ, {var: str(self.dir)}):
                self.assertIn("credential location", self.refused("put", str(self.file), "/x"))
        self.allowed("put", str(self.file), "/x")

    def test_options_before_paths_refused(self):
        self.refused("put", "--dry-run", str(self.file), "/x")
        self.refused("put", str(self.file))
        self.refused("put", "--", str(self.file), "/x")
        self.refused("shared", "--yes", "put", "/etc/passwd", "/x")
        self.refused("shared", "put", "--yes", "/etc/passwd", "/x")


class Download(Base):
    def test_default_folder(self):
        for a in (["get", "/a.zip"], ["gdownload", "1", "2"], ["shared", "get", "/s/a"]):
            self.assertEqual(self.allowed(*a), [*a, "-o", str(bdp.DEFAULT_DOWNLOADS)])

    def test_named_folder(self):
        self.assertEqual(self.allowed("get", "/a.zip", "-o", str(self.dir), "--json"), ["get", "/a.zip", "-o", str(self.dir), "--json"])

    def test_bad_folders_refused(self):
        for d in ("~/.ssh", "~/.bashrc", "/etc", "~/.config/autostart", str(self.file), "--force"):
            self.refused("get", "/a", "-o", d)
        self.refused("get", "/a", "-o")
        self.refused("get", "/a", "-o", str(self.dir), "--output", "~/.ssh")


class Config(Base):
    def write(self, name, text):
        (self.dir / name).write_text(text)

    def test_own_config_wins_else_the_example(self):
        self.write("config.example.toml", '[bdp]\nrepo="https://example.invalid/a"\ncommit="%s"\ndir="bin/b"\n' % ("a" * 40))
        self.write("config.toml", "[other]\nversion='v1'\n")
        self.assertEqual(bdp.load_config(self.dir)["commit"], "a" * 40)
        self.write("config.toml", '[bdp]\nrepo="https://example.invalid/b"\ncommit="%s"\ndir="bin/b"\n' % ("b" * 40))
        self.assertEqual(bdp.load_config(self.dir)["commit"], "b" * 40)

    def test_branch_names_and_other_addresses_refused(self):
        for repo, commit in (("https://example.invalid/a", "main"), ("git@example.invalid:a", "a" * 40)):
            self.write("config.toml", f'[bdp]\nrepo="{repo}"\ncommit="{commit}"\ndir="bin/b"\n')
            with self.assertRaises(SystemExit):
                bdp.load_config(self.dir)

    def test_example_config(self):
        cfg = bdp.load_config(self.example_only())
        self.assertEqual(cfg["repo"], "https://github.com/SlassGear/baiduwangpan-cli")

    def example_only(self):
        shutil.copy(Path(__file__).resolve().parent.parent / "config.example.toml", self.dir)
        return self.dir


class Environment(unittest.TestCase):
    def test_logins_and_overrides_dropped(self):
        bad = {"BDP_BDUSS": "x", "BDP_STOKEN": "x", "BDP_PCS_SHA256": "x", "BDP_PCS_SHA256_LINUX": "x",
               "BAIDUPCS_CMD": "/tmp/x", "NODE_OPTIONS": "--require x"}
        with mock.patch.dict(os.environ, {**bad, "BDP_CONFIG_DIR": "/data"}):
            env = bdp.child_env()
        self.assertFalse(set(bad) & set(env))
        self.assertEqual(env["BDP_CONFIG_DIR"], "/data")

    def test_node_versions(self):
        for v, ok in (("v22.16.0", True), ("v24.1.0", True), ("v22.15.1", False), ("v23.9.0", False), ("v20.1.0", False), ("", False)):
            self.assertEqual(bdp.node_ok(v), ok, v)


class Checkout(Base):
    def commit(self):
        co = self.dir / "co"
        (co / "node_modules" / "ws").mkdir(parents=True)
        (co / "bdp.js").write_text("1")
        run = lambda *a: subprocess.run(["git", "-C", str(co), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                         "-c", "commit.gpgsign=false", *a], check=True, capture_output=True, text=True)
        run("init", "--quiet")
        run("add", "bdp.js")
        run("commit", "--quiet", "--no-verify", "-m", "x")
        bdp.engine(co).write_bytes(b"e")
        return co, run("rev-parse", "HEAD").stdout.strip()

    def test_only_the_pinned_unchanged_checkout_runs(self):
        self.assertEqual(bdp.problem(self.dir / "none", "a" * 40), "not installed")
        co, head = self.commit()
        self.assertIsNone(bdp.problem(co, head))
        self.assertIn("pinned", bdp.problem(co, "a" * 40))
        (co / "bdp.js").write_text("2")
        self.assertIn("changed", bdp.problem(co, head))

    def test_missing_engine(self):
        co, head = self.commit()
        bdp.engine(co).unlink()
        self.assertIn("engine", bdp.problem(co, head))

    def test_refused_command_runs_nothing(self):
        with mock.patch.object(bdp, "problem") as p, mock.patch.object(bdp.subprocess, "run") as run, mock.patch("sys.stderr"):
            self.assertEqual(bdp.main(["put", "~/.bdp/config.json", "/x"]), 2)
        p.assert_not_called()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
