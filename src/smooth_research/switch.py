"""The one-way switch of the records library, and the state files that go with it (design 2026-12-01, 2.2).

Record format 9 is written by LatticeDB 0.18; a file it wrote cannot be opened by LatticeDB 0.15, which every build up
to 0.7.0 runs. So moving a project from format 8 to 9 is a switch, not only a migration: it keeps a copy of the old
files, chooses the plugin that runs the project from then on, migrates the records in one transaction and leaves a
marker that tells every launcher the records are in the new storage format. The order, under the store's exclusive
lock (upgrade.migrate runs it):

1. the loaded native engine is the locked one (engine_check);
2. without a switch record: the backup (the whole set of database files, the pin, the project's pyproject.toml and
   uv.lock), then the switch record research/state/switch.json; with one (an interrupted switch), that backup and
   its original pin are kept;
3. the pin is written (this build);
4. the migration and the project.upgrade event commit in one transaction;
5. the format marker research/state/rl-format is written, and the switch record deleted.

Where it stops, the next command goes on: before the commit the records are still format 8 and the record is there, so
step 1 to 4 run again on the same backup; after it the records are format 9 and only step 5 remains (finish). A Python
exception before the commit puts the original pin back and deletes the record (abort). The marker is what bin/rl
reads: with the record there and no marker, no launcher touches the project's own environment.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .schema import ENGINE_VERSION, RECORDS_FORMAT, SCHEMA_VERSION
from .util import RLError, atomic_write, digest_file, now_utc

MARKER = "rl-format"  # research/state/: the storage format of the project's records (no file: 1, LatticeDB 0.15)
RECORD = "switch.json"  # research/state/: a switch in progress (its backup, original pin, target)
BACKUPS = "backups"  # research/state/
MANIFEST = "backup.json"  # in a backup directory, written last: a directory without it is not a backup
PROJECT_FILES = ("pyproject.toml", "uv.lock")  # the project's dependency files, kept with the backup

_engine_ok = False


def marker_path(project) -> Path:
    return project.state_dir / MARKER


def record_path(project) -> Path:
    return project.state_dir / RECORD


def read_format(project) -> int:
    """The storage format of the project's records: the marker's number; 1 without one (before the switch)."""
    try:
        return int(marker_path(project).read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return 1


def write_format(project, value: int = RECORDS_FORMAT) -> None:
    atomic_write(marker_path(project), f"{value}\n".encode())


def engine_check() -> None:
    """The native library this process loaded is exactly the locked LatticeDB. The package on disk may differ from
    what the process holds (an environment updated after it loaded 0.15 still reports 0.18 in its metadata), and
    LATTICE_LIB_PATH makes it load another library, so the loaded library itself is asked. Called before the records
    are first opened, to read or to write; once per process. A library that does not load, or is another version, is
    said as that, with how to mend it, and not as an unexpected error of the first open."""
    global _engine_ok
    if _engine_ok:
        return
    from . import launch
    fix = f"run `{launch.own_rl()} setup` to rebuild the environments" if launch.own_rl() else \
        "run the plugin's `bin/rl setup` to rebuild the environments"
    lib = os.environ.get("LATTICE_LIB_PATH")
    try:
        import latticedb
        found = latticedb.version()
    except Exception as exc:  # the native library did not load at all
        raise RLError("ENGINE", f"the LatticeDB native library did not load ({type(exc).__name__}: {exc})"
                                + (f"; LATTICE_LIB_PATH={lib} chooses the library: check that path, or unset it"
                                   if lib else "") + f"; nothing was written. This build needs LatticeDB "
                                                     f"{ENGINE_VERSION}: {fix}") from exc
    if found != ENGINE_VERSION:
        raise RLError("ENGINE", f"this process loaded LatticeDB {found}, and records in format {RECORDS_FORMAT} need "
                                f"exactly {ENGINE_VERSION}" + (f" (LATTICE_LIB_PATH={lib} chooses the library)"
                                                              if lib else "") + f"; nothing was written: {fix}")
    _engine_ok = True


# -- the switch record ----------------------------------------------------------------------------------------------


def read_record(project) -> dict | None:
    try:
        data = json.loads(record_path(project).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_record(project, record: dict) -> None:
    atomic_write(record_path(project), json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True).encode())


def clear_record(project) -> None:
    record_path(project).unlink(missing_ok=True)


def unfinished(project) -> bool:
    """A switch that stopped after its commit (its record is still there), or records in the new format without a
    marker: step 5 is left to do (finish)."""
    return record_path(project).exists() or read_format(project) < RECORDS_FORMAT


def needs_switch(project) -> bool:
    """The files are in an older storage format than this build writes."""
    return read_format(project) < RECORDS_FORMAT


# -- the backup -----------------------------------------------------------------------------------------------------


def _raw_pin(project) -> str | None:
    from . import launch
    try:
        return launch.pin_path(project).read_text(encoding="utf-8").splitlines()[0].strip() or None
    except (OSError, IndexError):
        return None


def _source_head(rl: str) -> dict | None:
    """Where a source checkout's bin/rl comes from and at which commit: what the backup keeps of a pin that points
    into a checkout, which rolls forward with it."""
    package = Path(rl).resolve().parent.parent
    package = package if (package / "pyproject.toml").is_file() else package.parent
    try:
        head = subprocess.run(["git", "-C", str(package), "rev-parse", "HEAD"], capture_output=True, text=True,
                              timeout=10)
    except (OSError, subprocess.SubprocessError):
        return {"path": str(package), "head": None}
    return {"path": str(package), "head": head.stdout.strip() or None if head.returncode == 0 else None}


def pin_info(project) -> dict:
    """The project's choice of rl as it stands: the pin text (None: there is none), the build behind it, and for a
    source checkout where it is and which commit."""
    from . import launch
    raw = _raw_pin(project)
    info: dict = {"pin": raw, "pin_build": None, "pin_source": None}
    if raw and Path(raw).exists():
        info["pin_build"] = launch.rl_build(raw)
        if info["pin_build"] == "dev":
            info["pin_source"] = _source_head(raw)
    return info


def old_entry(pin: str | None, last_build: str | None) -> str | None:
    """The immutable entry of the build that last used the records (dist/.builds/<host>-<id>/plugins/smooth-research/bin/rl,
    where scripts/build_plugins.py keeps every build), found from the pin that named it by a path of the layout it
    was built in. A pin of an earlier layout leads, through the link that took its place, to the newest build: the one
    this switch moves to. What a return points the pin at, since the pin's own path no longer leads to the old plugin
    (review point 5). None when there is no such entry."""
    if not pin or not last_build or last_build == "dev":
        return None
    parts = Path(pin).parts
    for i in range(len(parts) - 1, 0, -1):
        if parts[i] == "plugins" and i >= 2:
            entry = Path(*parts[:i - 1]) / ".builds" / f"{parts[i - 1]}-{last_build}" / Path(*parts[i:])
            return str(entry) if entry.is_file() else None
    return None


def plan_backup(project, version: int) -> Path:
    """The directory a backup is to go to: research/state/backups/schema-<n>-<time>-<pid>[-k], a name that is free (the
    caller holds the store's exclusive lock). Nothing is made: the switch record names it first, then make_backup makes
    it, so the record is the first durable step and the directory never exists without it."""
    root = project.state_dir / BACKUPS
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = f"schema-{version}-{stamp}-{os.getpid()}"
    for n in range(1, 1000):
        backup = root / (base if n == 1 else f"{base}-{n}")
        if not backup.exists():
            return backup
    raise RLError("CONFLICT", f"no free backup directory name under {root}")


def make_backup(project, version: int, extra: dict | None = None, into: Path | None = None) -> Path:
    """The backup: the whole set of database files (the main file and its write-ahead log), the project's pyproject.toml
    and uv.lock, and the manifest, which is written last: a directory without it is not a backup. into: the directory
    the switch record named (plan_backup; left from an attempt that stopped, it is made empty first), else a free one.
    extra goes into the manifest."""
    backup = into if into is not None else plan_backup(project, version)
    for leftover in backup.iterdir() if backup.exists() else ():
        shutil.rmtree(leftover) if leftover.is_dir() else leftover.unlink()
    (backup / "project").mkdir(parents=True, exist_ok=True)
    db = project.db_path
    files = {}
    for path in sorted(db.parent.glob(db.name + "*")):
        shutil.copy2(path, backup / path.name)
        files[path.name] = {"size": path.stat().st_size, "digest": digest_file(backup / path.name)}
    kept = {}
    for name in PROJECT_FILES:
        source = project.root / name
        if source.is_file():
            shutil.copy2(source, backup / "project" / name)
            kept[name] = digest_file(backup / "project" / name)
        else:
            kept[name] = None
    manifest = {"format": "smooth-research-backup/1", "created": now_utc(), "schema": version,
                "storage_format": read_format(project), "files": files, "project_files": kept, **(extra or {})}
    atomic_write(backup / MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True).encode())
    return backup


def backup_manifest(project, rel: str | None) -> dict | None:
    """The manifest of a backup directory that is whole (its manifest is there and every file it lists has its size),
    else None."""
    if not rel:
        return None
    backup = project.abs(rel)
    try:
        manifest = json.loads((backup / MANIFEST).read_text(encoding="utf-8"))
        whole = bool(manifest.get("files")) and all(
            (backup / name).is_file() and (backup / name).stat().st_size == meta["size"]
            for name, meta in manifest["files"].items())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return manifest if whole else None


def backup_complete(project, rel: str | None) -> bool:
    return backup_manifest(project, rel) is not None


# -- the steps ------------------------------------------------------------------------------------------------------


def begin(store, version: int, data_version: int | None = None) -> dict:
    """Steps 1 to 3 of a switch, under the exclusive lock: the engine, the switch record and the backup it names (or the
    record of the interrupted switch), the pin. Returns the record. Nothing is written when the engine is not the right
    one or when the process is not run by a plugin's bin/rl.

    The record is written first, naming the directory the backup goes to, so a switch that stopped has one backup and
    one original pin to go on from. A backup the records have moved on from (data_version: an older plugin, or a process
    that was already running, wrote after it was made; the records are as they are now, and that is what a return goes
    back to) is made again, in a new directory the record then names; the earlier one is listed with it."""
    from . import launch, upgrade
    project = store.project
    rl = launch.own_rl()
    why = launch.unusable(rl) if rl else "no plugin's bin/rl started this process"
    if why:
        raise RLError("UPGRADE_NEEDED",
                      f"this project's records are in format {version} (LatticeDB 0.15); this CLI writes format "
                      f"{SCHEMA_VERSION} (LatticeDB {ENGINE_VERSION}), which the older plugins cannot open. The step "
                      "is made by a plugin's own launcher: it keeps a copy of the old records, chooses the plugin "
                      f"that runs the project and checks the library. Run `<plugin>/bin/rl upgrade --use-this` "
                      f"({why}); `rl setup --link` puts an rl on PATH that runs the installed plugin's. Nothing was "
                      "written")
    engine_check()
    record = read_record(project)
    build = upgrade.build()
    if record is None:
        info = pin_info(project)
        last = upgrade.stored_meta(store).get("last_build")  # the plugin build that last used the records
        record = {"started": now_utc(), "from_schema": version, "backup": project.rel(plan_backup(project, version)),
                  **info, "last_build": last, "pin_entry": old_entry(info.get("pin"), last),
                  "target": rl, "target_build": build, "format": RECORDS_FORMAT}
        write_record(project, record)  # the first durable step: the intention, with the name of the directory it goes to
    else:
        record = {**record, "target": rl, "target_build": build, "format": RECORDS_FORMAT,
                  "resumed": int(record.get("resumed") or 0) + 1}
    manifest = backup_manifest(project, record.get("backup"))
    if manifest is None or (data_version is not None and manifest.get("data_version") != data_version):
        if manifest is not None:  # whole, but of records that have moved on: kept, and said; the new copy is named first
            record = {**record, "earlier_backups": [*(record.get("earlier_backups") or []), record["backup"]],
                      "backup": project.rel(plan_backup(project, version))}
            write_record(project, record)
        make_backup(project, version, {**{k: record.get(k) for k in ("pin", "pin_build", "pin_source", "last_build",
                                                                     "pin_entry")},
                                       "target": rl, "target_build": build, "data_version": data_version},
                    into=project.abs(record["backup"]))
    write_record(project, record)
    launch.write_pin(project, rl)
    return record


def abort(project, record: dict) -> None:
    """A Python exception before the commit: the original pin back (none, if there was none), the record deleted.
    The records are as they were; the backup stays."""
    from . import launch
    path = launch.pin_path(project)
    try:
        if record.get("pin"):
            atomic_write(path, (record["pin"] + "\n").encode())
        else:
            path.unlink(missing_ok=True)
    finally:
        clear_record(project)


def finish(project) -> None:
    """Step 5: the marker, then the record gone. Also repairs records in the new format that have no marker."""
    write_format(project)
    clear_record(project)


def describe(project, record: dict, last_build: str | None) -> str:
    """What the project.upgrade event says of the switch, from its record: where the copy is and where to point the pin to go
    back (first: an event's summary is cut short), the pin it replaced and the target."""
    pin = record.get("pin")
    text = (f"copy of the old database: {record.get('backup')}"
            + (f"; to go back, point the pin at {record['pin_entry']}" if record.get("pin_entry") else "")
            + (f" (an earlier copy, of records written to since: {', '.join(record['earlier_backups'])})"
               if record.get("earlier_backups") else "") + "; the pin before: "
            + (f"{pin} (build {record.get('pin_build') or 'not found'})" if pin else "none")
            + f"; now: {record.get('target')} (build {record.get('target_build')})")
    if record.get("pin_build") and last_build and record["pin_build"] != last_build:
        text += (f"; that pin's build differs from the one that last used the project ({last_build}): rebuilt in "
                 "place, or the plugin moved")
    return text
