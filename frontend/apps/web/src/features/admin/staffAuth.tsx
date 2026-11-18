import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { AuthApiError } from "../auth/api";

/**
 * Staff sign-in.
 *
 * With `VITE_ENTRA_TENANT_ID`, `VITE_ENTRA_CLIENT_ID`, and `VITE_ENTRA_API_SCOPE` set,
 * staff sign in with Microsoft (authorization code flow with PKCE) and the API gets a
 * bearer token. The library keeps its tokens in session storage, which ends with the tab.
 *
 * Without them, on a developer's own machine only, a local sign-in sends development
 * headers. The API accepts those only when it runs locally with the bypass switched on.
 */

const apiBase = (import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000").replace(/\/+$/, "");
const tenantId = import.meta.env.VITE_ENTRA_TENANT_ID ?? "";
const clientId = import.meta.env.VITE_ENTRA_CLIENT_ID ?? "";
const apiScope = import.meta.env.VITE_ENTRA_API_SCOPE ?? "";
const entraConfigured = Boolean(tenantId && clientId && apiScope);
const onDeveloperMachine = ["localhost", "127.0.0.1"].includes(window.location.hostname);

export const LOCAL_ROLES = ["Staff.SuperAdmin", "Staff.Admin", "Staff.Support"] as const;
const LOCAL_STAFF_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const LOCAL_STAFF_EMAIL = "staff@example.test";

export interface StaffMe {
  email: string;
  roles: string[];
  permissions: string[];
}

export type StaffStatus =
  | "loading"
  | "signed_out"
  | "signed_in"
  | "not_staff"
  | "unconfigured"
  | "unreachable";

export type StaffCall = <T>(path: string, init?: { method?: string; body?: unknown }) => Promise<T>;

interface StaffValue {
  status: StaffStatus;
  mode: "entra" | "local" | "none";
  me: StaffMe | null;
  can: (permission: string) => boolean;
  call: StaffCall;
  signIn: () => void;
  signOut: () => void;
  localRole: string;
  setLocalRole: (role: string) => void;
}

const StaffContext = createContext<StaffValue | null>(null);

interface Microsoft {
  token: () => Promise<string | null>;
  signIn: () => Promise<void>;
  signOut: () => Promise<void>;
}

/** Loaded only on the staff pages, and only when Entra is configured. */
async function connectMicrosoft(): Promise<Microsoft> {
  const { PublicClientApplication, InteractionRequiredAuthError } = await import(
    "@azure/msal-browser"
  );
  const app = new PublicClientApplication({
    auth: {
      clientId,
      authority: `https://login.microsoftonline.com/${tenantId}`,
      redirectUri: `${window.location.origin}/admin`,
      postLogoutRedirectUri: `${window.location.origin}/login`,
    },
    cache: { cacheLocation: "sessionStorage" },
  });
  await app.initialize();
  const returned = await app.handleRedirectPromise();
  const account = () => returned?.account ?? app.getAllAccounts()[0] ?? null;
  const scopes = [apiScope];
  return {
    token: async () => {
      const current = account();
      if (!current) return null;
      try {
        return (await app.acquireTokenSilent({ scopes, account: current })).accessToken;
      } catch (error) {
        if (error instanceof InteractionRequiredAuthError) {
          await app.acquireTokenRedirect({ scopes, account: current });
        }
        return null;
      }
    },
    signIn: () => app.loginRedirect({ scopes }),
    signOut: () => app.logoutRedirect({ account: account() }),
  };
}

async function request<T>(
  path: string,
  headers: Record<string, string>,
  init: { method?: string; body?: unknown } = {},
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${apiBase}/api/v1${path}`, {
      method: init.method ?? "GET",
      headers:
        init.body === undefined ? headers : { ...headers, "content-type": "application/json" },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    });
  } catch {
    throw new AuthApiError(0, "network", "We couldn't reach the server. Try again.");
  }
  if (!response.ok) {
    let code = "error";
    let message = "That didn't work. Try again in a moment.";
    try {
      const body = (await response.json()) as { error?: { code?: string; message?: string } };
      if (body.error?.message) {
        message = body.error.message;
        code = body.error.code ?? code;
      }
    } catch {
      // Not JSON: keep the generic message.
    }
    throw new AuthApiError(response.status, code, message);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export function StaffProvider({ children }: { children: ReactNode }) {
  const mode: StaffValue["mode"] = entraConfigured ? "entra" : onDeveloperMachine ? "local" : "none";
  const [status, setStatus] = useState<StaffStatus>(mode === "none" ? "unconfigured" : "loading");
  const [me, setMe] = useState<StaffMe | null>(null);
  const [localRole, setLocalRole] = useState<string>(LOCAL_ROLES[0]);
  const microsoft = useRef<Promise<Microsoft> | null>(null);

  const headers = useCallback(async (): Promise<Record<string, string> | null> => {
    if (mode === "entra") {
      microsoft.current ??= connectMicrosoft();
      const token = await (await microsoft.current).token();
      return token ? { authorization: `Bearer ${token}` } : null;
    }
    return {
      "x-connect-dev-kind": "staff",
      "x-connect-dev-user-id": LOCAL_STAFF_ID,
      "x-connect-dev-email": LOCAL_STAFF_EMAIL,
      "x-connect-dev-roles": `Staff,${localRole}`,
    };
  }, [mode, localRole]);

  const call = useCallback<StaffCall>(
    async (path, init) => {
      const found = await headers();
      if (!found) throw new AuthApiError(401, "unauthorized", "Sign in to continue.");
      return request(path, found, init);
    },
    [headers],
  );

  useEffect(() => {
    if (mode === "none") return undefined;
    let current = true;
    setStatus("loading");
    headers()
      .then(async (found) => {
        if (!found) {
          if (current) setStatus("signed_out");
          return;
        }
        const who = await request<StaffMe>("/admin/me", found);
        if (current) {
          setMe(who);
          setStatus("signed_in");
        }
      })
      .catch((error: unknown) => {
        if (!current) return;
        const code = error instanceof AuthApiError ? error.status : 0;
        setMe(null);
        setStatus(code === 403 ? "not_staff" : code === 401 ? "signed_out" : "unreachable");
      });
    return () => {
      current = false;
    };
  }, [mode, headers]);

  const signIn = useCallback(() => {
    if (mode !== "entra") return;
    microsoft.current ??= connectMicrosoft();
    void microsoft.current.then((client) => client.signIn());
  }, [mode]);

  const signOut = useCallback(() => {
    if (mode !== "entra") return;
    microsoft.current ??= connectMicrosoft();
    void microsoft.current.then((client) => client.signOut());
  }, [mode]);

  const value = useMemo<StaffValue>(
    () => ({
      status,
      mode,
      me,
      can: (permission) => me?.permissions.includes(permission) ?? false,
      call,
      signIn,
      signOut,
      localRole,
      setLocalRole,
    }),
    [status, mode, me, call, signIn, signOut, localRole],
  );
  return <StaffContext.Provider value={value}>{children}</StaffContext.Provider>;
}

export function useStaff(): StaffValue {
  const value = useContext(StaffContext);
  if (!value) throw new Error("useStaff must be used within StaffProvider");
  return value;
}
