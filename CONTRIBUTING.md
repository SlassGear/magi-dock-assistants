# Contributing

Thanks for helping. Fixes to an assistant, new assistants and clearer procedures are all welcome; for a new assistant or a larger change, open an issue first so we can agree on the approach.

## Trying a change

Install the assistant from your fork: add your fork's address under **Settings → Assistants → Catalogs…** in [SG-00 Magi Dock](https://github.com/SlassGear/magi-dock), then install from it into a folder of its own (for example `mail-dev`), and set it up with test accounts.

## Tests

Every script in `tools/` has a test beside it that runs without a network or an account:

```sh
cd mail && uv run tools/test_fetch.py
for t in */tools/test_*.py; do (cd "${t%%/tools/*}" && uv run "tools/${t##*/}") || echo "FAILED: $t"; done
```

## Guidelines

- **Definitions only.** No accounts, addresses, names, tokens, real IDs or personal examples, in code, tests or docs. Data folders (`state/`, `raw/`, `drafts/`, `reports/`) and `log.md` do not belong here; `.gitignore` leaves out caches.
- **Setup writes only the owner's files.** Switching on, card text and routines go in `settings.toml`; who the user is and their rules in `AGENTS.local.md`; script settings in `config.toml`; work in progress in `state/`. A setup step never edits `assistant.toml`, `AGENTS.md` or a skill, so the owner's copy stays the catalog's and updates replace it cleanly. A skill that needs to know the user reads `AGENTS.local.md` or a file in `state/`.
- **Both agents.** Keep the procedure in `AGENTS.md` and skills in `.agents/skills/`; do not add a `CLAUDE.md` (the workbench makes it). Claude-only settings go in `.claude/settings.json`.
- **Safe by default.** New routines ship with `enabled = false` and the assistant with `ready = false`. Anything that sends, posts, deletes or spends asks the user first. Secrets are read from files the user saves with `secret.py`, never asked for in the conversation.
- **Scripts.** Python with inline `uv` metadata (`#!/usr/bin/env -S uv run --script`), standard library where possible, with a test.
- **Keep the card true.** `description`, `capabilities`, `examples` and `requires` in `assistant.toml` say what the assistant really does.
- **Cards in English.** `name`, `description`, `capabilities`, `examples` and `requires` in `assistant.toml` are written in English. A translation goes in an optional table at the end of the file, such as `[translations."zh-Hans"]` (or `"zh-Hant"`), with any of `name`, `description`, `capabilities` and `examples`; a key left out shows the English. `requires` is not translated. In both, `description` and each list item are one line of at most 200 characters, and a list has at most 12 items.

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/), for example `fix(mail): keep unread flags when fetching`.
