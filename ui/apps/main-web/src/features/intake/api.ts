import {
  addApprovedRuleSetApiV1TenantsTenantIdRulesRuleSetsApprovedPost,
  addRuleSetDraftApiV1TenantsTenantIdRulesRuleSetsPost,
  approveRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdApprovePost,
  changeRuleSetDraftApiV1TenantsTenantIdRulesRuleSetsRuleSetIdPut,
  listRuleSetsApiV1TenantsTenantIdRulesRuleSetsGet,
  retireRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdRetirePost,
  addDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePost,
  addDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPost,
  addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost,
  changeDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdPut,
  changeDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdPut,
  closeWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdClosePost,
  deactivateDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdDeactivatePost,
  deactivateDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdDeactivatePost,
  getCoveragePayerAnswerApiV1TenantsTenantIdCoverageEligibilityResultsResultIdPayerAnswerGet,
  getReferenceViewApiV1TenantsTenantIdReferenceViewsNameGet,
  listCoveragePayersApiV1TenantsTenantIdCoveragePayersGet,
  listCurrentRuleSetsApiV1TenantsTenantIdRulesCurrentGet,
  listDirectoryPeopleApiV1TenantsTenantIdDirectoryPeopleGet,
  listDirectoryPlacesApiV1TenantsTenantIdDirectoryPlacesGet,
  listMessagingTemplatesApiV1TenantsTenantIdMessagingTemplatesGet,
  listWorkNotesApiV1TenantsTenantIdWorkqueueNotesGet,
  reactivateDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdReactivatePost,
  reactivateDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdReactivatePost,
  resetMessagingTemplateApiV1TenantsTenantIdMessagingTemplatesOwnerKeyChannelResetPost,
  resetReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyDelete,
  saveCoveragePayersApiV1TenantsTenantIdCoveragePayersPut,
  saveMessagingTemplateApiV1TenantsTenantIdMessagingTemplatesOwnerKeyChannelPut,
  saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut,
  type CoveragePayerModel,
  type DirectoryPersonModel,
  type DirectoryPlaceModel,
  type MessagingTemplateModel,
  type ReferenceList,
  type RulesRuleSetModel,
  type WorkNoteModel,
} from "@connect/api-contracts";

import { apiCall } from "../../lib/api";
import { shared } from "./access";

/** Calls to the Intake employee's routes of the API (`/api/v1/tenants/{id}/intake/...`),
 *  and to the shared modules' routes for what those modules own: the directory, the payers
 *  (pickers and the Fee schedule's payer list), the payer's answer, the notes on an order,
 *  the qualification rules, the message wording and the lists. */

export type Level = "shadow" | "suggest" | "automatic";

export interface StatusOption {
  key: string;
  label: string;
}

export interface IntakeSettings {
  /** The autonomy level of each team member, by key. */
  autonomy: Record<string, Level>;
  /** Optional stages this organization does not use. */
  off: string[];
  statuses: StatusOption[];
  doctor_reminders: number;
  doctor_reminder_days: number;
  patient_reminders: number;
  patient_reminder_days: number;
  status_check_hours: number;
  confirm_charge_over: number;
  follow_up_days: number;
  /** How many years of past orders decide new setup or resupply. 1 to 10. */
  order_history_years: number;
  /** How many payers to try, best match first, when checking eligibility. 1 to 5. */
  eligibility_attempts: number;
  /* ---- work list and patient match (batch 2) ---- */
  /** Hours from the fax arriving before an open order is over the time limit. */
  sla_hours: number;
  practice_name: string;
  callback_phone: string;
  /** The connected mailbox faxes arrive in. Empty means faxes are uploaded by hand. */
  fax_mailbox: string;
  /** A folder inside the fax mailbox. When set, only that folder is read. */
  fax_folder?: string;
  /** How the fax mailbox is read: the mailbox connected under Email, or Connect Answer's app. */
  fax_source?: "connected" | "app";
  /** When the fax mailbox was set. Only mail received after it is collected. Set by the server. */
  fax_start_at?: string | null;
  /** Only email from these addresses or domains is taken in as a fax. */
  fax_senders: string[];
  /** What the fax service adds after the number, like @fax.example.com. */
  fax_gateway: string;
  branch_name: string;
  branch_npi: string;
  branch_tax_id: string;
  /* ---- messages (batch 3) ---- */
  /** The fax number printed on the order status form for replies. 10 digits, or empty. */
  return_fax: string;
  text_order_received: boolean;
  text_waiting_on_doctor: boolean;
  /** Patients are messaged only between these times, like "08:00", in `time_zone`. */
  contact_start: string;
  contact_end: string;
  time_zone: string;
  /* ---- patient steps and the compliance monitor (batch 4) ---- */
  /** Steps on the patient's secure link this client skips: paperwork, card, setup, payment. */
  patient_steps_off?: string[];
  /** Weekdays setups are offered, Monday 0 to Sunday 6. */
  setup_days?: number[];
  /** Setup hours, like "08:00", in `time_zone`. */
  setup_open?: string;
  setup_close?: string;
  /** The length of one setup time. 15 to 480. */
  slot_minutes?: number;
  /** How many setups can share one time. 1 to 20. */
  slots_per_time?: number;
  /** Days from today before the first setup time offered. 0 to 30. */
  lead_days?: number;
  clinic_address?: string;
  /** Days ahead that count as soon: authorizations, prescriptions, clinical notes, usage. */
  compliance_soon_days?: number[];
  /** Days before the end at which a row becomes Renewal due (authorizations) or Expiring
   *  (prescriptions, notes). 1 to 120, never more than those lists' days ahead. */
  compliance_due_days?: number;
  /** Clinical notes are needed every this many months for `notes_hcpcs`. 0 is off. */
  notes_every_months?: number;
  notes_hcpcs?: string[];
  /** Send compliance requests on the background pass without a person. */
  compliance_auto?: boolean;
}

export interface TeamInfo {
  key: string;
  name: string;
  does: string;
  /** What it does, one line each. */
  duties: string[];
}

export interface StageInfo {
  key: string;
  label: string;
  sub: string;
  optional: boolean;
}

export interface IntakeOverview {
  hired: boolean;
  /** Whether the organization is paying for the Intake employee. */
  paid: boolean;
  hired_at: string | null;
  settings: IntakeSettings | null;
  team: TeamInfo[];
  stages: StageInfo[];
  levels: Level[];
  document_kinds: Record<string, string>;
  fields: Record<string, string>;
}

export interface ActivityLine {
  id: string;
  case_id: string | null;
  at: string;
  sub: string;
  sub_name: string;
  kind: "done" | "flag" | "info" | "shadow";
  text: string;
}

export interface Member {
  key: string;
  name: string;
  does: string;
  /** What it does, one line each. */
  duties: string[];
  level: Level;
  state: "working" | "idle" | "needs_person";
  doing: string;
  orders: number;
  waiting_on_person: number;
}

export interface Live {
  team: Member[];
  activity: ActivityLine[];
  faxes_today: number;
  in_progress: number;
  needs_you: number;
  no_touch_percent: number | null;
}

/** How sure the Intake employee is, worked out by code from the evidence. */
export type Confidence = "high" | "medium" | "low" | "confirmed";

export interface CaseCard {
  id: string;
  number: string;
  kind: string;
  part: number;
  /** The patient's initials. */
  patient: string;
  stage: string;
  stage_label: string;
  sub: string;
  sub_name: string;
  state: "running" | "needs_person" | "waiting" | "done" | "closed";
  status: string;
  reason: string | null;
  reason_label: string;
  detail: string;
  waiting_for: string;
  shadow: boolean;
  assigned_to: string | null;
  created_at: string;
  updated_at: string;
  /** The order's confidence: the weakest of its critical fields and its steps. */
  confidence: Confidence;
  confidence_reason: string;
  /** Whether the order's patient was found on file, added as new, or not decided yet (empty). */
  patient_match?: PatientMatchKind;
  /** The sorted pages of the order's documents on its own fax. */
  own_pages?: number[];
  /** GF14: the exception category of what the order waits on, when it waits on a person. */
  category_label?: string;
  /** GF15: "Stopped at: ...; waiting on: ...", when the AI stopped at the endpoint. */
  endpoint_words?: string;
}

export type PatientMatchKind = "new" | "existing" | "";

export interface Column {
  key: string;
  label: string;
  /** One page of the column's cards: the first ones, or the ones asked for with `column`. */
  cases: BoardCard[];
  /** How many cards the column has in all, with the filters. */
  total?: number;
  /** Where `cases` starts in the column. */
  offset?: number;
}

/** A card on the order board. The fields after the case card's own are sent by the board
 *  only; a screen that gets an older answer shows the card without them. */
export interface BoardCard extends CaseCard {
  /** When the fax arrived. The order's age counts from here. */
  received_at?: string;
  /** Time since the fax arrived, such as "3 h" or "2 d". */
  age?: string;
  work_status?: string;
  work_status_label?: string;
  /** The fax tag a person gave, as a code, and its label. */
  tag?: string;
  tag_label?: string;
  /** Stages finished, of the stages in this order's process. A stage switched off does
   *  not count. */
  progress_done?: number;
  progress_total?: number;
  /** The patient's full name and date of birth (MM/DD/YYYY), sent only to a person
   *  allowed to see them (W6). Empty for anyone else, who sees `patient` (initials). */
  patient_name?: string;
  patient_dob?: string;
  /** The people's queue its status goes to: the key ("" when Intake works it alone) and name. */
  queue?: string;
  queue_name?: string;
  /** The order's items named, each with its code (P30): the catalogue, the fax's words,
   *  else CMS's short description. Empty before there is an order. */
  item_words?: string;
}

export interface BoardChoice {
  key: string;
  label: string;
}

/** What the board is narrowed to. Kept in the page address so a view can be shared. */
export interface BoardFilters {
  received_from: string;
  received_to: string;
  /** anyone, me, unassigned, or a person's id. */
  assignee: string;
  tags: string[];
  /** Work statuses. Empty means the open ones. */
  statuses: string[];
  confidence: string;
  payers: string[];
  order_types: string[];
  /** any, new or existing. */
  patient: string;
  /** Order or case number, reference, patient name or date of birth. */
  q: string;
  /** People's queue: empty for every queue, "mine" for the queues I work, or a queue's key. */
  queue?: string;
}

export const noBoardFilters: BoardFilters = {
  received_from: "",
  received_to: "",
  assignee: "anyone",
  tags: [],
  statuses: [],
  confidence: "",
  payers: [],
  order_types: [],
  patient: "any",
  q: "",
  queue: "",
};

export interface Board {
  columns: Column[];
  /** How many cards fit the filters. */
  shown?: number;
  /** For each confidence level, and "all", how many orders fit every other filter. */
  confidence_counts?: Record<string, number>;
  statuses?: { key: string; label: string; open: boolean }[];
  payers?: BoardChoice[];
  tags?: BoardChoice[];
  order_types?: BoardChoice[];
  me?: string | null;
  /** Whether this person may give orders to someone else or take them off someone. */
  can_assign_others?: boolean;
  /** The most cards a column's page has. */
  per_column?: number;
}

/** Someone an order can be assigned to: a member allowed to work intake orders. */
export interface Worker {
  user_id: string;
  name: string;
  you: boolean;
}

export interface Workers {
  workers: Worker[];
  can_assign_others: boolean;
}

/** The board's query string: only the filters that narrow it. */
export function boardQuery(filters: BoardFilters): string {
  const query = new URLSearchParams();
  if (filters.received_from) query.set("received_from", filters.received_from);
  if (filters.received_to) query.set("received_to", filters.received_to);
  if (filters.assignee && filters.assignee !== "anyone") query.set("assignee", filters.assignee);
  for (const tag of filters.tags) query.append("tag", tag);
  for (const status of filters.statuses) query.append("status", status);
  if (filters.confidence) query.set("confidence", filters.confidence);
  for (const payer of filters.payers) query.append("payer", payer);
  for (const type of filters.order_types) query.append("order_type", type);
  if (filters.patient && filters.patient !== "any") query.set("patient", filters.patient);
  if (filters.q.trim()) query.set("q", filters.q.trim());
  if (filters.queue) query.set("queue", filters.queue);
  const text = query.toString();
  return text ? `?${text}` : "";
}

export interface Choice {
  key: string;
  label: string;
  /** For a field to confirm: how sure the readings were of it. */
  confidence?: Confidence | null;
  confidence_reason?: string;
}

/** One payer tried for the patient's coverage, best match first. */
export interface Attempt {
  rank: number;
  payer_id: string;
  payer_name: string;
  match_percent: number;
  /** active, not_found, inactive, no_answer or error. */
  result: string;
  /** The result in plain words. */
  result_label: string;
  /** What the match rests on, such as "Name + state + member ID prefix XQB". */
  match_reasons?: string;
}

/** The member ID and group number typed in the eligibility panel. They change the fields
 *  the Patient tab edits. */
export const saveMember = (tenantId: string, caseId: string, member: { member_id: string; group_number: string }) =>
  apiCall<CaseCard>(`${base(tenantId)}/cases/${caseId}/member`, put(member));

/** A check run while the order waited for the doctor's documents. */
export interface AheadCheck {
  stage: string;
  label: string;
  at: string;
  ok: boolean;
  detail: string;
}

export interface NeedsItem {
  id: string;
  case_id: string;
  case_number: string;
  reason: string;
  reason_label: string;
  sub: string;
  sub_name: string;
  stage: string;
  detail: string;
  choices: Choice[];
  state: "open" | "resolved" | "withdrawn";
  assigned_to: string | null;
  created_at: string;
  resolved_at: string | null;
  resolution: string;
  /** For an insurance problem: the payers tried, in order. */
  attempts: Attempt[];
  /** Raised by a check run while the order waits for the doctor. */
  ahead: boolean;
  /** GF14: the exception category (missing information, integration failure, ...). */
  category?: ExceptionCategory;
  category_label?: string;
  /** GF14: a real exception, or an AI reading mistake, a configuration gap or a limit of a
   *  connected system. */
  cause?: ExceptionCause;
  cause_label?: string;
  /** The role the item is for, when one is set (GF15: the person's task after the endpoint). */
  assigned_role?: string;
  due_at?: string | null;
}

export type ExceptionCategory =
  | "missing_information"
  | "conflicting_information"
  | "invalid_documentation"
  | "qualification_failure"
  | "quantity_discrepancy"
  | "temporal_failure"
  | "network_restriction"
  | "authorization_issue"
  | "integration_failure"
  | "configuration_gap"
  | "ai_processing_failure"
  | "human_approval";
export type ExceptionCause = "real_exception" | "ai_mistake" | "configuration_gap" | "integration_limitation";

export interface CategoryCount {
  category: ExceptionCategory;
  label: string;
  count: number;
}
export interface CauseCount {
  cause: ExceptionCause;
  label: string;
  count: number;
}

