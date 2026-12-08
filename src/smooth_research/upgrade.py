"""Keeping a research project usable across plugin updates.

A plugin update never stops a project. The records are upgraded in place the first time a newer CLI opens them:
under the write lock, the database files are copied to research/state/backups/ first, then every migration
between the stored schema and this one runs in one transaction, and a project.upgrade event says what changed.
Migrations only add or fill in: they never remove a record, change a recorded fact or touch a sealed document.
A project written by a newer plugin stays readable, but this CLI writes nothing to it. When the upgrade also moves
the records to a newer storage format (schema 9: LatticeDB 0.18, which 0.15 cannot open) it is a switch (switch.py):
the same steps, with the plugin choice and the format marker around them.

What a migration cannot do (old configuration keys, files where an older layout put them, drafts and notes in an
older shape) the agent adjusts itself; `rl upgrade` lists it and `rl upgrade --note` records what was changed.
"""

from __future__ import annotations

import os
import platform
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from .schema import SCHEMA_VERSION
from .util import RLError, now_utc

if TYPE_CHECKING:
    from .store import Store, Tx

ENV_BUILD = "SMOOTH_RESEARCH_BUILD"  # set by bin/rl from the plugin's .build-id


@dataclass(frozen=True)
class Migration:
    version: int  # the schema version it produces
    summary: str
    apply: Callable[["Tx"], list[str]]  # returns what it changed, one line each


def _v6(tx: "Tx") -> list[str]:
    """Schema 6 (design 2026-11-27, chapter 9): the plugin guides and records, nothing in it stops the agents.
    Limits that no longer exist leave the records; review rounds end after two reviews and no longer escalate, so
    escalated rounds, rounds answered twice and the rulings that waited on them are closed (their findings and any
    ruling already given stay as they were); answered approvals get the choice their answer began with."""
    out = []
    limited = [t["id"] for t in tx.all("Task") if t.get("parallel_limit") is not None]
    for tid in limited:
        tx.update(tid, {"parallel_limit": None})
    if limited:
        out.append(f"parallel limit removed from {', '.join(limited)}")
    phases = [p["id"] for p in tx.all("Phase") if p.get("scientist_limit") is not None]
    for ph in phases:
        tx.update(ph, {"scientist_limit": None})
    if phases:
        out.append(f"scientist limit removed from {', '.join(phases)}")
    closed = []
    for t in tx.all("Ticket"):
        if t["kind"] == "review" and (t["status"] == "escalated"
                                      or (t["status"] == "answered" and len(t.get("passes") or []) >= 2)):
            tx.update(t["id"], {"status": "closed"})
            closed.append(f"{t['id']} ({t['status']})")
        elif t["kind"] == "advice" and t.get("advice_kind") == "ruling" and t["status"] == "waiting":
            tx.update(t["id"], {"status": "closed"})
            closed.append(f"{t['id']} (a ruling that waited)")
    if closed:
        out.append(f"closed: {', '.join(closed)}")
    chose = []
    for a in tx.all("Ask", kind="approval"):
        if a["state"] == "answered" and not a.get("choice"):
            text = (a.get("answer") or "").strip().lower()
            choice = "approve" if text.startswith("approve") else "change" if text.startswith("change") else None
            if choice:
                tx.update(a["id"], {"choice": choice})
                chose.append(f"{a['id']} {choice}")
    if chose:
        out.append(f"approval choices: {', '.join(chose)}")
    return out or ["nothing to change"]


# The migrations from schema 5 on, in order (schema 5 is the oldest format opened: design 10.4). A change of the
# record format adds its migration here and freezes a fixture of the format it upgrades from
# (tests/fixtures/projects/schema-<n>).
def _v7(tx: "Tx") -> list[str]:
    """Schema 7 (llm-opt bugfix design 8.2): acceptance only merges (no test at delivery or acceptance), flags carry
    what they are about, a finding may be closed in a later round (closed_in), a test record names the mainline it
    ran on. New keys are optional. A task merging under the old rules gets its revision raised, so an old
    acceptance process still running cannot write it (its revision check fails); its acceptor finishes it with rl
    task accept (an acceptance-unfinished item)."""
    out = []
    for t in tx.all("Task"):
        if t.get("merge_state") == "merging":
            tx.update(t["id"], {"revision": t["revision"] + 1})
            tx.event("task.upgrade", t["id"], f"merging under the schema 6 rules: revision {t['revision']} -> "
                                               f"{t['revision'] + 1}; rl task accept {t['id']} finishes it")
            out.append(f"{t['id']} was merging: its acceptor finishes it with rl task accept {t['id']}")
    return out


