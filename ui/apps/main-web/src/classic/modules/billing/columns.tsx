import { CLAIM_STATUS, LEVEL, type Claim } from "../../../features/billing/api";
import type { WorkRow } from "../../../features/billing/workApi";
import { StatusChip, type GridColumn } from "../../components";
import {
  choiceColumn,
  ClaimLink,
  daysSince,
  money,
  OrderLink,
  PatientLink,
  useBranches,
  useContacts,
  useOrders,
  usePayers,
  usePeople,
  usePolicies,
  usDate,
  type Chosen,
  type Contacts,
  type Orders,
  type Policies,
} from "./shared";

/** The claim columns of the old billing grids (my tasks, search, the workflow buckets). */

export interface Lookups {
  contacts: Contacts;
  payers: { name: (id: string | null | undefined) => string };
  people: { name: (id: string | null | undefined) => string };
  orders?: Orders;
  branches?: { name: (id: string | null | undefined) => string };
  policies?: Policies;
}

/** Everything the work list's columns look up, for these rows. */
export function useWorkLookups(rows: WorkRow[]): Lookups {
  const contacts = useContacts(rows.map((row) => row.contact_id));
  const orders = useOrders(rows.map((row) => row.order_id));
  const policies = usePolicies(rows.map((row) => row.contact_id));
  const payers = usePayers();
  const people = usePeople();
  const branches = useBranches();
  return { contacts, orders, policies, payers, people, branches };
}

/** Everything the claim columns look up, for these claims. */
export function useClaimLookups(rows: Claim[]): Lookups {
  const contacts = useContacts(rows.map((row) => row.contact_id));
  const orders = useOrders(rows.map((row) => row.order_id));
  const policies = usePolicies(rows.map((row) => row.contact_id));
  const payers = usePayers();
  const people = usePeople();
  const branches = useBranches();
  return { contacts, orders, policies, payers, people, branches };
}

const statusFilter = { options: Object.entries(CLAIM_STATUS).map(([, label]) => ({ value: label, label })) };

const statusCell = (status: string) => <StatusChip status={status} label={CLAIM_STATUS[status] ?? status} />;

/** Columns for the work list's rows (claims with what they still owe). */
export function workColumns(look: Lookups, chosen?: Chosen): GridColumn<WorkRow>[] {
  const columns: GridColumn<WorkRow>[] = [
    { id: "patient", header: "Patient Name", value: (row) => look.contacts.name(row.contact_id), cell: (row) => <PatientLink id={row.contact_id} contacts={look.contacts} /> },
    { id: "dob", header: "Patient DOB", width: 110, value: (row) => look.contacts.dob(row.contact_id) },
    {
      id: "order",
      header: "Order #",
      width: 100,
      hidden: true,
      value: (row) => look.orders?.get(row.order_id)?.number ?? "",
      cell: (row) => (look.orders ? <OrderLink id={row.order_id} orders={look.orders} /> : null),
    },
    { id: "number", header: "Claim No", width: 120, cell: (row) => <ClaimLink id={row.claim_id} number={row.number} /> },
    { id: "payer", header: "Insurance", value: (row) => look.payers.name(row.payer_id) },
    { id: "policy", header: "Policy No", hidden: true, value: (row) => look.policies?.number(row.policy_id, row.contact_id, row.payer_id) ?? "" },
    { id: "branch", header: "Branch Office", hidden: true, value: (row) => look.branches?.name(row.billing_branch_id) ?? "" },
    { id: "order_type", header: "Order Type", hidden: true, value: (row) => look.orders?.get(row.order_id)?.order_type ?? "" },
    { id: "status", header: "Claim Status", width: 120, value: (row) => CLAIM_STATUS[row.status] ?? row.status, cell: (row) => statusCell(row.status), filter: statusFilter },
    { id: "claim_type", header: "Claim Type", hidden: true, value: (row) => LEVEL[row.level ?? "P"] ?? row.level ?? "" },
    { id: "assigned", header: "Assigned To", value: (row) => look.people.name(row.assigned_to) },
    { id: "follow_up_on", header: "Date Needed", width: 110, value: (row) => usDate(row.follow_up_on) },
    { id: "allowed", header: "Allowed($)", align: "right", hidden: true, value: (row) => row.allowed_cents ?? null, cell: (row) => money(row.allowed_cents, row.currency) },
    { id: "balance", header: "Balance($)", align: "right", width: 110, value: (row) => row.balance_cents, cell: (row) => money(row.balance_cents, row.currency) },
    { id: "total", header: "Charge($)", align: "right", width: 110, value: (row) => row.total_cents, cell: (row) => money(row.total_cents, row.currency) },
    { id: "days", header: "Days Outstanding", align: "right", width: 120, value: (row) => daysSince(row.status_changed_at) },
  ];
  return chosen ? [choiceColumn<WorkRow>(chosen, (row) => row.claim_id, (row) => `claim ${row.number}`), ...columns] : columns;
}

