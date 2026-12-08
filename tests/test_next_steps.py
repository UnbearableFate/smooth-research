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
    assert [x[len("next: "):] for x in nexts(out).splitlines()] == pack_next(rl, S).splitlines()  # line for line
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
        # the end is recorded: the import command (a run with no resource has no place the records know: a placeholder)
        assert f"rl run import-result --attempt {att} --request-id <unique> --manifest @<the manifest file" in nexts(out)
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
    # a route's verdict is reviewed before it is final (only a stage's review is the scientist's to ask for)
    assert pack_next(rl, S).startswith("rl review request D-0003 --kind conclusion; when it passes")
    ok(rl("review", "request", "D-0003", who=S))
    assert "RV-0002 is with its reviewer" in pack_next(rl, S)  # not another request for the same draft
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", "D-0003", who="reviewer-RV-0002"))
    assert "rl decide --final D-0003" in pack_next(rl, S)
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


# -- review point 1 (reports/DOING/code_review/gpt-6.2-astra_9dc4e00_s1_261208-0651.md) --------------------------------


def test_a_hint_asks_git_outside_the_records_lock_even_for_a_design_changed_after_its_review(project, rl, monkeypatch):
    from smooth_research.util import LOCK_HELD
    flow.designed(project, rl)
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12],
          who="reviewer-RV-0001"))
    wt = flow.worktree(project, "T-0002")  # the protected code changes after the pass: the old hint read it under the lock
    (wt / "src" / "avg" / "sim.py").write_text(flow.SIM + "\n# tuned\n")
    git(wt, "commit", "-qam", "tune")
    ok(rl("task", "test", "T-0002", who=S))
    asked = []
    real = gitops.git
    monkeypatch.setattr(gitops, "git", lambda *a, **k: (asked.append(bool(LOCK_HELD.get())), real(*a, **k))[1])
    steps = progress._steps_of(project, "T-0002", "scientist", S)
    assert any("rl review request T-0002" in x for x in steps)
    assert asked and not any(asked)  # git was asked, and never while the lock was held


def test_a_hint_that_takes_too_long_is_left_out_not_waited_for(project, rl, monkeypatch):
    flow.designed(project, rl)
    monkeypatch.setattr(progress, "HINT_SECONDS", -1)
    assert progress._steps_of(project, "T-0002", "scientist", S) == []
    out = ok(rl("task", "test", "T-0002", who=S))  # the command itself is whole
    assert "T-0002" in out


def test_a_review_with_its_reviewer_is_waited_for_not_asked_for_again(project, rl):
    flow.designed(project, rl)
    assert "rl review request T-0002" in pack_next(rl, S)
    out = ok(rl("review", "request", "T-0002", who=S))
    assert "RV-0001 is with its reviewer" in pack_next(rl, S) and "rl review request T-0002\n" not in pack_next(rl, S)
    wt = flow.worktree(project, "T-0002")  # the head moves on before it answers: the request moves to it
    (wt / "src" / "avg" / "sim.py").write_text(flow.SIM + "\n# tuned\n")
    git(wt, "commit", "-qam", "tune")
    ok(rl("task", "test", "T-0002", who=S))
    assert "rl review request T-0002 --recheck-of RV-0001" in pack_next(rl, S)
    assert "waits on its reviewer" in pack_next(rl, S) and out


def test_a_task_waiting_on_a_prerequisite_is_not_told_to_deliver(project, rl):
    flow.approved(project, rl)
    ok(rl("task", "create", "--kind", "prep", "--title", "First", "--requirement", "a", "--done-check", "true", who=S))
    out = ok(rl("task", "create", "--kind", "prep", "--title", "Second", "--requirement", "b", "--done-check", "true",
                "--depends-on", "T-0002", who=S))
    assert "T-0003" in out and "rl task deliver T-0003" not in nexts(out)  # it has no worktree yet


def test_a_dispatched_task_blocked_on_a_question_is_not_a_wait_for_its_delivery(project, rl):
    flow.dispatched(project, rl)
    assert "T-0002 is with researcher-T-0002" in pack_next(rl, S)
    ok(rl("task", "block", "T-0002", "--reason", "question", "--note", "which seed?", who=R))
    assert pack_next(rl, S) == ""  # the question is an item of the scientist's: nothing here says to wait for a delivery
    assert "blocked" in pack_next(rl, R) and "you may end your turn" in pack_next(rl, R)


def test_a_test_job_of_the_scientist_is_not_the_researchers_to_start(project, rl):
    flow.dispatched(project, rl)
    head = flow.head(project, "T-0002")
    out = ok(rl("run", "register", "--task", "T-0002", "--request-id", "t1", "--purpose", "design-test", "--commit",
                head, "--minutes", 1, who=S))
    assert "nothing was started" in nexts(out) and "rl task test T-0002 --record pass|fail --attempt ATT-" in nexts(out)
    step = pack_next(rl, R)
    assert "rl run register --task T-0002" in step and "is registered, not started" not in step


