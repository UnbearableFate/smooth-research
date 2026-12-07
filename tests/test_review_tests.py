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
    text = " ".join(cards.card("reviewer", "design").split()) + " " + " ".join(cards.SCIENTIST.split())
    assert "counts in the review request" not in text and "write the counts into" not in text
    assert "test records in your pack" in text
    assert tasks.LOG_TAIL <= 400  # the same bound as the output tail a test record keeps


# -- review point 2, round 2 ---------------------------------------------------------------------------------------------


def test_a_log_named_through_a_directory_link_is_the_file_the_file_system_reads(project, rl, monkeypatch):
    """`current -> 001/work`: `current/../job.log` is 001/job.log (the link is followed, then `..`), not ./job.log."""
    flow.designed(project, rl)
    job_mode(project)
    base = project.project.root / "scratch"
    (base / "001" / "work").mkdir(parents=True)
    (base / "001" / "job.log").write_text("2 passed, 579 deselected\n")
    (base / "job.log").write_text("wrong file, what the path names when the link is ignored: 999 passed\n")
    os.symlink("001/work", base / "current")
    monkeypatch.chdir(base)
    att = job(rl, "t1", "current/../job.log")
    monkeypatch.chdir(project.project.root)
    real = os.path.realpath(base / "001" / "job.log")
    with project.read() as tx:
        [record] = [t for t in tx.require("T-0002")["tests"] if t.get("attempt") == att]
    assert record["detail"] == f"job {att}, log {real}" and record["log_state"] == "read"  # the record names that file
    assert "2 passed, 579 deselected" in record["log_tail"] and "999" not in record["log_tail"]  # and it was read
    ok(rl("review", "request", "T-0002", who=S))
    tests = material(rl)
    assert f"test job {att}, log {real}, as it ended when recorded: …2 passed, 579 deselected" in tests
    assert "999 passed" not in tests


def test_a_log_of_only_blanks_is_no_log_and_the_result_is_still_recorded(project, rl):
    flow.designed(project, rl)
    job_mode(project)
    att = job(rl, "t1", "   ")  # no TypeError, no lost result
    with project.read() as tx:
        [record] = [t for t in tx.require("T-0002")["tests"] if t.get("attempt") == att]
    assert record["detail"] == f"job {att}, log not given" and "log_state" not in record and "log_tail" not in record
    ok(rl("review", "request", "T-0002", who=S))
    assert f"test job {att}: no log was given" in material(rl)


def test_the_test_state_text_names_the_time_of_day_not_who_and_when_twice():
    record = {"outcome": "pass", "at": "2026-12-07T11:36:12Z", "by": "scientist-H1"}
    state = tasks.TestState("pass", record, "c" * 40)
    assert state.text() == f"tested pass at 11:36 by scientist-H1 ({'c' * 12})"
    assert state.settled_text() == f"passed at 11:36 by scientist-H1 at {'c' * 12}"


def test_a_local_tests_output_that_looks_like_a_job_detail_is_shown_as_output(project, rl):
    """Only a record with an attempt is a test job's: the one line a local test printed is that test's output."""
    flow.designed(project, rl)
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", "echo 'job ATT-0099-1, log /nowhere/x.log'", who=S))
    ok(rl("task", "test", "T-0002", who=S))
    ok(rl("review", "request", "T-0002", who=S))
    tests = material(rl)
    assert "output: job ATT-0099-1, log /nowhere/x.log" in tests
    assert "test job" not in tests and "not readable when the result was recorded" not in tests


def prep(project, rl, check: str) -> str:
    """The scientist's preparation task T-0002 with done check `check`, one commit, tested; returns the commit."""
    flow.approved(project, rl)
    ok(rl("task", "create", "--kind", "prep", "--title", "p", "--requirement", "r", "--done-check", check, who=S))
    ok(rl("task", "dispatch", "T-0002", who=S))
    wt = flow.worktree(project, "T-0002")
    (wt / "f.txt").write_text("x\n")
    flow.git(wt, "add", "-A")
    flow.git(wt, "commit", "-qm", "work")
    ok(rl("task", "test", "T-0002", who=S))
    return flow.head(project, "T-0002")[:12]


