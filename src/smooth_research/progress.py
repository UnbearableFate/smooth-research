"""Next steps: what the one who holds a task does next, worked out from the records (design 2026-12-08, 2).

The role cards name the steps of the core flow; the exact command of each, with the ids filled in, is printed by the
command before it (`after`) and by the pack's "Next" block (`pack_lines`). Both come from one function, `next_steps`,
so they say the same. It reads only what the records say about the task, gives at most three lines, and skips what is
an item of the inbox already (a delivery to check, a job's end): handoffs are told there, not here.

Guidance only (AGENTS.md, principle 1): nothing is recorded, nothing is refused, and a failure to work a step out
is no failure of the command it follows: no lines.
"""

from __future__ import annotations

from . import gitops
from .research import (IDLE_NEXT, STAGE, last_final, range_of, route_idle, route_of, stages_of, task_design,
                       task_experiment)
from .runs import attempt_status, executing, settled
from .schema import TASK_DONE
from .store import Tx

MOST = 3  # lines of one answer
COMMANDS = ("task", "experiment", "evidence", "run", "decide", "review", "advise")  # what `after` looks at


def next_steps(tx: Tx, project, task: dict, role: str) -> list[str]:
    """The next step of a task for the role that works on it (researcher: an execute or preparation task of its own;
    scientist: its hypothesis task, and an execute or preparation task it designs or hands out): the first step the
    records show as not done, each line a command to run with the ids filled in, or a statement that nothing is left
    to do but wait. [] when the records show nothing to say."""
    try:
        if task["kind"] == "hypothesis":
            lines = _route(tx, project, task) if role == "scientist" else []
        elif role == "scientist" and not _is_dispatched(task):
            lines = _design(tx, project, task)
        elif role == "scientist":
            lines = _with_researcher(task)
        else:
            lines = _work(tx, project, task)
    except Exception:  # noqa: BLE001 -- a hint never fails the command it follows
        return []
    return lines[:MOST]


class _Unsaid(Exception):
    """A step that cannot be told yet: git has not answered (next_steps then gives no line)."""


def _is_dispatched(task: dict) -> bool:
    """A task handed to a researcher: its holder is the researcher's session, not its creator."""
    return bool(task.get("holder")) and task["holder"] != task.get("creator")


def _with_researcher(task: dict) -> list[str]:
    who = task.get("holder") or "its researcher"
    if task["state"] in ("active", "open", "blocked"):
        return [f"{task['id']} is with {who}: its delivery comes to you as an item, so you may end your turn"]
    return []


# -- a researcher's task: run, import, evidence, test, deliver ---------------------------------------------------


def manifest_file(project, att: dict) -> str:
    """Where the result manifest of an attempt is read from, as rl run import-result takes it (@file): the run
    directory of a run on this machine or on a shared file system (the records say where rl planned it); for another
    host the place its fetch step puts the file in (rl compute steps)."""
    res = att.get("resource") or {}
    remote = res.get("kind") == "remote"
    run_dir = res.get("run_dir") or f"research/artifacts/{att['id']}"
    if not remote or res.get("connect") == "local":
        base = run_dir if str(run_dir).startswith("/") else f"{project.root}/{run_dir}"
    else:
        base = f"{project.research_root}/artifacts/{att['id']}"
    return f"@{base}/manifest.json"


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
    return [(r, a) for r in tx.all("Run", task_id=task["id"]) for a in tx.all("Attempt", run_id=r["id"])]


def _tested_at_head(tx: Tx, project, task: dict) -> tuple[bool | None, list[str]]:
    """(whether the task's tests pass at its worktree's HEAD, the tracked files changed there and not committed): None
    for a task that has no worktree or no test command; _Unsaid when git has not said where HEAD is."""
    from .tasks import test_command, test_state
    if not task.get("worktree") or not test_command(tx, task):
        return None, []
    head = gitops.head_known(project, task["id"])
    if not head:
        raise _Unsaid(f"git has not said where {task['id']}'s worktree is")  # no step, rather than a wrong one
    changed = gitops.dirty_known(project, task["id"]) or []
    return test_state(tx, project, task, head).outcome == "pass", changed


def _commit_and_test(tx: Tx, project, task: dict, passed: bool | None, changed: list[str],
                     merge: bool = True) -> list[str] | None:
    """The step before a delivery (or, for a design, before its review): commit what is to be tested, bring the mainline
    in (not for a design), test. None when the tests pass at the committed head (or none is asked)."""
    if passed is None or (passed and not changed):
        return None
    tid = task["id"]
    if changed:
        lead = f"commit what you changed ({', '.join(changed[:3])}{'…' if len(changed) > 3 else ''}), "
    elif task.get("tests"):
        lead = "commit what you changed since, "
    else:
        lead = "commit what is to be tested, "
    return [f"{lead}{'merge the mainline into your branch, ' if merge else ''}then rl task test {tid}"]


