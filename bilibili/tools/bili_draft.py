#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright"]
# ///
"""Save or update an upload draft in Bilibili creator centre (存草稿 ONLY).

  uv run tools/bili_draft.py list                          list drafts in the creator centre
  uv run tools/bili_draft.py show drafts/X.toml [--new]    preview fields without opening a browser
  uv run tools/bili_draft.py save drafts/X.toml [--new] [--evidence DIR] [--timeout SEC]
  uv run tools/bili_draft.py publish drafts/X.toml [--evidence DIR]   publish a saved draft (after approval)

Reads the same TOML draft format as bili_upload.py (examples/draft.toml), plus
optional draft fields: cover43 (4:3 cover), partition (web first-level area),
topic (activity topic), collection (加入合集), and draft_id (updated in place
unless --new is given). save never clicks 立即投稿 and aborts /x/vu/web/{add,edit}
at the network layer as a hard guard.

publish is the one exception, run only after the user approved publishing: it
opens the saved draft (draft_id), fills every field again the same way, clicks
立即投稿, and holds the /x/vu/web/add request until its body passes the same
check as a saved draft (title, statement, partition, covers, topic, tags,
description); any mismatch aborts it and nothing is published. /x/vu/web/edit
stays blocked. The BV number goes back into the TOML (status = "submitted").
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bili_subtitle  # noqa: E402
import bili_upload  # noqa: E402
from bili_common import RAW, UA, BiliError, Client, cookie_path, load_config, read_cookies  # noqa: E402

UPLOAD_URL = "https://member.bilibili.com/platform/upload/video/frame"
DRAFT_EDIT_URL = "https://member.bilibili.com/platform/upload/video/frame?type=draft&draftId={draft_id}"
DRAFT_LIST_URL = "https://member.bilibili.com/x/vupre/web/draft/list"
REFERER = "https://member.bilibili.com/"
DRAFT_EVIDENCE_DIR = RAW / "drafts"

WEB_PARTITIONS = (
    "影视", "娱乐", "音乐", "舞蹈", "动画", "绘画", "鬼畜", "游戏", "资讯", "知识",
    "人工智能", "科技数码", "汽车", "时尚美妆", "家装房产", "户外潮流", "健身",
    "体育运动", "手工", "美食", "小剧场", "旅游出行", "三农", "动物", "亲子",
    "健康", "情感", "vlog", "生活兴趣", "生活经验",
)
HUMAN_TYPE2_BY_NAME = {
    "游戏": 1008,
    "知识": 1010,
    "人工智能": 1011,
    "科技数码": 1012,
    "绘画": 1006,
}
TID_V2_TO_NAME = {
    1008: "游戏", 2064: "游戏", 2066: "游戏", 2075: "游戏", 2077: "游戏", 2078: "游戏", 2079: "游戏",
    1010: "知识", 2091: "知识", 2093: "知识", 2094: "知识", 2095: "知识",
    1011: "人工智能", 2096: "人工智能", 2097: "人工智能", 2098: "人工智能",
    1012: "科技数码", 2099: "科技数码", 2105: "科技数码",
    1006: "绘画", 2057: "绘画",
}
TID_TO_NAME = {
    17: "游戏", 65: "游戏", 171: "游戏", 172: "游戏",
    122: "知识", 201: "知识", 208: "知识", 209: "知识", 229: "知识",
    230: "科技数码", 231: "科技数码", 233: "科技数码",
    162: "绘画",
}


def resolve_partition(d: dict) -> str:
    """Resolve the web first-level partition name from partition, tid_v2 or tid."""
    explicit = str(d.get("partition") or "").strip()
    if explicit:
        if explicit not in WEB_PARTITIONS:
            raise BiliError(f"partition 不认识：{explicit}（可选：{', '.join(WEB_PARTITIONS)}）")
        return explicit
    tid_v2 = d.get("tid_v2")
    if isinstance(tid_v2, int) and tid_v2 in TID_V2_TO_NAME:
        return TID_V2_TO_NAME[tid_v2]
    tid = d.get("tid")
    if isinstance(tid, int) and tid in TID_TO_NAME:
        return TID_TO_NAME[tid]
    raise BiliError("无法从 tid / tid_v2 推出网页一级分区，请在草稿里填写 partition = \"…\"")


def statement_choice(d: dict) -> tuple[str, int | None]:
    """Return (option text, expected creation_statement.id) for the creator centre dropdown."""
    cr = d.get("copyright", 1)
    ai = bool(d.get("ai_declaration", False))
    if cr == 2 and ai:
        raise BiliError("创作中心「创作声明」为单选，不能同时勾选转载和含AI生成内容")
    if cr == 2:
        return ("内容为转载", None)
    if ai:
        return ("含AI生成内容", 1)
    return ("内容无需标注", -1)


def plan_tags_and_topic(tags: list[str], topic: str) -> tuple[str, list[str]]:
    """Strip topic leading # and deduplicate tags against topic within Bilibili's 10-tag cap."""
    clean_topic = str(topic or "").lstrip("#").strip()
    clean_tags = [str(t).strip() for t in tags if str(t).strip()]
    if not clean_topic:
        return ("", clean_tags)
    rem = [t for t in clean_tags if t.lower() != clean_topic.lower()]
    if len(rem) + 1 > bili_upload.TAGS_MAX:
        raise BiliError(f"话题「{clean_topic}」占 1 个标签位，加上其余 {len(rem)} 个标签会超过 {bili_upload.TAGS_MAX} 个上限")
    return (clean_topic, rem)


