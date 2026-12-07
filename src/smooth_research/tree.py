"""The hypothesis tree from documents: drafted by the tree builder with the user, recorded once they approve (design
2026-11-27, 7.2; the tree builder: design 2026-11-29).

Building the tree is no task. The coordinator opens the tree builder (`rl tree open`): a session of its own,
tree-builder, in its own herdr tab, on models.tree. What it is to draft from is a tree request, kept in Meta
(tree_requests, oldest first): the documents to read (the plan when it names none) and the user's words, which
`rl start --prompt` and `rl tree open --note` add. A request is asked (the user's words are in, the coordinator has
not opened the tree builder yet), open (the tree builder works on it) or recorded (rl tree record closed it).

`rl tree prompt` prints the tree builder's instructions: what is a hypothesis and what is a task under it (7.1), the
documents to read, the user's request, the tree as recorded, the draft's format and how to go through it with the
user. The tree builder writes research/tree-draft/tree.yaml, which is no record: `rl tree check` checks its format
and records nothing, `rl view` draws it on the research page, and it changes as often as the user asks in the tree
builder's pane. Once the user approves, `rl tree record --approval "<their words>"` records in one transaction the
hypotheses (their doubts as the hypothesis's `flag`), one final route decision on why these hypotheses, and the
user's approval as an answered Ask on that decision, closes the request and tells the coordinator, who schedules
the hypotheses; then the draft is deleted, its content being in the records. Without --approval it is recorded all
the same, flagged unapproved. It makes no task: the work under a hypothesis is opened by its scientist when it is at
hand (ownership design 2026-11-28, 3.2); a `prep` list in an older draft is kept in the sealed draft as a reference
and makes no task.

tree.yaml:

    why: why these hypotheses (the route decision's rationale)
    hypotheses:
      - key: a short name, unique in the draft (other entries' parent may name it)
        kind: main | competing | stage     (a stage: a step of a route, its parent the route or the stage before)
        title, statement, scope, purpose: as `rl hypothesis add` takes them
        source: "<document path> § <section>"
        parent: empty, a recorded hypothesis (H-0003 or H1.2), or another entry's key
        cost: the expected use of its whole test (an estimate; "not measured" will do)
        tier: low | mid | high | undecided: its resource ceiling, valued in docs/constraints.md (Resource ceiling)
        doubt: {lack: novelty | feasibility, basis, options,                (only when one falls short)
                decision: {choice: go ahead | narrow | test another way | drop, words: the user's words}}
    questions: [what only the user can settle]

A plan's stages with gates between them are `kind: stage` entries under their route (kind main), each stage's parent
the route or the stage before it, its statement the stage's gate; the route is the one hypothesis the scientist
tests and has the tier (design 2026-12-07, 2). A preparation stage several hypotheses share is their root (design
2026-11-29 tree stages, 2.2). A doubt the user decided is recorded with the decision: go ahead, narrow or another
test make the hypothesis active (a main one), drop leaves the entry out (2.5).
"""

from __future__ import annotations

import errno
import json
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

from . import documents, labels
from .flags import Flags
from .project import PLAN_PATH, Project, constraint_tiers, tier_table
from .research import tree_lines
from .roles import ENV_SESSION_INSTANCE, TREE_BUILDER, Actor, need
from .store import Store, Tx
from .util import LABEL_RE, RLError, atomic_write, digest_bytes, now_utc, short

DRAFT_DIR = "research/tree-draft"
DRAFT_FILE = "tree.yaml"
CONSTRAINTS_FILE = "constraints.md"  # the draft of docs/constraints.md, approved with the tree (design 2026-11-28, 4)
SECTION = "§"  # source: "<document path> § <section>"
KINDS = ("main", "competing", "stage")
LACKS = ("novelty", "feasibility")
TOP_KEYS = ("why", "hypotheses", "prep", "questions")  # prep: older drafts, read and sealed, no task made
HYP_KEYS = ("key", "kind", "title", "statement", "scope", "purpose", "source", "parent", "cost", "tier", "doubt")
DOUBT_KEYS = ("lack", "basis", "options", "decision")
DECISION_KEYS = ("choice", "words")
TIERS = ("low", "mid", "high", "undecided")  # schema ENUMS["tier"]
CHOICES = ("go ahead", "narrow", "test another way", "drop")  # the user's decision on a doubt; drop: not recorded
_ID = re.compile(r"^H-\d+$")
REQUESTS = "tree_requests"  # Meta: the tree requests, oldest first, as JSON (design 2026-11-29)
WORDS_SHOWN = 6000  # characters of the user's words a pack shows; rl tree prompt prints them whole


def draft_dir(project: Project) -> Path:
    return project.research_root / "tree-draft"


def draft_path(project: Project) -> Path:
    """research/tree-draft/tree.yaml: the draft the tree builder writes (not a record)."""
    return draft_dir(project) / DRAFT_FILE


def constraints_draft(project: Project) -> Path:
    return draft_dir(project) / CONSTRAINTS_FILE


def draft_digest(project: Project) -> str | None:
    try:
        return digest_bytes(draft_path(project).read_bytes())
    except (FileNotFoundError, IsADirectoryError):
        return None


def consumed_draft(tx: Tx, digest: str | None) -> str | None:
    if digest:
        return next((r["recorded"] for r in requests(tx) if r.get("completed_draft") == digest), None)
    return None


def recorded_draft(tx: Tx, digest: str | None) -> str | None:
    if owner := consumed_draft(tx, digest):
        return owner
    if digest:
        path = f"{DRAFT_DIR}/{DRAFT_FILE}@{short(digest, 16)}"
        return next((d["owner"] for d in tx.all("Document", path=path) if d["latest_digest"] == digest), None)
    return None


def has_draft(project: Project, tx: Tx | None = None) -> bool:
    """A retained draft belongs to the route that completed it."""
    if tx is None:
        return draft_path(project).is_file()
    digest = draft_digest(project)
    return digest is not None and recorded_draft(tx, digest) is None


# -- the tree request -------------------------------------------------------------------------------------------


def requests(tx: Tx) -> list[dict]:
    """Every tree request, oldest first; none in a project made before the tree builder."""
    raw = tx.meta().get(REQUESTS)
    try:
        out = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        return []
    return [r for r in out if isinstance(r, dict)] if isinstance(out, list) else []


def current_request(tx: Tx) -> dict | None:
    """The newest tree request, whatever its state."""
    rs = requests(tx)
    return rs[-1] if rs else None


def pending_request(tx: Tx) -> dict | None:
    """The newest tree request while it is asked or open, else None."""
    r = current_request(tx)
    return r if r and r.get("state") in ("asked", "open") else None


def _pending_or_new(rs: list[dict], state: str) -> dict:
    if rs and rs[-1].get("state") in ("asked", "open"):
        return rs[-1]
    rs.append({"n": len(rs) + 1, "state": state, "documents": [], "words": [], "at": now_utc()})
    return rs[-1]


def _save(tx: Tx, rs: list[dict]) -> None:
    tx.set_meta(**{REQUESTS: json.dumps(rs, ensure_ascii=False)})


def ask(store: Store, text: str, by: str) -> str:
    """rl start --prompt: the user's words for the tree builder. A request asked or open takes them; otherwise a new
    one is asked, and the coordinator opens the tree builder on it (rl tree open). One line for rl start."""
    words = (text or "").strip()
    if not words:
        raise RLError("INVALID", "--prompt takes the user's request for the tree builder: --prompt \"<your words>\"")
    with store.write() as tx:
        rs = requests(tx)
        r = _pending_or_new(rs, "asked")
        r["words"].append({"text": words, "by": by, "at": now_utc()})
        _save(tx, rs)
        tx.event("tree.asked", TREE_BUILDER, f"request {r['n']} ({r['state']}): {words[:300]}")
    if r["state"] == "open":
        return f"your request is added to tree request {r['n']}, which the tree builder works on"
    return (f"your request is kept as tree request {r['n']}: the coordinator opens the tree builder with it "
            "(rl tree open), and you talk to the tree builder in its tab until you approve the draft")


def open_request(store: Store, actor: Actor | None, docs: list[str] = (), note: str | None = None) -> dict:
    """rl tree open: the tree request the tree builder works on, opened now (a request the user asked with rl start
    --prompt, else a new one), with the documents to read (added to the request's; none: the plan) and the
    coordinator's note of what the user said. The tree builder is told, and opened when it is not open."""
    fl = Flags(actor.name if actor else "?")
    need(actor, "coordinator", what="opening the tree builder", flags=fl)
    project = store.project
    shown = []
    for given in docs:
        path = project.src(given)
        if not path.is_file():
            raise RLError("NOT_FOUND", f"document not found: {given}")
        shown.append(project.rel(path))
    words = (note or "").strip()
    from .sessions import open_record, tree_is_closing
    with store.write() as tx:
        rs = requests(tx)
        r = _pending_or_new(rs, "open")
        old = open_record(tx, TREE_BUILDER)
        if old and tree_is_closing(store.project, old):
            r["reopen_after_close"] = True
        r["documents"] = list(dict.fromkeys([*r.get("documents", []), *shown]))
        if words:
            r["words"].append({"text": words, "by": actor.name, "at": now_utc()})
        again = r["state"] == "open" and "opened_at" in r
        r.update(state="open", opened_by=actor.name, opened_at=r.get("opened_at") or now_utc())
        event = tx.event("tree.opened", TREE_BUILDER, f"request {r['n']}: documents "
                 f"{', '.join(r['documents']) or project.rel(project.plan_path)}"
                 + (f"; note: {words[:300]}" if words else ""))
        r["opened_seq"] = tx.require(event, "Event")["seq"]
        _save(tx, rs)
    said = len(r["words"])
    return {"id": f"tree request {r['n']}", "flags": fl.items, "wake": [TREE_BUILDER], "focus": TREE_BUILDER,
            "summary": (f"tree request {r['n']} {'changed' if again else 'opened'}: the tree builder ({TREE_BUILDER}) "
                        f"drafts from {', '.join(r['documents']) or project.rel(project.plan_path)}"
                        + (f" and the user's words ({said})" if said else "")),
            "next": [f"tell the user to talk to the tree builder in its tab ({TREE_BUILDER}): it goes through the "
                     "draft with them and records the tree once they approve; you are told then"]}


