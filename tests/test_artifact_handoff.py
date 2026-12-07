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


def test_a_task_dispatched_twice_shows_each_note_with_the_batch_registered_after_it(project, rl):
    """Two dispatches with opposite notes: the later note must not speak for the earlier batch (design 2026-12-07, 6)."""
    flow.designed(project, rl)
    ok(rl("review", "request", TASK, who=SCIENTIST))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", flow.head(project, TASK)[:12],
          who="reviewer-RV-0001"))
    commit = flow.head(project, TASK)
    made = {}

    def batch(n: int, note: str) -> str:
        ok(rl("task", "dispatch", TASK, "--note", note, who=SCIENTIST))
        attempt = json.loads(ok(rl("--json", "run", "register", "--task", TASK, "--trial", "--request-id", f"run-{n}",
                                   who=RESEARCHER)))["attempt"]
        ok(rl("run", "record", "--attempt", attempt, "--state", "ended", "--outcome", "success", who=RESEARCHER))
        manifest = json.dumps({"status": "complete", "attempt_id": attempt, "commit": commit, "metrics": {"abs_error": 0.8},
                               "artifacts": [{"uri": f"cluster:/trial/{n}/checkpoint.pt", "role": "checkpoint"}]})
        made[n] = json.loads(ok(rl("--json", "run", "import-result", "--attempt", attempt, "--manifest", manifest,
                                   "--request-id", f"import-{n}", who=RESEARCHER)))["result"]
        return attempt
    first = batch(1, "Keep this batch's checkpoint for the independent recompute.")
    one = ok(rl("task", "check", TASK))  # dispatched once: as it was, the note after the list
    assert f"{first} {made[1]} (checkpoint) uri: cluster:/trial/1/checkpoint.pt" in one
    assert "dispatch note (what to do with the raw artifacts): Keep this batch's checkpoint" in one and "dispatch 1" not in one
    second = batch(2, "Delete this batch's checkpoint after import.")
    text = ok(rl("task", "check", TASK))
    lines = [x.strip() for x in text.splitlines()]
    at = {key: next(i for i, x in enumerate(lines) if key in x) for key in
          ("dispatch 1 (", "dispatch 2 (", f"{first} {made[1]}", f"{second} {made[2]}")}
    assert at["dispatch 1 ("] < at[f"{first} {made[1]}"] < at["dispatch 2 ("] < at[f"{second} {made[2]}"]
    assert "the note says: Keep this batch's checkpoint for the independent recompute." in text
    assert "the note says: Delete this batch's checkpoint after import." in text
    assert "dispatch note (what to do with the raw artifacts)" not in text  # no one note stands for both
    assert "not placed under any dispatch" not in text
    # the same notes come from the events, and a result that cannot be placed says so
    with project.read() as tx:
        assert [e["summary"] for e in tx.events("task.dispatched", TASK)] == [
            "Keep this batch's checkpoint for the independent recompute.", "Delete this batch's checkpoint after import."]
    from smooth_research import verify
    with project.read() as tx:
        task = tx.require(TASK)
        out = verify._artifact_lines(tx, task, [("ATT-9999-1", "ATT-9999-1 RES-9999 uri: cluster:/unknown/ckpt.pt")])
    assert any("not placed under any dispatch" in x and "keep the originals" in x for x in out)
    assert "    ATT-9999-1 RES-9999 uri: cluster:/unknown/ckpt.pt" in out
