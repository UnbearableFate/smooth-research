"""Whether a session's agent lives (design 2026-12-01, B1): an agent found by its name is the session's wherever it lives; a
usage limit shown on a screen does not hide that its agent is gone, and belongs to the session record that saw it."""

import json

import flow
from flow import ok
from test_watch import S, fake, opened  # noqa: F401  (the fake herdr)

from smooth_research import herdr, launch, observe, sessions, watch

BANNER = "I'll continue after this.\n\nYou've hit your limit · resets 3pm\n"


def closed_events(project):
    with project.read() as tx:
        return [e["summary"] for e in tx.events("session.closed", S)]


def test_an_agent_found_by_its_name_in_a_tab_of_the_users_keeps_its_record_open_and_that_tab_is_not_closed(
        project, rl, fake):
    flow.approved(project, rl)
    row = opened(project)[S]
    fake.agents.pop(row["herdr_pane"])  # its pane is gone ...
    fake.tabs.pop(row["herdr_tab"])
    fake.tabs["w1:t9"] = "my own notes"  # ... the agent was moved into a tab the user made
    fake.agents["w1:p9"] = {"name": launch.herdr_name(project, S), "agent_status": "idle", "state_change_seq": 1}
    out = watch.beat(project)
    now = opened(project)[S]
    assert now["id"] == row["id"] and now["herdr_pane"] == "w1:p9" and now["herdr_tab"] == "w1:t9"
    assert closed_events(project) == [] and not any("gone" in a for a in out["actions"])
    assert sessions.liveness(project, [now]) == {S: "in"}  # what rl status says, and what the observer did agree
    assert not any(c[:2] == ("agent", "start") for c in fake.calls[len(fake.calls) - 5:])  # no second agent under its name
    ok(rl("session", "close", S, "--force"))
    assert "w1:t9" in fake.tabs and not any(c[:3] == ("tab", "close", "w1:t9") for c in fake.calls)  # the user's tab stays


def test_a_limited_session_whose_agent_is_gone_is_ended_like_any_other_and_its_work_reopens_it(
        project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    row = opened(project)[S]
    monkeypatch.setattr(herdr, "read", lambda target: BANNER)
    out = watch.beat(project)
    assert any("stopped by its usage limit" in a for a in out["actions"])
    state = json.loads((project.project.state_dir / observe.LIMITS).read_text())
    assert state[S]["session"] == row["id"]  # the episode is this record's
    fake.agents.pop(row["herdr_pane"])  # the agent is gone, and its last screen still said "limit"
    fake.tabs.pop(row["herdr_tab"])
    out = watch.beat(project)  # one beat, not never: nothing is typed to it, but whether it lives is asked
    assert S not in opened(project) and closed_events(project)[-1] == sessions.GONE
    assert any("its agent is gone" in a for a in out["actions"])
    watch.beat(project)
    assert S not in json.loads((project.project.state_dir / observe.LIMITS).read_text())  # its state went with it
    with project.read() as tx:
        assert sessions.undelivered(tx, project.project.config, S)  # what waits was told nothing that counts


def test_a_session_of_the_same_name_opened_after_a_limited_one_closed_starts_with_no_limit_to_remind_it_of(
        project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    first = opened(project)[S]
    monkeypatch.setattr(herdr, "read", lambda target: BANNER)
    watch.beat(project)
    assert json.loads((project.project.state_dir / observe.LIMITS).read_text())[S]["session"] == first["id"]
    ok(rl("session", "close", S, "--force"))  # closed between two beats, and the work opens it again at once
    sessions.open_session(project, S, [])
    second = opened(project)[S]
    assert second["id"] != first["id"]
    monkeypatch.setattr(herdr, "read", lambda target: "$ \n")  # the new session has no limit
    n = len(fake.prompts)
    out = watch.beat(project)
    assert not any("usage limit" in a for a in out["actions"])
    assert not any("usage limit has passed" in text for _, text in fake.prompts[n:])
    assert S not in json.loads((project.project.state_dir / observe.LIMITS).read_text())
