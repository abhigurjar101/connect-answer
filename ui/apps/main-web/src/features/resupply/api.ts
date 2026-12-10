import {
  addResupplyEnrolmentApiV1TenantsTenantIdResupplyEnrolmentsPost,
  broadcastResupplyAudienceApiV1TenantsTenantIdResupplyEnrolmentsAudienceBroadcastPost,
  clearMessagingContactTimesApiV1TenantsTenantIdMessagingContactsContactIdTimesDelete,
  enrolResupplyAudienceApiV1TenantsTenantIdResupplyEnrolmentsAudienceEnrolPost,
  getMessagingContactTimesApiV1TenantsTenantIdMessagingContactsContactIdTimesGet,
  listResupplyPrimaryHistoryApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdPrimaryHistoryGet,
  moveResupplyAudienceApiV1TenantsTenantIdResupplyEnrolmentsAudienceStatusPost,
  previewResupplyAudienceApiV1TenantsTenantIdResupplyEnrolmentsAudiencePost,
  previewResupplyEnrolAudienceApiV1TenantsTenantIdResupplyEnrolmentsAudienceEnrolPreviewPost,
  saveMessagingContactTimesApiV1TenantsTenantIdMessagingContactsContactIdTimesPut,
  setResupplyPrimaryApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdPrimaryRolePut,
  type MessagingContactTimesModel,
  type ResupplyAudienceFilter,
  type ResupplyAudienceResponse,
  type ResupplyEnrolAudienceResponse,
  type ResupplyEnrolFilter,
  type ResupplyPrimaryChangeModel,
  type ResupplyPrimaryModel,
  addResupplyProgramApiV1TenantsTenantIdResupplyProgramsPost,
  addResupplyQuestionSetApiV1TenantsTenantIdResupplyQuestionSetsPost,
  answerResupplyQuestionApiV1TenantsTenantIdResupplyCyclesCycleIdAnswersPost,
  cancelResupplyCycleApiV1TenantsTenantIdResupplyCyclesCycleIdCancelPost,
  changeResupplyProgramApiV1TenantsTenantIdResupplyProgramsProgramIdPut,
  changeResupplyQuestionSetApiV1TenantsTenantIdResupplyQuestionSetsSetIdPut,
  confirmResupplyCycleApiV1TenantsTenantIdResupplyCyclesCycleIdConfirmPost,
  deactivateResupplyProgramApiV1TenantsTenantIdResupplyProgramsProgramIdDeactivatePost,
  declineResupplyCycleApiV1TenantsTenantIdResupplyCyclesCycleIdDeclinePost,
  enrolManyInResupplyApiV1TenantsTenantIdResupplyEnrolmentsBulkPost,
  getResupplyCycleApiV1TenantsTenantIdResupplyCyclesCycleIdGet,
  getResupplyCycleQuestionsApiV1TenantsTenantIdResupplyCyclesCycleIdQuestionsGet,
  getResupplyEnrolmentApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdGet,
  getResupplyEnrolmentDueApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdDueGet,
  getResupplySummaryApiV1TenantsTenantIdResupplySummaryGet,
  listResupplyCycleHistoryApiV1TenantsTenantIdResupplyCyclesCycleIdHistoryGet,
  listResupplyCyclesApiV1TenantsTenantIdResupplyCyclesGet,
  listResupplyEnrolmentHistoryApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdHistoryGet,
  listResupplyEnrolmentsApiV1TenantsTenantIdResupplyEnrolmentsGet,
  listResupplyProgramsApiV1TenantsTenantIdResupplyProgramsGet,
  listResupplyQuestionSetsApiV1TenantsTenantIdResupplyQuestionSetsGet,
  moveManyResupplyEnrolmentsApiV1TenantsTenantIdResupplyEnrolmentsBulkStatusPost,
  notNowResupplyCycleApiV1TenantsTenantIdResupplyCyclesCycleIdNotNowPost,
  pauseResupplyEnrolmentApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdPausePost,
  reactivateResupplyProgramApiV1TenantsTenantIdResupplyProgramsProgramIdReactivatePost,
  resumeResupplyEnrolmentApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdResumePost,
  setResupplyNextDateApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdItemsCodeNextDatePut,
  stopResupplyEnrolmentApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdStopPost,
  type ListResupplyCyclesApiV1TenantsTenantIdResupplyCyclesGetParams,
  type ListResupplyEnrolmentsApiV1TenantsTenantIdResupplyEnrolmentsGetParams,
  type ResupplyBulkResponse,
  type ResupplyConfirmBody,
  type ResupplyCycleDetailModel,
  type ResupplyCycleItemModel,
  type ResupplyCycleModel,
  type ResupplyCycleMoveModel,
  type ResupplyCycleQuestionsResponse,
  type ResupplyDueItemModel,
  type ResupplyDueResponse,
  type ResupplyEnrolBody,
  type ResupplyEnrolmentModel,
  type ResupplyEnrolmentMoveModel,
  type ResupplyProgramBody,
  type ResupplyProgramItemModel,
  type ResupplyProgramModel,
  type ResupplyQuestionModel,
  type ResupplyQuestionSetBody,
  type ResupplyQuestionSetModel,
  type ResupplySummaryResponse,
  addResupplyCycleItemApiV1TenantsTenantIdResupplyCyclesCycleIdItemsPost,
  setResupplyCycleDetailApiV1TenantsTenantIdResupplyCyclesCycleIdDetailPut,
  type ResupplyOrderDetailBody,
  type ResupplyOrderDetailModel,
  type ResupplyPriceLineModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";

/** The resupply screens' calls: programs and their items, enrolments with each item's
 *  next date, the cycles that ask a contact, and the answer that makes the draft order. */

export type Program = ResupplyProgramModel;
export type ProgramInput = ResupplyProgramBody;
export type ProgramItem = ResupplyProgramItemModel;
export type Enrolment = ResupplyEnrolmentModel;
export type EnrolmentMove = ResupplyEnrolmentMoveModel;
export type Due = ResupplyDueResponse;
export type DueItem = ResupplyDueItemModel;
export type Cycle = ResupplyCycleModel;
export type CycleItem = ResupplyCycleItemModel;
export type CycleMove = ResupplyCycleMoveModel;
export type Answer = ResupplyConfirmBody;
export type QuestionSet = ResupplyQuestionSetModel;
export type QuestionSetInput = ResupplyQuestionSetBody;
export type Question = ResupplyQuestionModel;
export type CycleQuestions = ResupplyCycleQuestionsResponse;
export type Summary = ResupplySummaryResponse;
export type BulkResult = ResupplyBulkResponse;

export const QUESTION_KIND: Record<string, string> = { yes_no: "Yes or no", number: "A number", choice: "One of a few choices", text: "A few words" };
export const ANSWER_EFFECT: Record<string, string> = { none: "", skip_item: "Leaves its item out", needs_person: "A person looks first" };

/** A cycle without the sealed new address and insurance note. */
export type CycleRecord = Omit<ResupplyCycleDetailModel, "new_address" | "insurance_note">;

/** What a contact said changed, kept sealed on the cycle. */
export interface CycleChanges {
  address_changed: boolean;
  new_address: string;
  insurance_changed: boolean;
  insurance_note: string;
}

export const ENROLMENT_STATUS: Record<string, string> = { active: "Active", paused: "Paused", stopped: "Stopped" };

export const CYCLE_STATUS: Record<string, string> = {
  open: "Due",
  asking: "Asked",
  escalated: "Needs a person",
  confirmed: "Confirmed",
  ordered: "Ordered",
  declined: "Declined",
  not_now: "Not now",
  cancelled: "Cancelled",
};

/** The cycles still in hand, one per enrolment at most. */
export const LIVE_CYCLES = ["open", "asking", "escalated", "confirmed"] as const;
/** The cycles a contact's answer can still be recorded on. */
export const ANSWERABLE = ["open", "asking", "escalated"];

type EnrolmentStatus = NonNullable<ListResupplyEnrolmentsApiV1TenantsTenantIdResupplyEnrolmentsGetParams["status"]>[number];
type CycleStatus = NonNullable<ListResupplyCyclesApiV1TenantsTenantIdResupplyCyclesGetParams["status"]>[number];

const see = <T>(what: string, call: () => Promise<T>) => guarded("resupply.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("resupply.change", what, call);
const setup = <T>(what: string, call: () => Promise<T>) => guarded("resupply.settings.change", what, call);

/* ---------- programs ---------- */

export const fetchPrograms = (tenantId: string, search: { q?: string; include_inactive?: boolean; limit?: number; offset?: number } = {}): Promise<Page<Program>> =>
  see("the resupply programs", () => listResupplyProgramsApiV1TenantsTenantIdResupplyProgramsGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.programs, total: found.total }));

