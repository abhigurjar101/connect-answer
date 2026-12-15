# Neru Health: competitor insights

Everything we learned about Neru Health, written for the intake AI on the new Connect Answer platform. Neru sells the patient conversation after a referral: setup scheduling, CPAP troubleshooting, 90-day adherence, and resupply, over text, voice, and email, written back to the supplier's system of record.

Status: research notes from public sources, collected 14 Dec 2026. No sales demo and no proposal were available, so these notes do not describe screens. They are not decisions; decisions go to `12-Modernization/` or the module docs.

Harmony covers the document pipeline (fax in, order out). Neru covers the weeks after the order exists. Read both. The industry frame is [../../industry/omnichannel-intake/README.md](../../industry/omnichannel-intake/README.md).

## Read in this order

| File | What it covers |
|---|---|
| [how-nora-is-built.md](how-nora-is-built.md) | Chronos, Nora, the tools, and which parts are confirmed versus one engineer's account |
| [company-and-positioning.md](company-and-positioning.md) | Who they are, who buys, what they sell, where they sit next to the system of record |
| [patient-journey.md](patient-journey.md) | Onboarding, adherence, resupply, diabetes (Lara), and when a person takes over |
| [voice-channels-and-chronos.md](voice-channels-and-chronos.md) | Nora, Chronos, channel and hour, device data, what gets written back |
| [commercial-claims-and-terms.md](commercial-claims-and-terms.md) | Price shape, outcome claims, and what the public terms require of a human |
| [lessons-for-connect-answer-ai.md](lessons-for-connect-answer-ai.md) | What to adopt, what to do better, what to avoid |

## Neru in one paragraph

Neru Health is the name Willow Life Sciences, Inc. uses for a patient-operations layer on top of a DME's existing system (Brightree, NikoHealth, Bonafide). Nora is the voice and text assistant for sleep and respiratory patients. Chronos is the decision engine that watches usage, picks who to contact, and picks the channel and the hour. Lara is a newer assistant for diabetes supplies. The company started as a consumer sleep product, pivoted to DME, and sells onboarding, adherence coaching, and resupply as campaigns a supplier turns on. Marketing shows Nora confirming a setup, coaching a mask leak, and creating a resupply order in the conversation. The public terms say the service is not a medical device and that a qualified person reviews AI output before anyone relies on it.

## The one-line lesson

Neru is the patient on the other end of intake. Connect Answer already names the setup call and the payer call, and already refuses to keep a value the person did not say. Neru shows the rest of that relationship — adherence and resupply, on the channel and at the hour the patient answers — and the contract gap to watch: a demo that writes an order, and terms that still require a person.

## Sources

| Source | What it gave us | Date |
|---|---|---|
| [neruhealth.com](https://neruhealth.com/) | Positioning, programs, integrations, homepage case tiles, Chronos examples | Read 14 Dec 2026 |
| [neruhealth.com/calculator](https://neruhealth.com/calculator) | Adherence calculator and the only cohort sizes published | Read 14 Dec 2026 |
| [neruhealth.com/privacy](https://neruhealth.com/privacy) | Legal name, address, BAA, retention, SMS opt-out. Effective 22 Jul 2026 | Read 14 Dec 2026 |
| [neruhealth.com/terms](https://neruhealth.com/terms) | Not a medical device; human review of AI output; TCPA consent sits with the customer. Effective 5 Dec 2025 | Read 14 Dec 2026 |
| [Neru blog, 25 Nov 2026](https://neruhealth.com/blog/diabetes-awareness-month-180-decisions) | Lara: diabetes refill and shipment calls, written by the CTO | Read 14 Dec 2026 |
| [HME News, 14 Nov 2025](https://www.hmenews.com/article/neru-health-tackles-cpap-adherence-resupply-gaps) | Products, pricing shape, founders, "thousands" of patients at that date | Read 14 Dec 2026 |
| [NikoHealth podcast page](https://nikohealth.com/podcasts/sleep-apnea-ai-innovation/) | Journey scope, SMS then voice, clinical guardrails, resupply modularity. Page image dated 5 Dec 2025 | Read 14 Dec 2026 |
| [Twilio, Searchlight 2025 honorees, 13 Jan 2026](https://www.twilio.com/en-us/blog/company/news/startup-searchlight-2025-winners) | Programmable Voice, SMS, WhatsApp; Chronos adapts by behaviour, language, and payor cadence | Read 14 Dec 2026 |
| Maria Komarova, public work history, seen in search 14 Dec 2026 | One engineer's account of the stack she built at Neru (models, speech vendors, API, integrations). Not a Neru document | Read 14 Dec 2026 |
| [Harvard IQSS, 24 Oct 2025](https://www.iq.harvard.edu/news/2025/10/neru-health-sleep-challenges-scaling-chronic-care-ai) | Pivot, founders, funding cap, early outcome claims | Read 14 Dec 2026 |
| [Better Ventures, 13 Jan 2026](https://medium.com/better-ventures/our-investment-in-neru-health-53cb272a1d5c) | Investor description of Chronos; $4M round participants | Read 14 Dec 2026 |
| [CMS DMEPOS refill requirements](https://www.cms.gov/dmepos-refill-requirements) | What a refill contact must record before an item ships | Read 14 Dec 2026 |
| [Medicare LCD L33718](https://www.cms.gov/medicare-coverage-database/view/lcd.aspx?lcdid=33718) | PAP continued-coverage and adherence definition | Read 14 Dec 2026 |

## Rules for these notes

- **Internal only.** Do not publish or share them outside the company.
- **Record behaviour, never copy material.** Build our own conversations. Do not copy their scripts, layout, or wording.
- **No PHI.** Homepage conversations are Neru's own demo copy. These notes describe the behaviour and leave the demo address out.
- **Vendor claims are claims.** Compliance rates, call reduction, and revenue figures come from Neru, often without a method. They are marked as claims. Where two Neru pages disagree, both numbers are kept.
