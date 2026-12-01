"""Snapshots, restores and the files they write (design 12-01, F9): complete or none, a destination that is not
mixed up, a restore that can be run again, and permissions that are kept."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import flow
import pytest
from conftest import git
from flow import ok

from smooth_research import schema, snapshot
from smooth_research.store import Store
from smooth_research.util import RLError, atomic_write, digest_file

S = "scientist-H1"


def sealed_objects(project) -> list[Path]:
    return sorted(project.project.objects_dir.glob("*"))


def exported(project, rl, tmp_path, name="snap") -> Path:
    flow.designed(project, rl)  # a plan, a tree, a route decision and a design with sealed documents
    out = tmp_path / name
    ok(rl("export", "--out", str(out)))
    return out


# -- export -----------------------------------------------------------------------------------------------------


def test_an_export_with_a_sealed_object_missing_names_it_and_writes_nothing(project, rl, tmp_path):
    flow.designed(project, rl)
    victim = sealed_objects(project)[0]
    victim.chmod(0o644)
    victim.unlink()
    out = tmp_path / "snap"
    code, _, err = rl("export", "--out", str(out))
    assert code == 1 and "error[CORRUPT]" in err and "missing" in err and "Nothing was written" in err
    assert not out.exists() and not list(tmp_path.glob(".snap.part-*"))
    code, text, _ = rl("export", "--records-only")  # the records alone are still printable
    assert code == 0 and '"format": "smooth-research-snapshot/1"' in text


def test_an_object_that_changed_is_not_exported_either(project, rl, tmp_path):
    flow.designed(project, rl)
    victim = sealed_objects(project)[0]
    victim.chmod(0o644)
    victim.write_bytes(victim.read_bytes() + b"changed")
    code, _, err = rl("export", "--out", str(tmp_path / "snap"))
    assert code == 1 and "does not match its digest" in err


def test_two_exports_to_one_directory_leave_the_whole_snapshot_of_the_first(project, rl, tmp_path, monkeypatch):
    flow.designed(project, rl)
    out = tmp_path / "snap"
    real = os.rename

    def other_got_there_first(src, dst):  # the other export renames its finished directory into place first
        if Path(dst) == out:
            real(src, dst)
            (out / "snapshot.json").write_text('{"the other": "export"}')  # (it holds its own)
            raise OSError(39, "Directory not empty")
        return real(src, dst)
    monkeypatch.setattr(snapshot.os, "rename", other_got_there_first)
    code, _, err = rl("export", "--out", str(out))
    assert code == 3 and "written by another export meanwhile" in err
    assert not list(tmp_path.glob(".snap.part-*"))  # this one cleaned up its own
    assert (out / "snapshot.json").read_text() == '{"the other": "export"}'


def test_the_default_directory_name_has_the_process_in_it(project, rl):
    flow.designed(project, rl)
    assert f"-{os.getpid()}" in ok(rl("export"))


def test_a_project_of_a_newer_format_is_read_but_no_snapshot_is_made(project, rl, tmp_path):
    flow.designed(project, rl)
    with project.write() as tx:
        tx.set_meta(schema_version=schema.SCHEMA_VERSION + 1)
    for args in (("export", "--out", str(tmp_path / "snap")), ("export", "--records-only")):
        code, _, err = rl(*args)
        assert code == 4 or code == 1, args
        assert "newer smooth-research" in err and "snapshot" in err and "nothing was written" in err
    assert not (tmp_path / "snap").exists()
    assert rl("status")[0] == 0  # reading goes on


# -- restore ----------------------------------------------------------------------------------------------------


def test_a_restore_into_a_directory_with_a_repository_files_and_a_configuration_keeps_them(project, rl, tmp_path):
    snap = exported(project, rl, tmp_path)
    dest = tmp_path / "dest"
    dest.mkdir()
    git(dest, "init", "-q", "-b", "main")
    (dest / "notes.txt").write_text("mine\n")
    (dest / "smooth-research.yaml").write_text("# my own\n{}\n")
    out = snapshot.restore(str(snap), str(dest))
    assert out["problems"] == [] and (dest / "notes.txt").read_text() == "mine\n"
    assert (dest / "smooth-research.yaml").read_text() == "# my own\n{}\n"  # a configuration there stays
    assert (dest / ".git").is_dir() and (dest / "research/state/research.lattice").is_file()
    assert (dest / "research/state/rl-format").read_text() == f"{schema.RECORDS_FORMAT}\n"
    assert not list(dest.glob(".restore-*"))


def test_a_sealed_object_already_there_with_other_content_is_kept_aside_and_the_right_one_put_in(project, rl, tmp_path):
    snap = exported(project, rl, tmp_path)
    dest = tmp_path / "dest"
    objects = dest / "research" / "documents" / "objects"
    objects.mkdir(parents=True)
    victim = sorted((snap / "objects").glob("*"))[0]
    (objects / victim.name).write_text("not what was sealed\n")
    (objects / "unrelated.txt").write_text("not mine\n")
    out = snapshot.restore(str(snap), str(dest))
    assert out["problems"] == [] and digest_file(objects / victim.name) == digest_file(victim)
    [aside] = [p for p in objects.glob(f"{victim.name}.not-*")]
    assert aside.read_text() == "not what was sealed\n" and aside.name in "\n".join(out["kept"])
    assert (objects / "unrelated.txt").read_text() == "not mine\n"
    assert "kept as" in out["summary"]


def test_a_restore_that_fails_before_the_library_is_in_place_leaves_no_database_and_can_be_run_again(
        project, rl, tmp_path, monkeypatch):
    snap = exported(project, rl, tmp_path)
    dest = tmp_path / "dest"
    real, calls = snapshot.shutil.copyfile, []

    def failing(src, dst, **kw):
        if "objects" in str(dst) and not calls:
            calls.append(1)
            raise OSError(28, "No space left on device")
        return real(src, dst, **kw)
    monkeypatch.setattr(snapshot.shutil, "copyfile", failing)
    with pytest.raises(OSError):
        snapshot.restore(str(snap), str(dest))
    assert not (dest / "research/state/research.lattice").exists() and not list(dest.glob(".restore-*"))
    monkeypatch.setattr(snapshot.shutil, "copyfile", real)
    out = snapshot.restore(str(snap), str(dest))  # the same command again
    assert out["problems"] == [] and (dest / "research/state/research.lattice").is_file()


def test_a_snapshot_that_lacks_an_object_is_not_restored_at_all(project, rl, tmp_path):
    snap = exported(project, rl, tmp_path)
    next((snap / "objects").glob("*")).unlink()
    dest = tmp_path / "dest"
    with pytest.raises(RLError) as exc:
        snapshot.restore(str(snap), str(dest))
    assert exc.value.code == "CORRUPT" and "not whole" in exc.value.message
    assert not (dest / "research").exists()


# -- the report, the page and the files -----------------------------------------------------------------------------


def test_upgrade_does_not_report_the_tree_documents_as_missing(project, rl):
    flow.tree(project, rl)  # DOC-0002/0003: a draft sealed under its digest in Document.path
    out = ok(rl("upgrade"))
    assert "is missing (moved by hand" not in out and "older layout:" not in out
    assert "sealed object(s) verified" in out


def test_show_prints_a_rounds_discussion_once(project, rl):
    from test_reviews_v6 import FAIL_METHOD, setup
    c1 = setup(project)
    ok(rl("review", "request", "T-0002", who="scientist-T-0001"))
    ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", c1, "--findings", FAIL_METHOD,
          who="reviewer-RV-0001"))
    ok(rl("discuss", "RV-0001#F1", "--text", "a question that is printed once", who="reviewer-RV-0001"))
    assert ok(rl("show", "RV-0001")).count("a question that is printed once") == 1


def test_a_replaced_file_keeps_its_permissions_and_a_new_one_is_private_unless_it_is_shared(tmp_path):
    shared_mode = 0o666 & ~(lambda m: (os.umask(m), m)[1])(os.umask(0))  # the permissions an ordinary new file gets
    old = tmp_path / "kept.txt"
    old.write_text("one\n")
    old.chmod(0o640)
    atomic_write(old, b"two\n")
    assert old.read_text() == "two\n" and stat.S_IMODE(old.stat().st_mode) == 0o640
    private = tmp_path / "private.json"
    atomic_write(private, b"{}")
    assert stat.S_IMODE(private.stat().st_mode) == 0o600
    page = tmp_path / "page.html"
    atomic_write(page, b"<p>", shared=True)
    assert stat.S_IMODE(page.stat().st_mode) == shared_mode


def test_the_page_and_the_constraints_are_readable_by_others_and_the_state_files_are_not(project, rl):
    flow.tree(project, rl)  # records and publishes docs/constraints.md
    ok(rl("view"))
    root = project.project.root
    for shared in (root / "docs" / "research.html", root / "docs" / "constraints.md"):
        assert stat.S_IMODE(shared.stat().st_mode) & 0o044 == 0o044, shared
    assert stat.S_IMODE((root / "research/state/rl-format").stat().st_mode) == 0o600


# -- review point 3 (first round): restores that meet, copies that stop, an export that meets an upgrade -------------


def test_a_restore_that_meets_another_one_stops_and_leaves_the_library_already_in_use(project, rl, tmp_path, monkeypatch):
    from smooth_research.project import Project, load_config
    snap = exported(project, rl, tmp_path)
    dest = tmp_path / "dest"
    real, fired = Store.create, []

    def other_restore_first(shadow, *a, **kw):  # A has begun to build its library; B restores and has been working
        if not fired:
            fired.append(1)
            monkeypatch.setattr(snapshot.Store, "create", staticmethod(real))
            snapshot.restore(str(snap), str(dest))
            with Store(Project(dest.resolve(), load_config(dest.resolve())), "b").write() as tx:
                tx.event("fixture.b", None, "written by the restore that finished first")
        return real(shadow, *a, **kw)
    monkeypatch.setattr(snapshot.Store, "create", staticmethod(other_restore_first))
    config = (dest / "smooth-research.yaml")
    with pytest.raises(RLError) as exc:
        snapshot.restore(str(snap), str(dest))
    assert exc.value.code == "CONFLICT" and "nothing was replaced" in exc.value.message
    with Store(Project(dest.resolve(), load_config(dest.resolve())), "b").read() as tx:  # what B wrote is still there
        assert [e for e in tx.all("Event") if e["type"] == "fixture.b"]
    assert config.read_bytes() == (snap / "smooth-research.yaml").read_bytes() and not list(dest.glob(".restore-*"))


def test_a_restore_that_comes_while_another_publishes_waits_for_it_and_then_stops(project, rl, tmp_path, monkeypatch):
    import threading
    from smooth_research.project import Project, load_config
    snap = exported(project, rl, tmp_path)
    dest = tmp_path / "dest"
    root = dest.resolve()
    objects = root / "research" / "documents" / "objects"
    objects.mkdir(parents=True)
    victim = sorted((snap / "objects").glob("*"))[0]
    (objects / victim.name).write_text("ORIGINAL\n")
    hold = Store(Project(root, load_config(snap, remember=False)), "b")
    outcome: list = []
    with hold._lock(exclusive=True):  # another restore is publishing: the project's write lock is held
        monkeypatch.setattr("smooth_research.store.LOCK_TIMEOUT_S", 30)

        def second():
            try:
                outcome.append(snapshot.restore(str(snap), str(dest)))
            except RLError as exc:
                outcome.append(exc)
        thread = threading.Thread(target=second)
        thread.start()
        thread.join(1.0)
        assert thread.is_alive() and not outcome  # it waits: it has changed nothing
        assert (objects / victim.name).read_text() == "ORIGINAL\n" and not (root / "smooth-research.yaml").exists()
        (root / "research" / "state" / "research.lattice").write_bytes(b"the library the first one made")
    thread.join(30)
    [exc] = outcome
    assert isinstance(exc, RLError) and exc.code == "CONFLICT"
    assert (objects / victim.name).read_text() == "ORIGINAL\n" and not list(objects.glob("*.not-*"))
    assert (root / "research/state/research.lattice").read_bytes() == b"the library the first one made"


def test_a_restore_that_stops_early_leaves_no_configuration_for_the_next_one_to_keep(project, rl, tmp_path):
    snap = exported(project, rl, tmp_path)
    (snap / "smooth-research.yaml").write_text("compute:\n  tests: local\n")
    victim = sorted((snap / "objects").glob("*"))[0]
    whole = victim.read_bytes()
    victim.write_bytes(b"")  # the snapshot is still being copied here: its object is not there yet
    dest = tmp_path / "dest"
    with pytest.raises(RLError) as exc:
        snapshot.restore(str(snap), str(dest))
    assert exc.value.code == "CORRUPT" and not (dest / "smooth-research.yaml").exists()
    victim.write_bytes(whole)  # the copy is finished, and its configuration is the one that counts
    (snap / "smooth-research.yaml").write_text("compute:\n  tests: job\n")
    out = snapshot.restore(str(snap), str(dest))
    assert out["problems"] == [] and "tests: job" in (dest / "smooth-research.yaml").read_text()


def test_a_configuration_left_by_an_interrupted_restore_of_another_snapshot_is_kept_and_said(
        project, rl, tmp_path, monkeypatch):
    """A restore stopped after its configuration was in (the log linked, the process gone); the next one is of another
    snapshot of the project, whose settings differ. The directory's stays, as ever, and the result says which one is
    in use and where the other is."""
    snap_a = exported(project, rl, tmp_path, "snap-a")
    (snap_a / "smooth-research.yaml").write_text("compute:\n  tests: local\n")
    snap_b = tmp_path / "snap-b"
    shutil = snapshot.shutil
    shutil.copytree(snap_a, snap_b)
    (snap_b / "smooth-research.yaml").write_text("compute:\n  tests: job\n")
    dest = tmp_path / "dest"
    real = snapshot.os.link

    def stops(src, dst, **kw):  # the process is gone after the first link into research/state
        if "research/state" in str(dst):
            raise OSError(5, "the process was killed here")
        return real(src, dst, **kw)
    monkeypatch.setattr(snapshot.os, "link", stops)
    with pytest.raises(OSError):
        snapshot.restore(str(snap_a), str(dest))
    monkeypatch.setattr(snapshot.os, "link", real)
    assert "tests: local" in (dest / "smooth-research.yaml").read_text()  # the configuration of the stopped restore
    out = snapshot.restore(str(snap_b), str(dest))
    assert out["problems"] == [] and "tests: local" in (dest / "smooth-research.yaml").read_text()  # a directory's stays
    said = "\n".join(out["kept"])
    assert "smooth-research.yaml was there already and is kept" in said and str(snap_b / "smooth-research.yaml") in said
    third = tmp_path / "dest3"
    third.mkdir()
    (third / "smooth-research.yaml").write_text((snap_b / "smooth-research.yaml").read_text())  # the user's own, the same
    assert "was there already" not in snapshot.restore(str(snap_b), str(third))["summary"]  # nothing to say then


def test_a_log_left_without_a_library_is_kept_aside_and_the_restore_goes_on(project, rl, tmp_path):
    snap = exported(project, rl, tmp_path)
    dest = tmp_path / "dest"
    state = dest / "research" / "state"
    state.mkdir(parents=True)
    (state / "research.lattice-wal").write_bytes(b"a log some earlier restore linked and was killed after")
    out = snapshot.restore(str(snap), str(dest))
    assert out["problems"] == [] and (state / "research.lattice").is_file()
    [aside] = list(state.glob("research.lattice-wal.stray*"))
    assert aside.read_bytes().startswith(b"a log some earlier") and aside.name in "\n".join(out["kept"])


def test_an_object_that_changed_after_the_snapshot_was_checked_stops_the_restore_before_anything_is_published(
        project, rl, tmp_path, monkeypatch):
    snap = exported(project, rl, tmp_path)
    dest = tmp_path / "dest"
    victim = sorted((snap / "objects").glob("*"))[0]
    real, calls = snapshot.shutil.copyfile, []

    def partial(src, dst, **kw):  # the snapshot is copied over in place while this reads it: the first bytes only
        if victim.name in str(dst) and not calls:
            calls.append(1)
            Path(dst).write_bytes(Path(src).read_bytes()[:4])
            return dst
        return real(src, dst, **kw)
    monkeypatch.setattr(snapshot.shutil, "copyfile", partial)
    with pytest.raises(RLError) as exc:
        snapshot.restore(str(snap), str(dest))
    assert exc.value.code == "CORRUPT" and "changed while it was copied" in exc.value.message
    assert not (dest / "research/state/research.lattice").exists() and not (dest / "smooth-research.yaml").exists()
    assert not (dest / "research/documents/objects" / victim.name).exists()
    monkeypatch.setattr(snapshot.shutil, "copyfile", real)
    out = snapshot.restore(str(snap), str(dest))  # whole now: the same command again
    assert out["problems"] == [] and digest_file(dest / "research/documents/objects" / victim.name) == digest_file(victim)


def test_a_copy_that_stops_leaves_no_half_object_and_the_original_put_aside_stays_when_it_is_run_again(
        project, rl, tmp_path, monkeypatch):
    snap = exported(project, rl, tmp_path)
    dest = tmp_path / "dest"
    objects = dest / "research" / "documents" / "objects"
    objects.mkdir(parents=True)
    victim = sorted((snap / "objects").glob("*"))[0]
    (objects / victim.name).write_text("ORIGINAL\n")
    real, calls = snapshot.shutil.copyfile, []

    def stops_halfway(src, dst, **kw):
        if victim.name in str(dst) and not calls:  # the copy of the object that has another one in its place
            calls.append(1)
            Path(dst).write_text("PART")  # what an interrupted copy leaves where it writes
            raise OSError(28, "No space left on device")
        return real(src, dst, **kw)
    monkeypatch.setattr(snapshot.shutil, "copyfile", stops_halfway)
    with pytest.raises(OSError):
        snapshot.restore(str(snap), str(dest))
    assert not (objects / victim.name).exists()  # the half copy was beside its place and is gone
    [aside] = list(objects.glob(f"{victim.name}.not-*"))
    assert aside.read_text() == "ORIGINAL\n"
    monkeypatch.setattr(snapshot.shutil, "copyfile", real)
    out = snapshot.restore(str(snap), str(dest))
    assert out["problems"] == [] and digest_file(objects / victim.name) == digest_file(victim)
    assert aside.read_text() == "ORIGINAL\n" and len(list(objects.glob(f"{victim.name}.not-*"))) == 1
    assert aside.name in "\n".join(out["kept"]) and "earlier restore" in out["summary"]  # where the original is, said again


def test_a_configuration_copy_that_stops_leaves_none_and_the_retry_has_the_whole_of_it(project, rl, tmp_path, monkeypatch):
    snap = exported(project, rl, tmp_path)
    dest = tmp_path / "dest"
    real, calls = snapshot.atomic_write, []

    def stops(path, data, **kw):
        if Path(path).name == "smooth-research.yaml" and not calls:
            calls.append(1)
            raise OSError(28, "No space left on device")
        return real(path, data, **kw)
    monkeypatch.setattr(snapshot, "atomic_write", stops)
    with pytest.raises(OSError):
        snapshot.restore(str(snap), str(dest))
    assert not (dest / "smooth-research.yaml").exists()
    monkeypatch.setattr(snapshot, "atomic_write", real)
    out = snapshot.restore(str(snap), str(dest))
    assert out["problems"] == [] and (dest / "smooth-research.yaml").read_bytes() == (snap / "smooth-research.yaml").read_bytes()


def test_an_export_that_meets_an_upgrade_between_the_format_check_and_the_read_is_refused(project, rl, tmp_path,
                                                                                         monkeypatch):
    from contextlib import contextmanager
    flow.designed(project, rl)
    real_read = Store.read

    @contextmanager
    def upgraded_meanwhile(self, *a, **k):  # the format was fine when it was checked; the Meta read after it is newer
        with real_read(self, *a, **k) as tx:
            real_meta = tx.meta
            tx.meta = lambda: {**real_meta(), "schema_version": schema.SCHEMA_VERSION + 1}
            yield tx
    monkeypatch.setattr(Store, "read", upgraded_meanwhile)
    out = tmp_path / "snap"
    code, _, err = rl("export", "--out", str(out))
    assert code != 0 and "newer smooth-research" in err and not out.exists()


def test_a_snapshot_whose_meta_is_newer_than_its_own_format_is_not_restored(project, rl, tmp_path):
    import json
    snap = exported(project, rl, tmp_path)
    data = json.loads((snap / "snapshot.json").read_text())
    data["meta"]["schema_version"] = schema.SCHEMA_VERSION + 1
    (snap / "snapshot.json").write_text(json.dumps(data))
    dest = tmp_path / "dest"
    with pytest.raises(RLError) as exc:
        snapshot.restore(str(snap), str(dest))
    assert exc.value.code == "CORRUPT" and "export it again" in exc.value.message and not (dest / "research").exists()
