# Frozen physical databases, record format 8, written by LatticeDB 0.15.0

The files of a project's `research/state/` as the 0.7.0 plugin (record format 8, LatticeDB 0.15.0) leaves them. The
records are those of `tests/fixtures/projects/schema-8` (restored by `snapshot.restore` with the 0.15.0 engine on
2026-12-01); its config and sealed objects are the ones in that directory.

- `clean/`: the database after a normal close (`research.lattice` and its write-ahead log, which holds only the header).
- `wal/`: the same, then one more transaction (an event `fixture.wal`, data_version 24) committed and the process
  killed (SIGKILL) before it closed the database, so the transaction is only in `research.lattice-wal`. A read-only
  open does not see it (data_version 23); a read-write open replays it (24). `tools/make_wal_fixture.py` made it.

Why they exist: LatticeDB 0.18.1 (record format 9) writes a file that 0.15 cannot open. The switch from format 8 to 9
(design 2026-12-01 section 2.2) backs these files up first, and the tests check that the backup is byte-for-byte the
file the old engine wrote and that the old engine still opens it. A JSON snapshot cannot show either.

Never regenerate or edit them; a LatticeDB 0.18 writer would make them useless for this purpose.
