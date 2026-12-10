import {
  getBillingAccountApiV1TenantsTenantIdBillingAccountsContactIdGet,
  getBillingAccountLedgerApiV1TenantsTenantIdBillingAccountsContactIdLedgerGet,
  listBillingInvoicesApiV1TenantsTenantIdBillingInvoicesGet,
  getBillingInvoiceApiV1TenantsTenantIdBillingInvoicesInvoiceIdGet,
  issueBillingInvoiceApiV1TenantsTenantIdBillingInvoicesPost,
  sendBillingInvoiceApiV1TenantsTenantIdBillingInvoicesInvoiceIdSendPost,
  voidBillingInvoiceApiV1TenantsTenantIdBillingInvoicesInvoiceIdVoidPost,
  listBillingPaymentRequestsApiV1TenantsTenantIdBillingPaymentRequestsGet,
  addBillingPaymentRequestApiV1TenantsTenantIdBillingPaymentRequestsPost,
  refreshBillingPaymentRequestApiV1TenantsTenantIdBillingPaymentRequestsRequestIdRefreshPost,
  listBillingPaymentsApiV1TenantsTenantIdBillingPaymentsGet,
  recordBillingPaymentApiV1TenantsTenantIdBillingPaymentsPost,
  listBillingRefundsApiV1TenantsTenantIdBillingPaymentsPaymentIdRefundsGet,
  refundBillingPaymentApiV1TenantsTenantIdBillingPaymentsPaymentIdRefundsPost,
  voidBillingPaymentApiV1TenantsTenantIdBillingPaymentsPaymentIdVoidPost,
  listBillingPaymentPlansApiV1TenantsTenantIdBillingPaymentPlansGet,
  addBillingPaymentPlanApiV1TenantsTenantIdBillingPaymentPlansPost,
  cancelBillingPaymentPlanApiV1TenantsTenantIdBillingPaymentPlansPlanIdCancelPost,
  type BillingAccountResponse,
  type BillingInvoiceModel,
  type BillingInvoiceLineAmountsModel,
  type BillingBatchBody,
  type BillingDepositChangeBody,
  type BillingPaymentRequestModel,
  type BillingPaymentModel,
  type BillingRefundModel,
  type BillingPlanModel,
  type BillingInstalmentModel,
  listBillingRemittancesApiV1TenantsTenantIdBillingRemittancesGet,
  getBillingRemittanceApiV1TenantsTenantIdBillingRemittancesRemittanceIdGet,
  postBillingPayerPaymentApiV1TenantsTenantIdBillingRemittancesPost,
  matchBillingRemittanceLineApiV1TenantsTenantIdBillingRemittancesRemittanceIdLinesLineIdMatchPut,
  postBillingRemittanceApiV1TenantsTenantIdBillingRemittancesRemittanceIdPostPost,
  writeOffBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdWriteOffPost,
  listBillingBatchesApiV1TenantsTenantIdBillingBatchesGet,
  saveBillingBatchApiV1TenantsTenantIdBillingBatchesPost,
  changeBillingBatchApiV1TenantsTenantIdBillingBatchesBatchIdPut,
  assignBillingBatchApiV1TenantsTenantIdBillingBatchesBatchIdAssignPost,
  sendBillingBatchApiV1TenantsTenantIdBillingBatchesBatchIdSendPost,
  changeBillingDepositApiV1TenantsTenantIdBillingDepositsDepositIdPut,
  getBillingInvoiceAmountsApiV1TenantsTenantIdBillingInvoicesInvoiceIdAmountsGet,
  listBillingClaimAcknowledgementsApiV1TenantsTenantIdBillingClaimsClaimIdAcknowledgementsGet,
  listBillingDepositsApiV1TenantsTenantIdBillingDepositsGet,
  getBillingDepositApiV1TenantsTenantIdBillingDepositsDepositIdGet,
  addBillingDepositApiV1TenantsTenantIdBillingDepositsPost,
  addBillingDepositRemittanceApiV1TenantsTenantIdBillingDepositsDepositIdRemittancesPost,
  closeBillingDepositApiV1TenantsTenantIdBillingDepositsDepositIdClosePost,
  type BillingRemittanceModel,
  type BillingRemittanceResponse,
  type BillingRemittanceLineModel,
  type BillingAdjustmentModel,
  type BillingManualPaymentBody,
  type BillingBatchModel,
  type BillingAckModel,
  type BillingDepositModel,
  type BillingDepositResponse,
  addBillingFeeScheduleApiV1TenantsTenantIdBillingPricingSchedulesPost,
  chargeBillingOrderApiV1TenantsTenantIdBillingChargesOrdersOrderIdPost,
  listBillingChargesApiV1TenantsTenantIdBillingChargesGet,
  voidBillingChargeApiV1TenantsTenantIdBillingChargesChargeIdVoidPost,
  listBillingRentalsApiV1TenantsTenantIdBillingRentalsGet,
  endBillingRentalApiV1TenantsTenantIdBillingRentalsRentalIdEndPost,
  createBillingClaimsApiV1TenantsTenantIdBillingClaimsOrdersOrderIdPost,
  listBillingClaimsApiV1TenantsTenantIdBillingClaimsGet,
  getBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdGet,
  getBillingClaimMedicalApiV1TenantsTenantIdBillingClaimsClaimIdMedicalGet,
  getBillingClaimHistoryApiV1TenantsTenantIdBillingClaimsClaimIdHistoryGet,
  getBillingClaimLedgerApiV1TenantsTenantIdBillingClaimsClaimIdLedgerGet,
  changeBillingClaimLineApiV1TenantsTenantIdBillingClaimsClaimIdLinesLineIdPut,
  scrubBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdScrubPost,
  readyBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdReadyPost,
  submitBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdSubmitPost,
  moveBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdStatusPost,
  voidBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdVoidPost,
  correctBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdCorrectPost,
  addBillingSecondaryClaimApiV1TenantsTenantIdBillingClaimsClaimIdSecondaryPost,
  getBillingSettingsApiV1TenantsTenantIdBillingSettingsGet,
  saveBillingSettingsApiV1TenantsTenantIdBillingSettingsPut,
  listBillingScrubChecksApiV1TenantsTenantIdBillingScrubChecksGet,
  addBillingFeeVersionApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdVersionsPost,
  addBillingShareEstimateApiV1TenantsTenantIdBillingPricingShareEstimatesPost,
  changeBillingFeeScheduleApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdPut,
  getBillingFeeScheduleApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdGet,
  getBillingFeeVersionApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdVersionsNumberGet,
  listBillingFeeSchedulesApiV1TenantsTenantIdBillingPricingSchedulesGet,
  listBillingFeeVersionsApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdVersionsGet,
  listBillingShareEstimatesApiV1TenantsTenantIdBillingPricingShareEstimatesGet,
  priceBillingOrderApiV1TenantsTenantIdBillingPricingOrdersOrderIdGet,
  type BillingChargeModel,
  type BillingChargeRunResponse,
  type BillingRentalModel,
  type BillingClaimModel,
  type BillingClaimLineModel,
  type BillingClaimResponse,
  type BillingClaimMoveModel,
  type BillingLedgerRowModel,
  type BillingFindingModel,
  type BillingSettingsModel,
  type BillingCheckModel,
  type BillingClaimLineBody,
  type BillingStatusBody,
  type BillingFeeLineModel,
  type BillingFeeScheduleBody,
  type BillingFeeScheduleModel,
  type BillingFeeVersionBody,
  type BillingFeeVersionModel,
  type BillingFeeVersionResponse,
  type BillingOrderPricesResponse,
  type BillingQuoteModel,
  type BillingShareEstimateBody,
  type BillingShareEstimateModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";

/**
 * The billing screens' calls: pricing (fee schedules, their versions and lines, an
 * order's price and patient share estimates), charges, rentals and claims, payer
 * payments, and patients' accounts and payments. Each goes through `guarded` with the
 * permission its route needs, so a refusal names what is missing.
 */

export type Schedule = BillingFeeScheduleModel;
export type ScheduleInput = BillingFeeScheduleBody;
export type Version = BillingFeeVersionModel;
export type VersionDetail = BillingFeeVersionResponse;
export type VersionInput = BillingFeeVersionBody;
export type FeeLine = BillingFeeLineModel;
export type Quote = BillingQuoteModel;
export type OrderPrices = BillingOrderPricesResponse;
export type Estimate = BillingShareEstimateModel;
export type EstimateInput = BillingShareEstimateBody;

export const see = <T>(what: string, call: () => Promise<T>) => guarded("billing.see", what, call);
const pricing = <T>(what: string, call: () => Promise<T>) => guarded("billing.pricing.change", what, call);

/** Why a price came from where it did, in the module's words. */
export const PRICE_REASON: Record<string, string> = {
  payer_branch: "The payer's schedule for the order's branch",
  payer_region: "The payer's schedule for the contact's region",
  payer: "The payer's schedule",
  default_branch: "The default schedule for the order's branch",
  default_region: "The default schedule for the contact's region",
  default: "The default schedule",
  none: "No schedule has a line for this code",
};

/* ---------- fee schedules ---------- */

export const fetchSchedules = (tenantId: string, search: { payer_id?: string; include_inactive?: boolean; limit?: number; offset?: number } = {}): Promise<Page<Schedule>> =>
  see("the fee schedules", () => listBillingFeeSchedulesApiV1TenantsTenantIdBillingPricingSchedulesGet(tenantId, only({ ...search }))).then((found) => ({
    rows: found.schedules,
    total: found.total,
  }));

export const fetchSchedule = (tenantId: string, id: string) => see("this fee schedule", () => getBillingFeeScheduleApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdGet(tenantId, id));

export const addSchedule = (tenantId: string, input: ScheduleInput) => pricing("adding fee schedules", () => addBillingFeeScheduleApiV1TenantsTenantIdBillingPricingSchedulesPost(tenantId, input));

export const saveSchedule = (tenantId: string, id: string, change: { name: string; active: boolean; kind?: "standard" | "medicare" | "va" | null; comments?: string | null }) =>
  pricing("changing fee schedules", () => changeBillingFeeScheduleApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdPut(tenantId, id, change));

export const fetchVersions = (tenantId: string, scheduleId: string) =>
  see("the schedule's versions", () => listBillingFeeVersionsApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdVersionsGet(tenantId, scheduleId)).then((found) => found.versions);

export const fetchVersion = (tenantId: string, scheduleId: string, number: number) =>
  see("this version", () => getBillingFeeVersionApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdVersionsNumberGet(tenantId, scheduleId, number));

export const addVersion = (tenantId: string, scheduleId: string, input: VersionInput) =>
  pricing("adding versions of a fee schedule", () => addBillingFeeVersionApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdVersionsPost(tenantId, scheduleId, input));

/* ---------- an order's price ---------- */

export const fetchOrderPrices = (tenantId: string, orderId: string, ask: { day?: string; rental_month?: number | null } = {}) =>
  see("the order's prices", () => {
    const params = only({ day: ask.day, rental_month: ask.rental_month ?? undefined });
    return priceBillingOrderApiV1TenantsTenantIdBillingPricingOrdersOrderIdGet(tenantId, orderId, Object.keys(params).length ? params : undefined);
  });

/* ---------- share estimates ---------- */

export const fetchEstimates = (tenantId: string, search: { contact_id?: string; limit?: number; offset?: number } = {}): Promise<Page<Estimate>> =>
  see("the share estimates", () => listBillingShareEstimatesApiV1TenantsTenantIdBillingPricingShareEstimatesGet(tenantId, only({ ...search }))).then((found) => ({
    rows: found.estimates,
    total: found.total,
  }));

export const addEstimate = (tenantId: string, input: EstimateInput) =>
  pricing("making share estimates", () => addBillingShareEstimateApiV1TenantsTenantIdBillingPricingShareEstimatesPost(tenantId, input));

/** Modifiers typed separated by commas or spaces, upper case, at most four. */
export function modifiersOf(text: string): string[] {
  return text
    .split(/[\s,]+/)
    .map((modifier) => modifier.trim().toUpperCase())
    .filter(Boolean)
    .slice(0, 4);
}

/* ---------- charges, rentals and claims ---------- */

export type Charge = BillingChargeModel;
export type ChargeRun = BillingChargeRunResponse;
export type Rental = BillingRentalModel;
export type Claim = BillingClaimModel;
export type ClaimLine = BillingClaimLineModel;
export type ClaimDetail = BillingClaimResponse;
export type ClaimMove = BillingClaimMoveModel;
export type LedgerRow = BillingLedgerRowModel;
export type Finding = BillingFindingModel;
export type Settings = BillingSettingsModel;
export type Check = BillingCheckModel;
export type LineChange = BillingClaimLineBody;
export type ClaimStatus = BillingStatusBody["to"];
export type SubmitHow = "electronic" | "paper" | "portal";

const claims = <T>(what: string, call: () => Promise<T>) => guarded("billing.claims.change", what, call);
const submitting = <T>(what: string, call: () => Promise<T>) => guarded("billing.claims.submit", what, call);
const settingUp = <T>(what: string, call: () => Promise<T>) => guarded("billing.settings.change", what, call);

export const CHARGE_STATUS: Record<string, string> = { open: "Open", billed: "Billed", void: "Void" };
export const PARTY: Record<string, string> = { insurance: "Insurance", patient: "Patient", facility: "Facility" };
export const RENTAL_STATUS: Record<string, string> = { active: "Active", capped: "Reached its cap", ended: "Ended" };
export const CLAIM_STATUS: Record<string, string> = {
  draft: "Draft",
  ready: "Ready",
  submitted: "Submitted",
  accepted: "Accepted",
  rejected: "Rejected",
  paid: "Paid",
  partly_paid: "Partly paid",
  denied: "Denied",
  appealed: "Appealed",
  closed: "Closed",
  void: "Void",
  corrected: "Corrected",
};
export const LEVEL: Record<string, string> = { P: "Primary", S: "Secondary", T: "Tertiary", W: "Other payer" };
export const FREQUENCY: Record<string, string> = { original: "Original", corrected: "Corrected", void: "Void" };
export const SUBMIT_HOW: Record<SubmitHow, string> = {
  electronic: "Release for sending through the clearinghouse",
  paper: "Sent on paper",
  portal: "Sent through the payer's portal",
};
export const LEDGER_KIND: Record<string, string> = {
  charge: "Charge",
  bill: "Billed to the payer",
  unbill: "Taken off the claim",
  patient_share: "Patient share",
  to_secondary: "Moved to the next payer",
  payer_payment: "Payer payment",
  contractual: "Contractual adjustment",
  write_off: "Write-off",
  takeback: "Takeback",
  patient_payment: "Patient payment",
  refund: "Refund",
  reversal: "Reversal",
  transfer: "Balance moved",
  credit_applied: "Credit on account applied",
  to_facility: "Billed to a facility",
  facility_payment: "Facility payment",
};

/** The status moves there are (the module's `MOVES`). */
export const MOVES: Record<string, string[]> = {
  draft: ["ready", "void"],
  ready: ["draft", "submitted", "void"],
  submitted: ["accepted", "rejected"],
  accepted: ["paid", "partly_paid", "denied", "rejected", "void", "corrected"],
  rejected: ["draft", "ready", "void"],
  paid: ["partly_paid", "closed", "void", "corrected"],
  partly_paid: ["paid", "denied", "appealed", "closed", "void", "corrected"],
  denied: ["appealed", "paid", "partly_paid", "closed", "void", "corrected"],
  appealed: ["paid", "partly_paid", "denied", "closed"],
  closed: ["void", "corrected"],
  void: [],
  corrected: [],
};
/** Where a person moves a claim with the status route, as a paper or portal claim's answer
 *  comes by mail. Ready, submitted, void and corrected have their own commands. */
export const BY_PERSON = new Set(["draft", "accepted", "rejected", "paid", "partly_paid", "denied", "appealed", "closed"]);
export const REASON_NEEDED = new Set(["draft", "denied", "appealed", "closed", "void", "corrected"]);

/** The moves a person may make from `status` on the status route. */
export const personMoves = (status: string): string[] => (MOVES[status] ?? []).filter((to) => BY_PERSON.has(to));

export const canVoid = (status: string) => (MOVES[status] ?? []).includes("void");
export const canCorrect = (status: string) => (MOVES[status] ?? []).includes("corrected");

export interface ChargeSearch {
  order_id?: string;
  contact_id?: string;
  status?: string;
  limit?: number;
  offset?: number;
}

export const fetchCharges = (tenantId: string, search: ChargeSearch = {}): Promise<Page<Charge>> =>
  see("the charges", () => listBillingChargesApiV1TenantsTenantIdBillingChargesGet(tenantId, only({ ...search }) as Parameters<typeof listBillingChargesApiV1TenantsTenantIdBillingChargesGet>[1])).then((found) => ({
    rows: found.charges,
    total: found.total,
  }));

export const chargeOrder = (tenantId: string, orderId: string) => claims("making charges", () => chargeBillingOrderApiV1TenantsTenantIdBillingChargesOrdersOrderIdPost(tenantId, orderId));

export const voidCharge = (tenantId: string, id: string, reason: string) => claims("voiding charges", () => voidBillingChargeApiV1TenantsTenantIdBillingChargesChargeIdVoidPost(tenantId, id, { reason }));

export const fetchRentals = (tenantId: string, search: { order_id?: string; status?: string; limit?: number; offset?: number } = {}): Promise<Page<Rental>> =>
  see("the rentals", () => listBillingRentalsApiV1TenantsTenantIdBillingRentalsGet(tenantId, only({ ...search }) as Parameters<typeof listBillingRentalsApiV1TenantsTenantIdBillingRentalsGet>[1])).then((found) => ({
    rows: found.rentals,
    total: found.total,
  }));

export const endRental = (tenantId: string, id: string, endsOn: string, reason: string) =>
  claims("ending rentals", () => endBillingRentalApiV1TenantsTenantIdBillingRentalsRentalIdEndPost(tenantId, id, { ends_on: endsOn, reason }));

export interface ClaimSearch {
  status?: string;
  contact_id?: string;
  order_id?: string;
  payer_id?: string;
  limit?: number;
  offset?: number;
}

export const fetchClaims = (tenantId: string, search: ClaimSearch = {}): Promise<Page<Claim>> =>
  see("the claims", () => listBillingClaimsApiV1TenantsTenantIdBillingClaimsGet(tenantId, only({ ...search }) as Parameters<typeof listBillingClaimsApiV1TenantsTenantIdBillingClaimsGet>[1])).then((found) => ({
    rows: found.claims,
    total: found.total,
  }));

export const makeClaims = (tenantId: string, orderId: string) =>
  claims("making claims", () => createBillingClaimsApiV1TenantsTenantIdBillingClaimsOrdersOrderIdPost(tenantId, orderId)).then((found) => found.claims);

export const fetchClaim = (tenantId: string, id: string) => see("this claim", () => getBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdGet(tenantId, id));

/** The claim's diagnoses: sealed, read only when asked for. */
export const fetchClaimDiagnoses = (tenantId: string, id: string) =>
  claims("the claim's diagnoses", () => getBillingClaimMedicalApiV1TenantsTenantIdBillingClaimsClaimIdMedicalGet(tenantId, id)).then((found) => found.diagnoses);

export const fetchClaimHistory = (tenantId: string, id: string) =>
  see("the claim's history", () => getBillingClaimHistoryApiV1TenantsTenantIdBillingClaimsClaimIdHistoryGet(tenantId, id)).then((found) => found.moves);

export const fetchClaimLedger = (tenantId: string, id: string) => see("the claim's ledger", () => getBillingClaimLedgerApiV1TenantsTenantIdBillingClaimsClaimIdLedgerGet(tenantId, id));

export const saveClaimLine = (tenantId: string, id: string, lineId: string, change: LineChange) =>
  claims("changing claim lines", () => changeBillingClaimLineApiV1TenantsTenantIdBillingClaimsClaimIdLinesLineIdPut(tenantId, id, lineId, change));

export const scrubClaim = (tenantId: string, id: string) => claims("scrubbing claims", () => scrubBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdScrubPost(tenantId, id)).then((found) => found.findings);

export const readyClaim = (tenantId: string, id: string) => claims("making claims ready", () => readyBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdReadyPost(tenantId, id));

export const submitClaim = (tenantId: string, id: string, how: SubmitHow) => submitting("sending claims", () => submitBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdSubmitPost(tenantId, id, { how }));

export const moveClaim = (tenantId: string, id: string, to: ClaimStatus, reason: string) =>
  claims("moving claims", () => moveBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdStatusPost(tenantId, id, reason.trim() ? { to, reason: reason.trim() } : { to }));

export const voidClaim = (tenantId: string, id: string, reason: string) => claims("voiding claims", () => voidBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdVoidPost(tenantId, id, { reason }));

export const correctClaim = (tenantId: string, id: string, reason: string) => claims("correcting claims", () => correctBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdCorrectPost(tenantId, id, { reason }));

export const secondaryClaim = (tenantId: string, id: string) => claims("making secondary claims", () => addBillingSecondaryClaimApiV1TenantsTenantIdBillingClaimsClaimIdSecondaryPost(tenantId, id));

export const fetchSettings = (tenantId: string) => see("the billing settings", () => getBillingSettingsApiV1TenantsTenantIdBillingSettingsGet(tenantId));

export const saveSettings = (tenantId: string, settings: Settings) => settingUp("changing the billing settings", () => saveBillingSettingsApiV1TenantsTenantIdBillingSettingsPut(tenantId, settings));

export const fetchChecks = (tenantId: string) => see("the scrub checks", () => listBillingScrubChecksApiV1TenantsTenantIdBillingScrubChecksGet(tenantId)).then((found) => found.checks);

/** Diagnosis pointers typed as "1, 2": whole numbers from 1 to 12, at most four. */
export function pointersOf(text: string): number[] {
  return text
    .split(/[\s,]+/)
    .map((part) => Number(part))
    .filter((value) => Number.isInteger(value) && value >= 1 && value <= 12)
    .slice(0, 4);
}

/* ---------- remittances, payer payments and deposits ---------- */

export type Remittance = BillingRemittanceModel;
export type RemittanceDetail = BillingRemittanceResponse;
export type RemittanceLine = BillingRemittanceLineModel;
export type Adjustment = BillingAdjustmentModel;
export type PaperPayment = BillingManualPaymentBody;
export type Batch = BillingBatchModel;
export type Ack = BillingAckModel;
export type Deposit = BillingDepositModel;
export type DepositDetail = BillingDepositResponse;

const posting = <T>(what: string, call: () => Promise<T>) => guarded("billing.payments.post", what, call);

export const REMITTANCE_STATUS: Record<string, string> = { received: "Received", partly_posted: "Partly posted", posted: "Posted" };
export const REMITTANCE_SOURCE: Record<string, string> = { clearinghouse: "Clearinghouse", manual: "Typed from paper" };
export const LINE_STATUS: Record<string, string> = { matched: "Matched", unmatched: "Not matched", posted: "Posted", denied: "Denied" };
export const LINE_KIND: Record<string, string> = { payment: "Payment", reversal: "Reversal" };
export const BATCH_STATUS: Record<string, string> = { sent: "Sent", failed: "Failed", draft: "Saved", released: "Released" };
export const DEPOSIT_STATUS: Record<string, string> = { open: "Open", closed: "Closed" };
export const ACK_STATE: Record<string, string> = { accepted: "Accepted", rejected: "Rejected" };
/** Adjustment group codes: contractual, other, payer initiated, correction, patient. */
export const GROUP: Record<string, string> = {
  CO: "CO: contractual",
  OA: "OA: other adjustment",
  PI: "PI: payer initiated",
  CR: "CR: correction",
  PR: "PR: patient responsibility",
};

/** "CO-45 $10.00, PR-2 $5.00". */
export const adjustmentText = (adjustments: Adjustment[], money: (cents: number) => string): string =>
  adjustments.map((row) => `${row.group}-${row.reason} ${money(row.amount_cents)}`).join(", ");

export const fetchRemittances = (tenantId: string, search: { status?: string; limit?: number; offset?: number } = {}): Promise<Page<Remittance>> =>
  see("the remittances", () => listBillingRemittancesApiV1TenantsTenantIdBillingRemittancesGet(tenantId, only({ ...search }) as Parameters<typeof listBillingRemittancesApiV1TenantsTenantIdBillingRemittancesGet>[1])).then((found) => ({
    rows: found.remittances,
    total: found.total,
  }));

export const fetchRemittance = (tenantId: string, id: string) => see("this remittance", () => getBillingRemittanceApiV1TenantsTenantIdBillingRemittancesRemittanceIdGet(tenantId, id));

export const postPaperPayment = (tenantId: string, body: PaperPayment) => posting("posting payer payments", () => postBillingPayerPaymentApiV1TenantsTenantIdBillingRemittancesPost(tenantId, body));

export const matchLine = (tenantId: string, id: string, lineId: string, claimLineId: string) =>
  posting("matching remittance lines", () => matchBillingRemittanceLineApiV1TenantsTenantIdBillingRemittancesRemittanceIdLinesLineIdMatchPut(tenantId, id, lineId, { claim_line_id: claimLineId }));

export const postRemittance = (tenantId: string, id: string) => posting("posting remittances", () => postBillingRemittanceApiV1TenantsTenantIdBillingRemittancesRemittanceIdPostPost(tenantId, id));

export const writeOff = (tenantId: string, claimId: string, amountCents: number, reason: string) =>
  posting("writing off what a claim owes", () => writeOffBillingClaimApiV1TenantsTenantIdBillingClaimsClaimIdWriteOffPost(tenantId, claimId, { amount_cents: amountCents, reason }));

export const fetchBatches = (tenantId: string, search: { limit?: number; offset?: number } = {}): Promise<Page<Batch>> =>
  see("the claim batches", () => listBillingBatchesApiV1TenantsTenantIdBillingBatchesGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.batches, total: found.total }));

