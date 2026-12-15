# Audit trail: complete, readable, tamper-evident, never in the way of a save

Status: design for the architect, 15 Dec 2026 (replaces the 14 Dec draft). Discussion only; nothing here is built. It changes D37 (blueprint-adoption) and fills blueprint capability matrix §6 (`10-base-capability-matrix.md`) and data protection §8 (`19-data-protection-and-compliance.md`).

The old system's audit approach is discarded. The old screens were used only to understand how much the client expects: a patient-level and an order-level history that shows every field change, at every level below the patient, with old and new values, who and when.

## 1. What the client needs, read from the old screens

What the old screens get right, and we keep as requirements:

- A history tab on the **patient** that covers everything under the patient (demographics, addresses, insurances, orders, notes, documents), and one on the **order** that covers everything under the order.
- Field-level detail: field, old value, new value, who, when.
- An "area" per row (Patient Information, Insurance Verification, Order Document, Order Notes), filterable, groupable, sortable, exportable.

What makes them unusable, and the new design must fix:

| Seen on the screens | Why it is wrong | Fix in this design |
|---|---|---|
| `Document Status 1401 → 1403`, `Order Type 891`, `Relationship 4704`, `Assign To 567`, `Branch Office 24 → 33` | Foreign keys shown as ids. Meaningless to a user | Every reference field stores its **label as it was at that moment** next to the id (§5) |
| `SSN e0GJNRsJ4iB6YYHXxTpRcA==` | Ciphertext shown as a value; leaks that a value exists and looks broken | Sealed fields show "changed" or a mask; values open only with a permission, and the opening is logged (§9) |
| `VERSION 0`, `PATIENT_ID 76`, `ORDER_ID 295`, `ORDERING_PHYSICIAN_ID 28`, `Deleted NO` | Technical columns treated as business fields | Technical columns are never audited as fields; soft delete becomes "Removed"/"Restored" (§6) |
| `Weight 20000` (shown elsewhere as 200.00), `Height 7140` | Raw storage format, not the value the user typed | Each field has a type and format; values are shown as the user sees them (§6) |
| 15 rows for one new insurance, all "Add", same second | One save is split into unrelated rows | One **event** per save per record, collapsed by default (§8) |
| "Insurance Verification · Start Date" with no policy named | Which of the patient's three insurances? Which order item? | Each change names its record: "Insurance Aetna (Primary) › Start date" (§7) |
| "System, System" | No idea which job, interface or AI did it | Actor, source channel, on-behalf-of and AI attribution (§10) |
| No reason, no view log | HIPAA asks who **saw** PHI, not only who changed it | PHI read log and disclosure log (§11) |

The old system also ran a deadlock-prone, slow capture and was off for most clients. Our current replacement has the same flaw in a new form: `audit_entry`'s insert trigger takes a tenant-wide advisory lock until commit (t_0004). And `record_changes` (t_0082) sees only ORM rows, while modules write through about 600 Core/raw statements. Neither is kept as is.

## 2. Standards this design is held to

| Source | What it requires | Where it lands |
|---|---|---|
| HIPAA Security Rule §164.312(b) Audit controls | Record and examine activity in systems holding ePHI | All four streams (§4) |
| §164.312(c)(1) Integrity, §164.312(c)(2) | Protect ePHI from improper change; a way to detect it | Sealing ledger (§12) |
| §164.316(b)(2) | Keep required documentation six years | Retention (§14) |
| §164.528 Accounting of disclosures | On request, list disclosures of a patient's PHI outside treatment, payment and operations | Disclosure log (§11) |
| ONC certification §170.315(d)(2) auditable events and tamper-resistance, (d)(3) audit report, (d)(10) auditing actions on health information; content per **ASTM E2147-18** | Date/time, patient, user, device/source, action (add, change, delete, query/view, print, copy/export), data touched; audit cannot be turned off by users; tampering detectable | Field set of every stream (§4); a tenant cannot switch audit off (§6) |
| NIST SP 800-53 AU-2, AU-3, AU-9, AU-10, AU-11 | Defined events, record content, protection, non-repudiation, retention | Same; signed checkpoints for AU-9/AU-10 |
| HL7 FHIR R4 **Provenance** and **AuditEvent**, IHE **BALP** (Basic Audit Log Patterns) | Interoperable shape for "who changed what" and "who accessed what" | Our rows map one to one onto these for export (§13) |
| CMS DMEPOS supplier standards (42 CFR 424.57) | Keep order and delivery documentation seven years | Retention minimum seven years (§14) |
| ALCOA+ (attributable, legible, contemporaneous, original, accurate, complete) | The quality bar auditors use | "Legible" is why ids become labels; "contemporaneous" is why labels are frozen at write time |

