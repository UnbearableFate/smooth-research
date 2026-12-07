"""Every role records plugin problems in the project's docs/bug-reports/ (design 2026-11-30 bugfix 010-012, 6)."""

import json
from pathlib import Path

import pytest

from smooth_research import cli, hooks, pack, sessions
from smooth_research.cards import CARDS, card
from smooth_research.project import find_project
from smooth_research.roles import parse
from smooth_research.store import Store

from conftest import git


def test_every_role_card_carries_the_rule_without_naming_the_directory_and_the_details_are_in_the_skill():
    for role in CARDS:
        text = " ".join(card(role).split())
        assert "A plugin problem" in text and "in the directory the pack head names" in text, role
        assert "set -C" in text and "references/team.md" in text and "bug-report" not in text, role
    team = (Path(__file__).resolve().parents[1] / "plugin/skills/smooth-research/references/team.md").read_text()
    team = " ".join(team.split())
    for detail in ("the directory the pack head names", "mkdir -p", "NNN-<short-english-slug>.md", "set -C; cat > file",
                   "Do not change the plugin", "who you are and when", "the symptom", "the plugin build"):
        assert detail in team, detail


def test_the_pack_names_the_main_checkouts_directory_from_a_task_worktree(project, monkeypatch, tmp_path):
    root = project.project.root
    head = pack.build(project, parse("coordinator"))["pack"].split("\n\n", 1)[0]
    assert f"Plugin problems: {root}/docs/bug-reports/" in head and "plugin build" in head
    wt = tmp_path / "wt"
    git(root, "worktree", "add", "-q", "-b", "sr/T-x", str(wt))
    monkeypatch.chdir(wt)
    there = Store(find_project(), "coordinator")
    assert there.project.checkout == wt.resolve()
    assert f"{root}/docs/bug-reports/" in pack.build(there, parse("coordinator"))["pack"]


def test_an_unexpected_error_after_a_write_keeps_the_traceback_and_the_hint(project, rl, monkeypatch):
    def boom(args):
        args.store = Store(find_project(), "coordinator")
        with args.store.write() as tx:
            tx.event("test.wrote", None, "written before the failure")
        raise ValueError("not a refusal")
    real = cli.build_parser

    def parser():
        p = real()
        p._subparsers._group_actions[0].choices["status"].set_defaults(fn=boom)
        return p
    monkeypatch.setattr(cli, "build_parser", parser)
    code, out, err = rl("status")
    assert code == 1
    assert "ValueError: not a refusal" in err and "Traceback" in err
    assert f"{project.project.root}/docs/bug-reports/" in err and "check them" in err
    with project.read() as tx:
        assert [e for e in tx.all("Event", type="test.wrote")]


def test_argument_errors_keep_their_exit_code(rl):
    with pytest.raises(SystemExit) as raised:
        cli.main(["no-such-command"])
    assert raised.value.code == 2


def test_a_hooks_own_failure_answers_with_the_hint_and_blocks_nothing(project, monkeypatch, capsys):
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", "scientist-H1")

    def broken(*a, **k):
        raise KeyError("told")
    monkeypatch.setattr(sessions, "open_record", broken)
    raw = json.dumps({"cwd": str(project.project.root), "stop_hook_active": False})
    got = hooks.stop("claude", raw)
    assert "decision" not in got
    assert f"{project.project.root}/docs/bug-reports/" in got["systemMessage"]
    assert "KeyError" in capsys.readouterr().err


def test_a_hook_outside_a_project_gives_the_hint_without_a_path(tmp_path, monkeypatch):
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", "coordinator")

    def broken(*a, **k):
        raise OSError("unreadable")
    monkeypatch.setattr(hooks, "find_project", broken)
    got = hooks.user_prompt("claude", json.dumps({"cwd": str(tmp_path), "prompt": "hi"}))
    assert "decision" not in got and "the directory your pack head names" in got["systemMessage"]
    assert "docs/bug-report" not in got["systemMessage"]


def test_a_refusal_in_a_hook_stays_quiet(tmp_path, monkeypatch):
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", "scientist-H1")
    assert hooks.stop("claude", json.dumps({"cwd": str(tmp_path)})) == {}


def test_a_project_that_kept_them_in_docs_bug_report_goes_on_there(project):
    root = project.project.root
    (root / "docs" / "bug-report").mkdir(parents=True)
    text = pack.build(project, parse("coordinator"))["pack"]
    assert f"Plugin problems: {root}/docs/bug-report/ " in text and "docs/bug-reports" not in text


def test_a_failing_session_start_hook_answers_with_json_and_exit_zero(project, rl, monkeypatch):
    def broken(*a, **k):
        raise OSError("disk gone")
    monkeypatch.setattr(hooks, "session_start", broken)
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps({"cwd": str(project.project.root)})))
    code, out, err = rl("hook", "session-start", "--host", "claude")
    assert code == 0 and "decision" not in out
    assert "the directory your pack head names" in json.loads(out)["systemMessage"] and "OSError" in err


def test_an_unreadable_docs_directory_fails_neither_the_pack_nor_the_hint(project, monkeypatch):
    from pathlib import Path
    real = Path.is_dir

    def denied(self):
        if self.name == "bug-report":
            raise PermissionError("no search permission")
        return real(self)
    monkeypatch.setattr(Path, "is_dir", denied)
    root = project.project.root
    assert f"{root}/docs/bug-reports/" in pack.build(project, parse("coordinator"))["pack"]
    assert f"{root}/docs/bug-reports/" in cli.unexpected_hint(root)


def test_a_failing_host_session_note_is_said_after_the_greeting(project, monkeypatch, capsys):
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", "scientist-H1")

    def broken(*a, **k):
        raise KeyError("session")
    monkeypatch.setattr(sessions, "open_record", broken)
    got = hooks.session_start("codex", json.dumps({"cwd": str(project.project.root), "session_id": "abc"}))
    text = got["hookSpecificOutput"]["additionalContext"]
    assert text.startswith("Smooth Research project at") and "Noting this conversation's id failed" in text
    assert "KeyError" in capsys.readouterr().err
