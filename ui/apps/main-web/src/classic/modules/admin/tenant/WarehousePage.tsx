import type { InventoryLocationDetailsModel } from "@connect/api-contracts";
import { useQueries, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  addLocation,
  addServiceAreas,
  BLANK_PLACE,
  fetchLocations,
  fetchServiceAreas,
  LOCATION_KIND,
  removeServiceArea,
  saveLocation,
  saveServiceArea,
  type Location,
  type Place,
  type ServiceArea,
} from "../../../../features/inventory/api";
import { fetchBranches, fetchPeople } from "../../../../features/workspace/api";
import {
  AddressBlock,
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
  US_STATES,
  useClassicAccess,
  useConfirm,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { GridButtons, activeLabel, formatDate, useAdminAction, useTenantId } from "../shared";

/**
 * The old "Warehouse" page: the Warehouse tab (grid: Status, Warehouse, Legacy Id,
 * Warehouse Type, Phone, Email, Fax; the Warehouse Information dialog) and the "Warehouse
 * Allocation" tab (zip codes each warehouse serves, on which days, between which dates).
 * Warehouses are the inventory module's locations; the location code is the old "Legacy Id".
 */
export function WarehousePage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Warehouse"
        items={[
          { id: "wareHosueList", label: "Warehouse", content: <Warehouses /> },
          { id: "wareHouseAllicationList", label: "Warehouse Allocation", content: <Allocation /> },
        ]}
      />
    </div>
  );
}

const KINDS = Object.entries(LOCATION_KIND).map(([value, label]) => ({ value, label }));
const warehousesKey = (tenantId: string) => ["classic", "admin", "warehouses", tenantId];

function Warehouses() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const key = warehousesKey(tenantId);
  const locations = useQuery({ queryKey: key, queryFn: () => fetchLocations(tenantId, true) });
  const [editing, setEditing] = useState<Location | "new" | null>(null);
  const canChange = access.canWrite("inventory.settings.change") || access.canManage;

  const columns: GridColumn<Location>[] = [
    {
      id: "status",
      header: "Status",
      value: (row) => activeLabel(row.active),
      cell: (row) => <StatusChip status={activeLabel(row.active)} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
      width: 110,
    },
    { id: "name", header: "Warehouse" },
    { id: "code", header: "Legacy Id" },
    { id: "kind", header: "Warehouse Type", value: (row) => LOCATION_KIND[row.kind] ?? row.kind, filter: { options: KINDS.map((kind) => ({ value: kind.label, label: kind.label })) } },
    { id: "phone", header: "Phone", value: (row) => row.place.phone ?? "" },
    { id: "email", header: "Email", value: (row) => row.place.email ?? "" },
    { id: "fax", header: "Fax", value: (row) => row.place.fax ?? "" },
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
            onClick={async (event) => {
              event.stopPropagation();
              if (await confirm({ message: `${row.active ? "Deactivate" : "Activate"} ${row.name}?`, danger: row.active }))
                await action.run(() => saveLocation(tenantId, row.id, { name: row.name, active: !row.active }), "Warehouse updated successfully.", {
                  refresh: [key],
                });
            }}
          >
            {row.active ? "Deactivate" : "Activate"}
          </button>
        ) : null,
    },
  ];

  return (
    <LoadState loading={locations.isPending} error={locations.error} onRetry={() => void locations.refetch()}>
      <DataGrid
        label="Warehouse"
        columns={columns}
        rows={locations.data ?? []}
        rowKey={(row) => row.id}
        onRowClick={canChange ? (row) => setEditing(row) : undefined}
        storageKey="admin-warehouses"
        exportName="warehouses"
        toolbar={
          canChange ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                Add Warehouse
              </button>
            </GridButtons>
          ) : undefined
        }
      />
      {editing ? (
        <WarehouseDialog location={editing === "new" ? null : editing} others={locations.data ?? []} refreshKey={key} onClose={() => setEditing(null)} />
      ) : null}
    </LoadState>
  );
}

