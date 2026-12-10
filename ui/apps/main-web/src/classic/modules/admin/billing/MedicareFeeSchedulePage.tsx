import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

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
  US_STATES,
  useClassicAccess,
  useGridQuery,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { activeLabel, GridButtons, useAdminAction, useTenantId } from "../shared";
import { fetchMedicareZips, saveMedicareZip, YES_NO, type MedicareZip } from "./api";
import { dollars, scheduleLabel, usePayers, useSchedules } from "./common";
import { BulkDialog, CloneDialog, currentLines, LineDialog, lineActive, periodName, type LineRow } from "./FeeSchedulePage";

const STATE_OPTIONS = US_STATES.map(([code, name]) => ({ value: code, label: name }));

/**
 * The old Medicare Fee Schedule page: "Medicare Fee Schedule Detail" (the lines of the
 * schedules kept for Medicare, by state, with their competitive bidding area and rural /
 * non-rural prices) and "Medicare State Zip Code" (the organization's own ZIP codes, with
 * their CBA and rural indicator; a ZIP row here wins over the loaded Medicare ZIP file when a
 * price is chosen).
 */
export function MedicareFeeSchedulePage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Medicare Fee Schedule"
        items={[
          { id: "details", label: "Medicare Fee Schedule Detail", content: <MedicareDetails /> },
          { id: "zip", label: "Medicare State Zip Code", content: <ZipCodes /> },
        ]}
      />
    </div>
  );
}

/** The schedules kept for Medicare: marked Medicare, or belonging to a Medicare payer. */
function useMedicareSchedules(tenantId: string) {
  const schedules = useSchedules(tenantId);
  const payers = usePayers(tenantId);
  const medicarePayers = new Set((payers.data ?? []).filter((payer) => payer.medicare).map((payer) => payer.payer_id));
  const medicare = (schedules.data ?? []).filter((schedule) => schedule.kind === "medicare" || medicarePayers.has(schedule.payer_id));
  return { schedules, payers, medicare };
}