def request_lines(tx: Tx, limit: int | None = WORDS_SHOWN) -> list[str]:
    """The tree request for the tree builder's pack and prompt: its state, documents and the user's words."""
    r = current_request(tx)
    if r is None:
        return ["no tree request: the tree builder drafts from docs/plan.md"]
    out = [f"tree request {r['n']}: {r['state']}" + (f" ({r['recorded']})" if r.get("recorded") else "")
           + f" · documents: {', '.join(r.get('documents') or []) or 'docs/plan.md'}"]
    for w in r.get("words") or []:
        text = w["text"] if limit is None or len(w["text"]) <= limit else w["text"][:limit] + " … (rl tree prompt " \
            "prints it whole)"
        out.append(f"- {w['by']} at {w['at'][:16]}: {text}")
    return out


def source_parts(project: Project, source: str | None) -> tuple[str | None, str | None]:
    """(document, section) a hypothesis's `source` names: "<path> § <section>" as the draft writes it. An older
    record's source is a heading of the plan: (docs/plan.md, heading). A document path comes back as written
    (relative to the project); it may no longer exist."""
    text = (source or "").strip()
    if not text:
        return None, None
    doc, sep, section = text.partition(SECTION)
    if sep:
        return doc.strip() or None, section.strip() or None
    if project.abs(text).is_file():
        return text, None
    return (PLAN_PATH if project.plan_path.is_file() else None), text


# -- the draft ------------------------------------------------------------------------------------------------


@dataclass
class Draft:
    """A draft as read: what it holds, normalized as far as it goes (the page draws it even with problems), the
    problems that keep it from being recorded, and warnings (recorded all the same)."""
    why: str | None = None
    hypotheses: list[dict] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    raw: str | None = None  # the file's text
    data: bytes = b""  # its bytes, as digested and sealed
    parsed: bool = False

    def problem_text(self, rel: str) -> str:
        return (f"{rel} has {len(self.problems)} problem{'s' if len(self.problems) > 1 else ''} (nothing was "
                "recorded; fix the draft and run rl tree check again):\n" + "\n".join(f"- {p}" for p in self.problems))


def _text(value, where: str, problems: list[str], required: bool = False, why: str = "") -> str | None:
    """A text field: a string (numbers and dates are taken as their text); missing or empty is None."""
    if isinstance(value, (bool, list, dict)):
        problems.append(f"{where}: a text, not {type(value).__name__}")
        return None
    value = "" if value is None else str(value).strip()  # YAML reads 2026 and 2026-11-27 as a number and a date
    if not value and required:
        problems.append(f"{where}: missing{(' (' + why + ')') if why else ''}")
    return value or None


def _unknown(obj: dict, keys: tuple[str, ...], where: str, problems: list[str]) -> None:
    for k in obj:
        if k not in keys:
            problems.append(f"{where}: {k!r} is not a field of the draft ({', '.join(keys)}); it would not be "
                            "recorded")


def _decision(raw, where: str, problems: list[str]) -> dict | None:
    """The user's decision on a doubt: {choice, words} (design 2026-11-29 tree stages, 2.5); None when not given."""
    if raw in (None, "", {}):
        return None
    if not isinstance(raw, dict):
        problems.append(f"{where}: a mapping with choice ({' | '.join(CHOICES)}) and words (what the user said)")
        return None
    _unknown(raw, DECISION_KEYS, where, problems)
    choice = _text(raw.get("choice"), f"{where}.choice", problems, required=True, why=" | ".join(CHOICES))
    words = _text(raw.get("words"), f"{where}.words", problems, required=True, why="what the user said, as they said it")
    if choice:
        choice = " ".join(choice.lower().split())
        if choice not in CHOICES:
            problems.append(f"{where}.choice: {' | '.join(CHOICES)}, not {choice!r}")
    return {"choice": choice, "words": words}


def dropped(h: dict) -> bool:
    """An entry the user dropped by their decision on its doubt: not recorded."""
    return ((h.get("doubt") or {}).get("decision") or {}).get("choice") == "drop"


def decided(h: dict) -> bool:
    """An entry whose doubt the user decided to go on with (go ahead, narrow, test another way)."""
    choice = ((h.get("doubt") or {}).get("decision") or {}).get("choice")
    return bool(choice) and choice != "drop"


def starts_active(h: dict) -> bool:
    """A main hypothesis starts active unless an undecided doubt holds it; a competing one starts a candidate; a stage,
    the route scientist's own step, is active."""
    return h.get("kind") == "stage" or (h.get("kind") == "main" and (not h.get("doubt") or decided(h)))


def read(project: Project) -> Draft:
    """Read and check the draft's format (no records needed: the parents it names are checked by resolve)."""
    path = draft_path(project)
    d = Draft()
    if not path.is_file():
        d.problems.append(f"no draft at {DRAFT_DIR}/{DRAFT_FILE}: rl tree prompt says how to write one")
        return d
    d.data = path.read_bytes()  # the bytes as written (CRLF too): what is digested and sealed
    try:
        d.raw = d.data.decode("utf-8")  # strictly: a replaced character would change the claims recorded from it
    except UnicodeDecodeError as exc:
        d.raw = d.data.decode("utf-8", errors="replace")  # to show it on the page
        d.problems.append(f"it is not UTF-8 text (byte {exc.start}): save it as UTF-8")
        return d
    try:
        data = yaml.safe_load(d.raw)
    except yaml.YAMLError as exc:
        d.problems.append(f"it does not parse as YAML: {exc}".replace("\n", " "))
        return d
    d.parsed = True
    p = d.problems
    if not isinstance(data, dict):
        p.append("the draft is a mapping with the keys why, hypotheses and questions")
        return d
    _unknown(data, TOP_KEYS, "the draft", p)
    d.why = _text(data.get("why"), "why", p, required=True, why="why these hypotheses: it becomes the route decision")
    hyps = data.get("hypotheses")
    if not isinstance(hyps, list) or not hyps:
        p.append("hypotheses: a list of at least one hypothesis")
        hyps = hyps if isinstance(hyps, list) else []
    seen: set[str] = set()
    for i, raw in enumerate(hyps, 1):
        where = f"hypotheses[{i}]"
        if not isinstance(raw, dict):
            p.append(f"{where}: a mapping (key, kind, title, statement, ...)")
            continue
        key = _text(raw.get("key"), f"{where}.key", p, required=True, why="a short name, unique in the draft")
        if key:
            where = f"hypothesis {key!r}"
            if key in seen:
                p.append(f"{where}: the key is used twice")
            elif _ID.match(key) or LABEL_RE.match(key):
                p.append(f"{where}: the key looks like a recorded hypothesis's id or label; use a short name such as "
                         "'main'")
            seen.add(key)
        _unknown(raw, HYP_KEYS, where, p)
        h = {"key": key or f"#{i}"}
        h["kind"] = _text(raw.get("kind"), f"{where}.kind", p, required=True, why="main, competing or stage")
        if h["kind"] and h["kind"] not in KINDS:
            p.append(f"{where}.kind: main, competing or stage, not {h['kind']!r}")
        stage = h["kind"] == "stage"
        for name, why in (("title", "a short title"), ("statement", "the testable claim with its decision rule"),
                          ("purpose", "one sentence on what testing it answers")):
            h[name] = _text(raw.get(name), f"{where}.{name}", p, required=True, why=why)
        for name in ("scope", "source", "parent", "cost", "tier"):
            h[name] = _text(raw.get(name), f"{where}.{name}", p)
        if stage:  # a stage is the route scientist's step: the route's tier is its budget
            if h["tier"]:
                d.warnings.append(f"{where}.tier: stages take no tier: the route's budget covers them (it is not used)")
                h["tier"] = None
            if not h["parent"]:
                p.append(f"{where}.parent: a stage hangs under its route or the stage it follows")
        elif h["tier"]:
            h["tier"] = h["tier"].lower()
            if h["tier"] not in TIERS:
                p.append(f"{where}.tier: {' | '.join(TIERS)}, not {h['tier']!r}")
        else:
            d.warnings.append(f"{where}: no tier ({' | '.join(TIERS)}); it counts as undecided, and the user gives "
                              "one before its test starts")
        for name, why in (("scope", "where it is claimed to hold"),
                          ("source", f"which document and section: '<path> {SECTION} <section>'"),
                          ("cost", "the expected use of its whole test, for the budget")):
            if not h[name] and not (stage and name == "scope"):
                d.warnings.append(f"{where}: no {name} ({why})")
        if h["source"]:
            doc, sep, _ = h["source"].partition(SECTION)
            if not sep:
                d.warnings.append(f"{where}.source: write it as '<document path> {SECTION} <section>' so the "
                                  "scientist finds the document")
            elif not (project.abs(doc.strip()).is_file() or project.src(doc.strip()).is_file()):
                d.warnings.append(f"{where}.source: {doc.strip()!r} is not a file of the project")
        doubt = raw.get("doubt")
        if doubt not in (None, "", {}):
            if not isinstance(doubt, dict):
                p.append(f"{where}.doubt: a mapping with lack, basis and options")
            else:
                if stage:  # the user's words and the owner are clear: recorded as written, the stage stays active
                    d.warnings.append(f"{where}.doubt: a doubt usually goes on the route; kept on the stage as written")
                _unknown(doubt, DOUBT_KEYS, f"{where}.doubt", p)
                h["doubt"] = {
                    "lack": _text(doubt.get("lack"), f"{where}.doubt.lack", p, required=True,
                                  why="novelty or feasibility"),
                    "basis": _text(doubt.get("basis"), f"{where}.doubt.basis", p, required=True,
                                   why="the paper and where in it, or the constraint"),
                    "options": _text(doubt.get("options"), f"{where}.doubt.options", p, required=True,
                                     why="drop, narrow, test another way, go ahead")}
                if h["doubt"]["lack"] and h["doubt"]["lack"] not in LACKS:
                    p.append(f"{where}.doubt.lack: novelty or feasibility, not {h['doubt']['lack']!r}")
                decision = _decision(doubt.get("decision"), f"{where}.doubt.decision", p)
                if decision:
                    h["doubt"]["decision"] = decision
        d.hypotheses.append(h)
    if data.get("prep") not in (None, "", []):
        d.warnings.append("prep: no tasks are made from it any more; each hypothesis's scientist opens the work its "
                          "test needs when it is at hand. It is kept in the sealed draft for them to read; better "
                          "leave it out")
    questions = data.get("questions")
    if isinstance(questions, (str, int, float)):
        questions = [questions]
    if questions not in (None, ""):
        if not isinstance(questions, list):
            p.append("questions: a list of questions for the user")
            questions = []
        for i, q in enumerate(questions, 1):
            text = _text(q, f"questions[{i}]", p)
            if text:
                d.questions.append(text)
    return d


