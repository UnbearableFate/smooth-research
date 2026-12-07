"""The role cards are short (design 2026-12-07, 4.1): each stays within its length, says what the role owns and what to
do with each kind of handoff, and what it no longer carries is where it is needed at that moment: in a command's output
or help, an item's text, or the skill's references."""

import flow
from flow import ok

from smooth_research import cards

C, S = "coordinator", "scientist-H1"


def test_every_card_is_within_its_length_and_the_common_part_within_its_own():
    assert len(cards.COMMON.strip()) <= cards.COMMON_LIMIT == 1300
    assert cards.LIMITS == {"coordinator": 4500, "scientist": 5500, "researcher": 4500, "reviewer": 3800,
                            "tree": 3000, "advisor": 2000}
    assert set(cards.LIMITS) == set(cards.CARDS)
    for role, limit in cards.LIMITS.items():
        assert len(cards.card(role)) <= limit, f"{role}: {len(cards.card(role))} of {limit}"


def test_the_project_level_phase_is_not_on_any_card_and_the_phase_commands_stay():
    from smooth_research.cli import build_parser
    for role in cards.CARDS:
        text = cards.card(role)
        assert "rl phase" not in text and "phase-ended" not in text and "--highlights" not in text, role
    assert build_parser().parse_args(["phase", "create", "--title", "x"]).command == "phase"


def test_the_card_of_each_role_names_what_it_owns_and_what_goes_to_others():
    text = {role: " ".join(cards.card(role).split()) for role in cards.CARDS}
    assert "you schedule routes" in text["coordinator"] and "stages (kind stage) are their scientist's" in text["coordinator"]
    assert "You own the test of one route" in text["scientist"] and "You never judge your own work" in text["scientist"]
    assert "the design" in text["researcher"] and "is not yours" in text["researcher"]
    assert "You never edit code" in text["reviewer"] and "make no tasks" in text["tree"].replace("You make no", "make no")
    for role in ("coordinator", "scientist", "researcher", "reviewer", "tree", "advisor"):
        assert "rl inbox --item N" in text[role]  # the exact command of each handoff comes from the item


def test_the_coordinator_card_has_a_line_for_each_kind_of_handoff_and_the_budget_rule():
    text = " ".join(cards.COORDINATOR.split())
    for handoff in ("build-tree:", "tree-approval:", "hypothesis-conclusion:", "decision-request:",
                    "session-needs-decision:"):
        assert handoff in text, handoff
    assert "within the total in docs/constraints.md it is yours" in text and "past the total, or with no total" in text


# -- what the cards no longer carry has another source at the moment it is needed -----------------------------------------


def parser_help(*words) -> str:
    import argparse

    from smooth_research.cli import build_parser
    parser = build_parser()
    for word in words:
        parser = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices[word]
    return " ".join(parser.format_help().split())


def test_the_help_texts_carry_what_the_cards_point_to():
    dispatch = parser_help("task", "dispatch")
    assert "raw artifacts" in dispatch and "--depends-on" in dispatch and "rl session open researcher-T-x" in dispatch
    assert "30 minutes" in parser_help("task", "test")
    assert "--log" in parser_help("task", "test") and "reviewer's pack reads the end of" in parser_help("task", "test")
    assert "pieces that use each other's output are one task" in parser_help("task", "create")
    assert "waits on a request or another task" in parser_help("task", "block")
    assert "the whole configuration" in parser_help("run", "register") and "--deviation" in parser_help("run", "register")
    assert "hpc_job" in parser_help("run", "record") and "--exec-id" in parser_help("run", "record")
    assert "Result manifest" in parser_help("run", "import-result") and "not evidence" in parser_help("run", "import-result")
    assert '{"ref": "RV-x#Fn"' in parser_help("review", "answer")


def test_without_herdr_a_command_that_cannot_notify_says_how_to_start_the_session_by_hand(project, rl, monkeypatch):
    from smooth_research import herdr
    monkeypatch.setattr(herdr, "problem", lambda: "herdr is not here")
    out = ok(rl("tree", "open", who=C))
    assert "could not notify tree-builder: herdr is not here" in out
    assert "rl session open tree-builder --print" in out  # the card no longer says it: the output does


def test_the_skill_holds_the_plugin_problem_details_and_the_manifest_formats():
    from pathlib import Path
    refs = Path(__file__).resolve().parents[1] / "plugin" / "skills" / "smooth-research" / "references"
    team, workflow = (refs / "team.md").read_text(), (refs / "workflow.md").read_text()
    assert "## Plugin problems" in team and "set -C; cat > file" in team
    assert "## The experiment manifest" in workflow and "## Result manifest" in workflow
    assert "### Raw artifact handoff" in workflow


def test_the_acceptance_says_how_to_clean_up_the_worktree_since_no_card_does(project, rl):
    flow.concluded(project, rl)  # T-0002 is accepted: its worktree is left for its acceptor to look at
    from smooth_research import tasks
    hint = " ".join(tasks.worktree_hint(project, "T-0002"))
    assert "git worktree remove" in hint and "no --force" in hint and "The acceptor decides whether to remove it" in hint


# At a61000f (the cards before this change), the same flow: 5 packs, 13 handoffs, 4 commands whose options a card does not
# spell out (design 2026-12-07, 4.3: "the count must not grow"; the project-level phase is left off the cards on purpose).
BEFORE = {"pack": 5, "inbox_item": 13, "help": 4}


def test_the_commands_each_role_runs_to_get_its_work_do_not_grow(project, rl):
    from measure_commands import drive, tally
    calls, seen = drive(project, rl)
    counted = tally(calls, seen, cards)
    for kind, before in BEFORE.items():
        assert counted["total"][kind] <= before, (kind, counted)
    assert counted["total"]["commands"] >= 20  # the flow was driven


def test_rl_status_says_what_to_do_about_a_low_disk_since_no_card_does(project, rl):
    import json

    from smooth_research import observe
    from smooth_research.util import now_utc
    (project.project.state_dir / observe.HEALTH).write_text(json.dumps({
        "at": now_utc(), "disks": [{"path": "/", "free_gb": 3, "percent": 1, "band": 3}], "bands": {}, "load": 0.5,
        "cores": 4}))
    line = observe.health_line(project)
    assert "low: / 3 GB (1%)" in line and "free space before jobs fail, by asking whoever owns the files" in line
    assert "free space before jobs fail" in ok(rl("status"))
