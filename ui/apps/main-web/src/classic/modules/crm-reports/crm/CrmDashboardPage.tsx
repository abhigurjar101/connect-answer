import { useQuery } from "@tanstack/react-query";
import {
  CirclePlus,
  CopyPlus,
  FileSearch,
  Hourglass,
  ListChecks,
} from "lucide-react";
import { useMemo, type ReactNode } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchActivities, fetchAccounts } from "../../../../features/crm/api";
import { fetchOpportunities } from "../../../../features/crm/opportunityApi";
import { fetchOrders } from "../../../../features/orders/api";
import { fetchTasks } from "../../../../features/workqueue/api";
import { Card, useClassicAccess, useClassicHeader } from "../../../components";
import { CRM, HeadIcon, HeadMenu, type MenuEntry } from "../shared";
import { ACCOUNT_RECORD, TaskGrid } from "./tasks";

/**
 * The old CRM Dashboard: the title bar's All Task, Approval Pending, Referral Source Search
 * and Create buttons; the four buckets (Referral Source, Opportunities, Visit Maps, Order);
 * then "My Tasks".
 */

/** The count of open CRM tasks, for the All Task badge. */
export function useOpenTaskCount() {
  const { tenant } = useWorkspace();
  const count = useQuery({
    queryKey: ["classic", "crm-reports", "open-task-count", tenant.id],
    retry: false,
    staleTime: 60_000,
    queryFn: () =>
      fetchTasks(tenant.id, {
        view: "all",
        status: "open",
        record_type: ACCOUNT_RECORD,
        limit: 1,
      }).then((found) => found.total),
  });
  return count.data;
}

/** The CRM title bar buttons, shared by the dashboard, All Task and Approval Pending. */
export function useCrmHeader(): ReactNode {
  const access = useClassicAccess();
  const taskCount = useOpenTaskCount();
  const canAddTask = access.canWrite("workqueue.change");
  const canChangeCrm = access.canWrite("crm.change");
  const canSeeTasks = access.can("workqueue.see");
  const canSeeCrm = access.can("crm.see");
  return useMemo(() => {
    const create: MenuEntry[] = [];
    const plus = <CirclePlus size={16} aria-hidden />;
    if (canAddTask)
      create.push({ label: "Add Task", to: `${CRM}/task/addTask`, icon: plus });
    if (canChangeCrm) {
      create.push({
        label: "Add Opportunity",
        to: `${CRM}/opportunity/addOpportunity`,
        icon: plus,
      });
      create.push({
        label: "Add Doctor from NPI Registry",
        to: `${CRM}/addDoctorFromNpiRegistry`,
        icon: plus,
      });
      create.push({
        label: "Add Facility",
        to: `${CRM}/referralSourceManagement?type=facility`,
        icon: plus,
      });
    }
    return (
      <div className="cr-head-actions">
        {canSeeTasks ? (
          <HeadIcon
            to={`${CRM}/allTask`}
            label="All Task"
            icon={<ListChecks size={20} aria-hidden />}
            count={taskCount}
          />
        ) : null}
        {canSeeCrm ? (
          <HeadIcon
            to={`${CRM}/pendingApproval`}
            label="Approval Pending"
            icon={<Hourglass size={20} aria-hidden />}
          />
        ) : null}
        {canSeeCrm ? (
          <HeadIcon
            to={`${CRM}/referralSourceSearch`}
            label="Referral Source Search"
            icon={<FileSearch size={20} aria-hidden />}
          />
        ) : null}
        <HeadMenu
          label="Create"
          icon={<CopyPlus size={20} aria-hidden />}
          entries={create}
        />
      </div>
    );
  }, [canAddTask, canChangeCrm, canSeeTasks, canSeeCrm, taskCount]);
}

interface Bucket {
  id: string;
  label: string;
  tone: "teal" | "orange" | "blue" | "red";
  to: string;
  count: (tenantId: string) => Promise<number>;
}

const thirtyDaysAgo = () =>
  new Date(Date.now() - 30 * 86_400_000).toISOString().slice(0, 10);

export const CRM_BUCKETS: Bucket[] = [
  {
    id: "referral-source",
    label: "Referral Source",
    tone: "blue",
    to: `${CRM}/bucket/crmReferralSource`,
    count: (tenantId) =>
      fetchAccounts(tenantId, { limit: 1 }).then((found) => found.total),
  },
  {
    id: "opportunities",
    label: "Opportunities",
    tone: "orange",
    to: `${CRM}/bucket/crmOpportunities`,
    count: (tenantId) =>
      fetchOpportunities(tenantId, { open_only: true, limit: 1 }).then(
        (found) => found.total,
      ),
  },
  {
    id: "visit-maps",
    label: "Visit Maps",
    tone: "teal",
    to: `${CRM}/bucket/crmVisitMaps`,
    count: (tenantId) =>
      fetchActivities(tenantId, {
        kind: "visit",
        occurred_from: thirtyDaysAgo(),
        limit: 1,
      }).then((found) => found.total),
  },
  {
    id: "orders",
    label: "Order",
    tone: "red",
    to: `${CRM}/bucket/crmOrders`,
    count: (tenantId) =>
      fetchOrders(tenantId, { status: "open", limit: 1 }).then(
        (found) => found.total,
      ),
  },
];

function BucketCard({ bucket }: { bucket: Bucket }) {
  const { tenant } = useWorkspace();
  const count = useQuery({
    queryKey: ["classic", "crm-reports", "bucket", tenant.id, bucket.id],
    staleTime: 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await bucket.count(tenant.id);
      } catch {
        return null;
      }
    },
  });
  if (count.data === null) return null;
  return (
    <Link className="cc-bucket" data-tone={bucket.tone} to={bucket.to}>
      <span className="cc-bucket-label">{bucket.label}</span>
      <span
        className="cc-bucket-count"
        aria-label={`${bucket.label}: ${count.data ?? "loading"}`}
      >
        {count.data === undefined ? "..." : count.data.toLocaleString()}
      </span>
    </Link>
  );
}

export function CrmDashboardPage() {
  const actions = useCrmHeader();
  const access = useClassicAccess();
  const header = useMemo(() => ({ actions }), [actions]);
  useClassicHeader(header);
  return (
    <div>
      <div className="cc-buckets">
        {CRM_BUCKETS.map((bucket) => (
          <BucketCard key={bucket.id} bucket={bucket} />
        ))}
      </div>
      {access.can("workqueue.see") ? (
        <Card title="My Tasks">
          <TaskGrid view="mine" status="open" label="My Tasks" />
        </Card>
      ) : null}
    </div>
  );
}
