"""Sessions: opening, waking and closing the agents of a project (design 2026-11-27, 3.2 and 3.3).

Work moves on by the agents' own commands. A command that hands work to another session tells that session
itself (wake): what is told is the to-do items the records give the session now (inbox.py) that it was not told
yet, so a notice is only a pointer and a missed one loses nothing. By the state of the session:

1. open and idle: one line per item is typed into its pane, and the items are noted as told;
2. open and working: nothing is typed; its Stop hook hands it the items when it ends its turn (hooks.py);
3. at a dialog: nothing is typed; the session is recorded as needing a decision, which is the coordinator's item
   (the user's, for the coordinator's own dialog);
4. no live session: it is opened (going on with its earlier host conversation when there is one), and its first
   prompt tells it to read its pack;
5. the coordinator or the tree builder while the user talked to it within agents.user_quiet_minutes: nothing is
   typed; its UserPromptSubmit hook adds the items when the user speaks next, its Stop hook when it ends its turn;
6. anything that fails (no herdr, a timeout): the command still succeeds and says who was not told and how to
   open the session by hand.

A delegating session closes its idle researcher or reviewer when the delegated work ends. Nothing here claims or
assigns a task.

The coordinator may also run in a terminal outside herdr: rl start execs it there (design 2026-11-28, 3.3). Its
record has no pane but a `terminal` (host, process id and its start), which tells whether it still runs; nothing
is typed into it, and its Stop and UserPromptSubmit hooks hand it the items.
"""

from __future__ import annotations

import contextlib
import contextvars
import fcntl
import json
import os
import shlex
import socket
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import adapters, gitops, herdr, inbox, launch, usage
from .project import Project, agents_value, usable_entries
from .roles import TALKS_WITH_USER, TREE_BUILDER, parse, task_of
from .schema import TASK_DONE
from .store import Store, Tx
from .util import RLError, atomic_write, now_utc, parse_time

NOTICE = "[smooth-research]"
START_MINUTES = 5  # longer than an agent's start and the folder trust question (start_agent waits 90 s)
SHOWN = 4  # items typed at once; the rest are in rl inbox


def _minutes(at: str | None) -> float:
    if not at:
        return float("inf")
    return (datetime.now(timezone.utc) - parse_time(at)).total_seconds() / 60


def subject_of(tx: Tx, name: str) -> dict | None:
    """What a session works on: a researcher's task; a scientist's hypothesis task (scientist-H1: the one that tests
    H1, roles.task_of); a reviewer's or advisor's ticket."""
    actor = parse(name)
    if actor.role in ("scientist", "researcher"):
        return task_of(tx, actor)
    return tx.get(actor.subject) if actor.subject else None


def finished(tx: Tx, name: str) -> bool:
    """A session's work is over: its task accepted or cancelled, its ticket passed or closed; the tree builder's
    when no tree request is asked or open."""
    actor = parse(name)
    if actor.role == "coordinator":
        return False
    if name == TREE_BUILDER:
        from .tree import pending_request
        return pending_request(tx) is None
    rec = subject_of(tx, name)
    if rec is None:
        return True
    if rec["_label"] == "Task":
        return rec["state"] in TASK_DONE
    if rec["_label"] == "Ticket":
        if rec["kind"] == "review":
            from .reviews import round_ended
            return round_ended(tx, rec)
        return rec["status"] in ("passed", "closed")
    return False


def notice_line(item: inbox.Item) -> str:
    if item.to.startswith("researcher-") and item.type in ("task-card", "returned", "merge-conflict"):
        return (f"{NOTICE} {item.type} {item.subject} (revision {item.extra.get('rev')}): "
                "check rl inbox for the current task card and follow it if it still waits on you. "
                "If the card is gone, end this turn.")
    note = f" — {' '.join(str(item.note).split())[:200]}" if item.note else ""
    # a dialog is answered for the instance the one told of saw: the command that names it goes with the notice
    cmd = f" — {item.cmd}" if item.type in ("session-needs-decision", "close-session", "tree-approval") and item.cmd else ""
    return f"{NOTICE} {item.type} {item.subject}: {item.ask}{note}{cmd}"


def notice_text(items: list[inbox.Item], tail: str = " — handle these; you may end your turn when nothing waits on you.") -> str:
    text = " | ".join(notice_line(i) for i in items[:SHOWN])
    more = f" (+{len(items) - SHOWN} more: rl inbox)" if len(items) > SHOWN else ""
    return text + more + tail


def open_record(tx: Tx, name: str) -> dict | None:
    """The session's open record (the newest, if an old race left two)."""
    live = [s for s in tx.all("Session", name=name) if s["status"] == "open"]
    return live[-1] if live else None


def untold(tx: Tx, config: dict, name: str, s: dict | None, work_only: bool = True,
           closures: frozenset[str] = frozenset()) -> list[inbox.Item]:
    """The session's items it was not told of yet: its work items (2.5), or all of them."""
    told = (s or {}).get("told") or {}
    mine = inbox.for_recipient(tx, config, name)
    regular = inbox.work(mine) if work_only else [i for i in mine if i.type != "close-session"]
    return [i for i in [*regular, *(i for i in mine if i.type == "close-session" and i.key() in closures)]
            if not i.told_in(told)]


# what every "could not notify" says after the cause (design 2026-12-07, 6.1): the sender's work is done and kept
SAVED = "your record is saved, and {name} finds the item in rl inbox"

NOTICE_BUDGET_S = 90.0  # how long the writes that note what a notice did may wait for the store, in all (2.3)
_HANDOFF: contextvars.ContextVar = contextvars.ContextVar("handoff_deadline", default=None)


@contextlib.contextmanager
def handoff(budget: float | None = None):
    """One deadline for all the bookkeeping writes of one handoff (a wake, an opening), however many phases it has;
    an inner handoff keeps the outer one's."""
    if _HANDOFF.get() is not None:
        yield
        return
    token = _HANDOFF.set(time.monotonic() + (NOTICE_BUDGET_S if budget is None else budget))
    try:
        yield
    finally:
        _HANDOFF.reset(token)


def settle(store: Store, write, budget: float = NOTICE_BUDGET_S) -> bool:
    """One write that notes an external effect already done (a pane started, a prompt typed): tried again while the
    store is busy, within budget seconds in all (and within the handoff's one deadline), never the effect itself
    (design 2026-11-30 bugfix 010-012, 2.3). write(tx) gets everything it writes decided before the first try, so a
    retry writes the same. False when the budget ran out."""
    deadline = min(time.monotonic() + budget, _HANDOFF.get() or float("inf"))
    while True:
        left = deadline - time.monotonic()
        try:
            with store.write(timeout=max(left, 0.5)) as tx:
                write(tx)
            return True
        except RLError as exc:
            if exc.code != "LOCKED" or time.monotonic() >= deadline:
                return False


def mark_told(store: Store, sid: str, items: list[inbox.Item], how: str, budget: float = NOTICE_BUDGET_S) -> bool:
    """Note the items as told the session; False when the store stayed busy for the whole budget."""
    stamp = now_utc()
    recorded = False

    def write(tx: Tx) -> None:
        nonlocal recorded
        s = tx.require(sid, "Session")
        if s["status"] != "open" or tree_is_closing(store.project, s):
            return
        told = dict(s.get("told") or {})
        told.update({i.key(): stamp for i in items})
        pending = dict(s.get("prompt_deliveries") or {})
        stamps = {token for i in items for prefix in PROMPT_PREFIXES
                  if (entry := pending.pop(prefix + i.key(), None)) for token in _prompt_tokens(entry)}
        entry = pending.get(FIRST_PROMPT)
        first = entry is not None and bool(stamps.intersection(_prompt_tokens(entry)))
        if first:
            pending.pop(FIRST_PROMPT, None)
        tx.update(sid, {"told": told, "prompt_deliveries": pending,
                        **({"last_prompt_at": stamp} if first else {})})
        for i in items:
            tx.event("notice", i.subject, f"{i.type} to {s['name']}: {how}")
        recorded = True

    return settle(store, write, budget) and recorded


