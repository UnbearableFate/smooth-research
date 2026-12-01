"""The project's GitHub repository once the user has approved the tree (design 12-01, 18.17): the coordinator's item
names rl compute repo while it is due; the command makes a private repository with gh, adds it as origin and pushes
the branch; what it cannot do is a warning for the user, never an error, and the research goes on."""

import json
import os
import shutil
from pathlib import Path

import yaml

import flow
from conftest import PLAN, git
from flow import ok

from smooth_research import research
from smooth_research.project import find_project
from smooth_research.store import Store

C = "coordinator"

GH = """#!/bin/sh
# a gh for tests: gh repo create NAME --private --source DIR --remote REMOTE makes a bare repository next to the
# test and adds it as the remote; every call is logged
echo "$@" >> "$FAKE_GH_ROOT/calls"
[ -n "$FAKE_GH_FAIL" ] && { echo "$FAKE_GH_FAIL" >&2; exit 1; }
[ "$1 $2" = "repo create" ] || exit 2
name=$3; shift 3
while [ $# -gt 0 ]; do
  case "$1" in --source) src=$2; shift 2;; --remote) remote=$2; shift 2;; *) shift;; esac
done
git init -q --bare "$FAKE_GH_ROOT/$name.git" && git -C "$src" remote add "$remote" "$FAKE_GH_ROOT/$name.git"
"""


