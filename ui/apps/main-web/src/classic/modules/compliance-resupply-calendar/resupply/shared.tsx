import { useQuery } from "@tanstack/react-query";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContact, type Contact } from "../../../../features/contacts/api";
import { fetchEligibility, fetchPolicies, type Policy } from "../../../../features/coverage/api";
import { fetchPeople as fetchDirectoryPeople, fetchPlaces, type Person, type Place } from "../../../../features/directory/api";
import { fetchItems, type Item } from "../../../../features/inventory/api";
import { fetchOrders } from "../../../../features/orders/api";
import { fetchReferenceLists, optionsOf, type Lists } from "../../../../features/records/lists";
import { CYCLE_STATUS, fetchPrograms, type Program } from "../../../../features/resupply/api";
import { fetchBranches, fetchPeople, type Branch } from "../../../../features/workspace/api";

/**
 * What the classic Resupply screens share: the old dashboard buckets mapped onto the new
 * cycle statuses, paths, names for the ids a cycle carries, and the old date format.
 *
 * The old "resupply order" is the new API's cycle: one round of asking a patient what
 * supplies they need, which makes the draft order once confirmed.
 */

import { RESUPPLY } from "./pages";

export { RESUPPLY };

/** The old patient management screen of one resupply order (cycle), on one of its tabs. */
export const managementPath = (contactId: string, cycleId: string, tab = "contactPatient") =>
  `${RESUPPLY}/resupplyPtientManagement/${contactId}/${cycleId}/${tab}`;

export const bucketPath = (bucket: string) => `${RESUPPLY}/buckets/${bucket}`;
export const enrolmentPath = (enrolmentId: string) => `${RESUPPLY}/enrolments/${enrolmentId}`;

export interface ResupplyBucket {
  /** The path segment: a cycle status, or `due_week` / `due_month`. */
  id: string;
  /** The old bucket's words. */
  label: string;
  tone: "teal" | "orange" | "blue" | "red";
  /** The cycle status the bucket lists ("live": every cycle still in hand). */
  status: string;
  /** Lists the cycles due within this many days. */
  dueWithin?: number;
}

/**
 * The old dashboard's buckets (configured per client workflow: New Order, Contact Patient,
 * Pending, Ready Confirmation, Completed, Cancelled...) on the new cycle statuses.
 */
export const BUCKETS: ResupplyBucket[] = [
  { id: "open", label: "New Order", tone: "blue", status: "open" },
  { id: "asking", label: "Contact Patient", tone: "teal", status: "asking" },
  { id: "escalated", label: "Pending", tone: "orange", status: "escalated" },
  { id: "confirmed", label: "Ready Confirmation", tone: "orange", status: "confirmed" },
  { id: "due_week", label: "Due This Week", tone: "blue", status: "live", dueWithin: 7 },
  { id: "due_month", label: "Due This Month", tone: "blue", status: "live", dueWithin: 30 },
  { id: "not_now", label: "Not Now", tone: "teal", status: "not_now" },
  { id: "ordered", label: "Completed", tone: "teal", status: "ordered" },
  { id: "declined", label: "Declined", tone: "red", status: "declined" },
  { id: "cancelled", label: "Cancelled", tone: "red", status: "cancelled" },
];

export const bucketOf = (id: string | undefined) => BUCKETS.find((bucket) => bucket.id === id);

/** The old workflow status words for a cycle status. */
export const WORKFLOW: Record<string, string> = Object.fromEntries(
  BUCKETS.filter((bucket) => !bucket.dueWithin).map((bucket) => [bucket.status, bucket.label]),
);
export const workflowText = (status: string) => WORKFLOW[status] ?? CYCLE_STATUS[status] ?? status;

/* ---------- dates ---------- */

