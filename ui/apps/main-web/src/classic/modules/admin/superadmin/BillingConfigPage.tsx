import {
  getBillingSettingsApiV1TenantsTenantIdBillingSettingsGet,
  listBillingScrubChecksApiV1TenantsTenantIdBillingScrubChecksGet,
  saveBillingSettingsApiV1TenantsTenantIdBillingSettingsPut,
  type BillingCheckModel,
  type BillingSettingsModel,
} from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { fetchPayers } from "../../../../features/coverage/api";
import { fetchDoctors } from "../../../../features/intake/api";
import { putRecord, recordBy, recordText } from "../../../../features/reference/records";
import { fetchDefinitions } from "../../../../features/workflows/api";
import { fetchBranches } from "../../../../features/workspace/api";
import { guarded } from "../../../../lib/access";
import { Card, DataGrid, Dialog, FormGrid, LoadState, SelectField, StatusChip, TextArea, TextField, useClassicAccess, type GridColumn } from "../../../components";
import "../admin.css";
import { useAdminAction, useTenantId, words } from "../shared";
import { recordsKey, useRecordRow, useRecords } from "../other/RecordGrid";

/**
 * The old Billing Module Setup: the billing triggering workflow, the "Billing Missing
 * Configuration" cards, and the "Billing Scrubbing Configuration" grid with its "Edit
 * Validation Error" popup. The scrub checks, how strictly each is applied and its own
 * message are the billing settings; the triggering workflow status and each check's
 * description are setup records. Missing configuration is worked out from the branches
 * (NPI, tax id, taxonomy), the doctors (NPI) and the payers (claim route).
 */

const key = (tenantId: string) => ["classic", "admin", "billing-config", tenantId];

export const fetchBillingConfig = (tenantId: string) =>
  guarded("billing.see", "the billing setup", async () => {
    const [settings, checks] = await Promise.all([
      getBillingSettingsApiV1TenantsTenantIdBillingSettingsGet(tenantId),
      listBillingScrubChecksApiV1TenantsTenantIdBillingScrubChecksGet(tenantId),
    ]);
    return { settings, checks: checks.checks };
  });

export const saveBillingConfig = (tenantId: string, settings: BillingSettingsModel) =>
  guarded("billing.settings.change", "changing the billing setup", () => saveBillingSettingsApiV1TenantsTenantIdBillingSettingsPut(tenantId, settings));

/** How strictly a check is applied. The check's own severity applies when none is set. */
const LEVELS = [
  { value: "error", label: "Error" },
  { value: "warning", label: "Warning" },
  { value: "off", label: "Off" },
];

interface CheckRow extends BillingCheckModel {
  applied: string;
  message: string;
  description: string;
}

export function BillingConfigPage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const config = useQuery({ queryKey: key(tenantId), queryFn: () => fetchBillingConfig(tenantId) });
  const notes = useRecords("billing", "scrub_notes");
  const [editing, setEditing] = useState<CheckRow | null>(null);
  const canChange = access.canWrite("billing.settings.change");
  const overrides = (config.data?.settings.scrub_checks ?? {}) as Record<string, string>;
  const wording = (config.data?.settings.scrub_words ?? {}) as Record<string, string>;
  const rows: CheckRow[] = (config.data?.checks ?? []).map((check) => ({
    ...check,
    applied: overrides[check.key] ?? check.severity,
    message: wording[check.key] || check.label,
    description: recordText(recordBy(notes.data?.records, "check_key", check.key)?.values.description),
  }));

  const columns: GridColumn<CheckRow>[] = [
    {
      id: "status",
      header: "Status",
      value: (row) => (row.applied === "off" ? "Inactive" : "Active"),
      cell: (row) => <StatusChip status={row.applied === "off" ? "Inactive" : "Active"} />,
      width: 110,
    },
    { id: "key", header: "Error Code" },
    { id: "message", header: "Error Message" },
    { id: "description", header: "Error Description", sortable: false },
    { id: "applied", header: "Error Type", value: (row) => words(row.applied) },
    { id: "group", header: "Error Group", value: () => "Claim", hidden: true },
    { id: "module", header: "Error Module", value: () => "Billing", hidden: true },
    { id: "configured", header: "Is Configure", value: (row) => (overrides[row.key] || wording[row.key] ? "Yes" : "No") },
    { id: "created_by", header: "Created By", value: () => "", hidden: true },
    { id: "created_on", header: "Created On", value: () => "", hidden: true },
  ];

  return (
    <div className="ca-admin-page">
      <LoadState loading={config.isPending} error={config.error} onRetry={() => void config.refetch()}>
        <BillingSetup />
        <Card title="Billing Missing Configuration">
          <MissingConfiguration />
        </Card>
        <Card title="Billing Scrubbing Configuration">
          <DataGrid
            label="Billing Scrubbing Configuration"
            columns={columns}
            rows={rows}
            rowKey={(row) => row.key}
            onRowClick={canChange ? setEditing : undefined}
            storageKey="admin-billing-scrub"
            exportName="Billing Scrubbing Configuration"
          />
        </Card>
      </LoadState>
      {editing && config.data ? <EditCheckDialog row={editing} settings={config.data.settings} onClose={() => setEditing(null)} /> : null}
    </div>
  );
}

