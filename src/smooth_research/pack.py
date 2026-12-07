"""Packs: the one screen a new conversation reads, put together from the records when it is read (design 11.5).

Every pack has the same five blocks, cut to a budget in this order: the role card; the card of the thing this
session is for; its inbox; the necessary material (one line per record, the oldest cut first, with a count of what
was cut); what else can be fetched by id. Nothing here is stored.
"""

from __future__ import annotations

import shlex

from pathlib import Path

from . import documents, gitops, inbox, labels, refs
from .cards import bug_reports_line, card
from .flags import line as flagline, open_flags
from .project import constraint_tiers
from .research import STAGE, brief, parent_of, route_of, stages_of, task_design, task_experiment, tree_lines
from .reviews import blocking, open_issues, open_notes, per_round, round_ended, target_text, task_rounds
from .roles import Actor, parse, task_of
from .runs import attempt_status, executing
from .schema import TASK_DONE
from .store import Store, Tx
from .tasks import dispatch_wait, phase_tasks, schedule_lines, waits_on, work_dir
from .usage_view import task_usage_short, usage_line
from .util import RLError, now_utc
from .verify import design_count, hypothesis_lines, task_lines

BUDGETS = {"coordinator": 6000, "scientist": 12000, "researcher": 7000, "reviewer": 6000, "advisor": 6000,
           "tree": 12000}


def _section(title: str, lines: list[str]) -> str:
    return f"## {title}\n" + ("\n".join(lines) if lines else "(none)")


def _fit(blocks: list[tuple[str, list[str], bool]], budget: int) -> str:
    """Blocks are (title, lines, cuttable); cuttable ones lose their oldest (first) lines until the pack fits."""
    def size() -> int:
        return sum(len(t) + sum(len(x) + 1 for x in ls) for t, ls, _ in blocks)
    blocks = [(t, list(ls), c) for t, ls, c in blocks]
    cut = {t: 0 for t, _, _ in blocks}
    while size() > budget:
        victims = [(t, ls) for t, ls, c in blocks if c and len(ls) > 1]
        if not victims:
            break
        t, ls = max(victims, key=lambda v: sum(len(x) for x in v[1]))
        ls.pop(0)
        cut[t] += 1
    out = []
    for t, ls, _ in blocks:
        if cut[t]:
            ls = [f"({cut[t]} older line(s) cut; rl show / rl history for them)"] + ls
        out.append(_section(t, ls))
    return "\n\n".join(out)


def _doc_text(store: Store, tx: Tx, ref: str | None, limit_chars: int = 4000) -> list[str]:
    if not ref:
        return []
    try:
        rev = documents.resolve(tx, ref)
        text = documents.read(store.project, rev)
    except RLError as exc:
        return [f"{ref}: unreadable ({exc.message})"]
    if len(text) > limit_chars:
        text = text[:limit_chars] + f"\n… (cut; rl show {ref} prints it all)"
    return [f"{ref} ({rev['source_path']}):", text]


def _inbox(tx: Tx, store: Store, who: str) -> list[str]:
    items = inbox.for_recipient(tx, store.project.config, who)
    return inbox.render(items, who).splitlines()[1:] or ["nothing waits on you: you may end your turn (work handed to you is announced to you, and rl inbox lists it any "
                                                  "time), or go on with independent work"]


def _source_label(test: dict) -> str:
    """A test job run in the task worktree whose start and end checks did not both say ok (design 010-012, 4.4)."""
    from .tasks import refuted
    check = test.get("source_check")
    if not check or check == "ok":
        return ""
    return " (source mismatch: not counted)" if refuted(check) else " (source unverified)"


def build(store: Store, actor: Actor) -> dict:
    role = actor.role
    gitops.warm(store)
    with store.read() as tx:
        if role == "coordinator":
            body = _coordinator(store, tx)
        elif role == "scientist":
            body = _scientist(store, tx, actor)
        elif role == "researcher":
            body = _researcher(store, tx, actor)
        elif role == "reviewer":
            body = _reviewer(store, tx, actor)
        elif role == "advisor":
            body = _advisor(store, tx, actor)
        elif role == "tree":
            body = _tree(store, tx)
        else:
            raise RLError("INVALID", f"no pack for {actor.name}")
        blocks = body + [("Your inbox", _inbox(tx, store, actor.name), False)]
    from .launch import rl_command
    cli = rl_command(store.project)
    head = (f"# Pack · {actor.name} · {now_utc()[:16]} UTC\nRead from the records only; nothing was queried."
            + (f"\nThe CLI is {cli}: write that path wherever this pack says `rl`." if cli != "rl" else "")
            + f"\n{bug_reports_line(store.project.root)}")
    text = head + "\n\n" + card(role) + "\n\n" + _fit(blocks, BUDGETS[role])
    return {"pack": text, "summary": text}


