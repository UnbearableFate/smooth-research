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
from smooth_research.util import RLError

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
    ok(rl("tree", "receive", "D-0001", who=C))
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
    rl("task", "test", tid, who=f"researcher-{tid}")  # before delivering (llm-opt bugfix design 1.3)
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
    assert "rl tree receive D-0001" in out and "rl task release" not in out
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
    assert "Hypothesis task card" in pack and "the cheapest test" in pack  # (the role card's)
    assert "choose who does it" in pack and "many at once" not in pack
    assert pack.count("a reference, not a script") == 1  # said once: in the card, not again in the pack (design 12-01, G4)
    # the plan is read whole and the constraints are pointed to (11-29), not only the hypothesis's section
    root = project.project.root  # in full, from the project's main checkout: a worktree does not have them (design 12-01, G1)
    assert f"source: {root}/docs/plan.md" in pack and "source document and docs/constraints.md (the pack names both) whole" in " ".join(pack.split())
    assert f"constraints: {root}/docs/constraints.md —" in pack and "(not found)" not in pack
    with project.read() as tx:
        assert sessions.folder(project, tx, S) == str(gitops.checkout_in(project.project, "T-0001"))


def test_the_scientist_of_a_sub_hypothesis_opens_too(project, rl, fake):
    """better_muon's pilot was H1.1: its scientist is scientist-H1.1, and herdr names take no dot."""
    flow.tree(project, rl)
    ok(rl("hypothesis", "add", "--title", "Pilot", "--statement", "s", "--purpose", "p", "--parent", "H1", who=C))
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H1.1", "--priority", "1", "--envelope",
          "about 50 node·h", "--reason", "cheap first", who=C))
    ok(rl("task", "release", "T-0001", who=C))
    assert task(project, "T-0001")["holder"] == "scientist-H1.1"
    assert set(opened(project)) == {"scientist-H1.1"}
    assert "Hypothesis task card" in ok(rl("pack", who="scientist-H1.1"))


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
    assert card.type == "task-card" and "T-0002 is accepted and not in the branch: merge the route's branch" in card.note
    pane = opened(project)["researcher-T-0003"]["herdr_pane"]
    assert any(p == pane and "check rl inbox" in text for p, text in fake.prompts[before:])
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


# -- the first review of d9cbf7c (reports/DOING/code_review/gpt-6.2-astra_d9cbf7c_261128-0612.md) -------------------


def test_a_command_in_a_pane_is_recorded_as_its_session(project, rl, monkeypatch):
    """Finding 1: with only the pane's environment set, the event named the user, so who did a step was false. A
    mistyped --as is said before anything is recorded (recheck of 0989267)."""
    released(project, rl)
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", S)
    ok(rl("task", "create", "--kind", "prep", "--title", "env", "--requirement", "r", "--done-check", "true"))
    with project.read() as tx:
        [ev] = [e for e in tx.all("Event", entity_id="T-0002") if e["type"] == "task.created"]
    assert ev["actor"] == S and task(project, "T-0002")["creator"] == S
    code, _, err = rl("link", "T-0001", "depends_on", "T-0002", who="bad-name")
    assert code != 0 and "is not a session name" in err
    with project.read() as tx:
        assert tx.out("T-0001", "depends_on") == []


def test_long_session_names_stay_apart_in_herdr(project):
    """Finding 2: the herdr name is cut at 32 characters; two deep siblings must not meet at the cut."""
    from smooth_research import launch
    a, b = (launch.herdr_name(project, f"scientist-H12.13.14.15.{n}") for n in (1, 2))
    assert a != b and len(a) <= 32 and len(b) <= 32 and "." not in a
    assert launch.herdr_name(project, "researcher-T-0042").endswith("-researcher-t-0042")  # unchanged when it fits


def test_a_queued_retest_does_not_take_the_scientist_from_its_task(project, rl, fake):
    """Finding 3: queuing another task of H1 moved scientist-H1's records to it, and cancelling it closed the
    scientist still working on T-0001."""
    released(project, rl)
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "2", "--envelope", "1 h",
          "--reason", "a retest later", who=C))  # T-0002, queued
    from smooth_research import roles
    with project.read() as tx:
        assert roles.task_of(tx, S)["id"] == "T-0001"
    prep(rl, "env")  # T-0003
    with project.read() as tx:
        assert [e["id"] for e in tx.out("T-0003", "part_of")] == ["T-0001"]
    ok(rl("task", "cancel", "T-0002", "--reason", "not needed", who=C))
    assert S in opened(project)
    assert "task-cancelled" not in flow.types(project, S)


