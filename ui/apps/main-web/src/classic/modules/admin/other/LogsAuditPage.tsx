import { auditApiV1AdminAuditGet, type AuditResponse } from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { fetchRemittances, type Remittance } from "../../../../features/billing/api";
import { DEVICE_STATUS, fetchDevices, type Device } from "../../../../features/compliance/api";
import { fetchInbound, type Inbound } from "../../../../features/integrations/api";
import { fetchBranches } from "../../../../features/workspace/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, DateField, Tabs, useGridQuery, type GridColumn } from "../../../components";
import "../admin.css";
import { GridButtons, formatDate, formatDateTime, useTenantId, words } from "../shared";

/**
 * The old "Logs & Audit" page: tabs Admin Audit, Device Transaction Log, HL7 Log,
 * EDI Import and Compliance BOT Log. Admin Audit reads the platform audit (staff only:
 * others see the API's refusal); HL7 Log reads the integrations module's messages in; the
 * device log is the monitored devices whose device data failed; EDI Import is billing's
 * remittances (835) received; the compliance bot log is the devices read from a maker.
 */
export function LogsAuditPage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Logs & Audit"
        items={[
          { id: "audit", label: "Admin Audit", content: <AdminAudit /> },
          { id: "device", label: "Device Transaction Log", content: <DeviceLog /> },
          { id: "hl7", label: "HL7 Log", content: <Hl7Log /> },
          { id: "edi", label: "EDI Import", content: <EdiImports /> },
          { id: "bot", label: "Compliance BOT Log", content: <ComplianceBotLog /> },
        ]}
      />
    </div>
  );
}

function AdminAudit() {
  const { query, onQueryChange } = useGridQuery();
  const audit = useQuery({
    queryKey: ["classic", "admin", "audit", query.offset, query.limit],
    queryFn: () => auditApiV1AdminAuditGet({ offset: query.offset, limit: query.limit }),
    retry: false,
  });
  const columns: GridColumn<AuditResponse>[] = [
    { id: "subject", header: "Event Page" },
    { id: "action", header: "Event Type", value: (row) => words(row.action) },
    { id: "field", header: "Field Name", value: () => "" },
    { id: "old", header: "Old Value", value: () => "" },
    { id: "reason", header: "New Value" },
    { id: "actor_email", header: "Created By" },
    { id: "occurred_at", header: "Created On", value: (row) => formatDateTime(row.occurred_at) },
  ];
  return (
    <DataGrid
      label="Admin audit"
      columns={columns}
      rows={audit.data?.items ?? []}
      total={audit.data?.total}
      query={query}
      onQueryChange={onQueryChange}
      loading={audit.isPending}
      error={audit.error ? messageOf(audit.error) : undefined}
      rowKey={(row) => row.id}
    />
  );
}

function Hl7Log() {
  const tenantId = useTenantId();
  const { query, onQueryChange } = useGridQuery();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const messages = useQuery({
    queryKey: ["classic", "admin", "hl7", tenantId, query.offset, query.limit, from, to],
    queryFn: () => fetchInbound(tenantId, { offset: query.offset, limit: query.limit, received_from: from, received_to: to }),
  });
  const columns: GridColumn<Inbound>[] = [
    { id: "first", header: "First Name", value: () => "" },
    { id: "last", header: "Last Name", value: () => "" },
    { id: "status", header: "Status Code", value: (row) => words(row.status) },
    { id: "kind", header: "Message Code", value: (row) => row.kind.toUpperCase() },
    { id: "company", header: "Company Name", value: () => "" },
    { id: "status_reason", header: "Error Message" },
    { id: "received_at", header: "Created On", value: (row) => formatDateTime(row.received_at) },
    { id: "file", header: "FileName", value: () => "" },
    { id: "external_id", header: "Message Control Id" },
  ];
  return (
    <>
      <GridButtons>
        <DateField label="From Date" value={from} onChange={(event) => setFrom(event.target.value)} />
        <DateField label="To Date" value={to} onChange={(event) => setTo(event.target.value)} />
        <button
          type="button"
          className="cc-btn cc-btn-stroked"
          onClick={() => {
            setFrom("");
            setTo("");
          }}
        >
          Clear
        </button>
      </GridButtons>
      <DataGrid
        label="HL7 log"
        columns={columns}
        rows={messages.data?.rows ?? []}
        total={messages.data?.total}
        query={query}
        onQueryChange={onQueryChange}
        loading={messages.isPending}
        error={messages.error ? messageOf(messages.error) : undefined}
        rowKey={(row) => row.id}
      />
    </>
  );
}

