import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  DEVICE_STATUS,
  endMonitoring,
  fetchDevices,
  fetchSettings,
  saveSettings,
  type Device,
} from "../../../../features/compliance/api";
import { addDraft, fetchKinds, fetchRuleSets, parseBody, RULE_STATE, type RuleSet } from "../../../../features/rules/api";
import { fetchDefinitions } from "../../../../features/workflows/api";
import { fetchBranches } from "../../../../features/workspace/api";
import { recordText } from "../../../../features/reference/records";
import {
  Card,
  Checkbox,
  DataGrid,
  DateField,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useConfirm,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { GridButtons, formatDate, useAdminAction, useTenantId, words } from "../shared";
import { RecordGrid, useRecordRow } from "../other/RecordGrid";

/**
 * The old compliance setup pages: "Compliance Rule" (tabs Compliance Rule, Compliance Rule
 * Group, Compliance Task Config), "Compliance Future Order" and "Long Term Monitoring".
 * Rules are the rules module's rule sets of the compliance module (the field, workflow
 * status, operator and and/or are kept in the rule's body); rule groups are a setup record
 * list; task config is the compliance settings and its setup record (Before Days); the two
 * patient lists are the compliance module's monitored devices.
 */

const rulesKey = (tenantId: string) => ["classic", "admin", "compliance-rules", tenantId];

/** The device figures a compliance rule can test. */
const FIELDS = [
  { value: "usage_hours", label: "Usage Hours Per Night" },
  { value: "days_used", label: "Days Used" },
  { value: "percent_days", label: "Percent Of Days Used" },
  { value: "window_days", label: "Compliance Window (Days)" },
  { value: "setup_days", label: "Days Since Setup" },
];
const OPERATORS = [
  { value: "equals", label: "Equals" },
  { value: "not_equals", label: "Not Equals" },
  { value: "at_least", label: "At Least" },
  { value: "at_most", label: "At Most" },
  { value: "greater_than", label: "Greater Than" },
  { value: "less_than", label: "Less Than" },
];
const JOINS = [
  { value: "and", label: "And" },
  { value: "or", label: "Or" },
];
const labelOf = (options: { value: string; label: string }[], value: unknown) =>
  options.find((option) => option.value === value)?.label ?? (typeof value === "string" ? words(value) : "");

/** The stages of the order workflows, for a rule's Workflow Status. */
function useStages() {
  const tenantId = useTenantId();
  const definitions = useQuery({
    queryKey: ["classic", "admin", "workflow-definitions", tenantId],
    queryFn: () => fetchDefinitions(tenantId, { limit: 200 }).then((page) => page.rows.filter((row) => row.state !== "retired")),
  });
  const stages = new Map<string, string>();
  for (const definition of definitions.data ?? [])
    if (definition.state === "approved" && definition.record_type.includes("order")) for (const stage of definition.stages) stages.set(stage.key, stage.label);
  return [...stages.entries()].map(([value, label]) => ({ value, label }));
}

export function ComplianceRulePage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Compliance Rule"
        items={[
          { id: "rules", label: "Compliance Rule", content: <RuleList /> },
          { id: "groups", label: "Compliance Rule Group", content: <RuleGroups /> },
          { id: "config", label: "Compliance Task Config", content: <TaskConfig /> },
        ]}
      />
    </div>
  );
}

function RuleList() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const rules = useQuery({ queryKey: rulesKey(tenantId), queryFn: () => fetchRuleSets(tenantId, { owner: "compliance", limit: 500 }) });
  const [adding, setAdding] = useState(false);
  const stages = useStages();
  const part = (row: RuleSet, name: string): unknown => (row.body as Record<string, unknown>)[name];
  const columns: GridColumn<RuleSet>[] = [
    { id: "state", header: "Status", value: (row) => RULE_STATE[row.state] ?? row.state },
    { id: "name", header: "Rule Name" },
    { id: "kind", header: "Rule Type" },
    { id: "field", header: "Field Name", value: (row) => labelOf(FIELDS, part(row, "field")) },
    { id: "workflow", header: "Workflow Status", value: (row) => labelOf(stages, part(row, "workflow_status")) },
    { id: "operator", header: "Operator", value: (row) => labelOf(OPERATORS, part(row, "operator")) },
    { id: "andOr", header: "And/Or", value: (row) => labelOf(JOINS, part(row, "join")) },
    { id: "value", header: "Value", value: (row) => JSON.stringify(row.body) },
  ];
  return (
    <LoadState loading={rules.isPending} error={rules.error} onRetry={() => void rules.refetch()}>
      <DataGrid
        label="Compliance rules"
        columns={columns}
        rows={rules.data?.rows ?? []}
        rowKey={(row) => row.id}
        storageKey="admin-compliance-rules"
        toolbar={
          access.canWrite("rules.change") ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setAdding(true)}>
                Add Rule
              </button>
            </GridButtons>
          ) : undefined
        }
      />
      {adding ? <RuleDialog onClose={() => setAdding(false)} /> : null}
    </LoadState>
  );
}

