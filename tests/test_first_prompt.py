"""A session's first prompt (design 2026-12-01, B4): what it shows is what is noted as told, and a session opened at a dialog
gets it once the dialog is answered and the agent is at rest, even when nothing waits on it yet."""

import flow
from flow import ok
from test_dialogs import Dialog, at, blocked  # noqa: F401  (the dialog on a pane's screen)
from test_watch import S, fake, opened  # noqa: F401  (the fake herdr)

from smooth_research import herdr, inbox, sessions, watch


def test_the_first_prompt_notes_as_told_the_items_it_shows_and_the_rest_are_told_at_the_next_look(
        project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    ok(rl("session", "close", S, "--force"))
    monkeypatch.setattr(herdr, "problem", lambda: "no herdr here")  # nobody can be told: the questions only wait
    for n in range(5):
        ok(rl("question", "--to", S, "--on", "T-0001", "--text", f"question {n}?", who="coordinator"))
    monkeypatch.setattr(herdr, "problem", lambda: None)
    with project.read() as tx:
        waiting = inbox.has_work(inbox.for_recipient(tx, project.project.config, S))
    assert len(waiting) > sessions.FIRST_ITEMS
    sessions.open_session(project, S)
    first = fake.prompts[-1][1]
    shown = [i for i in waiting if sessions.notice_line(i) in first]
    assert len(shown) == sessions.FIRST_ITEMS  # the prompt shows three ...
    assert set(opened(project)[S]["told"]) == {i.key() for i in shown}  # ... and three are noted as told, not all
    n = len(fake.prompts)
    watch.beat(project)  # the others are typed as the next notice
    rest = [i for i in waiting if i not in shown]
    assert all(sessions.notice_line(i) in fake.prompts[n][1] for i in rest[:sessions.SHOWN])
    assert set(opened(project)[S]["told"]) == {i.key() for i in waiting}


def test_a_session_answered_out_of_its_start_up_dialog_while_working_gets_its_first_prompt_when_it_is_at_rest(
        project, rl, fake, at):
    flow.approved(project, rl)
    sid = opened(project)[S]["id"]
    with project.write() as tx:  # opened at a dialog: nothing was typed to it, and nothing waits on it
        tx.update(sid, {"last_prompt_at": None})
    pane = blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    real_key = at["d"].key

    def answered(name):  # the agent goes on once the dialog is confirmed: herdr sees it working for a moment
        real_key(name)
        if name == "enter":
            fake.set(pane, "working")
    at["d"].key = answered
    n = len(fake.prompts)
    out = ok(rl("agent", "answer", S, "Yes", "--reason", "it is the project's folder", who="coordinator"))
    assert at["d"].confirmed == "Yes" and "its first prompt" not in out  # not at rest yet: nothing typed
    assert not [t for p, t in fake.prompts[n:] if p == pane]
    fake.set(pane, "idle")
    out = watch.beat(project)  # at rest: the observer types it
    typed = [t for p, t in fake.prompts[n:] if p == pane and f"You are {S}" in t]
    assert len(typed) == 1 and any("its first prompt typed" in a for a in out["actions"])
    assert opened(project)[S]["last_prompt_at"]
    watch.beat(project)
    watch.beat(project)
    assert len([t for p, t in fake.prompts[n:] if p == pane and f"You are {S}" in t]) == 1  # once


def test_a_session_nobody_typed_to_is_not_given_its_first_prompt_while_a_dialog_is_up(project, rl, fake, at):
    flow.approved(project, rl)
    sid = opened(project)[S]["id"]
    with project.write() as tx:
        tx.update(sid, {"last_prompt_at": None})
    pane = blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    n = len(fake.prompts)
    watch.beat(project)
    watch.beat(project)
    assert not [t for p, t in fake.prompts[n:] if p == pane]
