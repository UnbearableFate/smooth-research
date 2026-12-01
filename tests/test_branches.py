"""Task branches and worktrees carry the project's identity (design 12-01, D2): a second project in the same
repository does not meet the first one's branches and directories; older projects keep their names."""

from __future__ import annotations

import flow
from conftest import PLAN, git

from smooth_research import gitops, research, snapshot
from smooth_research.project import find_project
from smooth_research.schema import SCHEMA_VERSION
from smooth_research.store import Store
from smooth_research.upgrade import build
from smooth_research.util import now_utc


def two_projects(tmp_path, monkeypatch):
    """Two projects in subdirectories of one repository."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    stores = []
    for name in ("a", "b"):
        root = repo / name
        root.mkdir()
        (root / "plan.md").write_text(PLAN, encoding="utf-8")
        monkeypatch.chdir(root)
        research.init_project(root, "plan.md", name)
        stores.append(Store(find_project(), "test"))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    return repo, stores


def test_the_same_task_id_in_two_projects_of_one_repository_gets_two_branches_and_two_directories(tmp_path, monkeypatch):
    repo, (a, b) = two_projects(tmp_path, monkeypatch)
    ids = []
    for store in (a, b):
        with store.read() as tx:
            ids.append(tx.meta()["project_id"])
    assert ids[0] != ids[1]
    made = [gitops.make_worktree(s.project, "T-0001") for s in (a, b)]
    assert [m[0] for m in made] == [f"sr/{ids[0]}/T-0001", f"sr/{ids[1]}/T-0001"]
    assert made[0][1] != made[1][1] and all(m[1].is_dir() for m in made)
    assert made[0][1] == repo.parent / "repo-worktrees" / ids[0] / "T-0001"
    # the session of a project works in the project's own subdirectory of its worktree
    assert gitops.checkout_in(a.project, "T-0001") == made[0][1] / "a"
    assert git(made[1][1], "rev-parse", "--abbrev-ref", "HEAD") == f"sr/{ids[1]}/T-0001"
    again = gitops.make_worktree(a.project, "T-0001")  # claimed once more: reused, not made again
    assert again == made[0]


def test_a_new_projects_claimed_task_records_its_branch_and_a_project_made_before_keeps_the_old_names(project, rl,
                                                                                                    tmp_path):
    flow.approved(project, rl)
    with project.read() as tx:
        pid, prefix = tx.meta()["project_id"], tx.meta()["branch_prefix"]
        task = tx.require("T-0001")
    assert prefix == f"sr/{pid}/"
    assert task["branch"] == f"sr/{pid}/T-0001" and task["worktree"].endswith(f"/{pid}/T-0001")
    assert gitops.worktree_path(project.project, "T-0001") == project.project.worktrees_dir / pid / "T-0001"
    # a project from before: no branch_prefix in its Meta, and the names it has always had
    old = tmp_path / "old"
    old.mkdir()
    git(old, "init", "-q", "-b", "main")
    (old / "plan.md").write_text(PLAN, encoding="utf-8")
    research.init_config(old)
    stamp = now_utc()
    Store.create(find_project(old), meta={"schema_version": SCHEMA_VERSION, "data_version": 0, "last_build": build(),
                                          "created_at": stamp, "updated_at": stamp, "title": "old",
                                          "project_id": "0123456789ab"})
    git(old, "add", "-A")
    git(old, "commit", "-qm", "init")
    project_old = find_project(old)
    assert gitops.branch_name(project_old, "T-0001") == "sr/T-0001"  # read from the records on first use
    branch, path = gitops.make_worktree(project_old, "T-0001")
    assert branch == "sr/T-0001" and path == project_old.worktrees_dir / "T-0001"


def test_a_project_restored_elsewhere_keeps_its_identity_and_finds_its_worktrees_there(project, rl, tmp_path):
    flow.approved(project, rl)
    with project.read() as tx:
        meta = tx.meta()
    out = flow.ok(rl("export", "--out", str(tmp_path / "snap")))
    assert "snapshot" in out
    elsewhere = tmp_path / "elsewhere" / "proj"
    said = flow.ok(rl("restore", str(tmp_path / "snap"), "--into", str(elsewhere)))
    assert "not supported" in said and "same project id" in said
    git(elsewhere, "init", "-q", "-b", "main")  # the user makes the repository the restored project works in
    git(elsewhere, "add", "-A")
    git(elsewhere, "commit", "-qm", "restored")
    restored = find_project(elsewhere)
    with Store(restored, "test").read() as tx:
        again = tx.meta()
        assert again["project_id"] == meta["project_id"] and again["branch_prefix"] == meta["branch_prefix"]
        task = tx.require("T-0001")
    # the stored absolute path is where the task was, not where the project is now: names come from the branch
    assert task["worktree"] != str(gitops.checkout_in(restored, "T-0001"))
    assert gitops.worktree_path(restored, "T-0001") == restored.worktrees_dir / meta["project_id"] / "T-0001"
    assert restored.worktrees_dir != project.project.worktrees_dir


def test_names_are_asked_of_the_records_only_once_per_process(project, rl, monkeypatch):
    flow.approved(project, rl)
    fresh = find_project(project.project.root)
    assert fresh.branch_prefix is None
    prefix = gitops.branch_prefix(fresh)
    assert prefix.startswith("sr/") and prefix.endswith("/") and fresh.branch_prefix == prefix
    monkeypatch.setattr(Store, "read", lambda *a, **k: (_ for _ in ()).throw(AssertionError("read again")))
    assert gitops.branch_name(fresh, "T-0001") == prefix + "T-0001"
