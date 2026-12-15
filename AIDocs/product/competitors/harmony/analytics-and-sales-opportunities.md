# Harmony: analytics and sales opportunities

## Analytics in the product (22:09–22:46)

![Analytics](screenshots/15-analytics.jpg)

Embedded Metabase ("Powered by Metabase"), with a date range and two tabs.

**Usage**
- Tiles: Total faxes, New patients created, Orders created, Median intake completion (min).
- New vs existing patients (donut).
- Intake channel split: manual upload, fax, email.
- Weekly adoption: intake faxes vs processed on Harmony.
- Eligibility: checks, and checks by payer per week.
- Document processing: pages processed, orders created by week, fax classification (patient intake, unclassified, other), documents identified by type (SWO, face-to-face note, sleep test report, fax cover sheet, demographics, supporting records, insurance card, intake form, prior auth decision letter…).

**Performance**
- Where the time goes (hours).
- Turnaround distribution; turnaround median / p90 / average.
- Per-stage duration (median minutes): split, extract, review, intake.
- Pipeline funnel: faxes received → processed on Harmony → intakes completed → orders created.
- Exception rate (%).

Several tiles were empty or null in the demo.

## Analytics as sold (proposal, marked "Sample data")

The proposal sells "Analytics on every order, payer and referral source". The views go further than the demo:

| View | What it answers |
|---|---|
| Metrics that improve | Referral to ready-to-ship days; % orders with no one touching them; prior auths approved first time; revenue waiting on paperwork ($) |
| What's coming in | Every fax by type: patient faxes, payer letters, other, junk and duplicates |
| Who sends incomplete paperwork | Facilities ranked by share of orders missing documents |
| What's holding orders up | Stuck orders by how long they have waited (0–2, 3–5, 6–10, 10+ days) |
| Where every order is | Each order: patient, item, payer, facility, status (being built, qualifying, verifying insurance, waiting on the doctor, waiting on prior auth, ready to ship) and time in that stage |
| How each payer treats you | Per payer: prior auths sent, approved/rejected %, days to a decision, eligibility issues, and why prior auths get rejected (missing notes, not medically necessary, wrong form or code, same or similar, other) |

These views are about the **business outcome** (cash waiting, who causes delays, payer behaviour), not only the AI's throughput. That is the stronger pitch.

## Sales opportunities (17:19, 20:14–21:18)

An upsell finder built on diagnoses already on file and payer coverage policies.

- Table: patient, DOB, payer, diagnoses (ICD-10 chips), product family, HCPCS (chips, "+N more"), reason. Counter: "147 opportunities · 74 patients". Filters by family and diagnosis.
- Drawer per patient: one card per product family (nebulizers, external infusion pumps, glucose monitors, diabetic shoes…), each with **unsold HCPCS**, **supporting diagnoses**, a plain-language **reason** ("The supporting policies list diagnosis … as covered for Nebulizers. None of this family's HCPCS codes appear on a Harmony order for this patient"), policy payers, and a **"Payer unverified"** warning. "Refreshed [date]".
- Described as "in the making" in the demo.

## What this tells us

- Operational analytics (funnel, per-stage time, exception rate) come almost free from a durable workflow with timestamps.
- Buyers respond to money and blame: revenue waiting, which facility sends incomplete paperwork, which payer rejects and why.
- Upsell from existing diagnoses and coverage rules is a revenue feature, not an intake feature. It reuses the same rule data as qualification.
