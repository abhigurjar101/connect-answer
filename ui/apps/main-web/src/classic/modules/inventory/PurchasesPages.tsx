import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CirclePlus, ListOrdered, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import { useSession } from "../../../app/session";
import { useWorkspace } from "../../../app/WorkspaceContext";
import { saveAssetNumbers } from "../../../features/inventory/api";
import { addPurchaseNote, fetchPurchaseNotes } from "../../../features/inventory/purchasing";
import {
  addPurchase,
  CARRIER,
  fetchPurchase,
  fetchPurchaseHistory,
  fetchPurchases,
  receivePurchase,
  savePurchase,
  savePurchaseTracking,
  trackPurchase,
  type Purchase,
  type PurchaseLineInput,
} from "../../../features/payables/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, DateField, Dialog, FormGrid, LoadState, Tabs, TextArea, TextField, useClassicAccess, useClassicHeader, useGridQuery, type GridColumn } from "../../components";
import { purchaseColumns } from "./columns";
import { dateTimeText, fromMinor, hcpcsOptions, money, PATHS, toMinor, today, useLookups, vendorOptions, warehouseOptions, type Lookups } from "./lib";
import { AuditGrid, DocumentsTab, NotesTab, Section, SerialNumbersDialog, useRunner, type AuditRow } from "./parts";

/** The old Purchases pages. A purchase is products bought without a purchase order: kept
 *  open (not received) until it is posted, which receives its products into the warehouse.
 *  Purchases are payables' direct purchases, one vendor and one warehouse each. */

function PurchaseGrid({ status }: { status: "draft" | "received" }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const navigate = useNavigate();
  const { query, onQueryChange } = useGridQuery();
  const page = useQuery({
    queryKey: ["classic-inventory", tenant.id, "purchases", status, query],
    retry: false,
    queryFn: () => fetchPurchases(tenant.id, { status, offset: query.offset, limit: query.limit }),
  });
  const columns = purchaseColumns(lookups, true).map((column) => ({
    ...column,
    sortable: false,
    filter: false as const,
  }));
  return (
    <DataGrid
      label={status === "draft" ? "Purchases, open" : "Purchases, posted"}
      columns={columns}
      rows={page.data?.rows ?? []}
      total={page.data?.total}
      query={query}
      onQueryChange={onQueryChange}
      loading={page.isPending}
      error={page.error ? messageOf(page.error) : undefined}
      rowKey={(row) => row.id}
      onRowClick={(row) => void navigate(PATHS.purchase(row.id))}
      storageKey="inventory-purchases"
      exportName="purchases"
      emptyText="No Records Found"
    />
  );
}

export function PurchasesListPage() {
  const access = useClassicAccess();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "open" ? "open" : "posted";
  const canAdd = access.canWrite("payables.change");
  const header = useMemo(
    () => ({
      actions: canAdd ? (
        <button type="button" className="cc-btn cc-btn-accent" onClick={() => void navigate(PATHS.purchaseAdd)}>
          Add Purchase
        </button>
      ) : undefined,
    }),
    [canAdd, navigate],
  );
  useClassicHeader(header);
  return (
    <section className="cc-card">
      <div className="cc-card-body">
        <Tabs
          label="Purchases"
          value={tab}
          onChange={(next) => setParams({ tab: next }, { replace: true })}
          items={[
            { id: "open", label: "Open", content: <PurchaseGrid status="draft" /> },
            { id: "posted", label: "Posted", content: <PurchaseGrid status="received" /> },
          ]}
        />
      </div>
    </section>
  );
}

interface PurchaseLine {
  key: string;
  quantity: string;
  hcpcs: string;
  vendor_id: string;
  item_id: string;
  cost: string;
  location_id: string;
  lot: string;
  expires: string;
  serials: string[];
  assets: string[];
}

