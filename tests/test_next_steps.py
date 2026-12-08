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


def steps_of(store, tid: str, who: str, role: str = "scientist"):
    """What a command's hint works out for a task (progress._timed: git outside the lock, within the hint's time)."""
    return progress._timed(store, lambda tx: progress.next_steps(tx, store.project, tx.require(tid, "Task"), role, who))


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
    steps = steps_of(project, "T-0002", S)
    assert any("rl review request T-0002" in x for x in steps)
    assert asked and not any(asked)  # git was asked, and never while the lock was held


def test_a_hint_that_takes_too_long_is_left_out_not_waited_for(project, rl, monkeypatch):
    flow.designed(project, rl)
    monkeypatch.setattr(progress, "HINT_SECONDS", -1)
    assert steps_of(project, "T-0002", S) is None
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
    assert "to go on with H-0003: H-0003 has no experiment yet: rl experiment add" in step  # the command is there if the choice is this stage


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


# -- review point 1, round 2 (reports/DOING/code_review/gpt-6.2-astra_c947e1b_s1r2_261208-0713.md) -----------------------


def test_the_hint_waits_for_the_records_no_longer_than_its_time_and_git_status_is_asked_within_it(project, rl, monkeypatch):
    import threading
    import time

    import pytest

    from smooth_research.util import RLError
    flow.designed(project, rl)
    monkeypatch.setattr(progress, "HINT_SECONDS", 0.1)
    held = threading.Event()

    def hold():
        with project.write():
            held.set()
            time.sleep(0.6)
    thread = threading.Thread(target=hold)
    thread.start()
    held.wait()
    began = time.monotonic()
    assert steps_of(project, "T-0002", S) is None  # the lock was not free in the hint's time: no hint
    assert time.monotonic() - began < 0.45
    thread.join()
    with gitops.within(time.monotonic() - 1):  # a status asked after the time is spent is not asked
        with pytest.raises(RLError):
            gitops._changed(flow.worktree(project, "T-0002"))
    monkeypatch.setattr(gitops, "dirty_known", lambda *a, **k: None)  # git did not say what changed: no step, not a wrong one
    monkeypatch.setattr(progress, "HINT_SECONDS", 8)
    assert steps_of(project, "T-0002", S) == []


def test_a_job_another_session_submitted_is_not_the_researchers_to_start_in_next_or_in_the_pack(project, rl):
    flow.dispatched(project, rl)
    code, out, err = rl("--json", "run", "register", "--task", "T-0002", "--request-id", "smoke", "--arm", "single", "--seed",
                        9, "--trial", who=S)  # the scientist's own smoke run on the dispatched task
    assert code == 0, err
    att = json.loads(out)["attempt"]
    assert att not in pack_next(rl, R) and "rl run register --task T-0002" in pack_next(rl, R)
    pack = ok(rl("pack", who=R))
    assert f"{att} prepared by {S}" in pack and f"{att} prepared: rl has seen no submission" not in pack


def test_a_retest_of_a_decided_hypothesis_does_its_own_work_before_its_own_verdict(project, rl):
    flow.concluded(project, rl)
    ok(rl("task", "accept", "T-0001", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--envelope", "about 1 cpu·h",
          "--reason", "retest with more seeds", who=C))
    ok(rl("task", "release", "T-0003", who=C))
    step = pack_next(rl, S)  # the earlier task's verdict and experiment are background: no delivery, no judgement yet
    assert "rl task deliver T-0003" not in step and "rl decide --kind verdict" not in step
    assert "H-0001 has no experiment yet" in step
    ok(rl("experiment", "add", "--title", "More seeds", "--question", "still?", "--hypotheses", "H-0001", "--motivated-by",
          "D-0002", who=S))
    out = ok(rl("task", "create", "--kind", "execute", "--title", "Run more", "--experiment", "E-0002", "--estimate",
                "0.01 cpu·h", who=S))
    assert "T-0004's worktree write the code" in nexts(out)
    assert pack_next(rl, S).startswith("in T-0004's worktree write the code")  # its own work, not the old EV-0001's verdict