# -- coordinator ----------------------------------------------------------------------------------------------


CONSTRAINT_LINES = 25  # how much of docs/constraints.md the coordinator's pack shows


def _constraints_lines(path: Path) -> list[str]:
    """The first lines of the constraints, with the path of the whole text when it is longer (a file that is not
    UTF-8 shows replacement characters: what is recorded and sealed is the file's own bytes)."""
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    shown = lines[:CONSTRAINT_LINES]
    if len(lines) > CONSTRAINT_LINES:
        shown.append(f"[cut here: {len(lines) - CONSTRAINT_LINES} more lines; the whole text is {path}]")
    return shown


def _coordinator(store: Store, tx: Tx) -> list[tuple[str, list[str], bool]]:
    plan = store.project.plan_path
    title = ""
    if plan.is_file():
        first = [x for x in plan.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()][:1]
        title = first[0].lstrip("# ").strip() if first else ""
    constraints = store.project.root / "docs" / "constraints.md"
    cons = _constraints_lines(constraints)
    project = [f"plan: {store.project.rel(plan)}" + (f" — {title}" if title else "")] + cons
    phases = []
    for ph in tx.all("Phase"):
        ts = phase_tasks(tx, ph["id"])
        done = len([t for t in ts if t["state"] in TASK_DONE])
        phases.append(f"{ph['id']} {ph['title']} · {done}/{len(ts)} done"
                      + (f" · budget (shown only) {ph['budget']}" if ph.get("budget") else ""))
    from .tree import current_request, draft_digest, recorded_draft, repository_due, schedule_rows
    req = current_request(tx)
    other = [f"tree request {req['n']}: {req['state']}" + (f" ({req['recorded']})" if req.get("recorded") else
                                                           " (the tree builder works on it with the user)"
                                                           if req["state"] == "open" else "")] if req else []
    if digest := draft_digest(store.project):
        if owner := recorded_draft(tx, digest):
            other.append(f"retained tree draft: recorded by {owner}")
        else:
            other.append("tree draft: research/tree-draft/tree.yaml (awaiting approval; rl view draws it)")
    if repository_due(tx, store.project.config):
        other.append("rl compute repo is not done yet: once, before the first task (a warning from it is the user's; "
                     "the research does not wait)")
    other += [f"{t['id']} tree/{t['state']} (an older tree task)" for t in tx.all("Task", kind="tree")
              if t["state"] not in TASK_DONE]
    other += [f"{t['id']} {t['kind']}/{t['state']} {t['title']}" for t in tx.all("Task")
              if t["kind"] in ("phase", "prep") and t["creator"] == "coordinator" and t["state"] not in TASK_DONE]
    rows = schedule_rows(tx, store.project)  # one row per route: what holds it back (stages are their scientists')
    ready = [r.line() for r in rows if r.ready]
    waiting = [r.line() for r in rows if not r.ready]
    waiting += schedule_lines(tx, skip={r.task for r in rows if r.task})  # tasks of routes decided or not shown above
    recent = sorted([t for t in tx.all("Task", kind="hypothesis") if t["state"] == "accepted"],
                    key=lambda t: t.get("updated_at") or "")[-2:]
    received = [x for t in recent for x in [f"{t['id']}: {t.get('conclusion') or ''}"] + hypothesis_lines(tx, t)]
    return [("Project: goal and constraints", project, False),
            ("Phases", phases, True),
            ("Schedule: routes that can start now (yours to schedule)", ready, False),
            ("Schedule: the other routes and the hypothesis tasks", waiting, True),
            ("Tree, phase and public tasks", other, True),
            ("Last received hypothesis tasks", received, True),
            ("Fetch by id", ["rl show T-x|H-x|D-x|RQ-x · rl tree · rl inbox --item N · rl status",
                             "Not in this pack: the plan's full text (read it once at the start), code, logs, diffs. "
                             "To explain details to the user, have a read-only subagent read them."], False)]


# -- tree builder ---------------------------------------------------------------------------------------------


