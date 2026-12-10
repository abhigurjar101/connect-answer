import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import {
  addItem,
  detailsOf,
  fetchItem,
  fetchParLevels,
  MAINTENANCE_FREQUENCY,
  saveItem,
  type Item,
  type ItemDetails,
  type ItemInput,
} from "../../../features/inventory/api";
import { Checkbox, FormGrid, LoadState, SelectField, Tabs, TextArea, TextField, useClassicAccess, useClassicHeader } from "../../components";
import { fromMinor, money, PATHS, toMinor, useListOptions, useLookups, withCurrent } from "./lib";
import { Section, useRunner } from "./parts";
import { ProductPhotos } from "./ProductPhotos";
import { FeeScheduleTab, ProductAuditTab, ProductInventoryStatusTab, ProductSerialsTab, PurchaseHistoryTab, WarehouseLevelsTab } from "./ProductTabs";

/** The old Add / Edit Product page and its tabs: Product, Veterans' Affairs Fee Schedule,
 *  Inventory Status, Serial Numbers, Warehouse Inventory Levels, Purchase Order History
 *  and Audit. Products are the inventory module's items. */

const UOMS = ["EA", "BX", "CS", "PK", "PR", "BG", "BT", "KT", "RL", "ST"].map((code) => ({ value: code, label: code }));
const BILLING_UOMS = [...UOMS, ...["MO", "DY", "UN"].map((code) => ({ value: code, label: code }))];
const YES_NO = [
  { value: "yes", label: "Yes" },
  { value: "no", label: "No" },
];
const FREQUENCIES = Object.entries(MAINTENANCE_FREQUENCY).map(([value, label]) => ({ value, label }));

const uomChoices = (choices: { value: string; label: string }[], value: string) => (!value || choices.some((row) => row.value === value) ? choices : [...choices, { value, label: value }]);

interface ProductForm {
  code: string;
  name: string;
  billing_code: string;
  manufacturer: string;
  unit: string;
  active: boolean;
  serialized: boolean;
  lot_tracked: boolean;
  reorder_point: string;
  cost: string;
  purchase_unit: string;
  units_per_purchase: string;
  product_group: string;
  product_category: string;
  reference_id: string;
  retail_price: string;
  billing_unit: string;
  billing_quantity: string;
  calculate_billing: boolean;
  reorder_quantity: string;
  associated_item_ids: string[];
  maintenance_required: boolean;
  maintenance_frequency: string;
  description: string;
  video_url: string;
  video_description: string;
}

const blank: ProductForm = {
  code: "",
  name: "",
  billing_code: "",
  manufacturer: "",
  unit: "EA",
  active: true,
  serialized: false,
  lot_tracked: false,
  reorder_point: "0",
  cost: "",
  purchase_unit: "",
  units_per_purchase: "1",
  product_group: "",
  product_category: "",
  reference_id: "",
  retail_price: "",
  billing_unit: "",
  billing_quantity: "1",
  calculate_billing: false,
  reorder_quantity: "",
  associated_item_ids: [],
  maintenance_required: false,
  maintenance_frequency: "",
  description: "",
  video_url: "",
  video_description: "",
};

const detailsForm = (details: ItemDetails) => ({
  product_group: details.product_group,
  product_category: details.product_category,
  reference_id: details.reference_id,
  retail_price: fromMinor(details.retail_price),
  billing_unit: details.billing_unit,
  billing_quantity: String(details.billing_quantity),
  calculate_billing: details.calculate_billing,
  reorder_quantity: details.reorder_quantity ? String(details.reorder_quantity) : "",
  associated_item_ids: details.associated_item_ids,
  maintenance_required: details.maintenance_required,
  maintenance_frequency: details.maintenance_frequency,
  description: details.description,
  video_url: details.video_url,
  video_description: details.video_description,
});

