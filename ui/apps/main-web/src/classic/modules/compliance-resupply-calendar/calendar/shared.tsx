import { getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet, type ReferenceList } from "@connect/api-contracts";
import { useQueries, useQuery } from "@tanstack/react-query";
import { ChevronDown } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { NavLink } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContact, nameOf } from "../../../../features/contacts/api";
import { fetchLocations, type Location } from "../../../../features/inventory/api";
import { fetchOrder, type Order } from "../../../../features/orders/api";
import { fetchResources, fetchTypes, type Resource } from "../../../../features/scheduling/api";
import { fetchBranches, type Branch } from "../../../../features/workspace/api";
import { useClassicHeader, type HeaderOverride } from "../../../shell/PageHeader";
import "./calendar.css";

/**
 * Pieces every Calendar screen shares: the Appointment / Route Planning / Map tab strip,
 * the breadcrumb, the old multi-select, look-ups (resources, appointment types, branches,
 * warehouses, the reason lists, patient names, orders) and date helpers.
 */

export const CALENDAR_ROOT = "/classic/calendar";
const DASHBOARD = "/classic/dashboard/user";

/** The old Calendar's tab labels (`CalendarConstant`). */
export const TAB = { appointment: "Appointment", routing: "Route Planning", map: "Map" } as const;

/** Links to the classic patient and order pages (built by the patients-orders builder). */
export const patientPath = (contactId: string) => `/classic/dashboard/user/patientManagement/${contactId}`;
export const orderPath = (orderId: string) => `/classic/dashboard/user/orders/${orderId}`;
export const appointmentPath = (appointmentId: string) => `${CALENDAR_ROOT}/appointment/${appointmentId}`;

/** The tab strip across the top of the old Calendar page. */
export function CalendarTabs() {
  const links = [
    { to: `${CALENDAR_ROOT}/appointment`, label: TAB.appointment, end: true },
    { to: `${CALENDAR_ROOT}/routingTab`, label: TAB.routing, end: false },
    { to: `${CALENDAR_ROOT}/mapTab`, label: TAB.map, end: false },
  ];
  return (
    <nav className="cc-tabs cc-cal-tabs" aria-label="Calendar">
      {links.map((link) => (
        <NavLink key={link.to} to={link.to} end={link.end} className="cc-tab">
          {link.label}
        </NavLink>
      ))}
    </nav>
  );
}

/** Sets the breadcrumb (Dashboard > Calendar > tab) and the title bar buttons. */
export function useCalendarHeader(tab: string, actions?: ReactNode, title?: string) {
  const value = useMemo<HeaderOverride>(
    () => ({
      title,
      actions,
      crumbs: [
        { label: "Dashboard", to: DASHBOARD },
        { label: "Calendar", to: `${CALENDAR_ROOT}/appointment` },
        { label: tab },
      ],
    }),
    [tab, actions, title],
  );
  useClassicHeader(value);
}

// ---- look-ups ------------------------------------------------------------------------

export function useResources(): Resource[] {
  const { tenant } = useWorkspace();
  const found = useQuery({
    queryKey: ["classic", "calendar", "resources", tenant.id],
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchResources(tenant.id, { limit: 200 }).then((page) => page.rows),
  });
  return found.data ?? [];
}

/** People and vehicles that can drive a route (the old "technicians"). */
export function useTechnicians(): Resource[] {
  return useResources().filter((item) => item.active && (item.kind === "person" || item.kind === "vehicle"));
}

export function useTypes() {
  const { tenant } = useWorkspace();
  const found = useQuery({
    queryKey: ["classic", "calendar", "types", tenant.id],
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchTypes(tenant.id),
  });
  return found.data ?? [];
}

