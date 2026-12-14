import { modulesApiV1TenantsTenantIdModulesGet } from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";

import { useClassicAccess, type ClassicAccess } from "../classic/shell/access";
import { useWorkspace } from "./WorkspaceContext";

/**
 * What the `/app` menu and home cards may show: the person's permissions and the
 * organization's product modules. Both fail open: when either cannot be read, everything
 * shows and the API decides each call (owner's decision for M3).
 *
 * While either is still being read, nothing gated shows (no flash of entries that then
 * vanish); fail-open applies only once both have answered.
 *
 * shortcut: two calls today (the permission sheet and the module list); swap both for
 * `GET /me/access` once G3 publishes it. Only this hook changes.
 */
export interface Access extends ClassicAccess {
  hasModule: (key: string) => boolean;
}

export function accessWithModules(base: ClassicAccess, enabled: string[] | null, pending = false): Access {
  if (pending) return { ...base, pending, can: () => false, canWrite: () => false, hasModule: () => false };
  return { ...base, hasModule: (key) => !enabled || enabled.includes(key) };
}

export function useAccess(): Access {
  const base = useClassicAccess();
  const { tenant } = useWorkspace();
  const modules = useQuery({
    queryKey: ["access", "modules", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        const all = await modulesApiV1TenantsTenantIdModulesGet(tenant.id);
        return all.filter((module) => module.enabled).map((module) => module.key);
      } catch {
        // Not allowed to read setup (most members), or offline: show everything.
        return null;
      }
    },
  });
  return accessWithModules(base, modules.data ?? null, Boolean(base.pending) || modules.isLoading);
}
