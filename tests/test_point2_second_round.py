"""Review point 2, second round: an answer is for the dialog that is on the screen and was told of; what a dialog asks
about is not folded away; a session never typed to gets its first prompt with the first wake; a user's session has its host
id asked of herdr without a key typed; a name held by a live agent is said; what a prepared attempt says is what the record
knows; a hypothesis with nothing testing it after tasks ended is the coordinator's; the status scans stay level."""

import flow
import pytest
from flow import ok
from test_dialogs import Dialog, at, blocked  # noqa: F401  (the dialog on a pane's screen)
from test_quiet import live
from test_watch import S, fake, opened  # noqa: F401  (the fake herdr)

from smooth_research import herdr, inbox, launch, sessions, watch


def dialog_events(project):
    with project.read() as tx:
        return [e["id"] for e in tx.events("session.dialog", S)]


# -- the signature keeps what a dialog asks about ---------------------------------------------------------------------


@pytest.mark.parametrize("one, other", [
    ("Export results/RunA.csv?\n❯ 1. Yes\n  2. No", "Export results/runa.csv?\n❯ 1. Yes\n  2. No"),
    ("Run: sbatch --time 01:00:00 job.sh\n❯ 1. Yes\n  2. No", "Run: sbatch --time 12:00:00 job.sh\n❯ 1. Yes\n  2. No"),
    ("Run: sleep 10m\n❯ 1. Yes\n  2. No", "Run: sleep 30m\n❯ 1. Yes\n  2. No")])
def test_a_dialog_that_differs_in_case_or_in_an_argument_is_another_dialog(one, other):
    assert launch.dialog_signature(one) != launch.dialog_signature(other)


def test_a_timer_on_a_status_line_is_not_part_of_the_dialog_and_a_duration_anywhere_else_is():
    base = "Do you want to proceed? {}\n❯ 1. Yes\n  2. No"
    sigs = {launch.dialog_signature(base.format(t)) for t in ("", "(12s · esc to interrupt)", "(47s · esc to interrupt)",
                                                                "(1m 3s · esc to interrupt)")}
    assert len(sigs) == 1  # the host's timer is no part of the dialog, nor is its absence
    spun = "✻ Do you want to proceed? {}\n❯ 1. Yes\n  2. No"
    assert len({launch.dialog_signature(spun.format(t)) for t in ("(12s)", "(1m 3s)", "(2.5m)")}) == 1
    # the words of a command or a file name: another duration, another name, another dialog
    ask = "Run: cp 'latency {}.csv' export.csv\n❯ 1. Yes\n  2. No"
    assert launch.dialog_signature(ask.format("(30s baseline)")) != launch.dialog_signature(ask.format("(30s treatment)"))
    assert launch.dialog_signature(ask.format("(10s)")) != launch.dialog_signature(ask.format("(60s)"))


def test_a_label_a_narrow_pane_wrapped_is_the_whole_of_it():
    screen = ("Which dataset?\n❯ 1. Use the cleaned measurements from\n     {}\n  2. Use the raw measurements\n"
              "Esc to cancel · Tab to amend")
    assert launch.dialog_signature(screen.format("pilot cohort")) != launch.dialog_signature(screen.format("validation cohort"))
    footer = "Which dataset?\n❯ 1. Yes\n  2. No\nPress enter to confirm or esc to cancel{}"
    assert launch.dialog_signature(footer.format("")) == launch.dialog_signature(footer.format(" (1m 3s)"))  # the keys are no part


# -- the answer is for the dialog the screen shows --------------------------------------------------------------------