/** Columns for claims as the claims list gives them. */
export function claimColumns(look: Lookups, chosen?: Chosen): GridColumn<Claim>[] {
  const orders = look.orders;
  const columns: GridColumn<Claim>[] = [
    { id: "patient", header: "Patient Name", value: (row) => look.contacts.name(row.contact_id), cell: (row) => <PatientLink id={row.contact_id} contacts={look.contacts} /> },
    { id: "dob", header: "Patient DOB", width: 110, value: (row) => look.contacts.dob(row.contact_id) },
    {
      id: "order",
      header: "Order #",
      width: 100,
      value: (row) => orders?.get(row.order_id)?.number ?? "",
      cell: (row) => (orders ? <OrderLink id={row.order_id} orders={orders} /> : null),
    },
    { id: "number", header: "Claim No", width: 120, cell: (row) => <ClaimLink id={row.id} number={row.number} /> },
    { id: "payer_claim_number", header: "Payer Claim ID", hidden: true },
    { id: "order_type", header: "Order Type", value: (row) => orders?.get(row.order_id)?.order_type ?? "" },
    { id: "payer", header: "Insurance", value: (row) => look.payers.name(row.payer_id) },
    { id: "policy", header: "Policy No", hidden: true, value: (row) => look.policies?.number(row.policy_id, row.contact_id, row.payer_id) ?? "" },
    { id: "branch", header: "Branch Office", value: (row) => look.branches?.name(row.billing_branch_id) ?? "" },
    { id: "status", header: "Claim Status", width: 120, value: (row) => CLAIM_STATUS[row.status] ?? row.status, cell: (row) => statusCell(row.status), filter: statusFilter },
    { id: "level", header: "Claim Type", width: 110, value: (row) => LEVEL[row.level] ?? row.level, filter: { options: Object.values(LEVEL).map((label) => ({ value: label, label })) } },
    { id: "errors", header: "#Errors", width: 80, align: "right", value: (row) => row.findings.length },
    { id: "setup", header: "Setup Date", width: 110, hidden: true, value: (row) => usDate(orders?.get(row.order_id)?.created_at) },
    { id: "owner", header: "Order Owner", value: (row) => look.people.name(orders?.get(row.order_id)?.assignee_id) },
    { id: "total", header: "Charge($)", align: "right", width: 110, value: (row) => row.total_cents, cell: (row) => money(row.total_cents, row.currency) },
    { id: "created_at", header: "Created On", width: 110, value: (row) => usDate(row.created_at) },
    { id: "submitted_at", header: "Last Submitted Date", width: 130, hidden: true, value: (row) => usDate(row.submitted_at) },
    { id: "days", header: "Days Outstanding", align: "right", width: 120, hidden: true, value: (row) => daysSince(row.status_changed_at) },
  ];
  return chosen ? [choiceColumn<Claim>(chosen, (row) => row.id, (row) => `claim ${row.number}`), ...columns] : columns;
}
