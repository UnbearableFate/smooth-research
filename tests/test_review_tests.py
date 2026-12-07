"""The review request carries the test records (design 2026-12-07, 5): the reviewer's pack lists the test records at the
commit actually under review, in full for the design under review and as marked background for the rest; a request
without one of this design warns and refuses nothing; a test job's log is kept as it was when its result was recorded."""

import json
import os

import flow
import yaml
from flow import ok

from smooth_research import tasks

S, R, RV = "scientist-H1", "researcher-T-0002", "reviewer-RV-0001"
COUNTS = "echo '2 passed, 579 deselected in 0.41s'"
OF_THIS = "(the commit under review), of this design:"


def material(rl, who=RV) -> str:
    return ok(rl("pack", who=who)).split("## Material")[1].split("\n## ")[0]


def job_mode(project) -> None:
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config.setdefault("compute", {})["tests"] = "job"
    path.write_text(yaml.safe_dump(config, sort_keys=False))


def job(rl, request: str, log: str | None, who: str = S) -> str:
    att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", request, "--purpose",
                           "design-test", "--minutes", "5", who=who)))["attempt"]
    ok(rl("task", "test", "T-0002", "--record", "pass", "--attempt", att, *(["--log", log] if log else []), who=who))
    return att


def test_a_test_that_ran_2_of_581_is_visible_to_the_reviewer_and_in_the_request_output(project, rl):
    flow.designed(project, rl)
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", COUNTS, who=S))
    ok(rl("task", "test", "T-0002", who=S))  # the run records what it printed
    code, out, err = rl("--json", "review", "request", "T-0002", who=S)
    assert code == 0, err
    asked = json.loads(out)
    assert not [w for w in asked["warnings"] if "no test is recorded" in w]
    assert "the reviewer will see these test records at" in asked["summary"] and "2 passed, 579 deselected" in asked["summary"]
    tests = material(rl)
    head = flow.head(project, "T-0002")[:12]
    assert f"tests recorded at {head} {OF_THIS}" in tests
    assert f"test pass: {COUNTS}" in tests and "output: 2 passed, 579 deselected in 0.41s" in tests
    assert "scientist-H1, " in tests  # who recorded it, and when


def test_a_request_without_a_test_record_at_its_commit_warns_and_goes_on(project, rl):
    flow.designed(project, rl)
    wt = flow.worktree(project, "T-0002")
    (wt / "note.txt").write_text("a later commit, no test run at it\n")
    flow.git(wt, "add", "-A")
    flow.git(wt, "commit", "-qm", "note")
    code, out, err = rl("--json", "review", "request", "T-0002", who=S)
    assert code == 0, err  # warned, not refused
    asked = json.loads(out)
    head = flow.head(project, "T-0002")[:12]
    assert any(f"no test is recorded at {head}: the reviewer will see none" in w and "rl task test T-0002" in w
               for w in asked["warnings"])
    assert "the reviewer will see these test records" not in asked["summary"]
    assert f"tests recorded at {head}: none" in material(rl)
    ok(rl("task", "test", "T-0002", who=S))  # the pack reads the records: a test recorded now is seen
    assert f"tests recorded at {head} {OF_THIS}" in material(rl)


def test_the_same_commit_with_another_design_lists_the_old_record_as_marked_background(project, rl):
    flow.designed(project, rl)  # a test of the first design at the design commit
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", COUNTS, who=S))  # the design changes; the commit does not
    code, out, err = rl("--json", "review", "request", "T-0002", who=S)
    assert code == 0, err
    asked = json.loads(out)
    # said as it is: nothing of this design, though a record of another one exists (not "none at all")
    assert any("no test is recorded" in w and "for this design" in w and "1 record of another design" in w
               and "none of this design's" in w for w in asked["warnings"])
    assert "the reviewer will see these test records" in asked["summary"]  # and the request lists what there is
    tests = material(rl)
    assert ": none of this design; what there is follows as background, marked" in tests
    assert "[another design, E-0001@1#" in tests and "test pass:" not in tests  # nothing is passed off as current
    ok(rl("task", "test", "T-0002", who=S))
    tests = material(rl)
    assert tests.index(f"test pass: {COUNTS}") < tests.index("[another design, E-0001@1#")  # this design's first, whole


