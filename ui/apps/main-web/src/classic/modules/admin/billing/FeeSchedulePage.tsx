import { getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet, type BillingFeeLineDetailsModel } from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";

import {
  addSchedule,
  addVersion,
  fetchVersion,
  fetchVersions,
  saveSchedule,
  type FeeLine,
  type Schedule,
} from "../../../../features/billing/api";
import { savePackage } from "../../../../features/billing/pricingExtrasApi";
import {
  Card,
  Checkbox,
  DataGrid,
  DateField,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  type GridColumn,
  type Option,
} from "../../../components";
import "../admin.css";
import { activeLabel, ADMIN_BASE, GridButtons, useAdminAction, useTenantId } from "../shared";
import { fetchHcpcs, listLabel, listOptions, useOwnerLists, YES_NO } from "./api";
import { centsFrom, dollars, scheduleLabel, usePayers, useSchedules } from "./common";

export const FEE_BASE = `${ADMIN_BASE}/feeSchedule`;

const today = () => new Date().toISOString().slice(0, 10);

/** The reference lists a fee line picks from (price type, modifier, order type). */
export function useLineLists(tenantId: string) {
  return useQuery({
    queryKey: ["classic", "admin", "order-lists", tenantId],
    queryFn: () => getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenantId, { owner: "orders" }).then((found) => found.lists),
  });
}

function optionsOf(lists: { key: string; options: { code: string; label: string; active?: boolean }[] }[] | undefined, key: string): Option[] {
  return (lists?.find((list) => list.key === key)?.options ?? [])
    .filter((option) => option.active !== false)
    .map((option) => ({ value: option.code, label: option.label }));
}

/** The newest version's lines of a schedule (none when it has no version yet). */
export async function currentLines(tenantId: string, scheduleId: string): Promise<{ number: number | null; lines: FeeLine[] }> {
  const versions = await fetchVersions(tenantId, scheduleId);
  if (!versions.length) return { number: null, lines: [] };
  const newest = versions.reduce((best, version) => (version.number > best.number ? version : best));
  const detail = await fetchVersion(tenantId, scheduleId, newest.number);
  return { number: newest.number, lines: detail.lines };
}

export function periodName(line: FeeLine): string {
  if (line.details?.period_name) return line.details.period_name;
  if (line.rental_month_from == null && line.rental_month_to == null) return "";
  if (line.rental_month_to == null) return `Month ${line.rental_month_from ?? 1}+`;
  return `Month ${line.rental_month_from ?? 1}-${line.rental_month_to}`;
}

export function lineActive(line: FeeLine): boolean {
  return !line.ends_on || line.ends_on >= today();
}

/**
 * The old Fee Schedule page and its two tabs: "Fee Schedule Detail" (the lines: a price per
 * HCPCS code, price type and period) and "Fee Schedule" (the schedules themselves). Opened
 * at `feeSchedule/:scheduleId`, it shows that schedule's lines.
 */
export function FeeSchedulePage() {
  const { scheduleId } = useParams();
  const [tab, setTab] = useState("details");
  const [chosen, setChosen] = useState(scheduleId ?? "");
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Fee Schedule"
        value={tab}
        onChange={setTab}
        items={[
          { id: "details", label: "Fee Schedule Detail", content: <DetailsTab scheduleId={chosen} onSchedule={setChosen} /> },
          {
            id: "schedules",
            label: "Fee Schedule",
            content: (
              <SchedulesTab
                onOpen={(id) => {
                  setChosen(id);
                  setTab("details");
                }}
              />
            ),
          },
        ]}
      />
    </div>
  );
}

export interface LineRow extends FeeLine {
  index: number;
}

