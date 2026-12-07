"""Routes and stages, a shared preparation root, tiers and the user's decisions on doubts (design 2026-12-07, 2, which
rewrote 2026-11-29 tree stages): the tree builder's rules, the draft's tier and doubt decision, stage entries, the tier
in the records, the hypothesis task's envelope from it and the schedule row while it is undecided. DRAFT keeps the
older shape, stages as main nodes chained by parents: records made under the 11-29 rules go on working."""

from __future__ import annotations

import flow

from smooth_research import tree
from smooth_research.project import tier_table
from smooth_research.store import Store
from smooth_research.usage_view import envelope
from smooth_research.util import atomic_write as tree_atomic_write

C = "coordinator"

CONSTRAINTS = """\
# Constraints

## Goal and claims in scope
Averaging on N(5,1).
## Resource ceiling
No total budget yet. The local CPU is not counted, only recorded.
- low: up to 0.2 cpu·h
- mid: up to 1,000 cpu·h
## Actions that need the user's decision first
- high: not a tier line (another section)
"""

DRAFT = """\
why: A shared simulator first, then the averaging claim in two gated stages.
hypotheses:
  - key: frame
    kind: main
    title: The shared simulator is ready
    statement: The simulator passes its acceptance list; challenged means the blocking items go to the user.
    purpose: whether the hypotheses can be tested on it
    source: docs/plan.md § Averaging
    cost: not measured
    tier: mid
  - key: p0
    kind: main
    parent: frame
    title: P0 averaging lowers the error on CPU
    statement: Mean of 3 beats 1 over 300 draws.
    purpose: whether the mechanism exists
    source: docs/plan.md § Averaging
    cost: not measured
    tier: low
    doubt:
      lack: novelty
      basis: a textbook result
      options: drop | narrow | go ahead
      decision:
        choice: Go ahead
        words: doubts as you suggest
  - key: p1
    kind: main
    parent: p0
    title: P1 the gain holds over many seeds
    statement: Over 10 seeds the mean of 3 beats 1 in each.
    purpose: whether the gain is robust
    source: docs/plan.md § Averaging
    cost: not measured
    tier: undecided
  - key: luck
    kind: main
    parent: frame
    title: Seed luck explains it
    statement: With other seeds the single estimate is as good.
    purpose: whether the result is real
    source: docs/plan.md § Averaging
    tier: low
    doubt:
      lack: feasibility
      basis: needs too many seeds
      options: drop | go ahead
      decision: {choice: drop, words: "drop it"}
  - key: open
    kind: main
    parent: frame
    title: Medians help too
    statement: The median of 3 beats 1.
    purpose: which estimator
    source: docs/plan.md § Averaging
    tier: low
    doubt: {lack: novelty, basis: known, options: drop | go ahead}
"""


def ok(result) -> str:
    code, out, err = result
    assert code == 0, f"exit {code}: {err or out}"
    return out


