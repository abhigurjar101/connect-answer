import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Info } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchPolicies } from "../../../../features/coverage/api";
import { fetchDocuments, setDocumentActive, sizeText, type StoredDocument } from "../../../../features/documents/api";
import { fetchInsurance, fetchOrders, STATUS_LABEL, type Order } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import {
  Card,
  DataGrid,
  DateField,
  FormGrid,
  LoadState,
  SelectField,
  useClassicAccess,
  useClassicToast,
  useConfirm,
  type GridColumn,
} from "../../../components";
import { mdy, mdyTime } from "../shared/format";
import { useBranches, useLists } from "../shared/lookups";
import "../shared/po.css";
import "./documents.css";
import {
  ChangeDocumentDialog,
  CopyMoveDialog,
  DocumentPreview,
  DocumentTypeWarning,
  MailDialog,
  OWNER_LABEL,
  PatientPicker,
  UploadDocumentDialog,
  useOrderOptions,
  type Owner,
} from "./DocumentDialogs";

/**
 * The old Document Management page: a filter card (Patient, Order Number, Type, Document
 * Types, Insurance, Order Branch, Workflow Status, Order Type, File Format, the date range)
 * with Search and Clear, then the file list (File Name, Patient Name, Order Number,
 * Workflow Status, Insurance, Order Branch, Order Type, Document Type) with its tool row
 * (File Upload, Copy/Move, Change Document Type, Rename, Delete, Mail, Details) and the
 * viewer on the right. Documents belong to a record, so a search starts from a patient. The
 * insurance is the order's primary payer, or the patient's primary policy in force.
 */

export const DOCS_PATH = "/classic/document/documentManagement";

interface Filters {
  patient: Owner | null;
  orderId: string;
  type: string;
  kind: string;
  insurance: string;
  branch: string;
  workflow: string;
  orderType: string;
  format: string;
  from: string;
  to: string;
}

const EMPTY: Filters = { patient: null, orderId: "", type: "", kind: "", insurance: "", branch: "", workflow: "", orderType: "", format: "", from: "", to: "" };

const FORMATS = [
  { value: "application/pdf", label: "PDF" },
  { value: "image/", label: "Image" },
  { value: "text/plain", label: "Text" },
];

export interface DocRow extends StoredDocument {
  patientName: string;
  order: Order | null;
  insurance: string;
}

/** The patient's primary policy in force, by payer name; empty when none can be read. */
async function patientInsurance(tenantId: string, contactId: string): Promise<string> {
  try {
    const policies = (await fetchPolicies(tenantId, { contact_id: contactId, limit: 50 })).rows.filter((policy) => policy.in_force);
    return (policies.find((policy) => policy.level === "P") ?? policies[0])?.payer_name ?? "";
  } catch {
    return "";
  }
}

/** The order's primary payer, as the order chose it; empty when it cannot be read. */
async function orderInsurance(tenantId: string, orderId: string): Promise<string> {
  try {
    const found = await fetchInsurance(tenantId, orderId);
    return found.self_pay ? "Self pay" : (found.policies[0]?.payer_name ?? "");
  } catch {
    return "";
  }
}

