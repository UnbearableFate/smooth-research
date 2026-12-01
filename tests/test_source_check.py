"""What an experiment's wrapper checks (design 12-01, E1): the code at its start, not at its end; a test job's at both."""

from __future__ import annotations

import json

import flow
from flow import ok
from test_impl_review_fixes import _evidence_attempt

from smooth_research import compute, tasks


def results_of(project, attempt) -> list[dict]:
    with project.read() as tx:
        return tx.all("Result", attempt_id=attempt)


def test_a_commit_made_while_an_experiment_runs_does_not_take_its_result_out(project, rl):
    flow.dispatched(project, rl)
    a, manifest = _evidence_attempt(project, rl, "r1")
    run_dir = project.project.root / "research" / "artifacts" / a
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.start").write_text("ok\n")  # the checkout was the registered commit when it began
    # (no end file: an experiment's wrapper writes none; the researcher committed meanwhile)
    out = ok(rl("run", "import-result", "--attempt", a, "--request-id", "i1", "--manifest", manifest.read_text(),
                who="researcher-T-0002"))
    [res] = results_of(project, a)
    assert res["usable"] and not res.get("mismatches")
    assert "could not be read" not in out and "unverified" not in out


def test_tracked_files_changed_when_the_experiment_started_are_a_mismatch(project, rl):
    flow.dispatched(project, rl)
    a, manifest = _evidence_attempt(project, rl, "r1")
    run_dir = project.project.root / "research" / "artifacts" / a
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.start").write_text("mismatch: uncommitted changes\n")
    ok(rl("run", "import-result", "--attempt", a, "--request-id", "i1", "--manifest", manifest.read_text(),
          who="researcher-T-0002"))
    [res] = results_of(project, a)
    assert not res["usable"] and [m["field"] for m in res["mismatches"]] == ["source"]


def test_an_end_file_an_older_wrapper_left_for_an_experiment_still_counts(project, rl):
    flow.dispatched(project, rl)
    a, manifest = _evidence_attempt(project, rl, "r1")
    run_dir = project.project.root / "research" / "artifacts" / a
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.start").write_text("ok\n")
    (run_dir / "source_check.end").write_text("mismatch: uncommitted changes\n")  # recorded by an earlier build
    ok(rl("run", "import-result", "--attempt", a, "--request-id", "i1", "--manifest", manifest.read_text(),
          who="researcher-T-0002"))
    [res] = results_of(project, a)
    assert not res["usable"]


def test_a_test_job_is_checked_at_both_ends_and_an_experiment_at_its_start(project, tmp_path):
    att = {"id": "ATT-0001-1", "resource": {"layout": "checkout", "run_dir": str(tmp_path)}}
    (tmp_path / "source_check.start").write_text("ok\n")
    assert tasks.source_check(att, project.project.root) == "unverified"  # a test job: the end is missing
    assert tasks.source_check(att, project.project.root, ("start",)) == "ok"  # an experiment: not asked for
    (tmp_path / "source_check.end").write_text("ok\n")
    assert tasks.source_check(att, project.project.root) == "ok"
    res = compute.resource(project.project, None)
    where = {"layout": "checkout", "checkout": "/c", "project": "/c", "run_dir": "/c/run"}
    test_job = compute.job_wrapper(res, "ATT-1", where, "a" * 40, None, "local-shell", tests=True)
    experiment = compute.job_wrapper(res, "ATT-1", where, "a" * 40, None, "local-shell")
    assert "source_check.start" in test_job and "source_check.end" in test_job
    assert "source_check.start" in experiment and "source_check.end" not in experiment