function DetailsTab({ scheduleId, onSchedule }: { scheduleId: string; onSchedule: (id: string) => void }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const schedules = useSchedules(tenantId);
  const payers = usePayers(tenantId);
  const lines = useQuery({
    queryKey: ["classic", "admin", "fee-lines", tenantId, scheduleId],
    enabled: Boolean(scheduleId),
    queryFn: () => currentLines(tenantId, scheduleId),
  });
  const [editing, setEditing] = useState<LineRow | "new" | null>(null);
  const [cloning, setCloning] = useState(false);
  const [bundling, setBundling] = useState(false);
  const [bulk, setBulk] = useState(false);
  const schedule = schedules.data?.find((item) => item.id === scheduleId);
  const canWrite = access.canWrite("billing.pricing.change");
  const options = (schedules.data ?? []).map((item) => ({ value: item.id, label: scheduleLabel(item, payers.data) }));

  const columns: GridColumn<LineRow>[] = [
    {
      id: "status",
      header: "Status",
      value: (row) => activeLabel(lineActive(row)),
      cell: (row) => <StatusChip status={activeLabel(lineActive(row))} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
      width: 100,
    },
    { id: "schedule", header: "Fee Schedule", value: () => schedule?.name ?? "" },
    { id: "code", header: "HCPCS" },
    { id: "price_type", header: "Price Type", value: (row) => row.price_type ?? "" },
    { id: "order_type", header: "Order Type", value: (row) => row.details?.order_type ?? "", hidden: true },
    { id: "package", header: "Package Legacy Id", value: (row) => row.details?.package_legacy_id ?? "", hidden: true },
    { id: "period", header: "Period Name", value: periodName },
    { id: "charge", header: "Charge($)", value: (row) => dollars(row.charge_cents), align: "right" },
    { id: "cost_name", header: "Cost Name", value: (row) => row.details?.cost_name ?? "", hidden: true },
    { id: "cost", header: "Cost($)", value: (row) => dollars(row.cost_cents), align: "right", hidden: true },
    { id: "allowed", header: "Allowed($)", value: (row) => dollars(row.allowed_cents), align: "right" },
    { id: "auth", header: "Authorization", value: (row) => (row.authorization_required ? "Yes" : "No") },
  ];

  const rows: LineRow[] = (lines.data?.lines ?? []).map((line, index) => ({ ...line, index }));

  return (
    <div className="ca-admin-page" style={{ padding: 0 }}>
      <Card>
        <FormGrid>
          <SelectField
            label="Fee Schedule"
            placeholder="Select"
            options={options}
            value={scheduleId}
            onChange={(e) => {
              onSchedule(e.target.value);
              navigate(e.target.value ? `${FEE_BASE}/${e.target.value}` : FEE_BASE, { replace: true });
            }}
          />
          <TextField label="Version" readOnly value={lines.data?.number ? String(lines.data.number) : ""} />
        </FormGrid>
      </Card>
      {scheduleId ? (
        <LoadState loading={lines.isPending} error={lines.error} onRetry={() => void lines.refetch()}>
          <DataGrid
            label="Fee Schedule Detail"
            columns={columns}
            rows={rows}
            rowKey={(row) => String(row.index)}
            onRowClick={canWrite ? (row) => setEditing(row) : undefined}
            storageKey="admin.feeScheduleDetail"
            exportName="fee-schedule-detail"
            toolbar={
              <GridButtons>
                {canWrite ? (
                  <>
                    <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                      Add Fee Schedule Detail
                    </button>
                    <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setBundling(true)}>
                      Add Bundle Fee Schedule
                    </button>
                    <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setCloning(true)}>
                      Clone
                    </button>
                    <button type="button" className="cc-btn cc-btn-stroked" disabled={!rows.length} onClick={() => setBulk(true)}>
                      Bulk Action
                    </button>
                  </>
                ) : null}
              </GridButtons>
            }
          />
        </LoadState>
      ) : (
        <div className="cc-alert" data-tone="info">
          Select a fee schedule to see its details.
        </div>
      )}
      {editing && schedule ? (
        <LineDialog
          schedule={schedule}
          lines={lines.data?.lines ?? []}
          line={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
      {cloning && schedule ? <CloneDialog target={schedule} onClose={() => setCloning(false)} /> : null}
      {bundling && schedule ? <BundleDialog schedule={schedule} lines={lines.data?.lines ?? []} onClose={() => setBundling(false)} /> : null}
      {bulk && schedule ? <BulkDialog schedule={schedule} lines={lines.data?.lines ?? []} onClose={() => setBulk(false)} /> : null}
    </div>
  );
}

/* ---------- a line's details ---------- */

type DetailKey = keyof BillingFeeLineDetailsModel;

const FLAG_KEYS: DetailKey[] = ["calculate_buom", "span_flag", "taxable", "alert_on_zero", "convert_to_purchase"];
const CENTS_KEYS: DetailKey[] = ["cba_allowed_cents", "rural_charge_cents", "rural_allowed_cents", "non_rural_charge_cents", "non_rural_allowed_cents"];
const NUMBER_KEYS: DetailKey[] = ["billing_qty"];

/** A line's details as the form's text boxes hold them. */
function detailsText(details: BillingFeeLineDetailsModel | undefined): Record<string, string> {
  const text: Record<string, string> = {};
  for (const [key, value] of Object.entries(details ?? {})) {
    if (value === null || value === undefined) continue;
    if (typeof value === "boolean") text[key] = value ? "yes" : "no";
    else if (CENTS_KEYS.includes(key as DetailKey)) text[key] = dollars(value as number);
    else text[key] = String(value);
  }
  return text;
}

/** The form's text boxes as a line's details; a bad amount is named in `errors`. */
function detailsFrom(text: Record<string, string>, errors: Record<string, string>): BillingFeeLineDetailsModel {
  const details: Record<string, string | number | boolean> = {};
  for (const [key, raw] of Object.entries(text)) {
    const value = raw.trim();
    if (!value) continue;
    if (FLAG_KEYS.includes(key as DetailKey)) details[key] = value === "yes";
    else if (CENTS_KEYS.includes(key as DetailKey)) {
      const cents = centsFrom(value);
      if (cents === null) errors[key] = "Must be an amount";
      else details[key] = cents;
    } else if (NUMBER_KEYS.includes(key as DetailKey)) {
      const number = Number(value);
      if (!Number.isInteger(number) || number < 0) errors[key] = "Must be a whole number";
      else details[key] = number;
    } else details[key] = value;
  }
  return details as BillingFeeLineDetailsModel;
}

export function LineDialog({
  schedule,
  lines,
  line,
  onClose,
  medicare = false,
}: {
  schedule: Schedule;
  lines: FeeLine[];
  line: LineRow | null;
  onClose: () => void;
  /** The Medicare form: State, CBA and rural prices as well. */
  medicare?: boolean;
}) {
  const tenantId = useTenantId();
  const lists = useLineLists(tenantId);
  const billingLists = useOwnerLists(tenantId, "billing");
  const referenceLists = useOwnerLists(tenantId, "reference");
  const { run, busy } = useAdminAction();
  const [code, setCode] = useState(line?.code ?? "");
  const [preferred, setPreferred] = useState(line?.preferred ? "yes" : "no");
  const [priceType, setPriceType] = useState(line?.price_type ?? "");
  const [auth, setAuth] = useState(line?.authorization_required ? "yes" : "no");
  const [maxUnits, setMaxUnits] = useState(String(line?.max_units ?? 0));
  const [from, setFrom] = useState(line?.rental_month_from == null ? "" : String(line.rental_month_from));
  const [to, setTo] = useState(line?.rental_month_to == null ? "" : String(line.rental_month_to));
  const [charge, setCharge] = useState(line ? dollars(line.charge_cents) : "");
  const [allow, setAllow] = useState(line?.allowed_cents == null ? "" : dollars(line.allowed_cents));
  const [cost, setCost] = useState(line?.cost_cents == null ? "" : dollars(line.cost_cents));
  const [setAlert, setSetAlert] = useState(line?.alert ? "yes" : "no");
  const [alert, setAlertText] = useState(line?.alert ?? "");
  const [narrative, setNarrative] = useState(line?.narrative ?? "");
  const [modifiers, setModifiers] = useState<string[]>([0, 1, 2, 3].map((i) => line?.modifiers?.[i] ?? ""));
  const [starts, setStarts] = useState(line?.starts_on ?? "");
  const [ends, setEnds] = useState(line?.ends_on ?? "");
  const [effective, setEffective] = useState(today());
  const [details, setDetails] = useState<Record<string, string>>(() => detailsText(line?.details));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const priceTypes = optionsOf(lists.data, "price_type");
  const modifierOptions = optionsOf(lists.data, "modifier");
  const cleanCode = code.trim().toUpperCase();
  const hcpcs = useQuery({
    queryKey: ["classic", "admin", "hcpcs-one", tenantId, cleanCode],
    enabled: /^[A-Z0-9]{5}$/.test(cleanCode),
    queryFn: () => fetchHcpcs(tenantId, { code: cleanCode, limit: 1 }).then((found) => found.codes.find((entry) => entry.code === cleanCode) ?? null),
  });

  const detail = (key: DetailKey) => details[key] ?? "";
  const setDetail = (key: DetailKey, value: string) => setDetails((current) => ({ ...current, [key]: value }));
  const detailText = (key: DetailKey, label: string, maxLength = 200) => (
    <TextField label={label} maxLength={maxLength} value={detail(key)} onChange={(e) => setDetail(key, e.target.value)} error={errors[key]} />
  );
  const detailSelect = (key: DetailKey, label: string, options: Option[]) =>
    options.length ? (
      <SelectField label={label} options={options} placeholder="Select" value={detail(key)} onChange={(e) => setDetail(key, e.target.value)} />
    ) : (
      detailText(key, label)
    );

  const save = async () => {
    const found: Record<string, string> = {};
    if (!cleanCode) found.code = "HCPCS is Required";
    const chargeCents = centsFrom(charge);
    if (chargeCents === null) found.charge = "Charge is Required";
    const allowCents = allow.trim() ? centsFrom(allow) : null;
    if (allow.trim() && allowCents === null) found.allow = "Allow must be an amount";
    const costCents = cost.trim() ? centsFrom(cost) : null;
    if (cost.trim() && costCents === null) found.cost = "Charge must be an amount";
    if (setAlert === "yes" && !alert.trim()) found.alert = "Alert is Required";
    const nextDetails = detailsFrom(details, found);
    setErrors(found);
    if (Object.keys(found).length) return;
    const next: FeeLine = {
      code: cleanCode,
      price_type: priceType,
      charge_cents: chargeCents!,
      allowed_cents: allowCents,
      cost_cents: costCents,
      authorization_required: auth === "yes",
      max_units: Math.max(0, Number(maxUnits) || 0),
      modifiers: modifiers.map((m) => m.trim().toUpperCase()).filter(Boolean),
      rental_month_from: from ? Number(from) : null,
      rental_month_to: to ? Number(to) : null,
      starts_on: starts || null,
      ends_on: ends || null,
      preferred: preferred === "yes",
      alert: setAlert === "yes" ? alert.trim() : "",
      narrative: narrative.trim(),
      medicare_allowed: line?.medicare_allowed,
      details: nextDetails,
    };
    const all = line ? lines.map((item, index) => (index === line.index ? next : item)) : [...lines, next];
    await run(
      () => addVersion(tenantId, schedule.id, { effective_from: effective || null, note: line ? `Changed ${next.code}` : `Added ${next.code}`, lines: all }),
      `${medicare ? "Medicare " : ""}Fee Schedule Detail ${line ? "updated" : "added"} successfully.`,
      { refresh: [["classic", "admin", "fee-lines", tenantId, schedule.id]], after: onClose },
    );
  };

  return (
    <Dialog
      title={`${line ? "Edit" : "Add"} ${medicare ? "Medicare " : ""}Fee Schedule Detail`}
      onClose={onClose}
      width={960}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void save()}>
            {line ? "Update" : "Save"}
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <h3 className="ca-admin-section-title">{medicare ? "General Information" : "Fee Schedule Details"}</h3>
      <FormGrid>
        <SelectField label="Default Price Type" options={YES_NO} value={preferred} onChange={(e) => setPreferred(e.target.value)} hint="Use this line when an order names no price type." />
        <TextField label="Fee Schedule" readOnly value={schedule.name} />
        {medicare ? (
          <>
            <TextField label="State" readOnly value={schedule.region} />
            {detailText("cba", "CBA")}
            {detailText("cba_name", "CBA Name")}
          </>
        ) : null}
        <TextField label="HCPCS" required maxLength={20} value={code} onChange={(e) => setCode(e.target.value)} error={errors.code} />
        {priceTypes.length ? (
          <SelectField label="Price Type" placeholder="Select" options={priceTypes} value={priceType} onChange={(e) => setPriceType(e.target.value)} />
        ) : (
          <TextField label="Price Type" maxLength={20} value={priceType} onChange={(e) => setPriceType(e.target.value)} />
        )}
        <SelectField label="Authorization" options={YES_NO} value={auth} onChange={(e) => setAuth(e.target.value)} />
        <TextField label="Max Unit" type="number" min={0} value={maxUnits} onChange={(e) => setMaxUnits(e.target.value)} />
        <TextField label="HCPCS Category" readOnly value={listLabel(referenceLists.data, "hcpcs_category", hcpcs.data?.category)} hint="From the HCPCS / CPT code table." />
        <TextField label="HCPCS Type" readOnly value={listLabel(referenceLists.data, "hcpcs_type", hcpcs.data?.kind)} />
        {detailSelect("allowed_frequency", "Allowed Frequency", listOptions(billingLists.data, "allowed_frequency"))}
        {detailSelect("billing_period", "Billing Period", listOptions(billingLists.data, "billing_period"))}
        {detailText("interval", "Interval")}
        {detailSelect("taxable", "Taxable", YES_NO)}
        <TextField label="DOP Narrative" maxLength={80} value={narrative} onChange={(e) => setNarrative(e.target.value)} hint="Printed on the claim line." />
        {detailText("dor_narrative", "DOR Narrative")}
        {detailText("notes", "Notes")}
        <SelectField label="Set Alert" options={YES_NO} value={setAlert} onChange={(e) => setSetAlert(e.target.value)} />
        {setAlert === "yes" ? <TextField label="Alert" required maxLength={200} value={alert} onChange={(e) => setAlertText(e.target.value)} error={errors.alert} /> : null}
        {detailSelect("billing_uom", "Billing UOM", listOptions(billingLists.data, "billing_uom"))}
        {detailText("billing_qty", "Billing Qty")}
        {detailSelect("calculate_buom", "Calculate BUOM", YES_NO)}
        {detailSelect("span_flag", "Span Flag", YES_NO)}
        {detailSelect("alert_on_zero", "Alert On Zero Charges", YES_NO)}
        {detailSelect("convert_to_purchase", "Convert To Purchase", YES_NO)}
        {medicare ? null : (
          <>
            {detailSelect("order_type", "Order Type", optionsOf(lists.data, "order_type"))}
            {detailText("package_legacy_id", "Package Legacy Id")}
          </>
        )}
        <DateField label="Start Date" value={starts} onChange={(e) => setStarts(e.target.value)} />
        <DateField label="End Date" value={ends} onChange={(e) => setEnds(e.target.value)} />
        <DateField label="Effective From" value={effective} onChange={(e) => setEffective(e.target.value)} hint="The new version of the schedule applies from this day." />
      </FormGrid>
      <h3 className="ca-admin-section-title">{medicare ? "Fee Schedule Period" : "Fee Schedule Period Details"}</h3>
      <FormGrid>
        {detailSelect("period_name", "Period Name", listOptions(billingLists.data, "period_name"))}
        <TextField label="Begin Period" type="number" min={1} value={from} onChange={(e) => setFrom(e.target.value)} hint="Rental month" />
        <TextField label="End Period" type="number" min={1} value={to} onChange={(e) => setTo(e.target.value)} hint="Rental month" />
        <TextField label={medicare ? "Charge($)" : "Charge"} required value={charge} onChange={(e) => setCharge(e.target.value)} error={errors.charge} />
        <TextField label={medicare ? "Allow($)" : "Allow"} value={allow} onChange={(e) => setAllow(e.target.value)} error={errors.allow} />
        {medicare ? (
          <>
            {detailText("cba_allowed_cents", "CBA Allow($)")}
            {detailText("rural_charge_cents", "Rural Charge($)")}
            {detailText("rural_allowed_cents", "Rural Allow($)")}
            {detailText("non_rural_charge_cents", "Non-Rural Charge($)")}
            {detailText("non_rural_allowed_cents", "Non-Rural Allow($)")}
          </>
        ) : null}
        {[0, 1, 2, 3].map((i) =>
          modifierOptions.length ? (
            <SelectField
              key={i}
              label={`Modifiers${i + 1}`}
              placeholder="Select"
              options={modifierOptions}
              value={modifiers[i]}
              onChange={(e) => setModifiers((current) => current.map((m, j) => (j === i ? e.target.value : m)))}
            />
          ) : (
            <TextField
              key={i}
              label={`Modifiers${i + 1}`}
              maxLength={2}
              value={modifiers[i]}
              onChange={(e) => setModifiers((current) => current.map((m, j) => (j === i ? e.target.value : m)))}
            />
          ),
        )}
      </FormGrid>
      {medicare ? null : (
        <>
          <h3 className="ca-admin-section-title">Cost Details</h3>
          <FormGrid>
            {detailText("cost_name", "Cost Name")}
            <TextField label="Charge" value={cost} onChange={(e) => setCost(e.target.value)} error={errors.cost} hint="What the item costs the organization." />
          </FormGrid>
        </>
      )}
    </Dialog>
  );
}

