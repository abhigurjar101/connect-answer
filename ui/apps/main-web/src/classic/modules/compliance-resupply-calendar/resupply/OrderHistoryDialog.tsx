import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchOrders, STATUS_LABEL, type Order } from "../../../../features/orders/api";
import { fetchCycles } from "../../../../features/resupply/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, Dialog, type GridColumn } from "../../../components";
import { useManagedOrder } from "./PatientManagement";
import { dateText, dateTimeText, shortId, useCatalog } from "./shared";

interface HistoryRow {
  order: Order;
  resupplyOrderNo: string;
}

/**
 * The old Order History dialog of a resupply patient: the patient's orders (Resupply
 * Order No when a resupply order made it, Created On, Order #, Order Type, Order Setup
 * Date, Order Workflow). Choosing a row shows its products (the old product history).
 */
export function OrderHistoryDialog({ onClose }: { onClose: () => void }) {
  const { tenant } = useWorkspace();
  const { contact } = useManagedOrder();
  const [chosen, setChosen] = useState<string>("");
  const catalog = useCatalog();

  const orders = useQuery({
    queryKey: ["classic", "resupply", "order-history", tenant.id, contact.id],
    retry: false,
    queryFn: async (): Promise<HistoryRow[]> => {
      const [found, cycles] = await Promise.all([
        fetchOrders(tenant.id, { contact_id: contact.id, limit: 200 }),
        fetchCycles(tenant.id, { contact_id: contact.id, limit: 200 }).catch(() => ({ rows: [], total: 0 })),
      ]);
      return found.rows.map((order) => ({
        order,
        resupplyOrderNo: shortId(cycles.rows.find((cycle) => cycle.order_id === order.id)?.id),
      }));
    },
  });

  const columns: GridColumn<HistoryRow>[] = [
    { id: "reSupplyOrderNo", header: "Resupply Order No", value: (row) => row.resupplyOrderNo },
    { id: "normalOrderCreatedDt", header: "Created On", value: (row) => dateTimeText(row.order.created_at) },
    {
      id: "normalOrderNo",
      header: "Order #",
      value: (row) => row.order.number,
      cell: (row) => <Link to={`/classic/dashboard/user/orders/${row.order.id}`}>{row.order.number}</Link>,
    },
    { id: "normalOrderTypeDsc", header: "Order Type", value: (row) => row.order.order_type },
    { id: "normalOrderSetupDt", header: "Order Setup Date", value: (row) => dateText(row.order.order_date) },
    { id: "normalOrderWorkflowName", header: "Order Workflow", value: (row) => STATUS_LABEL[row.order.status] ?? row.order.status },
  ];
  const selected = orders.data?.find((row) => row.order.id === chosen);

  return (
    <Dialog
      title="Order History"
      width={1100}
      onClose={onClose}
      actions={
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
          Cancel
        </button>
      }
    >
      <DataGrid
        label="Order History"
        columns={columns}
        rows={orders.data ?? []}
        loading={orders.isPending}
        error={orders.error ? messageOf(orders.error) : undefined}
        rowKey={(row) => row.order.id}
        onRowClick={(row) => setChosen(row.order.id === chosen ? "" : row.order.id)}
        defaultPageSize={10}
        emptyText="No Records Found."
      />
      {selected ? (
        <section aria-label={`Products of order ${selected.order.number}`} style={{ marginTop: 8 }}>
          {selected.order.items.length ? (
            <table className="rs-table">
              <thead>
                <tr>
                  <th>Qty</th>
                  <th>HCPCS</th>
                  <th>Product ID</th>
                  <th>Product Description</th>
                  <th>Manufacturer</th>
                </tr>
              </thead>
              <tbody>
                {selected.order.items.map((item) => {
                  const product = catalog.byCode(item.code);
                  return (
                    <tr key={item.id}>
                      <td>{item.quantity}</td>
                      <td>{item.code}</td>
                      <td>{product?.code ?? ""}</td>
                      <td>{product?.name ?? ""}</td>
                      <td>{product?.manufacturer ?? ""}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ) : (
            <p>No Data Found To Display.</p>
          )}
        </section>
      ) : null}
    </Dialog>
  );
}
