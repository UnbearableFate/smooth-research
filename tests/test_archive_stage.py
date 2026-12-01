"""Staging an archive of a commit when two runs of the same commit meet (design 12-01, E10): each unpacks into a
directory of its own and renames it into place whole; the second to publish uses what is there, and whoever reads
after the first report of readiness finds the files."""

from __future__ import annotations

import io
import subprocess
import tarfile
import time
from pathlib import Path

from smooth_research import compute

SHA = "a" * 40


def tar_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def ssh_script(ws: Path, sub: str = "") -> str:
    """The script the ssh variant sends: the same head and tail as the printed steps."""
    proj = "$snap" + (f"/{sub}" if sub else "")
    script = ("set -eu\n" + compute.snapshot_head(str(ws), SHA, proj).replace("exit 0", "cat >/dev/null; exit 0")
              + 'tar -x -C "$tmp"\n' + compute.snapshot_tail(proj))
    return "; ".join(script.splitlines())  # one line to copy, as the printed command has it


def run(script: str, data: bytes) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", "-c", script], input=data, capture_output=True, timeout=30)


def test_the_second_publisher_of_one_commit_does_not_publish_an_empty_directory_over_the_first(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    files = {"README.md": "the code\n", "src/avg/sim.py": "def error(): pass\n"}
    whole = tar_bytes(files)
    slow = subprocess.Popen(["sh", "-c", ssh_script(ws)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)  # A: unpacking, its tar not all there yet
    slow.stdin.write(whole[:600])
    slow.stdin.flush()
    time.sleep(0.5)
    b = run(ssh_script(ws), whole)  # B starts, unpacks and publishes meanwhile (it used to delete A's directory first)
    assert b.returncode == 0 and b"staged:" in b.stdout, b.stderr
    snap = ws / "snapshots" / SHA
    assert (snap / "README.md").read_text() == "the code\n"  # a reader after B's report finds the files
    slow.stdin.write(whole[600:])
    slow.stdin.close()
    out, err = slow.communicate(timeout=30)
    assert slow.returncode == 0, err
    assert b"already staged" in out and b"another run published it first" in out
    assert (snap / "src/avg/sim.py").read_text() == "def error(): pass\n" and (snap / "README.md").is_file()
    assert not [p.name for p in (ws / "snapshots").iterdir() if p.name.startswith(".")]  # nobody left a directory
    c = run(ssh_script(ws), whole)  # a reader of the staged commit: nothing to do
    assert c.returncode == 0 and b"already staged" in c.stdout
    assert not (snap / "README.md").stat().st_mode & 0o222  # read-only, as before


def test_a_directory_that_is_there_without_the_project_is_refused_not_used(tmp_path):
    ws = tmp_path / "ws"
    (ws / "snapshots" / SHA).mkdir(parents=True)  # the directory an older script could leave empty
    done = run(ssh_script(ws, "proj"), tar_bytes({"proj/x": "x\n"}))
    assert done.returncode == 1 and b"incomplete" in done.stderr


def test_the_upload_variant_extracts_its_own_file_and_removes_it(tmp_path):
    ws = tmp_path / "ws"
    (ws / "snapshots").mkdir(parents=True)
    mine, other = ws / "snapshots" / f"{SHA}.111-1.tar", ws / "snapshots" / f"{SHA}.222-2.tar"
    mine.write_bytes(tar_bytes({"README.md": "mine\n"}))
    other.write_bytes(tar_bytes({"README.md": "other\n"}))  # another run's upload of the same commit
    proj = "$snap"
    script = ("set -eu\n" + compute.snapshot_head(str(ws), SHA, proj, str(mine)) + f'tar -xf "{mine}" -C "$tmp"\n'
              + compute.snapshot_tail(proj))
    done = subprocess.run(["sh", "-c", script], capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert (ws / "snapshots" / SHA / "README.md").read_text() == "mine\n"
    assert not mine.exists() and other.exists()  # its own tar is gone, another run's is not touched
