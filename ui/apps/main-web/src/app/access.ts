import { modulesApiV1TenantsTenantIdModulesGet, myAccessApiV1AuthMeAccessGet } from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";

import { useClassicAccess, type ClassicAccess } from "../classic/shell/access";
import { useSession } from "./session";
import { useWorkspace } from "./WorkspaceContext";

/**
 * What the `/app` menu and home cards may show: the person's permissions and the
 * organization's product modules. Both fail open: when either cannot be read, everything
 * shows and the API decides each call (owner's decision for M3).
 *
 * While either is still being read, nothing gated shows (no flash of entries that then
 * vanish); fail-open applies only once both have answered.
 *
 * Permissions come from `GET /auth/me/access` (G3, D49), read by `useClassicAccess`; this
 * hook watches the same query (same key, so still one call) only to know when it has answered.
 * shortcut: the module list is a second call, because the access snapshot does not carry the
 * organization's modules; drop it once `/auth/me/access` lists them.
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
  const userId = useSession().session?.user.id ?? "";
  // The same query as useClassicAccess (classic/shell/access.ts): shared cache, one request.
  const snapshot = useQuery({
    queryKey: ["classic", "access", tenant.id, userId],
    enabled: Boolean(userId),
    retry: false,
    queryFn: () => myAccessApiV1AuthMeAccessGet(),
    staleTime: (query) => (query.state.data?.refresh_seconds ?? 30) * 1000,
    refetchInterval: (query) => (query.state.data?.refresh_seconds ?? 30) * 1000,
  });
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
  return accessWithModules(base, modules.data ?? null, snapshot.isLoading || modules.isLoading);
}
