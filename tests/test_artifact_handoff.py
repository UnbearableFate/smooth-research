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


# -- review point 2, round 2 ---------------------------------------------------------------------------------------------


def trial(project, rl, commit: str, n: int, uri: str, who: str) -> tuple[str, str]:
    """One trial of the task registered, ended and imported with one artifact; (attempt, result)."""
    attempt = json.loads(ok(rl("--json", "run", "register", "--task", TASK, "--trial", "--request-id", f"run-{n}",
                               who=who)))["attempt"]
    ok(rl("run", "record", "--attempt", attempt, "--state", "ended", "--outcome", "success", who=who))
    manifest = json.dumps({"status": "complete", "attempt_id": attempt, "commit": commit, "metrics": {"abs_error": 0.8},
                           "artifacts": [{"uri": uri, "role": "checkpoint"}]})
    result = json.loads(ok(rl("--json", "run", "import-result", "--attempt", attempt, "--manifest", manifest,
                              "--request-id", f"import-{n}", who=who)))["result"]
    return attempt, result


def passed(project, rl) -> str:
    ok(rl("review", "request", TASK, who=SCIENTIST))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", flow.head(project, TASK)[:12],
          who="reviewer-RV-0001"))
    return flow.head(project, TASK)


def test_a_long_first_note_keeps_its_exception_whole_after_the_second_dispatch(project, rl):
    """715 characters: the keep clause at the end was past the 500 a summary used to keep, and the later dispatch showed the
    first note as the authority for deleting everything."""
    flow.designed(project, rl)
    commit = passed(project, rl)
    first = ("Delete the checkpoints after they are imported, " + "and the intermediate shards too, " * 18
             + "but keep checkpoint.pt of every arm for the independent recompute.")
    assert 700 < len(first) < 720  # the clause that matters ends the note, far past the 500 an event kept
    ok(rl("task", "dispatch", TASK, "--note", first, who=SCIENTIST))
    one, _ = trial(project, rl, commit, 1, "cluster:/trial/1/checkpoint.pt", RESEARCHER)
    assert first in ok(rl("task", "check", TASK))  # dispatched once: the note after the list, whole
    ok(rl("task", "dispatch", TASK, "--note", "Delete everything after import.", who=SCIENTIST))
    text = ok(rl("task", "check", TASK))
    assert first in text and "keep checkpoint.pt of every arm for the independent recompute." in text
    assert "the note says: Delete everything after import." in text
    with project.read() as tx:  # the log keeps it whole too (what the history shows)
        assert [e["summary"] for e in tx.events("task.dispatched", TASK)] == [first, "Delete everything after import."]
    assert one in text
    assert first in ok(rl("history", TASK))  # the command that lists every dispatch note (rl show T-x does not)


def test_an_older_note_cut_at_the_500_a_summary_kept_says_it_may_be_cut(project, rl):
    flow.designed(project, rl)
    commit = passed(project, rl)
    ok(rl("task", "dispatch", TASK, "--note", "x" * 600, who=SCIENTIST))
    ok(rl("task", "dispatch", TASK, "--note", "A later note.", who=SCIENTIST))
    trial(project, rl, commit, 1, "cluster:/trial/1/checkpoint.pt", RESEARCHER)
    with project.write() as tx:  # as an older version recorded the first dispatch: the summary cut at 500
        [first, _] = tx.events("task.dispatched", TASK)
        tx.update(first["id"], {"summary": "x" * 500})
    text = ok(rl("task", "check", TASK))
    assert "x" * 500 in text and "the note may be cut here" in text and "keep the originals" in text
    assert text.count("the note may be cut here") == 1  # only the one whose record ends at the old limit


def test_what_was_registered_before_the_first_dispatch_is_not_under_its_delete_note(project, rl):
    flow.designed(project, rl)
    commit = flow.head(project, TASK)
    early, early_result = trial(project, rl, commit, 0, "cluster:/trial/pre/checkpoint.pt", SCIENTIST)  # before any dispatch
    passed(project, rl)
    ok(rl("task", "dispatch", TASK, "--note", "Delete this batch's checkpoints after import.", who=SCIENTIST))
    late, late_result = trial(project, rl, commit, 1, "cluster:/trial/1/checkpoint.pt", RESEARCHER)
    text = ok(rl("task", "check", TASK))
    lines = [x.strip() for x in text.splitlines()]
    at = {key: next(i for i, x in enumerate(lines) if key in x) for key in
          ("dispatch 1 (", f"{late} {late_result}", "not placed under any dispatch", f"{early} {early_result}")}
    assert at["dispatch 1 ("] < at[f"{late} {late_result}"] < at["not placed under any dispatch"] < at[f"{early} {early_result}"]
    assert "the note says: Delete this batch's checkpoints after import." in text
    assert "no note covers these, so check them and keep the originals" in text
    assert "dispatch note (what to do with the raw artifacts)" not in text  # not the plain form: the note does not cover all


def test_a_note_covers_all_it_is_shown_the_plain_way_and_a_task_never_dispatched_shows_what_it_holds(project, rl):
    from smooth_research import verify
    flow.designed(project, rl)
    commit = passed(project, rl)
    ok(rl("task", "dispatch", TASK, "--note", "Keep every checkpoint.", who=SCIENTIST))
    one, one_result = trial(project, rl, commit, 1, "cluster:/trial/1/checkpoint.pt", RESEARCHER)
    text = ok(rl("task", "check", TASK))
    assert f"{one} {one_result} (checkpoint) uri: cluster:/trial/1/checkpoint.pt" in text
    assert "dispatch note (what to do with the raw artifacts): Keep every checkpoint." in text and "dispatch 1" not in text
    with project.read() as tx:  # a task that holds a note and has no dispatch event (an older record, or never dispatched)
        out = verify._artifact_lines(tx, {"id": "T-9999", "dispatch_note": "Keep every checkpoint."},
                                     [("ATT-0001-1", "ATT-0001-1 RES-0001 uri: u")])
    assert out == ["run artifacts (recorded addresses):", "  ATT-0001-1 RES-0001 uri: u",
                   "dispatch note (what to do with the raw artifacts): Keep every checkpoint."]
