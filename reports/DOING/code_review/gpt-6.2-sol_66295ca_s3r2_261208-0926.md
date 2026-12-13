# Stage 2B branch and worktree cleanup review · point 3, round 2 · 66295ca

**Changes requested.** Sections 3.3–3.6 can advise removing the last ref or checkout that keeps work reachable. Optional cleanup probes also run on the notification path and, in one cancellation path, under the records' lock.

## 1. High · The remote hint can delete a tip it knows is unmerged

The remote comparison now uses the right commit, and the lease protects against changes to that commit after inspection. The negative containment result still prints an executable delete command. The hint offers a fetch as a sufficient step before deletion, and pushing an unchanged local route also leaves a remote-only commit unmerged. The lease accepts precisely the remote tip that was found unmerged. /home/yu/workspace/smooth-research/src/smooth_research/branches.py:224–228 and :258–268.

**Reproduction.** Accept a prep task. Push its branch and route to a bare `origin`. From a second clone, commit and push a change only to the task branch. Fetch from the project and run `rl doctor`. Extract the leased delete command from the line that reports the tip unmerged. Fetch again as the line suggests, then run the command. The server deletes the branch. On the bare server, `git for-each-ref --contains <remote-only-commit>` returns nothing and `git fsck --full --no-reflogs --unreachable` reports the commit.

When containment is false or unknown, report the remote tip and ask the reader to save it or merge it into a retained branch, then rerun the hint. Provide the leased command after positive containment.

## 2. High · The inbox can strand the task worktree's detached commit

The direct hint passes the result of `unsaved_head` to `removal_text`. The inbox still supplies only the recorded branch facts and nested worktrees. Its removal command and note therefore miss the special case that round 2 added to the direct hint. /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1340–1355 and /home/yu/workspace/smooth-research/src/smooth_research/inbox.py:532–541.

**Reproduction.** Dispatch a prep task, detach its worktree, and commit a file there. Cancel it. The cancellation output names the detached commit. Run `rl --json inbox --for coordinator` with the accepting scientist's session closed. The `cleanup-worktree` item omits the detached commit. Run its `cmd` from the primary checkout. `git fsck --full --no-reflogs --unreachable` reports the detached commit.

Use the same checkout HEAD and retention check for both surfaces. When the checkout's HEAD is unique, give the save step ahead of any removal advice.

## 3. High · Removal and deletion advice consult an incomplete worktree inventory

The nesting comparison is now physical, but both callers give it the already filtered list of extras. A nested checkout on an `sr/` branch, a task checkout filtered as owned, or an excluded staged source can still disappear in a parent removal. The branch-holder check has a related omission. It reads `linked()`, which has already discarded the primary checkout, so it can print `update-ref -d` while that checkout holds the branch. /home/yu/workspace/smooth-research/src/smooth_research/branches.py:34–59, :111–138 and :223–255. The nesting callers are /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1340–1355 and /home/yu/workspace/smooth-research/src/smooth_research/inbox.py:533–541.

**Reproduction.** Ignore `.claude/` in Git's local exclude file, then create a linked worktree at `.claude/worktrees/inner` inside a prep task's worktree, on branch `sr/nested`. Write an untracked file in the inner checkout. The parent's status is clean. Cancel the task and check both the cancellation hint and the inbox item. Neither shows the inner path. Run the item's parent-removal command. Git deletes both directories and the untracked file.

**Branch-holder reproduction.** Accept a child into its route, remove its original worktree, then run `git switch <child-branch>` in the primary checkout to inspect it. `rl doctor` prints a local deletion without naming the checkout. `git branch -d <child-branch>` refuses. The printed `git update-ref -d` succeeds, leaves the primary checkout's symbolic HEAD pointing at the missing ref, and makes its tracked files appear as staged additions.

Use the full worktree inventory for path nesting and branch holders. Apply ownership and staged-source filters to the extras report. Keep parent removal out of the actionable instructions while nested paths remain, and ask the reader to switch a checkout that holds the branch before issuing a low-level delete.

## 4. High · Optional cleanup still delays Stop and ordinary handoffs

