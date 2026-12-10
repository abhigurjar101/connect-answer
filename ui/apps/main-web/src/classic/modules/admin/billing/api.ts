import {
  addBillingMedicareZipApiV1TenantsTenantIdBillingPricingMedicareZipCodesPost,
  addEligibilityPayerApiV1TenantsTenantIdCoverageEligibilityPayerSettingsPost,
  changeBillingMedicareZipApiV1TenantsTenantIdBillingPricingMedicareZipCodesZipIdPut,
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet,
  listAuditChangesApiV1TenantsTenantIdAuditChangesGet,
  listBillingAdjustmentCodesApiV1TenantsTenantIdBillingCodeListsKindGet,
  listBillingMedicareZipsApiV1TenantsTenantIdBillingPricingMedicareZipCodesGet,
  listEligibilityPayerSettingsApiV1TenantsTenantIdCoverageEligibilityPayerSettingsGet,
  listReferenceHcpcsCodesApiV1TenantsTenantIdReferenceCodesHcpcsGet,
  listReferenceIcdCodesApiV1TenantsTenantIdReferenceCodesIcdGet,
  saveBillingAdjustmentCodeApiV1TenantsTenantIdBillingCodeListsKindCodePut,
  saveEligibilityPayerSettingApiV1TenantsTenantIdCoverageEligibilityPayerSettingsPayerIdPut,
  saveReferenceHcpcsCodeApiV1TenantsTenantIdReferenceCodesHcpcsCodePut,
  saveReferenceIcdCodeApiV1TenantsTenantIdReferenceCodesIcdCodePut,
  type AuditChangeModel,
  type ListReferenceHcpcsCodesApiV1TenantsTenantIdReferenceCodesHcpcsGetParams,
  type ListReferenceIcdCodesApiV1TenantsTenantIdReferenceCodesIcdGetParams,
  type BillingAdjustmentCodeBody,
  type BillingAdjustmentCodeModel,
  type BillingMedicareZipBody,
  type BillingMedicareZipModel,
  type CoveragePayerDetailsModel,
  type EligibilityPayerSettingBody,
  type EligibilityPayerSettingModel,
  type ReferenceHcpcsEntryBody,
  type ReferenceHcpcsEntryModel,
  type ReferenceIcdEntryBody,
  type ReferenceIcdEntryModel,
} from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";

import { guarded } from "../../../../lib/access";
import type { Option } from "../../../components";

/** The Billing Setup pages' calls that no feature screen makes: the code tables, posting
 *  code setup, Medicare ZIP codes, eligibility payer settings and a payer's change trail. */

export type HcpcsEntry = ReferenceHcpcsEntryModel;
export type IcdEntry = ReferenceIcdEntryModel;
export type PostingCode = BillingAdjustmentCodeModel;
export type MedicareZip = BillingMedicareZipModel;
export type EligibilitySetting = EligibilityPayerSettingModel;
export type PayerDetails = CoveragePayerDetailsModel;
export type Change = AuditChangeModel;

/* ---------- code tables ---------- */

export const fetchHcpcs = (tenantId: string, search: ListReferenceHcpcsCodesApiV1TenantsTenantIdReferenceCodesHcpcsGetParams) =>
  listReferenceHcpcsCodesApiV1TenantsTenantIdReferenceCodesHcpcsGet(tenantId, search);

export const saveHcpcs = (tenantId: string, code: string, body: ReferenceHcpcsEntryBody) =>
  guarded("reference.lists.change", "changing the HCPCS codes", () => saveReferenceHcpcsCodeApiV1TenantsTenantIdReferenceCodesHcpcsCodePut(tenantId, code, body));

export const fetchIcd = (tenantId: string, search: ListReferenceIcdCodesApiV1TenantsTenantIdReferenceCodesIcdGetParams) =>
  listReferenceIcdCodesApiV1TenantsTenantIdReferenceCodesIcdGet(tenantId, search);

export const saveIcd = (tenantId: string, code: string, body: ReferenceIcdEntryBody) =>
  guarded("reference.lists.change", "changing the ICD-10 codes", () => saveReferenceIcdCodeApiV1TenantsTenantIdReferenceCodesIcdCodePut(tenantId, code, body));

/* ---------- posting codes (Transaction Code Setup) ---------- */

export const fetchCodes = (tenantId: string, kind: "carc" | "rarc" | "posting", search: { q?: string; limit?: number; offset?: number } = {}) =>
  guarded("billing.see", "the code lists", () => listBillingAdjustmentCodesApiV1TenantsTenantIdBillingCodeListsKindGet(tenantId, kind, search));

