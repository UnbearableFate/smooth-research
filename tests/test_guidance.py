"""The guidance never makes an agent's progress depend on a component (design 2026-12-01, G5, the plugin's principle 3): it
says an agent may end its turn when nothing waits on it, that work handed to it is announced and `rl inbox` lists it
at any time, and that it may go on with independent work; nowhere is ending the turn the instruction. (An agent that
waits for the user, the tree builder, is told to end its turn: the user is the one who answers.)"""

import json
import re
from pathlib import Path

import flow
import pytest
from flow import ok

from smooth_research import cards, hooks, inbox, pack, sessions
from smooth_research.roles import parse

REPO = Path(__file__).resolve().parents[1]
IMPERATIVE = re.compile(r"(?<!may )(?<!You )\bend\s+your\s+turn\b", re.IGNORECASE)


def commanded(text: str) -> list[str]:
    return [text[max(0, m.start() - 50):m.end() + 30] for m in IMPERATIVE.finditer(" ".join(text.split()))]


def test_every_card_and_skill_and_host_note_makes_ending_the_turn_an_option():
    texts = {name: value for name, value in vars(cards).items() if isinstance(value, str) and not name.startswith("_")}
    for path in [*(REPO / "plugin").rglob("*.md"), *(REPO / "hosts").rglob("*.md")]:
        texts[str(path.relative_to(REPO))] = path.read_text()
    assert commanded(texts["COMMON"]) == []
    for name, text in texts.items():
        assert commanded(text) == [], (name, commanded(text))
    assert "you may end your turn" in texts["COMMON"] and "`rl inbox` lists what waits on you at any time" in texts["COMMON"]
    assert "you may end your turn" in texts["plugin/skills/smooth-research/SKILL.md"].replace("\n", " ")


def test_the_context_a_session_starts_with_and_the_notice_that_stops_it_are_options(project, rl, monkeypatch):
    flow.dispatched(project, rl)
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", "researcher-T-0002")
    start = hooks.session_start("claude", json.dumps({"cwd": str(project.project.root)}))["hookSpecificOutput"][
        "additionalContext"]
    assert commanded(start) == [] and "you may end your turn" in start and "rl inbox" in start
    with project.write() as tx:
        tx.create("Session", {"id": "S-0009", "name": "researcher-T-0002", "role": "researcher", "subject": "T-0002",
                              "host": "claude", "status": "open", "told": {}})
    stop = hooks.stop("claude", json.dumps({"cwd": str(project.project.root)}))
    assert stop["decision"] == "block" and commanded(stop["reason"]) == [] and "you may end your turn" in stop["reason"]
    items = flow.items(project, "researcher-T-0002")
    notice = sessions.notice_text(items)
    assert commanded(notice) == [] and "you may end your turn" in notice


def test_a_pack_with_nothing_waiting_and_a_pack_with_a_dependency_make_it_an_option(project, rl):
    flow.dispatched(project, rl)
    empty = pack.build(project, parse("reviewer-RV-0001"))["summary"]  # its round passed: nothing waits on it
    assert "nothing waits on you: you may end your turn" in empty and commanded(empty) == []
    s = "scientist-H1"
    ok(rl("task", "create", "--kind", "prep", "--title", "later", "--requirement", "r", "--done-check", "true",
          "--depends-on", "T-0002", who=s))
    ok(rl("task", "claim", "T-0003", who=s))
    waiting = pack.build(project, parse("researcher-T-0003"))["summary"]  # its card says it waits on T-0002
    assert "waits on T-0002" in waiting and "you may end your turn" in waiting
    text = waiting + pack.build(project, parse(s))["summary"] + pack.build(project, parse("researcher-T-0002"))["summary"]
    assert commanded(text) == []


def test_the_items_that_tell_a_session_to_stop_say_it_may_end_its_turn():
    for text in ("task-cancelled", "task-taken"):
        item = inbox.Item(type=text, to="researcher-T-0002", subject="T-0002", ask="stop working on T-0002: it was "
                          "cancelled; you may end your turn", cmd="rl show T-0002", since="2026-12-01T00:00:00+00:00")
        assert commanded(inbox.render([item], "researcher-T-0002")) == []


def test_the_rule_items_that_tell_a_session_to_stop_are_worded_that_way(project, rl):
    flow.dispatched(project, rl)
    ok(rl("task", "cancel", "T-0002", "--reason", "not needed", who="scientist-H1"))
    asked = [i.ask for who in ("researcher-T-0002", "scientist-H1") for i in flow.items(project, who)
             if i.type in ("task-cancelled", "task-taken")]
    assert all(commanded(a) == [] for a in asked)