def _v8(tx: "Tx") -> list[str]:
    """Schema 8 (design 2026-11-30 bugfix 010-012, section 0): attempts keep their own expected duration, when they
    were first seen running and which end their submitter disposed of; where their code was staged says its
    layout. Only what the records support is filled in; the rest stays empty (unknown)."""
    from .util import parse_time
    events = tx.all("Event")
    handled_seq: dict[str, int] = {}
    for e in events:
        if e["type"] == "run.handled":
            for a in (e.get("summary") or "").split(":", 1)[0].split(", "):
                handled_seq[a.strip()] = max(handled_seq.get(a.strip(), 0), e["seq"])
    took: dict[tuple, list[int]] = {}  # (attempt, the event's summary) -> seqs of the run.record events
    for e in events:
        if e["type"] == "run.record" and e.get("summary"):
            took.setdefault((e.get("entity_id"), e["summary"]), []).append(e["seq"])
    obs: dict[str, list[dict]] = {}
    record_seq: dict[str, int] = {}  # observation id -> the seq of the one run.record event that took it
    for o in tx.all("Observation"):
        obs.setdefault(o["attempt_id"], []).append(o)
        # the event as runs.record wrote it, whole: an id with spaces in it is not cut at the first one
        said = f"{o['id']} {o['execution_state']}/{o.get('outcome')} -> {o['effect']}"[:500]
        seqs = took.get((o["attempt_id"], said))
        if seqs and len(seqs) == 1:  # more than one: which is whose cannot be told, and it stays unknown
            record_seq[o["id"]] = seqs[0]
    filled, disposed, laid = 0, [], 0
    for a in tx.all("Attempt"):
        changes: dict = {}
        if a.get("minutes") is None and a.get("expected_end") and a.get("created_at"):
            span = (parse_time(a["expected_end"]) - parse_time(a["created_at"])).total_seconds() / 60
            if span > 0:
                changes["minutes"] = round(span, 2)
        applied = [o for o in obs.get(a["id"], []) if o["effect"] in ("applied", "correction")]
        taken = sorted((o for o in applied if o["id"] in record_seq), key=lambda o: record_seq[o["id"]])
        placed = len(taken) == len(applied)  # every taken observation in its order, or nothing is inferred from it
        runs = [o for o in taken if o["execution_state"] == "running"]
        if runs and placed and not a.get("started_at"):  # the first taken, in the order rl took them
            changes["started_at"] = runs[0]["observed_at"]
        handled = handled_seq.get(a["id"])
        if a["execution_state"] == "ended" and handled and placed and not a.get("disposed_of"):
            # the end the attempt had when it was handled; disposed of only if no other observation was taken since
            before = [o for o in taken if record_seq[o["id"]] < handled]
            later = [o for o in taken if record_seq[o["id"]] > handled]
            if before and before[-1]["execution_state"] == "ended" and not later \
                    and before[-1]["id"] == a.get("last_record_id"):
                changes.update(disposed_at=a.get("handled_at"), disposed_of=a["last_record_id"])
                disposed.append(a["id"])
        res = a.get("resource")
        if isinstance(res, dict) and not res.get("layout"):
            layout = "snapshot" if res.get("snapshot") else "checkout"
            changes["resource"] = {**res, "layout": layout,
                                   **({"source": res["snapshot"]} if res.get("snapshot") else {})}
            laid += 1
        if changes:
            tx.update(a["id"], changes)
            filled += 1
    out = [f"{filled} attempt(s) filled in ({laid} with their staging layout)"]
    if disposed:
        out.append(f"handled after their end, so disposed of: {', '.join(disposed)}")
    return out