def _tree(store: Store, tx: Tx) -> list[tuple[str, list[str], bool]]:
    """The tree builder (design 2026-11-29): its request, where the drafts are, the tree as recorded."""
    from .tree import CONSTRAINTS_FILE, DRAFT_DIR, DRAFT_FILE, constraints_draft, draft_digest, recorded_draft, request_lines
    digest = draft_digest(store.project)
    owner = recorded_draft(tx, digest)
    draft = (f"retained draft completed by {owner}" if owner else
             "written, awaiting approval (rl view draws it)" if digest else "not written yet")
    drafts = [f"{DRAFT_DIR}/{DRAFT_FILE}: {draft}",
              f"{DRAFT_DIR}/{CONSTRAINTS_FILE}: " + ("written" if constraints_draft(store.project).is_file()
                                                    else "not written yet"),
              f"docs/constraints.md: {'exists' if store.project.constraints_path.is_file() else 'not yet'}"]
    return [("The tree request: what to draft from", request_lines(tx), False),
            ("The drafts", drafts, False),
            ("Hypothesis tree as recorded", tree_lines(tx) or ["(no hypotheses yet)"], True),
            ("Fetch", ["rl tree prompt: your instructions, the documents and the user's words in full · rl tree check "
                       "· rl view · rl show H-x|D-x"], False)]


# -- scientist ------------------------------------------------------------------------------------------------


def _task_card(store: Store, tx: Tx, t: dict) -> list[str]:
    lines = [f"{t['id']} {t['kind']} · {t['state']}" + (f" · held by {t['holder']}" if t.get("holder") else "")
             + f" · {t['title']}"]
    for key in ("reason", "priority", "envelope", "requirement", "done_check", "estimate",
                "block_reason", "block_note", "answer_note", "return_note", "dispatch_note", "merge_state",
                "merge_note", "worktree", "branch"):
        if t.get(key) not in (None, ""):
            lines.append(f"{key}: {_worktree(store, t) if key == 'worktree' else t[key]}")
    wait = dispatch_wait(tx, t)
    if wait:
        lines.append(f"dispatch wait: {wait.text}")
    waiting = [dep for dep in waits_on(tx, t["id"]) if not wait or dep != wait.target]
    if waiting:
        lines.append(f"waits on {', '.join(waiting)} (not accepted yet): " + (
            "do what does not need it (you may end your turn: when it is accepted you are told, and rl inbox lists it), "
            "then merge the mainline into the branch" if t.get("worktree") else "its branch is made from the mainline when it is "
            "accepted, and its holder is told"))
    lines += [f"flag: {flagline(f)}" for f in open_flags(tx, store.project, t)]  # the ones still standing (5.3)
    return lines


def source_lines(store: Store, h: dict) -> list[str]:
    """Where a hypothesis comes from (7.3): its source as recorded, and the document it names (the plan when it
    names none). The pack gives the path; the agent reads what it needs."""
    from .tree import source_parts
    doc, section = source_parts(store.project, h.get("source"))
    doc = doc or store.project.rel(store.project.plan_path)
    where = store.project.abs(doc)  # the project's own file, in its main checkout: a task worktree may not have it (G1)
    missing = "" if where.is_file() else " (not found)"
    return [f"  source: {where}{missing}" + (f" § {section}" if section else "")]


def _output_where(store: Store, tid: str, path: str, commit: str | None = None) -> str:
    """An output of another task, as it can be read from here (design 12-01, G1; review point 5): the file of the commit that
    task delivered, which stays what it was, named by the repository's own object name (the commit and the path from the
    top of the repository, one quoted word: the same file from any directory, a name with spaces too). Nothing is asked of
    git here (the records are read under a lock): where the producer's own files are now is not offered as the delivered
    ones, since they go on and a filter may make them differ from what was committed."""
    if not commit:  # an older record that names no commit: where the file is now, as it was
        try:
            there = gitops.checkout_in(store.project, tid) / path
        except RLError:
            return path
        return f"{path} (in {tid}'s checkout: {there})" if there.exists() else path
    try:
        name = f"{commit[:12]}:{gitops.prefix(store.project)}{path}"
    except RLError:  # restored away from its repository (rl restore): the commit and the path are what the records hold
        return (f"{path} (delivered in {commit[:12]}: read it in the repository the project came from, where the path is "
                "relative to the project's directory)")
    return f"{path} (as delivered: git show {shlex.quote(name)}; once {tid} is accepted and you have merged the mainline, " \
           "the same path in your own checkout)"


def _worktree(store: Store, t: dict) -> str:
    """The task's worktree in this project (a project restored elsewhere has its own), as the watcher opens it."""
    try:
        here = gitops.checkout_in(store.project, t["id"])
    except RLError:
        return t.get("worktree") or "-"
    # removed by its acceptor, or a project moved: rl says only that it is not there (009 design 2.3)
    if here.is_dir():
        return str(here)
    return str(here) + (" (missing; its session works from the project root)" if t.get("state") in TASK_DONE
                        else " (missing)")


def _compute(store: Store) -> list[str]:
    """The resources, and the login-node policy when it applies."""
    from .compute import pack_text
    return pack_text(store.project).splitlines()


