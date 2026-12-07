"""The pack is counted whole and cut by importance (design 2026-12-07, 4.2, 4.3): what a role must keep is never cut, what is
useful goes after what can be dropped, a cut says whose lines and where to read them, a section that cannot be built is one
line, and the inbox shows six items whole. The pressure tests build each role's heaviest day and hold the whole pack to its cap."""

import json
import re

import flow
import pytest
from flow import ok

from smooth_research import pack
from smooth_research.pack import DROP, KEEP, USEFUL, Block

C, S, R, RV = "coordinator", "scientist-H1", "researcher-T-0002", "reviewer-RV-0001"
CUT = re.compile(r"\(cut (\d+) lines?(?:: ([^;]*?))?; ([^)]+)\)")


def lines(prefix: str, n: int, width: int = 80) -> list[str]:
    return [f"{prefix}-{i:04d} " + "x" * width for i in range(1, n + 1)]


# -- the fitting -----------------------------------------------------------------------------------------------------------


def has(text: str, prefix: str, i: int) -> bool:
    """Whether the line `prefix-000i xxxx` itself is in the text (a cut note may name the record)."""
    return f"{prefix}-{i:04d} " + "x" * 80 in text


def test_what_can_go_goes_first_then_what_is_useful_and_what_must_stay_is_never_cut():
    blocks = [Block("Keep", lines("D", 10), KEEP), Block("Useful", lines("T", 10), USEFUL, "rl task list"),
              Block("Drop", lines("H", 10), DROP, "rl tree")]
    whole = pack._fit(blocks, 10_000)
    assert "(cut" not in whole
    some = pack._fit(blocks, len(whole) - 300)
    assert not has(some, "H", 1) and has(some, "H", 10) and has(some, "T", 1)  # the drop block lost its oldest lines first
    assert all(has(some, "D", i) for i in range(1, 11)) and "(cut" in some.split("## Drop")[1]
    more = pack._fit(blocks, len(whole) - 1300)
    assert not has(more, "H", 10) and not has(more, "T", 1)  # then the useful ones
    assert all(has(more, "D", i) for i in range(1, 11))  # the kept block is whole
    least = pack._fit(blocks, 1)
    assert all(has(least, "D", i) for i in range(1, 11)) and not has(least, "T", 1) and not has(least, "H", 1)


def test_within_a_level_the_largest_block_loses_its_oldest_lines_and_a_text_read_from_its_start_loses_its_end():
    blocks = [Block("A", lines("A", 3, 20), USEFUL), Block("B", lines("B", 12, 80), USEFUL),
              Block("C", ["first line", "second line", "third line", "fourth line"], USEFUL, "cat file", from_end=True)]
    fitted = pack._fit(blocks, len(pack._render(blocks, [[], [], []])) - 600)
    assert f"A-0001 {'x' * 20}" in fitted  # the small block was left alone
    assert f"B-0001 {'x' * 80}" not in fitted and has(fitted, "B", 12)  # the oldest of the largest went
    three = [f"{word} line " + "." * 20 for word in ("first", "second", "third")]
    cut = pack._fit([Block("C", three, USEFUL, "cat file", from_end=True)], 70)
    assert "first line" in cut and "second line" not in cut and "third line" not in cut  # from the end


def test_a_cut_names_how_many_lines_whose_records_and_the_command_that_brings_them_back():
    ids = [f"H-{i:04d} a hypothesis" for i in range(1, 15)]
    fitted = pack._fit([Block("Tree", ids, USEFUL, "rl tree")], 150)
    m = CUT.search(fitted)
    assert m and int(m[1]) >= 5 and m[3] == "rl tree"
    assert m[2] == f"H-0001..H-{int(m[1]):04d}", m[2]  # consecutive ids go as one range: the first to the last cut
    # ids that are not consecutive are named one by one: the first ten, and how many more
    apart = [f"H-{i:04d} a hypothesis" for i in range(1, 80, 3)]
    fitted = pack._fit([Block("Tree", apart, USEFUL, "rl tree")], 150)
    m = CUT.search(fitted)
    named = m[2].split()
    assert len(re.findall(r"H-\d{4}", m[2])) == 10 and re.search(r"\+\d+ more$", m[2]) and m[3] == "rl tree", m[2]
    assert named[0] == "H-0001"
    nothing = pack._fit([Block("Notes", ["a line without a record id"] * 30, USEFUL, "rl history")], 100)
    assert re.search(r"\(cut \d+ lines; rl history\)", nothing)


def test_blocks_of_one_title_are_one_section_and_an_empty_section_says_none():
    text = pack._fit([Block("Project", ["plan"], KEEP), Block("Project", ["rules"], USEFUL), Block("Empty", [], USEFUL)],
                     1000)
    assert text.count("## Project") == 1 and "plan\nrules" in text and "## Empty\n(none)" in text


def test_a_section_that_cannot_be_built_is_one_line_and_the_rest_of_the_pack_is_there():
    def broken():
        raise KeyError("a record the section needed")
    [one] = pack._safe("The tree", "rl tree", broken)
    assert one.level == KEEP and "this section could not be built" in one.lines[0] and "KeyError" in one.lines[0]
    assert one.lines[0].endswith("; rl tree)")
    fine = pack._safe("Other", "rl show", lambda: ["still here"])
    assert pack._fit([*[one], *fine], 1000).count("## ") == 2 and "still here" in pack._fit([*[one], *fine], 1000)


def test_a_failing_section_of_a_real_pack_does_not_take_the_pack_with_it(project, rl, monkeypatch):
    flow.approved(project, rl)
    monkeypatch.setattr(pack, "_received", lambda tx: (_ for _ in ()).throw(ValueError("boom")))
    monkeypatch.setattr(pack, "_phase_lines", lambda tx: (_ for _ in ()).throw(RuntimeError("worse")))
    out = ok(rl("pack", who=C))
    assert "this section could not be built: ValueError: boom; rl show T-x" in out and "RuntimeError: worse" in out
    assert "## Schedule: routes that can start now" in out and "## Your inbox" in out and "Role: coordinator" in out


# -- the inbox ---------------------------------------------------------------------------------------------------------------


def test_the_inbox_shows_six_items_whole_the_rest_a_line_each_and_a_tree_approval_first(project, rl):
    flow.tree(project, rl)  # the coordinator has a tree approval waiting
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--envelope",
          "about 1 cpu·h", "--reason", "now", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    for n in range(12):
        ok(rl("request", "--stuck", f"question {n}", "--options", "a | b", "--recommend", "a", "--task", "T-0001",
              who=S))
    text = ok(rl("pack", who=C)).split("## Your inbox")[1]
    assert "13 item(s)" in text
    whole = text.split("(rl inbox lists them")[0]
    assert whole.count("  ask   ") == 6  # six whole
    first = text.index("tree-approval")
    assert first < text.index("decision-request")  # the handoff that cannot wait leads, with its own number
    n = int(re.search(r"\n(\d+) tree-approval", text)[1])
    assert "tree-approval" in ok(rl("inbox", "--item", n, who=C))  # the numbers are those of rl inbox --item N
    rest = [x for x in text.splitlines() if re.match(r"\d+ decision-request  RQ-\d+: ", x)]
    assert len(rest) == 7 and all("  ask   " not in x for x in rest)  # thirteen items: six whole, seven a line each
    assert "(rl inbox lists them; rl inbox --item N shows one)" in text


def test_a_long_inbox_is_cut_from_its_end_and_says_where_to_read_the_rest():
    rest = [f"{n} question  MSG-{n:04d}: reply" for n in range(7, 31)]
    fitted = pack._fit([Block("Your inbox", ["30 item(s)"], KEEP), Block("Your inbox", rest, USEFUL, "rl inbox", from_end=True)],
                       400)
    assert "7 question  MSG-0007: reply" in fitted and "30 question  MSG-0030: reply" not in fitted  # the end went first
    assert re.search(r"\(cut \d+ lines?: MSG-\d{4}\.\.MSG-0030; rl inbox\)", fitted)  # a range, ending at the last


# -- the whole pack, on each role's heaviest day ------------------------------------------------------------------------


def within(rl, who: str) -> str:
    text = ok(rl("pack", who=who))
    role = who.split("-")[0]
    assert len(text) <= pack.CAPS[role], f"{who}: {len(text)} of {pack.CAPS[role]}"
    return text


def cuts(text: str) -> list[tuple[int, str, str]]:
    return [(int(n), ids or "", fetch) for n, ids, fetch in CUT.findall(text)]