def test_a_verdict_on_a_stage_and_its_route_is_reviewed_before_it_is_final(project, rl):
    from test_advisor_routes import ROUTE_WITH_STAGE
    flow.delivered(project, rl, draft=ROUTE_WITH_STAGE, hypotheses="H-0002")
    ok(rl("task", "accept", "T-0002", who=S))
    d = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0002,H-0001", "--status", "supported",
                         "--rationale", "r", "--supports", "EV-0001", "--did", "d", "--means", "m", who=S)))["id"]
    assert pack_next(rl, S).startswith(f"rl review request {d} --kind conclusion")  # the route is in it: not an optional review


def test_a_revised_draft_goes_to_the_round_that_is_open_on_the_earlier_one(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "d", "--means", "m", who=S))
    ok(rl("review", "request", "D-0003", who=S))
    d = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0001", "--status", "inconclusive",
                         "--rationale", "revised", "--supports", "EV-0001", "--did", "d", "--means", "m", who=S)))["id"]
    assert pack_next(rl, S).startswith(f"rl review request {d} --recheck-of RV-0002")


def test_a_review_waiting_at_the_head_is_moved_when_the_design_changed_at_the_same_commit(project, rl):
    flow.designed(project, rl)
    ok(rl("review", "request", "T-0002", who=S))
    assert "RV-0001 is with its reviewer" in pack_next(rl, S)
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", "cd src/avg && python3 test_sim.py && true", who=S))
    ok(rl("task", "test", "T-0002", who=S))
    assert "rl review request T-0002 --recheck-of RV-0001" in pack_next(rl, S)


def test_a_task_of_the_scientists_own_comes_before_waiting_for_a_researcher(project, rl):
    flow.dispatched(project, rl)
    ok(rl("experiment", "add", "--title", "Sim 2", "--question", "again?", "--hypotheses", "H-0001", "--motivated-by", "D-0002",
          who=S))
    out = ok(rl("task", "create", "--kind", "execute", "--title", "Run 2", "--experiment", "E-0002", "--estimate",
                "0.01 cpu·h", who=S))
    assert "T-0003's worktree write the code" in nexts(out)
    assert pack_next(rl, S).startswith("in T-0003's worktree write the code")  # not "T-0002 is with .. you may end your turn"


def test_a_returned_task_is_told_why_before_it_is_delivered_again(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "return", "T-0002", "--reason", "rerun the second arm with seed 1", who=S))
    assert pack_next(rl, R).startswith("T-0002 was returned: rerun the second arm with seed 1")


def test_evidence_written_while_an_end_waits_for_its_import_says_nothing_of_delivery(project, rl):
    flow.dispatched(project, rl)
    single = flow.run_arm(project, rl, "single")
    code, out, err = rl("--json", "run", "register", "--task", "T-0002", "--request-id", "m3", "--arm", "mean3", "--seed", 0,
                        "--config", json.dumps({"k": 3}), who=R)
    att = json.loads(out)["attempt"]
    ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success", who=R))  # ended, not imported
    out = ok(rl("evidence", "add", "--task", "T-0002", "--summary", "single", "--level", "diagnostic", "--results", single,
                who=R))
    assert "rl task deliver" not in nexts(out) and "rl task deliver" not in pack_next(rl, R)