STAGES_SHOWN = 30


def _stages(tx: Tx, routes: list[str]) -> tuple[list[str], list[str]]:
    """The stages of these routes in tree order, one line each (label, id, state, title, cost, the experiments that test it,
    its gate), and every stage's id (design 2026-12-07, 2.5)."""
    rows, ids = [], []
    for r in routes:
        for depth, k in stages_of(tx, r):
            ids.append(k["id"])
            status = k["evidence_status"] if k["evidence_status"] != "untested" else k["disposition"]
            tests = [labels.name(tx.require(e["id"])) for e in tx.inc(k["id"], "tests")]
            rows.append(f"{'  ' * (depth - 1)}{k['label']} {k['id']} [{status}] {k['title']} · cost {k.get('cost') or '-'}"
                        + (f" · tested by {', '.join(tests)}" if tests else "") + f" — gate: {k['statement'][:160]}")
    if len(rows) > STAGES_SHOWN:
        rows = rows[:STAGES_SHOWN] + [f"(+{len(rows) - STAGES_SHOWN} more: rl hypothesis list)"]
    return rows, ids


def _gate_lines(tx: Tx, exp_id: str) -> list[str]:
    """For a design review: the stage an experiment tests, with its gate, and the nearest stage before it that has a
    verdict (its state and decision), where one does (design 2026-12-07, 2.5). The experiment tests the revision its
    tests edge holds; only the current statement is kept, so a stage revised since says so (review point 1, finding 4)."""
    out = []
    for e in tx.out(exp_id, "tests"):
        k = tx.get(e["id"], "Hypothesis")
        if not k or k.get("kind") != STAGE:
            continue
        line = f"tests the stage {labels.name(k)} ({k['id']}); its gate: {k['statement']}"
        if e.get("revision") is not None and e["revision"] != k["revision"]:
            line += (f" (the experiment was designed against {k['id']}@{e['revision']}; the gate shown is "
                     f"@{k['revision']}, changed since: rl history {k['id']})")
        out.append(line)
        before, found = parent_of(tx, k["id"]), None
        while before and (a := tx.require(before, "Hypothesis")).get("kind") == STAGE:
            if a["evidence_status"] != "untested":
                found = a
                break
            before = parent_of(tx, before)
        if found:
            # its state and its decision from the one verdict finalized last (event order), not the highest number
            verdicts = [d for x in tx.inc(found["id"], "decides") if (d := tx.require(x["id"], "Decision"))["kind"]
                        == "verdict" and d["state"] == "final"]
            last = max(verdicts, key=lambda d: (max((v["seq"] for v in tx.events("decision", d["id"])), default=0),
                                                d.get("final_at") or "", d["id"]), default=None)
            out.append(f"the nearest stage before it with a verdict: {labels.name(found)} ({found['id']}) "
                       f"{(last or {}).get('evidence_status_set') or found['evidence_status']}"
                       + (f", {last['id']}" if last else ""))
        else:
            out.append("no stage before it has a verdict")
    return out


