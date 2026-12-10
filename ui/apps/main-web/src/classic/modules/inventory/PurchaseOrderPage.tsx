import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CirclePlus, ListOrdered, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchMovements, fetchSerials, saveAssetNumbers, type Serial } from "../../../features/inventory/api";
import {
  addPoNote,
  CARRIER_TEXT,
  fetchPoDetailHistory,
  fetchPoDetails,
  fetchPoNotes,
  savePoDetails,
  type DetailChange,
  type PoDetails,
} from "../../../features/inventory/purchasing";
import {
  addPo,
  approvePo,
  copyPo,
  fetchPo,
  fetchPoHistory,
  fetchReceipts,
  movePo,
  receiptKey,
  receive,
  savePo,
  saveTracking,
  sendPo,
  trackPo,
  type PoLineInput,
  type PurchaseOrder,
  type SendVia,
} from "../../../features/payables/api";
import {
  Checkbox,
  DataGrid,
  DateField,
  Dialog,
  formatAddress,
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicHeader,
  useConfirm,
  type GridColumn,
} from "../../components";
import { TERMS } from "./VendorPage";
import {
  dateTimeText,
  fromMinor,
  hcpcsOptions,
  money,
  PATHS,
  PO_STATUS_TEXT,
  toMinor,
  useBranches,
  useListOptions,
  useLookups,
  vendorOptions,
  warehouseOptions,
  withCurrent,
  type Lookups,
} from "./lib";
import { AuditGrid, DocumentsTab, NotesTab, Section, SerialNumbersDialog, useRunner, type AuditRow } from "./parts";

/** The old Add / Edit Purchase Order page: general, vendor and warehouse information, the
 *  product lines, and the Documents, Serial Numbers, Notes, Track and Audit tabs. Purchase
 *  orders are the payables module's; receiving puts the goods into inventory. */

interface Line {
  key: string;
  id?: string;
  item_id: string | null;
  description: string;
  quantity: string;
  cost: string;
  received: number;
  receiveNow: string;
  lot: string;
  expires: string;
  serials: string[];
  assets: string[];
  returned: string;
  cancelled: string;
}

type Billing = Required<NonNullable<PoDetails["billing"]>>;
type FullDetails = Required<PoDetails> & { billing: Billing };

const BLANK_PO_DETAILS: FullDetails = {
  branch_id: null,
  shipping_terms: "",
  shipping_cost: null,
  location_id: null,
  warehouse_notes: "",
  billing: { line1: "", line2: "", city: "", region: "", postal_code: "" },
  same_as_billing: false,
  lines: [],
  tracking: [],
};

const fullDetails = (details: PoDetails | null | undefined): FullDetails => ({
  ...BLANK_PO_DETAILS,
  ...(details ?? {}),
  billing: { ...BLANK_PO_DETAILS.billing, ...(details?.billing ?? {}) } as Billing,
});

const CARRIERS = Object.entries(CARRIER_TEXT).map(([value, label]) => ({ value, label }));
const ZIP = /^\d{5}(-\d{4})?$/;

let counter = 0;
const nextKey = () => `line-${++counter}`;

const linesOf = (po: PurchaseOrder, details: Required<PoDetails>): Line[] =>
  po.lines.map((line) => {
    const counts = details.lines.find((row) => row.po_line_id === line.id);
    return {
      key: line.id,
      id: line.id,
      item_id: line.item_id,
      description: line.description,
      quantity: String(line.quantity),
      cost: fromMinor(line.unit_cost),
      received: line.received,
      receiveNow: "",
      lot: "",
      expires: "",
      serials: [],
      assets: [],
      returned: counts?.returned ? String(counts.returned) : "",
      cancelled: counts?.cancelled ? String(counts.cancelled) : "",
    };
  });

const toInput = (line: Line): PoLineInput => ({
  item_id: line.item_id ?? undefined,
  description: line.description,
  quantity: Number(line.quantity),
  unit_cost: toMinor(line.cost) ?? 0,
});

/* ---------- product add dialog ---------- */

