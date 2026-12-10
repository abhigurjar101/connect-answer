import {
  getBillingClaimWorkApiV1TenantsTenantIdBillingClaimsClaimIdWorkGet,
  placeBillingClaimHoldApiV1TenantsTenantIdBillingClaimsClaimIdHoldsPost,
  releaseBillingClaimHoldApiV1TenantsTenantIdBillingClaimsClaimIdHoldsHoldIdReleasePost,
  addBillingClaimNoteApiV1TenantsTenantIdBillingClaimsClaimIdNotesPost,
  commentBillingClaimNoteApiV1TenantsTenantIdBillingClaimNotesNoteIdCommentsPost,
  closeBillingClaimNoteApiV1TenantsTenantIdBillingClaimNotesNoteIdClosePost,
  openBillingClaimAppealApiV1TenantsTenantIdBillingClaimsClaimIdAppealsPost,
  moveBillingAppealApiV1TenantsTenantIdBillingAppealsAppealIdStatusPost,
  assignBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdAssignmentPut,
  changeBillingClaimPayerApiV1TenantsTenantIdBillingClaimsClaimIdPayerPost,
  transferBillingClaimBalanceApiV1TenantsTenantIdBillingClaimsClaimIdTransferPost,
  printBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdPrintsPost,
  listBillingWorkApiV1TenantsTenantIdBillingWorkListGet,
  listBillingWorkBucketsApiV1TenantsTenantIdBillingWorkListBucketsGet,
  bulkBillingClaimsApiV1TenantsTenantIdBillingWorkListBulkPost,
  listBillingWriteOffCandidatesApiV1TenantsTenantIdBillingWriteOffsCandidatesGet,
  listBillingWriteOffBatchesApiV1TenantsTenantIdBillingWriteOffsGet,
  proposeBillingWriteOffsApiV1TenantsTenantIdBillingWriteOffsPost,
  decideBillingWriteOffsApiV1TenantsTenantIdBillingWriteOffsBatchIdDecisionPost,
  listBillingPayerFormsApiV1TenantsTenantIdBillingPayerFormsGet,
  saveBillingPayerFormApiV1TenantsTenantIdBillingPayerFormsPayerIdPut,
  removeBillingPayerFormApiV1TenantsTenantIdBillingPayerFormsPayerIdRemovePost,
  getBillingWorkSettingsApiV1TenantsTenantIdBillingWorkSettingsGet,
  saveBillingWorkSettingsApiV1TenantsTenantIdBillingWorkSettingsPut,
  getBillingAccountAgingApiV1TenantsTenantIdBillingAccountsContactIdAgingGet,
  applyBillingAccountCreditApiV1TenantsTenantIdBillingAccountsContactIdApplyCreditPost,
  listBillingStatementPrintsApiV1TenantsTenantIdBillingStatementPrintsGet,
  printBillingStatementApiV1TenantsTenantIdBillingInvoicesInvoiceIdPrintPost,
  listBillingRemindersApiV1TenantsTenantIdBillingRemindersGet,
  listBillingStatementCyclesApiV1TenantsTenantIdBillingStatementCyclesGet,
  addBillingStatementCycleApiV1TenantsTenantIdBillingStatementCyclesPost,
  changeBillingStatementCycleApiV1TenantsTenantIdBillingStatementCyclesCycleIdPut,
  prepareBillingStatementRunApiV1TenantsTenantIdBillingStatementCyclesCycleIdRunsPost,
  listBillingStatementRunsApiV1TenantsTenantIdBillingStatementRunsGet,
  getBillingStatementRunApiV1TenantsTenantIdBillingStatementRunsRunIdGet,
  sendBillingStatementRunApiV1TenantsTenantIdBillingStatementRunsRunIdSendPost,
  listBillingFacilityInvoicesApiV1TenantsTenantIdBillingFacilityInvoicesGet,
  getBillingFacilityInvoiceApiV1TenantsTenantIdBillingFacilityInvoicesInvoiceIdGet,
  addBillingFacilityInvoiceApiV1TenantsTenantIdBillingFacilityInvoicesPost,
  recordBillingFacilityPaymentApiV1TenantsTenantIdBillingFacilityInvoicesInvoiceIdPaymentsPost,
  voidBillingFacilityInvoiceApiV1TenantsTenantIdBillingFacilityInvoicesInvoiceIdVoidPost,
  addBillingProviderAdjustmentApiV1TenantsTenantIdBillingRemittancesRemittanceIdProviderAdjustmentsPost,
  type BillingClaimWorkResponse,
  type BillingHoldModel,
  type BillingNoteModel,
  type BillingAppealModel,
  type BillingClaimPrintModel,
  type BillingWorkRowModel,
  type BillingBucketModel,
  type BillingBulkBody,
  type BillingWriteOffCandidateModel,
  type BillingWriteOffBatchModel,
  type BillingPayerFormModel,
  type BillingWorkSettingsModel,
  type BillingAgingResponse,
  type BillingStatementCycleModel,
  type BillingStatementCycleBody,
  type BillingStatementRunModel,
  type BillingStatementPrintModel,
  type BillingFacilityInvoiceModel,
  type BillingReminderModel,
  getBillingClaimDetailsApiV1TenantsTenantIdBillingClaimsClaimIdDetailsGet,
  saveBillingClaimDetailsApiV1TenantsTenantIdBillingClaimsClaimIdDetailsPut,
  type BillingClaimDetailsModel,
  type BillingClaimDetailsResponse,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";
import { see } from "./api";

/**
 * Working claims (holds, notes, appeals, assignment, forms, the work list, balance moves
 * and write-offs) and statements (aging, cycles, prints, facility invoices, reminders).
 * Each call goes through `guarded` with the permission its route needs.
 */

export type ClaimWork = BillingClaimWorkResponse;
export type Hold = BillingHoldModel;
export type Note = BillingNoteModel;
export type Appeal = BillingAppealModel;
export type ClaimPrint = BillingClaimPrintModel;
export type WorkRow = BillingWorkRowModel;
export type Bucket = BillingBucketModel;
export type BulkInput = BillingBulkBody;
export type Candidate = BillingWriteOffCandidateModel;
export type WriteOffBatch = BillingWriteOffBatchModel;
export type PayerForm = BillingPayerFormModel;
export type WorkSettings = BillingWorkSettingsModel;
export type Aging = BillingAgingResponse;
export type Cycle = BillingStatementCycleModel;
export type CycleInput = BillingStatementCycleBody;
export type Run = BillingStatementRunModel;
export type StatementPrint = BillingStatementPrintModel;
export type FacilityInvoice = BillingFacilityInvoiceModel;
export type Reminder = BillingReminderModel;
export type HoldKind = Hold["kind"];
export type ClaimForm = PayerForm["form"];
export type AppealStatus = Appeal["status"];

const claims = <T>(what: string, call: () => Promise<T>) => guarded("billing.claims.change", what, call);
const posting = <T>(what: string, call: () => Promise<T>) => guarded("billing.payments.post", what, call);
const settingUp = <T>(what: string, call: () => Promise<T>) => guarded("billing.settings.change", what, call);
const approving = <T>(what: string, call: () => Promise<T>) => guarded("billing.writeoffs.approve", what, call);

export const HOLD_KIND: Record<HoldKind, string> = {
  manual: "Held by a person",
  span_date: "Held until a day",
  unassigned: "Waiting to be assigned",
  statement: "No statements",
  reprint: "Waiting to be reprinted",
  route_review: "Waiting for a claim route review",
};
/** The holds a person places; unassigned, reprint and route review holds are placed by the module. */
export const PLACED_BY_PERSON: HoldKind[] = ["manual", "span_date", "statement"];
export const APPEAL_KIND: Record<string, string> = { appeal: "Appeal", audit: "Audit" };
export const APPEAL_STATUS: Record<AppealStatus, string> = {
  open: "Open",
  sent: "Sent",
  won: "Won",
  partly_won: "Partly won",
  lost: "Lost",
  withdrawn: "Withdrawn",
};
/** Where an appeal may go next (the module's own moves). */
export const APPEAL_MOVES: Record<AppealStatus, AppealStatus[]> = {
  open: ["sent", "withdrawn"],
  sent: ["won", "partly_won", "lost", "withdrawn"],
  won: [],
  partly_won: [],
  lost: [],
  withdrawn: [],
};
export const FORM: Record<ClaimForm, string> = { cms1500: "CMS-1500", ub04: "UB-04" };
export const BATCH_STATUS: Record<string, string> = { proposed: "Waiting for approval", approved: "Approved", refused: "Refused" };
export const RUN_STATUS: Record<string, string> = { prepared: "Prepared, not sent", sent: "Sent" };
export const FACILITY_STATUS: Record<string, string> = { open: "Open", paid: "Paid", void: "Void" };
export const REMINDER_STATUS: Record<string, string> = { sent: "Sent", blocked: "Not sent: no consent", no_address: "Not sent: no email or phone" };
export const BULK_ACTION: Record<BulkInput["action"], string> = {
  assign: "Assign",
  hold: "Place a hold",
  release: "Release holds",
  note: "Add a note",
  status: "Move status",
};
/** Provider-level adjustment reasons a person picks when typing a payment from paper. */
export const PLB_CODE: Record<string, string> = {
  WO: "WO: overpayment recovery",
  FB: "FB: forwarding balance",
  L6: "L6: interest owed",
  CS: "CS: adjustment",
  "72": "72: authorized return",
  J1: "J1: nonreimbursable",
  B2: "B2: rebate",
  BD: "BD: bad debt adjustment",
  IR: "IR: tax withholding",
  OB: "OB: offset for affiliated providers",
  AP: "AP: acceleration of benefits",
  C5: "C5: temporary allowance",
  E3: "E3: withholding",
  GO: "GO: garnishment",
};

/* ---------- one claim's work ---------- */

export const fetchClaimWork = (tenantId: string, claimId: string) => see("the claim's work", () => getBillingClaimWorkApiV1TenantsTenantIdBillingClaimsClaimIdWorkGet(tenantId, claimId));

export const placeHold = (tenantId: string, claimId: string, body: { kind: HoldKind; reason: string; until?: string | null }) =>
  claims("placing holds", () => placeBillingClaimHoldApiV1TenantsTenantIdBillingClaimsClaimIdHoldsPost(tenantId, claimId, only({ ...body }) as typeof body));

export const releaseHold = (tenantId: string, claimId: string, holdId: string, reason: string) =>
  claims("releasing holds", () => releaseBillingClaimHoldApiV1TenantsTenantIdBillingClaimsClaimIdHoldsHoldIdReleasePost(tenantId, claimId, holdId, { reason }));

export const addNote = (tenantId: string, claimId: string, text: string, followUpOn: string) =>
  claims("adding claim notes", () => addBillingClaimNoteApiV1TenantsTenantIdBillingClaimsClaimIdNotesPost(tenantId, claimId, followUpOn ? { text, follow_up_on: followUpOn } : { text }));

export const commentNote = (tenantId: string, noteId: string, text: string) =>
  claims("commenting on claim notes", () => commentBillingClaimNoteApiV1TenantsTenantIdBillingClaimNotesNoteIdCommentsPost(tenantId, noteId, { text }));

export const closeNote = (tenantId: string, noteId: string) => claims("closing claim notes", () => closeBillingClaimNoteApiV1TenantsTenantIdBillingClaimNotesNoteIdClosePost(tenantId, noteId));

export type ClaimDetails = BillingClaimDetailsModel;
export type ClaimDetailsAnswer = BillingClaimDetailsResponse;

/** What a biller typed on the claim page (boxes, reasons, notes, date needed, LOP), with
 *  the choices of its lists. */
export const fetchClaimDetails = (tenantId: string, claimId: string) => see("the claim's details", () => getBillingClaimDetailsApiV1TenantsTenantIdBillingClaimsClaimIdDetailsGet(tenantId, claimId));

export const saveClaimDetails = (tenantId: string, claimId: string, details: ClaimDetails) =>
  claims("changing claims", () => saveBillingClaimDetailsApiV1TenantsTenantIdBillingClaimsClaimIdDetailsPut(tenantId, claimId, details));

export const openAppeal = (
  tenantId: string,
  claimId: string,
  body: {
    kind: "appeal" | "audit";
    level: number;
    reason: string;
    reference: string;
    due_on?: string | null;
    audited_on?: string | null;
    classification?: string;
    dme_mac?: string;
    case_id?: string;
    items: { claim_line_id: string; amount_cents: number; note?: string }[];
  },
) =>
  claims("opening appeals and audits", () => openBillingClaimAppealApiV1TenantsTenantIdBillingClaimsClaimIdAppealsPost(tenantId, claimId, only({ ...body }) as typeof body));

export const moveAppeal = (tenantId: string, appealId: string, body: { to: AppealStatus; outcome?: string; recovered_cents?: number; on?: string | null }) =>
  claims("moving appeals", () => moveBillingAppealApiV1TenantsTenantIdBillingAppealsAppealIdStatusPost(tenantId, appealId, only({ ...body }) as typeof body));

export const assignClaim = (tenantId: string, claimId: string, to: string | null) =>
  claims("assigning claims", () => assignBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdAssignmentPut(tenantId, claimId, { assigned_to: to }));

export const changePayer = (tenantId: string, claimId: string, policyId: string, reason: string) =>
  claims("changing a claim's payer", () => changeBillingClaimPayerApiV1TenantsTenantIdBillingClaimsClaimIdPayerPost(tenantId, claimId, { policy_id: policyId, reason }));

export const transferBalance = (tenantId: string, claimId: string, direction: "to_patient" | "to_insurance", amountCents: number, reason: string) =>
  posting("moving balances", () => transferBillingClaimBalanceApiV1TenantsTenantIdBillingClaimsClaimIdTransferPost(tenantId, claimId, { direction, amount_cents: amountCents, reason }));

export const printClaim = (tenantId: string, claimId: string, body: { data_only: boolean; form?: ClaimForm | null; reason?: string }) =>
  claims("printing claims", () => printBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdPrintsPost(tenantId, claimId, only({ ...body }) as typeof body));

/* ---------- the work list ---------- */

export interface WorkSearch {
  bucket?: string;
  assigned_to?: string;
  unassigned?: boolean;
  payer_id?: string;
  older_than_days?: number;
  /** Only letter of protection claims. */
  lop?: boolean;
  limit?: number;
  offset?: number;
}

export const fetchWorkList = (tenantId: string, search: WorkSearch = {}): Promise<Page<WorkRow>> =>
  see("the claim work list", () =>
    listBillingWorkApiV1TenantsTenantIdBillingWorkListGet(tenantId, only({ ...search, unassigned: search.unassigned || undefined, older_than_days: search.older_than_days || undefined, lop: search.lop || undefined }) as Parameters<typeof listBillingWorkApiV1TenantsTenantIdBillingWorkListGet>[1]),
  ).then((found) => ({ rows: found.claims, total: found.total }));

export const fetchBuckets = (tenantId: string, assignedTo = "") =>
  see("the work list's buckets", () => listBillingWorkBucketsApiV1TenantsTenantIdBillingWorkListBucketsGet(tenantId, assignedTo ? { assigned_to: assignedTo } : undefined)).then((found) => found.buckets);

export const bulkClaims = (tenantId: string, body: BulkInput) => claims("changing claims in bulk", () => bulkBillingClaimsApiV1TenantsTenantIdBillingWorkListBulkPost(tenantId, only({ ...body }) as BulkInput));

/* ---------- write-offs ---------- */

export const fetchCandidates = (tenantId: string, search: { max_cents?: number; older_than_days?: number } = {}) =>
  see("the balances to write off", () => listBillingWriteOffCandidatesApiV1TenantsTenantIdBillingWriteOffsCandidatesGet(tenantId, only({ ...search })));

export const fetchBatches = (tenantId: string, search: { status?: string; limit?: number; offset?: number } = {}): Promise<Page<WriteOffBatch>> =>
  see("the write-off batches", () => listBillingWriteOffBatchesApiV1TenantsTenantIdBillingWriteOffsGet(tenantId, only({ ...search }) as Parameters<typeof listBillingWriteOffBatchesApiV1TenantsTenantIdBillingWriteOffsGet>[1])).then((found) => ({
    rows: found.batches,
    total: found.total,
  }));

export const proposeWriteOffs = (tenantId: string, items: Candidate[], reason: string) =>
  posting("proposing write-offs", () =>
    proposeBillingWriteOffsApiV1TenantsTenantIdBillingWriteOffsPost(tenantId, {
      reason,
      items: items.map((item) => (item.claim_id ? { contact_id: item.contact_id, owed_cents: item.owed_cents, claim_id: item.claim_id } : { contact_id: item.contact_id, owed_cents: item.owed_cents, charge_id: item.charge_id })),
    }),
  );

export const decideWriteOffs = (tenantId: string, batchId: string, approve: boolean, note: string) =>
  approving("approving or refusing write-offs", () => decideBillingWriteOffsApiV1TenantsTenantIdBillingWriteOffsBatchIdDecisionPost(tenantId, batchId, { approve, note }));

/* ---------- claim forms and work settings ---------- */

export const fetchPayerForms = (tenantId: string) => see("the payers' claim forms", () => listBillingPayerFormsApiV1TenantsTenantIdBillingPayerFormsGet(tenantId)).then((found) => found.forms);

export const savePayerForm = (tenantId: string, payerId: string, form: ClaimForm, typeOfBill: string, edi: { edi_payer_id?: string; filing_code?: string } = {}) =>
  settingUp("choosing a payer's claim form", () => saveBillingPayerFormApiV1TenantsTenantIdBillingPayerFormsPayerIdPut(tenantId, payerId, { form, type_of_bill: typeOfBill, ...edi }));

/** The claim filing indicator (SBR09) a payer's claims carry. Empty: worked out from the payer. */
export const FILING_CODE: Record<string, string> = {
  MB: "Medicare part B",
  MA: "Medicare part A",
  MC: "Medicaid",
  CI: "Commercial insurance",
  BL: "Blue Cross Blue Shield",
  HM: "HMO",
  VA: "Veterans Affairs",
  CH: "Tricare",
  WC: "Workers' compensation",
  AM: "Automobile medical",
  OF: "Other federal program",
  "16": "HMO Medicare risk",
  LM: "Liability medical",
  DS: "Disability",
  TV: "Title V",
  FI: "Federal employees program",
  ZZ: "Unknown",
};

export const removePayerForm = (tenantId: string, payerId: string) => settingUp("choosing a payer's claim form", () => removeBillingPayerFormApiV1TenantsTenantIdBillingPayerFormsPayerIdRemovePost(tenantId, payerId));

export const fetchWorkSettings = (tenantId: string) => see("the claim work settings", () => getBillingWorkSettingsApiV1TenantsTenantIdBillingWorkSettingsGet(tenantId));

export const saveWorkSettings = (tenantId: string, settings: WorkSettings) => settingUp("changing the claim work settings", () => saveBillingWorkSettingsApiV1TenantsTenantIdBillingWorkSettingsPut(tenantId, settings));

/* ---------- statements ---------- */

export const fetchAging = (tenantId: string, contactId: string) => see("the account's aging", () => getBillingAccountAgingApiV1TenantsTenantIdBillingAccountsContactIdAgingGet(tenantId, contactId));

export const applyCredit = (tenantId: string, contactId: string) =>
  posting("applying credit on account", () => applyBillingAccountCreditApiV1TenantsTenantIdBillingAccountsContactIdApplyCreditPost(tenantId, contactId)).then((found) => found.applied_cents);

export const fetchStatementPrints = (tenantId: string, search: { contact_id?: string; limit?: number; offset?: number } = {}): Promise<Page<StatementPrint>> =>
  see("the printed statements", () => listBillingStatementPrintsApiV1TenantsTenantIdBillingStatementPrintsGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.prints, total: found.total }));