def _scientist(store: Store, tx: Tx, actor: Actor) -> list[tuple[str, list[str], bool]]:
    t = task_of(tx, actor)
    if t is None:
        raise RLError("NOT_FOUND", f"{actor.name} works on no task: no hypothesis task tests {actor.subject} (the "
                                   "coordinator makes and releases one: rl task create --kind hypothesis ..)")
    fetch = ("Fetch by id", ["rl show EV-x|RV-x|AD-x|D-x · rl task check T-x · rl paper search ..",
                             f"Your documents go in {work_dir(t['id'])}/ in your worktree; commit them."], False)
    if t["kind"] == "tree":  # older records: the tree builder drafts the tree now (7.2, design 2026-11-29)
        return [("Tree task card (an older task)", _task_card(store, tx, t) + [
                    "Tree tasks are no longer worked on: the coordinator cancels this one and opens the tree "
                    "builder (rl tree open). Deliver what you have; otherwise you may end your turn."], False),
                ("Current tree", tree_lines(tx) or ["(no hypotheses yet)"], True), fetch]
    if t["kind"] == "phase":
        ph = next((tx.require(e["id"]) for e in tx.out(t["id"], "targets") if e["label"] == "Phase"), None)
        rows = []
        for ht in phase_tasks(tx, ph["id"]) if ph else []:
            rows.append(f"{ht['id']} {ht['kind']}/{ht['state']} {task_usage_short(tx, ht)} {ht.get('conclusion') or ''}")
            for d in tx.all("Decision", task_id=ht["id"]):
                if d["kind"] in ("verdict", "stop"):
                    rows.append("  " + brief(d))
        return [("Phase task card", _task_card(store, tx, t) + ([f"phase {ph['id']}: {ph['title']}"] if ph else []), False),
                ("The phase's tasks, conclusions and decisions", rows, True),
                ("Hypothesis tree", tree_lines(tx), True), fetch]
    if t["kind"] == "prep":
        atts = [f"{a['id']} {a['execution_state']}/{a['outcome']}" for r in tx.all("Run", task_id=t["id"])
                for a in tx.all("Attempt", run_id=r["id"])]
        rounds = [f"{r['id']} {r['status']} · {len(open_issues(r))} open"
                  + (f" · {len(open_notes(r))} low note(s)" if open_notes(r) else "") for r in task_rounds(tx, t["id"])]
        return [("Preparation task card (handed to you)", _task_card(store, tx, t), False),
                ("Attempts", atts, True), ("Review rounds", rounds, True), fetch]
    # hypothesis task
    hyps = [tx.require(e["id"]) for e in tx.out(t["id"], "targets") if e["label"] == "Hypothesis"]
    cardl = _task_card(store, tx, t)
    for h in hyps:
        tier = h.get("tier") or "undecided"
        ceiling = constraint_tiers(store.project).get(tier)
        cardl += [f"{h['id']} {h.get('label')}: {h['statement']}", f"  scope: {h.get('scope') or '-'} · purpose: "
                  f"{h.get('purpose') or '-'}" + (" · composite" if h.get("composite") else ""),
                  f"  tier: {tier}" + (f" ({ceiling}, docs/constraints.md)" if ceiling else "")
                  + f" · cost estimate: {h.get('cost') or '-'}"]
        cardl += source_lines(store, h)
        cardl += [f"  flag: {flagline(f)}" for f in open_flags(tx, store.project, h)]
    cons = store.project.constraints_path  # in the project's main checkout, where rl tree record writes it: not in your worktree
    cardl += [f"constraints: {cons}" + ("" if cons.is_file() else " (not found)")
              + " — what only the user may change: claims in scope, data and compute use, the resource ceiling, "
              "actions that need their decision first"]
    mine = {h["id"] for h in hyps}
    mark = {}
    for h in hyps:
        mark[h["id"]] = "yours"
        for e in tx.out(h["id"], "assumes"):
            mark[e["id"]] = f"premise of {h['id']}"
        for e in tx.inc(h["id"], "assumes"):
            mark[e["id"]] = f"assumes {h['id']}"
    chain = []
    for h in hyps:
        cur = h["id"]
        while cur:
            chain.append(cur)
            cur = next((e["id"] for e in tx.out(cur, "derived_from") if e.get("primary")), None)
    stage_rows, stage_ids = _stages(tx, [r for r in dict.fromkeys(route_of(tx, h["id"]) or h["id"] for h in hyps)])
    decs, listed = [], set()
    for hid in dict.fromkeys(chain + stage_ids):  # the stages' decisions are the route's too
        for e in tx.inc(hid, "decides"):
            if e["id"] not in listed:  # one decision, one line, however many hypotheses of the chain it decides
                listed.add(e["id"])
                decs.append(brief(tx.require(e["id"])))
    for h in hyps:
        if h.get("composite"):
            for e in tx.inc(h["id"], "derived_from"):
                if e.get("primary"):
                    for d in tx.inc(e["id"], "decides"):
                        decs.append("child " + brief(tx.require(d["id"])))
    work = []
    for e in tx.inc(t["id"], "part_of"):
        k = tx.require(e["id"])
        work.append(f"{k['id']} {k['kind']}/{k['state']}" + (f" ({k['holder']})" if k.get("holder") else "")
                    + f" {k['title']}")
        wait = dispatch_wait(tx, k)
        if wait:
            work.append(f"  dispatch wait: {wait.text}")
        exp = task_experiment(tx, k["id"]) if k["kind"] == "execute" else None
        if exp:
            work.append("  " + brief(exp))
    exps = [brief(tx.require(i)) for i in dict.fromkeys(e["id"] for hid in [*sorted(mine), *stage_ids]
                                                      for e in tx.inc(hid, "tests"))]
    reusable = [f"{o['path']} — {o['reusable']} ({k['id']})" for k in tx.all("Task") if k["state"] == "accepted"
                for o in k.get("outputs") or [] if isinstance(o, dict) and o.get("reusable")]
    return [("Hypothesis task card", cardl, False),
            *([("Stages of your route (yours to add, test and retire)", stage_rows, False)] if stage_rows else []),
            ("Hypothesis tree (one line each)", tree_lines(tx, mark, fold_stages=True), True),
            ("Decisions on this hypothesis and its ancestors", decs, True),
            ("Experiments and tasks under it", exps + work, True),
            ("Reusable outputs", reusable, True),
            ("Compute (your test jobs)", _compute(store), False), fetch]


