"""What tasks leave in the repository, and the commands that clear it (design 2026-12-08, 3.3-3.6).

Two things are listed here, and neither is ever removed by rl (design 2026-11-30, 2.2: whether a session or a process
still works somewhere, whether a submodule has history only there, is for the person who opened it to see):
- worktrees and branches that no task of the records owns (a subagent's `isolation: worktree`, a branch made by hand),
  for the researcher at `rl task test` and `rl task deliver`, for the scientist at its own delivery and for `rl doctor`;
- a finished task's own branch: the local deletion, and the deletion on the remote that `rl compute sync` pushes to,
  each only where the merge target already holds what the branch has.
Everything git is asked here is asked outside the records' lock, or through gitops.probe, which asks while the rules
are warmed."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import gitops
from .util import RLError

STAGED = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?$")  # rl's staged sources: <workspace>/src/<commit>, a detached worktree
SHOWN = 5  # commits and extras named in one answer


@dataclass
class Linked:
    """One line of `git worktree list --porcelain`."""
    path: Path
    head: str | None = None
    branch: str | None = None  # the short name, None when detached
    prunable: str | None = None  # why git would prune it (its directory is gone)


def linked(project) -> list[Linked]:
    """The linked worktrees of the repository (the main checkout is left out)."""
    out = gitops.git(gitops.top(project), "worktree", "list", "--porcelain", check=False)
    found: list[Linked] = []
    for block in out.split("\n\n"):
        cur: Linked | None = None
        for line in block.splitlines():
            key, _, value = line.partition(" ")
            if key == "worktree":
                cur = Linked(Path(value))
            elif cur is None:
                continue
            elif key == "HEAD":
                cur.head = value
            elif key == "branch":
                cur.branch = value.removeprefix("refs/heads/")
            elif key == "prunable":
                cur.prunable = value or "gone"
        if cur is not None:
            found.append(cur)
    return found[1:]  # the first is the main checkout


@dataclass
class Extra:
    """A worktree or a branch that no task of the records owns."""
    kind: str  # "worktree" or "branch"
    name: str  # the path, or the branch
    branch: str | None = None
    head: str | None = None
    mine: bool = False  # inside the task's own worktree, or sharing commits with its branch
    merged: bool = False  # (a branch) the mainline holds it already: deleting it loses nothing
    commits: list[str] = field(default_factory=list)


def _known(project, owned: dict[str, str]) -> set[str]:
    return {str(Path(p).resolve()) for p in owned} | {str(p) for p in owned}


def extras(project, owned: dict[str, str], task: dict | None = None) -> list[Extra]:
    """The linked worktrees that are neither a task's (owned: path -> task id, from the records) nor a staged source, and
    the local branches with commits the mainline does not have, other than rl's own names (sr/, sr-accept/). With a task:
    those that look like its own (inside its worktree, or sharing commits with its branch) first, marked mine."""
    root = gitops.top(project)
    main = gitops.mainline(project)
    known = _known(project, owned)
    mine_path = None
    mine_commits: set[str] = set()
    if task is not None:
        try:
            mine_path = gitops.worktree_path(project, task["id"]).resolve()
        except RLError:
            pass
        branch = task.get("branch") or gitops.branch_name(project, task["id"])
        mine_commits = set(gitops.git(root, "rev-list", f"{main}..{branch}", check=False).split())
    found: list[Extra] = []
    taken: set[str] = set()
    for w in linked(project):
        if w.prunable or str(w.path.resolve()) in known or str(w.path) in known:
            continue
        if w.branch is None and STAGED.search(w.path.name) and w.path.parent.name == "src":
            continue
        if w.branch and (w.branch.startswith(("sr/", gitops.CANDIDATES))):
            continue
        inside = mine_path is not None and (w.path.resolve() == mine_path or mine_path in w.path.resolve().parents)
        found.append(Extra("worktree", str(w.path), w.branch, w.head, inside))
        if w.branch:
            taken.add(w.branch)
    names = gitops.git(root, "branch", "--no-merged", main, "--format=%(refname:short)", check=False).split()
    for name in names:
        if name in taken or name == main or name.startswith(("sr/", gitops.CANDIDATES)):
            continue
        commits = gitops.git(root, "rev-list", f"{main}..{name}", check=False).split()
        found.append(Extra("branch", name, name, commits[0] if commits else None, bool(mine_commits & set(commits)),
                           commits=commits[:SHOWN]))
    for e in found:  # a worktree's branch that shares commits with the task's is the task's too
        if e.kind == "worktree" and e.branch and not e.mine:
            ahead = gitops.git(root, "rev-list", f"{main}..{e.branch}", check=False).split()
            e.mine = bool(mine_commits & set(ahead))
    return sorted(found, key=lambda e: (not e.mine, e.kind, e.name))


def extra_lines(project, found: list[Extra], task: dict | None = None, limit: int | None = SHOWN) -> list[str]:
    """What to tell about them: each with the git commands that take it in and clear it. Only a warning (nothing is
    refused and no flag is recorded: the records and git say what is left)."""
    if not found:
        return []
    where = gitops.worktree_path(project, task["id"]) if task else None
    lines = []
    for e in found[:limit]:
        who = "this task's" if e.mine else "elsewhere in the repository (may belong to another session: your call)"
        if e.kind == "worktree":
            take = f"; merge: git -C {where} merge {e.branch}" if e.branch and where else ""
            clear = f"git worktree remove {e.name}" + (f" && git branch -d {e.branch}" if e.branch and take else "")
            lines.append(f"worktree {e.name}{f' on {e.branch}' if e.branch else ''} is not a task's — {who}{take}; "
                         f"then clear it: {clear}")
        else:
            take = f"; merge: git -C {where} merge {e.name}" if where else ""
            lines.append(f"branch {e.name} has {len(e.commits)}{'+' if len(e.commits) >= SHOWN else ''} commit(s) the "
                         f"mainline does not — {who}{take}; then: git branch -d {e.name} (in {where or 'its worktree'})")
    if limit is not None and len(found) > limit:
        lines.append(f"(+{len(found) - limit} more: rl doctor lists them all)")
    return lines


# -- a finished task's own branch ----------------------------------------------------------------------------------


@dataclass
class Facts:
    """What git says about a finished task's branch against its merge target: one probe, asked outside the lock."""
    tip: str | None = None  # the branch's commit; None: no such local branch
    target_tip: str | None = None
    contained: bool | None = None  # the target holds the branch's commit; None: git cannot say
    ahead: list[tuple[str, str]] = field(default_factory=list)  # (commit, subject) the target does not have, at most SHOWN
    all_ahead: list[str] = field(default_factory=list)  # every such commit (for the runs registered on them)
    remotes: dict[str, tuple[bool, bool]] = field(default_factory=dict)  # remote -> (has the branch, holds it on the target)


