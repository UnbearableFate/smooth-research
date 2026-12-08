"""Tasks, phases and decision requests (design chapters 6 and 7; 2026-11-27 design 3.2, 3.3, 5).

Kinds: hypothesis (one hypothesis for one scientist, who owns the whole test), prep (preparation work, with a done
check) and execute (one piece of experiment code for one experiment); in older records also tree and phase (a phase
conclusion is the coordinator's decision now, design 2026-11-28 ownership 3.3). The coordinator makes hypothesis
tasks (queued until released, which gives them to the hypothesis's scientist); the scientist makes execute and prep
tasks under its hypothesis task (PART_OF) when their work is at hand, and usually dispatches them to researchers.
Every task belongs to a hypothesis task and so to its scientist; a prep task the coordinator makes itself (the
public preparation tasks of older records) is the coordinator's: it answers for it. Acceptance merges (gitops): the
creator accepts.

A command refuses only what it cannot record, or what would be recorded falsely; every other rule of the process is
followed with a flag on the record (flags.py). Who runs a command is no rule: it is on the event. A command that
hands work on names the sessions to tell (result "wake"; cli.handoff tells them) and the tasks whose sessions' work
ended (result "close").
"""

from __future__ import annotations

import re
import shlex
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import branches, cleanups, compute, documents, flags, gitops, manifest
from .flags import Flags
from .project import tests_mode
from .research import design_key, sealed_copy, task_design, task_experiment
from . import reviews
from .roles import Actor, need, scientist_of, session_name, task_of
from .schema import TASK_DONE
from .store import Store, Tx
from .util import RLError, digest_json, now_utc, parse_time

NOTE_CHARS = 300
GUIDANCE_SECONDS = 8  # what the git questions of a hint about leftovers may take in all (progress.HINT_SECONDS)
WORK = "research/work"


def work_dir(tid: str) -> str:
    return f"{WORK}/{tid}"


def _note(text: str | None, fl: Flags) -> str | None:
    """A note is recorded whole; notices and to-do notes show its first NOTE_CHARS characters (the 11-10 cap is a
    reminder now, 5.2)."""
    if text and len(text) > NOTE_CHARS:
        fl.add("long-note", f"a note of {len(text)} characters: notices and to-do notes show its first "
                            f"{NOTE_CHARS}; put the rest in a record or a document and point to it")
    return text


def _hold(tx: Tx, task: dict, holder: str | None) -> dict:
    history = list(task.get("holders") or [])
    if holder:
        history.append({"holder": holder, "at": now_utc()})
    return {"holder": holder, "holders": history,
            **({"dispatch_wait_on": None} if holder != task.get("holder") else {})}


def hypothesis_task_of(tx: Tx, task: dict) -> dict | None:
    """The hypothesis task an execute or prep task is part of."""
    found = [e["id"] for e in tx.out(task["id"], "part_of")]
    return tx.require(found[0]) if found else None


def merge_target(tx: Tx, task: dict, fresh: bool = False, exists=None) -> str | None:
    """The branch an acceptance of this task merges into (design 2026-12-08, 3.2): the branch of the nearest task above it
    (part_of) that has one and still takes work (open, active, blocked: a delivered route is on its way to the mainline
    as it was delivered), else None, the mainline. A task that is accepted, or whose acceptance began, keeps the one it
    recorded (Task.merge_into; an older record has none: the mainline), unless fresh asks the records again. exists: a
    route whose branch it says is gone (deleted by hand) is passed over, as a route without a branch is."""
    if not fresh and (task.get("state") == "accepted" or task.get("merge_state") in ("merging", "merged")):
        return task.get("merge_into")
    seen, cur = {task["id"]}, task
    while True:
        above = [e["id"] for e in tx.out(cur["id"], "part_of") if e["id"] not in seen]
        if not above:
            return None
        cur = tx.require(above[0], "Task")
        seen.add(cur["id"])
        if cur["state"] in ("open", "active", "blocked") and cur.get("branch") and (not exists or exists(cur["branch"])):
            return cur["branch"]


def has_branch(project) -> Callable[[str], bool]:
    """merge_target's exists: whether the repository still has the branch."""
    return lambda branch: bool(gitops.target_tip(project, branch))


def target_label(target: str | None) -> str:
    """The merge target as a sentence names it."""
    return "the mainline" if not target else f"the route's branch {target}"


def phase_of(tx: Tx, task_id: str) -> dict | None:
    found = [e["id"] for e in tx.out(task_id, "in_phase")]
    return tx.require(found[0]) if found else None


# -- making tasks ---------------------------------------------------------------------------------------------


def create(store: Store, actor: Actor, kind: str, title: str, targets: list[str] = (), priority: int | None = None,
           envelope: str | None = None, reason: str | None = None, phase: str | None = None,
           experiment: str | None = None, requirement: str | None = None, done_check: str | None = None,
           estimate: str | None = None, mandate: str | None = None, depends_on: list[str] = ()) -> dict:
    """The coordinator queues hypothesis tasks (and, as in older records, phase tasks and prep tasks of its own); a
    scientist makes execute and prep tasks in its hypothesis task and holds them at once, unless they wait on
    unaccepted tasks (DEPENDS_ON): those wait without a worktree until rl task accept says their prerequisites
    are in (3.3). A hypothesis task names its scientist: the session of its first hypothesis (scientist-H1)."""
    if kind == "tree":
        raise RLError("INVALID", "the tree is no task any more: the tree builder drafts it (rl tree open) and "
                                 "rl tree record records it once the user approved it")
    fl = _check(actor, *(("coordinator",) if kind in ("hypothesis", "phase") else ("scientist",) if kind == "execute"
                         else ("coordinator", "scientist")), what=f"making a {kind} task")
    coordinators = kind in ("hypothesis", "phase") or (kind == "prep" and actor.role == "coordinator")
    tier_note, via = "", None
    card = ("a hypothesis task card has four items: --targets H-x, --priority N, --envelope \"about 4 MIG·h\" (by "
            "default the tier ceiling in docs/constraints.md of its one hypothesis), --reason \"<why here>\"")
    if kind == "hypothesis" and (not targets or priority is None or not reason
                                 or (not envelope and len(targets) != 1)):
        raise RLError("INVALID", card + ("; with several targets give --envelope for them together"
                                         if targets and len(targets) > 1 and not envelope else ""))
    if kind == "phase" and not phase:
        raise RLError("INVALID", "a phase conclusion task names its phase (--phase PH-x)")
    if kind == "execute" and not experiment:
        raise RLError("INVALID", "an execute task carries one experiment (--experiment E-x)")
    if kind == "prep" and (not requirement or not done_check):
        raise RLError("INVALID", "a preparation task needs --requirement (what to produce) and --done-check (a "
                                 "command that passes when it is done)")
    prep = documents.prepare(store.project, mandate, "mandate") if mandate else None
    warnings: list[str] = []
    with store.write() as tx:
        parent = None
        if kind == "hypothesis":  # a stage is its route scientist's, tested under the route's task (design 2026-12-07, 2.5)
            from .research import route_of
            for t in targets:
                h = tx.require(t, "Hypothesis")
                if h.get("kind") == "stage":
                    route = route_of(tx, h["id"])
                    of = f"{tx.require(route)['label']}'s route ({route})" if route else "its route"
                    warnings.append(f"{h['id']} is a stage of {of}: its scientist tests it under that route's task, "
                                    "no task of its own is needed")
        if not coordinators:  # the hypothesis task of the caller's work: its own, or the one its task is part of
            found = task_of(tx, actor)
            if found and found["kind"] != "hypothesis":
                found = next((tx.get(e["id"], "Task") for e in tx.out(found["id"], "part_of")), None)
            if found and found["kind"] == "hypothesis":
                parent = found
        if not title:
            named = [tx.require(t, "Hypothesis")["title"] for t in targets] or \
                [tx.require(experiment, "Experiment")["title"]] if (targets or experiment) else []
            if not named:
                raise RLError("INVALID", "--title is needed (a hypothesis task takes its hypothesis's title)")
            title = ("Test " if kind == "hypothesis" else "") + "; ".join(named)
        if kind == "hypothesis" and not envelope:  # read in this transaction: a tier revised meanwhile counts
            first = tx.require(targets[0], "Hypothesis")
            from .research import route_of
            route = route_of(tx, first["id"]) if first.get("kind") == "stage" else None  # a stage has no tier
            envelope, tier_note = tier_envelope(tx, store.project, route or targets[0])
            if not envelope:
                raise RLError("INVALID", f"{card}; " + (f"{first['id']} is a stage of route {route}: " if route else "")
                              + tier_note)
            via = route
        tid = tx.next_id("Task")
        deps = [tx.require(d, "Task") for d in depends_on]
        waiting = [d["id"] for d in deps if d["state"] not in ("accepted", "cancelled")]
        held = not coordinators and not waiting
        scientist = None
        if kind == "hypothesis":  # the scientist follows the hypothesis: one name from its release to its verdict
            scientist = session_name("scientist", tx.require(targets[0], "Hypothesis")["label"])
        tx.create("Task", {"id": tid, "title": title, "kind": kind, "state": "queued" if coordinators else
                           ("active" if held else "open"), "revision": 1, "creator": actor.name,
                           "priority": priority, "envelope": envelope, "reason": reason, "requirement": requirement,
                           "done_check": done_check, "estimate": estimate, "scientist_session": scientist})
        if prep:
            tx.update(tid, {"mandate_ref": documents.register(tx, prep, tid)})
        for t in targets:
            tx.link("targets", tid, tx.require(t, "Hypothesis")["id"])
        if experiment:
            tx.require(experiment, "Experiment")
            tx.link("targets", tid, experiment)
        if phase:
            tx.require(phase, "Phase")
            tx.link("targets" if kind == "phase" else "in_phase", tid, phase)
        if parent:
            tx.link("part_of", tid, parent["id"])
        for d in deps:
            tx.link("depends_on", tid, d["id"])
        into = None
        if held:
            tx.update(tid, _claim_changes(tx, store, tx.require(tid), actor.name))
            into = merge_target(tx, tx.require(tid))
            behind = _behind_mainline(store, into, tid)
            if behind:
                warnings.append(behind)
        fl.write(tx, tid)
        tx.event("task.created", tid, f"{kind}: {title}")
        task = tx.require(tid)
        later = " and ".join(sorted({target_label(merge_target(tx, d)) for d in deps if d["id"] in waiting}))
    where = f"; worktree {task['worktree']}" if task.get("worktree") else ""
    waits = "" if coordinators or held else \
        f"; it waits on {', '.join(waiting)}: rl task dispatch {tid} hands it to its researcher, whose session " \
        f"opens when they are accepted; rl task claim {tid} starts its branch now (merge {later} into it once they are in)"
    given = ""
    if tier_note and kind == "hypothesis":  # the envelope came from a tier: of the hypothesis, or of a stage's route
        given = f"; envelope from route {via}'s tier: {envelope} ({tier_note})" if via else \
            f"; envelope {envelope} ({tier_note})"
    return _submodules(store, _result(tid, f"{tid} {kind} {task['state']}: {title}{where}{waits}{given}", fl,
                                      warnings=warnings), tid)


def _behind_mainline(store: Store, branch: str | None, tid: str) -> str | None:
    """A route's branch that lacks commits the mainline has gone on to (another route's, or a public preparation task's):
    a task started on it does not have that code until its scientist merges the mainline into the branch (design
    2026-12-08, 3.2). None for the mainline itself, or when the branch holds it all."""
    if not branch:
        return None
    main, tip = gitops.mainline_tip(store.project), gitops.target_tip(store.project, branch)
    if not main or not tip or gitops.is_ancestor(store.project, main, tip):
        return None
    n = gitops.commits_after(store.project, tip, main)
    return (f"{branch} does not hold the mainline ({n} commit(s) of it are not in the branch): this task's code lacks "
            f"them; if it needs them, merge the mainline into {branch} (in the route's worktree), then {branch} into "
            f"{gitops.branch_name(store.project, tid)}")


def tier_envelope(tx: Tx, project, target: str) -> tuple[str | None, str]:
    """A hypothesis task's envelope by default: its hypothesis's tier ceiling in docs/constraints.md (tree stages
    design 2.4), kept on the task as it is now. (None, why) when the tier is undecided or has no ceiling there."""
    from .project import constraint_tiers
    h = tx.require(target, "Hypothesis")
    tier = h.get("tier") or "undecided"
    if tier == "undecided":
        return None, (f"{h['label']}'s tier is undecided: the user gives one before its test starts (rl hypothesis "
                      f"revise {h['id']} --tier low|mid|high --reason \"<their words>\"), or give --envelope")
    ceiling = constraint_tiers(project).get(tier)
    if not ceiling:
        return None, (f"docs/constraints.md gives no ceiling for {h['label']}'s tier {tier} (a line '- {tier}: "
                      "<quantity> <unit>' in its Resource ceiling section): give --envelope")
    return ceiling, f"tier {tier} of {h['label']}, from docs/constraints.md"


def waits_on(tx: Tx, tid: str) -> list[str]:
    """The tasks a task depends on that are not accepted yet. A cancelled one will never be: it is not waited on
    (the one who answers for the task hears of it, inbox.task_results)."""
    return [d["id"] for d in tx.out(tid, "depends_on")
            if tx.require(d["id"])["state"] not in ("accepted", "cancelled")]


def approval_problem(tx: Tx, tid: str) -> str | None:
    """Why the user's approval asked on a task is missing: the latest approval request on it is not answered, or was
    answered with change (5.2). None when nothing was asked, or it was approved."""
    asks = [a for a in tx.all("Ask", task_id=tid) if a["kind"] == "approval"]
    if not asks:
        return None
    a = asks[-1]
    if a["state"] != "answered":
        return f"the user's approval {a['id']} is not answered"
    if (a.get("choice") or "") != "approve":
        return f"the user answered {a['id']} with change: {(a.get('answer') or '')[:200]}"
    return None


def _check(actor: Actor | None, *roles: str, what: str) -> Flags:
    """The flags of one command. The roles are the ones that usually run it, for the reader: any session may (the
    command is refused only without a session identity, since nothing could say who did it)."""
    fl = Flags(actor.name if actor else "?")
    need(actor, *roles, what=what, flags=fl)
    return fl


def _result(rid: str, summary: str, fl: Flags | None = None, **more) -> dict:
    out = {"id": rid, "summary": summary, **{k: v for k, v in more.items() if v}}
    if fl:
        out["flags"] = fl.items
    return out


def _submodules(store: Store, out: dict, tid: str) -> dict:
    """The worktree's submodules to initialize as a next step (llm-opt bugfix design 1.3): checked after the write,
    outside the records' lock, and never done here (a slow clone would hold up every other command)."""
    try:
        hint = gitops.submodule_hint(store.project, tid)
    except RLError:
        hint = None
    if hint:
        out["next"] = list(out.get("next") or []) + [hint]
    return out


def _claim_changes(tx: Tx, store: Store, task: dict, holder: str) -> dict:
    start = merge_target(tx, task, exists=has_branch(store.project))  # from where it will merge
    branch, path = gitops.make_worktree(store.project, task["id"], start)
    return {"state": "active", **_hold(tx, task, holder), "branch": branch,
            "worktree": str(gitops.checkout_in(store.project, task["id"])), "revision": task["revision"] + 1}


def claimant(task: dict) -> str:
    """Who a task goes to: the scientist of its hypothesis on a hypothesis task (a scientist named after the task
    on the phase and tree tasks of older records), the researcher session on a prep task the coordinator made, and
    the scientist that made any other task."""
    if task["kind"] in ("hypothesis", "tree", "phase"):
        return scientist_of(task)
    if task["kind"] == "prep" and task["creator"] == "coordinator":
        return session_name("researcher", task["id"])
    return task["creator"]


