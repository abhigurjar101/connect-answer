import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { useSearchParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  DEPOSIT_STATUS,
  fetchDeposits,
  fetchPayments,
  fetchRemittances,
  METHOD,
  REMITTANCE_SOURCE,
  REMITTANCE_STATUS,
  type Deposit,
  type Payment,
  type Remittance,
} from "../../../../features/billing/api";
import { fetchOrders } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, StatusChip, useClassicHeader, type GridColumn } from "../../../components";
import { lastFirst, mdy, mdyTime, money } from "../shared/format";
import { useBranches, useContacts } from "../shared/lookups";
import { AuditButton } from "./AuditDialog";
import { OrderBucketGrid } from "./orderGrid";
import "./buckets.css";

/**
 * The old "Closed" dashboard (Dashboard > Closed): a row of bucket cards for the closed
 * work, Completed Orders, Cancelled Orders, Close Deposits, Close Payment Receipts and
 * Close ERL, each with its count. A card opens its list under the cards (`?bucket=`).
 */

type BucketId = "done" | "cancelled" | "deposit" | "receipt" | "erl";

interface Bucket {
  id: BucketId;
  label: string;
  tone: "teal" | "orange" | "blue" | "red";
  count: (tenantId: string) => Promise<number>;
}

const BUCKETS: Bucket[] = [
  { id: "done", label: "Completed Orders", tone: "teal", count: (t) => fetchOrders(t, { status: "done", limit: 1 }).then((p) => p.total) },
  { id: "cancelled", label: "Cancelled Orders", tone: "red", count: (t) => fetchOrders(t, { status: "cancelled", limit: 1 }).then((p) => p.total) },
  {
    id: "deposit",
    label: "Close Deposits",
    tone: "blue",
    count: (t) => fetchDeposits(t, { limit: 200 }).then((p) => p.rows.filter((deposit) => deposit.status === "closed").length),
  },
  { id: "receipt", label: "Close Payment Receipts", tone: "blue", count: (t) => fetchPayments(t, { limit: 1 }).then((p) => p.total) },
  { id: "erl", label: "Close ERL", tone: "orange", count: (t) => fetchRemittances(t, { status: "posted", limit: 1 }).then((p) => p.total) },
];

function BucketCard({ bucket, active, onOpen }: { bucket: Bucket; active: boolean; onOpen: () => void }) {
  const { tenant } = useWorkspace();
  const count = useQuery({
    queryKey: ["classic", "po", "closed", tenant.id, bucket.id],
    retry: false,
    queryFn: async () => {
      try {
        return await bucket.count(tenant.id);
      } catch {
        return null;
      }
    },
  });
  if (count.data === null) return null;
  return (
    <button type="button" className="cc-bucket" data-tone={bucket.tone} aria-pressed={active} onClick={onOpen} style={active ? { background: "var(--cc-alice)" } : undefined}>
      <span className="cc-bucket-label">{bucket.label}</span>
      <span className="cc-bucket-count" aria-label={`${bucket.label}: ${count.data ?? "loading"}`}>
        {count.data === undefined ? "…" : count.data.toLocaleString()}
      </span>
    </button>
  );
}

function DepositList() {
  const { tenant } = useWorkspace();
  const branches = useBranches();
  const deposits = useQuery({ queryKey: ["classic", "po", "closed-deposits", tenant.id], retry: false, queryFn: () => fetchDeposits(tenant.id, { limit: 200 }) });
  const columns: GridColumn<Deposit>[] = [
    { id: "number", header: "Deposit No" },
    { id: "deposited_on", header: "Deposit Date", value: (row) => mdy(row.deposited_on) },
    { id: "branch", header: "Branch Office", value: (row) => branches.nameOf(row.branch_id) },
    { id: "status", header: "Status", value: (row) => DEPOSIT_STATUS[row.status] ?? row.status, cell: (row) => <StatusChip status={row.status} label={DEPOSIT_STATUS[row.status]} /> },
    { id: "closed_at", header: "Closed On", value: (row) => mdyTime(row.closed_at) },
    { id: "note", header: "Note" },
    {
      id: "audit",
      header: "Audit",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => <AuditButton recordType="billing_deposits" recordId={row.id} label={`Deposit ${row.number}`} />,
    },
  ];
  const rows = (deposits.data?.rows ?? []).filter((deposit) => deposit.status === "closed");
  return (
    <DataGrid label="Close Deposits" columns={columns} rows={rows} rowKey={(row) => row.id} loading={deposits.isPending} error={deposits.error ? messageOf(deposits.error) : undefined} storageKey="classic.po.closeDeposit" />
  );
}

