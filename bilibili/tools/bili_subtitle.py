#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Closed-caption subtitle check, upload and read-back for Bilibili videos.

  uv run tools/bili_subtitle.py list BV… [--part 1]
  uv run tools/bili_subtitle.py check FILE [--bvid BV…] [--part 1] [--keep-punct]
  uv run tools/bili_subtitle.py upload BV… FILE [--lan zh] [--part 1]
                                [--sign | --no-sign] [--draft] [--force] [--keep-punct]

Supports .srt, .vtt, .ass and Bilibili native .bcc/.json subtitle files. Works
for both published (state=0) and scheduled/pending (state=-40) videos through
the creator centre archive/view and dm/subtitle endpoints. By default, converts
cues to Bilibili's BCC JSON with sentence/clause punctuation stripped (keeping
dots and dashes inside versions, filenames and domains via video_common) and
uploader credit enabled (`sign=true`); the source file is never modified.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bili_common import RAW, BiliError, Client, cookie_path, load_config, read_cookies  # noqa: E402
from video_common import punct_left, strip_punct  # noqa: E402

VIEW_URL = "https://member.bilibili.com/x/vupre/web/archive/view"
LAN_LIST_URL = "https://api.bilibili.com/x/v2/dm/subtitle/lan/search/cid"
AUTHOR_LIST_URL = "https://api.bilibili.com/x/v2/dm/subtitle/search/author/list"
SAVE_URL = "https://api.bilibili.com/x/v2/dm/subtitle/draft/save"
MEMBER_REFERER = "https://member.bilibili.com/"
PLAYER_REFERER = "https://www.bilibili.com/"
SUBTITLE_DIR = RAW / "subtitles"

SUBTITLE_EXT = {".srt", ".vtt", ".ass", ".bcc", ".json"}
BV_RE = re.compile(r"^BV[0-9A-Za-z]{10}$")
STATUS_LABEL = {
    0: "未知",
    1: "草稿",
    2: "审核中",
    3: "已退回",
    4: "已撤销",
    5: "已发布",
    7: "已通过（待随稿发布）",
}
BCC_DEFAULTS = {
    "font_size": 0.4,
    "font_color": "#FFFFFF",
    "background_alpha": 0.5,
    "background_color": "#9C27B0",
    "stroke": "none",
}

_TS_RE = re.compile(
    r"^\s*(?:(\d+):)?(\d{1,2}):(\d{1,2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{1,2})[.,](\d{1,3})(?:\s+.*)?$"
)
_ASS_TS_RE = re.compile(r"^\s*(\d+):(\d{1,2}):(\d{1,2})[.,](\d{1,3})\s*$")
_TAG_RE = re.compile(r"<[^>]+>")
_ASS_OVERRIDE_RE = re.compile(r"\{[^}]*\}")


def _to_sec(h: str | None, m: str, s: str, frac: str) -> float:
    ms = int(frac.ljust(3, "0")[:3])
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + ms / 1000.0


def _ass_to_sec(raw: str) -> float | None:
    m = _ASS_TS_RE.match(raw or "")
    if not m:
        return None
    h, mn, s, frac = m.groups()
    # ASS uses centiseconds (2 digits); support 1-3 fractional digits cleanly.
    scale = 10 ** len(frac)
    return int(h) * 3600 + int(mn) * 60 + int(s) + int(frac) / scale


def _parse_srt_or_vtt(text: str, *, is_vtt: bool) -> list[dict]:
    blocks = re.split(r"\r?\n\s*\r?\n", text.strip())
    cues: list[dict] = []
    for block in blocks:
        lines = [ln.rstrip("\r") for ln in block.splitlines()]
        lines = [ln for ln in lines if ln.strip() != ""]
        if not lines:
            continue
        first = lines[0].strip()
        if is_vtt and (first.startswith("WEBVTT") or first.startswith("NOTE") or first.startswith("STYLE") or first.startswith("REGION")):
            continue
        ts_idx = None
        for idx, ln in enumerate(lines[:2]):
            if "-->" in ln:
                ts_idx = idx
                break
        if ts_idx is None:
            continue
        m = _TS_RE.match(lines[ts_idx])
        if not m:
            raise BiliError(f"字幕时间轴格式无法解析：{lines[ts_idx]!r}")
        t0 = _to_sec(m.group(1), m.group(2), m.group(3), m.group(4))
        t1 = _to_sec(m.group(5), m.group(6), m.group(7), m.group(8))
        body_lines = [_TAG_RE.sub("", ln).strip() for ln in lines[ts_idx + 1:]]
        content = "\n".join(ln for ln in body_lines if ln)
        cues.append({"from": t0, "to": t1, "content": content})
    return cues


