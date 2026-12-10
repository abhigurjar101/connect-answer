import {
  auditApiV1AdminAuditGet,
  modulesApiV1TenantsTenantIdModulesGet,
  setModuleApiV1AdminTenantsTenantIdModulesModuleKeyPut,
  type AuditResponse,
  type IntegrationsMailboxModel,
  type TenantModuleResponse,
} from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { fetchMailboxes } from "../../../../features/integrations/adminApi";
import { putRecord, recordBy } from "../../../../features/reference/records";
import { messageOf } from "../../../../lib/api";
import { Checkbox, DataGrid, Dialog, LoadState, SelectField, StatusChip, TextArea, useClassicAccess, useGridQuery, type GridColumn } from "../../../components";
import "../admin.css";
import { GridButtons, formatDateTime, useAdminAction, useTenantId } from "../shared";
import { RecordGrid, recordsKey, useRecords } from "../other/RecordGrid";

type Mailbox = IntegrationsMailboxModel;

/**
 * Three small Super Admin Function lists: CA Audit Setup (the audit trail, with each
 * event's Audit flag as a setup record), Tenant Feature (which modules the organization
 * has) and Incoming Email (the email providers as a setup record list, and the staff
 * mailboxes the mail is read from).
 */

/* ---------- CA Audit Setup ---------- */

/** The old "CA Audit Setup" grid: Main Tab, Event Name, Field Name, Created On, Action. The
 *  new API's audit trail is the platform staff's; anyone else sees the API's refusal. */
export function AuditSetupPage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const flags = useRecords("platform", "audit_fields");
  const eventOf = (row: AuditResponse) => `${row.subject}/${row.action}`;
  const flagOf = (row: AuditResponse) => recordBy(flags.data?.records, "event", eventOf(row));
  const toggle = (row: AuditResponse, audited: boolean) =>
    void action.run(() => putRecord(tenantId, "platform", "audit_fields", flagOf(row), { values: { event: eventOf(row).slice(0, 300), audited } }), "Saved successfully.", {
      refresh: [recordsKey(tenantId, "platform", "audit_fields")],
    });
  const { query, onQueryChange } = useGridQuery();
  const audit = useQuery({
    queryKey: ["classic", "admin", "audit", query.offset, query.limit],
    queryFn: () => auditApiV1AdminAuditGet({ offset: query.offset, limit: Math.min(query.limit, 100) }),
  });
  const columns: GridColumn<AuditResponse>[] = [
    { id: "subject", header: "Main Tab", sortable: false, filter: false },
    { id: "action", header: "Event Name", sortable: false, filter: false },
    { id: "reason", header: "Field Name", sortable: false, filter: false },
    { id: "occurred_at", header: "Created On", value: (row) => formatDateTime(row.occurred_at), sortable: false, filter: false },
    { id: "actor_email", header: "Created By", sortable: false, filter: false, hidden: true },
    { id: "act", header: "Action", value: () => "", sortable: false, filter: false,       cell: (row) => (
        <Checkbox
          label="Audit"
          aria-label="Audit this field"
          checked={flagOf(row)?.values.audited !== false}
          disabled={!access.canWrite("reference.lists.change") || action.busy}
          onChange={(event) => toggle(row, event.target.checked)}
        />
      ),
    },
  ];
  return (
    <div className="ca-admin-page">
      <DataGrid
        label="CA Audit Setup"
        columns={columns}
        rows={audit.data?.items ?? []}
        total={audit.data?.total}
        query={query}
        onQueryChange={onQueryChange}
        loading={audit.isPending}
        error={audit.error ? messageOf(audit.error) : undefined}
        rowKey={(row) => row.id}
        exportName="CA Audit Setup"
      />
    </div>
  );
}

/* ---------- Tenant Feature ---------- */

const modulesKey = (tenantId: string) => ["classic", "admin", "modules", tenantId];

/** The old "Tenant Feature" list: each feature, its module and whether it is live. Turning
 *  a module on or off is a platform staff action; the API refuses anyone else. */
