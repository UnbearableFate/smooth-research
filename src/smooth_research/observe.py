"""What the observer sees that no command can (design 2026-11-30 bugfix 010-012, 5): sessions stopped by their host's
usage limit, and the disks of this machine. Both are reports: they go to rl status and the research page, and a
session is reminded once of the work waiting on it when its limit has passed or a disk gets fuller. Each is kept in
its own state file with its own time, so a reader can tell an old observation (the observer stopped) from a fresh
one; nothing here writes research records except the reminder's notice events.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

from . import herdr, inbox, launch, sessions
from .project import agents_value
from .roles import TALKS_WITH_USER
from .store import Store
from .util import atomic_write, now_utc, parse_time

LIMITS = "observer-limits.json"  # session name -> {host, seen_since, resets_at, excerpt, zero, at}
HEALTH = "health.json"  # {at, disks: [{path, device, free_gb, percent, band}], load, cores, bands: {device: band}}


def _load(store: Store, name: str) -> dict:
    try:
        found = json.loads((store.project.state_dir / name).read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(store: Store, name: str, data: dict) -> None:
    try:
        atomic_write(store.project.state_dir / name, json.dumps(data, sort_keys=True).encode())
    except OSError:
        pass  # a report: the next beat writes it again


def _epoch(at) -> float:
    try:
        return parse_time(at).timestamp()
    except Exception:  # noqa: BLE001 -- a stamp that does not read is no time
        return 0.0


# -- usage limits (5.1) -------------------------------------------------------------------------------------------

def _zero_windows(host: str) -> tuple[list[str], float | None, str | None]:
    """The host's windows with nothing left in its latest reading, the latest of their resets, and the reading's
    time (the reading only estimates when a limit ends; it never says a session is stopped)."""
    from . import usage
    found = usage.reading(host) or {}
    zero = [w for w in found.get("windows") or [] if w.get("used", 0) >= 100]  # as read, whatever its reset says
    resets = [w["resets_at"] for w in zero if w.get("resets_at")]
    return [w["name"] for w in zero], (max(resets) if resets else None), found.get("at")


def _room_again(host: str, rec: dict) -> bool:
    """A reading newer than the episode's start shows room in every window that had none: the limit has passed
    even if the pane still shows its text."""
    from . import usage
    found = usage.reading(host) or {}
    if not rec.get("zero") or _epoch(found.get("at")) <= _epoch(rec.get("seen_since")):
        return False
    by_name = {w["name"]: w for w in found.get("windows") or []}
    return all(name in by_name and by_name[name]["used"] < 100 for name in rec["zero"])


def limits(store: Store, opened: list[dict], by_to: dict[str, list[inbox.Item]]) -> tuple[list[str], set[str]]:
    """One beat over the open sessions: which are stopped by a usage limit (the pane says so), and the end of an
    episode with one reminder of the work still waiting. Returns (what was done, the sessions stopped now: the
    observer types nothing else into them)."""
    state, out, stopped = _load(store, LIMITS), [], set()
    now = time.time()
    for s in opened:
        name, host = s["name"], s.get("host")
        if host not in launch.LIMITED or sessions.starting(s) or s.get("terminal"):
            continue
        pane, info = launch.bound(store, s)
        if info is None:
            continue
        status = info.get("agent_status") or "unknown"
        rec = state.get(name)
        if status == "working":
            if rec:  # someone woke it: the episode ended without us
                state.pop(name)
                out.append(f"{name}: working again after its usage limit")
            continue
        if status not in ("idle", "done", "unknown"):
            continue
        screen = herdr.read(pane)
        if not screen.strip():
            if rec:
                stopped.add(name)
            continue  # unknown: the last judgment stands
        text = launch.limited(host, screen)
        if text and rec and not (rec.get("resets_at") and now >= rec["resets_at"] and _room_again(host, rec)):
            rec.update(excerpt=text, at=now_utc())
            stopped.add(name)
            continue
        if text and not rec:
            zero, resets, _ = _zero_windows(host)
            state[name] = {"host": host, "seen_since": now_utc(), "resets_at": resets, "excerpt": text,
                           "zero": zero, "at": now_utc()}
            stopped.add(name)
            out.append(f"{name}: stopped by its usage limit ({text[:120]})")
            continue
        if not rec:
            continue
        state.pop(name)  # the limit's text is gone, the host shows it reset, or a reading shows room again
        out.append(_remind(store, s, pane, status, screen, by_to.get(name, [])))
    _save(store, LIMITS, state)
    return [o for o in out if o], stopped


def _remind(store: Store, s: dict, pane: str, status: str, screen: str, items: list[inbox.Item]) -> str:
    """Once at the end of an episode: the work still waiting on it (told or not), unless it has none, waits at a
    dialog, or the user talks to it."""
    name = s["name"]
    if not items:
        return f"{name}: its usage limit has passed; nothing waits on it"
    if status not in ("idle", "done") or launch.unseen(s.get("host"), screen):
        return f"{name}: its usage limit has passed; not reminded (it is {status} or at a dialog)"
    quiet = agents_value(store.project.config, "user_quiet_minutes")
    if name in TALKS_WITH_USER and sessions._minutes(s.get("last_user_at")) < quiet:
        return f"{name}: its usage limit has passed; not reminded (the user talks to it)"
    text = sessions.notice_text(items, " — your usage limit has passed: these still wait on you.")
    why = sessions.type_items(store, s, pane, items, text, tell=False, count=False)
    return f"{name}: its usage limit has passed; reminded of {len(items)} item(s)" if why is None else \
        f"{name}: its usage limit has passed; not reminded ({why})"


def limit_lines(store: Store, items: list[inbox.Item] | None = None) -> list[str]:
    """For rl status and the page: the sessions the observer saw stopped by a usage limit. An observation older
    than three beats is shown as unknown (the observer may have stopped)."""
    state = _load(store, LIMITS)
    if not state:
        return []
    old = 3 * agents_value(store.project.config, "beat_seconds")
    out = []
    for name, rec in sorted(state.items()):
        waiting = len([i for i in items or [] if i.to == name])
        resets = rec.get("resets_at")
        when = time.strftime("%H:%M", time.localtime(resets)) if resets else "unknown"
        fresh = time.time() - _epoch(rec.get("at")) <= old
        out.append(f"  {name}: seen limited since {(rec.get('seen_since') or '?')[11:16]} UTC, expected back "
                   f"{when}, {waiting} item(s) waiting" + ("" if fresh else
                                                           " (unknown now: the observer has not looked since "
                                                           f"{(rec.get('at') or '?')[11:16]} UTC)"))
    return out


# -- host health (5.2) --------------------------------------------------------------------------------------------

def _existing(path: Path) -> Path:
    for p in (path, *path.parents):
        if p.exists():
            return p
    return Path("/")


def _band(free_gb: float, percent: float, min_gb: float, min_percent: float) -> int:
    """0 (fine) to 3: below the minimum, half of it, a quarter of it; by space and by share, the higher of both."""
    def one(value: float, floor: float) -> int:
        return 3 if value < floor / 4 else 2 if value < floor / 2 else 1 if value < floor else 0
    return max(one(free_gb, min_gb), one(percent, min_percent))


def disks(store: Store) -> list[dict]:
    """The filesystems this machine's research uses: /, the temporary directory, the project, the task worktrees,
    the records and the artifacts; one entry per device, each checked on its own."""
    project = store.project
    paths = [Path("/"), Path(os.environ.get("TMPDIR") or "/tmp"), project.root, project.worktrees_dir,
             project.state_dir, project.research_root / "artifacts"]
    config = project.config
    min_gb, min_percent = agents_value(config, "disk_min_gb"), agents_value(config, "disk_min_percent")
    seen, out = set(), []
    for p in paths:
        try:
            where = _existing(p)
            dev = where.stat().st_dev
            if dev in seen:
                continue
            seen.add(dev)
            use = shutil.disk_usage(where)
        except OSError:
            continue
        free_gb, percent = use.free / 1e9, 100.0 * use.free / use.total if use.total else 0.0
        out.append({"path": str(where), "device": str(dev), "free_gb": round(free_gb, 1),
                    "percent": round(percent, 1), "band": _band(free_gb, percent, min_gb, min_percent)})
    return out


def health(store: Store, opened: list[dict], by_to: dict[str, list[inbox.Item]], stopped: set[str]) -> list[str]:
    """Every agents.health_minutes: the disks and the load, kept in health.json; when a disk enters a higher band
    the coordinator is reminded once (typed when it is idle; outside the count of notices)."""
    old = _load(store, HEALTH)
    every = agents_value(store.project.config, "health_minutes") * 60
    if time.time() - _epoch(old.get("at")) < every:
        return []
    found = disks(store)
    try:
        load = os.getloadavg()[0]
    except OSError:
        load = None
    before = old.get("bands") or {}
    bands = {d["device"]: d["band"] for d in found}
    worse = [d for d in found if d["band"] > int(before.get(d["device"], 0))]
    _save(store, HEALTH, {"at": now_utc(), "disks": found, "load": load, "cores": os.cpu_count(), "bands": bands})
    if not worse:
        return []
    line = "low disk: " + "; ".join(_disk(d) for d in worse)
    coord = next((s for s in opened if s["name"] == "coordinator" and not s.get("terminal")), None)
    if coord is None or "coordinator" in stopped:
        return [line + " (the coordinator is not open to be told)"]
    pane, info = launch.bound(store, coord)
    if info is None or (info.get("agent_status") or "") not in ("idle", "done"):
        return [line + " (the coordinator is busy; rl status shows it)"]
    if sessions._minutes(coord.get("last_user_at")) < agents_value(store.project.config, "user_quiet_minutes"):
        return [line + " (the user talks to the coordinator; rl status shows it)"]
    why = sessions.type_items(store, coord, pane, [], f"[rl observer] {line}. Free space before jobs fail (rl "
                              "status shows the disks).", tell=False, count=False)
    return [line + (" (told the coordinator)" if why is None else f" (not told: {why})")]


def _disk(d: dict) -> str:
    return f"{d['path']} {d['free_gb']:g} GB ({d['percent']:g}%)"


def health_line(store: Store) -> str | None:
    """For rl status and the page: one line from the last sample, unknown when it is older than health_minutes
    and two beats."""
    found = _load(store, HEALTH)
    if not found.get("at"):
        return None
    config = store.project.config
    old = agents_value(config, "health_minutes") * 60 + 2 * agents_value(config, "beat_seconds")
    at = found["at"][11:16]
    if time.time() - _epoch(found["at"]) > old:
        return f"host: unknown (the last sample is from {at} UTC; the observer samples it)"
    low = [d for d in found.get("disks") or [] if d.get("band")]
    disk = "disk ok" if not low else "low: " + "; ".join(_disk(d) for d in low)
    load = found.get("load")
    cores = found.get("cores")
    return f"host: {disk}" + (f"; load {load:.1f} / {cores} cores" if load is not None else "") + f" (at {at} UTC)"
