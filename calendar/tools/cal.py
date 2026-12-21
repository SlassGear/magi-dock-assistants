#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["icalendar>=6", "recurring-ical-events>=3", "caldav>=1.4"]
# ///
"""The calendar assistant's calendar: agenda, add, upcoming, check, auth.

Backends (config.toml next to tools/, or --config PATH, `backend`):
  google  Google Calendar's API, signed in once with `cal.py auth`
  caldav  any CalDAV server: iCloud, Fastmail, Nextcloud, or the account
          the system calendar syncs with
  ics     a calendar's private iCal address or a .ics file (read only)

Secrets are read from ~/.config/assistant/secrets/, readable by you only.
Times are this computer's local time. `upcoming` remembers what it has
announced in raw/calendar/ next to the config file.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets as tokens
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
import warnings
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SECRETS = Path.home() / ".config" / "assistant" / "secrets"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/calendar.events"
GOOGLE_API = "https://www.googleapis.com/calendar/v3/calendars/"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"


@dataclass
class Event:
    id: str
    title: str
    start: datetime
    end: datetime  # exclusive; for all-day events the next day's midnight
    all_day: bool = False
    location: str = ""
    link: str = ""  # video call (Meet, Zoom …), shown so it can be opened from the agenda


def extras(e: Event, sep: str) -> str:
    """Place and call link after the title; a link that is also the place is said once."""
    parts = [x for x in (e.location, e.link if e.link != e.location else "") if x]
    return "".join(f"{sep}{x}" for x in parts)


# --- time ---


def local(dt: datetime) -> datetime:
    """dt as an aware local time (naive times are taken as local)."""
    return dt.astimezone()


def midnight(d: date) -> datetime:
    """The local start of day d (its UTC offset is that day's, across DST)."""
    return local(datetime.combine(d, time()))


def as_event_time(v) -> tuple[datetime, bool]:
    """An iCalendar DTSTART/DTEND value: (local datetime, all day)."""
    if isinstance(v, datetime):
        return local(v), False
    return midnight(v), True


def parse_day(s: str, today: date) -> date:
    """'today', 'tomorrow' or 'YYYY-MM-DD'."""
    s = s.strip().lower()
    if s == "today":
        return today
    if s == "tomorrow":
        return today + timedelta(days=1)
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise SystemExit(f"day {s!r}: today, tomorrow or YYYY-MM-DD") from None


def parse_when(s: str, now: datetime) -> datetime:
    """'2026-11-20 14:00', '2026-11-20T14:00', '14:00' (today), 'tomorrow 9:30'."""
    s = s.strip().lower()
    day = now.date()
    if s.startswith("tomorrow"):
        day, s = day + timedelta(days=1), s[len("tomorrow"):].strip()
    elif s.startswith("today"):
        s = s[len("today"):].strip()
    m = re.fullmatch(r"(?:(\d{4}-\d\d-\d\d)[ t])?(\d{1,2}):(\d\d)", s)
    if m:
        try:
            d = date.fromisoformat(m.group(1)) if m.group(1) else day
            return local(datetime.combine(d, time(int(m.group(2)), int(m.group(3)))))
        except ValueError:
            pass
    raise SystemExit(f"time {s!r}: like 2026-11-20 14:00, 14:00 or tomorrow 9:30")


def parse_duration(s: str) -> timedelta:
    """'90m', '1h', '1h30m', '2d'."""
    text = re.sub(r"\s+", "", s.strip().lower())
    parts = re.findall(r"(\d+)([dhm])", text)
    if not parts or "".join(n + u for n, u in parts) != text:
        raise SystemExit(f"duration {s!r}: like 30m, 1h, 1h30m or 2d")
    unit = {"d": timedelta(days=1), "h": timedelta(hours=1), "m": timedelta(minutes=1)}
    return sum((int(n) * unit[u] for n, u in parts), timedelta())


def day_range(day: str, days: int, now: datetime) -> tuple[datetime, datetime]:
    d = parse_day(day, now.date())
    return midnight(d), midnight(d + timedelta(days=max(days, 1)))


# --- output ---


def overlaps(e: Event, start: datetime, end: datetime) -> bool:
    """Whether e takes up time in [start, end); a zero-length event counts at its start."""
    if e.end <= e.start:
        return start <= e.start < end
    return e.start < end and e.end > start


def format_agenda(events: list[Event], start: datetime, end: datetime) -> str:
    """Events by local day from start to end; one spanning days is under each day."""
    lines = []
    d = start.date()
    while midnight(d) < end:
        day_start, day_end = midnight(d), midnight(d + timedelta(days=1))
        todays = [e for e in events if overlaps(e, max(day_start, start), min(day_end, end))]
        if todays:
            lines.append(day_start.strftime("%a %Y-%m-%d"))
        for e in sorted(todays, key=lambda e: (not e.all_day, e.start, e.end, e.title)):
            note = ""
            if e.all_day:
                when = "all day"
                total = (e.end.date() - e.start.date()).days
                if total > 1:
                    note = f" (day {(d - e.start.date()).days + 1} of {total})"
            else:
                # … marks a part on another day: 23:00–… then …–01:00.
                begin = f"{e.start:%H:%M}" if e.start >= day_start else "…"
                finish = f"{e.end:%H:%M}" if e.end <= day_end else "…"
                when = begin if e.end <= e.start else f"{begin}–{finish}"
            lines.append(f"  {when:<11}  {e.title}{note}{extras(e, ' · ')}")
        d += timedelta(days=1)
    return "\n".join(lines)


def upcoming(events: list[Event], now: datetime, within: timedelta, announced: dict) -> list[str]:
    """Events starting within the window not yet announced; marks them."""
    out = []
    for e in sorted(events, key=lambda e: e.start):
        if e.all_day or not (now <= e.start <= now + within):
            continue
        key = f"{e.id}@{e.start.isoformat()}"
        if key in announced:
            continue
        announced[key] = e.start.isoformat()
        minutes = max(int((e.start - now).total_seconds() // 60), 0)
        where = f" @ {e.location}" if e.location else ""
        if e.link and e.link != e.location:
            where += f" · {e.link}"
        span = f"{e.start:%H:%M}" + (f"–{e.end:%H:%M}" if e.end > e.start else "")
        out.append(f"In {minutes} min · {span} · {e.title}{where}")
    cut = now - timedelta(days=2)
    for k, v in list(announced.items()):
        if datetime.fromisoformat(v) < cut:
            del announced[k]
    return out


# --- secrets ---


def secret_path(name: str, folder: Path | None = None) -> Path:
    return (folder or SECRETS) / name


def read_secret(name: str, folder: Path | None = None) -> str:
    p = secret_path(name, folder)
    if not p.exists():
        raise SystemExit(f"missing secret: put it in {p} (chmod 600)")
    if os.name != "nt" and p.stat().st_mode & 0o077:
        raise SystemExit(f"{p} is readable by others: chmod 600 {p}")
    return p.read_text(encoding="utf-8").strip()


def write_secret(name: str, text: str, folder: Path | None = None) -> None:
    p = secret_path(name, folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    if os.name != "nt":
        os.chmod(p, 0o600)


# --- iCalendar (ics and caldav) ---


def from_component(comp) -> Event:
    start, all_day = as_event_time(comp.get("DTSTART").dt)
    if comp.get("DTEND") is not None:
        end, _ = as_event_time(comp.get("DTEND").dt)
    elif comp.get("DURATION") is not None:
        end = start + comp.get("DURATION").dt
    else:
        # RFC 5545: a date-only event without an end lasts the day; a timed one is a moment.
        end = midnight(start.date() + timedelta(days=1)) if all_day else start
    return Event(id=str(comp.get("UID", "")), title=str(comp.get("SUMMARY", "") or "(no title)"), start=start, end=end, all_day=all_day, location=str(comp.get("LOCATION", "") or ""), link=ical_link(comp))


def ical_link(comp) -> str:
    """Google's iCal export puts the Meet link in X-GOOGLE-CONFERENCE; RFC 7986 uses CONFERENCE."""
    for key in ("X-GOOGLE-CONFERENCE", "CONFERENCE"):
        v = comp.get(key)
        for one in v if isinstance(v, list) else [v]:
            if one is not None and str(one).startswith("http"):
                return str(one)
    return ""


def cancelled(comp) -> bool:
    return str(comp.get("STATUS", "")).upper() == "CANCELLED"


def ical_value(v: datetime | date) -> datetime | date:
    # UTC (…Z) needs no VTIMEZONE, which every server accepts; dates stay dates.
    return v.astimezone(timezone.utc) if isinstance(v, datetime) else v


def build_ics(title: str, start: datetime | date, end: datetime | date, location: str = "", note: str = "") -> tuple[str, str]:
    """A VCALENDAR with one event, and its UID. Dates (not datetimes) make an all-day event."""
    from icalendar import Calendar
    from icalendar import Event as VEvent

    uid = f"{uuid.uuid4()}@magi-dock"
    cal = Calendar()
    cal.add("prodid", "-//Magi Dock//calendar assistant//EN")
    cal.add("version", "2.0")
    ev = VEvent()
    ev.add("uid", uid)
    ev.add("dtstamp", datetime.now(timezone.utc))
    ev.add("dtstart", ical_value(start))
    ev.add("dtend", ical_value(end))
    ev.add("summary", title)
    if location:
        ev.add("location", location)
    if note:
        ev.add("description", note)
    cal.add_component(ev)
    return cal.to_ical().decode(), uid


URL = re.compile(r"^(https?|webcal)://", re.I)


class Ics:
    """A local .ics file (`ics_file`), or a private iCal address kept in a secret (`ics_secret`).

    A private address lets anyone read the calendar, so it is a credential:
    never in config.toml, never printed.
    """

    def __init__(self, cfg: dict, base: Path = HERE):
        if (cfg.get("ics_url") or "").strip():
            raise SystemExit("config.toml: remove ics_url; a private iCal address is a secret: save it in ~/.config/assistant/secrets/calendar-ics-url (see AGENTS.md)")
        self.file = (cfg.get("ics_file") or "").strip()
        if URL.match(self.file):
            raise SystemExit("config.toml: ics_file is for a file on this computer; an iCal address is a secret: save it in ~/.config/assistant/secrets/calendar-ics-url (see AGENTS.md)")
        self.secret = (cfg.get("ics_secret") or "calendar-ics-url").strip()
        self.base = base

    def read(self) -> bytes:
        if self.file:
            return (self.base / os.path.expanduser(self.file)).read_bytes()
        url = read_secret(self.secret)
        if not URL.match(url):
            raise SystemExit(f"{secret_path(self.secret)} should hold one address starting with https:// or webcal://")
        url = re.sub(r"^webcal://", "https://", url, flags=re.I)
        req = urllib.request.Request(url, headers={"User-Agent": "calendar-assistant"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except (OSError, ValueError) as e:
            # Only a status code or an error type: messages and reasons can quote the address.
            reason = getattr(e, "reason", None)
            why = getattr(e, "code", None) or type(reason if isinstance(reason, BaseException) else e).__name__
            raise SystemExit(f"could not fetch the iCal address in {secret_path(self.secret)}: {why}") from None

    def events(self, start: datetime, end: datetime) -> list[Event]:
        import recurring_ical_events
        from icalendar import Calendar

        cal = Calendar.from_ical(self.read())
        return [from_component(c) for c in recurring_ical_events.of(cal).between(start, end) if not cancelled(c)]

    def add(self, *a) -> str:
        raise SystemExit("this calendar is read only (an iCal address or file): add the event in the calendar app, or switch to google or caldav")

    def describe(self) -> str:
        return "ics, read only"


def display_name(c) -> str:
    """A CalDAV calendar's name; caldav 3 deprecates `.name` (still cached from the listing)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        return (c.name or "").strip()


def supports_events(c) -> bool:
    """Whether a CalDAV calendar takes events (iCloud lists Reminders lists too)."""
    try:
        comps = c.get_supported_components()
    except Exception:
        return True
    return not comps or "VEVENT" in comps


class CalDav:
    def __init__(self, cfg: dict, client=None):
        for key in ("caldav_url", "caldav_user"):
            if not cfg.get(key):
                raise SystemExit(f"config.toml: set {key}")
        parts = urllib.parse.urlsplit(cfg["caldav_url"].strip())
        if parts.username or parts.password or "@" in parts.netloc:
            raise SystemExit("config.toml: caldav_url must not hold a user or password; the user goes in caldav_user, the app password in ~/.config/assistant/secrets/ (see AGENTS.md)")
        if client is None:
            import caldav

            client = caldav.DAVClient(url=cfg["caldav_url"], username=cfg["caldav_user"], password=read_secret(cfg.get("caldav_secret") or "caldav-password"))
        self.calendars = client.principal().calendars()
        want = (cfg.get("calendar") or "").strip()
        if want:
            named = [c for c in self.calendars if display_name(c) == want]
            if not named:
                raise SystemExit(f"no calendar named {want!r}; there are: " + ", ".join(display_name(c) or "?" for c in self.calendars))
            self.cal = named[0]
        else:
            self.cal = next((c for c in self.calendars if supports_events(c)), None)
            if self.cal is None:
                raise SystemExit("the CalDAV account has no calendar for events")

    def events(self, start: datetime, end: datetime) -> list[Event]:
        found = self.cal.search(start=start, end=end, event=True, expand=True)
        comps = [o.icalendar_component for o in found]
        return [from_component(c) for c in comps if c.name == "VEVENT" and not cancelled(c)]

    def add(self, title, start, end, location="", note="") -> str:
        ics, uid = build_ics(title, start, end, location, note)
        self.cal.save_event(ics)
        return uid

    def describe(self) -> str:
        others = [display_name(c) or "?" for c in self.calendars if c is not self.cal]
        return f"caldav, calendar {display_name(self.cal) or '?'!r}" + (f"; others: {', '.join(others)}" if others else "")


def http_json(req: urllib.request.Request) -> dict:
    """The JSON answer, or the service's own error message (never the request)."""
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            err = json.load(e)
        except ValueError:
            err = {}
        detail = err.get("error")
        if isinstance(detail, dict):
            detail = detail.get("message")
        detail = err.get("error_description") or detail or e.reason
        raise SystemExit(f"{urllib.parse.urlsplit(req.full_url).netloc} said {e.code}: {detail}") from None


class Google:
    def __init__(self, cfg: dict):
        self.name = cfg.get("google_secret") or "google-calendar.json"
        self.calendar = (cfg.get("google_calendar") or "primary").strip()
        self._token = ""

    def secret(self) -> tuple[dict, dict]:
        """(the whole secret file, the OAuth client in it)."""
        data = json.loads(read_secret(self.name))
        if "web" in data and "installed" not in data:
            raise SystemExit("this OAuth client is a web application; make one of type Desktop app (see AGENTS.md)")
        return data, data.get("installed", data)

    def token(self) -> str:
        if self._token:
            return self._token
        data, c = self.secret()
        refresh = data.get("refresh_token") or c.get("refresh_token")
        if not refresh:
            raise SystemExit("not signed in to Google yet: run `uv run tools/cal.py auth` in a terminal")
        body = urllib.parse.urlencode({"client_id": c["client_id"], "client_secret": c["client_secret"], "refresh_token": refresh, "grant_type": "refresh_token"}).encode()
        try:
            self._token = http_json(urllib.request.Request(GOOGLE_TOKEN, data=body))["access_token"]
        except SystemExit as e:
            raise SystemExit(f"{e} (the sign-in may have expired or been removed: run `uv run tools/cal.py auth` again)") from None
        return self._token

    def call(self, method: str, path: str, query: dict | None = None, body: dict | None = None) -> dict:
        url = GOOGLE_API + urllib.parse.quote(self.calendar, safe="") + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, method=method, data=data, headers={"Authorization": "Bearer " + self.token(), "Content-Type": "application/json"})
        return http_json(req)

    def events(self, start: datetime, end: datetime) -> list[Event]:
        query = {"timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true", "orderBy": "startTime", "maxResults": "250"}
        items = []
        while True:
            data = self.call("GET", "/events", query)
            items += data.get("items", [])
            if not data.get("nextPageToken"):
                break
            query["pageToken"] = data["nextPageToken"]
        return [google_event(i) for i in items if i.get("status") != "cancelled"]

    def add(self, title, start, end, location="", note="") -> str:
        return self.call("POST", "/events", body=google_body(title, start, end, location, note))["id"]

    def describe(self) -> str:
        return f"google, calendar {self.calendar!r}"


def google_time(v: datetime | date) -> dict:
    return {"dateTime": v.isoformat()} if isinstance(v, datetime) else {"date": v.isoformat()}


def google_body(title, start, end, location="", note="") -> dict:
    body = {"summary": title, "start": google_time(start), "end": google_time(end)}
    if location:
        body["location"] = location
    if note:
        body["description"] = note
    return body


def google_event(item: dict) -> Event:
    def when(v: dict) -> tuple[datetime, bool]:
        if "dateTime" in v:
            return local(datetime.fromisoformat(v["dateTime"].replace("Z", "+00:00"))), False
        return midnight(date.fromisoformat(v["date"])), True

    start, all_day = when(item["start"])
    end, _ = when(item.get("end", item["start"]))
    return Event(id=item.get("id", ""), title=item.get("summary") or "(no title)", start=start, end=end, all_day=all_day, location=item.get("location", ""), link=google_link(item))


def google_link(item: dict) -> str:
    """The video entry only: phone entries carry the meeting PIN."""
    if item.get("hangoutLink"):
        return item["hangoutLink"]
    for ep in (item.get("conferenceData") or {}).get("entryPoints", []):
        if ep.get("entryPointType") == "video" and ep.get("uri"):
            return ep["uri"]
    return ""


def auth_answer(query: str, state: str) -> dict | None:
    """The sign-in's answer in a redirect's query: {"code": …} or {"error": …}; None if not ours."""
    q = urllib.parse.parse_qs(query)
    if q.get("state", [""])[0] != state:
        return None
    if "code" in q:
        return {"code": q["code"][0]}
    if "error" in q:
        return {"error": q["error"][0]}
    return None


def google_auth(cfg: dict) -> None:
    """Signs in to Google once: the installed-app flow with PKCE back to 127.0.0.1."""
    import http.server

    g = Google(cfg)
    data, c = g.secret()
    if not c.get("client_id") or not c.get("client_secret"):
        raise SystemExit(f"put your OAuth client (client_id, client_secret) in {secret_path(g.name)} first; see AGENTS.md")
    verifier = tokens.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = tokens.token_urlsafe(16)
    got: dict = {}
    done = threading.Event()

    def take(query: str) -> bool:
        answer = auth_answer(query, state)
        if answer and not done.is_set():
            got.update(answer)
            done.set()
        return bool(answer)

    class Back(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            ok = take(urllib.parse.urlsplit(self.path).query)
            self.send_response(200 if ok else 404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab and go back to the terminal." if ok else b"Not found.")

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Back)
    redirect = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def paste():
        # The browser on another device cannot reach 127.0.0.1 here: the user pastes the address it ended on.
        try:
            for line in sys.stdin:
                if take(urllib.parse.urlsplit(line.strip()).query) or done.is_set():
                    return
                print("That address has no sign-in answer; paste the whole address from the browser.", flush=True)
        except (OSError, ValueError):
            pass

    threading.Thread(target=paste, daemon=True).start()
    url = GOOGLE_AUTH + "?" + urllib.parse.urlencode({"client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": GOOGLE_SCOPE, "access_type": "offline", "prompt": "consent", "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    print(
        "Open this link in a browser and allow access:\n\n" + url + "\n\n"
        "On this computer the browser comes back here by itself. On another device the last page\n"
        "will not load: copy its whole address (http://127.0.0.1:…) and paste it here.\n"
        "Waiting up to 5 minutes…",
        flush=True,
    )
    done.wait(300)
    server.shutdown()
    if "code" not in got:
        raise SystemExit("no sign-in came back: " + got.get("error", "timed out"))
    body = urllib.parse.urlencode({"code": got["code"], "client_id": c["client_id"], "client_secret": c["client_secret"], "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier}).encode()
    answer = http_json(urllib.request.Request(GOOGLE_TOKEN, data=body))
    if not answer.get("refresh_token"):
        raise SystemExit("Google gave no refresh token; remove the app's access in your Google account and try again")
    data["refresh_token"] = answer["refresh_token"]
    write_secret(g.name, json.dumps(data, indent=1))
    print("Signed in. The sign-in is kept in " + str(secret_path(g.name)) + ".")


# --- commands ---


def load_config(path: Path) -> dict:
    import tomllib

    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        raise SystemExit(f"no config file at {path}") from None


def backend(cfg: dict, base: Path = HERE):
    kind = (cfg.get("backend") or "").strip()
    if kind == "google":
        return Google(cfg)
    if kind == "caldav":
        return CalDav(cfg)
    if kind == "ics":
        return Ics(cfg, base)
    if kind == "connector":
        raise SystemExit("this assistant uses the Google Calendar connector in its sessions; the script is not used")
    raise SystemExit("config.toml: set backend to google, caldav or ics (see AGENTS.md, Setting up)")


def event_times(args, now: datetime) -> tuple[datetime | date, datetime | date]:
    """add's start and end: datetimes, or dates (end exclusive) for an all-day event."""
    if args.all_day:
        start = parse_day(args.start, now.date())
        if args.end:
            end = parse_day(args.end, now.date()) + timedelta(days=1)  # --end is the last day
        else:
            length = parse_duration(args.length or "1d")
            if length.seconds or length.microseconds:
                raise SystemExit("an all-day event lasts whole days: --for 1d, 2d…")
            end = start + timedelta(days=length.days)
    else:
        start = parse_when(args.start, now)
        end = parse_when(args.end, now) if args.end else start + parse_duration(args.length or "1h")
    if end <= start:
        raise SystemExit("the end is not after the start")
    return start, end


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="cal.py", description="The calendar assistant's calendar.")
    p.add_argument("--config", type=Path, default=HERE / "config.toml", help="config file (default: config.toml next to tools/)")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("agenda", help="events by day, in local time")
    a.add_argument("--day", default="today", help="today, tomorrow or YYYY-MM-DD")
    a.add_argument("--days", type=int, default=1)
    a.add_argument("--quiet-empty", action="store_true", help="print nothing when there is nothing")
    n = sub.add_parser("add", help="add one event (ask the user first)")
    n.add_argument("--title", required=True)
    n.add_argument("--start", required=True, help="YYYY-MM-DD HH:MM, HH:MM, tomorrow HH:MM; with --all-day: YYYY-MM-DD, today, tomorrow")
    n.add_argument("--end", help="like --start; with --all-day the last day")
    n.add_argument("--for", dest="length", help="length: 30m, 1h30m (default 1h), all-day: 2d (default 1d)")
    n.add_argument("--all-day", action="store_true")
    n.add_argument("--location", default="")
    n.add_argument("--note", default="")
    u = sub.add_parser("upcoming", help="events starting soon, each said once")
    u.add_argument("--within", default="15m")
    sub.add_parser("check", help="whether the calendar can be reached")
    sub.add_parser("auth", help="sign in to Google once (in a terminal)")
    args = p.parse_args(argv)
    cfg_path = args.config.expanduser().resolve()
    cfg = load_config(cfg_path)
    now = datetime.now().astimezone()
    try:
        if args.cmd == "auth":
            google_auth(cfg)
            return 0
        if args.cmd == "add":
            start, end = event_times(args, now)  # before connecting: a typo fails fast
        cal = backend(cfg, cfg_path.parent)
        if args.cmd == "agenda":
            rng = day_range(args.day, args.days, now)
            text = format_agenda(cal.events(*rng), *rng)
            if text:
                print(text)
            elif not args.quiet_empty:
                print("Nothing on the calendar.")
        elif args.cmd == "add":
            uid = cal.add(args.title, start, end, args.location, args.note)
            if args.all_day:
                last = end - timedelta(days=1)
                span = f"{start:%a %Y-%m-%d}" + (f" to {last:%a %Y-%m-%d}" if last != start else "") + ", all day"
            else:
                span = f"{start:%a %Y-%m-%d %H:%M}–" + (f"{end:%H:%M}" if end.date() == start.date() else f"{end:%a %Y-%m-%d %H:%M}")
            print(f"Added: {span} · {args.title} (id {uid})")
        elif args.cmd == "upcoming":
            within = parse_duration(args.within)
            announced_file = cfg_path.parent / "raw" / "calendar" / "announced.json"
            try:
                announced = json.loads(announced_file.read_text())
            except (FileNotFoundError, ValueError):
                announced = {}
            lines = upcoming(cal.events(now, now + within), now, within, announced)
            announced_file.parent.mkdir(parents=True, exist_ok=True)
            announced_file.write_text(json.dumps(announced, indent=1))
            if lines:
                print("\n".join(lines))
        elif args.cmd == "check":
            events = cal.events(now, now + timedelta(days=7))
            print(f"Connected ({cal.describe()}): {len(events)} event{'s' if len(events) != 1 else ''} in the next 7 days.")
    except (SystemExit, KeyboardInterrupt):
        raise
    except Exception as e:
        # A short line for routines and the user; no traceback, no request data.
        print(f"cal.py {args.cmd}: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