def resolve(tx: Tx, d: Draft) -> dict[str, tuple[str, str] | None]:
    """Each entry's parent: ("draft", key), ("record", H-x) or None. What cannot be resolved goes to d.problems."""
    keys = {h["key"] for h in d.hypotheses}
    gone = {h["key"] for h in d.hypotheses if dropped(h)}
    parents: dict[str, tuple[str, str] | None] = {}
    for h in d.hypotheses:
        ref, where = h.get("parent"), f"hypothesis {h['key']!r}.parent"
        if not ref:
            parents[h["key"]] = None
        elif ref == h["key"]:
            d.problems.append(f"{where}: an entry is not its own parent")
        elif ref in keys:
            parents[h["key"]] = ("draft", ref)
            if ref in gone and h["key"] not in gone:
                d.problems.append(f"{where}: {ref!r} is dropped by the user's decision on its doubt and is not "
                                  "recorded; drop this entry too, or hang it elsewhere")
        elif _ID.match(ref) or LABEL_RE.match(ref):
            try:
                hid = labels.resolve(tx, ref).split("@")[0]
                tx.require(hid, "Hypothesis")
                parents[h["key"]] = ("record", hid)
            except RLError as exc:
                d.problems.append(f"{where}: {exc.message}")
        else:
            d.problems.append(f"{where}: {ref!r} is neither another entry's key nor a recorded hypothesis (H-0003 or "
                              "H1.2)")
    for key in parents:  # a cycle among the entries
        seen, cur = {key}, parents.get(key)
        while cur and cur[0] == "draft":
            if cur[1] in seen:
                d.problems.append(f"hypothesis {key!r}.parent: the parents of the entries go round in a circle")
                break
            seen.add(cur[1])
            cur = parents.get(cur[1])
    return parents


def _ordered(d: Draft, parents: dict) -> list[dict]:
    """The entries recorded (not those the user dropped), parents before their children, otherwise in the draft's
    order (labels count up the same way)."""
    done: set[str] = set()
    out: list[dict] = []
    kept = [h for h in d.hypotheses if not dropped(h)]
    while len(out) < len(kept):
        for h in kept:
            p = parents.get(h["key"])
            if h["key"] not in done and (not p or p[0] == "record" or p[1] in done):
                out.append(h)
                done.add(h["key"])
    return out


def tiers_for(project: Project) -> tuple[dict[str, str], str]:
    """The tiers' ceilings the draft is checked against: the constraints draft's, else docs/constraints.md's."""
    cons = constraints_draft(project)
    if cons.is_file():
        return tier_table(cons.read_bytes().decode("utf-8", errors="replace")), f"{DRAFT_DIR}/{CONSTRAINTS_FILE}"
    return constraint_tiers(project), project.rel(project.constraints_path)


def tier_warnings(project: Project, d: Draft) -> None:
    """A tier the constraints give no ceiling for (2.4): a warning, recorded all the same."""
    table, where = tiers_for(project)
    for h in d.hypotheses:
        if h.get("tier") in ("low", "mid", "high") and h["tier"] not in table and not dropped(h):
            d.warnings.append(f"hypothesis {h['key']!r}.tier: {where} gives no ceiling for {h['tier']} (a line "
                              f"'- {h['tier']}: <ceiling>' in its Resource ceiling section)")


def running_route_warnings(tx: Tx, d: Draft, parents: dict) -> None:
    """A stage of the draft that hangs under a route being tested is that route's scientist's (design 2026-12-07, 4.3):
    recording it tells the scientist nothing, so the check names the scientist. A warning; the draft is recorded all the
    same. The route a stage belongs to is the recorded node its chain of stage entries ends at; a chain that ends in a
    route of the draft is a new route, whose scientist there is none yet."""
    from .evidence_view import route_scientists
    from .research import route_of
    by_key = {h["key"]: h for h in d.hypotheses}
    for h in d.hypotheses:
        if h.get("kind") != "stage" or dropped(h):
            continue
        cur, seen = parents.get(h["key"]), set()
        while cur and cur[0] == "draft" and cur[1] not in seen:
            seen.add(cur[1])
            above = by_key.get(cur[1])
            cur = parents.get(cur[1]) if above and above.get("kind") == "stage" else None
        if not cur or cur[0] != "record":
            continue
        route = route_of(tx, cur[1])
        who = route_scientists(tx, [route]) if route else {}
        if who:
            name = ", ".join(who)
            d.warnings.append(
                f"hypothesis {h['key']!r}: a stage of route {route}, which {name} is testing. A stage of a route being "
                f"tested is its scientist's: recording it here tells {name} nothing. Pass the user's words on (rl "
                f"question --to {next(iter(who))} --on {route} --text \"the user: ..\") and leave the entry out; "
                "recorded as it is if you keep it")


def entry_line(h: dict) -> str:
    """One line per entry for the user (3): key, kind, title, tier, cost, parent; and the doubt's decision. A stage has
    no tier: the route's budget covers it."""
    doubt = h.get("doubt") or {}
    decision = doubt.get("decision") or {}
    tier = "" if h.get("kind") == "stage" else f" · tier {h.get('tier') or 'undecided'}"
    return (f"{h['key']} · {h.get('kind') or '?'} · {h.get('title') or '?'}{tier}"
            f" · cost {h.get('cost') or '-'}" + (f" · parent {h['parent']}" if h.get("parent") else "")
            + (f" · {doubt.get('lack')} doubt" + (f", decided: {decision.get('choice')}" if decision else
                                                   ", undecided") if doubt else ""))


def outline(d: Draft) -> list[tuple[int, dict]]:
    """The entries for the check's lines, each with its depth: the draft's order, but every stage right under the entry
    it hangs under (its route, or the stage before it)."""
    keys = {h["key"] for h in d.hypotheses}
    under: dict[str, list[dict]] = {}
    for h in d.hypotheses:
        if h.get("kind") == "stage" and h.get("parent") in keys:
            under.setdefault(h["parent"], []).append(h)
    out: list[tuple[int, dict]] = []
    shown: set[int] = set()  # each entry once: a key used twice (a copied entry that kept its key) would go round

    def put(h: dict, depth: int) -> None:
        if id(h) in shown:
            return
        shown.add(id(h))
        out.append((depth, h))
        for k in under.get(h["key"], []):
            put(k, depth + 1)
    for h in d.hypotheses:
        if not (h.get("kind") == "stage" and h.get("parent") in keys):
            put(h, 0)
    return out + [(0, h) for h in d.hypotheses if id(h) not in shown]  # stages that go round in a circle: still drawn


def check(store: Store) -> dict:
    """Check the draft's format and the parents it names; records nothing (7.2)."""
    rel = f"{DRAFT_DIR}/{DRAFT_FILE}"
    if not has_draft(store.project):
        raise RLError("NOT_FOUND", f"no draft at {rel}: rl tree prompt says how to write one")
    d = read(store.project)
    with store.read() as tx:
        if owner := consumed_draft(tx, digest_bytes(d.data)):
            return {"id": owner, "summary": f"retained draft completed by route {owner}"}
        if d.parsed:
            running_route_warnings(tx, d, resolve(tx, d))
    if d.parsed:
        tier_warnings(store.project, d)
    cons = constraints_draft(store.project)
    if not cons.is_file() and not store.project.constraints_path.is_file():
        d.problems.append(f"no {DRAFT_DIR}/{CONSTRAINTS_FILE}, and the project has no docs/constraints.md yet: draft "
                          "the constraints as rl tree prompt says")
    elif cons.is_file():
        try:
            cons.read_bytes().decode("utf-8")
        except UnicodeDecodeError as exc:
            d.problems.append(f"{DRAFT_DIR}/{CONSTRAINTS_FILE} is not UTF-8 ({exc})")
    if d.problems:
        raise RLError("INVALID", d.problem_text(rel) + ("\nwarnings:\n" + "\n".join(f"- {w}" for w in d.warnings)
                                                        if d.warnings else ""))
    doubts = sum(1 for h in d.hypotheses if h.get("doubt"))
    gone = [h["key"] for h in d.hypotheses if dropped(h)]
    stages = sum(1 for h in d.hypotheses if h.get("kind") == "stage")
    return {"draft": rel, "warnings": d.warnings,
            "summary": f"{rel}: no problems. {len(d.hypotheses)} hypotheses ({doubts} with a doubt"
                       + (f", {len(gone)} dropped by the user's decision: {', '.join(gone)}" if gone else "")
                       + ")" + (f", {stages} of them stages" if stages else "")
                       + f", {len(d.questions)} questions for the user"
                       + (f"; constraints draft {DRAFT_DIR}/{CONSTRAINTS_FILE}" if cons.is_file() else "")
                       + "\n" + "\n".join(f"  {'  ' * depth}{entry_line(h)}" for depth, h in outline(d)),
            "next": ["go through it with the user as rl tree prompt says (rl view draws it)"]}


# -- recording ------------------------------------------------------------------------------------------------


