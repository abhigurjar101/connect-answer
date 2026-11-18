/**
 * The mobile session. Same contract as main-web: `/api/v1/auth/login` sets the session
 * cookie, which the native networking layer keeps. No token is read or stored by app
 * code. When the API issues mobile refresh tokens (blueprint 13 §1), keep the refresh
 * material in Expo SecureStore behind this module and nowhere else.
 */
import { ApiError, createApiClient, type ApiClient } from "@connect/api-client";
import { createCookieSessionAdapter, SessionStore } from "@connect/auth-core";
import { signInSchema, type SignInValues } from "@connect/forms/schemas";

import type { MobileConfig } from "./config";

export interface SessionTenant {
  id: string;
  name: string;
  role: string;
  lifecycle_status: string;
}

export interface Session {
  user: { id: string; email: string; full_name: string };
  tenants: SessionTenant[];
}

export function createMobileApi(config: MobileConfig, platform: "ios" | "android"): ApiClient {
  return createApiClient({
    baseUrl: config.apiBaseUrl,
    credentials: "include",
    clientVersion: config.version,
    platform,
  });
}

export function createSessionStore(api: ApiClient): SessionStore<Session> {
  return new SessionStore<Session>(
    createCookieSessionAdapter({
      fetchSession: async () => {
        try {
          return await api.request<Session>("/auth/me");
        } catch (error) {
          if (error instanceof ApiError && error.status === 401) return null;
          throw error;
        }
      },
      signOut: () => api.request<void>("/auth/logout", { method: "POST" }),
    }),
  );
}

export type SignInResult =
  | { ok: true; session: Session }
  | { ok: false; fieldErrors: Partial<Record<keyof SignInValues, string>>; message?: string };

/** Checks the form with the same Zod schema as main-web, then signs in. */
export async function signIn(api: ApiClient, input: SignInValues): Promise<SignInResult> {
  const parsed = signInSchema.safeParse(input);
  if (!parsed.success) {
    const fieldErrors: Partial<Record<keyof SignInValues, string>> = {};
    for (const issue of parsed.error.issues) {
      const field = issue.path[0] as keyof SignInValues;
      fieldErrors[field] ??= issue.message;
    }
    return { ok: false, fieldErrors };
  }
  try {
    const session = await api.request<Session>("/auth/login", { method: "POST", body: parsed.data });
    return { ok: true, session };
  } catch (error) {
    const message = error instanceof ApiError ? error.message : "Sign-in failed. Try again.";
    return { ok: false, fieldErrors: {}, message };
  }
}