/* ---------- bulk action ---------- */

const BULK_ACTIONS: Option[] = [
  { value: "end", label: "Set End Date" },
  { value: "reopen", label: "Clear End Date" },
  { value: "percent", label: "Change Prices by Percent" },
];

/** The old "Bulk Action": pick lines, then end them, open them again or change their prices
 *  by a percent. The result is saved as a new version of the schedule. */
export function BulkDialog({ schedule, lines, onClose, medicare = false }: { schedule: Schedule; lines: FeeLine[]; onClose: () => void; medicare?: boolean }) {
  const tenantId = useTenantId();
  const { run, busy } = useAdminAction();
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [action, setAction] = useState("end");
  const [endsOn, setEndsOn] = useState(today());
  const [percent, setPercent] = useState("");
  const [effective, setEffective] = useState(today());
  const [error, setError] = useState("");
  const scale = (cents: number | null | undefined, factor: number) => (cents == null ? cents : Math.max(0, Math.round(cents * factor)));
  const apply = async () => {
    if (!picked.size) {
      setError("Pick at least one line");
      return;
    }
    const factor = 1 + Number(percent) / 100;
    if (action === "percent" && (!percent.trim() || !Number.isFinite(factor) || factor < 0)) {
      setError("Percent must be a number");
      return;
    }
    if (action === "end" && !endsOn) {
      setError("End Date is Required");
      return;
    }
    setError("");
    const next = lines.map((line, index): FeeLine => {
      if (!picked.has(index)) return line;
      if (action === "end") return { ...line, ends_on: endsOn };
      if (action === "reopen") return { ...line, ends_on: null };
      const details = line.details ? { ...line.details } : undefined;
      if (details && medicare) {
        for (const key of CENTS_KEYS) {
          const value = details[key];
          if (typeof value === "number") (details as Record<string, unknown>)[key] = scale(value, factor);
        }
      }
      return { ...line, charge_cents: scale(line.charge_cents, factor) ?? 0, allowed_cents: scale(line.allowed_cents, factor), details };
    });
    await run(
      () => addVersion(tenantId, schedule.id, { effective_from: effective || null, note: `Bulk action on ${picked.size} line(s)`, lines: next }),
      "Bulk action saved successfully.",
      { refresh: [["classic", "admin", "fee-lines", tenantId, schedule.id]], after: onClose },
    );
  };
  return (
    <Dialog
      title="Bulk Action"
      onClose={onClose}
      width={860}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void apply()}>
            Apply
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Action" options={BULK_ACTIONS} value={action} onChange={(e) => setAction(e.target.value)} />
        {action === "end" ? <DateField label="End Date" required value={endsOn} onChange={(e) => setEndsOn(e.target.value)} /> : null}
        {action === "percent" ? <TextField label="Percent" value={percent} onChange={(e) => setPercent(e.target.value)} hint="10 raises prices by 10%; -5 lowers them by 5%." /> : null}
        <DateField label="Effective From" value={effective} onChange={(e) => setEffective(e.target.value)} />
      </FormGrid>
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
      <Checkbox
        label={`All lines (${lines.length})`}
        checked={picked.size === lines.length && lines.length > 0}
        onChange={(e) => setPicked(e.target.checked ? new Set(lines.map((_, index) => index)) : new Set())}
      />
      <div style={{ maxHeight: 320, overflowY: "auto" }}>
        {lines.map((line, index) => (
          <Checkbox
            key={index}
            label={[line.code, line.price_type, periodName(line), `$${dollars(line.charge_cents)}`, line.ends_on ? `ends ${line.ends_on}` : ""].filter(Boolean).join("  ·  ")}
            checked={picked.has(index)}
            onChange={(e) =>
              setPicked((current) => {
                const next = new Set(current);
                if (e.target.checked) next.add(index);
                else next.delete(index);
                return next;
              })
            }
          />
        ))}
      </div>
    </Dialog>
  );
}

