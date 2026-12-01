"""Staging an archive of a commit (design 12-01, E10, and review point 4): each publisher unpacks into a directory of its
own and renames it into place whole; the second to publish uses what is there, and whoever reads after the first report of
readiness finds the files. Nothing is published that is not the whole commit: a stream cut off between two members, a
producer that failed, a missing project directory; what is there already is used only when it holds the files; the
read-only tree is made before it is renamed; the upload goes whatever happens."""

from __future__ import annotations

import io
import os
import signal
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


def sent(archive: bytes, got: int | None = None) -> bytes:
    """What the sender puts on the stream: the archive's length, a line, then the archive (got: only that many bytes of it
    arrive, as when the connection stops)."""
    return f"{len(archive)}\n".encode() + (archive if got is None else archive[:got])


def snapshots(ws: Path) -> list[str]:
    return sorted(p.name for p in (ws / "snapshots").iterdir()) if (ws / "snapshots").exists() else []


def test_the_second_publisher_of_one_commit_does_not_publish_an_empty_directory_over_the_first(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    files = {"README.md": "the code\n", "src/avg/sim.py": "def error(): pass\n"}
    whole = tar_bytes(files)
    slow = subprocess.Popen(["sh", "-c", ssh_script(ws)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)  # A: receiving, its tar not all there yet
    slow.stdin.write(sent(whole)[:600])
    slow.stdin.flush()
    time.sleep(0.5)
    b = run(ssh_script(ws), sent(whole))  # B starts, unpacks and publishes meanwhile (it used to delete A's directory first)
    assert b.returncode == 0 and b"staged:" in b.stdout, b.stderr
    snap = ws / "snapshots" / SHA
    assert (snap / "README.md").read_text() == "the code\n"  # a reader after B's report finds the files
    slow.stdin.write(sent(whole)[600:])
    slow.stdin.close()
    out, err = slow.communicate(timeout=30)
    assert slow.returncode == 0, err
    assert b"already staged" in out and b"the same files as this commit" in out
    assert (snap / "src/avg/sim.py").read_text() == "def error(): pass\n" and (snap / "README.md").is_file()
    assert snapshots(ws) == [SHA]  # nobody left a directory of their own, and no note of an earlier time
    c = run(ssh_script(ws), sent(whole))  # a reader of the staged commit: nothing to do
    assert c.returncode == 0 and b"already staged" in c.stdout
    assert not (snap / "README.md").stat().st_mode & 0o222  # read-only, as before


def test_a_directory_that_is_there_without_the_project_is_put_aside_and_replaced_by_the_whole_commit(tmp_path):
    ws = tmp_path / "ws"
    (ws / "snapshots" / SHA).mkdir(parents=True)  # the directory an older script could leave empty
    done = run(ssh_script(ws, "proj"), sent(tar_bytes({"proj/x": "x\n", "README": "r\n"})))
    assert done.returncode == 0 and b"kept as" in done.stdout, done.stderr
    assert (ws / "snapshots" / SHA / "proj" / "x").read_text() == "x\n"
    [aside] = [p for p in (ws / "snapshots").iterdir() if ".incomplete." in p.name]
    assert not list(aside.iterdir())  # what was there is kept, not deleted


def test_a_directory_that_holds_the_files_of_the_commit_is_used(tmp_path):
    ws = tmp_path / "ws"
    files = {"proj/x": "x\n", "README": "r\n"}
    snap = ws / "snapshots" / SHA
    for name, text in files.items():  # staged by an earlier build: the files, read-only
        (snap / name).parent.mkdir(parents=True, exist_ok=True)
        (snap / name).write_text(text)
    subprocess.run(["chmod", "-R", "a-w", str(snap)], check=True)
    done = run(ssh_script(ws, "proj"), sent(tar_bytes(files)))
    assert done.returncode == 0 and b"already staged" in done.stdout
    assert not [p for p in (ws / "snapshots").iterdir() if ".incomplete." in p.name]
    # the same names and as many files, but a file written short (an earlier build's publisher stopped in it): replaced
    short = tmp_path / "ws2"
    old = short / "snapshots" / SHA
    for name, text in files.items():
        (old / name).parent.mkdir(parents=True, exist_ok=True)
        (old / name).write_text(text[:1])
    again = run(ssh_script(short, "proj"), sent(tar_bytes(files)))
    assert again.returncode == 0 and b"kept as" in again.stdout and (short / "snapshots" / SHA / "proj" / "x").read_text() == "x\n"
    # the right files, writable (an earlier build's publisher was stopped before it made them read-only): not noted as done
    writable = tmp_path / "ws3"
    for name, text in files.items():
        (writable / "snapshots" / SHA / name).parent.mkdir(parents=True, exist_ok=True)
        (writable / "snapshots" / SHA / name).write_text(text)
    third = run(ssh_script(writable, "proj"), sent(tar_bytes(files)))
    assert third.returncode == 0 and b"kept as" in third.stdout
    assert not (writable / "snapshots" / SHA / "README").stat().st_mode & 0o222


def test_a_stream_cut_off_anywhere_is_not_a_snapshot_even_where_it_ends_in_zeros(tmp_path):
    ws = tmp_path / "ws"
    whole = tar_bytes({"a.txt": "a\n", "mask.bin": "\0" * 5000, "z.dat": "z\n"})  # an archive of a mask of zero bytes
    for cut in (1024, 2048, 1024 + 300, 1024 + 512 + 4096, len(whole) - 1024):  # at a member, in one, in the zeros, at the end
        done = run(ssh_script(ws), sent(whole, cut))
        assert done.returncode != 0 and b"staged:" not in done.stdout, (cut, done.stdout)
        assert snapshots(ws) == [], (cut, snapshots(ws))  # no directory, no note, no partial one
    nothing = run(ssh_script(ws), b"")  # the sender never got as far as the length
    assert nothing.returncode != 0 and snapshots(ws) == []
    retried = run(ssh_script(ws), sent(whole))  # the complete stream is not refused for what the cut ones left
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
    done = run(ssh_script(ws, "proj/sub"), sent(tar_bytes({"README": "r\n"})))  # a commit from before the project existed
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
    done = run(ssh_script(ws), sent(tar_bytes({"a/b.txt": "b\n", "c.txt": "c\n"})),
               env={"PATH": f"{shim}:{os.environ['PATH']}"})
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
    already.write_bytes(tar_bytes({"README.md": "mine\n"}))  # the same commit: the same files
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
    local = f"research/artifacts/snapshots/{sha}.archive.tar"
    assert local in one and local in two and ".archive.tar.part." in one and "$$" in one  # one local file, whole or none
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
            if "ssh -T" in x][0].strip()
    env = {**os.environ, "PATH": f"{shim}:{os.environ['PATH']}"}
    done = subprocess.run(["sh", "-c", line], capture_output=True, text=True, timeout=60, env=env)
    assert done.returncode == 0 and "staged:" in done.stdout, (done.stdout, done.stderr)
    assert (ws / "snapshots" / sha / "proj" / "a.py").read_text() == "proj/a.py\n"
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


# -- review point 4, second round: paths, signals, producers --------------------------------------------------------------


def make_repo(tmp_path: Path, files: dict[str, str], filter_cmd: str | None = None) -> tuple[Path, str]:
    from conftest import git
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    if filter_cmd:
        (repo / ".gitattributes").write_text("*.dat filter=slow\n")
        git(repo, "config", "filter.slow.smudge", filter_cmd)
        git(repo, "config", "filter.slow.clean", "cat")
        git(repo, "config", "filter.slow.required", "true")  # a filter that must work: git archive fails when it does not
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    return repo, git(repo, "rev-parse", "HEAD")


def steps_of(project, tmp_path, repo, sha, ws, connect="ssh", sub="proj"):
    from smooth_research.project import Project, Resource
    res = Resource(name="far", kind="remote", host="h", connect=connect, server="s", workspace=str(ws), code="archive")
    snap = f"{ws}/snapshots/{sha}"
    where = {"layout": "snapshot", "snapshot": snap, "project": f"{snap}/{sub}" if sub else snap, "source": snap}
    return compute._snapshot_steps(Project(repo, {}), res, sha, {"checkout": str(repo)}, where)


def ssh_shim(tmp_path: Path) -> dict:
    shim = tmp_path / "bin"
    shim.mkdir(exist_ok=True)
    (shim / "ssh").write_text('#!/bin/sh\necho called >> "$0.log"\nwhile [ "${1#-}" != "$1" ]; do [ "$1" = -o ] && shift; shift; done\n'
                              'shift\nexec sh -c "$*"\n')
    (shim / "ssh").chmod(0o755)
    return {**os.environ, "PATH": f"{shim}:{os.environ['PATH']}"}


def test_a_workspace_with_spaces_and_a_project_directory_with_quotes_are_values_not_syntax(project, tmp_path):
    repo, sha = make_repo(tmp_path, {'Study "A"/a.py': "a\n", "Study 'B'/b.py": "b\n", "README": "r\n"})
    ws = tmp_path / "my work space" / "it's here"
    env = ssh_shim(tmp_path)
    for sub in ('Study "A"', "Study 'B'"):
        sha_ws = tmp_path / f"w-{abs(hash(sub))}" / "it's here"
        line = [x for x in steps_of(project, tmp_path, repo, sha, sha_ws, sub=sub) if "ssh -T" in x][0].strip()
        done = subprocess.run(["sh", "-c", line], capture_output=True, text=True, timeout=60, env=env)
        assert done.returncode == 0 and "staged:" in done.stdout, (sub, done.stdout, done.stderr)
        assert (sha_ws / "snapshots" / sha / sub).is_dir()
    del ws


def test_an_upload_path_with_spaces_and_a_quote_is_removed_and_a_cancelled_script_cleans_up(tmp_path):
    ws = tmp_path / "shared data" / "it's"
    (ws / "snapshots").mkdir(parents=True)
    up = ws / "snapshots" / f"{SHA}.1-1.tar"
    up.write_bytes(tar_bytes({"README": "r\n"}))
    script = "set -eu\n" + compute.snapshot_script(str(ws), SHA, "", "file", tar=str(up))
    done = subprocess.run(["sh", "-c", script], capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert (ws / "snapshots" / SHA / "README").is_file() and not up.exists()
    # cancelled while it unpacks: its directory and its upload go (TERM is trapped, and the end is the trap's)
    other = ws / "snapshots" / f"{'b' * 40}.2-2.tar"
    other.write_bytes(tar_bytes({"README": "r\n"}))
    shim = tmp_path / "bin"
    shim.mkdir()
    real = subprocess.run(["sh", "-c", "command -v tar"], capture_output=True, text=True).stdout.strip()
    (shim / "tar").write_text(f'#!/bin/sh\nif [ "$1" = -xf ]; then sleep 30; fi\nexec {real} "$@"\n')
    (shim / "tar").chmod(0o755)
    proc = subprocess.Popen(["sh", "-c", "set -eu\n" + compute.snapshot_script(str(ws), "b" * 40, "", "file", tar=str(other))],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                            env={**os.environ, "PATH": f"{shim}:{os.environ['PATH']}"})
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not [p for p in (ws / "snapshots").iterdir() if p.name.startswith(".")]:
        time.sleep(0.05)
    assert [p for p in (ws / "snapshots").iterdir() if p.name.startswith(".")]  # it is unpacking
    os.killpg(proc.pid, signal.SIGTERM)  # a scheduler's cancel goes to the whole group, the unpacking tar too
    proc.communicate(timeout=30)
    assert proc.returncode != 0
    assert not other.exists() and not [p for p in (ws / "snapshots").iterdir() if p.name.startswith(".")]
    assert not (ws / "snapshots" / ("b" * 40)).exists()


def test_a_producer_that_fails_sends_nothing_and_two_that_meet_each_make_their_own_file(project, tmp_path):
    repo, sha = make_repo(tmp_path, {"proj/a.py": "a\n", "proj/z.dat": "z\n"}, filter_cmd="/nonexistent/helper %f")
    ws = tmp_path / "ws"
    env = ssh_shim(tmp_path)
    line = [x for x in steps_of(project, tmp_path, repo, sha, ws) if "ssh -T" in x][0].strip()
    failed = subprocess.run(["sh", "-c", line], capture_output=True, text=True, timeout=60, env=env)
    assert failed.returncode != 0 and not (ws / "snapshots").exists()  # nothing reached the host
    assert not (tmp_path / "bin" / "ssh.log").exists()  # and ssh was not even started
    from conftest import git
    git(repo, "config", "filter.slow.smudge", "sleep 1; cat")  # the helper is there now, and slow: two producers overlap
    procs = [subprocess.Popen(["sh", "-c", line], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
             for _ in range(2)]
    outs = [p.communicate(timeout=60) for p in procs]
    assert [p.returncode for p in procs] == [0, 0], outs
    assert (ws / "snapshots" / sha / "proj" / "z.dat").read_text() == "z\n"
    cache = repo / "research" / "artifacts" / "snapshots" / f"{sha}.archive.tar"  # (the project of steps_of is the repo)
    assert cache.is_file() and not list(cache.parent.glob("*.part.*"))



def test_a_tree_with_a_link_to_what_is_only_on_the_compute_side_is_the_same_tree_for_the_second_publisher(tmp_path):
    """The archive of a commit holds `corpus -> ../datasets/installed-on-worker`; the host that stages it does not have the
    target. Two whole publishers: the second one finds the same files (a link is compared by its value, never followed)
    and leaves the tree a reader is using where it is."""
    ws = tmp_path / "ws"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        data = b"print(1)\n"
        info = tarfile.TarInfo("model.py")
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo("corpus")
        link.type = tarfile.SYMTYPE
        link.linkname = "../datasets/installed-on-worker"
        t.addfile(link)
    whole = buf.getvalue()
    first = run(ssh_script(ws), sent(whole))
    assert first.returncode == 0 and b"staged:" in first.stdout, first.stderr
    inode = (ws / "snapshots" / SHA).stat().st_ino
    second = run(ssh_script(ws), sent(whole))
    assert second.returncode == 0 and b"already staged" in second.stdout, second.stderr
    assert snapshots(ws) == [SHA] and (ws / "snapshots" / SHA).stat().st_ino == inode  # nobody moved it


def test_a_tree_that_cannot_be_compared_is_kept_and_nothing_is_staged(tmp_path):
    ws = tmp_path / "ws"
    snap = ws / "snapshots" / SHA
    (snap / "dir").mkdir(parents=True)
    (snap / "dir" / "a").write_text("a\n")
    (snap / "b").write_text("b\n")
    os.chmod(snap / "dir", 0)  # a directory that cannot be read: the comparison has no answer
    try:
        done = run(ssh_script(ws), sent(tar_bytes({"dir/a": "a\n", "b": "b\n"})))
    finally:
        os.chmod(snap / "dir", 0o755)
    assert done.returncode == 1 and b"cannot be compared" in done.stderr, (done.stdout, done.stderr)
    assert snapshots(ws) == [SHA] and (snap / "b").exists()  # what is published is where it was, whole
