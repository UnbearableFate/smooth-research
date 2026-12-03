"""Sessions and the observer against a fake herdr (design 2026-11-27, 3.2, 3.3): a session's record follows its
agent (bound again when herdr renumbered it, ended when its agent is gone, opened again by the next command that has
work for it); nothing is done to a pane or tab another agent holds; the observer notes dialogs and redraws the page,
opens the session of a recipient whose work did not reach it (test_observer_opens.py), and claims and closes nothing. The
FakeHerdr here is shared with test_handoff.py."""

import json
import re

import flow
import pytest
import yaml

from smooth_research import adapters, herdr, launch, page, sessions, usage, watch
from smooth_research.project import find_project
from smooth_research.roles import ENV_SESSION, ENV_SESSION_INSTANCE
from smooth_research.store import Store
from smooth_research.util import RLError


class FakeHerdr:
    """Tabs and agents as herdr would report them; every call is kept."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.tabs: dict[str, str] = {}  # tab id -> label
        self.agents: dict[str, dict] = {}  # pane id -> {name, status, seq}
        self.prompts: list[tuple[str, str]] = []
        self.next_tab = 0
        self.env: dict[str, dict[str, str]] = {}
        self.without_receipt: set[str] = set()
        self.deaf: set[str] = set()  # panes whose agent takes up nothing typed

    def call(self, *args, timeout=90):
        self.calls.append(args)
        group, command, rest = args[0], args[1], list(args[2:])
        if (group, command) == ("tab", "create"):
            self.next_tab += 1
            n = self.next_tab
            tab, pane = f"w1:t{n}", f"w1:p{n}"
            self.tabs[tab] = rest[rest.index("--label") + 1]
            self.env[pane] = dict(rest[n + 1].split("=", 1) for n, arg in enumerate(rest) if arg == "--env")
            return {"tab": {"tab_id": tab}, "root_pane": {"pane_id": pane}}
        if (group, command) == ("tab", "close"):
            tab = rest[0]
            self.tabs.pop(tab, None)
            self.agents.pop(tab.replace(":t", ":p"), None)
            self.env.pop(tab.replace(":t", ":p"), None)
            return {}
        if (group, command) == ("tab", "focus"):
            self.focused = rest[0]
            return {}
        if (group, command) == ("tab", "get"):
            if rest[0] not in self.tabs:
                raise RLError("HERDR", "no tab", herdr_code="tab_not_found")
            return {"tab": {"tab_id": rest[0], "label": self.tabs[rest[0]]}}
        if (group, command) == ("pane", "list"):  # one pane per tab here
            return {"panes": [{"pane_id": t.replace(":t", ":p"), "tab_id": t,
                               "agent": "claude" if t.replace(":t", ":p") in self.agents else None}
                              for t in self.tabs]}
        if (group, command) == ("agent", "start"):
            name, pane = rest[0], rest[rest.index("--pane") + 1]
            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name):  # herdr's grammar
                raise RLError("HERDR", "invalid name", herdr_code="invalid_agent_name")
            if any(a["name"] == name for a in self.agents.values()):
                raise RLError("HERDR", "name taken", herdr_code="agent_name_taken")
            self.agents[pane] = {"name": name, "agent_status": "idle", "state_change_seq": 1,
                                 "args": rest[rest.index("--") + 1:]}
            return {"agent": {"pane_id": pane}}
        if (group, command) == ("agent", "get"):  # by pane id or by name
            pane = rest[0] if rest[0] in self.agents else next(
                (p for p, a in self.agents.items() if a["name"] == rest[0]), None)
            if pane is None:
                raise RLError("HERDR", "no agent", herdr_code="agent_not_found")
            return {"agent": {**self.agents[pane], "pane_id": pane, "tab_id": pane.replace(":p", ":t")}}
        if (group, command) == ("agent", "prompt"):
            if self.agents.get(rest[0], {}).get("agent_status") == "blocked":
                raise RLError("HERDR", "blocked", herdr_code="agent_blocked")
            self.prompts.append((rest[0], rest[1]))
            if rest[0] in self.deaf and "--wait" in rest:  # typed; the agent shows no reaction
                raise RLError("HERDR", "stalled", herdr_code="agent_prompt_stalled")
            env = self.env.get(rest[0], {})
            _, marker, token = rest[1].rpartition(" [delivery ")
            if marker and rest[0] not in self.without_receipt and ENV_SESSION_INSTANCE in env:
                store = Store(find_project(env["SMOOTH_RESEARCH_PROJECT"]), env[ENV_SESSION])
                sessions.confirm_prompt(store, env[ENV_SESSION_INSTANCE], token.rstrip("]"), 1)
            return {}
        raise AssertionError(f"unexpected herdr call {args}")

    def set(self, pane: str, status: str) -> None:
        a = self.agents[pane]
        a["agent_status"], a["state_change_seq"] = status, a["state_change_seq"] + 1


@pytest.fixture
def fake(monkeypatch):
    h = FakeHerdr()
    monkeypatch.setattr(herdr, "call", h.call)
    monkeypatch.setattr(herdr, "problem", lambda: None)
    monkeypatch.setattr(herdr, "read", lambda target: "Do you want to proceed?\n❯ 1. Yes\n  2. No")
    monkeypatch.setattr(adapters, "available", lambda entry: None)  # every configured host is installed
    monkeypatch.setattr(usage, "low_hosts", lambda store: {})
    return h


def opened(store) -> dict[str, dict]:
    with store.read() as tx:
        return {s["name"]: s for s in tx.all("Session") if s["status"] == "open"}


S = "scientist-H1"


def _coordinator_row(project, status, pane=None):
    with project.write() as tx:
        sid = tx.next_id("Session")
        tx.create("Session", {"id": sid, "name": "coordinator", "role": "coordinator", "subject": "project",
                              "host": "claude", "entry": "claude:m", "status": status,
                              "cwd": str(project.project.root), **({"herdr_pane": pane, "herdr_tab":
                                                                    pane.replace(":p", ":t")} if pane else {})})
    return sid


def _live_coordinator(project, fake, n=7):
    name = launch.herdr_name(project, "coordinator")
    fake.tabs[f"w1:t{n}"] = name
    fake.agents[f"w1:p{n}"] = {"name": name, "agent_status": "idle", "state_change_seq": 1}


def test_a_gone_agent_ends_its_record_and_the_next_command_for_it_opens_it_again(project, rl, fake):
    flow.approved(project, rl)  # release opened the scientist
    first = opened(project)[S]
    del fake.agents[first["herdr_pane"]]
    watch.beat(project)  # the item is not two beats old yet: the observer opens nothing so soon
    assert not [c for c in fake.calls if c[:2] == ("agent", "start")][1:]
    flow.ok(rl("question", "--to", S, "--on", "T-0001", "--text", "which arm first?", who="coordinator"))
    again = opened(project)[S]
    assert again["id"] != first["id"] and again["conversations"] == 2
    assert "which arm first?" in fake.prompts[-1][1]
    with project.read() as tx:
        assert tx.require("T-0001")["holder"] == S  # still its task


@pytest.mark.parametrize("change", ["none", "model", "effort", "directory"])
def test_manual_reopen_uses_the_configured_entry_and_resumes_only_a_matching_conversation(project, rl, fake, change):
    flow.approved(project, rl)
    first = opened(project)[S]
    chosen = first["entry"]
    if change == "model":
        chosen = f"claude:another-model@{first['effort']}"
    elif change == "effort":
        chosen = f"claude:{first['model']}@low"
    if chosen != first["entry"]:
        (project.project.root / "smooth-research.yaml").write_text(
            yaml.safe_dump({"models": {"scientist": [chosen, first["entry"]]}}), encoding="utf-8")
        flow.ok(rl("session", "open", S))
        assert opened(project)[S]["id"] == first["id"]
    flow.ok(rl("session", "close", S))
    if change == "directory":
        with project.write() as tx:
            tx.update(first["id"], {"cwd": str(project.project.root.parent / "old checkout")})
    flow.ok(rl("session", "open", S))
    now = opened(project)[S]
    assert now["id"] != first["id"] and now["entry"] == chosen
    args = fake.agents[now["herdr_pane"]]["args"]
    if change == "none":
        assert args[args.index("--resume") + 1] == first["host_session_id"]
    else:
        assert "--session-id" in args and "--resume" not in args
        assert now["host_session_id"] != first["host_session_id"]
    assert "pack" in fake.prompts[-1][1] and "inbox" in fake.prompts[-1][1]


def test_a_session_being_started_is_left_to_its_opener(project, rl, fake):
    """rl resume writes the coordinator's record before its agent starts; meanwhile nothing ends it (which would
    orphan the agent) or opens another."""
    flow.tree(project, rl)
    _coordinator_row(project, "open")
    out = watch.beat(project)
    assert not any("closed" in a for a in out["actions"]), out
    assert "coordinator" in opened(project) and not fake.prompts
    assert sessions.ensure_coordinator(project) == "the coordinator is being started"
    assert sessions.wake(project, "coordinator").startswith("coordinator: being started")


def test_a_coordinator_whose_record_ended_while_its_agent_lives_is_bound_again(project, rl, fake):
    flow.tree(project, rl)
    _coordinator_row(project, "ended")
    _live_coordinator(project, fake)
    assert sessions.ensure_coordinator(project) == "the coordinator runs in pane w1:p7"
    s = opened(project)["coordinator"]
    assert s["herdr_pane"] == "w1:p7" and s["herdr_tab"] == "w1:t7"
    assert not any(c[:2] == ("agent", "start") for c in fake.calls)  # no second agent under its name


def test_a_live_agent_in_a_tab_rl_did_not_make_is_not_bound(project, rl, fake):
    flow.tree(project, rl)
    _coordinator_row(project, "ended")
    _live_coordinator(project, fake)
    fake.tabs["w1:t7"] = "someone else's"
    assert sessions.rebind(project, "coordinator") is None
    watch.beat(project)
    assert "coordinator" not in opened(project) and not fake.prompts


def test_herdr_names_are_lowercase_short_and_differ_between_projects(project, tmp_path):
    name = launch.herdr_name(project, "researcher-T-10003")
    assert re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name) and name.endswith("-researcher-t-10003")
    other = type(project.project)(tmp_path / "elsewhere" / "proj", {})
    assert launch.herdr_name(type(project)(other, "t"), "coordinator") != launch.herdr_name(project, "coordinator")


def test_a_pane_id_that_now_holds_another_agent_is_left_alone(project, rl, fake):
    """After a herdr restart ids start again: the saved pane and tab may hold another project's agent."""
    flow.approved(project, rl)
    s = opened(project)[S]
    fake.agents[s["herdr_pane"]]["name"] = "other1234-scientist-h1"
    fake.tabs[s["herdr_tab"]] = "other1234-scientist-h1"
    prompts = len(fake.prompts)
    watch.beat(project)  # its agent is in no pane and under no name (herdr's is another's): the record ends (design 12-01, B1)
    assert S not in opened(project)
    with project.read() as tx:
        assert [e["summary"] for e in tx.events("session.closed", S)][-1] == "its agent is gone"
    assert s["herdr_tab"] in fake.tabs  # and the tab, which is not ours, is left as it is
    assert not any(p == s["herdr_pane"] for p, _ in fake.prompts[prompts:])
    assert not any(c[:2] == ("tab", "close") for c in fake.calls)