def claim(store: Store, actor: Actor, tid: str) -> dict:
    """Take a task (3.3): an open one (its branch and worktree are made from the mainline now, also before its
    prerequisites are accepted), or a held one taken over (the earlier holder is told). A task delivered or ended
    is not claimed: that would contradict its recorded end."""
    fl = _check(actor, "scientist", "researcher", "coordinator", what="claiming a task")
    with store.write() as tx:
        task = tx.require(tid, "Task")
        if task["state"] in TASK_DONE + ("delivered", "merging"):
            raise RLError("CONFLICT", f"{tid} is {task['state']}: it cannot be claimed now"
                          + (" (rl task return gives a delivered task back to its holder)"
                             if task["state"] == "delivered" else ""))
        before = task.get("holder")
        if before == actor.name and task.get("worktree"):
            return _result(tid, f"{tid} is yours already; worktree {task['worktree']}")
        waiting = waits_on(tx, tid)
        nxt = []
        if waiting and not task.get("worktree"):
            later = " and ".join(sorted({target_label(merge_target(tx, tx.require(d, "Task"))) for d in waiting}))
            nxt.append(f"its branch starts before {', '.join(waiting)} is in: when it is accepted, merge {later} into "
                       f"{gitops.branch_name(store.project, tid)}")
        if task.get("worktree"):
            changes = {**_hold(tx, task, actor.name), "revision": task["revision"] + 1,
                       **({"state": "active"} if task["state"] == "blocked" else {})}
        else:
            changes = _claim_changes(tx, store, task, actor.name)
        tx.update(tid, changes)
        fl.write(tx, tid)
        other = before if before and before != actor.name else None
        tx.event("task.claimed", tid, actor.name + (f", taken from {other}" if other else ""))
        task = tx.require(tid)
    taken = f"; taken from {other}, who is told" if other else ""
    return _submodules(store, _result(tid, f"{tid} held by {actor.name}; worktree {task['worktree']}{taken}", fl,
                                      next=nxt, wake=[other] if other else None), tid)


def release(store: Store, actor: Actor, tid: str) -> dict:
    """The coordinator releases a queued task to the session it goes to (3.2): a hypothesis task to the scientist of
    its hypothesis (a prep task of its own to a researcher); its branch and worktree are made now. One waiting on
    unaccepted tasks stays unassigned until rl task accept of the last of them. An approval asked on the task and
    not given is flagged."""
    fl = _check(actor, "coordinator", what="releasing a task")
    with store.write() as tx:
        task = tx.require(tid, "Task")
        if task["state"] != "queued":
            raise RLError("CONFLICT", f"{tid} is {task['state']}, not queued: it was released already")
        why = approval_problem(tx, tid)
        if why:
            fl.add("unapproved", f"released although {why}")
        waiting = waits_on(tx, tid)
        who = claimant(task)
        changes = {"state": "open", "released_at": now_utc(), "revision": task["revision"] + 1}
        tx.update(tid, changes)
        if not waiting:
            tx.update(tid, _claim_changes(tx, store, tx.require(tid), who))
        fl.write(tx, tid)
        tx.event("task.released", tid, task["title"] + (f"; waits on {', '.join(waiting)}" if waiting else
                                                        f"; to {who}"))
    if waiting:
        return _result(tid, f"{tid} released; it waits on {', '.join(waiting)}: rl task accept of the last of them "
                            f"hands it to {who}", fl)
    return _submodules(store, _result(tid, f"{tid} released to {who}", fl, wake=[who]), tid)


def cancel(store: Store, actor: Actor, tid: str, reason: str) -> dict:
    """Cancel a task and hand stop notices and closing instructions to their recipients."""
    fl = _check(actor, "coordinator", "scientist", what="cancelling a task")
    with store.write() as tx:
        task = tx.require(tid, "Task")
        if task["state"] in TASK_DONE:
            raise RLError("CONFLICT", f"{tid} is already {task['state']}")
        tx.update(tid, {"state": "cancelled", "cancel_reason": reason, "revision": task["revision"] + 1,
                        "dispatch_wait_on": None})
        fl.write(tx, tid)
        tx.event("task.cancelled", tid, reason)
        # the tasks that waited on it and now wait on nothing: their holder goes on without it, or their creator
        # dispatches, claims or cancels one not started (nothing is handed on here: the choice is theirs)
        dependents = [tx.require(e["id"], "Task") for e in tx.inc(tid, "depends_on")]
        freed = [d for d in dependents
                 if d["state"] in ("open", "active", "blocked") and not waits_on(tx, d["id"])]
        resumed = dispatch_wait_holders(tx, tid, dependents)
    if task["kind"] == "hypothesis":
        resumed.append("coordinator")
    holder = task.get("holder")
    told, warnings = ([holder] if holder else []) + resumed, []
    if freed:  # whoever has the item that says so now: the holder, the scientist of a released hypothesis task or
        # of the hypothesis whose card stands for a task it does itself, the creator of one not started (item 15)
        from .inbox import all_items
        try:
            with store.read() as tx:
                ids = {d["id"] for d in freed} | {e["id"] for d in freed for e in tx.out(d["id"], "part_of")}
                told += [i.to for i in all_items(tx, store.project.config) if i.subject in ids and i.to != "user"]
        except RLError as exc:  # the cancellation is recorded: only the notice is missing
            warnings.append(f"could not work out whom to tell ({exc.message[:200]}): rl inbox shows it")
    return _result(tid, f"{tid} cancelled: {reason} (running jobs are not cancelled by this)", fl, close=[tid],
                   wake=list(dict.fromkeys(told)) or None, warnings=warnings,
                   next=[f"{d['id']} waited on {tid} and waits on nothing now: its holder or creator decides how it "
                         "goes on" for d in freed] + worktree_hint(store, tid))


# -- tests ----------------------------------------------------------------------------------------------------


def test_command(tx: Tx, task: dict) -> str | None:
    """A prep task's done check; an execute task's semantic tests, from the design sealed for it (a later
    revision of the experiment is not this task's)."""
    return test_target(tx, task)[0]


def test_target(tx: Tx, task: dict) -> tuple[str | None, str | None]:
    """(command, design key) of a task's tests, both from one reading of its design: the design sealed for it
    once handed over (a researcher's test credits that handoff), else the draft as it stands."""
    if task["kind"] == "prep":
        return task.get("done_check"), None
    exp = task_design(tx, task["id"])
    return (exp or {}).get("semantic_tests"), design_key(exp)


CHECK_SECONDS = 1800  # how long a test command may take (30 minutes)


def run_check(store: Store, task_id: str, command: str, cwd=None, timeout: float = CHECK_SECONDS) -> tuple[bool, str]:
    """Run a test command in the task's checkout and say whether it passed and how it ended. It runs in a session of
    its own, so that when it takes too long the shell and everything it started (background processes too) are
    killed together and reaped, and what it had written is kept (design 12-01, D6)."""
    import os
    import signal
    where = cwd or gitops.checkout_in(store.project, task_id)
    # one stream in the order it was written: a test runner's summary, written last, stays at the end (an
    # installer's log on stderr no longer follows it, llm-opt bugfix design 1.1)
    proc = subprocess.Popen(command, shell=True, cwd=where, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", env=_check_env(store), start_new_session=True)
    def kill_group() -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
    try:
        text, _ = proc.communicate(timeout=timeout)
    except BaseException as exc:  # a Ctrl-C reaches this process, not the command's session: it is ended with it
        if not isinstance(exc, subprocess.TimeoutExpired):
            kill_group()
            proc.wait()
            raise
        kill_group()
        try:
            text, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:  # a process that left the group still holds the output: not waited for
            proc.stdout.close()
            text = ""
        after = f"{timeout:g} second{"s" if timeout != 1 else ""}" if timeout < 120 else f"{timeout / 60:g} minutes"
        said = f"timed out after {after}; its processes were killed"
        tail = " | ".join((text or "").strip().splitlines()[-6:])[-300:]
        return False, said + (f"; it had written: {tail}" if tail else "")
    tail = (text or "").strip().splitlines()[-6:]
    return proc.returncode == 0, " | ".join(tail)[-400:]


def _check_env(store: Store) -> dict:
    import os
    env = dict(os.environ)
    env.pop("VIRTUAL_ENV", None)
    return env


def _tested_by_job(store: Store, tid: str, record: str, attempt: str | None, commit: str | None,
                   log: str | None) -> tuple:
    """(command, commit, design, passed, detail, source check, time) of a test job whose outcome is recorded. `log` is the
    location already resolved by absolute_log (once, by the caller): the detail names that string."""
    if record not in ("pass", "fail") or not attempt:
        raise RLError("INVALID", "--record pass|fail with --attempt <the attempt of the test job>")
    register = (f"rl run register --task {tid} --request-id <new id> --purpose design-test --minutes N "
                "[--resource R]")
    with store.read() as tx:
        att = tx.require(attempt, "Attempt")
        run = tx.require(att["run_id"], "Run")
    ran = (run.get("spec") or {}).get("test") or {}
    if run["task_id"] != tid or run.get("purpose") not in ("design-test", "review-test") or not ran.get("command"):
        raise RLError("INVALID", f"{attempt} is not a test job of {tid}: register one with {register}")
    if commit and gitops.rev(store.project, commit) != run["code_commit"]:
        raise RLError("INVALID", f"{attempt} tested {run['code_commit'][:12]}, not {commit[:12]}")
    command, at, design = ran["command"], run["code_commit"], ran.get("design")
    checked = source_check(att, store.project.root)
    # results are ordered by when the job ended as observed (the executor's time), else when rl heard of it
    when = att.get("last_trusted_at") if att.get("execution_state") == "ended" else None
    when = when or att.get("closed_at") or now_utc()
    return command, at, design, record == "pass", f"job {attempt}, log {log or 'not given'}", checked, when


def _tested_here(store: Store, tid: str, warnings: list[str]) -> tuple:
    """(command, commit, design, passed, detail, source check, time) of the task's tests run here, at the head of its
    worktree."""
    checked = None
    if tests_mode(store.project.config) == "job":
        warnings.append(f"compute.tests is job: the tests ran here; usually they run as a short job (rl run "
                        f"register --task {tid} --request-id <new id> --purpose design-test --minutes N), then rl "
                        f"task test {tid} --record pass|fail --attempt <ATT>")
    here = gitops.checkout_in(store.project, tid)
    began = gitops.source_state(here)
    if began.dirty:
        raise RLError("INVALID", f"{tid}'s worktree has uncommitted changes: tests are recorded for a commit")
    at = gitops.head(store.project, tid)
    with store.read() as tx:
        command, design = test_target(tx, tx.require(tid, "Task"))
    ok, detail = run_check(store, tid, command)
    when = now_utc()
    # what ran is the commit only if the worktree stayed there (llm-opt 008: it was edited during a test)
    ended = gitops.source_state(here, at)
    if not ended.clean:
        raise RLError("CONFLICT", f"{tid}'s worktree changed while the test ran (its HEAD or tracked files): this "
                                  f"result is not of {at[:12]}, so nothing was recorded; test again")
    # files git neither tracks nor ignores, at the start or the end: the command may have used them, and then this
    # result is of no commit. The outcome is recorded as it was; like a test job's, it counts for no commit
    loose = sorted(set(began.untracked) | set(ended.untracked))
    if loose:
        checked = f"mismatch: untracked files: {gitops.untracked_text(loose)}"
    return command, at, design, ok, detail, checked, when


def test(store: Store, actor: Actor, tid: str, record: str | None = None, commit: str | None = None,
         log: str | None = None, attempt: str | None = None) -> dict:
    """Run the task's tests (an execute task's semantic tests, a prep task's done check) at its committed head and
    record the outcome; with record (pass|fail), record the outcome of a test job instead (compute.tests: job): the
    job's run says which command it ran at which commit (registered with --purpose design-test), so a command
    changed since is not marked as tested."""
    fl = _check(actor, "scientist", "researcher", what="testing a task")
    with store.read() as tx:
        task = tx.require(tid, "Task")
        command = test_command(tx, task)
    warnings = []
    if not command:
        raise RLError("INVALID", f"{tid} has no test command: set the experiment's --semantic-tests (execute) or the "
                                 "task's done check (prep)")
    if attempt and not record:
        raise RLError("INVALID", "--attempt names a test job whose outcome you record: give --record pass|fail")
    if commit and not record:  # it would run at the worktree's HEAD and be recorded as that, not as the commit
        raise RLError("INVALID", f"rl task test {tid} runs at the worktree's HEAD. To test {commit[:12]}, run it as a "
                                 f"job: rl run register --task {tid} --request-id <new id> --purpose design-test "
                                 f"--commit {commit} --minutes N [--resource R]; rl compute steps --attempt ATT "
                                 f"stages that commit; then rl task test {tid} --record pass|fail --attempt ATT")
    located = absolute_log(log) if record else None  # resolved once: (the path, whether the file system resolved it)
    resolved = located[0] if located else None  # the record and the sampling below use this one string
    if record:
        command, at, design, ok, detail, checked, when = _tested_by_job(store, tid, record, attempt, commit, resolved)
    else:
        command, at, design, ok, detail, checked, when = _tested_here(store, tid, warnings)
    with store.read() as tx:
        before = merge_state(tx, store.project, tx.require(tid, "Task"))
        target = merge_target(tx, tx.require(tid, "Task"), exists=has_branch(store.project))
    tip = gitops.target_tip(store.project, target)  # a result at its merge target's tip counts for a merge check (1.3)
    with store.write() as tx:
        task = tx.require(tid, "Task")
        outcome = "pass" if ok else "fail"
        if not attempt and test_target(tx, task) != (command, design):  # the design changed while the test ran
            raise RLError("CONFLICT", f"{tid}'s design or test command changed while the test ran: nothing was "
                                      "recorded; test again")
        same = [t for t in task.get("tests") or [] if attempt and t.get("attempt") == attempt]
        if same:  # one job, one result: a repeated report changes nothing, but fills in a check not read before
            if same[0]["outcome"] != outcome:
                raise RLError("CONFLICT", f"{attempt}'s result is recorded as {same[0]['outcome']} already")
            stored = same[0].get("source_check")  # unknown when recorded (no value, or not conclusive): a later
            if not (not conclusive(stored) and conclusive(checked)):  # conclusive check fills it in
                return {"id": tid, "passed": ok, "duplicate": True,
                        "summary": f"{tid}: {attempt}'s result ({outcome}) is recorded already"}
            # the check was not known when it was recorded; filling it in is not changing a fact (4.4)
            tests = [{**t, "source_check": checked} if t is same[0] else t for t in task.get("tests") or []]
            tx.update(tid, {"tests": tests})
            tx.event("task.test-source", tid, f"{attempt}: {checked}")
        else:
            if checked == "unverified":
                fl.add("source-unverified", f"{attempt} ran in {tid}'s worktree and its source check files were not "
                                            "readable when its result was recorded", {"attempt": attempt})
            # the end of the file the detail names, as it is at this moment; a path the file system could not resolve is not
            # opened (a name that resolved to nothing may name another job's file by the time it is read): unreadable
            seen = ({} if not located else log_seen(resolved) if located[1] else {"log_state": "unreadable"})
            tests = list(task.get("tests") or []) + [{"commit": at, "command": command, "outcome": outcome,
                                                      "at": when, "by": actor.name, "detail": detail,
                                                      "design": design, **({"attempt": attempt} if attempt else {}),
                                                      **seen,
                                                      **({"source_check": checked} if checked else {}),
                                                      **({"target_tip": tip, **({"into": target} if target else {})}
                                                         if tip else {})}]
            tx.update(tid, {"tests": tests})
            fl.write(tx, tid)
            tx.event("task.tested", tid, f"{'pass' if ok else 'fail'} at {at[:12]}: {command}")
        task = tx.require(tid, "Task")
        after = merge_state(tx, store.project, task)
        tidy = compute.cleanup_hint(tx, store.project, [attempt]) if attempt else []
    said = {"unverified": "\nits source check could not be read (source_check.start/.end in the run directory): "
                          "it counts for now and is flagged; once the files are there, run this command again",
            None: "", "ok": ""}.get(checked, f"\nits source check says {checked}: recorded, and it counts for no "
                                             "commit (the code it ran was not the commit it tested)")
    if (checked or "").startswith("mismatch: untracked files"):
        said = (f"\nfiles git does not track were there ({checked.split(': ', 2)[-1]}): the command may have used "
                "them, so this result is recorded and counts for no commit. A file the test uses has to be committed "
                "(then test again); only files the run produces (logs, outputs) go in .gitignore")
    if same:
        said = f"\n{attempt}'s result ({outcome}) was recorded already; its source check is now {checked}" + (
            "" if checked == "ok" else ": it no longer counts for any commit")
    if ok and not record:  # the last step before delivering: what no task owns is listed now (design 3.3)
        warnings = warnings + _leftover_warnings(store, tid)
    out = {**_result(tid, f"{tid} tests {'pass' if ok else 'FAIL'} at {at[:12]} ({command})"
                     + ("" if ok else f": {detail}") + _manifest_note(store, tid, at) + said
                     + "".join(f"\n{t}" for t in tidy), fl, warnings=warnings),
           "passed": ok}
    seen = (before.outcome, before.key) if before else ("pass", None)  # no merge check owed before: as if passed
    if after and (after.outcome, after.key) != seen and (before or after.outcome in ("fail", "none")):
        if after.outcome == "pass":
            out["summary"] += f"\nthe merge check of {tid} is done: {after.settled_text()}"
            hint = worktree_hint(store, tid)
            if hint:
                out["next"] = list(out.get("next") or []) + hint
        elif after.outcome == "fail":
            to = decider(task)
            with store.read() as tx:
                made = acceptance_made_merge(tx, task)
            lab = target_label(task.get("merge_into"))  # what the acceptance merged into
            out["summary"] += (f"\n{lab} at {after.commit[:12]} fails {tid}'s tests: {to} opens a repair task"
                               + ("" if made is False else f" or takes the change back off {lab} as its "
                                                           "merge-failed item says")
                               + (f" ({tid}'s acceptance did not move {lab}: it held the delivery already)"
                                  if made is False else ""))
            if to != actor.name:  # a failure recorded by another reaches the acceptor without the observer
                out["wake"] = [to]
        elif after.outcome == "none":
            to = decider(task)
            out["summary"] += (f"\nno result counts for {tid}'s merge commit {after.commit[:12]} now: {to} tests "
                               f"{target_label(task.get('merge_into'))} as its merge-check item says")
            if to != actor.name:
                out["wake"] = [to]
    return out


def refuted(check) -> bool:
    """A source check that says, with a reason, that the job ran other code than the commit (it never counts)."""
    text = str(check or "").strip()
    return text.startswith("mismatch:") and bool(text[len("mismatch:"):].strip())


def conclusive(check) -> bool:
    """ok, or a mismatch with its reason; anything else (unverified, or the empty-reason mismatch an earlier build
    wrote for a cut-off file) may still be filled in by a later report of the same job."""
    return check == "ok" or refuted(check)


def source_check(att: dict, root=None, required: tuple[str, ...] = ("start", "end")) -> str | None:
    """What the start and end checks of a test job run in the task worktree say (design 2026-11-30 bugfix 010-012,
    4.4): ok, mismatch: <why>, or unverified when a file that is required (required: both for a test job, the start file
    for an experiment, E1) is missing or unreadable. None for other layouts."""
    res = att.get("resource") or {}
    if res.get("layout") in ("task-worktree", "checkout") and res.get("run_dir"):
        run_dir = Path(res["run_dir"])
    elif not res.get("layout") and root is not None:  # placed on no resource (this machine by default): the files
        run_dir = Path("research/artifacts") / att["id"]  # are the evidence, if the wrapper wrote them
        if not any((Path(root) / run_dir / f"source_check.{e}").exists() for e in ("start", "end")):
            return None
    else:
        return None
    if not run_dir.is_absolute():  # this machine's checkout layout: under the project
        if root is None:
            return None
        run_dir = Path(root) / run_dir
    said = []
    for end in ("start", "end"):  # each file on its own: a known mismatch decides even when the other is missing
        try:
            text = (run_dir / f"source_check.{end}").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            text = ""
        # only what the check writes is a conclusion; anything else (a cut-off file) says nothing yet
        said.append(text if conclusive(text) else None)
    bad = [s for s in said if s is not None and s != "ok"]
    if bad:  # a mismatch counts wherever it was written, also in the end file an older wrapper left for an experiment
        return bad[0][:200]
    wanted = [s for e, s in zip(("start", "end"), said) if e in required]  # an experiment is checked at its start
    return "ok" if None not in wanted else "unverified"


def _manifest_note(store: Store, tid: str, commit: str) -> str:
    """A warning about the task's manifest at this commit (manifest.unapplied), or a parse error, for the one who
    tests it before the review; empty when there is nothing to say."""
    with store.read() as tx:
        exp = task_design(tx, tid)
    if not exp or not exp.get("manifest_path"):
        return ""
    text = gitops.show(store.project, commit, exp["manifest_path"])
    if text is None:
        return f"\nWARNING: {exp['manifest_path']} is not in {commit[:12]}"
    try:
        why = manifest.unapplied(manifest.parse(text, exp["manifest_path"]))
    except RLError as exc:
        return f"\nWARNING: {exc.message}"
    return f"\nWARNING: {why}" if why else ""


def _instant(t: dict) -> float:
    """A test result's time as an instant (results come with any UTC offset)."""
    try:
        return parse_time(t.get("at")).timestamp()
    except (RLError, TypeError, ValueError):
        return 0.0


def _latest(runs: list[dict]) -> dict | None:
    """The result that stands among runs (in the order they ended): the latest, unless a failure ended as late."""
    if not runs:
        return None
    last = runs[-1]
    late = [t for t in runs if t["outcome"] != "pass" and _instant(t) >= _instant(last)]
    return late[-1] if late else last


def _clip(text, n: int, where: str = "") -> str:
    """text cut to n characters with a mark that says so (and where the whole is): never a silent cut."""
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n].rstrip() + f"… (+{len(text) - n} characters{'; ' + where if where else ''})"


