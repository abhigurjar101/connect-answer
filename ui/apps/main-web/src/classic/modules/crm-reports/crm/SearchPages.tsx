import { useQueries, useQuery } from "@tanstack/react-query";
import { MapPinned } from "lucide-react";
import { useState } from "react";

import { ACCOUNT_RECORD } from "./tasks";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContact } from "../../../../features/contacts/api";
import {
  addAccount,
  fetchActivities,
  type Activity,
} from "../../../../features/crm/api";
import { fetchOpportunityTasks } from "../../../../features/crm/detailsApi";
import {
  fetchMap,
  fetchOpportunities,
  type MapPoint,
} from "../../../../features/crm/opportunityApi";
import {
  addFromRegistry,
  fetchPlacePeople,
  searchRegistry,
  type NpiResult,
  type NpiSearch,
} from "../../../../features/directory/api";
import {
  fetchBucketOrders,
  fetchBuckets,
} from "../../../../features/orders/deskApi";
import {
  fetchOrders,
  STATUS_LABEL,
  type Order,
} from "../../../../features/orders/api";
import { fetchTasks } from "../../../../features/workqueue/api";
import { messageOf } from "../../../../lib/api";
import {
  DataGrid,
  DateField,
  FormGrid,
  SelectField,
  StatusChip,
  TextField,
  US_STATES,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
} from "../../../components";
import {
  CRM,
  dateText,
  dateTimeText,
  NoData,
  Panel,
  placeText,
  useAllAccounts,
  useDirectory,
  useMembers,
} from "../shared";

/** Visit Maps, the CRM Order bucket and Add Doctor From NPI Registry. */

function Actions({
  disabled,
  onClear,
}: {
  disabled: boolean;
  onClear: () => void;
}) {
  return (
    <div className="cr-filter-actions">
      <button
        type="submit"
        className="cc-btn cc-btn-accent"
        disabled={disabled}
      >
        Search
      </button>
      <button type="button" className="cc-btn cc-btn-stroked" onClick={onClear}>
        Clear
      </button>
    </div>
  );
}

/* ---------- Visit Maps ---------- */

interface VisitForm {
  task: string;
  opportunity: string;
  facility: string;
  doctor: string;
  rep: string;
  from: string;
  fromTime: string;
  to: string;
  toTime: string;
}

const NO_VISIT: VisitForm = {
  task: "",
  opportunity: "",
  facility: "",
  doctor: "",
  rep: "",
  from: "",
  fromTime: "",
  to: "",
  toTime: "",
};

/** Whether a visit falls inside the times of day asked for (the dates go to the API). */
export function inTimes(
  occurredAt: string,
  form: Pick<VisitForm, "from" | "fromTime" | "to" | "toTime">,
): boolean {
  const when = new Date(occurredAt);
  if (
    form.from &&
    form.fromTime &&
    when < new Date(`${form.from}T${form.fromTime}`)
  )
    return false;
  if (form.to && form.toTime && when > new Date(`${form.to}T${form.toTime}`))
    return false;
  return true;
}

