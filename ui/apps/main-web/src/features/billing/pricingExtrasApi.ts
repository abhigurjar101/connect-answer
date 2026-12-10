import {
  billingMedicareRateApiV1TenantsTenantIdBillingPricingMedicareRateGet,
  billingOrderPackagesApiV1TenantsTenantIdBillingPricingOrdersOrderIdPackagesGet,
  cloneBillingFeeVersionApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdVersionsNumberClonePost,
  importBillingFeeLinesApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdImportPost,
  inactivateBillingFeeLinesApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdInactivatePost,
  listBillingMedicarePeriodsApiV1TenantsTenantIdBillingPricingMedicarePeriodsGet,
  listBillingPackagesApiV1TenantsTenantIdBillingPricingPackagesGet,
  loadBillingMedicareFileApiV1TenantsTenantIdBillingPricingMedicarePeriodsPost,
  addBillingPackageApiV1TenantsTenantIdBillingPricingPackagesPost,
  changeBillingPackageApiV1TenantsTenantIdBillingPricingPackagesPackageIdPut,
  previewBillingFeeImportApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdImportPreviewPost,
  previewBillingFeeInactivationApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdInactivationPreviewPost,
  quoteBillingPackageApiV1TenantsTenantIdBillingPricingPackagesPackageIdQuoteGet,
  type BillingFeeImportBody,
  type BillingFeeImportPreviewResponse,
  type BillingFeeInactivationResponse,
  type BillingMedicareLoadBody,
  type BillingMedicarePeriodModel,
  type BillingMedicareRateResponse,
  type BillingPackageBody,
  type BillingPackageModel,
  type BillingPackageQuoteModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only } from "../records/hooks";
import { see } from "./api";

/**
 * Pricing beyond a schedule's own lines: copying a version, taking lines out after a
 * preview of the open orders they touch, importing a spreadsheet, packages priced as a
 * set, and the public Medicare fee schedule by state and ZIP.
 */

export type Package = BillingPackageModel;
export type PackageInput = BillingPackageBody;
export type PackageQuote = BillingPackageQuoteModel;
export type ImportPreview = BillingFeeImportPreviewResponse;
export type ImportInput = BillingFeeImportBody;
export type Inactivation = BillingFeeInactivationResponse;
export type MedicarePeriod = BillingMedicarePeriodModel;
export type MedicareLoad = BillingMedicareLoadBody;
export type MedicareRate = BillingMedicareRateResponse;

const pricing = <T>(what: string, call: () => Promise<T>) => guarded("billing.pricing.change", what, call);

/** What a schedule is for, in words. */
export const SCHEDULE_KIND: Record<string, string> = {
  standard: "Standard",
  medicare: "Medicare (allowed amounts from the Medicare fee schedule)",
  va: "Veterans Affairs",
};

export const MEDICARE_PART: Record<string, string> = {
  rates: "The fee schedule (rates by state)",
  rural_zips: "The rural ZIP code file",
};

export const cloneVersion = (tenantId: string, scheduleId: string, number: number, input: { target_schedule_id: string; effective_from: string | null; note: string }) =>
  pricing("copying fee schedule versions", () => cloneBillingFeeVersionApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdVersionsNumberClonePost(tenantId, scheduleId, number, input));

export const previewInactivation = (tenantId: string, scheduleId: string, lineIds: string[]) =>
  pricing("taking lines out of a fee schedule", () => previewBillingFeeInactivationApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdInactivationPreviewPost(tenantId, scheduleId, { line_ids: lineIds }));

export const inactivateLines = (tenantId: string, scheduleId: string, input: { line_ids: string[]; effective_from: string | null; note: string }) =>
  pricing("taking lines out of a fee schedule", () => inactivateBillingFeeLinesApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdInactivatePost(tenantId, scheduleId, input));

export const previewImport = (tenantId: string, scheduleId: string, input: ImportInput) =>
  pricing("importing fee schedule lines", () => previewBillingFeeImportApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdImportPreviewPost(tenantId, scheduleId, input));

export const importLines = (tenantId: string, scheduleId: string, input: ImportInput) =>
  pricing("importing fee schedule lines", () => importBillingFeeLinesApiV1TenantsTenantIdBillingPricingSchedulesScheduleIdImportPost(tenantId, scheduleId, input));

export const fetchPackages = (tenantId: string, includeInactive: boolean) =>
  see("the packages", () => listBillingPackagesApiV1TenantsTenantIdBillingPricingPackagesGet(tenantId, only({ include_inactive: includeInactive || undefined }))).then((found) => found.packages);

export const savePackage = (tenantId: string, id: string | null, input: PackageInput) =>
  pricing("changing packages", () =>
    id ? changeBillingPackageApiV1TenantsTenantIdBillingPricingPackagesPackageIdPut(tenantId, id, input) : addBillingPackageApiV1TenantsTenantIdBillingPricingPackagesPost(tenantId, input),
  );

export const quotePackage = (tenantId: string, id: string, ask: { payer_id?: string; day?: string } = {}) =>
  see("the package's price", () => quoteBillingPackageApiV1TenantsTenantIdBillingPricingPackagesPackageIdQuoteGet(tenantId, id, only({ ...ask })));

export const fetchOrderPackages = (tenantId: string, orderId: string) =>
  see("the packages the order fits", () => billingOrderPackagesApiV1TenantsTenantIdBillingPricingOrdersOrderIdPackagesGet(tenantId, orderId)).then((found) => found.packages);

export const fetchMedicarePeriods = (tenantId: string) =>
  see("the Medicare fee schedules", () => listBillingMedicarePeriodsApiV1TenantsTenantIdBillingPricingMedicarePeriodsGet(tenantId)).then((found) => found.periods);

export const loadMedicare = (tenantId: string, input: MedicareLoad) =>
  pricing("loading the Medicare fee schedule", () => loadBillingMedicareFileApiV1TenantsTenantIdBillingPricingMedicarePeriodsPost(tenantId, input));

export const fetchMedicareRate = (tenantId: string, ask: { code: string; state: string; zip: string; modifiers?: string[]; day?: string }) =>
  see("the Medicare rate", () => billingMedicareRateApiV1TenantsTenantIdBillingPricingMedicareRateGet(tenantId, { ...ask, ...only({ modifiers: ask.modifiers?.length ? ask.modifiers : undefined, day: ask.day }) }));
