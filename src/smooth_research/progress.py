"""Next steps: what the one who holds a task does next, worked out from the records (design 2026-12-08, 2).

The role cards name the steps of the core flow; the exact command of each, with the ids filled in, is printed by the
command before it (`after`) and by the pack's "Next" block (`pack_lines`). Both come from one function, `next_steps`,
so they say the same. It reads only what the records say about the task, gives at most three lines, and skips what is
an item of the inbox already (a delivery to check, a job's end): handoffs are told there, not here.

Guidance only (AGENTS.md, principle 1): nothing is recorded, nothing is refused, and a failure to work a step out
is no failure of the command it follows: no lines. A command's hint is worked out after its own records are written and
its handoffs are made, in one read of the records within HINT_SECONDS (git asked outside the lock, and within that time
too): what takes longer is left out. Where the records do not say which step is next, no step is better than a wrong one.
"""

from __future__ import annotations

import shlex
import time

from . import cleanups, gitops
from .project import compute_default, coordinator_is_login, tests_mode
from .research import (IDLE_NEXT, STAGE, design_id, last_final, parent_of, range_of, route_idle, stages_of, task_design,
                       task_experiment)
from .runs import attempt_status, executing, hears, settled
from .schema import TASK_DONE
from .store import Tx
from .tasks import merge_target, target_label

MOST = 3  # lines of one answer
HINT_SECONDS = 8  # what working out a hint may take in all: past it the command prints no hint
COMMANDS = ("task", "experiment", "evidence", "run", "decide", "review", "advise")  # what `after` looks at


def next_steps(tx: Tx, project, task: dict, role: str, who: str | None = None) -> list[str]:
    """The next step of a task for the role that works on it (researcher: an execute or preparation task of its own;
    scientist: its hypothesis task, and an execute or preparation task it designs or hands out): the first step the
    records show as not done, each line a command to run with the ids filled in, or a statement that nothing is left
    to do but wait. [] when the records show nothing to say, or when who (the session asking) is not the holder of the
    researcher's task: what another session holds is its own to be told."""
    try:
        if role == "researcher" and who and task.get("holder") != who:
            return []
        if task["kind"] == "hypothesis":
            lines = _route(tx, project, task) if role == "scientist" else []
        elif role == "scientist":
            lines = _with_researcher(task) if _is_dispatched(task) else _design(tx, project, task)
        else:
            lines = _work(tx, project, task)
    except Exception:  # noqa: BLE001 -- a hint never fails the command it follows
        return []
    return lines[:MOST]


class _Unsaid(Exception):
    """A step that cannot be told yet: git has not answered (next_steps then gives no line)."""


def _is_dispatched(task: dict) -> bool:
    """A task held by a researcher's session: handed out by the scientist that made it (a task one scientist took over
    from another is held by a scientist still)."""
    return str(task.get("holder") or "").startswith("researcher-")


def _with_researcher(task: dict) -> list[str]:
    """A dispatched task at work: its delivery, and a question it is blocked on, come to the scientist as items."""
    if task["state"] == "active":
        return [f"{task['id']} is with {task['holder']}: its delivery comes to you as an item, so you may end your turn"]
    return []


def _opt(name: str, value) -> str:
    """An option and its value for a shell: quoted, and attached (--arm=--x) when the value starts with a dash."""
    text = str(value)
    return f"{name}={shlex.quote(text)}" if text.startswith("-") else f"{name} {shlex.quote(text)}"


# -- a researcher's task: run, import, evidence, test, deliver ---------------------------------------------------


def manifest_file(project, att: dict) -> str:
    """Where the result manifest of an attempt is read from, as rl run import-result takes it (@file): the run
    directory of a run on this machine or on a shared file system (the records say where rl planned it); for another
    host the place its fetch step puts the file in (rl compute steps). A run with no resource recorded has no place
    the records know: a placeholder."""
    res = att.get("resource") or {}
    if not res:
        return "@<the manifest file the run wrote>"
    remote = res.get("kind") == "remote"
    run_dir = res.get("run_dir") or f"research/artifacts/{att['id']}"
    if not remote or res.get("connect") == "local":
        base = run_dir if str(run_dir).startswith("/") else f"{project.root}/{run_dir}"
    else:
        base = f"{project.research_root}/artifacts/{att['id']}"
    return "@" + shlex.quote(f"{base}/manifest.json")