export type BatchInput = BillingBatchBody;

/** A batch of ready claims saved to send later (or changed, while it waits). */
export const saveBatch = (tenantId: string, body: BatchInput, batchId?: string) =>
  submitting("saving claim batches", () =>
    batchId ? changeBillingBatchApiV1TenantsTenantIdBillingBatchesBatchIdPut(tenantId, batchId, body) : saveBillingBatchApiV1TenantsTenantIdBillingBatchesPost(tenantId, body),
  );

export const assignBatch = (tenantId: string, batchId: string, assignedTo: string | null) =>
  submitting("assigning claim batches", () => assignBillingBatchApiV1TenantsTenantIdBillingBatchesBatchIdAssignPost(tenantId, batchId, { assigned_to: assignedTo }));

/** Sends a saved batch: each claim is released for the clearinghouse; `problems` names
 *  the claims that could not go. */
export const sendBatch = (tenantId: string, batchId: string) => submitting("sending claims", () => sendBillingBatchApiV1TenantsTenantIdBillingBatchesBatchIdSendPost(tenantId, batchId));

export const fetchAcks = (tenantId: string, claimId: string) =>
  see("the claim's acknowledgements", () => listBillingClaimAcknowledgementsApiV1TenantsTenantIdBillingClaimsClaimIdAcknowledgementsGet(tenantId, claimId)).then((found) => found.acknowledgements);