async function search(tenantId: string, filters: Filters): Promise<DocRow[]> {
  const patient = filters.patient!;
  const orders = (await fetchOrders(tenantId, { contact_id: patient.id, limit: 200 })).rows;
  const wantedOrders = filters.orderId ? orders.filter((order) => order.id === filters.orderId) : orders;
  const found: DocRow[] = [];
  // Order documents first, so a document both on an order and linked to the patient keeps its order.
  if (filters.type !== "contact") {
    const pages = await Promise.all(
      wantedOrders.map(async (order) => ({
        order,
        page: await fetchDocuments(tenantId, { owner_type: "order", owner_id: order.id, limit: 200 }),
        insurance: await orderInsurance(tenantId, order.id),
      })),
    );
    for (const { order, page, insurance } of pages) found.push(...page.rows.map((document) => ({ ...document, patientName: patient.label, order, insurance })));
  }
  if (!filters.orderId && filters.type !== "order") {
    const own = await fetchDocuments(tenantId, { owner_type: "contact", owner_id: patient.id, limit: 200 });
    const insurance = own.rows.length ? await patientInsurance(tenantId, patient.id) : "";
    found.push(...own.rows.map((document) => ({ ...document, patientName: patient.label, order: null, insurance })));
  }
  const seen = new Set<string>();
  const rows = found.filter((row) => (seen.has(row.id) ? false : (seen.add(row.id), true)));
  return rows.filter((row) => {
    if (filters.kind && row.kind !== filters.kind) return false;
    if (filters.insurance && row.insurance !== filters.insurance) return false;
    if (filters.format && !row.content_type.startsWith(filters.format)) return false;
    if (filters.branch && row.order?.branch_id !== filters.branch) return false;
    if (filters.workflow && row.order?.status !== filters.workflow) return false;
    if (filters.orderType && row.order?.order_type !== filters.orderType) return false;
    const day = row.received_at.slice(0, 10);
    if (filters.from && day < filters.from) return false;
    if (filters.to && day > filters.to) return false;
    return true;
  });
}