def _v9(tx: "Tx") -> list[str]:
    """Schema 9 (design 2026-12-01, 11): the project gets an identity, a random project_id (the first part of what
    keeps one project's names apart from another's in a shared repository or workspace). This is giving the project
    an identity, not filling in history: nothing else is written. A dialog on a session has no instance id, which
    counts as instance "0" as it always did; an attempt without a namespace keeps its older run directory and
    request key; a task without deliveries holds its one delivery in its own fields until it is delivered again;
    a project without a branch prefix keeps sr/."""
    import secrets
    if tx.meta().get("project_id"):
        return ["nothing to change"]
    project_id = secrets.token_hex(6)
    tx.set_meta(project_id=project_id)
    return [f"project id {project_id}"]


MIGRATIONS: list[Migration] = [
    Migration(6, "the plugin guides and records: limits removed, review rounds of two reviews, approval choices",
              _v6),
    Migration(7, "acceptance only merges; flags say what they are about; findings closed in later rounds", _v7),
    Migration(8, "attempts keep their expected duration, start and disposal; staged code says its layout", _v8),
    Migration(9, "records on LatticeDB 0.18; the project has an identity (project_id); new fields for dialogs, "
                 "attempt names and deliveries", _v9),
    Migration(10, "tasks can record an explicit dispatch wait; existing tasks have none", lambda tx: []),
    Migration(11, "tree approval handoffs and prompt deliveries are recorded from this version on", lambda tx: []),
    Migration(12, "a consultation can name the routes it is about; a plan review is a review kind; existing records "
                  "have neither", lambda tx: []),
    Migration(13, "a task records the branch its acceptance merged it into (Task.merge_into) and the tip of that target "
                  "in its test records; existing records have neither and are read as merged into the mainline",
              lambda tx: []),
]


def environment(project) -> tuple[str, bool]:
    """(one line on the Python environment rl runs on, whether it is the project's own <root>/.venv). bin/rl
    runs rl on the project's environment once rl init has made it; before that, on the plugin's."""
    from importlib.metadata import PackageNotFoundError, version
    try:
        lattice = version("latticedb")
    except PackageNotFoundError:
        lattice = "unknown"
    venv = project.root / ".venv"
    own = venv.exists() and Path(sys.prefix).resolve() == venv.resolve()
    where = (f"the project's {project.rel(venv)}" if own else
             f"{sys.prefix}, not the project's own: rl init in the project root makes one (uv init, uv add of rl's "
             "dependencies)")
    return f"environment: Python {platform.python_version()}, latticedb {lattice} on {where}", own


def build() -> str:
    """The plugin build this CLI comes from ('dev' in a source checkout)."""
    return os.environ.get(ENV_BUILD) or "dev"


def same_source(last: str | None, current: str) -> bool:
    """Whether two build ids come from one source tree. An id is <source>-<build> (scripts/build_plugins.py):
    the Claude and Codex builds of one tree differ only after the dash, so a project that a Codex coordinator
    and Claude researchers share is not changed by either. An id without a dash (older builds, dev) is
    compared whole."""
    return bool(last) and last.split("-", 1)[0] == current.split("-", 1)[0]


def _docs() -> str:
    """Where the configuration reference is for this plugin: beside its README in the package (the plugin root is above the
    bin/rl that started this process: the launcher names it, and the interpreter of a plugin's own environment has
    this module installed elsewhere), else its place in a source checkout, else its name."""
    roots = []
    rl = os.environ.get("SMOOTH_RESEARCH_RL")
    if rl:
        roots.append(Path(rl).resolve().parent.parent)
    here = Path(__file__).resolve()
    roots += [here.parents[2], here.parents[3]]
    for root in roots:
        for base in (root, root.parent):  # (a source checkout's plugin/ has the reference one level up)
            found = base / "docs" / "configuration.md"
            if found.is_file():
                return str(found)
    return "docs/configuration.md"


