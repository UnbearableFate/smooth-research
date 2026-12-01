"""Papers and what links them to the hypotheses (design 12-01, F7)."""

from __future__ import annotations

import flow
from flow import ok

from smooth_research import documents


def test_a_paper_link_with_a_note_file_seals_the_note_and_shows(project, rl):
    flow.tree(project, rl)
    ok(rl("paper", "add", "--title", "Averaging noisy estimates", "--year", "2020"))
    notes = project.project.root / "notes"
    notes.mkdir()
    (notes / "p1.md").write_text("The paper proves the variance of a mean falls as 1/n (Thm 2).\n", encoding="utf-8")
    out = ok(rl("paper", "link", "H-0001", "P-0001", "--relation", "nearest_work", "--assessment", "fulltext_read",
                "--note-file", "notes/p1.md", who="coordinator"))
    assert "nearest_work P-0001" in out
    with project.read() as tx:
        paper = tx.require("P-0001")
        (ref,) = paper["note_refs"]
        doc = tx.require(ref.split("@")[0])
        assert doc["doc_type"] == "literature" and doc["owner"] == "P-0001"
        assert documents.read(project.project, tx.require(ref)).startswith("The paper proves")
    shown = ok(rl("show", "P-0001"))
    assert ref in shown
    assert "Thm 2" in ok(rl("show", ref))
