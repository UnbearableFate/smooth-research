"""Reproduce the dispatch, session, and CLI cases reported by llm-opt on 2026-12-02."""

import json

import flow
import gitspy
import pytest
from conftest import git
from flow import ok
from test_inbox_rules import register_review_test, review_request
from test_watch import fake, opened  # noqa: F401

from smooth_research import herdr, hooks, inbox, sessions, snapshot, store, watch
from smooth_research.cli import build_parser

S = "scientist-H1"
R = "researcher-T-0002"
RV = "reviewer-RV-0001"
T = "T-0002"
RQ = "RQ-0002"
COORD = "coordinator"
STAMP = "2026-12-02T08:00:00+00:00"


def request(rl, *args, who=S):
    return rl("request", *args, "--stuck", "can we share a prefix?", "--options", "yes or no",
              "--recommend", "yes", "--task", "T-0001", who=who)


def prep(rl, title="shared prefix", who=S):
    return json.loads(ok(rl("--json", "task", "create", "--kind", "prep", "--title", title,
                            "--requirement", title, "--done-check", "true", who=who)))["id"]


def answer_review(project, rl, verdict="pass", findings=None):
    args = ["--findings", json.dumps(findings)] if findings else []
    return ok(rl("review", "answer", "RV-0001", "--verdict", verdict, "--at", flow.head(project, T)[:12],
                 *args, who=RV))


def only(project, who, kind):
    return [i for i in flow.items(project, who, reports=True) if i.type == kind]


def stop(project, monkeypatch, name):
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", name)
    return hooks.stop("codex", json.dumps({"cwd": str(project.project.root)}))


def test_request_wait_converts_a_self_block_and_restores_the_review_once(project, rl, fake, monkeypatch):
    review_request(project, rl)
    answer_review(project, rl, "fail", [{"category": "method", "severity": "medium",
                                         "text": "Decide whether to share the prefix", "loc": "src/avg/sim.py"}])
    [before] = only(project, S, "review-verdict")
    with project.read() as tx:
        finding = tx.require("RV-0001")["findings"]
        sealed = tx.require(T).get("design_commit")
        sid = sessions.open_record(tx, S)["id"]
    assert sessions.mark_told(project, sid, [before], "test")

    ok(request(rl, "new"))
    ok(rl("request", "forward", RQ, who=COORD))
    ok(rl("task", "block", T, "--reason", "design", "--note", "old self-block", who=S))
    ok(rl("task", "block", T, "--waits-on", RQ, "--note", "the prefix depends on the decision", who=S))
    [wait] = only(project, S, "dispatch-wait")
    assert "the user" in wait.ask and RQ in wait.ask
    assert "the prefix depends on the decision" in ok(rl("pack", "--for", S))
    assert RQ in ok(rl("show", T)) and not only(project, S, "review-verdict")
    assert not only(project, S, "design-block") and not only(project, S, "hypothesis-task")
    assert RQ in ok(rl("inbox", "--for", "user"))
    assert "missed" not in ok(rl("doctor"))
    sibling = prep(rl, "a separate check")
    assert only(project, S, "hypothesis-task")

    fake.set(opened(project)[S]["herdr_pane"], "working")
    result = json.loads(ok(rl("--json", "request", "answer", RQ, "--by", "user", "--text", "Yes", who=COORD)))
    assert result["wake"].count(S) == 1
    [after] = only(project, S, "review-verdict")
    assert after.key() != before.key() and "Decide whether to share the prefix" in after.note
    assert RQ in after.note
    assert after.subject in stop(project, monkeypatch, S)["reason"]
    assert stop(project, monkeypatch, S) == {}
    with project.read() as tx:
        task = tx.require(T)
        assert (task["holder"], task["state"], task.get("design_commit")) == (S, "active", sealed)
        assert tx.require("RV-0001")["findings"] == finding
        assert tx.events("task.blocked", T)[0]["summary"].endswith("old self-block")
        assert tx.require(sibling)["holder"] == S


