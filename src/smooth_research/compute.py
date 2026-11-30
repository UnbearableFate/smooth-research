"""Compute resources (compute in smooth-research.yaml): where experiments run, how the agent reaches each one and
how the code of a commit gets there.

rl connects to, copies to and starts nothing on any of them. It reads the configuration, checks what it can see
locally (the ssh command, the git remote, whether a commit is on a branch and pushed as of the last push or
fetch) and prints the steps for the agent's own tools: Bash, ssh, pi-env-mcp, and the MCP server or skill that
submits jobs. That MCP server is reached through the resource's connection: under pi-env-mcp, pi-env-mcp runs it
on the host and offers its tools as its own (Resource.executor). The one exception is the git side of sync: for the resources that fetch code by git, rl compute
sync pushes the current branch, after creating the git remote as a
private GitHub repository when it is missing and compute.repository allows it; the clone on the host is again a
printed step. A remote run always executes a read-only snapshot of one full commit,
<workspace>/snapshots/<commit>/, so the branch or worktree it came from does not matter and a branch that moves
on cannot change a queued job. An attempt registered with --resource keeps the resource and its planned
locations.
"""

from __future__ import annotations

import fcntl
import os
import re
import shlex
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .project import (Project, Resource, compute_default, compute_repository, compute_resources,
                      coordinator_is_login, repo_top)
from .store import Store
from .util import RLError, redact
from .gitops import git as _git

FULL_COMMIT = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
LOGIN_POLICY = ("Coordinator is on a login node: local shell is for control work only (records, edits, staging "
                "small source snapshots). Submit tests, smoke checks, builds, analysis and experiments through "
                "the configured job MCP or skill; verify the allocation before workloads. Never fall back to "
                "local execution when the executor is unavailable. Site tools own allocation checks, queues, "
                "budgets and notifications; rl does not submit or poll jobs.")


def resource(project: Project, name: str | None) -> Resource:
    """A configured resource by name (the default when name is None)."""
    found, _ = compute_resources(project.config)
    name = name or compute_default(project.config)
    if name not in found:
        raise RLError("NOT_FOUND", f"no usable compute resource {name!r} in smooth-research.yaml (compute.resources"
                                   f"); configured: {', '.join(found) or 'none'}. rl compute lists them")
    return found[name]


def _sh(text: str) -> str:
    return shlex.quote(text)


