# Expectations for the new platform

**Date:** 2026-12-12 · **Source:** product owner and team discussion, client feedback, the old system's AIDocs.

Connect Answer AI replaces the 7-year-old Connect Answer (MyOfficeAnswer: .NET, MySQL, Angular). Clients have been told the new platform resolves the issues they face today, with AI built into every part, a better user experience and much faster delivery. This page is the yardstick every module review is measured against.

## Vision

- **AI-first.** AI is part of every workflow: reading documents, deciding next steps, assisting users, insights, and doing whole tasks end to end.
- **Autonomous delivery.** A short user story or an in-app ticket should be enough for AI-assisted development to build, test and deploy a change. The client was promised turnaround of about 48 hours for well-defined requirements.
- **Familiar but better screens.** Existing users have worked in the old screens for years. The layout and placement of components stay so staff do not need retraining, but the look, speed and design are modern.
- **Permissions everywhere.** Every layer obeys the user's permissions: APIs, screens, menus, dashboard cards and AI. Menus and dashboard cards are built per user from permissions and tenant features, as today, but improved.

## Flagship use cases

1. **Fax intake, end to end.** Fax → patient → order → insurance → eligibility → qualification → authorization → doctor communication → patient notification.
2. **AI communication.** Automated calls to register authorizations; AI calls to patients to confirm appointments.
3. **AI assistance and AI employees.** Personalized chat, insights, daily task automation; an AI agent that does a role or a subset of its tasks. The AI employee is deferred until intake is done (decision D-05).

## Must-haves from the old system's pain

| Area | Expectation |
|---|---|
| Audit trail | Reliable, accurate and fast. The old audit inside `SaveChanges` caused deadlocks, slow saves and missing entries. |
| Reporting | Basic reports and charts built in, without depending on a reporting platform. |
| Records archive | Built-in archive and retrieval to keep the live system fast. |
| Data ingestion | One pipeline for patient and order data from fax, email, API, partners and legacy migration. |
| Usage meters | AI tokens, API calls, concurrent sessions, user counts and caps per tenant, alongside today's orders, unique orders and faxes per month. |
| Contracts | Per-tenant contracts and agreements in the system so billing follows them. |
| Control plane | Tenant onboarding, configuration, maintenance and termination from the staff portal. Today databases, seed data and configuration are created by hand. |
| Self-learning | When a user corrects the AI (wrong order type, wrong payer, wrong date of birth or address) or reports a problem in a normal workflow, the system records it and either improves itself or escalates to a developer. |
| Events | When something happens to a record, dependent work follows: status pending → ready to schedule notifies patient or doctor; a new insurance starts eligibility and qualification checks. |
| Document processing | Mature OCR, including handwriting, with as little reliance on paid LLMs as possible; self-hosted models on modest infrastructure where they cut cost. |
| Observability | The system tells the team when jobs fail or stop, APIs fail unusually, or CPU, memory, disk or usage run high. Today failures are found by users. |
| Poorly built modules | Audit trail, inventory, calendar and scheduling, compliance need redesign, not porting. |

## Evidence of pain in the old system's AIDocs

- `MyOfficeAnswer/AIDocs/NextGenerationArchitecture/current-state/01–10` lists what to leave behind:
  - audit inside `SaveChanges`;
  - workers that fake an HTTP context;
  - a static global settings object;
  - HTTP 200 on failure;
  - no rate limiting or idempotency;
  - no tenant provisioning;
  - hard-coded Eastern time;
  - connection strings in source;
  - duplicate and misspelled modules.
- `MyOfficeAnswer/AIDocs/Module/Fax/.../fax-ai-reliability-bug-analysis`: 32 HIGH issues, among them:
  - duplicate orders and duplicate AI runs;
  - OCR stuck in Running;
  - null-reference failures;
  - the same insurance copied to every patient in a multi-patient fax;
  - no single-flight per fax.
- `MyOfficeAnswer/AIDocs/Module/Inventory/Research/...Benchmark_Drift_Analysis.md`: 32% alignment with Brighttree and 28% with NikoHealth. The module is "an administrative logging system", not a supply-chain engine.
- EDI 834 job bug analysis under `AIDocs/Module/Migration`.

## Client commitment

An email to a client commits to:

- a demonstration of the new AI-integrated Connect Answer in the last week of December 2026;
- built around one or two workflow pain points they pick (preferably scheduling or billing);
- noting they found the current product does not work as a CRM;
- promising development turnaround of about 48 hours for well-defined requirements.

For December the team chose patient, order and insurance intake (decision D-04).
