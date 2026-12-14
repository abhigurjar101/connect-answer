# Capability checklist: what a modern DME and home-medical platform needs

**Status:** draft for review · **Date:** 2026-12-12 · **Owner:** architecture

This list covers what clients have not asked for yet but will compare us against. It comes from the old and new code, current US regulation, and where DME, HME and healthcare SaaS are heading.

It is a checklist, not a backlog. Each item gets built when its module is improved. Items marked **Design now** shape the December schema or interfaces: leaving them out would mean reworking intake later (decision D-11).

## How to read it

**Tiers:**
- **Must:** without it we carry regulatory, payment or security risk, or we rework built code later.
- **Should:** what competitors already show in 2026; without it we look behind in demos and sales.
- **Good:** sets us apart and moves toward the AI-first vision.

**Old app / new code columns:**
- **None:** nothing found.
- **Partial:** tables or code exist.
- **Exists:** working feature.

These come from a schema and code search on 2026-12-12, not a feature review. Confirm each one in that module's gap analysis.

**When:**
- **Design now:** interface or schema in December.
- **Q1:** January to March 2027.
- **Later:** after Q1.

## 1. Compliance and trust

| # | Capability | Tier | Why | Old app | New code | When |
|---|---|---|---|---|---|---|
| 1.1 | **PHI read logging.** Who viewed which patient, order or document, and when. Not only who changed it. | Must | HIPAA audit controls; patients' and clients' "who looked at my record" requests; insider-snooping investigations | None | None (audit covers writes) | Design now |
| 1.2 | **Consent and communication preferences ledger.** Per patient, channel and phone number: consent given (source, date), opt-out (STOP), quiet hours, language. | Must | AI voice counts as an "artificial voice" under the TCPA and needs prior express consent. Statutory damages are USD 500–1,500 per message. Needed before AI calls or texts. | None | Partial (contacts, messaging, outreach) | Design now |
| 1.3 | **AI disclosure and human handoff by state.** Messages written by generative AI carry the required notice and a way to reach a person. | Must | California AB 3030 (2025), Texas TRAIGA (January 2026), Utah disclosure law; more states each year | None | None | Design now (tenant setting by patient state) |
| 1.4 | **Security baseline ahead of the HIPAA Security Rule update.** MFA for every user, encryption at rest and in transit, asset inventory, vulnerability scans, yearly penetration test, restore within 72 hours, network segmentation. | Must | Final rule projected for July 2027, not yet final; clients and auditors already ask for these | Partial | Partial (MFA, sealing, Key Vault) | Q1 |
| 1.5 | **Vendor and AI-vendor register.** BAAs, zero-data-retention terms, subprocessor list shown to clients. | Must | Every AI or OCR vendor that sees PHI needs a BAA; clients ask for the subprocessor list | None | None | Q1 |
| 1.6 | **Retention, legal hold and archive.** A retention policy per record type (Medicare supplier records are kept 7 years); holds that stop deletion; archive tier; patient right of access export within 30 days. | Must | Supplier standards, audits, lawsuits, HIPAA right of access | None | Partial (intake retention only) | Design now (hold and retention flags) |
| 1.7 | **Exclusion and enrollment screening.** Referring physicians checked against PECOS and NPPES on order. Monthly OIG LEIE and SAM screening of physicians, employees and contractors. | Must | Medicare DMEPOS claims need a PECOS-enrolled orderer; paying an excluded party brings civil penalties | Partial (one PECOS table) | Partial (directory, exclusions adapter) | Design now (status on physician) |
| 1.8 | **Access reviews and break-glass access.** Quarterly review of who has what; emergency access with a reason, time limit and alert. | Must | SOC 2 and HITRUST controls; the old system had no reviews | None | None | Q1 |
| 1.9 | **Complaint and grievance log, with accreditation evidence.** Complaint intake, resolution clock, trend reports; evidence for ACHC, BOC or TJC surveys. | Should | Accreditation is a condition of Medicare enrollment; surveyors ask for the complaint log | None | None | Later |
| 1.10 | **SOC 2 Type II evidence collected by the platform.** Change, access and backup evidence exported continuously. | Should | Enterprise clients and payers ask; doing it by hand costs weeks a year | None | Partial (hash-chained audit, CI) | Q1 |
| 1.11 | **Accessibility to WCAG 2.1 AA, and language access.** Spanish first, for patient-facing screens and messages. | Should (Must if clients bill Medicaid) | The HHS Section 504 rule requires WCAG 2.1 AA from May 2026 for recipients of HHS funding with 15 or more staff; confirm with counsel. Section 1557 language access. | None | Partial (component library) | Design now (i18n keys) |

