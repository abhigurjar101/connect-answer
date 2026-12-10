import { getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet, type ReferenceOption } from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  fetchApprovalTypes,
  fetchCheckSettings,
  fetchFormTemplates,
  saveApprovalType,
  saveCheckSettings,
  STATUS_LABEL,
  STATUSES,
  type CheckSetting,
  type CheckSettings,
} from "../../../../features/orders/api";
import {
  addTypeTemplate,
  ANSWER_KINDS,
  CLAIM_ROUTE_LABEL,
  EMPTY_SETUP,
  FIELD_KINDS,
  fetchDeviceFields,
  fetchOrderTypes,
  fetchTypeDiagnoses,
  fetchTypeLines,
  fetchTypeProfile,
  fetchTypeSetup,
  fetchTypeTemplates,
  fileData,
  profileInput,
  saveDeviceFields,
  saveOrderType,
  saveTypeDiagnoses,
  saveTypeLines,
  saveTypeProfile,
  saveTypeSetup,
  searchIcd,
  SERVICE_KINDS,
  setTypeTemplateActive,
  URGENCIES,
  type AiConfig,
  type DeviceField,
  type OrderType,
  type TypeLine,
  type TypeProfile,
  type TypeProfileInput,
  type TypeSetup,
  type TypeTemplate,
} from "../../../../features/orders/orderTypesApi";
import { fetchQuestionSets, saveQuestionSet, type QuestionSet } from "../../../../features/resupply/api";
import { activeMembers } from "../../../../features/workspace/people";
import {
  Card,
  Checkbox,
  DataGrid,
  Dialog,
  FileUpload,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  TextField,
  useClassicAccess,
  useConfirm,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { GridButtons, activeLabel, formatDateTime, useAdminAction, useTenantId } from "../shared";

const SEVERITIES = [
  { value: "information", label: "Information" },
  { value: "warning", label: "Warning" },
  { value: "error", label: "Error (blocks the move)" },
];

/** The orders lists (the order type list, its tags and bucket types). */
export const ordersListsKey = (tenantId: string) => ["classic", "admin", "orders-lists", tenantId];
export const fetchOrdersLists = (tenantId: string) =>
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenantId, { owner: "orders" }).then((found) => found.lists);

/** The options of one orders list, active ones only. */
export function useOrdersList(key: string) {
  const tenantId = useTenantId();
  const lists = useQuery({ queryKey: ordersListsKey(tenantId), queryFn: () => fetchOrdersLists(tenantId) });
  const list = lists.data?.find((item) => item.key === key);
  return (list?.options ?? []).filter((option) => option.active !== false).map((option) => ({ value: option.code, label: option.label }));
}

export const setupKey = (tenantId: string, code: string) => ["classic", "admin", "type-setup", tenantId, code];

/** The type's setup and a save that changes only the given parts. */
export function useTypeSetup(code: string) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const key = setupKey(tenantId, code);
  const query = useQuery({ queryKey: key, queryFn: () => fetchTypeSetup(tenantId, code) });
  const save = (patch: Partial<TypeSetup>, message = "Order Type updated successfully.") =>
    action.run(() => saveTypeSetup(tenantId, code, { ...EMPTY_SETUP, ...(query.data ?? {}), ...patch }), message, { refresh: [key] });
  return { query, save, busy: action.busy };
}

function useCanChangeTypes() {
  const access = useClassicAccess();
  return access.canWrite("orders.types.change") || access.canManage;
}

