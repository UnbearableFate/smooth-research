"""The single store entry point: short serialized write transactions over an embedded LatticeDB graph.

Every write runs under an exclusive process lock and one database transaction that checks revisions, references
and required fields, updates records, relations and the event log, bumps data_version and commits.
An exception anywhere rolls the whole transaction back.
"""

from __future__ import annotations

import fcntl
import json
import os
import secrets
import socket
import sys
import time
from contextlib import contextmanager
from typing import Any, Iterator

from latticedb import Database
from latticedb import LatticeDatabaseLockedError, LatticeError

from . import switch
from .project import Project
from .schema import (ENTITIES, ENUMS, MIN_SCHEMA_VERSION, PREFIX_LABEL, RECORDS_FORMAT, RELATIONS,
                     SCHEMA_VERSION)
from .upgrade import build, migrate
from .util import LABEL_RE, LOCK_HELD, RLError, now_utc

LOCK_TIMEOUT_S = 60.0
OPEN_RETRY_S = 10.0
EXTRA_INDEXES = [("Observation", "attempt_id"), ("Attempt", "run_id"), ("Message", "subject"),
                 ("Ticket", "task_id"), ("Usage", "accounting_ref"), ("ExecRef", "opaque_id"),
                 ("Document", "path"), ("Run", "task_id"), ("Result", "attempt_id"), ("Ask", "task_id"),
                 ("Session", "name")]


def _holder(fd: int) -> str:
    """Who holds the lock, as far as the lock file tells: the writer notes itself there; readers do not."""
    try:
        note = json.loads(os.pread(fd, 4096, 0) or b"{}")
    except (OSError, ValueError):
        note = {}
    if not note.get("pid"):
        return "no writer holds it, so readers do (rl status, rl pack and other reads hold it while they read)"
    if note.get("host") == socket.gethostname():
        try:
            os.kill(int(note["pid"]), 0)
        except ProcessLookupError:
            return (f"its last writer, process {note['pid']} ({note.get('command')}), has ended, so readers hold it "
                    "now")
        except (OSError, ValueError):
            pass
    return (f"held by process {note['pid']} on {note.get('host')} ({note.get('command')}) since "
            f"{note.get('since')}")


def label_of(entity_id: str) -> str:
    if "@" in entity_id:
        return "DocRevision"
    prefix = entity_id.split("-", 1)[0]
    if prefix not in PREFIX_LABEL or "-" not in entity_id:
        raise RLError("INVALID", f"unknown record id {entity_id!r}")
    return PREFIX_LABEL[prefix]


def _encode(label: str, key: str, value: Any) -> Any:
    spec = ENTITIES[label].fields.get(key)
    if spec is None:
        raise RLError("INVALID", f"{label} has no field {key!r}")
    if value is None:
        return None
    if spec.type == "json":
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    ok = {"str": isinstance(value, str), "int": isinstance(value, int) and not isinstance(value, bool),
          "float": isinstance(value, (int, float)) and not isinstance(value, bool), "bool": isinstance(value, bool)}
    if not ok[spec.type]:
        raise RLError("INVALID", f"{label}.{key} must be {spec.type}, got {value!r}")
    if spec.enum and value not in ENUMS[spec.enum]:
        raise RLError("INVALID", f"{label}.{key} must be one of {', '.join(ENUMS[spec.enum])}; got {value!r}")
    return float(value) if spec.type == "float" else value


def _decode(label: str, props: dict) -> dict:
    out = {}
    for key, value in props.items():
        if value is None:
            continue
        spec = ENTITIES[label].fields.get(key)
        out[key] = json.loads(value) if spec is not None and spec.type == "json" and isinstance(value, str) else value
    out["_label"] = label
    return out


