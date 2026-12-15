# How the intake automation is built

The machinery behind the products in these notes, written so we can design Connect Answer's intake from it. This is the concept to port. It is not a decision, and it is not a vendor's private design: each piece is tied to a public description. Where a page is a case study or a résumé, it is marked that way.

Our intake already has the skeleton this machinery hangs on. Stages run `sort → read → patient → order → qualify → documents → eligibility → same_similar → authorization → registration → checks → review → schedule → handover → done` (`backend/src/connect/modules/intake/domain/workflow.py`). Sub-employees already own those jobs: document sorter, order processor, patient matcher, qualification checker, document chaser, eligibility checker, prior-auth assistant, scheduling assistant. The research below says what each of those jobs does in the products that are shipping, and where a model stops and code starts.

## The split every serious product makes

Two runtimes, one order.

| Runtime | What it consumes | What it is good at | What it must not do alone |
|---|---|---|---|
| Document | Fax, email PDF, portal upload, a photo of a card | Classify a page, split a packet, propose fields, point at the words | Commit a value whose words are not on the page |
| Conversation | Phone, SMS, email thread | Ask the one missing question, book a slot, collect a refill yes, transfer | Invent a field, speak the chart in order to confirm it, or declare a patient compliant |

Tennr, NikoHealth, Harmony, and Neru all run some version of this split. They differ in who is allowed to commit.

| Product | Document commit | Conversation commit |
|---|---|---|
| Harmony | A person approves the stage, then the write to the EHR happens | Voice was announced, not shown. The site's builder sketches a voice block in the same workflow as document and browser blocks |
| NikoHealth | The model does not save. An unsure field is left blank. A person confirms | A resupply call that confirmed item, quantity, and address creates the order. Anything else transfers live |
| Tennr | A step commits on its own only after that step's measured accuracy clears a bar the customer set. Sampling continues | Patient engagement is a module on the same orchestration engine, not a second product. Their CEO said in August 2025 that calling was starting to work and would sit inside the workflow |
| Neru | Not their product. They start from a record that already exists | The demo creates a mask order and a resupply inside the chat. The terms still require a person to review AI output before reliance |

Connect Answer's rule is already the strict one, and it should stay the floor under every row of that table: a proposed value is kept only when its quote is in the source (the page for a document, the other party's words for a call). No quote, no write. Autopilot is a later switch on top of that floor, per stage, not a replacement for it.

## Document runtime, stage by stage

This is the sequence NikoHealth publishes for AI Fax (their article updated 24 Nov 2026) and the sequence Tennr's June 2025 release describes as an orchestration engine plus specialised models. Harmony's demo walks the same bones with an approval between bones. The names in parentheses are our stages and sub-employees.

### 1. Accept the artefact (before `sort`)

One inbound adapter per channel writes the same kind of record: channel, received time, raw bytes, and a pointer at the transmission (fax id, email id, portal order id). Tennr's June 2025 announcement says referrals arrive by fax, email, or e-portal and are handled by one platform. Niko says a side tool that does not write the system of record just creates a second typing job.

Nothing clinical is decided here. A failed fetch (fax vendor down, empty PDF) is an exception on the artefact, not a blank patient.

### 2. Read the page into lines (`sort`, document sorter)

OCR or a vision model produces lines, each with text and a box on the page. Our document port already does this and does not interpret the lines (`AIDocs/12-Modernization/ocr-design.md`). Tennr's public description of RaeLM is the other choice: a vision-language model trained for these documents, so classification and reading are one model. Their CEO (Healthcare AI Guy, 21 Aug 2025) said the models under that are fine-tuned open-source models (he named Mistral and Llama) behind an orchestrator that can swap the model when a better one appears. The newsletter's own summary, which is not the CEO speaking, says RaeLM was trained on a very large set of anonymised documents. Treat the training-set size as the newsletter's claim.

**Concept to port:** keep reading behind a port, as we do. The model may change. The line, the box, and the confidence of the line are the contract the rest of the pipeline uses. If the reader does not return a place on the page, no later screen can highlight it. Harmony's citations and our quote check both depend on that.

### 3. Classify and split (`sort`)

Each page gets a type: standard written order, face-to-face, sleep study, insurance card, prior-auth letter, cover sheet, junk. A packet with two patients becomes two orders. Niko lists this as classify, then separate. Harmony's intake agent splits and assigns pages to a patient. Our document sorter's duties already say this, including "opens one order for each patient" and "marks a fax it cannot read as an exception".

