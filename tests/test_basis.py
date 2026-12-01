"""What a decision rests on that no longer holds is read from the records when asked (design 12-01, F1): rl show, the
output of what broke it, the conclusion reviewer's pack and finalize all use one query, and it goes away when the
basis is corrected."""

from __future__ import annotations

import json

import flow
from flow import ok

from smooth_research import research

S = "scientist-H1"
R = "researcher-T-0002"


def concluded_draft(project, rl):
    """EV-0001 from two results of T-0002, the scientist's draft verdict D-0003 on it (not final yet)."""
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated both arms", "--means", "averaging helps here", who=S))
    with project.read() as tx:
        return tx.require("D-0003")


def test_a_retracted_evidence_is_shown_on_what_rests_on_it_and_goes_away_when_it_is_corrected(project, rl):
    concluded_draft(project, rl)
    ok(rl("decide", "--final", "D-0003", who=S))  # the verdict is final: the hypothesis rests on EV-0001 too
    out = ok(rl("evidence", "set", "EV-0001", "--validity", "invalid", "--reason", "the seed was reused", who=R))
    assert "re-check" in out and "D-0003" in out and "H-0001" in out
    with project.read() as tx:
        assert not tx.require("D-0003").get("needs_recheck") and not tx.require("H-0001").get("needs_recheck")
    for rid in ("D-0003", "H-0001"):
        assert "rests on what no longer holds (read now): EV-0001 is invalid: the seed was reused" in ok(rl("show", rid))
    ok(rl("evidence", "set", "EV-0001", "--validity", "valid", "--reason", "rerun with fresh seeds", who=R))
    for rid in ("D-0003", "H-0001"):
        assert "no longer holds" not in ok(rl("show", rid))  # corrected: nothing stale stays on the record


def test_a_rejected_result_reaches_the_evidence_the_decision_and_the_hypothesis(project, rl):
    concluded_draft(project, rl)
    ok(rl("decide", "--final", "D-0003", who=S))
    with project.read() as tx:
        res = tx.out("EV-0001", "from_result")[0]["id"]
    ok(rl("run", "reject-result", res, "--reason", "wrong config", who=R))
    with project.read() as tx:
        for rid in ("EV-0001", "D-0003", "H-0001"):
            assert research.broken_basis(tx, tx.require(rid)) == [f"{res} was rejected: wrong config"] \
                or any(res in x for x in research.broken_basis(tx, tx.require(rid)))


def test_the_conclusion_reviewer_is_told_and_finalize_flags_and_goes_on(project, rl):
    concluded_draft(project, rl)
    ok(rl("review", "request", "D-0003", who=S))  # RV-0001 was the design review of T-0002
    ok(rl("evidence", "set", "EV-0001", "--validity", "invalid", "--reason", "the seed was reused", who=R))
    pack = ok(rl("pack", who="reviewer-RV-0002"))
    assert "the draft rests on what no longer holds (read now): EV-0001 is invalid: the seed was reused" in pack
    out = ok(rl("decide", "--final", "D-0003", who=S))  # recorded and not refused
    assert "basis-broken" in out
    with project.read() as tx:
        flags = {f["code"]: f["text"] for f in tx.require("D-0003").get("flags") or []}
        assert tx.require("D-0003")["state"] == "final"
    assert "EV-0001 is invalid" in flags["basis-broken"]


def test_a_record_that_rests_on_nothing_broken_says_nothing(project, rl):
    concluded_draft(project, rl)
    with project.read() as tx:
        assert all(research.broken_basis(tx, tx.require(r)) == [] for r in ("D-0003", "H-0001", "EV-0001"))
    assert "no longer holds" not in ok(rl("show", "EV-0001"))


def test_a_result_cited_directly_that_its_runs_source_check_took_back_is_found_like_a_rejected_one(project, rl):
    import json
    flow.dispatched(project, rl)
    a1, m1 = __import__("test_impl_review_fixes")._evidence_attempt(project, rl, "r1")
    a2, m2 = __import__("test_impl_review_fixes")._evidence_attempt(project, rl, "r2")
    ok(rl("run", "import-result", "--attempt", a1, "--request-id", "i1", "--manifest", m1.read_text(), who=R))
    ok(rl("run", "import-result", "--attempt", a2, "--request-id", "i2", "--manifest", m2.read_text(), who=R))
    with project.read() as tx:
        results = [r["id"] for r in tx.all("Result")]
    ok(rl("evidence", "add", "--task", "T-0002", "--summary", "s", "--level", "diagnostic", "--results", results[0],
          who=R))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "on both",
          "--supports", "EV-0001", "--based-on", results[1], "--did", "ran", "--means", "helps", who=S))
    with project.read() as tx:
        assert research.broken_basis(tx, tx.require("D-0003")) == []
    run_dir = project.project.root / "research" / "artifacts" / a2  # learnt late: the run was not the registered code
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "source_check.end").write_text("mismatch: wrong checkout\n")
    out = ok(rl("run", "import-result", "--attempt", a2, "--request-id", "i2", "--manifest", m2.read_text(), who=R))
    assert "not usable as evidence" in out
    with project.read() as tx:
        found = research.broken_basis(tx, tx.require("D-0003"))
    assert found == [f"{results[1]}: its run's source check says mismatch: wrong checkout"]
    assert "rests on what no longer holds" in ok(rl("show", "D-0003"))
    ok(rl("review", "request", "D-0003", who=S))
    assert "the draft rests on what no longer holds" in ok(rl("pack", who="reviewer-RV-0002"))
    assert "basis-broken" in ok(rl("decide", "--final", "D-0003", who=S))  # recorded, not refused
