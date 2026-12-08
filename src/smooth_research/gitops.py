"""Git for task branches and worktrees, design commits, protected scope and the merge on acceptance (design 6.5).

Every task that is claimed gets a branch and a worktree <repository>-worktrees/<the branch without sr/>, made from where
its acceptance will merge it at that moment (design 2026-12-08, 3.2: the branch of the route it is part of, else the
mainline): the branch is sr/<project id>/T-xxxx for a project made after design 12-01 (D2: a second project in the same
repository does not meet the first one's branches and directories), sr/T-xxxx for an older one. Acceptance merges: a
merge commit of the delivered commit and the merge target is made without touching any checkout and the target moves to
it (the mainline: a fast-forward of the main checkout; a route's branch: a fast-forward in the worktree that has it, else
of the ref); the task branch then follows. No test runs at acceptance (llm-opt bugfix design 1.3): the researcher tests
in its own worktree before delivering, and a merge commit nobody tested is flagged for its acceptor to test. Only the
CLI moves a merge target.
"""

from __future__ import annotations

import ast
import contextlib
import contextvars
import json
import os
import posixpath
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .project import Project, linked_worktree, repo_top
from .util import LOCK_HELD, RLError


DEADLINE: contextvars.ContextVar = contextvars.ContextVar("git_deadline", default=None)
REPORTS: contextvars.ContextVar = contextvars.ContextVar("reports_wanted", default=True)


@contextlib.contextmanager
def work_only():
    """The to-do computation inside leaves out what only reports (the cleanup of ended tasks' worktrees and branches):
    a handoff, a hook or a beat of the observer tells work, and must not spend its time, or git's, on a listing."""
    token = REPORTS.set(False)
    try:
        yield
    finally:
        REPORTS.reset(token)


@contextlib.contextmanager
def within(deadline: float | None):
    """git asked inside answers by this time.monotonic() deadline (a hook's budget) or not at all: a probe cut short
    is an unknown, which the next ordinary command asks again."""
    token = DEADLINE.set(deadline)
    try:
        yield
    finally:
        DEADLINE.reset(token)


def git(cwd: Path, *args: str, check: bool = True, timeout: int = 120) -> str:
    deadline = DEADLINE.get()
    if deadline is not None:
        left = deadline - time.monotonic()
        if left <= 0:
            raise RLError("GIT", f"git {' '.join(args)}: not asked, the hook's time is spent")
        timeout = min(timeout, left)
    try:
        out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RLError("GIT", f"git {' '.join(args)}: {exc}") from None
    if check and out.returncode != 0:
        raise RLError("GIT", f"git {' '.join(args)} in {cwd}: {(out.stderr or out.stdout).strip()[-600:]}")
    return out.stdout.strip() if out.returncode == 0 else ""


def _top(project: Project) -> Path:
    """Where the main checkout of the project's repository is, read from the files (no git process)."""
    found = repo_top(project.root)
    if found is None or linked_worktree(project.root):
        raise RLError("INVALID", f"task branches need the project in its own git repository: in {project.root} run "
                                 "`git init`, `git add -A` and `git commit`")
    return found


def top(project: Project) -> Path:
    """The main checkout of the project's repository, which has a commit (asks git)."""
    found = _top(project)
    if not git(found, "rev-parse", "--verify", "--quiet", "HEAD", check=False):
        raise RLError("INVALID", f"{found} has no commit yet: commit the project first (task branches start from it)")
    return found


def mainline(project: Project) -> str:
    """The branch checked out in the main checkout: the mainline."""
    name = git(top(project), "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    if not name:
        raise RLError("INVALID", "the main checkout is on a detached HEAD: check out the mainline branch there")
    return name


def rev(project: Project, ref: str) -> str | None:
    return git(top(project), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False) or None


def branch_prefix(project: Project) -> str:
    """Where the names of this project's task branches begin: its Meta's branch_prefix (sr/<project id>/ for a project
    made after design 12-01), else sr/ (older projects: their names do not change). A store read it already; this
    reads it once when no store has (no lock is held then)."""
    if project.branch_prefix is None:
        from .store import Store
        try:
            with Store(project, "git", read_only=True).read():
                pass
        except RLError:
            project.branch_prefix = "sr/"
    return project.branch_prefix or "sr/"


def branch_name(project: Project, task_id: str) -> str:
    return branch_prefix(project) + task_id


def prefix(project: Project) -> str:
    """The project's directory inside the repository ('' at its top, else 'sub/dir/')."""
    rel = project.root.resolve().relative_to(_top(project).resolve()).as_posix()  # where things are: no git asked
    return "" if rel == "." else rel + "/"


def worktree_path(project: Project, task_id: str) -> Path:
    """<repository>-worktrees/ and the branch's name without its sr/ (the project id's directory, then the task)."""
    return project.worktrees_dir / branch_name(project, task_id).removeprefix("sr/")


def branch_worktree(project: Project, branch: str) -> Path:
    """Where a task branch's worktree is (the branch's name without its sr/), read from the name alone."""
    return project.worktrees_dir / branch.removeprefix("sr/")


def checkout_in(project: Project, task_id: str) -> Path:
    """The project's directory inside a task's worktree (where its sessions work)."""
    return worktree_path(project, task_id) / prefix(project)


def make_worktree(project: Project, task_id: str, start: str | None = None) -> tuple[str, Path]:
    """The task's branch and worktree, made on first use from where its acceptance will merge it (start: the branch of
    the route it is part of, design 2026-12-08, 3.2; none, or a branch that is gone: the mainline), then reused."""
    root, branch = top(project), branch_name(project, task_id)
    path = worktree_path(project, task_id)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        if git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False):
            git(root, "worktree", "add", str(path), branch)
        else:
            from_ = start if start and rev(project, f"refs/heads/{start}") else mainline(project)
            git(root, "worktree", "add", "-b", branch, str(path), from_)
    return branch, path


