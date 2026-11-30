# Review of staged hypothesis trees in `e06ee47`

**Verdict — changes requested.** A task can inherit a ceiling the user never approved or one the usage monitor cannot measure. A later decision to drop a hypothesis can also leave its record quoting the user’s earlier approval. These failures affect the resource guidance and decision history this change is intended to provide.

Reviewed `bd71a70..e06ee47` against the tree-stages design, including the choices in §8, and the plugin principles in `AGENTS.md`. Source locations below refer to `e06ee47`. Reproductions used temporary projects and the normal CLI unless a fault was explicitly injected.

## High severity

### 1. Retrying an interrupted tree recording can silently use an older ceiling

`src/smooth_research/tree.py:563` treats the sealed YAML as proof that recording finished and removes the draft. The transaction seals the approved constraints at line 579, but publishes `docs/constraints.md` after commit at line 638. The new task default reads only that working file at `src/smooth_research/project.py:349`.

I injected an interruption immediately before publication. The prior file said `mid: 5 node·h` and the approved draft said `mid: up to 1,000 cpu·h`. Retrying returned `duplicate: true` with no warning, removed the draft, and the next task inherited **5 node·h**. A separate export and restore into an empty directory verified all sealed objects but lost the same default entirely. Restore copies the sealed objects at `src/smooth_research/snapshot.py:73`.

Use the sealed constraints revision to finish an interrupted publication and to recover a missing working copy. Check the identity of both approved files before cleanup, publish atomically, and preserve a newer user edit if one exists.

### 2. A digit in prose can become a task’s entire resource ceiling

`src/smooth_research/project.py:340` accepts any digit in the remainder of a tier row. `src/smooth_research/tasks.py:171` passes that text to the task after removing thousands separators. The usage monitor separately parses quantity and unit at `src/smooth_research/usage_view.py:30`.

With `- mid: TBD after P2`, `tree check` issued no ceiling warning and task creation stored `TBD after P2` as its envelope. The monitor parsed an empty mapping. A Markdown row `| mid | 100 | node·h |` instead produced a cap of 100 in the unit `|`. In either case, recorded node-hours cannot trigger the 80%, 100%, or 150% reminders at `usage_view.py:116`.

Parse a usable quantity and unit once for both tier lookup and accounting. Treat an ambiguous row as a missing default, warn on the draft, and retain the explicit envelope path. Cover an actual threshold crossing from a table-derived cap as well as numbered prose.

### 3. Changing a settled doubt can attribute the opposite decision to the user

`src/smooth_research/tree.py:595` stores the draft choice and the user’s words. `src/smooth_research/research.py:265` then merges a later settlement into that flag. Starting with the test fixture’s approved P0, `rl hypothesis drop H1.1` retired it with `settled="drop"`, `decision="go ahead"`, and `answer="doubts as you suggest"` on the same record. Supplying a new `--answer` replaced the quote but still left `decision="go ahead"`.

Record a change of mind as a distinct settlement. Build the current choice and quote together from that settlement, preserve the previous one in history, and leave the new quote absent when none was supplied. Exercise a reversal both with and without a new quote.

## Medium severity

### 4. Reordering targets lets one node’s ceiling silently cover an undecided node

`src/smooth_research/tasks.py:89` infers the whole task envelope from `targets[0]`. All targets are subsequently linked at line 129, checked for a verdict at line 821, and suppressed from the tier reminder once the task exists at `src/smooth_research/inbox.py:591`. With the supplied fixture, `--targets H1.1,H1.1.1` succeeded with the first node’s 0.2 cpu·h, although the second node was undecided. Reversing the same two targets required an explicit envelope.

Limit automatic inheritance to a single target unless the project defines a combined envelope. For a grouped task, keep the existing explicit envelope path and explain the ambiguity. Cover both target orders.

### 5. A concurrent tier revision can precede task creation but miss the new task

`src/smooth_research/tasks.py:158` reads the hypothesis under a separate read lock. Task creation acquires its write lock at line 102. I inserted a second CLI command between those operations to revise H1 from mid to low. History ordered the revision before task creation, yet the task reported inheriting mid and stored 1,000 cpu·h. H1’s current low tier was 0.2 cpu·h.

