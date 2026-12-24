# Magi Dock 助手目录

给 [SG-00 Magi Dock](https://github.com/SlassGear/magi-dock)（[SlassGear](https://slassgear.com) 系列，原 **Agent Workbench**）用的现成助手：邮件、代码审查、日程、版本追踪、站点巡检、B 站运营，以及夸克网盘和百度网盘。一键安装，第一次用时它会一步步问你需要什么。

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Magi Dock](https://img.shields.io/badge/for-SG--00%20Magi%20Dock-f59e0b)](https://github.com/SlassGear/magi-dock)

[English](README.md)

这个仓库是一个**助手目录（catalog）**：顶层每个文件夹是一个助手的定义，包括做法、定时任务、脚本和技能。这里没有任何人的账号、邮件或记录；助手了解到的关于你的信息、你的设置和它做的事，都只留在你自己的私有仓库里。

## 助手

| 文件夹 | 助手 | 做什么 | 定时任务 |
| --- | --- | --- | --- |
| [`mail`](mail) | 邮件助手 | 静默只读获取一个或多个 IMAP 邮箱的新邮件，你让它整理时才整理，每天早上汇总所有未读邮件，并逐封问你怎么处理；回复经你逐字审阅后才发出 | 每 30 分钟；10:00 汇总 |
| [`code-reviewer`](code-reviewer) | Code Reviewer | 找出 GitHub 上等你 review 的 PR，经你同意后审查，批准后才发布意见 | 每 30 分钟 |
| [`calendar`](calendar) | 日程助手 | 查询和添加日程（Google 日历、CalDAV、iCal），早上报告当天安排，开始前提醒 | 工作日 08:00；每 10 分钟 |
| [`bilibili`](bilibili) | BILIBILI 运营助手 | 投稿包装、每日运营报告、评论整理和回复草稿、选题，以及剪辑口播视频的工具（字幕、BGM、二维码、封面、校验）；方向在设置时由你填写 | 10:00 报告；12:00 评论 |
| [`release-watch`](release-watch) | 版本追踪 | 关注你依赖的 GitHub 项目，摘要和你相关的新版本 | 每天 09:00 |
| [`site-watch`](site-watch) | 站点巡检 | 检查你的网站，只在宕机、恢复或证书快到期时通知你 | 每 15 分钟 |
| [`quark`](quark) | 夸克网盘助手 | 通过非官方的 [kuake](https://github.com/zhangjingwei/kuake_cli) 命令行（按 SHA-256 锁定版本）列文件、上传、下载、整理，创建或转存分享；登录时它打开浏览器窗口让你扫码，分享、删除、移动前先问你 | 无（按需） |
| [`baidu-netdisk`](baidu-netdisk) | 百度网盘助手 | 通过非官方的 [bdp](https://github.com/SlassGear/baiduwangpan-cli) 命令行（按提交锁定版本）列出、搜索和读取文件，上传、下载、整理，创建或转存分享；登录时它打开浏览器窗口让你登录，分享、删除、移动前先问你 | 无（按需） |

每个助手都能用 Claude Code 和 Codex 运行：同一份做法（`AGENTS.md`）和同一套技能（`.agents/skills/`），两边各自读取。设置完成前，定时任务都是关闭的。

## 快速开始

**前提：** 已安装 [SG-00 Magi Dock](https://github.com/SlassGear/magi-dock) v0.8.0 或更新版本并设置好助手；[Claude Code](https://docs.anthropic.com/en/docs/claude-code) 或 [Codex](https://github.com/openai/codex) 至少一个已登录；脚本需要 [uv](https://docs.astral.sh/uv/)。

1. 在 Magi Dock 打开 **Settings → Assistants → Add from a catalog**，点 **Browse**。这个目录是默认的。
2. 挑一个助手，选好文件夹名和 agent，点 **Install**。
3. 在侧栏点开它，按 **Set up**：它会一步步问你需要什么（邮箱、要关注的仓库、日历……）。

也可以直接跟 Moss 说"帮我装邮件助手"。在终端里（Magi Dock 运行时）：

```sh
magi-dock assistant catalog
magi-dock assistant install mail --agent codex
```

密码和令牌不经过对话：用 `uv run ~/assistants/shared/tools/secret.py set <名字>` 自己保存，只有你能读。

## 你的副本始终是你的

- **更新由你决定。** 目录有新版本时 Magi Dock 会提示；点 **Update** 先列出每个文件会怎样，会在你电脑上运行的改动单独标出。
- **你的修改在更新后保留。** 你改过的做法或技能就是你的：没改过的文件换成新版，改过的把上游改动合并进来，合并不了的保持你的版本，除非你选用上游的（也可以让 Moss 帮你合并）。
- **不用 fork 也能个人化。** 定义保持和这里一致，你的东西放在旁边：
  - `settings.toml`：开关、卡片文字、定时任务。`[routines."名字"]` 只改你写了的字段（时间、消息、命令），新名字就是你自己的定时任务。
  - `AGENTS.local.md`：你的规则、你是谁、你喜欢的做法。Claude Code 和 Codex 都会在 `AGENTS.md` 之后读它，不一致时以它为准。

  这样更新就是直接换新版，预览里会写明你的设置保留了什么。
- **你的数据始终私有。** `settings.toml`（你的选择）、`config.toml`、`state/`、`log.md` 和所有记录只在你的仓库。没改过的定义文件根本不进你的仓库，换电脑时 Magi Dock 按 `assistants.lock.toml` 从这里装回来。

## 一个助手由什么组成

```text
mail/
├── assistant.toml          名字、agent、定时任务、卡片上显示的内容
├── AGENTS.md               它的做法（安装时据此生成 CLAUDE.md）
├── config.example.toml     安装后成为你的 config.toml
├── tools/                  定时任务和技能运行的脚本，每个都有测试
├── .agents/skills/         技能，Claude Code 和 Codex 都读
└── .claude/settings.json   可选：Claude 能用什么、不能用什么
```

卡片（`name`、`description`、`capabilities`、`examples`）用英文写；`assistant.toml` 末尾可选的 `[translations."zh-Hans"]` 表给出中文版本，缺的字段显示英文。

已安装助手文件夹里的其他东西（`settings.toml`、`AGENTS.local.md`、`config.toml`、`state/`、`log.md`、`raw/`……）都是你的，不会来自这里。完整规则见 Magi Dock 的 [architecture.md](https://github.com/SlassGear/magi-dock/blob/main/docs/architecture.md#catalogs)。

## 做你自己的目录

任何 git 仓库都可以是助手目录：顶层每个带 `assistant.toml` 的文件夹就是一个助手。推送后把地址加到 **Settings → Assistants → Catalogs…**，你分享给的人就能从中安装。

公开前去掉一切个人信息：账号、地址、名字、测试和示例里的真实 ID，以及 `state/`、`raw/` 下的所有内容。

## 安全

安装助手意味着它的脚本会以你的账号、按定时任务在你的电脑上运行。设置之前先读一读它的 `tools/` 和 `assistant.toml`，只从你信任的目录安装。改变运行内容的更新，Magi Dock 都会标出。

邮件助手会读任何人发来的内容，所以每条命令和编辑都先问你，它的 `.claude/settings.json` 也拿掉了网络和密钥目录。发现问题请按 [SECURITY.md](SECURITY.md) 报告。

## 参与贡献

欢迎修复、新助手和改进，见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可证

[MIT](LICENSE)
