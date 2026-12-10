import {
  getBillingClearinghouseApiV1TenantsTenantIdBillingClearinghouseGet,
  saveBillingClearinghouseApiV1TenantsTenantIdBillingClearinghousePut,
  getBillingOptionsApiV1TenantsTenantIdBillingOptionsGet,
  saveBillingOptionsApiV1TenantsTenantIdBillingOptionsPut,
  checkBillingSetupApiV1TenantsTenantIdBillingSetupCheckGet,
  listBillingEdiFilesApiV1TenantsTenantIdBillingEdiFilesGet,
  downloadBillingEdiFileApiV1TenantsTenantIdBillingEdiFilesFileIdContentGet,
  makeBillingClaimFilesApiV1TenantsTenantIdBillingEdiFilesClaimsPost,
  markBillingClaimFileUploadedApiV1TenantsTenantIdBillingEdiFilesFileIdUploadedPost,
  withdrawBillingClaimFileApiV1TenantsTenantIdBillingEdiFilesFileIdWithdrawPost,
  uploadBillingEdiFileApiV1TenantsTenantIdBillingEdiFilesUploadPost,
  runBillingEdiFileApiV1TenantsTenantIdBillingEdiFilesFileIdRunPost,
  listBillingClaimStatusesApiV1TenantsTenantIdBillingClaimsClaimIdStatusesGet,
  checkBillingClaimWithClearinghouseApiV1TenantsTenantIdBillingClaimsClaimIdClearinghouseCheckPost,
  reopenBillingDepositApiV1TenantsTenantIdBillingDepositsDepositIdReopenPost,
  listBillingDepositReopeningsApiV1TenantsTenantIdBillingDepositsDepositIdReopeningsGet,
  type BillingClearinghouseModel,
  type BillingClearinghouseResponse,
  type BillingOptionsModel,
  type BillingEdiFileModel,
  type BillingClaimStatusModel,
  type BillingReopeningModel,
  type BillingSetupCheckModel,
  getBillingEnrollmentStepsApiV1TenantsTenantIdBillingEdiFilesFileIdEnrollmentGet,
  applyBillingEnrollmentStepsApiV1TenantsTenantIdBillingEdiFilesFileIdEnrollmentPost,
  type BillingEnrollmentStepModel,
  getBillingSwitchesApiV1TenantsTenantIdBillingSwitchesGet,
  previewBillingSwitchApiV1TenantsTenantIdBillingSwitchesNamePreviewPost,
  saveBillingSwitchApiV1TenantsTenantIdBillingSwitchesNamePut,
  type BillingSwitchesModel,
  type BillingSwitchModel,
  type BillingSwitchPreviewModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";
import { see } from "./api";

/**
 * Claim files and the organization's clearinghouse: the setup, claim files made and marked
 * uploaded by a person, response files uploaded and run again, payers' status answers, the
 * clearinghouse's own check of a claim, billing options, the missing-setup check and
 * reopening a closed deposit.
 */

export type ClearinghouseSetup = BillingClearinghouseModel;
export type ClearinghouseView = BillingClearinghouseResponse;
export type BillingOptions = BillingOptionsModel;
export type EdiFile = BillingEdiFileModel;
export type ClaimStatusAnswer = BillingClaimStatusModel;
export type Reopening = BillingReopeningModel;
export type SetupGap = BillingSetupCheckModel;
export type EnrollmentStep = BillingEnrollmentStepModel;

export const ENROLLMENT_ACTION: Record<string, string> = { end: "End the policy", dates: "Change the dates", none: "Nothing to do", no_match: "No policy here", several: "Several policies" };

/** What an 834 file asks of the policies, member by member. Nothing changes until applied. */
export const fetchEnrollment = (tenantId: string, id: string) => guarded("coverage.see", "the enrollment file", () => getBillingEnrollmentStepsApiV1TenantsTenantIdBillingEdiFilesFileIdEnrollmentGet(tenantId, id));

export const applyEnrollment = (tenantId: string, id: string, steps: number[]) =>
  guarded("coverage.change", "changing policies from an enrollment file", () => applyBillingEnrollmentStepsApiV1TenantsTenantIdBillingEdiFilesFileIdEnrollmentPost(tenantId, id, { steps }));

const submitting = <T>(what: string, call: () => Promise<T>) => guarded("billing.claims.submit", what, call);
const posting = <T>(what: string, call: () => Promise<T>) => guarded("billing.payments.post", what, call);
const settingUp = <T>(what: string, call: () => Promise<T>) => guarded("billing.settings.change", what, call);

export const FILE_STATUS: Record<string, string> = {
  ready: "Waiting to be uploaded",
  uploaded: "Uploaded",
  processed: "Read",
  failed: "Not read or withdrawn",
  kept: "Sent by the clearinghouse",
};
export const FILE_DIRECTION: Record<string, string> = { sent: "Sent", received: "Received" };
export const USAGE: Record<string, string> = { production: "Production", test: "Test" };

export const fetchClearinghouse = (tenantId: string) => see("the clearinghouse setup", () => getBillingClearinghouseApiV1TenantsTenantIdBillingClearinghouseGet(tenantId));

export const saveClearinghouse = (tenantId: string, body: ClearinghouseSetup) =>
  settingUp("changing the clearinghouse", () => saveBillingClearinghouseApiV1TenantsTenantIdBillingClearinghousePut(tenantId, body));

export const fetchOptions = (tenantId: string) => see("the billing options", () => getBillingOptionsApiV1TenantsTenantIdBillingOptionsGet(tenantId));

export const saveOptions = (tenantId: string, body: BillingOptions) => settingUp("changing the billing options", () => saveBillingOptionsApiV1TenantsTenantIdBillingOptionsPut(tenantId, body));

export type BillingSwitches = BillingSwitchesModel;
export type BillingSwitchPreview = BillingSwitchPreviewModel;
export type BillingSwitchName = BillingSwitchModel["name"];

/** Billing's safety switches: each off until a person previews it and switches it on. */
export const fetchSwitches = (tenantId: string) => see("billing's safety switches", () => getBillingSwitchesApiV1TenantsTenantIdBillingSwitchesGet(tenantId));

export const previewSwitch = (tenantId: string, name: BillingSwitchName) =>
  settingUp("previewing a billing switch", () => previewBillingSwitchApiV1TenantsTenantIdBillingSwitchesNamePreviewPost(tenantId, name));

export const saveSwitch = (tenantId: string, name: BillingSwitchName, on: boolean, previewed: number | null) =>
  settingUp("changing a billing switch", () => saveBillingSwitchApiV1TenantsTenantIdBillingSwitchesNamePut(tenantId, name, { on, previewed }));

export const fetchSetupCheck = (tenantId: string) => see("the setup check", () => checkBillingSetupApiV1TenantsTenantIdBillingSetupCheckGet(tenantId)).then((found) => found.missing);

export const fetchEdiFiles = (tenantId: string, search: { direction?: "sent" | "received"; status?: "ready" | "uploaded" | "processed" | "failed" | "kept"; limit?: number; offset?: number } = {}): Promise<Page<EdiFile>> =>
  see("the claim files", () => listBillingEdiFilesApiV1TenantsTenantIdBillingEdiFilesGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.files, total: found.total }));

