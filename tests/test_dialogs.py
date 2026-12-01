"""A session opened at a dialog tells the coordinator in the same command, and gets its first prompt when the dialog is
answered; an answer is confirmed only for the dialog the coordinator was told of (design 2026-12-01, B4, B5)."""

import flow
import pytest
from flow import ok
from test_quiet import live
from test_watch import S, fake, opened  # noqa: F401  (the fake herdr)

from smooth_research import herdr, launch, sessions, watch
from smooth_research.util import RLError


class Dialog:
    """A dialog on a pane's screen: the options, the one selected; keys move it (the selection wraps) and Enter confirms."""

    def __init__(self, question: str, options: list[str], selected: int = 0):
        self.question, self.options, self.selected, self.confirmed, self.pressed = question, options, selected, None, []

    def screen(self) -> str:
        return "\n".join([self.question, *(f"{'❯' if i == self.selected else ' '} {i + 1}. {o}"
                                           for i, o in enumerate(self.options))])

    def key(self, name: str) -> None:
        self.pressed.append(name)
        if name == "down":
            self.selected = (self.selected + 1) % len(self.options)
        elif name == "up":
            self.selected = (self.selected - 1) % len(self.options)
        elif name == "enter":
            self.confirmed = self.options[self.selected]


@pytest.fixture
def at(monkeypatch):
    """Show a dialog on every pane; returns the Dialog (replace .question/.options to change what is shown)."""
    box = {"d": Dialog("Do you want to proceed?", ["Yes", "No"])}
    monkeypatch.setattr(herdr, "read", lambda target: box["d"].screen())
    monkeypatch.setattr(herdr, "keys", lambda target, *names: [box["d"].key(n) for n in names] and None)
    box["set"] = lambda d: box.__setitem__("d", d)
    return box


def blocked(project, fake, at, dialog):
    pane = opened(project)[S]["herdr_pane"]
    at["set"](dialog)
    fake.set(pane, "blocked")
    watch.beat(project)
    return pane


# -- B4 --------------------------------------------------------------------------------------------------------------------


def test_a_session_opened_at_a_dialog_tells_the_coordinator_in_the_same_command(project, rl, fake, monkeypatch):
    flow.tree(project, rl)
    live(project, fake)  # the coordinator's session, in its pane
    real = launch.start_agent
    monkeypatch.setattr(launch, "start_agent", lambda store, s, resume=None: {
        **real(store, s, resume=resume), "waiting": "Do you want to proceed? / ❯ 1. Yes / 2. No"})
    n = len(fake.prompts)
    out = sessions.open_session(project, "scientist-H1", [])
    assert "waits at a dialog" in out and "the coordinator decides it (rl agent dialog scientist-H1)" in out
    told = [text for pane, text in fake.prompts[n:] if pane == "w1:p7"]  # typed into the coordinator's pane, now
    assert told and "session-needs-decision scientist-H1" in told[0]


def test_the_coordinators_own_dialog_at_opening_is_pointed_to_the_user(project, rl, fake, monkeypatch):
    flow.tree(project, rl)
    real = launch.start_agent
    monkeypatch.setattr(launch, "start_agent", lambda store, s, resume=None: {
        **real(store, s, resume=resume), "waiting": "Trust this folder? / ❯ 1. Yes / 2. No"})
    out = sessions.open_session(project, "coordinator", [])
    assert "yours to answer in its pane (rl status shows it)" in out


