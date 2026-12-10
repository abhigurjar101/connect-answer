import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";

import { useWorkspace } from "../../../../../app/WorkspaceContext";
import {
  CLAIM_STATUS,
  fetchAccount,
  fetchAccountLedger,
  fetchClaims,
  fetchInvoices,
  INVOICE_KIND,
  INVOICE_STATUS,
  LEDGER_KIND,
  PARTY,
  type Claim,
  type Invoice,
  type LedgerRow,
} from "../../../../../features/billing/api";
import type { Contact } from "../../../../../features/contacts/api";
import { fetchOrders } from "../../../../../features/orders/api";
import { DataGrid, LoadState, StatusChip, type GridColumn } from "../../../../components";
import { mdy, mdyTime, money } from "../../shared/format";
import { useBranches } from "../../shared/lookups";
import { orderPath } from "../common";

/**
 * The old Billing tab: the patient's claims (Claim No., Order #, Payer, DOS, Claim Status,
 * the charge, payment, adjustment and balance totals, Branch Office, Last Submitted,
 * Created On), each opening the claim in Billing; then the patient statements and the
 * account ledger.
 */

const PAID = new Set(["payer_payment", "patient_payment", "credit_applied"]);
const ADJUSTED = new Set(["contractual", "write_off"]);

/** Payments and adjustments posted to each claim, from the account ledger (positive cents). */
export function claimTotals(rows: LedgerRow[]) {
  const totals = new Map<string, { paid: number; adjusted: number }>();
  for (const row of rows) {
    if (!row.claim_id) continue;
    const entry = totals.get(row.claim_id) ?? { paid: 0, adjusted: 0 };
    if (PAID.has(row.kind)) entry.paid += Math.abs(row.amount_cents);
    if (ADJUSTED.has(row.kind)) entry.adjusted += Math.abs(row.amount_cents);
    totals.set(row.claim_id, entry);
  }
  return totals;
}

