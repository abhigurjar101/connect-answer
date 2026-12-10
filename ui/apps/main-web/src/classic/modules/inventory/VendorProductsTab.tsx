import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { detailsOf } from "../../../features/inventory/api";
import { addVendorItem, fetchVendorItems, saveVendorItem, type Vendor, type VendorItem, type VendorItemInput } from "../../../features/payables/api";
import { Checkbox, DataGrid, Dialog, FormGrid, LoadState, SelectField, StatusChip, TextArea, TextField, useClassicAccess, type GridColumn } from "../../components";
import { fromMinor, labelOf, money, productOptions, toMinor, useListOptions, useLookups } from "./lib";
import { BulkActionDialog } from "./BulkActionDialog";
import { useRunner } from "./parts";

/** The old Vendor Products tab: what the vendor sells, with Bulk Action to change the
 *  status of the chosen lines. In the new API a vendor's product is a catalog line that
 *  names one of the organization's items, with the vendor's part number and cost. */

function VendorProductDialog({ vendor, line, onClose }: { vendor: Vendor; line: VendorItem | null; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const client = useQueryClient();
  const { busy, run } = useRunner();
  const [itemId, setItemId] = useState(line?.item_id ?? "");
  const [part, setPart] = useState(line?.vendor_part_number ?? "");
  const [cost, setCost] = useState(fromMinor(line?.unit_cost ?? null));
  const [minimum, setMinimum] = useState(String(line?.minimum_order ?? 1));
  const [preferred, setPreferred] = useState(line?.preferred ?? false);
  const [active, setActive] = useState(line?.active ?? true);
  const [notes, setNotes] = useState(line?.notes ?? "");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const save = () => {
    const found: Record<string, string> = {};
    if (!itemId) found.item = "Product is Required";
    const minor = toMinor(cost);
    if (minor === null) found.cost = "Cost is Required";
    const least = Number(minimum);
    if (!Number.isInteger(least) || least < 1) found.minimum = "Enter a whole number of 1 or more";
    setErrors(found);
    if (Object.keys(found).length) return;
    const input: VendorItemInput = {
      item_id: itemId,
      unit_cost: minor!,
      currency: vendor.currency,
      vendor_part_number: part.trim(),
      minimum_order: least,
      preferred,
      active,
      notes: notes.trim(),
    };
    void run(
      async () => {
        if (line) await saveVendorItem(tenant.id, line.id, input);
        else await addVendorItem(tenant.id, vendor.id, input);
        await client.invalidateQueries({
          queryKey: ["classic-inventory", tenant.id],
        });
        onClose();
      },
      line ? "Vendor product updated successfully." : "Vendor product added successfully.",
    );
  };
  return (
    <Dialog
      title={line ? "Edit Vendor Products" : "Add Vendor Products"}
      onClose={onClose}
      width={720}
      actions={
        <>
          <button type="button" className="cc-btn inv-green" disabled={busy} onClick={save}>
            {line ? "Update" : "Save"}
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Product"
          required
          placeholder="Select"
          disabled={Boolean(line)}
          options={productOptions(lookups)}
          value={itemId}
          onChange={(event) => setItemId(event.target.value)}
          error={errors.item}
        />
        <TextField label="Vendor Part #" value={part} onChange={(event) => setPart(event.target.value)} maxLength={60} />
        <TextField label="Cost" required inputMode="decimal" value={cost} onChange={(event) => setCost(event.target.value)} error={errors.cost} />
        <TextField label="Minimum Order" type="number" min={1} value={minimum} onChange={(event) => setMinimum(event.target.value)} error={errors.minimum} />
        <Checkbox label="Preferred Vendor" checked={preferred} onChange={(event) => setPreferred(event.target.checked)} />
        <Checkbox label="Active" checked={active} onChange={(event) => setActive(event.target.checked)} />
      </FormGrid>
      <TextArea label="Notes" value={notes} onChange={(event) => setNotes(event.target.value)} maxLength={500} />
    </Dialog>
  );
}

export function VendorProductsTab({ vendor }: { vendor: Vendor }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const categories = useListOptions("product_category");
  const groups = useListOptions("product_group");
  const access = useClassicAccess();
  const client = useQueryClient();
  const { run } = useRunner();
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<VendorItem | "new" | null>(null);
  const [bulk, setBulk] = useState(false);
  const canChange = access.canWrite("payables.change");
  const lines = useQuery({
    queryKey: ["classic-inventory", tenant.id, "vendor-products", vendor.id],
    retry: false,
    queryFn: () => fetchVendorItems(tenant.id, { vendor_id: vendor.id }),
  });
  const toggle = (id: string) =>
    setChosen((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const columns: GridColumn<VendorItem>[] = [
    {
      id: "pick",
      header: "",
      sortable: false,
      filter: false,
      width: 40,
      cell: (row) => (
        <input
          type="checkbox"
          aria-label={`Choose ${lookups.item(row.item_id)?.code ?? row.id}`}
          checked={chosen.has(row.id)}
          onClick={(event) => event.stopPropagation()}
          onChange={() => toggle(row.id)}
        />
      ),
    },
    {
      id: "status",
      header: "Status",
      width: 100,
      value: (row) => (row.active ? "Active" : "Inactive"),
      cell: (row) => <StatusChip status={row.active ? "active" : "inactive"} label={row.active ? "Active" : "Inactive"} />,
    },
    {
      id: "code",
      header: "Product ID",
      value: (row) => lookups.item(row.item_id)?.code ?? "",
    },
    {
      id: "hcpcs",
      header: "HCPCS",
      value: (row) => lookups.item(row.item_id)?.billing_code ?? "",
    },
    { id: "vendor", header: "Vendor", value: () => vendor.name },
    {
      id: "name",
      header: "Product Description",
      value: (row) => lookups.item(row.item_id)?.name ?? "",
    },
    {
      id: "part",
      header: "Vendor Part #",
      value: (row) => row.vendor_part_number,
    },
    {
      id: "cost",
      header: "Cost($)",
      align: "right",
      value: (row) => row.unit_cost,
      cell: (row) => money(row.unit_cost, row.currency),
    },
    {
      id: "preferred",
      header: "Preferred",
      value: (row) => (row.preferred ? "Yes" : "No"),
      width: 90,
    },
    {
      id: "category",
      header: "Product Category",
      hidden: true,
      value: (row) => labelOf(categories, detailsOf(lookups.item(row.item_id)).product_category),
    },
    {
      id: "group",
      header: "Product Group",
      hidden: true,
      value: (row) => labelOf(groups, detailsOf(lookups.item(row.item_id)).product_group),
    },
  ];
  const applyBulk = (active: boolean) =>
    void run(async () => {
      for (const line of (lines.data ?? []).filter((row) => chosen.has(row.id))) {
        await saveVendorItem(tenant.id, line.id, {
          item_id: line.item_id,
          unit_cost: line.unit_cost,
          currency: line.currency,
          vendor_part_number: line.vendor_part_number,
          minimum_order: line.minimum_order,
          preferred: line.preferred,
          active,
          notes: line.notes,
        });
      }
      setChosen(new Set());
      setBulk(false);
      await client.invalidateQueries({
        queryKey: ["classic-inventory", tenant.id],
      });
    }, "Status updated successfully.");
  return (
    <div className="inv-page">
      <section className="cc-card">
        <div className="cc-card-body">
          <LoadState loading={lines.isPending} error={lines.error} onRetry={() => void lines.refetch()}>
            <DataGrid
              label="Vendor Products"
              columns={columns}
              rows={lines.data ?? []}
              rowKey={(row) => row.id}
              onRowClick={canChange ? (row) => setOpen(row) : undefined}
              emptyText="No Records Found"
              exportName="vendor-products"
              toolbar={
                canChange ? (
                  <button type="button" className="cc-btn cc-btn-accent" onClick={() => setOpen("new")}>
                    Add Product
                  </button>
                ) : undefined
              }
            />
          </LoadState>
        </div>
      </section>
      {canChange && chosen.size ? (
        <div className="inv-footer">
          <button type="button" className="cc-btn inv-green" onClick={() => setBulk(true)}>
            Bulk Action
          </button>
        </div>
      ) : null}
      {open ? <VendorProductDialog vendor={vendor} line={open === "new" ? null : open} onClose={() => setOpen(null)} /> : null}
      {bulk ? <BulkActionDialog count={chosen.size} onApply={applyBulk} onClose={() => setBulk(false)} /> : null}
    </div>
  );
}