export interface ReadValue {
  name: string;
  label: string;
  value: string;
  raw: string;
  source: "ai" | "person";
  page: number;
  quote: string;
  /** Left, top, right, bottom, as fractions of the page. */
  box: number[] | null;
  confidence: Confidence;
  confidence_reason: string;
  /** The document reader's score for the line, 0 to 1, when it gave one. */
  ocr: number | null;
  /** For a value a person set: the level the AI had given the field. */
  was: Confidence | null;
  /** Whether a person's value differs from what the AI read. */
  changed: boolean;
  /** The fax `page` is on, when it is not the order's own fax. */
  fax_id?: string | null;
}

export interface PathStep {
  stage: string;
  label: string;
  sub: string;
  sub_name: string;
  state: "done" | "current" | "to_come" | "skipped";
  /** How sure the step was, once it has decided. */
  confidence?: Confidence | null;
  confidence_reason?: string;
}

export interface OrderConfidence {
  level: Confidence;
  reason: string;
  /** How many fields are at each level. */
  high: number;
  medium: number;
  low: number;
  confirmed: number;
}

export interface CalibrationRow {
  level: Confidence;
  fields: number;
  share_percent: number;
  changed: number;
  /** Null when no field was at this level. */
  changed_percent: number | null;
}

export interface OrderItem {
  hcpcs: string;
  units: number;
  diagnoses: string[];
  charge_cents: number | null;
  /** Null when the fee schedule has no line for the item. */
  authorization_required: boolean | null;
  /** A code from the price type list: rental, purchase or maintenance. Empty when not set. */
  price_type: string;
}

/** The type of an order (the matrix "order type x payer x HCPCS"), decided by Intake's code. */
export type OrderKind = "new_setup" | "resupply" | "replacement" | "recertification";

/** Every order type with its words, in the order screens list them. */
export const ORDER_KINDS: [OrderKind, string][] = [
  ["new_setup", "New setup"],
  ["resupply", "Resupply"],
  ["replacement", "Replacement"],
  ["recertification", "Recertification"],
];

export const ORDER_KIND_LABEL: Record<string, string> = Object.fromEntries(ORDER_KINDS);

export interface Order {
  id: string;
  number: string;
  state: string;
  items: OrderItem[];
  new_setup: boolean;
  order_kind: OrderKind;
  /** True when Intake could not decide the type: a person decides it at Review. */
  type_review?: boolean;
  /** A code from the order type list. May be empty. */
  order_type: string;
  /** Why the order is of its type, in one sentence. */
  type_reason: string;
  /** Who decided the type. A person's choice is never changed by Intake. */
  type_by: "intake" | "person" | "";
  length_of_need: number | null;
  physician_name: string;
  physician_npi: string;
  order_date: string;
  signed_date: string;
  payer_id: string;
  authorization_number: string;
  authorization_expires: string;
  same_similar: string;
  external_id: string;
  /** The order's page in the client's own system, when the hand-over learnt it. */
  order_url?: string;
}

export interface Coverage {
  payer_id: string;
  active: boolean;
  covered: boolean | null;
  in_network: boolean | null;
  copay_cents: number | null;
  coinsurance_percent: number | null;
  deductible_remaining_cents: number | null;
  plan_name: string;
  out_of_pocket_remaining_cents: number | null;
  /** Where the answer came from: the payer's system, or a person's phone call. */
  source: "payer" | "phone";
  reference: string;
  recorded_by: string | null;
  recorded_at: string | null;
  /** For a phone verification: who the person spoke to, and when they called. */
  spoke_to: string;
  call_date: string;
  /** Whether the payer's full answer is kept and can be viewed. */
  has_payer_answer: boolean;
  /** The eligibility result `coverage` keeps this as. Null for an order saved before. */
  result_id?: string | null;
  /** The eligibility check in `coverage` the answer came from, when one did. */
  check_id?: string | null;
}

/** The payer's whole eligibility answer, as it came. `answer` is usually JSON text. */
export interface PayerAnswer {
  payer_id: string;
  reference: string;
  answer: string;
}

export interface CaseDetail {
  card: CaseCard;
  /** `fax_id` is set when the pages are on a fax filed on the order later, not its own. */
  documents: { kind: string; label: string; pages: number[]; fax_id?: string | null }[];
  values: ReadValue[];
  missing: string[];
  marks: string[];
  order: Order | null;
  coverage: Coverage | null;
  share_cents: number | null;
  path: PathStep[];
  items: NeedsItem[];
  activity: ActivityLine[];
  fax_received_at: string | null;
  fax_source: string;
  confidence: OrderConfidence;
  /** The payers tried for eligibility, in order. */
  eligibility_attempts: Attempt[];
  /** Checks run while the order waited for the doctor's documents. */
  ahead: AheadCheck[];
}

export interface PageLine {
  text: string;
  box: number[];
  ocr?: number | null;
}

export interface FaxPage {
  number: number;
  lines: PageLine[];
  /** The fax this page is on. The order's own fax comes first. */
  fax_id?: string | null;
}

export interface Fax {
  id: string;
  source: "email" | "upload";
  sender: string;
  received_at: string;
  /** `copy`: set aside because it looks like a copy of an earlier fax (`copy_of`). */
  state: "received" | "sorted" | "failed" | "rejected" | "merged" | "copy";
  page_count: number;
  problem: string;
  priority: string;
  tag: string;
  comment: string;
  assigned_to: string | null;
  reject_reason: string;
  cases: CaseCard[];
  /** The version of the file the fax uses now. Page edits add versions. */
  version?: number;
  /** The fax these pages were split from. */
  split_from?: string | null;
  /** For a fax whose pages were added to another: that fax. */
  merged_into?: string | null;
  /** The inbox's view of the fax. Empty while it is being sorted. */
  kind?: InboxKind | "";
  kind_label?: string;
  status?: InboxStatus;
  /** What will happen or happened to the fax, in one short phrase. */
  outcome?: string;
  /** The queue the fax waits in now, if any. */
  queue?: string | null;
  queue_name?: string;
  /** The subject and body of the email the fax came in: its cover note. */
  subject?: string;
  cover_note?: string;
  copy_of?: string | null;
  copy_of_sender?: string;
  copy_of_received_at?: string | null;
}

export type InboxKind =
  | "new_order"
  | "authorization_reply"
  | "records_request"
  | "signed_form"
  | "remittance"
  | "payer_letter"
  | "marketing_junk"
  | "other";
export type InboxStatus = "new" | "exception" | "processed" | "rejected" | "set_aside";

/** Where one kind of non-order document goes, by the client's name, and its owner. */
export interface InboxQueue {
  kind: string;
  label: string;
  name: string;
  owner: string | null;
}

export interface Inbox {
  faxes: Fax[];
  /** How many faxes of each kind match the search, queue and status. */
  kinds: Record<string, number>;
  /** How many faxes in each status match the search, kind and queue. */
  statuses: Record<string, number>;
  queues: InboxQueue[];
  matched: number;
}

export interface InboxQuery {
  q?: string;
  kind?: string;
  queue?: string;
  status?: string;
}

export interface InboxSettings {
  queues: InboxQueue[];
  /** Days within which a fax with the same sender, pages and words is a copy. 1 to 90. */
  copy_days: number;
}

export interface FileTarget {
  kind: "order" | "patient";
  id: string;
  label: string;
  detail: string;
}

/** One page as a PNG, base64 encoded. */
export interface PageImage {
  number: number;
  image: string;
}

export interface FaxVersion {
  number: number;
  action: "received" | "rotate" | "delete" | "split" | "split_off" | "merge" | "redact" | "undo";
  label: string;
  detail: string;
  page_count: number;
  made_at: string;
  made_by: string | null;
  other_fax_id: string | null;
  /** The newest version: the file the fax uses now. */
  current: boolean;
  /** From before a redaction: opening it needs `documents.originals.see`. */
  restricted?: boolean;
}

export interface FaxVersions {
  fax: Fax;
  /** Newest first. */
  versions: FaxVersion[];
  can_undo: boolean;
  /** Taking back a redaction is for an owner or admin. */
  undo_needs_admin: boolean;
  /** After a split: the new fax. */
  new_fax?: Fax | null;
}

