# Ownership recheck of `0989267`

**Verdict — changes requested.** The transaction guards fix both races reported in finding 5, and the revised scientist card resolves finding 8 under the agreed evidence policy. The most consequential remaining failures are a running scientist silently switching to an unreleased retest, a researcher being closed while it still holds work, and prerequisite transitions that leave the responsible scientist idle.

## Disposition of all eleven findings

| # | Original finding | Result at `0989267` |
|---|---|---|
| 1 | Pane commands recorded as the user | **Resolved for valid identities.** An environment-only command recorded `scientist-H1`, and explicit `--as coordinator` took precedence. An invalid override now exposes a separate attribution error described below. |
| 2 | Nested scientist names rejected by Herdr | **Resolved.** Releasing H1.1 opens its scientist with a legal Herdr name. The long-sibling test exercises the digest suffix, and ordinary task-named sessions retain their existing names. |
| 3 | Queued retest steals the active scientist | **Partially resolved.** Queuing and then cancelling the retest preserves the original binding. Ending the original task while the retest is queued breaks cancellation delivery and checkout selection. |
| 4 | Actionable scientist work disappears | **Partially resolved.** The original sibling-task replay passes, and resume skips a scientist waiting on a separate hypothesis. A scientist can still lose its own actionable child or miss the notification when its wait ends. |
| 5 | Dispatch revives cancelled tasks and deferred claims ignore new dependencies | **Resolved.** The cancellation test preserves the cancelled state. I also inserted a dependency immediately before the deferred claim’s write. The task stayed open, had no worktree and received no claim or wake. |
| 6 | Cancellation and checkout-failure notices miss the recipient | **Partially resolved.** An active researcher received a fresh cancellation card. An injected checkout failure after acceptance reopened the creator with its redispatch item. Cancellation still misses the claimant of a released task with no holder. |
| 7 | An existing branch loses its merge reminder on transfer | **Partially resolved.** A straightforward dispatch now checks Git ancestry. A claim, a concurrent acceptance, and a redispatch with an earlier blocker answer can still leave the recipient without the reminder. |
| 8 | Scientist-held evidence run cannot be sealed | **Resolved by the documented policy.** The scientist card directs evidence runs through dispatch and reserves trials for personal checks. I verified that dispatch sealed the design and the researcher registered a non-deviating evidence run. No additional sealing command is needed. |
| 9 | Researcher-created follow-up loses its hypothesis owner | **Partially resolved.** The parent edge, actual holder and inbox item are correct at creation. Session closure, startup context and cancellation delivery still assume the researcher holds only its namesake task. |
| 10 | Legacy phase delivery duplicates the report | **Partially resolved.** Delivery preserves the acknowledgement when the legacy task’s scientist wrote the decision. It creates a second request when the coordinator wrote the same phase’s conclusion. |
| 11 | Status counts retired flags | **Resolved.** On the frozen schema-6 project, the historical role flag remained visible in `rl show T-0001` and disappeared from the process-violation summary. |

## Remaining failures and regressions

Source locations are relative to `src/smooth_research/` at `0989267073c54dfca559dd31450976ed7c07473a`.

### High — ending the current hypothesis task binds its live pane to a queued retest

With H1’s T-0001 active and T-0002 queued, I cancelled T-0001 while its scientist was working. `roles.py:103–106` selected the queued task immediately. `inbox.py:737–742` then suppressed the cancellation of T-0001. The handoff returned `scientist-H1: told already`, its inbox was empty, and its next route decision was filed on unreleased T-0002.

The ordinary sequential path also regressed. Accepting T-0001 while T-0002 was queued kept the idle pane open because of the guard at `sessions.py:547–549`. Releasing T-0002 reused that pane in T-0001’s checkout. Replaying the same sequence on `d9cbf7c` closed the old pane and opened the retest in T-0002’s checkout. Overlapping releases also still select the newest held task regardless of the live pane’s checkout.

Base stop delivery and closure on the task the live session was working on. A queued task can be shown in a pack without taking over a live binding. On a new release, align the checkout and task used for implicit writes, preserving the conversation and any work already in progress.

### High — a hypothesis wait can hide its prerequisite or suppress the wake when it ends

I kept prep T-0002 with its scientist and recorded that its hypothesis task T-0001 depended on T-0002. The early return at `inbox.py:145–147` hides the parent before checking the scientist’s own children. The scientist had no inbox item, doctor reported `T-0002 prep/active waits on nobody`, and resume reopened only the coordinator.

In a separate replay, H1 depended on H2. Both accepting and cancelling H2 restored H1’s original hypothesis card with its original delivery key (`inbox.py:244–248`). The already-open scientist received no prompt. The handoff returned `told already` because `sessions.py:94–97` had recorded that key at initial release.

Compute work for a scientist-held child independently of the parent’s waits. Give the restored hypothesis item a delivery key reflecting the prerequisite transition. Test the active pane’s received prompt as well as the closed-pane resume path.

### High — accepting a researcher’s namesake task closes it while its follow-up is active