export function DocumentManagementPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const client = useQueryClient();
  const access = useClassicAccess();
  const lists = useLists();
  const branches = useBranches();
  const [draft, setDraft] = useState<Filters>(EMPTY);
  const [applied, setApplied] = useState<Filters | null>(null);
  const [why, setWhy] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [viewing, setViewing] = useState<DocRow | null>(null);
  const [dialog, setDialog] = useState<"upload" | "copy" | "type" | "rename" | "warning" | "mail" | null>(null);
  const [warning, setWarning] = useState("");
  const orderOptions = useOrderOptions(draft.patient?.id);
  const policies = useQuery({
    queryKey: ["classic", "po", "policies", tenant.id, draft.patient?.id],
    enabled: Boolean(draft.patient),
    retry: false,
    queryFn: () => fetchPolicies(tenant.id, { contact_id: draft.patient!.id, inactive: true, limit: 50 }),
  });
  const insuranceOptions = [...new Set((policies.data?.rows ?? []).map((policy) => policy.payer_name).filter(Boolean))].map((name) => ({ value: name, label: name }));
  const canChange = access.canWrite("documents.change");

  const results = useQuery({
    queryKey: ["classic", "po", "doc-search", tenant.id, applied],
    enabled: Boolean(applied?.patient),
    retry: false,
    queryFn: () => search(tenant.id, applied!),
  });
  const rows = results.data ?? [];
  const chosen = rows.filter((row) => selected.has(row.id));
  const one = chosen.length === 1 ? chosen[0]! : null;
  const refresh = () => void client.invalidateQueries({ queryKey: ["classic", "po", "doc-search"] });
  const remove = useMutation({
    mutationFn: () => Promise.all(chosen.map((row) => setDocumentActive(tenant.id, row.id, false))),
    onSuccess: () => {
      toast.success("Document deleted successfully.");
      setSelected(new Set());
      setViewing(null);
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });

  const set = <K extends keyof Filters>(key: K, value: Filters[K]) => setDraft((current) => ({ ...current, [key]: value }));
  const warn = (message: string) => {
    setWarning(message);
    setDialog("warning");
  };
  const needsOne = (action: "type" | "rename") => {
    if (!one) warn("Please select one document.");
    else setDialog(action);
  };

  const orderTypes = [...new Set(rows.map((row) => row.order?.order_type).filter(Boolean))] as string[];
  const columns: GridColumn<DocRow>[] = [
    {
      id: "select",
      header: "",
      width: 36,
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <input
          type="checkbox"
          aria-label={`Select ${row.title}`}
          checked={selected.has(row.id)}
          onClick={(event) => event.stopPropagation()}
          onChange={(event) =>
            setSelected((current) => {
              const next = new Set(current);
              if (event.target.checked) next.add(row.id);
              else next.delete(row.id);
              return next;
            })
          }
        />
      ),
    },
    { id: "name", header: "File Name", value: (row) => row.title || lists.labelOf("document_type", row.kind) },
    { id: "patientName", header: "Patient Name" },
    { id: "orderNumber", header: "Order Number", value: (row) => row.order?.number ?? "" },
    { id: "workFlowDsc", header: "Workflow Status", value: (row) => (row.order ? (STATUS_LABEL[row.order.status] ?? row.order.status) : "") },
    { id: "insuranceName", header: "Insurance", value: (row) => row.insurance },
    { id: "branchName", header: "Order Branch", value: (row) => branches.nameOf(row.order?.branch_id) },
    { id: "orderTypeDsc", header: "Order Type", value: (row) => row.order?.order_type ?? "" },
    { id: "documentDescription", header: "Document Type", value: (row) => lists.labelOf("document_type", row.kind) },
    { id: "owner", header: "Type", value: (row) => OWNER_LABEL[row.owner_type] ?? row.owner_type, hidden: true },
    { id: "received_at", header: "Received On", value: (row) => mdyTime(row.received_at) },
    { id: "size", header: "Size", value: (row) => sizeText(row.size_bytes), align: "right", hidden: true },
  ];

  const criteria = ["Select a patient to search documents.", "Order Number narrows the search to one order of the patient.", "From Date must be on or before To Date."];
  const invalidDates = Boolean(draft.from && draft.to && draft.from > draft.to);

  return (
    <div>
      <form
        className="po-filters"
        aria-label="Document filters"
        onSubmit={(event) => {
          event.preventDefault();
          if (!draft.patient || invalidDates) {
            setWhy(true);
            return;
          }
          setSelected(new Set());
          setViewing(null);
          setApplied({ ...draft });
        }}
      >
        <FormGrid>
          <PatientPicker
            value={draft.patient}
            onChange={(patient) => setDraft((current) => ({ ...current, patient, orderId: "" }))}
          />
          <SelectField label="Order Number" placeholder="Select" disabled={!draft.patient} options={orderOptions} value={draft.orderId} onChange={(event) => set("orderId", event.target.value)} />
          <SelectField
            label="Type"
            placeholder="Select"
            options={[
              { value: "contact", label: OWNER_LABEL.contact! },
              { value: "order", label: OWNER_LABEL.order! },
            ]}
            value={draft.type}
            onChange={(event) => set("type", event.target.value)}
          />
          <SelectField label="Document Types" placeholder="Select" options={lists.optionsOf("document_type")} value={draft.kind} onChange={(event) => set("kind", event.target.value)} />
          <SelectField label="Insurance" placeholder="Select" disabled={!draft.patient} options={insuranceOptions} value={draft.insurance} onChange={(event) => set("insurance", event.target.value)} />
          <SelectField label="Order Branch" placeholder="Select" options={branches.options} value={draft.branch} onChange={(event) => set("branch", event.target.value)} />
          <SelectField
            label="Workflow Status"
            placeholder="Select"
            options={Object.entries(STATUS_LABEL).map(([value, label]) => ({ value, label }))}
            value={draft.workflow}
            onChange={(event) => set("workflow", event.target.value)}
          />
          <SelectField label="Order Type" placeholder="Select" options={orderTypes.map((value) => ({ value, label: value }))} value={draft.orderType} onChange={(event) => set("orderType", event.target.value)} />
          <SelectField label="File Format" placeholder="Select" options={FORMATS} value={draft.format} onChange={(event) => set("format", event.target.value)} />
          <DateField label="From Date" value={draft.from} onChange={(event) => set("from", event.target.value)} />
          <DateField label="To Date" value={draft.to} error={invalidDates ? "To Date must be on or after From Date." : undefined} onChange={(event) => set("to", event.target.value)} />
        </FormGrid>
        <div className="po-actions">
          <button type="submit" className="cc-btn cc-btn-accent">
            Search
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setDraft(EMPTY);
              setApplied(null);
              setSelected(new Set());
              setViewing(null);
            }}
          >
            Clear
          </button>
          <button type="button" className="cc-icon-button" aria-label="Why I can not Search?" title="Why I can not Search?" aria-expanded={why} onClick={() => setWhy(!why)}>
            <Info size={18} aria-hidden />
          </button>
        </div>
        {why ? (
          <div className="cc-alert" data-tone="info" role="note">
            <strong>Why I can not Search?</strong>
            <ul>
              {criteria.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}
      </form>

      {applied ? (
        <Card>
          <div className={viewing ? "po-split po-doc-split" : "po-split po-split-closed"}>
            <div>
              <div className="po-toolbar" role="toolbar" aria-label="File tools">
                {canChange ? (
                  <>
                    <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setDialog("upload")}>
                      File Upload
                    </button>
                    <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => (chosen.length ? setDialog("copy") : warn("Please select at least one document."))}>
                      Copy/Move
                    </button>
                    <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => needsOne("type")}>
                      Change Document Type
                    </button>
                    <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => needsOne("rename")}>
                      Rename
                    </button>
                    <button
                      type="button"
                      className="cc-btn cc-btn-stroked po-small"
                      onClick={() =>
                        void (async () => {
                          if (!chosen.length) warn("Please select at least one document.");
                          else if (await confirm({ message: `Delete ${chosen.length} document(s)? They can be brought back by an administrator.`, danger: true })) remove.mutate();
                        })()
                      }
                    >
                      Delete
                    </button>
                  </>
                ) : null}
                <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => (chosen.length ? setDialog("mail") : warn("Please select at least one document."))}>
                  Mail
                </button>
                <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => (one ? void navigate(`${DOCS_PATH}/${one.id}`) : warn("Please select one document."))}>
                  Details
                </button>
              </div>
              <LoadState loading={results.isPending} error={results.error} onRetry={() => void results.refetch()}>
                <DataGrid
                  label="Documents"
                  columns={columns}
                  rows={rows}
                  rowKey={(row) => row.id}
                  storageKey="classic.po.documentManagement"
                  exportName="Document Management"
                  emptyText="No documents found."
                  onRowClick={setViewing}
                />
              </LoadState>
            </div>
            {viewing ? (
              <div>
                <p className="po-section-title">
                  {viewing.title} <span className="cc-field-hint">{mdy(viewing.received_at)}</span>
                </p>
                <DocumentPreview key={viewing.id} document={viewing} onClose={() => setViewing(null)} />
              </div>
            ) : null}
          </div>
        </Card>
      ) : (
        <Card>
          <p className="cc-loading">Search documents by patient to see them here.</p>
        </Card>
      )}

      {dialog === "upload" && applied?.patient ? (
        <UploadDocumentDialog
          patient={applied.patient}
          order={applied.orderId ? { type: "order", id: applied.orderId, label: rows.find((row) => row.order?.id === applied.orderId)?.order?.number ?? "Order" } : null}
          onClose={() => setDialog(null)}
          onDone={refresh}
        />
      ) : null}
      {dialog === "copy" ? <CopyMoveDialog documents={chosen} onClose={() => setDialog(null)} onDone={refresh} /> : null}
      {dialog === "mail" ? <MailDialog documents={chosen} onClose={() => setDialog(null)} /> : null}
      {(dialog === "type" || dialog === "rename") && one ? <ChangeDocumentDialog document={one} mode={dialog} onClose={() => setDialog(null)} onDone={refresh} /> : null}
      {dialog === "warning" ? <DocumentTypeWarning message={warning} onClose={() => setDialog(null)} /> : null}
    </div>
  );
}
