import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { useSearchParams } from "react-router";

import { useSession } from "../../../app/session";
import { fetchAccount, fetchInvoice, fetchInvoiceAmounts, fetchInvoices, fetchPayments, METHOD, PAYMENT_SOURCE, type Invoice, type Payment } from "../../../features/billing/api";
import { fetchProfile } from "../../../features/workspace/api";
import { Card, LoadState, SelectField, useClassicHeader } from "../../components";
import { money, useContacts, useOrders, usDate, useTenantId } from "./shared";

/**
 * The billing forms of the old `system-pdfs` area, as printable pages: the Patient
 * Statement (`?form=statement&invoice=`) and the Payment Receipt (`?form=receipt&payment=`).
 * Without a record the page lets the person choose one. "Print" uses the browser's print,
 * which hides the shell.
 */

const FORMS = [
  { value: "statement", label: "Patient Statement" },
  { value: "receipt", label: "Payment Receipt" },
];

function useOrganization() {
  const tenantId = useTenantId();
  return useQuery({ queryKey: ["classic", "billing", "profile", tenantId], retry: false, staleTime: 5 * 60_000, queryFn: () => fetchProfile(tenantId).catch(() => null) }).data;
}

function PrintBar() {
  return (
    <div className="cb-footer cb-no-print">
      <button type="button" className="cc-btn cc-btn-accent" onClick={() => window.print()}>
        Print
      </button>
    </div>
  );
}

