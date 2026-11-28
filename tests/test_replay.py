"""Replays of what went wrong in two real projects after the 11-25 change (ownership design 2026-11-28, chapter 8):
better_muon (11-28, plugin 0.3.0) and latent-branch-recovery-smr (11-26/27). No real agent runs; herdr is the
FakeHerdr of test_watch.py. Each test asserts which sessions open, what is on whose to-do list, and that no flag
says who did a step."""

import json

import flow
import pytest
from conftest import git
from test_watch import FakeHerdr, opened  # noqa: F401  (the fake fixture below uses FakeHerdr)

from smooth_research import adapters, gitops, herdr, sessions, usage, watch

ok = flow.ok
C, S = "coordinator", "scientist-H1"


@pytest.fixture
def fake(monkeypatch):
    h = FakeHerdr()
    monkeypatch.setattr(herdr, "call", h.call)
    monkeypatch.setattr(herdr, "problem", lambda: None)
    monkeypatch.setattr(herdr, "read", lambda target: "")
    monkeypatch.setattr(adapters, "available", lambda entry: None)
    monkeypatch.setattr(usage, "low_hosts", lambda store: {})
    monkeypatch.setattr(watch, "start", lambda store: "the observer runs")  # rl resume: not under test here
    return h


def task(store, tid) -> dict:
    with store.read() as tx:
        return tx.require(tid)


def all_flags(store) -> list[str]:
    with store.read() as tx:
        return [f["code"] for t in tx.all("Task") for f in t.get("flags") or []]


def released(store, rl) -> None:
    """The tree of one hypothesis recorded and its hypothesis task T-0001 released to scientist-H1."""
    flow.tree(store, rl)
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "1", "--envelope",
          "about 50 node·h", "--reason", "the main claim", who=C))
    ok(rl("task", "release", "T-0001", who=C))


def prep(rl, title: str, needs: str = "", depends: tuple[str, ...] = ()) -> None:
    """A prep task of the scientist's: its done check passes once the files it needs and its own are there."""
    check = " && ".join(f"test -f {f}" for f in (needs.split() + [f"{title}.txt"]))
    ok(rl("task", "create", "--kind", "prep", "--title", title, "--requirement", f"{title}.txt", "--done-check",
          check, *(("--depends-on", ",".join(depends)) if depends else ()), who=S))


def build_and_deliver(store, rl, tid: str, title: str) -> None:
    wt = gitops.checkout_in(store.project, tid)
    (wt / f"{title}.txt").write_text(title)
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", title)
    ok(rl("task", "deliver", tid, "--conclusion", f"{title} made", "--limitations", "none",
          who=f"researcher-{tid}"))


def idle_list(rl) -> str:
    """The lines of rl status under "work but no open session"."""
    out = ok(rl("status"))
    part = out.split("work but no open session", 1)[1].split("work ended", 1)[0]
    return part


# -- better_muon ---------------------------------------------------------------------------------------------------


BETTER_MUON_DRAFT = """\
why: The plan claims a shared second-moment estimate makes Muon cheaper at equal quality; a noise explanation
  competes; joint and Muon-only variants follow.
hypotheses:
  - key: shared
    kind: main
    title: A shared estimate keeps quality at lower cost
    statement: At equal tokens the shared variant reaches the baseline loss within 0.5% at 15% less time.
    scope: 124M-350M models on the plan's data
    purpose: whether the shared estimate is worth adopting
    source: docs/plan.md § Averaging
    cost: about 300 node·h
  - key: pilot
    kind: main
    parent: shared
    title: Within 50 node·h the signal shows
    statement: A 124M run of 50 node·h shows the gap the main claim needs.
    scope: 124M
    purpose: whether to spend the full budget
    source: docs/plan.md § Averaging
    cost: about 50 node·h
  - key: noise
    kind: competing
    title: The gain is run-to-run noise
    statement: Across seeds the gap is inside the spread.
    scope: 124M
    purpose: whether the gain is real
    source: docs/plan.md § Averaging
    cost: about 40 node·h
  - key: joint
    kind: main
    title: The joint variant adds to it
    statement: Joint beats shared at equal time.
    scope: 350M
    purpose: whether to go further
    source: docs/plan.md § Averaging
    cost: about 120 node·h
  - key: muon
    kind: main
    title: Muon alone is not enough
    statement: Plain Muon does not reach the shared variant's loss at equal time.
    scope: 124M-350M
    purpose: the comparison the claim rests on
    source: docs/plan.md § Averaging
    cost: about 80 node·h
prep:
  - {title: Environment, requirement: the cluster env, done_check: "true"}
  - {title: Optimizer package, requirement: the optimizer code, done_check: "true"}
  - {title: Scaffold, requirement: the training scaffold on the optimizer package, done_check: "true"}
  - {title: Baseline, requirement: the baseline reproduced, done_check: "true"}
"""


