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
from smooth_research.project import find_project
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
