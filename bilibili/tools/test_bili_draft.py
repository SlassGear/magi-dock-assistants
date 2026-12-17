#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Tests for bili_draft (no network, no browser): uv run tools/test_bili_draft.py"""

from __future__ import annotations

import sys
import tempfile
import tomllib
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bili_draft as bd  # noqa: E402


class FakeClient:
    def __init__(self, drafts=None):
        self.cookies = {"SESSDATA": "x", "bili_jct": "y"}
        self.drafts = drafts if drafts is not None else []
        self.calls = []

    def get_json(self, url, params=None, **kw):
        self.calls.append((url, params))
        assert url == bd.DRAFT_LIST_URL
        return {"code": 0, "data": self.drafts}


class TestHelpers(unittest.TestCase):
    def test_resolve_partition_priority_and_errors(self):
        self.assertEqual(bd.resolve_partition({"partition": "游戏", "tid": 231, "tid_v2": 2096}), "游戏")
        self.assertEqual(bd.resolve_partition({"tid": 231, "tid_v2": 2096}), "人工智能")
        self.assertEqual(bd.resolve_partition({"tid": 17, "tid_v2": 2079}), "游戏")
        self.assertEqual(bd.resolve_partition({"tid": 231}), "科技数码")
        self.assertEqual(bd.resolve_partition({"tid": 162}), "绘画")
        with self.assertRaisesRegex(bd.BiliError, "partition 不认识"):
            bd.resolve_partition({"partition": "不存在分区", "tid": 17})
        with self.assertRaisesRegex(bd.BiliError, "无法从 tid"):
            bd.resolve_partition({"tid": 99999})

    def test_statement_choice(self):
        self.assertEqual(bd.statement_choice({"copyright": 1, "ai_declaration": False}), ("内容无需标注", -1))
        self.assertEqual(bd.statement_choice({"copyright": 1, "ai_declaration": True}), ("含AI生成内容", 1))
        self.assertEqual(bd.statement_choice({"copyright": 2, "ai_declaration": False}), ("内容为转载", None))
        with self.assertRaisesRegex(bd.BiliError, "单选"):
            bd.statement_choice({"copyright": 2, "ai_declaration": True})

    def test_plan_tags_and_topic(self):
        topic, rem = bd.plan_tags_and_topic(["t1", "话题A", "t2"], "#话题A")
        self.assertEqual((topic, rem), ("话题A", ["t1", "t2"]))
        # 10 tags already containing the topic deduplicate cleanly to 9 + 1 = 10
        ten = [f"t{i}" for i in range(9)] + ["话题A"]
        self.assertEqual(bd.plan_tags_and_topic(ten, "话题A"), ("话题A", [f"t{i}" for i in range(9)]))
        with self.assertRaisesRegex(bd.BiliError, "超过 10"):
            bd.plan_tags_and_topic([f"t{i}" for i in range(10)], "新话题")

    def test_blocked_publish_urls_vs_draft_urls(self):
        self.assertTrue(bd.is_blocked_publish_url("https://member.bilibili.com/x/vu/web/add?t=1&csrf=x"))
        self.assertTrue(bd.is_blocked_publish_url("https://member.bilibili.com/x/vu/web/edit?t=1"))
        self.assertTrue(bd.is_blocked_publish_url("https://member.bilibili.com/x/vu/web/add/v3?ts=1&csrf=x"))
        self.assertTrue(bd.is_blocked_publish_url("https://member.bilibili.com/x/vu/web/edit/v2"))
        self.assertFalse(bd.is_blocked_publish_url("https://member.bilibili.com/x/vu/web/addition"))
        self.assertFalse(bd.is_blocked_publish_url("https://member.bilibili.com/x/vupre/web/draft/add"))
        self.assertFalse(bd.is_blocked_publish_url("https://member.bilibili.com/x/vupre/web/draft/update"))
        self.assertFalse(bd.is_blocked_publish_url("https://member.bilibili.com/x/vu/web/cover/up"))

    def test_risk_detection(self):
        self.assertTrue(bd.is_risk_response(412, "ok"))
        self.assertTrue(bd.is_risk_response(200, '{"code": -352}'))
        self.assertTrue(bd.is_risk_response(200, '{"v_voucher": "abc"}'))
        self.assertFalse(bd.is_risk_response(200, '{"code": 0}'))

    def test_extract_draft_id(self):
        items = [{"draft_id": 111, "title": "其他"}, {"id": 222, "title": "目标标题"}]
        self.assertEqual(bd.extract_draft_id(items, "目标标题"), 222)
        self.assertEqual(bd.extract_draft_id({"drafts": items}, "不存在", fallback=99), 99)
        self.assertEqual(bd.extract_draft_id({"draft_id": "333"}, fallback=1), 333)

    def test_mark_draft_saved_keeps_toml_valid(self):
        d = Path(tempfile.mkdtemp()) / "draft.toml"
        d.write_text('status = "draft"\ntitle = "标题"\n\ndesc = """第一行\n第二行\n"""\n', encoding="utf-8")
        bd.mark_draft_saved(d, 4244718, "2026-12-10 18:10")
        bd.mark_draft_saved(d, 4244719, "2026-12-10 18:11")
        parsed = tomllib.loads(d.read_text(encoding="utf-8"))
        self.assertEqual(
            (parsed["status"], parsed["draft_id"], parsed["draft_saved_at"], parsed["title"], parsed["desc"]),
            ("draft_saved", 4244719, "2026-12-10 18:11", "标题", "第一行\n第二行\n"),
        )


