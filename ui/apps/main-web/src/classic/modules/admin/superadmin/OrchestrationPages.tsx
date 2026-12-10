import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";

import {
  fetchDefinition,
  fetchInstance,
  fetchInstanceHistory,
  fetchInstanceOf,
  fetchInstances,
  fetchKinds,
  moveInstance,
  movesFrom,
  setFrozen,
  stageLabel,
  type Definition,
  type Instance,
  type InstanceLine,
} from "../../../../features/workflows/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, Dialog, FormGrid, LoadState, SelectField, StatusChip, Tabs, TextArea, TextField, useClassicAccess, useGridQuery, type GridColumn } from "../../../components";
import "../admin.css";
import { ADMIN_BASE, GridButtons, formatDateTime, useAdminAction, useTenantId, words } from "../shared";
import "./superadmin.css";

/**
 * The old Orchestration screens: the running instances (filters, grid) and one instance's
 * view with its State, History, Raise Event, Terminate and Rewind tabs.
 *
 * In the new API an orchestration is a record's workflow instance: raising an event moves
 * it to the next stage, terminating freezes it (it stops moving until a person unfreezes
 * it) and rewinding moves it back to the stage it came from.
 */

export const ORCHESTRATION_BASE = `${ADMIN_BASE}/orchestration`;

