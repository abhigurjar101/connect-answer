# Patient, order and insurance intake: gap analysis

**Status:** decided (D-02) · **Date:** 2026-12-12 · **Scope:** patient intake, order intake and insurance on the order, including fax intake; eligibility only where it touches intake.

## Summary

Improve in place (D-13, updated 2026-12-13). Order: fax intake first, then patient, then order and insurance. Nothing is discarded:
- **Kept:** the module code, the ports the intake engine calls and the domain rule functions.
- **Tables:** moved to typed relational columns by forward-only migrations. Today the schema stores most business data in sealed JSON, so it cannot be indexed, reported on, constrained or migrated into cleanly.
- **Defects:** the carried-over and new defects from the [carry-over review](../reviews/2026-12-13-migration-carryover.md) are fixed, each with a regression test.

Main risk: wiring the 10,533-line intake engine to the new core in time for the December demo. Response: the 2026-12-22 gate in the build plan.

## Old system

- **Schema** (`DBManagement/BaseDB/BASE_DDL.sql`, 791 tables). In scope: about 25 tables and 750 columns.
  - `PATIENT` 86 columns (9 NOT NULL)
  - `ORDERS` 56
  - `ORDER_PRODUCT` 64
  - `INSURANCE_INFO` 49
  - `ORDER_INSURANCE_INFO` 51
  - `INSURANCE_PROVIDER_REF` 84
  - `PHYSICIAN_REF` 60
  - `FACILITY_REF` 30
  - `DOCTOR_INFO` 23
  - `ICD_CODE` with `XREF_ORDER_PRODUCT_ICD_CODE`
  - `ADDRESS_MASTER` and `XREF_PATIENT_ADDRESS`
  - `CONTACT_MASTER`, `EMERGENCY_CONTACT`
  - the three insurance authorization tables
  - `FAX_MASTER`, `fax`
  - the document tables
  - `STATUS_REF`, `WORKFLOW_STATUS`
- **Bloat:**
  - About 30 sync and vendor columns on `PATIENT` (`SYNC_*`, `AIRVIEW_*`, `CMPL_*`, `BT_PATIENT_KEY`, `CUSTOM1`).
  - `APP_COMPANY_ID`, `VERSION` and `MIGRATION_ID` on every table.
  - Contact fields in three places; authorization fields in four.
  - A 30-column benefit grid.
  - Flags as `CHAR(1)` 'Y'/'N', `VARCHAR(3)` or `BIT`.
  - Status through `STATUS_REF` ids plus a second state machine in `WORKFLOW_STATUS`.
- **Code:**
  - `Core.Service/Implementation/PatientService.cs`
  - `OrderService`, `InsuranceService`, `PatientInsuranceAuthService`, `ClinicalInfoService`
  - `AI/OCR/OCR.Service/Implementation/FaxDataProcessing.cs`
  - the FaxPhase1 and FaxPhase2 activities, `FaxIntakeRouter`
- **Known pain:** the fax AI bug analysis (32 HIGH). See [the review](../reviews/2026-12-12-code-review.md).

## New system today

- Modules: `contacts` (8k lines), `orders` (28k), `coverage` (21k), `intake` (76k), `directory`, `documents`.
- Tables in scope:
  - `contacts_people`, `contacts_patient_profiles`, `contacts_links`, `contacts_clinical`
  - `coverage_payers`, `coverage_policies`, `coverage_eligibility_*`, `coverage_authorizations` with lines, usage and log
  - `directory_people`, `directory_places`
  - `orders_orders` (42 columns), `orders_items`, `orders_status_history`, `orders_policies`, `orders_details` (sealed), `orders_paperwork`, `orders_deliveries`
  - `intake_faxes`, `intake_cases`, `intake_order_facts`
  - `documents_files`, `documents_links`
  - `reference_icd_codes`, `reference_hcpcs_codes`

## Schema gap

About 45% of in-scope old columns (about 330 of 750) have a home. Only 15–20% are typed, queryable columns. The rest sit in sealed blobs or JSONB. About 25–30% of old columns are dead weight.