# -- researcher -----------------------------------------------------------------------------------------------


def _researcher(store: Store, tx: Tx, actor: Actor) -> list[tuple[str, list[str], bool]]:
    t = task_of(tx, actor) or tx.require(actor.subject, "Task")  # a follow-up it holds once its own task ended
    cardl = _task_card(store, tx, t)
    exp = task_design(tx, t["id"]) if t["kind"] == "execute" else None
    if exp:
        cardl += [f"experiment {exp['id']}@{exp['revision']}{' (as sealed for this task)' if t.get('sealed_design') else ''}"
                  f": {exp['question']}",
                  f"design commit: {exp.get('design_commit') or 'not sealed'}",
                  f"manifest: {exp.get('manifest_path')}  · stop_when: {(exp.get('manifest') or {}).get('stop_when')}",
                  "arms: " + "; ".join(f"{a.get('name')} seeds {a.get('seeds')} split {a.get('split')} config "
                                        f"{a.get('config')}" for a in (exp.get("manifest") or {}).get("arms") or []),
                  f"protected (do not change): {', '.join(exp.get('protected') or []) or '-'}",
                  f"semantic tests: {exp.get('semantic_tests') or '-'}"]
        cardl += _doc_text(store, tx, exp.get("brief_ref"), 2500)
    cardl += _doc_text(store, tx, t.get("mandate_ref"), 2500)
    running = [f"{a['id']} {attempt_status(a)} (run {r['id']} "
               f"{r['category']} arm {r.get('arm')} seed {r.get('seed')})"
               if executing(a) else f"{a['id']} prepared: rl has seen no submission of it (run {r['id']} {r['category']} arm "
                                    f"{r.get('arm')} seed {r.get('seed')}): look at your execution tool first: if it was "
                                    f"submitted, rl run record what it shows; if not, submit it and record that, or rl run "
                                    f"handled {a['id']} --note \"never submitted\""
               for r in tx.all("Run", task_id=t["id"]) for a in tx.all("Attempt", run_id=r["id"])
               if a["execution_state"] != "ended"]
    ended = [f"{a['id']} ended {a['outcome']} result {a['result_status']}" for r in tx.all("Run", task_id=t["id"])
             for a in tx.all("Attempt", run_id=r["id"]) if a["execution_state"] == "ended"]
    rounds = []
    for r in task_rounds(tx, t["id"]):
        if r["status"] in ("passed", "closed"):
            continue
        if round_ended(tx, r):
            continue
        rounds.append(f"{r['id']} {r['status']} · review {len(r.get('passes') or [])} of {per_round(tx)}")
        rounds += [f"  F{f['n']} {f['category']}/{f['severity']}/{f['status']}: {f['text'][:200]}"
                   + ("" if f["severity"] in ("medium", "high") else " (a low note: you may skip it)")
                   for f in r.get("findings") or [] if f["status"] in ("open", "draft", "rejected", "disputed")]
    deps = [f"{d['id']} {tx.require(d['id'])['title']}: " + ", ".join(
        _output_where(store, d["id"], o["path"] if isinstance(o, dict) else o, tx.require(d["id"]).get("delivered_commit"))
        for o in tx.require(d["id"]).get("outputs") or [])
        for d in tx.out(t["id"], "depends_on")]
    compute = _compute(store)
    return [("Task card", cardl, False),
            ("Jobs still running (check them first)", running, False),
            ("Ended attempts", ended, True),
            ("Open review rounds and findings", rounds, False),
            ("Outputs you depend on", deps, True),
            ("Compute", compute, False),
            ("Fetch by id", ["rl show RV-x|EV-x|RES-x · rl run show ATT-x · rl paper search ..",
                             "Not in this pack: the hypothesis tree, other tasks, other roles' messages."], False)]


# -- reviewer -------------------------------------------------------------------------------------------------


