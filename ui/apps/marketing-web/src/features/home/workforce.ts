/**
 * AI employees for DME and medical businesses, shown as the workflows they run.
 *
 * Statuses must stay accurate: "In pilot" is being tested with clients now;
 * "Next up" and "Roadmap" are not available yet. The website chat guide is our
 * own helper and is deliberately not listed here as a product.
 */
import type { RoleStatus, Tone } from "./content";

export interface WorkforceRole {
  name: string;
  text: string;
  status: RoleStatus;
}

export interface Workflow {
  id: string;
  label: string;
  line: string;
  handoff: string;
  steps: WorkforceRole[];
}

export const workflows: Workflow[] = [
  {
    id: "order",
    label: "New order",
    line: "A referral arrives by fax and ends as a booked setup.",
    handoff: "Anything unsigned or unverifiable goes to your staff.",
    steps: [
      { name: "Document Sorter", text: "Splits a fax packet and labels each document.", status: "Roadmap" },
      { name: "Order Processor", text: "Reads the documents and builds the order.", status: "Next up" },
      { name: "Document Chaser", text: "Requests missing prescriptions, notes, and signatures.", status: "Roadmap" },
      { name: "Eligibility Checker", text: "Verifies insurance and benefits.", status: "Roadmap" },
      { name: "Prior Auth Assistant", text: "Tracks authorizations and warns before expiry.", status: "Roadmap" },
      { name: "Scheduling Assistant", text: "Texts the patient and books the setup.", status: "Next up" },
    ],
  },
  {
    id: "therapy",
    label: "Therapy and resupply",
    line: "From the first week on therapy to the next supply shipment.",
    handoff: "Clinical questions, and patients who ask for a person, go to your staff.",
    steps: [
      { name: "New-patient Welcome", text: "Checks in from day 1 to day 7 after setup.", status: "Roadmap" },
      { name: "Compliance Coach", text: "Phones CPAP patients about mask leak and low usage.", status: "In pilot" },
      { name: "Appointment Confirmer", text: "Confirms and reschedules deliveries and setups.", status: "Roadmap" },
      { name: "Resupply Outreach", text: "Asks about eligible supplies and gets the OK to ship.", status: "Next up" },
    ],
  },
  {
    id: "billing",
    label: "Billing",
    line: "From a clean claim to money collected.",
    handoff: "Appeals and write-offs wait for your approval.",
    steps: [
      { name: "Pre-bill Auditor", text: "Checks delivery proof, usage, and codes before a claim.", status: "Roadmap" },
      { name: "Payer Policy Watch", text: "Flags coverage rule changes.", status: "Roadmap" },
      { name: "Denial Follow-up", text: "Sorts denials and prepares the fix or appeal.", status: "Roadmap" },
      { name: "Patient Balance", text: "Explains what is owed and offers payment plans.", status: "Roadmap" },
    ],
  },
  {
    id: "growth",
    label: "Growth",
    line: "Keeping referrals and reputation growing.",
    handoff: "Replies from people who want to talk go to your team.",
    steps: [
      { name: "Referral Partner Outreach", text: "Emails doctors' offices, sleep labs, and discharge planners.", status: "In pilot" },
      { name: "Opportunity Finder", text: "Spots current patients who may qualify for other products.", status: "Roadmap" },
      { name: "Reviews", text: "Asks for reviews and drafts replies, with no patient details.", status: "Roadmap" },
    ],
  },
];

/** AI employees that work alongside staff in every workflow. */
export const everywhere: WorkforceRole[] = [
  { name: "Voice Agent", text: "Answers and places calls in a natural voice.", status: "In pilot" },
  { name: "Knowledge Assistant", text: "Answers staff from your SOPs, with sources.", status: "Next up" },
  { name: "Email Assistant", text: "Drafts inbox replies for a person to approve.", status: "Next up" },
  { name: "Workflow Assistant", text: "Sends reminders and escalates stuck work.", status: "Next up" },
  { name: "Executive Assistant", text: "Answers \"how are we doing\" with live numbers.", status: "Next up" },
  { name: "Daily Reporter", text: "Sends a daily digest of throughput and issues.", status: "Next up" },
];

export const workforceCount =
  workflows.reduce((total, workflow) => total + workflow.steps.length, 0) + everywhere.length;

/**
 * Small product previews shown under each workflow. They are drawn by us with
 * invented sample data: no real patients, customers, or documents.
 */
export interface PreviewCard {
  label: string;
  note: string;
  tone: Tone;
  /** Share of the workflow finished, 0 to 100. */
  progress: number;
}

export type WorkflowPreview =
  | { kind: "board"; title: string; columns: { name: string; cards: PreviewCard[] }[] }
  | {
      kind: "tracker";
      title: string;
      subject: string;
      documents: { label: string; tone: Tone }[];
      stages: string[];
      activeStage: number;
    }
  | {
      kind: "list";
      title: string;
      rows: { label: string; detail: string; status: string; tone: Tone }[];
    };