def test_when_the_commit_moves_while_the_review_waits_the_pack_shows_the_tests_of_the_commit_reviewed(project, rl):
    flow.designed(project, rl)
    ok(rl("review", "request", "T-0002", who=S))
    first = flow.head(project, "T-0002")[:12]
    assert f"tests recorded at {first} {OF_THIS}" in material(rl)
    wt = flow.worktree(project, "T-0002")
    (wt / "note.txt").write_text("fixed while the review waits\n")
    flow.git(wt, "add", "-A")
    flow.git(wt, "commit", "-qm", "fix")
    second = flow.head(project, "T-0002")[:12]
    assert second != first
    code, out, err = rl("--json", "review", "request", "T-0002", "--recheck-of", "RV-0001", who=S)  # moves the waiting review
    assert code == 0 and any(f"no test is recorded at {second}" in w for w in json.loads(out)["warnings"]), err
    tests = material(rl)
    assert f"tests recorded at {second}: none" in tests and first not in tests  # the first commit's test is not shown
    ok(rl("task", "test", "T-0002", who=S))
    tests = material(rl)
    assert f"tests recorded at {second} {OF_THIS}" in tests and tests.count("test pass:") == 1


def test_the_latest_two_records_are_whole_and_older_ones_a_line_each(project, rl):
    flow.designed(project, rl)  # one record, then three more at the same commit and design
    for _ in range(3):
        ok(rl("task", "test", "T-0002", who=S))
    ok(rl("review", "request", "T-0002", who=S))
    tests = material(rl)
    assert tests.count("\ntest pass:") == 2 and tests.count("\n  pass:") == 2


def test_a_record_without_a_design_key_is_unknown_not_current(project, rl):
    """An older record (commit, command, outcome, at, by, detail) names no design: the dispatch's own rule does not count
    it for a design either, so the pack and the request say it is not known to be of this one."""
    flow.designed(project, rl)
    with project.write() as tx:
        task = tx.require("T-0002")
        old = [{k: t[k] for k in ("commit", "command", "outcome", "at", "by", "detail")} for t in task["tests"]]
        tx.update("T-0002", {"tests": old})
    code, out, err = rl("--json", "review", "request", "T-0002", who=S)
    assert code == 0, err
    asked = json.loads(out)
    assert any("no test is recorded" in w and "for this design" in w and "no design recorded" in w
               for w in asked["warnings"])
    tests = material(rl)
    assert "[no design recorded: an older record] pass:" in tests and "test pass:" not in tests
    assert ": none of this design; what there is follows as background, marked" in tests


def test_another_designs_records_do_not_push_the_design_under_review_out_of_the_full_slots(project, rl):
    flow.designed(project, rl)
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", COUNTS, who=S))  # design A: the one that was tested
    ok(rl("task", "test", "T-0002", who=S))
    ok(rl("review", "request", "T-0002", who=S))  # the review stays at design A
    long = "echo B1 # " + "a long command that goes on and on " * 12
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", long, who=S))  # design B, at the same commit
    ok(rl("task", "test", "T-0002", who=S))
    ok(rl("task", "test", "T-0002", who=S))
    tests = material(rl)
    assert f"test pass: {COUNTS}" in tests and "output: 2 passed, 579 deselected in 0.41s" in tests  # A, whole
    assert tests.count("[another design, E-0001@") == 3  # the first design's record and B's two: background, marked
    marked = [x for x in tests.splitlines() if "[another design" in x]
    assert all(x.startswith("  [another design, E-0001@") for x in marked)  # the marker leads, whatever is cut after it
    assert any("(+" in x and "characters" in x for x in marked)  # the long command was cut, with a mark


