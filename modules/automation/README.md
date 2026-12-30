# Automation scheduling v1

Install `./agent-service/tubelight_automation` with Python 3.10+, croniter
and timezone data. Run `bash modules/automation/check.sh` with uv for the
[standalone consumer](consumer.py). No credentials, network or running clock
are needed after installation.

Pass an aware datetime into `due(cron, now, zone, active_from)`. The result
is an Occurrence with an aware slot and late flag, or None for invalid cron
syntax, expired slots or slots before activation. Unknown zones use UTC as in
the hosted scheduler. Naive clocks or invalid activation times raise ValueError.
Elapsed time uses absolute timestamps across daylight saving transitions.

Use `receipt(owner, rule, kind, key)` with the slot ISO string or verified
delivery ID. The v1 UUID format preserves existing receipts without migration.
Empty components raise ValueError. The caller must enforce uniqueness in
durable storage. The package does not run a scheduler, lease work, change
stored rules or retry external actions. Tubelight retains those responsibilities.
