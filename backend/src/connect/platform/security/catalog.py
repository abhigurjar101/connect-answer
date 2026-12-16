"""What an organization's own people may do: the tenant permission catalog (blueprint 09 Â§1).

Features group functionalities; a route asks for one functionality at a level. Grants come
from the person's role (`role_permission`) and from the person (`user_permission`), at
level 0 deny, 1 read or 2 write. A deny anywhere wins; otherwise the highest grant counts;
no grant at all is a deny.

The catalog is defined here, in code, and the fleet runner copies it into every tenant
database (`auth_feature`, `auth_functionality`). Each system role's defaults are written
once; an organization's later changes to them are kept. The defaults match what each role
could do before the catalog existed, so turning the checks on changes nobody's access.

Staff are not in this catalog. Their permissions are Entra app roles (`permissions.py`).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import IntEnum


class Level(IntEnum):
    DENY = 0
    READ = 1
    WRITE = 2


class Kind(IntEnum):
    """How the role editor and the screens show a functionality (blueprint 09 §2). Display
    only: never used to decide access."""

    SCREEN = 1
    TAB = 2
    ACTION = 3
    FORM = 4
    API = 5


@dataclass(frozen=True, slots=True)
class Functionality:
    code: str
    name: str
    kind: Kind = Kind.SCREEN
    description: str = ""


@dataclass(frozen=True, slots=True)
class Feature:
    code: str
    module: str
    name: str
    functionalities: tuple[Functionality, ...]
    description: str = ""


ORGANIZATION_SETUP = "organization.setup"
ORGANIZATION_PEOPLE = "organization.people"
ORGANIZATION_API_ACCOUNTS = "organization.api_accounts"
ORGANIZATION_SIGN_IN = "organization.sign_in"
ORGANIZATION_AUDIT = "organization.audit"

SALES_AGENT_SETTINGS = "sales_agent.settings"
SALES_AGENT_LEADS = "sales_agent.leads"
SALES_AGENT_EMAILS = "sales_agent.emails"
SALES_AGENT_BRAIN = "sales_agent.brain"
SALES_AGENT_MAILBOX = "sales_agent.mailbox"
SALES_AGENT_SENDING = "sales_agent.sending"
SALES_AGENT_REPLIES = "sales_agent.replies"
SALES_AGENT_REPORTS = "sales_agent.reports"
# Campaigns (1 December 2026): making and changing campaigns and the intake desk; and
# approving a campaign's checkpoints. Launching also needs an owner or administrator.
SALES_AGENT_CAMPAIGNS = "sales_agent.campaigns"
SALES_AGENT_CAMPAIGNS_APPROVE = "sales_agent.campaigns.approve"

INTAKE_SETTINGS = "intake.settings"
INTAKE_ORDERS = "intake.orders"
INTAKE_REVIEW = "intake.review"
INTAKE_REPORTS = "intake.reports"
INTAKE_PATIENT_IDENTITY = "intake.patient_identity"
# The referral portal (final parity round): looking at the referral sources (people at
# hospitals and facilities who send referrals online) and what they sent; inviting, switching
# off and back on a referral source, and declining a registration not yet in Intake. The
# portal's settings and listed locations are Intake's settings.
INTAKE_REFERRAL_SOURCES = "intake.referral_sources"
BILLING_ACCOUNT = "billing.account"
BILLING_EMPLOYEES = "billing.employees"
# AI usage (2 December 2026): what the AI employees cost the organization each month, and
# its optional monthly limit with what happens when it is reached.
AI_USAGE_SEE = "ai_usage.see"
AI_USAGE_LIMIT_CHANGE = "ai_usage.limit.change"
# The in-app copilot (final parity, 3 December 2026): asking questions about the
# organization's own records. Each record kind it reads needs its own permission too.
COPILOT_USE = "copilot.use"

# Changing the lists of values a client's screens offer. Looking at them needs no grant:
# every member of the organization sees the lists its screens use.
REFERENCE_LISTS_CHANGE = "reference.lists.change"

# The outside people and places a client works with: doctors and facilities.
DIRECTORY_SEE = "directory.see"
DIRECTORY_CHANGE = "directory.change"

# The client's payers, and a person's policies, eligibility results and authorizations.
# Looking at any of them needs coverage.see; the payer list is changed with
# coverage.change, a person's records with coverage.records.change, and a payer's
# decision on an authorization is recorded with coverage.authorizations.decide.
COVERAGE_SEE = "coverage.see"
COVERAGE_CHANGE = "coverage.change"
COVERAGE_RECORDS_CHANGE = "coverage.records.change"
COVERAGE_AUTHORIZATIONS_DECIDE = "coverage.authorizations.decide"
# Eligibility checks: looking at checks, answers, the payer catalogue and usage; running a
# check (one, a batch, again, or cancelling it); deciding one that needs a person (a result
# recorded by hand, using an unclear answer, the order plans pay in); and the settings.
COVERAGE_ELIGIBILITY_SEE = "coverage.eligibility.see"
COVERAGE_ELIGIBILITY_RUN = "coverage.eligibility.run"
COVERAGE_ELIGIBILITY_DECIDE = "coverage.eligibility.decide"
COVERAGE_ELIGIBILITY_SETTINGS_CHANGE = "coverage.eligibility.settings.change"

# A document record for any file, its versions and links.
DOCUMENTS_SEE = "documents.see"
DOCUMENTS_CHANGE = "documents.change"
# A version from before a redaction still shows what the redaction painted over.
DOCUMENTS_ORIGINALS_SEE = "documents.originals.see"
# Emailing a document, with its file attached, to an address outside (3 December 2026).
DOCUMENTS_SEND = "documents.send"
# The organization's upload limits, the notice on an order's new document and how long a
# zip of many documents lasts (3 December 2026).
DOCUMENTS_SETTINGS_CHANGE = "documents.settings.change"

# The people a client serves, their links and merges, and a patient's medical part.
CONTACTS_SEE = "contacts.see"
CONTACTS_CHANGE = "contacts.change"
CONTACTS_MERGE = "contacts.merge"
CONTACTS_PATIENT_PROFILE_SEE = "contacts.patient_profile.see"
CONTACTS_PATIENT_PROFILE_CHANGE = "contacts.patient_profile.change"
# The contact settings (birthday greetings, the identity lock) and which branches each
# person sees in contact searches (3 December 2026).
CONTACTS_SETTINGS_CHANGE = "contacts.settings.change"
# Changing a person's names or birth date after a device is registered to them.
CONTACTS_IDENTITY_UNLOCK = "contacts.identity.unlock"
# Switching on outbound contact to people who did not ask, after confirming the
# organization's own legal review (master prompt v4, workstream 4).
CONTACTS_OUTBOUND_CHANGE = "contacts.outbound.change"

# A contact's orders and their items, status moves and checks, and an order's sealed medical
# part (diagnoses, item notes, medical necessity), which needs its own grant.
ORDERS_SEE = "orders.see"
ORDERS_CHANGE = "orders.change"
ORDERS_MEDICAL_SEE = "orders.medical.see"
ORDERS_MEDICAL_CHANGE = "orders.medical.change"
# Buying a shipping label, sending an order to a fulfilment partner, voiding a label
# and asking a carrier where a parcel is (wave 3, step 3).
ORDERS_SHIPMENTS_CHANGE = "orders.shipments.change"
# Approving or rejecting an order whose type needs an approval (2 December 2026).
ORDERS_APPROVE = "orders.approve"
# Setting up order types: their record, default lines, allowed diagnoses, templates,
# messages, outside codes, device settings, CMN question sets and automatic status moves
# (3 December 2026).
ORDERS_TYPES_CHANGE = "orders.types.change"
# Deleting a draft order (no items, documents, paperwork, forms, stock or claims): it is
# cancelled and left out of the lists, never removed (3 December 2026).
ORDERS_DELETE = "orders.delete"
# Taking over an order or a contact someone else is editing now (3 December 2026).
RECORDS_TAKE_OVER = "records.take_over"

# Notes, tasks and "Needs you" items on any record.
WORKQUEUE_SEE = "workqueue.see"
WORKQUEUE_CHANGE = "workqueue.change"
# Shifts of the people who take a queue's work, and starting and stopping the rotation that
# gives new work to whoever is on shift (3 December 2026).
WORKQUEUE_ROTATION_CHANGE = "workqueue.rotation.change"

# The wording of what a client sends, the record of every message, and the quiet hours.
MESSAGING_SEE = "messaging.see"
MESSAGING_SEND = "messaging.send"
MESSAGING_TEMPLATES_CHANGE = "messaging.templates.change"
MESSAGING_SETTINGS_CHANGE = "messaging.settings.change"
MESSAGING_BROADCASTS_APPROVE = "messaging.broadcasts.approve"
# Approving a saved version of a template's wording, and the switch "new wording is used
# only once approved" (t_0107).
MESSAGING_TEMPLATES_APPROVE = "messaging.templates.approve"
# The organization's Microsoft 365 mailboxes in the app: using the ones a person is a
# member of, and choosing which mailboxes there are and who may use each.
MESSAGING_MAILBOX_USE = "messaging.mailbox.use"
MESSAGING_MAILBOX_SETTINGS = "messaging.mailbox.settings"

# Versioned rule sets each module registers kinds of: looking, drafting, and approving or
# retiring (what makes rules apply or stop applying).
RULES_SEE = "rules.see"
RULES_CHANGE = "rules.change"
RULES_APPROVE = "rules.approve"

# Workflows: the stages and allowed moves of a record type, and each record's place in them.
# Looking, drafting a version, approving or retiring one, and moving, freezing or
# unfreezing a record.
WORKFLOWS_SEE = "workflows.see"
WORKFLOWS_CHANGE = "workflows.change"
WORKFLOWS_APPROVE = "workflows.approve"
WORKFLOWS_MOVE = "workflows.move"
# Stage messages (final parity, 3 December 2026): sending or turning down the message a
# stage change prepared. Writing the rules is `workflows.change`; making a rule send
# automatically is `workflows.approve`.
WORKFLOWS_MESSAGES = "workflows.messages"
# The AI agents (final parity, 3 December 2026): each only drafts; read is seeing its
# proposals, write is asking it and deciding them. Carrying out a proposal also needs the
# owner's own permission (running an eligibility check, booking, sending, writing a note).
AI_AGENTS_USE = "ai_agents.use"
AI_AGENTS_INSURANCE = "ai_agents.insurance"
AI_AGENTS_APPOINTMENT = "ai_agents.appointment"
AI_AGENTS_COMMUNICATION = "ai_agents.communication"
AI_AGENTS_SUMMARY = "ai_agents.summary"
# Connect Intelligence (master prompt v4 §16): seeing suggestions, the detectors' answers,
# the event history and the capability registry; deciding a suggestion, preparing a draft
# from it and simulating it (a draft also needs `rules.change` or `workflows.change`); and
# the organization's own switch that stops it. Not tied to hiring an AI employee.
INTELLIGENCE_SEE = "intelligence.see"
INTELLIGENCE_DECIDE = "intelligence.decide"
INTELLIGENCE_SETTINGS = "intelligence.settings"

# Scheduling: resources, hours, holidays, appointment types and appointments on any record.
# Looking; booking, moving and cancelling an appointment; and the settings (resources,
# hours, holidays and time off, types, reminders). Routes: planning a technician's day
# and its stop order; and a technician's own field work on their route (arrived,
# delivered, not delivered, photo, position).
SCHEDULING_SEE = "scheduling.see"
SCHEDULING_CHANGE = "scheduling.change"
SCHEDULING_SETTINGS_CHANGE = "scheduling.settings.change"
SCHEDULING_ROUTES_CHANGE = "scheduling.routes.change"
SCHEDULING_FIELD_WORK = "scheduling.field.work"

# Inventory: items, locations, stock, serial units and lots. Looking; receiving, moving
# and returning stock; adjusting, writing off and counting it; and the catalog,
# locations and settings.
INVENTORY_SEE = "inventory.see"
INVENTORY_CHANGE = "inventory.change"
INVENTORY_ADJUST = "inventory.adjust"
INVENTORY_SETTINGS_CHANGE = "inventory.settings.change"

# Billing (wave 4): fee schedules and prices, charges and claims, payer and patient
# payments. Not the `billing.account` page of `plans`, which is Connect Answer's own bill.
# Looking at any of it; changing the fee schedules and making share estimates.
BILLING_SEE = "billing.see"
BILLING_PRICING_CHANGE = "billing.pricing.change"
# Making charges and claims, working them (the scrub, status moves, void, correct,
# secondary), sending them to a payer, and the billing settings (rental cap, scrub).
BILLING_CLAIMS_CHANGE = "billing.claims.change"
BILLING_CLAIMS_SUBMIT = "billing.claims.submit"
BILLING_SETTINGS_CHANGE = "billing.settings.change"
# Posting what payers and patients pay: remittances, payments typed from paper, matching
# by hand, write-offs, deposits and (step 4) the patient account.
BILLING_PAYMENTS_POST = "billing.payments.post"
# Giving a patient's money back: never more than was paid, always with a reason.
BILLING_PAYMENTS_REFUND = "billing.payments.refund"
# Approving or refusing a batch of write-offs another person proposed: the second person.
BILLING_WRITEOFFS_APPROVE = "billing.writeoffs.approve"
# Seeing a restricted payer contract's terms and document (t_0095). Everyone who sees
# billing sees that the contract exists and its dates.
BILLING_CONTRACT_RATES_SEE = "billing.contracts.rates"

# Resupply (wave 5): programs, enrolments and cycles of recurring reorder. Looking;
# enrolling, pausing and stopping, and recording what a contact needs (which makes the
# draft order); and the programs themselves.
RESUPPLY_SEE = "resupply.see"
RESUPPLY_CHANGE = "resupply.change"
RESUPPLY_SETTINGS_CHANGE = "resupply.settings.change"

# Compliance (wave 5): usage of a delivered device against a required pattern. Usage is
# medical: looking at any of it; starting and ending monitoring, typing usage from a report
# and evaluating again; and the settings (coaching messages and Needs you items).
COMPLIANCE_SEE = "compliance.see"
COMPLIANCE_CHANGE = "compliance.change"
COMPLIANCE_SETTINGS_CHANGE = "compliance.settings.change"

# CRM (wave 6): the relationship with the businesses and people that send a client work.
# Looking at accounts, activities, visit plans, goals and referral counts; working them
# (accounts, contacts, activities, visit plans, tasks); and the goals and settings.
CRM_SEE = "crm.see"
CRM_CHANGE = "crm.change"
CRM_SETTINGS_CHANGE = "crm.settings.change"
# Team scope (C9, 2 December 2026): seeing every account, activity and visit plan, not only
# those of the person's teams (themselves, their teammates and the people in the teams they
# manage). Every system role keeps it, so nothing changes until an organization takes it
# from a role, typically a copied "Sales rep" role.
CRM_ALL_ACCOUNTS = "crm.accounts.all"
# Final parity (3 December 2026): approving or rejecting an opportunity someone else
# submitted. Administrators only until an organization gives it to a role.
CRM_OPPORTUNITIES_APPROVE = "crm.opportunities.approve"

# Payables (wave 6): what a client owes its suppliers. Looking; vendors, purchase orders,
# receiving, entering and matching bills and credits; approving orders and bills;
# scheduling and recording payments and applying credits (no money is moved); settings.
PAYABLES_SEE = "payables.see"
PAYABLES_CHANGE = "payables.change"
PAYABLES_APPROVE = "payables.approve"
PAYABLES_PAY = "payables.pay"
PAYABLES_SETTINGS_CHANGE = "payables.settings.change"

# Reporting (wave 6): the reports each module defines. Looking and running (each report
# also needs its owner module's permission), exporting, and making dashboards.
REPORTING_SEE = "reporting.see"
REPORTING_EXPORT = "reporting.export"
REPORTING_DASHBOARDS_CHANGE = "reporting.dashboards.change"

# Integrations (wave 7): records exchanged with an outside system. Looking at connections
# and messages; working messages (retry, reject, resolve one that needs a person); and the
# connections and their field maps.
INTEGRATIONS_SEE = "integrations.see"
INTEGRATIONS_CHANGE = "integrations.change"
INTEGRATIONS_SETTINGS_CHANGE = "integrations.settings.change"
INTEGRATIONS_LOG_SEE = "integrations.log.see"
# HL7 feeds (final parity round): a message's raw text (it holds a patient's details), and
# a patient's results from a lab or health system (seeing them; typing one by hand).
INTEGRATIONS_RAW_SEE = "integrations.raw.see"
INTEGRATIONS_RESULTS_SEE = "integrations.results.see"
INTEGRATIONS_RESULTS_CHANGE = "integrations.results.change"

# Patient portal (parity batch 2): patients and caregivers signing in with a one-time code.
# Looking at a patient's portal access, the links sent and the patient's requests; switching
# access on or off, sending an invitation, withdrawing a link and deciding a request (an
# approved change of details is saved to the contact); and the portal settings.
PORTAL_SEE = "portal.see"
PORTAL_CHANGE = "portal.change"
PORTAL_SETTINGS_CHANGE = "portal.settings.change"
# Starting and ending a video visit with a patient, who joins from the portal.
PORTAL_VIDEO = "portal.video"

# Scribe, the clinical dictation employee: recording sessions and writing, signing and
# adding to one's own notes; seeing every clinician's patients and notes (a note belongs
# to the clinician who recorded it); changing the practice's note templates; and entering
# the practice's e-prescribing (DrFirst) details, which go to the secret store.
SCRIBE_NOTES = "scribe.notes"
SCRIBE_ALL_NOTES = "scribe.notes.all"
SCRIBE_TEMPLATES = "scribe.templates"
SCRIBE_SETTINGS = "scribe.settings"

# Alex, the patient acquisition and onboarding employee: seeing leads, the funnel and the
# questionnaires; working leads (contacting, screening, callbacks, onboarding, hand-over);
# and Alex's settings, lead sources, campaigns and the outbound-contact legal confirmation.
# Approving a screening questionnaire is `rules.approve`, like any other rule.
ACQUISITION_SEE = "acquisition.see"
ACQUISITION_WORK = "acquisition.work"
ACQUISITION_SETTINGS = "acquisition.settings"

# Team chat (parity batch 3): channels and direct conversations between the organization's
# people; inviting someone from outside the organization into a channel by a link; and the
# chat settings (the wait before an unread message's email notice).
CHAT_USE = "chat.use"
CHAT_OUTSIDE = "chat.outside"
CHAT_SETTINGS_CHANGE = "chat.settings.change"
# The website chat widget: switching it on, the sites it may be shown on, who answers.
CHAT_WEBSITE_CHANGE = "chat.website.change"

# The knowledge library (6 December 2026): searching policies and the library, registering
# the organization's own sources, approving them (its billing or compliance lead), and the
# policy-to-rule assistant. Rule sets it proposes are approved in rules (`rules.approve`).
KNOWLEDGE_SEE = "knowledge.see"
KNOWLEDGE_SOURCES_CHANGE = "knowledge.sources.change"
KNOWLEDGE_SOURCES_REVIEW = "knowledge.sources.review"
KNOWLEDGE_RULES_PROPOSE = "knowledge.rules.propose"

# The shared AI employee runtime (6 December 2026, wave 2): the command center and each
# employee's record, the knowledge an employee may use, working with a Studio employee, and
# managing them (publish, level, the switch). A Studio employee's questions and rules are a
# rule set, approved in rules (`rules.approve`). Support access: an organization's
# administrator approves, ahead of time or when asked, Connect Answer staff's time-limited
# access, and sees its history.
EMPLOYEES_SEE = "employees.see"
EMPLOYEES_CHANGE = "employees.change"
EMPLOYEES_WORK = "employees.work"
EMPLOYEES_MANAGE = "employees.manage"
ORGANIZATION_SUPPORT_ACCESS = "organization.support_access"

# Universal Intelligent File Import Engine (Task 16981): viewing import jobs/history,
# uploading/mapping/confirming imports, creating tenant custom fields, and rolling back
# applied import batches safely.
IMPORTING_SEE = "importing.see"
IMPORTING_CHANGE = "importing.change"
IMPORTING_CUSTOM_FIELDS = "importing.custom_fields"
IMPORTING_ROLLBACK = "importing.rollback"

FEATURES: tuple[Feature, ...] = (
    Feature(
        code="organization",
        module="tenants",
        name="Organization",
        functionalities=(
            Functionality(
                ORGANIZATION_SETUP, "Setup checklist, business profile, branches and go-live"
            ),
            Functionality(ORGANIZATION_PEOPLE, "People, their roles and invitations"),
            Functionality(
                ORGANIZATION_API_ACCOUNTS, "Integration accounts other systems sign in with"
            ),
            Functionality(
                ORGANIZATION_SIGN_IN, "Single sign-on, sign-in codes and the digital PIN"
            ),
            Functionality(ORGANIZATION_AUDIT, "The audit trail: who changed what, and when"),
            Functionality(
                ORGANIZATION_SUPPORT_ACCESS,
                "Approving Connect Answer staff's time-limited support access, and its history",
            ),
        ),
    ),
    Feature(
        code="sales_agent",
        module="outreach",
        name="Sam, the sales agent",
        functionalities=(
            Functionality(SALES_AGENT_SETTINGS, "Sam's status, hiring Sam and Sam's settings"),
            Functionality(SALES_AGENT_LEADS, "Leads, lead files and lead groups"),
            Functionality(
                SALES_AGENT_EMAILS, "Emails, follow-ups, writing style, drafts and test emails"
            ),
            Functionality(SALES_AGENT_BRAIN, "What Sam knows: facts, websites and questions"),
            Functionality(SALES_AGENT_MAILBOX, "The mailbox Sam sends from"),
            Functionality(SALES_AGENT_SENDING, "Sending to leads, and starting and pausing Sam"),
            Functionality(SALES_AGENT_REPLIES, "Replies and hand-offs"),
            Functionality(SALES_AGENT_REPORTS, "Reports and summaries"),
            Functionality(
                SALES_AGENT_CAMPAIGNS, "Campaigns: making, changing, simulating and pausing them"
            ),
            Functionality(SALES_AGENT_CAMPAIGNS_APPROVE, "Approving a campaign's checkpoints"),
        ),
    ),
    Feature(
        code="intake",
        module="intake",
        name="The Intake employee",
        functionalities=(
            Functionality(
                INTAKE_SETTINGS,
                "Hiring the Intake employee, its workflow, rules, fee schedule and payers",
            ),
            Functionality(INTAKE_ORDERS, "Faxes, orders, the board and the live view"),
            Functionality(INTAKE_REVIEW, "Settling what the Intake employee asks a person"),
            Functionality(INTAKE_REPORTS, "Intake numbers and sales opportunities"),
            Functionality(
                INTAKE_PATIENT_IDENTITY,
                "Patients' full names and dates of birth on the work list and the board."
                " Without it, initials, even for people who work orders",
            ),
            Functionality(
                INTAKE_REFERRAL_SOURCES,
                "The referral portal: inviting and switching off referral sources, and"
                " their referrals",
            ),
        ),
    ),
    Feature(
        code="billing",
        module="plans",
        name="Billing",
        functionalities=(
            Functionality(BILLING_ACCOUNT, "The billing page and the card on file"),
            Functionality(BILLING_EMPLOYEES, "Hiring and cancelling AI employees"),
        ),
    ),
    Feature(
        code="ai_usage",
        module="plans",
        name="AI usage",
        functionalities=(
            Functionality(AI_USAGE_SEE, "Seeing what the AI employees used and cost each month"),
            Functionality(
                AI_USAGE_LIMIT_CHANGE,
                "Setting the monthly AI limit and what happens when it is reached",
            ),
        ),
    ),
    Feature(
        code="copilot",
        module="plans",
        name="Copilot",
        functionalities=(
            Functionality(
                COPILOT_USE,
                "Asking the copilot about the records the person may already see",
            ),
        ),
    ),
    Feature(
        code="reference",
        module="reference",
        name="Lists of values",
        functionalities=(
            Functionality(REFERENCE_LISTS_CHANGE, "Changing the values in the screens' lists"),
        ),
    ),
    Feature(
        code="directory",
        module="directory",
        name="Directory of doctors and facilities",
        functionalities=(
            Functionality(DIRECTORY_SEE, "Looking up doctors and facilities"),
            Functionality(DIRECTORY_CHANGE, "Adding, changing and deactivating them"),
        ),
    ),
    Feature(
        code="coverage",
        module="coverage",
        name="Coverage: payers, policies, eligibility and authorizations",
        functionalities=(
            Functionality(
                COVERAGE_SEE, "Looking up payers, policies, eligibility results and authorizations"
            ),
            Functionality(COVERAGE_CHANGE, "Adding, changing and deactivating payers"),
            Functionality(
                COVERAGE_RECORDS_CHANGE,
                "Adding and changing a person's policies, eligibility results and authorizations",
            ),
            Functionality(
                COVERAGE_AUTHORIZATIONS_DECIDE, "Recording a payer's decision on an authorization"
            ),
            Functionality(
                COVERAGE_ELIGIBILITY_SEE,
                "Looking at eligibility checks, their answers, the payer catalogue and usage",
            ),
            Functionality(
                COVERAGE_ELIGIBILITY_RUN,
                "Running eligibility checks, one or many, again, or cancelling one",
            ),
            Functionality(
                COVERAGE_ELIGIBILITY_DECIDE,
                "Recording a result checked by hand and deciding a check that needs a person",
            ),
            Functionality(
                COVERAGE_ELIGIBILITY_SETTINGS_CHANGE,
                "Changing the eligibility settings and a payer's eligibility id",
            ),
        ),
    ),
    Feature(
        code="contacts",
        module="contacts",
        name="Contacts and patients",
        functionalities=(
            Functionality(CONTACTS_SEE, "Looking up contacts, their links and merges"),
            Functionality(
                CONTACTS_CHANGE, "Adding, changing and linking contacts", kind=Kind.ACTION
            ),
            Functionality(CONTACTS_MERGE, "Merging two records of one person", kind=Kind.ACTION),
            Functionality(
                CONTACTS_PATIENT_PROFILE_SEE, "Looking at a patient's medical part", kind=Kind.TAB
            ),
            Functionality(
                CONTACTS_PATIENT_PROFILE_CHANGE,
                "Changing a patient's medical part",
                kind=Kind.ACTION,
            ),
            Functionality(
                CONTACTS_SETTINGS_CHANGE,
                "Changing the contact settings and which branches each person sees",
                kind=Kind.ACTION,
            ),
            Functionality(
                CONTACTS_IDENTITY_UNLOCK,
                "Changing a name or birth date after a device is registered to the person",
                kind=Kind.ACTION,
            ),
            Functionality(
                CONTACTS_OUTBOUND_CHANGE,
                "Switching on outbound contact to people who did not ask, after the "
                "organization's own legal review",
                kind=Kind.ACTION,
            ),
        ),
    ),
    Feature(
        code="documents",
        module="documents",
        name="Documents",
        functionalities=(
            Functionality(DOCUMENTS_SEE, "Looking at and downloading documents"),
            Functionality(
                DOCUMENTS_CHANGE, "Uploading, changing, linking and deactivating documents"
            ),
            Functionality(
                DOCUMENTS_ORIGINALS_SEE,
                "Opening a version from before a redaction, such as a fax's original",
            ),
            Functionality(DOCUMENTS_SEND, "Emailing a document with its file attached"),
            Functionality(
                DOCUMENTS_SETTINGS_CHANGE,
                "Changing the upload limits, the notice on an order's new document and how"
                " long a zip lasts",
            ),
        ),
    ),
    Feature(
        code="orders",
        module="orders",
        name="Orders",
        functionalities=(
            Functionality(ORDERS_SEE, "Looking up orders, their items, status history and checks"),
            Functionality(
                ORDERS_CHANGE,
                "Adding and changing orders and their items, moving their status, and the"
                " order checks",
                kind=Kind.ACTION,
            ),
            Functionality(ORDERS_MEDICAL_SEE, "Looking at an order's medical part", kind=Kind.TAB),
            Functionality(
                ORDERS_MEDICAL_CHANGE, "Changing an order's medical part", kind=Kind.ACTION
            ),
            Functionality(
                ORDERS_SHIPMENTS_CHANGE,
                "Buying shipping and return labels, sending orders to a fulfilment partner"
                " and cancelling them there, and voiding labels",
                kind=Kind.ACTION,
            ),
            Functionality(
                ORDERS_APPROVE,
                "Approving or rejecting orders that need an approval",
                kind=Kind.ACTION,
            ),
            Functionality(
                ORDERS_TYPES_CHANGE,
                "Setting up order types, CMN question sets and automatic status moves",
            ),
            Functionality(
                ORDERS_DELETE,
                "Deleting draft orders (they are cancelled and hidden)",
                kind=Kind.ACTION,
            ),
            Functionality(
                RECORDS_TAKE_OVER,
                "Taking over an order or a contact someone else is editing",
                kind=Kind.ACTION,
            ),
        ),
    ),
    Feature(
        code="workqueue",
        module="workqueue",
        name="Work queue: notes, tasks and Needs you items",
        functionalities=(
            Functionality(WORKQUEUE_SEE, "Looking at notes, tasks and Needs you items"),
            Functionality(
                WORKQUEUE_CHANGE,
                "Writing notes, and adding, assigning and settling tasks and items",
            ),
            Functionality(
                WORKQUEUE_ROTATION_CHANGE,
                "Setting people's shifts and starting or stopping automatic assignment",
            ),
        ),
    ),
    Feature(
        code="messaging",
        module="messaging",
        name="Messaging: templates, messages and quiet hours",
        functionalities=(
            Functionality(MESSAGING_SEE, "Looking at templates, messages and the quiet hours"),
            Functionality(
                MESSAGING_SEND, "Sending messages, and sending again one that did not go"
            ),
            Functionality(
                MESSAGING_TEMPLATES_CHANGE, "Changing and resetting the wording of messages"
            ),
            Functionality(
                MESSAGING_SETTINGS_CHANGE,
                "Changing the quiet hours and the answers to STOP and HELP",
            ),
            Functionality(
                MESSAGING_BROADCASTS_APPROVE,
                "Approving a broadcast another person wrote, which then sends it",
            ),
            Functionality(
                MESSAGING_TEMPLATES_APPROVE,
                "Approving wording another person saved, and switching approval on or off",
            ),
            Functionality(
                MESSAGING_MAILBOX_USE,
                "Reading and sending mail in the organization's mailboxes one is a member of",
            ),
            Functionality(
                MESSAGING_MAILBOX_SETTINGS,
                "Choosing the organization's mailboxes in the app and who may use each",
            ),
        ),
    ),
    Feature(
        code="rules",
        module="rules",
        name="Rules: versioned rule sets",
        functionalities=(
            Functionality(RULES_SEE, "Looking at rule sets, their versions and history"),
            Functionality(RULES_CHANGE, "Writing and changing draft rule sets"),
            Functionality(RULES_APPROVE, "Approving and retiring rule sets"),
        ),
    ),
    Feature(
        code="workflows",
        module="workflows",
        name="Workflows: stages, moves and timers",
        functionalities=(
            Functionality(WORKFLOWS_SEE, "Looking at workflows, their versions and history"),
            Functionality(WORKFLOWS_CHANGE, "Writing and changing draft workflows"),
            Functionality(WORKFLOWS_APPROVE, "Approving and retiring workflows"),
            Functionality(WORKFLOWS_MOVE, "Moving, freezing and unfreezing records"),
            Functionality(
                WORKFLOWS_MESSAGES, "Sending or turning down the messages a stage change prepared"
            ),
        ),
    ),
    Feature(
        code="ai_agents",
        module="plans",
        name="AI agents",
        functionalities=(
            Functionality(
                AI_AGENTS_USE,
                "Seeing the AI agents and their proposals (read), asking and deciding (write)",
            ),
            Functionality(
                AI_AGENTS_INSURANCE, "Asking the insurance agent and deciding its proposals"
            ),
            Functionality(
                AI_AGENTS_APPOINTMENT, "Asking the appointment agent and deciding its proposals"
            ),
            Functionality(
                AI_AGENTS_COMMUNICATION, "Asking the messages agent and deciding its drafts"
            ),
            Functionality(AI_AGENTS_SUMMARY, "Asking the summary agent and deciding its summaries"),
        ),
    ),
    Feature(
        code="intelligence",
        module="intelligence",
        name="Connect Intelligence: suggestions from the organization's own work",
        functionalities=(
            Functionality(
                INTELLIGENCE_SEE,
                "Seeing suggestions, their evidence, the detectors and the capability registry",
            ),
            Functionality(
                INTELLIGENCE_DECIDE,
                "Approving, dismissing and snoozing suggestions, preparing drafts and simulating",
            ),
            Functionality(INTELLIGENCE_SETTINGS, "Switching Connect Intelligence on or off"),
        ),
    ),
    Feature(
        code="scheduling",
        module="scheduling",
        name="Scheduling: resources, free slots and appointments",
        functionalities=(
            Functionality(
                SCHEDULING_SEE, "Looking at resources, hours, free slots and appointments"
            ),
            Functionality(
                SCHEDULING_CHANGE, "Booking, moving, rescheduling and cancelling appointments"
            ),
            Functionality(
                SCHEDULING_SETTINGS_CHANGE,
                "Changing resources, working hours, holidays and time off, appointment types"
                " and reminders",
            ),
            Functionality(
                SCHEDULING_ROUTES_CHANGE,
                "Planning routes: a technician's day, its stops and their order",
            ),
            Functionality(
                SCHEDULING_FIELD_WORK,
                "Working one's own route: arrived, delivered, not delivered, photos and position",
            ),
        ),
    ),
    Feature(
        code="inventory",
        module="inventory",
        name="Inventory: items, locations and stock",
        functionalities=(
            Functionality(
                INVENTORY_SEE, "Looking at items, locations, stock, serial units and movements"
            ),
            Functionality(INVENTORY_CHANGE, "Receiving, moving and returning stock"),
            Functionality(INVENTORY_ADJUST, "Adjusting, writing off and counting stock"),
            Functionality(
                INVENTORY_SETTINGS_CHANGE, "Changing items, locations and inventory settings"
            ),
        ),
    ),
    Feature(
        code="patient_billing",
        module="billing",
        name="Billing: prices, claims and payments",
        functionalities=(
            Functionality(
                BILLING_SEE, "Looking at fee schedules, prices, share estimates and claims"
            ),
            Functionality(
                BILLING_PRICING_CHANGE, "Changing fee schedules and making share estimates"
            ),
            Functionality(
                BILLING_CLAIMS_CHANGE,
                "Making charges and claims, the claim scrub, status moves, void, corrected and"
                " secondary claims",
            ),
            Functionality(BILLING_CLAIMS_SUBMIT, "Sending claims to a payer"),
            Functionality(
                BILLING_PAYMENTS_POST,
                "Posting payer and patient payments, write-offs, deposits, invoices and plans",
            ),
            Functionality(BILLING_PAYMENTS_REFUND, "Refunding a patient's payment"),
            Functionality(
                BILLING_WRITEOFFS_APPROVE,
                "Approving or refusing write-offs another person proposed",
            ),
            Functionality(
                BILLING_SETTINGS_CHANGE, "Changing the billing settings: rental cap and scrub"
            ),
            Functionality(
                BILLING_CONTRACT_RATES_SEE,
                "Seeing the terms and document of a restricted payer contract",
            ),
        ),
    ),
    Feature(
        code="resupply",
        module="resupply",
        name="Resupply: programs, enrolments and reorder cycles",
        functionalities=(
            Functionality(RESUPPLY_SEE, "Looking at programs, enrolments, due dates and cycles"),
            Functionality(
                RESUPPLY_CHANGE,
                "Enrolling, pausing and stopping, moving a date, and recording what a contact"
                " needs, which makes the draft order",
            ),
            Functionality(RESUPPLY_SETTINGS_CHANGE, "Adding and changing resupply programs"),
        ),
    ),
    Feature(
        code="compliance",
        module="compliance",
        name="Compliance: device usage against a required pattern",
        functionalities=(
            Functionality(
                COMPLIANCE_SEE, "Looking at monitored devices, their daily usage and evaluations"
            ),
            Functionality(
                COMPLIANCE_CHANGE,
                "Starting and ending monitoring, typing usage from a report and evaluating again",
            ),
            Functionality(
                COMPLIANCE_SETTINGS_CHANGE, "Changing coaching messages and Needs you items"
            ),
        ),
    ),
    Feature(
        code="crm",
        module="crm",
        name="CRM: referral sources, activities and visits",
        functionalities=(
            Functionality(
                CRM_SEE, "Looking at accounts, activities, visit plans, goals and referral counts"
            ),
            Functionality(
                CRM_CHANGE,
                "Adding and working accounts, their contacts, activities, visit plans and tasks",
            ),
            Functionality(CRM_SETTINGS_CHANGE, "Setting goals and the gone quiet rule"),
            Functionality(
                CRM_ALL_ACCOUNTS,
                "Seeing every account, not only those of the person's own teams",
            ),
            Functionality(
                CRM_OPPORTUNITIES_APPROVE,
                "Approving or rejecting an opportunity someone else submitted",
            ),
        ),
    ),
    Feature(
        code="payables",
        module="payables",
        name="Payables: vendors, purchase orders, bills and payments",
        functionalities=(
            Functionality(
                PAYABLES_SEE,
                "Looking at vendors, purchase orders, bills, payments, the ledger and aging",
            ),
            Functionality(
                PAYABLES_CHANGE,
                "Adding vendors and purchase orders, receiving, entering and matching bills"
                " and recording credits; invoice files, notes, adjustments and links to orders",
            ),
            Functionality(
                PAYABLES_APPROVE,
                "Approving purchase orders and bills, voiding bills and closing them without"
                " a payable",
            ),
            Functionality(
                PAYABLES_PAY, "Scheduling and recording payments made, and applying credits"
            ),
            Functionality(
                PAYABLES_SETTINGS_CHANGE,
                "Changing approval limits, match tolerances and invoice rules",
            ),
        ),
    ),
    Feature(
        code="reporting",
        module="reporting",
        name="Reports and dashboards",
        functionalities=(
            Functionality(
                REPORTING_SEE,
                "Running the reports of one's own permissions, saved views and dashboards",
            ),
            Functionality(REPORTING_EXPORT, "Exporting a report as a spreadsheet file"),
            Functionality(REPORTING_DASHBOARDS_CHANGE, "Making and changing dashboards"),
        ),
    ),
    Feature(
        code="integrations",
        module="integrations",
        name="Integrations: records exchanged with outside systems",
        functionalities=(
            Functionality(INTEGRATIONS_SEE, "Looking at connections and the messages in and out"),
            Functionality(
                INTEGRATIONS_CHANGE,
                "Retrying and rejecting messages, and resolving one that needs a person",
            ),
            Functionality(
                INTEGRATIONS_SETTINGS_CHANGE,
                "Adding and changing connections, field maps, mailboxes and how long the"
                " integration log is kept",
            ),
            Functionality(INTEGRATIONS_LOG_SEE, "Looking at the log of calls to outside services"),
            Functionality(
                INTEGRATIONS_RAW_SEE,
                "Looking at a message's raw text and its acknowledgements, as sent or received",
            ),
            Functionality(INTEGRATIONS_RESULTS_SEE, "Looking at a patient's results"),
            Functionality(
                INTEGRATIONS_RESULTS_CHANGE, "Typing a patient's result, which is sent to the feeds"
            ),
        ),
    ),
    Feature(
        code="portal",
        module="portal",
        name="Patient portal: sign-in, invitations and patients' requests",
        functionalities=(
            Functionality(
                PORTAL_SEE,
                "Looking at a patient's portal access, the links sent and their requests",
            ),
            Functionality(
                PORTAL_CHANGE,
                "Switching a patient's portal on or off, sending an invitation, withdrawing a"
                " link, and approving or declining a patient's request",
            ),
            Functionality(
                PORTAL_SETTINGS_CHANGE,
                "Changing the portal settings: who may sign in and which documents patients see",
            ),
            Functionality(
                PORTAL_VIDEO,
                "Starting and ending a video visit with a patient, who joins from the portal",
            ),
        ),
    ),
    Feature(
        code="scribe",
        module="scribe",
        name="Scribe, the clinical dictation employee",
        functionalities=(
            Functionality(
                SCRIBE_NOTES,
                "Recording sessions with one's own patients, and writing, signing and adding"
                " to one's own notes",
            ),
            Functionality(SCRIBE_ALL_NOTES, "Seeing every clinician's patients and notes"),
            Functionality(SCRIBE_TEMPLATES, "Changing the practice's note templates"),
            Functionality(SCRIBE_SETTINGS, "Entering the practice's e-prescribing details"),
        ),
    ),
    Feature(
        code="acquisition",
        module="acquisition",
        name="Alex, the patient acquisition and onboarding employee",
        functionalities=(
            Functionality(ACQUISITION_SEE, "Seeing leads, the funnel and the questionnaires"),
            Functionality(
                ACQUISITION_WORK,
                "Working leads: contacting, screening, callbacks, onboarding and hand-over",
            ),
            Functionality(
                ACQUISITION_SETTINGS,
                "Changing Alex's settings, lead sources, campaigns and questionnaires",
            ),
        ),
    ),
    Feature(
        code="chat",
        module="chat",
        name="Team chat",
        functionalities=(
            Functionality(
                CHAT_USE,
                "Reading and writing in channels and direct conversations, and starting them",
            ),
            Functionality(
                CHAT_OUTSIDE, "Inviting someone from outside the organization into a channel"
            ),
            Functionality(
                CHAT_SETTINGS_CHANGE, "Changing how long an unread message waits for its email"
            ),
            Functionality(
                CHAT_WEBSITE_CHANGE,
                "Switching the website chat on, and choosing its sites and who answers",
            ),
        ),
    ),
    Feature(
        code="knowledge",
        module="knowledge",
        name="Knowledge: policies, the organization's sources and rule proposals",
        functionalities=(
            Functionality(
                KNOWLEDGE_SEE,
                "Searching policies and the shared library, and seeing the library's updates",
            ),
            Functionality(
                KNOWLEDGE_SOURCES_CHANGE,
                "Registering and changing the organization's own sources and sending them for"
                " review",
            ),
            Functionality(
                KNOWLEDGE_SOURCES_REVIEW,
                "Approving, sending back and retiring the organization's sources",
            ),
            Functionality(
                KNOWLEDGE_RULES_PROPOSE,
                "Asking the assistant for rule proposals from a policy, golden cases, and sending"
                " a tested proposal to rules for approval",
            ),
        ),
    ),
    Feature(
        code="employees",
        module="employees",
        name="AI employees: command center, knowledge and Studio",
        functionalities=(
            Functionality(
                EMPLOYEES_SEE,
                "Seeing the command center, each AI employee's record and the knowledge it uses",
            ),
            Functionality(
                EMPLOYEES_CHANGE,
                "Building employees in the Studio and choosing the knowledge an employee uses",
            ),
            Functionality(
                EMPLOYEES_WORK,
                "Running a Studio employee for a contact, and approving or dismissing what it"
                " would send",
            ),
            Functionality(
                EMPLOYEES_MANAGE,
                "Publishing a Studio employee, changing its level and switching it on or off",
            ),
        ),
    ),
    Feature(
        code="importing",
        module="importing",
        name="Universal intelligent file imports",
        functionalities=(
            Functionality(
                IMPORTING_SEE,
                "Viewing import jobs, previews, mapping profiles, and import history",
            ),
            Functionality(
                IMPORTING_CHANGE,
                "Uploading files, editing mappings/rows, retrying failed rows, and"
                " applying imports",
                kind=Kind.ACTION,
            ),
            Functionality(
                IMPORTING_CUSTOM_FIELDS,
                "Approving and creating tenant-specific custom fields during imports",
                kind=Kind.ACTION,
            ),
            Functionality(
                IMPORTING_ROLLBACK,
                "Rolling back applied import batches",
                kind=Kind.ACTION,
            ),
        ),
    ),
)

FUNCTIONALITIES: frozenset[str] = frozenset(
    item.code for feature in FEATURES for item in feature.functionalities
)

# What each system role starts with. Every role names every functionality, so a missing
# entry can never be mistaken for a grant. A member works with Sam's leads, emails, Brain
# and replies, and sees the rest; hiring, settings, the mailbox, sending to leads and
# sending the summary are for administrators, as they were before the catalog. So are
# billing and hiring; a member sees which AI employees there are.
_ADMINISTRATOR: dict[str, Level] = dict.fromkeys(
    (
        BILLING_ACCOUNT,
        BILLING_EMPLOYEES,
        AI_USAGE_SEE,
        AI_USAGE_LIMIT_CHANGE,
        COPILOT_USE,
        ORGANIZATION_SETUP,
        ORGANIZATION_PEOPLE,
        ORGANIZATION_API_ACCOUNTS,
        ORGANIZATION_SIGN_IN,
        ORGANIZATION_AUDIT,
        SALES_AGENT_SETTINGS,
        SALES_AGENT_LEADS,
        SALES_AGENT_EMAILS,
        SALES_AGENT_BRAIN,
        SALES_AGENT_MAILBOX,
        SALES_AGENT_SENDING,
        SALES_AGENT_REPLIES,
        SALES_AGENT_REPORTS,
        SALES_AGENT_CAMPAIGNS,
        SALES_AGENT_CAMPAIGNS_APPROVE,
        INTAKE_SETTINGS,
        INTAKE_ORDERS,
        INTAKE_REVIEW,
        INTAKE_REPORTS,
        INTAKE_PATIENT_IDENTITY,
        INTAKE_REFERRAL_SOURCES,
        REFERENCE_LISTS_CHANGE,
        DIRECTORY_SEE,
        DIRECTORY_CHANGE,
        COVERAGE_SEE,
        COVERAGE_CHANGE,
        COVERAGE_RECORDS_CHANGE,
        COVERAGE_AUTHORIZATIONS_DECIDE,
        COVERAGE_ELIGIBILITY_SEE,
        COVERAGE_ELIGIBILITY_RUN,
        COVERAGE_ELIGIBILITY_DECIDE,
        COVERAGE_ELIGIBILITY_SETTINGS_CHANGE,
        CONTACTS_SEE,
        CONTACTS_CHANGE,
        CONTACTS_MERGE,
        CONTACTS_PATIENT_PROFILE_SEE,
        CONTACTS_PATIENT_PROFILE_CHANGE,
        CONTACTS_SETTINGS_CHANGE,
        CONTACTS_IDENTITY_UNLOCK,
        CONTACTS_OUTBOUND_CHANGE,
        DOCUMENTS_SEE,
        DOCUMENTS_CHANGE,
        DOCUMENTS_ORIGINALS_SEE,
        DOCUMENTS_SEND,
        DOCUMENTS_SETTINGS_CHANGE,
        ORDERS_SEE,
        ORDERS_CHANGE,
        ORDERS_MEDICAL_SEE,
        ORDERS_MEDICAL_CHANGE,
        ORDERS_SHIPMENTS_CHANGE,
        ORDERS_APPROVE,
        ORDERS_TYPES_CHANGE,
        ORDERS_DELETE,
        RECORDS_TAKE_OVER,
        WORKQUEUE_SEE,
        WORKQUEUE_CHANGE,
        WORKQUEUE_ROTATION_CHANGE,
        MESSAGING_SEE,
        MESSAGING_SEND,
        MESSAGING_TEMPLATES_CHANGE,
        MESSAGING_SETTINGS_CHANGE,
        MESSAGING_BROADCASTS_APPROVE,
        MESSAGING_TEMPLATES_APPROVE,
        MESSAGING_MAILBOX_USE,
        MESSAGING_MAILBOX_SETTINGS,
        RULES_SEE,
        RULES_CHANGE,
        RULES_APPROVE,
        WORKFLOWS_SEE,
        WORKFLOWS_CHANGE,
        WORKFLOWS_APPROVE,
        WORKFLOWS_MOVE,
        WORKFLOWS_MESSAGES,
        AI_AGENTS_USE,
        AI_AGENTS_INSURANCE,
        AI_AGENTS_APPOINTMENT,
        AI_AGENTS_COMMUNICATION,
        AI_AGENTS_SUMMARY,
        INTELLIGENCE_SEE,
        INTELLIGENCE_DECIDE,
        INTELLIGENCE_SETTINGS,
        SCHEDULING_SEE,
        SCHEDULING_CHANGE,
        SCHEDULING_SETTINGS_CHANGE,
        SCHEDULING_ROUTES_CHANGE,
        SCHEDULING_FIELD_WORK,
        INVENTORY_SEE,
        INVENTORY_CHANGE,
        INVENTORY_ADJUST,
        INVENTORY_SETTINGS_CHANGE,
        BILLING_SEE,
        BILLING_PRICING_CHANGE,
        BILLING_CLAIMS_CHANGE,
        BILLING_CLAIMS_SUBMIT,
        BILLING_SETTINGS_CHANGE,
        BILLING_PAYMENTS_POST,
        BILLING_PAYMENTS_REFUND,
        BILLING_WRITEOFFS_APPROVE,
        BILLING_CONTRACT_RATES_SEE,
        RESUPPLY_SEE,
        RESUPPLY_CHANGE,
        RESUPPLY_SETTINGS_CHANGE,
        COMPLIANCE_SEE,
        COMPLIANCE_CHANGE,
        COMPLIANCE_SETTINGS_CHANGE,
        CRM_SEE,
        CRM_CHANGE,
        CRM_SETTINGS_CHANGE,
        CRM_ALL_ACCOUNTS,
        CRM_OPPORTUNITIES_APPROVE,
        PAYABLES_SEE,
        PAYABLES_CHANGE,
        PAYABLES_APPROVE,
        PAYABLES_PAY,
        PAYABLES_SETTINGS_CHANGE,
        REPORTING_SEE,
        REPORTING_EXPORT,
        REPORTING_DASHBOARDS_CHANGE,
        INTEGRATIONS_SEE,
        INTEGRATIONS_CHANGE,
        INTEGRATIONS_SETTINGS_CHANGE,
        INTEGRATIONS_LOG_SEE,
        INTEGRATIONS_RAW_SEE,
        INTEGRATIONS_RESULTS_SEE,
        INTEGRATIONS_RESULTS_CHANGE,
        PORTAL_SEE,
        PORTAL_CHANGE,
        PORTAL_SETTINGS_CHANGE,
        PORTAL_VIDEO,
        SCRIBE_NOTES,
        SCRIBE_ALL_NOTES,
        SCRIBE_TEMPLATES,
        SCRIBE_SETTINGS,
        ACQUISITION_SEE,
        ACQUISITION_WORK,
        ACQUISITION_SETTINGS,
        CHAT_USE,
        CHAT_OUTSIDE,
        CHAT_SETTINGS_CHANGE,
        CHAT_WEBSITE_CHANGE,
        KNOWLEDGE_SEE,
        KNOWLEDGE_SOURCES_CHANGE,
        KNOWLEDGE_SOURCES_REVIEW,
        KNOWLEDGE_RULES_PROPOSE,
        EMPLOYEES_SEE,
        EMPLOYEES_CHANGE,
        EMPLOYEES_WORK,
        EMPLOYEES_MANAGE,
        ORGANIZATION_SUPPORT_ACCESS,
        IMPORTING_SEE,
        IMPORTING_CHANGE,
        IMPORTING_CUSTOM_FIELDS,
        IMPORTING_ROLLBACK,
    ),
    Level.WRITE,
)
ROLE_DEFAULTS: dict[str, dict[str, Level]] = {
    "owner": dict(_ADMINISTRATOR),
    "admin": dict(_ADMINISTRATOR),
    "member": {
        ORGANIZATION_SETUP: Level.READ,
        ORGANIZATION_PEOPLE: Level.DENY,
        ORGANIZATION_API_ACCOUNTS: Level.DENY,
        ORGANIZATION_SIGN_IN: Level.DENY,
        ORGANIZATION_AUDIT: Level.DENY,
        SALES_AGENT_SETTINGS: Level.READ,
        SALES_AGENT_LEADS: Level.WRITE,
        SALES_AGENT_EMAILS: Level.WRITE,
        SALES_AGENT_BRAIN: Level.WRITE,
        SALES_AGENT_MAILBOX: Level.READ,
        SALES_AGENT_SENDING: Level.READ,
        SALES_AGENT_REPLIES: Level.WRITE,
        SALES_AGENT_REPORTS: Level.READ,
        # New: members prepare campaigns as they prepare emails and leads; approving a
        # checkpoint, and launching, are for administrators.
        SALES_AGENT_CAMPAIGNS: Level.WRITE,
        SALES_AGENT_CAMPAIGNS_APPROVE: Level.DENY,
        INTAKE_SETTINGS: Level.READ,
        INTAKE_ORDERS: Level.WRITE,
        INTAKE_REVIEW: Level.WRITE,
        INTAKE_REPORTS: Level.READ,
        # New (decision of 30 November 2026, W6): members work orders and see each patient's
        # full name and date of birth on the work list and the board. Since 1 December 2026
        # (P29) this permission alone decides, so every role that works orders keeps it on
        # (`sync_catalog` gives read to an organization's own role that works orders and
        # has no level for it). Read is all it needs; write means nothing more.
        INTAKE_PATIENT_IDENTITY: Level.READ,
        # New: members see the referral sources and what they sent, as they see Intake's
        # faxes; inviting an outside person and switching one off are for administrators.
        INTAKE_REFERRAL_SOURCES: Level.READ,
        BILLING_ACCOUNT: Level.DENY,
        BILLING_EMPLOYEES: Level.READ,
        # New: what the AI employees cost, and the limit on it, are for administrators.
        AI_USAGE_SEE: Level.DENY,
        AI_USAGE_LIMIT_CHANGE: Level.DENY,
        # New: it reads only what the person may already see, so members may use it.
        COPILOT_USE: Level.READ,
        # As with Intake's settings, where the lists were changed before: administrators
        # only. Reading the lists needs no grant, so a read level would mean nothing.
        REFERENCE_LISTS_CHANGE: Level.DENY,
        # As with Intake's settings, where the directories were kept before: members look,
        # administrators change.
        DIRECTORY_SEE: Level.READ,
        DIRECTORY_CHANGE: Level.DENY,
        # As with Intake's settings, where the payers were kept before: members look,
        # administrators change.
        COVERAGE_SEE: Level.READ,
        COVERAGE_CHANGE: Level.DENY,
        # As with Intake's orders, where members edit a patient's insurances and check an
        # authorization, and Intake's review, where they record a payer's decision.
        COVERAGE_RECORDS_CHANGE: Level.WRITE,
        COVERAGE_AUTHORIZATIONS_DECIDE: Level.WRITE,
        # New: members look at checks, run them and decide the ones that need a person, as
        # they check coverage and record a phone verification on Intake's orders today; the
        # settings and a payer's eligibility id are for administrators.
        COVERAGE_ELIGIBILITY_SEE: Level.READ,
        COVERAGE_ELIGIBILITY_RUN: Level.WRITE,
        COVERAGE_ELIGIBILITY_DECIDE: Level.WRITE,
        COVERAGE_ELIGIBILITY_SETTINGS_CHANGE: Level.DENY,
        # As with Intake's orders, where members see and change patient records today.
        # Merging is new and for administrators.
        CONTACTS_SEE: Level.READ,
        CONTACTS_CHANGE: Level.WRITE,
        CONTACTS_MERGE: Level.DENY,
        CONTACTS_PATIENT_PROFILE_SEE: Level.READ,
        CONTACTS_PATIENT_PROFILE_CHANGE: Level.WRITE,
        # New: the contact settings, branch access and unlocking a registered person's
        # identity are for administrators.
        CONTACTS_SETTINGS_CHANGE: Level.DENY,
        CONTACTS_IDENTITY_UNLOCK: Level.DENY,
        # New: outbound contact to people who did not ask is the organization's own legal
        # decision, switched on by an administrator.
        CONTACTS_OUTBOUND_CHANGE: Level.DENY,
        # As with Intake's faxes, where members look at the pages and upload and edit them.
        DOCUMENTS_SEE: Level.READ,
        DOCUMENTS_CHANGE: Level.WRITE,
        # As with Intake's fax versions, where only owners and admins open an earlier one:
        # a version from before a redaction still shows what it painted over.
        DOCUMENTS_ORIGINALS_SEE: Level.DENY,
        # As in the existing product, where staff email a fax or document from the grid.
        DOCUMENTS_SEND: Level.WRITE,
        # The organization's limits are for administrators.
        DOCUMENTS_SETTINGS_CHANGE: Level.DENY,
        # As with Intake's orders, where members see and edit an order, its items and its
        # diagnoses, and Intake moves its status.
        ORDERS_SEE: Level.READ,
        ORDERS_CHANGE: Level.WRITE,
        ORDERS_MEDICAL_SEE: Level.READ,
        ORDERS_MEDICAL_CHANGE: Level.WRITE,
        # New, and a label is bought from a carrier: administrators, until the owner
        # decides. Members still plan a delivery and record its proof (orders.change).
        ORDERS_SHIPMENTS_CHANGE: Level.DENY,
        # New: approving an order is for administrators, as the approval step of the
        # existing product was, until the owner decides.
        ORDERS_APPROVE: Level.DENY,
        # New: an order type's setup (default lines, templates, messages, automatic moves)
        # changes every new order of the type, so it is for administrators, as the order
        # type admin of the existing product was, until the owner decides.
        ORDERS_TYPES_CHANGE: Level.DENY,
        # New: deleting a draft order and taking over a record someone else is editing are
        # for administrators, until the owner decides. Members cancel an order instead.
        ORDERS_DELETE: Level.DENY,
        RECORDS_TAKE_OVER: Level.DENY,
        # As with Intake's notes and Needs you items, which members see, write and settle.
        WORKQUEUE_SEE: Level.READ,
        WORKQUEUE_CHANGE: Level.WRITE,
        # As in the existing product, where starting and stopping fax assignment and the
        # shifts are a manager's permission: administrators.
        WORKQUEUE_ROTATION_CHANGE: Level.DENY,
        # As with Intake, where members see an order's messages (intake.orders) and send a
        # patient message (intake.review), and only administrators change the wording
        # (intake.settings). The quiet hours are new and for administrators.
        MESSAGING_SEE: Level.READ,
        MESSAGING_SEND: Level.WRITE,
        MESSAGING_TEMPLATES_CHANGE: Level.DENY,
        MESSAGING_SETTINGS_CHANGE: Level.DENY,
        # New: a broadcast reaches many contacts at once, so approving one is for
        # administrators, and never the person who wrote it.
        MESSAGING_BROADCASTS_APPROVE: Level.DENY,
        # New: approving wording is for administrators, and never the person who saved it.
        MESSAGING_TEMPLATES_APPROVE: Level.DENY,
        # As with Intake's settings, where the rule sets were kept before: members look,
        # administrators change and approve.
        RULES_SEE: Level.READ,
        RULES_CHANGE: Level.DENY,
        RULES_APPROVE: Level.DENY,
        # As with orders, whose status members move today: members look, move and freeze;
        # administrators write and approve the workflows themselves.
        WORKFLOWS_SEE: Level.READ,
        WORKFLOWS_CHANGE: Level.DENY,
        WORKFLOWS_APPROVE: Level.DENY,
        WORKFLOWS_MOVE: Level.WRITE,
        # New: members send or turn down what a stage change prepared, as they move the
        # records; making a rule send automatically stays with administrators.
        WORKFLOWS_MESSAGES: Level.WRITE,
        # New: the agents only draft, and each is switched on per organization by staff;
        # members ask them and decide, and carrying a proposal out also needs the owner's
        # own permission.
        AI_AGENTS_USE: Level.WRITE,
        AI_AGENTS_INSURANCE: Level.WRITE,
        AI_AGENTS_APPOINTMENT: Level.WRITE,
        AI_AGENTS_COMMUNICATION: Level.WRITE,
        AI_AGENTS_SUMMARY: Level.WRITE,
        # New: members see Connect Intelligence's suggestions, as they see the rules and
        # workflows they come from; deciding them and the switch are for administrators.
        INTELLIGENCE_SEE: Level.READ,
        INTELLIGENCE_DECIDE: Level.DENY,
        INTELLIGENCE_SETTINGS: Level.DENY,
        # As with Intake's review, where members confirm a setup time a patient asked
        # for: members look, book, move and cancel; administrators keep the resources,
        # hours, holidays, types and reminders, as they kept Intake's setup settings.
        SCHEDULING_SEE: Level.READ,
        SCHEDULING_CHANGE: Level.WRITE,
        SCHEDULING_SETTINGS_CHANGE: Level.DENY,
        # New: members plan routes as they book deliveries, until the owner decides. A
        # technician works only their own route (the resource tied to them).
        SCHEDULING_ROUTES_CHANGE: Level.WRITE,
        SCHEDULING_FIELD_WORK: Level.WRITE,
        # New: members see, receive, move and return stock; adjusting, writing off,
        # counting and the catalog are for administrators.
        INVENTORY_SEE: Level.READ,
        INVENTORY_CHANGE: Level.WRITE,
        INVENTORY_ADJUST: Level.DENY,
        INVENTORY_SETTINGS_CHANGE: Level.DENY,
        # As with Intake's settings, where the fee schedule was kept before: members look,
        # administrators change.
        BILLING_SEE: Level.READ,
        BILLING_PRICING_CHANGE: Level.DENY,
        # New: nobody works claims today. Members look; making, working and sending
        # claims and the settings are for administrators, until the owner decides.
        BILLING_CLAIMS_CHANGE: Level.DENY,
        BILLING_CLAIMS_SUBMIT: Level.DENY,
        BILLING_SETTINGS_CHANGE: Level.DENY,
        # New: posting money is for administrators, until the owner decides.
        BILLING_PAYMENTS_POST: Level.DENY,
        # Nobody refunds a patient today: administrators only.
        BILLING_PAYMENTS_REFUND: Level.DENY,
        # New: approving another person's write-offs is for administrators.
        BILLING_WRITEOFFS_APPROVE: Level.DENY,
        # New: a restricted contract's rates are for administrators, until the owner decides.
        BILLING_CONTRACT_RATES_SEE: Level.DENY,
        # New: members see and work enrolments and cycles, as they work Intake's orders;
        # the programs are for administrators, as Intake's settings are.
        RESUPPLY_SEE: Level.READ,
        RESUPPLY_CHANGE: Level.WRITE,
        RESUPPLY_SETTINGS_CHANGE: Level.DENY,
        # New: members see and work monitored devices, as they see a patient's medical part
        # today; the settings are for administrators.
        COMPLIANCE_SEE: Level.READ,
        COMPLIANCE_CHANGE: Level.WRITE,
        COMPLIANCE_SETTINGS_CHANGE: Level.DENY,
        # New: members are the sales reps; they see and work accounts, activities and
        # visit plans. Goals and the gone quiet rule are for administrators.
        CRM_SEE: Level.READ,
        CRM_CHANGE: Level.WRITE,
        CRM_SETTINGS_CHANGE: Level.DENY,
        # Team scope is taken away per role by the organization; members keep every account.
        CRM_ALL_ACCOUNTS: Level.READ,
        CRM_OPPORTUNITIES_APPROVE: Level.DENY,
        # New, and it is money: members may look at most; entering, approving, paying and
        # the settings are for administrators, until the owner decides.
        PAYABLES_SEE: Level.READ,
        PAYABLES_CHANGE: Level.DENY,
        PAYABLES_APPROVE: Level.DENY,
        PAYABLES_PAY: Level.DENY,
        PAYABLES_SETTINGS_CHANGE: Level.DENY,
        # New: members run the reports of their own permissions and keep their own
        # dashboards; taking the data out in a file is for administrators.
        REPORTING_SEE: Level.READ,
        REPORTING_EXPORT: Level.DENY,
        REPORTING_DASHBOARDS_CHANGE: Level.WRITE,
        # New: members see the messages and work the ones that need a person, as they
        # work Intake's faxes; connections and field maps are for administrators.
        INTEGRATIONS_SEE: Level.READ,
        INTEGRATIONS_CHANGE: Level.WRITE,
        INTEGRATIONS_SETTINGS_CHANGE: Level.DENY,
        # New: the log of calls to outside services is for administrators, who set up
        # the connections and mailboxes it shows.
        INTEGRATIONS_LOG_SEE: Level.DENY,
        # New: members see a patient's results, as they see the patient's medical part;
        # typing a result and a message's raw text are for administrators.
        INTEGRATIONS_RESULTS_SEE: Level.READ,
        INTEGRATIONS_RESULTS_CHANGE: Level.DENY,
        INTEGRATIONS_RAW_SEE: Level.DENY,
        # New: members see a patient's portal, send an invitation and decide a patient's
        # request, as they change a contact's details today (contacts.change); the settings
        # are for administrators.
        PORTAL_SEE: Level.READ,
        PORTAL_CHANGE: Level.WRITE,
        PORTAL_SETTINGS_CHANGE: Level.DENY,
        # New: a member who is a clinician records and signs their own notes. Another
        # clinician's notes and the practice's templates are for administrators.
        SCRIBE_NOTES: Level.WRITE,
        SCRIBE_ALL_NOTES: Level.DENY,
        SCRIBE_TEMPLATES: Level.DENY,
        SCRIBE_SETTINGS: Level.DENY,
        # New: a member sees and works Alex's leads; Alex's settings, sources and
        # campaigns are for administrators.
        ACQUISITION_SEE: Level.READ,
        ACQUISITION_WORK: Level.WRITE,
        ACQUISITION_SETTINGS: Level.DENY,
        # New: everyone talks with their colleagues. Bringing someone from outside the
        # organization in, and the email wait, are for administrators.
        CHAT_USE: Level.WRITE,
        CHAT_OUTSIDE: Level.DENY,
        CHAT_SETTINGS_CHANGE: Level.DENY,
        CHAT_WEBSITE_CHANGE: Level.DENY,
        # New: members search policies and the library; registering and approving sources
        # and asking for rule proposals are for administrators and the leads they choose.
        KNOWLEDGE_SEE: Level.READ,
        KNOWLEDGE_SOURCES_CHANGE: Level.DENY,
        KNOWLEDGE_SOURCES_REVIEW: Level.DENY,
        KNOWLEDGE_RULES_PROPOSE: Level.DENY,
        # New: members see the command center and work a Studio employee's runs; building,
        # publishing and switching employees, and support access, are for administrators.
        EMPLOYEES_SEE: Level.READ,
        EMPLOYEES_CHANGE: Level.DENY,
        EMPLOYEES_WORK: Level.WRITE,
        EMPLOYEES_MANAGE: Level.DENY,
        ORGANIZATION_SUPPORT_ACCESS: Level.DENY,
        # New: everyone uses the mailboxes they are made a member of; which mailboxes
        # there are is for administrators. Video visits are started by anyone who sees
        # patients.
        MESSAGING_MAILBOX_USE: Level.WRITE,
        MESSAGING_MAILBOX_SETTINGS: Level.DENY,
        PORTAL_VIDEO: Level.WRITE,
        IMPORTING_SEE: Level.READ,
        IMPORTING_CHANGE: Level.WRITE,
        IMPORTING_CUSTOM_FIELDS: Level.DENY,
        IMPORTING_ROLLBACK: Level.DENY,
    },
}


CARRIED_GRANTS: tuple[tuple[str, str, Level, Level], ...] = (
    # (code, held, at least, level): a role that holds `held` at `at least` or above and has
    # no level for `code` is given `code` at `level` when the catalog is synced. For a role
    # the organization made itself, which the system defaults above do not reach.
    #
    # Decision of 1 December 2026 (P29): `intake.patient_identity` alone decides who sees
    # patients' full names on the work list and the board. Before, `intake.orders` write
    # showed them too, so a role that works orders keeps names: it is given read.
    (INTAKE_PATIENT_IDENTITY, INTAKE_ORDERS, Level.WRITE, Level.READ),
    (IMPORTING_SEE, SALES_AGENT_LEADS, Level.READ, Level.READ),
    (IMPORTING_CHANGE, SALES_AGENT_LEADS, Level.WRITE, Level.WRITE),
)


def effective_level(grants: Iterable[int]) -> Level:
    """Deny wins; otherwise the highest grant; nothing granted is a deny."""
    found = [Level(value) for value in grants]
    if not found or Level.DENY in found:
        return Level.DENY
    return max(found)