Resolve the default from the target in the transaction that creates the task, or revalidate the tier there. Preserve the envelope as a snapshot once the task has been created.

### 6. New stage work can reach the coordinator’s records without reaching its session

`src/smooth_research/research.py:202` returns the scientist’s new candidate without a coordinator handoff. With a parent task already present, adding a higher-tier child left the coordinator inbox empty, including after the parent was supported. The candidate appeared in the coordinator pack on a manual read. For a draft-created active child with an undecided tier, finalizing the parent **did** create the expected inbox item, but `research.py:598` selects only `upstream-changed` recipients. The verdict returned no wake or notification. The test at `tests/test_tree_stages.py:183` manually reads the inbox, which masks the missing delivery.

Give the coordinator a derived item for an actionable scientist proposal and notify it from the command that makes the item actionable. Include newly eligible tier items in the verdict handoff. Scheduling remains the coordinator’s decision. Verify delivery with an idle or closed coordinator and the observer stopped.

### 7. Dropping every entry makes a completed tree look unstarted

With one root whose doubt decision was `drop`, both `tree check` and `tree record` succeeded. The request was `recorded`, its decision and approval existed, and zero hypotheses were created. `src/smooth_research/inbox.py:768` then returned `build-tree` solely because the hypothesis list was empty. Following that instruction asks the builder to revisit work the user just closed.

Consult the recorded request or tree decision before deriving the initial build item. Keep a fresh project and an explicit new request actionable. Include a complete drop of the initial tree in the inbox tests.

### 8. The coordinator’s budget instructions point to estimates instead of allocations

`src/smooth_research/cards.py:65` directs the coordinator to `rl status` for use so far and tiers already given out. `src/smooth_research/cli.py:192` reports usage by phase, while line 203 lists only unscheduled hypotheses with a nonempty `cost` and prints that estimate. In the staged fixture, status showed H1 and H1.1 as `not measured` despite their approved ceilings of 1,000 and 0.2 cpu·h. A tiered node with no estimate is omitted from that list altogether.

Show the individual allocations and their units alongside usage, including work outside a phase, or point the card to commands that supply those facts. The coordinator can then make the §2.3 budget decision without an automatic approval rule.

### 9. An early stage release leaves no trace of the unmet gate on the task

The stage rule at `src/smooth_research/cards.py:56` requires a supported parent. In the fixture, creating and releasing P0 while its shared preparation root was still untested returned success with no warning or process flag. `src/smooth_research/tasks.py:271` checks task approval and explicit task dependencies. The stage relationship is a hypothesis edge, so it never enters either check. A later supported verdict can then obscure the order in which work began.

Keep the release successful. Record the observed parent status at release and surface the unmet gate for a staged child, as required for out-of-order work by `AGENTS.md:26`. Use factual wording where an older parent edge has no explicit stage meaning.

## Low severity

**10. The drop event omits the promised quotation.** At `src/smooth_research/tree.py:629`, the `tree.recorded` event contained the key `luck` but omitted the fixture’s words `drop it`. The CLI showed the quote and the sealed draft retained it. A history reader cannot see why the node was omitted as promised by §8. Include the key and quotation in the history output, using the sealed rationale for full text beyond the event summary’s 500-character limit at `src/smooth_research/store.py:266`. Assert the words as well as the key at `tests/test_tree_stages.py:162`.

## Architecture and validation

Reusing primary-parent edges, task envelopes, and usage reminders keeps stage selection with the scientist and scheduling with the coordinator. The optional tier also lets old hypotheses remain readable. The main simplification is to give draft checking, task creation, accounting, and recovery one interpretation of an approved ceiling. The draft parser can also reuse the schema’s tier enum, and the inbox can reuse `research.parent_of`.

`uv run --frozen pytest -q` passed **291 tests**. The new tests cover the ordinary multi-stage draft, a mixed keep/drop decision, parent-supported reminder eligibility, and draft rendering. The reproductions above cover transaction boundaries, recovery, grouped targets, and notification delivery that those assertions miss. Ruff 0.17.6 reported the same 35 diagnostics by rule count on the reviewed Python files at both revisions. `git diff --check` reported one trailing blank line in the design document. No source or tests were edited.