export const printStatement = (tenantId: string, invoiceId: string) => posting("printing statements", () => printBillingStatementApiV1TenantsTenantIdBillingInvoicesInvoiceIdPrintPost(tenantId, invoiceId));

export const fetchReminders = (tenantId: string, search: { contact_id?: string; invoice_id?: string } = {}) =>
  see("the balance reminders", () => listBillingRemindersApiV1TenantsTenantIdBillingRemindersGet(tenantId, only({ ...search }))).then((found) => found.reminders);

export const fetchCycles = (tenantId: string) => see("the statement cycles", () => listBillingStatementCyclesApiV1TenantsTenantIdBillingStatementCyclesGet(tenantId)).then((found) => found.cycles);

export const saveCycle = (tenantId: string, id: string | null, body: CycleInput) =>
  settingUp("changing statement cycles", () =>
    id ? changeBillingStatementCycleApiV1TenantsTenantIdBillingStatementCyclesCycleIdPut(tenantId, id, body) : addBillingStatementCycleApiV1TenantsTenantIdBillingStatementCyclesPost(tenantId, body),
  );

export const prepareRun = (tenantId: string, cycleId: string) => posting("preparing statement runs", () => prepareBillingStatementRunApiV1TenantsTenantIdBillingStatementCyclesCycleIdRunsPost(tenantId, cycleId));