export function VisitMapsPage() {
  const { tenant } = useWorkspace();
  const members = useMembers();
  const accounts = useAllAccounts();
  const directory = useDirectory();
  const [form, setForm] = useState<VisitForm>(NO_VISIT);
  const [searched, setSearched] = useState<VisitForm | null>(null);
  const [error, setError] = useState("");
  const set =
    (key: keyof VisitForm) => (event: { target: { value: string } }) =>
      setForm((state) => ({ ...state, [key]: event.target.value }));
  const all = accounts.data?.rows ?? [];
  const byId = new Map(all.map((account) => [account.id, account]));
  const facilities = all
    .filter((account) => account.directory_kind === "place")
    .map((account) => ({ value: account.id, label: account.name }));
  const doctors = all
    .filter((account) => account.directory_kind === "person")
    .map((account) => ({ value: account.id, label: account.name }));

  const tasks = useQuery({
    queryKey: ["classic", "crm-reports", "visit-tasks", tenant.id],
    staleTime: 60_000,
    retry: false,
    queryFn: () =>
      fetchTasks(tenant.id, {
        view: "all",
        record_type: ACCOUNT_RECORD,
        limit: 200,
      }).catch(() => ({ rows: [], total: 0 })),
  });
  const opportunities = useQuery({
    queryKey: ["classic", "crm-reports", "visit-opportunities", tenant.id],
    staleTime: 60_000,
    retry: false,
    queryFn: () =>
      fetchOpportunities(tenant.id, { limit: 200 }).catch(() => ({
        rows: [],
        total: 0,
      })),
  });
  const opportunityTasks = useQuery({
    queryKey: [
      "classic",
      "crm-reports",
      "opportunity-tasks",
      tenant.id,
      searched?.opportunity ?? "",
    ],
    enabled: Boolean(searched?.opportunity),
    retry: false,
    queryFn: () => fetchOpportunityTasks(tenant.id, searched!.opportunity),
  });
  const taskNames = new Map(
    (tasks.data?.rows ?? []).map((task) => [task.id, task.title]),
  );
  const visits = useQuery({
    queryKey: ["classic", "crm-reports", "visits", tenant.id, searched],
    enabled: searched !== null,
    retry: false,
    queryFn: () => {
      const asked = searched!;
      return fetchActivities(tenant.id, {
        kind: "visit",
        ...(asked.facility || asked.doctor
          ? { account_id: asked.facility || asked.doctor }
          : {}),
        ...(asked.rep ? { by_user: asked.rep } : {}),
        ...(asked.from ? { occurred_from: asked.from } : {}),
        ...(asked.to ? { occurred_to: asked.to } : {}),
        limit: 200,
      });
    },
  });
  const forOpportunity = new Set(opportunityTasks.data ?? []);
  const rows = (visits.data?.rows ?? []).filter(
    (visit) =>
      !searched ||
      (inTimes(visit.occurred_at, searched) &&
        (!searched.task || visit.task_id === searched.task) &&
        (!searched.opportunity ||
          (visit.task_id !== null &&
            visit.task_id !== undefined &&
            forOpportunity.has(visit.task_id)))),
  );

  const columns: GridColumn<Activity>[] = [
    {
      id: "rep",
      header: "Primary Marketing",
      value: (visit) =>
        members.name(
          byId.get(visit.account_id)?.owner_user_id ?? visit.by_user,
        ),
    },
    {
      id: "opportunity",
      header: "Opportunity Name",
      value: () => "",
      hidden: true,
      filter: false,
      sortable: false,
    },
    {
      id: "task",
      header: "Task Name",
      value: (visit) =>
        (visit.task_id ? taskNames.get(visit.task_id) : undefined) ??
        visit.outcome,
    },
    {
      id: "facility",
      header: "Facility Name",
      value: (visit) =>
        byId.get(visit.account_id)?.directory_kind === "place"
          ? byId.get(visit.account_id)!.name
          : "",
    },
    {
      id: "doctor",
      header: "Doctors Name",
      value: (visit) =>
        byId.get(visit.account_id)?.directory_kind === "person"
          ? byId.get(visit.account_id)!.name
          : "",
    },
    {
      id: "created",
      header: "Created On",
      value: (visit) => visit.occurred_at,
      cell: (visit) => dateTimeText(visit.occurred_at),
    },
    {
      id: "location",
      header: "Location",
      value: (visit) => {
        const account = byId.get(visit.account_id);
        return account ? placeText(directory.record(account)) : "";
      },
    },
  ];

  return (
    <div>
      <form
        noValidate
        className="cr-panel"
        aria-label="Visit Maps search"
        onSubmit={(event) => {
          event.preventDefault();
          if (form.to && form.from && form.to < form.from) {
            setError(
              "Created End Date must be on or after Created Start Date.",
            );
            return;
          }
          setError("");
          setSearched({ ...form });
        }}
      >
        {error ? (
          <div className="cc-alert" data-tone="error" role="alert">
            {error}
          </div>
        ) : null}
        <FormGrid>
          <SelectField
            label="Task Name"
            placeholder="Select"
            options={(tasks.data?.rows ?? []).map((task) => ({
              value: task.id,
              label: task.title,
            }))}
            value={form.task}
            onChange={set("task")}
          />
          <SelectField
            label="Opportunity Name"
            placeholder="Select"
            options={(opportunities.data?.rows ?? []).map((row) => ({
              value: row.id,
              label: row.name,
            }))}
            value={form.opportunity}
            onChange={set("opportunity")}
          />
          <SelectField
            label="Facility Name"
            placeholder="Select"
            options={facilities}
            value={form.facility}
            onChange={set("facility")}
          />
          <SelectField
            label="Doctor Name"
            placeholder="Select"
            options={doctors}
            value={form.doctor}
            onChange={set("doctor")}
          />
          <SelectField
            label="Primary Marketing"
            placeholder="Select"
            options={members.options}
            value={form.rep}
            onChange={set("rep")}
          />
          <DateField
            label="Created Start Date"
            required={Boolean(form.to || form.fromTime)}
            value={form.from}
            onChange={set("from")}
          />
          <TextField
            label="Start Time"
            type="time"
            value={form.fromTime}
            onChange={set("fromTime")}
          />
          <DateField
            label="Created End Date"
            required={Boolean(form.toTime)}
            min={form.from || undefined}
            value={form.to}
            onChange={set("to")}
          />
          <TextField
            label="End Time"
            type="time"
            value={form.toTime}
            onChange={set("toTime")}
          />
        </FormGrid>
        <Actions
          disabled={!Object.values(form).some(Boolean)}
          onClear={() => {
            setForm(NO_VISIT);
            setSearched(null);
          }}
        />
      </form>
      {searched ? (
        <>
          <VisitMap accountIds={rows.map((visit) => visit.account_id)} />
          <Panel>
            <DataGrid
              label="Visits"
              columns={columns}
              rows={rows}
              rowKey={(visit) => visit.id}
              loading={
                visits.isPending ||
                (Boolean(searched.opportunity) && opportunityTasks.isPending)
              }
              error={visits.error ? messageOf(visits.error) : undefined}
              exportName="visit-maps"
            />
          </Panel>
        </>
      ) : (
        <NoData text="Select appropriate option to view visits." />
      )}
    </div>
  );
}

