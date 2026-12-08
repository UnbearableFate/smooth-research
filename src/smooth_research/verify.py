"""Check lines: the mechanical facts under a conclusion, computed by the CLI when the conclusion is read (design 9.2,
9.3). The scientist reads a task's lines before accepting it; the coordinator reads a hypothesis's before
receiving it. Nothing here is stored.
"""

from __future__ import annotations

from pathlib import Path

from . import gitops
from .project import Project
from .research import last_final, task_design, task_experiment
from .reviews import blocking, conclusion_judgement, open_issues, open_notes, task_rounds
from .store import Tx
from .usage_view import usage_line
from .util import RLError


UNKNOWN = "unknown from these records"


def _safe(fn, *args, default: str = "unknown") -> str:
    try:
        return fn(*args)
    except RLError as exc:
        return f"{default} ({exc.message[:80]})"


def acceptance_text(tx: Tx, task: dict) -> str:
    """Who accepted a task and how, from its last task.accepted event (llm-opt bugfix design 3); the holder is shown
    apart, since the one who delivered is not the one who accepted."""
    events = [e for e in tx.all("Event", entity_id=task["id"]) if e["type"] == "task.accepted"]
    if not events:
        return "accepted"
    e = events[-1]
    text, who, at = e.get("summary") or "", e.get("actor") or "?", (e.get("created_at") or "")[11:16]
    sha = text.rsplit(" at ", 1)[-1].split()[0] if " at " in text else "?"
    if text.startswith("merged by hand"):
        return f"accepted by {who} ({at}, merged {sha})"
    if text.startswith("merged automatically on delivery"):
        return f"accepted automatically on delivery ({at}, merged {sha})"
    if text.startswith("finished after an interruption"):
        return f"accepted (finished after an interruption by {who}, {at}, merged {sha})"
    if text.startswith("merged at "):  # older records: a hand acceptance and an automatic one read alike
        return f"accepted ({text}), recorded by {who}"
    return f"accepted ({text})" + (f", recorded by {who}" if who else "")


def mainline_text(tx: Tx, project: Project, task: dict) -> str | None:
    """How the commit the mainline moved to stands with the task's tests (llm-opt bugfix design 3), or None before
    an acceptance."""
    if task["state"] != "accepted" or not task.get("merge_commit"):
        return None
    from .tasks import merge_state, target_label, test_state
    state = merge_state(tx, project, task)  # flagged, or failed at the merge commit since (owed a check then)
    if state is not None:
        if state.outcome == "unknown":
            return UNKNOWN
        if state.outcome == "pass":
            return f"merge {state.commit[:12]} " + state.text()
        if state.outcome == "fail":
            return f"merge test FAILED on {target_label(task.get('merge_into'))}: {state.text()} (merge-failed)"
        return f"merge {state.commit[:12]} not tested (flag untested)"
    accepted = [e for e in tx.all("Event", entity_id=task["id"]) if e["type"] == "task.accepted"]
    newer = accepted and any(e["type"] == "task.merging" for e in tx.all("Event", entity_id=task["id"])
                             if (e.get("summary") or "").startswith("merge commit "))
    if not newer:
        return "merge test result not recorded (older acceptance)"
    state = test_state(tx, project, task, task["merge_commit"])
    if state.outcome == "unknown":
        return UNKNOWN
    return f"merge {task['merge_commit'][:12]} " + (state.text() if state.record else "held the delivery already")


def design_count(project: Project, task: dict) -> int | None:
    base = task.get("design_commit")
    return gitops.commits_after_known(project, base, task.get("delivered_commit"), task.get("branch")) if base else None


def _artifact_path(address: str, tid: str, verification: dict) -> str:
    if Path(address).is_absolute():
        return address
    location = verification.get("read_at")
    if location == "project":
        return f"{address} (relative to the project root at import)"
    if location == "task":
        return f"{address} (relative to {tid}'s worktree at import)"
    if verification.get("check") == "ambiguous_locally":
        return f"{address} (location unresolved: copies differed at import)"
    return f"{address} (location unresolved: no absolute address recorded)"