/** "HH:MM" from minutes, and back. Empty means not set. */
export const clock = (minutes: number | null | undefined) =>
  minutes === null || minutes === undefined ? "" : `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
export function minutesOf(text: string): number | null | "bad" {
  const value = text.trim();
  if (!value) return null;
  const match = /^(\d{1,2}):([0-5]\d)$/.exec(value);
  return match ? Number(match[1]) * 60 + Number(match[2]) : "bad";
}

const numberOrNull = (text: string) => (text.trim() === "" ? null : Number(text));

/**
 * The old order type detail (the "Order Type" tab): Order Validation, Order Config, UPS
 * Shipping Config, Integration, Product Defaults, Equipment Setting Config, Communication,
 * ICD Code, Document Uploader and Resupply Questions, in the old order. They are the orders
 * module's order type setup; the resupply questions are resupply's question sets for the type.
 */
export function OrderTypeDetail({ orderType }: { orderType: ReferenceOption }) {
  const code = orderType.code;
  return (
    <div className="ca-admin-page ca-admin-flush">
      <h2 className="ca-admin-section-title">{orderType.label}</h2>
      <OrderValidation orderType={code} />
      <OrderConfig orderType={code} />
      <TypeProfileCard orderType={code} />
      <Shipping orderType={code} />
      <Integration orderType={code} />
      <ProductDefaults orderType={code} />
      <EquipmentSettings orderType={code} />
      <Communication orderType={code} />
      <IcdCodes orderType={code} />
      <Documents orderType={code} />
      <ResupplyQuestions orderType={orderType} />
    </div>
  );
}

/** The validations that run when an order of this type moves to a status (the orders
 *  module's check settings for the type). */
function OrderValidation({ orderType }: { orderType: string }) {
  const tenantId = useTenantId();
  const key = ["classic", "admin", "order-checks", tenantId];
  const settings = useQuery({ queryKey: key, queryFn: () => fetchCheckSettings(tenantId) });
  const [status, setStatus] = useState("done");
  return (
    <Card title="Order Validation">
      <LoadState loading={settings.isPending} error={settings.error}>
        {settings.data ? (
          <>
            <FormGrid>
              <SelectField
                label="When an order moves to"
                options={STATUSES.map((item) => ({ value: item, label: STATUS_LABEL[item] ?? item }))}
                value={status}
                onChange={(event) => setStatus(event.target.value)}
              />
            </FormGrid>
            <CheckEditor key={`${orderType}|${status}`} settings={settings.data} orderType={orderType} status={status} refreshKey={key} />
          </>
        ) : null}
      </LoadState>
    </Card>
  );
}

function CheckEditor({ settings, orderType, status, refreshKey }: { settings: CheckSettings; orderType: string; status: string; refreshKey: unknown[] }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const saved = settings.settings.find((item) => item.status === status && item.order_type === orderType);
  const [rows, setRows] = useState<CheckSetting[]>(saved?.checks ?? []);
  const canChange = access.canWrite("orders.change") || access.canManage;
  const of = (key: string) => rows.find((row) => row.key === key);
  const put = (key: string, patch: Partial<CheckSetting> | null) =>
    setRows((current) => {
      const others = current.filter((row) => row.key !== key);
      if (patch === null) return others;
      const row = current.find((item) => item.key === key) ?? { key, severity: "warning", kinds: [] };
      return [...others, { ...row, ...patch }];
    });

  return (
    <>
      <table className="ca-admin-matrix">
        <thead>
          <tr>
            <th>Validation</th>
            <th>Enabled</th>
            <th>Severity</th>
          </tr>
        </thead>
        <tbody>
          {settings.checks
            .filter((check) => check.available)
            .map((check) => {
              const row = of(check.key);
              return (
                <tr key={check.key}>
                  <td>{check.label}</td>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`Run ${check.label}`}
                      checked={Boolean(row)}
                      disabled={!canChange}
                      onChange={(event) => put(check.key, event.target.checked ? {} : null)}
                    />
                  </td>
                  <td>
                    <select
                      aria-label={`Severity of ${check.label}`}
                      value={row?.severity ?? "warning"}
                      disabled={!row || !canChange}
                      onChange={(event) => put(check.key, { severity: event.target.value })}
                    >
                      {SEVERITIES.map((item) => (
                        <option key={item.value} value={item.value}>
                          {item.label}
                        </option>
                      ))}
                    </select>
                  </td>
                </tr>
              );
            })}
        </tbody>
      </table>
      {saved ? <p className="cc-field-hint">Last saved {formatDateTime(saved.updated_at)}</p> : <p className="cc-field-hint">Settings for every type apply until this type has its own.</p>}
      {canChange ? (
        <div className="ca-admin-actions">
          <button
            type="button"
            className="cc-btn"
            disabled={action.busy}
            onClick={() => void action.run(() => saveCheckSettings(tenantId, status, orderType, rows), "Order validation saved successfully.", { refresh: [refreshKey] })}
          >
            Save
          </button>
        </div>
      ) : null}
    </>
  );
}

/** The old "Order Config": Tags, Order Approval Enabled, Legacy ID, Skip Billing
 *  Validation, Skip Insurance Claim, Resupply Enabled, Appointment Duration. */
function OrderConfig({ orderType }: { orderType: string }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const key = ["classic", "admin", "approval-types", tenantId];
  const approval = useQuery({ queryKey: key, queryFn: () => fetchApprovalTypes(tenantId) });
  const setup = useTypeSetup(orderType);
  const enabled = approval.data?.includes(orderType) ?? false;
  const canApprove = access.canWrite("orders.change") || access.canManage;
  return (
    <Card title="Order Config">
      <LoadState loading={approval.isPending || setup.query.isPending} error={approval.error ?? setup.query.error}>
        <FormGrid>
          <Checkbox
            label="Order Approval Enabled"
            checked={enabled}
            disabled={!canApprove || action.busy}
            onChange={(event) =>
              void action.run(() => saveApprovalType(tenantId, orderType, event.target.checked), "Order Config saved successfully.", { refresh: [key] })
            }
          />
        </FormGrid>
        {setup.query.data ? <ConfigForm key={setup.query.data.updated_at ?? "new"} start={setup.query.data} setup={setup} /> : null}
      </LoadState>
    </Card>
  );
}

function ConfigForm({ start, setup }: { start: TypeSetup; setup: ReturnType<typeof useTypeSetup> }) {
  const canChange = useCanChangeTypes();
  const tags = useOrdersList("order_tag");
  const [form, setForm] = useState(start);
  const [minutes, setMinutes] = useState(start.appointment_minutes === null ? "" : String(start.appointment_minutes));
  const [error, setError] = useState<string>();
  const disabled = !canChange;
  const save = () => {
    const appointment = numberOrNull(minutes);
    if (appointment !== null && (!Number.isInteger(appointment) || appointment < 5 || appointment > 1440)) {
      setError("Enter 5 to 1440 minutes");
      return;
    }
    setError(undefined);
    void setup.save(
      {
        tags: form.tags,
        legacy_id: form.legacy_id,
        skip_billing_validation: form.skip_billing_validation,
        skip_insurance_claim: form.skip_insurance_claim,
        resupply_enabled: form.resupply_enabled,
        appointment_minutes: appointment,
      },
      "Order Config saved successfully.",
    );
  };
  return (
    <>
      <FormGrid>
        <SelectField
          label="Tags"
          multiple
          options={tags}
          value={form.tags}
          disabled={disabled}
          hint={tags.length ? undefined : "Add tags to the Order type tag list first."}
          onChange={(event) => setForm({ ...form, tags: Array.from(event.target.selectedOptions, (option) => option.value) })}
        />
        <TextField label="Legacy ID" placeholder="Legacy ID" value={form.legacy_id} disabled={disabled} onChange={(event) => setForm({ ...form, legacy_id: event.target.value })} />
        <Checkbox
          label="Skip Billing Validation"
          checked={form.skip_billing_validation}
          disabled={disabled}
          onChange={(event) => setForm({ ...form, skip_billing_validation: event.target.checked })}
        />
        <Checkbox label="Skip Insurance Claim" checked={form.skip_insurance_claim} disabled={disabled} onChange={(event) => setForm({ ...form, skip_insurance_claim: event.target.checked })} />
        <Checkbox label="Resupply Enabled" checked={form.resupply_enabled} disabled={disabled} onChange={(event) => setForm({ ...form, resupply_enabled: event.target.checked })} />
        <TextField
          label="Appointment Duration"
          type="number"
          placeholder="Minutes"
          value={minutes}
          error={error}
          disabled={disabled}
          onChange={(event) => setMinutes(event.target.value)}
        />
      </FormGrid>
      {canChange ? (
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn" disabled={setup.busy} onClick={save}>
            Save Order Config
          </button>
        </div>
      ) : null}
    </>
  );
}

const GRAMS_A_POUND = 453.592;
const MM_AN_INCH = 25.4;

const typeInput = (found: OrderType) => ({
  description: found.description,
  position: found.position,
  parent_code: found.parent_code,
  delivery_type: found.delivery_type,
  diagnosis_rule: found.diagnosis_rule,
  packages: found.packages,
  ship_signature: found.ship_signature,
  approval_required: null,
});

/** The old "UPS Shipping Config": the first package a shipment of the type starts with
 *  (the type record's packages) and the value it declares (the setup). */
function Shipping({ orderType }: { orderType: string }) {
  const tenantId = useTenantId();
  const key = ["classic", "admin", "order-type-records", tenantId];
  const types = useQuery({ queryKey: key, queryFn: () => fetchOrderTypes(tenantId) });
  const setup = useTypeSetup(orderType);
  const record = types.data?.find((item) => item.code === orderType);
  return (
    <Card title="UPS Shipping Config">
      <LoadState loading={types.isPending || setup.query.isPending} error={types.error ?? setup.query.error}>
        {record && setup.query.data ? <ShippingForm key={`${record.updated_at}|${setup.query.data.updated_at}`} record={record} setup={setup} refreshKey={key} /> : null}
      </LoadState>
    </Card>
  );
}

/** The type's profile (t_0095): urgency, service or equipment, the dates it is in use and its
 *  usual claim route. Empty values leave the type as it was. */
export function TypeProfileCard({ orderType }: { orderType: string }) {
  const tenantId = useTenantId();
  const key = ["classic", "admin", "order-type-profile", tenantId, orderType];
  const profile = useQuery({ queryKey: key, queryFn: () => fetchTypeProfile(tenantId, orderType) });
  return (
    <Card title="Order Type Profile">
      <LoadState loading={profile.isPending} error={profile.error}>
        {profile.data ? <TypeProfileForm key={profile.data.updated_at ?? "new"} profile={profile.data} refreshKey={key} /> : null}
      </LoadState>
    </Card>
  );
}

function TypeProfileForm({ profile, refreshKey }: { profile: TypeProfile; refreshKey: unknown[] }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const canChange = useCanChangeTypes();
  const [form, setForm] = useState<TypeProfileInput>(profileInput(profile));
  const [error, setError] = useState<string>();
  const routes = profile.claim_routes.length ? profile.claim_routes : Object.keys(CLAIM_ROUTE_LABEL);
  const disabled = !canChange;
  const save = async () => {
    if (form.effective_from && form.effective_to && form.effective_to < form.effective_from) {
      setError("The end date is on or after the start date");
      return;
    }
    setError(undefined);
    await action.run(() => saveTypeProfile(tenantId, profile.code, form), "Order Type Profile saved successfully.", { refresh: [refreshKey] });
  };
  return (
    <>
      <p className="cc-field-hint">{profile.in_effect ? "In use today." : "Not in use today."} The claim route is a note for people; claims are routed by the routing matrix.</p>
      <FormGrid>
        <SelectField label="Urgency" placeholder="Not set" options={URGENCIES} value={form.urgency} disabled={disabled} onChange={(event) => setForm({ ...form, urgency: event.target.value as TypeProfileInput["urgency"] })} />
        <SelectField
          label="Service or Equipment"
          placeholder="Not set"
          options={SERVICE_KINDS}
          value={form.service_kind}
          disabled={disabled}
          onChange={(event) => setForm({ ...form, service_kind: event.target.value as TypeProfileInput["service_kind"] })}
        />
        <TextField label="Effective From" type="date" value={form.effective_from ?? ""} disabled={disabled} onChange={(event) => setForm({ ...form, effective_from: event.target.value || null })} />
        <TextField label="Effective To" type="date" value={form.effective_to ?? ""} error={error} disabled={disabled} onChange={(event) => setForm({ ...form, effective_to: event.target.value || null })} />
        <SelectField
          label="Claim Route"
          placeholder="Not set"
          options={routes.map((value) => ({ value, label: CLAIM_ROUTE_LABEL[value] ?? value }))}
          value={form.claim_route}
          disabled={disabled}
          onChange={(event) => setForm({ ...form, claim_route: event.target.value })}
        />
      </FormGrid>
      {canChange ? (
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
            Save Profile
          </button>
        </div>
      ) : null}
    </>
  );
}

const fixed = (value: number) => (Number.isInteger(value) ? String(value) : value.toFixed(2));

function ShippingForm({ record, setup, refreshKey }: { record: OrderType; setup: ReturnType<typeof useTypeSetup>; refreshKey: unknown[] }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const canChange = useCanChangeTypes();
  const first = record.packages[0];
  const [weight, setWeight] = useState(first ? fixed(first.weight_grams / GRAMS_A_POUND) : "");
  const [length, setLength] = useState(first?.length_mm ? fixed(first.length_mm / MM_AN_INCH) : "");
  const [width, setWidth] = useState(first?.width_mm ? fixed(first.width_mm / MM_AN_INCH) : "");
  const [height, setHeight] = useState(first?.height_mm ? fixed(first.height_mm / MM_AN_INCH) : "");
  const cents = setup.query.data?.declared_value_cents ?? 0;
  const [value, setValue] = useState(cents ? (cents / 100).toFixed(2) : "");
  const [error, setError] = useState<string>();
  const disabled = !canChange;

  const save = async () => {
    const pounds = numberOrNull(weight);
    const sides = [length, width, height].map(numberOrNull);
    const money = numberOrNull(value);
    if ((pounds !== null && !(pounds > 0 && pounds <= 154)) || sides.some((side) => side !== null && !(side >= 0 && side <= 118)) || (money !== null && !(money >= 0 && money <= 100000))) {
      setError("Enter a weight up to 154 lbs, sides up to 118 inches and a value up to $100,000");
      return;
    }
    if (pounds === null && sides.some((side) => side)) {
      setError("Enter the weight of the package");
      return;
    }
    setError(undefined);
    const mm = (side: number | null) => Math.round((side ?? 0) * MM_AN_INCH);
    const packages =
      pounds === null
        ? record.packages.slice(1)
        : [{ weight_grams: Math.max(1, Math.round(pounds * GRAMS_A_POUND)), length_mm: mm(sides[0]!), width_mm: mm(sides[1]!), height_mm: mm(sides[2]!) }, ...record.packages.slice(1)];
    await action.run(
      async () => {
        await saveOrderType(tenantId, record.code, { ...typeInput(record), packages });
        await saveTypeSetup(tenantId, record.code, { ...EMPTY_SETUP, ...setup.query.data, declared_value_cents: Math.round((money ?? 0) * 100) });
      },
      "UPS Shipping Config saved successfully.",
      { refresh: [refreshKey, setupKey(tenantId, record.code)] },
    );
  };

  return (
    <>
      <FormGrid>
        <TextField label="Weight (lbs)" placeholder="Weight (lbs)" type="number" value={weight} error={error} disabled={disabled} onChange={(event) => setWeight(event.target.value)} />
        <TextField label="Monetary Value" placeholder="Monetary Value" type="number" value={value} disabled={disabled} onChange={(event) => setValue(event.target.value)} />
        <TextField label="Dimensions" placeholder="Length" type="number" value={length} disabled={disabled} onChange={(event) => setLength(event.target.value)} />
        <TextField label="Width" placeholder="Width" type="number" value={width} disabled={disabled} onChange={(event) => setWidth(event.target.value)} />
        <TextField label="Height" placeholder="Height" type="number" value={height} disabled={disabled} onChange={(event) => setHeight(event.target.value)} />
      </FormGrid>
      {canChange ? (
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
            Save Shipping Config
          </button>
        </div>
      ) : null}
    </>
  );
}

/** The old "Integration": the device integrations the type's orders use. */
function Integration({ orderType }: { orderType: string }) {
  const setup = useTypeSetup(orderType);
  const canChange = useCanChangeTypes();
  const data = setup.query.data;
  return (
    <Card title="Integration">
      <LoadState loading={setup.query.isPending} error={setup.query.error}>
        <FormGrid>
          <Checkbox
            label="PAP Enabled"
            checked={data?.pap_enabled ?? false}
            disabled={!canChange || setup.busy}
            onChange={(event) => void setup.save({ pap_enabled: event.target.checked }, "Integration saved successfully.")}
          />
          <Checkbox
            label="FT Validation"
            checked={data?.ft_validation ?? false}
            disabled={!canChange || setup.busy}
            onChange={(event) => void setup.save({ ft_validation: event.target.checked }, "Integration saved successfully.")}
          />
        </FormGrid>
      </LoadState>
    </Card>
  );
}

interface LineRow extends TypeLine {
  index: number;
}

/** The old "Product Defaults": the lines a new order of the type gets. */
function ProductDefaults({ orderType }: { orderType: string }) {
  const tenantId = useTenantId();
  const confirm = useConfirm();
  const action = useAdminAction();
  const canChange = useCanChangeTypes();
  const key = ["classic", "admin", "type-lines", tenantId, orderType];
  const lines = useQuery({ queryKey: key, queryFn: () => fetchTypeLines(tenantId, orderType) });
  const [adding, setAdding] = useState(false);
  const all = lines.data ?? [];
  const save = (next: TypeLine[], message: string, after?: () => void) =>
    action.run(() => saveTypeLines(tenantId, orderType, next), message, { refresh: [key], ...(after ? { after } : {}) });
  const yes = (value: boolean | undefined) => (value ? "Yes" : "No");
  const columns: GridColumn<LineRow>[] = [
    { id: "quantity", header: "Qty" },
    { id: "code", header: "HCPCS" },
    { id: "setup", header: "Set-Up Duration(HH:MM)", value: (row) => clock(row.setup_minutes) },
    { id: "pickup", header: "P/U Duration(HH:MM)", value: (row) => clock(row.pickup_minutes) },
    { id: "exchange", header: "Exchange Duration(HH:MM)", value: (row) => clock(row.exchange_minutes) },
    { id: "vendor", header: "Vendor ProductID", value: (row) => row.vendor_product_id ?? "" },
    { id: "main", header: "Primary", value: (row) => yes(row.main) },
    { id: "paper", header: "CMN/RX Default", value: (row) => yes(row.paper_default) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange ? (
          <button
            type="button"
            className="ca-admin-link"
            onClick={async () => {
              if (await confirm({ message: `Remove ${row.code} from the product defaults?`, danger: true }))
                await save(
                  all.filter((_, at) => at !== row.index),
                  "Product removed successfully.",
                );
            }}
          >
            Remove
          </button>
        ) : null,
    },
  ];
  return (
    <Card title="Product Defaults">
      <LoadState loading={lines.isPending} error={lines.error}>
        <DataGrid
          label="Product Defaults"
          columns={columns}
          rows={all.map((line, index) => ({ ...line, index }))}
          rowKey={(row) => `${row.branch_id ?? ""}|${row.code}`}
          defaultPageSize={10}
          toolbar={
            canChange ? (
              <GridButtons>
                <button type="button" className="cc-btn" onClick={() => setAdding(true)}>
                  Add Product
                </button>
              </GridButtons>
            ) : undefined
          }
        />
      </LoadState>
      {adding ? (
        <ProductDialog
          busy={action.busy}
          onClose={() => setAdding(false)}
          onSave={(line) => {
            const clear = (item: TypeLine) => (item.branch_id === null ? { ...item, main: line.main ? false : item.main, paper_default: line.paper_default ? false : item.paper_default } : item);
            void save([...all.map(clear), line], "Product added successfully.", () => setAdding(false));
          }}
        />
      ) : null}
    </Card>
  );
}

function ProductDialog({ busy, onClose, onSave }: { busy: boolean; onClose: () => void; onSave: (line: TypeLine) => void }) {
  const [code, setCode] = useState("");
  const [quantity, setQuantity] = useState("1");
  const [times, setTimes] = useState({ setup: "", pickup: "", exchange: "" });
  const [vendor, setVendor] = useState("");
  const [main, setMain] = useState(false);
  const [paper, setPaper] = useState(false);
  const [error, setError] = useState<string>();
  const save = () => {
    const qty = Number(quantity);
    const minutes = [times.setup, times.pickup, times.exchange].map(minutesOf);
    if (!code.trim()) return setError("HCPCS is Required");
    if (!Number.isInteger(qty) || qty < 1 || qty > 9999) return setError("Qty is 1 to 9999");
    if (minutes.includes("bad")) return setError("Write durations as HH:MM");
    setError(undefined);
    const [setupMinutes, pickupMinutes, exchangeMinutes] = minutes as (number | null)[];
    onSave({
      code: code.trim().toUpperCase(),
      quantity: qty,
      branch_id: null,
      price_type: "",
      modifiers: [],
      setup_minutes: setupMinutes ?? null,
      pickup_minutes: pickupMinutes ?? null,
      exchange_minutes: exchangeMinutes ?? null,
      vendor_product_id: vendor.trim(),
      main,
      paper_default: paper,
    });
  };
  return (
    <Dialog
      title="Add Product"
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
      <FormGrid>
        <TextField label="HCPCS" required value={code} error={error} onChange={(event) => setCode(event.target.value)} />
        <TextField label="Qty" type="number" value={quantity} onChange={(event) => setQuantity(event.target.value)} />
        <TextField label="Set-Up Duration(HH:MM)" placeholder="HH:MM" value={times.setup} onChange={(event) => setTimes({ ...times, setup: event.target.value })} />
        <TextField label="P/U Duration(HH:MM)" placeholder="HH:MM" value={times.pickup} onChange={(event) => setTimes({ ...times, pickup: event.target.value })} />
        <TextField label="Exchange Duration(HH:MM)" placeholder="HH:MM" value={times.exchange} onChange={(event) => setTimes({ ...times, exchange: event.target.value })} />
        <TextField label="Vendor ProductID" value={vendor} onChange={(event) => setVendor(event.target.value)} />
        <Checkbox label="Primary" checked={main} onChange={(event) => setMain(event.target.checked)} />
        <Checkbox label="CMN/RX Default" checked={paper} onChange={(event) => setPaper(event.target.checked)} />
      </FormGrid>
    </Dialog>
  );
}

const KIND_LABEL = Object.fromEntries(FIELD_KINDS.map((kind) => [kind.value, kind.label]));

/** The old "Equipment Setting Config": the device settings the type's orders keep. */
function EquipmentSettings({ orderType }: { orderType: string }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const canChange = useCanChangeTypes();
  const key = ["classic", "admin", "device-fields", tenantId, orderType];
  const fields = useQuery({ queryKey: key, queryFn: () => fetchDeviceFields(tenantId, orderType) });
  const [adding, setAdding] = useState(false);
  const all = fields.data ?? [];
  const save = (next: DeviceField[], message: string, after?: () => void) =>
    action.run(() => saveDeviceFields(tenantId, orderType, next), message, { refresh: [key], ...(after ? { after } : {}) });
  const columns: GridColumn<DeviceField>[] = [
    { id: "kind", header: "Field Type", value: (row) => KIND_LABEL[row.kind] ?? row.kind },
    { id: "data", header: "Data Type", value: (row) => (row.kind === "choice" ? row.choices.join(", ") : row.unit) },
    { id: "label", header: "Field Label" },
    { id: "default_value", header: "Default Value", value: (row) => row.default_value ?? "" },
    { id: "required_on_save", header: "Required On Save", value: (row) => (row.required_on_save ? "Yes" : "No") },
    { id: "required_on_sign", header: "Required On Sign", value: (row) => (row.required_on_sign ? "Yes" : "No") },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange ? (
          <button
            type="button"
            className="ca-admin-link"
            onClick={() =>
              void save(
                all.map((item) => (item.key === row.key ? { ...item, active: !item.active } : item)),
                "Equipment Setting Config saved successfully.",
              )
            }
          >
            {row.active ? "Deactivate" : "Activate"}
          </button>
        ) : (
          activeLabel(row.active)
        ),
    },
  ];
  return (
    <Card title="Equipment Setting Config">
      <LoadState loading={fields.isPending} error={fields.error}>
        <DataGrid
          label="Equipment Setting Config"
          columns={columns}
          rows={all}
          rowKey={(row) => row.key}
          defaultPageSize={10}
          toolbar={
            canChange ? (
              <GridButtons>
                <button type="button" className="cc-btn" onClick={() => setAdding(true)}>
                  Add Field
                </button>
              </GridButtons>
            ) : undefined
          }
        />
      </LoadState>
      {adding ? (
        <FieldDialog
          taken={all.map((item) => item.key)}
          busy={action.busy}
          onClose={() => setAdding(false)}
          onSave={(field) => void save([...all, field], "Field added successfully.", () => setAdding(false))}
        />
      ) : null}
    </Card>
  );
}

function FieldDialog({ taken, busy, onClose, onSave }: { taken: string[]; busy: boolean; onClose: () => void; onSave: (field: DeviceField) => void }) {
  const [label, setLabel] = useState("");
  const [kind, setKind] = useState("text");
  const [unit, setUnit] = useState("");
  const [choices, setChoices] = useState("");
  const [value, setValue] = useState("");
  const [onSaveRequired, setOnSaveRequired] = useState(false);
  const [onSign, setOnSign] = useState(false);
  const [error, setError] = useState<string>();
  const save = () => {
    if (!label.trim()) return setError("Field Label is Required");
    const list = choices.split(",").map((item) => item.trim()).filter(Boolean);
    if (kind === "choice" && !list.length) return setError("List the choices, separated by commas");
    setError(undefined);
    let key = label.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/^(\d)/, "f_$1").slice(0, 36) || "field";
    for (let n = 2; taken.includes(key); n += 1) key = `${key.replace(/_\d+$/, "")}_${n}`;
    onSave({
      key,
      label: label.trim(),
      kind,
      unit: kind === "choice" ? "" : unit.trim(),
      choices: kind === "choice" ? list : [],
      active: true,
      default_value: value.trim(),
      required_on_save: onSaveRequired,
      required_on_sign: onSign,
    });
  };
  return (
    <Dialog
      title="Add Field"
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
      <FormGrid>
        <SelectField label="Field Type" options={FIELD_KINDS} value={kind} onChange={(event) => setKind(event.target.value)} />
        <TextField label="Field Label" required value={label} error={error} onChange={(event) => setLabel(event.target.value)} />
        {kind === "choice" ? (
          <TextField label="Choices" placeholder="Low, Medium, High" value={choices} onChange={(event) => setChoices(event.target.value)} />
        ) : (
          <TextField label="Data Type" placeholder="Unit, such as cm H2O" value={unit} onChange={(event) => setUnit(event.target.value)} />
        )}
        <TextField label="Default Value" value={value} onChange={(event) => setValue(event.target.value)} />
        <Checkbox label="Required On Save" checked={onSaveRequired} onChange={(event) => setOnSaveRequired(event.target.checked)} />
        <Checkbox label="Required On Sign" checked={onSign} onChange={(event) => setOnSign(event.target.checked)} />
      </FormGrid>
    </Dialog>
  );
}

interface FormRow {
  kind: string;
  title: string;
  required: boolean;
  signature: boolean;
  own: boolean;
  updated_at: string | null;
}

/** The old "Communication" section: the paperwork sent and signed for this type (the
 *  orders module's form wording; a type without its own uses the wording for every type). */
function Communication({ orderType }: { orderType: string }) {
  const tenantId = useTenantId();
  const templates = useQuery({ queryKey: ["classic", "admin", "form-templates", tenantId], queryFn: () => fetchFormTemplates(tenantId) });
  const all = templates.data?.templates ?? [];
  const byKind = new Map<string, FormRow>();
  for (const item of all) {
    if (item.order_type !== "" && item.order_type !== orderType) continue;
    const before = byKind.get(item.kind);
    if (before?.own) continue;
    byKind.set(item.kind, { kind: item.kind, title: item.title, required: item.required, signature: item.signature, own: item.order_type === orderType, updated_at: item.updated_at });
  }
  const columns: GridColumn<FormRow>[] = [
    { id: "title", header: "Title" },
    { id: "required", header: "Required", value: (row) => (row.required ? "Yes" : "No") },
    { id: "signature", header: "Signature", value: (row) => (row.signature ? "Yes" : "No") },
    { id: "own", header: "Wording", value: (row) => (row.own ? "This type" : "Every type") },
    { id: "updated_at", header: "Updated On", value: (row) => row.updated_at ?? "", cell: (row) => formatDateTime(row.updated_at) },
  ];
  return (
    <Card title="Communication">
      <LoadState loading={templates.isPending} error={templates.error}>
        <DataGrid label="Communication" columns={columns} rows={[...byKind.values()]} rowKey={(row) => row.kind} defaultPageSize={10} />
      </LoadState>
    </Card>
  );
}

/** The old "ICD Code": the diagnosis codes the type's orders may carry. */
function IcdCodes({ orderType }: { orderType: string }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const canChange = useCanChangeTypes();
  const key = ["classic", "admin", "type-diagnoses", tenantId, orderType];
  const diagnoses = useQuery({ queryKey: key, queryFn: () => fetchTypeDiagnoses(tenantId, orderType) });
  const [q, setQ] = useState("");
  const found = useQuery({
    queryKey: ["classic", "admin", "icd", tenantId, q.trim()],
    enabled: q.trim().length >= 2,
    queryFn: () => searchIcd(tenantId, q.trim()),
  });
  const codes = diagnoses.data?.codes ?? [];
  const save = (next: string[], message: string) => action.run(() => saveTypeDiagnoses(tenantId, orderType, next), message, { refresh: [key] });
  const RULES: Record<string, string> = { any: "Any diagnosis", warn: "Warn when a diagnosis is not on the list", limit: "Only diagnoses on the list" };
  return (
    <Card title="ICD Code">
      <LoadState loading={diagnoses.isPending} error={diagnoses.error}>
        <FormGrid>
          <TextField
            label="ICD Code"
            placeholder="Search by code or words"
            value={q}
            disabled={!canChange}
            hint={`How the list is used: ${RULES[diagnoses.data?.rule ?? "any"] ?? diagnoses.data?.rule}`}
            onChange={(event) => setQ(event.target.value)}
          />
        </FormGrid>
        {q.trim().length >= 2 ? (
          <ul className="ca-admin-tree-list" aria-label="ICD search results">
            {(found.data?.codes ?? []).map((item) => (
              <li key={item.code}>
                <button
                  type="button"
                  disabled={codes.includes(item.code) || action.busy}
                  onClick={() => void save([...codes, item.code], "ICD Code added successfully.").then(() => setQ(""))}
                >
                  {item.code} {item.description}
                </button>
              </li>
            ))}
            {found.isSuccess && !found.data.codes.length ? <li className="ca-admin-empty">{found.data.loaded ? "No codes found" : "The ICD code file is not loaded yet."}</li> : null}
          </ul>
        ) : null}
        <ul className="ca-admin-tree-list" aria-label="ICD codes of the type">
          {codes.map((code) => (
            <li key={code}>
              <span>{code}</span>
              {canChange ? (
                <button type="button" className="ca-admin-link" aria-label={`Remove ${code}`} disabled={action.busy} onClick={() => void save(codes.filter((item) => item !== code), "ICD Code removed successfully.")}>
                  Remove
                </button>
              ) : null}
            </li>
          ))}
          {!codes.length ? <li className="ca-admin-empty">No ICD codes: any diagnosis is accepted</li> : null}
        </ul>
      </LoadState>
    </Card>
  );
}

interface DocumentRow extends TypeTemplate {
  number: number;
}

/** The old "Document Uploader": the PDFs kept for the type, printed from its orders. */
function Documents({ orderType }: { orderType: string }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const canChange = useCanChangeTypes();
  const key = ["classic", "admin", "type-templates", tenantId, orderType];
  const templates = useQuery({ queryKey: key, queryFn: () => fetchTypeTemplates(tenantId, orderType) });
  const [title, setTitle] = useState("");
  const [error, setError] = useState<string>();
  const upload = async (file: File) => {
    const name = title.trim() || file.name.replace(/\.pdf$/i, "");
    setError(undefined);
    await action.run(async () => addTypeTemplate(tenantId, orderType, name, "OFRM", await fileData(file)), "Document uploaded successfully.", {
      refresh: [key],
      after: () => setTitle(""),
    });
  };
  const columns: GridColumn<DocumentRow>[] = [
    { id: "number", header: "Sr. No." },
    { id: "document_kind", header: "Document", value: (row) => `${row.document_kind}${row.active ? "" : " (Inactive)"}` },
    { id: "title", header: "Title" },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange ? (
          <button
            type="button"
            className="ca-admin-link"
            onClick={() => void action.run(() => setTypeTemplateActive(tenantId, row.id, !row.active), "Document updated successfully.", { refresh: [key] })}
          >
            {row.active ? "Deactivate" : "Activate"}
          </button>
        ) : null,
    },
  ];
  return (
    <Card title="Document Uploader">
      <LoadState loading={templates.isPending} error={templates.error}>
        {canChange ? (
          <FormGrid>
            <TextField label="Title" placeholder="Title" value={title} error={error} onChange={(event) => setTitle(event.target.value)} />
            <FileUpload accept=".pdf" multiple={false} maxMb={10} label="Browse" disabled={action.busy} onFiles={(files) => void (files[0] ? upload(files[0]) : undefined)} />
          </FormGrid>
        ) : null}
        <DataGrid
          label="Documents"
          columns={columns}
          rows={(templates.data ?? []).map((item, index) => ({ ...item, number: index + 1 }))}
          rowKey={(row) => row.id}
          defaultPageSize={10}
        />
      </LoadState>
    </Card>
  );
}

interface QuestionRow {
  id: string;
  set: QuestionSet;
  key: string;
  text: string;
  kind: string;
  choices: string;
  own: boolean;
  skip_on: string;
  person_on: string;
}

const ANSWER_LABEL = Object.fromEntries(ANSWER_KINDS.map((kind) => [kind.value, kind.label]));
const RESUPPLY_KINDS = ANSWER_KINDS.filter((kind) => kind.value !== "date");

/** The old "Resupply Questions": what resupply asks before a resupply of the type ships
 *  (resupply's question sets for this type or for every type). A question added here goes
 *  to the set of this type's own. */
function ResupplyQuestions({ orderType }: { orderType: ReferenceOption }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const confirm = useConfirm();
  const canChange = useCanChangeTypes();
  const key = ["classic", "admin", "resupply-question-sets", tenantId];
  const sets = useQuery({ queryKey: key, queryFn: () => fetchQuestionSets(tenantId) });
  const [adding, setAdding] = useState(false);
  const code = orderType.code;
  const applying = (sets.data ?? []).filter((set) => set.active && (!set.order_types?.length || set.order_types.includes(code)));
  const own = (sets.data ?? []).find((set) => set.order_types?.length === 1 && set.order_types[0] === code && set.active);
  const rows: QuestionRow[] = applying.flatMap((set) =>
    set.questions.map((question) => ({
      id: `${set.id}|${question.key}`,
      set,
      key: question.key,
      text: question.text,
      kind: ANSWER_LABEL[question.kind ?? "yes_no"] ?? question.kind ?? "",
      choices: (question.choices ?? []).join(", "),
      own: Boolean(set.order_types?.length),
      skip_on: question.skip_on ?? "",
      person_on: question.person_on ?? "",
    })),
  );
  const body = (set: QuestionSet) => ({ name: set.name, codes: set.codes, payer_id: set.payer_id, order_types: set.order_types ?? [], questions: set.questions, active: set.active });
  const remove = async (row: QuestionRow) => {
    if (!(await confirm({ message: `Remove the question "${row.text}"?`, danger: true }))) return;
    const left = row.set.questions.filter((question) => question.key !== row.key);
    await action.run(
      () => saveQuestionSet(tenantId, left.length ? { ...body(row.set), questions: left } : { ...body(row.set), active: false }, row.set.id),
      "Question removed successfully.",
      { refresh: [key] },
    );
  };
  const columns: GridColumn<QuestionRow>[] = [
    { id: "text", header: "Question" },
    { id: "kind", header: "Answer Type" },
    { id: "choices", header: "Choices" },
    { id: "set", header: "Question Set", value: (row) => row.set.name },
    { id: "own", header: "Order Type", value: (row) => (row.own ? orderType.label : "Every type") },
    { id: "skip_on", header: "Skips The Item On" },
    { id: "person_on", header: "Needs A Person On" },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange && row.set.id === own?.id ? (
          <button type="button" className="ca-admin-link" onClick={() => void remove(row)}>
            Remove
          </button>
        ) : null,
    },
  ];
  return (
    <Card title="Resupply Questions">
      <LoadState loading={sets.isPending} error={sets.error}>
        <DataGrid
          label="Resupply Questions"
          columns={columns}
          rows={rows}
          rowKey={(row) => row.id}
          defaultPageSize={10}
          toolbar={
            canChange ? (
              <GridButtons>
                <button type="button" className="cc-btn" onClick={() => setAdding(true)}>
                  Add Question
                </button>
              </GridButtons>
            ) : undefined
          }
        />
      </LoadState>
      {adding ? (
        <QuestionDialog
          busy={action.busy}
          onClose={() => setAdding(false)}
          onSave={(question) =>
            void action.run(
              () => {
                if (own) {
                  const taken = own.questions.map((item) => item.key);
                  let k = question.key;
                  for (let n = 2; taken.includes(k); n += 1) k = `${question.key}_${n}`;
                  return saveQuestionSet(tenantId, { ...body(own), questions: [...own.questions, { ...question, key: k }] }, own.id);
                }
                return saveQuestionSet(tenantId, { name: `${orderType.label} questions`, codes: [], payer_id: "", order_types: [code], questions: [question], active: true });
              },
              "Question added successfully.",
              { refresh: [key], after: () => setAdding(false) },
            )
          }
        />
      ) : null}
    </Card>
  );
}

function QuestionDialog({
  busy,
  onClose,
  onSave,
}: {
  busy: boolean;
  onClose: () => void;
  onSave: (question: { key: string; text: string; kind: "yes_no" | "number" | "choice" | "text"; choices: string[]; required: boolean }) => void;
}) {
  const [text, setText] = useState("");
  const [kind, setKind] = useState<"yes_no" | "number" | "choice" | "text">("yes_no");
  const [choices, setChoices] = useState("");
  const [error, setError] = useState<string>();
  const save = () => {
    if (!text.trim()) return setError("Question is Required");
    const list = choices.split(",").map((item) => item.trim()).filter(Boolean);
    if (kind === "choice" && (list.length < 2 || list.length > 6)) return setError("List two to six choices, separated by commas");
    setError(undefined);
    const key = text.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/^(\d)/, "q_$1").slice(0, 34) || "question";
    onSave({ key, text: text.trim(), kind, choices: kind === "choice" ? list : [], required: true });
  };
  return (
    <Dialog
      title="Add Question"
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
      <FormGrid>
        <TextField label="Question" required value={text} error={error} onChange={(event) => setText(event.target.value)} />
        <SelectField label="Answer Type" options={RESUPPLY_KINDS} value={kind} onChange={(event) => setKind(event.target.value as typeof kind)} />
        {kind === "choice" ? <TextField label="Choices" placeholder="Yes, No, Not sure" value={choices} onChange={(event) => setChoices(event.target.value)} /> : null}
      </FormGrid>
    </Dialog>
  );
}

const AI_KINDS = [
  { value: "qualification", label: "Qualification" },
  { value: "documentation", label: "Documentation" },
];

/** The old "AI Config" tab: rules an AI employee reads to qualify orders of the type, with
 *  the least score an order needs (the type's setup). */
export function AiConfigTab({ orderType }: { orderType: string }) {
  const tenantId = useTenantId();
  const setup = useTypeSetup(orderType);
  const canChange = useCanChangeTypes();
  const people = useQuery({ queryKey: ["classic", "admin", "active-members", tenantId], queryFn: () => activeMembers(tenantId) });
  const [editing, setEditing] = useState<AiConfig | "new" | null>(null);
  const names = new Map((people.data ?? []).map((member) => [member.user_id, member.full_name || member.email]));
  const configs = setup.query.data?.ai_configs ?? [];
  const put = (next: AiConfig[], message: string, after?: () => void) =>
    void setup.save({ ai_configs: next }, message).then((saved) => (saved && after ? after() : undefined));
  const columns: GridColumn<AiConfig>[] = [
    { id: "status", header: "Status", value: (row) => activeLabel(row.active), cell: (row) => <StatusChip status={activeLabel(row.active)} /> },
    { id: "name", header: "Name" },
    { id: "kind", header: "Type", value: (row) => AI_KINDS.find((kind) => kind.value === row.kind)?.label ?? row.kind },
    { id: "minimum_percent", header: "Minimum Qualification(%)" },
    { id: "created_by", header: "Created By", value: (row) => (row.created_by ? (names.get(row.created_by) ?? "") : "") },
    { id: "created_at", header: "Created On", value: (row) => row.created_at ?? "", cell: (row) => formatDateTime(row.created_at) },
    {
      id: "history",
      header: "Rule History",
      value: (row) => row.updated_at ?? "",
      cell: (row) => (row.rule_url ? <a href={row.rule_url} target="_blank" rel="noreferrer">Changed {formatDateTime(row.updated_at)}</a> : `Changed ${formatDateTime(row.updated_at)}`),
    },
  ];
  return (
    <div className="ca-admin-page ca-admin-flush">
      <LoadState loading={setup.query.isPending} error={setup.query.error}>
        <DataGrid
          label="AI Config"
          columns={columns}
          rows={configs}
          rowKey={(row) => row.id ?? row.name}
          defaultPageSize={10}
          onRowClick={canChange ? (row) => setEditing(row) : undefined}
          toolbar={
            canChange ? (
              <GridButtons>
                <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                  Add AI Config
                </button>
              </GridButtons>
            ) : undefined
          }
        />
      </LoadState>
      {editing ? (
        <AiConfigDialog
          config={editing === "new" ? null : editing}
          busy={setup.busy}
          onClose={() => setEditing(null)}
          onSave={(config) =>
            put(
              editing === "new" ? [...configs, config] : configs.map((item) => (item.id === config.id ? config : item)),
              editing === "new" ? "AI Config added successfully." : "AI Config updated successfully.",
              () => setEditing(null),
            )
          }
        />
      ) : null}
    </div>
  );
}

function AiConfigDialog({ config, busy, onClose, onSave }: { config: AiConfig | null; busy: boolean; onClose: () => void; onSave: (config: AiConfig) => void }) {
  const [name, setName] = useState(config?.name ?? "");
  const [kind, setKind] = useState(config?.kind ?? "qualification");
  const [minimum, setMinimum] = useState(String(config?.minimum_percent ?? ""));
  const [url, setUrl] = useState(config?.rule_url ?? "");
  const [active, setActive] = useState(config?.active ?? true);
  const [errors, setErrors] = useState<{ name?: string; minimum?: string; url?: string }>({});
  const save = () => {
    const found: typeof errors = {};
    const percent = Number(minimum || "0");
    if (!name.trim()) found.name = "Config Name is Required";
    if (!Number.isInteger(percent) || percent < 0 || percent > 100) found.minimum = "Enter 0 to 100";
    if (url.trim() && !/^https:\/\/\S+\.\S+$/i.test(url.trim())) found.url = "The rule URL starts with https://";
    setErrors(found);
    if (Object.keys(found).length) return;
    onSave({ ...(config ?? { created_at: null, created_by: null, updated_at: null }), id: config?.id ?? null, name: name.trim(), kind, minimum_percent: percent, rule_url: url.trim(), active });
  };
  return (
    <Dialog
      title={config ? "Edit AI Config" : "Add AI Config"}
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
      <h3 className="ca-admin-section-title">Config Information</h3>
      <FormGrid>
        <TextField label="Config Name" required value={name} error={errors.name} onChange={(event) => setName(event.target.value)} />
        <SelectField label="Type" options={AI_KINDS} value={kind} onChange={(event) => setKind(event.target.value)} />
        <TextField label="Minimum Qualification" type="number" placeholder="%" value={minimum} error={errors.minimum} onChange={(event) => setMinimum(event.target.value)} />
        <TextField label="Rule URL" placeholder="https://" value={url} error={errors.url} onChange={(event) => setUrl(event.target.value)} />
        <Checkbox label="Active" checked={active} onChange={(event) => setActive(event.target.checked)} />
      </FormGrid>
    </Dialog>
  );
}

