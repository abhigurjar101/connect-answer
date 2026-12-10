import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  fetchClaim,
  fetchClaims,
  fetchPayments,
  fetchRefunds,
  fetchRemittances,
  GROUP,
  MANUAL_METHOD,
  METHOD,
  PAYMENT_SOURCE,
  postPaperPayment,
  recordPayment,
  refundPayment,
  type Claim,
  type ClaimDetail,
  type ManualMethod,
  type Payment,
  type Remittance,
} from "../../../features/billing/api";
import { addReceiptFile } from "../../../features/billing/extrasApi";
import { transferBalance } from "../../../features/billing/workApi";
import { fetchContacts, nameOf } from "../../../features/contacts/api";
import { fetchOrders } from "../../../features/orders/api";
import { messageOf } from "../../../lib/api";
import {
  DataGrid,
  DateField,
  Dialog,
  FileUpload,
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicHeader,
  useClassicToast,
  type GridColumn,
} from "../../components";
import { RemittanceView } from "./RemittanceView";
import {
  BASE,
  centsFrom,
  ClaimLink,
  ErrorLine,
  money,
  OrderLink,
  PatientLink,
  useChosen,
  choiceColumn,
  useContacts,
  useOrders,
  usePayers,
  usePolicies,
  usDate,
  useTenantId,
} from "./shared";

/**
 * The old Payment Receipt pages: the receipts (Open / Closed), "Add Payment Receipt" (from a
 * patient or an insurance, with the claims the insurance payment applies to), a patient's
 * receipt with "Refund / Void" and "Print Receipt", and an insurance receipt's payment apply
 * view.
 */

const RECEIPT_PATH = `${BASE}/paymentReceipt`;

/** One row of the receipts list: a patient payment or an insurance payment typed in. */
interface ReceiptRow {
  id: string;
  kind: "patient" | "insurance";
  number: string;
  paid_on: string;
  from: string;
  contact_id: string | null;
  payer_id: string | null;
  method: string;
  amount_cents: number;
  currency: string;
  reference: string;
  open: boolean;
  refunded_cents: number;
  /** The orders whose charges the money went to. */
  order_ids: string[];
  /** What was applied to charges. */
  applied_cents: number;
}

const fromPayment = (row: Payment): ReceiptRow => ({
  id: row.id,
  kind: "patient",
  number: row.provider_ref || row.id.slice(0, 8).toUpperCase(),
  paid_on: row.received_at,
  from: "Patient",
  contact_id: row.contact_id,
  payer_id: null,
  method: METHOD[row.method] ?? row.method,
  amount_cents: row.amount_cents,
  currency: row.currency,
  reference: row.provider_ref,
  open: !row.deposit_id,
  refunded_cents: row.refunded_cents,
  order_ids: row.order_ids ?? (row.order_id ? [row.order_id] : []),
  applied_cents: row.applied_cents ?? 0,
});

const fromRemittance = (row: Remittance): ReceiptRow => ({
  id: row.id,
  kind: "insurance",
  number: row.reference,
  paid_on: row.paid_on,
  from: "Insurance",
  contact_id: null,
  payer_id: row.payer_id,
  method: "Check",
  amount_cents: row.total_cents,
  currency: row.currency,
  reference: row.trace_number,
  open: row.status !== "posted",
  refunded_cents: 0,
  order_ids: row.order_ids ?? [],
  applied_cents: row.applied_cents ?? 0,
});