/** An area as fractions of the page, from the top left. */
export interface PageArea {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface Requirement {
  /** `question`: a plain-English yes or no question, answered only from proof on a page. */
  kind: "document" | "field" | "finding" | "signed_within_days" | "question";
  key: string;
  label: string;
  days: number;
  /** The HCPCS codes it is limited to. Absent or empty: every code of the rule set. */
  codes?: string[];
  /** The order types it is limited to. Absent or empty: every order type. */
  order_types?: string[];
  /** For a field or a finding: what its value must be. Kept as it came. */
  criterion?: Record<string, unknown> | null;
  /** For a field, a finding or a question: the document kinds whose pages may satisfy it.
   *  Absent or empty: any document. */
  evidence?: string[];
}

export interface RuleSet {
  id: string;
  source: "medicare" | "client";
  hcpcs: string;
  payer_id: string;
  version: number;
  name: string;
  requirements: Requirement[];
  /** False for an older version, kept so past results can be traced. */
  current: boolean;
}

export interface FeeLine {
  payer_id: string;
  hcpcs: string;
  charge_cents: number;
  authorization_required: boolean;
  begins: string;
  ends: string;
  max_units: number;
  /** A code from the price type list. Empty when not set. */
  price_type: string;
}

export interface Payer {
  payer_id: string;
  name: string;
  aliases: string[];
  route: "" | "availity" | "portal" | "fax" | "call";
  medicare: boolean;
  phone: string;
  fax: string;
  /** Where claims are sent, as written on an envelope. */
  claims_address: string;
  /** The payer's website or provider portal. */
  website: string;
  notes: string;
  /** An inactive payer is kept for old orders but no longer matched to a fax. */
  active: boolean;
}

/** Who added a directory entry: a person, or Intake from a fax. */
export type DirectorySource = "person" | "intake";

/** A doctor as a person enters it. The server checks the NPI's check digit. */
export interface DoctorInput {
  first_name: string;
  last_name: string;
  credential: string;
  npi: string;
  specialty: string;
  phone: string;
  fax: string;
  email: string;
  line1: string;
  line2: string;
  city: string;
  state: string;
  zip: string;
  practice_name: string;
  notes: string;
}

export interface Doctor extends DoctorInput {
  id: string;
  /** An inactive doctor is not offered when choosing one, but stays on old orders. */
  active: boolean;
  source: DirectorySource;
  /** The name with the credential and the NPI, for a list. */
  label: string;
  created_at: string;
  created_by: string | null;
  updated_at: string;
  updated_by: string | null;
}

export interface FacilityInput {
  name: string;
  /** From the facility type list. */
  kind: string;
  npi: string;
  phone: string;
  fax: string;
  line1: string;
  line2: string;
  city: string;
  state: string;
  zip: string;
  notes: string;
}

export interface Facility extends FacilityInput {
  id: string;
  /** Whether the place offers emergency services (the registration's location search). */
  emergency_services?: boolean;
  /** The self-pay price quoted at the place, in cents; null when none is quoted. */
  price_cents?: number | null;
  active: boolean;
  source: DirectorySource;
  label: string;
  created_at: string;
  created_by: string | null;
  updated_at: string;
  updated_by: string | null;
}

export interface DirectorySearch {
  /** Name, practice or city, or NPI, phone or fax digits. */
  q?: string;
  inactive?: boolean;
  limit?: number;
  offset?: number;
}

export interface OpportunityRule {
  icd_prefix: string;
  suggestion: string;
}

export interface Opportunities {
  rules: OpportunityRule[];
  found: { id: string; case_id: string; suggestion: string; created_at: string }[];
}

export interface Numbers {
  days: number;
  faxes: number;
  faxes_by_email: number;
  faxes_uploaded: number;
  cases: number;
  new_patients: number;
  existing_patients: number;
  finished: number;
  needed_a_person: number;
  fields_corrected: number;
  waiting_now: number;
  by_day: [string, number][];
  /** For each level the AI gave a field, how often a person later changed it. */
  calibration: CalibrationRow[];
  /** Fields a person set or confirmed. */
  fields_confirmed: number;
  /** GF14: the items that needed a person, by exception category and by cause. */
  by_category?: CategoryCount[];
  by_cause?: CauseCount[];
}

const base = (tenantId: string) => `/tenants/${tenantId}/intake`;
// The API client sends `body` as JSON itself, so it is passed as the object.
export const post = (body?: unknown) => ({ method: "POST", body });
export const put = (body: unknown) => ({ method: "PUT", body });

export const fetchIntake = (tenantId: string) => apiCall<IntakeOverview>(base(tenantId));
export const hireIntake = (tenantId: string) => apiCall<IntakeOverview>(`${base(tenantId)}/hire`, post());
export const saveIntakeSettings = (tenantId: string, settings: IntakeSettings) =>
  apiCall<IntakeOverview>(`${base(tenantId)}/settings`, put(settings));

export const fetchLive = (tenantId: string) => apiCall<Live>(`${base(tenantId)}/live`);
/** The board, filtered and searched on the server. */
export const fetchBoard = (tenantId: string, filters: BoardFilters = noBoardFilters, page: BoardPage = {}) =>
  apiCall<Board>(`${base(tenantId)}/board${withPage(boardQuery(filters), page)}`);

/** A page of the board: every column's first `per_column` cards, or one column's cards from
 *  `offset` ("Show more"). */
export interface BoardPage {
  per_column?: number;
  column?: string;
  offset?: number;
}

/** The most cards one call asks for. */
export const MAX_PAGE = 500;

/** A query string with paging parameters added to it. */
export function withPage(query: string, page: { [key: string]: string | number | undefined } | BoardPage | WorkView): string {
  const params = new URLSearchParams(query.startsWith("?") ? query.slice(1) : query);
  for (const [key, value] of Object.entries(page) as [string, string | number | undefined][]) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

/** The board with some columns shown further: `wanted` is how many cards each of those
 *  columns should show. Their cards are asked for column by column, in pages of at most
 *  `MAX_PAGE`, and put in place of the first page. */
export async function fetchBoardShown(
  tenantId: string,
  filters: BoardFilters,
  wanted: Record<string, number>,
): Promise<Board> {
  const board = await fetchBoard(tenantId, filters);
  const columns = await Promise.all(
    board.columns.map(async (column) => {
      const want = Math.min(wanted[column.key] ?? 0, column.total ?? 0);
      if (want <= column.cases.length) return column;
      const cases: BoardCard[] = [];
      for (let offset = 0; offset < want; offset += MAX_PAGE) {
        const page = await fetchBoard(tenantId, filters, {
          column: column.key,
          offset,
          per_column: Math.min(MAX_PAGE, want - offset),
        });
        // An order that moved between two pages is shown once.
        const seen = new Set(cases.map((card) => card.id));
        for (const card of page.columns.find((found) => found.key === column.key)?.cases ?? []) {
          if (!seen.has(card.id)) cases.push(card);
        }
      }
      return { ...column, cases, offset: 0 };
    }),
  );
  return { ...board, columns };
}
/** Who an order can be assigned to. */
export const fetchWorkers = (tenantId: string) => apiCall<Workers>(`${base(tenantId)}/workers`);
/** Assign several orders at once. `userId` null takes them off whoever has them. */
export const assignCases = (tenantId: string, caseIds: string[], userId: string | null) =>
  apiCall<{ cases: CaseCard[] }>(`${base(tenantId)}/board/assign`, post({ case_ids: caseIds, user_id: userId }));

/** The board's filters as a saved view keeps them: the keys of the board's query, lists for
 *  the repeated ones. Never the search text. */
export type BoardViewFilters = Record<string, string | string[]>;

/** A saved view of the board, kept on the server. Only its owner (`mine`) changes it. */
export interface BoardView {
  id: string;
  name: string;
  filters: BoardViewFilters;
  /** The whole team sees it; read-only for everyone but its owner. */
  shared: boolean;
  mine: boolean;
  created_at: string;
  updated_at: string;
}

export interface BoardViews {
  /** Yours first, then the team's shared views. */
  views: BoardView[];
  max_views?: number;
  max_name?: number;
}

export interface BoardViewChange {
  name?: string;
  filters?: BoardViewFilters;
  shared?: boolean;
}

const views = (tenantId: string) => `${base(tenantId)}/board/views`;
export const fetchBoardViews = (tenantId: string) => apiCall<BoardViews>(views(tenantId));
export const createBoardView = (tenantId: string, view: { name: string; filters: BoardViewFilters; shared: boolean }) =>
  apiCall<BoardView>(views(tenantId), post(view));
export const updateBoardView = (tenantId: string, viewId: string, change: BoardViewChange) =>
  apiCall<BoardView>(`${views(tenantId)}/${viewId}`, { method: "PATCH", body: change });
export const deleteBoardView = (tenantId: string, viewId: string) =>
  apiCall<BoardViews>(`${views(tenantId)}/${viewId}`, { method: "DELETE" });
/** Views once kept in this browser, moved to the server once. */
export const importBoardViews = (tenantId: string, found: { name: string; filters: BoardViewFilters }[]) =>
  apiCall<BoardViews>(`${views(tenantId)}/import`, post({ views: found }));
export const fetchCase = (tenantId: string, caseId: string) =>
  apiCall<CaseDetail>(`${base(tenantId)}/cases/${caseId}`);
export const fetchCasePages = (tenantId: string, caseId: string) =>
  apiCall<{ pages: FaxPage[] }>(`${base(tenantId)}/cases/${caseId}/pages`).then((found) => found.pages);
/** The payer's full answer, read from `coverage` by the eligibility result the order's
 *  coverage is. An order saved before the coverage moved there has no result id: its
 *  answer is still read from Intake's route. */
export const fetchPayerAnswer = (tenantId: string, caseId: string, coverage?: Pick<Coverage, "payer_id" | "reference" | "result_id"> | null) => {
  const resultId = coverage?.result_id;
  if (!coverage || !resultId) return apiCall<PayerAnswer>(`${base(tenantId)}/cases/${caseId}/payer-answer`);
  return shared("coverage.see", "the payer's answer", () =>
    getCoveragePayerAnswerApiV1TenantsTenantIdCoverageEligibilityResultsResultIdPayerAnswerGet(tenantId, resultId),
  ).then((found): PayerAnswer => ({ payer_id: coverage.payer_id, reference: coverage.reference, answer: found.answer }));
};
export const markSetupDone =(tenantId: string, caseId: string) =>
  apiCall<CaseDetail>(`${base(tenantId)}/cases/${caseId}/setup-done`, post());

export const fetchFaxes = (tenantId: string) =>
  apiCall<{ faxes: Fax[] }>(`${base(tenantId)}/faxes`).then((found) => found.faxes);
/** The inbox: the newest faxes with their kind, searched and filtered by the server. */
export const fetchInbox = (tenantId: string, query: InboxQuery = {}) => {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) if (value) params.set(key, value);
  const tail = params.toString();
  return apiCall<Inbox>(`${base(tenantId)}/faxes${tail ? `?${tail}` : ""}`);
};
export const fetchInboxSettings = (tenantId: string) => apiCall<InboxSettings>(`${base(tenantId)}/inbox/settings`);
export const saveInboxSettings = (tenantId: string, settings: InboxSettings) =>
  apiCall<InboxSettings>(`${base(tenantId)}/inbox/settings`, put(settings));
/** Open orders and patients a document can be filed on. */
export const findFileTargets = (tenantId: string, q: string) =>
  apiCall<{ targets: FileTarget[] }>(`${base(tenantId)}/inbox/targets?q=${encodeURIComponent(q)}`).then(
    (found) => found.targets,
  );
/** A fax set aside as a copy is not one: it is sorted now. */
export const releaseCopy = (tenantId: string, faxId: string) =>
  apiCall<{ cases: CaseCard[] }>(`${base(tenantId)}/faxes/${faxId}/not-a-copy`, post()).then((found) => found.cases);
/** Take a fax back from junk; a person then says what it is. */
export const takeBackJunk = (tenantId: string, caseId: string) =>
  apiCall<{ cases: CaseCard[] }>(`${base(tenantId)}/inbox/${caseId}/take-back`, post()).then((found) => found.cases);
export const uploadFax = (tenantId: string, file: { name: string; content_type: string; data: string }) =>
  apiCall<{ cases: CaseCard[] }>(`${base(tenantId)}/faxes`, post(file)).then((found) => found.cases);

/** One page of Needs you, oldest first, and how many items are open in all. */
export interface NeedsPage {
  items: NeedsItem[];
  total?: number;
  offset?: number;
  limit?: number;
  /** GF14: every open item by category, whatever the filter. */
  by_category?: CategoryCount[];
}

/** A page of the open items. `cases` narrows it to the items on those orders. */
export const fetchNeedsPage = (
  tenantId: string,
  page: { offset?: number; limit?: number; cases?: string[]; categories?: ExceptionCategory[] } = {},
) => {
  const params = new URLSearchParams();
  if (page.offset) params.set("offset", String(page.offset));
  if (page.limit) params.set("limit", String(page.limit));
  for (const id of page.cases ?? []) params.append("case", id);
  for (const category of page.categories ?? []) params.append("category", category);
  const text = params.toString();
  return apiCall<NeedsPage>(`${base(tenantId)}/needs${text ? `?${text}` : ""}`);
};

/** The open items on these orders (at most `MAX_PAGE`). */
export const fetchNeeds = (tenantId: string, cases: string[]) =>
  fetchNeedsPage(tenantId, { cases, limit: MAX_PAGE }).then((found) => found.items);
export const resolveNeed = (
  tenantId: string,
  itemId: string,
  answer: { action: string; values?: Record<string, string>; note?: string },
) => apiCall<CaseDetail>(`${base(tenantId)}/needs/${itemId}/resolve`, post(answer));

/* The qualification rules are the `rules` module's rule sets of Intake's two kinds: the
 * base (Medicare) rules and the client's own, each scoped by item code and payer. */
const RULES_OWNER = "intake";
const RULE_KIND: Record<RuleSet["source"], string> = { medicare: "qualification_base", client: "qualification_client" };

const requirementsOf = (body: RulesRuleSetModel["body"]): Requirement[] => {
  const listed = (body as { requirements?: unknown }).requirements;
  return Array.isArray(listed) ? (listed as Requirement[]).map((item) => ({ ...item, days: item.days ?? 0 })) : [];
};
const ruleSetOf = (shared: RulesRuleSetModel): RuleSet => ({
  id: shared.id,
  source: shared.kind === RULE_KIND.medicare ? "medicare" : "client",
  hcpcs: shared.scope.item_code ?? "",
  payer_id: shared.scope.payer_id ?? "",
  version: shared.version,
  name: shared.name,
  requirements: requirementsOf(shared.body),
  current: true,
});
const before = (left: string, right: string) => (left < right ? -1 : left > right ? 1 : 0);

/** The rule sets in force today, of both kinds, as Intake listed them: by item code, payer,
 *  source, newest version first. */
export async function fetchRules(tenantId: string): Promise<RuleSet[]> {
  const kinds = [RULE_KIND.medicare, RULE_KIND.client];
  const pages = await Promise.all(
    kinds.map((kind) => shared("rules.see", "the rules", () => listCurrentRuleSetsApiV1TenantsTenantIdRulesCurrentGet(tenantId, { owner: RULES_OWNER, kind }))),
  );
  return pages
    .flatMap((page) => page.rule_sets.map(ruleSetOf))
    .sort((a, b) => before(a.hcpcs, b.hcpcs) || before(a.payer_id, b.payer_id) || before(a.source, b.source) || b.version - a.version);
}

/** Saving adds the client's next version and approves it at once, from today, as saving
 *  on this screen always made the rules apply. */
export const saveRuleSet = (
  tenantId: string,
  rule: { hcpcs: string; payer_id: string; name: string; requirements: Requirement[] },
) =>
  shared("rules.approve", "saving the rules", () =>
    addApprovedRuleSetApiV1TenantsTenantIdRulesRuleSetsApprovedPost(tenantId, {
      owner: RULES_OWNER,
      kind: RULE_KIND.client,
      scope: rule.payer_id.trim() ? { item_code: rule.hcpcs, payer_id: rule.payer_id.trim() } : { item_code: rule.hcpcs },
      body: { requirements: rule.requirements },
      name: rule.name.trim(),
    }),
  ).then(() => fetchRules(tenantId));

export const fetchFeeLines = (tenantId: string) =>
  apiCall<{ lines: FeeLine[] }>(`${base(tenantId)}/fee-lines`).then((found) => found.lines);
export const saveFeeLines = (tenantId: string, lines: FeeLine[]) =>
  apiCall<{ lines: FeeLine[] }>(`${base(tenantId)}/fee-lines`, put({ lines })).then((found) => found.lines);


/* ---- shared modules' routes (wave 2, step 5) ----
 * The doctors and facilities are the `directory` module's people and places, and the
 * payers offered in a picker are `coverage`'s. The generated client calls their routes;
 * the answers are put back in the shapes these screens already use. A refusal for want of
 * the module's permission is a `NoAccessError` (see `access.ts`). */

const directorySource = (source: string): DirectorySource => (source === "intake" ? "intake" : "person");
const doctorOf = (person: DirectoryPersonModel): Doctor => ({ ...person, source: directorySource(person.source) });
const facilityOf = (place: DirectoryPlaceModel): Facility => ({ ...place, source: directorySource(place.source) });

/** Only what the search asks for, as the old routes took it. */
const directoryParams = (search: DirectorySearch) => ({
  ...(search.q?.trim() ? { q: search.q.trim() } : {}),
  ...(search.inactive ? { inactive: true } : {}),
  ...(search.limit ? { limit: search.limit } : {}),
  ...(search.offset ? { offset: search.offset } : {}),
});

const seeDirectory = <T>(what: string, call: () => Promise<T>) => shared("directory.see", what, call);
const changeDirectory = <T>(what: string, call: () => Promise<T>) => shared("directory.change", what, call);

export const fetchDoctors = (tenantId: string, search: DirectorySearch = {}) =>
  seeDirectory("the doctors", () => listDirectoryPeopleApiV1TenantsTenantIdDirectoryPeopleGet(tenantId, directoryParams(search))).then(
    (found) => ({ doctors: found.people.map(doctorOf), total: found.total }),
  );
export const addDoctor = (tenantId: string, doctor: DoctorInput) =>
  changeDirectory("adding doctors", () => addDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePost(tenantId, doctor)).then(doctorOf);
export const saveDoctor = (tenantId: string, id: string, doctor: DoctorInput) =>
  changeDirectory("changing doctors", () => changeDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdPut(tenantId, id, doctor)).then(
    doctorOf,
  );
export const setDoctorActive = (tenantId: string, id: string, active: boolean) =>
  changeDirectory(active ? "reactivating doctors" : "deactivating doctors", () =>
    active
      ? reactivateDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdReactivatePost(tenantId, id)
      : deactivateDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdDeactivatePost(tenantId, id),
  ).then(doctorOf);

export const fetchFacilities = (tenantId: string, search: DirectorySearch = {}) =>
  seeDirectory("the facilities", () => listDirectoryPlacesApiV1TenantsTenantIdDirectoryPlacesGet(tenantId, directoryParams(search))).then(
    (found) => ({ facilities: found.places.map(facilityOf), total: found.total }),
  );
export const addFacility = (tenantId: string, facility: FacilityInput) =>
  changeDirectory("adding facilities", () => addDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPost(tenantId, facility)).then(facilityOf);
export const saveFacility = (tenantId: string, id: string, facility: FacilityInput) =>
  changeDirectory("changing facilities", () => changeDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdPut(tenantId, id, facility)).then(
    facilityOf,
  );
export const setFacilityActive = (tenantId: string, id: string, active: boolean) =>
  changeDirectory(active ? "reactivating facilities" : "deactivating facilities", () =>
    active
      ? reactivateDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdReactivatePost(tenantId, id)
      : deactivateDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdDeactivatePost(tenantId, id),
  ).then(facilityOf);

const payerRoutes: readonly Payer["route"][] = ["", "availity", "portal", "fax", "call"];
const payerOf = (payer: CoveragePayerModel): Payer => {
  const { source: _source, route, ...rest } = payer;
  return { ...rest, route: payerRoutes.find((known) => known === route) ?? "" };
};
/** The most payers one page of the coverage route gives. */
const PAYER_PAGE = 200;

/** By name, ignoring case, as Intake's route gave them. */
const byName = (payers: Payer[]) => payers.sort((a, b) => before(a.name.toLowerCase(), b.name.toLowerCase()));

async function everyPayer(tenantId: string, inactive: boolean): Promise<Payer[]> {
  const found: Payer[] = [];
  for (let offset = 0; ; offset += PAYER_PAGE) {
    const page = await shared("coverage.see", "the payers", () =>
      listCoveragePayersApiV1TenantsTenantIdCoveragePayersGet(tenantId, {
        ...(inactive ? { inactive: true } : {}),
        limit: PAYER_PAGE,
        ...(offset ? { offset } : {}),
      }),
    );
    found.push(...page.payers.map(payerOf));
    if (page.payers.length === 0 || offset + page.payers.length >= page.total) break;
  }
  return byName(found);
}

/** The active payers, by name, to choose from on an order or a "Needs you" item. Read a
 *  page at a time from `coverage`, which pages its list. */
export const fetchActivePayers = (tenantId: string) => everyPayer(tenantId, false);

/** Every payer, inactive ones too, by name: the Fee schedule's payer list. */
export const fetchPayers = (tenantId: string) => everyPayer(tenantId, true);

/** Save the Fee schedule's whole payer list at once, through `coverage`. */
export const savePayers = (tenantId: string, payers: Payer[]) =>
  shared("coverage.change", "changing the payers", () =>
    saveCoveragePayersApiV1TenantsTenantIdCoveragePayersPut(tenantId, {
      payers: payers.map((payer) => ({
        payer_id: payer.payer_id,
        name: payer.name,
        aliases: payer.aliases,
        route: payer.route,
        medicare: payer.medicare,
        phone: payer.phone,
        fax: payer.fax,
        claims_address: payer.claims_address,
        website: payer.website,
        notes: payer.notes,
        active: payer.active,
        auth_fax: payer.auth_fax ?? "",
        appeal_days: payer.appeal_days ?? 60,
      })),
    }),
  ).then((found) => byName(found.payers.map(payerOf)));

export const fetchOpportunities = (tenantId: string) =>
  apiCall<Opportunities>(`${base(tenantId)}/opportunities`);
export const saveOpportunityRules = (tenantId: string, rules: OpportunityRule[]) =>
  apiCall<Opportunities>(`${base(tenantId)}/opportunities/rules`, put({ rules }));
export const dismissOpportunity = (tenantId: string, id: string) =>
  apiCall<Opportunities>(`${base(tenantId)}/opportunities/${id}/dismiss`, post());

export const fetchNumbers = (tenantId: string, days: number) =>
  apiCall<Numbers>(`${base(tenantId)}/numbers?days=${days}`);

export interface ListOption {
  code: string;
  label: string;
  /** False for a value kept for old records but no longer offered. */
  active: boolean;
}

export interface DropdownList {
  /** The module the list belongs to. A list is changed by its owner and key. */
  owner?: string;
  key: string;
  label: string;
  group: string;
  origin: "existing" | "partial" | "standard" | "empty";
  /** Where the starting values came from, in words. */
  note: string;
  /** Whether this organization changed the list. */
  changed: boolean;
  options: ListOption[];
}

export interface Lists {
  groups: string[];
  lists: DropdownList[];
}

/* The lists belong to the `reference` module. The view `intake` is every list Intake's
 * screens show, its own and other modules', in its order and groups. Any member may look;
 * changing a list needs `reference.lists.change`. */
const origins: readonly DropdownList["origin"][] = ["existing", "partial", "standard", "empty"];
const listOf = (list: ReferenceList): DropdownList => ({
  owner: list.owner,
  key: list.key,
  label: list.label,
  group: list.group,
  origin: origins.find((known) => known === list.origin) ?? "empty",
  note: list.note,
  changed: list.changed,
  options: list.options.map((option) => ({ code: option.code, label: option.label, active: option.active ?? true })),
});

export const fetchLists = (tenantId: string): Promise<Lists> =>
  getReferenceViewApiV1TenantsTenantIdReferenceViewsNameGet(tenantId, "intake").then((found) => ({
    groups: found.groups,
    lists: found.lists.map(listOf),
  }));

/** The list's owner, from the list itself, or from the view when only the key is known. */
async function ownerOf(tenantId: string, list: Pick<DropdownList, "key" | "owner">): Promise<string> {
  if (list.owner) return list.owner;
  const found = (await fetchLists(tenantId)).lists.find((item) => item.key === list.key);
  return found?.owner ?? "intake";
}

export const saveList = async (tenantId: string, list: Pick<DropdownList, "key" | "owner">, options: ListOption[]) => {
  const owner = await ownerOf(tenantId, list);
  await shared("reference.lists.change", "changing the lists", () =>
    saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut(tenantId, owner, list.key, { options }),
  );
  return fetchLists(tenantId);
};
export const resetList = async (tenantId: string, list: Pick<DropdownList, "key" | "owner">) => {
  const owner = await ownerOf(tenantId, list);
  await shared("reference.lists.change", "changing the lists", () =>
    resetReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyDelete(tenantId, owner, list.key),
  );
  return fetchLists(tenantId);
};

/** A patient's page, reached from a signed link. Nobody is signed in. */
export interface PatientPageInfo {
  purpose: "register" | "schedule" | "feedback";
  practice: string;
  open: boolean;
  /* ---- the patient's steps (batch 4). Absent or empty on a feedback link. ---- */
  /** The client's phone, for "Questions? Call us". */
  phone?: string;
  progress?: PatientProgress;
  /** Where the order stands, in plain words. Nothing clinical. */
  progress_label?: string;
  /** The steps this client uses, in order. A step the client switched off is absent. */
  steps?: PatientStep[];
  /** `expired` when the link is past its time, `stopped` when the order is closed or
   *  cancelled. The page then shows nothing of the order. */
  link_state?: "" | "expired" | "stopped";
}

export type PatientProgress = "received" | "waiting_on_doctor" | "checking_insurance" | "ready" | "scheduled";

export interface PatientStep {
  key: "confirm" | "paperwork" | "card" | "setup" | "payment";
  label: string;
  /** `info`: nothing to do here, such as paying at the setup. */
  state: "todo" | "done" | "info";
  /** About how long the step takes. 0 when there is nothing to do. */
  minutes?: number;
}

/** A document the patient signs. `version` names the exact words shown. */
export interface PatientPaper {
  kind: string;
  title: string;
  text: string;
  version: string;
  /** True while the client still uses the built-in sample wording. */
  sample: boolean;
  signed_at: string | null;
}

export interface PatientAppointment {
  kind: "home" | "clinic" | string;
  kind_label: string;
  day: string;
  time: string;
  starts_at: string;
  status: "requested" | "confirmed";
}

export interface PatientSlot {
  starts_at: string;
  ends_at: string;
  /** The local date, like 2026-12-01. */
  date: string;
  /** Like "Tuesday, December 1". */
  day: string;
  /** Like "10:00 AM to 12:00 PM". */
  time: string;
}

export interface PatientEstimate {
  /** A rental line says "rental, month 1", with the patient's share of that month. */
  lines: { label: string; cents: number; rental?: boolean; patient_cents?: number | null }[];
  insurance_cents: number;
  patient_cents: number;
  /** The share was cut to what is left of the out-of-pocket limit. */
  capped: boolean;
  /** "allowed" or "billed": what the estimate was worked out from. */
  basis?: string;
  /** The basis in words, shown with the estimate. */
  basis_label?: string;
}

export type PayChoice = "full" | "plan" | "after_setup";

/** The words the patient accepts before a card is saved for later charges. */
export interface PatientAgreement {
  kind: "plan" | "after_setup" | "rental";
  title: string;
  text: string;
  /** The hash of the words; accepting names it. */
  version: string;
}

/** What was set up with a saved card: only its brand, last four digits and expiry. */
export interface PatientArrangement {
  choice: PayChoice;
  status: "waiting_card" | "active" | "completed" | "stopped";
  keep_card: boolean;
  /** The payment provider's page where the card is saved, until it is. */
  url: string;
  charges: { kind: string; number: number; amount_cents: number; due_on: string | null; status: string }[];
  brand: string;
  last4: string;
  expiry: string;
  rental_month_cents: number;
  rental_status: string;
  rental_next_on: string | null;
  stop_reason: string;
  /** A plan or the monthly rental is active: the patient may stop future charges. */
  can_stop?: boolean;
  /** What stopping does, shown before the patient confirms. */
  stop_text?: string;
}

export interface PatientPayment {
  /** False when the client takes payment at the setup. */
  available: boolean;
  status: "none" | "pending" | "paid" | "failed" | "expired";
  amount_cents: number | null;
  /** The payment provider's page. */
  url: string;
  /** The ways to pay with a card saved on the provider's page. Empty: as before. */
  choices?: PayChoice[];
  /** The plan's payments, the first today. */
  plan_cents?: number[];
  /** The estimated share of a rental month: the card may be kept on file for it. */
  rental_month_cents?: number | null;
  agreements?: PatientAgreement[];
  arranged?: PatientArrangement | null;
}

/** What the patient sees once the date of birth matched. */
export interface PatientDetail {
  page: PatientPageInfo;
  first_name: string;
  codes: string[];
  doctor: string;
  insurance: string;
  papers: PatientPaper[];
  card: ("front" | "back")[];
  appointment: PatientAppointment | null;
  slots: PatientSlot[];
  clinic_address: string;
  home_address: string;
  estimate: PatientEstimate | null;
  payment: PatientPayment;
  /** For "Confirm your info": the name on the order. */
  full_name?: string;
  /** The member ID masked: "ending in 1234". */
  member_id?: string;
  /** True when the patient may answer our text (texting set up, consent on file). */
  reply_by_text?: boolean;
}

/** One step on the patient's page. Every call carries the date of birth again. */
export function sendPatientStep(
  tenantId: string,
  caseId: string,
  purpose: string,
  signature: PatientLink,
  step: "verify" | "sign" | "card" | "setup" | "pay" | "stop-charges",
  body: { birth_date: string } & Record<string, unknown>,
) {
  const { path, query } = patientBase(tenantId, caseId, purpose, signature);
  return apiCall<PatientDetail>(`${path}/${step}${query}`, post(body));
}

/** The signed part of a patient link: the signature `s`, and `e`, when the link stops
 *  working. A link from before links carried an expiry has no `e`. */
export type PatientLink = string | { s: string; e?: string };

const patientBase = (tenantId: string, caseId: string, purpose: string, signature: PatientLink) => {
  const link = typeof signature === "string" ? { s: signature, e: "" } : signature;
  return {
    path: `/public/intake/${tenantId}/${caseId}/${purpose}`,
    query: `?s=${encodeURIComponent(link.s)}${link.e ? `&e=${encodeURIComponent(link.e)}` : ""}`,
  };
};

export function fetchPatientPage(tenantId: string, caseId: string, purpose: string, signature: PatientLink) {
  const { path, query } = patientBase(tenantId, caseId, purpose, signature);
  return apiCall<PatientPageInfo>(`${path}${query}`);
}

export function sendPatientAnswer(
  tenantId: string,
  caseId: string,
  purpose: string,
  signature: PatientLink,
  answer: Record<string, unknown>,
) {
  const { path, query } = patientBase(tenantId, caseId, purpose, signature);
  return apiCall<{ done: boolean }>(`${path}/${purpose}${query}`, post(answer));
}

/** The fuller records a person edits. The server checks every rule again. */
export interface AddressRecord {
  kind: string;
  line1: string;
  line2: string;
  city: string;
  state: string;
  zip: string;
  county: string;
  notes: string;
  active: boolean;
}

export interface ContactRecord {
  kind: string;
  relationship: string;
  first_name: string;
  last_name: string;
  mobile: string;
  phone: string;
  email: string;
  notes: string;
  active: boolean;
}

export interface InsuranceRecord {
  kind: string;
  policy_number: string;
  payer_id: string;
  payer_name: string;
  relationship: string;
  starts: string;
  ends: string;
  group_number: string;
  plan_type: string;
  plan_number: string;
  insured_first_name: string;
  insured_last_name: string;
  insured_dob: string;
  insured_gender: string;
  eligibility_status: string;
  eligibility_method: string;
  covered_percent: number | null;
  deductible_cents: number | null;
  deductible_met_cents: number | null;
  copay_cents: number | null;
  out_of_pocket_cents: number | null;
  out_of_pocket_met_cents: number | null;
  plan_network: string;
  notes: string;
}

export interface PatientRecord {
  first_name: string;
  middle_name: string;
  last_name: string;
  title: string;
  suffix: string;
  dob: string;
  gender: string;
  status: string;
  marital_status: string;
  legacy_id: string;
  language: string;
  contact_methods: string[];
  mobile: string;
  phone: string;
  work_phone: string;
  email: string;
  do_not_disturb: boolean;
  death_date: string;
  race: string;
  ethnicity: string;
  weight_lbs: number | null;
  height_ft: number | null;
  height_in: number | null;
  custom: string;
  address: string;
  address2: string;
  city: string;
  state: string;
  zip: string;
  county: string;
  time_zone: string;
  addresses: AddressRecord[];
  contacts: ContactRecord[];
  insurances: InsuranceRecord[];
}

export interface OrderItemRecord {
  hcpcs: string;
  units: number;
  diagnoses: string[];
  charge_cents: number | null;
  authorization_required: boolean | null;
  price_type: string;
  modifiers: string[];
  notes: string;
}

export interface OrderRecord {
  number: string;
  state: string;
  new_setup: boolean;
  /** The order's type. Sent back to set it; empty while a person has not chosen one Intake could not decide. */
  order_kind?: OrderKind | "";
  /** Read only: true when Intake could not decide the type. */
  type_review?: boolean;
  /** Read only: why the order is of its type. The server keeps its own. */
  type_reason: string;
  /** Read only: who decided the type. */
  type_by: "intake" | "person" | "";
  physician_name: string;
  physician_npi: string;
  order_date: string;
  signed_date: string;
  payer_id: string;
  items: OrderItemRecord[];
  order_type: string;
  sub_order_type: string;
  priority: string;
  referral_source: string;
  legacy_id: string;
  setup_date: string;
  date_needed: string;
  delivery_type: string;
  fulfilment_method: string;
  place_of_service: string;
  length_of_need: number | null;
  rendering_provider_name: string;
  rendering_provider_npi: string;
  facility_name: string;
  physician_phone: string;
  physician_fax: string;
  delivery_address: AddressRecord;
  /** The ordering doctor's directory entry, when chosen from it. Empty when typed by hand. */
  doctor_id: string;
  /** The facility's directory entry, when chosen from it. */
  facility_id: string;
  facility_npi: string;
  scheduling_instructions: string;
  delivery_instructions: string;
  pending_information: string[];
  service_rejection: string;
  referral_rejection: string;
}

export interface CaseRecord {
  patient: PatientRecord | null;
  order: OrderRecord | null;
  bmi: number | null;
}

export const fetchRecord = (tenantId: string, caseId: string) =>
  apiCall<CaseRecord>(`${base(tenantId)}/cases/${caseId}/record`);
export const savePatient = (tenantId: string, caseId: string, patient: PatientRecord) =>
  apiCall<CaseRecord>(`${base(tenantId)}/cases/${caseId}/patient`, put(patient));
export const saveOrder = (tenantId: string, caseId: string, order: OrderRecord) =>
  apiCall<CaseRecord>(`${base(tenantId)}/cases/${caseId}/order`, put(order));

export interface Note {
  id: string;
  case_id: string;
  case_number: string;
  kind: string;
  reason: string;
  severity: string;
  text: string;
  state: "open" | "closed";
  assigned_to: string | null;
  needed_by: string;
  created_by: string;
  created_at: string;
  closed_at: string | null;
}

export interface NewNote {
  text: string;
  kind: string;
  reason: string;
  severity: string;
  assigned_to: string | null;
  needed_by: string;
}

/* The notes on an order are the `workqueue` module's notes on the Intake case. */
const CASE_RECORD = "intake_case";
const NOTE_PAGE = 200;

const noteOf = (note: WorkNoteModel): Note => ({
  id: note.id,
  case_id: note.record_id,
  case_number: "",
  kind: note.kind,
  reason: note.reason,
  severity: note.severity,
  text: note.text,
  state: note.state === "closed" ? "closed" : "open",
  assigned_to: note.assigned_to,
  needed_by: note.needed_by,
  created_by: note.created_by,
  created_at: note.created_at,
  closed_at: note.closed_at,
});

/** A date as typed (MM/DD/YYYY or YYYY-MM-DD) as the year-month-day the work queue keeps.
 *  Anything else goes as it is, and the API says it is not a date. */
export function neededByDate(text: string): string {
  const value = text.trim();
  const written = /^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$/.exec(value);
  if (!written) return value;
  const [, month = "", day = "", year = ""] = written;
  return `${year}-${month.padStart(2, "0")}-${day.padStart(2, "0")}`;
}

/** Every note on the order, newest first, as Intake listed them. */
export async function fetchNotes(tenantId: string, caseId: string): Promise<Note[]> {
  const found: Note[] = [];
  for (let offset = 0; ; offset += NOTE_PAGE) {
    const page = await shared("workqueue.see", "the notes", () =>
      listWorkNotesApiV1TenantsTenantIdWorkqueueNotesGet(tenantId, {
        record_type: CASE_RECORD,
        record_id: caseId,
        limit: NOTE_PAGE,
        ...(offset ? { offset } : {}),
      }),
    );
    found.push(...page.notes.map(noteOf));
    if (page.notes.length === 0 || offset + page.notes.length >= page.total) break;
  }
  return found.sort((a, b) => before(b.created_at, a.created_at));
}
export const addNote = (tenantId: string, caseId: string, note: NewNote) =>
  shared("workqueue.change", "writing notes", () =>
    addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost(tenantId, {
      record_type: CASE_RECORD,
      record_id: caseId,
      text: note.text.trim(),
      kind: note.kind,
      reason: note.reason,
      severity: note.severity,
      assigned_to: note.assigned_to,
      needed_by: neededByDate(note.needed_by),
    }),
  ).then(() => fetchNotes(tenantId, caseId));
export const closeNote = (tenantId: string, noteId: string) =>
  shared("workqueue.change", "closing notes", () => closeWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdClosePost(tenantId, noteId)).then(noteOf);

export const assignCase = (tenantId: string, caseId: string, userId: string | null) =>
  apiCall<CaseCard>(`${base(tenantId)}/cases/${caseId}/assign`, post({ user_id: userId }));

export interface FaxTriage {
  priority: string;
  tag: string;
  comment: string;
  assigned_to: string | null;
}

export const triageFax = (tenantId: string, faxId: string, triage: FaxTriage) =>
  apiCall<Fax>(`${base(tenantId)}/faxes/${faxId}`, put(triage));
export const rejectFax = (tenantId: string, faxId: string, reason: string, comment: string) =>
  apiCall<Fax>(`${base(tenantId)}/faxes/${faxId}/reject`, post({ reason, comment }));
export const restoreFax = (tenantId: string, faxId: string) =>
  apiCall<{ cases: CaseCard[] }>(`${base(tenantId)}/faxes/${faxId}/restore`, post());

/** Page tools on a fax. Each edit writes a new version; the original is kept. */
const faxBase = (tenantId: string, faxId: string) => `${base(tenantId)}/faxes/${faxId}`;

export const fetchFaxPages = (tenantId: string, faxId: string, width = 160) =>
  apiCall<{ fax_id: string; version: number; pages: PageImage[] }>(
    `${faxBase(tenantId, faxId)}/pages?width=${width}`,
  ).then((found) => found.pages);
export const fetchFaxPage = (tenantId: string, faxId: string, page: number, width = 1000) =>
  apiCall<PageImage>(`${faxBase(tenantId, faxId)}/pages/${page}?width=${width}`);
/** A page of an earlier version, such as the original. For an owner or admin; a version
 *  from before a redaction also needs `documents.originals.see`, and a refusal for it is
 *  the standard no-access notice. */
export const fetchFaxVersionPage = (tenantId: string, faxId: string, version: number, page: number, width = 1000, restricted = false) => {
  const call = () => apiCall<PageImage>(`${faxBase(tenantId, faxId)}/versions/${version}/pages/${page}?width=${width}`);
  return restricted ? shared("documents.originals.see", "a version from before a redaction", call) : call();
};
export const fetchFaxVersions = (tenantId: string, faxId: string) =>
  apiCall<FaxVersions>(`${faxBase(tenantId, faxId)}/versions`);
export const rotateFaxPage = (tenantId: string, faxId: string, page: number, degrees: number) =>
  apiCall<FaxVersions>(`${faxBase(tenantId, faxId)}/rotate`, post({ page, degrees }));
export const deleteFaxPage = (tenantId: string, faxId: string, page: number) =>
  apiCall<FaxVersions>(`${faxBase(tenantId, faxId)}/delete-page`, post({ page }));
export const splitFax = (tenantId: string, faxId: string, pages: number[]) =>
  apiCall<FaxVersions>(`${faxBase(tenantId, faxId)}/split`, post({ pages }));
export const mergeFax = (tenantId: string, faxId: string, otherFaxId: string) =>
  apiCall<FaxVersions>(`${faxBase(tenantId, faxId)}/merge`, post({ other_fax_id: otherFaxId }));
export const redactFaxPage = (tenantId: string, faxId: string, page: number, boxes: PageArea[]) =>
  apiCall<FaxVersions>(`${faxBase(tenantId, faxId)}/redact`, post({ page, boxes }));
export const undoFaxEdit = (tenantId: string, faxId: string) =>
  apiCall<FaxVersions>(`${faxBase(tenantId, faxId)}/undo`, post());
/** Keep only an area of a page. A new version; Undo brings the page back. */
export const cropFaxPage = (tenantId: string, faxId: string, page: number, box: PageArea) =>
  apiCall<FaxVersions>(`${faxBase(tenantId, faxId)}/crop`, post({ page, box }));

/** What to set on many faxes at once. A field left out is kept on each fax. */
export interface FaxBulkChange {
  priority?: string;
  tag?: string;
  comment?: string;
  /** Set `assigned_to` on every fax (null: nobody). */
  assign?: boolean;
  assigned_to?: string | null;
  /** Reject every fax not rejected yet, with this reason. */
  reject_reason?: string;
  reject_comment?: string;
}

export const bulkChangeFaxes = (tenantId: string, faxIds: string[], change: FaxBulkChange) =>
  apiCall<{ faxes: Fax[] }>(`${base(tenantId)}/faxes/bulk`, post({ fax_ids: faxIds, ...change })).then((found) => found.faxes);

export interface MyWork {
  /** The signed-in person's id, to tell "mine" from someone else's. */
  me: string;
  faxes: Fax[];
  cases: CaseCard[];
  items: NeedsItem[];
  notes: Note[];
  /** Open orders assigned to you, in all: `cases` is the newest of them. */
  cases_total?: number;
  /** Open items assigned to you, in all: `items` is the oldest of them. */
  items_total?: number;
}

export const fetchMine = (tenantId: string) => apiCall<MyWork>(`${base(tenantId)}/mine`);

/* ---- work list and patient match (batch 2) ---- */

/** One order on the work list. */
export interface WorkRow {
  card: CaseCard;
  /** The work status key, such as `patient_match` or `ready`. */
  status: string;
  status_label: string;
  /** When the fax arrived. The age counts from here. */
  received_at: string;
  /** Like "40 min", "3 h" or "2 d". */
  age: string;
  /** Whether the order is open and older than the time limit. */
  over: boolean;
  /** The fax arrived today, in the client's time zone. */
  today: boolean;
  /** The team member that has the order now. */
  owner: string;
  doctor: string;
  /** HCPCS codes. */
  items: string[];
  /** The order type's code in the client's list, or empty before there is an order. */
  order_type?: string;
  order_type_label?: string;
  /** The order's items named, each with its code (P30). Empty before there is an order. */
  item_words?: string;
  /** The name of the person the order is assigned to (`card.assigned_to`), when known. */
  assigned_name?: string;
  /** The people's queue its status goes to: the key ("" when Intake works it alone) and name. */
  queue?: string;
  queue_name?: string;
  /** The patient's full name and date of birth (MM/DD/YYYY), sent only to a person
   *  allowed to see them (W6). Empty for anyone else, who sees `card.patient` (initials). */
  patient_name?: string;
  patient_dob?: string;
}

/** The work list's filters, kept in the page address. They are the board's. */
export interface WorkFilters {
  received_from: string;
  received_to: string;
  /** anyone, me, unassigned, or a person's id. */
  assignee: string;
  payers: string[];
  /** People's queue: empty for every queue, "mine" for the queues I work, or a queue's key. */
  queue?: string;
}

export const noWorkFilters: WorkFilters = { received_from: "", received_to: "", assignee: "anyone", payers: [], queue: "" };

/** The work list's query string: only the filters that narrow it. */
export function workQuery(filters: WorkFilters): string {
  return boardQuery({ ...noBoardFilters, ...filters });
}

export interface WorkStatusCount {
  key: string;
  label: string;
  count: number;
  /** False for finished, closed and shadow. */
  open: boolean;
}

export interface WorkList {
  rows: WorkRow[];
  /** In the order the work passes through them. */
  statuses: WorkStatusCount[];
  open_count: number;
  faxes_today: number;
  faxes_today_sorted: number;
  needs_person: number;
  needs_person_statuses: number;
  over_limit: number;
  /** The age of the oldest order over the limit, or empty. */
  oldest_over: string;
  ready_to_schedule: number;
  sla_hours: number;
  /** The payers on the orders read, for the payer filter. */
  payers?: BoardChoice[];
  /** Whether a filter narrowed the rows; the strip and tile counts are then of them. */
  filtered?: boolean;
  me?: string | null;
  /** How many orders the table shows in all; `rows` is the page from `offset`. */
  total?: number;
  offset?: number;
  limit?: number;
  /** For each confidence level, and "all", how many orders fit the table but its confidence. */
  confidence_counts?: Record<string, number>;
}

/** What the work list's table shows, chosen on the server, and which page. */
export interface WorkView {
  /** "open", "all" or one status's key. */
  show?: string;
  /** "", "today", "needs", "over" or "ready". */
  tile?: string;
  confidence?: string;
  offset?: number;
  limit?: number;
}

/** Rows on one page of the work list. */
export const WORK_PAGE = 100;

export const fetchWork = (tenantId: string, filters: WorkFilters = noWorkFilters, view: WorkView = {}) =>
  apiCall<WorkList>(
    `${base(tenantId)}/work${withPage(workQuery(filters), { limit: WORK_PAGE, ...view, offset: view.offset || undefined })}`,
  );

export type MatchResult = "same" | "differs" | "missing";

export interface MatchField {
  field: "name" | "dob" | "phone" | "address" | "member_id";
  label: string;
  fax: string;
  on_file: string;
  result: MatchResult;
}

export interface MatchCandidate {
  patient_id: string;
  name: string;
  dob: string;
  /** 0 to 100. */
  score: number;
  fields: MatchField[];
  /** The phone or address on file differs from the fax. */
  contact_differs: boolean;
}

/** For a "which patient" item: the fax beside each patient on file, best score first.
 *  It holds patient data: show it, never log it. */
export interface PatientMatch {
  fax: { name: string; dob: string; phone: string; address: string; payer: string; member_id: string };
  candidates: MatchCandidate[];
  weights: Record<string, number>;
}

export const fetchMatch = (tenantId: string, itemId: string) =>
  apiCall<PatientMatch>(`${base(tenantId)}/needs/${itemId}/match`);

/* ---- case page review (batch 2) ---- */

/** A person's pass or fail on a requirement. Intake keeps it every time it checks again. */
export interface RequirementMark {
  passed: boolean;
  note: string;
  /** The user id of the person who marked it. */
  by: string;
  at: string;
}

/** Where a requirement was found on the fax. Page 0 means nothing was found. */
export interface RequirementEvidence {
  quote: string;
  page: number;
  /** Left, top, right, bottom, as fractions of the page. */
  box: number[] | null;
  /** For a document: the pages it is on. */
  pages: number[];
  /** The fax `page` is on, when it is not the order's own fax. */
  fax_id?: string | null;
  /** For a document: the fax of each of `pages`, null for the order's own fax. */
  page_faxes?: (string | null)[];
}

/** One qualification requirement for this order, as checked. */
export interface CaseRequirement {
  /** Like "finding:ahi". */
  id: string;
  kind: Requirement["kind"];
  key: string;
  label: string;
  hcpcs: string[];
  /** Intake's own result. */
  intake_passed: boolean;
  /** What counts: the mark if there is one, else Intake's result. */
  passed: boolean;
  mark: RequirementMark | null;
  evidence: RequirementEvidence;
  /** Intake's own result: "pass", "fail" or "needs_review" (a question for a person). */
  intake_result?: string;
  /** For a typed criterion: what was compared, or the question. */
  result_reason?: string;
}

/** A page whose document type a person set. */
export interface ClassifiedPage {
  page: number;
  kind: string;
  label: string;
  by: string;
  at: string;
}

/** Where a read value is on the fax. `index` is its position in `CaseDetail.values`. */
export interface ValuePlace {
  index: number;
  page: number;
  box: number[] | null;
  /** The fax the page is on. */
  fax_id?: string | null;
}

/** A block or a requirement of a rule set as it came out for one product. */
export interface RuleNode {
  /** "pass", "fail" or "needs_review", with a person's marks taken into account. */
  outcome: string;
  outcome_label: string;
  /** "all" or "any" for a block; null for a requirement. */
  mode: "all" | "any" | null;
  mode_label: string;
  label: string;
  codes: string[];
  /** For a requirement: its id, as in `CaseDetail.requirements`. */
  requirement: string;
  children: RuleNode[];
}

/** One rule set's blocks for one product at the last qualification. */
export interface RuleTree {
  hcpcs: string;
  rule_set_id: string;
  rule_version: number;
  source: string;
  name: string;
  lcd_id: string;
  root: RuleNode;
}

// Declaration merging: these fields join `CaseDetail` above. Optional, so older answers still fit.
export interface CaseDetail {
  /** Each rule set's blocks per product. Absent or empty on an order qualified before blocks. */
  rule_trees?: RuleTree[];
  fax_id?: string | null;
  /** True when the fax has page pictures (a PDF or image), false for a text-only fax. */
  fax_pictures?: boolean;
  requirements?: CaseRequirement[];
  classified?: ClassifiedPage[];
}

/** The case's fax pages as read, and where each read value is on them. */
export const fetchCasePageView = (tenantId: string, caseId: string) =>
  apiCall<{ pages?: FaxPage[]; places?: ValuePlace[] }>(`${base(tenantId)}/cases/${caseId}/pages`).then(
    (found) => ({ pages: found.pages ?? [], places: found.places ?? [] }),
  );

/** The document types a page can be, by key. */
export const fetchDocumentKinds = (tenantId: string) => fetchIntake(tenantId).then((found) => found.document_kinds);

export const markRequirement = (
  tenantId: string,
  caseId: string,
  requirement: string,
  result: "pass" | "fail" | "clear",
  note: string,
) => apiCall<CaseDetail>(`${base(tenantId)}/cases/${caseId}/requirements/mark`, post({ requirement, result, note }));

export const classifyPage = (tenantId: string, caseId: string, page: number, kind: string) =>
  apiCall<CaseDetail>(`${base(tenantId)}/cases/${caseId}/pages/${page}/classify`, post({ kind }));

/* ---- messages, templates and the order status form (batch 3) ---- */

// Declaration merging, as above.
export interface CaseDetail {
  /** The order status form's reference, like OS-XXXX-XXXX. Empty before the first request. */
  form_reference?: string;
  /** The client's own process the order follows. Null for the built-in process. */
  process?: CaseProcess | null;
}

/** The client's own process an order follows, and the custom step it waits at. */
export interface CaseProcess {
  id: string;
  version: number;
  name: string;
  custom_step: string;
  custom_step_label: string;
}


/** `document` is a paper the patient signs on the secure link. */
export type MessageChannel = "text" | "email" | "fax" | "document";

/** The wording of one message. An empty `body` means the built-in wording is in use. */
export interface Template {
  kind: string;
  channel: MessageChannel;
  /** `payer`: a letter to a payer, such as the appeal letter (a `document`). */
  audience: "doctor" | "patient" | "payer";
  label: string;
  built_in: string;
  body: string;
  /** 0 when the wording was never changed. */
  version: number;
  updated_at: string | null;
  /** The merge fields this message may use. */
  fields: string[];
}

export interface Templates {
  templates: Template[];
  field_labels: Record<string, string>;
  /** Made-up values for the preview. */
  sample: Record<string, string>;
}

/* The wording is the `messaging` module's templates of the owner `intake`: it keeps the
 * rules of each (fields, length, STOP) and the made-up values for a preview. */
const TEMPLATE_OWNER = "intake";
const templateOf = (template: MessagingTemplateModel): Template => ({
  kind: template.key,
  // As the route names them; a channel or audience the screen does not know still shows.
  channel: template.channel as MessageChannel,
  audience: template.audience as Template["audience"],
  label: template.label,
  built_in: template.built_in,
  body: template.body,
  version: template.version,
  updated_at: template.updated_at,
  fields: template.fields,
});

export const fetchTemplates = (tenantId: string): Promise<Templates> =>
  shared("messaging.see", "the message wording", () =>
    listMessagingTemplatesApiV1TenantsTenantIdMessagingTemplatesGet(tenantId, { owner: TEMPLATE_OWNER }),
  ).then((found) => ({
    templates: found.templates.map(templateOf),
    field_labels: Object.assign({}, ...found.templates.map((template) => template.field_labels)) as Record<string, string>,
    sample: Object.assign({}, ...found.templates.map((template) => template.sample)) as Record<string, string>,
  }));
export const saveTemplate = (tenantId: string, kind: string, channel: string, body: string) =>
  shared("messaging.templates.change", "changing the wording", () =>
    saveMessagingTemplateApiV1TenantsTenantIdMessagingTemplatesOwnerKeyChannelPut(tenantId, TEMPLATE_OWNER, kind, channel, { body }),
  ).then(() => fetchTemplates(tenantId));
export const resetTemplate = (tenantId: string, kind: string, channel: string) =>
  shared("messaging.templates.change", "changing the wording", () =>
    resetMessagingTemplateApiV1TenantsTenantIdMessagingTemplatesOwnerKeyChannelResetPost(tenantId, TEMPLATE_OWNER, kind, channel),
  ).then(() => fetchTemplates(tenantId));

export type MessageStatus =
  | "scheduled"
  | "queued"
  | "sent"
  | "delivered"
  | "failed"
  | "not_connected"
  | "held"
  | "no_consent"
  | "cancelled";

/** One message sent, or to be sent, about an order. */
export interface Message {
  id: string;
  audience: "doctor" | "patient" | "payer";
  channel: "text" | "email" | "fax" | "portal";
  kind: string;
  label: string;
  status: MessageStatus;
  /** The status in words. */
  status_label: string;
  created_at: string;
  send_at: string | null;
  sent_at: string | null;
  provider_id: string;
  /** 0 for the built-in wording. */
  template_version: number;
  /** 0 for the first message, then 1, 2... for each reminder. */
  attempt: number;
  final: boolean;
  by_person: boolean;
  problem: string;
  /** The patient opened the link this message carried. The status then says Opened. */
  opened?: boolean;
}

export interface Messages {
  /** Newest first. */
  messages: Message[];
  /** The patient messages a person may send, by kind. */
  kinds: Record<string, string>;
}

export const fetchMessages = (tenantId: string, caseId: string) =>
  apiCall<Messages>(`${base(tenantId)}/cases/${caseId}/messages`);
/** `send_at` null sends now (or when the contact hours start). */
export const sendMessage = (
  tenantId: string,
  caseId: string,
  message: { kind: string; channel: "text" | "email"; send_at: string | null },
) => apiCall<Messages>(`${base(tenantId)}/cases/${caseId}/messages`, post(message));
/** Send the patient a new link for the step the order is at, on each channel the patient
 *  agreed to. Consent, the level and the contact hours apply as for any patient message. */
export const sendNewLink = (tenantId: string, caseId: string) =>
  apiCall<Messages>(`${base(tenantId)}/cases/${caseId}/messages/new-link`, post({}));
export const cancelMessage = (tenantId: string, caseId: string, messageId: string) =>
  apiCall<Messages>(`${base(tenantId)}/cases/${caseId}/messages/${messageId}/cancel`, post({}));

/** The order status form as a PDF, base64 encoded. */
export interface StatusForm {
  file_name: string;
  content_type: string;
  data: string;
}

export const fetchStatusForm = (tenantId: string, caseId: string) =>
  apiCall<StatusForm>(`${base(tenantId)}/cases/${caseId}/form`);

/* ---- the request to the doctor and the outbox (Harmony row 10) ---- */

/** One document asked of the doctor's office. `why` is written by code from the rule, or is
 *  a person's own reason for a document they added. */
export interface RequestLine {
  key: string;
  what: string;
  why: string;
  satisfies: string;
  source: "rule" | "person" | string;
  /** A line written by code that a person took off the request. */
  removed: boolean;
  hcpcs: string[];
}

/** The request to the doctor as it would go now, with a picture of every page. */
export interface DoctorRequest {
  lines: RequestLine[];
  sending_count: number;
  /** Each page as a PNG, base64. */
  pages: string[];
  page_count: number;
  reference: string;
  fax_number: string;
  /** How the directory says the doctor wants documents sent: F fax, E email, B both, or
   *  empty when it does not say. The request goes by fax. */
  doctor_prefers?: string;
  /** The person's note for this order; empty means the template's note. */
  cover_note: string;
  default_note: string;
  skipped: string;
  skipped_at: string | null;
  problem: string;
  already_sent: boolean;
  next_reminder: string | null;
  stage: string;
  waiting_for_doctor: boolean;
  kinds: Record<string, string>;
  /** Reminders this order gets: a person's for this order, else the setting. */
  reminders?: number;
  reminder_days?: number;
  /** Whether a person set the reminders or the days for this order. */
  own_schedule?: boolean;
  /** Whether the patient is texted that we are waiting on their doctor (with consent). */
  text_patient?: boolean;
  /** Whether a person set the tick for this order, rather than the setting. */
  text_patient_own?: boolean;
  /** The faxes still to go and the day a person is asked. */
  upcoming?: PlannedStep[];
}

/** One fax still to go to the doctor, or the day a person is asked. */
export interface PlannedStep {
  /** YYYY-MM-DD, in the client's time zone. */
  on: string;
  kind: "request" | "reminder" | "final" | "escalate";
  attempt: number;
  label: string;
}

/** This order's reminders and days (null: the client's setting) and the text tick. */
export interface RequestFollowUp {
  reminders: number | null;
  reminder_days: number | null;
  /** on, off, default (the setting), or empty to leave it as it is. */
  text_patient: "on" | "off" | "default" | "";
}

const requestPath = (tenantId: string, caseId: string) => `${base(tenantId)}/cases/${caseId}/doctor-request`;

export const fetchDoctorRequest = (tenantId: string, caseId: string) => apiCall<DoctorRequest>(requestPath(tenantId, caseId));
export const addRequestLine = (tenantId: string, caseId: string, line: { document: string; reason: string }) =>
  apiCall<DoctorRequest>(`${requestPath(tenantId, caseId)}/add`, post(line));
export const removeRequestLine = (tenantId: string, caseId: string, key: string) =>
  apiCall<DoctorRequest>(`${requestPath(tenantId, caseId)}/remove`, post({ key }));
export const restoreRequestLine = (tenantId: string, caseId: string, key: string) =>
  apiCall<DoctorRequest>(`${requestPath(tenantId, caseId)}/restore`, post({ key }));
/** An empty note goes back to the template's note. */
export const saveRequestNote = (tenantId: string, caseId: string, note: string) =>
  apiCall<DoctorRequest>(`${requestPath(tenantId, caseId)}/note`, put({ note }));
export const saveRequestFollowUp = (tenantId: string, caseId: string, followUp: RequestFollowUp) =>
  apiCall<DoctorRequest>(`${requestPath(tenantId, caseId)}/follow-up`, put(followUp));
export const skipDoctorRequest = (tenantId: string, caseId: string, reason: string) =>
  apiCall<DoctorRequest>(`${requestPath(tenantId, caseId)}/skip`, post({ reason }));
/** Goes through the same checks as when Intake sends it: the level, the fax number, once only. */
export const sendDoctorRequest = (tenantId: string, caseId: string) =>
  apiCall<DoctorRequest>(`${requestPath(tenantId, caseId)}/send`, post({}));

/** One fax or email to a doctor's office or a payer. */
export interface OutboxRow {
  id: string;
  case_id: string;
  case_number: string;
  at: string;
  to_name: string;
  to_number: string;
  audience: string;
  channel: string;
  kind: string;
  kind_label: string;
  status: string;
  status_label: string;
  reference: string;
  /** 0 when not known. */
  pages: number;
  next_reminder: string | null;
  problem: string;
  attempt: number;
  final: boolean;
}

export interface Outbox {
  rows: OutboxRow[];
  kinds: Record<string, string>;
  statuses: Record<string, string>;
}

export interface OutboxQuery {
  kind?: string;
  status?: string;
  audience?: string;
  q?: string;
}

export const fetchOutbox = (tenantId: string, query: OutboxQuery = {}) => {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) if (value) params.set(key, value);
  const text = params.toString();
  return apiCall<Outbox>(`${base(tenantId)}/outbox${text ? `?${text}` : ""}`);
};