def _parse_ass(text: str) -> list[dict]:
    cues: list[dict] = []
    for raw_line in text.splitlines():
        if not raw_line.startswith("Dialogue:"):
            continue
        parts = raw_line.split(",", 9)
        if len(parts) < 10:
            continue
        t0 = _ass_to_sec(parts[1])
        t1 = _ass_to_sec(parts[2])
        if t0 is None or t1 is None:
            raise BiliError(f"ASS 时间轴无法解析：{raw_line[:80]!r}")
        body = _ASS_OVERRIDE_RE.sub("", parts[9])
        body = re.sub(r"\\[Nn]", "\n", body)
        body = body.replace("\\h", " ")
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        cues.append({"from": t0, "to": t1, "content": "\n".join(lines)})
    return cues


def _parse_bcc(text: str) -> list[dict]:
    try:
        data = json.loads(text)
    except ValueError as e:
        raise BiliError(f"BCC/JSON 字幕解析失败：{e}") from None
    body = data.get("body") if isinstance(data, dict) else data
    if not isinstance(body, list):
        raise BiliError("BCC/JSON 字幕缺少 body 列表")
    cues: list[dict] = []
    for idx, item in enumerate(body, 1):
        if not isinstance(item, dict):
            raise BiliError(f"第 {idx} 条 BCC 字幕不是对象")
        if "from" not in item or "to" not in item or "content" not in item:
            raise BiliError(f"第 {idx} 条 BCC 字幕缺少 from / to / content")
        try:
            t0, t1 = float(item["from"]), float(item["to"])
        except (TypeError, ValueError):
            raise BiliError(f"第 {idx} 条 BCC 字幕时间不是数字") from None
        loc = item.get("location", 2)
        cues.append({"from": t0, "to": t1, "location": int(loc) if isinstance(loc, int) else 2,
                     "content": str(item["content"])})
    return cues


def parse_subtitle_file(path: Path) -> list[dict]:
    """Parse .srt, .vtt, .ass or .bcc/.json into normalized cue dicts."""
    if not path.is_file():
        raise BiliError(f"字幕文件不存在：{path}")
    ext = path.suffix.lower()
    if ext not in SUBTITLE_EXT:
        raise BiliError(f"不支持的字幕格式：{path.name}（支持 {', '.join(sorted(SUBTITLE_EXT))}）")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise BiliError(f"字幕文件不是 UTF-8 编码：{path}") from None
    if ext == ".srt":
        return _parse_srt_or_vtt(text, is_vtt=False)
    if ext == ".vtt":
        return _parse_srt_or_vtt(text, is_vtt=True)
    if ext == ".ass":
        return _parse_ass(text)
    return _parse_bcc(text)


def clean_content(text: str, *, remove_punct: bool = True) -> str:
    """Clean one cue's text line-by-line, optionally stripping punctuation."""
    out = []
    for raw in str(text).splitlines():
        s = strip_punct(raw) if remove_punct else " ".join(raw.split())
        if s:
            out.append(s)
    return "\n".join(out)


def build_bcc(cues: list[dict], *, remove_punct: bool = True) -> dict:
    """Build Bilibili BCC JSON payload from parsed cues."""
    body = []
    for c in cues:
        content = clean_content(c.get("content", ""), remove_punct=remove_punct)
        body.append({
            "from": round(float(c["from"]), 2),
            "to": round(float(c["to"]), 2),
            "location": int(c.get("location", 2)),
            "content": content,
        })
    return {**BCC_DEFAULTS, "body": body}


