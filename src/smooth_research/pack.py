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
import time
from dataclasses import dataclass

from pathlib import Path

from . import documents, gitops, inbox, labels, progress, refs
from .cards import LIMITS as CARD_LIMITS, bug_reports_line, card
from .flags import line as flagline, open_flags
from .project import constraint_tiers, usable_entries
from .research import (IDLE_NEXT, STAGE, brief, last_final, parent_of, range_of, route_idle, route_of, stages_of,
                       task_design, task_experiment, tree_lines)
from .reviews import blocking, open_issues, open_notes, per_round, round_ended, target_text, task_rounds
from .roles import Actor, parse, task_of
from .runs import attempt_status, executing
from .schema import TASK_DONE
from .store import Store, Tx, _sort_key
from .tasks import (command_text, dispatch_wait, merge_target, phase_tasks, schedule_lines, target_label, waits_on,
                    work_dir)
from .usage_view import task_usage_short, usage_line
from .util import RLError, now_utc
from .verify import design_count, hypothesis_lines, task_lines

# the budget of the body (the sections); the whole pack may be as long as the role's card limit and this
BUDGETS = {"coordinator": 6000, "scientist": 12000, "researcher": 7000, "reviewer": 6000, "advisor": 12000,
           "tree": 12000}  # (the advisor's: a consultation on routes lists their evidence, design 2026-12-07, 3.2)
CAPS = {role: CARD_LIMITS[role] + BUDGETS[role] for role in BUDGETS}  # the whole pack, head and card included

KEEP, USEFUL, DROP = 0, 1, 2  # what a cut takes: DROP first, then USEFUL, KEEP never
INBOX_FULL = 6  # items shown whole in the inbox section; the others one line each
ID = re.compile(r"\b[A-Z]{1,4}-\d{2,}(?:-\d+)?(?:#F\d+)?(?:@\d+)?")  # H-0003, ATT-0005-1, RV-0001#F3, DOC-0004@1: a whole id
NOTE_SHOWN = 160  # characters of an item's ask or note a pack shows (rl inbox --item N shows it whole)


@dataclass
class Block:
    """Lines of a section, with what a cut may do to them. fetch: the command that brings cut lines back. from_end:
    cut the last lines first (a text read from its beginning), not the oldest.

    fold: the lines of a KEEP block that give way last, when what must be kept is over the budget by itself: first each
    line is shortened (short: its shorter form, None for a line that goes and counts as cut, "" for a line whose text a
    neighbour's short form already holds, so it goes without being counted; without short forms, each line cut to
    SHORT_LINE characters, so its leading record id stays), then lines are folded into a count with their ids and the
    fetch command. A fold block lists its most important entries first and sets from_end: the fold takes the last first.
    A KEEP block that is not fold (a card, an --at, a design commit) is never touched."""
    title: str
    lines: list[str]
    level: int = USEFUL
    fetch: str = "rl show ID"
    from_end: bool = False
    fold: bool = False
    short: list[str | None] | None = None


SHORT_LINE = 96  # characters a line of a fold block is cut to when what must be kept is over the budget


def _clip(text: str, n: int, where: str = "") -> str:
    """text cut to n characters, with a mark that says so (and where the whole is): never a silent cut."""
    text = " ".join(str(text).split())
    if len(text) <= n:
        return text
    return text[:n].rstrip() + f"… (+{len(text) - n} characters{'; ' + where if where else ''})"


def _record_shorts(lines: list[str]) -> list[str]:
    """Short forms of a reviewer's test record lines, a line a record: a record's head line (result, command, who) takes the
    end of its output (the indented lines under it, the log's end of a test job) into one line, and those lines go with it
    (""): a record's result and the end of its output stay or fold away together, never apart."""
    out, k = [], 0
    while k < len(lines):
        j = k + 1
        while j < len(lines) and lines[j].startswith("  "):
            j += 1
        under = " ".join(x.strip() for x in lines[k + 1:j])
        out.append(_short_form(lines[k]) + (f" → {'…' + under[-80:] if len(under) > 80 else under}" if under else ""))
        out += [""] * (j - k - 1)
        k = j
    return out


def _short_form(line: str) -> str:
    return line if len(line) <= SHORT_LINE else line[:SHORT_LINE - 1].rstrip() + "…"


def _entries(items: list[str], room: int, where: str) -> str:
    """The entries of a list whole, as many as fit in `room` characters (the first always), the rest as a count with
    where the whole list is: a list is cut at an entry, never inside one."""
    shown, used = [], 0
    for k, item in enumerate(items):
        if shown and used + len(item) + 2 > room:
            return ", ".join(shown) + f", +{len(items) - k} more ({where})"
        shown.append(item)
        used += len(item) + 2
    return ", ".join(shown)


def _arm_text(arm: dict, where: str) -> str:
    seeds = arm.get("seeds")
    seeds = f"[{_entries([str(x) for x in seeds], 120, where)}]" if isinstance(seeds, list) else seeds
    return f"{arm.get('name')} seeds {seeds} split {arm.get('split')} config {_clip(arm.get('config'), 160, where)}"


def _by_severity(found: list) -> list:
    """Findings (or (round, finding) pairs) with the open high ones first, then medium, then low; otherwise as they came."""
    rank = {"high": 0, "medium": 1}
    return sorted(found, key=lambda x: rank.get((x[1] if isinstance(x, tuple) else x).get("severity"), 2))