def many_routes(n: int) -> str:
    out = "why: many routes.\nhypotheses:\n"
    for k in range(1, n + 1):
        out += (f"  - key: r{k}\n    kind: main\n    title: Claim {k} holds under condition {k} of the plan\n"
                f"    statement: mean of 3 beats 1 in setting {k}; supported if it does, challenged if not\n"
                f"    purpose: whether claim {k} holds\n    source: docs/plan.md § Averaging\n    cost: about 0.01 cpu·h\n"
                "    tier: low\n")
    return out


def test_the_coordinators_heaviest_day_fits_whole_and_keeps_what_it_must(project, rl):
    flow.tree(project, rl, draft=many_routes(40))  # forty routes, the approval not yet taken over
    root = project.project.root
    (root / "docs" / "constraints.md").write_text(
        "# Constraints\n" + "\n".join(f"line {n} of the constraints, which are long and say a great deal about limits"
                                     for n in range(120)) + "\n## Resource ceiling\n- low: up to 0.1 cpu·h\n")  # a ceiling: ready
    for n in range(1, 8):
        ok(rl("phase", "create", "--title", f"Phase {n} with a long enough title to take room", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--envelope", "about 1 cpu·h",
          "--reason", "the first", "--phase", "PH-0001", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    for n in range(30):  # a long inbox: thirty decision requests behind the tree approval
        ok(rl("request", "--stuck", f"what to do about {n}: " + "because of the long reasons " * 6, "--options", "a | b",
              "--recommend", "a", "--task", "T-0001", who=S))
    text = within(rl, C)
    assert re.search(r"plan: docs/plan.md", text) and "[cut here:" in text and "constraints.md]" in text  # where they are
    assert text.count("can start now · D-0001, RQ-0001 covers") == 15 and "+24 more can start now: rl status names them" in text
    inbox_text = text.split("## Your inbox")[1]
    assert inbox_text.count("  ask   ") == 6 and inbox_text.index("tree-approval") < inbox_text.index("decision-request")
    found = cuts(text)
    assert found and all(fetch for _, _, fetch in found)
    assert any(re.search(r"(H|T|RQ|MSG)-\d+", ids) for _, ids, _ in found)  # a cut names records
    status = ok(rl("status"))
    assert "can start now (the coordinator decides): H-0002" in status  # what the pack shows less of is a command away


def test_the_scientists_heaviest_day_fits_whole_and_keeps_its_route_stages_tasks_and_latest_decisions(project, rl):
    stages = "".join(f"""\
  - key: s{n}
    kind: stage
    parent: {'route' if n == 1 else f's{n - 1}'}
    title: Stage {n} with a title that is long enough to matter
    statement: Gate {n} of the route, passed if the estimate holds across all of the seeds and failed if it does not
    purpose: whether stage {n} passes
    source: docs/plan.md § Averaging
    cost: about 0.01 cpu·h
""" for n in range(1, 25))
    draft = f"""\
why: one route with twenty-four stages
hypotheses:
  - key: route
    kind: main
    title: The route
    statement: {"A long claim, with its decision rule. " * 30}
    purpose: whether it holds
    source: docs/plan.md § Averaging
    cost: about 0.05 cpu·h
    tier: low
""" + stages
    flow.approved(project, rl, draft=draft)
    for n in range(1, 31):  # thirty decisions on the route and its stages
        ok(rl("decide", "--kind", "route", "--targets", "H-0001" if n % 2 else f"H-{1 + n // 2 + 1:04d}", "--rationale",
              f"decision number {n}: " + "a reason that is long enough to take room " * 4, who=S))
    with project.write() as tx:  # twenty tasks under it that ended, and three that have not
        for n in range(20):
            tx.create("Task", {"id": f"T-{100 + n:04d}", "title": f"Ended task {n} with a long enough title", "kind": "prep",
                               "state": "accepted", "revision": 1, "creator": S})
            tx.link("part_of", f"T-{100 + n:04d}", "T-0001")
        for n in range(3):
            tx.create("Task", {"id": f"T-{200 + n:04d}", "title": f"Open task {n}", "kind": "prep", "state": "open",
                               "revision": 1, "creator": S, "holder": S})
            tx.link("part_of", f"T-{200 + n:04d}", "T-0001")
    for n in range(12):
        ok(rl("question", "--to", S, "--on", "T-0001", "--text", f"a question number {n} " + "that goes on " * 8, who=C))
    text = within(rl, S)
    section = text.split("## Stages of your route")[1].split("\n## ")[0]
    assert section.count("[active]") + section.count("[untested]") >= 16 and "Stage 1 with a title" in section
    decisions = text.split("## Decisions on this hypothesis and its ancestors")[1].split("\n## ")[0]
    for latest in ("D-0031", "D-0030", "D-0024"):  # the latest eight are there, whatever was cut
        assert latest in decisions
    assert all(f"T-{200 + n:04d}" in text for n in range(3))  # the unfinished tasks are kept
    found = cuts(text)
    assert found and any("D-" in ids or "T-" in ids for _, ids, _ in found) and all(fetch for _, _, fetch in found)


def test_the_researchers_heaviest_day_fits_whole_and_keeps_its_card_attempts_and_findings(project, rl):
    flow.designed(project, rl)
    brief = project.project.root / "brief.md"
    brief.write_text("# Brief\n\n" + "A long design document that goes on and on about the experiment. " * 200)
    ok(rl("experiment", "set", "E-0001", "--brief", str(brief), who=S))
    ok(rl("review", "request", "T-0002", who=S))
    found = [{"category": "method", "severity": "medium", "text": f"finding {n}: " + "it is wrong in this way " * 12,
              "loc": "src/avg/sim.py"} for n in range(1, 9)]
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", flow.head(project, "T-0002")[:12], "--findings",
          json.dumps(found), who="reviewer-RV-0001"))
    ok(rl("task", "dispatch", "T-0002", "--note", "both arms", who=S))
    for n in range(10):  # ten attempts prepared and never submitted
        ok(rl("run", "register", "--task", "T-0002", "--request-id", f"p{n}", "--trial", "--arm", "single", "--seed", n,
              who=R))
    for n in range(24):  # and a long inbox
        ok(rl("question", "--to", R, "--on", "T-0002", "--text", f"question {n} " + "to the researcher " * 8, who=S))
    text = within(rl, R)
    assert "experiment E-0001@" in text and "design commit:" in text and "semantic tests:" in text  # the sealed design
    running = text.split("## Jobs still running")[1].split("\n## ")[0]
    assert running.count("prepared: rl has seen no submission") >= 4
    open_findings = text.split("## Open review rounds and findings")[1].split("\n## ")[0]
    assert open_findings.count("RV-0001#F") >= 5 and "finding 1:" in open_findings
    assert text.split("## Your inbox")[1].count("  ask   ") == 6
    assert cuts(text) and all(fetch for _, _, fetch in cuts(text))


def test_the_reviewers_heaviest_day_fits_whole_and_keeps_the_tests_the_gate_and_the_open_findings(project, rl):
    from test_routes import direction
    flow.designed(project, rl, draft="why: a route with stages.\nhypotheses:\n" + direction("a", "A holds"),
                  hypotheses="H-0003")  # the experiment tests stage P1, under P0
    brief = project.project.root / "brief.md"
    brief.write_text("# Brief\n\n" + "A long design document that goes on and on about the experiment. " * 200)
    ok(rl("experiment", "set", "E-0001", "--brief", str(brief), who=S))
    for round_ in range(2):  # a long review history: two ended rounds that left medium findings open
        ok(rl("review", "request", "T-0002", who=S))
        rv = f"RV-{round_ + 1:04d}"
        for turn in range(2):
            found = [{"category": "method", "severity": "medium", "text": f"round {round_} review {turn} finding {n}: "
                      + "it is wrong in this way " * 10, "loc": "src/avg/sim.py"} for n in range(1, 4)]
            ok(rl("review", "answer", rv, "--verdict", "fail", "--at", flow.head(project, "T-0002")[:12], "--findings",
                  json.dumps(found), who=f"reviewer-{rv}"))
            if turn == 0:
                wt = flow.worktree(project, "T-0002")
                (wt / f"n{round_}.txt").write_text("x\n")
                flow.git(wt, "add", "-A")
                flow.git(wt, "commit", "-qm", "fix")
                ok(rl("task", "test", "T-0002", who=S))
                ok(rl("review", "request", "T-0002", "--recheck-of", rv, who=S))
    for _ in range(3):
        ok(rl("task", "test", "T-0002", who=S))  # records at the commit the third round is of
    ok(rl("review", "request", "T-0002", who=S))  # the third round, the one the reviewer has now
    ok(rl("discuss", "RV-0003", "--text", "a long question " * 40, who=S))
    text = within(rl, "reviewer-RV-0003")
    assert "answer with --at" in text and "tests recorded at" in text and "tests the stage H1.1.1 (H-0003)" in text
    assert "the nearest stage before it" in text or "no stage before it has a verdict" in text
    assert text.count("\ntest pass:") == 2  # the latest two are whole
    assert "open findings of earlier rounds of this task" in text and "RV-0001#F" in text
    assert "semantic tests:" in text and "commit under review:" in text
    assert all(fetch for _, _, fetch in cuts(text))


