"""Replay field reports through the CLI and the fake host without touching the live project."""

import json
from datetime import timedelta

import pytest
import yaml

import flow
from flow import ok
from test_watch import fake, opened  # noqa: F401

from smooth_research import documents, herdr, hooks, sessions, tree, watch
from smooth_research.roles import ENV_SESSION, ENV_SESSION_INSTANCE
from smooth_research.util import parse_time

C, B = "coordinator", "tree-builder"


def draft(project, *nodes):
    path = tree.draft_path(project.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    template = yaml.safe_load(flow.DRAFT)["hypotheses"][0]
    path.write_text(yaml.safe_dump({"why": "test the next claims", "hypotheses": [template | node for node in nodes]}))
    return path


def approval(project, rl, monkeypatch, nodes):
    ok(rl("tree", "open", who=C))
    builder = opened(project)[B]
    monkeypatch.setenv(ENV_SESSION_INSTANCE, builder["id"])
    draft(project, *nodes)
    result = json.loads(ok(rl("--json", "tree", "record", "--approval", "Proceed with this revision", who=B)))
    return builder, result


def test_a_second_tree_is_one_approval_and_a_row_per_route(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    ok(rl("session", "open", C))
    _, result = approval(project, rl, monkeypatch, [{"key": "independent"}, {"key": "next", "parent": "H-0001"},
                                                   {"key": "deferred", "parent": "H-0001"}])
    independent, child, deferred = result["hypotheses"]
    ok(rl("hypothesis", "defer", deferred, "--reason", "later", who=C))
    ok(rl("tree", "open", "--note", "another request", who=C))
    assert flow.rows(project) == {"H-0001": "task", independent: "ready", child: "parent", deferred: "deferred"}
    assert flow.types(project, C) == ["tree-approval"]  # one item for the whole approval, none per route
    pack = ok(rl("pack", "--for", C))
    assert f"rl tree receive {result['id']}" in pack
    assert f"{child} {child}" not in pack and "parent H-0001 is untested, not supported (information only)" in pack
    assert flow.row(project, independent).line() in pack  # the one that can start now is not cut from the pack
    out = ok(rl("tree", "receive", result["id"], who=C))
    assert f"routes {result['id']} covers: 3 (1 deferred, 1 under a parent not supported, 1 can start now)" in out
    assert "parent H-0001 is untested" in out and "not now: later" in out

    ok(rl("task", "create", "--kind", "hypothesis", "--targets", independent, "--priority", "1", "--reason",
          "our choice", who=C))
    assert flow.rows(project)[independent] == "task"
    ok(rl("task", "cancel", "T-0002", "--reason", "reschedule", who=C))
    assert flow.rows(project)[independent] == "ready"  # a task that ended is history
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--did", "tested",
          "--means", "supported", "--rationale", "parent passed", who="scientist-H1"))
    n = len(fake.prompts)
    ok(rl("decide", "--final", "D-0003", who="scientist-H1"))
    assert flow.rows(project) == {independent: "ready", child: "ready", deferred: "deferred"}  # the parent passed
    assert not any(child in text for _, text in fake.prompts[n:])  # nobody is woken for it: it is a row
    assert f"{child}@1" in flow.row(project, child).text
    ok(rl("hypothesis", "defer", deferred, "--clear", who=C))
    assert flow.rows(project) == {independent: "ready", child: "ready", deferred: "ready"}


