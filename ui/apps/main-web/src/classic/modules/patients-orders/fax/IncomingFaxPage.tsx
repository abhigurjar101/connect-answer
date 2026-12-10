import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchInbox, restoreFax, triageFax, type Fax } from "../../../../features/intake/api";
import { messageOf } from "../../../../lib/api";
import {
  Card,
  Checkbox,
  DataGrid,
  Dialog,
  LoadState,
  SelectField,
  Tabs,
  TextField,
  useClassicAccess,
  useClassicToast,
  useConfirm,
  type GridColumn,
} from "../../../components";
import { mdyTime } from "../shared/format";
import { useLists } from "../shared/lookups";
import "../shared/po.css";
import { AssignmentTab, AuditAssignmentTab } from "./AssignmentTabs";
import { FaxErrorDialog } from "./FaxErrorDialog";
import { FAX_PATH, FAX_TABS, faxNumber, LABEL, SOURCE_LABEL, useWorkers } from "./faxShared";

/**
 * The old Incoming Fax bucket: tabs New, Exception, Processed, Deleted, Document
 * Assignment and Audit Assignment. The first four list the inbox's faxes in that status
 * (with their counts as badges); a row opens "Process Document". Selected rows get the
 * "Bulk Action" button (priority, assignee, tag, comments).
 */

type FaxTab = (typeof FAX_TABS)[number];