export const addProgram = (tenantId: string, program: ProgramInput) => setup("adding resupply programs", () => addResupplyProgramApiV1TenantsTenantIdResupplyProgramsPost(tenantId, program));

export const saveProgram = (tenantId: string, id: string, program: ProgramInput) =>
  setup("changing resupply programs", () => changeResupplyProgramApiV1TenantsTenantIdResupplyProgramsProgramIdPut(tenantId, id, program));

export const deactivateProgram = (tenantId: string, id: string) =>
  setup("deactivating resupply programs", () => deactivateResupplyProgramApiV1TenantsTenantIdResupplyProgramsProgramIdDeactivatePost(tenantId, id));

export const reactivateProgram = (tenantId: string, id: string) =>
  setup("reactivating resupply programs", () => reactivateResupplyProgramApiV1TenantsTenantIdResupplyProgramsProgramIdReactivatePost(tenantId, id));

/* ---------- enrolments ---------- */

export interface EnrolmentSearch {
  q?: string;
  status?: string;
  program_id?: string;
  contact_id?: string;
  due_from?: string;
  due_to?: string;
  limit?: number;
  offset?: number;
}

export const fetchEnrolments = (tenantId: string, search: EnrolmentSearch = {}): Promise<Page<Enrolment>> => {
  const { status, ...rest } = search;
  const params: ListResupplyEnrolmentsApiV1TenantsTenantIdResupplyEnrolmentsGetParams = only({ ...rest });
  if (status) params.status = [status as EnrolmentStatus];
  return see("the enrolments", () => listResupplyEnrolmentsApiV1TenantsTenantIdResupplyEnrolmentsGet(tenantId, params)).then((found) => ({ rows: found.enrolments, total: found.total }));
};

