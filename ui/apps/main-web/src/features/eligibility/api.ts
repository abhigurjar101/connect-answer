import {
  acceptEligibilitySuggestionApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdSuggestionsIndexAcceptPost,
  addEligibilityBatchApiV1TenantsTenantIdCoverageEligibilityBatchesPost,
  addEligibilityUpcomingBatchApiV1TenantsTenantIdCoverageEligibilityBatchesUpcomingPost,
  cancelEligibilityCheckApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdCancelPost,
  dismissEligibilitySuggestionApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdSuggestionsIndexDismissPost,
  eligibilityKnownOnApiV1TenantsTenantIdCoverageEligibilityKnownGet,
  getEligibilityBatchApiV1TenantsTenantIdCoverageEligibilityBatchesBatchIdGet,
  getEligibilityCheckApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdGet,
  getEligibilityPayerAnswerApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdPayerAnswerGet,
  getEligibilityPayerRequirementsApiV1TenantsTenantIdCoverageEligibilityPayersPayerIdRequirementsGet,
  getEligibilitySettingsApiV1TenantsTenantIdCoverageEligibilitySettingsGet,
  getEligibilityUsageApiV1TenantsTenantIdCoverageEligibilityUsageGet,
  getEligibilityVerificationNoteApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdVerificationNoteGet,
  listEligibilityBatchesApiV1TenantsTenantIdCoverageEligibilityBatchesGet,
  listEligibilityChecksApiV1TenantsTenantIdCoverageEligibilityChecksGet,
  listEligibilityPayersApiV1TenantsTenantIdCoverageEligibilityPayersGet,
  mapEligibilityPayerApiV1TenantsTenantIdCoverageEligibilityPayersPayerIdMappingPut,
  recordEligibilityManualResultApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdManualResultPost,
  resolveEligibilityCheckApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdResolvePost,
  retryEligibilityCheckApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdRetryPost,
  runEligibilityCheckApiV1TenantsTenantIdCoverageEligibilityChecksPost,
  saveEligibilitySettingsApiV1TenantsTenantIdCoverageEligibilitySettingsPut,
  saveEligibilityVerificationNoteApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdVerificationNotePost,
  type EligibilityAmountModel,
  type EligibilityAnswerModel,
  type EligibilityBatchDetail,
  type EligibilityBatchModel,
  type EligibilityBatchResponse,
  type EligibilityBatchRowModel,
  type EligibilityCataloguePayerModel,
  type EligibilityCheckBody,
  type EligibilityCheckDetail,
  type EligibilityCheckModel,
  type EligibilityDocumentModel,
  type EligibilityFieldModel,
  type EligibilityLineEstimateModel,
  type EligibilityLineModel,
  type EligibilityManualBody,
  type EligibilityMemberBody,
  type EligibilityMoveModel,
  type EligibilityQuestionModel,
  type EligibilityRequirementsResponse,
  type EligibilityResolveBody,
  type EligibilityRunBody,
  type EligibilitySettingsModel,
  type EligibilitySettingsResponse,
  type EligibilitySuggestionModel,
  type EligibilityUsageResponse,
  type EligibilityUsageRowModel,
  type EligibilityVerdictModel,
  type EligibilityVerificationNoteResponse,
  type GetEligibilityBatchApiV1TenantsTenantIdCoverageEligibilityBatchesBatchIdGetParams,
  type ListEligibilityBatchesApiV1TenantsTenantIdCoverageEligibilityBatchesGetParams,
  type ListEligibilityChecksApiV1TenantsTenantIdCoverageEligibilityChecksGetParams,
} from "@connect/api-contracts";
import type { PermissionCode } from "@connect/permissions";

import { guarded, NoAccessError } from "../../lib/access";
import { ApiError, apiCall } from "../../lib/api";
import { only, type Page } from "../records/hooks";

/**
 * The eligibility screens' calls to coverage's `/coverage/eligibility` routes: checks and
 * their answers, batches, the provider's payer catalogue, a payer's requirements, the
 * settings and the meter. Every list is searched, filtered, sorted and paged by the route.
 * Code on the server decides every answer; the browser only shows it.
 */

export type Check = EligibilityCheckModel;
/** The route always sends every field of the business answers and the payer's document
 *  (defaults included); the generated types mark those with a default as optional. */
