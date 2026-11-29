# Final recheck of `0f79e1b` against `09f8da9`

**Verdict — changes requested.** A coordinator that follows the plugin’s own scheduling notice can still record a task with the wrong approved ceiling. The timing decline in chapter 8 assumes that publication precedes the notice. Two ordinary delivery paths invalidate that assumption.

### High — The coordinator can be told to schedule against stale constraints

At `src/smooth_research/inbox.py:782`, the committed tree immediately produces a scheduling item. I paused publication, ran one observer beat with an idle coordinator, and received the actual `tree-recorded` prompt to make and release a task. Acting on it gave H1 a **5 node·h** envelope. Publication then succeeded with **1,000 node·h**, leaving the task at 5. The observer delivers that item at `src/smooth_research/watch.py:178`.

The same error requires **no concurrent task creation** when the file write fails. With the observer stopped and the coordinator closed, I injected a write error. The builder correctly reported the failure and retained the drafts, then opened the coordinator through `src/smooth_research/tree.py:712`. Its inbox instructed it to create a task using the tier default, with no publication warning. Creating the task after the command returned again recorded 5. Conversely, after a crash before publication, I copied the correct file and reran the command. The duplicate return at `tree.py:594` left the coordinator closed despite its pending scheduling item.

Give the inbox, handoff, and default-envelope calculation a common record of which approved constraints apply. A failed publication should tell the recipient how to reconcile the file or use an explicit envelope. A successful recovery should deliver the pending handoff.

### High — Retry can call edited constraints approved and delete the evidence of the edit

The duplicate branch at `src/smooth_research/tree.py:581` identifies an approval by the tree YAML alone. The comparison at line 586 uses the constraints supplied on the retry. I interrupted a record with 1,000 node·h sealed in `DOC-0003@1` and 5 still in the working file. After changing the constraints draft to 19, retry described that draft as approved with D-0001 and advised copying it in precisely this interruption case. On a separate replay I changed the draft to 5. Retry returned success without a warning, deleted both drafts, and the next task inherited 5.

Persist the exact constraints revision with the route decision, including when another decision already owns the same sealed bytes. Compare the retry against that revision before suggesting a copy or deleting either draft. A user can then reconcile a later working-file edit without losing an unapproved draft.

### High — An earlier recording can overwrite a later approval after both commits

At `src/smooth_research/tree.py:663`, each process publishes after releasing the database write lock. I paused the first process there after D-0001 committed 1,000 node·h. A second process recorded a different tree, committed D-0002, published **19 node·h**, and returned. Resuming the first process replaced the file with **1,000**. A task for D-0002’s H2 created **after both commands returned** inherited 1,000. Atomic replacement protects individual writes while allowing this reversal. Order publication with the approvals, or check under a shared writer lock that the decision still supplies the current constraints before replacing the file.

### Medium — A past value in a tier row overrides its current ceiling

For `- mid: up to 10 node·h (previously 100 node·h)`, the base produced 10. At `src/smooth_research/project.py:357`, the task now receives both values. The unit map at `src/smooth_research/usage_view.py:32` keeps the last, so a recorded charge of **15 node-hours** crossed none of the 80%, 100%, or 150% reminder lines. Keep distinct units. When different quantities normalize to the same unit, surface the ambiguity before deriving a default and continue to accept an explicit envelope.

### Medium — A single phased charge is also reported outside phases

I released an unphased hypothesis task and created a scientist’s preparation task under it with `--phase PH-0001`. One attempt on that child had one **3 GPU·h** charge. The ledger totaled 3. Status printed both `PH-0001 planning: 3 gpu_hours` and `outside phases: 3 gpu_hours`, with no sharing qualifier. The phase loop counts the child at `src/smooth_research/cli.py:195`. The outside loop at line 208 counts it again through the parent’s `part_of` rollup at `src/smooth_research/usage_view.py:38`. Assign the attempt to its explicit phase before aggregating. Reserve the documented shared-charge treatment for accounting records that actually cover multiple tasks.

### Low — Longer drop lists still lose keys and the constraints reference from history

The original five short keys now fit. With 18 dropped directions named like `direction-01-scale-confirmation`, the `tree.recorded` event ended midway through key 14. All quotations and the constraints reference followed the cutoff at `src/smooth_research/tree.py:655` and `src/smooth_research/store.py:266`. The sealed YAML still contained all 18 decisions. In this replay the constraints reused an older revision, so the latest decision owned only the YAML and its event lost the link to the approved budget. Keep the revision references independently of the 500-character summary and render the complete drop list from the sealed draft when reading history.

The earlier decline on scientist proposals remains justified. Delivering the parent’s conclusion opened the closed coordinator and showed the exact proposed child. Snapshot restoration remains the separately documented scope decision.

I replayed the prior cases in disposable projects and used the repository’s fake Herdr for notices. The full suite passed **298 tests**, and `git diff --check 09f8da9 HEAD` passed. Ruff reported 21 diagnostics on the changed Python files, all present at the base. The interleavings, edited retry, repeated unit, and phased child above are regression cases the passing suite misses.
