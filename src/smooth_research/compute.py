"""Compute resources (compute in smooth-research.yaml): where experiments run, how the agent reaches each one and
how the code of a commit gets there.

rl connects to, copies to and starts nothing on any of them. It reads the configuration, checks what it can see
locally (the ssh command, the git remote, whether a commit is on a branch and pushed as of the last push or
fetch) and prints the steps for the agent's own tools: Bash, ssh, pi-env-mcp, and the MCP server or skill that
submits jobs. That MCP server is reached through the resource's connection: under pi-env-mcp, pi-env-mcp runs it
on the host and offers its tools as its own (Resource.executor). The one exception is the git side of sync: for the resources that fetch code by git, rl compute
sync pushes the current branch, after creating the git remote as a
private GitHub repository when it is missing and compute.repository allows it; the clone on the host is again a
printed step. A remote run executes one full commit staged read-only (design 2026-11-30 bugfix 010-012, 4): a
detached worktree <workspace>/src/<commit> made from the host's repo.git (code: git) or, on a shared filesystem
(connect: local), from the project's own repository; a test job on a shared filesystem of the task worktree's
HEAD runs in the task worktree, checked at its start and end; an explicit code: archive over ssh or pi-env-mcp
keeps the older read-only snapshot <workspace>/snapshots/<commit>. A staged worktree is shared by the attempts of
one commit, each noting its use in <src>.users/<attempt>, and removed by a printed script once none uses it. An
attempt registered with --resource keeps the resource, its layout and its locations; its steps follow them.
"""

from __future__ import annotations

import fcntl
import os
import re
import shlex
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .project import (Project, Resource, compute_default, compute_repository, compute_resources,
                      coordinator_is_login, repo_top)
from .store import Store
from .roles import ENV_SESSION
from .util import RLError, redact, repository_identity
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
        fetched = _git(checkout, "remote", "get-url", res.git_remote, check=False)
        facts["fetch_url"] = repository_identity(fetched) or None  # what its tracking refs describe
        facts["push_urls"] = git_push_urls(project, res)
        facts["url"] = repository_identity(res.git_url or fetched) or None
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
            checks.append(f"git remote {res.git_remote}: {repository_identity(facts['url'])}")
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


def _attempt_facts(store: Store, attempt: str) -> tuple[dict, str | None, str, bool, str | None]:
    """(the resource recorded on the attempt, the full commit of its RunSpec, the RunSpec digest, whether it is a test
    job: design-test or review-test, the namespace the attempt was registered under: its project's id, E9)."""
    with store.read() as tx:
        att = tx.require(attempt, "Attempt")
        run = tx.require(att["run_id"])
    commit = run.get("code_commit") or run["spec"].get("commit")  # the one representation runs.register writes
    return (att.get("resource") or {}, commit, run["spec_digest"], run.get("purpose") in TEST_PURPOSES,
            att.get("namespace"))


PLACED = ("layout", "source", "project", "run_dir", "snapshot", "repo", "checkout", "claim", "key")  # what an attempt keeps of where


def attempt_names(att: str, namespace: str | None) -> tuple[str, str]:
    """(the name an attempt's claim on a staged source goes by (<source>.users/<name>), the key its job request is
    submitted under) on a resource that other projects may share (design 2026-12-01, E9). An attempt registered by a
    project of this version carries that project's id as its namespace, and every name it has on a resource carries
    it: two projects whose attempts are numbered alike do not meet. An attempt without a namespace was registered by
    an older rule and keeps the names it was given: the claim is its id, the key sr:<attempt>, the run directory
    <workspace>/runs/<attempt>; a run directory that was recorded is read as recorded."""
    if namespace:
        return f"{namespace}-{att}", f"sr:{namespace}:{att}"
    return att, f"sr:{att}"


def locations(project: Project, res: Resource, commit: str | None, attempt: str | None,
              task_worktree: str | None = None, namespace: str | None = None) -> dict:
    """Where the code and the outputs of an attempt are on the resource (planned, not checked), and how the code gets
    there (layout, design 2026-11-30 bugfix 010-012, 4.2): checkout (this machine: the caller's checkout), worktree
    (a detached worktree <ws>/src/<commit> made from repo, which is <ws>/repo.git on a host or the project's own
    repository on a shared filesystem), task-worktree (a test job on a shared filesystem of the task worktree's
    HEAD: task_worktree), snapshot (git archive to <ws>/snapshots/<commit>: an explicit code: archive over ssh or
    pi-env-mcp)."""
    att = attempt or "<ATT>"
    if not res.remote:
        out = {"layout": "checkout", "source": str(project.checkout), "checkout": str(project.checkout),
               "run_dir": f"research/artifacts/{att}"}
        if attempt:  # an executor on this machine (jobs: mcp:<server>) may serve other projects too: the request key
            out["key"] = attempt_names(attempt, namespace)[1]  # carries this one's id as on any resource (E9)
        return out
    top = repo_top(project.root) or project.root
    sub = project.root.relative_to(top).as_posix()
    sha = commit or "<commit>"
    if task_worktree:
        layout, source = "task-worktree", task_worktree
    elif res.connect == "local" or res.code == "git":
        layout, source = "worktree", f"{res.workspace}/src/{sha}"
    else:
        layout, source = "snapshot", f"{res.workspace}/snapshots/{sha}"
    out = {"layout": layout, "source": source, "project": source if sub == "." else f"{source}/{sub}",
           "run_dir": f"{res.workspace}/runs/{namespace + '/' if namespace else ''}{att}"}
    if attempt:  # without one (steps --commit) the use of a stage is a manual one, named by the script that stages it
        out["claim"], out["key"] = attempt_names(attempt, namespace)
    if layout == "snapshot":
        out["snapshot"] = source
    if layout == "worktree":
        out["repo"] = str(top) if res.connect == "local" else f"{res.workspace}/repo.git"
    return out


WHERE = ("kind", "host", "connect", "server", "workspace", "code")  # what places an attempt's code and outputs
GIT_WHERE = ("git_remote", "git_url", "git_push")  # and, for code: git, where its commit is pushed and fetched from


def _server(rec: dict) -> str | None:
    """The MCP server of a placement, the default one by its name (pi-env-mcp and pi-env-mcp:pi-env-mcp are one)."""
    return rec.get("server") or ("pi-env-mcp" if rec.get("connect") == "pi-env-mcp" else None)


def placed_resource(project: Project, rec: dict) -> tuple[Resource | None, str | None]:
    """The resource an attempt was placed on: the configured one while it still names the same place (host,
    connection, workspace, code), else the recorded values, with why. (None, None) for a record without them."""
    if not rec.get("name"):
        return None, None
    kept = _recorded_resource(rec)
    unknown = ("; the record does not say which git remote and URL it used: the push and clone below are today's "
               "configuration, check them before you run them") if (
        rec.get("code") == "git" and rec.get("kind") == "remote"
        and ("git_remote" not in rec or "git_url" not in rec)) else ""
    try:
        now = resource(project, rec["name"])
    except RLError:
        return kept, f"{rec['name']} is no longer in compute.resources" + unknown
    cur = now.record()
    if rec.get("git_url") and "git_url" not in cur:  # the remote's URL in the checkout, as it is now
        cur["git_url"] = effective_git_url(project, now)
    if rec.get("git_push"):  # and where a push to it goes now
        cur["git_push"] = git_push_urls(project, now)
    keys = [*WHERE, *(GIT_WHERE if rec.get("code") == "git" else ())]
    same = _server(cur) == _server(rec) and all(cur.get(k) == rec.get(k) for k in keys
                                                if k != "server" and rec.get(k) is not None)
    if kept is None or same:
        return now, (unknown[2:] if unknown else None)
    return kept, f"{rec['name']} names another place in compute.resources now; this uses the recorded one" + unknown


def effective_git_url(project: Project, res: Resource) -> str | None:
    """Where a code: git resource's host clones from, without credentials: its git_url, else the URL of its git
    remote in the project's checkout (as it is now). None when neither says."""
    if not (res.remote and res.code == "git"):
        return None
    try:
        url = res.git_url or _git(project.checkout, "remote", "get-url", res.git_remote, check=False)
    except RLError:
        return None
    return repository_identity(url) or None


def push_targets(project: Project, res: Resource, rec: dict | None) -> tuple[list[str], str | None]:
    """Where an attempt's commit is pushed: the one decision every push step follows (design 010-012, 4.2). The
    remote's name while it still pushes where the attempt recorded; the recorded push URLs when the name pushes
    elsewhere now; the name with a request to check it when the record does not say (an older attempt, or a remote
    that did not exist when it was registered)."""
    remote = res.git_remote
    if not rec or rec.get("code") != "git":
        return [remote], None
    if not rec.get("git_push"):
        clone = rec.get("git_url") or effective_git_url(project, res) or "the repository the host clones"
        return [remote], (f"the record does not say where a push of {rec.get('name')}'s attempt went: check that "
                          f"git remote get-url --push {remote} names {clone} before you push")
    if git_push_urls(project, res) == rec["git_push"]:
        return [remote], None
    return list(rec["git_push"]), (f"git remote {remote} pushes elsewhere now; this commit goes where the attempt "
                                   f"was registered to push: {', '.join(rec['git_push'])}")