/* ---------- bundle ---------- */

/** The old "Add Bundle Fee Schedule": a bundle of this schedule's codes sold at one price,
 *  saved as a pricing package. */
function BundleDialog({ schedule, lines, onClose }: { schedule: Schedule; lines: FeeLine[]; onClose: () => void }) {
  const tenantId = useTenantId();
  const lists = useLineLists(tenantId);
  const { run, busy } = useAdminAction();
  const [name, setName] = useState("");
  const [orderType, setOrderType] = useState("");
  const [price, setPrice] = useState("");
  const [note, setNote] = useState("");
  const [quantities, setQuantities] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const items = Array.from(new Map(lines.filter(lineActive).map((line) => [`${line.code}|${line.price_type ?? ""}`, line])).values());
  const orderTypes = optionsOf(lists.data, "order_type");
  const save = async () => {
    const found: Record<string, string> = {};
    if (!name.trim()) found.name = "Description is Required";
    const priceCents = price.trim() ? centsFrom(price) : null;
    if (price.trim() && priceCents === null) found.price = "Price must be an amount";
    const chosen = items
      .map((line) => ({ line, quantity: Number(quantities[`${line.code}|${line.price_type ?? ""}`] ?? "") }))
      .filter((item) => Number.isInteger(item.quantity) && item.quantity > 0);
    if (!chosen.length) found.items = "Give a quantity for at least one code";
    if (chosen.length > 50) found.items = "A bundle holds at most 50 codes";
    setErrors(found);
    if (Object.keys(found).length) return;
    await run(
      () =>
        savePackage(tenantId, null, {
          name: name.trim(),
          order_type: orderType,
          price_cents: priceCents,
          active: true,
          note: note.trim() || `From ${schedule.name}`,
          items: chosen.map(({ line, quantity }) => ({ code: line.code, quantity: Math.min(quantity, 999), price_type: line.price_type ?? "", modifiers: line.modifiers ?? [] })),
        }),
      "Bundle Fee Schedule added successfully.",
      { refresh: [["billing", "packages"]], after: onClose },
    );
  };
  return (
    <Dialog
      title="Add Bundle Fee Schedule"
      onClose={onClose}
      width={860}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Description" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} error={errors.name} />
        {orderTypes.length ? (
          <SelectField label="Order Type" options={orderTypes} placeholder="Select" value={orderType} onChange={(e) => setOrderType(e.target.value)} />
        ) : (
          <TextField label="Order Type" maxLength={20} value={orderType} onChange={(e) => setOrderType(e.target.value)} />
        )}
        <TextField label="Bundle Charge($)" value={price} onChange={(e) => setPrice(e.target.value)} error={errors.price} hint="Empty to charge the sum of the codes." />
        <TextField label="Notes" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
      </FormGrid>
      {errors.items ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {errors.items}
        </div>
      ) : null}
      <FormGrid>
        {items.map((line) => {
          const key = `${line.code}|${line.price_type ?? ""}`;
          return (
            <TextField
              key={key}
              label={`${line.code}${line.price_type ? ` (${line.price_type})` : ""} Qty`}
              type="number"
              min={0}
              max={999}
              value={quantities[key] ?? ""}
              onChange={(e) => setQuantities((current) => ({ ...current, [key]: e.target.value }))}
              hint={`$${dollars(line.charge_cents)} each`}
            />
          );
        })}
      </FormGrid>
    </Dialog>
  );
}

