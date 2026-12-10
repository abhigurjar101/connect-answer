import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import {
  BILL_STATUS,
  fetchAging,
  fetchBills,
  fetchLedger,
  fetchVendor,
  fetchVendorBalance,
  fetchVendorHistory,
  LEDGER_KIND,
  type AgingRow,
  type Bill,
  type LedgerRow,
} from "../../../features/payables/api";
import { fetchNotes, fetchStatement } from "../../../features/payables/invoiceApi";
import { useWho } from "../../../features/records/people";
import { messageOf } from "../../../lib/api";
import { DataGrid, DateField, FormGrid, LoadState, StatusChip, Tabs, type GridColumn } from "../../components";
import { NotesPanel } from "./ApNotes";
import { ApLayout } from "./ApLayout";
import { BillView } from "./BillView";
import { addressText, AP, money, today, usDate, useTenantId, useVendors } from "./shared";

/**
 * The old Facility list (`apVendor`), one facility (`vendors/:vendorId`) with its
 * Transaction, Statements, Notes and Audit tabs, the Reconciliation page for one incoming
 * invoice (`apReconcileIncomingInvoice`) and one bill (`bills/:billId`).
 */

interface FacilityRow {
  id: string;
  name: string;
  code: string;
  phone: string;
  open: number | null;
  currency: string;
}

export function ApVendor() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const vendors = useVendors();
  const aging = useQuery({ queryKey: ["classic", "ap", "aging", tenantId], retry: false, queryFn: () => fetchAging(tenantId, { as_of: today(), limit: 200 }) });
  const owed = (id: string): AgingRow | undefined => aging.data?.rows.find((row) => row.vendor_id === id);
  const rows: FacilityRow[] = vendors.rows.map((vendor) => ({ id: vendor.id, name: vendor.name, code: vendor.code, phone: vendor.phone, open: owed(vendor.id)?.total ?? 0, currency: vendor.currency }));
  const columns: GridColumn<FacilityRow>[] = [
    { id: "name", header: "Name" },
    { id: "code", header: "Company Name" },
    { id: "phone", header: "Phone" },
    { id: "open", header: "Open Balance($)", align: "right", value: (row) => row.open, cell: (row) => money(row.open, row.currency) },
  ];
  return (
    <ApLayout>
      <DataGrid
        label="Facility"
        columns={columns}
        rows={rows}
        loading={aging.isPending}
        error={aging.error ? messageOf(aging.error) : undefined}
        rowKey={(row) => row.id}
        onRowClick={(row) => void navigate(`${AP}/vendors/${row.id}`)}
        storageKey="ap-facility"
        exportName="facility"
      />
    </ApLayout>
  );
}

type VendorTabKey = "transaction" | "statements" | "notes" | "audit";

/** The facility's statement for the dates chosen: opening, each movement with the running
 *  balance, and closing, from the ledger. */
