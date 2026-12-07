"""The tree builder (design 2026-11-29): a session of its own, tree-builder, that the coordinator opens in its own
herdr tab (rl tree open). It drafts the tree from the documents and the user's request (rl start --prompt), goes
through the draft with the user in its pane and records it once they approve; the coordinator is told and
schedules. herdr is the FakeHerdr of test_watch.py; no real agent runs."""

import json

import pytest
from flow import items, ok, types
from test_tree import write_draft
from test_watch import FakeHerdr, opened

from smooth_research import adapters, herdr, hooks, launch, sessions, tree, usage, watch
from smooth_research.adapters import Entry
from smooth_research.roles import parse
from smooth_research.util import RLError

C, B = "coordinator", "tree-builder"


@pytest.fixture
def fake(monkeypatch):
    h = FakeHerdr()
    monkeypatch.setattr(herdr, "call", h.call)
    monkeypatch.setattr(herdr, "problem", lambda: None)
    monkeypatch.setattr(herdr, "read", lambda target: "")
    monkeypatch.setattr(adapters, "available", lambda entry: None)
    monkeypatch.setattr(usage, "low_hosts", lambda store: {})
    monkeypatch.setattr(watch, "start", lambda store: "the observer runs")
    return h


def request(store) -> dict | None:
    with store.read() as tx:
        return tree.current_request(tx)


def test_the_tree_builder_is_a_session_of_role_tree():
    actor = parse(B)
    assert (actor.name, actor.role, actor.subject) == (B, "tree", None)
    with pytest.raises(RLError):
        parse("tree-H1")


def test_start_prompt_keeps_the_request_until_the_coordinator_opens_the_tree_builder(project, rl):
    out = ok(rl("start", "--prompt", "Focus on small samples; the tails idea is out."))
    assert "tree request 1" in out and "rl tree open" in out
    r = request(project)
    assert r["state"] == "asked" and r["words"][0]["by"] == "user"
    assert r["words"][0]["text"] == "Focus on small samples; the tails idea is out."
    [item] = items(project, C)
    assert item.type == "build-tree" and "rl tree open" in item.cmd and "Focus on small samples" in item.note
    assert types(project, B) == []  # nothing for the tree builder before the coordinator opens it
    code, _, err = rl("start", "--prompt", "  ")
    assert code == 1 and "--prompt takes" in err


def test_rl_start_opens_the_coordinator_and_the_coordinator_opens_the_tree_builder(project, rl, fake):
    ok(rl("start", "--prompt", "Focus on small samples."))
    assert set(opened(project)) == {C}  # rl start opens the coordinator only
    out = ok(rl("tree", "open", "--note", "also report the variance", who=C))
    assert "tree request 1 opened" in out and "talk to the tree builder" in out
    s = opened(project)[B]
    assert s["role"] == "tree" and s["cwd"] == str(project.project.root)
    assert s["entry"] == "claude:claude-opus-5-5@high"  # models.tree
    pane, first = fake.prompts[-1]
    assert pane == s["herdr_pane"] and "You are tree-builder" in first and "tree-build" in first
    assert fake.focused == s["herdr_tab"]  # its tab in front: the user talks to it next
    assert types(project, C) == [] and types(project, B) == ["tree-build"]
    r = request(project)
    assert r["state"] == "open" and [w["by"] for w in r["words"]] == ["user", C]
    prompt = ok(rl("tree", "prompt", who=B))
    assert "## The user's request" in prompt and "Focus on small samples." in prompt
    assert "also report the variance" in prompt
    pack = ok(rl("pack", who=B))
    for text in ("Role: tree builder", "tree request 1: open", "Focus on small samples.", "not written yet",
                 "the tree builder about the tree draft"):
        assert text in pack, text


def test_the_draft_goes_through_the_user_and_new_words_are_news_to_the_tree_builder(project, rl, fake):
    ok(rl("tree", "open", who=C))
    write_draft(project)
    [item] = items(project, B)
    assert item.type == "tree-draft" and "rl tree record --approval" in item.cmd
    ok(rl("start", "--prompt", "drop the tails hypothesis"))  # the user's words go to the open request
    [again] = items(project, B)
    assert again.key() != item.key() and "drop the tails hypothesis" in again.note
    assert request(project)["state"] == "open"
    assert "A draft already exists" in ok(rl("tree", "prompt", who=B))