/** The old "Clone From" pop-up: copies another schedule's lines into this one, as a new
 *  version of it. */
export function CloneDialog({ target, onClose }: { target: Schedule; onClose: () => void }) {
  const tenantId = useTenantId();
  const schedules = useSchedules(tenantId);
  const payers = usePayers(tenantId);
  const { run, busy } = useAdminAction();
  const [source, setSource] = useState("");
  const [error, setError] = useState("");
  const options = (schedules.data ?? [])
    .filter((item) => item.id !== target.id)
    .map((item) => ({ value: item.id, label: scheduleLabel(item, payers.data) }));
  const clone = async () => {
    if (!source) {
      setError("Fee Schedule is Required");
      return;
    }
    await run(
      async () => {
        const from = await currentLines(tenantId, source);
        return addVersion(tenantId, target.id, { effective_from: today(), note: "Cloned", lines: from.lines });
      },
      "Fee Schedule cloned successfully.",
      { refresh: [["classic", "admin", "fee-lines", tenantId, target.id]], after: onClose },
    );
  };
  return (
    <Dialog
      title="Clone From"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void clone()}>
            Clone
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <SelectField label="Fee Schedule" required placeholder="Select" options={options} value={source} onChange={(e) => setSource(e.target.value)} error={error} />
      <p>The lines of the chosen schedule replace the lines of {target.name}, as a new version.</p>
    </Dialog>
  );
}

