import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { useWorkspace } from "../../app/WorkspaceContext";
import { fetchOrders, type OrderSearch } from "../../features/orders/api";
import { fetchItems, fetchTasks, PRIORITY, type Priority, type WorkTask } from "../../features/workqueue/api";
import { Card, LoadState } from "../components/Card";
import { DataGrid, type GridColumn } from "../components/DataGrid";
import { StatusChip } from "../components/StatusChip";

/**
 * The old user dashboard (`Dashboard > User`), the classic home page: a row of bucket
 * cards, each a count that opens its list, then "My Tasks" grouped by what they are about.
 *
 * The old buckets were configured per client workflow. The new API gives order counts by
 * status, assignment and approval, and the work queue's tasks and "Needs you" items, so
 * those are the buckets here. Each opens the matching classic list (built by the
 * patients-orders builder).
 */

interface Bucket {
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

function BucketCard({ bucket }: { bucket: Bucket }) {
  const { tenant } = useWorkspace();
  const count = useQuery({
    queryKey: ["classic", "bucket", tenant.id, bucket.id],
    staleTime: 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await bucket.count(tenant.id);
      } catch {
        // No permission for this list: the bucket is not shown, as in the old app.
        return null;
      }
    },
  });
  if (count.data === null) return null;
  return (
    <Link className="cc-bucket" data-tone={bucket.tone} to={bucket.to}>
      <span className="cc-bucket-label">{bucket.label}</span>
      <span className="cc-bucket-count" aria-label={`${bucket.label}: ${count.data ?? "loading"}`}>
        {count.data === undefined ? "…" : count.data.toLocaleString()}
      </span>
    </Link>
  );
}

const RECORD_LABEL: Record<string, string> = {
  order: "Order",
  contact: "Patient",
  crm_account: "CRM Account",
  claim: "Claim",
  document: "Document",
  intake_case: "Intake",
};

const label = (recordType: string) =>
  RECORD_LABEL[recordType] ?? recordType.replace(/_/g, " ").replace(/^\w/, (first) => first.toUpperCase());

/** Where a task's record opens in the classic UI, when it has a page there. */
export function recordPath(task: WorkTask): string | null {
  if (task.record_type === "order") return `/classic/dashboard/user/orders/${task.record_id}`;
  if (task.record_type === "contact") return `/classic/dashboard/user/patientManagement/${task.record_id}`;
  return null;
}

const COLUMNS: GridColumn<WorkTask>[] = [
  { id: "title", header: "Task" },
  { id: "due_on", header: "Due Date", width: 110 },
  {
    id: "priority",
    header: "Priority",
    width: 100,
    value: (task) => PRIORITY[task.priority as Priority] ?? task.priority,
    filter: { options: Object.values(PRIORITY).map((text) => ({ value: text, label: text })) },
  },
  {
    id: "status",
    header: "Status",
    width: 110,
    cell: (task) => <StatusChip status={task.overdue ? "overdue" : task.status} />,
    value: (task) => (task.overdue ? "Overdue" : task.status),
  },
  { id: "source", header: "Source", hidden: true },
];

function MyTasks() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const tasks = useQuery({
    queryKey: ["classic", "my-tasks", tenant.id],
    retry: false,
    queryFn: () => fetchTasks(tenant.id, { view: "mine", status: "open", limit: 200 }),
  });
  const groups = new Map<string, WorkTask[]>();
  for (const task of tasks.data?.rows ?? []) {
    const list = groups.get(task.record_type) ?? [];
    list.push(task);
    groups.set(task.record_type, list);
  }

  return (
    <Card title="My Tasks">
      <div id="my-tasks" />
      <LoadState loading={tasks.isPending} error={tasks.error} onRetry={() => void tasks.refetch()}>
        {groups.size === 0 ? <p className="cc-loading">No open tasks.</p> : null}
        {[...groups.entries()].map(([type, list]) => {
          const expanded = open[type] ?? groups.size === 1;
          return (
            <div key={type} style={{ marginBottom: 8 }}>
              <button
                type="button"
                className="cc-nav-link"
                aria-expanded={expanded}
                onClick={() => setOpen((state) => ({ ...state, [type]: !expanded }))}
              >
                {expanded ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}
                <span>
                  {label(type)} ({list.length})
                </span>
              </button>
              {expanded ? (
                <DataGrid
                  label={`${label(type)} tasks`}
                  columns={COLUMNS}
                  rows={list}
                  rowKey={(task) => task.id}
                  defaultPageSize={10}
                  onRowClick={(task) => {
                    const to = recordPath(task);
                    if (to) void navigate(to);
                  }}
                />
              ) : null}
            </div>
          );
        })}
      </LoadState>
    </Card>
  );
}

export function HomePage() {
  return (
    <div>
      <div className="cc-buckets">
        {BUCKETS.map((bucket) => (
          <BucketCard key={bucket.id} bucket={bucket} />
        ))}
      </div>
      <MyTasks />
    </div>
  );
}