export const fetchDeposits = (tenantId: string, search: { limit?: number; offset?: number } = {}): Promise<Page<Deposit>> =>
  see("the deposits", () => listBillingDepositsApiV1TenantsTenantIdBillingDepositsGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.deposits, total: found.total }));

export const fetchDeposit = (tenantId: string, id: string) => see("this deposit", () => getBillingDepositApiV1TenantsTenantIdBillingDepositsDepositIdGet(tenantId, id));

export const addDeposit = (
  tenantId: string,
  body: { deposited_on: string; branch_id?: string | null; note?: string; assigned_to?: string | null; needed_on?: string | null; cancel_order?: boolean },
) => posting("adding deposits", () => addBillingDepositApiV1TenantsTenantIdBillingDepositsPost(tenantId, body));

export type DepositChange = BillingDepositChangeBody;

/** The deposit's person, needed date, description and "cancel order deposit". */
export const changeDeposit = (tenantId: string, id: string, body: DepositChange) =>
  posting("changing deposits", () => changeBillingDepositApiV1TenantsTenantIdBillingDepositsDepositIdPut(tenantId, id, body));

export const putInDeposit = (tenantId: string, depositId: string, remittanceId: string) =>
  posting("adding remittances to deposits", () => addBillingDepositRemittanceApiV1TenantsTenantIdBillingDepositsDepositIdRemittancesPost(tenantId, depositId, { remittance_id: remittanceId }));

