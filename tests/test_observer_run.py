"""The resident observer does not stop for a beat that fails, sees the project's rl before it works, and is known to
run only while its process does (design 2026-12-01, A2)."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_pin import _fake_plugin, panes  # noqa: F401  (the fake herdr)

from smooth_research import launch, watch
from smooth_research.util import RLError, now_utc


@pytest.fixture
def stopped_after(monkeypatch):
    """watch.run for a few beats of no waiting: sleep() counts them and the last one is the user's Ctrl-C."""
    def arm(beats: int, each=lambda n: None):
        slept = []

        def sleep(seconds):
            slept.append(seconds)
            each(len(slept))
            if len(slept) == beats:
                raise KeyboardInterrupt
        monkeypatch.setattr(watch.time, "sleep", sleep)
        return slept
    return arm


def test_a_beat_that_raises_anything_is_said_once_and_the_observer_goes_on(project, stopped_after, monkeypatch, capsys):
    """After a switch to a newer records library the old observer's next beat fails to open them (LatticeIOError, not
    an RLError): it used to end there."""
    failures = iter([ValueError("boom"), ValueError("boom"), OSError(28, "No space left on device"), RLError("LOCKED", "busy")])

    def beat(store):
        raise next(failures)
    monkeypatch.setattr(watch, "beat", beat)
    slept = stopped_after(5)
    out = watch.run(project)
    assert out["summary"] == "stopped" and len(slept) == 5  # every beat was tried
    said = capsys.readouterr().out
    assert said.count("the beat failed (ValueError: boom)") == 1  # the same trouble is not said at every beat
    assert "OSError: [Errno 28] No space left on device" in said and "LOCKED" not in said.replace("RLError: busy", "")
    assert "RLError: busy" in said  # a different one is said again


def test_the_same_trouble_is_said_again_after_a_while(project, stopped_after, monkeypatch, capsys):
    monkeypatch.setattr(watch, "REPEAT_S", 0.0)
    monkeypatch.setattr(watch, "beat", lambda store: (_ for _ in ()).throw(ValueError("boom")))
    stopped_after(3)
    watch.run(project)
    assert capsys.readouterr().out.count("the beat failed (ValueError: boom)") == 3


def test_what_the_heartbeat_or_the_configuration_raise_does_not_end_it_either(project, stopped_after, monkeypatch, capsys):
    monkeypatch.setattr(watch, "beat", lambda store: {"actions": [], "summary": "nothing to do"})

    def no_space(store):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(watch, "write_heartbeat", no_space)
    slept = stopped_after(3)
    assert watch.run(project)["summary"] == "stopped" and len(slept) == 3
    assert "the heartbeat could not be written (OSError" in capsys.readouterr().out


def test_a_heartbeat_that_cannot_be_written_does_not_skip_the_beat_beside_it(project, stopped_after, monkeypatch, capsys):
    """Only the heartbeat's own write failed (an I/O error on one file): the beat, which checks whether the agents live and
    tells what is not told, is run all the same, every time (design 2026-12-01, A2)."""
    beats = []
    monkeypatch.setattr(watch, "beat", lambda store: beats.append(1) or {"actions": [], "summary": "nothing to do"})

    def broken(store):
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(watch, "write_heartbeat", broken)
    slept = stopped_after(4)
    assert watch.run(project)["summary"] == "stopped" and len(slept) == 4
    assert len(beats) == 4  # a beat for each, none lost to the file that could not be written
    said = capsys.readouterr().out
    assert said.count("the heartbeat could not be written (OSError: [Errno 5] Input/output error)") == 1  # said once


def test_the_project_rl_is_followed_before_the_beat_so_a_beat_that_fails_every_time_cannot_prevent_it(
        project, tmp_path, stopped_after, monkeypatch):
    old, new = _fake_plugin(tmp_path / "old", "oooo-1"), _fake_plugin(tmp_path / "new", "nnnn-1")
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", old)
    monkeypatch.setenv("SMOOTH_RESEARCH_BUILD", "oooo-1")
    monkeypatch.setattr(sys, "argv", ["rl", "--project", str(project.project.root), "watch", "run"])
    order, execs = [], []

    def beat(store):
        order.append("beat")
        raise ValueError("the records do not open")

    def execv(path, argv):
        order.append("exec")
        execs.append(path)
        raise OSError("not here")
    monkeypatch.setattr(watch, "beat", beat)
    monkeypatch.setattr(watch.os, "execv", execv)
    stopped_after(4, lambda n: launch.write_pin(project.project, new) if n == 1 else None)
    watch.run(project)
    assert execs == [new]  # chosen while it ran: seen at the second beat that found it so, though every beat failed
    assert order.index("exec") < len(order) - 1 and order[0] == "beat"  # and before that beat's own work


def write_beat(project, **values):
    path = watch.heartbeat_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"at": now_utc(), "generation": watch.GENERATION, **values}))


def test_the_heartbeat_names_its_host(project):
    watch.write_heartbeat(project)
    beat = watch.heartbeat(project)
    assert beat["host"] == socket.gethostname() and beat["pid"] == os.getpid()


@pytest.fixture
def gone_pid():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def test_a_fresh_heartbeat_of_a_process_that_exited_does_not_make_the_observer_alive(project, gone_pid):
    """Review of the plan, round 3: the old observer's last heartbeat is fresh, the observer is not: rl resume must open
    a new one, not wait for the heartbeat to age."""
    me = socket.gethostname()
    write_beat(project, pid=gone_pid, host=me, proc_start="1")
    assert not watch.alive(project)
    write_beat(project, pid=os.getpid(), host=me, proc_start=watch.proc_start(os.getpid()))
    assert watch.alive(project)
    write_beat(project, pid=os.getpid(), host=me, proc_start="1")  # a pid that is another process now
    assert not watch.alive(project)


def test_a_heartbeat_of_another_host_is_judged_by_its_freshness_alone(project, gone_pid):
    write_beat(project, pid=gone_pid, host="another-host", proc_start="1")
    assert watch.alive(project)  # its pid means nothing here
    write_beat(project, pid=gone_pid, host="another-host", proc_start="1", at="2020-01-01T00:00:00+00:00")
    assert not watch.alive(project)


def test_a_heartbeat_of_0_7_0_which_names_no_host_is_this_machines(project, gone_pid):
    """0.7.0 wrote {pid, proc_start, build, rl, argv, pane, at, generation}: no host. Observers are opened here, by rl
    start and rl resume; after a switch the one that just exited must not count as running for five minutes."""
    seven = {"proc_start": "1", "build": "dev", "rl": "/old/bin/rl", "argv": ["watch", "run"], "pane": "w1:p5"}
    write_beat(project, pid=gone_pid, **seven)
    assert not watch.alive(project)
    write_beat(project, pid=os.getpid(), **{**seven, "proc_start": watch.proc_start(os.getpid())})
    assert watch.alive(project)


def test_rl_resume_opens_a_new_observer_after_the_old_one_exited(project, panes, gone_pid):
    write_beat(project, pid=gone_pid, proc_start="1", build="dev", rl="/old/bin/rl", argv=["watch", "run"], pane="w1:p5")
    assert watch.start(project) == "the observer started in tab w1:t11"