def test_rl_agent_dialog_notes_the_dialog_on_the_screen_so_the_instance_it_names_is_that_one(project, rl, fake, at):
    flow.approved(project, rl)
    live(project, fake)
    blocked(project, fake, at, Dialog("Export figure A?\nChoose a format", ["PDF", "PNG"]))
    [first] = dialog_events(project)
    at["set"](Dialog("Export figure B?\nChoose a format", ["PDF", "PNG"]))  # the observer has not been round since
    shown = ok(rl("agent", "dialog", S, who="coordinator"))
    events = dialog_events(project)
    assert len(events) == 2 and events[1] != first
    watch.beat(project)
    assert dialog_events(project) == events  # the observer finds that dialog noted already: no instance of its own
    assert "Export figure B?" in shown and f"--dialog {events[1]}" in shown and first not in shown
    code, _, err = rl("agent", "answer", S, "PNG", "--dialog", first, "--reason", "A", who="coordinator")
    assert code == 3 and "another dialog" in err and at["d"].confirmed is None  # the old command presses nothing
    ok(rl("agent", "answer", S, "PNG", "--dialog", events[1], "--reason", "B", who="coordinator"))
    assert at["d"].confirmed == "PNG"
    assert len(dialog_events(project)) == 2  # the answer made no instance of its own


def test_the_notice_of_a_dialog_carries_the_command_that_names_its_instance(project, rl, fake, at):
    flow.approved(project, rl)
    live(project, fake)
    n = len(fake.prompts)
    blocked(project, fake, at, Dialog("Export figure A?", ["PDF", "PNG"]))
    [first] = dialog_events(project)
    told = [text for pane, text in fake.prompts[n:] if pane == "w1:p7"]
    assert told and f"rl agent answer {S} \"<option>\" --dialog {first}" in told[0]


# -- the first prompt comes with the first wake ----------------------------------------------------------------------------


def test_a_session_never_typed_to_gets_its_first_prompt_with_what_a_direct_wake_brings(project, rl, fake, at):
    flow.approved(project, rl)
    live(project, fake)
    sid = opened(project)[S]["id"]
    with project.write() as tx:  # opened at a dialog that is answered since: nothing was typed to it
        tx.update(sid, {"last_prompt_at": None, "told": None})
    pane = opened(project)[S]["herdr_pane"]
    fake.set(pane, "idle")
    n = len(fake.prompts)
    ok(rl("question", "--to", S, "--on", "H-0001", "--text", "which seeds did you use?", who="coordinator"))
    typed = [text for p, text in fake.prompts[n:] if p == pane]
    assert typed and f"You are {S}" in typed[0] and "rl pack" in typed[0] and "which seeds" in " ".join(typed)
    with project.read() as tx:
        assert sessions.open_record(tx, S)["last_prompt_at"]


# -- a user's session: the host id is asked of herdr, nothing is typed ------------------------------------------------------