def test_task_wait_retains_dependencies_and_announces_cancellation_with_other_prerequisites_pending(project, rl, fake):
    review_request(project, rl)
    answer_review(project, rl)
    first, other = prep(rl), prep(rl, "another stage")
    ok(rl("task", "block", T, "--waits-on", first, "--note", "need its output", who=S))
    ok(rl("link", T, "depends_on", other, who=S))
    for target in (T, "T-9999"):
        assert rl("task", "block", T, "--waits-on", target, "--note", "invalid", who=S)[0] != 0
    assert rl("task", "block", first, "--waits-on", T, "--note", "cycle", who=S)[0] != 0
    assert rl("task", "block", T, "--waits-on", other, "--note", "taken by someone else", who=COORD)[0] != 0

    result = json.loads(ok(rl("--json", "task", "cancel", first, "--reason", "use existing prefix", who=COORD)))
    assert S in result["wake"]
    [verdict] = only(project, S, "review-verdict")
    assert "cancelled" in verdict.note and "replace" in verdict.note
    pane = opened(project)[S]["herdr_pane"]
    assert sum(p == pane and "cancelled" in text and "review-verdict" in text for p, text in fake.prompts) == 1
    watch.beat(project)
    assert sum(p == pane and "cancelled" in text and "review-verdict" in text for p, text in fake.prompts) == 1

    ok(rl("task", "block", T, "--waits-on", other, "--note", "new target", who=S))
    assert not only(project, S, "review-verdict")
    ok(rl("task", "block", T, "--clear-wait", who=S))
    assert only(project, S, "review-verdict")
    ok(rl("task", "block", T, "--waits-on", other, "--note", "wait again", who=S))
    ok(rl("task", "dispatch", T, "--note", "proceed early", who=S))
    with project.read() as tx:
        assert not tx.require(T).get("dispatch_wait_on")
        assert {edge["id"] for edge in tx.out(T, "depends_on")} == {first, other}
        assert tx.require(T)["design_commit"] == flow.head(project, T)


def test_request_modes_validate_before_changing_any_records(project, rl, fake, capsys):
    flow.approved(project, rl)
    with project.read() as tx:
        before = tx.meta()["data_version"]
    prompts = list(fake.prompts)
    code, _, err = request(rl, "--by", "user")
    assert code == 1 and "--by is only for rl request answer" in err
    with project.read() as tx:
        assert tx.meta()["data_version"] == before and len(tx.all("Ask")) == 1
    assert fake.prompts == prompts
    ok(request(rl))
    with project.read() as tx:
        events = tx.events(entity_id=RQ)
    prompts = list(fake.prompts)
    assert rl("request", "forward", RQ, "--kind", "decision", who=COORD)[0] == 1
    assert rl("request", "answer", RQ, "--by", "user", "--text", "Yes", "--approve", who=COORD)[0] == 1
    with project.read() as tx:
        assert tx.require(RQ)["state"] == "open"
        assert tx.events(entity_id=RQ) == events
    assert fake.prompts == prompts
    ok(rl("request", "forward", RQ, who=COORD))
    ok(rl("request", "answer", RQ, "--by", "user", "--text", "Yes", who=COORD))
    ok(request(rl, "new"))
    with pytest.raises(SystemExit) as exit_:
        build_parser().parse_args(["request", "--help"])
    assert exit_.value.code == 0
    help_text = capsys.readouterr().out
    assert all(form in help_text for form in ("rl request [new]", "rl request forward", "rl request answer"))


def register(rl, request_id, *args, task=T, who=S):
    return json.loads(ok(rl("--json", "run", "register", "--task", task, "--request-id", request_id, *args,
                            who=who)))


def record(rl, attempt, state, *args, who=S):
    return ok(rl("run", "record", "--attempt", attempt, "--state", state, "--observed-at", STAMP, *args, who=who))


def binding(job):
    return ("--source", "pbs", "--exec-kind", "hpc_job", "--exec-namespace", "test:pbs", "--exec-id", job)


def test_explicit_empty_seeds_accept_only_no_seed_and_keep_the_other_arm_checks(project, rl):
    flow.designed(project, rl)
    wt = flow.worktree(project, T)
    manifest = wt / "src/avg/arms.yaml"
    text = manifest.read_text().replace("name: single\n    seeds: [0]", "name: single\n    seeds: []\n    split: dev")
    manifest.write_text(text.replace("metrics:", "  - name: omitted\n  - name: null_seed\n    seeds: [null]\nmetrics:"))
    git(wt, "commit", "-qam", "use a deterministic arm")
    ok(rl("task", "dispatch", T, who=S))
    cases = [(("single",), False), (("single", "--seed", "0"), True), (("single", "--split", "test"), True),
             (("mean3", "--seed", "0"), False), (("mean3",), True), (("mean3", "--seed", "1"), True),
             (("omitted", "--seed", "7"), False), (("null_seed", "--seed", "7"), False)]
    for n, ((arm, *options), deviates) in enumerate(cases):
        out = register(rl, f"arm-{n}", "--arm", arm, *options, who=R)
        with project.read() as tx:
            assert bool(tx.require(out["run"], "Run").get("deviates")) == deviates


