import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, RotateCw, Trash2, Undo2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  classifyPage,
  deleteFaxPage,
  fetchDocumentKinds,
  fetchFaxPage,
  fetchFaxPages,
  fetchFaxVersions,
  fetchInbox,
  mergeFax,
  rejectFax,
  restoreFax,
  rotateFaxPage,
  splitFax,
  triageFax,
  undoFaxEdit,
  type CaseCard,
  type Fax,
} from "../../../../features/intake/api";
import { messageOf } from "../../../../lib/api";
import {
  Card,
  DataGrid,
  Dialog,
  LoadState,
  SelectField,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicHeader,
  useClassicToast,
  useConfirm,
  type GridColumn,
} from "../../../components";
import { mdyTime } from "../shared/format";
import { useLists, usePeople } from "../shared/lookups";
import "../shared/po.css";
import "./fax.css";
import { FaxErrorList } from "./FaxErrorDialog";
import { FAX_PATH, faxNumber, LABEL, pngSource, SOURCE_LABEL, useWorkers } from "./faxShared";
import { TrainDialog } from "./TrainDialog";

/**
 * The old "Process Document" view of one incoming fax: page thumbnails on the left, the
 * page in the middle with its page tools, and on the right the document's details and the
 * summary of the patients and orders made from it (the old fax-process summary). A rejected
 * document offers "Mark as New". "Train Module" teaches the reader from people's
 * corrections (Intake's learned hints).
 */

