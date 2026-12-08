"""Review rounds and advice tickets (design 2026-11-27, chapter 6).

A review round (RV) is one author, one target and one reviewer session (reviewer-RV-x). The target is a commit of an
execute or preparation task (a design review) or a draft verdict or stop (a conclusion review; a revised conclusion
is a new draft, reviewed in the same round). A round holds at most limits.reviews_per_round reviews ("passes", two
by default: review, fix, recheck, fix).

What a review is for (design 12-01, F10): that the research tests its hypotheses truthfully. Severity is the effect on
the answer: high, the test or the verdict is wrong or the runs fail; medium, it may be, and needs a fix or a check;
low, a note the author may skip. Only medium and high findings that are not closed ask for anything (open_issues):
a low note stays on the record, can be closed, rejected and discussed, and never keeps a round open or flags work.

- A review ends the round when it passes with no medium or high finding open. Otherwise the author fixes and asks for
  the recheck (`rl review request <target> --recheck-of RV-x`), or goes on.
- The last review the round holds ends it whatever remains: passed on a pass verdict, closed on a fail. Medium and high
  findings still open stay on the record, and the round is flagged (open-findings). More review is a new round.
- While a review waits, the author can move it to a newer commit or draft (the same request with --recheck-of); that
  is not another review. The reviewer answers with the target it reviewed (--at); a verdict on anything other than
  the current target is refused, so no verdict lands on code or a draft its reviewer did not see.
- The author can reject a finding with a reason (rl review reject RV-x#Fn), without the reviewer's consent. At the
  recheck the reviewer withdraws it (closes it) or keeps it, which marks it disputed.
- What stands for a target is read from all its rounds (F2, F3): the latest review of it, and the findings that are
  still open on it in any round, each belonging to the draft or commit its own review looked at. A later round of the
  same work (a task's design, a draft decision) can close what an ended earlier round left open.

Findings keep their category (method or engineering) and severity: they decide which flags work that goes on past
them gets (5.2). Handing a task to a researcher with a medium or high method finding open, or running evidence with a
medium or high one open, is flagged, and so is going on without a review of the commit. Nothing here refuses a step
for want of a review: review_flags() and covers() say what to flag.

Advisors are consulted on request only (rl advise ask). Ruling tickets of older records stay readable.
"""

from __future__ import annotations

from . import documents, gitops
from .flags import Flags
from .project import reviews_per_round
from .roles import Actor, need, session_name, task_of
from .schema import FINDING_CLOSED, TASK_DONE
from .store import Store, Tx, label_of
from .util import RLError, now_utc, short

SEVERE = ("medium", "high")
ENDED = ("passed", "closed", "escalated")  # escalated: older records only (schema 6 closes them)


# -- reading --------------------------------------------------------------------------------------------------


def open_findings(t: dict) -> list[dict]:
    """Findings not closed: open, rejected by the author (the reviewer has not seen the reason yet) and disputed."""
    return [f for f in t.get("findings") or [] if f["status"] not in FINDING_CLOSED and f["status"] != "draft"]


def open_issues(t: dict) -> list[dict]:
    """The findings that still ask for something (design 12-01, F10): open ones of medium or high severity, whatever
    their category. This one function says what is "an open problem" for ending a round, for flags, for the to-do list,
    the pack and the status."""
    return [f for f in open_findings(t) if f.get("severity") in SEVERE]


def open_notes(t: dict) -> list[dict]:
    """The open low findings: notes the author may skip."""
    return [f for f in open_findings(t) if f.get("severity") not in SEVERE]


def _matter(findings: list[dict], for_evidence: bool) -> list[dict]:
    """The findings that flag work going on past them: medium or high method findings; for evidence runs also those of
    any category. A low finding flags nothing."""
    return [f for f in findings if f["severity"] in SEVERE and (f["category"] == "method" or for_evidence)]


def blocking(t: dict, segment: str | None = None) -> list[dict]:
    """The open findings that flag an evidence run (medium or higher, any category). Nothing blocks any more; the name
    stays for its readers. segment: older callers pass it; rounds have no segments now, so it is ignored."""
    return _matter(open_findings(t), True)


def last_pass(t: dict) -> dict | None:
    done = [p for p in t.get("passes") or [] if p.get("verdict")]
    return done[-1] if done else None


def reviews_done(t: dict) -> int:
    return len([p for p in t.get("passes") or [] if p.get("verdict")])


def task_rounds(tx: Tx, task_id: str) -> list[dict]:
    return [t for t in tx.all("Ticket", task_id=task_id) if t["kind"] == "review"]


def per_round(tx: Tx) -> int:
    """How many reviews a round holds: limits.reviews_per_round of the project's configuration."""
    return reviews_per_round(tx.project.config if tx.project is not None else None)


def ended(r: dict, task: dict | None = None, limit: int | None = None) -> bool:
    """A round is over: passed or closed, its reviews given (limit, limits.reviews_per_round), or its task (given
    here) ended (3.3)."""
    if r["status"] in ENDED:
        return True
    if r["status"] != "waiting" and reviews_done(r) >= (limit or reviews_per_round(None)):
        return True
    return bool(task) and task["state"] in TASK_DONE


def round_ended(tx: Tx, r: dict) -> bool:
    task = tx.get(r["task_id"], "Task") if r.get("task_id") else None
    return ended(r, task, per_round(tx))


def round_author(tx: Tx, r: dict) -> str:
    """Who the round is for: the session that opened it (older records: a design round's task holder, else the
    session that asked for its latest review)."""
    if r.get("author"):
        return r["author"]
    if r.get("review_kind") == "design" and r.get("task_id"):
        task = tx.get(r["task_id"], "Task")
        if task and task.get("holder"):
            return task["holder"]
    return (r.get("passes") or [{}])[-1].get("requested_by") or r["requested_by"]


def pass_key(r: dict) -> int | str:
    """The identity of a round's latest review for to-do items (inbox.Item.key): its number, and how often a waiting
    review was moved to a newer target, so a recheck and a move are both news to the reviewer."""
    passes = r.get("passes") or []
    moved = len((passes[-1] if passes else {}).get("retargeted") or [])
    return f"{len(passes)}.{moved}" if moved else len(passes)


def design_token(p: dict) -> str:
    """The design a review is of, short: E-x@n#<first 8 of its digest>."""
    head, _, digest = (p.get("design") or "").partition("#")
    return f"{head}#{short(digest, 8)}" if digest else head