/** hh:mm:ss between two times. */
export function elapsed(from: string, to: string): string {
  const ms = new Date(to).getTime() - new Date(from).getTime();
  if (!Number.isFinite(ms) || ms < 0) return "";
  const seconds = Math.floor(ms / 1000);
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${pad(Math.floor(seconds / 3600))}:${pad(Math.floor((seconds % 3600) / 60))}:${pad(seconds % 60)}`;
}

const statusOf = (instance: Instance, definition?: Definition | null) => (instance.frozen ? "Terminated" : stageLabel(definition, instance.stage));

export function OrchestrationListPage() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const kinds = useQuery({ queryKey: ["classic", "admin", "workflow-kinds", tenantId], queryFn: () => fetchKinds(tenantId) });
  const [recordType, setRecordType] = useState("");
  const [instanceId, setInstanceId] = useState("");
  const type = recordType || kinds.data?.[0]?.record_type || "";
  const { query, onQueryChange } = useGridQuery();
  const instances = useQuery({
    queryKey: ["classic", "admin", "orchestrations", tenantId, type, query.offset, query.limit],
    enabled: Boolean(type),
    queryFn: () => fetchInstances(tenantId, { record_type: type, offset: query.offset, limit: query.limit }),
  });
  const noun = kinds.data?.find((kind) => kind.record_type === type)?.noun ?? words(type);
  const [tagKey, setTagKey] = useState("");
  const [tagValue, setTagValue] = useState("");
  const [adding, setAdding] = useState(false);
  const rows = (instances.data?.rows ?? [])
    .filter((row) => !instanceId.trim() || row.id.includes(instanceId.trim()) || row.record_id.includes(instanceId.trim()))
    .filter((row) => !tagKey || !tagValue.trim() || tagOf(row, tagKey).toLowerCase().includes(tagValue.trim().toLowerCase()));

  const columns: GridColumn<Instance>[] = [
    { id: "id", header: "Instance Id", sortable: false, filter: false },
    { id: "record_id", header: "Execution Id", sortable: false, filter: false },
    { id: "name", header: "Name", value: () => noun, sortable: false, filter: false },
    { id: "status", header: "Status", value: (row) => (row.frozen ? "Terminated" : words(row.stage)), cell: (row) => <StatusChip status={row.frozen ? "Terminated" : words(row.stage)} />, sortable: false, filter: false },
    { id: "created_at", header: "Created Time", value: (row) => formatDateTime(row.created_at), sortable: false, filter: false },
    { id: "updated_at", header: "Last Updated Time", value: (row) => formatDateTime(row.updated_at), sortable: false, filter: false },
    { id: "time", header: "Execution Time (hh:mm:ss)", value: (row) => elapsed(row.created_at, row.updated_at), sortable: false, filter: false },
    { id: "tag", header: "Tag", value: (row) => `v${row.definition_version}`, sortable: false, filter: false },
  ];

  return (
    <div className="ca-admin-page">
      <LoadState loading={kinds.isPending} error={kinds.error} onRetry={() => void kinds.refetch()}>
        <section className="cc-card cc-card-body" aria-label="Filters">
          <FormGrid>
            <TextField label="InstanceId" value={instanceId} onChange={(event) => setInstanceId(event.target.value)} />
            <SelectField
              label="Name"
              options={(kinds.data ?? []).map((kind) => ({ value: kind.record_type, label: kind.noun || words(kind.record_type) }))}
              value={type}
              onChange={(event) => {
                setRecordType(event.target.value);
                onQueryChange({ ...query, offset: 0 });
              }}
            />
            <SelectField label="Tag Key" placeholder="Select" options={TAG_KEYS} value={tagKey} onChange={(event) => setTagKey(event.target.value)} />
            <TextField label="Tag Value" value={tagValue} disabled={!tagKey} onChange={(event) => setTagValue(event.target.value)} />
          </FormGrid>
          <div className="ca-admin-actions">
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              onClick={() => {
                setInstanceId("");
                setTagKey("");
                setTagValue("");
              }}
            >
              Clear
            </button>
          </div>
        </section>
        <DataGrid
          label="Orchestrations"
          columns={columns}
          rows={rows}
          total={instances.data?.total}
          query={query}
          onQueryChange={onQueryChange}
          loading={Boolean(type) && instances.isPending}
          error={instances.error ? messageOf(instances.error) : undefined}
          rowKey={(row) => row.id}
          onRowClick={(row) => navigate(`${ORCHESTRATION_BASE}/${row.id}`)}
          exportName="Orchestration"
          toolbar={
            <GridButtons>
              <button type="button" className="cc-btn" disabled={!type} onClick={() => setAdding(true)}>
                Add Orchestration
              </button>
            </GridButtons>
          }
        />
      </LoadState>
      {adding ? <FindRecordDialog recordType={type} noun={noun} onClose={() => setAdding(false)} onFound={(id) => navigate(`${ORCHESTRATION_BASE}/${id}`)} /> : null}
    </div>
  );
}

/** The tags an instance carries, for the Tag Key / Tag Value filter. */
const TAG_KEYS = [
  { value: "version", label: "Version" },
  { value: "stage", label: "Stage" },
  { value: "record", label: "Record Id" },
  { value: "state", label: "State" },
];

function tagOf(instance: Instance, key: string): string {
  if (key === "version") return `v${instance.definition_version}`;
  if (key === "stage") return `${instance.stage} ${words(instance.stage)}`;
  if (key === "record") return instance.record_id;
  if (key === "state") return instance.frozen ? "Terminated" : "Running";
  return "";
}

/** "Add Orchestration": a record's workflow starts with the record in its own module (or
 *  on an older record's first move), so this finds the record's workflow and opens it. */
function FindRecordDialog({ recordType, noun, onClose, onFound }: { recordType: string; noun: string; onClose: () => void; onFound: (id: string) => void }) {
  const tenantId = useTenantId();
  const [recordId, setRecordId] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const find = async () => {
    if (!/^[0-9a-f-]{36}$/i.test(recordId.trim())) return setProblem("Enter the record's id");
    setBusy(true);
    setProblem("");
    try {
      const found = await fetchInstanceOf(tenantId, recordType, recordId.trim());
      if (found) onFound(found.id);
      else setProblem(`That ${noun.toLowerCase()} has no workflow yet. It starts when the record is made, or on its first move.`);
    } catch (caught) {
      setProblem(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Add Orchestration"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void find()}>
            Open
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Name" value={noun} disabled />
        <TextField label="Execution Id" required placeholder="Record id" value={recordId} error={problem} onChange={(event) => setRecordId(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

export function OrchestrationViewPage() {
  const tenantId = useTenantId();
  const { instanceId = "" } = useParams();
  const key = ["classic", "admin", "orchestration", tenantId, instanceId];
  const data = useQuery({
    queryKey: key,
    queryFn: async () => {
      const instance = await fetchInstance(tenantId, instanceId);
      const [definition, history] = await Promise.all([fetchDefinition(tenantId, instance.definition_id), fetchInstanceHistory(tenantId, instanceId)]);
      return { instance, definition, history };
    },
  });
  return (
    <div className="ca-admin-page">
      <LoadState loading={data.isPending} error={data.error} onRetry={() => void data.refetch()}>
        {data.data ? (
          <Tabs
            label="Orchestration"
            items={[
              { id: "state", label: "State", content: <StateTab {...data.data} refresh={key} /> },
              { id: "history", label: "History", content: <HistoryTab definition={data.data.definition} history={data.data.history} /> },
              { id: "raise", label: "Raise Event", content: <RaiseEventTab {...data.data} refresh={key} /> },
              { id: "terminate", label: "Terminate", content: <ReasonTab title="Terminate" instance={data.data.instance} refresh={key} mode="terminate" /> },
              { id: "rewind", label: "Rewind", content: <ReasonTab title="Rewind" instance={data.data.instance} history={data.data.history} refresh={key} mode="rewind" /> },
            ]}
          />
        ) : null}
      </LoadState>
    </div>
  );
}

interface Loaded {
  instance: Instance;
  definition: Definition;
  history: InstanceLine[];
  refresh: unknown[];
}

function StateTab({ instance, definition, history, refresh }: Loaded) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const { run, busy } = useAdminAction();
  const completed = definition.stages.find((stage) => stage.key === instance.stage)?.kind === "done" ? history.at(-1)?.at : null;
  const facts: [string, string][] = [
    ["InstanceId", instance.id],
    ["ExcecutionId", instance.record_id],
    ["Name", definition.name || words(instance.record_type)],
    ["Version", String(instance.definition_version)],
    ["Tags", words(instance.record_type)],
    ["Status", statusOf(instance, definition)],
    ["Custom Status", instance.frozen ? instance.frozen_reason : ""],
    ["Created Time", formatDateTime(instance.created_at)],
    ["Completed Time", formatDateTime(completed)],
    ["Last Updated Time", formatDateTime(instance.updated_at)],
  ];
  return (
    <section className="cc-card cc-card-body" aria-label="State">
      <dl className="ca-sa-facts">
        {facts.map(([label, value]) => (
          <div key={label} style={{ display: "contents" }}>
            <dt>{label}</dt>
            <dd>{value || "-"}</dd>
          </div>
        ))}
      </dl>
      {instance.frozen && access.canWrite("workflows.move") ? (
        <div className="ca-admin-actions">
          <button
            type="button"
            className="cc-btn"
            disabled={busy}
            onClick={() => void run(() => setFrozen(tenantId, instance.id, false, "Resumed from Orchestration"), "Orchestration resumed successfully.", { refresh: [refresh] })}
          >
            Resume
          </button>
        </div>
      ) : null}
    </section>
  );
}

function HistoryTab({ definition, history }: { definition: Definition; history: InstanceLine[] }) {
  return (
    <section className="cc-card" aria-label="History">
      <div className="cc-card-head">History</div>
      <div className="cc-card-body">
        {history.length ? (
          <table className="ca-admin-matrix">
            <thead>
              <tr>
                <th>Graph</th>
                <th>Event Type</th>
                <th>Timestamp</th>
                <th>Target</th>
                <th>Data</th>
              </tr>
            </thead>
            <tbody>
              {history.map((line, index) => (
                <tr key={`${line.at}-${index}`}>
                  <td>{line.from_stage ? `${stageLabel(definition, line.from_stage)} → ` : ""}{stageLabel(definition, line.to_stage)}</td>
                  <td>{words(line.action)}</td>
                  <td>{formatDateTime(line.at)}</td>
                  <td>{stageLabel(definition, line.to_stage)}</td>
                  <td>{line.reason || line.by_employee || words(line.origin)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <span>No Data Found To Display.</span>
        )}
      </div>
    </section>
  );
}

function RaiseEventTab({ instance, definition, refresh }: Loaded) {
  const tenantId = useTenantId();
  const { run, busy } = useAdminAction();
  const moves = movesFrom(definition, instance.stage);
  const [to, setTo] = useState("");
  const [data, setData] = useState("");
  const [error, setError] = useState("");
  const chosen = moves.find((move) => move.to === to);
  const submit = () => {
    if (!to) return setError("Event Name is Required");
    if (chosen?.reason && !data.trim()) return setError("Event Data is Required for this event");
    setError("");
    void run(() => moveInstance(tenantId, instance.id, to, data.trim()), "Event raised successfully.", { refresh: [refresh], after: () => setData("") });
  };
  return (
    <section className="cc-card" aria-label="Raise Event">
      <div className="cc-card-head">Raise Event</div>
      <div className="cc-card-body">
        <FormGrid>
          <SelectField label="Event Name" required placeholder="Select" options={moves.map((move) => ({ value: move.to, label: move.label }))} value={to} disabled={instance.frozen} onChange={(event) => setTo(event.target.value)} error={error} />
        </FormGrid>
        <TextArea label="Event Data" value={data} maxLength={500} disabled={instance.frozen} onChange={(event) => setData(event.target.value)} />
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn" disabled={busy || instance.frozen} onClick={submit}>
            Save
          </button>
        </div>
      </div>
    </section>
  );
}

function ReasonTab({ title, instance, history, refresh, mode }: { title: string; instance: Instance; history?: InstanceLine[]; refresh: unknown[]; mode: "terminate" | "rewind" }) {
  const tenantId = useTenantId();
  const { run, busy } = useAdminAction();
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const back = history?.at(-1)?.from_stage ?? null;
  const blocked = mode === "terminate" ? instance.frozen : instance.frozen || !back;
  const submit = () => {
    if (!reason.trim()) return setError("Reason is Required");
    setError("");
    void run(
      async (): Promise<unknown> =>
        mode === "terminate" ? setFrozen(tenantId, instance.id, true, reason.trim()) : moveInstance(tenantId, instance.id, back!, reason.trim()),
      mode === "terminate" ? "Orchestration terminated successfully." : "Orchestration rewound successfully.",
      { refresh: [refresh], after: () => setReason("") },
    );
  };
  return (
    <section className="cc-card" aria-label={title}>
      <div className="cc-card-head">{title}</div>
      <div className="cc-card-body">
        <TextArea label="Reason" required value={reason} maxLength={500} disabled={blocked} onChange={(event) => setReason(event.target.value)} error={error} />
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn" disabled={busy || blocked} onClick={submit}>
            Save
          </button>
        </div>
      </div>
    </section>
  );
}