def test_a_preparation_tasks_changed_done_check_is_not_the_command_the_old_pass_counted(project, rl):
    """The design key of a preparation task is always none: the command tells its tests apart at one commit."""
    commit = prep(project, rl, COUNTS)
    ok(rl("task", "set", "T-0002", "--done-check", "echo '581 passed'", who=S))  # the code did not change
    code, out, err = rl("--json", "review", "request", "T-0002", who=S)
    assert code == 0, err
    asked = json.loads(out)
    assert any(f"no test is recorded at {commit}" in w and "another design or command" in w and "none of this design's" in w
               for w in asked["warnings"]), asked["warnings"]
    tests = material(rl)
    assert ": none of this design; what there is follows as background, marked" in tests
    assert "[another command: not the one this review counts] pass:" in tests and "\ntest pass:" not in tests
    with project.read() as tx:
        assert tx.require("RV-0001")["passes"][-1]["command"] == "echo '581 passed'"  # what the pass counts
    ok(rl("task", "test", "T-0002", who=S))  # the new command, run at the same commit
    tests = material(rl)
    assert "test pass: echo '581 passed'" in tests and "output: 581 passed" in tests
    assert "[another command: not the one this review counts] pass: " + COUNTS in tests.replace("\n", " ")


def test_the_pack_goes_by_the_command_the_pass_was_asked_for_and_a_changed_one_moves_the_waiting_review(project, rl):
    commit = prep(project, rl, COUNTS)
    ok(rl("review", "request", "T-0002", who=S))
    assert "test pass: " + COUNTS in material(rl)  # the pass counts COUNTS
    ok(rl("task", "set", "T-0002", "--done-check", "echo '581 passed'", who=S))  # while the review waits
    assert "test pass: " + COUNTS in material(rl)  # still the command the round was asked about
    code, out, err = rl("--json", "review", "request", "T-0002", "--recheck-of", "RV-0001", who=S)
    assert code == 0, err
    asked = json.loads(out)
    assert asked["id"] == "RV-0001" and "already waits" not in asked["summary"]  # the same commit, another command: moved
    assert any(f"no test is recorded at {commit}" in w for w in asked["warnings"])
    with project.read() as tx:
        assert tx.require("RV-0001")["passes"][-1]["command"] == "echo '581 passed'"
    tests = material(rl)
    assert "\ntest pass:" not in tests and "[another command: not the one this review counts]" in tests


def test_a_pass_without_a_command_counts_every_command_as_before(project, rl):
    prep(project, rl, COUNTS)
    ok(rl("review", "request", "T-0002", who=S))
    with project.write() as tx:  # an older pass kept no command
        passes = [{k: v for k, v in p.items() if k != "command"} for p in tx.require("RV-0001")["passes"]]
        tx.update("RV-0001", {"passes": passes})
    ok(rl("task", "set", "T-0002", "--done-check", "echo '581 passed'", who=S))
    assert "test pass: " + COUNTS in material(rl)


def test_a_command_is_shown_as_it_runs_never_with_its_lines_joined(project, rl):
    """A first line that is a comment: joined with the second it would turn the whole into a comment."""
    flow.designed(project, rl)
    command = f"# Run the validation subset\n{COUNTS}"
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", command, who=S))
    ok(rl("task", "test", "T-0002", who=S))  # it ran, and printed the counts
    ok(rl("review", "request", "T-0002", who=S))
    tests = material(rl)
    shown = json.dumps(command)
    assert shown in tests and f"test pass: {shown}" in tests  # quoted, the line break an escape: copyable as it is
    assert "# Run the validation subset echo" not in tests and "output: 2 passed, 579 deselected in 0.41s" in tests
    assert tasks.command_text("echo ok", 100) == "echo ok" and tasks.command_text("a  b\tc", 100) == "a  b\tc"  # as it is
    long = tasks.command_text("echo " + "x" * 300, 50, "rl show T-0002")
    assert long.startswith("echo xxxx") and "(+" in long and long.endswith("; rl show T-0002)")
    multi = tasks.command_text("cd a\n" + "y" * 200, 40, "rl show T-0002")
    assert multi.startswith('"cd a\\n') and "(+" in multi  # a long one that spans lines is quoted, then cut with the mark