def _arms_to_register(tx: Tx, task: dict) -> list[tuple[str, str | None]]:
    """The (arm, seed) pairs of the sealed manifest that no evidence run of the task has been registered for."""
    exp = task_design(tx, task["id"])
    sealed = (exp or {}).get("manifest")
    if not (task["kind"] == "execute" and sealed and task.get("design_commit")):
        return []
    have = {(r.get("arm"), r.get("seed")) for r in tx.all("Run", task_id=task["id"]) if r["category"] == "evidence"}
    todo = []
    for arm in sealed.get("arms") or []:
        for seed in (arm.get("seeds") or [None]):
            key = (str(arm["name"]), None if seed is None else str(seed))
            if key not in have:
                todo.append(key)
    return todo


def _attempts(tx: Tx, task: dict) -> list[tuple[dict, dict]]:
    """The attempts of the task's own runs that its holder is the one to start and watch: not a test job (a run with a
    purpose: its tester's), not what another session submitted (whoever hears its end: runs.hears)."""
    return [(r, a) for r in tx.all("Run", task_id=task["id"]) if not r.get("purpose")
            for a in tx.all("Attempt", run_id=r["id"]) if hears(a, r, task) in (None, task.get("holder"))]


def _unsettled_ends(tx: Tx, task: dict) -> list[dict]:
    """Attempts that ended and still wait for their import or disposal: each is a job-ended item of its submitter."""
    recorded = {t.get("attempt") for t in task.get("tests") or [] if t.get("attempt")}
    return [a for r, a in _attempts(tx, task) if a["execution_state"] == "ended" and not settled(a, recorded, r)]


def _tested_at_head(tx: Tx, project, task: dict) -> tuple[bool | None, list[str], str | None]:
    """(whether the task's tests pass at its worktree's HEAD, the tracked files changed there and not committed, that
    HEAD): (None, [], None) for a task that has no worktree or no test command; _Unsaid when git has not said where
    HEAD is or what changed."""
    from .tasks import test_command, test_state
    if not task.get("worktree") or not test_command(tx, task):
        return None, [], None
    head = gitops.head_known(project, task["id"])
    changed = gitops.dirty_known(project, task["id"])
    if not head or changed is None:
        raise _Unsaid(f"git has not said where {task['id']}'s worktree is or what changed in it")
    return test_state(tx, project, task, head).outcome == "pass", changed, head


def _resource_option(project) -> str:
    """` --resource R` for a project that runs work through an executor (a login node runs nothing itself)."""
    return f" --resource {compute_default(project.config) or '<resource>'}" if coordinator_is_login(project.config) \
        else ""


def _test_how(tx: Tx, project, task: dict, head: str | None, changed: list[str]) -> str:
    """How the task is tested: where the tests run is the project's (compute.tests, a login node always job). A test job
    of the holder's already out at the committed head is followed (started, watched, recorded), not registered again."""
    tid = task["id"]
    if tests_mode(project.config) != "job":
        return f"rl task test {tid}"
    if head and not changed:
        recorded = {t.get("attempt") for t in task.get("tests") or [] if t.get("attempt")}
        out = [a for r in tx.all("Run", task_id=tid) if r.get("purpose") == "design-test" and r.get("code_commit") == head
               for a in tx.all("Attempt", run_id=r["id"])
               if a.get("submitted_by") in (None, task.get("holder")) and a["id"] not in recorded]
        if out:
            a = out[0]
            record = f"rl task test {tid} --record pass|fail --attempt {a['id']}"
            if a["execution_state"] == "prepared":
                return (f"its test job {a['id']} is registered, not started: look first whether the executor has it "
                        f"already (rl compute steps --attempt {a['id']}), else start it with your own tool, then rl run "
                        f"record --attempt {a['id']} --state running --source <tool>")
            if a["execution_state"] == "ended":
                return f"its test job {a['id']} ended ({a['outcome']}): record what it showed: {record}"
            return f"its test job {a['id']} is {attempt_status(a)}: when it ends, {record}"
    return (f"test it as a job (compute.tests: job): rl run register --task {tid} --request-id <unique> --purpose "
            f"design-test --commit <the commit> --minutes <N>{_resource_option(project) or ' [--resource <R>]'}; rl "
            f"compute steps --attempt <ATT>; then rl task test {tid} --record pass|fail --attempt <ATT>")


