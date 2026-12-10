import {
  addBillingPenaltyApiV1TenantsTenantIdBillingFeesPenaltiesPost,
  addBillingReceiptFileApiV1TenantsTenantIdBillingReceiptsRecordKindRecordIdFilesPost,
  describeBillingCodesApiV1TenantsTenantIdBillingCodeWordsGet,
  getBillingClaimClinicalApiV1TenantsTenantIdBillingClaimsClaimIdClinicalGet,
  getBillingClinicalChoicesApiV1TenantsTenantIdBillingClinicalChoicesGet,
  getBillingEobFileApiV1TenantsTenantIdBillingEobFilesFileIdGet,
  getBillingEobFileContentApiV1TenantsTenantIdBillingEobFilesFileIdContentGet,
  getBillingFeeRulesApiV1TenantsTenantIdBillingFeeRulesGet,
  getBillingReceiptFileContentApiV1TenantsTenantIdBillingReceiptFilesFileIdContentGet,
  getBillingSummaryApiV1TenantsTenantIdBillingSummaryGet,
  listBillingAdjustmentCodesApiV1TenantsTenantIdBillingCodeListsKindGet,
  listBillingCodeListsApiV1TenantsTenantIdBillingCodeListsGet,
  listBillingEobFilesApiV1TenantsTenantIdBillingEobFilesGet,
  listBillingFeesApiV1TenantsTenantIdBillingFeesGet,
  listBillingReceiptFilesApiV1TenantsTenantIdBillingReceiptsRecordKindRecordIdFilesGet,
  loadBillingAdjustmentCodesApiV1TenantsTenantIdBillingCodeListsKindLoadPost,
  postBillingEobFileApiV1TenantsTenantIdBillingEobFilesFileIdPostPost,
  readBillingEobFileApiV1TenantsTenantIdBillingEobFilesFileIdReadPost,
  removeBillingReceiptFileApiV1TenantsTenantIdBillingReceiptFilesFileIdRemovePost,
  saveBillingAdjustmentCodeApiV1TenantsTenantIdBillingCodeListsKindCodePut,
  saveBillingClaimClinicalApiV1TenantsTenantIdBillingClaimsClaimIdClinicalPut,
  saveBillingEobDraftApiV1TenantsTenantIdBillingEobFilesFileIdDraftPut,
  saveBillingFeeRulesApiV1TenantsTenantIdBillingFeeRulesPut,
  setBillingEobFileAsideApiV1TenantsTenantIdBillingEobFilesFileIdSetAsidePost,
  uploadBillingEobFileApiV1TenantsTenantIdBillingEobFilesPost,
  waiveBillingFeeApiV1TenantsTenantIdBillingFeesFeeIdWaivePost,
  type BillingAdjustmentCodeModel,
  type BillingClinicalModel,
  type BillingEobDetail,
  type BillingEobDraftModel,
  type BillingEobFileModel,
  type BillingEobLineModel,
  type BillingFeeModel,
  type BillingFeeRulesModel,
  type BillingFileUploadBodyContentType,
  type BillingPenaltyBody,
  type BillingReceiptFileModel,
  type BillingSummaryBucketModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only } from "../records/hooks";
import { see } from "./api";

/**
 * Billing extras: fees and their settings, code lists, EOBs read from documents (a person
 * checks and posts), receipt files kept on a remittance, payment or deposit, a claim's
 * clinical answers, and the billing summary.
 */

export type Fee = BillingFeeModel;
export type FeeRules = BillingFeeRulesModel;
export type PenaltyInput = BillingPenaltyBody;
export type AdjustmentCode = BillingAdjustmentCodeModel;
export type EobFile = BillingEobFileModel;
export type EobDetail = BillingEobDetail;
export type EobDraft = BillingEobDraftModel;
export type EobLine = BillingEobLineModel;
export type ReceiptFile = BillingReceiptFileModel;
export type Clinical = BillingClinicalModel;
export type SummaryBucket = BillingSummaryBucketModel;
export type CodeKind = "carc" | "rarc" | "posting";
export type ReceiptRecord = "remittance" | "payment" | "deposit";

const settingUp = <T>(what: string, call: () => Promise<T>) => guarded("billing.settings.change", what, call);
const posting = <T>(what: string, call: () => Promise<T>) => guarded("billing.payments.post", what, call);
const approving = <T>(what: string, call: () => Promise<T>) => guarded("billing.writeoffs.approve", what, call);
const claims = <T>(what: string, call: () => Promise<T>) => guarded("billing.claims.change", what, call);