/* ---- the patient's steps and the compliance monitor (batch 4) ---- */

/** The patient's progress through the steps on the secure link, as staff see it. No values. */
export interface CaseSteps {
  progress: PatientProgress;
  progress_label: string;
  steps: PatientStep[];
  papers: { kind: string; title: string; signed_at: string | null; version: string; sample: boolean }[];
  card: string[];
  appointment: PatientAppointment | null;
  payment: PatientPayment;
  /** The patient, for the card on file in billing. */
  contact_id?: string | null;
}

export const fetchCaseSteps = (tenantId: string, caseId: string) =>
  apiCall<CaseSteps>(`${base(tenantId)}/cases/${caseId}/patient-steps`);
/** The record of a signed document as a PDF, base64 encoded. */
export const fetchSignedRecord = (tenantId: string, caseId: string, kind: string) =>
  apiCall<StatusForm>(`${base(tenantId)}/cases/${caseId}/signatures/${kind}`);
/** A photo of the insurance card, base64 encoded. */
export const fetchCardPhoto = (tenantId: string, caseId: string, side: string) =>
  apiCall<{ content_type: string; data: string }>(`${base(tenantId)}/cases/${caseId}/card/${side}`);

export type ComplianceListKey = "authorization" | "prescription" | "notes" | "usage";