def test_the_tree_builder_records_the_tree_and_the_coordinator_is_told(project, rl, fake, monkeypatch):
    ok(rl("tree", "open", who=C))
    write_draft(project)
    ok(rl("session", "open", C))
    builder = opened(project)[B]
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION_INSTANCE", builder["id"])
    out = ok(rl("tree", "record", "--approval", "yes, go ahead", who=B))
    assert "notice: coordinator: told tree-approval D-0001" in out
    assert "yes, go ahead" in fake.prompts[-1][1] and "RQ-0001" in fake.prompts[-1][1]
    assert "next: tell the user that the tree is recorded" in out and "flag:" not in out
    r = request(project)
    assert r["state"] == "recorded" and r["recorded"] == "D-0001"
    assert types(project, C) == ["tree-approval"] and not types(project, B)  # the routes come with receive, not as items
    assert "rl tree receive D-0001" in ok(rl("session", "list"))
    out = ok(rl("tree", "receive", "D-0001", who=C))
    assert "tree-builder: closed" in out and "routes D-0001 covers: " in out and "can start now" in out
    ok(rl("tree", "receive", "D-0001", who=C))
    assert fake.calls.count(("tab", "close", builder["herdr_tab"])) == 1
    assert B not in opened(project)
    with project.read() as tx:
        assert sessions.finished(tx, B)
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--envelope",
          "about 0.1 cpu·h", "--reason", "the main claim", who=C))
    assert types(project, C) == []


def test_without_a_request_the_coordinator_opens_the_tree_builder_and_an_older_draft_is_kept(project, rl):
    [item] = items(project, C)
    assert item.type == "build-tree" and "docs/plan.md" in item.note
    write_draft(project)  # a draft an older coordinator's subagent wrote
    [item] = items(project, C)
    assert item.type == "build-tree" and "a draft is waiting" in item.note
    out = ok(rl("tree", "open", who=C))  # outside herdr: recorded all the same
    assert "could not notify tree-builder" in out
    assert types(project, B) == ["tree-draft"] and types(project, C) == []


def test_tree_open_adds_documents_and_refuses_one_that_does_not_exist(project, rl):
    (project.project.root / "notes.md").write_text("# More\n", encoding="utf-8")
    ok(rl("tree", "open", "--from", "notes.md", who=C))
    assert request(project)["documents"] == ["notes.md"]
    assert "- notes.md (read it whole)" in ok(rl("tree", "prompt", who=B))
    code, _, err = rl("tree", "open", "--from", "gone.md", who=C)
    assert code == 1 and "document not found: gone.md" in err
    assert request(project)["documents"] == ["notes.md"]


def test_a_new_request_after_a_recorded_tree_hangs_on_the_recorded_one(project, rl):
    ok(rl("tree", "open", who=C))
    write_draft(project)
    ok(rl("tree", "record", "--approval", "yes", who=B))
    ok(rl("start", "--prompt", "a second direction"))
    r = request(project)
    assert r["n"] == 2 and r["state"] == "asked"
    assert "build-tree" in types(project, C)


def test_the_user_talking_to_the_tree_builder_holds_notices_back(project, rl, fake, monkeypatch):
    ok(rl("tree", "open", who=C))
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", B)
    hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root), "prompt": "why one hypothesis?"}))
    n = len(fake.prompts)
    out = ok(rl("tree", "open", "--note", "and the variance", who=C))
    assert "the user is talking to the tree builder" in out and len(fake.prompts) == n
    added = hooks.user_prompt("claude", json.dumps({"cwd": str(project.project.root), "prompt": "go on"}))
    assert "tree-build" in added["hookSpecificOutput"]["additionalContext"]


def test_a_codex_tree_builder_gets_web_search(project):
    args = launch.launch_args(project, Entry.parse("codex:gpt-6.2-astra@xhigh"), "tree", B, None)
    assert "--search" in args
