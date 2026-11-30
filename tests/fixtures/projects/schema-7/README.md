# Frozen project, record format 7

An `rl export` snapshot made on 2026-11-30 by the CLI that writes record format 7 (the llm-opt bugfix design:
acceptance only merges, no test at delivery or acceptance; flags carry what they are about; a finding may be
closed in a later round). The researcher's execute task T-0002 tested in its worktree (a test record naming the
mainline) and delivered (tests/flow.py, `delivered`); a prep task T-0003 whose first design round RV-0002 ended
with a finding open, closed by the next round RV-0003 (`closed_in`), delivered untested and accepted (an
`untested` flag about the merge commit, a merge-check to-do left open); T-0002 accepted; a question of the
coordinator to the scientist.

Never regenerate or edit it. tests/test_upgrade.py restores it and runs the commands on it, so a later plugin
must keep reading and upgrading it. When the record format changes, add a migration and a new frozen project
next to this one (`schema-<N>/`), and keep this one and the earlier ones.
