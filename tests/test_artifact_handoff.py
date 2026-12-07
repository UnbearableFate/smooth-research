"""Raw experiment files are visible at delivery and the scientist's answer stays with the result."""

import json

import flow
from flow import ok

RESEARCHER = "researcher-T-0002"
SCIENTIST = "scientist-H1"
TASK = "T-0002"


def test_the_experimenter_hands_the_scientist_complete_and_partial_artifact_lists(project, rl, tmp_path):
    flow.dispatched(project, rl)
    checkpoint = tmp_path / "initial checkpoint.pt"
    checkpoint.write_bytes(b"checkpoint")
    remote = "cluster:/workspace/project/run 2/partial.pt"
    commit = flow.head(project, TASK)

    def result(status, outcome, artifact):
        registered = json.loads(ok(rl("--json", "run", "register", "--task", TASK, "--trial",
                                      "--request-id", f"run-{status}", who=RESEARCHER)))
        attempt = registered["attempt"]
        ok(rl("run", "record", "--attempt", attempt, "--state", "ended", "--outcome", outcome, who=RESEARCHER))
        if outcome == "failed":
            ended = next(it for it in flow.items(project, RESEARCHER) if it.subject == attempt and it.type == "job-ended")
            assert "raw files in a partial result before retrying" in ended.ask
        manifest = json.dumps({"status": status, "attempt_id": attempt, "commit": commit,
                               "metrics": {"abs_error": 0.8} if status == "complete" else {},
                               "artifacts": [artifact]})
        imported = json.loads(ok(rl("--json", "run", "import-result", "--attempt", attempt, "--manifest", manifest,
                                    "--request-id", f"import-{status}", who=RESEARCHER)))
        return attempt, imported["result"]

    first_attempt, complete = result("complete", "success", {"path": str(checkpoint), "role": "checkpoint"})
    second_attempt, partial = result("partial", "failed", {"uri": remote})
    question = json.loads(ok(rl("--json", "question", "--to", SCIENTIST, "--on", complete, "--ref", partial,
                                "--text", "Which of the recorded checkpoints should we keep?", who=RESEARCHER)))["id"]
    ok(rl("task", "deliver", TASK, "--conclusion", "trial complete", "--limitations", "one trial", who=RESEARCHER))
    items = flow.items(project, SCIENTIST)
    position, delivery = next((n, it) for n, it in enumerate(items, 1) if it.type == "task-conclusion")
    assert "check the raw artifacts the dispatch note does not cover" in delivery.ask
    for command in (("task", "check", TASK), ("inbox", "--for", SCIENTIST, "--item", position)):
        text = ok(rl(*command, who=SCIENTIST))
        assert f"{first_attempt} {complete} (checkpoint) path: {checkpoint}" in text
        assert f"{second_attempt} {partial} uri: {remote}" in text

    ok(rl("task", "accept", TASK, who=SCIENTIST))
    decision = f"Delete {checkpoint}. Keep {remote} to diagnose the failed run in the next experiment."
    ok(rl("reply", question, "--text", decision, who=SCIENTIST))
    assert any(it.subject == complete and it.type == "answer" for it in flow.items(project, RESEARCHER))
    assert "left over" not in ok(rl("doctor"))
    assert checkpoint.read_bytes() == b"checkpoint"
    checkpoint.unlink()  # the experimenter carries out the recorded decision
    ok(rl("question", "--close", question, who=RESEARCHER))
    assert not json.loads(ok(rl("--json", "doctor")))["record_problems"]
    assert decision in ok(rl("show", complete))
    check = ok(rl("task", "check", TASK))
    assert str(checkpoint) in check
    assert remote in check