def test_a_scientist_doing_a_task_itself_keeps_an_item(project, rl, fake):
    """Finding 4: with one child at a researcher, the scientist's own task gave it no item at all."""
    released(project, rl)
    prep(rl, "env")  # T-0002, kept by the scientist
    prep(rl, "pkg")  # T-0003, dispatched
    ok(rl("task", "dispatch", "T-0003", who=S))
    ok(rl("link", "T-0003", "depends_on", "T-0002", who="researcher-T-0003"))
    assert flow.types(project, S) == ["hypothesis-task"]
    assert "waits on nobody" not in ok(rl("doctor"))


def test_an_active_hypothesis_task_waiting_on_another_gives_its_scientist_nothing(project, rl, fake):
    """Finding 4: an active hypothesis task waiting on another hypothesis task still reopened its scientist."""
    released(project, rl)
    ok(rl("hypothesis", "add", "--title", "B", "--statement", "s", "--purpose", "p", who=C))  # H2
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H2", "--priority", "2", "--envelope", "1 h",
          "--reason", "after H1", who=C))  # T-0002
    ok(rl("task", "claim", "T-0002", who="scientist-H2"))
    ok(rl("link", "T-0002", "depends_on", "T-0001", who=C))
    assert flow.types(project, "scientist-H2") == []
    ok(rl("resume"))
    assert "scientist-H2" not in opened(project)


def test_a_dispatch_that_meets_a_cancellation_is_refused_not_applied(project, rl, fake, monkeypatch):
    """Finding 5: dispatch checked the task before its write and revived a task cancelled in between."""
    released(project, rl)
    prep(rl, "env")  # T-0002, held by the scientist with its worktree
    from smooth_research import tasks
    real = tasks._dispatchable

    def cancel_meanwhile(t):  # its first check, after the read and before the write
        monkeypatch.setattr(tasks, "_dispatchable", real)
        real(t)
        ok(rl("task", "cancel", "T-0002", "--reason", "dropped", who=C))
    monkeypatch.setattr(tasks, "_dispatchable", cancel_meanwhile)
    code, _, err = rl("task", "dispatch", "T-0002", who=S)
    assert code == 3 and "changed while it was dispatched" in err
    assert task(project, "T-0002")["state"] == "cancelled"


def test_cancelling_the_last_prerequisite_tells_whoever_goes_on(project, rl, fake):
    """Finding 6: cancelling a prerequisite told nobody, and the card's key did not change."""
    released(project, rl)
    prep(rl, "env")                       # T-0002
    prep(rl, "pkg")                       # T-0003, started, then found it needs T-0002
    prep(rl, "scaffold", depends=("T-0002",))  # T-0004, dispatched while it waited
    for tid in ("T-0002", "T-0003", "T-0004"):
        ok(rl("task", "dispatch", tid, who=S))
    ok(rl("link", "T-0003", "depends_on", "T-0002", who="researcher-T-0003"))
    code, out, _ = rl("--json", "task", "cancel", "T-0002", "--reason", "another way", who=S)
    result = json.loads(out)
    assert code == 0 and {"researcher-T-0003", S} <= set(result["wake"])
    [card] = flow.items(project, "researcher-T-0003")
    assert "T-0002, which it depended on, was cancelled" in card.note and "+gone:T-0002" in card.key()
    assert "dispatch T-0004 again" in [i.ask for i in flow.items(project, S) if i.subject == "T-0004"][0]


def test_handing_on_an_early_branch_says_to_merge_the_prerequisite(project, rl, fake):
    """Finding 7: a branch made before its prerequisite was accepted, dispatched after, said nothing. The card reads
    the branch, so a claim of it, or an answer to a blocker on the way, keeps the reminder (recheck of 0989267)."""
    released(project, rl)
    prep(rl, "env")                            # T-0002
    prep(rl, "pkg", depends=("T-0002",))       # T-0003
    ok(rl("task", "claim", "T-0003", who=S))   # its branch now, before T-0002 is in
    ok(rl("task", "dispatch", "T-0002", who=S))
    build_and_deliver(project, rl, "T-0002", "env")
    ok(rl("task", "accept", "T-0002", who=S))
    merge = "T-0002 is accepted and not in the branch: merge the route's branch"
    ok(rl("task", "claim", "T-0003", who="researcher-T-0003"))  # taken as it is
    [card] = flow.items(project, "researcher-T-0003")
    assert merge in card.note
    ok(rl("task", "block", "T-0003", "--reason", "question", "--note", "which host?", who="researcher-T-0003"))
    ok(rl("task", "answer", "T-0003", "--text", "use host A", who=S))
    [card] = flow.items(project, "researcher-T-0003")
    assert merge in card.note and "use host A" in card.note
    wt = gitops.checkout_in(project.project, "T-0003")
    git(wt, "merge", "-q", "--no-edit", gitops.branch_name(project.project, "T-0001"))  # what T-0002 was accepted into
    [card] = flow.items(project, "researcher-T-0003")
    assert "not in the branch" not in (card.note or "")