export function StatementForm({ invoice }: { invoice: Invoice }) {
  const tenantId = useTenantId();
  const organization = useOrganization();
  const contacts = useContacts([invoice.contact_id]);
  const contact = contacts.get(invoice.contact_id);
  const account = useQuery({ queryKey: ["classic", "billing", "account", tenantId, invoice.contact_id], retry: false, queryFn: () => fetchAccount(tenantId, invoice.contact_id).catch(() => null) });
  const due = invoice.status === "open" ? invoice.total_cents : 0;
  const amounts = useQuery({
    queryKey: ["classic", "billing", "invoice-amounts", tenantId, invoice.id],
    retry: false,
    queryFn: () => fetchInvoiceAmounts(tenantId, invoice.id).catch(() => []),
  });
  const byLine = new Map((amounts.data ?? []).map((line) => [line.number, line]));
  const orders = useOrders((amounts.data ?? []).map((line) => line.order_id));
  const cell = (cents: number | undefined) => (cents === undefined ? "" : money(cents, invoice.currency));
  return (
    <>
      <PrintBar />
      <article className="cb-paper" aria-label="Patient Statement">
        <div className="cb-paper-head">
          <div>
            <h2>Patient Statement</h2>
            <p>
              Statement No: {invoice.number}
              <br />
              Statement Date: {usDate(invoice.issued_on)}
              <br />
              Due Date: {usDate(invoice.due_on)}
            </p>
          </div>
          <div>
            <strong>From</strong>
            <br />
            {organization?.legal_name ?? ""}
            <br />
            {organization ? [organization.address.line1, organization.address.line2].filter(Boolean).join(", ") : ""}
            <br />
            {organization ? [organization.address.city, organization.address.state, organization.address.postal_code].filter(Boolean).join(", ") : ""}
          </div>
          <div>
            <strong>Bill To</strong>
            <br />
            {contacts.name(invoice.contact_id)}
            <br />
            {contact ? [contact.address, contact.address2].filter(Boolean).join(", ") : ""}
            <br />
            {contact ? [contact.city, contact.state, contact.zip].filter(Boolean).join(", ") : ""}
          </div>
        </div>
        <table>
          <thead>
            <tr>
              <th>Date of Service</th>
              <th>Claim No</th>
              <th>Visit ID</th>
              <th>Description</th>
              <th className="cb-num">Charge ($)</th>
              <th className="cb-num">Insurance Payment ($)</th>
              <th className="cb-num">Insurance Adjustment ($)</th>
              <th className="cb-num">Patient Payment ($)</th>
              <th className="cb-num">Patient Adjustment ($)</th>
              <th className="cb-num">Balance ($)</th>
            </tr>
          </thead>
          <tbody>
            {invoice.lines.map((line) => {
              const found = byLine.get(line.number);
              return (
                <tr key={line.number}>
                  <td>{usDate(line.service_from)}</td>
                  <td>{found?.claim_number ?? ""}</td>
                  <td>{orders.get(found?.order_id)?.number ?? ""}</td>
                  <td>{line.description}</td>
                  <td className="cb-num">{money(line.amount_cents, invoice.currency)}</td>
                  <td className="cb-num">{cell(found?.insurance_paid_cents)}</td>
                  <td className="cb-num">{cell(found?.insurance_adjusted_cents)}</td>
                  <td className="cb-num">{cell(found?.patient_paid_cents)}</td>
                  <td className="cb-num">{cell(found?.patient_adjusted_cents)}</td>
                  <td className="cb-num">{money(found ? found.balance_cents : line.amount_cents, invoice.currency)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p style={{ textAlign: "right" }}>
          <strong>Balance Due Total ($): {money(due, invoice.currency)}</strong>
        </p>
        <h3>Account Summary</h3>
        <table>
          <tbody>
            <tr>
              <th>Total Charge ($)</th>
              <td className="cb-num">{money(invoice.total_cents, invoice.currency)}</td>
              <th>Total Balance ($)</th>
              <td className="cb-num">{account.data ? money(account.data.balance_cents, account.data.currency) : ""}</td>
            </tr>
            <tr>
              <th>Patient Credit ($)</th>
              <td className="cb-num">{account.data ? money(account.data.on_account_cents, account.data.currency) : ""}</td>
              <th>Payment Due ($)</th>
              <td className="cb-num">{money(due, invoice.currency)}</td>
            </tr>
          </tbody>
        </table>
      </article>
    </>
  );
}

export function ReceiptForm({ payment }: { payment: Payment }) {
  const contacts = useContacts([payment.contact_id]);
  const contact = contacts.get(payment.contact_id);
  const me = useSession().session?.user;
  return (
    <>
      <PrintBar />
      <article className="cb-paper" aria-label="Payment Receipt">
        <h2>Payment Receipt</h2>
        <h3>Patient Information</h3>
        <table>
          <tbody>
            <tr>
              <th>Patient Name:</th>
              <td>{contacts.name(payment.contact_id)}</td>
              <th>Printed By:</th>
              <td>{me?.full_name ?? ""}</td>
            </tr>
            <tr>
              <th>Zip Code:</th>
              <td>{contact?.zip ?? ""}</td>
              <th>Trace No.:</th>
              <td>{payment.provider_ref}</td>
            </tr>
          </tbody>
        </table>
        <h3>Transaction Information</h3>
        <table>
          <tbody>
            <tr>
              <th>Date:</th>
              <td>{new Date(payment.received_at).toLocaleString()}</td>
              <th>Merchant ID:</th>
              <td>{payment.provider}</td>
            </tr>
            <tr>
              <th>Auth. Code:</th>
              <td />
              <th>Processed As:</th>
              <td>{PAYMENT_SOURCE[payment.source] ?? payment.source}</td>
            </tr>
            <tr>
              <th>Reference No.:</th>
              <td>{payment.provider_ref}</td>
              <th>Response Msg.:</th>
              <td>{payment.refunded_cents ? `Refunded ${money(payment.refunded_cents, payment.currency)}` : "Approved"}</td>
            </tr>
            <tr>
              <th>Payment Method:</th>
              <td>{METHOD[payment.method] ?? payment.method}</td>
              <th>Amount:</th>
              <td>{money(payment.amount_cents, payment.currency)}</td>
            </tr>
          </tbody>
        </table>
        {payment.note ? <p>{payment.note}</p> : null}
      </article>
    </>
  );
}

export function BillingForms() {
  const tenantId = useTenantId();
  const [params, setParams] = useSearchParams();
  const form = params.get("form") ?? "statement";
  const invoiceId = params.get("invoice") ?? "";
  const paymentId = params.get("payment") ?? "";
  const header = useMemo(() => ({ title: form === "receipt" ? "Payment Receipt" : "Patient Statement" }), [form]);
  useClassicHeader(header);

  const invoice = useQuery({ queryKey: ["classic", "billing", "invoice", tenantId, invoiceId], enabled: form === "statement" && Boolean(invoiceId), retry: false, queryFn: () => fetchInvoice(tenantId, invoiceId) });
  const payments = useQuery({ queryKey: ["classic", "billing", "form-payments", tenantId], enabled: form === "receipt", retry: false, queryFn: () => fetchPayments(tenantId, { limit: 200 }) });
  const invoices = useQuery({ queryKey: ["classic", "billing", "form-invoices", tenantId], enabled: form === "statement" && !invoiceId, retry: false, queryFn: () => fetchInvoices(tenantId, { limit: 200 }) });
  const invoiceRows = invoices.data?.rows ?? [];
  const paymentRows = payments.data?.rows ?? [];
  const contacts = useContacts([...invoiceRows.map((row) => row.contact_id), ...paymentRows.map((row) => row.contact_id)]);
  const payment = paymentRows.find((row) => row.id === paymentId);

  const choose = (change: Record<string, string>) => setParams({ form, ...change });

  return (
    <div>
      <Card title="Billing Forms">
        <div className="cc-form cb-no-print">
          <SelectField label="Form" options={FORMS} value={form} onChange={(event) => setParams({ form: event.target.value })} />
          {form === "statement" ? (
            <SelectField
              label="Statement"
              placeholder="Select"
              options={invoiceRows.map((row) => ({ value: row.id, label: `${row.number} ${contacts.name(row.contact_id)} ${money(row.total_cents, row.currency)}` }))}
              value={invoiceId}
              onChange={(event) => choose({ invoice: event.target.value })}
            />
          ) : (
            <SelectField
              label="Payment"
              placeholder="Select"
              options={paymentRows.map((row) => ({ value: row.id, label: `${usDate(row.received_at)} ${contacts.name(row.contact_id)} ${money(row.amount_cents, row.currency)}` }))}
              value={paymentId}
              onChange={(event) => choose({ payment: event.target.value })}
            />
          )}
        </div>
      </Card>
      {form === "statement" && invoiceId ? (
        <LoadState loading={invoice.isPending} error={invoice.error} onRetry={() => void invoice.refetch()}>
          {invoice.data ? <StatementForm invoice={invoice.data} /> : null}
        </LoadState>
      ) : null}
      {form === "receipt" && paymentId ? (
        <LoadState loading={payments.isPending} error={payments.error} onRetry={() => void payments.refetch()}>
          {payment ? <ReceiptForm payment={payment} /> : payments.data ? <p>This payment was not found.</p> : null}
        </LoadState>
      ) : null}
    </div>
  );
}
