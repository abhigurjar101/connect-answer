import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";

import { useSession } from "../../../app/session";
import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchContact, nameOf, type Contact } from "../../../features/contacts/api";
import { fetchPayers, fetchPolicies, type Policy } from "../../../features/coverage/api";
import { BULK_ACTION, bulkClaims, HOLD_KIND, PLACED_BY_PERSON, type BulkInput } from "../../../features/billing/workApi";
import { CLAIM_STATUS, fetchAccount, type Account } from "../../../features/billing/api";
import { fetchOrder, type Order as StoredOrder } from "../../../features/orders/api";
import { fetchBranches, fetchPeople } from "../../../features/workspace/api";
import { messageOf } from "../../../lib/api";
import { DateField, Dialog, SelectField, TextArea, TextField, useClassicToast, type Option } from "../../components";

import "./billing.css";

/** Pieces the classic billing screens share. */

export const BASE = "/classic/billing/billingDashboard";

/** The signed-in organization's id. */
export function useTenantId(): string {
  return useWorkspace().tenant.id;
}

/** The signed-in person's id. */
export function useMyId(): string {
  return useSession().session?.user.id ?? "";
}

/** "$1,234.50" from minor units. */
export function money(cents: number | null | undefined, currency = "USD"): string {
  if (cents === null || cents === undefined) return "";
  try {
    return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(cents / 100);
  } catch {
    return (cents / 100).toFixed(2);
  }
}

/** Minor units from "1,234.50"; null when it is not an amount. */
export function centsFrom(text: string): number | null {
  const clean = text.replace(/[$,\s]/g, "");
  if (!clean) return null;
  if (!/^-?\d+(\.\d{0,2})?$/.test(clean)) return null;
  return Math.round(Number(clean) * 100);
}

/** "2026-12-03" from an ISO timestamp; "" for none. */
export const day = (value: string | null | undefined): string => (value ? value.slice(0, 10) : "");

/** "12/03/2026", the old grids' date format. */
export function usDate(value: string | null | undefined): string {
  const iso = day(value);
  if (!iso) return "";
  const [y, m, d] = iso.split("-");
  return `${m}/${d}/${y}`;
}

/** Whole days since `value` (for "Days Outstanding"). */
export function daysSince(value: string | null | undefined, now = new Date()): number | null {
  if (!value) return null;
  const then = new Date(value);
  if (Number.isNaN(then.getTime())) return null;
  return Math.max(0, Math.floor((now.getTime() - then.getTime()) / 86_400_000));
}

export const optionsOf = (labels: Record<string, string>): Option[] => Object.entries(labels).map(([value, label]) => ({ value, label }));

/** The organization's payers by id, for names and choices. Unreadable payers leave ids. */
export function usePayers() {
  const tenantId = useTenantId();
  const payers = useQuery({
    queryKey: ["classic", "billing", "payers", tenantId],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchPayers(tenantId, { limit: 200 }).then((found) => found.rows).catch(() => []),
  });
  const rows = payers.data ?? [];
  const byId = new Map(rows.map((payer) => [payer.payer_id, payer.name]));
  return {
    options: rows.map((payer): Option => ({ value: payer.payer_id, label: payer.name })),
    name: (id: string | null | undefined) => (id ? (byId.get(id) ?? id) : ""),
  };
}

/** The organization's people, for "Assign To" and names. Unreadable: no choices. */
export function usePeople() {
  const tenantId = useTenantId();
  const people = useQuery({
    queryKey: ["classic", "billing", "people", tenantId],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchPeople(tenantId).then((found) => found.members).catch(() => []),
  });
  const rows = people.data ?? [];
  const byId = new Map(rows.map((person) => [person.user_id, person.full_name || person.email]));
  return {
    options: rows.map((person): Option => ({ value: person.user_id, label: person.full_name || person.email })),
    name: (id: string | null | undefined) => (id ? (byId.get(id) ?? "Someone") : ""),
  };
}

/** The contacts the rows point at, read once each. A contact the person may not see stays
 *  unnamed. */
