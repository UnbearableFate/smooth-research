# Frozen project, record format 9 (released with 0.8.0, build 90d25d17c4ca0b84, 2026-12-01)

An `rl export` snapshot of `schema-8-delivered` (a schema 8 project with a delivery waiting) upgraded in place by the
plugin that introduces record format 9 (LatticeDB 0.18; design 2026-12-01), then written to by the writers of the new
fields: the project has its random `project_id` and, as every project upgraded in place, no `branch_prefix`; T-0002 was
delivered a second time (`Task.deliveries` holds the first, backfilled from the schema 8 fields, and the second); one
attempt was made after the upgrade (`Attempt.namespace` is the project id); a researcher session stands at a dialog
(`Session.needs_decision_id` names the `session.dialog` event, `needs_decision_sig` the screen it is). The script that
made it is `tests/fixtures/projects/make_schema_9.py`.

Frozen: schema 9 was settled all at once (design 2026-12-01, 11) and a build that writes it was released on
2026-12-01 (0.8.0). Never regenerate or edit this sample (`make_schema_9.py` shows how it was made): a later plugin must
keep reading and upgrading it, and a later format is schema 10 with its own sample.
