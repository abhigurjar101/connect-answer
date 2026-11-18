# Restore drill (RB-18)

Drills prove the RPO/RTO claims (20 §9–§11). Production releases are refused when the last
successful single-tenant drill is older than 35 days (`LAST_RESTORE_DRILL_DATE` in the
`connect-release` variable group). All six drill types must pass once before the first
production tenant.

| Drill | Cadence | Pass |
|---|---|---|
| Single-tenant logical restore | Monthly | Within the tier RTO; all checks in step 6 pass |
| Single-tenant PITR | Quarterly | Full procedure below, timed, no undocumented step |
| Full-server restore | Quarterly | Every database present, each at its expected schema revision |
| Control-plane restore | Quarterly | Tenants resolve against the restored control plane; RTO ≤ 30 min |
| Region recovery (backup-based) | Semi-annual | Rebuild from OpenTofu + geo backup (if enabled) meets 4–12 h, or the gap is ticketed |
| Key recovery | Semi-annual | A tenant DEK unwraps from Key Vault and decrypts a known ciphertext |

Never drill against production data in a non-production subscription unless that
subscription has the same PHI controls (ADR-004 §6 rule 5). Use stage, or a restored copy that
stays inside the production boundary and is deleted at the end.

## Single-tenant PITR on Flexible Server

Flexible Server restores a whole server to a new server; one database is then copied back.

1. **Record** start time, operator, scope (tenant key, target time) in the `restore_drill`
   record.
2. **Pick the target.** For a migration rollback use the restore point the fleet runner wrote
   (`pre-migration-<revision>`); otherwise a timestamp. Flexible Server restores to a time;
   note the restore point's timestamp from the runner log.
3. **Restore the server to a scratch server** (same region, private access):

   ```bash
   az postgres flexible-server restore -g rg-connect-<env> \
     --name psql-connect-<env>-drill-$(date +%Y%m%d) \
     --source-server psql-connect-<env> \
     --restore-time "2026-11-17T14:05:00Z"
   ```

   Record the wall-clock time. Add a private endpoint for the scratch server in
   `snet-private-endpoints` (portal or CLI) so a pod in the cluster can reach it.
4. **Dump the one database** from a pod in the namespace (image: the api image, which has the
   PostgreSQL client tools only if the backend adds them; otherwise use
   `postgres:18` mirrored into ACR):

   ```bash
   pg_dump -Fd -j 4 -d "postgresql://<admin>@<scratch fqdn>:5432/t_<key>" -f /restore/t_<key>
   ```

5. **Restore into a staging database** on the live server:

   ```bash
   createdb -h <live fqdn> -U <admin> t_<key>_restored
   pg_restore -j 4 -h <live fqdn> -U <admin> -d t_<key>_restored /restore/t_<key>
   ```

   Re-apply role settings and grants for the tenant roles (`t_<key>_app`, `_worker`, `_ro`,
   `_audit`) as `connect-migrate` does for a new tenant.
6. **Verify**: Alembic revision equals the tenant's `schema_version`; table inventory and row
   counts match the scratch copy; sequences; no `INVALID` indexes; audit chain verifies.
7. **Drill only:** drop `t_<key>_restored`. **Real restore:** suspend the tenant, replay
   pending privacy erasures, swap the databases, reconcile the gap, resume (see
   [data recovery](data-recovery.md)).
8. **Delete the scratch server** and its private endpoint.
9. **Record** per-phase wall-clock times, pass/fail, findings and any runbook edits. On pass,
   update `LAST_RESTORE_DRILL_DATE`.

## Single-tenant logical restore

Same as steps 4–9, starting from the tenant's latest logical dump in the backup container
instead of a scratch server.

## Control-plane restore

Restore the server as in step 3, point a scratch api deployment (`CONNECT_CONTROL_PLANE_DATABASE_URL`
at the scratch server) at it, and resolve three tenants by host. RTO ≤ 30 minutes.