def _when(t: dict) -> str:
    return (t.get("at") or "")[11:16] or "?"


@dataclass
class TestState:
    """How a commit stands with a task's tests (llm-opt bugfix design 1.2): outcome pass | fail | none | unknown, the
    record chosen, the commit it is of, and whether it was inferred from another commit with the same tree."""
    outcome: str
    record: dict | None = None
    commit: str | None = None
    inferred: bool = False
    key: str | None = None  # what changes when another result decides (a merge check's to-do is news then)

    def text(self) -> str:
        r = self.record
        if self.outcome == "unknown":
            return "unknown from these records"
        if not r:
            return "not recorded"
        what = "passed" if r["outcome"] == "pass" else "FAILED"
        if self.inferred:
            return f"same tree as {self.commit[:12]}, which {what} at {_when(r)} by {r.get('by') or '?'}"
        return f"tested {r['outcome']} at {_when(r)} by {r.get('by') or '?'} ({(self.commit or '')[:12]})"

    def settled_text(self) -> str:
        r = self.record or {}
        return (f"passed at {_when(r)} by {r.get('by') or '?'}" + (f" (same tree as {self.commit[:12]})"
                                                                     if self.inferred else
                                                                     f" at {(self.commit or '')[:12]}"))


LOG_TAIL = 240  # characters of a test job's log (and of a test's output) a reviewer's pack shows


def absolute_log(log: str | None) -> tuple[str, bool] | None:
    """(the path, whether the file system resolved it) of a log location, resolved once, the way the file system reads it, from the caller's working directory: a relative name
    is that directory's file, not the project's, and a directory that is a link is followed before a `..` after it (an
    absolute path with the links resolved). Resolution is strict: a path the file system cannot resolve (a directory that
    is not there before a `..`, a file that is not there) is kept as the caller wrote it, made absolute from the working
    directory and not normalized (`002/missing/../job.log` is not `002/job.log`), and the answer says it did not resolve:
    the caller does not open it (it is recorded unreadable). None for no log, a blank one too. The record's path and the
    sampling use this one string."""
    if not log or not log.strip():
        return None
    import os
    path = os.path.expanduser(log.strip())
    try:
        return os.path.realpath(path, strict=True), True
    except (OSError, ValueError):
        return os.path.join(os.getcwd(), path), False


def log_tail(project, path: str) -> str | None:
    """The end of a log as one line: the last lines of a file this machine can read, "" for an empty one, None when it
    cannot be read. A relative path is the project's (older records)."""
    try:
        file = Path(path)
        file = file if file.is_absolute() else project.root / file
        with open(file, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 4096))
            text = f.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    tail = " | ".join([x.strip() for x in text.strip().splitlines() if x.strip()][-6:])
    return tail[-LOG_TAIL:]


def log_seen(path: str) -> dict:
    """What a test record keeps of a log when its result is recorded: log_state read (with log_tail, its end), empty or
    unreadable. A record without log_state is an older one: its log is read when it is shown, and said to be."""
    tail = log_tail(None, path)
    return ({"log_state": "unreadable"} if tail is None else {"log_state": "empty"} if not tail else
            {"log_state": "read", "log_tail": tail})


def classify_tests(task: dict, commit: str | None, design: str | None = None, command: str | None = None,
                   ) -> tuple[list[dict], list[dict], list[dict]]:
    """The task's test records at a commit, by what they were run for, each list in the order recorded: (those of the design
    asked for and, when the round names the test command it counts, that command; those of another design or another
    command; those with no design recorded: older records). One reading for the review request and the reviewer's pack
    (design 2026-12-07, 5): the pack shows the first in full and the others as background that says what they are. The
    command matters for a task whose design has no key (a preparation task: its done check can change at one commit);
    a round that recorded none (an older pass) counts every command."""
    here = [t for t in task.get("tests") or [] if commit and t.get("commit") == commit]
    want = design or None
    same = [t for t in here if "design" in t and (t["design"] or None) == want
            and (command is None or t.get("command") == command)]
    return same, [t for t in here if "design" in t and t not in same], [t for t in here if "design" not in t]


def command_text(command, n: int, where: str = "") -> str:
    """A command as it is to be read and copied: never with its white space collapsed (a first line that is a comment
    would swallow the rest). One that spans lines is shown as a JSON string (quoted, newlines as \\n); a long one is cut
    with a mark that says so and where the whole is."""
    import json
    text = str(command)
    shown = json.dumps(text, ensure_ascii=False) if "\n" in text or "\r" in text else text
    return shown if len(shown) <= n else shown[:n] + f"… (+{len(shown) - n} characters{'; ' + where if where else ''})"


def _who_when(t: dict) -> str:
    """Who recorded a test and when, for a reviewer's line (_when, above, is the time for a test state's text)."""
    return f"{t.get('by') or '?'}, {(t.get('at') or '')[:16]}"


def _outline(t: dict, marker: str = "") -> str:
    """A test record in a line. The marker (what class of record it is) leads, outside anything that is cut."""
    return (f"  {marker}{t['outcome']}{_source_label_of(t)}: " + command_text(t.get("command"), 100, "rl show T-x")
            + f" · {_who_when(t)}")


def _tail_of(text: str, n: int) -> str:
    return text if len(text) <= n else "…" + text[-n:]


def test_record_lines(project, task: dict, commit: str | None, design: str | None = None, whole: int = 2,
                      command: str | None = None, classified: tuple | None = None) -> tuple[list[str], list[str]]:
    """The test records at a commit for a reviewer (design 2026-12-07, 5.1): the latest `whole` records of the design under
    review in full (result, command, who and when, the output tail, and for a test job the end of its log as it was
    when the result was recorded, or what became of it); then, as background, the older ones of this design, those of
    another design and those with no design recorded, a line each and each marked as what it is. (the full lines, the
    background lines)."""
    same, other, unknown = classified or classify_tests(task, commit, design, command)
    order = {id(t): n for n, t in enumerate(task.get("tests") or [])}  # the order they were recorded in
    newest = lambda records: sorted(records, key=lambda t: -order.get(id(t), 0))  # noqa: E731
    full: list[str] = []
    for t in newest(same)[:whole]:
        full.append(f"test {t['outcome']}{_source_label_of(t)}: {command_text(t.get('command'), 160, 'rl show T-x')} · "
                    f"{_who_when(t)}")
        detail = str(t.get("detail") or "")
        # a test job has the attempt it was recorded with (older job records too); any other record's detail is the output
        # a local test printed, shown as it is: a line of it that looks like a job's detail is still only output
        job = re.match(r"job (\S+), log (.*)$", detail) if t.get("attempt") else None
        if not job:
            full.append(f"  output: {_tail_of(detail, LOG_TAIL)}" if detail else "  (no output was recorded)")
            continue
        where = job[2].strip()
        if where in ("", "not given"):
            full.append(f"  test job {job[1]}: no log was given")
            continue
        state = t.get("log_state") or ("read" if t.get("log_tail") else None)
        head = f"  test job {job[1]}, log {where}"
        if state == "read":
            full.append(f"{head}, as it ended when recorded: …{t.get('log_tail') or ''}")
        elif state == "empty":
            full.append(f"{head}: the log was empty when the result was recorded")
        elif state == "unreadable":
            full.append(f"{head}: not readable when the result was recorded (look at it where it is, or ask the author "
                        "with rl discuss)")
        else:  # an older record kept nothing of it: the file as it is now, and said to be
            tail = log_tail(project, where)
            full.append(f"{head} (not kept when the result was recorded; read now): …{tail}" if tail else
                        f"{head} (not kept when the result was recorded; empty or not readable now: look at it where "
                        "it is, or ask the author with rl discuss)")
    background = [_outline(t) for t in newest(same)[whole:]]
    background += [_outline(t, f"[another design, {t.get('design') or 'none'}] " if (t.get("design") or None) != (design or None)
                            else "[another command: not the one this review counts] ") for t in newest(other)]
    background += [_outline(t, "[no design recorded: an older record] ") for t in newest(unknown)]
    return full, background


def _source_label_of(t: dict) -> str:
    check = t.get("source_check")
    if not check or check == "ok":
        return ""
    return " (source mismatch: not counted)" if refuted(check) else " (source unverified)"


def _matching(tx: Tx, task: dict, target: tuple[str | None, str | None] | None = None) -> list[dict]:
    command, design = target or test_target(tx, task)
    if not command:
        return []
    # a test job whose task worktree was not the commit it tested is recorded, and counts for no commit (4.4)
    return [t for t in task.get("tests") or [] if t.get("command") == command
            and (design is None or t.get("design") == design)
            and not refuted(t.get("source_check"))]


