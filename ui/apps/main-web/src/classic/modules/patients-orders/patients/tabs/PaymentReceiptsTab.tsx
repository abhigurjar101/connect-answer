import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PlusCircle } from "lucide-react";
import { useState } from "react";

import { useWorkspace } from "../../../../../app/WorkspaceContext";
import {
  addRequest,
  fetchPayments,
  fetchRefunds,
  fetchRequests,
  MANUAL_METHOD,
  METHOD,
  PAYMENT_SOURCE,
  recordPayment,
  refundPayment,
  REQUEST_STATUS,
  type ManualMethod,
  type Payment,
  type PaymentRequest,
} from "../../../../../features/billing/api";
import type { Contact } from "../../../../../features/contacts/api";
import { messageOf } from "../../../../../lib/api";
import { DataGrid, Dialog, FormGrid, LoadState, SelectField, TextArea, TextField, useClassicAccess, useClassicToast, type GridColumn } from "../../../../components";
import { mdyTime, money } from "../../shared/format";
import { useBranches } from "../../shared/lookups";

/**
 * The old Payment Receipt tab: "Payment Receipts" with Add Payment Receipt, each receipt's
 * audit (its refunds), and the old credit card dialog, which in the new product asks the
 * payment provider for a link: the screen never takes card or bank details. Both dialogs
 * book the payment to the branch chosen (Payment Branch), the patient's own by default.
 */

const cents = (text: string) => Math.round(Number(text) * 100);