def test_approval_without_eligible_nodes_recovers_and_closes_after_quiet(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    ok(rl("session", "open", C))
    coord = opened(project)[C]
    fake.call("tab", "close", coord["herdr_tab"])
    ok(rl("tree", "open", who=C))
    builder = opened(project)[B]
    monkeypatch.setenv(ENV_SESSION_INSTANCE, builder["id"])
    draft(project, {"parent": "H-0001"})
    without_wake = lambda *_args, **_kw: []  # noqa: E731
    with monkeypatch.context() as interrupt:
        interrupt.setattr(sessions, "wake_all", without_wake)
        ok(rl("tree", "record", "--approval", "Yes, keep the gate", who=B))
    assert flow.rows(project)["H-0002"] == "parent"  # H-0001 is untested: a row, which is no reason to open anyone
    watch.beat(project)
    new = opened(project)[C]
    assert new["id"] != coord["id"]
    assert any(pane == new["herdr_pane"] and "rl tree receive D-0002" in text for pane, text in fake.prompts)
    monkeypatch.setenv(ENV_SESSION, B)
    hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root), "prompt": "One more question"}))
    assert "left open" in ok(rl("tree", "receive", "D-0002", who=C))
    assert not sessions.tree_is_closing(project.project, opened(project)[B])
    with project.write() as tx:
        tx.update(builder["id"], {"last_user_at": "2020-01-01T00:00:00+00:00"})
    watch.beat(project)
    assert "rl tree receive D-0002" in fake.prompts[-1][1]
    close = fake.call

    def crash_after_close(*args, **kwargs):
        result = close(*args, **kwargs)
        if args == ("tab", "close", builder["herdr_tab"]):
            raise SystemExit
        return result

    with monkeypatch.context() as interrupt:
        interrupt.setattr(herdr, "call", crash_after_close)
        with pytest.raises(SystemExit):
            sessions.close(project, B, "received", expect=builder["id"], tree_route="D-0002")
    assert "its record ended" in ok(rl("tree", "receive", "D-0002", who=C))
    assert fake.calls.count(("tab", "close", builder["herdr_tab"])) == 1
    assert "close-session" not in flow.types(project, C, reports=True)
    with project.read() as tx:
        assert len(tx.events("tree.received", "D-0002")) == 1


def test_an_old_approval_cannot_close_a_builder_reused_by_a_new_request(project, rl, fake, monkeypatch):
    builder, result = approval(project, rl, monkeypatch, [{"key": "first"}])
    before = ok(rl("session", "list"))
    assert "rl tree receive D-0001" in before
    ok(rl("tree", "open", "--note", "new draft", who=C))
    assert opened(project)[B]["id"] == builder["id"]
    researcher = "researcher-T-0001"
    assert "saw approval" in ok(rl("tree", "receive", result["id"], who=researcher))
    assert "tree-approval" in flow.types(project, C)
    with project.read() as tx:
        assert [e["actor"] for e in tx.events("tree.approval_seen", result["id"])] == [researcher]
        assert not tx.events("tree.received", result["id"])
    ok(rl("tree", "receive", result["id"], who=C))
    assert fake.calls.count(("tab", "close", builder["herdr_tab"])) == 0
    assert flow.types(project, B) == ["tree-build"]


def test_only_latest_approval_without_a_request_can_close_this_instance(project, rl, fake, monkeypatch):
    ok(rl("session", "open", B))
    builder = opened(project)[B]
    monkeypatch.setenv(ENV_SESSION_INSTANCE, builder["id"])
    for name in ("first", "second"):
        draft(project, {"key": name, "title": name})
        ok(rl("tree", "record", "--approval", name, who=B))
    ok(rl("tree", "receive", "D-0001", who=C))
    assert builder["herdr_tab"] in fake.tabs
    ok(rl("tree", "receive", "D-0002", who=C))
    assert fake.calls.count(("tab", "close", builder["herdr_tab"])) == 1


