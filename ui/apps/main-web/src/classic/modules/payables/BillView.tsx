import { useQuery } from "@tanstack/react-query";
import { Info } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import {
  acceptBill,
  approveBill,
  BILL_STATUS,
  fetchBill,
  fetchBillBalance,
  fetchBillHistory,
  fetchPo,
  isRefused,
  matchBill,
  matchLines,
  moveText,
  voidBill,
  type Bill,
} from "../../../features/payables/api";
import {
  adjustBill,
  fetchAdjustments,
  fetchBillFiles,
  fetchInvoiceContent,
  fetchLinks,
  fetchReasons,
  findOrders,
  GENDER,
  linkOrder,
  unlinkOrder,
  type OrderMatch,
} from "../../../features/payables/invoiceApi";
import { messageOf } from "../../../lib/api";
import { Dialog, LoadState, SelectField, StatusChip, TextField, useClassicAccess, useClassicToast } from "../../components";
import { addressText, AP, ErrorLine, minorFrom, money, usDate, useTenantId, useVendors } from "./shared";

const OPEN = ["entered", "matched"];

function lineLabel(line: Bill["lines"][number]): string {
  return `${line.line_no}. ${line.description}`;
}

/** Takes an amount off what is owed, with a reason from the organization's list. */
function AdjustDialog({ bill, onClose, onSaved }: { bill: Bill; onClose: () => void; onSaved: () => void }) {
  const tenantId = useTenantId();
  const reasons = useQuery({ queryKey: ["classic", "ap", "adjust-reasons", tenantId], retry: false, queryFn: () => fetchReasons(tenantId) });
  const [reason, setReason] = useState("");
  const [lineId, setLineId] = useState("");
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    const minor = minorFrom(amount);
    if (!reason) return setError("Reason is required.");
    if (minor === null || minor <= 0) return setError("Amount is required.");
    if (reason === "other" && !note.trim()) return setError("Say what the adjustment is for.");
    setBusy(true);
    setError("");
    try {
      await adjustBill(tenantId, bill.id, { amount: minor, reason, line_id: lineId || null, note });
      onSaved();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Add Adjustment"
      onClose={onClose}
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
      <SelectField label="Reason" required placeholder="Select" options={(reasons.data ?? []).map((item) => ({ value: item.code, label: item.label }))} value={reason} onChange={(event) => setReason(event.target.value)} />
      <SelectField label="Line" placeholder="Whole bill" options={bill.lines.map((line) => ({ value: line.id, label: lineLabel(line) }))} value={lineId} onChange={(event) => setLineId(event.target.value)} />
      <TextField label="Amount($)" required inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} />
      <TextField label="Note" value={note} maxLength={500} onChange={(event) => setNote(event.target.value)} />
      <ErrorLine text={error} />
    </Dialog>
  );
}

/** Links a bill line to the order (and item) it was for, found by the order number. */
function LinkOrderDialog({ bill, onClose, onSaved }: { bill: Bill; onClose: () => void; onSaved: () => void }) {
  const tenantId = useTenantId();
  const [lineId, setLineId] = useState(bill.lines[0]?.id ?? "");
  const [number, setNumber] = useState("");
  const [found, setFound] = useState<OrderMatch[] | null>(null);
  const [orderId, setOrderId] = useState("");
  const [itemId, setItemId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const order = found?.find((item) => item.id === orderId);
  const search = async () => {
    if (!number.trim()) return setError("Order # is required.");
    setError("");
    try {
      const rows = await findOrders(tenantId, number);
      setFound(rows);
      setOrderId(rows[0]?.id ?? "");
      setItemId("");
      if (!rows.length) setError("No order has that number.");
    } catch (caught) {
      setError(messageOf(caught));
    }
  };
  const save = async () => {
    if (!lineId || !orderId) return setError("Choose the line and the order.");
    setBusy(true);
    setError("");
    try {
      await linkOrder(tenantId, bill.id, { line_id: lineId, order_id: orderId, order_item_id: itemId || null });
      onSaved();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Link Order"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy || !orderId} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <SelectField label="Line" required options={bill.lines.map((line) => ({ value: line.id, label: lineLabel(line) }))} value={lineId} onChange={(event) => setLineId(event.target.value)} />
      <TextField label="Order #" required value={number} onChange={(event) => setNumber(event.target.value)} onKeyDown={(event) => (event.key === "Enter" ? void search() : undefined)} />
      <div className="ap-actions">
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void search()}>
          Search
        </button>
      </div>
      {found?.length ? (
        <>
          <SelectField label="Order" options={found.map((item) => ({ value: item.id, label: item.number }))} value={orderId} onChange={(event) => setOrderId(event.target.value)} />
          <SelectField label="Item" placeholder="Whole order" options={(order?.items ?? []).map((item) => ({ value: item.id, label: `${item.code} x ${item.quantity}` }))} value={itemId} onChange={(event) => setItemId(event.target.value)} />
        </>
      ) : null}
      <ErrorLine text={error} />
    </Dialog>
  );
}

/**
 * One vendor bill as the old "Reconciliation" panel showed an incoming invoice: "Bill
 * Received" with the facility, the invoice's amounts, its lines beside the purchase order's
 * (the three-way match), and the commands: Reconcile, Approve, Accept as is, Save & Payment
 * and Reject.
 */

function ReasonDialog({ title, label, onClose, onSave }: { title: string; label: string; onClose: () => void; onSave: (reason: string) => Promise<void> }) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  return (
    <Dialog
      title={title}
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            onClick={() => {
              if (!reason.trim()) {
                setError(`${label} is required.`);
                return;
              }
              onSave(reason).catch((caught: unknown) => setError(messageOf(caught)));
            }}
          >
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <TextField label={label} required value={reason} onChange={(event) => setReason(event.target.value)} />
      <ErrorLine text={error} />
    </Dialog>
  );
}