function ReceiptList() {
  const { tenant } = useWorkspace();
  const payments = useQuery({ queryKey: ["classic", "po", "closed-receipts", tenant.id], retry: false, queryFn: () => fetchPayments(tenant.id, { limit: 200 }) });
  const contacts = useContacts((payments.data?.rows ?? []).map((row) => row.contact_id));
  const columns: GridColumn<Payment>[] = [
    { id: "provider_ref", header: "Payment Receipt No", value: (row) => row.provider_ref || row.id.slice(0, 8) },
    { id: "patient", header: "Patient Name", value: (row) => lastFirst(contacts.get(row.contact_id)) },
    { id: "received_at", header: "Payment Date", value: (row) => mdy(row.received_at) },
    { id: "method", header: "Payment Method", value: (row) => METHOD[row.method] ?? row.method },
    { id: "amount", header: "Amount($)", align: "right", value: (row) => money(row.amount_cents) },
    { id: "refunded", header: "Refunded($)", align: "right", value: (row) => money(row.refunded_cents) },
    { id: "note", header: "Note" },
    {
      id: "audit",
      header: "Audit",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => <AuditButton recordType="billing_payments" recordId={row.id} label={`Payment Receipt ${row.provider_ref || row.id.slice(0, 8)}`} />,
    },
  ];
  return (
    <DataGrid label="Close Payment Receipts" columns={columns} rows={payments.data?.rows ?? []} rowKey={(row) => row.id} loading={payments.isPending} error={payments.error ? messageOf(payments.error) : undefined} storageKey="classic.po.closeReceipt" />
  );
}

function ErlList() {
  const { tenant } = useWorkspace();
  const remits = useQuery({ queryKey: ["classic", "po", "closed-erl", tenant.id], retry: false, queryFn: () => fetchRemittances(tenant.id, { status: "posted", limit: 200 }) });
  const columns: GridColumn<Remittance>[] = [
    { id: "reference", header: "ERL No" },
    { id: "trace_number", header: "Check/EFT No" },
    { id: "paid_on", header: "Paid On", value: (row) => mdy(row.paid_on) },
    { id: "source", header: "Source", value: (row) => REMITTANCE_SOURCE[row.source] ?? row.source },
    { id: "total", header: "Total($)", align: "right", value: (row) => money(row.total_cents) },
    { id: "status", header: "Status", value: (row) => REMITTANCE_STATUS[row.status] ?? row.status },
    { id: "posted_at", header: "Posted On", value: (row) => mdyTime(row.posted_at) },
  ];
  return <DataGrid label="Close ERL" columns={columns} rows={remits.data?.rows ?? []} rowKey={(row) => row.id} loading={remits.isPending} error={remits.error ? messageOf(remits.error) : undefined} storageKey="classic.po.closeErl" />;
}

const COMPLETED = { status: "done" };
const CANCELLED = { status: "cancelled" };

export function ClosedDashboardPage() {
  const [params, setParams] = useSearchParams();
  const open = (params.get("bucket") ?? "") as BucketId | "";
  const header = useMemo(() => ({ title: "Closed" }), []);
  useClassicHeader(header);
  return (
    <div>
      <div className="cc-buckets">
        {BUCKETS.map((bucket) => (
          <BucketCard key={bucket.id} bucket={bucket} active={open === bucket.id} onOpen={() => setParams({ bucket: bucket.id })} />
        ))}
      </div>
      {open === "done" ? <OrderBucketGrid label="Completed Orders" queryKey="done" search={COMPLETED} storageKey="classic.po.closed.done" /> : null}
      {open === "cancelled" ? <OrderBucketGrid label="Cancelled Orders" queryKey="cancelled" search={CANCELLED} storageKey="classic.po.closed.cancelled" /> : null}
      {open === "deposit" || open === "receipt" || open === "erl" ? (
        <div className="cc-card po-grid-card">{open === "deposit" ? <DepositList /> : open === "receipt" ? <ReceiptList /> : <ErlList />}</div>
      ) : null}
    </div>
  );
}