export function PaymentReceiptDialog({ contactId, branchId = null, onClose, onSaved }: { contactId: string; branchId?: string | null; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const branches = useBranches();
  const [branch, setBranch] = useState(branchId ?? "");
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState<ManualMethod>("check");
  const [reference, setReference] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const save = useMutation({
    mutationFn: () => recordPayment(tenant.id, { contact_id: contactId, amount_cents: cents(amount), method, reference: reference.trim(), note: note.trim(), branch_id: branch || null }),
    onSuccess: () => {
      toast.success("Payment receipt saved successfully.");
      onSaved();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Payment Receipt"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="cc-btn"
            disabled={save.isPending}
            onClick={() => {
              if (!(Number(amount) > 0)) {
                setError("Amount must be more than zero.");
                return;
              }
              if (method === "check" && !reference.trim()) {
                setError("Check Number is required.");
                return;
              }
              save.mutate();
            }}
          >
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Amount ($)" required type="number" min={0} step="0.01" value={amount} onChange={(event) => setAmount(event.target.value)} />
        <SelectField
          label="Payment Method"
          required
          options={Object.entries(MANUAL_METHOD).map(([value, label]) => ({ value, label }))}
          value={method}
          onChange={(event) => setMethod(event.target.value as ManualMethod)}
        />
        <TextField label={method === "check" ? "Check Number" : "Reference"} required={method === "check"} value={reference} onChange={(event) => setReference(event.target.value)} />
        <SelectField label="Payment Branch" options={branches.options} placeholder="Select" value={branch} onChange={(event) => setBranch(event.target.value)} />
      </FormGrid>
      <TextArea label="Notes" rows={2} value={note} onChange={(event) => setNote(event.target.value)} />
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
    </Dialog>
  );
}

/** The old "Payment" (credit card) dialog: Amount to Pay, then a link from the payment provider. */
export function CollectPaymentDialog({ contactId, branchId = null, onClose, onSaved }: { contactId: string; branchId?: string | null; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const branches = useBranches();
  const [branch, setBranch] = useState(branchId ?? "");
  const [amount, setAmount] = useState("");
  const [description, setDescription] = useState("");
  const [link, setLink] = useState<PaymentRequest | null>(null);
  const save = useMutation({
    mutationFn: () => addRequest(tenant.id, { contact_id: contactId, amount_cents: cents(amount), description: description.trim(), branch_id: branch || null }),
    onSuccess: (found) => {
      toast.success("Payment link created successfully.");
      setLink(found);
      onSaved();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Payment"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
          {link ? null : (
            <button type="button" className="cc-btn" disabled={!(Number(amount) > 0) || save.isPending} onClick={() => save.mutate()}>
              Pay Now
            </button>
          )}
        </>
      }
    >
      <FormGrid>
        <TextField label="Amount to Pay" required type="number" min={0} step="0.01" value={amount} disabled={Boolean(link)} onChange={(event) => setAmount(event.target.value)} />
        <TextField label="Description" value={description} disabled={Boolean(link)} onChange={(event) => setDescription(event.target.value)} />
        <SelectField label="Payment Branch" options={branches.options} placeholder="Select" value={branch} disabled={Boolean(link)} onChange={(event) => setBranch(event.target.value)} />
      </FormGrid>
      <p className="pt-muted">Card and bank payments are taken on the payment provider&apos;s page; this screen never asks for card or account numbers.</p>
      {link ? (
        <p>
          Payment link:{" "}
          <a href={link.url} target="_blank" rel="noreferrer">
            {link.url}
          </a>
        </p>
      ) : null}
    </Dialog>
  );
}

function RefundsDialog({ payment, canRefund, onClose, onSaved }: { payment: Payment; canRefund: boolean; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const refunds = useQuery({ queryKey: ["classic", "po", "refunds", tenant.id, payment.id], retry: false, queryFn: () => fetchRefunds(tenant.id, payment.id) });
  const refund = useMutation({
    mutationFn: () => refundPayment(tenant.id, payment.id, cents(amount), reason.trim()),
    onSuccess: () => {
      toast.success("Refund saved successfully.");
      void refunds.refetch();
      onSaved();
      setAmount("");
      setReason("");
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Payment Receipt Audit"
      onClose={onClose}
      actions={
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
          Close
        </button>
      }
    >
      <dl className="po-facts">
        <div>
          <dt>Amount</dt>
          <dd>{money(payment.amount_cents)}</dd>
        </div>
        <div>
          <dt>Received</dt>
          <dd>{mdyTime(payment.received_at)}</dd>
        </div>
        <div>
          <dt>Refunded</dt>
          <dd>{money(payment.refunded_cents)}</dd>
        </div>
      </dl>
      <LoadState loading={refunds.isPending} error={refunds.error}>
        <table className="pt-table">
          <thead>
            <tr>
              <th>Date</th>
              <th>Amount</th>
              <th>Reason</th>
              <th>Reference</th>
            </tr>
          </thead>
          <tbody>
            {(refunds.data ?? []).map((row) => (
              <tr key={row.id}>
                <td>{mdyTime(row.created_at)}</td>
                <td>{money(row.amount_cents)}</td>
                <td>{row.reason}</td>
                <td>{row.provider_ref}</td>
              </tr>
            ))}
            {refunds.data?.length === 0 ? (
              <tr>
                <td colSpan={4}>No refunds.</td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </LoadState>
      {canRefund && payment.amount_cents > payment.refunded_cents ? (
        <>
          <div className="po-section-title">Refund</div>
          <FormGrid>
            <TextField label="Amount ($)" type="number" min={0} step="0.01" value={amount} onChange={(event) => setAmount(event.target.value)} />
            <TextField label="Reason" value={reason} onChange={(event) => setReason(event.target.value)} />
          </FormGrid>
          <button type="button" className="cc-btn cc-btn-warn" disabled={!(Number(amount) > 0) || !reason.trim() || refund.isPending} onClick={() => refund.mutate()}>
            Refund
          </button>
        </>
      ) : null}
    </Dialog>
  );
}

export function PaymentReceiptsTab({ contact }: { contact: Contact }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const client = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [collecting, setCollecting] = useState(false);
  const [audit, setAudit] = useState<Payment | null>(null);
  const branchNames = useBranches();
  const payments = useQuery({ queryKey: ["classic", "po", "payments", tenant.id, contact.id], retry: false, queryFn: () => fetchPayments(tenant.id, { contact_id: contact.id, limit: 200 }) });
  const requests = useQuery({ queryKey: ["classic", "po", "pay-requests", tenant.id, contact.id], retry: false, queryFn: () => fetchRequests(tenant.id, { contact_id: contact.id, limit: 100 }) });
  const refresh = () => void client.invalidateQueries({ queryKey: ["classic", "po"] });
  const canPost = access.canWrite("billing.payments.post");
  const columns: GridColumn<Payment>[] = [
    { id: "received_at", header: "Date", value: (row) => row.received_at, cell: (row) => mdyTime(row.received_at) },
    { id: "amount_cents", header: "Amount($)", value: (row) => row.amount_cents / 100, cell: (row) => money(row.amount_cents), align: "right" },
    { id: "method", header: "Payment Method", value: (row) => METHOD[row.method] ?? row.method },
    { id: "source", header: "Source", value: (row) => PAYMENT_SOURCE[row.source] ?? row.source },
    { id: "provider_ref", header: "Reference" },
    { id: "branch_id", header: "Payment Branch", value: (row) => branchNames.nameOf(row.branch_id) },
    { id: "refunded_cents", header: "Refunded($)", value: (row) => row.refunded_cents / 100, cell: (row) => money(row.refunded_cents), align: "right" },
    { id: "deposit_id", header: "Deposit", value: (row) => (row.deposit_id ? "Yes" : "No") },
    { id: "note", header: "Notes" },
    {
      id: "audit",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setAudit(row)}>
          Audit
        </button>
      ),
    },
  ];
  const requestColumns: GridColumn<PaymentRequest>[] = [
    { id: "created_at", header: "Date", value: (row) => row.created_at, cell: (row) => mdyTime(row.created_at) },
    { id: "amount_cents", header: "Amount($)", value: (row) => row.amount_cents / 100, cell: (row) => money(row.amount_cents), align: "right" },
    { id: "description", header: "Description" },
    { id: "status", header: "Status", value: (row) => REQUEST_STATUS[row.status] ?? row.status },
  ];
  return (
    <div>
      <section className="po-panel" aria-label="Payment Receipts">
        <div className="po-panel-head" style={{ display: "flex" }}>
          <span>Payment Receipts</span>
          <span style={{ flex: 1 }} />
          {canPost ? (
            <>
              <button type="button" className="cc-btn po-small" onClick={() => setCollecting(true)}>
                Collect Payment
              </button>
              <button type="button" className="cc-icon-button" aria-label="Add Payment Receipt" title="Add Payment Receipt" onClick={() => setAdding(true)}>
                <PlusCircle size={20} aria-hidden />
              </button>
            </>
          ) : null}
        </div>
        <div className="po-panel-body">
          <LoadState loading={payments.isPending} error={payments.error} onRetry={() => void payments.refetch()}>
            <DataGrid label="Payment Receipts" columns={columns} rows={payments.data?.rows ?? []} rowKey={(row) => row.id} storageKey="classic.patient.payments" />
          </LoadState>
        </div>
      </section>
      <section className="po-panel" aria-label="Payment Requests">
        <div className="po-panel-head">Payment Requests</div>
        <div className="po-panel-body">
          <LoadState loading={requests.isPending} error={requests.error}>
            <DataGrid label="Payment Requests" columns={requestColumns} rows={requests.data?.rows ?? []} rowKey={(row) => row.id} defaultPageSize={10} />
          </LoadState>
        </div>
      </section>
      {adding ? <PaymentReceiptDialog contactId={contact.id} branchId={contact.branch_id} onClose={() => setAdding(false)} onSaved={refresh} /> : null}
      {collecting ? <CollectPaymentDialog contactId={contact.id} branchId={contact.branch_id} onClose={() => setCollecting(false)} onSaved={refresh} /> : null}
      {audit ? <RefundsDialog payment={audit} canRefund={access.canWrite("billing.payments.refund")} onClose={() => setAudit(null)} onSaved={refresh} /> : null}
    </div>
  );
}
