"""rl start and the coordinator in a terminal outside herdr (design 2026-11-28, 3.2 and 3.3)."""

import os

import pytest

from smooth_research import adapters, sessions
from smooth_research.util import RLError


def ok(result) -> str:
    code, out, err = result
    assert code == 0, f"exit {code}: {err or out}"
    return out


class Exec(Exception):
    pass


@pytest.fixture
def execs(monkeypatch):
    """os.execvpe recorded instead of run; every host's CLI counts as installed."""
    seen = []

    def fake(file, argv, env):
        seen.append((file, argv, env))
        raise Exec()
    monkeypatch.setattr(os, "execvpe", fake)
    monkeypatch.setattr(adapters, "available", lambda entry: None)
    return seen


def test_start_again_is_resume_and_prints_the_command_outside_a_terminal(project, rl):
    out = ok(rl("start"))
    assert "already started" in out and "SMOOTH_RESEARCH_SESSION=coordinator" in out
    code, _, err = rl("start", "--plan", "README-other.md")
    assert code == 1 and "plan not found" in err


def test_a_different_plan_is_refused(project, rl):
    (project.project.root / "other.md").write_text("# Another plan\n", encoding="utf-8")
    code, _, err = rl("start", "--plan", "other.md")
    assert code == 3 and "already holds a different plan" in err


def test_the_terminal_coordinator_is_recorded_before_exec_and_found_while_it_runs(project, rl, execs):
    with pytest.raises(Exec):
        sessions.exec_coordinator(project)
    file, argv, env = execs[0]
    assert file == "claude" and env["SMOOTH_RESEARCH_SESSION"] == "coordinator"
    assert env["SMOOTH_RESEARCH_PROJECT"] == str(project.project.root)
    assert "--session-id" in argv and argv[-1].startswith("[smooth-research] You are coordinator.")
    assert "build-tree" in argv[-1]
    with project.read() as tx:
        s = sessions.open_record(tx, "coordinator")
    assert s["terminal"]["pid"] == os.getpid() and s["host_session_id"] and not s.get("herdr_pane")
    assert "build-tree" in " ".join(s["told"])
    # it runs (this process): not opened again, nothing typed, its hooks hand it the items
    assert "runs in a terminal outside herdr" in sessions.ensure_coordinator(project)
    assert sessions.wake(project, "coordinator") == "coordinator: told already"
    assert "terminal pid" in "\n".join(sessions.rows(project))
    assert "left open" in sessions.close(project, "coordinator", "by hand")


def test_a_terminal_coordinator_whose_process_is_gone_is_ended(project, rl, execs):
    with pytest.raises(Exec):
        sessions.exec_coordinator(project)
    with project.write() as tx:
        s = sessions.open_record(tx, "coordinator")
        tx.update(s["id"], {"terminal": {**s["terminal"], "pid": 2 ** 22 + 12345}})
    assert sessions.terminal_coordinator(project) is None
    with project.read() as tx:
        assert sessions.open_record(tx, "coordinator") is None
    # the next one goes on with its conversation
    with pytest.raises(Exec):
        sessions.exec_coordinator(project)
    assert "--resume" in execs[1][1]


def test_terminal_reopen_does_not_resume_an_older_conversation_when_the_last_started_without_an_id(project, execs):
    first, second = project.project.config["models"]["coordinator"][:2]
    for chosen, other in ((first, second), (second, first), (first, second)):
        project.project.config["models"]["coordinator"] = [chosen, other]
        with pytest.raises(Exec):
            sessions.exec_coordinator(project)
        with project.read() as tx:
            row = sessions.open_record(tx, "coordinator")
        assert row["entry"] == chosen
        if chosen == second:  # Codex's session id normally arrives via a hook, which the fake exec never runs
            assert not row.get("host_session_id")
        sessions.close(project, "coordinator", "by hand", force=True)
    before, after = execs[0][1], execs[-1][1]
    assert "--resume" not in after
    assert after[after.index("--session-id") + 1] != before[before.index("--session-id") + 1]


def test_a_terminal_preflight_failure_leaves_no_conversation_to_resume(project, execs, monkeypatch):
    def locked(*args):
        raise RLError("LOCKED", "the research store stayed busy")

    with monkeypatch.context() as fault:
        fault.setattr(sessions.inbox, "for_recipient", locked)
        with pytest.raises(RLError, match="the research store stayed busy"):
            sessions.exec_coordinator(project)
    assert not execs
    with project.read() as tx:
        assert not tx.all("Session", name="coordinator")
    with pytest.raises(Exec):
        sessions.exec_coordinator(project)
    assert "--session-id" in execs[0][1] and "--resume" not in execs[0][1]


# -- the commit rl start makes (design 12-01, H1) ---------------------------------------------------------------