def is_blocked_publish_url(url: str) -> bool:
    """True for direct-publish/edit APIs that save-to-draft must always abort."""
    # Prefix match: the web form posts to versioned paths such as /x/vu/web/add/v3.
    path = url.split("?", 1)[0].rstrip("/")
    return any(path.endswith(p) or f"{p}/" in path for p in ("/x/vu/web/add", "/x/vu/web/edit"))


def is_risk_response(status: int, body_text: str) -> bool:
    """Detect Bilibili HTTP 412 / -352 / -412 / v_voucher risk control."""
    return status == 412 or any(k in body_text for k in ("-352", "-412", "v_voucher"))


def check_draft_spec(d: dict, base: Path, *, force_new: bool = False, now: float | None = None) -> dict:
    """Validate draft TOML and build a normalized spec for preview or Playwright save."""
    errs = bili_upload.validate(d, base, now=now)
    if errs:
        raise BiliError("草稿有问题，先修正：" + "；".join(errs))
    files = [bili_upload.resolve(f, base) for f in (d.get("files") or [])]
    if len(files) != 1:
        raise BiliError(f"bili_draft.py 目前只支持单 P 视频（当前 {len(files)} 个文件）；多 P 请用 bili_upload.py submit")
    cover = bili_upload.resolve(d["cover"], base) if d.get("cover") else None
    cover43 = bili_upload.resolve(d["cover43"], base) if d.get("cover43") else None
    if cover43 and not cover:
        raise BiliError("填写了 cover43（4:3 封面）时必须同时填写 cover（16:9 封面）")
    partition = resolve_partition(d)
    stmt_text, stmt_id = statement_choice(d)
    topic, extra_tags = plan_tags_and_topic(list(d.get("tags") or []), str(d.get("topic") or ""))
    collection = str(d.get("collection") or "").strip()
    raw_nd = d.get("no_disturbance", False)
    if not isinstance(raw_nd, bool):
        raise BiliError("no_disturbance 只能是 true 或 false")
    if raw_nd and not collection:
        raise BiliError("no_disturbance = true（此稿件不生成更新推送）需同时填写 collection（加入合集）")
    if raw_nd and str(d.get("dynamic") or "").strip():
        raise BiliError("no_disturbance = true 时不能同时填写 dynamic（空间动态文案）")
    raw_id = d.get("draft_id")
    draft_id = None if force_new or raw_id in (None, 0) else int(raw_id)
    raw_dtime = str(d.get("dtime") or "").strip()
    dtime_ts = int(bili_upload.parse_dtime(raw_dtime)) if raw_dtime else None
    subtitle = bili_upload.resolve(d["subtitle"], base) if str(d.get("subtitle") or "").strip() else None
    subtitle_lan = str(d.get("subtitle_lan") or "zh").strip() or "zh"
    subtitle_sign = bool(d.get("subtitle_sign", True))
    subtitle_keep_punct = bool(d.get("subtitle_keep_punct", False))
    subtitle_cues = 0
    if subtitle is not None:
        cues = bili_subtitle.parse_subtitle_file(subtitle)
        sub_errs, _ = bili_subtitle.validate_cues(cues, remove_punct=not subtitle_keep_punct)
        if sub_errs:
            raise BiliError("外挂字幕校验不通过：" + "；".join(sub_errs))
        subtitle_cues = len(cues)
    notes = []
    if d.get("mission_id"):
        notes.append("活动 mission_id 未自动选择，建议通过 topic 挂载话题")
    if str(d.get("dynamic") or "").strip():
        notes.append("空间动态文案（dynamic）不在草稿页自动填写")
    if d.get("copyright", 1) == 2 and str(d.get("source") or "").strip():
        notes.append("转载来源链接（source）请于创作中心草稿页核对")
    all_tags = ([topic] if topic else []) + extra_tags
    return {
        "title": str(d["title"]).strip(),
        "video": files[0],
        "cover": cover,
        "cover43": cover43,
        "copyright": int(d.get("copyright", 1)),
        "source": str(d.get("source") or "").strip(),
        "ai_declaration": bool(d.get("ai_declaration", False)),
        "statement_text": stmt_text,
        "statement_id": stmt_id,
        "partition": partition,
        "human_type2": HUMAN_TYPE2_BY_NAME.get(partition),
        "topic": topic,
        "extra_tags": extra_tags,
        "all_tags": all_tags,
        "collection": collection,
        "no_disturbance": raw_nd,
        "dtime": raw_dtime,
        "dtime_ts": dtime_ts,
        "subtitle": subtitle,
        "subtitle_lan": subtitle_lan,
        "subtitle_sign": subtitle_sign,
        "subtitle_keep_punct": subtitle_keep_punct,
        "subtitle_cues": subtitle_cues,
        "desc": str(d.get("desc", "")).strip("\n"),
        "draft_id": draft_id,
        "notes": notes,
    }