def test_better_muon_draft_with_prep_and_a_pilot_records_no_task_and_opens_nothing(project, rl, fake):
    """1.1, 02:22: the recorded tree made 4 public prep tasks; the coordinator released them all and 8 sessions
    opened in 4 minutes. Now the draft records hypotheses only and nothing opens."""
    path = flow.tree_draft.draft_path(project.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(BETTER_MUON_DRAFT, encoding="utf-8")
    flow.tree_draft.constraints_draft(project.project).write_text(flow.CONSTRAINTS, encoding="utf-8")
    out = ok(rl("tree", "record", "--approval", "go ahead", who=C))
    assert "warning: prep: no tasks are made from it" in out
    assert "usually release one hypothesis task" in out and "rl task release" not in out.split("usually")[0]
    with project.read() as tx:
        assert tx.all("Task") == [] and len(tx.all("Hypothesis")) == 5
    assert opened(project) == {} and fake.prompts == []


def test_releasing_one_hypothesis_task_opens_one_scientist_named_after_it(project, rl, fake):
    """1.4, sentences 2, 3, 6: scientists were bound to tasks (scientist-T-0002) and opened for prep tasks."""
    released(project, rl)
    assert set(opened(project)) == {S}
    assert flow.types(project, S) == ["hypothesis-task"]
    s = opened(project)[S]
    assert s["herdr_tab"] in fake.tabs and S in fake.prompts[-1][1]
    pack = ok(rl("pack", who=S))
    assert "Hypothesis task card" in pack and "step by step" in pack and "cheapest test" in pack
    assert "dispatch it to a" in pack and "many at once" not in pack
    with project.read() as tx:
        assert sessions.folder(project, tx, S) == str(gitops.checkout_in(project.project, "T-0001"))


def test_four_ordered_prep_tasks_open_sessions_only_when_their_prerequisites_are_in(project, rl, fake):
    """1.1 and 2 (the chain env -> package -> scaffold, env -> baseline): all four were dispatched at once; two
    researchers blocked within a minute. Now a dispatched task whose prerequisites are not accepted opens nothing,
    and its branch is made from a mainline that has them."""
    released(project, rl)
    prep(rl, "env")                                                  # T-0002
    prep(rl, "pkg", needs="env.txt", depends=("T-0002",))            # T-0003
    prep(rl, "scaffold", needs="env.txt pkg.txt", depends=("T-0002", "T-0003"))  # T-0004
    prep(rl, "baseline", needs="env.txt", depends=("T-0002",))       # T-0005
    for tid in ("T-0002", "T-0003", "T-0004", "T-0005"):
        ok(rl("task", "dispatch", tid, who=S))
    assert set(opened(project)) == {S, "researcher-T-0002"}
    for tid in ("T-0003", "T-0004", "T-0005"):
        t = task(project, tid)
        assert (t["state"], t["holder"], t.get("worktree")) == ("open", f"researcher-{tid}", None)
        assert flow.types(project, f"researcher-{tid}") == []
    assert "researcher-" not in idle_list(rl)
    build_and_deliver(project, rl, "T-0002", "env")
    ok(rl("task", "accept", "T-0002", who=S))
    assert set(opened(project)) >= {"researcher-T-0003", "researcher-T-0005"}
    assert "researcher-T-0004" not in opened(project)  # it waits on T-0003 still
    for tid in ("T-0003", "T-0005"):
        assert (gitops.checkout_in(project.project, tid) / "env.txt").is_file()
        assert flow.types(project, f"researcher-{tid}") == ["task-card"]
    build_and_deliver(project, rl, "T-0003", "pkg")
    ok(rl("task", "accept", "T-0003", who=S))
    assert "researcher-T-0004" in opened(project)
    wt = gitops.checkout_in(project.project, "T-0004")
    assert (wt / "env.txt").is_file() and (wt / "pkg.txt").is_file()
    assert all_flags(project) == []


def test_a_researcher_that_finds_a_missing_prerequisite_records_it_and_nobody_is_woken(project, rl, fake):
    """1.1, 02:23: researchers blocked on "wait for T-0001", which opened two scientists to say so. Now the
    researcher records the dependency itself; no blocker, no item, no wake; the acceptance wakes it."""
    released(project, rl)
    prep(rl, "env")  # T-0002
    prep(rl, "pkg")  # T-0003: its done check will need the env, which nobody wrote down
    ok(rl("task", "dispatch", "T-0002", who=S))
    ok(rl("task", "dispatch", "T-0003", who=S))
    before = len(fake.prompts)
    out = ok(rl("link", "T-0003", "depends_on", "T-0002", "--note", "the done check runs in the env",
                who="researcher-T-0003"))
    assert "end your turn" in out and "is accepted its holder is told" in out
    assert flow.types(project, "researcher-T-0003") == []
    assert flow.types(project, S) == []  # its tasks are in researchers' hands; nothing about T-0003
    assert flow.types(project, C) == [] and len(fake.prompts) == before
    build_and_deliver(project, rl, "T-0002", "env")
    code, out, _ = rl("--json", "task", "accept", "T-0002", who=S)
    assert code == 0 and "researcher-T-0003" in json.loads(out)["wake"]
    [card] = flow.items(project, "researcher-T-0003")
    assert card.type == "task-card" and "T-0002 accepted now: merge the mainline" in card.note
    pane = opened(project)["researcher-T-0003"]["herdr_pane"]
    assert any(p == pane and "merge the mainline" in text for p, text in fake.prompts[before:])
    assert all_flags(project) == []


def test_the_coordinator_answering_a_blocker_is_not_flagged(project, rl, fake):
    """1.1, 02:46 and 03:34: the coordinator answered blockers as the user said and got [role] flags each time."""
    released(project, rl)
    prep(rl, "env")
    ok(rl("task", "dispatch", "T-0002", who=S))
    ok(rl("task", "block", "T-0002", "--reason", "question", "--note", "which cluster?", who="researcher-T-0002"))
    assert "question-block" in flow.types(project, S)
    out = ok(rl("task", "answer", "T-0002", "--text", "the GPU one, as the user said", who=C))
    assert "flag:" not in out and all_flags(project) == []
    assert "coordinator task.answered T-0002" in ok(rl("history", "T-0002"))
    # a prep task of the coordinator's own (older records): its blocker is the coordinator's, answered directly
    ok(rl("task", "create", "--kind", "prep", "--title", "shared", "--requirement", "r", "--done-check", "true",
          who=C))
    ok(rl("task", "release", "T-0003", who=C))
    ok(rl("task", "block", "T-0003", "--reason", "question", "--note", "where?", who="researcher-T-0003"))
    [item] = [i for i in flow.items(project, C) if i.subject == "T-0003"]
    assert "rl task answer T-0003" in item.cmd and "--to scientist" not in item.cmd
    assert "flag:" not in ok(rl("task", "answer", "T-0003", "--text", "here", who=C))


def test_while_work_waits_on_prerequisites_status_lists_nothing_and_resume_opens_nothing(project, rl, fake):
    """1.1 and 3.5: after the user had sessions that waited closed, rl status listed them as having work without a
    session and pointed at rl resume, which would have opened them again with nothing to do."""
    released(project, rl)
    prep(rl, "env")                                   # T-0002
    prep(rl, "pkg", depends=("T-0002",))              # T-0003
    ok(rl("task", "dispatch", "T-0002", who=S))
    ok(rl("task", "dispatch", "T-0003", who=S))
    out = ok(rl("session", "open", "researcher-T-0003"))  # started early, by hand (3.5)
    assert "researcher-T-0003" in opened(project)
    ok(rl("task", "claim", "T-0003", who="researcher-T-0003"))
    out = ok(rl("session", "list"))
    assert "researcher-T-0003" in out and "on T-0003 (active)" in out and "nothing to do now" in out
    out = sessions.close(project, "researcher-T-0003", "closed by hand", force=True)
    assert "T-0003 stays with it" in out
    assert "researcher-" not in idle_list(rl) and "scientist" not in idle_list(rl)
    names = set(opened(project))
    ok(rl("resume"))
    assert set(opened(project)) - names <= {C}  # the coordinator may open; nobody who only waits
    assert "researcher-T-0003" not in opened(project)


def test_two_related_tasks_never_wait_on_each_other(project, rl, fake):
    """1.2 and 2: in latent-branch-recovery-smr T-0009 waited on T-0010 and T-0010 on the slot T-0009 held, for
    about 40 minutes. There are no slots now; the order is a dependency, and the reverse one is not recorded."""
    released(project, rl)
    prep(rl, "port")                             # T-0002
    prep(rl, "calib", depends=("T-0002",))       # T-0003
    ok(rl("task", "dispatch", "T-0002", who=S))
    ok(rl("task", "dispatch", "T-0003", who=S))
    code, _, err = rl("link", "T-0002", "depends_on", "T-0003", who="researcher-T-0002")
    assert code == 3 and "cycle" in err
    assert flow.types(project, "researcher-T-0002") == ["task-card"]  # one of them can always work
    assert flow.types(project, "researcher-T-0003") == []
    build_and_deliver(project, rl, "T-0002", "port")
    ok(rl("task", "accept", "T-0002", who=S))
    assert flow.types(project, "researcher-T-0003") == ["task-card"]
    assert all_flags(project) == []
