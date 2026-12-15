import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, NotebookPen, User } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import type { Contact } from "../../../../features/contacts/api";
import { fetchAccounts } from "../../../../features/crm/api";
import { fetchPeople as fetchDoctors } from "../../../../features/directory/api";
import { fetchLocations } from "../../../../features/inventory/api";
import { bulkAssign, bulkMove, fetchOrder, fetchOrders, inputOf, saveOrder, STATUS_LABEL, type Order, type OrderSearch } from "../../../../features/orders/api";
import { bulkFields, closeNote, fetchNotes, type BulkField, type BulkFieldsInput } from "../../../../features/orders/deskApi";
import { fetchGridFacts, saveOrderDetailValues, type GridFacts } from "../../../../features/orders/gridApi";
import type { Page } from "../../../../features/records/hooks";
import { messageOf } from "../../../../lib/api";
import {
  Checkbox,
  DataGrid,
  DateField,
  Dialog,
  NoAccess,
  SelectField,
  StatusChip,
  TextArea,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
  type Option,
} from "../../../components";
import { daysFromToday, lastFirst, mdy, money, phone, todayIso, words } from "../shared/format";
import { useBranches, useContacts, usePeople } from "../shared/lookups";
import { RecordNotes } from "../shared/RecordNotes";
import "../shared/po.css";
import "./buckets.css";

/**
 * The old workflow bucket grid (Dashboard > a bucket): one row per order with the patient,
 * order, workflow and contact columns the old grid had, a check box per row for "Bulk
 * Action", and an Action column (open the order, the patient, the notes). Unassigned and
 * STAT (same day delivery) orders use the same grid with their own rows.
 */

export const USER = "/classic/dashboard/user";
export const orderPath = (id: string) => `${USER}/orders/${id}`;
export const patientPath = (id: string) => `${USER}/patientManagement/${id}`;

/** The most rows a bucket loads (the API pages by 200). */
export const MAX_ROWS = 1000;

/** Every order matching `search`, page by page, up to `MAX_ROWS`. */
export async function fetchAllOrders(tenantId: string, search: OrderSearch): Promise<Page<Order>> {
  const rows: Order[] = [];
  let total = 0;
  for (let offset = 0; offset < MAX_ROWS; offset += 200) {
    const page = await fetchOrders(tenantId, { ...search, limit: 200, offset });
    rows.push(...page.rows);
    total = page.total;
    if (rows.length >= total || page.rows.length < 200) break;
  }
  return { rows, total };
}

export function useOrders(key: string, search: OrderSearch) {
  const { tenant } = useWorkspace();
  return useQuery({
    queryKey: ["classic", "po", "bucket", tenant.id, key, search],
    retry: false,
    queryFn: () => fetchAllOrders(tenant.id, search),
  });
}

/** The orders behind a page of rows, one call per distinct id, cached. */
export function useOrdersById(ids: (string | null | undefined)[]) {
  const { tenant } = useWorkspace();
  const unique = [...new Set(ids.filter((id): id is string => Boolean(id)))];
  const results = useQueries({
    queries: unique.map((id) => ({
      queryKey: ["classic", "po", "order", tenant.id, id],
      staleTime: 60_000,
      retry: false,
      queryFn: async (): Promise<Order | null> => {
        try {
          return await fetchOrder(tenant.id, id);
        } catch {
          return null;
        }
      },
    })),
  });
  const byId = new Map<string, Order>();
  unique.forEach((id, index) => {
    const found = results[index]?.data;
    if (found) byId.set(id, found);
  });
  return byId;
}

export interface OrderRow {
  order: Order;
  contact: Contact | undefined;
  /** The insurance, referral source and last comment, once loaded. */
  facts?: GridFacts;
}

const EMPTY_FACTS = new Map<string, GridFacts>();

/** The grid's extra columns for the orders shown, page by page; empty while loading or
 *  when the person may not read them. */
