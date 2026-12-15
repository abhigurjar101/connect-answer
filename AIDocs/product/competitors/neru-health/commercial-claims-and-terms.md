# Neru Health: price, claims, and the public terms

## How they charge

HME News, 14 Nov 2025, is the only pricing description found. No rate card is public.

| Offer | What Moncada said |
|---|---|
| Adherence and resupply | Per patient, or per patient campaign. A campaign includes multiple contacts plus insurance and compliance checks. |
| Phone hotline | Usage-based, for patients calling in. |

There is no setup fee, no per-agent price, and no included volume in the article. Harmony's proposal prices each agent per month with an included volume and an overage. Neru prices the patient relationship. A buyer comparing the two will not be looking at the same unit. For Connect Answer, the meters that match Neru's unit are patients on a program and contacts (texts, calls, emails), not faxes.

## Outcome claims

Every figure below is a vendor or investor claim. None publishes a method that an outsider can rerun, except the calculator page, which at least gives cohort sizes and then says the dollar model is not a causal result.

### Homepage tiles (read 14 Dec 2026)

The hero counters say 100,000+ patients supported, 84% on therapy at 90 days, and 3× more resupply orders per rep. The counters animate up from zero; treat them as marketing labels.

| Tile as labelled | Claim |
|---|---|
| National PAP DME, 150,000 patients | 75% to 84%+ 90-day compliance, about $2 million annualised revenue growth. Also "24/7 customer service to absorb inbound call volume". |
| Regional multi-therapy DME, 200 PAP setups a month | 65% to 82.5% 90-day compliance in 4 months. ROI in 4 months. |
| DME services partner, 10+ DMEs, 150,000+ patients managed | 3× orders a day versus humans alone. $82,500 facilitated a month across 3 DMEs. |
| Midwest PAP DME, about 100,000 patients | 51% fewer calls, 60% lower inbound support cost, ROI in 1 month. PAP troubleshooting hotline. |
| Onboarding program | Costs down 60–65%. |

### Calculator (read 14 Dec 2026)

This page is more careful, and it does not match the homepage tiles.

| What the page says | Detail |
|---|---|
| National PAP DME | 84–89% 90-day PAP compliance. Six mature cohorts, 2,878 patients, tracked monthly. |
| Regional HME | 82.5%. First mature cohort, 57 patients. |
| The dollar model | Starts from an illustrative 71% (the page says this is not an industry benchmark) and a target of 84%. Displays 130 additional patients retained per 1,000 setups and $130,000 potential first-year reimbursement per 1,000 setups. It says this is a projection and does not guarantee an improvement or a causal effect. |

The homepage's "150,000 patients" and the calculator's "2,878 patients" cannot both be the measured set for the same 84% result. Use the calculator when quoting a sample. Use the homepage only as what sales will say.

### Earlier claims, before the homepage numbers

| Source | Claim |
|---|---|
| HME News, Nov 2025 | "Thousands" of patients. Therapists can support 10× as many patients once routine issues move to Nora (Moncada). |
| Harvard IQSS, Oct 2025 | In less than a year: national and regional DMEs, tens of thousands of patients, millions in reimbursements recaptured, labour costs cut by up to 60%, 10–20% better device adherence, 30%+ fewer human calls, 20% higher patient satisfaction. |
| Podcast page | Large patient comparisons showed better adherence and fewer human-handled calls. Hotline access for 10,000+ patients. Patients forget the AI within about 30 seconds. |
| Lara post, 25 Nov 2026 | 27,432 conversations in the first few months. After-hours share nearly tripled since spring. Nearly half of callers transferred to a manufacturer also placed the next order. |

The direction is consistent (adherence up, inbound calls down, resupply up). The magnitudes are not comparable across pages. Do not put any of these numbers in a Connect Answer pitch.

## What the terms require

Public terms, effective 5 Dec 2025, and the privacy policy, effective 22 Jul 2026. They yield to a master agreement, order form, or BAA for a customer. Summarised, not copied:

**Not clinical.** The service is administrative, educational, and operational. It is not medical advice, not a medical device, and not for diagnosis or treatment. Neru says it does not practice medicine, nursing, or respiratory therapy.

**A person reviews AI output.** The terms say AI output is probabilistic and may be wrong or incomplete, and that qualified personnel review it before any action is taken in reliance on it. They forbid using it for clinical decisions, device configuration, or diagnostic interpretation. The customer is responsible for decisions made from it. Neru assumes no liability for reliance without that oversight.

This is the important gap. The homepage demo creates a mask order and moves a resupply from inside the conversation. The terms tell the customer not to rely on that output until a qualified person has reviewed it. We have not seen a tenant, so we do not know whether production waits. The gap itself is the finding: their sales story is touchless, and their contract is human-in-the-loop.

**Consent.** Providing a phone number or email is treated as consent to operational messages, including automated and AI voice. SMS stops on STOP. When Neru sends for a customer, the customer must hold TCPA and state-law consent. Neru may suspend sending if that consent is inadequate.

**PHI.** Processing for a customer is under a BAA. The privacy policy says PHI is not used for advertising or for analytics the BAA does not allow, and is not sold. Access and amendment of PHI go through the customer.

**Model improvement.** Neru may de-identify information, including AI interactions, under HIPAA de-identification standards, and use it to improve the models. They say they will not try to re-identify it. A Connect Answer tenant agreement has to decide whether our model improvement works that way. Default for us is the correction loop we already want: structured feedback on a field, kept in the tenant, not a pooled patient corpus. See the Harmony lesson on learning.

**Retention.** Customer data deleted within 90 days of contract end unless a law, the BAA, or a stated business need keeps it. Security and audit logs about one year. HIPAA's six-year documentation period when it applies.

**Other terms worth knowing before a comparison.** Delaware law. Direct-user liability capped at $50; customer liability is whatever the master agreement says. The services are not for anyone under 18. Public marketing sites claim no cookies and no third-party analytics. Security is described as safeguards consistent with HIPAA and the BAA; no SOC 2 or ISO certificate is named on the pages read (NikoHealth does name those for its own platform).

## How a buyer will compare Neru with Harmony

| | Harmony | Neru |
|---|---|---|
| Moment | Referral arrives, through prior auth | Setup, first 90 days, resupply |
| Who the AI talks to | Staff, reviewing the AI's work | The patient |
| System of record | Customer's EHR; Harmony writes after Approve | Customer's HME system; notes and orders written back |
| Unit of price | Agent per month, with volume | Patient or campaign, plus usage on the hotline |
| Proof they show | A demo of every screen | Case tiles and a calculator |
| Contract posture on autonomy | Not in the material we have | Terms require human review before reliance |