export function useContacts(ids: (string | null | undefined)[]) {
  const tenantId = useTenantId();
  const unique = [...new Set(ids.filter((id): id is string => Boolean(id)))].sort();
  const found = useQuery({
    queryKey: ["classic", "billing", "contacts", tenantId, unique],
    enabled: unique.length > 0,
    staleTime: 60_000,
    retry: false,
    queryFn: () =>
      Promise.all(unique.map((id) => fetchContact(tenantId, id).catch(() => null))).then(
        (list) => new Map(list.filter((item): item is Contact => item !== null).map((item) => [item.id, item])),
      ),
  });
  const map = found.data ?? new Map<string, Contact>();
  return {
    get: (id: string | null | undefined) => (id ? map.get(id) : undefined),
    name: (id: string | null | undefined) => {
      const contact = id ? map.get(id) : undefined;
      return contact ? nameOf(contact) : "";
    },
    dob: (id: string | null | undefined) => usDate(id ? map.get(id)?.dob : ""),
    address: (id: string | null | undefined) => {
      const contact = id ? map.get(id) : undefined;
      return contact ? [contact.address, contact.address2, contact.city, contact.state, contact.zip].filter(Boolean).join(", ") : "";
    },
  };
}

export type Contacts = ReturnType<typeof useContacts>;

/** The orders the rows point at (number, type, branch, owner), read once each. */
export function useOrders(ids: (string | null | undefined)[]) {
  const tenantId = useTenantId();
  const unique = [...new Set(ids.filter((id): id is string => Boolean(id)))].sort();
  const found = useQuery({
    queryKey: ["classic", "billing", "orders", tenantId, unique],
    enabled: unique.length > 0,
    staleTime: 60_000,
    retry: false,
    queryFn: () =>
      Promise.all(unique.map((id) => fetchOrder(tenantId, id).catch(() => null))).then(
        (list) => new Map(list.filter((item): item is StoredOrder => item !== null).map((item) => [item.id, item])),
      ),
  });
  const map = found.data ?? new Map<string, StoredOrder>();
  return { get: (id: string | null | undefined) => (id ? map.get(id) : undefined) };
}

export type Orders = ReturnType<typeof useOrders>;

/** The policies of the contacts the rows point at, read once per contact (ended ones too,
 *  so an old claim still shows its policy). A person who may not see coverage gets none. */
export function usePolicies(contactIds: (string | null | undefined)[]) {
  const tenantId = useTenantId();
  const unique = [...new Set(contactIds.filter((id): id is string => Boolean(id)))].sort();
  const found = useQuery({
    queryKey: ["classic", "billing", "policies", tenantId, unique],
    enabled: unique.length > 0,
    staleTime: 60_000,
    retry: false,
    queryFn: () =>
      Promise.all(unique.map((id) => fetchPolicies(tenantId, { contact_id: id, inactive: true, limit: 50 }).then((page) => page.rows).catch(() => [] as Policy[]))).then((lists) => lists.flat()),
  });
  const rows = found.data ?? [];
  const byId = new Map(rows.map((policy) => [policy.id, policy]));
  /** The claim's policy; without one, the contact's policy with the payer (in force first). */
  const of = (policyId: string | null | undefined, contactId?: string | null, payerId?: string | null): Policy | undefined => {
    if (policyId && byId.has(policyId)) return byId.get(policyId);
    const mine = rows.filter((policy) => policy.contact_id === contactId && (!payerId || policy.payer_id === payerId));
    return mine.find((policy) => policy.in_force) ?? mine[0];
  };
  return {
    of,
    /** The member id (the old grids' "Policy No"). */
    number: (policyId: string | null | undefined, contactId?: string | null, payerId?: string | null) => of(policyId, contactId, payerId)?.member_id ?? "",
    /** The contact's primary policy in force, else the first in force. */
    primary: (contactId: string | null | undefined): Policy | undefined => {
      const mine = rows.filter((policy) => policy.contact_id === contactId && policy.in_force);
      return mine.find((policy) => policy.level === "P") ?? mine[0];
    },
  };
}

export type Policies = ReturnType<typeof usePolicies>;

