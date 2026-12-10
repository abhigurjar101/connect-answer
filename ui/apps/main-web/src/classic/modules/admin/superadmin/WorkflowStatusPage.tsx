import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  addDraft,
  approveDefinition,
  DEFINITION_STATE,
  fetchDefinitions,
  isHeld,
  saveDraft,
  STAGE_KIND,
  type Definition,
  type Stage,
} from "../../../../features/workflows/api";
import { recordText } from "../../../../features/reference/records";
import { guarded } from "../../../../lib/access";
import { apiCall, messageOf } from "../../../../lib/api";
import {
  DataGrid,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  TextField,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { formatDate, useAdminAction, useTenantId, words } from "../shared";
import { useRecordRow } from "../other/RecordGrid";
import "./superadmin.css";

/** The claim a status's bucket bills (the setup record list's own choices). */
const CLAIM_TYPES = ["Primary", "Secondary", "Tertiary", "Patient"];

/**
 * The old Workflow Status screen: the workflows on the left (with a search), the chosen
 * workflow's statuses on the right, the status popup to change a status's description,
 * the bucket popup (the order bucket that shows the status), and the error popup when a
 * change is refused. A status's Bucket Claim Type is its setup record.
 *
 * In the new API a workflow's statuses are its stages, versioned: changing an approved
 * workflow makes a draft version, which a person approves to put it to use.
 */

const key = (tenantId: string) => ["classic", "admin", "workflow-definitions", tenantId];

export const definitionName = (definition: Definition) =>
  `${definition.name || words(definition.record_type)}${definition.state === "approved" ? "" : ` (${DEFINITION_STATE[definition.state] ?? definition.state} v${definition.version})`}`;

export function WorkflowStatusPage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const { run, busy } = useAdminAction();
  const definitions = useQuery({
    queryKey: key(tenantId),
    queryFn: () => fetchDefinitions(tenantId, { limit: 200 }).then((page) => page.rows.filter((row) => row.state !== "retired")),
  });
  const [search, setSearch] = useState("");
  const [chosen, setChosen] = useState("");
  const [editing, setEditing] = useState<Stage | null>(null);
  const [bucket, setBucket] = useState<Stage | null>(null);
  const [refusal, setRefusal] = useState("");
  const rows = definitions.data ?? [];
  const shown = rows.filter((row) => definitionName(row).toLowerCase().includes(search.toLowerCase()));
  const current = rows.find((row) => row.id === chosen) ?? shown[0];
  const canChange = access.canWrite("workflows.change");

  const columns: GridColumn<Stage>[] = [
    {
      id: "status",
      header: "Status",
      value: (stage) => (stage.active === false ? "Inactive" : "Active"),
      cell: (stage) => <StatusChip status={stage.active === false ? "Inactive" : "Active"} />,
      width: 110,
    },
    { id: "label", header: "Description" },
    { id: "key", header: "Code" },
    { id: "kind", header: "Stage Type", value: (stage) => STAGE_KIND[stage.kind ?? ""] ?? stage.kind ?? "", hidden: true },
    { id: "created", header: "Created On", value: () => formatDate(current?.created_at), sortable: false },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (stage) =>
        canChange ? (
          <span className="ca-admin-buttons">
            <button type="button" className="ca-admin-link" onClick={() => setEditing(stage)}>
              Edit
            </button>
            <button type="button" className="ca-admin-link" onClick={() => setBucket(stage)}>
              Edit Bucket
            </button>
          </span>
        ) : null,
    },
  ];

  /** Saves a stage's new description, making a draft version first when needed. */
  const saveStage = async (stage: Stage, label: string) => {
    if (!current) return;
    try {
      const draft = current.state === "draft" ? current : await addDraft(tenantId, current.record_type, current.name, "Changed from Workflow Status");
      const stages = draft.stages.map((item) => (item.key === stage.key ? { ...item, label } : item));
      await run(() => saveDraft(tenantId, draft.id, { stages }), current.state === "draft" ? "Status saved successfully." : "Saved as a draft version. Approve it to put it to use.", {
        refresh: [key(tenantId)],
        after: () => {
          setChosen(draft.id);
          setEditing(null);
        },
      });
    } catch (caught) {
      if (isHeld(caught)) setRefusal(messageOf(caught));
      else toast.error(messageOf(caught));
    }
  };

  const approve = async () => {
    if (!current) return;
    try {
      await approveDefinition(tenantId, current.id, "Approved from Workflow Status");
      toast.success("Workflow approved successfully.");
      await definitions.refetch();
    } catch (caught) {
      if (isHeld(caught)) setRefusal(messageOf(caught));
      else toast.error(messageOf(caught));
    }
  };

  return (
    <div className="ca-admin-page">
      <LoadState loading={definitions.isPending} error={definitions.error} onRetry={() => void definitions.refetch()}>
        <div className="ca-sa-split">
          <section className="cc-card cc-card-body" aria-label="Workflows">
            <TextField label="Search" value={search} onChange={(event) => setSearch(event.target.value)} />
            <ul className="ca-sa-list">
              {shown.map((row) => (
                <li key={row.id}>
                  <button type="button" aria-current={row.id === current?.id} onClick={() => setChosen(row.id)}>
                    {definitionName(row)}
                  </button>
                </li>
              ))}
            </ul>
          </section>
          <section className="cc-card" aria-label="Statuses">
            <div className="cc-card-head">
              <span>{current ? definitionName(current) : "Workflow Status"}</span>
              {current && current.state === "draft" && access.canWrite("workflows.approve") ? (
                <button type="button" className="cc-btn" style={{ marginLeft: "auto" }} disabled={busy} onClick={() => void approve()}>
                  Approve
                </button>
              ) : null}
            </div>
            <div className="cc-card-body">
              <DataGrid
                label="Statuses"
                columns={columns}
                rows={[...(current?.stages ?? [])].sort((a, b) => (a.order ?? 0) - (b.order ?? 0))}
                rowKey={(stage) => stage.key}
                storageKey="admin-workflow-status"
                exportName="Workflow Status"
              />
            </div>
          </section>
        </div>
      </LoadState>
      {editing && current ? (
        <StatusDialog
          stage={editing}
          stageRef={`${current.record_type}/${editing.key}`}
          busy={busy}
          onClose={() => setEditing(null)}
          onSave={(label) => (label === editing.label ? setEditing(null) : void saveStage(editing, label))}
        />
      ) : null}
      {bucket ? <BucketDialog stage={bucket} onClose={() => setBucket(null)} /> : null}
      {refusal ? (
        <Dialog
          title="Error"
          onClose={() => setRefusal("")}
          actions={
            <button type="button" className="cc-btn" onClick={() => setRefusal("")}>
              Ok
            </button>
          }
        >
          <p role="alert">{refusal}</p>
        </Dialog>
      ) : null}
    </div>
  );
}

