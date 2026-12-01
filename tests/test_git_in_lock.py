"""Nothing starts git while the records' lock is held in the commands that compute the to-do list (design 2026-12-01,
A4): rl inbox, rl pack, rl status and rl view. The git they need is asked first, outside the lock (gitops.warm,
gitops.probe), so a slow git never holds a writer up (a hook is killed after 30 s)."""

import flow
import gitspy
import pytest
from test_scans import grow

from smooth_research import gitops


@pytest.fixture
def busy(project, rl):
    """The project at a dispatched task, with merge checks owed, worktrees retained and a branch that lacks what its
    prerequisite merged."""
    flow.dispatched(project, rl)
    grow(project, 3)
    with project.write() as tx:  # a researcher's task whose prerequisite was accepted: is its branch behind the mainline?
        tx.create("Task", {"id": "T-0300", "title": "after", "kind": "execute", "state": "active", "revision": 2,
                           "creator": "scientist-H1", "holder": "researcher-T-0300",
                           "branch": gitops.branch_name(project.project, "T-0300"),
                           "worktree": str(gitops.worktree_path(project.project, "T-0300"))})
        tx.link("depends_on", "T-0300", "T-0010")  # the first grown task: accepted, with its merge commit
        tx.update("T-0010", {"outputs": [{"path": "research/work/T-0010/m.csv", "reusable": "metrics"},
                                         {"path": "figure data.csv"}]})  # what the researcher of T-0300 reads (review point 5)
        # a flag of an older record: it names its commit by twelve digits in its text, and no test record has that commit
        old = tx.require("T-0002")
        sha = gitops.mainline_tip(project.project)
        tx.update("T-0002", {"flags": [*(old.get("flags") or []), {
            "code": "untested", "text": f"no passing test of `make check` at {sha[:12]}",
            "at": "2026-11-20T00:00:00+00:00", "by": "cli"}]})
    return project


@pytest.mark.parametrize("command", [("inbox", "--for", "coordinator"), ("inbox", "--for", "scientist-H1"),
                                     ("pack", "--for", "coordinator"), ("pack", "--for", "scientist-H1"),
                                     ("pack", "--for", "researcher-T-0002"), ("pack", "--for", "researcher-T-0300"),
                                     ("status",), ("view",)])
def test_the_readers_of_the_todo_start_no_git_under_the_lock(busy, rl, command):
    code, _, err = rl(*command)  # the first run: the facts that outlast a command are kept
    assert code == 0, err
    with gitspy.git_in_lock() as started:
        code, _, err = rl(*command)
    assert code == 0, err
    assert started == [], f"git under the lock: {started[:5]}"


def test_the_merge_check_steps_are_still_written_from_what_git_said(busy, rl):
    code, out, _ = rl("inbox", "--for", "scientist-H1")
    assert code == 0 and "merge-check" in out
    assert "its worktree is" in out or "test a mainline commit" in out or "rl task test" in out


def test_the_pack_of_a_researcher_whose_prerequisite_has_outputs_names_them_by_commit_and_asks_git_nothing(busy, rl):
    code, out, err = rl("pack", "--for", "researcher-T-0300")
    assert code == 0, err
    assert "as delivered: git show " in out and ":research/work/T-0010/m.csv" in out
    assert "git show '" in out and ":figure data.csv'" in out  # a name with a space is one word
