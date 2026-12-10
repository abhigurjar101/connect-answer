import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../../app/WorkspaceContext";
import type { Contact } from "../../../../../features/contacts/api";
import { fetchAuthorizations } from "../../../../../features/coverage/api";
import {
  downloadDocument,
  fetchDocuments,
  linkDocument,
  saveDocument,
  saveFile,
  setDocumentActive,
  sizeText,
  UPLOAD_LIMIT,
  uploadDocument,
  type StoredDocument,
} from "../../../../../features/documents/api";
import { fetchOrders, fetchPapers, receivePaper } from "../../../../../features/orders/api";
import { messageOf } from "../../../../../lib/api";
import {
  Checkbox,
  DataGrid,
  Dialog,
  FileUpload,
  FormGrid,
  LoadState,
  SelectField,
  TextField,
  useClassicAccess,
  useClassicToast,
  useConfirm,
  type GridColumn,
  type Option,
} from "../../../../components";
import { mdy, mdyTime } from "../../shared/format";
import { useLists, usePeople } from "../../shared/lookups";
import { useDoctors } from "../extras";
import { base64Of, isPdf, isPicture, prepareFile } from "./fileConvert";

/**
 * The old Documents tab: the upload card (Type, Order, then Browse / Upload / Clear with the
 * chosen files listed) and the list of the patient's and the patient's orders' documents,
 * with the Order column. Rows open the document; Rename and Inactivate are on each row.
 * With an order chosen, the upload can be received as one of its CMNs or filed on one of
 * its prior authorizations (PAR); it can also be linked to the ordering doctor and the
 * technician. "Save As PDF" and "Compress" convert pictures in the browser before sending.
 */

export interface UploadTargets {
  orderId: string;
  cmnId: string;
  parId: string;
  doctorId: string;
  technicianId: string;
}

/** What is done with an uploaded document beyond keeping it: each a call to make. */
export function followUps(documentId: string, targets: UploadTargets): { what: string; owner_type?: string; owner_id?: string; paper_id?: string }[] {
  const steps: { what: string; owner_type?: string; owner_id?: string; paper_id?: string }[] = [];
  if (targets.orderId && targets.cmnId) steps.push({ what: "cmn", paper_id: targets.cmnId });
  if (targets.parId) steps.push({ what: "link", owner_type: "authorization", owner_id: targets.parId });
  if (targets.doctorId) steps.push({ what: "link", owner_type: "doctor", owner_id: targets.doctorId });
  if (targets.technicianId) steps.push({ what: "link", owner_type: "user", owner_id: targets.technicianId });
  return documentId ? steps : [];
}

const DOCUMENT_TYPES: Option[] = [
  { value: "DI", label: "Demographic Information" },
  { value: "IC", label: "Insurance Card" },
  { value: "CN", label: "Chart Notes" },
  { value: "CMN", label: "Completed CMN" },
  { value: "IPR", label: "Authorization document" },
  { value: "DT", label: "Delivery Ticket" },
  { value: "OT", label: "Other" },
];

export interface PatientDocument {
  document: StoredDocument;
  orderNumber: string;
}

