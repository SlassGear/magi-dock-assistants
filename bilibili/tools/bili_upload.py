#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Check upload drafts and submit them with biliup.

  uv run tools/bili_upload.py --check                 biliup installed, signed in (name, mid)
  uv run tools/bili_upload.py validate drafts/X.toml  what is wrong with a draft, or "ok"
  uv run tools/bili_upload.py submit drafts/X.toml    upload and submit (after the user approved)

A draft is a TOML file (see examples/draft.toml): title, files, desc, tags,
tid, tid_v2, copyright, source, cover, cover43, partition, topic,
collection, draft_id, dtime ("YYYY-MM-DD HH:MM"), dynamic,
mission_id (the numeric id of a bilibili activity to take part in),
ai_declaration (the user's choice; `bili_draft.py save` ticks it in the
creator centre draft box, while `biliup` cannot set it so `submit`
reminds afterwards).
`submit` refuses a draft whose status is already "submitted", runs
`biliup upload`, and writes status = "submitted" and the BV number back into
the draft. It prints biliup's last lines and the video link.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bili_common import BiliError, Client, cookie_path, find_biliup, load_config, read_cookies  # noqa: E402

TITLE_MAX = 80
DESC_MAX = 2000
TAGS_MAX = 10
TAG_MAX = 20
DTIME_MIN_H = 4
DTIME_MAX_D = 15
VIDEO_EXT = {".mp4", ".flv", ".mkv", ".mov", ".avi", ".wmv", ".webm", ".m4v", ".ts"}
COVER_EXT = {".jpg", ".jpeg", ".png"}
SUBTITLE_EXT = {".srt", ".vtt", ".ass", ".bcc", ".json"}
BV_RE = re.compile(r"BV[0-9A-Za-z]{10}")


def load_draft(path: Path) -> dict:
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        raise BiliError(f"找不到草稿 {path}") from None
    except tomllib.TOMLDecodeError as e:
        raise BiliError(f"草稿 {path} 不是合法的 TOML：{e}") from None


def parse_dtime(s: str) -> float:
    return datetime.strptime(s.strip(), "%Y-%m-%d %H:%M").timestamp()