function ProductAddDialog({ lookups, vendorId, onAdd, onClose }: { lookups: Lookups; vendorId: string; onAdd: (line: Line) => void; onClose: () => void }) {
  const [quantity, setQuantity] = useState("1");
  const [hcpcs, setHcpcs] = useState("");
  const [itemId, setItemId] = useState("");
  const [cost, setCost] = useState("");
  const [error, setError] = useState("");
  const item = lookups.item(itemId);
  const products = lookups.items.filter((row) => row.active && (!hcpcs || row.billing_code === hcpcs));
  const pick = (id: string) => {
    setItemId(id);
    const catalog = lookups.vendorItems.find((row) => row.item_id === id && row.vendor_id === vendorId && row.active);
    const found = lookups.item(id);
    setCost(fromMinor(catalog?.unit_cost ?? found?.unit_cost ?? null));
  };
  const add = () => {
    const qty = Number(quantity);
    if (!itemId) return setError("Product is Required");
    if (!Number.isInteger(qty) || qty < 1) return setError("Quantity should be greater than zero");
    if (toMinor(cost) === null) return setError("Per Unit Cost is Required");
    onAdd({
      key: nextKey(),
      item_id: itemId,
      description: "",
      quantity,
      cost,
      received: 0,
      receiveNow: "",
      lot: "",
      expires: "",
      serials: [],
      assets: [],
      returned: "",
      cancelled: "",
    });
  };
  return (
    <Dialog
      title="Product Details"
      onClose={onClose}
      width={640}
      actions={
        <>
          <button type="button" className="cc-btn inv-green" onClick={add}>
            Add
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Quantity" required type="number" min={1} value={quantity} onChange={(event) => setQuantity(event.target.value)} />
        <SelectField label="HCPCS" placeholder="Select HCPCS" options={hcpcsOptions(lookups)} value={hcpcs} onChange={(event) => setHcpcs(event.target.value)} />
        <SelectField
          label="Products"
          required
          placeholder="Select Product Code"
          options={products.map((row) => ({
            value: row.id,
            label: `${row.code} - ${row.name}`,
          }))}
          value={itemId}
          onChange={(event) => pick(event.target.value)}
        />
        <TextField label="UOM" value={item?.unit ?? ""} readOnly />
        <TextField label="Per Unit Cost" required inputMode="decimal" value={cost} onChange={(event) => setCost(event.target.value)} />
      </FormGrid>
      {error ? (
        <p className="cc-field-error" role="alert">
          {error}
        </p>
      ) : null}
    </Dialog>
  );
}

/* ---------- receiving details (lot or serial numbers) ---------- */

function LotDialog({ line, onSave, onClose }: { line: Line; onSave: (lot: string, expires: string) => void; onClose: () => void }) {
  const [lot, setLot] = useState(line.lot);
  const [expires, setExpires] = useState(line.expires);
  return (
    <Dialog
      title="Lot Details"
      onClose={onClose}
      width={480}
      actions={
        <>
          <button type="button" className="cc-btn inv-green" disabled={!lot.trim()} onClick={() => onSave(lot.trim(), expires)}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Lot Number" required value={lot} onChange={(event) => setLot(event.target.value)} maxLength={60} />
        <DateField label="Expiration Date" value={expires} onChange={(event) => setExpires(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

/* ---------- preview ---------- */

function PreviewDialog({ po, lookups, warehouseId, onEmail, onClose }: { po: PurchaseOrder; lookups: Lookups; warehouseId: string; onEmail?: () => void; onClose: () => void }) {
  const vendor = lookups.vendor(po.vendor_id);
  const address = vendor?.addresses.find((row) => row.kind === "order_from") ?? vendor?.addresses[0];
  const place = lookups.locations.find((row) => row.id === warehouseId);
  return (
    <Dialog
      title="Preview Your Order"
      onClose={onClose}
      width={820}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => window.print()}>
            Print
          </button>
          {onEmail ? (
            <button type="button" className="cc-btn cc-btn-accent" onClick={onEmail}>
              E-mail
            </button>
          ) : null}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <div className="inv-preview">
        <h3>Purchase Order {po.number}</h3>
        <div className="inv-columns">
          <div>
            <strong>Vendor</strong>
            <div>{vendor?.name}</div>
            <div>
              {address
                ? formatAddress({
                    line1: address.line1,
                    line2: address.line2 ?? "",
                    city: address.city ?? "",
                    state: address.region ?? "",
                    postal_code: address.postal_code ?? "",
                  })
                : ""}
            </div>
            <div>{vendor?.phone}</div>
            <div>{vendor?.email}</div>
          </div>
          <div>
            <strong>Ship To</strong>
            <div>{place?.name}</div>
            <div>{place ? [place.place.line1, place.place.line2, place.place.city, place.place.region, place.place.postal_code].filter(Boolean).join(", ") : ""}</div>
            <div>{place?.place.phone}</div>
          </div>
          <div>
            <strong>Date</strong>
            <div>{dateTimeText(po.created_at)}</div>
            <strong>Status</strong>
            <div>{PO_STATUS_TEXT[po.status] ?? po.status}</div>
          </div>
        </div>
        <table style={{ marginTop: 12 }}>
          <thead>
            <tr>
              <th>Product ID</th>
              <th>Description</th>
              <th>Qty</th>
              <th>Unit Cost</th>
              <th>Total Cost</th>
            </tr>
          </thead>
          <tbody>
            {po.lines.map((line) => (
              <tr key={line.id}>
                <td>{lookups.item(line.item_id)?.code ?? line.vendor_part_number}</td>
                <td>{line.description || lookups.item(line.item_id)?.name}</td>
                <td>{line.quantity}</td>
                <td>{money(line.unit_cost, po.currency)}</td>
                <td>{money(line.amount, po.currency)}</td>
              </tr>
            ))}
            <tr>
              <td colSpan={4}>
                <strong>Total</strong>
              </td>
              <td>
                <strong>{money(po.total, po.currency)}</strong>
              </td>
            </tr>
          </tbody>
        </table>
        {po.notes ? (
          <p>
            <strong>Comments or Special Instructions:</strong> {po.notes}
          </p>
        ) : null}
      </div>
    </Dialog>
  );
}

/* ---------- send and reason dialogs ---------- */

function SendDialog({ po, lookups, onClose, onSent }: { po: PurchaseOrder; lookups: Lookups; onClose: () => void; onSent: () => void }) {
  const { tenant } = useWorkspace();
  const { busy, run } = useRunner();
  const vendor = lookups.vendor(po.vendor_id);
  const [via, setVia] = useState<SendVia>("email");
  const [to, setTo] = useState(vendor?.email ?? "");
  const [reference, setReference] = useState("");
  return (
    <Dialog
      title="Send Purchase Order"
      onClose={onClose}
      width={520}
      actions={
        <>
          <button
            type="button"
            className="cc-btn inv-green"
            disabled={busy || (via === "email" && !to.trim())}
            onClick={() =>
              void run(async () => {
                await sendPo(tenant.id, po.id, via, to, reference);
                onSent();
              }, "Purchase order sent successfully.")
            }
          >
            Send
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Send By"
          options={[
            { value: "email", label: "E-mail" },
            { value: "edi", label: "EDI" },
            { value: "portal", label: "Vendor Portal" },
            { value: "other", label: "Phone or Paper" },
          ]}
          value={via}
          onChange={(event) => setVia(event.target.value as SendVia)}
        />
        <TextField label="To" value={to} onChange={(event) => setTo(event.target.value)} />
        <TextField label="Confirmation No" value={reference} onChange={(event) => setReference(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

function ReasonDialog({ title, onSave, onClose }: { title: string; onSave: (reason: string) => void; onClose: () => void }) {
  const [reason, setReason] = useState("");
  return (
    <Dialog
      title={title}
      onClose={onClose}
      width={480}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-warn" disabled={!reason.trim()} onClick={() => onSave(reason)}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <TextArea label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} />
    </Dialog>
  );
}

/* ---------- tabs ---------- */

interface TrackRow {
  tracking: string;
  carrier: string;
  notes: string;
  added_at: string;
  status: string;
}

/** The order's tracking numbers with the carrier and notes typed for each, and what the
 *  carrier says now. Carrier lookups need the client's own UPS, USPS or FedEx account. */
function TrackTab({ po, details, canChange, onSaved }: { po: PurchaseOrder; details: Required<PoDetails>; canChange: boolean; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const { busy, run } = useRunner();
  const [adding, setAdding] = useState(false);
  const [number, setNumber] = useState("");
  const [carrier, setCarrier] = useState("");
  const [notes, setNotes] = useState("");
  const live = useQuery({
    queryKey: ["classic-inventory", tenant.id, "po-tracking", po.id, po.tracking.join(",")],
    enabled: po.tracking.length > 0,
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: () => trackPo(tenant.id, po.id),
  });
  const rows: TrackRow[] = po.tracking.map((tracking) => {
    const note = details.tracking.find((row) => row.number === tracking);
    const answer = live.data?.find((row) => row.number === tracking);
    return {
      tracking,
      carrier: CARRIER_TEXT[note?.carrier ?? ""] ?? (answer?.carrier ? (CARRIER_TEXT[answer.carrier] ?? answer.carrier) : ""),
      notes: note?.notes ?? "",
      added_at: note?.added_at ?? "",
      status: answer ? answer.problem || answer.detail || answer.status : "",
    };
  });
  const keepTracking = (numbers: string[], added?: { number: string; carrier: string; notes: string }) =>
    savePoDetails(tenant.id, po.id, {
      ...details,
      tracking: [...details.tracking.filter((row) => numbers.includes(row.number) && row.number !== added?.number), ...(added ? [added] : [])],
    });
  const columns: GridColumn<TrackRow>[] = [
    { id: "carrier", header: "Shipping Carrier" },
    { id: "tracking", header: "Tracking No." },
    { id: "notes", header: "Notes" },
    { id: "status", header: "Status" },
    { id: "created", header: "Created On", value: (row) => row.added_at, cell: (row) => dateTimeText(row.added_at) },
    {
      id: "remove",
      header: "Action",
      sortable: false,
      filter: false,
      width: 70,
      cell: (row) =>
        canChange ? (
          <button
            type="button"
            className="inv-icon-btn inv-danger"
            aria-label={`Delete ${row.tracking}`}
            onClick={() =>
              void run(async () => {
                const numbers = po.tracking.filter((value) => value !== row.tracking);
                await saveTracking(tenant.id, po.id, numbers);
                await keepTracking(numbers);
                onSaved();
              }, "Track deleted successfully.")
            }
          >
            <Trash2 size={15} />
          </button>
        ) : null,
    },
  ];
  return (
    <div className="inv-page">
      <DataGrid
        label="Track"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.tracking}
        emptyText="No Records Found"
        toolbar={
          canChange ? (
            <button type="button" className="cc-btn cc-btn-accent" onClick={() => setAdding(true)}>
              Add Track
            </button>
          ) : undefined
        }
      />
      {adding ? (
        <Dialog
          title="Track"
          onClose={() => setAdding(false)}
          width={520}
          actions={
            <>
              <button
                type="button"
                className="cc-btn inv-green"
                disabled={busy || !number.trim()}
                onClick={() =>
                  void run(async () => {
                    const numbers = [...new Set([...po.tracking, number.trim()])];
                    await saveTracking(tenant.id, po.id, numbers);
                    await keepTracking(numbers, { number: number.trim(), carrier, notes: notes.trim() });
                    setNumber("");
                    setCarrier("");
                    setNotes("");
                    setAdding(false);
                    onSaved();
                  }, "Track added successfully.")
                }
              >
                Save
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAdding(false)}>
                Cancel
              </button>
            </>
          }
        >
          <FormGrid>
            <SelectField label="Carrier" options={CARRIERS} placeholder="Select" value={carrier} onChange={(event) => setCarrier(event.target.value)} />
            <TextField label="Tracking No." required value={number} onChange={(event) => setNumber(event.target.value)} maxLength={60} />
          </FormGrid>
          <TextArea label="Notes" placeholder="Notes" value={notes} onChange={(event) => setNotes(event.target.value)} maxLength={500} />
        </Dialog>
      ) : null}
    </div>
  );
}

/** Detail changes as audit rows: one row for each field changed. */
export const detailRows = (changes: DetailChange[], person: (id: string | null | undefined) => string): AuditRow[] =>
  changes.flatMap((change) =>
    (change.fields.length ? change.fields : [{ field: "Details", before: "", after: "" }]).map((field, index) => ({
      id: `${change.id}-${index}`,
      at: change.at,
      action: change.action === "added" ? "Added" : "Updated",
      field: field.field,
      before: field.before,
      after: field.after,
      by: person(change.by_user),
    })),
  );

function AuditTab({ po, lookups }: { po: PurchaseOrder; lookups: Lookups }) {
  const { tenant } = useWorkspace();
  const history = useQuery({
    queryKey: ["classic-inventory", tenant.id, "po-history", po.id, po.updated_at],
    retry: false,
    queryFn: async () => {
      const [moves, changes] = await Promise.all([fetchPoHistory(tenant.id, po.id), fetchPoDetailHistory(tenant.id, po.id).catch(() => [] as DetailChange[])]);
      return { moves, changes };
    },
  });
  const rows: AuditRow[] = [
    ...(history.data?.moves ?? []).map((move, index) => ({
      id: `${move.at}-${index}`,
      at: move.at,
      action: move.from_status ? "Status Changed" : "Created",
      field: move.reason ? `Status (${move.reason})` : "Status",
      before: move.from_status ? (PO_STATUS_TEXT[move.from_status] ?? move.from_status) : "",
      after: PO_STATUS_TEXT[move.to_status] ?? move.to_status,
      by: lookups.person(move.by_user) || move.origin,
    })),
    ...detailRows(history.data?.changes ?? [], lookups.person),
  ].sort((a, b) => b.at.localeCompare(a.at));
  return <AuditGrid rows={rows} loading={history.isPending} error={history.error} />;
}

interface PoSerialRow {
  serial: Serial;
  received_on: string;
}

/** The serial units received on this order: each receipt line's stock movements name the
 *  units they brought in. */
function PoSerialsTab({ po, lookups }: { po: PurchaseOrder; lookups: Lookups }) {
  const { tenant } = useWorkspace();
  const found = useQuery({
    queryKey: ["classic-inventory", tenant.id, "po-serials", po.id, po.updated_at],
    retry: false,
    queryFn: async () => {
      const receipts = await fetchReceipts(tenant.id, po.id);
      const receivedOn = new Map<string, string>();
      for (const receipt of receipts) for (const line of receipt.lines) for (const id of line.movement_ids) receivedOn.set(id, receipt.received_on);
      const items = [...new Set(po.lines.map((line) => line.item_id).filter((id): id is string => Boolean(id && lookups.item(id)?.serialized)))];
      const rows: PoSerialRow[] = [];
      for (const itemId of items) {
        const [movements, serials] = await Promise.all([fetchMovements(tenant.id, { item_id: itemId, kind: "receive", limit: 200 }), fetchSerials(tenant.id, { item_id: itemId, limit: 200 })]);
        for (const movement of movements.rows) {
          const day = receivedOn.get(movement.id);
          const serial = movement.serial_id ? serials.rows.find((row) => row.id === movement.serial_id) : undefined;
          if (day !== undefined && serial) rows.push({ serial, received_on: day });
        }
      }
      return rows;
    },
  });
  const columns: GridColumn<PoSerialRow>[] = [
    { id: "product", header: "Product", value: (row) => lookups.itemName(row.serial.item_id) },
    { id: "serial", header: "Serial No", value: (row) => row.serial.serial },
    { id: "asset", header: "Asset Number", value: (row) => row.serial.asset_number },
    { id: "warehouse", header: "Warehouse", value: (row) => lookups.location(row.serial.location_id) },
    { id: "status", header: "Status", width: 120, value: (row) => row.serial.status },
    { id: "received", header: "Received On", width: 120, value: (row) => row.received_on },
  ];
  return (
    <DataGrid
      label="Serial Numbers"
      columns={columns}
      rows={found.data ?? []}
      rowKey={(row) => row.serial.id}
      loading={found.isPending}
      error={found.error ? String((found.error as Error).message ?? found.error) : undefined}
      emptyText="No Records Found"
      exportName="po-serial-numbers"
    />
  );
}

/* ---------- the page ---------- */

function PoForm({ po, saved }: { po: PurchaseOrder | null; saved: PoDetails | null }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const kept = fullDetails(saved);
  const branches = useBranches();
  const shippingTerms = withCurrent(useListOptions("shipping_terms"), kept.shipping_terms);
  const [branchId, setBranchId] = useState(kept.branch_id ?? "");
  const [terms, setTerms] = useState(kept.shipping_terms);
  const [shippingCost, setShippingCost] = useState(fromMinor(kept.shipping_cost));
  const [warehouseNotes, setWarehouseNotes] = useState(kept.warehouse_notes);
  const [billing, setBilling] = useState(kept.billing);
  const [sameAsBilling, setSameAsBilling] = useState(kept.same_as_billing);
  const setBill = (key: keyof typeof billing, value: string) => setBilling((current) => ({ ...current, [key]: value }));
  const access = useClassicAccess();
  const navigate = useNavigate();
  const client = useQueryClient();
  const confirm = useConfirm();
  const { busy, run } = useRunner();
  const [vendorId, setVendorId] = useState(po?.vendor_id ?? "");
  const [warehouseId, setWarehouseId] = useState(kept.location_id ?? "");
  const [notes, setNotes] = useState(po?.notes ?? "");
  const [lines, setLines] = useState<Line[]>(() => (po ? linesOf(po, kept) : []));
  const [adding, setAdding] = useState(false);
  const [details, setDetails] = useState<Line | null>(null);
  const [preview, setPreview] = useState(false);
  const [sending, setSending] = useState(false);
  const [asking, setAsking] = useState<"closed" | "cancelled" | null>(null);
  const [error, setError] = useState("");
  const status = po?.status ?? "draft";
  const canChange = access.canWrite("payables.change");
  const editable = canChange && status === "draft";
  const receivable = canChange && (status === "sent" || status === "partly_received");
  /** Branch, shipping, warehouse and the returned and cancelled counts can be changed until the
   *  order is cancelled. */
  const detailsEditable = canChange && status !== "cancelled";
  const vendor = lookups.vendor(vendorId);
  const vendorAddress = vendor?.addresses.find((row) => row.kind === "order_from") ?? vendor?.addresses[0];
  const place = lookups.locations.find((row) => row.id === warehouseId)?.place;
  const total = lines.reduce((sum, line) => sum + (toMinor(line.cost) ?? 0) * (Number(line.quantity) || 0), 0);
  const anyReceived = lines.some((line) => line.received > 0);

  const refresh = async () => {
    await client.invalidateQueries({
      queryKey: ["classic-inventory", tenant.id],
    });
  };
  const setLine = (key: string, change: Partial<Line>) => setLines((current) => current.map((line) => (line.key === key ? { ...line, ...change } : line)));

  const check = (): boolean => {
    if (!vendorId) return (setError("Vendor is Required"), false);
    if (!lines.length) return (setError("Add at least one product."), false);
    for (const line of lines) {
      const qty = Number(line.quantity);
      if (!Number.isInteger(qty) || qty < 1) return (setError("Quantity should be greater than zero"), false);
      if (toMinor(line.cost) === null) return (setError("Unit Cost is Required"), false);
      const returned = Number(line.returned || "0");
      const cancelled = Number(line.cancelled || "0");
      if (!Number.isInteger(returned) || returned < 0 || returned > line.received) return (setError("Return should not be greater than Received."), false);
      if (!Number.isInteger(cancelled) || cancelled < 0 || cancelled > qty - line.received) return (setError("Cancelled should not be greater than the quantity not yet received."), false);
    }
    if (shippingCost.trim() && toMinor(shippingCost) === null) return (setError("Enter the Shipping Cost like 12.50"), false);
    if (billing.postal_code.trim() && !ZIP.test(billing.postal_code.trim())) return (setError("Enter the billing Zip Code as xxxxx or xxxxx-xxxx"), false);
    setError("");
    return true;
  };

  const detailsOf = (lineIds: Map<string, string>): PoDetails => ({
    branch_id: branchId || null,
    shipping_terms: terms,
    shipping_cost: shippingCost.trim() ? toMinor(shippingCost) : null,
    location_id: warehouseId || null,
    warehouse_notes: warehouseNotes.trim(),
    billing: {
      line1: billing.line1.trim(),
      line2: billing.line2.trim(),
      city: billing.city.trim(),
      region: billing.region.trim(),
      postal_code: billing.postal_code.trim(),
    },
    same_as_billing: sameAsBilling,
    lines: lines
      .map((line) => ({ id: line.id ?? lineIds.get(line.key), returned: Number(line.returned || "0"), cancelled: Number(line.cancelled || "0") }))
      .filter((line): line is { id: string; returned: number; cancelled: number } => Boolean(line.id) && (line.returned > 0 || line.cancelled > 0))
      .map((line) => ({ po_line_id: line.id, returned: line.returned, cancelled: line.cancelled })),
    tracking: kept.tracking,
  });

  const save = () => {
    if (!check()) return;
    void run(
      async () => {
        if (po && !editable) {
          await savePoDetails(tenant.id, po.id, detailsOf(new Map()));
          await refresh();
          return po;
        }
        const saved = po
          ? await savePo(tenant.id, po.id, {
              expected_on: po.expected_on,
              notes,
              lines: lines.map(toInput),
            })
          : await addPo(tenant.id, {
              vendor_id: vendorId,
              notes,
              lines: lines.map(toInput),
            });
        await savePoDetails(tenant.id, saved.id, detailsOf(new Map()));
        await refresh();
        if (!po) void navigate(PATHS.purchaseOrder(saved.id), { replace: true });
        return saved;
      },
      po ? "Purchase order updated successfully." : "Purchase order added successfully.",
    );
  };

  const complete = () => {
    if (!po) return;
    const chosen = lines.filter((line) => Number(line.receiveNow) > 0);
    if (!warehouseId) return setError("Warehouse is Required to receive the products.");
    if (!chosen.length) return setError("Enter the Received quantity of at least one product.");
    for (const line of chosen) {
      const now = Number(line.receiveNow);
      const item = lookups.item(line.item_id);
      if (!Number.isInteger(now) || now + line.received > Number(line.quantity)) return setError("Received should not be greater than Qty.");
      if (item?.serialized && line.serials.length !== now) return setError(`Enter ${now} serial number${now === 1 ? "" : "s"} for ${item.code}.`);
      if (item?.lot_tracked && !line.lot) return setError(`Enter the lot number for ${item.code}.`);
    }
    setError("");
    void run(async () => {
      await receive(tenant.id, po.id, {
        key: receiptKey(),
        location_id: warehouseId,
        lines: chosen.map((line) => ({
          po_line_id: line.id!,
          quantity: Number(line.receiveNow),
          lot: line.lot,
          expires_on: line.expires || null,
          serials: line.serials,
        })),
      });
      for (const line of chosen) {
        const numbers = line.serials.map((serial, index) => ({ serial, asset_number: line.assets[index] ?? "" })).filter((row) => row.asset_number);
        if (line.item_id && numbers.length) await saveAssetNumbers(tenant.id, line.item_id, numbers);
      }
      if (warehouseId !== (kept.location_id ?? "")) await savePoDetails(tenant.id, po.id, detailsOf(new Map()));
      await refresh();
    }, "Products received successfully.");
  };

  const approve = async () => {
    if (!po) return;
    if (
      !(await confirm({
        message: `Approve purchase order ${po.number} for ${money(po.total, po.currency)}?`,
      }))
    )
      return;
    await run(async () => {
      await approvePo(tenant.id, po.id);
      await refresh();
    }, "Purchase order approved successfully.");
  };

  const again = () =>
    po &&
    void run(async () => {
      const made = await copyPo(tenant.id, po.id);
      await refresh();
      void navigate(PATHS.purchaseOrder(made.id));
    }, "A new purchase order was made from this one.");

  const canApprove = access.canWrite("payables.approve");
  const header = useMemo(
    () => ({
      title: po ? `Edit Purchase Order ${po.number}` : "Add Purchase Order",
      actions: po ? (
        <>
          {status === "draft" && canApprove ? (
            <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void approve()}>
              Approve
            </button>
          ) : null}
          {status === "approved" && canChange ? (
            <button type="button" className="cc-btn cc-btn-accent" onClick={() => setSending(true)}>
              Send
            </button>
          ) : null}
          {status === "partly_received" && canChange ? (
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAsking("closed")}>
              Close Short
            </button>
          ) : null}
          {["draft", "approved", "sent"].includes(status) && !anyReceived && canChange ? (
            <button type="button" className="cc-btn cc-btn-warn" onClick={() => setAsking("cancelled")}>
              Cancel Order
            </button>
          ) : null}
          {status !== "draft" && canChange ? (
            <button type="button" className="cc-btn cc-btn-stroked" disabled={busy} onClick={again}>
              Order Again
            </button>
          ) : null}
        </>
      ) : undefined,
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [po?.id, po?.number, po?.updated_at, status, canApprove, canChange, anyReceived, busy],
  );
  useClassicHeader(header);

  const vendorChoices = vendorOptions(lookups);
  if (vendor && !vendorChoices.some((row) => row.value === vendor.id)) vendorChoices.push({ value: vendor.id, label: vendor.name });

  return (
    <div className="inv-page">
      <Section title="General Information">
        <FormGrid>
          <TextField label="Transaction ID" value={po?.number ?? ""} readOnly disabled />
          <TextField label="Legacy PO ID" value={po?.source === "legacy" ? po.number : ""} readOnly disabled />
          <TextField label="Confirmation No" value={po?.sent_reference ?? ""} readOnly disabled />
          <TextField label="Status" value={PO_STATUS_TEXT[status] ?? status} readOnly disabled />
          <SelectField
            label="Branch Office"
            options={withCurrent(
              branches.map((row) => ({ value: row.id, label: row.name })),
              branchId,
              "Branch no longer listed",
            )}
            placeholder="Select"
            value={branchId}
            disabled={!detailsEditable && Boolean(po)}
            onChange={(event) => setBranchId(event.target.value)}
          />
          <TextField label="Requisitioner" value={lookups.person(po?.created_by)} readOnly disabled />
          <SelectField
            label="Shipping Terms"
            options={shippingTerms}
            placeholder="Select"
            value={terms}
            disabled={!detailsEditable && Boolean(po)}
            onChange={(event) => setTerms(event.target.value)}
          />
          <TextField
            label="Shipping Cost"
            inputMode="decimal"
            value={shippingCost}
            disabled={!detailsEditable && Boolean(po)}
            onChange={(event) => setShippingCost(event.target.value)}
          />
        </FormGrid>
      </Section>
      <div className="inv-columns">
        <Section title="Vendor Information">
          <FormGrid>
            <SelectField
              label="Vendor"
              required
              placeholder="Select"
              options={vendorChoices}
              value={vendorId}
              disabled={Boolean(po)}
              onChange={(event) => setVendorId(event.target.value)}
            />
            <TextField label="Phone" value={vendor?.phone ?? ""} readOnly disabled />
            <TextField label="E-mail" value={vendor?.email ?? ""} readOnly disabled />
            <TextField label="Terms" value={vendor ? (TERMS.find((row) => row.value === String(vendor.terms_days))?.label ?? `Net ${vendor.terms_days}`) : ""} readOnly disabled />
            <TextField label="Address 1" value={vendorAddress?.line1 ?? ""} readOnly disabled />
            <TextField label="Address 2" value={vendorAddress?.line2 ?? ""} readOnly disabled />
            <TextField label="Zip Code" value={vendorAddress?.postal_code ?? ""} readOnly disabled />
            <TextField label="City" value={vendorAddress?.city ?? ""} readOnly disabled />
            <TextField label="State" value={vendorAddress?.region ?? ""} readOnly disabled />
          </FormGrid>
        </Section>
        <Section title="Warehouse Information">
          <FormGrid>
            <SelectField
              label="Warehouse"
              placeholder="Select"
              options={warehouseOptions(lookups)}
              value={warehouseId}
              disabled={!detailsEditable && Boolean(po)}
              onChange={(event) => setWarehouseId(event.target.value)}
              hint="Where the products are received."
            />
            <TextField label="Phone" value={place?.phone ?? ""} readOnly disabled />
            <TextField
              label="Notes"
              value={warehouseNotes}
              maxLength={500}
              disabled={!detailsEditable && Boolean(po)}
              onChange={(event) => setWarehouseNotes(event.target.value)}
            />
          </FormGrid>
          <h3 className="inv-section-title">Billing Address</h3>
          <FormGrid>
            <TextField label="Address 1" value={billing.line1} maxLength={120} disabled={!detailsEditable && Boolean(po)} onChange={(event) => setBill("line1", event.target.value)} />
            <TextField label="Address 2" value={billing.line2} maxLength={120} disabled={!detailsEditable && Boolean(po)} onChange={(event) => setBill("line2", event.target.value)} />
            <TextField
              label="Zip Code"
              placeholder="xxxxx-xxxx"
              value={billing.postal_code}
              maxLength={10}
              disabled={!detailsEditable && Boolean(po)}
              onChange={(event) => setBill("postal_code", event.target.value)}
            />
            <TextField label="City" value={billing.city} maxLength={80} disabled={!detailsEditable && Boolean(po)} onChange={(event) => setBill("city", event.target.value)} />
            <TextField label="State" value={billing.region} maxLength={40} disabled={!detailsEditable && Boolean(po)} onChange={(event) => setBill("region", event.target.value)} />
          </FormGrid>
          <h3 className="inv-section-title">Shipping Address</h3>
          <Checkbox
            label="Same as Billing Address"
            checked={sameAsBilling}
            disabled={!detailsEditable && Boolean(po)}
            onChange={(event) => setSameAsBilling(event.target.checked)}
          />
          <FormGrid>
            <TextField label="Address 1" value={(sameAsBilling ? billing.line1 : place?.line1) ?? ""} readOnly disabled />
            <TextField label="Address 2" value={(sameAsBilling ? billing.line2 : place?.line2) ?? ""} readOnly disabled />
            <TextField label="Zip Code" value={(sameAsBilling ? billing.postal_code : place?.postal_code) ?? ""} readOnly disabled />
            <TextField label="City" value={(sameAsBilling ? billing.city : place?.city) ?? ""} readOnly disabled />
            <TextField label="State" value={(sameAsBilling ? billing.region : place?.region) ?? ""} readOnly disabled />
          </FormGrid>
        </Section>
      </div>
      <Section title="Comments or Special Instructions">
        <TextArea label="Comments or Special Instructions" value={notes} disabled={!editable && Boolean(po)} onChange={(event) => setNotes(event.target.value)} maxLength={2000} />
      </Section>
      <Section
        title="Product Details"
        actions={
          editable ? (
            <button type="button" className="inv-icon-btn" aria-label="Add Product" title="Add Product" disabled={!vendorId} onClick={() => setAdding(true)}>
              <CirclePlus size={20} />
            </button>
          ) : undefined
        }
      >
        {lines.length ? (
          <div className="inv-lines">
            <table aria-label="Product Details">
              <thead>
                <tr>
                  <th>
                    Qty<span className="cc-required"> *</span>
                  </th>
                  <th>HCPCS</th>
                  <th>Product</th>
                  <th>Unit Cost($)</th>
                  <th>Total Cost($)</th>
                  <th>Total Qty</th>
                  <th>UOM</th>
                  <th>Received</th>
                  <th>Return</th>
                  <th>Cancelled</th>
                  <th>Delete</th>
                </tr>
              </thead>
              <tbody>
                {lines.map((line) => {
                  const item = lookups.item(line.item_id);
                  const left = Number(line.quantity) - line.received;
                  return (
                    <tr key={line.key}>
                      <td style={{ width: 80 }}>
                        <input
                          aria-label={`Qty ${item?.code ?? line.description}`}
                          type="number"
                          min={1}
                          value={line.quantity}
                          disabled={!editable}
                          onChange={(event) => setLine(line.key, { quantity: event.target.value })}
                        />
                      </td>
                      <td>{item?.billing_code}</td>
                      <td>{item ? `${item.code} - ${item.name}` : line.description}</td>
                      <td style={{ width: 100 }}>
                        <input
                          aria-label={`Unit Cost ${item?.code ?? line.description}`}
                          inputMode="decimal"
                          value={line.cost}
                          disabled={!editable}
                          onChange={(event) => setLine(line.key, { cost: event.target.value })}
                        />
                      </td>
                      <td className="inv-num">{money((toMinor(line.cost) ?? 0) * (Number(line.quantity) || 0), po?.currency)}</td>
                      <td className="inv-num">{line.quantity}</td>
                      <td>{item?.unit}</td>
                      <td style={{ width: 150 }}>
                        <span>{line.received}</span>
                        {receivable && left > 0 && line.id ? (
                          <span
                            style={{
                              display: "inline-flex",
                              gap: 4,
                              alignItems: "center",
                              marginLeft: 6,
                            }}
                          >
                            <input
                              aria-label={`Receive now ${item?.code ?? line.description}`}
                              type="number"
                              min={0}
                              max={left}
                              placeholder="+0"
                              style={{ width: 60 }}
                              value={line.receiveNow}
                              onChange={(event) =>
                                setLine(line.key, {
                                  receiveNow: event.target.value,
                                })
                              }
                            />
                            {item?.serialized || item?.lot_tracked ? (
                              <button
                                type="button"
                                className="inv-icon-btn"
                                aria-label={`${item.serialized ? "Add/Edit Serial No" : "Lot details"} ${item.code}`}
                                title={item.serialized ? "Add/Edit Serial No" : "Lot details"}
                                onClick={() => setDetails(line)}
                              >
                                <ListOrdered size={15} />
                              </button>
                            ) : null}
                          </span>
                        ) : null}
                      </td>
                      <td>
                        <input
                          aria-label={`Return ${item?.code ?? line.description}`}
                          type="number"
                          min={0}
                          max={line.received}
                          style={{ width: 50 }}
                          value={line.returned}
                          disabled={!detailsEditable || !line.id || line.received === 0}
                          onChange={(event) => setLine(line.key, { returned: event.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          aria-label={`Cancelled ${item?.code ?? line.description}`}
                          type="number"
                          min={0}
                          max={Math.max(left, 0)}
                          style={{ width: 50 }}
                          value={line.cancelled}
                          disabled={!detailsEditable || !line.id || left <= 0}
                          onChange={(event) => setLine(line.key, { cancelled: event.target.value })}
                        />
                      </td>
                      <td>
                        <button
                          type="button"
                          className="inv-icon-btn inv-danger"
                          aria-label={`Delete ${item?.code ?? line.description}`}
                          disabled={!editable}
                          onClick={() => setLines(lines.filter((row) => row.key !== line.key))}
                        >
                          <Trash2 size={15} />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
              <tfoot>
                <tr>
                  <td colSpan={4}>Total</td>
                  <td className="inv-num">{money(total, po?.currency)}</td>
                  <td className="inv-num">{lines.reduce((sum, line) => sum + (Number(line.quantity) || 0), 0)}</td>
                  <td colSpan={5} />
                </tr>
              </tfoot>
            </table>
          </div>
        ) : (
          <p className="inv-note">{vendorId ? "No products yet. Use + to add one." : "Choose the vendor, then add products."}</p>
        )}
      </Section>
      {error ? (
        <p className="cc-alert" data-tone="error" role="alert">
          {error}
        </p>
      ) : null}
      {po ? (
        <section className="cc-card">
          <div className="cc-card-body">
            <Tabs
              label="Purchase order details"
              items={[
                {
                  id: "documents",
                  label: "Documents",
                  content: <DocumentsTab ownerType="payables_po" ownerId={po.id} />,
                },
                {
                  id: "serials",
                  label: "Serial Numbers",
                  content: <PoSerialsTab po={po} lookups={lookups} />,
                },
                {
                  id: "notes",
                  label: "Notes",
                  content: (
                    <NotesTab
                      label="Notes"
                      queryKey={["classic-inventory", tenant.id, "po-notes", po.id]}
                      load={() => fetchPoNotes(tenant.id, po.id)}
                      add={(text) => addPoNote(tenant.id, po.id, text)}
                      canAdd={canChange}
                    />
                  ),
                },
                {
                  id: "track",
                  label: `Track (${po.tracking.length})`,
                  content: <TrackTab po={po} details={kept} canChange={canChange && status !== "cancelled"} onSaved={() => void refresh()} />,
                },
                {
                  id: "audit",
                  label: "Audit",
                  content: <AuditTab po={po} lookups={lookups} />,
                },
              ]}
            />
          </div>
        </section>
      ) : null}
      <div className="inv-footer">
        {receivable ? (
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={complete}>
            Save &amp; Complete
          </button>
        ) : null}
        {po ? (
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => setPreview(true)}>
            Preview
          </button>
        ) : null}
        {editable || !po || detailsEditable ? (
          canChange ? (
            <button type="button" className="cc-btn inv-green" disabled={busy} onClick={save}>
              Save
            </button>
          ) : null
        ) : null}
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(PATHS.purchaseOrders)}>
          Cancel
        </button>
      </div>
      {adding ? (
        <ProductAddDialog
          lookups={lookups}
          vendorId={vendorId}
          onClose={() => setAdding(false)}
          onAdd={(line) => {
            setLines((current) => [...current, line]);
            setAdding(false);
          }}
        />
      ) : null}
      {details && lookups.item(details.item_id)?.serialized ? (
        <SerialNumbersDialog
          product={lookups.itemName(details.item_id)}
          quantity={Number(details.receiveNow) || 0}
          value={details.serials}
          assets={details.assets}
          onClose={() => setDetails(null)}
          onSave={(serials, assets) => {
            setLine(details.key, { serials, assets });
            setDetails(null);
          }}
        />
      ) : details ? (
        <LotDialog
          line={details}
          onClose={() => setDetails(null)}
          onSave={(lot, expires) => {
            setLine(details.key, { lot, expires });
            setDetails(null);
          }}
        />
      ) : null}
      {preview && po ? (
        <PreviewDialog
          po={po}
          lookups={lookups}
          warehouseId={warehouseId}
          onClose={() => setPreview(false)}
          onEmail={
            status === "approved" && canChange
              ? () => {
                  setPreview(false);
                  setSending(true);
                }
              : undefined
          }
        />
      ) : null}
      {sending && po ? (
        <SendDialog
          po={po}
          lookups={lookups}
          onClose={() => setSending(false)}
          onSent={() => {
            setSending(false);
            void refresh();
          }}
        />
      ) : null}
      {asking && po ? (
        <ReasonDialog
          title={asking === "closed" ? "Close Short" : "Cancel Order"}
          onClose={() => setAsking(null)}
          onSave={(reason) =>
            void run(
              async () => {
                await movePo(tenant.id, po.id, asking, reason);
                setAsking(null);
                await refresh();
              },
              asking === "closed" ? "Purchase order closed successfully." : "Purchase order cancelled successfully.",
            )
          }
        />
      ) : null}
    </div>
  );
}

export function PurchaseOrderPage() {
  const { poId } = useParams();
  const { tenant } = useWorkspace();
  const po = useQuery({
    queryKey: ["classic-inventory", tenant.id, "po", poId],
    enabled: Boolean(poId),
    retry: false,
    queryFn: () => fetchPo(tenant.id, poId!),
  });
  const details = useQuery({
    queryKey: ["classic-inventory", tenant.id, "po-details", poId],
    enabled: Boolean(poId),
    retry: false,
    queryFn: () => fetchPoDetails(tenant.id, poId!),
  });
  if (!poId) return <PoForm po={null} saved={null} />;
  return (
    <LoadState loading={po.isPending || details.isPending} error={po.error ?? details.error} onRetry={() => void Promise.all([po.refetch(), details.refetch()])}>
      {po.data && details.data ? <PoForm key={`${po.data.updated_at}-${details.dataUpdatedAt}`} po={po.data} saved={details.data} /> : null}
    </LoadState>
  );
}
