"""Packs: the one screen a new conversation reads, put together from the records when it is read (design 11.5).

A pack is the head, the role card and the blocks of the role's sections, cut to a budget that counts all of it
(design 2026-12-07, 4.2): what the role must keep is never cut; what is useful goes next; what can be dropped goes
first. Within a level the oldest lines of the largest block go first, and a cut says how many lines, whose records
(their ids) and which command brings them back. Each section is built apart: one that fails becomes one line that
says so, and the rest of the pack is there. Nothing here is stored.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

from pathlib import Path

from . import documents, gitops, inbox, labels, refs
from .cards import LIMITS as CARD_LIMITS, bug_reports_line, card
from .flags import line as flagline, open_flags
from .project import constraint_tiers
from .research import (STAGE, brief, last_final, parent_of, route_of, stages_of, task_design, task_experiment,
                       tree_lines)
from .reviews import blocking, open_issues, open_notes, per_round, round_ended, target_text, task_rounds
from .roles import Actor, parse, task_of
from .runs import attempt_status, executing
from .schema import TASK_DONE
from .store import Store, Tx, _sort_key
from .tasks import dispatch_wait, phase_tasks, schedule_lines, waits_on, work_dir
from .usage_view import task_usage_short, usage_line
from .util import RLError, now_utc
from .verify import design_count, hypothesis_lines, task_lines

# the budget of the body (the sections); the whole pack may be as long as the role's card limit and this
BUDGETS = {"coordinator": 6000, "scientist": 12000, "researcher": 7000, "reviewer": 6000, "advisor": 6000,
           "tree": 12000}
CAPS = {role: CARD_LIMITS[role] + BUDGETS[role] for role in BUDGETS}  # the whole pack, head and card included

KEEP, USEFUL, DROP = 0, 1, 2  # what a cut takes: DROP first, then USEFUL, KEEP never
INBOX_FULL = 6  # items shown whole in the inbox section; the others one line each
ID = re.compile(r"\b[A-Z]{1,4}-\d{2,}(?:#F\d+)?")
NOTE_SHOWN = 160  # characters of an item's ask or note a pack shows (rl inbox --item N shows it whole)


@dataclass
class Block:
    """Lines of a section, with what a cut may do to them. fetch: the command that brings cut lines back. from_end:
    cut the last lines first (a text read from its beginning), not the oldest."""
    title: str
    lines: list[str]
    level: int = USEFUL
    fetch: str = "rl show ID"
    from_end: bool = False


def _lead_id(line: str) -> str | None:
    found = ID.search(line[:80])
    return found.group(0) if found else None


def _note(block: Block, gone: list[str]) -> str:
    ids = list(dict.fromkeys(i for i in map(_lead_id, gone) if i))
    named = ": " + " ".join(ids[:10]) + (" …" if len(ids) > 10 else "") if ids else ""
    return f"(cut {len(gone)} line{'s' if len(gone) != 1 else ''}{named}; {block.fetch})"


def _render(blocks: list[Block], gone: list[list[str]]) -> str:
    sections: list[tuple[str, list[str]]] = []
    for block, cut in zip(blocks, gone):
        lines = ([_note(block, cut)] if cut else []) + block.lines
        if sections and sections[-1][0] == block.title:  # blocks of one title are one section
            sections[-1][1].extend(lines)
        else:
            sections.append((block.title, list(lines)))
    return "\n\n".join(f"## {title}\n" + ("\n".join(lines) if lines else "(none)") for title, lines in sections)


def _fit(blocks: list[Block], budget: int) -> str:
    """The blocks as text within the budget where they can be cut: the blocks of a title are one section."""
    blocks = [Block(b.title, list(b.lines), b.level, b.fetch, b.from_end) for b in blocks]
    gone: list[list[str]] = [[] for _ in blocks]
    while len(_render(blocks, gone)) > budget:
        for level in (DROP, USEFUL):
            victims = [i for i, b in enumerate(blocks) if b.level == level and b.lines]
            if victims:
                break
        else:
            break  # what is left must be kept
        i = max(victims, key=lambda v: sum(len(x) for x in blocks[v].lines))
        gone[i].append(blocks[i].lines.pop(-1 if blocks[i].from_end else 0))
    return _render(blocks, gone)


def _safe(title: str, fetch: str, make, level: int = USEFUL) -> list[Block]:
    """One section, built apart: make() gives its lines (one block of this level) or its blocks. When it fails the pack
    says so in one line, with the command that reads the same, and goes on."""
    try:
        got = make()
    except Exception as exc:  # noqa: BLE001 -- a section that cannot be built must not take the others with it
        what = exc.message if isinstance(exc, RLError) else f"{type(exc).__name__}: {exc}"
        return [Block(title, [f"(this section could not be built: {' '.join(str(what).split())[:160]}; {fetch})"], KEEP,
                      fetch)]
    if got and isinstance(got[0], Block):
        return got
    return [Block(title, got, level, fetch)]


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


NONE_WAITS = ("nothing waits on you: you may end your turn (work handed to you is announced to you, and rl inbox "
              "lists it any time), or go on with independent work")
FIRST_TYPES = ("tree-approval",)  # what is shown before the rest of a long inbox: the handoff that cannot wait


def _item_lines(n: int, it: inbox.Item) -> list[str]:
    cut = lambda text, k: " ".join(str(text).split())[:k] + ("…" if len(" ".join(str(text).split())) > k else "")  # noqa: E731
    out = [f"{n} {it.type}  {it.subject}", f"  ask   {cut(it.ask, NOTE_SHOWN)}",
           f"  from  {it.frm or '-'} · {inbox.age(inbox.minutes_since(it.since))}"]
    if it.note:
        out.append(f"  note  {cut(it.note, NOTE_SHOWN)}")
    return out


def _inbox(tx: Tx, store: Store, who: str) -> list[Block]:
    """The inbox: the first INBOX_FULL items whole (a tree approval first, whatever its place), the others one line each
    and the last to be cut; the numbers are those of rl inbox --item N."""
    items = inbox.for_recipient(tx, store.project.config, who)
    if not items:
        return [Block("Your inbox", [NONE_WAITS], KEEP, "rl inbox")]
    order = sorted(range(len(items)), key=lambda i: (items[i].type not in FIRST_TYPES, i))
    lines = [f"{len(items)} item(s)"]
    for i in order[:INBOX_FULL]:
        lines += _item_lines(i + 1, items[i])
    blocks = [Block("Your inbox", lines, KEEP, "rl inbox")]
    rest = [f"{i + 1} {items[i].type}  {items[i].subject}: {' '.join(str(items[i].ask).split())[:70]}"
            for i in order[INBOX_FULL:]]
    if rest:
        blocks.append(Block("Your inbox", rest + ["(rl inbox lists them; rl inbox --item N shows one)"], USEFUL,
                            "rl inbox", from_end=True))
    return blocks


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
        blocks = body + _safe("Your inbox", "rl inbox", lambda: _inbox(tx, store, actor.name), KEEP)
    from .launch import rl_command
    cli = rl_command(store.project)
    head = (f"# Pack · {actor.name} · {now_utc()[:16]} UTC\nRead from the records only; nothing was queried."
            + (f"\nThe CLI is {cli}: write that path wherever this pack says `rl`." if cli != "rl" else "")
            + f"\n{bug_reports_line(store.project.root)}")
    top = head + "\n\n" + card(role) + "\n\n"
    # the whole pack is counted, head and card too; the savings of a short card are not given to the body
    text = top + _fit(blocks, min(BUDGETS[role], CAPS[role] - len(top)))
    return {"pack": text, "summary": text}


# -- coordinator ----------------------------------------------------------------------------------------------


CONSTRAINT_LINES = 25  # how much of docs/constraints.md the coordinator's pack shows


def _constraints_lines(path: Path) -> tuple[list[str], list[str]]:
    """(the first lines of the constraints, the pointer to the whole text when it is longer): a file that is not UTF-8
    shows replacement characters (what is recorded and sealed is the file's own bytes)."""
    if not path.is_file():
        return [], []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    more = [f"[cut here: {len(lines) - CONSTRAINT_LINES} more lines; the whole text is {path}]"] \
        if len(lines) > CONSTRAINT_LINES else []
    return lines[:CONSTRAINT_LINES], more


READY_SHOWN = 15  # routes that can start now shown whole; more are named in rl status


def _project_blocks(store: Store) -> list[Block]:
    plan = store.project.plan_path
    title = ""
    if plan.is_file():
        first = [x for x in plan.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()][:1]
        title = first[0].lstrip("# ").strip() if first else ""
    shown, more = _constraints_lines(store.project.root / "docs" / "constraints.md")
    t = "Project: goal and constraints"
    return [Block(t, [f"plan: {store.project.rel(plan)}" + (f" — {title}" if title else "")], KEEP),
            Block(t, shown, USEFUL, f"cat {store.project.rel(store.project.root / 'docs' / 'constraints.md')}",
                  from_end=True),
            Block(t, more, KEEP)]


def _schedule_blocks(store: Store, tx: Tx) -> list[Block]:
    from .tree import schedule_rows
    rows = schedule_rows(tx, store.project)  # one row per route: what holds it back (stages are their scientists')
    ready = [r.line() for r in rows if r.ready]
    shown = ready[:READY_SHOWN] + ([f"+{len(ready) - READY_SHOWN} more can start now: rl status names them"]
                                   if len(ready) > READY_SHOWN else [])
    waiting = [r.line() for r in rows if not r.ready]
    waiting += schedule_lines(tx, skip={r.task for r in rows if r.task})  # tasks of routes decided or not shown above
    return [Block("Schedule: routes that can start now (yours to schedule)", shown, KEEP),
            Block("Schedule: the other routes and the hypothesis tasks", waiting, USEFUL, "rl tree · rl show T-x")]


def _tree_work(store: Store, tx: Tx) -> list[str]:
    from .tree import current_request, draft_digest, recorded_draft, repository_due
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
    return other


def _phase_lines(tx: Tx) -> list[str]:
    out = []
    for ph in tx.all("Phase"):
        ts = phase_tasks(tx, ph["id"])
        done = len([t for t in ts if t["state"] in TASK_DONE])
        out.append(f"{ph['id']} {ph['title']} · {done}/{len(ts)} done"
                   + (f" · budget (shown only) {ph['budget']}" if ph.get("budget") else ""))
    return out


def _received(tx: Tx) -> list[str]:
    recent = sorted([t for t in tx.all("Task", kind="hypothesis") if t["state"] == "accepted"],
                    key=lambda t: t.get("updated_at") or "")[-2:]
    return [x for t in recent for x in [f"{t['id']}: {t.get('conclusion') or ''}"] + hypothesis_lines(tx, t)]


def _coordinator(store: Store, tx: Tx) -> list[Block]:
    """Must keep: where the goal and the constraints are, the schedule's routes that can start now, what waits on the
    coordinator (the inbox, a tree approval first). Useful: the constraints' first lines, the other routes and tasks,
    the tree's own work. Can go: the phases and the last received tasks (design 2026-12-07, 4.2)."""
    return [*_safe("Project: goal and constraints", "cat docs/constraints.md", lambda: _project_blocks(store)),
            *_safe("Phases", "rl show PH-x", lambda: _phase_lines(tx), DROP),
            *_safe("Schedule: routes that can start now (yours to schedule)", "rl status",
                   lambda: _schedule_blocks(store, tx)),
            *_safe("Tree, phase and public tasks", "rl tree · rl show T-x", lambda: _tree_work(store, tx)),
            *_safe("Last received hypothesis tasks", "rl show T-x", lambda: _received(tx), DROP),
            Block("Fetch by id", ["rl show T-x|H-x|D-x|RQ-x · rl tree · rl inbox --item N · rl status",
                                  "Not in this pack: the plan's full text (read it once at the start), code, logs, "
                                  "diffs. To explain details to the user, have a read-only subagent read them."], KEEP)]


# -- tree builder ---------------------------------------------------------------------------------------------


def _tree(store: Store, tx: Tx) -> list[Block]:
    """The tree builder (design 2026-11-29): its request and where the drafts are must stay; the tree as recorded is
    useful."""
    from .tree import CONSTRAINTS_FILE, DRAFT_DIR, DRAFT_FILE, constraints_draft, draft_digest, recorded_draft, request_lines

    def drafts() -> list[str]:
        digest = draft_digest(store.project)
        owner = recorded_draft(tx, digest)
        draft = (f"retained draft completed by {owner}" if owner else
                 "written, awaiting approval (rl view draws it)" if digest else "not written yet")
        return [f"{DRAFT_DIR}/{DRAFT_FILE}: {draft}",
                f"{DRAFT_DIR}/{CONSTRAINTS_FILE}: " + ("written" if constraints_draft(store.project).is_file()
                                                      else "not written yet"),
                f"docs/constraints.md: {'exists' if store.project.constraints_path.is_file() else 'not yet'}"]
    return [*_safe("The tree request: what to draft from", "rl tree prompt", lambda: request_lines(tx, limit=1200),
                   KEEP),
            *_safe("The drafts", "rl tree check", drafts, KEEP),
            *_safe("Hypothesis tree as recorded", "rl tree", lambda: tree_lines(tx) or ["(no hypotheses yet)"]),
            Block("Fetch", ["rl tree prompt: your instructions, the documents and the user's words in full · rl tree "
                            "check · rl view · rl show H-x|D-x"], KEEP)]


# -- scientist ------------------------------------------------------------------------------------------------


def _task_card(store: Store, tx: Tx, t: dict) -> list[str]:
    lines = [f"{t['id']} {t['kind']} · {t['state']}" + (f" · held by {t['holder']}" if t.get("holder") else "")
             + f" · {t['title']}"]
    for key in ("reason", "priority", "envelope", "requirement", "done_check", "estimate",
                "block_reason", "block_note", "answer_note", "return_note", "dispatch_note", "merge_state",
                "merge_note", "worktree", "branch"):
        if t.get(key) not in (None, ""):
            value = _worktree(store, t) if key == "worktree" else str(t[key])
            lines.append(f"{key}: {value if len(value) <= 400 else value[:400] + f'… (rl show {t['id']})'}")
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


STAGES_KEPT = 16  # stages of a route that are never cut; more are cut from the end
DECISIONS_KEPT = 8  # the latest decisions of a route that are never cut
TASKS_DONE_KEPT = 6  # the latest ended tasks that are never cut (the unfinished ones always are kept)


def _stages(tx: Tx, routes: list[str]) -> tuple[list[str], list[str]]:
    """The stages of these routes in tree order, one line each (label, id, state, title, cost, the experiments that test it,
    its gate), and every stage's id (design 2026-12-07, 2.5)."""
    rows, ids = [], []
    for r in routes:
        for depth, k in stages_of(tx, r):
            ids.append(k["id"])
            status = k["evidence_status"] if k["evidence_status"] != "untested" else k["disposition"]
            tests = [labels.name(tx.require(e["id"])) for e in tx.inc(k["id"], "tests")]
            rows.append(f"{'  ' * (depth - 1)}{k['label']} {k['id']} [{status}] {k['title'][:100]} · cost "
                        f"{k.get('cost') or '-'}" + (f" · tested by {', '.join(tests)}" if tests else "")
                        + f" — gate: {k['statement'][:120]}")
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
            last = last_final(tx, found["id"], ("verdict",))  # its state and its decision: the one finalized last
            out.append(f"the nearest stage before it with a verdict: {labels.name(found)} ({found['id']}) "
                       f"{(last or {}).get('evidence_status_set') or found['evidence_status']}"
                       + (f", {last['id']}" if last else ""))
        else:
            out.append("no stage before it has a verdict")
    return out


def _scientist(store: Store, tx: Tx, actor: Actor) -> list[Block]:
    """Must keep: the route's task card, the stages under the route, its tasks and their state, the decisions on the route
    and its stages (the latest ones whole, older ones can be cut). Useful: the tree, the experiments, the compute."""
    t = task_of(tx, actor)
    if t is None:
        raise RLError("NOT_FOUND", f"{actor.name} works on no task: no hypothesis task tests {actor.subject} (the "
                                   "coordinator makes and releases one: rl task create --kind hypothesis ..)")
    fetch = Block("Fetch by id", ["rl show EV-x|RV-x|AD-x|D-x · rl task check T-x · rl paper search ..",
                                  f"Your documents go in {work_dir(t['id'])}/ in your worktree; commit them."], KEEP)
    if t["kind"] == "tree":  # older records: the tree builder drafts the tree now (7.2, design 2026-11-29)
        return [Block("Tree task card (an older task)", _task_card(store, tx, t) + [
                    "Tree tasks are no longer worked on: the coordinator cancels this one and opens the tree "
                    "builder (rl tree open). Deliver what you have; otherwise you may end your turn."], KEEP),
                *_safe("Current tree", "rl tree", lambda: tree_lines(tx) or ["(no hypotheses yet)"]), fetch]
    if t["kind"] == "phase":
        def rows() -> list[str]:
            ph = next((tx.require(e["id"]) for e in tx.out(t["id"], "targets") if e["label"] == "Phase"), None)
            out = []
            for ht in phase_tasks(tx, ph["id"]) if ph else []:
                out.append(f"{ht['id']} {ht['kind']}/{ht['state']} {task_usage_short(tx, ht)} {ht.get('conclusion') or ''}")
                for d in tx.all("Decision", task_id=ht["id"]):
                    if d["kind"] in ("verdict", "stop"):
                        out.append("  " + brief(d))
            return out
        ph = next((tx.require(e["id"]) for e in tx.out(t["id"], "targets") if e["label"] == "Phase"), None)
        return [Block("Phase task card", _task_card(store, tx, t) + ([f"phase {ph['id']}: {ph['title']}"] if ph else []),
                      KEEP),
                *_safe("The phase's tasks, conclusions and decisions", "rl show PH-x", rows),
                *_safe("Hypothesis tree", "rl tree", lambda: tree_lines(tx)), fetch]
    if t["kind"] == "prep":
        def atts() -> list[str]:
            return [f"{a['id']} {a['execution_state']}/{a['outcome']}" for r in tx.all("Run", task_id=t["id"])
                    for a in tx.all("Attempt", run_id=r["id"])]

        def rounds() -> list[str]:
            return [f"{r['id']} {r['status']} · {len(open_issues(r))} open"
                    + (f" · {len(open_notes(r))} low note(s)" if open_notes(r) else "") for r in task_rounds(tx, t["id"])]
        return [Block("Preparation task card (handed to you)", _task_card(store, tx, t), KEEP),
                *_safe("Attempts", "rl run show ATT-x", atts), *_safe("Review rounds", "rl show RV-x", rounds), fetch]
    # hypothesis task
    hyps = [tx.require(e["id"]) for e in tx.out(t["id"], "targets") if e["label"] == "Hypothesis"]

    def card_lines() -> list[str]:
        out = _task_card(store, tx, t)
        for h in hyps:
            tier = h.get("tier") or "undecided"
            ceiling = constraint_tiers(store.project).get(tier)
            statement = h["statement"] if len(h["statement"]) <= 700 else h["statement"][:700] + f"… (rl show {h['id']})"
            out += [f"{h['id']} {h.get('label')}: {statement}", f"  scope: {str(h.get('scope') or '-')[:200]} · purpose: "
                    f"{str(h.get('purpose') or '-')[:200]}" + (" · composite" if h.get("composite") else ""),
                    f"  tier: {tier}" + (f" ({ceiling}, docs/constraints.md)" if ceiling else "")
                    + f" · cost estimate: {h.get('cost') or '-'}"]
            out += source_lines(store, h)
            out += [f"  flag: {flagline(f)}" for f in open_flags(tx, store.project, h)]
        cons = store.project.constraints_path  # in the project's main checkout, where rl tree record writes it
        out += [f"constraints: {cons}" + ("" if cons.is_file() else " (not found)")
                + " — what only the user may change: claims in scope, data and compute use, the resource ceiling, "
                "actions that need their decision first"]
        return out
    routes = [r for r in dict.fromkeys(route_of(tx, h["id"]) or h["id"] for h in hyps)]
    stage_rows, stage_ids = _stages(tx, routes)
    blocks = _safe("Hypothesis task card", f"rl show {t['id']}", card_lines, KEEP)
    if stage_rows:
        title = "Stages of your route (yours to add, test and retire)"
        blocks += [Block(title, stage_rows[:STAGES_KEPT], KEEP),
                   Block(title, stage_rows[STAGES_KEPT:], USEFUL, "rl hypothesis list", from_end=True)]

    def shape() -> list[str]:
        mark = {}
        for h in hyps:
            mark[h["id"]] = "yours"
            for e in tx.out(h["id"], "assumes"):
                mark[e["id"]] = f"premise of {h['id']}"
            for e in tx.inc(h["id"], "assumes"):
                mark[e["id"]] = f"assumes {h['id']}"
        return tree_lines(tx, mark, fold_stages=True)
    blocks += _safe("Hypothesis tree (one line each)", "rl tree", shape)

    def decisions() -> list[Block]:
        chain = []
        for h in hyps:
            cur = h["id"]
            while cur:
                chain.append(cur)
                cur = next((e["id"] for e in tx.out(cur, "derived_from") if e.get("primary")), None)
        found, listed = [], set()
        for hid in dict.fromkeys(chain + stage_ids):  # the stages' decisions are the route's too
            for e in tx.inc(hid, "decides"):
                if e["id"] not in listed:  # one decision, one line, however many hypotheses of the chain it decides
                    listed.add(e["id"])
                    found.append(tx.require(e["id"]))
        found.sort(key=lambda d: _sort_key(d["id"]))
        lines = [brief(d)[:230] for d in found]
        for h in hyps:
            if h.get("composite"):
                for e in tx.inc(h["id"], "derived_from"):
                    if e.get("primary"):
                        for d in tx.inc(e["id"], "decides"):
                            lines.append("child " + brief(tx.require(d["id"]))[:230])
        title = "Decisions on this hypothesis and its ancestors"
        return [Block(title, lines[:-DECISIONS_KEPT], USEFUL, "rl history · rl show D-x"),
                Block(title, lines[-DECISIONS_KEPT:], KEEP)]
    blocks += _safe("Decisions on this hypothesis and its ancestors", "rl history · rl show D-x", decisions)

    def tasks_under() -> list[Block]:
        groups = []
        for e in tx.inc(t["id"], "part_of"):
            k = tx.require(e["id"])
            lines = [f"{k['id']} {k['kind']}/{k['state']}" + (f" ({k['holder']})" if k.get("holder") else "")
                     + f" {k['title'][:100]}"]
            wait = dispatch_wait(tx, k)
            if wait:
                lines.append(f"  dispatch wait: {wait.text}")
            exp = task_experiment(tx, k["id"]) if k["kind"] == "execute" else None
            if exp:
                lines.append("  " + brief(exp)[:160])
            groups.append((k["state"] in TASK_DONE, lines))
        old = [g for g in groups if g[0]][:-TASKS_DONE_KEPT] if TASKS_DONE_KEPT else [g for g in groups if g[0]]
        kept = [g for g in groups if g not in old]  # the unfinished ones and the latest that ended
        title = "Experiments and tasks under it"
        return [Block(title, [x for g in old for x in g[1]], USEFUL, "rl task list --all"),
                Block(title, [x for g in kept for x in g[1]], KEEP)]
    blocks += _safe("Experiments and tasks under it", "rl task list --all", tasks_under)

    def experiments() -> list[str]:
        ids = [h["id"] for h in hyps]
        return [brief(tx.require(i))[:200] for i in dict.fromkeys(e["id"] for hid in [*sorted(ids), *stage_ids]
                                                                    for e in tx.inc(hid, "tests"))]
    blocks += _safe("Experiments and tasks under it", "rl show E-x", experiments)  # the same section, a block of its own

    def reusable() -> list[str]:
        return [f"{o['path']} — {o['reusable']} ({k['id']})" for k in tx.all("Task") if k["state"] == "accepted"
                for o in k.get("outputs") or [] if isinstance(o, dict) and o.get("reusable")]
    blocks += _safe("Reusable outputs", "rl show T-x", reusable, DROP)
    blocks += _safe("Compute (your test jobs)", "rl compute", lambda: _compute(store))
    return blocks + [fetch]


# -- researcher -----------------------------------------------------------------------------------------------


INFLIGHT_KEPT = 4  # attempts not ended that are never cut
FINDINGS_KEPT = 5  # open medium and high findings of a task's rounds that are never cut


def _researcher(store: Store, tx: Tx, actor: Actor) -> list[Block]:
    """Must keep: the task card with its sealed design, the attempts in flight, the open medium and high findings.
    Useful: the design brief and mandate text, the low notes, what it depends on, the compute. Can go: ended attempts."""
    t = task_of(tx, actor) or tx.require(actor.subject, "Task")  # a follow-up it holds once its own task ended
    exp = task_design(tx, t["id"]) if t["kind"] == "execute" else None

    def card_lines() -> list[str]:
        out = _task_card(store, tx, t)
        if exp:
            arms = "; ".join(f"{a.get('name')} seeds {a.get('seeds')} split {a.get('split')} config {a.get('config')}"
                             for a in (exp.get("manifest") or {}).get("arms") or [])
            out += [f"experiment {exp['id']}@{exp['revision']}{' (as sealed for this task)' if t.get('sealed_design') else ''}"
                    f": {str(exp['question'])[:300]}",
                    f"design commit: {exp.get('design_commit') or 'not sealed'}",
                    f"manifest: {exp.get('manifest_path')}  · stop_when: {str((exp.get('manifest') or {}).get('stop_when'))[:200]}",
                    "arms: " + (arms if len(arms) <= 500 else arms[:500] + f"… (rl show {exp['id']})"),
                    f"protected (do not change): {', '.join(exp.get('protected') or [])[:300] or '-'}",
                    f"semantic tests: {str(exp.get('semantic_tests') or '-')[:300]}"]
        return out

    def texts() -> list[str]:
        return (_doc_text(store, tx, exp.get("brief_ref"), 1500) if exp else []) + _doc_text(
            store, tx, t.get("mandate_ref"), 1500)

    def running() -> list[Block]:
        out = [f"{a['id']} {attempt_status(a)} (run {r['id']} "
               f"{r['category']} arm {r.get('arm')} seed {r.get('seed')})"
               if executing(a) else f"{a['id']} prepared: rl has seen no submission of it (run {r['id']} {r['category']} arm "
                                    f"{r.get('arm')} seed {r.get('seed')}): look at your execution tool first: if it was "
                                    f"submitted, rl run record what it shows; if not, submit it and record that, or rl run "
                                    f"handled {a['id']} --note \"never submitted\""
               for r in tx.all("Run", task_id=t["id"]) for a in tx.all("Attempt", run_id=r["id"])
               if a["execution_state"] != "ended"]
        title = "Jobs still running (check them first)"
        return [Block(title, out[:INFLIGHT_KEPT], KEEP), Block(title, out[INFLIGHT_KEPT:], USEFUL, "rl run show ATT-x")]

    def ended() -> list[str]:
        return [f"{a['id']} ended {a['outcome']} result {a['result_status']}" for r in tx.all("Run", task_id=t["id"])
                for a in tx.all("Attempt", run_id=r["id"]) if a["execution_state"] == "ended"]

    def rounds() -> list[Block]:
        heads, kept, notes = [], [], []
        for r in task_rounds(tx, t["id"]):
            if r["status"] in ("passed", "closed") or round_ended(tx, r):
                continue
            heads.append(f"{r['id']} {r['status']} · review {len(r.get('passes') or [])} of {per_round(tx)}")
            for f in r.get("findings") or []:
                if f["status"] not in ("open", "draft", "rejected", "disputed"):
                    continue
                line = f"  {r['id']}#F{f['n']} {f['category']}/{f['severity']}/{f['status']}: {f['text'][:200]}"
                if f["severity"] in ("medium", "high"):
                    kept.append(line)
                else:
                    notes.append(line + " (a low note: you may skip it)")
        title = "Open review rounds and findings"
        return [Block(title, heads + kept[:FINDINGS_KEPT], KEEP),
                Block(title, kept[FINDINGS_KEPT:] + notes, USEFUL, "rl show RV-x")]

    def deps() -> list[str]:
        return [f"{d['id']} {tx.require(d['id'])['title']}: " + ", ".join(
            _output_where(store, d["id"], o["path"] if isinstance(o, dict) else o, tx.require(d["id"]).get("delivered_commit"))
            for o in tx.require(d["id"]).get("outputs") or [])
            for d in tx.out(t["id"], "depends_on")]

    return [*_safe("Task card", f"rl show {t['id']}", card_lines, KEEP),
            *_safe("Task card", "rl show DOC-x", texts),
            *_safe("Jobs still running (check them first)", "rl run show ATT-x", running),
            *_safe("Ended attempts", "rl run show ATT-x", ended, DROP),
            *_safe("Open review rounds and findings", "rl show RV-x", rounds),
            *_safe("Outputs you depend on", "rl show T-x", deps),
            *_safe("Compute", "rl compute", lambda: _compute(store)),
            Block("Fetch by id", ["rl show RV-x|EV-x|RES-x · rl run show ATT-x · rl paper search ..",
                                  "Not in this pack: the hypothesis tree, other tasks, other roles' messages."], KEEP)]


# -- reviewer -------------------------------------------------------------------------------------------------


EARLIER_KEPT = 3  # open findings of earlier rounds that are never cut
THIS_KEPT = 4  # open medium and high findings of this round that are never cut


def _reviewer(store: Store, tx: Tx, actor: Actor) -> list[Block]:
    """Must keep: what is reviewed and the --at to answer with, the test records at the commit actually under review, the
    stage and its gate, what the draft rests on that no longer holds, the open medium and high findings (this round's and
    earlier rounds'), the sealed design's id, revision and commit. Useful: the design brief, older test records, the other
    findings and the discussion."""
    from .tasks import test_record_lines
    r = tx.require(actor.subject, "Ticket")
    lp = (r.get("passes") or [{}])[-1]
    kind = r.get("review_kind")
    mat = "Material"

    def card_lines() -> list[str]:
        out = [f"{r['id']} {r.get('review_kind')} review · {r['status']} · review {len(r.get('passes') or [])} of "
               f"{per_round(tx)}" + (" (the round ends with this answer)"
                                     if len(r.get("passes") or []) >= per_round(tx) else ""),
               f"target {r.get('target_id')} · task {r.get('task_id')} · requested by {lp.get('requested_by')}",
               f"answer with --at {target_text(lp)} (what this review is of; a newer target moves it, not you)",
               f"question: {str(lp.get('question') or '-')[:300]}"]
        return out + [f"moved here from {target_text(m)} at {m.get('at')} by {m.get('by')}"
                      for m in lp.get("retargeted") or []]

    def design() -> list[Block]:
        from .reviews import earlier_round, holds_finding, open_findings
        t = tx.require(r["task_id"], "Task")
        exp = lp.get("design_snapshot") or task_design(tx, t["id"])  # the design this pass was requested for
        commit = lp.get("commit")
        keep = [f"commit under review: {commit}", f"worktree: {_worktree(store, t)} (read with git show "
                f"{(commit or '')[:12]}:<path>)"]
        brief_text: list[str] = []
        if exp:
            keep += [f"experiment {exp['id']}@{exp['revision']}: {str(exp['question'])[:200]}",
                     f"manifest: {exp.get('manifest_path')}",
                     f"protected: {', '.join(exp.get('protected') or [])[:200]}",
                     f"semantic tests: {str(exp.get('semantic_tests'))[:200]}"]
            keep += _gate_lines(tx, exp["id"])
            brief_text = _doc_text(store, tx, exp.get("brief_ref"), 1500)
        if len(r.get("passes") or []) > 1:
            prev = r["passes"][-2].get("commit")
            keep += [f"recheck: diff with `git diff {(prev or '')[:12]} {(commit or '')[:12]}`"]
        whole, older = test_record_lines(store.project, t, commit, lp.get("design"))
        keep += [f"tests recorded at {(commit or '')[:12]} (the commit under review):" if whole or older else
                 f"tests recorded at {(commit or '')[:12]}: none (the author can run rl task test {t['id']}; ask "
                 "with rl discuss)"] + whole
        # findings ended rounds of this task left open: this round's verdict may close them (llm-opt bugfix design 6)
        left = [(o, f) for o in task_rounds(tx, t["id"]) if o.get("review_kind") == "design" and earlier_round(o, r)
                and round_ended(tx, o) for f in open_findings(o)
                if holds_finding(store.project, o, f, lp)]
        found = [f"  {o['id']}#F{f['n']} {f['category']}/{f['severity']}: {f['text'][:200]}" for o, f in left]
        head = ["open findings of earlier rounds of this task (close one you checked with --close "
                "'[{\"ref\": \"RV-x#Fn\", \"status\": \"fixed\"}]'):"] if found else []
        return [Block(mat, keep + head + found[:EARLIER_KEPT], KEEP),
                Block(mat, found[EARLIER_KEPT:], USEFUL, "rl show RV-x"),
                Block(mat, older, USEFUL, f"rl show {t['id']}", from_end=False),
                Block(mat, brief_text, USEFUL, "rl show DOC-x")]

    def conclusion() -> list[Block]:
        from .research import broken_basis
        from .reviews import earlier_round, finding_target, open_findings
        d = tx.require(r["target_id"], "Decision")
        # what the draft decides comes first (a task holds drafts on its route and on its stages: the task's own
        # hypotheses are context, below)
        decided = [(tx.require(e["id"], "Hypothesis"), e.get("revision")) for e in tx.out(d["id"], "decides")
                   if e["label"] == "Hypothesis"]
        keep = [brief(d)[:300]] + [f"decides {h['id']}@{rev if rev is not None else h['revision']}: {brief(h)[:200]}"
                                   + (f" · stage of route {route_of(tx, h['id'])}" if h.get("kind") == STAGE else "")
                                   for h, rev in decided]
        keep += [f"did: {str(d.get('did'))[:300]}", f"means: {str(d.get('means'))[:300]}"]
        useful = [f"supports: {d.get('supports')} · challenges: {d.get('challenges')}"]
        broken = broken_basis(tx, d)
        if broken:
            keep.append("the draft rests on what no longer holds (read now): " + "; ".join(broken)[:600])
        useful += ["cites " + brief(tx.require(e["id"]))[:200] for e in tx.out(d["id"], "based_on")]
        useful += ["evidence " + brief(tx.require(ev))[:200] for ev in (d.get("supports") or []) + (d.get("challenges") or [])]
        task = tx.get(d.get("task_id") or "")
        if task:
            useful += ["context, the task's own hypotheses and their decisions (not necessarily this draft):"]
            useful += hypothesis_lines(tx, task)
            for e in tx.inc(task["id"], "part_of"):
                exp = task_design(tx, e["id"])
                if exp:
                    keep.append(f"sealed design {exp['id']}@{exp['revision']} at "
                                f"{(exp.get('design_commit') or '-')[:12]}: {str(exp['question'])[:160]}")
        # findings that ended rounds of this same draft left open: this round's verdict may take them back (F3)
        left = [(o, f) for o in tx.all("Ticket") if o["kind"] == "review" and o.get("review_kind") == "conclusion"
                and o["id"] != r["id"] and earlier_round(o, r) and round_ended(tx, o)
                for f in open_findings(o) if finding_target(o, f) == d["id"]]
        found = [f"  {o['id']}#F{f['n']} {f['category']}/{f['severity']}: {f['text'][:200]}" for o, f in left]
        head = ["open findings of earlier rounds of this draft (close one you checked with --close "
                "'[{\"ref\": \"RV-x#Fn\", \"status\": \"fixed|withdrawn\"}]'):"] if found else []
        return [Block(mat, keep + head + found[:EARLIER_KEPT], KEEP),
                Block(mat, found[EARLIER_KEPT:], USEFUL, "rl show RV-x"),
                Block(mat, useful, USEFUL, "rl show D-x")]

    def findings() -> list[Block]:
        every = r.get("findings") or []
        mark = lambda f: (f"F{f['n']} {f['category']}/{f['severity']}/{f['status']}: {f['text'][:200]}"  # noqa: E731
                          + (f" — {f['status']}: the author's reason: {str((f.get('rejected') or {}).get('reason'))[:200]}"
                             if f["status"] in ("rejected", "disputed") else ""))
        matters = open_issues(r)  # medium or high, still asking for something
        rest = [f for f in every if f not in matters]
        out = [Block("Findings so far", [mark(f) for f in matters[:THIS_KEPT]], KEEP),
               Block("Findings so far", [mark(f) for f in matters[THIS_KEPT:]] + [mark(f) for f in rest], USEFUL,
                     f"rl show {r['id']}")]
        if any(f["status"] == "rejected" for f in every):
            out.append(Block("Findings so far", ["a rejected finding you close is withdrawn (you accept the reason); one "
                                                 "you keep is disputed"], KEEP))
        return out

    def discussion() -> list[str]:
        from .messages import thread_lines
        return thread_lines(tx, r["id"])

    blocks = [*_safe("Review card", f"rl show {r['id']}", card_lines, KEEP)]
    if kind == "design":
        blocks += _safe(mat, f"rl show {r.get('task_id')}", design)
    elif kind == "conclusion":
        blocks += _safe(mat, f"rl show {r.get('target_id')}", conclusion)
    elif kind == "tree":  # older records only
        blocks += _safe(mat, "rl tree", lambda: tree_lines(tx))
    blocks += _safe("Findings so far", f"rl show {r['id']}", findings)
    blocks += _safe("Discussion", f"rl show {r['id']}", discussion)
    return blocks + [Block("Fetch by id", ["rl show EV-x|RES-x|D-x · git show <commit>:<path>",
                                           "Not in this pack: project status, the authors' other messages."], KEEP)]


# -- advisor --------------------------------------------------------------------------------------------------


def _advisor(store: Store, tx: Tx, actor: Actor) -> list[Block]:
    """The consultation (the question) must stay; the material is useful."""
    a = tx.require(actor.subject, "Ticket")

    def card_lines() -> list[str]:
        out = [f"{a['id']} {a.get('advice_kind')} · {a['status']} · asked by {a.get('requested_by')}",
               f"question: {str(a.get('question'))[:1500]}"]
        return out + (["project-level consultation"] if a.get("advice_kind") != "ruling" and not a.get("task_id") else [])

    def material() -> list[str]:
        out: list[str] = []
        if a.get("advice_kind") == "ruling":
            rv = tx.require(a["ruling_of"], "Ticket")
            out += [f"round {rv['id']} ({rv.get('review_kind')}), blocking findings:"]
            out += [f"F{f['n']} {f['category']}/{f['severity']}: {f['text'][:400]}" for f in blocking(rv)]
            from .messages import thread_lines
            out += ["discussion:"] + thread_lines(tx, rv["id"])
        else:
            task = tx.get(a["task_id"]) if a.get("task_id") else None
            if task:
                for e in tx.out(task["id"], "targets"):
                    out.append(brief(tx.require(e["id"])))
                for d in tx.all("Decision", task_id=task["id"]):
                    out.append(brief(d))
                out.append(usage_line(tx, task))
        return out
    return [*_safe("Advice card", f"rl show {a['id']}", card_lines, KEEP),
            *_safe("Material", "rl show H-x|D-x", material),
            Block("Fetch by id", ["rl show H-x|EV-x|D-x · rl paper search ..", "Not in this pack: task flow, code."],
                  KEEP)]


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
