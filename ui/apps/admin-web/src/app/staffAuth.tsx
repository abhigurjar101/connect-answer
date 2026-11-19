import { ApiError, createApiClient, type RequestOptions } from "@connect/api-client";
import { hasStaffPermission } from "@connect/permissions";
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

import { env } from "../lib/env";

/**
 * Staff sign-in (the dev adapter until the BFF and Entra staff login land).
 *
 * With `VITE_ENTRA_TENANT_ID`, `VITE_ENTRA_CLIENT_ID`, and `VITE_ENTRA_API_SCOPE` set,
 * staff sign in with Microsoft (authorization code flow with PKCE) and the API gets a
 * bearer token. The library keeps its tokens in session storage, which ends with the tab.
 *
 * Without them, on a developer's own machine only, a local sign-in sends development
 * headers. The API accepts those only when it runs locally with the bypass switched on.
 */

const { tenantId, clientId, apiScope } = env.entra;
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
      postLogoutRedirectUri: `${env.mainUrl}/login`,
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

  // Staff calls carry a bearer (or dev headers), never the client session cookie.
  const client = useMemo(
    () =>
      createApiClient({
        baseUrl: env.apiBaseUrl,
        credentials: "omit",
        clientVersion: env.version,
        platform: "web",
        headers,
      }),
    [headers],
  );

  const call = useCallback<StaffCall>(
    (path, init) => client.request(path, init as RequestOptions),
    [client],
  );

  useEffect(() => {
    if (mode === "none") return undefined;
    let current = true;
    setStatus("loading");
    client
      .request<StaffMe>("/admin/me")
      .then((who) => {
        if (current) {
          setMe(who);
          setStatus("signed_in");
        }
      })
      .catch((error: unknown) => {
        if (!current) return;
        const code = error instanceof ApiError ? error.status : 0;
        setMe(null);
        setStatus(code === 403 ? "not_staff" : code === 401 ? "signed_out" : "unreachable");
      });
    return () => {
      current = false;
    };
  }, [mode, client]);

  const signIn = useCallback(() => {
    if (mode !== "entra") return;
    microsoft.current ??= connectMicrosoft();
    void microsoft.current.then((found) => found.signIn());
  }, [mode]);

  const signOut = useCallback(() => {
    if (mode !== "entra") return;
    microsoft.current ??= connectMicrosoft();
    void microsoft.current.then((found) => found.signOut());
  }, [mode]);

  const value = useMemo<StaffValue>(
    () => ({
      status,
      mode,
      me,
      can: (permission) => hasStaffPermission(me?.permissions, permission),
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