/** Today as `yyyy-mm-dd`, in the browser's time zone. */
export function todayIso(now = new Date()): string {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export function addDaysIso(day: string, days: number): string {
  const [y, m, d] = day.split("-").map(Number);
  const moved = new Date(y!, m! - 1, d! + days);
  return todayIso(moved);
}

/** The old date format: `12/03/2026`. */
export function dateText(value: string | null | undefined): string {
  if (!value) return "";
  const [y, m, d] = value.slice(0, 10).split("-");
  return y && m && d ? `${m}/${d}/${y}` : value;
}

/** The old date and time format: `12/03/2026 09:15 AM`. */
export function dateTimeText(value: string | null | undefined): string {
  if (!value) return "";
  const at = new Date(value);
  if (Number.isNaN(at.getTime())) return value;
  const pad = (part: number) => String(part).padStart(2, "0");
  const hours = at.getHours() % 12 || 12;
  return `${pad(at.getMonth() + 1)}/${pad(at.getDate())}/${at.getFullYear()} ${pad(hours)}:${pad(at.getMinutes())} ${at.getHours() < 12 ? "AM" : "PM"}`;
}

/** Days since the date needed; nothing before it (the old "Days Outstanding"). */
export function daysOutstanding(due: string | null | undefined, today = todayIso()): number | null {
  if (!due) return null;
  const days = Math.round((Date.parse(today) - Date.parse(due.slice(0, 10))) / 86_400_000);
  return days >= 0 ? days : null;
}

/** "(555) 010-0100" for ten digits; anything else as given. */
export function phoneText(value: string | null | undefined): string {
  if (!value) return "";
  const digits = value.replace(/\D/g, "").replace(/^1(?=\d{10}$)/, "");
  return digits.length === 10 ? `(${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}` : value;
}

/** The old patient name: "Last, First". */
export function patientName(contact: Pick<Contact, "first_name" | "last_name"> | null | undefined): string {
  if (!contact) return "";
  return [contact.last_name, contact.first_name].filter(Boolean).join(", ");
}

export const shortId = (id: string | null | undefined) => (id ? id.slice(0, 8).toUpperCase() : "");

/* ---------- names for ids ---------- */

/** Every program (inactive ones too): names and order types. */
export function usePrograms() {
  const { tenant } = useWorkspace();
  const loaded = useQuery({
    queryKey: ["classic", "resupply", "programs", tenant.id],
    staleTime: 5 * 60_000,
    queryFn: () =>
      fetchPrograms(tenant.id, { include_inactive: true, limit: 200 }).catch(() => ({ rows: [] as Program[], total: 0 })),
  });
  const rows = loaded.data?.rows ?? [];
  const byId = (id: string) => rows.find((row) => row.id === id);
  return { rows, byId, name: (id: string) => byId(id)?.name ?? "", orderType: (id: string) => byId(id)?.order_type ?? "" };
}

/** The contacts a page of cycles points at, each read once. One the person may not see
 *  stays unnamed. */
export function useContacts(ids: (string | null | undefined)[]): Map<string, Contact> {
  const { tenant } = useWorkspace();
  const unique = [...new Set(ids.filter((id): id is string => Boolean(id)))].sort();
  const loaded = useQuery({
    queryKey: ["classic", "resupply", "contacts", tenant.id, unique],
    enabled: unique.length > 0,
    staleTime: 60_000,
    queryFn: () =>
      Promise.all(unique.map((id) => fetchContact(tenant.id, id).catch(() => null))).then(
        (found) => new Map(found.filter((contact): contact is Contact => contact !== null).map((contact) => [contact.id, contact])),
      ),
  });
  return loaded.data ?? new Map<string, Contact>();
}

/** The organization's members and branches; empty without the permissions to read them. */
export function usePeople() {
  const { tenant } = useWorkspace();
  const people = useQuery({
    queryKey: ["classic", "resupply", "people", tenant.id],
    staleTime: 5 * 60_000,
    queryFn: () => fetchPeople(tenant.id).catch(() => ({ members: [], invitations: [] })),
  });
  const members = people.data?.members ?? [];
  const name = (userId: string | null | undefined, other = "") => {
    if (!userId) return other;
    const member = members.find((item) => item.user_id === userId);
    return member ? member.full_name || member.email : "A team member";
  };
  return { members, name };
}

export function useBranches(): Branch[] {
  const { tenant } = useWorkspace();
  const branches = useQuery({
    queryKey: ["classic", "resupply", "branches", tenant.id],
    staleTime: 5 * 60_000,
    queryFn: () => fetchBranches(tenant.id).catch(() => [] as Branch[]),
  });
  return branches.data ?? [];
}

export function branchName(branches: Branch[], id: string | null | undefined): string {
  if (!id) return "";
  return branches.find((branch) => branch.id === id)?.name ?? "";
}

/** The reference lists (note type, reason, severity, status, gender...). */
export function useLists(): Lists {
  const { tenant } = useWorkspace();
  const lists = useQuery({
    queryKey: ["classic", "resupply", "lists", tenant.id],
    staleTime: 5 * 60_000,
    queryFn: () => fetchReferenceLists(tenant.id).catch(() => [] as Lists),
  });
  return lists.data ?? [];
}

export const choices = (lists: Lists, key: string) => optionsOf(lists, key);

/* ---------- what a page of cycles shows of each patient ---------- */

export interface PatientFacts {
  /** The primary (else first in force) policy's payer. */
  insurance: string;
  /** The latest eligibility answer: Active or Inactive. */
  eligibility: string;
  /** The patient's latest order: its date and ordering doctor. */
  lastOrderDate: string;
  orderingDoctor: string;
}

const ELIGIBILITY: Record<string, string> = { active: "Active", inactive: "Inactive" };

/** One patient's insurance, eligibility and latest order, each read once. A part the
 *  person may not read stays empty. */
async function factsOf(tenantId: string, contactId: string): Promise<PatientFacts> {
  const [policies, eligibility, orders] = await Promise.all([
    fetchPolicies(tenantId, { contact_id: contactId, limit: 20 })
      .then((page) => page.rows)
      .catch(() => [] as Policy[]),
    fetchEligibility(tenantId, { contact_id: contactId, limit: 1 })
      .then((page) => page.rows[0])
      .catch(() => undefined),
    fetchOrders(tenantId, { contact_id: contactId, limit: 1 })
      .then((page) => page.rows[0])
      .catch(() => undefined),
  ]);
  const live = policies.filter((policy) => policy.active);
  const policy = live.find((item) => item.level === "primary") ?? live.find((item) => item.in_force) ?? live[0];
  return {
    insurance: policy?.payer_name ?? "",
    eligibility: eligibility ? (ELIGIBILITY[eligibility.status] ?? eligibility.status) : "",
    lastOrderDate: orders?.order_date || orders?.created_at || "",
    orderingDoctor: orders?.prescriber_name ?? "",
  };
}

export function usePatientFacts(ids: (string | null | undefined)[]): Map<string, PatientFacts> {
  const { tenant } = useWorkspace();
  const unique = [...new Set(ids.filter((id): id is string => Boolean(id)))].sort();
  const loaded = useQuery({
    queryKey: ["classic", "resupply", "patient-facts", tenant.id, unique],
    enabled: unique.length > 0,
    staleTime: 60_000,
    queryFn: async () => new Map(await Promise.all(unique.map(async (id) => [id, await factsOf(tenant.id, id)] as const))),
  });
  return loaded.data ?? new Map<string, PatientFacts>();
}

/* ---------- products, doctors and facilities ---------- */

/** The organization's products (inventory items), found by their HCPCS (billing) code or
 *  their own code: the old Product ID, description and manufacturer. */
export function useCatalog() {
  const { tenant } = useWorkspace();
  const loaded = useQuery({
    queryKey: ["classic", "resupply", "catalog", tenant.id],
    staleTime: 5 * 60_000,
    queryFn: () =>
      fetchItems(tenant.id, { limit: 200 })
        .then((page) => page.rows)
        .catch(() => [] as Item[]),
  });
  const rows = loaded.data ?? [];
  const byCode = (code: string) => rows.find((item) => item.billing_code === code) ?? rows.find((item) => item.code === code);
  return { rows, byCode };
}

export const doctorName = (person: Pick<Person, "first_name" | "last_name" | "credential">) =>
  [person.first_name, person.last_name].filter(Boolean).join(" ") + (person.credential ? `, ${person.credential}` : "");

/** The directory's doctors and places (facilities), for the order's doctor fields. */
export function useDirectory() {
  const { tenant } = useWorkspace();
  const people = useQuery({
    queryKey: ["classic", "resupply", "directory-people", tenant.id],
    staleTime: 5 * 60_000,
    queryFn: () =>
      fetchDirectoryPeople(tenant.id, { limit: 200 })
        .then((page) => page.rows)
        .catch(() => [] as Person[]),
  });
  const places = useQuery({
    queryKey: ["classic", "resupply", "directory-places", tenant.id],
    staleTime: 5 * 60_000,
    queryFn: () =>
      fetchPlaces(tenant.id, { limit: 200 })
        .then((page) => page.rows)
        .catch(() => [] as Place[]),
  });
  const doctors = people.data ?? [];
  const facilities = places.data ?? [];
  return {
    doctors,
    facilities,
    doctorOptions: doctors.map((person) => ({ value: person.id, label: doctorName(person) })),
    facilityOptions: facilities.map((place) => ({ value: place.id, label: place.name })),
  };
}

/** Cents as the old dollar field: "12.50". */
export const dollarsText = (cents: number | null | undefined) => (cents === null || cents === undefined ? "" : (cents / 100).toFixed(2));

/** The old dollar field as cents; empty is none. */
export function centsOf(text: string): number | null {
  const value = Number(text.replace(/[$,\s]/g, ""));
  return text.trim() === "" || !Number.isFinite(value) || value < 0 ? null : Math.round(value * 100);
}

/** The organization's members as select options. */
export const memberOptions = (members: { user_id: string; full_name?: string | null; email: string }[]) =>
  members.map((member) => ({ value: member.user_id, label: member.full_name || member.email }));
