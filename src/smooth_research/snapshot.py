"""Consistent export and restore. Restore rebuilds records only: it never queries, starts or retries work."""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from latticedb import Database

from . import documents, gitops, switch
from .project import CONFIG_NAME, Project, load_config
from .schema import ENTITIES, SCHEMA_VERSION
from .store import Store, Tx
from .util import RLError, atomic_write, digest_file

FORMAT = "smooth-research-snapshot/1"


def export(store: Store, out: str | None = None, records_only: bool = False) -> dict:
    """A snapshot directory: snapshot.json (records, relations and meta from one read), the sealed documents and
    the configuration. records_only prints what snapshot.json would hold instead, and writes nothing.

    The snapshot is complete or there is none (design 12-01, F9): a project written by a newer plugin has records
    this CLI does not know, so it makes no snapshot of it; a sealed object that is missing or changed is named and
    nothing is written; the directory is built beside its destination and renamed into place, so two exports that
    meet in one directory cannot mix, and the one that comes second says so."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if records_only and out:
        raise RLError("INVALID", "--records-only prints the records; it writes no directory (--out)")
    target = Path(out) if out else None if records_only else store.project.dir("snapshots") / f"{stamp}-{os.getpid()}"
    if not records_only and target.exists() and any(target.iterdir()):
        raise RLError("CONFLICT", f"snapshot directory {target} is not empty")
    with store.read() as tx:  # one read transaction: nodes, edges and meta from the same state
        meta = tx.meta()
        nodes = {label: [r["p"] for r in tx.q(f"MATCH (n:{label}) RETURN properties(n) AS p")] for label in ENTITIES}
        edges = [{"source": r["s"], "source_label": r["sl"][0], "edge": r["t"], "target": r["d"],
                  "target_label": r["dl"][0], "props": r["p"] or {}}
                 for label in ENTITIES
                 for r in tx.q(f"MATCH (a:{label})-[e]->(b) RETURN a.id AS s, labels(a) AS sl, type(e) AS t, "
                               "b.id AS d, labels(b) AS dl, properties(e) AS p")]
        revisions = tx.all("DocRevision")
    found = meta.get("schema_version")  # the Meta of this very read: an upgrade that came between the format check and it
    newer = found if isinstance(found, int) and found > SCHEMA_VERSION else store.newer  # is seen too
    if newer:
        raise RLError("UNSUPPORTED", f"this project was written by a newer smooth-research (record format {newer}; "
                                     f"this CLI writes {SCHEMA_VERSION}): it can read the records, but a snapshot of them "
                                     "would lack what only the newer one knows. Export with the newer plugin; nothing "
                                     "was written")
    payload = {"format": FORMAT, "exported_at": stamp, "schema_version": SCHEMA_VERSION, "meta": meta,
               "nodes": nodes, "edges": edges}
    if records_only:
        return {"snapshot": payload, "summary": json.dumps(payload, ensure_ascii=False, indent=1)}
    bad = []
    for rev in revisions:  # the sealed documents are part of the snapshot: all there, as sealed, or none is made
        source = store.project.abs(rev["object_path"])
        if not source.is_file():
            bad.append(f"{rev['id']} ({rev['object_path']}): missing")
        elif digest_file(source) != rev["digest"]:
            bad.append(f"{rev['id']} ({rev['object_path']}): does not match its digest")
    if bad:
        raise RLError("CORRUPT", f"{len(bad)} sealed object(s) are missing or changed, so no complete snapshot can be "
                                 f"made: {'; '.join(bad[:8])}{' …' if len(bad) > 8 else ''}. Nothing was written "
                                 "(rl export --records-only prints the records alone)")
    target.parent.mkdir(parents=True, exist_ok=True)
    work = target.parent / f".{target.name}.part-{os.getpid()}-{time.time_ns()}"
    try:
        shutil.rmtree(work, ignore_errors=True)
        objects = work / "objects"
        objects.mkdir(parents=True)
        for rev in revisions:
            source = store.project.abs(rev["object_path"])
            if not (objects / source.name).exists():
                shutil.copyfile(source, objects / source.name)
        shutil.copyfile(store.project.root / CONFIG_NAME, work / CONFIG_NAME)
        atomic_write(work / "snapshot.json", json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8"),
                     shared=True)
        for rev in revisions:  # what was copied is what was sealed
            if digest_file(objects / store.project.abs(rev["object_path"]).name) != rev["digest"]:
                raise RLError("CORRUPT", f"{rev['id']}'s object changed while it was copied: nothing was written; "
                                         "export again")
        try:
            os.rename(work, target)  # onto nothing or an empty directory; another export that got there first stays
        except OSError as exc:
            raise RLError("CONFLICT", f"snapshot directory {target} was written by another export meanwhile "
                                      f"({exc.strerror}): this export wrote nothing; use another --out") from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)
    count = sum(len(v) for v in nodes.values())
    return {"path": str(target), "summary": f"snapshot {store.project.rel(target)}: {count} records, {len(edges)} "
                                             f"relations, {len(revisions)} sealed documents, data_version {meta['data_version']}"}


def _free_name(path: Path, tag: str) -> Path:
    """A name beside path for what is put aside, that no earlier restore used: path.<tag>, then path.<tag>.1, .2 …"""
    aside, n = path.with_name(f"{path.name}.{tag}"), 0
    while aside.exists():
        n += 1
        aside = path.with_name(f"{path.name}.{tag}.{n}")
    return aside


def restore(snapshot: str, into: str) -> dict:
    """Rebuild a project from a snapshot into a directory that has no research database yet; what the directory holds
    (a .git, the user's files, a configuration) stays. The library is built beside its place and renamed there last
    (design 12-01, F9), after the sealed objects are in: a restore that fails before then leaves no database, and can be
    run again."""
    source = Path(snapshot)
    data = json.loads((source / "snapshot.json").read_text(encoding="utf-8"))
    version = data.get("schema_version")
    if data.get("format") != FORMAT or not isinstance(version, int):
        raise RLError("UNSUPPORTED", f"{snapshot} is not a smooth-research snapshot ({data.get('format')})")
    if version > SCHEMA_VERSION:
        raise RLError("UNSUPPORTED", f"{snapshot} was written by a newer smooth-research (record format {version}; "
                                     f"this CLI writes {SCHEMA_VERSION}): restore it with the newer plugin")
    kept = data.get("meta", {}).get("schema_version")
    if isinstance(kept, int) and kept > version:  # exported while the records were upgraded: it lacks what the newer knew
        raise RLError("CORRUPT", f"{snapshot} says record format {version} but its Meta is in format {kept}: it was "
                                 "exported while the project was upgraded and is not whole; export it again")
    root = Path(into).resolve()
    root.mkdir(parents=True, exist_ok=True)
    # the configuration the project will have: the one the directory holds, else the snapshot's. Nothing is put in the
    # directory until the snapshot is known whole, and the configuration goes in with the library (review point 3): a
    # restore that stops early leaves nothing that a later one would take for the user's own
    own_config = (root / CONFIG_NAME).exists()
    if not own_config and not (source / CONFIG_NAME).is_file():
        raise RLError("CORRUPT", f"{snapshot} is not whole: it has no {CONFIG_NAME}; nothing was restored")
    project = Project(root, load_config(root if own_config else source, remember=False))
    if project.db_path.exists():
        raise RLError("CONFLICT", f"{root} already has a research database; restore into a new directory")
    sealed = {rev["object_path"].rsplit("/", 1)[-1]: rev for rev in data["nodes"].get("DocRevision", [])}
    for name, rev in sealed.items():  # the snapshot itself is whole: every object there, as it was sealed
        obj = source / "objects" / name
        if not obj.is_file() or digest_file(obj) != rev["digest"]:
            raise RLError("CORRUPT", f"{snapshot} is not whole: the object of {rev['id']} ({name}) is "
                                     f"{'missing' if not obj.is_file() else 'not what was sealed'}; nothing was restored")
    work = root / f".restore-{os.getpid()}-{time.time_ns()}"  # beside the place it goes to: the same file system
    shutil.rmtree(work, ignore_errors=True)
    stray: list[str] = []
    moved: set[Path] = set()
    try:
        shadow = Project(work, project.config)
        # the Meta record as the snapshot had it, and nothing added to it: a project restored from an older snapshot
        # gets its project_id from the migration like one upgraded in place, a restored schema 9 keeps its own (it is
        # the same project, continued)
        Store.create(shadow, meta={**data["meta"], "schema_version": version})
        with Database(shadow.db_path) as db, db.write() as txn:
            ids = {}
            for label, rows in data["nodes"].items():
                for props in rows:
                    node = txn.create_node(labels=[label], properties=props)
                    ids[(label, props["id"])] = node.id
            for e in data["edges"]:
                txn.create_edge(ids[(e["source_label"], e["source"])], ids[(e["target_label"], e["target"])],
                                e["edge"], properties=e["props"] or None)
            txn.commit()
        with Database(shadow.db_path, read_only=True) as db, db.read() as txn:  # as restored, before any upgrade
            check = Tx(txn, False, "restore")
            restored = check.meta()["data_version"]
            counts = {label: len(check.q(f"MATCH (n:{label}) RETURN n.id AS id")) for label in ENTITIES}
        if restored != data["meta"]["data_version"]:
            raise RLError("CORRUPT", "restored data_version differs from the snapshot")
        wrong = [f"{label}: {counts[label]} of {len(rows)}" for label, rows in data["nodes"].items()
                 if label in counts and counts[label] != len(rows)]
        if wrong:
            raise RLError("CORRUPT", f"the restored records differ from the snapshot's ({'; '.join(wrong)}): nothing "
                                     "was restored; run it again")
        # published under the project's own write lock, so that a restore that comes meanwhile waits and then finds the
        # library: the sealed objects first (an object already there is reused when it is the one sealed, and put
        # aside, said, when it is another), then the configuration, then the library, last, and its storage-format
        # marker. What a restore put aside stays, and a later restore says so.
        with Store(project, "restore")._lock(exclusive=True):
            if project.db_path.exists():
                raise RLError("CONFLICT", f"{root} got a research database meanwhile (another restore?): nothing was "
                                          "replaced")
            wal_there = project.db_path.with_name(project.db_path.name + "-wal")
            if wal_there.exists():  # a log with no library (a restore that was killed between its two links): kept
                aside = _free_name(wal_there, "stray")
                os.replace(wal_there, aside)
                stray.append(f"{project.rel(wal_there)} was there without a database: kept as {project.rel(aside)}")
            project.objects_dir.mkdir(parents=True, exist_ok=True)
            for name, rev in sealed.items():
                dst = project.objects_dir / name
                if dst.exists() and digest_file(dst) != rev["digest"]:
                    aside = _free_name(dst, f"not-{rev['digest'][:12]}")  # never one an earlier restore used
                    os.replace(dst, aside)
                    stray.append(f"{project.rel(dst)} held other content than {rev['id']} sealed: kept as "
                                 f"{project.rel(aside)}")
                    moved.add(aside)
                if not dst.exists():  # copied whole beside its place, as sealed, and renamed in: no half object
                    part = dst.with_name(f".{dst.name}.part-{os.getpid()}")
                    try:
                        shutil.copyfile(source / "objects" / name, part)
                        if digest_file(part) != rev["digest"]:  # the snapshot changed since it was checked
                            raise RLError("CORRUPT", f"the object of {rev['id']} ({name}) changed while it was copied "
                                                     "(is the snapshot still being written?): nothing was published; "
                                                     "run it again when it is whole")
                        part.chmod(0o444)
                        os.replace(part, dst)
                    finally:
                        part.unlink(missing_ok=True)
            for earlier in sorted(project.objects_dir.glob("*.not-*")):
                if earlier not in moved:
                    stray.append(f"{project.rel(earlier)} was put aside by an earlier restore: other content than the "
                                 "sealed object's")
            if not (root / CONFIG_NAME).exists():
                atomic_write(root / CONFIG_NAME, (source / CONFIG_NAME).read_bytes(), shared=True)  # whole or not there
            elif (source / CONFIG_NAME).is_file() and (root / CONFIG_NAME).read_bytes() != (source / CONFIG_NAME).read_bytes():
                # the directory's own stays (it may be the user's, or what an earlier restore of another snapshot left):
                # said, with where the snapshot's is, so that the one in use is a choice
                stray.append(f"{CONFIG_NAME} was there already and is kept: it differs from the snapshot's "
                             f"({source / CONFIG_NAME}); copy that over it to take the snapshot's settings")
            # the library goes in last, and onto nothing: a link is made only where there is no file
            try:
                wal = shadow.db_path.with_name(shadow.db_path.name + "-wal")
                if wal.exists():
                    os.link(wal, wal_there)
                os.link(shadow.db_path, project.db_path)
            except FileExistsError as exc:
                raise RLError("CONFLICT", f"{root} got a research database meanwhile, or a file of one is in "
                                          "research/state/: nothing was replaced; look at what is there, then run "
                                          "this again") from exc
            switch.write_format(project)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    store = Store(project, "restore")  # an older snapshot is upgraded on this first open
    with store.read() as tx:
        check = documents.verify(tx, project)
    from .pack import build
    from .roles import parse
    pack = build(store, parse("coordinator"))
    problems = check["problems"]
    return {"project": str(root), "problems": problems, "kept": stray,
            "summary": f"restored into {root} (data_version {restored}); sealed documents: "
                       + ("all verified" if not problems else f"PROBLEMS: {problems}")
                       + "".join(f"\n{line}" for line in stray)
                       + (f"\nrecords upgraded from format {version} to {SCHEMA_VERSION}; see rl upgrade"
                          if store.upgraded else "")
                       + "\nNothing was queried or restarted. Check unknown attempts with your execution tool."
                       + "\nThis copy continues the project it came from (same project id): running it beside the "
                         "original in the same repository or workspace is not supported.\n\n"
                       + pack["summary"]}


def doctor(store: Store) -> dict:
    """Integrity check: sealed objects, unregistered objects left by an interrupted seal, and run records."""
    with store.read() as tx:
        check = documents.verify(tx, store.project)
        dangling = []
        for att in tx.all("Attempt"):
            if not tx.get(att["run_id"], "Run"):
                dangling.append(f"{att['id']} points to missing {att['run_id']}")
        for res in tx.all("Result"):
            for v in res.get("verification") or []:
                if not (v.get("path") and v.get("local_digest")):
                    continue
                # the file the import read, in this project: a task worktree's until it is merged and removed
                f = store.project.abs(v["path"])
                if v.get("read_at") == "task" and not Path(v["path"]).is_absolute():
                    try:
                        task = tx.require(tx.require(res["attempt_id"], "Attempt")["run_id"], "Run")["task_id"]
                        here = gitops.checkout_in(store.project, task) / v["path"]
                        f = here if here.is_file() else f
                    except RLError:
                        pass
                if f.is_file() and digest_file(f) != v["local_digest"]:
                    dangling.append(f"{res['id']}: {v['path']} changed since import ({f})")
    from .inbox import leftovers, unwatched
    with store.read() as tx:
        missed = unwatched(tx, store.project.config)
        left = leftovers(tx, store.project.config)
    dangling += [f"missed: {m}" for m in missed] + [f"left over: {m}" for m in left]
    lines = [f"{check['documents']} sealed object(s) checked"]
    lines += [f"problem: {p}" for p in check["problems"] + dangling]
    if check["unregistered_objects"]:
        lines.append("unregistered objects (an interrupted seal; harmless, re-run the command that sealed them): "
                     + ", ".join(check["unregistered_objects"]))
    from . import branches
    from .tasks import _owned, worktree_hint  # the worktrees and branches that ended tasks left (009 design 2.3; 2026-12-08, 3.6)
    with store.read() as tx:
        ended = [t for t in tx.all("Task") if t["state"] in ("accepted", "cancelled") and t.get("worktree")]
        owned = _owned(tx, store.project)
    kept = [(t["id"], hint) for t in ended if (hint := worktree_hint(store, t["id"]))]
    if kept:
        lines.append(f"worktrees and branches of finished tasks still there ({len(kept)}):")
        lines += [f"  {line}" for _, hint in kept for line in hint]
    from . import cleanups  # the files a finished route's cleanups kept, with nobody's release recorded (design 2026-12-08, 4.3)
    with store.read() as tx:
        held = [(r["id"], x) for r in tx.all("Task") if r["kind"] == "hypothesis" and r["state"] in ("accepted", "cancelled")
                for x in cleanups.release_lines(tx, cleanups.attempts_of(tx, cleanups.family(tx, r["id"])))]
    if held:
        lines.append(f"files kept by the cleanups of finished routes ({len(held)}):")
        lines += [f"  {tid}: {x}" for tid, x in held]
    kept_branches = [{"task": t["id"], "branch": t.get("branch") or gitops.branch_name(store.project, t["id"])}
                     for t in ended if gitops.target_tip(store.project, t.get("branch") or gitops.branch_name(store.project, t["id"]))]
    extra_worktrees: list[dict] = []
    merged: list[str] = []
    stale: list[str] = []
    try:  # what no task owns, and the records git keeps of worktrees that are gone (git only; never changes anything)
        found = branches.extras(store.project, owned, None)
        extra_worktrees = [{"path": e.name, "branch": e.branch} for e in found if e.kind == "worktree"]
        if found:
            lines.append(f"worktrees and branches no task of the records owns ({len(found)}):")
            lines += [f"  {x}" for x in branches.extra_lines(store.project, found, None, limit=None)]
        merged = branches.merged_branches(store.project)
        if merged:
            lines.append(f"branches the mainline holds entirely, which git branch -d deletes without losing a commit "
                         f"({len(merged)}): {', '.join(merged)}")
        stale = [str(w.path) for w in branches.prunable(store.project)]
        if stale:
            lines.append(f"worktrees whose directory is gone and git still records ({len(stale)}): {', '.join(stale)}; "
                         "git worktree prune clears the records, and with them any submodule repository kept under "
                         ".git/worktrees/<name>/modules/ (keep what you need first)")
    except RLError:
        pass
    return {**check, "record_problems": dangling, "kept_worktrees": [tid for tid, _ in kept],
            "kept_branches": kept_branches, "extra_worktrees": extra_worktrees, "merged_branches": merged,
            "prunable_worktrees": stale,
            "summary": "\n".join(lines)}
