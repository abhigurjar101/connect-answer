/**
 * The production browser session: the BFF host (Ory Hydra + PKCE) holds the tokens
 * server side; the browser only has the BFF's HttpOnly cookie (decision 006, D6).
 *
 *   GET  {bff}/bff/session         200 { authenticated, user_id, tenant_key, expires_at } | 401
 *   GET  {bff}/bff/login?return_to starts sign-in (a browser navigation)
 *   GET  {bff}/bff/organization?code  200 { code, name } | 404: the organization a code names
 *   POST {bff}/bff/hydra/login     the login page answers Hydra's login challenge
 *   POST {bff}/bff/hydra/login/mfa the code step, for people with an authenticator app
 *   POST {bff}/bff/hydra/login/passkey[/options]  sign in with a passkey alone (D40)
 *   POST {bff}/bff/logout          { logout_url }
 *   *    {bff}/bff/api/<path>      the API, with `X-Connect-Bff: 1` on every write
 *
 * `{bff}` is the BFF origin; "" means the app's own origin (production). Nothing here
 * touches browser storage, and no token ever reaches page code.
 */
import type { SessionAdapter } from "./index";

/** The CSRF header the BFF checks on every state-changing request (decision D6). */
export const BFF_CSRF_HEADER = { "x-connect-bff": "1" } as const;

export interface BffSessionSnapshot {
  authenticated: boolean;
  user_id: string;
  tenant_key: string | null;
  expires_at: string;
}

/** An organization people sign in to, named by its code (decision D33). */
export interface BffOrganization {
  code: string;
  name: string;
}

export type HydraLoginResult =
  | { kind: "redirect"; redirectTo: string }
  /** The password was right; a code from the person's authenticator app comes next (D39). */
  | { kind: "mfa"; ticket: string }
  /** The password is right in more than one organization: the person picks one (D41). */
  | { kind: "choose"; organizations: BffOrganization[] }
  | { kind: "error"; status: number; code: string; message: string };

const NETWORK: HydraLoginResult = {
  kind: "error",
  status: 0,
  code: "network",
  message: "We couldn't reach the server. Check your connection and try again.",
};

export interface BffClientOptions {
  /** BFF origin, e.g. `http://localhost:8010`. "" (the default) is the app's own origin. */
  baseUrl?: string;
  fetch?: typeof fetch;
  /** How the browser leaves the page. Defaults to `window.location.assign`. */
  navigate?: (url: string) => void;
}

const GENERIC = "Sign-in did not complete. Try again.";

function trim(value: string | undefined): string {
  return (value ?? "").replace(/\/+$/, "");
}

/** Reads `{ error: { code, message } }`, the BFF's error body. */
async function readError(response: Response): Promise<{ code: string; message: string; body: unknown }> {
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    body = undefined;
  }
  const error = (body as { error?: { code?: unknown; message?: unknown } } | undefined)?.error;
  return {
    code: typeof error?.code === "string" ? error.code : "error",
    message: typeof error?.message === "string" ? error.message : GENERIC,
    body,
  };
}

async function readLoginAnswer(response: Response): Promise<HydraLoginResult> {
  if (response.ok) {
    const body = (await response.json()) as {
      redirect_to?: unknown;
      mfa_required?: unknown;
      mfa_ticket?: unknown;
      choose_organization?: unknown;
      organizations?: unknown;
    };
    if (typeof body.redirect_to === "string") return { kind: "redirect", redirectTo: body.redirect_to };
    if (body.choose_organization === true && Array.isArray(body.organizations)) {
      return { kind: "choose", organizations: body.organizations as BffOrganization[] };
    }
    if (body.mfa_required === true && typeof body.mfa_ticket === "string") {
      return { kind: "mfa", ticket: body.mfa_ticket };
    }
    return { kind: "error", status: response.status, code: "error", message: GENERIC };
  }
  const { code, message } = await readError(response);
  return { kind: "error", status: response.status, code, message };
}

