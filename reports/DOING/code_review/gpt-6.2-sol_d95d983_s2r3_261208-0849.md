# Stage 2A merge direction review · round 3 · d95d983

**Changes requested.** Four findings reproduce with sequential CLI commands under section 3.2. The route fast-forward can overwrite local output. Route delivery can omit an accepted child, and a pending child check can direct a successful revert to the route after its code has reached mainline.

## 1. High · Accepting a child can overwrite ignored output in the scientist’s worktree

`gitops.move_target` runs `git merge --ff-only` at `/home/yu/workspace/smooth-research/src/smooth_research/gitops.py:495`–`513`. Git’s default permits the fast-forward to replace ignored files. This affects the scientist’s active checkout as soon as a child is accepted.

**Reproduction.** Release route T-0001 and create prep T-0002. Commit `report.json` on T-0002 and deliver it. On T-0001, commit an ignore rule for `report.json` and write local experiment output at that path. Confirm that `git check-ignore report.json` matches and the worktree is clean in `git status --porcelain`. Accept T-0002 as the scientist. Acceptance succeeds and the child’s committed report replaces the scientist’s output.

Pass `--no-overwrite-ignore` when fast-forwarding the route checkout and use the existing checkout-conflict guidance. I ran the same case with that Git option. The command preserved the output, and moving the output aside let the same delivery be accepted on retry.

## 2. High · A route can publish a scratch snapshot that omits an accepted child

`_branch_warning` at `/home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1011`–`1023` now identifies a branch mismatch to the person delivering. `_deliver_scientist` still saves the worktree’s HEAD as the route snapshot at lines 1707–1709 and 1757–1764. The warning reaches only that command’s caller. The coordinator receives the stored conclusion and flags through `/home/yu/workspace/smooth-research/src/smooth_research/inbox.py:988`–`1001`. Since the child already has state `accepted`, the `open-children` check says nothing about its absence from the snapshot.

**Reproduction.** Deliver a child adding `child-only.txt`. In the route worktree, switch to a new branch `scratch` and commit `scratch-only.txt`. Accept the child as the scientist. Its file is now present on the route ref. Deliver the route from that same checkout. The delivery prints the scratch warning, but the coordinator’s `hypothesis-conclusion` item does not carry it or identify the missing child. Accept the route as the coordinator. Mainline contains `scratch-only.txt` and lacks `child-only.txt`.

Snapshot the route’s named ref when delivering the whole route. Say which commit was recorded and identify a different checkout HEAD so the scientist can bring wanted commits onto the route and redeliver.

## 3. High · A child’s failed merge check can direct a revert to a branch that has already been published

Route delivery checks only child state for `open-children` at `/home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1747`–`1749`. It can advance to mainline with an accepted child’s merge check still due. Then `merge_check` and `revert_command` at `/home/yu/workspace/smooth-research/src/smooth_research/inbox.py:458`–`494` and `:1498`–`1516` use the historical `merge_into` as the place to fix the failure. Testing a subsequent mainline repair also leaves the original failure in the inbox because `tasks.test` observes the old route tip and `merge_state` filters to that destination, at lines 557–560 and 961–974.

**Reproduction.** Give a child the done check `test ! -f incompatible.txt || test -f repair.txt`. Test and deliver the child with its own `child-only.txt`. Commit `incompatible.txt` on the route, then accept the child. Its combined merge has an untested flag. Finalize a stop decision, deliver the route, and accept it as the coordinator. The coordinator’s delivery item gives no indication of the due merge check. Run the child’s test and execute the Git revert from its `merge-failed` item. The revert succeeds on the route worktree and removes `child-only.txt` there. Mainline still contains the child’s change and `incompatible.txt`. In a separate run, adding `repair.txt` on mainline and passing the same test at its new tip left the route’s failed check open.

Surface outstanding child merge checks to the coordinator at route delivery. Keep `merge_into` as the historical destination. For a check still pending after publication, name the mainline repair and retest when Git confirms mainline contains the child merge, and credit the corresponding mainline result. This is guidance for an existing check and needs no acceptance gate or new route test.

## 4. Medium · Cancelling a route after delivery can publish its inherited work through a child without warning

`_deliver_work` computes the inherited-commit note at `/home/yu/workspace/smooth-research/src/smooth_research/tasks.py:1629`–`1642`. `_merge` chooses a destination again at lines 1835–1852, while the acceptance item at `/home/yu/workspace/smooth-research/src/smooth_research/inbox.py:603`–`625` gives no warning about the changed destination or payload.

**Reproduction.** Commit `route-only.txt` on T-0001, then create T-0002 from that branch. Commit `child-only.txt` on T-0002 and deliver it while T-0001 is active. Cancel T-0001 as coordinator. Read and follow the scientist’s `task-conclusion` item. Accepting T-0002 publishes both files to mainline. Neither the original delivery nor the acceptance item warns that the route’s work will go with the child.

The cancellation and acceptance belong to different roles even on a single-user project. Show the scientist the inherited work at the point of acceptance using the delivered commit and the live destination. Keep the delivery and full-history merge available.

## Round-two recheck and validation

- The tip filter held in the original cross-destination scenario through the CLI. A route-only passing test stored the route in `into`, and the recorded failure at the mainline merge still decided the check. The focused suite also exercised old `mainline` observations and format-12 upgrade.
- Interrupting immediately after the actual route fast-forward, publishing the route, deleting its ref, and retrying preserved the child’s original merge SHA and `merge_into`. Mainline HEAD stayed at the published route acceptance. The post-merge-hook ancestry check, acceptance with a missing worktree directory, and best-effort inherited-commit note with detached mainline all passed their focused regressions.
- The revert path change works when the first alternate directory is available. Two probes still produced a Git error before the revert. With the route checkout deleted directly on disk, the emitted command reuses its missing but registered path. With the normal directory on `scratch` and `-revert` also occupied, the emitted command picks that occupied directory. Both are visible errors in fallback guidance with ordinary Git recovery, below the threshold for a separate finding.
- The two declined interleavings from round two are below this review’s threshold. The before-move interruption leaves an unfinished child that route delivery flags, and the other ordering requires one scientist’s route delivery to overlap its own child acceptance. The cancellation case above needs neither an interruption nor overlapping commands, and the scientist has to decide what to publish after a coordinator’s cancellation.

All 226 tests across 11 focused repository modules passed. Ten temporary Git and CLI probes passed their assertions, including reproductions of the failures and the Git option tested in finding 1. Ruff’s F checks passed for the four reviewed source modules. The broader Ruff check also flagged a placeholder-free f-string in the existing test at `/home/yu/workspace/smooth-research/tests/test_merge_target.py:354`.

The recorded destination and candidate-before-move design cover the integration history and recovery. The gap is between that history and the facts needed for the next operation. Reuse ref resolution for the route snapshot and distinguish the original integration branch from where published code must now be repaired. The highest-value regression tests are ignored output at a route fast-forward, the coordinator’s acceptance of a switched checkout’s delivery, and a failed child check after route publication.