def test_complete_binds_the_revised_route_and_preserves_the_original_tree(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    ok(rl("task", "cancel", "T-0001", "--reason", "configure the revised claim", who=C))
    assert "RQ-0001" in flow.row(project, "H-0001").text
    ok(rl("hypothesis", "revise", "H-0001", "--title", "Improves accuracy", "--reason", "rename", who=C))
    assert "RQ-0001" in flow.row(project, "H-0001").text
    ok(rl("hypothesis", "revise", "H-0001", "--statement", "mean of 5 beats 1", "--reason", "new claim", who=C))
    assert flow.row(project, "H-0001").kind == "approval" and "revision 2 is not covered" in flow.row(project, "H-0001").text
    ok(rl("tree", "open", who=C))
    builder = opened(project)[B]
    monkeypatch.setenv(ENV_SESSION_INSTANCE, builder["id"])
    path = draft(project, {"statement": "mean of 5 beats 1"})
    original = path.read_bytes()
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "test mean of five", who=C))
    ok(rl("request", "new", "--kind", "approval", "--task", "T-0001", "--stuck", "test the revised claim",
          "--options", "approve or change", "--recommend", "approve", who=C))
    ok(rl("request", "answer", "RQ-0002", "--by", "user", "--approve", "--text", "go ahead", who=C))
    with project.write() as tx:
        prep = documents.prepare(project.project, project.project.constraints_path, "constraints")
        cons = documents.register(tx, prep, documents.PROJECT)
        before = tx.all("Hypothesis")
    args = ("tree", "complete", "--request", 1, "--route", "D-0002", "--approval", "RQ-0002", "--constraints", cons)
    out = ok(rl(*args, who=B))
    assert "H-0001@2" in out and "RQ-0002" in out
    assert "D-0002, RQ-0002 covers H-0001@2" in flow.row(project, "H-0001").text
    ok(rl(*args, who=B))
    assert path.read_bytes() == original and "tree-draft" not in flow.types(project, B)
    assert "retained draft" in ok(rl("tree"))
    ok(rl("tree", "open", "--note", "new proposal", who=C))
    out = ok(rl("tree", "record", "--approval", "stale draft", who=B))
    assert "D-0002" in out and path.read_bytes() == original
    with project.read() as tx:
        assert tx.all("Hypothesis") == before
        assert tree.current_request(tx)["n"] == 2 and tree.current_request(tx)["state"] == "open"
        assert len(tx.events("tree.completed", "D-0002")) == 1
    ok(rl("hypothesis", "revise", "H-0001", "--statement", "mean of 7 beats 1", "--reason", "refine", who=C))
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "test seven estimates", who=C))
    ok(rl("request", "new", "--kind", "approval", "--task", "T-0001", "--stuck", "approve the new revision",
          "--options", "approve or change", "--recommend", "approve", who=C))
    ok(rl("request", "answer", "RQ-0003", "--by", "user", "--approve", "--text", "yes", who=C))
    ok(rl("tree", "complete", "--request", 2, "--route", "D-0003", "--approval", "RQ-0003", "--constraints", cons,
          who=B))
    assert path.read_bytes() == original
    with project.read() as tx:
        assert tree.consumed_draft(tx, tree.draft_digest(project.project)) == "D-0002"
        assert tree.current_request(tx)["recorded"] == "D-0003"


@pytest.mark.parametrize("kind", ["route", "verdict", "stop", "phase"])
def test_rationale_can_come_from_the_sealed_file(project, rl, kind):
    flow.approved(project, rl)
    path = project.project.root / "rationale.md"
    path.write_text("# Title\n\nFirst reason,\ncontinued.\n\nMore detail.\n")
    target = "PH-0001" if kind == "phase" else "H-0001"
    args = ["decide", "--kind", kind, "--targets", target, "--rationale-file", path.name]
    if kind == "verdict":
        args += ["--status", "supported", "--did", "tested", "--means", "works"]
    if kind == "stop":
        args += ["--status", "paused"]
    out = json.loads(ok(rl("--json", *args, who=C)))
    with project.read() as tx:
        dec = tx.require(out["id"])
        assert dec["state"] == ("draft" if kind in ("verdict", "stop") else "final")
        assert dec["rationale"] == "First reason, continued."
        assert "More detail." in documents.read(project.project, documents.resolve(tx, dec["rationale_ref"]))