def test_state(tx: Tx, project, task: dict, commit: str | None,
               target: tuple[str | None, str | None] | None = None) -> TestState:
    """The one rule for which result counts (1.2): the latest result of the task's test command (an execute task's
    for its design revision) at the commit itself, a failure as late as the latest pass winning; only when the
    commit itself has none, the latest at a commit with the same tree, marked inferred (the tree says nothing of
    submodules, untracked files or parents, so a failure at the commit is never covered by a pass elsewhere).
    unknown when git cannot say (a snapshot of records only). target: the (command, design key) to judge, when it
    is not the task's own yet (a dispatch judges the design it is about to seal)."""
    mine = _matching(tx, task, target)
    if not commit or not mine:
        return TestState("none")
    exact = _latest(sorted([t for t in mine if t["commit"] == commit], key=_instant))
    if exact:
        return TestState(exact["outcome"], exact, commit, False, f"{commit}@{exact.get('at')}")
    others = [t for t in mine if t["commit"] != commit]
    if not others:
        return TestState("none")
    tree = gitops.tree_of(project, commit) if project is not None else None
    if tree is None:
        return TestState("unknown")
    trees: dict[str, str | None] = {}
    same = [t for t in others if trees.setdefault(t["commit"], gitops.tree_of(project, t["commit"])) == tree]
    chosen = _latest(sorted(same, key=_instant))
    if not chosen:
        return TestState("none")
    return TestState(chosen["outcome"], chosen, chosen["commit"], True, f"{chosen['commit']}@{chosen.get('at')}")


def merge_flag(task: dict) -> dict | None:
    """The untested flag an acceptance wrote on the merge commit the mainline moved to (about.kind merge)."""
    found = [f for f in task.get("flags") or [] if f.get("code") == "untested"
             and (f.get("about") or {}).get("kind") == "merge" and (f.get("about") or {}).get("commit")]
    return found[-1] if found else None


def merge_state(tx: Tx, project, task: dict) -> TestState | None:
    """Where the merge check of an accepted task stands (1.3), or None when its acceptance left none: pass (done),
    fail (merge-failed) or none (merge-check), unknown when git cannot say. What counts: the merge commit M by
    test_state (a failure at M itself before any pass at a commit with its tree), and results at commits that
    really were the mainline's tip later and hold M (another task's merge commit, or a result recorded while the
    mainline was at that very commit). A repair branch's commits become ancestors of the mainline without having
    been it, so their results do not count, before the repair is merged or after. The latest of these decides."""
    f = merge_flag(task)
    if task.get("state") != "accepted":
        return None
    if f:
        m = f["about"]["commit"]
    else:  # accepted on a pass inferred from the delivery's tree: owed nothing, unless M itself failed since or
        # a source check took back the credit of a result (010-012, 4.4) and nothing covers M now
        m = task.get("merge_commit") if task.get("merge_state") == "merged" else None
        withdrawn = any(refuted(t.get("source_check")) for t in task.get("tests") or [])
        if not m or not (withdrawn or any(t["commit"] == m and t["outcome"] != "pass" for t in _matching(tx, task))):
            return None
    first = test_state(tx, project, task, m)
    found = [(first.record, first)] if first.record else []
    merged = tx.memo("merged-tasks", lambda: [(t["id"], t["merge_commit"], t.get("merge_into")) for t in tx.all("Task")
                                               if t.get("merge_commit") and t.get("merge_state") == "merged"])
    tips = {commit for tid, commit, into in merged if tid != task["id"] and into == task.get("merge_into")}  # same target
    unsure = first.outcome == "unknown"
    for t in _matching(tx, task):
        at_tip = (t["commit"] == t.get("target_tip") and t.get("into") == task.get("merge_into")) \
            or (t["commit"] == t.get("mainline") and not task.get("merge_into"))  # (older: only the mainline's tip)
        if t["commit"] == m or not (t["commit"] in tips or at_tip):  # a tip counts for the destination it was the tip of
            continue
        holds = gitops.contains(project, m, t["commit"]) if project is not None else None
        if holds is None:
            unsure = True
        elif holds:
            found.append((t, TestState(t["outcome"], t, t["commit"], False, f"{t['commit']}@{t.get('at')}")))
    if not found:
        return TestState("unknown" if unsure else "none", commit=m, key=f"{m}:none")
    order = sorted(found, key=lambda rs: _instant(rs[0]))
    last = order[-1]
    late = [rs for rs in order if rs[0]["outcome"] != "pass" and _instant(rs[0]) >= _instant(last[0])]
    record, state = late[-1] if late else last
    return state


def review_flags(store: Store, tx: Tx, tid: str, commit: str, fl: Flags) -> None:
    """unreviewed or open-findings when no review covers the commit (5.2), noting whether the protected scope
    changed since the last passed review (what the fast lane used to judge)."""
    for code, text in reviews.review_flags(tx, tid, commit, False, store.project):
        fl.add(code, text)


def answerer(tx: Tx, task: dict) -> str:
    """Who answers a task's blocker and receives its delivery: the one who made it, so the scientist of its
    hypothesis; the coordinator for a prep task of its own (in older records, the scientist such a public preparation
    task was handed to)."""
    if task["kind"] == "prep" and task["creator"] == "coordinator" and task.get("scientist_session"):
        return task["scientist_session"]
    return task["creator"]


def decider(task: dict) -> str:
    """Who accepts a task, finishes an interrupted acceptance and tests a merge commit nobody tested (llm-opt bugfix
    design 1.3): the coordinator for a public preparation task, else the one who receives its delivery."""
    return "coordinator" if _public(task) else answerer(None, task)


def _dirty_warning(store: Store, tid: str) -> list[str]:
    return [f"{tid}'s worktree has uncommitted changes: what is delivered is its committed head; commit the rest and "
            "deliver again if it belongs to the delivery"] if gitops.dirty(store.project, tid) else []


def _branch_warning(store: Store, tid: str) -> list[str]:
    """What is delivered is the worktree's HEAD: when the worktree is on another branch than the task's, say so."""
    try:
        with store.read() as tx:
            task = tx.require(tid, "Task")
        want = task.get("branch") or gitops.branch_name(store.project, tid)
        now = gitops.checked_out_branch(store.project, tid)
    except RLError:
        return []
    if now == want:
        return []
    return [f"{tid}'s worktree is on {now or 'a detached HEAD'}, not on its branch {want}: what is delivered is its head, "
            f"not the branch's"]


def _add_after(out: dict, after: dict) -> None:
    for key in ("wake", "close", "next"):
        if after.get(key):
            out[key] = list(out.get(key) or []) + after[key]
    if after.get("notes"):
        out["summary"] += "\n" + "\n".join(after["notes"])


def _inherited_lines(store: Store, commit: str, routes: list[tuple[str, str]], base: str | None = None) -> list[str]:
    """What a commit that goes into the mainline carries of the branches of routes that no longer take it (they ended or
    were delivered): the commits the mainline lacks, which publishing it publishes too. base: the mainline before the
    acceptance that did publish it. A note only: best effort."""
    out = []
    for branch, state in routes:
        try:
            carried = gitops.shared_commits(store.project, commit, branch, base)
        except RLError:
            break
        if carried and base:
            out.append(f"the acceptance carried {carried} commit(s) of the route's branch {branch} (the route is {state}) "
                       f"into the mainline with {commit[:12]}: take them back if they were not meant to go")
        elif carried:
            out.append(f"{commit[:12]} carries {carried} commit(s) of the route's branch {branch} (the route is {state}) "
                       "that the mainline does not have: accepting it publishes them to the mainline with it; "
                       "deliver a narrower commit if they are not meant to go")
    return out


def _inherited_after(store: Store, tid: str, delivered: str, accepted: str, target: str | None) -> str:
    """After an acceptance into the mainline: what the delivery carried of the branch of a route that ended or was
    delivered since the delivery's own note was written (the destination is asked when the acceptance happens)."""
    if target:
        return ""
    parents = gitops.parents_of(store.project, accepted)
    if not parents or len(parents) != 2 or parents[0] != delivered:  # the mainline held it already, or no merge was made
        return ""
    with store.read() as tx:
        routes = _routes_above(tx, tx.require(tid, "Task"))
    return "".join(f"; {x}" for x in _inherited_lines(store, delivered, routes, parents[1]))


def _routes_above(tx: Tx, task: dict) -> list[tuple[str, str]]:
    """(branch, state) of the tasks above this one (part_of) that have a branch: the routes its own branch may have been
    started from."""
    out, seen, cur = [], {task["id"]}, task
    while True:
        above = [e["id"] for e in tx.out(cur["id"], "part_of") if e["id"] not in seen]
        if not above:
            return out
        cur = tx.require(above[0], "Task")
        seen.add(cur["id"])
        if cur.get("branch"):
            out.append((cur["branch"], cur["state"]))


def _lacking(store: Store, d: dict) -> list[str] | None:
    """The merge targets of d's accepted prerequisites whose merge commit d's branch does not hold yet: what is to be merged
    into its branch before it goes on (what its prerequisites were accepted into, which is not always where d will
    merge). None when git cannot say."""
    with store.read() as tx:
        prereqs = [p for p in (tx.require(e["id"]) for e in tx.out(d["id"], "depends_on"))
                   if p["state"] == "accepted" and p.get("merge_commit")]
    try:
        have = gitops.head(store.project, d["id"])
    except RLError:
        return None
    held = [gitops.contains(store.project, p["merge_commit"], have) for p in prereqs]
    if any(h is None for h in held):
        return None
    return sorted({target_label(p.get("merge_into")) for p, h in zip(prereqs, held) if not h})


def _after_accept(store: Store, tid: str) -> dict:
    """What an accepted task hands on (3.2, 3.3): the tasks that waited on it and now wait on nothing (a released or
    dispatched one gets its branch from where it will merge, which has its prerequisites now when they went there too,
    and goes to its session; one not handed on yet is its creator's to claim or dispatch; one worked on already is told
    to merge what the prerequisite was accepted into),
    the sessions whose work ended, and the next steps the coordinator would otherwise miss (4)."""
    wake, nxt, notes = [], [], []
    with store.read() as tx:
        task = tx.require(tid, "Task")
        dependents = [tx.require(e["id"]) for e in tx.inc(tid, "depends_on")]
        wake.extend(dispatch_wait_holders(tx, tid, dependents))
    for d in dependents:
        with store.read() as tx:
            if waits_on(tx, d["id"]) or d["state"] not in ("open", "active", "blocked"):
                continue
        waiting = d["state"] == "open" and not d.get("worktree")
        if waiting and (d.get("released_at") and not d.get("holder") or d.get("holder")):
            # released and not yet claimed (its claimant takes it), or dispatched while it waited (its researcher's
            # now): either way the branch is made from where it will merge, which has its prerequisites now
            held = bool(d.get("holder"))
            who = d["holder"] if held else claimant(d)
            fallback = (d["creator"], "dispatches it again") if held else (who, "claims it")
            starts = None
            try:
                with store.write() as tx:
                    fresh = tx.require(d["id"], "Task")
                    moved = (fresh["state"] == "open" and not waits_on(tx, d["id"])
                             and (not fresh.get("holder") if not held else bool(fresh.get("holder"))
                                  and not fresh.get("worktree")))
                    if moved:
                        who = fresh["holder"] if held else claimant(fresh)
                        tx.update(d["id"], _claim_changes(tx, store, fresh, who))
                        tx.event("task.claimed", d["id"], f"{who}, its prerequisites accepted")
                        starts = merge_target(tx, tx.require(d["id"]))
                if moved:
                    wake.append(who)
                    notes.append(f"{d['id']} goes to {who}")
                    lacking = _lacking(store, d)  # its branch starts where it will merge: not always where {tid} went
                    if lacking is None and starts != task.get("merge_into"):
                        lacking = [target_label(task.get("merge_into"))]
                    if lacking:
                        nxt.append(f"{d['id']}'s branch starts from {target_label(starts)}, which does not have {tid}'s "
                                   f"code ({tid} went into {target_label(task.get('merge_into'))}): merge "
                                   f"{' and '.join(lacking)} into {gitops.branch_name(store.project, d['id'])}")
                    nxt += _submodules(store, {}, d["id"]).get("next") or []
            except RLError as exc:  # the one named is told: its to-do now (inbox.task_results)
                notes.append(f"{d['id']} not handed on ({exc.message[:200]}): {fallback[0]} {fallback[1]}")
                wake.append(fallback[0])
        elif d["state"] == "open" and not d.get("holder"):
            wake.append(d["creator"])
            notes.append(f"{d['id']} waits on nothing now: {d['creator']} claims or dispatches it")
        elif d.get("holder"):
            lacking = _lacking(store, d)
            if lacking is None:
                lacking = [target_label(task.get("merge_into"))]
            if lacking:  # (what its branch holds of its prerequisites is asked of git: it may hold some already)
                nxt.append(f"{d['id']} ({d['holder']}) was started before {tid} was accepted: merge "
                           f"{' and '.join(lacking)} into {gitops.branch_name(store.project, d['id'])}")
            wake.append(d["holder"])
    if task["kind"] == "hypothesis":
        wake.append("coordinator")
        with store.read() as tx:
            from .tree import schedule_rows
            rows = schedule_rows(tx, store.project)
            ready = [r for r in rows if r.ready]
            if ready:  # what the coordinator may schedule next (a table, no to-do item: design 2026-12-07, 3.2)
                # the rows as the coordinator's pack gives them: their premises and the route decisions on them too
                nxt += [("can start now (yours to schedule): " if i == 0 else "  ") + r.line()
                        for i, r in enumerate(ready[:8])]
                nxt.append("  to schedule one: rl task create --kind hypothesis --targets H-x --priority N --reason "
                           "\"<why now>\", then rl task release T-y")
                if len(ready) > 8:
                    nxt.append(f"  +{len(ready) - 8} more: rl pack")
            if len(rows) > len(ready):
                nxt.append(f"{len(rows) - len(ready)} other route(s) wait or need a decision: rl pack")
            for ph in [e["id"] for e in tx.out(tid, "in_phase")]:
                if phase_ended(tx, ph):
                    nxt.append(f"{ph}'s hypothesis tasks have all ended: write its conclusion (rl decide --kind "
                               f"phase --targets {ph} --rationale ..)")
            for h in [e["id"] for e in tx.out(tid, "targets")]:
                for p in tx.out(h, "derived_from"):
                    parent = tx.get(p["id"], "Hypothesis")
                    if parent and parent.get("composite"):
                        nxt.append(f"{parent['id']} is composite: once its children are settled, conclude it")
    with store.read() as tx:  # the attempts whose cleanup was not recorded, with the command; a route's kept files
        nxt += cleanups.owed_lines(store.project, tx, cleanups.attempts_of(tx, [tid]), accept=True)
        if task["kind"] == "hypothesis":
            nxt += cleanups.release_lines(tx, cleanups.attempts_of(tx, cleanups.family(tx, tid)))
    nxt += worktree_hint(store, tid)
    return {"wake": list(dict.fromkeys(wake)), "close": [tid], "next": nxt, "notes": notes}


# -- the worktree after acceptance (009 design 2.3: guided, never removed by rl) ------------------------------


def cleanup_waits(tx: Tx, project, task: dict) -> list[str]:
    """What the records still have to do in an accepted task's worktree: its merge check, tasks under it not ended
    or with a merge check open, jobs not ended, ended jobs whose results are not imported (a test job whose result
    rl task test --record took counts as handled). Empty when the records know of nothing."""
    waits = []
    state = merge_state(tx, project, task)
    if state and state.outcome in ("none", "unknown"):
        waits.append(f"the merge check of {state.commit[:12]}")
    elif state and state.outcome == "fail":
        waits.append(f"the failed merge check at {state.commit[:12]}")
    for e in tx.inc(task["id"], "part_of"):
        kid = tx.require(e["id"])
        if kid["state"] not in TASK_DONE:
            waits.append(f"{kid['id']} ({kid['state']})")
        else:
            ks = merge_state(tx, project, kid)
            if ks and ks.outcome != "pass":
                waits.append(f"the merge check of {kid['id']}")
    from .runs import settled
    recorded = {t.get("attempt") for t in task.get("tests") or [] if t.get("attempt")}
    for r in tx.all("Run", task_id=task["id"]):
        for a in tx.all("Attempt", run_id=r["id"]):
            if a["execution_state"] != "ended":
                waits.append(f"job {a['id']} ({a['execution_state']})")
            elif not settled(a, recorded, r):
                waits.append(f"the results of {a['id']} (rl run import-result, or rl run handled)")
    return waits