export function useGridFacts(orderIds: string[]) {
  const { tenant } = useWorkspace();
  const key = [...new Set(orderIds)].sort().join(",");
  const found = useQuery({
    queryKey: ["classic", "po", "grid-facts", tenant.id, key],
    enabled: key.length > 0,
    staleTime: 30_000,
    retry: false,
    queryFn: async () => {
      try {
        return await fetchGridFacts(tenant.id, key.split(","));
      } catch {
        return EMPTY_FACTS;
      }
    },
  });
  return found.data ?? EMPTY_FACTS;
}

/** Who owns the order: its owner, else whoever made it. */
export const ownerOf = (order: Order) => order.owner_id ?? order.created_by;

/** Days since the order last moved status (or was created), as "Days Outstanding". */
export function daysOutstanding(order: Order): number {
  const since = (order.status_changed_at ?? order.created_at ?? "").slice(0, 10);
  const days = daysFromToday(since);
  return days === null ? 0 : Math.max(0, -days);
}

/** The old red/orange/green colouring of Days Outstanding. */
export function DaysCell({ days }: { days: number }) {
  const color = days > 30 ? "var(--cc-error)" : days > 14 ? "var(--cc-orange)" : "var(--cc-success)";
  return <strong style={{ color }}>{days}</strong>;
}

const sumCharges = (order: Order) => order.items.reduce((sum, item) => sum + (item.charge_cents ?? 0) * item.quantity, 0);

export function useOrderColumns({
  people,
  branchOf,
  action,
  selection,
}: {
  people: (id: string | null | undefined) => string;
  branchOf: (id: string | null | undefined) => string;
  action?: (row: OrderRow) => ReactNode;
  selection?: { selected: Set<string>; toggle: (id: string) => void };
}): GridColumn<OrderRow>[] {
  return useMemo(() => {
    const columns: GridColumn<OrderRow>[] = [];
    if (selection) {
      columns.push({
        id: "select",
        header: "",
        width: 36,
        sortable: false,
        filter: false,
        value: () => "",
        cell: (row) => (
          <input
            type="checkbox"
            aria-label={`Select order ${row.order.number}`}
            checked={selection.selected.has(row.order.id)}
            onClick={(event) => event.stopPropagation()}
            onChange={() => selection.toggle(row.order.id)}
          />
        ),
      });
    }
    columns.push(
      { id: "patientNm", header: "Patient Name", value: (row) => lastFirst(row.contact), width: 170 },
      { id: "orderNo", header: "Order #", value: (row) => row.order.number, width: 90 },
      { id: "orderType", header: "Order Type", value: (row) => words(row.order.order_type) },
      { id: "priInsuranceNm", header: "Primary Insurance", value: (row) => row.facts?.primary_insurance ?? "", hidden: true },
      { id: "secondaryInsurance", header: "Secondary Insurance", value: (row) => row.facts?.secondary_insurance ?? "", hidden: true },
      {
        id: "currWorkflowDsc",
        header: "Workflow Status",
        value: (row) => STATUS_LABEL[row.order.status] ?? row.order.status,
        cell: (row) => <StatusChip status={row.order.status} label={STATUS_LABEL[row.order.status]} />,
        filter: { options: Object.entries(STATUS_LABEL).map(([, label]) => ({ value: label, label })) },
      },
      { id: "assignedEmpName", header: "Assigned To", value: (row) => people(row.order.assignee_id) },
      { id: "orderOwner", header: "Order Owner", value: (row) => people(ownerOf(row.order)) },
      { id: "orderBranch", header: "Order Branch", value: (row) => branchOf(row.order.branch_id) },
      { id: "totalCharges", header: "Charge($)", value: (row) => money(sumCharges(row.order)), align: "right", hidden: true },
      { id: "orderingPhysicianNm", header: "Ordering Doctor", value: (row) => row.order.prescriber_name },
    );
    if (action) {
      columns.push({ id: "action", header: "Action", width: 110, sortable: false, filter: false, value: () => "", cell: action });
    }
    columns.push(
      {
        id: "daysOutstanding",
        header: "Days Outstanding",
        width: 110,
        align: "right",
        value: (row) => daysOutstanding(row.order),
        cell: (row) => <DaysCell days={daysOutstanding(row.order)} />,
      },
      { id: "referralSource", header: "Referral Source", value: (row) => row.facts?.referral_source ?? "", hidden: true },
      {
        id: "lastComment",
        header: "Last Comment",
        value: (row) => row.facts?.last_comment ?? "",
        cell: (row) => <span title={row.facts?.last_comment_at ? mdy(row.facts.last_comment_at) : undefined}>{row.facts?.last_comment ?? ""}</span>,
        hidden: true,
      },
      { id: "patientDOB", header: "Patient DOB", value: (row) => mdy(row.contact?.dob) },
      { id: "orderLegacyId", header: "Order Legacy Id", value: (row) => row.order.external_id },
      { id: "sameDayDeliveryFlg", header: "STAT", value: (row) => (row.order.needed_date === todayIso() ? "Yes" : "No") },
      { id: "dtNeeded", header: "Date Needed", value: (row) => mdy(row.order.needed_date) },
      { id: "branchOfficeNm", header: "Patient Branch", value: (row) => branchOf(row.contact?.branch_id), hidden: true },
      { id: "orderCreatedDt", header: "Created On", value: (row) => mdy(row.order.created_at) },
      { id: "patientPhoneNo", header: "Phone#", value: (row) => phone(row.contact?.phone) },
      { id: "patientMobileNo", header: "Cell Phone#", value: (row) => phone(row.contact?.mobile) },
      { id: "patientWorkPhone", header: "Work Phone#", value: (row) => phone(row.contact?.work_phone), hidden: true },
      { id: "city", header: "City", value: (row) => row.contact?.city ?? "", hidden: true },
      { id: "state", header: "State", value: (row) => row.contact?.state ?? "", hidden: true },
      { id: "zipCd", header: "Zip Code", value: (row) => row.contact?.zip ?? "", hidden: true },
      { id: "orderSetupDt", header: "Setup Date", value: (row) => mdy(row.order.order_date) },
    );
    return columns;
  }, [people, branchOf, action, selection]);
}