Stop respects the Git deadline for the new containment call, but it still warms the full inbox before filtering listed reports. A cleanup-only probe can consume the hook's budget. The normal notification path also warms the same reports in `wake_all`, without the direct hint's deadline. `doctor` shares the ref and worktree listings, yet each finished task with a directory still runs `extras()`, including its scan of every unmerged extra branch. /home/yu/workspace/smooth-research/src/smooth_research/hooks.py:139–158, /home/yu/workspace/smooth-research/src/smooth_research/sessions.py:113–119 and :889–898, /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1340–1345 and /home/yu/workspace/smooth-research/src/smooth_research/branches.py:111–129.

**Reproduction.** Leave one cancelled prep worktree and open a coordinator session. Put a Git shim on PATH that logs `for-each-ref`, sleeps 800 ms for that subcommand, and delegates to real Git. With a fresh epoch and a 300 ms internal Stop budget, the hook attempts the cleanup listing and returns `{}` in 306 ms. Start a fresh epoch and call `sessions.wake_all` for the scientist. It attempts the same listing and returns in 842 ms. In a separate fixture with six cancelled worktrees and three unmerged extra branches, one `rl doctor` used one ref listing and one worktree listing, plus seven unmerged-branch queries and 21 extra-branch `rev-list` calls.

Warm only work items and relevant closure notices on handoff paths. Use the shared worktree listing for per-task nesting and leave the unmerged-extras scan to the report that displays it.

## 5. Medium · Cancelling a route can run Git while holding the records' lock

The new cancellation hint reads `cleanup_waits` inside `store.read()`. An accepted child with an open merge check may need a tree comparison. A cold `gitops._fact` calls Git immediately when no deferred scan is active. The new deadline limits these Git calls, but the shared records lock stays held during each one. /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:407–410, :919–931, :1193–1210 and :1324–1336, and /home/yu/workspace/smooth-research/src/smooth_research/gitops.py:668–685.

**Reproduction.** Test a prep task at its own tip, advance its route on a different file, then deliver and accept the child. Acceptance leaves a merge check open. Clear the optional Git facts cache while leaving the records intact. Cancel the route as coordinator. A subprocess trace at `LOCK_HELD > 0` shows four Git calls from `cancel → worktree_hint → cleanup_waits → merge_state → test_state`. Two of the calls read commit trees. The resulting hint asks the coordinator to keep the route for the child's merge check.

Resolve missing check facts with the existing deferred-read mechanism and keep the records lock clear of Git. When the check status is unknown, report the wait.

## 6. Medium · The subagent cleanup hint can send a merge into the wrong branch

The sibling fix only excludes a task tip contained in mainline. A newly dispatched child on a route that already has commits looks as if it authored the route tip. Any sibling subagent descended from that tip is still labeled this task's. The emitted merge command also uses the current HEAD at the expected worktree path, regardless of the branch checked out there. Both cases can make the advertised merge and cleanup succeed while putting the change on the wrong branch. /home/yu/workspace/smooth-research/src/smooth_research/branches.py:95–119 and :141–160.

**Reproduction.** Commit on a route, then dispatch prep tasks A and B from it. Leave A at the inherited route tip. Create a subagent checkout for B alongside A and commit a unique file. Pass A's test. Its warning labels B's checkout this task's. Run the printed merge, worktree removal, and branch deletion from A's checkout. A gains B's file and B's subagent checkout and branch are gone.

**Destination reproduction.** Create a genuine nested subagent checkout for a prep task and commit in it. Switch the parent checkout to a new `scratch` branch at the same tip and pass the test. Run the printed merge and cleanup from that checkout. The `scratch` ref advances to the subagent commit, Git removes the subagent checkout and branch, and the recorded task ref stays at its original tip.

Treat physical nesting as an actionable ownership clue. Leave outside checkouts for the reader to attribute unless there is evidence beyond the inherited route tip. Offer a task-specific merge command when the destination checkout is on the recorded branch.

## Validation

All 216 repository tests in 11 focused modules passed, along with nine disposable Git and CLI reproductions and Ruff's F checks on the changed Python files. The missing-local-route fallback, the moved-tip lease, the detached-extra warning, the ordinary linked-holder notice, and non-UTF-8 cancellation passed their focused tests. The cached ref and worktree listings are shared within a command. Add regressions that execute the remote hint after a fetch finds divergence and exercise inbox cleanup against detached and nested checkouts. A shared physical inventory for these hints would reduce duplicate work and incomplete advice.