def test_run_handled_reports_each_state_and_preserves_the_changes(project, rl, monkeypatch):
    flow.dispatched(project, rl)
    states = ["queued", "running", "unknown", "prepared", "ended"]
    attempts = {state: register(rl, state, "--trial", "--minutes", "20", who=R)["attempt"] for state in states}
    for state, att in attempts.items():
        if state != "prepared":
            record(rl, att, state, who=R)
    monkeypatch.setattr("smooth_research.runs.now_utc", lambda: STAMP)
    out = ok(rl("run", "handled", ",".join(attempts.values()), "--note", "looked", who=R))
    with project.read() as tx:
        for state in states[:-1]:
            row = tx.require(attempts[state])
            assert f"{row['id']} {state} (expected end 08:20 UTC)" in out
            assert row["expected_end"] == "2026-12-02T08:20:00+00:00"
            assert not row.get("disposed_of")
        ended = tx.require(attempts["ended"])
        assert ended["disposed_of"] == ended["last_record_id"]
    assert f"handled: {attempts['ended']}" in out and f"{attempts['prepared']} is only prepared" in out
    no_duration = register(rl, "no-duration", "--trial", who=R)["attempt"]
    out = ok(rl("run", "handled", no_duration, "--note", "looked", who=R))
    assert "no expected duration" in out and f"{no_duration} prepared" in out


def test_design_count_reads_live_branch_then_fixed_delivery_and_can_report_unknown(project, rl, tmp_path):
    flow.dispatched(project, rl)
    branch = flow.worktree(project, T)
    base = flow.head(project, T)

    def check(n):
        items = flow.items(project, R)
        pos = next(index for index, item in enumerate(items, 1) if item.subject == T)
        for command in (("task", "check", T), ("inbox", "--for", R, "--item", str(pos))):
            with gitspy.git_in_lock() as calls:
                out = ok(rl(*command))
            assert f"{n} commit(s) after design {base[:9]}" in out
            assert not any("rev-list" in call and "--count" in call for call in calls)

    check(0)
    git(branch, "commit", "--allow-empty", "-qm", "first research commit")
    check(1)
    ok(rl("task", "deliver", T, "--conclusion", "completed", "--limitations", "none", who=R))
    git(branch, "commit", "--allow-empty", "-qm", "after delivery")
    assert f"1 commit(s) after design {base[:9]}" in ok(rl("task", "check", T))
    with project.write() as tx:
        tx.update(T, {"delivered_commit": None, "branch": "missing-branch"})
    assert f"cannot count commits after design {base[:9]}" in ok(rl("task", "check", T))
    with project.write() as tx:
        tx.update(T, {"design_commit": "d" * 40, "delivered_commit": flow.head(project, T)})
    assert "cannot count commits after design ddddddddd" in ok(rl("task", "check", T))
    saved = tmp_path / "snapshot"
    ok(rl("export", "--out", str(saved)))
    restored = tmp_path / "records-only"
    snapshot.restore(str(saved), str(restored))
    assert "cannot count commits after design ddddddddd" in ok(rl("--project", restored, "task", "check", T))


def test_post_verdict_first_binding_hides_the_prompt_and_keeps_the_job_end(project, rl, fake, monkeypatch):
    review_request(project, rl)
    monkeypatch.setattr(store, "now_utc", lambda: STAMP)
    attempt = register(rl, "pre-registered", "--trial")["attempt"]
    fake.set(opened(project)[S]["herdr_pane"], "working")
    answer_review(project, rl)
    [verdict] = only(project, S, "review-verdict")
    record(rl, attempt, "queued", "--record-id", "PBS status first " + "x" * 500, *binding("370"))
    assert not only(project, S, "review-verdict")
    s = opened(project)[S]
    with project.read() as tx:
        assert verdict.key() not in {i.key() for i in sessions.untold(tx, project.project.config, S, s)}
        review_event = tx.events("review.answered", "RV-0001")[-1]
        run_event = tx.events("run.record", attempt)[-1]
        assert review_event["created_at"] == run_event["created_at"] and review_event["seq"] < run_event["seq"]
        assert len(run_event["summary"]) == 500
    assert "review-verdict" not in stop(project, monkeypatch, S).get("reason", "")
    fake.set(s["herdr_pane"], "idle")
    monkeypatch.setattr(watch, "deadline_minutes", lambda *_: 0)
    watch.beat(project)
    assert not any("review-verdict" in text for _, text in fake.prompts)
    record(rl, attempt, "ended", "--outcome", "success")
    assert any(i.subject == attempt for i in only(project, S, "job-ended"))