export interface ComplianceRow {
  key: string;
  kind: string;
  case_id: string;
  order_number: string;
  /** Initials only. */
  patient: string;
  codes: string[];
  what: string;
  reference: string;
  /** ISO date. */
  due: string;
  days_left: number;
  /** Like "in 13 days" or "6 days late". */
  left_words: string;
  last_sent: string | null;
  /** overdue, renewal_due, expiring, upcoming or scheduled. */
  status?: string;
  status_label?: string;
  /** renew, request_rx, fax_request or view. */
  action?: string;
  action_label?: string;
  /** The request for this row is in the queue, to send later with others. */
  queued?: boolean;
}

export interface ComplianceList {
  key: ComplianceListKey;
  label: string;
  count: number;
  soon_days: number;
  /** False for usage while no device data source is connected. */
  connected: boolean;
  rows: ComplianceRow[];
}

export interface Compliance {
  lists: ComplianceList[];
  /** Requests are also sent on the background pass. */
  auto: boolean;
  /** Document Chaser is at Shadow: requests are held, not sent. */
  shadow: boolean;
  /** A row is asked at most once in this many days. */
  interval_days: number;
  /** Rows in the queue. */
  queued?: number;
  /** Days before the end at which a row becomes Renewal due or Expiring. */
  due_days?: number;
}

