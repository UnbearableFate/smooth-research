"""The next step after each key command and in the pack's "Next" block (design 2026-12-08, 2): worked out from the records by
one function, printed by the command before it and by the pack, so a session follows `next:` lines and does not look for
the command in its card or in --help."""

import json
import subprocess

import flow
from conftest import git
from flow import ok

from smooth_research import gitops, progress

C, S, R = "coordinator", "scientist-H1", "researcher-T-0002"


def nexts(out: str) -> str:
    """The `next:` lines of a command's text output, as one string."""
    return "\n".join(line for line in out.splitlines() if line.startswith("next: "))


def pack_next(rl, who: str) -> str:
    """The "Next" block of a session's pack ('' when it has none)."""
    text = ok(rl("pack", who=who))
    if "\n## Next\n" not in text:
        return ""
    return text.split("\n## Next\n", 1)[1].split("\n## ", 1)[0].strip()


def test_the_coordinator_is_told_to_release_the_task_it_queued(project, rl):
    flow.tree(project, rl)
    ok(rl("tree", "receive", "D-0001", who=C))
    out = ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--envelope",
                "about 1 cpu·h", "--reason", "the only one", who=C))
    assert "rl task release T-0001" in nexts(out)


def test_a_scientist_is_taken_from_the_release_to_the_dispatch_by_next_lines(project, rl):
    flow.approved(project, rl)
    # the route has no experiment yet: the pack says where it stands
    assert "rl experiment add" in pack_next(rl, S) and "--hypotheses H-0001" in pack_next(rl, S)
    ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "simulate", who=S))
    out = ok(rl("experiment", "add", "--title", "Sim", "--question", "is mean3 better?", "--hypotheses", "H-0001",
                "--motivated-by", "D-0002", who=S))
    assert "rl task create --kind execute" in nexts(out) and "--experiment E-0001" in nexts(out)
    out = ok(rl("task", "create", "--kind", "execute", "--title", "Run sim", "--experiment", "E-0001", "--estimate",
                "0.01 cpu·h", who=S))
    assert "rl experiment set E-0001 --manifest" in nexts(out) and "--semantic-tests" in nexts(out)
    wt = flow.worktree(project, "T-0002")
    (wt / "src" / "avg").mkdir(parents=True, exist_ok=True)
    for name, text in (("sim.py", flow.SIM), ("test_sim.py", flow.TEST), ("arms.yaml", flow.ARMS)):
        (wt / "src" / "avg" / name).write_text(text)
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "design")
    out = ok(rl("experiment", "set", "E-0001", "--manifest", "src/avg/arms.yaml", "--protected",
                "src/avg/sim.py::error", "--semantic-tests", "cd src/avg && python3 test_sim.py", who=S))
    assert "rl task test T-0002" in nexts(out) and "merge the mainline" not in nexts(out)  # a design merges nothing
    out = ok(rl("task", "test", "T-0002", who=S))
    assert "rl review request T-0002" in nexts(out)
    assert "rl review request T-0002" in pack_next(rl, S)  # the same step, after a restart
    ok(rl("review", "request", "T-0002", who=S))
    out = ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12],
                who="reviewer-RV-0001"))
    assert "your answer is recorded" in nexts(out) and "you may end your turn" in nexts(out)
    assert "rl task dispatch T-0002 --note" in pack_next(rl, S)
    out = ok(rl("task", "dispatch", "T-0002", "--note", "both arms", who=S))
    assert "is with researcher-T-0002" in nexts(out) and "you may end your turn" in nexts(out)