def test_pre_verdict_binding_polls_corrections_and_other_work_leave_the_prompt(project, rl, monkeypatch):
    review_request(project, rl)
    monkeypatch.setattr(store, "now_utc", lambda: STAMP)
    attempt = register(rl, "pre-bound", "--trial", "--minutes", "20")["attempt"]
    pre = ("--record-id", "older job", *binding("100"))
    record(rl, attempt, "queued", *pre)
    test = register_review_test(rl)
    other = register(rl, "other task", "--trial", task=prep(rl, "another task"))["attempt"]
    answer_review(project, rl)
    [verdict] = only(project, S, "review-verdict")

    record(rl, attempt, "queued", *pre)
    record(rl, attempt, "running", *binding("100"))
    ok(rl("run", "handled", attempt, "--minutes", "45", "--note", "checked it", who=S))
    record(rl, attempt, "running", "--observation", '{"correction_of":"older job"}',
           "--note", "scheduler confirmed the ID",
           *binding("101"))
    record(rl, test, "queued", *binding("201"), who=RV)
    record(rl, other, "queued", *binding("301"))
    assert [i.key() for i in only(project, S, "review-verdict")] == [verdict.key()]


@pytest.mark.parametrize("first_pass", [True, False])
def test_only_the_final_review_sends_its_author_the_instance_close_command(
        project, rl, fake, monkeypatch, first_pass):
    review_request(project, rl)
    reviewer = opened(project)[RV]
    if not first_pass:
        answer_review(project, rl, "fail")
        assert RV in opened(project) and not only(project, S, "close-session")
        ok(rl("review", "request", T, "--recheck-of", "RV-0001", who=S))
    answer_review(project, rl, "pass" if first_pass else "fail")
    [item] = only(project, S, "close-session")
    assert item.cmd == f"rl session close {RV} --expect {reviewer['id']}"
    assert any(p == opened(project)[S]["herdr_pane"] and item.cmd in text for p, text in fake.prompts)
    assert not only(project, COORD, "close-session") and RV in opened(project)
    ok(rl("session", "close", RV, "--expect", reviewer["id"], who=S))
    assert RV not in opened(project) and not only(project, S, "close-session")
    monkeypatch.setattr(watch, "deadline_minutes", lambda *_: 0)
    count = sum(item.cmd in text for _, text in fake.prompts)
    watch.beat(project)
    assert sum(item.cmd in text for _, text in fake.prompts) == count

    ok(rl("session", "open", RV, who=S))
    replacement = opened(project)[RV]
    assert replacement["id"] != reviewer["id"]
    assert "session changed" in ok(rl("session", "close", RV, "--expect", reviewer["id"], who=S))
    assert opened(project)[RV]["id"] == replacement["id"]


@pytest.mark.parametrize("busy", [True, False])
def test_acceptance_closes_its_idle_researcher_or_leaves_one_observer_reminder(project, rl, fake, monkeypatch, busy):
    flow.approved(project, rl)
    assert prep(rl) == T
    ok(rl("task", "dispatch", T, who=S))
    researcher = opened(project)[R]
    deliver = ("task", "deliver", T, "--conclusion", "ready", "--limitations", "none")
    ok(rl(*deliver, who=R))
    assert R in opened(project) and not only(project, S, "close-session")
    ok(rl("task", "return", T, "--reason", "check again", who=S))
    ok(rl(*deliver, who=R))
    assert opened(project)[R]["id"] == researcher["id"]
    if busy:
        fake.set(researcher["herdr_pane"], "working")
    ok(rl("task", "accept", T, who=S))
    if not busy:
        assert R not in opened(project) and not only(project, S, "close-session")
        return

    [item] = only(project, S, "close-session")
    author = opened(project)[S]["herdr_pane"]
    def notice_count():
        return sum(pane == author and item.cmd in txt for pane, txt in fake.prompts)
    calls = len(fake.calls)
    watch.beat(project)
    assert notice_count() == 0
    fake.set(researcher["herdr_pane"], "idle")
    fake.set(author, "working")
    watch.beat(project)
    assert notice_count() == 0
    fake.set(author, "idle")
    watch.beat(project)
    assert notice_count() == 1 and R in opened(project)
    assert not any(call[:2] == ("tab", "close") for call in fake.calls[calls:])
    with project.write() as tx:
        session = sessions.open_record(tx, S)
        assert item.key() in session["told"]
        tx.update(session["id"], {"told": {**session["told"], item.key(): "2000-01-01T00:00:00+00:00"}})
    watch.beat(project)
    watch.beat(project)
    assert notice_count() == 2
    assert stop(project, monkeypatch, S) == {}


