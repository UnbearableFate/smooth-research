"""Subscription usage of the Claude Code and Codex hosts, and when a host is low.

Both hosts run on subscriptions with a 5-hour and a weekly window. Codex writes its windows into its session
logs ($CODEX_HOME/sessions/**/rollout-*.jsonl, token_count events); Claude Code gives them only to a status line
command, so the Claude sessions rl starts (and the coordinator's, through the project's
.claude/settings.local.json) run `rl usage statusline`, which keeps the latest reading in
<rl home>/usage/claude.json. The reading of a host is its newest by the time it was taken (not by which log file
was written last); one older than STALE_MINUTES is stale. A stale or missing reading never makes a host low, but
it is shown as such (rl agent list); a window whose reset time has passed with no reading since is shown as reset,
with no reading yet, and is not low.

A host is low when one of its windows has usage.switch_left_percent (10) or less left. Then a session opened
afterwards takes the first entry of its role on another host (sessions.choose_entry); an open session keeps its
model (2026-11-27 design 3.3). pi reports no windows.
"""

from __future__ import annotations

import json
import os
import shlex
import time
from datetime import datetime, timezone
from pathlib import Path

from .adapters import codex_home
from .project import usage_percent
from .util import RLError, atomic_write, now_utc, parse_time

HOSTS = ("claude", "codex")
WINDOW_NAMES = {300: "5h", 10080: "week"}
TAIL_BYTES = 2 << 20  # the end of a Codex session log that is searched for its last reading
LOGS_SEARCHED = 5  # Codex session logs written last; the newest reading among them counts
STALE_MINUTES = 15  # a reading older than this does not make a host low
OURS = "usage statusline"  # how rl's status line command is recognized in a settings file


def home() -> Path:
    """rl's own data directory, as the plugin's bin/rl names it."""
    if os.environ.get("SMOOTH_RESEARCH_HOME"):
        return Path(os.environ["SMOOTH_RESEARCH_HOME"]).expanduser()
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "smooth-research"


def claude_cache() -> Path:
    return home() / "usage" / "claude.json"


def codex_sessions() -> Path:
    return codex_home() / "sessions"


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _window(name: str, used, resets_at) -> dict | None:
    if not _number(used):
        return None
    return {"name": name, "used": float(used), "resets_at": resets_at if _number(resets_at) else None}


def claude_windows(rate_limits) -> list[dict]:
    """The windows in Claude Code's status line input: rate_limits.five_hour and .seven_day."""
    out = []
    for key, name in (("five_hour", "5h"), ("seven_day", "week")):
        w = rate_limits.get(key) if isinstance(rate_limits, dict) else None
        found = _window(name, w.get("used_percentage"), w.get("resets_at")) if isinstance(w, dict) else None
        out += [found] if found else []
    return out


def codex_windows(rate_limits) -> list[dict]:
    """The windows of a Codex token_count event: rate_limits.primary and .secondary."""
    out = []
    for key in ("primary", "secondary"):
        w = rate_limits.get(key) if isinstance(rate_limits, dict) else None
        if not isinstance(w, dict):
            continue
        minutes = w.get("window_minutes")
        name = WINDOW_NAMES.get(minutes) or (f"{minutes / 60:g}h" if _number(minutes) else key)
        found = _window(name, w.get("used_percent"), w.get("resets_at"))
        out += [found] if found else []
    return out


def left(window: dict, now: float | None = None) -> float:
    """Percent left in a window; one whose reset time has passed is unused again (for deciding what is low; it is
    shown as reset, with no reading since)."""
    if reset_passed(window, now):
        return 100.0
    return max(0.0, 100.0 - window["used"])


def reset_passed(window: dict, now: float | None = None) -> bool:
    reset = window.get("resets_at")
    return bool(reset and reset <= (time.time() if now is None else now))


# -- readings -------------------------------------------------------------------------------------------------