def test_after_the_dialog_is_answered_a_session_that_was_never_prompted_gets_its_first_prompt_once(
        project, rl, fake, monkeypatch, at):
    flow.approved(project, rl)
    live(project, fake)
    sid = opened(project)[S]["id"]
    with project.write() as tx:  # opened at a dialog: nothing was typed, its first prompt waits
        tx.update(sid, {"last_prompt_at": None})
    pane = blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    real_key = at["d"].key

    def answered(name):  # the agent goes on once the dialog is confirmed: herdr sees it at rest again
        real_key(name)
        if name == "enter":
            fake.set(pane, "idle")
    at["d"].key = answered
    n = len(fake.prompts)
    out = ok(rl("agent", "answer", S, "Yes", "--reason", "it is the project's folder", who="coordinator"))
    assert at["d"].confirmed == "Yes" and f"{S}: answered 'Yes'" in out
    first = [text for p, text in fake.prompts[n:] if p == pane]
    assert len(first) == 1 and f"You are {S}" in first[0] and "rl pack" in first[0]  # its first prompt, once
    with project.read() as tx:
        assert sessions.open_record(tx, S)["last_prompt_at"]
    fake.set(pane, "blocked")  # another dialog, answered: it was prompted already, nothing is typed again
    at["set"](Dialog("Another?", ["Yes", "No"]))
    watch.beat(project)
    fake.set(pane, "idle")
    n = len(fake.prompts)
    ok(rl("agent", "answer", S, "No", "--reason", "again", who="coordinator"))
    assert not [t for p, t in fake.prompts[n:] if p == pane and f"You are {S}" in t]


def test_a_first_prompt_that_was_typed_is_not_typed_again_by_an_answer(project, rl, fake, at):
    flow.approved(project, rl)
    pane = blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    fake.agents[pane]["agent_status"] = "idle"
    n = len(fake.prompts)
    ok(rl("agent", "answer", S, "No", "--reason", "no", who="coordinator"))
    assert not [t for p, t in fake.prompts[n:] if p == pane and "You are scientist-H1" in t]


# -- B5 --------------------------------------------------------------------------------------------------------------------


def test_an_answer_selects_and_confirms_the_dialog_the_coordinator_was_told_of(project, rl, fake, at):
    flow.approved(project, rl)
    blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    ok(rl("agent", "answer", S, "No", "--reason", "not now", who="coordinator"))
    assert at["d"].confirmed == "No" and at["d"].pressed[-1] == "enter"
    row = opened(project)[S]
    assert row.get("needs_decision") is None and row.get("needs_decision_id") is None  # this dialog is answered


def test_a_dialog_replaced_by_another_with_an_option_of_the_same_name_selected_is_not_confirmed(project, rl, fake, at):
    """Review of the plan: the dialog the coordinator read was A; the screen now shows B, whose option "Yes" is already
    selected, so nothing would have to move and the Enter would have confirmed B."""
    flow.approved(project, rl)
    blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    at["set"](Dialog("Allow editing outside the project?", ["Yes", "Deny"], selected=0))  # replaced, unseen by the observer
    code, out, err = rl("agent", "answer", S, "Yes", "--reason", "go on", who="coordinator")
    assert code == 3 and "another dialog than the one you were told of" in err  # CONFLICT: nothing pressed
    assert at["d"].pressed == [] and at["d"].confirmed is None
    assert opened(project)[S]["needs_decision"]  # and the record of the first dialog is as it was


def test_a_dialog_that_changes_while_the_selection_moves_stops_the_answer(project, rl, fake, monkeypatch, at):
    flow.approved(project, rl)
    blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    d = at["d"]
    real_key = d.key

    def replaced_after_the_first_key(name):
        real_key(name)
        if len(d.pressed) == 1:  # answered by the user, and another dialog came, while rl was pressing
            at["set"](Dialog("Another question?", ["No", "Yes"], selected=1))
    d.key = replaced_after_the_first_key
    code, out, err = rl("agent", "answer", S, "No", "--reason", "x", who="coordinator")
    assert code == 1 and "no longer on the screen" in err and d.confirmed is None and at["d"].confirmed is None
    assert d.pressed == ["down"] and at["d"].pressed == []  # one key, then it stopped: nothing was pressed on the new one


