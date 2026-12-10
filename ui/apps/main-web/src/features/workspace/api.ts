import { apiCall } from "../../lib/api";

/** Calls to the tenant setup routes of the API (`/api/v1/tenants/{id}/...`). */

export interface Section {
  key: string;
  title: string;
  description: string;
  status: "completed" | "pending" | "skipped" | "coming_soon";
  required: boolean;
  skippable: boolean;
}

export interface Onboarding {
  tenant_id: string;
  name: string;
  code: string;
  organization_type_label: string;
  medical: boolean;
  lifecycle_status: string;
  your_role: string;
  can_manage: boolean;
  percent: number;
  completed: number;
  total: number;
  can_request_go_live: boolean;
  sections: Section[];
}

export interface Address {
  line1: string;
  line2: string;
  city: string;
  state: string;
  postal_code: string;
}

export interface ProfileInput {
  legal_name: string;
  tax_id: string;
  npi: string;
  address: Address;
  go_live_date: string | null;
  /** How to reach the company. Phone and fax come back as 10 digits. */
  phone?: string;
  fax?: string;
  email?: string;
}

export interface Profile extends ProfileInput {
  complete: boolean;
  /** False for a business outside healthcare, which is not asked for a Tax ID or NPI. */
  medical: boolean;
}

/** The billing identity of a branch. Every part is optional. */
export interface BranchBilling {
  ptan: string;
  taxonomy_code: string;
  /** An IANA name such as America/New_York. Empty means the organization's own. */
  time_zone: string;
  /** At most one branch is the default for billing; choosing one clears the other. */
  default_billing: boolean;
}

/** A delivery ticket template a branch prints with: the order form wording of one order
 *  type (empty: the wording for every type). */
export interface TicketTemplate {
  id: string;
  order_type: string;
  active: boolean;
  created_at: string;
  created_by: string | null;
}

/** The old Branch Office page's plainer values. Codes come from `fetchBranchChoices`. */
export interface BranchDetails {
  in_house: boolean;
  /** At most one branch; choosing one clears the other. */
  default_npi: boolean;
  /** At most one branch; choosing one clears the other. */
  default_branch: boolean;
  company: string;
  alias_name: string;
  tax_id_type: string;
  branch_no: string;
  dba: string;
  legacy_reference: string;
  bank_name: string;
  performing_clia: string;
  reporting_clia: string;
  fee_schedule_id: string | null;
  facility_contract_type: string;
  physician_first_name: string;
  physician_last_name: string;
  facility_name_box32: string;
  rendering_npi: string;
  shared_taxonomy_24j: string;
  payment_provider: string;
  notes: string;
  preferred_contact_method: string;
  alternate_phone: string;
  fax: string;
  email: string;
  /** Empty: claims use the billing address. */
  pay_to: Address;
  /** Read only; changed through the ticket template calls. */
  ticket_templates?: TicketTemplate[];
}

export const emptyBranchDetails = (): BranchDetails => ({
  in_house: false,
  default_npi: false,
  default_branch: false,
  company: "",
  alias_name: "",
  tax_id_type: "",
  branch_no: "",
  dba: "",
  legacy_reference: "",
  bank_name: "",
  performing_clia: "",
  reporting_clia: "",
  fee_schedule_id: null,
  facility_contract_type: "",
  physician_first_name: "",
  physician_last_name: "",
  facility_name_box32: "",
  rendering_npi: "",
  shared_taxonomy_24j: "",
  payment_provider: "",
  notes: "",
  preferred_contact_method: "",
  alternate_phone: "",
  fax: "",
  email: "",
  pay_to: { line1: "", line2: "", city: "", state: "", postal_code: "" },
});

export interface BranchInput extends BranchBilling {
  name: string;
  address: Address;
  phone: string;
  npi: string;
  /** Left out keeps the saved tax id; an empty string removes it. */
  tax_id?: string;
  /** Left out keeps the saved details. */
  details?: BranchDetails;
  /** Left out keeps the saved bank account; an empty string removes it. */
  bank_account?: string;
}