def ended_target(tx: Tx, task: dict) -> str | None:
    """The merge target an ended task's branch is judged against: what its acceptance recorded; for a cancelled task, where
    its code would go now (the branch of the route above it that still takes work, else the mainline)."""
    return task.get("merge_into") if task["state"] == "accepted" else merge_target(tx, task)


def branch_lines(tx: Tx, project, task: dict, f: branches.Facts | None) -> list[str]:
    """The lines about an ended task's own branch (branches.deletion_lines): none while git has not said (f is None)."""
    if f is None:
        return []
    runs = branches.runs_on(tx, task["id"], f.all_ahead) if f.all_ahead else []
    branch = task.get("branch") or gitops.branch_name(project, task["id"])
    try:
        own = gitops.worktree_path(project, task["id"])
    except RLError:
        own = None
    return branches.deletion_lines(branch, target_label(f.target), f, runs, own)


def _owned(tx: Tx, project, tasks: list[dict] | None = None) -> dict[str, str]:
    """The task worktrees of the records: path -> task id."""
    out = {}
    for t in tasks if tasks is not None else tx.all("Task"):
        if t.get("worktree"):
            try:
                out[str(gitops.worktree_path(project, t["id"]))] = t["id"]
            except RLError:
                pass
    return out


def _holder_note(task: dict) -> str | None:
    """Whose session has to stop before the worktree goes: a cancelled task's holder, or the scientist of a route the
    coordinator accepted (its session directory is this worktree)."""
    if task.get("holder") and (task["state"] == "cancelled" or task["kind"] == "hypothesis"):
        return task["holder"]
    return None


def removal_text(tid: str, path, lines: list[str], session: str | None = None, nested: list[str] = (),
                 unsaved: str | None = None) -> str:
    """How an ended task's worktree is removed, when the records know of nothing left to do there, and what comes after:
    the commands that delete its branch (branches.deletion_lines)."""
    wait = f"; {session}'s session has to stop first: its directory is this worktree" if session else ""
    inside = (" Others are inside it: clear them first, because removing this one deletes them with what is in them "
              "(an ignored directory goes with its contents): " + "; ".join(nested) + ".") if nested else ""
    detached = (f" Its worktree is detached at {unsaved[:12]}, a commit no branch has: save it first (git -C {path} branch "
                "<name>), or removing the worktree loses it.") if unsaved else ""
    after = (" " + " ".join(lines)) if lines else ""
    return (f"{tid}'s worktree {path}: the records know of no merge check, job or result handling left there.{inside}"
            f"{detached} The one who decides whether to remove it: git worktree remove {path} (no --force; it removes "
            f"ignored files such as .venv too; first make sure no session or background process still works "
            f"there{wait}).{after} If git refuses (submodules, changes, "
            "untracked files), look at the worktree and its submodules and keep what is needed")


def _kids_left(store: Store, kids: list[dict]) -> list[str]:
    """The worktrees and branches that ended tasks left, as lines (the ones that opened them clear them)."""
    out = []
    for kid in kids:
        if kid["state"] not in ("accepted", "cancelled"):
            continue
        try:
            kpath, kbranch = gitops.worktree_path(store.project, kid["id"]), kid.get("branch")
        except RLError:
            continue
        have = [x for x in (f"worktree {kpath}" if kpath.is_dir() else "",
                            f"branch {kbranch}" if kbranch and gitops.target_tip(store.project, kbranch) else "") if x]
        if have:
            out.append(f"{kid['id']} ({kid['state']}) left its {' and '.join(have)}: its scientist clears it, or you do")
    return out


def _leftover_warnings(store: Store, tid: str, children: bool = False) -> list[str]:
    """The worktrees and branches no task of the records owns (branches.extras), and with children the ones the route's
    ended tasks left: listed to the one about to deliver, with git's commands. A warning only: nothing is refused or
    recorded (design 2026-12-08, 3.3)."""
    try:
        with store.read() as tx:
            task = tx.require(tid, "Task")
            owned = _owned(tx, store.project)
            kids = [tx.require(e["id"]) for e in tx.inc(tid, "part_of")] if children else []
        with gitops.within(time.monotonic() + GUIDANCE_SECONDS):
            found = branches.extras(store.project, owned, task)
            where = branches.merge_where(store.project, task)
            return _kids_left(store, kids) + branches.extra_lines(store.project, found, where)
    except Exception:  # noqa: BLE001 -- guidance after the work is done never fails the command
        return []


def worktree_hint(store: Store, tid: str) -> list[str]:
    """The lines about an ended (accepted or cancelled) task's worktree and branch for the one who decides (009 design
    2.3; design 2026-12-08, 3.4): what the records still have to do there, or the command that removes it with what to look
    at first, then the commands that delete its branch, locally and on the remote; the registered results read from it.
    rl never removes anything: whether nobody works there and nothing in it is needed only the person can see. Guidance:
    asked within a time, and never an error."""
    try:
        with gitops.within(time.monotonic() + GUIDANCE_SECONDS):
            return _worktree_hint(store, tid)
    except Exception:  # noqa: BLE001 -- a command that has recorded its work does not fail on its advice
        return []


def _worktree_hint(store: Store, tid: str) -> list[str]:
    # what the check of its merge needs of git is asked outside the records' lock first (the deferred read), so the read
    # below starts none
    gitops.warm(store, scan=lambda tx: cleanup_waits(tx, store.project, tx.require(tid, "Task")))
    try:
        with store.read() as tx:
            task = tx.require(tid, "Task")
            if task["state"] not in ("accepted", "cancelled") or not task.get("worktree"):
                return []
            path = gitops.worktree_path(store.project, tid)
            here = path.is_dir()
            waits = cleanup_waits(tx, store.project, task) if here else []
            read_here, maybe = _results_in(tx, store.project, task, path) if here else ([], [])
            target = ended_target(tx, task)
            kids = [tx.require(e["id"]) for e in tx.inc(tid, "part_of")] if task["kind"] == "hypothesis" else []
    except RLError:
        return []
    branch = task.get("branch") or gitops.branch_name(store.project, tid)
    try:  # git, outside the records' lock; what it cannot say is left out
        f = branches.facts(store.project, branch, target)
    except RLError:
        f = None
    inside, unsaved, checked = [], None, True
    if here:
        try:  # what removing the worktree would take along or lose: no removal command is given without these answers
            inside = branches.nested(store.project, path)  # (by path, from the whole inventory)
            unsaved = branches.unsaved_in(store.project, tid)  # detached: its commit may be kept by nothing
        except RLError:
            checked = False
    with store.read() as tx:
        lines = branch_lines(tx, store.project, task, f)
    out = []
    if here and waits:
        out.append(f"keep {tid}'s worktree {path} for now (the acceptor decides): still to do there: " + "; ".join(waits))
    elif here and not checked:
        out.append(f"{tid}'s worktree {path}: git did not say, in the time a hint has, whether other worktrees are inside "
                   "it or its HEAD is a commit no branch has, so no removal command is given now: ask again (rl doctor)")
    elif here:
        where = branches.merge_where(store.project, task)
        out.append(removal_text(tid, path, lines, _holder_note(task),
                                branches.extra_lines(store.project, inside, where, limit=None), unsaved))
    elif lines:
        out.append(f"{tid}'s worktree is gone; its branch: " + " ".join(lines))
    out += _kids_left(store, kids)  # what the scientist left of its own tasks: it does not stop the route's worktree going
    if read_here:
        out.append(f"registered results read from {tid}'s worktree (keep a copy elsewhere or confirm they are not "
                   f"needed; all {len(read_here)}): " + "; ".join(read_here))
    if maybe:
        out.append(f"results whose file may have been read from it at import (the record kept no checkout; all "
                   f"{len(maybe)}): " + "; ".join(maybe))
    return out


def _results_in(tx: Tx, project, task: dict, path, runs: dict | None = None, attempts: dict | None = None,
                results: list | None = None) -> tuple[list[str], list[str]]:
    """The registered result files read from a task's worktree (path and digest), and those recorded as read from
    'the caller's checkout' whose relative path is in it (maybe read from there: the record does not say which).
    runs, attempts (by id) and results are what a computation over many tasks has read once already: a rule that
    asked for them per task would scan three labels for each (design 2026-12-01, A5)."""
    try:
        inner = gitops.checkout_in(project, task["id"])
    except RLError:
        inner = path
    runs = runs if runs is not None else {r["id"]: r for r in tx.all("Run")}
    attempts = attempts if attempts is not None else {a["id"]: a for a in tx.all("Attempt")}
    here, maybe = [], []
    for res in results if results is not None else tx.all("Result"):
        run = runs.get((attempts.get(res["attempt_id"]) or {}).get("run_id")) or {}
        for v in res.get("verification") or []:
            where, rel = v.get("read_at"), v.get("path")
            if not rel:
                continue
            digest = (v.get("local_digest") or "")[:24]
            mine = (where == "task" and run.get("task_id") == task["id"]) or \
                (where == "absolute" and str(rel).startswith(str(path).rstrip("/") + "/"))
            if mine:
                here.append(f"{rel} {digest} ({res['id']})")
            elif where == "checkout" and (inner / rel).is_file():
                maybe.append(f"{rel} {digest} ({res['id']})")
            # copies that differed at import (ambiguous): the task's copy is one of them
            for c in v.get("copies") or [] if not where else []:
                if (c.get("at") == "task" and run.get("task_id") == task["id"]) or \
                        (c.get("at") == "checkout" and (inner / rel).is_file()):
                    (here if c.get("at") == "task" else maybe).append(
                        f"{rel} {(c.get('local_digest') or '')[:24]} ({res['id']}; copies differed at import)")
    return here, maybe


# -- dispatch -------------------------------------------------------------------------------------------------


def _dispatchable(task: dict) -> None:
    tid = task["id"]
    if task["kind"] not in ("execute", "prep"):
        raise RLError("INVALID", f"{task['kind']} tasks are not dispatched")
    if task["state"] not in ("open", "active", "blocked") or (task["state"] == "open" and task.get("holder")
                                                              and task.get("worktree")):
        raise RLError("CONFLICT", f"{tid} is {task['state']}: a task is dispatched while it is worked on")
    if not task.get("worktree") and task["kind"] == "execute":
        raise RLError("INVALID", f"{tid} has no worktree, so no committed design to seal: rl task claim {tid}, "
                                 "commit the design, then dispatch")


def dispatch(store: Store, actor: Actor, tid: str, note: str | None = None) -> dict:
    """Hand a task to its researcher (3.2): an execute task's design commit (its committed head) is sealed now
    (4.6), with a manifest that parses. Usually its tests pass and a review covers the commit; when not, it is
    dispatched all the same and flagged (untested, unreviewed, open-findings). A task whose prerequisites are not
    accepted yet is handed on without opening its researcher's session (ownership design 3.5): the researcher is
    written on it now, and rl task accept of the last prerequisite makes its branch from where it will merge (the
    route's branch, or the mainline), and tells the researcher what to merge in when that lacks a prerequisite. A session opens for work that can start."""
    fl = _check(actor, "scientist", what="dispatching a task")
    _note(note, fl)
    with store.read() as tx:
        task = tx.require(tid, "Task")
    _dispatchable(task)
    warnings = []
    commit = None
    # a branch made before a prerequisite was accepted is handed on as it is: the researcher's card says to merge
    # the mainline while the branch lacks it (inbox.Rules.behind)
    if task["kind"] == "execute":
        if gitops.dirty(store.project, tid):
            warnings.append(f"{tid}'s worktree has uncommitted changes: what is dispatched is its committed head")
        commit = gitops.head(store.project, tid)
    researcher = session_name("researcher", tid)
    seen = task["revision"]
    sealed_exp = None
    with store.write() as tx:
        task = tx.require(tid, "Task")
        if task["revision"] != seen:  # changed since it was read (cancelled, claimed, blocked): read it again
            raise RLError("STALE_REVISION", f"{tid} changed while it was dispatched (now {task['state']}): rl show "
                                            f"{tid}, then dispatch again if it still should be")
        _dispatchable(task)
        waiting = waits_on(tx, tid)
        if waiting and not task.get("worktree"):  # its branch is made when its prerequisites are in the mainline
            changes = {**_hold(tx, task, researcher), "dispatch_note": note, "revision": task["revision"] + 1}
        else:
            if not task.get("worktree"):  # a prep task handed on before anyone claimed it: its worktree now
                tx.update(tid, _claim_changes(tx, store, task, researcher))
                task = tx.require(tid, "Task")
            changes = {"state": "active", **_hold(tx, task, researcher), "dispatch_note": note,
                       "revision": task["revision"] + 1}
        if task["kind"] == "execute":
            exp = task_experiment(tx, tid)
            missing = [k for k in ("manifest_path", "semantic_tests") if not exp.get(k)]
            if missing:
                raise RLError("INVALID", f"{exp['id']} needs {', '.join(missing)} before its design is sealed "
                                         "(rl experiment set ..)")
            text = gitops.show(store.project, commit, exp["manifest_path"])
            if text is None:
                raise RLError("INVALID", f"{exp['manifest_path']} is not in {commit[:12]}: the design sealed now "
                                         "needs its manifest")
            parsed = manifest.parse(text, exp["manifest_path"])
            digest = digest_json(parsed)
            if exp.get("design_commit") and exp.get("manifest_digest") != digest:
                raise RLError("INVALID", f"{exp['id']}@{exp['revision']} was sealed with another manifest: a changed "
                                         f"manifest is a new revision (rl experiment set {exp['id']} --reason ..)")
            sealing = (exp["semantic_tests"], design_key(exp))
            if test_state(tx, store.project, task, commit, sealing).outcome != "pass":
                fl.add("untested", f"no passing test of `{exp['semantic_tests']}` at {commit[:12]} is recorded",
                       about={"kind": "dispatch", "commit": commit, "command": sealing[0], "design": sealing[1]})
            review_flags(store, tx, tid, commit, fl)
            if not exp.get("design_commit"):
                tx.update(exp["id"], {"design_commit": commit, "sealed_at": now_utc(), "sealed_by": tid,
                                      "manifest": parsed, "manifest_digest": digest})
                tx.event("experiment.sealed", exp["id"], f"@{exp['revision']} at {commit[:12]} by dispatch of {tid}")
            exp = tx.require(exp["id"])
            sealed_exp = exp
            changes.update(design_commit=commit, sealed_design=sealed_copy(exp))
        tx.update(tid, {**changes, "dispatch_wait_on": None})
        fl.write(tx, tid)
        tx.event("task.dispatched", tid, note or "", limit=None)  # the note is the authorization: kept whole
    sealed = (f"; design {commit[:12]} sealed" if commit else "") + (_manifest_note(store, tid, commit) if commit
                                                                     else "")
    if task["kind"] == "execute" and not cleanups.declared_in(sealed_exp):
        warnings.append("its design has no cleanup (the manifest's cleanup: command, keep, release): the dispatch note says "
                        "what to do with the raw outputs the runs leave")
    if waiting:  # no session yet: rl task accept of the last prerequisite tells the researcher
        return _result(tid, f"{tid} goes to {researcher} when {', '.join(waiting)} is accepted: no session is "
                            f"opened before its work can start (to start it now: rl session open {researcher})"
                            f"{sealed}", fl, warnings=warnings)
    return _submodules(store, _result(tid, f"{tid} dispatched to {researcher}{sealed}", fl, warnings=warnings,
                                      wake=[researcher]), tid)


