import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, PlusCircle, Trash2 } from "lucide-react";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import {
  BILL_STATUS,
  fetchBillBalance,
  fetchBills,
  fetchPayments,
  METHOD,
  PAYABLE,
  recordPayment,
  voidPayment,
  type Bill,
  type Payment,
  type PaymentInput,
} from "../../../features/payables/api";
import { fetchLinksOfBills, type OrderLink } from "../../../features/payables/invoiceApi";
import { useWho } from "../../../features/records/people";
import { messageOf } from "../../../lib/api";
import {
  DataGrid,
  DateField,
  Dialog,
  FormGrid,
  SelectField,
  StatusChip,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
} from "../../components";
import { ApLayout } from "./ApLayout";
import { AP, ErrorLine, minorFrom, money, today, usDate, useTenantId, useVendors } from "./shared";

/**
 * The old Payable, Pending Payment and Paid buckets. Pending Payment lists approved bills
 * with "Make Payment" (the payment form: Payment Detail and the invoices paid now).
 * Payments are recorded here after being made elsewhere; no money moves through this page.
 */

type BillWithBalance = Bill & { balance: number | null };

/** Approved bills with what is still owed on each. */
function usePayableBills(statuses: readonly string[] = PAYABLE) {
  const tenantId = useTenantId();
  return useQuery({
    queryKey: ["classic", "ap", "payable-bills", tenantId, statuses],
    retry: false,
    queryFn: async (): Promise<BillWithBalance[]> => {
      const found = await fetchBills(tenantId, { limit: 200, sort: "due_date" }, statuses);
      const balances = await Promise.all(found.rows.map((bill) => fetchBillBalance(tenantId, bill.id).catch(() => null)));
      return found.rows.map((bill, index) => ({ ...bill, balance: balances[index] ?? null }));
    },
  });
}

/* ---------- Payable ---------- */

interface PayableLine {
  bill: Bill;
  line: Bill["lines"][number];
  links: OrderLink[];
}

/** Whom a bill line is for: its linked orders' contacts, else the patient typed from the
 *  invoice. */
function patientOf(row: PayableLine): string {
  const linked = [...new Set(row.links.map((link) => link.patient_name).filter(Boolean))];
  if (linked.length) return linked.join(", ");
  const typed = row.bill.patient;
  return typed ? [typed.first_name, typed.last_name].filter(Boolean).join(" ") : "";
}

const joined = (values: string[]) => [...new Set(values.filter(Boolean))].join(", ");

export function ApPayable() {
  const navigate = useNavigate();
  const tenantId = useTenantId();
  const vendors = useVendors();
  const bills = usePayableBills(["approved"]);
  const billIds = (bills.data ?? []).map((bill) => bill.id);
  const links = useQuery({
    queryKey: ["classic", "ap", "payable-links", tenantId, billIds],
    enabled: billIds.length > 0,
    retry: false,
    queryFn: () => fetchLinksOfBills(tenantId, billIds).catch(() => [] as OrderLink[]),
  });
  const rows: PayableLine[] = (bills.data ?? []).flatMap((bill) =>
    bill.lines.map((line) => ({ bill, line, links: (links.data ?? []).filter((link) => link.bill_line_id === line.id) })),
  );
  const columns: GridColumn<PayableLine>[] = [
    { id: "number", header: "Payable No", value: (row) => `${row.bill.invoice_number}-${row.line.line_no}` },
    { id: "claim", header: "Claim No", value: (row) => joined(row.links.map((link) => link.claim_numbers?.[0] ?? "")) },
    { id: "facility", header: "Facility", value: (row) => vendors.name(row.bill.vendor_id) },
    { id: "status", header: "Payable Status", value: (row) => BILL_STATUS[row.bill.status] ?? row.bill.status, cell: (row) => <StatusChip status={row.bill.status} label={BILL_STATUS[row.bill.status] ?? row.bill.status} /> },
    { id: "patient", header: "Patient Name", value: patientOf },
    { id: "description", header: "Description", value: (row) => row.line.description },
    { id: "quantity", header: "Qty", align: "right", value: (row) => row.line.quantity },
    { id: "amount", header: "Contracted($)", align: "right", value: (row) => row.line.amount, cell: (row) => money(row.line.amount, row.bill.currency) },
    { id: "order", header: "Order #", value: (row) => joined(row.links.map((link) => link.order_number)) },
    { id: "order_type", header: "Order Type", hidden: true, value: (row) => joined(row.links.map((link) => link.order_type ?? "")) },
    { id: "created_at", header: "Created On", value: (row) => usDate(row.bill.created_at) },
  ];
  return (
    <ApLayout>
      <DataGrid
        label="Payable"
        columns={columns}
        rows={rows}
        loading={bills.isPending}
        error={bills.error ? messageOf(bills.error) : undefined}
        rowKey={(row) => row.line.id}
        onRowClick={(row) => void navigate(`${AP}/bills/${row.bill.id}`)}
        storageKey="ap-payable"
        exportName="payable"
      />
    </ApLayout>
  );
}