export interface Branch extends BranchBilling {
  id: string;
  name: string;
  address: Address;
  phone: string;
  npi: string;
  /** The last four digits of the tax id, or empty. The rest never leaves the server. */
  tax_id_last4: string;
  active: boolean;
  /** The last four digits of the bank account, or empty. */
  bank_account_last4?: string;
  details?: BranchDetails;
}

export interface Choice {
  value: string;
  label: string;
}

export interface BranchChoices {
  tax_id_types: Choice[];
  contact_methods: Choice[];
  contract_types: Choice[];
  payment_providers: Choice[];
}

/** A person's work profile (the old Add and Edit User pages). Codes come from
 *  `fetchStaffProfileChoices`; the ids name a branch, a directory doctor or place, a payer
 *  and inventory locations. */
export interface StaffProfile {
  first_name: string;
  last_name: string;
  phone: string;
  branch_id: string | null;
  time_zone: string;
  non_calendar_legacy_id: string;
  booking_type: string;
  team_type: string;
  user_type: string;
  physician_id: string | null;
  legacy_technician_no: string;
  facility_id: string | null;
  payer_id: string;
  legacy_sales_id: string;
  technician_type: string;
  skill_set: string;
  warehouse_id: string | null;
  vehicle_id: string | null;
  order_group_type: string;
  facility_level_access: boolean;
  notes: string;
}

export const emptyStaffProfile = (): StaffProfile => ({
  first_name: "",
  last_name: "",
  phone: "",
  branch_id: null,
  time_zone: "",
  non_calendar_legacy_id: "",
  booking_type: "",
  team_type: "",
  user_type: "",
  physician_id: null,
  legacy_technician_no: "",
  facility_id: null,
  payer_id: "",
  legacy_sales_id: "",
  technician_type: "",
  skill_set: "",
  warehouse_id: null,
  vehicle_id: null,
  order_group_type: "",
  facility_level_access: false,
  notes: "",
});

export interface StaffProfileChoices {
  user_types: Choice[];
  booking_types: Choice[];
  team_types: Choice[];
  technician_types: Choice[];
  skill_sets: Choice[];
  order_group_types: Choice[];
}

export interface Member {
  user_id: string;
  email: string;
  full_name: string;
  role: string;
  role_label: string;
  is_you: boolean;
}

export interface Invitation {
  id: string;
  email: string;
  role: string;
  role_label: string;
  state: "pending" | "expired" | "accepted" | "revoked";
}

export interface People {
  members: Member[];
  invitations: Invitation[];
}

export const emptyAddress: Address = { line1: "", line2: "", city: "", state: "", postal_code: "" };

const base = (tenantId: string) => `/tenants/${tenantId}`;

export const fetchOnboarding = (tenantId: string) =>
  apiCall<Onboarding>(`${base(tenantId)}/onboarding`);

export const skipSection = (tenantId: string, section: string) =>
  apiCall<Onboarding>(`${base(tenantId)}/onboarding/sections/${section}/skip`, { method: "POST" });

export const requestGoLive = (tenantId: string) =>
  apiCall<Onboarding>(`${base(tenantId)}/go-live-request`, { method: "POST" });

export const fetchProfile = (tenantId: string) => apiCall<Profile>(`${base(tenantId)}/profile`);

export const saveProfile = (tenantId: string, body: ProfileInput) =>
  apiCall<Profile>(`${base(tenantId)}/profile`, { method: "PUT", body });

/** One thing a feature needs, with where to set it up. */
export interface ReadinessItem {
  key: string;
  title: string;
  description: string;
  done: boolean;
  link: string;
}

export interface Readiness {
  feature: "intake" | "orders" | "billing" | "eligibility";
  title: string;
  /** False for a business outside healthcare: nothing is asked of it. */
  applies: boolean;
  ready: boolean;
  missing: ReadinessItem[];
  done: ReadinessItem[];
}

export interface HealthcareSection {
  key: string;
  title: string;
  description: string;
  status: "completed" | "pending";
  count: number;
  link: string;
}