def _dispatch_note(d: dict, latest: bool, task: dict) -> str:
    """What a dispatch said, whole. A dispatch's event keeps the note whole; an older one was cut at 500 characters, and
    the task still holds the latest note whole, which completes the latest dispatch's. An older cut one says so."""
    said = (d.get("summary") or "").strip()
    held = (task.get("dispatch_note") or "").strip()
    if latest and held.startswith(said) and len(held) > len(said):
        return held
    whole = latest and held == said  # the task's own copy of the latest note ends where the event's does: it is whole
    return said + (f" (the note may be cut here: its record ends at {len(d['summary'])} characters, the most an older event "
                   "kept; check the artifacts and keep the originals)" if len(d.get("summary") or "") == 500
                   and not whole else "")


def _artifact_lines(tx: Tx, task: dict, artifacts: list[tuple[str, str]]) -> list[str]:
    """The raw artifacts of a task's results, with what each dispatch said to do with them (design 2026-12-07, 6). Each
    artifact is placed by when its attempt was registered against the dispatch events: after a dispatch and before the next
    is that dispatch's batch, and a later note does not speak for an earlier batch. Whatever was registered before the
    first dispatch (a trial of the scientist's, say), or cannot be placed, is not covered by any note: check it, keep the
    originals. When one dispatch covers every artifact the plain form is shown: the list, then the note. A task never
    dispatched shows the note it holds, if any."""
    one = list(dict.fromkeys(f"  {text}" for _, text in artifacts))
    dispatched = tx.events("task.dispatched", task["id"])
    if not dispatched:
        return ["run artifacts (recorded addresses):", *one] + (
            [f"dispatch note (what to do with the raw artifacts): {task['dispatch_note']}"]
            if task.get("dispatch_note") else [])
    registered: dict[str, int | None] = {}
    for attempt, _ in artifacts:
        found = tx.events("run.register", attempt)
        registered[attempt] = found[0]["seq"] if found else None
    batches: list[list[str]] = []
    placed: set[str] = set()
    for n, d in enumerate(dispatched):
        end = dispatched[n + 1]["seq"] if n + 1 < len(dispatched) else None
        mine = [text for attempt, text in artifacts if registered[attempt] is not None
                and registered[attempt] > d["seq"] and (end is None or registered[attempt] < end)]
        placed.update(mine)
        batches.append(list(dict.fromkeys(mine)))
    rest = list(dict.fromkeys(text for _, text in artifacts if text not in placed))
    if len(dispatched) == 1 and not rest:
        return ["run artifacts (recorded addresses):", *one,
                f"dispatch note (what to do with the raw artifacts): {_dispatch_note(dispatched[0], True, task)}"]
    out = ["run artifacts (recorded addresses), under the dispatch each batch was registered after (each dispatch note "
           "speaks for its own batch):"]
    for n, (d, mine) in enumerate(zip(dispatched, batches)):
        out.append(f"  dispatch {n + 1} ({(d.get('created_at') or '')[:16]}): the note says: "
                   + (_dispatch_note(d, n + 1 == len(dispatched), task) or "(no note was given)"))
        out += [f"    {text}" for text in mine] or ["    (no artifact of an attempt registered under it)"]
    if rest:
        out += ["  not placed under any dispatch (registered before the first, or the records do not say when): no note "
                "covers these, so check them and keep the originals:", *[f"    {text}" for text in rest]]
    return out


def _cleanup_lines(tx: Tx, attempts: list[str]) -> list[str]:
    """What the attempts' cleanups did to the artifacts above (design 2026-12-08, 4.4): a cleaned output is not lost, and
    one whose cleanup is not recorded is not known to be gone."""
    from . import cleanups
    out = []
    for a in attempts:
        att = tx.get(a, "Attempt")
        if not att:
            continue
        d = cleanups.declared(tx, att)
        note = cleanups.artifact_note(att, d)
        owed = cleanups.owes(tx, att)
        if note or owed:
            out.append(f"  {a}: " + note + ("; " if note and owed else "")
                       + (f"its design's cleanup is not recorded as done (rl run cleanup {a})" if owed else ""))
    return (["cleanup of the outputs (a file it deleted is not lost: the records say it did):", *out] if out else [])