def redesigned(p: dict) -> bool:
    """The waiting review was moved to another design at the same commit (rl experiment set changes no commit):
    the commit alone no longer says what its reviewer saw."""
    return bool(p.get("commit") and p.get("design")) and any(
        m.get("commit") == p.get("commit") and m.get("design") != p.get("design") for m in p.get("retargeted") or [])


def target_text(p: dict) -> str:
    """What a review is of, as the reviewer names it with --at: a commit (12 characters), with its design when the
    design changed at that commit while the review waited (commit+E-x@n#digest), or a draft decision."""
    base = (p.get("commit") or "")[:12] or p.get("target") or "?"
    return f"{base}+{design_token(p)}" if redesigned(p) else base


def _names(t: dict, findings: list[dict]) -> str:
    return ", ".join(f"{t['id']}#F{f['n']} ({f['category']}, {f['severity']}"
                     + (f", {f['status']} by the author: {(f.get('rejected') or {}).get('reason', '')[:120]}"
                        if f["status"] in ("rejected", "disputed") else "") + ")" for f in findings)


def answer_order(tx: Tx, t: dict) -> dict[int, int]:
    """pass number -> the sequence of the event that recorded its answer: the order the answers were given in, which
    the clock of the records (it counts seconds) cannot say when two come in the same second (design 12-01, F2).
    A pass of an older record without such an event is not in it."""
    answered = [p for p in t.get("passes") or [] if p.get("verdict")]
    return {(p.get("n") or i + 1): e["seq"]
            for i, (p, e) in enumerate(zip(answered, tx.events("review.answered", t["id"])))}


def _latest(tx: Tx, passes: list[tuple[int, dict, dict]]) -> tuple[dict, dict] | None:
    """The review that was answered last among (round index, round, pass): by the sequence of its answer's event, and
    for what has none by the time it says and the order the rounds and reviews were made in."""
    if not passes:
        return None
    orders: dict[str, dict[int, int]] = {}
    ranked = []
    for i, t, p in passes:
        seq = orders.setdefault(t["id"], answer_order(tx, t)).get(p.get("n") or 0, 0)
        ranked.append(((seq, p.get("answered_at") or "", i, p.get("n") or 0), t, p))
    _, t, p = max(ranked, key=lambda x: x[0])
    return t, p


def _deciding(tx: Tx, rounds: list[dict], commit: str, design: str | None) -> tuple[dict, dict] | None:
    """The round and review that decide whether exactly this commit (and this experiment revision) is reviewed: the
    review of it that was answered last (F2: a later fail stands over an earlier pass); None when none was answered."""
    return _latest(tx, [(i, t, p) for i, t in enumerate(rounds) for p in t.get("passes") or []
                        if p.get("verdict") and p.get("commit") == commit
                        and (not design or p.get("design") == design)])


def _covering(tx: Tx, rounds: list[dict], commit: str, design: str | None) -> dict | None:
    """The round whose latest review of exactly this commit (and this experiment revision) passed it; None when no
    review of it passed, or when a later one failed it."""
    found = _deciding(tx, rounds, commit, design)
    return found[0] if found and found[1]["verdict"] == "pass" else None


def _unreviewed_why(tx: Tx, rounds: list[dict], task_id: str, commit: str, design: str | None) -> str:
    if not rounds:
        return f"no review of {task_id} yet"
    t = rounds[-1]
    p = (t.get("passes") or [{}])[-1]
    said = []
    found = _deciding(tx, rounds, commit, design)  # the review that decides is the one named, whichever round it is of
    if found:
        said.append(f"{found[0]['id']} did not pass {commit[:12]} ({found[1].get('verdict')})")
    if t["status"] == "waiting" and p.get("commit") == commit and (not design or p.get("design") in (None, design)):
        said.append(f"{t['id']} still waits for its reviewer at {commit[:12]}")  # for this design: another is another
    if said:
        return "; ".join(said)
    lp = last_pass(t)
    if lp and lp.get("commit") == commit and design and lp.get("design") != design:
        return (f"{t['id']} reviewed {lp.get('design') or 'another design'}, and the experiment is {design} now "
                "(another revision, or the draft changed since)")
    last = lp["commit"][:12] if lp and lp.get("commit") else "nothing yet"
    return f"{t['id']} last reviewed {last}, not {commit[:12]}"


def protected_note(tx: Tx, project, task_id: str, commit: str) -> str | None:
    """Whether the protected scope of the task's experiment changed since its last passed review (on any task of the
    experiment): the note an unreviewed flag carries (5.2). None for a task without protected units."""
    from .research import task_design
    exp = task_design(tx, task_id)
    units = list((exp or {}).get("protected") or [])
    if not exp or not units:
        return None
    tids = list(dict.fromkeys([task_id] + [e["id"] for e in tx.inc(exp["id"], "targets")]))
    last = last_passed_design(tx, tids)
    if last is None:
        return f"no review of {exp['id']}'s code has passed yet"
    t, base = last
    try:
        changed = gitops.protected_changes(project, base, commit, units)
    except Exception:  # a note only: a commit git cannot read leaves it out
        return None
    if changed:
        return f"the protected scope changed since {t['id']} passed at {base[:12]}: {', '.join(changed)}"
    return f"the protected scope is unchanged since {t['id']} passed at {base[:12]}"


def review_flags(tx: Tx, task_id: str, commit: str, for_evidence: bool, project=None) -> list[tuple[str, str]]:
    """The flags work on the task at this commit gets (5.2), as (code, text): unreviewed when no review passed this
    commit (and the experiment as it stands), open-findings when findings that matter are open on any design round
    of the task (method ones; for an evidence run also medium or higher). Empty when a review covers it. With the
    project given, the unreviewed text says whether the protected scope changed since the last passed review."""
    from .research import design_id
    rounds = [t for t in task_rounds(tx, task_id) if t.get("review_kind") == "design"]
    now = design_id(tx, task_id)
    out = []
    if _covering(tx, rounds, commit, now) is None:
        why = _unreviewed_why(tx, rounds, task_id, commit, now)
        note = protected_note(tx, project, task_id, commit) if project is not None else None
        out.append(("unreviewed", why + (f"; {note}" if note else "")))
    named = [_names(t, _matter(open_findings(t), for_evidence)) for t in rounds
             if _matter(open_findings(t), for_evidence)]
    if named:
        out.append(("open-findings", f"open {'; '.join(named)}"))
    return out


