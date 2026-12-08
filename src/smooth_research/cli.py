"""`rl`: the single command-line entry point shared by every host and role.

Who calls is the session the command runs in (SMOOTH_RESEARCH_SESSION, set in every pane the watcher opens), or
--as <session> outside a pane. Output is a short summary with ids and pointers; --json prints the full result.
Errors print `error[CODE]: message` on stderr and exit 1 (3 for conflicts and stale revisions).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

from . import (cleanups, compute, gitops, herdr, hooks, inbox, labels, launch, literature, messages, observe, pack, page, progress,
               refs, research, reviews, runs, sessions, snapshot, tasks, upgrade, usage, verify, watch)
from .project import ENV_PROJECT, constraint_tiers, find_project
from .roles import Actor, current
from . import schema
from .schema import ENUMS, LINKABLE, PAPER_ASSESSMENTS, TASK_DONE
from .store import Store
from .util import LABEL_RE, RLError, load_json_arg, load_json_records, now_utc, split_list

CONFLICT_CODES = {"CONFLICT", "STALE_REVISION"}
# arguments that may name hypotheses or experiments by label (H1.2): they become ids before the command runs
ID_ARGS = ("id", "ids", "targets", "hypotheses", "parent", "assumes", "based_on", "supports", "challenges", "experiment",
           "motivated_by", "target", "source", "on", "routes")


# what rl --read-only runs: the commands that read the records and write no file (None: every action)
READ_ONLY = {"status": None, "session": ("list",), "show": None, "history": None, "tree": (None, "prompt", "check"), "doctor": None, "inbox": None,
             "pack": None, "guide": None, "refs": None, "usage": None, "hypothesis": ("list", "evidence"), "task": ("list",),
             "run": ("show", "cleanup"), "compute": ("show", "steps")}


def _writes(args) -> bool:
    """The command may write records, files or caches (what --read-only refuses)."""
    actions = READ_ONLY.get(args.command, ())
    if args.command == "run" and getattr(args, "action", None) == "cleanup" and getattr(args, "record", False):
        return True  # (printing is read-only; recording is not)
    return actions is not None and getattr(args, "action", None) not in actions


def read_only_text() -> str:
    """The commands --read-only runs, as the table above has them: what the refusal lists is what is allowed."""
    out: list[str] = []
    for command, actions in READ_ONLY.items():
        if actions is None or None in actions:
            out.append(command)
        out += [f"{command} {a}" for a in actions or () if a]
    return ", ".join(out)


def _check_read_only(args) -> None:
    """rl --read-only refuses up front a command that would write records, files or caches; the ones it runs open
    the records without upgrading them or creating anything (Store.read_only)."""
    action = getattr(args, "action", None)
    if _writes(args):
        what = " ".join(x for x in (args.command, action) if x)
        raise RLError("READ_ONLY", f"rl {what} writes (records, files or caches), and --read-only writes nothing. "
                                   f"It runs: {read_only_text()}")


def _store(args) -> Store:
    read_only = getattr(args, "read_only", False)
    project = find_project(args.project, read_only=read_only)
    args.config_warnings = project.warnings
    explicit = getattr(args, "as_", None)
    try:  # every event names the session that ran the command: --as, else its pane's environment
        who = current(explicit)
    except RLError:
        if explicit is not None:  # a name typed wrong is said before anything is recorded under another name
            raise
        who = None  # a malformed environment: outside any session
    args.store = Store(project, who.name if who else "user", read_only=read_only)
    _resolve_labels(args, args.store)
    return args.store


def _resolve_labels(args, store: Store) -> None:
    def values(dest: str) -> list:
        value = getattr(args, dest, None)
        return [v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str)]
    found = [d for d in ID_ARGS if any(LABEL_RE.match(p.strip()) for v in values(d) for p in v.split(","))]
    if not found:
        return
    with store.read() as tx:
        for dest in found:
            value = getattr(args, dest)
            items = [",".join(labels.resolve(tx, p.strip()) for p in v.split(","))
                     for v in (value if isinstance(value, list) else [value])]
            setattr(args, dest, items if isinstance(value, list) else items[0])


def _actor(args) -> Actor | None:
    return current(getattr(args, "as_", None))


def L(value) -> list[str]:
    return split_list(value)


# -- project --------------------------------------------------------------------------------------------------


def _param(text: str) -> tuple[str, str]:
    """--param NAME=VALUE, read when the arguments are (design 12-01, H6): a malformed one is a usage error, not a
    traceback after the command has begun."""
    name, sep, value = text.partition("=")
    if not sep or not name.strip():
        raise argparse.ArgumentTypeError(f"{text!r} is not NAME=VALUE")
    return name.strip(), value


def cmd_init(args):
    return research.init_config(Path(args.dir or ".").expanduser())  # as bin/rl reads it: ~ is the home directory


def _commit_all(root: Path) -> str:
    """rl start commits the whole working tree of the project directory (design 2026-11-28, 3.2; the user's choice):
    task branches start from the mainline. Only the project directory: in a repository that holds more, what the
    user has staged elsewhere stays staged, and out of the commit (design 12-01, H1). A failure is reported and the
    start goes on."""
    import subprocess

    def git(*a):
        return subprocess.run(["git", *a], cwd=root, capture_output=True, text=True)
    if git("rev-parse", "--show-toplevel").returncode != 0:
        made = git("init", "-q")
        if made.returncode != 0:
            return f"not committed: git init failed ({(made.stderr or made.stdout).strip()[:200]})"
    if git("check-ignore", "-q", "--", "./").returncode == 0:
        return ("not committed: git ignores the project directory (.gitignore), so the mainline would not have it and "
                "task branches could not start from it; stop ignoring it, then git add -A -- . and git commit -- .")
    added = git("add", "-A", "--", ".")
    if added.returncode != 0:
        return f"not committed: git add failed ({(added.stderr or added.stdout).strip()[:200]}); commit by hand"
    if git("diff", "--cached", "--quiet", "--", ".").returncode == 0 \
            and git("rev-parse", "-q", "--verify", "HEAD").returncode == 0:
        return "nothing new to commit"
    done = git("commit", "-q", "-m", "Start the research project", "--", ".")
    if done.returncode != 0:
        return (f"not committed: {(done.stderr or done.stdout).strip()[:300]}; commit by hand (git add -A -- .; git "
                "commit -- .): task branches start from the mainline")
    return f"committed the working tree ({git('rev-parse', '--short', 'HEAD').stdout.strip()})"


def _run_on(store: Store, focus: bool = False) -> tuple[list[str], list[str]]:
    """What rl resume and rl start share (3.3): bring the candidate branches of older merge-test jobs back to the
    records, open the coordinator, tell every session with work what it was not told (opening the ones not open),
    start the observer. An interrupted acceptance is its acceptor's to-do (rl task accept finishes it). One step that
    fails is said and the others go on (design 12-01, H7): what was already handed over is not lost with the summary.
    Returns the lines and the errors (each also in the lines)."""
    done: list[str] = []
    errors: list[str] = []

    def attempt(what: str, step):
        try:
            return step()
        except Exception as exc:  # noqa: BLE001 -- one step does not take the others, or the summary, away
            errors.append(f"{what}: {getattr(exc, 'message', None) or exc}")
            done.append(errors[-1])
            return None
    done += [x for x in [attempt("the older observer was not stopped", lambda: watch.retire_older(store)),
                         attempt("the stale observer was not replaced", lambda: watch.replace_stale(store))] if x]
    try:
        if tasks.repair_candidates(store):
            done.append("candidate branches of older merge-test jobs brought back to the records")
    except RLError as exc:
        done.append(f"candidate branches not repaired: {exc.message[:200]}")
    terminal = sessions.terminal_coordinator(store)
    problem = herdr.problem()
    gitops.warm(store)  # the items below are read once git was asked outside the lock
    if problem and not terminal:
        done.append(f"no session was opened: {problem}. rl session open NAME --print prints the command that "
                    "opens one by hand")
    else:
        done += [x for x in [attempt("the coordinator was not opened", lambda: sessions.ensure_coordinator(store))] if x]
        if focus and not terminal:
            done += [x for x in [attempt("the coordinator was not focused", lambda: sessions.focus(store, "coordinator"))]
                     if x]
        if not problem:
            def wake() -> list[str]:
                with store.read() as tx:
                    items = inbox.all_items(tx, store.project.config)
                return [w for w in sessions.wake_all(store, sorted({i.to for i in inbox.has_work(items)
                                                                   if i.to != "user"}))
                        if not w.endswith(": told already")]
            done += attempt("the sessions with work were not told", wake) or []
    started = attempt("the observer was not started", lambda: watch.start(store))
    if started:
        done.append(started)
    return done, errors


def cmd_start(args):
    """rl start (design 2026-11-28, 3.2): the records and the sealed plan, the user's request for the tree builder
    (--prompt, design 2026-11-29), a commit of the working tree, then the coordinator and the observer. Outside herdr,
    at a terminal, the coordinator runs in this terminal (exec)."""
    project = find_project(args.project)
    if args.prompt is not None and not args.prompt.strip():
        raise RLError("INVALID", "--prompt takes your request for the tree builder: --prompt \"<your words>\"")
    made = research.start_project(project, args.plan, args.title)  # its warnings include the configuration's
    store = Store(project, "user")
    done = [made["summary"]]
    if launch.own_rl() and not launch.unusable(launch.own_rl()):
        # the project runs on the rl that started it when it has no usable choice yet: a new project, or one whose
        # pin is gone or cannot open its records. A started project with a usable pin keeps it (bin/rl sent this
        # start there already); rl upgrade --use-this is how a project changes its rl (design 2026-12-01, H4)
        launch.choose(store, launch.own_rl(), "chosen by rl start", only_unusable=True)
    if args.prompt is not None:
        from . import tree
        done.append(tree.ask(store, args.prompt, "user"))
    done.append(_commit_all(project.root))
    if herdr.problem() and not sessions.terminal_coordinator(store):
        if not args.no_exec and sys.stdin.isatty() and sys.stdout.isatty():
            done.append("the observer was not started: herdr is not here (rl watch run in another terminal redraws "
                        "the research page)")
            print("\n".join(done + [f"warning: {w}" for w in made["warnings"]]
                            + ["", "starting the coordinator in this terminal ..."]), flush=True)
            sessions.exec_coordinator(store)  # does not return when the coordinator starts
            return {"summary": "the coordinator did not start"}
        done.append("herdr is not here and this is not a terminal: start the coordinator in a terminal with\n  "
                    + sessions.print_command(store, "coordinator"))
        return {"summary": "\n".join(done + [""] + status_lines(store)), "warnings": made["warnings"]}
    lines, errors = _run_on(store, focus=True)
    return {"summary": "\n".join(done + lines + [""] + status_lines(store)), "warnings": made["warnings"],
            **({"errors": errors} if errors else {})}


def cmd_pack(args):
    store = _store(args)
    return pack.build(store, pack.who_for(_actor(args), args.for_))


def cmd_inbox(args):
    store = _store(args)
    who = pack.who_for(_actor(args), args.for_).name if (args.for_ or _actor(args)) else "user"
    if args.item:
        return pack.item(store, who, args.item)
    gitops.warm(store)
    with store.read() as tx:
        items = inbox.for_recipient(tx, store.project.config, who)
    return {"items": [i.__dict__ for i in items], "summary": inbox.render(items, who)}


def cmd_guide(args):
    """`rl guide [topic] [--role R]`: what to do in one rare situation (design 2026-12-07, 6). It reads no record but the
    calling session's own, for its host, and writes nothing."""
    from . import guides
    actor = _actor(args)
    caller = actor if actor and actor.role != "user" else None
    host = None
    guide = guides.BY_TOPIC.get((args.topic or "").strip())
    if caller and guide and guide.host:  # only a guide with lines for one host asks which host the session runs on
        try:  # read-only: a guide opens no upgrade and writes nothing; whatever fails, both hosts' lines print
            store = Store(find_project(args.project, read_only=True), caller.name, read_only=True)
            with store.read() as tx:
                row = sessions.latest_row(tx, caller.name)
            host = (row or {}).get("host")
        except Exception:  # noqa: BLE001 -- a guide must print wherever the project cannot be read
            host = None
    role = args.role or (caller.role if caller else None)
    return {"summary": guides.show(args.topic, role, host).rstrip("\n"), "topic": args.topic, "role": role, "host": host}


def compute_lines(tx, store_project=None) -> list[str]:
    """Compute used per phase and the cost of the hypotheses not tested yet: what the coordinator weighs a new
    hypothesis against the initial budget with (7.2)."""
    from .store import label_of
    from .usage_view import fmt, task_usage
    out = ["compute used (accounting records; runs on this machine are not counted; the initial budget is in "
           "docs/constraints.md):"]
    for ph in tx.all("Phase"):
        used: dict[str, float] = {}
        shared = False
        for e in tx.inc(ph["id"], "in_phase"):
            u = task_usage(tx, tx.require(e["id"]))
            shared = shared or bool(u["shared"])
            for unit, q in u["used"].items():
                used[unit] = used.get(unit, 0.0) + q
        out.append(f"  {ph['id']} {ph.get('title') or ''}: {fmt(used) if used else 'nothing counted'}"
                   + (" (some of it shared between tasks, counted in each)" if shared else "")
                   + (f" · budget {ph['budget']}" if ph.get("budget") else ""))
    outside: dict[str, float] = {}
    shared = False
    for t in tx.all("Task"):  # each task's own runs, counted under no phase: neither it nor its hypothesis task
        parent = next((e["id"] for e in tx.out(t["id"], "part_of")), None)  # is in one (the phase lines count those)
        if t["kind"] in ("hypothesis", "prep", "execute") and not tx.out(t["id"], "in_phase") and not (
                parent and tx.out(parent, "in_phase")):
            u = task_usage(tx, {**t, "kind": "own"})  # not rolled up: its children are counted on their own
            shared = shared or bool(u["shared"])
            for unit, q in u["used"].items():
                outside[unit] = outside.get(unit, 0.0) + q
    if outside:
        out.append(f"  outside phases: {fmt(outside)}"
                   + (" (some of it shared between tasks, counted in each)" if shared else ""))
    given = [f"{t['id']} {t['envelope']}" for t in tx.all("Task", kind="hypothesis")
             if t["state"] not in TASK_DONE and t.get("envelope")]
    if given:  # the tiers given out (tree stages design 2.3)
        out.append("  envelopes of open hypothesis tasks: " + "; ".join(given))
    tiers = constraint_tiers(store_project) if store_project else {}
    waiting = [h for h in tx.all("Hypothesis") if h.get("disposition") in ("active", "candidate")
               and h.get("evidence_status") in (None, "untested") and h.get("kind") != "stage"  # routes only
               and not any(label_of(e["id"]) == "Task" and tx.require(e["id"])["state"] != "cancelled"
                           for e in tx.inc(h["id"], "targets"))]
    if waiting:
        def one(h):
            tier = h.get("tier") or "undecided"
            return (f"{h['id']} tier {tier}" + (f" ({tiers[tier]})" if tier in tiers else "")
                    + (f", cost {h['cost']}" if h.get("cost") else ""))
        out.append("  not tested yet: " + "; ".join(one(h) for h in waiting[:12])
                   + (f"; … {len(waiting) - 12} more (rl hypothesis list shows every tier)" if len(waiting) > 12
                      else ""))
    return out


def status_lines(store: Store, data: dict | None = None) -> list[str]:
    """The project for the user (8.4): what is at work, what waits on them, what was not done by the process, who
    has work without an open session, whose work ended with the session still open; the observer only as
    information."""
    from . import flags as flagmod
    from . import sessions
    gitops.warm(store)
    with store.read() as tx:
        sessions_open = [x for x in tx.all("Session") if x["status"] == "open"]
    states = sessions.liveness(store, sessions_open)  # herdr is asked before the lock, and nothing is written
    with store.read() as tx:
        items = inbox.all_items(tx, store.project.config)
        lines = [f"project {store.project.root} · data_version {tx.meta().get('data_version')}"]
        lines += watch.status_lines(store)
        stopped = observe.limit_lines(store, items)
        if stopped:
            lines.append("stopped by a usage limit (the observer saw it in the pane; it resumes by itself or when "
                         "you continue it):")
            lines += stopped
        host = observe.health_line(store)
        if host:
            lines.append(host)
        work = [t for t in tx.all("Task") if t["kind"] in ("tree", "hypothesis", "phase") and t["state"]
                not in TASK_DONE]
        lines.append("now:")
        for t in work:
            who = next((i for i in items if i.subject == t["id"]), None)
            lines.append(f"  {tasks.task_line(t)}" + (f" · waits on {who.to} ({inbox.age(inbox.minutes_since(who.since))})"
                                                      if who else ""))
        if not work:
            lines.append("  nothing at work")
        from .tree import schedule_rows
        ready = [r.id for r in schedule_rows(tx, store.project) if r.ready]
        if ready:
            lines.append(f"can start now (the coordinator decides): {', '.join(ready)}")
        mine = [i for i in items if i.to == "user"]
        lines.append(f"waiting on you ({len(mine)}):")
        lines += [f"  {i.type} {i.subject}: {i.ask}" + (f" — {i.note}" if i.note else "") for i in mine]
        every = [(rec, f) for rec, f in flagmod.flagged(tx) if f["code"] in flagmod.CODES]  # older codes: rl show
        groups, settled_later = flagmod.group_flags(tx, store.project, every)  # one cause, one line (design 12-07, 7)
        if data is not None:  # the whole of each group, for a reader that wants every member (the line may be shorter)
            data["flag_groups"] = [flagmod.group_data(g) for g in groups]
            data["flags_settled_later"] = sorted({rec["id"] for rec, _ in settled_later})
        lines.append(f"not done by the process ({sum(len(g) for g in groups)}):")
        lines += [f"  {flagmod.group_line(g)}" for g in groups[-20:]]
        if len(groups) > 20:
            lines.append(f"  … {len(groups) - 20} earlier group(s) of flags ({sum(len(g) for g in groups[:-20])}): "
                         "rl show <id> on the records")
        if settled_later:
            later = sorted({rec["id"] for rec, _ in settled_later})
            lines.append(f"  {len(settled_later)} settled later: rl show {' '.join(later[:6])}")
        opened = {x["name"]: x for x in tx.all("Session") if x["status"] == "open"}
        idle = sorted({i.to for i in inbox.has_work(items) if i.to not in opened and i.to != "user"})
        lines.append(f"work but no open session ({len(idle)}):")
        lines += [f"  {n}: rl session open {n} (or rl resume)" for n in idle]
        away = sorted(n for n, st in states.items() if st == "gone" and n in opened)
        if away:
            lines.append(f"agent not in herdr ({len(away)}):")
            lines += [f"  {n}: its agent is not in herdr (it exited or its pane was closed); the observer, rl resume or "
                      "the next command for it opens it again when work waits for it" for n in away]
        unsure = sorted(n for n, st in states.items() if st == "unknown" and n in opened)
        if unsure and not herdr.problem():
            lines.append(f"agent not checked ({len(unsure)}): " + ", ".join(unsure) + " (herdr did not answer)")
        over = sorted(n for n in opened if n not in {i.to for i in inbox.has_work(items)} and n != "tree-builder" and sessions.finished(tx, n))
        lines.append(f"work ended, session still open ({len(over)}):")
        lines += [f"  {n}: rl session close {n}" for n in over]
        approvals = [i.cmd for i in items if i.type == "tree-approval" or
                     (i.type == "close-session" and i.frm == "tree-builder")]
        lines += list(dict.fromkeys(approvals))
        deaf: dict[str, list[str]] = {}
        for row in sessions_open:
            n = row["name"]
            pending = row.get("prompt_deliveries") or {}
            for i in items:
                if i.to == n and (pending.get(i.key()) or {}).get("tries", 0) >= sessions.TYPE_TRIES:
                    deaf.setdefault(n, []).append(i.key())
        if deaf:
            lines.append("prompt delivery still unconfirmed after retries:")
            lines += [f"  {n} has unconfirmed prompts ({', '.join(keys[:3])}): look at its pane" for n, keys in
                      deaf.items()]
        dialogs = [x for x in opened.values() if x.get("needs_decision")]
        if dialogs:
            lines.append("at a dialog:")
            lines += [f"  {x['name']}: {x['needs_decision'][:200]}" + (" (yours to answer)" if x["name"] ==
                                                                       "coordinator" else "") for x in dialogs]
        lines += compute_lines(tx, store.project)
        unused = compute.unused_stages(tx)
        if unused:  # by the records only: whether one is already gone is for the script on the host to find out
            lines.append(f"staged sources that may be removable: {len(unused)}: rl compute steps --cleanup")
        reports = [a for a in tx.all("Ask", kind="report")]
        since = reports[-1]["created_at"] if reports else ""
        new = [t for t in tx.all("Task", kind="hypothesis") if t["state"] == "accepted"
               and (t.get("delivered_at") or "") > since]
        if new:
            lines.append("hypothesis conclusions since the last phase report:")
            lines += [f"  {t['id']}: {t.get('conclusion')}" for t in new]
    return lines


def cmd_status(args):
    store = _store(args)
    data: dict = {}
    return {"summary": "\n".join(status_lines(store, data)), **data}


def cmd_resume(args):
    """Run the project on, once (3.3): finish interrupted acceptances, open the coordinator, tell every session with
    work what it was not told (opening the ones not open), start the observer; then the status. Safe to run again."""
    store = _store(args)
    lines, errors = _run_on(store)
    return {"summary": "\n".join(lines + [""] + status_lines(store)), **({"errors": errors} if errors else {})}


def cmd_session(args):
    """Open, close or list sessions by hand (3.3)."""
    store = _store(args)
    if args.action == "list":
        return {"summary": "\n".join(sessions.rows(store))}
    if not args.name:
        raise RLError("INVALID", f"rl session {args.action} NAME")
    from .roles import parse
    parse(args.name)  # a name rl knows (coordinator, scientist-H1, researcher-T-x, reviewer-RV-x, advisor-AD-x)
    if args.action == "close":
        why = sessions.DELEGATED_CLOSE if args.expect is not None else "closed by hand"
        return {"summary": sessions.close(store, args.name, why, force=args.force, expect=args.expect)}
    if args.print_:
        return {"summary": sessions.print_command(store, args.name)}
    problem = herdr.problem()
    if problem:
        return {"summary": f"{args.name} was not opened: {problem}. In a terminal, run:\n"
                           + sessions.print_command(store, args.name)}
    gitops.warm(store)  # what the notice says of branches and worktrees is asked before the lock
    with store.read() as tx:
        live = sessions.open_record(tx, args.name)
    if live:
        return {"summary": sessions.wake(store, args.name)}
    return {"summary": sessions.open_session(store, args.name)}


def cmd_view(args):
    return page.write(_store(args))


def cmd_doctor(args):
    return snapshot.doctor(_store(args))


def cmd_show(args):
    store = _store(args)
    out = research.show(store, args.id)
    rec = out.get("record") or {}
    if rec.get("_label") == "Task" and rec["kind"] in ("execute", "prep"):
        verify.design_count(store.project, rec)
    with store.read() as tx:
        if rec.get("_label") == "Task" and rec["kind"] in ("execute", "prep"):
            try:
                lines = verify.task_lines(tx, store.project, rec)
            except RLError as exc:  # the records are readable without the repository (a restored snapshot)
                lines = [f"not available: {exc.message}"]
            out["summary"] += "\n\ncheck lines:\n" + "\n".join(lines)
        if rec.get("_label") == "Ticket":
            out["summary"] += "\n" + "\n".join(messages.thread_lines(tx, rec["id"]))
    return out


def cmd_history(args):
    return research.history(_store(args), args.id, args.limit)


def cmd_tree(args):
    """rl tree prints the recorded tree; open opens the tree builder on a tree request; prompt, check and record
    handle its draft (design 7.2; the tree builder: design 2026-11-29)."""
    from . import tree
    store, a = _store(args), getattr(args, "action", None)
    if a == "open":
        return tree.open_request(store, _actor(args), args.from_ or [], args.note)
    if a == "prompt":
        return tree.prompt(store, args.from_ or [])
    if a == "check":
        return tree.check(store)
    if a == "record":
        return tree.record(store, _actor(args), args.approval)
    if a == "complete":
        return tree.complete(store, _actor(args), args.request, args.route, args.approval, args.constraints)
    if a == "receive":
        return tree.receive(store, _actor(args), args.id)
    with store.read() as tx:
        lines = research.tree_lines(tx)
        if tree.has_draft(store.project, tx):
            lines.append(f"an unrecorded draft is in {tree.DRAFT_DIR}/{tree.DRAFT_FILE} (rl tree check; rl view draws "
                         "it on the research page)")
        elif owner := tree.consumed_draft(tx, tree.draft_digest(store.project)):
            lines.append(f"the retained draft belongs to completed route {owner}")
    return {"summary": "\n".join(lines) or "no hypotheses yet"}


def cmd_link(args):
    return research.link(_store(args), args.source, args.relation, args.target, args.note, args.locator,
                         args.assessment)


def cmd_export(args):
    return snapshot.export(_store(args), args.out, args.records_only)


def cmd_restore(args):
    return snapshot.restore(args.snapshot, args.into)


def cmd_digest(args):
    return runs.digest_paths(args.paths)


def cmd_upgrade(args):
    store = _store(args)
    if args.use_this:
        return _use_this(store)
    if args.move:
        return upgrade.move(store, *args.move)
    return upgrade.report(store, args.note)


def _use_this(store: Store) -> dict:
    """rl upgrade --use-this (design 2026-11-30, 4.2): the project runs on this rl from now on. Never forwarded
    (bin/rl), so this rl also upgraded the records when it opened them: records in an older storage format are
    switched (switch.py), which chooses this rl as one of its steps."""
    me = launch.own_rl()
    if not me:
        raise RLError("INVALID", "rl upgrade --use-this chooses the plugin bin/rl that runs it: run it as "
                                 "<plugin>/bin/rl upgrade --use-this")
    why = launch.unusable(me)
    if why:
        raise RLError("INVALID", f"{why}: rl upgrade --use-this chooses a plugin's bin/rl")
    before, _ = launch.read_pin(store.project)
    with store.read(choose_rl=True):
        pass
    if store.upgraded and store.upgraded.get("repinned"):
        report = upgrade.report(store)
        action = "switched" if store.upgraded.get("switched") else "upgraded"
        head = (f"the records were {action} to format {schema.SCHEMA_VERSION} and the project runs on {me} (build "
                f"{upgrade.build()}) from now on: every rl, hook and the observer forward to it; the copy of the "
                f"old records is {store.project.rel(store.upgraded['backup'])}")
        return {**report, "summary": head + "\n" + report["summary"]}
    # under the records' write lock, after the store found it can write this project: a switch refused there
    # (a project upgraded by a newer plugin) leaves the earlier choice; two switches do not interleave. The pin and
    # its event are one transaction; the earlier choice is put back when it does not commit.
    was = f", was {before}" if before and before != me else ""
    launch.choose(store, me, "chosen by rl upgrade --use-this")
    report = upgrade.report(store)
    head = (f"the project runs on {me} (build {upgrade.build()}) from now on: every rl, hook and the observer "
            f"forward to it{was}")
    return {**report, "summary": head + "\n" + report["summary"]}


def cmd_watch(args):
    store = _store(args)
    if args.action == "start":
        return {"summary": watch.start(store)}
    if args.action == "once":
        return watch.run(store, once=True)
    return watch.run(store)


def cmd_hook(args):
    if args.project:  # the project bin/rl chose the environment and the pin for: the handler works on the same one
        os.environ[ENV_PROJECT] = str(Path(args.project).expanduser())
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    handler = {"session-start": hooks.session_start, "stop": hooks.stop, "user-prompt": hooks.user_prompt}
    return handler[args.event](args.host, raw)


def cmd_usage(args):
    try:
        raw = "" if sys.stdin.isatty() else sys.stdin.read()
    except (OSError, ValueError):
        raw = ""
    return {"summary": usage.statusline(raw, keep=not args.read_only)}


def cmd_compute(args):
    store = _store(args)
    if args.action == "steps":
        resource = args.resource_option or args.resource
        if args.cleanup:
            return compute.cleanup(store, resource, args.attempt)
        return compute.steps(store, resource, args.commit, args.attempt)
    if args.action == "sync":
        return compute.sync(store, args.resource)
    if args.action == "repo":
        return compute.repo(store)
    return compute.show(store, args.commit)


def cmd_docs(args):
    store = _store(args)
    return research.commit_user_docs(store, _actor(args), L(args.paths), args.message)


# -- records --------------------------------------------------------------------------------------------------


def cmd_hypothesis(args):
    store, actor, a = _store(args), _actor(args), args.action
    if a == "add":
        return research.add_hypothesis(store, actor, args.title, args.statement, args.purpose, scope=args.scope,
                                       source=args.source, parent=args.parent, assumes=L(args.assumes),
                                       cost=args.cost, motivated_by=L(args.motivated_by), tier=args.tier,
                                       reason=args.reason, kind=args.kind)
    if a == "revise":
        return research.revise_hypothesis(store, actor, args.id, args.reason, args.statement, args.scope, args.title,
                                          args.purpose, args.source, args.cost, args.tier)
    if a == "flag":
        return research.flag_hypothesis(store, actor, args.id, args.lack, args.basis, args.options)
    if a in ("keep", "drop"):
        return research.settle_flag(store, actor, args.id, a, args.answer)
    if a == "defer":
        return research.defer_hypothesis(store, actor, args.id, None if args.clear else args.reason)
    if a == "evidence":
        from . import evidence_view
        with store.read() as tx:  # no route named: a scientist's own, else every route
            found = evidence_view.views(tx, L(args.ids) or evidence_view.own_routes(tx, actor))
        return {"summary": "\n".join(evidence_view.render(found)) or "no routes yet", "routes": [v.route for v in found]}
    with store.read() as tx:
        return {"summary": "\n".join(research.tree_lines(tx)) or "no hypotheses yet"}


def cmd_experiment(args):
    store, actor = _store(args), _actor(args)
    if args.action == "add":
        return research.add_experiment(store, actor, args.title, args.question, L(args.hypotheses),
                                       args.motivated_by, args.manifest, L(args.protected), args.semantic_tests,
                                       args.brief, args.estimate)
    fields = {"manifest_path": args.manifest, "protected": L(args.protected) or None,
              "semantic_tests": args.semantic_tests, "brief": args.brief, "estimate": args.estimate,
              "title": args.title, "question": args.question}
    return research.update_experiment(store, actor, args.id, args.reason, **fields)


def cmd_evidence(args):
    store, actor = _store(args), _actor(args)
    if args.action == "add":
        return research.add_evidence(store, actor, args.task, args.summary, args.level, L(args.results),
                                     L(args.attempts), args.scope, L(args.artifacts), args.doc)
    return research.set_evidence(store, actor, args.id, args.validity, args.reason)


def cmd_decide(args):
    store, actor = _store(args), _actor(args)
    if args.final:
        return research.finalize(store, actor, args.final)
    if not args.kind:
        raise RLError("INVALID", "rl decide --kind verdict|stop|route|phase --targets .. (--rationale .. or --rationale-file ..) (or rl decide "
                                 "--final D-x)")
    highlights = load_json_arg(args.highlights) or []
    return research.decide(store, actor, args.kind, L(args.targets), args.rationale, L(args.based_on), args.status,
                           L(args.supports), L(args.challenges), args.did, args.means, highlights,
                           args.rationale_file, args.draft)


def cmd_task(args):
    store, actor, a = _store(args), _actor(args), args.action
    if a == "create":
        return tasks.create(store, actor, args.kind, args.title, L(args.targets), args.priority, args.envelope,
                            args.reason, args.phase, args.experiment, args.requirement, args.done_check,
                            args.estimate, args.mandate, L(args.depends_on))
    if a == "claim":
        return tasks.claim(store, actor, args.id)
    if a == "release":
        return tasks.release(store, actor, args.id)
    if a == "cancel":
        return tasks.cancel(store, actor, args.id, args.reason)
    if a == "test":
        return tasks.test(store, actor, args.id, args.record, args.commit, args.log, args.attempt)
    if a == "dispatch":
        return tasks.dispatch(store, actor, args.id, args.note)
    if a == "block":
        if args.waits_on is not None or args.clear_wait:
            return tasks.set_dispatch_wait(store, actor, args.id, args.waits_on, args.note)
        if args.note is None:
            raise RLError("INVALID", "--reason needs --note explaining the blocker")
        return tasks.block(store, actor, args.id, args.reason, args.note)
    if a == "answer":
        return tasks.answer(store, actor, args.id, args.text)
    if a == "set":
        return tasks.set_task(store, actor, args.id, args.envelope, args.estimate, args.requirement, args.done_check)
    if a == "deliver":
        return tasks.deliver(store, actor, args.id, args.conclusion, args.limitations, L(args.outputs),
                             args.reusable, args.note)
    if a == "accept":
        return tasks.accept(store, actor, args.id)
    if a == "return":
        return tasks.return_task(store, actor, args.id, args.reason)
    if a == "check":
        gitops.warm(store, scan=lambda tx: verify.design_count(store.project, tx.require(args.id, "Task")))
        with store.read() as tx:
            t = tx.require(args.id, "Task")
            lines = verify.hypothesis_lines(tx, t) if t["kind"] == "hypothesis" else \
                verify.task_lines(tx, store.project, t)
        return {"summary": "\n".join(lines)}
    with store.read() as tx:
        rows = [t for t in tx.all("Task") if args.all or t["state"] not in TASK_DONE]
    return {"tasks": rows, "summary": "\n".join(tasks.task_line(t) for t in rows) or "no tasks"}


def cmd_phase(args):
    store, actor = _store(args), _actor(args)
    if args.action == "create":
        return tasks.phase_create(store, actor, args.title, args.budget, L(args.tasks))
    return tasks.phase_add(store, actor, args.id, L(args.tasks))


REQUEST_NEW = ("stuck", "options", "recommend", "cost", "task", "kind")
REQUEST_ANSWER = ("by", "text", "approve", "change")


def cmd_request(args):
    for action, options in (("new", REQUEST_NEW), ("answer", REQUEST_ANSWER)):
        if args.action != action:
            for option in options:
                if getattr(args, option) not in (None, False):
                    raise RLError("INVALID", f"--{option} is only for rl request {action}")
    if args.action == "new":
        if args.id is not None:
            raise RLError("INVALID", "rl request new takes no request ID; use --task to name a task")
        if not (args.stuck and args.options and args.recommend):
            raise RLError("INVALID", "rl request [new] --stuck .. --options .. --recommend .. [--cost ..] "
                                     "[--task T-x] [--kind approval]")
    elif not args.id:
        raise RLError("INVALID", f"rl request {args.action} needs an RQ ID")
    elif args.action == "answer" and not (args.by and args.text):
        raise RLError("INVALID", "rl request answer needs --by and --text")
    store, actor = _store(args), _actor(args)
    if args.action == "forward":
        return tasks.forward(store, actor, args.id)
    if args.action == "answer":
        choice = "approve" if args.approve else "change" if args.change else None
        return tasks.answer_ask(store, actor, args.id, args.by, args.text, choice)
    return tasks.ask(store, actor, args.stuck, args.options, args.recommend, args.cost, args.task,
                     args.kind or "decision")


def cmd_review(args):
    store, actor, a = _store(args), _actor(args), args.action
    if a == "request":
        return reviews.request(store, actor, args.target, args.kind, args.question, args.recheck_of)
    if a == "answer":
        findings = load_json_arg(args.findings) or []
        close = load_json_arg(args.close) or []
        if not isinstance(findings, list) or not isinstance(close, list):
            raise RLError("INVALID", "--findings and --close are JSON lists")
        return reviews.answer(store, actor, args.id, args.verdict, findings, close, args.doc, args.at)
    return reviews.reject(store, actor, args.id, args.reason)


def cmd_advise(args):
    store, actor = _store(args), _actor(args)
    if args.action == "ask":
        return reviews.consult(store, actor, args.question, L(args.routes))
    return reviews.advise(store, actor, args.id, args.doc)


def cmd_question(args):
    store, actor = _store(args), _actor(args)
    if args.close:
        return messages.close(store, actor, args.close)
    if not (args.to and args.on and args.text):
        raise RLError("INVALID", "rl question --to <session> --on <record> --text .. (or --close MSG-x)")
    return messages.ask(store, actor, args.to, args.on, args.text, L(args.ref))


def cmd_reply(args):
    store, actor = _store(args), _actor(args)
    return messages.reply(store, actor, args.id, args.text, L(args.ref))


def cmd_discuss(args):
    store, actor = _store(args), _actor(args)
    return messages.discuss(store, actor, args.id, args.text, L(args.ref))


def cmd_refs(args):
    store = _store(args)
    with store.read() as tx:
        clean = refs.check(tx, store.project, L(args.refs), note_cap=None)
        return {"refs": clean, "summary": "\n".join(refs.expand(tx, store.project, clean))}


def cmd_run(args):
    store, actor, a = _store(args), _actor(args), args.action
    if a == "register":
        config = load_json_arg(args.config)
        params = dict(args.param or [])
        return runs.register(store, actor, args.task, args.request_id, args.arm, args.seed, config, args.split,
                             args.commit, args.minutes, args.trial, args.deviation, args.purpose, args.ticket,
                             args.run, args.resource, params or None)
    if a == "ended":
        raw = None if sys.stdin.isatty() or args.attempt else sys.stdin.read()
        return runs.ended(store, raw, args.attempt, args.outcome, args.note, args.namespace)
    if a == "record":
        items = load_json_records(args.observation) if args.observation else [{}]
        flags = {"attempt_id": args.attempt, "source": args.source, "observed_at": args.observed_at,
                 "execution_state": args.state, "outcome": args.outcome, "raw_state": args.raw_state,
                 "source_ref": args.source_ref, "note": args.note, "record_id": args.record_id}
        flags = {k: v for k, v in flags.items() if v is not None}
        if args.exec_id:
            flags["execution_ref"] = {"kind": args.exec_kind, "executor_namespace": args.exec_namespace,
                                      "opaque_id": args.exec_id, "locator": args.exec_locator}
        out = []
        for obs in items:
            try:
                out.append(runs.record(store, {"observed_at": now_utc(), "source": "local-shell", **obs, **flags}))
            except Exception:  # the ones before it are recorded: their news goes out before the failure is said
                done = list(dict.fromkeys(n for r in out for n in r.get("wake") or []))
                if done:
                    for line in handoff(store, args, {"wake": done}):
                        print(f"notice: {line}", file=sys.stderr)
                raise
        if len(out) == 1:
            return out[0]
        wake = list(dict.fromkeys(n for r in out for n in r.get("wake") or []))  # each end's news, once per session
        return {"records": out, "summary": "\n".join(r["summary"] for r in out), **({"wake": wake} if wake else {})}
    if a == "import-result":
        reported = load_json_arg(args.manifest)
        if not isinstance(reported, dict):
            raise RLError("INVALID", "--manifest is a JSON object (inline, @file or a path)")
        return runs.import_result(store, actor, args.attempt, reported, args.request_id)
    if a == "reject-result":
        return runs.reject_result(store, actor, args.id, args.reason)
    if a == "handled":
        return runs.handled(store, actor, L(args.attempts), args.note, args.minutes)
    if a == "cleanup":
        attempts = [x for item in args.attempts for x in L(item)]  # ATT-x ATT-y, or ATT-x,ATT-y
        if not args.record and (args.exit is not None or args.ran or args.log):
            raise RLError("INVALID", "--exit, --ran and --log record what was run: add --record (without it the command "
                                     "only prints what to run)")
        if args.record:
            return cleanups.record(store, actor, attempts, args.release, args.exit, args.ran, args.log)
        return cleanups.show(store, attempts, args.release)
    if a == "usage":
        use = {"accounting_ref": args.accounting_ref, "quantity": args.quantity, "unit": args.unit,
               "resource_type": args.resource_type, "hardware": args.hardware, "basis": args.basis,
               "source_ref": args.source_ref, "note": args.note}
        return runs.add_usage(store, use, L(args.attempts), args.revise)
    return runs.show(store, args.id, args.active)


def cmd_paper(args):
    store, a = _store(args), args.action
    if a == "add":
        return literature.add_paper(store, args.identifier, args.title, L(args.authors), args.year, args.url,
                                    args.fetch)
    if a == "search":
        return literature.search(store, args.query, args.limit)
    if a == "link":
        return literature.link_paper(store, args.source, args.paper, args.relation, args.assessment, args.locator,
                                     args.note, args.note_file)
    if a == "access":
        return literature.set_access(store, args.id, args.fulltext, args.digest)
    with store.read() as tx:
        papers = tx.all("Paper")
    return {"papers": papers, "summary": "\n".join(research.brief(p) for p in papers) or "no papers"}


def cmd_agent(args):
    """The coordinator answers a session's dialog (11.3); anyone may look at it. An answer is for the dialog the
    coordinator was told about (design 2026-12-01, B5): the item names its instance (--dialog), and before each key and
    before the confirming Enter both the instance the session is recorded at and the signature of the screen are checked
    to still be that dialog's: a dialog replaced by another, with an option of the same name already selected, is not
    confirmed, nor is one that went and came again as a new instance."""
    store = _store(args)
    with store.read() as tx:
        opened = [x for x in tx.all("Session", name=args.name) if x["status"] == "open"]
    s, pane = next(((x, p) for x, p in ((x, launch.bound(store, x)[0]) for x in reversed(opened)) if p),
                   (None, None))  # the open record whose agent lives (an old race may have left two)
    if pane is None:
        raise RLError("NOT_FOUND", f"no open session {args.name} with its agent in herdr")
    if args.action == "dialog":
        # the dialog on the screen is the one named below it: one that the observer has not been round to since it appeared
        # (or that replaced another) is noted here the way the observer notes it, so that what is shown and the instance an
        # answer carries are the same dialog (review point 2, second round)
        _, s = sessions._status(store, s, pane, herdr.agent(pane) or {})
        instance = s.get("needs_decision_id")
        return {"summary": launch.excerpt(herdr.read(pane), 1500)
                + (f"\n(dialog {instance}: rl agent answer {args.name} \"<option>\" --dialog {instance} --reason ..)"
                   if instance else "")}
    actor = _actor(args)
    warnings = []
    if actor is not None and actor.role != "coordinator":  # the coordinator's step, or the user's (3.3)
        warnings.append(f"a session's dialog is answered by the coordinator or the user; {actor.name} answered it")
    screen = herdr.read(pane)
    shown, sig_now = launch.excerpt(screen, 300), launch.dialog_signature(screen)
    with store.read() as tx:
        s = tx.require(s["id"], "Session")  # as it is now: the dialog the observer noted last
    recorded, instance = s.get("needs_decision"), s.get("needs_decision_id")
    if args.dialog and args.dialog != instance:
        now = f"it stands at {instance} now" if instance else "none is recorded now (it was answered, or it went)"
        raise RLError("CONFLICT", f"{args.name} stands at another dialog than the one you were told of ({args.dialog}; "
                                  f"{now}): nothing was pressed. rl agent dialog {args.name} shows the one there now")
    if recorded and not launch.same_dialog(s.get("needs_decision_sig"), sig_now):
        raise RLError("CONFLICT", f"{args.name} stands at another dialog than the one you were told of (it was "
                                  f"replaced): nothing was pressed. rl agent dialog {args.name} shows the one there now")
    if not recorded:  # noticed by this command before the observer's beat: the dialog on the screen is the one
        with store.write() as tx:
            changes, _ = sessions.dialog_changes(s, shown, sig_now)
            instance = sessions.note_dialog(tx, s, shown)
            tx.update(s["id"], {**changes, "needs_decision_id": instance})
    sig_told = s.get("needs_decision_sig") or sig_now  # what the dialog is, from here to the Enter

    def still(now: str) -> bool:  # the same instance in the records, and the same dialog on the screen
        with store.read() as tx:
            row = tx.get(s["id"], "Session")
        return bool(row) and row.get("needs_decision_id") == instance \
            and launch.same_dialog(sig_told, launch.dialog_signature(now))
    why = launch.select(pane, args.option, screen, still)
    if why:
        raise RLError("INVALID", why)
    last = herdr.read(pane)  # the screen the Enter would confirm
    if not still(last) or not (launch.option_line(last, args.option) or "").lstrip().startswith(launch.SELECTED):
        raise RLError("CONFLICT", f"the dialog of {args.name} changed before it was confirmed: nothing was confirmed. "
                                  f"rl agent dialog {args.name} shows what is there now")
    herdr.keys(pane, "enter")
    with store.write() as tx:
        now = tx.require(s["id"], "Session")
        if now.get("needs_decision_id") == instance:  # this dialog is answered; a newer one the observer noted is not
            tx.update(s["id"], {"needs_decision": None, "needs_decision_id": None, "needs_decision_sig": None})
        tx.event("session.answered", args.name, f"{args.option}: {args.reason}")
    first = sessions.deliver_first(store, args.name)  # a session opened at this dialog is told what it is, once
    return {"summary": f"{args.name}: answered {args.option!r}" + (f"; its first prompt: {first}" if first else ""),
            "warnings": warnings}


# -- parser ---------------------------------------------------------------------------------------------------


class _StrictParser(argparse.ArgumentParser):
    """A parser whose options are written out in full (no allow_abbrev), at every level."""

    def __init__(self, *args, **kwargs):
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)