def _commit_and_test(tx: Tx, project, task: dict, tested: tuple, merge: bool = True) -> list[str] | None:
    """The step before a delivery (or, for a design, before its review): commit what is to be tested, bring in what the
    acceptance merges into (the mainline, or the route's branch; not for a design), test. None when the tests pass at the
    committed head (or none is asked)."""
    passed, changed, head = tested
    if passed is None or (passed and not changed):
        return None
    if changed:
        lead = f"commit what you changed ({', '.join(changed[:3])}{'…' if len(changed) > 3 else ''}), "
    elif task.get("tests"):
        lead = "commit what you changed since, "
    else:
        lead = "commit what is to be tested, "
    into = target_label(merge_target(tx, task))
    return [f"{lead}{f'merge {into} into your branch, ' if merge else ''}then "
            f"{_test_how(tx, project, task, head, changed)}"]


def _register_line(project, tid: str, todo: list[tuple[str, str | None]], *, more: bool = False) -> str:
    arm, seed = todo[0]
    return (f"{'another arm is not registered' if more else 'register the next run'} ({len(todo)} arm/seed pair(s) of "
            f"the sealed manifest are not registered): rl run register --task {tid} --request-id <unique> "
            + _opt("--arm", arm) + (" " + _opt("--seed", seed) if seed is not None else "")
            + f" --minutes <expected>{_resource_option(project)}")


def _runs_left(tx: Tx, project, task: dict) -> list[str]:
    """What is left of the runs of an execute task: an attempt to start, one in flight (an arm still to register goes
    beside it: arms are independent), or an arm to register."""
    tid = task["id"]
    todo = _arms_to_register(tx, task)
    runs = _attempts(tx, task)
    prepared = [a for _, a in runs if a["execution_state"] == "prepared"]
    flying = [a for _, a in runs if executing(a)]
    if prepared:
        a = prepared[0]
        return [f"{a['id']} is registered, not started: look first whether the executor has it already (rl compute "
                f"steps --attempt {a['id']} says how it is staged and submitted), else start it with your own tool, then "
                f"rl run record --attempt {a['id']} --state running --source <tool>"]
    if flying:
        a = flying[0]
        return [f"{a['id']} is {attempt_status(a)}" + (f" (and {len(flying) - 1} more)" if len(flying) > 1 else "")
                + f": when something reports its end (the executor's notification) you may end your turn; one nothing "
                f"reports you look at yourself and record: rl run record --attempt {a['id']} --state running|ended "
                "[--outcome success|failed] --source <tool>"] \
            + ([_register_line(project, tid, todo, more=True)] if todo else [])
    return [_register_line(project, tid, todo)] if todo else []


