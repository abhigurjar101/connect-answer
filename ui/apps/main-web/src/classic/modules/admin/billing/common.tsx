import { useQuery } from "@tanstack/react-query";

import { fetchPayers, type Payer } from "../../../../features/coverage/api";
import { fetchSchedules, type Schedule } from "../../../../features/billing/api";

/** Pieces the Billing Setup pages share. */

/** Cents as the old grids showed money: 12.50 (no symbol; the header says "($)"). */
export function dollars(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return "";
  return (cents / 100).toFixed(2);
}

/** "12.5" typed in a money box as cents, or null when it is not a number. */
export function centsFrom(text: string): number | null {
  const clean = text.replace(/[$,\s]/g, "");
  if (!clean) return null;
  const value = Number(clean);
  if (!Number.isFinite(value) || value < 0) return null;
  return Math.round(value * 100);
}

/** Every payer of the organization (the API pages them 200 at a time). */
export async function allPayers(tenantId: string, inactive = true): Promise<Payer[]> {
  const rows: Payer[] = [];
  for (let offset = 0; offset < 5000; offset += 200) {
    const page = await fetchPayers(tenantId, { inactive, limit: 200, offset });
    rows.push(...page.rows);
    if (rows.length >= page.total || page.rows.length === 0) break;
  }
  return rows;
}

/** Every fee schedule, active or not. */
export async function allSchedules(tenantId: string): Promise<Schedule[]> {
  const rows: Schedule[] = [];
  for (let offset = 0; offset < 5000; offset += 200) {
    const page = await fetchSchedules(tenantId, { include_inactive: true, limit: 200, offset });
    rows.push(...page.rows);
    if (rows.length >= page.total || page.rows.length === 0) break;
  }
  return rows;
}

export function usePayers(tenantId: string) {
  return useQuery({ queryKey: ["classic", "admin", "payers", tenantId], queryFn: () => allPayers(tenantId) });
}

export function useSchedules(tenantId: string) {
  return useQuery({ queryKey: ["classic", "admin", "schedules", tenantId], queryFn: () => allSchedules(tenantId) });
}

/** A schedule's name as the old dropdowns showed it. */
export function scheduleLabel(schedule: Schedule, payers: Payer[] = []): string {
  if (!schedule.payer_id) return schedule.name;
  const payer = payers.find((item) => item.payer_id === schedule.payer_id);
  return payer ? `${schedule.name} (${payer.name})` : schedule.name;
}