def covers(tx: Tx, task_id: str, commit: str, for_evidence: bool, project=None) -> tuple[bool, str]:
    """(True, which round covers it) when a review passed exactly this commit and nothing that matters is open;
    else (False, the flag texts joined; review_flags gives them with their codes). It decides flags, never a
    refusal."""
    found = review_flags(tx, task_id, commit, for_evidence, project)
    if found:
        return False, "; ".join(text for _, text in found)
    from .research import design_id
    rounds = [t for t in task_rounds(tx, task_id) if t.get("review_kind") == "design"]
    t = _covering(tx, rounds, commit, design_id(tx, task_id))
    return True, f"{t['id']} covers {commit[:12]}"


def open_blockers(tx: Tx, task_id: str, for_evidence: bool) -> str | None:
    """The findings that matter (method; for evidence also medium or higher), open on any design round of the task."""
    named = [_names(t, _matter(open_findings(t), for_evidence)) for t in task_rounds(tx, task_id)
             if t.get("review_kind") == "design" and _matter(open_findings(t), for_evidence)]
    return f"open {'; '.join(named)}" if named else None


def last_passed_design(tx: Tx, task_ids: list[str]) -> tuple[dict, str] | None:
    """The latest review with a pass verdict on a design round of the tasks given, with the commit it passed."""
    found = []
    for tid in task_ids:
        for t in task_rounds(tx, tid):
            if t.get("review_kind") != "design":
                continue
            for p in t.get("passes") or []:
                if p.get("verdict") == "pass" and p.get("commit"):
                    found.append((p.get("answered_at") or "", t, p["commit"]))
    if not found:
        return None
    _, t, commit = max(found, key=lambda x: x[0])
    return t, commit


def finding_target(t: dict, f: dict) -> str | None:
    """What the review that raised finding f looked at: the draft decision of a conclusion review (one round's reviews
    can look at a draft each, and each finding belongs to the draft its own review saw), the task of a design review."""
    if t.get("review_kind") in ("conclusion", "plan"):
        return raised_pass(t, f).get("target") or t.get("target_id")
    return t.get("task_id")


def conclusion_judgement(tx: Tx, decision_id: str, kind: str = "conclusion") -> dict:
    """What stands for a draft verdict or stop, read from all the rounds that reviewed it (design 12-01, F2): the round
    whose latest answered review of this draft is the latest judgement and whether it passed; and the medium or higher
    findings still open on this draft in any round (a finding belongs to the draft the review that raised it looked
    at). {round, passed, answered, earlier_pass, issues: [(round, finding)], notes}. kind "plan": the same reading for a
    draft route decision and its plan reviews (design 2026-12-07, 5.4)."""
    rounds = [t for t in tx.all("Ticket") if t["kind"] == "review" and t.get("review_kind") == kind
              and any(p.get("target") == decision_id for p in t.get("passes") or [])]
    answered = [(i, t, p) for i, t in enumerate(rounds) for p in t.get("passes") or []
                if p.get("target") == decision_id and p.get("verdict")]
    latest = _latest(tx, answered)
    return {"round": latest[0] if latest else (rounds[-1] if rounds else None),
            "passed": bool(latest and latest[1]["verdict"] == "pass"), "answered": latest is not None,
            "earlier_pass": any(p["verdict"] == "pass" and p is not (latest or (None, None))[1]
                                for _, _, p in answered),
            "issues": [(t, f) for t in rounds for f in open_issues(t) if finding_target(t, f) == decision_id],
            "notes": [(t, f) for t in rounds for f in open_notes(t) if finding_target(t, f) == decision_id]}


def conclusion_passed(tx: Tx, decision_id: str) -> dict | None:
    """The round whose latest review of this draft passed it; None when no review passed it or a later one did not."""
    j = conclusion_judgement(tx, decision_id)
    return j["round"] if j["passed"] else None


def conclusion_flags(tx: Tx, decision_id: str, judgement: dict | None = None,
                     kind: str = "conclusion") -> list[tuple[str, str]]:
    """The flags finalizing a draft gets (5.2): unreviewed when its latest conclusion (or, kind "plan", plan) review did
    not pass it, and open-findings for every medium or high finding still open on it in any round. They are read from
    the same judgement finalize links from (based_on), so the text and the edge name the same round."""
    j = judgement or conclusion_judgement(tx, decision_id, kind)
    out = []
    r = j["round"]
    if not j["passed"]:
        if r is None:
            out.append(("unreviewed", f"no {kind} review of {decision_id} passed"))
        elif not j["answered"]:
            out.append(("unreviewed", f"no {kind} review of {decision_id} passed ({r['id']} {r['status']})"))
        else:
            out.append(("unreviewed", f"no {kind} review of {decision_id} passed: its latest, {r['id']} "
                                      f"({r['status']}), did not" + (" (an earlier review that passed it does not "
                                                                    "stand)" if j["earlier_pass"] else "")))
    if j["issues"]:
        by_round: dict[str, tuple[dict, list[dict]]] = {}
        for t, f in j["issues"]:
            by_round.setdefault(t["id"], (t, []))[1].append(f)
        out.append(("open-findings", "open " + "; ".join(_names(t, fs) for t, fs in by_round.values())))
    return out


def decided(tx: Tx, decision_id: str) -> set[str]:
    """The hypotheses a draft verdict or stop decides (its decides edges)."""
    return {e["id"] for e in tx.out(decision_id, "decides") if e["label"] == "Hypothesis"}


def same_hypotheses(a: set[str], b: set[str]) -> bool:
    """Two drafts of one task are on the same work when they decide a hypothesis in common (a task holds several
    stages, each its own work); a draft with no recorded target counts as the task's work, as it did."""
    return not (a and b) or bool(a & b)


def latest_round(tx: Tx, task_id: str, kind: str) -> dict | None:
    """The task's newest review round of a kind (rounds in id order: RV-9999 before RV-10000)."""
    rounds = [t for t in task_rounds(tx, task_id) if t.get("review_kind") == kind]
    return rounds[-1] if rounds else None


def latest_tree_round(tx: Tx, task_id: str) -> dict | None:
    """Older records only: tree reviews are gone (a tree is approved by the user)."""
    return latest_round(tx, task_id, "tree")


