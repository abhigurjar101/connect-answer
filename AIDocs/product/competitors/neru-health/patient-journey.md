# Neru Health: the patient journey

What the public pages show Nora and Lara doing, in the order a DME patient actually moves. There is no demo recording, so each step is behaviour described by Neru, not a screen we have seen.

The homepage draws one path. Almost nobody quits on night one. The loss is before the first setup, during the first 90 days, and again at resupply. Chronos is what decides who is contacted. Nora is who the patient hears.

## 1. Before the first setup

The homepage demo: Nora texts that the CPAP order is ready and offers a setup time; the patient accepts; Nora confirms and says setup instructions will follow.

The onboarding program says Nora manages assignment of benefits, method of payment, and scheduling. The site does not show the questions, the documents, or what is written back when a patient agrees to assign benefits. Treat "she does AOB and MOP" as a claim about scope, not as a specification.

The podcast page adds earlier steps that the homepage does not demonstrate: lead generation, screening, and home sleep testing guidance. HME News also lists home sleep testing guidance. None of the pages show those calls.

**For intake this is the handoff.** The referral has become an order. Someone still has to book the setup, collect how the patient will pay, and collect the benefit assignment. Harmony's demo had no patient step here (its site only sketched a voice block that calls to schedule). Neru sells that step as a product.

## 2. The first 90 days

Medicare's rule is the reason this program exists. LCD L33718, read 14 Dec 2026, requires, for continued PAP coverage past the first three months, a clinical re-evaluation no sooner than day 31 and no later than day 91. The LCD says that re-evaluation is in person, and that the practitioner documents improved obstructive-sleep-apnea symptoms plus objective adherence: use of at least 4 hours a night on 70% of nights during a consecutive 30-day period anytime in the first three months. If the re-evaluation is late but the criteria are met, coverage starts on the re-evaluation date.

Nora does not perform that re-evaluation. The supplier's problem, as Neru frames it, is getting the patient to the usage threshold so the practitioner has something to document, and so the device is not taken back.

The homepage adherence demo:

1. Chronos reads usage (the example is 2 of the last 3 nights) and starts an outreach.
2. Nora asks about the mask. The patient describes a leak when sleeping on their side.
3. Chronos calls that a sizing problem and sends a one-minute face-scan link (the homepage names MaskFit AR as an integration).
4. The scan result is a different mask. Chronos creates the order. Nora says it will ship and that tracking will follow by text.

The staff side of the same loop: Nora tells a coordinator which patients are likely to stop before day 90, with a one-line reason each (unused nights, pressure feels too strong and they asked for a respiratory therapist, no reply and hours falling). The rest of the list is in Brightree. The coordinator calls the clinical ones and asks Nora to phone the one who is not answering texts, at the hour that patient usually picks up. Nora writes the result back.

HME News: the coaching is tied to data from the CPAP, and the early product was built with clinicians and sleep physicians. Rules for who is contacted are customised per customer on top of a shared framework.

## 3. When the conversation leaves the script

The podcast page is the clearest limit. Asked what happens when a patient says they slept terribly, Moncada says Nora stays on CPAP troubleshooting. There are guardrails on what she may explain. Earlier versions coached insomnia and sleep hygiene; those were pulled back. Complex issues, and topics that are not CPAP, go to a human clinical professional.

The same page says patients often talk to Nora as a confidant (sleep quality, mask preferences, frustrations) and that many forget they are talking to an AI within about 30 seconds. That is his observation, not a study. It is also why the guardrail matters: a patient will say clinical things the assistant is not supposed to handle.

On the podcast page he pictures people keeping the most complex fifth to third of care, and the assistant carrying the repetitive operational load. The terms go further than that picture. They forbid relying on AI output for clinical decisions, device configuration, or diagnostic interpretation at all. See [commercial-claims-and-terms.md](commercial-claims-and-terms.md).

## 4. Resupply

The homepage demo asks whether the patient wants new PAP supplies, states that insurance covers them, and confirms the shipping address on file before the order proceeds. The questions after that are not shown.

HME News: resupply is blended with therapy in one experience, including mask replacement and reorders. Pricing for this program is per patient or per patient campaign (several contacts, plus insurance and compliance checks), and a phone hotline is usage-priced. See the commercial note.

The podcast page's resupply uses:

- Answer inbound resupply calls.
- Pre-qualify the order.
- Check that the patient's compliance logic is met.
- Collect missing data before a person steps in.

Medicare still governs the contact, whether a person or an assistant makes it. CMS's DMEPOS refill page, read 14 Dec 2026: do not ship on a schedule, even if the patient once said to. Before dispensing, document the patient's name, the date of contact, the item, and an affirmative response that they need the refill. The contact has to fall within 30 calendar days before the current supply is expected to run out. Do not deliver sooner than 10 calendar days before that date. Any channel is allowed, including automated text or email, if those elements are captured. A consent to be called is not itself a refill request.

NikoHealth's own voice-resupply page makes the same point for its assistant. Neru's homepage does not mention the 30-day window or the per-item affirmative response. Any equivalent we ship has to store that proof on the order. The conversation is not the record.

## 5. Lara: diabetes supplies

The 25 Nov 2026 post by Maria Grebenshchikova is the only public description of Lara. A customer asked for an assistant on a diabetes supply line; she says the first version was built within a week. Patients call to check a shipment, ask when they can reorder, or replace a failed sensor.

Behaviour she describes:

- Answers after the supplier's office has closed. She says the share of after-hours calls has nearly tripled since spring, with no baseline published.
- On a replacement call, checks whether a refill is due and can take that order, then connects the caller to the manufacturer for the failed sensor. She says nearly half of the callers who were connected also placed the next order on that call.
- Claim: 27,432 conversations in the first few months. No definition of a conversation, no period, no outcome split.

The post's point for suppliers is cost to serve, including a supplier preparing a bid for what she calls Medicare's 2028 competitive bidding round. That round's existence and rules were not checked for this note. The operational point stands without it: refill questions arrive when the office is shut, and each one is a small order plus a routing decision.

The homepage lists Lara as "Diabetes + more therapy areas" and does not describe a third therapy.

## What a person still does

From the pages above, a person is still in the loop for:

- Patients Chronos ranks as clinically at risk (pressure, an explicit ask for a therapist, a leak that survived a new mask).
- Anything off the CPAP script.
- The treating practitioner's day-31-to-91 re-evaluation. That visit is not Nora's.
- Whatever the terms mean by review before reliance. The marketing flow creates a mask order inside the conversation; the terms say a qualified person reviews AI output first. Both are on the record. We have not seen which one the production tenant actually runs.
