"""Host hook handlers shared by Claude Code and Codex (both pass JSON on stdin; design 2026-11-27, 3.1, 3.2).

- SessionStart: in a session rl opened, who it is and to read its pack; in a person's own session in a project, a
  pointer to `rl resume` and `rl status`; elsewhere, that the plugin is there.
- Stop: in a session rl opened, the to-do items it was not told of yet are handed to it as it ends its turn
  (decision: block, with them as the reason), and noted as told, so the same item never stops it twice and nothing
  loops. While it goes on because of this (stop_hook_active), only items that came meanwhile stop it again.
- UserPromptSubmit (the coordinator and the tree builder, whom the user talks to): when the user speaks, the items
  not told yet are added to the prompt, and the time is noted, so that commands do not type into the pane while the
  user talks to it (3.2, case 5).

A hook never refuses the agent anything and never fails: whatever goes wrong, it lets the turn end as it would.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path

from . import gitops, launch
from .launch import rl_command
from .project import find_project
from .roles import ENV_SESSION, ENV_SESSION_INSTANCE, TALKS_WITH_USER
from .util import RLError, now_utc

NOTICE = "[smooth-research]"
HOOK_BUDGET_S = 20.0  # a hook notes what it handed over within this, well inside the hosts' hook timeouts
SHOWN = 4  # items handed over at once (13: at most four, one line each); the rest are in rl inbox


# What a hook says when the records cannot be used for a reason the user must act on (a library that is not the locked
# one, records another plugin has to open): a message the host shows, never a block. A busy store or no project is nothing to say.
SAY = ("ENGINE", "OPEN_FAILED", "UPGRADE_NEEDED", "SWITCH_FAILED", "UNSUPPORTED")


def _refused(exc: RLError) -> dict:
    return {"systemMessage": f"smooth-research hook: {exc.message}"} if exc.code in SAY else {}


def _event(raw: str) -> dict:
    try:
        event = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        event = {}
    return event if isinstance(event, dict) else {}


def session_start(host: str, raw: str) -> dict:
    event = _event(raw)
    rl = rl_command()
    cwd = Path(event.get("cwd") or ".").resolve()
    try:
        project = find_project(start=cwd)
    except RLError as exc:
        if exc.code != "NO_PROJECT":
            return _out("SessionStart", f"Smooth Research project found, but `{rl} status` fails: {exc.message}")
        return _out("SessionStart", f"Smooth Research is available (CLI: {rl}); use its skill to start or resume an "
                                    "ML research project." + _link_hint(rl))
    rl = rl_command(project)
    name = os.environ.get(ENV_SESSION)
    if name:
        trouble = _note_host_session(project, name, event)
        return _out("SessionStart", f"Smooth Research project at {project.root} (CLI: {rl}). You are the session "
                                    f"{name}. Run `{rl} pack` first and work from what it prints; `{rl} inbox` lists "
                                    "what waits on you. When nothing waits on you, you may end your turn (work "
                                    "handed to you is announced to you, and `rl inbox` lists it any time) or go on with "
                                    "independent work." + _which_rl(project) + trouble)
    return _out("SessionStart", f"Smooth Research project at {project.root} (CLI: {rl}). Use the smooth-research "
                                f"skill: `{rl} status` shows the project; `{rl} resume` runs it (the coordinator's "
                                "pane, the sessions with work, the observer)." + _link_hint(rl) + _which_rl(project)
                + "".join(f"\n- configuration: {w}" for w in project.warnings))


def _which_rl(project) -> str:
    """When this host's plugin is not the code the project runs: which is which, and how to switch (the user's
    choice, design 2026-11-30, 4.2)."""
    pin, why = launch.read_pin(project)
    host = launch.ARRIVED_FROM or launch.own_rl()
    if not host:
        return ""
    if why:
        return (f" The project's choice of rl (research/state/rl) is unusable: {why}; this host's plugin runs. To "
                f"choose it: `{host} upgrade --use-this`.")
    if pin and launch.ARRIVED_FROM:
        return (f" This host's plugin is {host} (build {launch.rl_build(host)}); the project uses {pin} (build "
                f"{launch.rl_build(pin)}), which runs every command. To use this host's version instead, run "
                f"`{host} upgrade --use-this` (the user's choice).")
    return ""


def _link_hint(rl: str) -> str:
    """While `rl` is not on PATH: how to put it there (rl setup --link writes ~/.local/bin/rl), for the user to start
    projects in a terminal (rl init, rl start). The hook writes nothing itself."""
    bin_dir = Path(os.environ.get("SMOOTH_RESEARCH_BIN") or Path.home() / ".local" / "bin")
    if (bin_dir / "rl").exists() or rl == "rl":  # (Claude Code puts the plugin's bin/ on its own PATH only)
        return ""
    return (f" `rl` is not on PATH yet: run `{rl} setup --link` once (it writes ~/.local/bin/rl, which runs the "
            "installed plugin's rl), so the user can run `rl init` and `rl start` in a terminal.")


def _note_host_session(project, name: str, event: dict) -> str:
    """A session started without a host session id rl chose (Codex, or a coordinator rl start ran in a terminal):
    its id from the host's event, so a later opening goes on with that conversation. '' when done or refused (a busy
    store: a later opening starts a new conversation); after an unexpected failure, a sentence with the hint."""
    sid = event.get("session_id")
    if not sid:
        return ""
    try:
        from . import sessions
        from .store import Store
        store = Store(project, name)
        deadline = time.monotonic() + HOOK_BUDGET_S  # a best-effort note: within the hook's budget or not at all
        with store.read(timeout=_left(deadline)) as tx:
            s = sessions.open_record(tx, name)
        if s and not s.get("host_session_id"):
            with store.write(timeout=_left(deadline)) as tx:
                tx.update(s["id"], {"host_session_id": str(sid)})
    except RLError as exc:
        return f" ({exc.message})" if exc.code in SAY else ""
    except Exception:  # a hook never fails: it says what went wrong instead
        import traceback
        from .cli import unexpected_hint
        traceback.print_exc()
        return f" (Noting this conversation's id failed: {unexpected_hint(project.root)}.)"
    return ""


def _out(event: str, text: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def _left(deadline: float) -> float:
    """What is left of a hook's budget (at least a moment, so the last step still tries once)."""
    return max(0.05, deadline - time.monotonic())