interface OrderBucket {
  id: string;
  name: string;
  filters: { statuses: string[] } & Record<string, unknown>;
  position: number;
  count: number;
}

const bucketsKey = (tenantId: string) => ["classic", "admin", "order-buckets", tenantId];
const fetchOrderBuckets = (tenantId: string) =>
  guarded("orders.see", "the order buckets", () => apiCall<{ buckets: OrderBucket[] }>(`/tenants/${tenantId}/orders/buckets`)).then((found) => found.buckets);
const putOrderBucket = (tenantId: string, existing: OrderBucket | undefined, name: string, status: string) =>
  guarded("orders.change", "changing the order buckets", () =>
    existing
      ? apiCall(`/tenants/${tenantId}/orders/buckets/${existing.id}`, { method: "PUT", body: { name, filters: existing.filters, position: existing.position } })
      : apiCall(`/tenants/${tenantId}/orders/buckets`, { method: "POST", body: { name, filters: { statuses: [status] } } }),
  );

/** "Edit Bucket": the order bucket (a saved order filter) that shows this status's orders. */
function BucketDialog({ stage, onClose }: { stage: Stage; onClose: () => void }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const { run, busy } = useAdminAction();
  const buckets = useQuery({ queryKey: bucketsKey(tenantId), queryFn: () => fetchOrderBuckets(tenantId), retry: false });
  const existing = (buckets.data ?? []).find((item) => item.filters.statuses.length === 1 && item.filters.statuses[0] === stage.key);
  const [name, setName] = useState<string | null>(null);
  const shown = name ?? existing?.name ?? stage.label;
  const [error, setError] = useState("");
  const save = () => {
    if (!shown.trim()) return setError("Bucket Name is Required");
    void run(() => putOrderBucket(tenantId, existing, shown.trim(), stage.key), "Bucket saved successfully.", { refresh: [bucketsKey(tenantId)], after: onClose });
  };
  return (
    <Dialog
      title="Edit Bucket"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy || buckets.isPending || !access.canWrite("orders.change")} onClick={save}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <LoadState loading={buckets.isPending} error={buckets.error}>
        <FormGrid>
          <TextField
            label="Bucket Name"
            required
            maxLength={60}
            value={shown}
            error={error}
            hint={existing ? `${existing.count} orders in this bucket` : "No bucket shows this status yet; Save makes one"}
            onChange={(event) => setName(event.target.value)}
          />
        </FormGrid>
      </LoadState>
    </Dialog>
  );
}

function StatusDialog({ stage, stageRef, busy, onClose, onSave }: { stage: Stage; stageRef: string; busy: boolean; onClose: () => void; onSave: (label: string) => void }) {
  const [label, setLabel] = useState(stage.label);
  const [error, setError] = useState("");
  const claim = useRecordRow("workflows", "stage_buckets", { field: "stage_ref", value: stageRef });
  const [claimType, setClaimType] = useState<string | null>(null);
  const shownClaim = claimType ?? recordText(claim.row?.values.claim_type);
  return (
    <Dialog
      title={stage.label}
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn"
            disabled={busy || claim.busy}
            onClick={async () => {
              if (!label.trim()) return setError("Description is Required");
              if (claimType !== null) await claim.save({ claim_type: claimType || null });
              onSave(label.trim());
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
      <FormGrid>
        <TextField label="Description" required value={label} maxLength={80} onChange={(event) => setLabel(event.target.value)} error={error} />
        <SelectField
          label="Bucket Claim Type"
          options={CLAIM_TYPES.map((value) => ({ value, label: value }))}
          placeholder="Select"
          value={shownClaim}
          onChange={(event) => setClaimType(event.target.value)}
        />
      </FormGrid>
    </Dialog>
  );
}