function ReceiptList({ open }: { open: boolean }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const payers = usePayers();
  const receipts = useQuery({
    queryKey: ["classic", "billing", "receipts", tenantId],
    retry: false,
    queryFn: async () => {
      const [payments, remittances] = await Promise.all([
        fetchPayments(tenantId, { limit: 200 }).then((found) => found.rows.map(fromPayment)),
        fetchRemittances(tenantId, { limit: 200 }).then((found) => found.rows.filter((row) => row.source === "manual").map(fromRemittance)),
      ]);
      return [...payments, ...remittances].sort((a, b) => b.paid_on.localeCompare(a.paid_on));
    },
  });
  const rows = (receipts.data ?? []).filter((row) => row.open === open);
  const contacts = useContacts(rows.map((row) => row.contact_id));
  const orders = useOrders(rows.flatMap((row) => row.order_ids));
  const columns: GridColumn<ReceiptRow>[] = [
    { id: "id", header: "Payment Receipt ID", hidden: true },
    { id: "number", header: "Payment Receipt No." },
    {
      id: "order",
      header: "Order #",
      value: (row) => row.order_ids.map((id) => orders.get(id)?.number ?? "").join(", "),
      cell: (row) => (
        <>
          {row.order_ids.map((id, index) => (
            <span key={id}>
              {index ? ", " : ""}
              <OrderLink id={id} orders={orders} />
            </span>
          ))}
        </>
      ),
    },
    { id: "paid_on", header: "Payment Date", value: (row) => usDate(row.paid_on) },
    { id: "from", header: "Payment From", filter: { options: [{ value: "Patient", label: "Patient" }, { value: "Insurance", label: "Insurance" }] } },
    {
      id: "payer",
      header: "Payer",
      value: (row) => (row.kind === "patient" ? contacts.name(row.contact_id) : payers.name(row.payer_id)),
      cell: (row) => (row.kind === "patient" ? <PatientLink id={row.contact_id} contacts={contacts} /> : payers.name(row.payer_id)),
    },
    { id: "method", header: "Payment Method" },
    { id: "type", header: "Transaction Type", value: (row) => (row.refunded_cents ? "Payment, refunded in part" : "Payment") },
    { id: "amount", header: "Payment($)", align: "right", value: (row) => row.amount_cents, cell: (row) => money(row.amount_cents, row.currency) },
    { id: "reference", header: "Check No./Ref. No." },
    { id: "apply", header: "Apply($)", align: "right", value: (row) => row.applied_cents, cell: (row) => money(row.applied_cents, row.currency) },
  ];
  return (
    <DataGrid
      label={open ? "Open Payment Receipt" : "Closed Payment Receipt"}
      columns={columns}
      rows={rows}
      loading={receipts.isPending}
      error={receipts.error ? messageOf(receipts.error) : undefined}
      rowKey={(row) => row.id}
      onRowClick={(row) => void navigate(`${RECEIPT_PATH}/${row.kind}/${row.id}`)}
      storageKey={`billing-receipts-${open ? "open" : "closed"}`}
      exportName="payment-receipts"
    />
  );
}

export function PaymentReceiptPage() {
  const navigate = useNavigate();
  const access = useClassicAccess();
  const canAdd = access.canWrite("billing.payments.post");
  const header = useMemo(
    () => ({
      actions: canAdd ? (
        <button type="button" className="cc-btn cc-btn-accent" onClick={() => void navigate(`${RECEIPT_PATH}/new`)}>
          Add Payment Receipt
        </button>
      ) : undefined,
    }),
    [canAdd, navigate],
  );
  useClassicHeader(header);
  return (
    <Tabs
      label="Payment Receipt"
      items={[
        { id: "open", label: "Open Payment Receipt", content: <ReceiptList open /> },
        { id: "closed", label: "Closed Payment Receipt", content: <ReceiptList open={false} /> },
      ]}
    />
  );
}

/* ---------- add a payment receipt ---------- */

interface ApplyLine {
  claim: Claim;
  line: ClaimDetail["lines"][number];
  paid: string;
  group: string;
  reason: string;
  adjusted: string;
}