# -- blockers -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DispatchWait:
    target: str
    pending: bool
    text: str
    since: str
    instance: str


def dispatch_wait(tx: Tx, task: dict) -> DispatchWait | None:
    """The current wait, whose resolution is derived from its target, including on a restored snapshot."""
    wait = task.get("dispatch_wait_on")
    if task["state"] != "active" or not wait:
        return None

    def read():
        target = wait["target"]
        row = tx.get(target)
        own = tx.events("task.dispatch_wait", task["id"])
        at = own[-1]["created_at"] if own else task["updated_at"]
        instance = f"{wait['revision']}.{target}"
        note = wait["note"]
        if row is None:
            return DispatchWait(target, False, f"{target} is missing: check what can replace it · {note}", at, instance)
        state = row["state"]
        ask = row["_label"] == "Ask"
        pending = state in ("open", "forwarded") if ask else state not in TASK_DONE
        if pending:
            if ask:
                who = "the user" if state == "forwarded" or row["kind"] == "report" else "the coordinator"
                what = row["stuck"]
            else:
                who = (decider(row) if state in ("delivered", "merging") else
                       answerer(tx, row) if state == "blocked" else row.get("holder") or row["creator"])
                what = f"{row['title']}, {state}"
            return DispatchWait(target, True, f"waiting for {who} on {target} ({what}) · {note}", at, instance)
        kind = f"ask.{state}" if ask else f"task.{state}"
        ended = tx.events(kind, target)
        since = max(at, ended[-1]["created_at"] if ended else row["updated_at"])
        identity = ended[-1]["id"] if ended else row["updated_at"]
        action = ("read the answer and decide how to proceed" if state == "answered" else
                  "check the available outputs" if state == "accepted" else "check what can replace it")
        return DispatchWait(target, False, f"{target} {state}: {action} · {note}", since, f"{instance}.{identity}")

    return tx.memo(f"dispatch-wait:{task['id']}", read)


def dispatch_wait_holders(tx: Tx, target: str, candidates: list[dict] | None = None) -> list[str]:
    if candidates is None:
        candidates = tx.all("Task", state="active")
    return list(dict.fromkeys(t["holder"] for t in candidates if t.get("holder") and t["state"] == "active"
                              and (t.get("dispatch_wait_on") or {}).get("target") == target))


def set_dispatch_wait(store: Store, actor: Actor | None, tid: str, target: str | None, note: str | None) -> dict:
    """The holder pauses a task's dispatch work while retaining responsibility for it."""
    if target is not None and not (note or "").strip():
        raise RLError("INVALID", "--waits-on needs --note explaining what the task is waiting for")
    if target is None and note is not None:
        raise RLError("INVALID", "--clear-wait takes no --note")
    with store.write() as tx:
        task = tx.require(tid, "Task")
        if actor is None or actor.name != task.get("holder"):
            raise RLError("INVALID", f"{tid}'s holder is the one who records or clears its dispatch wait")
        if task["state"] not in ("active", "blocked"):
            raise RLError("CONFLICT", f"{tid} is {task['state']}: dispatch waits are for active or blocked tasks")
        if target is None:
            if not task.get("dispatch_wait_on"):
                return _result(tid, f"{tid} has no dispatch wait")
            tx.update(tid, {"dispatch_wait_on": None, "revision": task["revision"] + 1})
            tx.event("task.dispatch_wait_cleared", tid, "cleared by the holder")
            return _result(tid, f"{tid} dispatch wait cleared: rl inbox shows what is next")
        if target == tid:
            raise RLError("INVALID", f"{tid} cannot wait on itself")
        dep = tx.require(target, "Task", "Ask")
        if dep["_label"] == "Task":
            tx.link("depends_on", tid, target)
        rev = task["revision"] + 1
        tx.update(tid, {"state": "active", "revision": rev,
                        "dispatch_wait_on": {"target": target, "note": note, "revision": rev}})
        tx.event("task.dispatch_wait", tid, f"{target}: {note}")
    return _result(tid, f"{tid} dispatch wait recorded on {target}; still held by {actor.name}")


def block(store: Store, actor: Actor, tid: str, reason: str, note: str) -> dict:
    """Send a design, mandate or question blocker to the person who can answer it."""
    fl = _check(actor, "researcher", what="blocking a task")
    _note(note, fl)
    with store.write() as tx:
        task = tx.require(tid, "Task")
        if task["state"] != "active":
            raise RLError("CONFLICT", f"{tid} is {task['state']}: a task is blocked while it is worked on")
        tx.update(tid, {"state": "blocked", "block_reason": reason, "block_note": note, "answer_note": None,
                        "dispatch_wait_on": None,
                        "revision": task["revision"] + 1})
        fl.write(tx, tid)
        tx.event("task.blocked", tid, f"{reason}: {note}")
        to = answerer(tx, task)
    return _result(tid, f"{tid} blocked ({reason})", fl, wake=[to])


def answer(store: Store, actor: Actor, tid: str, text: str) -> dict:
    """A blocker is answered, usually by the one who made the task (its scientist; the coordinator for a prep task
    of its own); the task goes back to its researcher, who is told. A changed design is a new experiment revision
    written before this answer."""
    fl = _check(actor, "scientist", what="answering a blocker")
    with store.write() as tx:
        task = tx.require(tid, "Task")
        if task["state"] != "blocked":
            raise RLError("CONFLICT", f"{tid} is {task['state']}, not blocked")
        live = task_experiment(tx, tid) if task["kind"] == "execute" else None
        sealed = task.get("sealed_design") or {}
        if live and sealed and live["revision"] != sealed.get("revision"):
            # a changed design is handed over like the first one: its tests, its review, a dispatch
            tx.update(tid, {"state": "active", "answer_note": text, "revision": task["revision"] + 1,
                            "sealed_design": None, **_hold(tx, task, actor.name)})
            fl.write(tx, tid)
            tx.event("task.answered", tid, f"design changed to {live['id']}@{live['revision']}: {text[:250]}")
            return _result(tid, f"{tid} is back with you: {live['id']} is now at revision {live['revision']}, so "
                                f"commit the design, rl task test {tid}, get it reviewed and rl task dispatch {tid} "
                                f"again; runs already registered stay on revision {sealed.get('revision')}", fl)
        tx.update(tid, {"state": "active", "answer_note": text, "revision": task["revision"] + 1})
        fl.write(tx, tid)
        tx.event("task.answered", tid, text[:300])
    return _result(tid, f"{tid} back with {task.get('holder')}", fl, wake=[task.get("holder")])


def set_task(store: Store, actor: Actor, tid: str, envelope: str | None = None, estimate: str | None = None,
             requirement: str | None = None, done_check: str | None = None) -> dict:
    """rl task set: everything the command changes is changed in one transaction (design 12-01, H8), or none of it. The
    envelope (the coordinator's) and the estimate (the scientist's) are the card's; the requirement and the done check
    are a preparation task's, usually changed by its maker. A change of the envelope keeps its own event type
    (task.envelope): the rules read the line it moves."""
    if not any((envelope, estimate, requirement, done_check)):
        raise RLError("INVALID", "rl task set changes --envelope, --estimate, --requirement or --done-check: give one")
    fl = Flags(actor.name if actor else "?")
    if envelope or estimate:
        need(actor, "coordinator" if envelope else "scientist", what="changing a task card", flags=fl)
    if requirement or done_check:
        fl.items.extend(f for f in _check(actor, "scientist", "coordinator", what="changing a preparation task").items
                        if f not in fl.items)
    with store.write() as tx:
        task = tx.require(tid, "Task")
        if (requirement or done_check) and task["kind"] != "prep":
            raise RLError("INVALID", f"{tid} is a {task['kind']} task, not a preparation task")
        tx.update(tid, {k: v for k, v in (("envelope", envelope), ("estimate", estimate), ("requirement", requirement),
                                         ("done_check", done_check)) if v})
        fl.write(tx, tid)
        if envelope:
            tx.event("task.envelope", tid, envelope)
        if estimate:
            tx.event("task.estimate", tid, estimate)
        if requirement or done_check:
            tx.event("task.prep_changed", tid, f"requirement/done check changed by {actor.name if actor else '?'}")
    return _result(tid, f"{tid} changed", fl)


# -- delivery -------------------------------------------------------------------------------------------------


def deliver(store: Store, actor: Actor, tid: str, conclusion: str | None = None, limitations: str | None = None,
            outputs: list[str] = (), reusable: str | None = None, note: str | None = None) -> dict:
    """A task's delivery. A task delivered and not accepted yet can be delivered again: the new delivery replaces the
    old one in the fields of the Task, and every delivery stays whole in Task.deliveries (design 12-01, D1)."""
    with store.read() as tx:
        task = tx.require(tid, "Task")
    work = task["kind"] in ("execute", "prep")
    fl = _check(actor, "researcher" if work else "scientist", what=f"delivering a {task['kind']} task")
    _note(note, fl)
    here = gitops.checkout_in(store.project, tid)  # where a link in an output's path leads is read there
    plain = {o: gitops.output_path(o, here if here.is_dir() else None) for o in outputs}
    stray = [o for o, name in plain.items() if name is None]  # no file of the project by a name that opens it
    outputs = list(dict.fromkeys(name or o for o, name in plain.items()))  # as they are written plainly, once
    replaces = task["state"] in ("delivered", "merging")
    if not (task["state"] in ("active", "blocked") or replaces) or not task.get("worktree"):
        raise RLError("CONFLICT", f"{tid} is {task['state']}: a task is delivered while it is worked on, or again while "
                                  "its delivery is not accepted yet")
    if replaces and (finished := _acceptance_first(store, tid, task, fl)) is not None:
        return finished
    if stray:  # one reading of a path decides: what does not read as a file of the project is not checked by another
        raise RLError("INVALID", f"outputs that are no file of the project by a name that opens it: {', '.join(stray)} "
                                 "(an output is a project-relative path; a link in it has to lead inside the project: "
                                 "write the path of the file itself)")
    if work:
        return _deliver_work(store, actor, tid, conclusion, limitations, list(outputs), reusable, note, fl,
                             task["revision"], replaces)
    return _deliver_scientist(store, actor, tid, conclusion, note, fl, task["revision"], replaces, limitations,
                              outputs, reusable)


def _interrupted_on(store: Store, task: dict) -> bool:
    """Whether the merge commit of an acceptance that began and was interrupted after the move is on its target already:
    the one it recorded, or, when that route's branch is gone since, the mainline (a route whose branch is deleted went
    in with its work). The acceptance is finished as recorded: it keeps the destination it had."""
    earlier = task.get("merge_commit") if task.get("merge_state") == "merging" else None
    if not earlier or not gitops.exists(store.project, earlier):
        return False
    target = task.get("merge_into")
    if target and not gitops.target_tip(store.project, target):
        target = None
    tip = gitops.target_tip(store.project, target)
    return bool(tip and gitops.is_ancestor(store.project, earlier, tip))


def _acceptance_first(store: Store, tid: str, task: dict, fl: Flags) -> dict | None:
    """An acceptance that began (its merge commit recorded) and moved the mainline before it was interrupted is
    finished, as rl task accept would finish it, with what an acceptance hands on (the tasks that waited on it, the
    sessions whose work ended): what the mainline holds is accepted, and a delivery after that is new work. The answer
    says so, and that nothing was delivered. One that did not move the mainline leaves the new delivery to replace the
    delivery it was for (None)."""
    if not _interrupted_on(store, task):
        return None
    target = task.get("merge_into")
    said = _merge(store, tid, task["revision"], "cli", "finished when it was delivered again")
    out = _result(tid, f"{tid}: {said}. Your delivery was NOT made: the acceptance that was interrupted had moved "
                       f"{target_label(target)} already, so a delivery after it is new work, and new work needs a new "
                       "task", fl, not_delivered=True)
    with store.read() as tx:
        now = tx.require(tid, "Task")
    if now["state"] == "accepted":
        _add_after(out, _after_accept(store, tid))
    return out


def _still(task: dict, seen: int, replaces: bool = False) -> None:
    """The task as the delivery found it: a cancellation, takeover or return meanwhile is not overwritten."""
    states = ("active", "blocked") + (("delivered", "merging") if replaces else ())
    if task["revision"] != seen or task["state"] not in states:
        raise RLError("CONFLICT", f"{task['id']} changed while it was being delivered (now {task['state']}): "
                                  "nothing was delivered; look at it again")


def _deliveries(tx: Tx, task: dict, entry: dict) -> list[dict]:
    """Task.deliveries with this delivery added (D1). A task delivered before schema 9 has its one delivery in the
    fields of the Task and in its event: that becomes the first entry, with what is not known left empty."""
    have = [dict(d) for d in task.get("deliveries") or []]
    if not have and task.get("delivered_commit"):
        events = tx.events("task.delivered", task["id"])
        have.append({"n": 1, "commit": task["delivered_commit"], "at": task.get("delivered_at"),
                     "by": events[-1].get("actor") if events else None, "conclusion": task.get("conclusion"),
                     "limitations": task.get("limitations"), "state_note": task.get("state_note"),
                     "outputs": task.get("outputs") or None})
    return have + [{"n": len(have) + 1, **entry}]