def tree_passed(tx: Tx, task_id: str) -> dict | None:
    """Older records only: the task's tree round when its latest one passed."""
    t = latest_tree_round(tx, task_id)
    return t if t and t["status"] == "passed" else None


# -- requests -------------------------------------------------------------------------------------------------


KINDS = {"Task": "design", "Decision": "conclusion"}


def request(store: Store, actor: Actor, target: str, kind: str | None = None, question: str | None = None,
            recheck_of: str | None = None) -> dict:
    """Open a round on a target, or with --recheck-of go on with one: its next review when the last is answered,
    the waiting review moved to the current commit or draft when the reviewer has not answered yet (not another
    review), or a new round (flagged round-ended) when it has ended. The reviewer session is told (result wake)."""
    if kind == "tree":
        raise RLError("INVALID", "tree reviews are gone: a tree is drafted by the tree builder and recorded once "
                                 "the user approves it (rl tree record); older tree rounds stay readable")
    label = label_of(target)
    inferred = KINDS.get(label)
    if inferred is None:
        raise RLError("INVALID", f"{target} is a {label}: a review is of an execute or preparation task (its current "
                                 "commit), of a draft verdict or stop (D-x), or of a draft route decision (D-x: a "
                                 "plan review)")
    if inferred == "conclusion":
        with store.read() as tx:  # a draft route decision proposes stages: the plan review of design 2026-12-07, 5.4
            inferred = "plan" if tx.require(target, "Decision")["kind"] == "route" else "conclusion"
    if kind and kind != inferred:
        raise RLError("INVALID", f"{target} is a {label}, so its review is a {inferred} review (omit --kind)")
    kind = inferred
    fl = Flags(actor.name if actor else "?")
    need(actor, *(("scientist", "researcher") if kind == "design" else ("scientist",)),
         what=f"asking for a {kind} review", flags=fl)
    warnings: list[str] = []
    seen: list[str] = []  # what the reviewer will see of the tests at the commit (design 2026-12-07, 5.2)
    untested: list[str] = []  # and the warning when that is nothing
    with store.write() as tx:
        if kind == "design":
            task_id, entry = _design_target(store, tx, target, warnings, seen, untested)
        else:
            task_id, entry = _conclusion_target(tx, target, warnings)
        entry.update(requested_by=actor.name, requested_at=now_utc(), question=question)
        current = _recheck_round(tx, recheck_of, kind, task_id, target) if recheck_of else None
        if current is not None and round_ended(tx, current):
            why = current["status"] if current["status"] in ENDED else f"its {per_round(tx)} review(s) given"
            current = None
            fl.add("round-ended", f"{recheck_of} had ended ({why}) when {actor.name} asked for its recheck; a new "
                                  "round was opened instead")
            warnings.append(f"{recheck_of} has ended ({why}): this opens a new round of up to {per_round(tx)} "
                            "review(s) instead")
        if current is None:
            if not recheck_of:
                live = live_rounds(tx, kind, task_id, target)
                if live:
                    warnings.append(f"{live[-1]['id']} is still open on {task_id or target} ({live[-1]['status']}): "
                                    f"a recheck goes on in it (--recheck-of {live[-1]['id']}); this opens another "
                                    "round")
            rv, what = _open(tx, actor, kind, task_id, target, entry, question)
        else:
            if current["status"] == "waiting":
                rv, what = _retarget(tx, actor, current, entry)
            else:
                rv, what = _recheck(tx, current, entry)
        written = fl.write(tx, rv)
    warnings += untested
    return {"id": rv, "summary": what + "".join(f"\n{x}" for x in seen), "flags": written, "warnings": warnings,
            "wake": [session_name("reviewer", rv)],
            "next": ["the reviewer's answer comes to you; meanwhile go on with other work. A newer "
                     + (f"commit before it answers: rl review request {target} --recheck-of {rv} moves the review "
                        "to it" if kind == "design" else f"draft before it answers (rl decide ..): rl review request "
                        f"D-y --recheck-of {rv} moves the review to it")]}


def _design_target(store: Store, tx: Tx, target: str, warnings: list[str], seen: list[str],
                   untested: list[str]) -> tuple[str, dict]:
    task = tx.require(target, "Task")
    if task["kind"] not in ("execute", "prep"):
        raise RLError("INVALID", f"code is reviewed on an execute or preparation task; {target} is a {task['kind']} "
                                 "task")
    if task["state"] in TASK_DONE:
        raise RLError("INVALID", f"{target} is {task['state']}: its review rounds ended with it (3.3); review the "
                                 "code in a task that is still open")
    commit = gitops.head(store.project, target)  # refuses a task without a worktree: there is no commit to review
    dirty = gitops.dirty(store.project, target)
    if dirty:
        warnings.append(f"{target}'s worktree has uncommitted changes ({', '.join(dirty[:5])}): the review is of the "
                        f"commit {commit[:12]}; commit them and move the review to the new commit (--recheck-of RV-x)")
    from .research import design_key, sealed_copy, task_experiment
    exp = task_experiment(tx, target)  # what the reviewer is shown and what the verdict clears
    entry = {"commit": commit, "target": target}
    from .tasks import classify_tests, test_record_lines, test_target
    if task["kind"] == "prep":
        # a preparation task is tested by its done check and has no design key, even when it names an experiment (what its
        # tests are recorded under, test_target); the experiment's snapshot is only what the reviewer reads
        entry["command"] = test_target(tx, task)[0]
        if exp:
            entry["design_snapshot"] = sealed_copy(exp)
    else:
        if exp:  # the design key and the command come from the one snapshot under review (the task's last dispatch may be
            entry.update(design=design_key(exp), design_snapshot=sealed_copy(exp))  # of an older revision)
        entry["command"] = exp.get("semantic_tests") if exp else test_target(tx, task)[0]
    classified = classify_tests(task, commit, entry.get("design"), entry["command"])
    same, other, unknown = classified
    if not same:  # the reviewer's pack shows what was tested at this commit: say so when that is nothing of this design
        background = len(other) + len(unknown)
        untested.append(f"no test is recorded at {commit[:12]}" + (" for this design" if background else "")
                        + (f" ({background} record{'s' if background != 1 else ''} of another design or command, or with "
                           "no design recorded, will be listed as background)" if background else "")
                        + (": the reviewer will see none of this design's" if background else ": the reviewer will "
                                                                                                "see none")
                        + f". rl task test {target} records it (the pack reads the records, so a test recorded now is "
                        "seen)")
    if same or other or unknown:
        whole, background = test_record_lines(store.project, task, commit, entry.get("design"), classified=classified)
        seen += [f"the reviewer will see these test records at {commit[:12]}:"] + whole + background
    return target, entry


