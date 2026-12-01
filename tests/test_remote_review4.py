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


def test_a_script_in_a_submodule_of_a_submodule_and_a_link_in_an_empty_folder_count_for_a_test_too(tmp_path):
    from smooth_research import gitops
    helpers = tmp_path / "helpers"
    helpers.mkdir()
    git(helpers, "init", "-q", "-b", "main")
    (helpers / "README").write_text("helpers\n")
    git(helpers, "add", "-A")
    git(helpers, "commit", "-qm", "init")
    evalrepo = tmp_path / "evalrepo"
    evalrepo.mkdir()
    git(evalrepo, "init", "-q", "-b", "main")
    (evalrepo / "README").write_text("evaluation\n")
    git(evalrepo, "add", "-A")
    git(evalrepo, "commit", "-qm", "init")
    allow = ["git", "-c", "protocol.file.allow=always"]
    subprocess.run([*allow, "submodule", "add", "-q", str(helpers), "helpers"], cwd=evalrepo, check=True, capture_output=True)
    git(evalrepo, "commit", "-qm", "helpers")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "plan.md").write_text("plan\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    subprocess.run([*allow, "submodule", "add", "-q", str(evalrepo), "evaluation"], cwd=repo, check=True, capture_output=True)
    git(repo, "commit", "-qm", "evaluation")
    subprocess.run([*allow, "submodule", "deinit", "-q", "-f", "--all"], cwd=repo, check=True, capture_output=True)
    subprocess.run([*allow, "submodule", "update", "--init", "-q", "evaluation"], cwd=repo, check=True, capture_output=True)
    assert (repo / "evaluation" / ".git").exists() and not (repo / "evaluation" / "helpers" / ".git").exists()  # not --recursive
    assert source_check(repo, "--untracked-files=all") == "ok"
    (repo / "evaluation" / "helpers" / "smoke.sh").write_text("exit 0\n")  # in the folder of the submodule that is not checked out
    assert source_check(repo, "--untracked-files=all") == "mismatch: files in a submodule that is not checked out"
    assert gitops.source_state(repo).untracked == ["evaluation/helpers/smoke.sh"]  # the local check says the same
    (repo / "evaluation" / "helpers" / "smoke.sh").unlink()
    shared = tmp_path / "shared-check.sh"
    shared.write_text("exit 0\n")
    (repo / "evaluation" / "helpers" / "smoke.sh").symlink_to(shared)  # a link to a script that is in no commit
    assert source_check(repo, "--untracked-files=all") == "mismatch: files in a submodule that is not checked out"
    assert gitops.source_state(repo).untracked == ["evaluation/helpers/smoke.sh"]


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


# -- a manual use's release, a registration another project left, a resource chosen later ---------------------------------------


def test_the_release_a_manual_stage_prints_is_one_command_whatever_the_workspace_is_called(project, rl, tmp_path):
    flow.dispatched(project, rl)
    ws = tmp_path / "results archive"  # a path with a space, and a file beside it that a split command would take
    neighbour = tmp_path / "results"
    neighbour.write_text("keep\n")
    configure(project, ws)
    head = flow.head(project, "T-0002")
    [script] = scripts(ok(rl("compute", "steps", "shared", "--commit", head, who=R)))
    done = sh(script)
    assert done.returncode == 0, done.stderr
    users = Path(f"{ws}/src/{head}.users")
    [mine] = os.listdir(users)
    release = [x for x in done.stdout.splitlines() if "released by" in x][0].split("released by ", 1)[1].rstrip(")")
    ran = subprocess.run(["sh", "-c", release], capture_output=True, text=True)
    assert ran.returncode == 0 and neighbour.read_text() == "keep\n" and mine not in os.listdir(users)
    # (a name with a quote in it is one word too)
    quote = tmp_path / "it's here"
    quote.mkdir()
    configure(project, quote)
    [again] = scripts(ok(rl("compute", "steps", "shared", "--commit", head, who=R)))
    done = sh(again)
    assert done.returncode == 0, done.stderr
    release = [x for x in done.stdout.splitlines() if "released by" in x][0].split("released by ", 1)[1].rstrip(")")
    assert subprocess.run(["sh", "-c", release], capture_output=True).returncode == 0
    assert os.listdir(Path(f"{quote}/src/{head}.users")) == []


def test_a_stage_another_project_removed_leaves_no_record_in_the_way_of_staging_it_again(project, rl, shared, tmp_path):
    store, ws = shared
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    src = Path(placed(project, a)["source"])
    sha = src.name
    other = tmp_path / "other"  # the second project's repository, which has the same commit
    subprocess.run(["git", "clone", "-q", str(project.project.root), str(other)], check=True, capture_output=True)
    where_b = {"source": str(src), "repo": str(other)}
    assert sh(compute.stage_script(where_b, sha, "b-use")).returncode == 0  # it uses the one that is there
    (Path(f"{src}.users") / placed(project, a)["claim"]).unlink()  # A's job ended; B's use keeps the stage
    kept = sh(compute.cleanup_script(where_b, sha))
    assert src.exists() and "kept" in kept.stdout
    (Path(f"{src}.users") / "b-use").unlink()
    gone = sh(compute.cleanup_script(where_b, sha))  # B, the last, removes it, and the record in the repository that made it
    assert gone.returncode == 0 and not src.exists(), gone.stderr
    listed = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=project.project.root, capture_output=True,
                            text=True).stdout
    assert f"worktree {src}" not in listed  # A's repository does not name it any more
    again = stage(rl, a)  # A stages the same commit again: the first try is the one that works
    assert again.returncode == 0 and src.exists(), again.stderr