export const fetchEnrolment = (tenantId: string, id: string) => see("this enrolment", () => getResupplyEnrolmentApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdGet(tenantId, id));

export const fetchDue = (tenantId: string, id: string) => see("the enrolment's dates", () => getResupplyEnrolmentDueApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdDueGet(tenantId, id));

export const fetchEnrolmentHistory = (tenantId: string, id: string) =>
  see("the enrolment's history", () => listResupplyEnrolmentHistoryApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdHistoryGet(tenantId, id));

/** Enrols a contact. No codes means every item of the program. */
export const enrol = (tenantId: string, body: ResupplyEnrolBody) => {
  const sent: ResupplyEnrolBody = { program_id: body.program_id, contact_id: body.contact_id };
  if (body.order_id) sent.order_id = body.order_id;
  if (body.codes?.length) sent.codes = body.codes;
  if (body.branch_id) sent.branch_id = body.branch_id;
  return change("enrolling contacts", () => addResupplyEnrolmentApiV1TenantsTenantIdResupplyEnrolmentsPost(tenantId, sent));
};

export type EnrolmentMoveTo = "pause" | "resume" | "stop";

export const moveEnrolment = (tenantId: string, id: string, to: EnrolmentMoveTo, reason: string) => {
  const body = { reason: reason.trim() };
  if (to === "pause") return change("pausing enrolments", () => pauseResupplyEnrolmentApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdPausePost(tenantId, id, body));
  if (to === "resume") return change("resuming enrolments", () => resumeResupplyEnrolmentApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdResumePost(tenantId, id, body));
  return change("stopping enrolments", () => stopResupplyEnrolmentApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdStopPost(tenantId, id, body));
};

