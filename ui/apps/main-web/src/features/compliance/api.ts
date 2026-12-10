import {
  acceptComplianceReportApiV1TenantsTenantIdComplianceReportsReportIdAcceptPost,
  addComplianceDeviceApiV1TenantsTenantIdComplianceDevicesPost,
  addComplianceDeviceAtMakerApiV1TenantsTenantIdComplianceDevicesDeviceIdMakerPost,
  addComplianceFollowUpApiV1TenantsTenantIdComplianceDevicesDeviceIdFollowUpsPost,
  addComplianceNoteApiV1TenantsTenantIdComplianceDevicesDeviceIdNotesPost,
  addComplianceReportApiV1TenantsTenantIdComplianceDevicesDeviceIdReportsPost,
  addComplianceUsageApiV1TenantsTenantIdComplianceDevicesDeviceIdUsagePost,
  changeComplianceFollowUpApiV1TenantsTenantIdComplianceFollowUpsFollowUpIdPut,
  closeComplianceNoteApiV1TenantsTenantIdComplianceNotesNoteIdClosePost,
  downloadComplianceMakerReportApiV1TenantsTenantIdComplianceDevicesDeviceIdMakerReportPost,
  emailCompliancePatientApiV1TenantsTenantIdComplianceDevicesDeviceIdEmailPost,
  endComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdEndPost,
  errorComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdErrorPost,
  evaluateComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdEvaluatePost,
  finishComplianceFollowUpApiV1TenantsTenantIdComplianceFollowUpsFollowUpIdDonePost,
  getComplianceCountsApiV1TenantsTenantIdComplianceCountsGet,
  getComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdGet,
  getComplianceFiltersApiV1TenantsTenantIdComplianceFiltersGet,
  getComplianceOrderApiV1TenantsTenantIdComplianceOrdersOrderIdGet,
  getComplianceSettingsApiV1TenantsTenantIdComplianceSettingsGet,
  listComplianceChecksApiV1TenantsTenantIdComplianceDevicesDeviceIdChecksGet,
  listComplianceDeviceFactsApiV1TenantsTenantIdComplianceDeviceFactsGet,
  listComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGet,
  listComplianceFollowUpsApiV1TenantsTenantIdComplianceFollowUpsGet,
  listComplianceHistoryApiV1TenantsTenantIdComplianceDevicesDeviceIdHistoryGet,
  listComplianceMakersApiV1TenantsTenantIdComplianceMakersGet,
  listComplianceNotesApiV1TenantsTenantIdComplianceDevicesDeviceIdNotesGet,
  listComplianceReportsApiV1TenantsTenantIdComplianceDevicesDeviceIdReportsGet,
  listComplianceTherapyApiV1TenantsTenantIdComplianceDevicesDeviceIdTherapyGet,
  listComplianceUsageApiV1TenantsTenantIdComplianceDevicesDeviceIdUsageGet,
  listComplianceWindowsApiV1TenantsTenantIdComplianceDevicesDeviceIdWindowsGet,
  makeComplianceOrderApiV1TenantsTenantIdComplianceDevicesDeviceIdOrderPost,
  markComplianceLongTermApiV1TenantsTenantIdComplianceDevicesDeviceIdLongTermPost,
  putComplianceSettingsApiV1TenantsTenantIdComplianceSettingsPut,
  readComplianceReportApiV1TenantsTenantIdComplianceReportsReportIdReadPost,
  rejectComplianceReportApiV1TenantsTenantIdComplianceReportsReportIdRejectPost,
  removeComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdRemovePost,
  reopenComplianceNoteApiV1TenantsTenantIdComplianceNotesNoteIdReopenPost,
  restoreComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdRestorePost,
  returnComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdReturnPost,
  startComplianceSecondTrialApiV1TenantsTenantIdComplianceDevicesDeviceIdSecondTrialPost,
  type ComplianceCheckModel,
  type ComplianceCountsModel,
  type ComplianceDeviceModel,
  type ComplianceFactsModel,
  type ComplianceFiltersModel,
  type ComplianceFollowUpModel,
  type ComplianceMakerModel,
  type ComplianceMonitorBody,
  type ComplianceMoveModel,
  type ComplianceNoteModel,
  type ComplianceOrderModel,
  type ComplianceProposedDayModel,
  type ComplianceReportModel,
  type ComplianceSettingsBody,
  type ComplianceSettingsModel,
  type ComplianceTherapyModel,
  type ComplianceUsageDayModel,
  type ComplianceUsageRowModel,
  type ComplianceWindowModel,
  type ListComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGetParams,
  type ListComplianceFollowUpsApiV1TenantsTenantIdComplianceFollowUpsGetParams,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { addDays } from "../records/format";
import { only, type Page } from "../records/hooks";

/** The compliance screens' calls: monitored devices, their daily usage and therapy detail,
 *  the evaluations kept with the rule version and inputs, the status history, the bucket
 *  counts, follow-ups, notes, reports read for usage, long-term checks, the maker's
 *  system, and the settings. */

export type Device = ComplianceDeviceModel;
/** What the old grids showed beside a device: insurance, doctor, technician, delivery
 *  window, newest note, compliance percentage and days of use. */
export type DeviceFacts = ComplianceFactsModel;
/** The dashboard filter's choices, from the live devices. */
export type ComplianceFilters = ComplianceFiltersModel;
export type UsageRow = ComplianceUsageRowModel;
export type UsageDay = ComplianceUsageDayModel;
export type Evaluation = ComplianceWindowModel;
export type DeviceMove = ComplianceMoveModel;
export type OrderCompliance = ComplianceOrderModel;
export type Settings = ComplianceSettingsModel;
export type SettingsBody = ComplianceSettingsBody;
export type Counts = ComplianceCountsModel;
export type Maker = ComplianceMakerModel;
export type TherapyDay = ComplianceTherapyModel;
export type LongTermCheck = ComplianceCheckModel;
export type Note = ComplianceNoteModel;
export type FollowUp = ComplianceFollowUpModel;
export type Report = ComplianceReportModel;
export type ProposedDay = ComplianceProposedDayModel;

export const DEVICE_STATUS: Record<string, string> = { monitoring: "Monitoring", at_risk: "At risk", met: "Met", not_met: "Not met", error: "Error", ended: "Ended" };

/** The statuses that have a follow-up schedule, in the order shown. */
export const BUCKETS = ["monitoring", "at_risk", "met", "not_met"] as const;

export const READ_STATUS: Record<string, string> = {
  not_read: "Not read",
  queued: "Waiting to be read",
  proposed: "To review",
  accepted: "Accepted",
  rejected: "Rejected",
  failed: "Could not be read",
};

export const REPORT_ORIGIN: Record<string, string> = { maker: "Maker's system", upload: "Uploaded", document: "From documents" };

export const CHECK_RESULT: Record<string, string> = { met: "Kept up", low: "Low use", no_data: "No data" };

/** What each kept calculation input means. */
export const INPUT_LABEL: Record<string, string> = {
  min_minutes: "Minutes that make a day count",
  percent: "Share of a window's days that must count (%)",
  window_days: "Days in a window",
  within_days: "Days from setup it must be met in",
  days_required: "Counting days required in a window",
  at_risk_slack_days: "At risk below this many spare days",
  grace_days: "Days late data is waited for",
  setup_on: "Setup day",
  period_end: "Last day of the period",
  evaluated_on: "Evaluated on",
  known_through: "Usage known through",
  days_known: "Days known in the period",
  days_counting: "Days that counted",
  days_missing: "Known days with no data",
  period_closed: "Period closed",
  rule_version: "Rule version",
  spare_days: "Spare days",
};

type DeviceStatus = NonNullable<ListComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGetParams["status"]>[number];

const see = <T>(what: string, call: () => Promise<T>) => guarded("compliance.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("compliance.change", what, call);

export interface DeviceSearch {
  q?: string;
  status?: string;
  removed?: boolean;
  contact_id?: string;
  order_id?: string;
  setup_from?: string;
  setup_to?: string;
  limit?: number;
  offset?: number;
}

export const fetchDevices = (tenantId: string, search: DeviceSearch = {}): Promise<Page<Device>> => {
  const { status, ...rest } = search;
  const params: ListComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGetParams = only({ ...rest });
  if (status) params.status = [status as DeviceStatus];
  if (search.removed === false) params.removed = false;
  return see("the monitored devices", () => listComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGet(tenantId, params)).then((found) => ({ rows: found.devices, total: found.total }));
};

/** The facts of up to 200 devices at a time. */
export const fetchDeviceFacts = (tenantId: string, ids: string[]) =>
  see("the devices' details", () => listComplianceDeviceFactsApiV1TenantsTenantIdComplianceDeviceFactsGet(tenantId, { device_id: ids.slice(0, 200) }));

export const fetchComplianceFilters = (tenantId: string) => see("the filter choices", () => getComplianceFiltersApiV1TenantsTenantIdComplianceFiltersGet(tenantId));

/** Moves a met device to long-term tracking now (the old "Mark as Long Term"). */
export const markLongTerm = (tenantId: string, id: string) =>
  change("marking the device as long term", () => markComplianceLongTermApiV1TenantsTenantIdComplianceDevicesDeviceIdLongTermPost(tenantId, id));

export const fetchDevice = (tenantId: string, id: string) => see("this device", () => getComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdGet(tenantId, id));

export const fetchUsage = (tenantId: string, id: string, start: string, end: string) =>
  see("the daily usage", () => listComplianceUsageApiV1TenantsTenantIdComplianceDevicesDeviceIdUsageGet(tenantId, id, only({ start, end })));

export const fetchWindows = (tenantId: string, id: string, limit = 50) => see("the evaluations", () => listComplianceWindowsApiV1TenantsTenantIdComplianceDevicesDeviceIdWindowsGet(tenantId, id, { limit }));

export const fetchDeviceHistory = (tenantId: string, id: string) => see("the device's history", () => listComplianceHistoryApiV1TenantsTenantIdComplianceDevicesDeviceIdHistoryGet(tenantId, id));

export const fetchOrderCompliance = (tenantId: string, orderId: string) => see("the order's monitored devices", () => getComplianceOrderApiV1TenantsTenantIdComplianceOrdersOrderIdGet(tenantId, orderId));

/** Starts monitoring an order item. The setup day is the delivery day when left out; the
 *  maker's patient reference is kept sealed and never shown again. */
export const monitor = (tenantId: string, body: ComplianceMonitorBody) => {
  const sent: ComplianceMonitorBody = { contact_id: body.contact_id, order_id: body.order_id, item_code: body.item_code };
  if (body.setup_on) sent.setup_on = body.setup_on;
  if (body.patient_reference?.trim()) sent.patient_reference = body.patient_reference.trim();
  if (body.maker?.trim()) sent.maker = body.maker.trim();
  return change("starting monitoring", () => addComplianceDeviceApiV1TenantsTenantIdComplianceDevicesPost(tenantId, sent));
};

/** Usage typed from a report; a day given again replaces the one kept. */
export const addUsage = (tenantId: string, id: string, days: UsageDay[]) => change("typing usage", () => addComplianceUsageApiV1TenantsTenantIdComplianceDevicesDeviceIdUsagePost(tenantId, id, { days }));

export const evaluate = (tenantId: string, id: string) => change("evaluating again", () => evaluateComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdEvaluatePost(tenantId, id));

export const endMonitoring = (tenantId: string, id: string, reason: string) =>
  change("ending monitoring", () => endComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdEndPost(tenantId, id, { reason: reason.trim() }));

export const fetchSettings = (tenantId: string) => see("the compliance settings", () => getComplianceSettingsApiV1TenantsTenantIdComplianceSettingsGet(tenantId));

/** Saves the settings; a field left out keeps what is set. */
export const saveSettings = (tenantId: string, body: SettingsBody) =>
  guarded("compliance.settings.change", "changing the compliance settings", () => putComplianceSettingsApiV1TenantsTenantIdComplianceSettingsPut(tenantId, body));

/** How many devices are in each bucket, the follow-ups due and the reports to review. */
export const fetchCounts = (tenantId: string, branchId = "") => see("the compliance counts", () => getComplianceCountsApiV1TenantsTenantIdComplianceCountsGet(tenantId, only({ branch_id: branchId })));

/** The makers' systems the organization can use, each set up or not. */
export const fetchMakers = (tenantId: string) => see("the makers' systems", () => listComplianceMakersApiV1TenantsTenantIdComplianceMakersGet(tenantId));

/* ---------- one device's work ---------- */

export const fetchTherapy = (tenantId: string, id: string, start: string, end: string) =>
  see("the therapy detail", () => listComplianceTherapyApiV1TenantsTenantIdComplianceDevicesDeviceIdTherapyGet(tenantId, id, only({ start, end })));

export const fetchChecks = (tenantId: string, id: string) => see("the long-term checks", () => listComplianceChecksApiV1TenantsTenantIdComplianceDevicesDeviceIdChecksGet(tenantId, id));

/** Moves a device to Error, with the reason; it leaves the buckets until put back. */
export const moveToError = (tenantId: string, id: string, reason: string) =>
  change("moving the device to error", () => errorComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdErrorPost(tenantId, id, { reason: reason.trim() }));

/** Puts a device in Error back to monitoring and evaluates it. */
export const restoreDevice = (tenantId: string, id: string) => change("putting the device back", () => restoreComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdRestorePost(tenantId, id));

/** Takes a device out of its bucket (for an open order, say), with the reason. */
export const removeDevice = (tenantId: string, id: string, reason: string) =>
  change("taking the device out of its bucket", () => removeComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdRemovePost(tenantId, id, { reason: reason.trim() }));

export const returnDevice = (tenantId: string, id: string) => change("putting the device back in its bucket", () => returnComplianceDeviceApiV1TenantsTenantIdComplianceDevicesDeviceIdReturnPost(tenantId, id));

/** A second trial after a not met result, linked to the first. */
export const startSecondTrial = (tenantId: string, id: string, setupOn: string, reason = "") =>
  change("starting a second trial", () =>
    startComplianceSecondTrialApiV1TenantsTenantIdComplianceDevicesDeviceIdSecondTrialPost(tenantId, id, reason.trim() ? { setup_on: setupOn, reason: reason.trim() } : { setup_on: setupOn }),
  );

/** Adds the patient and device at the maker's system; the maker's references stay sealed. */
export const addAtMaker = (tenantId: string, id: string, maker = "") =>
  change("adding the patient at the maker", () => addComplianceDeviceAtMakerApiV1TenantsTenantIdComplianceDevicesDeviceIdMakerPost(tenantId, id, only({ maker })));

/** Fetches the maker's report for the days given and files it in documents. */
export const fetchMakerReport = (tenantId: string, id: string, start = "", end = "") =>
  change("fetching the maker's report", () => downloadComplianceMakerReportApiV1TenantsTenantIdComplianceDevicesDeviceIdMakerReportPost(tenantId, id, only({ start, end })));

/** Makes the order a met device leads to, once. */
export const makeOrder = (tenantId: string, id: string) => change("making the order", () => makeComplianceOrderApiV1TenantsTenantIdComplianceDevicesDeviceIdOrderPost(tenantId, id));

/* ---------- reports read for usage ---------- */

export const fetchReports = (tenantId: string, id: string) => see("the reports", () => listComplianceReportsApiV1TenantsTenantIdComplianceDevicesDeviceIdReportsGet(tenantId, id));

/** A report to read for daily minutes: a file already in documents, or one uploaded here
 *  (base64). The days read are only proposed; a person accepts them. */
export const addReport = (tenantId: string, id: string, report: { document_id?: string; title?: string; content_type?: string; data?: string }) =>
  change("adding a report to read", () => addComplianceReportApiV1TenantsTenantIdComplianceDevicesDeviceIdReportsPost(tenantId, id, only({ ...report })));

export const readAgain = (tenantId: string, reportId: string) => change("reading the report again", () => readComplianceReportApiV1TenantsTenantIdComplianceReportsReportIdReadPost(tenantId, reportId));

/** Accepts the days a person checked, as usage from the report. */
export const acceptReport = (tenantId: string, reportId: string, days: UsageDay[], note = "") =>
  change("accepting the report's usage", () =>
    acceptComplianceReportApiV1TenantsTenantIdComplianceReportsReportIdAcceptPost(tenantId, reportId, note.trim() ? { days, note: note.trim() } : { days }),
  );

export const rejectReport = (tenantId: string, reportId: string, reason: string) =>
  change("rejecting the report's usage", () => rejectComplianceReportApiV1TenantsTenantIdComplianceReportsReportIdRejectPost(tenantId, reportId, { reason: reason.trim() }));

/* ---------- notes and email ---------- */

export const fetchNotes = (tenantId: string, id: string) => see("the notes", () => listComplianceNotesApiV1TenantsTenantIdComplianceDevicesDeviceIdNotesGet(tenantId, id));

export const addNote = (tenantId: string, id: string, body: string) => change("adding a note", () => addComplianceNoteApiV1TenantsTenantIdComplianceDevicesDeviceIdNotesPost(tenantId, id, { body: body.trim() }));

export const closeNote = (tenantId: string, noteId: string) => change("closing the note", () => closeComplianceNoteApiV1TenantsTenantIdComplianceNotesNoteIdClosePost(tenantId, noteId));

export const reopenNote = (tenantId: string, noteId: string) => change("opening the note again", () => reopenComplianceNoteApiV1TenantsTenantIdComplianceNotesNoteIdReopenPost(tenantId, noteId));

/** Emails the patient through Messaging, with its consent rules. */
export const emailPatient = (tenantId: string, id: string, subject: string, body: string) =>
  change("emailing the patient", () => emailCompliancePatientApiV1TenantsTenantIdComplianceDevicesDeviceIdEmailPost(tenantId, id, { subject: subject.trim(), body: body.trim() }));

/* ---------- follow-ups ---------- */

export interface FollowUpSearch {
  device_id?: string;
  open_only?: boolean;
  due_by?: string;
  assignee_id?: string;
  mine?: boolean;
  limit?: number;
  offset?: number;
}

export const fetchFollowUps = (tenantId: string, search: FollowUpSearch = {}): Promise<Page<FollowUp>> => {
  const params: ListComplianceFollowUpsApiV1TenantsTenantIdComplianceFollowUpsGetParams = only({ ...search });
  return see("the follow-ups", () => listComplianceFollowUpsApiV1TenantsTenantIdComplianceFollowUpsGet(tenantId, params)).then((found) => ({ rows: found.follow_ups, total: found.total }));
};

export interface FollowUpForm {
  due_on: string;
  note: string;
  assignee_id: string;
}

const followUpBody = (form: FollowUpForm) => ({ due_on: form.due_on, note: form.note.trim(), assignee_id: form.assignee_id || null });

export const addFollowUp = (tenantId: string, id: string, form: FollowUpForm) =>
  change("adding a follow-up", () => addComplianceFollowUpApiV1TenantsTenantIdComplianceDevicesDeviceIdFollowUpsPost(tenantId, id, followUpBody(form)));

export const changeFollowUp = (tenantId: string, followUpId: string, form: FollowUpForm) =>
  change("changing the follow-up", () => changeComplianceFollowUpApiV1TenantsTenantIdComplianceFollowUpsFollowUpIdPut(tenantId, followUpId, followUpBody(form)));

export const finishFollowUp = (tenantId: string, followUpId: string, note = "") =>
  change("marking the follow-up done", () => finishComplianceFollowUpApiV1TenantsTenantIdComplianceFollowUpsFollowUpIdDonePost(tenantId, followUpId, note.trim() ? { note: note.trim() } : {}));

/* ---------- words and days ---------- */

/** "4 h 10 min" from minutes. */
export function minutesText(minutes: number): string {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (!hours) return `${rest} min`;
  return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

/** The minutes that make a day count, from the newest evaluation's inputs. */
export function countingMinutes(windows: Evaluation[]): number | null {
  const value = windows[0]?.inputs?.min_minutes;
  return typeof value === "number" ? value : null;
}

/** Every day from `start` to `end`, each with its minutes or null when no data came. At
 *  most 400 days. */
export function daysOf(start: string, end: string, rows: UsageRow[]): { day: string; minutes: number | null }[] {
  if (!start || !end || start > end) return [];
  const byDay = new Map(rows.map((row) => [row.day, row.minutes]));
  const days: { day: string; minutes: number | null }[] = [];
  for (let day = start; day <= end && days.length < 400; day = addDays(day, 1)) days.push({ day, minutes: byDay.get(day) ?? null });
  return days;
}

/** A therapy number with its unit, or blank when the maker sent none. */
export function measure(value: number | null | undefined, unit: string): string {
  if (value === null || value === undefined) return "";
  return `${Math.round(value * 10) / 10} ${unit}`;
}

/** The hours of a day with use: how many, and each stretch of use, a stretch over
 *  midnight kept whole ("8 h: 22:00 to 06:00"). */
export function hoursText(hourly: number[]): string {
  const size = hourly.length;
  const used = (hour: number) => (hourly[((hour % size) + size) % size] ?? 0) > 0;
  const count = hourly.filter((minutes) => minutes > 0).length;
  if (!count) return "";
  const two = (hour: number) => `${String(hour % size).padStart(2, "0")}:00`;
  if (count === size) return `${count} h`;
  const start = Array.from({ length: size }, (_, hour) => hour).find((hour) => !used(hour - 1) && used(hour)) ?? 0;
  const stretches: string[] = [];
  for (let offset = 0; offset < size; offset += 1) {
    const hour = start + offset;
    if (used(hour) && !used(hour - 1)) {
      let end = hour;
      while (used(end)) end += 1;
      stretches.push(`${two(hour)} to ${two(end)}`);
    }
  }
  return `${count} h: ${stretches.join(", ")}`;
}

/** The days a person kept from a report's proposal: only kept days with minutes 0 to 1440
 *  are sent. */
export function checkedDays(rows: { day: string; minutes: number | null; keep: boolean }[]): UsageDay[] {
  return rows.filter((row) => row.keep && row.day && row.minutes !== null && row.minutes >= 0 && row.minutes <= 1440).map((row) => ({ day: row.day, minutes: row.minutes ?? 0 }));
}

/** A kept input as text. */
export function inputText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number" || typeof value === "string") return String(value);
  return JSON.stringify(value);
}