def sync_remotes(project) -> list[str]:
    """The git remotes rl compute sync pushes task branches to: those of the remote resources that fetch code by git."""
    from .project import compute_resources
    found, _ = compute_resources(project.config)
    return sorted({r.git_remote for r in found.values() if r.remote and r.code == "git"})


def facts(project, branch: str, target: str | None) -> Facts:
    """Ask git about branch against its merge target (a route's branch, or None: the mainline) and, for each remote the
    project pushes to, whether the remote has the branch and the target (as of the last push or fetch)."""
    root = gitops.top(project)
    f = Facts(tip=gitops.rev(project, f"refs/heads/{branch}"), target_tip=gitops.target_tip(project, target))
    if f.tip and f.target_tip:
        f.contained = gitops.is_ancestor(project, f.tip, f.target_tip)
        if not f.contained:
            log = gitops.git(root, "log", "--format=%H %s", f"{f.target_tip}..{f.tip}", check=False).splitlines()
            f.all_ahead = [x.split(" ", 1)[0] for x in log]
            f.ahead = [(x.split(" ", 1)[0], x.split(" ", 1)[1] if " " in x else "") for x in log[:SHOWN]]
    holding = set(gitops.git(root, "branch", "-r", "--contains", f.tip, "--format=%(refname:short)", check=False).split()) \
        if f.tip else set()
    name = gitops.target_name(project, target)
    for remote in sync_remotes(project):
        f.remotes[remote] = (bool(gitops.rev(project, f"refs/remotes/{remote}/{branch}")), f"{remote}/{name}" in holding)
    return f