class Tx:
    def __init__(self, txn, writable: bool, actor: str, project=None):
        self.project = project  # the project whose records these are (for rules that read its files)
        self.txn = txn
        self.writable = writable
        self.actor = actor
        self._memo: dict[str, Any] = {}  # what a read transaction derived once (memo), for as long as it lasts

    # -- reads -----------------------------------------------------------------------------------------------

    def q(self, cypher: str, **params: Any) -> list[dict]:
        return list(self.txn.query(cypher, parameters=params or None))

    def _node(self, label: str, entity_id: str) -> int | None:
        ids = self.txn.find_nodes_by_label_property(label, "id", entity_id, limit=2)
        if len(ids) > 1:
            raise RLError("CORRUPT", f"duplicate records for {entity_id}")
        return ids[0] if ids else None

    def get(self, entity_id: str, label: str | None = None) -> dict | None:
        label = label or label_of(entity_id)
        rows = self.q(f"MATCH (n:{label} {{id: $id}}) RETURN properties(n) AS p", id=entity_id)
        return _decode(label, rows[0]["p"]) if rows else None

    def require(self, entity_id: str, *labels: str) -> dict:
        try:
            label = label_of(entity_id)
        except RLError:
            label = labels[0] if len(labels) == 1 else None  # caller-chosen ids (observations, requests)
        record = self.get(entity_id, label) if label else None
        if record is None:
            raise RLError("NOT_FOUND", f"{entity_id} does not exist")
        if labels and record["_label"] not in labels:
            raise RLError("INVALID", f"{entity_id} is a {record['_label']}, expected {' or '.join(labels)}")
        return record

    def all(self, label: str, **equals: Any) -> list[dict]:
        where = " AND ".join(f"n.{k} = ${k}" for k in equals)
        rows = self.q(f"MATCH (n:{label}) {'WHERE ' + where if where else ''} RETURN properties(n) AS p", **equals)
        return sorted((_decode(label, r["p"]) for r in rows), key=lambda r: _sort_key(r["id"]))

    def memo(self, key: str, compute):
        """What compute() gives, once for this read transaction (a read sees one state, so a derived table built from it
        stays true while it lasts); a write transaction changes what it reads, so there it is computed each time."""
        if self.writable:
            return compute()
        if key not in self._memo:
            self._memo[key] = compute()
        return self._memo[key]

    def events(self, type: str | None = None, entity_id: str | None = None) -> list[dict]:
        """The events of a type and/or about one record, in id order. Event has no index on either property, so each
        query of them would scan the whole log; a read transaction reads the log once and groups it (design 2026-12-01,
        A5), a write transaction queries."""
        filters = {k: v for k, v in (("type", type), ("entity_id", entity_id)) if v is not None}
        if self.writable:
            return self.all("Event", **filters)

        def grouped():
            log = self.all("Event")
            by_type: dict[str, list[dict]] = {}
            by_entity: dict[str, list[dict]] = {}
            for e in log:
                by_type.setdefault(e.get("type"), []).append(e)
                by_entity.setdefault(e.get("entity_id"), []).append(e)
            return log, by_type, by_entity
        log, by_type, by_entity = self.memo("events", grouped)
        if type is not None and entity_id is not None:
            return [e for e in by_entity.get(entity_id, ()) if e.get("type") == type]
        if entity_id is not None:
            return list(by_entity.get(entity_id, ()))
        if type is not None:
            return list(by_type.get(type, ()))
        return list(log)

    def out(self, entity_id: str, rel: str | None = None, label: str | None = None) -> list[dict]:
        return self._edges(entity_id, rel, label, outgoing=True)

    def inc(self, entity_id: str, rel: str | None = None, label: str | None = None) -> list[dict]:
        return self._edges(entity_id, rel, label, outgoing=False)

    def _edges(self, entity_id: str, rel: str | None, label: str | None, outgoing: bool) -> list[dict]:
        label = label or label_of(entity_id)
        edge = f":{RELATIONS[rel].edge}" if rel else ""
        # both directions start from the record's indexed id: written as (b)-[e]->(a {id}), an incoming match scans
        pattern = f"(a:{label} {{id: $id}})-[e{edge}]->(b)" if outgoing else f"(a:{label} {{id: $id}})<-[e{edge}]-(b)"
        rows = self.q(f"MATCH {pattern} RETURN type(e) AS t, b.id AS other, labels(b) AS l, properties(e) AS p",
                      id=entity_id)
        by_edge = {r.edge: name for name, r in RELATIONS.items()}
        out = [{"rel": by_edge.get(r["t"], r["t"].lower()), "id": r["other"], "label": (r["l"] or ["?"])[0],
                **(r["p"] or {})} for r in rows]
        return sorted(out, key=lambda e: (e["rel"], _sort_key(e["id"])))

    def meta(self) -> dict:
        ids = self.txn.get_nodes_by_label("Meta")
        if len(ids) != 1:
            raise RLError("CORRUPT", f"expected one Meta record, found {len(ids)}")
        rows = self.q("MATCH (m:Meta) RETURN properties(m) AS p")
        return dict(rows[0]["p"])

    # -- writes ----------------------------------------------------------------------------------------------

    def _need_write(self) -> None:
        if not self.writable:
            raise RLError("INTERNAL", "write attempted in a read transaction")

    def _meta_node(self) -> int:
        return self.txn.get_nodes_by_label("Meta")[0]

    def set_meta(self, **values: Any) -> None:
        self._need_write()
        nid = self._meta_node()
        for key, value in values.items():
            self.txn.set_property(nid, key, value)

    def next_id(self, label: str, prefix: str | None = None) -> str:
        """Counters live in Meta, so ids are never reused even when records are rejected."""
        self._need_write()
        entity = ENTITIES[label]
        prefix = prefix or entity.prefix
        key = f"seq_{prefix}"
        nid = self._meta_node()
        value = (self.txn.get_property(nid, key) or 0) + 1
        self.txn.set_property(nid, key, value)
        return f"{prefix}-{value:0{entity.width}d}"

    def create(self, label: str, props: dict) -> dict:
        self._need_write()
        entity = ENTITIES[label]
        stamp = now_utc()
        record = {"created_at": stamp, "updated_at": stamp, **props}
        missing = [k for k, f in entity.fields.items() if f.required and record.get(k) is None]
        if missing:
            raise RLError("INVALID", f"{label} requires {', '.join(missing)}")
        if self._node(label, record["id"]) is not None:
            raise RLError("CONFLICT", f"{record['id']} already exists")
        encoded = {k: _encode(label, k, v) for k, v in record.items()}
        self.txn.create_node(labels=[label], properties={k: v for k, v in encoded.items() if v is not None})
        return _decode(label, {k: v for k, v in encoded.items() if v is not None})

    def update(self, entity_id: str, changes: dict, label: str | None = None) -> dict:
        self._need_write()
        label = label or label_of(entity_id)
        nid = self._node(label, entity_id)
        if nid is None:
            raise RLError("NOT_FOUND", f"{entity_id} does not exist")
        entity = ENTITIES[label]
        for key, value in {**changes, "updated_at": now_utc()}.items():
            if key == "id":
                raise RLError("INVALID", "record ids are immutable")
            if value is None and entity.fields.get(key, None) is not None and entity.fields[key].required:
                raise RLError("INVALID", f"{label}.{key} is required")
            self.txn.set_property(nid, key, _encode(label, key, value))
        return self.get(entity_id, label)

    def link(self, rel: str, source: str, target: str, source_label: str | None = None,
             target_label: str | None = None, **props: Any) -> None:
        self._need_write()
        spec = RELATIONS[rel]
        s_label, t_label = source_label or label_of(source), target_label or label_of(target)
        if s_label not in spec.sources or t_label not in spec.targets:
            raise RLError("INVALID", f"{rel} links {'/'.join(spec.sources)} to {'/'.join(spec.targets)}; "
                                     f"got {source} ({s_label}) -> {target} ({t_label})")
        s, t = self._node(s_label, source), self._node(t_label, target)
        if s is None or t is None:
            raise RLError("NOT_FOUND", f"{source if s is None else target} does not exist")
        if source == target:
            raise RLError("INVALID", f"{rel} cannot link {source} to itself")
        existing = [e for e in self.out(source, rel, s_label) if e["id"] == target]
        bound = {k: props.get(k) for k in ("revision", "source_revision")} if spec.revision_bound else {}
        same = [e for e in existing if all(e.get(k) == v for k, v in bound.items())]
        # linked again (a revision-bound relation: at the same revisions): the edge takes the new description
        # (assessment, locator, note)
        if same:
            changed = {k: v for k, v in props.items() if k not in bound and v is not None and same[0].get(k) != v}
            if changed:
                where = " AND ".join(f"e.{k} = ${k}" if v is not None else f"e.{k} IS NULL" for k, v in bound.items())
                self.q(f"MATCH (a:{s_label} {{id: $s}})-[e:{spec.edge}]->(b:{t_label} {{id: $t}})"
                       + (f" WHERE {where}" if where else "")
                       + f" SET {', '.join(f'e.{k} = $new_{k}' for k in changed)}", s=source, t=target,
                       **{k: v for k, v in bound.items() if v is not None},
                       **{f"new_{k}": v for k, v in changed.items()})
            return
        if spec.acyclic and self.reachable(target, t_label, rel, source):
            raise RLError("CONFLICT", f"{rel} {source} -> {target} would create a cycle")
        clean = {k: v for k, v in props.items() if v is not None}
        self.txn.create_edge(s, t, spec.edge, properties=clean or None)

    def unlink(self, rel: str, source: str, target: str) -> None:
        """Remove a relation; only for one recorded by mistake (an attempt bound to a wrong job id)."""
        self._need_write()
        spec = RELATIONS[rel]
        self.txn.delete_edge(self._node(label_of(source), source), self._node(label_of(target), target), spec.edge)

    def reachable(self, start: str, start_label: str, rel: str, goal: str) -> bool:
        seen, frontier = {start}, [(start, start_label)]
        while frontier:
            node, label = frontier.pop()
            if node == goal:
                return True
            for e in self.out(node, rel, label):
                if e["id"] not in seen:
                    seen.add(e["id"])
                    frontier.append((e["id"], e["label"]))
        return False

    def event(self, type_: str, entity_id: str | None = None, summary: str = "", limit: int | None = 500) -> str:
        """Append an event to the log; returns its id (the instance a dialog, for one, is told apart by). A summary is cut
        at `limit` characters (None: kept whole, for an event whose text is the fact, such as what a dispatch said to do
        with the raw artifacts)."""
        eid = self.next_id("Event")
        self.create("Event", {"id": eid, "seq": int(eid.split("-")[1]), "type": type_, "entity_id": entity_id,
                              "actor": self.actor, "summary": summary if limit is None else summary[:limit]})
        return eid

    def request(self, op: str, request_id: str, digest: str) -> dict | None:
        """Return the stored result of a repeated request; refuse the same id with different content."""
        found = self.get(f"{op}:{request_id}", "Request")
        if found is None:
            return None
        if found["digest"] != digest:
            raise RLError("CONFLICT", f"request_id {request_id!r} was already used for different {op} content; "
                                      "use a new request_id for a new, legitimate record", previous=found["result"])
        return found["result"]

    def remember(self, op: str, request_id: str, digest: str, result: dict) -> None:
        self.create("Request", {"id": f"{op}:{request_id}", "op": op, "request_id": request_id, "digest": digest,
                                "result": result})


