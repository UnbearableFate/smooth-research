"""The merge check asks git outside the store lock: facts about full commit ids are kept, the to-do readers warm
them first (design 2026-11-30 bugfix 010-012, 2.2)."""

from __future__ import annotations

import contextlib
import subprocess

import pytest
from conftest import git
from test_accept_merge import S, move_target, prep, route_of
from test_handoff import ok, types

from smooth_research import gitops
from smooth_research.store import Store


def _probe(args) -> bool:
    cmd = list(args[0]) if args else []
    return cmd[:2] == ["git", "merge-base"] or any(str(a).endswith("^{tree}") for a in cmd)


@pytest.fixture
def watched(monkeypatch):
    """Every merge-check probe git answers, and whether the store lock was held while it did."""
    held = [0]
    probes: list[bool] = []
    real_lock, real_run = Store._lock, subprocess.run

    @contextlib.contextmanager
    def lock(self, exclusive, timeout=None):
        with real_lock(self, exclusive, timeout):
            held[0] += 1
            try:
                yield
            finally:
                held[0] -= 1

    def run(*args, **kwargs):
        if _probe(args):
            probes.append(held[0] > 0)
        return real_run(*args, **kwargs)
    monkeypatch.setattr(Store, "_lock", lock)
    monkeypatch.setattr(subprocess, "run", run)
    return probes


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(gitops, "_known", {})
    monkeypatch.setattr(gitops, "_answered", {})
    monkeypatch.setitem(gitops.PERSIST, "on", True)


def _forget(project) -> None:
    gitops._known.clear()
    gitops._answered.clear()
    (project.project.state_dir / "git-facts.json").unlink(missing_ok=True)


def _flagged(project, rl) -> str:
    """T-0002 accepted with its merge flagged untested: the mainline moved since its delivery was tested."""
    prep(project, rl)
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "p", "--limitations", "none", who="researcher-T-0002"))
    move_target(project)
    ok(rl("task", "accept", "T-0002", who=S))
    with project.read() as tx:
        return tx.require("T-0002")["merge_commit"]


def test_status_pack_and_inbox_ask_git_only_outside_the_lock(project, rl, watched):
    _flagged(project, rl)
    _forget(project)
    watched.clear()
    ok(rl("status"))
    ok(rl("inbox", who=S))
    ok(rl("pack", who=S))
    assert watched and not any(watched)  # asked, and never under the lock
    assert "merge-check" in types(project, S)
    watched.clear()
    ok(rl("status"))
    assert watched == []  # kept: not asked again


@pytest.mark.parametrize("key", ["target_tip", "mainline"])  # (an older record names the tip of the mainline)
def test_a_pass_at_a_later_target_tip_that_holds_the_merge_settles_it(project, rl, watched, key):
    m = _flagged(project, rl)
    tip = move_target(project, "later.txt")
    assert git(route_of(project)[0], "merge-base", "--is-ancestor", m, tip) == ""
    with project.write() as tx:  # a result recorded while the merge target was at that very commit
        t = tx.require("T-0002")
        later = {**t["tests"][-1], "commit": tip, key: tip, "outcome": "pass", "at": "2099-01-01T00:00:00Z",
                 "by": S, **({"into": t["merge_into"]} if key == "target_tip" else {})}
        # (an older record has only the mainline: the acceptance it belongs to went into the mainline too)
        tx.update("T-0002", {"tests": [*t["tests"], later], **({"merge_into": None} if key == "mainline" else {})})
    _forget(project)
    watched.clear()
    ok(rl("status"))
    assert "merge-check" not in types(project, S)
    assert watched and not any(watched)
    assert any(k.startswith("contains ") for k in gitops._facts(project.project))


def test_a_pass_at_a_commit_with_the_same_tree_counts_and_its_tree_is_kept(project, rl, watched):
    m = _flagged(project, rl)
    root = route_of(project)[0]
    git(root, "commit", "-q", "--allow-empty", "-m", "same tree")
    same = git(root, "rev-parse", "HEAD")
    with project.write() as tx:
        t = tx.require("T-0002")
        rec = {**t["tests"][-1], "commit": same, "outcome": "pass", "at": "2099-01-01T00:00:00Z", "by": S}
        tx.update("T-0002", {"tests": [*t["tests"], rec]})
    _forget(project)
    watched.clear()
    ok(rl("status"))
    assert "merge-check" not in types(project, S)
    assert watched and not any(watched)
    facts = gitops._facts(project.project)
    assert facts[f"tree {m}"] == facts[f"tree {same}"]


def test_a_short_id_or_a_ref_is_asked_each_time_and_never_kept(project):
    head = git(project.project.root, "rev-parse", "HEAD")
    assert gitops.tree_of(project.project, "HEAD") == gitops.tree_of(project.project, head)
    assert gitops.contains(project.project, head[:12], "HEAD") is True
    assert set(gitops._facts(project.project)) == {f"tree {head}"}


def test_an_unreadable_facts_file_is_only_a_slower_reader(project):
    (project.project.state_dir / "git-facts.json").write_text("{not json")
    head = git(project.project.root, "rev-parse", "HEAD")
    assert gitops.tree_of(project.project, head)
    gitops._known.clear()
    assert f"tree {head}" in gitops._facts(project.project)


def test_read_only_writes_no_cache_and_a_negative_answer_is_not_kept(project, rl):
    _flagged(project, rl)
    _forget(project)
    ok(rl("--read-only", "status"))
    assert not (project.project.state_dir / "git-facts.json").exists()
    gitops.PERSIST["on"] = True  # (as the next command without --read-only sets it)
    head = git(route_of(project)[0], "rev-parse", "HEAD")
    first = git(route_of(project)[0], "rev-list", "--max-parents=0", "HEAD")
    assert gitops.contains(project.project, head, first) is False  # head is not in the first commit
    assert gitops.contains(project.project, first, head) is True
    kept = gitops._facts(project.project)
    assert f"contains {first} {head}" not in kept and f"contains {head} {first}" in kept  # key: tip, then commit


def test_what_git_cannot_say_in_the_warm_up_is_not_asked_again_under_the_lock(project, rl, watched):
    m = _flagged(project, rl)
    with project.write() as tx:  # a result at a commit this repository does not have
        t = tx.require("T-0002")
        rec = {**t["tests"][-1], "commit": "f" * 40, "outcome": "pass", "at": "2099-01-01T00:00:00Z", "by": S}
        tx.update("T-0002", {"tests": [*t["tests"], rec]})
    _forget(project)
    watched.clear()
    ok(rl("status"))
    assert watched and not any(watched)
    assert m