def test_a_researchers_follow_up_task_sits_under_the_hypothesis(project, rl, fake):
    """Finding 9: a prep task a researcher made was queued with no hypothesis and reached nobody."""
    released(project, rl)
    prep(rl, "env")
    ok(rl("task", "dispatch", "T-0002", who=S))
    ok(rl("task", "create", "--kind", "prep", "--title", "fix", "--requirement", "r", "--done-check", "true",
          who="researcher-T-0002"))
    t = task(project, "T-0003")
    with project.read() as tx:
        assert [e["id"] for e in tx.out("T-0003", "part_of")] == ["T-0001"]
    assert t["state"] == "active" and t["holder"] == "researcher-T-0002"
    assert "T-0003" in [i.subject for i in flow.items(project, "researcher-T-0002")]


def test_status_lists_only_the_flags_in_use(project, rl):
    """Finding 11: retired who-did-it flags of older records showed as steps not done by the process."""
    released(project, rl)
    with project.write() as tx:
        tx.update("T-0001", {"flags": [{"code": "role", "text": "old", "at": "2026-11-27T00:00:00+00:00",
                                        "by": "x"}]})
    out = ok(rl("status"))
    assert "not done by the process (0)" in out
    assert "[role] old" in ok(rl("show", "T-0001"))  # kept on the record


def test_an_older_phase_task_delivered_after_its_report_does_not_ask_again(project, rl, fake):
    """Finding 10: the phase decision opened the report; delivering the older phase task opened a second one."""
    flow.concluded(project, rl)
    ok(rl("task", "accept", "T-0001", who=C))
    ok(rl("task", "create", "--kind", "phase", "--phase", "PH-0001", "--title", "Phase 1 conclusion", who=C))
    ok(rl("task", "release", "T-0003", who=C))
    ok(rl("decide", "--kind", "phase", "--targets", "PH-0001", "--rationale", "done", who="scientist-T-0003"))
    [report] = flow.items(project, "user")
    ok(rl("request", "answer", report.subject, "--by", "user", "--text", "read it", who=C))
    ok(rl("task", "deliver", "T-0003", "--conclusion", "phase done", who="scientist-T-0003"))
    assert flow.types(project, "user") == []
    with project.read() as tx:
        assert len(tx.all("Ask", kind="report")) == 1


# -- the recheck of 0989267 (reports/DOING/code_review/gpt-6.2-astra_0989267_recheck_261128-0629.md) -----------------


def retest(rl) -> None:
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H-0001", "--priority", "2", "--envelope", "1 h",
          "--reason", "a retest later", who=C))


def test_cancelling_the_current_task_with_a_retest_queued_tells_the_scientist(project, rl, fake):
    """Recheck, first finding: the queued retest took the scientist the moment T-0001 ended, so its stop was not
    said and its next records went to the unreleased task."""
    from smooth_research import roles
    released(project, rl)
    retest(rl)  # T-0002, queued
    pane = opened(project)[S]["herdr_pane"]
    fake.agents[pane]["agent_status"] = "working"  # busy: told, not closed
    ok(rl("task", "cancel", "T-0001", "--reason", "the premise failed", who=C))
    assert S in opened(project)
    with project.read() as tx:
        assert roles.task_of(tx, S)["id"] == "T-0001"
    assert "task-cancelled" in flow.types(project, S)


def test_a_retest_released_after_the_task_ended_opens_in_its_own_checkout(project, rl, fake):
    """Recheck, first finding: accepting T-0001 with a retest queued kept the scientist open, and the release
    reused it in T-0001's checkout."""
    flow.concluded(project, rl)
    retest(rl)  # T-0003, queued
    ok(rl("task", "accept", "T-0001", who=C))
    assert sessions.close(project, S, "test", force=True)  # whether or not the acceptance closed it
    with project.read() as tx:
        assert sessions.finished(tx, S)
    ok(rl("task", "release", "T-0003", who=C))
    with project.read() as tx:
        assert sessions.folder(project, tx, S) == str(gitops.checkout_in(project.project, "T-0003"))


