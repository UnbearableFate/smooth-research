# Independent review of issues 013–019

**Verdict — request changes.** A high-severity close race can discard a newly delivered instruction. Four medium findings affect cleanup ownership, reminders, scheduler chronology, and the person named on a wait card.

Reviewed the working tree against HEAD `97e546bae6b12fe83b8d182f495afbd62a3c0d08` and the December 2 design for issues 013–019. The reproductions used temporary research projects, real store transactions and CLI handlers, and the repository's fake Herdr for pane effects. The upgrade reproduction used the installed 0.8.0 reader/writer.

## High 1 · A concurrent question can be marked delivered to a pane that the close then kills

Location — `/home/yu/workspace/smooth-research/src/smooth_research/sessions.py:969`, in `close`.

The final eligibility read releases the store lock before the Herdr tab close. A handoff can commit new work, find the same open session, prompt it successfully and record its item key during that interval. The close then ends the session. The Session ID remains the same throughout, so the expected-instance checks all succeed.

I cancelled T-0002 while its researcher was busy, let it go idle and ran the scientist's generated `session close --expect` command. At the fake Herdr tab-close boundary I ran an ordinary `rl question` addressed to the researcher. Its handoff reported `told question T-0002`. The close returned success. The question remained open, the researcher had disappeared, `undelivered()` returned an empty list and a watcher beat left it closed. The command also recorded the delegated close as a manual closure, which independently suppresses observer reopening.

Coordinate prompt delivery and the external close for the same session instance. A handoff that races retirement should either keep the session alive or leave the work eligible for delivery to its successor. Add the above interleaving as a regression, including the next beat. A later eligibility read alone still leaves an interval before the external effect.

## Medium 2 · Cancelling a task can strand its reviewer's only cleanup owner

Location — `/home/yu/workspace/smooth-research/src/smooth_research/inbox.py:1204`, in `Rules.session_closures`.

A researcher can commission its own review. When the scientist cancels the researcher's task, both delegations end together. The busy set is computed before the cleanup instructions exist. In my reproduction the scientist's handoff closed researcher-T-0002, then reported `researcher-T-0002: no work waits on it`. Reviewer-RV-0002 remained open. Its sole close instruction was addressed to the researcher just closed. The subsequent watcher beat took no action because an offline owner is never opened solely for cleanup.

Derive ownership of the still-open delegated sessions before deciding which owners are eligible to close. Keep the researcher available while it owns an outstanding reviewer closure, then let the scientist reclaim it. Test the nested cancellation through both closes, including the case where the reviewer is initially busy.

## Medium 3 · A closing command printed to its owner is delivered twice more

Location — `/home/yu/workspace/smooth-research/src/smooth_research/cli.py:1491`, in `handoff`.

When the acting scientist cancels a task with its own review outstanding, the command output gives that scientist the reviewer's exact close command. This branch appends text without recording delivery on the scientist's Session. I verified that the key was absent from `told` after cancellation. With the reminder deadline set to zero, the next two beats reported `told close-session:RV-0001:scientist-H1@S-0002` and then `reminded of` the same key. The owner received the command three times, including the original handoff.

Record a close instruction shown to an identifiable acting session using its existing per-instance delivery bookkeeping. Leave instructions pending when delivery cannot be attributed. Exercise command output as well as typed prompts in the reminder-count test.

## Medium 4 · A job-number correction can suppress a verdict even though the first binding predates it

Location — `/home/yu/workspace/smooth-research/src/smooth_research/inbox.py:752`, in `Rules.first_submission`. Event truncation happens in `/home/yu/workspace/smooth-research/src/smooth_research/store.py:305`.

I registered a non-test attempt, bound it to job 100 at event sequence 22, answered the review at sequence 23 and corrected the job number to 101 at sequence 27. The CLI accepted observation IDs of 250 and 256 characters. Each individual `run.record` summary fit, but the `run.rebound` summary containing both IDs was truncated to 500 characters. Full-string comparison failed to follow the correction back to sequence 22. `first_submission()` returned 27, and the scientist's previously visible verdict disappeared.

Preserve the first binding's identity or sequence as structured provenance when recording or moving the edge. For historical events whose text is incomplete, keep the verdict when chronology cannot be established. Test two accepted IDs whose combined correction text exceeds the event-summary limit, with the answer between binding and correction.

## Medium 5 · A delivered dependency's wait card names the wrong person

Location — `/home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1086`, in `dispatch_wait`.

I had scientist-H1 wait on a prep task dispatched to researcher-T-0003. After delivery, the scientist's inbox contained both `accept T-0003 (it merges) or return it` and `waiting for researcher-T-0003 on T-0003`. Task detail repeated the latter. The stored holder is the researcher who delivered the work. At that point acceptance or return belongs to the scientist. Reading the wait card can send its holder back to the researcher and leave the prerequisite awaiting the holder's own action.

Use the target's current workflow state when describing who can move it forward. Reuse the existing receipt and blocker ownership rules. Test the wait text on delivery before acceptance, alongside the independently derived acceptance item.

## Architecture and validation

Persisting the explicit wait on the task keeps its note, holder and revision together. The inbox, pack and doctor can reconstruct it from a restored project. The schema-9/10 tests cover an older task with no wait and a saved wait that resumes on an RQ answer. The affected tests also cover the seed rules, action validation, per-attempt handled output, commit counts, ordinary same-second scheduler ordering, and stale close commands after a session is replaced.

I also reproduced a schema-9 pin failure in an earlier working-tree version. The parallel update now checks the existing pin before committing a same-engine migration and sends an unpinned console process to the launcher for the upgrade. The interrupted-upgrade regression covers both sides of the commit.

The main simplification is to keep ownership and provenance in the components that know them. A delivery owner already exists for a delivered task, the binding writer knows which observation first introduced a job, and prompt delivery already has a per-session receipt. Reusing those facts removes conflicting explanations and avoids reconstructing identifiers from display text.

The 18 affected test modules passed **265 tests** during review. A further run of the issue, upgrade and switch modules passed **66 tests**. I also reran the independent-child and hidden-Codex-dialog regressions after their parallel edits landed. Both passed. Production Ruff checks for F and E9 and the tracked diff whitespace check passed. Ruff on the regression module also reported F811 for the imported pytest fixture named `fake`, a pattern used by its neighboring tests. I did not run the full repository suite. I wrote only this report.