export function BillView({ billId, onChanged }: { billId: string; onChanged?: () => void }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const vendors = useVendors();
  const [asking, setAsking] = useState<"reject" | "accept" | null>(null);
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState("");
  const [facilityInfo, setFacilityInfo] = useState(false);
  const bill = useQuery({ queryKey: ["classic", "ap", "bill", tenantId, billId], retry: false, queryFn: () => fetchBill(tenantId, billId) });
  const poId = bill.data?.po_id ?? "";
  const po = useQuery({ queryKey: ["classic", "ap", "po", tenantId, poId], enabled: Boolean(poId), retry: false, queryFn: () => fetchPo(tenantId, poId) });
  const balance = useQuery({ queryKey: ["classic", "ap", "bill-balance", tenantId, billId], retry: false, queryFn: () => fetchBillBalance(tenantId, billId).catch(() => null) });
  const history = useQuery({ queryKey: ["classic", "ap", "bill-history", tenantId, billId], retry: false, queryFn: () => fetchBillHistory(tenantId, billId).catch(() => []) });
  const links = useQuery({ queryKey: ["classic", "ap", "bill-links", tenantId, billId], retry: false, queryFn: () => fetchLinks(tenantId, billId).catch(() => []) });
  const adjustments = useQuery({ queryKey: ["classic", "ap", "bill-adjustments", tenantId, billId], retry: false, queryFn: () => fetchAdjustments(tenantId, billId).catch(() => []) });
  const reasons = useQuery({ queryKey: ["classic", "ap", "adjust-reasons", tenantId], retry: false, queryFn: () => fetchReasons(tenantId).catch(() => []) });
  const files = useQuery({ queryKey: ["classic", "ap", "bill-files", tenantId, billId], retry: false, queryFn: () => fetchBillFiles(tenantId, billId).catch(() => []) });
  const [dialog, setDialog] = useState<"adjust" | "link" | null>(null);

  const refresh = () => {
    void bill.refetch();
    void balance.refetch();
    void history.refetch();
    void links.refetch();
    void adjustments.refetch();
    onChanged?.();
  };

  const viewInvoice = async () => {
    const first = files.data?.[0];
    if (!first) return;
    try {
      const content = await fetchInvoiceContent(tenantId, first.id);
      const url = URL.createObjectURL(content.blob);
      window.open(url, "_blank", "noopener");
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (caught) {
      toast.error(messageOf(caught));
    }
  };

  const run = async (what: () => Promise<unknown>, done: string, then?: () => void) => {
    setBusy(true);
    setRefusal("");
    try {
      await what();
      toast.success(done);
      refresh();
      then?.();
    } catch (caught) {
      if (isRefused(caught)) setRefusal(caught.message);
      else toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const found = bill.data;
  const vendor = vendors.get(found?.vendor_id);
  const match = found ? matchLines(found, po.data ?? null) : null;
  const canChange = access.canWrite("payables.change");
  const canApprove = access.canWrite("payables.approve");

  return (
    <LoadState loading={bill.isPending} error={bill.error} onRetry={() => void bill.refetch()}>
      {found ? (
        <div>
          <h3>Bill Received</h3>
          <dl className="ap-facts">
            <div>
              <dt>
                Facility{" "}
                <button type="button" className="cc-icon-button" aria-label="Facility Info" title="Facility Info" onClick={() => setFacilityInfo(!facilityInfo)}>
                  <Info size={14} aria-hidden />
                </button>
              </dt>
              <dd>
                <Link to={`${AP}/vendors/${found.vendor_id}`}>{vendors.name(found.vendor_id)}</Link>
              </dd>
            </div>
            <div><dt>Invoice No</dt><dd>{found.invoice_number}</dd></div>
            <div><dt>Invoice Date</dt><dd>{usDate(found.bill_date)}</dd></div>
            <div><dt>Received Date</dt><dd>{usDate(found.created_at)}</dd></div>
            <div><dt>Due Date</dt><dd>{usDate(found.due_date)}</dd></div>
            <div><dt>Total Billed($)</dt><dd>{money(found.total, found.currency)}</dd></div>
            <div><dt>Total Approved($)</dt><dd>{["approved", "scheduled", "paid"].includes(found.status) ? money(found.total, found.currency) : money(0, found.currency)}</dd></div>
            <div><dt>Total Adjustment($)</dt><dd>{money(found.adjusted, found.currency)}</dd></div>
            <div><dt>Balance($)</dt><dd>{balance.data !== undefined && balance.data !== null ? money(balance.data, found.currency) : ""}</dd></div>
            <div><dt>Status</dt><dd><StatusChip status={found.status} label={BILL_STATUS[found.status] ?? found.status} /></dd></div>
          </dl>
          {facilityInfo && vendor ? (
            <dl className="ap-facts">
              <div><dt>Facility Name</dt><dd>{vendor.name}</dd></div>
              <div><dt>Facility Code</dt><dd>{vendor.code}</dd></div>
              <div><dt>Facility Tax Id</dt><dd>{vendor.tax_form_received ? "Tax form on file" : "No tax form"}</dd></div>
              <div><dt>Facility Address</dt><dd>{addressText(vendor)}</dd></div>
            </dl>
          ) : null}
          {found.status_reason ? <p>Reason: {found.status_reason}</p> : null}
          <h3>Patient</h3>
          {found.patient ? (
            <dl className="ap-facts">
              <div><dt>First Name</dt><dd>{found.patient.first_name}</dd></div>
              <div><dt>Last Name</dt><dd>{found.patient.last_name}</dd></div>
              <div><dt>Gender</dt><dd>{GENDER[found.patient.gender ?? ""] ?? ""}</dd></div>
              <div><dt>DOB</dt><dd>{usDate(found.patient.dob)}</dd></div>
              <div><dt>Policy Number</dt><dd>{found.patient.policy_number}</dd></div>
            </dl>
          ) : (
            <p>No patient was typed from this invoice.</p>
          )}
          <table className="ap-table" aria-label="Linked orders">
            <thead>
              <tr>
                <th>Line</th>
                <th>Order #</th>
                <th>Patient Name</th>
                <th>Order Type</th>
                <th>Claim No</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(links.data ?? []).map((link) => {
                const line = found.lines.find((item) => item.id === link.bill_line_id);
                return (
                  <tr key={link.id}>
                    <td>{line ? lineLabel(line) : ""}</td>
                    <td>{link.order_number}</td>
                    <td>{link.patient_name}</td>
                    <td>{link.order_type}</td>
                    <td>{(link.claim_numbers ?? []).join(", ")}</td>
                    <td>
                      {canChange && OPEN.includes(found.status) ? (
                        <button
                          type="button"
                          className="cc-btn cc-btn-stroked"
                          disabled={busy}
                          onClick={() => void run(() => unlinkOrder(tenantId, found.id, link.id), "Order link removed.")}
                        >
                          Remove
                        </button>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
              {!(links.data ?? []).length ? (
                <tr>
                  <td colSpan={6}>No order is linked to this invoice.</td>
                </tr>
              ) : null}
            </tbody>
          </table>
          {canChange && OPEN.includes(found.status) ? (
            <div className="ap-actions">
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setDialog("link")}>
                Link Order
              </button>
            </div>
          ) : null}

          <h3>Linked Payables</h3>
          {found.po_id ? (
            <p>
              Purchase order <Link to={`/classic/inventory/inventoryDashboard/purchase-order?po=${found.po_id}`}>{po.data?.number ?? "…"}</Link>
            </p>
          ) : (
            <p>No purchase order is linked to this bill.</p>
          )}
          <table className="ap-table">
            <thead>
              <tr>
                <th>#</th>
                <th>Description</th>
                <th className="ap-num">Qty</th>
                <th className="ap-num">Billed($)</th>
                <th className="ap-num">Amount($)</th>
                <th className="ap-num">Ordered Qty</th>
                <th className="ap-num">Received Qty</th>
                <th className="ap-num">Contracted($)</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody>
              {(match?.lines ?? []).map((item) => (
                <tr key={item.line.id}>
                  <td>{item.line.line_no}</td>
                  <td>{item.line.description}</td>
                  <td className="ap-num">{item.line.quantity}</td>
                  <td className="ap-num">{money(item.line.unit_cost, found.currency)}</td>
                  <td className="ap-num">{money(item.line.amount, found.currency)}</td>
                  <td className="ap-num">{item.ordered?.quantity ?? ""}</td>
                  <td className="ap-num">{item.ordered?.received ?? ""}</td>
                  <td className="ap-num">{item.ordered ? money(item.ordered.unit_cost, found.currency) : ""}</td>
                  <td className="ap-issue">{item.issues.join("; ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {match?.general.length ? (
            <ul className="ap-issue">
              {match.general.map((issue) => (
                <li key={issue}>{issue}</li>
              ))}
            </ul>
          ) : null}
          <h3>Adjustment Details</h3>
          <table className="ap-table" aria-label="Adjustments">
            <thead>
              <tr>
                <th>Date</th>
                <th>Reason</th>
                <th>Line</th>
                <th className="ap-num">Amount($)</th>
                <th>Note</th>
              </tr>
            </thead>
            <tbody>
              {(adjustments.data ?? []).map((item) => {
                const line = found.lines.find((each) => each.id === item.line_id);
                return (
                  <tr key={item.id}>
                    <td>{usDate(item.at)}</td>
                    <td>{(reasons.data ?? []).find((reason) => reason.code === item.reason)?.label ?? item.reason}</td>
                    <td>{line ? lineLabel(line) : "Whole bill"}</td>
                    <td className="ap-num">{money(item.amount, found.currency)}</td>
                    <td>{item.note}</td>
                  </tr>
                );
              })}
              {!(adjustments.data ?? []).length ? (
                <tr>
                  <td colSpan={5}>No adjustments.</td>
                </tr>
              ) : null}
            </tbody>
          </table>
          {canChange && !["paid", "void", "closed"].includes(found.status) ? (
            <div className="ap-actions">
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setDialog("adjust")}>
                Add Adjustment
              </button>
            </div>
          ) : null}
          {found.notes ? (
            <p>
              <strong>Notes:</strong> {found.notes}
            </p>
          ) : null}
          {refusal ? (
            <div className="cc-alert" data-tone="warning" role="alert">
              {refusal}
            </div>
          ) : null}
          <div className="ap-actions">
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              disabled={!files.data?.length}
              title={files.data?.length ? files.data[0]?.name : "This bill was typed in, not read from a file"}
              onClick={() => void viewInvoice()}
            >
              View Invoice
            </button>
            {canChange && found.status === "entered" ? (
              <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void run(() => matchBill(tenantId, found.id), "Bill reconciled.")}>
                Reconcile
              </button>
            ) : null}
            {canApprove && found.status === "entered" ? (
              <button type="button" className="cc-btn cc-btn-stroked" disabled={busy} onClick={() => setAsking("accept")}>
                Accept As Is
              </button>
            ) : null}
            {canApprove && found.status === "matched" ? (
              <>
                <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void run(() => approveBill(tenantId, found.id), "Bill approved.")}>
                  Approve
                </button>
                <button
                  type="button"
                  className="cc-btn cc-btn-accent"
                  disabled={busy}
                  onClick={() => void run(() => approveBill(tenantId, found.id), "Bill approved.", () => void navigate(`${AP}/apPayment?pay=${found.id}`))}
                >
                  Save &amp; Payment
                </button>
              </>
            ) : null}
            {canApprove && !["paid", "void"].includes(found.status) ? (
              <button type="button" className="cc-btn cc-btn-warn" disabled={busy} onClick={() => setAsking("reject")}>
                Reject
              </button>
            ) : null}
          </div>
          {(history.data ?? []).length ? (
            <>
              <h3>History</h3>
              <ul>
                {(history.data ?? []).map((move, index) => (
                  <li key={index}>
                    {usDate(move.at)} {moveText(move, BILL_STATUS)} {move.reason ? `(${move.reason})` : ""}
                  </li>
                ))}
              </ul>
            </>
          ) : null}
          {dialog === "adjust" ? (
            <AdjustDialog
              bill={found}
              onClose={() => setDialog(null)}
              onSaved={() => {
                setDialog(null);
                toast.success("Adjustment saved.");
                refresh();
              }}
            />
          ) : null}
          {dialog === "link" ? (
            <LinkOrderDialog
              bill={found}
              onClose={() => setDialog(null)}
              onSaved={() => {
                setDialog(null);
                toast.success("Order linked.");
                refresh();
              }}
            />
          ) : null}
          {asking ? (
            <ReasonDialog
              title={asking === "reject" ? "Reject" : "Accept As Is"}
              label="Reason"
              onClose={() => setAsking(null)}
              onSave={async (reason) => {
                setAsking(null);
                await run(() => (asking === "reject" ? voidBill(tenantId, found.id, reason) : acceptBill(tenantId, found.id, reason)), asking === "reject" ? "Bill rejected." : "Bill accepted.");
              }}
            />
          ) : null}
        </div>
      ) : null}
    </LoadState>
  );
}
