/**
 * Calls to the identity module of the API (`/api/v1/auth/*`).
 *
 * Calls go through the BFF, which holds the tokens; no token is ever held in page code.
 */
import { organizationFromHash } from "./organization";
import {
  meApiV1AuthMeGet,
  type SessionResponse,
  type TenantAccessResponse,
  type UserResponse,
} from "@connect/api-contracts";

import { ApiError, apiCall, messageOf } from "../../lib/api";

export { ApiError, messageOf };
export { staffSignInOffered } from "../../lib/env";

/** Session shapes come from the generated API contract (contracts/openapi.json). */
export type SessionUser = UserResponse;
export type SessionTenant = TenantAccessResponse;
export type Session = SessionResponse;

export interface OrganizationType {
  value: string;
  label: string;
  medical: boolean;
}

export interface RegisterInput {
  organizationName: string;
  organizationType: string;
  fullName: string;
  email: string;
  phone: string;
  password: string;
  acceptTerms: boolean;
  termsVersion: string;
  /** Set when the person follows an invitation from Connect Answer staff. */
  invitationToken?: string;
}

/** The signed-in person, or null when there is no live session. */
export async function fetchSession(): Promise<Session | null> {
  try {
    return await meApiV1AuthMeGet();
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null;
    throw error;
  }
}

export function fetchTermsVersion(): Promise<string> {
  return apiCall<{ version: string }>("/auth/terms").then((terms) => terms.version);
}

export function fetchOrganizationTypes(): Promise<OrganizationType[]> {
  return apiCall<OrganizationType[]>("/tenants/organization-types");
}

export interface OrganizationInvitationPreview {
  email: string;
  organization_name: string;
  organization_type: string;
}

export function previewOrganizationInvitation(token: string): Promise<OrganizationInvitationPreview> {
  return apiCall<OrganizationInvitationPreview>("/auth/organization-invitations/preview", {
    method: "POST",
    body: { token },
  });
}

/**
 * Resolves for any valid form. The API never says whether the email was already
 * registered. `verified` is true only after registering through a staff invitation.
 */
export async function register(input: RegisterInput): Promise<{ verified: boolean }> {
  return apiCall<{ verified: boolean }>("/auth/register", {
    method: "POST",
    body: {
      organization_name: input.organizationName,
      organization_type: input.organizationType,
      full_name: input.fullName,
      email: input.email,
      phone: input.phone,
      password: input.password,
      accept_terms: input.acceptTerms,
      terms_version: input.termsVersion,
      invitation_token: input.invitationToken ?? "",
    },
  });
}

export async function verifyEmail(token: string): Promise<void> {
  await apiCall("/auth/verify-email", { method: "POST", body: { token } });
}

export async function resendVerification(email: string): Promise<void> {
  await apiCall("/auth/resend-verification", { method: "POST", body: { email } });
}

/** Each organization keeps its own accounts (D30), so these name the organization (D33). */
export async function forgotPassword(organization: string, email: string): Promise<void> {
  await apiCall("/auth/forgot-password", { method: "POST", body: { organization, email } });
}

export async function resetPassword(organization: string, token: string, password: string): Promise<void> {
  await apiCall("/auth/reset-password", { method: "POST", body: { organization, token, password } });
}

export interface InvitationPreview {
  organization_name: string;
  email: string;
  role: string;
  needs_account: boolean;
}

export function previewInvitation(organization: string, token: string): Promise<InvitationPreview> {
  return apiCall<InvitationPreview>("/auth/invitations/preview", {
    method: "POST",
    body: { organization, token },
  });
}

export async function acceptInvitation(input: {
  organization: string;
  token: string;
  fullName?: string;
  password?: string;
  acceptTerms?: boolean;
  termsVersion?: string;
}): Promise<void> {
  await apiCall("/auth/invitations/accept", {
    method: "POST",
    body: {
      organization: input.organization,
      token: input.token,
      full_name: input.fullName ?? "",
      password: input.password ?? "",
      accept_terms: input.acceptTerms ?? false,
      terms_version: input.termsVersion ?? "",
    },
  });
}

/**
 * Emailed links carry their token after `#`, so it is never sent to a server.
 * Read it once and take it out of the address bar and the history entry.
 */
export function takeTokenFromHash(name = "token"): string {
  const token = new URLSearchParams(window.location.hash.replace(/^#/, "")).get(name) ?? "";
  if (window.location.hash) {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  return token;
}

/**
 * The token and the organization code an emailed link carries after `#` (`token=...&org=...`),
 * read together because reading takes them out of the address bar.
 */
export function takeLinkFromHash(): { token: string; organization: string } {
  const organization = organizationFromHash(window.location.hash);
  return { token: takeTokenFromHash(), organization };
}
