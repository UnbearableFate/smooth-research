"""rl status groups the flags it shows by their cause (design 2026-12-07, 7): the same code with the same text on many
records is one line that names them all, another text is another line, a flag settled later is counted apart; the
records, rl show and the history are as they were."""

import re

import flow
from flow import ok

from smooth_research import flags as flagmod

SAME = ("finalized: the design identifier changed, the protected scope did not: no review of this design stands "
        "(a method change was not asked for)")
OTHER = "the configuration inside the protected scope was changed after the review: no review covers it"


def run(tx, n: int, *flags: dict) -> None:
    tx.create("Run", {"id": f"RUN-{n:04d}", "task_id": "T-0002", "category": "evidence", "request_id": f"r{n}",
                      "spec": {"arm": "a"}, "spec_digest": "d", "attempt_count": 1, "flags": list(flags)})


def expand(text: str) -> list[str]:
    """The ids a status line names, ranges opened: RUN-0119..0130, 0132..0300."""
    out, prefix = [], None
    for token in re.split(r",\s*", text):
        m = re.fullmatch(r"(?:([A-Z]+)-)?(\d+)(?:\.\.(\d+))?", token.strip())
        prefix = m[1] or prefix
        first, last = int(m[2]), int(m[3] or m[2])
        out += [f"{prefix}-{n:0{len(m[2])}d}" for n in range(first, last + 1)]
    return out


def test_181_flags_of_one_cause_are_one_line_with_every_member_and_another_cause_has_its_own(project, rl):
    flow.designed(project, rl)  # T-0002 exists for the runs to belong to
    members = [n for n in range(119, 301) if n != 131]  # 181 runs: RUN-0119..0130, 0132..0300
    with project.write() as tx:
        for n in members:
            run(tx, n, flagmod.entry("unreviewed", SAME, "researcher-T-0002"))
        run(tx, 18, flagmod.entry("unreviewed", OTHER, "researcher-T-0002"))
        tx.create("Ticket", {"id": "RV-0009", "kind": "review", "status": "passed", "review_kind": "design",
                             "task_id": "T-0002", "requested_by": "scientist-H1", "findings": [{"n": 1, "category": "method", "severity": "medium",
                                                                "status": "fixed", "text": "x"}]})
        run(tx, 301, flagmod.entry("open-findings", "open RV-0009#F1 method/medium/open", "cli",
                                   {"findings": ["RV-0009#F1"]}))
    status = ok(rl("status"))
    flagged = status.split("not done by the process")[1].split("work but no open session")[0]
    assert flagged.startswith(" (182):")  # the flags not settled: 181 and 1
    lines = [x.strip() for x in flagged.splitlines()[1:] if x.strip()]
    same = [x for x in lines if SAME in x]
    assert len(same) == 1 and "181 flags on 181 record(s): RUN-0119..0130, 0132..0300" in same[0]
    assert "(rl show RUN-0119)" in same[0]
    named = expand(re.search(r"record\(s\): (.+?) \(rl show", same[0])[1])
    assert named == [f"RUN-{n:04d}" for n in members] and len(set(named)) == 181  # the members, one by one
    other = [x for x in lines if OTHER in x]
    assert len(other) == 1 and other[0].startswith("RUN-0018 [unreviewed] ")  # a cause of its own, with who and when
    assert not [x for x in lines if "open-findings" in x and "settled" not in x]
    assert "1 settled later: rl show RUN-0301" in flagged  # counted apart
    assert len(lines) == 3  # two groups and the settled count: not 183 lines
    with project.read() as tx:  # the records are as written
        assert len(tx.require("RUN-0119")["flags"]) == 1 and len(tx.require("RUN-0018")["flags"]) == 1
    assert "[unreviewed]" in ok(rl("show", "RUN-0119"))


def test_two_flags_of_one_record_with_the_same_text_count_twice_but_name_the_record_once(project, rl):
    flow.designed(project, rl)
    with project.write() as tx:
        run(tx, 7, flagmod.entry("unreviewed", SAME, "a"), flagmod.entry("unreviewed", SAME, "b"))
        run(tx, 8, flagmod.entry("unreviewed", SAME, "c"))
    flagged = ok(rl("status")).split("not done by the process")[1].split("work but no open session")[0]
    assert "3 flags on 2 record(s): RUN-0007, 0008 (rl show RUN-0007)" in flagged


def test_the_ids_are_compressed_into_ranges_and_long_lists_say_how_many_more():
    ids = [f"RUN-{n:04d}" for n in (*range(119, 131), *range(132, 301))]
    assert flagmod.compress_ids(ids) == "RUN-0119..0130, 0132..0300"
    assert flagmod.compress_ids(["T-0003", "T-0001", "T-0002", "RV-0001", "RUN-0007", "RUN-0009"]) == \
        "RUN-0007, 0009, RV-0001, T-0001..0003"
    assert flagmod.compress_ids(["RUN-0001", "RUN-0002"]) == "RUN-0001, 0002"  # two in a row are no range
    many = [f"RUN-{n:04d}" for n in range(1, 2000, 2)]  # 1000 ids with no two in a row
    text = flagmod.compress_ids(many)
    assert len(text) < flagmod.GROUP_IDS_SHOWN + 40 and re.search(r"… \(\+\d+ more\)$", text)
    assert flagmod.compress_ids(["weird", "RUN-0001"]) == "RUN-0001, weird"


def test_only_the_latest_twenty_groups_are_listed(project, rl):
    flow.designed(project, rl)
    with project.write() as tx:
        for n in range(1, 26):
            run(tx, n, flagmod.entry("unreviewed", f"cause {n:02d}", "a"))
    flagged = ok(rl("status")).split("not done by the process")[1].split("work but no open session")[0]
    assert flagged.startswith(" (25):") and "cause 25" in flagged and "cause 06" in flagged and "cause 05" not in flagged
    assert "… 5 earlier group(s) of flags (5)" in flagged


def test_a_sparse_group_is_named_whole_in_the_json_and_the_line_says_where_to_find_them(project, rl):
    """181 members with no two in a row: the terminal line keeps its length (first members, how many more); rl --json
    status carries every record of the group."""
    import json
    flow.designed(project, rl)
    members = [n for n in range(1, 363, 2)]  # 181 runs, every other number
    with project.write() as tx:
        for n in members:
            run(tx, n, flagmod.entry("unreviewed", SAME, "researcher-T-0002"))
    line = next(x for x in ok(rl("status")).splitlines() if SAME in x)
    assert "181 flags on 181 record(s):" in line and re.search(r"\(\+\d+ more\)", line)
    assert "rl --json status lists every record of the group" in line and len(line) < 1200
    data = json.loads(ok(rl("--json", "status")))
    [group] = [g for g in data["flag_groups"] if g["text"] == SAME]
    assert group["flags"] == 181 and group["code"] == "unreviewed"
    assert group["records"] == [f"RUN-{n:04d}" for n in members]  # every member, whole
    assert expand(group["ranges"]) == group["records"] and "more)" not in group["ranges"]
    assert data["flags_settled_later"] == []
    assert "summary" in data  # the text is as it was


def test_a_group_that_fits_keeps_its_line_as_it_was(project, rl):
    flow.designed(project, rl)
    with project.write() as tx:
        for n in range(1, 6):
            run(tx, n, flagmod.entry("unreviewed", SAME, "a"))
    line = next(x for x in ok(rl("status")).splitlines() if SAME in x)
    assert line.strip().endswith("5 flags on 5 record(s): RUN-0001..0005 (rl show RUN-0001)")
