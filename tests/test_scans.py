"""The scans a to-do computation, a pack and a page make do not grow with the number of tasks and records (design
2026-12-01, A5, A6): counted, not timed (tests/scans.py)."""

import flow
import pytest
import scans

from smooth_research import cli, gitops, inbox, pack, page
from smooth_research.roles import parse


def grow(store, units: int, first: int = 10) -> None:
    """units more of each of three tasks, with what each leaves: an accepted execute task under T-0001 whose acceptance
    owes a merge check; an accepted one that owes nothing, with a retained worktree nothing was read from (its
    cleanup is reported); a hypothesis task of its own past its envelope lines, with an execute task under it that
    holds the usage and a drafted verdict. Each has a run with an ended attempt, its result, a usage record covering
    it and the event of that usage."""
    with store.write() as tx:
        for n in range(first, first + 4 * units, 4):
            for k, kind in enumerate(("execute", "clean", "hypothesis")):
                tid, run, att = f"T-{n + k:04d}", f"RUN-{n + k:04d}", f"ATT-{n + k:04d}-1"
                res, usage, sha = f"RES-{n + k:04d}", f"U-{n + k:04d}", f"{n + k:040x}"
                owed = {"code": "untested", "text": "nobody tested the merge commit", "at": "2026-12-01T00:00:00+00:00",
                        "by": "cli", "about": {"kind": "merge", "commit": sha}}
                if kind in ("execute", "clean"):
                    tx.create("Task", {"id": tid, "title": f"unit {n}", "kind": "execute", "state": "accepted",
                                       "revision": 3, "creator": "scientist-H1", "holder": f"researcher-{tid}",
                                       "branch": gitops.branch_name(store.project, tid),
                                       "worktree": str(gitops.worktree_path(store.project, tid)), "delivered_commit": sha,
                                       "merge_commit": sha, "merge_state": "merged",
                                       "flags": [owed] if kind == "execute" else [],
                                       "delivered_at": "2026-12-01T00:00:00+00:00"})
                    tx.link("part_of", tid, "T-0001")
                    gitops.worktree_path(store.project, tid).mkdir(parents=True, exist_ok=True)
                    who = f"researcher-{tid}"
                else:
                    tx.create("Task", {"id": tid, "title": f"hypothesis task {n}", "kind": "hypothesis",
                                       "state": "active", "revision": 2, "creator": "coordinator",
                                       "holder": f"scientist-H{n}", "scientist_session": f"scientist-H{n}",
                                       "envelope": "about 1 cpu·h"})
                    who = f"scientist-H{n}"
                    tid_run = f"T-{n + 200:04d}"  # its execute task, which holds the usage the envelope counts
                    tx.create("Task", {"id": tid_run, "title": f"under {tid}", "kind": "execute", "state": "active",
                                       "revision": 2, "creator": who, "holder": f"researcher-{tid_run}"})
                    tx.link("part_of", tid_run, tid)
                    tid = tid_run
                tx.create("Run", {"id": run, "task_id": tid, "category": "evidence", "request_id": f"rq{n}{k}",
                                  "spec": {"arm": "a"}, "spec_digest": "d", "attempt_count": 1, "code_commit": sha})
                tx.link("of_task", run, tid)
                tx.create("Attempt", {"id": att, "run_id": run, "index": 1, "execution_state": "ended",
                                      "resource": {"kind": "remote", "name": "cluster"},
                                      "outcome": "success", "result_status": "complete", "submitted_by": who,
                                      "closed_at": "2026-12-01T00:00:00+00:00", "handled_at": "2026-12-01T00:00:00+00:00",
                                      "disposed_at": "2026-12-01T00:00:00+00:00", "last_record_id": f"OBS-{n}"})
                tx.link("of_run", att, run)
                tx.create("Result", {"id": res, "attempt_id": att, "request_id": f"rs{n}{k}", "revision": 1,
                                     "status": "complete", "manifest": {}, "manifest_digest": "m", "usable": True})
                tx.create("Usage", {"id": usage, "accounting_ref": f"acc{n}{k}", "quantity": 0.9, "unit": "cpu·h",
                                    "resource_type": "cpu", "basis": "reported", "revision": 1, "content_digest": "c"})
                tx.link("covers", usage, att)
                tx.event("run.usage", usage, f"{usage} 0.9 cpu·h")
                tx.event("task.test-source", tid, f"{att}: mismatch: nothing")  # a source check once refuted a result
                if kind == "hypothesis":  # its verdict is drafted: waits for the conclusion review
                    tx.create("Decision", {"id": f"D-{n:04d}", "kind": "verdict", "state": "draft", "rationale": "r",
                                           "task_id": f"T-{n + 2:04d}", "author": who})