def notes(project, done: dict) -> list[str]:
    """What a command that upgraded the records when it opened them tells (store.upgraded): the copy of the old ones,
    and for a switch to the new records library what changes for the sessions and the observer that run on the older
    plugin."""
    out = [f"the records were upgraded from format {done['from']} to {done['to']} in place; the copy of the old "
           f"database is {project.rel(done['backup'])}"]
    if done.get("switched"):
        out.append("the records now need LatticeDB 0.18, which the older plugins cannot open: the project runs on "
                   "this plugin from now on (research/state/rl). A session of an older plugin forwards to it; an "
                   "observer (rl watch) of an older plugin stops at its next beat, and rl resume starts a new one. "
                   f"Going back to the old plugin means restoring the copy ({_docs()}, Upgrading: the steps, "
                   "and what the copy lists to point the pin at)")
    return out


def _stored(store: "Store", until: float | None = None) -> tuple[int | None, int | None]:
    """(the schema version, the data version) the records hold."""
    from .store import Tx
    with store._open(write=False, until=until) as db, db.read() as txn:
        meta = Tx(txn, False, "upgrade").meta()
    version, data = meta.get("schema_version"), meta.get("data_version")
    return (version if isinstance(version, int) else None), (data if isinstance(data, int) else None)


def stored_meta(store: "Store", until: float | None = None) -> dict:
    """The Meta record of the records as they stand now, read only (what a switch notes of the plugin that last used them)."""
    from .store import Tx
    try:
        with store._open(write=False, until=until) as db, db.read() as txn:
            return Tx(txn, False, "upgrade").meta()
    except Exception:  # noqa: BLE001 -- what a note needs is never a reason to stop the switch it is for
        return {}


def _stored_version(store: "Store") -> int | None:
    return _stored(store)[0]


def migrate(store: "Store", timeout: float | None = None, until: float | None = None,
            *, choose_rl: bool = False) -> dict | None:
    """Bring an older store up to SCHEMA_VERSION; None when it already is (or is newer). Holds the write lock
    throughout, so concurrent CLIs wait and then find it upgraded. timeout: the wait for that lock (a hook's
    budget: when it runs out, the next ordinary command upgrades); until (time.monotonic()): the end of the caller's whole
    wait, of which what its look at the records took is already spent, so the wait for the lock and for the records to
    open is what is left of it, not a second budget. Records whose files are in an older storage
    format than this build writes are switched (switch.py: engine check, backup with a switch record, pin, the
    migration in one transaction, marker). An existing or explicitly selected launcher uses the same recoverable pin
    step before the migration commits, even with the same storage format. An unpinned project can migrate directly. A store at
    SCHEMA_VERSION whose switch stopped after its commit is only finished."""
    from . import launch, switch
    from .store import Tx
    project = store.project
    with store._lock(exclusive=True, timeout=timeout if until is None else store._left(until)):
        version, data_version = _stored(store, until)
        if version is None or version >= SCHEMA_VERSION:
            if version == SCHEMA_VERSION and switch.unfinished(project):
                switch.finish(project)
            return None
        switched = switch.needs_switch(project)
        pending = switch.read_record(project)
        if not switched and not choose_rl and launch.read_pin(project)[0]:
            if not pending or launch.own_rl() != pending.get("target"):
                raise RLError("UPGRADE_NEEDED", f"this project has a launcher pinned to its records in format {version}; "
                              "run the new plugin's `<plugin>/bin/rl upgrade --use-this` to update both together")
        repin = switched or choose_rl or pending is not None
        record = switch.begin(store, version, data_version) if repin else None
        backup = project.abs(record["backup"]) if record else switch.make_backup(
            project, version, {"data_version": data_version})
        changes = []
        committed = False
        try:
            with store._open(write=True, until=until) as db, db.write() as txn:
                tx = Tx(txn, True, "upgrade")
                meta = tx.meta()
                for m in MIGRATIONS:
                    if version < m.version <= SCHEMA_VERSION:
                        changes += [f"schema {m.version}: {m.summary}"] + [f"  {c}" for c in m.apply(tx)]
                tx.set_meta(schema_version=SCHEMA_VERSION, data_version=meta["data_version"] + 1,
                            updated_at=now_utc())
                where = (switch.describe(project, record, meta.get("last_build")) if record else
                         f"copy of the old database: {project.rel(backup)}")
                tx.event("project.upgrade", None, f"schema {version} -> {SCHEMA_VERSION} by build {build()}; {where}; "
                                                  + "; ".join(c.strip() for c in changes))
                txn.commit()
                committed = True
        except BaseException as exc:
            # Only a migration that is known not to have committed is taken back (the pin, the record): an interrupt
            # or an error after (or around) the commit leaves the record, as a kill would, and the next command
            # finishes the switch; a pin put back after the new schema committed could shut the project out.
            if record is None or committed or not isinstance(exc, Exception):
                raise
            try:
                now = _stored_version(store)
            except Exception:  # noqa: BLE001 -- cannot tell: as after a kill, the record stays
                now = None
            if now is None or now >= SCHEMA_VERSION:
                raise
            switch.abort(project, record)  # before the commit: the records are as they were, so is the pin
            saved = f" (the copy of the old records: {record['backup']})"
            if isinstance(exc, RLError):
                raise RLError(exc.code, f"{exc.message}; the records were not switched to format {SCHEMA_VERSION} and "
                                        f"stay as they were{saved}", **exc.details) from exc
            raise RLError("SWITCH_FAILED", f"switching the records to format {SCHEMA_VERSION} failed "
                                           f"({type(exc).__name__}: {exc}); they stay as they were{saved}") from exc
        if record is not None:
            switch.finish(project)
    if version < 6:  # a watcher of the old rules still running would go on scheduling (2026-11-27, 3.4)
        from .watch import retire_older
        stopped = retire_older(store)
        if stopped:
            changes.append(stopped)
    return {"from": version, "to": SCHEMA_VERSION, "backup": str(backup), "changes": changes,
            "switched": switched, "repinned": repin}


