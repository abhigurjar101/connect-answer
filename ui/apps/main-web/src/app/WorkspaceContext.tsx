import { clearTenant } from "@connect/cache-policy";
import { useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

import type { SessionTenant } from "../features/auth/api";
import { useSession } from "./session";

interface WorkspaceValue {
  /** The organization the person is working in. */
  tenant: SessionTenant;
  tenants: SessionTenant[];
  select: (tenantId: string) => void;
  /** Whether the person administers this organization. The API checks this again. */
  canManage: boolean;
}

const WorkspaceContext = createContext<WorkspaceValue | null>(null);

/** Holds which organization is open. A person can belong to more than one. */
export function WorkspaceProvider({
  children,
  fallback,
}: {
  children: ReactNode;
  fallback: ReactNode;
}) {
  const { session } = useSession();
  const queryClient = useQueryClient();
  const tenants = useMemo(() => session?.tenants ?? [], [session]);
  const [selected, setSelected] = useState<string | undefined>();
  const tenant = tenants.find((item) => item.id === selected) ?? tenants[0];

  const value = useMemo(
    () =>
      tenant
        ? {
            tenant,
            tenants,
            select: (tenantId: string) => {
              if (tenantId === tenant.id) return;
              // Switching organization drops everything cached for the old one (13 §1).
              clearTenant(queryClient);
              setSelected(tenantId);
            },
            canManage: tenant.role === "owner" || tenant.role === "admin",
          }
        : null,
    [tenant, tenants, queryClient],
  );
  if (!value) return <>{fallback}</>;
  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>;
}

export function useWorkspace(): WorkspaceValue {
  const value = useContext(WorkspaceContext);
  if (!value) throw new Error("useWorkspace must be used within WorkspaceProvider");
  return value;
}