def build_parser() -> argparse.ArgumentParser:
    # allow_abbrev=False, here and in every subparser: bin/rl reads --project, --dir and the command word by their full
    # spelling to decide which project's rl and environment a command goes to; an abbreviation only this parser accepted
    # (--proj) would send the command to another project than the one it then works on
    p = _StrictParser(prog="rl", description="Smooth Research: hypotheses, experiments, tasks, runs, evidence, "
                                             "decisions, reviews and advice, as records.")
    p.add_argument("--project", help="project directory (default: the nearest smooth-research.yaml above cwd)")
    p.add_argument("--json", action="store_true", help="print the full JSON result")
    p.add_argument("--as", dest="as_", help="the session this command runs as (default: SMOOTH_RESEARCH_SESSION)")
    p.add_argument("--read-only", action="store_true", help="read without writing anything (no upgrade, no caches)")
    sub = p.add_subparsers(dest="command", required=True, metavar="command", parser_class=_StrictParser)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_, description=help_)
        sp.set_defaults(fn=fn)
        return sp

    def subs(sp):
        return sp.add_subparsers(dest="action", required=True, parser_class=_StrictParser)

    sp = add("init", cmd_init, "make this directory a research project: its uv environment (bin/rl) and the default "
                               "configuration, to look over before rl start")
    sp.add_argument("--dir")
    sp.add_argument("--python", default=research.DEFAULT_PYTHON, help="Python of the project's environment (bin/rl)")
    sp = add("start", cmd_start, "start the project from its plan: the records, the sealed plan, a commit of the "
                                 "working tree, the coordinator and the observer (run it in a terminal)")
    sp.add_argument("--plan", help="the research plan, one Markdown file (copied to docs/plan.md and sealed)")
    sp.add_argument("--prompt", help="your request for the tree builder, in your words; you talk to it in its tab "
                                     "afterwards until you approve the draft")
    sp.add_argument("--title", help="the project's name on the research page (written to smooth-research.yaml as title)")
    sp.add_argument("--no-exec", action="store_true",
                    help="outside herdr: print the command that starts the coordinator instead of running it here")
    sp = add("pack", cmd_pack, "the pack of the calling session: role card, its card, inbox, material")
    sp.add_argument("--for", dest="for_", help="another session's pack (for people and tests)")
    sp = add("inbox", cmd_inbox, "what waits on the calling session now (computed from the records)")
    sp.add_argument("--for", dest="for_", help="another recipient: a session name, or user")
    sp.add_argument("--item", type=int, help="open item N: its subject expanded, check lines, next commands")
    sp = add("guide", cmd_guide, "what to do in one rare situation: a topic's guide, or without one the guides of your "
                                 "role (records nothing)")
    sp.add_argument("topic", nargs="?", help="the guide to print (a topic that does not exist prints the list)")
    sp.add_argument("--role", choices=[*schema.ROLES, "tree"],
                    help="list another role's guides (for the user and the coordinator); default: the calling session's")
    add("status", cmd_status, "the project now: what waits on you, what was not done by the process, sessions "
                              "(starts nothing)")
    add("resume", cmd_resume, "run the project on, once: the coordinator's pane, every session with work, the "
                              "observer; then the status")
    sp = add("session", cmd_session, "sessions by hand: open NAME (or wake it), close NAME, list")
    sp.add_argument("action", choices=["open", "close", "list"])
    sp.add_argument("name", nargs="?")
    sp.add_argument("--print", dest="print_", action="store_true",
                    help="print the command that opens it by hand (no herdr needed)")
    close = sp.add_mutually_exclusive_group()
    close.add_argument("--force", action="store_true", help="close it whatever its agent is doing")
    close.add_argument("--expect", metavar="S-x", help="close this specific instance once its delegated work is done")
    add("view", cmd_view, "draw docs/research.html now")
    add("doctor", cmd_doctor, "check sealed documents, run records and that every unfinished record waits on someone")
    sp = add("show", cmd_show, "one record with its relations (DOC ids print the sealed text)")
    sp.add_argument("id")
    sp = add("history", cmd_history, "the event log")
    sp.add_argument("id", nargs="?")
    sp.add_argument("--limit", type=int, default=30)
    sp = add("tree", cmd_tree, "the hypothesis tree, one line each; open: the tree builder, in its own tab; "
                               "prompt, check, record: its draft, which it goes through with the user and records "
                               "once they approve")
    ss = sp.add_subparsers(dest="action", metavar="{open,prompt,check,record,complete,receive}", parser_class=_StrictParser)
    s = ss.add_parser("open", help="open the tree builder (tree-builder) on a tree request: the documents to read "
                                   "and the user's words; it is told, and opened in its own tab when not open")
    s.add_argument("--from", dest="from_", nargs="+", action="extend", metavar="DOC",
                   help="documents to draft from, added to the request's (none: docs/plan.md)")
    s.add_argument("--note", help="what the user said, in their words, for the tree builder")
    s = ss.add_parser("prompt", help="print the tree builder's instructions (records nothing)")
    s.add_argument("--from", dest="from_", nargs="+", action="extend", metavar="DOC",
                   help="the documents to draft it from (default: docs/plan.md)")
    ss.add_parser("check", help="check the format of research/tree-draft/tree.yaml (records nothing)")
    s = ss.add_parser("record", help="record the approved draft: hypotheses, the route decision, the constraints, "
                                     "the user's approval; tell the coordinator; then delete the draft")
    s.add_argument("--approval", help="the user's words approving it (without: recorded all the same, flagged "
                                      "unapproved)")
    s = ss.add_parser("complete", help="complete a tree request with an existing revised route and approval")
    s.add_argument("--request", type=int, required=True)
    s.add_argument("--route", required=True)
    s.add_argument("--approval", required=True, help="the user's answered approval RQ-x")
    s.add_argument("--constraints", required=True, help="the sealed constraints revision DOC-x@N")
    s = ss.add_parser("receive", help="receive the recorded approval and close its idle tree builder when safe")
    s.add_argument("id", help="the recorded route decision D-x")
    sp = add("refs", cmd_refs, "check locators and print their expansion")
    sp.add_argument("refs", nargs="+")
    sp = add("link", cmd_link, "relate two records: " + ", ".join(LINKABLE))
    sp.add_argument("source")
    sp.add_argument("relation", choices=LINKABLE)
    sp.add_argument("target")
    sp.add_argument("--note")
    sp.add_argument("--locator")
    sp.add_argument("--assessment", choices=PAPER_ASSESSMENTS)
    sp = add("export", cmd_export, "a consistent snapshot of records and sealed documents")
    sp.add_argument("--out")
    sp.add_argument("--records-only", action="store_true")
    sp = add("restore", cmd_restore, "rebuild a project from a snapshot into a new directory")
    sp.add_argument("snapshot")
    sp.add_argument("--into", required=True)
    sp = add("digest", cmd_digest, "blake2b digests of files or directories")
    sp.add_argument("paths", nargs="+")
    sp = add("upgrade", cmd_upgrade, "after a plugin update: the record format, what to adjust")
    sp.add_argument("--note")
    sp.add_argument("--move", nargs=2, metavar=("OLD", "NEW"))
    sp.add_argument("--use-this", action="store_true",
                    help="run the project on this plugin's rl from now on (research/state/rl): every rl, hook and "
                         "the observer forward to it")
    sp = add("watch", cmd_watch, "the observer (optional, read-only): run (the loop), once (one beat), start (in "
                                 "its own herdr tab)")
    sp.add_argument("action", nargs="?", choices=["run", "once", "start"], default="run")
    sp = add("hook", cmd_hook, "host hook handler (reads the hook event JSON on stdin)")
    sp.add_argument("event", choices=["session-start", "stop", "user-prompt"])
    sp.add_argument("--host", choices=["claude", "codex"], help="older hook manifests pass it; it changes nothing")
    sp = add("usage", cmd_usage, "Claude Code's status line command (keeps the usage windows read when a session opens)")
    sp.add_argument("action", nargs="?", choices=["statusline"])
    sp = add("compute", cmd_compute, "compute resources: show, steps (how to stage, run and fetch), sync, repo "
                                     "(the project's private GitHub repository)")
    sp.add_argument("action", nargs="?", choices=["show", "steps", "sync", "repo"], default="show")
    sp.add_argument("resource", nargs="?")
    sp.add_argument("--commit")
    sp.add_argument("--attempt")
    sp.add_argument("--resource", dest="resource_option", help="the resource, as the positional argument says it")
    sp.add_argument("--cleanup", action="store_true", help="with steps: the staged sources in the records and how "
                    "to remove the ones no attempt needs; with --attempt ATT and the resource, the release and "
                    "removal for an attempt the records do not place")
    sp = add("docs", cmd_docs, "the coordinator commits docs/glossary.md or docs/explanations/*.md")
    sp.add_argument("paths")
    sp.add_argument("--message", required=True)

    sp = add("hypothesis", cmd_hypothesis, "hypotheses: add, revise, flag, keep, drop, defer, list, evidence")
    ss = subs(sp)
    s = ss.add_parser("add")
    s.add_argument("--title", required=True)
    s.add_argument("--statement", required=True, help="the testable claim")
    s.add_argument("--purpose", required=True, help="one sentence: what testing it answers")
    s.add_argument("--scope")
    s.add_argument("--source", help="where it comes from: '<document path> § <section>' (optional)")
    s.add_argument("--parent", help="its primary parent (the tree edge)")
    s.add_argument("--assumes", help="hypotheses it takes as premises")
    s.add_argument("--cost", help="rough cost, e.g. 'about 2 GPU·h' (an estimate)")
    s.add_argument("--tier", choices=ENUMS["tier"], help="its resource ceiling: the tiers' values are in "
                   "docs/constraints.md (Resource ceiling); none counts as undecided (a stage takes none)")
    s.add_argument("--kind", choices=["main", "competing", "stage"], help="stage: a step of the route its --parent "
                   "belongs to: its statement is the gate, it is active at once and your route's budget covers it; "
                   "the default is today's: a proposal the coordinator schedules")
    s.add_argument("--motivated-by", help="the decisions or papers it follows from (D-x,P-y)")
    s.add_argument("--reason", help="why it is a hypothesis of its own (e.g. another question than your route's); kept "
                   "in its event")
    s = ss.add_parser("revise")
    s.add_argument("id")
    s.add_argument("--reason", required=True)
    for f in ("--statement", "--scope", "--title", "--purpose", "--source", "--cost"):
        s.add_argument(f)
    s.add_argument("--tier", choices=ENUMS["tier"])
    s = ss.add_parser("flag")
    s.add_argument("id")
    s.add_argument("--lack", required=True, choices=["novelty", "feasibility"])
    s.add_argument("--basis", required=True)
    s.add_argument("--options", required=True)
    for name in ("keep", "drop"):
        s = ss.add_parser(name)
        s.add_argument("id")
        s.add_argument("--answer", help="the user's words on the doubt, as they said them")
    s = ss.add_parser("defer")
    s.add_argument("id")
    s.add_argument("--reason")
    s.add_argument("--clear", action="store_true")
    ss.add_parser("list")
    s = ss.add_parser("evidence", help="what the records say about routes: each route's stages with their gates and "
                      "verdicts, the evidence on them and the experiments that test them (records nothing)")
    s.add_argument("ids", nargs="*", metavar="H-x", help="routes, or stages of them, or all (none: your own route if "
                   "you are its scientist, else every route)")

    sp = add("experiment", cmd_experiment, "experiments: add, set")
    ss = subs(sp)
    s = ss.add_parser("add")
    s.add_argument("--title", required=True)
    s.add_argument("--question", required=True)
    s.add_argument("--hypotheses", required=True)
    s.add_argument("--motivated-by", help="the decision (usually a route decision) or paper behind it (optional)")
    s = ss.add_parser("set")
    s.add_argument("id")
    s.add_argument("--reason", help="required once sealed: a new revision")
    s.add_argument("--title")
    s.add_argument("--question")
    for sx in (ss.choices["add"], s):
        sx.add_argument("--manifest", help="path of the manifest in the repository (arms, seeds, split, config)")
        sx.add_argument("--protected", help="path::symbol units the researcher may not change")
        sx.add_argument("--semantic-tests", help="the command that runs the semantic tests: the design-time "
                        "checks; the manifest's own test arms belong here when they fit the local time limit (see "
                        "the scientist card)")
        sx.add_argument("--brief", help="a document file explaining the design")
        sx.add_argument("--estimate")

    sp = add("evidence", cmd_evidence, "evidence: add (a fact from evidence runs, no direction), set")
    ss = subs(sp)
    s = ss.add_parser("add")
    s.add_argument("--task", required=True)
    s.add_argument("--summary", required=True)
    s.add_argument("--level", required=True, choices=ENUMS["evidence_level"])
    s.add_argument("--results")
    s.add_argument("--attempts")
    s.add_argument("--scope")
    s.add_argument("--artifacts")
    s.add_argument("--doc")
    s = ss.add_parser("set")
    s.add_argument("id")
    s.add_argument("--validity", required=True, choices=ENUMS["validity"])
    s.add_argument("--reason", required=True)

    sp = add("decide", cmd_decide, "a decision: verdict or stop (drafts until a conclusion review passes), route, "
                                   "phase; --final D-x finalizes a draft")
    sp.add_argument("--final", metavar="D-x")
    sp.add_argument("--kind", choices=["verdict", "stop", "route", "phase"])
    sp.add_argument("--targets")
    sp.add_argument("--rationale")
    sp.add_argument("--rationale-file", help="Markdown rationale in a regular file; supplies the summary if --rationale is omitted")
    sp.add_argument("--based-on")
    sp.add_argument("--status", help="verdict: supported|challenged|inconclusive; stop: paused|retired")
    sp.add_argument("--supports")
    sp.add_argument("--challenges")
    sp.add_argument("--did", help="verdict: what was done (one or two sentences, no copied numbers)")
    sp.add_argument("--means", help="verdict: what it means")
    sp.add_argument("--highlights", help="phase: JSON list of {decision, why}")
    sp.add_argument("--draft", action="store_true", help="route: a draft that waits for its plan review (rl review "
                    "request D-x), final with rl decide --final; a verdict and a stop are drafts already")

    sp = add("task", cmd_task, "tasks: create, claim, release, cancel, test, dispatch, block, answer, set, deliver, "
                               "accept, return, check, list")
    ss = subs(sp)
    s = ss.add_parser("create")
    s.add_argument("--kind", required=True, choices=ENUMS["task_kind"])
    s.add_argument("--title", help="default for a hypothesis task: its hypothesis's title")
    s.add_argument("--targets")
    s.add_argument("--priority", type=int)
    s.add_argument("--envelope")
    s.add_argument("--reason")
    s.add_argument("--phase")
    s.add_argument("--experiment")
    s.add_argument("--requirement")
    s.add_argument("--done-check")
    s.add_argument("--estimate")
    s.add_argument("--mandate", help="a mandate document file")
    s.add_argument("--depends-on", help="tasks whose outputs it uses (T-x,T-y): it waits without a worktree until they "
                   "are accepted, then its branch is made from where it will merge (its route's branch, else the mainline); "
                   "pieces that use each other's output are one "
                   "task, or ordered like this, not dispatched side by side")
    for name in ("claim", "check"):
        ss.add_parser(name).add_argument("id")
    s = ss.add_parser("accept")
    s.add_argument("id")
    s = ss.add_parser("release")
    s.add_argument("id")
    for name in ("cancel", "return"):
        s = ss.add_parser(name)
        s.add_argument("id")
        s.add_argument("--reason", required=True)
    s = ss.add_parser("test", help="run the task's tests at its committed head and record the outcome",
                      description="Runs the execute task's semantic tests (the prep task's done check) in its worktree at "
                                  "the committed head and records the command, the result and the output tail: the "
                                  "reviewer sees that record. It stops after 30 minutes: a longer test is a job "
                                  "(rl run register --purpose design-test, then --record pass|fail --attempt ATT --log "
                                  "<a file the reviewer can read>).")
    s.add_argument("id")
    s.add_argument("--record", choices=["pass", "fail"], help="the outcome of a test job (compute.tests: job)")
    s.add_argument("--attempt", help="the test job's attempt (registered with --purpose design-test)")
    s.add_argument("--commit", help="with --record: the commit the job tested (checked against its run)")
    s.add_argument("--log", help="with --record: where the job's log is: a file this machine can read, resolved from the directory you "
                   "run the command in; its end is kept with the result and shown in the reviewer's pack")
    s = ss.add_parser("dispatch", help="hand a task to its researcher; the evidence runs' design is sealed",
                      description="Hands the task to its researcher (a session opens for it). The design is sealed here: "
                                  "a changed design is a new revision. The note says what to do with the raw artifacts: "
                                  "what to keep and for what, what may be deleted once the data is recorded. A task "
                                  "that waits on tasks not accepted yet (--depends-on) records its researcher and opens "
                                  "nothing: when the last is accepted its branch is made and the researcher told; to "
                                  "start earlier, rl task claim T-x or rl session open researcher-T-x.")
    s.add_argument("id")
    s.add_argument("--note", help="what to do with the raw artifacts, and anything the researcher needs besides the card")
    s = ss.add_parser("block", description="Hand a blocker to its answerer (--reason), or pause the dispatch work while "
                                           "the task waits on a request or another task (--waits-on): the review or next "
                                           "step returns when that ends; --clear-wait resumes early.")
    s.add_argument("id")
    mode = s.add_mutually_exclusive_group(required=True)
    mode.add_argument("--reason", choices=["design", "mandate", "question"], help="hand a blocker to its answerer")
    mode.add_argument("--waits-on", metavar="RQ-x|T-x", help="pause dispatch work while retaining the task")
    mode.add_argument("--clear-wait", action="store_true", help="clear the explicit dispatch wait")
    s.add_argument("--note", help="required with --reason or --waits-on")
    s = ss.add_parser("answer")
    s.add_argument("id")
    s.add_argument("--text", required=True)
    s = ss.add_parser("set")
    s.add_argument("id")
    s.add_argument("--requirement")
    s.add_argument("--done-check")
    s.add_argument("--envelope")
    s.add_argument("--estimate")
    s = ss.add_parser("deliver")
    s.add_argument("id")
    s.add_argument("--conclusion")
    s.add_argument("--limitations")
    s.add_argument("--outputs")
    s.add_argument("--reusable", help="one sentence: what of its outputs others may reuse")
    s.add_argument("--note")
    s = ss.add_parser("list")
    s.add_argument("--all", action="store_true")

    sp = add("phase", cmd_phase, "phases: create, add")
    ss = subs(sp)
    s = ss.add_parser("create")
    s.add_argument("--title", required=True)
    s.add_argument("--budget", help="shown only")
    s.add_argument("--tasks")
    s = ss.add_parser("add")
    s.add_argument("id")
    s.add_argument("--tasks", required=True)

    sp = add("request", cmd_request, "decision requests: rl request --stuck .. --options .. --recommend ..; forward; "
                                     "answer")
    sp.usage = ("rl request [new] --stuck .. --options .. --recommend .. [--cost ..] [--task T-x] "
                "[--kind decision|approval]\n"
                "       rl request forward RQ-x\n"
                "       rl request answer RQ-x --by coordinator|user --text .. [--approve | --change]")
    sp.description = ("An approval asks the user. For a question about a task's local queue, use "
                      "rl task block T-x --reason question --note ..")
    sp.add_argument("action", nargs="?", choices=["new", "forward", "answer"], default="new")
    sp.add_argument("id", nargs="?")
    sp.add_argument("--stuck")
    sp.add_argument("--options")
    sp.add_argument("--recommend")
    sp.add_argument("--cost")
    sp.add_argument("--task")
    sp.add_argument("--kind", choices=["decision", "approval"])
    sp.add_argument("--by", choices=["coordinator", "user"])
    sp.add_argument("--text")
    choice = sp.add_mutually_exclusive_group()
    choice.add_argument("--approve", action="store_true", help="an approval: the user approved")
    choice.add_argument("--change", action="store_true", help="an approval: the user wants it changed")

    sp = add("review", cmd_review, "review rounds of up to limits.reviews_per_round reviews (2 by default): request (a round, its recheck, or moving a "
                                   "waiting review to a newer target), answer, reject a finding")
    ss = subs(sp)
    s = ss.add_parser("request")
    s.add_argument("target", help="an execute or preparation task (a design review of its current commit), a draft "
                                  "verdict or stop D-x (a conclusion review) or a draft route decision D-x (a plan "
                                  "review: the stages you propose from the evidence)")
    s.add_argument("--kind", choices=["design", "conclusion", "plan", "tree"],
                   help="read from the target; tree is refused with what replaced it (older tree rounds stay "
                        "readable)")
    s.add_argument("--question")
    s.add_argument("--recheck-of", metavar="RV-x", help="the round's next review (a recheck), of the current commit or draft; "
                   "while its review still waits, that review moves to it instead (not another review)")
    s = ss.add_parser("answer")
    s.add_argument("id")
    s.add_argument("--verdict", required=True, choices=["pass", "fail"])
    s.add_argument("--at", help="what you reviewed: the commit (7+ characters) or, in a conclusion review, the "
                                "draft D-x; a verdict on anything but the round's current target is refused")
    s.add_argument("--findings", help="JSON list of {category, severity, text, loc[, engineering_reason]}")
    s.add_argument("--close", help="JSON list of {n, status: fixed|constrained|withdrawn, conditions}; withdrawn "
                                   "accepts the author's reason for a rejected finding, leaving it open disputes it; "
                                   "{\"ref\": \"RV-x#Fn\", \"status\": ..} closes a finding an ended design round "
                                   "of the same task left open (rl pack lists them)")
    s.add_argument("--doc", help="optional attachment, supplied as a regular file")
    s = ss.add_parser("reject", help="the author declines a finding with its reason (no consent needed)")
    s.add_argument("id", help="RV-x#Fn")
    s.add_argument("--reason", required=True)

    sp = add("advise", cmd_advise, "advice: ask (a consultation), answer")
    ss = subs(sp)
    s = ss.add_parser("ask")
    s.add_argument("--question", required=True)
    s.add_argument("--routes", help="the main hypotheses it is about (H-x,H-y, or all): the advisor reads their "
                   "evidence; a scientist that names none asks about its own route")
    s = ss.add_parser("answer")
    s.add_argument("id")
    s.add_argument("--doc", required=True)

    sp = add("question", cmd_question, "the coordinator asks a session a question; --close after reading the answer")
    sp.add_argument("--to")
    sp.add_argument("--on", help="the record it is about")
    sp.add_argument("--text")
    sp.add_argument("--ref", action="append")
    sp.add_argument("--close", metavar="MSG-x")
    sp = add("reply", cmd_reply, "reply to a dialogue entry addressed to you")
    sp.add_argument("id")
    sp.add_argument("--text", required=True)
    sp.add_argument("--ref", action="append")
    sp = add("discuss", cmd_discuss, "review discussion in an open round (RV-x) or on a finding (RV-x#Fn)")
    sp.add_argument("id")
    sp.add_argument("--text", required=True)
    sp.add_argument("--ref", action="append")

    sp = add("run", cmd_run, "runs: register, ended, record, import-result, reject-result, handled, cleanup, usage, show")
    ss = subs(sp)
    s = ss.add_parser("register", help="register a run and a prepared attempt (starts nothing)")
    s.add_argument("--task", required=True)
    s.add_argument("--request-id", required=True)
    s.add_argument("--arm")
    s.add_argument("--seed")
    s.add_argument("--config", help="the run's configuration as JSON: the whole configuration, to change a parameter the "
                                    "manifest lists under allowed; a deviation needs --deviation")
    s.add_argument("--split")
    s.add_argument("--commit")
    s.add_argument("--minutes", type=float, help="expected duration, for the overdue reminder (no cost estimate; runs sharing a "
                                          "job each give the job's)")
    s.add_argument("--trial", action="store_true", help="a trial run (tests, smoke, timing): never evidence, needs no review")
    s.add_argument("--deviation", help="register a run that differs from the manifest (not evidence)")
    s.add_argument("--purpose", choices=list(runs.PURPOSES))
    s.add_argument("--ticket")
    s.add_argument("--run", help="a new attempt of this run")
    s.add_argument("--resource")
    s.add_argument("--param", action="append", type=_param, metavar="NAME=VALUE")
    s = ss.add_parser("ended", help="the executor's command delivery: the notification JSON on stdin")
    s.add_argument("--attempt")
    s.add_argument("--outcome", choices=ENUMS["outcome"])
    s.add_argument("--note")
    s.add_argument("--namespace", help="the executor namespace the notification's job ids belong to")
    s = ss.add_parser("record", help="record an observation of an attempt (queries nothing)")
    s.add_argument("--observation")
    s.add_argument("--attempt")
    s.add_argument("--source", help="who observed it (default local-shell, unless the --observation file says)")
    s.add_argument("--observed-at")
    s.add_argument("--state", choices=ENUMS["execution_state"])
    s.add_argument("--outcome", choices=ENUMS["outcome"])
    s.add_argument("--raw-state")
    s.add_argument("--source-ref")
    s.add_argument("--record-id")
    s.add_argument("--exec-kind", choices=ENUMS["exec_kind"], default="local_process",
                   help="what ran it; a cluster job: hpc_job with --exec-namespace <the scheduler> and --exec-id <job id>")
    s.add_argument("--exec-namespace")
    s.add_argument("--exec-id")
    s.add_argument("--exec-locator")
    s.add_argument("--note")
    s = ss.add_parser("import-result", description="Imports what a run wrote (the skill's workflow.md, \"Result manifest\"). "
                      "List every raw output, failed attempts' too, under artifacts; a result that does not say what it "
                      "ran (arm, seed, commit, config) is not evidence.")
    s.add_argument("--attempt", required=True)
    s.add_argument("--manifest", required=True, help="the result manifest JSON: status, arm, seed, commit, config, "
                                                     "metrics, artifacts")
    s.add_argument("--request-id", required=True)
    s = ss.add_parser("reject-result")
    s.add_argument("id")
    s.add_argument("--reason", required=True)
    s = ss.add_parser("handled")
    s.add_argument("attempts", help="comma-separated attempt ids (ATT-x,ATT-y)")
    s.add_argument("--note", required=True)
    s.add_argument("--minutes", type=float, help="for one not ended: expect its end this many minutes from now "
                                                 "(default: its expected duration)")
    s = ss.add_parser("cleanup", description="The cleanup of a run's outputs (the experiment manifest's cleanup): prints the "
                      "command for each attempt with its variables set (SR_RUN_DIR, SR_ATTEMPT_ID, SR_ARM, SR_SEED) and where "
                      "to run it; with --record it records that it was run. rl runs and deletes nothing.")
    s.add_argument("attempts", nargs="+", help="attempt ids, space- or comma-separated (ATT-x ATT-y, ATT-x,ATT-y)")
    s.add_argument("--release", action="store_true", help="the manifest's release (what lets go of the files cleanup kept) "
                                                          "instead of its command")
    s.add_argument("--record", action="store_true", help="record that it was run (needs --exit)")
    s.add_argument("--exit", type=int, help="with --record: the exit code of what was run")
    s.add_argument("--ran", help="with --record: what was run, when it is not the manifest's text (recorded as other)")
    s.add_argument("--log", help="with --record: its output file (the end is kept)")
    s = ss.add_parser("usage")
    s.add_argument("--accounting-ref", required=True)
    s.add_argument("--quantity", type=float, required=True)
    s.add_argument("--unit", required=True)
    s.add_argument("--resource-type", required=True)
    s.add_argument("--hardware")
    s.add_argument("--basis", choices=ENUMS["usage_basis"], default="reported")
    s.add_argument("--source-ref")
    s.add_argument("--attempts", action="append")
    s.add_argument("--note")
    s.add_argument("--revise", action="store_true")
    s = ss.add_parser("show")
    s.add_argument("id", nargs="?")
    s.add_argument("--active", action="store_true")

    sp = add("paper", cmd_paper, "literature: add, search, link, access, list")
    ss = subs(sp)
    s = ss.add_parser("add")
    s.add_argument("identifier", nargs="?")
    s.add_argument("--title")
    s.add_argument("--authors", action="append")
    s.add_argument("--year", type=int)
    s.add_argument("--url")
    s.add_argument("--fetch", action="store_true")
    s = ss.add_parser("search")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=5)
    s = ss.add_parser("link")
    s.add_argument("source")
    s.add_argument("paper")
    s.add_argument("--relation", required=True, choices=["nearest_work", "motivated_by", "cites"])
    s.add_argument("--assessment", required=True, choices=PAPER_ASSESSMENTS)
    s.add_argument("--locator")
    s.add_argument("--note")
    s.add_argument("--note-file")
    s = ss.add_parser("access")
    s.add_argument("id")
    s.add_argument("--fulltext", required=True, choices=ENUMS["fulltext_access"])
    s.add_argument("--digest")
    ss.add_parser("list")

    sp = add("agent", cmd_agent, "a session's dialog: dialog (show it), answer (the coordinator selects an option)")
    ss = subs(sp)
    s = ss.add_parser("dialog")
    s.add_argument("name")
    s = ss.add_parser("answer")
    s.add_argument("name")
    s.add_argument("option")
    s.add_argument("--reason", required=True)
    s.add_argument("--dialog", help="the dialog instance the item was about (session-needs-decision names it): refused "
                                    "when the session stands at another; without it, the dialog it stands at now")
    _accept_global_options_everywhere(p)
    return p


