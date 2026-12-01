"""Who typed in the coordinator's pane (design 2026-12-01, B3): only the UserPromptSubmit hook says the user did. A change
of the agent's state is no evidence (its own turn ends too); a host without that hook gets a quiet period from the
changes the observer saw, kept in the observer's own file; rl's own notices are not the user."""

import json
import socket

import flow
import pytest
from flow import ok
from test_watch import _live_coordinator, fake, opened  # noqa: F401  (the fake herdr)

from smooth_research import hooks, inbox, launch, observe, sessions, watch
from smooth_research.util import now_utc

C = "coordinator"


def coordinator_row(project, host="claude"):
    with project.write() as tx:
        sid = tx.next_id("Session")
        name = launch.herdr_name(project, C)
        tx.create("Session", {"id": sid, "name": C, "role": C, "subject": "project", "host": host,
                              "entry": f"{host}:m", "status": "open", "cwd": str(project.project.root),
                              "herdr_pane": "w1:p7", "herdr_tab": "w1:t7"})
    return sid


def live(project, fake, host="claude"):
    sid = coordinator_row(project, host)
    _live_coordinator(project, fake)
    return sid


def last_user_at(project):
    with project.read() as tx:
        return sessions.open_record(tx, C).get("last_user_at")


@pytest.mark.parametrize("host", ["claude", "codex", "pi"])
def test_a_change_of_the_agents_state_is_never_taken_for_the_user_typing(project, rl, fake, host):
    flow.approved(project, rl)
    live(project, fake, host)
    for status in ("working", "idle", "working", "idle"):
        fake.set("w1:p7", status)
        watch.beat(project)
    assert last_user_at(project) is None


def test_a_host_without_the_prompt_hook_is_left_alone_for_the_quiet_period_after_a_change(project, rl, fake):
    flow.approved(project, rl)
    live(project, fake, "pi")
    ok(rl("request", "--stuck", "s", "--options", "o", "--recommend", "r", "--task", "T-0001", who="scientist-H1"))
    n = len(fake.prompts)
    fake.set("w1:p7", "working")
    fake.set("w1:p7", "idle")  # a change, then at rest: the user may have typed (or its turn ended)
    watch.beat(project)  # sees the change
    assert len(fake.prompts) == n  # nothing typed into its pane for now
    assert "the user is talking" in sessions.wake(project, C)
    state = json.loads((project.project.state_dir / sessions.CHANGES).read_text())
    assert state[C]["seq"] and last_user_at(project) is None  # the records never say the user typed
    state[C]["at"] = "2000-01-01T00:00:00+00:00"  # the quiet period has passed
    (project.project.state_dir / sessions.CHANGES).write_text(json.dumps(state))
    watch.beat(project)
    assert len(fake.prompts) > n  # now it is told


def test_the_quiet_of_a_hookless_host_is_in_the_observers_file_and_not_in_the_records(project, rl, fake):
    flow.approved(project, rl)
    live(project, fake, "pi")
    with project.read() as tx:
        before = tx.meta()["data_version"]
    fake.set("w1:p7", "working")
    watch.beat(project)
    assert (project.project.state_dir / sessions.CHANGES).is_file()
    assert last_user_at(project) is None


def test_the_hook_notes_the_user_before_it_works_out_what_is_new(project, rl, fake, monkeypatch):
    ok(rl("session", "open", C))
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", C)

    def too_slow(tx, config):
        raise TimeoutError("the host kills the hook here")
    monkeypatch.setattr(inbox, "all_items", too_slow)
    out = hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root), "prompt": "hello"}))
    assert "systemMessage" in out  # the computing failed ...
    assert last_user_at(project)  # ... and the user's word was noted all the same


def test_a_prompt_that_is_one_of_rls_own_notices_is_not_the_user(project, rl, fake, monkeypatch):
    ok(rl("session", "open", C))
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", C)
    for notice in (f"{sessions.NOTICE} low disk: / 3 GB (1%). Free space before jobs fail", "[smooth-research] new items"):
        assert hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root), "prompt": notice})) == {}
    assert last_user_at(project) is None
    hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root), "prompt": "a word of the user's"}))
    assert last_user_at(project)


def test_the_observers_health_reminder_starts_with_the_notice_the_hook_knows(project, rl, fake, monkeypatch):
    import shutil
    from collections import namedtuple
    flow.approved(project, rl)
    live(project, fake)
    usage_t = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage_t(1000e9, 992e9, 8e9))
    watch.beat(project)
    typed = [text for pane, text in fake.prompts if pane == "w1:p7"]
    assert typed and all(not t.startswith("[rl observer]") for t in typed)
    assert any(t.startswith(sessions.NOTICE) and "low disk" in t for t in typed)