def test_project_advice_remains_until_cited(project, rl, fake):
    flow.approved(project, rl)
    ok(rl("session", "open", C))
    ok(rl("advise", "ask", "--question", "Which project direction?", who=C))
    assert "project-level consultation" in ok(rl("pack", who="advisor-AD-0001"))
    answer = project.project.root / "advice.md"
    answer.write_text("Resource limits favor the smallest experiment.")
    ok(rl("advise", "answer", "AD-0001", "--doc", answer, who="advisor-AD-0001"))
    assert "advice" in fake.prompts[-1][1]
    assert "closed" in ok(rl("pack", "--for", "advisor-AD-0001"))
    args = ("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "next")
    ok(rl(*args, who=C))
    [item] = [i for i in flow.items(project, C) if i.type == "advice"]
    assert item.cmd.startswith("rl show DOC-")
    ok(rl(*args, "--based-on", "AD-0001", who=C))
    assert "advice" not in flow.types(project, C)


def test_slow_recorder_cannot_publish_a_completed_draft_into_a_new_request(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    ok(rl("tree", "open", who=C))
    path = draft(project, {"statement": "previous proposal"})
    old_constraints = project.project.constraints_path.read_bytes()
    tree.constraints_draft(project.project).write_text(flow.CONSTRAINTS + "\n# Previous draft\n")
    ok(rl("hypothesis", "revise", "H-0001", "--statement", "revision", "--reason", "narrow it", who=C))
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "test revision", who=C))
    ok(rl("request", "new", "--kind", "approval", "--task", "T-0001", "--stuck", "test the revised claim",
          "--options", "approve or change", "--recommend", "approve", who=C))
    ok(rl("request", "answer", "RQ-0002", "--by", "user", "--approve", "--text", "go ahead", who=C))
    with project.write() as tx:
        prep = documents.prepare(project.project, project.project.constraints_path, "constraints")
        cons = documents.register(tx, prep, documents.PROJECT)
    old_read = tree.read
    newer = []

    def interleave(project_dir):
        loaded = old_read(project_dir)
        ok(rl("tree", "complete", "--request", 1, "--route", "D-0002", "--approval", "RQ-0002",
              "--constraints", cons, who=B))
        ok(rl("tree", "open", "--note", "go to the next proposal", who=C))
        newer.append(draft(project, {"key": "new", "statement": "new request proposal"}).read_bytes())
        tree.constraints_draft(project.project).write_text(flow.CONSTRAINTS + "\n# New draft\n")
        return loaded

    with monkeypatch.context() as step:
        step.setattr(tree, "read", interleave)
        out = ok(rl("tree", "record", "--approval", "old proposal", who=B))
    assert "route D-0002" in out
    assert path.read_bytes() == newer[0]
    assert project.project.constraints_path.read_bytes() == old_constraints
    assert tree.constraints_draft(project.project).read_text().endswith("# New draft\n")
    with project.read() as tx:
        assert tree.current_request(tx)["n"] == 2 and tree.current_request(tx)["state"] == "open"
        assert len(tx.all("Hypothesis")) == 1


@pytest.mark.parametrize("with_duration", [False, True])
def test_queued_attempt_uses_its_actual_state_and_leaves_an_independent_arm(
        project, rl, fake, with_duration, monkeypatch):
    from test_attempt_clock import R, _ago

    arm = "1" if with_duration else "single"
    if with_duration:
        monkeypatch.setattr(flow, "ARMS", flow.ARMS.replace("name: single", "name: 1"))
    flow.dispatched(project, rl)
    dur = ("--minutes", "10") if with_duration else ()
    args = ("--json", "run", "register", "--task", "T-0002", "--request-id", "first", "--trial",
            "--arm", arm, "--seed", "0")
    att = json.loads(ok(rl(*args, *dur, who=R)))["attempt"]
    if with_duration:
        with project.write() as tx:
            tx.update(att, {"expected_end": _ago(120)})
    ok(rl("run", "record", "--attempt", att, "--state", "queued", "--observed-at", _ago(30), who=R))
    pack = ok(rl("pack", who=R))
    assert f"{att} queued" in pack and "expected end" not in pack
    items = flow.items(project, R)
    index, card = next((n, i) for n, i in enumerate(items, 1) if i.type == "task-card")
    assert f"observe the queued attempts: {att}" in card.ask
    assert "mean3 seed 0" in card.ask and f"continue independent work on {arm}" not in card.ask
    expanded = ok(rl("inbox", "--item", index, who=R))
    assert f"observe the queued attempts: {att}" in expanded
    ok(rl("session", "open", R))
    assert "check rl inbox" in fake.prompts[-1][1] and "as queued" not in fake.prompts[-1][1]  # the card says it, not the notice
    started = _ago(20)  # times relative to now: the queued observation above is recorded at the current time
    ok(rl("run", "record", "--attempt", att, "--state", "running", "--observed-at", started, who=R))
    if with_duration:
        end = (parse_time(started) + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M")
        assert f"running (expected end {end} UTC)" in ok(rl("pack", who=R))
    else:
        assert f"{att} running" in ok(rl("pack", who=R))
    ok(rl("run", "record", "--attempt", att, "--state", "unknown", "--observed-at", _ago(1), who=R))
    assert f"{att} status unknown" in ok(rl("pack", who=R))


def test_prompt_reservation_survives_sender_exit_and_a_late_host_receipt(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    name = "scientist-H1"
    row = opened(project)[name]
    pane = row["herdr_pane"]
    fake.without_receipt.add(pane)
    sent = len(fake.prompts)
    original = herdr.submit

    def submit(target, text, **kwargs):
        assert "delivery may be pending" in sessions.wake(project, name)
        assert len(fake.prompts) == sent
        original(target, text, **kwargs)
        raise SystemExit

    with monkeypatch.context() as interrupt:
        interrupt.setattr(herdr, "submit", submit)
        with pytest.raises(SystemExit):
            rl("question", "--to", name, "--on", "T-0001", "--text", "first?", who=C)
    assert len(fake.prompts) == sent + 1 and fake.prompts[-1][0] == pane
    text = fake.prompts[-1][1]
    fake.set(pane, "working")
    watch.beat(project)
    assert opened(project)[name]["prompt_deliveries"]
    monkeypatch.setenv(ENV_SESSION, name)
    monkeypatch.setenv(ENV_SESSION_INSTANCE, row["id"])
    assert hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root), "prompt": text})) == {}
    assert not opened(project)[name]["prompt_deliveries"]
    assert any(k.startswith("question:") for k in opened(project)[name]["told"])
    fake.set(pane, "idle")
    watch.beat(project)
    assert len(fake.prompts) == sent + 1