def _work(tx: Tx, project, task: dict) -> list[str]:
    tid, state = task["id"], task["state"]
    if state in TASK_DONE:
        return []
    if state == "delivered":
        return [f"{tid} is delivered: its scientist receives it, so you may end your turn"]
    if state == "blocked":
        return [f"{tid} is blocked ({task.get('block_reason') or 'a blocker'}): the answer comes as an item, so you "
                "may end your turn"]
    if state != "active":
        return []
    if task["kind"] == "execute":
        todo = _arms_to_register(tx, task)
        runs = _attempts(tx, task)
        prepared = [a for _, a in runs if a["execution_state"] == "prepared"]
        flying = [a for _, a in runs if executing(a)]
        if prepared:
            a = prepared[0]
            return [f"start {a['id']} with your own tool (rl has seen no submission of it), then rl run record "
                    f"--attempt {a['id']} --state running --source <tool>"]
        if flying:
            a = flying[0]
            return [f"{a['id']} is {attempt_status(a)}"
                    + (f" (and {len(flying) - 1} more)" if len(flying) > 1 else "")
                    + ": its end comes as an item, so you may end your turn meanwhile"]
        if todo:
            arm, seed = todo[0]
            return [f"register the next run ({len(todo)} arm/seed pair(s) of the sealed manifest are not registered): "
                    f"rl run register --task {tid} --request-id <unique> --arm {arm}"
                    + (f" --seed {seed}" if seed is not None else "") + " --minutes <expected>"]
        recorded = {t.get("attempt") for t in task.get("tests") or [] if t.get("attempt")}
        waiting = [a for r, a in runs if a["execution_state"] == "ended" and not settled(a, recorded, r)]
        if waiting:  # each is a job-ended item: the import command is its own
            return []
        if not tx.all("Evidence", task_id=tid):
            results = [x["id"] for r, a in runs for x in tx.all("Result", attempt_id=a["id"]) if x.get("usable")]
            if results:
                return [f"write the evidence (no direction, just the fact): rl evidence add --task {tid} --summary "
                        f"\"..\" --level <diagnostic|screening|exploratory|confirmatory> --results "
                        f"{','.join(results[:8])}" + ("…" if len(results) > 8 else "")]
    passed, changed = _tested_at_head(tx, project, task)
    step = _commit_and_test(tx, project, task, passed, changed)
    if step:
        return step
    return [f"deliver: rl task deliver {tid} --conclusion \"<one sentence, direction only>\" --limitations \"..\" "
            "[--outputs ..]"]


# -- a scientist's execute or preparation task, before it is handed out --------------------------------------------


def _design(tx: Tx, project, task: dict) -> list[str]:
    """An execute task the scientist designs (code, manifest, semantic tests), then tests, gets reviewed and
    dispatches; a preparation task of its own."""
    tid, state = task["id"], task["state"]
    if state in TASK_DONE or state == "delivered":
        return []
    if task["kind"] == "prep":
        passed, changed = _tested_at_head(tx, project, task)
        step = _commit_and_test(tx, project, task, passed, changed)
        return step or [f"its done check passes: rl task deliver {tid} --conclusion \"..\" --limitations \"..\" "
                        f"(or hand it to a researcher: rl task dispatch {tid} --note \"..\")"]
    exp = task_experiment(tx, tid)
    if exp is None:
        return []
    if not exp.get("manifest_path") or not exp.get("semantic_tests"):
        return [f"in {tid}'s worktree write the code, the manifest and the semantic tests, commit, then rl experiment "
                f"set {exp['id']} --manifest <path> --protected \"<path::symbol>,..\" --semantic-tests \"<command>\""]
    passed, changed = _tested_at_head(tx, project, task)
    step = _commit_and_test(tx, project, task, passed, changed, merge=False)
    if step:
        return step
    from .reviews import review_flags
    head = gitops.head_known(project, tid)
    if head and any(code == "unreviewed" for code, _ in review_flags(tx, tid, head, False, project)):
        return [f"have the design reviewed: rl review request {tid} (the reviewer reads the recorded test output)"]
    return [f"dispatch it: rl task dispatch {tid} --note \"<what the raw artifacts are for, what may be deleted>\""]


# -- a scientist's route: its stages, their experiments, its verdict --------------------------------------------


def _evidence_of(tx: Tx, hid: str) -> list[str]:
    """Valid evidence drawn in the tasks of the experiments that test a hypothesis."""
    out = []
    for e in tx.inc(hid, "tests"):
        for t in tx.inc(e["id"], "targets"):
            if t["label"] == "Task":
                out += [x["id"] for x in tx.all("Evidence", task_id=t["id"]) if x.get("validity") != "invalid"]
    return list(dict.fromkeys(out))