/** Moves an item's next date. The module only ever moves a date later. */
export const setNextDate = (tenantId: string, id: string, code: string, day: string) =>
  change("moving a date", () => setResupplyNextDateApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdItemsCodeNextDatePut(tenantId, id, code, { day }));

/* ---------- cycles ---------- */

export interface CycleSearch {
  q?: string;
  /** One status, or "live" for every cycle still in hand. */
  status?: string;
  enrolment_id?: string;
  contact_id?: string;
  due_from?: string;
  due_to?: string;
  limit?: number;
  offset?: number;
}

export const fetchCycles = (tenantId: string, search: CycleSearch = {}): Promise<Page<Cycle>> => {
  const { status, ...rest } = search;
  const params: ListResupplyCyclesApiV1TenantsTenantIdResupplyCyclesGetParams = only({ ...rest });
  if (status === "live") params.status = [...LIVE_CYCLES];
  else if (status) params.status = [status as CycleStatus];
  return see("the cycles", () => listResupplyCyclesApiV1TenantsTenantIdResupplyCyclesGet(tenantId, params)).then((found) => ({ rows: found.cycles, total: found.total }));
};

function record(detail: ResupplyCycleDetailModel): CycleRecord {
  const copy: Partial<ResupplyCycleDetailModel> = { ...detail };
  delete copy.new_address;
  delete copy.insurance_note;
  return copy as CycleRecord;
}

/** One cycle. The new address and insurance note are left out until they are opened. */
export const fetchCycle = (tenantId: string, id: string): Promise<CycleRecord> =>
  see("this cycle", () => getResupplyCycleApiV1TenantsTenantIdResupplyCyclesCycleIdGet(tenantId, id)).then(record);

/** The sealed part of a cycle, read only when a person opens it. */
export const fetchCycleChanges = (tenantId: string, id: string): Promise<CycleChanges> =>
  see("what the contact said changed", () => getResupplyCycleApiV1TenantsTenantIdResupplyCyclesCycleIdGet(tenantId, id)).then((found) => ({
    address_changed: found.address_changed,
    new_address: found.new_address,
    insurance_changed: found.insurance_changed,
    insurance_note: found.insurance_note,
  }));

export const fetchCycleHistory = (tenantId: string, id: string) => see("the cycle's history", () => listResupplyCycleHistoryApiV1TenantsTenantIdResupplyCyclesCycleIdHistoryGet(tenantId, id));

/** Records the contact's answer; the draft order is made once, with it. Items with no
 *  quantity are left out, and a change is sent only when it is ticked. */
export const confirmCycle = (tenantId: string, id: string, answer: Answer): Promise<CycleRecord> => {
  const body: Answer = { items: answer.items.filter((item) => item.quantity > 0) };
  if (answer.address_changed) {
    body.address_changed = true;
    body.new_address = (answer.new_address ?? "").trim();
  }
  if (answer.insurance_changed) {
    body.insurance_changed = true;
    body.insurance_note = (answer.insurance_note ?? "").trim();
  }
  if (answer.reference?.trim()) body.reference = answer.reference.trim();
  if (answer.answers?.length) body.answers = answer.answers;
  return change("recording what a contact needs", () => confirmResupplyCycleApiV1TenantsTenantIdResupplyCyclesCycleIdConfirmPost(tenantId, id, body)).then(record);
};

export type OrderDetail = ResupplyOrderDetailModel;
export type OrderDetailInput = ResupplyOrderDetailBody;
export type PriceLine = ResupplyPriceLineModel;

/** The old network choice of the patient's financial responsibility. */
export const NETWORK: Record<string, string> = { in: "In network", out: "Out of network" };