const MAP_W = 800;
const MAP_H = 300;
const MAP_PAD = 24;

/** Where the visited referral sources are, from the accounts placed on the CRM map. */
function VisitMap({ accountIds }: { accountIds: string[] }) {
  const { tenant } = useWorkspace();
  const map = useQuery({
    queryKey: ["classic", "crm-reports", "map", tenant.id],
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchMap(tenant.id),
  });
  const wanted = new Set(accountIds);
  const points = (map.data?.points ?? []).filter((point) =>
    wanted.has(point.account_id),
  );
  const missing = wanted.size - points.length;
  if (map.isPending)
    return (
      <div className="cr-map" role="img" aria-label="Visit map">
        <MapPinned size={28} aria-hidden /> Loading the map...
      </div>
    );
  if (map.error || !points.length)
    return (
      <div className="cr-map" role="img" aria-label="Visit map">
        <MapPinned size={28} aria-hidden />{" "}
        {map.error
          ? messageOf(map.error)
          : wanted.size
            ? "None of these referral sources is placed on the map yet. Place one from its page in the new look (Place on map)."
            : "No visits to show on the map."}
      </div>
    );
  const at = project(points);
  return (
    <figure className="cr-visit-map">
      <svg
        viewBox={`0 0 ${MAP_W} ${MAP_H}`}
        role="img"
        aria-label={`Visit map: ${points.length} places`}
      >
        <rect x="0" y="0" width={MAP_W} height={MAP_H} className="cr-visit-map-ground" />
        {points.map((point) => {
          const { x, y } = at(point);
          return (
            <g key={point.account_id} className="cr-visit-map-pin">
              <circle cx={x} cy={y} r={6} />
              <text x={x + 9} y={y + 4}>
                {point.name}
              </text>
              <title>{`${point.name} - ${point.label}`}</title>
            </g>
          );
        })}
      </svg>
      {missing > 0 ? (
        <figcaption>
          {missing} visited referral source{missing === 1 ? " is" : "s are"} not placed on the
          map yet.
        </figcaption>
      ) : null}
    </figure>
  );
}

function project(points: MapPoint[]) {
  const lats = points.map((point) => point.latitude);
  const lons = points.map((point) => point.longitude);
  const minLat = Math.min(...lats);
  const maxLat = Math.max(...lats);
  const minLon = Math.min(...lons);
  const maxLon = Math.max(...lons);
  const spanLat = Math.max(maxLat - minLat, 0.01);
  const spanLon = Math.max(maxLon - minLon, 0.01);
  return (point: MapPoint) => ({
    x: MAP_PAD + ((point.longitude - minLon) / spanLon) * (MAP_W - 2 * MAP_PAD),
    y: MAP_PAD + ((maxLat - point.latitude) / spanLat) * (MAP_H - 2 * MAP_PAD),
  });
}

