#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Keep the vendored copy of an upstream skill in step with its source.

    uv run tools/skill_upstream.py            # check: print what is new, or nothing
    uv run tools/skill_upstream.py update     # fetch the newest version and pin it

The pin is .agents/skills/review-axes/upstream/source.toml: the repository,
the path of the upstream file, the commit it was taken from and the sha256 of
the copy. `check` asks GitHub (through `gh`) for the newest commit that touched
that path and prints one line per new commit; nothing new prints nothing, so
the routine that runs it wakes nobody. `update` writes the newest file and
license next to the pin, updates the pin and prints a unified diff. It refuses
when the vendored copy was edited by hand (its sha256 no longer matches), so
an update never overwrites local edits: adapt in review-axes/SKILL.md instead.
It only reads GitHub.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
UPSTREAM = HERE / ".agents" / "skills" / "review-axes" / "upstream"
PIN = UPSTREAM / "source.toml"
COPY = "code-review.md"
LICENSE = "LICENSE"
SHA = re.compile(r"^[0-9a-f]{40}$")


def gh(*args: str) -> str:
    """Runs gh and returns what it printed; stops with its error."""
    try:
        done = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        raise SystemExit("gh is not installed: https://cli.github.com")
    if done.returncode != 0:
        raise SystemExit(f"gh {args[0]}: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def load_pin(path: Path = PIN) -> dict:
    import tomllib

    with open(path, "rb") as f:
        pin = tomllib.load(f)
    for key in ("repo", "path", "commit", "sha256"):
        if not pin.get(key):
            raise SystemExit(f"{path.name}: `{key}` is missing")
    return pin


def write_pin(pin: dict, path: Path = PIN) -> None:
    # Written by hand: no TOML writer in the standard library, and the keys are fixed.
    lines = [
        "# Where upstream/code-review.md comes from. Written by tools/skill_upstream.py update;",
        "# do not edit the copy by hand (adapt in ../SKILL.md instead).",
    ]
    for key in ("repo", "branch", "path", "license", "commit", "sha256", "updated"):
        if pin.get(key):
            lines.append(f'{key} = {json.dumps(str(pin[key]))}')
    path.write_text("\n".join(lines) + "\n")


def commits_since(pin: dict, run=gh) -> list[dict]:
    """Commits on the branch that touched the pinned path, newest first, back to the pin."""
    branch = pin.get("branch", "main")
    out = run("api", f"repos/{pin['repo']}/commits?sha={branch}&path={pin['path']}&per_page=30")
    new = []
    for c in json.loads(out):
        if c["sha"] == pin["commit"]:
            return new
        new.append({"sha": c["sha"], "date": c["commit"]["committer"]["date"][:10],
                    "subject": c["commit"]["message"].splitlines()[0]})
    if new:
        # The pin is older than the last 30 changes, or not on the branch: still report.
        new[-1]["subject"] += " (pinned commit not found in the last 30)"
    return new


def raw(pin: dict, path: str, ref: str, run=gh) -> str:
    return run("api", "-H", "Accept: application/vnd.github.raw",
               f"repos/{pin['repo']}/contents/{path}?ref={ref}")


def check(pin: dict, run=gh) -> list[str]:
    return [f"- {pin['repo']} {pin['path']}: {c['sha'][:7]} {c['date']} {c['subject']}"
            for c in commits_since(pin, run)]


def update(pin: dict, today: str, run=gh, folder: Path = UPSTREAM) -> str:
    """Pins the newest version; returns the diff ('' when already current)."""
    copy = folder / COPY
    old = copy.read_text() if copy.exists() else ""
    if old and sha256(old) != pin["sha256"]:
        raise SystemExit(f"{COPY} was edited by hand (sha256 differs from the pin): "
                         "restore it with git, or adapt in review-axes/SKILL.md")
    new_commits = commits_since(pin, run)
    if not new_commits:
        return ""
    head = new_commits[0]["sha"]
    if not SHA.match(head):
        raise SystemExit(f"unexpected commit id from GitHub: {head!r}")
    text = raw(pin, pin["path"], head, run)
    lic = raw(pin, pin.get("license", "LICENSE"), head, run)
    copy.write_text(text)
    (folder / LICENSE).write_text(lic)
    pin = {**pin, "commit": head, "sha256": sha256(text), "updated": today}
    write_pin(pin, folder / PIN.name)
    return "".join(difflib.unified_diff(
        old.splitlines(keepends=True), text.splitlines(keepends=True),
        f"a/{COPY}", f"b/{COPY}"))


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "check"
    pin = load_pin()
    if cmd == "check":
        lines = check(pin)
        if lines:
            print("\n".join(lines))
        return 0
    if cmd == "update":
        import datetime

        before = pin["commit"]
        diff = update(pin, datetime.date.today().isoformat())
        if not diff:
            after = load_pin()["commit"]
            print("" if after == before else f"pinned {after[:7]} (file unchanged)")
            return 0
        print(f"{pin['repo']} {pin['path']}: {before[:7]} -> {load_pin()['commit'][:7]}\n")
        print(diff, end="")
        return 0
    print(__doc__.strip().splitlines()[0], file=sys.stderr)
    print("usage: skill_upstream.py [check|update]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