/** What the detail form sends from a cycle as read: its owner, assignee and detail. */
export function detailInputOf(cycle: Pick<CycleRecord, "owner_id" | "assignee_id" | "order_detail">): OrderDetailInput {
  const detail = cycle.order_detail;
  return {
    owner_id: cycle.owner_id ?? null,
    assignee_id: cycle.assignee_id ?? null,
    stat: detail?.stat ?? false,
    billing_on: detail?.billing_on ?? null,
    prescriber_id: detail?.prescriber_id ?? null,
    prescriber_name: detail?.prescriber_name ?? "",
    prescriber_npi: detail?.prescriber_npi ?? "",
    rendering_id: detail?.rendering_id ?? null,
    facility_id: detail?.facility_id ?? null,
    marketing_id: detail?.marketing_id ?? null,
    secondary_marketing_id: detail?.secondary_marketing_id ?? null,
    place_of_service: detail?.place_of_service ?? "",
    diagnoses: [...(detail?.diagnoses ?? [])],
    patient_resp: detail?.patient_resp ?? "",
    network: detail?.network ?? "",
    lines: [...(detail?.lines ?? [])],
  };
}

/** The owner, the assignee and the order's detail of a cycle still in hand, replaced
 *  whole; the draft order is made with the owner, assignee, ordering doctor and charges. */
export const saveCycleDetail = (tenantId: string, id: string, input: OrderDetailInput): Promise<CycleRecord> =>
  change("changing the resupply order", () => setResupplyCycleDetailApiV1TenantsTenantIdResupplyCyclesCycleIdDetailPut(tenantId, id, input)).then(record);

/** Adds a product to a cycle not yet answered (the old "Add Product"). */
export const addCycleItem = (tenantId: string, id: string, item: { code: string; label: string; quantity: number }): Promise<CycleRecord> =>
  change("adding products", () => addResupplyCycleItemApiV1TenantsTenantIdResupplyCyclesCycleIdItemsPost(tenantId, id, item)).then(record);

export const declineCycle = (tenantId: string, id: string, reason: string) =>
  change("recording a decline", () => declineResupplyCycleApiV1TenantsTenantIdResupplyCyclesCycleIdDeclinePost(tenantId, id, { reason: reason.trim() }));

/** "Not now": on the day named, else after the program's days. */
export const notNowCycle = (tenantId: string, id: string, day: string, reason: string) =>
  change("recording a not now", () => notNowResupplyCycleApiV1TenantsTenantIdResupplyCyclesCycleIdNotNowPost(tenantId, id, { day: day || null, reason: reason.trim() }));

export const cancelCycle = (tenantId: string, id: string, reason: string) =>
  change("cancelling cycles", () => cancelResupplyCycleApiV1TenantsTenantIdResupplyCyclesCycleIdCancelPost(tenantId, id, { reason: reason.trim() }));

/* ---------- counts, questions, many at once ---------- */

export const fetchSummary = (tenantId: string) => see("the resupply counts", () => getResupplySummaryApiV1TenantsTenantIdResupplySummaryGet(tenantId));

export const fetchQuestionSets = (tenantId: string) =>
  see("the question sets", () => listResupplyQuestionSetsApiV1TenantsTenantIdResupplyQuestionSetsGet(tenantId)).then((found) => found.question_sets);

export const saveQuestionSet = (tenantId: string, input: QuestionSetInput, id = "") =>
  setup("changing question sets", () =>
    id ? changeResupplyQuestionSetApiV1TenantsTenantIdResupplyQuestionSetsSetIdPut(tenantId, id, input) : addResupplyQuestionSetApiV1TenantsTenantIdResupplyQuestionSetsPost(tenantId, input),
  );

export const fetchCycleQuestions = (tenantId: string, cycleId: string) =>
  see("the cycle's questions", () => getResupplyCycleQuestionsApiV1TenantsTenantIdResupplyCyclesCycleIdQuestionsGet(tenantId, cycleId));

