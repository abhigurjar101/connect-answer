# Hybrid keys for high-volume tenant tables

**Status: Decided.**

SQL Server sorts `uniqueidentifier` by the last bytes, so a UUID version 7 clustered primary key inserts at a random page. High-volume tables keep `id` (UUID version 7) as a nonclustered primary key and add `seq BIGINT IDENTITY` as the unique clustered index.

The tables are `audit_entry`, `field_change`, `change_set`, `change_history_stage`, `outbox_message`, `inbox_message`, `notification_item`, `communication_delivery`, `webhook_delivery`, `webhook_inbox`, `report_delivery`, `report_execution`, `report_export_job`, `document_ai_job`, `idempotency_record`, `user_session`, and `workflow_instance`.

Every other tenant table keeps a clustered `id` primary key. Foreign keys and APIs still use `id`. `seq` is not mapped in EF and is not returned by the API.

Rejected: a `bigint` primary key, because callers mint ids before insert (outbox, idempotency, cross-module references). Rejected: a SQL-Server-ordered GUID, because the values would stop being UUID version 7.