/** The old "Bulk Action" dialog (change-assigned-user): tick a field, give its new value,
 *  and it is applied to every selected order. Owner, branch, warehouse and date needed go
 *  in one bulk call; the referral source and Billing/Setup date are each order's details;
 *  the doctor is each order's prescriber; Note Status closes each order's open notes. */
export function BulkActionDialog({ orders, onClose, onDone }: { orders: Order[]; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const people = usePeople();
  const branches = useBranches();
  const lists = useBulkLists();
  const orderIds = orders.map((order) => order.id);
  const [ticked, setTicked] = useState<Set<BulkKey>>(new Set());
  const [values, setValues] = useState<Record<BulkKey, string>>({ ...NO_VALUES });
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const on = (key: BulkKey) => ticked.has(key);
  const tick = (key: BulkKey, checked: boolean) =>
    setTicked((now) => {
      const next = new Set(now);
      if (checked) next.add(key);
      else next.delete(key);
      return next;
    });
  const set = (key: BulkKey, value: string) => setValues((now) => ({ ...now, [key]: value }));
  const run = useMutation({
    mutationFn: async () => {
      const problems: string[] = [];
      const numberOf = (id: string) => orders.find((order) => order.id === id)?.number ?? id;
      const each = async (what: string, call: (order: Order) => Promise<unknown>) => {
        for (const order of orders) {
          try {
            await call(order);
          } catch (caught) {
            problems.push(`${order.number}: ${what}: ${messageOf(caught)}`);
          }
        }
      };
      if (on("status")) {
        const moved = await bulkMove(tenant.id, orderIds, values.status, reason.trim());
        problems.push(...moved.results.filter((result) => !result.done).map((result) => `${result.number}: ${result.message || "not moved"}`));
      }
      if (on("assignee")) {
        const assigned = await bulkAssign(tenant.id, orderIds, values.assignee || null);
        problems.push(...assigned.results.filter((result) => !result.done).map((result) => `${result.number}: ${result.message || "not assigned"}`));
      }
      const desk: BulkField[] = [];
      const input: BulkFieldsInput = { order_ids: orderIds, set_fields: desk };
      if (on("owner")) {
        desk.push("owner_id");
        input.owner_id = values.owner || null;
      }
      if (on("branch")) {
        desk.push("branch_id");
        input.branch_id = values.branch || null;
      }
      if (on("warehouse")) {
        desk.push("warehouse_id");
        input.warehouse_id = values.warehouse || null;
      }
      if (on("needed")) {
        desk.push("needed_date");
        input.needed_date = values.needed;
      }
      if (desk.length) {
        const changed = await bulkFields(tenant.id, input);
        problems.push(...changed.results.filter((result) => !result.done).map((result) => `${result.number || numberOf(result.order_id)}: ${result.message || "not changed"}`));
      }
      const details: Record<string, string> = {};
      if (on("referral")) details.referral_source_id = values.referral;
      if (on("setup")) details.billing_setup_date = values.setup;
      if (Object.keys(details).length) await each("details", (order) => saveOrderDetailValues(tenant.id, order.id, details));
      if (on("doctor")) {
        const doctor = lists.doctors.find((option) => option.value === values.doctor);
        await each("doctor", (order) =>
          saveOrder(tenant.id, order.id, { ...inputOf(order), prescriber_name: doctor?.name ?? "", prescriber_npi: doctor?.npi ?? "" }),
        );
      }
      if (on("notes")) {
        await each("notes", async (order) => {
          const notes = await fetchNotes(tenant.id, order.id);
          for (const note of notes.open) await closeNote(tenant.id, order.id, note.id);
        });
      }
      return problems;
    },
    onSuccess: (problems) => {
      if (problems.length) toast.warning(`${problems.length} change(s) were not made: ${problems[0]}`);
      else toast.success("Bulk action completed successfully.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const save = () => {
    if (ticked.size === 0) return setError("Select at least one field to update.");
    const missing = REQUIRED.find((key) => on(key) && !values[key]);
    if (missing) return setError(`${BULK_LABEL[missing]} is required.`);
    setError("");
    run.mutate();
  };
  const choice = (key: BulkKey, options: Option[], placeholder = "Select") => (
    <div className="po-bulk-row" key={key}>
      <Checkbox label={BULK_LABEL[key]} checked={on(key)} onChange={(event) => tick(key, event.target.checked)} />
      <SelectField label={BULK_LABEL[key]} placeholder={placeholder} disabled={!on(key)} options={options} value={values[key]} onChange={(event) => set(key, event.target.value)} />
    </div>
  );
  const day = (key: BulkKey) => (
    <div className="po-bulk-row" key={key}>
      <Checkbox label={BULK_LABEL[key]} checked={on(key)} onChange={(event) => tick(key, event.target.checked)} />
      <DateField label={BULK_LABEL[key]} disabled={!on(key)} value={values[key]} onChange={(event) => set(key, event.target.value)} />
    </div>
  );
  return (
    <Dialog
      title="Bulk Action"
      onClose={onClose}
      width={560}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={run.isPending} onClick={save}>
            Update
          </button>
        </>
      }
    >
      <p>{orders.length} order(s) selected. Tick each field to change.</p>
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
      <div className="po-bulk-row">
        <Checkbox label={BULK_LABEL.status} checked={on("status")} onChange={(event) => tick("status", event.target.checked)} />
        <SelectField
          label={BULK_LABEL.status}
          placeholder="Select"
          disabled={!on("status")}
          options={Object.entries(STATUS_LABEL).map(([value, label]) => ({ value, label }))}
          value={values.status}
          onChange={(event) => set("status", event.target.value)}
        />
        <TextArea label="Reason" rows={2} disabled={!on("status")} value={reason} onChange={(event) => setReason(event.target.value)} />
      </div>
      {choice("assignee", people.options, "Unassigned")}
      {choice("referral", lists.referrals, "None")}
      {choice("owner", people.options, "None")}
      {choice("notes", NOTE_STATUS)}
      {choice("branch", branches.options, "None")}
      {choice("warehouse", lists.warehouses, "None")}
      {day("setup")}
      {day("needed")}
      {choice("doctor", lists.doctors, "None")}
    </Dialog>
  );
}

type BulkKey = "status" | "assignee" | "referral" | "owner" | "notes" | "branch" | "warehouse" | "setup" | "needed" | "doctor";

const BULK_LABEL: Record<BulkKey, string> = {
  status: "Workflow Status",
  assignee: "Assigned To",
  referral: "Referral Source",
  owner: "Order Owner",
  notes: "Note Status",
  branch: "Branch",
  warehouse: "Warehouse",
  setup: "Billing/Setup Date",
  needed: "Date Needed",
  doctor: "Doctor",
};

const NO_VALUES: Record<BulkKey, string> = { status: "", assignee: "", referral: "", owner: "", notes: "", branch: "", warehouse: "", setup: "", needed: "", doctor: "" };

/** A field that cannot be cleared in bulk: a value must be chosen. */
const REQUIRED: BulkKey[] = ["status", "notes", "setup", "needed"];

const NOTE_STATUS: Option[] = [{ value: "closed", label: "Closed" }];

interface DoctorOption extends Option {
  name: string;
  npi: string;
}

/** The choices the bulk dialog offers: the CRM's referral accounts, the warehouses and
 *  the directory's doctors. A list the person may not read is empty. */
function useBulkLists() {
  const { tenant } = useWorkspace();
  const lists = useQuery({
    queryKey: ["classic", "po", "bulk-lists", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      const quiet = async <T,>(call: () => Promise<T>, empty: T): Promise<T> => {
        try {
          return await call();
        } catch {
          return empty;
        }
      };
      const [accounts, locations, doctors] = await Promise.all([
        quiet(() => fetchAccounts(tenant.id, { limit: 200 }).then((page) => page.rows), []),
        quiet(() => fetchLocations(tenant.id), []),
        quiet(() => fetchDoctors(tenant.id, { limit: 200 }).then((page) => page.rows), []),
      ]);
      return {
        referrals: accounts.map((account): Option => ({ value: account.id, label: account.name })),
        warehouses: locations.filter((location) => location.kind === "warehouse" && location.active).map((location): Option => ({ value: location.id, label: location.name })),
        doctors: doctors
          .filter((doctor) => doctor.active)
          .map((doctor): DoctorOption => {
            const name = `${doctor.first_name} ${doctor.last_name}`.trim();
            return { value: doctor.id, label: doctor.npi ? `${name} (${doctor.npi})` : name, name, npi: doctor.npi ?? "" };
          }),
      };
    },
  });
  return lists.data ?? { referrals: [] as Option[], warehouses: [] as Option[], doctors: [] as DoctorOption[] };
}

/** The bucket grid's Action column: open the order, the patient, or the notes. */
function ActionButtons({ row, onNotes }: { row: OrderRow; onNotes: (row: OrderRow) => void }) {
  const navigate = useNavigate();
  return (
    <span className="po-row-actions" onClick={(event) => event.stopPropagation()}>
      <button type="button" className="cc-icon-button" title="Order" aria-label={`Open order ${row.order.number}`} onClick={() => void navigate(orderPath(row.order.id))}>
        <FileText size={16} aria-hidden />
      </button>
      <button type="button" className="cc-icon-button" title="Patient" aria-label={`Open patient of order ${row.order.number}`} onClick={() => void navigate(patientPath(row.order.contact_id))}>
        <User size={16} aria-hidden />
      </button>
      <button type="button" className="cc-icon-button" title="Notes" aria-label={`Notes of order ${row.order.number}`} onClick={() => onNotes(row)}>
        <NotebookPen size={16} aria-hidden />
      </button>
    </span>
  );
}

type GridProps = {
  label: string;
  queryKey: string;
  search: OrderSearch;
  /** Narrows the rows the API gave (for a filter the API does not have). */
  keep?: (order: Order) => boolean;
  storageKey: string;
  toolbar?: ReactNode;
};

/** A whole order bucket: the grid, selection and the Bulk Action button under it. Without
 *  `orders.see` it says so instead of asking the API. */
export function OrderBucketGrid(props: GridProps) {
  const access = useClassicAccess();
  if (access.known && !access.can("orders.see")) return <NoAccess permission="orders.see" what="the orders" />;
  return <OrderBucketGridBody {...props} />;
}

function OrderBucketGridBody({
  label,
  queryKey,
  search,
  keep,
  storageKey,
  toolbar,
}: GridProps) {
  const access = useClassicAccess();
  const client = useQueryClient();
  const navigate = useNavigate();
  const people = usePeople();
  const branches = useBranches();
  const orders = useOrders(queryKey, search);
  const kept = useMemo(() => (orders.data?.rows ?? []).filter((order) => (keep ? keep(order) : true)), [orders.data, keep]);
  const contacts = useContacts(kept.map((order) => order.contact_id));
  const facts = useGridFacts(kept.map((order) => order.id));
  const rows: OrderRow[] = kept.map((order) => ({ order, contact: contacts.get(order.contact_id), facts: facts.get(order.id) }));
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulk, setBulk] = useState(false);
  const [notesFor, setNotesFor] = useState<OrderRow | null>(null);
  const canChange = access.canWrite("orders.change");
  const toggle = (id: string) =>
    setSelected((now) => {
      const next = new Set(now);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const selection = useMemo(() => (canChange ? { selected, toggle } : undefined), [canChange, selected]);
  const action = useMemo(() => (row: OrderRow) => <ActionButtons row={row} onNotes={setNotesFor} />, []);
  const columns = useOrderColumns({ people: people.nameOf, branchOf: branches.nameOf, action, selection });
  const total = orders.data?.total ?? 0;
  return (
    <div>
      <div className="cc-card po-grid-card">
        <DataGrid
          label={label}
          columns={columns}
          rows={rows}
          rowKey={(row) => row.order.id}
          loading={orders.isPending}
          error={orders.error ? messageOf(orders.error) : undefined}
          onRowClick={(row) => void navigate(orderPath(row.order.id))}
          storageKey={storageKey}
          exportName={label}
          toolbar={
            <>
              {canChange ? (
                <>
                  <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setSelected(new Set(kept.map((order) => order.id)))}>
                    Select All
                  </button>
                  {selected.size ? (
                    <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setSelected(new Set())}>
                      Clear Selection ({selected.size})
                    </button>
                  ) : null}
                </>
              ) : null}
              {toolbar}
            </>
          }
        />
        {total > MAX_ROWS ? <p className="cc-field-hint">Showing the first {MAX_ROWS} of {total} orders.</p> : null}
      </div>
      {canChange ? (
        <div className="po-actions">
          <button type="button" className="cc-btn cc-btn-accent" disabled={selected.size === 0} onClick={() => setBulk(true)}>
            Bulk Action
          </button>
        </div>
      ) : null}
      {bulk ? (
        <BulkActionDialog
          orders={kept.filter((order) => selected.has(order.id))}
          onClose={() => setBulk(false)}
          onDone={() => {
            setSelected(new Set());
            void client.invalidateQueries({ queryKey: ["classic", "po", "bucket"] });
          }}
        />
      ) : null}
      {notesFor ? (
        <Dialog title={`Notes - Order # ${notesFor.order.number}`} width={820} onClose={() => setNotesFor(null)}>
          <RecordNotes
            records={[
              { type: "order", id: notesFor.order.id, tag: "Order Note" },
              { type: "contact", id: notesFor.order.contact_id, tag: "Patient Note" },
            ]}
          />
        </Dialog>
      ) : null}
    </div>
  );
}

export { DateField };