export const closeDeposit = (tenantId: string, id: string) => posting("closing deposits", () => closeBillingDepositApiV1TenantsTenantIdBillingDepositsDepositIdClosePost(tenantId, id));

/* ---------- patients' accounts and payments ---------- */

export type Account = BillingAccountResponse;
export type Invoice = BillingInvoiceModel;
export type PaymentRequest = BillingPaymentRequestModel;
export type Payment = BillingPaymentModel;
export type Refund = BillingRefundModel;
export type Plan = BillingPlanModel;
export type Instalment = BillingInstalmentModel;
export type ManualMethod = "cash" | "check" | "other";

const refunding = <T>(what: string, call: () => Promise<T>) => guarded("billing.payments.refund", what, call);

export const INVOICE_KIND: Record<string, string> = { invoice: "Invoice", statement: "Statement" };
export const INVOICE_STATUS: Record<string, string> = { open: "Open", paid: "Paid", void: "Void" };
export const REQUEST_STATUS: Record<string, string> = { pending: "Waiting for payment", paid: "Paid", failed: "Failed", expired: "Expired" };
export const METHOD: Record<string, string> = { card: "Card", bank: "Bank transfer", cash: "Cash", check: "Check", other: "Other" };
/** The ways a person records a payment by hand; card and bank payments come from the
 *  payment provider's verified answer only. */
