# Final design recheck at `83e77ce`

**Verdict — request changes.** The revised ownership rule covers both public-delivery crash windows. Exact-commit precedence preserves a known failure on M, and the migration’s revision bump fences a v6 acceptance that has already recorded its candidate. The remaining losses concern project selection, which commits can settle a failed merge, and upgrading work already in progress.

Locations refer to the [reviewed design](../../../design/smooth-research-llm-opt-bugfix-2026-11-30.md). Python paths below are relative to `src/smooth_research/`.

### High — Forwarding intercepts the command that changes the selection, and a read-only call can create it

**Lines 193–205, 209, 228–231, 337.** With executable A selected, §4.2 tells the user to run `/B/bin/rl upgrade --use-this` to select B. Its unconditional forwarding rule execs A before B processes that command. The wrapper sets `SMOOTH_RESEARCH_RL` to its own path, and the running implementation opens the store and performs the upgrade (`plugin/bin/rl:19–28`, `cli.py:390–394`, `store.py:396–418`). Even if A uses the saved origin to write B’s path, **A still performs this invocation’s schema handling**. The promised dist upgrade therefore depends on which build first populated the file.

There is also no read-only exception to the “first rl writes itself” rule. I verified that llm-opt has a schema-6 database and no `research/state/rl`. Under the proposed rule a first `rl --read-only history` changes the project and selects the executable for subsequent writers. The existing read-only contract extends even to avoiding creation of the database lock file (`cli.py:35–49`, `store.py:330–339`).

Handle `upgrade --use-this` and the selecting `start` invocation in the directly invoked wrapper before ordinary forwarding. Run the requested upgrade with that executable. Use the wrapper’s existing package-root resolution for validation as well. Line 198 would reject this repository’s real `plugin/bin/rl` because its Python source lives under the repository’s `src`, one level above `plugin` (`plugin/bin/rl:19–23`, `tests/test_setup.py:15–17`). Test switching from an already selected A to a different B and assert which build performs the migration. Separately, make a read-only call the first invocation and assert the selection file remains absent.

### High — The proposed lookup splits one live project into a selection per worktree

**Line 202.** The algorithm looks for a worktree’s main checkout only if it cannot find `smooth-research.yaml`. In llm-opt that file **is tracked**. I found it in T-0001, T-0024 and T-0030. With `SMOOTH_RESEARCH_PROJECT` unset, the proposed upward search stops at the task checkout. It misses the selection in llm-opt’s main checkout, and the first-use rule can create a second one. The Python handler then opens the main checkout’s research database using whichever build the task checkout selected. A plain terminal in the researcher’s worktree is sufficient to trigger this.

The existing shell resolver already maps a linked checkout to the corresponding directory under its main checkout *before* searching. Python’s `_in_main` also recognizes a configuration found inside a linked checkout. I verified that Python resolves all three worktrees to llm-opt. Reuse the shell lookup in the wrapper and generated PATH link. Extend the existing worktree launcher test with different installed and project builds, a tracked configuration, and no project environment variable. Assert that the project build runs and only the main checkout owns the selection. See `plugin/bin/rl:80–96`, `project.py:660–667,682–706`, and `tests/test_setup.py:144–152`.

### High — Merging a repair branch can credit its earlier test before the merged code has been tested

**Lines 70–75, 258, 314.** Requiring a tested commit to descend from M and be an ancestor of current main excludes an unmerged branch only until it lands. At that point the branch tip satisfies both ancestry checks, even when main advanced independently and the integrated tree differs. A `design-test` for the original task can legitimately name that branch SHA (`runs.py:86–95,118–125`). The new rule would clear the item without the post-merge test required at line 314.

The topology occurs in llm-opt. After T-0004’s merge `95f9f27`, T-0006’s delivery `b40ea4a` descended from it. Main moved from `69b498c` to `92402f3`. The delivery became an ancestor of main, but the integrated tree differed from the delivery in **35 files**. The main reflog records the integrated SHA and has no entry for the delivery. These commits demonstrate the eligibility error independently of which task owned the historical tests. A first-parent walk would also be wrong here because `merge_candidate` makes the delivery parent one and the previous mainline parent two (`gitops.py:184–201,264–270`).

For a later repair, require the original task’s test on a SHA established as a mainline tip, such as the current tip or a recorded landed merge. Keep §1.2’s separate rule for M. In the regression test, assert that the item is **still open immediately after integration**, then test the actual integrated SHA and assert it closes.

### High — Closing active sessions cannot safely fence v6 tests and deliveries during rollout

**Lines 47, 104–109, 228–231, 324, 346–349, 356.** The revision bump stops the old `_advance` and `_conflict` paths after they have recorded M. A v6 `task test` on an **active** task has no such marker. Its Store caches the v6 check, and after the test it checks only the command/design before appending the result (`tasks.py:404–428`, `store.py:396–442`). I exercised those v6 functions with an in-memory transaction that changed to schema 7 during the test and a tracked file that became dirty. They appended a failure to the active task and checked dirtiness only once. This is the false attribution documented for T-0024 in bug 008. Likewise, a v6 prep delivery runs its detached-checkout test while still active. Its later `_still` check accepts the unchanged revision and writes that result and flag after migration (`tasks.py:742–746,765–789`).

The rollout tells the user to close and reopen existing sessions. At inspection Herdr reported the llm-opt coordinator and researchers T-0028 and T-0030 **working**. Normal session close deliberately leaves a working agent alone, and `resume` can reopen a conversation but cannot resume an interrupted tool process (`sessions.py:496–524`, `cli.py:116–137`). Making closure a prerequisite violates principles 3 and 4.

Stage the handover so live sessions can use the selected executable on their next command. Let already-running v6 test and delivery processes finish against v6 before switching their database to v7, or provide a write barrier those existing binaries actually honor. Defer the migration if needed while v6 work continues. Test across the boundary with an active task test and a prep delivery, alongside the existing candidate-marker test. Keep working panes open throughout.

### Medium — A command-line path cannot distinguish observer builds at the same dist location

**Lines 213–220, 338.** The legacy `/proc` lookup can identify llm-opt’s present observer. The new-heartbeat replacement rule still assumes self-exec changes the command line. I inspected PID 2886434. Its argv names the project Python, the bootstrap code, `dist/claude/plugins/smooth-research/src`, and `watch run`. An in-place dist rebuild followed by self-exec produces the same argv, PID and process start time. The dist builder explicitly replaces that same directory (`plugin/bin/rl:187–192`, `scripts/build_plugins.py:168–175`). A path check therefore cannot establish whether a stuck resident still needs replacement or a resident has already switched.

Use the running process’s exported build as well as its project and identity before signalling. I verified that this observer’s `/proc/<pid>/environ` carries both `SMOOTH_RESEARCH_RL` and `SMOOTH_RESEARCH_BUILD`, set by the wrapper at exec. Test a same-path rebuild with the old build still running and again after self-exec but before the next heartbeat. Only the former should be replaced.

The commit changes the design document only. Verification used source traces, read-only llm-opt records and Git history, live process inspection, and the in-memory v6 writer check. No migration or observer replacement was run.