export interface ComplianceAsked {
  sent: number;
  held: number;
  skipped: string[];
  problems: string[];
  monitor: Compliance;
}

export const fetchCompliance = (tenantId: string) => apiCall<Compliance>(`${base(tenantId)}/compliance`);
export const askCompliance = (tenantId: string, keys: string[]) =>
  apiCall<ComplianceAsked>(`${base(tenantId)}/compliance/ask`, post({ keys }));
/** Put rows in the queue to send later in one go (`queued` false takes them out). */
export const queueCompliance = (tenantId: string, keys: string[], queued = true) =>
  apiCall<Compliance>(`${base(tenantId)}/compliance/queue`, post({ keys, queued }));
export const sendComplianceQueue = (tenantId: string) =>
  apiCall<ComplianceAsked>(`${base(tenantId)}/compliance/queue/send`, post());

/* ---- prior authorization in depth (batch 5) ---- */

// Declaration merging: these fields join `IntakeSettings` and `Payer` above. Optional, so
// older answers still fit.
export interface IntakeSettings {
  /** Hours between automatic authorization status checks. 4 to 168. */
  auth_check_hours?: number;
  /** Status checks before a person is asked to call the payer. 1 to 30. */
  auth_check_limit?: number;
  /** Offer "the patient pays" when an authorization is denied. */
  self_pay_allowed?: boolean;
  /** Days a link sent to a patient works. 1 to 90, 30 by default. */
  patient_link_days?: number;
  /** Hours "Send reminder now" waits after a reminder to the patient. 1 to 168. */
  reminder_gap_hours?: number;
  /** The public review page asked for in the follow-up. Empty: none. */
  review_url?: string;
}