We are not an EHR seeking ONC certification, but we design to its audit criteria: payers, accreditors (ACHC, The Joint Commission, CHAP) and enterprise customers ask for them.

**Depth this means.** For every change: who (person, on-behalf-of, AI agent), what (record, field, old, new, in words), when (UTC, shown in the tenant's time zone), where from (screen, API, interface, job, device), why (reason, when the field requires one), which patient. For every PHI view, print, export, fax or download: who, which patients, what, purpose. All of it captured in the same transaction as the work, none of it editable, all of it provably complete.

## 3. How the industry does it, and what we take

| Approach | Who uses it | Good | Bad for us | Take |
|---|---|---|---|---|
| Field history per object, admin picks the fields | Salesforce Field History / Field Audit Trail, Dynamics 365 auditing | Per-entity and per-field switches; lookups shown by **name**; users read it without help | Flat per record; no roll-up to a parent; app-level only | Per-field policy; names, not ids |
| Access log + change log, separate | Epic (Access Log, audit trail reports), Cerner | Views and changes are both first class; patient-level "who looked" report | Proprietary | Two streams, one patient view |
| Aggregate commits with object paths | JaVers (Java), Hibernate Envers | One commit = one save; changes addressed by path (`Order/123#items/E0601/quantity`) | ORM-only; misses raw SQL | Event per save; path per change |
| Ledger / batch sealing | Azure SQL Ledger, AWS QLDB, Trillian-style logs | Tamper evidence without serialising writers | Not a history model by itself | Sealing (§12) |
| Event sourcing | Banking cores, some EHR modules | History **is** the data | Rewrite of every module; reads need projections | No |
| System-versioned temporal tables (SQL:2011) | SQL Server, MariaDB; Postgres via extension | "Record as of date" for free | Postgres has no native support; doubles writes; no who/why; diffs and labels computed at read time | Give "as of" another way (§8) |
| CDC from the WAL (Debezium, wal2json) | Analytics feeds | Catches everything, free on the write path | After commit; actor lost; one slot per tenant database, WAL can fill a shared server's disk | Later, for analytics only |
| Row capture in the database (triggers) | PostgreSQL-Audit (Kvesteri), pgMemento, Supabase `supa_audit` | Same transaction; catches ORM, Core, raw SQL and psql fixes | Raw rows, ids, no meaning; usually generic and slow | **Capture layer**, made fast and given meaning |

**Recommendation: a hybrid in three layers.** Capture facts in the database, freeze their meaning at the moment of writing, present them as stories.

1. **Capture**: generated statement-level triggers on each audited table, same transaction, no shared lock. Catches every write path.
2. **Meaning, frozen at write**: the policy tells the trigger, per field, its label, type and how to name a referenced row. The trigger stores the id **and** the label of the time, the record's own label, and every parent it belongs to (order, patient).
3. **Presentation**: the API groups changes into events, joins the app's own action ("Approved the order"), formats values, masks PHI, and serves patient-level and order-level timelines, a flat grid for export, and FHIR export.

The app keeps writing semantic actions (`AuditLog.record`, call sites unchanged); the database guarantees nothing is missed. Neither alone is enough: app-only misses raw SQL, database-only cannot say "approved".

## 4. Four streams, one sealer

| Stream | Table | Written by | Answers |
|---|---|---|---|
| Actions | `audit_entry` (kept name) | The app, `AuditLog.record` | "Ann approved order 295", "Bob granted a role", "Eligibility check ran" |
| Changes | `audit_transaction`, `change_event`, `field_change`, `change_subject` | Generated trigger per audited table | "Insurance Aetna (Primary): status Pending → Active" |
| Access and disclosure (low priority, last) | `record_access` | The app, in the request's own transaction | "Carol opened patient 76's chart", "Fax of the delivery ticket sent to Aetna" |
| Seals | `audit_block`, `audit_checkpoint` | The sealer job, one per tenant | "Nothing above was changed or removed" |

### A generic framework, not a patient feature

Nothing in the capture, storage or viewer knows about patients or orders. Patient and order are just the first two **subject types**; inventory items, claims, vendors, order types, users, roles and every admin setting use the same framework. A module joins by declaring its tables in its own `infrastructure/history.py` and attaching them in a migration; it writes no audit code of its own.

The change stream is split into four narrow tables, so each read touches only what it needs:

| Table | One row per | Holds | Main index |
|---|---|---|---|
| `audit_transaction` | Save (database transaction) | Actor, on-behalf-of, impersonator, source, screen, correlation id, reason, `txid`, time | `(txid)`, `(actor_id, occurred_at DESC)` |
| `change_event` | Record changed in that save | Transaction id, entity type, entity id, op (create/update/remove/restore), area, frozen record label and path | `(entity_type, entity_id, occurred_at DESC)`, `(transaction_id)` |
| `field_change` | Field changed on that record | Event id, field code, value type, old/new value, old/new label, or sealed old/new | `(event_id)` |
| `change_subject` | Root the event belongs to | Event id, subject type, subject id (patient, order, inventory item, claim, order type …) | `(subject_type, subject_id, occurred_at DESC)` |

Actor data is written once per save, not once per field. A subject's history is one index range on `change_subject`, then the events and their fields by key. The viewer is one API, `GET /history/{subject_type}/{subject_id}`, and one shared UI component placed on every screen that needs a history tab.

All are insert-only, partitioned by month on `occurred_at`, BRIN on `occurred_at`, primary key `(id, occurred_at)`. The app role has INSERT and SELECT only; refuse-triggers block UPDATE, DELETE and TRUNCATE. Every row carries `txid xid8 NOT NULL DEFAULT pg_current_xact_id()`: groups one save, orders the sealer commit-safely, and serves as the paging cursor. No writer reads or locks another writer's row.

## 5. Ids become words: labels frozen at write time

The central fix for the screens. For every reference field the trigger stores the id and the label **as it was when the change happened**.

**Why at write time, not read time.** Read-time lookup shows today's name for yesterday's change: a document status renamed from "Pending" to "Awaiting signature" rewrites history; a deleted lookup row shows nothing. An audit record must say what the user saw then (ALCOA "original"). Salesforce and Dynamics store the name with the id for the same reason. We keep both: the id for filters and joins, the label for people.

**How the trigger gets it.** The policy declares each reference field and how to name its target:

```python
# modules/orders/infrastructure/history.py  (declared next to the tables; table and columns illustrative)
AuditedTable(
    "orders_documents", entity="order_document", area="Order Document",
    label="{display_name}",                       # names the record itself
    subjects={"order": "order_id", "patient": "patient_id"},
    fields={
        "document_type_id":  Ref("reference_records", label="{label}"),
        "status_id":         Ref("reference_records", label="{label}"),
        "assigned_to":       Ref("app_user", label="{last_name}, {first_name}"),
        "uploaded_on":       Date(),
        "comments":          Text(mode="sealed"),
        "file_name":         Text(),
        "deleted_at":        SoftDelete(),
    },
)
```

At `audit.attach()` the runner **generates** a plpgsql capture function for that table from its policy: static SQL with one `LEFT JOIN` per reference field against the transition tables, so the planner caches it and a bulk update of 5 000 rows is a few `INSERT … SELECT` statements. No `to_jsonb` diff, no dynamic SQL at run time. When a policy changes, the fleet runner regenerates the function in a forward-only migration. Reference targets are looked up by primary key; the cost is one index probe per changed reference value, measured in the first slice (§15).

A reference to another patient-bearing record (for example the patient's emergency contact, or a referring physician's name) is labelled like any other; if the label is PHI, the field is `sealed` and its label is sealed with it.

**Coded values.** HCPCS and ICD fields store code and description ("E0601 · CPAP device"); enums store their display text from the code's own catalogue; booleans show Yes/No.

## 6. Policy: what is audited and how it looks

One policy per audited table, declared in code by the owning module, synced by the fleet runner into each tenant's `audit_policy` (like the permission catalog, D35).

| Table level | Meaning |
|---|---|
| `entity`, `area` | What the record is and which section it belongs to ("Insurance Information", "Order › Delivery") |
| `label` | Template that names the record: "{payer_name} ({rank})", "Item {hcpcs_code}" |
| `subjects` | Every root this row belongs to, each by a column on the row (§7) |
| `reason_required_for` | Fields or ops that need a reason (DOB, payer, delete) |

| Field kind | Stores | Shown as |
|---|---|---|
| `Text`, `Number(scale, unit)`, `Money`, `Date`, `DateTime`, `Bool`, `Enum` | Typed value | Formatted as the screen formats it ("200.00 lb", "Yes", "07/31/1970") |
| `Ref(table, label)` | Id + label of the time | The label |
| `Code(system)` | Code + description | "E0601 · CPAP device" |
| `sealed` modifier | Encrypted value (§9) | "Changed", or the value to holders of `audit.history.read_phi` |
| `changed_only` | Nothing but the fact | "Changed" |
| `SoftDelete()` | Op | "Removed" / "Restored" event, not a field |
| `ignore` | Nothing | Not shown |

Never audited as fields: primary keys, the parent and subject foreign keys (they are context, not data), `version`/`row_version`, `created_at/by`, `updated_at/by`, `tenant_id`, counters, search vectors.

**Defaults are safe.** A column the policy does not mention is captured as `changed_only` and flagged by the `add-migration` check, so it is never missed and never leaked. A tenant may turn optional fields from `changed_only` up to `sealed` or `value` (if not PHI), add reasons, and rename display labels; it may never turn audit off for a table or a required field. That keeps the old per-entity switches the client liked without letting audit be disabled (ONC d(2)).

## 7. Every level rolls up to the patient and the order

A patient has 15 to 20 related tables and some go three levels deep (patient → order → item → mask selection; patient → order → document; patient → insurance → authorization → lines). The history must show all of it on the patient, and the order part on the order.

**Subjects.** Every change is linked to each root it belongs to, in `change_subject (event_id, subject_type, subject_id, occurred_at)`, index `(subject_type, subject_id, occurred_at DESC)`. The order's history and the patient's history are each one indexed read; a change on an order item appears in both without being stored twice.

**Where the trigger finds the roots.** On the row itself. Every audited table under a patient carries `patient_id`; every table under an order also carries `order_id`. These are set on insert and never change. The trigger does no joins up the tree, which matters because a cascading delete removes the parent before the child's trigger runs, so a join up would find nothing. The `add-migration` check refuses an audited table under a root without its root column. Most of our tables already carry `patient_id`/`order_id`; the first slice lists the ones that do not.

**Path.** Each event stores the record's label and the chain of labels above it, frozen at write time, so the history reads like the screen:

```text
Order 295 › Item E0601 › Mask size          M → L
Insurance Aetna (Primary) › Status   Pending → Active
```

The trigger builds the path from the row's own label template and its parents' labels, which it reads by primary key when the parent still exists, or from the parent's own event in the same transaction when it was deleted too.

**Areas.** Each event carries its policy `area`, so the patient timeline filters by section exactly as the old "Event Page" column did, and an order's tab lists only its own areas.

## 8. What the user sees

### The timeline (default)

One event per save per record, newest first, grouped by transaction so one save reads as one entry:

```text
14 Dec 2026 10:42   Ann Lee · Order screen                                   Order 295
  Approved the order                                       (action: orders.approved)
  Status                     Pending → Approved
  Item E0601 › Quantity      1 → 2
  Item E0601 › Mask size     M → L
  Item A7030                 Removed  (quantity 1, size M)

22 Sep 2025 10:26   Dave Patel · Patient screen
  Added insurance Aetna (Primary)                          ▸ 7 fields
  Patient › Branch office    New Jersey → Smyrna
  Patient › SSN              Changed                                 [show · logged]

08 Apr 2022 05:01   Eligibility check (job 81c2…) · on behalf of Dave Patel
  Insurance Aetna (Primary) › Status   Pending → Active
```

- A **create** is one line ("Added insurance …") that expands to its fields; a **remove** shows what the record held.
- The app's action and the field changes of the same transaction show as one event.
- Each event shows whether it is sealed yet and whether its block verified (§12).
- Filters: date range, person, area, record, field, source, action type; free-text over labels (not sealed values).

### The grid (for auditors and export)

The flat view the old screens had, with the fixes: Date · Who · Source · Area · Record path · Field · Old · New · Reason. Group, sort, filter, export to CSV and PDF. Export is itself a logged disclosure (§11).

### Record as of a date

"Show the patient record as it was on 1 March": start from the current row and undo `field_change` rows newer than the date. Works for `value` fields; sealed fields only for holders of the PHI permission, logged. This gives the useful part of temporal tables without doubling every write.

### Who looked at this patient

A tab on the patient listing `record_access` rows for that patient: who, when, what (chart, document, fax, print, export), purpose. The privacy officer's report is the same query across patients for one user ("what did this user open last week").

### APIs

`GET /patients/{id}/history`, `GET /orders/{id}/history` (subject timelines), `GET /patients/{id}/access-log`, `GET /audit/changes` (grid, permission `audit.read`), each keyset-paged on `(occurred_at, txid)`. Labels for people (actor names) are rendered at read time from identity; labels for data are the frozen ones.

## 9. PHI in the trail

| Place | Holds |
|---|---|
| `audit_entry.detail` | Ids, codes, short labels only (payload guard in `AuditRecord`, unchanged) |
| `field_change` value/label columns | Only fields the policy marks non-PHI: statuses, codes, quantities, non-identifying dates, references to non-PHI lookups |
| `field_change` sealed columns | PHI fields and PHI labels, encrypted |
| WORM export | Actions as NDJSON; for changes and access only ids and leaf hashes, never values |

**What counts as PHI (agreed 15 Dec).** The HIPAA identifiers are sealed wherever they appear, in any module:

- Patient identity and contact: names (full, last, initials, maiden), street address, city, county, full ZIP, any date more specific than the year (DOB, service, delivery, admission, death), ages over 89, phone, fax, email, SSN, driver's licence or state id.
- Insurance and billing: member, subscriber and policy numbers, Medicare/Medicaid numbers; subscriber and guarantor names, addresses, DOB, SSN; patient account and invoice numbers; card and bank numbers; claim ids, prior-authorization and referral numbers.
- Clinical, device, digital: MRNs and encounter numbers, DME serial numbers, portal usernames, IP addresses, photos, ID-card scans, voice recordings.

Consequences:

- **Record labels and paths contain no PHI.** "Insurance Aetna (Primary)", not "Aetna 111111111"; "Patient 76", not the name. The screen header already shows who the patient is.
- **Staff who work the patient get `audit.history.read_phi` through their normal roles**, so for them the history shows real values. Sealing protects the data at rest, in backups and in exports, and keeps it from roles without that right; it is not meant to hide values from the people doing the work. Every opening of sealed values is logged cheaply: one row per history page, not per value.
- **Many values are sealed**, so encryption starts with one per-transaction session key sealed by the tenant's public key, not one public-key operation per value (was O-2).

**Sealing inside a trigger without giving the database a secret.** The trigger encrypts with the tenant's history **public** key (`pgcrypto.pgp_pub_encrypt`; the key sits in a tenant table and cannot decrypt). The private key is a tenant data key like D38's, wrapped by the Key Vault KEK and unwrapped only in the API when an authorised viewer asks. Writes need no secret, the database alone cannot read old PHI, and destroying the tenant key crypto-shreds its history at offboarding (ADR-002). A column already sealed in its own table (D38) is copied as ciphertext, with its AAD binding it to `table.column:row`.

Rejected: passing a symmetric key through a session setting (reaches logs and `pg_stat_activity`); sealing in Python afterwards (plaintext sits in the table meanwhile, and raw SQL is missed). Open O-2: if `pgp_pub_encrypt` per value is too slow on bulk writes, seal one per-transaction session key and encrypt values with it.

Ciphertext is never shown. Opening a sealed value writes `record_access` with purpose `history`.

## 10. Who, from where, and why

Set once per transaction by the unit of work with `set_config(..., true)` (one round trip, as `tenancy/context.py` already does):

| Setting | Values |
|---|---|
| `connect.actor_kind`, `connect.actor_id` | `user`, `staff`, `patient` (portal), `referrer` (referral portal), `api_client`, `ai_agent`, `job`, `interface`, `migration` |
| `connect.on_behalf_of` | The person a job, AI agent or support session acts for |
| `connect.impersonator_id` | Staff using "act as" |
| `connect.source` | `web`, `mobile`, `api`, `portal`, `fax_intake`, `eligibility`, `edi`, `hl7`, `emr`, `import`, `job`, `support` |
| `connect.screen` | The UI area or API route, for "Dave Patel · Patient screen" |
| `connect.correlation_id` | Ties the change to logs, outbox events and the request |
| `connect.reason` | Required when the policy says so; the UI asks for it |

**AI changes.** When an AI employee (fax intake, Sam) writes, the actor is the agent and its version; when a person accepted the agent's proposal, `on_behalf_of` is that person and the event links the proposal (`ai_agent_proposals`). The timeline says "Fax intake AI, accepted by Dave Patel". Auditors increasingly ask exactly this.

For the app role the trigger **refuses** a write with no actor, so a forgotten context fails in tests instead of writing an anonymous change. A database owner fixing data in psql is recorded as `migration` with the session user.

## 11. Access and disclosure log

Deferred until after the December demo (decided 15 Dec 2026), but kept in scope: it is a standard part of a healthcare audit trail. Built last, and kept light so it never loads the system. Only explicit events are logged: opening a patient's chart, opening or downloading a document, print, export, fax, email and portal share. List pages, searches, autocomplete and API reads of single fields are not logged one by one. At most one "chart opened" row per user, patient and hour. Each is one small insert, no reads.

`record_access`: `id, occurred_at, txid, actor_*, on_behalf_of, source, device (client IP, user agent hash), action` (`view`, `search`, `print`, `export`, `download`, `fax`, `email`, `share`), `purpose` (`treatment`, `payment`, `operations`, `patient_request`, `history`, `other`), `resource_type`, `patient_ids uuid[]`, `resource_ids uuid[]`, `recipient` (for disclosures: payer, physician, patient), `route`.

- Faxes, emails and portal shares out of the system are disclosures: they carry the recipient, so the §164.528 accounting for a patient is one query.
- Written in the request's own transaction (O-6), so a view is never lost and never logged without happening.

## 12. Tamper evidence: batch sealing

No per-row chain, so no lock. A sealer runs per tenant (in the scheduler/outbox worker, one at a time per tenant through a session advisory lock that only the sealer takes). Every 5 seconds:

1. In a `REPEATABLE READ` transaction, `horizon = pg_snapshot_xmin(pg_current_snapshot())`. No row with `txid` below it can still appear; a sequence or timestamp cannot promise this.
2. Read each stream's rows with `prev.xid_hi ≤ txid < horizon`, ordered `(txid, id)`. Leaf = `sha256(canonical row)` (U+001F-joined, UTC µs, today's canonical rules extended to the new columns).
3. Insert one `audit_block`: `block_no` (gapless), `xid_lo`, `xid_hi`, per-stream counts and Merkle roots, `prev_block_hash`, `block_hash`. Skip if empty.
4. Every 15 minutes or 10 000 entries, sign the latest block hash with an ES256 sign-only key in Key Vault; store the checkpoint in the tenant and in the WORM container (immutable blob storage, locked time-based retention). This closes D37's "keep each audit head outside the database".