type Strict<T> = T extends (infer U)[] ? Strict<U>[] : T extends object ? { [K in keyof T]-?: Strict<Exclude<T[K], undefined>> } : T;
export type CheckDetail = Omit<EligibilityCheckDetail, "verdict" | "document"> & { verdict?: Verdict | null; document?: PayerDocument | null };
export type Answer = EligibilityAnswerModel;
export type Amount = EligibilityAmountModel;
export type Move = EligibilityMoveModel;
export type Batch = EligibilityBatchModel;
export type BatchDetail = EligibilityBatchDetail;
export type Verdict = Strict<EligibilityVerdictModel>;
export type Question = Strict<EligibilityQuestionModel>;
export type Line = Strict<EligibilityLineModel>;
export type LineEstimate = Strict<EligibilityLineEstimateModel>;
export type Suggestion = Strict<EligibilitySuggestionModel>;
export type PayerDocument = Strict<EligibilityDocumentModel>;
export type BatchResponse = EligibilityBatchResponse;
export type BatchRow = EligibilityBatchRowModel;
export type CataloguePayer = EligibilityCataloguePayerModel;
export type Requirements = EligibilityRequirementsResponse;
export type Field = EligibilityFieldModel;
export type Member = EligibilityMemberBody;
export type CheckBody = EligibilityCheckBody;
export type RunBody = EligibilityRunBody;
export type ManualBody = EligibilityManualBody;
export type ResolveBody = EligibilityResolveBody;
export type Settings = EligibilitySettingsResponse;
export type SettingsInput = EligibilitySettingsModel;
export type Usage = EligibilityUsageResponse;
export type UsageRow = EligibilityUsageRowModel;
export type State = Check["state"];
export type VerificationNote = EligibilityVerificationNoteResponse;

/* ---------- words ---------- */

export const STATE: Record<State, string> = {
  requested: "Requested",
  waiting_for_details: "Waiting for details",
  queued: "Queued",
  in_progress: "In progress",
  complete: "Complete",
  payer_error: "Payer error",
  rejected: "Rejected",
  needs_person: "Needs a person",
  cancelled: "Cancelled",
};

export const DECISION: Record<string, string> = {
  clear: "Used automatically",
  unclear: "Sent to a person",
  manual_needed: "To check by hand",
  manual: "Recorded by hand",
  accepted: "Accepted by a person",
  not_usable: "Not usable",
};

export const COVERAGE: Record<string, string> = { active: "Active", inactive: "Inactive", unknown: "Unknown" };

export const REASON: Record<string, string> = {
  asked: "Asked by a person",
  batch: "Part of a batch",
  intake: "Asked by Intake",
  before_delivery: "Re-check before a delivery",
  before_appointment: "Re-check before an appointment",
  monthly_rental: "Monthly re-check of a rental",
  monthly_resupply: "Monthly re-check of a resupply enrolment",
  policy_changed: "Re-check after the policy changed",
  stale: "Re-check: the kept answer was too old",
  other_policy: "Check of another policy that was found",
};

export const CERTAINTY: Record<string, string> = { yes: "Yes", no: "No", unknown: "Unknown" };

/** The checks list's quick filter by what happened with the answer. */
export const OUTCOME: Record<string, string> = { clear: "Used (clear, by hand or accepted)", needs_person: "Needs a person" };

export const MODE: Record<string, string> = { purchase: "Purchase", rental: "Rental", "": "Purchase or rental not said" };

export const NETWORK: Record<string, string> = { in: "In network", out: "Out of network", any: "No network split", none: "No network", not_applicable: "Not applicable" };

/** The item categories of the default tables, in words. */
export const CATEGORY: Record<string, string> = {
  diabetic: "Diabetic supplies",
  motorized_wheelchair: "Motorized wheelchair",
  manual_wheelchair: "Manual wheelchair",
  oxygen: "Oxygen",
  respiratory: "Respiratory equipment",
  hospital_bed: "Hospital bed",
  orthotics: "Orthotics",
  prosthetics: "Prosthetics",
  other_dme: "Other equipment",
};

/** The questions a client may require before an answer is used by itself. */
export const QUESTION: Record<string, string> = {
  covered: "Covered on the date of service",
  payer: "Right payer to bill",
  items: "Each ordered item covered",
  before_delivery: "What is needed before delivery",
  patient_owes: "What the patient will owe",
  in_network: "In network",
  line_choice: "The payer's line for each item",
  identity: "The patient matches",
};

export const MANUAL_HOW: Record<string, string> = { phone: "Phone call", portal: "Payer portal", fax: "Fax", other: "Other" };

export const DIFFERENCE: Record<string, string> = {
  coverage_ended: "Coverage ended",
  coverage_started: "Coverage started",
  plan_changed: "The plan changed",
  deductible_reset: "The deductible was reset",
  authorization_now_required: "Authorization is now required",
};

export const MISSING_WHY: Record<string, string> = {
  missing: "Missing",
  invalid: "Not in the form the payer takes",
  too_long: "Longer than the payer takes",
  not_allowed: "Not a value the payer takes",
  unsupported: "The payer needs it and Connect Answer cannot send it yet",
};

/** The X12 service types offered as boxes; any other code can be typed. */
export const SERVICE_TYPES: Record<string, string> = {
  "12": "Durable medical equipment purchase",
  "18": "Durable medical equipment rental",
  "30": "Health benefit plan coverage",
  DM: "Durable medical equipment",
  "1": "Medical care",
  "33": "Chiropractic",
  "98": "Professional (physician) visit, office",
  AL: "Vision (optometry)",
};

