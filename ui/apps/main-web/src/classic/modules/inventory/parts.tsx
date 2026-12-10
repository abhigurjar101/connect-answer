import { getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet } from "@connect/api-contracts";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Trash2 } from "lucide-react";
import { useState, type ReactNode } from "react";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { downloadDocument, fetchDocuments, readBase64, saveFile, uploadDocument, type StoredDocument } from "../../../features/documents/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, Dialog, FileUpload, LoadState, SelectField, TextArea, TextField, useClassicAccess, useClassicToast, type GridColumn } from "../../components";
import { dateTimeText, useLookups } from "./lib";
import "./inventory.css";

/** A white panel with the old blue section title ("General Information"). */
export function Section({ title, children, actions }: { title: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="cc-card" aria-label={title}>
      <div className="cc-card-body">
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <h2 className="inv-section-title">{title}</h2>
          {actions ? <span style={{ marginLeft: "auto" }}>{actions}</span> : null}
        </div>
        {children}
      </div>
    </section>
  );
}

/** Runs a save, says how it went, and keeps the button off while it runs. */
export function useRunner() {
  const toast = useClassicToast();
  const [busy, setBusy] = useState(false);
  const run = async <T,>(work: () => Promise<T>, done?: string): Promise<T | undefined> => {
    setBusy(true);
    try {
      const result = await work();
      if (done) toast.success(done);
      return result;
    } catch (error) {
      toast.error(messageOf(error));
      return undefined;
    } finally {
      setBusy(false);
    }
  };
  return { busy, run };
}

/** One line of an audit grid. */
export interface AuditRow {
  id: string;
  at: string;
  action: string;
  field: string;
  before: string;
  after: string;
  by: string;
}

const AUDIT_COLUMNS: GridColumn<AuditRow>[] = [
  { id: "at", header: "Date", cell: (row) => dateTimeText(row.at), width: 150 },
  { id: "action", header: "Action", width: 140 },
  { id: "field", header: "Field Name" },
  { id: "before", header: "Old Value" },
  { id: "after", header: "New Value" },
  { id: "by", header: "Changed By", width: 160 },
];

/** The old Audit tab: who changed what and when. */
export function AuditGrid({ rows, loading, error, label = "Audit" }: { rows: AuditRow[]; loading?: boolean; error?: unknown; label?: string }) {
  return (
    <DataGrid
      label={label}
      columns={AUDIT_COLUMNS}
      rows={rows}
      rowKey={(row) => row.id}
      loading={loading}
      error={error ? messageOf(error) : undefined}
      emptyText="No Records Found"
      exportName="audit"
    />
  );
}

const DOCUMENT_COLUMNS = (open: (row: StoredDocument) => void): GridColumn<StoredDocument>[] => [
  { id: "title", header: "Document Name" },
  { id: "kind", header: "Document Type", width: 160 },
  {
    id: "received_at",
    header: "Date Created",
    cell: (row) => dateTimeText(row.received_at),
    width: 160,
  },
  {
    id: "download",
    header: "Action",
    sortable: false,
    filter: false,
    width: 70,
    cell: (row) => (
      <button type="button" className="inv-icon-btn" aria-label={`Download ${row.title}`} onClick={() => open(row)}>
        <Download size={16} />
      </button>
    ),
  },
];

/** The old Documents tab: upload a file with its type, then the list of the record's
 *  documents. Uses the documents module; the record type names whose they are. */
