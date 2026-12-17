#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Tests for bili_upload (no network, no biliup): uv run tools/test_bili_upload.py"""

from __future__ import annotations

import sys
import tempfile
import tomllib
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bili_upload as bu  # noqa: E402

NOW = datetime(2026, 11, 27, 12, 0).timestamp()


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "v.mp4").write_bytes(b"x")
        (self.dir / "c.jpg").write_bytes(b"x")

    def draft(self, **kw):
        d = {"title": "【Godot 4】平台跳跃", "files": ["v.mp4"], "tags": ["Godot", "游戏开发"], "tid": 231, "copyright": 1, "desc": "简介"}
        d.update(kw)
        return d


class TestValidate(Base):
    def test_ok(self):
        self.assertEqual(bu.validate(self.draft(cover="c.jpg", tid_v2=2096), self.dir, NOW), [])

    def test_limits(self):
        errs = bu.validate(self.draft(title="字" * 81, desc="x" * 2001, tags=[f"t{i}" for i in range(11)]), self.dir, NOW)
        self.assertTrue(any("81" in e for e in errs))
        self.assertTrue(any("2001" in e for e in errs))
        self.assertTrue(any("11 个" in e for e in errs))

    def test_tags(self):
        errs = bu.validate(self.draft(tags=["a,b", "x" * 21, "A", "a", ""]), self.dir, NOW)
        text = "\n".join(errs)
        for pat in ("逗号", "过长", "重复", "空标签"):
            self.assertIn(pat, text)

    def test_files_cover_tid(self):
        errs = "\n".join(bu.validate(self.draft(files=["nope.mp4"], cover="nope.gif", tid=0), self.dir, NOW))
        self.assertIn("视频文件不存在", errs)
        self.assertIn("封面文件不存在", errs)
        self.assertIn("tid 缺失", errs)

    def test_reprint_needs_source(self):
        self.assertTrue(bu.validate(self.draft(copyright=2), self.dir, NOW))
        self.assertEqual(bu.validate(self.draft(copyright=2, source="https://x"), self.dir, NOW), [])

    def test_dtime_window(self):
        self.assertEqual(bu.validate(self.draft(dtime="2026-11-28 20:00"), self.dir, NOW), [])
        self.assertTrue(bu.validate(self.draft(dtime="2026-11-27 13:00"), self.dir, NOW))
        self.assertTrue(bu.validate(self.draft(dtime="2026-12-31 13:00"), self.dir, NOW))
        self.assertTrue(bu.validate(self.draft(dtime="tomorrow"), self.dir, NOW))

    def test_ai_declaration_is_bool(self):
        self.assertEqual(bu.validate(self.draft(ai_declaration=True), self.dir, NOW), [])
        self.assertTrue(bu.validate(self.draft(ai_declaration="yes"), self.dir, NOW))

    def test_already_submitted(self):
        self.assertTrue(any("已经提交" in e for e in bu.validate(self.draft(status="submitted", bvid="BV1"), self.dir, NOW)))

    def test_draft_fields(self):
        (self.dir / "c43.png").write_bytes(b"x")
        ok = self.draft(cover="c.jpg", cover43="c43.png", partition="游戏", topic="独立游戏开发",
                        collection="示例合集", draft_id=12345)
        self.assertEqual(bu.validate(ok, self.dir, NOW), [])
        self.assertEqual(bu.validate(self.draft(draft_id=0), self.dir, NOW), [])
        errs = "\n".join(bu.validate(self.draft(cover43="missing.gif", partition=1, topic="字" * 41,
                                                collection=2, draft_id=True), self.dir, NOW))
        for pat in ("4:3 封面文件不存在", "partition 应为字符串", "topic 过长", "collection 应为字符串", "draft_id 应为正整数"):
            self.assertIn(pat, errs)
        self.assertTrue(any("4:3 封面应为 jpg" in e for e in bu.validate(self.draft(cover43="v.mp4"), self.dir, NOW)))
        self.assertTrue(any("draft_id" in e for e in bu.validate(self.draft(draft_id=-5), self.dir, NOW)))

    def test_subtitle_fields(self):
        (self.dir / "sub.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
        ok = self.draft(subtitle="sub.srt", subtitle_lan="zh", subtitle_sign=True, subtitle_keep_punct=False)
        self.assertEqual(bu.validate(ok, self.dir, NOW), [])
        errs = "\n".join(bu.validate(self.draft(subtitle="missing.srt", subtitle_lan=1, subtitle_sign="yes"), self.dir, NOW))
        self.assertIn("字幕文件不存在", errs)
        self.assertIn("subtitle_lan 应为字符串", errs)
        self.assertIn("subtitle_sign 只能是 true 或 false", errs)
        self.assertTrue(any("字幕应为" in e for e in bu.validate(self.draft(subtitle="v.mp4"), self.dir, NOW)))


class TestCommand(Base):
    def test_build(self):
        d = self.draft(cover="c.jpg", tid_v2=2096, dtime="2026-11-28 20:00", dynamic="新视频", copyright=2, source="https://s", mission_id=1234567)
        cmd = bu.build_command(d, self.dir, "/bin/biliup", Path("/sec/c.json"))
        self.assertEqual(cmd[cmd.index("--mission-id") + 1], "1234567")
        self.assertEqual(cmd[:4], ["/bin/biliup", "-u", "/sec/c.json", "upload"])
        self.assertEqual(cmd[cmd.index("--tag") + 1], "Godot,游戏开发")
        self.assertEqual(cmd[cmd.index("--tid-v2") + 1], "2096")
        self.assertEqual(cmd[cmd.index("--source") + 1], "https://s")
        self.assertEqual(cmd[cmd.index("--cover") + 1], str(self.dir / "c.jpg"))
        self.assertEqual(cmd[cmd.index("--dtime") + 1], str(int(datetime(2026, 11, 28, 20, 0).timestamp())))
        self.assertEqual(cmd[-1], str(self.dir / "v.mp4"))

    def test_minimal_has_no_optional_flags(self):
        cmd = bu.build_command(self.draft(), self.dir, "b", Path("c"))
        for flag in ("--cover", "--dtime", "--source", "--tid-v2", "--dynamic", "--mission-id"):
            self.assertNotIn(flag, cmd)
        self.assertNotIn("--mission-id", bu.build_command(self.draft(mission_id=0), self.dir, "b", Path("c")))

    def test_mission_id(self):
        self.assertEqual(bu.validate(self.draft(mission_id=1234567), self.dir, NOW), [])
        self.assertEqual(bu.validate(self.draft(mission_id=0), self.dir, NOW), [])
        self.assertTrue(any("mission_id" in e for e in bu.validate(self.draft(mission_id="1234567"), self.dir, NOW)))

    def test_mark_submitted_keeps_toml_valid(self):
        p = self.dir / "d.toml"
        p.write_text('status = "draft"\ntitle = "t"\ndesc = """\nline\n"""\n', encoding="utf-8")
        bu.mark_submitted(p, "BV1xx411c7mD", "2026-11-27 12:00")
        bu.mark_submitted(p, "BV1xx411c7mE", "2026-11-27 12:01")
        d = tomllib.loads(p.read_text(encoding="utf-8"))
        self.assertEqual((d["status"], d["bvid"], d["title"], d["desc"]), ("submitted", "BV1xx411c7mE", "t", "line\n"))

    def test_bv_regex(self):
        out = 'ResponseData { code: 0, data: Some(Object {"aid": Number(1), "bvid": String("BV1xx411c7mD")}) }'
        self.assertEqual(bu.BV_RE.findall(out), ["BV1xx411c7mD"])


class TestExample(unittest.TestCase):
    def test_example_draft_parses(self):
        d = bu.load_draft(Path(__file__).resolve().parent.parent / "examples" / "draft.toml")
        errs = bu.validate(d, Path("/"), NOW)
        # Only the example's placeholder files are missing.
        self.assertTrue(all("不存在" in e for e in errs), errs)


if __name__ == "__main__":
    unittest.main()