const detailsOfForm = (form: ProductForm): ItemDetails => ({
  product_group: form.product_group,
  product_category: form.product_category,
  reference_id: form.reference_id.trim(),
  retail_price: toMinor(form.retail_price),
  billing_unit: form.billing_unit,
  billing_quantity: Number(form.billing_quantity || "1"),
  calculate_billing: form.calculate_billing,
  reorder_quantity: Number(form.reorder_quantity || "0"),
  associated_item_ids: form.serialized ? form.associated_item_ids : [],
  maintenance_required: form.serialized && form.maintenance_required,
  maintenance_frequency: form.serialized && form.maintenance_required ? form.maintenance_frequency : "",
  description: form.description.trim(),
  video_url: form.video_url.trim(),
  video_description: form.video_description.trim(),
});

const formOf = (item: Item): ProductForm => ({
  code: item.code,
  name: item.name,
  billing_code: item.billing_code,
  manufacturer: item.manufacturer,
  unit: item.unit || "EA",
  active: item.active,
  serialized: item.serialized,
  lot_tracked: item.lot_tracked,
  reorder_point: String(item.reorder_point),
  cost: fromMinor(item.unit_cost),
  purchase_unit: item.purchase_unit,
  units_per_purchase: String(item.units_per_purchase),
  ...detailsForm(detailsOf(item)),
});

/** A clone keeps everything but the product id, as the old "Save & Clone" did. */
interface CloneState {
  clone?: ProductForm;
}