def test_the_scientists_own_prerequisite_is_work_for_it(project, rl, fake):
    """Recheck, second finding: the hypothesis task waiting on a prep task its scientist does itself hid both."""
    released(project, rl)
    prep(rl, "env")  # T-0002, kept by the scientist
    ok(rl("link", "T-0001", "depends_on", "T-0002", who=S))
    assert flow.types(project, S) == ["hypothesis-task"]
    assert "waits on nobody" not in ok(rl("doctor"))


def test_the_end_of_a_wait_on_another_hypothesis_wakes_the_scientist(project, rl, fake):
    """Recheck, second finding: when the task H1 waited on ended, H1's card came back with the key it was told
    under at the release, so the open scientist heard nothing."""
    released(project, rl)
    ok(rl("hypothesis", "add", "--title", "B", "--statement", "s", "--purpose", "p", who=C))  # H2
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H2", "--priority", "2", "--envelope", "1 h",
          "--reason", "first", who=C))  # T-0002
    ok(rl("task", "release", "T-0002", who=C))
    ok(rl("link", "T-0001", "depends_on", "T-0002", who=S))
    assert flow.types(project, S) == []
    before = len(fake.prompts)
    code, out, _ = rl("--json", "task", "cancel", "T-0002", "--reason", "not needed", who=C)
    assert code == 0 and S in json.loads(out)["wake"]
    pane = opened(project)[S]["herdr_pane"]
    assert any(p == pane and "T-0001" in text for p, text in fake.prompts[before:])


def test_a_researcher_holding_a_follow_up_stays_on_it(project, rl, fake):
    """Recheck, third finding: accepting T-0002 closed researcher-T-0002 while it held its follow-up T-0003, its
    pack and checkout were T-0002's, and cancelling T-0003 did not tell it."""
    released(project, rl)
    prep(rl, "env")
    ok(rl("task", "dispatch", "T-0002", who=S))
    ok(rl("task", "create", "--kind", "prep", "--title", "fix", "--requirement", "r", "--done-check", "true",
          who="researcher-T-0002"))  # T-0003, its own
    build_and_deliver(project, rl, "T-0002", "env")
    ok(rl("task", "accept", "T-0002", who=S))
    r = "researcher-T-0002"
    assert r in opened(project)
    with project.read() as tx:
        assert not sessions.finished(tx, r)
        assert sessions.folder(project, tx, r) == str(gitops.checkout_in(project.project, "T-0003"))
    assert "T-0003 prep · active · held by researcher-T-0002" in ok(rl("pack", who=r))
    assert "on T-0003 (active)" in ok(rl("session", "list"))
    [card] = [i for i in flow.items(project, r) if i.subject == "T-0003"]
    assert f"work in {gitops.checkout_in(project.project, 'T-0003')}" in card.note  # its pane started in T-0002's
    fake.agents[opened(project)[r]["herdr_pane"]]["agent_status"] = "working"  # busy: told, not closed
    ok(rl("task", "cancel", "T-0003", "--reason", "not needed", who=S))
    [stop] = [i for i in flow.items(project, r) if i.type == "task-cancelled"]
    assert stop.subject == "T-0003" and "end your turn" in stop.ask


def test_cancelling_the_prerequisite_of_a_released_hypothesis_task_wakes_its_scientist(project, rl, fake):
    """Recheck, fourth finding: the claim item went to scientist-H2, the wake to the coordinator."""
    released(project, rl)
    prep(rl, "env")  # T-0002
    ok(rl("hypothesis", "add", "--title", "B", "--statement", "s", "--purpose", "p", who=C))  # H2
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H2", "--priority", "2", "--envelope", "1 h",
          "--reason", "after the env", who=C))  # T-0003
    ok(rl("link", "T-0003", "depends_on", "T-0002", who=C))
    ok(rl("task", "release", "T-0003", who=C))
    assert "scientist-H2" not in opened(project)
    code, out, _ = rl("--json", "task", "cancel", "T-0002", "--reason", "another way", who=S)
    assert code == 0 and "scientist-H2" in json.loads(out)["wake"]
    assert "scientist-H2" in opened(project)


