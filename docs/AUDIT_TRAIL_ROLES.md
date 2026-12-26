# The audit trail's two database roles

The trail is append-only only when the process that serves requests is not the role that owns
the table. An owner keeps every privilege and a superuser bypasses grants, so no `REVOKE` can
stop either from rewriting an audit row. The application refuses to start when its database
role owns `audit_logs` or is a superuser, and names the fix.

## Fresh install

`scripts/db_roles.sql` creates `nexora_migrate` (owns the schema, runs migrations) and
`nexora_app` (serves requests, holds `SELECT` and `INSERT` on the audit tables and no `UPDATE`
or `DELETE`). Point `MIGRATION_DATABASE_URL` at `nexora_migrate` and `DATABASE_URL` at
`nexora_app`.

## Existing single-role install

Run `scripts/upgrade_to_two_roles.sql` during a maintenance window. It creates the two roles,
reassigns ownership of every table and sequence to `nexora_migrate`, grants `nexora_app` row
access, and revokes `UPDATE`/`DELETE` on the audit tables. The running process keeps serving
while the statements run, but it is still connected as the old owner; switch the two URLs and
restart. Until it restarts, the app is still the owner and the trail is still editable; after
the restart it refuses to start if either URL still points at the owner.

## The anchor

`python -m app.cli audit-checkpoint` records the verified trail's row count and last seal. The
verifier reports when no checkpoint exists, because without one a deleted tail is invisible.
A role that can `INSERT` checkpoints can forge one that matches a shortened trail; the role
split stops `UPDATE` and `DELETE`, not a determined writer with `INSERT`.

## What the startup check covers, exactly

`audit_append_only_status` reads `audit_logs` only. The checkpoint table is protected by the
same grants (both SQL files revoke UPDATE and DELETE on it), but the check does not read it, so
the guarantee the check enforces is about the trail itself, not about the checkpoint row. A
role that can INSERT checkpoints can forge one that matches a shortened trail - the verifier
names that limit, and no grant removes it. `audit_chain_head` is a single row the serving role
must UPDATE to advance the head, so it is deliberately not append-only for the serving role.

On a fresh install the audit revoke comes from the `20261236auditgrant` migration, not from
`scripts/db_roles.sql` (which runs before the schema exists and only re-applies it when it does).

The anchor is inert unless something runs it: schedule `python -m app.cli audit-checkpoint`
from cron, hourly or daily, and keep its output. A checkpoint nobody writes protects nothing.
