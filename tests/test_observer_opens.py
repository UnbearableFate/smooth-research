"""The observer opens a session whose work did not reach it; items that only report open and type nothing; the writes
after an external effect are kept within a budget, never repeating it (design 2026-11-30 bugfix 010-012, 2.3–2.5)."""

import flow
import pytest
from flow import ok

from smooth_research import herdr, inbox, sessions, watch
from smooth_research.util import RLError

from test_watch import S, fake, opened  # noqa: F401  (the fake herdr fixture)


@pytest.fixture
def old(monkeypatch):
    """Every item has waited long enough for the observer (two beats)."""
    monkeypatch.setattr(inbox, "minutes_since", lambda at, now=None: 999.0)


def _starts(fake) -> int:
    return len([c for c in fake.calls if c[:2] == ("agent", "start")])


def _undelivered_question(project, rl, fake, monkeypatch):
    """The scientist's agent is gone, and a question for it came while herdr did not answer: nobody told it."""
    flow.approved(project, rl)
    del fake.agents[opened(project)[S]["herdr_pane"]]
    sessions.live(project, S)  # its record ends
    monkeypatch.setattr(herdr, "problem", lambda: "herdr is down")
    out = ok(rl("question", "--to", S, "--on", "T-0001", "--text", "which arm first?", who="coordinator"))
    assert "could not notify" in out
    monkeypatch.setattr(herdr, "problem", lambda: None)


def test_the_observer_opens_a_session_whose_work_did_not_reach_it(project, rl, fake, monkeypatch, old):
    _undelivered_question(project, rl, fake, monkeypatch)
    n = _starts(fake)
    done = watch.beat(project)["actions"]
    assert _starts(fake) == n + 1 and S in opened(project)
    assert any("opened by the observer" in d for d in done)
    assert "which arm first?" in fake.prompts[-1][1]
    with project.read() as tx:
        [e] = [e for e in tx.all("Event", type="session.opened", entity_id=S)][-1:]
    assert "by the observer" in e["summary"]
    watch.beat(project)
    assert _starts(fake) == n + 1  # once


def test_not_before_two_beats(project, rl, fake, monkeypatch):
    _undelivered_question(project, rl, fake, monkeypatch)
    n = _starts(fake)
    watch.beat(project)
    assert _starts(fake) == n


def test_a_session_closed_by_hand_stays_closed_until_something_opens_it(project, rl, fake, monkeypatch, old):
    flow.approved(project, rl)
    ok(rl("session", "close", S, "--force"))
    monkeypatch.setattr(herdr, "problem", lambda: "herdr is down")
    ok(rl("question", "--to", S, "--on", "T-0001", "--text", "which arm first?", who="coordinator"))
    monkeypatch.setattr(herdr, "problem", lambda: None)
    n = _starts(fake)
    watch.beat(project)
    assert _starts(fake) == n and S not in opened(project)
    ok(rl("session", "open", S))  # someone opens it: closing it by hand no longer holds
    del fake.agents[opened(project)[S]["herdr_pane"]]  # then its pane is closed in herdr
    sessions.live(project, S)
    monkeypatch.setattr(herdr, "problem", lambda: "herdr is down")
    ok(rl("question", "--to", S, "--on", "T-0001", "--text", "and the seeds?", who="coordinator"))
    monkeypatch.setattr(herdr, "problem", lambda: None)
    watch.beat(project)
    assert S in opened(project)


def test_a_session_closed_by_hand_while_the_observer_decides_is_not_opened(project, rl, fake, monkeypatch, old):
    _undelivered_question(project, rl, fake, monkeypatch)
    real = sessions.live

    def live_then_closed(store, name):
        out = real(store, name)
        with store.write() as tx:  # closed by hand between the look and the opening
            last = sessions.latest_row(tx, name)
            tx.event("session.closed", name, "closed by hand")
            assert last
        return out
    monkeypatch.setattr(sessions, "live", live_then_closed)
    n = _starts(fake)
    watch.beat(project)
    assert _starts(fake) == n


