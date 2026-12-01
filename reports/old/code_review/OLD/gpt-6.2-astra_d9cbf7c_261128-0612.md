# Ownership review of `d9cbf7c`

**Verdict — changes requested.** Releasing a nested hypothesis can leave its scientist unopened. Creating a queued retest can redirect a running scientist’s records to the wrong task. The normal pane entry point also records commands as performed by the user. These failures affect the ownership and audit guarantees that justify removing role flags.

The review covers `src/smooth_research`, its CLI, Git and Herdr handoffs, and the relevant tests against chapters 3, 4 and 11 of the ownership design. Source locations below are relative to `src/smooth_research/` at commit `d9cbf7c95dac33b5766d4c6b93b7f147c21b0b5f`.

## High severity

### 1. Commands run in an agent’s pane are attributed to the user

`cli.py:51` constructs the store from explicit `--as` or the literal `user`. The command itself resolves its actor through `roles.py:54`, which also reads the session environment set by `launch.py:174`. Every event copies the store actor at `store.py:266`.

With only `SMOOTH_RESEARCH_SESSION=scientist-H1` set, creating a prep task recorded `Task.creator = scientist-H1` and `task.created.actor = user`. The new history display at `research.py:683` prints that false attribution. For actions such as answering a blocker, the event can be the only record of who took the step. Resolve the actor once for the command and the store, retaining the shell fallback for commands outside a session. Exercise the environment-only entry point alongside the explicit override.

### 2. Dotted hypothesis labels break Herdr session startup

`tasks.py:115` derives the scientist name from the hypothesis label. `launch.py:135` lowercases it and truncates it to 32 characters. The period in `scientist-H1.1` survives into `herdr agent start` at `launch.py:196`, whose name grammar excludes periods.

Releasing the child from the better_muon replay draft recorded its active task, then returned `could not open scientist-H1.1: invalid name`. No scientist opened. The suggested retry generates the same name. The existing replay records this child but releases only a root hypothesis. Encode the full logical name into a legal, collision-resistant Herdr name and use that mapping for launch and lookup. Merely replacing periods leaves long siblings colliding at the truncation boundary. Cover a child release and two deep siblings.

### 3. A queued retest redirects current work and can close the active scientist

`roles.py:99–103` chooses the newest unfinished matching task, including queued tasks. With H1’s T-0001 active, merely queuing T-0002 for H1 changed `task_of(scientist-H1)` to T-0002. Its running session still had T-0001’s checkout, while `sessions.folder` resolved to the project root. Creating a prep task and writing a route decision then persisted T-0002 as their parent and decision task respectively (`tasks.py:100`, `research.py:504`).

Cancelling that **unreleased** T-0002 closed the idle scientist still responsible for T-0001. On reopening, its inbox included a stop instruction for T-0002. `sessions.py:547–562` and `inbox.py:723–735` associate closure and cancellation with the reusable name alone. Resolve the task actually held by the session and check that binding before closing it or issuing a stop instruction. Give overlapping released tasks an explicit task context where inference is ambiguous. Preserve direct lookup of legacy `scientist-T-x` names.

### 4. The scientist can hold the only actionable task and disappear from every inbox

`inbox.py:147–150` suppresses the hypothesis item whenever a child is active with a researcher. `inbox.py:254–265` emits the child’s work card only for its conventionally named researcher. A scientist doing a small task personally therefore has no item for that task.

I kept prep T-0002 with its scientist, dispatched T-0003, then had its researcher record a dependency on T-0002. All inboxes were empty. `rl doctor` reported `T-0002 prep/active waits on nobody`. After closing the scientist, `rl resume` left it closed. The opposite error occurs for a hypothesis task that itself waits on another hypothesis. `scientist_tasks` checks readiness for an open task but omits it for an active one at `inbox.py:219–226`. In a two-hypothesis replay, resume reopened the waiting scientist.

Derive actionable items per held task, including scientist-held children. A waiting child should suppress only the work that depends on it. Apply the same prerequisite predicate to an active hypothesis. Test both inbox membership and the sessions opened by resume.

### 5. Concurrent changes can revive a cancelled task or record a false claim

`tasks.py:536–558` checks dispatch eligibility before its write transaction. It rereads the task under the lock but does not compare revisions or recheck eligibility. I paused a recommended redispatch of a deferred prep task at this boundary and recorded its cancellation. Dispatch then made the task active, opened its researcher, and retained the cancellation reason. History contained `task.cancelled` followed by `task.dispatched`.

The deferred claim has a related race. `tasks.py:474` checks dependencies in a read transaction. The write at `tasks.py:493–497` checks only the state, holder and worktree. Adding a new unmet dependency between the two produced a branch and a `task.claimed` event saying the prerequisites were accepted. At that moment `waits_on` still returned the newly linked task.

Revalidate the dispatch revision and eligible state under the write lock. Check the current dependency edges in the same transaction that makes and records the deferred claim. Construct the notice from the transition that actually happened. The two controlled interleavings exercise separate predicates.

### 6. Cancelling the last prerequisite can leave the handoff undelivered

