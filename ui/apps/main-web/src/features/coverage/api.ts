import {
  addCoverageAuthorizationApiV1TenantsTenantIdCoverageAuthorizationsPost,
  addCoverageEligibilityResultApiV1TenantsTenantIdCoverageEligibilityResultsPost,
  addCoveragePayerApiV1TenantsTenantIdCoveragePayersPost,
  addCoveragePolicyApiV1TenantsTenantIdCoveragePoliciesPost,
  changeCoverageAuthorizationApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdPut,
  changeCoveragePayerApiV1TenantsTenantIdCoveragePayersPayerIdPut,
  changeCoveragePolicyApiV1TenantsTenantIdCoveragePoliciesPolicyIdPut,
  deactivateCoveragePayerApiV1TenantsTenantIdCoveragePayersPayerIdDeactivatePost,
  deactivateCoveragePolicyApiV1TenantsTenantIdCoveragePoliciesPolicyIdDeactivatePost,
  endCoveragePolicyApiV1TenantsTenantIdCoveragePoliciesPolicyIdEndPost,
  getCoverageAuthorizationApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdGet,
  getCoveragePayerAnswerApiV1TenantsTenantIdCoverageEligibilityResultsResultIdPayerAnswerGet,
  linkCoverageAuthorizationOrderApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdOrdersPost,
  listCoverageAuthorizationsApiV1TenantsTenantIdCoverageAuthorizationsGet,
  listCoverageEligibilityResultsApiV1TenantsTenantIdCoverageEligibilityResultsGet,
  listCoveragePayersApiV1TenantsTenantIdCoveragePayersGet,
  listCoveragePoliciesApiV1TenantsTenantIdCoveragePoliciesGet,
  moveCoverageAuthorizationApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdStatusPost,
  reactivateCoveragePayerApiV1TenantsTenantIdCoveragePayersPayerIdReactivatePost,
  reactivateCoveragePolicyApiV1TenantsTenantIdCoveragePoliciesPolicyIdReactivatePost,
  renewCoverageAuthorizationApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdRenewalsPost,
  setCoverageAuthorizationLinesApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdLinesPut,
  useCoverageAuthorizationUnitsApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdUnitsPost,
  voidCoverageEligibilityResultApiV1TenantsTenantIdCoverageEligibilityResultsResultIdVoidPost,
  type CoverageAuthLineBody,
  type CoverageAuthorizationDetailsBody,
  type CoverageAuthorizationModel,
  type CoverageAuthorizationResponse,
  type CoverageAuthStatusBody,
  type CoverageEligibilityModel,
  type CoveragePayerBody,
  type CoveragePayerModel,
  type CoveragePhoneResultBody,
  type CoveragePolicyBody,
  type CoveragePolicyModel,
  type NewCoverageAuthorizationBody,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";

/** The coverage screens' calls to the `coverage` module's routes: payers, a person's
 *  policies, eligibility results and authorizations. */

export type Payer = CoveragePayerModel;
export type PayerInput = CoveragePayerBody;
export type Policy = CoveragePolicyModel;
export type PolicyInput = CoveragePolicyBody;
export type Eligibility = CoverageEligibilityModel;
export type PhoneResult = CoveragePhoneResultBody;
export type Authorization = CoverageAuthorizationModel;
export type AuthorizationDetail = CoverageAuthorizationResponse;
export type NewAuthorization = NewCoverageAuthorizationBody;
export type AuthLine = CoverageAuthLineBody;
export type AuthDecision = CoverageAuthStatusBody;
/** A change of the number, dates and units, with the working details (assignee, services,
 *  who authorized it, comments). A detail left out is kept. */
export type AuthChange = CoverageAuthorizationDetailsBody;

export const AUTH_STATUS: Record<string, string> = {
  drafted: "Drafted",
  submitted: "Submitted",
  pending: "Pending",
  approved: "Approved",
  denied: "Denied",
  more_info: "More information needed",
  cancelled: "Cancelled",
};

export const KIND: Record<string, string> = { first: "First request", resubmission: "Resubmission", appeal: "Appeal", renewal: "Renewal" };

const see = <T>(what: string, call: () => Promise<T>) => guarded("coverage.see", what, call);
const records = <T>(what: string, call: () => Promise<T>) => guarded("coverage.records.change", what, call);

/* ---------- payers ---------- */

export const fetchPayers = (tenantId: string, search: { q?: string; inactive?: boolean; limit?: number; offset?: number } = {}): Promise<Page<Payer>> =>
  see("the payers", () => listCoveragePayersApiV1TenantsTenantIdCoveragePayersGet(tenantId, only({ ...search }))).then((found) => ({
    rows: found.payers,
    total: found.total,
  }));

export const addPayer = (tenantId: string, payerId: string, payer: PayerInput) =>
  guarded("coverage.change", "adding payers", () => addCoveragePayerApiV1TenantsTenantIdCoveragePayersPost(tenantId, { ...payer, payer_id: payerId }));

export const savePayer = (tenantId: string, payerId: string, payer: PayerInput) =>
  guarded("coverage.change", "changing payers", () => changeCoveragePayerApiV1TenantsTenantIdCoveragePayersPayerIdPut(tenantId, payerId, payer));

export const setPayerActive = (tenantId: string, payerId: string, active: boolean) =>
  guarded("coverage.change", active ? "reactivating payers" : "deactivating payers", () =>
    active
      ? reactivateCoveragePayerApiV1TenantsTenantIdCoveragePayersPayerIdReactivatePost(tenantId, payerId)
      : deactivateCoveragePayerApiV1TenantsTenantIdCoveragePayersPayerIdDeactivatePost(tenantId, payerId),
  );

/* ---------- policies ---------- */

export interface PolicySearch {
  contact_id?: string;
  member_id?: string;
  payer_id?: string;
  inactive?: boolean;
  limit?: number;
  offset?: number;
}

export const fetchPolicies = (tenantId: string, search: PolicySearch = {}): Promise<Page<Policy>> =>
  see("the policies", () => listCoveragePoliciesApiV1TenantsTenantIdCoveragePoliciesGet(tenantId, only({ ...search }))).then((found) => ({
    rows: found.policies,
    total: found.total,
  }));

export const addPolicy = (tenantId: string, contactId: string, policy: PolicyInput) =>
  records("adding policies", () => addCoveragePolicyApiV1TenantsTenantIdCoveragePoliciesPost(tenantId, { ...policy, contact_id: contactId }));

/** Saves a policy. When it overlaps another of the same level, the other one is ended
 *  before it and `shortened` says so. */
export const savePolicy = (tenantId: string, id: string, policy: PolicyInput) =>
  records("changing policies", () => changeCoveragePolicyApiV1TenantsTenantIdCoveragePoliciesPolicyIdPut(tenantId, id, policy));

export const endPolicy = (tenantId: string, id: string, ends: string) =>
  records("ending policies", () => endCoveragePolicyApiV1TenantsTenantIdCoveragePoliciesPolicyIdEndPost(tenantId, id, { ends }));

export const setPolicyActive = (tenantId: string, id: string, active: boolean) =>
  records(active ? "reactivating policies" : "deactivating policies", () =>
    active
      ? reactivateCoveragePolicyApiV1TenantsTenantIdCoveragePoliciesPolicyIdReactivatePost(tenantId, id)
      : deactivateCoveragePolicyApiV1TenantsTenantIdCoveragePoliciesPolicyIdDeactivatePost(tenantId, id),
  );

export function policyInput(policy: Policy): PolicyInput {
  const { level, payer_id, payer_name, member_id, group_number, plan_name, plan_type, plan_number, relationship, subscriber_contact_id, subscriber, employer, starts, ends, benefits, notes } = policy;
  return { level, payer_id, payer_name, member_id, group_number, plan_name, plan_type, plan_number, relationship, subscriber_contact_id, subscriber, employer, starts, ends, benefits, notes };
}

export const noPolicy: PolicyInput = {
  level: "P",
  payer_id: "",
  payer_name: "",
  member_id: "",
  group_number: "",
  plan_name: "",
  plan_type: "",
  plan_number: "",
  relationship: "S",
  subscriber_contact_id: null,
  subscriber: { first_name: "", last_name: "", dob: "", gender: "" },
  starts: "",
  ends: "",
  benefits: {},
  notes: "",
};

/* ---------- eligibility ---------- */

export const fetchEligibility = (
  tenantId: string,
  search: { contact_id?: string; policy_id?: string; voided?: boolean; limit?: number; offset?: number } = {},
): Promise<Page<Eligibility>> =>
  see("the eligibility results", () => listCoverageEligibilityResultsApiV1TenantsTenantIdCoverageEligibilityResultsGet(tenantId, only({ ...search }))).then(
    (found) => ({ rows: found.results, total: found.total }),
  );

export const addPhoneResult = (tenantId: string, result: PhoneResult) =>
  records("recording eligibility results", () => addCoverageEligibilityResultApiV1TenantsTenantIdCoverageEligibilityResultsPost(tenantId, result));

export const voidResult = (tenantId: string, id: string) =>
  records("voiding eligibility results", () => voidCoverageEligibilityResultApiV1TenantsTenantIdCoverageEligibilityResultsResultIdVoidPost(tenantId, id));

/** What the payer answered, as it came. Read only when someone opens it. */
export const fetchPayerAnswer = (tenantId: string, id: string) =>
  see("the payer's answer", () => getCoveragePayerAnswerApiV1TenantsTenantIdCoverageEligibilityResultsResultIdPayerAnswerGet(tenantId, id)).then(
    (found) => found.answer,
  );

/* ---------- authorizations ---------- */

export const fetchAuthorizations = (
  tenantId: string,
  search: { order_id?: string; status?: string; number?: string; limit?: number; offset?: number } = {},
): Promise<Page<Authorization>> =>
  see("the authorizations", () => listCoverageAuthorizationsApiV1TenantsTenantIdCoverageAuthorizationsGet(tenantId, only({ ...search }))).then(
    (found) => ({ rows: found.authorizations, total: found.total }),
  );

export const fetchAuthorization = (tenantId: string, id: string) =>
  see("this authorization", () => getCoverageAuthorizationApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdGet(tenantId, id));

export const addAuthorization = (tenantId: string, authorization: NewAuthorization) =>
  records("adding authorizations", () => addCoverageAuthorizationApiV1TenantsTenantIdCoverageAuthorizationsPost(tenantId, authorization));

export const saveAuthorization = (tenantId: string, id: string, change: AuthChange) =>
  records("changing authorizations", () => changeCoverageAuthorizationApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdPut(tenantId, id, change));

export const saveAuthLines = (tenantId: string, id: string, lines: AuthLine[]) =>
  records("changing an authorization's lines", () =>
    setCoverageAuthorizationLinesApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdLinesPut(tenantId, id, { lines }),
  );

/** Records what the payer said, or that the request was sent or cancelled. */
export const decideAuthorization = (tenantId: string, id: string, decision: AuthDecision) =>
  guarded("coverage.authorizations.decide", "recording a payer's decision", () =>
    moveCoverageAuthorizationApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdStatusPost(tenantId, id, decision),
  );

export const renewAuthorization = (tenantId: string, id: string) =>
  records("renewing authorizations", () => renewCoverageAuthorizationApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdRenewalsPost(tenantId, id));

export const recordUnits = (tenantId: string, id: string, hcpcs: string, units: number) =>
  records("recording units used", () => useCoverageAuthorizationUnitsApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdUnitsPost(tenantId, id, { hcpcs, units }));

/** One authorization on several orders: another order is covered by it too. */
export const linkAuthorizationOrder = (tenantId: string, id: string, orderId: string) =>
  records("linking an authorization to orders", () =>
    linkCoverageAuthorizationOrderApiV1TenantsTenantIdCoverageAuthorizationsAuthorizationIdOrdersPost(tenantId, id, { order_id: orderId }),
  );