# -- review point 2, round 3 ---------------------------------------------------------------------------------------------


def test_a_log_is_resolved_once_and_the_record_names_the_file_it_was_read_from(project, rl, monkeypatch, tmp_path):
    """A link swapped between two resolutions gave the path of one job and the text of the next: one resolution now."""
    flow.designed(project, rl)
    job_mode(project)
    base = project.project.root / "scratch"
    for n in (1, 2):
        (base / f"00{n}").mkdir(parents=True)
        (base / f"00{n}" / "job.log").write_text(f"00{n} results\n")
    os.symlink("001", base / "current")
    monkeypatch.chdir(base)
    real = tasks.absolute_log
    calls = []

    def swapping(log):  # the next job replaces the link right after the path was resolved
        calls.append(log)
        found = real(log)
        if len(calls) == 1:
            os.unlink(base / "current")
            os.symlink("002", base / "current")
        return found
    monkeypatch.setattr(tasks, "absolute_log", swapping)
    att = job(rl, "t1", "current/job.log")
    assert calls == ["current/job.log"]  # one resolution of the argument
    monkeypatch.chdir(project.project.root)
    with project.read() as tx:
        [record] = [t for t in tx.require("T-0002")["tests"] if t.get("attempt") == att]
    stored = record["detail"].split(", log ")[1]
    assert stored == os.path.realpath(base / "001" / "job.log")
    assert record["log_state"] == "read" and "001 results" in record["log_tail"] and "002" not in record["log_tail"]


def test_a_log_whose_directory_is_missing_before_a_dotdot_is_not_the_neighbours_file(project, rl, monkeypatch):
    """`002/missing/../job.log` cannot be opened; the default `realpath` would have made it 002/job.log."""
    flow.designed(project, rl)
    job_mode(project)
    base = project.project.root / "scratch"
    (base / "002").mkdir(parents=True)
    (base / "002" / "job.log").write_text("002 results\n")
    monkeypatch.chdir(base)
    att = job(rl, "t1", "002/missing/../job.log")  # the result is recorded all the same
    monkeypatch.chdir(project.project.root)
    with project.read() as tx:
        [record] = [t for t in tx.require("T-0002")["tests"] if t.get("attempt") == att]
    assert record["detail"] == f"job {att}, log {base}/002/missing/../job.log"  # as written, from the working directory
    assert record["log_state"] == "unreadable" and "log_tail" not in record  # not 002's text
    ok(rl("review", "request", "T-0002", who=S))
    assert f"log {base}/002/missing/../job.log: not readable when the result was recorded" in material(rl)
    assert tasks.absolute_log("   ") is None and tasks.absolute_log(None) is None


def test_a_review_asked_after_a_changed_design_counts_the_command_of_that_design_not_the_last_dispatchs(project, rl):
    """Dispatched at revision 1, the tests changed to a new command, the review asked, the task dispatched again at the same
    commit and tested: the waiting review counts that test (it was listed as of another command before)."""
    flow.dispatched(project, rl)
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", "echo VALIDATE_V2", "--reason", "validate the new subset", who=S))
    ok(rl("review", "request", "T-0002", who=S))
    with project.read() as tx:
        asked = tx.require("RV-0002")["passes"][-1]
    assert asked["command"] == "echo VALIDATE_V2" and asked["design_snapshot"]["semantic_tests"] == "echo VALIDATE_V2"
    ok(rl("task", "dispatch", "T-0002", "--note", "again, the same commit", who=S))  # sealed at revision 2
    ok(rl("task", "test", "T-0002", who=S))  # ran the new command
    tests = material(rl, who="reviewer-RV-0002")
    assert "semantic tests: echo VALIDATE_V2" in tests
    assert "test pass: echo VALIDATE_V2" in tests and "another command" not in tests