def test_a_tab_with_its_label_but_another_agent_in_it_is_not_closed(project, rl, fake):
    flow.approved(project, rl)
    s = opened(project)[S]
    fake.agents[s["herdr_pane"]]["name"] = "someone-else"
    assert launch.own_tab(project, s) is None
    fake.agents.pop(s["herdr_pane"])  # an empty pane (the agent exited): the tab is still ours to close
    assert launch.own_tab(project, s) == s["herdr_tab"]


def test_a_session_with_nothing_to_do_is_still_watched_for_dialogs(project, rl, fake):
    flow.dispatched(project, rl)  # the scientist waits on its researcher: no items, an open session
    assert flow.types(project, S) == []
    fake.set(opened(project)[S]["herdr_pane"], "blocked")
    watch.beat(project)
    assert "Do you want to proceed?" in opened(project)[S]["needs_decision"]
    assert "session-needs-decision" in flow.types(project, "coordinator")
    fake.set(opened(project)[S]["herdr_pane"], "idle")
    watch.beat(project)
    assert opened(project)[S].get("needs_decision") is None
    assert "session-needs-decision" not in flow.types(project, "coordinator")


def test_the_page_is_drawn_again_only_when_the_records_changed(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    watch.beat(project)
    drawn = []
    monkeypatch.setattr(page, "write", lambda store: drawn.append(1))
    fake.set(opened(project)[S]["herdr_pane"], "working")
    watch.beat(project)  # the session's seq moved: a record changed
    watch.beat(project)
    watch.beat(project)
    assert len(drawn) == 1


def test_without_herdr_the_observer_still_draws_the_page(project, rl, monkeypatch):
    drawn = []
    monkeypatch.setattr(page, "write", lambda store: drawn.append(1))
    assert watch.run(project, once=True)["summary"] == "nothing to do" and drawn
    # one beat is not the resident observer: only rl watch run writes the observer's heartbeat (design 11-30, 4.2)
    assert not watch.alive(project) and watch.heartbeat(project) is None


def test_an_observer_that_stopped_is_no_warning(project, rl):
    """The observer is optional: a stale heartbeat is a status line, not a warning on every command."""
    watch.heartbeat_path(project).write_text(json.dumps({"at": "2026-01-01T00:00:00+00:00", "pid": 1}))
    code, out, _ = rl("status")
    assert code == 0 and "warning:" not in out and "observer: not running (optional" in out


def test_an_open_session_whose_pane_id_went_stale_is_bound_to_its_live_agent(project, rl, fake):
    flow.tree(project, rl)
    sid = _coordinator_row(project, "open", pane="w1:p3")  # herdr renumbered: its agent now lives in w1:p7
    _live_coordinator(project, fake)
    assert sessions.ensure_coordinator(project) == "the coordinator runs in pane w1:p7"
    assert opened(project)["coordinator"]["id"] == sid and "w1:t7" in fake.tabs
    assert not any(c[:2] in (("tab", "close"), ("agent", "start")) for c in fake.calls)


def test_a_session_bound_meanwhile_is_returned_and_not_started_again(project, rl, fake):
    flow.tree(project, rl)
    _coordinator_row(project, "open", pane="w1:p7")
    _live_coordinator(project, fake)
    assert sessions.rebind(project, "coordinator")["herdr_pane"] == "w1:p7"
    out = sessions.open_session(project, "coordinator")  # a command, on its older reading
    assert out.startswith("coordinator: runs already") and not any(c[:2] == ("agent", "start") for c in fake.calls)


def test_a_tab_lookup_herdr_cannot_answer_closes_and_starts_nothing(project, rl, fake, monkeypatch):
    flow.tree(project, rl)
    _coordinator_row(project, "ended")  # its agent lives on in w1:p7: whether that tab is rl's decides (an open record's
    _live_coordinator(project, fake)  # agent found by name is followed without that question, test_liveness.py)
    real, failed = fake.call, []

    def timeout_once(*args, timeout=90):
        if args[:2] == ("tab", "get") and not failed:
            failed.append(args)
            raise RLError("HERDR", "timed out", herdr_code="timeout")
        return real(*args, timeout=timeout)
    monkeypatch.setattr(herdr, "call", timeout_once)
    assert "could not be checked" in sessions.ensure_coordinator(project)
    assert "w1:t7" in fake.tabs and not any(c[:2] in (("tab", "close"), ("agent", "start")) for c in fake.calls)
    assert sessions.ensure_coordinator(project) == "the coordinator runs in pane w1:p7"  # the next look binds it


def test_an_old_race_that_left_two_records_binds_the_open_one(project, rl, fake):
    flow.tree(project, rl)
    first = _coordinator_row(project, "open", pane="w1:p3")
    _coordinator_row(project, "ended")  # the failed second start of the old race
    _live_coordinator(project, fake)
    sessions.ensure_coordinator(project)
    assert opened(project)["coordinator"]["id"] == first
    with project.read() as tx:
        assert [s["status"] for s in tx.all("Session", name="coordinator")] == ["open", "ended"]


def test_a_close_herdr_cannot_answer_keeps_the_session_open(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    real = fake.call

    def timeout(*args, timeout=90):
        if args[:2] == ("tab", "close"):
            raise RLError("HERDR", "timed out", herdr_code="timeout")
        return real(*args, timeout=timeout)
    monkeypatch.setattr(herdr, "call", timeout)
    assert "not closed" in sessions.close(project, S, "its work is finished")
    assert S in opened(project)


def test_nothing_is_typed_into_a_dialog_herdr_reports_as_idle(project, rl, fake, monkeypatch):
    """Codex trial, 11-25: a Codex session at its hook review is idle to herdr; the review request typed into it was
    lost while it counted as told."""
    flow.approved(project, rl)
    s = opened(project)[S]
    with project.write() as tx:
        tx.update(s["id"], {"host": "codex"})
    screen = {"text": "Hooks need review\n1 hook is new or changed.\n› 1. Review hooks"}
    monkeypatch.setattr(herdr, "read", lambda target: screen["text"])
    fake.set(s["herdr_pane"], "idle")
    out = flow.ok(rl("question", "--to", S, "--on", "T-0001", "--text", "which arm first?", who="coordinator"))
    mine = lambda: [t for p, t in fake.prompts if p == s["herdr_pane"]]  # noqa: E731
    assert "waits at a dialog" in out and len(mine()) == 1  # held: only the first prompt, before the dialog
    assert "Hooks need review" in opened(project)[S]["needs_decision"]
    assert "session-needs-decision" in flow.types(project, "coordinator")
    screen["text"] = ("• read the reviewer's screen: Hooks need review / 1 hook is new or changed.\n"
                      "› Ask Codex to do anything\n  GPT-Reserve medium · /tmp/x\n  ← for agents · ? for shortcuts")
    watch.beat(project)  # its own transcript quotes another's dialog: it takes prompts
    assert opened(project)[S].get("needs_decision") is None
    assert len(mine()) == 2 and "which arm first?" in mine()[-1]


def test_unconfirmed_prompt_retries_after_grace_and_keeps_its_item(project, rl, fake, monkeypatch):
    import time
    from types import SimpleNamespace

    flow.approved(project, rl)
    pane = opened(project)[S]["herdr_pane"]
    fake.deaf.add(pane)
    clock = [time.time()]
    monkeypatch.setattr(sessions, "time", SimpleNamespace(time=lambda: clock[0], monotonic=time.monotonic))
    mine = lambda: [t for p, t in fake.prompts if p == pane]  # noqa: E731
    before = len(mine())
    out = flow.ok(rl("question", "--to", S, "--on", "T-0001", "--text", "which arm first?", who="coordinator"))
    assert "prompt delivery unconfirmed" in out and len(mine()) == before + 1
    for tries in range(1, sessions.TYPE_TRIES + 1):
        assert len(mine()) == before + tries
        pending = opened(project)[S]["prompt_deliveries"]
        [key] = [k for k in pending if k.startswith("question:")]
        assert pending[key]["tries"] == tries
        watch.beat(project)
        flow.ok(rl("session", "open", S))
        assert len(mine()) == before + tries
        clock[0] += sessions.DELIVERY_GRACE_S + 1
        watch.beat(project)
    assert len(mine()) == before + sessions.TYPE_TRIES
    assert f"{S} has unconfirmed prompts" in flow.ok(rl("status"))
    with project.read() as tx:
        assert key in {i.key() for i in sessions.untold(tx, project.project.config, S, opened(project)[S])}


def test_pending_question_does_not_appear_in_another_questions_prompt(project, rl, fake):
    flow.approved(project, rl)
    pane = opened(project)[S]["herdr_pane"]
    fake.deaf.add(pane)
    flow.ok(rl("question", "--to", S, "--on", "T-0001", "--text", "first?", who="coordinator"))
    fake.deaf.discard(pane)
    flow.ok(rl("question", "--to", S, "--on", "T-0001", "--text", "second?", who="coordinator"))
    assert "second?" in fake.prompts[-1][1] and "first?" not in fake.prompts[-1][1]
    row = opened(project)[S]
    assert any(key.startswith("question:") and key.endswith("!MSG-0001") for key in row["prompt_deliveries"])
    assert any(key.startswith("question:") and key.endswith("!MSG-0002") for key in row["told"])


def test_an_observer_started_here_for_another_project_is_not_this_ones(project, tmp_path):
    """Code review of 186314d, finding 6: --project names the process's project, not its folder."""
    import subprocess
    import sys
    other = tmp_path / "other"
    other.mkdir()
    up = "import sys, time; print('up', flush=True); time.sleep(30)"
    proc = subprocess.Popen([sys.executable, "-c", up, "rl", "--project", str(other), "watch", "run"],
                            cwd=project.project.root, stdout=subprocess.PIPE, text=True)
    same = subprocess.Popen([sys.executable, "-c", up], cwd=project.project.root, stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "up" and same.stdout.readline().strip() == "up"
        assert watch._project_of(proc.pid) == other.resolve()
        assert not watch._of_project(project, proc.pid)
        assert watch._of_project(project, same.pid)
    finally:
        for p in (proc, same):
            p.kill()
            p.wait()


def test_the_observer_reads_its_own_project_again_whatever_the_environment_says(project, tmp_path, monkeypatch):
    """Recheck of 3413a0d, finding 4: rl --project B watch run with SMOOTH_RESEARCH_PROJECT=A stays on B."""
    from smooth_research import research
    other = tmp_path / "other"
    other.mkdir()
    (other / "plan.md").write_text("# plan\n")
    research.init_project(other, "plan.md", "other")
    monkeypatch.setenv("SMOOTH_RESEARCH_PROJECT", str(other))
    assert watch._fresh(project).project.root == project.project.root


# -- design 2026-12-01, B2: each dialog is an instance of its own ----------------------------------------------------------


def _screen(monkeypatch, text: str) -> None:
    monkeypatch.setattr(herdr, "read", lambda target: text)


A = "Do you want to proceed?\n❯ 1. Yes\n  2. No"
B = "Allow editing outside the project?\n❯ 1. Allow once\n  2. Deny"


def _dialog_items(project):
    return [i for i in flow.items(project, "coordinator") if i.type == "session-needs-decision"]


def test_the_second_dialog_of_one_session_is_news_to_the_coordinator_again(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    pane = opened(project)[S]["herdr_pane"]
    _screen(monkeypatch, A)
    fake.set(pane, "blocked")
    watch.beat(project)
    [first] = _dialog_items(project)
    assert first.extra["rev"] and first.key().endswith(f"@{first.extra['rev']}")
    fake.set(pane, "idle")  # answered: the dialog is gone ...
    watch.beat(project)
    assert not _dialog_items(project) and opened(project)[S].get("needs_decision_id") is None
    _screen(monkeypatch, A)  # ... and the same question comes again, a dialog of its own
    fake.set(pane, "blocked")
    watch.beat(project)
    [second] = _dialog_items(project)
    assert second.key() != first.key() and second.extra["rev"] != first.extra["rev"]
    with project.read() as tx:
        dialogs = [e for e in tx.events("session.dialog", S)]
    assert [e["id"] for e in dialogs] == [first.extra["rev"], second.extra["rev"]]  # an event each, however soon


def test_a_dialog_replaced_by_another_while_the_session_stays_blocked_is_a_new_instance(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    pane = opened(project)[S]["herdr_pane"]
    _screen(monkeypatch, A)
    fake.set(pane, "blocked")
    watch.beat(project)
    [first] = _dialog_items(project)
    _screen(monkeypatch, B)  # no idle was seen between: the screen shows another question
    watch.beat(project)
    [second] = _dialog_items(project)
    assert second.key() != first.key() and "Allow editing" in second.note


def test_the_same_dialog_redrawn_is_the_same_instance(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    pane = opened(project)[S]["herdr_pane"]
    _screen(monkeypatch, "Do you want to proceed? (12s · esc to interrupt)\n❯ 1. Yes\n  2. No")
    fake.set(pane, "blocked")
    watch.beat(project)
    [first] = _dialog_items(project)
    for redrawn in ("Do you want to proceed? (47s · esc to interrupt)\n  1. Yes\n❯ 2. No",
                    "✻ Do you want to proceed? (2m)\n❯ 1. Yes\n  2. No"):
        _screen(monkeypatch, redrawn)  # a timer on a status line, the selection, a spinner
        watch.beat(project)
    [again] = _dialog_items(project)
    assert again.key() == first.key()  # the instance stays ...
    assert "(2m)" in again.note  # ... while its text follows what the screen shows
    with project.read() as tx:
        assert len(tx.events("session.dialog", S)) == 1


def test_a_screen_with_no_options_to_recognize_is_one_instance_however_it_changes(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    pane = opened(project)[S]["herdr_pane"]
    _screen(monkeypatch, "Press enter to continue (1)")
    fake.set(pane, "blocked")
    watch.beat(project)
    _screen(monkeypatch, "Press enter to continue (2)")
    watch.beat(project)
    with project.read() as tx:
        assert len(tx.events("session.dialog", S)) == 1


def test_a_session_opened_at_a_dialog_notes_it_the_same_way(project, rl, fake, monkeypatch):
    from smooth_research import launch as launch_mod
    real = launch_mod.start_agent

    def at_a_dialog(store, s, resume=None):
        return {**real(store, s, resume=resume), "waiting": "Do you want to proceed? / ❯ 1. Yes / 2. No"}
    monkeypatch.setattr(launch_mod, "start_agent", at_a_dialog)
    flow.approved(project, rl)
    row = opened(project)[S]
    assert row["needs_decision"] and row["needs_decision_id"]
    with project.read() as tx:
        assert [e["id"] for e in tx.events("session.dialog", S)] == [row["needs_decision_id"]]
