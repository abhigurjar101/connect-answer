import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { Link, useSearchParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchOrder, STATUS_LABEL, type Order } from "../../../../features/orders/api";
import { cancelCycle, fetchCycles, LIVE_CYCLES, type Cycle } from "../../../../features/resupply/api";
import { messageOf } from "../../../../lib/api";
import {
  Card,
  DataGrid,
  useClassicAccess,
  useClassicToast,
  useConfirm,
  useGridQuery,
  type GridColumn,
} from "../../../components";
import {
  dateText,
  daysOutstanding,
  managementPath,
  patientName,
  shortId,
  todayIso,
  useContacts,
  usePrograms,
  workflowText,
  WORKFLOW,
} from "./shared";
import "./resupply.css";

/** The normal orders the cycles of one page made, each read once. */
export function useOrders(ids: (string | null | undefined)[]): Map<string, Order> {
  const { tenant } = useWorkspace();
  const unique = [...new Set(ids.filter((id): id is string => Boolean(id)))].sort();
  const loaded = useQuery({
    queryKey: ["classic", "resupply", "orders", tenant.id, unique],
    enabled: unique.length > 0,
    staleTime: 60_000,
    queryFn: () =>
      Promise.all(unique.map((id) => fetchOrder(tenant.id, id).catch(() => null))).then(
        (found) => new Map(found.filter((order): order is Order => order !== null).map((order) => [order.id, order])),
      ),
  });
  return loaded.data ?? new Map<string, Order>();
}

/**
 * The old patient's resupply orders grid (Resupply Order #, Normal Order #, Order Type,
 * Workflow Status, Setup Date, Days Outstanding, Action), for every patient or, with
 * `?contact=`, one. The old Action deleted a resupply order; the new API cancels the cycle.
 */
export function ResupplyOrderList() {
  const { tenant } = useWorkspace();
  const [params] = useSearchParams();
  const contactId = params.get("contact") ?? "";
  const access = useClassicAccess();
  const canDelete = access.canWrite("resupply.change");
  const confirm = useConfirm();
  const toast = useClassicToast();
  const client = useQueryClient();
  const programs = usePrograms();
  const today = todayIso();
  const { query, onQueryChange } = useGridQuery();

  const search = {
    contact_id: contactId || undefined,
    q: query.filters.patientName || undefined,
    status: query.filters.workflowStatus || undefined,
    offset: query.offset,
    limit: query.limit,
  };
  const page = useQuery({
    queryKey: ["classic", "resupply", "orders-list", tenant.id, search],
    retry: false,
    queryFn: () => fetchCycles(tenant.id, search),
  });
  const rows = page.data?.rows ?? [];
  const contacts = useContacts(rows.map((row) => row.contact_id));
  const orders = useOrders(rows.map((row) => row.order_id));

  const remove = async (cycle: Cycle) => {
    if (!(await confirm({ message: "Are you sure you want to cancel this order?", danger: true }))) return;
    try {
      await cancelCycle(tenant.id, cycle.id, "Cancelled from the resupply orders list.");
      toast.success("Resupply order cancelled.");
      await client.invalidateQueries({ queryKey: ["classic", "resupply"] });
    } catch (caught) {
      toast.error(messageOf(caught));
    }
  };

  const columns: GridColumn<Cycle>[] = [
    {
      id: "patientName",
      header: "Patient Name",
      sortable: false,
      hidden: Boolean(contactId),
      value: (row) => patientName(contacts.get(row.contact_id)),
    },
    {
      id: "resupplyOrderNumber",
      header: "Resupply Order #",
      sortable: false,
      filter: false,
      value: (row) => shortId(row.id),
      cell: (row) => <Link to={managementPath(row.contact_id, row.id)}>{shortId(row.id)}</Link>,
    },
    {
      id: "orderNo",
      header: "Normal Order #",
      sortable: false,
      filter: false,
      value: (row) => (row.order_id ? (orders.get(row.order_id)?.number ?? "") : ""),
      cell: (row) =>
        row.order_id ? (
          <Link to={`/classic/dashboard/user/orders/${row.order_id}`}>{orders.get(row.order_id)?.number ?? "Open"}</Link>
        ) : null,
    },
    { id: "orderType", header: "Order Type", sortable: false, filter: false, value: (row) => programs.orderType(row.program_id) },
    {
      id: "workflowStatus",
      header: "Workflow Status",
      sortable: false,
      value: (row) => workflowText(row.status),
      filter: { options: Object.entries(WORKFLOW).map(([value, label]) => ({ value, label })) },
    },
    {
      id: "setupDate",
      header: "Setup Date",
      sortable: false,
      filter: false,
      value: (row) => {
        const order = row.order_id ? orders.get(row.order_id) : undefined;
        return order ? dateText(order.order_date) : "";
      },
    },
    {
      id: "daysOutstanding",
      header: "Days Outstanding",
      sortable: false,
      filter: false,
      width: 120,
      value: (row) => ((LIVE_CYCLES as readonly string[]).includes(row.status) ? (daysOutstanding(row.due_on, today) ?? "") : ""),
    },
    {
      id: "orderStatus",
      header: "Order Status",
      sortable: false,
      filter: false,
      hidden: true,
      value: (row) => {
        const order = row.order_id ? orders.get(row.order_id) : undefined;
        return order ? (STATUS_LABEL[order.status] ?? order.status) : "";
      },
    },
  ];
  if (canDelete) {
    columns.push({
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      width: 75,
      cell: (row) =>
        (LIVE_CYCLES as readonly string[]).includes(row.status) ? (
          <button type="button" className="cc-icon-button" aria-label={`Cancel resupply order ${shortId(row.id)}`} onClick={() => void remove(row)}>
            <Trash2 size={16} aria-hidden />
          </button>
        ) : null,
    });
  }

  return (
    <Card>
      <DataGrid
        label="Resupply Orders"
        columns={columns}
        rows={rows}
        total={page.data?.total}
        query={query}
        onQueryChange={onQueryChange}
        loading={page.isPending}
        error={page.error ? messageOf(page.error) : undefined}
        rowKey={(row) => row.id}
        storageKey="resupply-orders"
        exportName="resupply-orders"
        emptyText="No Records Found."
      />
    </Card>
  );
}