def _short(text: str, most: int = 160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= most else text[:most] + "…"


def _work(tx: Tx, project, task: dict) -> list[str]:
    tid, state = task["id"], task["state"]
    if state in TASK_DONE:
        return []
    if state == "delivered":
        from .tasks import decider
        return [f"{tid} is delivered: {decider(task)} receives it, so you may end your turn"]
    if state == "blocked":
        return [f"{tid} is blocked ({task.get('block_reason') or 'a blocker'}): the answer comes as an item, so you "
                "may end your turn"]
    if state != "active":
        return []  # open: it waits on prerequisites, and the prerequisite's acceptance tells its holder
    returned = [f"{tid} was returned: {_short(task['return_note'])}: deal with that before delivering again"] \
        if task.get("return_note") else []
    if task["kind"] == "execute":
        left = _runs_left(tx, project, task)
        if left:
            return returned + left
        if _unsettled_ends(tx, task):  # each is a job-ended item: the import command is its own
            return returned
        if not tx.all("Evidence", task_id=tid):
            results = [x["id"] for r in tx.all("Run", task_id=tid) if r["category"] == "evidence" and not r.get("deviates")
                       and not r.get("purpose") for a in tx.all("Attempt", run_id=r["id"])  # (whoever ran it: evidence is
                       for x in tx.all("Result", attempt_id=a["id"]) if x.get("usable")]  # the task's, not a session's)
            if results:
                return returned + [
                    f"write the evidence (no direction, just the fact): rl evidence add --task {tid} --summary \"..\" "
                    f"--level <diagnostic|screening|exploratory|confirmatory> --results {','.join(results[:8])}"
                    + (f" ({len(results) - 8} more results: rl run show {tid})" if len(results) > 8 else "")]
    tested = _tested_at_head(tx, project, task)
    step = _commit_and_test(tx, project, task, tested)
    if step:
        return returned + step
    return returned + [f"deliver: rl task deliver {tid} --conclusion \"<one sentence, direction only>\" --limitations "
                       "\"..\" [--outputs ..] (commit the deliverables first: raw files stay out of Git)"]


# -- a scientist's execute or preparation task, before it is handed out --------------------------------------------


def _design_review(tx: Tx, tid: str, head: str | None) -> list[str]:
    """The design review of the committed head: none yet (ask), one with its reviewer (wait; moved to the head and the
    design as it stands if either moved on), one that did not pass (fix, then its recheck). [] when a review covers the
    head."""
    from .reviews import live_rounds, review_flags
    if not head or not any(code == "unreviewed" for code, _ in review_flags(tx, tid, head, False)):  # (no project: no git)
        return []
    live = live_rounds(tx, "design", tid, tid)
    if not live:
        return [f"have the design reviewed: rl review request {tid} (the reviewer reads the recorded test output)"]
    r = live[-1]
    p = (r.get("passes") or [{}])[-1]
    if r["status"] == "waiting":
        if p.get("commit") == head and p.get("design") in (None, design_id(tx, tid)):
            return [f"{r['id']} is with its reviewer at {head[:12]}: the answer comes as an item, so you may end your "
                    "turn"]
        return [f"{r['id']} waits on its reviewer at {(p.get('commit') or 'an older commit')[:12]}, the head is "
                f"{head[:12]} or the design changed: rl review request {tid} --recheck-of {r['id']} moves it"]
    return [f"{r['id']} did not pass the design: fix what it found, commit, test, then rl review request {tid} "
            f"--recheck-of {r['id']}"]


def _design(tx: Tx, project, task: dict) -> list[str]:
    """An execute task the scientist designs (code, manifest, semantic tests), then tests, gets reviewed and
    dispatches; a preparation task of its own."""
    tid = task["id"]
    if task["state"] != "active":
        return []  # open: it waits on prerequisites; delivered or ended: nothing of its own is left
    if task["kind"] == "prep":
        tested = _tested_at_head(tx, project, task)
        step = _commit_and_test(tx, project, task, tested)
        return step or [f"its done check passes: rl task deliver {tid} --conclusion \"..\" --limitations \"..\" "
                        f"(or hand it to a researcher: rl task dispatch {tid} --note \"..\")"]
    exp = task_experiment(tx, tid)
    if exp is None:
        return []
    if not exp.get("manifest_path") or not exp.get("semantic_tests"):
        return [f"in {tid}'s worktree write the code, the manifest and the semantic tests, commit, then rl experiment "
                f"set {exp['id']} --manifest <path> --protected \"<path::symbol>,..\" --semantic-tests \"<command>\""]
    tested = _tested_at_head(tx, project, task)
    step = _commit_and_test(tx, project, task, tested, merge=False)
    if step:
        return step
    review = _design_review(tx, tid, tested[2])
    if review:
        return review
    from .reviews import review_flags
    findings = tested[2] and any(code == "open-findings" for code, _ in review_flags(tx, tid, tested[2], False))
    return [f"dispatch it: rl task dispatch {tid} --note \"<what the raw artifacts are for, what may be deleted>\""
            + (" (findings are open on its design: rl inbox lists them; they are flagged if you dispatch)"
               if findings else "")]


# -- a scientist's route: its stages, their experiments, its verdict --------------------------------------------


def _evidence_of(tx: Tx, hid: str) -> list[str]:
    """Valid evidence drawn in the tasks of the experiments that test a hypothesis."""
    out = []
    for e in tx.inc(hid, "tests"):
        for t in tx.inc(e["id"], "targets"):
            if t["label"] == "Task":
                out += [x["id"] for x in tx.all("Evidence", task_id=t["id"]) if x.get("validity") != "invalid"]
    return list(dict.fromkeys(out))


def _judge_line(tx: Tx, hid: str) -> str:
    evidence = _evidence_of(tx, hid)
    return (f"judge {hid}: rl decide --kind verdict --targets {hid} --status supported|challenged|inconclusive "
            f"--rationale \"..\" --supports|--challenges {','.join(evidence[:6]) or 'EV-x'} --did \"..\" --means \"..\"")


def _add_experiment(hid: str) -> str:
    return (f"rl experiment add --title \"..\" --question \"..\" --hypotheses {hid} [--motivated-by D-x], or an "
            "engineering task first (rl task create --kind prep --title \"..\" --requirement \"..\" --done-check \"..\")")


def _challenged_before(tx: Tx, hid: str) -> str | None:
    """The nearest stage above this one (its ancestry, not its siblings) that was challenged and is not retired: going
    on past it is the scientist's choice (rl guide stages), not a step to take for granted."""
    cur, seen = parent_of(tx, hid), set()
    while cur and cur not in seen:
        seen.add(cur)
        k = tx.require(cur, "Hypothesis")
        if k.get("kind") != STAGE:
            return None
        if k["evidence_status"] == "challenged" and k["disposition"] != "retired":
            return cur
        cur = parent_of(tx, cur)
    return None


def _drafts(tx: Tx, hid: str, tid: str) -> list[dict]:
    """The draft verdicts and stops on a hypothesis that this task wrote."""
    found = [tx.require(e["id"], "Decision") for e in tx.inc(hid, "decides")]
    return [d for d in found if d["state"] == "draft" and d["kind"] in ("verdict", "stop")
            and d.get("task_id") in (None, tid)]


def _draft_step(tx: Tx, d: dict) -> list[str]:
    """A draft verdict or stop: a review is asked for before a route's decision is final (finalize flags it otherwise)
    and is the scientist's to ask for on a stage; once one is asked, where it stands is the step."""
    from .reviews import conclusion_judgement, live_rounds
    dec = d["id"]
    nodes = [tx.require(e["id"]) for e in tx.out(dec, "decides") if e["label"] == "Hypothesis"]
    staged = bool(nodes) and all(n.get("kind") == STAGE for n in nodes)
    j = conclusion_judgement(tx, dec)
    live = live_rounds(tx, "conclusion", d.get("task_id"), dec)
    if j["passed"]:
        if j["issues"]:
            return [f"{dec} passed its conclusion review with {len(j['issues'])} finding(s) open: answer them and ask "
                    f"for a recheck, or finalize with them flagged: rl decide --final {dec}"]
        return [f"{dec} passed its conclusion review: rl decide --final {dec}"]
    if not live:
        if staged and j["round"] is None:
            return [f"rl decide --final {dec} (a review first if you want one: rl review request {dec})"]
        return [f"rl review request {dec} --kind conclusion; when it passes, rl decide --final {dec}"]
    r = live[-1]
    at = ((r.get("passes") or [{}])[-1]).get("target") or r.get("target_id")
    if at != dec:  # the round is on an earlier draft of this work: the recheck takes this one to it
        return [f"rl review request {dec} --recheck-of {r['id']} ({r['id']} is open on {at or 'an earlier draft'}: the "
                "recheck gives it this draft)"]
    if r["status"] == "waiting":
        return [f"{r['id']} is with its reviewer: the answer comes as an item, so you may end your turn"]
    return [f"{r['id']} did not pass the conclusion: revise it (rl decide ..) or answer its findings, then rl review "
            f"request {dec} --recheck-of {r['id']}" + (f" (or rl decide --final {dec} to go on with its findings visible)"
                                                        if staged else "")]


def _waits(steps: list[str]) -> bool:
    return any("you may end your turn" in line for line in steps)


def _children_steps(tx: Tx, project, children: list[dict]) -> list[str]:
    """The step of the first unfinished task under a route that has one of its own to take (a task of the scientist's
    comes before one with its researcher, and a step to take before one that only waits); a wait if that is all there
    is. A delivered task is an item (to accept or return), and no step here."""
    live = [t for t in children if t["state"] != "delivered"]
    wait: list[str] = []
    for t in [t for t in live if not _is_dispatched(t)] + [t for t in live if _is_dispatched(t)]:
        steps = next_steps(tx, project, t, "scientist")
        if steps and not _waits(steps):
            return steps
        wait = wait or steps
    return wait


def _tasks_of(tx: Tx, eid: str) -> list[dict]:
    return [tx.require(e["id"]) for e in tx.inc(eid, "targets") if e["label"] == "Task"]


def _stage_steps(tx: Tx, project, hyp_task: dict, hid: str) -> list[str]:
    """What the scientist does on one undecided stage (or on the route itself when it has no stages)."""
    tid = hyp_task["id"]
    drafts = _drafts(tx, hid, tid)
    if drafts:  # a decision already written comes before new work
        return _draft_step(tx, drafts[-1])
    under = [tx.require(e["id"]) for e in tx.inc(tid, "part_of")]
    # the experiments that are this task's to run: ones it has a task for, and ones nobody has (an earlier task's own
    # experiments are its, not this task's)
    experiments = [e for e in (tx.require(x["id"]) for x in tx.inc(hid, "tests") if x["label"] == "Experiment")
                   if not _tasks_of(tx, e["id"]) or any(t["id"] in {u["id"] for u in under} for t in _tasks_of(tx, e["id"]))]
    mine = {e["id"] for e in experiments}
    children = [t for t in under if t["state"] not in TASK_DONE and (t["kind"] == "prep" or (
        t["kind"] == "execute" and (task_experiment(tx, t["id"]) or {}).get("id") in mine))]
    steps = _children_steps(tx, project, children)
    if steps:
        return steps
    if children:  # a delivery to accept or return, or a question to answer: items, and they may change the verdict
        return []
    if not experiments:
        return [f"{hid} has no experiment yet: {_add_experiment(hid)}"]
    ended = []
    for exp in experiments:
        made = [t for t in under if t["kind"] == "execute" and (task_experiment(tx, t["id"]) or {}).get("id") == exp["id"]]
        if not made:
            return [f"{exp['id']} has no task yet: rl task create --kind execute --title \"..\" --experiment "
                    f"{exp['id']} --estimate \"..\""]
        ended += [t for t in made if t["state"] in TASK_DONE]
    if not any(t["state"] == "accepted" for t in ended):
        return []
    return [_judge_line(tx, hid)]


def _started(tx: Tx, hyp_task: dict, hid: str) -> bool:
    """Whether work on a stage went past its scientist's desk: a task of its experiments delivered or accepted, or with a
    researcher."""
    mine = {e["id"] for e in tx.inc(hid, "tests") if e["label"] == "Experiment"}
    return any(t["kind"] == "execute" and (task_experiment(tx, t["id"]) or {}).get("id") in mine
               and (t["state"] in ("delivered", "accepted") or _is_dispatched(t))
               for t in (tx.require(e["id"]) for e in tx.inc(hyp_task["id"], "part_of")))


def _step_on(tx: Tx, project, hyp_task: dict, hid: str) -> list[str]:
    steps = _stage_steps(tx, project, hyp_task, hid)
    before = _challenged_before(tx, hid)
    if before and steps and not _started(tx, hyp_task, hid):  # a stage that failed above: the choice is the scientist's
        return [f"{before} was challenged: go on, try another way or stop and retire (rl guide stages); to go on with "
                f"{hid}: {steps[0]}"]
    return steps


def _route(tx: Tx, project, task: dict) -> list[str]:
    tid, state = task["id"], task["state"]
    if state != "active":
        return []
    targets = list(dict.fromkeys(e["id"] for e in tx.out(tid, "targets") if e["label"] == "Hypothesis"))
    if not targets:
        return []
    nodes = {h: tx.require(h, "Hypothesis") for h in targets}
    routes = [h for h in targets if nodes[h].get("kind") != STAGE]
    for r in routes:  # a decision the task drafted on a route comes before work on its stages
        drafts = _drafts(tx, r, tid)
        if drafts:
            return _draft_step(tx, drafts[-1])
    undecided: list[str] = []
    for hid in targets:  # the task's own range: its stages, and the stage it targets itself (delivery asks the same)
        h = nodes[hid]
        if h["disposition"] == "retired":  # retired: its stages go with it
            continue
        for _, k in range_of(tx, hid):
            if k["id"] != hid and k["evidence_status"] == "untested" and k["disposition"] != "retired":
                undecided.append(k["id"])
        if h.get("kind") == STAGE and h["evidence_status"] == "untested":
            undecided.insert(0, hid)
    if undecided:
        return _step_on(tx, project, task, undecided[0])
    # delivery asks for a verdict or stop of this task on each target (an earlier task's does not stand for it)
    finals = {e["id"] for d in tx.all("Decision", task_id=tid) if d["state"] == "final" and d["kind"] in ("verdict", "stop")
              for e in tx.out(d["id"], "decides")}
    for r in routes:  # a route the task targets and has not judged: its work, then its verdict
        if r in finals:
            continue
        node = nodes[r]
        if not stages_of(tx, r):
            return _step_on(tx, project, task, r)  # a route with no stages is tested by experiments on itself
        if node["evidence_status"] == "untested" and node["disposition"] != "retired" and last_final(tx, r) is None:
            if route_idle(tx, r):  # its stages are done: the verdict, or stock-taking
                return [IDLE_NEXT.format(route=r), _judge_line(tx, r)]
            return []
        under = [tx.require(e["id"]) for e in tx.inc(tid, "part_of")]
        children = [t for t in under if t["state"] not in TASK_DONE and t["kind"] in ("prep", "execute")]
        return _children_steps(tx, project, children) or ([] if children else [_judge_line(tx, r)])  # (a retest)
    missing = [h for h in targets if h not in finals]
    if missing:
        return [_judge_line(tx, missing[0])]
    return [*cleanups.release_lines(tx, cleanups.attempts_of(tx, cleanups.family(tx, tid))),
            f"every hypothesis of {tid} is decided: rl task deliver {tid} --conclusion \"<one sentence, direction "
            "only>\""]


# -- where it is used --------------------------------------------------------------------------------------------


def holder_task(tx: Tx, actor) -> dict | None:
    """The task a session works on: a scientist's hypothesis task, a researcher's execute or preparation task."""
    from .roles import task_of
    if actor is None or actor.role not in ("researcher", "scientist"):
        return None
    return task_of(tx, actor)


def pack_lines(tx: Tx, project, actor) -> list[str]:
    """The pack's "Next" block of a researcher or scientist: the same steps the commands print."""
    task = holder_task(tx, actor)
    return next_steps(tx, project, task, actor.role, actor.name) if task else []


# -- what a key command prints after its own result -------------------------------------------------------------


def _timed(store, work):
    """work(tx), with the git facts it lacks asked outside the records' lock (gitops.warm) and the whole of it, the lock
    wait and every git question included, within the hint's time (HINT_SECONDS): None when that is spent."""
    deadline = time.monotonic() + HINT_SECONDS
    with gitops.within(deadline):
        gitops.new_epoch()  # the command wrote since git was last asked
        gitops.warm(store, scan=work, deadline=deadline)
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        with store.read(timeout=left) as tx:
            return work(tx)


def after(store, actor, args, result: dict) -> list[str]:
    """The next-step lines a key command prints after its own result (design 2026-12-08, 2.2); [] for any other
    command, for a caller that is no session, and whenever the records cannot say."""
    try:
        if actor is None or actor.role in ("user", None) or not isinstance(result, dict) or result.get("duplicate"):
            return []
        return _timed(store, lambda tx: _after(tx, store.project, actor, args, result)) or []
    except Exception:  # noqa: BLE001 -- guidance never fails the command it follows
        return []


def _steps_of(tx: Tx, project, tid: str | None, role: str, who: str) -> list[str]:
    return next_steps(tx, project, tx.require(tid, "Task"), role, who) if tid else []


def _after(tx: Tx, project, actor, args, result: dict) -> list[str]:
    role, command, action = actor.role, args.command, getattr(args, "action", None)
    if command == "task":
        tid = getattr(args, "id", None) or result.get("id")
        if action == "create" and getattr(args, "kind", None) == "hypothesis" and role == "coordinator":
            return [f"let its scientist start: rl task release {result.get('id')}"] if result.get("id") else []
        if action in ("claim", "dispatch", "deliver", "create") and tid and role in ("researcher", "scientist"):
            more = ["work of minutes may go to a subagent of your own: rl guide subagents"] \
                if action == "create" and getattr(args, "kind", None) == "prep" and role == "scientist" else []
            return _steps_of(tx, project, tid, role, actor.name) + more
        if action == "test" and result.get("passed") and tid and role in ("researcher", "scientist"):
            return _steps_of(tx, project, tid, role, actor.name)
        if action == "accept" and role == "scientist" and tid:
            parent = next((e["id"] for e in tx.out(tid, "part_of")), None)
            return _steps_of(tx, project, parent, "scientist", actor.name)
        return []
    if command == "experiment" and role == "scientist":
        eid = getattr(args, "id", None) or result.get("id")
        if action == "add" and eid:
            return [f"make its task: rl task create --kind execute --title \"..\" --experiment {eid} --estimate \"..\""]
        if action == "set" and eid:
            found = [e["id"] for e in tx.inc(eid, "targets") if e["label"] == "Task"]
            return _steps_of(tx, project, found[-1] if found else None, "scientist", actor.name)
        return []
    if command == "evidence" and action == "add" and role == "researcher" and getattr(args, "task", None):
        return _after_evidence(tx, project, actor, args.task)
    if command == "run" and role in ("researcher", "scientist"):
        return _after_run(tx, project, actor, args, result, action)
    if command == "decide" and getattr(args, "final", None) and role == "scientist":
        d = tx.get(args.final, "Decision")
        failed = bool(d) and d.get("evidence_status_set") == "challenged" and any(
            tx.require(e["id"]).get("kind") == STAGE for e in tx.out(args.final, "decides"))
        if failed:  # how to go on after a failed stage is the scientist's choice: the answer to the finalizing says so
            return []
        return _steps_of(tx, project, (d or {}).get("task_id"), "scientist", actor.name)
    if (command, action) in (("review", "answer"), ("advise", "answer")):
        from . import inbox
        left = len(inbox.work(inbox.for_recipient(tx, project.config, actor.name)))
        return ["your answer is recorded and the author receives it; "
                + (f"{left} more item(s) wait on you: rl inbox" if left else "nothing else waits on you: you may end "
                                                                             "your turn")]
    return []


def _after_evidence(tx: Tx, project, actor, tid: str) -> list[str]:
    """After evidence: the runs still to do if the task has any, an import that waits (its item), else what is delivered.
    The deliverables are what is committed (raw files are not, and the records cannot see which are meant to be kept): so
    the commit comes first."""
    task = tx.require(tid, "Task")
    if task.get("holder") != actor.name:
        return []
    left = _runs_left(tx, project, task)
    if left or _unsettled_ends(tx, task):
        return left[:MOST]
    return [f"commit what you deliver (checkpoints and other raw files stay out of Git), merge "
            f"{target_label(merge_target(tx, task))} into your branch, then {_test_how(tx, project, task, None, [])}; after it passes, rl task deliver {tid} "
            "--conclusion \"..\" --limitations \"..\" [--outputs ..]"]


def _record_attempts(tx: Tx, args, result: dict) -> list[str]:
    """The attempts a rl run record wrote observations of, as the records name them (one or a batch)."""
    found = []
    for r in result.get("records") or [result]:
        obs = tx.get(r.get("record_id"), "Observation") if r.get("record_id") else None
        if obs and not r.get("duplicate"):
            found.append(obs["attempt_id"])
    return list(dict.fromkeys(found or ([args.attempt] if getattr(args, "attempt", None) else [])))


def _after_run(tx: Tx, project, actor, args, result: dict, action: str) -> list[str]:
    role = actor.role
    if action == "cleanup":  # a cleanup recorded: what its task goes on with
        first_id = (result.get("attempts") or [None])[0]
        first = tx.get(first_id, "Attempt") if first_id and getattr(args, "record", False) else None
        run = tx.get(first["run_id"], "Run") if first else None
        return _steps_of(tx, project, run["task_id"], role, actor.name) if run and not run.get("purpose") else []
    if action == "record":
        lines = []
        for att_id in _record_attempts(tx, args, result):
            att = tx.get(att_id, "Attempt")
            run = tx.get(att["run_id"], "Run") if att else None
            task = tx.get(run["task_id"], "Task") if run else None
            if not att or att["execution_state"] != "ended" or run.get("purpose") or not task:
                continue
            recorded = {t.get("attempt") for t in task.get("tests") or [] if t.get("attempt")}
            if settled(att, recorded, run):  # an end that was dealt with (a result imported, handled): its cleanup is owed
                lines += cleanups.after_import(project, tx, [att_id])
                continue
            lines.append(f"{att_id} ended: rl run import-result --attempt {att_id} --request-id <unique> --manifest "
                         f"{manifest_file(project, att)} (a run that wrote no results: rl run handled {att_id} --note "
                         "\"..\")")
        return lines[:MOST]
    att_id = result.get("attempt")
    att = tx.get(att_id, "Attempt") if isinstance(att_id, str) else None
    run = tx.get(att["run_id"], "Run") if att else None
    if not att or not run:
        return []
    remote = (att.get("resource") or {}).get("kind") == "remote"
    if action == "register":
        how = (f"stage, run and fetch it on {att['resource'].get('name')}: rl compute steps --attempt {att_id} "
               "(rl guide remote-runs: what else to record)") if remote else \
            f"nothing was started: start {att_id} with your own tool"
        if run.get("purpose"):  # a test job: rl task test --record is its end
            return [how, f"then record what it did: rl task test {run['task_id']} --record pass|fail --attempt {att_id} "
                         "[--log <file>]"]
        return [how, f"then record what you see: rl run record --attempt {att_id} --state running|ended [--outcome "
                     "success|failed] --source <tool>"]
    if action == "import-result" and role == "researcher" and not run.get("purpose"):
        return _steps_of(tx, project, run["task_id"], role, actor.name)
    return []
