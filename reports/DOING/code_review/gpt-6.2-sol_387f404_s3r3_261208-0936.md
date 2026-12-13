# Stage 2B branch and worktree cleanup review · point 3, round 3 · 387f404

## 1. High · The branch being deleted can count as its own retained branch

`facts()` takes the branch checked out in the primary worktree as the mainline. If a finished route branch is checked out there, cleanup compares the local branch to itself and its remote-tracking branch to itself. The full inventory correctly names the primary worktree and the hint tells the reader to switch it first, but the resulting commands still rely on those self-comparisons. The remote lease verifies the tip of the ref being deleted, so it accepts the exact tip that has no other holder. /home/yu/workspace/smooth-research/src/smooth_research/branches.py:255, :266, :294 and /home/yu/workspace/smooth-research/src/smooth_research/gitops.py:90.

**Reproduction.** Release a hypothesis route, make one commit in its worktree, and push both `main` and the route branch to a bare code remote. Cancel the route and remove its linked worktree while retaining the branch for inspection. Switch the primary checkout to the route branch and run `rl doctor`. It names the primary checkout and says to switch it before running `git update-ref -d`. It also prints a leased remote delete. Switch back to `main` and execute both commands. On the project and the bare remote, `git for-each-ref --contains <commit>` returns no refs and `git fsck --full --no-reflogs --unreachable` reports the route commit.

Require a distinct ref to hold the tip before emitting a deletion command. If the primary checkout is on the branch being inspected, ask the reader to switch back and rerun the check.

## 2. High · The inbox shows the removal command after cutting off the detached-commit warning

The round-two fix puts the commit in the item's note. In the normal text detail view, `rl inbox --item N` reuses the list renderer's 300-character cutoff and then prints the entire removal command. A nested checkout can push the parent warning past that cutoff. With more than five nested worktrees, `extra_lines()` can also omit a detached warning from the full JSON note while the command still removes that checkout. /home/yu/workspace/smooth-research/src/smooth_research/inbox.py:533, :1581, /home/yu/workspace/smooth-research/src/smooth_research/pack.py:1357, :1381 and /home/yu/workspace/smooth-research/src/smooth_research/branches.py:178, :191.

**Reproduction.** Dispatch a prep task, create one clean linked subagent checkout under its ignored `.claude/worktrees/` directory, detach the task's own checkout and commit there, then cancel the task. The cancellation output and the JSON detail name the unique commit. Open the cleanup entry with plain `rl inbox --for coordinator --item N`. Its note ends before the save instruction, but its `next` line removes both worktrees. Execute that line and run `git fsck --full --no-reflogs --unreachable`. It reports the detached commit. In a second fixture, create six nested worktrees and commit only on the sixth detached HEAD. The JSON command removes all six, and even its full note omits the sixth commit. Following that command produces the same unreachable result.

Show the save instructions for every worktree named in the removal command. Keep those instructions outside the shortened list rendering and the limit on how many extras are described.

## 3. High · A cleanup probe timeout makes cancellation print a bare removal command

The direct hint asks for branch facts, nesting, and detached HEAD in one block. A timeout in the first probe resets all three results. The hint then prints `git worktree remove` as if there were no nested worktree or unique detached commit. This bypasses the detached-commit protection even with a single checkout. /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1312, :1342 and :1352.

**Reproduction.** Dispatch a prep task, detach its clean worktree, and make a commit held only by that detached HEAD. Put a Git shim before real Git that sleeps nine seconds only for the `for-each-ref` call with format `%(refname) %(objectname)`. Cancel the task through `rl task cancel`. The branch listing hits the real eight-second guidance deadline. Cancellation succeeds and prints a parent removal command without the detached commit or save step. Execute the printed command from the primary checkout. `git fsck --full --no-reflogs --unreachable` reports the commit.

Produce removal instructions only after the nesting and detached HEAD checks succeed. If the checks time out, say they could not finish and point the reader to `rl doctor` to retry.

## 4. Medium · The inbox starts Git while holding the records lock

The warm-up for `cleanup_waits()` addresses the earlier merge-check path. The new protection against merging into a switched worktree adds a separate lock violation. When the deferred nested inventory becomes available, `cleanup_worktree()` passes it to `extra_lines()` inside the inbox read. The destination check calls `checked_out_branch()` directly, so `git symbolic-ref` runs under the shared records lock and a writer can wait on Git. /home/yu/workspace/smooth-research/src/smooth_research/inbox.py:533, :541, /home/yu/workspace/smooth-research/src/smooth_research/branches.py:183 and /home/yu/workspace/smooth-research/src/smooth_research/gitops.py:187, :785.

**Reproduction.** Dispatch a prep task, leave one linked subagent checkout under its ignored `.claude/worktrees/` directory, and cancel the task. Trace subprocesses with `/home/yu/workspace/smooth-research/tests/gitspy.py` while running `rl --json inbox --for coordinator` in a fresh epoch. The tracer sees `git symbolic-ref --quiet --short HEAD` under the lock. The traced stack runs from `gitops.warm()` through `cleanup_worktree()` and `extra_lines()` to `checked_out_branch()`.

Use the already warmed worktree inventory for the destination branch check, or defer that check with the existing probe mechanism.

## 5. Medium · Delivering the route restores the sibling ownership error

`extras()` treats the current merge target's tip as the tip where the task started. Delivering the route makes it stop taking new merges, so `merge_target()` moves a child's prospective target to mainline. The child's branch can still be exactly at its inherited route commit. Git then reports that the inherited commit is absent from mainline, and the warning labels a sibling's outside worktree as this child's. The destination guard succeeds because the current child worktree is on its recorded branch. /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:70, :1295 and /home/yu/workspace/smooth-research/src/smooth_research/branches.py:102, :112, :124 and :191.

**Reproduction.** Commit once on a route and dispatch prep tasks A and B from it. Leave both task branches at the inherited tip. Create an outside subagent worktree from B and commit a unique file there. A's test initially labels the checkout “elsewhere in the repository.” Deliver the route with `rl task deliver` while both children are active, then test A again. The new warning labels the same checkout “this task's.” Execute its merge and cleanup commands from A. B remains at its old tip, and `git for-each-ref --contains <subagent-commit>` names only A. Cancel the unused A task and follow the printed discard option. Git now reports B's subagent commit as unreachable.

Use physical nesting for a positive ownership label when the original branch point is unavailable. The current merge target is suitable for integration checks, and ownership needs evidence about where the work started.