export function BulkActionDialog({ faxes, onClose, onDone }: { faxes: Fax[]; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = useLists();
  const workers = useWorkers();
  const [priority, setPriority] = useState("");
  const [assigned, setAssigned] = useState("");
  const [tag, setTag] = useState("");
  const [comments, setComments] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const empty = !priority && !assigned && !tag && !comments.trim();
  const save = useMutation({
    mutationFn: () =>
      Promise.all(
        faxes.map((fax) =>
          triageFax(tenant.id, fax.id, {
            priority: priority || fax.priority,
            tag: tag || fax.tag,
            comment: comments.trim() || fax.comment,
            assigned_to: assigned || fax.assigned_to,
          }),
        ),
      ),
    onSuccess: () => {
      toast.success("Record updated successfully.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Bulk Action"
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={save.isPending}
            onClick={() => {
              setSubmitted(true);
              if (!empty) save.mutate();
            }}
          >
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <SelectField label="Priority" placeholder="Select" options={lists.optionsOf("fax_priority")} value={priority} onChange={(event) => setPriority(event.target.value)} />
      <SelectField label="Assign To" placeholder="Select" options={workers.options} value={assigned} onChange={(event) => setAssigned(event.target.value)} />
      <SelectField label="Tag" placeholder="Select" options={lists.optionsOf("fax_tag")} value={tag} onChange={(event) => setTag(event.target.value)} />
      <TextField label="Comments" maxLength={200} value={comments} onChange={(event) => setComments(event.target.value)} />
      {submitted && empty ? (
        <p className="cc-field-error" role="alert">
          Please select at least one field
        </p>
      ) : null}
    </Dialog>
  );
}

function FaxList({ tab, q }: { tab: FaxTab; q: string }) {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const client = useQueryClient();
  const access = useClassicAccess();
  const lists = useLists();
  const workers = useWorkers();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulk, setBulk] = useState(false);
  const [errorsOf, setErrorsOf] = useState<Fax | null>(null);
  const inbox = useQuery({
    queryKey: ["classic", "po", "inbox", tenant.id, tab.status, q],
    retry: false,
    queryFn: () => fetchInbox(tenant.id, { status: tab.status, q }),
  });
  const refresh = () => void client.invalidateQueries({ queryKey: ["classic", "po", "inbox"] });
  const restore = useMutation({
    mutationFn: (fax: Fax) => restoreFax(tenant.id, fax.id),
    onSuccess: () => {
      toast.success("Document marked as new.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const rows = inbox.data?.faxes ?? [];
  const canChange = access.canWrite("intake.orders");
  const toggle = (id: string, on: boolean) =>
    setSelected((current) => {
      const next = new Set(current);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });

  const columns: GridColumn<Fax>[] = [
      {
        id: "select",
        header: "",
        width: 36,
        sortable: false,
        filter: false,
        value: () => "",
        cell: (fax) => (
          <input
            type="checkbox"
            aria-label={`Select document ${faxNumber(fax)}`}
            checked={selected.has(fax.id)}
            onClick={(event) => event.stopPropagation()}
            onChange={(event) => toggle(fax.id, event.target.checked)}
          />
        ),
      },
      { id: "faxId", header: LABEL.FAX_ID, width: 110, value: (fax) => faxNumber(fax) },
      { id: "sender", header: LABEL.FAX_FROM },
      { id: "received_at", header: "Received On", width: 150, value: (fax) => mdyTime(fax.received_at) },
      { id: "source", header: "Source", width: 110, value: (fax) => SOURCE_LABEL[fax.source] ?? fax.source },
      { id: "page_count", header: "Pages", width: 70, align: "right" },
      { id: "kind_label", header: "Document Kind", value: (fax) => fax.kind_label ?? "" },
      { id: "queue_name", header: "Queue", value: (fax) => fax.queue_name ?? "" },
      { id: "priorityDsc", header: "Priority", width: 100, value: (fax) => lists.labelOf("fax_priority", fax.priority) },
      { id: "assignedToName", header: "Assigned To", value: (fax) => workers.nameOf(fax.assigned_to) },
      { id: "tagsDsc", header: "Tag", value: (fax) => lists.labelOf("fax_tag", fax.tag) },
      { id: "comments", header: "Comments", value: (fax) => fax.comment },
      {
        id: "outcome",
        header: tab.status === "rejected" ? "Reject Reason" : tab.status === "exception" ? "Error" : "Outcome",
        value: (fax) => (tab.status === "rejected" ? lists.labelOf("fax_reject_reason", fax.reject_reason) : tab.status === "exception" ? fax.problem : (fax.outcome ?? "")),
      },
      {
        id: "action",
        header: "Action",
        width: 150,
        sortable: false,
        filter: false,
        value: () => "",
        cell: (fax) => (
          <span style={{ display: "inline-flex", gap: 6 }} onClick={(event) => event.stopPropagation()}>
            {tab.status === "exception" ? (
              <button type="button" className="po-link" onClick={() => setErrorsOf(fax)}>
                Errors
              </button>
            ) : null}
            {tab.status === "rejected" && canChange ? (
              <button type="button" className="po-link" onClick={() => void markNew(fax)}>
                Mark as New
              </button>
            ) : (
              <button type="button" className="po-link" onClick={() => void navigate(`${FAX_PATH}/${fax.id}`)}>
                {tab.status === "processed" ? LABEL.VIEW_FAX : LABEL.PROCESS_FAX}
              </button>
            )}
          </span>
        ),
      },
    ];

  async function markNew(fax: Fax) {
    if (await confirm({ message: `Mark document ${faxNumber(fax)} as new?` })) restore.mutate(fax);
  }

  const chosen = rows.filter((fax) => selected.has(fax.id));
  return (
    <div>
      <LoadState loading={inbox.isPending} error={inbox.error} onRetry={() => void inbox.refetch()}>
        <DataGrid
          label={`${tab.label} documents`}
          columns={columns}
          rows={rows}
          rowKey={(fax) => fax.id}
          storageKey={`classic.po.fax.${tab.id}`}
          exportName={`Incoming Fax - ${tab.label}`}
          onRowClick={(fax) => void navigate(`${FAX_PATH}/${fax.id}`)}
          toolbar={
            <Checkbox
              label="Select all"
              checked={rows.length > 0 && chosen.length === rows.length}
              onChange={(event) => setSelected(event.target.checked ? new Set(rows.map((fax) => fax.id)) : new Set())}
            />
          }
        />
      </LoadState>
      {chosen.length > 0 && tab.status !== "rejected" ? (
        <div className="po-actions">
          <button type="button" className="cc-btn cc-btn-accent" disabled={!canChange} onClick={() => setBulk(true)}>
            Bulk Action
          </button>
        </div>
      ) : null}
      {bulk ? (
        <BulkActionDialog
          faxes={chosen}
          onClose={() => setBulk(false)}
          onDone={() => {
            setSelected(new Set());
            refresh();
          }}
        />
      ) : null}
      {errorsOf ? <FaxErrorDialog fax={errorsOf} onClose={() => setErrorsOf(null)} /> : null}
    </div>
  );
}

export function IncomingFaxPage() {
  const { tenant } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const current = params.get("tab") ?? "newFax";
  const counts = useQuery({
    queryKey: ["classic", "po", "inbox", tenant.id, "counts"],
    retry: false,
    queryFn: () => fetchInbox(tenant.id, {}),
  });
  const statuses = counts.data?.statuses ?? {};
  const badge = (label: string, count: number | undefined) => (count ? `${label} (${count})` : label);

  return (
    <div>
      <Card>
        <form
          className="po-toolbar"
          onSubmit={(event) => {
            event.preventDefault();
            setSearch(q.trim());
          }}
        >
          <TextField label="Search" placeholder="Sender, subject or words on the pages" value={q} onChange={(event) => setQ(event.target.value)} />
          <button type="submit" className="cc-btn">
            Search
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setQ("");
              setSearch("");
            }}
          >
            Clear
          </button>
        </form>
      </Card>
      <Tabs
        label="Incoming Fax"
        value={current}
        onChange={(id) => setParams({ tab: id }, { replace: true })}
        items={[
          ...FAX_TABS.map((tab) => ({
            id: tab.id,
            label: tab.id === "newFax" || tab.id === "faxError" ? badge(tab.label, statuses[tab.status]) : tab.label,
            content: <FaxList tab={tab} q={search} />,
          })),
          { id: "faxAssignment", label: LABEL.FAX_ASSIGNMENT, content: <AssignmentTab /> },
          { id: "auditAssignment", label: LABEL.AUDIT_ASSIGNMENT, content: <AuditAssignmentTab /> },
        ]}
      />
    </div>
  );
}