function SchedulesTab({ onOpen }: { onOpen: (id: string) => void }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const schedules = useSchedules(tenantId);
  const payers = usePayers(tenantId);
  const [editing, setEditing] = useState<Schedule | "new" | null>(null);
  const payerName = (id: string) => payers.data?.find((p) => p.payer_id === id)?.name ?? id;
  const canWrite = access.canWrite("billing.pricing.change");
  const columns: GridColumn<Schedule>[] = [
    {
      id: "status",
      header: "Status",
      value: (row) => activeLabel(row.active),
      cell: (row) => <StatusChip status={activeLabel(row.active)} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
      width: 100,
    },
    {
      id: "name",
      header: "Description",
      cell: (row) => (
        <button
          type="button"
          className="ca-admin-link"
          onClick={(event) => {
            event.stopPropagation();
            onOpen(row.id);
          }}
        >
          {row.name}
        </button>
      ),
    },
    { id: "payer", header: "Name", value: (row) => (row.payer_id ? payerName(row.payer_id) : "Default") },
    { id: "type", header: "Type", value: (row) => (row.payer_id ? "Payer" : "Default") },
    { id: "plan", header: "Plan / Entity", value: (row) => (row.plan_id ? `Plan ${row.plan_id}` : row.billing_entity_id ? `Entity ${row.billing_entity_id}` : "") },
    { id: "comments", header: "Comments", value: (row) => row.comments ?? "" },
  ];
  return (
    <div className="ca-admin-page" style={{ padding: 0 }}>
      <LoadState loading={schedules.isPending} error={schedules.error} onRetry={() => void schedules.refetch()}>
        <DataGrid
          label="Fee Schedule"
          columns={columns}
          rows={schedules.data ?? []}
          rowKey={(row) => row.id}
          onRowClick={canWrite ? (row) => setEditing(row) : undefined}
          storageKey="admin.feeSchedules"
          exportName="fee-schedules"
          toolbar={
            canWrite ? (
              <GridButtons>
                <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                  Add Fee Schedule
                </button>
              </GridButtons>
            ) : null
          }
        />
      </LoadState>
      {editing ? <ScheduleDialog schedule={editing === "new" ? null : editing} onClose={() => setEditing(null)} /> : null}
    </div>
  );
}