/** The old "payment apply search" popup: claims of the chosen insurance to apply to. */
function ClaimSearch({ payerId, onAdd, onClose }: { payerId: string; onAdd: (claims: Claim[]) => void; onClose: () => void }) {
  const tenantId = useTenantId();
  const chosen = useChosen();
  const [claimNo, setClaimNo] = useState("");
  const [patient, setPatient] = useState("");
  const [orderNo, setOrderNo] = useState("");
  const [policyNo, setPolicyNo] = useState("");
  const [showClosed, setShowClosed] = useState(false);
  const claims = useQuery({ queryKey: ["classic", "billing", "payer-claims", tenantId, payerId], retry: false, queryFn: () => fetchClaims(tenantId, { payer_id: payerId, limit: 200 }) });
  const all = claims.data?.rows ?? [];
  const contacts = useContacts(all.map((row) => row.contact_id));
  const orders = useOrders(all.map((row) => row.order_id));
  const policies = usePolicies(all.map((row) => row.contact_id));
  const has = (text: string, words: string) => !words.trim() || text.toLowerCase().includes(words.trim().toLowerCase());
  const rows = all.filter(
    (row) =>
      (showClosed || !["closed", "void", "paid"].includes(row.status)) &&
      has(row.number, claimNo) &&
      has(contacts.name(row.contact_id), patient) &&
      has(orders.get(row.order_id)?.number ?? "", orderNo) &&
      has(policies.number(row.policy_id, row.contact_id, row.payer_id), policyNo),
  );
  const columns: GridColumn<Claim>[] = [
    choiceColumn<Claim>(chosen, (row) => row.id, (row) => `claim ${row.number}`),
    { id: "number", header: "Claim No." },
    { id: "status", header: "Claim Status" },
    { id: "patient", header: "Patient Name", value: (row) => contacts.name(row.contact_id) },
    { id: "created_at", header: "DOS", value: (row) => usDate(row.created_at) },
    { id: "total", header: "Charge($)", align: "right", value: (row) => row.total_cents, cell: (row) => money(row.total_cents, row.currency) },
  ];
  return (
    <Dialog
      title="Claims"
      onClose={onClose}
      width={900}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!chosen.ids.length} onClick={() => onAdd(rows.filter((row) => chosen.has(row.id)))}>
            Add
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Claim No" value={claimNo} onChange={(event) => setClaimNo(event.target.value)} />
        <TextField label="Patient" value={patient} onChange={(event) => setPatient(event.target.value)} />
        <TextField label="Order No" value={orderNo} onChange={(event) => setOrderNo(event.target.value)} />
        <TextField label="Policy No." value={policyNo} onChange={(event) => setPolicyNo(event.target.value)} />
      </FormGrid>
      <label className="cc-check">
        <input type="checkbox" checked={showClosed} onChange={(event) => setShowClosed(event.target.checked)} />
        <span>Close Claims</span>
      </label>
      <DataGrid label="Claims to apply to" columns={columns} rows={rows} loading={claims.isPending} error={claims.error ? messageOf(claims.error) : undefined} rowKey={(row) => row.id} defaultPageSize={10} />
    </Dialog>
  );
}

function PatientPicker({ value, onChange }: { value: { id: string; name: string } | null; onChange: (value: { id: string; name: string } | null) => void }) {
  const tenantId = useTenantId();
  const [words, setWords] = useState("");
  const found = useQuery({
    queryKey: ["classic", "billing", "patient-picker", tenantId, words],
    enabled: words.trim().length >= 2,
    retry: false,
    queryFn: () => fetchContacts(tenantId, { q: words.trim(), limit: 10 }),
  });
  if (value) {
    return (
      <div className="cc-field">
        <span className="cc-field-label">Patient Payer *</span>
        <span>
          {value.name}{" "}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => onChange(null)}>
            Change
          </button>
        </span>
      </div>
    );
  }
  return (
    <div>
      <TextField label="Patient Payer" required placeholder="Type a name" value={words} onChange={(event) => setWords(event.target.value)} />
      {(found.data?.rows ?? []).map((contact) => (
        <div key={contact.id}>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => onChange({ id: contact.id, name: nameOf(contact) })}>
            {nameOf(contact)} {contact.dob ? `(${usDate(contact.dob)})` : ""}
          </button>
        </div>
      ))}
    </div>
  );
}

