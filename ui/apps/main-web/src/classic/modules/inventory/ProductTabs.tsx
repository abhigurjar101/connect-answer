import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { addVersion, fetchSchedules, fetchVersion, fetchVersions, type FeeLine, type Schedule } from "../../../features/billing/api";
import { detailsOf, fetchItemFigures, fetchItemHistory, fetchParLevels, fetchSerials, fetchStock, setParLevel, type Item } from "../../../features/inventory/api";
import { fetchManyPoDetails } from "../../../features/inventory/purchasing";
import { fetchPos, type PurchaseOrder } from "../../../features/payables/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, DateField, Dialog, FormGrid, LoadState, SelectField, StatusChip, TextField, useClassicAccess, type GridColumn } from "../../components";
import { serialColumns } from "./columns";
import { dateText, money, PATHS, PO_STATUS_TEXT, productStatus, toMinor, useBranches, useListOptions, useLookups } from "./lib";
import { AuditGrid, Section, useRunner, type AuditRow } from "./parts";

/* ---------- Veterans' Affairs Fee Schedule ---------- */

interface FeeRow {
  id: string;
  provider: string;
  priceType: string;
  allowed: number | null;
  charge: number;
  begin: string;
  end: string;
}

const FEE_COLUMNS: GridColumn<FeeRow>[] = [
  { id: "provider", header: "Insurance Provider" },
  { id: "priceType", header: "Price Type", width: 120 },
  {
    id: "allowed",
    header: "Allowed($)",
    align: "right",
    width: 110,
    cell: (row) => money(row.allowed),
  },
  {
    id: "charge",
    header: "Charge($)",
    align: "right",
    width: 110,
    cell: (row) => money(row.charge),
  },
  {
    id: "begin",
    header: "Begin Date",
    width: 110,
    cell: (row) => dateText(row.begin),
  },
  {
    id: "end",
    header: "End Date",
    width: 110,
    cell: (row) => dateText(row.end),
  },
];

const FALLBACK_PRICE_TYPES = [
  { value: "PUR", label: "Purchase" },
  { value: "RENT", label: "Rental" },
];

export const ALLOWED_FREQUENCIES = ["1 per day", "1 per week", "1 per month", "1 per 3 months", "1 per 6 months", "1 per year", "1 per 5 years"].map((text) => ({
  value: text,
  label: text,
}));

const MAX_NARRATIVE = 80;

interface FeeForm {
  schedule: string;
  price_type: string;
  charge: string;
  allowed: string;
  begin: string;
  end: string;
  frequency: string;
  ref1: string;
  ref2: string;
  ref3: string;
}

const BLANK_FEE: FeeForm = { schedule: "", price_type: "", charge: "", allowed: "", begin: "", end: "", frequency: "", ref1: "", ref2: "", ref3: "" };

/** A line again without its id, as a new version takes it. */
const lineInput = (line: FeeLine): FeeLine => {
  const { id: _id, ...rest } = line;
  return rest;
};

/** The old fee schedule add dialog. A price is added as a new version of the chosen fee
 *  schedule: every line of its latest version plus this one, in effect from the begin date.
 *  The allowed frequency is kept as the line's alert and the references as its narrative. */
