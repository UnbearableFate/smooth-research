# Artifact cleanup review · point 4, round 1 · d8fe8d9

**Changes requested.** The diff from `2757e30` to `d8fe8d9` can direct an agent to run the wrong cleanup, remove files during an active attempt, or remove the source that an attempt's cleanup still needs. The reproductions use disposable projects with the repository's CLI fixtures and LatticeDB records.

## 1. High · Redispatch applies the new artifact policy to old attempts

`declared()` keys cleanup by task ID and reads the task's current sealed design. Redispatch replaces that design. The old run still identifies its original experiment revision, manifest digest, and design commit. Its cleanup command, `keep` text, release, and cleanup status now come from the new revision. Recording an exit without `--ran` also implicitly attributes the current manifest's command to the old attempt. /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:25–37, 188–203 and /home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1480–1497 and /home/yu/workspace/smooth-research/src/smooth_research/runs.py:119–124.

**Reproduction.** Dispatch with `tests/test_cleanups.py::CLEAN`, register and finish one run, and leave its cleanup unrecorded. Run `rl experiment set E-0001 --reason "new artifact policy"`, commit a manifest changing `echo cleaning` to `echo new-policy` and changing `keep`, and dispatch `T-0002` again. The run's stored design is revision 1 and the task's sealed design is revision 2. `rl run cleanup ATT-0001-1` now prints `echo new-policy` and the new `keep`. With a deletion command, the new policy can remove a checkpoint revision 1 intended to keep.

Bind the cleanup policy to the run's design at registration. For earlier runs, use a historical manifest only when it matches the design identity the run recorded. If that identity cannot be resolved, explain what is missing and allow an explicit cleanup record through `--ran`.

## 2. High · Importing a partial result can prompt deletion during execution

`import-result` accepts a partial result while an attempt is running and explicitly says that the result is distinct from the execution end. The cleanup path checks `wrote()`, which becomes true as soon as a result exists, and immediately gives the deletion command and asks for its exit code. The workflow tells the experimenter to run the printed command after import. That can delete a live checkpoint or record cleanup before the job writes later outputs. /home/yu/workspace/smooth-research/src/smooth_research/runs.py:786–795, 835–852, 870–874 and /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:140–149 and /home/yu/workspace/smooth-research/plugin/skills/smooth-research/references/workflow.md:96–101.

**Reproduction.** Register an attempt with `CLEAN`, record `rl run record --attempt ATT-0001-1 --state running`, and import a valid result with `"status": "partial"`. The import succeeds and the attempt remains `running` in the database. The same output says `attempt is still running` and prints `echo cleaning` followed by the instruction to record the exit.

Defer unsolicited cleanup instructions until the attempt has ended. If the end arrives after a result was imported, surface the cleanup then or give an explicit command for retrieving it after the end. Keep result import and manual record entry available throughout.

## 3. High · A failed directory change can still run part of the cleanup and exit zero

`script()` pastes the manifest text after `cd … &&`. For a shell command containing a semicolon or newline, the directory change guards only the first statement. A later statement can run in the invoking directory and make the whole command appear successful. A missing directory is plausible after the staged source has been removed. /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:103–109, 125–137.

**Reproduction.** Seal a manifest with `cleanup: 'echo cleaning; pwd > "$SR_RUN_DIR/ran-from"'`. Register on the shared resource from `tests/test_staging.py::configure`, create the recorded run directory, and record and handle the end with the recorded source directory absent. Copy the printed `sh -s` block into a shell at the project root. It reports the failed `cd`, exits 0, and writes the project root to `ran-from`. A relative deletion in that second statement would run there.

Give the directory change its own failure exit in the local subshell or remote script, then run the complete manifest text.

## 4. Medium · The printed command can point at the wrong checkout or an already removed stage

For a local run registered without a resource, registration uses the task's worktree to determine the source, while cleanup changes into the project's main checkout even when invoked from that worktree. For a placed remote run, later release guidance always points at the original staged source. The ordinary post-cleanup flow can already have removed it by the time a route asks for release. In both cases, the command presented as ready to run fails to find the intended code. /home/yu/workspace/smooth-research/src/smooth_research/runs.py:84–100 and /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:103–137, 204 and /home/yu/workspace/smooth-research/src/smooth_research/compute.py:1341–1349.

**Reproduction, unplaced.** Dispatch a design with `cleanup: pwd && test -f src/avg/sim.py`. From the task's worktree, register without `--resource`, run the simulation, and import its result. The printed subshell exits 1 and reports the main checkout as its working directory. `src/avg/sim.py` exists in the task's worktree.

**Reproduction, release.** Register and stage a shared attempt with `CLEAN`. Record and handle the end, drop the stage claim as the job wrapper normally does, then record a successful command cleanup. Execute the stage-removal script printed by that record. `rl run cleanup ATT-0001-1 --release` still prints `cd` into the removed stage and the command fails there.

Use the recorded placement where available. For an unplaced local execution, use the task checkout where the run was registered to work or ask the caller to supply the location when it is unknown. For deferred release, give the step to restage the recorded commit when the stage is gone, keeping the original run directory. The design permits stage removal before release.

## 5. Medium · Targeted staged-source removal ignores cleanup debt