def _accept_global_options_everywhere(parser: argparse.ArgumentParser) -> None:
    """Let --project, --json and --as also follow a subcommand (`rl decide ... --json`)."""
    def walk(pp: argparse.ArgumentParser) -> None:
        for action in pp._actions:
            if isinstance(action, argparse._SubParsersAction):
                for sub in set(action.choices.values()):
                    sub.add_argument("--project", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
                    sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
                    sub.add_argument("--as", dest="as_", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
                    walk(sub)
    walk(parser)


def main(argv: list[str] | None = None) -> int:
    launch.take_arrived()  # the bin/rl that forwarded here: read once, inherited by no child process
    args = build_parser().parse_args(argv)
    try:
        code = _main(args)
        # a short output is written when it is flushed, not when it is printed: a reader that went away is met here, where it
        # is no error, and not at the interpreter's exit, which would turn a command that succeeded into exit 120
        sys.stdout.flush()
        return code
    except BrokenPipeError:  # whoever reads our output went away (rl status | head): what was written stays written
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # (the flush at exit would meet it again)
        except (OSError, ValueError):
            pass
        return 0
    except Exception:  # not a refusal rl reports: the traceback, and where a plugin problem is recorded
        traceback.print_exc()
        store = getattr(args, "store", None)
        hint = unexpected_hint(store.project.root if store is not None else None)
        if args.command == "hook":  # a hook never stops the agent (principle 3): one valid answer, exit 0
            print(json.dumps({"systemMessage": f"smooth-research hook: {hint}"}))
            return 0
        print(hint, file=sys.stderr)
        return 1


def unexpected_hint(root) -> str:
    """The line after an unexpected error (design 2026-11-30 bugfix 010-012, 6.3): it may be a plugin problem or
    a malformed argument; a command may have written records before it failed."""
    try:
        from .cards import bug_reports_dir
        from .upgrade import build
        where = f"in {root}/{bug_reports_dir(root)}/" if root else \
            "in the directory your pack head names for them, or in your next note"
        made = f" (build {build()})"
    except Exception:  # the hint never hides the error it follows
        where, made = "in the directory your pack head names for them, or in your next note", ""
    return (f"unexpected error in smooth-research{made}; if the command wrote records before it, check them (rl show "
            f"/ rl status) before running it again; if this looks like a plugin problem, record it {where} "
            "(rl guide plugin-problem says how)")


def _main(args) -> int:
    try:
        gitops.PERSIST["on"] = not args.read_only  # the git facts cache is a file too
        gitops.new_epoch()  # what may change is learnt again by each command
        if args.read_only:
            _check_read_only(args)
        result = args.fn(args)
    except RLError as exc:
        if args.command == "hook":
            print(json.dumps({"systemMessage": f"smooth-research: {exc.message}"}))
            return 0
        print(f"error[{exc.code}]: {exc.message}", file=sys.stderr)
        if exc.details:
            print(json.dumps(exc.details, ensure_ascii=False, default=str, indent=1), file=sys.stderr)
        return 3 if exc.code in CONFLICT_CODES else 1
    warnings = list(getattr(args, "config_warnings", None) or [])
    store = getattr(args, "store", None)
    pin_warning = []
    if store is not None and not store.read_only and _writes(args):
        try:  # the first command that writes records chooses this rl when the project has no usable choice
            launch.ensure_pin(store)
        except Exception as exc:  # the command's own writes are committed: it succeeded; this is said, not hidden
            pin_warning = [f"the project's rl (research/state/rl) was not chosen: {getattr(exc, 'message', None) or exc}"
                           "; the next command that writes tries again"]
            warnings += pin_warning
    if store is not None and isinstance(result, dict) and (result.get("wake") or result.get("close")):
        result["notified"] = handoff(store, args, result)
    if store is not None and not store.read_only and args.command in progress.COMMANDS and isinstance(result, dict):
        try:  # the next step of the one who ran a key command (design 2026-12-08, 2), after the handoffs were made
            steps = progress.after(store, _actor(args), args, result)
        except Exception:  # noqa: BLE001 -- guidance, never a failure
            steps = []
        if steps:
            result = {**result, "next": [*(result.get("next") or []), *steps]}
    upgraded = getattr(store, "upgraded", None) if store is not None and args.command != "hook" else None
    if upgraded and isinstance(result, dict):
        result = {**result, "upgraded": upgraded}  # --json says what the open did, the text says it below
    if pin_warning and isinstance(result, dict) and args.command != "hook":
        result = {**result, "warnings": [*(result.get("warnings") or []), *pin_warning]}  # also to --json
    if args.command == "hook" or args.json:
        print(json.dumps(result, ensure_ascii=False, default=str, indent=None if args.command == "hook" else 1))
    else:
        print(result.get("summary", ""))
        for f in result.get("flags") or []:
            print(f"flag: [{f['code']}] {f['text']}")
        for w in dict.fromkeys([*(result.get("warnings") or []), *warnings]):
            print(f"warning: {w}")
        for line in [*(result.get("notified") or []), *(upgrade.notes(store.project, upgraded) if upgraded else [])]:
            print(f"notice: {line}")
        for step in result.get("next") or []:
            print(f"next: {step}")
    return 0


def handoff(store: Store, args, result: dict) -> list[str]:
    """After the records commit, try the accepting or cancelling author's researcher and announce the handoff."""
    from . import sessions
    me = getattr(_actor(args), "name", None)
    lines: list[str] = []
    names = [n for n in result.get("wake") or [] if n and n != me]
    task_ids = result.get("close") or []
    review_id = result.get("id") if args.command == "review" and args.action == "answer" else None
    closures = []
    shown = []
    try:
        closures = sessions.handoff_closures(store, task_ids, review_id)
    except Exception as exc:
        lines.append(f"could not read session closing instructions: {exc}; see rl inbox")
    for item in closures:
        if item.to != me:
            names.append(item.to)
            continue
        if (item.subject in task_ids and args.command == "task" and args.action in ("accept", "cancel")
                and herdr.problem() is None):
            try:
                lines.append(sessions.close(store, item.frm, f"{item.subject} ended", expect=item.extra["rev"]))
            except Exception as exc:
                lines.append(f"{item.frm}: could not close ({exc})")
        else:
            shown.append(item)
    if shown:
        try:
            with store.read() as tx:
                sender = sessions.open_record(tx, me)
            shown = [i for i in shown if not i.told_in((sender or {}).get("told") or {})]
            if sender and shown and not sessions.mark_told(store, sender["id"], shown, "included in the command output"):
                lines.append("could not record the closing instructions as delivered")
        except Exception as exc:
            lines.append(f"could not record the closing instructions as delivered: {exc}")
        lines += [i.cmd for i in shown]
    try:
        lines += sessions.wake_all(store, names, closures) if closures else sessions.wake_all(store, names)
    except Exception as exc:  # the records are written; the notice is only a pointer
        lines.append(f"could not notify {', '.join(names)}: {exc}; your record is saved, and they find the item in "
                     "rl inbox; remedy: rl resume")
    if result.get("focus") and result["focus"] != me:  # the session the user talks to next: its tab in front
        try:
            lines += [x for x in [sessions.focus(store, result["focus"])] if x]
        except Exception as exc:
            lines.append(f"could not bring {result['focus']}'s tab to the front: {exc}")
    return lines