function AddFeeScheduleDialog({ item, schedules, onClose, onSaved }: { item: Item; schedules: Schedule[]; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const { busy, run } = useRunner();
  const listed = useListOptions("price_type");
  const priceTypes = listed.length ? listed : FALLBACK_PRICE_TYPES;
  const [form, setForm] = useState<FeeForm>(BLANK_FEE);
  const [errors, setErrors] = useState<Partial<Record<keyof FeeForm, string>>>({});
  const set = (key: keyof FeeForm, value: string) => setForm((current) => ({ ...current, [key]: value }));
  const references = [form.ref1, form.ref2, form.ref3].map((text) => text.trim()).filter(Boolean).join(" | ");
  const save = () => {
    const found: Partial<Record<keyof FeeForm, string>> = {};
    if (!form.schedule) found.schedule = "Insurance Provider is Required";
    if (!form.price_type) found.price_type = "Price Type is Required";
    const charge = toMinor(form.charge);
    if (charge === null) found.charge = "Charges is Required";
    const allowed = form.allowed.trim() ? toMinor(form.allowed) : null;
    if (form.allowed.trim() && allowed === null) found.allowed = "Enter an amount like 12.50";
    if (!form.begin) found.begin = "Begin Date is Required";
    if (form.end && form.begin && form.end < form.begin) found.end = "End Date must be on or after Begin Date";
    if (references.length > MAX_NARRATIVE) found.ref3 = `The references together are at most ${MAX_NARRATIVE} characters`;
    setErrors(found);
    if (Object.keys(found).length) return;
    void run(async () => {
      const versions = await fetchVersions(tenant.id, form.schedule);
      const latest = versions.reduce((best, version) => (version.number > (best?.number ?? 0) ? version : best), versions[0]);
      const lines = latest ? (await fetchVersion(tenant.id, form.schedule, latest.number)).lines.map(lineInput) : [];
      lines.push({
        code: item.billing_code.toUpperCase(),
        price_type: form.price_type,
        charge_cents: charge!,
        allowed_cents: allowed,
        starts_on: form.begin,
        ends_on: form.end || null,
        alert: form.frequency ? `Allowed frequency: ${form.frequency}` : "",
        narrative: references,
      });
      await addVersion(tenant.id, form.schedule, { effective_from: form.begin, note: `${item.code} price added`, lines });
      onSaved();
      onClose();
    }, "Fee schedule saved successfully.");
  };
  return (
    <Dialog
      title="Veterans Fee Schedule"
      onClose={onClose}
      width={720}
      actions={
        <>
          <button type="button" className="cc-btn inv-green" disabled={busy} onClick={save}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Insurance Provider"
          required
          options={schedules.filter((row) => row.active).map((row) => ({ value: row.id, label: row.name }))}
          placeholder="Select"
          value={form.schedule}
          onChange={(event) => set("schedule", event.target.value)}
          error={errors.schedule}
        />
        <SelectField label="Price Type" required options={priceTypes} placeholder="Select" value={form.price_type} onChange={(event) => set("price_type", event.target.value)} error={errors.price_type} />
        <TextField label="Charges" required inputMode="decimal" value={form.charge} onChange={(event) => set("charge", event.target.value)} error={errors.charge} />
        <TextField label="Allow" inputMode="decimal" value={form.allowed} onChange={(event) => set("allowed", event.target.value)} error={errors.allowed} />
        <DateField label="Begin Date" required value={form.begin} onChange={(event) => set("begin", event.target.value)} error={errors.begin} />
        <DateField label="End Date" value={form.end} onChange={(event) => set("end", event.target.value)} error={errors.end} />
        <SelectField label="Allowed Frequency" options={ALLOWED_FREQUENCIES} placeholder="Select" value={form.frequency} onChange={(event) => set("frequency", event.target.value)} />
        <TextField label="Reference 1" value={form.ref1} onChange={(event) => set("ref1", event.target.value)} maxLength={MAX_NARRATIVE} />
        <TextField label="Reference 2" value={form.ref2} onChange={(event) => set("ref2", event.target.value)} maxLength={MAX_NARRATIVE} />
        <TextField label="Reference 3" value={form.ref3} onChange={(event) => set("ref3", event.target.value)} maxLength={MAX_NARRATIVE} error={errors.ref3} />
      </FormGrid>
      <p className="inv-note">The price is added to a new version of the chosen fee schedule, in effect from the Begin Date.</p>
    </Dialog>
  );
}

/** Every fee schedule's current price for the product's HCPCS code. */
export function FeeScheduleTab({ item }: { item: Item }) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const access = useClassicAccess();
  const [adding, setAdding] = useState(false);
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const feeKey = ["classic-inventory", tenant.id, "fees", item.billing_code];
  const rows = useQuery({
    queryKey: feeKey,
    enabled: Boolean(item.billing_code),
    retry: false,
    queryFn: async () => {
      const schedules = await fetchSchedules(tenant.id, { limit: 50 });
      setSchedules(schedules.rows);
      const found: FeeRow[] = [];
      for (const schedule of schedules.rows) {
        const versions = await fetchVersions(tenant.id, schedule.id);
        const latest = versions.reduce((best, version) => (version.number > (best?.number ?? 0) ? version : best), versions[0]);
        if (!latest) continue;
        const current = await fetchVersion(tenant.id, schedule.id, latest.number);
        current.lines
          .filter((line) => line.code.toUpperCase() === item.billing_code.toUpperCase())
          .forEach((line, index) =>
            found.push({
              id: `${schedule.id}-${index}`,
              provider: schedule.name,
              priceType: line.price_type ?? "",
              allowed: line.allowed_cents ?? null,
              charge: line.charge_cents,
              begin: line.starts_on ?? latest.effective_from ?? "",
              end: line.ends_on ?? "",
            }),
          );
      }
      return found;
    },
  });
  return (
    <section className="cc-card">
      <div className="cc-card-body">
        {item.billing_code ? (
          <LoadState loading={rows.isPending} error={rows.error} onRetry={() => void rows.refetch()}>
            <DataGrid
              label="Veterans' Affairs Fee Schedule"
              columns={FEE_COLUMNS}
              rows={rows.data ?? []}
              rowKey={(row) => row.id}
              emptyText="No Records Found"
              toolbar={
                <button type="button" className="cc-btn cc-btn-accent" disabled={!access.canWrite("billing.pricing.change")} onClick={() => setAdding(true)}>
                  Add
                </button>
              }
            />
          </LoadState>
        ) : (
          <p className="inv-note">Give the product an HCPCS code to see its fee schedule prices.</p>
        )}
      </div>
      {adding ? (
        <AddFeeScheduleDialog item={item} schedules={schedules} onClose={() => setAdding(false)} onSaved={() => void client.invalidateQueries({ queryKey: feeKey })} />
      ) : null}
    </section>
  );
}

/* ---------- Inventory Status ---------- */

interface StatusRow {
  id: string;
  warehouse: string;
  on_order: number | null;
  on_hand: number;
  committed: number;
  available: number;
  on_rent: number | null;
}

/** The product's stock by warehouse, with the totals across warehouses (on order and on
 *  rent are known only as totals). */
export function ProductInventoryStatusTab({ item }: { item: Item }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const data = useQuery({
    queryKey: ["classic-inventory", tenant.id, "product-status", item.id],
    retry: false,
    queryFn: async () => {
      const [stock, figures] = await Promise.all([fetchStock(tenant.id, { item_id: item.id, limit: 200 }), fetchItemFigures(tenant.id, item.id)]);
      return { stock: stock.rows, figures };
    },
  });
  const vendor = lookups.vendorOfItem(item.id)?.name ?? "";
  const rows: StatusRow[] = [];
  if (data.data) {
    const byPlace = new Map<string, StatusRow>();
    for (const row of data.data.stock) {
      const found = byPlace.get(row.location_id) ?? {
        id: row.location_id,
        warehouse: lookups.location(row.location_id),
        on_order: null,
        on_hand: 0,
        committed: 0,
        available: 0,
        on_rent: null,
      };
      found.on_hand += row.on_hand;
      found.committed += row.allocated;
      found.available += row.available;
      byPlace.set(row.location_id, found);
    }
    rows.push(...byPlace.values());
    const f = data.data.figures;
    rows.push({
      id: "total",
      warehouse: "All Warehouses",
      on_order: f.on_order,
      on_hand: f.on_hand,
      committed: f.held_for_orders + f.held_for_transfers,
      available: f.available,
      on_rent: f.on_rent,
    });
  }
  const columns: GridColumn<StatusRow>[] = [
    { id: "hcpcs", header: "HCPCS", value: () => item.billing_code, width: 90 },
    {
      id: "product",
      header: "Product",
      value: () => `${item.code} - ${item.name}`,
    },
    { id: "vendor", header: "Vendor", value: () => vendor },
    { id: "warehouse", header: "Warehouse" },
    { id: "on_order", header: "QTY Order", align: "right", width: 100 },
    { id: "on_hand", header: "QTY On-Hand", align: "right", width: 110 },
    { id: "committed", header: "QTY Committed", align: "right", width: 120 },
    { id: "available", header: "QTY Available", align: "right", width: 110 },
    { id: "on_rent", header: "QTY On-Rent", align: "right", width: 110 },
  ];
  return (
    <section className="cc-card">
      <div className="cc-card-body">
        <LoadState loading={data.isPending} error={data.error} onRetry={() => void data.refetch()}>
          <DataGrid label="Inventory Status" columns={columns} rows={rows} rowKey={(row) => row.id} emptyText="No Records Found" />
        </LoadState>
      </div>
    </section>
  );
}

/* ---------- Serial Numbers ---------- */

export function ProductSerialsTab({ item }: { item: Item }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const serials = useQuery({
    queryKey: ["classic-inventory", tenant.id, "product-serials", item.id],
    retry: false,
    queryFn: () => fetchSerials(tenant.id, { item_id: item.id, limit: 200 }),
  });
  return (
    <section className="cc-card">
      <div className="cc-card-body">
        <LoadState loading={serials.isPending} error={serials.error} onRetry={() => void serials.refetch()}>
          <DataGrid
            label="Serial Numbers"
            columns={serialColumns(lookups, false)}
            rows={serials.data?.rows ?? []}
            rowKey={(row) => row.id}
            emptyText="No Records Found"
            exportName="serial-numbers"
          />
        </LoadState>
      </div>
    </section>
  );
}

/* ---------- Warehouse Inventory Levels ---------- */

interface LevelRow {
  location_id: string;
  warehouse: string;
  active: boolean;
  available: number;
  minimum: string;
  maximum: string;
  saved: boolean;
}

/** Each warehouse's available stock and its par levels (least and most to keep), which
 *  can be changed in place. Reorder point is the product's; reorder quantity is not kept. */
export function WarehouseLevelsTab({ item }: { item: Item }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const access = useClassicAccess();
  const client = useQueryClient();
  const { busy, run } = useRunner();
  const [edits, setEdits] = useState<Record<string, { minimum: string; maximum: string }>>({});
  const data = useQuery({
    queryKey: ["classic-inventory", tenant.id, "levels", item.id],
    retry: false,
    queryFn: async () => {
      const [stock, levels] = await Promise.all([fetchStock(tenant.id, { item_id: item.id, limit: 200 }), fetchParLevels(tenant.id, { item_id: item.id })]);
      return { stock: stock.rows, levels };
    },
  });
  const canChange = access.canWrite("inventory.settings.change");
  const rows: LevelRow[] = lookups.locations
    .filter((place) => place.active)
    .map((place) => {
      const level = data.data?.levels.find((row) => row.location_id === place.id);
      const available = (data.data?.stock ?? []).filter((row) => row.location_id === place.id).reduce((sum, row) => sum + row.available, 0);
      const edit = edits[place.id];
      return {
        location_id: place.id,
        warehouse: place.name,
        active: place.active,
        available,
        minimum: edit?.minimum ?? (level ? String(level.minimum) : ""),
        maximum: edit?.maximum ?? (level ? String(level.maximum) : ""),
        saved: Boolean(level),
      };
    });
  const change = (id: string, key: "minimum" | "maximum", value: string, row: LevelRow) =>
    setEdits((current) => ({
      ...current,
      [id]: {
        minimum: row.minimum,
        maximum: row.maximum,
        ...current[id],
        [key]: value,
      },
    }));
  const save = () => {
    const changed = Object.entries(edits);
    for (const [, value] of changed) {
      const least = Number(value.minimum);
      const most = Number(value.maximum);
      if (!Number.isInteger(least) || !Number.isInteger(most) || least < 0 || most < least) {
        void run(() => Promise.reject(new Error("Each Min Par Level and Max Par Level is a whole number, and Max is not below Min.")));
        return;
      }
    }
    void run(async () => {
      for (const [location_id, value] of changed) {
        await setParLevel(tenant.id, {
          item_id: item.id,
          location_id,
          minimum: Number(value.minimum),
          maximum: Number(value.maximum),
        });
      }
      setEdits({});
      await client.invalidateQueries({
        queryKey: ["classic-inventory", tenant.id, "levels", item.id],
      });
    }, "Warehouse levels saved successfully.");
  };
  const input = (row: LevelRow, key: "minimum" | "maximum", label: string) =>
    canChange ? (
      <input
        type="number"
        min={0}
        aria-label={`${label} ${row.warehouse}`}
        value={row[key]}
        style={{
          width: 80,
          background: edits[row.location_id] ? "#fff9c4" : undefined,
        }}
        onClick={(event) => event.stopPropagation()}
        onChange={(event) => change(row.location_id, key, event.target.value, row)}
      />
    ) : (
      row[key]
    );
  const columns: GridColumn<LevelRow>[] = [
    {
      id: "status",
      header: "Status",
      width: 90,
      value: () => productStatus(item),
    },
    { id: "warehouse", header: "Warehouse" },
    { id: "available", header: "QTY Available", align: "right", width: 110 },
    {
      id: "minimum",
      header: "Min Par Level",
      width: 120,
      cell: (row) => input(row, "minimum", "Min Par Level"),
    },
    {
      id: "maximum",
      header: "Max Par Level",
      width: 120,
      cell: (row) => input(row, "maximum", "Max Par Level"),
    },
    {
      id: "reorder",
      header: "Reorder Point",
      align: "right",
      width: 110,
      value: () => item.reorder_point,
    },
    {
      id: "reorder_qty",
      header: "Reorder Qty",
      align: "right",
      width: 110,
      value: () => detailsOf(item).reorder_quantity,
    },
  ];
  return (
    <div className="inv-page">
      <p className="inv-note">
        The least and most of {item.code} to keep in each warehouse. Restocking suggests a transfer or an order when a warehouse falls below its Min Par Level.
      </p>
      <section className="cc-card">
        <div className="cc-card-body">
          <LoadState loading={data.isPending} error={data.error} onRetry={() => void data.refetch()}>
            <DataGrid label="Warehouse Inventory Levels" columns={columns} rows={rows} rowKey={(row) => row.location_id} emptyText="No Records Found" />
          </LoadState>
        </div>
      </section>
      {canChange && Object.keys(edits).length ? (
        <div className="inv-footer">
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setEdits({})}>
            Cancel
          </button>
          <button type="button" className="cc-btn inv-green" disabled={busy} onClick={save}>
            Save
          </button>
        </div>
      ) : null}
    </div>
  );
}