def test_a_conclusion_review_keeps_what_the_draft_rests_on_that_no_longer_holds(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated both arms " * 20, "--means", "averaging helps here " * 20, who=S))
    ok(rl("review", "request", "D-0003", who=S))
    with project.read() as tx:
        result = next(r["id"] for r in tx.all("Result"))
    ok(rl("run", "reject-result", result, "--reason", "the run's config was wrong", who="researcher-T-0002"))
    text = within(rl, "reviewer-RV-0002")
    assert "the draft rests on what no longer holds" in text and "sealed design E-0001@" in text
    assert "answer with --at D-0003" in text


def test_every_pack_is_within_its_cap_on_an_ordinary_day(project, rl):
    flow.concluded(project, rl)
    for who in (C, S, R, "reviewer-RV-0002"):
        text = within(rl, who)
        assert len(text) <= pack.CAPS[who.split("-")[0]]
    assert pack.CAPS == {"coordinator": 9100, "scientist": 17100, "researcher": 10600, "reviewer": 9300, "advisor": 14000,
                         "tree": 14450}  # the card limits (cards.LIMITS) plus the budgets, the advisor's budget 12000


# -- review point 2, round 1 ---------------------------------------------------------------------------------------------


def test_fitting_is_one_pass_a_5000_line_block_is_rendered_once_and_quickly(monkeypatch):
    import time
    renders = []
    real = pack._render
    monkeypatch.setattr(pack, "_render", lambda *a: renders.append(1) or real(*a))
    many = [f"ATT-{i:04d}-1 ended success result complete" for i in range(1, 5001)]
    start = time.monotonic()
    text = pack._fit([Block("Ended", many, USEFUL, "rl run show T-0002")], 2500)
    assert len(renders) == 1  # nothing is rendered per removed line
    assert time.monotonic() - start < 3  # (it takes hundredths of a second; the bound is for slow machines)
    assert len(text) <= 2500 and "(cut 49" in text and "ATT-0001-1 ATT-0002-1" in text  # whole ids, in the order cut


def test_when_what_must_be_kept_is_over_the_budget_lines_are_shortened_then_folded_into_a_count_with_ids():
    rows = [f"H{n} H-{n:04d} " + "a title that goes on " * 20 + "· tier low · can start now" for n in range(1, 11)]
    short = [f"H{n} H-{n:04d} a title… · tier low · can start now" for n in range(1, 11)]
    keep = Block("Schedule", rows, KEEP, "rl status", fold=True, short=short)
    card = Block("Card", ["answer with --at abc123 (what this review is of)"], KEEP)  # a KEEP block that is not folded
    whole = pack._fit([card, keep], 100_000)
    shortened = pack._fit([card, keep], len(whole) - 500)
    assert "can start now" in shortened and "a title… ·" in shortened and "(cut" not in shortened  # shortened, none lost
    assert len(shortened) <= len(whole) - 500
    folded = pack._fit([card, keep], 300)
    note = CUT.search(folded)
    assert note and "H-0001" in note[2] and note[3] == "rl status" and "answer with --at abc123" in folded
    assert len(folded) <= 300
    unfit = pack._fit([card, keep], 1)  # nothing can be done about the card: it stays, the rows fold away
    assert "answer with --at abc123" in unfit and "H-0010" in unfit.split("(cut")[1]


def test_the_coordinators_pack_stays_in_its_cap_with_long_titles_a_dispatched_route_requests_and_an_approval(project, rl):
    """The reviewer's combination: 16 ready routes with ~280-character titles, one dispatched, 8 decision requests and a
    tree approval not yet taken over. The cap is held by shortening what must be kept, not by luck."""
    draft = many_routes(17).replace("title: Claim", "title: " + "a very long title that says a great deal " * 7 + "Claim")
    flow.tree(project, rl, draft=draft)
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--envelope", "about 1 cpu·h",
          "--reason", "the first", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    for n in range(8):
        ok(rl("request", "--stuck", f"decide {n}: " + "because " * 40, "--options", "a | b", "--recommend", "a", "--task",
              "T-0001", who=S))
    text = ok(rl("pack", who=C))
    assert len(text) <= pack.CAPS["coordinator"], len(text)
    schedule = text.split("## Schedule: routes that can start now")[1].split("\n## ")[0]
    assert all(f"H-{n:04d}" in schedule for n in range(2, 17))  # every route that can start is still named, with its state
    assert schedule.count("can start now") >= 15 and "+1 more can start now" in schedule
    inbox_text = text.split("## Your inbox")[1]
    assert "tree-approval" in inbox_text and inbox_text.index("tree-approval") < inbox_text.index("decision-request")


def test_a_cut_note_names_whole_attempt_ids_and_the_command_it_gives_finds_them(project, rl):
    flow.designed(project, rl)
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12],
          who="reviewer-RV-0001"))
    ok(rl("task", "dispatch", "T-0002", "--note", "both arms", who=S))
    for n in range(35):  # thirty-five attempts registered and never submitted
        ok(rl("run", "register", "--task", "T-0002", "--request-id", f"p{n}", "--trial", "--arm", "single", "--seed", n,
              who=R))
    for n in range(20):
        ok(rl("question", "--to", R, "--on", "T-0002", "--text", f"question {n} " + "to the researcher " * 8, who=S))
    text = ok(rl("pack", who=R))
    running = text.split("## Jobs still running")[1].split("\n## ")[0]
    found = CUT.search(running)
    assert found, running
    named = found[2].split()
    ids = [x for x in named if not x.startswith("+") and x != "more"]
    assert ids and all(re.fullmatch(r"ATT-\d{4}-\d+", x) for x in ids)  # whole ids, not ATT-0005
    assert named[-2:] == [named[-2], "more"] and named[-2].startswith("+")  # and how many more there are
    assert found[3] == "rl run show T-0002"  # the real task id, not ATT-x
    code, out, err = rl(*found[3].split()[1:])  # the command the note gives
    assert code == 0, err
    assert all(x in out for x in ids)  # and it finds what was cut


def test_a_finding_of_the_cut_note_keeps_its_severity_and_whole_id():
    gone = pack._fit([Block("Material", ["  RV-0001#F9 method/high: " + "z" * 300, "  RV-0001#F2 method/low: " + "z" * 300],
                            USEFUL, "rl show RV-x")], 120)
    assert "RV-0001#F9(high)" in gone and "RV-0001#F2" in gone


# -- fields cut at an entry, with where the whole is -----------------------------------------------------------------------


def test_lists_are_cut_at_an_entry_with_a_count_and_where_the_whole_is():
    items = [f"src/package/module_{n}.py::function_{n}" for n in range(12)]
    text = pack._entries(items, 120, "rl show T-0002")
    assert text.startswith(items[0]) and text.endswith("more (rl show T-0002)")
    shown = text.split(", +")[0].split(", ")
    assert all(x in items for x in shown) and f"+{12 - len(shown)} more" in text  # whole entries only
    assert pack._entries(items[:2], 1000, "x") == ", ".join(items[:2])  # a list that fits is whole
    arm = {"name": "base", "seeds": list(range(80)), "split": "dev", "config": {"lr": 0.1}}
    one = pack._arm_text(arm, "rl show T-0002")
    assert "more (rl show T-0002)" in one and one.startswith("base seeds [0, 1, 2") and "split dev" in one
    clipped = pack._clip("word " * 100, 40, "rl show D-0003")
    assert clipped.endswith("characters; rl show D-0003)") and "(+" in clipped
    assert pack._clip("short", 40, "rl show D-0003") == "short"


def test_the_researchers_protected_list_is_cut_at_a_path_and_points_to_the_tasks_sealed_design(project, rl):
    flow.designed(project, rl)
    wt = flow.worktree(project, "T-0002")
    protected = ",".join(f"src/avg/long_module_name_{n}.py::function_name_{n}" for n in range(14))
    ok(rl("experiment", "set", "E-0001", "--protected", protected, who=S))
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12],
          who="reviewer-RV-0001"))
    ok(rl("task", "dispatch", "T-0002", "--note", "both arms", who=S))
    ok(rl("experiment", "set", "E-0001", "--protected", "src/avg/other.py::changed_after", "--reason", "later", who=S))
    text = ok(rl("pack", who=R))  # (the draft moves on: the sealed design is the task's)
    line = next(x for x in text.splitlines() if x.startswith("protected (do not change):"))
    assert re.search(r"module_name_\d+\.py::function_name_\d+, \+\d+ more \(rl show T-0002\)$", line)  # at a path, not in it
    assert "changed_after" not in text  # the sealed design is the one shown: the draft is another version
    shown = re.findall(r"long_module_name_(\d+)\.py", line)
    omitted = 14 - len(shown)
    assert omitted >= 1 and f"+{omitted} more" in line
    sealed = ok(rl("show", "T-0002"))  # the pointer finds the omitted ones, and the design the task has
    assert all(f"long_module_name_{n}.py" in sealed for n in range(14)) and "changed_after" not in sealed
    assert wt.is_dir()