let counter = 0;
const blankLine = (): PurchaseLine => ({
  key: `p-${++counter}`,
  quantity: "1",
  hcpcs: "",
  vendor_id: "",
  item_id: "",
  cost: "",
  location_id: "",
  lot: "",
  expires: "",
  serials: [],
  assets: [],
});

const linesOf = (purchase: Purchase, lookups: Lookups): PurchaseLine[] =>
  purchase.lines.map((line) => ({
    key: line.id,
    quantity: String(line.quantity),
    hcpcs: lookups.item(line.item_id)?.billing_code ?? "",
    vendor_id: purchase.vendor_id,
    item_id: line.item_id ?? "",
    cost: fromMinor(line.unit_cost),
    location_id: purchase.location_id ?? "",
    lot: line.lot,
    expires: line.expires_on ?? "",
    serials: line.serials,
    assets: [],
  }));

/** The cost a product is bought at from a vendor: the vendor's catalog, else the product's. */
const costOf = (lookups: Lookups, vendorId: string, itemId: string) => {
  const catalog = lookups.vendorItems.find((row) => row.item_id === itemId && row.vendor_id === vendorId && row.active);
  return fromMinor(catalog?.unit_cost ?? lookups.item(itemId)?.unit_cost ?? null);
};

const lineInput = (line: PurchaseLine): PurchaseLineInput => ({
  item_id: line.item_id,
  quantity: Number(line.quantity),
  unit_cost: toMinor(line.cost) ?? 0,
  lot: line.lot,
  expires_on: line.expires || null,
  serials: line.serials,
});