function RejectDialog({ fax, onClose, onDone }: { fax: Fax; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = useLists();
  const [reason, setReason] = useState("");
  const [comment, setComment] = useState("");
  const [error, setError] = useState("");
  const reject = useMutation({
    mutationFn: () => rejectFax(tenant.id, fax.id, reason, comment.trim()),
    onSuccess: () => {
      toast.success("Document rejected.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Reject Document"
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn cc-btn-warn"
            disabled={reject.isPending}
            onClick={() => {
              if (!reason) setError("Reason is required.");
              else reject.mutate();
            }}
          >
            Reject
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <SelectField
        label="Reason"
        required
        placeholder="Select"
        options={lists.optionsOf("fax_reject_reason")}
        value={reason}
        error={error}
        onChange={(event) => {
          setReason(event.target.value);
          setError("");
        }}
      />
      <TextArea label="Comments" rows={3} value={comment} onChange={(event) => setComment(event.target.value)} />
    </Dialog>
  );
}

function MergeDialog({ fax, onClose, onDone }: { fax: Fax; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [other, setOther] = useState("");
  const others = useQuery({
    queryKey: ["classic", "po", "inbox", tenant.id, "new", "merge"],
    retry: false,
    queryFn: () => fetchInbox(tenant.id, { status: "new" }),
  });
  const merge = useMutation({
    mutationFn: () => mergeFax(tenant.id, fax.id, other),
    onSuccess: () => {
      toast.success("Documents merged.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const options = (others.data?.faxes ?? []).filter((item) => item.id !== fax.id).map((item) => ({ value: item.id, label: `${faxNumber(item)} - ${item.sender} (${mdyTime(item.received_at)})` }));
  return (
    <Dialog
      title="Merge Document"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!other || merge.isPending} onClick={() => merge.mutate()}>
            Merge
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <p>The chosen document&apos;s pages are added after this document&apos;s pages.</p>
      <SelectField label={LABEL.FAX_ID} placeholder="Select" options={options} value={other} onChange={(event) => setOther(event.target.value)} />
    </Dialog>
  );
}

function DocumentDetails({ fax, canChange, onSaved }: { fax: Fax; canChange: boolean; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = useLists();
  const workers = useWorkers();
  const [priority, setPriority] = useState(fax.priority);
  const [assigned, setAssigned] = useState(fax.assigned_to ?? "");
  const [tag, setTag] = useState(fax.tag);
  const [comment, setComment] = useState(fax.comment);
  const save = useMutation({
    mutationFn: () => triageFax(tenant.id, fax.id, { priority, tag, comment: comment.trim(), assigned_to: assigned || null }),
    onSuccess: () => {
      toast.success("Record updated successfully.");
      onSaved();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Card title="Document Details">
      <dl className="po-facts" style={{ flexDirection: "column", marginBottom: 8 }}>
        <div>
          <dt>{LABEL.FAX_ID}</dt>
          <dd>{faxNumber(fax)}</dd>
        </div>
        <div>
          <dt>{LABEL.FAX_FROM}</dt>
          <dd>{fax.sender}</dd>
        </div>
        <div>
          <dt>Received On</dt>
          <dd>{mdyTime(fax.received_at)}</dd>
        </div>
        <div>
          <dt>Source</dt>
          <dd>{SOURCE_LABEL[fax.source] ?? fax.source}</dd>
        </div>
        {fax.kind_label ? (
          <div>
            <dt>Document Kind</dt>
            <dd>{fax.kind_label}</dd>
          </div>
        ) : null}
        {fax.queue_name ? (
          <div>
            <dt>Queue</dt>
            <dd>{fax.queue_name}</dd>
          </div>
        ) : null}
        {fax.subject ? (
          <div>
            <dt>Subject</dt>
            <dd>{fax.subject}</dd>
          </div>
        ) : null}
      </dl>
      <SelectField label="Priority" placeholder="Select" disabled={!canChange} options={lists.optionsOf("fax_priority")} value={priority} onChange={(event) => setPriority(event.target.value)} />
      <SelectField label="Assigned To" placeholder="Select" disabled={!canChange} options={workers.options} value={assigned} onChange={(event) => setAssigned(event.target.value)} />
      <SelectField label="Tag" placeholder="Select" disabled={!canChange} options={lists.optionsOf("fax_tag")} value={tag} onChange={(event) => setTag(event.target.value)} />
      <TextField label="Comments" maxLength={200} disabled={!canChange} value={comment} onChange={(event) => setComment(event.target.value)} />
      {canChange ? (
        <div className="po-actions">
          <button type="button" className="cc-btn cc-btn-accent" disabled={save.isPending} onClick={() => save.mutate()}>
            Save
          </button>
        </div>
      ) : null}
    </Card>
  );
}

/** The old fax-process summary: the orders made from this document and their state. */
function Summary({ fax, page, canChange, onChanged }: { fax: Fax; page: number; canChange: boolean; onChanged: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const kinds = useQuery({
    queryKey: ["classic", "po", "document-kinds", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchDocumentKinds(tenant.id),
  });
  const [caseId, setCaseId] = useState(fax.cases[0]?.id ?? "");
  const [kind, setKind] = useState("");
  const classify = useMutation({
    mutationFn: () => classifyPage(tenant.id, caseId, page, kind),
    onSuccess: () => {
      toast.success(`Page ${page} saved.`);
      onChanged();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const columns: GridColumn<CaseCard>[] = [
    { id: "number", header: "Order No", cell: (card) => <Link to={`/app/intake/cases/${card.id}`}>{card.number}</Link>, value: (card) => card.number },
    { id: "patient", header: "Patient Name" },
    { id: "stage_label", header: "Order Status" },
    { id: "reason_label", header: "Waiting On", value: (card) => card.reason_label || card.waiting_for },
  ];
  const kindOptions = Object.entries(kinds.data ?? {}).map(([value, label]) => ({ value, label }));
  return (
    <Card title="Summary">
      {fax.cases.length === 0 ? (
        <p className="cc-loading">No patient or order has been made from this document yet.</p>
      ) : (
        <>
          <DataGrid label="Orders from this document" columns={columns} rows={fax.cases} rowKey={(card) => card.id} defaultPageSize={10} />
          {canChange ? (
            <div className="po-classify">
              <p className="po-section-title">Page {page} Document Type</p>
              {fax.cases.length > 1 ? (
                <SelectField
                  label="Order No"
                  options={fax.cases.map((card) => ({ value: card.id, label: card.number }))}
                  value={caseId}
                  onChange={(event) => setCaseId(event.target.value)}
                />
              ) : null}
              <SelectField label="Document Type" placeholder="Select" options={kindOptions} value={kind} onChange={(event) => setKind(event.target.value)} />
              <div className="po-actions">
                <button type="button" className="cc-btn cc-btn-accent" disabled={!kind || !caseId || classify.isPending} onClick={() => classify.mutate()}>
                  Save
                </button>
              </div>
            </div>
          ) : null}
        </>
      )}
    </Card>
  );
}

export function FaxProcessPage() {
  const { faxId = "" } = useParams();
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const navigate = useNavigate();
  const client = useQueryClient();
  const access = useClassicAccess();
  const people = usePeople();
  const canChange = access.canWrite("intake.orders");
  const [page, setPage] = useState(1);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [dialog, setDialog] = useState<"reject" | "merge" | "train" | null>(null);

  const versions = useQuery({
    queryKey: ["classic", "po", "fax", tenant.id, faxId],
    retry: false,
    queryFn: () => fetchFaxVersions(tenant.id, faxId),
  });
  const fax = versions.data?.fax;
  const version = fax?.version ?? 0;
  const thumbs = useQuery({
    queryKey: ["classic", "po", "fax-thumbs", tenant.id, faxId, version],
    enabled: Boolean(fax),
    retry: false,
    queryFn: () => fetchFaxPages(tenant.id, faxId, 160),
  });
  const big = useQuery({
    queryKey: ["classic", "po", "fax-page", tenant.id, faxId, version, page],
    enabled: Boolean(fax),
    retry: false,
    queryFn: () => fetchFaxPage(tenant.id, faxId, page, 1000),
  });
  const pageCount = fax?.page_count ?? 0;
  useEffect(() => {
    if (pageCount && page > pageCount) setPage(pageCount);
  }, [page, pageCount]);

  const refresh = () => {
    void client.invalidateQueries({ queryKey: ["classic", "po", "fax", tenant.id, faxId] });
    void client.invalidateQueries({ queryKey: ["classic", "po", "inbox"] });
  };
  const tool = useMutation({
    mutationFn: (what: { name: string; run: () => Promise<unknown> }) => what.run(),
    onSuccess: (_found, what) => {
      toast.success(what.name);
      setPicked(new Set());
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });

  const header = useMemo(
    () => ({
      title: fax ? `${fax.status === "processed" ? LABEL.VIEW_FAX : LABEL.PROCESS_FAX} - ${faxNumber(fax)}` : LABEL.PROCESS_FAX,
      actions: (
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(FAX_PATH)}>
          Back
        </button>
      ),
    }),
    [fax, navigate],
  );
  useClassicHeader(header);

  const rejected = fax?.state === "rejected" || fax?.status === "rejected";
  const editable = canChange && !rejected && fax?.state !== "merged";

  return (
    <LoadState loading={versions.isPending} error={versions.error} onRetry={() => void versions.refetch()}>
      {fax ? (
        <div className="po-fax-process">
          <aside className="po-fax-thumbs" aria-label="Pages">
            {(thumbs.data ?? []).map((thumb) => (
              <div key={thumb.number} className="po-fax-thumb" data-current={thumb.number === page || undefined}>
                <button type="button" aria-label={`Page ${thumb.number}`} onClick={() => setPage(thumb.number)}>
                  <img src={pngSource(thumb.image)} alt="" />
                </button>
                <label>
                  <input
                    type="checkbox"
                    aria-label={`Pick page ${thumb.number}`}
                    checked={picked.has(thumb.number)}
                    onChange={(event) =>
                      setPicked((current) => {
                        const next = new Set(current);
                        if (event.target.checked) next.add(thumb.number);
                        else next.delete(thumb.number);
                        return next;
                      })
                    }
                  />
                  {thumb.number}
                </label>
              </div>
            ))}
            {thumbs.isPending ? <p className="cc-loading">Loading…</p> : null}
          </aside>
          <section className="po-fax-viewer" aria-label="Document">
            <div className="po-toolbar">
              <button type="button" className="cc-btn cc-btn-stroked po-small" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                Previous
              </button>
              <span>
                Page {page} of {pageCount}
              </span>
              <button type="button" className="cc-btn cc-btn-stroked po-small" disabled={page >= pageCount} onClick={() => setPage(page + 1)}>
                Next
              </button>
              <span className="po-space" />
              {editable ? (
                <>
                  <button type="button" className="cc-icon-button" title="Rotate left" aria-label="Rotate left" onClick={() => tool.mutate({ name: "Page rotated.", run: () => rotateFaxPage(tenant.id, faxId, page, 270) })}>
                    <RotateCcw size={16} aria-hidden />
                  </button>
                  <button type="button" className="cc-icon-button" title="Rotate right" aria-label="Rotate right" onClick={() => tool.mutate({ name: "Page rotated.", run: () => rotateFaxPage(tenant.id, faxId, page, 90) })}>
                    <RotateCw size={16} aria-hidden />
                  </button>
                  <button
                    type="button"
                    className="cc-icon-button"
                    title="Delete page"
                    aria-label="Delete page"
                    disabled={pageCount <= 1}
                    onClick={() =>
                      void (async () => {
                        if (await confirm({ message: `Delete page ${page}? The original is kept.`, danger: true })) {
                          tool.mutate({ name: "Page deleted.", run: () => deleteFaxPage(tenant.id, faxId, page) });
                        }
                      })()
                    }
                  >
                    <Trash2 size={16} aria-hidden />
                  </button>
                  <button
                    type="button"
                    className="cc-icon-button"
                    title="Undo"
                    aria-label="Undo"
                    disabled={!versions.data?.can_undo}
                    onClick={() => tool.mutate({ name: "Last change undone.", run: () => undoFaxEdit(tenant.id, faxId) })}
                  >
                    <Undo2 size={16} aria-hidden />
                  </button>
                  <button
                    type="button"
                    className="cc-btn cc-btn-stroked po-small"
                    disabled={picked.size === 0 || picked.size >= pageCount}
                    onClick={() => tool.mutate({ name: "Pages split into a new document.", run: () => splitFax(tenant.id, faxId, [...picked].sort((a, b) => a - b)) })}
                  >
                    Split Selected Pages
                  </button>
                  <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setDialog("merge")}>
                    Merge
                  </button>
                </>
              ) : null}
            </div>
            <div className="po-fax-page">
              {big.data ? <img src={pngSource(big.data.image)} alt={`Page ${page}`} /> : <p className="cc-loading">{big.isPending ? "Loading…" : messageOf(big.error)}</p>}
            </div>
          </section>
          <aside className="po-fax-side">
            {rejected ? (
              <Card title="Rejected">
                <p>This page has been rejected. {fax.comment}</p>
                {canChange ? (
                  <button
                    type="button"
                    className="cc-btn cc-btn-accent"
                    onClick={() => tool.mutate({ name: "Document marked as new.", run: () => restoreFax(tenant.id, faxId) })}
                  >
                    Mark as New
                  </button>
                ) : null}
              </Card>
            ) : null}
            {fax.status === "exception" || fax.problem ? (
              <Card title="Notification Error">
                <FaxErrorList fax={fax} />
              </Card>
            ) : null}
            <DocumentDetails key={`${fax.id}-${fax.priority}-${fax.tag}-${fax.assigned_to ?? ""}`} fax={fax} canChange={editable} onSaved={refresh} />
            <Summary fax={fax} page={page} canChange={editable} onChanged={refresh} />
            <Card title="History">
              <ul className="po-fax-history">
                {(versions.data?.versions ?? []).map((item) => (
                  <li key={item.number}>
                    <strong>{item.label}</strong> {item.detail} <span className="cc-field-hint">{mdyTime(item.made_at)} {people.nameOf(item.made_by)}</span>
                  </li>
                ))}
              </ul>
            </Card>
            <div className="po-actions">
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setDialog("train")}>
                Train Module
              </button>
              {editable ? (
                <button type="button" className="cc-btn cc-btn-warn" onClick={() => setDialog("reject")}>
                  Reject
                </button>
              ) : null}
            </div>
          </aside>
          {dialog === "reject" ? <RejectDialog fax={fax} onClose={() => setDialog(null)} onDone={refresh} /> : null}
          {dialog === "merge" ? <MergeDialog fax={fax} onClose={() => setDialog(null)} onDone={refresh} /> : null}
          {dialog === "train" ? <TrainDialog fax={fax} canChange={canChange} onClose={() => setDialog(null)} /> : null}
        </div>
      ) : null}
    </LoadState>
  );
}
