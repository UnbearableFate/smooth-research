"""Who is calling: the session a command runs in, from the environment rl gives each pane it opens.

A session is one role on one thing: the coordinator on the project, a scientist on a hypothesis (the whole test of
it, from its release to its verdict), a researcher on a task, a reviewer on a review round, an advisor on an advice
ticket, the tree builder on the hypothesis tree's draft. Its name is <role>-<subject> (scientist-H1,
researcher-T-0042, reviewer-RV-0036); the coordinator's is "coordinator" and the tree builder's "tree-builder"
(role tree: its model list is models.tree; design 2026-11-29 tree builder). A scientist is named after its
hypothesis by the label (design 2026-11-28 ownership, 3.3); in older records it is named after its task
(scientist-T-0040), and both are read. Commands outside a session (a person at a
shell, tests) name the session with --as.

Who runs a command is recorded with every event (Event.actor) and is never refused or flagged: any session may run
any command (AGENTS.md, principle 2).
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from .schema import ROLES, TASK_DONE
from .util import RLError

ENV_SESSION = "SMOOTH_RESEARCH_SESSION"  # the session name
ENV_SESSION_INSTANCE = "SMOOTH_RESEARCH_SESSION_INSTANCE"
ENV_PROJECT_HINT = "SMOOTH_RESEARCH_PROJECT"
TREE_BUILDER = "tree-builder"  # the session that drafts the tree with the user (role tree)
TALKS_WITH_USER = ("coordinator", TREE_BUILDER)  # the sessions the user talks to in their pane


@dataclass(frozen=True)
class Actor:
    name: str
    role: str
    subject: str | None

    def __str__(self) -> str:
        return self.name


def session_name(role: str, subject: str | None) -> str:
    if role == "tree":
        return TREE_BUILDER
    return "coordinator" if role == "coordinator" else f"{role}-{subject}"


def parse(name: str) -> Actor:
    name = name.strip()
    if name in ("coordinator", "user"):
        return Actor(name, name, None)
    if name == TREE_BUILDER:
        return Actor(name, "tree", None)
    role, _, subject = name.partition("-")
    if role not in ROLES or not subject:
        raise RLError("INVALID", f"{name!r} is not a session name: <role>-<subject> with role one of "
                                 f"{', '.join(ROLES)} (scientist-H1, researcher-T-0042, reviewer-RV-0036), or "
                                 f"coordinator, or {TREE_BUILDER}")
    return Actor(name, role, subject)


def current(explicit: str | None = None) -> Actor | None:
    """The calling session: --as (any value given, an empty one too, is parsed), else the pane's environment; None
    outside any session."""
    if explicit is not None:
        return parse(explicit)
    name = os.environ.get(ENV_SESSION)
    return parse(name) if name else None


def need(actor: Actor | None, *roles: str, what: str = "this", flags=None) -> Actor:
    """The calling session. Without one nothing could say who recorded the step, so the command is refused. The
    roles are the ones that usually do the step: they are named for the reader only; a session of another role does
    it all the same and nothing is flagged (its name is on the event)."""
    if actor is None:
        raise RLError("INVALID", f"{what} is recorded with the session that does it: run it in a session's pane "
                                 f"(it sets {ENV_SESSION}), or name the session with --as <name>")
    return actor


def is_role(actor: Actor | None, *roles: str) -> bool:
    return actor is not None and actor.role in roles


# -- a scientist and its hypothesis ---------------------------------------------------------------------------


def scientist_of(task: dict) -> str:
    """The scientist session of a hypothesis task: named after its hypothesis and written on the task when it is
    made (scientist-H1); in older records, and on phase and tree tasks, the one named after the task."""
    return task.get("scientist_session") or session_name("scientist", task["id"])


def _held_by(tx, held: dict[str, list[dict]] | None, name: str) -> list[dict]:
    """The tasks a session holds: from the table the caller has, else (in a read transaction) from one built once for
    every session asked about in it, else asked for."""
    if held is not None:
        return held.get(name, [])
    if tx.writable:
        return tx.all("Task", holder=name)

    def table() -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for t in tx.all("Task"):
            if t.get("holder"):
                out.setdefault(t["holder"], []).append(t)
        return out
    return tx.memo("tasks-by-holder", table).get(name, [])


def task_of(tx, who: Actor | str | None, held: dict[str, list[dict]] | None = None) -> dict | None:
    """The task a session is on. For researcher-T-x: T-x while it is unfinished and nobody else took it, else the
    newest unfinished task it holds (a follow-up it recorded under the hypothesis), else T-x (T-x of scientist-T-x
    in older records). For a scientist named after its hypothesis, the hypothesis task that tests it: the unfinished
    one it holds, else an unfinished released one, else the newest it held; a queued or never-held one only when
    there is no other (a retest queued meanwhile takes the session neither from its current task nor from the one
    that just ended: design 11, items 15 and 16). None for the coordinator, a reviewer or an advisor, and for a name
    that leads to no task. held (session name -> the tasks it holds): when the caller has every task in hand, the
    researcher's other tasks come from it, not from a scan of the label per call (design 2026-12-01, A5); a read
    transaction builds that table once for all the sessions it asks about."""
    actor = parse(who) if isinstance(who, str) else who
    if actor is None or not actor.subject or actor.role not in ("scientist", "researcher"):
        return None
    try:
        if actor.subject.startswith("T-"):
            own = tx.get(actor.subject, "Task")
            if actor.role == "researcher" and (own is None or own["state"] in TASK_DONE
                                               or own.get("holder") not in (None, actor.name)):
                more = [t for t in _held_by(tx, held, actor.name) if t["state"] not in TASK_DONE]
                if more:
                    return max(more, key=lambda t: t["id"])
            return own
        if actor.role != "scientist":
            return None
        from . import labels
        hid = labels.resolve(tx, actor.subject)
        if tx.get(hid, "Hypothesis") is None:
            return None
    except RLError:
        return None
    tasks = sorted((t for t in (tx.get(e["id"], "Task") for e in tx.inc(hid, "targets") if e["label"] == "Task")
                    if t and t["kind"] == "hypothesis"), key=lambda t: t["id"])
    mine = [t for t in tasks if scientist_of(t) == actor.name] or tasks
    unfinished = [t for t in mine if t["state"] not in TASK_DONE]
    held = [t for t in unfinished if t.get("holder") == actor.name]
    released = [t for t in unfinished if t["state"] != "queued"]
    was_on = [t for t in mine if any(h.get("holder") == actor.name for h in t.get("holders") or [])]
    return (held or released or was_on or mine or [None])[-1]