export const serviceTypeText = (code: string) => (SERVICE_TYPES[code] ? `${code} ${SERVICE_TYPES[code]}` : code);

/** Each field a payer can ask for, in the coverage module's words. */
export const FIELD_LABEL: Record<string, string> = {
  member_id: "Member ID",
  first_name: "Patient first name",
  last_name: "Patient last name",
  birth_date: "Patient date of birth",
  gender: "Patient gender",
  group_number: "Group number",
  provider_npi: "Provider NPI",
  provider_name: "Provider name",
  provider_tax_id: "Provider tax id",
  submitter_id: "Submitter id",
  service_date: "Date of service",
  subscriber_member_id: "Subscriber member ID",
  subscriber_first_name: "Subscriber first name",
  subscriber_last_name: "Subscriber last name",
  subscriber_birth_date: "Subscriber date of birth",
  subscriber_relationship: "Relationship to the subscriber",
};

export const fieldLabel = (name: string) => FIELD_LABEL[name] ?? name.replace(/_/g, " ");

/** "Received to Needs a person". */
export const moveText = (move: Move) => [move.from_state ? STATE[move.from_state] : "", STATE[move.to_state]].filter(Boolean).join(" to ");

/* ---------- what a person may do ---------- */

const OPEN: State[] = ["requested", "waiting_for_details", "queued", "in_progress", "payer_error", "rejected", "needs_person"];

export const isOpen = (state: State) => OPEN.includes(state);
/** Still moving on its own: the page looks again. */
export const isMoving = (state: State) => state === "requested" || state === "queued" || state === "in_progress";
export const canRetry = (state: State) => ["payer_error", "needs_person", "rejected", "waiting_for_details", "queued"].includes(state);
/** A rejected request, or one that waits for details, goes again only with details. */
export const retryNeedsDetails = (state: State) => state === "rejected" || state === "waiting_for_details";
export const canCancel = isOpen;
export const canRecordManual = isOpen;
export const canResolve = (check: Check) => check.state === "complete" && ["unclear", "clear", "accepted", "not_usable"].includes(check.decision);

/* ---------- calls ---------- */

/** Eligibility is not switched on for the organization, or not connected to a provider. A
 *  plain notice, not an error: it is shown wherever a "no access" notice is shown. */
export class EligibilityNotice extends NoAccessError {
  readonly notice: "off" | "not_connected";

  constructor(notice: "off" | "not_connected") {
    super("coverage.eligibility.see", "eligibility");
    this.name = "EligibilityNotice";
    this.notice = notice;
    this.message = notice === "off" ? OFF_TEXT : NOT_CONNECTED_TEXT;
  }
}

export const OFF_TEXT = "Eligibility is not switched on for your organization. Connect Answer switches it on with you; when Intake is on, Intake's checks use it too.";
export const NOT_CONNECTED_TEXT = "Eligibility is not connected to a provider yet. Nothing is sent to a payer until it is.";

export const isEligibilityNotice = (error: unknown): error is EligibilityNotice => error instanceof EligibilityNotice;

/** The route's own codes say which: no message's words are matched. */
function noticeOf(caught: unknown): EligibilityNotice | null {
  if (!(caught instanceof ApiError)) return null;
  if (caught.code === "eligibility_not_switched_on") return new EligibilityNotice("off");
  if (caught.code === "eligibility_not_connected") return new EligibilityNotice("not_connected");
  return null;
}

/** One call that needs `permission`. A missing permission names it; Eligibility switched
 *  off or not connected becomes a plain notice. */
async function ask<T>(permission: PermissionCode, what: string, call: () => Promise<T>): Promise<T> {
  let notice: EligibilityNotice | null = null;
  try {
    return await guarded(permission, what, async () => {
      try {
        return await call();
      } catch (caught: unknown) {
        notice = noticeOf(caught);
        throw caught;
      }
    });
  } catch (caught: unknown) {
    if (notice) throw notice;
    throw caught;
  }
}

/** A check's detail as the screens read it (see `Strict`). */
type Shown<T> = T extends EligibilityCheckDetail ? CheckDetail : T;
const see = <T>(what: string, call: () => Promise<T>) => ask("coverage.eligibility.see", what, call) as Promise<Shown<T>>;
const run = <T>(what: string, call: () => Promise<T>) => ask("coverage.eligibility.run", what, call) as Promise<Shown<T>>;
const decide = <T>(what: string, call: () => Promise<T>) => ask("coverage.eligibility.decide", what, call) as Promise<Shown<T>>;
const setup = <T>(what: string, call: () => Promise<T>) => ask("coverage.eligibility.settings.change", what, call);

/** The list takes times for "requested": a day chosen "from" starts at its local midnight
 *  and a day chosen "to" takes the whole day. */
export const dayFrom = (day: string | undefined) => (day ? new Date(`${day}T00:00:00`).toISOString() : "");
export const dayTo = (day: string | undefined) => (day ? new Date(`${day}T23:59:59.999`).toISOString() : "");