def git_push_urls(project: Project, res: Resource) -> list[str]:
    """Where a push to a code: git resource's remote goes now (its push URLs in the checkout), without
    credentials, sorted; empty when git cannot say."""
    if not (res.remote and res.code == "git"):
        return []
    return sorted({u for u in (repository_identity(x) for x in _push_urls(project.checkout, res.git_remote)) if u})


def _recorded_resource(rec: dict) -> Resource | None:
    """The resource as an attempt recorded it, when the configuration no longer has it."""
    import dataclasses
    names = {f.name for f in dataclasses.fields(Resource)}
    try:
        return Resource(**{k: v for k, v in rec.items() if k in names})
    except TypeError:
        return None


def steps(store: Store, name: str | None = None, commit: str | None = None, attempt: str | None = None) -> dict:
    """rl compute steps: how to get one commit's code to a resource, start it there and bring the results back."""
    project = store.project
    recorded, problems, digest, placed, tests, namespace = None, [], "<spec_digest>", {}, False, None
    notes: list[str] = []
    if attempt:
        kept, spec_commit, digest, tests, namespace = _attempt_facts(store, attempt)
        recorded = kept.get("name")
        placed = {k: kept[k] for k in PLACED if kept.get(k)} if kept.get("layout") else {}
        if name and recorded and name != recorded:
            raise RLError("CONFLICT", f"{attempt} was registered for resource {recorded}, not {name}")
        if commit and spec_commit and commit != spec_commit:
            raise RLError("CONFLICT", f"{attempt} runs commit {spec_commit}, not {commit}")
        commit = commit or spec_commit
        if not commit:
            problems.append(f"the RunSpec of {attempt} names no commit (only a content digest or unknown): a "
                            "remote run stages one commit, so register the run again at a commit (--commit <full id>)")
    res, said = placed_resource(project, kept) if placed else (None, None)
    if said:
        notes.append(f"note: {said}; these steps use what {attempt} recorded")
    res = res or resource(project, name or recorded)
    if commit is None and not attempt:
        commit = _git(project.checkout, "rev-parse", "--verify", "--quiet", "HEAD", check=False) or None
    facts = _git_facts(project, res, commit)
    if placed and res.remote and res.code == "git":
        targets, why = push_targets(project, res, kept)
        if targets != [res.git_remote]:
            facts["push_to"] = targets
        if why:
            notes.append(f"note: {why}")
    if commit and facts.get("commit"):
        commit = facts["commit"]
    if facts.get("problem"):
        problems.append(facts["problem"])
    if commit and not FULL_COMMIT.match(commit):
        problems.append(f"{commit} is not a full commit id")
    out: list[str] = [f"# {res.describe()}"]
    if coordinator_is_login(project.config) or res.connect == "local":
        out.append(LOGIN_POLICY)
    out += notes
    if attempt and not recorded:
        out.append(f"note: {attempt} was registered without --resource; this assumes {res.name}")
    out += [f"problem: {p}" for p in problems if res.remote or "no commit" not in p]
    where = placed or locations(project, res, commit, attempt, namespace=namespace)  # (read-only: nothing is recorded)
    if where.get("layout") == "snapshot" and commit and FULL_COMMIT.match(commit):  # llm-opt bugfix design 1.4
        try:
            from .gitops import gitlinks
            subs = gitlinks(project, commit)
        except RLError:
            subs = []
        if subs:
            out.append(f"note: the staged source (git archive) holds no submodule content ({', '.join(subs[:4])}): "
                       "prepare it on the compute side, or use code: git (a worktree with its submodules)")
    if where.get("layout") == "snapshot" and res.connect != "local" and res.code == "archive":
        out.append("note: code: archive uploads a snapshot that is never removed and holds no submodules; code: git "
                   "stages a worktree that is removed once no attempt uses it")
    att = attempt or "<ATT>"
    env = f"SR_ATTEMPT_ID={att} SR_SPEC_DIGEST={digest} PYTHONDONTWRITEBYTECODE=1"
    if where.get("layout") == "checkout" or not res.remote:
        out += _local_steps(project, res, commit, facts, env, att, {"checkout": str(project.checkout), **where}, tests)
    else:
        out += _sync_steps(project, res, commit, facts, where, attempt)
        out += _run_steps(res, env, att, where, commit or "<commit>",
                          str(project.root) if res.connect == "local" else None, tests)
        out += _fetch_steps(project, res, att, where)
    return {"resource": res.record(), "commit": commit, "locations": where, "problems": problems,
            "summary": "\n".join(out)}


def _local_steps(project: Project, res: Resource, commit: str | None, facts: dict, env: str, att: str,
                 where: dict, tests: bool = False) -> list[str]:
    head = "" if commit is None else commit
    run_dir = Path(where["run_dir"])  # absolute: the job may be submitted, and its program move, anywhere
    where = {**where, "project": where["checkout"],
             "run_dir": str(run_dir if run_dir.is_absolute() else project.root / run_dir)}
    manifest = _sh("@" + where["run_dir"] + "/manifest.json")
    end_file = _sh("@" + where["run_dir"] + "/end.observation.json")
    lines = [f"1. Code: your checkout {where['checkout']}"
             + (f" at {head[:12]}" if head else "") + "; nothing to copy."]
    if facts.get("dirty"):
        lines.append("   The checkout has uncommitted changes to tracked files: commit them; a run uses "
                     "committed code.")
    if head and facts.get("commit") and facts["commit"] != _git(Path(where["checkout"]), "rev-parse", "HEAD",
                                                                check=False):
        lines.append(f"   HEAD is not {head[:12]}: check it out (or use a worktree of it) before running.")
    if res.jobs != "shell":
        lines += _run_steps(res, env, att, where, head or "<commit>", str(project.root), tests)
        lines.append(f"4. rl run import-result --attempt {att} --manifest {manifest} "
                     "--request-id <unique>")
        return lines
    start = "with Bash run_in_background (or nohup ... &)"
    lines += [f"2. Run {start}, with {env}; write outputs and manifest.json (carrying the spec digest) to "
              f"{where['run_dir']}/; wrap the program so that it starts in {where['project']} and its end is written "
              "and sent even if no one watches:",
              _indent(job_wrapper(res, att, where, head or "<commit>", str(project.root), "local-shell", tests)),
              f"3. Record its start: rl run record --attempt {att} --source local-shell --state running --exec-kind "
              "local_process --exec-namespace host:$(hostname) --exec-id <pid>; the wrapper records the end (or "
              f"rl run record --observation {end_file} when it could not).",
              f"4. rl run import-result --attempt {att} --manifest {manifest} "
              "--request-id <unique>"]
    return lines


def _remote(res: Resource, script: str, literal: bool = False) -> str:
    """How to run a shell script on the resource's host. literal: the script is printed as it is, with no indent added to its
    lines (a command of the manifest may hold a heredoc, whose terminator must stay at column one)."""
    body = script if literal else _indent(script)
    end = "SR_EOF"
    while end in body.splitlines():
        end += "_"  # (a line of the command that is the delimiter would close the wrapper's heredoc early)
    if res.connect == "local":
        return f"   sh -s <<'{end}'\n{body}\n{end}"  # the delimiter at column one, or the shell misses it
    if res.connect == "pi-env-mcp":
        return f"   pi-env-mcp bash (server {res.server or 'pi-env-mcp'}, host {res.host}), command:\n" + body
    return f"   ssh -T -o BatchMode=yes {_sh(res.host)} sh -s <<'{end}'\n{body}\n{end}"


def _indent(text: str) -> str:
    return "\n".join(f"   {line}" if line else "" for line in text.splitlines())


# -- staging (design 2026-11-30 bugfix 010-012, 4.3-4.5): printed scripts that run on the host ---------------------

# Whether $src is the stage of $sha: a detached worktree at that commit, clean, its submodules initialized at the
# commits it records, nothing in it writable. Whose repository registered it is no part of the check (design 12-01, E6,
# review point 4): two projects on one workspace that start from the same commit use the one stage, each noting its
# own use. Every step's failure fails the check; no empty output is taken for success.
CHECK = """check() {
  [ -d "$src" ] || return 1
  if git -C "$src" symbolic-ref -q HEAD >/dev/null; then return 1; fi
  h=$(git -C "$src" rev-parse HEAD) || return 1; [ "$h" = "$sha" ] || return 1
  st=$(git -C "$src" status --porcelain --ignore-submodules=none --untracked-files=all) || return 1
  [ -z "$st" ] || return 1
  ss=$(git -C "$src" submodule status --recursive) || return 1
  if printf '%s\\n' "$ss" | grep -q '^[-+U]'; then return 1; fi
  w=$(find "$src" ! -type l -perm /222 -print -quit) || return 1; [ -z "$w" ]
}"""


