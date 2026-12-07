"""Only handoffs wake a session (design 2026-12-07, 3): what each to-do item does is told by one table, the schedule of
routes is a table and no item, and a researcher's own queued job does not renew its card."""

import ast
import json
import os
from pathlib import Path

import flow
from flow import ok
from test_llm_opt_020_040 import approval
from test_watch import fake, opened  # noqa: F401  (the fake herdr)

from smooth_research import hooks, inbox, sessions, watch
from smooth_research.roles import ENV_SESSION, ENV_SESSION_INSTANCE

C, S, R, RV = "coordinator", "scientist-H1", "researcher-T-0002", "reviewer-RV-0001"
TOLD_ONCE = "[smooth-research] New since you last looked"


# -- the table ---------------------------------------------------------------------------------------------------------

# the types the rules build with an expression, by hand: f"{kind}-task", the block reasons, the message kinds, ...
DYNAMIC = {
    "f'{t['kind']}-task'": {"hypothesis-task", "tree-task", "phase-task"},
    "f'{t['kind']}-task' if not t.get('return_note') else 'returned'": {"hypothesis-task", "tree-task", "phase-task",
                                                                          "returned"},
    "f'{t.get('block_reason') or 'design'}-block'": {"design-block", "mandate-block", "question-block"},
    "'merge-conflict' if conflict else 'task-conclusion'": {"merge-conflict", "task-conclusion"},
    "'test-job-ended' if run.get('ticket_id') else 'job-ended'": {"test-job-ended", "job-ended"},
    "'dispatch-wait' if wait.pending else 'dispatch-resumed'": {"dispatch-wait", "dispatch-resumed"},
    "{'question': 'question', 'discussion': 'review-discussion', 'consult': 'consultation'}[m['kind']]":
        {"question", "review-discussion", "consultation"},
    # the variable `kind` of two rules: a researcher's card (returned, merge-conflict or task-card), and a delivered
    # hypothesis, phase or older tree task (an older tree or phase task is a "tree" or "phase-conclusion")
    "kind": {"returned", "merge-conflict", "task-card", "hypothesis-conclusion", "tree", "phase-conclusion"},
}


def norm(text: str) -> str:
    return text.replace('"', "'")  # ast.unparse picks the quotes


def made_types() -> set[str]:
    """Every item type inbox.py builds: its `type=` literals, and the expressions listed above (one that is neither fails)."""
    tree = ast.parse(Path(inbox.__file__).read_text(encoding="utf-8"))
    known = {norm(k): v for k, v in DYNAMIC.items()}
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "type":
            value = node.value
            if isinstance(value, ast.Constant):
                found.add(value.value)
            else:
                text = norm(ast.unparse(value))
                assert text in known, f"a type built by an expression the test does not know: {text}"
                found |= known[text]
    return found


def test_every_type_the_rules_can_produce_is_in_the_delivery_table():
    missing = sorted(made_types() - set(inbox.DELIVERY))
    assert not missing, f"item types {missing} are not in inbox.DELIVERY: say what each does to a session"
    assert set(inbox.DELIVERY.values()) == {"handoff", "stop", "listed"}
    assert len(made_types()) > 40  # the scan found the rules, not nothing


def test_the_old_names_are_derived_from_the_table_and_the_user_waits_are_unchanged():
    assert inbox.REPORT_TYPES == {"cleanup-worktree", "dispatch-wait", "close-session"}
    assert inbox.STOP_TYPES == {"task-cancelled", "task-taken"}
    assert inbox.WAIT_ON_USER == {"tree-draft"} and inbox.DELIVERY["tree-draft"] == "handoff"
    # the schedule's old suggestions are no item type any more
    for gone in ("tree-recorded", "candidate-ready", "tier-undecided", "tree-unapproved", "tree-revision-pending",
                 "tree-repository"):
        assert gone not in inbox.DELIVERY and gone not in made_types()