## 2. Intake to cash: the DME workflow

| # | Capability | Tier | Why | Old app | New code | When |
|---|---|---|---|---|---|---|
| 2.1 | **Turnaround clock on every order.** Received at, due at, per-stage timers, escalation, breach dashboard. | Must | The client promise is 48 hours, so it must be measured and shown | None | Partial (some `due_at`) | Design now |
| 2.2 | **Qualification against LCDs and payer policy.** Before delivery, check the written order elements, face-to-face where needed, medical-necessity notes, and refill and proof-of-delivery rules (LCD, NCD and commercial policies). | Must | Most DME denials and audit take-backs are documentation failures, not eligibility | Partial (rules) | Partial (rules, checks registry) | Q1 (checks registry exists) |
| 2.3 | **Prior authorization lifecycle with current code lists.** The CMS required list and the probationary list for new suppliers, refreshed automatically; MA and commercial payer rules; units used and expiry. | Must | CMS changes the list several times a year: 8 codes added from 28 Oct 2026; probationary prior authorization from 15 Oct 2026 | Partial | Partial (authorizations) | Q1 |
| 2.4 | **Real-time eligibility with patient cost estimate.** X12 270/271, Medicare same-or-similar check, deductible and coinsurance shown before delivery. | Must | Collecting the patient's share up front is now standard; surprise bills drive complaints | Partial | Partial (x12, eligibility adapters) | Q1 |
| 2.5 | **Payer contracts and fee schedules.** Allowables per payer and HCPCS, competitive bidding single payment amounts, effective dates. | Must | Needed for cost estimate, pricing at intake and margin reports; the next competitive bidding round brings a nationwide remote item delivery program | Partial | Partial | Q1 |
| 2.6 | **Resupply engine to Medicare rules.** Frequency limits per HCPCS; patient contact no earlier than 14 days before delivery, documented; delivery no earlier than 10 days before supply runs out; outreach by SMS, email, IVR and AI voice. | Must | Resupply is the steadiest DME revenue, and the area competitors market most in 2026 | Exists (62 tables) | Partial (resupply module) | Q1 |
| 2.7 | **Proof of delivery.** Signature, photo, time and place, delivery ticket, linked to the order and claim. | Must | Without it Medicare claims are not payable | Partial (delivery tables) | Partial | Q1 |
| 2.8 | **CPAP and device adherence data.** Pull usage from manufacturer clouds; flag patients under 4 hours a night on 70% of nights within the first 90 days; trigger coaching. | Must for sleep-therapy clients | Medicare continued coverage depends on it; the old app already syncs AirView | Exists (AirView) | Not found | Q1 |
| 2.9 | **Billing system hand-off and reconciliation.** Two-way sync with the client's billing system (for example Brightree), mismatch queue. | Must | Many clients bill elsewhere; drift between systems is a known pain | Exists (Brightree keys) | Partial (billing, clearinghouse) | Q1 |
| 2.10 | **Denial-risk score at intake.** Predicts the denial reason from history, with a "fix before shipping" list. | Should | Moves denial work from billing to intake, where it is cheapest | None | None | Q1 (after 2.2) |
| 2.11 | **Documentation chase.** Automatic follow-up with doctors for missing signatures and notes by eFax, portal and text, with cadence and escalation. | Should | The largest share of the 48-hour clock is spent waiting on doctors | Partial (manual) | Partial (doctor messages in intake) | Q1 |
| 2.12 | **Audit response packet.** One click assembles everything for an additional-documentation request or a TPE or RAC audit. | Should | Audits are a major cost for DME suppliers; the old process is manual | None | None | Later |
| 2.13 | **Rental lifecycle.** Capped rental (13 months), oxygen (36 months), serial numbers, pickups. | Should | Billing accuracy and asset recovery | Partial | Partial | Later (inventory module) |
| 2.14 | **Route and technician scheduling with a mobile app.** | Should | Delivery cost and same-day promises | Partial | Partial (mobile app shell) | Later |