def id_order(ref: str) -> tuple:
    """The order of record ids by their numbers (RV-9999 before RV-10000); compare ids with this, never as text."""
    return _sort_key(ref)


def _sort_key(ref: str) -> tuple:
    """Record ids by their numbers (H-0002 before H-0010, DOC-0003@2 after DOC-0003); labels by the number at each
    level: H2.9 before H2.10, a hypothesis before the ones under it, and the experiments anchored at a hypothesis
    (EH2.1/3) before those anchored under it (EH2.1.1/1)."""
    m = LABEL_RE.match(ref)
    if m:
        kind = "EH" if ref.startswith("EH") else "H"
        path, _, n = m["label"][len(kind):].partition("/")
        return ((1, 0, kind), *((0, int(x), "") for x in path.split(".")), *([(-1, int(n), "")] if n else []),
                *([(-2, int(m["rev"]), "")] if m["rev"] else []))
    parts = ref.replace("@", "-").split("-")
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts)


class Store:
    def __init__(self, project: Project, actor: str = "agent", read_only: bool = False):
        self.project = project
        self.path = project.db_path
        self.actor = actor
        self.read_only = read_only  # rl --read-only: no upgrade, no write, and nothing created for the lock
        self.newer: int | None = None  # the schema of a project written by a newer plugin (read only here)
        self.upgraded: dict | None = None  # what the automatic upgrade did when this store opened an older one
        self._checked = False

    @staticmethod
    def create(project: Project, title: str | None = None, meta: dict | None = None) -> None:
        """A new database, on the loaded engine, with its Meta record and the storage-format marker. A new project
        gets a random project_id and the branch prefix that carries it (design 2026-12-01, D2); meta, when given,
        is the whole Meta record as it was (a snapshot restore: nothing is added to it)."""
        switch.engine_check()
        path = project.db_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with Store(project)._lock(exclusive=True):  # two first starts: the one that comes second finds the records made
            if path.exists() or path.with_name(path.name + "-wal").exists():
                raise RLError("CONFLICT", f"database already exists: {path}")
            Store._build(project, title, meta)
        switch.write_format(project, RECORDS_FORMAT)

    @staticmethod
    def _build(project: Project, title: str | None, meta: dict | None) -> None:
        path = project.db_path
        with Database(path, create=True) as db:
            for label in ENTITIES:
                db.create_node_property_index(label, "id")
            for label, prop in EXTRA_INDEXES:
                db.create_node_property_index(label, prop)
            with db.write() as txn:
                stamp = now_utc()
                project_id = secrets.token_hex(6)
                txn.create_node(labels=["Meta"], properties=dict(meta) if meta is not None else {
                    "schema_version": SCHEMA_VERSION, "data_version": 0, "last_build": build(),
                    "created_at": stamp, "updated_at": stamp, "title": title or project.root.name,
                    "project_id": project_id, "branch_prefix": f"sr/{project_id}/"})
                txn.commit()

    def _lock_file(self) -> int | None:
        """The lock file, opened. --read-only creates nothing: an existing one is opened for reading, which a shared
        lock needs, and a missing one is not made (no writer has used it)."""
        if self.read_only:
            try:
                return os.open(self.project.lock_path, os.O_RDONLY)
            except FileNotFoundError:
                return None
        self.project.state_dir.mkdir(parents=True, exist_ok=True)
        return os.open(self.project.lock_path, os.O_RDWR | os.O_CREAT, 0o644)

    def _gate_file(self) -> int | None:
        """The gate in front of the lock (design 2026-11-30 bugfix 010-012, 2.2). --read-only uses an existing one
        and makes none."""
        path = self.project.state_dir / "write.gate"
        if self.read_only:
            try:
                return os.open(path, os.O_RDONLY)
            except FileNotFoundError:
                return None
        return os.open(path, os.O_RDWR | os.O_CREAT, 0o644)

    def _wait(self, fd: int, mode: int, deadline: float, start: float, exclusive: bool, data: int) -> None:
        while True:
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise RLError("LOCKED", f"the research store stayed busy: waited {time.monotonic() - start:.0f}s "
                                            f"to {'write' if exclusive else 'read'}; {_holder(data)}. Nothing was "
                                            "written; run the command again (it is not retried, since running it "
                                            f"twice could write twice). Lock file: {self.project.lock_path}") from None
                time.sleep(0.05)

    @contextmanager
    def _lock(self, exclusive: bool, timeout: float | None = None) -> Iterator[None]:
        """The process lock: shared for reads, exclusive for writes, with writers first: a writer takes the gate
        (write.gate) before the lock and keeps it while it writes; a reader passes the gate (shared) on its way to the
        lock and leaves it at once. So readers that come while a writer waits queue behind it; the writer waits only
        for the readers already in. One deadline (timeout, LOCK_TIMEOUT_S by default) covers both. The writer holding
        the lock notes itself in the lock file (process, host, command, since when), so one that waits in vain can
        say who held it."""
        fd = self._lock_file()
        if fd is None:
            yield
            return
        gate, held = None, False
        try:
            gate = self._gate_file()
            start = time.monotonic()
            deadline = start + (LOCK_TIMEOUT_S if timeout is None else timeout)
            mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
            if gate is not None:
                self._wait(gate, mode, deadline, start, exclusive, fd)
            self._wait(fd, mode, deadline, start, exclusive, fd)
            if gate is not None and not exclusive:
                os.close(gate)  # a reader leaves the gate once it is in
                gate = None
            held = exclusive
            if held:
                note = {"pid": os.getpid(), "host": socket.gethostname(), "since": now_utc(),
                        "command": " ".join(["rl", *sys.argv[1:4]])}
                os.ftruncate(fd, 0)
                os.pwrite(fd, json.dumps(note).encode("utf-8"), 0)
            token = LOCK_HELD.set(LOCK_HELD.get() + 1)
            try:
                yield
            finally:
                LOCK_HELD.reset(token)
        finally:
            if held:
                os.ftruncate(fd, 0)
            os.close(fd)  # closing releases the lock, then the gate
            if gate is not None:
                os.close(gate)

    @contextmanager
    def _open(self, write: bool, until: float | None = None) -> Iterator[Database]:
        """until: the time.monotonic() by which the caller's whole wait for the records ends (the retry for a database
        another process holds open stops there if that is sooner than OPEN_RETRY_S)."""
        if not self.path.exists():
            raise RLError("NO_PROJECT", f"no research database at {self.path}: the project has not started; "
                                        "run `rl start --plan <plan.md>` in a terminal")
        switch.engine_check()  # the library this process loaded is the locked one, before the records are opened
        deadline = min(time.monotonic() + OPEN_RETRY_S, until if until is not None else float("inf"))
        while True:
            db = Database(self.path, read_only=not write)
            try:
                db.open()
                break
            except LatticeDatabaseLockedError:
                if time.monotonic() > deadline:
                    raise RLError("LOCKED", f"the database stayed open in another process for {OPEN_RETRY_S:.0f}s, "
                                            f"one that does not take the research store's lock: {self.path}") from None
                time.sleep(0.05)
            except LatticeError as exc:  # LatticeIOError: also what an older library says to a newer one's file
                from . import launch
                pin, _ = launch.read_pin(self.project)
                raise RLError("OPEN_FAILED", f"the records could not be opened ({type(exc).__name__}: {exc}). They "
                                             "may have been written by a newer smooth-research whose records "
                                             f"library this one cannot open (this CLI: LatticeDB "
                                             f"{switch.ENGINE_VERSION}, record format {SCHEMA_VERSION}); the "
                                             "project runs on " + (f"{pin}: run that rl" if pin else "the plugin "
                                             "its pin (research/state/rl) names, or the newest one") + ". Otherwise "
                                             f"the file {self.path} is damaged: its copy is in "
                                             "research/state/backups/") from exc
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _budget(timeout: float | None) -> float:
        """The time.monotonic() by which a read or a write must have the records: its timeout (LOCK_TIMEOUT_S by default)
        counted once for everything it waits for (the check of the format, the lock, the open), not again for each."""
        return time.monotonic() + (LOCK_TIMEOUT_S if timeout is None else timeout)

    @staticmethod
    def _left(until: float) -> float:
        return max(0.05, until - time.monotonic())

    def _ready(self, timeout: float | None = None, until: float | None = None, choose_rl: bool = False) -> None:
        """Once per store: an older project is upgraded in place (upgrade.migrate); a newer one is only read.
        timeout: the caller's wait for the lock (the upgrade itself takes as long as it takes); until: the end of the
        caller's whole wait (time.monotonic()), which the check shares with the lock and the open that follow, and with
        the upgrade's own wait for the lock and its opens (one deadline, design 2026-12-01, A7: not a new budget each)."""
        if self._checked:
            return
        with self._lock(exclusive=False, timeout=timeout), self._open(write=False, until=until) as db, db.read() as txn:
            version = Tx(txn, False, self.actor).meta().get("schema_version")
        if not isinstance(version, int):
            raise RLError("CORRUPT", f"the research database has no schema version: {self.path}")
        if version < MIN_SCHEMA_VERSION:
            raise RLError("UNSUPPORTED", f"this project was made before the 2026-11 redesign (record format {version}; "
                                         f"this plugin opens format {MIN_SCHEMA_VERSION} and later). Continue it "
                                         "with the plugin version that made it, or start a new project from its "
                                         "plan (rl init, then rl start --plan <plan>); its records are not carried over")
        if version < SCHEMA_VERSION:
            if self.read_only:
                raise RLError("READ_ONLY", f"the records are in format {version} and this CLI reads format "
                                           f"{SCHEMA_VERSION}, after upgrading them in place, which --read-only does "
                                           "not do. Run rl upgrade without --read-only (it keeps a copy of the old "
                                           "database), or read them with the plugin version that wrote them")
            self.upgraded = migrate(self, timeout, until, choose_rl=choose_rl)
        elif version > SCHEMA_VERSION:
            self.newer = version
        elif not self.read_only and switch.unfinished(self.project):
            try:
                migrate(self, timeout, until)  # a switch that stopped after its commit: the marker, the record (step 5)
            except OSError:
                pass  # state files that cannot be written now (a read-only checkout): the next command tries again
        self._checked = True

    @contextmanager
    def read(self, timeout: float | None = None, *, choose_rl: bool = False) -> Iterator[Tx]:
        """One consistent read. timeout: how long to wait for the records in all (LOCK_TIMEOUT_S by default): the format
        check, the lock and the open share it. choose_rl: a migration also chooses this build's launcher."""
        until = self._budget(timeout)
        self._ready(self._left(until), until, choose_rl=choose_rl)
        with self._lock(exclusive=False, timeout=self._left(until)), self._open(write=False, until=until) as db, \
                db.read() as txn:
            tx = Tx(txn, False, self.actor, self.project)
            if self.project.branch_prefix is None:
                self.project.branch_prefix = tx.meta().get("branch_prefix") or "sr/"
            yield tx

    @contextmanager
    def write(self, timeout: float | None = None) -> Iterator[Tx]:
        """One atomic write: everything inside commits together or not at all. timeout: how long to wait for the
        lock (LOCK_TIMEOUT_S by default)."""
        if self.read_only:
            raise RLError("READ_ONLY", "this command records something, and --read-only writes nothing: nothing was "
                                       "written")
        until = self._budget(timeout)
        self._ready(self._left(until), until)
        if self.newer:
            raise RLError("UNSUPPORTED", f"this project was written by a newer smooth-research (record format "
                                         f"{self.newer}; this CLI writes {SCHEMA_VERSION}): it can still be read, "
                                         "but writes need the newer plugin. Update the plugin; nothing was written")
        with self._lock(exclusive=True, timeout=self._left(until)), self._open(write=True, until=until) as db, \
                db.write() as txn:
            tx = Tx(txn, True, self.actor, self.project)
            meta = tx.meta()
            self.project.branch_prefix = meta.get("branch_prefix") or "sr/"
            found = meta.get("schema_version")
            if isinstance(found, int) and found > SCHEMA_VERSION:  # upgraded by a newer plugin since this one looked
                raise RLError("UNSUPPORTED", f"this project was upgraded by a newer smooth-research meanwhile (record "
                                             f"format {found}; this CLI writes {SCHEMA_VERSION}): writes need the "
                                             "newer plugin. Update the plugin; nothing was written")
            yield tx
            tx.set_meta(data_version=meta["data_version"] + 1, updated_at=now_utc())
            txn.commit()