function ScheduleDialog({ schedule, onClose }: { schedule: Schedule | null; onClose: () => void }) {
  const tenantId = useTenantId();
  const payers = usePayers(tenantId);
  const { run, busy } = useAdminAction();
  const [name, setName] = useState(schedule?.name ?? "");
  const [type, setType] = useState(schedule ? (schedule.payer_id ? "payer" : "default") : "payer");
  const [payerId, setPayerId] = useState(schedule?.payer_id ?? "");
  const [region, setRegion] = useState(schedule?.region ?? "");
  const [planId, setPlanId] = useState(schedule?.plan_id ?? "");
  const [entityId, setEntityId] = useState(schedule?.billing_entity_id ?? "");
  const [active, setActive] = useState(schedule?.active ?? true);
  const [comments, setComments] = useState(schedule?.comments ?? "");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const save = async () => {
    const found: Record<string, string> = {};
    if (!name.trim()) found.name = "Description is Required";
    if (!schedule && type === "payer" && !payerId) found.payer = "Insurance Provider is Required";
    setErrors(found);
    if (Object.keys(found).length) return;
    await run(
      () =>
        schedule
          ? saveSchedule(tenantId, schedule.id, { name: name.trim(), active, comments: comments.trim() })
          : addSchedule(tenantId, {
              name: name.trim(),
              payer_id: type === "payer" ? payerId : "",
              region: region.trim().toUpperCase(),
              ...(type === "payer" && planId.trim() ? { plan_id: planId.trim().toUpperCase() } : {}),
              ...(entityId.trim() ? { billing_entity_id: entityId.trim() } : {}),
              currency: "USD",
              comments: comments.trim(),
            }),
      schedule ? "Fee Schedule updated successfully." : "Fee Schedule added successfully.",
      { refresh: [["classic", "admin", "schedules", tenantId]], after: onClose },
    );
  };
  return (
    <Dialog
      title="Fee Schedules"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void save()}>
            {schedule ? "Update" : "Save"}
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Description" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} error={errors.name} />
        <SelectField
          label="Type"
          disabled={Boolean(schedule)}
          options={[
            { value: "payer", label: "Payer" },
            { value: "default", label: "Default" },
          ]}
          value={type}
          onChange={(e) => setType(e.target.value)}
        />
        {type === "payer" ? (
          <SelectField
            label="Insurance Provider"
            required={!schedule}
            disabled={Boolean(schedule)}
            placeholder="Select"
            options={(payers.data ?? []).map((p) => ({ value: p.payer_id, label: p.name }))}
            value={payerId}
            onChange={(e) => setPayerId(e.target.value)}
            error={errors.payer}
          />
        ) : null}
        {type === "payer" ? (
          <TextField label="Plan Number" maxLength={45} disabled={Boolean(schedule) || Boolean(entityId) || Boolean(region)} value={planId} onChange={(e) => setPlanId(e.target.value)} hint="Optional. Used when the patient's policy names this plan." />
        ) : null}
        <TextField label="Billing Entity" maxLength={45} disabled={Boolean(schedule) || Boolean(planId) || Boolean(region)} value={entityId} onChange={(e) => setEntityId(e.target.value)} hint="Optional. Empty: used for every billing entity." />
        <TextField label="State" maxLength={2} disabled={Boolean(schedule) || Boolean(planId) || Boolean(entityId)} value={region} onChange={(e) => setRegion(e.target.value)} hint="Only for patients in this state; empty for all." />
        {schedule ? <Checkbox label="Active" checked={active} onChange={(e) => setActive(e.target.checked)} /> : null}
      </FormGrid>
      <TextArea label="Comments" maxLength={2000} value={comments} onChange={(e) => setComments(e.target.value)} />
    </Dialog>
  );
}