export const workflowPreviews: Record<string, WorkflowPreview> = {
  order: {
    kind: "board",
    title: "Intake board",
    columns: [
      {
        name: "Reading the fax",
        cards: [{ label: "Order 1047 · Nebulizer", note: "Sorting 6 pages by document type", tone: "info", progress: 15 }],
      },
      {
        name: "Benefits check",
        cards: [{ label: "Order 1046 · Oxygen concentrator", note: "Plan active, deductible met", tone: "ok", progress: 45 }],
      },
      {
        name: "Missing information",
        cards: [
          {
            label: "Order 1043 · CPAP setup",
            note: "Prescription is unsigned. Request sent to the clinic.",
            tone: "flag",
            progress: 60,
          },
        ],
      },
      {
        name: "Ready to schedule",
        cards: [{ label: "Order 1042 · CPAP setup", note: "All payer criteria met, with sources", tone: "ok", progress: 90 }],
      },
    ],
  },
  therapy: {
    kind: "list",
    title: "Compliance work buckets",
    rows: [
      { label: "Usage below threshold", detail: "Call scheduled for today", status: "12 patients", tone: "flag" },
      { label: "High mask leak", detail: "Refit offered", status: "5 patients", tone: "flag" },
      { label: "Resupply due this month", detail: "Asked for the OK to ship", status: "31 patients", tone: "info" },
      { label: "On track this period", detail: "No action needed", status: "148 patients", tone: "ok" },
    ],
  },
  billing: {
    kind: "tracker",
    title: "Prior authorization tracker",
    subject: "Order 1031 · Hospital bed",
    documents: [
      { label: "Detailed written order", tone: "ok" },
      { label: "Face-to-face note", tone: "ok" },
      { label: "Proof of delivery", tone: "flag" },
    ],
    stages: ["Documents collected", "Submitted to payer", "Under review", "Decision"],
    activeStage: 2,
  },
  growth: {
    kind: "list",
    title: "Referral partners",
    rows: [
      { label: "Sleep clinic", detail: "9 referrals this month", status: "Active", tone: "ok" },
      { label: "Pulmonology group", detail: "Asked about turnaround times", status: "Reply waiting", tone: "flag" },
      { label: "Home health agency", detail: "No contact in 60 days", status: "Follow-up due", tone: "info" },
    ],
  },
};

/**
 * One invented piece of work per workflow, played step by step on the page.
 * `events` line up with the workflow's `steps`, in order.
 */
export interface WorkflowRun {
  subject: string;
  events: { working: string; done: string; tone: Tone }[];
}

export const workflowRuns: Record<string, WorkflowRun> = {
  order: {
    subject: "Order 1043 · CPAP setup",
    events: [
      { working: "Sorting a 6-page fax from the sleep clinic", done: "Split into order, sleep study, and visit note.", tone: "ok" },
      { working: "Reading the order and sleep study", done: "Order built: CPAP with heated humidifier.", tone: "ok" },
      { working: "Checking the prescription and notes", done: "Signature was missing. Requested from the clinic and received.", tone: "flag" },
      { working: "Checking coverage with the payer", done: "Plan active, deductible met.", tone: "ok" },
      { working: "Checking whether an authorization is needed", done: "No authorization needed for this plan.", tone: "ok" },
      { working: "Texting the patient about setup times", done: "Setup booked for Tuesday at 9:30.", tone: "ok" },
    ],
  },
  therapy: {
    subject: "New CPAP patient · first weeks",
    events: [
      { working: "Checking in on day 3", done: "Patient reports a dry mouth. Humidifier tips sent.", tone: "ok" },
      { working: "Reviewing this week's usage", done: "Under 4 hours on 3 nights. Call placed, refit offered.", tone: "flag" },
      { working: "Confirming the mask refit", done: "Refit confirmed for Thursday at 11:00.", tone: "ok" },
      { working: "Checking which supplies are due", done: "Cushion and filters due. Patient said yes to ship.", tone: "ok" },
    ],
  },
  billing: {
    subject: "Order 1031 · Hospital bed",
    events: [
      { working: "Checking delivery proof and codes", done: "Proof of delivery has no date. Sent to staff to fix.", tone: "flag" },
      { working: "Comparing with current payer rules", done: "No rule changes affect this claim.", tone: "ok" },
      { working: "Sorting a denial on an earlier claim", done: "Correction drafted. Waiting for your approval.", tone: "flag" },
      { working: "Preparing the patient statement", done: "Balance explained. Payment plan offered.", tone: "ok" },
    ],
  },
  growth: {
    subject: "This month's referral outreach",
    events: [
      { working: "Drafting the monthly update", done: "Sent to 14 offices. 2 replies passed to your team.", tone: "ok" },
      { working: "Checking current patients against payer rules", done: "6 patients may qualify for more. List sent to your team.", tone: "ok" },
      { working: "Asking recent patients for a review", done: "3 new reviews. Replies drafted for approval.", tone: "ok" },
    ],
  },
};
