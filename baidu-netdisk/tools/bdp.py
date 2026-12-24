#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# ///
"""Run the pinned bdp CLI (Baidu Netdisk, 百度网盘) for this assistant.

  uv run tools/bdp.py install        fetch the pinned commit into bin/, install
                                     its locked dependencies and its engine
  uv run tools/bdp.py <bdp args>     run bdp; add --json for structured output

Guards:
- bdp comes only from the repository and commit in config.toml ([bdp], else the
  one in config.example.toml), never from npm; a checkout at another commit or
  with changed files is not run;
- the engine (BaiduPCS-Go) is fetched by bdp's own install script, which checks
  the SHA-256 pinned in that commit;
- logins and tokens are never passed on the command line or taken from the
  environment: `login` runs bare and the user signs in in the browser window;
- `serve`, `config --show-secrets` and other settings than webTransport and
  maxBytes are refused, and so are options that write a file at any path;
- uploads take one regular file outside hidden, credential and system
  locations; downloads go only to a folder outside those (default
  raw/downloads/). bdp's own checks still apply after these.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
HOME = Path.home()
DEFAULT_DOWNLOADS = HERE / "raw" / "downloads"

COMMANDS = {
    "ls", "search", "cat", "head", "tail", "grep", "peek", "preview", "du", "quota",
    "get", "put", "mkdir", "mv", "cp", "rename", "rm", "recycle", "organize", "dedup",
    "share", "shared", "transfer", "offline", "index", "ask",
    "groups", "gshares", "gls", "gtree", "gsearch", "gdownload",
    "login", "whoami", "doctor", "config", "profile", "cache", "error", "help",
}
SECRET_OPTIONS = {"--bduss", "--stoken", "--token", "--show-secrets"}
FILE_OPTIONS = {"--json-file", "--token-file", "--db", "--save-partial"}
OUTPUT_OPTIONS = {"-o", "--output"}
SETTABLE = {"webTransport", "maxBytes"}
# Dropped from bdp's environment: logins, another engine or its checksum, and
# what makes node load other code.
DROPPED_ENV = {"BDP_BDUSS", "BDP_STOKEN", "BDP_COOKIE", "BAIDUPCS_CMD", "NODE_OPTIONS", "NODE_PATH"}

SENSITIVE_NAMES = {
    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "credentials.json", "credentials",
    "known_hosts", "authorized_keys", "cookies.sqlite", "key4.db", "logins.json",
}
SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".kdbx", ".gpg", ".asc"}


def sensitive_roots() -> list[Path]:
    roots = [Path(p) for p in ("/etc", "/proc", "/sys", "/dev", "/root", "/boot", "/var", "/run")]
    roots += [HOME / ".config", HOME / ".local", HOME / ".var"]
    for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "BDP_CONFIG_DIR", "BDP_HOME", "BAIDUPCS_GO_CONFIG_DIR"):
        if os.environ.get(var):
            roots.append(Path(os.environ[var]).expanduser().resolve())
    return roots


def sensitive_reason(local: str) -> str | None:
    """Why a local path must not be read or written, or None."""
    p = Path(local).expanduser().resolve()
    for root in sensitive_roots():
        if p == root or root in p.parents:
            return f"{root} is a system or credential location"
    for part in p.parts:
        if part.startswith("."):
            return f"{part} is a hidden file or folder"
    if p.name.lower() in SENSITIVE_NAMES or p.suffix.lower() in SENSITIVE_SUFFIXES:
        return f"{p.name} looks like a credential file"
    return None


def load_config(base: Path = HERE) -> dict:
    """[bdp] of config.toml, else of the catalog's config.example.toml."""
    for name in ("config.toml", "config.example.toml"):
        try:
            with open(base / name, "rb") as f:
                cfg = tomllib.load(f).get("bdp")
        except FileNotFoundError:
            continue
        if cfg:
            break
    else:
        raise SystemExit("bdp.py: no [bdp] in config.toml or config.example.toml")
    if not re.fullmatch(r"[0-9a-f]{40}", cfg.get("commit", "")):
        raise SystemExit("bdp.py: [bdp] commit must be a full 40-character commit id")
    if not cfg.get("repo", "").startswith("https://"):
        raise SystemExit("bdp.py: [bdp] repo must be an https:// address")
    return cfg


