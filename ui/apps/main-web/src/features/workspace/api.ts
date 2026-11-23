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
}

export interface Profile extends ProfileInput {
  complete: boolean;
  /** False for a business outside healthcare, which is not asked for a Tax ID or NPI. */
  medical: boolean;
}

export interface BranchInput {
  name: string;
  address: Address;
  phone: string;
  npi: string;
}

export interface Branch extends BranchInput {
  id: string;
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

export const fetchBranches = (tenantId: string) =>
  apiCall<Branch[]>(`${base(tenantId)}/branches`);

export const addBranch = (tenantId: string, body: BranchInput) =>
  apiCall<Branch>(`${base(tenantId)}/branches`, { method: "POST", body });

export const updateBranch = (tenantId: string, branchId: string, body: BranchInput) =>
  apiCall<Branch>(`${base(tenantId)}/branches/${branchId}`, { method: "PUT", body });

export const deleteBranch = (tenantId: string, branchId: string) =>
  apiCall<void>(`${base(tenantId)}/branches/${branchId}`, { method: "DELETE" });

export const fetchPeople = (tenantId: string) => apiCall<People>(`${base(tenantId)}/people`);

export const invitePerson = (tenantId: string, body: { email: string; role: string }) =>
  apiCall<People>(`${base(tenantId)}/invitations`, { method: "POST", body });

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