| Old | New | Status |
|---|---|---|
| `PATIENT` | `contacts_people` + `contacts_patient_profiles` | Partial, ~49%; demographics only inside sealed blobs; fax, occupation, referral date, contact-time preferences missing |
| `ADDRESS_MASTER`, `XREF_PATIENT_ADDRESS` | sealed `addresses` array | Partial, ~60%; no geocode, no de-duplication |
| `CONTACT_MASTER`, `EMERGENCY_CONTACT` | `contacts_people` + `contacts_links` | Mapped, ~60% |
| `INSURANCE_INFO` | `coverage_policies` | Partial, ~50%; member id, group, subscriber sealed; same-or-similar flag, last Medicare bill date, pending reason missing |
| `ORDER_INSURANCE_INFO` | `orders_policies` + eligibility results | Partial, ~25%; benefit grid reduced to 4 figures |
| `INSURANCE_PROVIDER_REF` | `coverage_payers` | Partial, ~30% typed; rest in `details` JSONB |
| `PHYSICIAN_REF`, `FACILITY_REF` | `directory_people`, `directory_places` | Partial, ~45% |
| `DOCTOR_INFO` | prescriber name and NPI as text on the order | Partial; no physician FK |
| `ICD_CODE` links | inside `orders_orders.medical_sealed` | Not relational |
| `ORDERS` | `orders_orders` + sealed `orders_details` | Partial, ~50%; workflow state, resupply link, pickup reason, CMN/PAR flags missing |
| `ORDER_PRODUCT` | `orders_items` + sealed details | Partial, ~40%; no product id column; allowed amount, fee schedule, vendor missing |
| Authorization tables | `coverage_authorizations` + lines + usage | Mapped, ~60% |
| `FAX_MASTER`, `fax` | `intake_faxes` + `documents_files` | Partial, ~45% |
| `STATUS_REF` (order) + `WORKFLOW_STATUS` | 4-value status + history | Lossy: 11 statuses and workflow collapse to 4 |

Other quality issues in the new schema:

- Order type, branch, payer and HCPCS code are free text with no FK.
- Dates are stored as text: order date, needed date, policy starts and ends, signed date, authorization expiry.
- Money is integer cents only.
- No unique `(tenant, legacy_id)`.
- Leftover `items_before_seal` and `details_before_seal` columns.
- A redundant `tenant_id` column leads every key.

## Business rules

43 important rules compared:

| Status | Rules | Share |
|---|---|---|
| Same | 10 | 23% |
| Improved | 12 | 28% |
| Different | 17 | 40% |
| Missing | 4 | 9% |

**Missing or materially different, to fix while improving:**

| # | Rule | Old | New today |
|---|---|---|---|
| 13 | Tenant default order type (`defaultOrderTypeCD`) | `Phase2DefaultOrderTypeHelper` | Missing |
| 14 | Quantity from the fax | `OrderService.BuildOrderProductFromPhase2Async` | Items made with 1 unit |
| 19 | Create the doctor from the NPI registry when not local | `EnsurePhysicianFromFaxAsync` | Only with valid NPI and high confidence; order stores text |
| 30 | Shortening a policy updates orders after the new end date | `INS_VALIDATION_SELECT` | `shortened()` returned, nothing reacts |
| 32 | Payer match by vector search, then name, then self-pay | `FaxPhase2InsuranceIntakeActivity` | Word similarity; no self-pay fallback |
| 33 | Policy capture and de-duplication from fax | `SEARCH_INSURANCE_BY_PRIORITY_RULES` | Missing |
| 36 | Medicare exempt from prior authorization | `FaxIntakeOrderFacts.AuthState` | Missing |
| 38 | An authorization linked to an open order cannot be cancelled or denied | `PatientInsuranceAuthService.SavePatientInsuranceAuth` | Missing |
| 10 | Creating a patient creates a default order | `PatientService.CreateDefaultOrder` | Missing (decide whether to keep) |
| 11 | Intake lock per tenant + name + DOB | `GetOrCreatePatientForIntake` | Locks per case; two faxes could create two patients |

**Reused as they are (storage independent):**

- `match_patient`, `is_duplicate`, `clean_person`, `check_birth`
- `clean_items`, `check_items`, `price`, `fee_line`
- `decide_order_type`, `decide_authorization`
- `check_overlap`, `check_benefit_order`
- insurance `defaults` and `choose`
- `branch_choice`
- the checks registry and `evaluate`
- authorization `MOVES`
- `rules.qualify`

**Tenant settings:** the old system used about 320 string keys. The new system uses typed settings per module. Old keys with no new home:

- `workflow.new.status.code`
- `hl7.assignto`
- `ai.fax.intake.wfs.*`
- the default order type

## Security gaps for these modules

- `GET /orders/{id}` and contact get-by-id ignore branch scope (`modules/orders/api/action_routes.py:421`, `modules/contacts/application/contacts.py:203`).
- No `concurrency_token`, so stale writes are not refused.
- Module gating is not enforced.
- Every improved route will:
  - declare `needs(code, level)`;
  - check branch scope on reads by id;
  - refuse stale writes with 409;
  - write audit entries.

## When intake is complete

An order leaves intake as "ready to fulfil" only when every step below is done or explicitly waived by a person with the right permission. Qualification, prior authorization and eligibility are the core; the others are what make it safe to deliver and bill.