def test_a_design_reviews_protected_list_points_to_that_rounds_snapshot(project, rl):
    flow.designed(project, rl)
    protected = ",".join(f"src/avg/long_module_name_{n}.py::function_name_{n}" for n in range(14))
    ok(rl("experiment", "set", "E-0001", "--protected", protected, who=S))
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("experiment", "set", "E-0001", "--protected", "src/avg/other.py::changed_after", who=S))  # after the request
    material = ok(rl("pack", who=RV)).split("## Material")[1]
    line = next(x for x in material.splitlines() if x.startswith("protected:"))
    assert re.search(r"function_name_\d+, \+\d+ more \(rl show RV-0001\)$", line) and "changed_after" not in material
    snapshot = ok(rl("show", "RV-0001"))
    assert all(f"long_module_name_{n}.py" in snapshot for n in range(14)) and "changed_after" not in snapshot


def test_two_rejected_results_keep_both_ids_and_share_the_room_for_their_reasons(project, rl):
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated both arms", "--means", "averaging helps here", who=S))
    ok(rl("review", "request", "D-0003", who=S))
    with project.read() as tx:
        results = [r["id"] for r in tx.all("Result")]
    first, second = results[:2]
    ok(rl("run", "reject-result", first, "--reason", "the first problem is explained at length " * 20, who=R))
    ok(rl("run", "reject-result", second, "--reason", "wrong units", who=R))
    material = ok(rl("pack", who="reviewer-RV-0002")).split("## Material")[1]
    basis = material.split("the draft rests on what no longer holds (read now):")[1].split("\n  open findings")[0]
    assert f"{first} was rejected" in basis and f"{second} was rejected: wrong units" in basis  # both, the second whole
    assert "(+" in basis and "rl show D-0003)" in basis  # the long reason says where the whole is
    whole = ok(rl("show", "D-0003"))  # and there it is: both reasons
    assert "the first problem is explained at length" in whole and "wrong units" in whole


# -- the earlier rounds' findings, by severity ----------------------------------------------------------------------------


def test_an_earlier_rounds_one_high_finding_is_not_behind_thirty_three_low_notes(project, rl):
    from test_reviews_v6 import reviews_per_round
    reviews_per_round(project, 1)
    flow.designed(project, rl)
    ok(rl("review", "request", "T-0002", who=S))
    found = [{"category": "method", "severity": "high" if n == 4 else "low", "text": f"finding {n}: " + "a note " * 10,
              "loc": "src/avg/sim.py"} for n in range(1, 35)]
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", flow.head(project, "T-0002")[:12], "--findings",
          json.dumps(found), who=RV))
    ok(rl("review", "request", "T-0002", who=S))  # the round ended: a new one on the same work
    material = ok(rl("pack", who="reviewer-RV-0002")).split("## Material")[1]
    earlier = material.split("open findings of earlier rounds of this task")[1]
    assert "RV-0001#F4 method/high: finding 4:" in earlier  # whole, with its text
    assert earlier.index("RV-0001#F4 method/high") < earlier.index("RV-0001#F1 ")  # and it has the first slot
    assert earlier.count("RV-0001#F") >= 3


def test_a_medium_finding_without_a_slot_is_named_with_its_severity_in_the_cut_note():
    left = [({"id": "RV-0001"}, {"n": n, "category": "method", "severity": sev, "text": "x" * 190})
            for n, sev in enumerate(["low", "low", "medium", "high", "medium", "low", "high"], 1)]
    blocks = pack._earlier_findings(left, "this task", "[]")
    kept = [x for b in blocks if b.level == KEEP for x in b.lines if "#F" in x]
    assert [re.search(r"#F(\d+) \w+/(\w+)", x).groups() for x in kept] == [("4", "high"), ("7", "high"), ("3", "medium")]
    text = pack._fit(blocks, 520)
    assert re.search(r"\(cut \d+ lines?: .*RV-0001#F5\(medium\)", text), text  # the medium one that got no slot
    assert "F1(" not in text.split("(cut")[1]  # a low note is named without a severity


# -- a section that cannot be built costs only itself ----------------------------------------------------------------------


def test_a_failing_stage_read_is_one_line_and_the_scientists_pack_is_there(project, rl, monkeypatch):
    flow.approved(project, rl)
    monkeypatch.setattr(pack, "_stages", lambda tx, routes: (_ for _ in ()).throw(KeyError("a stage that cannot be read")))
    code, out, err = rl("pack", who=S)
    assert code == 0, err  # not an error of the whole command
    assert "this section could not be built: KeyError: 'a stage that cannot be read'; rl hypothesis list" in out
    assert "## Hypothesis task card" in out and "## Your inbox" in out and "Role: scientist" in out


def test_an_unreadable_brief_costs_only_its_own_block_in_a_design_review(project, rl, monkeypatch):
    from smooth_research import documents
    flow.designed(project, rl)
    brief = project.project.root / "brief.md"
    brief.write_text("# Brief\n\nwhat the experiment is for\n")
    ok(rl("experiment", "set", "E-0001", "--brief", str(brief), who=S))
    ok(rl("task", "test", "T-0002", who=S))
    ok(rl("review", "request", "T-0002", who=S))
    real = documents.read

    def denied(*a, **k):
        raise PermissionError("the brief is not readable")
    monkeypatch.setattr(documents, "read", denied)
    material = ok(rl("pack", who=RV)).split("## Material")[1].split("\n## ")[0]
    assert "unreadable (the brief is not readable)" in material  # its own line
    assert "commit under review:" in material and "tests recorded at" in material and "test pass:" in material
    monkeypatch.setattr(documents, "read", real)
    # and with a failing gate or test reader the other pieces stay
    from smooth_research import tasks
    for module, name in ((pack, "_gate_lines"), (tasks, "test_record_lines")):
        with monkeypatch.context() as broken:
            broken.setattr(module, name, lambda *a, **k: (_ for _ in ()).throw(ValueError(f"{name} broke")))
            text = ok(rl("pack", who=RV)).split("## Material")[1].split("\n## ")[0]
        assert f"this section could not be built: ValueError: {name} broke" in text
        assert "commit under review:" in text and "semantic tests:" in text


# -- review point 2, round 2 ---------------------------------------------------------------------------------------------


def long_routes(n: int, statement: int = 550) -> str:
    out = "why: many routes with long statements.\nhypotheses:\n"
    for k in range(1, n + 1):
        words = (f"Claim {k} says the estimate holds across all of the seeds and splits of setting {k}, supported if it does. "
                 * 12)[:statement]
        out += (f"  - key: r{k}\n    kind: main\n    title: Claim {k} holds under condition {k}\n"
                f"    statement: {words}\n    purpose: whether claim {k} holds\n    source: docs/plan.md § Averaging\n"
                "    cost: about 0.01 cpu·h\n    tier: low\n")
    return out


