import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { addPayer, savePayer, type Payer } from "../../../../features/coverage/api";
import { fetchCatalogue } from "../../../../features/eligibility/api";
import {
  Card,
  Checkbox,
  DataGrid,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  Tabs,
  TextField,
  useClassicAccess,
  useGridQuery,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { activeLabel, formatDate, GridButtons, useAdminAction, useTenantId } from "../shared";
import {
  addEligibilityPayer,
  fetchEligibilitySettings,
  listLabel,
  listOptions,
  saveEligibilitySetting,
  useOwnerLists,
  type EligibilitySetting,
  type PayerDetails,
} from "./api";
import { usePayers } from "./common";
import { billingPayerOf, payerInput } from "./InsuranceProviderListPage";

/**
 * The old Insurance Payer page (payer management) and its tabs: "Insurance Payer" (the
 * payers the eligibility provider reaches, plus the organization's own, with its payer type
 * and search options for each) and "Billing Payer" (the payers claims are billed to, with
 * their clearing house payer id and EDI setup).
 */
export function PayerManagementPage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Insurance Payer"
        items={[
          { id: "eligibility", label: "Insurance Payer", content: <EligibilityPayers /> },
          { id: "billing", label: "Billing Payer", content: <BillingPayers /> },
        ]}
      />
    </div>
  );
}

interface EligibilityRow {
  payer_id: string;
  name: string;
  active: boolean;
  own: boolean;
  refreshed_at: string | null;
  setting: EligibilitySetting | null;
}

function EligibilityPayers() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const lists = useOwnerLists(tenantId, "coverage");
  const { query, onQueryChange } = useGridQuery();
  const [idText, setIdText] = useState("");
  const [description, setDescription] = useState("");
  const [open, setOpen] = useState<EligibilityRow | "new" | null>(null);
  const canWrite = access.canWrite("coverage.eligibility.settings.change");
  const q = (query.filters.name || query.filters.payer_id || description || idText).trim();
  const page = useQuery({
    queryKey: ["classic", "admin", "eligibility-payers", tenantId, q, query.offset, query.limit],
    queryFn: () => fetchCatalogue(tenantId, { q: q || undefined, offset: query.offset, limit: Math.min(query.limit, 100) }),
  });
  const settings = useQuery({
    queryKey: ["classic", "admin", "eligibility-settings", tenantId],
    queryFn: () => fetchEligibilitySettings(tenantId),
  });
  const provider = page.data?.connected ? "Connected" : "Not connected";
  const byId = new Map((settings.data ?? []).map((setting) => [setting.payer_id, setting]));
  const text = q.toLowerCase();
  const own: EligibilityRow[] =
    query.offset === 0
      ? (settings.data ?? [])
          .filter((setting) => setting.own && (!text || setting.payer_id.toLowerCase().includes(text) || setting.name.toLowerCase().includes(text)))
          .map((setting) => ({ payer_id: setting.payer_id, name: setting.name, active: setting.active, own: true, refreshed_at: null, setting }))
      : [];
  const catalogue: EligibilityRow[] = (page.data?.rows ?? [])
    .filter((row) => !byId.get(row.payer_id)?.own)
    .map((row) => {
      const setting = byId.get(row.payer_id) ?? null;
      return {
        payer_id: row.payer_id,
        name: row.name,
        active: setting ? setting.active : row.eligibility !== false,
        own: false,
        refreshed_at: row.refreshed_at,
        setting,
      };
    });
  const columns: GridColumn<EligibilityRow>[] = [
    {
      id: "status",
      header: "Status",
      sortable: false,
      filter: false,
      value: (row) => activeLabel(row.active),
      cell: (row) => <StatusChip status={activeLabel(row.active)} />,
      width: 100,
    },
    { id: "payer_id", header: "Payer ID", sortable: false },
    { id: "name", header: "Description", sortable: false },
    { id: "type", header: "Payer Type", value: (row) => listLabel(lists.data, "payer_type", row.setting?.payer_type), sortable: false, filter: false },
    { id: "provider", header: "Eligibility Provider", value: (row) => (row.own ? "Organization" : provider), sortable: false, filter: false },
    { id: "refreshed", header: "Refreshed On", value: (row) => formatDate(row.refreshed_at), sortable: false, filter: false, hidden: true },
  ];
  return (
    <div className="ca-admin-page" style={{ padding: 0 }}>
      <Card>
        <FormGrid>
          <TextField label="Payer ID" value={idText} onChange={(e) => setIdText(e.target.value)} />
          <TextField label="Description" value={description} onChange={(e) => setDescription(e.target.value)} />
          <div className="ca-admin-actions">
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              onClick={() => {
                setIdText("");
                setDescription("");
              }}
            >
              Clear
            </button>
          </div>
        </FormGrid>
      </Card>
      <DataGrid
        label="Insurance Payer"
        columns={columns}
        rows={[...own, ...catalogue]}
        total={page.data ? page.data.total + own.length : undefined}
        query={query}
        onQueryChange={onQueryChange}
        loading={page.isPending}
        error={page.error ? <LoadState error={page.error} /> : undefined}
        rowKey={(row) => `${row.own ? "own" : "eligibility"}:${row.payer_id}`}
        onRowClick={setOpen}
        pageSizes={[10, 25, 50, 100]}
        toolbar={
          canWrite ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setOpen("new")}>
                Add Insurance Payer
              </button>
            </GridButtons>
          ) : null
        }
      />
      {open ? <EligibilityPayerDialog row={open === "new" ? null : open} provider={provider} canWrite={canWrite} onClose={() => setOpen(null)} /> : null}
    </div>
  );
}

