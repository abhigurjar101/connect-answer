import { useQuery } from "@tanstack/react-query";

import { useSession } from "../../app/session";
import { useWorkspace } from "../../app/WorkspaceContext";
import { fetchPersonAccess, type PermissionLevel } from "../../features/workspace/api";

/**
 * What the classic screens may show the signed-in person.
 *
 * The old product hid menu items and buttons a person had no permission for. The new API
 * enforces every permission on every call (see `src/lib/access.ts`); what the browser can
 * learn up front is the person's own permission sheet, which the API only gives to people
 * who may read the organization's people. So:
 *
 * - when the sheet is readable, `can(code)` is false for a permission at "deny" and
 *   `canWrite(code)` needs "write";
 * - when it is not (most members), `known` is false and everything shows; a refused call
 *   then shows the "no access" words from `lib/access.ts`.
 */
export interface ClassicAccess {
  known: boolean;
  canManage: boolean;
  can: (code: string) => boolean;
  canWrite: (code: string) => boolean;
  /** True while the sheet is being read (the /app shell waits for it before showing). */
  pending?: boolean;
}

export function accessFrom(levels: Record<string, PermissionLevel> | null, canManage: boolean): ClassicAccess {
  if (!levels) return { known: false, canManage, can: () => true, canWrite: () => true };
  return {
    known: true,
    canManage,
    can: (code) => (levels[code] ?? "deny") !== "deny",
    canWrite: (code) => levels[code] === "write",
  };
}

export function useClassicAccess(): ClassicAccess {
  const { tenant, canManage } = useWorkspace();
  const { session } = useSession();
  const userId = session?.user.id ?? "";
  const sheet = useQuery({
    queryKey: ["classic", "access", tenant.id, userId],
    enabled: Boolean(userId),
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        const access = await fetchPersonAccess(tenant.id, userId);
        const levels: Record<string, PermissionLevel> = {};
        for (const feature of access.features) {
          for (const item of feature.functionalities) levels[item.code] = item.effective;
        }
        return levels;
      } catch {
        // Not allowed to read people (or offline): show everything, the API decides.
        return null;
      }
    },
  });
  return { ...accessFrom(sheet.data ?? null, canManage), pending: sheet.isLoading };
}
