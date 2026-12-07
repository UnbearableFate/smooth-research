"""`rl guide` (design 2026-12-07, 6): what to do in one rare situation, looked up by the one in it. The texts are in the
package; a topic prints for the calling session's host; a topic that does not exist prints the list; nothing is written."""

import json

from flow import ok

from smooth_research import cards, guides

C, S, R = "coordinator", "scientist-H1", "researcher-T-0001"


def events(project) -> int:
    with project.read() as tx:
        return len(tx.all("Event"))


def test_every_guide_has_roles_a_situation_and_a_text_and_the_topics_are_unique():
    topics = [g.topic for g in guides.GUIDES]
    assert len(topics) == len(set(topics)) and {"tree-edits", "extend-route", "plugin-problem"} <= set(topics)
    for g in guides.GUIDES:
        assert g.roles and set(g.roles) <= set(cards.CARDS), g.topic
        assert g.when and g.text.strip() and not g.when.endswith("."), g.topic
        assert set(g.host) <= {"claude", "codex"}, g.topic
    assert guides.BY_TOPIC["plugin-problem"].roles == tuple(cards.CARDS)  # every role may meet a plugin problem


def test_rl_guide_lists_the_callers_guides_and_prints_one_without_writing_anything(project, rl):
    before = events(project)
    listed = ok(rl("guide", who=S))
    assert "- tree-edits: the user changes the tree in your pane" in listed and "- extend-route:" in listed
    assert "- budget:" not in listed  # the coordinator's
    text = ok(rl("guide", "extend-route", who=S))
    assert text.startswith("# guide: extend-route (for scientist)") and "rl hypothesis evidence H-x" in text
    assert "rl decide --kind route --draft" in text and "rl review request D-x" in text
    assert events(project) == before  # reading a guide records nothing


def test_the_list_without_a_session_has_every_guide_and_role_names_another_roles(project, rl):
    everything = ok(rl("guide"))
    assert all(f"- {g.topic}: " in everything for g in guides.GUIDES)
    only = ok(rl("guide", "--role", "researcher", who=C))
    assert "- remote-runs:" in only and "- budget:" not in only and "- tree-edits:" not in only


def test_a_topic_that_does_not_exist_prints_the_list_and_is_no_error(project, rl):
    code, out, err = rl("guide", "no-such-guide", who=S)
    assert code == 0 and "No guide 'no-such-guide'" in out and "- tree-edits:" in out and not err


def test_the_lines_of_the_host_are_the_callers_hosts_and_both_when_it_has_none(project, rl):
    marked = "Claude Code: the Agent tool"
    other = "Codex: start a new subagent"
    with project.write() as tx:  # a scientist session opened on each host
        for name, host in (("scientist-H1", "claude"), ("scientist-H2", "codex")):
            tx.create("Session", {"id": tx.next_id("Session"), "name": name, "role": "scientist", "subject": name[-2:],
                                  "host": host, "status": "open"})
    claude = ok(rl("guide", "subagents", who="scientist-H1"))
    codex = ok(rl("guide", "subagents", who="scientist-H2"))
    assert marked in claude and other not in claude
    assert other in codex and marked not in codex
    nobody = ok(rl("guide", "subagents"))  # no session: both, each named
    assert "claude: Claude Code: the Agent tool" in nobody and "codex: Codex: start a new subagent" in nobody


def test_rl_guide_runs_read_only_and_says_what_it_is_in_json(project, rl):
    code, out, err = rl("--read-only", "guide", "tree-edits", who=S)
    assert code == 0 and "the user changes the tree in your pane" in out
    code, out, err = rl("--json", "guide", "budget", who=C)
    data = json.loads(out)
    assert data["topic"] == "budget" and data["role"] == "coordinator" and "envelope" in data["summary"]


def test_the_plugin_problem_pointer_is_the_one_guide_that_every_pack_head_and_error_names(project):
    from smooth_research.cli import unexpected_hint
    assert "rl guide plugin-problem" in cards.bug_reports_line(project.project.root)
    assert "rl guide plugin-problem" in unexpected_hint(project.project.root)