def child_env() -> dict:
    return {k: v for k, v in os.environ.items()
            if k.upper() not in DROPPED_ENV and not k.upper().startswith("BDP_PCS_SHA256") and "DEBUG" not in k.upper()}


def node_ok(version: str) -> bool:
    """bdp needs Node 22.16+ (22.x) or 24+: earlier ones and 23.x lack SQLite's FTS5."""
    m = re.match(r"v?(\d+)\.(\d+)", version.strip())
    if not m:
        return False
    major, minor = int(m[1]), int(m[2])
    return major >= 24 or (major == 22 and minor >= 16)


def tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise SystemExit(f"bdp.py: {name} is not installed; Baidu Netdisk needs git, curl and Node.js 22.16+ (22.x) or 24+")
    return path


def find_node() -> str:
    node = tool("node")
    version = subprocess.run([node, "--version"], capture_output=True, text=True, env=child_env()).stdout.strip()
    if not node_ok(version):
        raise SystemExit(f"bdp.py: Node.js {version or '?'} is too old or unsupported; bdp needs 22.16+ (22.x) or 24+")
    return node


def engine(checkout: Path) -> Path:
    return checkout / ("BaiduPCS-Go.exe" if os.name == "nt" else "BaiduPCS-Go")


def git(checkout: Path, *args: str) -> str:
    r = subprocess.run([tool("git"), "-C", str(checkout), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise SystemExit(f"bdp.py: git {args[0]} failed: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


def problem(checkout: Path, commit: str) -> str | None:
    """Why the checkout is not the pinned, installed bdp, or None."""
    if not (checkout / ".git").exists():
        return "not installed"
    head = git(checkout, "rev-parse", "HEAD")
    if head != commit:
        return f"at commit {head[:8]}, pinned {commit[:8]}"
    if git(checkout, "status", "--porcelain", "--untracked-files=no"):
        return "its files were changed"
    if not (checkout / "node_modules" / "ws").is_dir():
        return "its dependencies are missing"
    if not engine(checkout).is_file():
        return "its engine BaiduPCS-Go is missing"
    return None


def install(cfg: dict, base: Path = HERE) -> Path:
    checkout = base / cfg["dir"]
    if problem(checkout, cfg["commit"]) is None:
        return checkout
    tool("curl")
    node, npm = find_node(), tool("npm")
    checkout.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=checkout.parent, prefix=".bdp-"))
    try:
        git(tmp, "init", "--quiet")
        git(tmp, "remote", "add", "origin", cfg["repo"])
        git(tmp, "fetch", "--quiet", "--depth", "1", "origin", cfg["commit"])
        git(tmp, "checkout", "--quiet", "--detach", "FETCH_HEAD")
        head = git(tmp, "rev-parse", "HEAD")
        if head != cfg["commit"]:
            raise SystemExit(f"bdp.py: fetched {head}, expected {cfg['commit']}; not installed")
        # Dependencies come from the lock file without running their scripts;
        # then bdp's own script fetches the engine and checks its SHA-256.
        for step in ([npm, "ci", "--omit=dev", "--ignore-scripts", "--no-audit", "--no-fund"],
                     [node, "scripts/postinstall.js"]):
            if subprocess.run(step, cwd=tmp, env=child_env(), stdin=subprocess.DEVNULL, stdout=sys.stderr).returncode:
                raise SystemExit(f"bdp.py: {Path(step[0]).name} {step[1]} failed; not installed")
        why = problem(tmp, cfg["commit"])
        if why:
            raise SystemExit(f"bdp.py: installation is incomplete ({why}); see the messages above")
        if checkout.exists():
            shutil.rmtree(checkout)
        tmp.replace(checkout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return checkout


def upload_source(local: str) -> tuple[str | None, str | None]:
    reason = sensitive_reason(local)
    if reason:
        return None, f"refusing to upload {local}: {reason}"
    path = Path(local).expanduser().resolve()
    if not path.is_file():
        return None, f"{local} is not a regular file (upload one file per call)"
    return str(path), None


def download_folder(args: list[str]) -> tuple[list[str] | None, str | None]:
    """Resolve and check every -o; add the default folder when there is none."""
    out = list(args)
    at = [i for i, a in enumerate(out) if a in OUTPUT_OPTIONS]
    if not at:
        out += ["-o", str(DEFAULT_DOWNLOADS)]
        at = [len(out) - 2]
    for i in at:
        if i + 1 >= len(out) or out[i + 1].startswith("-"):
            return None, f"{out[i]} needs a folder"
        dest = Path(out[i + 1]).expanduser().resolve()
        reason = sensitive_reason(str(dest))
        if reason:
            return None, f"refusing to download into {dest}: {reason}"
        if dest.exists() and not dest.is_dir():
            return None, f"{dest} exists and is not a folder; download into a folder"
        out[i + 1] = str(dest)
    return out, None


def prepare(args: list[str]) -> tuple[list[str] | None, str | None]:
    """Return (arguments to pass to bdp, None) or (None, why refused)."""
    cmd, rest = args[0], args[1:]
    if cmd not in COMMANDS:
        return None, f"{cmd!r} is not run here; the command comes first, then its options (see `help --json`)"
    names = {a.split("=", 1)[0] for a in rest}
    if names & SECRET_OPTIONS:
        return None, "logins and tokens are never passed or shown here; the user signs in with `login` in the browser window"
    if names & FILE_OPTIONS:
        return None, f"{', '.join(sorted(names & FILE_OPTIONS))} is not allowed; read the result from stdout"
    if "--" in rest and cmd not in {"search", "grep", "error"}:
        return None, "`--` is not allowed here"
    if cmd == "login" and [a for a in rest if a != "--json"]:
        return None, "usage: login [--json]"
    if cmd == "config" and rest not in ([], ["--json"]):
        if len(rest) not in (3, 4) or rest[0] != "--set" or rest[1] not in SETTABLE or rest[3:] not in ([], ["--json"]):
            return None, "only `config`, `config --set webTransport <mode>` and `config --set maxBytes <n>` run here"
    if cmd == "put":
        if len(rest) < 2 or rest[0].startswith("-") or rest[1].startswith("-"):
            return None, "usage: put <file> <remote path> [--dry-run] [--json]"
        local, why = upload_source(rest[0])
        return (None, why) if why else (["put", local, *rest[1:]], None)
    if cmd == "shared":
        if rest and rest[0].startswith("-"):
            return None, "usage: shared <action> … (the action comes first)"
        if rest[:1] == ["put"]:
            if len(rest) < 3 or rest[1].startswith("-") or rest[2].startswith("-"):
                return None, "usage: shared put <file> <shared folder> [--dry-run] [--yes] [--json]"
            local, why = upload_source(rest[1])
            return (None, why) if why else (["shared", "put", local, *rest[2:]], None)
    if cmd in ("get", "gdownload") or (cmd == "shared" and rest[:1] == ["get"]):
        return download_folder(args)
    return list(args), None


def main(argv: list[str]) -> int:
    if argv[:1] == ["install"]:
        cfg = load_config()
        checkout = install(cfg)
        print(f"bdp ready at {checkout.relative_to(HERE)} ({cfg['repo']} @ {cfg['commit'][:8]})")
        return 0
    if not argv:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    args, refused = prepare(argv)
    if refused:
        print(f"bdp.py: {refused}", file=sys.stderr)
        return 2
    cfg = load_config()
    checkout = HERE / cfg["dir"]
    why = problem(checkout, cfg["commit"])
    if why:
        print(f"bdp.py: bdp is not ready ({why}); run `uv run tools/bdp.py install`", file=sys.stderr)
        return 1
    return subprocess.run([find_node(), str(checkout / "bin" / "bdp.js"), *args],
                          env=child_env(), stdin=subprocess.DEVNULL).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