def _vars(where: dict, sha: str, att: str | None, claim: str | None = None) -> str:
    """The shell variables of a staging, cleanup or job script. att: what the script is run for (the attempt, whose end
    the wrapper records; or the name of the use when it stages); claim: the name the attempt's use of the stage goes by
    in <stage>.users/ (design 12-01, E9: it carries the project's id), when that is another name than att."""
    src = where["source"]
    ws = src.rsplit("/src/", 1)[0]
    use = _sh(att) if att else "\"manual-$(date -u +%Y%m%dT%H%M%S)-$$\""
    return (f"ws={_sh(ws)}; sha={sha}; att={use}; " + (f"claim={_sh(claim)}; " if claim else "")
            + f"repo={_sh(where['repo'])}\n"
            'src="$ws/src/$sha"; ready="$src.ready"; mark="$src.staging"; users="$src.users"; id="$src.id"\n')


# The uses noted for a stage: 0 when none is (an empty claims directory, or none yet while it is being staged), 1
# when one is, 2 when it cannot be told (a ready stage without its claims directory, a claims path that is not a
# directory, or one that cannot be listed): anything but 0 keeps it.
CLAIMS = """claims() {
  if [ ! -e "$users" ] && [ ! -L "$users" ]; then
    if [ -e "$ready" ]; then echo "$users is missing for a ready stage: $src kept" >&2; return 2; fi
    return 0
  fi
  if [ -e "$users" ] || [ -L "$users" ]; then
    if [ -L "$users" ] || [ ! -d "$users" ]; then echo "$users is not a directory: $src kept" >&2; return 2; fi
    u=$(ls -A "$users") || { echo "cannot list $users: $src kept" >&2; return 2; }
    [ -z "$u" ] || { echo "$src kept: used by $u"; return 1; }
  fi
  return 0
}"""


# The one recovery both scripts share (design 010-012, 4.3/4.5). A stage's directory is made by its staging script,
# which notes the directory's inode in $src.id before anything goes into it: while that directory lives, the proof
# that what is at $src is the one rl made. Removal never deletes it in place: it notes a fresh name in the marker,
# moves the directory there, empties it, forgets git's record of that one worktree, and only after the marker is
# gone removes the empty directory. So an interruption at any point leaves either the directory at $src (its inode
# still held: own() means it) or its moved-aside copy, and whatever appears at $src after the move is someone's and
# is kept for inspection.
OWN = """own() {
  [ -d "$src" ] && [ ! -L "$src" ] && [ -f "$id" ] || return 1
  [ "$(ls -di "$src" | awk '{print $1}')" = "$(cat "$id")" ]
}
forget() {  # git's record of the worktree at $src (by the path it noted, as given or resolved), and no other, in the
  # repository this is run for and in the one that made the stage (noted beside it: another project's may have staged it);
  # a record git was told to keep (a locked worktree), and one of a worktree that is there, stay
  base="$(cd "$(dirname "$src")" && pwd -P)/$(basename "$src")"
  made=$(sed -n 1p "$src.repo" 2>/dev/null || true)
  for r in "$repo" "$made"; do
    [ -n "$r" ] && [ -e "$r" ] || continue
    common=$(git -C "$r" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || {
      echo "cannot read $r now: git's record of $src is kept, and so is $mark; run this again" >&2; return 1; }
    for d in "$common"/worktrees/*; do
      [ -f "$d/gitdir" ] || continue
      g=$(cat "$d/gitdir")
      [ "$g" = "$src/.git" ] || [ "$g" = "$base/.git" ] || continue
      [ ! -e "$g" ] || continue  # a worktree is there now (the stage was emptied first): its record is its own
      [ ! -e "$d/locked" ] || continue
      rm -rf "$d" || return 1
    done
  done
  return 0
}
remove_own() {  # the directory rl made (at $src, own() said so, or already moved aside) and git's record of it;
  # each step is checked (a caller's `|| exit` turns errexit off in here) and the marker stays until all are done
  gone=$(sed -n 1p "$mark" 2>/dev/null || true)
  if [ -z "$gone" ]; then gone="$src.gone.$$.$(date +%s)"; printf '%s\\n' "$gone" > "$mark" || return 1; fi
  case "$gone" in
    "$src".gone.*) ;;
    *) echo "$mark names $gone, not a removal of $src: kept for inspection" >&2; return 1 ;;
  esac
  if [ ! -e "$gone" ] && [ -e "$src" ]; then mv "$src" "$gone" || return 1; fi
  if [ -e "$gone" ]; then
    if [ -L "$gone" ] || [ ! -d "$gone" ] || { [ -f "$id" ] && [ "$(ls -di "$gone" | awk '{print $1}')" != "$(cat "$id")" ]; }; then
      echo "$gone is not the directory rl moved there: kept for inspection" >&2; return 1
    fi
    chmod -R u+w "$gone" || return 1
    find "$gone" -mindepth 1 -maxdepth 1 -exec rm -rf {} + || return 1
  fi
  if ! grep -qx forgotten "$mark"; then  # once: a worktree added at the path afterwards is someone else's
    forget || return 1
    echo forgotten >> "$mark" || return 1
  fi
  rm -f "$id" "$ready" "$mark" "$src.repo" || return 1
  if [ -d "$gone" ]; then rmdir "$gone" || true; fi  # (an empty directory left by an interruption is harmless)
}
recover() {  # what an interrupted staging or removal left marked; 1 when what is at $src is kept
  gone=$(sed -n 1p "$mark" 2>/dev/null || true)
  if [ -z "$gone" ] || [ ! -e "$gone" ]; then  # not moved aside yet: $src, if anything, is still the original
    if { [ -e "$src" ] || [ -L "$src" ]; } && ! own; then
      echo "$src is not the directory rl made: kept for inspection (remove it, and $mark, by hand)" >&2; return 1
    fi
  fi
  remove_own
}"""


# The staging lock, taken or the script stops: checked by its own exit status, whatever errexit is doing where the
# script is run (a script in a list of `||` has none), so that nothing is staged or removed without it.
LOCK = ('exec 9>"$ws/src/.stage.lock"\n'
        'flock 9 || { echo "cannot take the staging lock $ws/src/.stage.lock: nothing was done" >&2; exit 1; }\n')


def stage_script(where: dict, sha: str, att: str | None) -> str:
    """The script that stages one commit as a detached worktree (layout worktree) and notes the attempt's use of it;
    without an attempt (steps --commit) a manual use, released by the command it prints."""
    return ("set -eu\n" + _vars(where, sha, att)
            + 'mkdir -p "$ws/src" "$ws/runs"\n' + LOCK + CHECK + "\n" + CLAIMS
            + "\n" + OWN + "\n"
            + 'if [ -e "$mark" ]; then  # an interrupted staging or removal: redone when nothing uses it\n'
              '  rc=0; claims || rc=$?\n'
              '  [ "$rc" = 0 ] || { echo "$src is marked in transition: kept for inspection" >&2; exit 1; }\n'
              '  recover || exit 1\n'
              'fi\n'
              'if [ -e "$ready" ]; then\n'
              '  { check && { [ ! -f "$id" ] || own; }; } || { echo "staged source $src fails its check: kept for '
              'inspection" >&2; exit 1; }\n'
              '  rc=0; claims >/dev/null || rc=$?\n'
              '  [ "$rc" != 2 ] || { echo "$src: its uses cannot be told: not used" >&2; exit 1; }\n'
              'else\n'
              '  if [ -e "$src" ] || [ -L "$src" ]; then echo "$src exists but was not staged by rl (no marker): kept '
              'for inspection" >&2; exit 1; fi\n'
              '  : > "$mark"\n'
              '  mkdir "$src"; ls -di "$src" | awk \'{print $1}\' > "$id"  # this directory is rl\'s from now on\n'
              '  git -C "$repo" rev-parse --path-format=absolute --git-common-dir > "$src.repo"  # who made it (for its removal)\n'
              '  git -C "$repo" worktree add --detach "$src" "$sha"\n'
              '  git -C "$src" submodule update --init --recursive\n'
              '  chmod -R a-w "$src"\n'
              '  check || { echo "staging $src did not pass its check: left marked for the next run to redo" >&2; '
              'exit 1; }\n'
              '  mkdir -p "$users"  # its claims directory before it is ready, and its own\n'
              '  if [ -L "$users" ] || [ ! -d "$users" ]; then echo "$users is not a directory: left marked" >&2; '
              'exit 1; fi\n'
              '  : > "$ready"; rm -f "$mark"\n'
              'fi\n'
              ': > "$users/$att"\n'
              'q() { printf "\'"; printf %s "$1" | sed "s/\'/\'\\\\\\\\\'\'/g"; printf "\'"; }  # a path as one word of a command\n'
              'echo "staged: $src (used by $att; released by rm -f -- $(q "$users/$att"))"')


