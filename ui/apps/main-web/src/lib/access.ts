import { isDeclared, type PermissionCode } from "@connect/permissions";

import { ApiError } from "./api";

/**
 * The "no access" state for every screen that calls a shared module's routes.
 *
 * The workspace has no permission snapshot of the signed-in person yet, so controls stay
 * visible and a call is gated by the API's answer: a 403 `permission_denied` becomes a
 * `NoAccessError` that names the permission the person is missing. The API enforces every
 * check; the screen only says plainly what is missing instead of breaking.
 */

/** The words the permission catalog (`platform/security/catalog.py`) uses for each code. */
export const PERMISSION_TEXT: Partial<Record<PermissionCode, string>> = {
  "reference.lists.change": "Changing the values in the screens' lists",
  "directory.see": "Looking up doctors and facilities",
  "directory.change": "Adding, changing and deactivating them",
  "coverage.see": "Looking up payers, policies, eligibility results and authorizations",
  "coverage.change": "Adding, changing and deactivating payers",
  "coverage.records.change": "Adding and changing a person's policies, eligibility results and authorizations",
  "coverage.authorizations.decide": "Recording a payer's decision on an authorization",
  "coverage.eligibility.see": "Looking at eligibility checks, their answers, the payer catalogue and usage",
  "coverage.eligibility.run": "Running eligibility checks, one or many, again, or cancelling one",
  "coverage.eligibility.decide": "Recording a result checked by hand and deciding a check that needs a person",
  "coverage.eligibility.settings.change": "Changing the eligibility settings and a payer's eligibility id",
  "contacts.see": "Looking up contacts, their links and merges",
  "contacts.change": "Adding, changing and linking contacts",
  "contacts.merge": "Merging two records of one person",
  "contacts.patient_profile.see": "Looking at a patient's medical part",
  "contacts.patient_profile.change": "Changing a patient's medical part",
  "contacts.settings.change":
    "Changing the contact settings (birthday greetings, the identity lock) and which branches each person sees",
  "documents.see": "Looking at and downloading documents",
  "documents.change": "Uploading, changing, linking and deactivating documents",
  "documents.originals.see": "Opening a version from before a redaction, such as a fax's original",
  "documents.send": "Emailing a document, with its file attached, to an address outside",
  "documents.settings.change":
    "Changing the upload limits, the notice on an order's new document and how long a zip of documents lasts",
  "orders.see": "Looking up orders, their items, status history and checks",
  "orders.change": "Adding and changing orders and their items, moving their status, and the order checks",
  "orders.approve": "Approving or rejecting orders that need an approval",
  "orders.types.change":
    "Setting up order types: default lines, diagnoses, templates, messages, outside codes, device settings, CMN questions and automatic moves",
  "orders.delete": "Deleting a draft order with nothing on it (it is cancelled and left out of the lists)",
  "records.take_over": "Taking over an order or a contact someone else is editing now",
  "orders.medical.see": "Looking at an order's medical part",
  "orders.medical.change": "Changing an order's medical part",
  "orders.shipments.change":
    "Buying shipping and return labels, sending orders to a fulfilment partner and cancelling them there, and voiding labels",
  "workqueue.see": "Looking at notes, tasks and Needs you items",
  "workqueue.change": "Writing notes, and adding, assigning and settling tasks and items",
  "workqueue.rotation.change":
    "Changing the shifts of the people who take a queue's work, and starting and stopping the rotation",
  "messaging.see": "Looking at templates, messages and the quiet hours",
  "messaging.send": "Sending messages, and sending again one that did not go",
  "messaging.templates.change": "Changing and resetting the wording of messages",
  "messaging.settings.change": "Changing the quiet hours and the answers to STOP and HELP",
  "messaging.broadcasts.approve": "Approving a broadcast another person wrote, which then sends it",
  "rules.see": "Looking at rule sets, their versions and history",
  "rules.change": "Writing and changing draft rule sets",
  "rules.approve": "Approving and retiring rule sets",
  "workflows.see": "Looking at workflows, their versions and history",
  "workflows.change": "Writing and changing draft workflows",
  "workflows.approve": "Approving and retiring workflows",
  "workflows.move": "Moving, freezing and unfreezing records",
  "scheduling.see": "Looking at resources, hours, free slots and appointments",
  "scheduling.change": "Booking, moving, rescheduling and cancelling appointments",
  "scheduling.settings.change":
    "Changing resources, working hours, holidays and time off, appointment types and reminders",
  "scheduling.routes.change": "Planning routes: a technician's day, its stops and their order",
  "scheduling.field.work":
    "Working one's own route: arrived, delivered, not delivered, transfers carried, photos, signatures, position and push notices",
  "inventory.see":
    "Looking at items and their photos, locations and the ZIP codes they serve, stock, serial units, movements and the dashboard",
  "inventory.change": "Receiving, moving and returning stock",
  "inventory.adjust": "Adjusting, writing off and counting stock",
  "inventory.settings.change":
    "Changing items, their photos and units, locations, the ZIP codes they serve and inventory settings",
  "billing.see": "Looking at fee schedules, prices, share estimates and claims",
  "billing.pricing.change": "Changing fee schedules and making share estimates",
  "billing.claims.change": "Making charges and claims, the claim scrub, status moves, void, corrected and secondary claims",
  "billing.claims.submit": "Sending claims to a payer",
  "billing.payments.post": "Posting payer and patient payments, write-offs, deposits, invoices and plans",
  "billing.payments.refund": "Refunding a patient's payment",
  "billing.settings.change": "Changing the billing settings: rental cap and scrub",
  "billing.writeoffs.approve": "Approving or refusing write-offs another person proposed",
  "resupply.see": "Looking at programs, enrolments, due dates and cycles",
  "resupply.change": "Enrolling, pausing and stopping, moving a date, and recording what a contact needs, which makes the draft order",
  "resupply.settings.change": "Adding and changing resupply programs and question sets",
  "compliance.see":
    "Looking at monitored devices, their daily usage, therapy detail, evaluations, notes and follow-ups",
  "compliance.change":
    "Starting and ending monitoring and second trials, usage from a report (typed, or read by AI and checked by a person), notes, follow-ups, adding a patient at the maker and making orders",
  "compliance.settings.change":
    "Changing coaching messages, follow-up days, orders when met, long-term tracking and Needs you items",
  "crm.see": "Looking at accounts, activities, visit plans, goals and referral counts",
  "crm.change": "Adding and working accounts, their contacts, activities, visit plans and tasks",
  "crm.settings.change": "Setting goals and the gone quiet rule",
  "payables.see": "Looking at vendors, purchase orders, bills, payments, the ledger and aging",
  "payables.change": "Adding vendors, purchase orders and purchases without an order, receiving, entering and matching bills and recording credits",
  "payables.approve": "Approving purchase orders and bills, and voiding bills",
  "payables.pay": "Scheduling and recording payments made, and applying credits",
  "payables.settings.change": "Changing approval limits and match tolerances",
  "reporting.see": "Running the reports of one's own permissions, saved views and dashboards",
  "reporting.export": "Exporting a report as a spreadsheet file",
  "reporting.dashboards.change": "Making and changing dashboards",
  "integrations.see": "Looking at connections and the messages in and out",
  "integrations.change": "Retrying and rejecting messages, and resolving one that needs a person",
  "integrations.settings.change": "Adding and changing connections, field maps, mailboxes and how long the integration log is kept",
  "integrations.log.see": "Looking at the log of calls to outside services",
  "integrations.raw.see": "Looking at a message's raw text, which holds a patient's details",
  "integrations.results.see": "Looking at a patient's results from a lab or health system",
  "integrations.results.change": "Typing a patient's result by hand",
  "intake.referral_sources":
    "Looking at referral sources and what they sent; inviting, switching off and declining",
  "scribe.notes": "Recording sessions and writing, signing and adding to one's own notes",
  "scribe.templates": "Adding and changing the note templates",
  "scribe.settings": "Entering the practice's e-prescribing details",
  "acquisition.see": "Seeing Alex's leads, callbacks, sources, campaigns and funnel",
  "acquisition.work": "Working leads: contacting, screening, booking callbacks, onboarding and handing to Intake",
  "acquisition.settings": "Changing Alex's settings, lead sources, campaigns and questionnaires",
  "portal.see": "Looking at a patient's portal access, the links sent and their requests",
  "portal.change": "Switching a patient's portal on or off, sending an invitation, withdrawing a link, and approving or declining a patient's request",
  "portal.settings.change": "Changing the portal settings: who may sign in and which documents patients see",
  "portal.video": "Starting and ending a video visit with a patient, who joins from the portal",
  "messaging.mailbox.use": "Reading and sending mail in the organization's mailboxes one is a member of",
  "messaging.mailbox.settings": "Choosing the organization's mailboxes in the app and who may use each",
  "chat.website.change": "Switching the website chat on, and choosing its sites and who answers",
  "intelligence.see": "Seeing suggestions, their evidence, the detectors and the capability registry",
  "intelligence.decide": "Approving, dismissing and snoozing suggestions, preparing drafts and simulating",
  "intelligence.settings": "Switching Connect Intelligence on or off",
  "knowledge.see": "Searching policies and the shared library, and seeing the library's updates",
  "knowledge.sources.change": "Registering and changing the organization's own sources and sending them for review",
  "knowledge.sources.review": "Approving, sending back and retiring the organization's sources",
  "knowledge.rules.propose":
    "Asking the assistant for rule proposals from a policy, golden cases, and sending a tested proposal to rules for approval",
};