def test_a_stage_that_is_not_in_sight_for_a_while_keeps_its_record_in_git_and_a_locked_one_is_never_forgotten(
        project, rl, shared, tmp_path):
    store, ws = shared
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    src = Path(placed(project, a)["source"])
    sha = src.name
    moved = tmp_path / "ws-aside"
    ws.rename(moved)  # the workspace is somewhere else for a while (a mount that was switched, a directory that was moved)
    ws.mkdir()
    b = register(rl, "b")
    second = stage(rl, b)  # another job stages the same commit on the empty path: git says the path is registered
    assert second.returncode != 0
    moved_src = moved / "src" / sha
    assert subprocess.run(["git", "-C", str(moved_src), "rev-parse", "HEAD"], capture_output=True).returncode == 0
    import shutil
    shutil.rmtree(ws)  # (what the failed try left in the empty path)
    moved.rename(ws)
    assert subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"], capture_output=True).returncode == 0  # still a worktree
    # a record git was told to keep is kept when the last use is gone and the directory is removed
    subprocess.run(["git", "worktree", "lock", "--reason", "on a removable disk", str(src)], cwd=project.project.root,
                   check=True, capture_output=True)
    for att in (a,):
        (Path(f"{src}.users") / placed(project, att)["claim"]).unlink(missing_ok=True)
    where = {"source": str(src), "repo": str(project.project.root)}
    done = sh(compute.cleanup_script(where, sha))
    assert not src.exists(), done.stderr
    listed = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=project.project.root, capture_output=True,
                            text=True).stdout
    assert f"worktree {src}" in listed and "locked" in listed  # kept: git was told to


def test_a_run_with_no_resource_chosen_yet_is_checked_in_the_task_worktree_not_in_the_checkout_it_was_typed_in(
        project, rl, monkeypatch):
    flow.dispatched(project, rl)
    (project.project.root / "plan.md").write_text("changed in the main checkout\n")  # not the code of the task's commit
    monkeypatch.chdir(project.project.root)
    args = ("run", "register", "--task", "T-0002", "--arm", "single", "--seed", 0, "--config", json.dumps({"k": 1}),
            "--minutes", 1, "--request-id")
    ok(rl(*args, "late-1", who=R))  # the resource is chosen later (rl compute steps <resource> --attempt): registered


def test_a_module_path_with_a_double_quote_is_read_as_it_is_not_as_git_shows_it(tmp_path):
    from smooth_research import gitops
    repo = make_repo(tmp_path, submodule='Study "A"', init=False)
    (repo / 'Study "A"' / "smoke.sh").write_text("exit 0\n")
    assert source_check(repo, "--untracked-files=all") == "mismatch: files in a submodule that is not checked out"
    assert gitops.source_state(repo).untracked == ['Study "A"/smoke.sh']  # the local check says the same