def test_the_start_commit_takes_the_project_directory_and_not_what_the_user_staged_elsewhere(tmp_path):
    from conftest import git

    from smooth_research.cli import _commit_all
    parent = tmp_path / "parent"
    parent.mkdir()
    git(parent, "init", "-q", "-b", "main")
    (parent / "base.txt").write_text("base\n")
    git(parent, "add", "-A")
    git(parent, "commit", "-qm", "base")
    root = parent / "proj"
    root.mkdir()
    (root / "plan.md").write_text("# plan\n")
    (parent / "other.txt").write_text("the user's work\n")
    git(parent, "add", "other.txt")  # staged, and not the project's
    assert "committed the working tree" in _commit_all(root)
    assert git(parent, "show", "--name-only", "--format=", "HEAD").split() == ["proj/plan.md"]
    assert git(parent, "diff", "--cached", "--name-only").split() == ["other.txt"]  # still staged, still uncommitted
    assert _commit_all(root) == "nothing new to commit"  # the user's staged file is not "new" in the project
    assert git(parent, "diff", "--cached", "--name-only").split() == ["other.txt"]


def test_a_project_directory_that_git_ignores_is_said_so(tmp_path):
    from conftest import git

    from smooth_research.cli import _commit_all
    parent = tmp_path / "parent"
    (parent / "proj").mkdir(parents=True)
    git(parent, "init", "-q", "-b", "main")
    (parent / ".gitignore").write_text("proj/\n")
    git(parent, "add", "-A")
    git(parent, "commit", "-qm", "base")
    (parent / "proj" / "plan.md").write_text("# plan\n")
    said = _commit_all(parent / "proj")
    assert said.startswith("not committed: git ignores the project directory")
    assert git(parent, "log", "--oneline").count("\n") == 0  # still the one commit


def test_init_expands_a_home_directory_in_its_dir_as_bin_rl_does(rl, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert rl("init", "--dir=~/p")[0] == 0  # not expanded by any shell: written as one argument
    assert (tmp_path / "p" / "smooth-research.yaml").is_file() and not (tmp_path / "~").exists()


def test_two_different_plans_started_at_once_leave_the_plan_of_the_one_that_registered_it(tmp_path, monkeypatch):
    """Review 1 round 3, new high 1: the start that loses the race to another plan changes nothing visible; the object
    sealed, the plan source and docs/plan.md are all the winner's."""
    from smooth_research import documents, research
    from smooth_research.project import Project, load_config
    from smooth_research.util import RLError
    root = tmp_path / "p"
    root.mkdir()
    (tmp_path / "A.md").write_text("# plan A\n")
    (tmp_path / "B.md").write_text("# plan B\n")
    research.init_config(root)
    project = Project(root.resolve(), load_config(root.resolve()))
    real, ran = documents.prepare, []

    def prepare_after_a_won(project_, path, doc_type):  # B has read its file and checked: A starts and finishes
        if not ran:
            ran.append(1)
            research.start_project(Project(root.resolve(), load_config(root.resolve())), str(tmp_path / "A.md"))
        return real(project_, path, doc_type)
    monkeypatch.setattr(documents, "prepare", prepare_after_a_won)
    with pytest.raises(RLError) as exc:
        research.start_project(project, str(tmp_path / "B.md"))
    assert exc.value.code == "CONFLICT" and "different plan" in exc.value.message
    assert (root / "docs" / "plan.md").read_text() == "# plan A\n"  # the loser did not touch what is visible
    from smooth_research.store import Store
    with Store(project, "test").read() as tx:
        meta = tx.meta()
        rev = tx.require(meta["plan_ref"])
    assert meta["plan_source"] == str(tmp_path / "A.md")
    assert (root / rev["object_path"]).read_text() == "# plan A\n"
    # the same plan started again by another process is the same project, as before
    research.start_project(project, str(tmp_path / "A.md"))


def test_start_title_is_kept_in_the_configuration_as_a_valid_key_and_an_older_project_keeps_its_meta_title(tmp_path, rl,
                                                                                                          monkeypatch):
    from smooth_research import research
    from smooth_research.project import Project, load_config, config_warnings
    root = tmp_path / "p"
    root.mkdir()
    (root / "plan.md").write_text("# plan\n")
    research.init_config(root)
    project = Project(root.resolve(), load_config(root.resolve()))
    research.start_project(project, str(root / "plan.md"), '  The "toy" study  ')
    text = (root / "smooth-research.yaml").read_text()
    assert text.count("\ntitle: ") == 1 and "# Smooth Research configuration" in text  # a line added, the comments stay
    config = load_config(root.resolve())
    assert config["title"] == 'The "toy" study' and not [w for w in config_warnings(config) if "title" in w]
    monkeypatch.chdir(root)
    ok(rl("view"))
    assert "The &quot;toy&quot; study" in (root / "docs" / "research.html").read_text(encoding="utf-8") or \
        'The "toy" study' in (root / "docs" / "research.html").read_text(encoding="utf-8")
    research.start_project(Project(root.resolve(), load_config(root.resolve())), str(root / "plan.md"), "Renamed")
    assert (root / "smooth-research.yaml").read_text().count("\ntitle: ") == 1  # replaced, not added again
    assert load_config(root.resolve())["title"] == "Renamed"
    # a project made by an older version: its title is in Meta only
    (root / "smooth-research.yaml").write_text("version: 1\n")
    from smooth_research.store import Store
    with Store(Project(root.resolve(), load_config(root.resolve())), "t").write() as tx:
        tx.set_meta(title="Older title")
    ok(rl("view"))
    assert "Older title" in (root / "docs" / "research.html").read_text(encoding="utf-8")