| # | Step | New code today |
|---|---|---|
| 1 | Document received and classified; pages split per patient and order; source recorded (fax, e-order, portal) | Exists for fax |
| 2 | Patient matched or created, duplicates checked | Exists (rules reused) |
| 3 | Ordering doctor verified: NPI, PECOS enrollment, exclusion lists | Partial |
| 4 | Items and HCPCS codes, quantity, modifiers, diagnosis codes valid for the item | Partial (quantity rule missing) |
| 5 | Insurance captured and payer matched; primary and secondary order set | Partial (policy capture and dedupe missing) |
| 6 | Eligibility and benefits verified; Medicare same-or-similar checked | Partial (adapters, simulator) |
| 7 | **Qualification against the LCD or payer policy**: clinical criteria and documents (written order, face-to-face, medical records, refill evidence) | Partial: 6 LCDs |
| 8 | **Prior authorization** decided, requested, approved and linked, or marked not needed with the reason | Partial |
| 9 | Patient cost estimated; ABN signed when Medicare may deny | Missing |
| 10 | Missing documents chased with the doctor until complete | Partial |
| 11 | Patient contacted: delivery confirmed, consent and contact preferences recorded | Partial |
| 12 | Turnaround clock stopped; order handed to fulfilment and billing with every document linked | Missing |

Every step writes to the audit trail; every AI-filled value keeps its evidence; every correction feeds learning.

**Score today: 4/10** on the owner brief's "Ready against client expectations" card. The steps stand at 2 existing, 8 partial and 2 missing. The target is every step at least a first working version, with qualification, eligibility and prior authorization complete for the demo payers and items.

## Services wired in from the first version (D-11)

Intake ships with each of these behind its final interface, so it is never reopened to add them:

| Service | First version in December |
|---|---|
| Audit trail | Every patient, order, policy and intake write, with a history panel and a fast history query |
| Learning from corrections | Every review-card correction stored; approved corrections become hints for the next fax |
| Problem reporting | Report a problem on any screen or AI result; learn or raise an Azure Boards ticket |
| Alerts and tracing | Exported traces; alerts on failed or missed jobs, error spikes, stuck cases |
| Events and reactions | Policy added starts eligibility; status change notifies the patient |
| AI gateway and assistant | Every model call metered and registered; assistant on the order screen |
| Usage meters | AI tokens, API calls, users and sessions |
| Permissions and scoping | Menus and cards from permissions; module gating; branch scope |
| Data safety | UUIDv7, concurrency tokens, tenant time zone |

The full table, with the interface fixed now and what is deepened later, is in the build plan section "Built in once".

The [capability checklist](../capability-checklist.md) adds 11 "design now" items to these tables, pending decision O-12:
- **Audit:** PHI read logging.
- **Patient:** consent and contact preferences, retention class and legal hold, patient language.
- **Physician:** PECOS and exclusion status.
- **Order and intake case:** turnaround timestamps, and source type on the intake case.
- **Cross-cutting:** FHIR mapping, AI kill switch, and tenant workflow mapped to system states.

## Target schema

- **Patient:** `patient`, `patient_address`, `patient_contact`, emergency contact, consent.
- **Insurance:** `payer`, `patient_policy`, `order_policy`, `authorization` and lines.
- **Order:**
  - `order` and `order_item`, with product FK, HCPCS, modifiers, quantity and `numeric` price;
  - `order_diagnosis`, `order_item_diagnosis`;
  - `order_status_history`;
  - a tenant workflow mapped to system states;
  - document links.
- **Directory:** `physician`, `facility`, `branch`.
- **Reference:** order type, status, workflow, place of service and reasons. HCPCS and ICD come from a shared catalogue.
- **Standards:**
  - UUIDv7 keys;
  - `concurrency_token` on mutable roots;
  - created and modified columns everywhere;
  - PHI sealed per column, with blind indexes for member id and for last name + DOB;
  - unique legacy id per kind;
  - FKs allowed across these core modules inside a tenant DB (open decision O-03).

## Plan

Workstream B in the [build plan](../briefs/2026-12-build-plan.html), with A8 and C3–C4:

1. Schema design and review by 2026-12-16.
2. Improve contacts/patients, then orders and coverage, behind the existing ports: migrations to typed columns, repositories adjusted, carried-over and new defects fixed (build plan B0, B2, B9).
3. Add the missing rules with tests that name the old rule.
4. Reference catalogues and the demo seed.
5. Wire the intake engine ports to the new core (gate 2026-12-22).
6. Screens in the classic layout on the new design system.
7. Write the MySQL mapping specification.

The January backlog builds the loader on the ingestion pipeline and splits the intake engine into stage services.

**Estimate:**

| Work | Effort |
|---|---|
| Schema design | 6–10 developer-days |
| ETL | 12–20 |
| Improve across layers | 25–40 |
| Compressed December slice with three developers and AI agents | Schema, improvements, rules, seed and screens for the demo path; the ETL is January |

## Data migration

- Keys: integer to UUID through a per-kind legacy id map.
- Status codes: map `STATUS_REF` and `TYPE_REF` ids to reference list codes.
- Sealed columns must be written through the services; a SQL-only ETL will not work.
- Addresses and contacts are de-duplicated on load.
- Reconciliation per tenant: row counts, totals and spot checks of PHI fields after unsealing.

## Open questions

- Keep the "patient creates a default order" behaviour (rule 10)?
- How many of the 11 old order statuses become tenant workflow states versus system states?
- Is eligibility in the December demo (O-01)?
