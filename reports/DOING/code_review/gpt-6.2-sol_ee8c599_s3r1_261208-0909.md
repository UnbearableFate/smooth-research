# Stage 2B branch and worktree cleanup review · round 1 · ee8c599

**Changes requested.** The cleanup instructions can strand a remote or detached commit, remove another checkout, and run past the Stop hook deadline. The findings below cover the diff from `d208b50` to `ee8c599` and use disposable Git repositories.

## 1. High · Remote deletion checks the local branch tip

`facts` checks which remote refs contain the **local** task tip. It checks the remote task ref only for existence. `deletion_lines` then prints an unguarded remote delete. If the remote has advanced, following the command removes its newer history even after a fetch has made the difference visible locally. When the local branch is gone, containment always reads false and the hint calls for a push even if the remote already holds the branch. /home/yu/workspace/smooth-research/src/smooth_research/branches.py:160–176, 201–208.

**Reproduction.** Accept a prep task, push its branch and the route branch to a bare `origin`, then use a second clone of that same repository to commit and push one more change to the task branch. Fetch in the project and run `rl doctor`. It prints `git push origin --delete <task-branch>`. Run it against the bare repository. `git for-each-ref --contains <new-commit>` returns no refs there. In the ordinary equal-tip case, removing the local task branch also made `doctor` ask to push the route that was already pushed.

Compare the remote-tracking task tip with the remote-tracking target tip. Print a lease against the exact task ref and tip examined. When containment is unknown or false, ask the reader to preserve the remote history or recheck after a successful push.

## 2. High · Plain parent worktree removal can erase a nested checkout

`removal_text` says Git refuses to remove a worktree with other worktrees inside it. The inbox still exposes parent removal as the item's command. Git can recursively remove an ignored directory even when it contains a registered linked worktree with its own untracked files. /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1255–1266, 1321–1333 and /home/yu/workspace/smooth-research/src/smooth_research/inbox.py:533–541.

**Reproduction.** Commit `.local/` to the task's `.gitignore`, make a linked worktree under `.local/sub`, and write an untracked file inside it. The parent's `git status --porcelain` is empty. Cancel the task. The hint says Git will refuse while the nested worktree is there. Run the printed `git worktree remove <task-path>` from the main checkout. Git removes both directories and the nested checkout's untracked file, without `--force`.

Use the physical worktree inventory to identify registered paths beneath the parent, including worktrees with their own task or ref. Withhold the parent-removal command from both outputs until the nested worktrees have been moved or cleared.

## 3. High · Worktree removal can leave a detached commit unreachable

The worktree inventory already reads HEAD. The extra-worktree warning uses the branch name alone and drops the merge step when HEAD is detached. The finished-task hint likewise checks the recorded branch and can miss the checkout's actual HEAD. A clean detached worktree can therefore receive a removal command while it is the only thing keeping a commit reachable. /home/yu/workspace/smooth-research/src/smooth_research/branches.py:43–49, 98–99, 123–129 and /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1311–1334.

**Reproduction.** Create a detached linked worktree from a prep task's HEAD, commit once inside it, and pass `rl task test`. The warning prints a removal command with no mention of the unique commit. Run the command and check `git fsck --full --no-reflogs --unreachable`. It lists the commit. The same result occurs when detaching and committing in the prep task's own worktree before `rl task cancel`. The cancellation explains the named task branch's commits while omitting the detached commit that removal strands.

Use the registered checkout's HEAD in both hints. When a retained ref cannot be shown to contain it, name the commit and tell the reader to save or merge it before removal.

## 4. High · Shared route commits make a sibling's worktree look owned by this task

`extras` calls a worktree “this task's” when its branch shares any commit outside mainline with the task. Sibling tasks normally inherit the same route commits. Both cleanup callers reuse this heuristic to label such worktrees as physically nested, then print instructions to merge them into the ended task and remove them. The same instructions use the destination worktree's current HEAD, so a switched checkout receives the merge on its scratch branch. /home/yu/workspace/smooth-research/src/smooth_research/branches.py:82–112, 123–133, /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1321–1333 and /home/yu/workspace/smooth-research/src/smooth_research/inbox.py:533–541.

**Reproduction.** Commit on a route before creating sibling prep tasks A and B. Make a sibling of A's worktree for B's subagent branch and commit a unique file there. Pass A's test. The warning calls B's checkout “this task's”. Cancel A. The hint claims B's checkout is inside A. Following its commands puts B's file in A and removes B's worktree and branch. Separately, switch a task's expected checkout to `scratch`, pass its test, and run its subagent merge command. The scratch ref gains the commit while the task ref stays at its old tip.

Use path ancestry to report nesting. Treat shared history as a clue for display and ask the reader to identify the owner before taking action. Give a task-specific merge command only when its destination is on the intended branch.

## 5. High · Optional cleanup probes can hold up Stop and command handoffs