/** The organization's branches, or none when the person may not list them. */
export function useBranchList(): Branch[] {
  const { tenant } = useWorkspace();
  const found = useQuery({
    queryKey: ["classic", "calendar", "branches", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchBranches(tenant.id).catch(() => [] as Branch[]),
  });
  return found.data ?? [];
}

/** The organization's warehouses (inventory's stock locations of the kind warehouse), or
 *  none when the person may not see inventory. */
export function useWarehouses(): Location[] {
  const { tenant } = useWorkspace();
  const found = useQuery({
    queryKey: ["classic", "calendar", "warehouses", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchLocations(tenant.id).catch(() => [] as Location[]),
  });
  return (found.data ?? []).filter((item) => item.kind === "warehouse" && item.active);
}

/** The branches of the chosen warehouses; null when the choice does not narrow by branch
 *  (nothing chosen, or a chosen warehouse belongs to no branch). */
export function warehouseBranches(warehouses: Location[], chosen: string[]): Set<string> | null {
  if (!chosen.length) return null;
  const picked = warehouses.filter((item) => chosen.includes(item.id));
  if (!picked.length || picked.some((item) => !item.branch_id)) return null;
  return new Set(picked.map((item) => item.branch_id!));
}

/** The active values of a list of values (the reference module's), as select options. */
export function useListOptions(owner: string, key: string): { value: string; label: string }[] {
  const { tenant } = useWorkspace();
  const found = useQuery({
    queryKey: ["classic", "calendar", "lists", tenant.id, owner],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenant.id, { owner }).then((answer) => answer.lists).catch(() => [] as ReferenceList[]),
  });
  return (
    found.data
      ?.find((item) => item.key === key)
      ?.options.filter((option) => option.active !== false)
      .map((option) => ({ value: option.code, label: option.label })) ?? []
  );
}

/** "Reason: note", the way a chosen reason is kept at the front of the words. */
export const withReason = (reason: string, note: string) => [reason, note.trim()].filter(Boolean).join(": ");

const unique = (ids: (string | null | undefined)[]) =>
  [...new Set(ids.filter((id): id is string => Boolean(id)))].sort();

/** Patient names for the contacts on screen. A contact the person may not see stays unnamed. */
export function usePatientNames(ids: (string | null | undefined)[]): Map<string, string> {
  const { tenant } = useWorkspace();
  const wanted = unique(ids);
  const found = useQueries({
    queries: wanted.map((id) => ({
      queryKey: ["classic", "calendar", "contact", tenant.id, id],
      staleTime: 5 * 60_000,
      retry: false,
      queryFn: () => fetchContact(tenant.id, id).catch(() => null),
    })),
  });
  const names = new Map<string, string>();
  found.forEach((result, index) => {
    if (result.data) names.set(wanted[index]!, nameOf(result.data));
  });
  return names;
}

/** The orders the appointments on screen belong to (number, type, status). */
export function useOrdersById(ids: (string | null | undefined)[]): Map<string, Order> {
  const { tenant } = useWorkspace();
  const wanted = unique(ids);
  const found = useQueries({
    queries: wanted.map((id) => ({
      queryKey: ["classic", "calendar", "order", tenant.id, id],
      staleTime: 5 * 60_000,
      retry: false,
      queryFn: () => fetchOrder(tenant.id, id).catch(() => null),
    })),
  });
  const orders = new Map<string, Order>();
  found.forEach((result, index) => {
    if (result.data) orders.set(wanted[index]!, result.data);
  });
  return orders;
}

export const words = (code: string) => code.replace(/_/g, " ").replace(/^\w/, (first) => first.toUpperCase());

// ---- the old multi-select --------------------------------------------------------------

export interface MultiOption {
  value: string;
  label: string;
}

/**
 * The old `base-multi-select`: a labelled dropdown of check boxes. With `allLabel` the list
 * starts with an "All" box; an empty choice then means everything.
 */
export function MultiSelect({
  label,
  options,
  value,
  onChange,
  required,
  disabled,
  allLabel,
  error,
}: {
  label: string;
  options: MultiOption[];
  value: string[];
  onChange: (next: string[]) => void;
  required?: boolean;
  disabled?: boolean;
  allLabel?: string;
  error?: string;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  const all = allLabel !== undefined && value.length === 0;
  const chosen = options.filter((option) => value.includes(option.value));
  const summary = all
    ? allLabel
    : chosen.length === 0
      ? "Select"
      : chosen.length === 1
        ? chosen[0]!.label
        : `${chosen[0]!.label} (+${chosen.length - 1} others)`;
  const off = disabled;

  return (
    <div className={["cc-field", "cc-multi", error ? "cc-invalid" : ""].filter(Boolean).join(" ")} ref={box}>
      <span className="cc-field-label" id={`${id}-label`}>
        {label}
        {required ? <span className="cc-required"> *</span> : null}
      </span>
      <button
        type="button"
        className="cc-multi-button"
        aria-labelledby={`${id}-label`}
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={off}
        onClick={() => setOpen((was) => !was)}
      >
        <span>{summary}</span>
        <ChevronDown size={16} aria-hidden />
      </button>
      {open && !off ? (
        <div className="cc-multi-list" role="group" aria-label={label}>
          {allLabel !== undefined ? (
            <label className="cc-check">
              <input type="checkbox" checked={all} onChange={() => onChange([])} />
              <span>{allLabel}</span>
            </label>
          ) : null}
          {options.length === 0 ? <p className="cc-loading">No options.</p> : null}
          {options.map((option) => (
            <label key={option.value} className="cc-check">
              <input
                type="checkbox"
                checked={value.includes(option.value)}
                onChange={(event) =>
                  onChange(
                    event.target.checked
                      ? [...value, option.value]
                      : value.filter((item) => item !== option.value),
                  )
                }
              />
              <span>{option.label}</span>
            </label>
          ))}
        </div>
      ) : null}
      {error ? (
        <span className="cc-field-error" role="alert">
          {error}
        </span>
      ) : null}
    </div>
  );
}

/** The old "no data" panel. */
export function NoData({ text = "No data found to display." }: { text?: string }) {
  return (
    <div className="cc-card cc-cal-nodata" role="status">
      {text}
    </div>
  );
}

// ---- saved filters (the old "Save filter setting", kept in this browser) --------------

export function readFilter<T>(key: string): T | null {
  try {
    const raw = window.localStorage.getItem(`connect.classic-filter.${key}`);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

export function saveFilter(key: string, value: unknown): boolean {
  try {
    window.localStorage.setItem(`connect.classic-filter.${key}`, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

// ---- dates -----------------------------------------------------------------------------

const pad = (part: number) => String(part).padStart(2, "0");

export function todayIso(): string {
  const now = new Date();
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export function shiftDay(day: string, days: number): string {
  const at = new Date(`${day}T12:00:00`);
  at.setDate(at.getDate() + days);
  return `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}`;
}

/** 0 = Sunday. */
export const weekdayOf = (day: string) => new Date(`${day}T12:00:00`).getDay();

/** The Sunday on or before a day. */
export const sundayOf = (day: string) => shiftDay(day, -weekdayOf(day));

/** "Thu 12/03" style day header. */
export function dayLabel(day: string, long = false): string {
  const at = new Date(`${day}T12:00:00`);
  return at.toLocaleDateString("en-US", long ? { weekday: "long", month: "long", day: "numeric", year: "numeric" } : { weekday: "short", month: "2-digit", day: "2-digit" });
}

/** "09:30 AM" from "2026-12-03T09:30" (a local time) or "09:30". */
export function timeText(local: string): string {
  const hhmm = local.length > 5 ? local.slice(11, 16) : local;
  const [h, m] = hhmm.split(":").map(Number);
  if (h === undefined || m === undefined || Number.isNaN(h) || Number.isNaN(m)) return local;
  const suffix = h >= 12 ? "PM" : "AM";
  const hour = h % 12 === 0 ? 12 : h % 12;
  return `${pad(hour)}:${pad(m)} ${suffix}`;
}

/** "12/03/2026" from a day or local date-time. */
export function dateText(value: string): string {
  const day = value.slice(0, 10);
  const [y, m, d] = day.split("-");
  return y && m && d ? `${m}/${d}/${y}` : value;
}

/** Minutes since midnight of a local "YYYY-MM-DDTHH:MM". */
export function minutesOf(local: string): number {
  const [h, m] = local.slice(11, 16).split(":").map(Number);
  return (h ?? 0) * 60 + (m ?? 0);
}

/** A browser date-time in the local "YYYY-MM-DDTHH:MM" form. */
export function localOf(iso: string): string {
  const at = new Date(iso);
  return `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}T${pad(at.getHours())}:${pad(at.getMinutes())}`;
}

function offsetMinutes(at: Date, timeZone: string): number {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).formatToParts(at);
  const get = (type: string) => Number(parts.find((part) => part.type === type)?.value ?? 0);
  const asUtc = Date.UTC(get("year"), get("month") - 1, get("day"), get("hour"), get("minute"), get("second"));
  return (asUtc - at.getTime()) / 60_000;
}

/** An ISO instant for a wall-clock "YYYY-MM-DDTHH:MM" in a time zone (the browser's when none). */
export function zonedToIso(local: string, timeZone?: string): string {
  if (!timeZone) return new Date(`${local}:00`).toISOString();
  try {
    const guess = new Date(`${local}:00Z`);
    const first = offsetMinutes(guess, timeZone);
    const at = new Date(guess.getTime() - first * 60_000);
    const second = offsetMinutes(at, timeZone);
    return new Date(guess.getTime() - second * 60_000).toISOString();
  } catch {
    return new Date(`${local}:00`).toISOString();
  }
}

/** Colours given to users on the calendar, as the old per-user colour codes. */
const COLOURS = ["#1e88e5", "#43a047", "#8e24aa", "#fb8c00", "#00897b", "#e53935", "#3949ab", "#6d4c41", "#d81b60", "#546e7a"];

export function colourOf(id: string | null | undefined, ids: string[]): string {
  if (!id) return "#78909c";
  const index = ids.indexOf(id);
  return COLOURS[(index < 0 ? 0 : index) % COLOURS.length]!;
}

export const BREAK_COLOUR = "#9e9e9e";
export const LEAVE_COLOUR = "#ef9a9a";
