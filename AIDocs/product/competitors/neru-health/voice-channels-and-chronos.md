# Neru Health: voice, channels, and Chronos

## Nora is one employee on three channels

The podcast page says they started with SMS because it was the smallest thing that worked, then added voice and email. Patients call Nora, text her, or email her. The homepage says she runs on the supplier's phone system and picks the channel and the hour each patient answers.

That choice is the product difference versus a dialer. A campaign that always calls, or always texts, misses the patients who only answer the other way. NikoHealth's built-in voice resupply makes the same observation: text and email cover many patients, and the call is how you reach the rest, including as a follow-up when the first channel got silence. See the omnichannel note.

What "the hour they answer" implies, and what Neru does not publish: a stored preference or a learned window per patient, quiet hours, and a stop when the patient opts out. The privacy policy does say SMS stops when the person replies STOP, with the caveat that some operational or legally required messages may continue, and that the customer — the DME — is responsible for TCPA consent when Neru sends on the customer's behalf.

## Chronos

The homepage calls Chronos a decision engine that builds "each patient's evolving behavioral fingerprint" so the same steps (setup, adherence, resupply) fire differently per patient. The examples on the page are concrete, and they are the better guide:

| Trigger Chronos is shown using | Action |
|---|---|
| Usage on 2 of the last 3 nights | Nora asks about the mask |
| Side-sleeper leak | A mask-fit link, then a supply order for the size the scan returned |
| No reply to texts, usage down | A phone attempt at the hour the patient usually answers |
| Resupply due and coverage in force | Nora asks, then confirms the address on file |
| A coordinator's instruction | Phone one named patient and write the result to Brightree |

Better Ventures (13 Jan 2026) describes Chronos as parsing real-time device data for coaching and predictive analytics, and as covering adherence, resupply, and clinical workflow together. Harvard IQSS calls it a digital-phenotyping engine across behavioural and clinical archetypes. Neither page shows a model card, a feature list, or an evaluation.

Device data named on the homepage: AirView and React Health, read daily. The assistant reaches patients who slip and hands clinicians the ones who need a person. We did not see the data fields, the latency, or what happens when the device vendor's feed is down.

## What is written back

The homepage and the podcast page agree on the loop: read the record before the contact, write the note after it, so a person continues from where Nora stopped. The staff demo files an at-risk queue in Brightree. The mask demo creates an order. The resupply demo is heading toward an order once the address is confirmed.

So Neru is not only a note-taker. For resupply and mask replacement, the conversation is how the order is born. That is a write into the system of record, with the same risk Harmony's browser agents carry when they "write data": a wrong item or a wrong address becomes a shipment. Harmony shows the write and waits for Approve. Neru's demo does not show a review screen. Neru's terms say the review happens. See [commercial-claims-and-terms.md](commercial-claims-and-terms.md).

## Inbound and outbound

Both directions are in market:

- **Outbound.** Chronos decides who to contact. Setup reminders, adherence nudges, resupply offers.
- **Inbound.** A hotline patients call. The podcast page claims hotline access for more than 10,000 patients. One homepage tile is a PAP troubleshooting hotline that the customer used to absorb inbound volume. Lara is described entirely as inbound: the patient calls about a shipment, a reorder, or a dead sensor.

HME News prices the hotline on usage, separately from the per-patient campaign. A supplier can buy the outbound program, the inbound line, or both.

## What the assistant is allowed to know

Neru does not publish the prompt. Two public constraints are still usable:

1. **Clinical scope.** CPAP troubleshooting and supply logistics. Insomnia coaching was removed. Off-script goes to a clinician (podcast page).
2. **Contract scope.** The terms forbid using AI output for diagnosis, device configuration, or clinical judgment, and they put review on the customer.

Connect Answer's intake call rules are already stricter on identity than anything Neru publishes. `backend/src/connect/modules/intake/domain/calls.py` says a patient call reveals nothing about the order until the patient has given name and date of birth, never names the product, the diagnosis, or the insurer, and is not handed the patient's details: it asks, and code compares the answer with the record afterwards. Neru's resupply demo states the address on file and asks the patient to confirm it, which is the opposite disclosure pattern. Confirming an address is convenient and it tells anyone who picked up the phone where the patient lives. That is a design choice to reject, not to copy.

## Disclosure that the voice is artificial

Moncada told NikoHealth's podcast that some states require the assistant to say it is artificial at the start, and that this is one of the hard parts of the product. The omnichannel note records the federal and state sources behind that sentence. Neru's terms add that the customer owns consent for the call or text. The privacy policy says the same.

A disclosure sentence and a consent flag are part of the channel, not a footnote on the prompt.
