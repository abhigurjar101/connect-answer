# How Nora is built

What can be known from public sources about Neru's automation, and the concept to port into our intake. There is no Neru architecture paper and no demo recording. Two sources describe the machinery. They are not the same kind of source.

1. **Twilio's own write-up** of Neru as a Searchlight 2025 honoree, published 13 Jan 2026. Twilio is naming products Neru uses and the behaviour Neru claimed in that program.
2. **One engineer's public work history.** Maria Komarova's profile, seen in search on 14 Dec 2026, lists her as a senior Python developer at Neru from September 2024 to August 2026 and describes systems she says she built. That is one person's account of their work. It is not a Neru document. Libraries named there are leads, not a bill of materials we have confirmed in production.

Behaviour of the product (what Nora says and does) is in [patient-journey.md](patient-journey.md) and [voice-channels-and-chronos.md](voice-channels-and-chronos.md). This file is how that behaviour is assembled.

## The machine, as far as the public record goes

```text
device feed, order, coverage          Chronos
        |                               |
        |   who, which channel,         |   a reason: nights unused,
        |   which hour, which language  |   leak, no reply, refill due
        v                               v
   SMS / WhatsApp / email / voice  ---- Nora, one conversation
        |                               |
        |   tools: read the record,     |   tools: check coverage,
        |   book, create a supply order |   write the note, transfer
        v                               v
   Brightree / Niko / Bonafide     and a queue of patients a person still owns
```

Twilio's paragraph, shortened: Nora is the companion, Chronos is the phenotyping engine, outreach changes with patient behaviour, language, and payor cadence, and the layer sits on the HME system the supplier already runs (they name Brightree and Niko). The Twilio products they list for Neru are Messaging (SMS, WhatsApp) and Programmable Voice for a 24/7 hotline. The overview numbers on that page (10k+ patients, 10–20% higher adherence) are the same family of claims as the Harvard note, and smaller than the homepage counters. They stay claims.

The homepage shows Chronos doing four concrete things, which is a better specification than "phenotyping":

| Signal in | Action out |
|---|---|
| Nights of use | Start a conversation, or do not |
| Words the patient used ("leaks when I sleep on my side") | A next step that is a tool (mask-fit link), not a paragraph of advice |
| A scan result | A supply order for a specific mask |
| A coordinator's sentence ("call this one at 6") | An outbound call, then a note back on the record |

That is a decision service plus an assistant. The decision service does not talk. The assistant does not decide who is due.

## What the engineer's account adds

Taken only as that account, the stack she describes is an ordinary shape for this product, and the shape is the part worth porting:

| Layer she names | Role in the product | Concept for us |
|---|---|---|
| LangGraph, tool calling, WebSocket, server-sent events | The conversation is a graph. The model calls tools. The client hears tokens as they arrive | A purpose is a graph with a fixed tool list. Streaming is a property of the voice port, not of the order |
| OpenAI, Gemini, Retell, Leaping AI, Twilio | More than one model, and more than one speech vendor | Models and speech vendors sit behind ports. A purpose does not import them |
| FastAPI, Postgres, SQLAlchemy, Alembic, Cloud Run, Cloud Functions, Terraform, GitHub Actions | A multi-tenant API and a job layer on GCP | We already have an API, tenant databases, and a workflow host. Do not add a second one because Neru used Cloud Functions |
| Langfuse | Traces of model calls | Prompt traces with no PHI in the log. Our redaction processor already exists for this |
| Metabase, NocoDB | Staff analytics and a light internal table UI | Business numbers (touchless, time to setup, refill yes on file), not a second admin database |
| n8n | Glue between steps | Not ported. Our process definition is the glue |
| Brightree, NikoHealth, HubSpot | The record and the CRM she says were integrated | Adapters. The order lives here |
| Stedi, pVerify | Insurance checks | The eligibility stage calls a clearinghouse port. The model does not type a member id into a portal unless the browser-agent path is the one that ran |
| Paubox, Keap | Email that can carry health information, and a marketing-style contact tool | Transactional email is a port with a BAA. A marketing tool is a separate consent flag, not the same send |

She also says the GCP project was built for HIPAA and SOC 2. Neru's own privacy policy describes safeguards and a BAA, and does not name a SOC 2 report. Keep those as her claim about the environment she worked in.

## How a single patient move runs