export const downloadEdiFile = (tenantId: string, id: string) => see("this file", () => downloadBillingEdiFileApiV1TenantsTenantIdBillingEdiFilesFileIdContentGet(tenantId, id));

export const makeClaimFiles = (tenantId: string, claimIds: string[] = []) =>
  submitting("making claim files", () => makeBillingClaimFilesApiV1TenantsTenantIdBillingEdiFilesClaimsPost(tenantId, { claim_ids: claimIds }));

export const markUploaded = (tenantId: string, id: string) => submitting("sending claims", () => markBillingClaimFileUploadedApiV1TenantsTenantIdBillingEdiFilesFileIdUploadedPost(tenantId, id));

export const withdrawFile = (tenantId: string, id: string) => submitting("withdrawing claim files", () => withdrawBillingClaimFileApiV1TenantsTenantIdBillingEdiFilesFileIdWithdrawPost(tenantId, id));

export const uploadEdiFile = (tenantId: string, name: string, dataBase64: string) =>
  posting("uploading response files", () => uploadBillingEdiFileApiV1TenantsTenantIdBillingEdiFilesUploadPost(tenantId, { name, data_base64: dataBase64 }));

export const runEdiFile = (tenantId: string, id: string) => posting("reading response files", () => runBillingEdiFileApiV1TenantsTenantIdBillingEdiFilesFileIdRunPost(tenantId, id));

export const fetchClaimStatuses = (tenantId: string, claimId: string) =>
  see("the payer's status answers", () => listBillingClaimStatusesApiV1TenantsTenantIdBillingClaimsClaimIdStatusesGet(tenantId, claimId)).then((found) => found.statuses);

export const checkWithClearinghouse = (tenantId: string, claimId: string) =>
  submitting("checking claims with the clearinghouse", () => checkBillingClaimWithClearinghouseApiV1TenantsTenantIdBillingClaimsClaimIdClearinghouseCheckPost(tenantId, claimId));

export const reopenDeposit = (tenantId: string, depositId: string, reason: string) =>
  posting("reopening deposits", () => reopenBillingDepositApiV1TenantsTenantIdBillingDepositsDepositIdReopenPost(tenantId, depositId, { reason }));

export const fetchReopenings = (tenantId: string, depositId: string) =>
  see("the deposit's reopenings", () => listBillingDepositReopeningsApiV1TenantsTenantIdBillingDepositsDepositIdReopeningsGet(tenantId, depositId)).then((found) => found.reopenings);

/** A file as base64, for an upload. */
export async function fileBase64(file: File): Promise<string> {
  const buffer = new Uint8Array(await file.arrayBuffer());
  let text = "";
  for (let start = 0; start < buffer.length; start += 0x8000) text += String.fromCharCode(...buffer.subarray(start, start + 0x8000));
  return btoa(text);
}

/** Save text as a file the person downloads. */
export function saveText(name: string, content: string): void {
  const url = URL.createObjectURL(new Blob([content], { type: "text/plain" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}