def validate_cues(
    cues: list[dict],
    *,
    duration_s: float | None = None,
    remove_punct: bool = True,
) -> tuple[list[str], list[str]]:
    """Validate parsed cues. Returns (errors, warnings)."""
    errs: list[str] = []
    warns: list[str] = []
    if not cues:
        return (["字幕内容为空（0 条字幕）"], [])
    prev_start = -1.0
    prev_end = -1.0
    punct_hits = 0
    overlaps = 0
    out_of_order = 0
    for idx, c in enumerate(cues, 1):
        raw_text = str(c.get("content", ""))
        cleaned = clean_content(raw_text, remove_punct=remove_punct)
        if not cleaned:
            errs.append(f"第 {idx} 条字幕文本为空")
        if any(punct_left(ln) for ln in raw_text.splitlines()):
            punct_hits += 1
        t0, t1 = round(float(c["from"]), 2), round(float(c["to"]), 2)
        if t0 < 0 or t1 < 0:
            errs.append(f"第 {idx} 条字幕时间为负数（{t0}–{t1}）")
        elif t0 >= t1:
            errs.append(f"第 {idx} 条字幕起止时间无效（{t0} >= {t1}）")
        if prev_start >= 0 and t0 < prev_start:
            out_of_order += 1
        elif prev_end >= 0 and t0 < prev_end - 0.01:
            overlaps += 1
        prev_start, prev_end = t0, t1
        if duration_s is not None and duration_s > 0 and t1 > duration_s + 1.5:
            errs.append(f"第 {idx} 条字幕结束时间 {t1:.2f}s 超出视频时长 {duration_s:.0f}s")
    if out_of_order:
        errs.append(f"有 {out_of_order} 条字幕起始时间倒序，请先按时间排序")
    if overlaps:
        warns.append(f"有 {overlaps} 处字幕时间略有重叠")
    if punct_hits:
        if remove_punct:
            warns.append(f"原字幕有 {punct_hits} 条含句中/句末标点，上传转 BCC 时会自动去除（原文件不改）")
        else:
            warns.append(f"有 {punct_hits} 条含句中/句末标点（已指定保留标点）")
    return errs, warns


def fetch_video_part(client: Client, bvid: str, part: int = 1) -> dict:
    """Resolve aid, cid, duration and title via creator centre archive/view (works for scheduled videos too)."""
    if not BV_RE.match(bvid):
        raise BiliError(f"BV 号格式不对：{bvid}")
    if part < 1:
        raise BiliError(f"分 P 编号应 >= 1：{part}")
    d = client.get_json(VIEW_URL, {"bvid": bvid}, referer=MEMBER_REFERER).get("data") or {}
    ar = d.get("archive") or {}
    videos = d.get("videos") or []
    if not ar.get("aid") or not videos:
        raise BiliError(f"创作中心读不到 {bvid}（不是你的稿件？）")
    if part > len(videos):
        raise BiliError(f"{bvid} 只有 {len(videos)} P，没有 P{part}")
    v = videos[part - 1]
    return {
        "bvid": bvid,
        "aid": int(ar["aid"]),
        "cid": int(v["cid"]),
        "part": part,
        "parts": len(videos),
        "title": str(ar.get("title") or ""),
        "state": ar.get("state"),
        "state_desc": str(ar.get("state_desc") or ""),
        "duration": float(v.get("duration") or ar.get("duration") or 0),
    }


def fetch_cid_subtitles(client: Client, cid: int) -> list[dict]:
    """Read existing subtitle entries for one cid from lan/search/cid."""
    d = client.get_json(
        LAN_LIST_URL,
        {"type": 1, "oid": cid, "need_dubbing": "false"},
        referer=MEMBER_REFERER,
    ).get("data") or {}
    out = []
    for item in d.get("lans") or []:
        subs_list = [x for x in (item.get("subtitles") or []) if isinstance(x, dict)]
        sub = item.get("subtitle") or (subs_list[0] if subs_list else {})
        out.append({
            "lan": str(item.get("lan") or ""),
            "lan_doc": str(item.get("lan_doc") or ""),
            "lan_type": item.get("lan_type"),
            "id": str(sub.get("id_str") or sub.get("id") or ""),
            "subtitle_type": sub.get("subtitle_type"),  # 0 = manual, 1 = auto/AI
            "mid": sub.get("mid"),
            "status": sub.get("status"),
            "status_desc": STATUS_LABEL.get(sub.get("status"), str(sub.get("status"))),
            "mtime": str(sub.get("mtime") or ""),
            "up_disable": bool(sub.get("up_disable")),
        })
    return out


