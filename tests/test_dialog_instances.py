"""Which dialog is which (design 2026-12-01, B2, B5): the identity of a dialog is a signature taken from its whole screen
(the question above the options and what it is about, the options' labels), kept with the record that notes it; the
line that tells a human how to decide it is never an identity; an answer is for the instance the coordinator was told
of (--dialog) and is checked against the records and the screen before each key and before the Enter."""

import flow
from flow import ok
from test_dialogs import Dialog, at, blocked  # noqa: F401  (the dialog on a pane's screen)
from test_quiet import live
from test_watch import S, fake, opened  # noqa: F401  (the fake herdr)

from smooth_research import launch, sessions, watch


def dialog_events(project):
    with project.read() as tx:
        return [e["id"] for e in tx.events("session.dialog", S)]


def test_another_question_over_the_same_last_line_and_options_is_another_dialog(project, rl, fake, at):
    flow.approved(project, rl)
    blocked(project, fake, at, Dialog("Export figure A?\nChoose a format", ["PDF", "PNG"]))
    [first] = dialog_events(project)
    at["set"](Dialog("Export figure B?\nChoose a format", ["PDF", "PNG"]))  # the question above the shared line differs
    watch.beat(project)
    assert len(dialog_events(project)) == 2 and opened(project)[S]["needs_decision_id"] != first
    at["set"](Dialog("Export figure B?\nChoose a format", ["PDF", "PNG"], selected=1))  # redrawn: another option selected
    watch.beat(project)
    assert len(dialog_events(project)) == 2


def test_the_screen_of_a_framed_dialog_is_read_through_its_frame_and_its_footer_is_no_part_of_it():
    framed = ("╭──────────────────────────────╮\n│ Bash command                 │\n│   rm -rf build               │\n"
              "│ Do you want to proceed?      │\n│ ❯ 1. Yes                     │\n│   2. No                      │\n"
              "╰──────────────────────────────╯\n  Esc to cancel · Tab to amend")
    again = framed.replace("❯ 1. Yes ", "  1. Yes ").replace("  2. No ", "❯ 2. No ").replace(
        "Tab to amend", "Tab to amend (1m 3s)")
    other = framed.replace("rm -rf build", "rm -rf data")
    assert launch.dialog_signature(framed) and launch.dialog_signature(framed) == launch.dialog_signature(again)
    assert launch.dialog_signature(other) != launch.dialog_signature(framed)  # the same question over another command
    assert launch.dialog_signature("Press enter to continue (1)") is None  # no options: judged the same as before


def test_a_numbered_list_in_the_conversation_above_is_not_the_dialogs_options():
    over = "The plan:\n1. read\n2. write\n\nDo you want to proceed?\n❯ 1. Yes\n  2. No"
    under = "The plan:\n1. read\n2. write\n3. test\n\nDo you want to proceed?\n❯ 1. Yes\n  2. No"
    assert launch.dialog_signature(over) != launch.dialog_signature(under)  # the conversation above is part of the question
    assert launch.dialog_signature(over) == launch.dialog_signature(over.replace("❯ 1. Yes", "  1. Yes").replace(
        "  2. No", "❯ 2. No"))


def test_a_dialog_noted_when_the_session_opened_is_the_one_the_next_observation_sees(project, rl, fake, monkeypatch, at):
    """The record keeps what the screen showed and its signature, not the line that told a human how to decide it: the
    next beat finds the same dialog, and an answer right after the opening is for it."""
    flow.tree(project, rl)
    live(project, fake)
    screen = Dialog("Do you want to proceed?", ["Yes", "No"]).screen()
    real = launch.start_agent
    monkeypatch.setattr(launch, "start_agent", lambda store, s, resume=None: {
        **real(store, s, resume=resume), "waiting": "scientist-H1 waits at a dialog (…): decide it: rl agent dialog ..",
        "dialog": screen})
    out = sessions.open_session(project, S, [])
    assert "waits at a dialog" in out and "decide it" in out  # the human line is the command's output ...
    row = opened(project)[S]
    assert row["needs_decision"] == launch.excerpt(screen, 300) and row["needs_decision_sig"]  # ... not the record's
    fake.set(row["herdr_pane"], "blocked")
    watch.beat(project)
    assert len(dialog_events(project)) == 1 and opened(project)[S]["needs_decision_id"] == row["needs_decision_id"]
    ok(rl("agent", "answer", S, "Yes", "--dialog", row["needs_decision_id"], "--reason", "go", who="coordinator"))
    assert at["d"].confirmed == "Yes"