# -- choosing a model and a folder ------------------------------------------------------------------------------


def choose_entry(store: Store, role: str) -> adapters.Entry | None:
    """The first configured entry of the role whose executable is here, the hosts whose subscription runs low
    (usage.switch_left_percent) put last. Read when a session opens; an open session keeps its model."""
    entries = [e for e in usable_entries(store.project.config, role)
               if e.entry != "manual" and adapters.available(e) is None]
    try:
        low = usage.low_hosts(store)
    except Exception:  # a reading that cannot be parsed changes no choice
        low = {}
    entries.sort(key=lambda e: e.entry in low)  # hosts at their limit last, none left out: one entry is always kept
    return entries[0] if entries else None


def _resume_id(rows: list[dict], entry: adapters.Entry, cwd: str) -> str | None:
    """An opening that never started has no conversation. A started one can still lack a recorded host id."""
    earlier = next((s for s in reversed(rows) if s.get("host_session_id") or s.get("herdr_pane") or s.get("terminal")),
                   None)
    if earlier and earlier.get("entry") == str(entry) and earlier.get("cwd") == cwd:
        return earlier.get("host_session_id")
    return None


def folder(store: Store, tx: Tx, name: str) -> str:
    """Where a session works (place, without the note)."""
    return place(store, tx, name)[0]


def place(store: Store, tx: Tx, name: str) -> tuple[str, str | None]:
    """Where a session works, and why it is not where it would be (or None): a task's worktree for its scientist or
    researcher, else the project root. The worktree is the one of this project (a project restored elsewhere has its
    own). An ended task's worktree that is gone (removed by its acceptor, or a project restored without git) leaves
    its session in the project root (009 design 2.3); a task still in work refuses, with the way to make it again."""
    rec = subject_of(tx, name)
    if rec and rec["_label"] == "Task" and parse(name).role in ("scientist", "researcher"):
        if rec.get("worktree"):
            try:
                here = gitops.checkout_in(store.project, rec["id"])
            except RLError:
                here = None  # no git here: only the records were restored
            if here is not None and here.is_dir():
                return str(here), None
            if rec.get("state") in TASK_DONE:
                return str(store.project.root), (f"{rec['id']} is {rec['state']} and its worktree is not there: "
                                                 "working from the project root")
            if here is None:
                raise RLError("INVALID", f"{rec['id']}'s worktree cannot be found: {store.project.root} is not in a "
                                         "git repository")
            raise RLError("NOT_FOUND", f"{rec['id']}'s worktree {here} is missing (a project moved or restored?):"
                                       f" make it again on its branch: git worktree add "
                                       f"{gitops.worktree_path(store.project, rec['id'])} {rec.get('branch')}")
    return str(store.project.root), None


# -- binding records to live agents ----------------------------------------------------------------------------


def starting(s: dict) -> bool:
    """The session is being started: its record is open but the opener has not yet written its pane. Others leave
    it alone (ending it would orphan the agent the opener is starting)."""
    return not s.get("herdr_pane") and not s.get("terminal") and _minutes(s.get("created_at")) < START_MINUTES


# -- a session in a terminal outside herdr (the coordinator rl start execs) ---------------------------------------


def _proc_start(pid: int) -> str | None:
    """The start of a process (Linux: its start time in clock ticks), to tell it from a later one with its id."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat[stat.rindex(")") + 2:].split()[19]
    except (OSError, ValueError, IndexError):
        return None


def this_terminal() -> dict:
    """The `terminal` of a session that runs in this process (exec keeps the process id)."""
    pid = os.getpid()
    return {"host": socket.gethostname(), "pid": pid, "start": _proc_start(pid), "at": now_utc()}


def terminal_alive(s: dict) -> bool | None:
    """Whether a terminal session's process still runs: None when that cannot be seen from here (another host)."""
    t = s.get("terminal") or {}
    if t.get("host") != socket.gethostname() or not t.get("pid"):
        return None
    try:
        os.kill(int(t["pid"]), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError, ValueError):
        pass
    start = _proc_start(int(t["pid"]))
    return not (t.get("start") and start and start != t["start"])


def terminal_coordinator(store: Store) -> dict | None:
    """The coordinator's open record when it runs in a terminal (or may: on another host); its record ends when its
    process is gone."""
    with store.read() as tx:
        s = open_record(tx, "coordinator")
    if not s or not s.get("terminal"):
        return None
    if terminal_alive(s) is False:
        with store.write() as tx:
            tx.update(s["id"], {"status": "ended", "ended_at": now_utc()})
            tx.event("session.closed", "coordinator", "its terminal process is gone")
        return None
    return s


def terminal_line(s: dict) -> str:
    t = s.get("terminal") or {}
    where = f"process {t.get('pid')} on {t.get('host')}"
    return (f"{s['name']} runs in a terminal outside herdr ({where}): nothing is typed into it; its hooks hand it "
            "the new items, and rl inbox lists them")


def exec_coordinator(store: Store) -> None:
    """Run the coordinator in this terminal (rl start outside herdr): its record first, then exec, which keeps this
    process id; returns only when it cannot start (the reason is printed)."""
    entry = choose_entry(store, "coordinator")
    if entry is None:
        print("could not start the coordinator: no usable model entry (models.coordinator)", flush=True)
        return
    if terminal_coordinator(store):
        print("the coordinator runs already in a terminal; rl session close coordinator ends its record",
              flush=True)
        return
    root = str(store.project.root)
    rl = launch.rl_command(store.project)
    with store.read() as tx:
        items = inbox.for_recipient(tx, store.project.config, "coordinator")
    first = (f"{NOTICE} You are coordinator. Run `{rl} pack` and work from what it prints; `{rl} inbox` lists what "
             "waits on you. ") + " | ".join(notice_line(i) for i in items[:FIRST_ITEMS])
    env = {**os.environ, "SMOOTH_RESEARCH_PROJECT": root, "SMOOTH_RESEARCH_SESSION": "coordinator",
           "SMOOTH_RESEARCH_RL": rl}
    with store.write() as tx:
        rows = tx.all("Session", name="coordinator")
        resume = _resume_id(rows, entry, root)
        host_session = resume or (str(uuid.uuid4()) if entry.entry in ("claude", "pi") else None)
        for o in rows:
            if o["status"] == "open":  # a stale record (its pane is gone): this terminal replaces it
                tx.update(o["id"], {"status": "ended", "ended_at": now_utc()})
        sid = tx.next_id("Session")
        tx.create("Session", {"id": sid, "name": "coordinator", "role": "coordinator", "subject": "project",
                              "host": entry.entry, "entry": str(entry), "model": entry.model, "effort": entry.effort,
                              "status": "open", "cwd": root, "host_session_id": host_session,
                              "terminal": this_terminal(), "last_active_at": now_utc(),
                              "conversations": 1 + sum(o.get("conversations") or 0 for o in rows)})
        tx.event("session.opened", "coordinator", f"{entry} in a terminal in {root}"
                 + (f", going on with {resume}" if resume else ""))
    try:
        args = launch.launch_args(store, entry, "coordinator", "coordinator", host_session, resume=bool(resume))
        argv = [adapters.EXECUTABLES[entry.entry], *[a for a in args if a], first]
        if items:
            mark_told(store, sid, items[:FIRST_ITEMS], "in the first prompt")
        os.chdir(root)
        os.execvpe(argv[0], argv, env)
    except (OSError, RLError) as exc:
        with store.write() as tx:
            tx.update(sid, {"status": "ended", "ended_at": now_utc(), "terminal": None, "host_session_id": None})
            tx.event("session.failed", "coordinator", str(exc)[:300])
        if isinstance(exc, RLError):
            raise
        print(f"could not start the coordinator: {exc}", flush=True)


