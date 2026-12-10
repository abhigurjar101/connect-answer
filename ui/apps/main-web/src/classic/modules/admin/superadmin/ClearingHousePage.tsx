import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  addConnection,
  connectionInput,
  connectionProblem,
  fetchConnections,
  saveConnection,
  type Connection,
  type ConnectionInput,
} from "../../../../features/integrations/api";
import { Checkbox, DataGrid, Dialog, FormGrid, LoadState, StatusChip, TextField, useClassicAccess, type GridColumn } from "../../../components";
import "../admin.css";
import { GridButtons, useAdminAction, useTenantId } from "../shared";

/**
 * The old Clearing House Setup: the clearing house list and the add/edit form (contact,
 * use, ISA settings, EDI codes, EDI web services). A clearing house is kept as an
 * integration connection with the adapter `clearing_house`; every field but the passwords
 * is a connection setting. Passwords live in the secret store, named by the connection's
 * secret reference, so the two password fields are not typed here.
 */

export const CLEARING_HOUSE_ADAPTER = "clearing_house";
const key = (tenantId: string) => ["classic", "admin", "clearing-houses", tenantId];

interface Field {
  key: string;
  label: string;
  placeholder?: string;
  /** A password: kept in the secret store, never typed here. */
  secret?: boolean;
}

const CONTACT: Field[] = [
  { key: "display_name", label: "Clearing House Display Name" },
  { key: "edi_contact_name", label: "EDI Contact Name" },
  { key: "edi_contact_fax", label: "EDI Contact Fax", placeholder: "xxx-xxx-xxxx" },
];

const ISA: Field[] = [
  { key: "isa02_user_id", label: "User ID - ISA02" },
  { key: "isa04", label: "Password - ISA04", secret: true },
  { key: "isa05", label: "ISA05" },
  { key: "isa06_submitter_id", label: "Submitter ID - ISA06" },
  { key: "isa07", label: "ISA07" },
  { key: "isa08_receiver_id", label: "Receiver ID - ISA08" },
  { key: "gs02_sender_code", label: "GS02 Application Sender’s Code" },
  { key: "gs03_receiver_code", label: "GS03 Application Receivers’s Code" },
  { key: "loop_1000a_submitter_id", label: "Loop 1000 A Submitter ID" },
  { key: "sender_code", label: "Sender Code" },
  { key: "receiver_code", label: "Receiver Code" },
  { key: "component_separator", label: "Comp. Element Separator" },
  { key: "element_separator", label: "Element Separator" },
  { key: "segment_terminator", label: "Segment Terminator" },
  { key: "repeater_identifier", label: "Repeater Identifier" },
  { key: "version_id", label: "Trans. Version ID" },
  { key: "control_standard_id", label: "Control Std ID" },
];

const EDI_CODES: Field[] = [
  { key: "billing_provider_code", label: "Bill. Provider Code" },
  { key: "subscriber_code", label: "Subscriber Code" },
  { key: "patient_code", label: "Patient Code" },
  { key: "transaction_code", label: "Transaction Code" },
  { key: "relationship_code", label: "Relationship Code" },
  { key: "pos_qualifier", label: "POS Qualifier" },
  { key: "date_qualifier", label: "Date Qualifier" },
  { key: "entity_sender", label: "Entity Sender" },
  { key: "entity_receiver", label: "Entity Receiver" },
  { key: "entity_bill_provider", label: "Bill Provider" },
  { key: "entity_payto_provider", label: "Payto Provider" },
  { key: "entity_subscriber", label: "Subscriber" },
  { key: "entity_payer", label: "Payer" },
  { key: "entity_patient", label: "Patient" },
  { key: "entity_rendering_provider", label: "Rendering Provider" },
  { key: "entity_referring_provider", label: "Reffering Provider" },
  { key: "entity_service_locator", label: "Service Locator" },
];

const WEB: Field[] = [
  { key: "web_url", label: "URL" },
  { key: "web_user_name", label: "User Name" },
  { key: "web_password", label: "Password", secret: true },
  { key: "upload_path", label: "Upload Path" },
  { key: "download_path", label: "Download Path" },
  { key: "move_path", label: "Move Path" },
  { key: "port", label: "Port" },
  { key: "file_extension", label: "File Extension" },
  { key: "edi_prefix", label: "EDI Prefix" },
];

const USES = [
  { value: "eligibility", label: "Only Eligibility" },
  { value: "billing", label: "Only Billing" },
  { value: "both", label: "Both" },
];

const setting = (connection: Connection, name: string) => String((connection.settings as Record<string, unknown>)[name] ?? "");

