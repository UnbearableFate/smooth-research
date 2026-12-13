# Artifact cleanup review · point 4, round 2 · d43774d

**Changes requested.** Redispatch can give an earlier trial a destructive cleanup from a later revision. The update also rejects unchanged retries of existing evidence runs. Four further failures affect printed commands and staged sources.

## 1. High · Redispatch gives an earlier trial the new revision's cleanup

`runs.register()` captures the policy only for sealed evidence runs. A regular trial has no manifest digest, so `declared()` uses whichever manifest the task currently has. The same trial can receive two different deletion commands, and a subsequent `--record` without `--ran` takes its meaning from the current command. /home/yu/workspace/smooth-research/src/smooth_research/runs.py:77 and /home/yu/workspace/smooth-research/src/smooth_research/runs.py:105 and /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:25 and /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:210.

**Reproduction.** Dispatch with `test_cleanups.CLEAN` and configure a local resource with `test_cleanups.here()`. Register and finish one evidence run and one ordinary `--trial` of the same execute task on that resource. Both initially print `echo cleaning`. Claim the task as the scientist, commit a manifest whose cleanup is `rm -f "$SR_RUN_DIR/old-checkpoint"`, run `rl experiment set E-0001 --reason "revised artifact policy"`, and redispatch. The old evidence run still prints `echo cleaning`. The old trial now prints the new `rm`. Executing the block in the disposable project deleted the trial's marker checkpoint and exited 0.

Snapshot the policy for regular trials that have a known design at registration. Require a matching recorded design identity before using the current sealed manifest as a fallback. When the identity is unavailable, let the operator identify and record the command explicitly.

## 2. Medium · The optional cleanup snapshot breaks retries of existing evidence runs

`_comparable()` compares every field in `spec.design` except the question. The old build omitted `cleanup` and the current build always writes it, including a null value for manifests without cleanup. A run with the same commit, arm, seed, configuration, and manifest digest now fails the same-run check. The error directs the operator to create a separate run, which splits the attempt history. /home/yu/workspace/smooth-research/src/smooth_research/runs.py:121 and /home/yu/workspace/smooth-research/src/smooth_research/runs.py:166 and /home/yu/workspace/smooth-research/src/smooth_research/runs.py:302.

**Reproduction.** In a dispatched project, use the CLI from `d8fe8d9` to register an evidence run. Retry it with a fresh request ID, `--run RUN-0001`, and the same registration arguments. The old CLI accepts the retry. Run that command again with another fresh request ID using `d43774d`. It returns `error[CONFLICT]: the spec differs from RUN-0001's`. This reproduced with both `flow.ARMS` and `test_cleanups.CLEAN`. A run created by `d43774d` accepted its identical retry.

Exclude the derived cleanup snapshot from retry comparison. The existing manifest digest already covers policy changes.

## 3. Medium · Targeted removal hides cleanup owed by other attempts using the same stage

The targeted path checks only the named attempt's cleanup. Staging shares the source across attempts of the same commit. Once their jobs finish, the wrapper drops the host claims. The removal script then has no way to see the other attempts' cleanup debt. /home/yu/workspace/smooth-research/src/smooth_research/compute.py:665 and /home/yu/workspace/smooth-research/src/smooth_research/compute.py:1252 and /home/yu/workspace/smooth-research/src/smooth_research/compute.py:1377 and /home/yu/workspace/smooth-research/src/smooth_research/compute.py:1427.

**Reproduction.** With `test_cleanups.CLEAN` and the shared worktree resource from `test_staging.configure()`, register two attempts at one commit. Stage both, finish both through the printed job wrapper, record each end, and import each result. Run and record only the first cleanup. The general `rl compute steps --cleanup` listing names the second attempt's debt. `rl compute steps --cleanup --attempt ATT-0001-1` gives both scripts without mentioning the second attempt. Running the scripts removed the shared source. The second attempt's printed cleanup then exited 1 at `cd`.

On the targeted path, list the cleanup debt of all attempts recorded against the selected source before printing the two operator commands.

## 4. Medium · Restaging for release leaves a claim after release succeeds

