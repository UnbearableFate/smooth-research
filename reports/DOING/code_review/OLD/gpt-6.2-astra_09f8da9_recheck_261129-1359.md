# Recheck of `09f8da9` against `e06ee47`

**Verdict — changes requested.** The original doubt-reversal, grouped-target, and concurrent tier-revision failures are fixed. The ordinary crash retry also works. Recovery can still discard a newer user edit or snapshot the wrong ceiling, and the new budget display can double a shared charge. I accept the decision to deliver scientist proposals with their parent’s conclusion. That decision covers only one of the two handoffs in finding 6.

## Original findings

| # | Disposition | Replay at `09f8da9` |
|---|---|---|
| 1 | Partial | An interruption after the database commit and before publication left the old 5 node·h file. A retry published the approved 1,000 cpu·h and the next task inherited it. A missing file recovered too. Export and restore into an empty directory still verified the sealed objects and then required an explicit envelope for the same hypothesis. Chapter 8 explicitly defers snapshot recovery. Additional failures appear below. |
| 2 | Original cases fixed, compatibility regression | `TBD after P2` produced a draft warning and no default. A table row with separate cells for `100` and `node·h` produced a 100 node·h task. Recording cumulative charges of 80, 100, and 150 node-hours produced all three expected reminders. Some previously measurable ceilings now lose units. |
| 3 | Fixed | Dropping the fixture’s approved P0 cleared the current `go ahead` choice and quote. Repeating the reproduction with `--answer` retained only the new quote on the current settlement. Both paths preserved the old choice and words in `flag.previous`. |
| 4 | Fixed | Both orderings of the low and undecided targets required a combined envelope. Both succeeded with the explicit 7 node·h envelope. |
| 5 | Fixed for tier revisions | In a two-process replay, the revising command attempted to acquire the store lock while task creation held it. History ordered the first task, the revision, and the second task in that sequence. Their envelopes were 1,000 and 0.2 cpu·h respectively. The separate constraints-file publication gap is detailed below. |
| 6 | Decline accepted for candidates only | With a closed coordinator and the observer stopped, adding a scientist’s candidate sent no notice. Delivering its parent’s task opened the coordinator, and the conclusion item named the exact candidate under `proposed children`. The separate `tier-undecided` handoff remains open. |
| 7 | Original case fixed, initialization regression | Dropping the only root recorded the approval and left no `build-tree` item. An explicit new request produced `tree-build`. An unrelated phase route can now suppress the initial build item. |
| 8 | Partial | Status showed both approved ceilings, including a node without a cost estimate, open task envelopes, and ordinary unphased usage. Shared charges, standalone preparation, and cancelled tasks gave incorrect or incomplete budget facts. |
| 9 | Release fixed, status incomplete | Releasing P0 before its parent succeeded, printed `parent-not-supported`, and stored the parent ID and observed state. Release after support had no such flag. In the early-release project, `rl status` nevertheless reported zero process flags. |
| 10 | Single drop fixed, batch incomplete | The single-drop event quoted the user. Five short keys with 120-character answers hit the existing 500-character event limit. The last key disappeared from history even though the CLI output listed all five and the sealed draft retained every answer. |

## Findings requiring changes

### High — An old retry can overwrite a later approved budget or delete a revised draft

At `src/smooth_research/tree.py:580`, any difference between the published file and the old draft is taken as permission to republish. I approved two successive trees, with the second setting mid to 19 node·h, then replayed the first draft. The command returned the first decision as a duplicate, issued no warning, and replaced the later approved amount with 1,000 cpu·h. A user edit made between interruption and retry was overwritten the same way. If the user instead edited the **constraints draft**, the digest mismatch skipped publication but cleanup at line 585 deleted the edit. Cleanup checks only the YAML at line 517.

Tie recovery to the specific pending publication and the prior working-file digest. Preserve a newer working file or either changed draft. Clean up only after confirming that both files are the recorded pair.

### High — A task can still inherit a ceiling different from the sealed approval

Two reproductions exposed distinct assumptions in the file handoff.

- **Reused constraints.** I approved three different trees with mid ceilings of 1,000, 19, and 1,000 node·h, and interrupted the third before publication. Its event correctly referenced the first sealed revision. Document deduplication kept that revision’s original owner at `src/smooth_research/documents.py:84`. The retry searched only documents owned by the third decision at `src/smooth_research/tree.py:579`, returned success, deleted the draft, and left 19 node·h as the new task’s envelope. Persist and follow the exact approved revision reference for each tree.
- **Visibility during publication.** I paused immediately before `src/smooth_research/tree.py:655` and created a task through the CLI. It saw the new hypothesis and inherited the previous file’s 5 node·h. Publication then completed normally with 1,000 cpu·h, leaving the task permanently on the old amount. The write lock used by `src/smooth_research/tasks.py:116` protects the hypothesis read, but the file is published after the tree transaction. Make the applicable ceiling available to task creation from the committed approval during this interval. Also derive publication from the sealed bytes. Changing the draft between the two reads at `tree.py:559` and `tree.py:564` produced a sealed 19 node·h and a published 1,000 cpu·h in one recording.

