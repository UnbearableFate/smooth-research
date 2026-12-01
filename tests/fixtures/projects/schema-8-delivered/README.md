# Frozen project, record format 8, with a delivery waiting to be accepted

Written by the 0.7.0 code (commit 1d6823e, record format 8, LatticeDB 0.15.0) with the test flow of that time, exported
with `rl export`: a hypothesis task T-0001 (active), an execute task T-0002 **delivered** (not accepted) with its two
registered outputs (one `reusable` text, a `state_note`, limitations and a conclusion in its own fields, and no
`deliveries`: that list is schema 9), its evidence EV-0001 and results, and a follow-up T-0003 that waits on T-0002
(no branch yet).

Why it exists: a task delivered before the upgrade holds its one delivery in the fields of the Task. Delivering it again
after the upgrade (design 2026-12-01, D1) must keep that first delivery readable (`Task.deliveries`), and a reference
to its outputs must still count as registered. The absolute `worktree` paths in it are those of the run that made it
(a pytest temporary directory): nothing reads them.

Never regenerate or edit it.