/** Every code of one list (the API pages them 200 at a time). */
export async function allCodes(tenantId: string, kind: "carc" | "rarc" | "posting"): Promise<{ codes: PostingCode[]; total: number }> {
  const codes: PostingCode[] = [];
  for (let offset = 0; offset < 5000; offset += 200) {
    const page = await fetchCodes(tenantId, kind, { limit: 200, offset });
    codes.push(...page.codes);
    if (codes.length >= page.total || page.codes.length === 0) break;
  }
  return { codes, total: codes.length };
}

export const savePostingCode =(tenantId: string, code: string, body: BillingAdjustmentCodeBody) =>
  guarded("billing.settings.change", "changing the posting codes", () =>
    saveBillingAdjustmentCodeApiV1TenantsTenantIdBillingCodeListsKindCodePut(tenantId, "posting", code, body),
  );

/* ---------- Medicare ZIP codes ---------- */

export const fetchMedicareZips = (tenantId: string, search: { state?: string; q?: string; schedule_id?: string; limit?: number; offset?: number }) =>
  guarded("billing.see", "the Medicare ZIP codes", () => listBillingMedicareZipsApiV1TenantsTenantIdBillingPricingMedicareZipCodesGet(tenantId, search));

export const saveMedicareZip = (tenantId: string, id: string | null, body: BillingMedicareZipBody) =>
  guarded("billing.pricing.change", "changing the Medicare ZIP codes", () =>
    id
      ? changeBillingMedicareZipApiV1TenantsTenantIdBillingPricingMedicareZipCodesZipIdPut(tenantId, id, body)
      : addBillingMedicareZipApiV1TenantsTenantIdBillingPricingMedicareZipCodesPost(tenantId, body),
  );

/* ---------- eligibility payer settings ---------- */

export const fetchEligibilitySettings = (tenantId: string) =>
  guarded("coverage.eligibility.see", "the eligibility payer settings", () =>
    listEligibilityPayerSettingsApiV1TenantsTenantIdCoverageEligibilityPayerSettingsGet(tenantId),
  ).then((found) => found.settings);

export const addEligibilityPayer = (tenantId: string, payerId: string, body: EligibilityPayerSettingBody) =>
  guarded("coverage.eligibility.settings.change", "adding eligibility payers", () =>
    addEligibilityPayerApiV1TenantsTenantIdCoverageEligibilityPayerSettingsPost(tenantId, { ...body, payer_id: payerId }),
  );

export const saveEligibilitySetting = (tenantId: string, payerId: string, body: EligibilityPayerSettingBody) =>
  guarded("coverage.eligibility.settings.change", "changing eligibility payers", () =>
    saveEligibilityPayerSettingApiV1TenantsTenantIdCoverageEligibilityPayerSettingsPayerIdPut(tenantId, payerId, body),
  );

/* ---------- a payer's change history ---------- */

export const fetchPayerHistory = (tenantId: string, payerId: string) =>
  guarded("organization.audit", "the insurance provider's history", () =>
    listAuditChangesApiV1TenantsTenantIdAuditChangesGet(tenantId, { record_type: "coverage_payers", record_id: `${tenantId}:${payerId}`, limit: 200 }),
  ).then((found) => found.changes);

/* ---------- lists of values ---------- */

export type OwnerLists = { key: string; options: { code: string; label: string; active?: boolean }[] }[];

/** One owner's lists of values (`billing`, `coverage`, `reference`, `orders`, `documents`). */
export function useOwnerLists(tenantId: string, owner: string) {
  return useQuery({
    queryKey: ["classic", "admin", "lists", owner, tenantId],
    queryFn: () => getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenantId, { owner }).then((found) => found.lists as OwnerLists),
  });
}

/** The active options of one list, as a select's options. */
export function listOptions(lists: OwnerLists | undefined, key: string): Option[] {
  return (lists?.find((list) => list.key === key)?.options ?? [])
    .filter((option) => option.active !== false)
    .map((option) => ({ value: option.code, label: option.label }));
}

/** The label of a code in a list, or the code itself. */
export function listLabel(lists: OwnerLists | undefined, key: string, code: string | null | undefined): string {
  if (!code) return "";
  return lists?.find((list) => list.key === key)?.options.find((option) => option.code === code)?.label ?? code;
}

export const YES_NO: Option[] = [
  { value: "yes", label: "Yes" },
  { value: "no", label: "No" },
];
