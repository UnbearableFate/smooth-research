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

LIMITS = "observer-limits.json"  # session name -> {host, seen_since, resets_at, excerpt, zero, at, session: its record's id}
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


def _exhausted_since(host: str, at: str | None) -> bool:
    """A reading newer than at (when a limit was seen to pass) has a window with nothing left: a new limit."""
    from . import usage
    found = usage.reading(host) or {}
    return bool(at) and _epoch(found.get("at")) > _epoch(at) and any(
        w.get("used", 0) >= 100 for w in found.get("windows") or [])


def _room_again(host: str, rec: dict) -> bool:
    """A reading newer than the episode's start shows room in every window that had none: the limit has passed
    even if the pane still shows its text."""
    from . import usage
    found = usage.reading(host) or {}
    if not rec.get("zero") or _epoch(found.get("at")) <= _epoch(rec.get("seen_since")):
        return False
    windows = found.get("windows") or []
    names = {w["name"] for w in windows}
    # every window has room again: the ones that had none, and no other that ran out meanwhile
    return all(n in names for n in rec["zero"]) and all(w.get("used", 0) < 100 for w in windows)


def limits(store: Store, opened: list[dict], by_to: dict[str, list[inbox.Item]]) -> tuple[list[str], set[str]]:
    """One beat over the open sessions: which are stopped by a usage limit (the pane says so), and the end of an
    episode with one reminder of the work still waiting. Returns (what was done, the sessions stopped now: the
    observer types nothing else into them). One session's trouble leaves the others and its last judgment be."""
    state, out, stopped = _load(store, LIMITS), [], set()
    recovered = state.pop(RECOVERED, {}) if isinstance(state.get(RECOVERED), dict) else {}
    for s in opened:
        name = s["name"]
        try:
            said = _limit_one(store, s, state, recovered, by_to.get(name, []))
        except Exception as exc:  # noqa: BLE001
            said = f"{name}: usage limit not checked ({getattr(exc, 'message', None) or exc})"[:300]
        if said:
            out.append(said)
        if name in state:
            stopped.add(name)
    live = {s["name"] for s in opened}
    for name in [n for n in state if n not in live]:  # a session closed while it was limited: its state is of that one
        state.pop(name)  # (a new session of the name starts with none; it would show as unknown once it went stale)
    for name in [n for n in recovered if n not in live]:
        recovered.pop(name)
    _save(store, LIMITS, {**state, **({RECOVERED: recovered} if recovered else {})})
    return out, stopped


RECOVERED = "_recovered"  # session name -> {text, at}: the limit text still shown after its limit was seen to pass


def _limit_one(store: Store, s: dict, state: dict, recovered: dict, items: list[inbox.Item]) -> str | None:
    name, host = s["name"], s.get("host")
    for kept in (state, recovered):  # a limit seen, or a banner remembered, belongs to the session record that saw it
        mine = kept.get(name)  # (design 2026-12-01, B1): a session of the same name opened since starts with none
        if isinstance(mine, dict) and mine.get("session") not in (None, s["id"]):
            kept.pop(name)
    if host not in launch.LIMITED or sessions.starting(s) or s.get("terminal"):
        return None
    pane, info = launch.bound(store, s)
    if info is None:
        return None
    status = info.get("agent_status") or "unknown"
    rec = state.get(name)
    if status == "working":  # a banner seen after its limit passed is remembered until the pane stops showing it
        if rec:  # someone woke it: the episode ended without us; its banner on the screen is no new one
            state.pop(name)
            recovered[name] = {"text": rec.get("excerpt"), "at": now_utc(), "session": s["id"]}
            return f"{name}: working again after its usage limit"
        return None
    if status not in ("idle", "done", "unknown"):
        return None
    screen = herdr.read(pane)
    if not screen.strip():
        return None  # unknown: the last judgment stands
    text = launch.limited(host, screen)
    seen = recovered.get(name)
    if seen is not None and not isinstance(seen, dict):  # an earlier build kept the text alone: judged from now on
        seen = recovered[name] = {"text": seen, "at": now_utc(), "session": s["id"]}
    seen = seen or {"text": None, "at": None}
    if not text or seen["text"] != text or _exhausted_since(host, seen["at"]):
        recovered.pop(name, None)  # that banner is gone, another one shows, or a newer reading has no room again
    if text and rec:
        if rec.get("resets_at") and time.time() >= rec["resets_at"] and _room_again(host, rec):
            recovered[name] = {"text": text, "at": now_utc(), "session": s["id"]}  # passed, though the pane still shows it
        else:
            rec.update(excerpt=text, at=now_utc())
            zero, resets, _ = _zero_windows(host)  # every window seen exhausted in the episode, the latest reset
            if zero:                               # of them: recovery needs room in all of them, after that reset
                rec.update(zero=sorted(set(rec.get("zero") or []) | set(zero)),
                           resets_at=max([r for r in (resets, rec.get("resets_at")) if r] or [None]))
            return None
    elif text:
        if name in recovered:
            return None
        zero, resets, _ = _zero_windows(host)
        state[name] = {"host": host, "seen_since": now_utc(), "resets_at": resets, "excerpt": text,
                       "zero": zero, "at": now_utc(), "session": s["id"]}
        return f"{name}: stopped by its usage limit ({text[:120]})"
    if not rec:
        return None
    state.pop(name)  # the limit's text is gone, the host shows it reset, or a reading shows room again
    return _remind(store, s, pane, status, screen, items)