export const MANUAL_METHOD: Record<ManualMethod, string> = { cash: "Cash", check: "Check", other: "Other" };
export const PAYMENT_SOURCE: Record<string, string> = { provider: "Payment provider", manual: "Recorded by hand" };
export const PLAN_STATUS: Record<string, string> = { active: "Active", completed: "Completed", cancelled: "Cancelled" };
export const INSTALMENT_STATUS: Record<string, string> = { scheduled: "Scheduled", due: "Due", paid: "Paid", cancelled: "Cancelled" };

type ByContact = { contact_id?: string; limit?: number; offset?: number };

export const fetchAccount = (tenantId: string, contactId: string) => see("the contact's account", () => getBillingAccountApiV1TenantsTenantIdBillingAccountsContactIdGet(tenantId, contactId));

export const fetchAccountLedger = (tenantId: string, contactId: string) =>
  see("the account's ledger", () => getBillingAccountLedgerApiV1TenantsTenantIdBillingAccountsContactIdLedgerGet(tenantId, contactId)).then((found) => found.rows);

export const fetchInvoices = (tenantId: string, search: ByContact = {}): Promise<Page<Invoice>> =>
  see("the invoices", () => listBillingInvoicesApiV1TenantsTenantIdBillingInvoicesGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.invoices, total: found.total }));