def _step_on(tx: Tx, project, hyp_task: dict, hid: str) -> list[str]:
    """What the scientist does on one undecided stage (or on the route itself when it has no stages)."""
    tid = hyp_task["id"]
    experiments = [tx.require(e["id"]) for e in tx.inc(hid, "tests") if e["label"] == "Experiment"]
    under = [tx.require(e["id"]) for e in tx.inc(tid, "part_of")]
    for t in under:  # an engineering task being worked on comes first: its test, its delivery, its researcher
        if t["kind"] == "prep" and t["state"] in ("open", "active", "blocked"):
            return next_steps(tx, project, t, "scientist")
    if not experiments:
        return [f"{hid} has no experiment yet: rl experiment add --title \"..\" --question \"..\" --hypotheses {hid} "
                "[--motivated-by D-x], or an engineering task first (rl task create --kind prep --title \"..\" "
                "--requirement \"..\" --done-check \"..\")"]
    kept, ended = [], []
    for exp in experiments:
        mine = [t for t in under if t["kind"] == "execute" and (task_experiment(tx, t["id"]) or {}).get("id") == exp["id"]]
        if not mine:
            return [f"{exp['id']} has no task yet: rl task create --kind execute --title \"..\" --experiment "
                    f"{exp['id']} --estimate \"..\""]
        for t in mine:
            (ended if t["state"] in TASK_DONE else kept).append(t)
    for t in kept:  # unfinished work first: a design to finish, a delivery to wait for
        if t["state"] == "delivered":
            continue  # the item that says so is the scientist's
        return next_steps(tx, project, t, "scientist")
    if not any(t["state"] == "accepted" for t in ended):
        return []
    drafts = [tx.require(e["id"], "Decision") for e in tx.inc(hid, "decides")]
    drafts = [d for d in drafts if d["state"] == "draft" and d["kind"] in ("verdict", "stop")]
    if drafts:
        d = drafts[-1]
        return [f"rl decide --final {d['id']} (a review first if you want one: rl review request {d['id']})"]
    evidence = _evidence_of(tx, hid)
    return [f"judge {hid}: rl decide --kind verdict --targets {hid} --status supported|challenged|inconclusive "
            f"--rationale \"..\" --supports|--challenges {','.join(evidence[:6]) or 'EV-x'} --did \"..\" --means \"..\""]


