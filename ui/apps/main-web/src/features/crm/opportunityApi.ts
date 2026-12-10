import { guarded } from "../../lib/access";
import { apiCall } from "../../lib/api";
import type { Page } from "../records/hooks";

/** Opportunities with their stages and approval, task comments, visit check-ins and the
 *  accounts map: the `crm` module's routes. */

const see = <T>(what: string, call: () => Promise<T>) => guarded("crm.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("crm.change", what, call);
const settings = <T>(what: string, call: () => Promise<T>) => guarded("crm.settings.change", what, call);
const approve = <T>(what: string, call: () => Promise<T>) => guarded("crm.opportunities.approve", what, call);
const base = (tenantId: string) => `/tenants/${tenantId}/crm`;

export type StageOutcome = "open" | "won" | "lost";
export type Approval = "none" | "pending" | "approved" | "rejected";

export interface Stage {
  key: string;
  label: string;
  outcome: StageOutcome;
  probability: number;
}

export interface Opportunity {
  id: string;
  account_id: string;
  name: string;
  stage: string;
  owner_user_id: string | null;
  lead_source: string;
  business_type: string;
  probability: number;
  amount: string;
  expected_close: string | null;
  next_step: string;
  competitors: string[];
  products: string[];
  approval: Approval;
  submitted_by: string | null;
  submitted_at: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_reason: string;
  closed_at: string | null;
  created_at: string;
  updated_at: string;
  created_by?: string | null;
}

export interface OpportunityInput {
  name: string;
  stage?: string;
  owner_user_id: string | null;
  lead_source: string;
  business_type: string;
  probability: number | null;
  amount: string;
  expected_close: string | null;
  next_step: string;
  competitors: string[];
  products: string[];
}

export interface OpportunityChange {
  id: string;
  at: string;
  by: string | null;
  action: string;
  fields: string[];
  from_stage: string;
  to_stage: string;
  reason: string;
}

export interface StageTotal {
  key: string;
  label: string;
  outcome: StageOutcome;
  count: number;
  amount: string;
  weighted: string;
}

export interface TaskComment {
  id: string;
  task_id: string;
  text: string;
  by: string;
  at: string;
}

export interface CheckIn {
  id: string;
  stop_id: string;
  latitude: number;
  longitude: number;
  accuracy_m: number;
  at: string;
  by: string;
}

export interface MapPoint {
  account_id: string;
  name: string;
  status: string;
  owner_user_id: string | null;
  latitude: number;
  longitude: number;
  label: string;
}

export const LEAD_SOURCE: Record<string, string> = {
  referral: "Referral",
  event: "Event",
  cold_call: "Cold call",
  website: "Website",
  existing_account: "Existing account",
  marketing: "Marketing",
  other: "Other",
};
export const BUSINESS_TYPE: Record<string, string> = { new: "New business", expansion: "More from an account", renewal: "Renewal", replacement: "Replacing a competitor" };
export const APPROVAL: Record<Approval, string> = { none: "Not submitted", pending: "Waiting for approval", approved: "Approved", rejected: "Rejected" };
export const OUTCOME: Record<StageOutcome, string> = { open: "Open", won: "Won", lost: "Lost" };
export const ACTION: Record<string, string> = { added: "Added", changed: "Changed", moved: "Moved", submitted: "Submitted for approval", approved: "Approved", rejected: "Rejected", reopened: "Opened again" };

export interface OpportunitySearch {
  account_id?: string;
  stage?: string;
  approval?: string;
  open_only?: boolean;
  q?: string;
  limit?: number;
  offset?: number;
}

const query = (params: Record<string, string | number | boolean | undefined>) => {
  const found = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) if (value !== undefined && value !== "" && value !== false) found.set(key, String(value));
  const text = found.toString();
  return text ? `?${text}` : "";
};

export const fetchStages = (tenantId: string) => see("the opportunity stages", () => apiCall<{ stages: Stage[] }>(`${base(tenantId)}/opportunity-stages`)).then((found) => found.stages);

export const saveStages = (tenantId: string, stages: Stage[]) =>
  settings("the opportunity stages", () => apiCall<{ stages: Stage[] }>(`${base(tenantId)}/opportunity-stages`, { method: "PUT", body: { stages } })).then((found) => found.stages);