export const fetchInvoice = (tenantId: string, id: string) => see("this invoice", () => getBillingInvoiceApiV1TenantsTenantIdBillingInvoicesInvoiceIdGet(tenantId, id));

export const issueInvoice = (tenantId: string, body: { contact_id: string; kind: "invoice" | "statement"; due_in_days: number; charge_ids: string[] }) =>
  posting("issuing invoices", () => issueBillingInvoiceApiV1TenantsTenantIdBillingInvoicesPost(tenantId, body.charge_ids.length ? body : { contact_id: body.contact_id, kind: body.kind, due_in_days: body.due_in_days }));

export const sendInvoice = (tenantId: string, id: string) => posting("sending invoices", () => sendBillingInvoiceApiV1TenantsTenantIdBillingInvoicesInvoiceIdSendPost(tenantId, id));

export const voidInvoice = (tenantId: string, id: string) => posting("voiding invoices", () => voidBillingInvoiceApiV1TenantsTenantIdBillingInvoicesInvoiceIdVoidPost(tenantId, id));

export const fetchRequests = (tenantId: string, search: ByContact = {}): Promise<Page<PaymentRequest>> =>
  see("the payment requests", () => listBillingPaymentRequestsApiV1TenantsTenantIdBillingPaymentRequestsGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.requests, total: found.total }));