def _cleanup(project: Project, digest: str, cons: bytes | None, warnings: list[str]) -> None:
    """Delete the draft files that were recorded, and only those (design 12-01, G2): a tree or constraints draft
    written again meanwhile stays, a constraints draft that appeared stays, and so does every other file in
    research/tree-draft/ (the builder's notes, anything not recorded). The directory goes when nothing is left.
    A file is first moved out of the way, then compared, then deleted: what the builder writes after the move is a new
    file at the old name, which nothing here deletes; and one that was not the recorded one goes back, or stays where it
    was put when something was written at its name meanwhile."""
    recorded = ((draft_path(project), lambda data: digest_bytes(data) == digest),
                (constraints_draft(project), lambda data: cons is not None and data == cons))
    try:
        for path, same in recorded:
            aside = path.with_name(f".{path.name}.recorded-{os.getpid()}")
            try:
                os.rename(path, aside)
            except (FileNotFoundError, IsADirectoryError):
                continue
            if same(aside.read_bytes()):
                aside.unlink()
                continue
            try:
                os.link(aside, path)  # back where it was, onto nothing
            except FileExistsError:  # something was written there meanwhile: that is the newer, and this stays beside it
                warnings.append(f"{DRAFT_DIR}/{path.name} was written again while it was cleaned up: the older one that "
                                f"was not recorded is kept as {DRAFT_DIR}/{aside.name}")
                continue
            aside.unlink()
            warnings.append(f"{DRAFT_DIR}/{path.name} is not the one recorded: it is left for you")
        try:
            draft_dir(project).rmdir()
        except FileNotFoundError:
            pass
        except OSError as exc:
            if exc.errno != errno.ENOTEMPTY:
                raise
    except OSError as exc:
        warnings.append(f"the draft could not be deleted ({exc}); delete {DRAFT_DIR}/ yourself: it is recorded")


def _publish(project: Project, data: bytes) -> None:
    """docs/constraints.md from the approved constraints, written whole, inside the transaction that records them
    (under the write lock, before the commit): whoever sees the recorded tree, a task made after it included, sees
    these constraints, and recordings one after the other publish in that order. A failed write records nothing."""
    try:
        atomic_write(project.constraints_path, data, shared=True)
    except OSError as exc:
        raise RLError("CONFLICT", f"docs/constraints.md could not be written ({exc}): nothing was recorded; run rl "
                                  "tree record again") from exc


def approved_ask(ask: dict) -> bool:
    return (ask.get("state") == "answered" and ask.get("answered_by") == "user"
            and ask.get("choice") == "approve")


def approval_for(tx: Tx, hyp: dict, asks: list[dict]) -> tuple[str | None, dict | None]:
    """(the route decision a hypothesis is under, the user's approval of its current revision or None). A route decision
    with an approved ask that decides the hypothesis at some revision puts it under that approval, whatever its origin
    (a scientist's proposal approved later counts); the approval covers the current revision only when that edge carries
    it. A hypothesis no approved route decision decides keeps its origin's route (a tree hypothesis: no approval of this
    revision), or none (a proposal needs no approval)."""
    approvals = {a["decision_id"]: a for a in asks if approved_ask(a) and a.get("decision_id")}
    matched = [(approvals[e["id"]], e["id"], e.get("revision") == hyp["revision"]) for e in tx.inc(hyp["id"], "decides")
               if e["id"] in approvals and tx.require(e["id"], "Decision")["kind"] == "route"]
    if matched:
        ask, route, covers = max(matched, key=lambda m: (m[2], m[0].get("answered_at") or "", m[0]["id"]))
        return route, ask if covers else None
    origin = hyp.get("origin")
    d = tx.get(origin) if origin and origin.startswith("D-") else None
    return (origin, None) if d and d["kind"] == "route" else (None, None)


# -- the schedule table -----------------------------------------------------------------------------------------


@dataclass
class Row:
    """A route in the schedule table (design 2026-12-07, 3.2): what it is and the first thing that holds it back.
    kind: task, deferred, paused, doubt, approval, candidate, tier, ceiling, parent or ready."""
    id: str
    label: str
    title: str
    tier: str
    kind: str
    text: str
    task: str = ""  # the hypothesis task on it, when there is one
    premises: str = ""  # the parent and premises that are not supported, with their states (also in the text)
    budget: bool = False  # its tier has a ceiling in docs/constraints.md: rl task create can take the envelope from it

    @property
    def ready(self) -> bool:
        return self.kind == "ready"

    def line(self, at: str = "", width: int | None = None) -> str:
        """The row as a line; at is the revision an approval covers ("@2"): it follows the id. width: the title cut to
        that many characters (with a mark), for a pack that has little room."""
        title = self.title if width is None or len(self.title) <= width else self.title[:width].rstrip() + "…"
        return f"{self.label} {self.id}{at} {title} · tier {self.tier} · {self.text}"


def schedule_rows(tx: Tx, project: Project) -> list[Row]:
    """One row per route not tested and not retired, in label order; stages are their scientist's and have none. The
    state is the first of these that holds: a hypothesis task is open; deferred or paused; a candidate with a doubt
    the user has not decided; a revision the user's approval does not cover (so no such revision is ever suggested as a
    candidate); a candidate; a tier not given; a tier with no ceiling in docs/constraints.md (it needs --envelope); a
    parent not supported (information only: the coordinator may schedule it all the same); else it can start now,
    which means rl task create works as given. Whatever the state, the row also names the parent and the premises
    (assumes) that are not supported, with their states, and the route decisions that decide its current revision
    (with or without a user's approval bound to them): the scientific preconditions the coordinator schedules by
    (review point 1, finding 3). Pure: it reads the records and
    decides nothing (nothing here is a to-do item: the table is shown where the coordinator schedules)."""
    from .research import STAGE, last_final, open_stages, parent_of, stages_of
    from .schema import TASK_DONE
    from .usage_view import task_usage_short
    tiers, asks = constraint_tiers(project), tx.all("Ask")
    open_tasks: dict[str, list[dict]] = {}
    for t in tx.all("Task", kind="hypothesis"):
        if t["state"] not in TASK_DONE:
            for e in tx.out(t["id"], "targets"):
                open_tasks.setdefault(e["id"], []).append(t)
    rows = []
    for h in labels.ordered(tx.all("Hypothesis")):
        if h["evidence_status"] != "untested" or h["disposition"] == "retired" or h.get("kind") == STAGE:
            continue
        hid, tier = h["id"], h.get("tier") or "undecided"
        flag = h.get("flag")
        parent = parent_of(tx, hid)
        parent_status = tx.require(parent)["evidence_status"] if parent else "supported"
        route, approval = approval_for(tx, h, asks)
        if hid in open_tasks:
            t = open_tasks[hid][0]
            stages = open_stages(tx, hid)
            decided = sum(1 for _, k in stages_of(tx, hid) if k["evidence_status"] != "untested")
            now = [k for k in stages if parent_of(tx, k["id"]) not in {x["id"] for x in stages}]
            kind, text = "task", (f"{t['id']} {t['state']} P{t.get('priority')}, used {task_usage_short(tx, t)}"
                                  + (f" · stages: {', '.join(k['label'] for k in now[:3])} now, {decided} decided"
                                     if now or decided else "") + (f" · {t['reason'][:100]}" if t.get("reason") else ""))
        elif h.get("defer_reason"):
            kind, text = "deferred", f"not now: {h['defer_reason']}"
        elif h["disposition"] == "paused":
            stop = last_final(tx, hid, ("stop",), lambda d: d.get("disposition_set") == "paused")  # the last one
            kind, text = "paused", "paused" + (f" by {stop['id']}: {stop['rationale'][:80]}" if stop else "")
        elif h["disposition"] == "candidate" and flag and not flag.get("settled"):
            kind, text = "doubt", (f"a {flag.get('lack')} doubt the user decides: rl hypothesis keep|drop {hid} "
                                   "--answer \"<their words>\"")
        elif route and not approval:
            kind, text = "approval", f"revision {h['revision']} is not covered by the user's approval (route {route})"
        elif h["disposition"] == "candidate":
            kind, text = "candidate", f"a candidate: schedule it, or rl hypothesis defer {hid} --reason .."
        elif tier == "undecided":
            kind, text = "tier", f"tier undecided: ask the user for one before it starts (rl hypothesis revise {hid} --tier ..)"
        elif tier not in tiers:  # named, and no ceiling to take the envelope from
            kind, text = "ceiling", (f"tier {tier} has no ceiling in docs/constraints.md: give --envelope (within the "
                                     "project total it is yours to give, otherwise the user's)")
        elif parent_status != "supported":
            kind, text = "parent", f"parent {parent} is {parent_status}, not supported (information only)"
        else:
            kind, text = "ready", "can start now" + (f" · {route}, {approval['id']} covers {hid}@{h['revision']}"
                                                      if route else "")
        premises = [f"parent {parent} {_standing(tx, parent)}"] if parent and parent_status != "supported" \
            and kind != "parent" else []
        premises += [f"assumes {e['id']} {_standing(tx, e['id'])}" for e in tx.out(hid, "assumes")
                     if tx.require(e["id"])["evidence_status"] != "supported"]
        named = route if kind in ("ready", "approval") else None  # (the state's text names it already)
        covering = [e["id"] for e in tx.inc(hid, "decides") if e.get("revision") == h["revision"] and e["id"] != named
                    and tx.require(e["id"], "Decision")["kind"] == "route"]
        text += (" · " + "; ".join(premises) if premises else "") + (
            f" · route decision{'s' if len(covering) > 1 else ''} {', '.join(covering)}: rl show {covering[0]}"
            if covering else "")
        shown = f"{tier} ({tiers[tier]})" if tier in tiers else tier
        rows.append(Row(hid, h.get("label") or hid, h["title"], shown, kind, text,
                        open_tasks[hid][0]["id"] if kind == "task" else "", "; ".join(premises), tier in tiers))
    return rows


def _standing(tx: Tx, hid: str) -> str:
    """Where a hypothesis stands, short: its evidence state, or its disposition while nothing is concluded."""
    h = tx.require(hid, "Hypothesis")
    if h["evidence_status"] != "untested":
        return h["evidence_status"]
    return "untested" if h["disposition"] == "active" else h["disposition"]