def _route(tx: Tx, project, task: dict) -> list[str]:
    tid, state = task["id"], task["state"]
    if state != "active":
        return []
    targets = [e["id"] for e in tx.out(tid, "targets") if e["label"] == "Hypothesis"]
    if not targets:
        return []
    undecided: list[str] = []
    for hid in dict.fromkeys(targets):
        for _, k in range_of(tx, hid):
            if k["id"] != hid and k["evidence_status"] == "untested" and k["disposition"] != "retired":
                undecided.append(k["id"])
        h = tx.require(hid, "Hypothesis")
        if h.get("kind") == STAGE and h["evidence_status"] == "untested" and h["disposition"] != "retired":
            undecided.insert(0, hid)
    if undecided:
        return _step_on(tx, project, task, undecided[0])
    routes = [h for h in dict.fromkeys(route_of(tx, t) or t for t in targets)]
    for r in routes:
        node = tx.require(r, "Hypothesis")
        decided = node["evidence_status"] != "untested" or node["disposition"] == "retired" \
            or last_final(tx, r) is not None
        if decided:
            continue
        if stages_of(tx, r):
            if route_idle(tx, r):
                return [IDLE_NEXT.format(route=r)]
            return []
        return _step_on(tx, project, task, r)  # a route with no stages is tested by experiments on itself
    return [f"every hypothesis of {tid} is decided: rl task deliver {tid} --conclusion \"<one sentence, direction "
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
    return next_steps(tx, project, task, actor.role) if task else []


# -- what a key command prints after its own result -------------------------------------------------------------


def _steps_of(store, tid: str, role: str) -> list[str]:
    """next_steps for a task as the records stand after the command wrote: what git has to say is asked first,
    outside the records' lock (gitops.warm)."""
    def scan(tx: Tx) -> list[str]:
        return next_steps(tx, store.project, tx.require(tid, "Task"), role)
    gitops.new_epoch()  # the command wrote since git was last asked
    gitops.warm(store, scan=scan)
    with store.read() as tx:
        return scan(tx)


def _task_of_experiment(tx: Tx, eid: str) -> str | None:
    found = [e["id"] for e in tx.inc(eid, "targets") if e["label"] == "Task"]
    return found[-1] if found else None


def _items_left(store, who: str) -> int:
    from . import inbox
    gitops.new_epoch()
    gitops.warm(store)
    with store.read() as tx:
        return len(inbox.work(inbox.for_recipient(tx, store.project.config, who)))


def after(store, actor, args, result: dict) -> list[str]:
    """The next-step lines a key command prints after its own result (design 2026-12-08, 2.2); [] for any other
    command, for a caller that is no session, and whenever the records cannot say."""
    try:
        return _after(store, actor, args, result)
    except Exception:  # noqa: BLE001 -- guidance never fails the command it follows
        return []


def _after(store, actor, args, result: dict) -> list[str]:
    if actor is None or actor.role in ("user", None) or not isinstance(result, dict) or result.get("duplicate"):
        return []
    role, command, action = actor.role, args.command, getattr(args, "action", None)
    if command == "task":
        tid = getattr(args, "id", None) or result.get("id")
        if action == "create" and getattr(args, "kind", None) == "hypothesis" and role == "coordinator":
            return [f"let its scientist start: rl task release {result.get('id')}"] if result.get("id") else []
        if action in ("claim", "dispatch", "deliver", "create") and tid and role in ("researcher", "scientist"):
            more = ["work of minutes may go to a subagent of your own: rl guide subagents"] \
                if action == "create" and getattr(args, "kind", None) == "prep" and role == "scientist" else []
            return _steps_of(store, tid, role) + more
        if action == "test" and result.get("passed") and tid and role in ("researcher", "scientist"):
            return _steps_of(store, tid, role)
        if action == "accept" and role == "scientist" and tid:
            with store.read() as tx:
                parent = next((e["id"] for e in tx.out(tid, "part_of")), None)
            return _steps_of(store, parent, "scientist") if parent else []
        return []
    if command == "experiment" and role == "scientist":
        eid = getattr(args, "id", None) or result.get("id")
        if action == "add" and eid:
            return [f"make its task: rl task create --kind execute --title \"..\" --experiment {eid} --estimate \"..\""]
        if action == "set" and eid:
            with store.read() as tx:
                tid = _task_of_experiment(tx, eid)
            return _steps_of(store, tid, "scientist") if tid else []
        return []
    if command == "evidence" and action == "add" and role == "researcher" and getattr(args, "task", None):
        # the deliverables are what is committed (raw files are not); the records cannot see what is meant to be kept
        return [f"commit what you deliver (checkpoints and other raw files stay out of Git), merge the mainline into "
                f"your branch, then rl task test {args.task}; after it passes, rl task deliver {args.task} "
                "--conclusion \"..\" --limitations \"..\" [--outputs ..]"]
    if command == "run" and role in ("researcher", "scientist"):
        return _after_run(store, role, args, result, action)
    if command == "decide" and getattr(args, "final", None) and role == "scientist":
        with store.read() as tx:
            d = tx.get(args.final, "Decision")
            tid = (d or {}).get("task_id")
        return _steps_of(store, tid, "scientist") if tid else []
    if (command, action) in (("review", "answer"), ("advise", "answer")):
        left = _items_left(store, actor.name)
        return [f"your answer is recorded and the author receives it; "
                + (f"{left} more item(s) wait on you: rl inbox" if left else "nothing else waits on you: you may end "
                                                                            "your turn")]
    return []


def _after_run(store, role: str, args, result: dict, action: str) -> list[str]:
    att_id = result.get("attempt") if action in ("register", "import-result") else getattr(args, "attempt", None)
    if not isinstance(att_id, str):
        return []
    with store.read() as tx:
        att = tx.get(att_id, "Attempt")
        run = tx.get(att["run_id"], "Run") if att else None
    if not att or not run:
        return []
    tid = run["task_id"]
    if action == "register":
        if run.get("purpose"):
            return []  # a test job: rl task test --record is its end
        remote = (att.get("resource") or {}).get("kind") == "remote"
        return ([f"stage, run and fetch it on {att['resource'].get('name')}: rl compute steps --attempt {att_id} "
                 "(rl guide remote-runs: what else to record)"]
                if remote else
                [f"nothing was started: start {att_id} with your own tool"]) + \
            [f"then record what you see: rl run record --attempt {att_id} --state running|ended [--outcome "
             "success|failed] --source <tool>"]
    if action == "record" and getattr(args, "state", None) == "ended":
        if run.get("purpose"):
            return []
        return [f"{att_id} ended: rl run import-result --attempt {att_id} --request-id <unique> --manifest "
                f"{manifest_file(store.project, att)} (a run that wrote no results: rl run handled {att_id} --note "
                "\"..\")"]
    if action == "import-result" and role == "researcher" and not run.get("purpose"):
        return _steps_of(store, tid, role)
    return []