# -- the final recheck -------------------------------------------------------------------------------------------------


def test_a_log_that_did_not_resolve_is_never_opened_even_when_its_name_names_another_job_by_then(project, rl, monkeypatch):
    """`current` points to a 003 that is not there at resolution; by the time the log would be read it points to 002, which
    has a log. The record keeps the path as written and is unreadable: no text of the other job."""
    flow.designed(project, rl)
    job_mode(project)
    base = project.project.root / "scratch"
    (base / "002").mkdir(parents=True)
    (base / "002" / "job.log").write_text("002 results\n")
    os.symlink("003", base / "current")  # dangling: strict resolution fails
    monkeypatch.chdir(base)
    real = tasks.source_check

    def swapping(*args, **kwargs):  # a call that comes between the resolution and the sampling
        if (base / "current").is_symlink() and os.readlink(base / "current") == "003":
            os.unlink(base / "current")
            os.symlink("002", base / "current")
        return real(*args, **kwargs)
    monkeypatch.setattr(tasks, "source_check", swapping)
    att = job(rl, "t1", "current/job.log")
    assert os.readlink(base / "current") == "002"  # the swap happened
    monkeypatch.chdir(project.project.root)
    with project.read() as tx:
        [record] = [t for t in tx.require("T-0002")["tests"] if t.get("attempt") == att]
    assert record["detail"] == f"job {att}, log {base}/current/job.log"  # as written, from the working directory
    assert record["log_state"] == "unreadable" and "log_tail" not in record and record["outcome"] == "pass"
    ok(rl("review", "request", "T-0002", who=S))
    assert "002 results" not in material(rl) and "not readable when the result was recorded" in material(rl)


def test_a_preparation_task_that_names_an_experiment_is_counted_by_its_done_check_not_the_experiments_tests(project, rl):
    """T-0003 is a preparation task with --experiment E-0001: its tests are recorded under its done check and no design key.
    The review counted the experiment's command, so a changed done check at one commit did not move the waiting review."""
    flow.designed(project, rl)  # T-0002 executes E-0001: `cd src/avg && python3 test_sim.py`
    ok(rl("task", "create", "--kind", "prep", "--title", "p", "--requirement", "r", "--done-check", "echo PREP_DONE",
          "--experiment", "E-0001", who=S))
    wt = flow.worktree(project, "T-0003")
    (wt / "f.txt").write_text("x\n")
    flow.git(wt, "add", "-A")
    flow.git(wt, "commit", "-qm", "work")
    ok(rl("task", "test", "T-0003", who=S))  # ran `echo PREP_DONE`
    code, out, err = rl("--json", "review", "request", "T-0003", who=S)
    assert code == 0, err
    assert not [w for w in json.loads(out)["warnings"] if "no test is recorded" in w]  # its own test counts
    with project.read() as tx:
        asked = tx.require("RV-0001")["passes"][-1]
    assert asked["command"] == "echo PREP_DONE" and "design" not in asked  # the done check, and no design key
    assert asked["design_snapshot"]["id"] == "E-0001"  # the experiment is still what the reviewer reads
    tests = material(rl, who="reviewer-RV-0001")
    assert "test pass: echo PREP_DONE" in tests and "another command" not in tests
    ok(rl("task", "set", "T-0003", "--done-check", "echo PREP_DONE_V2", who=S))  # the code did not change
    code, out, err = rl("--json", "review", "request", "T-0003", "--recheck-of", "RV-0001", who=S)
    assert code == 0, err
    asked = json.loads(out)
    assert "already waits" not in asked["summary"] and any("no test is recorded" in w for w in asked["warnings"])
    with project.read() as tx:
        assert tx.require("RV-0001")["passes"][-1]["command"] == "echo PREP_DONE_V2"  # moved to the new done check
    ok(rl("task", "test", "T-0003", who=S))
    tests = material(rl, who="reviewer-RV-0001")
    assert "test pass: echo PREP_DONE_V2" in tests