`tasks.py:274–276` wakes only the cancelled task’s holder. For an already-running dependent, `inbox.py:269–279` changes the card’s note but leaves its delivery key unchanged. In the replay, the researcher received its original card, linked a prerequisite and waited. After cancellation its inbox again showed the card, but `sessions.untold` was empty. A second, deferred dependent produced a redispatch item for its closed scientist. The cancellation command sent that scientist no notice.

There is a second recipient mismatch on worktree failure. Injecting a checkout failure at `tasks.py:495` left acceptance committed. The command advised the dependent’s researcher to claim it and tried waking that researcher. The wake reported nothing waiting. Only the creator had the recovery item at `inbox.py:322–326`.

Have the command that changes readiness notify the recipient of the resulting actionable item. Include cancelled prerequisite IDs in the card’s delivery key. Preserve the creator’s choice to continue, redispatch or cancel, and send worktree recovery instructions to the session whose inbox contains them. Neither recovery needs a watcher.

## Medium and low severity

### 7. Medium — transferring an existing branch erases a needed merge reminder

`inbox.py:178–184` compares prerequisite acceptance with the latest claim or dispatch. Both operations can keep an existing branch. I created a dependent prep branch early, accepted a prerequisite that added `env.txt`, then dispatched the dependent. The file was present on main and absent on the dependent branch. Its researcher received an ordinary task card with no merge instruction. The dispatch event was newer than acceptance even though its branch was older.

Determine whether the dependent branch contains the prerequisite’s accepted commit, or retain a reliable branch-creation baseline across handoffs. Keep event order for delivery deduplication. Test transfer of an existing checkout as well as creation of a fresh checkout after acceptance.

### 8. Medium — a scientist cannot seal a self-executed evidence run without a researcher handoff

Chapter 3.4 and `cards.py:97–101` allow the scientist to do a task itself. `tasks.py:548` chooses the researcher on every dispatch, and `tasks.py:578–583` writes the sealed task design only on that path. I ran the design’s tests, obtained a passing review at its committed head, retained the scientist as holder, and registered an evidence run. Registration succeeded with `unsealed` and `deviates = true` (`runs.py:99–107`). Such a run’s imported result is marked unusable at `runs.py:673`.

Reuse the existing sealing and review checks for a scientist continuing on the same task. Verify that the reviewed design produces usable evidence while the holder remains the scientist and no researcher opens.

### 9. Medium — a researcher creating follow-up work loses its known hypothesis owner

`tasks.py:85` sends every prep task created by a non-scientist through the coordinator path. This skips parent resolution at `tasks.py:99–102`. In the replay, researcher-T-0002 was working under H1 when it created T-0003. T-0003 was queued without a `part_of` edge. Releasing it assigned it to researcher-T-0002 via `tasks.py:194–196`. The new task had no inbox item for either researcher, and H1’s task and usage rollups omitted it.

Resolve the hypothesis through the caller’s current task and its existing `part_of` edge when available. Keep the actual executor in the event and preserve the distinct handling of historical coordinator-owned prep. Check the parent, holder and inbox together for a follow-up recorded by another role.

### 10. Medium — delivering a legacy phase task asks the user to read the same report twice

`research.py:519–524` creates a report for the phase decision. `tasks.py:778–784` creates another when the legacy phase task is delivered. I wrote a phase decision from its task-named scientist, answered the decision’s report as the user, then delivered the task. The original request remained answered and a new open request for the same conclusion reappeared in the user’s inbox. With the first request still open, delivery instead closes it and replaces the ID.

Reuse the report for the same phase decision, including its acknowledgement. Keep the delivery fallback for legacy decisions that predate decision-linked reports. The coordinator-only test in `tests/test_flow.py:245` exercises just the new path.

### 11. Low — status counts retired flags as current process violations

`flags.py:89–96` returns all historical flags to `cli.py:221–223`. On the repository’s frozen schema-6 project, `rl status` listed T-0001 under “not done by the process” because a scientist had released it. A mixed-flag check also listed `not-holder` and `prerequisite` alongside `untested`. Chapter 4 calls for current codes in this summary and historical flags on the individual records. Filter the status projection by `flags.CODES` and keep `rl show` and history intact.

## Architecture and validation

The recorded tree, task graph, Git worktrees and computed inbox form a workable design. The ordered-prep replay verifies that acceptance can start a researcher on a branch that already contains its prerequisites. The failures arise where a second inference substitutes for an existing fact, particularly the task a stable session holds, the commit a branch contains, or the recipient with an actionable inbox item. Sharing those facts between recording, notification and recovery would simplify the implementation. One deletion is already straightforward. After the role-flag removal, `reviews.py:305–307` still receives owner tuples produced solely for the removed check at `reviews.py:357` and `reviews.py:371–372`.

I inspected the commit against its parent, traced the call paths with CodeGraph, and ran the full suite in an isolated checkout pinned to the reviewed commit. **244 tests passed in 226.77 seconds.** Ruff 0.17.6 reported 117 diagnostics on the reviewed source and tests, compared with 115 on the parent. Additional CLI probes used temporary Git repositories, the actual record store and the repository’s fake Herdr. The frozen schema-6 project remained readable through the legacy scientist pack, inbox, session list and doctor. The timing and failure probes identified above used controlled interleavings or injected checkout failure. No live research project, remote executor or model-backed research run was used.