def cleanup_script(where: dict, sha: str) -> str:
    """The script that removes a staged worktree once no attempt uses it, judged when it runs, under the staging
    lock (layout worktree): the uses are looked at and the directory is verified as the one rl made before anything
    changes; an interruption leaves it marked, and the next removal or staging finishes it; any doubt keeps it."""
    return ("set -eu\n" + _vars(where, sha, "-")
            + '[ -d "$ws/src" ] || { echo "$ws/src is gone: nothing to remove"; exit 0; }\n'  # a stage that is gone is
            'if [ ! -e "$src" ] && [ ! -L "$src" ] && [ ! -e "$mark" ] && [ ! -f "$id" ]; then '  # skipped, and nothing
            'echo "$src is gone already: nothing to do"; exit 0; fi\n'  # is written for it (design 12-01, E2)
            + LOCK + CHECK + "\n" + CLAIMS + "\n" + OWN + "\n"
            + 'if [ ! -e "$ready" ] && [ ! -e "$mark" ]; then echo "$src is not a stage rl made: nothing removed"; '
              'exit 0; fi\n'
              'rc=0; claims || rc=$?\n'
              'if [ "$rc" = 1 ]; then exit 0; elif [ "$rc" != 0 ]; then exit 1; fi\n'
              'if [ -e "$ready" ]; then\n'
              '  { check && { [ ! -f "$id" ] || own; }; } || { echo "$src is not the staged worktree of $sha any '
              'more: kept for inspection" >&2; exit 1; }\n'
              '  [ -f "$id" ] || ls -di "$src" | awk \'{print $1}\' > "$id"  # (staged by an earlier build: checked)\n'
              '  mv "$ready" "$mark"  # in transition: an interruption leaves it marked, and its directory noted\n'
              'fi\n'
              'recover || exit 1\n'
              'rm -rf "$users"; echo "removed $src"')


def end_wrapper(att: str, run_dir: str, source: str, deliver: str | None = None, before: str = "",
                after: str = "") -> str:
    """The job's wrapper around the program (design 3.2): however the job ends (a scheduler's TERM, INT or HUP
    too; a hard kill cannot be caught), it writes the whole end observation to <run_dir>/end.observation.json once,
    then, where rl can run (deliver: the project directory), sends it, again only while the store is busy (three
    retries), printing what rl said and, when it was not recorded, the command that records it; a host without rl
    brings the file back with the results. The signal goes to the job's processes (schedulers send it to all of
    them); one sent to the wrapper alone is handled when the program ends. before/after: checks of the code it runs,
    after the traps are set (a failed check still ends with an observation)."""
    send = ""
    if deliver:
        from .launch import rl_command
        rl = rl_command()
        replay = _sh("@" + run_dir.rstrip("/") + "/end.observation.json")
        # recorded as no session: the job's end is news to its submitter, whose name the job's environment may
        # carry (rl leaves the caller itself out of the notices)
        send = (f'  sent=; if command -v {_sh(rl)} >/dev/null 2>&1; then for d in 0 10 30 90; do sleep "$d"; '
                f'said=$(env -u {ENV_SESSION} {_sh(rl)} --project {_sh(deliver)} run record --observation "@$f" '
                '2>&1) && { sent=1; break; }; case "$said" in *"error[LOCKED]"*) ;; *) break;; esac; done; '
                'echo "$said" >&2; fi\n'
                f'  [ -n "$sent" ] || echo '
                f'{_sh("the end is written but not recorded: rl run record --observation " + replay)} >&2\n')
    else:
        send = '  echo "the end of $att is in $f (it comes back with the results)" >&2\n'
    send = "".join("  " + line + "\n" for line in send.splitlines())
    return ("set -u\n" + f"run_dir={_sh(run_dir)}; att={_sh(att)}; mkdir -p \"$run_dir\"\n"
            + "finish() {\n  rc=$?\n  trap - EXIT TERM INT HUP\n" + after
            + '  [ "$rc" = 0 ] && outcome=success || outcome=failed\n'
              '  f="$run_dir/end.observation.json"\n'
              '  if printf \'{"attempt_id": "%s", "record_id": "end-%s", "source": "%s", "observed_at": "%s", '
              '"execution_state": "ended", "outcome": "%s", "raw_state": "exit %s"}\\n\' "$att" "$att" '
            + f'{_sh(source)} "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$outcome" "$rc" > "$f.part" && mv "$f.part" "$f"; '
              'then\n'
            + send + '  else  # no end file (a full disk): what to record by hand\n'
              '    echo "could not write $f: record the end of $att (exit $rc): rl run record --attempt $att --state '
              'ended --outcome $outcome" >&2\n  fi\n'
            + "  exit \"$rc\"\n}\ntrap finish EXIT\ntrap 'exit 143' TERM\ntrap 'exit 130' INT\n"
              "trap 'exit 129' HUP\n" + before + "<your program>")


SOURCE_CHECK = """gl() {  # what is in the folders of the submodules of $1 that git does not see: one that is not checked out, whatever
  # is in its folder (a link included); one that is, the same in its own submodules
  tab=$(printf '\\t')
  list=$(git -C "$1" ls-files --stage -z -- ':/' | tr '\\0' '\\n') || { echo "?"; return; }  # (-z: paths as they are)
  printf '%s\\n' "$list" | sed -n "s/^160000 [0-9a-f]* [0-9]*$tab//p" | while IFS= read -r p; do
    if [ -e "$1/$p/.git" ]; then gl "$1/$p"; else find "$1/$p" ! -type d -print -quit 2>/dev/null || echo "?"; fi
  done
}
sc() {
  h=$(git -C "$src" rev-parse HEAD) || { echo "mismatch: git rev-parse failed"; return; }
  [ "$h" = "$sha" ] || { echo "mismatch: HEAD is $h"; return; }
  # an experiment counts the tracked files, in a submodule too, and not what its run writes there; a test counts every
  # file git neither tracks nor ignores (design 12-01, D5, E1)
  case "$untracked" in --untracked-files=no) ig=untracked ;; *) ig=none ;; esac
  st=$(git -C "$src" status --porcelain --ignore-submodules=$ig $untracked) || { echo "mismatch: git status failed"; return; }
  [ -z "$st" ] || { echo "mismatch: uncommitted changes"; return; }
  if [ "$untracked" != --untracked-files=no ]; then
    u=$(gl "$src")
    [ -z "$u" ] || { echo "mismatch: files in a submodule that is not checked out"; return; }
  fi
  echo ok
}"""


TEST_PURPOSES = ("design-test", "review-test")  # the runs whose result is that of a commit's tests


def job_wrapper(res: Resource, att: str, where: dict, sha: str, deliver: str | None,
                source: str | None = None, tests: bool = False) -> str:
    """The wrapper of every job: the end observation, and the program started in the recorded project directory.
    Staged code (layout worktree): the stage's check before the program, the use released at the end; the task
    worktree (layout task-worktree): source_check.start and .end; a checkout: for a test job (tests) the same, and
    files git neither tracks nor ignores make its check say so, as they do in a task worktree (design 12-01, D5); for
    an experiment the start check only (E1)."""
    source = source or res.jobs.partition(":")[2] or res.connect
    workdir = where.get("project") or where.get("checkout")
    into = (f"cd {_sh(workdir)} || {{ echo cannot enter {_sh(workdir)}: not run >&2; exit 1; }}\n"
            if workdir else "")
    if where.get("layout") == "worktree":
        before = (_vars(where, sha, att, where.get("claim")).replace("set -eu\n", "") + CHECK + "\n"
                  + 'check || { echo "$src fails its check: not run" >&2; exit 1; }\n' + into)
        return end_wrapper(att, where["run_dir"], source, deliver, before, '  rm -f "$users/${claim:-$att}"\n')
    if where.get("layout") == "task-worktree":
        before = (f"src={_sh(where['source'])}; sha={sha}; untracked=--untracked-files=all\n" + SOURCE_CHECK + "\n"
                  + 'sc > "$run_dir/source_check.start.part" && mv "$run_dir/source_check.start.part" '
                    '"$run_dir/source_check.start"\n' + into)
        return end_wrapper(att, where["run_dir"], source, deliver, before,
                           '  sc > "$run_dir/source_check.end.part" && mv "$run_dir/source_check.end.part" '
                           '"$run_dir/source_check.end"\n')
    if where.get("layout") == "checkout" and FULL_COMMIT.match(sha):  # the checkout must be the commit it is for
        # not at the commit: not run; changed tracked files: run, and its source check says so (it then counts for
        # no commit, as in a task worktree). Untracked files are the checkout's own business for an experiment's
        # run, and not for a test's: the command may have used them
        before = (f"src={_sh(where.get('checkout') or workdir)}; sha={sha}; "
                  + ("untracked=--untracked-files=all\n" if tests else "untracked=--untracked-files=no\n")
                  + SOURCE_CHECK + "\n"
                  'h=$(git -C "$src" rev-parse HEAD) && [ "$h" = "$sha" ] || '
                  '{ echo "$src is not at $sha (HEAD ${h:-unknown}): not run" >&2; exit 1; }\n'
                  'sc > "$run_dir/source_check.start.part" && mv "$run_dir/source_check.start.part" '
                  '"$run_dir/source_check.start"\n'
                  '[ "$(cat "$run_dir/source_check.start")" = ok ] || echo "warning: $src has uncommitted changes '
                  + ('or files git does not track' if tests else 'to tracked files')
                  + ': this run counts for no commit" >&2\n' + into)
        if not tests:  # an experiment is checked at its start only (design 12-01, E1): a commit the researcher makes while
            return end_wrapper(att, where["run_dir"], source, deliver, before)  # it runs cannot undo what was known
        return end_wrapper(att, where["run_dir"], source, deliver, before,
                           '  sc > "$run_dir/source_check.end.part" && mv "$run_dir/source_check.end.part" '
                           '"$run_dir/source_check.end"\n')
    return end_wrapper(att, where["run_dir"], source, deliver, into)