Put the homepage demos on that stack and the automation is a short loop. This is the concept, using their demos as the script.

**Setup.** A stage finishes (the order is ready for a setup visit). Chronos sees no appointment and a patient who answers texts. Nora sends the fixed script with one or two real times. The patient's reply is a quote. Code checks the time against the calendar and writes the visit, or asks again if the words were not a real slot. A second channel is not tried if this one answered.

**Adherence.** A daily read of AirView or React Health (the feeds named on Neru's site) produces a fact: nights used, hours. Chronos compares it with the rule for "worth a conversation" (their demo uses 2 of the last 3 nights). Nora asks one question. If the answer is inside the CPAP-troubleshooting list, the next tool runs (the mask-fit link they show). If the answer is outside that list, or the patient asks for a person, the tool is "open a task" and Nora stops giving advice. Their podcast page says this is what they do. Their terms say a person reviews AI output before anyone relies on it, which would put a person even on the mask order. Design both gates: the scope list stops the advice, and the quote check stops the order. A tenant who wants a person on every supply order turns that stage's dial to wait. See [commercial-claims-and-terms.md](commercial-claims-and-terms.md).

**Resupply.** Chronos only starts the conversation inside Medicare's window (no earlier than 30 days before the supply ends). Nora asks for a yes on each item. She does not read the address out. The patient says it, code matches it to the record. The stored result is the CMS refill record: name, date, item, affirmative response. Then the order is created. A question she cannot answer transfers, with the yeses already captured so the person does not start over. Niko publishes this commit rule more clearly than Neru does; it is the right rule for both.

**Inbound hotline.** The same graph, entered from Programmable Voice instead of from Chronos. Intent is one of the purposes (shipment, reorder, broken sensor, something clinical). Lara's post describes the diabetes version: answer after hours, take the refill if it is due, then connect the caller to the manufacturer for a failed sensor. The transfer is a tool. The refill write is a different tool, and it still needs the quote.

**The morning list.** Chronos ranks the patients it will not finish. The message to the coordinator is three rows with reasons, and a queue for the rest. That queue is "Needs you". The reason is the signal (nights, the patient's words, the unanswered tries), not a score by itself.

## What code owns, in this design

Copied into our intake, Nora is not a prompt. The prompt is the smallest part.

| Owned by code | Owned by the model |
|---|---|
| Whether this patient is due, from the order, the coverage, the device fact, and the Medicare window | The wording of the next question, inside the fixed script |
| Which channel and hour are allowed, from consent, STOP, quiet hours, and what worked last time | Choosing among the channels code has allowed |
| Whether a reply contains the quote for a tool argument | Proposing the argument |
| Writing the visit, the refill yes, or the note | Nothing. The model does not hold a database credential |
| Opening "Needs you" when the quote is missing, the scope list is left, or the patient asks for a person | Saying that a person will take it, in the script's sentence |
| The disclosure sentence at the start and, for a clinical purpose, at the end | Not the decision to skip it |

Identity stays as `domain/calls.py` already has it. The assistant is not given the date of birth or the address. It asks. Code compares. Neru's resupply demo does the opposite with the address. That demo is the behaviour not to port.

## Where this sits on our stages

Neru's work is not a new pipeline beside intake. It is the tail of the one we have, plus a duty after `done`.

| Their loop | Our stage or the duty after it |
|---|---|
| AOB, method of payment, book the setup | `registration` and `schedule`. The scheduling assistant's job. Purpose `patient_schedule` already exists and does not run from the process builder yet |
| Chase a missing card or a signature while scheduling | `documents`, but the ask can go to the patient by text, not only to the doctor by fax |
| First 90 days, usage, mask, "ask for a therapist" | After handover. A watch on the same patient, triggered by device facts, writing tasks back to the order. Not a second chart |
| Resupply yes and the new supply order | A later order on the same patient, type resupply. The order processor already distinguishes a new setup from a resupply and says why |
| Hotline | Inbound on the same purposes. Not built. The purposes today are outbound only |

## What we still do not know

- The real prompt, the tool schemas, and whether production waits for a person before creating an order.
- Which of the résumé's vendors are in the current production path. Twilio is the one Twilio themselves confirm.
- How Chronos scores "at risk", and what happens when AirView is late.
- A rate card.

Those gaps do not block the design. The loop above is enough to specify a purpose: its trigger, its script, its tools, its quotes, and the stage it advances.