def test_a_hypothesis_task_of_24_targets_with_long_statements_still_fits_the_scientists_cap(project, rl):
    """The targets are what folds: the card's head (task, constraints, the commands) stays, and the pack is held at the real
    entry. Before, the targets could not give way and the pack was 26,229 of 17,500."""
    flow.tree(project, rl, draft=long_routes(24))
    ok(rl("tree", "receive", "D-0001", who=C))
    ok(rl("phase", "create", "--title", "Phase 1", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", ",".join(f"H-{n:04d}" for n in range(1, 25)), "--priority",
          "1", "--envelope", "about 1 cpu·h", "--reason", "one budget for all", "--phase", "PH-0001", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    text = within(rl, S)
    card = text.split("## Hypothesis task card")[1].split("\n## ")[0]
    assert "T-0001" in card  # the head of the card stays whole
    assert all(f"H-{n:04d} H{n}:" in card for n in range(1, 25))  # every target is still named, shortened
    found = [c for c in cuts(card) if c[2].startswith("rl show H-0001|H-0002|H-0003")]
    assert found and found[0][0] >= 24, cuts(card)  # what went (statements, scopes, sources) is counted and has its command
    assert card.count("  tier: ") == 24  # and the tier of each: what the scientist answers for


def test_a_conclusion_review_with_32_undispatched_experiments_still_fits_and_keeps_the_evidences_design(project, rl):
    """The draft's own evidence and the sealed designs come first; those not dispatched are said to be drafts, never "sealed
    design … at -"; the whole pack is held at the real entry (it was 11,838 of 9,800)."""
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated both arms", "--means", "averaging helps here", who=S))
    for n in range(2, 34):  # thirty-two more experiments of the route, each with a task, none dispatched
        ok(rl("experiment", "add", "--title", f"Follow-up {n}", "--question", f"is follow-up {n} better? " + "and by how much "
              * 8, "--hypotheses", "H-0001", "--motivated-by", "D-0002", who=S))
        ok(rl("task", "create", "--kind", "execute", "--title", f"Run {n}", "--experiment", f"E-{n:04d}", "--estimate",
              "0.01 cpu·h", who=S))
    from smooth_research.research import sealed_copy
    with project.write() as tx:  # one of them was dispatched meanwhile: its design is sealed on its task
        exp = tx.require("E-0033")
        tx.update("T-0034", {"sealed_design": {**sealed_copy(exp), "design_commit": "d" * 40}})
    ok(rl("review", "request", "D-0003", who=S))
    text = within(rl, "reviewer-RV-0002")
    material = text.split("## Material")[1].split("\n## ")[0]
    assert "sealed design E-0001@" in material  # the design of the evidence the draft cites is first, and whole
    order = [material.index(x) for x in ("sealed design E-0001@", f"sealed design E-0033@1 at {'d' * 12}",
                                         "design (not dispatched) E-0002@1")]
    assert order == sorted(order), order  # the cited design, then another sealed one, then the drafts
    assert not re.search(r"sealed design E-\d+@\d+ at -", material)  # a design not dispatched is no sealed design
    assert material.index("sealed design E-0001@") < (material.index("design (not dispatched)")
                                                      if "design (not dispatched)" in material else 10 ** 9)
    shown = re.findall(r"design \(not dispatched\) (E-\d+)", material)
    folded = [c for c in cuts(material) if c[2].startswith("rl show T-")]
    assert shown or folded  # what is left of them is either listed as drafts or counted with where they are
    assert "answer with --at D-0003" in text



def test_a_block_that_must_be_kept_and_cannot_be_shortened_folds_into_a_note_with_every_id_and_where_to_read():
    rows = [f"design (not dispatched) E-{n:04d}@1: " + "a question that goes on " * 7 for n in range(2, 42)]
    card = Block("Material", ["answer with --at D-0003"], KEEP)
    fitted = pack._fit([card, Block("Material", rows, KEEP, "rl show T-0001", fold=True)], 600)
    assert len(fitted) <= 600 and "answer with --at D-0003" in fitted
    found = CUT.search(fitted)
    assert found and found[3] == "rl show T-0001"
    assert int(found[1]) + fitted.count("design (not dispatched)") == 40  # what is not shown is counted: none vanishes
    assert found[2].split()[:2] == ["E-0002@1", "E-0003@1"] and re.search(r"\+\d+ more$", found[2])  # the ids, ten, then a count


def named_everywhere(text: str, prefix: str) -> set[str]:
    """The ids of one prefix a pack shows in its lines or names in a cut note (a range names every id between its ends)."""
    seen = set(re.findall(rf"\b{prefix}-\d+\b", text))
    for lo, hi in re.findall(rf"\b({prefix}-\d+)\.\.({prefix}-\d+)\b", text):
        first, last = int(lo.split("-")[1]), int(hi.split("-")[1])
        seen |= {f"{prefix}-{n:04d}" for n in range(first, last + 1)}
    return seen


def test_a_draft_resting_on_many_rejected_results_names_every_one_of_them_in_ranges(project, rl):
    """18 rejected results of the one evidence were named only up to the tenth, and the eleventh was gone from the pack."""
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated both arms", "--means", "averaging helps here", who=S))
    ok(rl("review", "request", "D-0003", who=S))
    with project.write() as tx:
        for n in range(101, 501):  # four hundred results the evidence is drawn from, all rejected for one calibration problem
            tx.create("Result", {"id": f"RES-{n:04d}", "attempt_id": "ATT-0001-1", "request_id": f"bulk{n}", "revision": 1,
                                 "status": "rejected", "rejected_reason": "the calibration was wrong " * 8, "usable": False,
                                 "manifest": {}, "manifest_digest": "m"})
            tx.link("from_result", "EV-0001", f"RES-{n:04d}")
    text = within(rl, "reviewer-RV-0002")
    assert "the draft rests on what no longer holds" in text
    assert {f"RES-{n:04d}" for n in range(101, 501)} <= named_everywhere(text, "RES")  # none is lost to a fixed number
    assert re.search(r"\(cut \d+ lines: RES-0101\.\.RES-\d{4}; rl show D-0003\)", text)  # the ones that did not fit: a range


def test_a_cut_note_compresses_consecutive_ids_and_names_ten_entries_then_how_many_more():
    gone = [f"RES-{n:04d} was rejected: " + "z" * 200 for n in range(1, 19)]
    note = pack._note(Block("Material", [], USEFUL, "rl show D-0003"), gone)
    assert note == "(cut 18 lines: RES-0001..RES-0018; rl show D-0003)"
    apart = [f"RES-{n:04d} was rejected" for n in range(1, 60, 3)] + ["H-0004 a hypothesis"]
    note = pack._note(Block("Material", [], USEFUL, "rl show D-0003"), apart)
    assert note.startswith("(cut 21 lines: RES-0001 RES-0004 RES-0007") and re.search(r"\+11 more; rl show D-0003\)$", note)
    mixed = [f"RV-0001#F{n} method/{'low' if n % 2 else 'medium'}: text" for n in range(1, 31)]  # medium ones lead, marked
    named = pack._note(Block("Findings", [], USEFUL, "rl show RV-0001"), mixed)
    assert re.match(r"\(cut 30 lines: RV-0001#F2\(medium\) RV-0001#F4\(medium\)", named)


def test_a_test_output_keeps_its_end_when_the_pack_has_no_room_and_a_dropped_line_is_counted(project, rl, monkeypatch):
    """The runner's count is at the end of its output: with room for little the pack keeps that, and says what it did not."""
    flow.designed(project, rl)
    command = "python3 -c \"print('collecting ' + 'x' * 300); print('2 passed, 579 deselected in 0.41s')\""
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", command, who=S))
    ok(rl("task", "test", "T-0002", who=S))
    ok(rl("task", "test", "T-0002", who=S))
    ok(rl("review", "request", "T-0002", who=S))
    roomy = ok(rl("pack", who=RV))
    assert roomy.count("2 passed, 579 deselected in 0.41s") >= 2 and "(cut" not in roomy.split("## Material")[1].split("\n## ")[0]
    def material_at(slack: int) -> str:
        monkeypatch.setitem(pack.CAPS, "reviewer", len(roomy) - slack)
        text = ok(rl("pack", who=RV))
        assert len(text) <= len(roomy) - slack
        return text.split("## Material")[1].split("\n## ")[0]
    squeezed = material_at(300)  # shortened: each record keeps its result line and the end of its output
    assert squeezed.count("test pass:") == 2 and squeezed.count("| 2 passed, 579 deselected in 0.41s") == 2
    assert "collecting " + "x" * 300 not in squeezed
    tightest = material_at(700)  # a record is folded away: counted, with where to read it
    assert tightest.count("test pass:") == 1 and tightest.count("| 2 passed, 579 deselected in 0.41s") == 1
    assert "(cut 1 line; rl show T-0002)" in tightest  # a record is one line when shortened


def findings_of(counts: dict[str, int], words: int = 10) -> list[dict]:
    """High, then medium, then low findings in the order a reviewer may record them: the severity is by number here."""
    out = []
    for severity, n in counts.items():
        out += [{"category": "method", "severity": severity, "text": f"{severity} {len(out) + k + 1}: " + "it is wrong in this way " * words,
                 "loc": "src/avg/sim.py"} for k in range(n)]
    return out


def two_turns(project, rl, first: list[dict]) -> None:
    """RV-0001 fails with `first`, a commit follows, the recheck fails again: the round ends with those findings open."""
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", flow.head(project, "T-0002")[:12], "--findings",
          json.dumps(first), who="reviewer-RV-0001"))
    wt = flow.worktree(project, "T-0002")
    (wt / "n.txt").write_text("x\n")
    flow.git(wt, "add", "-A")
    flow.git(wt, "commit", "-qm", "fix")
    ok(rl("task", "test", "T-0002", who=S))
    ok(rl("review", "request", "T-0002", "--recheck-of", "RV-0001", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", flow.head(project, "T-0002")[:12], "--findings",
          json.dumps(findings_of({"low": 1})), who="reviewer-RV-0001"))