PROTECTED = ("research/state", "research/documents")  # the database and the sealed objects


def move(store: "Store", old: str, new: str) -> dict:
    """Move a file or directory inside the project and rewrite the paths the records keep for it (experiment
    contracts, document locations) in the same transaction; the files go back if the transaction fails. Where a
    file was sealed from (revisions, events) stays as recorded."""
    from .util import RLError
    project = store.project
    root = project.root.resolve()
    src, dst = (project.abs(p).resolve() for p in (old, new))
    for path in (src, dst):
        rel = path.relative_to(root).as_posix() if path.is_relative_to(root) else None
        inside = rel and any(rel == x or rel.startswith(x + "/") for x in PROTECTED)
        holding = rel and path == src and any(x.startswith(rel + "/") for x in PROTECTED)  # it would take them along
        if not rel or rel == "." or inside or holding:
            raise RLError("INVALID", f"{path} is not a movable path inside the project (the database and the sealed "
                                     "objects stay where they are)")
    if not src.exists():
        raise RLError("NOT_FOUND", f"{old} does not exist")
    pairs = [(src, dst)] if src.is_file() else \
        [(f, dst / f.relative_to(src)) for f in sorted(src.rglob("*")) if f.is_file()]

    def lands(d: Path) -> str | None:
        """Where a file renamed to d really goes, relative to the project: its folder with every link in it
        resolved (a link inside the destination may lead elsewhere); None outside the project."""
        at = d.parent.resolve() / d.name
        return at.relative_to(root).as_posix() if at.is_relative_to(root) else None
    into = [project.rel(d) for _, d in pairs
            if (at := lands(d)) is None or any(at.startswith(x + "/") for x in PROTECTED)]
    if into:
        raise RLError("INVALID", f"{', '.join(into[:5])} would land among the database and the sealed objects, which "
                                 "hold only what rl writes there, or outside the project")
    clashes = [project.rel(d) for _, d in pairs if d.exists()]
    if clashes:
        raise RLError("CONFLICT", f"already there: {', '.join(clashes[:5])}; move or merge those first")
    rel_old, rel_new = src.relative_to(root).as_posix(), dst.relative_to(root).as_posix()
    def moved(path: str | None) -> str | None:
        if path and (path == rel_old or path.startswith(rel_old + "/")):
            return rel_new + path[len(rel_old):]
        return None

    done: list[tuple] = []
    changed: list[str] = []
    try:
        with store.write() as tx:
            for doc in tx.all("Document"):
                if to := moved(doc.get("path")):
                    tx.update(doc["id"], {"path": to})
                    changed.append(doc["id"])
            for s, d in pairs:
                d.parent.mkdir(parents=True, exist_ok=True)
                s.rename(d)
                done.append((s, d))
            if src.is_dir():
                for sub in sorted((p for p in src.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
                    sub.rmdir()
                src.rmdir()
            tx.event("project.moved", None, f"{rel_old} -> {rel_new}: {len(pairs)} file(s); records: "
                                            f"{', '.join(changed) or 'none'}")
    except BaseException:
        for s, d in reversed(done):
            s.parent.mkdir(parents=True, exist_ok=True)
            d.rename(s)
        raise
    return {"moved": len(pairs), "records": changed,
            "summary": f"moved {rel_old} -> {rel_new}: {len(pairs)} file(s); recorded paths rewritten: "
                       f"{', '.join(changed) or 'none'}. Commit the move."}


ADJUST = """A plugin update does not stop the research: adjust the old research assets to this version yourself.
- You may change: smooth-research.yaml (the warnings say what this version reads differently), the wording of
  docs/constraints.md where only the format changed, files an older layout put elsewhere (move them with
  rl upgrade --move, which rewrites the paths the records keep; a plain mv breaks those links), unsealed
  drafts in task work directories, worktrees and their branches, and you may add records that this version
  expects (rl commands only; never edit research/state/ by hand).
- Ask the user only when an adjustment would change the goal, the claims in scope, the data or the budget.
- Never rewrite recorded facts (observations, results, evidence, decisions, reviews) or sealed documents: when
  this version wants them in another form, add a new record or revision that cites the old one.
- Say what you changed: rl upgrade --note "<what and why>", and commit it."""


def report(store: "Store", note: str | None = None) -> dict:
    """rl upgrade: the format and plugin build of the project, upgrades done, what this version reads differently,
    and what the agent may adjust; with note, records the agent's own adjustments."""
    from . import research, snapshot
    project = store.project
    created = research.ensure_layout(project)
    with store.read() as tx:
        meta = tx.meta()
        upgrades = [e for e in tx.all("Event") if e["type"] in ("project.upgrade", "project.adjusted")]
    last = meta.get("last_build")
    with store.write() as tx:
        tx.set_meta(last_build=build())
        if note and note.strip():
            tx.event("project.adjusted", None, f"by build {build()}: {note.strip()}")
    lines = [f"project format: schema {meta.get('schema_version')} (this CLI: {SCHEMA_VERSION}) · plugin build "
             f"{build()} (last used with {last or 'unknown'})", environment(project)[0]]
    lines += [f"history: {e['created_at'][:16]} {e['type']}: {e['summary']}" for e in upgrades[-5:]]
    if note and note.strip():
        lines.append(f"recorded: project.adjusted: {note.strip()}")
    lines += [f"layout: created {', '.join(created)}" for _ in [0] if created]
    warnings = project.warnings  # printed after the summary as warning: lines
    lines.append(f"configuration: {len(warnings)} warning(s) below: fix them in smooth-research.yaml" if warnings
                 else "configuration: read as written")
    check = snapshot.doctor(store)
    problems = check["problems"] + check["record_problems"]
    lines += [f"records: {p}" for p in problems] or [f"records: {check['documents']} sealed object(s) verified"]
    return {"schema_version": meta.get("schema_version"), "build": build(), "last_build": last, "created": created,
            "problems": problems,
            "summary": "\n".join(lines) + "\n\n" + ADJUST}