def validate(d: dict, base: Path, now: float | None = None) -> list[str]:
    """Problems with a draft, each one line; [] when it can be submitted."""
    now = time.time() if now is None else now
    errs = []
    title = str(d.get("title", "")).strip()
    if not title:
        errs.append("title 为空")
    elif len(title) > TITLE_MAX:
        errs.append(f"title 有 {len(title)} 字，上限 {TITLE_MAX}")
    desc = str(d.get("desc", ""))
    if len(desc) > DESC_MAX:
        errs.append(f"desc 有 {len(desc)} 字，上限 {DESC_MAX}")
    files = d.get("files") or []
    if not isinstance(files, list) or not files:
        errs.append("files 为空：至少一个视频文件")
    for f in files if isinstance(files, list) else []:
        p = resolve(f, base)
        if not p.is_file():
            errs.append(f"视频文件不存在：{p}")
        elif p.suffix.lower() not in VIDEO_EXT:
            errs.append(f"不常见的视频格式：{p.name}（推荐 mp4）")
    tags = d.get("tags") or []
    if not isinstance(tags, list) or not tags:
        errs.append("tags 为空：建议 6–10 个")
    else:
        if len(tags) > TAGS_MAX:
            errs.append(f"tags 有 {len(tags)} 个，上限 {TAGS_MAX}")
        for t in tags:
            t = str(t)
            if not t.strip():
                errs.append("有空标签")
            elif len(t) > TAG_MAX:
                errs.append(f"标签过长（>{TAG_MAX} 字）：{t}")
            if "," in t or "，" in t:
                errs.append(f"标签里不能有逗号：{t}")
        if len({str(t).strip().lower() for t in tags}) < len(tags):
            errs.append("有重复标签")
    if not isinstance(d.get("tid"), int) or d["tid"] <= 0:
        errs.append("tid 缺失：填一个旧分区号（见 bilibili-api 技能）")
    if not isinstance(d.get("ai_declaration", False), bool):
        errs.append("ai_declaration 只能是 true 或 false（每次问用户，默认 false）")
    if "tid_v2" in d and (not isinstance(d["tid_v2"], int) or d["tid_v2"] <= 0):
        errs.append("tid_v2 应为正整数，或删掉这一行")
    # 0 or missing means no activity; anything else must be the activity's numeric id.
    if d.get("mission_id") and (not isinstance(d["mission_id"], int) or d["mission_id"] < 0):
        errs.append("mission_id 应为活动的数字 id，不参加活动就填 0 或删掉")
    cr = d.get("copyright", 1)
    if cr not in (1, 2):
        errs.append("copyright 只能是 1（自制）或 2（转载）")
    if cr == 2 and not str(d.get("source", "")).strip():
        errs.append("转载（copyright = 2）必须填 source（原视频链接）")
    cover = d.get("cover")
    if cover:
        p = resolve(cover, base)
        if not p.is_file():
            errs.append(f"封面文件不存在：{p}")
        elif p.suffix.lower() not in COVER_EXT:
            errs.append(f"封面应为 jpg 或 png：{p.name}")
    cover43 = d.get("cover43")
    if cover43:
        if not isinstance(cover43, str):
            errs.append("cover43 应为封面路径字符串")
        else:
            p = resolve(cover43, base)
            if not p.is_file():
                errs.append(f"4:3 封面文件不存在：{p}")
            elif p.suffix.lower() not in COVER_EXT:
                errs.append(f"4:3 封面应为 jpg 或 png：{p.name}")
    for key in ("partition", "collection", "subtitle_lan"):
        if key in d and d[key] not in (None, "") and not isinstance(d[key], str):
            errs.append(f"{key} 应为字符串")
    for key in ("subtitle_sign", "subtitle_keep_punct"):
        if key in d and not isinstance(d[key], bool):
            errs.append(f"{key} 只能是 true 或 false")
    sub = d.get("subtitle")
    if sub not in (None, ""):
        if not isinstance(sub, str):
            errs.append("subtitle 应为字幕文件路径字符串")
        else:
            p = resolve(sub, base)
            if not p.is_file():
                errs.append(f"字幕文件不存在：{p}")
            elif p.suffix.lower() not in SUBTITLE_EXT:
                errs.append(f"字幕应为 {', '.join(sorted(SUBTITLE_EXT))}：{p.name}")
    if "topic" in d and d["topic"] not in (None, ""):
        if not isinstance(d["topic"], str):
            errs.append("topic 应为字符串")
        elif len(d["topic"].strip()) > 40:
            errs.append("topic 过长（上限 40 字）")
    if "draft_id" in d and d["draft_id"] not in (None, 0):
        did = d["draft_id"]
        if isinstance(did, bool) or not isinstance(did, int) or did <= 0:
            errs.append("draft_id 应为正整数，或删掉这一行")
    dt = str(d.get("dtime", "")).strip()
    if dt:
        try:
            ts = parse_dtime(dt)
        except ValueError:
            errs.append(f"dtime 格式应为 YYYY-MM-DD HH:MM：{dt}")
        else:
            if ts < now + DTIME_MIN_H * 3600:
                errs.append(f"定时发布要在 {DTIME_MIN_H} 小时以后：{dt}")
            elif ts > now + DTIME_MAX_D * 86400:
                errs.append(f"定时发布不能超过 {DTIME_MAX_D} 天：{dt}")
    if d.get("status") == "submitted":
        errs.append(f"这份草稿已经提交过（{d.get('bvid', '')}），不要重复投稿")
    return errs


def resolve(p: str, base: Path) -> Path:
    q = Path(str(p)).expanduser()
    return q if q.is_absolute() else (base / q)


