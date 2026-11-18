import type { Branch, Invitation, Member, Profile, Section } from "./types";
import type { StaffCall } from "../../app/staffAuth";
import { publicApi } from "../../lib/api";

/** Shapes and calls for the staff portal routes of the API (`/api/v1/admin/*`). */

export interface TenantSummary {
  id: string;
  name: string;
  code: string;
  organization_type_label: string;
  medical: boolean;
  lifecycle_status: string;
  created_at: string;
  approved_at: string | null;
}

export interface TenantList {
  items: TenantSummary[];
  total: number;
  counts: Record<string, number>;
}

export interface AuditEntry {
  id: string;
  occurred_at: string;
  actor_email: string;
  action: string;
  tenant_id: string | null;
  subject: string;
  reason: string;
}

export interface TenantDetail {
  tenant: TenantSummary;
  percent: number;
  sections: Section[];
  profile: Profile;
  branches: Branch[];
  members: Member[];
  invitations: Invitation[];
  history: AuditEntry[];
}

export interface OrganizationInvitation {
  id: string;
  email: string;
  organization_name: string;
  organization_type: string;
  state: string;
  created_at: string;
}

export interface Page<T> {
  items: T[];
  total: number;
}

export interface PageQuery {
  limit: number;
  offset: number;
}

/** Which chip colour a status gets. The label always says the status too. */
export const statusTones: Record<string, string> = {
  pending_verification: "off",
  onboarding: "progress",
  pending_approval: "attention",
  active: "done",
  suspended: "off",
  archived: "off",
};

export const statusLabels: Record<string, string> = {
  pending_verification: "Email not verified",
  onboarding: "In setup",
  pending_approval: "Waiting for approval",
  active: "Active",
  suspended: "Suspended",
  archived: "Archived",
};

export interface StaffActionChoice {
  action: string;
  label: string;
  permission: string;
  from: string[];
  /** Shown above the reason box, so staff know who will read what they type. */
  note: string;
}

export const staffActions: StaffActionChoice[] = [
  {
    action: "approve",
    label: "Approve",
    permission: "tenants.approve",
    from: ["pending_approval"],
    note: "The organization becomes active and its administrators are told by email. Your reason stays in the audit log.",
  },
  {
    action: "return_for_changes",
    label: "Return for changes",
    permission: "tenants.approve",
    from: ["pending_approval"],
    note: "The organization goes back to setup. Your reason is emailed to its administrators, so write it for them.",
  },
  {
    action: "suspend",
    label: "Suspend",
    permission: "tenants.suspend",
    from: ["onboarding", "pending_approval", "active"],
    note: "Its people lose access on their next request and are told it is suspended. Your reason stays in the audit log.",
  },
  {
    action: "reactivate",
    label: "Reactivate",
    permission: "tenants.suspend",
    from: ["suspended"],
    note: "Access is restored. An organization that was never approved goes back to setup.",
  },
  {
    action: "archive",
    label: "Archive",
    permission: "tenants.archive",
    from: ["pending_verification", "onboarding", "pending_approval", "active", "suspended"],
    note: "The organization is closed and its people lose access. No email is sent. It cannot be undone from this screen.",
  },
];

export interface TenantQuery extends PageQuery {
  status: string;
  query: string;
  sort: string;
  direction: "asc" | "desc";
}

export const listTenants = (call: StaffCall, query: TenantQuery) => {
  const params = new URLSearchParams({
    limit: String(query.limit),
    offset: String(query.offset),
    sort: query.sort,
    direction: query.direction,
  });
  if (query.status) params.set("status", query.status);
  if (query.query.trim()) params.set("q", query.query.trim());
  return call<TenantList>(`/admin/tenants?${params.toString()}`);
};

export interface ModuleInfo {
  key: string;
  name: string;
  description: string;
}

export interface TenantModules {
  tenant: TenantSummary;
  enabled: string[];
}

export interface ModuleAccess extends Page<TenantModules> {
  modules: ModuleInfo[];
}

export const listModuleAccess = (call: StaffCall, query: TenantQuery) => {
  const params = new URLSearchParams({
    limit: String(query.limit),
    offset: String(query.offset),
    sort: query.sort,
    direction: query.direction,
  });
  if (query.status) params.set("status", query.status);
  if (query.query.trim()) params.set("q", query.query.trim());
  return call<ModuleAccess>(`/admin/module-access?${params.toString()}`);
};

export const setTenantModule = (
  call: StaffCall,
  tenantId: string,
  module: string,
  enabled: boolean,
  reason: string,
) =>
  call<TenantModules>(`/admin/tenants/${tenantId}/modules/${module}`, {
    method: "PUT",
    body: { enabled, reason },
  });

export interface StaffAlert {
  id: string;
  rule: string;
  rule_label: string;
  severity: string;
  title: string;
  detail: string;
  tenant_id: string | null;
  state: string;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  acknowledged_at: string | null;
  acknowledged_email: string;
}

export interface AlertPage extends Page<StaffAlert> {
  /** Open alerts by severity, whatever the filter. */
  open: Record<string, number>;
}

export const listAlerts = (call: StaffCall, state: string, page: PageQuery) =>
  call<AlertPage>(`/admin/alerts?state=${state}&limit=${page.limit}&offset=${page.offset}`);

export const acknowledgeAlert = (call: StaffCall, id: string) =>
  call<StaffAlert>(`/admin/alerts/${id}/acknowledge`, { method: "POST" });

export interface LabelledItem {
  key: string;
  label: string;
}

export interface RoleInfo {
  key: string;
  label: string;
  description: string;
  /** Keys of what the role may do. */
  grants: string[];
}