def test_recovery_rechecks_that_the_approval_still_waits_before_opening_coordinator(project, rl, fake, monkeypatch):
    draft(project, {"key": "first"})
    with monkeypatch.context() as interrupted:
        interrupted.setattr(sessions, "wake_all", lambda *_args, **_kwargs: [])
        ok(rl("tree", "record", "--approval", "Proceed", who=B))
    original = sessions.open_session

    def receive_before_open(store, name, *args, **kwargs):
        assert name == C
        ok(rl("tree", "receive", "D-0001", who=C))
        return original(store, name, *args, **kwargs)

    monkeypatch.setattr(sessions, "open_session", receive_before_open)
    watch.beat(project)
    assert C not in opened(project) and flow.types(project, C) == [] and list(flow.rows(project)) == ["H-0001"]  # (no constraints file here: no ceiling)


def test_an_old_prompt_receipt_settles_its_item_after_a_retry(project, rl, fake, monkeypatch):
    import time
    from types import SimpleNamespace

    flow.approved(project, rl)
    name = "scientist-H1"
    row = opened(project)[name]
    pane = row["herdr_pane"]
    fake.deaf.add(pane)
    now = [time.time()]
    monkeypatch.setattr(sessions, "time", SimpleNamespace(time=lambda: now[0], monotonic=time.monotonic))
    ok(rl("question", "--to", name, "--on", "T-0001", "--text", "first?", who=C))
    original = fake.prompts[-1][1]
    now[0] += sessions.DELIVERY_GRACE_S + 1
    watch.beat(project)
    assert fake.prompts[-1][1] != original and "first?" in fake.prompts[-1][1]
    monkeypatch.setenv(ENV_SESSION, name)
    monkeypatch.setenv(ENV_SESSION_INSTANCE, row["id"])
    hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root), "prompt": original}))
    assert not opened(project)[name]["prompt_deliveries"]
    n = len(fake.prompts)
    now[0] += sessions.DELIVERY_GRACE_S + 1
    watch.beat(project)
    assert len(fake.prompts) == n


def test_usage_recovery_and_normal_notice_share_one_pending_delivery(project, rl, fake):
    from smooth_research import observe

    flow.approved(project, rl)
    name = "scientist-H1"
    row = opened(project)[name]
    pane = row["herdr_pane"]
    fake.set(pane, "working")
    ok(rl("question", "--to", name, "--on", "T-0001", "--text", "first?", who=C))
    fake.set(pane, "idle")
    fake.deaf.add(pane)
    waiting = flow.items(project, name)
    sent = len(fake.prompts)
    observe._remind(project, row, pane, "idle", "ready", waiting)
    watch._deliver(project, row, pane, name, waiting, [])
    assert len(fake.prompts) == sent + 1
    assert "first?" in fake.prompts[-1][1]