function MedicareDetails() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const { schedules, payers, medicare } = useMedicareSchedules(tenantId);
  const [chosen, setChosen] = useState("");
  const [cba, setCba] = useState("");
  const scheduleId = chosen || medicare[0]?.id || "";
  const schedule = medicare.find((item) => item.id === scheduleId);
  const lines = useQuery({
    queryKey: ["classic", "admin", "fee-lines", tenantId, scheduleId],
    enabled: Boolean(scheduleId),
    queryFn: () => currentLines(tenantId, scheduleId),
  });
  const [editing, setEditing] = useState<LineRow | "new" | null>(null);
  const [cloning, setCloning] = useState(false);
  const [bulk, setBulk] = useState(false);
  const canWrite = access.canWrite("billing.pricing.change");
  const columns: GridColumn<LineRow>[] = [
    {
      id: "status",
      header: "Status",
      value: (row) => activeLabel(lineActive(row)),
      cell: (row) => <StatusChip status={activeLabel(lineActive(row))} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
      width: 100,
    },
    { id: "state", header: "State", value: () => schedule?.region ?? "" },
    { id: "cba", header: "CBA", value: (row) => row.details?.cba ?? "" },
    { id: "cba_name", header: "CBA Name", value: (row) => row.details?.cba_name ?? "" },
    { id: "code", header: "HCPCS" },
    { id: "price_type", header: "Price Type", value: (row) => row.price_type ?? "" },
    { id: "period", header: "Period Name", value: periodName },
    { id: "charge", header: "Charge($)", value: (row) => dollars(row.charge_cents), align: "right" },
    { id: "allowed", header: "Allow($)", value: (row) => dollars(row.allowed_cents), align: "right" },
    { id: "cba_allowed", header: "CBA Allowed", value: (row) => dollars(row.details?.cba_allowed_cents), align: "right" },
    { id: "rural", header: "Rural Allowed", value: (row) => dollars(row.details?.rural_allowed_cents), align: "right" },
    { id: "non_rural", header: "Non-Rural Allowed", value: (row) => dollars(row.details?.non_rural_allowed_cents), align: "right" },
  ];
  const cbaText = cba.trim().toLowerCase();
  const rows: LineRow[] = (lines.data?.lines ?? [])
    .map((line, index) => ({ ...line, index }))
    .filter((row) => !cbaText || (row.details?.cba ?? "").toLowerCase().includes(cbaText) || (row.details?.cba_name ?? "").toLowerCase().includes(cbaText));
  return (
    <div className="ca-admin-page" style={{ padding: 0 }}>
      <Card>
        <FormGrid>
          <SelectField
            label="Fee Schedule"
            placeholder="Select"
            options={medicare.map((item) => ({ value: item.id, label: scheduleLabel(item, payers.data) }))}
            value={scheduleId}
            onChange={(e) => setChosen(e.target.value)}
            hint="Fee schedules kept for Medicare."
          />
          <TextField label="State" readOnly value={schedule?.region ?? ""} />
          <TextField label="CBA" value={cba} onChange={(e) => setCba(e.target.value)} />
        </FormGrid>
      </Card>
      <LoadState loading={schedules.isPending || payers.isPending} error={schedules.error ?? payers.error}>
        {scheduleId ? (
          <LoadState loading={lines.isPending} error={lines.error} onRetry={() => void lines.refetch()}>
            <DataGrid
              label="Medicare Fee Schedule Detail"
              columns={columns}
              rows={rows}
              rowKey={(row) => String(row.index)}
              onRowClick={canWrite ? (row) => setEditing(row) : undefined}
              storageKey="admin.medicareFeeSchedule"
              exportName="medicare-fee-schedule"
              toolbar={
                canWrite ? (
                  <GridButtons>
                    <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                      Add Medicare Fee Schedule Detail
                    </button>
                    <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setCloning(true)}>
                      Clone
                    </button>
                    <button type="button" className="cc-btn cc-btn-stroked" disabled={!lines.data?.lines.length} onClick={() => setBulk(true)}>
                      Bulk Action
                    </button>
                  </GridButtons>
                ) : null
              }
            />
          </LoadState>
        ) : (
          <div className="cc-alert" data-tone="info">
            No fee schedule is kept for Medicare yet. Mark the payer Medicare on its Insurance Provider page and add its fee schedule on the Fee Schedule page.
          </div>
        )}
      </LoadState>
      {editing && schedule ? (
        <LineDialog medicare schedule={schedule} lines={lines.data?.lines ?? []} line={editing === "new" ? null : editing} onClose={() => setEditing(null)} />
      ) : null}
      {cloning && schedule ? <CloneDialog target={schedule} onClose={() => setCloning(false)} /> : null}
      {bulk && schedule ? <BulkDialog medicare schedule={schedule} lines={lines.data?.lines ?? []} onClose={() => setBulk(false)} /> : null}
    </div>
  );
}

/** The old "Medicare State Zip Code" tab: the organization's own ZIP codes. */
function ZipCodes() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const { payers, medicare } = useMedicareSchedules(tenantId);
  const { query, onQueryChange } = useGridQuery();
  const [editing, setEditing] = useState<MedicareZip | "new" | null>(null);
  const canWrite = access.canWrite("billing.pricing.change");
  const state = query.filters.state?.trim().toUpperCase().slice(0, 2) || undefined;
  const q = (query.filters.zip || query.filters.cba || query.filters.cba_name || query.filters.region || "").trim() || undefined;
  const page = useQuery({
    queryKey: ["classic", "admin", "medicare-zips", tenantId, state, q, query.offset, query.limit],
    queryFn: () => fetchMedicareZips(tenantId, { state, q, offset: query.offset, limit: Math.min(query.limit, 200) }),
  });
  const scheduleName = (id: string | null) => {
    const found = medicare.find((item) => item.id === id);
    return found ? scheduleLabel(found, payers.data) : "";
  };
  const columns: GridColumn<MedicareZip>[] = [
    {
      id: "status",
      header: "Status",
      sortable: false,
      filter: false,
      value: (row) => activeLabel(row.active),
      cell: (row) => <StatusChip status={activeLabel(row.active)} />,
      width: 100,
    },
    { id: "region", header: "Region", sortable: false },
    { id: "state", header: "State", sortable: false },
    { id: "zip", header: "Zip Code", sortable: false },
    { id: "cba", header: "CBA", sortable: false },
    { id: "cba_name", header: "CBA Name", sortable: false },
    { id: "rural", header: "Rural Indicator", sortable: false, filter: false, value: (row) => (row.rural ? "Yes" : "No") },
    { id: "schedule", header: "Fee Schedule", sortable: false, filter: false, value: (row) => scheduleName(row.schedule_id), hidden: true },
  ];
  return (
    <div className="ca-admin-page" style={{ padding: 0 }}>
      <DataGrid
        label="Medicare State Zip Code"
        columns={columns}
        rows={page.data?.zip_codes ?? []}
        total={page.data?.total}
        query={query}
        onQueryChange={onQueryChange}
        loading={page.isPending}
        error={page.error ? <LoadState error={page.error} /> : undefined}
        rowKey={(row) => row.id}
        onRowClick={canWrite ? setEditing : undefined}
        storageKey="admin.medicareZipCodes"
        exportName="medicare-zip-codes"
        toolbar={
          canWrite ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                Add Medicare State Zip Code
              </button>
            </GridButtons>
          ) : null
        }
      />
      {editing ? (
        <ZipDialog
          row={editing === "new" ? null : editing}
          scheduleOptions={medicare.map((item) => ({ value: item.id, label: scheduleLabel(item, payers.data) }))}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </div>
  );
}