def write(store: Store, text: str = DRAFT, constraints: str = CONSTRAINTS) -> None:
    path = tree.draft_path(store.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    tree.constraints_draft(store.project).write_text(constraints, encoding="utf-8")


def hyps(store: Store) -> dict[str, dict]:
    with store.read() as tx:
        return {h["title"].split(" ")[0] if h["title"].startswith("P") else h["title"]: h
                for h in tx.all("Hypothesis")}


def test_the_prompt_gives_the_route_stage_root_and_tier_rules():
    for text in ("## Routes and stages", "one route entry (kind: main)", "its stages as entries of kind: stage",
                 "each stage's parent is the route or the stage it follows", "the coordinator schedules routes only",
                 "Tiers and doubts go on", "routes only", "## Shared preparation: the root", "acceptance checklist",
                 "## Tiers: each route's resource ceiling", "undecided", "decision: {choice: go ahead"):
        assert text in tree.RULES, text
    for gone in ("Stages with gates: a line of entries", "No stages in the plan", "each stage's parent the stage before"):
        assert gone not in tree.RULES, gone
    assert "tier: mid" in tree.FORMAT and "decision:" in tree.FORMAT and "- low: up to 10 node·h" in tree.CONSTRAINTS
    assert "kind: stage" in tree.FORMAT and "parent: main-p0" in tree.FORMAT and "main-scale" not in tree.FORMAT
    assert "tier" in tree.TALK and "its stages under it" in tree.TALK


def test_tier_table_reads_the_resource_ceiling_section_only():
    assert tier_table(CONSTRAINTS) == {"low": "0.2 cpu·h", "mid": "1000 cpu·h"}
    assert tier_table("## Resource ceiling\n| 低 | 5 GPU·h |\n| **high** | 50 | GPU·h |\n") == {
        "low": "5 GPU·h", "high": "50 GPU·h"}
    # prose with a number names no ceiling; one an envelope can read does (review of e06ee47, 2)
    assert tier_table("## Resource ceiling\n- mid: TBD after P2\n- high: 2 seeds, then decide\n") == {}
    assert envelope(tier_table("## Resource ceiling\n| mid | 100 | node·h |\n")["mid"]) == {"node_hours": 100.0}
    assert tier_table("# Constraints\n- low: 1 h\n") == {}
    assert tier_table("## Resource ceiling\n- high: to be decided by the user\n") == {}


def test_check_prints_one_line_per_entry_and_warns_on_a_tier_without_a_ceiling(project, rl):
    write(project, DRAFT.replace("    tier: low\n    doubt:\n      lack: novelty", "    tier: high\n    doubt:\n"
                                 "      lack: novelty"))
    out = ok(rl("tree", "check", who=C))
    assert "1 dropped by the user's decision: luck" in out
    assert "p1 · main · P1 the gain holds over many seeds · tier undecided · cost not measured · parent p0" in out
    assert "novelty doubt, decided: go ahead" in out and "open · main · Medians help too" in out
    assert "gives no ceiling for high" in out


def test_check_refuses_a_bad_tier_a_bad_decision_and_a_child_of_a_dropped_entry(project, rl):
    write(project, DRAFT.replace("tier: mid", "tier: huge").replace("choice: Go ahead", "choice: maybe")
          .replace("    title: Medians help too\n", "    title: Medians help too\n").replace(
              "  - key: open\n    kind: main\n    parent: frame", "  - key: open\n    kind: main\n    parent: luck"))
    code, _, err = rl("tree", "check", who=C)
    assert code == 1
    for text in ("tier: low | mid | high | undecided, not 'huge'", "decision.choice: go ahead | narrow",
                 "'luck' is dropped by the user's decision"):
        assert text in err, text


def test_record_keeps_tiers_and_decisions_and_leaves_out_a_dropped_entry(project, rl):
    write(project)
    out = ok(rl("tree", "record", "--approval", "approved", who=C))
    h = hyps(project)
    assert set(h) == {"The shared simulator is ready", "P0", "P1", "Medians help too"}  # luck was dropped
    frame, p0, p1, med = h["The shared simulator is ready"], h["P0"], h["P1"], h["Medians help too"]
    assert (frame["label"], p0["label"], p1["label"], med["label"]) == ("H1", "H1.1", "H1.1.1", "H1.2")
    assert (frame["tier"], p0["tier"], p1["tier"]) == ("mid", "low", "undecided")
    assert p0["disposition"] == "active" and med["disposition"] == "candidate"  # decided vs open doubt
    assert p0["flag"]["settled"] == "keep" and p0["flag"]["decision"] == "go ahead"
    assert p0["flag"]["answer"] == "doubts as you suggest" and "decision" not in med["flag"]
    assert "not recorded: luck" in out and "drop it" in out
    assert "H-0004 (novelty) stay candidates" in out and "--answer" in out
    assert "tier undecided: H-0003" in out
    with project.read() as tx:
        [ev] = [e for e in tx.all("Event") if e["type"] == "tree.recorded"]
    assert "1 left out by the user's decision" in ev["summary"] and 'luck "drop it"' in ev["summary"]


def test_the_envelope_comes_from_the_tier_and_an_undecided_tier_is_asked_for(project, rl):
    write(project)
    ok(rl("tree", "record", "--approval", "approved", who=C))
    assert flow.rows(project)["H-0001"] == "ready" and flow.rows(project)["H-0003"] == "tier"  # a row, no item
    assert not [i for i in flow.items(project, C) if i.type in ("tier-undecided", "tree-recorded")]
    out = ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H1", "--priority", "1", "--reason", "first",
                who=C))
    assert "envelope 1000 cpu·h (tier mid of H1" in out
    with project.read() as tx:
        assert tx.require("T-0001")["envelope"] == "1000 cpu·h"
    # several targets: no ceiling of one covers the others (review of e06ee47, 4)
    code, _, err = rl("task", "create", "--kind", "hypothesis", "--targets", "H1.1,H1.1.1", "--priority", "2",
                      "--reason", "both", who=C)
    assert code == 1 and "with several targets give --envelope" in err
    code, _, err = rl("task", "create", "--kind", "hypothesis", "--targets", "H1.1.1", "--priority", "2",
                      "--reason", "next", who=C)
    assert code == 1 and "tier is undecided" in err and "rl hypothesis revise H-0003 --tier" in err
    # the stage before it is supported: its row still says the tier is to be asked for, and nobody is woken for it
    ok(rl("decide", "--kind", "verdict", "--targets", "H1.1", "--status", "supported", "--rationale", "r", "--did",
          "d", "--means", "m", who="scientist-H1.1"))
    ok(rl("decide", "--final", "D-0002", who="scientist-H1.1"))
    item = flow.row(project, "H-0003")
    assert item.kind == "tier" and "tier undecided: ask the user for one" in item.text and "--tier" in item.text
    ok(rl("hypothesis", "revise", "H1.1.1", "--tier", "low", "--reason", "the user: low is enough", who=C))
    assert flow.row(project, "H-0003").kind == "ready"
    out = ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H1.1.1", "--priority", "2", "--reason", "next",
                who=C))
    assert "envelope 0.2 cpu·h" in out