def test_an_answer_clears_only_its_own_dialog_not_a_newer_one_the_observer_noted(project, rl, fake, monkeypatch, at):
    flow.approved(project, rl)
    blocked(project, fake, at, Dialog("Do you want to proceed?", ["Yes", "No"]))
    sid = opened(project)[S]["id"]
    first = opened(project)[S]["needs_decision_id"]
    real_enter = at["d"].key

    def enter_then_a_new_dialog_is_noted(name):
        real_enter(name)
        if name == "enter":  # the observer noted the next dialog before this command wrote its answer
            with project.write() as tx:
                eid = tx.event("session.dialog", S, "Another question?")
                tx.update(sid, {"needs_decision": "Another question? / ❯ 1. Yes / 2. No", "needs_decision_id": eid})
    at["d"].key = enter_then_a_new_dialog_is_noted
    ok(rl("agent", "answer", S, "No", "--reason", "x", who="coordinator"))
    row = opened(project)[S]
    assert row["needs_decision_id"] and row["needs_decision_id"] != first  # the newer dialog is still recorded


# -- B6 --------------------------------------------------------------------------------------------------------------------


def test_the_entry_of_its_earlier_conversation_is_kept_unless_its_host_is_at_its_limit_and_another_is_not(
        project, monkeypatch):
    from smooth_research import usage
    monkeypatch.setattr(sessions.adapters, "available", lambda entry: None)
    role = "scientist"
    first, second = [str(e) for e in sessions.usable_entries(project.project.config, role)][:2]
    monkeypatch.setattr(usage, "low_hosts", lambda store: {})
    assert str(sessions.choose_entry(project, role, prefer=second)) == second  # the earlier conversation's, as before
    low_host = sessions.usable_entries(project.project.config, role)[1].entry
    monkeypatch.setattr(usage, "low_hosts", lambda store: {low_host: 5})
    assert str(sessions.choose_entry(project, role, prefer=second)) == first  # its host is at its limit: the other one
    monkeypatch.setattr(usage, "low_hosts", lambda store: {e.entry: 5 for e in sessions.usable_entries(
        project.project.config, role)})
    assert str(sessions.choose_entry(project, role, prefer=second)) == second  # every host is: the preferred one, still one


def test_an_agent_start_that_reports_no_host_session_does_not_clear_the_one_on_the_record(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    row = opened(project)[S]
    assert row["host_session_id"]
    ok(rl("session", "close", S, "--force"))
    real = launch.start_agent
    monkeypatch.setattr(launch, "start_agent", lambda store, s, resume=None: {**real(store, s, resume=resume),
                                                                              "host_session": None})
    sessions.open_session(project, S, [])
    now = opened(project)[S]
    assert now["id"] != row["id"] and not now.get("host_session_id")  # a new conversation, no id to keep (and none cleared)
    # the record that has an id keeps it when a later bind brings none
    with project.write() as tx:
        tx.update(now["id"], {"host_session_id": "host-1"})
    ok(rl("session", "close", S, "--force"))


def test_the_bookkeeping_after_an_agent_started_has_its_own_budget(project, rl, fake, monkeypatch):
    import time as time_mod
    flow.tree(project, rl)
    seen = {}
    real_settle = sessions.settle

    def spy(store, write, budget=sessions.NOTICE_BUDGET_S):
        seen.setdefault("left", sessions._HANDOFF.get() - time_mod.monotonic())
        return real_settle(store, write, budget)
    real_start = launch.start_agent

    def slow_start(store, s, resume=None):
        out = real_start(store, s, resume=resume)
        sessions._HANDOFF.set(time_mod.monotonic() - 1)  # the start took the whole budget of the handoff
        return out
    monkeypatch.setattr(launch, "start_agent", slow_start)
    monkeypatch.setattr(sessions, "settle", spy)
    sessions.open_session(project, "scientist-H1", [])
    assert seen["left"] > sessions.NOTICE_BUDGET_S - 5  # what is written after it still has its whole budget