export interface CheckSearch {
  q?: string;
  /** One state, or several (the "Needs you" list). */
  status?: string | string[];
  payer_id?: string;
  contact_id?: string;
  policy_id?: string;
  batch_id?: string;
  order_id?: string;
  /** `clear` or `needs_person`. */
  outcome?: string;
  requested_from?: string;
  requested_to?: string;
  service_from?: string;
  service_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

type CheckParams = ListEligibilityChecksApiV1TenantsTenantIdCoverageEligibilityChecksGetParams;

export const fetchChecks = (tenantId: string, search: CheckSearch = {}): Promise<Page<Check>> => {
  const { status, requested_from, requested_to, outcome, ...rest } = search;
  const params = only({ ...rest, requested_from: dayFrom(requested_from), requested_to: dayTo(requested_to) }) as CheckParams;
  if (outcome === "clear" || outcome === "needs_person") params.outcome = outcome;
  const states = (Array.isArray(status) ? status : status ? [status] : []) as State[];
  if (states.length > 0) params.status = states;
  return see("the eligibility checks", () => listEligibilityChecksApiV1TenantsTenantIdCoverageEligibilityChecksGet(tenantId, params)).then((found) => ({
    rows: found.checks,
    total: found.total,
  }));
};

export const fetchCheck = (tenantId: string, id: string): Promise<CheckDetail> =>
  see("this eligibility check", () => getEligibilityCheckApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdGet(tenantId, id));

/** The provider's whole answer, read only when a person asks for it. */
export const fetchPayerAnswer = (tenantId: string, id: string) =>
  see("the payer's answer", () => getEligibilityPayerAnswerApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdPayerAnswerGet(tenantId, id)).then((found) => found.answer);

/** The member's details with the empty ones left out. */
export function memberBody(member: Member): Member {
  const kept: Member = {};
  for (const [key, value] of Object.entries(member) as [keyof Member, string | undefined][]) {
    const text = (value ?? "").trim();
    if (text) kept[key] = text;
  }
  return kept;
}

export function runBody(input: RunBody): RunBody {
  const body: RunBody = {};
  if (input.payer_id?.trim()) body.payer_id = input.payer_id.trim();
  if (input.contact_id) body.contact_id = input.contact_id;
  if (input.policy_id) body.policy_id = input.policy_id;
  if (input.order_id) body.order_id = input.order_id;
  if (input.branch_id) body.branch_id = input.branch_id;
  if (input.provider_npi?.trim()) body.provider_npi = input.provider_npi.trim();
  if (input.service_date) body.service_date = input.service_date;
  if (input.service_types && input.service_types.length > 0) body.service_types = input.service_types;
  const member = memberBody(input.member ?? {});
  if (Object.keys(member).length > 0) body.member = member;
  if (input.force) body.force = true;
  return body;
}

export const runCheck = (tenantId: string, input: RunBody) => run("running eligibility checks", () => runEligibilityCheckApiV1TenantsTenantIdCoverageEligibilityChecksPost(tenantId, runBody(input)));

/** Again; with `member`, with those details corrected or added. */
export const retryCheck = (tenantId: string, id: string, member: Member | null = null) => {
  const given = member ? memberBody(member) : null;
  return run("running eligibility checks again", () =>
    retryEligibilityCheckApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdRetryPost(tenantId, id, given && Object.keys(given).length > 0 ? given : null),
  );
};

export const cancelCheck = (tenantId: string, id: string, reason: string) =>
  run("cancelling eligibility checks", () => cancelEligibilityCheckApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdCancelPost(tenantId, id, { reason: reason.trim() }));

export const recordManual = (tenantId: string, id: string, body: ManualBody) =>
  decide("recording a result checked by hand", () => recordEligibilityManualResultApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdManualResultPost(tenantId, id, body));

export const resolveCheck = (tenantId: string, id: string, body: ResolveBody) =>
  decide("deciding eligibility checks", () => {
    const sent: ResolveBody = { usable: body.usable };
    if (body.note?.trim()) sent.note = body.note.trim();
    if (body.confirmed_order && body.confirmed_order.length > 0) sent.confirmed_order = body.confirmed_order;
    return resolveEligibilityCheckApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdResolvePost(tenantId, id, sent);
  });

/** What was known about a policy's coverage at the end of a day; null when nothing was. */
export const fetchKnown = (tenantId: string, policyId: string, on: string) =>
  see("what was known about this policy", () => eligibilityKnownOnApiV1TenantsTenantIdCoverageEligibilityKnownGet(tenantId, { policy_id: policyId, on })).then((found) => found.check as CheckDetail | null);

/* ---------- batches ---------- */

export const MAX_BATCH = 500;

export const addBatch = (tenantId: string, name: string, rows: CheckBody[]) =>
  run("running eligibility batches", () => {
    const body: { name?: string; checks: CheckBody[] } = { checks: rows };
    if (name.trim()) body.name = name.trim();
    return addEligibilityBatchApiV1TenantsTenantIdCoverageEligibilityBatchesPost(tenantId, body);
  });

/** Every delivery and appointment on a day, each policy in force then. */
export const addUpcoming = (tenantId: string, day: string) =>
  run("running eligibility batches", () => addEligibilityUpcomingBatchApiV1TenantsTenantIdCoverageEligibilityBatchesUpcomingPost(tenantId, { day }));

/** A batch with a page of its checks. */
export const fetchBatch = (tenantId: string, id: string, search: { status?: string; sort?: string; limit?: number; offset?: number } = {}): Promise<BatchDetail> => {
  const { status, ...rest } = search;
  const params = only({ ...rest }) as GetEligibilityBatchApiV1TenantsTenantIdCoverageEligibilityBatchesBatchIdGetParams;
  if (status) params.status = [status as State];
  return see("this batch", () => getEligibilityBatchApiV1TenantsTenantIdCoverageEligibilityBatchesBatchIdGet(tenantId, id, params));
};

export interface BatchSearch {
  q?: string;
  created_from?: string;
  created_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

/** The organization's batches, searched, by day, sorted and paged by the route. */
export const fetchBatches = (tenantId: string, search: BatchSearch = {}): Promise<Page<Batch>> => {
  const { created_from, created_to, ...rest } = search;
  const params = only({ ...rest, created_from: dayFrom(created_from), created_to: dayTo(created_to) }) as ListEligibilityBatchesApiV1TenantsTenantIdCoverageEligibilityBatchesGetParams;
  return see("the eligibility batches", () => listEligibilityBatchesApiV1TenantsTenantIdCoverageEligibilityBatchesGet(tenantId, params)).then((found) => ({ rows: found.batches, total: found.total }));
};

/* ---------- corrections ---------- */

export const acceptSuggestion = (tenantId: string, checkId: string, index: number) =>
  decide("accepting a correction", () => acceptEligibilitySuggestionApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdSuggestionsIndexAcceptPost(tenantId, checkId, index));

/** A person picks which of the payer's lines applies to an item (`where` from its
 *  candidates). The answer is read again with the pick; who and when are kept. Not in the
 *  generated contract yet. */
export interface LinePick {
  line_key: string;
  where: string;
  by: string | null;
  at: string;
}

export const linePicksOf = (found: CheckDetail): LinePick[] => (found as CheckDetail & { line_picks?: LinePick[] }).line_picks ?? [];

export const pickLine = (tenantId: string, checkId: string, lineKey: string, where: string) =>
  decide("picking the payer's line", () =>
    apiCall<CheckDetail>(`/tenants/${tenantId}/coverage/eligibility/checks/${checkId}/line-picks`, { method: "POST", body: { line_key: lineKey, where } }),
  ) as Promise<CheckDetail>;

export const dismissSuggestion = (tenantId: string, checkId: string, index: number) =>
  decide("dismissing a correction", () => dismissEligibilitySuggestionApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdSuggestionsIndexDismissPost(tenantId, checkId, index));

/* ---------- payers ---------- */

export const fetchCatalogue = (tenantId: string, search: { q?: string; limit?: number; offset?: number } = {}): Promise<Page<CataloguePayer> & { connected: boolean }> =>
  see("the provider's payers", () => listEligibilityPayersApiV1TenantsTenantIdCoverageEligibilityPayersGet(tenantId, only({ ...search }))).then((found) => ({
    rows: found.payers,
    total: found.total,
    connected: found.connected,
  }));

/** For one of the organization's payers, by the provider's id it is mapped to. */
export const fetchRequirements = (tenantId: string, payerId: string) =>
  see("the payer's requirements", () => getEligibilityPayerRequirementsApiV1TenantsTenantIdCoverageEligibilityPayersPayerIdRequirementsGet(tenantId, payerId));

/** The provider's id for one of the organization's payers. Empty: the payer's own id. */
export const mapPayer = (tenantId: string, payerId: string, sourceId: string) =>
  setup("changing a payer's eligibility id", () => mapEligibilityPayerApiV1TenantsTenantIdCoverageEligibilityPayersPayerIdMappingPut(tenantId, payerId, { source_payer_id: sourceId.trim() }));

/* ---------- settings and usage ---------- */

export const fetchSettings = (tenantId: string) => see("the eligibility settings", () => getEligibilitySettingsApiV1TenantsTenantIdCoverageEligibilitySettingsGet(tenantId));

export const saveSettings = (tenantId: string, input: SettingsInput) =>
  setup("changing the eligibility settings", () => saveEligibilitySettingsApiV1TenantsTenantIdCoverageEligibilitySettingsPut(tenantId, input));

export const SETTING_RANGES = {
  threshold: [0, 100],
  freshness_hours: [1, 720],
  daily_cap: [1, 100000],
  days_before: [0, 30],
  max_attempts: [1, 10],
} as const;

const SETTING_WORDS: Record<keyof typeof SETTING_RANGES, string> = {
  threshold: "The threshold",
  freshness_hours: "How long an answer stays fresh",
  daily_cap: "The daily cap",
  days_before: "The days before a delivery or appointment",
  max_attempts: "The tries",
};

const CODE = /^[A-Z0-9]{1,3}$/;

/** Service types typed as "12, 18 30": upper case, once each. */
export const serviceTypesFrom = (text: string) => [...new Set(text.split(/[\s,;]+/).map((code) => code.trim().toUpperCase()).filter(Boolean))];

/** Why service types cannot be sent, or "". */
export function serviceTypesProblem(codes: string[]): string {
  if (codes.length > 10) return "At most 10 service types.";
  const wrong = codes.find((code) => !CODE.test(code));
  return wrong ? `"${wrong}" is not an X12 service type code (one to three letters or digits, such as 12, 18 or 30).` : "";
}

/** Why the settings cannot be saved as typed, or "". The API checks again. */
export function settingsProblem(input: SettingsInput): string {
  for (const [key, [low, high]] of Object.entries(SETTING_RANGES) as [keyof typeof SETTING_RANGES, readonly [number, number]][]) {
    const value = input[key];
    if (value === undefined || !Number.isInteger(value) || value < low || value > high) return `${SETTING_WORDS[key]} is a whole number from ${low} to ${high.toLocaleString()}.`;
  }
  return serviceTypesProblem(input.service_types ?? []);
}

export function settingsInput(settings: Settings): SettingsInput {
  return {
    threshold: settings.threshold ?? 90,
    freshness_hours: settings.freshness_hours ?? 24,
    daily_cap: settings.daily_cap ?? 300,
    days_before: settings.days_before ?? 2,
    monthly: settings.monthly ?? true,
    on_policy_change: settings.on_policy_change ?? true,
    check_other_policy: settings.check_other_policy ?? false,
    service_types: [...(settings.service_types ?? ["30", "DM", "12", "18"])],
    max_attempts: settings.max_attempts ?? 5,
    // The client's own tables travel with every save, so a save never drops them.
    required_questions: [...(settings.required_questions ?? ["covered", "items", "before_delivery"])],
    service_type_map: { ...(settings.service_type_map ?? {}) },
    note_keywords: { ...(settings.note_keywords ?? {}) },
    code_categories: { ...(settings.code_categories ?? {}) },
    note_rules: [...(settings.note_rules ?? [])],
    submitter_id: settings.submitter_id ?? "",
  };
}

/** Empty dates: the route's last 30 days. */
export const fetchUsage = (tenantId: string, since: string, until: string) =>
  see("the eligibility usage", () => getEligibilityUsageApiV1TenantsTenantIdCoverageEligibilityUsageGet(tenantId, only({ since, until })));

export interface UsageLine {
  key: string;
  started: number;
  calls: number;
}

/** The meter's rows added up by day or by payer: checks started and provider calls. */
export function usageBy(rows: UsageRow[], by: "day" | "payer_id"): UsageLine[] {
  const lines = new Map<string, UsageLine>();
  for (const row of rows) {
    const key = row[by];
    const line = lines.get(key) ?? { key, started: 0, calls: 0 };
    if (row.kind === "check_started") line.started += row.count;
    else line.calls += row.count;
    lines.set(key, line);
  }
  return [...lines.values()].sort((a, b) => (by === "day" ? b.key.localeCompare(a.key) : b.calls + b.started - (a.calls + a.started)));
}

/** The meter's rows added up by kind and outcome. */
export function usageByOutcome(rows: UsageRow[]): { key: string; kind: string; outcome: string; count: number }[] {
  const lines = new Map<string, { key: string; kind: string; outcome: string; count: number }>();
  for (const row of rows) {
    const key = `${row.kind}|${row.outcome}`;
    const line = lines.get(key) ?? { key, kind: row.kind, outcome: row.outcome, count: 0 };
    line.count += row.count;
    lines.set(key, line);
  }
  return [...lines.values()].sort((a, b) => b.count - a.count);
}

/* ---------- what a request needs before it is sent ---------- */

export interface Need {
  field: string;
  label: string;
  why: "missing" | "invalid" | "too_long" | "not_allowed" | "unsupported";
}

function matches(pattern: string, value: string): boolean {
  try {
    return new RegExp(`^(?:${pattern})$`).test(value);
  } catch {
    return true;
  }
}

/**
 * Exactly what the payer's rules find missing or wrong in a request, the same way the
 * coverage module checks it before anything is sent. `fields` holds what will be sent
 * (member details, `provider_npi`, `service_date`). The API checks again.
 */
export function needsOf(rules: Pick<Requirements, "fields" | "alternatives" | "service_types">, fields: Record<string, string>, serviceTypes: string[]): Need[] {
  const value = (name: string) => (fields[name] ?? "").trim();
  const found: Need[] = [];
  for (const rule of rules.fields) {
    const label = rule.label || fieldLabel(rule.name);
    const given = value(rule.name);
    if (!given) {
      if (rule.required) found.push({ field: rule.name, label, why: rule.known ? "missing" : "unsupported" });
      continue;
    }
    if (rule.max_length && given.length > rule.max_length) found.push({ field: rule.name, label, why: "too_long" });
    else if (rule.pattern) {
      if (!matches(rule.pattern, given)) found.push({ field: rule.name, label, why: "invalid" });
    } else if (rule.values.length > 0 && !rule.values.includes(given)) found.push({ field: rule.name, label, why: "not_allowed" });
  }
  if (rules.alternatives.length > 0 && !rules.alternatives.some((combo) => combo.every((name) => value(name)))) {
    const left = (combo: string[]) => combo.filter((name) => !value(name)).length;
    const smallest = rules.alternatives.reduce((best, combo) => (left(combo) < left(best) ? combo : best));
    const listed = new Set(found.map((need) => need.field));
    for (const name of smallest) if (!value(name) && !listed.has(name)) found.push({ field: name, label: fieldLabel(name), why: "missing" });
  }
  const npi = value("provider_npi");
  if (npi && !/^\d{10}$/.test(npi) && !found.some((need) => need.field === "provider_npi")) found.push({ field: "provider_npi", label: fieldLabel("provider_npi"), why: "invalid" });
  if (rules.service_types.length > 0) {
    for (const code of serviceTypes) if (!rules.service_types.includes(code)) found.push({ field: "service_type", label: `Service type ${code}`, why: "not_allowed" });
  }
  return found;
}

export const needText = (need: Need) =>
  ({
    missing: `${need.label} is missing`,
    invalid: `${need.label} is not in the form the payer takes`,
    too_long: `${need.label} is longer than the payer takes`,
    not_allowed: `${need.label} is not a value the payer takes`,
    unsupported: `the payer needs ${need.label}, which Connect Answer cannot send yet`,
  })[need.why];

/** Whole days from today to `day` (YYYY-MM-DD), either way. */
export function daysAway(day: string, from = new Date()): number {
  const start = new Date(from.getFullYear(), from.getMonth(), from.getDate()).getTime();
  const end = new Date(`${day}T00:00:00`).getTime();
  return Math.round(Math.abs(end - start) / 86400000);
}

/* ---------- a pasted list ---------- */

export const CSV_COLUMNS: { name: string; label: string }[] = [
  { name: "payer_id", label: "Your payer ID (not needed with a policy_id)" },
  { name: "member_id", label: "Member ID" },
  { name: "first_name", label: "First name" },
  { name: "last_name", label: "Last name" },
  { name: "birth_date", label: "Date of birth (YYYY-MM-DD or MM/DD/YYYY)" },
  { name: "gender", label: "Gender" },
  { name: "group_number", label: "Group number" },
  { name: "service_date", label: "Date of service (empty: today)" },
  { name: "service_types", label: "Service types, separated by spaces (empty: the settings)" },
  { name: "provider_npi", label: "Provider NPI (empty: the branch's)" },
  { name: "contact_id", label: "A contact's id in Connect Answer" },
  { name: "policy_id", label: "A policy's id in Connect Answer" },
];

const MEMBER_COLUMNS = ["member_id", "first_name", "last_name", "birth_date", "gender", "group_number"] as const;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export interface ParsedRow {
  line: number;
  body: CheckBody;
  problems: string[];
  /** Kept, but the check will wait for these details. */
  waits: string[];
}

/** One CSV line in cells, with quoted cells ("Sample, Jr.") and doubled quotes. */
function cells(line: string, separator: string): string[] {
  const out: string[] = [];
  let cell = "";
  let quoted = false;
  for (let index = 0; index < line.length; index += 1) {
    const char = line[index];
    if (quoted) {
      if (char === '"' && line[index + 1] === '"') {
        cell += '"';
        index += 1;
      } else if (char === '"') quoted = false;
      else cell += char;
    } else if (char === '"') quoted = true;
    else if (char === separator) {
      out.push(cell.trim());
      cell = "";
    } else cell += char;
  }
  out.push(cell.trim());
  return out;
}

/** A day typed as YYYY-MM-DD or MM/DD/YYYY, as YYYY-MM-DD; null when it is not a day. */
export function dayOf(text: string): string | null {
  const plain = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  const us = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(text);
  const [year, month, day] = plain ? [plain[1], plain[2], plain[3]] : us ? [us[3], us[1]!.padStart(2, "0"), us[2]!.padStart(2, "0")] : [];
  if (!year || !month || !day) return null;
  const date = new Date(`${year}-${month}-${day}T00:00:00`);
  if (Number.isNaN(date.getTime()) || date.getMonth() + 1 !== Number(month) || date.getDate() !== Number(day)) return null;
  return `${year}-${month}-${day}`;
}

/**
 * Reads a pasted list (comma, semicolon or tab separated, the first line naming the
 * columns) into the rows the batch route takes, with each row's problems. Nothing is sent
 * from here; a row with a problem is left out of the batch.
 */
export function parseList(text: string): { rows: ParsedRow[]; problem: string; unknown: string[] } {
  const lines = text.split(/\r?\n/).filter((line) => line.trim());
  if (lines.length === 0) return { rows: [], problem: "", unknown: [] };
  const first = lines[0]!;
  const separator = first.includes("\t") ? "\t" : first.includes(";") && !first.includes(",") ? ";" : ",";
  const header = cells(first, separator).map((name) => name.toLowerCase().replace(/[\s-]+/g, "_"));
  const known = new Set(CSV_COLUMNS.map((column) => column.name));
  const unknown = header.filter((name) => name && !known.has(name));
  if (!header.some((name) => name === "payer_id" || name === "policy_id")) {
    return { rows: [], problem: "The first line names the columns, and one of them is payer_id or policy_id.", unknown };
  }
  if (lines.length - 1 > MAX_BATCH) return { rows: [], problem: `At most ${MAX_BATCH} rows at once; this list has ${lines.length - 1}.`, unknown };
  const rows = lines.slice(1).map((line, index): ParsedRow => {
    const values = cells(line, separator);
    const cell = (name: string) => {
      const at = header.indexOf(name);
      return at < 0 ? "" : (values[at] ?? "").trim();
    };
    const problems: string[] = [];
    const body: CheckBody = {};
    const member: Member = {};
    if (cell("payer_id")) body.payer_id = cell("payer_id");
    for (const name of ["contact_id", "policy_id"] as const) {
      const id = cell(name);
      if (!id) continue;
      if (UUID.test(id)) body[name] = id;
      else problems.push(`${name} is not an id from Connect Answer.`);
    }
    if (!body.payer_id && !cell("policy_id")) problems.push("Give the payer ID or a policy_id.");
    for (const name of MEMBER_COLUMNS) {
      const value = cell(name);
      if (!value) continue;
      if (name === "birth_date") {
        const day = dayOf(value);
        if (day) member.birth_date = day;
        else problems.push(`The date of birth "${value}" is not a day.`);
      } else member[name] = value;
    }
    if (Object.keys(member).length > 0) body.member = member;
    const service = cell("service_date");
    if (service) {
      const day = dayOf(service);
      if (!day) problems.push(`The date of service "${service}" is not a day.`);
      else if (daysAway(day) > 400) problems.push("The date of service is more than a year away.");
      else body.service_date = day;
    }
    const codes = serviceTypesFrom(cell("service_types"));
    if (codes.length > 0) {
      const wrong = serviceTypesProblem(codes);
      if (wrong) problems.push(wrong);
      else body.service_types = codes;
    }
    const npi = cell("provider_npi");
    if (npi) {
      if (/^\d{10}$/.test(npi)) body.provider_npi = npi;
      else problems.push("The provider NPI is ten digits.");
    }
    const waits = body.policy_id || body.contact_id ? [] : (["member_id", "first_name", "last_name", "birth_date"] as const).filter((name) => !member[name]).map(fieldLabel);
    return { line: index + 2, body, problems, waits };
  });
  return { rows, problem: "", unknown };
}

/* ---------- reading an answer ---------- */

/** The amount of a kind, level and network, as the coverage module picks it. */
export function amountOf(amounts: Amount[], kind: string, level: string, network: string): Amount | null {
  for (const [lvl, net] of [
    [level, network],
    [level, ""],
    ["", network],
  ] as const) {
    const found = amounts.find((item) => item.kind === kind && item.level === lvl && item.network === net);
    if (found) return found;
  }
  return null;
}

/** A plan line ("Sample Health Plan, member SYN-1"). */
export function planText(plan: { payer: { value: string } | null; payer_id: { value: string } | null; member_id: { value: string } | null; kind: { value: string } | null }): string {
  return [plan.payer?.value || plan.payer_id?.value, plan.kind?.value, plan.member_id?.value ? `member ${plan.member_id.value}` : ""].filter(Boolean).join(", ");
}

/* ---------- the verification note ---------- */

/** The insurance verification note code writes from a check, where it would be saved and
 *  the newest one saved from it. */
export const fetchVerificationNote = (tenantId: string, checkId: string): Promise<VerificationNote> =>
  see("the verification note", () => getEligibilityVerificationNoteApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdVerificationNoteGet(tenantId, checkId));

/** Save the note to the order. `text` is the person's own wording; null saves the note as
 *  code wrote it. */
export const saveVerificationNote = (tenantId: string, checkId: string, text: string | null): Promise<VerificationNote> =>
  decide("saving verification notes", () =>
    saveEligibilityVerificationNoteApiV1TenantsTenantIdCoverageEligibilityChecksCheckIdVerificationNotePost(tenantId, checkId, text === null ? {} : { text }),
  );

/** Where the note goes, in words. */
export const noteTargetText = (note: VerificationNote) =>
  note.target_type === "intake_case" ? "the Intake order" : note.target_type === "order" ? "the order" : "";