def _sync_steps(project: Project, res: Resource, commit: str | None, facts: dict, where: dict,
                attempt: str | None = None) -> list[str]:
    sha = commit or "<commit>"
    layout = where.get("layout", "snapshot")
    if layout == "task-worktree":
        return [f"1. Code: the task worktree {where['source']} at {sha[:12]} (a test job of its HEAD on the shared "
                "filesystem); nothing to stage. The job wrapper checks it at the start and at the end and writes "
                "source_check.start and .end to the run directory; rl task test --record reads them."]
    if layout == "worktree":
        lines = [f"1. Stage {sha[:12]} once as {where['source']} (a detached worktree with its submodules, "
                 "read-only; the attempts of one commit share it and each notes its use in "
                 f"{where['source']}.users/; it is removed once none uses it):"]
        script = stage_script(where, sha, where.get("claim") or attempt)
        if res.connect == "local":
            lines += ["   Shared filesystem: from the project's repository, with no upload or git push.",
                      _remote(res, script)]
            if not attempt:
                lines.append("   No attempt: its use is noted as manual-<time>-<pid>; release it when done with "
                             "the rm -f it prints.")
            return lines
        lines.append(_push_step(facts, res))
        url = facts.get("url") or "<repository URL>"
        fetch = (f"ws={_sh(where['source'].rsplit('/src/', 1)[0])}\n" + _clone(url).rstrip("\n")
                 + "\ngit -C \"$ws/repo.git\" cat-file -e " + f"{sha}^{{commit}}\n")
        lines.append("   b. Fetch it on the host, then stage it (the host needs read access to the repository and "
                     "its submodules; a failed fetch fails the script, nothing else is used):")
        lines.append(_remote(res, "set -eu\n" + fetch + script.removeprefix("set -eu\n")))
        if not attempt:
            lines.append("   No attempt: its use is noted as manual-<time>-<pid>; release it when done with the "
                         "rm -f it prints.")
        return lines
    return _snapshot_steps(project, res, commit, facts, where)


def _push_step(facts: dict, res: Resource) -> str:
    """Step a. of a code: git stage, the one decision for every layout: where the commit goes is push_targets'
    (facts["push_to"], else the remote); the remote's tracking refs skip it only when they describe the repository
    the host clones; a merge candidate is published alone (rl compute sync would publish every pending one there),
    replaced under a lease on what is listed there now (rl replaces candidates each round)."""
    branch, pushed, to = facts.get("branch"), facts.get("pushed") or [], facts.get("push_to")
    targets = to or [res.git_remote]
    url = facts.get("url")
    if pushed and not to and url and facts.get("fetch_url") == url and facts.get("push_urls") == [url]:
        return f"   a. Already on {', '.join(pushed)} (as of the last push or fetch)."
    if branch and branch.startswith("sr-accept/"):  # only this attempt's candidate (sync would publish them all)
        ref, commit = f"refs/heads/{branch}", facts.get("commit") or "<commit>"
        if not to and facts.get("push_urls") and facts.get("push_urls") != [facts.get("fetch_url")]:
            targets = facts["push_urls"]  # (the remote lists where it fetches: lease on where it pushes)
        return (f"   a. Publish the merge candidate (in {facts['checkout']}; replaced only if what is there is what "
                "ls-remote just listed): " + "; ".join(
                    f"old=$(git ls-remote {_sh(t)} {ref} | cut -f1); git push --force-with-lease={ref}:$old "
                    f"{_sh(t)} {commit}:{ref}" for t in targets))
    if branch:
        return f"   a. Push it (in {facts['checkout']}): " + "; ".join(f"git push {_sh(t)} {branch}" for t in targets)
    return ("   a. Push a branch that contains it: " + "; ".join(f"git push {_sh(t)} <branch>" for t in targets)
            + " (no local branch contains it)")


def snapshot_script(ws: str, sha: str, sub: str, how: str, tar: str | None = None, produce: str | None = None,
                    fetch: str = "") -> str:
    """The lines of every script that stages an archive of a commit as <ws>/snapshots/<sha> (design 12-01, E10, review
    point 4): each is one complete statement, so that they can be joined with `; ` into one command line (no comments).

    The script's own temporary directory and its own upload are removed however it ends, a cancelled one too (the traps
    come first, for TERM, INT and HUP as well as for the end), publishers of one commit do not share a directory, and
    nothing is published but what is whole: the archive comes whole (an ssh stream announces its length first, and the
    producer finished before it was sent; a file ends with its end marker), it is unpacked, the files found are as many as
    the archive lists, the project's directory is in it, and it is made read-only before it is renamed into place, never
    after. A directory already there is used when it holds the same files (the same names, types, contents and link
    values; a link is not followed) and nothing in it is writable; one that holds other files (an earlier build's, a
    cut-off unpack) is put aside and replaced; one that cannot be compared is kept as it is and nothing is staged.
    Whether it is staged is judged each time, from the archive that is at hand: no note of an earlier time is trusted.
    Paths are values of variables, quoted once.
    how: stream (the length, a line, then the archive come on the standard input), file (an upload, tar), local (produce, a
    command that writes an archive to stdout, is run on this host). fetch: lines run before it is unpacked."""
    receive = {"stream": ['IFS= read -r len; case "$len" in ""|*[!0-9]*) echo "no length was announced before the archive: '
                          'nothing staged" >&2; exit 1;; esac',
                          'head -c "$len" > "$tmp/.in.tar"; in="$tmp/.in.tar"',
                          '[ "$(wc -c < "$in" | tr -d " ")" = "$len" ] || { echo "the archive stream was cut off (it announced '
                          '$len bytes): nothing staged" >&2; exit 1; }'],
               "file": ['in="$up"'],
               "local": [f'{produce} > "$tmp/.in.tar"; in="$tmp/.in.tar"']}[how]
    marker = ['[ "$(tail -c 1024 "$in" | tr -d \'\\000\' | wc -c)" = 0 ] || { echo "the archive ended before its end '
              'marker (cut off): nothing staged" >&2; exit 1; }'] if how != "stream" else []
    # same A B: 0 when B holds the files of A (names, types, contents, link values), 1 when it does not, 2 when that cannot be told
    same = ('same() { l1=$(cd "$1" && find . ! -type d) || return 2; l2=$(cd "$2" && find . ! -type d) || return 2; '
            '[ "$(printf %s "$l1" | grep -c \'^\' || true)" = "$(printf %s "$l2" | grep -c \'^\' || true)" ] || return 1; '
            'd=$(cd "$1" && find . ! -type d -exec sh -c \'b=$0; for f; do if [ -L "$f" ]; then [ -L "$b/$f" ] && '
            '[ "$(readlink "$f")" = "$(readlink "$b/$f")" ] || echo "$f"; elif [ -f "$b/$f" ] && [ ! -L "$b/$f" ] && '
            'cmp -s "$f" "$b/$f"; then :; else echo "$f"; fi; done\' "$2" {} +) || return 2; [ -z "$d" ]; }')
    lines = [f"ws={_sh(ws)}; sha={sha}; sub={_sh(sub)}; up={_sh(tar or '')}; snap=\"$ws/snapshots/$sha\"; tmp=",
             "trap '[ -z \"$up\" ] || rm -f \"$up\"; [ -z \"$tmp\" ] || { chmod -R u+w \"$tmp\" 2>/dev/null; rm -rf \"$tmp\"; }' "
             "EXIT", "trap 'exit 143' TERM", "trap 'exit 130' INT", "trap 'exit 129' HUP", same]
    lines += [x for x in fetch.splitlines() if x]
    lines += ['mkdir -p "$ws/snapshots" "$ws/runs"',
              'tmp="$ws/snapshots/.$sha.partial.$$.$(date +%s)"; mkdir "$tmp"', *receive, *marker,
              'tar -xf "$in" -C "$tmp"',
              'n=$(tar -tf "$in" | grep -vc \'/$\' || true); rm -f "$tmp/.in.tar"',
              '[ "$n" -gt 0 ] && [ "$(find "$tmp" \\( -type f -o -type l \\) | wc -l)" = "$n" ] || { echo "what was '
              'unpacked is not the $n files the archive lists: nothing staged" >&2; exit 1; }',
              '[ -d "$tmp/$sub" ] || { echo "$sub is not in the archive of this commit: nothing staged" >&2; exit 1; }',
              'chmod -R a-w "$tmp"',
              'if [ ! -e "$snap" ] && mv -T "$tmp" "$snap" 2>/dev/null; then tmp=; echo "staged: $snap"; exit 0; fi',
              'rc=0; same "$tmp" "$snap" || rc=$?',
              '[ "$rc" != 2 ] || { echo "$snap cannot be compared with this archive: it is kept as it is, and nothing was '
              'staged" >&2; exit 1; }',
              'if [ "$rc" = 0 ] && [ -d "$snap/$sub" ] && [ -z "$(find "$snap" ! -type l -perm /222 -print -quit)" ]; then '
              'echo "already staged: $snap/$sub (the same files as this commit\'s)"; exit 0; fi',
              'aside="$snap.incomplete.$(date +%s)"; mv "$snap" "$aside" && mv -T "$tmp" "$snap" && tmp= && '
              'echo "staged: $snap (what was there was not this commit\'s files, or was writable: kept as $aside)" || '
              '{ echo "could not publish $tmp as $snap" >&2; exit 1; }']
    return "\n".join(lines) + "\n"