export const FEE_KIND: Record<string, string> = { cancellation: "Cancellation fee", late: "Late fee", penalty: "Penalty" };
export const FEE_STATUS: Record<string, string> = { active: "Charged", waived: "Waived" };
export const EOB_STATUS: Record<string, string> = { uploaded: "Waiting to be read", read: "Read: check and post", posted: "Posted", set_aside: "Set aside" };
export const CMN_TYPE: Record<string, string> = { "": "None", initial: "Initial", revised: "Revised", renewal: "Renewal" };

/* ---------- files ---------- */

export const FILE_TYPES = ["application/pdf", "image/tiff", "image/png", "image/jpeg"] as const;
const MAX_FILE_BYTES = 15 * 1024 * 1024;

export function fileProblem(file: { size: number; type: string }): string {
  if (!(FILE_TYPES as readonly string[]).includes(file.type)) return "Choose a PDF, TIFF, PNG or JPEG file.";
  if (!file.size) return "The file is empty.";
  if (file.size > MAX_FILE_BYTES) return "The file is larger than 15 MB.";
  return "";
}

const base64Of = (buffer: ArrayBuffer): string => {
  const bytes = new Uint8Array(buffer);
  let text = "";
  for (let at = 0; at < bytes.length; at += 0x8000) text += String.fromCharCode(...bytes.subarray(at, at + 0x8000));
  return btoa(text);
};

const blobOf = (found: { name: string; content_type: string; data_base64: string }) => {
  const binary = atob(found.data_base64);
  const bytes = new Uint8Array(binary.length);
  for (let at = 0; at < binary.length; at += 1) bytes[at] = binary.charCodeAt(at);
  return { name: found.name, type: found.content_type, blob: new Blob([bytes], { type: found.content_type }) };
};

const uploadBody = async (file: File) => ({
  name: file.name,
  content_type: file.type as BillingFileUploadBodyContentType,
  data_base64: base64Of(await file.arrayBuffer()),
});

/* ---------- fees ---------- */

export const fetchFeeRules = (tenantId: string) => see("the fee settings", () => getBillingFeeRulesApiV1TenantsTenantIdBillingFeeRulesGet(tenantId));

export const saveFeeRules = (tenantId: string, rules: FeeRules) => settingUp("changing the fee settings", () => saveBillingFeeRulesApiV1TenantsTenantIdBillingFeeRulesPut(tenantId, rules));

export const fetchFees = (tenantId: string, query: { contact_id?: string; kind?: string; status?: string; offset?: number; limit?: number }) =>
  see("the fees", () => listBillingFeesApiV1TenantsTenantIdBillingFeesGet(tenantId, only({ ...query }) as never)).then((found) => ({ rows: found.fees, total: found.total }));

export const addPenalty = (tenantId: string, input: PenaltyInput) => posting("adding penalties", () => addBillingPenaltyApiV1TenantsTenantIdBillingFeesPenaltiesPost(tenantId, input));

export const waiveFee = (tenantId: string, feeId: string, reason: string) => approving("waiving fees", () => waiveBillingFeeApiV1TenantsTenantIdBillingFeesFeeIdWaivePost(tenantId, feeId, { reason }));

/* ---------- code lists ---------- */

export const fetchCodeLists = (tenantId: string) => see("the code lists", () => listBillingCodeListsApiV1TenantsTenantIdBillingCodeListsGet(tenantId));

export const fetchCodes = (tenantId: string, kind: CodeKind, query: { q?: string; offset?: number; limit?: number }) =>
  see("the codes", () => listBillingAdjustmentCodesApiV1TenantsTenantIdBillingCodeListsKindGet(tenantId, kind, only({ ...query }))).then((found) => ({ rows: found.codes, total: found.total }));

export const loadCodes = (tenantId: string, kind: CodeKind, text: string) =>
  settingUp("loading code lists", () => loadBillingAdjustmentCodesApiV1TenantsTenantIdBillingCodeListsKindLoadPost(tenantId, kind, { text }));

export const saveCode = (tenantId: string, kind: CodeKind, code: string, description: string, active: boolean) =>
  settingUp("changing codes", () => saveBillingAdjustmentCodeApiV1TenantsTenantIdBillingCodeListsKindCodePut(tenantId, kind, code, { description, active }));