def _git_facts(project: Project, res: Resource, commit: str | None) -> dict:
    """What the caller's checkout says about the commit and the git remote. Reads only local refs: 'pushed' is as
    of the last push or fetch."""
    checkout = project.checkout
    facts: dict = {"checkout": str(checkout)}
    if repo_top(checkout) is None:
        facts["problem"] = f"{checkout} is not in a git repository: commit the project to run it elsewhere"
        return facts
    if res.remote and res.code == "git":
        facts["url"] = res.git_url or _git(checkout, "remote", "get-url", res.git_remote, check=False) or None
        if not _git(checkout, "remote", "get-url", res.git_remote, check=False):
            facts["problem"] = (f"no git remote {res.git_remote!r} in {checkout}: rl compute sync creates one "
                                "(compute.repository), or add one (git remote add "
                                f"{res.git_remote} <GitHub URL>) or set compute.resources.{res.name}.git_remote")
    if not commit:
        return facts
    full = _git(checkout, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}", check=False)
    if not full:
        facts["problem"] = f"commit {commit} is not in {checkout}: commit the code first"
        return facts
    facts["commit"] = full
    current = _git(checkout, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    holding = _git(checkout, "branch", "--contains", full, "--format=%(refname:short)", check=False).split()
    facts["branch"] = current if current in holding else (holding[0] if holding else None)
    if res.remote and res.code == "git":
        pushed = _git(checkout, "branch", "-r", "--contains", full, "--format=%(refname:short)", check=False).split()
        facts["pushed"] = [b for b in pushed if b.startswith(f"{res.git_remote}/") and not b.endswith("/HEAD")]
    if full == _git(checkout, "rev-parse", "HEAD", check=False):
        facts["dirty"] = bool(_git(checkout, "status", "--porcelain", "--untracked-files=no", check=False))
    return facts


def show(store: Store, commit: str | None = None) -> dict:
    """rl compute: the configured resources and the local checks."""
    project = store.project
    found, warnings = compute_resources(project.config)
    default = compute_default(project.config)
    lines = [f"compute resources (default: {default or 'none'}; rl connects to none of them, it prints the steps: "
             "rl compute steps <name> --attempt ATT):"]
    if coordinator_is_login(project.config):
        lines.append(LOGIN_POLICY)
    items = []
    for res in found.values():
        checks = []
        if res.remote and res.connect == "ssh":
            checks.append("ssh on PATH" if shutil.which("ssh") else "ssh not found on PATH")
        if res.remote and res.connect == "pi-env-mcp":
            checks.append(f"pi-env-mcp server {res.server or '(any)'}: an MCP tool, checked by the agent (hosts)")
        if res.jobs_on_pi_env:
            checks.append(f"{res.jobs}: {res.executor()}; its entry is in pi-env-mcp's configuration (pi-env-mcp "
                          "mcp list), checked by the agent")
        elif res.jobs.startswith(("mcp:", "skill:")):
            checks.append(f"{res.jobs}: checked by the agent")
        facts = _git_facts(project, res, commit) if res.remote else {}
        if facts.get("url"):
            checks.append(f"git remote {res.git_remote}: {redact(facts['url'])}")
        if facts.get("problem"):
            checks.append(facts["problem"])
        if commit and "pushed" in facts:
            checks.append(f"{facts['commit'][:12]} on {', '.join(facts['pushed'])}" if facts["pushed"] else
                          f"{facts['commit'][:12]} not pushed to {res.git_remote} (as of the last push or fetch)")
        lines.append(f"  {res.describe()}" + ("".join(f"\n    {c}" for c in checks)))
        items.append({**res.record(), "describe": res.describe(), "checks": checks})
    return {"default": default, "resources": items, "warnings": warnings, "summary": "\n".join(lines)}


def pack_text(project: Project) -> str:
    """The compute section of a researcher's or scientist's pack."""
    found, warnings = compute_resources(project.config)
    default = compute_default(project.config)
    lines = [f"default: {default or 'none'} · register with --resource <name>; rl compute steps --attempt ATT "
             "prints how to stage the commit there, run it and fetch the results (rl runs nothing); rl compute "
             "sync pushes your branch for the resources that fetch code by git"]
    if coordinator_is_login(project.config):
        lines.insert(0, LOGIN_POLICY)
    lines += [f"configuration problem: {w}" for w in warnings]
    lines += [f"- {res.describe()}" for res in found.values()]
    if any(res.remote for res in found.values()):
        lines.append("Python packages: one committed pyproject.toml and uv.lock for every resource (a CPU or CUDA "
                     "build as mutually exclusive extras, the same version in each); change and lock them only "
                     "here; on a host build the environment from the snapshot, outside it, keyed by the lock, and "
                     "record its name in the run's result manifest (workflow.md, Python environments)")
    return "\n".join(lines)


def _attempt_facts(store: Store, attempt: str) -> tuple[str | None, str | None, str]:
    """(resource name recorded on the attempt, the full commit of its RunSpec, the RunSpec digest)."""
    with store.read() as tx:
        att = tx.require(attempt, "Attempt")
        run = tx.require(att["run_id"])
    commit = run.get("code_commit") or run["spec"].get("commit")  # the one representation runs.register writes
    return (att.get("resource") or {}).get("name"), commit, run["spec_digest"]


def locations(project: Project, res: Resource, commit: str | None, attempt: str | None) -> dict:
    """Where the code and the outputs of an attempt are on the resource (planned, not checked)."""
    att = attempt or "<ATT>"
    if not res.remote:
        return {"checkout": str(project.checkout), "run_dir": f"research/artifacts/{att}"}
    top = repo_top(project.root) or project.root
    sub = project.root.relative_to(top).as_posix()
    snapshot = f"{res.workspace}/snapshots/{commit or '<commit>'}"
    return {"snapshot": snapshot, "project": snapshot if sub == "." else f"{snapshot}/{sub}",
            "run_dir": f"{res.workspace}/runs/{att}"}


def steps(store: Store, name: str | None = None, commit: str | None = None, attempt: str | None = None) -> dict:
    """rl compute steps: how to get one commit's code to a resource, start it there and bring the results back."""
    project = store.project
    recorded, problems, digest = None, [], "<spec_digest>"
    if attempt:
        recorded, spec_commit, digest = _attempt_facts(store, attempt)
        if name and recorded and name != recorded:
            raise RLError("CONFLICT", f"{attempt} was registered for resource {recorded}, not {name}")
        if commit and spec_commit and commit != spec_commit:
            raise RLError("CONFLICT", f"{attempt} runs commit {spec_commit}, not {commit}")
        commit = commit or spec_commit
        if not commit:
            problems.append(f"the RunSpec of {attempt} names no commit (only a content digest or unknown): a "
                            "remote run stages one commit, so register the run again at a commit (--commit <full id>)")
    res = resource(project, name or recorded)
    if commit is None and not attempt:
        commit = _git(project.checkout, "rev-parse", "--verify", "--quiet", "HEAD", check=False) or None
    facts = _git_facts(project, res, commit)
    if commit and facts.get("commit"):
        commit = facts["commit"]
    if facts.get("problem"):
        problems.append(facts["problem"])
    if commit and not FULL_COMMIT.match(commit):
        problems.append(f"{commit} is not a full commit id")
    out: list[str] = [f"# {res.describe()}"]
    if coordinator_is_login(project.config) or res.connect == "local":
        out.append(LOGIN_POLICY)
    if attempt and not recorded:
        out.append(f"note: {attempt} was registered without --resource; this assumes {res.name}")
    out += [f"problem: {p}" for p in problems if res.remote or "no commit" not in p]
    if res.remote and commit and FULL_COMMIT.match(commit):  # llm-opt bugfix design 1.4: noted, not solved here
        try:
            from .gitops import gitlinks
            subs = gitlinks(project, commit)
        except RLError:
            subs = []
        if subs:
            out.append(f"note: the staged source (git archive) holds no submodule content ({', '.join(subs[:4])}): "
                       "prepare it on the compute side")
    where = locations(project, res, commit, attempt)
    att = attempt or "<ATT>"
    env = f"SR_ATTEMPT_ID={att} SR_SPEC_DIGEST={digest}"
    if not res.remote:
        out += _local_steps(project, res, commit, facts, env, att, where)
    else:
        out += _sync_steps(project, res, commit, facts, where)
        out += _run_steps(res, env, att, where)
        out += _fetch_steps(project, res, att, where)
    return {"resource": res.record(), "commit": commit, "locations": where, "problems": problems,
            "summary": "\n".join(out)}


def _local_steps(project: Project, res: Resource, commit: str | None, facts: dict, env: str, att: str,
                 where: dict) -> list[str]:
    head = "" if commit is None else commit
    lines = [f"1. Code: your checkout {where['checkout']}"
             + (f" at {head[:12]}" if head else "") + "; nothing to copy."]
    if facts.get("dirty"):
        lines.append("   The checkout has uncommitted changes to tracked files: commit them; a run uses "
                     "committed code.")
    if head and facts.get("commit") and facts["commit"] != _git(project.checkout, "rev-parse", "HEAD", check=False):
        lines.append(f"   HEAD is not {head[:12]}: check it out (or use a worktree of it) before running.")
    if res.jobs != "shell":
        lines += _run_steps(res, env, att, {**where, "project": where["checkout"]})
        lines.append(f"4. rl run import-result --attempt {att} --manifest @{where['run_dir']}/manifest.json "
                     "--request-id <unique>")
        return lines
    start = "with Bash run_in_background (or nohup ... &)"
    lines += [f"2. Run {start}, with {env}; write outputs and manifest.json (carrying the spec digest) to "
              f"{where['run_dir']}/.",
              f"3. Record: rl run record --attempt {att} --source local-shell --state running --exec-kind "
              "local_process --exec-namespace host:$(hostname) --exec-id <pid>; at the end --state ended "
              "--outcome success|failed.",
              f"4. rl run import-result --attempt {att} --manifest @{where['run_dir']}/manifest.json "
              "--request-id <unique>"]
    return lines


def _remote(res: Resource, script: str) -> str:
    """How to run a shell script on the resource's host."""
    if res.connect == "local":
        return f"   sh -s <<'SR_EOF'\n{_indent(script)}\nSR_EOF"  # the delimiter at column one, or the shell misses it
    if res.connect == "pi-env-mcp":
        return (f"   pi-env-mcp bash (server {res.server or 'pi-env-mcp'}, host {res.host}), command:\n"
                + _indent(script))
    return f"   ssh -T -o BatchMode=yes {_sh(res.host)} sh -s <<'SR_EOF'\n{_indent(script)}\nSR_EOF"


def _indent(text: str) -> str:
    return "\n".join(f"   {line}" if line else "" for line in text.splitlines())


def _sync_steps(project: Project, res: Resource, commit: str | None, facts: dict, where: dict) -> list[str]:
    sha = commit or "<commit>"
    ws, snap = res.workspace, where["snapshot"]
    sub = where["project"][len(snap):].lstrip("/")  # the project's directory in the repository ('' at its top)
    proj = "$snap" + (f"/{sub}" if sub else "")
    head = (f"ws={_sh(ws)}; sha={sha}; snap=\"$ws/snapshots/$sha\"\n"
            f"if [ -d \"{proj}\" ]; then echo \"already staged: {proj}\"; exit 0; fi\n"
            "if [ -e \"$snap\" ]; then echo \"$snap is incomplete (no project directory in it): remove it "
            "(chmod -R u+w, rm -rf) and stage again\" >&2; exit 1; fi\n"
            "mkdir -p \"$ws/snapshots\" \"$ws/runs\"; tmp=\"$ws/snapshots/.$sha.partial\"; rm -rf \"$tmp\"; "
            "mkdir \"$tmp\"\n")
    tail = "mv \"$tmp\" \"$snap\" && chmod -R a-w \"$snap\" && echo \"staged: $snap\""
    lines = [f"1. Stage {sha[:12]} once as {snap}/ (read-only; queued and background jobs read the code when they "
             "start, so a snapshot is never edited; the same commit is staged once):"]
    if res.connect == "local":
        script = ("set -eu\n" + head
                  + f"git -C {_sh(_top_of(facts['checkout']))} archive --format=tar {sha} "
                  + "-o \"$tmp/.source.tar\"\n"
                  + 'tar -xf "$tmp/.source.tar" -C "$tmp"\nrm "$tmp/.source.tar"\n' + tail)
        lines += ["   Shared filesystem: stage from the caller's commit, with no SSH, upload or git push. "
                  "Keep this to small source-only archives; stage large trees in a compute allocation.",
                  _remote(res, script)]
        return lines
    if res.code == "git":
        branch = facts.get("branch")
        pushed = facts.get("pushed") or []
        if pushed:
            lines.append(f"   a. Already on {', '.join(pushed)} (as of the last push or fetch).")
        elif branch and branch.startswith("sr-accept/"):  # a merge candidate: rl replaces it on each round
            lines.append(f"   a. Push it: rl compute sync (it pushes the merge candidate {branch})")
        elif branch:
            lines.append(f"   a. Push it (in {facts['checkout']}): git push {res.git_remote} {branch}")
        else:
            lines.append(f"   a. Push a branch that contains it: git push {res.git_remote} <branch> (no local branch "
                         "contains it)")
        url = facts.get("url") or "<repository URL>"
        script = ("set -eu\n" + head + _clone(url)
                  + "git -C \"$ws/repo.git\" cat-file -e \"$sha^{commit}\"\n"
                  "git -C \"$ws/repo.git\" archive \"$sha\" | tar -x -C \"$tmp\"\n" + tail)
        lines.append("   b. Fetch it on the host and extract that commit (the host needs read access to the "
                     "repository: a deploy key or token there):")
        lines.append(_remote(res, script))
        return lines
    tar = project.research_root / "artifacts" / "snapshots" / f"{sha}.tar"
    archive = f"git -C {_sh(_top_of(facts['checkout']))} archive --format=tar {sha}"
    if res.connect == "ssh":
        script = ("set -eu\n" + head.replace("exit 0", "cat >/dev/null; exit 0") + "tar -x -C \"$tmp\"\n" + tail)
        script = "; ".join(script.splitlines())  # one line to copy
        # ssh joins its arguments into one command line for the remote shell: quote the script for that shell too
        lines.append(f"   {archive} | ssh -T -o BatchMode=yes {_sh(res.host)} {_sh('sh -c ' + _sh(script))}")
        return lines
    script = ("set -eu\n" + head.replace("exit 0", "rm -f \"$ws/snapshots/$sha.tar\"; exit 0")
              + "tar -xf \"$ws/snapshots/$sha.tar\" -C \"$tmp\"\n" + tail + " && rm -f \"$ws/snapshots/$sha.tar\"")
    lines += [f"   a. Locally: mkdir -p {_sh(str(tar.parent))} && {archive} -o {_sh(str(tar))}",
              f"   b. pi-env-mcp upload (server {res.server or 'pi-env-mcp'}, host {res.host}): {tar} -> "
              f"{ws}/snapshots/{sha}.tar",
              "   c. Extract it:", _remote(res, script)]
    return lines


def _top_of(checkout: str) -> str:
    """The repository top of a checkout: git archive run in a subdirectory archives only that subdirectory, at the
    archive's root, so a nested project would lose its path and the files it shares with the repository."""
    return str(repo_top(Path(checkout)) or checkout)


def _clone(url: str) -> str:
    """Shell lines (with $ws set) that keep $ws/repo.git a bare clone of url with every branch fetched."""
    return (f"[ -d \"$ws/repo.git\" ] || git clone --bare --quiet {_sh(redact(url))} \"$ws/repo.git\"\n"
            "git -C \"$ws/repo.git\" fetch --quiet --prune origin '+refs/heads/*:refs/heads/*'\n")


def _run_steps(res: Resource, env: str, att: str, where: dict) -> list[str]:
    run_dir, workdir = where["run_dir"], where["project"]
    if res.jobs == "shell":
        how = ("pi-env-mcp bash with run_in_background" if res.connect == "pi-env-mcp"
               else f"ssh {_sh(res.host)} 'nohup ... &'")
        record = (f"rl run record --attempt {att} --source {res.connect} --state running --exec-kind remote_process "
                  f"--exec-namespace host:{res.host} --exec-id <pid>")
        return [f"2. Run from {workdir} ({how}), with {env}, writing only to {run_dir}/ and ending with "
                f"{run_dir}/manifest.json (carrying the spec digest); then {record}."]
    kind, _, tool = res.jobs.partition(":")
    code = f"{workdir} (read-only)" if res.remote else workdir
    lines = [f"2. Submit with {res.executor()}: job script and workdir in {code}, {env}, request key sr:{att}, "
             f"outputs only in {run_dir}/ ending with manifest.json (carrying the spec digest)."]
    if res.jobs_on_pi_env:
        lines.append("   Without those tools, pi-env-mcp's hosts shows the server's state and the end of its stderr, "
                     "and hosts with connect: true starts it again; a server missing from pi-env-mcp's configuration "
                     f"is a setup problem to report, not a reason to register {tool} over ssh.")
    if kind == "mcp":
        if res.workspace:
            lines.append(f"   Use {res.workspace} as the executor's project workspace if it requires one (for example "
                         "a project argument of its tools).")
        lines.append("   Read the executor's tool schema and instructions for submission, allocation checks and "
                     "notifications. Record its compatible export (`rl run record --observation @file`), or "
                     f"record observed job facts: rl run record --attempt {att} --source {tool} "
                     "--state <observed state> --exec-kind hpc_job --exec-namespace <scheduler> "
                     "--exec-id <full job id>. Do not label a queued job running.")
    else:
        lines.append(f"   Record the job: rl run record --attempt {att} --source {tool} --state <observed state> --exec-kind "
                     "hpc_job --exec-namespace <scheduler> --exec-id <full job id>")
    return lines


def _fetch_steps(project: Project, res: Resource, att: str, where: dict) -> list[str]:
    run_dir = where["run_dir"]
    local = project.research_root / "artifacts" / att
    if res.connect == "local":
        return [f"3. After the end, check {run_dir}/manifest.json and the files it lists on the shared "
                "filesystem (exit 0 is not application success); no download is needed.",
                f"4. rl run import-result --attempt {att} --manifest {_sh('@' + run_dir + '/manifest.json')} "
                "--request-id <unique>; artifact paths must be absolute shared paths or relative to the research project root."]
    if res.connect == "pi-env-mcp":
        fetch = (f"pi-env-mcp download (server {res.server or 'pi-env-mcp'}, host {res.host}): {run_dir}/manifest.json "
                 f"and the small files it lists -> {local}/")
    else:
        fetch = (f"mkdir -p {_sh(str(local))} && scp -q -o BatchMode=yes {_sh(res.host)}:{run_dir}/manifest.json "
                 f"{_sh(str(local))}/ (and the small files it lists)")
    return [f"3. After the end (exit 0 is not application success): {fetch}; list checkpoints and other large "
            f"files as {{\"uri\": \"{res.name}:<absolute path>\"}} (recorded as not read).",
            f"4. rl run import-result --attempt {att} --manifest @{local}/manifest.json --request-id <unique>"]


# -- sync: the git side of the resources that fetch code by git -----------------------------------------------

QUIET = {"GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1"}  # fail instead of asking for a password


def _call(cwd: Path, *args: str, timeout: int = 300) -> tuple[bool, str]:
    """Run git or gh without prompts: (succeeded, the last of its output, credentials left out)."""
    try:
        done = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, **QUIET})
    except (OSError, subprocess.SubprocessError) as exc:
        return False, redact(str(exc))
    return done.returncode == 0, redact((done.stderr.strip() + "\n" + done.stdout.strip()).strip())[-400:]