class TestSpecAndCommands(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "v.mp4").write_bytes(b"v")
        (self.dir / "c16.jpg").write_bytes(b"c16")
        (self.dir / "c43.jpg").write_bytes(b"c43")
        self.toml = self.dir / "d.toml"
        dtime_ok = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d %H:%M")
        self.toml.write_text(
            'title = "示例演示"\n'
            'files = ["v.mp4"]\n'
            'cover = "c16.jpg"\n'
            'cover43 = "c43.jpg"\n'
            'tid = 17\n'
            'tid_v2 = 2079\n'
            'partition = "游戏"\n'
            'topic = "独立游戏开发"\n'
            'collection = "工具演示"\n'
            'tags = ["游戏开发", "独立游戏开发", "像素画"]\n'
            'ai_declaration = true\n'
            f'dtime = "{dtime_ok}"\n'
            'desc = """首行简评\n展开简介\n"""\n',
            encoding="utf-8",
        )

    def test_show_and_validation_guards(self):
        out = bd.cmd_show(self.toml)
        for pat in ("模式：新建草稿", "含AI生成内容", "分区：游戏", "话题：独立游戏开发", "合集：工具演示", "定时发布"):
            self.assertIn(pat, out)
        # cover43 without cover fails
        bad = {"title": "t", "files": ["v.mp4"], "cover43": "c43.jpg", "tid": 17, "tags": ["a"], "desc": "d"}
        with self.assertRaisesRegex(bd.BiliError, "同时填写 cover"):
            bd.check_draft_spec(bad, self.dir)
        # multi-part refused cleanly
        (self.dir / "v2.mp4").write_bytes(b"v2")
        multi = {"title": "t", "files": ["v.mp4", "v2.mp4"], "tid": 17, "tags": ["a"], "desc": "d"}
        with self.assertRaisesRegex(bd.BiliError, "单 P"):
            bd.check_draft_spec(multi, self.dir)
        # no_disturbance requires collection and empty dynamic
        nd_no_col = {"title": "t", "files": ["v.mp4"], "tid": 17, "tags": ["a"], "desc": "d", "no_disturbance": True}
        with self.assertRaisesRegex(bd.BiliError, "collection"):
            bd.check_draft_spec(nd_no_col, self.dir)
        nd_with_dyn = {
            "title": "t", "files": ["v.mp4"], "tid": 17, "tags": ["a"], "desc": "d",
            "collection": "合集A", "no_disturbance": True, "dynamic": "发一条",
        }
        with self.assertRaisesRegex(bd.BiliError, "dynamic"):
            bd.check_draft_spec(nd_with_dyn, self.dir)

    def test_verify_saved_payload(self):
        spec = bd.check_draft_spec(tomllib.loads(self.toml.read_text(encoding="utf-8")), self.dir)
        good = {
            "title": "示例演示",
            "videos": [{"filename": "abc123"}],
            "creation_statement": {"id": 1},
            "human_type2": 1008,
            "cover": "//example.com/16.jpg",
            "cover43": "//example.com/43.jpg",
            "topic_id": 1092508,
            "tag": "独立游戏开发,游戏开发,像素画",
            "desc": "首行简评\n展开简介",
            "season_id": 9375013,
        }
        self.assertEqual(bd.verify_saved_payload(spec, good), [])
        bad = dict(good, cover43="//example.com/16.jpg", human_type2=1011, topic_id=0)
        issues = "\n".join(bd.verify_saved_payload(spec, bad))
        self.assertIn("独立双封面", issues)
        self.assertIn("分区 ID", issues)
        self.assertIn("话题", issues)
        # no_disturbance payload check
        spec_nd = dict(spec, no_disturbance=True)
        self.assertEqual(bd.verify_saved_payload(spec_nd, dict(good, no_disturbance=1, dynamic="")), [])
        issues_nd = "\n".join(bd.verify_saved_payload(spec_nd, dict(good, no_disturbance=0, dynamic="hello")))
        self.assertIn("no_disturbance", issues_nd)
        self.assertIn("dynamic 非空", issues_nd)
        # dtime payload check on publish
        self.assertEqual(bd.verify_saved_payload(spec, dict(good, dtime=spec["dtime_ts"]), for_publish=True), [])
        issues_dt_missing = "\n".join(bd.verify_saved_payload(spec, good, for_publish=True))
        self.assertIn("定时发布时间戳不一致", issues_dt_missing)
        issues_dt_wrong = "\n".join(bd.verify_saved_payload(spec, dict(good, dtime=spec["dtime_ts"] + 60), for_publish=True))
        self.assertIn("定时发布时间戳不一致", issues_dt_wrong)
        spec_now = dict(spec, dtime="", dtime_ts=None)
        self.assertEqual(bd.verify_saved_payload(spec_now, good, for_publish=True), [])
        issues_dt_unexpected = "\n".join(bd.verify_saved_payload(spec_now, dict(good, dtime=1797564600), for_publish=True))
        self.assertIn("未设定时发布", issues_dt_unexpected)

    def test_cmd_list(self):
        self.assertEqual(bd.cmd_list(FakeClient([])), "草稿箱为空")
        self.assertEqual(bd.cmd_list(FakeClient([{"draft_id": 55, "title": "测试"}])), "55\t测试")

    def test_cmd_save_creates_and_updates_in_place(self):
        seen = []

        def fake_runner(spec, cookies, evidence, timeout_s=240):
            seen.append((spec["draft_id"], spec["collection"], evidence))
            return {
                "url": "https://member.bilibili.com/x/vupre/web/draft/add",
                "status": 200,
                "resp": {"code": 0, "message": "OK"},
                "req": {
                    "title": spec["title"],
                    "videos": [{"filename": "f1"}],
                    "creation_statement": {"id": 1},
                    "human_type2": 1008,
                    "cover": "//ex/16.jpg",
                    "cover43": "//ex/43.jpg",
                    "topic_id": 1092508,
                    "tag": "独立游戏开发,游戏开发,像素画",
                    "desc": spec["desc"],
                    "season_id": 9375013,
                },
            }

        client = FakeClient([{"draft_id": 888, "title": "示例演示"}])
        out = bd.cmd_save(self.toml, client, evidence=self.dir / "ev", runner=fake_runner, now=lambda: datetime(2026, 12, 10, 18, 5))
        self.assertIn("draftId=888", out)
        self.assertNotIn("警告", out)
        self.assertEqual(seen[0][0], None)
        saved = tomllib.loads(self.toml.read_text(encoding="utf-8"))
        self.assertEqual((saved["status"], saved["draft_id"]), ("draft_saved", 888))

        # Second save picks up draft_id=888 unless --new
        bd.cmd_save(self.toml, FakeClient([]), evidence=self.dir / "ev", runner=fake_runner, now=lambda: datetime(2026, 12, 10, 18, 6))
        self.assertEqual(seen[1][0], 888)
        bd.cmd_save(self.toml, FakeClient([{"draft_id": 889, "title": "示例演示"}]), force_new=True, evidence=self.dir / "ev",
                    runner=fake_runner, now=lambda: datetime(2026, 12, 10, 18, 7))
        self.assertEqual(seen[2][0], None)
        self.assertEqual(tomllib.loads(self.toml.read_text(encoding="utf-8"))["draft_id"], 889)

    def test_cmd_publish_needs_saved_draft_and_records_bvid(self):
        calls = []

        def fake_runner(spec, cookies, evidence, timeout_s=240, publish=False):
            calls.append((spec["draft_id"], publish))
            return {"url": "/x/vu/web/add/v3", "status": 200, "resp": {"code": 0, "data": {"aid": 1, "bvid": "BV1xx411c7mD"}}}

        with self.assertRaisesRegex(bd.BiliError, "draft_id"):
            bd.cmd_publish(self.toml, FakeClient([]), evidence=self.dir / "ev", runner=fake_runner)
        self.assertEqual(calls, [])

        bd.mark_draft_saved(self.toml, 888, "2026-12-13 17:00")
        out = bd.cmd_publish(self.toml, FakeClient([]), evidence=self.dir / "ev", runner=fake_runner,
                             now=lambda: datetime(2026, 12, 13, 17, 5))
        self.assertEqual(calls, [(888, True)])
        self.assertIn("https://www.bilibili.com/video/BV1xx411c7mD", out)
        done = tomllib.loads(self.toml.read_text(encoding="utf-8"))
        self.assertEqual((done["status"], done["bvid"]), ("submitted", "BV1xx411c7mD"))
        # a submitted draft is refused by validation: no second publish
        with self.assertRaises(bd.BiliError):
            bd.cmd_publish(self.toml, FakeClient([]), evidence=self.dir / "ev", runner=fake_runner)

    def test_cmd_publish_reports_refused_request(self):
        bd.mark_draft_saved(self.toml, 888, "2026-12-13 17:00")

        def failing(spec, cookies, evidence, timeout_s=240, publish=False):
            return {"status": 200, "resp": {"code": 21070, "message": "标题重复"}}

        with self.assertRaisesRegex(bd.BiliError, "投稿失败"):
            bd.cmd_publish(self.toml, FakeClient([]), evidence=self.dir / "ev", runner=failing)
        self.assertNotIn("submitted", self.toml.read_text(encoding="utf-8"))

    def test_subtitle_show_and_publish_integration(self):
        sub = self.dir / "ep.srt"
        sub.write_text("1\n00:00:01,000 --> 00:00:03,000\n测试字幕\n", encoding="utf-8")
        self.toml.write_text(
            self.toml.read_text(encoding="utf-8") + 'subtitle = "ep.srt"\nsubtitle_lan = "zh"\n',
            encoding="utf-8",
        )
        out_show = bd.cmd_show(self.toml)
        self.assertIn("外挂字幕：", out_show)
        self.assertIn("1 条，语言 zh，署名 是，去标点 是", out_show)

        bd.mark_draft_saved(self.toml, 888, "2026-12-18 02:10")
        sub_calls = []

        def ok_runner(spec, cookies, evidence, timeout_s=240, publish=False):
            return {"url": "/x/vu/web/add/v3", "status": 200, "resp": {"code": 0, "data": {"aid": 1, "bvid": "BV1xx411c7mD"}}}

        def ok_sub(client, bvid, path, **kw):
            sub_calls.append((bvid, path.name, kw))
            return {
                "bvid": bvid, "part": 1, "lan": kw["lan"], "sign": kw["sign"], "submit": True,
                "cue_count": 1, "warnings": [], "evidence": self.dir / "ev.json",
                "readback": {"id": "777", "lan": "zh", "lan_doc": "中文", "status": 5, "status_desc": "已发布", "mtime": "2026-12-18"},
            }

        out_pub = bd.cmd_publish(self.toml, FakeClient([]), evidence=self.dir / "ev", runner=ok_runner,
                                 subtitle_uploader=ok_sub, now=lambda: datetime(2026, 12, 18, 2, 15))
        self.assertEqual(sub_calls, [("BV1xx411c7mD", "ep.srt", {"lan": "zh", "sign": True, "remove_punct": True})])
        self.assertIn("已提交外挂字幕：BV1xx411c7mD", out_pub)

        # Subtitle failure must not undo video submission
        toml2 = self.dir / "d2.toml"
        toml2.write_text(self.toml.read_text(encoding="utf-8").replace('status = "submitted"\n', ""), encoding="utf-8")
        bd.mark_draft_saved(toml2, 889, "2026-12-18 02:16")

        def fail_sub(client, bvid, path, **kw):
            raise bd.BiliError("转码尚未就绪")

        out_fail = bd.cmd_publish(toml2, FakeClient([]), evidence=self.dir / "ev2", runner=ok_runner,
                                  subtitle_uploader=fail_sub, now=lambda: datetime(2026, 12, 18, 2, 17))
        self.assertIn("已投稿：", out_fail)
        self.assertIn("外挂字幕自动上传失败", out_fail)
        self.assertIn("bili_subtitle.py upload BV1xx411c7mD", out_fail)
        self.assertEqual(tomllib.loads(toml2.read_text(encoding="utf-8"))["status"], "submitted")


if __name__ == "__main__":
    unittest.main()
