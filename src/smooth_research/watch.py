"""The observer `rl watch` (design 2026-11-27, 3.4): optional, and read-only towards the research records.

Each beat:
1. redraws the research page when the records changed, or every agents.page_minutes;
2. tells an open, idle session the to-do items it was not told of yet (a command's notice that did not get
   through, items the coordinator's pane held back while the user talked, items that appear with time such as a job
   past its expected end), and reminds it once of an item waiting longer than agents.deadlines;
3. notes a session at a dialog (needs_decision); the to-do rules give that to the coordinator (to the user, for the
   coordinator's own dialog).
4. opens the session of a recipient whose work did not reach it: work items not told to it, the oldest waiting two
   beats, no session open and no live agent, not closed by hand (rl session close), not the user, the coordinator or
   the tree builder (design 2026-11-30 bugfix 010-012, 2.4). An opening that fails is not tried again for ten
   minutes. Items that only report (inbox.REPORT_TYPES) open nothing and are not typed.
5. notes the sessions stopped by their host's usage limit (the pane says so; observer-limits.json), types nothing
   else into them, and reminds one once of the work still waiting when the limit has passed (design 2026-11-30
   bugfix 010-012, 5.1);
6. every agents.health_minutes, samples this machine's disks and load (health.json) and tells the coordinator once
   when a disk gets fuller (5.2). rl status and the page show both; a cleanup of an accepted task's worktree is a
   report item of the to-do rules (5.3).
It claims nothing, closes no session, finishes no merge, switches no model and clears no context. It writes only the
sessions' told, reminded and needs_decision (with the bookkeeping that tells the user's typing in the coordinator's
pane from ours), the sessions it opens, its state files (observer-limits.json and health.json among them) and the
research page. A beat that finds the lock taken is
skipped; the observer does not stop for it. When it stops, research goes on: commands tell the sessions themselves.

Its state files have one writer each (design 2026-11-30, 4.2): observer.json, the identity of the resident observer
(rl watch run) with the code it runs; observer-launch.json, written by whoever launched it; page.json, when the page
was drawn. The resident observer follows the rl the project chose (research/state/rl): after two beats that find
it changed, it execs that rl with its own arguments. rl resume replaces an observer that cannot follow (one from
before this, or one that did not follow within two beats).
"""

from __future__ import annotations

import fcntl
import json
import os
import shlex
import signal
import socket
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from . import gitops, herdr, inbox, launch, observe, sessions, upgrade
from .project import ENV_PROJECT, agents_value, deadline_minutes
from .roles import TALKS_WITH_USER, TREE_BUILDER
from .store import Store
from .util import RLError, atomic_write, now_utc, parse_time

LABEL = "rl watch"
HEARTBEAT = "observer.json"  # this observer's own: a watcher from before schema 6 rewrites watch.json, keeping
LEGACY_HEARTBEAT = "watch.json"  # whatever else it held, so the two never share one file
LAUNCH = "observer-launch.json"  # written by whoever launched the observer: tab, pane, when, which rl
PAGE = "page.json"  # when the research page was last drawn, and at which data_version
GENERATION = 6  # the schema from which `rl watch` is this read-only observer; earlier watchers scheduled work
LAUNCH_GRACE = 120  # seconds a launched observer has to write its first heartbeat before another is launched
STOP_WAIT = 10  # seconds rl resume waits for an observer it replaces to exit


def heartbeat_path(store: Store):
    return store.project.state_dir / HEARTBEAT


def _read(store: Store, name: str) -> dict | None:
    try:
        value = json.loads((store.project.state_dir / name).read_text())
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def heartbeat(store: Store) -> dict | None:
    return _read(store, HEARTBEAT)


def launched(store: Store) -> dict | None:
    return _read(store, LAUNCH)


