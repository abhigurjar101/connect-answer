# Data recovery

PostgreSQL runs on Azure Database for PostgreSQL Flexible Server with 35 days of automated
backups (point-in-time restore) and, in production, zone-redundant HA. Blob Storage keeps
versions, 30 days of soft delete and 29 days of point-in-time restore.

## One tenant's data was damaged

1. Suspend the tenant so no more writes land (`POST /control/tenants/<key>/suspend`).
2. Follow the PITR procedure in [restore drill](restore-drill.md), steps 2–6, with the real
   target time.
3. Replay pending privacy erasures against the restored database before anyone can read it.
4. Swap: rename `t_<key>` to `t_<key>_damaged`, `t_<key>_restored` to `t_<key>`; re-apply role
   settings and grants; keep the damaged copy until the gap is reconciled.
5. Reconcile writes between the target time and the suspension, per table, and record the
   decision.
6. Resume the tenant.

## The whole server is lost or corrupted

Zone failure is handled by HA failover without action. For corruption, restore the server to a
new server at the target time (`az postgres flexible-server restore`), update the
`connect-*-database-url` secrets in Key Vault to the new host, and restart the hosts
(`kubectl -n connect-<env> rollout restart deployment`). Readiness turns green when the control
plane and platform databases answer.

## Blob objects deleted or overwritten

Restore a previous version or undelete within the soft-delete window (portal, or
`az storage blob undelete` / `az storage blob copy start` from a version id). For a large set,
use the account's point-in-time restore for the affected prefix.