def _untold(event: dict, work_only: bool = True, deadline: float | None = None):
    """(store, session record, items not told yet) for the session rl opened here, or None. deadline
    (time.monotonic): the lookup, the warm-up and the read share the hook's budget."""
    name = os.environ.get(ENV_SESSION)
    if not name:
        return None
    from . import sessions
    from .store import Store
    cwd = Path(event.get("cwd") or ".").resolve()
    project = find_project(start=cwd)
    store = Store(project, name)
    deadline = deadline if deadline is not None else time.monotonic() + HOOK_BUDGET_S
    with gitops.work_only() if work_only else contextlib.nullcontext():  # (what only reports is not told here)
        gitops.warm(store, deadline=deadline)
        with store.read(timeout=_left(deadline)) as tx:
            s = sessions.open_record(tx, name)
            if s is None or os.environ.get(ENV_SESSION_INSTANCE) not in (None, s["id"]):
                return None
            if sessions.tree_is_closing(project, s):
                return None
            items = sessions.untold(tx, project.config, name, s, work_only)
    return store, s, items


def _lines(items) -> str:
    from .sessions import notice_line
    text = "\n".join(notice_line(i) for i in items[:SHOWN])
    if len(items) > SHOWN:
        text += f"\n{NOTICE} +{len(items) - SHOWN} more: rl inbox"
    return text