## 3. Interoperability

| # | Capability | Tier | Why | Old app | New code | When |
|---|---|---|---|---|---|---|
| 3.1 | **Electronic orders in, not only fax.** Accept orders from e-ordering networks, from EHRs (HL7 v2 and FHIR) and from Direct secure messaging into the same intake case. | Must | Referral sources are moving to e-ordering; competitors win referral volume this way | Partial (HL7 tables) | Partial (fax collector adapters) | Design now (one intake case for every source) |
| 3.2 | **FHIR-mappable core model.** Patient, Coverage, DeviceRequest or ServiceRequest, DocumentReference, Practitioner, Organization, with an id map. | Must | CMS and ONC rules (CMS-0057-F, HTI-4) run on FHIR; payers must offer prior-auth APIs from January 2027 | None | None | Design now (mapping on the new tables) |
| 3.3 | **Payer prior-auth APIs.** Coverage requirements discovery, documentation templates and submission through the Da Vinci CRD, DTR and PAS guides, as payers expose them. | Should | Turns days of fax and portal work into minutes for Medicare Advantage and Medicaid plans | None | None | Later |
| 3.4 | **Public API and webhooks for clients.** API keys, scopes, rate limits, developer docs, event subscriptions. | Should | Large clients integrate their own tools; this replaces custom work | Partial | Partial (OpenAPI, outbox) | Q1 (design with the events catalog) |

## 4. AI platform

| # | Capability | Tier | Why | Old app | New code | When |
|---|---|---|---|---|---|---|
| 4.1 | **AI governance register.** Each AI feature has an owner, model and prompt version, evaluation set, accuracy threshold, human-review rule, a kill switch per tenant and feature, and an incident log. | Must | Regulators and payers scrutinise automated decisions; CMS is testing AI-assisted prior authorization in 6 states with visible pushback | None | Partial (prompt registry, golden set for intake) | Design now (kill switch and registry with the gateway) |
| 4.2 | **Evidence on every AI decision.** The source page, region and confidence are stored and shown beside each AI-filled value. | Must | Reviewers must see why; the old fax AI could not explain itself | None | Exists (grounding in intake) | Keep; extend to every AI feature |
| 4.3 | **Accuracy dashboard per tenant and document type.** Straight-through rate, correction rate per field, drift alerts. | Must | This is how "self-learning" is proven, not just claimed | None | Partial | Q1 |
| 4.4 | **Insurance card and ID capture.** Photo from phone or scanner, read into the policy. | Should | Fastest way to cut keying errors at intake | None | None | Q1 |
| 4.5 | **Inbound AI voice agent.** Order status, delivery windows, resupply confirmation, with handoff to staff and a full transcript. | Should | Most calls to DME suppliers are status calls; competitors already show this | None | Partial (concierge) | Q1 (after 1.2 and 1.3) |
| 4.6 | **Staff copilot.** Call summary, suggested next step, natural-language search over records the user is allowed to see. | Should | Faster staff onboarding and less time per task | None | Partial (assistant in December) | Q1 |
| 4.7 | **Payer policy watcher.** Reads LCD and payer bulletin changes and flags affected templates, rules and open orders. | Good | Rules go stale without anyone noticing | None | Partial (knowledge module) | Later |
| 4.8 | **Self-hosted document model for handwriting and forms.** Runs without a cloud LLM; tuned with tenant consent. | Good | Cost, privacy and the owner's vision of reading documents without LLMs | None | None | Later |
| 4.9 | **Learning across tenants, with consent.** De-identified correction patterns improve the base models. | Good | Every client benefits from every correction | None | None | Later |
| 4.10 | **AI employee.** Agents that run whole tasks end to end under staff supervision. | Good | The product vision; deferred by the owner | None | Partial | Later |

