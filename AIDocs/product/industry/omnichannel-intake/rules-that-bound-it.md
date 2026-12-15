# Rules that bound an intake assistant

The constraints that show up in every serious DME voice and resupply product. This note says what the public texts say. It is not a legal opinion. Whether a given tenant, call, or state is in scope is a question for counsel before a purpose is turned on.

## Medicare refill: the conversation is not the record

CMS, [DMEPOS refill requirements](https://www.cms.gov/dmepos-refill-requirements), read 14 Dec 2026:

- Do not ship a refill on a timer, even if the patient once authorised automatic shipment.
- Before dispensing, document contact with the patient or their representative and an affirmative response that they need the refill.
- For a shipped item, the record has the patient's name, the date of contact, the item requested, and the confirmation. The contact falls within 30 calendar days before the current supply is expected to end.
- Do not deliver sooner than 10 calendar days before that end.
- Any channel is allowed, including automated text or email, if those elements are what gets stored.

LCD L33718 says the same window in the PAP local coverage determination: contact no sooner than 30 calendar days before the supply ends, delivery no sooner than 10.

NikoHealth's voice article repeats this and adds the operational distinction their own product needs: permission to receive a call is not a refill request. A patient who has opted out is not called. Neru's homepage resupply demo does not show the window or the per-item yes. Any assistant we ship stores the yes on the order, per item, with the date, or it does not ship.

## Medicare PAP adherence is a practitioner's act

LCD L33718, continued coverage of a PAP device after the first three months: no sooner than day 31 and no later than day 91, the treating practitioner re-evaluates the patient in person and documents that obstructive-sleep-apnea symptoms have improved, and reviews objective adherence. Adherence means at least 4 hours a night on 70% of nights during a consecutive 30-day period sometime in the first three months. A late re-evaluation that still meets the test starts coverage on the date of the visit, not on day 91.

An assistant can watch hours, ask about a leak, and chase the paperwork for that visit. It cannot complete the visit, and it cannot tell the patient or the claim that compliance has been met. Neru's marketing stands next to this rule; their terms say they do not practise respiratory therapy. The split is the right one.

## TCPA: an AI voice is an artificial voice

The FCC's February 2024 declaratory ruling treats current AI-generated voices as "artificial voices" under the Telephone Consumer Protection Act. Outbound calls that use an artificial voice need the called party's prior express consent, and a marketing call needs the written form of that consent, subject to the usual exceptions. A law-firm summary of that ruling also notes the identification requirement: the call says who is responsible and gives a number. Sources: Rosenberger + Kawabata's discussion of the ruling, and Retell's 10 Dec 2026 review.

Retell, a voice vendor, reports that as of 9 Dec 2026 the FCC had not adopted a final rule that would add an AI-specific disclosure on top of that. Their post is a secondary summary. Do not treat "no final rule yet" as permission to stay silent, and do not treat it as a stable fact without counsel checking the docket.

Neru's terms put TCPA consent on the customer and let Neru stop sending if the consent is missing. That is the right split for a platform too: the tenant holds the consent, the purpose refuses to run without it, and a STOP on a text is stored where the next campaign can see it. A Medicare refill contact still needs its own yes. The two flags are different fields.

Resupply talk that promotes supplies ("your insurance covers a new mask, shall we send it?") can look like marketing even when the supplier believes it is an operational refill. That classification is counsel's. The product should be able to mark a purpose as marketing so the stricter consent is what the gate checks.

## State disclosure that the caller is not a person

**California.** Health and Safety Code § 1339.75 (AB 3030, effective 1 Jan 2025) requires a health facility, clinic, physician's office, or group-practice office to disclose when generative AI produced a communication of patient clinical information. For audio, the disclaimer is spoken at the start and at the end, and the communication tells the patient how to reach a human. The duty does not apply when a licensed or certified provider has read and reviewed the communication. The statute's definition of clinical information excludes administrative matters, and it names appointment scheduling, billing, and other clerical or business matters as examples.

A DME supplier is not in that list by name. Mask coaching is easier to argue as clinical than a setup reminder is. Counsel decides whether a tenant is a covered entity under this section and whether a given purpose is "clinical information". The product consequence is smaller than that question: every clinical-sounding script can say, at the start and the end, that the caller is an artificial assistant and how to reach the supplier. Scheduling scripts can use the same sentence. One sentence covers the strict reading and costs nothing on the loose one.

**Utah and other states.** Utah's Artificial Intelligence Policy Act has been amended since 2024. A law-firm note on the original act, and Retell's review dated 10 Dec 2026, both describe a disclosure duty, stricter when a regulated occupation is involved, and a safe harbour when the assistant itself says it is not a person. Retell lists further states. Those are secondary sources. The implementation default is the California sentence above, plus a counsel pass on the tenant's states before outbound voice is enabled. Neru's CEO already treats "say so at the start, in some states" as a requirement of the product rather than a surprise.

## HIPAA and the speech vendor

A transcript, a recording, and the device-usage fact that triggered the call are PHI when they are about a patient. Consequences that match how this platform already treats documents:

- The speech vendor is a business associate, or the audio never leaves a tenant boundary we control. Neru's privacy policy is written around a BAA. Niko names HIPAA, ISO 27001, and SOC 2 for its own stack; Neru's public pages do not name those certificates.
- The model sees the minimum it needs to ask the next question. Intake's call rules already refuse to hand the assistant the chart (`domain/calls.py`). That is the pattern to keep when a channel is added.
- Logs go through the redaction processor. A transcript does not get pasted into an application log, a prompt trace, or a hosted tool.
- De-identification for model training is a tenant-contract decision. Neru's privacy policy claims it. It is not our default. Corrections stay as structured feedback on the order.

## Clinical scope is a list, not a vibe

Neru's public history is the cautionary one: they coached insomnia, then stopped, and now escalate anything that is not CPAP troubleshooting. Their terms forbid device-configuration advice and diagnosis. Our scripts are fixed in code for the same reason. A new purpose is a new script, a new quote schema, and an explicit escalation, not a broader prompt.

Pediatric patients are the gap in Neru's terms, which say the service is not for anyone under 18. DME suppliers do serve children. A platform rule of "no minors" would be Neru's choice, not a clinical fact. A purpose that can reach a minor needs a guardian path and a separate review. Do not discover that on a live call.

## What the assistant may write

Across Niko, Tennr, and our own quote rule, the safe commit is small:

| May commit when proven | Waits for a person |
|---|---|
| A yes to a named item, inside the refill window, with name and date | Any item the patient did not say |
| An address the patient stated, matched to the record | An address the assistant read aloud for a "yes" |
| A chosen setup slot that exists on the calendar | A clinical change: pressure, a new diagnosis, "compliant" |
| A payer fact quoted from the call or the portal | A blank field filled by guessing |

Harmony's browser agents that store a portal's TOTP secret, so the agent can pass MFA alone, stay out of this list. The Harmony notes already mark that as a security decision with a default of no.
