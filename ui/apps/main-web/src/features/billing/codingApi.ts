import {
  acceptBillingCodingProposalApiV1TenantsTenantIdBillingCodingClaimsClaimIdProposalsProposalIdAcceptPost,
  addBillingCodingStartersApiV1TenantsTenantIdBillingCodingRulesStartersPost,
  clearBillingLineNarrativeApiV1TenantsTenantIdBillingCodingClaimsClaimIdLinesLineIdNarrativeDelete,
  dismissBillingCodingProposalApiV1TenantsTenantIdBillingCodingClaimsClaimIdProposalsProposalIdDismissPost,
  getBillingClaimCodingApiV1TenantsTenantIdBillingCodingClaimsClaimIdGet,
  getBillingCodingSettingsApiV1TenantsTenantIdBillingCodingSettingsGet,
  getBillingOrderCodingApiV1TenantsTenantIdBillingCodingOrdersOrderIdGet,
  listBillingCodingRulesApiV1TenantsTenantIdBillingCodingRulesGet,
  previewBillingCodingModeApiV1TenantsTenantIdBillingCodingSettingsPreviewPost,
  refreshBillingClaimCodingApiV1TenantsTenantIdBillingCodingClaimsClaimIdRefreshPost,
  saveBillingCodingSettingsApiV1TenantsTenantIdBillingCodingSettingsPut,
  saveBillingOrderCodingFactsApiV1TenantsTenantIdBillingCodingOrdersOrderIdFactsPut,
  type BillingCodingFactsModel,
  type BillingCodingLineModel,
  type BillingCodingModePreviewModel,
  type BillingCodingProposalModel,
  type BillingCodingRulesResponse,
  type BillingCodingRuleVersionModel,
  type BillingCodingSettingsModel,
  type BillingCodingViewResponse,
  type BillingFoundEquipmentModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { see } from "./api";

/**
 * Claim line narratives and modifier proposals (workstream 15). Off by default: nothing is
 * proposed or checked and every claim is sent as before. In "suggest" a person accepts each
 * proposal; only "auto" applies complete proposals, and only to draft claims. Templates and
 * modifier rules are rule sets approved under Rules.
 */

export type CodingSettings = BillingCodingSettingsModel;
export type ModePreview = BillingCodingModePreviewModel;
export type CodingView = BillingCodingViewResponse;
export type CodingLine = BillingCodingLineModel;
export type CodingProposal = BillingCodingProposalModel;
export type CodingFacts = BillingCodingFactsModel;
export type FoundEquipment = BillingFoundEquipmentModel;
export type CodingRules = BillingCodingRulesResponse;
export type CodingRuleVersion = BillingCodingRuleVersionModel;
export type CodingMode = CodingSettings["mode"];

const claiming = <T>(what: string, call: () => Promise<T>) => guarded("billing.claims.change", what, call);
const settingUp = <T>(what: string, call: () => Promise<T>) => guarded("billing.settings.change", what, call);

export const MODE: Record<string, string> = {
  off: "Off",
  suggest: "Suggest",
  auto: "Apply automatically",
};

export const PROPOSAL_STATUS: Record<string, string> = {
  open: "Open",
  accepted: "Accepted",
  applied: "Applied automatically",
  dismissed: "Set aside",
  superseded: "No longer proposed",
};

export const FACT_NAME: Record<string, string> = {
  situation: "Situation",
  base_code: "Base equipment code",
  base_serial: "Base equipment serial",
  base_acquired: "When the base equipment was acquired",
  base_source: "Where the base equipment fact came from",
  item_condition: "New or used",
  insulin_treated: "Insulin treated",
  documentation_met: "Documentation met",
  abn_on_file: "ABN on file",
  expected_denial: "Denial expected",
  rental_month: "Rental month",
  service_from: "Service date",
  order_type: "Order type",
  code: "Item code",
};

export const factNames = (names: readonly string[]) => names.map((name) => FACT_NAME[name] ?? name).join(", ");

export const fetchCodingSettings = (tenantId: string) => see("the narrative and modifier settings", () => getBillingCodingSettingsApiV1TenantsTenantIdBillingCodingSettingsGet(tenantId));

export const previewCodingMode = (tenantId: string, mode: CodingMode) =>
  settingUp("changing the narrative and modifier settings", () => previewBillingCodingModeApiV1TenantsTenantIdBillingCodingSettingsPreviewPost(tenantId, { mode }));

export const saveCodingMode = (tenantId: string, mode: CodingMode) =>
  settingUp("changing the narrative and modifier settings", () => saveBillingCodingSettingsApiV1TenantsTenantIdBillingCodingSettingsPut(tenantId, { mode }));

export const fetchCodingRules = (tenantId: string) => see("the narrative templates and modifier rules", () => listBillingCodingRulesApiV1TenantsTenantIdBillingCodingRulesGet(tenantId));

export const addCodingStarters = (tenantId: string) =>
  settingUp("adding the starter templates", () => addBillingCodingStartersApiV1TenantsTenantIdBillingCodingRulesStartersPost(tenantId));

export const fetchOrderCoding = (tenantId: string, orderId: string) => see("the order's narratives and modifiers", () => getBillingOrderCodingApiV1TenantsTenantIdBillingCodingOrdersOrderIdGet(tenantId, orderId));

export const saveOrderFacts = (tenantId: string, orderId: string, facts: CodingFacts) =>
  claiming("recording the order's facts", () => saveBillingOrderCodingFactsApiV1TenantsTenantIdBillingCodingOrdersOrderIdFactsPut(tenantId, orderId, facts));

export const fetchClaimCoding = (tenantId: string, claimId: string) => see("the claim's narratives and modifiers", () => getBillingClaimCodingApiV1TenantsTenantIdBillingCodingClaimsClaimIdGet(tenantId, claimId));

export const refreshClaimCoding = (tenantId: string, claimId: string) =>
  claiming("proposing narratives and modifiers", () => refreshBillingClaimCodingApiV1TenantsTenantIdBillingCodingClaimsClaimIdRefreshPost(tenantId, claimId));

export const acceptProposal = (tenantId: string, claimId: string, proposalId: string) =>
  claiming("accepting proposals", () => acceptBillingCodingProposalApiV1TenantsTenantIdBillingCodingClaimsClaimIdProposalsProposalIdAcceptPost(tenantId, claimId, proposalId));

export const dismissProposal = (tenantId: string, claimId: string, proposalId: string, reason: string) =>
  claiming("setting proposals aside", () =>
    dismissBillingCodingProposalApiV1TenantsTenantIdBillingCodingClaimsClaimIdProposalsProposalIdDismissPost(tenantId, claimId, proposalId, { reason }),
  );

export const clearNarrative = (tenantId: string, claimId: string, lineId: string) =>
  claiming("changing claim lines", () => clearBillingLineNarrativeApiV1TenantsTenantIdBillingCodingClaimsClaimIdLinesLineIdNarrativeDelete(tenantId, claimId, lineId));
