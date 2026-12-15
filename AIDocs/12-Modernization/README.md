# Modernization

This folder holds the gap analyses, decisions and plans for raising Connect Answer AI to the standard the product owner and clients expect. Each module of the old Connect Answer (MyOfficeAnswer) is reviewed against three things before it is improved:

1. The approved platform blueprint (`AIDocs/blueprint`, adopted through `AIDocs/architecture/blueprint-adoption.md`).
2. The old system's business rules, data and known client pain points.
3. The expectations for the new platform in [expectations.md](./expectations.md).

Start with [decisions.md](./decisions.md). It records what is decided and what is still open.

## Contents

| File | What it is |
|---|---|
| [expectations.md](./expectations.md) | What the owner, clients and team expect from the new platform, and the old system's pain points it must fix |
| [capability-checklist.md](./capability-checklist.md) | What a modern DME platform needs beyond what clients asked: 52 capabilities in must, should and good tiers, with old and new status, timing and sources; 11 marked "design now" |
| [base-infra-plan.md](./base-infra-plan.md) | The 36 base platform building blocks (events, audit, permissions, alerts, AI, meters, archive and more), ranked P0–P2 and mapped to blueprint decisions |
| [ocr/](./ocr/README.md) | Document reading (OCR) for fax intake: the agreed engine and pipeline, page routing, engines compared, industry research and the January benchmark |
| [decisions.md](./decisions.md) | Decision log: taken, open, and who decides |
| [reviews/2026-12-12-code-review.md](./reviews/2026-12-12-code-review.md) | First full review of the new code: platform, intake, UI, security, rules parity, demo readiness |
| [reviews/2026-12-13-migration-carryover.md](./reviews/2026-12-13-migration-carryover.md) | Whether old bugs and old design came across in the C# to Python and Angular to React conversion: 135 old defects checked, 14 new defects, what to fix and guardrails |
| [modules/patient-order-insurance.md](./modules/patient-order-insurance.md) | Gap analysis and plan for patient, order and insurance intake, the first modules improved |
| [modules/_template.md](./modules/_template.md) | Template for the next module's gap analysis |
| [briefs/2026-12-owner-brief.html](./briefs/2026-12-owner-brief.html) | Decision brief for the product owner and project manager (open in a browser) |
| [briefs/2026-12-build-plan.html](./briefs/2026-12-build-plan.html) | Engineering plan for the team: workstreams, December schedule, definition of done (open in a browser) |

The two briefs are also published as private Claude artifacts:

- Owner brief: https://claude.ai/artifact/UT2mQKGitGko2uu6BLcche
- Build plan: https://claude.ai/artifact/Dii2tfoYV5MsBECBiUCXEH

## How to add a module

1. Copy `modules/_template.md` to `modules/<module>.md`.
2. Fill it from the real code of both systems, not from memory or older notes. Cite file paths.
3. Add new decisions to `decisions.md` with a number, a date and an owner.
4. Add the module to the table above and to the module status table below.
5. When a review changes the overall picture, add a dated file under `reviews/` rather than editing an old one.

## Module status

| Module | Gap analysis | Decision | State |
|---|---|---|---|
| Platform foundation | [review](./reviews/2026-12-12-code-review.md) | Keep and complete | Phase 0 in progress |
| Patient, order, insurance, fax intake | [patient-order-insurance](./modules/patient-order-insurance.md) | Improve in place (D-13): fax intake, then patient, then order and insurance; tables moved to relational by migration | December build |
| Billing, inventory, scheduling, payables, outreach, resupply, compliance, CRM and the rest | Not started | Kept as is; improved later to the same standard | Later |
| Classic UI (`ui/apps/main-web/src/classic`) | In the review | Kept; layout kept, screens moved to the new design system in place | Later |

## Conventions

- Plain words. Say what is true in the code today and cite the file.
- Separate what is observed from what is proposed.
- Dates are absolute (2026-12-12), never "last week".
- No PHI, secrets or production data in this folder.