The new release note directs the operator to run only the first script of `rl compute steps --attempt ATT-x`. The stage script creates a claim, which the job wrapper would normally remove. Running the release command directly bypasses the wrapper, and recording the release skips stage-removal guidance. The general listing subsequently calls the stage removable, but its removal script keeps the source until someone manually drops the claim. /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:141 and /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:220 and /home/yu/workspace/smooth-research/src/smooth_research/compute.py:562 and /home/yu/workspace/smooth-research/src/smooth_research/compute.py:582.

**Reproduction.** Stage and finish a shared worktree attempt with `test_cleanups.CLEAN`. Execute and record its command cleanup, then execute the printed removal script. Ask for `rl run cleanup ATT-0001-1 --release` and follow the new restaging instruction. Run the release and record its exit 0. The attempt's claim is still present. The general listing shows `1 removable` and its removal script exits 0 with `kept: used by ...-ATT-0001-1`.

Tell the operator to drop the claim made for restaging after the release command finishes. The staging script already prints the exact claim-removal command.

## 5. Medium · A caller in a different checkout gets a command that enters the wrong source

For an unplaced attempt, `project.checkout` belongs to the current CLI caller. It can be the task's worktree for the researcher and main for the scientist reprinting the same command. The guidance mentions the missing run directory and presents the chosen code directory as known. /home/yu/workspace/smooth-research/src/smooth_research/runs.py:84 and /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:113 and /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:136.

**Reproduction.** Dispatch with `cleanup: 'pwd; test -f src/avg/sim.py'`. In the task worktree, register without `--resource`, finish, and import. Run the printed block. It reports the task worktree and exits 0. From main, run `rl run cleanup ATT-0001-1` for that same attempt and execute its block. It reports main and exits 1. A relative cache deletion would also resolve in the caller's checkout.

When placement is unknown, identify the required code directory as an input along with the run directory. Print a concrete directory only when the record establishes it.

## 6. Medium · The pasted remote block can silently skip cleanup commands

`cleanups.command_lines()` passes the manifest text to `compute._remote()`, which inserts spaces at the front of each line. That changes significant whitespace inside shell commands. A nested heredoc terminator moves off column one, so the inner heredoc consumes the rest of the cleanup. The existing fixture helper strips the added indent before executing the script and misses this difference. /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:145 and /home/yu/workspace/smooth-research/src/smooth_research/compute.py:398 and /home/yu/workspace/smooth-research/tests/test_staging.py:50.

**Reproduction.** Use this cleanup in the manifest for a shared-filesystem attempt. Stage and finish it, then copy the entire printed `sh -s` block verbatim into a real shell.

```yaml
cleanup: |
  cat >"$SR_RUN_DIR/body" <<'BODY'
  one
  BODY
  printf done >"$SR_RUN_DIR/done"
```

The block exits 0, `body` contains the literal `printf done` statement, and `done` is absent. The same script with only the presentation whitespace stripped writes both files as intended. A user recording the actual exit 0 clears cleanup debt even if a deletion after the heredoc never ran.

Preserve the literal manifest text in the executable block. Exercise the pasted output, including its whitespace, in a shared-resource shell regression test.

## Validation and verdict

The cleanup and staging suites passed 65 tests, and the upgrade suite passed 24. Ten disposable CLI and shell probes reproduced the findings and checked the matching-digest fallback, explicit `--ran` after redispatch, touched-stage scoping with two real stages, and a failed exit retaining cleanup debt. The checked-in suite also covered delaying the cleanup prompt until an attempt ends, stopping on a failed `cd`, both attempt-ID syntaxes, and listing `keep` without `release`. Ruff's `F` checks passed on the round-two Python changes. The shell probes used a shared-filesystem resource. Live SSH and pi-env-mcp execution were outside this validation.

The manifest policy and attempt history are sufficient for the advisory workflow. The immediate simplifications are to reuse the stage grouping in targeted removal and keep the policy snapshot out of retry identity. Round three should retest the old-build retry, trial redispatch, and literal pasted blocks, plus the full remove–restage–release cycle.
