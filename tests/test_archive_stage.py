"""Staging an archive of a commit (design 12-01, E10, and review point 4): each publisher unpacks into a directory of its
own and renames it into place whole; the second to publish uses what is there, and whoever reads after the first report of
readiness finds the files. Nothing is published that is not the whole commit: a stream cut off between two members, a
producer that failed, a missing project directory; what is there already is used only when it holds the files; the
read-only tree is made before it is renamed; the upload goes whatever happens."""

from __future__ import annotations

import io
import os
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
    """The script the ssh variant sends: the same lines as the printed steps, joined into one command line."""
    return "; ".join(("set -eu\n" + compute.snapshot_script(str(ws), SHA, sub, "stream")).splitlines())


def run(script: str, data: bytes = b"", env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", "-c", script], input=data, capture_output=True, timeout=30,
                          env={**os.environ, **(env or {})})


def snapshots(ws: Path) -> list[str]:
    return sorted(p.name for p in (ws / "snapshots").iterdir()) if (ws / "snapshots").exists() else []


def test_the_second_publisher_of_one_commit_does_not_publish_an_empty_directory_over_the_first(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    files = {"README.md": "the code\n", "src/avg/sim.py": "def error(): pass\n"}
    whole = tar_bytes(files)
    slow = subprocess.Popen(["sh", "-c", ssh_script(ws)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)  # A: receiving, its tar not all there yet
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
    assert b"already staged" in out and b"the files of this commit are there" in out
    assert (snap / "src/avg/sim.py").read_text() == "def error(): pass\n" and (snap / "README.md").is_file()
    assert snapshots(ws) == [SHA, f"{SHA}.ok"]  # nobody left a directory of their own
    c = run(ssh_script(ws), whole)  # a reader of the staged commit: nothing to do
    assert c.returncode == 0 and b"already staged" in c.stdout
    assert not (snap / "README.md").stat().st_mode & 0o222  # read-only, as before


def test_a_directory_that_is_there_without_the_project_is_put_aside_and_replaced_by_the_whole_commit(tmp_path):
    ws = tmp_path / "ws"
    (ws / "snapshots" / SHA).mkdir(parents=True)  # the directory an older script could leave empty
    done = run(ssh_script(ws, "proj"), tar_bytes({"proj/x": "x\n", "README": "r\n"}))
    assert done.returncode == 0 and b"kept as" in done.stdout, done.stderr
    assert (ws / "snapshots" / SHA / "proj" / "x").read_text() == "x\n"
    [aside] = [p for p in (ws / "snapshots").iterdir() if ".incomplete." in p.name]
    assert not list(aside.iterdir())  # what was there is kept, not deleted


def test_a_directory_that_holds_the_files_of_the_commit_is_used_and_noted(tmp_path):
    ws = tmp_path / "ws"
    files = {"proj/x": "x\n", "README": "r\n"}
    snap = ws / "snapshots" / SHA
    for name, text in files.items():  # staged by an earlier build: the files, and no note
        (snap / name).parent.mkdir(parents=True, exist_ok=True)
        (snap / name).write_text(text)
    done = run(ssh_script(ws, "proj"), tar_bytes(files))
    assert done.returncode == 0 and b"already staged" in done.stdout and (ws / "snapshots" / f"{SHA}.ok").exists()
    assert not [p for p in (ws / "snapshots").iterdir() if ".incomplete." in p.name]


def test_a_stream_cut_off_between_two_members_is_not_a_snapshot(tmp_path):
    ws = tmp_path / "ws"
    whole = tar_bytes({"a.txt": "a\n", "b.txt": "b\n", "z.dat": "z\n"})
    for cut in (1024, 2048, 1024 + 300):  # after one member, after two, in the middle of the second
        done = run(ssh_script(ws), whole[:cut])
        assert done.returncode != 0 and b"staged:" not in done.stdout, (cut, done.stdout)
        assert snapshots(ws) == [], (cut, snapshots(ws))  # no directory, no note, no partial one
    retried = run(ssh_script(ws), whole)  # the complete stream is not refused for what the cut one left
    assert retried.returncode == 0 and (ws / "snapshots" / SHA / "z.dat").read_text() == "z\n"


def test_a_producer_that_failed_leaves_nothing_staged_and_the_retry_is_whole(tmp_path):
    ws = tmp_path / "ws"
    whole = tar_bytes({"a.txt": "a\n", "z.dat": "z\n"})
    done = run("set -eu\n" + compute.snapshot_script(str(ws), SHA, "", "local", produce="sh -c 'echo partial; exit 128'"))
    assert done.returncode != 0 and snapshots(ws) == []
    good = tmp_path / "whole.tar"
    good.write_bytes(whole)
    ok = run("set -eu\n" + compute.snapshot_script(str(ws), SHA, "", "local", produce=f"cat {good}"))
    assert ok.returncode == 0 and (ws / "snapshots" / SHA / "z.dat").is_file()


def test_a_project_directory_that_the_archive_does_not_have_stops_the_first_try(tmp_path):
    ws = tmp_path / "ws"
    done = run(ssh_script(ws, "proj/sub"), tar_bytes({"README": "r\n"}))  # a commit from before the project existed
    assert done.returncode == 1 and b"proj/sub is not in the archive" in done.stderr
    assert snapshots(ws) == []  # not "staged": the second try would have been the one to say so


def test_the_tree_is_read_only_before_it_is_renamed_into_place(tmp_path):
    ws = tmp_path / "ws"
    shim = tmp_path / "bin"
    shim.mkdir()
    real = subprocess.run(["sh", "-c", "command -v mv"], capture_output=True, text=True).stdout.strip()
    (shim / "mv").write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "-T" ] && [ -n "$(find "$2" ! -type l -perm /222 -print -quit)" ]; then '
        'echo "writable when renamed: $2" >&2; exit 99; fi\n'
        f'exec {real} "$@"\n')
    (shim / "mv").chmod(0o755)
    done = run(ssh_script(ws), tar_bytes({"a/b.txt": "b\n", "c.txt": "c\n"}), env={"PATH": f"{shim}:{os.environ['PATH']}"})
    assert done.returncode == 0, done.stderr  # it was never writable at the rename: a script killed after it left a whole one
    assert not (ws / "snapshots" / SHA / "c.txt").stat().st_mode & 0o222


