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


def worktrees(project) -> list[Linked]:
    """Every worktree of the repository, the main checkout first: one listing per command (gitops' answers are forgotten
    at the next one)."""
    key = f"worktree listing {gitops.top(project)}"
    if key in gitops._answered:
        return gitops._answered[key]
    out = gitops.git(gitops.top(project), "worktree", "list", "--porcelain", check=False)
    found: list[Linked] = []
    for block in out.split("\n\n"):
        cur: Linked | None = None
        for line in block.splitlines():
            word, _, value = line.partition(" ")
            if word == "worktree":
                cur = Linked(Path(value))
            elif cur is None:
                continue
            elif word == "HEAD":
                cur.head = value
            elif word == "branch":
                cur.branch = value.removeprefix("refs/heads/")
            elif word == "prunable":
                cur.prunable = value or "gone"
        if cur is not None:
            found.append(cur)
    gitops._answered[key] = found
    return found


def linked(project) -> list[Linked]:
    """The linked worktrees of the repository (the main checkout is left out)."""
    return worktrees(project)[1:]


@dataclass
class Extra:
    """A worktree or a branch that no task of the records owns."""
    kind: str  # "worktree" or "branch"
    name: str  # the path, or the branch
    branch: str | None = None
    head: str | None = None
    mine: bool = False  # inside the task's own worktree (by path: the only evidence of whose it is)
    merged: bool = False  # (a branch) the mainline holds it already: deleting it loses nothing
    commits: list[str] = field(default_factory=list)
    unsaved: str | None = None  # (a detached worktree) its HEAD, when no branch has that commit: removing it loses it


def _known(project, owned: dict[str, str]) -> set[str]:
    return {str(Path(p).resolve()) for p in owned} | {str(p) for p in owned}


def unsaved_head(project, head: str | None) -> str | None:
    """The commit a detached checkout is at, when no branch has it (what removing that checkout would lose)."""
    if not head:
        return None
    held = gitops.git(gitops.top(project), "branch", "--contains", head, "--format=%(refname:short)", check=False)
    return None if held.strip() else head


def extras(project, owned: dict[str, str], task: dict | None = None) -> list[Extra]:
    """The linked worktrees that are neither a task's (owned: path -> task id, from the records) nor a staged source, and
    the local branches with commits the mainline does not have, other than rl's own names (sr/, sr-accept/). With a task:
    the worktrees inside its own worktree first, marked mine: a clue for the reader, who decides. Where the work began
    is not recorded, so a commit's ancestry says nothing of whose it is (a sibling shares the route's commits, and a
    delivered route moves the merge target): only the path does."""
    root = gitops.top(project)
    main = gitops.mainline(project)
    known = _known(project, owned)
    mine_path = None
    if task is not None:
        try:
            mine_path = gitops.worktree_path(project, task["id"]).resolve()
        except RLError:
            pass
    found: list[Extra] = []
    taken: set[str] = set()
    for w in linked(project):
        if w.prunable or str(w.path.resolve()) in known or str(w.path) in known:
            continue
        if w.branch is None and STAGED.search(w.path.name) and w.path.parent.name == "src":
            continue
        if w.branch and (w.branch.startswith(("sr/", gitops.CANDIDATES))):
            continue
        mine = mine_path is not None and (w.path.resolve() == mine_path or mine_path in w.path.resolve().parents)
        found.append(Extra("worktree", str(w.path), w.branch, w.head, mine,
                           unsaved=unsaved_head(project, w.head) if w.branch is None else None))
        if w.branch:
            taken.add(w.branch)
    names = gitops.git(root, "branch", "--no-merged", main, "--format=%(refname:short)", check=False).split()
    for name in names:
        if name in taken or name == main or name.startswith(("sr/", gitops.CANDIDATES)):
            continue
        commits = gitops.git(root, "rev-list", f"{main}..{name}", check=False).split()
        found.append(Extra("branch", name, name, commits[0] if commits else None, False, commits=commits[:SHOWN]))
    return sorted(found, key=lambda e: (not e.mine, e.kind, e.name))


def nested(project, parent) -> list[Extra]:
    """The worktrees inside a directory, whatever they are (a task's, a staged source, one on an rl branch): git worktree
    remove of the parent would take them along, an ignored directory going with its contents. Marked mine."""
    where = Path(parent).resolve()
    return [Extra("worktree", str(w.path), w.branch, w.head, True,
                  unsaved=unsaved_head(project, w.head) if w.branch is None else None)
            for w in linked(project) if not w.prunable and where in w.path.resolve().parents]


def nested_known(project, parent) -> list[Extra] | None:
    """nested for a reader under the records' lock (probe)."""
    def ask():
        try:
            return nested(project, parent)
        except Exception:  # noqa: BLE001 -- a report-only line is left out, never an error
            return None
    return gitops.probe(f"nested {parent}", ask)


