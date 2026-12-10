import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Info, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchPolicies } from "../../../features/coverage/api";
import { downloadDocument, fetchDocuments, saveFile, sizeText, type StoredDocument } from "../../../features/documents/api";
import { downloadBundle, makeBundle } from "../../../features/documents/manage";
import { fetchDelivery, STATUS_LABEL, type Order } from "../../../features/orders/api";
import { fetchShares, type ProShare } from "../../../features/portal/proApi";
import { fetchAppointments } from "../../../features/scheduling/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, Dialog, TextField, useClassicAccess, useClassicToast, type DataGridProps, type GridColumn } from "../../components";
import { contactName, dateText, dateTimeText, listLabel, useBranches, useContacts, useReferenceLists } from "./common";

/**
 * The Facility Portal's order grid: one row an order, opened to show its documents, which
 * are picked to download. Picked files are zipped on the server under the name given (the
 * zip is listed in Download Files until it lapses); a pick too big for one zip is saved
 * file by file.
 */

/** The server's limits for one zip. */
export const ZIP_MAX_DOCUMENTS = 200;
export const ZIP_MAX_BYTES = 200 * 1024 * 1024;

/** The facility each order was shared with in the pro portal; empty when the person may
 *  not see the shares. */
export function useOrderShares(): ProShare[] {
  const { tenant } = useWorkspace();
  const shares = useQuery({
    queryKey: ["classic", "facility-shares", tenant.id],
    staleTime: 60_000,
    retry: false,
    queryFn: () =>
      fetchShares(tenant.id)
        .then((found) => found.shares)
        .catch(() => [] as ProShare[]),
  });
  return shares.data ?? [];
}

function usePrimaryPolicy(contactId: string) {
  const { tenant } = useWorkspace();
  const policies = useQuery({
    queryKey: ["classic", "chat-policies", tenant.id, contactId],
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchPolicies(tenant.id, { contact_id: contactId, limit: 10 }).catch(() => ({ rows: [], total: 0 })),
  });
  const rows = policies.data?.rows ?? [];
  return rows.find((policy) => policy.level === "primary" && policy.in_force) ?? rows[0];
}

function PolicyCell({ contactId, part }: { contactId: string; part: "payer" | "member" }) {
  const policy = usePrimaryPolicy(contactId);
  if (!policy) return <>-</>;
  return <>{part === "payer" ? policy.payer_name || "-" : policy.member_id || "-"}</>;
}