def verify_saved_payload(spec: dict, payload: dict, *, for_publish: bool = False) -> list[str]:
    """Compare captured POST /x/vupre/web/draft/{add,update} JSON against spec."""
    if not isinstance(payload, dict) or not payload:
        return ["未截获到有效的草稿提交请求体"]
    issues = []
    if str(payload.get("title") or "").strip() != spec["title"]:
        issues.append(f"标题不一致：{payload.get('title')!r}")
    videos = payload.get("videos") or []
    if len(videos) != 1 or not str(videos[0].get("filename") or "").strip():
        issues.append("视频分段或 filename 缺失")
    if spec["statement_id"] is not None:
        got_stmt = (payload.get("creation_statement") or {}).get("id")
        if got_stmt != spec["statement_id"]:
            issues.append(f"创作声明 ID 不一致（实为 {got_stmt}，应为 {spec['statement_id']}）")
    if spec["human_type2"] is not None:
        got_h2 = payload.get("human_type2")
        if got_h2 != spec["human_type2"]:
            issues.append(f"分区 ID 不一致（实为 {got_h2}，应为 {spec['human_type2']} / {spec['partition']}）")
    if spec["cover"] and not str(payload.get("cover") or "").strip():
        issues.append("16:9 封面（cover）为空")
    if spec["cover43"]:
        c16, c43 = str(payload.get("cover") or "").strip(), str(payload.get("cover43") or "").strip()
        if not c43:
            issues.append("4:3 封面（cover43）为空")
        elif c16 and c43 == c16:
            issues.append("16:9 与 4:3 封面地址相同，未实现独立双封面")
    if spec["topic"] and int(payload.get("topic_id") or 0) <= 0:
        issues.append(f"话题「{spec['topic']}」未生效（topic_id={payload.get('topic_id')}）")
    raw_tag = payload.get("tag") or ""
    saved_tags = {t.strip().lower() for t in (raw_tag if isinstance(raw_tag, list) else str(raw_tag).split(",")) if t.strip()}
    missing = [t for t in spec["all_tags"] if t.lower() not in saved_tags]
    if missing:
        issues.append("缺少标签：" + ", ".join(missing))
    if spec["desc"] and not str(payload.get("desc") or "").strip():
        issues.append("简介（desc）为空")
    if spec.get("no_disturbance"):
        got_nd = payload.get("no_disturbance")
        if got_nd != 1:
            issues.append(f"未关闭更新推送/动态（no_disturbance 实为 {got_nd!r}，应为 1）")
        if str(payload.get("dynamic") or "").strip():
            issues.append("已开启不生成更新推送但 dynamic 非空")
    if for_publish:
        want_dt = spec.get("dtime_ts")
        got_dt = payload.get("dtime")
        if want_dt:
            if got_dt != want_dt:
                issues.append(f"定时发布时间戳不一致（实为 {got_dt!r}，应为 {want_dt} / {spec.get('dtime')}）")
        elif got_dt:
            issues.append(f"草稿未设定时发布，但请求包含 dtime={got_dt!r}")
    return issues


def _draft_items(data) -> list[dict]:
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("drafts", "list", "items"):
            if isinstance(data.get(key), list):
                return [x for x in data[key] if isinstance(x, dict)]
        if any(k in data for k in ("draft_id", "id", "draftId")):
            return [data]
    return []


def extract_draft_id(data, title: str = "", fallback: int | None = None) -> int | None:
    """Find draft_id matching title (or first entry if title empty) in draft/list data."""
    items = _draft_items(data)
    target = title.strip()
    candidates = [it for it in items if not target or str(it.get("title") or "").strip() == target] or (items if not target else [])
    for it in candidates:
        for k in ("draft_id", "id", "draftId"):
            val = it.get(k)
            if isinstance(val, int) and val > 0 and not isinstance(val, bool):
                return val
            if isinstance(val, str) and val.isdigit() and int(val) > 0:
                return int(val)
    return fallback


def mark_draft_saved(path: Path, draft_id: int | None, when: str) -> None:
    """Record status, draft_id and draft_saved_at at the top of the draft TOML."""
    text = path.read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if not re.match(r"\s*(status|draft_id|draft_saved_at)\s*=", ln)]
    head = ['status = "draft_saved"']
    if draft_id is not None:
        head.append(f"draft_id = {draft_id}")
    head.append(f'draft_saved_at = "{when}"')
    path.write_text("\n".join(head + lines) + "\n", encoding="utf-8")


def fetch_drafts(client: Client, pn: int = 1, ps: int = 20) -> list[dict]:
    """Fetch drafts currently stored in the creator centre."""
    d = client.get_json(DRAFT_LIST_URL, {"pn": pn, "ps": ps}, referer=REFERER)
    return _draft_items(d.get("data"))


def _save_evidence(page, path: Path, *, full_page: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(path), full_page=full_page)


def _select_statement(page, stmt_text: str) -> None:
    wrap = page.locator(".creation-statement-container")
    wrap.scroll_into_view_if_needed()
    inp = wrap.locator('input[placeholder*="创作声明"]').first
    inp.click(force=True)
    page.wait_for_timeout(600)
    opt = page.get_by_text(stmt_text, exact=True).locator("visible=true")
    if opt.count() == 0:
        raise BiliError(f"创作声明下拉框里找不到「{stmt_text}」")
    opt.first.click()
    page.wait_for_timeout(500)
    page.get_by_text("基本设置", exact=True).first.click(force=True)
    page.wait_for_timeout(300)