def task_lines(tx: Tx, project: Project, task: dict) -> list[str]:
    """9.2: for an execute or prep task. Every line that needs git says it does not know when git cannot say (a
    snapshot of records only), and the others are written all the same."""
    tid = task["id"]
    tip = task.get("delivered_commit")
    base = task.get("design_commit")
    head = f"{tid} " + (acceptance_text(tx, task) if task["state"] == "accepted" else task["state"]) \
        + (f" · held by {task['holder']}" if task.get("holder") else "")
    if task.get("branch"):
        head += f" · branch {task['branch']}"
    if base:
        count = design_count(project, task)
        head += (f" · {count} commit(s) after design {base[:9]}" if count is not None else
                 f" · cannot count commits after design {base[:9]}")
    lines = [head]
    from .tasks import dispatch_wait
    wait = dispatch_wait(tx, task)
    if wait:
        lines.append(f"dispatch wait: {wait.text}")
    runs = tx.all("Run", task_id=tid)
    attempts = [a for r in runs for a in tx.all("Attempt", run_id=r["id"])]
    ended = [a for a in attempts if a["execution_state"] == "ended"]
    ok = [a for a in ended if a["outcome"] == "success"]
    lines.append(f"attempts   {len(ended)} ended: {len(ok)} success, {len(ended) - len(ok)} other"
                 + (f"; {len(attempts) - len(ended)} not ended" if len(attempts) > len(ended) else ""))
    results = [x for a in attempts for x in tx.all("Result", attempt_id=a["id"])]
    evidence_runs = [r for r in runs if r["category"] == "evidence"]
    if task["kind"] == "execute":
        dev = [r for r in evidence_runs if r.get("deviates")]
        lines.append(f"arms       {len(evidence_runs) - len(dev)}/{len(evidence_runs)} evidence runs match the "
                     f"design, {len(dev)} deviation(s)" + (f" ({', '.join(r['id'] for r in dev)})" if dev else ""))
        evs = [e["id"] for e in tx.all("Evidence", task_id=tid)]
        lines.append(f"results    {len([r for r in results if r['status'] == 'complete'])} complete; evidence "
                     f"{', '.join(evs) or 'none'}")
    artifacts: list[tuple[str, str]] = []  # (the attempt, the line)
    for result in results:
        checks = result.get("verification") or []
        for index, artifact in enumerate(result["manifest"].get("artifacts") or []):
            if not isinstance(artifact, dict):
                continue
            role = f" ({artifact['role']})" if artifact.get("role") else ""
            for key in ("path", "uri"):
                address = artifact.get(key)
                if isinstance(address, str) and address:
                    if key == "path":
                        check = checks[index] if index < len(checks) else {}
                        address = _artifact_path(address, tid, check if check.get("path") == address else {})
                    artifacts.append((result["attempt_id"], f"{result['attempt_id']} {result['id']}{role} {key}: {address}"))
    if artifacts:
        lines += _artifact_lines(tx, task, artifacts)
    lines += _cleanup_lines(tx, [a["id"] for a in attempts])
    rounds = [r for r in task_rounds(tx, tid) if r.get("review_kind") == "design"]
    if rounds:
        r = rounds[-1]
        issues = open_issues(r)  # medium or high: what asks for something; low findings are notes
        method = [f for f in issues if f["category"] == "method"]
        lines.append(f"review     {r['id']} {r['status']} · {len(issues)} open (medium+), {len(method)} of them method"
                     + (f" · {len(open_notes(r))} low note(s)" if open_notes(r) else "")
                     + (f" · {len(blocking(r))} blocking" if blocking(r) else ""))
    elif task.get("fast_lane"):  # older records: the fast lane was removed (2026-11-27 design 8.1)
        lines.append("review     fast lane (an older record): the last passed review of this experiment covered it")
    else:
        lines.append("review     none")
    exp = task_design(tx, tid) if task["kind"] == "execute" else None  # as handed over to this task
    if exp and base and tip:
        units = list(exp.get("protected") or [])
        try:
            changed = gitops.protected_changes(project, base, tip, units)
            if changed:
                stats = "; ".join(f"{u} {gitops.diffstat(project, base, tip, u)}" for u in changed)
                rechecked = [r["id"] for r in rounds if any(p.get("commit") == tip for p in r.get("passes") or [])]
                lines.append(f"protected  {stats} changed after design"
                             + (f", rechecked in {', '.join(rechecked)}" if rechecked else ", NOT rechecked"))
            else:
                lines.append("protected  unchanged since design")
        except RLError:
            lines.append(f"protected  {UNKNOWN}")

        from .tasks import merge_target, target_label
        into = merge_target(tx, task)
        where = target_label(into)  # what the acceptance merges into: the mainline, or the route's branch

        def on_main() -> str:
            main = gitops.target_name(project, into)
            fork = gitops.git(gitops.top(project), "merge-base", base, main, check=False)
            if not fork:  # no common commit (the branch is gone, or unrelated): nothing was compared, not "unchanged"
                raise RLError("GIT", f"no merge base of {base[:12]} and {main}")
            found = ", ".join(gitops.protected_changes(project, fork, main, units))
            return (f"changed on {where} since design: {found}" if found else f"unchanged on {where} since design")
        lines.append(f"protected  on {where}: " + _safe(on_main, default=UNKNOWN))
    if tip and task["kind"] in ("execute", "prep"):
        from .tasks import test_command, test_state
        what = "semantic tests" if task["kind"] == "execute" else "done check"
        lines.append(f"tests      {what} at the delivered commit: {test_state(tx, project, task, tip).text()} "
                     f"({test_command(tx, task)})")
    main_line = mainline_text(tx, project, task)
    if main_line:
        lines.append(f"route      into {task['merge_into']}: {main_line}" if task.get("merge_into")
                     else f"mainline   {main_line}")
    lines.append("usage      " + usage_line(tx, task))
    outputs = task.get("outputs") or []
    lines.append(f"outputs    {len(outputs)} registered" + (f": {', '.join(o['path'] for o in outputs[:4])}"
                                                            + (" ..." if len(outputs) > 4 else "") if outputs else ""))
    if task.get("merge_state"):
        lines.append(f"merge      {task['merge_state']}" + (f": {task['merge_note']}" if task.get("merge_note") else ""))
    lines += _flag_lines(tx, project, task)
    return lines