`connect-migrate audit-verify` (daily, blueprint §8.6) recomputes every leaf from its columns, rebuilds the roots, checks counts, links and signatures. A changed, removed or inserted row breaks a root; a missing block breaks the link. A long transaction holds the horizon back: alert on `audit_seal_lag_seconds` above 5 minutes; `idle_in_transaction_session_timeout` bounds idle ones.

## 13. Export in standard shape

- **FHIR**: a change event maps to `Provenance` (target = record, agent = actor and on-behalf-of, activity = create/update/delete, `entity` = the prior version); an access row maps to `AuditEvent` per IHE BALP (patient, agent, source, action, purpose of use). Offered as an export, not as our storage format.
- **SIEM**: actions and access stream as NDJSON from the outbox to the tenant's or our log analytics, without PHI values.

## 14. Retention

Monthly partitions on all streams. Minimum **seven years** for all (CMS DMEPOS documentation; covers HIPAA's six), longer per tenant or state, legal hold wins (O-8). The purge job (blueprint §8.5, `t_{key}_audit_retention` role) detaches and drops a partition only when every row in it is in a verified block, that block is in the WORM sink under a signed checkpoint, and no hold applies; it records the purge in `audit_admin_trail` in the platform database. Blocks and checkpoints are never purged. The tenant's `audit_trail_settings` keep-days becomes "retain longer than the minimum", never shorter.

## 15. Performance targets (acceptance test of the first slice)

- An order save touching the order and five items: under 10 % added p95.
- A bulk update of 5 000 rows: under 20 % added time.
- 50 concurrent writers in one tenant: no new lock waits in `pg_stat_activity`.
- Patient timeline, first page, a patient with 10 000 changes: under 200 ms p95.

Measured, not assumed. If label lookups cost too much on a hot table, that table's references fall back to frozen id + read-time label with a "label as of now" marker; decided per table with numbers.

## 16. The module history tables we already have

The tenant schema has about 25 tables that each record history their own way: `orders_field_changes`, `orders_status_history`, `orders_paperwork_history`, `orders_shipment_history`, `contacts_changes`, `coverage_master_history`, `documents_history`, `inventory_changes`, `payables_detail_changes`, `payables_history`, `crm_opportunity_changes`, `crm_status_history`, `scheduling_appointment_history`, `workflows_*_history`, `rules_*_history`, `resupply_*_history`, `compliance_device_history`, `billing_claim_history`, `integrations_history`, `workqueue_task_history`, `knowledge_org_source_history`, plus `record_changes`.

Each is sorted into one of two kinds during the slice that covers its module:

- **Business data** (the module reads it to work: status durations for SLAs, claim status timeline, resupply cycles): stays, owned by the module, and is itself audited like any table.
- **Audit copy** (written only to show "who changed what", like `orders_field_changes` with free-text before/after): replaced by the generic trail, frozen, ages out.

The rule from then on: a module never builds its own field-change log.

## 17. Delivery order

Forward-only (ADR-007); each step its own reviewed pull request; red lane (audit tables need a second reviewer, blueprint 22 §2).

1. **Remove the lock.** Rename `audit_entry` to `audit_entry_v1` (frozen, still verifiable by today's `verify_chain`), create the partitioned `audit_entry`, `audit_block`, `audit_checkpoint`; block 0's `prev_block_hash` = the v1 head. `SqlAuditLog.append` drops `RETURNING chain_seq`; the 48 call sites, the `AuditLog` port and `AuditRecord` stay. Transaction settings of §10 set by the unit of work.
2. **Sealer, verifier, checkpoints, WORM export.**
3. **The generic framework.** `audit_policy`, the trigger generator, the four change tables, the history key per tenant, the generic history API and the shared viewer component, the `add-migration` check. Proven on one small admin table (order types) before any PHI table. Benchmarks of §15.
4. **Patient**: profile, addresses, contacts, insurances (`coverage_policies` and children), with labels for every reference and `patient_id` on every child.
5. **Orders** (order, items, details, documents, notes, deliveries), with `order_id` and `patient_id` on every child.
6. **Every other module**, table by table (inventory, billing, payables, admin settings …), each sorting its own history table (§16).
7. **Retire `record_changes`** and its ORM hook once triggers cover its tables.
8. **Exports**: grid CSV/PDF, FHIR Provenance/AuditEvent, SIEM feed; "record as of a date".
9. **Low priority**: reasons on sensitive changes (O-10); access and disclosure log (§11) with the "who looked" tab.

## 18. Open decisions

| # | Decision | Proposal |
|---|---|---|
| O-1 | Per-block chain instead of the blueprint's per-entry chain (§8.2) | Accept: same evidence, no lock. Record next to D37 |
| O-2 | `pgp_pub_encrypt` per value vs per-transaction session key | **Decided 15 Dec**: per-transaction session key (many values are sealed) |
| O-3 | Which fields are PHI (`sealed`) | **Decided 15 Dec**: the HIPAA identifiers in §9, in every module |
| O-4 | Labels frozen at write vs read-time lookup | Frozen at write (§5); read-time only as a measured per-table fallback |
| O-5 | Root columns on every child vs lookup up the tree | **Decided 15 Dec**: root columns, with indexes, on every child in every module (§7) |
| O-6 | Access log in the request transaction vs buffered | In the transaction, explicit events only (§11); low priority |
| O-7 | Seal interval and lag alert | 5 s; alert above 5 min |
| O-8 | Retention | **Decided 15 Dec**: seven years minimum for every stream; tenant may extend; legal hold wins |
| O-9 | Generated per-table trigger vs one generic function | Generated (§5): static SQL, plan-cached, set-based |
| O-10 | Reason prompts | **Decided 15 Dec, low priority**: DOB, name, payer/policy changes and deletes; tenant may add |
| O-11 | CDC for analytics | Not for audit; revisit with the reporting store |

## Not covered

Staff (control-plane) audit stays where it is until identity moves into tenant databases (D20, D30). Application logs and their redaction are unchanged. The WORM sink's Azure set-up (account, immutability policy, private endpoint) belongs in `base-infra-plan.md`.