function RuleDialog({ onClose }: { onClose: () => void }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const kinds = useQuery({ queryKey: ["classic", "admin", "rule-kinds", tenantId], queryFn: () => fetchKinds(tenantId) });
  const compliance = (kinds.data ?? []).filter((kind) => kind.owner === "compliance");
  const [name, setName] = useState("");
  const [kind, setKind] = useState("");
  const [value, setValue] = useState("{}");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const stages = useStages();
  const [test, setTest] = useState({ field: "", workflow_status: "", operator: "", join: "" });

  const save = () => {
    const parsed = parseBody(value);
    const next: Record<string, string> = {};
    if (!name.trim()) next.name = "Rule Name is Required";
    if (!kind) next.kind = "Rule Type is Required";
    if ("problem" in parsed) next.value = parsed.problem;
    setErrors(next);
    if (Object.keys(next).length || "problem" in parsed) return;
    void action.run(
      () =>
        addDraft(tenantId, {
          owner: "compliance",
          kind,
          name: name.trim(),
          body: { ...(parsed.body as Record<string, unknown>), ...Object.fromEntries(Object.entries(test).filter(([, chosen]) => chosen)) },
        }),
      "Saved successfully.",
      { refresh: [rulesKey(tenantId)], after: onClose },
    );
  };

  return (
    <Dialog
      title="Compliance Rule Information"
      width={720}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={action.busy} onClick={save}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Rule Name" required value={name} error={errors.name} onChange={(event) => setName(event.target.value)} />
        <SelectField
          label="Rule Type"
          required
          placeholder="Select"
          value={kind}
          error={errors.kind}
          options={compliance.map((item) => ({ value: item.key, label: item.label }))}
          onChange={(event) => setKind(event.target.value)}
        />
        <SelectField label="Field Name" placeholder="Select" options={FIELDS} value={test.field} onChange={(event) => setTest({ ...test, field: event.target.value })} />
        <SelectField
          label="Workflow Status"
          placeholder="Select"
          options={stages}
          value={test.workflow_status}
          onChange={(event) => setTest({ ...test, workflow_status: event.target.value })}
        />
        <SelectField label="Operator" placeholder="Select" options={OPERATORS} value={test.operator} onChange={(event) => setTest({ ...test, operator: event.target.value })} />
        <SelectField label="And/Or" placeholder="Select" options={JOINS} value={test.join} onChange={(event) => setTest({ ...test, join: event.target.value })} />
      </FormGrid>
      <TextArea label="Value" rows={6} value={value} error={errors.value} hint="The rule's settings" onChange={(event) => setValue(event.target.value)} />
    </Dialog>
  );
}

/** Compliance rule groups: named sets of compliance rules, long term or not. */
function RuleGroups() {
  const tenantId = useTenantId();
  const rules = useQuery({ queryKey: rulesKey(tenantId), queryFn: () => fetchRuleSets(tenantId, { owner: "compliance", limit: 500 }) });
  const options = (rules.data?.rows ?? []).map((rule) => ({ value: rule.id, label: rule.name }));
  return (
    <RecordGrid
      owner="compliance"
      listKey="rule_groups"
      label="Compliance rule groups"
      columns={["Status", { header: "Long Term Rule Group", value: (row) => (row.values.long_term ? "Yes" : "No") }, "Group Name", "Group Description", "Rules", "Action"]}
      addLabel="Add Group"
      options={{ rules: options }}
    />
  );
}

function TaskConfig() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const key = ["classic", "admin", "compliance-settings", tenantId];
  const settings = useQuery({ queryKey: key, queryFn: () => fetchSettings(tenantId) });
  const [draft, setDraft] = useState<{ coaching: boolean; alerts: boolean } | null>(null);
  const value = draft ?? settings.data ?? { coaching: false, alerts: false };
  const canChange = access.canWrite("compliance.settings.change");
  const task = useRecordRow("compliance", "task_config");
  const [beforeDays, setBeforeDays] = useState<string | null>(null);
  const before = beforeDays ?? recordText(task.row?.values.before_days);
  const save = async () => {
    if (draft)
      await action.run(() => saveSettings(tenantId, { coaching: value.coaching, alerts: value.alerts }), "Saved successfully.", {
        refresh: [key],
        after: () => setDraft(null),
      });
    if (beforeDays !== null) {
      await task.save({ before_days: beforeDays === "" ? null : Number(beforeDays) });
      setBeforeDays(null);
    }
  };
  return (
    <LoadState loading={settings.isPending} error={settings.error}>
      <Card title="Compliance Task Config">
        <FormGrid>
          <TextField
            label="Before Days"
            type="number"
            min={0}
            max={365}
            value={before}
            disabled={!access.canWrite("reference.lists.change")}
            onChange={(event) => setBeforeDays(event.target.value)}
          />
          <Checkbox
            label="Coaching messages"
            checked={value.coaching}
            disabled={!canChange}
            onChange={(event) => setDraft({ ...value, coaching: event.target.checked })}
          />
          <Checkbox
            label="At-risk alerts"
            checked={value.alerts}
            disabled={!canChange}
            onChange={(event) => setDraft({ ...value, alerts: event.target.checked })}
          />
        </FormGrid>
        <div className="ca-admin-section-title">Config Details</div>
        <p className="cc-field-hint">
          {settings.data?.connected ? "Device data is connected." : "Device data is not connected yet."}
        </p>
        {canChange ? (
          <div className="ca-admin-actions">
            <button type="button" className="cc-btn" disabled={action.busy || task.busy || (!draft && beforeDays === null)} onClick={() => void save()}>
              Save
            </button>
          </div>
        ) : null}
      </Card>
    </LoadState>
  );
}