def _select_partition(page, partition: str) -> None:
    box = page.locator(".video-human-type")
    box.scroll_into_view_if_needed()
    box.locator(".select-controller").first.click(force=True)
    page.wait_for_timeout(700)
    items = box.locator(".drop-list-v2-item")
    clicked = False
    for i in range(items.count()):
        item = items.nth(i)
        if item.locator(".item-cont-main").inner_text().strip() == partition:
            item.scroll_into_view_if_needed()
            page.wait_for_timeout(200)
            item.click()
            clicked = True
            break
    if not clicked:
        raise BiliError(f"分区下拉框里找不到「{partition}」")
    page.wait_for_timeout(700)
    got = box.locator(".select-item-cont").inner_text().strip()
    if got != partition:
        raise BiliError(f"分区未切换到「{partition}」（当前为「{got}」）")


def _clear_and_set_tags_topic(page, topic: str, extra_tags: list[str]) -> None:
    tag_inp = page.locator('input[placeholder="按回车键Enter创建标签"]').first
    tag_inp.scroll_into_view_if_needed()
    for _ in range(15):
        close_btns = page.locator(
            ".label-item-v2-container .close, .label-item-v2-container .bcc-icon-ic_close, "
            ".label-item-v2-close, [class*=label-item] i"
        ).locator("visible=true")
        if close_btns.count() == 0:
            break
        close_btns.first.click(force=True)
        page.wait_for_timeout(150)

    if topic:
        more = page.get_by_text("搜索更多话题", exact=False).locator("visible=true").first
        more.scroll_into_view_if_needed()
        more.click()
        page.wait_for_timeout(900)
        search_in = page.locator('input.bcc-search-input[placeholder="请输入"]').locator("visible=true").last
        search_in.fill(topic)
        search_in.press("Enter")
        page.wait_for_timeout(1600)
        matches = page.get_by_text(topic, exact=True).locator("visible=true")
        if matches.count() > 0:
            matches.last.click()
        else:
            hash_matches = page.get_by_text(f"# {topic}", exact=False).locator("visible=true")
            if hash_matches.count() == 0:
                raise BiliError(f"话题搜索结果里找不到「{topic}」")
            hash_matches.last.click()
        page.wait_for_timeout(400)
        page.get_by_text("确定", exact=True).locator("visible=true").last.click()
        page.wait_for_timeout(700)

    # The page checks each new tag before showing it; typing on too soon drops tags (two went missing on
    # 2026-12-13), so wait for each chip and retry once. A tag bilibili refuses stays missing and the
    # payload check after saving reports it.
    for tag in extra_tags:
        chip = page.locator(".label-item-v2-container, [class*=label-item]").filter(has_text=tag).locator("visible=true")
        for _attempt in range(2):
            tag_inp.fill(tag)
            tag_inp.press("Enter")
            for _ in range(12):
                page.wait_for_timeout(250)
                if chip.count() > 0:
                    break
            if chip.count() > 0:
                break


def _fill_description(page, desc: str) -> None:
    editor = page.locator(".ql-editor").first
    editor.scroll_into_view_if_needed()
    editor.click()
    page.keyboard.press("Control+a")
    page.keyboard.press("Backspace")
    lines = desc.split("\n")
    for idx, line in enumerate(lines):
        if line:
            page.keyboard.insert_text(line)
        if idx < len(lines) - 1:
            page.keyboard.press("Enter")
    page.wait_for_timeout(300)


def _select_collection(page, collection: str, *, no_disturbance: bool = False) -> None:
    if any(collection in t for t in page.locator(".video-season .season-enter-text").all_inner_texts()):
        if no_disturbance:
            _enable_no_disturbance(page)
        return
    clr = page.locator(".video-season").get_by_text("清除", exact=True).locator("visible=true")
    if clr.count() > 0:
        clr.first.click(force=True)
        page.wait_for_timeout(400)
    trigger = page.locator(".video-season .season-enter").locator("visible=true").first
    trigger.scroll_into_view_if_needed()
    trigger.click(force=True)
    page.wait_for_timeout(700)
    opts = page.locator(".video-season p.season-item-title, .season-select p.season-item-title")
    available = [opts.nth(i).inner_text().strip() for i in range(opts.count())]
    for i, name in enumerate(available):
        if name == collection:
            opts.nth(i).scroll_into_view_if_needed()
            page.wait_for_timeout(200)
            opts.nth(i).click()
            page.wait_for_timeout(600)
            # the page can render more than one season-enter-text (one still reads 请选择合集)
            if not any(collection in t for t in page.locator(".video-season .season-enter-text").all_inner_texts()):
                raise BiliError(f"合集未选中「{collection}」")
            if no_disturbance:
                _enable_no_disturbance(page)
            return
    raise BiliError(f"创作中心合集里找不到「{collection}」（已有：{', '.join(available) or '无'}）")


def _enable_no_disturbance(page) -> None:
    label = page.locator(".video-season-checkbox-item label").filter(has_text="此稿件不生成更新推送").first
    if label.count() == 0:
        raise BiliError("找不到「此稿件不生成更新推送」复选框")
    label.scroll_into_view_if_needed()
    inp = label.locator('input[type="checkbox"]').first
    if inp.is_disabled():
        raise BiliError("「此稿件不生成更新推送」处于禁用状态，无法关闭更新推送")
    if not inp.is_checked():
        label.click()
        page.wait_for_timeout(500)
    if not inp.is_checked():
        raise BiliError("点击「此稿件不生成更新推送」后未生效")