def target_name(project: Project, target: str | None) -> str:
    """The branch an acceptance merges into: a route's branch (target), else the mainline."""
    return target or mainline(project)


def target_tip(project: Project, target: str | None = None) -> str | None:
    """The commit the merge target is at (the mainline when none), or None when git cannot say or the branch is gone."""
    try:
        return rev(project, f"refs/heads/{target}") if target else rev(project, mainline(project))
    except RLError:
        return None


def checked_out_in(project: Project, branch: str) -> Path | None:
    """The worktree that has the branch checked out (git allows one), or None."""
    out = git(top(project), "worktree", "list", "--porcelain", check=False)
    here = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            here = Path(line[len("worktree "):])
        elif line == f"branch refs/heads/{branch}":
            return here if here and here.is_dir() else None  # (a registration whose directory is gone has nothing checked out)
    return None


def checked_out_known(project: Project, branch: str) -> tuple[Path | None] | None:
    """checked_out_in for a reader under the lock: (the worktree,) or (None,) when none has it; None when git cannot say
    or has not been asked (probe)."""
    return probe(f"checked-out {branch}", lambda: _quietly(lambda: (checked_out_in(project, branch),)))


def checked_out_branch(project: Project, task_id: str) -> str | None:
    """The branch a task's worktree is on now (None: detached, or git cannot say)."""
    out = git(worktree_path(project, task_id), "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    return out or None


def shared_commits(project: Project, commit: str, branch: str, base: str | None = None) -> int:
    """How many commits the base (the mainline when none) lacks that commit and a branch both have: what a delivery
    carries of a branch that is not the mainline's own (a route's work its task started from). Raises when the mainline
    cannot be named."""
    root, main = top(project), base or mainline(project)
    here = set(git(root, "rev-list", f"{main}..{commit}", check=False).split())
    there = set(git(root, "rev-list", f"{main}..refs/heads/{branch}", check=False).split())
    return len(here & there)


def head(project: Project, task_id: str) -> str:
    path = worktree_path(project, task_id)
    if not path.exists():
        raise RLError("INVALID", f"{task_id} has no worktree ({path})")
    return git(path, "rev-parse", "HEAD")


def _changed(path: Path) -> list[str]:
    """The tracked files changed and not committed in the checkout in path (the whole checkout), by name. (git()
    strips its output, which would take the first status line's leading space and a letter of its name.)"""
    deadline = DEADLINE.get()  # a hint's or a hook's time: git status is asked within it too
    left = 120 if deadline is None else min(120, deadline - time.monotonic())
    if left <= 0:
        raise RLError("GIT", f"git status in {path}: not asked, the time is spent")
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=path, capture_output=True,
                             text=True, errors="replace", timeout=left)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RLError("GIT", f"git status in {path}: {exc}") from None
    if out.returncode != 0:
        raise RLError("INTERNAL", f"git status failed in {path}: {out.stderr.strip()[-200:]}")
    return [line[3:] for line in out.stdout.splitlines() if line.strip()]


def dirty(project: Project, task_id: str) -> list[str]:
    """Tracked files changed and not committed in a task's worktree. Untracked files (run outputs not yet kept,
    scratch) do not count: what a review, a test or a run is of is the committed code; outputs a delivery names are
    checked to be in the delivered commit on their own (missing_in_commit)."""
    path = worktree_path(project, task_id)
    return _changed(path)