def focus(store: Store, name: str) -> str | None:
    """Bring the session's tab to the front (rl start); None when done, else why not."""
    with store.read() as tx:
        s = open_record(tx, name)
    tab = (s or {}).get("herdr_tab")
    if not tab or tree_is_closing(store.project, s):
        return None
    try:
        herdr.call("tab", "focus", tab, timeout=15)
    except RLError as exc:
        return f"could not bring {name}'s tab to the front: {exc.message[:200]}"
    return f"{name}'s tab is in front ({tab})"


def _rebind_row(rows: list[dict]) -> dict | None:
    live = [r for r in rows if r["status"] == "open"]
    return live[-1] if live else (rows[-1] if rows else None)


def rebind(store: Store, name: str) -> dict | None:
    """Bind a session's latest record to the agent that lives under its herdr name: one still open whose pane id went
    stale (herdr renumbered it, or the agent was moved to another tab, a tab of the user's too: an agent found by its name
    is the session's, and its record follows it, design 2026-12-01, B1; the user's tab stays the user's, since rl closes
    only the tab it made, launch.own_tab), or one whose record ended while the agent ran on, in the tab rl made for it
    (an ended record is not brought back to an agent in a tab of someone else's). The record bound to the live agent, or
    None when no such agent lives."""
    info = herdr.agent(launch.herdr_name(store, name))
    if not info or not info.get("pane_id"):
        return None
    pane, tab = info["pane_id"], info.get("tab_id")
    with store.read() as tx:
        old = _rebind_row(tx.all("Session", name=name))
    if old is None:
        return None
    if old["status"] == "open" and old.get("herdr_pane") == pane:
        return old
    if old["status"] != "open" and launch.own_tab(store, {**old, "herdr_tab": tab}) is None:
        return None
    with store.write() as tx:
        s = _rebind_row(tx.all("Session", name=name))
        if s is None or s["id"] != old["id"]:
            return None
        if s["status"] == "open" and s.get("herdr_pane") == pane:
            return s
        tx.update(s["id"], {"status": "open", "ended_at": None, "herdr_pane": pane, "herdr_tab": tab,
                            "last_active_at": now_utc(), "last_seq": info.get("state_change_seq")})
        tx.event("session.rebound", name, f"its agent lives on in {pane}")
        return tx.require(s["id"], "Session")


def live(store: Store, name: str) -> tuple[dict | None, str | None, dict | None]:
    """(record, pane, agent info) of the session's live agent; (record, None, None) while it is being started or
    when its agent is gone (the record is ended then); (None, None, None) when it has no open record and no live
    agent under its name."""
    with store.read() as tx:
        s = open_record(tx, name)
    if s and s.get("terminal"):
        alive = terminal_coordinator(store) if name == "coordinator" else s
        if alive:
            return alive, None, None
        s = None
    if s and starting(s):
        return s, None, None
    if s:
        pane, info = launch.bound(store, s)
        if info is not None:
            return s, pane, info
    again = rebind(store, name)
    if again:
        pane, info = launch.bound(store, again)
        if info is not None:
            return again, pane, info
    if s:  # its agent is gone: the record ends; the session opens again when it has work
        now, gone = end_gone(store, s)
        if now and not gone and now["status"] == "open" and not starting(now):  # bound again meanwhile: that one
            pane, info = launch.bound(store, now)
            if info is not None:
                return now, pane, info
    return None, None, None


GONE = "its agent is gone"  # the summary of the session.closed event that ends a record whose agent is not there
DELEGATED_CLOSE = "delegated work ended"


def end_gone(store: Store, s: dict) -> tuple[dict | None, bool]:
    """End the record s, whose agent is in no pane and was found under no name (the caller looked, and herdr answered:
    a herdr that does not answer is no judgment): in a write that reads it again first, so a record closed, rebound
    or reopened meanwhile is left as it is. Returns (the record as it is now, whether this ended it). Only the paths
    that may write call it (the observer, the commands); rl status only shows (liveness)."""
    with store.write() as tx:
        now = tx.get(s["id"], "Session")
        gone = bool(now and now["status"] == "open" and now.get("herdr_pane") == s.get("herdr_pane")
                    and now.get("herdr_tab") == s.get("herdr_tab"))
        if gone:
            tx.update(s["id"], {"status": "ended", "ended_at": now_utc()})
            tx.event("session.closed", s["name"], GONE)
    return now, gone


def liveness(store: Store, rows: list[dict]) -> dict[str, str]:
    """Session name -> in | gone | unknown for open session records, asked of herdr and written nowhere: in when its agent
    is in its pane or lives on under its name elsewhere (the observer binds that again), gone when herdr answers
    that none does, unknown when herdr cannot be asked or the session is being started (rl status shows it)."""
    out: dict[str, str] = {}
    problem = herdr.problem()
    for s in rows:
        name = s["name"]
        if s.get("terminal"):
            alive = terminal_alive(s)
            out[name] = "unknown" if alive is None else "in" if alive else "gone"
            continue
        if problem or starting(s):
            out[name] = "unknown"
            continue
        try:
            pane, info = launch.bound(store, s)
            if info is None:
                info = herdr.agent(launch.herdr_name(store, name))
            out[name] = "in" if info else "gone"
        except RLError:
            out[name] = "unknown"
    return out


# -- telling -----------------------------------------------------------------------------------------------------


HOOKLESS = ("pi",)  # hosts with no UserPromptSubmit hook: nothing tells rl that the user typed (design 2026-12-01, B3)
CHANGES = "observer-changes.json"  # session name -> {seq, at}: when the state of a hookless session was last seen to change


