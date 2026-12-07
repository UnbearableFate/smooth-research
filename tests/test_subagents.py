"""A scientist chooses who does a task (the user, 2026-12-07): a researcher, or for work of minutes a subagent of its
own. A subagent runs on the first models.researcher entry of its session's host, which the pack head names; its rl
commands are its scientist's, and the prep task it builds is delivered and accepted by that scientist."""

from conftest import git
from test_replay import S, all_flags, fake, prep, released, task  # noqa: F401  (fake is a fixture)
from test_watch import opened

from smooth_research import gitops, pack
from smooth_research.project import find_project
from smooth_research.store import Store

import flow

ok = flow.ok


def head(rl, who: str) -> str:
    text = ok(rl("pack", who=who))
    return text.split("\n\n", 1)[0]


def test_the_pack_head_names_the_researcher_model_of_the_session_s_own_host(project, rl, fake):
    released(project, rl)  # scientist-H1 opens on the first scientist entry, a claude one
    with project.read() as tx:
        assert tx.all("Session", name=S)[-1]["host"] == "claude"
    assert "\nSubagent model: claude:claude-sonnet-5-5@xhigh.\n" in head(rl, S)


def test_a_codex_scientist_is_given_the_codex_researcher_model(project, rl, fake):
    (project.project.root / "smooth-research.yaml").write_text("models:\n  scientist: [codex:gpt-6.2-astra@high]\n")
    released(project, rl)
    with project.read() as tx:
        assert tx.all("Session", name=S)[-1]["host"] == "codex"
    assert "\nSubagent model: codex:gpt-6.2-sol@xhigh.\n" in head(rl, S)


def test_no_line_before_a_session_names_its_host_and_a_smaller_model_when_its_host_has_no_entry(project, rl, fake):
    with project.read() as tx:  # no session record yet: its pack is read by the session, which has one by then
        assert pack.subagent_line(project, tx, "researcher-T-0009") is None
    assert "Subagent model" not in head(rl, "coordinator")  # no coordinator session has opened here
    (project.project.root / "smooth-research.yaml").write_text(
        "models:\n  scientist: [codex:gpt-6.2-astra@high]\n  researcher: [claude:claude-sonnet-5-5@xhigh, manual:x]\n")
    released(project, rl)
    store = Store(find_project(), "test")  # the configuration as it is now
    with store.read() as tx:
        assert pack.subagent_line(store, tx, S) == ("Subagent model: models.researcher has no codex entry; use one "
                                                    "smaller than yours.")


def test_a_prep_task_built_by_the_scientist_s_subagent_is_delivered_and_accepted_by_the_scientist(project, rl, fake):
    released(project, rl)
    prep(rl, "env")  # T-0002: its scientist holds it, with its worktree
    wt = gitops.checkout_in(project.project, "T-0002")
    (wt / "env.txt").write_text("env")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "env")
    ok(rl("task", "test", "T-0002", who=S))  # the subagent's commands run as its scientist's session
    ok(rl("task", "deliver", "T-0002", "--conclusion", "env made", "--limitations", "none", who=S))
    ok(rl("task", "accept", "T-0002", who=S))
    assert task(project, "T-0002")["state"] == "accepted"
    assert "researcher-T-0002" not in opened(project)  # nobody else was opened for it
    assert all_flags(project) == []  # and nothing says the scientist should not have done it