def _conclusion_target(tx: Tx, target: str, warnings: list[str]) -> tuple[str | None, dict]:
    d = tx.require(target, "Decision")
    if d["kind"] not in ("verdict", "stop", "route"):
        raise RLError("INVALID", f"{target} is a {d['kind']} decision: a conclusion review is of a verdict or stop, a "
                                 "plan review of a route decision")
    task = tx.get(d["task_id"], "Task") if d.get("task_id") else None
    if task and task["state"] in TASK_DONE:
        raise RLError("INVALID", f"{target}'s task {task['id']} is {task['state']}: its review rounds ended with it "
                                 "(3.3)")
    if d["state"] == "final":
        warnings.append(f"{target} is final already: what the review finds changes nothing in it (a change is a new "
                        "decision)")
    return d.get("task_id"), {"commit": None, "target": target}


def live_rounds(tx: Tx, kind: str, task_id: str | None, target: str) -> list[dict]:
    """The rounds of a kind still open on the work a target is (a recheck of a revised draft goes on in one of them): the
    same task's design, the same hypotheses' conclusion. request warns about them, progress points the author at one."""
    return [t for t in tx.all("Ticket", review_kind=kind) if t["kind"] == "review"
            and not round_ended(tx, t) and _same_work(t, kind, task_id, target)
            and (kind == "design" or _decides_alike(tx, t, target))]


def _same_work(t: dict, kind: str, task_id: str | None, target: str) -> bool:
    if kind == "design" or task_id:
        return t.get("task_id") == task_id
    return t.get("target_id") == target


def _decides_alike(tx: Tx, t: dict, target: str) -> bool:
    """Whether the draft a conclusion round reviews now decides a hypothesis the draft given does."""
    draft = (t.get("passes") or [{}])[-1].get("target") or t.get("target_id")
    return bool(draft) and same_hypotheses(decided(tx, draft), decided(tx, target))


def _recheck_round(tx: Tx, rv: str, kind: str, task_id: str | None, target: str) -> dict:
    cur = tx.require(rv, "Ticket")
    if cur["kind"] != "review":
        raise RLError("INVALID", f"{rv} is an advice ticket, not a review round")
    if cur.get("review_kind") != kind:
        raise RLError("INVALID", f"{rv} is a {cur.get('review_kind')} round; {target} takes a {kind} review: open a "
                                 "new round (omit --recheck-of)")
    if not _same_work(cur, kind, task_id, target) and not any(p.get("target") == target
                                                              for p in cur.get("passes") or []):
        raise RLError("INVALID", f"{rv} reviews {cur.get('task_id') or cur.get('target_id')}, not {target}: a round "
                                 "has one target; open a new round (omit --recheck-of)")
    return cur


def _open(tx: Tx, actor: Actor, kind: str, task_id: str | None, target: str, entry: dict,
          question: str | None) -> tuple[str, str]:
    rv = tx.next_id("Ticket", "RV")
    tx.create("Ticket", {"id": rv, "kind": "review", "status": "waiting", "review_kind": kind, "task_id": task_id,
                         "target_id": target, "passes": [{"n": 1, **entry}], "findings": [],
                         "requested_by": actor.name, "question": question, "author": actor.name})
    tx.event("review.requested", rv, f"{kind} of {target} at {target_text(entry)}")
    return rv, (f"{rv} waits for its reviewer: {kind} review of {target} at {target_text(entry)} (review 1 of "
                f"{per_round(tx)})")


def _recheck(tx: Tx, cur: dict, entry: dict) -> tuple[str, str]:
    passes = list(cur.get("passes") or [])
    entry = {"n": len(passes) + 1, **entry}
    tx.update(cur["id"], {"passes": passes + [entry], "status": "waiting", "target_id": entry["target"],
                          "verdict": None})
    tx.event("review.recheck", cur["id"], f"review {entry['n']} of {entry['target']} at {target_text(entry)}")
    limit = per_round(tx)
    last = "; the round ends with its answer" if entry["n"] >= limit else ""
    return cur["id"], (f"{cur['id']} waits for its reviewer: recheck of {entry['target']} at {target_text(entry)} "
                       f"(review {entry['n']} of {limit}{last})")


MOVED = ("commit", "target", "design", "design_snapshot", "command")


def _retarget(tx: Tx, actor: Actor, cur: dict, entry: dict) -> tuple[str, str]:
    """The reviewer has not answered yet: its review moves to the current target (not another review)."""
    passes = [dict(p) for p in cur.get("passes") or []]
    p = passes[-1]
    if all(p.get(k) == entry.get(k) for k in ("commit", "target", "design")) and (
            "command" not in p or p["command"] == entry.get("command")):  # (an older pass counted no command)
        return cur["id"], f"{cur['id']} already waits on {entry['target']} at {target_text(entry)}"
    before = target_text(p)
    p["retargeted"] = list(p.get("retargeted") or []) + [
        {"commit": p.get("commit"), "target": p.get("target"), "design": p.get("design"), "at": now_utc(),
         "by": actor.name}]
    for k in MOVED:
        p[k] = entry.get(k)
    p["retargeted_at"] = now_utc()
    if entry.get("question"):
        p["question"] = entry["question"]
    tx.update(cur["id"], {"passes": passes, "target_id": entry["target"]})
    tx.event("review.retarget", cur["id"], f"review {p.get('n', len(passes))} moved from {before} to "
                                           f"{target_text(p)}")
    return cur["id"], (f"{cur['id']}'s waiting review moved from {before} to {entry['target']} at {target_text(p)} "
                       "(not another review); its reviewer is told")


# -- answers --------------------------------------------------------------------------------------------------


def _protected(tx: Tx, t: dict) -> list[str]:
    if t.get("review_kind") != "design" or not t.get("task_id"):
        return []
    from .research import task_design
    passes = t.get("passes") or []
    # the design the reviewer was shown for this review; else the revision the task was handed
    exp = (passes[-1].get("design_snapshot") if passes else None) or task_design(tx, t["task_id"])
    return list((exp or {}).get("protected") or [])