def _changes(store: Store) -> dict:
    try:
        found = json.loads((store.project.state_dir / CHANGES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def note_change(store: Store, name: str, seq) -> None:
    """The state of a session that talks with the user (and whose host has no hook that says when the user types) was seen to
    change. Kept in a state file of the observer's, not in the records: a change may be the agent's own turn ending or the
    user typing, and nothing tells which, so a recorded user's word is never inferred from it."""
    data = _changes(store)
    if (data.get(name) or {}).get("seq") == seq:
        return
    data[name] = {"seq": seq, "at": now_utc()}
    try:
        atomic_write(store.project.state_dir / CHANGES, json.dumps(data).encode())
    except OSError:
        pass  # a heuristic: the next change writes it again


def user_talking(store: Store, s: dict) -> bool:
    """The user talked to this session lately: nothing is typed into its pane meanwhile (agents.user_quiet_minutes). Its
    UserPromptSubmit hook notes it (last_user_at); for a host without that hook, the quiet is kept after any change of
    its state the observer saw, which is the user typing or the agent finishing: waiting too long is the safe error."""
    quiet = agents_value(store.project.config, "user_quiet_minutes")
    if _minutes(s.get("last_user_at")) < quiet:
        return True
    if s["name"] in TALKS_WITH_USER and s.get("host") in HOOKLESS:
        return _minutes((_changes(store).get(s["name"]) or {}).get("at")) < quiet
    return False


def _idle_screen(s: dict, pane: str, status: str) -> str | None:
    return herdr.read(pane) if status in ("idle", "done") and s["host"] in launch.UNSEEN else None


def closing_status(s: dict, pane: str | None, info: dict | None) -> str:
    """Check that a delegate is at rest, including dialogs Herdr does not recognize."""
    if info is None or pane is None:
        return "gone"
    status = info.get("agent_status") or "unknown"
    screen = _idle_screen(s, pane, status)
    if screen is not None:
        if not screen.strip():
            return "unknown"
        if launch.unseen(s["host"], screen):
            return "blocked"
    return status


def _status(store: Store, s: dict, pane: str, info: dict) -> tuple[str, dict]:
    """The agent's state as herdr sees it, a dialog herdr reports as idle counted as one (Codex's hook review), and
    the session's record kept up to date (needs_decision, last_seq). The user's typing is not read from a change of
    state: only the UserPromptSubmit hook records it (last_user_at)."""
    status, seq = info.get("agent_status") or "unknown", info.get("state_change_seq")
    changes: dict = {}
    if seq is not None and seq != s.get("last_seq"):
        changes.update(last_seq=seq, last_active_at=now_utc())
        if s["name"] in TALKS_WITH_USER and s.get("host") in HOOKLESS and _minutes(s.get("last_prompt_at")) * 60 > 2 \
                * agents_value(store.project.config, "beat_seconds"):
            note_change(store, s["name"], seq)  # it moved without a prompt of ours
    screen = _idle_screen(s, pane, status) or ""
    dialog, sig = None, None
    if status != "blocked" and launch.unseen(s["host"], screen):
        status = "blocked"
        dialog, sig = f"waits at a dialog herdr does not see ({launch.excerpt(screen, 300)})", launch.dialog_signature(screen)
    elif status == "blocked":
        screen = herdr.read(pane)
        dialog, sig = launch.excerpt(screen, 300), launch.dialog_signature(screen)
    shown, new_dialog = dialog_changes(s, dialog, sig)
    changes.update(shown)
    if changes:
        with store.write() as tx:
            if new_dialog:
                changes["needs_decision_id"] = note_dialog(tx, s, dialog)
            tx.update(s["id"], changes)
        s = {**s, **changes}
    return status, s


def dialog_changes(s: dict, dialog: str | None, sig: str | None = None) -> tuple[dict, bool]:
    """The changes to a session record for the dialog its screen shows now (None: none), and whether it is a new
    instance (design 2026-12-01, B2): a dialog that appears where none was recorded, or one that replaces another (its
    signature is another: launch.dialog_signature, taken from the screen) is a new instance, which gets its own event
    and id; the same dialog redrawn (a timer, a spinner, another option selected) only has its text kept up to date;
    no dialog clears all of it. dialog is the text that shows it, sig what identifies it. One function for every path
    that sees a dialog (a session's opening, the observation, an answer)."""
    if dialog is None:
        return ({"needs_decision": None, "needs_decision_id": None, "needs_decision_sig": None}
                if s.get("needs_decision") or s.get("needs_decision_id") or s.get("needs_decision_sig") else {}), False
    known = s.get("needs_decision")
    new = not known or not launch.same_dialog(s.get("needs_decision_sig"), sig)
    changes = {"needs_decision": dialog} if dialog != known else {}
    if sig is not None and (new or not s.get("needs_decision_sig")):
        changes["needs_decision_sig"] = sig  # a dialog noted before it had one gets it now, without being a new one
    return changes, new


def note_dialog(tx: Tx, s: dict, dialog: str) -> str:
    """Record that the session stands at a new dialog: the session.dialog event, whose id is the instance (the item the
    coordinator gets is about this one; the next dialog is another, however soon it comes)."""
    return tx.event("session.dialog", s["name"], dialog[:300])


def note_host_session(store: Store, s: dict, pane: str, status: str) -> str | None:
    """A session whose record has no host session id (a start-up dialog handled by hand, a Codex that herdr and its hook
    gave none, design 2026-12-01, B7) is asked for it once, when its agent is first at rest and at no dialog: what herdr
    reports, else what the host's status command shows (typed into the input, no model is called). The next opening of
    the session then goes on with this conversation. Once per record, said by a session.id event. A session the user
    talks to has its input to themselves: nothing is typed into it, only what herdr itself reports is asked, at each
    look until it is known. The id noted, or None."""
    if s.get("host_session_id") or s.get("terminal") or status not in ("idle", "done") \
            or s.get("host") not in launch.STATUS or s.get("needs_decision"):
        return None
    if s["name"] in TALKS_WITH_USER:
        found = herdr.session_id(pane)
        if found:
            settle(store, lambda tx: tx.update(s["id"], {"host_session_id": found}))
        return found
    with store.read() as tx:
        if any((e.get("summary") or "").startswith(s["id"]) for e in tx.events("session.id", s["name"])):
            return None

    def asking(tx: Tx) -> None:
        tx.event("session.id", s["name"], f"{s['id']}: its host session id was not known: asked once")
    if not settle(store, asking):  # not noted: asked at the next look, never twice without saying so
        return None
    found = herdr.session_id(pane) or launch.status_id(pane, s["host"])
    if found:
        settle(store, lambda tx: tx.update(s["id"], {"host_session_id": found}))
    return found


TYPE_TRIES = 3
SUBMIT_MS = 8_000
DELIVERY_GRACE_S = 90
FIRST_PROMPT = ":first"
PROMPT_PREFIXES = ("", "reminder:", "usage:")


def _prompt_item(key: str) -> str:
    return key.removeprefix("reminder:").removeprefix("usage:")


def _prompt_tokens(entry: dict) -> list[str]:
    return entry.get("tokens") or [entry["token"]]


@dataclass
class Delivery:
    shown: list[inbox.Item]
    issue: str | None = None
    first: bool = False


def type_items(store: Store, s: dict, pane: str, items: list[inbox.Item], *, first: bool = False,
               moved: str | None = None, tail: str | None = None, reminder: str | None = None,
               text: str | None = None) -> Delivery:
    """Reserve the exact text's items before crossing into Herdr. An interrupted send keeps its lease."""
    token = uuid.uuid4().hex
    shown: list[inbox.Item] = []
    reserved: dict[str, dict] = {}
    previous: dict[str, dict] = {}
    introduction = False
    config = store.project.config

    def reserve(tx: Tx) -> None:
        nonlocal introduction
        shown.clear()
        reserved.clear()
        previous.clear()
        introduction = False
        now = time.time()
        current = open_record(tx, s["name"])
        if not current or current["id"] != s["id"] or tree_is_closing(store.project, current):
            return
        binding = {}
        if current.get("herdr_pane") != pane:
            if not first or not starting(current) or s.get("herdr_pane") != pane:
                return
            binding = {k: s[k] for k in ("herdr_pane", "herdr_tab", "last_active_at", "host_session_id") if k in s}
        live = {i.key(): i for i in inbox.for_recipient(tx, config, s["name"])}
        prior = current.get("prompt_deliveries") or {}
        todo = {k: v for k, v in prior.items() if _prompt_item(k) in live or k == FIRST_PROMPT}
        told, reminded = current.get("told") or {}, current.get("reminded") or {}

        def available(key: str) -> bool:
            last = todo.get(key) or {}
            return last.get("until", 0) <= now and last.get("tries", 0) < TYPE_TRIES

        def add(key: str) -> None:
            if key in todo:
                previous[key] = todo[key]
            old = todo.get(key)
            reserved[key] = {"token": token, "tokens": [*(_prompt_tokens(old) if old else []), token],
                             "at": now, "until": now + DELIVERY_GRACE_S,
                             "tries": (old or {}).get("tries", 0) + 1}

        introduction = first and not current.get("last_prompt_at") and available(FIRST_PROMPT)
        if introduction:
            add(FIRST_PROMPT)
        for requested in sorted(items, key=lambda i: i.type != "session-needs-decision"):
            item = live.get(requested.key())
            if item is None or (item.told_in(told) and not reminder) \
                    or (reminder == "reminder" and item.key() in reminded):
                continue
            key = f"{reminder}:{item.key()}" if reminder else item.key()
            in_flight = any((todo.get(prefix + item.key()) or {}).get("until", 0) > now
                            for prefix in PROMPT_PREFIXES)
            if available(key) and not in_flight:
                add(key)
                shown.append(item)
                if len(shown) == (FIRST_ITEMS if introduction else SHOWN):
                    break
        if reserved or todo != prior:
            tx.update(s["id"], {**binding, "prompt_deliveries": {**todo, **reserved}})

    with handoff():
        if not settle(store, reserve):
            return Delivery([], "prompt reservation could not be recorded")
        if not reserved and (items or first or text is None):
            return Delivery([], "no current items ready for a new prompt (delivery may be pending)")
        if text is None:
            text = (first_prompt(store, s["name"], shown, moved) if introduction else
                    notice_text(shown, tail) if tail else notice_text(shown))
        if reserved:
            text = f"{text} [delivery {token}]"
        try:
            _, info = launch.bound(store, s)
        except RLError:
            info = None
        if not info or info.get("agent_status") not in ("idle", "done"):
            status, why = "refused", "the recorded pane is no longer confirmed idle"
        else:
            try:
                valid = not reserved or _delivery_current(store, s, pane, reserved)
            except RLError:
                valid = False
            if valid:
                status, why = herdr.submit(pane, text, timeout_ms=SUBMIT_MS)
            else:
                status, why = "refused", "the session or prompt reservation changed"
        confirmed = False

        def finish(tx: Tx) -> None:
            nonlocal confirmed
            row = tx.require(s["id"], "Session")
            pending = dict(row.get("prompt_deliveries") or {})
            if status == "refused":
                for key in reserved:
                    if (pending.get(key) or {}).get("token") == token:
                        pending.pop(key)
                        if key in previous:
                            pending[key] = previous[key]
                if reserved:
                    tx.update(s["id"], {"prompt_deliveries": pending})
            else:
                confirmed = not any((pending.get(key) or {}).get("token") == token for key in reserved)
                if not confirmed:
                    outcome = "activity observed; receipt pending" if status == "observed" else f"unconfirmed ({why})"
                    for item in shown:
                        tx.event("notice", item.subject, f"{item.key()} to {s['name']} ({s['id']}): {outcome}")

        saved = settle(store, finish) if reserved else True
    if status == "refused":
        return Delivery(shown, why, introduction)
    if confirmed or (status == "observed" and not reserved):
        return Delivery(shown, first=introduction)
    if status == "observed":
        issue = "prompt activity observed; receipt awaits confirmation"
    else:
        issue = f"prompt delivery unconfirmed ({why}); the current items remain in rl inbox"
    if not saved:
        issue += "; the delivery record is pending"
    return Delivery(shown, issue, introduction)


def _delivery_current(store: Store, row: dict, pane: str, reserved: dict[str, dict]) -> bool:
    with store.read(timeout=1) as tx:
        current = open_record(tx, row["name"])
    if not current or current["id"] != row["id"] or current.get("herdr_pane") != pane or tree_is_closing(store.project, current):
        return False
    if current["name"] in TALKS_WITH_USER and user_talking(store, current):
        return False
    now = time.time()
    pending = current.get("prompt_deliveries") or {}
    return all(pending.get(key) == delivery and delivery["until"] > now for key, delivery in reserved.items())


def _confirm_prompt(tx: Tx, row: dict, token: str, stamp: str) -> None:
    pending = dict(row.get("prompt_deliveries") or {})
    keys = [k for k, delivery in pending.items() if token in _prompt_tokens(delivery)]
    if not keys:
        return
    told, reminded = dict(row.get("told") or {}), dict(row.get("reminded") or {})
    for key in keys:
        if key == FIRST_PROMPT:
            pending.pop(key, None)
            continue
        item = _prompt_item(key)
        for prefix in PROMPT_PREFIXES:
            paired = prefix + item
            if prefix != "reminder:" or paired == key:
                pending.pop(paired, None)
        told.setdefault(item, stamp)
        if key.startswith("reminder:"):
            reminded[item] = stamp
        tx.event("notice", item.split(":")[1], f"{key} to {row['name']}: typed")
    tx.update(row["id"], {"prompt_deliveries": pending, "told": told, "reminded": reminded,
                          **({"last_prompt_at": stamp} if FIRST_PROMPT in keys else {})})


def confirm_prompt(store: Store, sid: str, token: str, budget: float) -> None:
    """A host's input hook observed this particular prompt in this session."""
    settle(store, lambda tx: _confirm_prompt(tx, tx.require(sid, "Session"), token, now_utc()), budget)


def delivered(why: str) -> bool:
    """A type_items outcome that says the text reached the pane (only its record or its confirmation is missing)."""
    return why.startswith(("prompt activity observed", "prompt delivery unconfirmed"))


def wake(store: Store, name: str, open_it: bool = True, closures: frozenset[str] = frozenset()) -> str:
    """Tell a session what waits on it that it was not told yet (the six cases of 3.2), opening it when it has no
    live session and something waits on it (open_it). One line for the command's output; never raises."""
    with handoff(), gitops.work_only():  # a handoff tells work: what only reports is not computed for it
        return _wake(store, name, open_it, closures)


def _wake(store: Store, name: str, open_it: bool, closures: frozenset[str]) -> str:
    if name == "user":
        return "the user: it is in their to-do list (rl status); the coordinator asks them"
    try:
        if name == "coordinator":
            t = terminal_coordinator(store)
            if t:
                with store.read() as tx:
                    items = untold(tx, store.project.config, name, t, closures=closures)
                    waiting = inbox.work(inbox.for_recipient(tx, store.project.config, name))
                return terminal_line(t) if items else (f"{name}: told already" if waiting
                                                       else f"{name}: no current items to deliver")
        problem = herdr.problem()
        if problem:
            with store.read() as tx:
                waiting = inbox.for_recipient(tx, store.project.config, name)
            if not waiting:
                return f"{name}: nothing waits on it"
            return (f"could not notify {name}: {problem}; {SAVED.format(name=name)}; remedy: rl session open {name} (in a "
                    f"herdr pane), rl session open {name} --print for the command that starts it by hand in a terminal, "
                    "or rl resume")
        s, pane, info = live(store, name)
        if s is not None and tree_is_closing(store.project, s):
            return f"{name}: its previous session is closing; the new request remains open"
        if s is not None and pane is None:
            return f"{name}: being started by another command; it reads its pack when it is up"
        if s is None:
            with store.read() as tx:
                items = inbox.has_work(inbox.for_recipient(tx, store.project.config, name))
                manual = name == "coordinator" and hand_closed(tx, name) and any(
                    i.type == "tree-approval" for i in items)
            if manual:
                return f"{name}: manually closed; the tree approval remains in rl inbox"
            if not items:
                return f"{name}: no work waits on it"  # (a notice to stop is for a session that lives: C4)
            if not open_it:
                return f"{name}: has work but no open session (rl session open {name})"
            return open_session(store, name, items)
        status, s = _status(store, s, pane, info)
        with store.read() as tx:
            items = untold(tx, store.project.config, name, s, closures=closures)
            waiting = inbox.for_recipient(tx, store.project.config, name)
        if status == "blocked":
            if name == "coordinator":
                return f"{name} waits at a dialog ({(s.get('needs_decision') or '')[:200]}): the user answers it"
            told = wake(store, "coordinator") if items else "nothing new for it"
            return (f"{name} waits at a dialog ({(s.get('needs_decision') or '')[:200]}); the coordinator decides it "
                    f"(rl agent dialog {name}): {told}")
        if not items:
            return f"{name}: told already" if inbox.work(waiting) or closures else f"{name}: no current items to deliver"
        if status in ("working", "unknown"):
            n = len(inbox.work(items))
            return (f"{name} is working: its Stop hook hands it {n} new item(s) when it ends its turn" if n else
                    f"{name} is working: its session closing instructions are in rl inbox")
        if name in TALKS_WITH_USER and user_talking(store, s):
            who = "the coordinator" if name == "coordinator" else "the tree builder"
            return f"the user is talking to {who}: it gets the news when the user speaks next or when it ends its turn"
        delivery = type_items(store, s, pane, items, first=not s.get("terminal"))
        why = delivery.issue
        if why is None:
            return f"{name}: told " + ", ".join(f"{i.type} {i.subject}" for i in delivery.shown)
        return f"{name}: {why}" if delivered(why) else f"could not notify {name}: {why}; {SAVED.format(name=name)}"
    except RLError as exc:
        return (f"could not notify {name}: {exc.message[:300]}; {SAVED.format(name=name)}; remedy: rl session open "
                f"{name} or rl resume")


def wake_all(store: Store, names: list[str], closures: list[inbox.Item] | None = None) -> list[str]:
    """wake for each recipient once, in order (the coordinator last: what the others do may be news to it)."""
    seen = list(dict.fromkeys(n for n in names if n))
    seen.sort(key=lambda n: n == "coordinator")
    if seen:
        with gitops.work_only():
            gitops.warm(store)
    keys: dict[str, set[str]] = {}
    for item in closures or ():
        keys.setdefault(item.to, set()).add(item.key())
    return [wake(store, n, closures=frozenset(keys.get(n, ()))) for n in seen]


# -- opening and closing -----------------------------------------------------------------------------------------


def hand_closed(tx: Tx, name: str) -> bool:
    """Whether the session's last closing was rl session close (closed by hand) and nothing opened it since: the
    observer leaves it closed (design 2026-11-30 bugfix 010-012, 2.4). A pane closed in herdr reads as gone."""
    closed = [e for e in tx.all("Event", type="session.closed", entity_id=name)]
    opened = [e for e in tx.all("Event", type="session.opened", entity_id=name)]
    if not closed or closed[-1]["summary"] != "closed by hand":
        return False
    return not opened or opened[-1]["seq"] < closed[-1]["seq"]


def latest_row(tx: Tx, name: str) -> dict | None:
    rows = tx.all("Session", name=name)
    return rows[-1] if rows else None


def delivery_lost(tx: Tx, name: str) -> bool:
    """A vanished or reclaimed pane may have received work that now needs to reach a successor."""
    closed = tx.events("session.closed", name)
    opened = tx.events("session.opened", name)
    return bool(closed) and closed[-1].get("summary") in (GONE, DELEGATED_CLOSE) and (
        not opened or opened[-1]["seq"] < closed[-1]["seq"])


def undelivered(tx: Tx, config: dict, name: str) -> list[inbox.Item]:
    """Work that should reach the next session, including work received during the last pane's retirement."""
    told = {} if delivery_lost(tx, name) else (latest_row(tx, name) or {}).get("told") or {}
    return [i for i in inbox.has_work(inbox.for_recipient(tx, config, name)) if i.type == "tree-approval" or not i.told_in(told)]


def open_session(store: Store, name: str, items: list[inbox.Item] | None = None,
                 expect: str | None = None) -> str:
    """Open a session (_open_session), its bookkeeping writes within one handoff deadline."""
    with handoff():
        return _open_session(store, name, items, expect)


def _open_session(store: Store, name: str, items: list[inbox.Item] | None = None,
                  expect: str | None = None) -> str:
    """Open a session in its own herdr tab with its role's first usable entry, in its folder. It resumes the
    last host conversation when the entry and directory match. Its first prompt points it to its pack.
    expect (the observer's opening, design 2026-11-30 bugfix 010-012, 2.4): the id of the session record the
    observer saw last ('' for none); the opening is made only when, in its own write, that is still the latest,
    the session was not closed by hand and work not told to it still waits."""
    actor = parse(name)
    approvals = {i.key() for i in items or [] if i.type == "tree-approval"}
    with store.read() as tx:
        current = open_record(tx, name)
        if current:
            return f"{name}: runs already ({current.get('herdr_pane') or 'being started'})"
        items = items if items is not None else inbox.work(inbox.for_recipient(tx, store.project.config, name))
    entry = choose_entry(store, actor.role)
    if entry is None:
        return (f"could not open {name}: no usable model entry for the {actor.role} (models.{actor.role}); "
                f"{SAVED.format(name=name)}")
    with store.write() as tx:
        if open_record(tx, name):  # opened meanwhile by another command: that one runs
            return f"{name}: being started by another command"
        if expect is not None:
            last = latest_row(tx, name)
            if (last or {}).get("id", "") != expect or hand_closed(tx, name):
                return f"{name}: changed meanwhile; not opened"
            items = undelivered(tx, store.project.config, name)
            if name == "coordinator" and not any(i.key() in approvals for i in items):
                return f"{name}: no tree approval awaits receipt; not opened"
            if not items:
                return f"{name}: nothing undelivered any more; not opened"
        cwd, moved = place(store, tx, name)
        rows = tx.all("Session", name=name)
        resume = _resume_id(rows, entry, cwd)
        sid = tx.next_id("Session")
        s = tx.create("Session", {"id": sid, "name": name, "role": actor.role, "subject": actor.subject or "project",
                                  "host": entry.entry, "entry": str(entry), "model": entry.model,
                                  "effort": entry.effort, "status": "open", "cwd": cwd,
                                  "conversations": 1 + sum(o.get("conversations") or 0 for o in rows)})
        tx.event("session.opened", name, f"{entry} in {cwd}" + (f", going on with {resume}" if resume else "")
                 + (f" ({moved})" if moved else "")
                 + (f" by the observer (undelivered {items[0].key()})" if expect is not None and items else ""))
    try:
        started = launch.start_agent(store, s, resume=resume)
    except RLError as exc:
        with store.write() as tx:
            tx.update(sid, {"status": "ended", "ended_at": now_utc()})
            tx.event("session.failed", name, exc.message[:300])
        if exc.details.get("herdr_code") == "agent_name_taken":  # not a thing to run again: say what holds the name
            try:
                alive = herdr.agent(launch.herdr_name(store, name)) or {}
            except RLError:
                alive = {}
            return (f"could not open {name}: an agent with its herdr name is alive" +
                    (f" in {alive['pane_id']}" if alive.get("pane_id") else "") + ", in a tab rl did not make for it, so "
                    f"rl closes nothing there; close that pane in herdr (or let it finish), then rl session open {name}; "
                    f"{SAVED.format(name=name)}")
        return f"could not open {name}: {exc.message[:300]}; {SAVED.format(name=name)}; remedy: rl session open {name}"
    # a new fresh budget for what is written now: the agent's start (up to 90 s) is not part of the time the writes after it
    # may wait for the store (design 2026-12-01, B6)
    _HANDOFF.set(time.monotonic() + NOTICE_BUDGET_S)
    bind = {"herdr_tab": started["tab"], "herdr_pane": started["pane"], "last_active_at": now_utc(),
            **({"host_session_id": started["host_session"]} if started["host_session"] else {})}
    # what the record keeps of a dialog is what its screen shows and that screen's signature, the same as the observer
    # keeps (the line that tells a human how to decide it is for the command's output only, never an identity)
    seen = started.get("dialog") or ""
    shown_text = launch.excerpt(seen, 300) if seen else started["waiting"]
    shown, new_dialog = dialog_changes(s, shown_text if started["waiting"] else None,
                                       launch.dialog_signature(seen) if seen else None)

    def bound_it(tx: Tx) -> None:
        tx.update(sid, {**bind, **shown, **({"needs_decision_id": note_dialog(tx, s, shown_text)}
                                           if new_dialog else {})})
    unbound = not settle(store, bound_it)  # the pane is started: noting it never starts another (2.3)
    s = {**s, **bind, **shown}
    if started["waiting"]:
        said = f"{name}: opened, waits at a dialog ({started['waiting'][:200]})"
        if unbound:
            return said + "; the record of its pane could not be written"
        if name == "coordinator":  # the dialog of the coordinator's own session is the user's to answer
            return said + ": yours to answer in its pane (rl status shows it)"
        # the coordinator decides it (the item of B2 is on its list now): told by this command, not left to the observer's
        # next beat (design 2026-12-01, B4); its first prompt is typed once the dialog is answered (rl agent answer)
        told = wake(store, "coordinator")
        return f"{said}; the coordinator decides it (rl agent dialog {name}): {told}"
    if unbound:  # herdr reuses pane ids: type only into the agent that is still this session's own
        pane, info = launch.bound(store, s)
        if info is None or info.get("agent_status") == "blocked":
            return (f"{name}: its pane was started ({started['pane']}) but the record of it could not be written; "
                    "its first prompt was not typed (the pane no longer shows its agent ready); rl session open "
                    f"{name} finds it again")
    why = type_items(store, s, started["pane"], items, first=True, moved=moved).issue
    if unbound:
        return (f"{name}: its pane was started ({started['pane']}) but the record of it could not be written; its "
                "first prompt " + ("was typed" if why is None else why if delivered(why) else f"was not typed: {why}"))
    return f"{name}: opened ({entry})" + ("" if why is None else f"; its first prompt: {why}")


FIRST_ITEMS = 3  # the items a first prompt shows (and, with it, the ones noted as told: the rest are told next time)


def first_prompt(store: Store, name: str, items: list[inbox.Item], moved: str | None = None) -> str:
    """What a session is told when it starts: who it is, to read its pack, and its first items (FIRST_ITEMS of them: the
    caller notes as told those it passes with the text, design 2026-12-01, B4, never the ones the text left out)."""
    rl = launch.rl_command(store.project)
    return (f"{NOTICE} You are {name}. Run `{rl} pack` and work from what it prints; `{rl} inbox` lists what "
            "waits on you. ") + (f"({moved}.) " if moved else "") + " | ".join(
                notice_line(i) for i in items[:FIRST_ITEMS])


def deliver_first(store: Store, name: str) -> str | None:
    """A session that was opened at a dialog, so that its first prompt was not typed, gets it once the dialog is
    answered (rl agent answer), even if nothing waits on it yet; a session that was typed anything is not told it again
    (design 2026-12-01, B4). None when it is typed or nothing was due, else why not."""
    with store.read() as tx:
        s = open_record(tx, name)
        if s is None or s.get("last_prompt_at") or s.get("terminal"):
            return None
        items = inbox.work(inbox.for_recipient(tx, store.project.config, name))
    pane, info = launch.bound(store, s)
    if info is None or info.get("agent_status") not in ("idle", "done"):
        return None  # not at rest: the observer types what waits for it when it is
    note_host_session(store, s, pane, info["agent_status"])  # at rest at last: its conversation's id, once
    return type_items(store, s, pane, items, first=True).issue


@contextlib.contextmanager
def _tree_close_lock(project: Project):
    """Use a nonblocking lock so an interrupted close cannot race another close after a lease expires."""
    with (project.state_dir / "tree-builder-close.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def tree_is_closing(project: Project, row: dict) -> bool:
    until = row.get("tree_closing_until")
    if not until:
        return False
    if until > time.time():
        return True
    with _tree_close_lock(project) as acquired:
        return not acquired


def tree_close_status(store: Store, row: dict) -> str:
    """Readiness shared by the observer and the command that closes the bound instance."""
    if row.get("terminal") or starting(row):
        return "unavailable"
    if problem := herdr.problem():
        return problem
    pane, info = launch.bound(store, row)
    if info is None and herdr.agent(launch.herdr_name(store, row["name"])) is not None:
        return "its current agent could not be identified"
    identity = (info or {}).get("agent_session") or {}
    if row.get("host_session_id") and identity.get("value") and str(identity["value"]) != row["host_session_id"]:
        return "its host conversation changed"
    status = closing_status(row, pane, info)
    if status != "gone" and user_talking(store, row):
        return "the user is talking to it"
    return status


def _close_tree(store: Store, row: dict, route: str) -> str:
    with _tree_close_lock(store.project) as acquired:
        if not acquired:
            return f"{row['name']}: a close is already in progress; retry rl tree receive {route}"
        return _close_tree_locked(store, row, route)


def _close_tree_locked(store: Store, row: dict, route: str) -> str:
    """Claim the current request and close only the bound tab outside the database lock."""
    name, sid = row["name"], row["id"]

    def eligible(tx: Tx, current: dict | None) -> bool:
        return bool(current and current["id"] == sid and any(
            i.type == "close-session" and i.subject == route and i.extra.get("rev") == sid
            for i in inbox.for_recipient(tx, store.project.config, "coordinator")))

    def retry(reason: str) -> str:
        with store.write() as tx:
            current = open_record(tx, name)
            if eligible(tx, current) and (current.get("tree_closing_until") or 0) <= time.time():
                tx.update(sid, {"tree_close_retry": (current.get("tree_close_retry") or 0) + 1})
        return f"{name}: left open ({reason}); retry rl tree receive {route}"

    with store.read() as tx:
        if not eligible(tx, open_record(tx, name)):
            return f"{name}: the approval has no current session to close"
    try:
        status = tree_close_status(store, row)
        if status == "gone":
            _, ended = end_gone(store, row)
            return f"{name}: its agent is gone; " + ("its record ended" if ended else "its record changed")
        if status not in ("idle", "done"):
            return retry(status)
        tab = launch.own_tab(store, row)
        if not tab or tree_close_status(store, row) not in ("idle", "done"):
            return retry("the tab could not be verified idle")
    except RLError as exc:
        return retry(exc.message[:200])

    # This transaction orders opening a new request and claiming this close. A new request which
    # wins keeps the pane; a request opened after the claim will get an instance once this one ends.
    with store.write() as tx:
        current = open_record(tx, name)
        if not eligible(tx, current) or (current.get("tree_closing_until") or 0) > time.time() or current.get("herdr_tab") != tab \
                or current.get("herdr_pane") != row.get("herdr_pane") or user_talking(store, current):
            return f"{name}: left open (its session or work changed); retry rl tree receive {route}"
        until = time.time() + 90
        tx.update(sid, {"tree_closing_until": until})
    failed = None
    try:
        pane, info = launch.bound(store, row)
        if closing_status(row, pane, info) not in ("idle", "done") or info.get("tab_id") != tab:
            failed = "the tab is no longer idle"
        else:
            # Hookless hosts have a quiet-period heuristic in addition to the durable hook timestamp.
            with store.read(timeout=1) as tx:
                checked = open_record(tx, name)
            quiet = bool(checked and user_talking(store, checked))
            with store.read(timeout=1) as tx:
                current = open_record(tx, name)
            if (quiet or not current or current["id"] != sid or current.get("tree_closing_until") != until
                    or _minutes(current.get("last_user_at")) < agents_value(store.project.config, "user_quiet_minutes")):
                failed = "the session or its close changed"
            else:
                # Recheck the live occupant at the host boundary after checking the recorded user activity.
                # Herdr's tab.close takes a tab ID only, so the host checks and close are distinct requests.
                pane, info = launch.bound(store, current)
                if closing_status(current, pane, info) not in ("idle", "done") or info.get("tab_id") != tab:
                    failed = "the tab is no longer idle"
                else:
                    herdr.call("tab", "close", tab, timeout=30)
    except RLError as exc:
        failed = exc.message[:200]
    with store.write() as tx:
        current = open_record(tx, name)
        if current and current["id"] == sid and current.get("tree_closing_until") == until:
            if failed:
                tx.update(sid, {"tree_closing_until": None, "tree_close_retry": (current.get("tree_close_retry") or 0) + 1})
            else:
                tx.update(sid, {"status": "ended", "ended_at": now_utc(), "tree_closing_until": None})
                tx.event("session.closed", name, DELEGATED_CLOSE)
        from .tree import pending_request
        pending = pending_request(tx)
    if failed:
        return f"{name}: left open ({failed}); retry rl tree receive {route}"
    if pending and pending["state"] == "open":
        next_session = wake(store, name)
        focus(store, name)
        return f"{name}: closed ({route} received); {next_session}"
    return f"{name}: closed ({route} received)"


def close(store: Store, name: str, why: str, force: bool = False, expect: str | None = None,
          tree_route: str | None = None) -> str:
    """Close a session with its tab, only while its agent is seen idle or done, or is gone (force: whatever it does;
    rl session close --force). Its live agent is looked up by name first, so a stale pane id does not make a working
    agent look gone. When herdr cannot answer, the record stays open."""
    with store.read() as tx:
        s = open_record(tx, name)
    if s is None:
        return f"{name}: not open"
    if name == TREE_BUILDER and expect is not None:
        if not tree_route or s["id"] != expect:
            return f"{name}: use rl tree receive for the bound approval"
        return _close_tree(store, s, tree_route)
    recorded_why = DELEGATED_CLOSE if expect is not None else why
    if expect is not None:
        if s["id"] != expect:
            return f"{name}: left open (session changed from {expect} to {s['id']})"
        if not _can_close_delegation(store, s):
            return f"{name}: left open (its delegated work is still open or it has other work)"
    if s.get("terminal"):
        if terminal_alive(s) and not force:
            return f"{name}: left open (it runs in a terminal); quit it there, or rl session close {name} --force"
        with store.write() as tx:
            tx.update(s["id"], {"status": "ended", "ended_at": now_utc()})
            tx.event("session.closed", name, recorded_why)
            left = _work_left(tx, name)
        return f"{name}: closed ({why}){left}"
    try:
        pane, info = launch.bound(store, s)
        if info is None:  # its pane id may have gone stale while its agent lives on in its tab
            again = rebind(store, name)
            if again is not None:
                if expect is not None and again["id"] != expect:
                    return f"{name}: left open (session changed from {expect} to {again['id']})"
                s = again
                pane, info = launch.bound(store, s)
        status = closing_status(s, pane, info) if expect is not None else (
            (info or {}).get("agent_status") or ("gone" if info is None else "unknown"))
        safe = ("idle", "done") if expect is not None else ("idle", "done", "gone")
        if status not in safe and not force:
            return (f"{name}: left open ({status}); see rl inbox for the closing instruction" if expect is not None else
                    f"{name}: left open ({status}); rl session close {name} when it is idle")
        tab = launch.own_tab(store, s)
        if expect is not None:
            if not tab:
                return f"{name}: left open (its tab could not be identified)"
            bound_pane, live = launch.bound(store, s)
            if closing_status(s, bound_pane, live) not in ("idle", "done") or live.get("tab_id") != tab:
                return f"{name}: left open (no longer seen idle); see rl inbox for the closing instruction"
            if not _can_close_delegation(store, s):
                return f"{name}: left open (its session or work changed)"
        if tab:
            herdr.call("tab", "close", tab, timeout=30)
    except RLError as exc:
        return f"{name}: not closed ({exc.message[:200]})"
    with store.write() as tx:
        if tx.require(s["id"], "Session")["status"] != "open":
            return f"{name}: its session record already ended"
        tx.update(s["id"], {"status": "ended", "ended_at": now_utc()})
        tx.event("session.closed", name, recorded_why)
        left = _work_left(tx, name)
    return f"{name}: closed ({why}){left}"


def _work_left(tx: Tx, name: str) -> str:
    """What a closed session leaves: its work is still its own, and it opens again when it has something to do."""
    if name == "coordinator" or finished(tx, name):
        return ""
    rec = subject_of(tx, name)
    return (f"; {rec['id'] if rec else 'its work'} stays with it: it is opened again when there is something for "
            "it to do")


def _can_close_delegation(store: Store, s: dict) -> bool:
    with store.read() as tx:
        return any(i.type == "close-session" and i.extra["rev"] == s["id"]
                   for i in inbox.all_items(tx, store.project.config))


def handoff_closures(store: Store, task_ids: list[str], review_id: str | None) -> list[inbox.Item]:
    """Closing instructions for the delegations ended by this handoff."""
    if not task_ids and not review_id:
        return []
    with store.read() as tx:
        subjects = set(task_ids)
        if review_id:
            subjects.add(review_id)
        for tid in task_ids:
            subjects.update(r["id"] for r in tx.all("Ticket", task_id=tid) if r["kind"] == "review")
        return [i for i in inbox.all_items(tx, store.project.config) if i.type == "close-session" and i.subject in subjects]


def ensure_coordinator(store: Store) -> str:
    """The coordinator's pane: its live session, bound again when its record went stale, else a new one. When herdr
    cannot answer, nothing is closed, bound or started, and the line says so (rl resume again looks again)."""
    t = terminal_coordinator(store)
    if t:
        return terminal_line(t)
    try:
        s, pane, _ = live(store, "coordinator")
    except RLError as exc:
        return f"the coordinator's pane could not be checked ({exc.message[:200]}); rl resume again looks again"
    if s and pane:
        return f"the coordinator runs in pane {pane}"
    if s:
        return "the coordinator is being started"
    return open_session(store, "coordinator")


def print_command(store: Store, name: str) -> str:
    """How to open a session by hand without herdr (rl session open NAME --print)."""
    actor = parse(name)
    entry = choose_entry(store, actor.role)
    if entry is None:
        return f"# no usable model entry for the {actor.role} (models.{actor.role})"
    with store.read() as tx:
        cwd = folder(store, tx, name)
    args = launch.launch_args(store, entry, actor.role, name, str(uuid.uuid4()) if entry.entry != "codex" else None)
    env = {"SMOOTH_RESEARCH_PROJECT": str(store.project.root), "SMOOTH_RESEARCH_SESSION": name,
           **({"SMOOTH_RESEARCH_CHECKOUT": cwd} if cwd != str(store.project.root) else {})}
    return (f"cd {shlex.quote(cwd)} && " + " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items()) + " "
            + " ".join(shlex.quote(a) for a in [adapters.EXECUTABLES[entry.entry], *[a for a in args if a]])
            + f"   # then tell it: run `{launch.rl_command(store.project)} pack`")


def rows(store: Store) -> list[str]:
    """rl session list: the open sessions, whether their work ended, and who has work but no session."""
    with store.read() as tx:
        opened = [s for s in tx.all("Session") if s["status"] == "open"]
        items = inbox.all_items(tx, store.project.config)
        lines = []
        for s in opened:
            done = " · its work ended (rl session close " + s["name"] + ")" if s["name"] != TREE_BUILDER and finished(tx, s["name"]) else ""
            if s["name"] == TREE_BUILDER:
                commands = [i.cmd for i in items if i.frm == TREE_BUILDER and
                            (i.type == "tree-approval" or
                             (i.type == "close-session" and i.extra["rev"] == s["id"]))]
                if commands:
                    done = " · " + ", ".join(dict.fromkeys(commands))
            rec = subject_of(tx, s["name"]) if s["name"] not in TALKS_WITH_USER else None
            mine = [i for i in items if i.to == s["name"]]
            on = f" · on {rec['id']} ({rec.get('state') or rec.get('status')})" if rec else ""
            todo = f" · {len(mine)} to do: {mine[0].type} {mine[0].subject}" if mine else " · nothing to do now"
            ask = f" · at a dialog: {s['needs_decision'][:120]}" if s.get("needs_decision") else ""
            where = (f"terminal pid {(s.get('terminal') or {}).get('pid')}" if s.get("terminal") else
                     f"pane {s.get('herdr_pane') or '-'}")
            lines.append(f"{s['name']} {s['entry']} {where} since "
                         f"{(s.get('created_at') or '')[:16]}{on}{todo}{ask}{done}")
        names = {s["name"] for s in opened}
        idle = sorted({i.to for i in inbox.has_work(items) if i.to not in names and i.to != "user"})
    lines += [f"{n}: has work, no open session (rl session open {n})" for n in idle]
    return lines or ["no sessions"]