def test_a_prep_task_with_its_checkout_missing_is_still_handed_on(project, rl, fake):
    """Recheck, sixth finding: the advisory git check refused the dispatch of a prep task with no prerequisites."""
    released(project, rl)
    prep(rl, "env")  # T-0002, with its worktree
    wt = gitops.checkout_in(project.project, "T-0002")
    wt.rename(wt.with_name("T-0002-aside"))
    code, _, err = rl("task", "dispatch", "T-0002", who=S)
    assert code == 0, err
    assert task(project, "T-0002")["holder"] == "researcher-T-0002"


def test_a_coordinator_phase_conclusion_is_reported_once(project, rl, fake):
    """Recheck, seventh finding: the coordinator's conclusion carries no task id, so delivering the older phase
    task asked the user again."""
    flow.concluded(project, rl)
    ok(rl("task", "accept", "T-0001", who=C))
    ok(rl("task", "create", "--kind", "phase", "--phase", "PH-0001", "--title", "Phase 1 conclusion", who=C))
    ok(rl("task", "release", "T-0003", who=C))
    ok(rl("decide", "--kind", "phase", "--targets", "PH-0001", "--rationale", "done", who=C))
    [report] = flow.items(project, "user")
    ok(rl("request", "answer", report.subject, "--by", "user", "--text", "read it", who=C))
    out = ok(rl("task", "deliver", "T-0003", "--conclusion", "phase done", who="scientist-T-0003"))
    assert "no-verdict" not in out and flow.types(project, "user") == []
    with project.read() as tx:
        assert len(tx.all("Ask", kind="report")) == 1


# -- the final recheck of 17a460e (reports/DOING/code_review/gpt-6.2-astra_17a460e_recheck_261128-0653.md) ---------


def test_when_git_cannot_say_the_card_says_nothing_and_every_list_still_works(project, rl, fake, monkeypatch):
    """Final recheck, first regression: in a restored project git could not compare, every inbox failed, and a
    commit git did not know was reported as missing from the branch."""
    released(project, rl)
    prep(rl, "env")                       # T-0002
    prep(rl, "pkg")                       # T-0003
    ok(rl("task", "dispatch", "T-0003", who=S))
    with project.write() as tx:           # accepted, with a commit this repository does not have
        tx.update("T-0002", {"state": "accepted", "merge_commit": "0123456789abcdef0123456789abcdef01234567"})
        tx.link("depends_on", "T-0003", "T-0002")
    [card] = flow.items(project, "researcher-T-0003")
    assert "not in the branch" not in (card.note or "")
    def no_repo(project_):
        raise RLError("INVALID", "no repository here")
    monkeypatch.setattr(gitops, "top", no_repo)
    assert [i.type for i in flow.items(project, "researcher-T-0003")] == ["task-card"]
    assert flow.types(project, C) is not None


def test_cancelling_the_prerequisite_of_the_scientists_own_task_wakes_it(project, rl, fake):
    """Final recheck, second regression: the freed task was the scientist's own, the item that stands for it is its
    hypothesis card, and the cancel woke only scientist-H2."""
    released(project, rl)
    ok(rl("hypothesis", "add", "--title", "B", "--statement", "s", "--purpose", "p", who=C))  # H2
    ok(rl("task", "create", "--kind", "hypothesis", "--targets", "H2", "--priority", "2", "--envelope", "1 h",
          "--reason", "first", who=C))  # T-0002
    ok(rl("task", "release", "T-0002", who=C))
    prep(rl, "env")                                             # T-0003, its own
    ok(rl("link", "T-0003", "depends_on", "T-0002", who=S))
    prep(rl, "pkg")                                             # T-0004, with a researcher
    ok(rl("task", "dispatch", "T-0004", who=S))
    assert flow.types(project, S) == []
    sessions.close(project, S, "nothing to do", force=True)
    code, out, _ = rl("--json", "task", "cancel", "T-0002", "--reason", "not needed", who=C)
    assert code == 0 and S in json.loads(out)["wake"]
    assert S in opened(project)