export function BillingTab({ contact }: { contact: Contact }) {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const branches = useBranches();
  const claims = useQuery({ queryKey: ["classic", "po", "patient-claims", tenant.id, contact.id], retry: false, queryFn: () => fetchClaims(tenant.id, { contact_id: contact.id, limit: 200 }) });
  const account = useQuery({ queryKey: ["classic", "po", "account", tenant.id, contact.id], retry: false, queryFn: () => fetchAccount(tenant.id, contact.id) });
  const ledger = useQuery({ queryKey: ["classic", "po", "ledger", tenant.id, contact.id], retry: false, queryFn: () => fetchAccountLedger(tenant.id, contact.id) });
  const invoices = useQuery({ queryKey: ["classic", "po", "invoices", tenant.id, contact.id], retry: false, queryFn: () => fetchInvoices(tenant.id, { contact_id: contact.id, limit: 100 }) });
  const orders = useQuery({ queryKey: ["classic", "po", "patient-orders", tenant.id, contact.id, "billing"], retry: false, queryFn: () => fetchOrders(tenant.id, { contact_id: contact.id, limit: 200 }) });
  const totals = claimTotals(ledger.data ?? []);
  const orderNumber = (id: string) => orders.data?.rows.find((order) => order.id === id)?.number ?? "";

  const columns: GridColumn<Claim>[] = [
    { id: "number", header: "Claim No." },
    { id: "order", header: "Order #", value: (row) => orderNumber(row.order_id), cell: (row) => <Link to={orderPath(row.order_id)}>{orderNumber(row.order_id) || "Open"}</Link> },
    { id: "payer_id", header: "Payer" },
    { id: "created_at", header: "DOS", value: (row) => row.created_at, cell: (row) => mdy(row.created_at) },
    { id: "status", header: "Claim Status", value: (row) => CLAIM_STATUS[row.status] ?? row.status, cell: (row) => <StatusChip status={CLAIM_STATUS[row.status] ?? row.status} /> },
    { id: "total", header: "Total Charge($)", value: (row) => row.total_cents / 100, cell: (row) => money(row.total_cents), align: "right" },
    { id: "paid", header: "Total Payment($)", value: (row) => (totals.get(row.id)?.paid ?? 0) / 100, cell: (row) => money(totals.get(row.id)?.paid ?? 0), align: "right" },
    { id: "adjusted", header: "Total Adjustment($)", value: (row) => (totals.get(row.id)?.adjusted ?? 0) / 100, cell: (row) => money(totals.get(row.id)?.adjusted ?? 0), align: "right" },
    {
      id: "balance",
      header: "Total Balance($)",
      value: (row) => (row.total_cents - (totals.get(row.id)?.paid ?? 0) - (totals.get(row.id)?.adjusted ?? 0)) / 100,
      cell: (row) => money(row.total_cents - (totals.get(row.id)?.paid ?? 0) - (totals.get(row.id)?.adjusted ?? 0)),
      align: "right",
    },
    { id: "branch", header: "Branch Office", value: (row) => branches.nameOf(row.billing_branch_id) || row.billing_name },
    { id: "submitted_at", header: "Last Submitted", value: (row) => row.submitted_at ?? "", cell: (row) => mdy(row.submitted_at) },
    { id: "created", header: "Created On", value: (row) => row.created_at, cell: (row) => mdy(row.created_at), hidden: true },
    { id: "level", header: "P/S", value: (row) => row.level, hidden: true },
  ];
  const invoiceColumns: GridColumn<Invoice>[] = [
    { id: "number", header: "Statement #" },
    { id: "kind", header: "Type", value: (row) => INVOICE_KIND[row.kind] ?? row.kind },
    { id: "issued_on", header: "Issued On", value: (row) => row.issued_on, cell: (row) => mdy(row.issued_on) },
    { id: "due_on", header: "Due On", value: (row) => row.due_on, cell: (row) => mdy(row.due_on) },
    { id: "total_cents", header: "Total($)", value: (row) => row.total_cents / 100, cell: (row) => money(row.total_cents), align: "right" },
    { id: "status", header: "Status", value: (row) => INVOICE_STATUS[row.status] ?? row.status },
  ];
  const ledgerColumns: GridColumn<LedgerRow>[] = [
    { id: "at", header: "Date", value: (row) => row.at, cell: (row) => mdyTime(row.at) },
    { id: "kind", header: "Type", value: (row) => LEDGER_KIND[row.kind] ?? row.kind },
    { id: "party", header: "Party", value: (row) => PARTY[row.party] ?? row.party },
    { id: "amount_cents", header: "Amount($)", value: (row) => row.amount_cents / 100, cell: (row) => money(row.amount_cents), align: "right" },
    { id: "reason_code", header: "Reason", value: (row) => [row.group_code, row.reason_code].filter(Boolean).join("-") },
    { id: "note", header: "Note" },
  ];
  return (
    <div>
      <div className="pt-totals" aria-label="Account totals">
        <div>
          Balance Due
          <b>{account.data ? money(account.data.balance_cents) : "--"}</b>
        </div>
        <div>
          On Account
          <b>{account.data ? money(account.data.on_account_cents) : "--"}</b>
        </div>
        <div>
          Open Charges
          <b>{account.data ? account.data.open_charges.length : "--"}</b>
        </div>
      </div>
      <section className="po-panel" aria-label="Claims">
        <div className="po-panel-head">Claims</div>
        <div className="po-panel-body">
          <LoadState loading={claims.isPending} error={claims.error} onRetry={() => void claims.refetch()}>
            <DataGrid
              label="Claims"
              columns={columns}
              rows={claims.data?.rows ?? []}
              rowKey={(row) => row.id}
              storageKey="classic.patient.claims"
              onRowClick={(row) => void navigate(`/classic/billing/billingDashboard/claims/${row.id}`)}
            />
          </LoadState>
        </div>
      </section>
      <section className="po-panel" aria-label="Patient Statements">
        <div className="po-panel-head">Patient Statements</div>
        <div className="po-panel-body">
          <LoadState loading={invoices.isPending} error={invoices.error}>
            <DataGrid label="Patient Statements" columns={invoiceColumns} rows={invoices.data?.rows ?? []} rowKey={(row) => row.id} defaultPageSize={10} />
          </LoadState>
        </div>
      </section>
      <section className="po-panel" aria-label="Account Ledger">
        <div className="po-panel-head">Account Ledger</div>
        <div className="po-panel-body">
          <LoadState loading={ledger.isPending} error={ledger.error}>
            <DataGrid label="Account Ledger" columns={ledgerColumns} rows={ledger.data ?? []} rowKey={(row) => row.id} defaultPageSize={10} />
          </LoadState>
        </div>
      </section>
    </div>
  );
}