/* ---------- Order bucket ---------- */

interface OrderForm {
  facility: string;
  bucket: string;
  physician: string;
  orderType: string;
  status: string;
  patient: string;
  from: string;
  to: string;
}

const NO_ORDER: OrderForm = {
  facility: "",
  bucket: "",
  physician: "",
  orderType: "",
  status: "",
  patient: "",
  from: "",
  to: "",
};

const STATUS_OPTIONS = Object.entries(STATUS_LABEL).map(([value, label]) => ({
  value,
  label,
}));

const patientName = (
  contact: { first_name: string; last_name: string } | undefined,
) => (contact ? `${contact.last_name}, ${contact.first_name}` : "");

export function CrmOrdersPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const [form, setForm] = useState<OrderForm>(NO_ORDER);
  const [searched, setSearched] = useState<OrderForm | null>(null);
  const set =
    (key: keyof OrderForm) => (event: { target: { value: string } }) =>
      setForm((state) => ({ ...state, [key]: event.target.value }));

  const accounts = useAllAccounts();
  const facilities = (accounts.data?.rows ?? [])
    .filter((account) => account.directory_kind === "place")
    .map((account) => ({ value: account.directory_id, label: account.name }));
  const buckets = useQuery({
    queryKey: ["classic", "crm-reports", "order-buckets", tenant.id],
    staleTime: 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await fetchBuckets(tenant.id);
      } catch {
        return [];
      }
    },
  });
  const orders = useQuery({
    queryKey: [
      "classic",
      "crm-reports",
      "orders",
      tenant.id,
      searched?.bucket ?? "",
      searched?.status ?? "",
      searched?.orderType ?? "",
    ],
    enabled: searched !== null,
    retry: false,
    queryFn: async () => {
      const asked = searched!;
      if (asked.bucket) {
        const found = await fetchBucketOrders(tenant.id, asked.bucket, 0, 200);
        return { rows: found.orders, total: found.total };
      }
      return fetchOrders(tenant.id, {
        ...(asked.status ? { status: asked.status } : {}),
        ...(asked.orderType.trim()
          ? { order_type: asked.orderType.trim() }
          : {}),
        limit: 200,
      });
    },
  });
  /** A facility's orders are the ones its doctors (by NPI) ordered. */
  const facilityPeople = useQuery({
    queryKey: [
      "classic",
      "crm-reports",
      "facility-people",
      tenant.id,
      searched?.facility ?? "",
    ],
    enabled: Boolean(searched?.facility),
    retry: false,
    queryFn: () => fetchPlacePeople(tenant.id, searched!.facility),
  });
  const facilityNpis = new Set(
    (facilityPeople.data ?? [])
      .map((row) => row.person.npi)
      .filter((npi): npi is string => Boolean(npi)),
  );
  const contactIds = [
    ...new Set((orders.data?.rows ?? []).map((order) => order.contact_id)),
  ];
  const contacts = useQueries({
    queries: contactIds.map((id) => ({
      queryKey: ["classic", "crm-reports", "contact", tenant.id, id],
      staleTime: 5 * 60_000,
      retry: false,
      queryFn: () => fetchContact(tenant.id, id),
    })),
  });
  const names = new Map(
    contactIds.map((id, index) => [id, patientName(contacts[index]?.data)]),
  );
  const has = (value: string, wanted: string) =>
    !wanted.trim() || value.toLowerCase().includes(wanted.trim().toLowerCase());
  const rows = (orders.data?.rows ?? []).filter((order) => {
    if (!searched) return false;
    if (searched.bucket && searched.status && order.status !== searched.status)
      return false;
    if (
      searched.bucket &&
      !has(order.order_type ?? "", searched.orderType)
    )
      return false;
    if (
      searched.facility &&
      !(order.prescriber_npi && facilityNpis.has(order.prescriber_npi))
    )
      return false;
    if (!has(order.prescriber_name, searched.physician)) return false;
    if (!has(names.get(order.contact_id) ?? "", searched.patient)) return false;
    const day = order.needed_date || order.order_date;
    if (searched.from && (!day || day < searched.from)) return false;
    if (searched.to && (!day || day > searched.to)) return false;
    return true;
  });

  const columns: GridColumn<Order>[] = [
    {
      id: "patient",
      header: "Patient Name",
      value: (order) => names.get(order.contact_id) ?? "",
    },
    { id: "number", header: "Order No" },
    { id: "order_type", header: "Order Type" },
    {
      id: "status",
      header: "Workflow Status",
      value: (order) => STATUS_LABEL[order.status] ?? order.status,
      cell: (order) => <StatusChip status={order.status} />,
    },
    {
      id: "insurance",
      header: "Ins. Info",
      value: () => "",
      hidden: true,
      filter: false,
      sortable: false,
    },
    { id: "prescriber_name", header: "Ref. Physician" },
    {
      id: "facility",
      header: "Facility Name",
      value: () => "",
      hidden: true,
      filter: false,
      sortable: false,
    },
    {
      id: "setup",
      header: "Setup Date",
      value: (order) => order.needed_date,
      cell: (order) => dateText(order.needed_date),
    },
  ];

  return (
    <div>
      <form
        noValidate
        className="cr-panel"
        aria-label="Order search"
        onSubmit={(event) => {
          event.preventDefault();
          setSearched({ ...form });
        }}
      >
        <FormGrid>
          <TextField
            label="Ref. Physician"
            value={form.physician}
            onChange={set("physician")}
          />
          <SelectField
            label="Facility Name"
            placeholder="Select"
            options={facilities}
            value={form.facility}
            onChange={set("facility")}
          />
          <SelectField
            label="Order Type Bucket"
            placeholder="Select"
            options={(buckets.data ?? []).map((bucket) => ({
              value: bucket.id,
              label: bucket.name,
            }))}
            value={form.bucket}
            onChange={set("bucket")}
          />
          <TextField
            label="Order Type"
            value={form.orderType}
            onChange={set("orderType")}
          />
          <SelectField
            label="Workflow Status"
            placeholder="Select"
            options={STATUS_OPTIONS}
            value={form.status}
            onChange={set("status")}
          />
          <TextField
            label="Patient Name"
            value={form.patient}
            onChange={set("patient")}
          />
          <DateField
            label="Setup Date From"
            value={form.from}
            onChange={set("from")}
          />
          <DateField
            label="Setup Date To"
            min={form.from || undefined}
            value={form.to}
            onChange={set("to")}
          />
        </FormGrid>
        <Actions
          disabled={!Object.values(form).some(Boolean)}
          onClear={() => {
            setForm(NO_ORDER);
            setSearched(null);
          }}
        />
      </form>
      {searched ? (
        <Panel>
          <DataGrid
            label="Orders"
            columns={columns}
            rows={rows}
            rowKey={(order) => order.id}
            loading={
              orders.isPending ||
              (Boolean(searched.facility) && facilityPeople.isPending)
            }
            error={orders.error ? messageOf(orders.error) : undefined}
            onRowClick={(order) =>
              void navigate(`/classic/dashboard/user/orders/${order.id}`)
            }
            exportName="crm-orders"
          />
        </Panel>
      ) : (
        <NoData text="Select appropriate option to search orders." />
      )}
    </div>
  );
}