export interface RoleCatalog {
  staff_permissions: LabelledItem[];
  staff_roles: RoleInfo[];
  tenant_capabilities: LabelledItem[];
  tenant_roles: RoleInfo[];
}

export interface MemberRole {
  tenant_id: string;
  tenant_name: string;
  tenant_code: string;
  user_id: string;
  full_name: string;
  email: string;
  role: string;
  role_label: string;
  joined_at: string;
}

export const getRoles = (call: StaffCall) => call<RoleCatalog>("/admin/roles");

/** One organization's people (decision D31: one organization's database at a time). */
export const listMembers = (call: StaffCall, tenantId: string, role: string, page: PageQuery) =>
  call<Page<MemberRole>>(
    `/admin/members?tenant_id=${encodeURIComponent(tenantId)}&limit=${page.limit}&offset=${page.offset}${
      role ? `&role=${role}` : ""
    }`,
  );

export interface BillingPlan {
  /** "organization", or "employee" for the monthly price of one AI employee. */
  kind: "organization" | "employee";
  id: string;
  key: string;
  name: string;
  description: string;
  monthly_price_cents: number;
  trial_days: number;
  active: boolean;
}

export interface BillingSubscription {
  plan_id: string;
  plan_name: string;
  status: string;
  monthly_price_cents: number;
  started_at: string;
  trial_ends_at: string | null;
  next_charge_at: string;
  retry_at: string | null;
  failed_attempts: number;
  canceled_at: string | null;
}

export interface BillingCard {
  brand: string;
  last4: string;
  expires: string;
}

export interface BillingAccount {
  tenant_id: string;
  tenant_name: string;
  tenant_code: string;
  lifecycle_status: string;
  subscription: BillingSubscription | null;
  card: BillingCard | null;
}

export interface BillingInvoice {
  id: string;
  tenant_id: string;
  tenant_name: string;
  plan_name: string;
  amount_cents: number;
  period_start: string;
  period_end: string;
  status: string;
  attempts: number;
  failure: string;
  paid_at: string | null;
}

export const formatMoney = (cents: number) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(cents / 100);

export const listBillingPlans = (call: StaffCall) => call<BillingPlan[]>("/admin/billing/plans");

export const updateBillingPlan = (
  call: StaffCall,
  planId: string,
  body: {
    name: string;
    description: string;
    monthly_price_cents: number;
    trial_days: number;
    active: boolean;
    reason: string;
  },
) => call<BillingPlan>(`/admin/billing/plans/${planId}`, { method: "PUT", body });

export const listBillingAccounts = (call: StaffCall, query: string, page: PageQuery) => {
  const params = new URLSearchParams({ limit: String(page.limit), offset: String(page.offset) });
  if (query.trim()) params.set("q", query.trim());
  return call<Page<BillingAccount>>(`/admin/billing/accounts?${params.toString()}`);
};

export const setTenantPlan = (call: StaffCall, tenantId: string, planId: string, reason: string) =>
  call<BillingSubscription>(`/admin/billing/accounts/${tenantId}/plan`, {
    method: "PUT",
    body: { plan_id: planId, reason },
  });

export const cancelSubscription = (call: StaffCall, tenantId: string, reason: string) =>
  call<BillingSubscription>(`/admin/billing/accounts/${tenantId}/cancel`, {
    method: "POST",
    body: { reason },
  });

export const retryCharge = (call: StaffCall, tenantId: string, reason: string) =>
  call<BillingSubscription>(`/admin/billing/accounts/${tenantId}/retry`, {
    method: "POST",
    body: { reason },
  });

export const listInvoices = (call: StaffCall, status: string, page: PageQuery) =>
  call<Page<BillingInvoice>>(
    `/admin/billing/invoices?limit=${page.limit}&offset=${page.offset}${status ? `&status=${status}` : ""}`,
  );

export const settleInvoice = (call: StaffCall, invoiceId: string, paid: boolean, reason: string) =>
  call<BillingInvoice>(`/admin/billing/invoices/${invoiceId}/settle`, {
    method: "POST",
    body: { paid, reason },
  });

export const getTenant = (call: StaffCall, tenantId: string) =>
  call<TenantDetail>(`/admin/tenants/${tenantId}`);

export const actOnTenant = (call: StaffCall, tenantId: string, action: string, reason: string) =>
  call<TenantDetail>(`/admin/tenants/${tenantId}/actions`, {
    method: "POST",
    body: { action, reason },
  });

export const listAudit = (call: StaffCall, page: PageQuery) =>
  call<Page<AuditEntry>>(`/admin/audit?limit=${page.limit}&offset=${page.offset}`);

export const listOrganizationInvitations = (call: StaffCall, page: PageQuery) =>
  call<Page<OrganizationInvitation>>(
    `/admin/organization-invitations?limit=${page.limit}&offset=${page.offset}`,
  );

export const inviteOrganization = (
  call: StaffCall,
  body: { email: string; organization_name: string; organization_type: string; reason: string },
) => call<Page<OrganizationInvitation>>("/admin/organization-invitations", { method: "POST", body });

export const resendOrganizationInvitation = (call: StaffCall, id: string) =>
  call<Page<OrganizationInvitation>>(`/admin/organization-invitations/${id}/resend`, {
    method: "POST",
  });

export const revokeOrganizationInvitation = (call: StaffCall, id: string, reason: string) =>
  call<Page<OrganizationInvitation>>(`/admin/organization-invitations/${id}/revoke`, {
    method: "POST",
    body: { reason },
  });

export function formatWhen(value: string): string {
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export interface OrganizationType {
  value: string;
  label: string;
  medical: boolean;
}

/** The kinds of organization a client can register as. A public list. */
export const fetchOrganizationTypes = () =>
  publicApi.request<OrganizationType[]>("/tenants/organization-types");