@dataclass
class SourceState:
    """What a checkout holds against a commit (design 12-01, D5): where HEAD is, the tracked files changed and not
    committed, and the files git neither tracks nor ignores. The one answer a test, a run registration and a staged
    run ask of a checkout."""
    head: str | None
    at_commit: bool  # HEAD is the commit asked about (true when none was asked)
    dirty: list[str]
    untracked: list[str]

    @property
    def clean(self) -> bool:
        return self.at_commit and not self.dirty


def source_state(path: Path, sha: str | None = None) -> SourceState:
    """The state of the checkout in path (the directory of the project in a task worktree, or in the main checkout)
    against sha: tracked changes anywhere in the checkout, and the untracked files git does not ignore anywhere in it
    (a test run in the project's directory may use ../check.sh: the code it could have used without any commit holding
    it is the checkout's, not the directory's). A listing that fails says so as an untracked name: what could not be
    seen proves nothing."""
    head = git(path, "rev-parse", "HEAD", check=False) or None
    dirty = _changed(path)
    listed = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "-z", "--", ":/"], cwd=path,
                            capture_output=True, text=True, errors="replace", timeout=120)  # (names as seen from path)
    if listed.returncode == 0:
        untracked = [x for x in listed.stdout.split("\0") if x]
    else:
        untracked = ["(git could not list the files it does not track)"]
    untracked += _submodule_untracked(path)
    return SourceState(head, sha is None or head == sha, dirty, untracked)


def _submodule_untracked(path: Path) -> list[str]:
    """The files git does not track under the submodules of the checkout, named as seen from path like the others: the
    listing of the project's own checkout stops at a gitlink. A submodule that is checked out lists its own files (and
    those under its own submodules); where none is (a task worktree begins with the folder empty), whatever files are in
    the folder are in no commit. Nothing is run where the checkout has no .gitmodules."""
    top = git(path, "rev-parse", "--show-toplevel", check=False)
    if not top or not (Path(top) / ".gitmodules").is_file():
        return []
    return _under_gitlinks(Path(top), path)


def _under_gitlinks(repo: Path, base: Path) -> list[str]:
    staged = subprocess.run(["git", "ls-files", "--stage", "-z"], cwd=repo, capture_output=True, text=True,
                            errors="replace", timeout=120)
    if staged.returncode != 0:
        return [f"({os.path.relpath(repo, base)}: git could not list its submodules)"]
    found: list[str] = []
    for entry in staged.stdout.split("\0"):  # "<mode> <object> <stage>\t<path>": a submodule's mode is 160000
        if not entry.startswith("160000 ") or "\t" not in entry:
            continue
        folder = repo / entry.split("\t", 1)[1]
        if not folder.is_dir():
            continue
        if (folder / ".git").exists():
            listed = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=folder,
                                    capture_output=True, text=True, errors="replace", timeout=120)
            if listed.returncode != 0:
                found.append(f"({os.path.relpath(folder, base)}: git could not list the files it does not track)")
            else:
                found += [os.path.relpath(folder / x, base) for x in listed.stdout.split("\0") if x]
            found += _under_gitlinks(folder, base)
        else:
            found += [os.path.relpath(os.path.join(here, name), base) for here, dirs, names in os.walk(folder)
                      for name in [*names, *(d for d in dirs if os.path.islink(os.path.join(here, d)))]]  # (a link too)
    return found


def untracked_text(names: list[str], most: int = 5) -> str:
    return ", ".join(names[:most]) + (f" … ({len(names)} files)" if len(names) > most else "")