def deletion_lines(branch: str, target_label: str, f: Facts, run_ids: list[str] = ()) -> list[str]:
    """How a finished task's branch is deleted, in git's own commands (design 2026-12-08, 3.5): locally only where the
    merge target holds the branch's commit, by update-ref (a branch rl pushed with -u has an upstream that `branch -d`
    judges by, and follow() leaves that behind), which refuses when the branch moved since; on each remote where the
    branch is, once a kept branch there holds it. Where the target does not hold it, the commits and the runs registered
    on them are listed and the choice is left."""
    if f.tip is None and not any(has for has, _ in f.remotes.values()):
        return []
    if f.contained is False:
        listed = "; ".join(f"{c[:9]} {s[:60]}" for c, s in f.ahead)
        more = f" (+{len(f.all_ahead) - len(f.ahead)} more)" if len(f.all_ahead) > len(f.ahead) else ""
        runs = (f"; runs registered on them: {', '.join(run_ids[:SHOWN])}: the code of those runs would be only a commit "
                "id in the records if the branch goes, and git collects it in time" if run_ids else "")
        return [f"branch {branch} has commit(s) {target_label} does not: {listed}{more}{runs}. Whether to keep it is "
                f"yours: to keep it, tag it (git tag <name> {f.tip[:12] if f.tip else '<commit>'}); to delete it, "
                f"git branch -D {branch}"]
    out = []
    if f.tip and f.contained:
        out.append(f"delete the branch: git update-ref -d refs/heads/{branch} {f.tip} (it deletes only while the branch is "
                   "still at that commit)")
    elif f.tip:
        out.append(f"branch {branch}: git cannot say whether {target_label} holds it: look before deleting")
    for remote, (has, pushed) in f.remotes.items():
        if not has:
            continue
        if pushed:
            out.append(f"and on {remote}: git push {remote} --delete {branch}")
        else:
            out.append(f"and on {remote}: it is not pushed with {target_label} yet: push that first (rl compute sync in its "
                       f"worktree), then git push {remote} --delete {branch}")
    return out


def prunable(project) -> list[Linked]:
    """Worktrees whose directory is gone but git still records (git worktree prune would clear the record)."""
    return [w for w in linked(project) if w.prunable]



def runs_on(tx, tid: str, commits: list[str]) -> list[str]:
    """The runs of a task registered at one of these commits (the code of those runs is that commit)."""
    wanted = set(commits)
    return [r["id"] for r in tx.all("Run", task_id=tid) if r.get("code_commit") in wanted]


def facts_known(project, branch: str, target: str | None) -> Facts | None:
    """facts for a reader under the records' lock (the to-do list): answered already, or asked outside it (gitops.probe);
    None while not asked or when git cannot say."""
    def ask():
        try:
            return facts(project, branch, target)
        except RLError:
            return None
    return gitops.probe(f"branch-facts {branch} {target}", ask)


def extras_known(project, owned: dict[str, str], task: dict | None = None) -> list[Extra] | None:
    """extras for a reader under the lock, as facts_known."""
    def ask():
        try:
            return extras(project, owned, task)
        except RLError:
            return None
    return gitops.probe(f"extras {task['id'] if task else '-'}", ask)


def merged_branches(project) -> list[str]:
    """Local branches other than rl's own names and the mainline that the mainline holds entirely: deleting one loses no
    commit (a branch made by hand and taken in, a subagent's, one a worktree had)."""
    main = gitops.mainline(project)
    names = gitops.git(gitops.top(project), "branch", "--merged", main, "--format=%(refname:short)", check=False).split()
    return [n for n in names if n != main and not n.startswith(("sr/", gitops.CANDIDATES))]
