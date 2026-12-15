# Decision log

Numbered `D-NN` to keep them apart from the blueprint adoption decisions `D1`–`D41` in `AIDocs/architecture/blueprint-adoption.md`. A decision that changes the blueprint is also recorded there.

## Taken

| # | Date | Decision | Why | Decided by |
|---|---|---|---|---|
| D-01 | 2026-12-12 | Keep the repository and the platform foundation; do not start over. | Tenancy, persistence, sign-in, route permissions, audit chain, encryption, jobs, CI and infrastructure are sound and match the blueprint. Rebuilding them would reproduce the same thing. | Review; pending owner approval |
| D-02 | 2026-12-12 | Rebuild patient, order, insurance and fax intake in place on a new relational schema, reusing the domain rule functions and the intake AI logic. | Only 15–20% of old patient and order columns land in typed columns; business data sits in sealed JSON. Carrying a new schema through the existing ~130k lines costs as much as rebuilding and would ship the patterns we want gone. 70–80% of the rules are storage-independent. | Review; pending owner approval |
| D-03 | 2026-12-12 | Foundation work before module work. | Building modules on an unfinished foundation forces rewrites halfway. | Product owner |
| D-04 | 2026-12-12 | December demonstration covers patient, order and insurance intake (fax included). | Patient and order are the centre of the product and hold PHI; every other module depends on them. | Product owner |
| D-05 | 2026-12-12 | The AI employee is deferred until intake is done. | Focus. | Product owner |
| D-06 | 2026-12-12 | Screens keep the old layout and placement with a modern design; permissions and tenant features drive menus and dashboard cards. | Existing users must not need retraining. | Product owner |
| D-07 | 2026-12-12 | Control plane (tenant onboarding, lifecycle, migrations, maintenance) lives in `admin-web` for staff only; tenant administrators manage their organization in `main-web`. No separate control-plane host for v1. | Industry practice: one internal staff console, isolated by sign-in, permissions and network rules. Split only when a second cluster, a dedicated infrastructure team or a security review requires it. | Product owner |
| D-08 | 2026-12-12 | Converted modules outside patient, order and insurance, and the Classic UI, are frozen and rebuilt later to the same standard. | They copy the old system and were never reviewed piece by piece. | Review; pending owner approval |
| D-09 | 2026-12-12 | Demonstrations use demonstration data only, never real patient records. | PHI. | Team |
| D-10 | 2026-12-12 | Small reviewed pull requests, CI gates for backend, database and UI, no new file over 800 lines. | A single 922k-line commit could not be reviewed. | Team |
| D-11 | 2026-12-12 | Built in once: every service a module touches gets its final interface and a first working version before or with that module. For intake in December that means the audit trail, learning from corrections, problem reporting with learn-or-ticket triage, alerts and tracing, events and reactions, the AI gateway and assistant, usage meters, permissions and scoping, and data safety. Later releases deepen each service behind the same interface. | Shipping intake without them means reopening and reworking intake to wire them in later. | Product owner |
| D-12 | 2026-12-12 | Report two scores: built against the blueprint, and ready against client expectations. | A high blueprint score was being read as "the platform is ready". | Product owner |
| D-13 | 2026-12-13 | Improve, do not discard. Keep the converted Python and React code and improve it in place: fax intake first, then patient, then order. Fix the carried-over and new defects, add the guardrails, and refactor the intake engine into stage services in January. This refines D-02: "rebuild in place" means improve and refactor module by module behind the same ports, with no throw-away of working code. | 135 old defects checked: most fixed or designed away, 3 carried over; the design is sound outside the intake engine ([review](./reviews/2026-12-13-migration-carryover.md)). | Architect |

## Open

| # | Question | Recommendation | Who | By |
|---|---|---|---|---|
| O-01 | Is eligibility checking part of the December demo? | Show it with the clearinghouse simulator if the core rebuild is on time; otherwise as the next step. | Product owner | 2026-12-16 |
| O-02 | Demo environment | Azure dev environment; a prepared docker compose machine as backup. | Team | 2026-12-16 |
| O-03 | Foreign keys across modules for core entities inside a tenant database | Allow for patient, order, insurance and directory; keep port boundaries in code. | Architect | 2026-12-15 |
| O-04 | Staff emergency access to tenant data | Per-tenant grant with reason and expiry; every access audited. | Product owner, security | 2026-12-15 |
| O-05 | Alert channels and on-call | Teams channel plus email; one on-call developer per week. | Project manager | 2026-12-18 |
| O-06 | Document reading: cloud service only, or self-hosted OCR and models on a GPU server | Keep Azure Document Intelligence as primary for 2027 (Read on every page, Layout by page kind); a self-hosted reader only as a second opinion, and only if the January benchmark on real faxes justifies it. See [ocr/](./ocr/README.md). | Product owner, architect | January |
| O-07 | Reset the tenant migration chain to a clean baseline before the first real client | Yes; only development data exists today. | Architect | January |
| O-08 | Which client pilots in February | | Product owner | January |
| O-09 | The three developers and their areas | | Project manager | 2026-12-13 |
| O-10 | Usage limits and pricing per client agreement | | Product owner | January |
| O-12 | Design-now items from the [capability checklist](./capability-checklist.md): 11 must items that change the December schema or interfaces | Take all 11 from the rehearsal buffer (4–6 developer-days); at minimum PHI read logging, consent ledger, turnaround clock, one intake case for every source. | Product owner | 14 Dec |
| O-11 | AI providers beyond Azure OpenAI for non-PHI work (Anthropic is used today for outreach and concierge) | Keep PHI on Azure OpenAI in our subscription; allow others for non-PHI with a vendor and BAA check (ADR-010). | Product owner | January |

## Blueprint documentation fixes to make

These are document inconsistencies, not design faults. Found while reading the blueprint on 2026-12-12.

- Broken links to `UIArchitecture/` and `Features/UIPlatform/`, which are missing (decisions 002, 003, 005, 006).
- The crosswalk in `ApplicationDecisions/ADR-001-010_FINAL_DECISIONS...md` names the wrong folder for blueprint decisions.
- Decisions 002, 004, 006 and 011 are outdated but not marked as superseded.
- RabbitMQ is optional in chapters 01–03 but listed as Must in 04, 06, 10 and 15.
- Valkey and Redis are both used as the name of the cache.
- Decision 014 says PostgreSQL 16+; everything else says 18.
- Tenant counts for load testing differ across documents: 25 (ADR-004), 100 (017) and 1,000 (016).
- Chapter 17 says the migration runner runs 8 tenants in parallel; the v1 note says one at a time.
- AWS terms appear in chapters 19–21.
- `.vs/` was committed in the blueprint folder (removed 2026-12-14).
- Record D-07 (control plane in `admin-web`) as D42 in the adoption README.