/** Devices whose data from the maker could not be read, with the reason. */
function DeviceLog() {
  const tenantId = useTenantId();
  const devices = useQuery({
    queryKey: ["classic", "admin", "device-log", tenantId],
    queryFn: () => fetchDevices(tenantId, { status: "error", limit: 500 }),
  });
  const columns: GridColumn<Device>[] = [
    { id: "status", header: "Status", value: (row) => DEVICE_STATUS[row.status] ?? words(row.status) },
    { id: "contact_id", header: "First Name", value: (row) => row.contact_id.slice(0, 8) },
    { id: "last", header: "Last Name", value: () => "" },
    { id: "maker", header: "File Name", value: (row) => row.maker || row.item_code },
    { id: "updated_at", header: "Log Date", value: (row) => formatDateTime(row.updated_at) },
    { id: "status_reason", header: "Error Message" },
  ];
  return (
    <DataGrid
      label="Device transactions"
      columns={columns}
      rows={devices.data?.rows ?? []}
      rowKey={(row) => row.id}
      loading={devices.isPending}
      error={devices.error ? messageOf(devices.error) : undefined}
    />
  );
}

/** The payers' remittance files (835) billing received, and whether each was posted. */
function EdiImports() {
  const tenantId = useTenantId();
  const { query, onQueryChange } = useGridQuery();
  const files = useQuery({
    queryKey: ["classic", "admin", "edi-imports", tenantId, query.offset, query.limit],
    queryFn: () => fetchRemittances(tenantId, { offset: query.offset, limit: query.limit }),
  });
  const columns: GridColumn<Remittance>[] = [
    { id: "status", header: "Status", value: (row) => words(row.status) },
    { id: "reference", header: "File Name" },
    { id: "source", header: "File Path", value: (row) => words(row.source) },
    { id: "type", header: "EDI Type", value: () => "835" },
    { id: "total", header: "Total Amount", value: (row) => (row.total_cents / 100).toFixed(2) },
    { id: "trace_number", header: "Trace Number" },
    { id: "paid_on", header: "Paid On", value: (row) => formatDate(row.paid_on) },
    { id: "received_at", header: "Process Start", value: (row) => formatDateTime(row.received_at) },
    { id: "posted_at", header: "Process End", value: (row) => formatDateTime(row.posted_at) },
    { id: "created", header: "Created On", value: (row) => formatDateTime(row.received_at) },
    { id: "note", header: "Comments" },
  ];
  return (
    <DataGrid
      label="EDI imports"
      columns={columns}
      rows={files.data?.rows ?? []}
      total={files.data?.total}
      query={query}
      onQueryChange={onQueryChange}
      loading={files.isPending}
      error={files.error ? messageOf(files.error) : undefined}
      rowKey={(row) => row.id}
    />
  );
}

/** The devices whose usage is read from the maker's system (the compliance bot). */
function ComplianceBotLog() {
  const tenantId = useTenantId();
  const devices = useQuery({ queryKey: ["classic", "admin", "bot-log", tenantId], queryFn: () => fetchDevices(tenantId, { limit: 500 }) });
  const branches = useQuery({ queryKey: ["classic", "admin", "branches", tenantId], queryFn: () => fetchBranches(tenantId) });
  const branchName = new Map((branches.data ?? []).map((branch) => [branch.id, branch.name]));
  const columns: GridColumn<Device>[] = [
    { id: "contact_id", header: "Patient Name", value: (row) => row.contact_id.slice(0, 8) },
    { id: "dob", header: "DOB", value: () => "" },
    { id: "source", header: "Legacy ID", value: (row) => (row.source === "legacy" ? row.id.slice(0, 8) : "") },
    { id: "branch", header: "Branch Office", value: (row) => (row.branch_id ? (branchName.get(row.branch_id) ?? "") : "") },
    { id: "setup_on", header: "Setup Date", value: (row) => formatDate(row.setup_on) },
    { id: "type", header: "Compliance Type", value: (row) => (row.long_term_since ? "Long Term" : "Initial") },
    { id: "maker", header: "Manufacturer" },
    { id: "order_id", header: "Order #", value: (row) => row.order_id.slice(0, 8) },
    { id: "status", header: "Status", value: (row) => DEVICE_STATUS[row.status] ?? words(row.status) },
    { id: "fetched_through", header: "Created On", value: (row) => formatDate(row.fetched_through ?? row.created_at) },
  ];
  return (
    <DataGrid
      label="Compliance bot log"
      columns={columns}
      rows={(devices.data?.rows ?? []).filter((row) => row.connected)}
      rowKey={(row) => row.id}
      loading={devices.isPending}
      error={devices.error ? messageOf(devices.error) : undefined}
    />
  );
}