function Statement({ vendorId, currency }: { vendorId: string; currency: string }) {
  const tenantId = useTenantId();
  const [start, setStart] = useState(`${today().slice(0, 4)}-01-01`);
  const [end, setEnd] = useState(today());
  const ready = Boolean(start && end && start <= end);
  const statement = useQuery({
    queryKey: ["classic", "ap", "statement", tenantId, vendorId, start, end],
    enabled: ready,
    retry: false,
    queryFn: () => fetchStatement(tenantId, vendorId, start, end),
  });
  return (
    <section className="ap-detail" aria-label="Statements">
      <FormGrid>
        <DateField label="From" value={start} onChange={(event) => setStart(event.target.value)} />
        <DateField label="To" value={end} error={ready ? undefined : "Choose a From date on or before the To date."} onChange={(event) => setEnd(event.target.value)} />
      </FormGrid>
      {ready ? (
        <LoadState loading={statement.isPending} error={statement.error} onRetry={() => void statement.refetch()}>
          {statement.data ? (
            <>
              <dl className="ap-facts">
                <div><dt>Opening Balance($)</dt><dd>{money(statement.data.opening, currency)}</dd></div>
                <div><dt>Billed($)</dt><dd>{money(statement.data.billed, currency)}</dd></div>
                <div><dt>Paid($)</dt><dd>{money(statement.data.paid, currency)}</dd></div>
                <div><dt>Credited($)</dt><dd>{money(statement.data.credited, currency)}</dd></div>
                <div><dt>Closing Balance($)</dt><dd>{money(statement.data.closing, currency)}</dd></div>
              </dl>
              <table className="ap-table">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Type</th>
                    <th>Memo</th>
                    <th className="ap-num">Amount($)</th>
                    <th className="ap-num">Balance($)</th>
                  </tr>
                </thead>
                <tbody>
                  {statement.data.lines.map((line, index) => (
                    <tr key={index}>
                      <td>{usDate(line.at)}</td>
                      <td>{LEDGER_KIND[line.kind] ?? line.kind}</td>
                      <td>{line.note}</td>
                      <td className="ap-num">{money(line.amount, currency)}</td>
                      <td className="ap-num">{money(line.balance, currency)}</td>
                    </tr>
                  ))}
                  {!statement.data.lines.length ? (
                    <tr>
                      <td colSpan={5}>Nothing moved in these dates.</td>
                    </tr>
                  ) : null}
                </tbody>
              </table>
            </>
          ) : null}
        </LoadState>
      ) : null}
    </section>
  );
}

/** The facility's audit trail: added, which details changed, switched off or on. */
function VendorAudit({ vendorId }: { vendorId: string }) {
  const tenantId = useTenantId();
  const who = useWho();
  const history = useQuery({ queryKey: ["classic", "ap", "vendor-history", tenantId, vendorId], retry: false, queryFn: () => fetchVendorHistory(tenantId, vendorId) });
  const word = (status: string | null) => (status === "inactive" ? "Not in use" : status === "active" ? "In use" : "");
  return (
    <LoadState loading={history.isPending} error={history.error} onRetry={() => void history.refetch()}>
      <table className="ap-table" aria-label="Audit">
        <thead>
          <tr>
            <th>Date</th>
            <th>By</th>
            <th>What</th>
            <th>Status</th>
          </tr>
        </thead>
        <tbody>
          {(history.data ?? []).map((move, index) => (
            <tr key={index}>
              <td>{usDate(move.at)}</td>
              <td>{who(move.by_user, move.origin === "system" ? "system" : null)}</td>
              <td>{move.reason ? move.reason.charAt(0).toUpperCase() + move.reason.slice(1) : ""}</td>
              <td>{move.from_status && move.from_status !== move.to_status ? `${word(move.from_status)} to ${word(move.to_status)}` : word(move.to_status)}</td>
            </tr>
          ))}
          {!(history.data ?? []).length ? (
            <tr>
              <td colSpan={4}>No changes kept yet.</td>
            </tr>
          ) : null}
        </tbody>
      </table>
    </LoadState>
  );
}

interface LineItem {
  bill: Bill;
  line: Bill["lines"][number];
}