/** A link to pay at the provider. The screen shows the link it gets back; it never takes
 *  card details itself. */
export const addRequest = (
  tenantId: string,
  body: { contact_id: string; amount_cents: number; description?: string; invoice_id?: string | null; instalment_id?: string | null; branch_id?: string | null },
) =>
  posting("asking for payments", () => addBillingPaymentRequestApiV1TenantsTenantIdBillingPaymentRequestsPost(tenantId, only({ ...body }) as typeof body));

/** Asks the provider how a request stands; a payment is recorded from its answer. */
export const refreshRequest = (tenantId: string, id: string) => see("the payment requests", () => refreshBillingPaymentRequestApiV1TenantsTenantIdBillingPaymentRequestsRequestIdRefreshPost(tenantId, id));

export const fetchPayments = (tenantId: string, search: ByContact = {}): Promise<Page<Payment>> =>
  see("the payments", () => listBillingPaymentsApiV1TenantsTenantIdBillingPaymentsGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.payments, total: found.total }));

export type InvoiceAmounts = BillingInvoiceLineAmountsModel;

/** Each statement line's charge with the insurance's and the patient's payments and
 *  adjustments. */
export const fetchInvoiceAmounts = (tenantId: string, id: string) =>
  see("the statement's amounts", () => getBillingInvoiceAmountsApiV1TenantsTenantIdBillingInvoicesInvoiceIdAmountsGet(tenantId, id)).then((found) => found.lines);

