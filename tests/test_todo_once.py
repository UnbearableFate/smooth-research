"""A command computes the to-do list once (design 2026-12-01, A3): a complete computation is kept with the version of
the records it read, and the readers that follow in the same command get it; records changed since are computed again;
a computation that still had git facts to ask outside the lock is not kept (it would be a partial answer)."""

import json

import flow
import pytest
from flow import ok
from test_accept_merge import R, S, move_mainline, prep
from test_git_in_lock import busy  # noqa: F401  (a project with merge checks owed and a branch behind)

from smooth_research import gitops, hooks, inbox


@pytest.fixture
def runs(monkeypatch):
    calls: list[int] = []
    real = inbox.Rules.run

    def run(self):
        calls.append(1)
        return real(self)
    monkeypatch.setattr(inbox.Rules, "run", run)
    return calls


COMMANDS = [("status",), ("inbox", "--for", "coordinator"), ("pack", "--for", "scientist-H1"),
            ("pack", "--for", "coordinator"), ("view",)]


@pytest.mark.parametrize("command", COMMANDS)
def test_a_command_computes_the_todo_at_most_twice_once_for_the_facts_git_must_be_asked(busy, rl, runs, command):
    """Twice at most: the pass that finds what git must be asked outside the lock, and the complete one every reader
    then shares. (It was two to eight times.)"""
    code, _, err = rl(*command)
    assert code == 0, err
    assert 1 <= len(runs) <= 2, len(runs)


@pytest.fixture
def owed(project, rl):
    """A task accepted onto a mainline that moved since its delivery: a real merge commit nobody tested, a merge check owed."""
    prep(project, rl)
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    move_mainline(project)
    assert "[untested]" in ok(rl("task", "accept", "T-0002", who=S))
    return project


@pytest.mark.parametrize("command", [*COMMANDS, ("inbox", "--for", "scientist-H1"), ("pack", "--for", "scientist-H1")])
def test_a_cold_command_asks_git_for_all_it_will_need_in_its_first_pass(owed, rl, runs, command):
    """With nothing known of git (the kept facts gone, a new process): the first pass collects what the merge check may
    need (the trees of the merge commit and of the commits tested, where the mainline and the worktree are), git is asked
    for all of it outside the lock, and the second pass is the complete one. (It was a pass per link of the chain.)"""
    (owed.project.state_dir / "git-facts.json").unlink(missing_ok=True)
    gitops._known.clear()
    runs.clear()
    code, out, err = rl(*command)
    assert code == 0, err
    assert 1 <= len(runs) <= 2, len(runs)
    if command == ("inbox", "--for", "scientist-H1"):
        assert "merge-check" in out and "rl task test T-0002" in out  # (the steps are written from what git said)


@pytest.mark.parametrize("command", COMMANDS)
def test_a_warm_command_keeps_what_never_changes_and_computes_at_most_twice_for_what_moves(owed, rl, runs, command):
    (owed.project.state_dir / "git-facts.json").unlink(missing_ok=True)
    gitops._known.clear()
    code, _, err = rl("status")  # the first command: the trees are asked, and kept for good
    assert code == 0, err
    kept = json.loads((owed.project.state_dir / "git-facts.json").read_text())
    assert any(k.startswith("tree ") for k in kept)
    runs.clear()
    code, _, err = rl(*command)  # the next: only where the mainline and the worktree are is asked again (they move)
    assert code == 0, err
    assert 1 <= len(runs) <= 2, len(runs)


def test_one_item_of_the_list_is_written_from_the_same_git_facts_as_the_list(owed, rl):
    import re
    (owed.project.state_dir / "git-facts.json").unlink(missing_ok=True)
    gitops._known.clear()
    code, listed, err = rl("inbox", "--for", S)
    assert code == 0, err
    n = re.search(r"^(\d+) merge-check", listed, re.M)[1]
    assert "git cannot say more here" not in listed
    (owed.project.state_dir / "git-facts.json").unlink(missing_ok=True)
    gitops._known.clear()
    code, one, err = rl("inbox", "--for", S, "--item", n)  # asks git outside the lock first, as the list does
    assert code == 0, err
    assert "git cannot say more here" not in one and "rl task test T-0002" in one


def test_with_nothing_for_git_to_say_the_computation_is_one(project, rl, runs):
    flow.approved(project, rl)
    runs.clear()
    for command in COMMANDS:
        runs.clear()
        code, _, err = rl(*command)
        assert code == 0, err
        assert len(runs) == 1, (command, len(runs))


def test_the_last_complete_computation_serves_the_next_reader_until_the_records_change(project, rl, runs):
    flow.approved(project, rl)
    gitops.new_epoch()
    runs.clear()
    for _ in range(3):
        with project.read() as tx:
            inbox.all_items(tx, project.project.config)
    assert len(runs) == 1  # the same version of the records, the same epoch
    rl("phase", "create", "--title", "Phase 2", who="coordinator")  # a write: a new version
    with project.read() as tx:
        inbox.all_items(tx, project.project.config)
    assert len(runs) == 2
    gitops.new_epoch()  # what may have changed since is learnt again
    with project.read() as tx:
        inbox.all_items(tx, project.project.config)
    assert len(runs) == 3


def test_a_write_transaction_reads_what_it_has_not_committed_and_keeps_nothing(project, rl, runs):
    flow.approved(project, rl)
    gitops.new_epoch()
    runs.clear()
    with project.write() as tx:
        inbox.all_items(tx, project.project.config)
        inbox.all_items(tx, project.project.config)
    assert len(runs) == 2
    with project.read() as tx:
        inbox.all_items(tx, project.project.config)
    with project.read() as tx:
        inbox.all_items(tx, project.project.config)
    assert len(runs) == 3  # the first read computed, the second was kept


def test_a_computation_that_left_git_facts_to_ask_is_not_kept(busy, rl, runs):
    gitops.new_epoch()
    runs.clear()
    wanted: dict = {}
    token = gitops._DEFER.set(wanted)  # warm's first pass: what git must say is collected, not asked
    try:
        with busy.read() as tx:
            first = inbox.all_items(tx, busy.project.config)
    finally:
        gitops._DEFER.reset(token)
    assert wanted and len(runs) == 1
    with busy.read() as tx:  # not the partial answer from before: computed again (nothing is asked under the lock)
        second = inbox.all_items(tx, busy.project.config)
    assert len(runs) == 2 and [i.key() for i in first] == [i.key() for i in second]


def test_the_stop_hook_computes_once_or_twice_too(busy, runs, monkeypatch):
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", "researcher-T-0002")
    with busy.write() as tx:
        tx.create("Session", {"id": "S-0001", "name": "researcher-T-0002", "role": "researcher",
                              "subject": "T-0002", "host": "claude", "status": "open", "told": {}})
    gitops.new_epoch()
    runs.clear()
    out = hooks.stop("claude", json.dumps({"cwd": str(busy.project.root)}))
    assert out.get("decision") == "block" and 1 <= len(runs) <= 2
