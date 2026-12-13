# Artifact cleanup review · point 4, round 3 · 55f29a0

**Changes requested.** The printed cleanup can delete a file from the caller's checkout. The stage-removal guidance can remove a shared stage while an attempt still owes cleanup.

## 1. High · A manifest heredoc can move a deletion into the caller's shell

The round-two formatting change preserves the manifest's column-one lines. The shared-filesystem and SSH wrappers still use a fixed outer delimiter, `SR_EOF`. An identical line inside the manifest closes the outer heredoc early. The remaining cleanup runs in the caller's shell, outside the wrapper's exports and guarded `cd`. /home/yu/workspace/smooth-research/src/smooth_research/compute.py:398 and /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:142.

**Reproduction.** Dispatch the toy experiment with this cleanup. Register it on the shared resource from `test_staging.configure()`, stage and finish it, then import the result.

```yaml
cleanup: |
  cat >"$SR_RUN_DIR/body" <<'SR_EOF'
  one
  SR_EOF
  rm -f ../.cleanup-cache
```

Put a marker named `.cleanup-cache` in the stage's parent directory and another in the parent of a separate caller directory. From that caller directory, paste the complete block from the opening `sh -s` through the final `SR_EOF`, with the printed whitespace. The caller's marker was deleted and the stage's marker survived. The final delimiter ran as a command and the shell exited 127 with `SR_EOF: not found`.

Choose an outer delimiter absent from the body. Add a shell test that pastes the complete block and checks both directories.

## 2. High · Shared-filesystem aliases offer the same stage for early removal

The general listing and the automatic hint group attempts by connection, server, host and path. With `connect: local`, the host label has no effect on either script. Two resources with different labels can therefore share one physical stage and be evaluated separately. The targeted round-two fix finds both by path, but the automatic hint and the general listing still offer removal while the second attempt owes cleanup. Conversely, the targeted path groups identical paths on distinct SSH hosts and can report debt for an unrelated stage. /home/yu/workspace/smooth-research/src/smooth_research/compute.py:398, 1253, 1342, 1378, and 1432.

**Reproduction.** Dispatch with `test_cleanups.CLEAN` and register one attempt on each of these resources at the same commit.

```yaml
compute:
  resources:
    shared:
      kind: remote
      connect: local
      host: login-a
      jobs: mcp:pbs
      workspace: /tmp/sr-review-workspace
    other:
      kind: remote
      connect: local
      host: login-b
      jobs: mcp:pbs
      workspace: /tmp/sr-review-workspace
```

Execute the printed stage blocks and let both job wrappers finish, dropping their claims. Import both results, then run and record only the first cleanup. `rl compute steps --cleanup` printed `1 removable` and reported the **same path** in use by the second attempt with unrecorded cleanup. The first cleanup record also printed a removal script. Pasting that script removed the stage. The second attempt's pasted cleanup then exited 1 at `cd`. The targeted command did name the second attempt. With separate SSH hosts configured at the same absolute workspace, the targeted command also named the second attempt even though its cleanup was printed for the other host.

Use one stage key for all three paths. For `connect: local`, group by path on the shared filesystem. For SSH and pi-env-mcp, include the recorded host and transport.

## 3. Medium · Runs created by d43774d lose their saved policy and cannot be retried unchanged

Round two stored the policy in `spec.design.cleanup`. The new reader skips that saved policy when `Run.cleanup` is absent, and retry comparison still includes the old key. An already registered format-13 run can lose its cleanup, retention and release guidance on redispatch even though its policy is in the project records. /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:25 and /home/yu/workspace/smooth-research/src/smooth_research/runs.py:121, 169, and 302.

**Reproduction.** Dispatch with `test_cleanups.CLEAN`. Use the CLI at d43774d to register an evidence attempt on a shared resource. Finish it, run and record the command cleanup, and retry it with the same arm, seed, config and commit, a new request ID and `--run RUN-0001`. The d43774d CLI accepted that retry. The same retry with another fresh request ID at 55f29a0 returned `error[CONFLICT]: the spec differs from RUN-0001's`. Finish the retry and leave its cleanup unrecorded. Revise the manifest and redispatch. The stage listing switched from reporting the retry's debt to offering removal, and its pasted script removed the stage. `rl run cleanup ATT-0001-1 --release` reported that the design had no cleanup, despite the stored release and keep text.

Read the saved policy from `spec.design.cleanup` when it is present and `Run.cleanup` is absent. Exclude the former policy field from retry comparison while preserving the stored spec digest.

## 4. Medium · Placed local attempts can get a cleanup for the wrong checkout

A local placement captures the registration checkout. The run can use a different checkout of its recorded commit, and normal acceptance can remove a task checkout before the route asks for release. Both cleanup calls use the stored path unconditionally. /home/yu/workspace/smooth-research/src/smooth_research/compute.py:185 and 372, /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:118 and 147, and /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1275.

**Reproduction.** Dispatch with `cleanup: rm -f .cleanup-cache`. Register on a local resource from main while the registered commit is the task worktree's HEAD. `rl compute steps --attempt ATT-0001-1` says HEAD differs and offers using a worktree of the commit. Run the toy simulation from that task worktree and import its matching result. With a marker in each checkout, paste the printed cleanup from the task worktree. It exited 0, deleted main's marker and left the run's marker. In a second project, register from the task worktree and declare `release: rm -f "$SR_RUN_DIR/checkpoint"`. Complete the cleanup and accept the task, then run the worktree removal suggested by acceptance. The route's release block exited 1 trying to enter the removed worktree. The checkpoint survived in the run directory outside the worktree.

Give the operator a way to select a checkout of the recorded run commit while preserving the recorded run directory. When the checkout has gone, explain how to use that option in the release guidance.

## 5. Low · Route summaries omit retained attempts after the fifth entry

The display caps the named attempts at five, then lists additional IDs only if their policies declare a release command. The records permit `keep` without `release`, so the remaining retained files have no attempt ID in the delivery or doctor output. /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:266.

**Reproduction.** Dispatch with a cleanup that declares `keep: final checkpoint` and omits `release`. Register and finish six attempts, run and record each cleanup, then deliver and accept the route. The delivery and `rl doctor` both reported six attempts but identified only `ATT-0001-1` through `ATT-0005-1`. The sixth attempt's keep text was present in its run record.

List all retained attempt IDs, including those that need a manually chosen release.

## Validation and verdict

94 existing cleanup, staging, upgrade and card-command tests passed. Ruff's `F` checks passed on the changed Python files. Eighteen disposable probes exercised real project records and pasted shell blocks. The format 5–12 fixtures upgraded in place to 13 and opened through the cleanup commands. The matching-digest fallback, the d8fe8d9 retry, policy retention for newly registered evidence and trial runs, and the unplaced checkout instructions worked. A heredoc with a distinct delimiter also worked verbatim. The shared-filesystem remove–restage–release cycle worked when the printed claim-drop command was followed. SSH output was inspected with two recorded placements. Live SSH and pi-env-mcp execution were outside this review.

The run policy snapshot and attempt history fit the advisory workflow. The stage-key and heredoc changes can be kept local to script generation and reporting. Keep the reproduction tests at the CLI boundary, especially the verbatim shell paste and the two resource aliases sharing a stage.
