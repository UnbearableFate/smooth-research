# Frozen project, record format 9 (PROVISIONAL until the first build that writes format 9 ships)

An `rl export` snapshot of `schema-8` upgraded in place by the plugin that introduces record format 9 (LatticeDB 0.18;
design 2026-12-01): the project has its random `project_id` and, as every project upgraded in place, no
`branch_prefix`.

Provisional: schema 9 is settled all at once (design 2026-12-01, 11). Until no build that writes it has been
released, this sample is regenerated when the writers of the new fields (`Task.deliveries`, `Session.
needs_decision_id`, `Attempt.namespace`) are in, so that it shows them. From the release on, never regenerate or edit
it: a later plugin must keep reading and upgrading it, and a later format is schema 10 with its own sample.