export const fetchOpportunities = (tenantId: string, search: OpportunitySearch = {}): Promise<Page<Opportunity>> =>
  see("the opportunities", () => apiCall<{ opportunities: Opportunity[]; total: number }>(`${base(tenantId)}/opportunities${query({ ...search })}`)).then((found) => ({
    rows: found.opportunities,
    total: found.total,
  }));

export const fetchOpportunity = (tenantId: string, id: string) => see("this opportunity", () => apiCall<Opportunity>(`${base(tenantId)}/opportunities/${id}`));

export const fetchPipeline =(tenantId: string) => see("the pipeline", () => apiCall<{ stages: StageTotal[] }>(`${base(tenantId)}/opportunities/pipeline`)).then((found) => found.stages);

export const addOpportunity = (tenantId: string, accountId: string, input: OpportunityInput) =>
  change("adding opportunities", () => apiCall<Opportunity>(`${base(tenantId)}/accounts/${accountId}/opportunities`, { method: "POST", body: input }));

export const saveOpportunity = (tenantId: string, id: string, input: OpportunityInput) =>
  change("changing opportunities", () => apiCall<Opportunity>(`${base(tenantId)}/opportunities/${id}`, { method: "PUT", body: input }));

export const moveOpportunity = (tenantId: string, id: string, stage: string, reason: string) =>
  change("moving opportunities", () => apiCall<Opportunity>(`${base(tenantId)}/opportunities/${id}/stage`, { method: "POST", body: { stage, reason } }));

export const submitOpportunity = (tenantId: string, id: string) => change("asking for approval", () => apiCall<Opportunity>(`${base(tenantId)}/opportunities/${id}/submit`, { method: "POST" }));

export const decideOpportunity = (tenantId: string, id: string, ok: boolean, reason: string) =>
  approve("approving opportunities", () => apiCall<Opportunity>(`${base(tenantId)}/opportunities/${id}/decision`, { method: "POST", body: { approve: ok, reason } }));

export const fetchOpportunityHistory = (tenantId: string, id: string) =>
  see("the opportunity's history", () => apiCall<{ changes: OpportunityChange[] }>(`${base(tenantId)}/opportunities/${id}/history`)).then((found) => found.changes);

export const fetchTaskComments = (tenantId: string, accountId: string, taskId: string) =>
  see("the task's comments", () => apiCall<{ comments: TaskComment[] }>(`${base(tenantId)}/accounts/${accountId}/tasks/${taskId}/comments`)).then((found) => found.comments);

export const addTaskComment = (tenantId: string, accountId: string, taskId: string, text: string) =>
  change("commenting on tasks", () => apiCall<TaskComment>(`${base(tenantId)}/accounts/${accountId}/tasks/${taskId}/comments`, { method: "POST", body: { text } }));

export const checkIn = (tenantId: string, planId: string, stopId: string, at: { latitude: number; longitude: number; accuracy_m: number }) =>
  change("checking in at visits", () => apiCall<CheckIn>(`${base(tenantId)}/visit-plans/${planId}/stops/${stopId}/check-in`, { method: "POST", body: at }));

export const fetchCheckIns = (tenantId: string, planId: string) =>
  see("the plan's check-ins", () => apiCall<{ check_ins: CheckIn[] }>(`${base(tenantId)}/visit-plans/${planId}/check-ins`)).then((found) => found.check_ins);

export const placeAccount = (tenantId: string, accountId: string) => change("placing accounts on the map", () => apiCall<unknown>(`${base(tenantId)}/accounts/${accountId}/place`, { method: "POST" }));

export const fetchMap = (tenantId: string, status = "") => see("the accounts map", () => apiCall<{ points: MapPoint[]; not_placed: number }>(`${base(tenantId)}/map${query({ status })}`));

export const noOpportunity: OpportunityInput = {
  name: "",
  owner_user_id: null,
  lead_source: "other",
  business_type: "new",
  probability: null,
  amount: "0",
  expected_close: null,
  next_step: "",
  competitors: [],
  products: [],
};

export function opportunityInput(found: Opportunity): OpportunityInput {
  return {
    name: found.name,
    owner_user_id: found.owner_user_id,
    lead_source: found.lead_source,
    business_type: found.business_type,
    probability: found.probability,
    amount: found.amount,
    expected_close: found.expected_close,
    next_step: found.next_step,
    competitors: found.competitors,
    products: found.products,
  };
}

export const money = (value: string | number) => Number(value).toLocaleString("en-US", { style: "currency", currency: "USD" });