def test_a_type_missing_from_the_table_counts_as_a_handoff_so_the_inbox_never_breaks():
    odd = inbox.Item(type="a-type-from-the-future", to=S, subject="T-0001", ask="a", cmd="c", since="2026-12-01T00:00:00Z")
    assert inbox.work([odd]) == [odd] and inbox.has_work([odd]) == [odd]
    listed = inbox.Item(type="dispatch-wait", to=S, subject="T-0001", ask="a", cmd="c", since="2026-12-01T00:00:00Z")
    stop = inbox.Item(type="task-cancelled", to=S, subject="T-0001", ask="a", cmd="c", since="2026-12-01T00:00:00Z")
    assert inbox.work([listed, stop]) == [stop] and inbox.has_work([listed, stop]) == []


# -- a handoff wakes, the schedule does not ------------------------------------------------------------------------------


def stops(store, name, limit=20):
    """(how many times the Stop hook blocks before the turn may end, the lines it showed)."""
    os.environ[ENV_SESSION] = name
    raw = json.dumps({"cwd": str(store.project.root), "stop_hook_active": False})
    reasons = []
    try:
        for _ in range(limit):
            got = hooks.stop("claude", raw)
            if got.get("decision") != "block":
                break
            reasons.append(got["reason"])
    finally:
        os.environ.pop(ENV_SESSION, None)
    return reasons


TWELVE = [{"key": f"h{n}", "title": f"Claim {n} holds"} for n in range(1, 13)]


def test_an_approval_over_twelve_routes_a_review_and_a_card_wake_each_once_and_the_routes_wake_nobody(
        project, rl, fake, monkeypatch):
    flow.designed(project, rl)  # T-0001 with scientist-H1 open, T-0002 designed and held by it
    ok(rl("session", "open", C))
    coordinator = opened(project)[C]
    fake.set(coordinator["herdr_pane"], "working")
    typed = len(fake.prompts)
    _, result = approval(project, rl, monkeypatch, TWELVE)  # twelve routes approved while the coordinator works
    monkeypatch.delenv(ENV_SESSION_INSTANCE)
    ok(rl("review", "request", "T-0002", who=S))  # a reviewer that was not open
    ok(rl("task", "create", "--kind", "prep", "--title", "data", "--requirement", "data", "--done-check", "true", who=S))
    ok(rl("task", "dispatch", "T-0003", who=S))  # a researcher that was not open
    reviewer, researcher = opened(project)[RV], opened(project)["researcher-T-0003"]
    sent = {pane: text for pane, text in fake.prompts}
    assert "RV-0001" in sent[reviewer["herdr_pane"]] and "T-0003" in sent[researcher["herdr_pane"]]
    assert not [1 for pane, _ in fake.prompts[typed:] if pane == coordinator["herdr_pane"]]  # it works: nothing typed
    assert flow.types(project, C) == ["tree-approval"]  # one item for twelve routes
    shown = stops(project, C)
    assert len(shown) == 1 and "tree-approval" in shown[0] and shown[0].count("[smooth-research] tree-approval") == 1
    with project.read() as tx:
        told = sessions.open_record(tx, C)["told"]
    assert [k for k in told if k.startswith("tree-approval")] and not [
        k for k in told if k.split(":")[0] in ("tree-recorded", "tier-undecided", "candidate-ready")]
    # the routes are in the pack's schedule and in the output of receive, nowhere else
    pack = ok(rl("pack", who=C))
    assert pack.count("can start now") >= 12 and "Claim 12 holds" in pack
    received = ok(rl("tree", "receive", result["id"], who=C))
    assert "covers: 12 (12 can start now)" in received and "Claim 12 holds" in received
    assert stops(project, C) == []


