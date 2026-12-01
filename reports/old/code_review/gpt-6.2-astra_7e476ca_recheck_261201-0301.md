# 010–012 recheck, series 3 round 3

**Hold release for two fixes.** A resource-scoped sync can still publish another resource’s candidate commit. Cleanup can still delete a replacement worktree’s Git index if forgetting the original entry succeeds but recording that success fails. Both failures occurred in disposable repositories through the printed commands.

Reviewed `11fd37e..7e476ca` against the round‑2 report and design §10.12. Source locations are relative to `src/smooth_research/` at `7e476ca`.

## Required before release

1. **High · Candidate selection still crosses resource boundaries (round‑2 #1).** With one outstanding candidate, following the new `rl compute sync shared` instruction correctly published only to A. I then used two pending legacy merge tests on distinct tasks, with migrated snapshot placements naming resources A and B and a distinct candidate commit for each. Following A’s printed command published **both** candidate refs to A. B’s candidate commit was reachable there. The command scopes the destination, but `_wanted(tx)` supplies every pending candidate to the loop for that destination. Use the recorded attempt placements when selecting candidates to publish or retire, or have the attempt’s instruction publish just its own verified ref. The regression test needs two candidates as well as two repositories. `compute.py:694–697,962–989`, `tasks.py:1330–1338`

2. **High · The deletion and the “forgotten” marker are separate writes (round‑2 #2).** The new test proves a replacement survives once the marker line exists. I injected failure in the marker append immediately after a successful `forget`. Cleanup returned an error and retained the marker. An ordinary `git worktree add` then created a working replacement at the vacant path. Retrying cleanup returned success, deleted the replacement’s administration directory and index, and left its files unable to pass `git status`. An interruption between the two writes leaves the same state. Make the retry safe even when the append never happened. Before deleting an entry, preserve it if a live replacement points to it, and retain ambiguous state for inspection. Keep the before-append and after-append cases as separate tests. `compute.py:463–473,491–495`, `tests/test_staging.py:411–416` (repository root)

## Nonblocking findings and hardening

- **Medium · Unavailable Git metadata can still produce a false cleanup success (round‑2 #3).** A failed move or emptying operation now preserves the marker and retries successfully. When the repository path temporarily disappeared, cleanup reported success and left a stale registration. I saw the same outcome with the repository present but its worktree administration directory or its `gitdir` file unreadable. After restoring a temporarily missing repository, the first staging failed and the second succeeded. That bounded recovery keeps this below the release blockers. Preserve the marker when an expected registration cannot be inspected, and distinguish that state from confirmed removal. `compute.py:463–473,491–495`
- **Low · The moved-directory identity check is conditional.** A replacement with a different inode was preserved while `.id` existed. With `.id` missing, the same empty replacement reached the recursive-operation branch. I stopped the script at that branch. Require a readable matching identity before recursively emptying anything. Once the marker says “forgotten”, an empty-directory removal is sufficient. `compute.py:479–496`
- **Low · A fully up-to-date sync still reports a changed destination in JSON (round‑2 #6).** A second identical sync returned the same `pushed` entry as the first. Its human summary correctly said “already on”, and it emitted no second event. The mixed success/rejection and mixed changed/up-to-date cases both reported the correct changed destination. To fulfill §10.12’s changed-only contract, return an empty `pushed` list on a complete no-op and preserve host commit verification independently. `compute.py:1049–1058,1066–1072`

## Closed findings and validation

- **#4 closes.** A first refuting result marked the decision based on evidence citing the attempt. The earlier-result and duplicate-import cases also passed.
- **#5 closes.** Split remotes no longer produced the false “Already on” instruction. The generated lease read and updated the intended push endpoint, including replacement of a divergent candidate.
- **#7 closes for the reported failure.** Neither the ordinary push diagnostic nor the candidate-listing diagnostic retained the harmless query value in the literal or percent-decoded cases.

All **491 repository tests passed**, along with **33 independent disposable checks** covering the prior cases, failure boundaries and controls. Ruff checks `E9,F63,F7,F82` and `git diff --check 11fd37e..7e476ca` passed. The Git and shell checks ran locally. Filesystem outages and write failures were simulated.