def _in_protected(loc: str | None, units: list[str]) -> bool:
    if not loc:
        return False
    where = loc.split(":", 1)[1] if ":" in loc.split("::")[0] else loc  # commit:path::symbol -> path::symbol
    path, _, symbol = where.partition("::")
    for u in units:
        up, _, us = u.partition("::")
        if path == up and (not us or not symbol or symbol == us or symbol.startswith(us + ".")):
            return True
    return False


def _check_at(t: dict, p: dict, at: str | None) -> None:
    """The reviewer names what it reviewed; a verdict on another target would be recorded falsely (5.1)."""
    now = target_text(p)
    if not at:
        raise RLError("INVALID", f"--at names what you reviewed: the commit (7+ characters) or, in a conclusion "
                                 f"review, the draft D-x. {t['id']} waits on {now}")
    if p.get("commit"):
        commit, _, token = at.strip().partition("+")
        ok = len(commit) >= 7 and p["commit"].startswith(commit.lower())
        if ok and (token or redesigned(p)) and token != design_token(p):  # a design named is always checked
            why = (f"was moved to the design {design_token(p)} at the same commit while it waited" if redesigned(p)
                   else f"waits on the design {design_token(p) or '(none)'}, not {token}")
            raise RLError("INVALID", f"{t['id']} {why}: review that design, then answer with --at {now}. A verdict "
                                     "is recorded only on the target its reviewer saw")
    else:
        ok = at.strip() == (p.get("target") or t.get("target_id"))
    if ok:
        return
    moved = [m for m in p.get("retargeted") or [] if (m.get("commit") or m.get("target") or "").startswith(at.strip())]
    how = (f" (its author moved it there from {target_text(moved[-1])} at {(moved[-1].get('at') or '')[:16]}: "
           + (f"git diff {moved[-1]['commit'][:12]} {p['commit'][:12]})" if p.get("commit") and moved[-1].get("commit")
              else f"rl show {p.get('target')})")) if moved else ""
    raise RLError("INVALID", f"{t['id']} waits on {now}, not {at}{how}: review {now}, then answer with --at {now}. A "
                             "verdict is recorded only on the target its reviewer saw")


def answer(store: Store, actor: Actor, rv: str, verdict: str, findings: list[dict] = (),
           close: list[dict] = (), answer_doc: str | None = None, at: str | None = None) -> dict:
    """The reviewer's verdict on the waiting review, given with the target it reviewed (--at): new findings
    (category, severity, text, loc; a finding located in the protected scope is a method finding unless
    engineering_reason says why not) and the earlier findings it closes (n, status fixed|constrained|withdrawn,
    conditions; or ref RV-x#Fn for a finding left open by an ended round of the same work: the same task's design,
    or the same draft decision's conclusion; closed there with closed_in naming this round, and closed_pass the
    review that did it). A finding the author rejected and the reviewer leaves open becomes disputed. The first review
    ends the round when it passes with no medium or high finding open; the last the round holds
    (limits.reviews_per_round) ends it whatever remains. The author is told (result wake)."""
    fl = Flags(actor.name if actor else "?")
    need(actor, "reviewer", what="answering a review", flags=fl)
    if verdict not in ("pass", "fail"):
        raise RLError("INVALID", "--verdict is pass or fail")
    prep = documents.prepare(store.project, answer_doc, "answer") if answer_doc else None
    warnings: list[str] = []
    with store.write() as tx:
        t = tx.require(rv, "Ticket")
        if t["kind"] != "review":
            raise RLError("INVALID", f"{rv} is an advice ticket: rl advise answer {rv} --doc ..")
        if t["status"] != "waiting":
            raise RLError("CONFLICT", f"{rv} is {t['status']}: no review of it waits for a verdict")
        passes = [dict(p) for p in t["passes"]]
        _check_at(t, passes[-1], at)
        units = _protected(tx, t)
        items = [dict(f) for f in t.get("findings") or []]
        done = reviews_done(t) + 1  # this review's number: the one that closes a finding is recorded with it
        closed_ns = set()
        earlier: dict[str, list[dict]] = {}  # an ended round of the task -> its findings as this answer leaves them
        closed_earlier: list[tuple[str, dict]] = []
        for c in close:
            if not isinstance(c, dict) or ("n" not in c and "ref" not in c):
                raise RLError("INVALID", "each --close item is {n, status: fixed|constrained|withdrawn, conditions}, "
                                         "or {ref: RV-x#Fn, status, ..} for a finding an ended round left open")
            status = c.get("status", "fixed")
            name = c.get("ref") or f"{rv}#F{c['n']}"
            if status not in ("fixed", "constrained", "withdrawn"):
                raise RLError("INVALID", "a closed finding is fixed, constrained or withdrawn")
            if status == "constrained" and not c.get("conditions"):
                raise RLError("INVALID", f"{name} closed by constraint needs its conditions")
            if "ref" in c:
                other, f = _earlier_finding(tx, t, str(c["ref"]), earlier, status)
                f.update(status=status, conditions=c.get("conditions"), closed_at=now_utc(), closed_by=actor.name,
                         closed_in=rv, closed_pass=done)
                closed_earlier.append((other, f))
                continue
            f = next((x for x in items if x["n"] == int(c["n"])), None)
            if f is None:
                raise RLError("NOT_FOUND", f"{rv}#F{c['n']} does not exist")
            f.update(status=status, conditions=c.get("conditions"), closed_at=now_utc(), closed_by=actor.name,
                     closed_pass=done)  # the finding stays that of the review that raised it (its "pass")
            closed_ns.add(f["n"])
        for other, its in earlier.items():  # in this write, with this round's answer
            tx.update(other, {"findings": its})
        for other, f in closed_earlier:
            tx.event("finding.closed", other, f"{other}#F{f['n']} {f['status']} in {rv} by {actor.name}")
        for f in items:  # the author's reason was read and the finding kept
            if f["status"] == "rejected" and f["n"] not in closed_ns:
                f.update(status="disputed", disputed_at=now_utc(), disputed_by=actor.name)
                warnings.append(f"{rv}#F{f['n']} was rejected by its author ({(f.get('rejected') or {}).get('reason')}"
                                "); you kept it, so it is disputed (closing it as withdrawn accepts the reason)")
        limit = per_round(tx)
        for raw in findings:
            if not isinstance(raw, dict):
                raise RLError("INVALID", "each finding is {category, severity, text, loc[, engineering_reason]}")
            for key in ("severity", "text"):
                if not raw.get(key):
                    raise RLError("INVALID", f"each finding needs {key}")
            if raw["severity"] not in ("low", "medium", "high"):
                raise RLError("INVALID", "severity is low, medium or high")
            category = raw.get("category") or "method"
            if category not in ("method", "engineering"):
                raise RLError("INVALID", "category is method or engineering")
            n = len(items) + 1
            if category == "engineering" and not raw.get("engineering_reason") and _in_protected(raw.get("loc"), units):
                fl.add("category", f"{rv}#F{n} at {raw.get('loc')} lies in the protected scope and is recorded as "
                                   "engineering without a reason why it is not a method finding")
            items.append({"n": n, "category": category, "severity": raw["severity"], "text": raw["text"],
                          "loc": raw.get("loc"), "engineering_reason": raw.get("engineering_reason"),
                          "status": "open", "pass": done})
        passes[-1].update(verdict=verdict, answered_at=now_utc(), by=actor.name)
        changes = {"findings": items, "passes": passes, "verdict": verdict, "answered_at": now_utc()}
        if prep:
            changes["answer_ref"] = documents.register(tx, prep, rv)
        left = open_issues({"findings": items})  # a low note neither keeps the round open nor flags it
        if done >= limit:
            status = "passed" if verdict == "pass" else "closed"
        else:
            status = "passed" if verdict == "pass" and not left else "answered"
        changes["status"] = status
        if status != "answered" and left:
            fl.add("open-findings", f"{rv} ended after {done} review(s) with {_names(t, left)} open")
        tx.update(rv, changes)
        written = fl.write(tx, rv)
        author = round_author(tx, t)
        tx.event("review.answered", rv, f"{verdict} at {target_text(passes[-1])}; {len(findings)} new finding(s), "
                                        f"{len(closed_ns)} closed" + (f", {sum(1 for c in close if 'ref' in c)} of "
                                                                      f"earlier rounds" if earlier else "")
                 + f" -> {status}")
    notes = len(open_notes({"findings": items}))
    end = ("" if status == "answered" else f"; the round has ended ({len(left)} finding(s) open)" if left else
           "; the round has ended") + (f"; {notes} low note(s) stay on the record, the author may skip them"
                                       if notes and status != "answered" else "")
    return {"id": rv, "status": status, "flags": written, "warnings": warnings, "wake": [author],
            "summary": f"{rv} {verdict} at {target_text(passes[-1])} -> {status} (review {done} of "
                       f"{limit}){end}; {author} is told"}