/** The patients' accounts (paid, on account, adjusted, refunded), read once per contact. */
export function useAccounts(contactIds: (string | null | undefined)[]) {
  const tenantId = useTenantId();
  const unique = [...new Set(contactIds.filter((id): id is string => Boolean(id)))].sort();
  const found = useQuery({
    queryKey: ["classic", "billing", "accounts", tenantId, unique],
    enabled: unique.length > 0,
    staleTime: 60_000,
    retry: false,
    queryFn: () =>
      Promise.all(unique.map((id) => fetchAccount(tenantId, id).catch(() => null))).then(
        (list) => new Map(list.filter((item): item is Account => item !== null).map((item) => [item.contact_id, item])),
      ),
  });
  const map = found.data ?? new Map<string, Account>();
  return { get: (id: string | null | undefined) => (id ? map.get(id) : undefined) };
}

/** The organization's branch names by id. */
export function useBranches() {
  const tenantId = useTenantId();
  const branches = useQuery({
    queryKey: ["classic", "billing", "branches", tenantId],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchBranches(tenantId).catch(() => []),
  });
  const rows = branches.data ?? [];
  const byId = new Map(rows.map((branch) => [branch.id, branch.name]));
  return {
    options: rows.map((branch): Option => ({ value: branch.id, label: branch.name })),
    name: (id: string | null | undefined) => (id ? (byId.get(id) ?? "") : ""),
  };
}

/** The order number as a link to the classic order page. */
export function OrderLink({ id, orders }: { id: string | null | undefined; orders: Orders }) {
  if (!id) return null;
  return (
    <Link to={`/classic/dashboard/user/orders/${id}`} onClick={(event) => event.stopPropagation()}>
      {orders.get(id)?.number ?? "Order"}
    </Link>
  );
}

/** The claim number as a link to the classic claim page. */
export function ClaimLink({ id, number }: { id: string | null | undefined; number: string }) {
  if (!id) return <>{number}</>;
  return (
    <Link to={`${BASE}/claims/${id}`} onClick={(event) => event.stopPropagation()}>
      {number}
    </Link>
  );
}

/** The patient's name as a link to the classic patient page. */
export function PatientLink({ id, contacts }: { id: string | null | undefined; contacts: Contacts }) {
  if (!id) return null;
  return (
    <Link to={`/classic/dashboard/user/patientManagement/${id}`} onClick={(event) => event.stopPropagation()}>
      {contacts.name(id) || "Patient"}
    </Link>
  );
}

/** A bucket card of the old billing dashboard: icon, the count, the name. A card with
 *  `children` shows several counts side by side (the old "Billing" card). */
export function BucketTile({
  name,
  count,
  to,
  icon,
  children,
}: {
  name: string;
  count?: number | null | undefined;
  to?: string;
  icon?: ReactNode;
  children?: { name: string; count: number | null | undefined; to: string }[];
}) {
  const body = (
    <>
      <span className="cb-tile-icon" aria-hidden>
        {icon}
      </span>
      {children ? (
        <span className="cb-tile-counts">
          {children.map((child) => (
            <Link key={child.name} to={child.to} title={child.name} aria-label={`${child.name}: ${child.count ?? "loading"}`} className="cb-tile-child">
              {child.count === undefined ? "…" : (child.count ?? 0).toLocaleString()}
            </Link>
          ))}
        </span>
      ) : (
        <span className="cb-tile-count" aria-label={`${name}: ${count ?? "loading"}`}>
          {count === undefined ? "…" : (count ?? 0).toLocaleString()}
        </span>
      )}
      <span className="cb-tile-name">{name}</span>
    </>
  );
  if (to && !children) {
    return (
      <Link className="cb-tile" to={to}>
        {body}
      </Link>
    );
  }
  return <div className="cb-tile">{body}</div>;
}

/** The shared bulk action popup of the old billing grids: assign, hold, release, note or
 *  move the chosen claims. */