export const fetchRuns = (tenantId: string, search: { limit?: number; offset?: number } = {}): Promise<Page<Run>> =>
  see("the statement runs", () => listBillingStatementRunsApiV1TenantsTenantIdBillingStatementRunsGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.runs, total: found.total }));

export const fetchRun = (tenantId: string, id: string) => see("this statement run", () => getBillingStatementRunApiV1TenantsTenantIdBillingStatementRunsRunIdGet(tenantId, id));

export const sendRun = (tenantId: string, id: string) => posting("sending statement runs", () => sendBillingStatementRunApiV1TenantsTenantIdBillingStatementRunsRunIdSendPost(tenantId, id));

export const fetchFacilityInvoices = (tenantId: string, search: { facility_id?: string; contact_id?: string; status?: "open" | "paid" | "void"; limit?: number; offset?: number } = {}): Promise<Page<FacilityInvoice>> =>
  see("the facility invoices", () => listBillingFacilityInvoicesApiV1TenantsTenantIdBillingFacilityInvoicesGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.invoices, total: found.total }));

export const fetchFacilityInvoice = (tenantId: string, id: string) => see("this facility invoice", () => getBillingFacilityInvoiceApiV1TenantsTenantIdBillingFacilityInvoicesInvoiceIdGet(tenantId, id));