export interface Payer {
  /** Two-letter states the payer covers members in. A signal when matching, never a rule. */
  states?: string[];
  /** Letters its member IDs start with, such as XQB. A signal when matching, never a rule. */
  member_prefixes?: string[];
  /** The fax for authorizations and appeals. Empty means the payer's fax. */
  auth_fax?: string;
  /** Days the payer allows to appeal a denial. 1 to 365. */
  appeal_days?: number;
}

/** One authorization request to the payer: the first, a resubmission or an appeal. */
export interface Authorization {
  id: string;
  kind: string;
  kind_label: string;
  /** For a resubmission or an appeal: the authorization it follows. */
  linked_to: string | null;
  payer_id: string;
  payer_name: string;
  channel: string;
  channel_label: string;
  status: string;
  status_label: string;
  reference: string;
  number: string;
  submitted_at: string | null;
  /** ISO date, or empty. */
  decided_on: string;
  starts: string;
  ends: string;
  units: number | null;
  /** The last day to appeal a denial. ISO date, or empty. */
  appeal_by: string;
  appeal_days_left: number | null;
  /** Like "12 days left" or "3 days late". */
  appeal_words: string;
  checks: number;
  next_check: string | null;
  asked_doctor_at: string | null;
  reply_filed: boolean;
  /** The payer's reason, in its own words. */
  denial_reason: string;
  /** What the payer asked for. */
  asked_for: string;
}

/** One line of the authorization log: a submission, a status check or a call. */
export interface AuthLogLine {
  id: string;
  authorization_id: string;
  at: string;
  channel: string;
  channel_label: string;
  action: string;
  action_label: string;
  result: string;
  status: string;
  status_label: string;
  reference: string;
  contact: string;
  by_person: boolean;
  by_you: boolean;
  note: string;
  /** The person who logged the line, when their name is known. */
  by_name?: string;
  /** For a submission on a portal: the portal's name. */
  portal?: string;
  /** For a submission: the units or duration asked for. */
  units_requested?: string;
  /** For a submission: the kinds of the documents that went, and their names. */
  documents?: string[];
  document_labels?: string[];
  /** For a submission Intake sent itself: the pages of each document, in that order. */
  document_pages?: number[];
  /** For a call: the day the payer asked to be called back. */
  callback_on?: string;
}

export type AuthMethod = "portal" | "fax" | "phone" | "";
export type AuthOutcome = "submitted" | "pending" | "approved" | "denied" | "more_info";

export interface Authorizations {
  /** Newest first. */
  authorizations: Authorization[];
  /** Newest first. */
  log: AuthLogLine[];
  current_id: string | null;
  method: AuthMethod | string;
  method_label: string;
  payer_name: string;
  payer_fax: string;
  appeal_days: number;
  check_hours: number;
  check_limit: number;
  checks_left: number | null;
  next_check: string | null;
  can_check: boolean;
  /** An approved authorization and no request open: a renewal can be started. */
  can_renew?: boolean;
  self_pay_allowed: boolean;
  /** The open "Needs you" item of the authorization stage. */
  item: NeedsItem | null;
  /** The payer's phone, from the payer list. */
  payer_phone?: string;
  /** The coverage and the equipment the request is for. */
  summary?: AuthSummary | null;
  /** The documents the current request needs, as the packet finds them on the order. */
  checklist?: AuthChecklist | null;
  /** Each authorization's steps, the current one first. */
  timelines?: AuthTimeline[];
}

export interface AuthSummary {
  payer_name: string;
  plan_name: string;
  /** Masked, like "ending in 1234". */
  member_id: string;
  items: {
    hcpcs: string;
    units: number;
    diagnoses: string[];
    /** What the fee schedule says. Null: the code is not in it. */
    authorization_required?: boolean | null;
    /** The fee schedule the line comes from, with the day it began. Empty: not in it. */
    fee_schedule?: string;
  }[];
  diagnoses: string[];
  physician_name: string;
  physician_npi: string;
}

/** One document the request needs, and whether it is on the order. */
export interface AuthDocument {
  kind: string;
  label: string;
  on_order: boolean;
  pages: number;
  /** ISO date written on the document, when known. */
  dated: string;
  /** When the first fax with it arrived. */
  received_at: string | null;
}

export interface AuthChecklist {
  documents: AuthDocument[];
  have: number;
  need: number;
  /** Like "4 of 5 on the order". */
  words: string;
  /** False when no rule names the documents: the packet's usual ones are listed. */
  from_rules: boolean;
}

export interface AuthStep {
  key: "documents" | "submitted" | "review" | "decision" | string;
  label: string;
  state: "done" | "current" | "to_come" | string;
  /** When it happened. Null when not recorded: never guessed. */
  at: string | null;
  /** ISO date, when only the day is known. */
  on: string;
  detail: string;
}

export interface AuthTimeline {
  authorization_id: string;
  kind_label: string;
  current: boolean;
  /** approved, denied, more_info, review (an answer to read), cancelled, or empty. */
  result: string;
  result_words: string;
  steps: AuthStep[];
}

/** What was done in the client's order system at the hand-over. */
export interface Handover {
  at: string | null;
  external_id: string;
  /** The order's page there. Empty when not known. */
  url: string;
  /** found, created, or empty when the system does not say. */
  patient: string;
  documents_attached: number | null;
  already_entered: boolean;
  matched: boolean;
  /** The fields that read back differently. Never their values. */
  differences: string[];
  by_hand: boolean;
  /** The Intake team member who did it. */
  member: string;
  /** The person who approved the step or entered it by hand. */
  person: string | null;
  person_at: string | null;
}

// Declaration merging: the hand-over facts join `CaseDetail` and `Order`. Optional, so
// older answers still fit.
export interface CaseDetail {
  handover?: Handover | null;
  /** GF15: where the AI's part stopped and the person's task after it. */
  endpoint?: EndpointRun | null;
}

/** GF15: where the AI's part of an order stopped, and the person's task after it. */
export interface EndpointRun {
  stopped_at: string;
  stopped_at_label: string;
  scope: "order" | "patient" | "patient_and_documents";
  scope_label: string;
  at: string;
  /** "Stopped at: Hand over; waiting on: Create the sales order (intake role)". */
  words: string;
  task_label?: string;
  task_role?: string;
  task_state?: "none" | "open" | "done";
  task_item_id?: string | null;
  task_done_at?: string | null;
  patient_in_system?: boolean;
  patient_created?: boolean;
  files?: number;
}

/** A call with the payer, as a person records it. */
export interface AuthCall {
  called_at: string;
  contact: string;
  reference: string;
  outcome: AuthOutcome;
  note: string;
  number: string;
  starts: string;
  ends: string;
  units: number | null;
  reason: string;
  asked_for: string;
  /** For a request the payer still has: the day it asked to be called back (YYYY-MM-DD). */
  callback_on?: string;
}

/** A request a person sent to the payer by hand. */
export interface AuthSubmission {
  channel: "portal" | "fax" | "phone";
  submitted_at: string;
  reference: string;
  note: string;
  /** For a portal submission: the portal's name, such as Availity. */
  portal?: string;
  /** The units or duration asked for, such as "1 unit, 13 months". */
  units_requested?: string;
  /** The kinds of the order's documents that went, such as "prescription". */
  documents?: string[];
}

const authBase = (tenantId: string, caseId: string) => `${base(tenantId)}/cases/${caseId}/authorizations`;

export const fetchAuthorizations = (tenantId: string, caseId: string) =>
  apiCall<Authorizations>(authBase(tenantId, caseId));
export const recordAuthCall = (tenantId: string, caseId: string, call: AuthCall) =>
  apiCall<Authorizations>(`${authBase(tenantId, caseId)}/calls`, post(call));
export const logAuthSubmission = (tenantId: string, caseId: string, submission: AuthSubmission) =>
  apiCall<Authorizations>(`${authBase(tenantId, caseId)}/submissions`, post(submission));
export const checkAuthStatus = (tenantId: string, caseId: string) =>
  apiCall<Authorizations>(`${authBase(tenantId, caseId)}/check`, post());
/** Draft a renewal after the order's approved authorization. */
export const startAuthRenewal = (tenantId: string, caseId: string) =>
  apiCall<Authorizations>(`${authBase(tenantId, caseId)}/renewals`, post());
/** The authorization packet as a PDF, base64 encoded. */
export const fetchAuthPacket = (tenantId: string, caseId: string) =>
  apiCall<StatusForm>(`${authBase(tenantId, caseId)}/packet`);

/* ---- qualification rules with blocks, and Medicare's LCDs ----
 * Every version of both kinds (drafts too) comes from the `rules` module's list; the LCD
 * reference, the "Medicare changed" flags and the drafted base rule sets from Intake's
 * `/qualification/medicare` routes. Nothing here approves a rule set without a person
 * pressing Approve. */

export type RuleState = "draft" | "approved" | "retired";

/** One version of a qualification rule set, as the Rules screen lists and edits it. */
export interface QualificationSet {
  id: string;
  source: RuleSet["source"];
  state: RuleState;
  hcpcs: string;
  payer_id: string;
  version: number;
  name: string;
  /** The body as kept: `requirements` (with blocks), `codes`, `lcd`, `notice`. */
  body: Record<string, unknown>;
  codes: string[];
  lcd: { id: string; version: number | null; title: string } | null;
  notice: string;
  updated_at: string;
  effective_from: string | null;
}

export interface LcdSummary {
  lcd_id: string;
  title: string;
  version: number | null;
  effective: string;
  contractors: string[];
  hcpcs: string[];
  loaded_at: string | null;
}

export interface Lcd extends LcdSummary {
  text: string;
  source: string;
}

export interface MedicareFlag {
  rule_set_id: string;
  lcd_id: string;
  cited_version: number | null;
  current_version: number | null;
  reason: string;
}

export interface MedicareDraft {
  lcd_id: string;
  lcd_title: string;
  name: string;
  hcpcs: string;
  codes: string[];
  added: boolean;
  /** The organization has the set, but not the newer edition with documents for each order type. */
  newer_version?: boolean;
  order_types?: OrderKind[];
}

export interface Medicare {
  loaded_at: string | null;
  lcds: LcdSummary[];
  flags: MedicareFlag[];
  drafts: MedicareDraft[];
  notice: string;
}

const stringList = (value: unknown): string[] => (Array.isArray(value) ? value.map(String) : []);
const STATES: readonly RuleState[] = ["draft", "approved", "retired"];

export const qualificationSetOf = (found: RulesRuleSetModel): QualificationSet => {
  const body = found.body as Record<string, unknown>;
  const lcd = body.lcd as { id?: unknown; version?: unknown; title?: unknown } | undefined;
  return {
    id: found.id,
    source: found.kind === RULE_KIND.medicare ? "medicare" : "client",
    state: STATES.find((state) => state === found.state) ?? "draft",
    hcpcs: found.scope.item_code ?? "",
    payer_id: found.scope.payer_id ?? "",
    version: found.version,
    name: found.name,
    body,
    codes: stringList(body.codes),
    lcd:
      lcd && typeof lcd.id === "string"
        ? { id: lcd.id, version: typeof lcd.version === "number" ? lcd.version : null, title: typeof lcd.title === "string" ? lcd.title : "" }
        : null,
    notice: typeof body.notice === "string" ? body.notice : "",
    updated_at: found.updated_at,
    effective_from: found.effective_from,
  };
};

/** Every version of both kinds, drafts and retired ones too, last changed first. */
export async function fetchQualificationSets(tenantId: string): Promise<QualificationSet[]> {
  const kinds = [RULE_KIND.medicare, RULE_KIND.client];
  const pages = await Promise.all(
    kinds.map((kind) =>
      shared("rules.see", "the rules", () => listRuleSetsApiV1TenantsTenantIdRulesRuleSetsGet(tenantId, { owner: RULES_OWNER, kind, limit: 200 })),
    ),
  );
  return pages.flatMap((page) => page.rule_sets.map(qualificationSetOf)).sort((a, b) => before(b.updated_at, a.updated_at));
}

export interface QualificationDraft {
  source: RuleSet["source"];
  hcpcs: string;
  payer_id: string;
  name: string;
  body: Record<string, unknown>;
}

const scopeOf = (draft: QualificationDraft): Record<string, string> =>
  draft.payer_id.trim() ? { item_code: draft.hcpcs.trim(), payer_id: draft.payer_id.trim() } : { item_code: draft.hcpcs.trim() };

/** A new draft: the next version of its scope. It applies only once a person approves it. */
export const addQualificationDraft = (tenantId: string, draft: QualificationDraft) =>
  shared("rules.change", "writing draft rules", () =>
    addRuleSetDraftApiV1TenantsTenantIdRulesRuleSetsPost(tenantId, {
      owner: RULES_OWNER,
      kind: RULE_KIND[draft.source],
      scope: scopeOf(draft),
      body: draft.body,
      name: draft.name.trim(),
    }),
  ).then(qualificationSetOf);

/** Change a draft in place. An approved or retired version never changes. */
export const changeQualificationDraft = (tenantId: string, id: string, change: { name: string; body: Record<string, unknown> }) =>
  shared("rules.change", "writing draft rules", () =>
    changeRuleSetDraftApiV1TenantsTenantIdRulesRuleSetsRuleSetIdPut(tenantId, id, { name: change.name.trim(), body: change.body }),
  ).then(qualificationSetOf);

/** A person approves a draft: it applies from today and replaces the version in force. */
export const approveQualificationSet = (tenantId: string, id: string, note = "") =>
  shared("rules.approve", "approving the rules", () =>
    approveRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdApprovePost(tenantId, id, { effective_from: null, note }),
  ).then(qualificationSetOf);

/** Save a new version and approve it at once, as saving on this screen always did. */
export const approveQualificationNow = (tenantId: string, draft: QualificationDraft) =>
  shared("rules.approve", "saving the rules", () =>
    addApprovedRuleSetApiV1TenantsTenantIdRulesRuleSetsApprovedPost(tenantId, {
      owner: RULES_OWNER,
      kind: RULE_KIND[draft.source],
      scope: scopeOf(draft),
      body: draft.body,
      name: draft.name.trim(),
    }),
  ).then(qualificationSetOf);

export const retireQualificationSet = (tenantId: string, id: string, reason: string) =>
  shared("rules.approve", "retiring the rules", () => retireRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdRetirePost(tenantId, id, { reason })).then(
    qualificationSetOf,
  );