def unsaved_in(project, tid: str) -> str | None:
    """The commit a task's worktree is detached at, when no branch has it. Raises when git cannot say: a failed question
    is not "nothing is lost"."""
    if gitops.checked_out_branch(project, tid) is not None:
        return None
    return unsaved_head(project, gitops.head(project, tid))


def unsaved_known(project, tid: str) -> str | None:
    """unsaved_in for a reader under the records' lock (probe): "" when nothing is unsaved, the commit when one is, None
    while git has not said (not asked, or cut short)."""
    def ask():
        try:
            return unsaved_in(project, tid) or ""
        except Exception:  # noqa: BLE001
            return None
    return gitops.probe(f"unsaved {tid}", ask)


def merge_where(project, task: dict) -> Path | None:
    """Where a merge command of a task goes: its worktree, while its own branch is checked out there (None: another
    branch, a detached HEAD, no worktree, or git cannot say)."""
    try:
        want = task.get("branch") or gitops.branch_name(project, task["id"])
        return gitops.worktree_path(project, task["id"]) if gitops.checked_out_branch(project, task["id"]) == want else None
    except RLError:
        return None


def merge_where_known(project, task: dict) -> Path | None:
    """merge_where for a reader under the records' lock (probe)."""
    return gitops.probe(f"merge-where {task['id']}", lambda: merge_where(project, task))


