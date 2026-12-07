"""The review request carries the test records (design 2026-12-07, 5): the reviewer's pack lists the test records at the
commit actually under review (result, command, who and when, the output tail, a test job's log end), a request without
one warns and refuses nothing, and the reviewer no longer checks hand-written counts."""

import json

import flow
import yaml
from flow import ok

from smooth_research import tasks

S, R, RV = "scientist-H1", "researcher-T-0002", "reviewer-RV-0001"
COUNTS = "echo '2 passed, 579 deselected in 0.41s'"


def material(rl, who=RV) -> str:
    return ok(rl("pack", who=who)).split("## Material")[1].split("\n## ")[0]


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
    assert f"tests recorded at {head} (the commit under review):" in tests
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
    assert f"tests recorded at {head} (the commit under review):" in material(rl)


def test_the_same_commit_with_another_design_shows_the_old_record_as_another_design(project, rl):
    flow.designed(project, rl)  # a test of the first design at the design commit
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", COUNTS, who=S))  # the design changes; the commit does not
    code, out, err = rl("--json", "review", "request", "T-0002", who=S)
    assert code == 0, err
    assert any("no test is recorded" in w and "for this design" in w for w in json.loads(out)["warnings"])
    tests = material(rl)
    assert "a test of another design" in tests and "not of the one under review" in tests
    ok(rl("task", "test", "T-0002", who=S))
    tests = material(rl)
    first = tests.index(f"test pass: {COUNTS}")  # the record of the design under review comes first, whole
    assert first < tests.index("a test of another design")


def test_when_the_commit_moves_while_the_review_waits_the_pack_shows_the_tests_of_the_commit_reviewed(project, rl):
    flow.designed(project, rl)
    ok(rl("review", "request", "T-0002", who=S))
    first = flow.head(project, "T-0002")[:12]
    assert f"tests recorded at {first} (the commit under review):" in material(rl)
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
    assert f"tests recorded at {second} (the commit under review):" in tests and tests.count("test pass:") == 1


def test_the_latest_two_records_are_whole_and_older_ones_a_line_each(project, rl):
    flow.designed(project, rl)  # one record, then three more at the same commit
    for _ in range(3):
        ok(rl("task", "test", "T-0002", who=S))
    ok(rl("review", "request", "T-0002", who=S))
    tests = material(rl)
    assert tests.count("\ntest pass:") == 2 and tests.count("\n  pass:") == 2


def test_a_test_job_shows_the_end_of_its_log_when_the_file_is_readable_and_where_it_is_when_not(project, rl, tmp_path):
    flow.designed(project, rl)
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config.setdefault("compute", {})["tests"] = "job"
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    log = tmp_path / "test-job.log"
    log.write_text("collecting ...\n" + "\n".join(f"step {n}" for n in range(20)) + "\n581 collected, 2 ran, 579 deselected\n")

    def job(request: str, logged: str | None) -> str:
        att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", request, "--purpose",
                               "design-test", "--minutes", "5", who=S)))["attempt"]
        ok(rl("task", "test", "T-0002", "--record", "pass", "--attempt", att, *(["--log", logged] if logged else []),
              who=S))
        return att
    job("t1", str(log))
    gone = job("t2", str(tmp_path / "nowhere.log"))
    unnamed = job("t3", None)
    ok(rl("review", "request", "T-0002", who=S))
    tests = material(rl)
    assert tests.count("\ntest ") == 2  # the latest two are whole, the older ones a line each
    assert f"test job {unnamed}: no log was given" in tests
    assert f"test job {gone}, log {tmp_path / 'nowhere.log'} (not readable here: look at it where it is" in tests
    readable = job("t4", str(log))  # the pack reads the records: a newer job is seen at once
    tests = material(rl)
    assert f"test job {readable}, log {log}: …" in tests and "581 collected, 2 ran, 579 deselected" in tests
    assert "step 0" not in tests  # only the end of the log
    log.write_text("another run wrote this later\n")  # the end of the log is kept as it was when the result was recorded
    assert f"test job {readable}, log {log}: …" in material(rl) and "another run wrote" not in material(rl)
    with project.write() as tx:  # an older record has none kept: its log is read as it is now, and the pack says so
        task = tx.require("T-0002")
        tx.update("T-0002", {"tests": [{k: v for k, v in t.items() if k != "log_tail"} for t in task["tests"]]})
    assert f"test job {readable}, log {log} (read now): …another run wrote this later" in material(rl)


def test_the_reviewer_is_not_asked_to_check_counts_written_in_the_request():
    from smooth_research import cards
    text = " ".join(cards.REVIEWER.split()) + " " + " ".join(cards.SCIENTIST.split())
    assert "counts in the review request" not in text and "write the counts into" not in text
    assert "test records in your pack" in text
    assert tasks.LOG_TAIL <= 400  # the same bound as the output tail a test record keeps