export function DocumentsTab({ ownerType, ownerId }: { ownerType: string; ownerId: string }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const client = useQueryClient();
  const { busy, run } = useRunner();
  const [kind, setKind] = useState("");
  const [title, setTitle] = useState("");
  const lists = useQuery({
    queryKey: ["classic-inventory", tenant.id, "document-types"],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        const found = await getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenant.id);
        const list = found.lists.find((row) => row.key === "document_type");
        return (list?.options ?? []).filter((option) => option.active !== false).map((option) => ({ value: option.code, label: option.label }));
      } catch {
        return [];
      }
    },
  });
  const key = ["classic-inventory", tenant.id, "documents", ownerType, ownerId];
  const documents = useQuery({
    queryKey: key,
    retry: false,
    queryFn: () =>
      fetchDocuments(tenant.id, {
        owner_type: ownerType,
        owner_id: ownerId,
        limit: 100,
      }),
  });
  const open = (row: StoredDocument) => void run(async () => saveFile(await downloadDocument(tenant.id, row.id)));
  const upload = (files: File[]) =>
    void run(async () => {
      for (const file of files) {
        await uploadDocument(tenant.id, {
          owner_type: ownerType,
          owner_id: ownerId,
          kind,
          title: title.trim() || file.name,
          content_type: file.type || "application/pdf",
          data: await readBase64(file),
        });
      }
      setTitle("");
      await client.invalidateQueries({ queryKey: key });
    }, "Document uploaded successfully.");
  const canUpload = access.canWrite("documents.change");
  return (
    <div className="inv-page">
      {canUpload ? (
        <Section title="Add Document">
          <div className="cc-form">
            <SelectField label="Document Type" required placeholder="Select" options={lists.data ?? []} value={kind} onChange={(event) => setKind(event.target.value)} />
            <TextField label="Document Name" value={title} onChange={(event) => setTitle(event.target.value)} />
          </div>
          <FileUpload
            accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.txt"
            maxMb={25}
            disabled={busy || !kind}
            onFiles={upload}
            label={kind ? undefined : "Choose the document type first"}
          />
        </Section>
      ) : null}
      <LoadState loading={documents.isPending} error={documents.error} onRetry={() => void documents.refetch()}>
        <DataGrid label="Documents" columns={DOCUMENT_COLUMNS(open)} rows={documents.data?.rows ?? []} rowKey={(row) => row.id} emptyText="No Records Found" />
      </LoadState>
    </div>
  );
}

const MAX_NOTE = 2000;

/** The old Notes tab: the notes on a record, newest first, and a box to add one. Notes are
 *  kept, never changed or removed. */
export function NotesTab({
  label,
  queryKey,
  load,
  add,
  canAdd,
}: {
  label: string;
  queryKey: unknown[];
  load: () => Promise<{ id: string; text: string; at: string; by_user?: string | null }[]>;
  add: (text: string) => Promise<unknown>;
  canAdd: boolean;
}) {
  const client = useQueryClient();
  const { busy, run } = useRunner();
  const [text, setText] = useState("");
  const notes = useQuery({ queryKey, retry: false, queryFn: load });
  const people = useLookups().person;
  const rows = [...(notes.data ?? [])].sort((a, b) => b.at.localeCompare(a.at));
  return (
    <div className="inv-page">
      {canAdd ? (
        <Section title="Add Note">
          <TextArea label="Note" value={text} onChange={(event) => setText(event.target.value)} maxLength={MAX_NOTE} placeholder="Notes" />
          <div className="inv-footer">
            <button
              type="button"
              className="cc-btn inv-green"
              disabled={busy || !text.trim()}
              onClick={() =>
                void run(async () => {
                  await add(text);
                  setText("");
                  await client.invalidateQueries({ queryKey });
                }, "Note added successfully.")
              }
            >
              Save
            </button>
          </div>
        </Section>
      ) : null}
      <DataGrid
        label={label}
        columns={[
          { id: "at", header: "Date", width: 160, cell: (row) => dateTimeText(row.at) },
          { id: "text", header: "Note" },
          { id: "by", header: "Added By", width: 160, value: (row) => people(row.by_user) },
        ]}
        rows={rows}
        rowKey={(row) => row.id}
        loading={notes.isPending}
        error={notes.error ? messageOf(notes.error) : undefined}
        emptyText="No Records Found"
      />
    </div>
  );
}

/** One serial number row of the old Serial Numbers dialog. */
interface SerialRow {
  serial: string;
  asset: string;
}

/** The old "Serial Numbers" dialog: one row per unit with its serial number and, if it has
 *  one, its asset number. */
