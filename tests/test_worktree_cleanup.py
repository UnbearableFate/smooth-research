"""After acceptance (design 2026-11-30, 007/009 2.3; llm-opt bugfix design 1.3): rl never removes a worktree; the
accept and the merge check's test say what the records still need there, or how to remove it; rl doctor lists
the ones left; a session of an ended task whose worktree is gone opens in the project root, in a new conversation;
the submodules of a worktree are a next step, never initialized under the records' lock."""

from __future__ import annotations

import subprocess

import flow
import pytest
from conftest import git
from test_handoff import commit_in, ok, released, types
from test_watch import fake, opened  # noqa: F401  (the fixture)

from smooth_research import gitops, sessions
from smooth_research.util import RLError

S = "scientist-H1"
R = "researcher-T-0002"


def prep(project, rl, check="true") -> None:
    released(project, rl)
    ok(rl("task", "create", "--kind", "prep", "--title", "p", "--requirement", "r", "--done-check", check, who=S))
    ok(rl("task", "dispatch", "T-0002", who=S))
    commit_in(project, "T-0002")


def test_an_accept_with_nothing_left_gives_the_remove_command_and_removes_nothing(project, rl):
    prep(project, rl)
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    out = ok(rl("task", "accept", "T-0002", who=S))
    path = gitops.worktree_path(project.project, "T-0002")
    assert f"git worktree remove {path}" in out and "no --force" in out
    branch = gitops.branch_name(project.project, "T-0002")
    assert "no session or background process" in out and f"{branch} stays" in out
    assert path.is_dir() and git(project.project.root, "rev-parse", "--verify", branch)
    assert "rm -rf" not in out and "prune" not in out
    doctor = ok(rl("doctor"))
    assert "worktrees of accepted tasks still there (1)" in doctor and f"git worktree remove {path}" in doctor


def test_a_merge_check_holds_the_worktree_until_its_test_passes(project, rl):
    prep(project, rl)
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))  # untested
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert "keep T-0002's worktree" in out and "merge" in out and "git worktree remove" not in out
    assert "merge-check" in types(project, S)
    out = ok(rl("task", "test", "T-0002", who=S))
    assert "the merge check of T-0002 is done" in out and "git worktree remove" in out
    assert "merge-check" not in types(project, S)


def test_a_failing_merge_check_gives_no_remove_command(project, rl):
    prep(project, rl, check="test -f must-exist.txt")
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who=R))
    ok(rl("task", "accept", "T-0002", who=S))
    code, out, err = rl("task", "test", "T-0002", who=S)
    assert "git worktree remove" not in out + err
    assert "merge-failed" in types(project, S)


def test_a_task_not_accepted_gets_no_cleanup_hint(project, rl):
    prep(project, rl)
    out = ok(rl("task", "test", "T-0002", who=R))
    assert "git worktree remove" not in out and "keep T-0002" not in out


def test_an_ended_tasks_session_opens_in_the_project_root_in_a_new_conversation(project, rl, fake):  # noqa: F811
    flow.approved(project, rl)
    first = opened(project)[S]
    assert sessions.close(project, S, "test", force=True)
    path = gitops.worktree_path(project.project, "T-0001")
    git(project.project.root, "worktree", "remove", "--force", str(path))  # its acceptor removed it
    with project.write() as tx:
        tx.update("T-0001", {"state": "accepted"})
        tx.update(first["id"], {"host_session_id": "old-conversation"})
    with project.read() as tx:
        where, why = sessions.place(project, tx, S)
    assert where == str(project.project.root) and "working from the project root" in why
    out = sessions.open_session(project, S, [])
    assert "opened" in out
    again = opened(project)[S]
    assert again["cwd"] == str(project.project.root)
    [start] = [c for c in fake.calls if c[:2] == ("agent", "start")][-1:]
    assert "old-conversation" not in start and "--resume" not in start
    pack = ok(rl("pack", who=S))
    assert "(missing; its session works from the project root)" in pack


def test_a_task_in_work_whose_worktree_is_gone_is_still_refused_with_the_way_back(project, rl):
    released(project, rl)
    path = gitops.worktree_path(project.project, "T-0001")
    git(project.project.root, "worktree", "remove", "--force", str(path))
    with project.read() as tx, pytest.raises(RLError) as err:
        sessions.place(project, tx, S)
    assert err.value.code == "NOT_FOUND" and f"git worktree add {path}" in err.value.message


def _with_submodule(project) -> str:
    """A local repository added to the project as the submodule vendor/lib, committed on the mainline."""
    lib = project.project.root.parent / "lib-repo"
    lib.mkdir()
    git(lib, "init", "-q")
    (lib / "x.py").write_text("X = 1\n")
    git(lib, "add", "-A")
    git(lib, "commit", "-qm", "lib")
    subprocess.run(["git", "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "vendor/lib"],
                   cwd=gitops.top(project.project), check=True, capture_output=True)
    git(project.project.root, "commit", "-qm", "add vendor/lib")
    return str(lib)


def test_a_worktree_without_its_submodules_gets_the_init_step_as_next(project, rl):
    _with_submodule(project)
    released(project, rl)
    out = ok(rl("task", "create", "--kind", "prep", "--title", "p", "--requirement", "r", "--done-check", "true",
                who=S))
    path = gitops.worktree_path(project.project, "T-0002")
    assert f"git -C {path} submodule update --init --recursive" in out and "vendor/lib" in out
    assert not (path / "vendor" / "lib" / "x.py").exists()  # rl did not initialize it
    subprocess.run(["git", "-c", "protocol.file.allow=always", "-C", str(path), "submodule", "update", "--init",
                    "--recursive"], check=True, capture_output=True)
    out = ok(rl("task", "dispatch", "T-0002", who=S))
    assert "submodule update" not in out


# -- the role cards (007 design 1.3, 009 design 2.3, bugfix design 1.3) --------------------------------------------


def test_the_cards_say_what_to_test_before_review_merge_and_clean_up():
    import argparse

    from smooth_research import cards
    from smooth_research.cli import build_parser
    sci = " ".join(cards.SCIENTIST.split())
    # the run and skip counts are read from the test record in the reviewer's pack now (design 2026-12-07, 5.3)
    assert "manifest's test arms" in sci and "review request" in sci and "30 minutes" in sci and "merge-check" in sci
    assert "deselected" not in sci and "2 of 581" not in sci
    rev = " ".join(cards.REVIEWER.split())
    assert "test records in your pack" in rev and "a method finding" in rev and "counts in the review request" not in rev
    res = " ".join(cards.RESEARCHER.split())
    assert "merge the mainline into the branch" in res and "Delivery and acceptance run no test" in res
    coord = " ".join(cards.COORDINATOR.split())
    assert "how to clean up the worktree" in coord  # the acceptance output says it (worktree_hint)
    p = build_parser()
    sub = next(a for a in p._actions if isinstance(a, argparse._SubParsersAction)).choices["experiment"]
    sset = next(a for a in sub._actions if isinstance(a, argparse._SubParsersAction)).choices["set"]
    text = " ".join(sset.format_help().split())
    assert "manifest's own test arms belong here" in text