def _flag_lines(tx: Tx, project: Project | None, *recs: dict) -> list[str]:
    """The process flags of the records (5.1): what was not done by the process, for the one who reads on; each
    one settled since says so (llm-opt bugfix design 5.3)."""
    from .flags import line, settled
    return [f"flag       {r['id']} {line(f, settled(tx, project, r, f))}" for r in recs for f in r.get("flags") or []]


def hypothesis_lines(tx: Tx, task: dict, project: Project | None = None) -> list[str]:
    """9.3: for a hypothesis task the coordinator receives."""
    hyps = [tx.require(e["id"]) for e in tx.out(task["id"], "targets") if e["id"].startswith("H-")]
    decs = [d for d in tx.all("Decision", task_id=task["id"]) if d["kind"] in ("verdict", "stop")]
    from .tasks import dispatch_wait
    wait = dispatch_wait(tx, task)
    lines = [f"dispatch wait: {wait.text}"] if wait else []
    for h in hyps:
        # what stands for the target among this task's decisions: the one finalized last (not the highest number); with
        # none final yet, its newest draft
        d = last_final(tx, h["id"], ("verdict", "stop"), lambda x: x.get("task_id") == task["id"]) or next(
            (x for x in reversed(decs) if any(e["id"] == h["id"] for e in tx.out(x["id"], "decides"))), None)
        if d is None:
            lines.append(f"{h['id']} by {task.get('holder')} · no decision")
            continue
        what = (f"{d['evidence_status_set']}" if d["kind"] == "verdict"
                else f"stopped, {h['id']} {d.get('disposition_set')}")
        lines.append(f"{h['id']} by {d.get('author')} · decision {d['id']} ({d['state']}): {what}")
        j = conclusion_judgement(tx, d["id"])  # what the reviews say of this decision, not of the round's latest draft
        r = j["round"]
        ruled = f" after ruling {r['ruled'].get('by')}" if r and isinstance(r.get("ruled"), dict) else ""
        if r is None:  # a review that waited was moved to a later draft: this one was never reviewed
            moved = next((t for t in tx.all("Ticket") if t["kind"] == "review" and t.get("review_kind") == "conclusion"
                          and any(m.get("target") == d["id"] for p in t.get("passes") or []
                                  for m in p.get("retargeted") or [])), None)
            lines.append(f"review       not reviewed: {moved['id']} moved on to {moved.get('target_id')}" if moved
                         else "review       no conclusion review")
        elif j["passed"]:
            lines.append(f"review       conclusion review {r['id']} passed {d['id']}{ruled}")
        elif j["answered"]:
            lines.append(f"review       conclusion review {r['id']} did not pass {d['id']}{ruled}")
        elif r.get("target_id") != d["id"]:  # a recheck moved the round to a later draft: this one was not answered
            lines.append(f"review       not reviewed: {r['id']} moved on to {r.get('target_id')}")
        else:
            lines.append(f"review       not reviewed yet: {r['id']} {r['status']}")
    exps: dict[str, str] = {}  # the experiments as handed over to the children first, then drafts not handed over
    kids = [tx.require(e["id"]) for e in tx.inc(task["id"], "part_of")]
    execs = [k for k in kids if k["kind"] == "execute"]
    for k in execs:
        exp = k.get("sealed_design")
        if exp:
            key = f"{exp['id']}@{exp['revision']}"
            exps[key] = (exps.get(key) or key + " sealed for") + f" {k['id']}"
    for k in execs:
        live = task_experiment(tx, k["id"])
        if live:
            key = f"{live['id']}@{live['revision']}"
            state = ("sealed by another task's handover" if live.get("design_commit") else
                     "draft" if not k.get("sealed_design") else "newer draft, not handed over")
            exps.setdefault(key, f"{key} {state}"
                            + (f" (revised: {live['revision_reason'][:60]})" if live.get("revision_reason") else ""))
    lines.append("experiments  " + ("; ".join(exps.values()) or "none (a composite or a stop)"))
    done = [k for k in kids if k["state"] == "accepted"]
    cancelled = [k for k in kids if k["state"] == "cancelled"]
    lines.append(f"tasks        {len(done)} accepted and merged, {len(cancelled)} cancelled, "
                 f"{len(kids) - len(done) - len(cancelled)} open")
    lines.append("usage        " + usage_line(tx, task))
    affects = []
    for h in hyps:
        for e in tx.inc(h["id"], "assumes"):
            other = tx.require(e["id"])
            busy = [t for t in tx.inc(other["id"], "targets") if tx.require(t["id"]).get("kind") == "hypothesis"]
            state = tx.require(busy[-1]["id"])["state"] if busy else other["disposition"]
            affects.append(f"{other['id']} ({state})")
    if affects:
        lines.append("affects      " + ", ".join(affects))
    proposed = [tx.require(e["id"]) for h in hyps for e in tx.inc(h["id"], "derived_from") if e.get("primary")]
    proposed = [p for p in proposed if p["disposition"] == "candidate"]
    if proposed:
        lines.append("next         proposed children " + ", ".join(p["id"] for p in proposed))
    lines += _flag_lines(tx, project if project is not None else getattr(tx, "project", None),
                         task, *hyps, *decs, *kids)
    return lines