def show(project: Project, commit: str, path: str) -> str | None:
    """A file of the project (path relative to the project) at a commit, or None when it is not there. Read as
    bytes: a binary file (a protected checkpoint, an image) does not stop the reader; bytes that are not UTF-8 come
    back as surrogate escapes."""
    try:
        out = subprocess.run(["git", "show", f"{commit}:{prefix(project)}{path}"], cwd=top(project),
                             capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    try:
        return out.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return out.stdout.decode("utf-8", errors="surrogateescape")


def exists(project: Project, commit: str) -> bool:
    return rev(project, commit) is not None


def changed_paths(project: Project, base: str, tip: str) -> list[str]:
    """Paths (relative to the repository) that differ between two commits."""
    out = git(top(project), "diff", "--name-only", base, tip)
    return [p for p in out.splitlines() if p]


def symbol_source(text: str, symbol: str) -> str | None:
    """The source of a top-level or dotted (Class.method) symbol in Python text, or None when absent."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    body = tree.body
    node = None
    for part in symbol.split("."):
        node = next((n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                     and n.name == part), None)
        if node is None:
            assign = next((n for n in body if isinstance(n, (ast.Assign, ast.AnnAssign)) and any(
                isinstance(t, ast.Name) and t.id == part for t in (n.targets if isinstance(n, ast.Assign)
                                                                   else [n.target]))), None)
            return ast.get_source_segment(text, assign) if assign is not None else None
        body = getattr(node, "body", [])
    return ast.get_source_segment(text, node) if node is not None else None


def protected_unit(project: Project, commit: str, unit: str) -> str | None:
    """What a protected unit (path or path::symbol) holds at a commit; None when absent."""
    path, _, symbol = unit.partition("::")
    text = show(project, commit, path)
    if text is None or not symbol:
        return text
    return symbol_source(text, symbol) if path.endswith(".py") else text


def protected_changes(project: Project, base: str, tip: str, units: list[str]) -> list[str]:
    """The protected units that differ between two commits."""
    if base == tip:
        return []
    return [u for u in units if protected_unit(project, base, u) != protected_unit(project, tip, u)]


def diffstat(project: Project, base: str, tip: str, unit: str) -> str:
    path = unit.partition("::")[0]
    out = git(top(project), "diff", "--numstat", base, tip, "--", prefix(project) + path, check=False)
    added = removed = 0
    for line in out.splitlines():
        a, r, _ = (line.split("\t") + ["", ""])[:3]
        added += int(a) if a.isdigit() else 0
        removed += int(r) if r.isdigit() else 0
    return f"+{added} −{removed}"


def commits_after(project: Project, base: str, tip: str) -> int:
    out = git(top(project), "rev-list", "--count", f"{base}..{tip}", check=False)
    return int(out or 0)


def commits_after_known(project: Project, base: str, delivered: str | None, branch: str | None) -> int | None:
    """Count to the delivery, or resolve the task's branch and count in one probe outside the records lock."""
    def ask():
        tip = delivered or (rev(project, f"refs/heads/{branch}") if branch else None)
        if tip is None:
            return None
        out = git(top(project), "rev-list", "--count", f"{base}..{tip}", check=False)
        return int(out) if out.isdecimal() else None

    return probe(f"commits-after {base} {delivered or ''} {branch or ''}", lambda: _quietly(ask))


def merge_candidate(project: Project, task_id: str, delivered: str,
                    target: str | None = None) -> tuple[str | None, list[str], bool]:
    """The commit an acceptance tests and moves its merge target to (the mainline, or the branch of the route the task is
    part of), made from the delivered commit itself (never from whatever the task branch holds now) without touching
    any checkout: a merge commit of the delivery (first parent) and the target. (commit, [], contained) or (None,
    conflicting files, False). A target that already holds the delivery is its own candidate (contained: decided here,
    from the one reading of the target)."""
    root = top(project)
    main = target_tip(project, target)
    if not main:
        raise RLError("INVALID", f"{target} is not a branch of this repository any more: the acceptance has no target to merge into")
    if is_ancestor(project, delivered, main):
        return main, [], True
    out = subprocess.run(["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", delivered, main],
                         cwd=root, capture_output=True, text=True, timeout=120)
    lines = out.stdout.splitlines()
    if out.returncode == 1 and lines and FULL.match(lines[0].strip()):  # conflicts: the merged tree's name, then the files
        return None, [x for x in lines[1:] if x.strip()][:20] or [(out.stderr or out.stdout).strip()[-300:]], False
    if out.returncode != 0:  # git could not make the merge at all (exit 1 too, with no tree: an object it cannot merge)
        raise RLError("INVALID", f"git could not compute the merge of {delivered[:12]} and {main[:12]} (exit "
                                 f"{out.returncode}): {(out.stderr or out.stdout).strip()[-300:]}")
    tree = lines[0].strip()
    commit = git(root, "commit-tree", tree, "-p", delivered, "-p", main, "-m",
                 f"Merge {target_name(project, target)} into {branch_name(project, task_id)} for acceptance of {task_id}")
    return commit, [], False


CANDIDATES = "sr-accept/"


def _tag(project: Project) -> str:
    """This project's part of the candidate branch names: another project in the same repository keeps its own."""
    import hashlib
    return hashlib.blake2b(str(project.root.resolve()).encode(), digest_size=4).hexdigest()


def candidate_prefix(project: Project) -> str:
    return f"{CANDIDATES}{_tag(project)}/"


def candidate_branch(project: Project, task_id: str) -> str:
    return candidate_prefix(project) + task_id


def candidate_refs(project: Project) -> dict[str, str]:
    """task id -> commit of this project's candidate branches."""
    out = git(top(project), "for-each-ref", "--format=%(refname:short) %(objectname)",
              f"refs/heads/{candidate_prefix(project)}", check=False)
    return {name[len(candidate_prefix(project)):]: sha for name, sha in (line.split() for line in out.splitlines())}


def set_candidates(project: Project, wanted: dict[str, str]) -> None:
    """Make this project's candidate branches exactly wanted (task id -> the candidate of an older merge-test job
    still out: a remote job fetches its candidate through it, compute sync pushes these branches; acceptance makes
    no new ones). The caller holds the records' write lock and derives wanted from them, so the branches follow the
    records, never a stale process. A branch that cannot be set or removed raises (nothing is pushed then)."""
    root = top(project)
    have = candidate_refs(project)
    for tid, commit in wanted.items():
        if have.get(tid) != commit:
            git(root, "update-ref", f"refs/heads/{candidate_branch(project, tid)}", commit)
    for tid in set(have) - set(wanted):
        git(root, "update-ref", "-d", f"refs/heads/{candidate_branch(project, tid)}", have[tid])


def follow(project: Project, task_id: str, delivered: str, commit: str) -> None:
    """After acceptance, bring the task branch to the merge commit when its worktree still stands at the
    delivery (best effort: a branch that moved on is left as it is)."""
    path = worktree_path(project, task_id)
    if path.exists() and git(path, "rev-parse", "HEAD", check=False) == delivered and not dirty(project, task_id):
        git(path, "merge", "--ff-only", commit, check=False)


def move_mainline(project: Project, commit: str) -> tuple[str, str] | None:
    """Fast-forward the mainline (in the main checkout) to commit. None when it moved; else (kind, why): kind is
    "moved" (the mainline went on since the commit was made: nothing is wrong with the commit, it is made again
    from the mainline as it is), "checkout" (the index, a file in the way or a permission: the main checkout is
    where to look) or "other"."""
    root = top(project)
    out = subprocess.run(["git", "merge", "--ff-only", commit], cwd=root, capture_output=True, text=True, timeout=120)
    if out.returncode == 0:
        return None
    why = (out.stderr or out.stdout).strip()[-400:]
    tip = rev(project, mainline(project))
    if tip and tip != commit and not is_ancestor(project, tip, commit):
        return "moved", f"the mainline is at {tip[:12]} now, not the commit this merge was made on: {why}"
    low = why.lower()
    if any(x in low for x in ("local changes", "would be overwritten", "index.lock", "permission denied", "read-only",
                              "unable to create", "unable to write", "untracked working tree")):
        return "checkout", f"the main checkout refused it (index, files or permissions): {why}"
    return "other", why


def move_target(project: Project, commit: str, target: str | None = None) -> tuple[str, str] | None:
    """Fast-forward the merge target to commit: the mainline in the main checkout (move_mainline), or a route's branch, in
    the worktree that has it checked out (the scientist's: its code is there at once), else by moving the ref. None when
    it moved; else (kind, why) as move_mainline says, "checkout" naming the worktree that refused. The target must be
    where the merge commit was made from: a branch that went on since is "moved" (the caller makes the merge again), and
    a ref is only moved from the tip that was just seen to be before the commit."""
    if target is None:
        return move_mainline(project, commit)
    now = target_tip(project, target)
    if not now:
        return "other", f"{target} is not a branch of this repository any more"
    if now == commit:
        return None
    if not is_ancestor(project, now, commit):
        return "moved", f"{target} is at {now[:12]} now, not the commit this merge was made on"
    here = checked_out_in(project, target)
    if here is None:
        out = subprocess.run(["git", "update-ref", f"refs/heads/{target}", commit, now], cwd=top(project),
                             capture_output=True, text=True, timeout=120)
    else:
        out = subprocess.run(["git", "merge", "--ff-only", "--no-overwrite-ignore", commit], cwd=here,  # (ignored output stays)
                             capture_output=True, text=True, timeout=120)
    if out.returncode == 0:
        after = target_tip(project, target)
        if after and is_ancestor(project, commit, after):  # (a hook may have gone on from it)
            return None
        return "other", (f"{here} was not on {target} when the merge ran: its branch is where it was" if here else
                         f"{target} is not at {commit[:12]} after the move")
    why = (out.stderr or out.stdout).strip()[-400:]
    again = target_tip(project, target)
    if again and again != commit and not is_ancestor(project, again, commit):
        return "moved", f"{target} is at {again[:12]} now, not the commit this merge was made on: {why}"
    if here is not None:
        return "checkout", (f"{target} is checked out in {here}, which refused the merge (uncommitted changes in the way, or "
                            f"files or permissions): {why}")
    return "other", why


def own_paths(project: Project, head: str, merged: list[tuple[str, str]], other: str | None) -> list[str]:
    """The paths the commits of a branch's own owner changed on it: its commits that are no merge and not on `other` (the
    mainline), leaving out the commits of the tasks accepted into it (merged: each one's (delivery, target) parents of
    its merge commit, so the owner's earlier commits that the task started from stay). Nothing here asks what a merge
    commit's conflict resolution changed (design 2026-12-08, 3.2)."""
    root = top(project)

    def listed(*spec: str) -> list[str]:
        out = git(root, "log", "--no-merges", "--format=%H", *spec, check=False)
        return [x for x in out.split() if x]

    mine = listed(head, *([f"^{other}"] if other else []))
    taken = {c for delivery, before in merged for c in listed(delivery, f"^{before}")}
    paths: list[str] = []
    for commit in mine:
        if commit in taken:
            continue
        out = subprocess.run(["git", "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "-z", commit], cwd=root,
                             capture_output=True, text=True, errors="replace", timeout=60)
        paths += [x for x in out.stdout.split("\0") if x]
    return list(dict.fromkeys(paths))


def only_under(project: Project, base: str, tip: str, allowed: str) -> list[str]:
    """Paths changed between base and tip outside the project-relative directory allowed."""
    want = prefix(project) + allowed.rstrip("/") + "/"
    return [p for p in changed_paths(project, base, tip) if not p.startswith(want)]


def output_path(path: str, root: Path | None = None) -> str | None:
    """The project-relative path an output is saved and checked by (design 12-01, D1b): written plainly (./a//b/ is a/b,
    a/x/../b is a/b), so the name the delivery keeps is the name that opens; None when it is none (empty, absolute,
    outside the project). With root, the directory the path is relative to, a `..` that follows a link is taken as
    the system takes it: results/latest/../m.csv is where results/latest leads, then up, not results/m.csv."""
    norm = posixpath.normpath(path) if path.strip() else ""
    if not norm or norm in (".", "..") or norm.startswith(("/", "../")):
        return None
    if root is not None and ".." in path.split("/"):
        here = root.resolve()
        cur, parts = here, [x for x in path.split("/") if x not in ("", ".")]
        for i, part in enumerate(parts):
            if part == "..":
                cur = cur.parent
                continue
            cur = cur / part
            if i < len(parts) - 1 and cur.is_symlink():  # a link inside the path is followed; the last name stays itself
                cur = cur.resolve()
        try:
            rel = cur.relative_to(here).as_posix()
        except ValueError:
            return None
        return None if rel in ("", ".") else rel
    return norm


def missing_in_commit(project: Project, commit: str, paths: list[str]) -> list[str]:
    """Of the project-relative paths, those the tree of the commit does not hold (design 12-01, D1b). What a delivery
    records is a commit: the worktree a moment later may hold another one. git ls-tree exits 0 for a path that is
    not there, and a pathspec such as :(top)README.md names another file than it says, so each path is asked
    literally and has to come back under its own name."""
    root, base = top(project), prefix(project)
    bad = []
    for path in paths:
        norm = output_path(path)
        if norm is None:
            bad.append(path)
            continue
        full = base + norm
        out = subprocess.run(["git", "--literal-pathspecs", "ls-tree", "-z", "--name-only", commit, "--", full],
                             cwd=root, capture_output=True, text=True, timeout=60)
        if out.returncode != 0 or out.stdout.split("\0")[:-1] != [full]:
            bad.append(path)
    return bad


def commit_paths(project: Project, paths: list[str], message: str) -> str:
    """Commit files of the main checkout on the mainline (the coordinator's explanations and glossary, 7.7)."""
    root = top(project)
    rels = [str((project.root / p).resolve().relative_to(root.resolve())) for p in paths]
    git(root, "add", "--", *rels)
    if not git(root, "diff", "--cached", "--name-only", "--", *rels):
        return git(root, "rev-parse", "HEAD")
    git(root, "commit", "-m", message, "--", *rels)
    return git(root, "rev-parse", "HEAD")


# -- facts that never change for the commits they name (design 2026-11-30 bugfix 010-012, 2.2) ------------------
# Whether one commit holds another and which tree a commit records cannot change for full commit ids: they are kept
# in research/state/git-facts.json, so a reader under the store lock asks git once per pair, ever. warm(store) runs
# the to-do rules once with git deferred, then asks git for what they needed outside the lock.

FULL = __import__("re").compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
_DEFER: contextvars.ContextVar = contextvars.ContextVar("git_defer", default=None)
_known: dict[str, dict] = {}  # facts file path -> {key: value}: what stays true however history changes
_answered: dict[str, object] = {}  # key -> this command's answer, a False or an unknown (None) too
PERSIST = {"on": True}  # off for rl --read-only: it writes no file, the cache neither
EPOCH = [0]  # what a command (or one beat of the observer) has learnt of what moves belongs to one epoch
UNASKED = [0]  # how often a fact or probe was answered "not asked yet": a computation that moved it is not complete


def new_epoch() -> None:
    """A new command, or a new beat of the observer: what may have changed since is learnt again (the answers of
    probes and unknowns of the last epoch, and the to-do computations built on them: inbox.all_items)."""
    _answered.clear()
    EPOCH[0] += 1


def _facts_path(project: Project) -> Path:
    return project.state_dir / "git-facts.json"


def _facts(project: Project) -> dict:
    path = str(_facts_path(project))
    if path not in _known:
        _known[path] = _read_facts(Path(path))
    return _known[path]


def _read_facts(path: Path) -> dict:
    """The kept facts that are lasting (a file written by 0.7.0 kept negative answers too: they are left out)."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in found.items() if _lasting(k, v)} if isinstance(found, dict) else {}


def _lasting(key: str, value) -> bool:
    """A tree is the commit's for good; that a commit holds another stays so. That it does not, or that git cannot
    say, may change (a shallow clone deepened, a fetch): those are kept for this command only. What a probe answers
    (where a branch is, whether a worktree has changes) moves: never kept."""
    return value is not None and not key.startswith("probe ") and (key.startswith("tree ") or value is True)


def _keep(project: Project, key: str, value) -> None:
    _answered[key] = value
    if not _lasting(key, value) or not PERSIST["on"]:
        return
    facts = _facts(project)
    facts[key] = value
    # another process may have kept facts since this one read the file
    facts.update({k: v for k, v in _read_facts(_facts_path(project)).items() if k not in facts})
    try:
        from .util import atomic_write
        atomic_write(_facts_path(project), json.dumps(facts, sort_keys=True).encode())
    except OSError:
        pass  # a cache: the next reader asks git again


def _fact(project: Project, key: str, operands: tuple[str, ...], ask):
    """A fact about full commit ids: kept, or answered already in this command, else deferred (in warm's passes),
    else asked of git. Anything else (a short id, a ref) is asked of git each time."""
    if not all(FULL.match(o or "") for o in operands):
        return ask()
    facts = _facts(project)
    if key in facts:
        return facts[key]
    if key in _answered:
        return _answered[key]
    deferred = _DEFER.get()
    if deferred is not None:
        deferred[key] = ask
        UNASKED[0] += 1
        return None
    value = ask()
    _keep(project, key, value)
    return value


def probe(key: str, ask, unknown=None):
    """git's answer to a question about something that moves (a branch's tip, the mainline, a worktree's head or
    changes) for the readers that compute the to-do list under the records' lock (design 2026-12-01, A4): answered
    already in this command, or deferred while warm runs the rules (asked after, outside the lock), or, under the lock
    with nothing asked yet, unknown. Nothing under the lock starts git: a reader that waits for it holds every writer up
    for as long as git takes. Outside any lock (a command that is not a reader of the rules) it asks at once."""
    key = f"probe {key}"
    if key in _answered:
        return _answered[key]
    deferred = _DEFER.get()
    if deferred is not None:
        deferred[key] = ask
        UNASKED[0] += 1
        return unknown
    if LOCK_HELD.get():
        UNASKED[0] += 1
        return unknown
    value = _answered[key] = ask()
    return value


def holds_known(project: Project, commit: str, ref: str) -> bool | None:
    """Whether a branch or ref that moves (a task's branch) has a commit: asked in one question, so the reader under
    the lock needs one round of asking, not a round for where the branch is and another for what it holds (probe);
    None when git cannot say or has not been asked."""
    return probe(f"holds {ref} {commit}", lambda: contains(project, commit, ref))


def mainline_known(project: Project, target: str | None = None) -> tuple[str, list[str]] | None:
    """The commit the merge target (the mainline, or a route's branch) is at and the submodule paths it records, asked as
    one question (probe); None when git cannot say or has not been asked."""
    def ask():
        tip = target_tip(project, target)
        return (tip, gitlinks(project, tip)) if tip else None
    return probe(f"mainline {target}" if target else "mainline", ask)


def head_known(project: Project, task_id: str) -> str | None:
    """head for a reader under the lock: None when the task has no worktree or git cannot say (probe)."""
    return probe(f"head {task_id}", lambda: _quietly(lambda: head(project, task_id)))


def dirty_known(project: Project, task_id: str) -> list[str] | None:
    """dirty for a reader under the lock: None when git cannot say (probe)."""
    return probe(f"dirty {task_id}", lambda: _quietly(lambda: dirty(project, task_id)))


def rev_known(project: Project, ref: str) -> str | None:
    """The commit a name that is not a full id stands for (a short id an older flag's text carries, a branch), for a
    reader under the lock: None when git cannot say or has not been asked (probe: asked while warm runs the rules,
    outside the lock)."""
    return probe(f"rev {ref}", lambda: _quietly(lambda: rev(project, ref)))


def parents_of(project: Project, commit: str) -> list[str] | None:
    """The parents of a commit (it never changes): None when git cannot say or has not been asked."""
    def ask():
        try:
            return git(top(project), "rev-list", "--parents", "-n", "1", commit, check=False).split()[1:]
        except RLError:
            return None
    return _fact(project, f"parents {commit}", (commit,), ask)


def _quietly(ask):
    try:
        return ask()
    except RLError:
        return None


def warm(store, passes: int = 3, deadline: float | None = None, scan=None) -> None:
    """Before a reader that computes the to-do list (rl status, rl inbox, rl pack, the observer's beat, the page, the
    hooks, a handover): compute it with the git facts it lacks deferred, then ask git for those outside the store
    lock, so the real read finds them answered (an unknown too: it is not asked again under the lock). A fact can
    lead to the next one (a commit's tree before the trees of the results to compare with it): at most `passes`
    rounds. What may have changed is learnt again once per epoch (new_epoch: each command, each beat of the
    observer); the last complete computation is kept for the epoch (inbox.all_items), so a second warm-up, or the
    reader that follows, costs one look at the version of the records. deadline (time.monotonic): a hook's, after
    which it stops warming. A reader can supply its own scan instead of computing the entire inbox."""
    from . import inbox
    for _ in range(passes):
        left = None if deadline is None else deadline - time.monotonic()
        if left is not None and left <= 0:
            return
        wanted: dict[str, object] = {}
        token = _DEFER.set(wanted)
        try:
            with store.read(timeout=left) as tx:
                if scan is None:
                    inbox.all_items(tx, store.project.config)
                else:
                    scan(tx)
        except Exception:  # noqa: BLE001 -- a warm-up never fails the command
            return
        finally:
            _DEFER.reset(token)
        if not wanted:
            return
        for key, ask in wanted.items():
            if deadline is not None and time.monotonic() >= deadline:
                return  # what is left is asked under the lock by the reader itself, or by the next command
            try:
                value = ask()
            except Exception:  # noqa: BLE001
                value = None
            _keep(store.project, key, value)


def tree_of(project: Project, commit: str) -> str | None:
    """The tree a commit records, or None when git cannot say (no repository, a commit it does not have)."""
    def ask():
        try:
            return git(top(project), "rev-parse", "--verify", "--quiet", f"{commit}^{{tree}}", check=False) or None
        except RLError:
            return None
    return _fact(project, f"tree {commit}", (commit,), ask)


def mainline_tip(project: Project) -> str | None:
    """The commit the mainline is at, or None when git cannot say."""
    try:
        return rev(project, mainline(project))
    except RLError:
        return None


def gitlinks(project: Project, commit: str) -> list[str]:
    """The submodule paths (gitlinks) a commit records, relative to the repository."""
    try:
        out = git(top(project), "ls-tree", "-r", "--full-tree", commit, check=False)
    except RLError:
        return []
    return [line.split("\t", 1)[1] for line in out.splitlines() if line.startswith("160000 ")]


def uninitialized_submodules(project: Project, task_id: str) -> list[str]:
    """The submodules of a task's worktree that are not initialized there (git submodule status marks them '-').
    Local only: nothing is fetched, so it may run anywhere, and it is called outside the records' write lock."""
    path = worktree_path(project, task_id)
    if not path.is_dir() or not (path / ".gitmodules").exists():
        return []
    try:
        out = git(path, "submodule", "status", "--recursive", check=False, timeout=30)
    except RLError:
        return []
    return [line[1:].split()[1] for line in out.splitlines() if line.startswith("-") and len(line[1:].split()) > 1]


def submodule_hint(project: Project, task_id: str) -> str | None:
    """The next step for a worktree whose submodules are not initialized (llm-opt bugfix design 1.3), or None."""
    missing = uninitialized_submodules(project, task_id)
    if not missing:
        return None
    return (f"{task_id}'s worktree has submodules not initialized ({', '.join(missing[:4])}): git -C "
            f"{worktree_path(project, task_id)} submodule update --init --recursive")


def is_ancestor(project: Project, commit: str, tip: str) -> bool:
    out = subprocess.run(["git", "merge-base", "--is-ancestor", commit, tip], cwd=top(project), capture_output=True)
    return out.returncode == 0


def contains(project: Project, commit: str, tip: str) -> bool | None:
    """Whether tip has commit: None when git cannot say (no repository, a ref or commit it does not have, as in a
    project restored elsewhere), so a reader that only advises says nothing rather than something false."""
    def ask():
        try:
            where = top(project)  # (git too: before the time left for the probe itself is taken)
            deadline = DEADLINE.get()
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                return None  # a hook's time is spent: unknown, asked again by the next command
            out = subprocess.run(["git", "merge-base", "--is-ancestor", commit, tip], cwd=where,
                                 capture_output=True, check=False, timeout=left)
        except (RLError, OSError, subprocess.SubprocessError):
            return None
        return {0: True, 1: False}.get(out.returncode)
    return _fact(project, f"contains {tip} {commit}", (commit, tip), ask)