The model proposes the type and the grouping. Code commits them when the proposal is stable, and opens "Needs you" when two patients are tangled or a page has no type. Tennr's point, from the same CEO interview: the customer sets how sure is sure enough. His illustration was that a 99% bar might automate about a fifth of the work and a 97% bar closer to half. Those percentages are his example, not a measurement of our faxes.

### 4. Propose fields (`read`, order processor)

The model returns fields (patient, doctor, insurance, product, dates) as proposals. Each proposal carries the quote and the page. Our order processor already "reads every fax twice and compares the two readings" and "checks each value against the words on the page". That double read is the same idea as Harmony's second review agent: a checker that names disagreements rather than a single score.

Niko's published failure mode is the one to keep: if the model is not sure, the field stays empty. It does not guess. A person fills the empty field. Guessing is how a faint fax becomes a wrong date of birth.

### 5. Resolve entities (`patient`, and the doctor/payer/product matches inside `order`)

For each entity the model does not "pick the winner" in secret. It returns candidates. Code applies the match rule we already state for patients: one clear match links, none creates, several or a thin match (name and date of birth only) waits for a person. Harmony stores the candidates, the pick, and what each alternative would have done, and shows them. That record is the audit, not a log line.

### 6. Decide with rules (`qualify`, `eligibility`, `same_similar`, `authorization`)

Tennr's June 2025 announcement describes RaeLM as models trained to read a document against payer criteria and flag a denial before the claim, not as a chatbot that "knows coverage". Harmony stores Medicare LCD logic as editable rules and shows each condition with the quoted evidence. Our qualification checker already applies tenant rules and lists what is missing.