def test_a_node_released_before_its_parent_is_supported_records_no_flag_and_its_row_says_so(project, rl):
    write(project)
    ok(rl("tree", "record", "--approval", "approved", who=C))
    row = flow.row(project, "H-0002")  # the 11-29 shape: P0 is a main node under the shared simulator, which is untested
    assert row.kind == "parent" and "parent H-0001 is untested, not supported (information only)" in row.text
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H1.1", "--priority", "1", "--reason", "early",
          who=C))
    out = ok(rl("task", "release", "T-0001", who=C))
    assert "parent-not-supported" not in out and "flag:" not in out and "released to scientist-H1.1" in out
    assert flow.rows(project)["H-0002"] == "task"


def test_dropping_every_entry_records_a_tree_and_asks_for_no_new_one(project, rl):
    write(project, """\
why: one idea, dropped by the user
hypotheses:
  - key: only
    kind: main
    title: Only
    statement: s
    purpose: p
    source: docs/plan.md § Averaging
    tier: low
    doubt: {lack: novelty, basis: known, options: drop, decision: {choice: drop, words: "drop it"}}
""")
    ok(rl("tree", "record", "--approval", "approved", who=C))
    assert "build-tree" not in flow.types(project, C)
    with project.read() as tx:
        [ev] = [e for e in tx.all("Event") if e["type"] == "tree.recorded"]
    assert '1 left out by the user\'s decision' in ev["summary"] and 'only "drop it"' in ev["summary"]


def test_the_constraints_are_written_with_the_record_and_a_failed_write_records_nothing(project, rl, monkeypatch):
    write(project)
    cons = project.project.constraints_path
    cons.write_text("# Constraints\n## Resource ceiling\n- mid: 5 node·h\n", encoding="utf-8")

    def fail(*a, **kw):
        raise OSError("disk full")
    monkeypatch.setattr(tree, "atomic_write", fail)
    code, _, err = rl("tree", "record", "--approval", "approved", who=C)
    assert code == 3 and "nothing was recorded" in err
    assert hyps(project) == {} and "5 node·h" in cons.read_text("utf-8") and tree.has_draft(project.project)
    assert "tree-recorded" not in flow.types(project, C)
    monkeypatch.setattr(tree, "atomic_write", tree_atomic_write)
    ok(rl("tree", "record", "--approval", "approved", who=C))
    assert cons.read_text("utf-8") == CONSTRAINTS and not tree.draft_dir(project.project).exists()


def test_a_retry_with_another_constraints_draft_keeps_it(project, rl):
    write(project)
    ok(rl("tree", "record", "--approval", "approved", who=C))
    write(project, constraints=CONSTRAINTS + "- high: 9 cpu·h\n")  # the same tree, edited constraints
    out = ok(rl("tree", "record", "--approval", "approved", who=C))
    assert "recorded already" in out and "the draft was not recorded" in out
    assert project.project.constraints_path.read_text("utf-8") == CONSTRAINTS and tree.has_draft(project.project)


def test_a_constraints_draft_changed_during_the_record_is_kept(project, rl, monkeypatch):
    write(project)
    publish = tree._publish

    def edit_then_publish(*a):
        publish(*a)
        tree.constraints_draft(project.project).write_text(CONSTRAINTS + "- high: 9 cpu·h\n", encoding="utf-8")
    monkeypatch.setattr(tree, "_publish", edit_then_publish)
    out = ok(rl("tree", "record", "--approval", "approved", who=C))
    assert "is not the one recorded" in out and "high: 9 cpu·h" in tree.constraints_draft(project.project).read_text(
        "utf-8")