export const fetchMedicare = (tenantId: string) => apiCall<Medicare>(`${base(tenantId)}/qualification/medicare`);
export const fetchLcd = (tenantId: string, lcdId: string) => apiCall<Lcd>(`${base(tenantId)}/qualification/medicare/lcds/${encodeURIComponent(lcdId)}`);
/** Add Connect Answer's drafted base rule sets this organization does not have yet, as drafts. */
export const addMedicareDrafts = (tenantId: string) => apiCall<{ added: string[] }>(`${base(tenantId)}/qualification/medicare/drafts`, post());

/* ---- split review, matches and decisions, the item catalogue, the filing map ---- */

export interface SplitDocument {
  /** Its position on the order, used to name it in a change. */
  index: number;
  kind: string;
  label: string;
  pages: number[];
}

export interface SplitPatient {
  case_id: string;
  number: string;
  part: number;
  /** The patient as the fax names them, or "Patient 2". */
  patient: string;
  stage: string;
  stage_label: string;
  state: string;
  /** It waits at "Check how the pages were sorted". */
  waiting: boolean;
  documents: SplitDocument[];
  patient_match?: PatientMatchKind;
}

export interface SplitTree {
  fax_id: string;
  page_count: number;
  editable: boolean;
  why_not: string;
  checking: boolean;
  patients: SplitPatient[];
  kinds: Record<string, string>;
}

const split = (tenantId: string, caseId: string) => `${base(tenantId)}/cases/${caseId}/split`;

export const fetchSplit = (tenantId: string, caseId: string) => apiCall<SplitTree>(split(tenantId, caseId));
export const moveSplitPage = (
  tenantId: string,
  caseId: string,
  body: { page: number; to_case: string; to_document: number | null; kind?: string },
) => apiCall<SplitTree>(`${split(tenantId, caseId)}/move`, post(body));
export const addSplitPatient = (tenantId: string, caseId: string, pages: number[]) =>
  apiCall<{ split: SplitTree; case_id: string; number: string }>(`${split(tenantId, caseId)}/patient`, post({ pages }));
export const retypeSplitDocument = (tenantId: string, caseId: string, document: number, kind: string) =>
  apiCall<SplitTree>(`${split(tenantId, caseId)}/retype`, post({ document, kind }));
export const mergeSplitDocuments = (tenantId: string, caseId: string, first: number, second: number) =>
  apiCall<SplitTree>(`${split(tenantId, caseId)}/merge`, post({ first, second }));
export const divideSplitDocument = (tenantId: string, caseId: string, document: number, atPage: number) =>
  apiCall<SplitTree>(`${split(tenantId, caseId)}/divide`, post({ document, at_page: atPage }));
export const approveSplit = (tenantId: string, caseId: string) => apiCall<SplitTree>(`${split(tenantId, caseId)}/approve`, post());

export type DecisionState = "auto" | "person" | "needed" | "skipped" | "pending";

export interface MatchDecision {
  key: string;
  label: string;
  state: DecisionState;
  state_label: string;
  why: string;
  from_fax: string;
  in_system: string;
  entry_id: string;
  can_create: boolean;
}

export interface BranchChoice {
  id: string;
  name: string;
  city: string;
  state: string;
  zip: string;
  active: boolean;
  default: boolean;
}

export interface MatchDecisions {
  headline: string;
  needed: number;
  auto: number;
  person: number;
  skipped: number;
  pending: number;
  /** Why the order cannot be approved yet. Empty when it can. */
  blocking: string;
  decisions: MatchDecision[];
  branches: BranchChoice[];
  branch_method: string;
}

export type DecideAction = "choose" | "create" | "skip" | "reset";

export const fetchDecisions = (tenantId: string, caseId: string) =>
  apiCall<MatchDecisions>(`${base(tenantId)}/cases/${caseId}/decisions`);
export const decideMatch = (tenantId: string, caseId: string, key: string, action: DecideAction, entryId = "") =>
  apiCall<MatchDecisions>(`${base(tenantId)}/cases/${caseId}/decisions/${encodeURIComponent(key)}`, post({ action, entry_id: entryId }));

export interface CatalogueEntry {
  id: string;
  code: string;
  name: string;
  billing_code: string;
  active: boolean;
}

export interface CatalogueLine {
  hcpcs: string;
  units: number;
  price_type: string;
  state: "matched" | "chosen" | "several" | "none" | "skipped";
  state_label: string;
  reason: string;
  item: CatalogueEntry | null;
  choices: CatalogueEntry[];
}

export interface CatalogueMatch {
  connected: boolean;
  has_order: boolean;
  lines: CatalogueLine[];
}

export const fetchCatalogueMatch = (tenantId: string, caseId: string) =>
  apiCall<CatalogueMatch>(`${base(tenantId)}/cases/${caseId}/catalogue`);
/** `itemId`: an item id, "none" for no item, or "" to go back to the match. */
export const pickCatalogueItem = (tenantId: string, caseId: string, hcpcs: string, itemId: string) =>
  apiCall<CatalogueMatch>(`${base(tenantId)}/cases/${caseId}/catalogue`, post({ hcpcs, item_id: itemId }));

export interface FilingRow {
  kind: string;
  label: string;
  /** The client's folder or label. Empty: filed under the type name. */
  folder: string;
  filed_under: string;
}

export const fetchFiling = (tenantId: string) => apiCall<{ rows: FilingRow[] }>(`${base(tenantId)}/filing`);
export const saveFiling = (tenantId: string, folders: Record<string, string>) =>
  apiCall<{ rows: FilingRow[] }>(`${base(tenantId)}/filing`, put({ folders }));

// ---- Quality: accuracy, learning from corrections, audits, Shadow, sales opportunities ----

export interface AccuracyRow {
  key: string;
  label: string;
  checked: number;
  right: number;
  wrong: number;
  /** Right as a share of checked. Null when nothing was checked. */
  percent: number | null;
}

export interface AccuracyReport {
  since: string;
  until: string;
  overall: AccuracyRow;
  by_field: AccuracyRow[];
  by_document: AccuracyRow[];
  by_method: AccuracyRow[];
  by_level: AccuracyRow[];
  by_source: AccuracyRow[];
  definitions: { term: string; meaning: string }[];
}

export interface ProductFamily {
  key: string;
  name: string;
  policy_id: string;
  policy_title: string;
  diagnoses: string[];
  codes: string[];
}

export interface QualitySettings {
  audit_percent: number;
  audit_floor: number;
  learn_after: number;
  families_off: string[];
}

export interface QualitySettingsView extends QualitySettings {
  families: ProductFamily[];
  min_audited: number;
}

export interface Suggestion {
  key: string;
  /** `label`: a reader hint. `rule`: a draft of a rule set. */
  kind: "label" | "rule" | string;
  text: string;
  field: string;
  count: number;
  case_ids: string[];
}

export interface ReaderHint {
  id: string;
  field: string;
  sender: string;
  label: string;
  approved_at: string;
}

export interface Suggestions {
  suggestions: Suggestion[];
  hints: ReaderHint[];
  learn_after: number;
  /** After an approval: what was done, in words. */
  result?: string;
}

export interface GoldenCase {
  id: string;
  name: string;
  case_id: string | null;
  fields: number;
  text_only: boolean;
  made_at: string;
}

export interface AuditView {
  item_id: string;
  case_id: string;
  number: string;
  state: string;
  members: string[];
  member_names: string[];
  fields: { name: string; label: string; value: string }[];
  activity: string[];
}

export interface MemberAudit {
  member: string;
  name: string;
  level: Level;
  audited: number;
  right: number;
  percent: number | null;
  warning: boolean;
  advice: string;
}

export interface TeamAudits {
  members: MemberAudit[];
  audit_floor: number;
  min_audited: number;
}

export interface ShadowRow {
  member: string;
  name: string;
  stage: string;
  step: string;
  level: Level;
  compared: number;
  agreed: number;
  percent: number | null;
  ready: string;
  basis: string;
  disagreements: { case_id: string; number: string; what: string }[];
}

export interface ShadowReport {
  days: number;
  rows: ShadowRow[];
  ready_for_suggest: string;
  ready_for_automatic: string;
}

export interface WeekSummary {
  week: string;
  made_at: string;
  data: {
    checked?: number;
    accuracy?: number | null;
    last_week_accuracy?: number | null;
    changes?: { field: string; from: number; to: number; checked: number }[];
    open_suggestions?: number;
    open_audits?: number;
    warnings?: string[];
  };
}

export interface SalesOpportunity {
  key: string;
  patient_id: string;
  patient_name: string;
  case_id: string | null;
  family: string;
  family_name: string;
  diagnosis: string;
  codes: string[];
  reason: string;
  policy_id: string;
  policy_title: string;
  payer_id: string;
  payer_name: string;
  verified: "active" | "inactive" | "not_checked" | string;
  verified_label: string;
}

export interface SalesOpportunities {
  found: SalesOpportunity[];
  patients: number;
  total: number;
  families: ProductFamily[];
}

const quality = (tenantId: string) => `${base(tenantId)}/quality`;

export const fetchAccuracy = (tenantId: string, since: string, until: string) =>
  apiCall<AccuracyReport>(`${quality(tenantId)}/accuracy?${new URLSearchParams({ since, until }).toString()}`);
export const fetchQualitySettings = (tenantId: string) =>
  apiCall<QualitySettingsView>(`${quality(tenantId)}/settings`);
export const saveQualitySettings = (tenantId: string, settings: QualitySettings) =>
  apiCall<QualitySettingsView>(`${quality(tenantId)}/settings`, put(settings));
export const fetchSuggestions = (tenantId: string) => apiCall<Suggestions>(`${quality(tenantId)}/suggestions`);
export const approveSuggestion = (tenantId: string, key: string) =>
  apiCall<Suggestions>(`${quality(tenantId)}/suggestions/approve`, post({ key }));
export const dismissSuggestion = (tenantId: string, key: string, reason: string) =>
  apiCall<Suggestions>(`${quality(tenantId)}/suggestions/dismiss`, post({ key, reason }));
export const removeHint = (tenantId: string, hintId: string) =>
  apiCall<Suggestions>(`${quality(tenantId)}/hints/${hintId}/remove`, post());
export const fetchGolden = (tenantId: string) => apiCall<GoldenCase[]>(`${quality(tenantId)}/golden`);
export const makeGolden = (tenantId: string, caseId: string) =>
  apiCall<GoldenCase[]>(`${quality(tenantId)}/golden`, post({ case_id: caseId }));
export const removeGolden = (tenantId: string, itemId: string) =>
  apiCall<GoldenCase[]>(`${quality(tenantId)}/golden/${itemId}/remove`, post());
export const fetchAudit = (tenantId: string, itemId: string) =>
  apiCall<AuditView>(`${quality(tenantId)}/audits/${itemId}`);
export const recordAudit = (
  tenantId: string,
  itemId: string,
  result: { wrong_fields: string[]; wrong_members: string[]; note: string },
) => apiCall<AuditView>(`${quality(tenantId)}/audits/${itemId}`, post(result));
export const fetchTeamAudits = (tenantId: string) => apiCall<TeamAudits>(`${quality(tenantId)}/team`);
export const moveBackToSuggest = (tenantId: string, member: string) =>
  apiCall<TeamAudits>(`${quality(tenantId)}/team/${member}/suggest`, post());
export const fetchShadowReport = (tenantId: string, days: number) =>
  apiCall<ShadowReport>(`${quality(tenantId)}/shadow?days=${days}`);
export const fetchWeekSummaries = (tenantId: string) => apiCall<WeekSummary[]>(`${quality(tenantId)}/summaries`);
export const makeWeekSummary = (tenantId: string) =>
  apiCall<WeekSummary[]>(`${quality(tenantId)}/summaries`, post());
export const fetchSalesOpportunities = (
  tenantId: string,
  filters: { family?: string; diagnosis?: string; payer?: string } = {},
) => {
  const query = new URLSearchParams(Object.entries(filters).filter(([, value]) => Boolean(value)) as [string, string][]);
  const text = query.toString();
  return apiCall<SalesOpportunities>(`${base(tenantId)}/sales-opportunities${text ? `?${text}` : ""}`);
};
export const dismissSalesOpportunity = (tenantId: string, key: string, reason: string) =>
  apiCall<SalesOpportunities>(`${base(tenantId)}/sales-opportunities/dismiss`, post({ key, reason }));
export const startSalesOrder = (tenantId: string, key: string) =>
  apiCall<{ order_id: string; number: string }>(`${base(tenantId)}/sales-opportunities/start`, post({ key }));

// ---- Voice AI calls (`/cases/{id}/calls`, `/call-settings`) ----------------------------

export interface VoiceCallLine {
  speaker: string;
  text: string;
}

export interface VoiceCallValue {
  name: string;
  label: string;
  value: string;
  quote: string;
  proven: boolean;
  why: string;
}

export interface VoiceCall {
  id: string;
  purpose: string;
  purpose_label: string;
  state: string;
  state_label: string;
  review: string;
  review_label: string;
  attempt: number;
  to_label: string;
  outcome: string;
  script_version: string;
  created_at: string;
  due_at: string | null;
  placed_at: string | null;
  ended_at: string | null;
  has_recording: boolean;
  lines: VoiceCallLine[];
  values: VoiceCallValue[];
  problems: string[];
  corrected: Record<string, string>;
  options: { starts_at: string; words: string }[];
  fields: { name: string; label: string }[];
}

export interface VoiceCalls {
  calls: VoiceCall[];
}

export interface CallSettings {
  patient_schedule: boolean;
  payer_benefits: boolean;
  payer_auth_status: boolean;
  call_start: string;
  call_end: string;
  per_day: number;
  retries: number;
  retry_minutes: number;
  caller_number_id: string;
}

export interface CallSettingsView extends CallSettings {
  connected: boolean;
  purposes: { key: string; label: string; script_version: string }[];
}

const calls = (tenantId: string, caseId: string) => `${base(tenantId)}/cases/${caseId}/calls`;
export const fetchCaseCalls = (tenantId: string, caseId: string) => apiCall<VoiceCalls>(calls(tenantId, caseId));
export const confirmCall = (tenantId: string, caseId: string, callId: string, values: Record<string, string>) =>
  apiCall<VoiceCalls>(`${calls(tenantId, caseId)}/${callId}/confirm`, post({ values }));
export const discardCall = (tenantId: string, caseId: string, callId: string) =>
  apiCall<VoiceCalls>(`${calls(tenantId, caseId)}/${callId}/discard`, post());
export const cancelCall = (tenantId: string, caseId: string, callId: string) =>
  apiCall<VoiceCalls>(`${calls(tenantId, caseId)}/${callId}/cancel`, post());
export const fetchCallSettings = (tenantId: string) => apiCall<CallSettingsView>(`${base(tenantId)}/call-settings`);
export const saveCallSettings = (tenantId: string, settings: CallSettings) =>
  apiCall<CallSettingsView>(`${base(tenantId)}/call-settings`, put(settings));
