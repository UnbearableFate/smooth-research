# Frozen project, record format 10

This snapshot restores the schema 9 fixture, upgrades it to schema 10, and records a dispatch wait on the
active task T-0001. The scientist created RQ-0002, the coordinator forwarded it to the user, and the task
holder ran `rl task block T-0001 --waits-on RQ-0002 --note "the decision determines the next design"`.
The exported project keeps the same identity and the earlier records.