@pytest.mark.parametrize("request_during_close", [True, False])
def test_a_live_close_claim_cannot_be_reused_and_respects_new_user_input(
        project, rl, fake, monkeypatch, request_during_close):
    import time
    from types import SimpleNamespace

    builder, result = approval(project, rl, monkeypatch, [{"key": "first"}])
    now = [time.time()]
    monkeypatch.setattr(sessions, "time", SimpleNamespace(time=lambda: now[0], monotonic=time.monotonic))
    from smooth_research import launch

    real_bound = launch.bound
    crossed = []

    def during_close(store, row):
        if row["id"] == builder["id"] and not crossed:
            with store.read() as tx:
                closing = tx.require(builder["id"]).get("tree_closing_until")
            if closing:
                crossed.append(True)
                now[0] += 100  # an old worker can still be paused here after the nominal deadline
                if request_during_close:
                    ok(rl("tree", "open", "--note", "a new draft", who=C))
                    assert not any(p == builder["herdr_pane"] and "a new draft" in text for p, text in fake.prompts)
                    monkeypatch.setenv(ENV_SESSION, B)
                    assert hooks.stop("claude", json.dumps({"cwd": str(project.project.root)})) == {}
                else:
                    monkeypatch.setenv(ENV_SESSION, B)
                    hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root),
                                                            "prompt": "I have more changes"}))
        return real_bound(store, row)

    monkeypatch.setattr(launch, "bound", during_close)
    ok(rl("tree", "receive", result["id"], who=C))
    assert crossed
    if request_during_close:
        assert opened(project)[B]["id"] != builder["id"]
        assert fake.calls.count(("tab", "close", builder["herdr_tab"])) == 1
    else:
        assert opened(project)[B]["id"] == builder["id"]
        assert fake.calls.count(("tab", "close", builder["herdr_tab"])) == 0


def test_rationale_file_errors_leave_no_decision_or_document_and_explicit_summary_wins(project, rl):
    flow.approved(project, rl)
    path = project.project.root / "rationale.md"
    args = ("decide", "--kind", "route", "--targets", "H-0001")
    with project.read() as tx:
        before = (tx.all("Decision"), tx.all("DocRevision"))
    assert rl(*args, who=C)[0] != 0
    assert rl(*args, "--rationale-file", path.name, who=C)[0] != 0
    path.write_text("  \n\n")
    assert rl(*args, "--rationale-file", path.name, who=C)[0] != 0
    with project.read() as tx:
        assert (tx.all("Decision"), tx.all("DocRevision")) == before
    path.write_text("Title only\n==========\n")
    ok(rl(*args, "--rationale-file", path.name, who=C))
    second = path.with_name("full rationale.md")
    second.write_text("Much more detail.")
    ok(rl(*args, "--rationale-file", second.name, "--rationale", "My summary", who=C))
    with project.read() as tx:
        assert tx.require("D-0002")["rationale"] == "Title only"
        dec = tx.require("D-0003")
        assert dec["rationale"] == "My summary"
        assert documents.read(project.project, documents.resolve(tx, dec["rationale_ref"])) == "Much more detail."