export function VendorTab() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const { vendorId = "" } = useParams();
  const [tab, setTab] = useState<VendorTabKey>("transaction");
  const [lineView, setLineView] = useState(false);
  const vendor = useQuery({ queryKey: ["classic", "ap", "vendor", tenantId, vendorId], retry: false, queryFn: () => fetchVendor(tenantId, vendorId) });
  const balance = useQuery({ queryKey: ["classic", "ap", "vendor-balance", tenantId, vendorId], retry: false, queryFn: () => fetchVendorBalance(tenantId, vendorId) });
  const ledger = useQuery({ queryKey: ["classic", "ap", "ledger", tenantId, vendorId], retry: false, queryFn: () => fetchLedger(tenantId, { vendor_id: vendorId, limit: 200 }) });
  const bills = useQuery({ queryKey: ["classic", "ap", "vendor-bills", tenantId, vendorId], retry: false, queryFn: () => fetchBills(tenantId, { vendor_id: vendorId, limit: 200 }) });
  const notes = useQuery({ queryKey: ["classic", "ap", "notes", tenantId, "vendor", vendorId], retry: false, queryFn: () => fetchNotes(tenantId, "vendor", vendorId).catch(() => []) });
  const latestNote = [...(notes.data ?? [])].sort((a, b) => b.at.localeCompare(a.at))[0];
  const found = vendor.data;
  const currency = found?.currency ?? "USD";
  const overdue = balance.data ? balance.data.owed - balance.data.buckets.current : null;
  const invoiceNo = (id: string | null) => (id ? (bills.data?.rows.find((bill) => bill.id === id)?.invoice_number ?? "") : "");

  const ledgerColumns: GridColumn<LedgerRow>[] = [
    { id: "at", header: "Date", value: (row) => usDate(row.at) },
    { id: "kind", header: "Type", value: (row) => LEDGER_KIND[row.kind] ?? row.kind },
    { id: "invoice", header: "Invoice No", value: (row) => invoiceNo(row.bill_id) },
    { id: "note", header: "Memo" },
    { id: "amount", header: "Amount($)", align: "right", value: (row) => row.amount, cell: (row) => money(row.amount, row.currency) },
  ];
  const lineRows: LineItem[] = (bills.data?.rows ?? []).flatMap((bill) => bill.lines.map((line) => ({ bill, line })));
  const lineColumns: GridColumn<LineItem>[] = [
    { id: "date", header: "Date", value: (row) => usDate(row.bill.bill_date) },
    { id: "invoice", header: "Invoice No", value: (row) => row.bill.invoice_number },
    { id: "status", header: "Status", value: (row) => BILL_STATUS[row.bill.status] ?? row.bill.status, cell: (row) => <StatusChip status={row.bill.status} label={BILL_STATUS[row.bill.status] ?? row.bill.status} /> },
    { id: "description", header: "Description", value: (row) => row.line.description },
    { id: "quantity", header: "Qty", align: "right", value: (row) => row.line.quantity },
    { id: "amount", header: "Amount($)", align: "right", value: (row) => row.line.amount, cell: (row) => money(row.line.amount, row.bill.currency) },
  ];

  return (
    <ApLayout>
      <LoadState loading={vendor.isPending} error={vendor.error} onRetry={() => void vendor.refetch()}>
        {found ? (
          <section className="ap-detail" aria-label="Facility">
            <h2>{found.name}</h2>
            <dl className="ap-facts">
              <div><dt>Email</dt><dd>{found.email}</dd></div>
              <div><dt>Phone</dt><dd>{found.phone}</dd></div>
              <div><dt>Billing Address</dt><dd>{addressText(found, "billing")}</dd></div>
              <div><dt>Shipping Address</dt><dd>{addressText(found, "shipping")}</dd></div>
              <div><dt>Notes</dt><dd>{latestNote?.text ?? ""}</dd></div>
            </dl>
            <h3>Summary</h3>
            <dl className="ap-facts">
              <div><dt>Open Balance($)</dt><dd>{money(balance.data?.owed, currency)}</dd></div>
              <div><dt>Overdue Payment($)</dt><dd>{money(overdue, currency)}</dd></div>
            </dl>
            <Tabs
              label="Facility"
              value={tab}
              onChange={(next) => setTab(next as VendorTabKey)}
              items={[
                { id: "transaction", label: "Transaction", content: null },
                { id: "statements", label: "Statements", content: null },
                { id: "notes", label: "Notes", content: null },
                { id: "audit", label: "Audit", content: null },
              ]}
            />
            {tab === "transaction" ? (
              <>
                <label className="cc-check">
                  <input type="checkbox" role="switch" checked={lineView} onChange={(event) => setLineView(event.target.checked)} />
                  <span>Switch to Line Item View</span>
                </label>
                {lineView ? (
                  <DataGrid
                    label="Line items"
                    columns={lineColumns}
                    rows={lineRows}
                    loading={bills.isPending}
                    error={bills.error ? messageOf(bills.error) : undefined}
                    rowKey={(row) => row.line.id}
                    onRowClick={(row) => void navigate(`${AP}/bills/${row.bill.id}`)}
                    storageKey="ap-vendor-lines"
                  />
                ) : (
                  <DataGrid
                    label="Transaction"
                    columns={ledgerColumns}
                    rows={ledger.data?.rows ?? []}
                    loading={ledger.isPending}
                    error={ledger.error ? messageOf(ledger.error) : undefined}
                    rowKey={(row) => row.id}
                    onRowClick={(row) => (row.bill_id ? void navigate(`${AP}/bills/${row.bill_id}`) : undefined)}
                    storageKey="ap-vendor-ledger"
                  />
                )}
              </>
            ) : null}
            {tab === "statements" ? <Statement vendorId={vendorId} currency={currency} /> : null}
            {tab === "notes" ? <NotesPanel kind="vendor" id={vendorId} /> : null}
            {tab === "audit" ? <VendorAudit vendorId={vendorId} /> : null}
          </section>
        ) : null}
      </LoadState>
    </ApLayout>
  );
}

