/**
 * Calls to the identity module of the API (`/api/v1/auth/*`).
 *
 * The session lives in an HttpOnly cookie the API sets, so every call sends
 * credentials and no token is ever held in page code.
 */

const apiBase = (import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000").replace(/\/+$/, "");

export class AuthApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "AuthApiError";
    this.status = status;
    this.code = code;
  }
}

export interface SessionUser {
  id: string;
  email: string;
  full_name: string;
}

export interface SessionTenant {
  id: string;
  name: string;
  slug: string;
  role: string;
  code: string;
  lifecycle_status: string;
}

export interface Session {
  user: SessionUser;
  tenants: SessionTenant[];
}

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

const UNREACHABLE = "We couldn't reach the server. Check your connection and try again.";
const GENERIC = "That didn't work. Try again in a moment.";

async function failure(response: Response): Promise<AuthApiError> {
  let code = "error";
  let message = GENERIC;
  try {
    const body: unknown = await response.json();
    const error = (body as { error?: { code?: unknown; message?: unknown } } | null)?.error;
    if (error && typeof error.message === "string") {
      message = error.message;
      if (typeof error.code === "string") code = error.code;
    }
  } catch {
    // Not JSON: keep the generic message.
  }
  return new AuthApiError(response.status, code, message);
}

/** One JSON call to the API with the session cookie. Throws `AuthApiError` on any failure. */
export async function apiCall<T>(
  path: string,
  init: { method?: string; body?: unknown } = {},
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${apiBase}/api/v1${path}`, {
      method: init.method ?? "GET",
      credentials: "include",
      headers: init.body === undefined ? undefined : { "content-type": "application/json" },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    });
  } catch {
    throw new AuthApiError(0, "network", UNREACHABLE);
  }
  if (!response.ok) throw await failure(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** The signed-in person, or null when there is no live session. */
export async function fetchSession(): Promise<Session | null> {
  try {
    return await apiCall<Session>("/auth/me");
  } catch (error) {
    if (error instanceof AuthApiError && error.status === 401) return null;
    throw error;
  }
}

export function signIn(input: { email: string; password: string }): Promise<Session> {
  return apiCall<Session>("/auth/login", { method: "POST", body: input });
}

export function signOut(): Promise<void> {
  return apiCall<void>("/auth/logout", { method: "POST" });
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

export async function forgotPassword(email: string): Promise<void> {
  await apiCall("/auth/forgot-password", { method: "POST", body: { email } });
}

export async function resetPassword(token: string, password: string): Promise<void> {
  await apiCall("/auth/reset-password", { method: "POST", body: { token, password } });
}

export interface InvitationPreview {
  organization_name: string;
  email: string;
  role: string;
  needs_account: boolean;
}

export function previewInvitation(token: string): Promise<InvitationPreview> {
  return apiCall<InvitationPreview>("/auth/invitations/preview", { method: "POST", body: { token } });
}

export async function acceptInvitation(input: {
  token: string;
  fullName?: string;
  password?: string;
  acceptTerms?: boolean;
  termsVersion?: string;
}): Promise<void> {
  await apiCall("/auth/invitations/accept", {
    method: "POST",
    body: {
      token: input.token,
      full_name: input.fullName ?? "",
      password: input.password ?? "",
      accept_terms: input.acceptTerms ?? false,
      terms_version: input.termsVersion ?? "",
    },
  });
}

/** A message to show the person. The API writes short lower-case phrases; tidy them. */
export function messageOf(error: unknown): string {
  if (!(error instanceof AuthApiError) || !error.message) return GENERIC;
  const text = error.message.charAt(0).toUpperCase() + error.message.slice(1);
  return /[.!?]$/.test(text) ? text : `${text}.`;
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

/** Whether to offer staff the Microsoft sign-in link. Staff sign in on `/admin`. */
export function staffSignInOffered(): boolean {
  return Boolean(import.meta.env.VITE_ENTRA_TENANT_ID && import.meta.env.VITE_ENTRA_CLIENT_ID);
}
