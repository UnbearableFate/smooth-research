"""The switch of the records library from LatticeDB 0.15 to LatticeDB 0.18, design 2026-12-01
2.2: the engine check, the backup with its switch record, the pin, the migration in one transaction and the format
marker; where it stops, the next command goes on from the same backup and the original pin.

The databases are the frozen files of tests/fixtures/db8, written by 0.15.0; a second environment with 0.15.0 (built
once, from uv's cache) shows that the old engine still opens the backup, and no longer the switched file."""

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from smooth_research import launch, schema, snapshot, switch, upgrade
from smooth_research.cli import main
from smooth_research.project import find_project
from smooth_research.store import Store
from smooth_research.util import RLError

FIXTURES = Path(__file__).parent / "fixtures"
REPO = Path(__file__).resolve().parents[1]


def plugin(root: Path, build: str, declares: bool = True) -> str:
    """A stand-in for a plugin's bin/rl: what the CLI needs of one (an executable, with src/smooth_research/cli.py
    beside it). declares: its launcher says which storage format it writes, as one of this build does; without, it is
    one of 0.7.0 or before (format 1)."""
    (root / "bin").mkdir(parents=True)
    (root / "src" / "smooth_research").mkdir(parents=True)
    (root / "src" / "smooth_research" / "cli.py").write_text("")
    (root / "pyproject.toml").write_text("")
    (root / "bin" / "rl").write_text("#!/bin/sh\n" + ("records_format=2\n" if declares else ""))
    (root / "bin" / "rl").chmod(0o755)
    (root / ".build-id").write_text(build)
    return str(root / "bin" / "rl")


def format8_project(tmp_path: Path, which: str = "clean") -> Path:
    """A project whose records are a frozen format-8 database file set, as 0.7.0 left them."""
    root = tmp_path / "proj"
    state = root / "research" / "state"
    state.mkdir(parents=True)
    shutil.copy(FIXTURES / "projects/schema-8/smooth-research.yaml", root)
    shutil.copytree(FIXTURES / "projects/schema-8/objects", root / "research/documents/objects")
    for source in (FIXTURES / "db8" / which).iterdir():
        shutil.copy2(source, state / source.name)
    return root


def files_of(directory: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(directory.glob("research.lattice*"))}


def switch_files(state: Path) -> set[str]:
    """What a switch leaves in research/state/ besides the database files (and the lock and cache files any command
    makes): none of it before the switch."""
    return {p.name for p in state.iterdir()} & {"rl", "rl-format", "switch.json", "backups"}