def _create_repository(store: Store, top: Path, remote: str) -> tuple[str | None, str]:
    """gh repo create <directory name> --private, added as the git remote: (its URL, what happened)."""
    gh = shutil.which("gh")
    if not gh:
        return None, (f"no git remote {remote!r} and gh is not on PATH: create a repository yourself and add it "
                      f"(git remote add {remote} <URL>), then rl compute sync")
    ok, said = _call(top, gh, "repo", "create", top.name, "--private", "--source", str(top), "--remote", remote,
                     timeout=120)
    url = _git(top, "remote", "get-url", remote, check=False) or None
    if not ok or not url:
        return None, (f"gh repo create {top.name} --private failed: {said or 'no output'}. Fix that (gh auth login; "
                      f"another name if it exists), or add a repository yourself (git remote add {remote} <URL>), "
                      "then rl compute sync")
    with store.write() as tx:
        tx.event("compute.repository", None, f"created the private GitHub repository {redact(url)} (git remote "
                                             f"{remote})")
    return url, f"created the private GitHub repository {redact(url)} as git remote {remote} (compute.repository)"


def _push_urls(checkout: Path, remote: str) -> list[str]:
    """Where a push to the remote goes: its push URLs (git remote get-url --push --all), which may differ from the
    URL it fetches from."""
    try:  # the whole list: a remote may push to many places
        done = subprocess.run(["git", "remote", "get-url", "--push", "--all", remote], cwd=checkout,
                              capture_output=True, text=True, timeout=30, env={**os.environ, **QUIET})
    except (OSError, subprocess.SubprocessError):
        return []
    return [u.strip() for u in done.stdout.splitlines() if u.strip()] if done.returncode == 0 else []


