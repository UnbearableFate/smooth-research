"""Remote code is staged as a detached worktree, shared by the attempts of one commit and removed once none uses it;
a test job on a shared filesystem of the task worktree's HEAD runs there, checked at its start and end (design
2026-11-30 bugfix 010-012, 4)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import flow
import pytest
import yaml
from conftest import git
from flow import ok

from smooth_research import compute, gitops
from smooth_research.project import find_project
from smooth_research.store import Store

R = "researcher-T-0002"


def configure(project, ws: Path, **res) -> Store:
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": "shared", "tests": "job", "resources": {"shared": {
        "kind": "remote", "connect": "local", "jobs": "mcp:pbs", "workspace": str(ws), **res}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    return Store(find_project(), "test")


def register(rl, rid: str, *extra) -> str:
    return json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", rid, "--trial",
                            "--resource", "shared", "--minutes", "5", *extra, who=R)))["attempt"]


def placed(project, att: str) -> dict:
    with project.read() as tx:
        return tx.require(att, "Attempt")["resource"]


def claim(project, att: str) -> str:
    """The name an attempt's use of a stage goes by in <stage>.users/: its project's id and the attempt (design 12-01, E9)."""
    return placed(project, att)["claim"]


def scripts(text: str) -> list[str]:
    """The shell scripts printed as heredocs (sh -s <<'SR_EOF' ... SR_EOF), indented by three spaces."""
    out, cur = [], None
    for line in text.splitlines():
        if line.rstrip().endswith("<<'SR_EOF'"):
            cur = []
        elif cur is not None and line == "SR_EOF":
            out.append("\n".join(x[3:] if x.startswith("   ") else x for x in cur) + "\n")
            cur = None
        elif cur is not None:
            cur.append(line)
    return out


def sh(script: str) -> subprocess.CompletedProcess:
    """Run a printed script, with no rl on PATH (the wrapper would send its end observation with it)."""
    return subprocess.run(["sh", "-s"], input=script, text=True, capture_output=True, timeout=60,
                          env={**os.environ, "PATH": "/usr/bin:/bin"})


def wrapped(text: str) -> str:
    """The job wrapper printed in the steps, up to the program it wraps."""
    body = text.split("writes the end observation however the job ends):\n", 1)[1]
    return "\n".join(x[3:] for x in body.split("<your program>", 1)[0].splitlines()) + "\n<your program>\n"


@pytest.fixture
def shared(project, rl, tmp_path):
    flow.dispatched(project, rl)
    return configure(project, tmp_path / "ws"), tmp_path / "ws"


def stage(rl, att: str) -> subprocess.CompletedProcess:
    [script] = scripts(ok(rl("compute", "steps", "--attempt", att, who=R)))
    return sh(script)


def test_an_attempt_records_its_layout_and_its_steps_stage_a_read_only_worktree(project, rl, shared):
    store, ws = shared
    a = register(rl, "a")
    rec = placed(project, a)
    sha = git(store.project.root, "-C", str(flow.worktree(project, "T-0002")), "rev-parse", "HEAD")
    assert rec["layout"] == "worktree" and rec["source"] == f"{ws}/src/{sha}"
    with project.read() as tx:  # the project's id is in the run directory: another project's attempt ATT-0001-1 has another
        namespace = tx.meta()["project_id"]
        assert tx.require(a, "Attempt")["namespace"] == namespace
    assert rec["repo"] == str(store.project.root) and rec["run_dir"] == f"{ws}/runs/{namespace}/{a}"
    done = stage(rl, a)
    assert done.returncode == 0, done.stderr
    src = ws / "src" / sha
    assert (src / "plan.md").is_file() and not os.access(src / "plan.md", os.W_OK) or os.geteuid() == 0
    assert not (src / "plan.md").stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
    assert (ws / "src" / f"{sha}.ready").exists() and (ws / "src" / f"{sha}.users" / claim(project, a)).exists()
    assert subprocess.run(["git", "-C", str(src), "symbolic-ref", "-q", "HEAD"]).returncode != 0  # detached
    b = register(rl, "b")
    again = stage(rl, b)
    assert again.returncode == 0 and sorted(os.listdir(ws / "src" / f"{sha}.users")) == sorted([claim(project, a), claim(project, b)])
    assert "Push it" not in ok(rl("compute", "steps", "--attempt", a, who=R))  # a shared filesystem: no push


def test_the_cleanup_keeps_a_used_stage_and_removes_an_unused_one(project, rl, shared):
    store, ws = shared
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    out = ok(rl("run", "handled", a, "--note", "nothing to import", who=R))
    [cleanup] = scripts(out)
    src = Path(placed(project, a)["source"])
    kept = sh(cleanup)
    assert "kept: used by" in kept.stdout and src.is_dir() and Path(f"{src}.ready").exists()
    listed = ok(rl("--read-only", "compute", "steps", "--cleanup", who=R))
    assert "1 removable" in listed and f"rm -f {src}.users/{claim(project, a)}" in listed
    os.remove(f"{src}.users/{claim(project, a)}")
    gone = sh(cleanup)
    assert gone.returncode == 0 and "removed" in gone.stdout and not src.exists()
    assert not Path(f"{src}.ready").exists() and not Path(f"{src}.users").exists()
    assert str(src) not in git(store.project.root, "worktree", "list")
    again = sh(cleanup)  # an old script run again is harmless: a stage that is gone is skipped, and no file is written for it
    assert again.returncode == 0 and "gone already: nothing to do" in again.stdout
    assert not Path(f"{src}.staging").exists() and not Path(f"{src}.id").exists()


def test_a_stage_still_used_by_an_attempt_in_the_records_gets_no_cleanup_hint(project, rl, shared):
    a, b = register(rl, "a"), register(rl, "b")
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    out = ok(rl("run", "handled", a, "--note", "nothing to import", who=R))
    assert scripts(out) == []
    assert f"in use by {b}" in ok(rl("compute", "steps", "--cleanup", who=R))


def test_an_interrupted_staging_is_redone_and_an_unmarked_directory_kept(project, rl, shared):
    store, ws = shared
    a = register(rl, "a")
    src = Path(placed(project, a)["source"])
    src.mkdir(parents=True)
    (src / "stray").write_text("x")
    left = stage(rl, a)
    assert left.returncode != 0 and "not staged by rl" in left.stderr and (src / "stray").exists()
    Path(f"{src}.staging").touch()  # marked, but what is there is not the directory rl made: still kept
    kept = stage(rl, a)
    assert kept.returncode != 0 and "not the directory rl made" in kept.stderr and (src / "stray").exists()
    import shutil
    shutil.rmtree(src)
    src.mkdir()  # as an interrupted run of the script leaves it: its directory noted, a worktree made, still marked
    Path(f"{src}.id").write_text(str(os.stat(src).st_ino) + "\n")
    git(store.project.root, "worktree", "add", "-q", "--detach", str(src), src.name)
    redo = stage(rl, a)
    assert redo.returncode == 0, redo.stderr
    assert (src / "plan.md").exists() and not Path(f"{src}.staging").exists() and Path(f"{src}.ready").exists()


def test_a_stage_that_fails_its_check_is_kept_for_inspection(project, rl, shared):
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    src = Path(placed(project, a)["source"])
    os.chmod(src / "plan.md", 0o644)
    again = stage(rl, a)
    assert again.returncode != 0 and "fails its check" in again.stderr and (src / "plan.md").exists()


def test_the_job_wrapper_runs_the_check_releases_its_use_and_writes_the_end(project, rl, shared):
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    wrapper = wrapped(text)
    rec = placed(project, a)
    done = sh(wrapper.replace("<your program>", "true"))
    assert done.returncode == 0, done.stderr
    end = json.loads(Path(rec["run_dir"], "end.observation.json").read_text())
    assert end["attempt_id"] == a and end["record_id"] == f"end-{a}" and end["outcome"] == "success"
    assert not Path(f"{rec['source']}.users/{claim(project, a)}").exists()
    ok(rl("run", "record", "--observation", f"@{rec['run_dir']}/end.observation.json", who=R))
    with project.read() as tx:
        assert tx.require(a, "Attempt")["execution_state"] == "ended"


def test_a_test_job_of_the_task_worktree_head_runs_there_and_its_check_decides_whether_it_counts(project, rl,
                                                                                               shared):
    store, ws = shared
    wt = flow.worktree(project, "T-0002")
    a = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "t", "--purpose",
                         "design-test", "--resource", "shared", "--minutes", "5", who=R)))["attempt"]
    rec = placed(project, a)
    assert rec["layout"] == "task-worktree" and rec["source"] == str(wt)
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    assert "nothing to stage" in text and "source_check.start" in text
    run_dir = Path(rec["run_dir"])
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "success", who=R))
    out = ok(rl("task", "test", "T-0002", "--record", "pass", "--attempt", a, who=R))
    assert "could not be read" in out
    with project.read() as tx:
        t = tx.require("T-0002")
        assert t["tests"][-1]["source_check"] == "unverified"
        assert any(f["code"] == "source-unverified" for f in t.get("flags") or [])
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.start").write_text("ok\n")
    (run_dir / "source_check.end").write_text("mismatch: uncommitted changes\n")
    again = ok(rl("task", "test", "T-0002", "--record", "pass", "--attempt", a, who=R))
    assert "now mismatch: uncommitted changes" in again and "no longer counts" in again
    with project.read() as tx:
        from smooth_research.tasks import _matching
        t = tx.require("T-0002")
        assert t["tests"][-1]["source_check"].startswith("mismatch") and not [
            x for x in _matching(tx, t) if x.get("attempt") == a]
        assert "task.test-source" in [e["type"] for e in tx.all("Event", entity_id="T-0002")]


def test_a_test_job_whose_checks_both_say_ok_counts(project, rl, shared):
    a = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "t", "--purpose",
                         "design-test", "--resource", "shared", "--minutes", "5", who=R)))["attempt"]
    run_dir = Path(placed(project, a)["run_dir"])
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    wrapper = wrapped(text)
    assert sh(wrapper.replace("<your program>", "true")).returncode == 0
    assert (run_dir / "source_check.start").read_text() == "ok\n" == (run_dir / "source_check.end").read_text()
    out = ok(rl("task", "test", "T-0002", "--record", "pass", "--attempt", a, who=R))
    assert "source check" not in out
    with project.read() as tx:
        assert tx.require("T-0002")["tests"][-1]["source_check"] == "ok"


def test_a_resource_removed_since_registration_keeps_its_recorded_steps(project, rl, shared, tmp_path):
    store, ws = shared
    a = register(rl, "a")
    configure(project, tmp_path / "elsewhere")
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"]["resources"] = {"other": config["compute"]["resources"]["shared"]}
    config["compute"]["default"] = "other"
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    assert "no longer in compute.resources" in text and f"{ws}/src/" in text


def test_ssh_with_code_git_fetches_then_stages_a_worktree_and_archive_keeps_a_snapshot(project, rl, tmp_path):
    flow.dispatched(project, rl)
    configure(project, tmp_path / "ws", connect="ssh", host="box", jobs="shell", code="git")
    a = register(rl, "a")
    assert placed(project, a)["layout"] == "worktree" and placed(project, a)["repo"] == f"{tmp_path}/ws/repo.git"
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    assert "repo.git" in text and "worktree add --detach" in text and "git push" in text
    configure(project, tmp_path / "ws", connect="ssh", host="box", jobs="shell", code="archive")
    b = register(rl, "b")
    assert placed(project, b)["layout"] == "snapshot"
    assert "code: git stages a worktree" in ok(rl("compute", "steps", "--attempt", b, who=R))


def test_a_new_project_fetches_code_by_git_into_a_private_repository(tmp_path, monkeypatch):
    from smooth_research.project import write_default_config
    path = write_default_config(tmp_path)
    assert yaml.safe_load(path.read_text())["compute"]["repository"] == "github-private"
    assert compute  # (the module under test)


def test_the_host_script_fetches_the_pushed_commit_and_stages_it_from_repo_git(project, rl, tmp_path):
    flow.dispatched(project, rl)
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    configure(project, tmp_path / "ws", connect="ssh", host="box", jobs="shell", code="git", git_url=str(origin))
    a = register(rl, "a")
    wt = flow.worktree(project, "T-0002")
    git(wt, "push", "-q", str(origin), f"HEAD:refs/heads/{gitops.branch_name(project.project, 'T-0002')}")
    [script] = scripts(ok(rl("compute", "steps", "--attempt", a, who=R)))
    done = sh(script)
    assert done.returncode == 0, done.stderr
    src = Path(placed(project, a)["source"])
    assert (src / "plan.md").is_file() and (tmp_path / "ws" / "repo.git").is_dir()
    assert (Path(f"{src}.users") / claim(project, a)).exists()


def test_a_job_ended_by_a_signal_still_writes_its_end_and_runs_in_the_project_directory(project, rl, shared):
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    rec = placed(project, a)
    wrapper = wrapped(ok(rl("compute", "steps", "--attempt", a, who=R)))
    run_dir = Path(rec["run_dir"])
    here = sh(wrapper.replace("<your program>", f'pwd > {run_dir}/where'))
    assert here.returncode == 0, here.stderr
    assert (run_dir / "where").read_text().strip() == rec["project"]
    assert stage(rl, a).returncode == 0  # (the use was released at the end)
    killed = sh(wrapper.replace("<your program>", "kill -TERM $$; sleep 5"))
    assert killed.returncode == 143
    end = json.loads((run_dir / "end.observation.json").read_text())
    assert end["outcome"] == "failed" and end["raw_state"] == "exit 143"
    assert not Path(f"{rec['source']}.users/{claim(project, a)}").exists()


def test_the_wrapper_sends_its_end_once_unless_the_store_is_busy(project, rl, shared, tmp_path):
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    wrapper = wrapped(ok(rl("compute", "steps", "--attempt", a, who=R)))
    from smooth_research.launch import rl_command
    calls = tmp_path / "calls"
    fake = tmp_path / "bin" / "rl"
    fake.parent.mkdir()
    fake.write_text(f"#!/bin/sh\necho call >> {calls}\necho 'error[INVALID]: no' >&2\nexit 1\n")
    fake.chmod(0o755)
    script = wrapper.replace(compute._sh(rl_command()), str(fake)).replace("<your program>", "true")
    done = sh(script)
    assert done.returncode == 0 and calls.read_text() == "call\n" and "error[INVALID]" in done.stderr


def test_every_layout_wraps_its_program(project, rl, tmp_path):
    flow.dispatched(project, rl)
    configure(project, tmp_path / "ws", connect="ssh", host="box", jobs="shell", code="archive")
    b = register(rl, "b")
    text = ok(rl("compute", "steps", "--attempt", b, who=R))
    assert placed(project, b)["layout"] == "snapshot" and "trap finish EXIT" in text and "the file comes back" in text
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": "here", "resources": {"here": {"kind": "local", "jobs": "mcp:pbs"}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    c = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "c", "--trial",
                         "--resource", "here", "--minutes", "5", who=R)))["attempt"]
    local = ok(rl("compute", "steps", "--attempt", c, who=R))
    assert placed(project, c)["layout"] == "checkout" and "trap finish EXIT" in local


def test_the_cleanup_keeps_a_stage_whose_uses_cannot_be_told(project, rl, shared):
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    src = Path(placed(project, a)["source"])
    os.remove(f"{src}.users/{claim(project, a)}")
    os.rmdir(f"{src}.users")
    Path(f"{src}.users").write_text("not a directory")
    [cleanup] = scripts(ok(rl("run", "handled", a, "--note", "nothing to import", who=R)))
    kept = sh(cleanup)
    assert kept.returncode != 0 and "not a directory" in kept.stderr
    assert src.is_dir() and Path(f"{src}.ready").exists() and not Path(f"{src}.staging").exists()
    Path(f"{src}.users").unlink()
    Path(f"{src}.ready").rename(f"{src}.staging")  # as an interrupted removal leaves it
    gone = sh(cleanup)
    assert gone.returncode == 0 and "removed" in gone.stdout and not src.exists()


def test_a_ready_stage_without_its_claims_directory_is_kept_and_not_used(project, rl, shared):
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    src = Path(placed(project, a)["source"])
    os.rename(f"{src}.users", f"{src}.users-aside")
    [cleanup] = scripts(ok(rl("run", "handled", a, "--note", "nothing to import", who=R)))
    kept = sh(cleanup)
    assert kept.returncode != 0 and "missing for a ready stage" in kept.stderr and src.is_dir()
    b = register(rl, "b")
    reuse = stage(rl, b)
    assert reuse.returncode != 0 and not Path(f"{src}.users").exists()


def test_a_checkout_path_with_a_quote_does_not_break_the_wrapper(project, rl, shared, tmp_path):
    store, _ = shared
    a = register(rl, "a")
    rec = placed(project, a)
    res = compute.resource(store.project, "shared")
    odd = tmp_path / 'project "draft'
    odd.mkdir()
    there = compute.job_wrapper(res, a, {**rec, "layout": "snapshot", "project": str(odd)}, "x", None)
    assert sh(there.replace("<your program>", f"pwd > {tmp_path}/where")).returncode == 0
    assert (tmp_path / "where").read_text().strip() == str(odd)
    gone = compute.job_wrapper(res, a, {**rec, "layout": "snapshot", "project": str(tmp_path / 'no "such')}, "x",
                               None)
    out = sh(gone.replace("<your program>", "true"))
    assert out.returncode == 1 and "cannot enter" in out.stderr and "syntax" not in out.stderr


def test_a_first_staging_whose_claims_path_is_a_link_is_not_made_ready(project, rl, shared, tmp_path):
    a = register(rl, "a")
    src = Path(placed(project, a)["source"])
    elsewhere = tmp_path / "claims-elsewhere"
    elsewhere.mkdir()
    src.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(elsewhere, f"{src}.users")
    done = stage(rl, a)
    assert done.returncode != 0 and not Path(f"{src}.ready").exists() and not os.listdir(elsewhere)


def test_an_end_file_that_cannot_be_written_says_what_to_record(project, rl, shared):
    a = register(rl, "a")
    rec = placed(project, a)
    res = compute.resource(shared[0].project, "shared")
    wrapper = compute.job_wrapper(res, a, {**rec, "layout": "snapshot", "project": "/"}, "x", None)
    run_dir = Path(rec["run_dir"])
    run_dir.mkdir(parents=True)
    out = sh(wrapper.replace("<your program>", f"chmod a-w {run_dir}"))
    os.chmod(run_dir, 0o755)
    if os.geteuid() != 0:
        assert out.returncode == 0 and "could not write" in out.stderr and f"--attempt {a}" in out.stderr
        assert not (run_dir / "end.observation.json").exists()


def test_a_cleanup_keeps_what_replaced_the_stage_since_it_was_printed(project, rl, shared, tmp_path):
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    [cleanup] = scripts(ok(rl("run", "handled", a, "--note", "nothing to import", who=R)))
    src = Path(placed(project, a)["source"])
    os.remove(f"{src}.users/{claim(project, a)}")
    os.chmod(src, 0o755)
    os.rename(src, tmp_path / "aside")
    src.mkdir()
    (src / "recovery-note.txt").write_text("keep me")
    kept = sh(cleanup)
    assert kept.returncode != 0 and "kept for inspection" in kept.stderr and (src / "recovery-note.txt").exists()


def test_the_cached_clone_fetches_from_the_repository_each_attempt_names():
    text = compute._clone("https://example.invalid/b.git")
    assert "remote set-url origin https://example.invalid/b.git" in text


STOPS = {  # where a printed cleanup can be interrupted: the statement it stops after
    "marked": ('mv "$ready" "$mark"  #', 'mv "$ready" "$mark"; exit 7  #'),
    "moved": ('mv "$src" "$gone" || return 1; fi', 'mv "$src" "$gone" || return 1; exit 7; fi'),
    "emptied": ("-exec rm -rf {} + || return 1", "-exec rm -rf {} + || return 1; exit 7"),
    "forgotten": ('echo forgotten >> "$mark" || return 1', 'echo forgotten >> "$mark" || return 1; exit 7'),
}


def _interrupted_removal(project, rl, stop: str) -> tuple[str, Path, str]:
    """A stage whose printed cleanup stopped at one of STOPS; the cleanup itself, to run again."""
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    [cleanup] = scripts(ok(rl("run", "handled", a, "--note", "nothing to import", who=R)))
    src = Path(placed(project, a)["source"])
    os.remove(f"{src}.users/{claim(project, a)}")
    old, new = STOPS[stop]
    assert old in cleanup
    assert sh(cleanup.replace(old, new)).returncode == 7
    return a, src, cleanup


def _no_trace(store, src: Path) -> None:
    assert not src.exists() and not Path(f"{src}.id").exists() and not Path(f"{src}.staging").exists()
    assert not list(src.parent.glob(f"{src.name}.gone.*"))
    assert str(src) not in git(store.project.root, "worktree", "list")


@pytest.mark.parametrize("stop", list(STOPS))
def test_an_interrupted_removal_is_finished_by_the_next_one(project, rl, shared, stop):
    store, _ = shared
    _, src, cleanup = _interrupted_removal(project, rl, stop)
    done = sh(cleanup)
    assert done.returncode == 0, done.stderr
    _no_trace(store, src)


@pytest.mark.parametrize("stop", list(STOPS))
def test_staging_right_after_an_interrupted_removal_stages_again(project, rl, shared, stop):
    _, src, _ = _interrupted_removal(project, rl, stop)
    again = stage(rl, register(rl, "b"))
    assert again.returncode == 0, again.stderr
    assert (src / "plan.md").exists() and Path(f"{src}.ready").exists() and not Path(f"{src}.staging").exists()


def test_a_directory_that_replaced_the_stage_before_its_removal_moved_it_is_kept(project, rl, shared, tmp_path):
    _, src, cleanup = _interrupted_removal(project, rl, "marked")
    os.chmod(src, 0o755)
    os.rename(src, tmp_path / "aside")
    src.mkdir()
    (src / "recovery-note.txt").write_text("keep me")
    for script in (cleanup, scripts(ok(rl("compute", "steps", "--attempt", register(rl, "b"), who=R)))[0]):
        kept = sh(script)
        assert kept.returncode != 0 and "not the directory rl made" in kept.stderr
        assert (src / "recovery-note.txt").exists()


@pytest.mark.parametrize("stop", ["moved", "emptied", "forgotten"])
def test_a_directory_made_at_the_path_after_the_stage_was_moved_aside_is_kept(project, rl, shared, stop):
    store, _ = shared
    _, src, cleanup = _interrupted_removal(project, rl, stop)
    src.mkdir()  # its inode is not the stage's: that one is held by the moved-aside directory until the end
    (src / "recovery-note.txt").write_text("keep me")
    assert sh(cleanup).returncode == 0
    assert (src / "recovery-note.txt").read_text() == "keep me"
    assert not list(src.parent.glob(f"{src.name}.gone.*")) and not Path(f"{src}.id").exists()
    kept = stage(rl, register(rl, "b"))
    assert kept.returncode != 0 and (src / "recovery-note.txt").exists()


def test_an_interrupted_removal_through_a_linked_workspace_forgets_the_worktree(project, rl, tmp_path):
    flow.dispatched(project, rl)
    (tmp_path / "real-ws").mkdir()
    os.symlink(tmp_path / "real-ws", tmp_path / "ws")
    store = configure(project, tmp_path / "ws")
    _, src, cleanup = _interrupted_removal(project, rl, "emptied")
    assert sh(cleanup).returncode == 0
    assert "real-ws" not in git(store.project.root, "worktree", "list")
    assert stage(rl, register(rl, "b")).returncode == 0


def test_a_stray_removing_directory_is_not_touched(project, rl, shared):
    a = register(rl, "a")
    src = Path(placed(project, a)["source"])
    src.parent.mkdir(parents=True, exist_ok=True)
    Path(f"{src}.removing").mkdir()
    (Path(f"{src}.removing") / "note").write_text("mine")
    assert stage(rl, a).returncode == 0
    assert (Path(f"{src}.removing") / "note").exists()


def test_staging_leaves_the_records_of_other_worktrees_alone(project, rl, shared, tmp_path):
    store, _ = shared
    root = store.project.root
    other = tmp_path / "other-wt"
    git(root, "worktree", "add", "-q", "--detach", str(other), "HEAD")
    os.rename(other, tmp_path / "away")  # out of reach for a while (an unmounted disk)
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    os.rename(tmp_path / "away", other)
    assert subprocess.run(["git", "-C", str(other), "status", "--porcelain"], capture_output=True).returncode == 0


def test_a_worktree_added_at_the_path_after_its_record_was_forgotten_keeps_its_own(project, rl, shared):
    store, _ = shared
    _, src, cleanup = _interrupted_removal(project, rl, "forgotten")
    git(store.project.root, "worktree", "add", "-q", "--detach", str(src), "HEAD")  # someone's, by hand
    assert sh(cleanup).returncode == 0
    assert subprocess.run(["git", "-C", str(src), "status", "--porcelain"], capture_output=True).returncode == 0


def test_a_removal_step_that_fails_keeps_the_marker_and_the_stage(project, rl, shared):
    store, _ = shared
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    [cleanup] = scripts(ok(rl("run", "handled", a, "--note", "nothing to import", who=R)))
    src = Path(placed(project, a)["source"])
    os.remove(f"{src}.users/{claim(project, a)}")
    failed = sh(cleanup.replace('mv "$src" "$gone" || return 1', 'false "$gone" || return 1'))
    assert failed.returncode != 0 and "removed" not in failed.stdout
    assert (src / "plan.md").exists() and Path(f"{src}.staging").exists()
    assert str(src) in git(store.project.root, "worktree", "list")
    assert sh(cleanup).returncode == 0
    _no_trace(store, src)


def test_a_repository_that_cannot_be_read_keeps_the_removal_marked_until_it_can(project, rl, shared):
    store, _ = shared
    _, src, cleanup = _interrupted_removal(project, rl, "emptied")
    unreadable = cleanup.replace('common=$(git -C "$r" rev-parse', 'common=$(false "$r" rev-parse')
    assert unreadable != cleanup  # (the patched line is there)
    kept = sh(unreadable)
    assert kept.returncode != 0 and "cannot read" in kept.stderr and Path(f"{src}.staging").exists()
    assert sh(cleanup).returncode == 0
    _no_trace(store, src)


def test_a_worktree_added_after_the_record_was_forgotten_but_before_that_was_noted_keeps_its_own(project, rl,
                                                                                                  shared):
    store, _ = shared
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    [cleanup] = scripts(ok(rl("run", "handled", a, "--note", "nothing to import", who=R)))
    src = Path(placed(project, a)["source"])
    os.remove(f"{src}.users/{claim(project, a)}")
    stop = ('forget || return 1\n    echo forgotten', 'forget || return 1; exit 7\n    echo forgotten')
    assert stop[0] in cleanup and sh(cleanup.replace(*stop)).returncode == 7
    git(store.project.root, "worktree", "add", "-q", "--detach", str(src), "HEAD")  # someone's, by hand
    assert sh(cleanup).returncode == 0
    assert subprocess.run(["git", "-C", str(src), "status", "--porcelain"], capture_output=True).returncode == 0


def test_the_names_an_attempt_has_on_a_resource_carry_its_namespace_unless_it_has_none(project):
    """Design 2026-12-01, E9: a namespaced attempt's claim and request key carry the project's id; an attempt of an
    older rule keeps the names it was given."""
    assert compute.attempt_names("ATT-0001-1", "1479b5c3dfb4") == ("1479b5c3dfb4-ATT-0001-1",
                                                                  "sr:1479b5c3dfb4:ATT-0001-1")
    assert compute.attempt_names("ATT-0001-1", None) == ("ATT-0001-1", "sr:ATT-0001-1")
    from smooth_research.project import Resource
    res = Resource("r", "remote", "h", "ssh", None, "shell", "/shared/ws")
    old = compute.locations(project.project, res, "c" * 40, "ATT-0001-1")
    new = compute.locations(project.project, res, "c" * 40, "ATT-0001-1", namespace="1479b5c3dfb4")
    assert old["run_dir"] == "/shared/ws/runs/ATT-0001-1"
    assert new["run_dir"] == "/shared/ws/runs/1479b5c3dfb4/ATT-0001-1"
    assert compute.locations(project.project, Resource("l", "local"), None, "ATT-0001-1", namespace="x")["run_dir"] \
        == "research/artifacts/ATT-0001-1"  # on this machine the run directory is the project's own


# -- design 12-01: E2 (the status line, one script per place, an attempt the records do not place) and E9 (names) --------


def test_status_says_in_one_line_that_staged_sources_may_be_removable(project, rl, shared):
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    ok(rl("run", "handled", a, "--note", "nothing to import", who=R))
    status = ok(rl("status", who="coordinator"))
    assert "staged sources that may be removable: 1: rl compute steps --cleanup" in status
    assert status.count("staged sources") == 1 and "no attempt uses it" not in status


def test_the_cleanup_is_one_script_per_place_going_through_its_stages_and_skipping_what_is_gone(project, rl, shared,
                                                                                               tmp_path):
    store, ws = shared
    a, b = register(rl, "a"), register(rl, "b")
    assert stage(rl, a).returncode == 0
    src = Path(placed(project, a)["source"])
    # a second stage of another commit in the same workspace
    (project.project.root / "later.txt").write_text("x\n")
    git(project.project.root, "add", "later.txt")
    git(project.project.root, "commit", "-qm", "later")
    c = register(rl, "c", "--commit", git(project.project.root, "rev-parse", "HEAD"))
    assert stage(rl, c).returncode == 0
    src2 = Path(placed(project, c)["source"])
    for att in (a, b, c):
        ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "failed", who=R))
        ok(rl("run", "handled", att, "--note", "nothing to import", who=R))
    listed = ok(rl("compute", "steps", "--cleanup", who=R))
    assert "2 removable" in listed and "2 staged source(s)" in listed
    [script] = scripts(listed)  # one script for the one place
    os.remove(f"{src}.users/{claim(project, a)}")
    os.remove(f"{src2}.users/{claim(project, c)}")
    done = sh(script)
    assert done.returncode == 0, done.stderr
    assert not src.exists() and not src2.exists() and not Path(f"{src}.ready").exists()
    again = sh(script)  # everything is gone now: skipped, and nothing is written
    assert again.returncode == 0 and again.stdout.count("gone already: nothing to do") == 2
    assert not Path(f"{src}.staging").exists() and not Path(f"{src2}.staging").exists()


def test_an_attempt_registered_without_a_resource_and_staged_later_is_released_and_removed_by_the_printed_scripts(
        project, rl, shared):
    store, ws = shared
    a = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "late", "--trial",
                         "--minutes", "5", who=R)))["attempt"]  # no --resource: the records place it nowhere
    def recorded_place():
        with project.read() as tx:
            return tx.require(a, "Attempt").get("resource")
    assert not recorded_place()
    steps = ok(rl("compute", "steps", "shared", "--attempt", a, who=R))  # read-only: the resource chosen now
    assert not recorded_place()  # nothing was filled in
    with project.read() as tx:
        namespace = tx.meta()["project_id"]
    assert f"{ws}/runs/{namespace}/{a}" in steps and f"request key sr:{namespace}:{a}" in steps
    [stage_script_text, *_] = scripts(steps)
    assert sh(stage_script_text).returncode == 0
    users = list(ws.glob("src/*.users"))[0]
    assert os.listdir(users) == [f"{namespace}-{a}"]  # the claim carries the project's id
    assert "no staged sources in the records" in ok(rl("compute", "steps", "--cleanup", who=R))  # (it is not in them)
    out = ok(rl("compute", "steps", "--cleanup", "shared", "--attempt", a, who=R))
    release, removal = scripts(out)
    assert sh(release).returncode == 0 and os.listdir(users) == []  # the use is released
    gone = sh(removal)
    assert gone.returncode == 0 and "removed" in gone.stdout and not list(ws.glob("src/*.ready"))


def test_two_projects_with_the_same_attempt_id_hold_their_own_claims_and_one_ending_releases_only_its_own(
        project, rl, shared):
    store, ws = shared
    a = register(rl, "a")
    assert stage(rl, a).returncode == 0
    src = Path(placed(project, a)["source"])
    users = Path(f"{src}.users")
    elsewhere = f"0123456789ab-{a}"  # the same attempt id, from another project on the same stage
    (users / elsewhere).write_text("")
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    done = sh(wrapped(text).replace("<your program>", "true"))
    assert done.returncode == 0, done.stderr
    assert os.listdir(users) == [elsewhere]  # ours is released, theirs stays
    rec = placed(project, a)
    namespace = rec["claim"].removesuffix(f"-{a}")
    assert rec["run_dir"] == f"{ws}/runs/{namespace}/{a}" and rec["key"] == f"sr:{namespace}:{a}"
    assert f"request key sr:{namespace}:{a}" in text


def test_an_attempt_registered_by_the_older_rule_keeps_its_names(project, rl, shared):
    store, ws = shared
    a = register(rl, "a")
    rec = dict(placed(project, a))
    for key in ("claim", "key"):
        rec.pop(key)
    rec["run_dir"] = f"{ws}/runs/{a}"
    with project.write() as tx:  # as an attempt of a version before 0.8 was recorded: no namespace, the bare names
        tx.update(a, {"namespace": None, "resource": rec})
    text = ok(rl("compute", "steps", "--attempt", a, who=R))
    assert f"request key sr:{a}" in text and f"{ws}/runs/{a}" in text
    assert stage(rl, a).returncode == 0
    assert os.listdir(Path(f"{rec['source']}.users")) == [a]  # the claim is the attempt id, as it always was