function ProductFormTab({ item }: { item: Item | null }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const lookups = useLookups();
  const navigate = useNavigate();
  const location = useLocation();
  const client = useQueryClient();
  const { busy, run } = useRunner();
  const cloned = (location.state as CloneState | null)?.clone;
  const [form, setForm] = useState<ProductForm>(() => (item ? formOf(item) : cloned ? { ...cloned, code: "" } : blank));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const canSave = access.canWrite("inventory.settings.change");
  const set = <K extends keyof ProductForm>(key: K, value: ProductForm[K]) => setForm((current) => ({ ...current, [key]: value }));
  const vendor = item ? lookups.vendorOfItem(item.id) : undefined;
  const groups = withCurrent(useListOptions("product_group"), form.product_group);
  const categories = withCurrent(useListOptions("product_category"), form.product_category);
  const levels = useQuery({
    queryKey: ["classic-inventory", tenant.id, "levels-total", item?.id],
    enabled: Boolean(item),
    retry: false,
    queryFn: () => fetchParLevels(tenant.id, { item_id: item!.id }),
  });
  const parTotal = (key: "minimum" | "maximum") => (levels.data?.length ? String(levels.data.reduce((sum, row) => sum + row[key], 0)) : "");
  const poUnitCost = (() => {
    const cost = toMinor(form.cost);
    const per = Number(form.units_per_purchase || "1");
    return cost === null || !Number.isInteger(per) || per < 1 ? "" : money(cost * per, item?.cost_currency || "USD");
  })();
  const associatedChoices = lookups.items.filter((row) => row.id !== item?.id && row.active).map((row) => ({ value: row.id, label: `${row.code} - ${row.name}` }));

  const check = (): boolean => {
    const found: Record<string, string> = {};
    if (!form.code.trim()) found.code = "Product ID is Required";
    if (form.code.length > 60) found.code = "Product ID can be 60 characters at most";
    if (!form.name.trim()) found.name = "Product Description is Required";
    if (form.cost.trim() && toMinor(form.cost) === null) found.cost = "Enter a cost like 12.50";
    const point = Number(form.reorder_point || "0");
    if (!Number.isInteger(point) || point < 0) found.reorder_point = "Enter a whole number";
    if (form.retail_price.trim() && toMinor(form.retail_price) === null) found.retail_price = "Enter a price like 12.50";
    const billingQty = Number(form.billing_quantity || "1");
    if (!Number.isInteger(billingQty) || billingQty < 1) found.billing_quantity = "Enter a whole number of at least 1";
    const reorderQty = Number(form.reorder_quantity || "0");
    if (!Number.isInteger(reorderQty) || reorderQty < 0) found.reorder_quantity = "Enter a whole number";
    const per = Number(form.units_per_purchase || "1");
    if (!Number.isInteger(per) || per < 1) found.units_per_purchase = "Enter a whole number of at least 1";
    else if (per > 1 && !form.purchase_unit) found.purchase_unit = "POUOM is Required when a PO unit holds more than one";
    if (form.video_url.trim() && !/^https?:\/\/\S+$/.test(form.video_url.trim())) found.video_url = "Enter a link starting with https://";
    if (form.serialized && form.maintenance_required && !form.maintenance_frequency) found.maintenance_frequency = "Maintenace Frequency is Required";
    setErrors(found);
    return Object.keys(found).length === 0;
  };

  const save = (clone: boolean) => {
    if (!check()) return;
    const cost = toMinor(form.cost);
    const details = detailsOfForm(form);
    const buying = {
      purchase_unit: form.purchase_unit,
      units_per_purchase: Number(form.units_per_purchase || "1"),
    };
    void run(
      async () => {
        let saved: Item;
        if (item) {
          saved = await saveItem(tenant.id, item.id, {
            name: form.name.trim(),
            billing_code: form.billing_code.trim(),
            manufacturer: form.manufacturer.trim(),
            unit: form.unit,
            reorder_point: Number(form.reorder_point || "0"),
            active: form.active,
            ...(cost === null
              ? { keep_cost: true }
              : {
                  unit_cost: cost,
                  cost_currency: item.cost_currency || "USD",
                }),
            ...buying,
            details,
          });
        } else {
          const input: ItemInput = {
            code: form.code.trim(),
            name: form.name.trim(),
            billing_code: form.billing_code.trim(),
            manufacturer: form.manufacturer.trim(),
            unit: form.unit,
            serialized: form.serialized,
            lot_tracked: form.lot_tracked,
            reorder_point: Number(form.reorder_point || "0"),
            ...(cost === null ? {} : { unit_cost: cost, cost_currency: "USD" }),
            ...buying,
            details,
          };
          saved = await addItem(tenant.id, input);
        }
        await client.invalidateQueries({
          queryKey: ["classic-inventory", tenant.id],
        });
        if (clone)
          void navigate(PATHS.productAdd, {
            state: { clone: form } satisfies CloneState,
          });
        else if (!item) void navigate(PATHS.product(saved.id), { replace: true });
        return saved;
      },
      item ? "Product updated successfully." : "Product added successfully.",
    );
  };

  return (
    <div className="inv-page">
      <Section title="General Information">
        <FormGrid>
          <TextField label="HCPCS" value={form.billing_code} onChange={(event) => set("billing_code", event.target.value)} maxLength={20} />
          <SelectField
            label="Status"
            options={[
              { value: "Active", label: "Active" },
              { value: "Inactive", label: "Inactive" },
            ]}
            value={form.active ? "Active" : "Inactive"}
            disabled={!item}
            onChange={(event) => set("active", event.target.value === "Active")}
          />
          <SelectField
            label="Vendor"
            disabled
            options={vendor ? [{ value: vendor.id, label: vendor.name }] : []}
            placeholder="Select"
            value={vendor?.id ?? ""}
            hint="The preferred vendor is set on the vendor's Vendor Products tab."
          />
          <TextField label="Product ID" required value={form.code} disabled={Boolean(item)} onChange={(event) => set("code", event.target.value)} error={errors.code} />
          <TextField label="Product Description" required value={form.name} onChange={(event) => set("name", event.target.value)} error={errors.name} maxLength={120} />
          <SelectField label="Product Group" options={groups} placeholder="Select" value={form.product_group} onChange={(event) => set("product_group", event.target.value)} />
          <SelectField
            label="Product Category"
            options={categories}
            placeholder="Select"
            value={form.product_category}
            onChange={(event) => set("product_category", event.target.value)}
          />
          <TextField label="Legacy Product ID" value={item?.source === "legacy" ? item.code : ""} readOnly disabled />
          <TextField label="Reference ID" value={form.reference_id} onChange={(event) => set("reference_id", event.target.value)} maxLength={60} />
          <TextField label="Cost" inputMode="decimal" value={form.cost} onChange={(event) => set("cost", event.target.value)} error={errors.cost} />
          <TextField label="Retail Price" inputMode="decimal" value={form.retail_price} onChange={(event) => set("retail_price", event.target.value)} error={errors.retail_price} />
          <SelectField
            label="UOM"
            options={UOMS.some((row) => row.value === form.unit) ? UOMS : [...UOMS, { value: form.unit, label: form.unit }]}
            value={form.unit}
            onChange={(event) => set("unit", event.target.value)}
          />
          <SelectField
            label="Billing UOM"
            options={uomChoices(BILLING_UOMS, form.billing_unit)}
            placeholder="Select"
            value={form.billing_unit}
            onChange={(event) => set("billing_unit", event.target.value)}
          />
          <TextField
            label="Billing Qty"
            type="number"
            min={1}
            value={form.billing_quantity}
            onChange={(event) => set("billing_quantity", event.target.value)}
            error={errors.billing_quantity}
          />
          <SelectField
            label="Calculate BUOM"
            options={YES_NO}
            value={form.calculate_billing ? "yes" : "no"}
            onChange={(event) => set("calculate_billing", event.target.value === "yes")}
          />
          <SelectField
            label="POUOM"
            options={uomChoices(UOMS, form.purchase_unit)}
            placeholder="Select"
            value={form.purchase_unit}
            onChange={(event) => set("purchase_unit", event.target.value)}
            error={errors.purchase_unit}
          />
          <TextField
            label="QTY Per PO Unit"
            type="number"
            min={1}
            value={form.units_per_purchase}
            onChange={(event) => set("units_per_purchase", event.target.value)}
            error={errors.units_per_purchase}
          />
          <TextField label="PO Unit Cost" value={poUnitCost} readOnly disabled hint="Cost times QTY Per PO Unit." />
          <TextField label="Min Par Level" value={parTotal("minimum")} readOnly disabled hint="All warehouses; set per warehouse on Warehouse Inventory Levels." />
          <TextField label="Max Par Level" value={parTotal("maximum")} readOnly disabled hint="All warehouses; set per warehouse on Warehouse Inventory Levels." />
          <TextField
            label="Reorder Point"
            type="number"
            min={0}
            value={form.reorder_point}
            onChange={(event) => set("reorder_point", event.target.value)}
            error={errors.reorder_point}
          />
          <TextField
            label="Reorder Quantity"
            type="number"
            min={0}
            value={form.reorder_quantity}
            onChange={(event) => set("reorder_quantity", event.target.value)}
            error={errors.reorder_quantity}
          />
          <TextField label="Manufacturer" value={form.manufacturer} onChange={(event) => set("manufacturer", event.target.value)} maxLength={120} />
        </FormGrid>
      </Section>
      <Section title="Track Inventory">
        <FormGrid>
          <Checkbox label="Track Inventory" checked readOnly disabled />
          <Checkbox label="Serialized" checked={form.serialized} disabled={Boolean(item)} onChange={(event) => set("serialized", event.target.checked)} />
          <Checkbox label="Lot Tracked" checked={form.lot_tracked} disabled={Boolean(item)} onChange={(event) => set("lot_tracked", event.target.checked)} />
          {form.serialized ? (
            <SelectField
              label="Serialized Associated Products"
              multiple
              options={associatedChoices}
              value={form.associated_item_ids}
              onChange={(event) =>
                set(
                  "associated_item_ids",
                  Array.from(event.target.selectedOptions, (option) => option.value),
                )
              }
            />
          ) : null}
          {form.serialized ? (
            <Checkbox label="Required Maintenance" checked={form.maintenance_required} onChange={(event) => set("maintenance_required", event.target.checked)} />
          ) : null}
          {form.serialized && form.maintenance_required ? (
            <SelectField
              label="Maintenace Frequency"
              required
              options={FREQUENCIES}
              placeholder="Select"
              value={form.maintenance_frequency}
              onChange={(event) => set("maintenance_frequency", event.target.value)}
              error={errors.maintenance_frequency}
            />
          ) : null}
        </FormGrid>
        <p className="inv-note">Every product's stock is tracked. Serialized and Lot Tracked are chosen when the product is added.</p>
      </Section>
      <Section title="Product Description">
        <TextArea label="Description" value={form.description} onChange={(event) => set("description", event.target.value)} maxLength={4000} />
      </Section>
      <Section title="Video Link">
        <FormGrid>
          <TextField
            label="Link"
            placeholder="https://www.youtube.com"
            value={form.video_url}
            onChange={(event) => set("video_url", event.target.value)}
            error={errors.video_url}
            maxLength={500}
          />
          <TextField label="Description" value={form.video_description} onChange={(event) => set("video_description", event.target.value)} maxLength={200} />
        </FormGrid>
      </Section>
      <Section title="Photos">{item ? <ProductPhotos item={item} /> : <p className="inv-note">Save the product, then add its photos.</p>}</Section>
      <div className="inv-footer">
        {canSave ? (
          <>
            <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => save(true)}>
              Save &amp; Clone
            </button>
            <button type="button" className="cc-btn inv-green" disabled={busy} onClick={() => save(false)}>
              {item ? "Update" : "Save"}
            </button>
          </>
        ) : null}
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(PATHS.products)}>
          Cancel
        </button>
      </div>
    </div>
  );
}

