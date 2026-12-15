# Omnichannel intake: industry notes

How DME and adjacent healthcare intake is moving: every way an order arrives goes into one pipeline, a person sees only what the system cannot prove, and a voice assistant finishes the work a document cannot (the patient, the payer, the missing page).

Status: research notes from public sources, collected 14 Dec 2026. Written for Connect Answer's intake AI. These notes are not decisions; decisions go to `12-Modernization/` or the module docs.

This is the industry frame around two competitor folders. Harmony is the document pipeline with a person approving each stage: [../../competitors/harmony/README.md](../../competitors/harmony/README.md). Neru is the patient conversation after the order exists: [../../competitors/neru-health/README.md](../../competitors/neru-health/README.md).

## Read in this order

| File | What it covers |
|---|---|
| [how-the-automation-is-built.md](how-the-automation-is-built.md) | The machine to design from: document runtime, conversation runtime, what code commits |
| [channels.md](channels.md) | What "omnichannel" means for a DME order, inbound and outbound |
| [minimize-hitl.md](minimize-hitl.md) | How vendors decide what a person still has to touch |
| [virtual-voice.md](virtual-voice.md) | Patient-side and payer-side voice, and the platforms behind them |
| [rules-that-bound-it.md](rules-that-bound-it.md) | Medicare refill proof, TCPA, disclosure, clinical scope |
| [lessons-for-connect-answer-ai.md](lessons-for-connect-answer-ai.md) | What to build into intake, and what this repo already has |

## The shift in one paragraph

Fax AI was the first product. It classifies pages, extracts fields, and leaves a person to check. Buyers have started to say that is not enough: about half of faxed orders are incomplete, the chase is still phone and fax, and the patient is never in the loop. The products shipping in 2025–2026 add two things. First, a confidence dial so high-confidence steps commit and the rest wait, with the human reviewers measured too. Second, a voice and text assistant that calls the patient or the payer, confirms a narrow set of facts, and either writes a structured result or transfers the call with the context intact. The system of record is where this lands. An assistant whose output sits in a side portal recreates the re-keying it was bought to remove.

## The one-line lesson

One order, fed by every channel, with a person in the loop only where the evidence is thin. Voice is not a separate product. It is how that order asks a question the fax did not answer.

## Sources

| Source | What it gave us | Date |
|---|---|---|
| [Parachute Health, AI intake for DME](https://www.parachutehealth.com/blog/ai-intake-for-dme/) | Why fax-only AI stalls, and their e-prescribe loop. Vendor claims | Read 14 Dec 2026 |
| [NikoHealth, fax AI and voice resupply](https://nikohealth.com/nikohealth-expands-ai-ecosystem-with-seamless-integrations/) | Built-in fax review versus voice that creates the resupply order. Updated 24 Nov 2026 | Read 14 Dec 2026 |
| [Tennr product](https://www.tennr.com/product) and [December 2025 DME bulletin](https://www.tennr.com/bulletins/tennr-refresh-december-2025/dmes) | Autopilot, and why measuring the human reviewer matters | Read 14 Dec 2026 |
| [Tennr, Performance Home Medical](https://www.tennr.com/customer-stories/performance-home-medical) and [Medical Service Company](https://www.tennr.com/customer-stories/medical-service-company) | DME intake case claims | Read 14 Dec 2026 |
| [Healthcare AI Guy, Tennr interview, 21 Aug 2025](https://www.healthcareaiguy.com/p/company-deep-dive-tennr) | The confidence dial in the CEO's words | Read 14 Dec 2026 |
| [Linear Health, Texas Sleep Medicine](https://linear.health/case-studies/texas-sleep-medicine) | Fax, forms, EHR messages, and phone in one pipeline; voice contact center. Vendor case | Read 14 Dec 2026 |
| [CMS DMEPOS refill requirements](https://www.cms.gov/dmepos-refill-requirements) | What a refill contact must record | Read 14 Dec 2026 |
| [Medicare LCD L33718](https://www.cms.gov/medicare-coverage-database/view/lcd.aspx?lcdid=33718) | PAP adherence and the practitioner's re-evaluation | Read 14 Dec 2026 |
| [California Health & Safety Code § 1339.75](https://leginfo.legislature.ca.gov/faces/codes_displaySection.xhtml?lawCode=HSC&sectionNum=1339.75.) | Generative-AI disclosure for clinical communications. AB 3030, from 1 Jan 2025 | Read 14 Dec 2026 |
| FCC fact in [Rosenberger + Kawabata](https://www.rosenberger.law/blog/utah-ai-policy-act-voice-agents-disclosure/) and [Retell, 10 Dec 2026](https://www.retellai.com/blog/state-ai-disclosure-laws-voice-agents) | AI voice is an artificial voice under the TCPA (FCC, Feb 2024). Retell is a vendor summary of state laws, checked by them on 9 Dec 2026 | Read 14 Dec 2026 |
| Harmony and Neru folders | The two ends of the same intake | 9–14 Dec 2026 |

## Rules for these notes

- **Internal only.**
- **Record behaviour, never copy material.**
- **No PHI.**
- **Vendor claims are claims.** Case studies are the vendor's. Statutes are quoted for what they say; whether a given DME supplier is inside a state disclosure law is a legal question this note does not answer.