function EligibilityPayerDialog({ row, provider, canWrite, onClose }: { row: EligibilityRow | null; provider: string; canWrite: boolean; onClose: () => void }) {
  const tenantId = useTenantId();
  const lists = useOwnerLists(tenantId, "coverage");
  const { run, busy } = useAdminAction();
  const [payerId, setPayerId] = useState(row?.payer_id ?? "");
  const [name, setName] = useState(row?.name ?? "");
  const [payerType, setPayerType] = useState(row?.setting?.payer_type ?? "");
  const [patientSearch, setPatientSearch] = useState(row?.setting?.patient_search ?? "");
  const [providerSearch, setProviderSearch] = useState(row?.setting?.provider_search ?? "");
  const [active, setActive] = useState(row?.active ?? true);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const nameEditable = !row || row.own;
  const save = async () => {
    const found: Record<string, string> = {};
    if (!row && !payerId.trim()) found.payerId = "Payer ID is Required";
    if (nameEditable && !name.trim()) found.name = "Description is Required";
    setErrors(found);
    if (Object.keys(found).length) return;
    const body = { name: nameEditable ? name.trim() : "", payer_type: payerType, patient_search: patientSearch, provider_search: providerSearch, active };
    await run(
      () => (row ? saveEligibilitySetting(tenantId, row.payer_id, body) : addEligibilityPayer(tenantId, payerId.trim().toUpperCase(), body)),
      row ? "Insurance Payer updated successfully." : "Insurance Payer added successfully.",
      { refresh: [["classic", "admin", "eligibility-settings", tenantId]], after: onClose },
    );
  };
  return (
    <Dialog
      title="Eligibility Payer"
      onClose={onClose}
      actions={
        <>
          {canWrite ? (
            <button type="button" className="cc-btn" disabled={busy} onClick={() => void save()}>
              {row ? "Update" : "Save"}
            </button>
          ) : null}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            {canWrite ? "Cancel" : "Close"}
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Payer ID" required={!row} readOnly={Boolean(row)} maxLength={40} value={payerId} onChange={(e) => setPayerId(e.target.value)} error={errors.payerId} />
        <TextField label="Description" required={nameEditable} readOnly={!nameEditable} maxLength={200} value={name} onChange={(e) => setName(e.target.value)} error={errors.name} />
        <SelectField label="Payer Type" options={listOptions(lists.data, "payer_type")} placeholder="Select" disabled={!canWrite} value={payerType} onChange={(e) => setPayerType(e.target.value)} />
        <TextField label="Eligibility Provider" readOnly value={!row || row.own ? "Organization" : provider} />
        <SelectField
          label="Patient Search Option"
          options={listOptions(lists.data, "eligibility_patient_search")}
          placeholder="Select"
          disabled={!canWrite}
          value={patientSearch}
          onChange={(e) => setPatientSearch(e.target.value)}
        />
        <SelectField
          label="Provider Search Option"
          options={listOptions(lists.data, "eligibility_provider_search")}
          placeholder="Select"
          disabled={!canWrite}
          value={providerSearch}
          onChange={(e) => setProviderSearch(e.target.value)}
        />
        <Checkbox label="Active" disabled={!canWrite} checked={active} onChange={(e) => setActive(e.target.checked)} />
      </FormGrid>
    </Dialog>
  );
}

function BillingPayers() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const payers = usePayers(tenantId);
  const [code, setCode] = useState("");
  const [description, setDescription] = useState("");
  const [editing, setEditing] = useState<Payer | "new" | null>(null);
  const canWrite = access.canWrite("coverage.change");
  const rows = (payers.data ?? []).filter(
    (payer) =>
      payer.payer_id.toLowerCase().includes(code.trim().toLowerCase()) && payer.name.toLowerCase().includes(description.trim().toLowerCase()),
  );
  const columns: GridColumn<Payer>[] = [
    {
      id: "status",
      header: "Status",
      value: (row) => activeLabel(row.active),
      cell: (row) => <StatusChip status={activeLabel(row.active)} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
      width: 100,
    },
    { id: "payer_id", header: "Code" },
    { id: "name", header: "Desription" },
    { id: "type", header: "PayerType", value: (row) => (row.medicare ? "Medicare" : "Commercial") },
    { id: "route", header: "Clearing House", value: billingPayerOf },
  ];
  return (
    <div className="ca-admin-page" style={{ padding: 0 }}>
      <Card>
        <FormGrid>
          <TextField label="Code" value={code} onChange={(e) => setCode(e.target.value)} />
          <TextField label="Description" value={description} onChange={(e) => setDescription(e.target.value)} />
          <div className="ca-admin-actions">
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              onClick={() => {
                setCode("");
                setDescription("");
              }}
            >
              Clear
            </button>
          </div>
        </FormGrid>
      </Card>
      <LoadState loading={payers.isPending} error={payers.error} onRetry={() => void payers.refetch()}>
        <DataGrid
          label="Billing Payer"
          columns={columns}
          rows={rows}
          rowKey={(row) => row.payer_id}
          onRowClick={canWrite ? (row) => setEditing(row) : undefined}
          storageKey="admin.billingPayer"
          exportName="billing-payer"
          toolbar={
            canWrite ? (
              <GridButtons>
                <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                  Add Billing Payer
                </button>
              </GridButtons>
            ) : null
          }
        />
      </LoadState>
      {editing ? <BillingPayerDialog payer={editing === "new" ? null : editing} onClose={() => setEditing(null)} /> : null}
    </div>
  );
}