export function SerialNumbersDialog({
  product,
  quantity,
  value,
  assets = [],
  onSave,
  onClose,
  readOnly,
}: {
  product: string;
  quantity: number;
  value: string[];
  /** The asset numbers, in the order of `value`. */
  assets?: string[];
  onSave: (serials: string[], assets: string[]) => void;
  onClose: () => void;
  readOnly?: boolean;
}) {
  const size = Math.max(quantity, value.length, 1);
  const [rows, setRows] = useState<SerialRow[]>(() =>
    Array.from({ length: size }, (_, index) => ({
      serial: value[index] ?? "",
      asset: assets[index] ?? "",
    })),
  );
  const [error, setError] = useState("");
  const set = (index: number, change: Partial<SerialRow>) => setRows((current) => current.map((row, at) => (at === index ? { ...row, ...change } : row)));
  const save = () => {
    const kept = rows.map((row) => ({ serial: row.serial.trim(), asset: row.asset.trim() })).filter((row) => row.serial);
    const serials = kept.map((row) => row.serial);
    if (new Set(serials).size !== serials.length) {
      setError("Each serial number may be entered once.");
      return;
    }
    if (serials.length !== quantity) {
      setError(`Enter ${quantity} serial number${quantity === 1 ? "" : "s"}, one for each unit.`);
      return;
    }
    const assetNumbers = kept.map((row) => row.asset).filter(Boolean);
    if (new Set(assetNumbers).size !== assetNumbers.length) {
      setError("Each asset number may be entered once.");
      return;
    }
    if (rows.some((row) => row.asset.trim() && !row.serial.trim())) {
      setError("Enter the serial number of each unit given an asset number.");
      return;
    }
    onSave(
      serials,
      kept.map((row) => row.asset),
    );
  };
  return (
    <Dialog
      title="Serial Numbers"
      onClose={onClose}
      width={640}
      actions={
        <>
          {readOnly ? null : (
            <>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setRows(rows.map(() => ({ serial: "", asset: "" })))}>
                Clear Form
              </button>
              <button type="button" className="cc-btn inv-green" onClick={save}>
                Save
              </button>
            </>
          )}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <p>
        <strong>Purchase Qty:</strong> {quantity} &nbsp; <strong>Product:</strong> {product}
      </p>
      <div className="inv-lines">
        <table>
          <thead>
            <tr>
              <th>No.</th>
              <th>Serial Number</th>
              <th>Asset Number</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={index}>
                <td>{index + 1}</td>
                <td>
                  <input aria-label={`Serial Number ${index + 1}`} value={row.serial} disabled={readOnly} onChange={(event) => set(index, { serial: event.target.value })} />
                </td>
                <td>
                  <input aria-label={`Asset Number ${index + 1}`} value={row.asset} maxLength={60} disabled={readOnly} onChange={(event) => set(index, { asset: event.target.value })} />
                </td>
                <td>
                  <button type="button" className="inv-icon-btn inv-danger" aria-label={`Clear serial ${index + 1}`} disabled={readOnly} onClick={() => set(index, { serial: "", asset: "" })}>
                    <Trash2 size={15} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {error ? (
        <p className="cc-field-error" role="alert">
          {error}
        </p>
      ) : null}
    </Dialog>
  );
}

/** A count bucket of the old dashboards. */
export function Bucket({
  label,
  count,
  to,
  tone,
  onOpen,
}: {
  label: string;
  count: number | null | undefined;
  to: string;
  tone: "teal" | "orange" | "blue" | "red";
  onOpen: (to: string) => void;
}) {
  return (
    <a
      className="cc-bucket"
      data-tone={tone}
      href={to}
      onClick={(event) => {
        event.preventDefault();
        onOpen(to);
      }}
    >
      <span className="cc-bucket-label">{label}</span>
      <span className="cc-bucket-count" aria-label={`${label}: ${count ?? "loading"}`}>
        {count === undefined ? "…" : count === null ? "-" : count.toLocaleString()}
      </span>
    </a>
  );
}