def schedule_counts(kinds: list[str]) -> str:
    """"10 can start now, 2 wait on a parent": the rows' states (and, for an approval's receipt, what became of the rest
    of what it covered), for a line."""
    names = {"task": "have a task", "deferred": "deferred", "paused": "paused", "doubt": "wait on a doubt",
             "approval": "wait on approval", "candidate": "candidates", "tier": "need a tier",
             "ceiling": "have a tier with no ceiling", "parent": "under a parent not supported", "ready": "can start now", "decided": "decided",
             "retired": "retired", "changed": "changed since"}
    return ", ".join(f"{n} {names[k]}" for k in names if (n := kinds.count(k)))


def repository_due(tx: Tx, config: dict) -> bool:
    """The coordinator still makes the project's GitHub repository once the user has approved the tree (rl compute
    repo, design 2026-12-01, 18.17): compute.repository is github-private, no compute.repository event says that it was
    made or tried, whatever came of it, no hypothesis task has been made yet, and the user approved a recorded tree
    (a tree recorded without their approval pushes nothing: review point 1, finding 6)."""
    from .project import compute_repository
    if compute_repository(config) != "github-private" or tx.all("Event", type="compute.repository") \
            or tx.all("Task", kind="hypothesis"):
        return False
    recorded = {e["entity_id"] for e in tx.events("tree.recorded")}
    return any(approved_ask(a) and a.get("decision_id") in recorded for a in tx.all("Ask"))


def _builder_instance(tx: Tx, actor: Actor) -> dict | None:
    from .sessions import open_record, tree_is_closing
    if actor.name != TREE_BUILDER:
        return None
    row = open_record(tx, TREE_BUILDER)
    if not row or tree_is_closing(tx.project, row):
        return None
    sid = os.environ.get(ENV_SESSION_INSTANCE)
    pane = os.environ.get("HERDR_PANE_ID")
    if sid:
        return row if row["id"] == sid else None
    return row if pane and pane == row.get("herdr_pane") else None


def _handoff(tx: Tx, route: str, approval: str | None, req: dict | None, constraints: str | None,
             builder: dict | None) -> dict:
    binding = {"approval": approval, "request": (req or {}).get("n"), "constraints": constraints,
               "session": (builder or {}).get("id")}
    tx.update(route, {"tree_handoff": binding})
    tx.event("tree.bound", route, f"approval {approval or '-'}, request {binding['request'] or '-'}, "
                                     f"session {binding['session'] or '-'}")
    return binding


def _result_for_handoff(dec: str, binding: dict, duplicate: bool = False) -> dict:
    rq, req, cons = binding.get("approval"), binding.get("request"), binding.get("constraints")
    text = f"tree route {dec}" + (f", request {req}" if req else "") + (f", approval {rq}" if rq else "")
    text += f", constraints {cons}" if cons else ""
    if duplicate:
        text += "; recorded already"
    if sid := binding.get("session"):
        text += f", tree builder session {sid}"
    if binding.get("received"):
        text += "; coordinator received it"
    elif rq:
        text += f"; coordinator receives it with rl tree receive {dec}"
    return {"id": dec, "approval": rq, "request": req, "constraints": cons,
            "session": binding.get("session"), "duplicate": duplicate, "summary": text,
            "wake": ["coordinator"] if rq and not binding.get("received") else []}


def _completion_result(tx: Tx, route: str, binding: dict, duplicate: bool = False) -> dict:
    out = _result_for_handoff(route, binding, duplicate)
    revisions = {e["id"]: e["revision"] for e in tx.out(route, "decides")}
    out["revisions"] = revisions
    out["summary"] += "\nrevisions: " + ", ".join(f"{hid}@{revision}" for hid, revision in revisions.items())
    return out


def complete(store: Store, actor: Actor | None, request: int, route: str, approval: str, constraints: str) -> dict:
    """Attach an existing revised route and the user's recorded approval to a specific tree request."""
    actor = need(actor, "tree", "coordinator", what="completing the hypothesis tree")
    with store.write() as tx:
        rs = requests(tx)
        req = next((r for r in rs if r["n"] == request), None)
        if req is None:
            raise RLError("NOT_FOUND", f"tree request {request} does not exist")
        expected = {"approval": approval, "constraints": constraints, "request": request}
        if req.get("state") == "recorded":
            old = tx.require(req["recorded"], "Decision")
            binding = old.get("tree_handoff") or {}
            if req.get("completed") and old["id"] == route and all(binding.get(k) == v for k, v in expected.items()):
                return _completion_result(tx, route, binding, duplicate=True)
            raise RLError("CONFLICT", f"tree request {request} already recorded as {old['id']} "
                                      f"(approval {binding.get('approval') or '-'}, "
                                      f"constraints {binding.get('constraints') or '-'})")
        if (pending_request(tx) or {}).get("n") != request:
            raise RLError("CONFLICT", f"tree request {request} is no longer current")
        decision = tx.require(route, "Decision")
        if decision["kind"] != "route" or decision["state"] != "final":
            raise RLError("INVALID", f"{route} must be a final route decision")
        if decision.get("tree_handoff") or any(r.get("recorded") == route for r in rs):
            raise RLError("CONFLICT", f"{route} already belongs to a tree registration")
        targets = tx.out(route, "decides")
        if not targets or any(e["label"] != "Hypothesis" or e.get("revision") is None for e in targets):
            raise RLError("INVALID", f"{route} must decide specific hypothesis revisions")
        ask = tx.require(approval, "Ask")
        if not approved_ask(ask):
            raise RLError("INVALID", f"{approval} must record a user answer choosing approve")
        if ask.get("decision_id") and ask["decision_id"] != route:
            raise RLError("CONFLICT", f"{approval} approves {ask['decision_id']}, not {route}")
        for other in tx.all("Decision"):
            if (other.get("tree_handoff") or {}).get("approval") == approval:
                raise RLError("CONFLICT", f"{approval} already belongs to {other['id']}")
        rev = documents.resolve(tx, constraints)
        doc = tx.require(rev["document_id"], "Document")
        if rev["id"] != constraints or doc["doc_type"] != "constraints":
            raise RLError("INVALID", f"{constraints} must name a specific constraints document revision")
        if doc["owner"] not in (documents.PROJECT, route, ask.get("task_id")):
            raise RLError("CONFLICT", f"{constraints} belongs to {doc['owner']}, not this route or its approval")
        digest = draft_digest(store.project)
        if recorded_draft(tx, digest):
            digest = None  # the old draft retains its prior owner; this revision has no new draft file
        builder = _builder_instance(tx, actor)
        req.update(state="recorded", recorded=route, recorded_at=now_utc(), completed=True, completed_draft=digest)
        _save(tx, rs)
        binding = _handoff(tx, route, approval, req, constraints, builder)
        tx.update(approval, {"decision_id": route})
        tx.event("tree.completed", route, f"request {request}, approval {approval}, constraints {constraints}; "
                 + ", ".join(f"{e['id']}@{e['revision']}" for e in targets))
        return _completion_result(tx, route, binding)


def closing_handoff(tx: Tx, session: dict) -> dict | None:
    """Only the latest bound approval can close its own session, once its request and any successor have settled."""
    if pending_request(tx):
        return None
    bound = [d for d in tx.all("Decision") if (d.get("tree_handoff") or {}).get("session") == session["id"]]
    if not bound:
        return None
    ids = {d["id"]: d for d in bound}
    event = next((e for e in reversed(tx.events("tree.bound")) if e["entity_id"] in ids), None)
    if event is None:
        return None
    decision = ids[event["entity_id"]]
    binding = decision["tree_handoff"]
    req = current_request(tx)
    if binding.get("request") is not None and ((req or {}).get("n") != binding["request"]
                                                or req.get("recorded") != decision["id"]):
        return None
    if req and req.get("opened_seq", 0) > event["seq"]:
        return None
    return decision if binding.get("received") else None


def receive(store: Store, actor: Actor | None, route: str) -> dict:
    from . import sessions
    actor = need(actor, "coordinator", what="receiving a tree approval")
    with store.write() as tx:
        decision = tx.require(route, "Decision")
        binding = decision.get("tree_handoff")
        if not binding:  # historical registrations are explicitly receivable, with no instance inferred
            if not tx.events("tree.recorded", route) and not any(r.get("recorded") == route for r in requests(tx)):
                raise RLError("INVALID", f"{route} has no recorded tree approval")
            ask = next((a for a in tx.all("Ask", decision_id=route) if approved_ask(a)), None)
            if ask is None:
                raise RLError("INVALID", f"{route} has no recorded tree approval")
            binding = {"approval": ask["id"]}
        if not binding.get("approval"):
            raise RLError("INVALID", f"{route} has no recorded tree approval")
        if actor.name != "coordinator":
            if not any(e.get("actor") == actor.name for e in tx.events("tree.approval_seen", route)):
                tx.event("tree.approval_seen", route, f"saw approval {binding['approval']}")
            return {"id": route, "approval": binding["approval"],
                    "summary": f"{actor.name} saw approval {binding['approval']} for {route}. "
                               f"The coordinator can take over with rl tree receive {route}."}
        duplicate = bool(binding.get("received"))
        if not duplicate:
            binding = {**binding, "received": now_utc()}
            tx.update(route, {"tree_handoff": binding})
            tx.event("tree.received", route, f"received approval {binding['approval']}")
    out = _result_for_handoff(route, binding, duplicate)
    with store.read() as tx:
        out["summary"] += "\n" + "\n".join(received_schedule(tx, store.project, route))
    if sid := binding.get("session"):
        try:
            out["summary"] += "\n" + sessions.close(store, TREE_BUILDER, f"{route} received",
                                                        expect=sid, tree_route=route)
        except (OSError, RLError) as exc:
            out["warnings"] = [f"{TREE_BUILDER}: could not close ({exc}); retry rl tree receive {route}"]
    return out


