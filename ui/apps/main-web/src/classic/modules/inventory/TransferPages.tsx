import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CirclePlus, ListOrdered, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import { useSession } from "../../../app/session";
import { useWorkspace } from "../../../app/WorkspaceContext";
import { cancelTransfer, fetchTransfer, fetchTransfers, receiveTransfer, requestTransfer, saveAssetNumbers, shipTransfer, type Transfer } from "../../../features/inventory/api";
import { addTransfers, fetchRoutes, planRoute } from "../../../features/scheduling/routesApi";
import { DataGrid, DateField, Dialog, FormGrid, LoadState, SelectField, Tabs, TextArea, TextField, useClassicAccess, useClassicHeader } from "../../components";
import { transferColumns } from "./columns";
import { dateText, hcpcsOptions, PATHS, today, TRANSFER_STATUS_TEXT, useListOptions, useLookups, useResources, warehouseOptions, withCurrent, type Lookups } from "./lib";
import { AuditGrid, Section, SerialNumbersDialog, useRunner, type AuditRow } from "./parts";

/** The old Transfer Inventory pages: Open and Posted lists, and the transfer page. In the
 *  new API a transfer is requested (stock held at the source), shipped (in transit) and
 *  received (posted into the destination). */

function TransferGrid({ statuses }: { statuses: string[] }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const navigate = useNavigate();
  const rows = useQuery({
    queryKey: ["classic-inventory", tenant.id, "transfers", statuses],
    retry: false,
    queryFn: async () => {
      const pages = await Promise.all(statuses.map((status) => fetchTransfers(tenant.id, { status, limit: 200 })));
      return pages.flatMap((page) => page.rows).sort((a, b) => b.created_at.localeCompare(a.created_at));
    },
  });
  return (
    <LoadState loading={rows.isPending} error={rows.error} onRetry={() => void rows.refetch()}>
      <DataGrid
        label={`Transfers, ${statuses.join(" and ")}`}
        columns={transferColumns(lookups)}
        rows={rows.data ?? []}
        rowKey={(row) => row.id}
        onRowClick={(row) => void navigate(PATHS.transfer(row.id))}
        storageKey="inventory-transfers"
        exportName="transfers"
        emptyText="No Records Found"
      />
    </LoadState>
  );
}