def statusline(raw: str, keep: bool = True) -> str:
    """Claude Code's status line: keep the reading of its windows for rl (not with keep=False: rl --read-only)
    and show the model and what is left. It never fails (a status line that errors shows nothing)."""
    try:
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    windows = claude_windows(data.get("rate_limits"))
    held = reading("claude")
    if keep and windows and not (held and held["windows"] == windows and _minutes_since(held["at"]) < 1):
        try:  # the status line runs after every message: an unchanged reading is written once a minute
            atomic_write(claude_cache(), json.dumps({"at": now_utc(), "windows": windows}).encode("utf-8"))
        except OSError:
            pass
    model = data.get("model") if isinstance(data.get("model"), dict) else {}
    parts = [str(model.get("display_name") or "")] + [f"{w['name']} {left(w):.0f}% left" for w in windows]
    return " · ".join(p for p in parts if p)


def statusline_setting(rl: str) -> dict:
    """The statusLine setting that runs rl's status line command."""
    return {"type": "command", "command": f"{shlex.quote(rl)} {OURS}"}


def reading(host: str) -> dict | None:
    """The latest reading of a host's windows, {"at", "windows", "source"}, or None."""
    if host == "codex":
        return _codex_reading()
    if host != "claude":
        return None
    try:
        data = json.loads(claude_cache().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    given = data.get("windows") if isinstance(data, dict) else None
    windows = [w for w in given or [] if isinstance(w, dict) and _number(w.get("used")) and w.get("name")]
    return {"at": data.get("at"), "windows": windows, "source": "the Claude status line"} if windows else None


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _codex_reading() -> dict | None:
    """The newest rate limits Codex logged, by the time of the event: the last reading of each of the session logs
    written last is compared (a log written later may hold an older reading, and a session that runs across
    midnight keeps writing to the day it started in)."""
    logs = sorted(codex_sessions().glob("*/*/*/rollout-*.jsonl"), key=_mtime, reverse=True)
    found = [r for r in (_last_reading(path) for path in logs[:LOGS_SEARCHED]) if r]
    return max(found, key=lambda r: _epoch(r["at"]), default=None)


def _last_reading(path: Path) -> dict | None:
    try:
        with open(path, "rb") as log:
            size = log.seek(0, os.SEEK_END)
            log.seek(max(0, size - TAIL_BYTES))
            lines = log.read().split(b"\n")[1 if size > TAIL_BYTES else 0:]  # the first may be cut
    except OSError:
        return None
    for line in reversed(lines):
        if b'"token_count"' not in line or b'"rate_limits"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        payload = event.get("payload") if isinstance(event, dict) else None
        windows = codex_windows(payload.get("rate_limits")) if isinstance(payload, dict) else []
        if windows:
            return {"at": event.get("timestamp"), "windows": windows, "source": str(path)}
    return None


def _epoch(at: str | None) -> float:
    try:
        return parse_time(at).timestamp()
    except RLError:
        return 0.0


# -- low hosts ------------------------------------------------------------------------------------------------


def hosts(store) -> dict[str, dict]:
    """Every host's reading, the percent left at which its sessions hand over, and why it is low (None when it
    is not): the narrowest window at or below that percent."""
    now, out = time.time(), {}
    for host in HOSTS:
        found = reading(host)
        limit = usage_percent(store.project.config, "switch_left_percent")
        stale = bool(found) and _minutes_since(found["at"]) > STALE_MINUTES
        short = [] if stale else [w for w in (found or {}).get("windows", []) if left(w, now) <= limit]
        low = None
        if short:
            w = min(short, key=lambda x: left(x, now))  # the narrowest; of equal ones the first listed
            rest = left(w, now)
            low = {"host": host, "window": w["name"], "left": rest, "resets_at": w.get("resets_at"),
                   "key": f"{host} {w['name']} {w.get('resets_at')}",
                   "reason": f"the {host} subscription has {rest:.0f}% of its {w['name']} window left (its sessions "
                             f"hand over at {limit:g}%)"}
        out[host] = {"reading": found, "limit": limit, "low": low, "stale": stale}
    return out


def low_hosts(store) -> dict[str, dict]:
    """The hosts whose researcher and reviewer sessions hand over now, with why."""
    return {host: info["low"] for host, info in hosts(store).items() if info["low"]}


def _minutes_since(at: str | None) -> float:
    try:
        return (datetime.now(timezone.utc) - parse_time(at)).total_seconds() / 60
    except RLError:
        return float("inf")