def test_the_host_id_of_a_session_the_user_talks_to_is_asked_of_herdr_and_nothing_is_typed(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    sid = live(project, fake, "codex")
    with project.write() as tx:
        tx.update(sid, {"host": "codex", "entry": "codex:gpt-6.2-astra@high", "host_session_id": None})
    typed = []
    monkeypatch.setattr(launch, "status_id", lambda pane, host, **kw: typed.append(pane) or "never")
    monkeypatch.setattr(herdr, "session_id", lambda pane: None)
    watch.beat(project)
    assert typed == [] and not opened(project)["coordinator"].get("host_session_id")  # herdr does not know it yet
    monkeypatch.setattr(herdr, "session_id", lambda pane: "cdx-user-1")  # it does, a beat later
    fake.set("w1:p7", "working")
    fake.set("w1:p7", "idle")
    watch.beat(project)
    assert typed == [] and opened(project)["coordinator"]["host_session_id"] == "cdx-user-1"


# -- a name that a live agent holds ----------------------------------------------------------------------------------------


def test_a_name_held_by_a_live_agent_is_said_and_the_remedy_is_not_the_command_that_failed(project, rl, fake):
    flow.approved(project, rl)
    row = opened(project)[S]
    ok(rl("session", "close", S, "--force"))
    fake.tabs[row["herdr_tab"]] = "a tab of the user's"  # the agent lives on, in a pane that is not in rl's tab
    fake.agents[row["herdr_pane"]] = {"name": launch.herdr_name(project, S), "agent_status": "idle",
                                      "state_change_seq": 1}
    out = sessions.open_session(project, S, [])
    assert "could not open" in out and "alive" in out and row["herdr_pane"] in out
    assert f"remedy: rl session open {S}" not in out and "close that pane in herdr" in out


# -- the coordinator is told of a hypothesis that nothing tests ------------------------------------------------------------


def test_an_active_untested_hypothesis_with_every_task_ended_is_the_coordinators(project, rl):
    flow.approved(project, rl)  # H-0001 active, T-0001 its hypothesis task, released
    ok(rl("task", "cancel", "T-0001", "--reason", "the plan changed", who="coordinator"))
    with project.read() as tx:
        mine = [i for i in inbox.for_recipient(tx, project.project.config, "coordinator") if i.type == "tree-recorded"]
    assert [i.subject for i in mine] == ["H-0001"] and "no hypothesis task is open" in mine[0].ask
    first_key = mine[0].key()
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--reason", "again",
          who="coordinator"))
    ok(rl("task", "release", "T-0002", who="coordinator"))
    with project.read() as tx:  # a task is open again: nothing to say
        assert not [i for i in inbox.for_recipient(tx, project.project.config, "coordinator") if i.type == "tree-recorded"]
    ok(rl("task", "cancel", "T-0002", "--reason", "no resource", who="coordinator"))  # nothing tests it a second time
    with project.read() as tx:
        [again] = [i for i in inbox.for_recipient(tx, project.project.config, "coordinator") if i.type == "tree-recorded"]
    assert again.subject == "H-0001" and again.key() != first_key  # the second need is news, whatever was told of the first
    assert not again.told_in({first_key: "2099-01-01T00:00:00+00:00"})
    assert again.key().endswith("@T-0002") and first_key.endswith("@T-0001")


# -- a notice told in the second the crossing began is not taken for a notice of it -----------------------------------------


def test_an_old_crossing_notice_claims_a_crossing_that_began_before_it_and_not_one_in_its_second():
    item = inbox.Item(type="usage-line", to="scientist-H1", subject="T-0001", ask="a", cmd="c", since="2026-12-01T10:00:05+00:00",
                      extra={"rev": "1.5:EVT-000024"})
    old = "usage-line:T-0001:scientist-H1@1.5"
    assert item.told_in({old: "2026-12-01T10:00:06+00:00"})  # told after it began: covered
    assert not item.told_in({old: "2026-12-01T10:00:05+00:00"})  # the same second: news, however it was ordered
    assert not item.told_in({old: "2026-12-01T10:00:04+00:00"})  # told before it began: news


def test_two_dialogs_that_differ_only_in_a_file_name_or_a_wrapped_label_are_two_instances_and_the_old_answer_presses_nothing(
        project, rl, fake, at):
    flow.approved(project, rl)
    live(project, fake)
    for a, b in ((Dialog("Run: cp 'latency (30s baseline).csv' export.csv", ["Yes", "No"]),
                  Dialog("Run: cp 'latency (30s treatment).csv' export.csv", ["Yes", "No"])),
                 (Dialog("Which dataset?", ["Use the cleaned measurements from\n     pilot cohort", "Skip"]),
                  Dialog("Which dataset?", ["Use the cleaned measurements from\n     validation cohort", "Skip"]))):
        blocked(project, fake, at, a)
        before = dialog_events(project)
        first = before[-1]
        at["set"](b)
        watch.beat(project)
        now = dialog_events(project)
        assert len(now) == len(before) + 1 and now[-1] != first  # another dialog: an instance of its own
        code, _, err = rl("agent", "answer", S, "1", "--dialog", first, "--reason", "the first one", who="coordinator")
        assert code == 3 and not b.pressed and b.confirmed is None  # nothing was pressed in the one on the screen
        ok(rl("agent", "answer", S, "Skip" if len(b.options) == 2 and b.options[1] == "Skip" else "No", "--dialog",
              now[-1], "--reason", "this one", who="coordinator"))
        assert b.confirmed