def _snapshot_steps(project: Project, res: Resource, commit: str | None, facts: dict, where: dict) -> list[str]:
    sha = commit or "<commit>"
    ws, snap = res.workspace, where["snapshot"]
    sub = where["project"][len(snap):].lstrip("/")  # the project's directory in the repository ('' at its top)
    lines = [f"1. Stage {sha[:12]} once as {snap}/ (read-only; queued and background jobs read the code when they "
             "start, so a snapshot is never edited; the same commit is staged once; it is published only when the "
             "archive is whole and unpacks to the files it lists):"]
    archive = f"git -C {_sh(_top_of(facts['checkout']))} archive --format=tar {sha}"
    if res.connect == "local":
        lines += ["   Shared filesystem: stage from the caller's commit, with no SSH, upload or git push. "
                  "Keep this to small source-only archives; stage large trees in a compute allocation.",
                  _remote(res, "set -eu\n" + snapshot_script(ws, sha, sub, "local", produce=archive))]
        return lines
    if res.code == "git":
        lines.append(_push_step(facts, res))
        url = facts.get("url") or "<repository URL>"
        fetch = _clone(url) + 'git -C "$ws/repo.git" cat-file -e "$sha^{commit}"\n'
        script = snapshot_script(ws, sha, sub, "local", fetch=fetch,
                                 produce='git -C "$ws/repo.git" archive --format=tar "$sha"')
        lines.append("   b. Fetch it on the host and extract that commit (the host needs read access to the "
                     "repository: a deploy key or token there):")
        lines.append(_remote(res, "set -eu\n" + script))
        return lines
    token = f"{os.getpid()}-{int(time.time())}"  # this publisher's own upload: another run of the same commit has its own
    # the archive of a commit is the same every time: one local copy per commit, made whole or not at all (a producer that
    # fails leaves no file of that name), whoever sends it. (A name earlier builds did not use: what they left half
    # written is not taken for it.)
    tar = project.research_root / "artifacts" / "snapshots" / f"{sha}.archive.tar"
    part = _sh(f"{tar}.part.") + "$$"  # (the process id outside the quotes: each producer has a file of its own)
    make = (f"mkdir -p {_sh(str(tar.parent))} && {{ [ -f {_sh(str(tar))} ] || ( p={part}; "
            f"trap 'rm -f \"$p\"' EXIT HUP INT TERM; {archive} -o \"$p\" && mv \"$p\" {_sh(str(tar))} ); }}")
    if res.connect == "ssh":
        script = "; ".join(("set -eu\n" + snapshot_script(ws, sha, sub, "stream")).splitlines())  # one line to copy
        # the archive is finished before it is sent, and its length goes first: a stream that stops short is no archive.
        # ssh joins its arguments into one command line for the remote shell: quote the script for that shell too
        lines.append(f"   {make} && {{ wc -c < {_sh(str(tar))} | tr -d ' '; cat {_sh(str(tar))}; }} | "
                     f"ssh -T -o BatchMode=yes {_sh(res.host)} {_sh('sh -c ' + _sh(script))}")
        return lines
    remote_tar = f"{ws}/snapshots/{sha}.{token}.tar"
    script = "set -eu\n" + snapshot_script(ws, sha, sub, "file", tar=remote_tar)
    lines += [f"   a. Locally (kept for the next run of this commit): {make}",
              f"   b. pi-env-mcp upload (server {res.server or 'pi-env-mcp'}, host {res.host}): {tar} -> {remote_tar}",
              "   c. Extract it (the upload is removed whatever happens; if you do not know that the upload finished, upload "
              "it again in full first: this checks that the archive ends as an archive does, not how long it was to be):",
              _remote(res, script)]
    return lines


def _top_of(checkout: str) -> str:
    """The repository top of a checkout: git archive run in a subdirectory archives only that subdirectory, at the
    archive's root, so a nested project would lose its path and the files it shares with the repository."""
    return str(repo_top(Path(checkout)) or checkout)


def _clone(url: str) -> str:
    """Shell lines (with $ws set) that keep $ws/repo.git a bare clone with every branch fetched from url: the
    repository this attempt names, also when an earlier attempt cloned another one (a project that moved)."""
    q = _sh(repository_identity(url))
    # one script at a time sets where the cache fetches from and fetches (held until the script ends, staging too)
    return ("mkdir -p \"$ws\"; exec 8>\"$ws/.repo.lock\"\n"
            "flock 8 || { echo \"cannot take the repository lock $ws/.repo.lock: nothing was done\" >&2; exit 1; }\n"
            f"[ -d \"$ws/repo.git\" ] || git clone --bare --quiet {q} \"$ws/repo.git\"\n"
            f"git -C \"$ws/repo.git\" remote set-url origin {q}\n"
            "git -C \"$ws/repo.git\" fetch --quiet --prune origin '+refs/heads/*:refs/heads/*'\n")


def _run_steps(res: Resource, env: str, att: str, where: dict, sha: str | None = None,
               deliver: str | None = None, tests: bool = False) -> list[str]:
    run_dir, workdir = where["run_dir"], where["project"]
    checks = {"worktree": "checks the code it runs, releases its use of the stage, ",
              "task-worktree": "checks the task worktree at the start and the end, "}.get(where.get("layout"), "")
    wrap = ["   The job script wraps the program (it " + checks + "starts it in " + workdir + " and writes the end "
            "observation however the job ends" + ("" if deliver else "; the file comes back with the results") + "):",
            _indent(job_wrapper(res, att, where, sha or "<commit>", deliver, tests=tests))]
    if res.jobs == "shell":
        how = ("pi-env-mcp bash with run_in_background" if res.connect == "pi-env-mcp"
               else f"ssh {_sh(res.host)} 'nohup ... &'")
        record = (f"rl run record --attempt {att} --source {res.connect} --state running --exec-kind remote_process "
                  f"--exec-namespace host:{res.host} --exec-id <pid>")
        return [f"2. Run from {workdir} ({how}), with {env}, writing only to {run_dir}/ and ending with "
                f"{run_dir}/manifest.json (carrying the spec digest); then {record}.", *wrap]
    kind, _, tool = res.jobs.partition(":")
    code = f"{workdir} (read-only)" if res.remote else workdir
    lines = [f"2. Submit with {res.executor()}: job script and workdir in {code}, {env}, request key {where.get('key') or 'sr:' + att}, "
             f"outputs only in {run_dir}/ ending with manifest.json (carrying the spec digest)."]
    if res.jobs_on_pi_env:
        lines.append("   Without those tools, pi-env-mcp's hosts shows the server's state and the end of its stderr, "
                     "and hosts with connect: true starts it again; a server missing from pi-env-mcp's configuration "
                     f"is a setup problem to report, not a reason to register {tool} over ssh.")
    lines += wrap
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
    end_file, manifest = _sh(f"@{local}/end.observation.json"), _sh(f"@{local}/manifest.json")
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
    return [f"3. After the end (exit 0 is not application success): {fetch}, and {run_dir}/end.observation.json "
            f"(then rl run record --observation {end_file}); list checkpoints and other large "
            f"files as {{\"uri\": \"{res.name}:<absolute path>\"}} (recorded as not read).",
            f"4. rl run import-result --attempt {att} --manifest {manifest} --request-id <unique>"]


# -- sync: the git side of the resources that fetch code by git -----------------------------------------------

QUIET = {"GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1"}  # fail instead of asking for a password


def _said(text: str, args: tuple[str, ...]) -> str:
    """A command's output as rl prints it: each repository address among its arguments as its credential-free
    identity, then whatever else looks like a credential left out."""
    from urllib.parse import unquote, unquote_plus, urlsplit
    for a in args:
        if ("://" in a or "@" in a or "?" in a) and len(a) > 3:
            text = text.replace(a, repository_identity(a) or "<repository>")
            if "://" in a:  # git may print the address another way (a file URL as its path): its query, anyway
                try:
                    parts = urlsplit(a)
                except ValueError:
                    continue
                for part in (f"?{parts.query}" if parts.query else "", f"#{parts.fragment}" if parts.fragment else ""):
                    for spelt in {part, unquote(part), unquote_plus(part)}:  # (git may print it decoded)
                        if spelt:
                            text = text.replace(spelt, "")
    return redact(text)