/** What the person sees when a route refuses them. `label` overrides the catalog's words. */
export function noAccessText(permission: PermissionCode, what: string, label?: string): string {
  const words = label ?? PERMISSION_TEXT[permission] ?? permission;
  return `You do not have access to ${what}. Ask an owner or admin for "${words}" (${permission}).`;
}

/** A route refused the person: they lack `permission`. An `ApiError`, so `messageOf` gives
 *  its words wherever a screen already shows an error. */
export class NoAccessError extends ApiError {
  readonly permission: PermissionCode;

  constructor(permission: PermissionCode, what: string, correlationId?: string, label?: string) {
    super(403, "permission_denied", noAccessText(permission, what, label), correlationId ? { correlationId } : {});
    this.name = "NoAccessError";
    this.permission = permission;
  }
}

export function isNoAccess(error: unknown): error is NoAccessError {
  return error instanceof NoAccessError;
}

/** Runs one call that needs `permission`, naming `what` it reaches. A refusal for want of
 *  the permission becomes a `NoAccessError`; anything else passes through unchanged. */
export async function guarded<T>(
  permission: PermissionCode,
  what: string,
  call: () => Promise<T>,
  label?: string,
): Promise<T> {
  if (!isDeclared(permission)) throw new Error(`${permission} is not in the permission catalog`);
  try {
    return await call();
  } catch (caught: unknown) {
    if (caught instanceof ApiError && caught.status === 403 && caught.code === "permission_denied") {
      throw new NoAccessError(permission, what, caught.correlationId, label);
    }
    throw caught;
  }
}
