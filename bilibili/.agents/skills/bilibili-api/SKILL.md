---
name: bilibili-api
description: How this assistant reaches bilibili — installing biliup, the cookie file, the web endpoints the scripts use, partition ids, risk control. Read when setting up, when a script fails, or when changing tools/.
---

# bilibili API and biliup

Researched on 2026-11-27.

- **The endpoints are unofficial web APIs.** In January 2026 bilibili sent a lawyer's letter; afterwards SocialSisterYi/bilibili-API-collect and Nemo2011/bilibili-api were cleared and archived (mirrors: rinnein/bilibili-API-collect, nooblong/bilibili-api). Use them for the user's own channel only, at a low rate.
- **biliup is actively maintained.**

## Install biliup (needs the user's approval)

- **Latest version:** v1.3.5 (2026-11-06), from https://github.com/biliup/biliup/releases. biliup-rs is archived and has been merged into this repository.
- **Release archives** (`biliupR-$V-<target>`), one per platform. First check the names with `gh release view $V -R biliup/biliup`. For v1.3.5:

  | Computer | `<target>` |
  | --- | --- |
  | Linux x86_64 | `x86_64-linux.tar.xz` (also `x86_64-linux-musl.tar.xz`) |
  | Linux arm64 | `aarch64-linux.tar.xz` |
  | Linux 32-bit ARMv7 | `arm-linux.tar.xz` (ARMv7, soft-float ABI: needs `/lib/ld-linux.so.3`; nothing for ARMv6) |
  | macOS Apple silicon | `aarch64-macos.tar.xz` |
  | macOS Intel | `x86_64-macos.tar.xz` |
  | Windows x86_64 | `x86_64-windows.zip` (also an `.msi` and a `-setup.exe` installer) |

  Each archive has the `biliup` binary (`biliup.exe` on Windows) in a folder of the same name, beside `render-tools/`.
- **Linux and macOS:** pick the target from `uname -sm` and install to `~/.local/bin/biliup` (the scripts look there after PATH, so `config.toml` needs nothing):

  ```sh
  V=v1.3.5
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) T=x86_64-linux ;;
    Linux-aarch64|Linux-arm64) T=aarch64-linux ;;
    Linux-armv7l) T=arm-linux ;;
    Darwin-arm64) T=aarch64-macos ;;
    Darwin-x86_64) T=x86_64-macos ;;
    *) echo "biliup $V has no build for $(uname -sm)"; exit 1 ;;
  esac
  cd "$(mktemp -d)"
  curl -fsSLO "https://github.com/biliup/biliup/releases/download/$V/biliupR-$V-$T.tar.xz"
  tar xf "biliupR-$V-$T.tar.xz"
  mkdir -p ~/.local/bin
  install -m 755 "$(find . -name biliup -type f | head -1)" ~/.local/bin/biliup
  ~/.local/bin/biliup --version
  ```

  Run it in a subshell (`bash -c '…'`) so `exit` ends only the script. On macOS, if Gatekeeper blocks the binary, `xattr -d com.apple.quarantine ~/.local/bin/biliup`.
- **Windows (PowerShell):**

  ```powershell
  $V = "v1.3.5"; $T = "x86_64-windows"
  $D = New-Item -ItemType Directory -Path (Join-Path $env:TEMP "biliup-$V-$([guid]::NewGuid())")
  Invoke-WebRequest "https://github.com/biliup/biliup/releases/download/$V/biliupR-$V-$T.zip" -OutFile "$D\biliup.zip"
  Expand-Archive "$D\biliup.zip" -DestinationPath $D -Force
  $Bin = Join-Path $HOME ".local\bin"; New-Item -ItemType Directory -Force -Path $Bin | Out-Null
  Copy-Item -Force (Get-ChildItem $D -Recurse -Filter biliup.exe | Select-Object -First 1).FullName $Bin
  & "$Bin\biliup.exe" --version
  ```

  The scripts find `~\.local\bin\biliup.exe` there by themselves. There is no Windows arm64 build.
- **Other ways:**
  - `npm i -g @biliup/cli`.
  - Not the PyPI `biliup` package: it now holds only the Python bindings and has no `biliup` command.
- **Where the scripts look:** `biliup` in `config.toml` if that path or name exists on this computer, else `biliup` on PATH, else `~/.local/bin/biliup` (`biliup.exe` on Windows). `config.toml` is synced to all the user's computers, so prefer installing to `~/.local/bin` and set `biliup` only for a location that is the same on every computer; a configured path missing on one computer is skipped there.

## Sign-in