def proc_start(pid: int) -> str | None:
    """When the process started (field 22 of /proc/<pid>/stat, in clock ticks since boot): with the pid, it names
    one process (a pid is reused, its start time is not)."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def _proc_env(pid: int) -> dict[str, str]:
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return {}
    pairs = (e.decode(errors="replace").split("=", 1) for e in raw.split(b"\0") if b"=" in e)
    return {k: v for k, v in pairs}


def _running(pid: int) -> bool:
    """The process exists and is not a zombie waiting for its parent."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def alive(store: Store) -> bool:
    """This observer runs: a fresh heartbeat of its generation (an older watcher's does not count). On the host that
    wrote it the process is looked at too (a heartbeat written just before the observer exited is fresh, and an
    exited observer is not running); another host's heartbeat is judged by its freshness alone. A heartbeat without a
    host (0.7.0 and before) is this machine's: observers are opened here, in a herdr pane, by rl start and rl resume."""
    beat = heartbeat(store)
    if not beat or (beat.get("generation") or 0) < GENERATION:
        return False
    # agents.heartbeat_minutes, and never less than two beats and a minute (a long beat_seconds)
    config = store.project.config
    stale = max(60 * agents_value(config, "heartbeat_minutes"), 2 * agents_value(config, "beat_seconds") + 60)
    try:
        if (datetime.now(timezone.utc) - parse_time(beat["at"])).total_seconds() >= stale:
            return False
    except (KeyError, RLError):
        return False
    if beat.get("host") in (None, socket.gethostname()):
        try:
            pid = int(beat["pid"])
        except (KeyError, TypeError, ValueError):
            return False
        if not _running(pid):
            return False
        return not beat.get("proc_start") or proc_start(pid) == beat["proc_start"]  # the pid is not another process's
    return True


def _argv(pid: int) -> list[str] | None:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None  # gone, or not on this host
    return [a.decode(errors="replace") for a in raw.split(b"\0") if a]


def _an_rl_watcher(argv: list[str]) -> bool:
    """argv runs `rl watch run`: the plugin's rl entry (its environment's bin/rl, or the project interpreter
    running smooth_research.cli, as plugin/bin/rl starts it) with the arguments watch run."""
    for i in range(len(argv) - 1):
        if argv[i:i + 2] == ["watch", "run"]:
            return any(Path(a).name == "rl" or "from smooth_research.cli import main" in a for a in argv[:i])
    return False


def _of_project(store: Store, pid: int) -> bool:
    """The process works on this project, by the rule the CLI uses to find it: --project in its arguments (relative
    to its folder), else its SMOOTH_RESEARCH_PROJECT, else the project above its folder. A process started in this
    folder with --project naming another project is that project's."""
    found = _project_of(pid)
    return found is not None and found == store.project.root.resolve()


def _project_of(pid: int) -> Path | None:
    from .project import CONFIG_NAME, _in_main
    argv = _argv(pid) or []
    try:
        cwd = Path(os.readlink(f"/proc/{pid}/cwd"))
    except OSError:
        return None
    named = None  # the last --project wins, as with the CLI's own parsing
    for i, a in enumerate(argv):
        if a == "--project" and i + 1 < len(argv):
            named = argv[i + 1]
        elif a.startswith("--project="):
            named = a.split("=", 1)[1]
    if named is not None:
        return (cwd / Path(named).expanduser()).resolve()
    try:
        env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:
        env = []
    for e in env:
        if e.startswith(f"{ENV_PROJECT}=".encode()) and len(e) > len(ENV_PROJECT) + 1:
            return (cwd / e.split(b"=", 1)[1].decode(errors="replace")).resolve()
    here = cwd.resolve()
    for candidate in (here, *here.parents):
        if (candidate / CONFIG_NAME).is_file():
            main = _in_main(candidate)
            return (main[0] if main else candidate).resolve()
    return None


