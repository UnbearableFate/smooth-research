"""Locators of records (design 12-01, F8): every form of a reference to a record that exists is accepted and saved as
the id; one that does not exist is refused with what is missing; what is saved is what is expanded."""

from __future__ import annotations

import flow
import pytest
from flow import ok

from smooth_research import refs
from smooth_research.util import RLError


def build(project, rl):
    flow.dispatched(project, rl)  # H-0001 (H1), E-0001 (EH1/1), T-0002, ATT-0001-1 after a run, DOC-0001 ...
    flow.run_arm(project, rl, "single")


def check(project, *given):
    with project.read() as tx:
        return refs.check(tx, project.project, list(given))


def test_every_form_of_an_existing_record_is_accepted_and_saved_as_its_id(project, rl):
    build(project, rl)
    with project.read() as tx:
        doc = tx.all("Document")[0]["id"]
    assert check(project, "ATT-0001-1", f"{doc}@1", doc, "H1", "EH1/1", "H1@1", "H-0001", "T-0002") == [
        "ATT-0001-1", f"{doc}@1", doc, "H-0001", "E-0001", "H-0001@1", "H-0001", "T-0002"]
    # a finding of a review round, by the same normalising
    c1 = flow.head(project, "T-0002")
    ok(rl("review", "request", "T-0002", who="scientist-H1"))  # RV-0001 passed in the flow: this is a second round
    ok(rl("review", "answer", "RV-0002", "--verdict", "fail", "--at", c1[:12], "--findings",
          '[{"category": "method", "severity": "medium", "text": "x"}]', who="reviewer-RV-0002"))
    assert check(project, "RV-0002#F1") == ["RV-0002#F1"]


@pytest.mark.parametrize("ref, said", [
    ("ATT-0001-9", "no such record"), ("DOC-0001@9", "has no revision 9"), ("DOC-0099@1", "no such record"),
    ("H9", "no hypothesis is labelled H9"), ("EH1/9", "no experiment is labelled EH1/9"),
    ("H-0001@5", "has no revision 5"), ("H1@0", "has no revision 0"), ("RV-0001#F9", "has no finding F9"),
    ("T-0042#F1", "no such record"), ("nonsense", "not a locator")])
def test_a_reference_that_does_not_resolve_is_refused_with_what_is_missing(project, rl, ref, said):
    build(project, rl)
    with pytest.raises(RLError) as exc:
        check(project, ref)
    assert said in exc.value.message and ref in exc.value.message


def test_a_finding_that_is_not_there_is_refused_and_what_is_saved_expands(project, rl):
    build(project, rl)
    c1 = flow.head(project, "T-0002")
    ok(rl("review", "request", "T-0002", who="scientist-H1"))
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", c1[:12], who="reviewer-RV-0002"))
    with pytest.raises(RLError) as exc:
        check(project, "RV-0002#F3")
    assert "RV-0002 has no finding F3" in exc.value.message
    saved = check(project, "ATT-0001-1", "H1", "DOC-0001@1")
    with project.read() as tx:
        lines = refs.expand(tx, project.project, saved)
    assert len(lines) == 3 and "ATT-0001-1" in lines[0] and "H-0001" in lines[1]
    assert "revision 1" in lines[2] and "gone" not in " ".join(lines)


def test_a_registered_output_is_a_reference_whatever_its_name_looks_like(project, rl):
    """A time with colons in a file name reads as <commit>:<path>, a directory called H42 or T-0003 as a record: neither
    is, when a delivery registered it. A name a record could have is saved as a path, so that it stays the file when a
    task or a hypothesis of that name comes to exist (review point 3, second and third round)."""
    from conftest import git
    flow.dispatched(project, rl)
    flow.run_arm(project, rl, "single")
    wt = flow.worktree(project, "T-0002")
    (wt / "metrics").mkdir()
    (wt / "metrics" / "2026-12-01T10:30:00.csv").write_text("a,1\n")
    for name in ("H42", "T-0003", "SAMPLE-0042"):
        (wt / name).mkdir()
        (wt / name / "notes.txt").write_text("n\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "results")
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "c", "--limitations", "l", "--outputs",
          "metrics/2026-12-01T10:30:00.csv,H42,T-0003,SAMPLE-0042", who="researcher-T-0002"))
    names = ["metrics/2026-12-01T10:30:00.csv", "H42", "T-0003", "SAMPLE-0042"]
    with project.read() as tx:
        saved = refs.check(tx, project.project, names)
        assert saved == ["metrics/2026-12-01T10:30:00.csv", "./H42", "./T-0003", "./SAMPLE-0042"]
        assert refs.check(tx, project.project, saved) == saved  # what is saved is accepted again
        assert all("registered output" in line for line in refs.expand(tx, project.project, saved))
    assert "registered output" in ok(rl("refs", "metrics/2026-12-01T10:30:00.csv"))
    assert "registered output" in ok(rl("refs", "SAMPLE-0042"))
    # a task of that name comes to exist after the reference was saved: the saved one is still the directory
    ok(rl("task", "create", "--kind", "prep", "--title", "Calibrate new instrument", "--requirement", "r",
          "--done-check", "true", who="coordinator"))
    with project.read() as tx:
        assert tx.require("T-0003")["title"] == "Calibrate new instrument"
        lines = refs.expand(tx, project.project, saved)
        assert "registered output" in lines[2] and "Calibrate" not in " ".join(lines)
        assert "Calibrate" in refs.expand(tx, project.project, refs.check(tx, project.project, ["T-0003"]))[0]  # a record is a record
    with pytest.raises(RLError):  # a name nothing registered stays what it was: no such hypothesis
        with project.read() as tx:
            refs.check(tx, project.project, ["H43"])
    with project.read() as tx:
        assert refs.check(tx, project.project, ["T-0002"]) == ["T-0002"]


def test_an_output_registered_anywhere_in_the_project_is_a_reference_and_the_outputs_are_read_once(project, rl):
    from conftest import git
    flow.dispatched(project, rl)
    flow.run_arm(project, rl, "single")
    wt = flow.worktree(project, "T-0002")
    git(wt, "add", "research/work/T-0002")
    git(wt, "commit", "-qm", "results")
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "c", "--limitations", "l", "--outputs",
          "src/avg/sim.py,research/work/T-0002/single-0.json", who="researcher-T-0002"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "again", "--limitations", "l", "--outputs",
          "research/work/T-0002/single-0.json", who="researcher-T-0002"))  # the second does not list the code any more
    with project.read() as tx:
        assert refs.check(tx, project.project, ["src/avg/sim.py"]) == ["src/avg/sim.py"]  # the first delivery's
        assert "registered output" in refs.expand(tx, project.project, ["src/avg/sim.py"])[0]
    assert "registered output" in ok(rl("refs", "src/avg/sim.py"))
    with pytest.raises(RLError):
        with project.read() as tx:
            refs.check(tx, project.project, ["src/avg/never_registered.py"])
    # many references, one reading of the tasks' outputs
    from smooth_research import store as store_module
    counted, real = [], store_module.Tx.all

    def counting(self, label, **equals):
        if label == "Task":
            counted.append(1)
        return real(self, label, **equals)
    store_module.Tx.all = counting
    try:
        with project.read() as tx:
            many = ["src/avg/sim.py", "research/work/T-0002/single-0.json"] * 20
            refs.check(tx, project.project, many)
            refs.expand(tx, project.project, many)
    finally:
        store_module.Tx.all = real
    assert len(counted) == 1