function TrackTab({ purchase, canChange, onSaved }: { purchase: Purchase; canChange: boolean; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const { busy, run } = useRunner();
  const [number, setNumber] = useState("");
  const live = useQuery({
    queryKey: ["classic-inventory", tenant.id, "purchase-tracking", purchase.id, purchase.tracking.join(",")],
    enabled: purchase.tracking.length > 0,
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: () => trackPurchase(tenant.id, purchase.id),
  });
  const rows = purchase.tracking.map((tracking) => {
    const answer = live.data?.find((row) => row.number === tracking);
    return {
      tracking,
      carrier: answer?.carrier ? (CARRIER[answer.carrier] ?? answer.carrier) : "",
      status: answer ? answer.problem || answer.detail || answer.status : "",
      at: answer?.at ?? "",
    };
  });
  const columns: GridColumn<(typeof rows)[number]>[] = [
    { id: "carrier", header: "Shipping Carrier" },
    { id: "tracking", header: "Tracking No." },
    { id: "status", header: "Status" },
    { id: "at", header: "Last Update", cell: (row) => dateTimeText(row.at) },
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
            disabled={busy}
            onClick={() =>
              void run(async () => {
                await savePurchaseTracking(
                  tenant.id,
                  purchase.id,
                  purchase.tracking.filter((value) => value !== row.tracking),
                );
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
      {canChange ? (
        <FormGrid>
          <TextField label="Tracking No." value={number} onChange={(event) => setNumber(event.target.value)} maxLength={60} />
          <span>
            <button
              type="button"
              className="cc-btn cc-btn-accent"
              disabled={busy || !number.trim()}
              onClick={() =>
                void run(async () => {
                  await savePurchaseTracking(tenant.id, purchase.id, [...new Set([...purchase.tracking, number.trim()])]);
                  setNumber("");
                  onSaved();
                }, "Track added successfully.")
              }
            >
              Add Track
            </button>
          </span>
        </FormGrid>
      ) : null}
      <DataGrid label="Track" columns={columns} rows={rows} rowKey={(row) => row.tracking} emptyText="No Records Found" />
    </div>
  );
}

function AuditTab({ purchase, lookups }: { purchase: Purchase; lookups: Lookups }) {
  const { tenant } = useWorkspace();
  const history = useQuery({
    queryKey: ["classic-inventory", tenant.id, "purchase-history", purchase.id, purchase.updated_at],
    retry: false,
    queryFn: () => fetchPurchaseHistory(tenant.id, purchase.id),
  });
  const word = (status: string | null | undefined) => (status === "draft" ? "Open" : status === "received" ? "Posted" : status === "cancelled" ? "Cancelled" : (status ?? ""));
  const rows: AuditRow[] = (history.data ?? []).map((move, index) => ({
    id: `${move.at}-${index}`,
    at: move.at,
    action: move.from_status ? "Status Changed" : "Created",
    field: move.reason ? `Status (${move.reason})` : "Status",
    before: word(move.from_status),
    after: word(move.to_status),
    by: lookups.person(move.by_user) || move.origin,
  }));
  return <AuditGrid rows={rows} loading={history.isPending} error={history.error} />;
}

/** The old Add Purchase page: general information and the products bought, each from a
 *  vendor into a warehouse, with serial numbers for serialized products. "Save" keeps the
 *  purchase open; "Save & Post" receives the products. Products from different vendors or
 *  into different warehouses become one purchase each. */
function PurchaseForm({ purchase }: { purchase: Purchase | null }) {
  const { tenant } = useWorkspace();
  const { session } = useSession();
  const lookups = useLookups();
  const access = useClassicAccess();
  const navigate = useNavigate();
  const client = useQueryClient();
  const { busy, run } = useRunner();
  const [reference, setReference] = useState(purchase?.vendor_reference ?? "");
  const [comments, setComments] = useState(purchase?.notes ?? "");
  const [purchasedOn, setPurchasedOn] = useState(purchase?.purchased_on ?? today());
  const [lines, setLines] = useState<PurchaseLine[]>(() => (purchase ? linesOf(purchase, lookups) : [blankLine()]));
  const [serialsFor, setSerialsFor] = useState<PurchaseLine | null>(null);
  const [lotFor, setLotFor] = useState<PurchaseLine | null>(null);
  const [error, setError] = useState("");
  const canChange = access.canWrite("payables.change");
  const editable = canChange && (!purchase || purchase.status === "draft");
  const header = useMemo(() => ({ title: purchase ? `Edit Purchase ${purchase.number}` : "Add Purchase" }), [purchase]);
  useClassicHeader(header);
  const set = (key: string, change: Partial<PurchaseLine>) => setLines((current) => current.map((line) => (line.key === key ? { ...line, ...change } : line)));

  const check = (posting: boolean): boolean => {
    if (!purchasedOn) return (setError("Transaction Date is Required"), false);
    for (const line of lines) {
      const qty = Number(line.quantity);
      const item = lookups.item(line.item_id);
      if (!Number.isInteger(qty) || qty < 1) return (setError("Quantity should be greater than zero"), false);
      if (!item) return (setError("Product is Required"), false);
      if (!line.vendor_id) return (setError(`Vendor is Required for ${item.code}`), false);
      if (toMinor(line.cost) === null) return (setError(`Cost is Required for ${item.code}`), false);
      if (!line.location_id) return (setError("Warehouse is Required"), false);
      if (posting && item.serialized && line.serials.length !== qty) return (setError(`Enter ${qty} serial number${qty === 1 ? "" : "s"} for ${item.code}.`), false);
      if (posting && item.lot_tracked && !line.lot) return (setError(`Enter the lot number for ${item.code}.`), false);
    }
    if (purchase && new Set(lines.map((line) => line.location_id)).size > 1) return (setError("A purchase is received into one warehouse."), false);
    setError("");
    return true;
  };

  const assetsAfterPost = async (posted: PurchaseLine[]) => {
    for (const line of posted) {
      const numbers = line.serials.map((serial, index) => ({ serial, asset_number: line.assets[index] ?? "" })).filter((row) => row.asset_number);
      if (numbers.length) await saveAssetNumbers(tenant.id, line.item_id, numbers);
    }
  };

  const keep = (post: boolean) => {
    if (!check(post)) return;
    void run(
      async () => {
        if (purchase) {
          await savePurchase(tenant.id, purchase.id, {
            purchased_on: purchasedOn,
            location_id: lines[0]?.location_id ?? purchase.location_id,
            vendor_reference: reference,
            notes: comments,
            tracking: purchase.tracking,
            lines: lines.map(lineInput),
          });
          if (post) {
            await receivePurchase(tenant.id, purchase.id, lines[0]?.location_id ?? purchase.location_id);
            await assetsAfterPost(lines);
          }
          await client.invalidateQueries({ queryKey: ["classic-inventory", tenant.id] });
          return;
        }
        const groups = new Map<string, PurchaseLine[]>();
        for (const line of lines) {
          const key = `${line.vendor_id}|${line.location_id}`;
          groups.set(key, [...(groups.get(key) ?? []), line]);
        }
        const made: Purchase[] = [];
        for (const group of groups.values()) {
          made.push(
            await addPurchase(
              tenant.id,
              {
                vendor_id: group[0]!.vendor_id,
                purchased_on: purchasedOn,
                location_id: group[0]!.location_id,
                vendor_reference: reference,
                notes: comments,
                tracking: [],
                lines: group.map(lineInput),
              },
              post,
            ),
          );
        }
        if (post) await assetsAfterPost(lines);
        await client.invalidateQueries({ queryKey: ["classic-inventory", tenant.id] });
        if (made.length === 1) void navigate(PATHS.purchase(made[0]!.id), { replace: true });
        else void navigate(`${PATHS.purchases}?tab=${post ? "posted" : "open"}`);
      },
      post ? "Purchase posted successfully." : purchase ? "Purchase updated successfully." : "Purchase saved successfully.",
    );
  };

  const refresh = () => void client.invalidateQueries({ queryKey: ["classic-inventory", tenant.id] });
  const status = purchase ? (purchase.status === "received" ? "Posted" : purchase.status === "draft" ? "Open" : "Cancelled") : "Open";
  const vendorChoices = vendorOptions(lookups);
  const total = lines.reduce((sum, line) => sum + (toMinor(line.cost) ?? 0) * (Number(line.quantity) || 0), 0);

  return (
    <div className="inv-page">
      <Section title="General Information">
        <FormGrid>
          <TextField label="Status" value={status} readOnly disabled />
          <DateField label="Transaction Date" required value={purchasedOn} disabled={!editable} onChange={(event) => setPurchasedOn(event.target.value)} />
          <TextField label="Reference #" value={reference} disabled={!editable} onChange={(event) => setReference(event.target.value)} maxLength={100} />
          <TextField label="Transaction ID" value={purchase?.number ?? ""} readOnly disabled />
          <TextField label="Created By" value={purchase ? lookups.person(purchase.created_by) : (session?.user.full_name ?? "")} readOnly disabled />
          <DateField label="Date Posted" value={purchase?.received_at?.slice(0, 10) ?? ""} readOnly disabled />
          <TextField label="Posted By" value={lookups.person(purchase?.received_by)} readOnly disabled />
        </FormGrid>
        <TextArea label="Comments" value={comments} disabled={!editable} onChange={(event) => setComments(event.target.value)} maxLength={380} />
      </Section>
      <Section
        title="Product Details"
        actions={
          editable ? (
            <button
              type="button"
              className="inv-icon-btn"
              aria-label="Add Product"
              title="Add Product"
              onClick={() => setLines([...lines, { ...blankLine(), vendor_id: purchase?.vendor_id ?? "", location_id: purchase?.location_id ?? "" }])}
            >
              <CirclePlus size={20} />
            </button>
          ) : undefined
        }
      >
        <div className="inv-lines">
          <table aria-label="Product Details">
            <thead>
              <tr>
                <th>
                  Qty<span className="cc-required"> *</span>
                </th>
                <th>HCPCS</th>
                <th>Vendor</th>
                <th>
                  Product<span className="cc-required"> *</span>
                </th>
                <th>Cost</th>
                <th>
                  Warehouse<span className="cc-required"> *</span>
                </th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {lines.map((line) => {
                const item = lookups.item(line.item_id);
                const products = lookups.items.filter((row) => row.active && (!line.hcpcs || row.billing_code === line.hcpcs));
                return (
                  <tr key={line.key}>
                    <td style={{ width: 80 }}>
                      <input
                        aria-label="Qty"
                        type="number"
                        min={1}
                        max={999}
                        value={line.quantity}
                        disabled={!editable}
                        onChange={(event) => set(line.key, { quantity: event.target.value, serials: [], assets: [] })}
                      />
                    </td>
                    <td>
                      <select aria-label="HCPCS" value={line.hcpcs} disabled={!editable} onChange={(event) => set(line.key, { hcpcs: event.target.value })}>
                        <option value="">Select</option>
                        {hcpcsOptions(lookups).map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <select
                        aria-label="Vendor"
                        value={line.vendor_id}
                        disabled={!editable || Boolean(purchase)}
                        onChange={(event) => set(line.key, { vendor_id: event.target.value, cost: line.item_id ? costOf(lookups, event.target.value, line.item_id) : line.cost })}
                      >
                        <option value="">Select</option>
                        {(vendorChoices.some((row) => row.value === line.vendor_id) || !line.vendor_id
                          ? vendorChoices
                          : [...vendorChoices, { value: line.vendor_id, label: lookups.vendorName(line.vendor_id) }]
                        ).map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <select
                        aria-label="Product"
                        value={line.item_id}
                        disabled={!editable}
                        onChange={(event) => {
                          const itemId = event.target.value;
                          const vendorId = line.vendor_id || lookups.vendorOfItem(itemId)?.id || "";
                          set(line.key, { item_id: itemId, vendor_id: vendorId, cost: itemId ? costOf(lookups, vendorId, itemId) : "", serials: [], assets: [], lot: "" });
                        }}
                      >
                        <option value="">Select</option>
                        {products.map((row) => (
                          <option key={row.id} value={row.id}>
                            {row.code} - {row.name}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <input aria-label="Cost" inputMode="decimal" style={{ width: 70 }} value={line.cost} disabled={!editable} onChange={(event) => set(line.key, { cost: event.target.value })} />
                    </td>
                    <td>
                      <select aria-label="Warehouse" value={line.location_id} disabled={!editable} onChange={(event) => set(line.key, { location_id: event.target.value })}>
                        <option value="">Select</option>
                        {warehouseOptions(lookups).map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      {item?.serialized || item?.lot_tracked ? (
                        <button
                          type="button"
                          className="inv-icon-btn"
                          aria-label={item.serialized ? "Add/Edit Serial No" : "Lot details"}
                          title={item.serialized ? "Add/Edit Serial No" : "Lot details"}
                          onClick={() => (item.serialized ? setSerialsFor(line) : setLotFor(line))}
                        >
                          <ListOrdered size={15} />
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="inv-icon-btn inv-danger"
                        aria-label="Delete"
                        disabled={!editable || lines.length === 1}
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
                <td>{lines.reduce((sum, line) => sum + (Number(line.quantity) || 0), 0)}</td>
                <td colSpan={3}>Total</td>
                <td className="inv-num">{money(total, purchase?.currency)}</td>
                <td colSpan={2} />
              </tr>
            </tfoot>
          </table>
        </div>
      </Section>
      {error ? (
        <p className="cc-alert" data-tone="error" role="alert">
          {error}
        </p>
      ) : null}
      <section className="cc-card">
        <div className="cc-card-body">
          <Tabs
            label="Purchase details"
            items={[
              {
                id: "documents",
                label: "Documents",
                content: purchase ? <DocumentsTab ownerType="payables_purchase" ownerId={purchase.id} /> : <p className="inv-note">Save the purchase, then add its documents.</p>,
              },
              {
                id: "serials",
                label: `Serial Numbers (${lines.reduce((sum, line) => sum + line.serials.length, 0)})`,
                content: (
                  <ul>{lines.flatMap((line) => line.serials.map((serial) => <li key={`${line.key}-${serial}`}>{`${lookups.item(line.item_id)?.code ?? ""}: ${serial}`}</li>))}</ul>
                ),
              },
              {
                id: "notes",
                label: "Notes",
                content: purchase ? (
                  <NotesTab
                    label="Notes"
                    queryKey={["classic-inventory", tenant.id, "purchase-notes", purchase.id]}
                    load={() => fetchPurchaseNotes(tenant.id, purchase.id)}
                    add={(text) => addPurchaseNote(tenant.id, purchase.id, text)}
                    canAdd={canChange}
                  />
                ) : (
                  <p className="inv-note">Save the purchase, then add notes.</p>
                ),
              },
              {
                id: "track",
                label: `Track${purchase ? ` (${purchase.tracking.length})` : ""}`,
                content: purchase ? (
                  <TrackTab purchase={purchase} canChange={canChange && purchase.status !== "cancelled"} onSaved={refresh} />
                ) : (
                  <p className="inv-note">Save the purchase, then add its tracking numbers.</p>
                ),
              },
              {
                id: "audit",
                label: "Audit",
                content: purchase ? <AuditTab purchase={purchase} lookups={lookups} /> : <p className="inv-note">No Records Found</p>,
              },
            ]}
          />
        </div>
      </section>
      <div className="inv-footer">
        {editable ? (
          <>
            <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => keep(false)}>
              Save
            </button>
            <button type="button" className="cc-btn inv-green" disabled={busy} onClick={() => keep(true)}>
              Save &amp; Post
            </button>
          </>
        ) : null}
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(PATHS.purchases)}>
          Cancel
        </button>
      </div>
      {serialsFor ? (
        <SerialNumbersDialog
          product={lookups.itemName(serialsFor.item_id)}
          quantity={Number(serialsFor.quantity) || 0}
          value={serialsFor.serials}
          assets={serialsFor.assets}
          readOnly={!editable}
          onClose={() => setSerialsFor(null)}
          onSave={(serials, assets) => {
            set(serialsFor.key, { serials, assets });
            setSerialsFor(null);
          }}
        />
      ) : null}
      {lotFor ? (
        <Dialog
          title="Lot Details"
          onClose={() => setLotFor(null)}
          width={480}
          actions={
            <button type="button" className="cc-btn inv-green" onClick={() => setLotFor(null)}>
              Save
            </button>
          }
        >
          <FormGrid>
            <TextField
              label="Lot Number"
              required
              value={lines.find((row) => row.key === lotFor.key)?.lot ?? ""}
              disabled={!editable}
              onChange={(event) => set(lotFor.key, { lot: event.target.value })}
              maxLength={60}
            />
            <DateField
              label="Expiration Date"
              value={lines.find((row) => row.key === lotFor.key)?.expires ?? ""}
              disabled={!editable}
              onChange={(event) => set(lotFor.key, { expires: event.target.value })}
            />
          </FormGrid>
        </Dialog>
      ) : null}
    </div>
  );
}

export function PurchaseAddPage() {
  const { purchaseId } = useParams();
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const purchase = useQuery({
    queryKey: ["classic-inventory", tenant.id, "purchase", purchaseId],
    enabled: Boolean(purchaseId),
    retry: false,
    queryFn: () => fetchPurchase(tenant.id, purchaseId!),
  });
  if (!purchaseId) return <PurchaseForm purchase={null} />;
  return (
    <LoadState loading={purchase.isPending || lookups.loading} error={purchase.error} onRetry={() => void purchase.refetch()}>
      {purchase.data ? <PurchaseForm key={purchase.data.updated_at} purchase={purchase.data} /> : null}
    </LoadState>
  );
}