def _set_dtime(page, dtime_str: str) -> None:
    dt = datetime.strptime(dtime_str.strip(), "%Y-%m-%d %H:%M")
    target_ym = f"{dt.year}年{dt.month}月"
    target_date = dt.strftime("%Y-%m-%d")
    target_day = str(dt.day)
    target_hour = f"{dt.hour:02d}"
    target_min = f"{dt.minute:02d}"
    target_time = dt.strftime("%H:%M")

    sw = page.locator(".time-container .switch-container").first
    sw.scroll_into_view_if_needed()
    if "switch-container-active" not in (sw.get_attribute("class") or ""):
        sw.click()
        page.wait_for_timeout(600)
    if "switch-container-active" not in (sw.get_attribute("class") or ""):
        raise BiliError("点击「定时发布」开关后未启用")

    tz_inp = page.locator(".date-picker-timezone-wrp input.bcc-select-input-inner").first
    tz_val = tz_inp.input_value() if tz_inp.count() > 0 else ""
    if "UTC+08:00" not in tz_val:
        raise BiliError(f"定时发布时区不是 UTC+08:00（当前为 {tz_val!r}），已中止以防误定时")

    page.locator(".date-picker-date").first.click()
    page.wait_for_timeout(400)
    for _ in range(2):
        nav_title = page.locator(".date-picker-container .date-picker-nav-title").first.inner_text().strip()
        if nav_title == target_ym:
            break
        page.locator(".date-picker-container .next-btn-day").first.click()
        page.wait_for_timeout(300)
    nav_title = page.locator(".date-picker-container .date-picker-nav-title").first.inner_text().strip()
    if nav_title != target_ym:
        raise BiliError(f"定时发布日历未切到「{target_ym}」（当前为「{nav_title}」）")

    day_items = page.locator(".date-picker-container .date-wrp .date-picker-body-item:not(.date-item-disabled)")
    picked_day = False
    for i in range(day_items.count()):
        if day_items.nth(i).inner_text().strip() == target_day:
            day_items.nth(i).click()
            picked_day = True
            break
    if not picked_day:
        raise BiliError(f"定时发布日历里找不到可选日期「{target_date}」")
    page.wait_for_timeout(400)

    page.locator(".date-picker-timer").first.click()
    page.wait_for_timeout(400)
    cols = page.locator(".time-picker-container .time-picker-panel-select-wrp")
    for idx, val, label in ((0, target_hour, "小时"), (1, target_min, "分钟")):
        items = cols.nth(idx).locator(".time-picker-panel-select-item:not(.time-select-disabled)")
        picked = False
        for i in range(items.count()):
            if items.nth(i).inner_text().strip() == val:
                items.nth(i).scroll_into_view_if_needed()
                items.nth(i).click()
                picked = True
                page.wait_for_timeout(250)
                break
        if not picked:
            raise BiliError(f"定时发布时间选择器里找不到可选{label}「{val}」（目标 {dtime_str}）")

    page.locator(".time-container h3").first.click(force=True)
    page.wait_for_timeout(400)
    got_date = page.locator(".date-picker-date .date-show").first.inner_text().strip()
    got_time = page.locator(".date-picker-timer .date-show").first.inner_text().strip()
    if got_date != target_date or got_time != target_time:
        raise BiliError(f"定时发布界面显示不符（实为 {got_date} {got_time}，应为 {target_date} {target_time}）")


def _wait_upload_complete(page, timeout_s: int) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if page.get_by_text("上传完成", exact=False).locator("visible=true").count() > 0:
            return
        page.wait_for_timeout(3000)
    raise BiliError(f"等待视频上传完成超时（{timeout_s} 秒）")


def _upload_covers(page, cover: Path, cover43: Path | None, cover_uploads: list[dict], evidence: Path) -> None:
    trigger = page.locator(".cover .cover-slot, .cover .cover-img, .cover [class*=cover-module]").locator("visible=true").first
    if trigger.count() == 0:
        trigger = page.locator(".cover").locator("visible=true").first
    trigger.scroll_into_view_if_needed()
    trigger.click(force=True)
    page.locator(".cover-editor-panel-canvas").wait_for(timeout=15000)

    if cover43 is not None:
        sync_box = page.locator(".sync-checkbox input").first
        if sync_box.is_checked():
            page.locator(".sync-checkbox").first.click()
            page.wait_for_timeout(300)

    up_inp = page.locator('.cover-editor-panel-select input[type="file"]').first

    def upload_for(label: str, img_path: Path) -> None:
        page.locator(".cover-editor-panel-canvas").get_by_text(label, exact=True).click()
        page.wait_for_timeout(400)
        before = len(cover_uploads)
        up_inp.set_input_files(str(img_path))
        for _ in range(40):
            if len(cover_uploads) > before:
                break
            page.wait_for_timeout(500)
        page.wait_for_timeout(800)

    upload_for("个人空间封面（16:9）", cover)
    if cover43 is not None:
        upload_for("首页推荐封面（4:3）", cover43)

    _save_evidence(page, evidence / "cover-modal.png")
    page.locator(".cover-editor-button").get_by_text("完成", exact=True).click()
    page.locator(".cover-editor-panel-canvas").wait_for(state="hidden", timeout=15000)
    page.wait_for_timeout(1000)


