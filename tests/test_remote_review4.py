"""Review point 4 (remote runs and staging): a manual use of a stage has a name of its own; two projects that start from the
same commit share one stage; a local executor's request key carries the project's id; the wrapper's source check sees
what a submodule holds as the local one does; a group of removals fails as each script fails, and stops without the lock."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import flow
from conftest import git
from flow import ok
from test_staging import R, configure, placed, register, scripts, sh, shared, stage, wrapped  # noqa: F401

from smooth_research import compute
from smooth_research.project import Resource

SHA = "c" * 40


# -- a manual use of a stage -----------------------------------------------------------------------------------------------


def test_two_manual_stagings_of_one_commit_each_note_a_use_of_their_own(project, rl, shared):
    store, ws = shared
    head = flow.head(project, "T-0002")
    steps = ok(rl("compute", "steps", "shared", "--commit", head, who=R))
    [script] = scripts(steps)
    assert "<ATT>" not in script  # not a placeholder that every manual use would share
    first, second = sh(script), sh(script)
    assert first.returncode == 0 and second.returncode == 0, (first.stderr, second.stderr)
    users = Path(f"{ws}/src/{head}.users")
    names = sorted(os.listdir(users))
    assert len(names) == 2 and all(n.startswith("manual-") for n in names)
    release = [line for line in first.stdout.splitlines() if "released by" in line][0].split("released by ")[1].rstrip(")")
    done = subprocess.run(["sh", "-c", release], capture_output=True, text=True)
    assert done.returncode == 0 and len(os.listdir(users)) == 1  # the printed release is a command, and it is its own use


# -- two independent clones on one workspace -----------------------------------------------------------------------------


def test_two_clones_of_one_commit_share_the_stage_on_a_shared_workspace(project, rl, shared, tmp_path):
    store, ws = shared
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    src = Path(placed(project, a)["source"])
    # another project, another repository, the same commit: the stage the first made is judged by what is in it
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(project.project.root), str(other)], check=True, capture_output=True)
    sha = placed(project, a)["source"].rsplit("/", 1)[1]
    script = scripts(compute.stage_script({"source": str(src), "repo": str(other)}, sha, "manual-from-the-other-clone"))
    del script
    where = {"source": str(src), "repo": str(other)}
    done = sh(compute.stage_script(where, sha, "other-project-ATT"))
    assert done.returncode == 0, done.stderr
    assert sorted(os.listdir(Path(f"{src}.users"))) == sorted([placed(project, a)["claim"], "other-project-ATT"])


# -- a local executor's request key --------------------------------------------------------------------------------------


def test_the_request_key_of_a_job_on_this_machine_carries_the_project_id_like_any_other(project, rl, monkeypatch):
    import yaml
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": "here", "resources": {"here": {"kind": "local", "jobs": "mcp:pbs"}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    flow.dispatched(project, rl)
    wt = flow.worktree(project, "T-0002")
    monkeypatch.chdir(wt)  # the researcher works in its worktree
    out = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "k1", "--trial", "--resource",
                           "here", "--minutes", "5", who=R)))
    att = out["attempt"]
    rec = placed(project, att)
    with project.read() as tx:
        namespace = tx.require(att, "Attempt")["namespace"]
    assert namespace and rec["key"] == f"sr:{namespace}:{att}"  # kept with the placement, not worked out again
    assert f"request key sr:{namespace}:{att}" in ok(rl("compute", "steps", "--attempt", att, who=R))
    res = Resource(name="here", kind="local", jobs="mcp:pbs")  # another project's attempt, numbered alike
    other = compute.locations(project.project, res, "a" * 40, att, namespace="d3ab715f00bd")
    old = compute.locations(project.project, res, "a" * 40, att, namespace=None)
    assert other["key"] == f"sr:d3ab715f00bd:{att}" != rec["key"]
    assert old["key"] == f"sr:{att}"  # an attempt of the older rule keeps its key


# -- what the wrapper's source check sees of submodules ------------------------------------------------------------------


def make_repo(tmp_path, *, submodule: str = "evaluation", init: bool = True) -> Path:
    sub = tmp_path / "evalrepo"
    sub.mkdir()
    git(sub, "init", "-q", "-b", "main")
    (sub / "README").write_text("evaluation\n")
    git(sub, "add", "-A")
    git(sub, "commit", "-qm", "init")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "plan.md").write_text("plan\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    subprocess.run(["git", "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), submodule], cwd=repo,
                   check=True, capture_output=True)
    git(repo, "commit", "-qm", "the submodule")
    if not init:  # a new worktree begins so: the folder of the submodule is empty
        subprocess.run(["git", "submodule", "deinit", "-q", "-f", submodule], cwd=repo, check=True, capture_output=True)
        (repo / submodule).mkdir(exist_ok=True)
    return repo


def source_check(repo: Path, untracked: str) -> str:
    """What the wrapper's sc() prints for the repository (the code of SOURCE_CHECK, run by sh)."""
    sha = git(repo, "rev-parse", "HEAD")
    script = f"src={repo}; sha={sha}; untracked={untracked}\n{compute.SOURCE_CHECK}\nsc\n"
    done = subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_a_log_a_run_wrote_in_a_checked_out_submodule_is_not_a_change_for_an_experiment_but_is_for_a_test(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "evaluation" / "run.log").write_text("log\n")
    assert source_check(repo, "--untracked-files=no") == "ok"  # an experiment: tracked files only
    assert source_check(repo, "--untracked-files=all").startswith("mismatch")  # a test: every file no commit holds
    (repo / "evaluation" / "README").write_text("changed\n")  # a tracked file of the submodule changed: code
    assert source_check(repo, "--untracked-files=no").startswith("mismatch")