def _earlier_finding(tx: Tx, t: dict, ref: str, earlier: dict[str, list[dict]],
                     status: str = "fixed") -> tuple[str, dict]:
    """The finding ref (RV-x#Fn) of an ended round of the same work opened before round t, still open, as (its round,
    a dict this answer may change, kept in earlier for the write): the same task's design (a fix is credited at a
    commit that holds what the finding was raised on) or the same draft decision's conclusion (design 12-01, F3: a
    later round of the same draft takes back what an earlier one raised). Anything else cannot be recorded: refused
    (a later round's finding is about a later target; a closed one was disposed of already; another work's is not
    this round's to close)."""
    other, sep, n = ref.partition("#F")
    if not sep or not n.strip().isdigit():
        raise RLError("INVALID", f"--close ref {ref!r}: name the finding as RV-x#Fn")
    kind = t.get("review_kind")
    if kind not in ("design", "conclusion", "plan"):
        raise RLError("INVALID", f"{t['id']} is a {kind} review: only a design, a conclusion or a plan round closes "
                                 "findings of earlier rounds")
    o = tx.get(other, "Ticket")
    if not o or o["kind"] != "review" or o.get("review_kind") != kind or other == t["id"] or \
            (kind == "design" and o.get("task_id") != t.get("task_id")):
        what = f"design round of {t.get('task_id')}" if kind == "design" else f"{kind} round"
        raise RLError("INVALID", f"{ref} is not a finding of an earlier {what}")
    if not round_ended(tx, o):  # ended by the rule in force now: a limit that was lowered ends a round left answered
        raise RLError("INVALID", f"{other} is {o['status']}, not ended: its own reviewer closes its findings")
    if not earlier_round(o, t):
        raise RLError("INVALID", f"{other} was opened after {t['id']}: its findings are about a later target")
    its = earlier.setdefault(other, [dict(f) for f in o.get("findings") or []])
    f = next((x for x in its if x["n"] == int(n)), None)
    if f is None:
        raise RLError("NOT_FOUND", f"{ref} does not exist")
    if f["status"] in FINDING_CLOSED:
        raise RLError("INVALID", f"{ref} is {f['status']} already")
    if kind in ("conclusion", "plan"):
        now = (t.get("passes") or [{}])[-1].get("target") or t.get("target_id")
        was = finding_target(o, f)
        if was != now:
            raise RLError("INVALID", f"{ref} is about {was}, and {t['id']} reviews {now}: a finding is taken back in a "
                                     "later round of the same draft decision")
        return other, f
    # a fix is seen in code that holds what the finding was raised on; a withdrawal or a constraint is the
    # reviewer's judgement, recorded whatever the commit (after an amend, say)
    if status == "fixed" and not holds_finding(tx.project, o, f, (t.get("passes") or [{}])[-1]):
        raise RLError("INVALID", f"{ref} was raised at {target_text_of(o, f)}, which this round's target does not "
                                 "hold: a fix is credited at that commit and design or a later one (withdrawn or "
                                 "constrained, with the reason, are recorded whatever the commit)")
    return other, f


def raised_pass(o: dict, f: dict) -> dict:
    """The pass of round o that raised finding f ({} when the record does not say)."""
    passes = o.get("passes") or []
    n = f.get("pass") or 0
    return passes[n - 1] if 0 < n <= len(passes) else {}


def target_text_of(o: dict, f: dict) -> str:
    p = raised_pass(o, f)
    return ((p.get("commit") or "")[:12] or "?") + (f" ({p['design']})" if p.get("design") else "")


