# Base infrastructure building blocks

**Status:** draft for review · **Date:** 2026-12-14 · **Owner:** architecture

The platform services that patient and order intake, and every later module, must be built on. They are built into the base now so modules do not have to be reopened later (decision D-11). Each item follows the blueprint unless marked **New** or **↑** (raise the blueprint tier).

**Priority:**
- **P0:** build now, alongside patient and order.
- **P1:** next, before the client pilot.
- **P2:** Q1 2027.

## Findings that shape this plan

- **Events have no fan-out.** The outbox relay runs one handler per event type (`backend/src/connect/platform/messaging/relay.py`, `handlers: Mapping[str, OutboxHandler]`). There is no broker, and one event cannot reach several listeners. This is the old campaign-event-table pattern in a better form.
- **Audit writes are serialised per tenant.** The audit trigger takes `pg_advisory_xact_lock` and holds it until commit (`database/tenant/migrations/versions/20261121_t_0004_audit_entry.py`). Every transaction that audits waits for the one before it. This is the old system's audit failure mode at volume. It is read from the design and not yet load-tested.
- **Traces are not exported.** `platform/observability/telemetry.py` creates a tracer provider but adds no exporter.

## Messaging decision

- **What is decided.** ADR-005 (approved): a PostgreSQL outbox/inbox with Taskiq comes first. RabbitMQ is optional, added when independent consumers, fan-out, routing or back-pressure justify it. Azure Service Bus is not in the blueprint.
- **A blueprint contradiction.** The capability matrix §1 lists "RabbitMQ (or configured) durable transport" as Must, which conflicts with ADR-005.
- **The trigger is now met.** Audit, meters, corrections and workflow reactions all subscribe to the same events, which is fan-out.
- **Recommendation.** Keep ADR-005 and add per-subscriber fan-out inside PostgreSQL: one delivery row per subscriber, each with its own retry and dead letter. Keep the publish port shaped so RabbitMQ can replace it when load tests show the need. Record the trigger as met in the adoption decisions.

## Building blocks

### A. Events and data backbone

| # | Block | What it must do | Blueprint | P |
|---|---|---|---|---|
| 1 | Event fan-out | One event reaches many subscribers, each with its own retry | ADR-005 | P0 |
| 2 | Inbox idempotency and dead-letter replay | A message is never processed twice; failed messages can be replayed from admin | Should ↑ | P0 |
| 3 | Durable workflow and timers | SQL-leased workflows drive status changes and follow-ups | Must | P0 |
| 4 | SLA / turnaround clock | Timers on any record, with breach events; one service every module reuses | New | P0 |
| 5 | API idempotency keys and optimistic concurrency | No duplicate orders, no silent overwrites (409) | Must | P0 |
| 6 | Monthly partitioning and partition-detach retention | Hot tables stay fast at volume | Must | P1 |

### B. Trust and compliance

| # | Block | What it must do | Blueprint | P |
|---|---|---|---|---|
| 7 | Audit trail, fixed | No lock on business transactions: chain in batches with signed checkpoints, stream to WORM storage; keep per-entity configuration | Must | P0 |
| 8 | Field-level change history | User-facing "who changed what, from what, to what" | Should ↑ | P0 |
| 9 | PHI read logging | Who viewed which patient, order or document | Checklist 1.1 | P0 |
| 10 | Permissions everywhere | Roles, record check after load, snapshot that fails closed; APIs, menus, cards and AI tools use the same check | Must | P0 |
| 11 | Break-glass and support impersonation | Time-boxed, read-only by default, audit records both identities | Should | P1 |
| 12 | Consent and contact-preference ledger | Checked before any AI call or SMS | Checklist 1.2 | P1 |
| 13 | Retention class and legal hold | On every record; hold blocks purge and erase | Must | P1 |

### C. Reliability and operations

| # | Block | What it must do | Blueprint | P |
|---|---|---|---|---|
| 14 | OpenTelemetry export | Traces, metrics and logs to Azure Monitor / Application Insights | Must | P0 |
| 15 | Alerting | Failures, missed-job heartbeats and business signals, routed to Teams and on-call | New | P0 |
| 16 | Rate limiting and tenant resource caps | 429 with Retry-After; one tenant cannot starve others | Must | P1 |
| 17 | Per-tenant circuit breaker | A tenant's failing database never takes others down | Must | P1 |
| 18 | Load scenarios and restore drills as release gates | Proven, not assumed | Must | P2 |

### D. AI platform

| # | Block | What it must do | Blueprint | P |
|---|---|---|---|---|
| 19 | AI gateway | Every model call through one door: PHI routing, kill switch per tenant and feature, metering | PD-1 | P0 |
| 20 | Prompt and model registry | Every AI output tied to the prompt and model version that made it | New | P0 |
| 21 | Evidence on every AI value | Source page, region and confidence, as a platform feature | Checklist 4.2 | P0 |
| 22 | Human review queue / approvals | One "needs a person" inbox for AI proposals and exceptions | Must | P0 |
| 23 | Learn from corrections | Each human fix becomes an event feeding the evaluation set, per-tenant memory and the accuracy dashboard | New | P0 |
| 24 | Evaluation harness in CI | A prompt or model change cannot merge if accuracy drops | Should ↑ | P1 |
| 25 | Multi-engine OCR port | Azure Document Intelligence primary: local triage, Read on every page, Layout by page kind, word-level evidence; a self-hosted second reader only if the January benchmark justifies it (O-06, [ocr/](./ocr/README.md)) | Intelligence worker | P2 |

### E. Product platform services

| # | Block | What it must do | Blueprint | P |
|---|---|---|---|---|
| 26 | Tenant config, feature flags, workflow-state mapping | Drives the dynamic menu and dashboard cards | Must | P0 |
| 27 | Timezone and locale | Per tenant and user (old system hard-coded Eastern time); i18n keys from day one | Must | P0 |
| 28 | Report a problem with AI triage | Answers the user, or opens an Azure Boards item with the trace attached | New | P1 |
| 29 | Usage meters | Idempotent `usage_event` and `usage_rollup` tables, plus caps | Should ↑ Must | P1 |
| 30 | In-app notifications | Realtime with poll fallback | Must | P1 |
| 31 | Reference-data sync | Payers, HCPCS, ICD-10, LCD and prior-auth lists refresh automatically | New | P1 |
| 32 | Synthetic test-tenant seeding | No manual database or seed work | Must | P1 |
| 33 | Reports, export, schedules, base dashboards | Built in, no reporting platform needed | Must | P2 |
| 34 | Records archive and retrieval | Hot, warm and cold tiers with on-demand restore | Must + New | P2 |
| 35 | Federated search | Across modules, permission-filtered | Must | P2 |
| 36 | Signed webhooks and scoped API keys | For client integrations | Must / Should | P2 |

## Changes to the blueprint this plan asks for

- **Raise to Must:** items 2, 8, 24 and 29.
- **Add:** items 4, 15, 20, 23, 28 and 31.
- **Record:** the ADR-005 broker trigger is met; fan-out is built in PostgreSQL first.

## Not yet checked

- The blueprint capability matrix has an empty status column. Beyond the findings above, which items are already built has not been verified one by one. Fill that in before sizing the work.