def format_list(info: dict, subs: list[dict]) -> str:
    head = f"{info['bvid']} P{info['part']}/{info['parts']}「{info['title']}」（aid={info['aid']}，cid={info['cid']}，{info['state_desc'] or info['state']}）"
    if not subs:
        return head + "\n  （当前没有字幕）"
    lines = [head]
    for s in subs:
        kind = "人工" if s["subtitle_type"] == 0 else "平台自动"
        lines.append(
            f"  - [{kind}] {s['lan']}（{s['lan_doc']}）状态={s['status_desc']}({s['status']}) id={s['id']} 更新={s['mtime']}"
        )
    return "\n".join(lines)


def upload_subtitle(
    client: Client,
    bvid: str,
    path: Path,
    *,
    lan: str = "zh",
    part: int = 1,
    sign: bool = True,
    submit: bool = True,
    force: bool = False,
    remove_punct: bool = True,
    evidence_dir: Path = SUBTITLE_DIR,
    now=datetime.now,
) -> dict:
    """Validate, upload a subtitle file to Bilibili, save redacted evidence, and read back."""
    lan = str(lan or "").strip()
    if not lan:
        raise BiliError("字幕语言代码（lan）不能为空，中文请用 zh")
    csrf = str(client.cookies.get("bili_jct") or "").strip()
    if not csrf:
        raise BiliError("登录文件里没有 bili_jct，不能上传字幕；请重新扫码登录")

    cues = parse_subtitle_file(path)
    info = fetch_video_part(client, bvid, part=part)
    errs, warns = validate_cues(cues, duration_s=info["duration"] or None, remove_punct=remove_punct)
    if errs:
        raise BiliError("字幕校验不通过：" + "；".join(errs))

    before = fetch_cid_subtitles(client, info["cid"])
    existing_manual = [s for s in before if s["lan"] == lan and s["subtitle_type"] == 0]
    if existing_manual and not force:
        ex = existing_manual[0]
        raise BiliError(
            f"{bvid} P{part} 已有语言「{lan}」的人工字幕（id={ex['id']}，状态={ex['status_desc']}）；如需覆盖请显式加 --force"
        )

    bcc = build_bcc(cues, remove_punct=remove_punct)
    form = {
        "type": "1",
        "aid": str(info["aid"]),
        "oid": str(info["cid"]),
        "lan": lan,
        "data": json.dumps(bcc, ensure_ascii=False, separators=(",", ":")),
        "submit": "true" if submit else "false",
        "sign": "true" if sign else "false",
        "csrf": csrf,
    }
    resp = client.post_form(SAVE_URL, form, referer=PLAYER_REFERER)
    after = fetch_cid_subtitles(client, info["cid"])
    matched = [s for s in after if s["lan"] == lan and s["subtitle_type"] == 0]
    readback = matched[0] if matched else None

    evidence_dir.mkdir(parents=True, exist_ok=True)
    ev_path = evidence_dir / f"{bvid}-p{part}-{lan}.json"
    record = {
        "uploaded_at": now().strftime("%Y-%m-%d %H:%M:%S"),
        "source_file": str(path),
        "bvid": bvid,
        "aid": info["aid"],
        "cid": info["cid"],
        "part": part,
        "lan": lan,
        "sign": sign,
        "submit": submit,
        "remove_punct": remove_punct,
        "cue_count": len(bcc["body"]),
        "warnings": warns,
        "request_fields": {k: (f"<bcc:{len(bcc['body'])} cues>" if k == "data" else v) for k, v in form.items() if k != "csrf"},
        "response": resp,
        "readback": readback,
    }
    ev_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "bvid": bvid,
        "aid": info["aid"],
        "cid": info["cid"],
        "part": part,
        "lan": lan,
        "sign": sign,
        "submit": submit,
        "cue_count": len(bcc["body"]),
        "warnings": warns,
        "readback": readback,
        "evidence": ev_path,
    }