def test_earlier_rounds_findings_fill_the_slots_by_severity_and_a_cut_names_the_high_and_medium_first(project, rl):
    """Three high, 25 medium and 20 low left open by an earlier round: the new round's pack keeps the high ones whole, and what
    the cut takes of the medium ones is named with its severity (before, the note named only the last low ones)."""
    flow.designed(project, rl)
    two_turns(project, rl, findings_of({"low": 20, "medium": 25, "high": 3}, words=6))  # low first, as a reviewer may write them
    ok(rl("review", "request", "T-0002", who=S))  # the third round
    text = within(rl, "reviewer-RV-0002")
    earlier = text.split("open findings of earlier rounds of this task")[1].split("\n\n")[0]
    high = [f for f in re.findall(r"RV-0001#F(\d+) method/high", earlier)]
    assert len(high) == 3  # all three high findings are whole lines, before any medium or low one
    first = re.findall(r"RV-0001#F\d+ method/(\w+):", earlier)
    assert first[:3] == ["high"] * 3 and first.index("medium") < (first.index("low") if "low" in first else 10 ** 9)
    note = re.search(r"\(cut (\d+) lines: ([^;]*); rl show RV-x\)", earlier)
    assert note, earlier
    named = note[2].split()
    assert any("(medium)" in x for x in named[:3])  # the medium ones the cut took come first, with their severity
    assert not any(re.fullmatch(r"RV-0001#F\d+", x) for x in named[:1])  # not a low one before them


@pytest.mark.parametrize("medium, low", [(5, 48), (25, 30)])
def test_this_rounds_one_high_finding_is_kept_before_a_flood_of_low_ones_for_the_reviewer_and_the_researcher(project, rl,
                                                                                                            medium, low):
    flow.designed(project, rl)
    ok(rl("review", "request", "T-0002", who=S))
    flood = findings_of({"medium": medium, "high": 1, "low": low}, words=8)  # the one high finding, F6 or F26, after the medium
    high = medium + 1
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", flow.head(project, "T-0002")[:12], "--findings",
          json.dumps(flood), who="reviewer-RV-0001"))
    ok(rl("review", "request", "T-0002", "--recheck-of", "RV-0001", who=S))
    reviewer = within(rl, "reviewer-RV-0001")
    so_far = reviewer.split("## Findings so far")[1].split("\n## ")[0]
    assert f"RV-0001#F{high} method/high/" in so_far  # the high one, whole, before any other
    assert so_far.index(f"RV-0001#F{high} ") < so_far.index("method/medium/")
    assert all(f"RV-0001#F{n} method/medium/" in so_far for n in range(1, 6))  # the first medium ones with it, before the low
    assert re.search(r"\(cut \d+ lines", so_far)  # the low ones that did not fit are counted
    lows = [int(n) for n in re.findall(r"RV-0001#F(\d+) method/low", so_far)]
    assert lows == sorted(lows)  # of the low ones, those that stay are the first: what is cut is the end
    ok(rl("task", "dispatch", "T-0002", "--note", "x", who=S))
    researcher = within(rl, R)
    open_ones = researcher.split("## Open review rounds and findings")[1].split("\n## ")[0]
    assert f"RV-0001#F{high} method/high" in open_ones  # the high one, with its text, in the researcher's pack too
    assert open_ones.index(f"RV-0001#F{high} ") < (open_ones.index("method/low") if "method/low" in open_ones else 10 ** 9)
    assert all(f"RV-0001#F{n} " in open_ones for n in range(1, 4))


def test_a_cut_design_brief_names_the_version_the_round_was_asked_for_and_its_command_reads_that_version(project, rl,
                                                                                                         monkeypatch):
    """The brief was updated after the request: `rl show DOC-x` is the new version, and the note must give the old one."""
    flow.designed(project, rl)
    brief = project.project.root / "brief.md"
    brief.write_text("# Brief\n\nEvaluate on the held-out set. " + "A long design document about the experiment. " * 120)
    ok(rl("experiment", "set", "E-0001", "--brief", str(brief), who=S))
    ok(rl("review", "request", "T-0002", who=S))
    roomy = ok(rl("pack", who=RV))
    assert "Evaluate on the held-out set." in roomy
    brief.write_text("# Brief\n\nEvaluate on the training set. " + "A long design document about the experiment. " * 120)
    ok(rl("experiment", "set", "E-0001", "--brief", str(brief), who=S))  # a second version of the same document, after the request
    monkeypatch.setitem(pack.CAPS, "reviewer", len(roomy) - 1500)
    text = within(rl, RV)
    note = next((c for c in cuts(text) if re.search(r"rl show DOC-\d+@\d+$", c[2])), None)
    assert note, cuts(text)
    assert re.search(r"DOC-\d+@1", note[1]) and note[2].endswith("@1")  # the version asked for, in the note and in the command
    code, out, err = rl(*note[2].split()[1:])  # the command the pack printed
    assert code == 0, err
    assert "Evaluate on the held-out set." in out and "training set" not in out
    assert pack.ID.fullmatch("DOC-0004@1") and pack.ID.search("see DOC-0004@12 now")[0] == "DOC-0004@12"


# -- review point 2, round 3 ---------------------------------------------------------------------------------------------


def squeezed(rl, who: str, monkeypatch, full: int, slack: int) -> str:
    """The pack of `who` with its cap `slack` characters under the roomy pack's length (the cap is held where it can be)."""
    monkeypatch.setitem(pack.CAPS, who.split("-")[0], full - slack)
    return ok(rl("pack", who=who))


def section(text: str, title: str) -> str:
    return text.split(f"## {title}")[1].split("\n## ")[0] if f"## {title}" in text else ""


def test_when_tests_fold_the_newest_result_is_the_last_to_go_and_stays_with_its_output(project, rl, monkeypatch, tmp_path):
    """A pass, then a fail of the same command at the same commit: with no room the old pass goes, never the fail or its output."""
    flow.designed(project, rl)
    flag = tmp_path / "broken"
    command = f"test -f {flag} && {{ echo 'collecting'; echo '1 failed calibration'; exit 1; }}; echo '2 passed calibration'"
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", command, who=S))
    ok(rl("task", "test", "T-0002", who=S))  # passes
    flag.write_text("x")
    rl("task", "test", "T-0002", who=S)  # fails: recorded all the same
    ok(rl("review", "request", "T-0002", who=S))
    full = len(ok(rl("pack", who=RV)))
    states = []
    for slack in range(0, 2400, 60):
        records = section(squeezed(rl, RV, monkeypatch, full, slack), "Material")
        states.append((slack, "test pass:" in records, "test fail:" in records))
        if "test pass:" in records:
            assert "test fail:" in records, slack  # the older pass is never alone
        if "test fail:" in records:
            newest = records[records.index("test fail:"):].split("test pass:")[0]  # the fail's record: newest first
            assert "1 failed calibration" in newest, slack  # its result and its output are one record: they stay together
    assert any(fail and not passed for _, passed, fail in states), states  # and there is room where only the fail stays
    assert any(passed and fail for _, passed, fail in states)


def test_when_findings_fold_the_one_high_finding_is_the_last_to_go(project, rl, monkeypatch):
    medium, low = 5, 10
    flow.designed(project, rl)
    ok(rl("review", "request", "T-0002", who=S))
    found = findings_of({"medium": medium, "high": 1, "low": low}, words=8)  # F6 is the only high one
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", flow.head(project, "T-0002")[:12], "--findings",
          json.dumps(found), who="reviewer-RV-0001"))
    ok(rl("review", "request", "T-0002", "--recheck-of", "RV-0001", who=S))
    full = len(ok(rl("pack", who="reviewer-RV-0001")))
    kept = []
    for slack in range(0, 5000, 100):
        text = squeezed(rl, "reviewer-RV-0001", monkeypatch, full, slack)
        so_far = section(text, "Findings so far")
        shown = {int(n) for n in re.findall(r"RV-0001#F(\d+) method/(?:medium|high)/", so_far)}
        kept.append(shown)
        if shown:
            assert medium + 1 in shown, (slack, shown)  # whatever is kept, the one high finding is
    assert any(shown == {medium + 1} for shown in kept), kept  # there is room where the high one is all that stays
    researcher_cut = None
    ok(rl("task", "dispatch", "T-0002", "--note", "x", who=S))
    full = len(ok(rl("pack", who=R)))
    for slack in range(0, 5000, 100):
        text = squeezed(rl, R, monkeypatch, full, slack)
        shown = {int(n) for n in re.findall(r"RV-0001#F(\d+) method/(?:medium|high)/", section(text, "Open review rounds and findings"))}
        if shown:
            assert medium + 1 in shown, (slack, shown)
        researcher_cut = researcher_cut or (len(shown) < 5 and shown)
    assert researcher_cut, "the researcher's findings were never folded: the sweep did not reach them"