## 5. Patient and referral-source experience

| # | Capability | Tier | Why | Old app | New code | When |
|---|---|---|---|---|---|---|
| 5.1 | **Referral-source portal.** Doctors and discharge planners place orders, e-sign, upload notes and see status without phoning. | Must | Cuts the fax back-and-forth that consumes the 48 hours | Partial (portal tables) | Partial | Q1 |
| 5.2 | **E-signature for orders and forms.** Written orders, CMNs, ABNs and delivery tickets, with a tamper-evident record. | Must | Paper signature chasing is the slowest step | Partial | Partial | Q1 |
| 5.3 | **Patient self-service.** Order status, delivery scheduling, resupply reorder, upload insurance card, pay balance, choose language. | Should | Patients expect it; it cuts inbound calls | Partial | Partial (main-web, mobile) | Later |
| 5.4 | **Patient payments.** Payment links, plans and card on file through a PCI-compliant vendor, tokenised. | Should | Collect the patient share at intake | Unknown | Partial (billing) | Later |
| 5.5 | **Satisfaction and outcomes surveys.** Feeds accreditation evidence and churn prediction. | Good | Accreditation and retention | None | None | Later |

## 6. SaaS platform and operations

| # | Capability | Tier | Why | Old app | New code | When |
|---|---|---|---|---|---|---|
| 6.1 | **Tenant configuration without code.** Workflows, statuses, payer requirement matrix, rules and templates, with versioning and a test-before-publish step. | Must | Every client works differently; code changes per client are the old system's trap | Partial (string settings) | Partial (typed settings) | Design now (tenant workflow mapped to system states) |
| 6.2 | **Feature flags per tenant and staged rollout.** | Must | Ship daily without surprising 40 clients at once | None | Partial | Q1 |
| 6.3 | **Tenant data export and offboarding.** Full export in open formats; verified deletion. | Must | Contracts and trust; clients ask before signing | None | None | Q1 |
| 6.4 | **Cost per tenant.** Compute, storage, AI and messaging cost attributed per client. | Should | Pricing and margin decisions; AI cost can swing | None | Partial (AI usage) | Q1 (with usage meters) |
| 6.5 | **Tenant sandbox.** Copy of configuration with synthetic data for training and testing changes. | Should | Safe client training and change trials | None | None | Later |
| 6.6 | **Analytics store and self-service reports.** Semantic layer, scheduled reports, natural-language questions limited to permitted data. | Should | Clients' most common ask after workflow | Partial (reports) | Partial (dashboard) | Q1 |
| 6.7 | **Anonymised benchmarks across clients.** "Your turnaround compared with similar suppliers." | Good | A reason to stay that competitors cannot copy without our scale | None | None | Later |
| 6.8 | **Customer-managed encryption keys.** For large enterprise clients. | Good | Enterprise security reviews | None | Partial (per-tenant DEK) | Later |

## Design-now items for December

These add schema or interface work to the December plan. The behaviour behind them comes later. Estimated 4–6 developer-days in total. This replaces the rehearsal slack, so it needs the product owner's agreement (open decision O-12).

| Item | December change |
|---|---|
| 1.1 PHI read logging | The audit writer also records reads of patient, order, policy and document records; one history API for reads and writes |
| 1.2 Consent ledger | `patient_consent` and `patient_contact_preference` tables in the patient schema; messaging checks them before sending |
| 1.3 AI disclosure | Tenant setting by patient state; the message composer adds the notice and a human contact |
| 1.6 Retention and hold | `retention_class` and `legal_hold` on patient, order and document |
| 1.7 Screening | PECOS, NPPES and exclusion status with check date on the physician record; warning on the order |
| 1.11 Language | i18n keys in the new screens from day one; patient language on the patient record |
| 2.1 Turnaround clock | `received_at`, `due_at` and stage timestamps on order and intake case; breach events |
| 3.1 One intake case | The intake case holds source type (fax, e-order, HL7, FHIR, portal, email) so new sources plug in |
| 3.2 FHIR mapping | Mapping notes per table and a resource id map table |
| 4.1 AI governance | Kill switch per tenant and feature in the AI gateway; feature register entries for intake |
| 6.1 Tenant workflow | Tenant workflow states mapped to the system order states |