def test_the_item_names_the_instance_and_an_answer_for_another_instance_presses_nothing(project, rl, fake, at):
    flow.approved(project, rl)
    pane = blocked(project, fake, at, Dialog("Export figure A?", ["Yes", "No"]))
    [item] = [i for i in flow.items(project, "coordinator") if i.type == "session-needs-decision"]
    first = item.extra["rev"]
    assert f"--dialog {first} " in item.cmd and first in ok(rl("agent", "dialog", S))
    at["set"](Dialog("Export figure B?", ["Yes", "No"]))  # the observer sees B before the coordinator acts on A
    fake.set(pane, "working")
    fake.set(pane, "blocked")
    watch.beat(project)
    second = opened(project)[S]["needs_decision_id"]
    assert second != first
    code, out, err = rl("agent", "answer", S, "Yes", "--dialog", first, "--reason", "export A", who="coordinator")
    assert code == 3 and "another dialog than the one you were told of" in err and second in err
    assert at["d"].pressed == [] and at["d"].confirmed is None
    assert opened(project)[S]["needs_decision_id"] == second  # B is still recorded, still to be decided
    ok(rl("agent", "answer", S, "Yes", "--dialog", second, "--reason", "export B", who="coordinator"))  # its own answer
    assert at["d"].confirmed == "Yes"


def test_a_dialog_that_went_and_came_back_with_the_same_text_is_not_answered_for_the_old_instance(project, rl, fake, at):
    flow.approved(project, rl)
    pane = blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    first = opened(project)[S]["needs_decision_id"]
    fake.set(pane, "idle")  # answered by someone else: gone ...
    watch.beat(project)
    at["set"](Dialog("Do you want to proceed?", ["Yes", "No"]))  # ... and the same question, a new instance
    fake.set(pane, "blocked")
    watch.beat(project)
    assert opened(project)[S]["needs_decision_id"] != first
    code, _, err = rl("agent", "answer", S, "Yes", "--dialog", first, "--reason", "the old one", who="coordinator")
    assert code == 3 and "another dialog than the one you were told of" in err and at["d"].pressed == []


def test_an_answer_for_a_dialog_that_is_gone_says_so_and_presses_nothing(project, rl, fake, at):
    flow.approved(project, rl)
    pane = blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    first = opened(project)[S]["needs_decision_id"]
    fake.set(pane, "idle")
    watch.beat(project)  # nothing is recorded now
    code, _, err = rl("agent", "answer", S, "Yes", "--dialog", first, "--reason", "late", who="coordinator")
    assert code == 3 and "none is recorded now" in err and at["d"].pressed == []


def test_an_instance_that_changes_between_two_keys_stops_the_answer_even_when_the_screen_looks_the_same(
        project, rl, fake, at):
    flow.approved(project, rl)
    blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    sid = opened(project)[S]["id"]
    d = at["d"]
    real_key = d.key

    def a_new_instance_is_noted_after_the_first_key(name):
        real_key(name)
        if len(d.pressed) == 1:  # the dialog went and came again with the same text; the observer noted it
            with project.write() as tx:
                eid = tx.event("session.dialog", S, "Do you want to proceed?")
                tx.update(sid, {"needs_decision_id": eid})
    d.key = a_new_instance_is_noted_after_the_first_key
    code, _, err = rl("agent", "answer", S, "No", "--reason", "x", who="coordinator")
    assert code == 3 and "changed before it was confirmed" in err and d.pressed == ["down"] and d.confirmed is None


# -- B7: the conversation's id of a session whose start-up dialog someone handled -------------------------------------------


def test_a_session_with_no_host_session_id_is_asked_for_it_once_when_it_is_first_at_rest_and_resumes_with_it(
        project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    row = opened(project)[S]
    codex = "codex:gpt-6.2-astra@high"
    with project.write() as tx:  # a Codex session opened at a dialog that was handled by hand: no id anywhere
        tx.update(row["id"], {"host": "codex", "entry": codex, "host_session_id": None})
    asked = []
    monkeypatch.setattr(launch, "status_id", lambda pane, host, **kw: asked.append((pane, host)) or "cdx-0001")
    watch.beat(project)  # at rest, at no dialog: its status command shows the id
    assert asked == [(row["herdr_pane"], "codex")] and opened(project)[S]["host_session_id"] == "cdx-0001"
    watch.beat(project)
    watch.beat(project)
    assert len(asked) == 1  # once
    with project.read() as tx:
        assert len(tx.events("session.id", S)) == 1
    ok(rl("session", "close", S, "--force"))
    project.project.config["models"]["scientist"] = [codex]
    sessions.open_session(project, S, [])
    assert fake.agents[opened(project)[S]["herdr_pane"]]["args"][:2] == ["resume", "cdx-0001"]  # the same conversation


def test_the_id_is_not_asked_while_a_dialog_is_up_nor_of_a_session_the_user_talks_to(project, rl, fake, monkeypatch, at):
    flow.approved(project, rl)
    row = opened(project)[S]
    with project.write() as tx:
        tx.update(row["id"], {"host": "codex", "entry": "codex:gpt-6.2-astra@high", "host_session_id": None})
    asked = []
    monkeypatch.setattr(launch, "status_id", lambda pane, host, **kw: asked.append(pane) or "cdx-0002")
    blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    watch.beat(project)
    assert asked == []  # a dialog is up: nothing is typed
    live(project, fake, "codex")  # the coordinator is the user's to talk to
    fake.set("w1:p7", "idle")
    watch.beat(project)
    assert asked == []