def received_schedule(tx: Tx, project: Project, route: str) -> list[str]:
    """What an approval covered, each hypothesis as H@revision with where it stands now: its row of the schedule
    table; decided; revised since, so no longer covered; or, for a stage of a route this approval does not cover, its
    route and its state now. Then the routes and the stages counted apart, the routes by where they stand, the command
    to schedule them when one of them can be scheduled now, and whether rl compute repo is still due: the coordinator
    schedules from this (it is no to-do item; design 2026-12-07, 3.2). The stages of a covered route are counted, not
    listed."""
    from .research import STAGE, route_of
    table = {r.id: r for r in schedule_rows(tx, project)}
    edges = [(tx.require(e["id"], "Hypothesis"), e.get("revision")) for e in tx.out(route, "decides")
             if e["label"] == "Hypothesis"]
    covered = {h["id"] for h, _ in edges}
    kinds, lines, stages = [], [], 0
    for h, rev in edges:
        at = f"@{rev}" if rev is not None else ""
        if h.get("kind") == STAGE:  # a stage needs no approval of its own
            stages += 1
            top = route_of(tx, h["id"])
            if top not in covered:
                state = h["evidence_status"] if h["evidence_status"] != "untested" else h["disposition"]
                lines.append(f"  {h.get('label') or h['id']} {h['id']}{at} {h['title']} · a stage of route "
                             f"{top or '(none above it)'} · now at @{h['revision']}, {state}")
            continue
        if rev is not None and rev != h["revision"]:
            kind, where = "changed", f"now at @{h['revision']}, not covered by this approval"
        elif h["id"] in table:
            kinds.append(table[h["id"]].kind)
            lines.append(f"  {table[h['id']].line(at)}")
            continue
        elif h["evidence_status"] != "untested":
            kind, where = "decided", f"decided: {h['evidence_status']}"
        else:
            kind, where = "retired", h["disposition"]
        kinds.append(kind)
        lines.append(f"  {h.get('label') or h['id']} {h['id']}{at} {h['title']} · {where}")
    out = [f"routes {route} covers: {len(kinds)}" + (f" ({schedule_counts(kinds)})" if kinds else " (no route)")
           + (f"; {stages} stage(s)" if stages else "")]
    listed = [table[h["id"]] for h, rev in edges if h["id"] in table and h.get("kind") != STAGE
              and (rev is None or rev == h["revision"])
              and table[h["id"]].kind in ("ready", "candidate", "tier", "ceiling", "parent")]
    lacking = [r for r in listed if r.kind in ("tier", "ceiling") or not r.budget]  # rl task create cannot take an envelope
    if lacking:  # what is missing first
        out.append(f"{', '.join(r.id for r in lacking)}: no tier with a ceiling in docs/constraints.md yet. The user gives "
                   "one (rl hypothesis revise H-x --tier low|mid|high --reason \"<their words>\"), or you schedule it "
                   "with an explicit envelope (rl task create ... --envelope \"about 4 MIG·h\")")
    if any(r.budget and r.kind in ("ready", "candidate", "parent") for r in listed):  # as given, rl task create works
        out.append("you schedule them: rl task create --kind hypothesis --targets H-x --priority N --reason ..; "
                   "rl task release T-x")
    out += lines
    if repository_due(tx, project.config):
        out.append("rl compute repo is not done yet: run it once, before the first task (a warning from it is the "
                   "user's to handle; the research does not wait for it)")
    return out


def record(store: Store, actor: Actor | None, approval: str | None = None) -> dict:
    """Record the approved draft in one transaction (7.2 step 4), close the tree request and tell the coordinator,
    then delete the draft. The exact draft, its questions for the user too, is sealed as the route decision's
    document; its digest names it, so the same draft is recorded once, however often (or by how many at once) rl tree
    record runs on it."""
    fl = Flags(actor.name if actor else "?")
    need(actor, "tree", "coordinator", what="recording the hypothesis tree", flags=fl)
    project = store.project
    rel = f"{DRAFT_DIR}/{DRAFT_FILE}"
    words = (approval or "").strip()
    with store.read() as tx:
        request = current_request(tx)
        builder = _builder_instance(tx, actor)
    d = read(project)
    if not d.data and not has_draft(project):
        if words and (request or {}).get("state") not in ("asked", "open"):
            with store.read() as tx:
                for decision in reversed(tx.all("Decision")):
                    binding = decision.get("tree_handoff") or {}
                    if decision["author"] != actor.name or not binding.get("approval"):
                        continue
                    ask = tx.require(binding["approval"], "Ask")
                    if ask.get("answer") == words and (not request or request.get("recorded") == decision["id"]):
                        return _result_for_handoff(decision["id"], binding, duplicate=True)
                    break
        raise RLError("NOT_FOUND", f"no draft at {rel}: the tree builder writes it (rl tree prompt)")
    digest = digest_bytes(d.data)
    with store.read() as tx:
        if consumed := consumed_draft(tx, digest):
            dec = tx.require(consumed, "Decision")
            return _result_for_handoff(consumed, dec["tree_handoff"], duplicate=True)
    if d.problems:
        raise RLError("INVALID", d.problem_text(rel))
    tier_warnings(project, d)
    try:
        sealed = documents.prepare(project, draft_path(project), "rationale")
    except RLError as exc:
        if exc.code != "NOT_FOUND":
            raise
        sealed = None
    if not sealed or sealed.digest != digest:
        with store.read() as tx:
            if consumed := consumed_draft(tx, digest):
                return _result_for_handoff(consumed, tx.require(consumed)["tree_handoff"], duplicate=True)
        raise RLError("CONFLICT", f"{rel} changed while it was read: nothing was recorded; run rl tree record again")
    sealed = replace(sealed, source_path=f"{rel}@{short(digest, 16)}")  # one document per draft text
    cons_path, cons_sealed, cons_data = constraints_draft(project), None, None
    if cons_path.is_file():  # approved with the tree: sealed with its route decision, then docs/constraints.md
        cons_data = cons_path.read_bytes()
        try:
            cons_data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RLError("INVALID", f"{DRAFT_DIR}/{CONSTRAINTS_FILE} is not UTF-8 ({exc}): nothing was recorded")
        cons_sealed = documents.prepare(project, cons_path, "constraints")
        if cons_sealed.digest != digest_bytes(cons_data):  # what is sealed is what is published
            raise RLError("CONFLICT", f"{DRAFT_DIR}/{CONSTRAINTS_FILE} changed while it was read: nothing was "
                                      "recorded; run rl tree record again")
        cons_sealed = replace(cons_sealed, source_path=f"{DRAFT_DIR}/{CONSTRAINTS_FILE}@{short(cons_sealed.digest, 16)}")
    hfl = Flags(actor.name)
    if not words:
        text = "the tree was recorded without the user's approval (rl tree record --approval \"<their words>\")"
        fl.add("unapproved", text)
        hfl.add("unapproved", text)
    made, doubted, competing, undecided = [], [], [], []
    gone = [h for h in d.hypotheses if dropped(h)]
    with store.write() as tx:
        if consumed := consumed_draft(tx, digest):
            dec = tx.require(consumed, "Decision")
            return _result_for_handoff(consumed, dec["tree_handoff"], duplicate=True)
        latest = current_request(tx)
        req = latest if latest and latest["state"] in ("asked", "open") else None
        before = tx.all("Document", path=sealed.source_path)
        if before and not req and (latest is None or latest.get("recorded") == before[0]["owner"]):
            dec = tx.require(before[0]["owner"], "Decision")
            warnings = []
            if cons_data is not None and (not project.constraints_path.is_file()
                                          or project.constraints_path.read_bytes() != cons_data):
                warnings.append(f"{DRAFT_DIR}/{CONSTRAINTS_FILE} differs from the recorded constraints; "
                                "the draft was not recorded and was kept")
            else:
                _cleanup(project, digest, cons_data, warnings)
            return {**_result_for_handoff(dec["id"], dec.get("tree_handoff") or {}, duplicate=True),
                    "warnings": warnings}
        identity = ("n", "state", "recorded")
        if any((latest or {}).get(k) != (request or {}).get(k) for k in identity) or draft_digest(project) != digest:
            raise RLError("CONFLICT", f"tree request or {rel} changed while recording; reread the current draft")
        if before:
            raise RLError("CONFLICT", f"this draft already belongs to route {before[0]['owner']}")
        if builder and (_builder_instance(tx, actor) or {}).get("id") != builder["id"]:
            raise RLError("CONFLICT", "the tree builder session changed while recording")
        if cons_data is not None and (not cons_path.is_file() or cons_path.read_bytes() != cons_data):
            raise RLError("CONFLICT", f"{cons_path} changed while recording")
        parents = resolve(tx, d)
        if d.problems:
            raise RLError("INVALID", d.problem_text(rel))
        now = now_utc()
        dec = tx.next_id("Decision")
        tx.create("Decision", {"id": dec, "kind": "route", "state": "final", "rationale": d.why, "task_id": None,
                               "author": actor.name, "final_at": now})
        tx.update(dec, {"rationale_ref": documents.register(tx, sealed, dec)})  # the exact draft, questions too
        cons_ref = documents.register(tx, cons_sealed, dec) if cons_sealed else None
        ids: dict[str, str] = {}
        for h in _ordered(d, parents):
            p = parents.get(h["key"])
            pid = (ids[p[1]] if p[0] == "draft" else p[1]) if p else None
            label = labels.for_hypothesis(tx, [pid] if pid else [], pid)
            hid = tx.next_id("Hypothesis")
            doubt = h.get("doubt")
            # a competing explanation starts as a candidate, and so does one with a doubt until the user decides;
            # a doubt the user decided in the draft is recorded settled, with their choice and words (2.5)
            active = starts_active(h)
            flag = None
            if doubt:
                decision = doubt.get("decision")
                flag = {k: v for k, v in doubt.items() if k != "decision"} | {"by": actor.name}
                if decision:
                    flag |= {"settled": "keep", "settled_at": now, "decision": decision["choice"],
                             "answer": decision["words"]}
            tx.create("Hypothesis", {"id": hid, "label": label, "title": h["title"], "statement": h["statement"],
                                     "scope": h.get("scope"), "source": h.get("source"), "purpose": h["purpose"],
                                     "evidence_status": "untested", "disposition": "active" if active else "candidate",
                                     "revision": 1, "cost": h.get("cost"), "kind": h["kind"], "origin": dec,
                                     "tier": h.get("tier"), "flag": flag})
            if pid:
                tx.link("derived_from", hid, pid, primary=True)
            tx.link("decides", dec, hid, revision=1)
            hfl.write(tx, hid)
            tx.event("hypothesis.added", hid, f"{label}: {h['title']} (tree {dec})")
            ids[h["key"]] = hid
            made.append((label, hid, h))
            if doubt and not decided(h) and h["kind"] != "stage":  # a stage is active whatever its doubt: no user item
                doubted.append((hid, doubt["lack"]))
            if h["kind"] == "competing":
                competing.append(hid)
            if active and h["kind"] != "stage" and h.get("tier") in (None, "undecided"):  # a stage has no tier
                undecided.append(hid)
        rq = None
        if words:
            rq = tx.next_id("Ask")
            tx.create("Ask", {"id": rq, "kind": "approval", "task_id": None, "decision_id": dec, "state": "answered",
                              "by": actor.name, "stuck": f"approve the hypothesis tree ({len(made)} hypotheses)",
                              "options": "approve | change", "recommend": "approve", "answer": words,
                              "answered_by": "user", "answered_at": now, "forwarded_at": now, "choice": "approve"})
            tx.event("ask.answered", rq, f"by user: {words[:200]}")
        fl.write(tx, dec)
        rs = requests(tx)
        if req:
            rs[-1].update(state="recorded", recorded=dec, recorded_at=now)
            _save(tx, rs)
        binding = _handoff(tx, dec, rq, req, cons_ref, builder)
        tx.event("decision", dec, f"route {', '.join(ids.values())}: {d.why}")
        # counts and references first: the event's summary is cut at 500 characters; the sealed draft has it all
        tx.event("tree.recorded", dec, f"{len(made)} hypotheses"
                                       + (f", constraints {cons_ref}" if cons_ref else "")
                                       + (f", approved ({rq})" if rq else ", not approved")
                                       + (f"; {len(gone)} left out by the user's decision (in full in {dec}'s draft): "
                                          + "; ".join(f"{h['key']} \"{h['doubt']['decision']['words'][:60]}\""
                                                      for h in gone) if gone else ""))
        if cons_data is not None:
            _publish(project, cons_data)
    warnings = list(d.warnings)
    try:
        with store.write(timeout=1) as tx:
            latest = current_request(tx)
            if latest is None or latest.get("recorded") == dec:
                _cleanup(project, digest, cons_data, warnings)
    except RLError as exc:
        warnings.append(f"the tree is recorded; draft cleanup could not finish ({exc.message})")
    if cons_data is None and not project.constraints_path.is_file():
        warnings.append("no constraints draft was recorded and the project has no docs/constraints.md: draft one "
                        "as rl tree prompt says, show it to the user and write it to docs/constraints.md once they "
                        "approve")
    lines = [f"recorded the tree: route decision {dec}" + (f", the user's approval {rq}" if rq else "")]
    for label, hid, h in made:
        state = "active" if starts_active(h) else "candidate"
        doubt = h.get("doubt")
        stage = h["kind"] == "stage"
        lines.append(f"  {'  ' if stage else ''}{label} {hid} [{state}{', competing' if h['kind'] == 'competing' else ''}"
                     + (", stage" if stage else "")
                     + (f", {doubt['lack']} doubt" + (f" decided: {doubt['decision']['choice']}" if decided(h) else "")
                        if doubt else "")
                     + f"] {h['title']}" + ("" if stage else f" · tier {h.get('tier') or 'undecided'}")
                     + (f" · {h['cost']}" if h.get("cost") else ""))
    for h in gone:
        lines.append(f"  not recorded: {h['key']} ({h.get('title')}), dropped by the user's decision on its doubt: "
                     f"{h['doubt']['decision']['words'][:200]}")
    if cons_ref:
        lines.append(f"  constraints {cons_ref}, approved with the tree: "
                     + "written to docs/constraints.md")
    if d.questions:
        lines.append(f"  questions for the user, kept in the draft sealed with {dec}: " + " | ".join(d.questions))
    lines.append(f"the recorded draft files in {DRAFT_DIR}/ are deleted unless a warning says otherwise (other files "
                 f"there stay): what they held is in the records, the draft itself is {dec}'s document")
    nxt = ([f"the coordinator takes over the approval with rl tree receive {dec}: its output lists the routes and what "
            "each waits on"] if rq else ["the coordinator reads the routes in the Schedule section of rl pack"])
    if doubted:
        nxt.append(f"{', '.join(f'{h} ({lack})' for h, lack in doubted)} stay candidates until the user decides on "
                   "the doubt: rl hypothesis keep|drop H-x --answer \"<their words>\"")
    if undecided:
        nxt.append(f"tier undecided: {', '.join(undecided)}; the user gives one before its test starts: rl hypothesis "
                   "revise H-x --tier low|mid|high --reason \"<their words>\"")
    if competing:
        nxt.append(f"competing explanations {', '.join(competing)} are candidates: schedule them when the test of "
                   "the main hypothesis calls for them")
    if not words:
        nxt.append("the user has not approved it (flagged unapproved): show them the tree (rl view) before releasing")
    if actor.role == "tree":
        nxt.insert(0, "tell the user that the tree is recorded; you may end your turn")
    return {**_result_for_handoff(dec, binding), "approval": rq, "hypotheses": [hid for _, hid, _ in made],
            "wake": ["coordinator"], "summary": "\n".join(lines), "warnings": warnings, "next": nxt, "flags": fl.items}


