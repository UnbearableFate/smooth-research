# Final ownership recheck of `17a460e`

**Verdict — changes requested.** Five of the eight findings from `0989267` are resolved and three are partially resolved. The most consequential regression is reproducible with an ordinary export and restore. An advisory Git query can prevent the restored project from showing anyone’s work and can make a committed cancellation report failure. Two handoff regressions also leave an agent waiting after its prerequisite has ended.

## Disposition of the eight findings

Numbers follow the eight findings under “Remaining failures and regressions” in the previous report. Source locations below are relative to `src/smooth_research/` at `17a460e5870ac2ab869b18fe800cf223eb5cc075`.

| # | Prior finding | Result and evidence |
|---|---|---|
| 1 | Ending a hypothesis task binds its pane to a queued retest | **Partially resolved.** With T-0002 queued, cancelling T-0001 now leaves its busy scientist on T-0001 with a stop item. Accepting T-0001 while idle closed the actual pane, and releasing T-0002 opened a new one in T-0002’s checkout. A busy pane can still lose its stop at sequential release. A retest cancelled before release can also become the owner of a decision. |
| 2 | A hypothesis wait hides its scientist’s child or suppresses the wake when it ends | **Resolved for both reported cases.** A scientist holding its hypothesis’s direct prerequisite now has an item. With H1 waiting directly on H2, both acceptance and cancellation produced a new H1 prompt. The hypothesis item key includes H2’s finished task ID at `inbox.py:246–250`. The child-job and indirect-dependency regressions below involve different waits. |
| 3 | Accepting the researcher’s namesake closes it despite an active follow-up | **Partially resolved.** The pane stays open, the pack and session list select T-0003, a fresh launch uses T-0003’s folder, and a busy actual holder receives T-0003’s cancellation item. The retained pane still starts relative file reads in T-0002. A takeover also exposes conflicting instructions about which task the researcher owns. |
| 4 | Cancelling the last prerequisite of a released, unclaimed hypothesis wakes the coordinator | **Resolved.** The cancel command opened scientist-H2 with the claim item. I also exercised the legacy coordinator-created prep path. It opened researcher-T-0003 with its claim item. Both recipients followed from the inbox at `tasks.py:284–287`. |
| 5 | Claim, concurrent acceptance or a blocker answer hides a required merge | **Resolved.** Claiming an existing branch retained the reminder. I accepted its prerequisite between the first dispatch check and the write. The researcher’s card still said to merge. After a blocker answer and redispatch, the actual prompt contained both the merge instruction and “use host A”. Merging mainline cleared the reminder at `inbox.py:278–285`. |
| 6 | An advisory checkout check refuses a recordable prep dispatch | **Resolved.** Moving the prep checkout aside left dispatch successful and the researcher recorded as holder. The read of the checkout head at `tasks.py:572–575` now belongs to execute-design sealing. Recovery problems caused by computing the inbox are described below. |
| 7 | Delivering a legacy phase task duplicates a coordinator-authored report | **Resolved.** After the user acknowledged the coordinator’s decision, delivery by scientist-T-0003 preserved the single report and produced no `no-verdict` flag. `tasks.py:802–817` follows the phase’s `decides` edges and checks report decision IDs. |
| 8 | An invalid explicit identity silently becomes the user | **Partially resolved.** With a valid pane identity, `--as bad-name link …` now fails before writing the edge. The revised environment-only creation test also checks the true event actor. **Low severity:** an explicitly empty argument still succeeds. `rl --as "" link …` recorded the link as `user` outside a pane and as the pane’s scientist inside one. `roles.py:52–55` treats the empty string as absent. Parse every supplied value, including an empty one, and reserve the environment lookup for an omitted option (`cli.py:51–58`). |

## Regressions introduced by this commit

### High — an advisory Git read breaks restore, unrelated inboxes and cancellation reporting

`inbox.py:184–187` calls `gitops.is_ancestor` while computing every recipient’s items. I exported a project with an active researcher whose branch lacked one accepted prerequisite, then restored it into a new directory. Restore wrote the database and exited 1 while building its coordinator pack (`snapshot.py:94–99`). Read-only coordinator inbox, status and session list also exited 1. Individual records remained readable. Cancelling an unrelated prerequisite exited 1 after committing the cancellation, when `tasks.py:286–287` computed the inbox. A retry reported that the task was already cancelled. All five operations succeeded on `0989267` with the same setup.

Restoring into an initialized repository with an unrelated commit exposed the other failure mode. The card asserted the prerequisite was absent even though neither ref was available to compare. `gitops.py:313–315` treats every nonzero ancestry result as a negative answer. Keep the card and its recipients available when Git cannot verify ancestry. Render the verified merge instruction only for a genuine negative result, and keep notification failures outside the cancellation’s success path.