def test_a_script_in_a_submodule_that_is_not_checked_out_counts_for_a_test_and_an_empty_folder_does_not(tmp_path):
    repo = make_repo(tmp_path, init=False)
    assert source_check(repo, "--untracked-files=all") == "ok"  # the empty folder a new worktree begins with
    (repo / "evaluation" / "smoke.sh").write_text("exit 0\n")
    assert source_check(repo, "--untracked-files=all") == "mismatch: files in a submodule that is not checked out"
    assert source_check(repo, "--untracked-files=no") == "ok"


def test_the_source_check_names_nothing_wrong_for_a_clean_submodule_with_spaces_in_its_name(tmp_path):
    repo = make_repo(tmp_path, submodule="Evaluation  Tools")
    assert source_check(repo, "--untracked-files=all") == "ok"


# -- a group of removals -------------------------------------------------------------------------------------------------


def test_a_group_of_removals_stops_each_script_without_the_lock_and_fails_as_a_group(project, rl, shared, tmp_path):
    store, ws = shared
    a, b = register(rl, "a"), register(rl, "b")
    assert stage(rl, a).returncode == 0
    for att in (a, b):
        ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success", who=R))
        ok(rl("run", "handled", att, "--note", "done", who=R))
    text = ok(rl("compute", "steps", "--cleanup", who=R))
    [group] = scripts(text)
    src = Path(placed(project, a)["source"])
    # no flock on the PATH: the lock cannot be taken, and nothing is removed, in the group as in the script alone
    bare = tmp_path / "bin"
    bare.mkdir()
    for tool in ("sh", "ls", "cat", "awk", "sed", "grep", "find", "chmod", "rm", "mv", "mkdir", "rmdir", "date", "head",
                 "tail", "tr", "wc", "dirname", "basename", "git", "pwd", "echo", "printf"):
        found = subprocess.run(["sh", "-c", f"command -v {tool}"], capture_output=True, text=True).stdout.strip()
        if found:
            (bare / tool).symlink_to(found)
    done = subprocess.run(["sh", "-s"], input=group, text=True, capture_output=True, timeout=60,
                          env={**os.environ, "PATH": str(bare)})
    assert done.returncode != 0 and "was kept" in done.stderr, (done.stdout, done.stderr)
    assert src.exists() and (src / "plan.md").exists()  # it is there: no lock, no removal
    (Path(f"{src}.users") / placed(project, a)["claim"]).unlink()  # the job's wrapper releases its use when it ends
    with_lock = sh(group)  # with the lock tool: the group removes it
    assert with_lock.returncode == 0 and not src.exists(), with_lock.stderr