export function BulkActionDialog({ claimIds, onClose, onDone }: { claimIds: string[]; onClose: () => void; onDone: () => void }) {
  const tenantId = useTenantId();
  const people = usePeople();
  const toast = useClassicToast();
  const [action, setAction] = useState<BulkInput["action"]>("assign");
  const [assignTo, setAssignTo] = useState("");
  const [holdKind, setHoldKind] = useState<string>("manual");
  const [reason, setReason] = useState("");
  const [until, setUntil] = useState("");
  const [text, setText] = useState("");
  const [followUp, setFollowUp] = useState("");
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const save = async () => {
    const body: BulkInput = { claim_ids: claimIds, action };
    if (action === "assign") body.assign_to = assignTo || null;
    if (action === "hold") {
      body.hold_kind = holdKind as NonNullable<BulkInput["hold_kind"]>;
      body.reason = reason;
      if (until) body.until = until;
    }
    if (action === "release") body.reason = reason;
    if (action === "note") {
      body.text = text;
      if (followUp) body.follow_up_on = followUp;
    }
    if (action === "status") {
      if (!to) {
        setError("Choose the status.");
        return;
      }
      body.to = to as NonNullable<BulkInput["to"]>;
      body.reason = reason;
    }
    setBusy(true);
    setError("");
    try {
      await bulkClaims(tenantId, body);
      toast.success("Bulk action saved successfully.");
      onDone();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="Bulk Action"
      onClose={onClose}
      width={560}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <p>{claimIds.length} claim(s) selected.</p>
      <SelectField label="Action" required options={optionsOf(BULK_ACTION)} value={action} onChange={(event) => setAction(event.target.value as BulkInput["action"])} />
      {action === "assign" ? <SelectField label="Assign To" placeholder="Unassigned" options={people.options} value={assignTo} onChange={(event) => setAssignTo(event.target.value)} /> : null}
      {action === "hold" ? (
        <>
          <SelectField
            label="Hold Type"
            options={PLACED_BY_PERSON.map((kind) => ({ value: kind, label: HOLD_KIND[kind] }))}
            value={holdKind}
            onChange={(event) => setHoldKind(event.target.value)}
          />
          <DateField label="Hold Until" value={until} onChange={(event) => setUntil(event.target.value)} />
        </>
      ) : null}
      {action === "status" ? (
        <SelectField
          label="Claim Status"
          required
          placeholder="Select"
          options={["draft", "accepted", "rejected", "paid", "partly_paid", "denied", "appealed", "closed"].map((value) => ({ value, label: CLAIM_STATUS[value] ?? value }))}
          value={to}
          onChange={(event) => setTo(event.target.value)}
        />
      ) : null}
      {action === "note" ? (
        <>
          <TextArea label="Note" required value={text} onChange={(event) => setText(event.target.value)} />
          <DateField label="Date Needed" value={followUp} onChange={(event) => setFollowUp(event.target.value)} />
        </>
      ) : null}
      {action === "hold" || action === "release" || action === "status" ? <TextField label="Reason" value={reason} onChange={(event) => setReason(event.target.value)} /> : null}
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
    </Dialog>
  );
}

/** Rows chosen with the grid's first column of check boxes. */
export function useChosen() {
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  return {
    chosen,
    ids: [...chosen],
    has: (id: string) => chosen.has(id),
    toggle: (id: string) =>
      setChosen((current) => {
        const next = new Set(current);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
      }),
    set: (ids: string[]) => setChosen(new Set(ids)),
    clear: () => setChosen(new Set()),
  };
}

export type Chosen = ReturnType<typeof useChosen>;

/** The check box column of the old grids. */
export function choiceColumn<T>(chosen: Chosen, key: (row: T) => string, label: (row: T) => string) {
  return {
    id: "__choose",
    header: "",
    width: 40,
    sortable: false,
    filter: false as const,
    value: () => "",
    cell: (row: T) => (
      <input
        type="checkbox"
        aria-label={`Choose ${label(row)}`}
        checked={chosen.has(key(row))}
        onClick={(event) => event.stopPropagation()}
        onChange={() => chosen.toggle(key(row))}
      />
    ),
  };
}

/** An error line under a form. */
export function ErrorLine({ text }: { text: string }) {
  if (!text) return null;
  return (
    <div className="cc-alert" data-tone="error" role="alert">
      {text}
    </div>
  );
}