- **Login:** `biliup -u ~/.config/assistant/secrets/bilibili-cookies.json login`. It needs a terminal, so the user runs it.
  - It opens a menu; choose 扫码 (QR code).
  - The QR code is shown in the terminal and also written to `./qrcode.png`.
  - `-u` is a global flag and goes before the subcommand.
- **The file:** `{"cookie_info": {"cookies": [{"name": "SESSDATA", "value": …}, …]}, "token_info": {"mid", "access_token", "refresh_token", …}, "platform": …}`. biliup writes it with mode 600.
  - The scripts read the cookies from it (`bili_common.read_cookies`).
  - Never open it yourself.
- **Refresh:**
  - `biliup -u <file> renew` refreshes the tokens with the refresh_token.
  - `upload` and `list` refresh on their own when needed.

## biliup upload

```
biliup -u <cookies> upload --title T --desc D --tag "a,b" --tid N [--tid-v2 N] [--cover img] \
  [--copyright 1|2 --source URL] [--dtime <unix ts>] [--mission-id N] [--dynamic TEXT] [-l line] [--limit 3] file1 [file2 …]
```

- **Parts:** several files make a multi-part video; each part is titled with its file name.
- **`--tid`:** an old partition id, default 171 (电子竞技), so always pass it.
- **`--tid-v2`:** optional.
- **`--mission-id`:** takes part in an activity (the draft's `mission_id`; an activity's id is in `x/activity/subject/info?sid=`). Untested on a real upload yet: after the first one, check `data.archive.mission_id` in `x/vupre/web/archive/view`, or the creator centre, and pick the activity there if it is missing.
- **`--dtime`:** more than 4 hours ahead (biliup's check); bilibili allows up to about 15 days ahead.
- **`--submit app|web`:** default app.
- **Not covered:** the AI-content declaration has no flag. The user ticks it in the creator centre.
- **BV number:**
  - Not printed on its own: it appears in an info line `ResponseData { … "bvid": String("BV…") … }`.
  - `bili_upload.py` takes it with `BV[0-9A-Za-z]{10}`.
  - It falls back to `biliup list --is-pubing -m 1` (one line per video: `BV\ttitle\tstate`).
- **Other commands:**
  - `biliup show <BV>` prints a video's details as JSON.
  - `append --vid BV file` adds a part to an existing video.
  - `comments` and `reply`: never used by this assistant.

## Creator centre drafts (`tools/bili_draft.py`)

Verified live on 2026-12-10. Because `biliup` neither saves web drafts nor sets the AI declaration or a separate 4:3 cover, `tools/bili_draft.py` drives a signed-in headless Chrome (Playwright, using Chrome or Playwright Chromium) on the creator centre upload form and clicks **存草稿** only:

- **Hard safety lock:** network routes matching `/x/vu/web/add` or `/x/vu/web/edit` are aborted; the script never clicks 立即投稿.
- **Cover upload:** `POST member.bilibili.com/x/vu/web/cover/up` uploads the 16:9 (`cover`) and optional 4:3 (`cover43`) images independently while `双比例同步改动` is unchecked (`req.cover` vs `req.cover43`).
- **Draft endpoints:**
  - `GET member.bilibili.com/x/vupre/web/draft/list?pn=1&ps=20` (lists drafts in the creator centre).
  - `POST member.bilibili.com/x/vupre/web/draft/add` and `POST member.bilibili.com/x/vupre/web/draft/update` (response `{code: 0}`; payload carries `title`, `cover`, `cover43`, `human_type2`, `tid`, `tag`, `topic_id`, `creation_statement: {"id": 1}` for `含AI生成内容` or `{"id": -1}` for `内容无需标注`, `desc`, `videos[]`).
  - Note the creator centre's web draft list UI lives at `/platform/upload-manager/article?group=draft&page=1` and opens a draft for editing at `/platform/upload/video/frame?type=draft&draftId=<id>`; the legacy `x/web/draft/list` returns `artlist: null`.

### Partitions

- **On the web:** the submit page no longer lets you choose a second-level partition. bilibili predicts it from the frames, title and tags.
- **Through biliup:** the app endpoint still takes `tid`, but bilibili may reassign it. Check after publishing.

**Old ids for `--tid`** (from memory, still accepted by the ranking API; unverified for uploads):

| Area | Partition | Id |
| --- | --- | --- |
| 游戏 | 单机游戏 | 17 |
| 游戏 | 网络游戏 | 65 |
| 游戏 | 手机游戏 | 172 |
| 游戏 | 电子竞技 | 171 |
| 知识 | 科学科普 | 201 |
| 知识 | 设计·创意 | 229 |
| 知识 | 校园学习 | 208 |
| 知识 | 职业职场 | 209 |
| 知识 | 野生技能协会 | 122 |
| 科技 | 计算机技术 | 231 |
| 科技 | 软件应用 | 230 |
| 科技 | 极客DIY | 233 |
| 生活 | 绘画 | 162 |

**New ids for `--tid-v2`:**

| Partition | Id | Sub-partitions |
| --- | --- | --- |
| 游戏 | 1008 | 单人RPG 2064, 单机主机类 2066, 模拟经营 2075, 休闲/小游戏 2077, 沙盒 2078, 其他游戏 2079 (none for game development) |
| 知识 | 1010 | 设计艺术 2091, 职场发展 2093, 科学科普 2094, 其他知识杂谈 2095 |
| 人工智能 | 1011 | AI学习 2096, AI资讯 2097, AI杂谈 2098 |
| 科技数码 | 1012 | 电脑 2099, 科技数码综合 2105 |
| 绘画 | 1006 | 绘画学习 2057 |

**Choosing a partition:** pick the closest ones from the tables above for the user's `directions` in `config.toml` (a suggestion; bilibili decides). Their own defaults, if they set any, are in `AGENTS.local.md`. For example, a programming tutorial: `tid` 231, `tid_v2` 2099.

## Endpoints the scripts use

### Requests

- **Pacing:** one request at least 1.2 s after the last (`bili_common.MIN_GAP`).
- **User-Agent:** a desktop browser's.
- **Referer:** `https://www.bilibili.com/`, or `https://member.bilibili.com/` for member.bilibili.com.

### Signed in (cookie file)

| Endpoint | Gives |
| --- | --- |
| `api.bilibili.com/x/web-interface/nav` | `data.isLogin`, `mid`, `uname`, `wbi_img.{img_url,sub_url}` (code -101 = not signed in) |
| `member.bilibili.com/x/web/archives?status=pubed&pn&ps&order=senddate` | `data.page.count`; `data.arc_audits[].Archive.{bvid,title,ptime,duration}` and `.stat.{view,like,coin,favorite,share,reply,danmaku}` (the stat names are verified on a sibling endpoint, not on this one: if missing, the script falls back to `view`) |
| `member.bilibili.com/x/web/index/stat` | `total_fans`, `incr_fans`, `total_click`, `incr_click`, `inc_like`, `inc_coin`, `inc_fav`, `inc_share`, `incr_reply`, `incr_dm` (yesterday's increments; updated around noon) |
| `member.bilibili.com/x/web/data/archive_diagnose/compare?size=N` | `data.list[].{bvid,title,pubtime,stat,hour_stat}`; the rates are in `stat` (verified 2026-11-27), percent × 100 (222 = 2.22%): `tm_rate` cover click-through (`tm_fan_rate` fans, `tm_viewer_rate` others), `crash_rate` early exit, `full_play_ratio`, `interact_rate`, `play_trans_fan_rate`, each with `*_med` = the median of similar videos; `total_new_attention_cnt`, `unfollow` are counts; fields named in `stat.not_ready_field` are not computed yet (new videos); **`tm_rate` and its medians change from call to call** (one video, five calls within minutes on 2026-11-27: 1.16%–4.95%) while `crash_rate`, `full_play_ratio` and the counts stay put: read the click-through as a trend over the daily snapshots, never from one value |

**Comments** (`tools/bili_comments.py`, verified 2026-11-27):

| Endpoint | Gives |
| --- | --- |
| `GET api.bilibili.com/x/v2/reply/up/fulllist?order=1&filter=-1&type=1&bvid=&pn&ps=50&charge_plus_filter=false` (Referer `https://member.bilibili.com/`) | the creator centre's 评论管理 list: every comment on every one of the user's videos, thread replies and the user's own replies included, newest first (`order=1`), no overlap between pages. `data.page.{num,size,total}`; `data.list[].{rpid, oid, type, root, parent, ctime, bvid, title (the video's), member.{mid (a string), uname}, content.message, root_info, parent_info (each with mid, member, content.message; null on a top-level comment), folder, invisible}`; no follower count. `fetch` reads it back to the last run, `check` finds the user's answers in it (`parent` = the comment). Verified 2026-11-29: ps=50 accepted |
| `GET api.bilibili.com/x/v2/reply/reply?oid&type&root&ps=20&pn` | a thread's replies: `data.page.count`; `data.replies[].{rpid, parent, mid, ctime, content.message}`; `data.root.up_action.reply` (whether the uploader replied in the thread). `send` reads it to look at a sent reply as a visitor (`reply_visibility`). Verified 2026-11-27 on threads up to 14 replies (one page); the order across pages (assumed oldest first) and paging past page 1 are not verified yet |
| `POST api.bilibili.com/x/v2/reply/add` (form) | `oid`, `type`, `root`, `parent`, `message`, `plat=1`, `csrf` (= the `bili_jct` cookie); answers `data.rpid` |
| `POST api.bilibili.com/x/v2/reply/action` (form) | like a comment: `oid`, `type`, `rpid`, `action=1` (0 = take the like back, never used), `csrf`; answers code 0. Verified 2026-11-28 on a reply inside a thread: afterwards `x/v2/reply/reply` shows that reply with `like` +1, `action: 1` (the signed-in user's like), `up_action.like: true` and `card_label[].text_content` "UP主觉得很赞" (public). What a second like on the same comment returns is not verified; `send` never likes an item twice |
| `POST api.bilibili.com/x/v2/reply/top` (form) | pin a comment on the user's own video: `oid` (aid), `type=1`, `rpid`, `action=1` (0 = unpin), `csrf`. `bili_promo.py` posts a top-level comment with `x/v2/reply/add` (no `root`/`parent`), unpins the old pin, pins the new one. Verified 2026-11-28 on three videos: afterwards `x/v2/reply?type=1&oid=<aid>&sort=2` has the new rpid in `data.upper.top` |
| `GET api.bilibili.com/x/v2/reply?type=1&oid=<aid>&sort=2&pn=1&ps=1` | `data.upper.top` = the uploader's pinned comment (`rpid`, `content.message`), null when none. Visibility, as the scripts read it signed out (a fresh `Client()` with buvid): a comment's `invisible: true` = hidden, `folder.is_folded: true` = folded, absent from a signed-out listing = 看不到 (e.g. visible only to its author). `content.jump_url` has a key per BV number that became a link. Verified 2026-11-28 against a signed-out headless Chrome: the three pins showed, BV numbers as title links, netdisk/GitHub URLs as plain text |
| `GET member.bilibili.com/x/vupre/web/archive/view?bvid=` | the creator centre's full settings of one of the user's videos: `data.archive` (title, tid, tag, desc, desc_v2, copyright, `creation_statement` {id, content} and `neutral_mark` = the AI declaration, topic_id, recreate, dtime, state/state_desc…), `data.videos[]` (cid, **filename**, title), `data.in_season`, `subtitle`, `reply`, `watermark`. Verified 2026-11-28 (also works on scheduled `-40` videos, verified 2026-12-18) |
| `GET api.bilibili.com/x/v2/dm/subtitle/lan/search/cid?type=1&oid=<cid>&need_dubbing=false` | subtitles attached to one video part (`cid`): `data.lans[]` with `lan` (`zh` for manual Chinese, `zh-CN` for platform auto-generated), `lan_doc`, `lan_type` (1 = manual, 2 = platform auto), `subtitle` (or `subtitles[0]` when `subtitle` is `null` on scheduled `-40` videos) carrying `{id_str, subtitle_type (0=manual, 1=auto), mid, status (1=draft, 2=in review, 5=published, 7=ready for scheduled release), mtime}`. Verified 2026-12-18 |
| `GET api.bilibili.com/x/v2/dm/subtitle/search/author/list?pn=1&ps=20` | the uploader's submitted subtitle history (`data.subtitles[]` with `bvid`, `oid`, `lan`, `status`, `is_sign`, `reject_comment`). Verified 2026-12-18 |
| `POST api.bilibili.com/x/v2/dm/subtitle/draft/save` (form, Referer `https://www.bilibili.com/`) | uploads or saves a closed-caption subtitle (`tools/bili_subtitle.py`): `type=1`, `aid`, `oid` (`cid`), `lan` (e.g. `zh`), `data` (BCC JSON: `{font_size: 0.4, font_color: "#FFFFFF", background_alpha: 0.5, background_color: "#9C27B0", stroke: "none", body: [{from, to, location: 2, content}]}`), `submit` (`"true"` / `"false"`), `sign` (`"true"` / `"false"`), `csrf`. Verified 2026-12-18 |
| `POST member.bilibili.com/x/vu/web/edit?t=<ms>&csrf=` (JSON) | edits a published video. The body the edit page sends (captured 2026-11-28): aid, title, tid, human_type2, tag, desc, copyright, cover, cover43, ai_cover, ab_cover_info, is_ab_cover, `creation_statement` {id} (1 = 含AI生成内容, -1 = none), recreate, dynamic, interactive, is_360, is_only_self, lossless_music, dolby, mission_id, topic_id, topic_detail, topic_grey, space_hidden, subtitle {open, lan}, watermark {state}, videos[] {filename, title, desc, cid}, handle_staff, new_web_edit=1, web_os=3; no season field (the collection stays). The third-party docs' field list differs (e.g. no creation_statement), so `bili_edit.py` never builds this body: it captures the page's own request in a signed-in headless Chrome, aborts it, swaps `desc`, sends it. Answers `{aid, bvid}`; the video goes to state -6 "修改内容待审核…" (still public, old text) and back to 0 "开放浏览" when passed — the three edits on 2026-11-28 passed the same day, every other setting unchanged |