def _call(cwd: Path, *args: str, timeout: int = 300, hide: tuple[str, ...] = (), tail: int = 400
          ) -> tuple[bool, str]:
    """Run git or gh without prompts: (succeeded, the last of its output, credentials left out; hide: addresses
    it reaches that are not among its arguments, a remote's URLs). A failure to run names the command, never its
    arguments (a timeout's message carries them whole)."""
    try:
        done = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, **QUIET})
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{' '.join(args[:2])}: {type(exc).__name__}"
    return done.returncode == 0, _said((done.stderr.strip() + "\n" + done.stdout.strip()).strip(),
                                       (*args, *hide))[-tail:]


def _updated(porcelain: str) -> list[str]:
    """The destinations a `git push --porcelain` changed a ref at (its "To <url>" blocks with a ref line other
    than up to date or rejected), as credential-free identities."""
    went, at = [], None
    for line in porcelain.splitlines():
        if line.startswith("To "):
            at = repository_identity(line[3:].strip()) or "<repository>"
        elif at and len(line) > 1 and line[0] in " +*-" and line[1] == "\t" and at not in went:
            went.append(at)
    return went


def _create_repository(store: Store, top: Path, remote: str, then: str = "rl compute sync"
                       ) -> tuple[str | None, str]:
    """gh repo create <directory name> --private, added as the git remote: (its URL, what happened); `then` is the
    command that goes on once the user has made the repository by hand."""
    gh = shutil.which("gh")
    if not gh:
        return None, (f"no git remote {remote!r} and gh is not on PATH: create a repository yourself and add it "
                      f"(git remote add {remote} <URL>), then {then}")
    ok, said = _call(top, gh, "repo", "create", top.name, "--private", "--source", str(top), "--remote", remote,
                     timeout=120)
    url = _git(top, "remote", "get-url", remote, check=False) or None
    if not ok or not url:
        return None, (f"gh repo create {top.name} --private failed: {said or 'no output'}. Fix that (gh auth login; "
                      f"another name if it exists), or add a repository yourself (git remote add {remote} <URL>), "
                      f"then {then}")
    with store.write() as tx:
        tx.event("compute.repository", None, "created the private GitHub repository "
                 f"{repository_identity(url)} (git remote {remote})")
    return url, (f"created the private GitHub repository {repository_identity(url)} as git remote {remote} "
                 "(compute.repository)")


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
        return f"git ls-remote: {type(exc).__name__}"
    if done.returncode != 0:
        return _said(done.stderr.strip(), (url,))[-300:] or f"git ls-remote exited {done.returncode}"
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
            there, at = _listed(checkout, url, prefix), repository_identity(url)  # at: where, as printed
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


def _push_branch(store: Store, checkout: Path, remote: str, url: str, branch: str, head: str, lines: list[str],
                 problems: list[str], pushed: list[dict], then: str = "rl compute sync") -> None:
    """git push the checkout's current branch to the remote, with -u while it has no upstream (what rl compute sync
    and rl compute repo both do): what went out and where is a line and a compute.push event, a branch that is
    already there a line, a failure a problem. Never forced."""
    upstream = _git(checkout, "rev-parse", "--abbrev-ref", f"{branch}@{{upstream}}", check=False)
    dests = _push_urls(checkout, remote)
    ok, said = _call(checkout, "git", "push", "--porcelain", *([] if upstream else ["-u"]), remote, branch,
                     hide=(*dests, url), tail=20000)
    went = _updated(said)  # where a ref changed, also when another destination refused it
    if went:
        pushed.append({"remote": remote, "branch": branch, "commit": head, "url": ", ".join(went)})
        lines.append(f"pushed {branch} ({head[:12]}) to {remote} ({', '.join(went)})")
        with store.write() as tx:
            tx.event("compute.push", None, f"{branch} {head[:12]} -> {remote} {', '.join(went)}")
    if ok and not went:  # nothing new went out anywhere: no event
        to = ", ".join(sorted({repository_identity(u) for u in dests} - {""})) or repository_identity(url)
        pushed.append({"remote": remote, "branch": branch, "commit": head, "url": to})
        lines.append(f"{branch} ({head[:12]}) is already on {remote} ({to})")
    elif not ok:
        problems.append(f"git push {remote} {branch} failed: {said[-400:]}. Fix it (never force a shared branch), "
                        f"then {then}")


