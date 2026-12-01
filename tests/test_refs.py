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