function ZipDialog({ row, scheduleOptions, onClose }: { row: MedicareZip | null; scheduleOptions: { value: string; label: string }[]; onClose: () => void }) {
  const tenantId = useTenantId();
  const { run, busy } = useAdminAction();
  const [scheduleId, setScheduleId] = useState(row?.schedule_id ?? "");
  const [state, setState] = useState(row?.state ?? "");
  const [region, setRegion] = useState(row?.region ?? "");
  const [zip, setZip] = useState(row?.zip ?? "");
  const [cba, setCba] = useState(row?.cba ?? "");
  const [cbaName, setCbaName] = useState(row?.cba_name ?? "");
  const [rural, setRural] = useState(row?.rural ? "yes" : "no");
  const [active, setActive] = useState(row?.active ?? true);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const save = async () => {
    const found: Record<string, string> = {};
    if (!state) found.state = "State is Required";
    if (!/^\d{5}(-?\d{4})?$/.test(zip.trim())) found.zip = "Zip Code is xxxxx or xxxxx-xxxx";
    setErrors(found);
    if (Object.keys(found).length) return;
    await run(
      () =>
        saveMedicareZip(tenantId, row?.id ?? null, {
          state,
          zip: zip.trim(),
          region: region.trim(),
          cba: cba.trim(),
          cba_name: cbaName.trim(),
          rural: rural === "yes",
          schedule_id: scheduleId || null,
          active,
        }),
      row ? "Medicare State Zip Code updated successfully." : "Medicare State Zip Code added successfully.",
      { refresh: [["classic", "admin", "medicare-zips", tenantId]], after: onClose },
    );
  };
  return (
    <Dialog
      title="Medicare State Zip Code"
      onClose={onClose}
      width={760}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void save()}>
            {row ? "Update" : "Save"}
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Fee Schedule" options={scheduleOptions} placeholder="Select" value={scheduleId} onChange={(e) => setScheduleId(e.target.value)} hint="Empty for every Medicare schedule." />
        <SelectField label="State" required options={STATE_OPTIONS} placeholder="Select" value={state} onChange={(e) => setState(e.target.value)} error={errors.state} />
        <TextField label="Region" maxLength={120} value={region} onChange={(e) => setRegion(e.target.value)} />
        <TextField label="Zip Code" required placeholder="xxxxx-xxxx" maxLength={10} value={zip} onChange={(e) => setZip(e.target.value)} error={errors.zip} />
        <TextField label="CBA" maxLength={120} value={cba} onChange={(e) => setCba(e.target.value)} />
        <TextField label="CBA Name" maxLength={120} value={cbaName} onChange={(e) => setCbaName(e.target.value)} />
        <SelectField label="Rural Indicator" options={YES_NO} value={rural} onChange={(e) => setRural(e.target.value)} />
        {row ? <Checkbox label="Active" checked={active} onChange={(e) => setActive(e.target.checked)} /> : null}
      </FormGrid>
    </Dialog>
  );
}
