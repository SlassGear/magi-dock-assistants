#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Tests for bili_subtitle (no network): uv run tools/test_bili_subtitle.py"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bili_subtitle as bs  # noqa: E402
from bili_common import BiliError  # noqa: E402


class FakeClient:
    def __init__(self, *, duration=180, existing=None, after_post=None, post_error=None, csrf="jct123"):
        self.cookies = {"SESSDATA": "s", "bili_jct": csrf} if csrf else {"SESSDATA": "s"}
        self.duration = duration
        self.existing = list(existing or [])
        self.after_post = after_post
        self.post_error = post_error
        self.posted = []
        self.lan_reads = 0

    def get_json(self, url, params=None, **kw):
        if url == bs.VIEW_URL:
            return {
                "code": 0,
                "data": {
                    "archive": {"aid": 99001, "title": "演示视频", "state": -40, "state_desc": "通过审核，等待发布"},
                    "videos": [{"cid": 88001, "duration": self.duration, "title": "P1"}],
                },
            }
        if url == bs.LAN_LIST_URL:
            self.lan_reads += 1
            lans = self.existing if self.lan_reads == 1 or self.after_post is None else self.after_post
            return {"code": 0, "data": {"lans": lans}}
        raise AssertionError(f"unexpected GET {url}")

    def post_form(self, url, form, **kw):
        assert url == bs.SAVE_URL
        self.posted.append((dict(form), kw))
        if self.post_error:
            raise self.post_error
        return {"code": 0, "message": "0", "ttl": 1}