def _deliver_work(store: Store, actor: Actor, tid: str, conclusion, limitations, outputs, reusable, note,
                  fl: Flags, seen: int, replaces: bool = False) -> dict:
    if not conclusion or not limitations:
        raise RLError("INVALID", "a task conclusion has one sentence (--conclusion, its direction only, citing "
                                 "evidence; no copied numbers) and its limits (--limitations)")
    warnings = _dirty_warning(store, tid) + _branch_warning(store, tid)
    head = gitops.head(store.project, tid)
    bad = gitops.missing_in_commit(store.project, head, outputs)  # in the commit that is delivered, not the worktree
    if bad:
        raise RLError("INVALID", f"outputs not in the delivered commit {head[:12]} "
                                 f"({gitops.branch_name(store.project, tid)}): {', '.join(bad)} (an output is "
                                 "recorded at the delivered commit: commit it, then deliver)")
    with store.read() as tx:
        task = tx.require(tid, "Task")
        if task["kind"] == "execute" and not tx.all("Evidence", task_id=tid):
            fl.add("no-evidence", f"{tid} was delivered without evidence (rl evidence add --task {tid})")
        command = test_command(tx, task)
        state = test_state(tx, store.project, task, head)
        warnings = warnings + cleanups.owed_lines(store.project, tx, cleanups.attempts_of(tx, [tid]))  # (a warning only)
    public = _public(task)
    # no test runs here (llm-opt bugfix design 1.3): the records say whether the delivered commit passed, tested in
    # the researcher's own worktree before delivering (rl task test)
    if command and state.outcome != "pass":
        how = (f"rl task test {tid} in its worktree" if tests_mode(store.project.config) == "local" else
               f"a test job, then rl task test {tid} --record pass --attempt <ATT>")
        if task["kind"] == "prep":
            fl.add("done-check", f"no passing done check is recorded at {head[:12]} ({how})",
                   about={"kind": "delivery", "commit": head})
        else:
            fl.add("untested", f"no passing test of `{command}` at {head[:12]} is recorded ({how})",
                   about={"kind": "delivery", "commit": head})
    with store.read() as tx:
        target = merge_target(tx, tx.require(tid, "Task"), exists=has_branch(store.project))
        routes = [] if target else _routes_above(tx, tx.require(tid, "Task"))
    tip = gitops.target_tip(store.project, target)
    nxt = []
    nxt += _inherited_lines(store, head, routes)
    if tip and gitops.contains(store.project, tip, head) is False:
        nxt.append(f"{head[:12]} does not hold {target_label(target)}: the acceptance merges it again and the merge commit "
                   f"is to be tested then (merge {target_label(target)} into {gitops.branch_name(store.project, tid)}, "
                   f"rl task test {tid} and deliver again to spare that)")
    with store.write() as tx:
        task = tx.require(tid, "Task")
        _still(task, seen, replaces)
        listed = [{"path": p, **({"reusable": reusable} if reusable else {})} for p in outputs] or None
        at = now_utc()
        changes = {"state": "delivered", "conclusion": conclusion, "limitations": limitations,
                   "delivered_commit": head, "delivered_at": at, "state_note": note, "return_note": None,
                   "dispatch_wait_on": None,
                   "outputs": listed, "revision": task["revision"] + 1, "merge_state": None, "merge_note": None,
                   "deliveries": _deliveries(tx, task, {"commit": head, "at": at, "by": actor.name,
                                                        "conclusion": conclusion, "limitations": limitations,
                                                        "state_note": note, "outputs": listed})}
        if replaces:  # an acceptance of the delivery this one replaces leaves nothing behind
            changes |= {"merge_commit": None, "merge_contained": None, "merge_proc": None}
        tx.update(tid, changes)
        fl.write(tx, tid)
        tx.event("task.delivered", tid, conclusion)
        task = tx.require(tid, "Task")
    # a public preparation task is the coordinator's to decide, as its to-do says (inbox.task_results)
    to = decider(task) if public else answerer(None, task)
    out = _result(tid, f"{tid} delivered at {head[:12]}" + (" (replacing its earlier delivery, which stays in "
                                                           "Task.deliveries)" if replaces else ""), fl,
                  warnings=warnings + _leftover_warnings(store, tid), wake=[to], next=nxt)
    if public and not any(f["code"] == "done-check" for f in fl.items):
        # the CLI accepts a public preparation task on its done check (6.4), as rl task accept would
        out["summary"] += "; " + _merge(store, tid, task["revision"], "cli", "merged automatically on delivery")
        with store.read() as tx:
            now = tx.require(tid, "Task")
        if now["state"] == "accepted":
            _add_after(out, _after_accept(store, tid))
    elif public:
        out["summary"] += f"; not accepted on delivery since its done check does not pass: {to} accepts it or returns it"
    return out


def _by_hand(store: Store, tid: str) -> bool:
    """Whether a task under this route is delivered or accepted with its commit already in the route's branch without an
    acceptance of its own having merged it (a child merged into the route by hand): the route's own commits cannot be
    told from that code."""
    with store.read() as tx:
        task = tx.require(tid, "Task")
        return any(t["state"] in ("delivered", "accepted") and t.get("merge_contained") is True
                   and t.get("merge_into") == task.get("branch") for t in (tx.require(e["id"]) for e in tx.inc(tid, "part_of")))


def _deliver_scientist(store: Store, actor: Actor, tid: str, conclusion: str | None, note: str | None,
                       fl: Flags, seen: int, replaces: bool = False, limitations: str | None = None,
                       outputs: list[str] = (), reusable: str | None = None) -> dict:
    """A scientist's task (hypothesis, phase) is delivered with its conclusion and, when they are given, the limits and
    outputs a researcher's delivery has too: what is given is recorded, not dropped (design 12-01, D1)."""
    with store.read() as tx:
        task = tx.require(tid, "Task")
        taken = [t["merge_commit"] for t in (tx.require(e["id"]) for e in tx.inc(tid, "part_of"))
                 if t["state"] == "accepted" and t.get("merge_into") and t["merge_into"] == task.get("branch")
                 and t.get("merge_commit") and t.get("merge_contained") is not True]
    merged = []  # the commits of the tasks accepted into this branch (their merge commit's parents: delivery, branch before)
    for commit in taken:
        parents = gitops.parents_of(store.project, commit)
        if parents and len(parents) == 2:
            merged.append((parents[0], parents[1]))
    warnings = _dirty_warning(store, tid) + _branch_warning(store, tid)
    head = gitops.head(store.project, tid)
    bad = gitops.missing_in_commit(store.project, head, list(outputs))
    if bad:
        raise RLError("INVALID", f"outputs not in the delivered commit {head[:12]} "
                                 f"({gitops.branch_name(store.project, tid)}): {', '.join(bad)} (an output is "
                                 "recorded at the delivered commit: commit it, then deliver)")
    listed = [{"path": p, **({"reusable": reusable} if reusable else {})} for p in outputs] or None
    main = gitops.mainline_tip(store.project)
    want = gitops.prefix(store.project) + work_dir(tid).rstrip("/") + "/"  # the scientist's own commits: what tasks accepted
    outside = [p for p in gitops.own_paths(store.project, head, merged, main) if not p.startswith(want)]  # brought in is not
    if outside:
        fl.add("outside-work-dir", f"a {task['kind']} task changes only {work_dir(tid)}/; it also changed "
                                   f"{', '.join(outside[:5])}" + (" …" if len(outside) > 5 else "")
                                   + ("; (a task of this route whose code was merged by hand, not accepted, is counted "
                                      "as the scientist's own: that cannot be told apart here)" if _by_hand(store, tid)
                                      else ""))
    if task["kind"] == "hypothesis" and not conclusion:
        raise RLError("INVALID", "a hypothesis task is delivered with --conclusion: one sentence, its direction only")
    warn_stages = None
    with store.write() as tx:
        task = tx.require(tid, "Task")
        _still(task, seen, replaces)
        if task["kind"] == "hypothesis":
            targets = [e["id"] for e in tx.out(tid, "targets") if e["label"] == "Hypothesis"]
            from .research import range_of
            left = [k for h in dict.fromkeys(targets) for _, k in range_of(tx, h)  # its own range, not the route's rest
                    if k["id"] != h and k["evidence_status"] == "untested" and k["disposition"] != "retired"]
            if left:  # the route's own steps are the scientist's: not refused, said (design 2026-12-07, 2.5, 8)
                warn_stages = (f"stages not tested or retired: {', '.join(f'{k['label']} {k['id']}' for k in left)}: "
                               "retire them with a stop decision, or say why in the conclusion")
            finals = [d for d in tx.all("Decision", task_id=tid) if d["state"] == "final"
                      and d["kind"] in ("verdict", "stop")]
            decided = {e["id"] for d in finals for e in tx.out(d["id"], "decides")}
            missing = [h for h in targets if h not in decided]
            if missing:
                fl.add("no-verdict", f"no final verdict or stop on {', '.join(missing)}")
            bare = [d["id"] for d in finals if d["kind"] == "verdict" and not (d.get("did") and d.get("means"))]
            if bare:
                fl.add("no-verdict", f"{', '.join(bare)} lacks its interpretation (--did, --means)")
            unfinished = [e["id"] for e in tx.inc(tid, "part_of") if tx.require(e["id"])["state"] not in TASK_DONE]
            for e in tx.inc(tid, "part_of"):  # an accepted child whose merge into this branch is still to be tested
                kid = tx.require(e["id"])
                ks = merge_state(tx, store.project, kid) if kid["state"] == "accepted" else None
                if ks and ks.outcome in ("none", "fail"):
                    unfinished.append(f"{kid['id']} (its merge check is open)")
            if unfinished:
                fl.add("open-children", f"tasks still open under it: {', '.join(unfinished)}")
        phase = None
        if task["kind"] == "phase":
            phase = ([e["id"] for e in tx.out(tid, "targets") if e["label"] == "Phase"] or [None])[0]
            ds = [d for d in (tx.get(e["id"], "Decision") for e in tx.inc(phase, "decides")) if d
                  and d["kind"] == "phase"] if phase else []  # the coordinator's conclusion counts (item 15)
            if not ds:
                fl.add("no-verdict", f"no phase decision decides {phase} (rl decide --kind phase --targets {phase} ..)")
        at = now_utc()
        tx.update(tid, {"state": "delivered", "conclusion": conclusion, "delivered_commit": head,
                        "delivered_at": at, "state_note": note, "return_note": None, "limitations": limitations,
                        "dispatch_wait_on": None,
                        "outputs": listed, "revision": task["revision"] + 1,
                        "deliveries": _deliveries(tx, task, {"commit": head, "at": at, "by": actor.name,
                                                             "conclusion": conclusion, "limitations": limitations,
                                                             "state_note": note, "outputs": listed})})
        reported = {a.get("decision_id") for a in tx.all("Ask", kind="report")}
        if task["kind"] == "phase" and not any(d["id"] in reported for d in ds):  # older records: no report yet
            for old in tx.all("Ask", kind="report"):
                if old["state"] == "open":
                    tx.update(old["id"], {"state": "closed"})
                    tx.event("ask.closed", old["id"], f"superseded by phase report for {tid}")
            rq = tx.next_id("Ask")
            tx.create("Ask", {"id": rq, "kind": "report", "task_id": tid, "state": "open", "by": "cli",
                              "stuck": f"the phase report of {phase} is on the research page"})
        fl.write(tx, tid)
        tx.event("task.delivered", tid, conclusion or task["kind"])
    behind = []
    if task["kind"] == "hypothesis" and main and gitops.contains(store.project, main, head) is False:
        behind = [f"{head[:12]} does not hold the mainline: its acceptance merges the route into it, and a conflict there "
                  f"comes back to you: merge the mainline into {gitops.branch_name(store.project, tid)}, resolve the "
                  f"conflicts, and deliver again to spare that"]
    with store.read() as tx:  # the files its cleanups kept, and what its own attempts left (a warning only)
        family = cleanups.attempts_of(tx, cleanups.family(tx, tid))
        files = cleanups.owed_lines(store.project, tx, cleanups.attempts_of(tx, [tid])) + (
            cleanups.release_lines(tx, family) if task["kind"] == "hypothesis" else [])
    return _result(tid, f"{tid} delivered; the coordinator receives it", fl,
                   warnings=warnings + ([warn_stages] if warn_stages else []) + files
                   + (_leftover_warnings(store, tid, children=True) if task["kind"] == "hypothesis" else []),
                   next=behind, wake=[task["creator"]])


# -- acceptance -----------------------------------------------------------------------------------------------


def accept(store: Store, actor: Actor, tid: str) -> dict:
    """A delivery is accepted, which merges it (6.5): usually by the one who made the task, a scientist the execute
    and prep tasks under its hypothesis, the coordinator the hypothesis tasks. No test runs here and none stops it
    (llm-opt bugfix design 1.3): a merge commit without a passing test is flagged untested and its acceptor tests it
    (the merge-check to-do). Run again on an acceptance that was interrupted, it finishes it."""
    with store.read() as tx:
        task = tx.require(tid, "Task")
    mine = ("coordinator",) if task["kind"] in ("tree", "hypothesis", "phase") else ("scientist", "coordinator")
    fl = _check(actor, *mine, what=f"accepting a {task['kind']} task")
    if task["state"] not in ("delivered", "merging"):  # merging: an acceptance of older records, waiting on its job
        raise RLError("CONFLICT", f"{tid} is {task['state']}, not delivered")
    if fl:
        with store.write() as tx:
            fl.write(tx, tid)
            task = tx.require(tid, "Task")
    out = _result(tid, f"{tid}: " + _merge(store, tid, task["revision"], actor.name, "merged by hand"), fl)
    with store.read() as tx:
        task = tx.require(tid, "Task")
    if task["state"] == "accepted":
        _add_after(out, _after_accept(store, tid))
    return out


def _merge(store: Store, tid: str, seen: int, by: str, how: str) -> str:
    """Accept a delivery (6.5): a merge commit of the delivered commit and the mainline, recorded first (merge_state
    merging, its commit), then the mainline moves to it and the acceptance is recorded in the same write, flagged
    untested when no passing test of that commit is recorded (test_state, read in that write). What merges is the
    delivered commit, whatever the branch holds now. An acceptance whose recorded merge commit is on the mainline
    already (interrupted after the move, or an older one whose job was out) is finished as it is. A conflict
    leaves the mainline where it was: nothing could be recorded as merged. seen: the task's revision when the one
    accepting read it; a task returned and delivered again since is not accepted on that reading."""
    with store.read() as tx:
        task = tx.require(tid, "Task")
    if task["revision"] != seen:
        raise RLError("CONFLICT", f"{tid} changed since you read it (now {task['state']}): read it again")
    delivered = task.get("delivered_commit")
    if not delivered:
        raise RLError("INVALID", f"{tid} has no delivered commit: deliver it first")
    public = _public(task)
    has = has_branch(store.project)
    if _interrupted_on(store, task):
        earlier = task["merge_commit"]
        with store.read() as tx:
            made = acceptance_made_merge(tx, task)
        text = _record_accept(store, tid, earlier, delivered, seen, by, "finished after an interruption",
                              contained=None if made is None else not made, target=task.get("merge_into"), moved=True)
        return text + (_later_commits(store, tid, earlier) if text.startswith("accepted") else "")
    with store.read() as tx:
        target = merge_target(tx, task, exists=has)  # the route's branch, or the mainline; an acceptance that began keeps its own
        if target and not has(target):  # (that one is gone: where it goes now)
            target = merge_target(tx, task, fresh=True, exists=has)
    attempt = retargeted = 0
    while True:  # a candidate made again goes the same way as the first: the target went on while it was made (once), or
        # a route it was made for was delivered, cancelled or lost its branch meanwhile (the live target is asked in the write)
        commit, conflicts, contained = gitops.merge_candidate(store.project, tid, delivered, target)
        with store.write() as tx:
            task = tx.require(tid, "Task")
            if task["state"] not in ("delivered", "merging") or task.get("delivered_commit") != delivered \
                    or task["revision"] != seen:
                raise RLError("CONFLICT", f"{tid} changed meanwhile (now {task['state']}): nothing was merged")
            if task.get("merge_state") != "merging" and retargeted < 3:  # the first recording: for the target as it is now
                live = merge_target(tx, task, fresh=True, exists=has)
                if live != target:
                    target, retargeted = live, retargeted + 1
                    continue
            if conflicts:
                why = f"merge conflict in {', '.join(conflicts[:8])}"
                tx.update(tid, _conflict_changes(task, why, public))
                tx.event("task.merge_conflict", tid, why)
                return _conflict_text(why, public, target)
            rnd = task["revision"] + 1
            tx.update(tid, {"merge_commit": commit, "merge_state": "merging", "merge_contained": contained,
                            "merge_into": target, "merge_proc": None, "revision": rnd})
            tx.event("task.merging", tid, f"merge commit {commit[:12]} of delivery {delivered[:12]}"
                                          + (f" (made again: {target_label(target)} had moved)" if attempt else "")
                                          + (" (the mainline holds the delivery)" if contained and not target else
                                             f" ({target_label(target)} holds the delivery)" if contained else ""))
        text = _record_accept(store, tid, commit, delivered, rnd, by, how, contained=contained, again=not attempt,
                              target=target)
        if text is not MOVED:
            break
        seen, attempt = rnd, 1
    return text + (_later_commits(store, tid, commit) if text.startswith("accepted") else "") \
        + (_inherited_after(store, tid, delivered, commit, target) if text.startswith("accepted") else "")