export interface Suggestion {
  step: number;
  key: string;
  title: string;
  description: string;
  link: string;
  done: boolean;
  /** Keys of the earlier steps this one waits for. */
  waiting_for: string[];
}

/** Healthcare Core readiness, beside the checklist. Empty for a business outside healthcare. */
export interface HealthcareSetup {
  applies: boolean;
  sections: HealthcareSection[];
  suggestions: Suggestion[];
  next_step: string | null;
  features: Readiness[];
}

export interface BranchTreeNode {
  id: string;
  name: string;
  active: boolean;
  /** The parent on the day asked for; null for a top branch. */
  parent_branch_id: string | null;
  /** The parent the branch is linked to, whether or not the link applies that day. */
  linked_parent_id: string | null;
  parent_from: string | null;
  parent_until: string | null;
  depth: number;
}

export interface BranchParentInput {
  parent_branch_id: string | null;
  starts_on: string | null;
  ends_on: string | null;
}

export const fetchHealthcareSetup = (tenantId: string) =>
  apiCall<HealthcareSetup>(`${base(tenantId)}/onboarding/healthcare`);

export const fetchReadiness = (tenantId: string, feature: Readiness["feature"]) =>
  apiCall<Readiness>(`${base(tenantId)}/readiness/${feature}`);

export const fetchBranchTree = (tenantId: string, on?: string) =>
  apiCall<BranchTreeNode[]>(
    `${base(tenantId)}/branch-tree${on ? `?on=${encodeURIComponent(on)}` : ""}`,
  );

export const setBranchParent = (tenantId: string, branchId: string, body: BranchParentInput) =>
  apiCall<Branch>(`${base(tenantId)}/branches/${branchId}/parent`, { method: "PUT", body });

export const fetchBranches = (tenantId: string) =>
  apiCall<Branch[]>(`${base(tenantId)}/branches`);

export const addBranch = (tenantId: string, body: BranchInput) =>
  apiCall<Branch>(`${base(tenantId)}/branches`, { method: "POST", body });

export const updateBranch = (tenantId: string, branchId: string, body: BranchInput) =>
  apiCall<Branch>(`${base(tenantId)}/branches/${branchId}`, { method: "PUT", body });

export const setBranchActive = (tenantId: string, branchId: string, active: boolean) =>
  apiCall<Branch>(`${base(tenantId)}/branches/${branchId}/${active ? "reactivate" : "deactivate"}`, {
    method: "POST",
  });

export const deleteBranch = (tenantId: string, branchId: string) =>
  apiCall<void>(`${base(tenantId)}/branches/${branchId}`, { method: "DELETE" });

export const fetchPeople = (tenantId: string) => apiCall<People>(`${base(tenantId)}/people`);

/** `profile` is kept for the person until they accept with this address. */
export const invitePerson = (tenantId: string, body: { email: string; role: string; profile?: StaffProfile }) =>
  apiCall<People>(`${base(tenantId)}/invitations`, { method: "POST", body });

export const fetchBranchChoices = (tenantId: string) =>
  apiCall<BranchChoices>(`${base(tenantId)}/branch-choices`);

export const addTicketTemplate = (tenantId: string, branchId: string, orderType: string) =>
  apiCall<Branch>(`${base(tenantId)}/branches/${branchId}/ticket-templates`, {
    method: "POST",
    body: { order_type: orderType },
  });

export const setTicketTemplateActive = (tenantId: string, branchId: string, templateId: string, active: boolean) =>
  apiCall<Branch>(
    `${base(tenantId)}/branches/${branchId}/ticket-templates/${templateId}/${active ? "reactivate" : "deactivate"}`,
    { method: "POST" },
  );

export const fetchStaffProfileChoices = (tenantId: string) =>
  apiCall<StaffProfileChoices>(`${base(tenantId)}/staff-profile-choices`);

export const fetchMemberProfile = (tenantId: string, userId: string) =>
  apiCall<StaffProfile>(`${base(tenantId)}/members/${userId}/profile`);

export const saveMemberProfile = (tenantId: string, userId: string, body: StaffProfile) =>
  apiCall<StaffProfile>(`${base(tenantId)}/members/${userId}/profile`, { method: "PUT", body });