def stop(host: str, raw: str) -> dict:
    """Stop: hand the session the items it was not told of yet, once each (3.2, case 2)."""
    event = _event(raw)
    deadline = time.monotonic() + HOOK_BUDGET_S  # one budget for the lookup and the note, inside the host's timeout
    try:
        with gitops.within(deadline):
            found = _untold(event, deadline=deadline)
        if not found:
            return {}
        store, s, items = found
        if not items:
            return {}
        from .sessions import mark_told
        if not mark_told(store, s["id"], items[:SHOWN], "handed over by the Stop hook", budget=_left(deadline)):
            return {}  # not noted as handed over: blocking would hand the same over again at every stop
        return {"decision": "block",
                "reason": f"{NOTICE} New since you last looked (rl inbox lists all):\n{_lines(items)}\n"
                          "Handle these (rl inbox --item N shows each); you may end your turn when nothing waits on you."}
    except RLError as exc:  # a refusal rl explains elsewhere (a busy store, no project): the turn ends as it would
        return _refused(exc)
    except Exception:  # a hook lets the turn end as it would, saying where a plugin problem is recorded
        return _trouble(event)


def user_prompt(host: str, raw: str) -> dict:
    """UserPromptSubmit (the coordinator, the tree builder): note that the user speaks, and add the handoffs that are new
    (3.2, case 5; design 2026-12-07, 3.4). The note comes first: working out what is new can take long, and a hook the host kills after 30 s must
    not leave the user's word unrecorded (design 2026-12-01, B3). A prompt that is one of rl's own notices (the
    observer's, a command's) is not the user's: it notes nothing."""
    event = _event(raw)
    try:
        prompt = str(event.get("prompt") or "")
        deadline = time.monotonic() + HOOK_BUDGET_S
        notice = prompt.lstrip().startswith(NOTICE)
        if not notice and os.environ.get(ENV_SESSION) not in TALKS_WITH_USER:
            return {}
        found = _session_of(event)
        if not found:
            return {}
        store, s = found
        if notice:
            _, marker, token = prompt.rstrip().rpartition(" [delivery ")
            if marker and token.endswith("]"):
                from .sessions import confirm_prompt
                confirm_prompt(store, s["id"], token[:-1], _left(deadline))
            return {}
        with store.write(timeout=_left(deadline)) as tx:
            tx.update(s["id"], {"last_user_at": now_utc()})
        with gitops.within(deadline):
            found = _untold(event, work_only=True, deadline=deadline)  # handoffs only: what is listed waits in rl inbox (3.4)
        if not found:
            return {}
        store, s, items = found
        if not items:
            return {}
        from .sessions import mark_told
        if not mark_told(store, s["id"], items[:SHOWN], "added to the user's prompt", budget=_left(deadline)):
            return {}
        return _out("UserPromptSubmit", f"{NOTICE} Also new for you since you last looked (rl inbox lists all):\n"
                                        f"{_lines(items)}")
    except RLError as exc:
        return _refused(exc)
    except Exception:
        return _trouble(event)


def _session_of(event: dict):
    """(store, the open record of the session this hook runs in), or None: found without computing anything."""
    name = os.environ.get(ENV_SESSION)
    if not name:
        return None
    from . import sessions
    from .store import Store
    project = find_project(start=Path(event.get("cwd") or ".").resolve())
    store = Store(project, name)
    with store.read(timeout=HOOK_BUDGET_S) as tx:
        s = sessions.open_record(tx, name)
    if s is not None and (instance := os.environ.get(ENV_SESSION_INSTANCE)) and s["id"] != instance:
        return None
    return (store, s) if s is not None else None  # opened by hand (rl session open --print): no record to note it on


def _trouble(event: dict) -> dict:
    """A hook's own failure (design 2026-11-30 bugfix 010-012, 6.3): no decision, only a message with the hint."""
    import traceback
    from .cli import unexpected_hint
    traceback.print_exc()
    try:
        root = find_project(start=Path(event.get("cwd") or ".").resolve()).root
    except Exception:
        root = None
    return {"systemMessage": f"smooth-research hook: {unexpected_hint(root)}"}