def test_the_coordinator_is_not_opened_by_the_observer(project, rl, fake, monkeypatch, old):
    flow.approved(project, rl)
    for s in list(opened(project).values()):
        del fake.agents[s["herdr_pane"]]
        sessions.live(project, s["name"])
    n = _starts(fake)
    watch.beat(project)
    started = [c for c in fake.calls if c[:2] == ("agent", "start")][n:]
    assert not [c for c in started if c[2].endswith("-coordinator")]


def test_a_failing_opening_waits_ten_minutes_and_stops_no_one_else(project, rl, fake, monkeypatch, old):
    _undelivered_question(project, rl, fake, monkeypatch)
    monkeypatch.setattr(watch, "_open_failed", {})
    real = sessions.choose_entry
    monkeypatch.setattr(sessions, "choose_entry", lambda store, role, prefer=None: None)
    out = watch.beat(project)["actions"]
    assert any("could not open" in o for o in out)
    monkeypatch.setattr(sessions, "choose_entry", real)
    n = _starts(fake)
    watch.beat(project)
    assert _starts(fake) == n  # not again within ten minutes
    watch._open_failed[S] -= watch.OPEN_RETRY_S
    watch.beat(project)
    assert _starts(fake) == n + 1


def test_items_that_only_report_open_and_type_nothing(project, rl, fake, monkeypatch, old):
    _undelivered_question(project, rl, fake, monkeypatch)
    monkeypatch.setattr(inbox, "REPORT_TYPES", frozenset(i.type for i in flow.items(project, S)))
    n = _starts(fake)
    watch.beat(project)
    monkeypatch.setattr(watch, "start", lambda store: "observer not started here")
    ok(rl("resume"))
    assert "no work waits" in sessions.wake(project, S)
    assert S not in opened(project) and _starts(fake) - n <= 1  # (resume opens the coordinator, not it)
    started = [c for c in fake.calls if c[:2] == ("agent", "start")][n:]
    assert not [c for c in started if "scientist" in c[2]]


def test_a_confirmed_prompt_whose_record_cannot_be_written_is_not_typed_again(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    monkeypatch.setattr(sessions, "NOTICE_BUDGET_S", 0.2)
    real = sessions.settle

    def busy(store, write, budget=0.2):
        if getattr(write, "__name__", "") in ("write", "noted"):
            return False  # the store stays busy for the notice's writes
        return real(store, write, budget)
    monkeypatch.setattr(sessions, "settle", busy)
    n = len(fake.prompts)
    out = ok(rl("question", "--to", S, "--on", "T-0001", "--text", "which arm first?", who="coordinator"))
    assert "could not be written" in out and len(fake.prompts) == n + 1


def test_a_started_pane_whose_binding_cannot_be_written_is_not_started_again(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    del fake.agents[opened(project)[S]["herdr_pane"]]
    sessions.live(project, S)
    real = sessions.settle

    def busy(store, write, budget=sessions.NOTICE_BUDGET_S):
        if getattr(write, "__name__", "") == "bound_it":
            return False
        return real(store, write, budget)
    monkeypatch.setattr(sessions, "settle", busy)
    n = _starts(fake)
    out = ok(rl("question", "--to", S, "--on", "T-0001", "--text", "which arm first?", who="coordinator"))
    assert "its pane was started" in out and _starts(fake) == n + 1
    assert "which arm first?" in fake.prompts[-1][1]  # the agent there is its own: the prompt is typed
    monkeypatch.setattr(sessions, "settle", real)
    assert "being started" in sessions.wake(project, S) or _starts(fake) == n + 1


def test_a_store_busy_before_the_pane_starts_starts_nothing(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    del fake.agents[opened(project)[S]["herdr_pane"]]
    sessions.live(project, S)
    real = sessions.choose_entry

    def busy(store, role, prefer=None):  # the opening's first write would come next; the store refuses it
        entry = real(store, role, prefer)
        monkeypatch.setattr(type(store), "write", _refusing)
        return entry
    monkeypatch.setattr(sessions, "choose_entry", busy)
    n = _starts(fake)
    out = sessions.wake(project, S)
    assert out.startswith("could not notify") and _starts(fake) == n


def _refusing(self, timeout=None):
    raise RLError("LOCKED", "the research store stayed busy")
