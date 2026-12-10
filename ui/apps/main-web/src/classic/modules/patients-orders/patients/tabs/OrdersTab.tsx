import { useQuery } from "@tanstack/react-query";
import { PlusCircle } from "lucide-react";
import { Link, useNavigate } from "react-router";

import { useWorkspace } from "../../../../../app/WorkspaceContext";
import type { Contact } from "../../../../../features/contacts/api";
import { APPROVAL_LABEL, fetchOrders, PURPOSE_LABEL, STATUS_LABEL, STATUSES, type Order } from "../../../../../features/orders/api";
import { CYCLE_STATUS, fetchCycles, itemText, type Cycle } from "../../../../../features/resupply/api";
import { DataGrid, LoadState, StatusChip, useClassicAccess, type GridColumn } from "../../../../components";
import { mdy } from "../../shared/format";
import { usePeople } from "../../shared/lookups";
import { newOrderPath, orderPath } from "../common";

/**
 * The old Order tab: "Normal Orders" (the patient's orders, Add Order Information on the
 * right of the title) and "Resupply Temp Orders" (resupply cycles waiting to become orders).
 */

export function OrdersTab({ contact }: { contact: Contact }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const navigate = useNavigate();
  const people = usePeople();
  const orders = useQuery({
    queryKey: ["classic", "po", "patient-orders", tenant.id, contact.id, "all"],
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { contact_id: contact.id, limit: 200 }),
  });
  const cycles = useQuery({
    queryKey: ["classic", "po", "patient-cycles", tenant.id, contact.id],
    retry: false,
    queryFn: () => fetchCycles(tenant.id, { contact_id: contact.id, status: "live", limit: 100 }),
  });

  const columns: GridColumn<Order>[] = [
    { id: "number", header: "Order #", cell: (row) => <Link to={orderPath(row.id)}>{row.number}</Link> },
    { id: "order_type", header: "Type" },
    { id: "purpose", header: "Purpose", value: (row) => PURPOSE_LABEL[row.purpose] ?? row.purpose },
    {
      id: "status",
      header: "Order Workflow",
      value: (row) => STATUS_LABEL[row.status] ?? row.status,
      cell: (row) => <StatusChip status={STATUS_LABEL[row.status] ?? row.status} />,
      filter: { options: STATUSES.map((status) => ({ value: STATUS_LABEL[status]!, label: STATUS_LABEL[status]! })) },
    },
    { id: "order_date", header: "Date", value: (row) => row.order_date, cell: (row) => mdy(row.order_date) },
    { id: "needed_date", header: "Date Needed", value: (row) => row.needed_date, cell: (row) => mdy(row.needed_date) },
    { id: "assignee_id", header: "Assign To", value: (row) => people.nameOf(row.assignee_id) },
    { id: "prescriber_name", header: "Doctor" },
    { id: "approval", header: "Approval", value: (row) => APPROVAL_LABEL[row.approval] ?? row.approval, hidden: true },
  ];
  const cycleColumns: GridColumn<Cycle>[] = [
    { id: "due_on", header: "Date Needed", value: (row) => row.due_on, cell: (row) => mdy(row.due_on) },
    { id: "status", header: "Status", value: (row) => CYCLE_STATUS[row.status] ?? row.status },
    { id: "items", header: "Product Description", value: (row) => row.items.map(itemText).join(", ") },
    { id: "attempts", header: "Attempts", align: "right" },
    { id: "order_id", header: "Order #", cell: (row) => (row.order_id ? <Link to={orderPath(row.order_id)}>Open</Link> : "--"), value: (row) => row.order_id ?? "" },
  ];

  return (
    <div>
      <section className="po-panel" aria-label="Normal Orders">
        <div className="po-panel-head" style={{ display: "flex" }}>
          <span>Normal Orders ({orders.data?.total ?? 0})</span>
          <span style={{ flex: 1 }} />
          {access.canWrite("orders.change") && contact.active ? (
            <button type="button" className="cc-icon-button" aria-label="Add Order Information" title="Add Order Information" onClick={() => void navigate(newOrderPath(contact.id))}>
              <PlusCircle size={20} aria-hidden />
            </button>
          ) : null}
        </div>
        <div className="po-panel-body">
          <LoadState loading={orders.isPending} error={orders.error} onRetry={() => void orders.refetch()}>
            <DataGrid
              label="Normal Orders"
              columns={columns}
              rows={orders.data?.rows ?? []}
              rowKey={(row) => row.id}
              storageKey="classic.patient.orders"
              onRowClick={(row) => void navigate(orderPath(row.id))}
            />
          </LoadState>
        </div>
      </section>
      <section className="po-panel" aria-label="Resupply Temp Orders">
        <div className="po-panel-head">Resupply Temp Orders ({cycles.data?.total ?? 0})</div>
        <div className="po-panel-body">
          <LoadState loading={cycles.isPending} error={cycles.error}>
            <DataGrid label="Resupply Temp Orders" columns={cycleColumns} rows={cycles.data?.rows ?? []} rowKey={(row) => row.id} defaultPageSize={10} />
          </LoadState>
        </div>
      </section>
    </div>
  );
}
