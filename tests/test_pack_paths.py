"""The paths a pack gives are the ones that open from where its session works (design 12-01, G1): the project's shared
files from the main checkout, in full; what a task made from that task's own checkout."""

from __future__ import annotations

import re
from pathlib import Path

import flow
from conftest import git
from flow import ok

from smooth_research import gitops

S = "scientist-H1"


def test_the_scientists_pack_gives_the_projects_shared_files_in_full_and_they_open_from_its_worktree(project, rl):
    flow.approved(project, rl)  # constraints written to the main checkout, uncommitted: the worktree does not have them
    wt = gitops.checkout_in(project.project, "T-0001")
    assert not (wt / "docs" / "constraints.md").exists()
    pack = ok(rl("pack", who=S))
    cons = re.search(r"constraints: (\S+)", pack).group(1)
    source = re.search(r"source: (\S+)", pack).group(1)
    assert Path(cons) == project.project.root / "docs" / "constraints.md" and Path(cons).is_absolute()
    assert Path(source) == project.project.root / "docs" / "plan.md" and Path(source).is_absolute()
    for path in (cons, source):  # as the session reads them, whatever its working directory is
        assert Path(path).is_file()


def test_a_missing_shared_file_is_said_to_be_missing(project, rl):
    flow.approved(project, rl)
    (project.project.root / "docs" / "constraints.md").unlink()
    assert re.search(r"constraints: \S+ \(not found\)", ok(rl("pack", who=S)))


def test_an_output_of_a_task_the_work_depends_on_is_named_as_delivered_whatever_directory_it_is_read_from(project, rl):
    flow.dispatched(project, rl)
    for arm in ("single", "mean3"):
        flow.run_arm(project, rl, arm)
    wt = flow.worktree(project, "T-0002")
    (wt / "research" / "work" / "T-0002" / "figure data.csv").write_text("x,1\n")  # a name with a space
    git(wt, "add", "research/work/T-0002")
    git(wt, "commit", "-qm", "results")
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "c", "--limitations", "l", "--outputs",
          "research/work/T-0002/mean3-0.json,research/work/T-0002/figure data.csv", who="researcher-T-0002"))
    ok(rl("task", "create", "--kind", "execute", "--title", "after", "--experiment", "E-0001", "--depends-on", "T-0002",
          "--estimate", "0.02 cpu·h", who=S))  # T-0003 waits on T-0002
    delivered = flow.head(project, "T-0002")
    pack = ok(rl("pack", who="researcher-T-0003"))
    shown = f"{delivered[:12]}:research/work/T-0002/mean3-0.json"
    assert f"as delivered: git show {shown}" in pack  # the object's own name: commit, path from the top of the repository
    quoted = f"'{delivered[:12]}:research/work/T-0002/figure data.csv'"
    assert f"git show {quoted}" in pack  # a space does not split it
    # the producer's worktree goes on (another analysis of the same output): the delivered file is what the command reads,
    # from the root and from any directory under it
    (wt / "research/work/T-0002/mean3-0.json").write_text('{"abs_error": 9.75}\n')
    git(wt, "commit", "-qam", "redone")
    (wt / "analysis").mkdir()
    (wt / "analysis" / "mean3-0.json").write_text('{"abs_error": 1.5}\n')  # the same name in another place
    for cwd in (wt, wt / "analysis", wt / "research"):
        for name, want in ((shown, "abs_error"), (quoted.strip("'"), "x,1")):
            read = git(cwd, "show", name)
            assert want in read and "9.75" not in read and "1.5" not in read, (cwd, name, read)
    assert str(wt / "research/work/T-0002/mean3-0.json") not in ok(rl("pack", who="researcher-T-0003"))  # not offered


def test_a_decision_that_decides_several_hypotheses_of_the_chain_is_one_line_of_the_scientists_pack(project, rl):
    flow.approved(project, rl)
    with project.write() as tx:  # the route decision of the tree decides the hypothesis and, here, a second one under it
        h2 = tx.next_id("Hypothesis")
        tx.create("Hypothesis", {"id": h2, "label": "H1.1", "title": "tails", "statement": "s", "purpose": "p",
                                 "evidence_status": "untested", "disposition": "active", "revision": 1})
        tx.link("derived_from", h2, "H-0001", primary=True)
        tx.link("decides", "D-0001", h2, revision=1)
        tx.link("targets", "T-0001", h2)
    pack = ok(rl("pack", who=S))
    assert pack.count("D-0001 [route/final") == 1


def test_a_researchers_pack_is_read_in_a_project_restored_away_from_its_repository(project, rl, tmp_path, monkeypatch):
    """rl restore into a directory that is no git repository: the records are all there, the repository is not. The pack
    says where the delivered file is (its commit and its path) and goes on with the rest (review point 5, third round)."""
    from smooth_research import snapshot
    flow.dispatched(project, rl)
    flow.run_arm(project, rl, "mean3")
    wt = flow.worktree(project, "T-0002")
    git(wt, "add", "research/work/T-0002")
    git(wt, "commit", "-qm", "results")
    ok(rl("task", "test", "T-0002", who="researcher-T-0002"))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "c", "--limitations", "l", "--outputs",
          "research/work/T-0002/mean3-0.json", who="researcher-T-0002"))
    ok(rl("task", "create", "--kind", "execute", "--title", "after", "--experiment", "E-0001", "--depends-on", "T-0002",
          "--estimate", "0.02 cpu·h", who=S))
    delivered = flow.head(project, "T-0002")
    snap = tmp_path / "snap"
    ok(rl("export", "--out", str(snap)))
    away = tmp_path / "away"
    snapshot.restore(str(snap), str(away))
    assert not (away / ".git").exists()
    monkeypatch.chdir(away)
    code, out, err = rl("pack", who="researcher-T-0003")
    assert code == 0, err
    assert f"delivered in {delivered[:12]}" in out and "git show" not in out.split("Outputs you depend on", 1)[1].split("\n\n")[0]
    assert "Task card" in out  # the rest of the pack is there