export const answerQuestion = (tenantId: string, cycleId: string, questionSetId: string, key: string, answer: string, reference = "") =>
  change("recording answers", () =>
    answerResupplyQuestionApiV1TenantsTenantIdResupplyCyclesCycleIdAnswersPost(tenantId, cycleId, { question_set_id: questionSetId, key, answer: answer.trim(), reference: reference.trim() }),
  );

export const enrolMany = (tenantId: string, programId: string, contactIds: string[], codes: string[] = []) =>
  change("enrolling contacts", () => enrolManyInResupplyApiV1TenantsTenantIdResupplyEnrolmentsBulkPost(tenantId, { program_id: programId, contact_ids: contactIds, codes }));

export const moveMany = (tenantId: string, enrolmentIds: string[], to: "active" | "paused" | "stopped", reason: string) =>
  change("changing enrolments", () => moveManyResupplyEnrolmentsApiV1TenantsTenantIdResupplyEnrolmentsBulkStatusPost(tenantId, { enrolment_ids: enrolmentIds, to, reason: reason.trim() }));

/* ---------- the primary mask and tubing ---------- */

export type PrimaryRole = "mask" | "tubing";
export type Primary = ResupplyPrimaryModel;
export type PrimaryChange = ResupplyPrimaryChangeModel;
export const PRIMARY_ROLE: Record<PrimaryRole, string> = { mask: "Mask", tubing: "Tubing" };
export const ITEM_ROLE: Record<string, string> = { "": "None", mask: "Mask", tubing: "Tubing" };

/** Sets the contact's current mask or tubing; an empty code clears it. */
export const setPrimary = (tenantId: string, enrolmentId: string, role: PrimaryRole, input: { code: string; product: string; size: string; reason: string }) =>
  change("changing the mask and tubing", () =>
    setResupplyPrimaryApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdPrimaryRolePut(tenantId, enrolmentId, role, {
      code: input.code.trim(),
      product: input.product.trim(),
      size: input.size.trim(),
      reason: input.reason.trim(),
    }),
  );

export const fetchPrimaryHistory = (tenantId: string, enrolmentId: string) =>
  see("the mask and tubing history", () => listResupplyPrimaryHistoryApiV1TenantsTenantIdResupplyEnrolmentsEnrolmentIdPrimaryHistoryGet(tenantId, enrolmentId));

/** "A7034 · Nasal N1, small" for a primary, or empty. */
export const primaryText = (line: { code: string; product: string; size: string } | undefined) =>
  line ? [line.code, [line.product, line.size].filter(Boolean).join(", ")].filter(Boolean).join(" · ") : "";

/* ---------- an audience from a filter ---------- */

export type AudienceFilter = ResupplyAudienceFilter;
export type Audience = ResupplyAudienceResponse;
export type EnrolFilter = ResupplyEnrolFilter;
export type EnrolAudience = ResupplyEnrolAudienceResponse;

/** The filter as sent: empty values are left out. */
export function audienceFilter(input: { q?: string; status?: string; program_id?: string; branch_id?: string; due_from?: string; due_to?: string; code?: string; payer_id?: string }): AudienceFilter {
  const sent: AudienceFilter = {};
  if (input.q?.trim()) sent.q = input.q.trim();
  if (input.status) sent.statuses = [input.status as EnrolmentStatus];
  if (input.program_id) sent.program_id = input.program_id;
  if (input.branch_id) sent.branch_id = input.branch_id;
  if (input.due_from) sent.due_from = input.due_from;
  if (input.due_to) sent.due_to = input.due_to;
  if (input.code?.trim()) sent.code = input.code.trim();
  if (input.payer_id?.trim()) sent.payer_id = input.payer_id.trim();
  return sent;
}

export const previewAudience = (tenantId: string, filter: AudienceFilter) =>
  see("the enrolments a filter matches", () => previewResupplyAudienceApiV1TenantsTenantIdResupplyEnrolmentsAudiencePost(tenantId, filter));