def _reviewer(store: Store, tx: Tx, actor: Actor) -> list[tuple[str, list[str], bool]]:
    r = tx.require(actor.subject, "Ticket")
    lp = (r.get("passes") or [{}])[-1]
    cardl = [f"{r['id']} {r.get('review_kind')} review · {r['status']} · review {len(r.get('passes') or [])} of "
             f"{per_round(tx)}" + (" (the round ends with this answer)"
                                   if len(r.get("passes") or []) >= per_round(tx) else ""),
             f"target {r.get('target_id')} · task {r.get('task_id')} · requested by {lp.get('requested_by')}",
             f"answer with --at {target_text(lp)} (what this review is of; a newer target moves it, not you)",
             f"question: {lp.get('question') or '-'}"]
    cardl += [f"moved here from {target_text(m)} at {m.get('at')} by {m.get('by')}" for m in lp.get("retargeted") or []]
    material: list[str] = []
    kind = r.get("review_kind")
    if kind == "design":
        t = tx.require(r["task_id"], "Task")
        exp = lp.get("design_snapshot") or task_design(tx, t["id"])  # the design this pass was requested for
        commit = lp.get("commit")
        material += [f"commit under review: {commit}", f"worktree: {_worktree(store, t)} (read with git show "
                     f"{(commit or '')[:12]}:<path>)"]
        if exp:
            material += [f"experiment {exp['id']}@{exp['revision']}: {exp['question']}",
                         f"manifest: {exp.get('manifest_path')}", f"protected: {', '.join(exp.get('protected') or [])}",
                         f"semantic tests: {exp.get('semantic_tests')}"]
            material += _gate_lines(tx, exp["id"])
            material += _doc_text(store, tx, exp.get("brief_ref"), 2500)
        if len(r.get("passes") or []) > 1:
            prev = r["passes"][-2].get("commit")
            material += [f"recheck: diff with `git diff {(prev or '')[:12]} {(commit or '')[:12]}`"]
        tests = [x for x in t.get("tests") or [] if x["commit"] == commit]
        material += ["tests at this commit: " + (", ".join(x["outcome"] + _source_label(x) for x in tests)
                                                 or "none recorded")]
        # findings ended rounds of this task left open: this round's verdict may close them (llm-opt bugfix design 6)
        from .reviews import earlier_round, holds_finding, open_findings, round_ended, task_rounds
        left = [(o, f) for o in task_rounds(tx, t["id"]) if o.get("review_kind") == "design" and earlier_round(o, r)
                and round_ended(tx, o) for f in open_findings(o)
                if holds_finding(store.project, o, f, lp)]
        if left:
            material += ["open findings of earlier rounds of this task (close one you checked with --close "
                         "'[{\"ref\": \"RV-x#Fn\", \"status\": \"fixed\"}]'):"]
            material += [f"  {o['id']}#F{f['n']} {f['category']}/{f['severity']}: {f['text'][:200]}" for o, f in left]
    elif kind == "conclusion":
        d = tx.require(r["target_id"], "Decision")
        material += [brief(d), f"did: {d.get('did')}", f"means: {d.get('means')}",
                     f"supports: {d.get('supports')} · challenges: {d.get('challenges')}"]
        from .research import broken_basis
        broken = broken_basis(tx, d)
        if broken:
            material.append("the draft rests on what no longer holds (read now): " + "; ".join(broken))
        for e in tx.out(d["id"], "based_on"):
            material.append("cites " + brief(tx.require(e["id"])))
        for ev in (d.get("supports") or []) + (d.get("challenges") or []):
            material.append("evidence " + brief(tx.require(ev)))
        task = tx.get(d.get("task_id") or "")
        if task:
            material += hypothesis_lines(tx, task)
            for e in tx.inc(task["id"], "part_of"):
                exp = task_design(tx, e["id"])
                if exp:
                    material.append(f"sealed design {exp['id']}@{exp['revision']} at "
                                    f"{(exp.get('design_commit') or '-')[:12]}: {exp['question']}")
        # findings that ended rounds of this same draft left open: this round's verdict may take them back (F3)
        from .reviews import earlier_round, finding_target, open_findings, round_ended
        left = [(o, f) for o in tx.all("Ticket") if o["kind"] == "review" and o.get("review_kind") == "conclusion"
                and o["id"] != r["id"] and earlier_round(o, r) and round_ended(tx, o)
                for f in open_findings(o) if finding_target(o, f) == d["id"]]
        if left:
            material += ["open findings of earlier rounds of this draft (close one you checked with --close "
                         "'[{\"ref\": \"RV-x#Fn\", \"status\": \"fixed|withdrawn\"}]'):"]
            material += [f"  {o['id']}#F{f['n']} {f['category']}/{f['severity']}: {f['text'][:200]}" for o, f in left]
    elif kind == "tree":  # older records only
        material += tree_lines(tx)
    findings = [f"F{f['n']} {f['category']}/{f['severity']}/{f['status']}: {f['text'][:200]}"
                + (f" — {f['status']}: the author's reason: {(f.get('rejected') or {}).get('reason')}"
                   if f["status"] in ("rejected", "disputed") else "")
                for f in r.get("findings") or []]
    if any(f["status"] == "rejected" for f in r.get("findings") or []):
        findings.append("a rejected finding you close is withdrawn (you accept the reason); one you keep is disputed")
    from .messages import thread_lines
    return [("Review card", cardl, False), ("Material", material, True),
            ("Findings so far", findings, False), ("Discussion", thread_lines(tx, r["id"]), True),
            ("Fetch by id", ["rl show EV-x|RES-x|D-x · git show <commit>:<path>",
                             "Not in this pack: project status, the authors' other messages."], False)]