def test_the_evidence_hint_names_the_results_of_evidence_runs_only(project, rl):
    flow.dispatched(project, rl)
    code, out, err = rl("--json", "run", "register", "--task", "T-0002", "--request-id", "tr", "--arm", "single", "--seed",
                        7, "--config", json.dumps({"k": 1}), "--trial", who=R)
    assert code == 0, err
    trial = json.loads(out)["attempt"]
    wt = flow.worktree(project, "T-0002")
    f = wt / "research" / "work" / "T-0002" / "trial.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["python3", "sim.py", "--arm", "single", "--seed", "7", "--out", str(f)], cwd=wt / "src" / "avg",
                   check=True)
    ok(rl("run", "record", "--attempt", trial, "--state", "ended", "--outcome", "success", who=R))
    code, out, err = rl("--json", "run", "import-result", "--attempt", trial, "--request-id", "it", "--manifest",
                        f.read_text(), who=R)
    assert code == 0, err
    trial_result = json.loads(out)["result"]
    results = [flow.run_arm(project, rl, "single"), flow.run_arm(project, rl, "mean3")]
    step = pack_next(rl, R)
    assert f"--results {','.join(results)}" in step and trial_result not in step
    out = ok(rl("evidence", "add", "--task", "T-0002", "--summary", "both", "--level", "diagnostic", "--results",
                ",".join(results), who=R))
    assert "not-evidence" not in out  # what the hint named is evidence


def test_evidence_written_before_the_last_arm_is_followed_by_that_arm_not_by_the_delivery(project, rl):
    flow.dispatched(project, rl)
    single = flow.run_arm(project, rl, "single")
    out = ok(rl("evidence", "add", "--task", "T-0002", "--summary", "single", "--level", "diagnostic", "--results", single,
                who=R))
    assert "register the next run" in nexts(out) and "--arm mean3" in nexts(out) and "rl task deliver" not in nexts(out)
    assert nexts(out).split("next: ", 1)[1].strip() in pack_next(rl, R)  # the command says what the pack says


def test_an_arm_name_with_a_space_is_one_word_of_the_command(project):
    todo = [("small batch", "0")]
    assert "--arm 'small batch' --seed 0" in progress._register_line(project.project, "T-0002", todo)
    att = {"id": "ATT-1", "resource": {"kind": "remote", "connect": "local", "run_dir": "/x y/ATT-1"}}
    assert progress.manifest_file(project.project, att) == "@'/x y/ATT-1/manifest.json'"
    assert progress.manifest_file(project.project, {"id": "ATT-2"}).startswith("@<")  # no resource: no place known


def test_an_end_that_leaves_the_attempt_queued_is_not_told_as_an_end(project, rl):
    flow.dispatched(project, rl)
    code, out, err = rl("--json", "run", "register", "--task", "T-0002", "--request-id", "q", "--arm", "single", "--seed",
                        0, "--config", json.dumps({"k": 1}), who=R)
    att = json.loads(out)["attempt"]
    ok(rl("run", "record", "--attempt", att, "--state", "queued", "--source", "t", who=R))
    step = pack_next(rl, R)
    assert f"{att} is queued" in step and "when something reports its end" in step
    assert "--arm mean3" in step  # an arm that does not wait for it is still to register


def test_a_stage_after_a_challenged_one_is_the_scientists_choice_and_a_delivery_blocks_the_verdict(project, rl):
    from test_routes import two_directions
    flow.approved(project, rl, draft=two_directions())  # H-0001 (route a) with stages H-0002..H-0005
    ok(rl("decide", "--kind", "route", "--targets", "H-0002", "--rationale", "simulate", who=S))
    ok(rl("experiment", "add", "--title", "Sim", "--question", "q?", "--hypotheses", "H-0002", "--motivated-by", "D-0002",
          who=S))
    ok(rl("task", "create", "--kind", "execute", "--title", "Run", "--experiment", "E-0001", "--estimate", "0.01 cpu·h",
          who=S))
    assert "H-0002" in pack_next(rl, S) or "rl experiment set E-0001" in pack_next(rl, S)
    d = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0002", "--status", "challenged",
                         "--rationale", "r", "--did", "d", "--means", "m", who=S)))["id"]
    out = ok(rl("decide", "--final", d, who=S))
    assert "rl guide stages" in nexts(out) and "rl experiment add" not in nexts(out)  # the finalizing says how to go on
    step = pack_next(rl, S)
    assert "H-0002 was challenged: go on, try another way or stop and retire (rl guide stages)" in step
    assert "to go on with H-0003: rl experiment add" in step  # the command is there if the choice is this stage


def test_in_job_mode_the_test_step_is_the_test_job_and_a_login_node_names_its_resource(project, rl):
    import yaml
    flow.approved(project, rl)
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": "box", "tests": "job", "resources": {"box": {
        "kind": "remote", "connect": "ssh", "host": "box", "jobs": "shell", "workspace": "/w", "code": "git",
        "git_remote": "origin"}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    out = ok(rl("task", "create", "--kind", "prep", "--title", "Helper", "--requirement", "a helper", "--done-check",
                "true", who=S))
    step = nexts(out)
    assert "test it as a job (compute.tests: job): rl run register --task T-0002 --request-id <unique> --purpose " \
           "design-test --commit <the commit> --minutes <N> [--resource <R>]; rl compute steps --attempt <ATT>; then " \
           "rl task test T-0002 --record pass|fail --attempt <ATT>" in step
    assert "then rl task test T-0002\n" not in step + "\n"  # the bare command would run the check on this machine
    config["compute"] = {"coordinator": "login", "default": "pbs", "tests": "local", "resources": {"pbs": {
        "kind": "remote", "connect": "local", "jobs": "mcp:miyabi-pbs", "workspace": "/w", "code": "archive"}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))  # a login node runs nothing itself: the executor is named
    assert "--minutes <N> --resource pbs;" in pack_next(rl, S)