## Sources

Checked on 2026-12-12. Regulation moves; confirm with counsel before treating any item as legal advice.

- HIPAA Security Rule update projected for July 2027: [Fierce Healthcare](https://www.fiercehealthcare.com/health-tech/feds-push-back-hipaa-security-rule-overhaul-july-2027), [Holland & Knight](https://hklaw.com/en/insights/publications/2026/07/hipaa-security-rule-amendments-now-projected-for-july-2027)
- CMS-0057-F payer prior authorization APIs, January 2027: [CMS](https://www.cms.gov/priorities/burden-reduction/overview/interoperability/policies-and-regulations/cms-interoperability-and-prior-authorization-final-rule-cms-0057-f/cms-interoperability-and-prior-authorization-final-rule-cms-0057-f)
- HTI-4 electronic prior authorization (Da Vinci CRD, DTR, PAS): [ASTP/ONC](https://healthit.gov/resources/hti-4-final-rule-electronic-prescribing-real-time-prescription-benefit-and-electronic-prior-authorization/)
- DMEPOS required prior authorization list and probationary prior authorization: [CMS](https://cms.gov/data-research/monitoring-programs/medicare-fee-service-compliance-programs/prior-authorization-and-pre-claim-review-initiatives/prior-authorization-process-certain-durable-medical-equipment-prosthetics-orthotics-and-supplies), [CMS probationary](https://cms.gov/data-research/monitoring-programs/medicare-fee-service-compliance-programs/prior-authorization-pre-claim-review-initiatives/probationary-prior-authorization-process-newly-enrolled-suppliers-certain-durable-medical-equipment)
- WISeR AI-assisted prior authorization model: [DLA Piper](https://www.dlapiper.com/en-at/insights/publications/2026/01/cms-wiser-model), [Georgetown CHIR](https://medicare.chir.georgetown.edu/new-cms-wiser-model-revives-concerns-of-prior-authorization-and-artificial-intelligence/)
- DMEPOS competitive bidding next round. Sources disagree on the start: CMS targets 2026, a law firm says 2028. [CMS fact sheet](https://www.cms.gov/newsroom/fact-sheets/durable-medical-equipment-prosthetics-orthotics-supplies-competitive-bidding-program-updates), [DLA Piper](https://www.dlapiper.com/en-at/insights/publications/2025/12/cms-dmepos-competitive-bidding-program-redux)
- TCPA and AI voice: [Foley](https://www.foley.com/insights/publications/2025/05/the-intersection-of-ai-digital-health-and-the-tcpa-what-you-need-to-know/), [Manatt](https://manatt.com/Insights/Newsletters/Health-Update/The-TCPA-and-Healthcare-Consent-Exemptions-and-Ri)
- State AI laws in healthcare: [Holland & Knight](https://www.hklaw.com/en/insights/publications/2026/05/states-continue-efforts-to-regulate-ai-in-healthcare), [Akerman](https://www.akerman.com/en/perspectives/hrx-new-year-new-ai-rules-healthcare-ai-laws-now-in-effect.html), [Manatt tracker](https://www.manatt.com/insights/newsletters/health-highlights/manatt-health-health-ai-policy-tracker)
- Industry direction for DME and HME, mostly vendor-sponsored: [HME Business on resupply and AI](https://hme-business.com/how-hme-resupply-is-evolving-with-ai/), [HME News](https://www.hmenews.com/article/technology-takes-center-stage-as-hme-providers-navigate-a-rapidly-changing-landscape)
- Medicare rules for refill timing, proof of delivery, CPAP adherence, PECOS for ordering providers and 7-year record retention are long-standing. Confirm current wording in the DME MAC supplier manual.