type ReconcileTab = "reconciliation" | "payment" | "audit" | "notes";

export function ApReconcile() {
  const [params] = useSearchParams();
  const billId = params.get("bill") ?? "";
  const [tab, setTab] = useState<ReconcileTab>("reconciliation");
  const tenantId = useTenantId();
  const payments = useQuery({
    queryKey: ["classic", "ap", "bill-ledger", tenantId, billId],
    enabled: Boolean(billId) && tab === "payment",
    retry: false,
    queryFn: () => fetchLedger(tenantId, { bill_id: billId, limit: 200 }),
  });
  if (!billId) {
    return (
      <ApLayout>
        <p className="cc-loading">Choose an incoming invoice to reconcile from the Inbox, In Review or Approval list.</p>
      </ApLayout>
    );
  }
  return (
    <ApLayout>
      <Tabs
        label="Reconciliation"
        value={tab}
        onChange={(next) => setTab(next as ReconcileTab)}
        items={[
          { id: "reconciliation", label: "Reconciliation", content: null },
          { id: "payment", label: "Payment Detail", content: null },
          { id: "audit", label: "Audit History", content: null },
          { id: "notes", label: "Notes", content: null },
        ]}
      />
      {tab === "reconciliation" || tab === "audit" ? (
        <section className="ap-detail" aria-label="Reconciliation">
          <BillView billId={billId} />
        </section>
      ) : null}
      {tab === "payment" ? (
        <LoadState loading={payments.isPending} error={payments.error} onRetry={() => void payments.refetch()}>
          <table className="ap-table">
            <thead>
              <tr>
                <th>Date</th>
                <th>Type</th>
                <th>Memo</th>
                <th className="ap-num">Amount($)</th>
              </tr>
            </thead>
            <tbody>
              {(payments.data?.rows ?? []).map((row) => (
                <tr key={row.id}>
                  <td>{usDate(row.at)}</td>
                  <td>{LEDGER_KIND[row.kind] ?? row.kind}</td>
                  <td>{row.note}</td>
                  <td className="ap-num">{money(row.amount, row.currency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </LoadState>
      ) : null}
      {tab === "notes" ? <NotesPanel kind="bill" id={billId} /> : null}
    </ApLayout>
  );
}

export function BillPage() {
  const { billId = "" } = useParams();
  return (
    <ApLayout>
      <section className="ap-detail" aria-label="Bill">
        <BillView billId={billId} />
      </section>
    </ApLayout>
  );
}