export function ClearingHousePage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const [editing, setEditing] = useState<Connection | "new" | null>(null);
  const houses = useQuery({
    queryKey: key(tenantId),
    queryFn: () => fetchConnections(tenantId, { limit: 200 }).then((page) => page.rows.filter((row) => row.adapter === CLEARING_HOUSE_ADAPTER)),
  });
  const canChange = access.canWrite("integrations.settings.change");

  const columns: GridColumn<Connection>[] = [
    { id: "id", header: "Clearing House ID", value: (row) => row.id.slice(0, 8) },
    { id: "name", header: "Clearing House Name" },
    { id: "display_name", header: "Clearing House Display Name", value: (row) => setting(row, "display_name") },
    {
      id: "active",
      header: "Status",
      value: (row) => (row.active ? "Active" : "Inactive"),
      cell: (row) => <StatusChip status={row.active ? "Active" : "Inactive"} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
    },
  ];

  return (
    <div className="ca-admin-page">
      <LoadState loading={houses.isPending} error={houses.error} onRetry={() => void houses.refetch()}>
        <DataGrid
          label="Clearing Houses"
          columns={columns}
          rows={houses.data ?? []}
          rowKey={(row) => row.id}
          onRowClick={canChange ? (row) => setEditing(row) : undefined}
          storageKey="admin-clearing-house"
          exportName="Clearing House Setup"
          toolbar={
            canChange ? (
              <GridButtons>
                <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                  Add Clearing House
                </button>
              </GridButtons>
            ) : null
          }
        />
      </LoadState>
      {editing ? <ClearingHouseDialog house={editing === "new" ? null : editing} onClose={() => setEditing(null)} /> : null}
    </div>
  );
}

const blank = (): ConnectionInput => ({
  name: "",
  kind: "other",
  direction: "both",
  active: true,
  adapter: CLEARING_HOUSE_ADAPTER,
  settings: { use: "both" },
  secret_ref: "",
  subscriptions: [],
});

function ClearingHouseDialog({ house, onClose }: { house: Connection | null; onClose: () => void }) {
  const tenantId = useTenantId();
  const { run, busy } = useAdminAction();
  const [input, setInput] = useState<ConnectionInput>(() => (house ? connectionInput(house) : blank()));
  const [problem, setProblem] = useState("");
  const settings = (input.settings ?? {}) as Record<string, string>;
  const set = (name: string, value: string) => setInput({ ...input, settings: { ...settings, [name]: value } });

  const field = (item: Field) =>
    item.secret ? (
      <TextField
        key={item.key}
        label={item.label}
        type="password"
        value={input.secret_ref ? "********" : ""}
        readOnly
        hint={input.secret_ref ? `Kept in the secret store under ${input.secret_ref}` : "Kept in the secret store: fill in the Secret Reference below"}
      />
    ) : (
      <TextField key={item.key} label={item.label} placeholder={item.placeholder} value={settings[item.key] ?? ""} maxLength={200} onChange={(event) => set(item.key, event.target.value)} />
    );

  const submit = async () => {
    const cleaned: ConnectionInput = { ...input, settings: Object.fromEntries(Object.entries(settings).filter(([, value]) => String(value).trim())) };
    const why = connectionProblem(cleaned);
    setProblem(why);
    if (why) return;
    await run(() => (house ? saveConnection(tenantId, house.id, cleaned) : addConnection(tenantId, cleaned)), "Clearing house saved successfully.", {
      refresh: [key(tenantId)],
      after: onClose,
    });
  };

  return (
    <Dialog
      title="Clearing House Setup"
      onClose={onClose}
      width={1000}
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
      {problem ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {problem}
        </div>
      ) : null}
      <FormGrid>
        <TextField label="Clearing House Name" required value={input.name} maxLength={120} onChange={(event) => setInput({ ...input, name: event.target.value })} />
        {CONTACT.map(field)}
        <Checkbox label="Active" checked={input.active ?? false} onChange={(event) => setInput({ ...input, active: event.target.checked })} />
      </FormGrid>
      <div role="radiogroup" aria-label="Use" className="ca-admin-buttons">
        {USES.map((use) => (
          <label key={use.value} className="cc-check">
            <input type="radio" name="clearing-house-use" checked={(settings.use ?? "both") === use.value} onChange={() => set("use", use.value)} />
            <span>{use.label}</span>
          </label>
        ))}
      </div>
      <h3 className="ca-admin-section-title">ISA Settings</h3>
      <FormGrid>{ISA.map(field)}</FormGrid>
      <h3 className="ca-admin-section-title">EDI Codes</h3>
      <FormGrid>{EDI_CODES.map(field)}</FormGrid>
      <h3 className="ca-admin-section-title">EDI Web Services</h3>
      <FormGrid>
        {WEB.map(field)}
        <TextField label="Secret Reference" hint="The name of the passwords in the secret store" value={input.secret_ref ?? ""} maxLength={127} onChange={(event) => setInput({ ...input, secret_ref: event.target.value })} />
      </FormGrid>
    </Dialog>
  );
}