export const resendInvitation = (tenantId: string, invitationId: string) =>
  apiCall<People>(`${base(tenantId)}/invitations/${invitationId}/resend`, { method: "POST" });

export const revokeInvitation = (tenantId: string, invitationId: string) =>
  apiCall<People>(`${base(tenantId)}/invitations/${invitationId}`, { method: "DELETE" });

export const changeMemberRole = (tenantId: string, userId: string, role: string) =>
  apiCall<People>(`${base(tenantId)}/members/${userId}`, { method: "PUT", body: { role } });

export const removeMember = (tenantId: string, userId: string) =>
  apiCall<People>(`${base(tenantId)}/members/${userId}`, { method: "DELETE" });

/** Deny, read or write. A deny anywhere wins. */
export type PermissionLevel = "deny" | "read" | "write";

export interface FunctionalityAccess {
  code: string;
  name: string;
  from_role: PermissionLevel;
  /** Null when nothing is set on the person: they follow their role. */
  on_person: PermissionLevel | null;
  effective: PermissionLevel;
}

export interface FeatureAccess {
  code: string;
  name: string;
  functionalities: FunctionalityAccess[];
}

export interface PersonAccess {
  user_id: string;
  email: string;
  full_name: string;
  role: string;
  role_label: string;
  /** Why this person's permissions cannot be changed, or "" when they can. */
  locked: string;
  features: FeatureAccess[];
}

const permissions = (tenantId: string, userId: string) =>
  `${base(tenantId)}/members/${userId}/permissions`;

export const fetchPersonAccess = (tenantId: string, userId: string) =>
  apiCall<PersonAccess>(permissions(tenantId, userId));

/** Set a level on the person, or `null` to follow their role again. */
export const setPersonLevel = (
  tenantId: string,
  userId: string,
  code: string,
  level: PermissionLevel | null,
) =>
  level === null
    ? apiCall<PersonAccess>(`${permissions(tenantId, userId)}/${code}`, { method: "DELETE" })
    : apiCall<PersonAccess>(`${permissions(tenantId, userId)}/${code}`, {
        method: "PUT",
        body: { level },
      });

/** The signed-in person's own two-step sign-in (D39). */
export interface MfaStatus {
  authenticator: boolean;
  recovery_codes_left: number;
}

export interface AuthenticatorSetup {
  /** Typed into an app by hand. */
  key: string;
  /** The otpauth:// link the QR code carries. */
  uri: string;
}

export const fetchMfa = () => apiCall<MfaStatus>("/auth/mfa");

export const startAuthenticator = () =>
  apiCall<AuthenticatorSetup>("/auth/mfa/authenticator", { method: "POST" });

export const confirmAuthenticator = (code: string) =>
  apiCall<{ recovery_codes: string[] }>("/auth/mfa/authenticator/confirm", {
    method: "POST",
    body: { code },
  });

export const replaceRecoveryCodes = (code: string) =>
  apiCall<{ recovery_codes: string[] }>("/auth/mfa/recovery-codes", { method: "POST", body: { code } });

export const turnOffAuthenticator = (code: string) =>
  apiCall<MfaStatus>("/auth/mfa/authenticator/off", { method: "POST", body: { code } });

/** The signed-in person's passkeys (D40). */
export interface PasskeyItem {
  id: string;
  name: string;
  /** Kept in a password manager or phone account, so it survives a lost device. */
  synced: boolean;
  created_at: string;
  last_used_at: string | null;
}

export const fetchPasskeys = () => apiCall<{ passkeys: PasskeyItem[] }>("/auth/passkeys");

export const passkeyCreationOptions = () =>
  apiCall<{ options: Record<string, unknown> }>("/auth/passkeys/options", { method: "POST" });

export const addPasskey = (input: { name: string; credential: Record<string, unknown>; code: string }) =>
  apiCall<PasskeyItem>("/auth/passkeys", { method: "POST", body: input });