def format_upload_result(res: dict) -> str:
    rb = res.get("readback")
    mode = "提交" if res["submit"] else "存为草稿"
    lines = [
        f"已{mode}外挂字幕：{res['bvid']} P{res['part']}（lan={res['lan']}，{res['cue_count']} 条，署名={'是' if res['sign'] else '否'}）",
    ]
    if rb:
        lines.append(f"回读核验：id={rb['id']}，语言={rb['lan']}（{rb['lan_doc']}），状态={rb['status_desc']}({rb['status']})，更新={rb['mtime']}")
    else:
        lines.append("警告：接口返回成功，但即时回读暂未在 lan/search/cid 中看到该语言人工字幕（可稍后用 list 复查）")
    if res.get("warnings"):
        lines.append("提示：" + "；".join(res["warnings"]))
    lines.append(f"留证：{res['evidence']}")
    return "\n".join(lines)


def cmd_check(path: Path, *, bvid: str = "", part: int = 1, remove_punct: bool = True, client: Client | None = None) -> tuple[bool, str]:
    cues = parse_subtitle_file(path)
    duration_s = None
    vid_note = ""
    if bvid:
        if client is None:
            client = Client(read_cookies(cookie_path(load_config())))
        info = fetch_video_part(client, bvid, part=part)
        duration_s = info["duration"] or None
        vid_note = f"，对照 {bvid} P{part}（时长 {duration_s:.0f}s）" if duration_s else f"，对照 {bvid} P{part}"
    errs, warns = validate_cues(cues, duration_s=duration_s, remove_punct=remove_punct)
    bcc = build_bcc(cues, remove_punct=remove_punct)
    span = f"{bcc['body'][0]['from']:.2f}s–{bcc['body'][-1]['to']:.2f}s" if bcc["body"] else "-"
    head = f"{path.name}：{len(cues)} 条（{span}{vid_note}）"
    lines = [head]
    if errs:
        lines += [f"- 错误：{e}" for e in errs]
    if warns:
        lines += [f"- 提示：{w}" for w in warns]
    if not errs:
        lines.append("校验通过")
    return (not errs), "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action", required=True)

    ls = sub.add_parser("list", help="list existing subtitles on a video (read-only)")
    ls.add_argument("bvid")
    ls.add_argument("--part", type=int, default=1)

    ck = sub.add_parser("check", help="parse and validate a subtitle file locally (+ optional duration check)")
    ck.add_argument("file", type=Path)
    ck.add_argument("--bvid", default="", help="optional BV number to check against video duration")
    ck.add_argument("--part", type=int, default=1)
    ck.add_argument("--keep-punct", action="store_true", help="keep punctuation instead of stripping when converting to BCC")

    up = sub.add_parser("upload", help="upload a subtitle file to Bilibili (after approval)")
    up.add_argument("bvid")
    up.add_argument("file", type=Path)
    up.add_argument("--lan", default="zh", help="Bilibili subtitle language code (default: zh)")
    up.add_argument("--part", type=int, default=1, help="1-based video part index (default: 1)")
    sign_grp = up.add_mutually_exclusive_group()
    sign_grp.add_argument("--sign", dest="sign", action="store_true", default=True, help="credit uploader on subtitle (default)")
    sign_grp.add_argument("--no-sign", dest="sign", action="store_false", help="do not credit uploader on subtitle")
    up.add_argument("--draft", action="store_true", help="save as subtitle draft (submit=false) instead of submitting")
    up.add_argument("--force", action="store_true", help="overwrite if manual subtitle already exists for this lan")
    up.add_argument("--keep-punct", action="store_true", help="keep punctuation instead of stripping when converting to BCC")

    args = ap.parse_args(argv)
    try:
        if args.action == "check":
            ok, msg = cmd_check(args.file, bvid=args.bvid, part=args.part, remove_punct=not args.keep_punct)
            print(msg)
            return 0 if ok else 1
        client = Client(read_cookies(cookie_path(load_config())))
        if args.action == "list":
            info = fetch_video_part(client, args.bvid, part=args.part)
            subs = fetch_cid_subtitles(client, info["cid"])
            print(format_list(info, subs))
        else:
            res = upload_subtitle(
                client,
                args.bvid,
                args.file,
                lan=args.lan,
                part=args.part,
                sign=args.sign,
                submit=not args.draft,
                force=args.force,
                remove_punct=not args.keep_punct,
            )
            print(format_upload_result(res))
    except BiliError as e:
        print(f"bili_subtitle: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