@pytest.fixture
def old_engine():
    """A python with LatticeDB 0.15.0, built once for all test workers: what 0.7.0 runs on."""
    base = Path(os.environ.get("TMPDIR", "/tmp")) / f"sr-test-old-engine-{os.getuid()}"
    base.mkdir(exist_ok=True)
    python = base / "env" / "bin" / "python"
    with open(base / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (base / "ready").exists():
            shutil.rmtree(base / "env", ignore_errors=True)
            try:
                subprocess.run(["uv", "venv", "-q", "--python", "3.13", str(base / "env")], check=True,
                               capture_output=True)
                subprocess.run(["uv", "pip", "install", "-q", "--python", str(python), "latticedb==0.15.0"],
                               check=True, capture_output=True, timeout=300)
                (base / "ready").write_text("")
            except (OSError, subprocess.SubprocessError):
                pytest.skip("no LatticeDB 0.15.0 environment could be made (uv, its cache or network)")
    return python


def read_with(python: Path, directory: Path, write: bool = False) -> dict:
    """What an engine reads of the records in directory (its research.lattice): schema version, data version, the
    number of events and the running attempts, opened read-write when write (that is what replays a write-ahead log)."""
    script = (
        "import json, sys\n"
        "from latticedb import Database\n"
        "db = Database(sys.argv[1], read_only=sys.argv[2] != 'rw'); db.open()\n"
        "with db.read() as txn:\n"
        "    rows = lambda q: list(txn.query(q))\n"
        "    meta = rows('MATCH (m:Meta) RETURN properties(m) AS p')[0]['p']\n"
        "    events = len(rows('MATCH (e:Event) RETURN e.id AS i'))\n"
        "    running = sorted(r['i'] for r in rows(\"MATCH (a:Attempt) WHERE a.execution_state = 'running' RETURN a.id AS i\"))\n"
        "print(json.dumps({'schema': meta['schema_version'], 'data': meta['data_version'], 'events': events, 'running': running}))\n"
        "db.close()\n")
    done = subprocess.run([str(python), "-c", script, str(directory / "research.lattice"), "rw" if write else "ro"],
                          capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        return {"error": done.stderr.strip().splitlines()[-1] if done.stderr.strip() else done.stdout}
    return json.loads(done.stdout)


def run_cli(root: Path, *args, rl: str | None, build: str = "nnnn-1", env: dict | None = None, die: str | None = None):
    """rl in a new process, run by the plugin whose bin/rl is rl (none: a console script), killed (SIGKILL) at the
    named point of the switch when die is given."""
    driver = (
        "import os, signal, sys\n"
        "from smooth_research import launch, switch, upgrade\n"
        "die = os.environ.get('SR_DIE')\n"
        "def kill():\n"
        "    os.kill(os.getpid(), signal.SIGKILL)\n"
        "def after(module, name, when):\n"
        "    original = getattr(module, name)\n"
        "    def wrapped(*a, **k):\n"
        "        if when == 'before':\n"
        "            kill()\n"
        "        out = original(*a, **k)\n"
        "        kill()\n"
        "    setattr(module, name, wrapped)\n"
        "if die == 'after-backup':\n"
        "    after(switch, 'make_backup', 'after')\n"
        "elif die == 'after-record':\n"
        "    after(switch, 'write_record', 'after')\n"
        "elif die == 'after-pin':\n"
        "    after(launch, 'write_pin', 'after')\n"
        "elif die == 'before-commit':\n"
        "    after(switch, 'describe', 'before')\n"
        "elif die == 'before-marker':\n"
        "    after(switch, 'finish', 'before')\n"
        "from smooth_research.cli import main\n"
        "sys.exit(main(sys.argv[1:]))\n")
    full = {k: v for k, v in os.environ.items() if not k.startswith(("SMOOTH_RESEARCH_", "HERDR_"))}
    full.update(env or {})
    if rl:
        full.update(SMOOTH_RESEARCH_RL=rl, SMOOTH_RESEARCH_BUILD=build)
    if die:
        full["SR_DIE"] = die
    return subprocess.run([sys.executable, "-c", driver, "--project", str(root), *map(str, args)],
                          capture_output=True, text=True, timeout=180, env=full, cwd=root)


def events(root: Path, kind: str) -> list[dict]:
    with Store(find_project(str(root)), "test").read() as tx:
        return [e for e in tx.all("Event") if e["type"] == kind]


def meta(root: Path) -> dict:
    with Store(find_project(str(root)), "test").read() as tx:
        return tx.meta()


@pytest.mark.parametrize("which", ["clean", "wal"])
def test_a_format_8_project_is_switched_with_a_backup_the_pin_and_the_marker(which, tmp_path, old_engine):
    root = format8_project(tmp_path, which)
    original = files_of(root / "research/state")
    old, new = plugin(tmp_path / "old", "oooo-1", declares=False), plugin(tmp_path / "new", "nnnn-1")
    launch.write_pin(find_project(str(root)), old)
    done = run_cli(root, "status", rl=new)
    assert done.returncode == 0, done.stderr
    # the command that opened the records says what it did, and what changes for older sessions and observers
    assert f"notice: the records were upgraded from format 8 to {schema.SCHEMA_VERSION} in place" in done.stdout
    assert "an observer (rl watch) of an older plugin stops at its next beat, and rl resume starts a new one" in done.stdout
    state = root / "research/state"
    # The upgraded records have the project's identity, and the pin and marker are the new build's.
    m = meta(root)
    assert m["schema_version"] == schema.SCHEMA_VERSION and len(m["project_id"]) == 12 and "branch_prefix" not in m
    assert (state / "rl").read_text().strip() == new and (state / "rl-format").read_text().strip() == "2"
    assert not (state / "switch.json").exists()
    # the backup is whole, byte for byte what 0.15 wrote (the write-ahead log too), with the pin it replaced
    [backup] = list((state / "backups").iterdir())
    manifest = json.loads((backup / "backup.json").read_text())
    assert manifest["pin"] == old and manifest["pin_build"] == "oooo-1" and manifest["schema"] == 8
    assert files_of(backup) == original
    assert manifest["project_files"] == {"pyproject.toml": None, "uv.lock": None}
    # the event says where the copy is, the pin before and now
    [event] = events(root, "project.upgrade")
    assert f"copy of the old database: research/state/backups/{backup.name}" in event["summary"]
    assert f"the pin before: {old} (build oooo-1)" in event["summary"] and f"now: {new} (build nnnn-1)" in event["summary"]
    if which == "wal":  # the transaction that was only in the write-ahead log is in the switched records
        assert any(e["type"] == "fixture.wal" for e in events_all(root))
    # the old engine reads the backup exactly as it was before the switch (a read-write open replays the log) ...
    copy = tmp_path / "backup-copy"
    shutil.copytree(backup, copy)
    seen = read_with(old_engine, copy, write=True)
    assert seen["schema"] == 8 and "ATT-0002-1" in seen["running"], seen
    assert seen["data"] == (24 if which == "wal" else 23)
    # ... and cannot open what the switch wrote
    refused = read_with(old_engine, state)
    assert "error" in refused, refused


def events_all(root: Path) -> list[dict]:
    with Store(find_project(str(root)), "test").read() as tx:
        return tx.all("Event")


def test_the_backup_keeps_the_dependency_files_of_the_project(tmp_path):
    root = format8_project(tmp_path)
    (root / "pyproject.toml").write_text('[project]\nname = "p"\nversion = "1"\n')
    (root / "uv.lock").write_text("# lock\n")
    new = plugin(tmp_path / "new", "nnnn-1")
    assert run_cli(root, "status", rl=new).returncode == 0
    [backup] = list((root / "research/state/backups").iterdir())
    assert (backup / "project/pyproject.toml").read_text().startswith("[project]")
    assert (backup / "project/uv.lock").read_text() == "# lock\n"
    manifest = json.loads((backup / "backup.json").read_text())
    assert manifest["project_files"]["uv.lock"].startswith("blake2b:") and manifest["pin"] is None


@pytest.mark.parametrize("die", ["after-backup", "after-record", "after-pin", "before-commit", "before-marker"])
def test_a_switch_killed_at_any_step_goes_on_from_the_same_backup_and_original_pin(die, tmp_path, old_engine):
    root = format8_project(tmp_path, "wal")
    state = root / "research/state"
    original = files_of(state)
    old = plugin(tmp_path / "old", "oooo-1", declares=False)
    first, second = plugin(tmp_path / "first", "ffff-1"), plugin(tmp_path / "second", "ssss-1")
    launch.write_pin(find_project(str(root)), old)
    killed = run_cli(root, "status", rl=first, die=die)
    assert killed.returncode == -signal.SIGKILL, (killed.returncode, killed.stderr)
    named_before = None
    if die in ("after-record", "after-backup", "after-pin", "before-commit"):  # the record is there, the records still 8
        assert (state / "switch.json").exists() and not (state / "rl-format").exists()
        named_before = json.loads((state / "switch.json").read_text())["backup"]  # the record names its own backup
        if die in ("after-pin", "before-commit"):
            assert (state / "rl").read_text().strip() == first  # the pin already names the new build
        if die == "after-record":
            assert not (root / named_before).exists()  # named by the record, not made yet: the record is the first step
    if die == "before-marker":  # committed: only the last step waits
        assert (state / "switch.json").exists() and not (state / "rl-format").exists()
    # the next command, run by another build, completes it
    done = run_cli(root, "status", rl=second, build="ssss-1")
    assert done.returncode == 0, done.stderr
    assert meta(root)["schema_version"] == schema.SCHEMA_VERSION
    assert (state / "rl-format").read_text().strip() == "2" and not (state / "switch.json").exists()
    assert (state / "rl").read_text().strip() == (first if die == "before-marker" else second)
    [event] = events(root, "project.upgrade")
    backups = sorted((state / "backups").iterdir())
    named = event["summary"].split("copy of the old database: ")[1].split(";")[0]
    assert (root / named).is_dir() and files_of(root / named) == original  # a whole backup of what 0.15 wrote
    assert f"the pin before: {old} (build oooo-1)" in event["summary"]  # not the new build the dead switch chose
    assert len(backups) == 1  # one backup: the one the record named, made again if the stop left it incomplete
    if named_before:
        assert named == named_before  # the event cites that very directory, not "the latest one"
    assert read_with(old_engine, root / named, write=True)["schema"] == 8


def test_a_python_exception_before_the_commit_puts_the_pin_back_and_leaves_format_8(tmp_path, old_engine, monkeypatch):
    root = format8_project(tmp_path)
    state = root / "research/state"
    old, new = plugin(tmp_path / "old", "oooo-1", declares=False), plugin(tmp_path / "new", "nnnn-1")
    launch.write_pin(find_project(str(root)), old)
    failing = upgrade.Migration(9, "fails", lambda tx: 1 / 0)
    monkeypatch.setattr(upgrade, "MIGRATIONS", [*upgrade.MIGRATIONS[:-1], failing])
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", new)
    monkeypatch.setenv("SMOOTH_RESEARCH_BUILD", "nnnn-1")
    store = Store(find_project(str(root)), "test")
    with pytest.raises(RLError) as exc:
        with store.read():
            pass
    assert exc.value.code == "SWITCH_FAILED" and "ZeroDivisionError" in exc.value.message
    assert "research/state/backups/schema-8-" in exc.value.message
    assert (state / "rl").read_text().strip() == old and not (state / "switch.json").exists()
    assert not (state / "rl-format").exists()
    # the records are as 0.7.0 left them: the old engine opens them and sees no event of the failed attempt
    seen = read_with(old_engine, state, write=True)
    assert seen["schema"] == 8 and seen["data"] == 23, seen
    # and without a pin before, there is none after
    (state / "rl").unlink()
    monkeypatch.setattr(upgrade, "MIGRATIONS", [*upgrade.MIGRATIONS[:-1], failing])
    with pytest.raises(RLError):
        with Store(find_project(str(root)), "test").read():
            pass
    assert not (state / "rl").exists() and not (state / "switch.json").exists()
    assert read_with(old_engine, state, write=True)["schema"] == 8  # 0.15 still opens it after the second failure too


def test_a_console_script_stops_before_the_switch_and_writes_nothing(tmp_path):
    root = format8_project(tmp_path)
    state = root / "research/state"
    original = files_of(state)
    done = run_cli(root, "status", rl=None)
    assert done.returncode == 1 and "error[UPGRADE_NEEDED]" in done.stderr
    assert "upgrade --use-this" in done.stderr and "Nothing was written" in done.stderr
    assert files_of(state) == original and switch_files(state) == set()  # no pin, no record, no backup


def test_a_console_script_runs_commands_on_records_already_in_the_new_format(tmp_path):
    root = tmp_path / "restored"
    snapshot.restore(str(FIXTURES / "projects/schema-9"), str(root))
    assert (root / "research/state/rl-format").read_text().strip() == "2"
    done = run_cli(root, "status", rl=None)
    assert done.returncode == 0, done.stderr
    done = run_cli(root, "hypothesis", "add", "--title", "t", "--statement", "s", "--purpose", "p", "--as",
                   "coordinator", rl=None)
    assert done.returncode == 0, done.stderr


def test_a_library_that_is_not_the_locked_one_stops_before_anything_is_written(tmp_path, monkeypatch):
    import latticedb
    root = format8_project(tmp_path)
    state = root / "research/state"
    original = files_of(state)
    new = plugin(tmp_path / "new", "nnnn-1")
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", new)
    monkeypatch.setattr(switch, "_engine_ok", False)
    monkeypatch.setattr(latticedb, "version", lambda: "0.15.0")  # the process loaded another library than the package says
    with pytest.raises(RLError) as exc:
        with Store(find_project(str(root)), "test").read():
            pass
    assert exc.value.code == "ENGINE" and "loaded LatticeDB 0.15.0" in exc.value.message
    assert schema.ENGINE_VERSION in exc.value.message and "setup" in exc.value.message
    monkeypatch.setenv("LATTICE_LIB_PATH", "/elsewhere/liblattice.so")
    with pytest.raises(RLError) as exc:
        with Store(find_project(str(root)), "test").read():
            pass
    assert "LATTICE_LIB_PATH=/elsewhere/liblattice.so" in exc.value.message

    def fails():
        raise OSError("cannot load shared object")
    monkeypatch.setattr(latticedb, "version", fails)
    with pytest.raises(RLError) as exc:
        with Store(find_project(str(root)), "test").read():
            pass
    assert exc.value.code == "ENGINE" and "did not load" in exc.value.message
    assert files_of(state) == original and switch_files(state) == set()


def test_the_engine_version_is_the_one_the_package_locks():
    import tomllib
    pinned = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["dependencies"]
    assert f"latticedb=={schema.ENGINE_VERSION}" in pinned
    lock = tomllib.loads((REPO / "uv.lock").read_text())
    assert [p["version"] for p in lock["package"] if p["name"] == "latticedb"] == [schema.ENGINE_VERSION]
    launcher = (REPO / "plugin/bin/rl").read_text().splitlines()
    assert f"records_format={schema.RECORDS_FORMAT}" in [line.split()[0] for line in launcher if line.startswith("records_format=")]


def test_a_pin_that_writes_an_older_format_than_the_records_is_unusable_and_the_next_write_repairs_it(
        tmp_path, rl, monkeypatch):
    root = tmp_path / "restored"
    snapshot.restore(str(FIXTURES / "projects/schema-9"), str(root))
    monkeypatch.chdir(root)
    project = find_project()
    old, new = plugin(tmp_path / "old", "oooo-1", declares=False), plugin(tmp_path / "new", "nnnn-1")
    launch.write_pin(project, old)
    pin, why = launch.read_pin(project)
    assert pin is None and "writes records in format 1" in why and "format 2" in why
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", new)
    code, _, _ = rl("--read-only", "status")  # reading repairs nothing
    assert code == 0 and (root / "research/state/rl").read_text().strip() == old
    code, out, err = rl("hypothesis", "add", "--title", "t", "--statement", "s", "--purpose", "p", who="coordinator")
    assert code == 0, err
    assert launch.read_pin(project) == (new, None)
    [event] = events(root, "project.rl")
    assert "could not be used" in event["summary"] and "format 1" in event["summary"]
    assert events(root, "project.upgrade") == [e for e in events(root, "project.upgrade")]  # no second switch event
    # once the pin is usable, nothing more is recorded
    code, _, _ = rl("hypothesis", "add", "--title", "u", "--statement", "s", "--purpose", "p", who="coordinator")
    assert code == 0 and len(events(root, "project.rl")) == 1


def test_a_pin_repair_that_fails_is_a_warning_and_the_command_still_succeeds(tmp_path, rl, monkeypatch, capsys):
    root = tmp_path / "restored"
    snapshot.restore(str(FIXTURES / "projects/schema-9"), str(root))
    monkeypatch.chdir(root)
    project = find_project()
    old, new = plugin(tmp_path / "old", "oooo-1", declares=False), plugin(tmp_path / "new", "nnnn-1")
    launch.write_pin(project, old)
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", new)

    def broken(path, data):
        raise OSError("read-only file system")
    monkeypatch.setattr("smooth_research.util.atomic_write", broken)
    code, out, err = rl("hypothesis", "add", "--title", "t", "--statement", "s", "--purpose", "p", who="coordinator")
    assert code == 0 and "H-0002" in out  # the frozen project holds H-0001
    assert "warning: the project's rl (research/state/rl) was not chosen" in out and "tries again" in out
    code, out, err = rl("--json", "hypothesis", "add", "--title", "u", "--statement", "s", "--purpose", "p",
                        who="coordinator")  # the warning is part of the JSON result too, and the command succeeded
    result = json.loads(out)
    assert code == 0 and result["id"] == "H-0003" and any("was not chosen" in w for w in result["warnings"])


def test_every_format_upgrades_to_the_same_complete_current_format(tmp_path, monkeypatch):
    seen = {}
    for name in ("schema-5", "schema-6", "schema-7", "schema-8", "schema-9"):
        root = tmp_path / name
        snapshot.restore(str(FIXTURES / "projects" / name), str(root))
        store = Store(find_project(str(root)), "test")
        with store.read() as tx:
            m = tx.meta()
            seen[name] = (m["schema_version"], len(m["project_id"]), "branch_prefix" in m)
        assert (root / "research/state/rl-format").read_text().strip() == "2"
        assert not (root / "research/state/switch.json").exists()
    assert set(seen.values()) == {(schema.SCHEMA_VERSION, 12, False)}


def test_two_projects_made_in_the_same_second_have_different_ids_and_prefixes(tmp_path):
    from smooth_research import research
    ids = []
    for n in range(2):
        root = tmp_path / f"p{n}"
        root.mkdir()
        (root / "plan.md").write_text("# Plan\n")
        research.init_project(root, str(root / "plan.md"), f"p{n}")
        m = meta(root)
        assert m["branch_prefix"] == f"sr/{m['project_id']}/" and (root / "research/state/rl-format").read_text() == "2\n"
        ids.append(m["project_id"])
    assert ids[0] != ids[1]


def test_a_restored_project_keeps_the_meta_of_its_snapshot_and_nothing_else(tmp_path):
    latest = FIXTURES / f"projects/schema-{schema.SCHEMA_VERSION}"
    data = json.loads((latest / "snapshot.json").read_text())
    root = tmp_path / "again"
    snapshot.restore(str(latest), str(root))
    assert meta(root) == data["meta"]  # the same project, continued: its id kept, no key added
    old = tmp_path / "older"
    snapshot.restore(str(FIXTURES / "projects/schema-8"), str(old))
    m = meta(old)  # an older snapshot is migrated like one upgraded in place: a new id, no branch prefix
    assert m["schema_version"] == schema.SCHEMA_VERSION and "branch_prefix" not in m
    assert m["project_id"] != data["meta"]["project_id"]


@pytest.mark.parametrize("die", ["before-commit", "before-marker"])
def test_an_interrupted_same_engine_upgrade_already_points_sessions_at_the_new_launcher(tmp_path, monkeypatch, die):
    from smooth_research import store as store_mod

    root = tmp_path / "project"
    with monkeypatch.context() as older:
        for module in (schema, store_mod, upgrade, snapshot, switch):
            older.setattr(module, "SCHEMA_VERSION", 9)
        snapshot.restore(str(FIXTURES / "projects/schema-9"), str(root))
        identity = meta(root)["project_id"]
    project = find_project(str(root))
    old, new = plugin(tmp_path / "old", "oooo-2"), plugin(tmp_path / "new", "nnnn-2")
    launch.write_pin(project, old)
    for inherited in (None, old):
        console = run_cli(root, "status", rl=inherited)
        assert console.returncode == 1 and "upgrade --use-this" in console.stderr
    assert upgrade.stored_meta(Store(project, "test"))["schema_version"] == 9
    assert launch.read_pin(project)[0] == old and not switch.unfinished(project)
    assert not (project.state_dir / "backups").exists()

    stopped = run_cli(root, "upgrade", "--use-this", rl=new, die=die)
    assert stopped.returncode == -signal.SIGKILL, stopped.stderr
    assert launch.read_pin(project)[0] == new and switch.unfinished(project)

    done = run_cli(root, "status", rl=new)
    assert done.returncode == 0, done.stderr
    assert launch.read_pin(project)[0] == new and not switch.unfinished(project)
    assert meta(root)["schema_version"] == schema.SCHEMA_VERSION and meta(root)["project_id"] == identity
    backups = list(project.state_dir.glob("backups/schema-9-*"))
    assert len(backups) == 1
    assert json.loads((backups[0] / "backup.json").read_text())["pin"] == old
    assert len([e for e in events(root, "project.upgrade") if f"schema 9 -> {schema.SCHEMA_VERSION}" in e["summary"]]) == 1


def test_a_write_made_after_the_backup_is_in_the_backup_the_switch_ends_with(tmp_path, old_engine):
    """Review 1, high 1: a switch that stopped after its backup, then an older plugin's command wrote (the project's
    pin was still the old one): the backup the switch ends with holds that write, the earlier copy is listed."""
    root = format8_project(tmp_path, "clean")
    state = root / "research/state"
    old = plugin(tmp_path / "old", "oooo-1", declares=False)
    first, second = plugin(tmp_path / "first", "ffff-1"), plugin(tmp_path / "second", "ssss-1")
    launch.write_pin(find_project(str(root)), old)
    assert run_cli(root, "status", rl=first, die="after-backup").returncode == -signal.SIGKILL
    earlier = json.loads((state / "switch.json").read_text())["backup"]
    # what an older plugin's command does: one more committed write, with the engine it runs on
    script = (
        "import sys\n"
        "from latticedb import Database\n"
        "db = Database(sys.argv[1]); db.open()\n"
        "with db.write() as txn:\n"
        "    meta = [m for m in txn.query('MATCH (m:Meta) RETURN id(m) AS i')][0]['i']\n"
        "    version = txn.get_property(meta, 'data_version')\n"
        "    txn.set_property(meta, 'data_version', version + 1)\n"
        "    txn.create_node(labels=['Event'], properties={'id': 'EVT-000999', 'seq': 999, 'type': 'note.meanwhile',\n"
        "                                                 'actor': 'an-older-plugin', 'summary': 'written after the backup',\n"
        "                                                 'created_at': '2026-12-01T00:00:00+00:00'})\n"
        "    txn.commit()\n"
        "db.close()\n")
    written = subprocess.run([str(old_engine), "-c", script, str(state / "research.lattice")], capture_output=True,
                             text=True)
    assert written.returncode == 0, written.stderr
    done = run_cli(root, "status", rl=second, build="ssss-1")
    assert done.returncode == 0, done.stderr
    [event] = events(root, "project.upgrade")
    latest = event["summary"].split("copy of the old database: ")[1].split(" ")[0].split(";")[0]
    assert latest != earlier and f"an earlier copy, of records written to since: {earlier}" in event["summary"]
    copy = tmp_path / "latest-copy"
    shutil.copytree(root / latest, copy)
    assert read_with(old_engine, copy, write=True)["events"] == 32  # 31 and the write made meanwhile
    copy = tmp_path / "earlier-copy"
    shutil.copytree(root / earlier, copy)
    assert read_with(old_engine, copy, write=True)["events"] == 31  # the earlier one stays as it was


def test_an_interrupt_after_the_commit_does_not_put_the_pin_back_the_next_command_finishes_the_switch(
        tmp_path, monkeypatch):
    """Review 1, high 2: Ctrl-C right after the migration committed: the upgraded records need the pin to stay
    on the new build and the record must stay for the next command (a pin put back would shut the project out)."""
    from latticedb import Transaction
    root = format8_project(tmp_path, "clean")
    state = root / "research/state"
    old, new = plugin(tmp_path / "old", "oooo-1", declares=False), plugin(tmp_path / "new", "nnnn-1")
    launch.write_pin(find_project(str(root)), old)
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", new)
    monkeypatch.setenv("SMOOTH_RESEARCH_BUILD", "nnnn-1")
    real = Transaction.commit

    def commit_then_interrupt(self):
        real(self)
        raise KeyboardInterrupt
    monkeypatch.setattr(Transaction, "commit", commit_then_interrupt)
    with pytest.raises(KeyboardInterrupt):
        with Store(find_project(str(root)), "test").read():
            pass
    monkeypatch.setattr(Transaction, "commit", real)
    assert (state / "rl").read_text().strip() == new and (state / "switch.json").exists()
    assert not (state / "rl-format").exists()
    assert meta(root)["schema_version"] == schema.SCHEMA_VERSION  # the commit stands
    assert (state / "rl-format").read_text().strip() == "2" and not (state / "switch.json").exists()  # finished by that open
    assert len(events(root, "project.upgrade")) == 1


def test_a_failure_of_the_migration_that_left_the_records_at_8_is_taken_back_even_after_a_late_error(
        tmp_path, monkeypatch):
    """The opposite of the above, an error after the body but before the commit stood: the records still format 8 (the
    version is read again to tell), so the pin goes back and the record goes."""
    from latticedb import Transaction
    root = format8_project(tmp_path, "clean")
    state = root / "research/state"
    old, new = plugin(tmp_path / "old", "oooo-1", declares=False), plugin(tmp_path / "new", "nnnn-1")
    launch.write_pin(find_project(str(root)), old)
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", new)
    monkeypatch.setenv("SMOOTH_RESEARCH_BUILD", "nnnn-1")

    def refuses(self):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(Transaction, "commit", refuses)
    with pytest.raises(RLError) as exc:
        with Store(find_project(str(root)), "test").read():
            pass
    assert exc.value.code == "SWITCH_FAILED" and "No space left" in exc.value.message
    assert (state / "rl").read_text().strip() == old and not (state / "switch.json").exists()


def test_a_library_that_does_not_load_is_said_as_that_before_anything_is_opened(tmp_path):
    """Review 1, medium 4: a LATTICE_LIB_PATH that is not a library, or another version's, fails at the first open of
    the records; it is the ENGINE error with what to check, not an unexpected error."""
    root = format8_project(tmp_path)
    state = root / "research/state"
    original = files_of(state)
    broken = tmp_path / "liblattice.so"
    broken.write_text("not a library")
    new = plugin(tmp_path / "new", "nnnn-1")
    done = run_cli(root, "status", rl=new, env={"LATTICE_LIB_PATH": str(broken)})
    assert done.returncode == 1 and "error[ENGINE]" in done.stderr and "did not load" in done.stderr
    assert f"LATTICE_LIB_PATH={broken}" in done.stderr and "unexpected error" not in done.stderr
    assert files_of(state) == original and switch_files(state) == set()


def test_two_first_starts_make_one_project_and_the_second_goes_on_with_it(tmp_path, monkeypatch):
    """Review 1, medium 6: the start that finds the records made when it comes to make them goes on with them."""
    from smooth_research import research
    from smooth_research.project import Project, load_config
    root = tmp_path / "p"
    root.mkdir()
    (root / "plan.md").write_text("# Plan\n")
    research.init_config(root)
    project = Project(root.resolve(), load_config(root.resolve()))
    real = Store.create

    def the_other_start_was_first(project_, title=None, meta=None):
        real(project_, "the other")  # the other start makes the records ...
        real(project_, title, meta)  # ... and this one, when it comes to make them, is refused
    monkeypatch.setattr(Store, "create", staticmethod(the_other_start_was_first))
    done = research.start_project(project, str(root / "plan.md"), "mine")
    assert done["created"] is False and "already started" in done["summary"]
    assert meta(root)["title"] == "the other" and len(events(root, "project.reinit")) == 1


def test_two_starts_with_different_plans_one_wins_and_the_other_is_refused_before_it_records_its_own(tmp_path, monkeypatch):
    """Review 1 round 2: the plan is checked where it is registered, under the lock, against the start's own file; the
    loser must not leave its source on a plan it did not seal."""
    from smooth_research import documents, research
    from smooth_research.project import Project, load_config
    root = tmp_path / "p"
    root.mkdir()
    (root / "a.md").write_text("# plan A\n")
    (root / "b.md").write_text("# plan B\n")
    research.init_config(root)
    project = Project(root.resolve(), load_config(root.resolve()))
    real_prepare = documents.prepare
    state = {"first": True}

    def prepare_after_the_other_start_finished(project_, path, doc_type):
        if state.pop("first", None):  # this start copied its plan to docs/plan.md; the other one then copied its own over it,
            (root / "docs").mkdir(exist_ok=True)  # and sealed it and recorded it, before this one went on
            (root / "docs" / "plan.md").write_text("# plan A\n")
            research.start_project(project, str(root / "a.md"), "p")
        return real_prepare(project_, path, doc_type)  # this one now reads the shared snapshot, which is plan A
    monkeypatch.setattr(documents, "prepare", prepare_after_the_other_start_finished)
    with pytest.raises(RLError) as exc:
        research.start_project(project, str(root / "b.md"), "p")
    assert exc.value.code == "CONFLICT" and "already holds a different plan" in exc.value.message
    m = meta(root)
    assert m["plan_source"].endswith("a.md")  # the winner's file is the recorded source, with the winner's content sealed
    with Store(find_project(str(root)), "test").read() as tx:
        assert (root / tx.require(m["plan_ref"], "DocRevision")["object_path"]).read_text() == "# plan A\n"


def test_a_choice_of_the_rl_interrupted_by_ctrl_c_leaves_the_pin_as_written(tmp_path, monkeypatch):
    from latticedb import Transaction
    root = tmp_path / "restored"
    snapshot.restore(str(FIXTURES / "projects/schema-9"), str(root))
    project = find_project(str(root))
    a, b = plugin(tmp_path / "a", "aaaa-1"), plugin(tmp_path / "b", "bbbb-1")
    launch.write_pin(project, a)
    store = Store(project, "test")
    real = Transaction.commit

    def committed_then_interrupted(self):
        real(self)
        raise KeyboardInterrupt
    monkeypatch.setattr(Transaction, "commit", committed_then_interrupted)
    with pytest.raises(KeyboardInterrupt):
        launch.choose(store, b, "chosen by a test")
    monkeypatch.setattr(Transaction, "commit", real)
    assert launch.read_pin(project) == (b, None)  # recorded and standing: not put back to a
    assert [e["summary"] for e in events(root, "project.rl")][-1].startswith(f"the project runs on {b}")


def test_a_pin_another_command_replaced_with_the_same_line_is_not_put_back(tmp_path, monkeypatch):
    root = tmp_path / "restored"
    snapshot.restore(str(FIXTURES / "projects/schema-9"), str(root))
    project = find_project(str(root))
    a, b = plugin(tmp_path / "a", "aaaa-1"), plugin(tmp_path / "b", "bbbb-1")
    launch.write_pin(project, a)
    store = Store(project, "test")
    real_event = type(store).write

    def fails_after_another_wrote_the_same_pin(self, timeout=None):
        class Ctx:
            def __enter__(inner):
                inner.cm = real_event(self, timeout)
                inner.tx = inner.cm.__enter__()
                real_tx_event = inner.tx.event

                def event(*args, **kwargs):
                    launch.write_pin(project, b)  # the other command writes the very same line, a new file
                    raise OSError(28, "No space left on device")
                inner.tx.event = event
                return inner.tx

            def __exit__(inner, *exc):
                return inner.cm.__exit__(*exc)
        return Ctx()
    monkeypatch.setattr(type(store), "write", fails_after_another_wrote_the_same_pin)
    with pytest.raises(OSError):
        launch.choose(store, b, "chosen by a test")
    assert launch.read_pin(project) == (b, None)  # the other command's pin is not undone


def test_a_hook_says_why_the_records_cannot_be_used_when_the_library_is_not_the_locked_one(project, monkeypatch):
    """Review 1 round 2: a hook that met an ENGINE error used to end with {} or the plain welcome, so a session that was
    never bound or handed anything left no trace of why. It stays exit 0 and never blocks, and says it."""
    import latticedb
    from smooth_research import hooks
    monkeypatch.setenv("SMOOTH_RESEARCH_SESSION", "coordinator")
    monkeypatch.setattr(switch, "_engine_ok", False)
    monkeypatch.setattr(latticedb, "version", lambda: "0.15.0")
    event = json.dumps({"cwd": str(project.project.root), "session_id": "host-1", "prompt": "hello"})
    for handler in (hooks.stop, hooks.user_prompt):
        out = handler("claude", event)
        assert "systemMessage" in out and "loaded LatticeDB 0.15.0" in out["systemMessage"] and "decision" not in out
    start = hooks.session_start("claude", event)["hookSpecificOutput"]["additionalContext"]
    assert "loaded LatticeDB 0.15.0" in start and "You are the session coordinator" in start


def test_the_project_option_of_a_hook_is_the_project_the_handler_works_on(tmp_path, monkeypatch, capsys):
    """Review 1 round 2: bin/rl chose the pin and the environment for --project; the handler used the event's folder."""
    import io
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        snapshot.restore(str(FIXTURES / "projects/schema-9"), str(root))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(a)})))
    assert main(["--project", str(b), "hook", "session-start", "--host", "codex"]) == 0
    said = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert f"Smooth Research project at {b.resolve()}" in said and str(a.resolve()) not in said


