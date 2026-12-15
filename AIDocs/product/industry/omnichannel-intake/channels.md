# Channels: what omnichannel intake means for a DME

Omnichannel here is not a marketing inbox. It means every way an order starts, and every way it gets finished, lands on one order in the system of record. Staff do not check a fax queue, an email box, a phone log, and a portal and then retype.

Connect Answer's expectations already ask for this on the inbound side: "one pipeline for patient and order data from fax, email, API, partners and legacy migration" (`AIDocs/12-Modernization/expectations.md`, 12 Dec 2026). The industry in 2026 adds the outbound half: the order itself contacts the patient, the physician, and the payer.

## Inbound: how the order arrives

| Channel | What actually arrives | Who is productising it |
|---|---|---|
| Fax | Still the main path. Parachute says roughly 80% of HME orders arrive by fax (their claim, Nov 2025 blog; they point at other articles for some of the cost figures, which this pass did not re-read) | Harmony, Tennr, NikoHealth AI Fax, Parachute AI Intake, our intake module |
| Email with attachments | Same packets as fax, plus a thread | Harmony's mailbox agent sorts fax and email together |
| E-prescribe / portal | A structured order from the physician, patient and items already fields | Parachute Health. NikoHealth names them as the electronic-order partner |
| EHR message | A referral inside athena, Epic, or similar | Linear Health's sleep case study puts EHR messages in the same pipeline as fax and phone |
| Phone and voicemail | A coordinator or a patient dictating demographics and the item | Linear (inbound voice), Neru and Niko (inbound resupply and support) |
| Web form | Patient or referral-source form | Linear |
| Patient text or photo | Insurance card, a missing signature page, "yes, send the supplies" | Niko and Neru on resupply; CMS allows text as the refill contact if the proof is stored |
| Partner API | A referring network or another automation pushing an order | Niko's open API (Tennr, Parachute, and others write into Niko). Our expectations name API and partners |

Parachute's argument, which matches what Harmony's demo could not finish: reading the fax is half the work. When the packet is missing a signature or a face-to-face note, the correction still goes out by fax or by a phone call that is hard to book. Their loop is: AI intake flags the gap, the physician fixes it on a fax or a digital form, and the physician is invited to e-prescribe the next order so the gap does not come back. Their claims for that loop (98% clean orders, 10× faster processing, 80% less manual work, 90% faster time to revenue, versus 50% clean and $20 of labour saved from digitising fax alone) are theirs. The design point does not depend on the percentages. **A fax pipeline that cannot send a structured question back to the sender stays a typing aid.**

NikoHealth's November 2026 article says the same thing from the system-of-record side. AI that lands in a side portal still has to be re-keyed into the patient, the order, and the claim. They built fax AI and resupply voice into Niko, and they left an API for specialists (Tennr for referrals, Parachute for electronic orders, sovaSage for therapy, and a patient-engagement partner they call Notable Systems — this note does not treat that name as Notable Health).

## Outbound: how the order gets finished

| Who is called or written | Typical job | Who is productising it |
|---|---|---|
| Patient | Book setup, confirm address and coverage, collect a refill yes, chase a missing insurance card | Neru, Niko Voice AI, Linear, our `patient_schedule` purpose |
| Physician office | Missing written order, face-to-face, signature | Harmony (outbound fax with a reference), Parachute (digital form), our missing-documents step |
| Payer, by phone | Benefits, authorization status, claim status | VoiceCare, Infinitus, Prosper (see [virtual-voice.md](virtual-voice.md)); our `payer_benefits` and `payer_auth_status` purposes; Harmony's browser agents do the portal version |
| Payer, by portal | Eligibility, same-and-similar, prior auth | Harmony browser agents, Tennr, Niko eligibility from the extracted insurance |

The pattern across Niko, Neru, and Linear is a **ladder**, not a blast:

1. Text or email where the patient has answered before.
2. A call if they have not.
3. A person if the call cannot finish, joined live when possible so the patient does not have to phone back.
4. A different hour next time, because the miss was often the clock, not the message.

Neru states step 4 as a feature (Chronos picks the channel and the hour). Niko states steps 1–3 for resupply and lets the supplier set call windows, retries, and escalation.

## One pipeline

Linear's Texas Sleep Medicine case study is the clearest picture of the whole thing in one product, and it is a vendor case (page read 14 Dec 2026; the page itself shows no publication date). A sleep practice with CPAP and DME, on athenahealth, had referrals in fax, web forms, and EHR messages, and a 37% missed-call rate. Linear says those channels now feed one pipeline that extracts demographics, insurance, the referring provider, and the clinical indication; matches or creates the patient; attaches the documents; checks eligibility; and books by SMS, email, and voice. Inbound voice covers new-patient scheduling, CPAP and supply questions, rescheduling, billing, and after-hours, with a warm transfer. They claim the missed-call rate went to near zero, five tools became one, and hundreds of dormant patients were rebooked. The screenshot on the page is labelled illustrative and fictional. Take the shape. Do not take the rate.

What "one pipeline" has to mean in data, or it is only a shared login:

- One order (and one patient) that every channel attaches to.
- A channel on each inbound artefact: fax, email, portal, call, text.
- The outbound touch stored on that order: who was asked, on which channel, at what time, what they answered, and the quote.
- Identity resolved before two artefacts about the same person become two orders. Harmony's split step and Niko's "match or create" are the document version. Voice needs the same match, with the stricter rule that the assistant does not reveal the record in order to ask.

## What is still fax, on purpose

E-prescribe will not replace fax on any timeline these pages commit to. Parachute's own post treats fax as the majority path and sells a bridge off it. Intake that refuses a fax in order to look modern drops the referrals. Intake that only reads faxes leaves the physician and the patient outside. Both channels stay. The order does not care which one filled a field, as long as the evidence is attached.
