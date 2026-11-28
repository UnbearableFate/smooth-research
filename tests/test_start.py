"""rl start and the coordinator in a terminal outside herdr (design 2026-11-28, 3.2 and 3.3)."""

import os

import pytest

from smooth_research import adapters, sessions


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