def test_an_automatic_acceptance_reports_to_the_releaser_and_waits_for_followup_work(project, rl, fake):
    flow.approved(project, rl)
    assert prep(rl, who=COORD) == T
    ok(rl("task", "release", T, who=COORD))
    followup = prep(rl, "follow-up")
    ok(rl("task", "claim", followup, who=R))
    ok(rl("task", "test", T, who=R))
    out = ok(rl("task", "deliver", T, "--conclusion", "ready", "--limitations", "none", who=R))
    assert "accepted" in out and R in opened(project)
    assert not only(project, COORD, "close-session")
    ok(rl("task", "cancel", followup, "--reason", "no longer required", who=S))
    [item] = only(project, COORD, "close-session")
    assert item.frm == R and not only(project, S, "close-session")
    assert R in opened(project)


def test_third_party_cancellation_keeps_the_closing_instructions_with_the_offline_delegator(project, rl, fake):
    flow.approved(project, rl)
    assert prep(rl) == T
    ok(rl("task", "dispatch", T, who=S))
    ok(request(rl, who=COORD))
    ok(rl("task", "block", "T-0001", "--waits-on", RQ, "--note", "wait for user", who=S))
    del fake.agents[opened(project)[S]["herdr_pane"]]
    watch.beat(project)
    starts = len([call for call in fake.calls if call[:2] == ("agent", "start")])
    ok(rl("task", "cancel", T, "--reason", "obsolete", who=COORD))
    assert R in opened(project) and [i.frm for i in only(project, S, "close-session")] == [R]
    watch.beat(project)
    assert S not in opened(project)
    assert len([call for call in fake.calls if call[:2] == ("agent", "start")]) == starts


def test_accepting_an_explicit_prerequisite_wakes_its_holder(project, rl, fake):
    review_request(project, rl)
    answer_review(project, rl)
    dependency = prep(rl)
    ok(rl("task", "dispatch", dependency, who=S))
    ok(rl("task", "block", T, "--waits-on", dependency, "--note", "need the prefix", who=S))
    ok(rl("task", "deliver", dependency, "--conclusion", "prefix ready", "--limitations", "none",
          who=f"researcher-{dependency}"))
    [wait] = only(project, S, "dispatch-wait")
    assert f"waiting for {S}" in wait.ask and "delivered" in wait.ask
    assert [i.subject for i in only(project, S, "task-conclusion")] == [dependency]
    accepted = json.loads(ok(rl("--json", "task", "accept", dependency, who=COORD)))
    assert accepted["wake"].count(S) == 1
    [verdict] = only(project, S, "review-verdict")
    assert f"{dependency} accepted" in verdict.note


def test_an_explicit_wait_on_a_hypothesis_task_leaves_its_independent_child_actionable(project, rl):
    flow.approved(project, rl)
    ok(request(rl))
    child = prep(rl, "ready to do independently")
    ok(rl("task", "block", "T-0001", "--waits-on", RQ, "--note", "wait to decide the design", who=S))
    assert not only(project, S, "hypothesis-task")
    assert [i.subject for i in only(project, S, "task-card")] == [child]
    assert [i.subject for i in only(project, S, "dispatch-wait")] == ["T-0001"]


def test_delegated_close_respects_a_codex_dialog_even_when_herdr_says_idle(project, rl, fake, monkeypatch):
    review_request(project, rl)
    reviewer = opened(project)[RV]
    fake.set(opened(project)[S]["herdr_pane"], "working")
    answer_review(project, rl)
    fake.set(opened(project)[S]["herdr_pane"], "idle")
    screen = "Hooks need review\n1 hook is new or changed.\n› 1. Approve"
    monkeypatch.setattr(herdr, "read", lambda pane: screen if pane == reviewer["herdr_pane"] else "ready")

    out = ok(rl("session", "close", RV, "--expect", reviewer["id"], who=S))
    assert "left open (blocked)" in out
    watch.beat(project)
    assert RV in opened(project)
    assert not any("close-session" in message for _, message in fake.prompts)
    assert not any(call[:2] == ("tab", "close") for call in fake.calls)