def test_a_test_job_shows_the_end_of_its_log_as_it_was_recorded_and_where_it_is_when_not(project, rl, tmp_path):
    flow.designed(project, rl)
    job_mode(project)
    log = tmp_path / "test-job.log"
    log.write_text("collecting ...\n" + "\n".join(f"step {n}" for n in range(20)) + "\n581 collected, 2 ran, 579 deselected\n")
    job(rl, "t1", str(log))
    gone = job(rl, "t2", str(tmp_path / "nowhere.log"))
    unnamed = job(rl, "t3", None)
    ok(rl("review", "request", "T-0002", who=S))
    tests = material(rl)
    assert tests.count("\ntest ") == 2  # the latest two are whole, the older ones a line each
    assert f"test job {unnamed}: no log was given" in tests
    assert f"test job {gone}, log {tmp_path / 'nowhere.log'}: not readable when the result was recorded" in tests
    readable = job(rl, "t4", str(log))  # the pack reads the records: a newer job is seen at once
    tests = material(rl)
    assert f"test job {readable}, log {log}, as it ended when recorded: …" in tests
    assert "581 collected, 2 ran, 579 deselected" in tests and "step 0" not in tests  # only the end of the log
    log.write_text("another run wrote this later\n")  # the end of the log is kept as it was when the result was recorded
    assert "581 collected, 2 ran" in material(rl) and "another run wrote" not in material(rl)
    with project.write() as tx:  # an older record kept nothing: its log is read as it is now, and the pack says so
        task = tx.require("T-0002")
        tx.update("T-0002", {"tests": [{k: v for k, v in t.items() if k not in ("log_tail", "log_state")}
                                       for t in task["tests"]]})
    assert (f"test job {readable}, log {log} (not kept when the result was recorded; read now): …another run wrote "
            "this later") in material(rl)


def test_a_relative_log_is_the_callers_file_not_the_projects(project, rl, monkeypatch):
    """The same name in the worktree and in the project's directory: the one the caller named, from where it stood."""
    flow.designed(project, rl)
    job_mode(project)
    wt = flow.worktree(project, "T-0002")
    (wt / "job.log").write_text("2 passed, 579 deselected\n")
    (project.project.root / "job.log").write_text("wrong file from project root: 999 passed\n")
    monkeypatch.chdir(wt)
    att = job(rl, "t1", "job.log")
    monkeypatch.chdir(project.project.root)
    ok(rl("review", "request", "T-0002", who=S))
    tests = material(rl)
    assert f"test job {att}, log {wt}/job.log, as it ended when recorded: …2 passed, 579 deselected" in tests
    assert "999 passed" not in tests
    with project.read() as tx:
        [record] = [t for t in tx.require("T-0002")["tests"] if t.get("attempt") == att]
    assert record["detail"] == f"job {att}, log {os.path.join(wt, 'job.log')}" and record["log_state"] == "read"


def test_a_log_empty_or_absent_when_recorded_stays_so_whatever_is_written_later(project, rl, tmp_path):
    flow.designed(project, rl)
    job_mode(project)
    log = tmp_path / "empty.log"
    log.write_text("")
    att = job(rl, "t1", str(log))
    absent = tmp_path / "later.log"
    other = job(rl, "t2", str(absent))  # not there yet
    log.write_text("777 passed\n")  # another job writes the same files afterwards
    absent.write_text("888 passed\n")
    ok(rl("review", "request", "T-0002", who=S))
    tests = material(rl)
    assert f"test job {att}, log {log}: the log was empty when the result was recorded" in tests
    assert f"test job {other}, log {absent}: not readable when the result was recorded" in tests
    assert "777 passed" not in tests and "888 passed" not in tests
    with project.read() as tx:
        states = {t["attempt"]: t["log_state"] for t in tx.require("T-0002")["tests"] if t.get("attempt")}
    assert states == {att: "empty", other: "unreadable"}


def test_the_reviewer_is_not_asked_to_check_counts_written_in_the_request():
    from smooth_research import cards
    text = " ".join(cards.REVIEWER.split()) + " " + " ".join(cards.SCIENTIST.split())
    assert "counts in the review request" not in text and "write the counts into" not in text
    assert "test records in your pack" in text
    assert tasks.LOG_TAIL <= 400  # the same bound as the output tail a test record keeps