`facts` calls `gitops.is_ancestor`, which runs Git with no timeout and bypasses the active Git deadline. Stop warms all inbox rules, including cleanup reports it later filters out. The direct cleanup hints for cancellation and acceptance also run before the normal CLI handoff. The inbox scans the whole worktree inventory separately for each finished task eligible for cleanup. /home/yu/workspace/smooth-research/src/smooth_research/branches.py:160–166, 224–242, /home/yu/workspace/smooth-research/src/smooth_research/gitops.py:846–866, /home/yu/workspace/smooth-research/src/smooth_research/hooks.py:139–176 and /home/yu/workspace/smooth-research/src/smooth_research/cli.py:1516–1537.

**Reproduction.** Accept a prep task and leave its worktree intact. Put a Git shim on PATH that sleeps one second only for `merge-base --is-ancestor` and then invokes real Git. Run Stop with a 300 ms internal budget. The optional cleanup probe ran and Stop returned after 1.023 s. In a separate local comparison, `rl inbox --for coordinator` with 12 cancelled prep worktrees launched 180 Git subprocesses, including 12 full worktree listings, and took 306 ms. The same fixture on the base launched zero Git subprocesses and took 23 ms.

Use the existing deadline-aware containment helper, share one worktree listing per command, and keep report-only Git probes out of Stop's handoff lookup. Keep any direct cleanup work bounded and best-effort after a record is written.

## 6. Medium · The local deletion command bypasses Git's checked-out branch protection

`git update-ref -d` compares the branch tip but permits deletion of a branch checked out in another worktree. The hint checks only whether the recorded task worktree path exists and still prints the command when the branch is in use elsewhere. /home/yu/workspace/smooth-research/src/smooth_research/branches.py:194–200 and /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1311–1334.

**Reproduction.** Accept a prep task, remove its original worktree, and attach the task branch at another path to inspect it. Run `rl doctor`. It says the task's worktree is gone and prints `git update-ref -d`. `git branch -d` correctly refuses because the branch is in use. The printed command succeeds. The other checkout's symbolic HEAD now points at a missing ref, and its tracked files show up as staged additions.

Check the branch against the registered checkout inventory. When any live worktree still holds it, name the path and defer the low-level delete command until the branch is free.

## 7. Medium · A worktree pathname can turn a completed cancellation into a CLI error

`linked` uses `gitops.git`'s strict text decoding for raw worktree paths. A valid Linux path containing a non-UTF-8 byte raises `UnicodeDecodeError`, which escapes the `RLError` catches. Cancellation has already been committed by then. The CLI exits before it sends the cancellation and close handoff. /home/yu/workspace/smooth-research/src/smooth_research/branches.py:34–54, /home/yu/workspace/smooth-research/src/smooth_research/gitops.py:45–58 and /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:375–408, 1321–1325.

**Reproduction.** On Linux, add an unrelated detached worktree with `subprocess.run([b"git", b"worktree", b"add", b"--detach", b"legacy-\xff"], check=True)` from the project repo, then cancel a prep task. The base exits zero. The reviewed commit exits one with a traceback from the inventory, though the task record says `cancelled`.

Read `worktree list --porcelain -z` as bytes and decode filesystem paths with `os.fsdecode`. Treat an unreadable inventory as an unavailable hint so the recorded command can still send its handoff.

## 8. Medium · Child branch cleanup stalls after normal route cleanup

An accepted child's `merge_into` remains the historical route ref. After the coordinator accepts and cleans up that route, the child cleanup compares against the vanished ref and gives up. The route cleanup itself permits removing the route before clearing the child branch. /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1220–1232, 1321–1335 and /home/yu/workspace/smooth-research/src/smooth_research/branches.py:160–166, 194–208.

**Reproduction.** Accept a child and leave its branch and worktree. Finalize and deliver the route, accept it as coordinator, then follow the printed route worktree and branch removal commands. `git merge-base --is-ancestor <child-branch> main` succeeds. `rl doctor` still says Git cannot tell whether the deleted route branch holds the child.

Keep the historical acceptance target in the record. For cleanup after that ref is gone, verify directly that the retained mainline tip contains the child branch tip and name mainline as the basis for the advice.

## Validation and verdict

All 127 tests in the six focused repository modules passed. Sixteen temporary Git and CLI probes passed, including the expected failures above. A separate comparison against the base confirmed the cancellation regression and that a missing directory with a prunable registration already blocked a rebuild before the new detached command. The detached rebuild passed in the repository suite after normal worktree removal. With an upstream installed by `push -u` and left behind by acceptance, the printed local compare-and-delete succeeded after removing the checkout. A remote that never had the task branch received no deletion command. Instrumentation observed 91 Git subprocesses across cancellation, inbox, and doctor with none starting under the records' lock.

Ruff's F checks passed for all changed source modules. The changed tests have four import diagnostics across /home/yu/workspace/smooth-research/tests/test_cards.py and /home/yu/workspace/smooth-research/tests/test_leftovers.py.

Keep the advisory model and the inventory outside the records' lock. A shared inventory for a read can supply actual checkout paths and HEADs and eliminate the repeated scans. Add regression tests that execute the printed commands against the relevant refs and worktrees, with priority on the remote tip, detached HEAD, nested checkout, and checked-out branch cases.