def _basis_lines(broken: list[str], where: str, room: int = 1200) -> list[str]:
    """What a draft rests on that no longer holds, a line each: every record's id and what happened to it first, then
    the reason, sharing what room is left; a line the reason did not fit in says where the whole is."""
    heads = [b.partition(": ")[0] for b in broken]
    share = max(50, (room - sum(len(h) for h in heads)) // max(len(broken), 1))
    out = []
    for b, head in zip(broken, heads):
        tail = b[len(head) + 2:] if len(b) > len(head) else ""
        out.append(f"  {head}" + (f": {_clip(tail, share, where)}" if tail else ""))
    return out


SEVERITY = re.compile(r"^\s*\S+ \w+/(high|medium)\b")  # a finding's line: "  RV-0001#F4 method/high: text"
PLAIN_ID = re.compile(r"([A-Z]{1,4})-(\d{2,})")  # an id that can be part of a range: RES-0007


def _lead_id(line: str) -> str | None:
    found = ID.search(line[:80])
    if not found:
        return None
    sev = SEVERITY.match(line)  # a medium or high finding keeps its severity in a cut note
    return found.group(0) + (f"({sev[1]})" if sev and "#F" in found.group(0) else "")


class Named:
    """The ids a cut took, as its note names them (one formatter for the note and for the size _fit keeps): the high, then
    the medium findings first with their severity, then the other ids in the order they went, consecutive ones of a
    prefix as a range (RES-0001..RES-0018). The first ten entries are named, and how many ids that leaves out. Ids are
    added one by one and the text is made from a few entries, so a long cut costs no more than a short one."""

    def __init__(self) -> None:
        self.marked: dict[str, list[str]] = {"high": [], "medium": []}
        self.tokens: list[list] = []  # [prefix, first, last, width] for ids that can join a range, [text] for the rest
        self.seen: set[str] = set()

    def add(self, ident: str) -> None:
        if ident in self.seen:
            return
        self.seen.add(ident)
        sev = re.fullmatch(r"(.+)\((high|medium)\)", ident)
        if sev:
            self.marked[sev[2]].append(ident)
            return
        plain = PLAIN_ID.fullmatch(ident)
        if plain and self.tokens and len(self.tokens[-1]) == 4 and self.tokens[-1][0] == plain[1]:
            last = self.tokens[-1]
            n = int(plain[2])
            if n == last[2] + 1 or n == last[1] - 1:
                last[1], last[2] = min(last[1], n), max(last[2], n)
                return
        self.tokens.append([plain[1], int(plain[2]), int(plain[2]), len(plain[2])] if plain else [ident])

    def entries(self, limit: int = 10) -> tuple[list[str], int]:
        """(the first `limit` entries as text, how many ids they leave out)."""
        out: list[tuple[str, int]] = [(m, 1) for m in self.marked["high"] + self.marked["medium"]][:limit]
        for token in self.tokens:
            if len(out) >= limit:
                break
            if len(token) == 1:
                out.append((token[0], 1))
                continue
            prefix, lo, hi, width = token
            if hi - lo >= 2:
                out.append((f"{prefix}-{lo:0{width}d}..{prefix}-{hi:0{width}d}", hi - lo + 1))
            else:
                out += [(f"{prefix}-{n:0{width}d}", 1) for n in range(lo, hi + 1)][:limit - len(out)]
        return [text for text, _ in out], len(self.seen) - sum(members for _, members in out)

    def text(self) -> str:
        shown, more = self.entries()
        return " ".join(shown) + (f" +{more} more" if more else "")


def _note_text(count: int, named: Named, fetch: str) -> str:
    ids = named.text()
    return f"(cut {count} line{'s' if count != 1 else ''}{': ' + ids if ids else ''}; {fetch})"


def _note(block: Block, gone: list[str]) -> str:
    named = Named()
    for line in gone:
        if found := _lead_id(line):
            named.add(found)
    return _note_text(len(gone), named, block.fetch)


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
    """The blocks as text within the budget where they can be cut: the blocks of a title are one section. One pass: the
    size is kept as lines go (nothing is rendered until the end), the largest block of a level loses the next of its
    lines. What can be dropped goes first, then what is useful; if what must be kept is still over, its fold blocks
    are shortened (a line whose short form is None goes, and counts as cut) and last folded (see Block)."""
    import heapq
    n = len(blocks)
    lo, hi = [0] * n, [len(b.lines) for b in blocks]
    lines = [list(b.lines) for b in blocks]
    chars = [sum(len(x) for x in b.lines) for b in blocks]
    named = [Named() for _ in blocks]  # the ids of the lines cut from a block, in the order they went
    dropped: list[list[str]] = [[] for _ in blocks]  # lines a short form did without (cut first, in the note)
    cut = [0] * n
    groups: list[list[int]] = []
    for i, b in enumerate(blocks):
        if groups and blocks[groups[-1][0]].title == b.title:
            groups[-1].append(i)
        else:
            groups.append([i])
    of = {i: g for g, members in enumerate(groups) for i in members}

    def group_len(g: int) -> int:
        count = sum(hi[i] - lo[i] + (1 if cut[i] else 0) for i in groups[g])
        if not count:
            return len(f"## {blocks[groups[g][0]].title}\n(none)")
        return (len(f"## {blocks[groups[g][0]].title}\n")
                + sum(chars[i] + (len(_note_text(cut[i], named[i], blocks[i].fetch)) if cut[i] else 0)
                      for i in groups[g]) + count - 1)
    sizes = [group_len(g) for g in range(len(groups))]
    total = sum(sizes) + 2 * (len(groups) - 1)

    def settle(i: int) -> None:  # after block i changed: the total, from its group alone
        nonlocal total
        g = of[i]
        new = group_len(g)
        total += new - sizes[g]
        sizes[g] = new

    def took(i: int, line: str) -> None:
        cut[i] += 1
        if found := _lead_id(line):
            named[i].add(found)

    def take(i: int) -> None:  # one line of block i goes
        k = hi[i] - 1 if blocks[i].from_end else lo[i]
        line = lines[i][k]
        if blocks[i].from_end:
            hi[i] -= 1
        else:
            lo[i] += 1
        chars[i] -= len(line)
        took(i, line)
        settle(i)

    def cut_largest(candidates: list[int]) -> None:
        heap = [(-chars[i], i) for i in candidates if hi[i] > lo[i]]
        heapq.heapify(heap)
        while total > budget and heap:
            size, i = heapq.heappop(heap)
            if -size != chars[i]:  # not the size it has now
                heapq.heappush(heap, (-chars[i], i))
                continue
            take(i)
            if hi[i] > lo[i]:
                heapq.heappush(heap, (-chars[i], i))

    for level in (DROP, USEFUL):
        if total > budget:
            cut_largest([i for i, b in enumerate(blocks) if b.level == level])
    if total > budget:  # what must be kept is over the budget alone: shorten, then fold
        folding = [i for i, b in enumerate(blocks) if b.level == KEEP and b.fold]
        for i in sorted(folding, key=lambda v: -chars[v]):
            if total <= budget:
                break
            b = blocks[i]
            forms = b.short if b.short is not None else [_short_form(x) for x in b.lines]
            for line, form in zip(b.lines, forms):
                if form is None:  # the line goes: counted as cut, and its record named in the note
                    dropped[i].append(line)
                    took(i, line)
            lines[i] = [f for f in forms if f]  # (None went above, counted; "" is held by a neighbour's short form)
            hi[i], lo[i] = len(lines[i]), 0
            chars[i] = sum(len(x) for x in lines[i])
            settle(i)
        cut_largest(folding)
    shown, gone = [], []
    for i, b in enumerate(blocks):
        shown.append(Block(b.title, lines[i][lo[i]:hi[i]], b.level, b.fetch, b.from_end))
        went = lines[i][:lo[i]] + list(reversed(lines[i][hi[i]:]))  # in the order they went
        gone.append(dropped[i] + went if cut[i] else [])
    return _render(shown, gone)


def _safe(title: str, fetch: str, make, level: int = USEFUL) -> list[Block]:
    """One section, built apart: make() gives its lines (one block of this level) or its blocks. When it fails the pack
    says so in one line, with the command that reads the same, and goes on."""
    try:
        got = make()
    except Exception as exc:  # noqa: BLE001 -- a section that cannot be built must not take the others with it
        what = exc.message if isinstance(exc, RLError) else f"{type(exc).__name__}: {exc}"
        return [Block(title, [f"(this section could not be built: {' '.join(str(what).split())[:160]}; {fetch})"], KEEP,
                      fetch)]
    if got is None:  # nothing to say: no section at all (not "(none)")
        return []
    if got and isinstance(got[0], Block):
        return got
    return [Block(title, got, level, fetch)]


def _doc_text(store: Store, tx: Tx, ref: str | None, limit_chars: int = 4000) -> list[str]:
    if not ref:
        return []
    try:
        rev = documents.resolve(tx, ref)
        text = documents.read(store.project, rev)
    except (RLError, OSError) as exc:  # an unreadable document is one line; the rest of the pack is there
        return [f"{ref}: unreadable ({exc.message if isinstance(exc, RLError) else exc})"]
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
    lines, short = [f"{len(items)} item(s)"], [f"{len(items)} item(s)"]
    for i in order[:INBOX_FULL]:
        whole = _item_lines(i + 1, items[i])
        lines += whole
        # with no room, an item is its one line: its number, type and subject first, then what it asks
        short += [f"{i + 1} {items[i].type}  {items[i].subject}: {' '.join(str(items[i].ask).split())[:60]}"] \
            + [None] * (len(whole) - 1)
    blocks = [Block("Your inbox", lines, KEEP, "rl inbox", fold=True, short=short)]
    rest = [f"{i + 1} {items[i].type}  {items[i].subject}: {' '.join(str(items[i].ask).split())[:70]}"
            for i in order[INBOX_FULL:]]
    if rest:
        blocks.append(Block("Your inbox", rest + ["(rl inbox lists them; rl inbox --item N shows one)"], USEFUL,
                            "rl inbox", from_end=True))
    return blocks


def build(store: Store, actor: Actor) -> dict:
    role = actor.role
    gitops.warm(store, scan=lambda tx: inbox.all_items(tx, store.project.config))  # the to-do rules ask git outside the lock
    if role in ("researcher", "scientist"):  # so do the "Next" steps, in the time of a hint: past it the pack has none
        deadline = time.monotonic() + progress.HINT_SECONDS
        with gitops.within(deadline):
            gitops.warm(store, scan=lambda tx: progress.pack_lines(tx, store.project, actor), deadline=deadline)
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
        if role in ("researcher", "scientist"):  # where you stand: the step the commands print, for a new or compacted session
            blocks = _safe("Next", "rl inbox", lambda: progress.pack_lines(tx, store.project, actor) or None, KEEP) + blocks
        subagents = subagent_line(store, tx, actor.name)
        kind = card_kind(tx, actor)
    from .launch import rl_command
    cli = rl_command(store.project)
    head = (f"# Pack · {actor.name} · {now_utc()[:16]} UTC\nRead from the records only; nothing was queried."
            + (f"\nThe CLI is {cli}: write that path wherever this pack says `rl`." if cli != "rl" else "")
            + (f"\n{subagents}" if subagents else "") + f"\n{bug_reports_line(store.project.root)}")
    top = head + "\n\n" + card(role, kind) + "\n\n"
    # the whole pack is counted, head and card too, and the newline the command ends it with; the savings of a short card
    # are not given to the body
    text = top + _fit(blocks, min(BUDGETS[role], CAPS[role] - len(top) - 1))
    return {"pack": text, "summary": text}


def card_kind(tx: Tx, actor: Actor) -> str | None:
    """The kind of work the role's card has a paragraph for: the review kind of a reviewer's round, "routes" or "other" for
    an advisor's consultation (design 2026-12-07, 6.1, third kind). None for a role whose card has no such paragraph and
    for a ticket that is not there."""
    if actor.role not in ("reviewer", "advisor") or not actor.subject:
        return None
    t = tx.get(actor.subject, "Ticket")
    if t is None:
        return None
    return t.get("review_kind") if actor.role == "reviewer" else "routes" if t.get("routes") else "other"


def subagent_line(store: Store, tx: Tx, name: str) -> str | None:
    """The model a session's subagents run on (the user, 2026-12-07): the first models.researcher entry of the
    session's own host, as its latest session record names it. None before a session record names a host: a pack is
    read by its session, which has one by then."""
    rows = tx.all("Session", name=name)
    host = rows[-1].get("host") if rows else None
    if not host:
        return None
    mine = [e for e in usable_entries(store.project.config, "researcher") if e.entry == host]
    return (f"Subagent model: {mine[0]}." if mine else
            f"Subagent model: models.researcher has no {host} entry; use one smaller than yours.")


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
SCHEDULE_COMMAND = ('to schedule one: rl task create --kind hypothesis --targets H-x --priority N --reason "<why now>", '
                    "then rl task release T-y")
ROW_TITLE = 100  # characters of a route's title in the schedule; SHORT_TITLE when the pack has no room for more
SHORT_TITLE = 32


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
    ready = [r for r in rows if r.ready]
    more = [f"+{len(ready) - READY_SHOWN} more can start now: rl status names them"] if len(ready) > READY_SHOWN else []
    how = [SCHEDULE_COMMAND] if ready else []  # said once, above the rows that can start: the card does not carry it
    shown = how + [r.line(width=ROW_TITLE) for r in ready[:READY_SHOWN]] + more
    short = how + [r.line(width=SHORT_TITLE) for r in ready[:READY_SHOWN]] + more  # the same rows, when there is no room
    waiting = [r.line(width=ROW_TITLE) for r in rows if not r.ready]
    waiting += schedule_lines(tx, skip={r.task for r in rows if r.task})  # tasks of routes decided or not shown above
    return [Block("Schedule: routes that can start now (yours to schedule)", shown, KEEP, "rl status", fold=True,
                  short=short),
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
    if t["kind"] in ("execute", "prep") and merge_target(tx, t):  # a task under a route: its code goes to the route's branch
        lines.append(f"merges into: {merge_target(tx, t)} (the route's branch: accepting it brings its code there, the "
                     "route reaches the mainline when it is accepted)")
    wait = dispatch_wait(tx, t)
    if wait:
        lines.append(f"dispatch wait: {wait.text}")
    waiting = [dep for dep in waits_on(tx, t["id"]) if not wait or dep != wait.target]
    if waiting:
        into = " and ".join(sorted({target_label(merge_target(tx, tx.require(d, "Task"))) for d in waiting}))
        lines.append(f"waits on {', '.join(waiting)} (not accepted yet): " + (
            f"do what does not need it (you may end your turn: when it is accepted you are told, and rl inbox lists it), "
            f"then merge {into} into the branch" if t.get("worktree") else f"its branch is made from "
            f"{target_label(merge_target(tx, t))} when it is accepted, and its holder is told"))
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


def _output_where(store: Store, tid: str, path: str, commit: str | None = None, into: str = "the mainline") -> str:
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
    return f"{path} (as delivered: git show {shlex.quote(name)}; once {tid} is accepted and you have merged {into}, " \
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


def _stage_row(tx: Tx, depth: int, k: dict) -> str:
    status = k["evidence_status"] if k["evidence_status"] != "untested" else k["disposition"]
    tests = [labels.name(tx.require(e["id"])) for e in tx.inc(k["id"], "tests")]
    return (f"{'  ' * (depth - 1)}{k['label']} {k['id']} [{status}] {k['title'][:100]} · cost {k.get('cost') or '-'}"
            + (f" · tested by {', '.join(tests)}" if tests else "") + f" — gate: {k['statement'][:120]}")


def _stages(tx: Tx, targets: list[str]) -> tuple[list[str], list[str], list[str]]:
    """The stages a task answers for, one line each (label, id, state, title, cost, the experiments that test it, its
    gate), their ids, and the lines of the other stages of the same routes, which are context only. A route's task answers
    for the route's stages; a task on a stage, for that stage and the stages under it (design 2026-12-07, 2.5)."""
    own: dict[str, tuple[int, dict]] = {}
    for hid in dict.fromkeys(targets):
        for depth, k in range_of(tx, hid):
            own.setdefault(k["id"], (depth, k))
    rest = [_stage_row(tx, depth, k) for r in dict.fromkeys(route_of(tx, h) or h for h in targets)
            for depth, k in stages_of(tx, r) if k["id"] not in own]
    return [_stage_row(tx, depth, k) for depth, k in own.values()], list(own), rest


def _gate_lines(tx: Tx, exp_id: str) -> tuple[list[str], list[str]]:
    """For a design review: the stage an experiment tests, with its gate, and the nearest stage before it that has a
    verdict (its state and decision), where one does (design 2026-12-07, 2.5): the lines, and a short form for each (a stage's
    id and its gate cut short, its prior verdict; "" where another line holds it). The experiment tests the revision its
    tests edge holds; only the current statement is kept, so a stage revised since says so (review point 1, finding 4). Stages
    with no stage before them that has a verdict share one line that names them (a single one keeps its own line)."""
    entries = []  # (stage line, its short form, the prior-verdict line and its short form or None, the stage's name)
    for e in tx.out(exp_id, "tests"):
        k = tx.get(e["id"], "Hypothesis")
        if not k or k.get("kind") != STAGE:
            continue
        name = f"{labels.name(k)} ({k['id']})"
        line = f"tests the stage {name}; its gate: {_clip(k['statement'], 400, 'rl show ' + k['id'])}"
        brief_ = f"tests the stage {name}; gate: {k['statement'][:40].rstrip()}{'…' if len(k['statement']) > 40 else ''}"
        if e.get("revision") is not None and e["revision"] != k["revision"]:
            line += (f" (the experiment was designed against {k['id']}@{e['revision']}; the gate shown is "
                     f"@{k['revision']}, changed since: rl history {k['id']})")
            brief_ += f" (designed against @{e['revision']}, now @{k['revision']})"
        before, found = parent_of(tx, k["id"]), None
        while before and (a := tx.require(before, "Hypothesis")).get("kind") == STAGE:
            if a["evidence_status"] != "untested":
                found = a
                break
            before = parent_of(tx, before)
        verdict = None
        if found:
            last = last_final(tx, found["id"], ("verdict",))  # its state and its decision: the one finalized last
            state = (last or {}).get("evidence_status_set") or found["evidence_status"]
            verdict = (f"the nearest stage before it with a verdict: {labels.name(found)} ({found['id']}) {state}"
                       + (f", {last['id']}" if last else ""),
                       f"prior verdict: {labels.name(found)} ({found['id']}) {state}" + (f", {last['id']}" if last else ""))
        entries.append((line, brief_, verdict, name, k["id"]))
    none = [x for x in entries if x[2] is None]
    out, short = [], []
    for line, brief_, verdict, name, _ in entries:
        out.append(line)
        short.append(brief_)
        if verdict:
            out.append(verdict[0])
            short.append(verdict[1])
        elif len(none) == 1:  # the stage's own line
            out.append("no stage before it has a verdict")
            short.append("no prior verdict")
    if len(none) > 1:  # the same sentence for each of them: one line that names them
        out.append("no stage before these has a verdict: " + ", ".join(x[3] for x in none))
        short.append("no prior verdict: " + " ".join(x[4] for x in none))
    return out, short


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

    def card_head() -> list[str]:  # the task's identity and what only the user may change: not folded
        cons = store.project.constraints_path  # in the project's main checkout, where rl tree record writes it
        return _task_card(store, tx, t) + [
            f"constraints: {cons}" + ("" if cons.is_file() else " (not found)")
            + " — what only the user may change: claims in scope, data and compute use, the resource ceiling, "
            "actions that need their decision first"]

    def targets() -> list[Block]:  # what it answers for: shortened and, last, folded when the pack has no room
        out, short = [], []
        for h in hyps:
            tier = h.get("tier") or "undecided"
            ceiling = constraint_tiers(store.project).get(tier)
            statement = h["statement"] if len(h["statement"]) <= 700 else h["statement"][:700] + f"… (rl show {h['id']})"
            head = f"{h['id']} {h.get('label')}: {statement}"
            scope = (f"  scope: {str(h.get('scope') or '-')[:200]} · purpose: {str(h.get('purpose') or '-')[:200]}"
                     + (" · composite" if h.get("composite") else ""))
            tier_line = (f"  tier: {tier}" + (f" ({ceiling}, docs/constraints.md)" if ceiling else "")
                         + f" · cost estimate: {h.get('cost') or '-'}")
            source = source_lines(store, h)
            flags = [f"  flag: {flagline(f)}" for f in open_flags(tx, store.project, h)]
            out += [head, scope, tier_line, *source, *flags]
            short += [_short_form(head), None, _short_form(tier_line), *[None] * len(source),
                      *[_short_form(f) for f in flags]]
        where = "rl show " + "|".join(h["id"] for h in hyps[:3]) + ("…" if len(hyps) > 3 else "")
        return [Block("Hypothesis task card", out, KEEP, where, from_end=True, fold=True, short=short)]
    blocks = _safe("Hypothesis task card", f"rl show {t['id']}", card_head, KEEP)
    blocks += _safe("Hypothesis task card", f"rl show {t['id']}", targets)
    stages: dict[str, list[str]] = {"ids": []}  # the stages' ids, for the sections that read their decisions and tests

    on_stage = any(h.get("kind") == STAGE for h in hyps)  # a task made on a stage: its range is that stage and below
    own_title = ("Stages of your task (yours to add, test and retire)" if on_stage
                 else "Stages of your route (yours to add, test and retire)")

    def stage_blocks() -> list[Block]:
        rows, stages["ids"], rest = _stages(tx, [h["id"] for h in hyps])
        context = "Other stages of the route (context: another's, not yours)"
        return ([Block(own_title, rows[:STAGES_KEPT], KEEP, "rl hypothesis list", fold=True),
                 Block(own_title, rows[STAGES_KEPT:], USEFUL, "rl hypothesis list", from_end=True)] if rows else []) + \
            ([Block(context, rest, DROP, "rl hypothesis list", from_end=True)] if rest else []) or None
    blocks += _safe(own_title, "rl hypothesis list", stage_blocks)

    def idle() -> list[str] | None:  # the stages are all done and the route has no verdict: what to do is told, not left to chance
        found = [h["id"] for h in hyps if h.get("kind") != STAGE and route_idle(tx, h["id"])]
        return [x[:1].upper() + x[1:] for x in (IDLE_NEXT.format(route=r) for r in found)] or None
    blocks += _safe(own_title, "rl guide extend-route", idle, KEEP)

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
        for hid in dict.fromkeys(chain + stages["ids"]):  # the stages' decisions are the route's too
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
                Block(title, lines[-DECISIONS_KEPT:], KEEP, "rl history · rl show D-x", fold=True)]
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
                Block(title, [x for g in kept for x in g[1]], KEEP, "rl task list --all", fold=True)]
    blocks += _safe("Experiments and tasks under it", "rl task list --all", tasks_under)

    def experiments() -> list[str]:
        ids = [h["id"] for h in hyps]
        return [brief(tx.require(i))[:200] for i in dict.fromkeys(e["id"] for hid in [*sorted(ids), *stages["ids"]]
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

    where = f"rl show {t['id']}"  # the design sealed for this task is in it (sealed_design), whatever the experiment is now

    def card_lines() -> list[str]:
        out = _task_card(store, tx, t)
        if exp:
            manifest = exp.get("manifest") or {}
            arms = _entries([_arm_text(a, where) for a in manifest.get("arms") or []], 600, where)
            protected = _entries(list(exp.get("protected") or []), 300, where)
            out += [f"experiment {exp['id']}@{exp['revision']}{' (as sealed for this task)' if t.get('sealed_design') else ''}"
                    f": {_clip(exp['question'], 300, where)}",
                    f"design commit: {exp.get('design_commit') or 'not sealed'}",
                    f"manifest: {exp.get('manifest_path')}  · stop_when: {_clip(manifest.get('stop_when'), 200, where)}",
                    f"arms: {arms or '-'}",
                    f"protected (do not change): {protected or '-'}",
                    f"semantic tests: {command_text(exp.get('semantic_tests') or '-', 400, where)}"]
        return out

    def texts() -> list[Block]:
        refs_ = [r for r in ((exp or {}).get("brief_ref"), t.get("mandate_ref")) if r]  # the versions of this task's design
        return [Block("Task card", _doc_text(store, tx, ref, 1500), USEFUL, f"rl show {ref}") for ref in refs_]

    def running() -> list[Block]:
        out = [f"{a['id']} {attempt_status(a)} (run {r['id']} "
               f"{r['category']} arm {r.get('arm')} seed {r.get('seed')})"
               if executing(a) else f"{a['id']} prepared by {a['submitted_by']} (run {r['id']} {r['category']} arm "
                                    f"{r.get('arm')} seed {r.get('seed')}): its submitter looks at it"
               if a.get("submitted_by") not in (None, actor.name) else
               f"{a['id']} prepared: rl has seen no submission of it (run {r['id']} {r['category']} arm "
               f"{r.get('arm')} seed {r.get('seed')}): look at your execution tool first: if it was "
               f"submitted, rl run record what it shows; if not, submit it and record that, or rl run "
               f"handled {a['id']} --note \"never submitted\""
               for r in tx.all("Run", task_id=t["id"]) for a in tx.all("Attempt", run_id=r["id"])
               if a["execution_state"] != "ended"]
        title = "Jobs still running (check them first)"
        return [Block(title, out[:INFLIGHT_KEPT], KEEP, f"rl run show {t['id']}", fold=True),
                Block(title, out[INFLIGHT_KEPT:], USEFUL, f"rl run show {t['id']}")]

    def ended() -> list[str]:
        return [f"{a['id']} ended {a['outcome']} result {a['result_status']}" for r in tx.all("Run", task_id=t["id"])
                for a in tx.all("Attempt", run_id=r["id"]) if a["execution_state"] == "ended"]

    def rounds() -> list[Block]:
        heads, matter, notes = [], [], []
        for r in task_rounds(tx, t["id"]):
            if r["status"] in ("passed", "closed") or round_ended(tx, r):
                continue
            heads.append(f"{r['id']} {r['status']} · review {len(r.get('passes') or [])} of {per_round(tx)}")
            for f in r.get("findings") or []:
                if f["status"] not in ("open", "draft", "rejected", "disputed"):
                    continue
                (matter if f["severity"] in ("medium", "high") else notes).append((r, f))
        line = lambda r, f: f"  {r['id']}#F{f['n']} {f['category']}/{f['severity']}/{f['status']}: {f['text'][:200]}"  # noqa: E731
        kept = [line(r, f) for r, f in _by_severity(matter)]  # the open high ones first, then medium: by severity, not by round
        title = "Open review rounds and findings"
        return [Block(title, heads, KEEP),
                Block(title, kept[:FINDINGS_KEPT], KEEP, "rl show RV-x", from_end=True, fold=True),
                Block(title, kept[FINDINGS_KEPT:] + [line(r, f) + " (a low note: you may skip it)" for r, f in notes],
                      USEFUL, "rl show RV-x", from_end=True)]

    def deps() -> list[str]:
        return [f"{d['id']} {tx.require(d['id'])['title']}: " + ", ".join(
            _output_where(store, d["id"], o["path"] if isinstance(o, dict) else o, tx.require(d["id"]).get("delivered_commit"),
                          target_label(merge_target(tx, tx.require(d["id"]))))
            for o in tx.require(d["id"]).get("outputs") or [])
            for d in tx.out(t["id"], "depends_on")]

    return [*_safe("Task card", f"rl show {t['id']}", card_lines, KEEP),
            *_safe("Task card", "rl show DOC-x", texts),
            *_safe("Jobs still running (check them first)", f"rl run show {t['id']}", running),
            *_safe("Ended attempts", f"rl run show {t['id']}", ended, DROP),
            *_safe("Open review rounds and findings", "rl show RV-x", rounds),
            *_safe("Outputs you depend on", "rl show T-x", deps),
            *_safe("Compute", "rl compute", lambda: _compute(store)),
            Block("Fetch by id", ["rl show RV-x|EV-x|RES-x · rl run show ATT-x · rl paper search ..",
                                  "Not in this pack: the hypothesis tree, other tasks, other roles' messages."], KEEP)]


# -- reviewer -------------------------------------------------------------------------------------------------


EARLIER_KEPT = 3  # open findings of earlier rounds that are never cut: the high ones first, then medium, then low
THIS_KEPT = 4  # open medium and high findings of this round that are never cut


def _earlier_findings(left: list, what: str, close: str) -> list[Block]:
    """The findings that ended earlier rounds of this work left open, chosen for the slots by severity (the open high ones
    first, then medium, then low): a high finding is never behind low notes. The ones that do not get a slot are useful
    lines, cut from the end, and a cut note names a medium or high one with its severity."""
    if not left:
        return []  # (a list of no blocks: nothing is added to the section)
    found = [f"  {o['id']}#F{f['n']} {f['category']}/{f['severity']}: {f['text'][:200]}" for o, f in _by_severity(left)]
    head = [f"open findings of earlier rounds of {what} (close one you checked with --close '{close}'):"]
    return [Block("Material", head, KEEP),
            Block("Material", found[:EARLIER_KEPT], KEEP, "rl show RV-x", from_end=True, fold=True),
            Block("Material", found[EARLIER_KEPT:], USEFUL, "rl show RV-x", from_end=True)]


def _reviewer(store: Store, tx: Tx, actor: Actor) -> list[Block]:
    """Must keep: what is reviewed and the --at to answer with, the test records at the commit actually under review, the
    stage and its gate, what the draft rests on that no longer holds, the open medium and high findings (this round's and
    earlier rounds'), the sealed design's id, revision and commit. Useful: the design brief, background test records, the
    other findings and the discussion. Each piece of the material is built apart (a failing one costs its own block)."""
    from .tasks import test_record_lines
    r = tx.require(actor.subject, "Ticket")
    lp = (r.get("passes") or [{}])[-1]
    kind = r.get("review_kind")
    mat = "Material"
    where = f"rl show {r['id']}"  # the design this pass was requested for is in it (design_snapshot)

    def card_lines() -> list[str]:
        out = [f"{r['id']} {r.get('review_kind')} review · {r['status']} · review {len(r.get('passes') or [])} of "
               f"{per_round(tx)}" + (" (the round ends with this answer)"
                                     if len(r.get("passes") or []) >= per_round(tx) else ""),
               f"target {r.get('target_id')} · task {r.get('task_id')} · requested by {lp.get('requested_by')}",
               f"answer with --at {target_text(lp)} (what this review is of; a newer target moves it, not you)",
               f"question: {_clip(lp.get('question') or '-', 300, where)}"]
        return out + [f"moved here from {target_text(m)} at {m.get('at')} by {m.get('by')}"
                      for m in lp.get("retargeted") or []]

    def exp_of():
        return lp.get("design_snapshot") or task_design(tx, r["task_id"])  # the design this pass was requested for

    def design_core() -> list[str]:
        t = tx.require(r["task_id"], "Task")
        commit = lp.get("commit")
        out = [f"commit under review: {commit}", f"worktree: {_worktree(store, t)} (read with git show "
               f"{(commit or '')[:12]}:<path>)"]
        exp = exp_of()
        if exp:
            out += [f"experiment {exp['id']}@{exp['revision']}: {_clip(exp['question'], 200, where)}",
                    f"manifest: {exp.get('manifest_path')}",
                    f"protected: {_entries(list(exp.get('protected') or []), 300, where) or '-'}",
                    f"semantic tests: {command_text(exp.get('semantic_tests'), 400, where)}"]
        if len(r.get("passes") or []) > 1:
            prev = r["passes"][-2].get("commit")
            out += [f"recheck: diff with `git diff {(prev or '')[:12]} {(commit or '')[:12]}`"]
        return out

    def gates() -> list[Block]:  # one fold block: each stage's id, its gate cut short, its prior verdict
        exp = exp_of()
        lines, short = _gate_lines(tx, exp["id"]) if exp else ([], [])
        stages = [m for x in lines if x.startswith("tests the stage ") for m in re.findall(r"\((H-\d+)\)", x)[:1]]
        fetch = "rl show " + "|".join(stages[:3]) + ("…" if len(stages) > 3 else "")
        return [Block(mat, lines, KEEP, fetch, from_end=True, fold=True, short=short)] if lines else []

    def tests() -> list[Block]:
        t = tx.require(r["task_id"], "Task")
        commit = lp.get("commit")
        whole, background = test_record_lines(store.project, t, commit, lp.get("design"), command=lp.get("command"))
        said = f"{len(background)} more record{'s' if len(background) != 1 else ''} follow as background, marked"
        if whole:
            head = f"tests recorded at {(commit or '')[:12]} (the commit under review), of this design:"
        elif background:
            head = (f"tests recorded at {(commit or '')[:12]}: none of this design; what there is follows as "
                    "background, marked")
        else:
            head = (f"tests recorded at {(commit or '')[:12]}: none (the author can run rl task test {t['id']}; ask "
                    "with rl discuss)")
        # with no room a record is one line: its result and the end of its output (where the runner's count is), newest
        # first, so that what folds away is the oldest record and the newest result stays with its output
        return [Block(mat, [head + (f" {said}" if whole and background else "")], KEEP),
                Block(mat, whole, KEEP, f"rl show {t['id']}", from_end=True, fold=True, short=_record_shorts(whole)),
                Block(mat, background, USEFUL, f"rl show {t['id']}")]

    def earlier_design() -> list[Block]:
        from .reviews import earlier_round, holds_finding, open_findings
        t = tx.require(r["task_id"], "Task")
        left = [(o, f) for o in task_rounds(tx, t["id"]) if o.get("review_kind") == "design" and earlier_round(o, r)
                and round_ended(tx, o) for f in open_findings(o) if holds_finding(store.project, o, f, lp)]
        return _earlier_findings(left, "this task", '[{"ref": "RV-x#Fn", "status": "fixed"}]')

    def brief_text() -> list[Block]:
        exp = exp_of()
        ref = (exp or {}).get("brief_ref")  # the version this pass was requested for (DOC-x@n), not the latest document
        return [Block(mat, _doc_text(store, tx, ref, 1500), USEFUL, f"rl show {ref}")] if ref else []

    def conclusion_core() -> list[str]:
        d = tx.require(r["target_id"], "Decision")
        # what the draft decides comes first (a task holds drafts on its route and on its stages: the task's own
        # hypotheses are context, below)
        decided = [(tx.require(e["id"], "Hypothesis"), e.get("revision")) for e in tx.out(d["id"], "decides")
                   if e["label"] == "Hypothesis"]
        out = [brief(d)[:300]] + [f"decides {h['id']}@{rev if rev is not None else h['revision']}: {brief(h)[:200]}"
                                  + (f" · stage of route {route_of(tx, h['id'])}" if h.get("kind") == STAGE else "")
                                  for h, rev in decided]
        here = f"rl show {d['id']}"
        out += [f"did: {_clip(d.get('did'), 300, here)}", f"means: {_clip(d.get('means'), 300, here)}"]
        return out

    def conclusion_experiments() -> list[Block]:
        """The designs behind the draft, a block that gives way, its last lines first, when the pack has no room. First a
        line for each cited evidence (supports and challenges, then based_on): the evidence, the run or runs it is drawn from
        and the design those runs were under (the experiment, revision and design commit a run saved), with the question
        that design was sealed with. Then the designs no evidence cites: the other sealed ones of the task, then those not
        dispatched yet, said to be drafts (a design that was never sealed is no sealed design)."""
        d = tx.require(r["target_id"], "Decision")
        task = tx.get(d.get("task_id") or "")
        cited = list(d.get("supports") or []) + list(d.get("challenges") or []) + [
            e["id"] for e in tx.out(d["id"], "based_on") if e["label"] == "Evidence"]
        pool: list[dict] = []  # copies of designs that may hold the text of the design a run was under

        def run_of(att_id: str | None) -> dict | None:
            att = tx.get(att_id, "Attempt") if att_id else None
            return tx.get(att["run_id"], "Run") if att and att.get("run_id") else None

        def question(exp_id: str, rev, commit: str | None, saved: str | None) -> str | None:
            """The question the design was sealed with: kept in the run (a run registered since runs saved it), else from a
            copy of the same experiment, revision and design commit. A review snapshot taken before the design was sealed
            has no design commit and never matches: the question can be edited again within a revision until it is sealed."""
            if saved:
                return saved
            for design in pool:
                if (commit and design.get("id") == exp_id and design.get("revision") == rev
                        and design.get("design_commit") == commit and design.get("question")):
                    return design["question"]
            return None

        def listed(values: list[str]) -> str:
            return ", ".join(values)

        lines, short, tasks_, shown = [], [], [], set()
        for ev_id in dict.fromkeys(cited):
            if not tx.get(ev_id, "Evidence"):
                continue
            attempts = [e["id"] for e in tx.out(ev_id, "from_attempt")] + [
                (tx.get(e["id"], "Result") or {}).get("attempt_id") for e in tx.out(ev_id, "from_result")]
            runs = {x["id"]: x for x in (run_of(a) for a in dict.fromkeys(attempts)) if x}
            under: dict[tuple, dict] = {}  # (experiment, revision, design commit) -> the runs of this evidence under it
            for run in runs.values():
                ran = (run.get("spec") or {}).get("design") or {}
                if not ran.get("experiment"):
                    continue
                one = under.setdefault((ran["experiment"], ran.get("revision"), ran.get("design_commit")),
                                       {"runs": [], "task": run["task_id"], "saved": None})
                one["runs"].append(run["id"])
                one["saved"] = one["saved"] or ran.get("question")
                held = tx.get(run["task_id"], "Task") or {}
                pool += [held.get("sealed_design") or {}] + [p.get("design_snapshot") or {} for rv in task_rounds(
                    tx, run["task_id"]) for p in rv.get("passes") or []]
                pool.append(tx.get(ran["experiment"], "Experiment") or {})
            for (exp_id, rev, commit), one in under.items():
                shown.add((exp_id, rev))
                name = (f"{ev_id} ran under sealed design {exp_id}@{rev} at {(commit or '-')[:12]} (run "
                        f"{listed(one['runs'])}; task {one['task']})")
                text = question(exp_id, rev, commit, one["saved"])
                lines.append(f"{name}: " + (_clip(text, 160, "rl show " + one["task"]) if text else
                                             "(the question of that design cannot be confirmed: read the design at the "
                                             "commit above)"))
                short.append(name)
                tasks_.append(one["task"])
        rest = []  # the designs of the task that no evidence cites: sealed ones, then those not dispatched
        for e in tx.inc(task["id"], "part_of") if task else []:
            exp = task_design(tx, e["id"])
            if exp and (exp["id"], exp["revision"]) not in shown:
                shown.add((exp["id"], exp["revision"]))
                rest.append((0 if exp.get("design_commit") else 1, exp, e["id"]))
        for _, exp, via in sorted(rest, key=lambda x: x[0]):
            name = (f"sealed design {exp['id']}@{exp['revision']} at {exp['design_commit'][:12]} (task {via})"
                    if exp.get("design_commit") else f"design (not dispatched) {exp['id']}@{exp['revision']} (task {via})")
            lines.append(f"{name}: {_clip(exp['question'], 160, 'rl show ' + via)}")
            short.append(name)
            tasks_.append(via)
        fetch = "rl show " + "|".join(list(dict.fromkeys(tasks_))[:3]) + ("…" if len(set(tasks_)) > 3 else "")
        return [Block(mat, lines, KEEP, fetch, from_end=True, fold=True, short=short)] if lines else []

    def basis() -> list[Block]:
        from .research import broken_basis
        d = tx.require(r["target_id"], "Decision")
        broken = broken_basis(tx, d)
        if not broken:
            return None
        lines = _basis_lines(broken, f"rl show {d['id']}")
        return [Block(mat, ["the draft rests on what no longer holds (read now):"], KEEP),
                Block(mat, lines, KEEP, f"rl show {d['id']}", fold=True,
                      short=[x.partition(": ")[0] for x in lines])]

    def conclusion_useful() -> list[str]:
        d = tx.require(r["target_id"], "Decision")
        out = [f"supports: {d.get('supports')} · challenges: {d.get('challenges')}"]
        out += ["cites " + brief(tx.require(e["id"]))[:200] for e in tx.out(d["id"], "based_on")]
        out += ["evidence " + brief(tx.require(ev))[:200] for ev in (d.get("supports") or []) + (d.get("challenges") or [])]
        task = tx.get(d.get("task_id") or "")
        if task:
            out += ["context, the task's own hypotheses and their decisions (not necessarily this draft):"]
            out += hypothesis_lines(tx, task)
        return out

    def earlier_conclusion() -> list[Block]:
        from .reviews import earlier_round, finding_target, open_findings
        d = tx.require(r["target_id"], "Decision")
        left = [(o, f) for o in tx.all("Ticket") if o["kind"] == "review" and o.get("review_kind") == "conclusion"
                and o["id"] != r["id"] and earlier_round(o, r) and round_ended(tx, o)
                for f in open_findings(o) if finding_target(o, f) == d["id"]]
        return _earlier_findings(left, "this draft", '[{"ref": "RV-x#Fn", "status": "fixed|withdrawn"}]')

    def plan_core() -> list[Block]:
        """The draft (kept whole) and what it rests on, a row each, which a tight pack shortens to the record's id."""
        d = tx.require(lp.get("target") or r["target_id"], "Decision")
        targets = [e["id"] for e in tx.out(d["id"], "decides") if e["label"] == "Hypothesis"]
        head = [f"draft route decision {d['id']} ({d['state']}) by {d.get('author')}, on {', '.join(targets) or '-'}: "
                "the stages it proposes are in the analysis below; they are not in the tree yet",
                f"rationale: {_clip(d['rationale'], 400, f'rl show {d['id']}')}"]
        based = [e["id"] for e in tx.out(d["id"], "based_on")]
        rows = ["rests on " + brief(tx.require(i))[:200] for i in based]
        return [Block(mat, head, KEEP)] + ([Block(mat, rows, KEEP, f"rl show {d['id']}", from_end=True, fold=True,
                                                  short=[f"rests on {i}" for i in based])] if rows else [])

    def plan_analysis() -> list[Block]:
        """The analysis the draft rests on, line by line: a tight pack gives up its last lines (the whole is one `rl show`
        away), never the draft or the routes' standing."""
        d = tx.require(lp.get("target") or r["target_id"], "Decision")
        ref = d.get("rationale_ref")
        got = _doc_text(store, tx, ref, 4500)
        if not got:
            return []
        body = got[1].split("\n") if len(got) > 1 else []
        return [Block(mat, got[:1], KEEP)] + ([Block(mat, body, KEEP, f"rl show {ref}", from_end=True, fold=True,
                                                     short=body)] if body else [])

    def earlier_plan() -> list[Block]:
        """The findings earlier plan rounds on this draft left open: the card asks the reviewer to close them."""
        from .reviews import earlier_round, finding_target, open_findings
        d = tx.require(lp.get("target") or r["target_id"], "Decision")
        left = [(o, f) for o in tx.all("Ticket") if o["kind"] == "review" and o.get("review_kind") == "plan"
                and o["id"] != r["id"] and earlier_round(o, r) and round_ended(tx, o)
                for f in open_findings(o) if finding_target(o, f) == d["id"]]
        return _earlier_findings(left, "this draft", '[{"ref": "RV-x#Fn", "status": "fixed|withdrawn"}]')

    def plan_evidence() -> list[Block]:
        from . import evidence_view
        d = tx.require(lp.get("target") or r["target_id"], "Decision")
        found = evidence_view.views(tx, [e["id"] for e in tx.out(d["id"], "decides") if e["label"] == "Hypothesis"])
        return _route_blocks(mat, found, "rl hypothesis evidence " + " ".join(v.route for v in found))

    def findings() -> list[Block]:
        every = r.get("findings") or []
        mark = lambda f: (f"{r['id']}#F{f['n']} {f['category']}/{f['severity']}/{f['status']}: {f['text'][:200]}"  # noqa: E731
                          + (f" — {f['status']}: the author's reason: {str((f.get('rejected') or {}).get('reason'))[:200]}"
                             if f["status"] in ("rejected", "disputed") else ""))
        matters = _by_severity(open_issues(r))  # medium or high, still asking for something: high first, then medium
        rest = [f for f in every if f not in matters]
        out = [Block("Findings so far", [mark(f) for f in matters[:THIS_KEPT]], KEEP, f"rl show {r['id']}",
                     from_end=True, fold=True),
               Block("Findings so far", [mark(f) for f in matters[THIS_KEPT:]] + [mark(f) for f in rest], USEFUL,
                     f"rl show {r['id']}", from_end=True)]
        if any(f["status"] == "rejected" for f in every):
            out.append(Block("Findings so far", ["a rejected finding you close is withdrawn (you accept the reason); one "
                                                 "you keep is disputed"], KEEP))
        return out

    def discussion() -> list[str]:
        from .messages import thread_lines
        return thread_lines(tx, r["id"])

    blocks = [*_safe("Review card", f"rl show {r['id']}", card_lines, KEEP)]
    if kind == "design":
        task_ref = f"rl show {r.get('task_id')}"
        blocks += [*_safe(mat, where, design_core, KEEP), *_safe(mat, where, gates),
                   *_safe(mat, task_ref, tests), *_safe(mat, where, earlier_design),
                   *_safe(mat, "rl show DOC-x", brief_text)]
    elif kind == "conclusion":
        ref = f"rl show {r.get('target_id')}"
        blocks += [*_safe(mat, ref, conclusion_core, KEEP), *_safe(mat, ref, conclusion_experiments),
                   *_safe(mat, ref, basis),
                   *_safe(mat, where, earlier_conclusion), *_safe(mat, ref, conclusion_useful)]
    elif kind == "plan":  # a scientist's proposal of stages for its route, from the evidence (design 2026-12-07, 5)
        ref = f"rl show {lp.get('target') or r.get('target_id')}"
        blocks += [*_safe(mat, ref, plan_core, KEEP), *_safe(mat, ref, plan_analysis), *_safe(mat, where, earlier_plan),
                   *_safe(mat, ref, plan_evidence)]
    elif kind == "tree":  # older records only
        blocks += _safe(mat, "rl tree", lambda: tree_lines(tx))
    blocks += _safe("Findings so far", where, findings)
    blocks += _safe("Discussion", where, discussion)
    return blocks + [Block("Fetch by id", ["rl show EV-x|RES-x|D-x · git show <commit>:<path>",
                                           "Not in this pack: project status, the authors' other messages."], KEEP)]


# -- advisor --------------------------------------------------------------------------------------------------


def _route_blocks(title: str, found: list, fetch: str) -> list[Block]:
    """The routes of an evidence view as blocks (the advisor's and a plan review's pack): each route's and stage's line and
    what stands for it are kept, cut short when there is no room, after the claims and gates have gone; the evidence rows
    and the experiments go before any of it, each cut naming its id (design 2026-12-07, 3.2)."""
    lines = [x for v in found for x in v.core]
    short = [_short_form(x) if head else None for v in found for x, head in zip(v.core, v.heads)]
    return [Block(title, lines, KEEP, fetch, from_end=True, fold=True, short=short),
            Block(title, [x for v in found for x in v.evidence], USEFUL, f"{fetch} · rl show EV-x", from_end=True),
            Block(title, [x for v in found for x in v.experiments], USEFUL, f"{fetch} · rl show E-x", from_end=True)]


def _advisor(store: Store, tx: Tx, actor: Actor) -> list[Block]:
    """The consultation (the question) must stay; so must the routes it is about with their stages and what stands for
    each (the standing of each route, as evidence_view gives it). Useful: the task's material, the evidence rows and the
    experiments, which go first when there is no room, each cut naming its ids."""
    a = tx.require(actor.subject, "Ticket")

    def card_lines() -> list[str]:
        out = [f"{a['id']} {a.get('advice_kind')} · {a['status']} · asked by {a.get('requested_by')}",
               f"question: {str(a.get('question'))[:1500]}"]
        if a.get("routes"):
            out.append("routes: " + ", ".join(a["routes"]))
        return out + (["project-level consultation"] if a.get("advice_kind") != "ruling" and not a.get("task_id")
                      and not a.get("routes") else [])

    def routes_blocks() -> list[Block] | None:
        from . import evidence_view
        if not a.get("routes"):
            return None
        found = evidence_view.views(tx, a["routes"])
        fetch = "rl hypothesis evidence " + " ".join(v.route for v in found)
        title = "Routes: stages, standing, evidence"
        return _route_blocks(title, found, fetch)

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
            *_safe("Routes: stages, standing, evidence", "rl hypothesis evidence H-x", routes_blocks),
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
        lines = inbox.render([it], who, full=True).splitlines()[1:]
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
