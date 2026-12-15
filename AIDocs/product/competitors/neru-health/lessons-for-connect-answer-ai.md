# Neru Health: lessons for Connect Answer AI

What the intake AI should take from Neru, what it should do better, and what it should avoid. These are recommendations from the research, not decisions. Decisions belong in `12-Modernization/` or the module docs.

How the loop actually runs — Chronos decides, Nora talks, a tool writes the order — is in [how-nora-is-built.md](how-nora-is-built.md). That is the page to design a purpose from.

Harmony's lesson still holds for documents: show the evidence, and do not copy an approve-every-stage conveyor. Neru is the other half of the same order. The patient has to be reached, booked, coached, and re-supplied, or the fax intake never becomes revenue.

## Where our intake already is

Read before adding a "voice employee" as if it were new:

| Already in the intake module | Where |
|---|---|
| Three call purposes: book the patient's setup, call the payer for benefits, call the payer for authorization status | `backend/src/connect/modules/intake/domain/calls.py` |
| The script is fixed text in code, versioned. Nothing a client or a browser sends becomes words the assistant says | Same file |
| A value from a call is kept only when its quote is in the transcript and was spoken by the person called. Anything else stays empty and the call goes to a person | Same file |
| A patient call says nothing about the order until name and date of birth match, and it never names the product, the diagnosis, or the insurer. The assistant is not given the patient's details; it asks, and code compares afterwards | Same file |
| A voice block in the process builder still opens a task for a person. Shadow mode only notes the call | `backend/src/connect/modules/intake/domain/process.py` |
| Patient messages a process may send: order received, waiting on the doctor, new insurance card. Messages to the doctor's office go out only from the missing-documents step | Same file |

The platform expectation is already written: fax intake end to end, and AI calls to patients and to payers (`AIDocs/12-Modernization/expectations.md`, flagship use cases, 12 Dec 2026). Neru is evidence for the patient half of that expectation, past the setup call.

## The core difference

| | Neru | Connect Answer AI (intended) |
|---|---|---|
| Where the record lives | In Brightree, Niko, or Bonafide. Neru reads and writes back | We are the system of record |
| Who the assistant talks to | The patient, every day after the order | The patient and the payer, as steps of the same intake |
| When a person acts | Marketing: only the patients Chronos ranks as hard. Terms: before anyone relies on AI output | Only on exceptions, and only with the quote rule above |
| What "done" means | Patient still on therapy at day 90, and the resupply order placed | Order through setup, with adherence and resupply as the next duties on the same patient |

## Adopt

1. **The journey does not end at the sales order.** Intake's success is a setup that happens and a patient who is still using the device when the payer looks. Nora's three programs — book the setup, watch the first 90 days, run resupply — are the duties after qualification. They can be later employees. They should read the same patient and the same order.
2. **One assistant, several channels, a chosen hour.** SMS first was Neru's own sequence and is the right one: text is cheaper and leaves a transcript that is easy to quote. Voice is for people who do not answer, and for inbound. Store the channel and the hour that worked, and try that next time.
3. **Usage data triggers the contact.** A night-count from the device is a better trigger than a day-count on a campaign calendar. The contact should say what was observed in plain language and ask one question. The mask-leak path (ask, then a fit step, then a supply order) is the pattern: the conversation ends in a structured action, not a transcript nobody reads.
4. **A ranked list for the clinician, not a queue of every patient.** The morning message to the coordinator — a few patients, a reason each, the rest filed — matches "Needs you". The reason is the product. "At risk" without the nights, the leak, or the unanswered texts is not.
5. **Inbound and outbound are one employee.** Patients call about shipments and broken supplies when the office is shut. Lara's after-hours refill is the same assistant as Nora's outbound nudge. A hotline that cannot see the order, and an outbound dialer that cannot take the callback, are two products and one confused patient.
6. **Guardrails are a scope list, maintained on purpose.** Neru started broader (insomnia, sleep hygiene) and cut back to CPAP troubleshooting plus supplies. Our scripts are already fixed in code. Keep a written list of purposes, and add a purpose only when its quotes, its escalation, and its Medicare or consent rules are defined.
7. **The refill record is the affirmative response, per item, inside the allowed window.** CMS requires the name, the date, the item, and a yes, within the 30 days before the supply runs out, and forbids shipping on a timer. The call can collect it. The order stores it. A consent flag is a different field.

## Do better than Neru

| Neru's limit | Our answer |
|---|---|
| Overlay on Brightree. Every write is an integration | The note, the order, the transcript, and the quote live on our patient. A Brightree write-back, if a tenant still has one, is a copy |
| Demo states the address on file and asks "is this right?" | Ask the patient to say the address. Compare it in code. Do not speak it first. The call rules in `domain/calls.py` already work this way for the order itself |
| Terms require a person to review every AI output; the demo creates the order in the chat | Keep the quote rule. A proven value can be applied. An unproven one waits. Do not adopt a contract that says "always review" and a product that does not |
| Adherence claims with no stable denominator | Publish our own rate from the tenant's data: setups, patients meeting the LCD's 4 hours / 70% test, resupply orders with a stored yes. Method next to the number |
| Clinical coaching and Medicare compliance blended in the marketing | The practitioner's day-31-to-91 visit stays a clinical step. The assistant can chase usage and missing documents. It does not declare the patient compliant |
| De-identified transcripts may train their models, per the privacy policy | Corrections stay in the tenant as structured feedback on a field or a decision, the same loop Harmony's proposal hinted at and our expectations already ask for |
| Hotline priced apart from the system of record | Contacts are a meter on the tenant, beside faxes and orders |

## Avoid

- **Speaking PHI to confirm it.** Convenience in the resupply demo. Wrong for a line anyone can answer.
- **Letting the assistant change device settings or interpret a sleep study.** Their terms forbid it. Our scripts should not have the words for it.
- **Shipping resupply because a campaign calendar said so.** Medicare denies that, assistant or not.
- **Treating "patients forget it is AI" as a goal.** Disclosure at the start is a legal duty in some states and the honest default in all of them. See the omnichannel note. Design the sentence into the script, not into a follow-up patch.
- **Copying Nora's voice, names, or scripts.**
- **Quoting their 84%, their 51% fewer calls, or their $2 million** in anything a customer sees.

## What this does not replace

Neru does not read the fax, split the packet, match the patient, or apply an LCD. Harmony and our intake module do. A tenant who buys both today is paying one vendor to create the order and another to talk to the patient. The platform opportunity is that both duties share one order, one evidence trail, and one "Needs you" list.

The industry picture of how those duties sit with fax, e-prescribe, and payer calls is [../../industry/omnichannel-intake/README.md](../../industry/omnichannel-intake/README.md).