export function TransferListPage() {
  const access = useClassicAccess();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "posted" ? "posted" : "open";
  const canAdd = access.canWrite("inventory.change");
  const header = useMemo(
    () => ({
      actions: canAdd ? (
        <button type="button" className="cc-btn cc-btn-accent" onClick={() => void navigate(PATHS.transferAdd)}>
          Add Transfer Inventory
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
          label="Transfer Inventory"
          value={tab}
          onChange={(next) => setParams({ tab: next }, { replace: true })}
          items={[
            {
              id: "open",
              label: "Open",
              content: <TransferGrid statuses={["requested", "shipped"]} />,
            },
            {
              id: "posted",
              label: "Posted",
              content: <TransferGrid statuses={["received", "cancelled"]} />,
            },
          ]}
        />
      </div>
    </section>
  );
}

interface Line {
  key: string;
  quantity: string;
  hcpcs: string;
  item_id: string;
  from: string;
  to: string;
  serials: string[];
}

let counter = 0;
const blankLine = (from = "", to = ""): Line => ({
  key: `t-${++counter}`,
  quantity: "1",
  hcpcs: "",
  item_id: "",
  from,
  to,
  serials: [],
});

function LinesTable({
  lines,
  lookups,
  onChange,
  onSerials,
  readOnly,
}: {
  lines: Line[];
  lookups: Lookups;
  onChange?: (lines: Line[]) => void;
  onSerials: (line: Line) => void;
  readOnly?: boolean;
}) {
  const set = (key: string, change: Partial<Line>) => onChange?.(lines.map((line) => (line.key === key ? { ...line, ...change } : line)));
  const places = warehouseOptions(lookups);
  const placeSelect = (line: Line, key: "from" | "to", label: string) =>
    readOnly ? (
      lookups.location(line[key])
    ) : (
      <select aria-label={label} value={line[key]} onChange={(event) => set(line.key, { [key]: event.target.value })}>
        <option value="">Select</option>
        {places.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    );
  return (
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
            <th>
              Warehouse From<span className="cc-required"> *</span>
            </th>
            <th>
              Warehouse To<span className="cc-required"> *</span>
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
                  {readOnly ? (
                    line.quantity
                  ) : (
                    <input
                      aria-label="Qty"
                      type="number"
                      min={1}
                      value={line.quantity}
                      onChange={(event) =>
                        set(line.key, {
                          quantity: event.target.value,
                          serials: [],
                        })
                      }
                    />
                  )}
                </td>
                <td>
                  {readOnly ? (
                    item?.billing_code
                  ) : (
                    <select aria-label="HCPCS" value={line.hcpcs} onChange={(event) => set(line.key, { hcpcs: event.target.value })}>
                      <option value="">Select</option>
                      {hcpcsOptions(lookups).map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  )}
                </td>
                <td>{lookups.vendorOfItem(line.item_id)?.name ?? ""}</td>
                <td>
                  {readOnly ? (
                    lookups.itemName(line.item_id)
                  ) : (
                    <select
                      aria-label="Product"
                      value={line.item_id}
                      onChange={(event) =>
                        set(line.key, {
                          item_id: event.target.value,
                          serials: [],
                        })
                      }
                    >
                      <option value="">Select</option>
                      {products.map((row) => (
                        <option key={row.id} value={row.id}>
                          {row.code} - {row.name}
                        </option>
                      ))}
                    </select>
                  )}
                </td>
                <td>{placeSelect(line, "from", "Warehouse From")}</td>
                <td>{placeSelect(line, "to", "Warehouse To")}</td>
                <td style={{ whiteSpace: "nowrap" }}>
                  {item?.serialized ? (
                    <button type="button" className="inv-icon-btn" aria-label="Add/Edit Serial No" title="Add/Edit Serial No" onClick={() => onSerials(line)}>
                      <ListOrdered size={15} />
                    </button>
                  ) : null}
                  {readOnly ? null : (
                    <button
                      type="button"
                      className="inv-icon-btn inv-danger"
                      aria-label="Delete"
                      disabled={lines.length === 1}
                      onClick={() => onChange?.(lines.filter((row) => row.key !== line.key))}
                    >
                      <Trash2 size={15} />
                    </button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function auditOf(transfer: Transfer, lookups: Lookups): AuditRow[] {
  const rows: AuditRow[] = [
    {
      id: "created",
      at: transfer.created_at,
      action: "Created",
      field: "Status",
      before: "",
      after: "Open",
      by: lookups.person(transfer.requested_by) || transfer.by_module,
    },
  ];
  if (transfer.shipped_at)
    rows.push({
      id: "shipped",
      at: transfer.shipped_at,
      action: "Shipped",
      field: "Status",
      before: "Open",
      after: "In Transit",
      by: lookups.person(transfer.shipped_by),
    });
  if (transfer.received_at)
    rows.push({
      id: "received",
      at: transfer.received_at,
      action: "Posted",
      field: "Status",
      before: "In Transit",
      after: "Posted",
      by: lookups.person(transfer.received_by),
    });
  if (transfer.cancelled_at)
    rows.push({
      id: "cancelled",
      at: transfer.cancelled_at,
      action: "Cancelled",
      field: "Status",
      before: "Open",
      after: "Cancelled",
      by: lookups.person(transfer.cancelled_by),
    });
  return rows;
}

/** Puts transfers on the assigned resource's route for the day, planning the route if it
 *  has none yet. */
async function routeTransfers(tenantId: string, day: string, resourceId: string, transferIds: string[]) {
  const routes = await fetchRoutes(tenantId, day);
  const found = routes.find((route) => route.resource_id === resourceId && route.status !== "cancelled" && route.status !== "finished");
  const route = found ?? (await planRoute(tenantId, day, resourceId));
  await addTransfers(tenantId, route.id, transferIds);
}

/** A new transfer: one per pair of warehouses on the lines. */
function NewTransfer() {
  const { tenant } = useWorkspace();
  const { session } = useSession();
  const lookups = useLookups();
  const access = useClassicAccess();
  const navigate = useNavigate();
  const client = useQueryClient();
  const { busy, run } = useRunner();
  const [reference, setReference] = useState("");
  const [comments, setComments] = useState("");
  const [kind, setKind] = useState("");
  const [assignedTo, setAssignedTo] = useState("");
  const [routeOn, setRouteOn] = useState("");
  const [lines, setLines] = useState<Line[]>(() => [blankLine()]);
  const [assets, setAssets] = useState<Record<string, string[]>>({});
  const [serialsFor, setSerialsFor] = useState<Line | null>(null);
  const [error, setError] = useState("");
  const kinds = useListOptions("transfer_type");
  const resources = useResources();
  const canRoute = access.canWrite("scheduling.routes.change");
  const header = useMemo(() => ({ title: "Add Transfer Inventory" }), []);
  useClassicHeader(header);

  /** "post" receives at once; "route" puts it on the assigned route; "queue" leaves it
   *  requested, waiting in the scheduling route queue. */
  const save = (how: "save" | "post" | "route" | "queue") => {
    const post = how === "post";
    if (how === "route" && (!assignedTo || !routeOn)) return setError("Assign To and Route Date are Required to route the transfer.");
    for (const line of lines) {
      const qty = Number(line.quantity);
      const item = lookups.item(line.item_id);
      if (!Number.isInteger(qty) || qty < 1) return setError("Qty is Required");
      if (!item) return setError("Product is Required");
      if (!line.from || !line.to) return setError("Warehouse From and Warehouse To are Required");
      if (line.from === line.to) return setError("Warehouse From and Warehouse To must differ");
      if (item.serialized && line.serials.length !== qty) return setError(`Enter ${qty} serial number${qty === 1 ? "" : "s"} for ${item.code}.`);
    }
    setError("");
    const groups = new Map<string, Line[]>();
    for (const line of lines) groups.set(`${line.from}>${line.to}`, [...(groups.get(`${line.from}>${line.to}`) ?? []), line]);
    void run(
      async () => {
        const made: Transfer[] = [];
        for (const group of groups.values()) {
          let transfer = await requestTransfer(tenant.id, {
            from_location_id: group[0]!.from,
            to_location_id: group[0]!.to,
            note: comments.trim(),
            kind,
            assigned_to: assignedTo || null,
            route_on: routeOn || null,
            lines: group.map((line) => ({
              item_id: line.item_id,
              quantity: Number(line.quantity),
              ...(line.serials.length ? { serials: line.serials } : {}),
            })),
          });
          if (post) {
            transfer = await shipTransfer(tenant.id, transfer.id, reference);
            transfer = await receiveTransfer(
              tenant.id,
              transfer.id,
              transfer.lines.map((line) => ({
                line_id: line.id,
                quantity: line.quantity,
                ...(line.serials.length ? { serials: line.serials } : {}),
              })),
              "",
            );
          }
          made.push(transfer);
        }
        for (const line of lines) {
          const numbers = line.serials.map((serial, index) => ({ serial, asset_number: assets[line.key]?.[index] ?? "" })).filter((row) => row.asset_number);
          if (numbers.length) await saveAssetNumbers(tenant.id, line.item_id, numbers);
        }
        if (how === "route") await routeTransfers(tenant.id, routeOn, assignedTo, made.map((transfer) => transfer.id));
        await client.invalidateQueries({
          queryKey: ["classic-inventory", tenant.id],
        });
        if (made.length === 1) void navigate(PATHS.transfer(made[0]!.id), { replace: true });
        else void navigate(`${PATHS.transfers}?tab=${post ? "posted" : "open"}`);
      },
      post
        ? "Transfer posted successfully."
        : how === "route"
          ? "Transfer saved and routed successfully."
          : how === "queue"
            ? "Transfer saved to the route queue successfully."
            : "Transfer saved successfully.",
    );
  };

  return (
    <div className="inv-page">
      <Section title="General Information">
        <FormGrid>
          <TextField label="Status" value="Open" readOnly disabled />
          <DateField label="Transaction Date" value={today()} readOnly disabled />
          <TextField
            label="Reference #"
            value={reference}
            onChange={(event) => setReference(event.target.value)}
            maxLength={120}
            hint="Kept as the tracking number when shipped."
          />
          <TextField label="Transaction ID" value="" readOnly disabled />
          <TextField label="Created By" value={session?.user.full_name ?? ""} readOnly disabled />
          <DateField label="Date Posted" value="" readOnly disabled />
          <TextField label="Posted By" value="" readOnly disabled />
          <SelectField label="Transfer Type" options={kinds} placeholder="Select" value={kind} onChange={(event) => setKind(event.target.value)} />
          <SelectField
            label="Assign To"
            options={resources.filter((row) => row.active).map((row) => ({ value: row.id, label: row.name }))}
            placeholder="Select"
            value={assignedTo}
            onChange={(event) => setAssignedTo(event.target.value)}
          />
          <DateField label="Route Date" min={today()} value={routeOn} onChange={(event) => setRouteOn(event.target.value)} />
        </FormGrid>
        <TextArea label="Comments" value={comments} onChange={(event) => setComments(event.target.value)} maxLength={500} />
      </Section>
      <Section
        title="Product Details"
        actions={
          <button
            type="button"
            className="inv-icon-btn"
            aria-label="Add Product"
            title="Add Product"
            onClick={() => setLines([...lines, blankLine(lines[lines.length - 1]?.from, lines[lines.length - 1]?.to)])}
          >
            <CirclePlus size={20} />
          </button>
        }
      >
        <LinesTable lines={lines} lookups={lookups} onChange={setLines} onSerials={setSerialsFor} />
      </Section>
      {error ? (
        <p className="cc-alert" data-tone="error" role="alert">
          {error}
        </p>
      ) : null}
      <div className="inv-footer">
        {access.canWrite("inventory.change") ? (
          <>
            <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => save("save")}>
              Save
            </button>
            <button type="button" className="cc-btn inv-green" disabled={busy} onClick={() => save("post")}>
              Save &amp; Post
            </button>
            <button
              type="button"
              className="cc-btn cc-btn-accent"
              disabled={busy || !canRoute}
              title={canRoute ? "Put the transfer on the assigned route for the Route Date" : "Routing needs the routes permission"}
              onClick={() => save("route")}
            >
              Save &amp; Route
            </button>
            <button type="button" className="cc-btn cc-btn-accent" disabled={busy} title="Leave the transfer in the route queue for dispatch" onClick={() => save("queue")}>
              Save &amp; Queue
            </button>
          </>
        ) : null}
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(PATHS.transfers)}>
          Cancel
        </button>
      </div>
      {serialsFor ? (
        <SerialNumbersDialog
          product={lookups.itemName(serialsFor.item_id)}
          quantity={Number(serialsFor.quantity) || 0}
          value={serialsFor.serials}
          assets={assets[serialsFor.key]}
          onClose={() => setSerialsFor(null)}
          onSave={(serials, numbers) => {
            setLines(lines.map((line) => (line.key === serialsFor.key ? { ...line, serials } : line)));
            setAssets((current) => ({ ...current, [serialsFor.key]: numbers }));
            setSerialsFor(null);
          }}
        />
      ) : null}
    </div>
  );
}

function ShipDialog({ onSave, onClose, busy }: { onSave: (tracking: string) => void; onClose: () => void; busy: boolean }) {
  const [tracking, setTracking] = useState("");
  return (
    <Dialog
      title="Ship Transfer"
      onClose={onClose}
      width={480}
      actions={
        <>
          <button type="button" className="cc-btn inv-green" disabled={busy} onClick={() => onSave(tracking)}>
            Ship
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <TextField label="Reference # / Tracking No." value={tracking} onChange={(event) => setTracking(event.target.value)} maxLength={120} />
    </Dialog>
  );
}

function PostDialog({
  transfer,
  lookups,
  onSave,
  onClose,
  busy,
}: {
  transfer: Transfer;
  lookups: Lookups;
  onSave: (arrived: Record<string, number>, reason: string) => void;
  onClose: () => void;
  busy: boolean;
}) {
  const [arrived, setArrived] = useState<Record<string, string>>(() => Object.fromEntries(transfer.lines.map((line) => [line.id, String(line.quantity)])));
  const [reason, setReason] = useState("");
  const short = transfer.lines.some((line) => Number(arrived[line.id]) < line.quantity);
  return (
    <Dialog
      title="Post Transfer"
      onClose={onClose}
      width={620}
      actions={
        <>
          <button
            type="button"
            className="cc-btn inv-green"
            disabled={busy || (short && !reason.trim())}
            onClick={() => onSave(Object.fromEntries(Object.entries(arrived).map(([id, value]) => [id, Number(value) || 0])), reason)}
          >
            Post
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <div className="inv-lines">
        <table>
          <thead>
            <tr>
              <th>Product</th>
              <th>Sent</th>
              <th>Arrived</th>
            </tr>
          </thead>
          <tbody>
            {transfer.lines.map((line) => (
              <tr key={line.id}>
                <td>{lookups.itemName(line.item_id)}</td>
                <td>{line.quantity}</td>
                <td>
                  <input
                    aria-label={`Arrived ${lookups.item(line.item_id)?.code ?? line.line_no}`}
                    type="number"
                    min={0}
                    max={line.quantity}
                    value={arrived[line.id] ?? ""}
                    onChange={(event) => setArrived({ ...arrived, [line.id]: event.target.value })}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {short ? <TextArea label="Reason (what did not arrive is written off)" required value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} /> : null}
    </Dialog>
  );
}

function ExistingTransfer({ transfer }: { transfer: Transfer }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const access = useClassicAccess();
  const navigate = useNavigate();
  const client = useQueryClient();
  const { busy, run } = useRunner();
  const [asking, setAsking] = useState<"ship" | "post" | "cancel" | null>(null);
  const [serialsFor, setSerialsFor] = useState<Line | null>(null);
  const kinds = useListOptions("transfer_type");
  const resources = useResources();
  const resourceName = (id: string | null | undefined) => (id ? (resources.find((row) => row.id === id)?.name ?? "") : "");
  const [reason, setReason] = useState("");
  const canChange = access.canWrite("inventory.change");
  const refresh = () => client.invalidateQueries({ queryKey: ["classic-inventory", tenant.id] });
  const header = useMemo(
    () => ({
      title: `Transfer Inventory ${transfer.number}`,
      actions: canChange ? (
        <>
          {transfer.status === "requested" ? (
            <button type="button" className="cc-btn cc-btn-accent" onClick={() => setAsking("ship")}>
              Ship
            </button>
          ) : null}
          {transfer.status === "shipped" ? (
            <button type="button" className="cc-btn cc-btn-accent" onClick={() => setAsking("post")}>
              Post
            </button>
          ) : null}
          {transfer.status === "requested" ? (
            <button type="button" className="cc-btn cc-btn-warn" onClick={() => setAsking("cancel")}>
              Cancel Transfer
            </button>
          ) : null}
        </>
      ) : undefined,
    }),
    [transfer.number, transfer.status, canChange],
  );
  useClassicHeader(header);
  const lines: Line[] = transfer.lines.map((line) => ({
    key: line.id,
    quantity: String(line.quantity),
    hcpcs: "",
    item_id: line.item_id,
    from: transfer.from_location_id,
    to: transfer.to_location_id,
    serials: line.serials,
  }));
  return (
    <div className="inv-page">
      <Section title="General Information">
        <FormGrid>
          <TextField label="Status" value={TRANSFER_STATUS_TEXT[transfer.status] ?? transfer.status} readOnly disabled />
          <TextField label="Transaction Date" value={dateText(transfer.created_at)} readOnly disabled />
          <TextField label="Reference #" value={transfer.tracking} readOnly disabled />
          <TextField label="Transaction ID" value={transfer.number} readOnly disabled />
          <TextField label="Created By" value={lookups.person(transfer.requested_by) || transfer.by_module} readOnly disabled />
          <TextField label="Date Posted" value={dateText(transfer.received_at)} readOnly disabled />
          <TextField label="Posted By" value={lookups.person(transfer.received_by)} readOnly disabled />
          <SelectField label="Transfer Type" options={withCurrent(kinds, transfer.kind ?? "")} placeholder="Select" value={transfer.kind ?? ""} disabled />
          <TextField label="Assign To" value={resourceName(transfer.assigned_to)} readOnly disabled />
          <DateField label="Route Date" value={transfer.route_on ?? ""} readOnly disabled />
        </FormGrid>
        <TextArea label="Comments" value={transfer.note} readOnly disabled />
        {transfer.reason ? <p className="inv-note">Reason: {transfer.reason}</p> : null}
      </Section>
      <Section title="Product Details">
        <LinesTable lines={lines} lookups={lookups} onSerials={setSerialsFor} readOnly />
      </Section>
      <Section title="Audit">
        <AuditGrid rows={auditOf(transfer, lookups)} />
      </Section>
      <div className="inv-footer">
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(PATHS.transfers)}>
          Cancel
        </button>
      </div>
      {serialsFor ? (
        <SerialNumbersDialog
          product={lookups.itemName(serialsFor.item_id)}
          quantity={serialsFor.serials.length}
          value={serialsFor.serials}
          readOnly
          onClose={() => setSerialsFor(null)}
          onSave={() => setSerialsFor(null)}
        />
      ) : null}
      {asking === "ship" ? (
        <ShipDialog
          busy={busy}
          onClose={() => setAsking(null)}
          onSave={(tracking) =>
            void run(async () => {
              await shipTransfer(tenant.id, transfer.id, tracking);
              setAsking(null);
              await refresh();
            }, "Transfer shipped successfully.")
          }
        />
      ) : null}
      {asking === "post" ? (
        <PostDialog
          transfer={transfer}
          lookups={lookups}
          busy={busy}
          onClose={() => setAsking(null)}
          onSave={(arrived, why) =>
            void run(async () => {
              await receiveTransfer(
                tenant.id,
                transfer.id,
                transfer.lines.map((line) => {
                  const quantity = Math.min(line.quantity, arrived[line.id] ?? line.quantity);
                  return {
                    line_id: line.id,
                    quantity,
                    ...(line.serials.length && quantity === line.quantity ? { serials: line.serials } : {}),
                  };
                }),
                why,
              );
              setAsking(null);
              await refresh();
            }, "Transfer posted successfully.")
          }
        />
      ) : null}
      {asking === "cancel" ? (
        <Dialog
          title="Cancel Transfer"
          onClose={() => setAsking(null)}
          width={480}
          actions={
            <>
              <button
                type="button"
                className="cc-btn cc-btn-warn"
                disabled={busy || !reason.trim()}
                onClick={() =>
                  void run(async () => {
                    await cancelTransfer(tenant.id, transfer.id, reason);
                    setAsking(null);
                    await refresh();
                  }, "Transfer cancelled successfully.")
                }
              >
                Cancel Transfer
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAsking(null)}>
                Close
              </button>
            </>
          }
        >
          <TextArea label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} />
        </Dialog>
      ) : null}
    </div>
  );
}

export function TransferPage() {
  const { transferId } = useParams();
  const { tenant } = useWorkspace();
  const transfer = useQuery({
    queryKey: ["classic-inventory", tenant.id, "transfer", transferId],
    enabled: Boolean(transferId),
    retry: false,
    queryFn: () => fetchTransfer(tenant.id, transferId!),
  });
  if (!transferId) return <NewTransfer />;
  return (
    <LoadState loading={transfer.isPending} error={transfer.error} onRetry={() => void transfer.refetch()}>
      {transfer.data ? <ExistingTransfer key={transfer.data.updated_at} transfer={transfer.data} /> : null}
    </LoadState>
  );
}
