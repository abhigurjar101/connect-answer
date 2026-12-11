import { apiCall } from "../../lib/api";
import type { CardForm } from "../workspace/api";

/** Calls to the AI employee routes of the API (`/api/v1/tenants/{id}/ai-employees`). */

export interface Employee {
  key: string;
  name: string;
  role: string;
  summary: string;
  points: string[];
  notice: string;
  available: boolean;
  /** True when Connect Answer switches it on for you. No price, no hire, no cancel here. */
  by_admin: boolean;
  /** Null when it has no price yet and so cannot be hired. */
  monthly_price_cents: number | null;
  /** Days of free trial a first hire gets. 0 means the first month is charged at once. */
  trial_days: number;
  can_hire: boolean;
  hired: boolean;
  status: "" | "trialing" | "active" | "past_due" | "canceled";
  next_charge_at: string | null;
}

export interface Team {
  setup_complete: boolean;
  can_manage: boolean;
  /** True when this person hires AI employees at no charge. */
  complimentary: boolean;
  employees: Employee[];
  card: { brand: string; last4: string; expires: string } | null;
  card_form: CardForm;
}

export interface HireOutcome {
  hired: boolean;
  message: string;
  team: Team;
}

const base = (tenantId: string) => `/tenants/${tenantId}/ai-employees`;

export const fetchTeam = (tenantId: string) => apiCall<Team>(base(tenantId));

export const hireEmployee = (tenantId: string, key: string) =>
  apiCall<HireOutcome>(`${base(tenantId)}/${key}/hire`, { method: "POST" });

export const cancelEmployee = (tenantId: string, key: string) =>
  apiCall<Team>(`${base(tenantId)}/${key}/cancel`, { method: "POST" });
