"""Business capabilities.

Each module is split into `domain`, `application`, `infrastructure`, `api`, and `tests`.
Domain code does not import frameworks. Application code does not import FastAPI or SQLAlchemy.
Modules depend on `connect.integrations.ports`, not on vendor packages.

`tenants` is the tenant registry, organization setup, and invitations. `concierge` is the public website chat. `identity` is client accounts,
sign-in, and sessions. `plans` is subscriptions, the card on file, and the monthly FluidPay
charge. `outreach` is Sam, the Sales employee: hiring it, its settings, leads, and the email.
It does not send yet. `intake` is the AI Intake employee; so far it reads an incoming
order two ways and keeps only the values the pages prove. `scribe` is the Scribe employee for clinical dictation: it records a session after the patient agrees, turns it into a transcript, drafts the note into a template's sections from cited lines only, and deletes the audio when the note is signed. `portal` holds the shared secure-link service (a signed, expiring, single-purpose link to one contact's task) and the patient portal, where patients and caregivers sign in with a date of birth and a code and are never staff. `chat` is team chat: channels and direct conversations between the organization's people, outside members invited into one channel by a link, one email notice for a message left unread, and the notifications behind the bell; it imports no other module. `reference` keeps the lists of
values a client's screens offer; each list belongs to one module, which adds it through the
host at start-up, and `reference` imports no other module. `directory` keeps the outside
people (doctors and other referring professionals) and places (facilities, practices) a
client works with; other modules reach it through a port the host wires, and it imports
only `reference`'s types. `coverage` keeps the client's payers and a person's policies,
eligibility results and authorizations; it is reached the same way and is never tied to
an organization type. `contacts` keeps the people a client serves, patients included,
with their links and merges; a patient's medical part is a sealed profile behind its own
service, and other modules reach both through ports the host wires. `documents` keeps a
record for any file: its kind, the record it belongs to, its page versions and links; the
bytes stay in the object store, a document is never deleted and every download names the
organization. `orders` keeps a contact's orders and their items, the order types, the status
moves (one service owns them, from a table, with history) and the order checks; an order's
diagnoses and medical necessity are a sealed medical part behind their own permission; it
also keeps the paperwork an order needs (a paper per order or item, asked for, received,
signed and valid, expiring, recertified), decided by its settings and a payer's own rules.
`workqueue` keeps notes, tasks and "Needs you" items on any record, named by a type and
an id; the module that raises an item settles it. `messaging` keeps the wording each module
registers, the record of every message and its attempts, and the one way a text or email
leaves: `MessagingService.send` asks the contact's consent first (a refusal is kept as
`blocked`), holds care and marketing texts during the quiet hours, and a STOP reply turns the
text consent off; it imports no other module. `rules` keeps versioned rule sets of the
kinds each module registers (a scope of generic keys and values, a body the owner's code
checks): a person approves a draft from a day, only one approved version of a scope is
current on any day, every change is history, and a lookup picks the most specific scope; an
AI employee only proposes, and it imports no other module. `workflows` keeps the stages and
allowed moves of the record kinds each module registers (who may make a move, a reason,
named checks, a timer), versioned and approved by a person, and one instance per record
with a freeze and the history of every move: `WorkflowService.apply` is the one place a
stage changes, the owner's checks run in its own code through a port, order status moves
run through it and Intake's case stages are mirrored into it; it imports no other module. `scheduling` keeps resources
(a person, vehicle, room or team of a branch, with how many appointments it takes at once),
their working hours, holidays and time off, appointment types, the free slots, and
appointments on any record: `SchedulingService.book` is the one booking path for people,
AI employees and public links, status moves follow a table with history, the database
refuses a seat held twice, reminders leave through messaging by a port, and Intake's setup
times are kept here; it imports no other module. `inventory` keeps items, locations,
stock per item, location and lot, serial units, lots and every change of stock as a
movement written with the quantities in one transaction; the database refuses stock
below zero, a serial unit in two places and any change to a movement; orders hold,
give back and consume stock through a port of their own, and inventory imports no
other module. An order's shipments (a carrier's label or a fulfilment partner, through
the `Shipper` and `Fulfilment` integration ports, a local fake only) and its delivery are
kept by `orders`. `billing` is what a client charges and collects, and is never gated by
organization type: fee schedules per payer or the client's default (self pay), versioned
and never changed, the price of an order item with the schedule, version and reason that
gave it, and the patient share estimate kept with its inputs; Intake's fee schedule is kept
here, reached through Intake's own port; charges from a delivered order (a rental month by
month), the one claim path, the claim scrub, claim statuses by a table with history, and
a ledger of every movement of money that is never changed; claims go out and remittances
come back through the `Clearinghouse` integration port (a local fake only); a patient's
account, invoices, payments (recorded only from the `PaymentPort`'s verified answer),
refunds and payment plans, with Intake's payment links kept here; billing imports no
other module, and no module imports billing. `resupply` is recurring reorder, never gated by
organization type: programs, a contact's enrolment with the order the equipment came on,
each item's date worked out by code from the last delivery and the program's or a payer's
schedule (a rule set a person approves; the later date wins), cycles that ask through
messaging and raise a "Needs you" item after the last ask, and the recorded confirmation
that makes one open order through orders' own service, once; it imports no other module,
and no module imports it. `compliance` is usage of a delivered device against a required
pattern, never gated by organization type: monitored devices, daily usage from the
`UsageData` port (a local fake only) or typed from a report, the pattern a person approves
as a rule set, worked out by pure code with each evaluation kept with its rule version and
inputs, status moves with history, "Needs you" items and coaching through messaging; it
imports no other module, and no module imports it. `crm` is the relationship with the
businesses and people that send a client work, never gated by organization type: an
account names a directory person or place by id (owner, territory, tier, status with
history), the contacts at it, activities, visit plans with a stop's appointment through
scheduling, goals, tasks through the work queue, referral counts read from orders by a
port and never copied, and a job that raises a "Needs you" item when an account goes
quiet; it imports no other module, and no module imports it. `payables` is what a client
owes its suppliers, never gated by organization type: vendors with no bank details,
purchase orders, receiving through inventory's own service once per key, bills and the
three-way match, approval within role limits and by two people, payments recorded (no
money moves), credits and an append-only ledger with balance and aging; it imports no
other module, and no module imports it. `reporting` is read only: the registry of reports
each module defines in code with its own read-only query (gathered in the host), running,
paging and a streamed CSV export behind the owner's permission and a medical column's,
saved views and dashboards of counters; it never reads another module's tables or takes
SQL from the browser, imports no other module, and no module imports it. `integrations` is
records exchanged with an outside system, never gated by organization type: connections
(settings never a secret, a secret only named), versioned field maps, messages in kept once
per external id and applied only through contacts', orders', documents' and coverage's own
services (a person matched only by exact, agreed identifiers; anything unclear a "Needs
you" item), messages out queued when an order's status changes and sent with tries, through
the `PartnerFeed` port; and HL7 version 2 feeds (ADT, SIU, ORU in; ADT, SIU, ORU, DFT out)
read and written by its own pure-Python encoding, acknowledged, carried by the `Hl7Transport`
port (MLLP or HTTPS) and results kept per patient; it imports no
other module, and no module imports it. `loader` is the staff tool that loads a client's
records from a load folder (a manifest and one CSV file per kind, documented in
`AIDocs/04-Modules/loader/README.md`): validate (nothing written), load and reconcile runs
with counts per kind and a problem list without values, each record through its owner's
own service (wired in `composition/loader/wiring.py`), marked `legacy` with its `legacy_id`, loaded
again only when unchanged since, social security numbers refused; run by `connect-load`,
never on a host's start; it imports no other module, and no module imports it.
Create the others when their first use case is ready:

- `brain` — company profile, knowledge, and facts for one tenant
- `employees` — hired AI employees, the duty catalog, and duty state
- `calls` — Service employee calls, transcripts, and outcomes
"""
