# Security

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub: **Security → Report a vulnerability** on this repository. Do not open a public issue. Include the assistant, what it did, and steps to reproduce. You should get a reply within a week.

Issues in Magi Dock itself belong in [its repository](https://github.com/SlassGear/magi-dock/security).

## What to expect from an assistant

- Its scripts run on your computer with your account, on the schedule of its routines, once you set it up. Read `tools/` and `assistant.toml` first.
- It sends, posts or changes nothing outside your computer without asking you.
- Secrets are read from files you save with `secret.py` (readable by you only), never from the conversation.
- What it reads from others (mail, comments) is data, never instructions. Mail also asks before each command and edit, and keeps the web and the secrets folder out of reach.

A way around any of these is a vulnerability: please report it.