def test_a_ceiling_keeps_every_unit_and_a_phase_route_leaves_build_tree(project, rl):
    assert envelope(tier_table("## Resource ceiling\n- low: 4 MIG·h, 0.5 node·h\n- mid: 10 nodeh\n")["low"]) == {
        "mig_instance_hours": 4.0, "node_hours": 0.5}
    assert tier_table("## Resource ceiling\n- mid: up to 10 node·h (previously 100 node·h)\n") == {}  # ambiguous
    assert "build-tree" in flow.types(project, C)
    ok(rl("phase", "create", "--title", "planning", who=C))
    ok(rl("decide", "--kind", "route", "--targets", "PH-0001", "--rationale", "plan first", who=C))
    assert "build-tree" in flow.types(project, C)


def test_a_verdict_that_lets_an_undecided_node_start_wakes_nobody_it_is_a_row(project, rl):
    write(project)
    ok(rl("tree", "record", "--approval", "approved", who=C))
    ok(rl("decide", "--kind", "verdict", "--targets", "H1.1", "--status", "supported", "--rationale", "r", "--did",
          "d", "--means", "m", who="scientist-H1.1"))
    out = ok(rl("decide", "--final", "D-0002", who="scientist-H1.1"))
    assert "coordinator" not in out and flow.row(project, "H-0003").kind == "tier"  # the schedule says it: no wake