# -- advisor --------------------------------------------------------------------------------------------------


def _advisor(store: Store, tx: Tx, actor: Actor) -> list[tuple[str, list[str], bool]]:
    a = tx.require(actor.subject, "Ticket")
    cardl = [f"{a['id']} {a.get('advice_kind')} · {a['status']} · asked by {a.get('requested_by')}",
             f"question: {a.get('question')}"]
    material: list[str] = []
    if a.get("advice_kind") == "ruling":
        rv = tx.require(a["ruling_of"], "Ticket")
        material += [f"round {rv['id']} ({rv.get('review_kind')}), blocking findings:"]
        material += [f"F{f['n']} {f['category']}/{f['severity']}: {f['text']}" for f in blocking(rv)]
        from .messages import thread_lines
        material += ["discussion:"] + thread_lines(tx, rv["id"])
    else:
        task = tx.get(a["task_id"]) if a.get("task_id") else None
        if not a.get("task_id"):
            cardl.append("project-level consultation")
        if task:
            for e in tx.out(task["id"], "targets"):
                material.append(brief(tx.require(e["id"])))
            for d in tx.all("Decision", task_id=task["id"]):
                material.append(brief(d))
            material.append(usage_line(tx, task))
    return [("Advice card", cardl, False), ("Material", material, True),
            ("Fetch by id", ["rl show H-x|EV-x|D-x · rl paper search ..", "Not in this pack: task flow, code."],
             False)]


def item(store: Store, who: str, n: int) -> dict:
    """`rl inbox --item N`: one item with its subject expanded, its check lines and the next commands (8.11)."""

    def subject(tx):
        items = inbox.for_recipient(tx, store.project.config, who)
        if not 1 <= n <= len(items):
            raise RLError("NOT_FOUND", f"{who} has {len(items)} item(s)")
        it = items[n - 1]
        try:  # a subject that names no record (the tree, a session) is shown as it is
            rec = tx.get(it.subject.split("#")[0])
        except RLError:
            rec = None
        return it, rec

    def scan(tx):
        _, rec = subject(tx)
        if rec and rec["_label"] == "Task":
            design_count(store.project, rec)

    gitops.warm(store)  # settle the item order before asking git about its subject
    gitops.warm(store, scan=scan)
    with store.read() as tx:
        it, rec = subject(tx)
        lines = inbox.render([it], who).splitlines()[1:]
        lines += ["", "subject:"] + (refs.expand(tx, store.project, [it.subject.split("#")[0]]) if rec
                                     else [it.subject])
        if rec and rec["_label"] == "Task":
            if rec["kind"] in ("execute", "prep"):
                lines += ["", "check lines:"] + task_lines(tx, store.project, rec)
            elif rec["kind"] == "hypothesis":
                lines += ["", "check lines:"] + hypothesis_lines(tx, rec)
            if rec["kind"] == "tree" and it.to == "coordinator":
                lines += ["", "the tree:"] + tree_lines(tx)
        if rec and it.type == "tree-approval":
            approval = tx.require(rec["tree_handoff"]["approval"], "Ask")
            targets = [f"{e['id']}@{e['revision']}" for e in tx.out(rec["id"], "decides")
                       if e["label"] == "Hypothesis" and e.get("revision") is not None]
            lines += ["", f"User approval {approval['id']}", approval.get("answer") or "",
                      "Approved revisions: " + (", ".join(targets) or "none retained")]
        if rec and rec["_label"] == "Ask":
            lines += ["", f"stuck: {rec['stuck']}", f"options: {rec.get('options')}",
                      f"recommend: {rec.get('recommend')}", f"cost: {rec.get('cost') or '-'}"]
        if rec and rec["_label"] == "Ticket":
            lines += ["", "findings:"] + [f"F{f['n']} {f['category']}/{f['severity']}/{f['status']}: {f['text']}"
                                          for f in rec.get("findings") or []]
        lines += ["", f"next: {it.cmd}"]
    return {"item": it.__dict__, "summary": "\n".join(lines)}


def who_for(actor: Actor | None, explicit: str | None) -> Actor:
    if explicit:
        return parse(explicit)
    if actor is None:
        raise RLError("INVALID", "no session: run it in a session's pane, or name one with --for <session>")
    return actor