/** The patient columns both monitoring lists showed. */
function useDeviceColumns(): GridColumn<Device>[] {
  const tenantId = useTenantId();
  const branches = useQuery({ queryKey: ["classic", "admin", "branches", tenantId], queryFn: () => fetchBranches(tenantId) });
  const branchName = new Map((branches.data ?? []).map((branch) => [branch.id, branch.name]));
  return [
    { id: "contact_id", header: "Patient ID", value: (row) => row.contact_id.slice(0, 8) },
    { id: "name", header: "Patient Name", value: () => "" },
    { id: "dob", header: "DOB", value: () => "" },
    { id: "branch", header: "Branch Office", value: (row) => (row.branch_id ? (branchName.get(row.branch_id) ?? "") : "") },
    { id: "insurance", header: "Insurance Provider", value: () => "" },
    { id: "setup_on", header: "Setup Date", value: (row) => formatDate(row.setup_on) },
    { id: "status", header: "Compliance Type", value: (row) => DEVICE_STATUS[row.status] ?? row.status },
    { id: "item_code", header: "Manufacturer", value: (row) => row.item_code },
    {
      id: "days",
      header: "Service Days",
      value: (row) => Math.max(0, Math.floor((Date.now() - new Date(row.setup_on).getTime()) / 86_400_000)),
    },
  ];
}

function Filters({ from, to, onFrom, onTo }: { from: string; to: string; onFrom: (v: string) => void; onTo: (v: string) => void }) {
  return (
    <GridButtons>
      <DateField label="Setup Date From" value={from} onChange={(event) => onFrom(event.target.value)} />
      <DateField label="Setup Date To" value={to} onChange={(event) => onTo(event.target.value)} />
      <button
        type="button"
        className="cc-btn cc-btn-stroked"
        onClick={() => {
          onFrom("");
          onTo("");
        }}
      >
        Clear
      </button>
    </GridButtons>
  );
}

/** Patients whose compliance was met: due for their future orders. */
export function ComplianceFutureOrderPage() {
  const tenantId = useTenantId();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const devices = useQuery({
    queryKey: ["classic", "admin", "future-order", tenantId, from, to],
    queryFn: () => fetchDevices(tenantId, { status: "met", setup_from: from || undefined, setup_to: to || undefined, limit: 500 }),
  });
  const columns = useDeviceColumns();
  return (
    <div className="ca-admin-page">
      <Filters from={from} to={to} onFrom={setFrom} onTo={setTo} />
      <LoadState loading={devices.isPending} error={devices.error} onRetry={() => void devices.refetch()}>
        <DataGrid label="Compliance future orders" columns={columns} rows={devices.data?.rows ?? []} rowKey={(row) => row.id} storageKey="admin-future-order" />
      </LoadState>
    </div>
  );
}

/** Patients still being monitored, with "Unsubscribe" to end monitoring. */
export function LongTermMonitoringPage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [chosen, setChosen] = useState<Device | null>(null);
  const key = ["classic", "admin", "long-term", tenantId, from, to];
  const devices = useQuery({
    queryKey: key,
    queryFn: () => fetchDevices(tenantId, { status: "monitoring", setup_from: from || undefined, setup_to: to || undefined, limit: 500 }),
  });
  const columns = useDeviceColumns();
  return (
    <div className="ca-admin-page">
      <Filters from={from} to={to} onFrom={setFrom} onTo={setTo} />
      <LoadState loading={devices.isPending} error={devices.error} onRetry={() => void devices.refetch()}>
        <DataGrid
          label="Long term monitoring"
          columns={columns}
          rows={devices.data?.rows ?? []}
          rowKey={(row) => row.id}
          onRowClick={setChosen}
          storageKey="admin-long-term"
          toolbar={
            access.canWrite("compliance.change") ? (
              <GridButtons>
                <button
                  type="button"
                  className="cc-btn cc-btn-warn"
                  disabled={!chosen || action.busy}
                  onClick={async () => {
                    if (!chosen) return;
                    if (await confirm({ message: "Unsubscribe this patient from monitoring?", danger: true }))
                      void action.run(() => endMonitoring(tenantId, chosen.id, "Unsubscribed from long term monitoring"), "Saved successfully.", {
                        refresh: [key],
                        after: () => setChosen(null),
                      });
                  }}
                >
                  Unsubscribe
                </button>
                {chosen ? <span>Chosen: {chosen.item_code}</span> : null}
              </GridButtons>
            ) : undefined
          }
        />
      </LoadState>
    </div>
  );
}