type Details = Required<Omit<InventoryLocationDetailsModel, "permit" | "billing">> & {
  permit: Required<NonNullable<InventoryLocationDetailsModel["permit"]>>;
  billing: Required<NonNullable<InventoryLocationDetailsModel["billing"]>>;
};

function detailsOf(location: Location | null): Details {
  const saved = location?.details;
  return {
    servicing_location_id: saved?.servicing_location_id ?? null,
    auto_purchase: saved?.auto_purchase ?? false,
    reorder_alert: saved?.reorder_alert ?? null,
    description: saved?.description ?? "",
    contact_last_name: saved?.contact_last_name ?? "",
    mobile: saved?.mobile ?? "",
    permit: { number: "", kind: "", authority: "", issued_on: null, expires_on: null, ...(saved?.permit ?? {}) },
    billing: { company: "", line1: "", line2: "", city: "", region: "", postal_code: "", ...(saved?.billing ?? {}) },
  };
}

function WarehouseDialog({
  location,
  others,
  refreshKey,
  onClose,
}: {
  location: Location | null;
  others: Location[];
  refreshKey: unknown[];
  onClose: () => void;
}) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const branches = useQuery({ queryKey: ["classic", "admin", "branches", tenantId], queryFn: () => fetchBranches(tenantId) });
  const [name, setName] = useState(location?.name ?? "");
  const [code, setCode] = useState(location?.code ?? "");
  const [kind, setKind] = useState(location?.kind ?? "warehouse");
  const [branch, setBranch] = useState(location?.branch_id ?? "");
  const [place, setPlace] = useState<Place>({ ...BLANK_PLACE, ...(location?.place ?? {}) } as Place);
  const [details, setDetails] = useState<Details>(() => detailsOf(location));
  const [reorder, setReorder] = useState(location?.details?.reorder_alert != null ? String(location.details.reorder_alert) : "");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const setPlaceField = (field: keyof Place) => (value: string) => setPlace((before) => ({ ...before, [field]: value }));
  const setDetail = <K extends keyof Details>(field: K) => (value: Details[K]) => setDetails((before) => ({ ...before, [field]: value }));
  const setPermit = (field: keyof Details["permit"]) => (value: string) =>
    setDetails((before) => ({ ...before, permit: { ...before.permit, [field]: field.endsWith("_on") ? value || null : value } }));
  const servicing = others.filter((item) => item.id !== location?.id && (item.active || item.id === details.servicing_location_id));

  const save = async () => {
    const found: Record<string, string> = {};
    if (!name.trim()) found.name = "Name is Required";
    if (!location && !code.trim()) found.code = "Legacy Id is Required";
    if (reorder && !/^\d+$/.test(reorder.trim())) found.reorder = "Enter a whole number";
    if (details.mobile && !/^\D*1?\D*(\d\D*){10}$/.test(details.mobile)) found.mobile = "Enter a 10 digit number";
    const { issued_on, expires_on } = details.permit;
    if (issued_on && expires_on && expires_on < issued_on) found.expires = "Expires before it is issued";
    setErrors(found);
    if (Object.keys(found).length) return;
    const sent: InventoryLocationDetailsModel = { ...details, reorder_alert: reorder.trim() ? Number(reorder.trim()) : null };
    await action.run(
      () =>
        location
          ? saveLocation(tenantId, location.id, { name: name.trim(), branch_id: branch || null, place, details: sent })
          : addLocation(tenantId, { code: code.trim(), name: name.trim(), kind: kind as "warehouse", branch_id: branch || null, place, details: sent }),
      location ? "Warehouse updated successfully." : "Warehouse added successfully.",
      { refresh: [refreshKey], after: onClose },
    );
  };

  return (
    <Dialog
      title={location ? "Edit Warehouse" : "Add Warehouse"}
      onClose={onClose}
      width={860}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <h3 className="ca-admin-section-title">Warehouse Information</h3>
      <FormGrid>
        <TextField label="Name" required value={name} error={errors.name} onChange={(event) => setName(event.target.value)} />
        <SelectField label="Warehouse Type" options={KINDS} value={kind} disabled={Boolean(location)} onChange={(event) => setKind(event.target.value)} />
        <SelectField
          label="Servicing Warehouse"
          placeholder="Select"
          options={servicing.map((item) => ({ value: item.id, label: item.name }))}
          value={details.servicing_location_id ?? ""}
          onChange={(event) => setDetail("servicing_location_id")(event.target.value || null)}
        />
        <SelectField
          label="Branch Office"
          placeholder="Select"
          options={(branches.data ?? []).map((item) => ({ value: item.id, label: item.name }))}
          value={branch}
          onChange={(event) => setBranch(event.target.value)}
        />
        <TextField label="Legacy Id" required={!location} value={code} error={errors.code} disabled={Boolean(location)} onChange={(event) => setCode(event.target.value)} />
        <Checkbox label="Auto Purchases Inventory" checked={details.auto_purchase} onChange={(event) => setDetail("auto_purchase")(event.target.checked)} />
        <TextField label="Reorder Point Alert" inputMode="numeric" value={reorder} error={errors.reorder} onChange={(event) => setReorder(event.target.value)} />
      </FormGrid>
      <TextArea label="Description" value={details.description} onChange={(event) => setDetail("description")(event.target.value)} />
      <h3 className="ca-admin-section-title">Permit Information</h3>
      <FormGrid>
        <TextField label="Permit Number" value={details.permit.number} onChange={(event) => setPermit("number")(event.target.value)} />
        <TextField label="Permit Type" value={details.permit.kind} onChange={(event) => setPermit("kind")(event.target.value)} />
        <TextField label="Issuing Authority" value={details.permit.authority} onChange={(event) => setPermit("authority")(event.target.value)} />
        <DateField label="Issued On" value={details.permit.issued_on ?? ""} onChange={(event) => setPermit("issued_on")(event.target.value)} />
        <DateField label="Expires On" value={details.permit.expires_on ?? ""} error={errors.expires} onChange={(event) => setPermit("expires_on")(event.target.value)} />
      </FormGrid>
      <h3 className="ca-admin-section-title">Contact Information</h3>
      <FormGrid>
        <TextField label="First Name" value={place.contact_name ?? ""} onChange={(event) => setPlaceField("contact_name")(event.target.value)} />
        <TextField label="Last Name" value={details.contact_last_name} onChange={(event) => setDetail("contact_last_name")(event.target.value)} />
        <TextField label="Mobile" placeholder="(xxx) xxx-xxxx" value={details.mobile} error={errors.mobile} onChange={(event) => setDetail("mobile")(event.target.value)} />
        <TextField label="Phone" value={place.phone ?? ""} onChange={(event) => setPlaceField("phone")(event.target.value)} />
        <TextField label="Fax" placeholder="(xxx) xxx-xxxx" value={place.fax ?? ""} onChange={(event) => setPlaceField("fax")(event.target.value)} />
        <TextField label="Email" value={place.email ?? ""} onChange={(event) => setPlaceField("email")(event.target.value)} />
      </FormGrid>
      <h3 className="ca-admin-section-title">Billing Address</h3>
      <FormGrid>
        <TextField
          label="Company Name"
          value={details.billing.company}
          onChange={(event) => setDetails((before) => ({ ...before, billing: { ...before.billing, company: event.target.value } }))}
        />
      </FormGrid>
      <AddressBlock
        value={{
          line1: details.billing.line1,
          line2: details.billing.line2,
          city: details.billing.city,
          state: details.billing.region,
          postal_code: details.billing.postal_code,
        }}
        onChange={(next) =>
          setDetails((before) => ({
            ...before,
            billing: { ...before.billing, line1: next.line1, line2: next.line2, city: next.city, region: next.state, postal_code: next.postal_code },
          }))
        }
      />
      <h3 className="ca-admin-section-title">Delivery Address</h3>
      <AddressBlock
        value={{ line1: place.line1 ?? "", line2: place.line2 ?? "", city: place.city ?? "", state: place.region ?? "", postal_code: place.postal_code ?? "" }}
        onChange={(next) => setPlace((before) => ({ ...before, line1: next.line1, line2: next.line2, city: next.city, region: next.state, postal_code: next.postal_code }))}
      />
    </Dialog>
  );
}