/* ---------- Pending Payment and the payment form ---------- */

interface PayLine {
  bill: BillWithBalance;
  amount: string;
}

function AddInvoice({ vendorId, already, bills, onAdd, onClose }: { vendorId: string; already: string[]; bills: BillWithBalance[]; onAdd: (bills: BillWithBalance[]) => void; onClose: () => void }) {
  const [chosen, setChosen] = useState<string[]>([]);
  const rows = bills.filter((bill) => bill.vendor_id === vendorId && !already.includes(bill.id));
  return (
    <Dialog
      title="Add Invoice"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!chosen.length} onClick={() => onAdd(rows.filter((bill) => chosen.includes(bill.id)))}>
            Add
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <table className="ap-table">
        <thead>
          <tr>
            <th />
            <th>Invoice No</th>
            <th>Due Date</th>
            <th className="ap-num">Balance($)</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((bill) => (
            <tr key={bill.id}>
              <td>
                <input
                  type="checkbox"
                  aria-label={`Choose invoice ${bill.invoice_number}`}
                  checked={chosen.includes(bill.id)}
                  onChange={() => setChosen(chosen.includes(bill.id) ? chosen.filter((id) => id !== bill.id) : [...chosen, bill.id])}
                />
              </td>
              <td>{bill.invoice_number}</td>
              <td>{usDate(bill.due_date)}</td>
              <td className="ap-num">{money(bill.balance, bill.currency)}</td>
            </tr>
          ))}
          {!rows.length ? (
            <tr>
              <td colSpan={4}>No other approved invoices for this facility.</td>
            </tr>
          ) : null}
        </tbody>
      </table>
    </Dialog>
  );
}