def _later_commits(store: Store, tid: str, accepted: str) -> str:
    """What the branch holds that the accepted commit does not: the acceptance merges the delivered commit (the reviewed
    and tested one, design 12-01, D1) and says so when the branch went on; those commits are for a delivery of their own.
    Counted from the commit the mainline was given (the merge commit), so the merge itself, which the branch follows
    to, is not one of them. A branch or worktree that is gone says nothing."""
    try:
        later = gitops.commits_after(store.project, accepted, gitops.head(store.project, tid))
    except RLError:
        return ""
    if not later:
        return ""
    return (f"; the branch {gitops.branch_name(store.project, tid)} has {later} commit(s) the accepted commit "
            f"{accepted[:12]} does not have, which this acceptance does not include (deliver them in a new task)")


def acceptance_made_merge(tx: Tx, task: dict) -> bool | None:
    """Whether the task's acceptance made its merge commit (False: the mainline held the delivery already), as the
    records say: the decision kept with the commit, else the event that recorded it; None for an older record that
    does not say (a schema 6 candidate)."""
    if task.get("merge_contained") is not None:
        return not task["merge_contained"]
    m = task.get("merge_commit") or ""
    said = [e["summary"] for e in tx.all("Event", entity_id=task["id"]) if e["type"] == "task.merging"
            and m and (e.get("summary") or "").startswith(f"merge commit {m[:12]}")]
    if said:
        return "holds the delivery)" not in said[-1]
    return None


MOVED = object()  # _record_accept's answer when the mainline went on since the merge commit was made (design 12-01, D3)


def _record_accept(store: Store, tid: str, commit: str, delivered: str, rnd: int, by: str, how: str,
                   contained: bool | None = False, again: bool = False, target: str | None = None,
                   moved: bool = False):
    """Move the merge target (the mainline, or the branch of the route the task is part of) to commit (unless it holds it
    already) and record the acceptance, in one write and for the acceptance that recorded commit only: a task returned,
    cancelled or delivered again meanwhile keeps the target where it is. A merge commit without a passing test
    (test_state, read here) is flagged untested (about.kind merge): its acceptor tests it (the merge-check to-do), the
    target stays. again: a target that went on since the commit was made is not a failure the first time: MOVED comes
    back and nothing is recorded. moved: the commit is on its target already (an interrupted acceptance found there)."""
    with store.write() as tx:
        task = tx.require(tid, "Task")
        if not _same(task, delivered, rnd) or task.get("merge_commit") != commit:
            raise RLError("CONFLICT", f"{tid} changed during its acceptance (now {task['state']}): {target_label(target)} "
                                      "did not move")
        public = _public(task)
        tip = gitops.target_tip(store.project, target)
        failed = None if moved or (tip and gitops.is_ancestor(store.project, commit, tip)) else \
            gitops.move_target(store.project, commit, target)  # (moved: it is on the target already, or on the mainline)
        if failed and failed[0] == "moved" and again:
            return MOVED  # nothing is recorded: the caller makes the merge again from the target as it is, once
        if failed:
            changes = _conflict_changes(task, f"{target_label(target)} could not move to {commit[:12]}: {failed[1]}", public)
            tx.update(tid, changes)
            tx.event("task.merge_conflict", tid, changes["merge_note"])
            return _conflict_text(changes["merge_note"], public, target, failed[0])
        untested = None
        if task["kind"] in ("execute", "prep") and contained is False:  # None: an older record that does not say
            state = test_state(tx, store.project, task, commit)
            if state.outcome != "pass":
                untested = (f"{target_label(target)} moved to {commit[:12]}, which has no passing test recorded "
                            f"({state.text()}): its acceptor tests it (rl task test {tid})")
                flags.add(tx, tid, "untested", untested, by, about={"kind": "merge", "commit": commit})
        tx.update(tid, {"state": "accepted", "merge_state": "merged", "merge_commit": commit, "merge_note": None,
                        "merge_into": target, "merge_proc": None, "revision": task["revision"] + 1})
        tx.event("task.accepted", tid, f"{how} at {commit[:12]}" + (f" ({target_label(target)} held the delivery)"
                                                                    if contained else ""))
    gitops.follow(store.project, tid, delivered, commit)
    label = target_label(target)
    if contained is None:
        return (f"accepted ({commit[:12]}, on {label} already): an older acceptance finished; its records do not "
                f"say whether it moved {label}, so no merge check is owed by them")
    if contained:
        return f"accepted ({commit[:12]}): {label} holds the delivery already"
    return (f"accepted and merged ({commit[:12]}); {label} moved"
            + (f"; flag: [untested] {untested}" if untested else ""))


def _same(task: dict, delivered: str, rnd: int) -> bool:
    """The task is still in the acceptance that was started: the same delivery, the same round, not ended."""
    return task["state"] in ("delivered", "merging") and task.get("delivered_commit") == delivered \
        and task["revision"] == rnd


def _wanted(tx: Tx) -> dict[str, str]:
    """The candidate branches to keep: an older merge-test job still out may fetch its candidate by branch (compute
    sync pushes it); acceptance makes no new ones (llm-opt bugfix design 1.4)."""
    out = {}
    for r in tx.all("Run"):
        if r.get("purpose") == "merge-test" and r.get("code_commit") and \
                any(a["execution_state"] != "ended" for a in tx.all("Attempt", run_id=r["id"])):
            out[r["task_id"]] = r["code_commit"]
    return out


def sync_candidates(tx: Tx, store: Store) -> None:
    """The candidate branches as the records say, under their write lock (gitops.set_candidates)."""
    gitops.set_candidates(store.project, _wanted(tx))


def repair_candidates(store: Store) -> bool:
    """Bring the candidate branches back to the records: only when they differ, so a beat with nothing to repair
    writes nothing. True when something was repaired."""
    with store.read() as tx:
        wanted = _wanted(tx)
    try:
        if gitops.candidate_refs(store.project) == wanted:
            return False
    except RLError:
        return False
    with store.write() as tx:
        sync_candidates(tx, store)
    return True


def _conflict_changes(task: dict, why: str, public: bool) -> dict:
    # a public preparation task with a merge conflict goes back to the researcher who delivered it (6.4)
    return {"merge_state": "conflict", "merge_note": why, "revision": task["revision"] + 1, "merge_proc": None,
            "state": "active" if public else "delivered"}


def _conflict_text(why: str, public: bool, target: str | None = None, kind: str | None = None) -> str:
    label = target_label(target)
    if kind == "checkout" and target:  # the scientist's worktree has the branch: its own changes are in the way
        return (f"NOT merged, {label} did not move: {why}. Commit or stash what is in the way in that worktree, then "
                "accept again (rl task accept)")
    return (f"NOT merged, {label} did not move: {why}. "
            + (f"It is back with its researcher, who merges {label} into the branch and delivers again"
               if public else f"Its researcher merges {label} into the branch, tests and delivers again (rl task "
                              "deliver replaces this delivery; rl task return is not needed), or open a small task "
                              "to resolve it"))


def _public(task: dict) -> bool:
    """A public preparation task: the CLI accepts it on delivery, nobody accepts it by hand (6.4)."""
    return task["kind"] == "prep" and task["creator"] == "coordinator"


def return_task(store: Store, actor: Actor, tid: str, reason: str) -> dict:
    """Send a delivery back (8.2): its receiver returns it to its holder, who is told."""
    with store.read() as tx:
        task = tx.require(tid, "Task")
    mine = ("coordinator",) if task["kind"] in ("tree", "hypothesis", "phase") else ("scientist", "coordinator")
    fl = _check(actor, *mine, what="returning a delivery")
    _note(reason, fl)
    with store.write() as tx:
        task = tx.require(tid, "Task")
        if task["state"] != "delivered":
            raise RLError("CONFLICT", f"{tid} is {task['state']}, not delivered")
        tx.update(tid, {"state": "active", "return_note": reason, "merge_state": None,
                        "revision": task["revision"] + 1})
        fl.write(tx, tid)
        tx.event("task.returned", tid, reason)
    return _result(tid, f"{tid} returned to {task['holder']}: {reason}", fl, wake=[task.get("holder")])


# -- phases ---------------------------------------------------------------------------------------------------


def phase_create(store: Store, actor: Actor, title: str, budget: str | None, tasks: list[str] = ()) -> dict:
    """A phase: the hypothesis tasks it groups and a budget that is only shown (7.5). As many tasks run at once as
    the coordinator releases. Its conclusion is the coordinator's decision (rl decide --kind phase)."""
    fl = _check(actor, "coordinator", what="making a phase")
    with store.write() as tx:
        ph = tx.next_id("Phase")
        tx.create("Phase", {"id": ph, "title": title, "budget": budget})
        for t in tasks:
            _add_to_phase(tx, ph, t)
        tx.event("phase.created", ph, title)
    return _result(ph, f"{ph} {title}", fl)


def phase_add(store: Store, actor: Actor, ph: str, tasks: list[str]) -> dict:
    fl = _check(actor, "coordinator", what="changing a phase")
    with store.write() as tx:
        tx.require(ph, "Phase")
        for t in tasks:
            _add_to_phase(tx, ph, t)
        tx.event("phase.changed", ph, f"added {', '.join(tasks)}")
    return _result(ph, f"{ph}: added {', '.join(tasks)}", fl)


def _add_to_phase(tx: Tx, ph: str, tid: str) -> None:
    task = tx.require(tid, "Task")
    if task["kind"] not in ("hypothesis", "prep"):
        raise RLError("INVALID", f"a phase holds hypothesis and public preparation tasks; {tid} is {task['kind']}")
    if tx.out(tid, "in_phase"):
        raise RLError("CONFLICT", f"{tid} is already in a phase")
    tx.link("in_phase", tid, ph)


def phase_tasks(tx: Tx, ph: str) -> list[dict]:
    return [tx.require(e["id"]) for e in tx.inc(ph, "in_phase")]


def phase_ended(tx: Tx, ph: str) -> bool:
    """Every hypothesis task of the phase received or cancelled (7.5); the budget does not end it."""
    hyp = [t for t in phase_tasks(tx, ph) if t["kind"] == "hypothesis"]
    return bool(hyp) and all(t["state"] in TASK_DONE for t in hyp)


# -- decision requests ----------------------------------------------------------------------------------------


def ask(store: Store, actor: Actor, stuck: str, options: str, recommend: str, cost: str | None = None,
        task_id: str | None = None, kind: str = "decision") -> dict:
    """A decision request (7.3): a scientist's on its hypothesis task goes to the coordinator, who is told; the
    coordinator's goes to the user (it asks them in its pane). kind approval: the coordinator asks the user to approve
    a task, e.g. a hypothesis task predicted to go past the budget set at the start (7.2)."""
    fl = _check(actor, *(("coordinator",) if kind == "approval" else ("scientist", "coordinator")),
                what="asking the user to approve" if kind == "approval" else "a decision request")
    to_user = kind == "approval" or actor.role == "coordinator"
    with store.write() as tx:
        task_id = task_id or (task_of(tx, actor) or {}).get("id")
        if not task_id:
            raise RLError("INVALID", "a request is made on a task (--task T-x)")
        tx.require(task_id, "Task")
        rq = tx.next_id("Ask")
        tx.create("Ask", {"id": rq, "kind": kind, "task_id": task_id, "by": actor.name,
                          "state": "forwarded" if to_user else "open", "stuck": stuck, "options": options,
                          "recommend": recommend, "cost": cost, "forwarded_at": now_utc() if to_user else None})
        fl.write(tx, rq)
        tx.event("ask.created", rq, f"{kind} on {task_id}: {stuck[:200]}")
    if to_user:
        return _result(rq, f"{rq} waits for the user: ask them in your pane, then rl request answer {rq} --by user "
                           + ("--approve|--change " if kind == "approval" else "") + "--text \"<their words>\"", fl)
    return _result(rq, f"{rq} waits for the coordinator", fl, wake=["coordinator"])


def forward(store: Store, actor: Actor, rq: str) -> dict:
    fl = _check(actor, "coordinator", what="forwarding a request to the user")
    with store.write() as tx:
        a = tx.require(rq, "Ask")
        if a["state"] != "open":
            raise RLError("CONFLICT", f"{rq} is {a['state']}")
        tx.update(rq, {"state": "forwarded", "forwarded_at": now_utc()})
        fl.write(tx, rq)
        tx.event("ask.forwarded", rq, "to the user")
    return _result(rq, f"{rq} waits for the user", fl)


def answer_ask(store: Store, actor: Actor, rq: str, by: str, text: str, choice: str | None = None) -> dict:
    """The coordinator records an answer: its own, or the user's words said in its pane (--by user, 7.3). An
    approval is answered with its choice (--approve or --change, 5.2). The one who asked is told."""
    fl = _check(actor, "coordinator", what="recording an answer")
    if by not in ("coordinator", "user"):
        raise RLError("INVALID", "--by is coordinator or user")
    with store.write() as tx:
        a = tx.require(rq, "Ask")
        if a["state"] in ("answered", "closed"):
            raise RLError("CONFLICT", f"{rq} is already {a['state']}")
        if a["kind"] == "approval" and choice not in ("approve", "change"):
            raise RLError("INVALID", f"{rq} is an approval: record the user's choice with --approve or --change, and "
                                     "their words with --text")
        if a["kind"] != "approval" and choice is not None:
            raise RLError("INVALID", f"{rq} is a {a['kind']}: --approve and --change are only for approvals")
        if a["kind"] in ("approval", "report") and by != "user":
            fl.add("unapproved", f"{rq} is the user's to answer; the coordinator answered it")
        tx.update(rq, {"state": "answered", "answer": text, "answered_by": by, "answered_at": now_utc(),
                       "choice": choice if a["kind"] == "approval" else None})
        fl.write(tx, rq)
        tx.event("ask.answered", rq, f"by {by}" + (f" ({choice})" if choice else "") + f": {text[:200]}")
        wake = dispatch_wait_holders(tx, rq)
    nxt = []
    if a["kind"] == "approval" and a.get("task_id"):
        with store.read() as tx:
            t = tx.get(a["task_id"], "Task") if a.get("task_id") else None
        if t and t["state"] == "queued":
            nxt.append(f"rl task release {t['id']}" if choice == "approve" else
                       f"change {t['id']} as the user said, or cancel it (rl task cancel {t['id']} --reason ..)")
    if a["by"] not in ("cli", "coordinator"):
        wake.append(a["by"])
    return _result(rq, f"{rq} answered by {by}" + (f": {choice}" if choice else ""), fl, next=nxt,
                   wake=list(dict.fromkeys(wake)) or None)


def schedule_lines(tx: Tx, skip: set[str] = frozenset()) -> list[str]:
    """The schedule (7.1): hypothesis tasks queued or at work, by priority, each with its reason (skip: the ones a route
    row of the schedule table shows already, tree.schedule_rows)."""
    from .usage_view import task_usage_short
    rows = [t for t in tx.all("Task", kind="hypothesis") if t["state"] not in TASK_DONE and t["id"] not in skip]
    rows.sort(key=lambda t: (t["state"] != "queued", t.get("priority") or 99, t["id"]))
    out = []
    for t in rows:
        hyps = ",".join(e["id"] for e in tx.out(t["id"], "targets"))
        out.append(f"{t['id']} {hyps:<8} {t['state']:<9} P{t.get('priority')} {task_usage_short(tx, t)}  "
                   f"{t.get('reason') or ''}")
    return out


def task_line(t: dict) -> str:
    return f"{t['id']} {t['kind']}/{t['state']}" + (f" ({t['holder']})" if t.get("holder") else "") + f" {t['title']}"


def shell_quote(text: str) -> str:
    return shlex.quote(text)