def holds_finding(project, o: dict, f: dict, at: dict) -> bool:
    """A pass at (its commit and design) can verify the fix of finding f of round o: at the commit f was raised at
    with the same design (a design changed at an unchanged commit is another target), or at a later commit (git
    says it holds it). Not when git cannot say, nor for a target that is no commit."""
    raised = raised_pass(o, f)
    commit, then = (at or {}).get("commit"), raised.get("commit")
    if not commit or not then:
        return False
    if commit == then:
        return not raised.get("design") or raised.get("design") == at.get("design")
    from .gitops import contains
    return bool(project is not None and contains(project, then, commit))


def earlier_round(o: dict, t: dict) -> bool:
    """Round o was opened before round t (ticket numbers grow)."""
    def number(rid: str) -> int:
        tail = rid.rsplit("-", 1)[-1]
        return int(tail) if tail.isdigit() else 0
    return number(o["id"]) < number(t["id"])


def reject(store: Store, actor: Actor, ref: str, reason: str) -> dict:
    """The author declines a finding with a reason; the reviewer's consent is not needed. The reviewer reads the
    reason at the recheck: it withdraws the finding (closes it) or keeps it (disputed)."""
    rv, sep, n = ref.partition("#F")
    if not sep or not n.strip().isdigit():
        raise RLError("INVALID", "name the finding: RV-x#Fn")
    if not (reason or "").strip():
        raise RLError("INVALID", "--reason says why the finding is declined: the reviewer reads it at the recheck")
    fl = Flags(actor.name if actor else "?")
    need(actor, "scientist", "researcher", what="rejecting a finding", flags=fl)
    warnings: list[str] = []
    nxt: list[str] = []
    with store.write() as tx:
        t = tx.require(rv, "Ticket")
        if t["kind"] != "review":
            raise RLError("INVALID", f"{rv} is an advice ticket, not a review round")
        items = [dict(f) for f in t.get("findings") or []]
        f = next((x for x in items if x["n"] == int(n)), None)
        if f is None:
            raise RLError("NOT_FOUND", f"{ref} does not exist")
        if f["status"] not in ("open", "disputed"):
            raise RLError("CONFLICT", f"{ref} is {f['status']} already" + (
                f" ({(f.get('rejected') or {}).get('reason')})" if f["status"] == "rejected" else "")
                + ": a recorded answer is not rewritten; discuss it (rl discuss) instead")
        f.update(status="rejected", rejected={"by": actor.name, "at": now_utc(), "reason": reason})
        tx.update(rv, {"findings": items})
        written = fl.write(tx, rv)
        tx.event("review.rejected", rv, f"F{f['n']} by {actor.name}: {reason}")
        if round_ended(tx, t):
            warnings.append(f"{rv} has ended: no recheck reads the reason; it stays on the finding")
        elif t["status"] == "answered":
            nxt.append(f"the reviewer reads the reason at the recheck: rl review request {t.get('target_id')} "
                       f"--recheck-of {rv}")
        else:
            nxt.append("the reviewer reads the reason when it answers the waiting review")
    return {"id": rv, "summary": f"{ref} rejected: {reason}", "flags": written, "warnings": warnings, "next": nxt}


def finding_owner(tx: Tx, rv: dict, finding: dict | None) -> str:
    """Who answers for a finding: a method finding the scientist who made the task (a public task's scientist
    session), an engineering finding or the round as a whole its author."""
    task = tx.get(rv["task_id"], "Task") if rv.get("task_id") else None
    if finding and finding.get("category") == "method" and task and task.get("kind") in ("execute", "prep"):
        return task.get("scientist_session") if task["creator"] == "coordinator" and task.get("scientist_session") \
            else task["creator"]
    return round_author(tx, rv)


# -- advice ---------------------------------------------------------------------------------------------------


def consult(store: Store, actor: Actor, question: str, routes: list[str] | None = None) -> dict:
    """Someone asks an advisor (8.7); the advisor session is told (result wake). routes: the main hypotheses it is about
    (design 2026-12-07, 3.1): ids or labels (a stage stands for its route), or all; a scientist that names none asks about
    its own route, anyone else about no route in particular. The advisor's pack lists their evidence."""
    from . import evidence_view
    fl = Flags(actor.name if actor else "?")
    need(actor, "scientist", what="a consultation", flags=fl)
    with store.write() as tx:
        ad = tx.next_id("Ticket", "AD")
        found = task_of(tx, actor)
        task = found["id"] if found else None
        scope = evidence_view.routes_in(tx, routes) if routes else evidence_view.own_routes(tx, actor)
        tx.create("Ticket", {"id": ad, "kind": "advice", "status": "waiting", "advice_kind": "consult",
                             "task_id": task, "requested_by": actor.name, "question": question,
                             "routes": scope or None})
        written = fl.write(tx, ad)
        tx.event("advice.requested", ad, question[:300])
    return {"id": ad, "routes": scope, "flags": written, "wake": [session_name("advisor", ad)],
            "summary": f"{ad} waits for an advisor" + (f", about {', '.join(scope)}" if scope else "")}


def advise(store: Store, actor: Actor, ad: str, answer_doc: str) -> dict:
    """The advisor's answer, a document on the ticket; whoever asked is told (result wake)."""
    fl = Flags(actor.name if actor else "?")
    need(actor, "advisor", what="answering an advice ticket", flags=fl)
    prep = documents.prepare(store.project, answer_doc, "advice")
    with store.write() as tx:
        t = tx.require(ad, "Ticket")
        if t["kind"] != "advice":
            raise RLError("INVALID", f"{ad} is a review round: rl review answer {ad} ..")
        if t["status"] != "waiting":  # its answer is recorded: a second one would rewrite it
            raise RLError("CONFLICT", f"{ad} is {t['status']}: its answer is recorded ({t.get('answer_ref') or '-'})")
        ref = documents.register(tx, prep, ad)
        tx.update(ad, {"status": "closed", "answer_ref": ref, "answered_at": now_utc()})
        written = fl.write(tx, ad)
        tx.event("advice.answered", ad, ref)
        from . import evidence_view  # the scientist of each route still being tested hears it too (design 3.4)
        scientists = [s for s in evidence_view.route_scientists(tx, t.get("routes") or []) if s != t["requested_by"]]
    told = [t["requested_by"], *scientists]
    return {"id": ad, "flags": written, "wake": told,
            "summary": f"{ad} answered ({ref}); {', '.join(told)} {'is' if len(told) == 1 else 'are'} told"}

