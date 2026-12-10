import { useMutation, useQuery } from "@tanstack/react-query";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";


import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchOrderPrices } from "../../../../features/billing/api";
import { addItem, fetchMedical, fetchPapers, itemInputOf, removeItem, saveItem, saveMedical, type ItemInput, type Order, type OrderItem } from "../../../../features/orders/api";
import { saveDetails } from "../../../../features/orders/deskApi";
import { isNoAccess } from "../../../../lib/access";
import { messageOf } from "../../../../lib/api";
import { Checkbox, DataGrid, DateField, Dialog, FormGrid, SelectField, TextArea, TextField, useConfirm, useClassicToast, type GridColumn } from "../../../components";
import { mdy, money } from "../shared/format";
import { useOrderDetails, useOrderLists, useRefreshOrder } from "./data";

/**
 * The old "Products" panel of Order Information: one row per product with quantity,
 * HCPCS, purchase or rental, four modifiers, charge and allowed amounts (the allowed amount
 * is the price the fee schedule gives for the order's payer), the extended amounts, and a
 * delete button. "Add Product" and the pencil open the product dialog. Product id,
 * description, manufacturer, units, prices, serial, Rx/CMN, spans, switch reason, claim
 * notes and accept assignment are the item's working details; its ICD codes are the order's
 * sealed medical part.
 */

const ITEM_FIELDS = ["product_id", "description", "manufacturer", "uom", "billing_uom", "billing_qty", "special_price", "cost", "serial", "paper_id", "span_from", "span_to", "switch_reason", "claim_notes", "accept_assignment"] as const;

const blank: ItemInput = { code: "", quantity: 1, charge_cents: null, authorization_required: null, price_type: "", modifiers: [] };

