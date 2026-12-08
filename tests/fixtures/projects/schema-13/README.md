# Frozen project, record format 13

Made by this version's writers (make_schema_13.py): a route (T-0001) whose execute task (T-0002) is accepted into the
route's branch (`Task.merge_into`, and `target_tip` in its test records), and the route then accepted into the mainline
(no `merge_into`); the experiment's manifest has a `cleanup`, and the attempts of T-0002 carry `Attempt.cleanups` (one
run as the manifest says, one run another way: `ran`).