export const describeCodes = (tenantId: string, codes: string[]) =>
  codes.length
    ? see("the code words", () => describeBillingCodesApiV1TenantsTenantIdBillingCodeWordsGet(tenantId, { codes })).then((found) => found.words)
    : Promise.resolve({} as Record<string, string>);

/* ---------- EOBs ---------- */

export const fetchEobFiles = (tenantId: string, query: { status?: string; offset?: number; limit?: number }) =>
  see("the EOB files", () => listBillingEobFilesApiV1TenantsTenantIdBillingEobFilesGet(tenantId, only({ ...query }) as never)).then((found) => ({ rows: found.files, total: found.total }));

export const fetchEob = (tenantId: string, id: string) => see("this EOB", () => getBillingEobFileApiV1TenantsTenantIdBillingEobFilesFileIdGet(tenantId, id));

export const fetchEobContent = (tenantId: string, id: string) => see("the EOB file", () => getBillingEobFileContentApiV1TenantsTenantIdBillingEobFilesFileIdContentGet(tenantId, id)).then(blobOf);

export const uploadEob = async (tenantId: string, file: File) => {
  const body = await uploadBody(file);
  return posting("uploading EOBs", () => uploadBillingEobFileApiV1TenantsTenantIdBillingEobFilesPost(tenantId, body));
};

export const readEob = (tenantId: string, id: string) => posting("reading EOBs", () => readBillingEobFileApiV1TenantsTenantIdBillingEobFilesFileIdReadPost(tenantId, id));

export const saveEobDraft = (tenantId: string, id: string, draft: EobDraft) =>
  posting("changing EOB drafts", () => saveBillingEobDraftApiV1TenantsTenantIdBillingEobFilesFileIdDraftPut(tenantId, id, { ...draft, found: [] }));

export const postEob = (tenantId: string, id: string) => posting("posting EOBs", () => postBillingEobFileApiV1TenantsTenantIdBillingEobFilesFileIdPostPost(tenantId, id));

export const setEobAside = (tenantId: string, id: string, reason: string) =>
  posting("setting EOBs aside", () => setBillingEobFileAsideApiV1TenantsTenantIdBillingEobFilesFileIdSetAsidePost(tenantId, id, { reason }));

/* ---------- receipt files ---------- */

export const fetchReceiptFiles = (tenantId: string, kind: ReceiptRecord, recordId: string) =>
  see("the receipt files", () => listBillingReceiptFilesApiV1TenantsTenantIdBillingReceiptsRecordKindRecordIdFilesGet(tenantId, kind, recordId)).then((found) => found.files);

export const addReceiptFile = async (tenantId: string, kind: ReceiptRecord, recordId: string, file: File) => {
  const body = await uploadBody(file);
  return posting("adding receipt files", () => addBillingReceiptFileApiV1TenantsTenantIdBillingReceiptsRecordKindRecordIdFilesPost(tenantId, kind, recordId, body));
};

export const fetchReceiptContent = (tenantId: string, id: string) =>
  see("the receipt file", () => getBillingReceiptFileContentApiV1TenantsTenantIdBillingReceiptFilesFileIdContentGet(tenantId, id)).then(blobOf);

export const removeReceiptFile = (tenantId: string, id: string, reason: string) =>
  posting("removing receipt files", () => removeBillingReceiptFileApiV1TenantsTenantIdBillingReceiptFilesFileIdRemovePost(tenantId, id, { reason }));

/* ---------- clinical answers ---------- */

export const fetchClinicalChoices = (tenantId: string) => see("the paperwork choices", () => getBillingClinicalChoicesApiV1TenantsTenantIdBillingClinicalChoicesGet(tenantId));

export const fetchClinical = (tenantId: string, claimId: string) => see("the claim's clinical answers", () => getBillingClaimClinicalApiV1TenantsTenantIdBillingClaimsClaimIdClinicalGet(tenantId, claimId));

export const saveClinical = (tenantId: string, claimId: string, clinical: Clinical) =>
  claims("changing claims", () => saveBillingClaimClinicalApiV1TenantsTenantIdBillingClaimsClaimIdClinicalPut(tenantId, claimId, clinical));

/* ---------- the summary ---------- */

export const fetchSummary = (tenantId: string) => see("the billing summary", () => getBillingSummaryApiV1TenantsTenantIdBillingSummaryGet(tenantId));