function ProductDialog({ order, item, onClose }: { order: Order; item: OrderItem | null; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = useOrderLists();
  const refresh = useRefreshOrder();
  const [form, setForm] = useState<ItemInput>(item ? itemInputOf(item) : blank);
  const [charge, setCharge] = useState(item?.charge_cents != null ? (item.charge_cents / 100).toFixed(2) : "");
  const [error, setError] = useState("");
  const details = useOrderDetails(order.id);
  const keptExtra = item ? details.data?.items[item.id] : undefined;
  const [extra, setExtra] = useState<Record<string, string>>({});
  useEffect(() => setExtra(Object.fromEntries(ITEM_FIELDS.map((key) => [key, keptExtra?.[key] ?? ""]))), [keptExtra]);
  const setDetail = (key: string, value: string) => setExtra((current) => ({ ...current, [key]: value }));
  const papers = useQuery({ queryKey: ["classic", "po", "order-papers", tenant.id, order.id], retry: false, queryFn: () => fetchPapers(tenant.id, order.id) });
  const medical = useQuery({ queryKey: ["classic", "po", "order-medical", tenant.id, order.id], retry: false, queryFn: () => fetchMedical(tenant.id, order.id) });
  const keptIcd = item ? (medical.data?.lines.find((line) => line.item_id === item.id)?.diagnoses ?? []).join(", ") : "";
  const [icd, setIcd] = useState("");
  useEffect(() => setIcd(keptIcd), [keptIcd]);
  const mods = [...(form.modifiers ?? []), "", "", "", ""].slice(0, 4);
  const setMod = (index: number, value: string) => {
    const next = [...mods];
    next[index] = value.toUpperCase().slice(0, 2);
    setForm({ ...form, modifiers: next.filter(Boolean) });
  };
  const save = useMutation({
    mutationFn: async () => {
      const body: ItemInput = { ...form, code: form.code.trim().toUpperCase(), charge_cents: charge.trim() ? Math.round(Number(charge) * 100) : null };
      const saved = item ? await saveItem(tenant.id, order.id, item.id, body) : await addItem(tenant.id, order.id, body);
      const itemId = item?.id ?? saved.items.find((one) => !order.items.some((old) => old.id === one.id))?.id;
      if (!itemId) return;
      const changed = Object.fromEntries(Object.entries(extra).filter(([key, value]) => value !== (keptExtra?.[key] ?? "")));
      if (Object.keys(changed).length > 0) await saveDetails(tenant.id, order.id, {}, { [itemId]: changed });
      if (medical.data && icd !== keptIcd) {
        const codes = icd
          .split(/[\s,]+/)
          .map((code) => code.trim().toUpperCase())
          .filter(Boolean);
        const lines = saved.items.map((one) => medical.data.lines.find((line) => line.item_id === one.id) ?? { item_id: one.id, diagnoses: [], notes: "" });
        await saveMedical(tenant.id, order.id, {
          necessity: medical.data.necessity,
          lines: lines.map((line) => (line.item_id === itemId ? { ...line, diagnoses: codes } : line)),
        });
      }
    },
    onSuccess: () => {
      toast.success(item ? "Product updated successfully." : "Product added successfully.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const submit = () => {
    if (!form.code.trim()) return setError("HCPCS is required.");
    if (!form.quantity || form.quantity < 1) return setError("Qty must be at least 1.");
    if (charge.trim() && Number.isNaN(Number(charge))) return setError("Charge must be a number.");
    for (const [key, label] of [
      ["billing_qty", "Billing Qty"],
      ["special_price", "Special Price"],
      ["cost", "Cost($)"],
    ] as const) {
      if (extra[key]?.trim() && Number.isNaN(Number(extra[key]))) return setError(`${label} must be a number.`);
    }
    if (extra.span_from && extra.span_to && extra.span_to < extra.span_from) return setError("Span To Date must not be before Span From Date.");
    save.mutate();
  };
  return (
    <Dialog
      title={item ? "Edit Product" : "Add Product"}
      onClose={onClose}
      width={720}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={save.isPending} onClick={submit}>
            Save
          </button>
        </>
      }
    >
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
      <FormGrid>
        <TextField label="Product ID" maxLength={40} value={extra.product_id ?? ""} onChange={(event) => setDetail("product_id", event.target.value)} />
        <TextField label="HCPCS" required value={form.code} onChange={(event) => setForm({ ...form, code: event.target.value })} />
        <TextField label="Product Desc" maxLength={200} value={extra.description ?? ""} onChange={(event) => setDetail("description", event.target.value)} />
        <TextField label="Manufacturer" maxLength={100} value={extra.manufacturer ?? ""} onChange={(event) => setDetail("manufacturer", event.target.value)} />
        <TextField label="Qty" required type="number" min={1} value={String(form.quantity ?? 1)} onChange={(event) => setForm({ ...form, quantity: Number(event.target.value) })} />
        <TextField label="UOM" maxLength={20} value={extra.uom ?? ""} onChange={(event) => setDetail("uom", event.target.value)} />
        <TextField label="Billing UOM" maxLength={20} value={extra.billing_uom ?? ""} onChange={(event) => setDetail("billing_uom", event.target.value)} />
        <TextField label="Billing Qty" inputMode="numeric" value={extra.billing_qty ?? ""} onChange={(event) => setDetail("billing_qty", event.target.value)} />
        <SelectField label="P/R" placeholder="Select" options={lists.optionsOf("price_type")} value={form.price_type ?? ""} onChange={(event) => setForm({ ...form, price_type: event.target.value })} />
        <TextField label="Mod1" value={mods[0]} onChange={(event) => setMod(0, event.target.value)} />
        <TextField label="Mod2" value={mods[1]} onChange={(event) => setMod(1, event.target.value)} />
        <TextField label="Mod3" value={mods[2]} onChange={(event) => setMod(2, event.target.value)} />
        <TextField label="Mod4" value={mods[3]} onChange={(event) => setMod(3, event.target.value)} />
        <TextField label="Charge($)" value={charge} onChange={(event) => setCharge(event.target.value)} hint="Empty: the fee schedule's price." />
        <TextField label="Special Price" inputMode="decimal" value={extra.special_price ?? ""} onChange={(event) => setDetail("special_price", event.target.value)} />
        <TextField label="Cost($)" inputMode="decimal" value={extra.cost ?? ""} onChange={(event) => setDetail("cost", event.target.value)} />
        <TextField label="Serial #" maxLength={60} value={extra.serial ?? ""} onChange={(event) => setDetail("serial", event.target.value)} />
        <SelectField
          label="Rx/CMN #"
          placeholder="Select"
          options={(papers.data ?? []).map((paper) => ({ value: paper.id, label: `${lists.labelOf("paperwork_kind", paper.kind)}${paper.signed_on ? ` (signed ${mdy(paper.signed_on)})` : ""}` }))}
          value={extra.paper_id ?? ""}
          onChange={(event) => setDetail("paper_id", event.target.value)}
        />
        <DateField label="Span From Date" value={extra.span_from ?? ""} onChange={(event) => setDetail("span_from", event.target.value)} />
        <DateField label="Span To Date" value={extra.span_to ?? ""} onChange={(event) => setDetail("span_to", event.target.value)} />
        <TextField
          label="ICD Code"
          hint={medical.error && isNoAccess(medical.error) ? messageOf(medical.error) : "Comma separated, e.g. G47.33"}
          disabled={!medical.data}
          value={icd}
          onChange={(event) => setIcd(event.target.value)}
        />
        <TextField label="Switch Reason" maxLength={200} value={extra.switch_reason ?? ""} onChange={(event) => setDetail("switch_reason", event.target.value)} />
        <TextArea label="Items Claims Notes" rows={2} maxLength={400} value={extra.claim_notes ?? ""} onChange={(event) => setDetail("claim_notes", event.target.value)} />
        <SelectField
          label="P.Auth"
          placeholder="Not known"
          options={[
            { value: "yes", label: "Required" },
            { value: "no", label: "Not required" },
          ]}
          value={form.authorization_required == null ? "" : form.authorization_required ? "yes" : "no"}
          onChange={(event) => setForm({ ...form, authorization_required: event.target.value === "" ? null : event.target.value === "yes" })}
        />
        <Checkbox label="Accept Assignment" checked={extra.accept_assignment === "Yes"} onChange={(event) => setDetail("accept_assignment", event.target.checked ? "Yes" : keptExtra?.accept_assignment ? "No" : "")} />
      </FormGrid>
    </Dialog>
  );
}

export function ProductsPanel({ order, canChange }: { order: Order; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const lists = useOrderLists();
  const refresh = useRefreshOrder();
  const details = useOrderDetails(order.id);
  const detailOf = (key: string) => (item: OrderItem) => details.data?.items[item.id]?.[key] ?? "";
  const [editing, setEditing] = useState<OrderItem | "new" | null>(null);
  const prices = useQuery({
    queryKey: ["classic", "po", "order-prices", tenant.id, order.id, order.items.length],
    retry: false,
    queryFn: async () => {
      try {
        return await fetchOrderPrices(tenant.id, order.id);
      } catch {
        return null;
      }
    },
  });
  const quoteOf = (item: OrderItem) => prices.data?.items.find((line) => line.item_id === item.id)?.quote;
  const chargeOf = (item: OrderItem) => item.charge_cents ?? quoteOf(item)?.charge_cents ?? null;
  const allowedOf = (item: OrderItem) => quoteOf(item)?.allowed_cents ?? null;
  const remove = useMutation({
    mutationFn: (item: OrderItem) => removeItem(tenant.id, order.id, item.id),
    onSuccess: () => {
      toast.success("Product deleted successfully.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const mod = (index: number) => (item: OrderItem) => item.modifiers[index] ?? "";
  const columns: GridColumn<OrderItem>[] = [
    { id: "quantity", header: "Qty", width: 60, align: "right" },
    { id: "uom", header: "UOM", value: detailOf("uom"), hidden: true },
    { id: "product", header: "Product ID", value: detailOf("product_id"), hidden: true },
    { id: "code", header: "HCPCS", width: 90 },
    { id: "price_type", header: "P/R", width: 70, value: (item) => lists.labelOf("price_type", item.price_type) },
    { id: "mod1", header: "Mod 1", width: 60, value: mod(0) },
    { id: "mod2", header: "Mod 2", width: 60, value: mod(1) },
    { id: "mod3", header: "Mod 3", width: 60, value: mod(2) },
    { id: "mod4", header: "Mod 4", width: 60, value: mod(3) },
    { id: "charge", header: "Charge($)", align: "right", value: (item) => money(chargeOf(item)) },
    { id: "allowed", header: "Allowed($)", align: "right", value: (item) => money(allowedOf(item)) },
    {
      id: "ext_allowed",
      header: "Ext. Allowed Amt.($)",
      align: "right",
      value: (item) => {
        const each = allowedOf(item);
        return each == null ? "" : money(each * item.quantity);
      },
    },
    {
      id: "ext_charge",
      header: "Ext. Charge Amt.($)",
      align: "right",
      value: (item) => {
        const each = chargeOf(item);
        return each == null ? "" : money(each * item.quantity);
      },
    },
    {
      id: "auth",
      header: "P.Auth",
      width: 70,
      value: (item) => (item.authorization_required == null ? "" : item.authorization_required ? "Yes" : "No"),
    },
    {
      id: "actions",
      header: "Delete",
      width: 90,
      sortable: false,
      filter: false,
      cell: (item) =>
        canChange ? (
          <span style={{ display: "inline-flex", gap: 4 }}>
            <button type="button" className="cc-icon-button" aria-label={`Edit ${item.code}`} title="Edit" onClick={() => setEditing(item)}>
              <Pencil size={14} aria-hidden />
            </button>
            <button
              type="button"
              className="cc-icon-button"
              aria-label={`Delete ${item.code}`}
              title="Delete"
              onClick={async () => {
                if (await confirm({ message: `Delete product ${item.code}?`, danger: true })) remove.mutate(item);
              }}
            >
              <Trash2 size={14} aria-hidden />
            </button>
          </span>
        ) : null,
    },
  ];
  const total = order.items.reduce((sum, item) => sum + (chargeOf(item) ?? 0) * item.quantity, 0);
  return (
    <section className="po-panel" aria-label="Products">
      <div className="po-panel-head" style={{ cursor: "default" }}>
        <span>Products</span>
        {canChange ? (
          <button type="button" className="cc-btn po-small" style={{ marginLeft: "auto" }} onClick={() => setEditing("new")}>
            <Plus size={14} aria-hidden /> Add Product
          </button>
        ) : null}
      </div>
      <div className="po-panel-body">
        <DataGrid label="Products" columns={columns} rows={order.items} rowKey={(item) => item.id} defaultPageSize={25} emptyText="No products added." storageKey="classic-order-products" />
        <div className="po-actions">
          <strong>Total: {money(total)}</strong>
        </div>
      </div>
      {editing ? <ProductDialog order={order} item={editing === "new" ? null : editing} onClose={() => setEditing(null)} /> : null}
    </section>
  );
}