# -- the prompt -----------------------------------------------------------------------------------------------


RULES = """\
## What is a hypothesis

A hypothesis is a judgement about the research question: its outcome is not known in advance, and its answer
changes the route of the research or what the work can claim. A competing explanation of the result the main
hypothesis expects is a hypothesis too (kind: competing): it can be tested side by side with the main one.

Everything else that has to be done to test a hypothesis is work under it. The scientist who gets the hypothesis
plans that work step by step and opens it as tasks when it is at hand; none of it goes into the tree:

- A cheap first test (a pilot, a small run, a feasibility check): the scientist's first step, not a hypothesis,
  unless the plan makes it a stage with its own gate (below).
- Premises and engineering (locking the data, porting a baseline, wiring the method to new data, memory,
  accounting): tasks the scientist opens when the test needs them. Work several hypotheses need is done once, by
  the first that needs it, and reused by the others, unless the plan makes it a preparation stage of its own that
  they share: then it is their root (below).
- Settings that need a run to fix (budget levels, gate thresholds, other hyperparameters): calibration runs on a
  development set under the hypothesis; their results freeze the test.
- Parts of the decision rule (beating each rival separately, a margin, a significance test): the decision rule
  inside the statement.
- Mechanism checks (which step the gain comes from): arms and analyses of the main experiment, reported in the
  verdict's interpretation. If one becomes the question after the verdict, it becomes a new hypothesis then.
- Exploratory variants reported apart from the main decision (another gate, say): one more arm of the main
  experiment.
- Going on to the next scale, when the plan sets no gate for it: the scientist's later step (a stage it adds), or a
  route decision after the verdict.
- Validity checks (was the baseline weakened by the port; recompute it by the paper's protocol): runs under the
  hypothesis whose evidence bounds the verdict's scope.
- "The implementation is correct" is not a hypothesis, except as the root of shared preparation (below).

The tree grows with the results: a new hypothesis comes when a verdict raises a new question. Do not turn the
document's sections into hypotheses ahead of time; most sections of a plan are steps of one test. A plan usually
gives one main hypothesis, sometimes a few independent ones, and perhaps a competing explanation or two. Example:
a plan claiming "method M beats baselines A and B under the shared conditions C", with sections on data,
baselines, memory, budget levels, a gate and ablations, has one hypothesis, "M beats both A and B under C" with the
plan's decision rule; the rest are tasks under it. Splitting it into sixteen hypotheses would hand each piece to a
different scientist and leave nobody owning the test of the claim.

## Routes and stages

A route is one hypothesis with its whole test: one scientist, one budget. When the plan divides a direction into
stages, each with its own go/no-go gate, and the stages answer different questions (whether the mechanism exists at
all, whether it pays off, whether it carries over to scale), e.g. P0 CPU mechanism -> P1 one-GPU small model -> P2
several seeds -> P3 scale confirmation, write:
- one route entry (kind: main) for the direction: its statement is the claim the whole direction is to prove, with
  the plan's decision rule; its source the direction's section;
- its stages as entries of kind: stage: each stage's parent is the route or the stage it follows, its statement is
  the stage's gate (what counts as passed, what as failed), its source the stage's section, its `cost` an estimate.
The unit of a stage is a gate, not a section of the document; what is inside it (data, baselines, tuning, ablations,
calibration, validity checks) stays work under the route. A plan that gives no gates, or only says "small first,
then large", gets the route alone: do not split it. Its scientist plans the test from cheap to costly and adds,
branches and retires the stages itself while testing; the coordinator schedules routes only. Tiers and doubts go on
routes: a stage takes no tier (the route's budget covers all its stages), and a doubt on a stage is kept as written
(the stage stays active; the user is asked only about routes).

A stage of a route that is being tested now is its scientist's, not the draft's: do not write it. When the user asks
for one, pass their words to that scientist (rl question --to scientist-Hx --on H-x --text "the user: .."; rl tree
check names the scientist when a draft holds such a stage). A stage under a route that is not being tested yet, or is
decided, goes in the draft as the user wants it.

## Shared preparation: the root

When several hypotheses share a preparation stage (a common framework, a data pipeline, ported baselines), it is
their root: their routes hang under it. Write it as kind: main, its statement the acceptance checklist, and what
happens when it is challenged (the blocking items are recorded and the user decides on an alternative). Preparation
that serves one hypothesis only stays work under that one.

## Tiers: each route's resource ceiling

Give each route (not a stage) a tier, low, mid or high, its ceiling in compute (node·h, GPU·h) for the whole test
with its stages, apart from its `cost`, which is an estimate ("not measured" will do). The tiers' values are the
project's: propose them in the constraints' Resource ceiling section from the compute at hand (say low up to 10, mid
up to 100, high up to 1000 node·h) and the user changes them. Defaults: a preparation root mid; a route that stays on
CPU or one small GPU low or mid; one that goes on to several seeds on a mid-size model mid; one that ends in a scale
confirmation high. A tier that cannot be set yet is `undecided`: the user gives one before that test starts. The
coordinator writes a route's tier into its task's envelope; going past it is flagged, never stopped.

## Each hypothesis

- statement: the testable claim with its decision rule: what result counts as supported and what as challenged.
  Take the rule the document gives; if it gives none, do not invent thresholds: ask in `questions`.
- scope: where it is claimed to hold (data, model sizes, conditions).
- purpose: one sentence on what testing it answers (the research page shows it).
- source: which document and which section it comes from, as "<document path> § <section>". The scientist who
  tests it reads the document from there.
- parent: empty for most; to hang it under a hypothesis, a recorded one (its id H-0003 or label H1.2) or another
  entry of this draft (its key). A stage's parent is its route or the stage before it (a stage needs one).
- cost: the expected compute use of its whole test, in the units of docs/constraints.md ("about 40 GPU·h"); an
  estimate, and "not measured" when there is no measured throughput to base it on: do not make up exact numbers.
- tier: low, mid, high or undecided (above); routes only.
- kind: main; competing (an alternative explanation of the same result); or stage (a step of a route, above).

## Doubts

Check two things for each hypothesis. Novelty: has someone already answered it? Feasibility: can it be tested
with the data, compute and time docs/constraints.md allows? When one falls short, do not drop or rewrite the
hypothesis: give it a `doubt` with what is lacking, the basis, and the options (drop, narrow, test another way, go
ahead); the user decides. A search hit is not a check: say a hypothesis was answered before only after reading
the relevant part of the paper, and name the paper and where in it. When the user has decided (in your pane, "as
you suggest" included), write their decision into the doubt: `decision: {choice: go ahead | narrow | test another
way | drop, words: "<their words>"}`, and change the statement for narrow or another test. The entry is then
recorded active (a main one); drop leaves it out of the records (children of a dropped entry go with it, or hang
elsewhere). Without a decision it stays a candidate until the user decides.

What the documents leave unclear, do not guess: put it in `questions`.
"""