def test_an_end_in_an_observation_file_is_told_and_one_already_imported_is_not(project, rl, tmp_path):
    flow.dispatched(project, rl)
    code, out, err = rl("--json", "run", "register", "--task", "T-0002", "--request-id", "o1", "--arm", "single", "--seed", 0,
                        "--config", json.dumps({"k": 1}), who=R)
    att = json.loads(out)["attempt"]
    f = tmp_path / "obs.json"
    f.write_text(json.dumps({"attempt_id": att, "execution_state": "ended", "outcome": "success", "source": "tool"}))
    out = ok(rl("run", "record", "--observation", f"@{f}", who=R))
    assert f"rl run import-result --attempt {att}" in nexts(out)
    wt = flow.worktree(project, "T-0002")
    done = wt / "research" / "work" / "T-0002" / "o.json"
    done.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["python3", "sim.py", "--arm", "single", "--seed", "0", "--out", str(done)], cwd=wt / "src" / "avg", check=True)
    ok(rl("run", "import-result", "--attempt", att, "--request-id", "i1", "--manifest", done.read_text(), who=R))
    out = ok(rl("run", "record", "--attempt", att, "--state", "running", "--observed-at", "2020-01-01T00:00:00Z",
                "--source", "late", who=R))  # an older observation arrives after the result was imported
    assert "import-result" not in nexts(out)


def test_a_test_job_already_out_at_the_head_is_recorded_not_registered_again(project, rl):
    import yaml
    flow.approved(project, rl)
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"tests": "job"}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    ok(rl("task", "create", "--kind", "prep", "--title", "Helper", "--requirement", "a helper", "--done-check", "true", who=S))
    wt = flow.worktree(project, "T-0002")
    (wt / "helper.py").write_text("x = 1\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "helper")
    ok(rl("run", "register", "--task", "T-0002", "--request-id", "tj", "--purpose", "design-test", "--commit",
          flow.head(project, "T-0002"), "--minutes", 1, who=S))
    step = pack_next(rl, S)
    assert "its test job ATT-" in step and "is registered, not started" in step  # nobody started it: not "when it ends"
    assert "rl run register --task T-0002 --request-id" not in step
    att = step.split("its test job ")[1].split(" ")[0]
    ok(rl("run", "record", "--attempt", att, "--state", "running", "--source", "t", who=S))
    running = " ".join(pack_next(rl, S).split())
    assert f"{att} is running" in running and f"when it ends, rl task test T-0002 --record pass|fail --attempt {att}" in running
    ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success", "--source", "t", who=S))
    assert f"{att} ended (success): record what it showed: rl task test T-0002 --record pass|fail --attempt {att}" in \
        pack_next(rl, S)  # not a fresh registration either


def test_a_route_with_no_stage_left_is_told_the_verdict_command_and_its_draft_is_not_lost(project, rl):
    from test_advisor_routes import settled_stage
    settled_stage(project, rl)  # the last stage is decided
    step = pack_next(rl, S)
    assert "no stage of H-0001 is left to do" in step and "rl decide --kind verdict --targets H-0001" in step
    d = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported",
                         "--rationale", "r", "--supports", "EV-0001", "--did", "d", "--means", "m", who=S)))["id"]
    assert pack_next(rl, S).startswith(f"rl review request {d} --kind conclusion")  # it does not vanish until finalized


def test_a_stage_planned_ahead_waits_for_the_choice_after_a_failed_gate(project, rl):
    from test_routes import two_directions
    flow.approved(project, rl, draft=two_directions())
    ok(rl("decide", "--kind", "route", "--targets", "H-0002", "--rationale", "simulate", who=S))
    ok(rl("experiment", "add", "--title", "S1", "--question", "q?", "--hypotheses", "H-0002", "--motivated-by", "D-0002", who=S))
    ok(rl("task", "create", "--kind", "execute", "--title", "Run 1", "--experiment", "E-0001", "--estimate", "1", who=S))
    ok(rl("experiment", "add", "--title", "S2", "--question", "q2?", "--hypotheses", "H-0003", "--motivated-by", "D-0002", who=S))
    ok(rl("task", "create", "--kind", "execute", "--title", "Run 2", "--experiment", "E-0002", "--estimate", "1", who=S))
    d = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0002", "--status", "challenged",
                         "--rationale", "r", "--did", "d", "--means", "m", who=S)))["id"]
    ok(rl("decide", "--final", d, who=S))
    step = pack_next(rl, S)
    assert "H-0002 was challenged: go on, try another way or stop and retire (rl guide stages); to go on with H-0003:" in step