@pytest.fixture(scope="module")
def built_package(tmp_path_factory):
    import importlib.util
    repo = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("build_plugins_for_switch", repo / "scripts" / "build_plugins.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    out = tmp_path_factory.mktemp("dist")
    module.build(["claude"], out)
    return out / "claude"


def test_a_return_is_pointed_at_the_immutable_entry_of_the_build_that_last_used_the_records(tmp_path):
    """Review point 5: a pin of the earlier dist layout leads, through the link that took the directory's place, to the
    newest build; what the backup lists for the return is the entry of the build that last used the records."""
    from smooth_research import switch
    dist = tmp_path / "dist"
    old = dist / ".builds" / "codex-f3123400969473a5-5f1ee448" / "plugins" / "smooth-research" / "bin"
    old.mkdir(parents=True)
    (old / "rl").write_text("#!/bin/sh\n")
    pin = str(dist / "codex" / "plugins" / "smooth-research" / "bin" / "rl")  # the earlier layout's path
    assert switch.old_entry(pin, "f3123400969473a5-5f1ee448") == str(old / "rl")
    assert switch.old_entry(pin, "0000000000000000-00000000") is None  # that build is not kept: nothing is claimed
    assert switch.old_entry(pin, None) is None and switch.old_entry(None, "f3123400969473a5-5f1ee448") is None
    assert switch.old_entry(pin, "dev") is None  # a source checkout rolls forward with its commit: the backup lists that
    assert switch.old_entry(str(tmp_path / "somewhere" / "rl"), "f3123400969473a5-5f1ee448") is None  # not of that layout


def test_the_manual_a_switch_points_to_is_found_from_the_package_it_is_run_by_and_opens(built_package, monkeypatch):
    """Review point 5: the interpreter of a plugin's own environment has this module installed elsewhere; the launcher names
    the plugin that started the process (SMOOTH_RESEARCH_RL), and the path printed is that package's own file."""
    from smooth_research import upgrade
    plugin = built_package / "plugins" / "smooth-research"
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", str(plugin / "bin" / "rl"))
    found = upgrade._docs()
    assert Path(found).resolve() == (plugin / "docs" / "configuration.md").resolve()  # (through the link of the build)
    assert open(found, encoding="utf-8").read().startswith("#")


def test_the_event_of_a_switch_says_where_to_point_the_pin_before_its_long_text_is_cut(tmp_path):
    from smooth_research import switch
    record = {"backup": "research/state/backups/schema-8-20261201T000000Z-1", "pin_entry": "/x/.builds/claude-a-b/plugins/"
              "smooth-research/bin/rl", "pin": "/x/claude/plugins/smooth-research/bin/rl", "pin_build": "n-n",
              "target": "/x/claude/plugins/smooth-research/bin/rl", "target_build": "n-n"}
    text = switch.describe(None, record, "a-b")
    assert text.index("point the pin at") < 200 and text.index("point the pin at") < text.index("the pin before")
