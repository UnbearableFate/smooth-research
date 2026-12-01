# Frozen project, record format 9 (PROVISIONAL until the first build that writes format 9 ships)

An `rl export` snapshot of `schema-8-delivered` (a schema 8 project with a delivery waiting) upgraded in place by the
plugin that introduces record format 9 (LatticeDB 0.18; design 2026-12-01), then written to by the writers of the new
fields: the project has its random `project_id` and, as every project upgraded in place, no `branch_prefix`; T-0002 was
delivered a second time (`Task.deliveries` holds the first, backfilled from the schema 8 fields, and the second); one
attempt was made after the upgrade (`Attempt.namespace` is the project id); a researcher session stands at a dialog
(`Session.needs_decision_id` names the `session.dialog` event, `needs_decision_sig` the screen it is). The script that
made it is `tests/fixtures/projects/make_schema_9.py`.

Provisional: schema 9 is settled all at once (design 2026-12-01, 11). Until no build that writes it has been
released, this sample is regenerated when the writers of its fields change, so that it shows them. From the release
on, never regenerate or edit it: a later plugin must keep reading and upgrading it, and a later format is schema 10
with its own sample.