- **Why not the message centre's feed:** `x/msgfeed/reply` ("回复我的") merges several comments on one video into one item (`is_multi: 1`, `counts: 8`) and shows only the latest, so comments went missing (found 2026-11-29 by comparing each video's comments). Comments on dynamics are only in that feed, not in the list above.
- **Reply target:**
  - On a top-level comment (`root` 0 in the list): `root = parent = rpid`.
  - Inside a thread: `root` = the list's `root`, `parent = rpid`.
- **Not reached:** comments on dynamics (`type=1` is videos). `member.bilibili.com/x/web/replies` (the old creator centre list) answered `data: null`.
- **`biliup comments <BV>` / `biliup reply <BV> <rpid> <msg> --execute`:** exist, but `reply` takes no root or parent, so the script posts itself.

**Not used yet** (fields undocumented):

- `x/web/data/pandect?type=1..8` (30-day trends)
- `x/web/data/playsource`
- `x/web/data/base`
- `x/web/data/v2/fans/stat/graph?type=fan|unfollow&period=`

### Public

| Endpoint | Gives |
| --- | --- |
| `x/relation/stat?vmid=` | `data.follower` |
| `x/web-interface/view?bvid=` | `data.stat.*`, `pubdate`, `tid_v2`, `tname_v2`, `desc` |
| `x/web-interface/popular?pn&ps` | `data.list[]` with `stat`, `owner.name`, `tnamev2`, `rcmd_reason.content` |
| `x/web-interface/ranking/v2?rid=<tid_v2>&type=all&web_location=333.934` | up to 100 videos plus `score`; needs a `buvid3` cookie or returns -352 |
| `s.search.bilibili.com/main/hotword` | `list[].{keyword,show_name,heat_score}` (no `data` wrapper) |
| `x/web-interface/wbi/search/type?search_type=video&keyword&order=pubdate\|click&page` | `data.result[]` with `play`, `like`, `favorites`, `pubdate`, `tag`, `typename`; titles carry `<em class="keyword">`; needs a WBI signature (without one: only `v_voucher`) and `buvid3` |
| `x/frontend/finger/spi` | `data.b_3` / `b_4` (buvid3 / buvid4) |
| `x/web-interface/popular/series/one?number=N` (每周必看) | returns -352 even with buvid; not used |

