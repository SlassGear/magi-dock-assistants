# Magi Dock Assistants

Ready-made assistants for [SG-00 Magi Dock](https://github.com/SlassGear/magi-dock) (part of [SlassGear](https://slassgear.com), formerly **Agent Workbench**): mail, code review, calendar, release and site watching, a Bilibili channel helper, Quark Drive, and Baidu Netdisk. Install one in a click; it asks what it needs the first time you use it.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Magi Dock](https://img.shields.io/badge/for-SG--00%20Magi%20Dock-f59e0b)](https://github.com/SlassGear/magi-dock)

[简体中文](README.zh-CN.md)

This repository is a **catalog**: each top-level folder is one assistant's definition, its procedure, routines, scripts and skills. It holds no one's accounts, mail or records. What an assistant learns about you, its settings and its work stay in your own private repository.

## Assistants

| Folder | Assistant | What it does | Routines |
| --- | --- | --- | --- |
| [`mail`](mail) | Mail | Quietly fetches new mail from one or more IMAP mailboxes read-only; it sorts when you ask, and each morning sums up all unread mail, asking what to do with each message. Replies go out only after you approve them word for word. | every 30 min; a summary at 10:00 |
| [`code-reviewer`](code-reviewer) | Code Reviewer | Finds GitHub pull requests waiting for your review, reviews them when you agree, and posts comments only after you approve them. | every 30 min |
| [`calendar`](calendar) | Calendar | Looks up and adds events (Google Calendar, CalDAV, iCal), reports the day's agenda in the morning and reminds you before things start. | weekday agenda at 08:00; every 10 min |
| [`bilibili`](bilibili) | Bilibili | Upload packaging, a daily channel report, comment sorting with reply drafts, topic ideas, and tools to cut a narrated video (subtitles, music, QR codes, covers, checks); directions are set up by you. | report at 10:00; comments at 12:00 |
| [`release-watch`](release-watch) | Release watch | Watches the GitHub projects you depend on and summarizes the releases that matter to you. | daily at 09:00 |
| [`site-watch`](site-watch) | Site watch | Checks your websites and tells you only when one goes down, comes back, or its certificate is about to expire. | every 15 min |
| [`quark`](quark) | Quark Drive | Lists, uploads, downloads and organises files on Quark Drive (夸克网盘), and creates or saves share links, through the unofficial [kuake](https://github.com/zhangjingwei/kuake_cli) CLI pinned by SHA-256. You sign in by scanning a QR code in a browser window it opens; shares, deletes and moves wait for your approval. | none (on request) |
| [`baidu-netdisk`](baidu-netdisk) | Baidu Netdisk | Lists, searches and reads files on Baidu Netdisk (百度网盘), uploads, downloads and organises them, and creates or saves share links, through the unofficial [bdp](https://github.com/SlassGear/baiduwangpan-cli) CLI pinned by commit. You sign in in a browser window it opens; shares, deletes and moves wait for your approval. | none (on request) |

Each works with Claude Code and Codex: one procedure (`AGENTS.md`) and one set of skills (`.agents/skills/`) that both read. Routines stay off until you finish setting the assistant up.

## Quick start

**Requirements:** [SG-00 Magi Dock](https://github.com/SlassGear/magi-dock) v0.8.0 or later with its assistants set up, the [Claude Code](https://docs.anthropic.com/en/docs/claude-code) and/or [Codex](https://github.com/openai/codex) CLI logged in, and [uv](https://docs.astral.sh/uv/) for the scripts.

1. In Magi Dock, open **Settings → Assistants → Add from a catalog** and click **Browse**. This catalog is the default.
2. Pick an assistant, choose its folder name and agent, and click **Install**.
3. Open it in the sidebar and click **Set up**. It asks for what it needs (a mailbox, the repositories to watch, a calendar…), one step at a time.

Or ask Moss: *"install the mail assistant"*. From a terminal, with Magi Dock running:

```sh
magi-dock assistant catalog
magi-dock assistant install mail --agent codex
```

Passwords and tokens never go through the conversation: you save them yourself with `uv run ~/assistants/shared/tools/secret.py set <name>`, readable by you only.

## Your copy stays yours

- **Updates are your call.** When this catalog has a newer version, Magi Dock says so; **Update** shows first what each file would do, with anything that runs on your computer marked.
- **Your changes survive updates.** Change an assistant's procedure or a skill and the change is yours: files you did not change take the new version, files you changed get the update merged in, and what does not merge stays as you have it unless you choose otherwise (or ask Moss to merge it).
- **Make it yours without forking it.** Keep the definition as it is here and put your own touches beside it:
  - `settings.toml`: switches, card text, and routines. `[routines."<name>"]` changes only the keys you set of a routine here (another time, message or command); a new name is a routine of your own.
  - `AGENTS.local.md`: your rules, who you are, how you like things done. Claude Code and Codex both read it after `AGENTS.md`, and it wins where they differ.

  Updates then simply replace the definition, and the preview says what your settings keep over them.
- **Your data stays private.** `settings.toml` (your choices), `config.toml`, `state/`, `log.md` and every record live only in your repository. Definition files you did not change are not committed there at all; on another computer Magi Dock installs them again from `assistants.lock.toml`.

## What an assistant is

```text
mail/
├── assistant.toml          name, agent, routines, what its card shows
├── AGENTS.md               its procedure (CLAUDE.md is made from it on install)
├── config.example.toml     becomes your config.toml
├── tools/                  scripts its routines and skills run, each with tests
├── .agents/skills/         its skills, read by Claude Code and Codex
└── .claude/settings.json   optional: what Claude may and may not use
```

The card (`name`, `description`, `capabilities`, `examples`) is written in English; an optional `[translations."zh-Hans"]` table at the end of `assistant.toml` gives it in another language.

Everything else in an installed assistant's folder (`settings.toml`, `AGENTS.local.md`, `config.toml`, `state/`, `log.md`, `raw/`, …) is yours and never comes from here. The full catalog architecture is documented in Magi Dock's [architecture.md](https://github.com/SlassGear/magi-dock/blob/main/docs/architecture.md#catalogs).

## Make your own catalog

Any git repository is a catalog: every top-level folder with an `assistant.toml` is an assistant. Push one, add its address under **Settings → Assistants → Catalogs…**, and anyone you share it with can install from it.

Before you publish, take out everything personal: accounts, addresses, names, real IDs in tests and examples, and anything under `state/` or `raw/`.

## Security

Installing an assistant runs its scripts on your computer, with your account, on the schedule its routines set. Read an assistant's `tools/` and `assistant.toml` before you set it up, and install only from catalogs you trust. Magi Dock marks every update that changes what runs.

Mail, which reads messages from anyone, asks before each command and edit, and its `.claude/settings.json` takes away the web and the secrets folder. See [SECURITY.md](SECURITY.md) to report a problem.

## Contributing

Fixes, new assistants and improvements are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