function PaymentForm({ start, bills, onDone, onCancel }: { start: BillWithBalance[]; bills: BillWithBalance[]; onDone: () => void; onCancel: () => void }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const vendors = useVendors();
  const [paidOn, setPaidOn] = useState(today());
  const [method, setMethod] = useState<PaymentInput["method"]>("check");
  const [reference, setReference] = useState("");
  const [comments, setComments] = useState("");
  const [lines, setLines] = useState<PayLine[]>(start.map((bill) => ({ bill, amount: ((bill.balance ?? 0) / 100).toFixed(2) })));
  const [open, setOpen] = useState<string[]>([]);
  const [adding, setAdding] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const vendorId = lines[0]?.bill.vendor_id ?? "";
  const currency = lines[0]?.bill.currency ?? "USD";
  const total = lines.reduce((sum, line) => sum + (minorFrom(line.amount) ?? 0), 0);

  const save = async () => {
    const found: Record<string, string> = {};
    if (!reference.trim()) found.reference = "Check No./Ref. No. is Required";
    if (!paidOn) found.date = "Payment Date is required.";
    if (!lines.length) found.lines = "Add the invoices this payment is for.";
    lines.forEach((line) => {
      const amount = minorFrom(line.amount);
      if (amount === null || amount < 0) found.lines = `The amount for invoice ${line.bill.invoice_number} is not an amount.`;
      else if (line.bill.balance !== null && amount > line.bill.balance) found.lines = `Invoice ${line.bill.invoice_number} owes only ${money(line.bill.balance, currency)}.`;
    });
    setErrors(found);
    if (Object.keys(found).length) return;
    setBusy(true);
    setError("");
    try {
      await recordPayment(tenantId, { vendor_id: vendorId, paid_on: paidOn, method, reference, currency, comments, lines: lines.map((line) => ({ bill_id: line.bill.id, amount: minorFrom(line.amount) ?? 0 })) });
      toast.success("Payment saved successfully.");
      onDone();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="ap-detail" aria-label="Payment Detail">
      <h3>Payment Detail</h3>
      <FormGrid>
        <DateField label="Payment Date" required value={paidOn} error={errors.date} onChange={(event) => setPaidOn(event.target.value)} />
        <SelectField label="Payment Type" options={Object.entries(METHOD).map(([value, label]) => ({ value, label }))} value={method} onChange={(event) => setMethod(event.target.value as PaymentInput["method"])} />
        <TextField label="Check No./Ref. No." required value={reference} error={errors.reference} onChange={(event) => setReference(event.target.value)} />
        <TextField label="Status" disabled value="Paid" hint="A payment is recorded once it is made." />
        <TextField label="Total Payment Amount($)" disabled value={money(total, currency)} />
      </FormGrid>
      <TextArea label="Comments" value={comments} maxLength={1000} onChange={(event) => setComments(event.target.value)} />
      <p>Record a payment made outside this system. No money is sent from here.</p>
      <h3>
        Invoice Detail{" "}
        <button type="button" className="cc-icon-button" aria-label="Add New" title="Add New" disabled={!vendorId} onClick={() => setAdding(true)}>
          <PlusCircle size={16} aria-hidden />
        </button>
      </h3>
      <table className="ap-table">
        <thead>
          <tr>
            <th />
            <th>Facility</th>
            <th>Invoice No</th>
            <th className="ap-num">Invoice($)</th>
            <th className="ap-num">Approved($)</th>
            <th className="ap-num">Paid To Date($)</th>
            <th className="ap-num">Balance($)</th>
            <th>Paying Now($)</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((line, index) => {
            const expanded = open.includes(line.bill.id);
            const paid = line.bill.balance === null ? null : line.bill.total - line.bill.balance;
            return [
              <tr key={line.bill.id}>
                <td>
                  <button type="button" className="cc-icon-button" aria-label={expanded ? "Collapse" : "Expand"} onClick={() => setOpen(expanded ? open.filter((id) => id !== line.bill.id) : [...open, line.bill.id])}>
                    {expanded ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
                  </button>
                </td>
                <td>{vendors.name(line.bill.vendor_id)}</td>
                <td>{line.bill.invoice_number}</td>
                <td className="ap-num">{money(line.bill.total, currency)}</td>
                <td className="ap-num">{money(line.bill.total, currency)}</td>
                <td className="ap-num">{money(paid, currency)}</td>
                <td className="ap-num">{money(line.bill.balance, currency)}</td>
                <td>
                  <input
                    aria-label={`Paying now for invoice ${line.bill.invoice_number}`}
                    inputMode="decimal"
                    value={line.amount}
                    onChange={(event) => setLines(lines.map((item, at) => (at === index ? { ...item, amount: event.target.value } : item)))}
                  />
                </td>
                <td>
                  <button type="button" className="cc-icon-button" aria-label={`Delete invoice ${line.bill.invoice_number}`} title="Delete" onClick={() => setLines(lines.filter((_, at) => at !== index))}>
                    <Trash2 size={16} aria-hidden />
                  </button>
                </td>
              </tr>,
              expanded ? (
                <tr key={`${line.bill.id}-lines`}>
                  <td />
                  <td colSpan={8}>
                    {line.bill.lines.map((item) => (
                      <div key={item.id}>
                        {item.line_no}. {item.description} x {item.quantity}: {money(item.amount, currency)}
                      </div>
                    ))}
                  </td>
                </tr>
              ) : null,
            ];
          })}
        </tbody>
      </table>
      <ErrorLine text={errors.lines ?? ""} />
      <ErrorLine text={error} />
      <div className="ap-actions">
        <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void save()}>
          Save &amp; Post
        </button>
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onCancel}>
          Cancel
        </button>
      </div>
      {adding ? (
        <AddInvoice
          vendorId={vendorId}
          bills={bills}
          already={lines.map((line) => line.bill.id)}
          onClose={() => setAdding(false)}
          onAdd={(added) => {
            setLines([...lines, ...added.map((bill) => ({ bill, amount: ((bill.balance ?? 0) / 100).toFixed(2) }))]);
            setAdding(false);
          }}
        />
      ) : null}
    </section>
  );
}