FORMAT = """\
## The draft

Write {draft} (make the directory if needed) in this format; quote or fold long texts (`>-`):

```yaml
why: >-
  Why these hypotheses: what the documents claim and why the tree has this shape. It becomes the route
  decision recorded with the tree.
hypotheses:
  - key: main                    # a short name, unique in the draft; other entries' parent may name it
    kind: main                   # main | competing | stage
    title: M beats A and B under C
    statement: >-
      On C, M's accuracy exceeds both A's and B's by at least 1 point on the test split (mean of 3 seeds);
      supported if it does against both, challenged if it falls short of either.
    scope: the test split of dataset D, 1.7B and 8B models
    purpose: whether M is worth adopting over A and B under C
    source: docs/plan.md § 2 Method          # <document path> § <section>
    parent:                      # empty; or H-0003 / H1.2 (recorded), or another entry's key
    cost: about 40 GPU·h         # an estimate of the whole test, in the units of docs/constraints.md
    tier: mid                    # routes only: low | mid | high | undecided; the ceilings are in the constraints
  - key: main-p0                 # a stage the plan gates: its parent is the route, or the stage before it
    kind: stage
    title: P0, the gain shows on a 1.7B model
    statement: >-
      On 1.7B, M beats A by at least 1 point (3 seeds); passed if it does, failed if not.
    purpose: whether the gain exists at all
    source: docs/plan.md § 3 Stages (P0)
    parent: main
    cost: about 10 GPU·h         # a stage takes no tier and no doubt: the route's budget covers it
  - key: main-p1
    kind: stage
    title: P1, the gain holds at 8B
    statement: ...
    purpose: ...
    source: docs/plan.md § 3 Stages (P1)
    parent: main-p0
    cost: not measured
  - key: shortcut
    kind: competing
    title: The gain comes from longer context, not from M
    statement: ...
    purpose: ...
    source: docs/plan.md § 4 Risks
    cost: about 6 GPU·h
    tier: low
    doubt:                       # only when novelty or feasibility falls short
      lack: novelty              # novelty | feasibility
      basis: <authors, year> (<arXiv id or DOI>), <section>: <what it already shows>
      options: drop | narrow to ... | test another way: ... | go ahead
      decision:                  # only once the user has decided
        choice: go ahead         # go ahead | narrow | test another way | drop
        words: "doubts: as you suggest"
questions:                       # what only the user can settle
  - ...
```

Run `rl tree check` after writing; fix what it reports until it reports no problems (its warnings are advice).
"""

CONSTRAINTS = """\
## The constraints

Also write {draft} (Markdown): what only the user may change, which every role follows and the user approves
together with the tree. {start}Four sections:

```markdown
# Constraints

## Goal and claims in scope
## Data and compute: what may be used, and for what
(the compute resources themselves are in smooth-research.yaml, compute)
## Resource ceiling
(the units: GPU·h, MIG·h or node·h, which the hypotheses' `cost` uses too; the project's total, or "no total
budget yet"; which resources count toward the tiers and which are only recorded, e.g. a local GPU; and one line
per tier, as rl reads them:)
- low: up to 10 node·h
- mid: up to 100 node·h
- high: up to 1000 node·h
## Actions that need the user's decision first
```

Take each from the documents. What they do not settle, write as "to be decided by the user" in its section and
put the question in `questions` of the tree draft. The tier values above are an example: propose the project's own.
"""

TALK = """\
## Go through it with the user

The user talks to you in your pane. When `rl tree check` reports no problems, run `rl view` (it draws both drafts
in full on docs/research.html) and tell the user there, briefly and in plain words:
- one line per route: key, kind, title, tier, cost, and its parent if it has one, its stages under it (`rl tree
  check` prints them);
- the doubts, one line each: the hypothesis, novelty or feasibility, the options, and the user's decision if
  they gave one;
- the constraints: one line per section, "to be decided" where it is open;
- the questions only they can settle.
Change the drafts as they say, as often as they like, and check again after each change. When they approve (one
approval covers the tree and the constraints): `rl tree record --approval "<their words>"`. It records the tree and
the constraints and tells the coordinator, who schedules the hypotheses; tell the user so: your work is then done and you may end your turn.
Questions about what comes after the tree (scheduling, tasks, budgets in use) are the coordinator's: say so.
"""


def _recorded(tx: Tx) -> list[str]:
    shape = tree_lines(tx)
    if not shape:
        return ["No hypotheses are recorded yet."]
    out = ["Recorded hypotheses (label, id, state, title), then their statements. New hypotheses may hang under "
           "them (parent: the id or label); do not repeat one.", ""] + shape + [""]
    for h in labels.ordered(tx.all("Hypothesis")):
        out.append(f"- {h['label']} ({h['id']}): {h['statement']}" + (f" · scope: {h['scope']}" if h.get("scope")
                                                                       else ""))
    return out


def prompt(store: Store, docs: list[str] = ()) -> dict:
    """The tree builder's instructions (7.2; design 2026-11-29): the documents of --from, else those of the tree
    request, else the plan; the user's words of a request asked or open."""
    project = store.project
    warnings = []
    with store.read() as tx:
        recorded = _recorded(tx)
        pending = pending_request(tx)
        exists = has_draft(project, tx)
        words = request_lines(tx, limit=None)[1:] if pending else []
    named = list(docs) or list((pending or {}).get("documents") or [])
    shown = []
    for given in named or [PLAN_PATH]:
        path = project.src(given) if named else project.plan_path
        if not path.is_file():
            warnings.append(f"{given} does not exist" + ("" if named else
                                                         ": name the documents with rl tree prompt --from <doc> .."))
        shown.append(project.rel(path))
    draft = f"{DRAFT_DIR}/{DRAFT_FILE}"
    task = (f"A draft already exists: {draft}. Change it as the user says in your pane, and leave everything they "
            "did not mention exactly as it is; check it again and go through the change with them." if exists else
            f"Read the documents below, write the draft {draft} and the constraints draft, check them with "
            "`rl tree check`, then go through them with the user.")
    constraints = project.rel(project.constraints_path)
    parts = [
        "# Draft the hypothesis tree", "",
        f"You are the tree builder ({TREE_BUILDER}) of the research project at {project.root}. {task}",
        "",
        "The draft is not a record: the user reads it whole on the research page, may ask for changes as often as "
        "they like, and you record it (`rl tree record --approval \"<their words>\"`) once they approve. Until then "
        "write only the drafts, and at no time other records: no `rl hypothesis`, `rl decide`, `rl task` or `rl paper "
        "add`; write no code and run no experiments. Searching the literature to judge novelty is part of the work.",
        "",
        "## Documents to read",
        "",
        *[f"- {s} (read it whole)" for s in shown],
        f"- {constraints}: the budget and other limits, for cost and feasibility"
        + ("" if project.constraints_path.is_file() else " (it does not exist yet: you draft it, below)"),
        "",
        *(["## The user's request", "",
           "What the user asked for, in their words (`rl start --prompt`, or passed on by the coordinator). Follow "
           "it where the documents leave room; where it conflicts with them, ask the user.", "", *words, ""]
          if words else []),
        "## The tree as recorded",
        "",
        *recorded,
        "",
        RULES, FORMAT.format(draft=draft),
        CONSTRAINTS.format(draft=f"{DRAFT_DIR}/{CONSTRAINTS_FILE}", start=(
            f"Start from {constraints} as it is: change only what the documents require or the user asked for, and "
            "keep the rest word for word. " if project.constraints_path.is_file() else "")), TALK]
    return {"draft": draft, "draft_exists": exists, "documents": shown, "warnings": warnings,
            "summary": "\n".join(parts).rstrip()}