export const recordPayment = (tenantId: string, body: { contact_id: string; amount_cents: number; method: ManualMethod; reference: string; note?: string; order_id?: string | null; branch_id?: string | null }) =>
  posting("recording payments", () => recordBillingPaymentApiV1TenantsTenantIdBillingPaymentsPost(tenantId, only({ ...body }) as typeof body));

export const fetchRefunds = (tenantId: string, paymentId: string) =>
  see("the payment's refunds", () => listBillingRefundsApiV1TenantsTenantIdBillingPaymentsPaymentIdRefundsGet(tenantId, paymentId)).then((found) => found.refunds);

export const refundPayment = (tenantId: string, paymentId: string, amountCents: number, reason: string) =>
  refunding("refunding payments", () => refundBillingPaymentApiV1TenantsTenantIdBillingPaymentsPaymentIdRefundsPost(tenantId, paymentId, { amount_cents: amountCents, reason }));

/** Take back a whole payment taken today, fee included, before it settles. */
export const voidPayment = (tenantId: string, paymentId: string, reason: string) =>
  refunding("voiding payments", () => voidBillingPaymentApiV1TenantsTenantIdBillingPaymentsPaymentIdVoidPost(tenantId, paymentId, { reason }));

/** A payment taken today (on this computer's calendar) with nothing refunded yet. */
export function voidable(payment: { received_at: string; refunded_cents: number }, now = new Date()): boolean {
  const at = new Date(payment.received_at);
  return payment.refunded_cents === 0 && at.toISOString().slice(0, 10) === now.toISOString().slice(0, 10);
}

export const fetchPlans = (tenantId: string, search: ByContact = {}): Promise<Page<Plan>> =>
  see("the payment plans", () => listBillingPaymentPlansApiV1TenantsTenantIdBillingPaymentPlansGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.plans, total: found.total }));

export const addPlan = (tenantId: string, body: { contact_id: string; total_cents: number; instalments: number; first_due: string }) =>
  posting("making payment plans", () => addBillingPaymentPlanApiV1TenantsTenantIdBillingPaymentPlansPost(tenantId, body));

export const cancelPlan = (tenantId: string, id: string, reason: string) => posting("cancelling payment plans", () => cancelBillingPaymentPlanApiV1TenantsTenantIdBillingPaymentPlansPlanIdCancelPost(tenantId, id, { reason }));
