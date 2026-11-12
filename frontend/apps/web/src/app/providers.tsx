import type { Principal } from "@connect/authentication";
import { DEV_CLIENT, DEV_STAFF } from "@connect/authentication";
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

interface AuthContextValue {
  principal: Principal;
  setPrincipal: (principal: Principal) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AppProviders({ children }: { children: ReactNode }) {
  const [principal, setPrincipal] = useState<Principal>(DEV_STAFF);
  const value = useMemo(() => ({ principal, setPrincipal }), [principal]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) {
    throw new Error("useAuth must be used within AppProviders");
  }
  return value;
}

export function useDevPrincipals(): { staff: Principal; client: Principal } {
  return { staff: DEV_STAFF, client: DEV_CLIENT };
}