**Concept to port:** the model may pull a quote out of a sleep study ("AHI 12"). The rule in code decides whether that quote satisfies the payer. The model does not invent the threshold. Eligibility and same-and-similar are either a clearinghouse call or a portal agent (Harmony's browser agents). The result is stored as what the payer said, next to what we have, which is Harmony's verification note.

### 7. Ask for what is missing (`documents`, document chaser)

The chaser's job is already specified: one request for everything missing, sent to the doctor's fax, reminders up to a limit, a person if the office never answers, and the order resumes when the pages come back. Parachute's addition is that the request should also be a structured form, and the sender should be invited to stop using fax next time. Tennr describes the same outreach as a step in the orchestrator, not a clerk's memory.

The answer is a new artefact on the same order (step 1 again), not a new order.

### 8. Commit or wait (`review`, then `handover`)

Our Intake employee already "stops any order that is not at High confidence for a person". The industry dial is finer than one confidence on the whole order:

- A stage whose quotes are present and whose match is unique can move without a person.
- A stage with an empty required field, a disagreement, or a low-confidence line waits, and the wait is one card with the evidence on it.
- After a stage is trusted, keep sampling it. Tennr's December 2025 bulletin says a human reviewer who is never checked is a second black box. Corrections, and a sample of the fields nobody corrected, are the learning set. They stay in the tenant.

Harmony's mistake, for our purposes, is putting the person in front of every stage including the ones that have already earned a pass. Neru's mistake is a demo that commits and a contract that says not to. The design that matches both the code we have and the better vendors: **code commits only a proven value, the tenant can require a person on a stage anyway, and a person can always reverse a commit from the evidence.**

## Conversation runtime

Neru is the full write-up of a patient conversation product (`../neru-health/how-nora-is-built.md`). The pieces that belong inside intake, shared with Niko's voice resupply, are these.

### A purpose is a script plus a tool list

A purpose is not "be helpful". It is a named job with a fixed script and a fixed set of tools. We already name three: `patient_schedule`, `payer_benefits`, `payer_auth_status`. Niko's resupply purpose confirms supplies, quantities, address, and that the patient wants the refill, then creates the order or transfers. Neru's setup purpose offers a time and confirms it. Adding a purpose means adding the script, the quotes it is allowed to keep, and the one write it is allowed to make.

The model may call a tool. It may not speak a new fact into the order. Code checks the tool's arguments against the transcript the same way the document pipeline checks a quote against the page. Our call domain already says this, and it already refuses to hand the model the patient's chart: the assistant asks, and code compares.

### Channel ladder, owned by the order

Chronos, in Neru's and Twilio's public descriptions, picks channel and hour from how the patient has answered before. Niko runs one resupply campaign across voice, SMS, and email, and uses the call when text got silence. The state on the order is small:

- Last channel that got an answer, and the hour.
- Consent to be called, consent to be texted, and a STOP flag.
- Tries so far, each with time, channel, and outcome.
- The quotes from the try that produced a value.

Text is the first try when it has worked. Voice is the next. A person is the third, and if the patient is still on the line the transfer is warm: the person receives who it is, what was asked, and what was already confirmed. Niko states the live transfer. Deepgram's public note on handoff says the model signals transfer by a tool call and the application performs the telephony. That split matters. The model does not own the phone switch.

### What a conversation is allowed to write

| Purpose | Tools it may call | Code keeps the result when |
|---|---|---|
| Book setup (`schedule`) | Read open slots. Hold a slot. Write the appointment | The patient stated a slot that was actually open. A hold that lost a race is said so on the same call, and another slot is offered |
| Refill yes (a later purpose, Neru and Niko) | Read what is due and whether the date is inside Medicare's window. Write the yes | Name, date, item, and an affirmative answer are in the transcript, and the contact is inside the 30 days before the supply ends |
| Payer benefits / auth status | Place the call or drive the portal. Write a note | The figure or the status is quoted from the payer side of the call or the portal page |
| Missing insurance card | Send the text that asks for a photo | The photo comes back as a document artefact and re-enters at step 2 |

Device-setting changes, "you are Medicare compliant", and a diagnosis are not tools. LCD L33718's day-31-to-91 visit stays a practitioner's act. The assistant can chase hours and missing paperwork. It cannot complete the visit.

### Telephony is a port

Twilio's 13 Jan 2026 write-up of Neru says Nora's hotline uses Programmable Voice and that messaging is SMS and WhatsApp. A senior engineer's public work history (see the Neru build note) also names Retell. Vapi and ElevenLabs are the same kind of component: speech in, speech out, a place to attach a model. They are not an intake product.

**Concept to port:** one voice port with place-call, play-script, stream-transcript, transfer, and hang-up. The purpose and the quote check live in the intake module. Swapping the speech vendor does not change the order.

## Orchestration

Tennr calls the thing around the models an enterprise orchestration engine. Harmony narrates durable execution with retries and versioned stages per tenant. Niko keeps fax AI and voice AI inside the system of record so there is no second place to re-key.

We already have a workflow host and a process definition (`domain/process.py`) whose blocks include a message, a browser agent, a voice call, and a wait. The voice block still opens a person task. The concept from this research is not a new engine. It is:

- Each stage is a step that can retry, park, and resume when the missing artefact arrives.
- A voice or message block runs the purpose, then the quote check, then either advances the stage or opens one "Needs you".
- A browser-agent block is the portal version of a payer call, versioned, and it does not store a one-time-password secret. Harmony does. We do not, unless a later security decision says otherwise.
- The tenant sees the step, the evidence, and a switch for "this step waits for a person even when the evidence is clean". That switch is Tennr's dial, expressed on our stages.

## What not to port

- A second workflow product (the résumé below names n8n at Neru). We already have the workflow host. Two engines mean two places an order can get stuck.
- An overlay that writes Brightree and keeps the evidence over there. We are the record. A write to Brightree, Niko, or Bonafide is a copy for a tenant who still has one.
- Training on pooled patient transcripts. Neru's privacy policy allows de-identified model improvement. Our corrections stay on the tenant's order.
- Any number from a homepage, a Twilio blurb, or a case study as a target we promise. They are claims. The measure we design is our own: share of stages that committed on a quote with no person, time from artefact to handover, and the exception rate per stage.

## Sources for this note

| Source | What it contributed | Read |
|---|---|---|
| NikoHealth AI article, updated 24 Nov 2026 | Fax steps and the "do not save when unsure" rule; voice resupply that creates the order | 14 Dec 2026 |
| Tennr press release, 18 Jun 2025 | Orchestration engine plus RaeLM, fax/email/e-portal, payer-criteria checks | 14 Dec 2026 |
| Healthcare AI Guy interview with Tennr's CEO, 21 Aug 2025 | Fine-tuned open-source models, hot-swap, the confidence dial in the CEO's words | 14 Dec 2026 |
| Tennr DME bulletin, Dec 2025 | Why the human reviewer is measured too | 14 Dec 2026 |
| Harmony notes in this repo | Approve-each-stage, citations, browser agents, the voice block that was not shown | 9–14 Dec 2026 |
| Neru build note | The conversation runtime in more detail | 14 Dec 2026 |
| `domain/workflow.py`, `domain/calls.py`, `domain/process.py` | The stages, purposes, and blocks this concept has to fit | 14 Dec 2026 |