class TestParsingAndValidation(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_parse_srt_with_bom_and_multiline(self):
        p = self.dir / "demo.srt"
        p.write_text(
            "\ufeff1\r\n00:00:00,600 --> 00:00:02,433\r\n用 v1.2.3 做测试，很稳！\r\n第二行。\r\n\r\n"
            "2\r\n00:00:03,000 --> 00:00:05,500\r\n<i>hello</i> world\r\n",
            encoding="utf-8",
        )
        cues = bs.parse_subtitle_file(p)
        self.assertEqual(len(cues), 2)
        self.assertAlmostEqual(cues[0]["from"], 0.6)
        self.assertAlmostEqual(cues[0]["to"], 2.433)
        bcc = bs.build_bcc(cues, remove_punct=True)
        self.assertEqual(bcc["body"][0]["content"], "用 v1.2.3 做测试 很稳\n第二行")
        self.assertEqual(bcc["body"][0]["from"], 0.6)
        self.assertEqual(bcc["body"][0]["to"], 2.43)
        self.assertEqual(bcc["body"][0]["location"], 2)
        self.assertEqual(bcc["body"][1]["content"], "hello world")
        bcc_keep = bs.build_bcc(cues, remove_punct=False)
        self.assertEqual(bcc_keep["body"][0]["content"], "用 v1.2.3 做测试，很稳！\n第二行。")

    def test_parse_vtt_ass_bcc(self):
        vtt = self.dir / "a.vtt"
        vtt.write_text("WEBVTT\n\nNOTE comment\n\n00:01.000 --> 00:03.250 align:middle\n第一句\n", encoding="utf-8")
        c_vtt = bs.parse_subtitle_file(vtt)
        self.assertEqual((len(c_vtt), c_vtt[0]["from"], c_vtt[0]["to"], c_vtt[0]["content"]), (1, 1.0, 3.25, "第一句"))

        ass = self.dir / "a.ass"
        ass.write_text(
            "[Events]\nDialogue: 0,0:00:01.50,0:00:04.20,Bottom,,0,0,0,,{\\an2}第一行\\N第二行\n",
            encoding="utf-8",
        )
        c_ass = bs.parse_subtitle_file(ass)
        self.assertEqual((len(c_ass), c_ass[0]["from"], c_ass[0]["to"], c_ass[0]["content"]), (1, 1.5, 4.2, "第一行\n第二行"))

        bcc_p = self.dir / "a.bcc"
        bcc_p.write_text(json.dumps({"body": [{"from": 0.5, "to": 2.0, "location": 2, "content": "你好"}]}), encoding="utf-8")
        c_bcc = bs.parse_subtitle_file(bcc_p)
        self.assertEqual((len(c_bcc), c_bcc[0]["content"]), (1, "你好"))

    def test_validate_errors_and_warnings(self):
        errs, _ = bs.validate_cues([])
        self.assertIn("为空", errs[0])

        bad = [
            {"from": 5.0, "to": 4.0, "content": "反了"},
            {"from": 3.0, "to": 6.0, "content": "倒序"},
            {"from": 6.0, "to": 190.0, "content": "超长"},
        ]
        errs, _ = bs.validate_cues(bad, duration_s=180.0)
        joined = "\n".join(errs)
        self.assertIn("起止时间无效", joined)
        self.assertIn("倒序", joined)
        self.assertIn("超出视频时长", joined)

        ok_warn = [
            {"from": 1.0, "to": 3.0, "content": "第一句，有标点。"},
            {"from": 2.5, "to": 4.0, "content": "重叠"},
        ]
        errs2, warns2 = bs.validate_cues(ok_warn, duration_s=10.0, remove_punct=True)
        self.assertEqual(errs2, [])
        wtext = "\n".join(warns2)
        self.assertIn("重叠", wtext)
        self.assertIn("自动去除", wtext)


class TestUploadAndReadback(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.srt = self.dir / "sample.srt"
        self.srt.write_text("1\n00:00:01,000 --> 00:00:03,500\n你好，Three.js！\n", encoding="utf-8")

    def test_upload_success_and_evidence_redacts_csrf(self):
        auto_only = [{
            "lan": "zh-CN", "lan_doc": "中文（自动生成）", "lan_type": 2,
            "subtitle": {"id_str": "100", "subtitle_type": 1, "mid": 0, "status": 5, "mtime": "2026-12-18 01:00:00"},
        }]
        # Scheduled videos return subtitle=None and place the manual entry inside subtitles[] with status=7.
        after = [{
            "lan": "zh", "lan_doc": "中文", "lan_type": 1,
            "subtitle": None,
            "subtitles": [{"id_str": "200", "subtitle_type": 0, "mid": 257282, "status": 7, "mtime": "2026-12-18 02:10:00"}],
        }] + auto_only
        client = FakeClient(duration=180, existing=auto_only, after_post=after)
        res = bs.upload_subtitle(
            client, "BV1JEmZzAEsc", self.srt,
            lan="zh", sign=True, submit=True, remove_punct=True,
            evidence_dir=self.dir / "ev", now=lambda: datetime(2026, 12, 18, 2, 10, 0),
        )
        self.assertEqual(len(client.posted), 1)
        form, _ = client.posted[0]
        self.assertEqual((form["aid"], form["oid"], form["lan"], form["submit"], form["sign"]),
                         ("99001", "88001", "zh", "true", "true"))
        bcc = json.loads(form["data"])
        self.assertEqual(bcc["body"][0]["content"], "你好 Three.js")
        self.assertEqual(res["readback"]["id"], "200")
        ev = json.loads(res["evidence"].read_text(encoding="utf-8"))
        self.assertNotIn("csrf", ev["request_fields"])
        self.assertNotIn("jct123", res["evidence"].read_text(encoding="utf-8"))
        self.assertIn("已提交外挂字幕", bs.format_upload_result(res))

    def test_refuses_overwrite_without_force(self):
        manual = [{
            "lan": "zh", "lan_doc": "中文", "lan_type": 1,
            "subtitle": {"id_str": "200", "subtitle_type": 0, "mid": 257282, "status": 5, "mtime": "2026-12-18 01:00:00"},
        }]
        client = FakeClient(duration=180, existing=manual, after_post=manual)
        with self.assertRaisesRegex(BiliError, "--force"):
            bs.upload_subtitle(client, "BV1JEmZzAEsc", self.srt, evidence_dir=self.dir / "ev")
        self.assertEqual(client.posted, [])

        res = bs.upload_subtitle(client, "BV1JEmZzAEsc", self.srt, force=True, sign=False, submit=False,
                                 remove_punct=False, evidence_dir=self.dir / "ev")
        form, _ = client.posted[0]
        self.assertEqual((form["sign"], form["submit"]), ("false", "false"))
        self.assertEqual(json.loads(form["data"])["body"][0]["content"], "你好，Three.js！")
        self.assertIn("已存为草稿外挂字幕", bs.format_upload_result(res))

    def test_risk_control_error_stops_cleanly(self):
        client = FakeClient(duration=180, existing=[], post_error=BiliError("api.bilibili.com 触发风控（-352），过几分钟再试"))
        with self.assertRaisesRegex(BiliError, "-352"):
            bs.upload_subtitle(client, "BV1JEmZzAEsc", self.srt, evidence_dir=self.dir / "ev")

    def test_missing_csrf_refused(self):
        client = FakeClient(duration=180, csrf="")
        with self.assertRaisesRegex(BiliError, "bili_jct"):
            bs.upload_subtitle(client, "BV1JEmZzAEsc", self.srt, evidence_dir=self.dir / "ev")


if __name__ == "__main__":
    unittest.main()