**Seen on 2026-11-27:**

- Anonymous keyword search (buvid3 from `finger/spi`, WBI signed) returned only `v_voucher`. Signed in it works, so `bili_trends.py` searches with the cookie file and skips the searches, saying so, when blocked anyway.
- `wbi/search/type` accepts `pubtime_begin_s` / `pubtime_end_s` (unix seconds): `order=click` within a 30-day window gives the month's most watched videos.
- The 人工智能 (1011) ranking listed videos about 620 days old: treat it as stale.

**Ranking rids:** 1008 / 1010 / 1011 / 1012 (new ids) match their partitions best. Old 4 works for games; 36 and 188 mix other topics in.

**WBI** (`bili_common.sign_wbi`):

1. `img_key` and `sub_key` are the file names (without extension) of `nav`'s `wbi_img` URLs.
2. `mixin = (img_key + sub_key)` reordered by `MIXIN_TAB`, first 32 characters.
3. Add `wts` (unix seconds) to the parameters, sort them by key, and remove `!'()*` from the values.
4. `urlencode(…, quote_via=quote)`, so a space becomes `%20`.
5. `w_rid = md5(query + mixin)`.

## Errors and risk control

| Answer | Meaning |
| --- | --- |
| `-101` | not signed in or expired (`renew`, then a new QR login) |
| `-352`, `-412`, HTTP 412 | risk control |
| `data.v_voucher` only | a missing or wrong WBI signature |

- On risk control, wait minutes, not seconds. The scripts stop with one line and do not retry.
- If an endpoint changes shape, look at the mirrors above and adjust `tools/` and its tests.