def test_review_answer_can_close_a_finding_and_file_a_low_note_without_an_attachment(project, rl):
    flow.designed(project, rl)
    who = "reviewer-RV-0001"
    at = flow.head(project, "T-0002")
    ok(rl("review", "request", "T-0002", who="scientist-H1"))
    args = ("review", "answer", "RV-0001", "--at", at)
    finding = [{"category": "method", "severity": "medium", "text": "Clarify why there are two arms",
                "loc": f"{at}:src/avg/arms.yaml"}]
    ok(rl(*args, "--verdict", "fail", "--findings", json.dumps(finding), who=who))
    ok(rl("review", "request", "T-0002", "--recheck-of", "RV-0001", who="scientist-H1"))
    close = '[{"n":1,"status":"fixed"}]'
    finding[0] |= {"severity": "low", "text": "Describe the seed choice"}
    cmd = (*args, "--verdict", "pass", "--findings", json.dumps(finding), "--close", close)
    with project.read() as tx:
        before = (tx.events("review.answered"), tx.events("finding.closed"), tx.require("RV-0001"))
    assert rl(*cmd, "--doc", "missing.md", who=who)[0] != 0
    ok(rl("discuss", "RV-0001", "--text", "The host declined the earlier submission.", who=who))
    with project.read() as tx:
        after = (tx.events("review.answered"), tx.events("finding.closed"), tx.require("RV-0001"))
        assert after == before and after[-1]["status"] == "waiting"
    ok(rl(*cmd, who=who))
    with project.read() as tx:
        rv = tx.require("RV-0001")
        assert rv["status"] == "passed" and not rv.get("answer_ref")
        assert [(f["severity"], f["status"]) for f in rv["findings"]] == [("medium", "fixed"), ("low", "open")]


def test_usage_receipt_leaves_a_delayed_deadline_receipt_available(project, rl, fake, monkeypatch):
    import time
    from types import SimpleNamespace

    from smooth_research import observe

    flow.approved(project, rl)
    name = "scientist-H1"
    row = opened(project)[name]
    pane = row["herdr_pane"]
    now = [time.time()]
    monkeypatch.setattr(sessions, "time", SimpleNamespace(time=lambda: now[0], monotonic=time.monotonic))
    ok(rl("question", "--to", name, "--on", "T-0001", "--text", "Which setting?", who=C))
    [item] = [i for i in flow.items(project, name) if i.type == "question"]
    fake.deaf.add(pane)
    watch._deliver(project, row, pane, name, [], [item])
    deadline = fake.prompts[-1][1]
    now[0] += sessions.DELIVERY_GRACE_S + 1
    observe._remind(project, row, pane, "idle", "ready", [item])
    usage = fake.prompts[-1][1]
    monkeypatch.setenv(ENV_SESSION, name)
    monkeypatch.setenv(ENV_SESSION_INSTANCE, row["id"])
    for text in (usage, deadline):
        hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root), "prompt": text}))
    row = opened(project)[name]
    assert item.key() in row["reminded"] and not row["prompt_deliveries"]


def test_tree_close_retry_uses_the_live_dialog_state_without_a_watcher(project, rl, fake, monkeypatch):
    builder, result = approval(project, rl, monkeypatch, [{"key": "first"}])
    pane = builder["herdr_pane"]
    fake.set(pane, "blocked")
    watch.beat(project)
    assert opened(project)[B]["needs_decision"]
    assert "blocked" in ok(rl("tree", "receive", result["id"], who=C))
    fake.set(pane, "idle")  # the dialog was answered manually, without another beat to update the row
    assert "tree-builder: closed" in ok(rl("tree", "receive", result["id"], who=C))
    assert fake.calls.count(("tab", "close", builder["herdr_tab"])) == 1


def test_tree_close_checks_live_activity_after_reading_user_quiet_state(project, rl, fake, monkeypatch):
    from contextlib import contextmanager

    builder, result = approval(project, rl, monkeypatch, [{"key": "first"}])
    original = type(project).read
    exchanged = []

    @contextmanager
    def interleave(store, *args, **kwargs):
        with original(store, *args, **kwargs) as tx:
            yield tx
            after = bool(kwargs.get("timeout") == 1 and tx.require(builder["id"]).get("tree_closing_until"))
        if after and len(exchanged) < 2:
            exchanged.append(True)
            if len(exchanged) == 2:
                monkeypatch.setenv(ENV_SESSION, B)
                hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root), "prompt": "Keep this open"}))
                fake.set(builder["herdr_pane"], "working")

    monkeypatch.setattr(type(project), "read", interleave)
    assert "no longer idle" in ok(rl("tree", "receive", result["id"], who=C))
    assert len(exchanged) == 2 and opened(project)[B]["last_user_at"]
    assert fake.calls.count(("tab", "close", builder["herdr_tab"])) == 0