function RenameDialog({ document, onClose, onSaved }: { document: StoredDocument; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [title, setTitle] = useState(document.title);
  const save = useMutation({
    mutationFn: () => saveDocument(tenant.id, document.id, document.kind, title.trim()),
    onSuccess: () => {
      toast.success("Document renamed successfully.");
      onSaved();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Rename"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!title.trim() || save.isPending} onClick={() => save.mutate()}>
            Save
          </button>
        </>
      }
    >
      <TextField label="File Name" required value={title} onChange={(event) => setTitle(event.target.value)} />
    </Dialog>
  );
}

export function DocumentsTab({ contact }: { contact: Contact }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const client = useQueryClient();
  const lists = useLists();
  const people = usePeople();
  const [kind, setKind] = useState("");
  const [owner, setOwner] = useState("");
  const [cmn, setCmn] = useState("");
  const [par, setPar] = useState("");
  const [doctor, setDoctor] = useState("");
  const [technician, setTechnician] = useState("");
  const [asPdf, setAsPdf] = useState<number[]>([]);
  const [compress, setCompress] = useState<number[]>([]);
  const doctors = useDoctors();
  const [files, setFiles] = useState<File[]>([]);
  const [uploadKey, setUploadKey] = useState(0);
  const [showInactive, setShowInactive] = useState(false);
  const [renaming, setRenaming] = useState<StoredDocument | null>(null);
  const types = lists.optionsOf("document_type").length ? lists.optionsOf("document_type") : DOCUMENT_TYPES;
  const typeLabel = (code: string) => types.find((option) => option.value === code)?.label ?? code;

  const orders = useQuery({
    queryKey: ["classic", "po", "patient-orders", tenant.id, contact.id, "docs"],
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { contact_id: contact.id, limit: 50 }),
  });
  const docsKey = ["classic", "po", "patient-docs", tenant.id, contact.id, showInactive, orders.data?.rows.map((order) => order.id).join(",")];
  const documents = useQuery({
    queryKey: docsKey,
    enabled: !orders.isPending,
    retry: false,
    queryFn: async (): Promise<PatientDocument[]> => {
      const owners = [{ type: "contact", id: contact.id, number: "" }, ...(orders.data?.rows ?? []).map((order) => ({ type: "order", id: order.id, number: order.number }))];
      const pages = await Promise.all(
        owners.map((item) =>
          fetchDocuments(tenant.id, { owner_type: item.type, owner_id: item.id, inactive: showInactive, limit: 200 })
            .then((page) => page.rows.map((document) => ({ document, orderNumber: item.number })))
            .catch(() => []),
        ),
      );
      return pages.flat().sort((a, b) => b.document.received_at.localeCompare(a.document.received_at));
    },
  });
  const refresh = () => void client.invalidateQueries({ queryKey: ["classic", "po", "patient-docs"] });
  const papers = useQuery({
    queryKey: ["classic", "po", "order-papers", tenant.id, owner],
    enabled: Boolean(owner),
    retry: false,
    queryFn: () => fetchPapers(tenant.id, owner),
  });
  const authorizations = useQuery({
    queryKey: ["classic", "po", "order-auths", tenant.id, owner],
    enabled: Boolean(owner),
    retry: false,
    queryFn: () => fetchAuthorizations(tenant.id, { order_id: owner, limit: 50 }),
  });
  const cmnOptions: Option[] = (papers.data ?? [])
    .filter((paper) => paper.kind.toUpperCase() === "CMN")
    .map((paper) => ({ value: paper.id, label: `CMN ${paper.state.replace(/_/g, " ")}${paper.requested_at ? ` ${mdy(paper.requested_at)}` : ""}` }));
  const parOptions: Option[] = (authorizations.data?.rows ?? []).map((auth) => ({
    value: auth.id,
    label: [auth.number || auth.reference || "Authorization", auth.payer_name, auth.status.replace(/_/g, " ")].filter(Boolean).join(" - "),
  }));
  const toggle = (list: number[], index: number, on: boolean) => (on ? [...list, index] : list.filter((at) => at !== index));
  const dropFile = (index: number) => {
    const shift = (list: number[]) => list.filter((at) => at !== index).map((at) => (at > index ? at - 1 : at));
    setFiles(files.filter((_, at) => at !== index));
    setAsPdf(shift(asPdf));
    setCompress(shift(compress));
  };

  const upload = useMutation({
    mutationFn: async () => {
      const order = orders.data?.rows.find((item) => item.id === owner);
      const targets: UploadTargets = { orderId: order?.id ?? "", cmnId: cmn, parId: par, doctorId: doctor, technicianId: technician };
      const failed: string[] = [];
      for (const [index, file] of files.entries()) {
        const prepared = await prepareFile(file, { pdf: asPdf.includes(index), compress: compress.includes(index) });
        const stored = await uploadDocument(tenant.id, {
          owner_type: order ? "order" : "contact",
          owner_id: order ? order.id : contact.id,
          kind,
          title: prepared.name,
          content_type: prepared.type,
          data: base64Of(prepared.bytes),
        });
        for (const step of followUps(stored.id, targets)) {
          try {
            if (step.what === "cmn") await receivePaper(tenant.id, targets.orderId, step.paper_id!, stored.id);
            else await linkDocument(tenant.id, stored.id, step.owner_type!, step.owner_id!);
          } catch (caught) {
            failed.push(`${file.name}: ${messageOf(caught)}`);
          }
        }
      }
      return failed;
    },
    onSuccess: (failed) => {
      toast.success("Document uploaded successfully.");
      if (failed.length) toast.error(failed.join(" "));
      setFiles([]);
      setAsPdf([]);
      setCompress([]);
      setCmn("");
      setPar("");
      setUploadKey((value) => value + 1);
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const act = useMutation({
    mutationFn: async ({ document, what }: { document: StoredDocument; what: "download" | "active" }) => {
      if (what === "download") saveFile(await downloadDocument(tenant.id, document.id));
      else await setDocumentActive(tenant.id, document.id, !document.active);
      return what;
    },
    onSuccess: (what) => {
      if (what === "active") {
        toast.success("Document saved successfully.");
        refresh();
      }
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });

  const canChange = access.canWrite("documents.change");
  const columns: GridColumn<PatientDocument>[] = [
    { id: "kind", header: "Document type", value: (row) => typeLabel(row.document.kind) },
    { id: "title", header: "File Name", value: (row) => row.document.title, cell: (row) => <Link to={`/classic/document/documentManagement/${row.document.id}`}>{row.document.title || typeLabel(row.document.kind)}</Link> },
    { id: "order", header: "Order", value: (row) => row.orderNumber },
    { id: "received_at", header: "Received On", value: (row) => row.document.received_at, cell: (row) => mdyTime(row.document.received_at) },
    { id: "pages", header: "Pages", value: (row) => row.document.page_count, align: "right" },
    { id: "size", header: "Size", value: (row) => sizeText(row.document.size_bytes) },
    { id: "version", header: "Version", value: (row) => row.document.version, hidden: true },
    { id: "created_by", header: "Uploaded By", value: (row) => people.nameOf(row.document.created_by) || row.document.source },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <span style={{ display: "inline-flex", gap: 4 }}>
          <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => act.mutate({ document: row.document, what: "download" })}>
            Download
          </button>
          {canChange ? (
            <>
              <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setRenaming(row.document)}>
                Rename
              </button>
              <button
                type="button"
                className="cc-btn cc-btn-stroked po-small"
                onClick={() => {
                  void confirm({ message: row.document.active ? "Inactivate this document?" : "Activate this document?", danger: row.document.active }).then((yes) => {
                    if (yes) act.mutate({ document: row.document, what: "active" });
                  });
                }}
              >
                {row.document.active ? "Inactivate" : "Activate"}
              </button>
            </>
          ) : null}
        </span>
      ),
    },
  ];

  return (
    <div>
      {canChange && contact.active ? (
        <section className="pt-section" aria-label="Upload Documents">
          <FormGrid>
            <SelectField label="Type" required placeholder="Select" options={types} value={kind} onChange={(event) => setKind(event.target.value)} />
            <SelectField
              label="Order"
              placeholder="Patient (no order)"
              options={(orders.data?.rows ?? []).map((order) => ({ value: order.id, label: `${order.number} ${order.order_type}` }))}
              value={owner}
              onChange={(event) => {
                setOwner(event.target.value);
                setCmn("");
                setPar("");
              }}
            />
            <SelectField label="CMN" placeholder={owner ? "Select" : "Choose an order first"} disabled={!owner} options={cmnOptions} value={cmn} onChange={(event) => setCmn(event.target.value)} />
            <SelectField label="PAR" placeholder={owner ? "Select" : "Choose an order first"} disabled={!owner} options={parOptions} value={par} onChange={(event) => setPar(event.target.value)} />
            <SelectField label="Ordering Doctor" placeholder="Select" options={doctors.options} value={doctor} onChange={(event) => setDoctor(event.target.value)} />
            <SelectField label="Technician" placeholder="Select" options={people.options} value={technician} onChange={(event) => setTechnician(event.target.value)} />
          </FormGrid>
          <FileUpload key={uploadKey} accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.txt" maxMb={UPLOAD_LIMIT / 1024 / 1024} label="Browse" onFiles={(chosen) => setFiles((current) => [...current, ...chosen])} />
          {files.length ? (
            <table className="pt-table" aria-label="Files to upload">
              <thead>
                <tr>
                  <th> No. </th>
                  <th>File</th>
                  <th> Save As PDF </th>
                  <th> Compress </th>
                  <th> Action </th>
                </tr>
              </thead>
              <tbody>
                {files.map((file, index) => (
                  <tr key={`${file.name}-${index}`}>
                    <td>{index + 1}</td>
                    <td>{file.name}</td>
                    <td>
                      <Checkbox
                        label=""
                        aria-label={`Save ${file.name} as PDF`}
                        disabled={!isPicture(file)}
                        checked={isPdf(file) || asPdf.includes(index)}
                        onChange={(event) => setAsPdf(toggle(asPdf, index, event.target.checked))}
                      />
                    </td>
                    <td>
                      <Checkbox
                        label=""
                        aria-label={`Compress ${file.name}`}
                        disabled={!isPicture(file)}
                        checked={compress.includes(index)}
                        onChange={(event) => setCompress(toggle(compress, index, event.target.checked))}
                      />
                    </td>
                    <td>
                      <button type="button" className="cc-icon-button" title="Delete" aria-label={`Delete ${file.name}`} onClick={() => dropFile(index)}>
                        <Trash2 size={14} aria-hidden />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          <div className="po-actions">
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              onClick={() => {
                setFiles([]);
                setAsPdf([]);
                setCompress([]);
                setKind("");
                setOwner("");
                setCmn("");
                setPar("");
                setDoctor("");
                setTechnician("");
                setUploadKey((value) => value + 1);
              }}
            >
              Clear
            </button>
            <button
              type="button"
              className="cc-btn"
              disabled={upload.isPending || files.length === 0}
              onClick={() => {
                if (!kind) {
                  toast.error("Type is required.");
                  return;
                }
                upload.mutate();
              }}
            >
              Upload
            </button>
          </div>
        </section>
      ) : null}
      <div className="po-toolbar">
        <Checkbox label="Show Inactive" checked={showInactive} onChange={(event) => setShowInactive(event.target.checked)} />
      </div>
      <LoadState loading={documents.isPending} error={documents.error} onRetry={() => void documents.refetch()}>
        <DataGrid label="Documents" columns={columns} rows={documents.data ?? []} rowKey={(row) => row.document.id} storageKey="classic.patient.documents" />
      </LoadState>
      {renaming ? <RenameDialog document={renaming} onClose={() => setRenaming(null)} onSaved={refresh} /> : null}
    </div>
  );
}