def test_a_researcher_whose_branch_has_the_prerequisite_already_hears_it_was_accepted(project, rl, fake):
    """Final recheck, third regression: the prerequisite changed no code, so its acceptance was already in the
    branch and the waiting researcher was told nothing."""
    released(project, rl)
    ok(rl("task", "create", "--kind", "prep", "--title", "check", "--requirement", "r", "--done-check", "true",
          who=S))                                               # T-0002, no code
    prep(rl, "pkg")                                             # T-0003
    ok(rl("task", "dispatch", "T-0003", who=S))
    ok(rl("link", "T-0003", "depends_on", "T-0002", who="researcher-T-0003"))
    ok(rl("task", "dispatch", "T-0002", who=S))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "checked", "--limitations", "none", who="researcher-T-0002"))
    before = len(fake.prompts)
    ok(rl("task", "accept", "T-0002", who=S))
    pane = opened(project)["researcher-T-0003"]["herdr_pane"]
    assert any(p == pane and "T-0003" in text for p, text in fake.prompts[before:])
    [card] = flow.items(project, "researcher-T-0003")
    assert "not in the branch" not in (card.note or "")


def test_a_scientist_whose_own_task_runs_a_job_waits(project, rl, fake):
    """Final recheck, fourth regression: a trial running on the scientist's only own task counted as work now."""
    released(project, rl)
    prep(rl, "env")  # T-0002, its own
    att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "t1", "--minutes", "60",
                           "--trial", who=S)))["attempt"]
    ok(rl("run", "record", "--attempt", att, "--state", "running", who=S))
    assert flow.types(project, S) == []
    sessions.close(project, S, "waits on its job", force=True)
    ok(rl("resume"))
    assert S not in opened(project)


def test_a_busy_scientist_hears_of_the_cancellation_before_the_retest(project, rl, fake):
    """Final recheck, first remaining failure: T-0001 cancelled while its scientist worked, then T-0002 released
    before it ended its turn: the stop was dropped, and the retest's card did not say where to work."""
    released(project, rl)
    retest(rl)  # T-0002, queued
    pane = opened(project)[S]["herdr_pane"]
    fake.agents[pane]["agent_status"] = "working"
    ok(rl("task", "cancel", "T-0001", "--reason", "the premise failed", who=C))
    ok(rl("task", "release", "T-0002", who=C))
    items = flow.items(project, S)
    [stop] = [i for i in items if i.type == "task-cancelled"]
    assert stop.subject == "T-0001" and "go on with T-0002" in stop.ask
    [card] = [i for i in items if i.subject == "T-0002"]
    assert f"work in {gitops.checkout_in(project.project, 'T-0002')}" in card.note
    with project.read() as tx:
        sid = sessions.open_record(tx, S)["id"]
    sessions.mark_told(project, sid, [stop], "test")
    assert "task-cancelled" not in flow.types(project, S)  # told once; it goes on with T-0002


def test_a_cancelled_queued_retest_never_becomes_the_scientists_task(project, rl, fake):
    """Final recheck, first remaining failure: a retest cancelled before release counted as a task the scientist
    had been on, and took its decisions once T-0001 ended."""
    from smooth_research import roles
    released(project, rl)
    retest(rl)
    ok(rl("task", "cancel", "T-0002", "--reason", "not needed", who=C))
    ok(rl("task", "cancel", "T-0001", "--reason", "the premise failed", who=C))
    with project.read() as tx:
        assert roles.task_of(tx, S)["id"] == "T-0001"


def test_a_researcher_whose_task_was_taken_stays_on_its_follow_up(project, rl, fake):
    """Final recheck, second remaining failure: the coordinator took T-0002 while its researcher held T-0003; the
    researcher's records went to T-0002, and T-0003's stop said to go on with T-0002."""
    from smooth_research import roles
    released(project, rl)
    prep(rl, "env")
    ok(rl("task", "dispatch", "T-0002", who=S))
    r = "researcher-T-0002"
    ok(rl("task", "create", "--kind", "prep", "--title", "fix", "--requirement", "r", "--done-check", "true", who=r))
    ok(rl("task", "claim", "T-0002", who=C))
    with project.read() as tx:
        assert roles.task_of(tx, r)["id"] == "T-0003"
    fake.agents[opened(project)[r]["herdr_pane"]]["agent_status"] = "working"
    ok(rl("task", "cancel", "T-0003", "--reason", "not needed", who=S))
    [stop] = [i for i in flow.items(project, r) if i.type == "task-cancelled"]
    assert "go on with" not in stop.ask


def test_an_empty_as_is_no_identity(project, rl):
    """Final recheck, eighth finding (low): --as "" recorded the step as the user."""
    released(project, rl)
    code, _, err = rl("--as", "", "hypothesis", "add", "--title", "B", "--statement", "s", "--purpose", "p")
    assert code != 0 and "is not a session name" in err
    with project.read() as tx:
        assert len(tx.all("Hypothesis")) == 1