/** Monday is 0, as the API counts. */
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

interface AllocationRow extends ServiceArea {
  warehouse: string;
  warehouse_active: boolean;
}

const daysText = (days: number[]) => (days.length ? days.map((day) => WEEKDAYS[day] ?? "").join(", ") : "Every day");

/** The old "Warehouse Allocation" tab: which warehouse serves which zip codes, on which
 *  days and between which dates. These are the inventory module's service areas. */
function Allocation() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const canChange = access.canWrite("inventory.settings.change") || access.canManage;
  const locations = useQuery({ queryKey: warehousesKey(tenantId), queryFn: () => fetchLocations(tenantId, true) });
  const people = useQuery({ queryKey: ["classic", "admin", "people", tenantId], queryFn: () => fetchPeople(tenantId), retry: false });
  const all = locations.data ?? [];
  const areas = useQueries({
    queries: all.map((location) => ({
      queryKey: [...areasKey(tenantId), location.id],
      queryFn: () => fetchServiceAreas(tenantId, location.id),
    })),
  });
  const [editing, setEditing] = useState<AllocationRow | "new" | null>(null);
  const names = new Map((people.data?.members ?? []).map((member) => [member.user_id, member.full_name || member.email]));
  const rows: AllocationRow[] = all.flatMap((location, at) =>
    (areas[at]?.data ?? []).map((area) => ({ ...area, warehouse: location.name, warehouse_active: location.active })),
  );
  const today = new Date().toISOString().slice(0, 10);
  const status = (row: AllocationRow) => (row.warehouse_active && (!row.ends_on || row.ends_on >= today) ? "Active" : "Inactive");

  const columns: GridColumn<AllocationRow>[] = [
    { id: "status", header: "Status", value: status, cell: (row) => <StatusChip status={status(row)} />, width: 110 },
    { id: "warehouse", header: "Warehouse" },
    { id: "city", header: "City" },
    { id: "region", header: "State" },
    { id: "postal_code", header: "Zip Code" },
    { id: "weekdays", header: "Scheduled Day", value: (row) => daysText(row.weekdays) },
    { id: "daily_limit", header: "Limitation", value: (row) => row.daily_limit ?? "" },
    { id: "starts_on", header: "Start Date", value: (row) => row.starts_on ?? "", cell: (row) => formatDate(row.starts_on) },
    { id: "ends_on", header: "End Date", value: (row) => row.ends_on ?? "", cell: (row) => formatDate(row.ends_on) },
    { id: "created_by", header: "Created By", value: (row) => (row.created_by ? (names.get(row.created_by) ?? "") : ""), hidden: true },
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
            onClick={async (event) => {
              event.stopPropagation();
              if (await confirm({ message: `Remove zip code ${row.postal_code} from ${row.warehouse}?`, danger: true }))
                await action.run(() => removeServiceArea(tenantId, row.id), "Warehouse allocation removed.", { refresh: [areasKey(tenantId)] });
            }}
          >
            Remove
          </button>
        ) : null,
    },
  ];

  return (
    <LoadState loading={locations.isPending || areas.some((item) => item.isPending)} error={locations.error ?? areas.find((item) => item.error)?.error}>
      <DataGrid
        label="Warehouse Allocation"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        onRowClick={canChange ? (row) => setEditing(row) : undefined}
        storageKey="admin-warehouse-allocation"
        exportName="warehouse-allocation"
        toolbar={
          canChange ? (
            <GridButtons>
              <button type="button" className="cc-btn" disabled={!all.some((item) => item.active)} onClick={() => setEditing("new")}>
                Add Warehouse Allocation
              </button>
            </GridButtons>
          ) : undefined
        }
      />
      {editing ? <AllocationDialog area={editing === "new" ? null : editing} locations={all.filter((item) => item.active)} onClose={() => setEditing(null)} /> : null}
    </LoadState>
  );
}