def _remind(store: Store, s: dict, pane: str, status: str, screen: str, items: list[inbox.Item]) -> str:
    """Once at the end of an episode: the work still waiting on it (told or not), unless it has none, waits at a
    dialog, or the user talks to it."""
    name = s["name"]
    if not items:
        return f"{name}: its usage limit has passed; nothing waits on it"
    if status not in ("idle", "done") or launch.unseen(s.get("host"), screen):
        return f"{name}: its usage limit has passed; not reminded (it is {status} or at a dialog)"
    if name in TALKS_WITH_USER and sessions.user_talking(store, s):
        return f"{name}: its usage limit has passed; not reminded (the user talks to it)"
    delivery = sessions.type_items(store, s, pane, items, reminder="usage",
                                   tail=" — your usage limit has passed: these still wait on you.")
    why = delivery.issue
    if why is None:
        return f"{name}: its usage limit has passed; reminded of {len(delivery.shown)} item(s)"
    return f"{name}: its usage limit has passed; reminder {why}" if sessions.delivered(why) else \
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
        if name.startswith("_") or not isinstance(rec, dict):
            continue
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
    reminded = {k: int(v) for k, v in (old.get("reminded") or old.get("bands") or {}).items()}  # the band each was told of
    bands = {d["device"]: d["band"] for d in found}
    config = store.project.config
    min_gb, min_percent = agents_value(config, "disk_min_gb"), agents_value(config, "disk_min_percent")
    worse = [d for d in found if d["band"] > reminded.get(d["device"], 0)]
    for d in found:  # told of a band again only after the space is back above the line by a margin (a device that
        # moves up and down across it is not told at every step): both the space and the share, 10% over the minimum
        if d["band"] == 0 and d["free_gb"] > 1.1 * min_gb and d["percent"] > 1.1 * min_percent:
            reminded.pop(d["device"], None)
    for d in worse:
        reminded[d["device"]] = d["band"]
    _save(store, HEALTH, {"at": now_utc(), "disks": found, "load": load, "cores": os.cpu_count(), "bands": bands,
                          "reminded": reminded})
    if not worse:
        return []
    line = "low disk: " + "; ".join(_disk(d) for d in worse)
    coord = next((s for s in opened if s["name"] == "coordinator" and not s.get("terminal")), None)
    if coord is None or "coordinator" in stopped:
        return [line + " (the coordinator is not open to be told)"]
    pane, info = launch.bound(store, coord)
    if info is None or (info.get("agent_status") or "") not in ("idle", "done"):
        return [line + " (the coordinator is busy; rl status shows it)"]
    if sessions.user_talking(store, coord):
        return [line + " (the user talks to the coordinator; rl status shows it)"]
    why = sessions.type_items(store, coord, pane, [], text=f"{sessions.NOTICE} {line}. Free space before jobs fail: ask whoever "
                              "owns the files (rl status shows the disks).").issue
    if why is None:
        return [line + " (told the coordinator)"]
    return [line + (f" (the coordinator was {why})" if sessions.delivered(why) else f" (not told: {why})")]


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
    return (f"host: {disk}" + (f"; load {load:.1f} / {cores} cores" if load is not None else "") + f" (at {at} UTC)"
            + (": free space before jobs fail, by asking whoever owns the files" if low else ""))
