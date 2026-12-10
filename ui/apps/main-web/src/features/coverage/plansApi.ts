import {
  addCoveragePayerPlanApiV1TenantsTenantIdCoveragePayersPayerIdPlansPost,
  changeCoveragePayerPlanApiV1TenantsTenantIdCoveragePlansPlanIdPut,
  listCoveragePayerPlansApiV1TenantsTenantIdCoveragePayersPayerIdPlansGet,
  type CoveragePlanBody,
  type CoveragePlanModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";

/** A payer's plans and employer groups (t_0095). They sit beside the payer: the payer record
 *  and how a document's payer is matched are unchanged. Nothing is deleted; a plan or group
 *  is switched off. Changing them needs `coverage.change`, as changing payers does. */

export type PayerPlan = CoveragePlanModel;
export type PlanKind = "plan" | "group";
export type PlanInput = CoveragePlanBody;

export const PLAN_KIND_LABEL: Record<PlanKind, string> = { plan: "Plan", group: "Employer group" };

export const blankPlan: PlanInput = {
  code: "",
  name: "",
  plan_id: null,
  plan_type: "",
  administrator: "",
  employer: "",
  network: "",
  notes: "",
  active: true,
  end_date: null,
  administrator_id: null,
  network_id: null,
};

export const planInput = (plan: PayerPlan): PlanInput => ({
  code: plan.code,
  name: plan.name,
  plan_id: plan.plan_id,
  plan_type: plan.plan_type,
  administrator: plan.administrator,
  employer: plan.employer,
  network: plan.network,
  notes: plan.notes,
  active: plan.active,
  end_date: plan.end_date ?? null,
  administrator_id: plan.administrator_id ?? null,
  network_id: plan.network_id ?? null,
});

export const fetchPayerPlans = (tenantId: string, payerId: string) =>
  guarded("coverage.see", "the payer's plans and groups", () => listCoveragePayerPlansApiV1TenantsTenantIdCoveragePayersPayerIdPlansGet(tenantId, payerId)).then((found) => found.plans);

export const addPayerPlan = (tenantId: string, payerId: string, kind: PlanKind, input: PlanInput) =>
  guarded("coverage.change", "adding plans and groups", () => addCoveragePayerPlanApiV1TenantsTenantIdCoveragePayersPayerIdPlansPost(tenantId, payerId, { ...input, kind }));

export const changePayerPlan = (tenantId: string, planId: string, input: PlanInput) =>
  guarded("coverage.change", "changing plans and groups", () => changeCoveragePayerPlanApiV1TenantsTenantIdCoveragePlansPlanIdPut(tenantId, planId, input));
