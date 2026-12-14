# Virtual voice and the assist

Voice in this market is two businesses that share a phone bill. Patient-side calls book, remind, collect a refill yes, and answer "where is my order". Payer-side calls sit on hold with a health plan for benefits, prior auth, and claim status. A DME intake needs both. They are not the same assistant, and they are not a speech vendor.

## Patient-side

What shipped products actually do on a DME or sleep workflow:

| Product | Direction | What they say happens | Commits? |
|---|---|---|---|
| NikoHealth Voice AI | Outbound, and live transfer | One resupply campaign across voice, SMS, and email. Confirms supplies, quantities, address, and medical-necessity information in the supplier's name. Complex questions transfer to staff while the patient is still on the line | A confirmed call creates the resupply order and sends it to fulfilment. Templates, windows, voice, and retries are the supplier's |
| Neru, Nora and Lara | Outbound and inbound | Setup scheduling, CPAP troubleshooting, adherence, resupply; diabetes shipment and reorder on Lara | Demo and the Lara post show an order taken in the conversation. The terms still require human review. See the Neru folder |
| Linear Health | Inbound and outbound | Scheduling, CPAP and supply questions, reschedule, billing, after-hours. Books into the EHR | Vendor case claims a write-back on the call |
| Brilo | Inbound, their marketing | DME orders from referral calls, delivery scheduling, repair, billing questions. Names Brightree, Bonafide, and Niko as systems it reads | A vendor page. No case study was opened for this note. Treat as a claim that the category is crowded, not as a product we have examined |

The useful shape, shared by Niko and the better clinic products (Assort, Hyro, and others in the round-ups below):

1. Answer or place the call without a queue.
2. Resolve intent before collecting a story.
3. Read live data (schedule, order, eligibility) rather than a script baked last week.
4. Write structured fields, not a paragraph for someone to retype.
5. Transfer with the context when the intent is out of scope, and do it on the same call.

Linear's case study claims the missed-call rate is the number buyers feel (37% to near zero). Neru's Midwest tile claims the same pain as cost (51% fewer calls, their figure). Both are claims. The underlying fact is ordinary: a DME phone rings while the team is in the warehouse or on a setup, and the missed call is a lost setup or a lost resupply.

## Payer-side

Harmony's demo announced benefits and prior-auth **by phone** as coming soon, and showed **browser agents** doing MyCGS, Noridian-style eligibility, and prior-auth status on portals. The phone version is a category of its own:

| Vendor | What their pages emphasise | Side of the phone |
|---|---|---|
| Infinitus | Benefit verification and prior-auth follow-up, mostly payer and pharmacy calls | Payer |
| VoiceCare | Intake, scheduling, benefits, prior auth, portals and voice, a long payer list | Both, with payer reach as the headline |
| Prosper, Hyro, Assort | Scheduling and intake on the patient side; eligibility and prior auth appear as request types for some of them | Both, in different mixes |

A practice-help round-up updated 4 Nov 2026 compared seven vendors from their own pages only (Artera, Assort, Hippocratic, Hyro, Infinitus, Notable, Prosper) and did not test them. It is a map, not an evaluation. Two facts from it are enough for intake design: the market splits patient calls from payer calls, and a business-associate agreement is something the serious pages state and the others often do not. We should not pick a vendor from that table.

Payer voice is hold music, IVR, and a different compliance problem from a patient call. It belongs next to the browser agent we already sketch for portals, as another way to come back with a quoted result. It is a poor first voice to ship. The patient setup call is the one our purposes already name, and the one a demo can show without a payer's IVR in the middle.

## Platforms our product index already names

`AIDocs/product/README.md` listed Broccoli, Vapi, and ElevenLabs beside Harmony as competitors still to study. They are not DME intake products.

| Name | What it is | What it is not |
|---|---|---|
| Vapi | A voice-agent platform: telephony, speech-to-text, a model, text-to-speech, and tool calls. Clinics and agencies assemble a receptionist on it | A DME workflow, a system of record, or a BAA-shaped intake. Any PHI that reaches it needs a contract we have read |
| ElevenLabs | Speech synthesis, and conversational agents built on it. Often the voice in a Vapi-style stack | A healthcare product |
| Broccoli | AI receptionist for home services (plumbing, HVAC, roofing): answer, book, follow up. A job post lists Retell, Vapi, ElevenLabs, Deepgram as the tools | A clinical or DME intake. Relevant later, if the general-business employee answers ordinary calls. Not evidence for PAP, Medicare, or fax |

Buying a speech platform does not produce Neru or Niko's resupply agent. The work is the purpose, the fixed script, the quote rule, the consent, the transfer, and the write into the order. Those are ours. The platform underneath is a replaceable adapter, the same way the document reader is a port.

## What "virtual assist" adds beyond the phone

The products that feel ahead are not voice-only. They are an employee that can change channel inside one task:

- Harmony's no-code sketch: fax arrives, document AI extracts, browser AI checks coverage, voice AI calls the patient to schedule, browser AI creates the order. The voice block was not shown working.
- Neru: Chronos picks text, email, or voice, and a coordinator can tell Nora to switch a patient to phone.
- Niko: one resupply campaign, three channels, call as the follow-up.
- Parachute: when voice is the wrong tool for a physician, a digital form or e-prescribe closes the loop instead.

The assist is the policy: try the next channel, then a person, and record each try on the order. Voice is one channel in that policy.

## Where Connect Answer's voice code stands

This is the current module, not a roadmap:

- Purposes exist for the patient setup call and two payer calls (`domain/calls.py`).
- The script is fixed and versioned. The model cannot invent the words.
- Values survive only with a quote from the person who was called. Otherwise the call is "Needs you".
- The patient call does not disclose the order, the product, the diagnosis, or the insurer, and it does not receive the chart up front.
- The process builder's voice block does not place the call yet. It opens a task for a person (`domain/process.py`).

So the industry move is not "add voice". Voice is named. The move is to let a purpose that already has a script, a quote rule, and a consent check actually run, and to add the channels around it (text first, call if no answer, person if the quote fails). Inbound — the patient calling us — is the gap. Nothing in the purposes above answers a ringing line.