def save_via_browser(spec: dict, cookies: dict[str, str], evidence: Path, timeout_s: int = 240,
                     publish: bool = False, keep_covers: bool = False) -> dict:
    """Open creator centre in headless Chrome, fill fields, click 存草稿 (or 立即投稿 when publish)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise BiliError("缺少 playwright：用 `uv run tools/bili_draft.py` 运行（会自动安装）") from None

    draft_posts: list[dict] = []
    cover_uploads: list[dict] = []
    risk_hits: list[str] = []

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True, channel="chrome")
        except Exception:
            browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1500, "height": 2200}, locale="zh-CN", user_agent=UA)
            ctx.add_cookies([{"name": k, "value": v, "domain": ".bilibili.com", "path": "/"} for k, v in cookies.items()])
            page = ctx.new_page()
            page.set_default_timeout(15000)

            publish_posts: list[dict] = []
            publish_issues: list[str] = []

            def guard(route):
                url = route.request.url
                path = url.split("?", 1)[0].rstrip("/")
                is_add = path.endswith("/x/vu/web/add") or "/x/vu/web/add/" in path
                if publish and is_add and route.request.method == "POST":
                    try:
                        body = json.loads(route.request.post_data or "{}")
                    except ValueError:
                        body = {}
                    issues = verify_saved_payload(spec, body, for_publish=True)
                    if issues:
                        publish_issues.extend(issues)
                        route.abort()
                        return
                    publish_posts.append({"url": path, "req": body})
                    route.continue_()
                    return
                if is_blocked_publish_url(url):
                    route.abort()
                    return
                route.continue_()

            page.route("**/x/vu/web/**", guard)

            def on_response(resp):
                if resp.request.method != "POST":
                    return
                url = resp.url.split("?", 1)[0]
                if publish and ("/x/vu/web/add" in url):
                    try:
                        body = resp.json()
                    except Exception:
                        body = {"raw": resp.text()[:300]}
                    if is_risk_response(resp.status, json.dumps(body, ensure_ascii=False)):
                        risk_hits.append(f"{url} HTTP {resp.status}: {json.dumps(body, ensure_ascii=False)[:160]}")
                    if publish_posts:
                        publish_posts[-1].update(status=resp.status, resp=body)
                    return
                if "cover/up" in url or "/x/vupre/web/draft/" in url:
                    try:
                        body = resp.json()
                    except Exception:
                        body = {"raw": resp.text()[:300]}
                    txt = json.dumps(body, ensure_ascii=False)
                    if is_risk_response(resp.status, txt):
                        risk_hits.append(f"{url} HTTP {resp.status}: {txt[:160]}")
                    if "cover/up" in url:
                        cover_uploads.append({"url": url, "status": resp.status, "resp": body})
                    else:
                        req_json = {}
                        if resp.request.post_data:
                            try:
                                req_json = json.loads(resp.request.post_data)
                            except Exception:
                                req_json = {}
                        draft_posts.append({"url": url, "status": resp.status, "resp": body, "req": req_json})

            page.on("response", on_response)

            if spec["draft_id"]:
                page.goto(DRAFT_EDIT_URL.format(draft_id=spec["draft_id"]), wait_until="domcontentloaded", timeout=60000)
            else:
                page.goto(UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
                page.locator(".upload-area").first.wait_for(timeout=30000)
                page.wait_for_timeout(1500)
                for txt in ("不用了", "放弃", "放弃草稿"):
                    btn = page.get_by_text(txt, exact=True).locator("visible=true")
                    if btn.count() > 0:
                        btn.first.click()
                        page.wait_for_timeout(600)
                with page.expect_file_chooser(timeout=10000) as fc_info:
                    page.locator(".upload-area").first.click()
                fc_info.value.set_files(str(spec["video"]))

            page.locator('input[placeholder="请输入稿件标题"]').wait_for(timeout=30000)
            page.wait_for_timeout(1500)

            title_inp = page.locator('input[placeholder="请输入稿件标题"]').first
            title_inp.click()
            title_inp.fill(spec["title"])
            page.wait_for_timeout(800)  # let auto-partition prediction settle before picking partition

            _select_statement(page, spec["statement_text"])
            _select_partition(page, spec["partition"])
            _clear_and_set_tags_topic(page, spec["topic"], spec["extra_tags"])
            _fill_description(page, spec["desc"])
            if spec["collection"]:
                _select_collection(page, spec["collection"], no_disturbance=spec.get("no_disturbance", False))
            if publish and spec.get("dtime_ts"):
                _set_dtime(page, spec["dtime"])

            _wait_upload_complete(page, timeout_s)
            page.wait_for_timeout(1000)
            if spec["cover"] is not None and not (keep_covers and spec["draft_id"]):
                _upload_covers(page, spec["cover"], spec["cover43"], cover_uploads, evidence)

            page.evaluate('document.querySelectorAll("[class*=guide] [class*=close], [class*=tip-close]").forEach(e => e.click?.())')
            page.wait_for_timeout(400)
            _save_evidence(page, evidence / "before-draft.png", full_page=True)

            if publish:
                pub_btn = page.get_by_text("立即投稿", exact=True).locator("visible=true").first
                pub_btn.scroll_into_view_if_needed()
                pub_btn.click()
                for _ in range(60):
                    if publish_issues or risk_hits or any("resp" in x for x in publish_posts):
                        break
                    if (page.locator('[class*=geetest], .bili-mini-mask').locator("visible=true").count() > 0
                            or page.get_by_text("请完成安全验证").locator("visible=true").count() > 0):
                        raise BiliError("遇到验证码/风控拦截，已停止操作")
                    page.wait_for_timeout(500)
                page.wait_for_timeout(4000)
                _save_evidence(page, evidence / "after-publish.png", full_page=True)
                if publish_issues:
                    raise BiliError("投稿请求和草稿对不上，已拦下，未发布：" + "；".join(publish_issues))
                if risk_hits:
                    raise BiliError("遇到 B 站风控（已停止，未重试）：" + risk_hits[0])
                if not publish_posts:
                    raise BiliError("点了立即投稿但没有发出投稿请求（可能有弹窗），未发布；看 after-publish.png，可在创作中心手动点发布")
                if publish_posts:
                    (evidence / "publish-req.json").write_text(
                        json.dumps(publish_posts[-1], ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                return publish_posts[-1]

            draft_btn = page.get_by_text("存草稿", exact=True).locator("visible=true").first
            draft_btn.scroll_into_view_if_needed()
            before_posts = len(draft_posts)
            draft_btn.click()

            for _ in range(40):
                if len(draft_posts) > before_posts or risk_hits:
                    break
                # CSS and text= engines cannot share one comma list in Playwright selectors
                if (page.locator('[class*=geetest], .bili-mini-mask').locator("visible=true").count() > 0
                        or page.get_by_text("请完成安全验证").locator("visible=true").count() > 0):
                    raise BiliError("遇到验证码/风控拦截，已停止操作")
                page.wait_for_timeout(500)
            page.wait_for_timeout(2000)
            _save_evidence(page, evidence / "after-draft.png", full_page=True)
        finally:
            browser.close()

    if risk_hits:
        raise BiliError("遇到 B 站风控（已停止，未重试）：" + risk_hits[0])
    if not draft_posts:
        raise BiliError("未收到存草稿接口返回（请检查 before-draft.png / after-draft.png）")
    last = draft_posts[-1]
    (evidence / "draft-req.json").write_text(json.dumps(last, ensure_ascii=False, indent=2), encoding="utf-8")
    if last["status"] != 200 or (isinstance(last["resp"], dict) and last["resp"].get("code", -1) != 0):
        raise BiliError(f"存草稿失败：HTTP {last['status']} {last['resp']}")
    return last


def cmd_list(client: Client) -> str:
    items = fetch_drafts(client)
    if not items:
        return "草稿箱为空"
    lines = []
    for it in items:
        did = it.get("draft_id") or it.get("id") or "?"
        title = str(it.get("title") or "").strip() or "（无标题）"
        lines.append(f"{did}\t{title}")
    return "\n".join(lines)


def cmd_show(path: Path, *, force_new: bool = False) -> str:
    spec = check_draft_spec(bili_upload.load_draft(path), path.parent, force_new=force_new)
    mode = f"更新已有草稿 draftId={spec['draft_id']}" if spec["draft_id"] else "新建草稿"
    cover43 = str(spec["cover43"]) if spec["cover43"] else "（沿用 16:9 居中裁切）"
    lines = [
        f"模式：{mode}",
        f"视频：{spec['video']}",
        f"封面 16:9：{spec['cover'] or '（未指定，使用系统截帧）'}",
        f"封面 4:3：{cover43}",
        f"标题（{len(spec['title'])}/80）：{spec['title']}",
        f"类型：{'自制' if spec['copyright'] == 1 else '转载'}",
        f"创作声明：{spec['statement_text']}（ai_declaration={'true' if spec['ai_declaration'] else 'false'}）",
        f"分区：{spec['partition']}",
        f"话题：{spec['topic'] or '（无）'}",
        f"标签（{len(spec['all_tags'])}/10）：{', '.join(spec['all_tags'])}",
        f"合集：{spec['collection'] or '（不选）'}",
        f"定时发布：{spec['dtime']}（Unix {spec['dtime_ts']}）" if spec.get("dtime_ts") else "定时发布：（立即发布）",
        f"更新推送：{'此稿件不生成更新推送（no_disturbance=1）' if spec.get('no_disturbance') else '默认推送'}",
        (f"外挂字幕：{spec['subtitle']}（{spec['subtitle_cues']} 条，语言 {spec['subtitle_lan']}，"
         f"署名 {'是' if spec['subtitle_sign'] else '否'}，去标点 {'否' if spec['subtitle_keep_punct'] else '是'}）"
         if spec.get("subtitle") else "外挂字幕：（无）"),
        f"简介：{len(spec['desc'])}/2000 字",
    ]
    if spec["notes"]:
        lines.append("注意：" + "；".join(spec["notes"]))
    return "\n".join(lines)


def cmd_save(
    path: Path,
    client: Client,
    *,
    force_new: bool = False,
    evidence: Path | None = None,
    timeout_s: int = 240,
    runner=save_via_browser,
    now=datetime.now,
) -> str:
    d = bili_upload.load_draft(path)
    spec = check_draft_spec(d, path.parent, force_new=force_new)
    ev = evidence or (DRAFT_EVIDENCE_DIR / path.stem)
    res = runner(spec, client.cookies, ev, timeout_s=timeout_s)
    issues = verify_saved_payload(spec, res.get("req") or {})
    resp_data = (res.get("resp") or {}).get("data") if isinstance(res.get("resp"), dict) else None
    draft_id = extract_draft_id(resp_data, fallback=spec["draft_id"])
    if draft_id is None:
        draft_id = extract_draft_id(fetch_drafts(client), spec["title"])
    mark_draft_saved(path, draft_id, now().strftime("%Y-%m-%d %H:%M"))
    edit_url = DRAFT_EDIT_URL.format(draft_id=draft_id) if draft_id else "https://member.bilibili.com/platform/upload-manager/article?group=draft&page=1"
    summary = [
        f"已存草稿：{spec['title']}",
        f"草稿地址：{edit_url}",
        f"分区：{spec['partition']}；创作声明：{spec['statement_text']}；标签 {len(spec['all_tags'])}/10"
        + (f"；话题：{spec['topic']}" if spec["topic"] else "")
        + (f"；合集：{spec['collection']}" if spec["collection"] else "")
        + ("；不生成更新推送（no_disturbance=1）" if spec.get("no_disturbance") else ""),
        f"留证截图：{ev}",
    ]
    if issues:
        summary.append("**警告（保存请求里有字段对不上）**：" + "；".join(issues))
    return "\n".join(summary)


def cmd_publish(path: Path, client: Client, *, evidence: Path | None = None, timeout_s: int = 240,
                keep_covers: bool = False, runner=save_via_browser, subtitle_uploader=None, now=datetime.now) -> str:
    """Publish a draft already saved in the creator centre (draft_id required)."""
    d = bili_upload.load_draft(path)
    if not d.get("draft_id"):
        raise BiliError("这份草稿还没存进创作中心（没有 draft_id）：先 save，核对无误再 publish")
    spec = check_draft_spec(d, path.parent)
    ev = evidence or (DRAFT_EVIDENCE_DIR / path.stem)
    kw = {"keep_covers": True} if keep_covers else {}
    res = runner(spec, client.cookies, ev, timeout_s=timeout_s, publish=True, **kw)
    resp = res.get("resp") if isinstance(res.get("resp"), dict) else {}
    if res.get("status") != 200 or resp.get("code", -1) != 0:
        raise BiliError(f"投稿失败：HTTP {res.get('status')} {json.dumps(resp, ensure_ascii=False)[:200]}")
    bvid = str((resp.get("data") or {}).get("bvid") or "")
    bili_upload.mark_submitted(path, bvid, now().strftime("%Y-%m-%d %H:%M"))
    link = f"https://www.bilibili.com/video/{bvid}" if bvid else "（没拿到 BV 号：到创作中心稿件管理查看）"
    lines = [f"已投稿：{spec['title']}", f"视频：{link}（审核中）", f"留证截图：{ev}"]
    if spec.get("subtitle"):
        if not bvid:
            lines.append(f"外挂字幕未自动上传（未拿到 BV 号），请手动补传：uv run tools/bili_subtitle.py upload <BV> {spec['subtitle']}")
        else:
            uploader = subtitle_uploader or bili_subtitle.upload_subtitle
            try:
                sres = uploader(
                    client,
                    bvid,
                    spec["subtitle"],
                    lan=spec["subtitle_lan"],
                    sign=spec["subtitle_sign"],
                    remove_punct=not spec["subtitle_keep_punct"],
                )
                lines.append(bili_subtitle.format_upload_result(sres))
            except BiliError as e:
                retry = f"uv run tools/bili_subtitle.py upload {bvid} {spec['subtitle']} --lan {spec['subtitle_lan']}"
                if not spec["subtitle_sign"]:
                    retry += " --no-sign"
                if spec["subtitle_keep_punct"]:
                    retry += " --keep-punct"
                lines.append(f"**外挂字幕自动上传失败**（视频已投稿成功，请稍后补传）：{e}\n补传命令：{retry}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="list drafts currently in creator centre")
    sh = sub.add_parser("show", help="check draft TOML and show what save will fill")
    sh.add_argument("draft", type=Path)
    sh.add_argument("--new", action="store_true", help="ignore draft_id in TOML and show create mode")
    sv = sub.add_parser("save", help="upload video/covers and click 存草稿 ONLY")
    sv.add_argument("draft", type=Path)
    sv.add_argument("--new", action="store_true", help="ignore draft_id in TOML and create a new draft")
    sv.add_argument("--evidence", type=Path, help="folder for screenshots (default: raw/drafts/<stem>)")
    sv.add_argument("--timeout", type=int, default=240, help="upload wait timeout seconds (default 240)")
    pb = sub.add_parser("publish", help="publish a draft saved with save (clicks 立即投稿; only after approval)")
    pb.add_argument("draft", type=Path)
    pb.add_argument("--evidence", type=Path, help="folder for screenshots (default: raw/drafts/<stem>)")
    pb.add_argument("--timeout", type=int, default=240, help="page wait timeout seconds (default 240)")
    pb.add_argument("--keep-covers", action="store_true", help="keep covers already saved in draft (still verified on submit)")
    args = ap.parse_args(argv)
    try:
        if args.action == "show":
            print(cmd_show(args.draft, force_new=args.new))
            return 0
        client = Client(read_cookies(cookie_path(load_config())))
        if args.action == "list":
            print(cmd_list(client))
        elif args.action == "publish":
            print(cmd_publish(args.draft, client, evidence=args.evidence, timeout_s=args.timeout,
                              keep_covers=args.keep_covers))
        else:
            print(cmd_save(args.draft, client, force_new=args.new, evidence=args.evidence, timeout_s=args.timeout))
    except BiliError as e:
        print(f"bili_draft: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