export const removePasskey = (id: string) =>
  apiCall<void>(`/auth/passkeys/${encodeURIComponent(id)}`, { method: "DELETE" });

export interface CardForm {
  enabled: boolean;
  public_key: string;
  url: string;
}

export interface Billing {
  subscription: {
    plan_name: string;
    status: string;
    monthly_price_cents: number;
    next_charge_at: string;
    retry_at: string | null;
  } | null;
  card: { brand: string; last4: string; expires: string } | null;
  invoices: {
    id: string;
    plan_name: string;
    amount_cents: number;
    period_start: string;
    period_end: string;
    status: string;
    failure: string;
  }[];
  card_form: CardForm;
}

export const fetchBilling = (tenantId: string) => apiCall<Billing>(`${base(tenantId)}/billing`);

/** `token` comes from FluidPay's card form. The card number is never sent to our API. */
export const saveBillingCard = (tenantId: string, token: string) =>
  apiCall<Billing>(`${base(tenantId)}/billing/card`, { method: "PUT", body: { token } });

// ---- people administration: accounts, activity, teams, sign-in settings ----------------

/** A person's account state beside their membership: whether they can sign in. */
export interface Account {
  user_id: string;
  status: "active" | "deactivated";
  deactivated_at: string | null;
  /** Too many wrong passwords or codes: an administrator can unlock it early. */
  locked: boolean;
  /** They have an authenticator app or a passkey. */
  two_step: boolean;
  verified: boolean;
  last_signed_in_at: string | null;
  /** When the account was made. */
  created_at?: string | null;
}

export const fetchAccounts = (tenantId: string) => apiCall<Account[]>(`${base(tenantId)}/accounts`);

export const setAccountActive = (tenantId: string, userId: string, active: boolean) =>
  apiCall<Account>(`${base(tenantId)}/accounts/${userId}/${active ? "reactivate" : "deactivate"}`, {
    method: "POST",
  });

export const unlockAccount = (tenantId: string, userId: string) =>
  apiCall<Account>(`${base(tenantId)}/accounts/${userId}/unlock`, { method: "POST" });

/** Emails the person a one-hour link to choose a new password themselves. */
export const sendResetLink = (tenantId: string, userId: string) =>
  apiCall<void>(`${base(tenantId)}/accounts/${userId}/reset-link`, { method: "POST" });

export interface ActivityEntry {
  at: string;
  kind: "sign_in" | "change";
  label: string;
  by_user_id: string | null;
  by_name: string;
  by_staff: boolean;
}

export const fetchActivity = (tenantId: string, userId: string) =>
  apiCall<ActivityEntry[]>(`${base(tenantId)}/accounts/${userId}/activity?limit=200`);

export interface TeamPerson {
  user_id: string;
  full_name: string;
  email: string;
  active: boolean;
}

export interface Team {
  id: string;
  name: string;
  description: string;
  active: boolean;
  manager: TeamPerson | null;
  members: TeamPerson[];
  created_at: string;
  updated_at: string;
  /** Who made the team, from the audit log; null when it was not recorded. */
  created_by?: string | null;
  /** Their name, "Connect Answer staff" for staff, or empty. */
  created_by_name?: string;
}

export interface TeamInput {
  name: string;
  description: string;
  manager_user_id: string | null;
}

/** An active team by name, for giving work to a team. `mine`: the caller is in it. */
export interface TeamChoice {
  id: string;
  name: string;
  mine: boolean;
}

export const fetchTeams = (tenantId: string) => apiCall<Team[]>(`${base(tenantId)}/teams`);

export const fetchTeam = (tenantId: string, teamId: string) =>
  apiCall<Team>(`${base(tenantId)}/teams/${teamId}`);

export const addTeam = (tenantId: string, body: TeamInput) =>
  apiCall<Team>(`${base(tenantId)}/teams`, { method: "POST", body });

export const saveTeam = (tenantId: string, teamId: string, body: TeamInput) =>
  apiCall<Team>(`${base(tenantId)}/teams/${teamId}`, { method: "PUT", body });