def build_command(d: dict, base: Path, biliup: str, cookies: Path) -> list[str]:
    cmd = [biliup, "-u", str(cookies), "upload", "--title", str(d["title"]).strip(), "--desc", str(d.get("desc", "")),
           "--tag", ",".join(str(t).strip() for t in d["tags"]), "--tid", str(d["tid"]), "--copyright", str(d.get("copyright", 1))]
    if d.get("tid_v2"):
        cmd += ["--tid-v2", str(d["tid_v2"])]
    if d.get("copyright", 1) == 2:
        cmd += ["--source", str(d["source"]).strip()]
    if d.get("cover"):
        cmd += ["--cover", str(resolve(d["cover"], base))]
    if str(d.get("dtime", "")).strip():
        cmd += ["--dtime", str(int(parse_dtime(str(d["dtime"]))))]
    if d.get("mission_id"):
        cmd += ["--mission-id", str(d["mission_id"])]
    if str(d.get("dynamic", "")).strip():
        cmd += ["--dynamic", str(d["dynamic"]).strip()]
    cmd += [str(resolve(f, base)) for f in d["files"]]
    return cmd


def mark_submitted(path: Path, bvid: str, when: str) -> None:
    """Set status, bvid and submitted_at at the top of the draft (before any table)."""
    text = path.read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if not re.match(r"\s*(status|bvid|submitted_at)\s*=", ln)]
    head = [f'status = "submitted"', f'bvid = "{bvid}"', f'submitted_at = "{when}"']
    path.write_text("\n".join(head + lines) + "\n", encoding="utf-8")


def check(config: dict) -> str:
    b = find_biliup(config)
    ver = subprocess.run([b, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
    cookies = read_cookies(cookie_path(config))
    d = Client(cookies).get_json("https://api.bilibili.com/x/web-interface/nav").get("data") or {}
    if not d.get("isLogin"):
        raise BiliError("B 站登录已失效：先试 `biliup -u <登录文件> renew`，不行就重新扫码登录")
    return f"{ver or 'biliup'}；已登录 {d.get('uname', '')}（mid {d.get('mid')}）"


def submit(path: Path, config: dict) -> str:
    d = load_draft(path)
    errs = validate(d, path.parent)
    if errs:
        raise BiliError("草稿有问题，先修正：" + "；".join(errs))
    b = find_biliup(config)
    cpath = cookie_path(config)
    read_cookies(cpath)  # refuses a missing or too-open file before uploading
    proc = subprocess.run(build_command(d, path.parent, b, cpath), capture_output=True, text=True)
    out = (proc.stdout or "") + (proc.stderr or "")
    tail = "\n".join(out.strip().splitlines()[-8:])
    if proc.returncode != 0:
        raise BiliError(f"biliup 失败（退出码 {proc.returncode}）：{tail.splitlines()[-1] if tail else ''}")
    bvids = BV_RE.findall(out)
    bvid = bvids[-1] if bvids else find_recent(b, cpath, str(d["title"]).strip())
    mark_submitted(path, bvid or "", datetime.now().strftime("%Y-%m-%d %H:%M"))
    link = f"https://www.bilibili.com/video/{bvid}" if bvid else "（没拿到 BV 号：到创作中心稿件管理查看）"
    note = ("\n需要 AI 声明：biliup 无法设置，请到创作中心 → 稿件编辑 → 创作声明勾选“含AI生成内容”（下次可选 `bili_draft.py save` 存草稿自动勾选）。"
            if d.get("ai_declaration") else "")
    return f"{tail}\n已提交：{link}{note}"


def find_recent(biliup: str, cookies: Path, title: str) -> str | None:
    """biliup does not print the BV number on every version: look it up."""
    try:
        out = subprocess.run([biliup, "-u", str(cookies), "list", "--is-pubing", "-m", "1"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[1].strip() == title and BV_RE.fullmatch(parts[0].strip()):
            return parts[0].strip()
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="biliup installed and signed in")
    ap.add_argument("action", nargs="?", choices=["validate", "submit"])
    ap.add_argument("draft", nargs="?", type=Path)
    args = ap.parse_args(argv)
    try:
        config = load_config()
        if args.check:
            print(check(config))
        elif args.action and args.draft:
            if args.action == "validate":
                errs = validate(load_draft(args.draft), args.draft.parent)
                print("\n".join(f"- {e}" for e in errs) if errs else "ok")
                return 1 if errs else 0
            print(submit(args.draft, config))
        else:
            ap.print_help()
            return 2
    except BiliError as e:
        print(f"bili_upload: {e}", file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError) as e:
        print(f"bili_upload: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