export function createBffClient(options: BffClientOptions = {}) {
  const base = trim(options.baseUrl);
  const doFetch = options.fetch ?? ((...args: Parameters<typeof fetch>) => fetch(...args));
  const navigate = options.navigate ?? ((url: string) => window.location.assign(url));

  return {
    baseUrl: base,

    /** Where the API lives behind the BFF; `/api/v1/x` becomes `/bff/api/x`. */
    rewriteApiPath: (path: string) => path.replace(/^\/api\/v1(?=\/|$)/, "/bff/api"),

    /** The URL that starts sign-in. `returnTo` is a relative path or our own origin's URL. */
    loginUrl: (returnTo: string) => `${base}/bff/login?return_to=${encodeURIComponent(returnTo)}`,

    /** Starts sign-in: the browser goes to the BFF, then Hydra, then back to the login page. */
    startLogin(returnTo: string) {
      navigate(`${base}/bff/login?return_to=${encodeURIComponent(returnTo)}`);
    },

    /** The BFF's session, or null when nobody is signed in. Throws when unreachable. */
    async session(): Promise<BffSessionSnapshot | null> {
      const response = await doFetch(`${base}/bff/session`, {
        credentials: "include",
        headers: { accept: "application/json" },
      });
      if (response.status === 401) return null;
      if (!response.ok) throw new Error(`bff session returned ${response.status}`);
      const body = (await response.json()) as BffSessionSnapshot;
      return body.authenticated ? body : null;
    },

    /**
     * The organization a code names, so the page can show where the person is signing in
     * before they type a password. Null when the code names no open organization.
     */
    async organization(code: string): Promise<BffOrganization | null> {
      const response = await doFetch(`${base}/bff/organization?code=${encodeURIComponent(code.trim())}`, {
        credentials: "include",
        headers: { accept: "application/json" },
      });
      if (response.status === 404 || response.status === 400) return null;
      if (!response.ok) throw new Error(`bff organization returned ${response.status}`);
      return (await response.json()) as BffOrganization;
    },

    /**
     * Answers Hydra's login challenge with the person's email and password. The organization
     * is optional (D41): without it the BFF finds it from the email.
     */
    async submitLogin(input: {
      loginChallenge: string;
      organization?: string;
      email: string;
      password: string;
    }): Promise<HydraLoginResult> {
      let response: Response;
      try {
        response = await doFetch(`${base}/bff/hydra/login`, {
          method: "POST",
          credentials: "include",
          headers: { "content-type": "application/json", accept: "application/json", ...BFF_CSRF_HEADER },
          body: JSON.stringify({
            login_challenge: input.loginChallenge,
            organization: (input.organization ?? "").trim(),
            email: input.email,
            password: input.password,
          }),
        });
      } catch {
        return NETWORK;
      }
      return readLoginAnswer(response);
    },

    /** The code step: a code from the authenticator app, or a recovery code. */
    async submitMfa(input: { loginChallenge: string; ticket: string; code: string }): Promise<HydraLoginResult> {
      let response: Response;
      try {
        response = await doFetch(`${base}/bff/hydra/login/mfa`, {
          method: "POST",
          credentials: "include",
          headers: { "content-type": "application/json", accept: "application/json", ...BFF_CSRF_HEADER },
          body: JSON.stringify({
            login_challenge: input.loginChallenge,
            mfa_ticket: input.ticket,
            code: input.code.trim(),
          }),
        });
      } catch {
        return NETWORK;
      }
      return readLoginAnswer(response);
    },

    /**
     * What the browser needs to sign in with a passkey for this organization (D40), and the
     * ticket that goes back with the answer. Null when the code names no open organization.
     */
    async passkeyOptions(input: {
      loginChallenge: string;
      organization?: string;
    }): Promise<{ options: Record<string, unknown>; ticket: string } | null> {
      const response = await doFetch(`${base}/bff/hydra/login/passkey/options`, {
        method: "POST",
        credentials: "include",
        headers: { "content-type": "application/json", accept: "application/json", ...BFF_CSRF_HEADER },
        body: JSON.stringify({ login_challenge: input.loginChallenge, organization: (input.organization ?? "").trim() }),
      });
      if (response.status === 404) return null;
      if (!response.ok) throw new Error(`bff passkey options returned ${response.status}`);
      const body = (await response.json()) as { options: Record<string, unknown>; passkey_ticket: string };
      return { options: body.options, ticket: body.passkey_ticket };
    },

    /** Signs in with the passkey the device chose. */
    async submitPasskey(input: {
      loginChallenge: string;
      ticket: string;
      credential: Record<string, unknown>;
    }): Promise<HydraLoginResult> {
      let response: Response;
      try {
        response = await doFetch(`${base}/bff/hydra/login/passkey`, {
          method: "POST",
          credentials: "include",
          headers: { "content-type": "application/json", accept: "application/json", ...BFF_CSRF_HEADER },
          body: JSON.stringify({
            login_challenge: input.loginChallenge,
            passkey_ticket: input.ticket,
            credential: input.credential,
          }),
        });
      } catch {
        return NETWORK;
      }
      return readLoginAnswer(response);
    },

    /** Ends the BFF session and sends the browser to the identity provider's logout. */
    async logout(): Promise<void> {
      const response = await doFetch(`${base}/bff/logout`, {
        method: "POST",
        credentials: "include",
        headers: { accept: "application/json", ...BFF_CSRF_HEADER },
      });
      if (!response.ok) throw new Error(`bff logout returned ${response.status}`);
      const body = (await response.json().catch(() => ({}))) as { logout_url?: unknown };
      if (typeof body.logout_url === "string") navigate(body.logout_url);
    },
  };
}

export type BffClient = ReturnType<typeof createBffClient>;

/**
 * The production session adapter. The BFF snapshot carries ids only, so `toSession`
 * turns it into the app's session shape (main-web asks the API for `/auth/me`).
 */
export function createBffSessionAdapter<TSession>(
  client: BffClient,
  toSession: (snapshot: BffSessionSnapshot) => Promise<TSession>,
): SessionAdapter<TSession> {
  return {
    kind: "bff",
    async load() {
      const snapshot = await client.session();
      return snapshot ? toSession(snapshot) : null;
    },
    signOut: () => client.logout(),
  };
}