export const setTeamActive = (tenantId: string, teamId: string, active: boolean) =>
  apiCall<Team>(`${base(tenantId)}/teams/${teamId}/${active ? "reactivate" : "deactivate"}`, {
    method: "POST",
  });

export const addTeamMember = (tenantId: string, teamId: string, userId: string) =>
  apiCall<Team>(`${base(tenantId)}/teams/${teamId}/members/${userId}`, { method: "PUT" });

export const removeTeamMember = (tenantId: string, teamId: string, userId: string) =>
  apiCall<Team>(`${base(tenantId)}/teams/${teamId}/members/${userId}`, { method: "DELETE" });

export const fetchTeamChoices = (tenantId: string) =>
  apiCall<TeamChoice[]>(`${base(tenantId)}/team-choices`);

export interface SignInSettings {
  require_two_step: boolean;
  /** null follows the platform (`platform_session_hours`). */
  session_hours: number | null;
  /** null follows the platform (`platform_lockout_failures`). */
  lockout_failures: number | null;
  platform_session_hours: number;
  platform_lockout_failures: number;
  lockout_minutes: number;
  session_hour_choices: number[];
  /** null: passwords never expire (the default). */
  password_max_days: number | null;
  password_day_choices: number[];
  updated_at: string | null;
}

export interface SignInSettingsInput {
  require_two_step: boolean;
  session_hours: number | null;
  lockout_failures: number | null;
  password_max_days?: number | null;
}

export const fetchSignInSettings = (tenantId: string) =>
  apiCall<SignInSettings>(`${base(tenantId)}/sign-in-settings`);

export const saveSignInSettings = (tenantId: string, body: SignInSettingsInput) =>
  apiCall<SignInSettings>(`${base(tenantId)}/sign-in-settings`, { method: "PUT", body });

// ---- roles ------------------------------------------------------------------------------

export interface Role {
  code: string;
  name: string;
  description: string;
  built_in: boolean;
  /** The role it was copied from, for a custom role. */
  based_on: string | null;
  holders: number;
  updated_at: string | null;
}

export interface RoleLevel {
  code: string;
  name: string;
  level: PermissionLevel;
  /** Why this level cannot be changed, or "" when it can. */
  fixed: string;
}

export interface RoleAccess {
  role: Role;
  /** Why the role cannot be changed (a built-in role), or "" when it can. */
  locked: string;
  features: { code: string; name: string; functionalities: RoleLevel[] }[];
}

export const fetchRoles = (tenantId: string) => apiCall<Role[]>(`${base(tenantId)}/roles`);

export const fetchRole = (tenantId: string, code: string) =>
  apiCall<RoleAccess>(`${base(tenantId)}/roles/${encodeURIComponent(code)}`);

export const copyRole = (
  tenantId: string,
  body: { from_role: string; name: string; description: string },
) => apiCall<RoleAccess>(`${base(tenantId)}/roles`, { method: "POST", body });

export const saveRole = (tenantId: string, code: string, body: { name: string; description: string }) =>
  apiCall<RoleAccess>(`${base(tenantId)}/roles/${encodeURIComponent(code)}`, { method: "PUT", body });

export const setRoleLevel = (
  tenantId: string,
  code: string,
  functionality: string,
  level: PermissionLevel,
) =>
  apiCall<RoleAccess>(
    `${base(tenantId)}/roles/${encodeURIComponent(code)}/permissions/${encodeURIComponent(functionality)}`,
    { method: "PUT", body: { level } },
  );

export const deleteRole = (tenantId: string, code: string) =>
  apiCall<void>(`${base(tenantId)}/roles/${encodeURIComponent(code)}`, { method: "DELETE" });

// ---- inviting from a spreadsheet ----------------------------------------------------------

export interface BulkInviteResult {
  email: string;
  role: string;
  outcome: "invited" | "skipped" | "failed";
  message: string;
}

export const inviteMany = (tenantId: string, rows: { email: string; role: string }[]) =>
  apiCall<{ results: BulkInviteResult[]; people: People }>(`${base(tenantId)}/invitations/bulk`, {
    method: "POST",
    body: { rows },
  });