export function ApPayment() {
  const vendors = useVendors();
  const access = useClassicAccess();
  const [params, setParams] = useSearchParams();
  const bills = usePayableBills();
  const [chosen, setChosen] = useState<string[]>([]);
  const [paying, setPaying] = useState<BillWithBalance[] | null>(null);
  const [error, setError] = useState("");
  const rows = bills.data ?? [];
  const preset = params.get("pay");
  const start = paying ?? (preset ? rows.filter((bill) => bill.id === preset) : null);

  const columns: GridColumn<BillWithBalance>[] = [
    {
      id: "__choose",
      header: "",
      width: 40,
      sortable: false,
      filter: false,
      value: () => "",
      cell: (bill) => (
        <input
          type="checkbox"
          aria-label={`Choose invoice ${bill.invoice_number}`}
          checked={chosen.includes(bill.id)}
          onClick={(event) => event.stopPropagation()}
          onChange={() => setChosen(chosen.includes(bill.id) ? chosen.filter((id) => id !== bill.id) : [...chosen, bill.id])}
        />
      ),
    },
    { id: "status", header: "Status", value: (bill) => BILL_STATUS[bill.status] ?? bill.status, cell: (bill) => <StatusChip status={bill.status} label={BILL_STATUS[bill.status] ?? bill.status} /> },
    { id: "type", header: "Type", value: () => "Invoice" },
    { id: "invoice_number", header: "Ref No" },
    { id: "facility", header: "Facility", value: (bill) => vendors.name(bill.vendor_id) },
    { id: "bill_date", header: "Date", value: (bill) => usDate(bill.bill_date) },
    { id: "due_date", header: "Due Date", value: (bill) => usDate(bill.due_date) },
    { id: "total", header: "Amount($)", align: "right", value: (bill) => bill.total, cell: (bill) => money(bill.total, bill.currency) },
    { id: "approved", header: "Approved($)", align: "right", value: (bill) => bill.total, cell: (bill) => money(bill.total, bill.currency) },
    { id: "paid", header: "Paid To Date($)", align: "right", value: (bill) => (bill.balance === null ? null : bill.total - bill.balance), cell: (bill) => money(bill.balance === null ? null : bill.total - bill.balance, bill.currency) },
    { id: "balance", header: "Balance($)", align: "right", value: (bill) => bill.balance, cell: (bill) => money(bill.balance, bill.currency) },
    { id: "scheduled_on", header: "Scheduled", hidden: true, value: (bill) => usDate(bill.scheduled_on) },
  ];

  const makePayment = () => {
    const picked = rows.filter((bill) => chosen.includes(bill.id));
    if (new Set(picked.map((bill) => bill.vendor_id)).size > 1) {
      setError("A payment goes to one facility. Choose the invoices of one facility.");
      return;
    }
    setError("");
    setPaying(picked);
  };

  if (start && start.length) {
    return (
      <ApLayout>
        <PaymentForm
          start={start}
          bills={rows}
          onCancel={() => {
            setPaying(null);
            setParams({}, { replace: true });
          }}
          onDone={() => {
            setPaying(null);
            setChosen([]);
            setParams({}, { replace: true });
            void bills.refetch();
          }}
        />
      </ApLayout>
    );
  }
  return (
    <ApLayout>
      <DataGrid
        label="Pending Payment"
        columns={columns}
        rows={rows}
        loading={bills.isPending}
        error={bills.error ? messageOf(bills.error) : undefined}
        rowKey={(bill) => bill.id}
        storageKey="ap-pending-payment"
        exportName="pending-payment"
      />
      <ErrorLine text={error} />
      {access.canWrite("payables.pay") ? (
        <div className="ap-actions">
          <button type="button" className="cc-btn cc-btn-accent" disabled={!chosen.length} onClick={makePayment}>
            Make Payment
          </button>
        </div>
      ) : null}
    </ApLayout>
  );
}