### Medium — Publication consumes an unrelated temporary file and discards the retry on I/O failure

`src/smooth_research/tree.py:530` writes to a fixed sibling name. I created `docs/constraints.md.tmp` with unrelated contents before an ordinary recording. Its contents were overwritten and its name disappeared. When I instead injected a transient rename failure, the command warned, also claimed the file had been written, and removed the draft. A retry reported no draft. Reuse the unique-file, fsynced `atomic_write` at `src/smooth_research/util.py:67`. Propagate publication success to the summary and cleanup while preserving the committed research record.

### Medium — Tier normalization silently discards measurable allocations

`src/smooth_research/project.py:356` returns the first matching quantity. The previous version and the usage monitor both interpreted `4 MIG·h, 0.5 node·h` as two ceilings. The new task stored only `4 MIG·h`. A recorded charge of 1 node-hour produced no reminder despite being twice the approved node-hour ceiling. The supported alias `10 nodeh` also changed from 10 node-hours to no default. Preserve every distinct quantity and use the accounting unit names at `src/smooth_research/usage_view.py:19`. If a row cannot be interpreted completely, warn before deriving an envelope from it.

### Medium — Unphased spending and unstarted allocations are misreported

`src/smooth_research/cli.py:204` sums each unphased hypothesis task’s attributed usage. A single 3 GPU·h accounting record covering attempts on two such tasks appeared as **6 gpu_hours** in status. A separate 9 MIG·h charge on an unphased coordinator preparation task disappeared. The usage ledger showed 3 and 9 in their respective units. Compute the subtotal from unique accounting records and include standalone tasks. Identify charges shared across phase boundaries explicitly.

At `src/smooth_research/cli.py:218`, even a cancelled task suppresses its untested target. Cancelling the only queued task for P0 removed its approved allocation from both status lists. Reuse the non-cancelled hypothesis-task condition from the inbox. The two 12-row display limits also hid a 9,000 node·h thirteenth allocation both before and after queuing it. Give the coordinator a way to see the full allocation list from the budget instructions.

### Medium — A phase route can suppress the first tree request

In a fresh project, `build-tree` was present. Creating a planning phase and recording a route decision targeting that phase removed the item. The project still had zero hypotheses and zero `tree.recorded` events. `src/smooth_research/inbox.py:769` treats every route decision as a recorded tree. Use the recorded tree request or an actual `tree.recorded` event for projects without a request.

### Medium — Parent delivery covers candidate proposals, but an active tier reminder can have no sender

The accepted candidate path uses `src/smooth_research/tasks.py:856` to wake the coordinator and `src/smooth_research/verify.py:152` to list proposed children in the conclusion details. It needs no additional candidate notice. In a separate replay, a scientist finalized a supported parent verdict without a task for that parent, while another hypothesis had a queued task. The closed coordinator’s sole item became `tier-undecided`, but the verdict returned no wake and there was no parent task to deliver later. `src/smooth_research/research.py:603` selects only `upstream-changed` recipients. Include the coordinator when a verdict makes its existing tier item actionable. This preserves both manual scheduling and the documented candidate policy.

### Low — Two history and status displays lose facts already recorded

- **Early release.** `src/smooth_research/cli.py:252` filters status flags through `flags.CODES`. Add the new code emitted at `src/smooth_research/tasks.py:278` to that registry so the status count agrees with the task.
- **Dropped entries.** `src/smooth_research/tree.py:647` allows 120 characters per quote, but `src/smooth_research/store.py:266` truncates the whole event after 500. Render the full key list and quotations from the sealed rationale, or record independently addressable details. Keep an explicit reference in the short event summary.

## Validation

The replays used disposable projects, recorded accounting entries, and the repository’s fake Herdr for delivery. No external compute ran. The main architectural improvement is the transaction-local task default. The remaining failures center on the published file and the sealed approval having independent lifetimes, and on status aggregating per-task attributions as though they were project charges. The recovery, multi-unit, shared-charge, and closed-coordinator cases above are suitable regression tests.

`uv run --frozen pytest -q` passed **294 tests**. `git diff --check e06ee47 09f8da9` passed. Ruff 0.17.6 reported 27 diagnostics on the changed Python files, up from 25 at the base. The two additions were import ordering in `inbox.py` and `test_tree_stages.py`. No source or tests were edited.
