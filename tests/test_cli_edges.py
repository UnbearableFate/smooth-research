"""The edges of the command line (design 12-01, H6, H7): a malformed --param is a usage error, a reader that closes the
pipe is no error, and a step of rl start / rl resume that fails is said while the others go on."""

from __future__ import annotations

import json
import subprocess
import sys

import flow
import pytest
from flow import ok

from smooth_research import herdr, sessions, watch
from smooth_research.util import RLError


def test_a_param_that_is_not_name_value_is_a_usage_error_before_anything_runs(project, rl, capsys):
    flow.dispatched(project, rl)
    with pytest.raises(SystemExit) as exc:
        rl("run", "register", "--task", "T-0002", "--request-id", "p1", "--trial", "--param", "nonsense", who="researcher-T-0002")
    assert exc.value.code == 2
    assert "is not NAME=VALUE" in capsys.readouterr().err
    with project.read() as tx:
        assert not tx.all("Run")  # nothing was recorded
    out = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "p2", "--trial", "--param",
                           "a=b=c", "--param", "x= y ", who="researcher-T-0002")))
    with project.read() as tx:
        spec = tx.require(out["run"])["spec"]
    assert spec["params"] == {"a": "b=c", "x": " y "}  # the value is what follows the first =


def test_a_reader_that_closes_the_pipe_is_no_error_and_the_command_that_wrote_exits_0(project):
    """The writer's own exit code, as a script with pipefail reads it (a command that succeeded is not run again because
    its reader left): for a long output and for one short enough to be written only when it is flushed."""
    for argv, writes in (("['status']", False), ("['upgrade', '--note', 'pipe probe']", True)):
        code = f"import sys\nfrom smooth_research.cli import main\nsys.exit(main({argv}))\n"
        done = subprocess.run(["bash", "-c", f"set -o pipefail; {sys.executable} -c \"{code}\" | head -n 0; "
                                             "echo \"writer=${PIPESTATUS[0]}\""],
                              cwd=project.project.root, capture_output=True, text=True, timeout=60)
        assert "writer=0" in done.stdout, (argv, done.stdout, done.stderr)
        assert "Traceback" not in done.stderr and "unexpected error" not in done.stderr and "Exception ignored" not in done.stderr, done.stderr
    with project.read() as tx:
        assert len([e for e in tx.events("project.adjusted") if "pipe probe" in (e.get("summary") or "")]) == 1  # once


@pytest.fixture
def herdr_here(monkeypatch):
    monkeypatch.setattr(herdr, "problem", lambda: None)
    monkeypatch.setattr(sessions, "wake_all", lambda store, names: [])


def test_an_observer_that_cannot_be_started_is_said_as_a_field_and_the_rest_of_resume_is_kept(project, rl, monkeypatch,
                                                                                              herdr_here):
    monkeypatch.setattr(sessions, "ensure_coordinator", lambda store: "the coordinator is open")

    def fails(store):
        raise RLError("INTERNAL", "herdr could not make a tab")
    monkeypatch.setattr(watch, "start", fails)
    out = json.loads(ok(rl("--json", "resume")))
    assert out["errors"] == ["the observer was not started: herdr could not make a tab"]
    assert "the coordinator is open" in out["summary"] and "the observer was not started" in out["summary"]
    assert len(out["summary"].splitlines()) > 3  # and the status that follows is there


def test_a_coordinator_that_cannot_be_opened_does_not_stop_the_sessions_with_work_from_being_told(project, rl,
                                                                                                  monkeypatch,
                                                                                                  herdr_here):
    told = []

    def opens_nothing(store):
        raise OSError("no tab")
    monkeypatch.setattr(sessions, "ensure_coordinator", opens_nothing)
    monkeypatch.setattr(sessions, "wake_all", lambda store, names: told.append(list(names)) or ["noted"])
    monkeypatch.setattr(watch, "start", lambda store: "the observer is running")
    flow.approved(project, rl)  # the coordinator has work: T-0001 is S's, so scientist-H1 has some
    out = json.loads(ok(rl("--json", "resume")))
    assert out["errors"] == ["the coordinator was not opened: no tab"]
    assert told and "noted" in out["summary"] and "the observer is running" in out["summary"]


def test_task_set_changes_all_it_is_given_in_one_transaction_or_none_of_it(project, rl):
    flow.approved(project, rl)  # T-0001: a hypothesis task with an envelope
    with project.read() as tx:
        before = tx.require("T-0001")["envelope"]
    code, _, err = rl("task", "set", "T-0001", "--envelope", "about 3 node_hours", "--requirement", "x", who="coordinator")
    assert code == 1 and "not a preparation task" in err
    with project.read() as tx:
        assert tx.require("T-0001")["envelope"] == before  # the envelope was not changed first
        assert not [e for e in tx.events("task.envelope", "T-0001")]
    ok(rl("task", "create", "--kind", "prep", "--title", "p", "--requirement", "r", "--done-check", "true",
          who="coordinator"))
    out = ok(rl("task", "set", "T-0002", "--estimate", "0.1 cpu·h", "--requirement", "r2", "--done-check", "false",
                who="coordinator"))
    assert "T-0002 changed" in out
    with project.read() as tx:
        t = tx.require("T-0002")
        assert (t["estimate"], t["requirement"], t["done_check"]) == ("0.1 cpu·h", "r2", "false")
        assert [e["summary"] for e in tx.events("task.estimate", "T-0002")] == ["0.1 cpu·h"]
        assert len(tx.events("task.prep_changed", "T-0002")) == 1
    ok(rl("task", "set", "T-0001", "--envelope", "about 3 node_hours", who="coordinator"))
    with project.read() as tx:
        assert [e["summary"] for e in tx.events("task.envelope", "T-0001")] == ["about 3 node_hours"]  # its own type
    code, _, err = rl("task", "set", "T-0001", who="coordinator")
    assert code == 1 and "give one" in err