/* ---------- Paid ---------- */

function PaymentSummary({ payment, onClose, onVoided }: { payment: Payment; onClose: () => void; onVoided: () => void }) {
  const tenantId = useTenantId();
  const vendors = useVendors();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const [reason, setReason] = useState("");
  const [voiding, setVoiding] = useState(false);
  const [error, setError] = useState("");
  const who = useWho();
  const bills = useQuery({
    queryKey: ["classic", "ap", "vendor-bills", tenantId, payment.vendor_id],
    retry: false,
    queryFn: () => fetchBills(tenantId, { vendor_id: payment.vendor_id, limit: 200 }),
  });
  const billOf = (id: string) => bills.data?.rows.find((bill) => bill.id === id);
  return (
    <Dialog
      title="Payment Detail"
      onClose={onClose}
      width={760}
      actions={
        <>
          {access.canWrite("payables.pay") && !payment.voided_at ? (
            voiding ? (
              <button
                type="button"
                className="cc-btn cc-btn-warn"
                disabled={!reason.trim()}
                onClick={() =>
                  void voidPayment(tenantId, payment.id, reason)
                    .then(() => {
                      toast.success("Payment voided.");
                      onVoided();
                    })
                    .catch((caught: unknown) => setError(messageOf(caught)))
                }
              >
                Void Payment
              </button>
            ) : (
              <button type="button" className="cc-btn cc-btn-warn" onClick={() => setVoiding(true)}>
                Void
              </button>
            )
          ) : null}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <dl className="ap-facts">
        <div><dt>Payment Date</dt><dd>{usDate(payment.paid_on)}</dd></div>
        <div><dt>Payment Type</dt><dd>{METHOD[payment.method] ?? payment.method}</dd></div>
        <div><dt>Check No./Ref. No.</dt><dd>{payment.reference}</dd></div>
        <div><dt>Payment No</dt><dd>{payment.id.slice(0, 8).toUpperCase()}</dd></div>
        <div><dt>Total Payment Amount($)</dt><dd>{money(payment.total, payment.currency)}</dd></div>
        <div><dt>Status</dt><dd>{payment.voided_at ? `Voided: ${payment.void_reason}` : "Paid"}</dd></div>
        <div><dt>Payment By</dt><dd>{who(payment.recorded_by)}</dd></div>
        <div><dt>Comments</dt><dd>{payment.comments ?? ""}</dd></div>
      </dl>
      <h3>Invoice Detail</h3>
      <table className="ap-table">
        <thead>
          <tr>
            <th>Facility</th>
            <th>Invoice No</th>
            <th className="ap-num">Invoice($)</th>
            <th className="ap-num">Paying Now($)</th>
          </tr>
        </thead>
        <tbody>
          {payment.lines.map((line) => (
            <tr key={line.bill_id}>
              <td>{vendors.name(payment.vendor_id)}</td>
              <td>{billOf(line.bill_id)?.invoice_number ?? ""}</td>
              <td className="ap-num">{money(billOf(line.bill_id)?.total, payment.currency)}</td>
              <td className="ap-num">{money(line.amount, payment.currency)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {voiding ? <TextField label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} /> : null}
      <ErrorLine text={error} />
    </Dialog>
  );
}

interface PaidInvoice {
  payment: Payment;
  bill_id: string;
  amount: number;
}

export function ApPaid() {
  const tenantId = useTenantId();
  const vendors = useVendors();
  const who = useWho();
  const [invoiceView, setInvoiceView] = useState(false);
  const [open, setOpen] = useState<Payment | null>(null);
  const payments = useQuery({ queryKey: ["classic", "ap", "payments", tenantId], retry: false, queryFn: () => fetchPayments(tenantId, { limit: 200 }) });
  const bills = useQuery({ queryKey: ["classic", "ap", "paid-bills", tenantId], enabled: invoiceView, retry: false, queryFn: () => fetchBills(tenantId, { limit: 200 }, ["approved", "scheduled", "paid"]) });
  const rows = payments.data?.rows ?? [];
  const status = (payment: Payment) => (payment.voided_at ? "Void" : "Paid");
  const paymentColumns: GridColumn<Payment>[] = [
    { id: "status", header: "Status", value: status, cell: (payment) => <StatusChip status={payment.voided_at ? "void" : "paid"} label={status(payment)} /> },
    { id: "id", header: "Payment ID", value: (payment) => payment.id.slice(0, 8).toUpperCase() },
    { id: "facility", header: "Facility", value: (payment) => vendors.name(payment.vendor_id) },
    { id: "paid_on", header: "Payment Date", value: (payment) => usDate(payment.paid_on) },
    { id: "total", header: "Paid($)", align: "right", value: (payment) => payment.total, cell: (payment) => money(payment.total, payment.currency) },
    { id: "method", header: "Payment Method", value: (payment) => METHOD[payment.method] ?? payment.method },
    { id: "reference", header: "Reference No" },
    { id: "by", header: "Payment By", value: (payment) => who(payment.recorded_by) },
  ];
  const invoiceRows: PaidInvoice[] = rows.flatMap((payment) => payment.lines.map((line) => ({ payment, bill_id: line.bill_id, amount: line.amount })));
  const invoiceNo = (id: string) => bills.data?.rows.find((bill) => bill.id === id)?.invoice_number ?? "";
  const invoiceColumns: GridColumn<PaidInvoice>[] = [
    { id: "status", header: "Status", value: (row) => status(row.payment) },
    { id: "id", header: "Payment ID", value: (row) => row.payment.id.slice(0, 8).toUpperCase() },
    { id: "invoice", header: "Invoice No", value: (row) => invoiceNo(row.bill_id) },
    { id: "facility", header: "Facility", value: (row) => vendors.name(row.payment.vendor_id) },
    { id: "paid_on", header: "Payment Date", value: (row) => usDate(row.payment.paid_on) },
    { id: "amount", header: "Payment($)", align: "right", value: (row) => row.amount, cell: (row) => money(row.amount, row.payment.currency) },
    { id: "method", header: "Payment Method", value: (row) => METHOD[row.payment.method] ?? row.payment.method },
    { id: "reference", header: "Reference No", value: (row) => row.payment.reference },
    { id: "by", header: "Payment By", value: (row) => who(row.payment.recorded_by) },
  ];
  return (
    <ApLayout>
      <label className="cc-check">
        <input type="checkbox" role="switch" checked={invoiceView} onChange={(event) => setInvoiceView(event.target.checked)} />
        <span>Switch to Invoice View</span>
      </label>
      {invoiceView ? (
        <DataGrid
          label="Paid invoices"
          columns={invoiceColumns}
          rows={invoiceRows}
          loading={payments.isPending}
          error={payments.error ? messageOf(payments.error) : undefined}
          rowKey={(row) => `${row.payment.id}-${row.bill_id}`}
          onRowClick={(row) => setOpen(row.payment)}
          storageKey="ap-paid-invoices"
          exportName="paid-invoices"
        />
      ) : (
        <DataGrid
          label="Paid"
          columns={paymentColumns}
          rows={rows}
          loading={payments.isPending}
          error={payments.error ? messageOf(payments.error) : undefined}
          rowKey={(payment) => payment.id}
          onRowClick={setOpen}
          storageKey="ap-paid"
          exportName="paid"
        />
      )}
      {open ? (
        <PaymentSummary
          payment={open}
          onClose={() => setOpen(null)}
          onVoided={() => {
            setOpen(null);
            void payments.refetch();
          }}
        />
      ) : null}
    </ApLayout>
  );
}
