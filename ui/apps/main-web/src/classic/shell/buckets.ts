import { fetchOrders, type OrderSearch } from "../../features/orders/api";
import { fetchItems, fetchTasks } from "../../features/workqueue/api";

/** The user dashboard's bucket cards: shared by the classic home and the /app home. */
export interface Bucket {
  id: string;
  label: string;
  tone: "teal" | "orange" | "blue" | "red";
  to: string;
  count: (tenantId: string) => Promise<number>;
}

const orders = (search: OrderSearch) => (tenantId: string) =>
  fetchOrders(tenantId, { ...search, limit: 1 }).then((found) => found.total);

export const BUCKETS: Bucket[] = [
  { id: "open", label: "Open Orders", tone: "blue", to: "/classic/dashboard/user/buckets?status=open", count: orders({ status: "open" }) },
  {
    id: "unassigned",
    label: "Unassigned Orders",
    tone: "orange",
    to: "/classic/dashboard/user/unAssignedOrders",
    count: orders({ status: "open", unassigned: true }),
  },
  {
    id: "approval",
    label: "Pending Approval",
    tone: "orange",
    to: "/classic/dashboard/user/buckets?approval=pending",
    count: orders({ approval: "pending" }),
  },
  { id: "hold", label: "On Hold Orders", tone: "red", to: "/classic/dashboard/user/buckets?status=on_hold", count: orders({ status: "on_hold" }) },
  {
    id: "needs-you",
    label: "Notifications",
    tone: "teal",
    to: "/classic/dashboard/user/notification",
    count: (tenantId) => fetchItems(tenantId, { view: "mine", limit: 1 }).then((found) => found.total),
  },
  {
    id: "overdue",
    label: "Overdue Tasks",
    tone: "red",
    to: "/classic/dashboard/user#my-tasks",
    count: (tenantId) => fetchTasks(tenantId, { view: "overdue", status: "open", limit: 1 }).then((found) => found.total),
  },
];