def _listed(checkout: Path, url: str, prefix: str) -> dict[str, str] | str:
    """The candidate branches at one push destination (ref -> commit), or why they could not be listed."""
    try:
        done = subprocess.run(["git", "ls-remote", url, f"{prefix}*"], cwd=checkout, capture_output=True, text=True,
                              timeout=120, env={**os.environ, **QUIET})
    except (OSError, subprocess.SubprocessError) as exc:
        return redact(str(exc))
    if done.returncode != 0:
        return redact(done.stderr.strip())[-300:] or f"git ls-remote exited {done.returncode}"
    found = {}
    for line in done.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].startswith(prefix):
            found[parts[1]] = parts[0]
    return found


@contextmanager
def _candidates_lock(store: Store) -> Iterator[None]:
    """One candidate reconciliation at a time per project: an older sync must not apply its view of the records
    after a newer one published the next round."""
    path = store.project.state_dir / "candidates.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _push_candidates(store: Store, checkout: Path, remote: str, lines: list[str], problems: list[str]) -> None:
    """Publish the merge candidates the records wait on (one read of committed records: the exact commits, whatever
    local branches a stopped process left), and retire this project's candidate branches that no acceptance waits
    on any more, at each push destination of the remote. One reconciliation runs at a time; every update is leased
    on the commit listed there just before, so a branch that changed meanwhile is left alone and reported."""
    from .gitops import candidate_branch, candidate_prefix
    from .tasks import _wanted, repair_candidates
    with _candidates_lock(store):
        try:
            repair_candidates(store)
        except RLError as exc:
            problems.append(f"the local merge candidate branches could not be brought to the records "
                            f"({exc.message}); fix it, then rl compute sync")
        urls = _push_urls(checkout, remote)
        if not urls:
            problems.append(f"the push URL of {remote} could not be read; merge candidates were not published")
            return
        prefix = f"refs/heads/{candidate_prefix(store.project)}"
        for url in urls:
            there, at = _listed(checkout, url, prefix), redact(url)  # at: where, as printed
            if isinstance(there, str):
                problems.append(f"the merge candidates at {at} could not be listed ({there}); nothing was "
                                "published or retired there: rl compute sync again")
                continue
            with store.read() as tx:  # the records as they stand now, under the lock
                wanted = {f"refs/heads/{candidate_branch(store.project, tid)}": (tid, commit)
                          for tid, commit in _wanted(tx).items()}
            for ref, (tid, commit) in wanted.items():
                if there.get(ref) == commit:
                    continue
                done, said = _call(checkout, "git", "push", f"--force-with-lease={ref}:{there.get(ref, '')}", url,
                                   f"{commit}:{ref}")
                (lines if done else problems).append(
                    f"pushed the merge candidate of {tid} ({commit[:12]}) to {at}" if done
                    else f"could not push the merge candidate of {tid} ({commit[:12]}) to {at}: {said}")
            for ref, sha in there.items():
                if ref in wanted:
                    continue
                done, said = _call(checkout, "git", "push", f"--force-with-lease={ref}:{sha}", url, f":{ref}")
                (lines if done else problems).append(f"removed the finished merge candidate {ref} from {at}" if done
                                                     else f"could not remove {ref} from {at}: {said}")