const EDI_FLAGS: [keyof PayerDetails, string][] = [
  ["edi_837p", "837 Professonal"],
  ["edi_837i", "837 Institutional"],
  ["edi_835", "835 ERA"],
  ["primary_support", "Primary Ins Support"],
  ["secondary_support", "Secondary Ins Support"],
  ["tertiary_support", "Tertiary Ins Support"],
  ["professional_claim_sub", "Professional Claim Sub"],
  ["institutional_claim_sub", "Institutional Claim Sub"],
  ["edi_276", "276 Claim Status"],
];

function BillingPayerDialog({ payer, onClose }: { payer: Payer | null; onClose: () => void }) {
  const tenantId = useTenantId();
  const lists = useOwnerLists(tenantId, "coverage");
  const { run, busy } = useAdminAction();
  const [code, setCode] = useState(payer?.payer_id ?? "");
  const [name, setName] = useState(payer?.name ?? "");
  const [clearingHouse, setClearingHouse] = useState(payer ? billingPayerOf(payer) : "");
  const [type, setType] = useState(payer?.medicare ? "medicare" : "commercial");
  const [details, setDetails] = useState<PayerDetails>(payer?.details ?? {});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const text = (key: keyof PayerDetails) => (details[key] as string | undefined) ?? "";
  const setText = (key: keyof PayerDetails, value: string) => setDetails((current) => ({ ...current, [key]: value }));
  const save = async () => {
    const found: Record<string, string> = {};
    if (!payer && !code.trim()) found.code = "Code is Required";
    if (!name.trim()) found.name = "Description is Required";
    setErrors(found);
    if (Object.keys(found).length) return;
    const routeIds = { ...(payer?.route_ids ?? {}), claims: clearingHouse.trim() };
    const change = { name: name.trim(), medicare: type === "medicare", route_ids: routeIds, details };
    await run(
      () =>
        payer
          ? savePayer(tenantId, payer.payer_id, { ...payerInput(payer), ...change })
          : addPayer(tenantId, code.trim(), { ...change, aliases: [], states: [], member_prefixes: [] }),
      payer ? "Billing Payer updated successfully." : "Billing Payer added successfully.",
      { refresh: [["classic", "admin", "payers", tenantId]], after: onClose },
    );
  };
  return (
    <Dialog
      title="Billing Payer"
      onClose={onClose}
      width={860}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void save()}>
            {payer ? "Update" : "Save"}
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Code" required={!payer} disabled={Boolean(payer)} maxLength={40} value={code} onChange={(e) => setCode(e.target.value)} error={errors.code} />
        <TextField label="Description" required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} error={errors.name} />
        <TextField label="Clearing House" maxLength={80} value={clearingHouse} onChange={(e) => setClearingHouse(e.target.value)} hint="The clearing house payer id." />
        <SelectField
          label="Payer Type"
          options={[
            { value: "commercial", label: "Commercial" },
            { value: "medicare", label: "Medicare" },
          ]}
          value={type}
          onChange={(e) => setType(e.target.value)}
        />
        <SelectField
          label="Claim File Indicator Code"
          options={listOptions(lists.data, "claim_filing_indicator")}
          placeholder="Select"
          value={text("claim_filing_indicator")}
          onChange={(e) => setText("claim_filing_indicator", e.target.value)}
        />
        <SelectField
          label="Submission Type"
          options={listOptions(lists.data, "submission_method")}
          placeholder="Select"
          value={text("submission_type")}
          onChange={(e) => setText("submission_type", e.target.value)}
        />
        <TextField label="EDI 277 ACCEPT CODE" maxLength={200} value={text("edi_277_accept")} onChange={(e) => setText("edi_277_accept", e.target.value)} />
        <TextField label="EDI 277 REJECT CODE" maxLength={200} value={text("edi_277_reject")} onChange={(e) => setText("edi_277_reject", e.target.value)} />
        <SelectField label="Enrollment" options={listOptions(lists.data, "edi_enrollment")} placeholder="Select" value={text("enrollment")} onChange={(e) => setText("enrollment", e.target.value)} />
        {EDI_FLAGS.map(([key, label]) => (
          <Checkbox key={key} label={label} checked={details[key] === true} onChange={(e) => setDetails((current) => ({ ...current, [key]: e.target.checked }))} />
        ))}
      </FormGrid>
    </Dialog>
  );
}