/** The workflow status that starts billing (a stage of the order workflows). */
function BillingSetup() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const setup = useRecordRow("billing", "setup");
  const definitions = useQuery({
    queryKey: ["classic", "admin", "workflow-definitions", tenantId],
    queryFn: () => fetchDefinitions(tenantId, { limit: 200 }).then((page) => page.rows.filter((row) => row.state !== "retired")),
  });
  const stages = new Map<string, string>();
  for (const definition of definitions.data ?? [])
    if (definition.state === "approved" && definition.record_type.includes("order")) for (const stage of definition.stages) stages.set(stage.key, stage.label);
  const canChange = access.canWrite("billing.settings.change") && access.canWrite("reference.lists.change");
  return (
    <Card title="Billing Setup">
      <FormGrid>
        <SelectField
          label="Billing Triggering Workflow Code"
          placeholder="Select"
          options={[...stages.entries()].map(([value, label]) => ({ value, label }))}
          value={recordText(setup.row?.values.trigger_stage)}
          disabled={!canChange || setup.busy}
          onChange={(event) => void setup.save({ trigger_stage: event.target.value || null })}
        />
      </FormGrid>
    </Card>
  );
}

/** The branches, doctors and payers a claim cannot be billed for yet. */
function MissingConfiguration() {
  const tenantId = useTenantId();
  const branches = useQuery({ queryKey: ["classic", "admin", "branches", tenantId], queryFn: () => fetchBranches(tenantId), retry: false });
  const doctors = useQuery({ queryKey: ["classic", "admin", "billing-doctors", tenantId], queryFn: () => fetchDoctors(tenantId, { limit: 200 }), retry: false });
  const payers = useQuery({ queryKey: ["classic", "admin", "billing-payers", tenantId], queryFn: () => fetchPayers(tenantId, { limit: 200 }), retry: false });
  const missingBranches = (branches.data ?? [])
    .filter((branch) => branch.active)
    .map((branch) => ({
      name: branch.name,
      missing: [!branch.npi && "NPI", !branch.tax_id_last4 && "Tax Id", !branch.taxonomy_code && "Taxonomy"].filter(Boolean).join(", "),
    }))
    .filter((row) => row.missing);
  const missingDoctors = (doctors.data?.doctors ?? [])
    .filter((doctor) => doctor.active && !doctor.npi)
    .map((doctor) => ({ name: [doctor.first_name, doctor.last_name].filter(Boolean).join(" "), missing: "NPI" }));
  const missingPayers = (payers.data?.rows ?? [])
    .filter((payer) => payer.active && !payer.route)
    .map((payer) => ({ name: payer.name, missing: "Claim route" }));
  const list = (title: string, rows: { name: string; missing: string }[], loading: boolean) => (
    <li>
      {title} {loading ? "" : `(${rows.length})`}
      {rows.length ? (
        <ul>
          {rows.slice(0, 50).map((row, index) => (
            <li key={`${row.name}-${index}`}>
              {row.name}: {row.missing}
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
  return (
    <ul>
      {list("Branches with missing config", missingBranches, branches.isPending)}
      {list("Physicians with missing config", missingDoctors, doctors.isPending)}
      {list("Insurance Providers with missing Billing config", missingPayers, payers.isPending)}
    </ul>
  );
}

function EditCheckDialog({ row, settings, onClose }: { row: CheckRow; settings: BillingSettingsModel; onClose: () => void }) {
  const tenantId = useTenantId();
  const { run, busy } = useAdminAction();
  const notes = useRecords("billing", "scrub_notes");
  const [level, setLevel] = useState(row.applied);
  const [message, setMessage] = useState(row.message);
  const [description, setDescription] = useState(row.description);
  const submit = () =>
    run(
      async () => {
        const words = { ...(settings.scrub_words ?? {}) };
        if (message.trim() && message.trim() !== row.label) words[row.key] = message.trim();
        else delete words[row.key];
        await saveBillingConfig(tenantId, {
          rental_cap_months: settings.rental_cap_months,
          scrub_checks: { ...(settings.scrub_checks ?? {}), [row.key]: level },
          scrub_words: words,
        });
        const existing = recordBy(notes.data?.records, "check_key", row.key);
        if (existing || description.trim())
          await putRecord(tenantId, "billing", "scrub_notes", existing, { values: { check_key: row.key, description: description.trim() } });
      },
      "Validation error saved successfully.",
      { refresh: [key(tenantId), recordsKey(tenantId, "billing", "scrub_notes")], after: onClose },
    );
  return (
    <Dialog
      title="Edit Validation Error"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void submit()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Error Message" maxLength={300} value={message} onChange={(event) => setMessage(event.target.value)} />
        <SelectField label="Error Type" options={LEVELS} value={level} onChange={(event) => setLevel(event.target.value)} />
      </FormGrid>
      <TextArea label="Error Description" maxLength={1000} value={description} onChange={(event) => setDescription(event.target.value)} />
    </Dialog>
  );
}