export function FeaturePage() {
  const tenantId = useTenantId();
  const modules = useQuery({ queryKey: modulesKey(tenantId), queryFn: () => modulesApiV1TenantsTenantIdModulesGet(tenantId) });
  const [switching, setSwitching] = useState<TenantModuleResponse | null>(null);
  const [adding, setAdding] = useState(false);
  const off = (modules.data ?? []).filter((row) => !row.enabled);
  const columns: GridColumn<TenantModuleResponse>[] = [
    { id: "description", header: "Feature Description", value: (row) => row.description || row.name },
    { id: "name", header: "Module" },
    {
      id: "enabled",
      header: "Status",
      value: (row) => (row.enabled ? "Active" : "Inactive"),
      cell: (row) => <StatusChip status={row.enabled ? "Active" : "Inactive"} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
    },
    { id: "live", header: "Feature Live Date", value: () => "", sortable: false, filter: false },
    {
      id: "action",
      header: "Action",
      value: () => "",
      sortable: false,
      filter: false,
      cell: (row) => (
        <button type="button" className="ca-admin-link" onClick={() => setSwitching(row)}>
          {row.enabled ? "Turn off" : "Turn on"}
        </button>
      ),
    },
  ];
  return (
    <div className="ca-admin-page">
      <LoadState loading={modules.isPending} error={modules.error} onRetry={() => void modules.refetch()}>
        <DataGrid
          label="Tenant Feature"
          columns={columns}
          rows={modules.data ?? []}
          rowKey={(row) => row.key}
          storageKey="admin-feature"
          exportName="Tenant Feature"
          toolbar={
            <GridButtons>
              <button type="button" className="cc-btn" disabled={!off.length} onClick={() => setAdding(true)}>
                Add Feature
              </button>
            </GridButtons>
          }
        />
      </LoadState>
      {switching ? <SwitchModuleDialog module={switching} onClose={() => setSwitching(null)} /> : null}
      {adding ? <SwitchModuleDialog choices={off} onClose={() => setAdding(false)} /> : null}
    </div>
  );
}

/** Turns one module on or off; with `choices` ("Add Feature") the module is picked from the
 *  ones still off. */
function SwitchModuleDialog({ module, choices, onClose }: { module?: TenantModuleResponse; choices?: TenantModuleResponse[]; onClose: () => void }) {
  const tenantId = useTenantId();
  const { run, busy } = useAdminAction();
  const [reason, setReason] = useState("");
  const [picked, setPicked] = useState("");
  const [error, setError] = useState("");
  const target = module ?? choices?.find((item) => item.key === picked);
  const turnOn = !target?.enabled;
  const save = () => {
    if (!target) return setError("Feature is Required");
    void run(() => setModuleApiV1AdminTenantsTenantIdModulesModuleKeyPut(tenantId, target.key, { enabled: turnOn, reason: reason.trim() }), "Feature saved successfully.", {
      refresh: [modulesKey(tenantId)],
      after: onClose,
    });
  };
  return (
    <Dialog
      title={module ? `${turnOn ? "Turn on" : "Turn off"} ${module.name}` : "Add Feature"}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={save}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      {choices ? (
        <SelectField
          label="Feature"
          required
          placeholder="Select"
          options={choices.map((item) => ({ value: item.key, label: item.description || item.name }))}
          value={picked}
          error={error}
          onChange={(event) => setPicked(event.target.value)}
        />
      ) : null}
      <TextArea label="Reason" value={reason} maxLength={600} onChange={(event) => setReason(event.target.value)} />
    </Dialog>
  );
}

/* ---------- Incoming Email ---------- */

/** The old "Incoming Email" list (Status, Email Provider Name, Attachment Size, SMTP Host,
 *  SMTP Port) and its "Email Provider" form, kept as a setup record list. The mail the
 *  organization actually reads comes in through its staff mailboxes (Integrations >
 *  Mailboxes), shown under the list with the API's own word on whether they are set up. */
export function IncomingEmailPage() {
  const tenantId = useTenantId();
  const mailboxes = useQuery({ queryKey: ["classic", "admin", "mailboxes", tenantId], queryFn: () => fetchMailboxes(tenantId), retry: false });
  const columns: GridColumn<Mailbox>[] = [
    { id: "enabled", header: "Status", value: (row) => (row.enabled ? "Active" : "Inactive"), cell: (row) => <StatusChip status={row.enabled ? "Active" : "Inactive"} /> },
    { id: "address", header: "Mailbox" },
    { id: "purpose_label", header: "Read For" },
    { id: "folder", header: "Folder", value: (row) => row.folder || "Inbox" },
    { id: "checked_at", header: "Last Checked", value: (row) => (row.checked_at ? formatDateTime(row.checked_at) : "") },
  ];
  return (
    <div className="ca-admin-page">
      <RecordGrid
        owner="messaging"
        listKey="email_providers"
        label="Incoming Email"
        columns={["Status", "Email Provider Name", "Attachment Size", "SMTP Host", "SMTP Port", "Action"]}
        addLabel="Add Email Provider"
        dialogTitle="Email Provider"
      />
      <h3 className="ca-admin-section-title">Mailboxes</h3>
      {mailboxes.data && !mailboxes.data.app_set_up ? (
        <div className="cc-alert" data-tone="info" role="note">
          {mailboxes.data.needs_owner_account}
        </div>
      ) : null}
      <DataGrid
        label="Mailboxes"
        columns={columns}
        rows={mailboxes.data?.mailboxes ?? []}
        rowKey={(row) => row.id}
        loading={mailboxes.isPending}
        error={mailboxes.error ? messageOf(mailboxes.error) : undefined}
      />
    </div>
  );
}