def extra_lines(project, found: list[Extra], where: Path | None = None, limit: int | None = SHOWN) -> list[str]:
    """What to tell about them: each with the git commands that take it in and clear it (where: the worktree a merge
    command goes to, merge_where; none: no merge command). Only a warning (nothing is refused and no flag is recorded:
    the records and git say what is left). Asks git nothing: a reader under the records' lock may call it."""
    if not found:
        return []
    lines = []
    for e in found[:limit]:
        who = "this task's" if e.mine else "elsewhere in the repository (may belong to another session: your call)"
        if e.kind == "worktree":
            take = f"; merge: git -C {where} merge {e.branch}" if e.branch and where else ""
            clear = f"git worktree remove {e.name}" + (f" && git branch -d {e.branch}" if e.branch and take else "")
            save = (f"; it is detached at {e.unsaved[:12]}, a commit no branch has: save it first (git -C {e.name} "
                    f"branch <name>), or removing the worktree loses it") if e.unsaved else ""
            lines.append(f"worktree {e.name}{f' on {e.branch}' if e.branch else ''} is not a task's — {who}{take}{save}; "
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
    target: str | None = None  # what it was judged against: the recorded route's branch, or the mainline (None)
    fell_back: bool = False  # the recorded route's branch is gone (taken in and deleted): judged against the mainline
    target_tip: str | None = None
    contained: bool | None = None  # the target holds the branch's commit; None: git cannot say
    ahead: list[tuple[str, str]] = field(default_factory=list)  # (commit, subject) the target does not have, at most SHOWN
    all_ahead: list[str] = field(default_factory=list)  # every such commit (for the runs registered on them)
    held_by: Path | None = None  # a worktree that has the branch checked out now
    on_main: bool = False  # the main checkout is on this branch: it is the mainline now, so nothing else holds it
    # remote -> (it has the branch, a kept branch there holds it, the commit it has the branch at): the remote-tracking refs,
    # as of the last push or fetch
    remotes: dict[str, tuple[bool, bool, str | None]] = field(default_factory=dict)


def sync_remotes(project) -> list[str]:
    """The git remotes rl compute sync pushes task branches to: those of the remote resources that fetch code by git."""
    from .project import compute_resources
    found, _ = compute_resources(project.config)
    return sorted({r.git_remote for r in found.values() if r.remote and r.code == "git"})


def refs(project) -> tuple[str, dict[str, str]]:
    """(the mainline's name, every local branch and remote-tracking ref -> its commit): one question per command, for all
    the finished tasks that want to know where a branch is."""
    key = f"refs listing {gitops.top(project)}"
    if key not in gitops._answered:
        out = gitops.git(gitops.top(project), "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads",
                         "refs/remotes", check=False)
        found = {}
        for line in out.splitlines():
            name, _, sha = line.partition(" ")
            found[name] = sha
        gitops._answered[key] = (gitops.mainline(project), found)
    return gitops._answered[key]


def facts(project, branch: str, target: str | None) -> Facts:
    """Ask git about branch against its merge target (a route's branch, or None: the mainline; a route whose branch is
    gone went into the mainline: judged against that) and, for each remote the project pushes to, whether the remote
    has the branch and holds it on the target (as of the last push or fetch). What is judged is the remote's own commit of
    the branch, not the local one: the two may differ."""
    root = gitops.top(project)
    main, known = refs(project)
    effective = target if target and f"refs/heads/{target}" in known else None
    f = Facts(tip=known.get(f"refs/heads/{branch}"), target=effective, fell_back=bool(target) and effective is None,
              target_tip=known.get(f"refs/heads/{effective or main}"), on_main=branch == (effective or main))
    if f.on_main:  # the branch would be judged against itself: nothing here says another ref holds it
        f.held_by = next((w.path for w in worktrees(project) if w.branch == branch and w.path.is_dir()), None)
        return f
    if f.tip and f.target_tip:
        f.contained = gitops.contains(project, f.tip, f.target_tip)  # (within the time a hook has left)
        if f.contained is False:
            log = gitops.git(root, "log", "--format=%H %s", f"{f.target_tip}..{f.tip}", check=False).splitlines()
            f.all_ahead = [x.split(" ", 1)[0] for x in log]
            f.ahead = [(x.split(" ", 1)[0], x.split(" ", 1)[1] if " " in x else "") for x in log[:SHOWN]]
    f.held_by = next((w.path for w in worktrees(project) if w.branch == branch and w.path.is_dir()), None)  # the main one too
    name = effective or main
    for remote in sync_remotes(project):
        there = known.get(f"refs/remotes/{remote}/{branch}")
        holder = known.get(f"refs/remotes/{remote}/{name}")
        f.remotes[remote] = (bool(there), bool(there and holder and gitops.contains(project, there, holder) is True), there)
    return f


def deletion_lines(branch: str, target_label: str, f: Facts, run_ids: list[str] = (), own=None) -> list[str]:
    """How a finished task's branch is deleted, in git's own commands (design 2026-12-08, 3.5): locally only where the
    merge target holds the branch's commit, by update-ref (a branch rl pushed with -u has an upstream that `branch -d`
    judges by, and follow() leaves that behind), which refuses when the branch moved since, and not while another
    worktree (not own: the task's, whose removal comes first) has it checked out; on each remote where the branch is, once
    a kept branch there holds it, by a push that deletes only while the remote still has it where it was seen. Where the
    target does not hold it, the commits and the runs registered on them are listed and the choice is left."""
    if f.on_main:
        return [f"branch {branch} is checked out in the main checkout, so it is the mainline now and no other ref holds it: "
                "switch the main checkout back to the branch you merge into, then ask again (rl doctor); no deletion "
                "command is given until then"]
    if f.tip is None and not any(has for has, _, _ in f.remotes.values()):
        return []
    base = "(its route's branch is gone: judged against the mainline) " if f.fell_back else ""
    if f.contained is False:
        listed = "; ".join(f"{c[:9]} {s[:60]}" for c, s in f.ahead)
        more = f" (+{len(f.all_ahead) - len(f.ahead)} more)" if len(f.all_ahead) > len(f.ahead) else ""
        runs = (f"; runs registered on them: {', '.join(run_ids[:SHOWN])}: the code of those runs would be only a commit "
                "id in the records if the branch goes, and git collects it in time" if run_ids else "")
        return [f"{base}branch {branch} has commit(s) {target_label} does not: {listed}{more}{runs}. Whether to keep it is "
                f"yours: to keep it, tag it (git tag <name> {f.tip[:12] if f.tip else '<commit>'}); to delete it, "
                f"git branch -D {branch}"]
    out = []
    elsewhere = f.held_by and (own is None or Path(f.held_by).resolve() != Path(own).resolve())
    if f.tip and f.contained:
        first = f"{f.held_by} has it checked out: remove or switch that worktree first, then " if elsewhere else ""
        out.append(f"{base}{first}delete the branch: git update-ref -d refs/heads/{branch} {f.tip} (it deletes only while "
                   "the branch is still at that commit)")
    elif f.tip:
        out.append(f"{base}branch {branch}: git cannot say whether {target_label} holds it: look before deleting")
    for remote, (has, pushed, there) in f.remotes.items():
        if not has:
            continue
        lease = f"--force-with-lease=refs/heads/{branch}:{there} " if there else ""
        if pushed:
            out.append(f"and on {remote}: git push {lease}{remote} --delete {branch} (it deletes only while {remote} still "
                       f"has the branch at {(there or '')[:12]}, which its kept branch holds as last fetched)")
        else:  # no command: the tip there is held by no kept branch, and deleting the branch would lose it
            out.append(f"and on {remote}: its {branch} ({(there or '')[:12]}) is not held by {remote}'s {target_label} as "
                       "last fetched, so it is not deleted here: if that commit is yours, push "
                       f"{target_label} (rl compute sync in its worktree) or merge the commit into a branch kept there; "
                       "if it is another's, leave it; then ask again (rl doctor)")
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
        except Exception:  # noqa: BLE001 -- the report-only to-do line is left out, never an error
            return None
    return gitops.probe(f"branch-facts {branch} {target}", ask)


def merged_branches(project) -> list[str]:
    """Local branches other than rl's own names and the mainline that the mainline holds entirely: deleting one loses no
    commit (a branch made by hand and taken in, a subagent's, one a worktree had)."""
    main = gitops.mainline(project)
    names = gitops.git(gitops.top(project), "branch", "--merged", main, "--format=%(refname:short)", check=False).split()
    return [n for n in names if n != main and not n.startswith(("sr/", gitops.CANDIDATES))]