def test_the_upload_variant_extracts_its_own_file_and_removes_it_whatever_happens(tmp_path):
    ws = tmp_path / "ws"
    (ws / "snapshots").mkdir(parents=True)
    mine, other = ws / "snapshots" / f"{SHA}.111-1.tar", ws / "snapshots" / f"{SHA}.222-2.tar"
    mine.write_bytes(tar_bytes({"README.md": "mine\n"}))
    other.write_bytes(tar_bytes({"README.md": "other\n"}))  # another run's upload of the same commit
    script = "set -eu\n" + compute.snapshot_script(str(ws), SHA, "", "file", tar=str(mine))
    done = subprocess.run(["sh", "-c", script], capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert (ws / "snapshots" / SHA / "README.md").read_text() == "mine\n"
    assert not mine.exists() and other.exists()  # its own tar is gone, another run's is not touched
    cut = ws / "snapshots" / f"{SHA[:-1]}b.333-3.tar"  # an upload that was cut off, for another commit
    cut.write_bytes(tar_bytes({"a": "a\n", "b": "b\n"})[:1024])
    sha_b = SHA[:-1] + "b"
    failed = subprocess.run(["sh", "-c", "set -eu\n" + compute.snapshot_script(str(ws), sha_b, "", "file", tar=str(cut))],
                            capture_output=True, timeout=30)
    assert failed.returncode == 1 and not cut.exists()  # it failed, and its upload is not left on the host
    assert not (ws / "snapshots" / sha_b).exists() and not [p for p in (ws / "snapshots").iterdir() if p.name.startswith(".")]
    already = ws / "snapshots" / f"{SHA}.444-4.tar"  # staged already: the upload of a later run goes too
    already.write_bytes(tar_bytes({"README.md": "x\n"}))
    again = subprocess.run(["sh", "-c", "set -eu\n" + compute.snapshot_script(str(ws), SHA, "", "file", tar=str(already))],
                           capture_output=True, timeout=30)
    assert again.returncode == 0 and b"already staged" in again.stdout and not already.exists()


def test_the_local_copy_of_an_upload_is_one_per_commit_and_the_remote_name_is_the_publishers(project):
    from smooth_research.project import Resource
    res = Resource(name="far", kind="remote", host="h", connect="pi-env-mcp", server="s", workspace="/ws",
                   code="archive", jobs="shell")
    facts = {"checkout": str(project.project.root)}
    sha = "b" * 40
    where = {"layout": "snapshot", "snapshot": f"/ws/snapshots/{sha}", "project": f"/ws/snapshots/{sha}",
             "source": f"/ws/snapshots/{sha}"}
    one = "\n".join(compute._snapshot_steps(project.project, res, sha, facts, where))
    time.sleep(1.1)  # another run, a second later
    two = "\n".join(compute._snapshot_steps(project.project, res, sha, facts, where))
    local = f"research/artifacts/snapshots/{sha}.tar"
    assert local in one and local in two and ".part." in one  # one local file, made whole or not at all
    uploads = {line.split("-> ")[1] for text in (one, two) for line in text.splitlines() if "pi-env-mcp upload" in line}
    assert len(uploads) == 2  # the host's copy is each publisher's own


def test_the_printed_ssh_command_stages_a_real_commit_through_the_layers_of_quoting(project, tmp_path):
    """The line a user copies: git archive piped into ssh, whose arguments the remote shell reads again. A stand-in ssh joins
    its arguments into one command line for sh, as ssh does."""
    from conftest import git
    from smooth_research.project import Resource
    repo = tmp_path / "repo"
    (repo / "proj").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    for name in ("proj/a.py", "proj/b.py", "README"):
        (repo / name).write_text(f"{name}\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    sha = git(repo, "rev-parse", "HEAD")
    ws = tmp_path / "ws"
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "ssh").write_text('#!/bin/sh\nwhile [ "${1#-}" != "$1" ]; do [ "$1" = -o ] && shift; shift; done\nshift\nexec sh -c "$*"\n')
    (shim / "ssh").chmod(0o755)
    res = Resource(name="far", kind="remote", host="h", connect="ssh", workspace=str(ws), code="archive")
    snap = f"{ws}/snapshots/{sha}"
    where = {"layout": "snapshot", "snapshot": snap, "project": f"{snap}/proj", "source": snap}
    from smooth_research.project import Project
    line = [x for x in compute._snapshot_steps(Project(repo, {}), res, sha, {"checkout": str(repo)}, where)
            if x.lstrip().startswith("git -C")][0]
    env = {**os.environ, "PATH": f"{shim}:{os.environ['PATH']}"}
    done = subprocess.run(["sh", "-c", line], capture_output=True, text=True, timeout=60, env=env)
    assert done.returncode == 0 and "staged:" in done.stdout, (done.stdout, done.stderr)
    assert (ws / "snapshots" / sha / "proj" / "a.py").read_text() == "proj/a.py\n" and (ws / "snapshots" / f"{sha}.ok").exists()
    again = subprocess.run(["sh", "-c", line], capture_output=True, text=True, timeout=60, env=env)
    assert again.returncode == 0 and "already staged" in again.stdout, (again.stdout, again.stderr)


def test_the_printed_scripts_of_a_shared_filesystem_and_of_a_host_that_fetches_by_git_stage_a_real_commit(tmp_path):
    """connect: local (the archive is made here) and code: git on a host (it is made from the host's bare clone): the heredoc
    each prints is run as the user would run it."""
    from conftest import git
    from smooth_research.project import Project, Resource
    repo = tmp_path / "repo"
    (repo / "proj").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / "proj" / "a.py").write_text("a\n")
    (repo / "README").write_text("r\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    sha = git(repo, "rev-parse", "HEAD")

    def staged(res: Resource, ws: Path, facts: dict, text_filter=lambda x: x) -> subprocess.CompletedProcess:
        snap = f"{ws}/snapshots/{sha}"
        where = {"layout": "snapshot", "snapshot": snap, "project": f"{snap}/proj", "source": snap}
        steps = "\n".join(compute._snapshot_steps(Project(repo, {}), res, sha, facts, where))
        [script] = [x for x in _heredocs(steps)]
        return subprocess.run(["sh", "-s"], input=text_filter(script), text=True, capture_output=True, timeout=60)

    ws = tmp_path / "ws-local"
    local = Resource(name="shared", kind="remote", connect="local", jobs="mcp:pbs", workspace=str(ws), code="archive")
    done = staged(local, ws, {"checkout": str(repo)})
    assert done.returncode == 0 and (ws / "snapshots" / sha / "proj" / "a.py").is_file(), done.stderr

    bare = tmp_path / "bare"  # a host that fetches by git: its repository is at hand, so the fetch is the clone of it
    subprocess.run(["git", "clone", "-q", "--bare", str(repo), str(bare)], check=True, capture_output=True)
    ws2 = tmp_path / "ws-git"
    host = Resource(name="far", kind="remote", host="h", connect="local", jobs="mcp:pbs", workspace=str(ws2), code="git",
                    git_url=str(bare))
    done = staged(host, ws2, {"checkout": str(repo), "url": str(bare), "branch": None, "pushed": []})
    assert done.returncode == 0 and (ws2 / "snapshots" / sha / "proj" / "a.py").is_file(), done.stderr


def _heredocs(text: str) -> list[str]:
    out, cur = [], None
    for line in text.splitlines():
        if line.rstrip().endswith("<<'SR_EOF'"):
            cur = []
        elif cur is not None and line == "SR_EOF":
            out.append("\n".join(x[3:] if x.startswith("   ") else x for x in cur) + "\n")
            cur = None
        elif cur is not None:
            cur.append(line)
    return out