def test_an_arm_named_like_an_option_is_attached_to_its_flag(project):
    line = progress._register_line(project.project, "T-0002", [("--special", "-1")])
    assert "--arm=--special --seed=-1" in line


# -- the findings of the last review round of the hints (review point 1, round 3) --------------------------------------------


def test_the_pack_is_built_without_its_next_block_when_the_hint_time_is_spent(project, rl, monkeypatch):
    flow.designed(project, rl)
    assert "rl review request T-0002" in pack_next(rl, S)
    monkeypatch.setattr(progress, "HINT_SECONDS", -1)
    text = ok(rl("pack", who=S))  # the pack is whole: only its Next block is left out
    assert "## Next" not in text and "T-0002" in text


def test_a_failed_review_of_a_stage_verdict_is_revised_or_answered_before_it_is_final(project, rl):
    from test_advisor_routes import ROUTE_WITH_STAGE
    from test_reviews_v6 import FAIL_METHOD
    flow.delivered(project, rl, draft=ROUTE_WITH_STAGE, hypotheses="H-0002")
    ok(rl("task", "accept", "T-0002", who=S))
    d = json.loads(ok(rl("--json", "decide", "--kind", "verdict", "--targets", "H-0002", "--status", "supported",
                         "--rationale", "r", "--supports", "EV-0001", "--did", "d", "--means", "m", who=S)))["id"]
    assert pack_next(rl, S).startswith(f"rl decide --final {d} (a review first if you want one: rl review request {d})")
    rv = json.loads(ok(rl("--json", "review", "request", d, who=S)))["id"]
    ok(rl("review", "answer", rv, "--verdict", "fail", "--at", d, "--findings", FAIL_METHOD, who=f"reviewer-{rv}"))
    step = pack_next(rl, S)
    assert step.startswith(f"{rv} did not pass the conclusion: revise it") and f"rl review request {d} --recheck-of {rv}" in step
    assert not step.startswith("rl decide --final")  # a stage's own call to go on with the findings is the last words, not the first


def test_a_retired_route_is_not_told_to_start_a_stage_but_to_deliver(project, rl):
    from test_routes import two_directions
    flow.approved(project, rl, draft=two_directions())
    assert "H-0002 has no experiment yet" in pack_next(rl, S)
    d = json.loads(ok(rl("--json", "decide", "--kind", "stop", "--targets", "H-0001", "--status", "retired", "--rationale",
                         "not worth it", who=S)))["id"]
    ok(rl("decide", "--final", d, who=S))
    step = pack_next(rl, S)
    assert "no experiment yet" not in step and "rl experiment add" not in step


def test_the_command_that_writes_a_revised_draft_names_the_recheck_of_the_round_open_on_the_earlier_one(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    out = ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
                "--supports", "EV-0001", "--did", "d", "--means", "m", who=S))
    assert "rl review request D-0003 --kind conclusion" in nexts(out) and "--recheck-of" not in nexts(out)  # no round yet
    ok(rl("review", "request", "D-0003", who=S))
    out = ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "inconclusive", "--rationale", "revised",
                "--supports", "EV-0001", "--did", "d", "--means", "m", who=S))
    assert "rl review request D-0004 --recheck-of RV-0002" in nexts(out)  # the same line as the pack's


def test_a_blocked_task_under_the_hypothesis_holds_back_the_verdict_it_may_change(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    assert "judge H-0001" in pack_next(rl, S)
    ok(rl("experiment", "add", "--title", "Sim 2", "--question", "again?", "--hypotheses", "H-0001", "--motivated-by", "D-0002",
          who=S))
    ok(rl("task", "create", "--kind", "execute", "--title", "Run 2", "--experiment", "E-0002", "--estimate", "0.01 cpu·h", who=S))
    ok(rl("task", "block", "T-0003", "--reason", "question", "--note", "which seed?", who=S))
    assert "judge H-0001" not in pack_next(rl, S)  # a question of its own is open: the verdict waits for its answer