def older(store: Store) -> dict | None:
    """A watcher from before schema 6 that may still run on this host: its heartbeat (watch.json) names a pid that
    is still an `rl watch run` process. It schedules work by the old rules, also after the project was upgraded.
    `mine`: the process works on this project (else it is only reported: a copied project carries the heartbeat of
    another's watcher)."""
    try:
        beat = json.loads((store.project.state_dir / LEGACY_HEARTBEAT).read_text())
        pid = int(beat["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    # whatever it says of its generation was copied from the file it once shared: this observer writes its own
    if pid == os.getpid():
        return None
    argv = _argv(pid)
    if not argv or not _an_rl_watcher(argv):
        return None  # gone, or the pid names another program now
    return {"pid": pid, "tab": beat.get("tab"), "mine": _of_project(store, pid)}


def retire_older(store: Store) -> str | None:
    """Stop a watcher from before schema 6 (older) that works on this project: it would go on opening sessions and
    claiming tasks. Its sessions and the records are left as they are; rl resume starts this observer. One rl cannot
    tie to this project is left running and reported."""
    old = older(store)
    if not old:
        return None
    if not old["mine"]:
        return (f"the old watcher heartbeat names pid {old['pid']}, an `rl watch run` that does not work in this "
                "project (a copied heartbeat?): left running; stop it yourself if it is this project's")
    try:
        os.kill(old["pid"], signal.SIGTERM)
    except OSError as exc:
        return (f"a watcher from before schema 6 still runs (pid {old['pid']}) and schedules by the old rules: stop "
                f"it (kill {old['pid']}; {exc})")
    return (f"stopped the watcher from before schema 6 (pid {old['pid']}"
            + (f", tab {old['tab']}" if old.get("tab") else "") + "): rl resume starts the read-only observer")


@contextmanager
def beat_lock(store: Store) -> Iterator[bool]:
    path = store.project.state_dir / "watch.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
    finally:
        os.close(fd)


def agent_of(store: Store, s: dict) -> tuple[dict, str, dict] | str | None:
    """The open session's agent as it is: (record, pane, agent) when it lives in its pane or, its pane id gone stale, under
    its name (the record is bound to where it lives); a line when it lives nowhere (herdr answered; a herdr that does
    not answer raised): its record ends, so that the session opens again for the work that waits (design 2026-12-01,
    B1); None when nothing can be said now."""
    name = s["name"]
    pane, info = launch.bound(store, s)
    if info is None:
        again = sessions.rebind(store, name)  # its pane id went stale while its agent lives on
        if again is None:
            sessions.end_gone(store, s)
            return f"{name}: its agent is gone; its record ended"
        s = again
        pane, info = launch.bound(store, s)
        if info is None:
            return None
    return s, pane, info


def look(store: Store, s: dict, items: list[inbox.Item]) -> str | None:
    """One open session: at a dialog (noted), working (left alone), or idle with something not told yet, or told
    longer ago than its deadline and not reminded (typed once)."""
    config = store.project.config
    name = s["name"]
    if sessions.starting(s) or s.get("terminal") or sessions.tree_is_closing(store.project, s):  # a terminal session gets its items from its hooks
        return None
    found = agent_of(store, s)
    if not isinstance(found, tuple):
        return found
    s, pane, info = found
    status, s = sessions._status(store, s, pane, info)
    if status != "idle" and status != "done":
        return None
    sessions.note_host_session(store, s, pane, status)  # a conversation whose id is not known yet: asked once, now at rest
    if name in TALKS_WITH_USER and sessions.user_talking(store, s):
        return None
    if any(i.type == "close-session" for i in items) and sessions.closing_status(s, pane, info) not in ("idle", "done"):
        items = inbox.work(items)
    told, reminded = s.get("told") or {}, s.get("reminded") or {}
    new = [i for i in items if not i.told_in(told)]
    # a reminder is for what waits on the session to be handled: not for what was told it to stop (a notice to stop is
    # told once and is no work, C4), nor for what waits on the user (C7)
    late = [i for i in items if i.told_in(told) and i.key() not in reminded and i.type not in inbox.WAIT_ON_USER
            and i.type not in inbox.STOP_TYPES
            and sessions._minutes(told[i.key()] if i.type == "close-session" else i.since)
            >= deadline_minutes(config, i.type)]
    with sessions.handoff():  # one deadline for the writes of this session's delivery, not one per write
        if not s.get("last_prompt_at") and not new:
            why = sessions.deliver_first(store, name)
            if why:
                return None if why.startswith("no current items") else f"{name}: its first prompt: {why}"
            with store.read() as tx:
                typed = (sessions.open_record(tx, name) or {}).get("last_prompt_at")
            return f"{name}: its first prompt typed" if typed else None
        return _deliver(store, s, pane, name, new, late)


def _deliver(store: Store, s: dict, pane: str, name: str, new: list[inbox.Item], late: list[inbox.Item]) -> str | None:
    if new:
        delivery = sessions.type_items(store, s, pane, new, first=True)
        why = delivery.issue
        if why is None:
            return (f"{name}: its first prompt typed" if delivery.first else
                    f"{name}: told " + ", ".join(i.key() for i in delivery.shown))
        if sessions.delivered(why):
            return f"{name}: {why}"
        if not why.startswith("no current items"):
            return f"{name}: not told ({why})"
    if late:
        delivery = sessions.type_items(store, s, pane, late, reminder="reminder",
                                       tail=" — waiting a while: handle these, or end your turn if you decide not to now: they stay in rl inbox.")
        why = delivery.issue
        if why is None:
            return f"{name}: reminded of " + ", ".join(i.key() for i in delivery.shown)
        return f"{name}: reminder {why}" if sessions.delivered(why) else f"{name}: not reminded ({why})"
    return None


OPEN_RETRY_S = 600  # an opening that failed is not tried again for this long (other recipients go on)
_open_failed: dict[str, float] = {}  # session name -> when the observer's opening of it failed (this process)


def reopen(store: Store, by_to: dict[str, list[inbox.Item]]) -> list[str]:
    """Open the sessions whose work did not reach them (design 2026-11-30 bugfix 010-012, 2.4). Whether the agent
    lives is asked outside any transaction (sessions.live ends a record whose pane is gone); the opening's own write
    checks again that nothing changed."""
    config = store.project.config
    wait_s = 2 * agents_value(config, "beat_seconds")
    out = []
    for name, its in sorted(by_to.items()):
        approvals = any(i.type == "tree-approval" for i in its)
        if name == TREE_BUILDER:
            from .tree import pending_request
            with store.read() as tx:
                req = pending_request(tx)
            if not req or req["state"] != "open" or not req.get("reopen_after_close"):
                continue
        elif name == "user" or (name == "coordinator" and not approvals):
            continue
        if time.monotonic() - _open_failed.get(name, -OPEN_RETRY_S) < OPEN_RETRY_S:
            continue
        try:
            said = _reopen_one(store, name, its, wait_s)
        except Exception as exc:  # noqa: BLE001 -- one recipient's trouble stops neither the others nor the beat
            said = f"could not open {name}: {getattr(exc, 'message', None) or exc}"[:400]
        if not said:
            continue
        if said.startswith("could not open"):
            _open_failed[name] = time.monotonic()
        out.append(f"opened by the observer: {said}" if ": opened" in said or "pane was started" in said else said)
    return out


def _reopen_one(store: Store, name: str, its: list[inbox.Item], wait_s: float) -> str | None:
    """The opening of one recipient, or None when it is not due: work waits that its last session did not take up (its
    agent being gone counts as taking up nothing), two beats old, and nobody closed it by hand."""
    with store.read() as tx:
        if sessions.hand_closed(tx, name):
            return None
        late = [i for i in sessions.undelivered(tx, store.project.config, name)
                if (i.type == "tree-approval" if name == "coordinator"
                    else inbox.minutes_since(i.since) * 60 >= wait_s)]
    if not late:
        return None
    s, _, _ = sessions.live(store, name)
    if s is not None:
        return None
    with store.read() as tx:
        last = sessions.latest_row(tx, name)
    triggers = late if name == "coordinator" else None
    return sessions.open_session(store, name, triggers, expect=(last or {}).get("id", ""))


def closing_notices(store: Store, items: list[inbox.Item], opened: list[dict]) -> list[inbox.Item]:
    """The observer offers closing instructions only when both sessions are open and the target is at rest."""
    by_id = {s["id"]: s for s in opened}
    panes = {s["name"] for s in opened if not s.get("terminal")}
    ready = []
    for item in items:
        if item.type != "close-session" or item.to not in panes:
            continue
        target = by_id.get(item.extra["rev"])
        if not target or target.get("terminal") or sessions.starting(target):
            continue
        try:
            if target["name"] == TREE_BUILDER:
                if sessions.tree_is_closing(store.project, target):
                    continue
                status = sessions.tree_close_status(store, target)
            else:
                pane, info = launch.bound(store, target)
                status = sessions.closing_status(target, pane, info)
        except RLError:
            continue
        if status in ("idle", "done") or (target["name"] == TREE_BUILDER and status == "gone"):
            ready.append(item)
    return ready


def beat(store: Store) -> dict:
    """One pass: tell, remind, note dialogs, redraw."""
    config = store.project.config
    done: list[str] = []
    opened: list[dict] = []
    by_to: dict[str, list[inbox.Item]] = {}
    stopped: set[str] = set()
    gitops.new_epoch()  # what git says of branches and worktrees is asked again every beat
    if herdr.problem() is None:
        with gitops.work_only():  # a beat tells work: the listings of ended tasks are not asked every few seconds
            gitops.warm(store)
            with store.read() as tx:
                items = inbox.all_items(tx, config)
                opened = [s for s in tx.all("Session") if s["status"] == "open"]
        for it in inbox.work(items):  # what only reports is not typed (2.5)
            if it.to != "user":
                by_to.setdefault(it.to, []).append(it)
        needing = {n: inbox.has_work(its) for n, its in by_to.items()}
        opened.sort(key=lambda s: s["name"] == "coordinator")  # what the others hear may be news to it
        try:
            seen, stopped = observe.limits(store, opened, by_to)
            done += seen
        except RLError as exc:
            done.append(f"usage limits: {exc.message}")
        for it in closing_notices(store, items, opened):  # only for already-open sessions, outside the records lock
            by_to.setdefault(it.to, []).append(it)
        for s in opened:
            try:
                if s["name"] in stopped:  # stopped by its usage limit: nothing typed until it has passed (5.1), but whether
                    # its agent lives is asked all the same: a limit shown on a screen that is gone is no reason to
                    # leave its record open (a session that died stopped is opened again for the work that waits)
                    out = None if sessions.starting(s) or s.get("terminal") else agent_of(store, s)
                    out = out if isinstance(out, str) else None
                else:
                    out = look(store, s, by_to.get(s["name"], []))
            except RLError as exc:  # one session's trouble does not stop the beat for the others
                out = f"{s['name']}: {exc.message}"
            if out:
                done.append(out)
        done += reopen(store, {n: its for n, its in needing.items() if its})
    try:
        done += observe.health(store, opened, by_to, stopped)
    except RLError as exc:
        done.append(f"host health: {exc.message}")
    _redraw(store)
    return {"actions": done, "summary": "\n".join(done) or "nothing to do"}


def write_heartbeat(store: Store) -> None:
    """The one writer of the heartbeat file, the resident observer (rl watch run): who it is (host, pid and start
    time), the code it runs (build, rl), how it was started (argv) and where (pane), and the time of this beat."""
    pid = os.getpid()
    beat_info = {"pid": pid, "host": socket.gethostname(), "proc_start": proc_start(pid), "build": upgrade.build(),
                 "rl": launch.own_rl(), "argv": sys.argv[1:], "pane": os.environ.get("HERDR_PANE_ID"), "at": now_utc(),
                 "generation": GENERATION}
    atomic_write(heartbeat_path(store), json.dumps(beat_info).encode())


def _beating(store: Store, said: dict) -> None:
    """Write the heartbeat; a heartbeat that cannot be written (a full disk, an I/O error on the state directory) is said and
    nothing more: it is the observer's word that it lives, and the work of the beat it stands beside goes on without it,
    so that it checks whether the agents live and tells what is not told, whatever the file system says (design
    2026-12-01, A2)."""
    try:
        write_heartbeat(store)
    except Exception as exc:  # noqa: BLE001
        _trouble(said, exc, "the heartbeat could not be written")


def _redraw(store: Store) -> None:
    """The page again when the records changed since it was drawn, or every agents.page_minutes (page.json)."""
    from . import page
    drawn = _read(store, PAGE) or {}
    with store.read() as tx:
        seq = tx.meta().get("data_version")
    every = agents_value(store.project.config, "page_minutes")
    if seq != drawn.get("page_seq") or sessions._minutes(drawn.get("page_at")) >= every:
        try:
            page.write(store)
        except RLError:
            return
        atomic_write(store.project.state_dir / PAGE, json.dumps({"page_seq": seq, "page_at": now_utc()}).encode())


# -- running it -----------------------------------------------------------------------------------------------


def _fresh(store: Store) -> Store:
    """The store with the project's configuration read again (every command reads it; the observer once a beat)."""
    from .project import find_project
    try:
        return Store(find_project(str(store.project.root)), store.actor)  # this project, whatever the env says
    except RLError:
        return store  # a configuration that does not read now: the last one that did


def _follow(store: Store, mine: tuple[str | None, str], behind: int) -> int:
    """The resident observer and the rl the project chose: how many beats in a row it found that rl different from
    its own code; on the second, it execs that rl with its own arguments (a failed exec is said, and it goes on)."""
    rl, build = mine
    pin, _ = launch.read_pin(store.project)
    if not rl or not pin or not launch.differs(rl, build, pin, launch.rl_build(pin)):
        return 0
    if behind + 1 < 2:
        return behind + 1
    print(f"{now_utc()} the project runs on {pin} (build {launch.rl_build(pin)}), this observer on {rl} (build "
          f"{build}): starting it again on {pin}", flush=True)
    try:
        os.execv(pin, [pin, *sys.argv[1:]])
    except OSError as exc:
        print(f"{now_utc()} could not start {pin} ({exc}); going on with this code", flush=True)
    return 0


REPEAT_S = 600  # the same trouble is said again after this long (a beat every minute would fill the pane)


def _trouble(said: dict, exc: BaseException, what: str = "the beat failed") -> None:
    """Say what went wrong in a beat, as its type and message; the same trouble again within REPEAT_S is not said again
    (design 2026-12-01, A2)."""
    text = f"{type(exc).__name__}: {getattr(exc, 'message', None) or exc}"[:600]
    if said.get("text") == text and time.monotonic() - said.get("at", 0.0) < REPEAT_S:
        return
    said.update(text=text, at=time.monotonic())
    print(f"{now_utc()} {what} ({text}); the observer goes on", flush=True)


def run(store: Store, once: bool = False) -> dict:
    """The observer's loop. Each beat first sees which rl the project chose (_follow: the pin, no record opened), then
    does its work; whatever goes wrong in it is said and the loop goes on: only a stop ends it (design 2026-12-01, A2).
    After a switch of the records to a newer library, the records may not open for a while here: it still follows the
    pin to the rl that can."""
    problem = herdr.problem()
    every = agents_value(store.project.config, "beat_seconds")
    print(f"{now_utc()} observing {store.project.root}: a beat every {every:g} s"
          + (f" (only the research page: {problem})" if problem else ""), flush=True)
    out: dict = {"summary": "nothing to do"}
    mine, behind, said = (launch.own_rl(), upgrade.build()), 0, {}
    while True:
        if not once:
            try:
                behind = _follow(store, mine, behind)  # first: whatever the beat finds, the pin is followed
            except Exception as exc:  # noqa: BLE001
                _trouble(said, exc)
        try:
            store = _fresh(store)  # the configuration as it is now: deadlines, quiet time, the beat itself
            if not once:
                _beating(store, said)
            with beat_lock(store) as mine_lock:
                if mine_lock:
                    out = beat(store)
                    if out["actions"]:
                        print(f"{now_utc()} " + out["summary"].replace("\n", f"\n{now_utc()} "), flush=True)
                elif once:
                    return {"summary": "another beat runs now; this one is skipped"}
            if not once:
                _beating(store, said)
        except KeyboardInterrupt:
            raise
        except Exception as exc:  # noqa: BLE001 -- a beat that fails (a record that does not open, a full disk) is said
            if once:
                raise
            _trouble(said, exc)
        if once:
            return out
        try:
            time.sleep(agents_value(store.project.config, "beat_seconds"))
        except KeyboardInterrupt:  # the user stops it in its tab: no traceback
            print(f"{now_utc()} stopped; rl resume starts it again", flush=True)
            return {"summary": "stopped"}


def _age(stamp: str | None) -> float:
    try:
        return (datetime.now(timezone.utc) - parse_time(stamp)).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def start(store: Store) -> str:
    """Run the observer in its own herdr tab, unless one runs (its heartbeat is fresh) or one was launched less
    than two minutes ago and has not written its first heartbeat yet."""
    problem = herdr.problem()
    if problem:
        return f"the observer was not started: {problem} (rl watch run in any terminal runs it)"
    if alive(store):
        return "the observer runs"
    last, beat_info = launched(store), heartbeat(store) or {}
    if last and _age(last.get("launched_at")) < LAUNCH_GRACE and (beat_info.get("at") or "") < last["launched_at"]:
        return f"the observer is starting (launched at {last['launched_at'][11:19]} in tab {last.get('tab')})"
    return _launch(store)


def _launch(store: Store, pane: str | None = None) -> str:
    """The observer, on the rl the project chose: in pane when it is still there (where the one it replaces ran),
    else in a new tab of its own. Records the launch (observer-launch.json)."""
    root = store.project.root
    rl = launch.rl_command(store.project)
    command = f"{shlex.quote(rl)} --project {shlex.quote(str(root))} watch run"  # whatever the pane's env says
    info = herdr.get("pane", pane) if pane else None
    if info is not None:
        herdr.call("pane", "run", pane, command)
        tab, where = info.get("tab_id"), f"pane {pane}"
    else:
        made = herdr.new_tab("--cwd", str(root), "--label", LABEL, "--no-focus", "--env", f"{ENV_PROJECT}={root}",
                             "--env", f"{launch.ENV_RL}={rl}")
        tab, pane = made["tab"]["tab_id"], made["root_pane"]["pane_id"]
        herdr.call("pane", "run", pane, command)
        where = f"tab {tab}"
    atomic_write(store.project.state_dir / LAUNCH,
                 json.dumps({"tab": tab, "pane": pane, "launched_at": now_utc(), "rl": rl}).encode())
    return f"the observer started in {where}"


def _ours(store: Store, pid) -> bool:
    """pid is an `rl watch run` of this project (not this process)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    argv = _argv(pid)
    return pid != os.getpid() and bool(argv) and _an_rl_watcher(argv) and _of_project(store, pid)


def _scan(store: Store) -> list[int]:
    """Every `rl watch run` of this project on this host."""
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit() and _running(int(entry.name)) and _ours(store, int(entry.name)):
            found.append(int(entry.name))
    return sorted(found)


def _behind(store: Store, beat_info: dict, pin: str) -> tuple[int, str, str | None] | str | None:
    """The running observer that does not run the project's rl and will not follow it by itself: (pid, what it
    runs, its pane); a line when it cannot be told which process that is; None when there is none."""
    if beat_info.get("proc_start"):  # this observer's heartbeat: the code it runs is in its environment
        pid = beat_info.get("pid")
        if not _ours(store, pid) or proc_start(int(pid)) != beat_info["proc_start"]:
            return None  # gone, or the pid names another process now: start() launches one when it is stale
        env = _proc_env(int(pid))
        rl, build = env.get(launch.ENV_RL), env.get(upgrade.ENV_BUILD) or "dev"
        if not rl or not launch.differs(rl, build, pin, launch.rl_build(pin)):
            return None  # it runs the project's rl (also after it execed into it)
        beat_s = agents_value(store.project.config, "beat_seconds")
        if time.time() - launch.pin_changed_at(store.project) < 2 * beat_s + 30:
            return None  # it follows by itself within two beats
        return int(pid), f"{rl} (build {build})", beat_info.get("pane")
    # a heartbeat from before (no build in it): that code does not follow; find its process
    pid = beat_info.get("pid")
    found = [int(pid)] if _ours(store, pid) else _scan(store)
    if not found:
        return None
    if len(found) > 1:
        return (f"several observers of this project run (pids {', '.join(map(str, found))}), none of them on the "
                f"project's rl {pin}: stop them (kill <pid>), then rl resume starts one")
    tab, pane = beat_info.get("tab"), None
    if tab:
        try:
            pane = next((p["pane_id"] for p in herdr.call("pane", "list").get("panes") or []
                         if p.get("tab_id") == tab), None)
        except RLError:
            pane = None
    return found[0], "code from before the project chose its rl", pane


def replace_stale(store: Store) -> str | None:
    """rl resume (design 2026-11-30, 4.2): an observer that runs other code than the rl the project chose, and does
    not follow it by itself, is stopped (SIGTERM, up to ten seconds) and started again on that rl, in its pane when
    the pane is still there. Whatever fails is said; nothing else waits on it."""
    pin, _ = launch.read_pin(store.project)
    beat_info = heartbeat(store)
    if not pin or not beat_info or not alive(store):
        return None
    try:
        found = _behind(store, beat_info, pin)
    except OSError:
        return None
    if found is None or isinstance(found, str):
        return found
    pid, runs, pane = found
    problem = herdr.problem()
    if problem:
        return (f"the observer (pid {pid}) runs {runs}, not the project's rl {pin}; it was not replaced ({problem}): "
                f"stop it (kill {pid}) and run `{pin} watch run`")
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        return f"the observer (pid {pid}) runs {runs}, not the project's rl {pin}; could not stop it ({exc})"
    deadline = time.monotonic() + STOP_WAIT
    while _running(pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    if _running(pid):
        return (f"asked the observer (pid {pid}, running {runs}) to stop; it still runs after {STOP_WAIT} s: stop it "
                f"(kill -9 {pid}), then rl resume starts it on {pin}")
    if (heartbeat(store) or {}).get("pid") == pid:
        heartbeat_path(store).unlink(missing_ok=True)  # its writer is gone
    try:
        started = _launch(store, pane)
    except RLError as exc:
        return f"stopped the observer (pid {pid}, running {runs}); starting it on {pin} failed: {exc.message}"
    return f"stopped the observer (pid {pid}, running {runs}); {started} on {pin}"


def status_lines(store: Store) -> list[str]:
    """rl status: the observer (only as information) and the code it runs, and the rl the project runs on."""
    beat_info = heartbeat(store) or {}
    pin, why = launch.read_pin(store.project)
    lines = []
    if alive(store):
        runs = (f" (build {beat_info.get('build')}, {beat_info.get('rl') or 'rl'})" if beat_info.get("proc_start")
                else " (code from before the project chose its rl)")
        lines.append("observer: running" + runs)
    else:
        last = launched(store)
        if last and _age(last.get("launched_at")) < LAUNCH_GRACE and \
                (beat_info.get("at") or "") < (last.get("launched_at") or ""):
            lines.append(f"observer: starting (launched at {last['launched_at'][11:19]})")
        else:
            lines.append("observer: not running (optional; rl resume starts it, rl view redraws the page)")
    if pin:
        lines.append(f"project rl: {pin} (build {launch.rl_build(pin)})")
        if alive(store) and beat_info.get("rl") and launch.differs(beat_info["rl"], beat_info.get("build") or "dev",
                                                                  pin, launch.rl_build(pin)):
            lines.append("  the observer runs other code: it starts again on the project's rl within two beats; "
                         "rl resume replaces it when it does not")
        elif alive(store) and not beat_info.get("proc_start"):
            lines.append("  the observer runs code from before the project chose its rl: rl resume replaces it")
    elif why:
        lines.append(f"project rl: unusable ({why}): every rl runs its own code; <plugin>/bin/rl upgrade --use-this "
                     "chooses one")
    return lines