export const moveAudience = (tenantId: string, filter: AudienceFilter, to: "active" | "paused" | "stopped", reason: string, expected: number) =>
  change("changing enrolments", () => moveResupplyAudienceApiV1TenantsTenantIdResupplyEnrolmentsAudienceStatusPost(tenantId, { filter, to, reason: reason.trim(), expected }));

export const broadcastAudience = (tenantId: string, filter: AudienceFilter, input: { name: string; body: string; purpose: "care" | "marketing" }, expected: number) =>
  guarded("messaging.send", "writing broadcasts", () =>
    broadcastResupplyAudienceApiV1TenantsTenantIdResupplyEnrolmentsAudienceBroadcastPost(tenantId, { filter, name: input.name.trim(), body: input.body.trim(), purpose: input.purpose, expected }),
  );

export function enrolFilter(input: { program_id: string; order_type?: string; code?: string; branch_id?: string; ordered_from?: string; ordered_to?: string; payer_id?: string }): EnrolFilter {
  const sent: EnrolFilter = { program_id: input.program_id };
  if (input.order_type) sent.order_type = input.order_type;
  if (input.code?.trim()) sent.code = input.code.trim();
  if (input.branch_id) sent.branch_id = input.branch_id;
  if (input.ordered_from) sent.ordered_from = input.ordered_from;
  if (input.ordered_to) sent.ordered_to = input.ordered_to;
  if (input.payer_id?.trim()) sent.payer_id = input.payer_id.trim();
  return sent;
}

export const previewEnrolAudience = (tenantId: string, filter: EnrolFilter) =>
  see("the contacts a filter matches", () => previewResupplyEnrolAudienceApiV1TenantsTenantIdResupplyEnrolmentsAudienceEnrolPreviewPost(tenantId, filter));

export const enrolAudience = (tenantId: string, filter: EnrolFilter, expected: number) =>
  change("enrolling contacts", () => enrolResupplyAudienceApiV1TenantsTenantIdResupplyEnrolmentsAudienceEnrolPost(tenantId, { filter, expected }));

/* ---------- when a contact prefers to be reached (messaging) ---------- */

export type ContactTimes = MessagingContactTimesModel;
export const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export const fetchContactTimes = (tenantId: string, contactId: string) =>
  guarded("messaging.see", "the contact's preferred times", () => getMessagingContactTimesApiV1TenantsTenantIdMessagingContactsContactIdTimesGet(tenantId, contactId));

export const saveContactTimes = (tenantId: string, contactId: string, starts: string, ends: string, days: number[]) =>
  guarded("messaging.send", "changing preferred times", () => saveMessagingContactTimesApiV1TenantsTenantIdMessagingContactsContactIdTimesPut(tenantId, contactId, { starts, ends, days }));

export const clearContactTimes = (tenantId: string, contactId: string) =>
  guarded("messaging.send", "changing preferred times", () => clearMessagingContactTimesApiV1TenantsTenantIdMessagingContactsContactIdTimesDelete(tenantId, contactId));

/* ---------- words ---------- */

/** "A7030 Full face mask", with the contact's product and size when kept ("A7034 Nasal mask (Nasal N1, S)"), or the code alone. */
export const itemText = (item: { code: string; label?: string; product?: string }) => [item.code, item.label, item.product ? `(${item.product})` : ""].filter(Boolean).join(" ");

/** Why an item's next date is the day it is, from what the module used. */
export function dueReason(item: DueItem, notBefore: string | null | undefined, dayText: (day: string) => string): string {
  if (!item.last_delivered) return "Never delivered on an order of this contact, so it is not due.";
  const parts = [`Last delivered ${dayText(item.last_delivered)}, then every ${item.every_days} days`];
  if (item.payer_rule) parts.push("the payer's schedule sets the days or the most");
  if (notBefore && item.due_on && item.eligible_on && item.due_on !== item.eligible_on) parts.push(`moved by a person to ${dayText(notBefore)}`);
  return `${parts.join("; ")}.`;
}
