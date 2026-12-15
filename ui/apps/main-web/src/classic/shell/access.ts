import { useQuery } from "@tanstack/react-query";
import { myAccessApiV1AuthMeAccessGet } from "@connect/api-contracts";

import { useSession } from "../../app/session";
import { useWorkspace } from "../../app/WorkspaceContext";
import type { PermissionLevel } from "../../features/workspace/api";

/**
 * What the classic screens may show the signed-in person.
 *
 * The old product hid menu items and buttons a person had no permission for. The API gives
 * every signed-in person their own access snapshot (`GET /auth/me/access`, D49): every
 * permission they hold at "read" or "write"; a code that is absent is denied. So:
 *
 * - once it has loaded, `can(code)` needs "read" or "write" and `canWrite(code)` needs "write";
 * - until then, or when it cannot be read (offline), `known` is false and everything shows.
 *   shortcut: a control can show for a moment while it loads; hide gated controls while
 *   loading once the classic tests stub `/auth/me/access` by default.
 *
 * Hiding is only for the person: the API still checks every call, and a refused call shows
 * the "no access" words from `lib/access.ts`.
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
  const snapshot = useQuery({
    queryKey: ["classic", "access", tenant.id, userId],
    enabled: Boolean(userId),
    retry: false,
    queryFn: () => myAccessApiV1AuthMeAccessGet(),
    // The API says how often to ask again while the page is in use.
    staleTime: (query) => (query.state.data?.refresh_seconds ?? 30) * 1000,
    refetchInterval: (query) => (query.state.data?.refresh_seconds ?? 30) * 1000,
  });
  return accessFrom(snapshot.data?.permissions ?? null, canManage);
}