The general `rl compute steps --cleanup` listing checks artifact-cleanup debt. With `--attempt`, the command takes a separate path that prints claim release and stage removal without examining the selected attempt's debt or that of other recorded attempts sharing the stage. The on-host script checks live claims. A normally ended job drops its claim before artifact cleanup. This contradicts the workflow's statement that the stage is only offered for removal after cleanup is recorded. /home/yu/workspace/smooth-research/src/smooth_research/compute.py:665–671, 1361–1383, 1408–1428 and /home/yu/workspace/smooth-research/plugin/skills/smooth-research/references/workflow.md:105–107.

**Reproduction.** Stage a shared attempt for `CLEAN`, then record and handle its successful end with no cleanup record. The general listing reports `its cleanup is not recorded` and gives no removal script for the stage. Run `rl compute steps --cleanup --attempt ATT-0001-1` and execute the two commands it prints in the disposable shared workspace. The claim and the stage both disappear. The attempt still owes a cleanup in the records.

Use the same stage eligibility check for targeted and general removal of recorded placements. An outstanding cleanup should produce guidance about the attempt and its command while leaving the operator free to act.

## 6. Medium · Each import scans unrelated attempt history under the write lock

`_cleanup_hint()` computes the project-wide `owed()` set before it looks for stages touched by the current attempt. For every historical attempt that ran, `declared()` looks up the run and resolves the task's design. `Tx.memo()` runs its callback again in a write transaction. A local import therefore pays for unrelated historical records even in a project with zero stages and no cleanup declarations. /home/yu/workspace/smooth-research/src/smooth_research/runs.py:810, 849–852 and /home/yu/workspace/smooth-research/src/smooth_research/compute.py:1341–1349 and /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:25–37, 58–67 and /home/yu/workspace/smooth-research/src/smooth_research/store.py:136–143, 565–577.

**Reproduction.** In a dispatched project using `flow.ARMS` with no cleanup key, register two unplaced attempts. Populate 2,000 ended attempts and their run records in the same LatticeDB project by copying the registered row shapes under distinct IDs. Import the result of the first newly finished attempt while counting `Tx.get()` calls and timing `_cleanup_hint()` inside the writer. The hint looked up 2,003 runs and took about 444 ms. An otherwise equivalent import with the owed scan disabled took about 158 ms in the hint and looked up zero runs. There were no stages in either case.

Find the stages touched by the current operation first and check cleanup debt only for their members. Delivery already knows the attempts it is reporting and can use the same per-attempt predicate on that set.

## 7. Medium · Failed cleanup is displayed as completed cleanup

`artifact_note()` labels any cleanup history as `cleaned by` and may call the manifest's `keep` text an observed outcome. `task check` omits its owed-cleanup line as soon as that note is present. The exit code still appears and the delivery and stage paths correctly consider the cleanup owed. A scientist reading `task check` or `show RES-x` gets a conflicting account of the artifact's disposition. /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:53–55, 214–221 and /home/yu/workspace/smooth-research/src/smooth_research/verify.py:147–162 and /home/yu/workspace/smooth-research/src/smooth_research/research.py:1075–1080.

**Reproduction.** Dispatch with `cleanup: 'false'`, finish and import an attempt, execute the printed block, and record its actual exit code, 1. Both `rl task check T-0002` and `rl show RES-0001` say `cleaned by ATT-0001-1's cleanup` alongside `exit 1`. The check no longer says that the design's successful cleanup is still owed.

Show failed calls as attempts, retain the owed status until a successful command is recorded, and distinguish the manifest's retention policy from recorded outcomes.

## 8. Low · Acceptance and route summaries can hide or misdirect cleanup follow-up

Both summaries join attempt IDs with spaces, while the parser takes one comma-separated argument. Route summaries also require a `release` command before they list files declared by `keep`, though the manifest accepts `keep` alone and configuration guidance promises to list attempts with retained files and no recorded release. /home/yu/workspace/smooth-research/src/smooth_research/cleanups.py:78–86, 224–246 and /home/yu/workspace/smooth-research/src/smooth_research/cli.py:1409–1415 and /home/yu/workspace/smooth-research/docs/configuration.md:299.

**Reproduction, generated command.** Use `flow.delivered` with `CLEAN` and leave both attempts without a cleanup record. Task acceptance prints `rl run cleanup ATT-0001-1 ATT-0002-1`. Running it exits 2 with `unrecognized arguments: ATT-0002-1`. Record both successful command cleanups and finish the route. Route acceptance and `rl doctor` print the same invalid form with `--release`. Comma-separated IDs work in both cases.

**Reproduction, retained files.** Finish a route with a manifest that declares `keep: final checkpoint` and omits `release`. Record a successful command cleanup and accept the route. `rl show RES-0001` reports `kept: final checkpoint`, while `rl doctor` omits it.

Print comma-separated IDs in both summaries. List retained files even when release needs a manual decision, and give the release command only for attempts with a declared release.

## Validation and verdict

The 34 cleanup and upgrade tests and 106 staging, card, and pack tests passed. Disposable CLI and shell probes reproduced the findings above using local and shared-filesystem resources. No live SSH or pi-env-mcp host was used. Ruff's `F` checks passed on the changed Python files. The broader Ruff pass on the new cleanup module and its tests reported four style diagnostics.

Keep the manifest-driven, advisory workflow and optional attempt records. The main simplification is to share one run-specific cleanup policy and one stage-eligibility check among the printing and reporting paths. Add regression coverage that executes the printed shell with a missing directory, preserves an earlier attempt's policy after redispatch, and checks removal and deferred release through their ordinary CLI paths.