### High — cancelling a prerequisite can miss the scientist who owns the newly actionable child

H1’s scientist held T-0003, which depended on H2’s T-0002. A sibling was with a researcher. While H1 had no work I closed its pane, then cancelled T-0002 as coordinator. H1 immediately had a hypothesis card for T-0001, but the cancel command’s only wake recipient was scientist-H2. H1 stayed closed. The same sequence on `0989267` reopened H1.

`tasks.py:285–287` matches the freed child’s ID against item subjects. The scientist’s card at `inbox.py:246–251` names its parent. Leaving H1 open exposed a second part of the same handoff. Its restored card had the previously delivered key and `untold` was empty. Route the transition through the parent card that represents the child, and include the child’s completed wait in that card’s delivery key.

### High — a researcher misses acceptance when its branch already contains the commit

After T-0003’s initial card was delivered, I linked it to a prep task with a passing done check and no code changes. The researcher’s item disappeared during the wait. Acceptance used the existing mainline commit, which was already in T-0003. The command included the researcher in `wake`, but reported `told already` and sent no prompt. On `0989267` the same researcher received a prompt.

At `inbox.py:279–285` the key changes only for missing commits. `sessions.py:94–97` consequently suppresses news that the prerequisite has been accepted. Use the IDs of finished prerequisites for delivery identity, as the hypothesis card does. Use branch ancestry for the wording of the merge instruction. This lets a researcher resume a verified dependency without an unnecessary merge.

### Medium — resume opens a scientist whose only child is waiting on its running trial

I registered a 60-minute trial on the scientist’s only prep child, recorded the attempt as running, and closed the scientist. The child’s wait named that attempt, but `scientist_waits(parent)` returned `None`. Status listed the scientist as actionable and `rl resume` opened it. On `0989267` its inbox stayed empty and resume left it closed.

`inbox.py:146–149` treats an active self-held child with no outstanding prerequisite or review as ready before reaching the running-job check at line 169. Account for a running attempt on that child when deciding whether there is work now. A different ready child should still make the scientist actionable.

## Remaining ownership failures

**High — a busy scientist can lose its stop or record a decision on a never-released task (#1).** I cancelled active T-0001 while its scientist was working, then released queued T-0002 before the Stop hook consumed the cancellation. The pending T-0001 stop disappeared at `inbox.py:747–749`. S-0001 still ran in T-0001’s checkout and its sole pending item was T-0002. The first task had already ended when the second was released. Preserve the end notice until delivery and include the new checkout in the handoff to a retained pane.

In a separate replay, I cancelled queued T-0002 before ending active T-0001. The scientist’s next route decision was stored against T-0002, which had no release or holder. `roles.py:113–114` counts every cancelled task as one the scientist was on. Use the recorded holder history or release to identify past assignments. Changing the behavior for two simultaneously released tasks is **optional**. Chapter 11 item 15 explicitly accepts it, and both failures above occurred with sequential releases or an unreleased task.

**High — the researcher’s recorded task and the checkout supplying its files can diverge (#3).** After T-0002’s acceptance, `sessions.folder` returned T-0003 and the retained S-0002 still had T-0002’s launch directory (`sessions.py:545–547`, `launch.py:178–182`). I put different `note.md` files in the two checkouts and ran `decide --rationale-file note.md` from the retained pane’s launch context. The decision named T-0003 and its sealed rationale contained T-0002’s file. Make the checkout transition explicit in the handoff and keep implicit record ownership consistent with the checkout used. The current test at `tests/test_replay.py:514` checks the computed folder.

A takeover exposed a related wrong instruction. The coordinator claimed T-0002 while its researcher still held T-0003. The researcher’s next route decision was filed on the coordinator-held task. Cancelling T-0003 then told the researcher to “go on with T-0002” alongside a notice to stop working on T-0002. `roles.py:93–98` prefers an unfinished namesake regardless of holder, and the new continuation text at `inbox.py:753–757` trusts it. Select work the researcher still holds when identifying its continuation.

## Validation

The full suite passed in a detached checkout of `17a460e` (`264 passed in 308.47s`). The probes used temporary Git repositories, the real record store and the repository’s fake Herdr. The four regressions above were replayed against `0989267` for comparison. The frozen schema-6 project remained readable with read-only status, legacy scientist inbox and pack, session list, doctor and historical flags. Ruff 0.17.6 reported 117 diagnostics across source and tests, the same count as the previous round.

The main simplification is to let the same actionable item determine who receives a handoff and which transition makes it new. The missing coverage is at the point the agent receives that handoff or reads a file from its live checkout. The reported failures persisted with the task state and computed folder assertions passing.
