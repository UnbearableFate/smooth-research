# Frozen project, record format 8

An `rl export` snapshot made on 2026-11-30 by the CLI that writes record format 8 (design 2026-11-30 bugfix
010-012: an attempt keeps its expected duration, when it started running and whether its end was disposed of;
staged code says its layout). The researcher's execute task T-0002 is dispatched, with a shared-filesystem resource
`shared` (connect: local, workspace /shared/ws): ATT-0001-1 registered and never started (layout worktree),
ATT-0002-1 running since 01:00 (its clock started), ATT-0003-1 ended, failed and handled (disposed of its end
observation), and ATT-0004-1 a design-test job of the task worktree's HEAD (layout task-worktree) whose pass was
recorded before its source check could be read (source_check unverified, a source-unverified flag); a question of
the coordinator to the scientist.

Never regenerate or edit it. tests/test_upgrade.py restores it and runs the commands on it, so a later plugin
must keep reading and upgrading it. When the record format changes, add a migration and a new frozen project
next to this one (`schema-<N>/`), and keep this one and the earlier ones.