/* ---------- Add Doctor From NPI Registry ---------- */

interface NpiForm {
  npi: string;
  first_name: string;
  last_name: string;
  taxonomy: string;
  postal_code: string;
  city: string;
  state: string;
}

const NO_NPI: NpiForm = {
  npi: "",
  first_name: "",
  last_name: "",
  taxonomy: "",
  postal_code: "",
  city: "",
  state: "",
};

/** The old NPI Registry Search: the public NPPES registry, read through the directory.
 *  Adding a doctor puts them in the directory (or finds them there) and opens them as a
 *  referral source. */
export function NpiRegistryPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const accounts = useAllAccounts();
  const states = US_STATES.map(([value, label]) => ({ value, label }));
  const [form, setForm] = useState<NpiForm>(NO_NPI);
  const [searched, setSearched] = useState<NpiSearch | null>(null);
  const [error, setError] = useState("");
  const [adding, setAdding] = useState("");
  const set =
    (key: keyof NpiForm) => (event: { target: { value: string } }) =>
      setForm((state) => ({ ...state, [key]: event.target.value }));
  const found = useQuery({
    queryKey: ["classic", "crm-reports", "npi", tenant.id, searched],
    enabled: searched !== null,
    retry: false,
    queryFn: () => searchRegistry(tenant.id, searched!),
  });
  const canAdd =
    access.canWrite("directory.change") && access.canWrite("crm.change");

  const add = async (row: NpiResult) => {
    setAdding(row.npi);
    try {
      const added = await addFromRegistry(tenant.id, row.npi);
      const record = added.person ?? added.place;
      if (!record) throw new Error("The registry entry could not be added.");
      const kind = added.kind;
      const existing = (accounts.data?.rows ?? []).find(
        (account) =>
          account.directory_kind === kind && account.directory_id === record.id,
      );
      const account =
        existing ??
        (await addAccount(tenant.id, {
          directory_kind: kind,
          directory_id: record.id,
          owner_user_id: null,
          territory: "",
          tier: "b",
        }));
      toast.success(
        added.created
          ? "Added from the NPI registry."
          : "Already in the directory; opened it.",
      );
      void navigate(`${CRM}/accounts/${account.id}`);
    } catch (failure) {
      toast.error(messageOf(failure));
    } finally {
      setAdding("");
    }
  };

  const columns: GridColumn<NpiResult>[] = [
    { id: "npi", header: "NPI Number" },
    {
      id: "first",
      header: "First Name",
      value: (row) => (row.kind === "person" ? row.first_name : row.organization),
    },
    { id: "last", header: "Last Name", value: (row) => row.last_name },
    { id: "taxonomy", header: "Taxonomy Desc." },
    {
      id: "address",
      header: "Address",
      value: (row) =>
        [row.line1, row.line2, row.city, [row.state, row.zip].filter(Boolean).join(" ")]
          .filter(Boolean)
          .join(", "),
    },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      cell: (row) =>
        canAdd ? (
          <button
            type="button"
            className="cr-link"
            disabled={Boolean(adding)}
            onClick={() => void add(row)}
          >
            {row.person_id || row.place_id ? "Open" : "Add"}
          </button>
        ) : null,
    },
  ];

  return (
    <div>
      <form
        noValidate
        aria-label="NPI Registry Search"
        onSubmit={(event) => {
          event.preventDefault();
          if (form.npi.trim() && !/^\d{10}$/.test(form.npi.trim())) {
            setError("NPI Number is 10 digits.");
            return;
          }
          if (!Object.values(form).some((value) => value.trim())) {
            setError("Enter at least one search field.");
            return;
          }
          setError("");
          setSearched({ ...form, kind: "person" });
        }}
      >
        <Panel title="NPI Registry Search">
          {error ? (
            <div className="cc-alert" data-tone="error" role="alert">
              {error}
            </div>
          ) : null}
          <FormGrid>
            <TextField
              label="NPI Number"
              placeholder="xxxxxxxxxx"
              inputMode="numeric"
              maxLength={10}
              value={form.npi}
              onChange={set("npi")}
            />
            <TextField
              label="First Name"
              value={form.first_name}
              onChange={set("first_name")}
            />
            <TextField
              label="Last Name"
              value={form.last_name}
              onChange={set("last_name")}
            />
            <TextField
              label="Taxonomy Desc."
              value={form.taxonomy}
              onChange={set("taxonomy")}
            />
            <TextField
              label="Postal Code"
              placeholder="xxxxx-xxxx"
              value={form.postal_code}
              onChange={set("postal_code")}
            />
            <TextField label="City" value={form.city} onChange={set("city")} />
            <SelectField
              label="State"
              placeholder="Select"
              options={states}
              value={form.state}
              onChange={set("state")}
            />
          </FormGrid>
          <div className="cr-filter-actions">
            <button type="submit" className="cc-btn cc-btn-accent">
              Search
            </button>
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              onClick={() => {
                setForm(NO_NPI);
                setSearched(null);
                setError("");
              }}
            >
              Clear
            </button>
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              onClick={() =>
                void navigate(`${CRM}/referralSourceManagement?type=doctor`)
              }
            >
              Add Doctor
            </button>
          </div>
        </Panel>
      </form>
      <Panel>
        {found.data && !found.data.ready ? (
          <p className="cr-nodata" role="status">
            The NPI registry lookup is not set up. Add the doctor by hand with Add Doctor.
          </p>
        ) : null}
        <DataGrid
          label="NPI Registry results"
          columns={columns}
          rows={found.data?.results ?? []}
          rowKey={(row) => row.npi}
          loading={searched !== null && found.isPending}
          error={found.error ? messageOf(found.error) : undefined}
          emptyText={
            searched ? "No doctor found in the NPI registry." : "Search the NPI registry."
          }
        />
      </Panel>
    </div>
  );
}