def test_work_delivered_during_delegated_close_reaches_a_successor(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    assert prep(rl) == T
    ok(rl("task", "dispatch", T, who=S))
    researcher = opened(project)[R]
    fake.set(researcher["herdr_pane"], "working")
    ok(rl("task", "cancel", T, "--reason", "use previous output", who=S))
    fake.set(researcher["herdr_pane"], "idle")
    real = fake.call

    def close_after_new_work(*args, **kwargs):
        if args == ("tab", "close", researcher["herdr_tab"]):
            out = ok(rl("question", "--to", R, "--on", T, "--text", "Which prefix should we reuse?", who=S))
            assert "told" in out
            assert any("Which prefix should we reuse?" in text for _, text in fake.prompts)
        return real(*args, **kwargs)

    monkeypatch.setattr(herdr, "call", close_after_new_work)
    ok(rl("session", "close", R, "--expect", researcher["id"], who=S))
    assert R not in opened(project)
    with project.read() as tx:
        assert not sessions.hand_closed(tx, R)
        assert any(i.type == "question" for i in sessions.undelivered(tx, project.project.config, R))
    monkeypatch.setattr(inbox, "minutes_since", lambda *_: 60)
    watch.beat(project)
    assert opened(project)[R]["id"] != researcher["id"]
    assert any("Which prefix should we reuse?" in text for text in (p[1] for p in fake.prompts[-2:]))


def test_a_researcher_remains_available_to_close_the_review_it_commissioned(project, rl, fake):
    flow.approved(project, rl)
    assert prep(rl) == T
    ok(rl("task", "dispatch", T, who=S))
    ok(rl("review", "request", T, who=R))
    reviewer = opened(project)[RV]
    fake.set(reviewer["herdr_pane"], "working")
    ok(rl("task", "cancel", T, "--reason", "use previous output", who=S))
    assert R in opened(project) and RV in opened(project)
    assert [i.frm for i in only(project, R, "close-session")] == [RV]
    assert not only(project, S, "close-session")

    out = ok(rl("session", "close", RV, "--expect", reviewer["id"], who=R))
    assert "left open (working)" in out
    fake.set(reviewer["herdr_pane"], "idle")
    ok(rl("session", "close", RV, "--expect", reviewer["id"], who=R))
    [item] = only(project, S, "close-session")
    assert item.frm == R
    watch.beat(project)
    assert any(pane == opened(project)[S]["herdr_pane"] and item.cmd in text for pane, text in fake.prompts)
    ok(rl("session", "close", R, "--expect", opened(project)[R]["id"], who=S))
    assert not {R, RV} & opened(project).keys()


def test_a_closing_command_in_the_handoff_output_is_reminded_once(project, rl, fake, monkeypatch):
    review_request(project, rl)
    out = ok(rl("task", "cancel", T, "--reason", "unnecessary", who=S))
    [item] = only(project, S, "close-session")
    assert item.cmd in out and item.key() in opened(project)[S]["told"]
    assert not any(item.cmd in text for _, text in fake.prompts)
    monkeypatch.setattr(watch, "deadline_minutes", lambda *_: 0)
    watch.beat(project)
    watch.beat(project)
    assert sum(item.cmd in text for _, text in fake.prompts) == 1
    assert item.key() in opened(project)[S]["reminded"]


@pytest.mark.parametrize("legacy", [True, False])
def test_a_truncated_rebound_summary_never_replaces_the_first_binding_sequence(project, rl, legacy):
    review_request(project, rl)
    attempt = register(rl, "pre-bound", "--trial")["attempt"]
    first = "first " + "x" * 250
    second = "second " + "y" * 250
    record(rl, attempt, "queued", "--record-id", first, *binding("100"))
    if legacy:
        with project.write() as tx:
            [edge] = tx.out(attempt, "bound_to")
            tx.unlink("bound_to", attempt, edge["id"])
            tx.link("bound_to", attempt, edge["id"], observation=first)
    answer_review(project, rl)
    [before] = only(project, S, "review-verdict")
    record(rl, attempt, "running", "--record-id", second, "--observation", json.dumps({"correction_of": first}),
           "--note", "job ID corrected", *binding("101"))
    with project.read() as tx:
        [rebound] = tx.events("run.rebound", attempt)
        assert len(rebound["summary"]) == 500
    assert [i.key() for i in only(project, S, "review-verdict")] == [before.key()]