def repo(store: Store) -> dict:
    """rl compute repo (design 2026-12-01, 18.17): the coordinator's step once the user has approved the tree: the
    project's private GitHub repository, as rl compute sync makes it when a code-by-git resource finds no remote
    (gh repo create --private, named after the project directory, added as the git remote of those resources, else
    origin), with the current branch pushed to it. compute.repository none creates nothing and a remote that is
    there stays as it is. Nothing here stops anything: what could not be done (no gh, gh not logged in, a name that
    is taken, no commit yet, a project that is a part of a larger repository) is a warning for the user, whose to
    handle it is, and the research goes on. Every outcome is a compute.repository event."""
    project = store.project
    found, _ = compute_resources(project.config)
    git_resources = [r for r in found.values() if r.remote and r.code == "git"]
    remote = git_resources[0].git_remote if git_resources else "origin"
    policy = compute_repository(project.config)
    checkout = project.checkout
    own = repo_top(project.root)
    lines: list[str] = []
    problems: list[str] = []
    pushed: list[dict] = []
    made = False
    if policy != "github-private":
        lines.append(f"compute.repository is {policy}: no GitHub repository is created (github-private in "
                     "smooth-research.yaml has rl create a private one)")
    elif own is None:
        problems.append(f"{project.root} is in no git repository: git init, commit the project, then rl compute repo")
    else:
        head = _git(checkout, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
        branch = _git(checkout, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        url = _git(checkout, "remote", "get-url", remote, check=False) or None
        if url:
            lines.append(f"git remote {remote} is already {repository_identity(url)}: no repository is created")
        elif not head:
            problems.append(f"no commit yet in {own}: commit the project (git add . && git commit), then rl compute repo")
        elif any(r.git_url for r in git_resources if r.git_remote == remote):
            problems.append(f"no git remote {remote!r} here, while git_url names where the host fetches: add the "
                            f"repository you push to (git remote add {remote} <URL>), then rl compute repo")
        elif own.resolve() != project.root.resolve():
            problems.append(f"no git remote {remote!r}: the project is a part of the repository {own}, so rl creates "
                            f"none for it; add one (git remote add {remote} <URL>)")
        else:
            url, said = _create_repository(store, own, remote, then="rl compute repo")
            made = bool(url)
            (lines if url else problems).append(said)
            if url and branch:
                _push_branch(store, checkout, remote, url, branch, head, lines, problems, pushed, then="rl compute repo")
            elif url:
                problems.append(f"HEAD is detached: push the branch you work on yourself (git push -u {remote} <branch>)")
    if not made:  # a creation recorded its own event
        with store.write() as tx:
            tx.event("compute.repository", None, "none created: " + "; ".join([*lines, *problems]))
    out: dict = {"created": made, "pushed": pushed, "warnings": problems,
                 "summary": "\n".join(lines) or "no GitHub repository was created"}
    if problems:
        out["next"] = ["tell the user what the warning says (it is theirs to handle); the research goes on without it"]
    return out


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
            _push_branch(store, checkout, remote, url, branch, head, lines, problems, pushed)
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


# -- removing staged code (design 2026-11-30 bugfix 010-012, 4.5) -----------------------------------------------

def _stages(tx) -> dict[tuple[str, str, str, str], list[dict]]:
    """The attempts of each staged source in the records, by where it is: (connection, server, host, path) ->
    attempts.
    Two resources (or one renamed or moved) that name the same place share the stage; one path on two hosts is
    two stages (_reach)."""
    out: dict[tuple[str, str, str, str], list[dict]] = {}
    for att in tx.all("Attempt"):
        res = att.get("resource") or {}
        if res.get("layout") in ("worktree", "snapshot") and res.get("source") and "<" not in res["source"]:
            out.setdefault((*_reach(res), res["source"]), []).append(att)
    return out


def _reach(rec: dict) -> tuple[str, str, str]:
    """How a placement reaches its host: (connection, server, host). A local connection is the shell the agent is in, so
    its host label (login-a, login-b of one shared filesystem) names no other place."""
    if rec.get("connect") == "local":
        return ("local", "", "")
    return (rec.get("connect") or "", _server(rec) or "", rec.get("host") or "")


def _done(att: dict, recorded: set, runs: dict, owed: frozenset | set = frozenset()) -> bool:
    """The attempt needs its staged source no more: runs.settled (design 2026-12-01, C2), the same answer as the rules and
    the worktree's cleanup give, and its design's cleanup (run where its outputs are, with this source) recorded
    (owed: cleanups.owed, design 2026-12-08, 4.3)."""
    from .runs import settled
    return settled(att, recorded, runs.get(att.get("run_id"))) and att["id"] not in owed


def _recorded_tests(tx) -> set:
    return {x["attempt"] for t in tx.all("Task") for x in t.get("tests") or [] if x.get("attempt")}


def _runs(tx) -> dict:
    return tx.memo("runs-by-id", lambda: {r["id"]: r for r in tx.all("Run")})


def _claim(att: dict) -> str:
    """The name an attempt's use of its stage goes by (compute.attempt_names): recorded with its placement."""
    return (att.get("resource") or {}).get("claim") or att["id"]


def _removal_parts(project: Project, rec: dict, group: list[dict]) -> dict:
    """What removing one staged source takes, from where its attempts recorded it (transport, host, paths), with no live
    git lookup (this runs inside a write): {res, src, ids, say, script, releases}; no script when it cannot be one."""
    res = _recorded_resource(rec) if rec.get("kind") and rec.get("connect") else None
    if res is None:
        res, _ = placed_resource(project, rec)
    src, ids = rec["source"], ", ".join(a["id"] for a in group)
    if res is None:
        return {"res": None, "src": src, "ids": ids,
                "say": f"{src} ({ids}): its resource {rec.get('name')} is not configured; remove it by hand"}
    if rec.get("layout") == "snapshot":
        on = res.host or "the shared filesystem"
        if res.connect == "pi-env-mcp":
            on += f" (pi-env-mcp server {_server(rec)})"
        return {"res": res, "src": src, "ids": ids,
                "say": f"{src} ({ids}; a snapshot, no record of its users): once you have made sure no job uses it, "
                       f"remove it on {on}: chmod -R u+w {_sh(src)} && rm -rf {_sh(src)}"}
    where = {k: rec[k] for k in PLACED if rec.get(k)}
    return {"res": res, "src": src, "ids": ids, "script": cleanup_script(where, src.rsplit("/", 1)[1]),
            "say": f"{src} is used by no attempt the records have open ({ids})",
            "releases": [f"rm -f {_sh(src + '.users/' + _claim(a))}" for a in group]}


def _removal(project: Project, rec: dict, group: list[dict], releases: bool) -> list[str]:
    """How to remove one staged source whose attempts are all ended and disposed of in the records (a hint after an
    attempt's records are settled)."""
    part = _removal_parts(project, rec, group)
    if "script" not in part:
        return [part["say"]]
    lines = [f"{part['say']}; remove it (the script keeps it if a use is still noted):",
             _remote(part["res"], part["script"])]
    if releases:
        lines.append("   A job killed hard leaves its use noted; once you have made sure the job is gone, release it: "
                     + "; ".join(part["releases"]))
    return lines


def _place(rec: dict) -> tuple[str, str, str, str]:
    """Where a staged source really is: the connection, server and host, and the workspace that holds it."""
    return (*_reach(rec),
            rec["source"].rsplit("/src/", 1)[0] if "/src/" in rec["source"] else rec["source"].rsplit("/", 1)[0])


def cleanup_hint(tx, project: Project, attempts: list[str]) -> list[str]:
    """After import-result, handled or test --record: how to remove the staged sources of these attempts that no
    attempt in the records needs any more. Empty when there is none. Guidance only: whatever goes wrong in it is
    said, and never undoes the record it follows (it runs in that record's transaction)."""
    try:
        return _cleanup_hint(tx, project, attempts)
    except Exception as exc:  # noqa: BLE001 -- e.g. a resource configured with a URL that does not parse
        return [f"(no removal guidance for the staged code: {getattr(exc, 'message', None) or exc}; "
                "rl compute steps --cleanup shows it once that is fixed)"]


def _cleanup_hint(tx, project: Project, attempts: list[str]) -> list[str]:
    from .cleanups import owed
    recorded, runs = _recorded_tests(tx), _runs(tx)
    out: list[str] = []
    for group in _stages(tx).values():
        if not any(a["id"] in attempts for a in group):  # (only the stages this operation touched are looked at)
            continue
        owing = owed(tx, group)
        if not all(_done(a, recorded, runs, owing) for a in group):
            continue
        rec = next(a for a in group if a["id"] in attempts)["resource"]
        out += _removal(project, rec, group, releases=False)
    return out


def unused_stages(tx) -> list[tuple[str, str]]:
    """(resource, source) of the staged sources whose attempts are all ended and disposed of in the records."""
    from .cleanups import owed
    recorded, runs = _recorded_tests(tx), _runs(tx)
    out = []
    for key, group in _stages(tx).items():
        owing = owed(tx, group)
        if all(_done(a, recorded, runs, owing) for a in group):
            out.append((group[-1]["resource"].get("name") or "?", key[-1]))
    return sorted(out)


def cleanup(store: Store, name: str | None = None, attempt: str | None = None) -> dict:
    """rl compute steps --cleanup [resource] [--attempt ATT]: the staged sources the records know of, and how to remove
    the ones whose attempts are all ended and disposed of (read-only: it prints, the agent runs the scripts on the
    host). One script per place (connection, host, workspace) that goes through its stages one after the other, each
    with the checks of its own; what cannot be proved to be rl's own is kept, and the script says why. An attempt that
    was registered with no resource, and staged by a steps with --resource, has no place in the records: with --attempt
    and the resource the output is its release and the removal, by the names that attempt goes by."""
    if attempt:
        return _cleanup_attempt(store, name, attempt)
    with store.read() as tx:
        from .cleanups import owed
        stages, recorded, runs = _stages(tx), _recorded_tests(tx), _runs(tx)
        owing = owed(tx, [a for group in stages.values() for a in group])
    lines, removable, places = [], 0, {}
    for key, group in sorted(stages.items()):
        src = key[-1]
        if name and not any(a["resource"].get("name") == name for a in group):  # a place two names share
            continue
        waiting = [a for a in group if not _done(a, recorded, runs, owing)]
        if waiting:
            lines.append(f"{src}: in use by " + ", ".join(f"{a['id']} ({a.get('execution_state')})"
                                                          + (" (its cleanup is not recorded)" if a["id"] in owing else "")
                                                          for a in waiting))
            continue
        removable += 1
        part = _removal_parts(store.project, group[-1]["resource"], group)
        if "script" in part:
            places.setdefault(_place(group[-1]["resource"]), []).append(part)
        else:
            lines.append(part["say"])
    for place, parts in places.items():
        res = parts[0]["res"]
        lines.append(f"{res.describe() if hasattr(res, 'describe') else place[-1]}: {len(parts)} staged source(s) no "
                     "attempt in the records uses (each is checked when the script runs, and kept when it is "
                     "doubtful):")
        lines += [f"   {p['src']} ({p['ids']})" for p in parts]
        # each script in a subshell of its own, run as a command (not the left of a ||: errexit is off in there), and a
        # failure of one is said and goes on to the next; the group fails when one did
        body = "\n".join(f"( {p['script'].replace(chr(10), chr(10) + '  ')}\n)\n"
                         f"[ $? = 0 ] || {{ echo {_sh(p['src'] + ' was kept (above)')} >&2; failed=1; }}" for p in parts)
        lines.append(_remote(res, "set -u\nfailed=0\n" + body + "\nexit $failed"))
        lines.append("   A job killed hard leaves its use noted; once you have made sure the job is gone, release it: "
                     + "; ".join(r for p in parts for r in p["releases"]))
    head = (f"staged sources{' on ' + name if name else ''}: {removable} removable"
            if lines else "no staged sources in the records")
    return {"summary": "\n".join([head, *lines]), "removable": removable}


def _cleanup_attempt(store: Store, name: str | None, attempt: str) -> dict:
    project = store.project
    kept, commit, _, _, namespace = _attempt_facts(store, attempt)
    res, said = placed_resource(project, kept) if kept.get("layout") else (None, None)
    assumed = not res
    res = res or resource(project, name or kept.get("name"))
    where = {k: kept[k] for k in PLACED if kept.get(k)} if kept.get("layout") else {}
    where = where or locations(project, res, commit, attempt, namespace=namespace)
    if where.get("layout") != "worktree":
        return {"summary": f"{attempt}: its code is {where.get('layout')}, not a staged worktree: no use to release",
                "removable": 0}
    src, claim = where["source"], where.get("claim") or attempt
    lines = [f"{attempt} on {res.name}{' (the resource you gave; the records place it nowhere)' if assumed else ''}: "
             f"release its use of {src}, then remove the stage if nothing else uses it:"]
    from .cleanups import owed
    with store.read() as tx:
        mine = _reach(kept if kept.get("layout") else {"connect": res.connect, "host": res.host, "server": res.server})
        sharing = [a for key, group in _stages(tx).items() if key == (*mine, src) for a in group]
        owing = sorted(owed(tx, sharing) | owed(tx, [x for x in [tx.get(attempt, "Attempt")] if x]))
        if owing:  # (the printed commands are yours to run: this says what removing the stage costs)
            lines.append(f"note: {', '.join(owing)} (this stage's attempts) have a cleanup that is not recorded, and it runs "
                         f"in this source: rl run cleanup {','.join(owing)} prints it; once the stage is removed its command "
                         "cannot enter this directory")
    if said:
        lines.append(f"note: {said}; this uses what {attempt} recorded")
    lines += ["1. release (a job killed hard leaves its use noted; do it once the job is gone):",
              _remote(res, f"rm -f {_sh(src + '.users/' + claim)}"),
              "2. remove the stage (kept when another use is noted, or when it is not the stage rl made):",
              _remote(res, cleanup_script(where, src.rsplit("/", 1)[1]))]
    return {"summary": "\n".join(lines), "removable": 1}