def test_only_schedule_information_and_no_handoff_leaves_the_coordinator_alone(project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    ok(rl("session", "open", C))
    coordinator = opened(project)[C]
    _, result = approval(project, rl, monkeypatch, TWELVE)
    monkeypatch.delenv(ENV_SESSION_INSTANCE)
    ok(rl("tree", "receive", result["id"], who=C))
    assert flow.types(project, C) == [] and len(flow.rows(project)) == 13  # twelve can start, one has its task
    assert stops(project, C) == []
    typed, calls = len(fake.prompts), len(fake.calls)
    names = set(opened(project))
    watch.beat(project)
    watch.beat(project)  # across two beats: no typing, no session opened, no reminder
    assert len(fake.prompts) == typed and set(opened(project)) == names and not [
        c for c in fake.calls[calls:] if c[:2] == ("agent", "start")]
    assert not [1 for pane, _ in fake.prompts[typed:] if pane == coordinator["herdr_pane"]]


def test_an_approval_whose_routes_cannot_all_start_is_still_one_handoff_with_each_state_listed(
        project, rl, fake, monkeypatch):
    flow.approved(project, rl)
    ok(rl("session", "open", C))
    ok(rl("tree", "open", "--note", "the next request", who=C))  # another request is already open
    builder = opened(project)["tree-builder"]
    monkeypatch.setenv(ENV_SESSION_INSTANCE, builder["id"])
    from test_llm_opt_020_040 import draft
    draft(project, {"key": "waits", "parent": "H-0001", "title": "Waits for the parent"},
          {"key": "untiered", "tier": "undecided", "title": "No tier yet"},
          {"key": "again", "title": "Free"})
    result = json.loads(ok(rl("--json", "tree", "record", "--approval", "go", who="tree-builder")))
    monkeypatch.delenv(ENV_SESSION_INSTANCE)
    assert flow.types(project, C) == ["tree-approval"]
    out = ok(rl("tree", "receive", result["id"], who=C))
    assert f"routes {result['id']} covers: 3 (1 need a tier, 1 under a parent not supported, 1 can start now)" in out
    assert "Waits for the parent" in out and "parent H-0001 is untested" in out and "tier undecided" in out
    again = ok(rl("tree", "receive", result["id"], who=C))  # a repeat takes nothing over a second time
    assert "recorded already" in again
    with project.read() as tx:
        assert len(tx.events("tree.received", result["id"])) == 1


def test_a_researchers_own_queue_does_not_make_its_card_new_and_the_end_is_news(project, rl, fake):
    flow.dispatched(project, rl)
    researcher = opened(project)[R]
    assert "task-card" in "".join(text for pane, text in fake.prompts if pane == researcher["herdr_pane"])  # told at dispatch
    assert stops(project, R) == []
    att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "q1", "--trial", "--arm",
                           "single", "--seed", "0", who=R)))["attempt"]
    ok(rl("run", "record", "--attempt", att, "--state", "queued", who=R))
    [card] = [i for i in flow.items(project, R) if i.type == "task-card"]
    assert "observe the queued attempts" in card.ask and "queued" not in card.key()  # told in the card, not the key
    assert stops(project, R) == []  # its own queue is no news
    ok(rl("run", "record", "--attempt", att, "--state", "running", who=R))
    assert stops(project, R) == []
    prompts = len(fake.prompts)
    ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success"))  # the executor says it ended
    assert [i.type for i in flow.items(project, R) if i.subject == att] == ["job-ended"]
    assert any(researcher["herdr_pane"] == pane and "job-ended" in text for pane, text in fake.prompts[prompts:]) \
        or "job-ended" in stops(project, R)[0]


def test_the_users_prompt_carries_only_the_handoffs(project, rl, fake, monkeypatch):
    ok(rl("session", "open", C))
    fake.set(opened(project)[C]["herdr_pane"], "working")  # nothing is typed to it: what is new waits for its hooks
    flow.concluded(project, rl)  # T-0002's worktree is left to clean up (an item that is only listed), and T-0001 waits
    ok(rl("session", "close", S, "--force"))  # the acceptor's session is not open: the report goes to the coordinator
    monkeypatch.setenv(ENV_SESSION, C)
    monkeypatch.setenv(ENV_SESSION_INSTANCE, opened(project)[C]["id"])
    kinds = {i.type for i in flow.items(project, C, reports=True)}
    assert {"hypothesis-conclusion", "cleanup-worktree"} <= kinds
    out = hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root), "prompt": "how is it going?"}))
    text = json.dumps(out)
    assert "hypothesis-conclusion" in text and "cleanup-worktree" not in text


def test_the_reminder_says_the_turn_may_end_and_the_items_stay_in_the_inbox():
    from smooth_research import watch as watch_module
    source = Path(watch_module.__file__).read_text(encoding="utf-8")
    assert "or say in rl inbox why not" not in source
    assert "end your turn if you decide not to now: they stay in rl inbox" in source