const TABS = ["product", "veteransAffairsFeeSchedule", "inventoryStatus", "serialNumbers", "warehouseLevels", "purchaseHistory", "audit"] as const;
const TITLES: Record<(typeof TABS)[number], string> = {
  product: "Edit Product",
  veteransAffairsFeeSchedule: "Veterans' Affairs Fee Schedule Management",
  inventoryStatus: "Inventory Status",
  serialNumbers: "Serial Numbers",
  warehouseLevels: "Warehouse Inventory Levels",
  purchaseHistory: "Purchase Order History",
  audit: "Audit",
};

export function ProductPage() {
  const { itemId } = useParams();
  const { tenant } = useWorkspace();
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  const tab = TABS.find((key) => key === params.get("tab")) ?? "product";
  const item = useQuery({
    queryKey: ["classic-inventory", tenant.id, "product", itemId],
    enabled: Boolean(itemId),
    retry: false,
    queryFn: () => fetchItem(tenant.id, itemId!),
  });
  const title = itemId ? TITLES[tab] : "Add Product";
  const header = useMemo(() => ({ title }), [title]);
  useClassicHeader(header);

  if (!itemId) return <ProductFormTab key={location.key} item={null} />;
  return (
    <LoadState loading={item.isPending} error={item.error} onRetry={() => void item.refetch()}>
      {item.data ? (
        <Tabs
          label="Product"
          value={tab}
          onChange={(next) => setParams({ tab: next }, { replace: true })}
          items={[
            {
              id: "product",
              label: "Product",
              content: <ProductFormTab key={item.data.updated_at} item={item.data} />,
            },
            {
              id: "veteransAffairsFeeSchedule",
              label: "Veterans' Affairs Fee Schedule",
              content: <FeeScheduleTab item={item.data} />,
            },
            {
              id: "inventoryStatus",
              label: "Inventory Status",
              content: <ProductInventoryStatusTab item={item.data} />,
            },
            {
              id: "serialNumbers",
              label: "Serial Numbers",
              content: <ProductSerialsTab item={item.data} />,
              hidden: !item.data.serialized,
            },
            {
              id: "warehouseLevels",
              label: "Warehouse Inventory Levels",
              content: <WarehouseLevelsTab item={item.data} />,
            },
            {
              id: "purchaseHistory",
              label: "Purchase Order History",
              content: <PurchaseHistoryTab item={item.data} />,
            },
            {
              id: "audit",
              label: "Audit",
              content: <ProductAuditTab item={item.data} />,
            },
          ]}
        />
      ) : null}
    </LoadState>
  );
}