export const addFacilityInvoice = (tenantId: string, body: { facility_id: string; charge_ids: string[]; due_in_days: number; note: string }) =>
  posting("billing facilities", () => addBillingFacilityInvoiceApiV1TenantsTenantIdBillingFacilityInvoicesPost(tenantId, body));

export const recordFacilityPayment = (tenantId: string, id: string, body: { amount_cents: number; reference: string; received_on: string }) =>
  posting("recording facility payments", () => recordBillingFacilityPaymentApiV1TenantsTenantIdBillingFacilityInvoicesInvoiceIdPaymentsPost(tenantId, id, body));

export const voidFacilityInvoice = (tenantId: string, id: string, reason: string) =>
  posting("voiding facility invoices", () => voidBillingFacilityInvoiceApiV1TenantsTenantIdBillingFacilityInvoicesInvoiceIdVoidPost(tenantId, id, { reason }));

/* ---------- remittances ---------- */

export const addProviderAdjustment = (tenantId: string, remittanceId: string, body: { code: string; amount_cents: number; reference: string; note: string }) =>
  posting("adding provider-level adjustments", () => addBillingProviderAdjustmentApiV1TenantsTenantIdBillingRemittancesRemittanceIdProviderAdjustmentsPost(tenantId, remittanceId, body));

/** Days typed as "15, 30": whole numbers from 1 to 365, at most six, in order. */
export function reminderDaysOf(text: string): number[] {
  const days = text
    .split(/[\s,]+/)
    .map((part) => Number(part))
    .filter((value) => Number.isInteger(value) && value >= 1 && value <= 365);
  return [...new Set(days)].sort((a, b) => a - b).slice(0, 6);
}