def sync(store: Store, name: str | None = None) -> dict:
    """rl compute sync: for the remote resources that fetch code by git,
    push the current branch of the caller's checkout to their git remote (creating it first as a private GitHub
    repository when it is missing, compute.repository allows it and the project is its own repository), then
    print the step that clones it into each resource's workspace and checks that the host has the commit. The
    clone runs through the resource's connection (pi-env-mcp or ssh), so the agent runs it; every step is safe
    to repeat. Problems are reported, never raised."""
    project = store.project
    found, _ = compute_resources(project.config)
    if name:
        found = {name: resource(project, name)}
    targets = [r for r in found.values() if r.remote and r.code == "git"]
    if not targets:
        return {"pushed": [], "problems": [], "summary": "" if not name else
                f"compute sync: {name} does not fetch code by git (code: archive or local); nothing to push"}
    checkout = project.checkout
    top = repo_top(checkout)
    lines: list[str] = [f"compute sync ({', '.join(r.name for r in targets)}: code by git)"]
    problems: list[str] = []
    pushed: list[dict] = []
    head = _git(checkout, "rev-parse", "--verify", "--quiet", "HEAD", check=False) if top else ""
    branch = _git(checkout, "symbolic-ref", "--quiet", "--short", "HEAD", check=False) if top else ""
    if top is None:
        problems.append(f"{checkout} is in no git repository: git init, commit the project, then rl compute sync")
    elif not head:
        problems.append(f"no commit yet in {top}: commit the project (git add . && git commit), then rl compute sync")
    elif not branch:
        problems.append("HEAD is detached: push the branch you run from yourself (git push <remote> <branch>)")
    urls: dict[str, str | None] = {}
    for remote in sorted({r.git_remote for r in targets}):
        if top is None:
            break
        url = _git(checkout, "remote", "get-url", remote, check=False) or None
        if not url and head:
            policy = compute_repository(project.config)
            if any(r.git_url for r in targets if r.git_remote == remote):
                problems.append(f"no git remote {remote!r} here, while git_url names where the host fetches: add "
                                f"the repository you push to (git remote add {remote} <URL>)")
            elif policy != "github-private":
                problems.append(f"no git remote {remote!r} and compute.repository is {policy}: ask the user where "
                                f"the code goes, add it (git remote add {remote} <URL>), then rl compute sync")
            elif (own := repo_top(project.root)) is None or own.resolve() != project.root.resolve():
                problems.append(f"no git remote {remote!r}: the project is a part of the repository {own}, so rl "
                                f"creates none for it; add one (git remote add {remote} <URL>)")
            else:
                url, said = _create_repository(store, own, remote)
                (lines if url else problems).append(said)
        urls[remote] = url
        if url and head and branch and branch.startswith("sr-accept/"):
            problems.append(f"{branch} is a merge candidate branch: rl pushes those from the records, not as the "
                            "current branch")
        elif url and head and branch:
            upstream = _git(checkout, "rev-parse", "--abbrev-ref", f"{branch}@{{upstream}}", check=False)
            ok, said = _call(checkout, "git", "push", *([] if upstream else ["-u"]), remote, branch)
            if ok:
                pushed.append({"remote": remote, "branch": branch, "commit": head, "url": redact(url)})
                if "up-to-date" in said:  # nothing new went out: no event
                    lines.append(f"{branch} ({head[:12]}) is already on {remote} ({redact(url)})")
                else:
                    lines.append(f"pushed {branch} ({head[:12]}) to {remote} ({redact(url)})")
                    with store.write() as tx:
                        tx.event("compute.push", None, f"{branch} {head[:12]} -> {remote} {redact(url)}")
            else:
                problems.append(f"git push {remote} {branch} failed: {said}. Fix it (never force a shared branch), "
                                "then rl compute sync")
        if url:
            _push_candidates(store, checkout, remote, lines, problems)
    if head and branch and _git(checkout, "status", "--porcelain", "--untracked-files=no", check=False):
        lines.append("uncommitted changes to tracked files are not pushed: a run uses only committed code")
    for res in targets:
        url = res.git_url or urls.get(res.git_remote)
        if not url:
            continue
        check = (f"git -C \"$ws/repo.git\" cat-file -e {head}^{{commit}} && echo \"ready: $ws/repo.git has "
                 f"{head[:12]}\"\n" if head and pushed else "echo \"ready: $ws/repo.git\"\n")
        script = f"set -eu\nws={_sh(res.workspace)}; mkdir -p \"$ws/snapshots\" \"$ws/runs\"\n" + _clone(url) + check
        lines.append(f"{res.name}: run now, to clone the repository into {res.workspace}/repo.git (or fetch it) and "
                     f"check that {res.host} can read it (it needs read access there: gh auth login or a deploy key; "
                     "safe to repeat):")
        lines.append(_remote(res, script.rstrip("\n")))
    lines += [f"problem: {p}" for p in problems]
    return {"pushed": pushed, "problems": problems, "summary": "\n".join(lines)}
