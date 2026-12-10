import {
  addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost,
  closeWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdClosePost,
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet,
  listComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGet,
  type ListComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGetParams,
  type ReferenceList,
  type WorkNoteBody,
} from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchComplianceFilters, fetchDeviceFacts, fetchMakers, type Device, type DeviceFacts } from "../../../../features/compliance/api";
import { fetchContact, nameOf, type Contact } from "../../../../features/contacts/api";
import { fetchOrder, type Order } from "../../../../features/orders/api";
import { fetchBranches, fetchPeople } from "../../../../features/workspace/api";
import { guarded } from "../../../../lib/access";

/**
 * What the classic Compliance screens share: the old dashboard's buckets mapped onto what
 * the new API can count, dates in the old MM/DD/YYYY form, and the names of the patients,
 * orders, people and branches a device points at.
 */

export const COMPLIANCE_BASE = "/classic/complianceDashboard";

/* ---------- dates ---------- */

export function todayIso(now = new Date()): string {
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 10);
}

export function addDaysIso(iso: string, days: number): string {
  const [y, m, d] = iso.split("-").map(Number);
  const date = new Date(Date.UTC(y!, m! - 1, d! + days));
  return date.toISOString().slice(0, 10);
}

/** Whole days from `from` to `to` (ISO dates). */
export function daysBetween(from: string, to: string): number {
  const a = Date.parse(`${from.slice(0, 10)}T00:00:00Z`);
  const b = Date.parse(`${to.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(a) || Number.isNaN(b)) return 0;
  return Math.round((b - a) / 86_400_000);
}

/** "12/03/2026" from an ISO date or time. */
export function fmtDate(value: string | null | undefined): string {
  if (!value) return "";
  const [y, m, d] = value.slice(0, 10).split("-");
  return y && m && d ? `${m}/${d}/${y}` : value;
}

/** "12/03/2026 09:30 AM" from an ISO time. */
export function fmtDateTime(value: string | null | undefined): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, "0");
  const hours = date.getHours();
  return `${pad(date.getMonth() + 1)}/${pad(date.getDate())}/${date.getFullYear()} ${pad(hours % 12 || 12)}:${pad(date.getMinutes())} ${hours < 12 ? "AM" : "PM"}`;
}

/** Days since the device was set up: the old "Days Outstanding". */
export const daysOutstanding = (device: Pick<Device, "setup_on">, today = todayIso()) => Math.max(0, daysBetween(device.setup_on, today));

/* ---------- buckets ---------- */

export type DeviceStatus = NonNullable<ListComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGetParams["status"]>[number];
export type DeviceIssue = NonNullable<ListComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGetParams["issue"]>;

export const STATUS_LABEL: Record<string, string> = {
  monitoring: "Monitoring",
  at_risk: "At Risk",
  met: "Compliant",
  not_met: "Non-Compliant",
  ended: "Deactivated",
};

export interface Bucket {
  /** The old bucket code (CMPL, NCMPL, 2DC...), used in the address. */
  id: string;
  label: string;
  /** The old dashboard's row. */
  line: 1 | 2 | 3;
  tone: "teal" | "orange" | "blue" | "red";
  status?: DeviceStatus[];
  /** Days since setup, inclusive: a device set up `min` to `max` days ago. */
  days?: [number, number];
  /** One of the buckets the API works out from usage, therapy detail and tracking. */
  issue?: DeviceIssue;
}

const IN_TRIAL: DeviceStatus[] = ["monitoring", "at_risk"];

const day = (id: string, label: string, min: number, max: number): Bucket => ({ id, label, line: 2, tone: "teal", status: IN_TRIAL, days: [min, max] });

export const BUCKETS: Bucket[] = [
  { id: "CMPL", label: "Compliant", line: 1, tone: "teal", status: ["met"] },
  { id: "NCMPL", label: "Non-Compliant", line: 1, tone: "red", status: ["not_met"] },
  { id: "RISK", label: "At Risk", line: 1, tone: "orange", status: ["at_risk"] },
  { id: "ND", label: "No Data", line: 1, tone: "blue", issue: "no_data" },
  { id: "ADS", label: "Ad hoc", line: 1, tone: "blue", issue: "ad_hoc" },
  day("2DC", "2 Days", 0, 2),
  day("7DC", "7 Days", 3, 7),
  day("15DC", "15 Days", 8, 15),
  day("22DC", "22 Days", 16, 22),
  day("30DC", "30 Days", 23, 30),
  day("45DC", "45 Days", 31, 45),
  day("60DC", "60 Days", 46, 60),
  day("75DC", "75 Days", 61, 75),
  day("90DC", "90 Days", 76, 90),
  { id: "TH", label: "Therapy Issues", line: 3, tone: "blue", issue: "therapy" },
  { id: "AHI", label: "AHI Issues", line: 3, tone: "blue", issue: "ahi" },
  { id: "centralApnea", label: "Central Apnea", line: 3, tone: "blue", issue: "central_apnea" },
];

/** The old title bar's counters: Initial Compliant, Long-Term Compliant and No Issue, each
 *  a count that opens its patients. */
export const COUNTER_BUCKETS: Bucket[] = [
  { id: "ICMPL", label: "Initial Compliant", line: 1, tone: "teal", issue: "initial" },
  { id: "LTCMPL", label: "Long-Term Compliant", line: 1, tone: "teal", issue: "long_term" },
  { id: "NOISSUE", label: "No Issue", line: 1, tone: "teal", issue: "no_issue" },
];

/** Every monitored device: the list opened without a bucket. */
export const ALL_BUCKET: Bucket = { id: "all", label: "All Patients", line: 1, tone: "blue" };

export const bucketById = (id: string | undefined): Bucket | undefined =>
  !id || id === ALL_BUCKET.id ? ALL_BUCKET : [...BUCKETS, ...COUNTER_BUCKETS].find((bucket) => bucket.id === id);

/* ---------- the dashboard filter ---------- */

/** The old filter side panel's choices: Ordering Doctor (NPI), Branch Office, Insurance
 *  Provider (payer id), Manufacturer, Technician (resource) and Insurance Group (the
 *  primary policy's plan type). One choice each. */
export interface DeviceFilters {
  prescriber_npi?: string;
  branch_id?: string;
  payer_id?: string;
  maker?: string;
  technician_id?: string;
  plan_type?: string;
}

export const FILTER_KEYS = ["prescriber_npi", "branch_id", "payer_id", "maker", "technician_id", "plan_type"] as const;

/** The filter carried in a page's address (`?prescriber_npi=...`). */
export function filtersFrom(search: URLSearchParams): DeviceFilters {
  const found: DeviceFilters = {};
  for (const key of FILTER_KEYS) {
    const value = search.get(key);
    if (value) found[key] = value;
  }
  return found;
}

/** `?prescriber_npi=...&maker=...`, or "" with no filter. */
export function filterQuery(filters: DeviceFilters): string {
  const search = new URLSearchParams();
  for (const key of FILTER_KEYS) if (filters[key]) search.set(key, filters[key]!);
  const text = search.toString();
  return text ? `?${text}` : "";
}

export interface DevicePage {
  rows: Device[];
  total: number;
}

/** The devices in a bucket, newest setup first, with the dashboard filter. */
export function fetchBucketDevices(
  tenantId: string,
  bucket: Bucket,
  page: { offset?: number; limit?: number; q?: string; contactId?: string; status?: DeviceStatus[]; filters?: DeviceFilters } = {},
  today = todayIso(),
): Promise<DevicePage> {
  const params: ListComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGetParams = {
    limit: Math.min(page.limit ?? 50, 200),
    offset: page.offset ?? 0,
  };
  const status = page.status ?? bucket.status;
  if (status?.length) params.status = status;
  if (bucket.days) {
    params.setup_from = addDaysIso(today, -bucket.days[1]);
    params.setup_to = addDaysIso(today, -bucket.days[0]);
  }
  if (bucket.issue) params.issue = bucket.issue;
  if (page.q?.trim()) params.q = page.q.trim();
  if (page.contactId) params.contact_id = page.contactId;
  for (const key of FILTER_KEYS) {
    const value = page.filters?.[key];
    if (value) params[key] = value;
  }
  return guarded("compliance.see", "the monitored devices", () =>
    listComplianceDevicesApiV1TenantsTenantIdComplianceDevicesGet(tenantId, params),
  ).then((found) => ({ rows: found.devices, total: found.total }));
}

/* ---------- what the old grids showed beside a device ---------- */

/** The old "Compliance Type": the first trial, a second trial, or long-term tracking. */
export function complianceType(device: Pick<Device, "trial" | "long_term_since">): string {
  if (device.long_term_since) return "Long Term";
  return device.trial > 1 ? "Second Trial" : "Initial";
}

/** Insurance, doctor, technician, delivery window, newest note, percentage and days of
 *  use for the devices shown, by device id. */
export function useDeviceFacts(devices: Device[]) {
  const { tenant } = useWorkspace();
  const ids = unique(devices.map((device) => device.id));
  const facts = useQuery({
    queryKey: ["classic", "compliance", "facts", tenant.id, ids],
    enabled: ids.length > 0,
    staleTime: 60_000,
    retry: false,
    queryFn: async () => {
      const chunks: string[][] = [];
      for (let at = 0; at < ids.length; at += 200) chunks.push(ids.slice(at, at + 200));
      const found = await Promise.all(chunks.map((chunk) => fetchDeviceFacts(tenant.id, chunk)));
      return new Map(found.flat().map((row) => [row.device_id, row]));
    },
  });
  return facts.data ?? new Map<string, DeviceFacts>();
}

/** The makers' systems by name (their labels). */
export function useMakerLabels() {
  const { tenant } = useWorkspace();
  const makers = useQuery({
    queryKey: ["classic", "compliance", "makers", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await fetchMakers(tenant.id);
      } catch {
        return [];
      }
    },
  });
  const names = new Map((makers.data ?? []).map((maker) => [maker.name, maker.label]));
  return (name: string | null | undefined) => (name ? (names.get(name) ?? name) : "");
}

/** The dashboard filter's choices. */
export function useFilterChoices(enabled = true) {
  const { tenant } = useWorkspace();
  return useQuery({
    queryKey: ["classic", "compliance", "filters", tenant.id],
    enabled,
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchComplianceFilters(tenant.id),
  });
}

/* ---------- names of what a device points at ---------- */

const quiet = <T>(call: Promise<T>): Promise<T | null> => call.catch(() => null);

function unique(ids: (string | null | undefined)[]): string[] {
  return [...new Set(ids.filter((id): id is string => Boolean(id)))].sort();
}

/** The patients and orders of the devices shown. One read each; one the person may not
 *  see stays unnamed. */
export function useDeviceRecords(devices: Device[]) {
  const { tenant } = useWorkspace();
  const contactIds = unique(devices.map((device) => device.contact_id));
  const orderIds = unique(devices.map((device) => device.order_id));
  const contacts = useQuery({
    queryKey: ["classic", "compliance", "contacts", tenant.id, contactIds],
    enabled: contactIds.length > 0,
    staleTime: 60_000,
    queryFn: async () => {
      const found = await Promise.all(contactIds.map((id) => quiet(fetchContact(tenant.id, id))));
      return new Map(found.filter((item): item is Contact => item !== null).map((item) => [item.id, item]));
    },
  });
  const orders = useQuery({
    queryKey: ["classic", "compliance", "orders", tenant.id, orderIds],
    enabled: orderIds.length > 0,
    staleTime: 60_000,
    queryFn: async () => {
      const found = await Promise.all(orderIds.map((id) => quiet(fetchOrder(tenant.id, id))));
      return new Map(found.filter((item): item is Order => item !== null).map((item) => [item.id, item]));
    },
  });
  return {
    contacts: contacts.data ?? new Map<string, Contact>(),
    orders: orders.data ?? new Map<string, Order>(),
    loading: contacts.isLoading || orders.isLoading,
  };
}

export const patientName = (contact: Contact | undefined) => (contact ? nameOf(contact) : "");

/** The organization's people by user id (names), when the person may read them. */
export function usePeopleNames() {
  const { tenant } = useWorkspace();
  const people = useQuery({
    queryKey: ["classic", "compliance", "people", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        const found = await fetchPeople(tenant.id);
        return found.members.map((member) => ({ id: member.user_id, name: member.full_name || member.email }));
      } catch {
        return [];
      }
    },
  });
  const list = people.data ?? [];
  const names = new Map(list.map((person) => [person.id, person.name]));
  return { list, name: (id: string | null | undefined) => (id ? (names.get(id) ?? "") : "") };
}

/** The organization's branches by id. */
export function useBranchNames() {
  const { tenant } = useWorkspace();
  const branches = useQuery({
    queryKey: ["classic", "compliance", "branches", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return (await fetchBranches(tenant.id)).map((branch) => ({ id: branch.id, name: branch.name }));
      } catch {
        return [];
      }
    },
  });
  const list = branches.data ?? [];
  const names = new Map(list.map((branch) => [branch.id, branch.name]));
  return { list, name: (id: string | null | undefined) => (id ? (names.get(id) ?? "") : "") };
}

/* ---------- notes (the work queue's notes on the patient) ---------- */

export const NOTE_RECORD = "contact";

/** The note type, reason, status and severity lists (the work queue owns them). */
export function useNoteLists() {
  const { tenant } = useWorkspace();
  const lists = useQuery({
    queryKey: ["classic", "compliance", "note-lists", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async (): Promise<ReferenceList[]> => {
      try {
        return (await getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenant.id, { owner: "workqueue" })).lists;
      } catch {
        return [];
      }
    },
  });
  const options = (key: string) =>
    (lists.data ?? [])
      .find((list) => list.key === key)
      ?.options.filter((option) => option.active !== false)
      .map((option) => ({ value: option.code, label: option.label })) ?? [];
  const label = (key: string, code: string) => options(key).find((option) => option.value === code)?.label ?? code;
  return { options, label };
}

/** Writes a note with its type, reason, severity, assignee and date needed. */
export const addPatientNote = (tenantId: string, note: WorkNoteBody) =>
  guarded("workqueue.change", "writing notes", () => addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost(tenantId, note));

export const closePatientNote = (tenantId: string, noteId: string) =>
  guarded("workqueue.change", "closing notes", () => closeWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdClosePost(tenantId, noteId));

/* ---------- export ---------- */

/** Saves rows as a CSV file, as the old "Export All" did. */
export function exportCsv(name: string, headers: string[], rows: (string | number)[][]) {
  const quote = (value: string | number) => {
    const text = String(value);
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const csv = [headers, ...rows].map((line) => line.map(quote).join(",")).join("\n");
  try {
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `${name}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  } catch {
    // No download in this browser (tests): nothing to do.
  }
}
