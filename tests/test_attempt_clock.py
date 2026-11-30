"""An attempt's clock starts when it runs; handled checks or disposes of it (design 2026-11-30 bugfix 010-012, 3.2)."""

import json
from datetime import datetime, timedelta, timezone

import flow
from flow import ok

from smooth_research import hooks, sessions
from smooth_research.util import parse_time

R = "researcher-T-0002"


def _ago(minutes: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat(timespec="seconds")


def register(rl, rid: str, minutes: float) -> str:
    return json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", rid, "--trial",
                            "--minutes", minutes, who=R)))["attempt"]


def att(project, a: str) -> dict:
    with project.read() as tx:
        return tx.require(a, "Attempt")


def overdue(project) -> list:
    return [i for i in flow.items(project, R) if i.type == "job-overdue"]


def test_only_running_attempts_are_overdue_and_each_by_its_own_duration(project, rl):
    flow.dispatched(project, rl)
    a, b, c = register(rl, "a", 10), register(rl, "b", 20), register(rl, "c", 30)
    with project.write() as tx:  # registered two hours ago, as the arms of a serial loop are
        for x in (a, b, c):
            tx.update(x, {"expected_end": _ago(100), "created_at": _ago(120)})
    ok(rl("run", "record", "--attempt", b, "--state", "queued", who=R))
    assert overdue(project) == []  # prepared and queued wait on the submitter and the executor
    ok(rl("run", "record", "--attempt", a, "--state", "running", "--observed-at", _ago(15), who=R))
    rec = att(project, a)
    assert rec["minutes"] == 10 and rec["started_at"]
    assert parse_time(rec["expected_end"]) == parse_time(rec["started_at"]) + timedelta(minutes=10)
    assert [i.subject for i in overdue(project)] == [a]
    assert "submission not recorded" in ok(rl("run", "show", c, who=R))


def test_handled_moves_a_running_attempts_end_by_its_duration_without_adding_up(project, rl):
    flow.dispatched(project, rl)
    a = register(rl, "a", 10)
    ok(rl("run", "record", "--attempt", a, "--state", "running", "--observed-at", _ago(30), who=R))
    [item] = overdue(project)
    for _ in range(2):
        ok(rl("run", "handled", a, "--note", "still running", who=R))
        end = parse_time(att(project, a)["expected_end"])
        assert abs((end - datetime.now(timezone.utc)).total_seconds() - 600) < 30
    assert overdue(project) == [] and att(project, a).get("handled_at") is None
    with project.write() as tx:
        tx.update(a, {"expected_end": _ago(1)})
    [again] = overdue(project)
    assert again.key() != item.key()  # a moved end is news again, for the Stop hook too


def test_a_stale_running_observation_does_not_start_the_clock_but_the_next_one_does(project, rl):
    flow.dispatched(project, rl)
    a = register(rl, "a", 10)
    ok(rl("run", "record", "--attempt", a, "--state", "queued", "--observed-at", _ago(5), who=R))
    ok(rl("run", "record", "--attempt", a, "--state", "running", "--observed-at", _ago(60), who=R))  # older: stale
    assert att(project, a).get("started_at") is None
    ok(rl("run", "record", "--attempt", a, "--state", "running", "--observed-at", _ago(2), who=R))
    assert att(project, a)["started_at"] and overdue(project) == []
    ok(rl("run", "record", "--attempt", a, "--state", "running", "--observed-at", _ago(1), who=R))
    assert parse_time(att(project, a)["started_at"]) < parse_time(_ago(1.5))  # not moved again


def test_handled_while_running_does_not_hide_its_end(project, rl):
    flow.dispatched(project, rl)
    a = register(rl, "a", 10)
    ok(rl("run", "record", "--attempt", a, "--state", "running", who=R))
    ok(rl("run", "handled", a, "--note", "still running", who=R))
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", who=R))
    assert "job-ended" in flow.types(project, R)
    with project.read() as tx:
        from smooth_research.tasks import cleanup_waits
        assert any(a in w for w in cleanup_waits(tx, project.project, tx.require("T-0002")))
    ok(rl("run", "handled", a, "--note", "retried instead", who=R))
    assert "job-ended" not in flow.types(project, R)


def test_a_corrected_end_is_news_again(project, rl, tmp_path):
    flow.dispatched(project, rl)
    a = register(rl, "a", 10)
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "failed", "--record-id", "end-1",
          who=R))
    ok(rl("run", "handled", a, "--note", "nothing to import", who=R))
    assert "job-ended" not in flow.types(project, R)
    fix = tmp_path / "fix.json"
    fix.write_text(json.dumps({"attempt_id": a, "execution_state": "running", "correction_of": "end-1",
                               "note": "the scheduler shows it running"}))
    ok(rl("run", "record", "--observation", f"@{fix}", who=R))
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "success", who=R))
    assert "job-ended" in flow.types(project, R)


def test_an_observation_file_keeps_its_source_and_replays_once(project, rl, tmp_path):
    flow.dispatched(project, rl)
    a = register(rl, "a", 10)
    f = tmp_path / "end.observation.json"
    f.write_text(json.dumps({"attempt_id": a, "record_id": f"end-{a}", "source": "pbs", "observed_at": _ago(1),
                             "execution_state": "ended", "outcome": "success"}))
    ok(rl("run", "record", "--observation", f"@{f}", who=R))
    out = ok(rl("run", "record", "--observation", f"@{f}", who=R))
    assert "duplicate" in out
    with project.read() as tx:
        assert tx.require(f"end-{a}", "Observation")["source"] == "pbs"


def test_the_stop_hook_hands_over_a_new_overdue_episode(project, rl, monkeypatch):
    flow.dispatched(project, rl)
    a = register(rl, "a", 10)
    ok(rl("run", "record", "--attempt", a, "--state", "running", "--observed-at", _ago(30), who=R))
    with project.write() as tx:
        tx.create("Session", {"id": tx.next_id("Session"), "name": R, "role": "researcher", "subject": "T-0002",
                              "host": "claude", "entry": "claude:x", "status": "open", "cwd": "."})
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", R)
    raw = json.dumps({"cwd": str(project.project.root), "stop_hook_active": False})
    assert hooks.stop("claude", raw).get("decision") == "block"
    assert hooks.stop("claude", raw) == {}
    ok(rl("run", "handled", a, "--note", "still running", who=R))
    with project.write() as tx:
        tx.update(a, {"expected_end": _ago(1)})
    got = hooks.stop("claude", raw)
    assert got.get("decision") == "block" and a in got["reason"]
    assert sessions  # (imported for the session record's shape)