Researcher-T-0002 created T-0003 under H1 and retained it. Accepting T-0002 then closed the researcher through `sessions.py:545–563`. T-0003 remained active with a task card addressed to the closed session. Resume reopened it in T-0002’s checkout. Session list simultaneously showed work on T-0003 and advised closing the session because T-0002 had ended. The researcher pack also selects its task directly from the session name at `pack.py:272`.

Conversely, cancelling T-0003 while its holder was working delivered no stop notice. `inbox.py:734–745` looked for researcher-T-0003, while the recorded holder was researcher-T-0002. Use the recorded holder and its outstanding tasks for lifecycle and notification decisions. Give a researcher resuming a follow-up the worktree and task card for that follow-up.

### High — cancelling a prerequisite of a released hypothesis wakes the wrong session

I released an H2 task waiting on a prep task, then cancelled that prep task as coordinator. H2 became ready and `inbox.py:224–229` correctly gave scientist-H2 the claim item. With no worktree and no holder, `tasks.py:278–284` chose the dependent’s creator, the coordinator, as the wake recipient. Scientist-H2 stayed closed. The watcher only visits open sessions, so this handoff needed a later manual open or resume.

Use the recipient of the newly actionable item. For a released, unclaimed hypothesis that is its scientist. The equivalent legacy coordinator-owned prep task has a researcher claim item at `inbox.py:264–269`. Keep the creator notification for a deferred dispatch that actually needs the creator’s decision.

### Medium — the merge instruction can still disappear on an existing branch

I verified three cases with a prerequisite that added a file absent from the dependent checkout.

- Claiming the existing branch after acceptance recorded a new holding event at `tasks.py:228`. The claim bypassed the dispatch ancestry check, and `inbox.py:185–189` treated the prerequisite as already present. The recipient’s card contained no merge instruction.
- Accepting the prerequisite between the dependency read at `tasks.py:566–569` and the dispatch write at `tasks.py:581–588` produced the same outcome. Acceptance left the dependent’s revision unchanged, and the later dispatch event hid the acceptance from the inbox comparison.
- After a blocker answer, redispatch correctly detected the missing commit and reported that it had told the researcher. The actual prompt contained only the old answer, `use host A`. At `inbox.py:275`, an answer or return note takes precedence over the dispatch note containing the merge instruction.

Carry the branch’s outstanding merge requirement through both claim and dispatch. Check that the accepted dependency set still matches at the handoff, and render the merge instruction independently of the human-authored note.

### Medium — the advisory Git check can now refuse a recordable prep handoff

I moved a prep task’s checkout aside while keeping its branch and records. The task had no prerequisites. At `0989267`, `tasks.py:565–570` still called `gitops.head`, returned `INVALID` and left the scientist as holder. On `d9cbf7c`, the same dispatch recorded the researcher and reported the missing checkout when it tried to open the session.

Skip ancestry inspection when there are no accepted commits to check. For a prep handoff, report an unavailable checkout and its recovery command while recording the assignment. Execute dispatch still needs its actual commit to seal the design.

### Medium — a coordinator-authored phase decision still produces two user requests

With one legacy phase task and one phase decision, I had the coordinator write the conclusion, recorded the user’s acknowledgement, then delivered the legacy task. RQ-0001 remained answered on D-0001, but delivery opened RQ-0002 on the task and wrote `no-verdict`. The user saw the same report again.

`tasks.py:808–816` searches only decisions carrying the legacy task ID. The coordinator’s decision identifies the phase through its `decides` edge and its report through `Ask.decision_id`. Resolve the applicable conclusion through the phase and reuse that report, preserving its acknowledgement. Retain the delivery fallback for an older conclusion that has no report.

### Medium — an invalid explicit identity silently becomes the user on graph writes

With a valid scientist pane environment, `rl --as bad-name link T-0001 depends_on T-0002` succeeded and recorded `Event.actor = user`. `cli.py:51–55` catches the identity parse error and substitutes the shell fallback. `cmd_link` at `cli.py:336–338` writes through that store without a second identity check. Reserve the fallback for an absent identity and surface an invalid supplied identity before writing the event.

## Validation and test coverage

The full suite passed in a detached checkout of the reviewed commit: **256 tests in 257.28 seconds**. Ruff 0.17.6 reported 117 diagnostics across source and tests. I traced the changed paths with CodeGraph and exercised the cases above through the CLI using temporary Git repositories, the actual record store and the repository’s fake Herdr. Frozen schema-6 status, legacy scientist pack and inbox, session list and doctor remained readable. The concurrency probes controlled the interval between reads and writes. No live research project or model-backed run was used.

One regression test gives false confidence about finding 1. `tests/test_replay.py:289` sets the pane environment, then calls `prep`, which explicitly passes `who=S` at line 53. A direct CLI call without `--as` verified the production fix. The regression test should use that entry point.

The write-locked checks and removal of the unused review-owner tuples are sound. The main remaining simplification is to share the decision about who has actionable work between the inbox, notification and session-lifecycle paths. The missing tests are transitions after the initial card has been delivered, especially when a single session spans two tasks. Checking the actual prompt, checkout and record owner caught failures that inbox membership alone missed.