def stopped(store, units: int, first: int = 400) -> None:
    """units more tasks that were cancelled and whose researcher sessions are still open (C4: each is told once to stop,
    and is no work): the rule that tells them asks what else each session holds."""
    with store.write() as tx:
        for n in range(first, first + units):
            tid, who = f"T-{n:04d}", f"researcher-T-{n:04d}"
            tx.create("Task", {"id": tid, "title": f"stopped {n}", "kind": "execute", "state": "cancelled", "revision": 3,
                               "creator": "scientist-H1", "holder": who, "cancel_reason": "not needed"})
            tx.create("Session", {"id": tx.next_id("Session"), "name": who, "role": "researcher", "subject": tid,
                                  "host": "claude", "entry": "claude:x", "status": "open", "cwd": "."})


def entry_points(store, rl):
    """The computations the guard watches, each as a function of the store."""
    return {
        "todo": lambda: _read(store, lambda tx: inbox.all_items(tx, store.project.config)),
        "pack": lambda: pack.build(store, parse("scientist-H1")),
        "coordinator pack": lambda: pack.build(store, parse("coordinator")),
        "page": lambda: page.collect(store),
        "status": lambda: cli.status_lines(store),  # lists the sessions whose work ended: each asks what else it holds
    }


def _read(store, fn):
    with store.read() as tx:
        return fn(tx)


@pytest.fixture
def grown(project, rl):
    flow.dispatched(project, rl)
    return project


def measure(store, rl, units: int) -> dict[str, dict]:
    out = {}
    for name, run in entry_points(store, rl).items():
        run()  # the first call may warm caches (git facts): the counted one is the second
        with scans.counting() as found:
            run()
        out[name] = dict(found)
    return out


def test_the_scans_of_the_todo_pack_and_page_do_not_grow_with_tasks_and_records(grown, rl):
    grow(grown, 3)
    stopped(grown, 3)
    small = measure(grown, rl, 3)
    grow(grown, 3, first=60)  # twice the tasks, results and usage
    stopped(grown, 3, first=460)  # and twice the cancelled tasks whose sessions are still open
    large = measure(grown, rl, 6)
    grew = {name: {k: (small[name].get(k, 0), large[name].get(k, 0)) for k in {*small[name], *large[name]}
                   if small[name].get(k, 0) != large[name].get(k, 0)} for name in small}
    assert not any(grew.values()), grew  # entry point -> (label, how) -> (scans at N, scans at 2N)


def count_queries(store) -> int:
    """Every query one computation of the to-do list makes (not the kept one: the rules run)."""
    with scans.queries() as count:
        _read(store, lambda tx: inbox.Rules(tx, store.project.config).run())
    return count[0]


def test_the_queries_of_the_todo_grow_with_the_records_not_with_tasks_times_usage_events(grown, rl):
    """Hypothesis tasks that cross lines of their envelopes replay the usage events; each event is read once for the
    pass, not once per task: twice the units cost about twice the queries (a replay per task cost four times as much at each
    doubling, and no scan of a label shows it: every read is by an id)."""
    grow(grown, 3)
    small = count_queries(grown)
    grow(grown, 3, first=60)
    large = count_queries(grown)
    grow(grown, 6, first=120)
    larger = count_queries(grown)
    assert large <= 2.4 * small and larger <= 2.4 * large, (small, large, larger)