function ScheduleCell({ order, part }: { order: Order; part: "date" | "time" }) {
  const { tenant } = useWorkspace();
  const appointments = useQuery({
    queryKey: ["classic", "chat-appointments", tenant.id, order.contact_id],
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchAppointments(tenant.id, { contact_id: order.contact_id, limit: 50 }).catch(() => ({ rows: [], total: 0 })),
  });
  const found = (appointments.data?.rows ?? [])
    .filter((item) => item.order_id === order.id && item.status !== "cancelled")
    .sort((a, b) => a.starts_at.localeCompare(b.starts_at))[0];
  if (!found) return <>-</>;
  if (part === "date") return <>{dateText(found.local_starts || found.starts_at)}</>;
  return <>{new Date(found.starts_at).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" })}</>;
}

function InstructionCell({ orderId }: { orderId: string }) {
  const { tenant } = useWorkspace();
  const delivery = useQuery({
    queryKey: ["classic", "facility-delivery", tenant.id, orderId],
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchDelivery(tenant.id, orderId).catch(() => null),
  });
  const note = delivery.data?.note ?? "";
  return <span title={note}>{note || "-"}</span>;
}

type GridPassThrough = Pick<DataGridProps<Order>, "total" | "query" | "onQueryChange" | "loading" | "error">;

export function OrderDocuments({
  orders,
  label,
  storageKey,
  downloadAll,
  documentKind = "",
  ...grid
}: {
  orders: Order[];
  label: string;
  storageKey: string;
  downloadAll?: boolean;
  /** Show only this type of document under each opened order. */
  documentKind?: string;
} & GridPassThrough) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const shares = useOrderShares();
  const facilityOf = (orderId: string) => [...new Set(shares.filter((share) => share.order_id === orderId).map((share) => share.place_name))].join(", ");
  const toast = useClassicToast();
  const access = useClassicAccess();
  const canDownload = access.can("documents.see");
  const lists = useReferenceLists();
  const branches = useBranches();
  const contacts = useContacts(orders.map((order) => order.contact_id));
  const [open, setOpen] = useState<string[]>([]);
  const [picked, setPicked] = useState<Map<string, StoredDocument>>(new Map());
  const [asking, setAsking] = useState<StoredDocument[] | null>(null);
  const [busy, setBusy] = useState(false);

  const documents = useQueries({
    queries: open.map((orderId) => ({
      queryKey: ["classic", "order-documents", tenant.id, orderId],
      retry: false,
      queryFn: () => fetchDocuments(tenant.id, { owner_type: "order", owner_id: orderId, limit: 100 }),
      select: (found: Awaited<ReturnType<typeof fetchDocuments>>) => (documentKind ? { ...found, rows: found.rows.filter((document) => document.kind === documentKind) } : found),
    })),
  });

  const toggleOpen = (id: string) => setOpen(open.includes(id) ? open.filter((other) => other !== id) : [...open, id]);
  const togglePick = (document: StoredDocument) => {
    const next = new Map(picked);
    if (next.has(document.id)) next.delete(document.id);
    else next.set(document.id, document);
    setPicked(next);
  };
  const size = [...picked.values()].reduce((total, document) => total + (document.size_bytes ?? 0), 0);

  const download = async (list: StoredDocument[], zipName = "") => {
    setBusy(true);
    try {
      const bytes = list.reduce((total, document) => total + (document.size_bytes ?? 0), 0);
      if (list.length > 1 && list.length <= ZIP_MAX_DOCUMENTS && bytes <= ZIP_MAX_BYTES) {
        const bundle = await makeBundle(
          tenant.id,
          list.map((document) => document.id),
          zipName,
        );
        void client.invalidateQueries({ queryKey: ["classic", "facility-zips", tenant.id] });
        saveFile(await downloadBundle(tenant.id, bundle.id));
      } else {
        for (const document of list) saveFile(await downloadDocument(tenant.id, document.id));
      }
      toast.success(`${list.length} document(s) downloaded.`);
      setAsking(null);
      setPicked(new Map());
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  const columns: GridColumn<Order>[] = [
    {
      id: "open",
      header: "",
      width: 36,
      sortable: false,
      filter: false,
      cell: (order) => (
        <button
          type="button"
          className="cp-icon-btn"
          aria-expanded={open.includes(order.id)}
          aria-label={`Documents of order ${order.number}`}
          onClick={(event) => {
            event.stopPropagation();
            toggleOpen(order.id);
          }}
        >
          {open.includes(order.id) ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}
        </button>
      ),
    },
    {
      id: "patient",
      header: "Patient Name",
      value: (order) => contactName(contacts.get(order.contact_id), ""),
      cell: (order) => <Link to={`/classic/dashboard/user/patientManagement/${order.contact_id}`}>{contactName(contacts.get(order.contact_id), "Patient")}</Link>,
    },
    { id: "dob", header: "Date of Birth", value: (order) => dateText(contacts.get(order.contact_id)?.dob) },
    { id: "order_type", header: "Order Type", value: (order) => listLabel(lists, "order_type", order.order_type, "orders") },
    { id: "number", header: "Order #", cell: (order) => <Link to={`/classic/dashboard/user/orders/${order.id}`}>{order.number}</Link>, value: (order) => order.number },
    { id: "insurance", header: "Insurance", sortable: false, filter: false, cell: (order) => <PolicyCell contactId={order.contact_id} part="payer" /> },
    { id: "policy", header: "Policy Number", sortable: false, filter: false, cell: (order) => <PolicyCell contactId={order.contact_id} part="member" /> },
    { id: "schedule_date", header: "Schedule Date", sortable: false, filter: false, cell: (order) => <ScheduleCell order={order} part="date" /> },
    { id: "schedule_time", header: "Schedule Time", sortable: false, filter: false, cell: (order) => <ScheduleCell order={order} part="time" /> },
    { id: "status", header: "Workflow Status", value: (order) => STATUS_LABEL[order.status] ?? order.status },
    { id: "branch", header: "Branch Office", value: (order) => branches.find((branch) => branch.id === order.branch_id)?.name ?? "" },
    { id: "instruction", header: "Order Instruction", sortable: false, filter: false, cell: (order) => <InstructionCell orderId={order.id} />, hidden: true },
    { id: "created_at", header: "Created On", value: (order) => dateTimeText(order.created_at) },
    { id: "doctor", header: "Doctor", value: (order) => order.prescriber_name },
    { id: "npi", header: "Doctor NPI", value: (order) => order.prescriber_npi },
    { id: "facility", header: "Facility", value: (order) => facilityOf(order.id), hidden: true },
  ];

  const openOrders = orders.filter((order) => open.includes(order.id));
  const allDocuments = documents.flatMap((result) => result.data?.rows ?? []);

  return (
    <div>
      {picked.size ? (
        <div className="cp-info-bar" role="status">
          <Info size={18} aria-hidden />
          <span>
            Selected {picked.size} document(s) to download with the file size of {sizeText(size)}.
          </span>
        </div>
      ) : null}
      <DataGrid label={label} columns={columns} rows={orders} rowKey={(order) => order.id} storageKey={storageKey} exportName={label} onRowClick={(order) => toggleOpen(order.id)} {...grid} />
      {openOrders.map((order) => {
        const result = documents[open.indexOf(order.id)];
        const rows = result?.data?.rows ?? [];
        return (
          <section key={order.id} className="cp-docs" aria-label={`Documents of order ${order.number}`}>
            <strong>Order # {order.number}</strong>
            {result?.isPending ? <p className="cc-loading">Loading…</p> : null}
            {result?.error ? <p role="alert">{messageOf(result.error)}</p> : null}
            {result && !result.isPending && !rows.length ? <p className="cc-loading">No Rows To Show</p> : null}
            {rows.length ? (
              <table>
                <thead>
                  <tr>
                    <th style={{ width: 32 }} />
                    <th>Document Type</th>
                    <th>Document</th>
                    <th>Created On</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((document) => (
                    <tr key={document.id}>
                      <td>
                        <input type="checkbox" aria-label={`Select ${document.title || document.kind}`} disabled={!canDownload} checked={picked.has(document.id)} onChange={() => togglePick(document)} />
                      </td>
                      <td>{listLabel(lists, "document_type", document.kind, "documents")}</td>
                      <td>{document.title}</td>
                      <td>{dateTimeText(document.received_at)}</td>
                      <td>
                        <button type="button" className="cc-btn cc-btn-stroked" style={{ height: 24 }} disabled={!canDownload || busy} onClick={() => void download([document])}>
                          Download
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
          </section>
        );
      })}
      {canDownload && (picked.size || (downloadAll && orders.length)) ? (
        <div className="cp-footer-actions">
          <button type="button" className="cc-btn cc-btn-accent" disabled={!picked.size || busy} onClick={() => setAsking([...picked.values()])}>
            Download
          </button>
          {downloadAll ? (
            <button type="button" className="cc-btn cc-btn-stroked" disabled={!allDocuments.length || busy} onClick={() => setAsking(allDocuments)} title="Every document of the opened orders">
              Download All
            </button>
          ) : null}
        </div>
      ) : null}
      {asking ? <DownloadDialog documents={asking} busy={busy} onDownload={(name) => void download(asking, name)} onClose={() => setAsking(null)} /> : null}
    </div>
  );
}

function DownloadDialog({ documents, busy, onDownload, onClose }: { documents: StoredDocument[]; busy: boolean; onDownload: (zipName: string) => void; onClose: () => void }) {
  const size = documents.reduce((total, document) => total + (document.size_bytes ?? 0), 0);
  const [name, setName] = useState("");
  const zipped = documents.length > 1 && documents.length <= ZIP_MAX_DOCUMENTS && size <= ZIP_MAX_BYTES;
  return (
    <Dialog
      title="Download"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => onDownload(name)}>
            Download
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <p>
        Selected {documents.length} document(s) to download with the file size of {sizeText(size)}.
      </p>
      {zipped ? (
        <TextField
          label="Zip File Name"
          maxLength={120}
          value={name}
          hint="The zip is also kept in Download Files until it lapses (a day, unless the organization set otherwise)."
          onChange={(event) => setName(event.target.value)}
        />
      ) : null}
      {documents.length > 1 && !zipped ? (
        <p className="cp-warn">
          <TriangleAlert size={18} aria-hidden />
          Too many files or too large for one zip (200 files, 200 MB); the files are saved one by one.
        </p>
      ) : null}
    </Dialog>
  );
}