const areasKey = (tenantId: string) => ["classic", "admin", "warehouse-areas", tenantId];

function AllocationDialog({ area, locations, onClose }: { area: AllocationRow | null; locations: Location[]; onClose: () => void }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const [locationId, setLocationId] = useState(area?.location_id ?? "");
  const [zips, setZips] = useState(area?.postal_code ?? "");
  const [city, setCity] = useState(area?.city ?? "");
  const [region, setRegion] = useState(area?.region ?? "");
  const [days, setDays] = useState<number[]>(area?.weekdays ?? []);
  const [limit, setLimit] = useState(area?.daily_limit != null ? String(area.daily_limit) : "");
  const [startsOn, setStartsOn] = useState(area?.starts_on ?? "");
  const [endsOn, setEndsOn] = useState(area?.ends_on ?? "");
  const [errors, setErrors] = useState<Record<string, string>>({});

  const save = async () => {
    const found: Record<string, string> = {};
    const codes = zips.split(/[\s,;]+/).map((item) => item.trim()).filter(Boolean);
    if (!area && !locationId) found.location = "Warehouse is Required";
    if (!area && !codes.length) found.zips = "Zip Code is Required";
    if (!area && codes.some((item) => !/^\d{5}$/.test(item))) found.zips = "Enter 5 digit zip codes";
    if (limit && !/^\d+$/.test(limit.trim())) found.limit = "Enter a whole number";
    if (startsOn && endsOn && endsOn < startsOn) found.ends = "End Date is before Start Date";
    setErrors(found);
    if (Object.keys(found).length) return;
    const dailyLimit = limit.trim() ? Number(limit.trim()) : null;
    const window = { starts_on: startsOn || null, ends_on: endsOn || null };
    const weekdays = [...days].sort();
    await action.run(
      async () => {
        if (area) await saveServiceArea(tenantId, area.id, { city: city.trim(), daily_limit: dailyLimit, region, weekdays, ...window });
        else await addServiceAreas(tenantId, locationId, { postal_codes: codes, city: city.trim(), daily_limit: dailyLimit, region, weekdays, ...window });
      },
      area ? "Warehouse allocation updated." : "Warehouse allocation added.",
      { refresh: [areasKey(tenantId)], after: onClose },
    );
  };

  return (
    <Dialog
      title={area ? "Edit Warehouse Allocation" : "Add Warehouse Allocation"}
      onClose={onClose}
      width={720}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Warehouse"
          required
          placeholder="Select"
          disabled={Boolean(area)}
          options={(area ? [{ value: area.location_id, label: area.warehouse }] : locations.map((item) => ({ value: item.id, label: item.name })))}
          value={locationId}
          error={errors.location}
          onChange={(event) => setLocationId(event.target.value)}
        />
        <TextField
          label="Zip Code"
          required={!area}
          disabled={Boolean(area)}
          value={zips}
          error={errors.zips}
          hint={area ? undefined : "One or more, separated by commas or spaces."}
          onChange={(event) => setZips(event.target.value)}
        />
        <TextField label="City" value={city} onChange={(event) => setCity(event.target.value)} />
        <SelectField
          label="State"
          placeholder="Select"
          options={US_STATES.map(([value, label]) => ({ value, label }))}
          value={region}
          onChange={(event) => setRegion(event.target.value)}
        />
        <TextField label="Limitation" inputMode="numeric" value={limit} error={errors.limit} hint="Most deliveries a day; empty for no limit." onChange={(event) => setLimit(event.target.value)} />
        <DateField label="Start Date" value={startsOn} onChange={(event) => setStartsOn(event.target.value)} />
        <DateField label="End Date" value={endsOn} error={errors.ends} onChange={(event) => setEndsOn(event.target.value)} />
      </FormGrid>
      <fieldset className="cc-fieldset">
        <legend>Scheduled Day</legend>
        {WEEKDAYS.map((label, day) => (
          <Checkbox
            key={label}
            label={label}
            checked={days.includes(day)}
            onChange={(event) => setDays((before) => (event.target.checked ? [...before, day] : before.filter((item) => item !== day)))}
          />
        ))}
        <p className="cc-field-hint">None chosen: every day.</p>
      </fieldset>
    </Dialog>
  );
}