export function AddPaymentReceipt() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const payers = usePayers();
  const [transfer, setTransfer] = useState(false);
  const [from, setFrom] = useState<"P" | "I">("P");
  const [orderId, setOrderId] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [claimId, setClaimId] = useState("");
  const [direction, setDirection] = useState<"to_patient" | "to_insurance">("to_patient");
  const [patient, setPatient] = useState<{ id: string; name: string } | null>(null);
  const [payerId, setPayerId] = useState("");
  const [method, setMethod] = useState<ManualMethod>("check");
  const [paidOn, setPaidOn] = useState(new Date().toISOString().slice(0, 10));
  const [amount, setAmount] = useState("");
  const [reference, setReference] = useState("");
  const [note, setNote] = useState("");
  const [lines, setLines] = useState<ApplyLine[]>([]);
  const [searching, setSearching] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const addClaims = async (claims: Claim[]) => {
    setSearching(false);
    const details = await Promise.all(claims.map((claim) => fetchClaim(tenantId, claim.id).catch(() => null)));
    const added: ApplyLine[] = [];
    details.forEach((detail) => {
      if (!detail) return;
      for (const line of detail.lines) {
        if (lines.some((item) => item.line.id === line.id)) continue;
        added.push({ claim: detail.claim, line, paid: "", group: "CO", reason: "", adjusted: "" });
      }
    });
    setLines([...lines, ...added]);
  };

  const applied = lines.reduce((sum, line) => sum + (centsFrom(line.paid) ?? 0), 0);
  const patientOrders = useQuery({
    queryKey: ["classic", "billing", "patient-orders", tenantId, patient?.id],
    enabled: Boolean(patient),
    retry: false,
    queryFn: () => fetchOrders(tenantId, { contact_id: patient?.id, limit: 100 }).then((found) => found.rows.filter((order) => order.status !== "cancelled")),
  });
  const patientClaims = useQuery({
    queryKey: ["classic", "billing", "patient-claims", tenantId, patient?.id],
    enabled: Boolean(patient) && transfer,
    retry: false,
    queryFn: () => fetchClaims(tenantId, { contact_id: patient?.id, limit: 100 }).then((found) => found.rows.filter((claim) => !["void", "closed"].includes(claim.status))),
  });

  /** The files chosen go with the receipt once it is saved. */
  const keepFiles = async (kind: "payment" | "remittance", id: string) => {
    const problems: string[] = [];
    for (const file of files) {
      try {
        await addReceiptFile(tenantId, kind, id, file);
      } catch (caught) {
        problems.push(`${file.name}: ${messageOf(caught)}`);
      }
    }
    if (problems.length) toast.error(problems.join(" "));
  };

  /** "Balance Transfer": moves what a claim still owes between the insurance and the patient. */
  const moveBalance = async () => {
    const found: Record<string, string> = {};
    const cents = centsFrom(amount);
    if (!patient) found.patient = "Patient Payer is required.";
    if (!claimId) found.claim = "Choose the claim.";
    if (cents === null || cents <= 0) found.amount = "Payment Amount is Required";
    setErrors(found);
    if (Object.keys(found).length || cents === null) return;
    setBusy(true);
    setError("");
    try {
      await transferBalance(tenantId, claimId, direction, cents, note.trim() || reference.trim());
      toast.success("Balance moved.");
      void navigate(`${BASE}/claims/${claimId}`, { replace: true });
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (transfer) {
      await moveBalance();
      return;
    }
    const found: Record<string, string> = {};
    const cents = centsFrom(amount);
    if (from === "P") {
      if (!patient) found.patient = "Patient Payer is required.";
      if (cents === null || cents <= 0) found.amount = "Payment Amount is Required";
    } else {
      if (!payerId) found.payer = "Insurance Provider is required.";
      if (!lines.length) found.lines = "Add the claims this payment applies to.";
      if (cents !== null && cents !== applied) found.amount = `The amount applied (${money(applied)}) differs from the payment amount.`;
    }
    if (!reference.trim()) found.reference = "Check No./Ref. No. is Required";
    setErrors(found);
    if (Object.keys(found).length) return;
    setBusy(true);
    setError("");
    try {
      if (from === "P" && patient && cents !== null) {
        const made = await recordPayment(tenantId, { contact_id: patient.id, amount_cents: cents, method, reference: reference.trim(), note, order_id: orderId || null });
        await keepFiles("payment", made.id);
        toast.success("Payment receipt saved successfully.");
        void navigate(`${RECEIPT_PATH}/patient/${made.id}`, { replace: true });
      } else {
        const made = await postPaperPayment(tenantId, {
          reference: reference.trim(),
          payer_id: payerId,
          paid_on: paidOn,
          note,
          lines: lines.map((line) => {
            const adjusted = centsFrom(line.adjusted);
            return {
              claim_line_id: line.line.id,
              paid_cents: centsFrom(line.paid) ?? 0,
              ...(adjusted && line.reason.trim() ? { adjustments: [{ group: line.group, reason: line.reason.trim(), amount_cents: adjusted }] } : {}),
            };
          }),
        });
        await keepFiles("remittance", made.remittance.id);
        toast.success("Payment receipt saved successfully.");
        void navigate(`${RECEIPT_PATH}/insurance/${made.remittance.id}`, { replace: true });
      }
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const setLine = (index: number, change: Partial<ApplyLine>) => setLines(lines.map((line, at) => (at === index ? { ...line, ...change } : line)));

  return (
    <section className="cc-card" aria-label="Add Payment Receipt">
      <div className="cc-card-body">
        <div className="cc-field-label">Transfer Type</div>
        <div className="cb-radios" role="radiogroup" aria-label="Transfer Type">
          <label>
            <input type="radio" name="transfer" checked={!transfer} onChange={() => setTransfer(false)} /> Payment
          </label>
          <label>
            <input
              type="radio"
              name="transfer"
              checked={transfer}
              onChange={() => {
                setTransfer(true);
                setFrom("P");
              }}
            />{" "}
            Balance Transfer
          </label>
        </div>
        {transfer ? (
          <>
            <FormGrid>
              <PatientPicker value={patient} onChange={setPatient} />
              <SelectField
                label="Claim"
                required
                placeholder="Select"
                disabled={!patient}
                options={(patientClaims.data ?? []).map((claim) => ({ value: claim.id, label: `${claim.number} (${money(claim.total_cents, claim.currency)})` }))}
                value={claimId}
                error={errors.claim}
                onChange={(event) => setClaimId(event.target.value)}
              />
              <SelectField
                label="Move"
                options={[
                  { value: "to_patient", label: "From the insurance to the patient" },
                  { value: "to_insurance", label: "From the patient to the insurance" },
                ]}
                value={direction}
                onChange={(event) => setDirection(event.target.value as "to_patient" | "to_insurance")}
              />
              <TextField label="Amount" required inputMode="decimal" value={amount} error={errors.amount} onChange={(event) => setAmount(event.target.value)} />
            </FormGrid>
            {errors.patient ? <ErrorLine text={errors.patient} /> : null}
            <TextArea label="Reason" value={note} onChange={(event) => setNote(event.target.value)} />
          </>
        ) : null}
        {!transfer ? (
        <>
        <div className="cc-field-label">Payment From</div>
        <div className="cb-radios" role="radiogroup" aria-label="Payment From">
          <label>
            <input type="radio" name="from" checked={from === "P"} onChange={() => setFrom("P")} /> Patient
          </label>
          <label>
            <input type="radio" name="from" checked={from === "I"} onChange={() => setFrom("I")} /> Insurance
          </label>
        </div>
        <FormGrid>
          {from === "P" ? (
            <>
              <PatientPicker value={patient} onChange={setPatient} />
              <SelectField
                label="Open Order"
                placeholder="None"
                disabled={!patient}
                options={(patientOrders.data ?? []).map((order) => ({ value: order.id, label: `${order.number} (${order.status})` }))}
                value={orderId}
                onChange={(event) => setOrderId(event.target.value)}
              />
            </>
          ) : (
            <SelectField label="Insurance Provider" required placeholder="Select" options={payers.options} value={payerId} error={errors.payer} onChange={(event) => setPayerId(event.target.value)} />
          )}
        </FormGrid>
        {errors.patient ? <ErrorLine text={errors.patient} /> : null}
        {from === "P" ? (
          <>
            <div className="cc-field-label">Payment Method</div>
            <div className="cb-radios" role="radiogroup" aria-label="Payment Method">
              {Object.entries(MANUAL_METHOD).map(([value, label]) => (
                <label key={value}>
                  <input type="radio" name="method" checked={method === value} onChange={() => setMethod(value as ManualMethod)} /> {label}
                </label>
              ))}
            </div>
          </>
        ) : null}
        <FormGrid>
          <TextField label="Payment Receipt No." disabled value="" placeholder="Given when saved" />
          <DateField label="Payment Date" disabled={from === "P"} value={paidOn} onChange={(event) => setPaidOn(event.target.value)} />
          <TextField label="Payment Amount" required inputMode="decimal" value={amount} error={errors.amount} onChange={(event) => setAmount(event.target.value)} />
          <TextField label="Check No./Ref. No." required value={reference} error={errors.reference} onChange={(event) => setReference(event.target.value)} />
        </FormGrid>
        <TextArea label="Comments" value={note} onChange={(event) => setNote(event.target.value)} />
        {from === "I" ? (
          <>
            <h3 className="cb-section">
              Payment Apply{" "}
              <button type="button" className="cc-btn cc-btn-stroked" disabled={!payerId} onClick={() => setSearching(true)}>
                Add Claim
              </button>
            </h3>
            {errors.lines ? <ErrorLine text={errors.lines} /> : null}
            <table className="cb-lines">
              <thead>
                <tr>
                  <th>Claim No</th>
                  <th>DOS</th>
                  <th>CPT</th>
                  <th className="cb-num">Charge($)</th>
                  <th>Payment($)</th>
                  <th>Group</th>
                  <th>Reason</th>
                  <th>Adjustment($)</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {lines.map((line, index) => (
                  <tr key={line.line.id}>
                    <td>
                      <ClaimLink id={line.claim.id} number={line.claim.number} />
                    </td>
                    <td>{usDate(line.line.service_from)}</td>
                    <td>{[line.line.code, ...line.line.modifiers].join(" ")}</td>
                    <td className="cb-num">{money(line.line.amount_cents)}</td>
                    <td>
                      <input aria-label={`Payment for line ${index + 1}`} inputMode="decimal" value={line.paid} onChange={(event) => setLine(index, { paid: event.target.value })} />
                    </td>
                    <td>
                      <select aria-label={`Group for line ${index + 1}`} value={line.group} onChange={(event) => setLine(index, { group: event.target.value })}>
                        {Object.entries(GROUP).map(([value, label]) => (
                          <option key={value} value={value}>
                            {label}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <input aria-label={`Reason for line ${index + 1}`} value={line.reason} onChange={(event) => setLine(index, { reason: event.target.value })} />
                    </td>
                    <td>
                      <input aria-label={`Adjustment for line ${index + 1}`} inputMode="decimal" value={line.adjusted} onChange={(event) => setLine(index, { adjusted: event.target.value })} />
                    </td>
                    <td>
                      <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setLines(lines.filter((_, at) => at !== index))}>
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
                {!lines.length ? (
                  <tr>
                    <td colSpan={9}>No claims added.</td>
                  </tr>
                ) : null}
              </tbody>
            </table>
            <p>Applied($): {money(applied)}</p>
          </>
        ) : null}
        <div className="cc-field-label">Documents</div>
        <FileUpload onFiles={(chosen) => setFiles([...files, ...chosen])} accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" />
        {files.length ? (
          <ul>
            {files.map((file, index) => (
              <li key={`${file.name}-${index}`}>
                {file.name}{" "}
                <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setFiles(files.filter((_, at) => at !== index))}>
                  Remove
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        </>
        ) : null}
        <ErrorLine text={error} />
        <div className="cb-footer">
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(RECEIPT_PATH)}>
            Cancel
          </button>
        </div>
      </div>
      {searching ? <ClaimSearch payerId={payerId} onClose={() => setSearching(false)} onAdd={(claims) => void addClaims(claims)} /> : null}
    </section>
  );
}

/* ---------- one patient receipt ---------- */

function RefundDialog({ payment, onClose, onDone }: { payment: Payment; onClose: () => void; onDone: () => void }) {
  const tenantId = useTenantId();
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const left = payment.amount_cents - payment.refunded_cents;
  const save = async () => {
    const cents = centsFrom(amount);
    if (cents === null) {
      setError("Refund Amount is required");
      return;
    }
    if (cents < 1) {
      setError("Minimum Refund Amount is 0.01.");
      return;
    }
    if (cents > left) {
      setError(`At most ${money(left)} can be refunded.`);
      return;
    }
    try {
      await refundPayment(tenantId, payment.id, cents, reason);
      onDone();
    } catch (caught) {
      setError(messageOf(caught));
    }
  };
  return (
    <Dialog
      title="Refund"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => void save()}>
            Refund
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <TextField label="Refund Amount" required inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} hint={`Up to ${money(left)}`} />
      <TextField label="Reason" value={reason} onChange={(event) => setReason(event.target.value)} />
      <ErrorLine text={error} />
    </Dialog>
  );
}

function PatientReceipt({ paymentId }: { paymentId: string }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const [refunding, setRefunding] = useState(false);
  const payment = useQuery({
    queryKey: ["classic", "billing", "payment", tenantId, paymentId],
    retry: false,
    queryFn: async () => {
      const found = await fetchPayments(tenantId, { limit: 200 });
      const row = found.rows.find((item) => item.id === paymentId);
      if (!row) throw new Error("This payment receipt was not found.");
      return row;
    },
  });
  const refunds = useQuery({ queryKey: ["classic", "billing", "refunds", tenantId, paymentId], retry: false, queryFn: () => fetchRefunds(tenantId, paymentId) });
  const contacts = useContacts([payment.data?.contact_id]);
  const row = payment.data;
  return (
    <LoadState loading={payment.isPending} error={payment.error} onRetry={() => void payment.refetch()}>
      {row ? (
        <section className="cc-card" aria-label="Payment Receipt">
          <div className="cc-card-body">
            <FormGrid>
              <TextField label="Transfer Type" disabled value="Payment" />
              <TextField label="Payment From" disabled value="Patient" />
              <TextField label="Patient Payer" disabled value={contacts.name(row.contact_id)} />
              <TextField label="Payment Method" disabled value={METHOD[row.method] ?? row.method} />
              <TextField label="Payment Receipt No." disabled value={row.provider_ref || row.id.slice(0, 8).toUpperCase()} />
              <DateField label="Payment Date" disabled value={row.received_at.slice(0, 10)} />
              <TextField label="Payment Amount" disabled value={money(row.amount_cents, row.currency)} />
              <TextField label="Refunded" disabled value={money(row.refunded_cents, row.currency)} />
              <TextField label="Source" disabled value={PAYMENT_SOURCE[row.source] ?? row.source} />
            </FormGrid>
            <TextArea label="Comments" disabled value={row.note} />
            {(refunds.data ?? []).length ? (
              <>
                <h3 className="cb-section">Refunds</h3>
                <table className="cb-lines">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th className="cb-num">Amount($)</th>
                      <th>Reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(refunds.data ?? []).map((refund) => (
                      <tr key={refund.id}>
                        <td>{usDate(refund.created_at)}</td>
                        <td className="cb-num">{money(refund.amount_cents, row.currency)}</td>
                        <td>{refund.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            ) : null}
            <div className="cb-footer">
              {access.canWrite("billing.payments.refund") && row.refunded_cents < row.amount_cents ? (
                <button type="button" className="cc-btn cc-btn-warn" onClick={() => setRefunding(true)}>
                  Refund / Void
                </button>
              ) : null}
              <Link className="cc-btn cc-btn-stroked" to={`/classic/billing/forms?form=receipt&payment=${row.id}`}>
                Print Receipt
              </Link>
            </div>
          </div>
          {refunding ? (
            <RefundDialog
              payment={row}
              onClose={() => setRefunding(false)}
              onDone={() => {
                setRefunding(false);
                toast.success("Refund saved successfully.");
                void payment.refetch();
                void refunds.refetch();
              }}
            />
          ) : null}
        </section>
      ) : null}
    </LoadState>
  );
}

/** `paymentReceipt/:kind/:receiptId`: a patient or an insurance receipt. */
export function ReceiptDetail() {
  const { kind = "", receiptId = "" } = useParams();
  if (kind === "patient") return <PatientReceipt paymentId={receiptId} />;
  return <RemittanceView remittanceId={receiptId} title="Payment Apply" />;
}

