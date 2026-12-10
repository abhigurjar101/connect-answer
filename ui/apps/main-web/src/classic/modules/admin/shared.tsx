import { useQueryClient, type QueryKey } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { messageOf } from "../../../lib/api";
import { useClassicToast } from "../../components";

/**
 * Small pieces every admin setup page uses. Shared classic components live in
 * `src/classic/components`; these are only for the admin module.
 */

/** The old Admin dashboard's address; every setup page sits under it. */
export const ADMIN_BASE = "/classic/admin/adminDashboard";

/** The crumbs the old setup pages showed: Admin Dashboard > page. */
export const ADMIN_CRUMBS = [{ label: "Admin Dashboard", to: ADMIN_BASE }];

/** The open organization's id. */
export function useTenantId(): string {
  return useWorkspace().tenant.id;
}

/**
 * Runs a save or other change: shows the old success toast, refreshes the given queries,
 * and shows the API's words on failure. `busy` is true while a call is running.
 */
export function useAdminAction() {
  const toast = useClassicToast();
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  async function run<T>(
    call: () => Promise<T>,
    success: string,
    options: { refresh?: QueryKey[]; after?: (result: T) => void } = {},
  ): Promise<T | undefined> {
    setBusy(true);
    try {
      const result = await call();
      if (success) toast.success(success);
      for (const key of options.refresh ?? []) await client.invalidateQueries({ queryKey: key });
      options.after?.(result);
      return result;
    } catch (error) {
      toast.error(messageOf(error));
      return undefined;
    } finally {
      setBusy(false);
    }
  }
  return { run, busy };
}

/** The row of buttons above an old grid (Add, Import, ...). */
export function GridButtons({ children }: { children: ReactNode }) {
  return <div className="ca-admin-buttons">{children}</div>;
}

/** Active / Inactive, as the old grids showed a status column. */
export function activeLabel(active: boolean | undefined | null): string {
  return active === false ? "Inactive" : "Active";
}

/** A date or date-time from the API as the old grids showed it (MM/DD/YYYY). */
export function formatDate(value: string | null | undefined): string {
  if (!value) return "";
  const day = value.slice(0, 10);
  const [year, month, date] = day.split("-");
  if (!year || !month || !date) return value;
  return `${month}/${date}/${year}`;
}

/** A date-time as MM/DD/YYYY hh:mm AM/PM in the browser's zone. */
export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "";
  const at = new Date(value);
  if (Number.isNaN(at.getTime())) return value;
  return at.toLocaleString("en-US", {
    month: "2-digit",
    day: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** Turns `snake_case` or `kebab-case` into "Snake case" words for a label. */
export function words(value: string | null | undefined): string {
  if (!value) return "";
  const text = value.replace(/[_-]+/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}
