# Omnichannel intake: lessons for Connect Answer AI

Recommendations from the industry notes, not decisions. Decisions belong in `12-Modernization/` or the module docs.

The build-level version of this page is [how-the-automation-is-built.md](how-the-automation-is-built.md): the document runtime and the conversation runtime, mapped onto the intake stages we already have, with the model proposing and code committing.

The owner-facing expectation is already written (`AIDocs/12-Modernization/expectations.md`, 12 Dec 2026): one ingestion pipeline from fax, email, API, and partners; fax intake through to patient notification; AI calls to patients and for authorizations. Harmony showed the document half with a person on every stage. Neru showed the patient half after the order. This note is how those two halves are being joined in the products DME buyers can purchase now.

## The core difference

| | Typical 2026 competitor | Connect Answer AI (intended) |
|---|---|---|
| System of record | Theirs or the customer's EHR. AI sits beside it | Ours. Channels write the order, they do not feed a side inbox |
| Human review | Either every stage (Harmony) or a confidence dial the supplier controls (Tennr) | Exception only, on top of the quote rule we already use for documents and calls |
| Voice | Often a second vendor (Neru, a speech platform, a payer-call specialist) | A purpose on the same order, with the same evidence |

## Adopt

1. **One order, many channels.** Fax, email, portal, phone, and text attach to the same patient and the same order, with the channel stored on the artefact. A side portal that a person re-keys is the failure mode NikoHealth's own article warns about. Parachute is right that fax AI alone leaves the physician loop on fax: the missing-document step has to be able to ask in a structured way, not only to send another fax.
2. **A ladder, not a blast.** Text or email first when that channel has worked, then a call, then a person, live if the patient is still on the line. Remember the channel and the hour. Neru and Niko both sell this. Our process messages already exist for a few patient texts; the call purposes exist and do not run yet.
3. **Autopilot per step, behind proof.** Tennr's dial is the model to copy in spirit. A step may commit without a person only after its accuracy is measured, the supplier can see the rate and turn the step off, and the people who still review are sampled too. Silence is not accuracy. Our quote rule is the floor under the dial: no quote, no write, whatever the score says.
4. **Different steps, different bars.** Page classification and a matched existing patient are not the same risk as a new patient, a ship-to address, or a resupply. Niko still makes a person save fax extraction, and lets a confirmed resupply call create the order. That split is coherent. Copy the split, not a single "touchless %" for the whole intake.
5. **Voice purposes we have already named, before new ones.** Book the setup. Call the payer for benefits. Call the payer for authorization status. Each already has a fixed script and a quote check. Inbound ("where is my equipment", "I need supplies") is the addition the hotline products are selling, and it is not in the purpose list today.
6. **The refill yes is a field.** Name, date, item, affirmative response, inside the 30-day window, delivery no sooner than 10 days. CMS allows the yes to arrive by text or by call. The order stores it either way.
7. **Disclosure and consent on the contact, checked by the purpose.** The script says the caller is artificial, at the start, and again at the end of anything clinical. The purpose does not run without the tenant's consent flag. STOP sticks. Marketing consent is a separate flag if counsel classes a resupply offer as marketing.
8. **Ranked exceptions.** Neru's morning list — a few patients, a reason each — is the same idea as "Needs you" and as Tennr "move the right cases first". The reason is the evidence (the quote, the missing field, the nights unused), not a score alone.

## Do better than the pack

| Their limit | Our answer |
|---|---|
| Harmony: a click every stage, so safe steps wait behind unsafe ones | Per-step dial. The person sees the step that has not earned Autopilot |
| Niko fax: nothing commits, so the person remains the save button | Quote plus measured accuracy can commit the boring fields. The person keeps the rest |
| Neru demo: speaks the address and asks for a yes. Terms: a person reviews everything | Patient states the value. Code matches it. Proven values apply. The contract and the product say the same thing |
| Speech platforms (Vapi, ElevenLabs) sold as if they were intake | They are adapters under a port, like the document reader. The purpose, the script, and the write stay in the intake module |
| A second vendor for "patient engagement" after intake | Setup, adherence watch, and resupply read the same order. They can ship later. They should not be a second chart |
| Case-study percentages with no method | Our analytics already planned in the Harmony lessons: touchless rate, time to ready, exceptions, with the method beside the number |

## Avoid

- **Autopilot without a sampled reviewer.** Tennr's bulletin is explicit: a human safety net that nobody checks is a second black box.
- **Guessing a blank.** Niko leaves the field empty. So do we, when the quote is missing.
- **Storing a payer portal's MFA secret** so an agent can log in alone. Already rejected as a default in the Harmony notes.
- **Declaring a patient PAP-compliant** from device hours. The practitioner's visit between day 31 and day 91 is the coverage event.
- **A no-minors rule copied from Neru.** Their terms exclude under-18s. Pediatric DME needs a guardian path, designed on purpose.
- **Sending transcripts to a hosted tool** that has no business-associate agreement, including any research or debugging tool.

## A sequence that matches the code we have

This is a reading of what is already named, not a build plan.

1. Documents, on the quote rule, from fax and email. This is the intake module now.
2. The missing-document ask, to the physician, which already exists as a step, extended so the answer can return as a structured fix and not only as another fax.
3. The patient setup call, purpose `patient_schedule`, which is specified and still opens a person task from the process builder.
4. Text as the first try for that same purpose, falling through to the call.
5. Payer calls for benefits and authorization status, same quote rule, beside the browser-agent path for portals.
6. Resupply and 90-day adherence as later duties on the same patient, with device data as the trigger and the CMS refill record as the gate. Neru is the competitor study for that duty.

Harmony's G15 (voice) was left as strategic in [../../competitors/harmony/lessons-for-connect-answer-ai.md](../../competitors/harmony/lessons-for-connect-answer-ai.md). These notes are the industry brief for it. They do not replace a design.
