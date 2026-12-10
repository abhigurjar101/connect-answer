import { useQuery } from "@tanstack/react-query";
import { PlusCircle, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router";

import { addBill, approveBill, BILLABLE_PO, fetchPo, fetchPos, isRefused, matchBill, type Bill, type BillInput } from "../../../features/payables/api";
import { billFromPages, GENDER, isLikelyDuplicate, modifiersOf, modifiersProblem, pagesText, type BillPatient } from "../../../features/payables/invoiceApi";
import { messageOf } from "../../../lib/api";
import { DateField, FormGrid, SelectField, TextArea, TextField, useClassicAccess, useClassicToast } from "../../components";
import { ApLayout } from "./ApLayout";
import { addressText, AP, ErrorLine, minorFrom, money, today, useTenantId, useVendors, type FromFile } from "./shared";

/**
 * The old "Invoice" form (`apInvoice`): Invoice Info (the facility, invoice number, dates,
 * payment terms and total), Patient Details, and the Order Data lines with their
 * modifiers. "Save & Next" enters the bill; "Save & Approve" enters it, reconciles it and
 * approves it. Opened from "Upload Invoice", it starts from what was read from the file
 * and the bill becomes that file's.
 */

interface LineDraft {
  po_line_id: string;
  description: string;
  quantity: string;
  cost: string;
  modifiers: string;
}

const blank = (): LineDraft => ({ po_line_id: "", description: "", quantity: "1", cost: "", modifiers: "" });

function linesOf(from: FromFile | null): LineDraft[] {
  const read = from?.draft?.lines ?? [];
  if (!read.length) return [blank()];
  return read.map((line) => ({ po_line_id: "", description: line.description, quantity: String(line.quantity), cost: (line.unit_cost / 100).toFixed(2), modifiers: "" }));
}

const GENDERS = Object.entries(GENDER).map(([value, label]) => ({ value, label }));

function addDays(iso: string, days: number): string {
  const date = new Date(`${iso}T00:00:00`);
  date.setDate(date.getDate() + days);
  return date.toISOString().slice(0, 10);
}

export function BillEntry() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const vendors = useVendors();
  const location = useLocation();
  const [from] = useState<FromFile | null>(() => (location.state as FromFile | null) ?? null);
  const [vendorId, setVendorId] = useState(from?.vendorId ?? "");
  const [poId, setPoId] = useState("");
  const [invoiceNo, setInvoiceNo] = useState(from?.draft?.invoice_number ?? "");
  const [billDate, setBillDate] = useState(from?.draft?.bill_date ?? today());
  const [dueDate, setDueDate] = useState("");
  const [notes, setNotes] = useState(from?.notes ?? "");
  const [lines, setLines] = useState<LineDraft[]>(() => linesOf(from));
  const [patient, setPatient] = useState({ first_name: "", last_name: "", gender: "", dob: "", policy_number: "" });
  const [duplicate, setDuplicate] = useState<boolean | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const vendor = vendors.get(vendorId);
  const readName = from?.draft?.vendor_name?.trim().toLowerCase() ?? "";
  useEffect(() => {
    if (vendorId || !readName) return;
    const match = vendors.rows.find((row) => row.active && row.name.trim().toLowerCase() === readName);
    if (match) setVendorId(match.id);
  }, [readName, vendorId, vendors.rows]);
  const setPatientField = (change: Partial<typeof patient>) => setPatient({ ...patient, ...change });
  const currency = vendor?.currency ?? "USD";
  const pos = useQuery({
    queryKey: ["classic", "ap", "billable-pos", tenantId, vendorId],
    enabled: Boolean(vendorId),
    retry: false,
    queryFn: () => fetchPos(tenantId, { vendor_id: vendorId, limit: 200 }, BILLABLE_PO),
  });

  const choosePo = async (id: string) => {
    setPoId(id);
    if (!id) return;
    try {
      const po = await fetchPo(tenantId, id);
      setLines(po.lines.map((line) => ({ po_line_id: line.id, description: line.description, quantity: String(line.received || line.quantity), cost: (line.unit_cost / 100).toFixed(2), modifiers: "" })));
    } catch (caught) {
      setError(messageOf(caught));
    }
  };

  const total = lines.reduce((sum, line) => sum + (minorFrom(line.cost) ?? 0) * (Number(line.quantity) || 0), 0);
  const setLine = (index: number, change: Partial<LineDraft>) => setLines(lines.map((line, at) => (at === index ? { ...line, ...change } : line)));

  const save = async (approve: boolean, notDuplicate = false) => {
    const found: Record<string, string> = {};
    if (!vendorId) found.vendor = "Facility is required.";
    if (!invoiceNo.trim()) found.invoice = "Invoice No is Required";
    if (!billDate) found.date = "Invoice Date is required.";
    if (patient.dob && patient.dob > today()) found.dob = "DOB cannot be in the future.";
    const body: BillInput["lines"] = [];
    lines.forEach((line, index) => {
      const cost = minorFrom(line.cost);
      const quantity = Number(line.quantity);
      if (!line.description.trim() && !line.po_line_id && !line.cost) return;
      if (cost === null || !(quantity > 0)) {
        found[`line${index}`] = `Line ${index + 1} needs a quantity and an amount.`;
        return;
      }
      const modifiers = modifiersOf(line.modifiers);
      const problem = modifiersProblem(modifiers);
      if (problem) {
        found[`line${index}`] = `Line ${index + 1}: ${problem}`;
        return;
      }
      const out: BillInput["lines"][number] = { quantity, unit_cost: cost, description: line.description };
      if (line.po_line_id) out.po_line_id = line.po_line_id;
      if (modifiers.length) out.modifiers = modifiers;
      body.push(out);
    });
    if (!body.length) found.lines = "Add at least one line.";
    setErrors(found);
    if (Object.keys(found).length) return;
    const typed = {
      first_name: patient.first_name.trim(),
      last_name: patient.last_name.trim(),
      gender: patient.gender as BillPatient["gender"],
      dob: patient.dob || null,
      policy_number: patient.policy_number.trim(),
    };
    const hasPatient = Boolean(typed.first_name || typed.last_name || typed.gender || typed.dob || typed.policy_number);
    setBusy(true);
    setError("");
    setDuplicate(null);
    try {
      const input: BillInput = { vendor_id: vendorId, invoice_number: invoiceNo, bill_date: billDate, due_date: dueDate || null, notes, po_id: poId || null, currency, lines: body };
      if (hasPatient) input.patient = typed;
      let bill: Bill;
      if (from) bill = await billFromPages(tenantId, from.fileId, from.pages, { ...input, notes: input.notes ?? "", not_duplicate: notDuplicate });
      else bill = await addBill(tenantId, input);
      if (approve) {
        const matched = await matchBill(tenantId, bill.id);
        if (matched.status === "matched") {
          await approveBill(tenantId, bill.id);
          toast.success("Bill saved and approved.");
          void navigate(`${AP}/apPayment`);
          return;
        }
        toast.warning("Bill saved. It does not match its order, so it waits in review.");
        void navigate(`${AP}/apInreview?bill=${bill.id}`);
        return;
      }
      toast.success("Bill saved successfully.");
      void navigate(`${AP}/apInbox?bill=${bill.id}`);
    } catch (caught) {
      setError(isRefused(caught) ? caught.message : messageOf(caught));
      setDuplicate(from && isLikelyDuplicate(caught) ? approve : null);
    } finally {
      setBusy(false);
    }
  };

  return (
    <ApLayout>
      <section className="ap-detail" aria-label="Invoice Info">
        <h3>Invoice Info</h3>
        {from ? (
          <div className="cc-alert" data-tone={from.readNote ? "warning" : "info"} role="status">
            From {from.name}, page{from.pages.length === 1 ? "" : "s"} {pagesText(from.pages)}.{" "}
            {from.readNote ? `Nothing was read: ${from.readNote}. Type the invoice in.` : "Check what was read before saving."}
          </div>
        ) : null}
        <FormGrid>
          <SelectField
            label="Facility"
            required
            placeholder="Select"
            options={vendors.options}
            value={vendorId}
            error={errors.vendor}
            onChange={(event) => {
              setVendorId(event.target.value);
              setPoId("");
              const chosen = vendors.get(event.target.value);
              if (chosen && billDate) setDueDate(addDays(billDate, chosen.terms_days));
            }}
          />
          <SelectField
            label="Purchase Order"
            placeholder="None"
            disabled={!vendorId}
            options={(pos.data?.rows ?? []).map((po) => ({ value: po.id, label: `${po.number} (${money(po.total, po.currency)})` }))}
            value={poId}
            onChange={(event) => void choosePo(event.target.value)}
          />
          <TextField label="Invoice No" required value={invoiceNo} error={errors.invoice} onChange={(event) => setInvoiceNo(event.target.value)} />
          <DateField
            label="Invoice Date"
            required
            value={billDate}
            error={errors.date}
            onChange={(event) => {
              setBillDate(event.target.value);
              if (vendor && event.target.value) setDueDate(addDays(event.target.value, vendor.terms_days));
            }}
          />
          <DateField label="Received Date" disabled value={today()} />
          <TextField label="Payment Term In (Days)" disabled value={vendor ? String(vendor.terms_days) : ""} />
          <DateField label="Due Date" value={dueDate} onChange={(event) => setDueDate(event.target.value)} />
          <TextField label="Total Billed Amount($)" disabled value={money(total, currency)} />
          <TextField label="Policy Number" maxLength={60} value={patient.policy_number} onChange={(event) => setPatientField({ policy_number: event.target.value })} />
        </FormGrid>
        {vendor ? (
          <dl className="ap-facts">
            <div><dt>Facility Name</dt><dd>{vendor.name}</dd></div>
            <div><dt>Facility Code</dt><dd>{vendor.code}</dd></div>
            <div><dt>Facility Address</dt><dd>{addressText(vendor)}</dd></div>
          </dl>
        ) : null}
        <TextArea label="Notes" value={notes} onChange={(event) => setNotes(event.target.value)} />

        <h3>Patient Details</h3>
        <FormGrid>
          <TextField label="First Name" maxLength={100} value={patient.first_name} onChange={(event) => setPatientField({ first_name: event.target.value })} />
          <TextField label="Last Name" maxLength={100} value={patient.last_name} onChange={(event) => setPatientField({ last_name: event.target.value })} />
          <SelectField label="Gender" placeholder="Select" options={GENDERS} value={patient.gender} onChange={(event) => setPatientField({ gender: event.target.value })} />
          <DateField label="DOB" max={today()} value={patient.dob} error={errors.dob} onChange={(event) => setPatientField({ dob: event.target.value })} />
        </FormGrid>

        <h3>
          Order Data{" "}
          <button type="button" className="cc-icon-button" aria-label="Add New" title="Add New" onClick={() => setLines([...lines, blank()])}>
            <PlusCircle size={16} aria-hidden />
          </button>
        </h3>
        <table className="ap-table">
          <thead>
            <tr>
              <th>Qty</th>
              <th>HCPCS / Description</th>
              <th>Billed Amount($)</th>
              <th>Modifiers</th>
              <th className="ap-num">Amount($)</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            {lines.map((line, index) => (
              <tr key={index}>
                <td>
                  <input aria-label={`Qty for line ${index + 1}`} inputMode="numeric" value={line.quantity} onChange={(event) => setLine(index, { quantity: event.target.value })} />
                </td>
                <td>
                  <input aria-label={`Description for line ${index + 1}`} value={line.description} onChange={(event) => setLine(index, { description: event.target.value })} />
                </td>
                <td>
                  <input aria-label={`Billed amount for line ${index + 1}`} inputMode="decimal" value={line.cost} onChange={(event) => setLine(index, { cost: event.target.value })} />
                </td>
                <td>
                  <input aria-label={`Modifiers for line ${index + 1}`} placeholder="NU, KX" value={line.modifiers} onChange={(event) => setLine(index, { modifiers: event.target.value })} />
                </td>
                <td className="ap-num">{money((minorFrom(line.cost) ?? 0) * (Number(line.quantity) || 0), currency)}</td>
                <td>
                  <button type="button" className="cc-icon-button" aria-label={`Delete line ${index + 1}`} title="Delete" onClick={() => setLines(lines.filter((_, at) => at !== index))}>
                    <Trash2 size={16} aria-hidden />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {Object.entries(errors)
          .filter(([key]) => key.startsWith("line"))
          .map(([key, text]) => (
            <ErrorLine key={key} text={text} />
          ))}
        <ErrorLine text={error} />
        {duplicate !== null ? (
          <div className="ap-actions">
            <button type="button" className="cc-btn cc-btn-warn" disabled={busy} onClick={() => void save(duplicate, true)}>
              Not a Duplicate, Save
            </button>
          </div>
        ) : null}
        <div className="ap-actions">
          {access.canWrite("payables.change") ? (
            <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void save(false)}>
              Save &amp; Next
            </button>
          ) : null}
          {access.canWrite("payables.approve") ? (
            <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void save(true)}>
              Save &amp; Approve
            </button>
          ) : null}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(`${AP}/apInbox`)}>
            Cancel
          </button>
        </div>
      </section>
    </ApLayout>
  );
}