def with_gh(tmp_path, monkeypatch) -> Path:
    """A gh on PATH; the directory its repositories and its call log are in."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "gh").write_text(GH)
    (bin_ / "gh").chmod(0o755)
    hub = tmp_path / "hub"
    hub.mkdir()
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_ROOT", str(hub))
    monkeypatch.delenv("FAKE_GH_FAIL", raising=False)
    return hub


def without_gh(monkeypatch) -> None:
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: None if name == "gh" else real(name, *a, **k))


def calls(hub: Path) -> list[str]:
    log = hub / "calls"
    return log.read_text().splitlines() if log.exists() else []


def repository(project, value: str) -> None:
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config.setdefault("compute", {})["repository"] = value
    path.write_text(yaml.safe_dump(config, sort_keys=False))


def coordinators_item(project):
    store = Store(find_project(), "test")  # the configuration as it is now
    [item] = [i for i in flow.items(store, C) if i.type == "tree-recorded"]
    return item


def events(project, kind: str) -> list[str]:
    with project.read() as tx:
        return [e["summary"] for e in tx.all("Event") if e["type"] == kind]


def test_the_item_after_the_approval_names_the_repository_until_something_says_it_was_tried(project, rl, tmp_path,
                                                                                            monkeypatch):
    with_gh(tmp_path, monkeypatch)
    flow.tree(project, rl)
    item = coordinators_item(project)
    assert item.cmd.startswith("rl compute repo; rl task create") and "GitHub repository" in item.ask
    ok(rl("compute", "repo", who=C))
    item = coordinators_item(project)
    assert "repo" not in item.cmd.split(";")[0] and "GitHub" not in item.ask
    assert item.cmd.startswith("rl task create")  # the item itself stays until a task is made


def test_with_none_the_item_never_names_the_repository(project, rl):
    repository(project, "none")
    flow.tree(project, rl)
    assert coordinators_item(project).cmd.startswith("rl task create")


def test_the_repository_is_private_named_after_the_project_directory_and_the_branch_is_pushed(project, rl, tmp_path,
                                                                                              monkeypatch):
    hub = with_gh(tmp_path, monkeypatch)
    flow.tree(project, rl)
    root = project.project.root
    out = json.loads(ok(rl("--json", "compute", "repo", who=C)))
    assert out["created"] is True and out["warnings"] == [] and "next" not in out
    assert len(calls(hub)) == 1 and calls(hub)[0].startswith(f"repo create {root.name} --private --source ")
    assert git(root, "remote", "get-url", "origin") == str(hub / f"{root.name}.git")
    assert git(hub / f"{root.name}.git", "rev-parse", "main") == git(root, "rev-parse", "HEAD")  # pushed
    assert git(root, "rev-parse", "--abbrev-ref", "main@{upstream}") == "origin/main"
    assert len(events(project, "compute.repository")) == 1 and len(events(project, "compute.push")) == 1


def test_a_second_run_leaves_what_is_there_as_it_is(project, rl, tmp_path, monkeypatch):
    hub = with_gh(tmp_path, monkeypatch)
    flow.tree(project, rl)
    ok(rl("compute", "repo", who=C))
    out = json.loads(ok(rl("--json", "compute", "repo", who=C)))
    assert out["created"] is False and out["warnings"] == [] and "already" in out["summary"]
    assert len(calls(hub)) == 1  # gh was asked once
    assert len(events(project, "compute.repository")) == 2 and "none created" in events(project, "compute.repository")[1]


def test_no_gh_is_a_warning_for_the_user_and_the_research_goes_on(project, rl, monkeypatch):
    without_gh(monkeypatch)
    flow.tree(project, rl)
    code, out, err = rl("compute", "repo", who=C)
    assert code == 0 and err == ""
    assert "warning: no git remote 'origin' and gh is not on PATH" in out and "git remote add origin <URL>" in out
    assert "next: tell the user what the warning says (it is theirs to handle); the research goes on" in out
    assert git(project.project.root, "remote") == ""  # nothing was made
    [event] = events(project, "compute.repository")
    assert "none created" in event and "gh is not on PATH" in event
    # nothing is held back by it: the item asks no more for the repository, and the task can be made and released
    assert coordinators_item(project).cmd.startswith("rl task create")
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--reason", "the only one",
          who=C))
    ok(rl("task", "release", "T-0001", who=C))


def test_a_gh_that_fails_is_a_warning_too(project, rl, tmp_path, monkeypatch):
    hub = with_gh(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_GH_FAIL", "GraphQL: Name already exists on this account")
    flow.tree(project, rl)
    code, out, err = rl("compute", "repo", who=C)
    root = project.project.root
    assert code == 0 and f"warning: gh repo create {root.name} --private failed" in out
    assert "Name already exists" in out and "then rl compute repo" in out
    assert git(root, "remote") == "" and len(calls(hub)) == 1
    assert "none created" in events(project, "compute.repository")[0]


def test_none_and_a_remote_that_is_there_create_nothing(project, rl, tmp_path, monkeypatch):
    hub = with_gh(tmp_path, monkeypatch)
    flow.tree(project, rl)
    repository(project, "none")
    code, out, _ = rl("compute", "repo", who=C)
    assert code == 0 and "compute.repository is none" in out and "warning" not in out
    repository(project, "github-private")
    git(project.project.root, "remote", "add", "origin", str(tmp_path / "mine.git"))
    code, out, _ = rl("compute", "repo", who=C)
    assert code == 0 and f"git remote origin is already {tmp_path / 'mine.git'}" in out and "warning" not in out
    assert calls(hub) == []


def test_a_project_that_is_part_of_a_larger_repository_gets_none_made_for_it(rl, tmp_path, monkeypatch):
    hub = with_gh(tmp_path, monkeypatch)
    outer = tmp_path / "outer"
    study = outer / "study"
    study.mkdir(parents=True)
    git(outer, "init", "-q", "-b", "main")
    (study / "plan.md").write_text(PLAN, encoding="utf-8")
    monkeypatch.chdir(study)
    research.init_project(study, "plan.md", "toy")
    git(outer, "add", "-A")
    git(outer, "commit", "-qm", "init")
    code, out, _ = rl("compute", "repo", who=C)
    assert code == 0 and "warning: no git remote 'origin': the project is a part of the repository" in out
    assert "git remote add origin <URL>" in out and calls(hub) == []
