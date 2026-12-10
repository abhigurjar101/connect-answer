import { guarded } from "../../lib/access";
import { apiCall } from "../../lib/api";

/** An opportunity's and a CRM task's plain stored details (the old forms' extra fields):
 *  the `crm` module's `/details` routes. */

const see = <T>(what: string, call: () => Promise<T>) => guarded("crm.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("crm.change", what, call);
const base = (tenantId: string) => `/tenants/${tenantId}/crm`;

export interface OpportunityDetails {
  facility_type: string;
  description: string;
  /** Units a month the rep aims for. */
  monthly_goal: number;
  /** Units a month the account could send in all. */
  monthly_opportunity: number;
  /** Where the competitors are. */
  locations: string;
  location_notes: string;
}

export const noOpportunityDetails: OpportunityDetails = {
  facility_type: "",
  description: "",
  monthly_goal: 0,
  monthly_opportunity: 0,
  locations: "",
  location_notes: "",
};

export interface TaskDetails {
  task_id: string;
  account_id: string;
  opportunity_id: string | null;
  start_on: string | null;
  description: string;
  updated_at: string | null;
  updated_by: string | null;
}

export interface TaskDetailsInput {
  opportunity_id: string | null;
  start_on: string | null;
  description: string;
}

export const fetchOpportunityDetails = (tenantId: string, id: string) =>
  see("the opportunity's details", () => apiCall<OpportunityDetails>(`${base(tenantId)}/opportunities/${id}/details`));

export const saveOpportunityDetails = (tenantId: string, id: string, details: OpportunityDetails) =>
  change("changing opportunities", () => apiCall<OpportunityDetails>(`${base(tenantId)}/opportunities/${id}/details`, { method: "PUT", body: details }));

export const fetchOpportunityTasks = (tenantId: string, id: string) =>
  see("the opportunity's tasks", () => apiCall<{ task_ids: string[] }>(`${base(tenantId)}/opportunities/${id}/tasks`)).then((found) => found.task_ids);

export const fetchTaskDetails = (tenantId: string, accountId: string, taskId: string) =>
  see("the task's details", () => apiCall<TaskDetails>(`${base(tenantId)}/accounts/${accountId}/tasks/${taskId}/details`));

export const saveTaskDetails = (tenantId: string, accountId: string, taskId: string, details: TaskDetailsInput) =>
  change("changing tasks", () => apiCall<TaskDetails>(`${base(tenantId)}/accounts/${accountId}/tasks/${taskId}/details`, { method: "PUT", body: details }));