def test_a_researcher_is_taken_from_the_first_run_to_the_delivery_by_next_lines(project, rl):
    flow.dispatched(project, rl)
    assert "rl run register --task T-0002 --request-id <unique> --arm single --seed 0" in pack_next(rl, R)
    wt = flow.worktree(project, "T-0002")
    results = []
    for arm in ("single", "mean3"):
        code, out, err = rl("--json", "run", "register", "--task", "T-0002", "--request-id", f"r-{arm}", "--arm", arm,
                            "--seed", 0, "--config", json.dumps({"k": 3 if arm == "mean3" else 1}), who=R)
        assert code == 0, err
        registered = json.loads(out)
        att = registered["attempt"]
        assert any(f"start {att}" in x for x in registered["next"])  # nothing was started: how to start and record it
        assert any(f"rl run record --attempt {att} --state running|ended" in x for x in registered["next"])
        assert "Nothing was started" not in registered["summary"]
        out_file = wt / "research" / "work" / "T-0002" / f"{arm}-0.json"
        out_file.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["python3", "sim.py", "--arm", arm, "--seed", "0", "--out", str(out_file)],
                       cwd=wt / "src" / "avg", check=True)
        out = ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success", who=R))
        # the end is recorded: the import command, with the manifest's place filled in
        assert f"rl run import-result --attempt {att} --request-id <unique> --manifest @" in nexts(out)
        assert f"research/artifacts/{att}/manifest.json" in nexts(out)
        code, out, err = rl("--json", "run", "import-result", "--attempt", att, "--request-id", f"i-{arm}",
                            "--manifest", out_file.read_text(), who=R)
        assert code == 0, err
        imported = json.loads(out)
        results.append(imported["result"])
        if arm == "single":  # the second arm is still to register
            assert any("rl run register --task T-0002" in x and "--arm mean3" in x for x in imported["next"])
    # every arm is run and imported: the evidence, citing the results
    step = pack_next(rl, R)
    assert "rl evidence add --task T-0002" in step and ",".join(results) in step
    out = ok(rl("evidence", "add", "--task", "T-0002", "--summary", "mean3 error lower", "--level", "diagnostic",
                "--results", ",".join(results), who=R))
    assert "commit what you deliver" in nexts(out) and "rl task test T-0002" in nexts(out)
    assert "rl task deliver T-0002 --conclusion" in nexts(out)
    git(wt, "add", "research/work/T-0002")
    git(wt, "commit", "-qm", "results")
    out = ok(rl("task", "test", "T-0002", who=R))
    assert "rl task deliver T-0002 --conclusion" in nexts(out)
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "mean3 lowers the error (EV-0001)", "--limitations",
                "one seed", who=R))
    assert "is delivered" in nexts(out) and "you may end your turn" in nexts(out)


def test_after_the_delivery_is_accepted_the_scientist_is_told_to_judge_the_stage_and_then_to_deliver(project, rl):
    flow.delivered(project, rl)
    out = ok(rl("task", "accept", "T-0002", who=S))
    step = nexts(out)
    assert "rl decide --kind verdict --targets H-0001" in step and "--supports|--challenges EV-0001" in step
    assert "rl decide --kind verdict" in pack_next(rl, S)
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated both arms", "--means", "averaging helps here", who=S))
    assert "rl decide --final D-0003" in pack_next(rl, S)
    ok(rl("review", "request", "D-0003", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", "D-0003", who="reviewer-RV-0002"))
    out = ok(rl("decide", "--final", "D-0003", who=S))
    assert "rl task deliver T-0001 --conclusion" in nexts(out)
    assert "rl task deliver T-0001 --conclusion" in pack_next(rl, S)


def test_a_preparation_task_goes_through_the_test_to_the_delivery(project, rl):
    flow.approved(project, rl)
    out = ok(rl("task", "create", "--kind", "prep", "--title", "Helper", "--requirement", "a helper", "--done-check",
                "true", who=S))
    assert "rl task test T-0002" in nexts(out) and "rl guide subagents" in nexts(out)  # a short task may go to a subagent
    wt = flow.worktree(project, "T-0002")
    (wt / "helper.py").write_text("x = 1\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "helper")
    assert "rl task test T-0002" in pack_next(rl, S)
    out = ok(rl("task", "test", "T-0002", who=S))
    assert "rl task deliver T-0002" in nexts(out)


def test_the_pack_and_the_command_say_the_same_because_they_are_one_function(project, rl):
    flow.dispatched(project, rl)
    with project.read() as tx:
        task = tx.require("T-0002", "Task")
        from_function = progress.next_steps(tx, project.project, task, "researcher")
    assert from_function and from_function[0] in pack_next(rl, R)
    assert len(from_function) <= progress.MOST


def test_a_hint_never_fails_the_command_it_follows(project, rl, monkeypatch):
    flow.approved(project, rl)
    monkeypatch.setattr(progress, "_route", lambda *a, **k: 1 / 0)
    out = ok(rl("decide", "--kind", "route", "--targets", "H-0001", "--rationale", "simulate", who=S))  # still works
    assert "D-0002" in out
    assert pack_next(rl, S) == ""  # no steps, and the pack is there


def test_a_card_that_names_no_command_of_the_flow_still_names_every_step():
    from smooth_research import cards
    researcher = " ".join(cards.card("researcher").split())
    for step in ("register", "run", "record", "import", "evidence", "test", "deliver"):
        assert step in researcher.split("Execute task:")[1].split(".")[0]
    assert "Each rl command prints your next step" in researcher
    scientist = " ".join(cards.card("scientist").split())
    assert "Each rl command prints your next step" in scientist and "the pack's \"Next\"" in scientist