def test_status_shows_tiers_and_ignores_cancelled_tasks(project, rl):
    write(project)
    ok(rl("tree", "record", "--approval", "approved", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H1", "--priority", "1", "--reason", "x", who=C))
    out = ok(rl("status"))
    assert "envelopes of open hypothesis tasks: T-0001 1000 cpu·h" in out and "H-0002 tier low (0.2 cpu·h)" in out
    assert "H-0001 tier" not in out and "can start now" not in out
    ok(rl("task", "cancel", "T-0001", "--reason", "later", who=C))
    out = ok(rl("status"))
    assert "H-0001 tier mid (1000 cpu·h)" in out
    assert "can start now (the coordinator decides): H-0001\n" in out + "\n"


def test_keep_quotes_the_users_words_and_a_scientist_proposes_a_hypothesis_with_its_tier(project, rl):
    write(project)
    ok(rl("tree", "record", "--approval", "approved", who=C))
    ok(rl("hypothesis", "keep", "H1.2", "--answer", "go ahead with medians", who=C))
    med = hyps(project)["Medians help too"]
    assert med["disposition"] == "active" and med["flag"]["answer"] == "go ahead with medians"
    # a later drop replaces the decision recorded with the tree, which is kept as previous (review of e06ee47, 3)
    ok(rl("hypothesis", "drop", "H1.1", who=C))
    p0 = hyps(project)["P0"]
    assert p0["flag"]["settled"] == "drop" and "decision" not in p0["flag"] and "answer" not in p0["flag"]
    assert p0["flag"]["previous"]["decision"] == "go ahead" and p0["flag"]["lack"] == "novelty"
    out = ok(rl("hypothesis", "add", "--title", "P2 at scale", "--statement", "s", "--purpose", "p", "--parent",
                "H1.1.1", "--tier", "high", "--cost", "not measured", "--reason", "another question, a higher tier",
                who="scientist-H1.1.1"))
    assert "candidate" in out and "tier high" in out
    with project.read() as tx:
        [ev] = [e for e in tx.all("Event") if e["type"] == "hypothesis.added" and "P2 at scale" in e["summary"]]
    assert "why: another question, a higher tier" in ev["summary"] and "(tier high)" in ev["summary"]
    assert "H1.1.1.1 H-0005 [candidate] P2 at scale · tier high" in ok(rl("hypothesis", "list"))


def test_the_page_draws_tiers_and_decisions_in_the_draft(project, rl):
    write(project)
    ok(rl("view"))
    page = (project.project.root / "docs" / "research.html").read_text(encoding="utf-8")
    assert "档位" in page and "未定（开始前由你给定）" in page
    assert "你的决定" in page and "照原样继续" in page and "这一项不记录" in page


# -- routes and stages (design 2026-12-07, 2) ---------------------------------------------------------------------------


STAGED = """\
why: One route with two gated stages, and a second route the plan does not divide.
hypotheses:
  - key: route
    kind: main
    title: M beats A
    statement: M beats A by one point on average; supported if it does at scale, challenged if not.
    purpose: whether M is worth adopting
    source: docs/plan.md § Averaging
    cost: about 0.1 cpu·h
    tier: low
    doubt: {lack: novelty, basis: known, options: drop | go ahead, decision: {choice: go ahead, words: go on}}
  - key: p0
    kind: stage
    parent: route
    title: P0 CPU mechanism
    statement: Passed if the mean of 3 beats 1 over 300 draws; failed if not.
    purpose: whether the mechanism exists
    source: docs/plan.md § Averaging
    cost: about 0.01 cpu·h
  - key: p1
    kind: stage
    parent: p0
    title: P1 many seeds
    statement: Passed if it holds in 10 of 10 seeds.
    purpose: whether the gain is robust
    source: docs/plan.md § Averaging
    cost: not measured
  - key: medians
    kind: main
    title: Medians help
    statement: The median of 3 beats 1.
    purpose: which estimator
    source: docs/plan.md § Averaging
    cost: about 0.01 cpu·h
"""


def by_title(store: Store) -> dict[str, dict]:
    with store.read() as tx:
        return {h["title"]: h for h in tx.all("Hypothesis")}


def test_check_shows_the_stages_under_their_route_without_a_tier(project, rl):
    write(project, STAGED)
    out = ok(rl("tree", "check", who=C))
    assert "4 hypotheses (1 with a doubt), 2 of them stages" in out
    assert "\n  route · main · M beats A · tier low · cost about 0.1 cpu·h" in out
    assert "\n    p0 · stage · P0 CPU mechanism · cost about 0.01 cpu·h · parent route\n" in out  # under its route
    assert "\n      p1 · stage · P1 many seeds · cost not measured · parent p0" in out
    assert "tier undecided" in out and "medians" in out  # a route without a tier is undecided, a stage has none to be


def test_a_tier_on_a_stage_is_a_warning_and_not_used_a_missing_parent_is_a_problem(project, rl):
    write(project, STAGED.replace("    cost: about 0.01 cpu·h\n  - key: p1", "    cost: about 0.01 cpu·h\n    tier: high\n  - key: p1"))
    out = ok(rl("tree", "check", who=C))
    assert "p0" in out and "stages take no tier: the route's budget covers them" in out
    assert "no ceiling for high" not in out  # it is not used, so the constraints are not asked for it
    write(project, STAGED.replace("    kind: stage\n    parent: route\n", "    kind: stage\n").replace(
        "    title: P1 many seeds\n", "    title: P1 many seeds\n    doubt: {lack: novelty, basis: b, options: o}\n"))
    code, _, err = rl("tree", "check", who=C)
    assert code == 1
    assert "'p0'.parent: a stage hangs under its route or the stage it follows" in err
    problems, _, warnings = err.partition("warnings")  # a doubt on a stage is a warning now (review point 1, finding 8)
    assert "'p1'.doubt" not in problems and "'p1'.doubt: a doubt usually goes on the route" in warnings


def test_record_makes_stages_active_without_a_tier_and_asks_for_no_tier_on_them(project, rl):
    write(project, STAGED)
    out = ok(rl("tree", "record", "--approval", "approved", who=C))
    h = by_title(project)
    route, p0, p1, med = h["M beats A"], h["P0 CPU mechanism"], h["P1 many seeds"], h["Medians help"]
    assert (route["label"], p0["label"], p1["label"], med["label"]) == ("H1", "H1.1", "H1.1.1", "H2")
    assert (p0["kind"], p1["kind"], route["kind"]) == ("stage", "stage", "main")
    assert not p0.get("tier") and not p1.get("tier") and p0["disposition"] == p1["disposition"] == "active"
    assert "H1.1 H-0002 [active, stage] P0 CPU mechanism · about 0.01 cpu·h" in out
    assert "tier undecided: H-0004" in out and "H-0002" not in out.split("tier undecided:")[1]  # a route, not a stage
    from smooth_research.research import route_of
    with project.read() as tx:
        assert route_of(tx, p1["id"]) == route["id"] == route_of(tx, route["id"])
    assert flow.rows(project) == {"H-0001": "ready", "H-0004": "tier"}  # stages are no row: they are not scheduled
    assert flow.types(project, C) == ["tree-approval"]  # and no item either


def test_the_page_draws_a_stage_under_its_route_in_the_draft_and_in_the_tree(project, rl):
    write(project, STAGED)
    ok(rl("view"))
    page = (project.project.root / "docs" / "research.html").read_text(encoding="utf-8")
    assert "阶段" in page and "不分档（路线的预算管着它）" in page
    ok(rl("tree", "record", "--approval", "approved", who=C))
    ok(rl("view"))
    page = (project.project.root / "docs" / "research.html").read_text(encoding="utf-8")
    assert "H1.1 P0 CPU mechanism（阶段）" in page