def test_cited_evidence_is_shown_with_the_design_it_ran_under_not_the_one_the_task_was_dispatched_with_since(project, rl):
    """EV-0001 ran under E-0001@1; the task was dispatched again at revision 2 with another question: the evidence's design
    is revision 1 (the run saved it), and revision 2's question is not hung on it."""
    flow.dispatched(project, rl)
    r = "researcher-T-0002"
    res = [flow.run_arm(project, rl, "single"), flow.run_arm(project, rl, "mean3")]
    ok(rl("evidence", "add", "--task", "T-0002", "--summary", "mean3 error lower", "--level", "diagnostic",
          "--results", ",".join(res), who=r))
    with project.read() as tx:
        first = tx.require("T-0002")["sealed_design"]
    ok(rl("experiment", "set", "E-0001", "--question", "Does the second revision hold on the other split?",
          "--semantic-tests", "cd src/avg && python3 test_sim.py", "--reason", "another question", who=S))
    wt = flow.worktree(project, "T-0002")
    (wt / "research" / "work" / "T-0002" / "n.txt").write_text("x\n")
    flow.git(wt, "add", "-A")
    flow.git(wt, "commit", "-qm", "revision 2")
    ok(rl("task", "test", "T-0002", who=r))
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12],
          who="reviewer-RV-0002"))
    ok(rl("task", "dispatch", "T-0002", "--note", "again, revision 2", who=S))
    with project.read() as tx:
        assert tx.require("T-0002")["sealed_design"]["revision"] == 2 and first["revision"] == 1
    ok(rl("task", "deliver", "T-0002", "--conclusion", "mean3 lowers the error (EV-0001)", "--limitations", "one seed", who=r))
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated both arms", "--means", "averaging helps here", who=S))
    ok(rl("review", "request", "D-0003", who=S))
    material = section(ok(rl("pack", who="reviewer-RV-0003")), "Material")
    ev_line = next(x for x in material.splitlines() if "run RUN-" in x and "EV-0001" in x)
    assert ev_line.startswith(f"EV-0001 ran under sealed design E-0001@1 at {first['design_commit'][:12]} (run ")
    assert "Does the second revision hold" not in ev_line  # revision 2's question is not hung on revision 1's evidence
    assert "is mean3 better?" in ev_line  # the question the runs were sealed with (kept in the run), is
    with project.write() as tx:  # a run registered before runs kept it: no copy of that design is left to confirm the text
        for run in tx.all("Run"):
            spec = run["spec"]
            if spec.get("design"):
                tx.update(run["id"], {"spec": {**spec, "design": {k: v for k, v in spec["design"].items() if k != "question"}}})
    gone = next(x for x in section(ok(rl("pack", who="reviewer-RV-0003")), "Material").splitlines() if "run RUN-" in x)
    assert "cannot be confirmed" in gone and "is mean3 better?" not in gone and "Does the second" not in gone
    second = next(x for x in material.splitlines() if x.startswith("sealed design E-0001@2 at "))
    assert "Does the second revision hold" in second and "run " not in second  # the task's other design: background
    assert material.index(ev_line) < material.index(second)


def test_when_designs_fold_the_one_the_draft_cites_is_the_last_to_go_and_the_command_reads_its_task(project, rl, monkeypatch):
    """The draft cites EV-0001 (E-0001@1, task T-0002); 53 designs of the route are not dispatched. Folding takes the drafts
    from their end; the cited design stays, and a cut names the designs it took and a command that reads a task."""
    flow.delivered(project, rl)
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated both arms", "--means", "averaging helps here", who=S))
    for n in range(2, 55):
        ok(rl("experiment", "add", "--title", f"Follow-up {n}", "--question", f"is follow-up {n} better? " + "and by how much "
              * 8, "--hypotheses", "H-0001", "--motivated-by", "D-0002", who=S))
        ok(rl("task", "create", "--kind", "execute", "--title", f"Run {n}", "--experiment", f"E-{n:04d}", "--estimate",
              "0.01 cpu·h", who=S))
    ok(rl("review", "request", "D-0003", who=S))
    full = len(ok(rl("pack", who="reviewer-RV-0002")))
    folded = None
    for slack in range(0, 6000, 150):
        material = section(squeezed(rl, "reviewer-RV-0002", monkeypatch, full, slack), "Material")
        drafts = re.findall(r"design \(not dispatched\) (E-\d+)@1", material)
        if drafts:
            assert "sealed design E-0001@1 at " in material, (slack, len(drafts))  # a draft is never kept over the cited one
        if "sealed design E-0001@1 at " in material and len(drafts) < 53:
            folded = folded or (material, len(drafts))
    assert folded, "no cap in the sweep folded the drafts while the cited design stayed"
    material, shown = folded
    note = next(c for c in cuts(material) if c[2].startswith("rl show T-0002"))  # the fetch reads the cited design's task first
    assert re.search(r"E-00\d\d@1", note[1]) and shown + int(note[0]) >= 53  # the designs it took are named with revisions


def stage_route(n: int) -> str:
    stages = "".join(f"""\
  - key: s{k}
    kind: stage
    parent: {'route' if k == 1 else f's{k - 1}'}
    title: Stage {k} of the route
    statement: {f"Gate {k} of the route, passed if the estimate holds across all of the seeds and failed if it does not. " * 3}
    purpose: whether stage {k} passes
    source: docs/plan.md § Averaging
    cost: about 0.01 cpu·h
""" for k in range(1, n + 1))
    return f"""\
why: one route with {n} stages
hypotheses:
  - key: route
    kind: main
    title: The route
    statement: A claim with its decision rule.
    purpose: whether it holds
    source: docs/plan.md § Averaging
    cost: about 0.05 cpu·h
    tier: low
""" + stages


def test_a_design_review_of_an_experiment_testing_twelve_stages_fits_and_shows_the_latest_test_summary(project, rl, monkeypatch):
    """The gate section was one block that could not fold: with twelve stages the two test records went and the pack passed its
    cap (10,125 of 9,800). Now each stage is its id, its gate cut short and its prior verdict, and the repeats are one line."""
    stages = ",".join(f"H-{k:04d}" for k in range(2, 14))
    flow.designed(project, rl, draft=stage_route(12), hypotheses=stages)
    ok(rl("experiment", "set", "E-0001", "--semantic-tests", "echo '581 collected, 2 passed calibration'", who=S))
    ok(rl("task", "test", "T-0002", who=S))
    ok(rl("task", "test", "T-0002", who=S))
    ok(rl("review", "request", "T-0002", who=S))
    for n in range(6):  # six questions waiting
        ok(rl("discuss", "RV-0001", "--text", f"open question {n}: " + "why this gate and not another " * 8, who=S))
    text = within(rl, RV)
    material = section(text, "Material")
    assert "2 passed calibration" in material and material.count("test pass:") >= 1  # the test counts are in the pack
    gates = [x for x in material.splitlines() if x.startswith("tests the stage ") or x.startswith("no prior verdict")
             or x.startswith("no stage before")]
    assert sum("H-00" in x for x in gates) >= 12  # every stage is still named
    assert material.count("no stage before it has a verdict") == 0  # the repeats are one line naming the stages
    assert "no stage before these has a verdict: " in material or "no prior verdict: " in material


def test_the_gate_section_is_one_short_line_per_stage_when_the_pack_is_tight_and_names_each_stage_once(project, rl, monkeypatch):
    stages = ",".join(f"H-{k:04d}" for k in range(2, 14))
    flow.designed(project, rl, draft=stage_route(12), hypotheses=stages)
    ok(rl("review", "request", "T-0002", who=S))
    roomy = ok(rl("pack", who=RV))
    full_gate = [x for x in section(roomy, "Material").splitlines() if x.startswith("tests the stage ")]
    assert len(full_gate) == 12 and all("its gate: " in x for x in full_gate)  # in full: each stage's gate, as before
    assert section(roomy, "Material").count("no stage before these has a verdict: ") == 1
    tight = section(squeezed(rl, RV, monkeypatch, len(roomy), 2500), "Material")
    short = [x for x in tight.splitlines() if x.startswith("tests the stage ")]
    assert short and all("; gate: " in x and "its gate" not in x for x in short)  # shortened: the id and a cut gate
    assert all(re.search(r"\(H-\d{4}\)", x) for x in short)