/* ---------- Purchase Order History ---------- */

interface HistoryRow {
  id: string;
  po: PurchaseOrder;
  qty: number;
  cost: number;
}

export function PurchaseHistoryTab({ item }: { item: Item }) {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const pos = useQuery({
    queryKey: ["classic-inventory", tenant.id, "product-pos", item.id],
    retry: false,
    queryFn: () => fetchPos(tenant.id, { item_id: item.id, limit: 200 }),
  });
  const rows: HistoryRow[] = (pos.data?.rows ?? []).flatMap((po) =>
    po.lines
      .filter((line) => line.item_id === item.id)
      .map((line) => ({
        id: `${po.id}-${line.id}`,
        po,
        qty: line.quantity,
        cost: line.unit_cost,
      })),
  );
  const lookups = useLookups();
  const branches = useBranches();
  const poIds = (pos.data?.rows ?? []).map((po) => po.id);
  const details = useQuery({
    queryKey: ["classic-inventory", tenant.id, "po-details", poIds],
    enabled: poIds.length > 0,
    retry: false,
    queryFn: () => fetchManyPoDetails(tenant.id, poIds),
  });
  /** The order's branch office, or else the branch of the warehouse it ships to. */
  const branchOf = (poId: string) => {
    const found = details.data?.get(poId);
    const id = found?.branch_id || lookups.locations.find((row) => row.id === found?.location_id)?.branch_id;
    return id ? (branches.find((row) => row.id === id)?.name ?? "") : "";
  };
  const columns: GridColumn<HistoryRow>[] = [
    {
      id: "product_status",
      header: "Product Status",
      width: 110,
      value: () => productStatus(item),
    },
    {
      id: "number",
      header: "Transaction Id",
      width: 120,
      value: (row) => row.po.number,
    },
    {
      id: "legacy",
      header: "Legacy PO ID",
      width: 110,
      value: (row) => (row.po.source === "legacy" ? row.po.number : ""),
    },
    { id: "qty", header: "Qty", align: "right", width: 80 },
    {
      id: "cost",
      header: "Cost($)",
      align: "right",
      width: 100,
      cell: (row) => money(row.cost, row.po.currency),
    },
    {
      id: "status",
      header: "Status",
      width: 140,
      value: (row) => PO_STATUS_TEXT[row.po.status] ?? row.po.status,
      cell: (row) => <StatusChip status={row.po.status} label={PO_STATUS_TEXT[row.po.status] ?? row.po.status} />,
    },
    {
      id: "warehouse",
      header: "Warehouse",
      width: 140,
      value: (row) => lookups.location(details.data?.get(row.po.id)?.location_id),
    },
    {
      id: "branch",
      header: "Branch",
      width: 140,
      value: (row) => branchOf(row.po.id),
    },
    {
      id: "created",
      header: "Date Created",
      width: 110,
      value: (row) => row.po.created_at,
      cell: (row) => dateText(row.po.created_at),
    },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      width: 80,
      cell: (row) => (
        <button type="button" className="inv-link" onClick={() => void navigate(PATHS.purchaseOrder(row.po.id))}>
          View
        </button>
      ),
    },
  ];
  return (
    <section className="cc-card">
      <div className="cc-card-body">
        <DataGrid
          label="Purchase Order History"
          columns={columns}
          rows={rows}
          rowKey={(row) => row.id}
          loading={pos.isPending}
          error={pos.error ? messageOf(pos.error) : undefined}
          emptyText="No Records Found"
          exportName="purchase-order-history"
        />
      </div>
    </section>
  );
}

/* ---------- Audit ---------- */

const ACTION_TEXT: Record<string, string> = {
  added: "Added",
  changed: "Updated",
  removed: "Removed",
};

export function ProductAuditTab({ item }: { item: Item }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const history = useQuery({
    queryKey: ["classic-inventory", tenant.id, "product-history", item.id],
    retry: false,
    queryFn: () => fetchItemHistory(tenant.id, item.id, { limit: 200 }),
  });
  const rows: AuditRow[] = (history.data?.rows ?? []).flatMap((change) =>
    (change.fields.length ? change.fields : [{ field: change.record_kind, before: "", after: "" }]).map((field, index) => ({
      id: `${change.id}-${index}`,
      at: change.at,
      action: ACTION_TEXT[change.action] ?? change.action,
      field: field.field,
      before: field.before,
      after: field.after,
      by: lookups.person(change.by_user) || change.by_module,
    })),
  );
  return (
    <Section title="Audit">
      <AuditGrid rows={rows} loading={history.isPending} error={history.error} />
    </Section>
  );
}