# -- the final recheck -------------------------------------------------------------------------------------------------


def edited_then_sealed(project, rl, redispatch: bool) -> str:
    """RV-0001 reviews the training-data question at E-0001@1; the question is edited to held-out within the same revision;
    RV-0002 passes it and the task is dispatched; EV-0001 is drawn from two runs; with redispatch the task is dispatched
    again at revision 2. The scientist then drafts the verdict on EV-0001 and asks for its review; returns that review's id."""
    r = "researcher-T-0002"
    flow.designed(project, rl)
    ok(rl("experiment", "set", "E-0001", "--question", "Does it work on training data?", who=S))
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12], who="reviewer-RV-0001"))
    ok(rl("experiment", "set", "E-0001", "--question", "Does it work on held-out data?", who=S))  # still revision 1
    with project.read() as tx:
        assert tx.require("E-0001")["revision"] == 1
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12], who="reviewer-RV-0002"))
    ok(rl("task", "dispatch", "T-0002", "--note", "both arms", who=S))
    res = [flow.run_arm(project, rl, "single"), flow.run_arm(project, rl, "mean3")]
    ok(rl("evidence", "add", "--task", "T-0002", "--summary", "mean3 error lower", "--level", "diagnostic",
          "--results", ",".join(res), who=r))
    wt = flow.worktree(project, "T-0002")
    flow.git(wt, "add", "research/work/T-0002")
    flow.git(wt, "commit", "-qm", "results")
    if redispatch:
        ok(rl("experiment", "set", "E-0001", "--question", "Does it generalise to a new split?", "--reason", "another question",
              who=S))
        ok(rl("task", "test", "T-0002", who=r))
        ok(rl("review", "request", "T-0002", who=S))
        ok(rl("review", "answer", "RV-0003", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12],
              who="reviewer-RV-0003"))
        ok(rl("task", "dispatch", "T-0002", "--note", "again, revision 2", who=S))
    ok(rl("task", "test", "T-0002", who=r))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "mean3 lowers the error (EV-0001)", "--limitations", "one seed", who=r))
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated both arms", "--means", "averaging helps here", who=S))
    return json.loads(ok(rl("--json", "review", "request", "D-0003", who=S)))["id"]


def strip_saved_questions(project) -> None:
    with project.write() as tx:  # runs registered before they kept the question they were sealed with
        for run in tx.all("Run"):
            spec = run["spec"]
            if spec.get("design"):
                tx.update(run["id"], {"spec": {**spec, "design": {k: v for k, v in spec["design"].items() if k != "question"}}})


def test_a_question_edited_within_a_revision_is_the_one_the_run_was_sealed_with_not_the_one_a_review_saw(project, rl):
    review = edited_then_sealed(project, rl, redispatch=True)
    line = next(x for x in section(ok(rl("pack", who=f"reviewer-{review}")), "Material").splitlines()
                if x.startswith("EV-0001 ran under"))
    assert "Does it work on held-out data?" in line and "training data" not in line  # the sealed question, not RV-0001's
    strip_saved_questions(project)  # an older run: nothing sealed at revision 1 is kept any more (the task is at revision 2)
    older = next(x for x in section(ok(rl("pack", who=f"reviewer-{review}")), "Material").splitlines()
                 if x.startswith("EV-0001 ran under"))
    assert "training data" not in older and "held-out" not in older and "cannot be confirmed" in older
    assert "E-0001@1 at " in older and "(run RUN-" in older  # the version, the commit and the run are still there


def test_an_older_run_takes_its_question_from_a_copy_that_matches_its_design_commit(project, rl):
    review = edited_then_sealed(project, rl, redispatch=False)
    strip_saved_questions(project)
    line = next(x for x in section(ok(rl("pack", who=f"reviewer-{review}")), "Material").splitlines()
                if x.startswith("EV-0001 ran under"))
    assert "Does it work on held-out data?" in line and "training data" not in line  # the task's sealed copy matches its commit


def run_once(project, rl, arm: str, seed: int, tag: str) -> str:
    """flow.run_arm with request ids that carry a tag: the same arm and seed run again under another revision."""
    r = "researcher-T-0002"
    att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", f"r-{tag}-{arm}-{seed}", "--arm", arm,
                           "--seed", seed, "--config", json.dumps({"k": 3 if arm == "mean3" else 1}), "--minutes", 1,
                           who=r)))["attempt"]
    wt = flow.worktree(project, "T-0002")
    out = wt / "research" / "work" / "T-0002" / f"{tag}-{arm}-{seed}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    import subprocess
    subprocess.run(["python3", "sim.py", "--arm", arm, "--seed", str(seed), "--out", str(out)], cwd=wt / "src" / "avg", check=True)
    ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success", who=r))
    return json.loads(ok(rl("--json", "run", "import-result", "--attempt", att, "--request-id", f"i-{tag}-{arm}-{seed}",
                            "--manifest", out.read_text(), who=r)))["result"]


def test_each_cited_evidence_names_its_own_design_when_one_design_holds_four_of_eight(project, rl):
    """Two revisions, two arms and two seeds each: eight runs, eight evidence with interleaved ids. Before, each design line
    listed three ids and a "+1 more", and the evidence lines named no design."""
    r = "researcher-T-0002"
    flow.dispatched(project, rl)
    first = [run_once(project, rl, arm, seed, "a") for arm in ("single", "mean3") for seed in (0, 1)]
    wt = flow.worktree(project, "T-0002")
    flow.git(wt, "add", "research/work/T-0002")
    flow.git(wt, "commit", "-qm", "revision 1 results")
    ok(rl("experiment", "set", "E-0001", "--question", "Does the second revision hold on the other split?",
          "--semantic-tests", "cd src/avg && python3 test_sim.py", "--reason", "another question", who=S))
    ok(rl("task", "test", "T-0002", who=r))
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12], who="reviewer-RV-0002"))
    ok(rl("task", "dispatch", "T-0002", "--note", "again, revision 2", who=S))
    second = [run_once(project, rl, arm, seed, "b") for arm in ("single", "mean3") for seed in (0, 1)]
    flow.git(wt, "add", "research/work/T-0002")
    flow.git(wt, "commit", "-qm", "revision 2 results")
    for one, two in zip(first, second):  # EV-0001 (revision 1), EV-0002 (revision 2), EV-0003 (revision 1), ...
        for result in (one, two):
            ok(rl("evidence", "add", "--task", "T-0002", "--summary", f"{result} error lower", "--level", "diagnostic",
                  "--results", result, who=r))
    ok(rl("task", "test", "T-0002", who=r))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "both revisions", "--limitations", "one seed", who=r))
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", ",".join(f"EV-{n:04d}" for n in range(1, 9)), "--did", "ran both revisions", "--means", "it holds",
          who=S))
    review = json.loads(ok(rl("--json", "review", "request", "D-0003", who=S)))["id"]
    material = section(ok(rl("pack", who=f"reviewer-{review}")), "Material")
    lines = {x.split(" ran under")[0]: x for x in material.splitlines() if " ran under sealed design " in x}
    assert sorted(lines) == [f"EV-{n:04d}" for n in range(1, 9)]  # a line for each evidence, none behind a "+N more"
    assert "more" not in "\n".join(lines.values()).replace("(+", "")
    for n in range(1, 9):
        revision = 1 if n % 2 else 2  # interleaved: odd evidence is revision 1's, even is revision 2's
        line = lines[f"EV-{n:04d}"]
        assert f"sealed design E-0001@{revision} at " in line, line
        assert ("Does the second revision hold" in line) == (revision == 2)  # and the question that revision was sealed with
        assert re.search(r"\(run RUN-\d+; task T-0002\)", line)  # the evidence's own run
    with project.read() as tx:  # the run each evidence is drawn from is the one its own line names
        for n in range(1, 9):
            [res] = [e["id"] for e in tx.out(f"EV-{n:04d}", "from_result")]
            run = tx.require(tx.require(tx.require(res)["attempt_id"])["run_id"])["id"]
            assert f"(run {run}; task T-0002)" in lines[f"EV-{n:04d}"]


def test_a_new_runs_saved_question_does_not_make_a_retry_of_an_older_run_a_different_run():
    from smooth_research import runs
    old = {"arm": "a", "design": {"experiment": "E-0001", "revision": 1, "design_commit": "c" * 40}}
    new = {"arm": "a", "design": {**old["design"], "question": "Does it work on held-out data?"}}
    assert runs._comparable(old, new) == runs._comparable(new, old)  # (what repeats is the design, not its saved text)
    other = {"arm": "a", "design": {**new["design"], "revision": 2}}
    assert runs._comparable(new, new) != runs._comparable(other, other)  # a run of another revision is still a new run
