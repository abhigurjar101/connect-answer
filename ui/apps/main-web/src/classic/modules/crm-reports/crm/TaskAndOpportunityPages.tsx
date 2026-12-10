import { useMemo } from "react";

import { Tabs, useClassicHeader } from "../../../components";
import { useCrmHeader } from "./CrmDashboardPage";
import { OpportunityGrid } from "./opportunities";
import { TaskGrid } from "./tasks";

export { OpportunityGrid } from "./opportunities";

/** All Task (Open Task, Completed Task), Approval Pending (Pending, Completed) and the
 *  Opportunities bucket. */

export function AllTaskPage() {
  const actions = useCrmHeader();
  const header = useMemo(() => ({ actions }), [actions]);
  useClassicHeader(header);
  return (
    <Tabs
      label="All Task"
      items={[
        {
          id: "open",
          label: "Open Task",
          content: <TaskGrid view="all" status="open" label="Open Task" />,
        },
        {
          id: "completed",
          label: "Completed Task",
          content: <TaskGrid view="all" status="done" label="Completed Task" />,
        },
      ]}
    />
  );
}

export function PendingApprovalPage() {
  const actions = useCrmHeader();
  const header = useMemo(() => ({ actions }), [actions]);
  useClassicHeader(header);
  return (
    <Tabs
      label="Approval Pending"
      items={[
        {
          id: "pending",
          label: "Pending",
          content: <OpportunityGrid label="Pending" approval="pending" />,
        },
        {
          id: "completed",
          label: "Completed",
          content: (
            <OpportunityGrid label="Completed" approval="decided" completed />
          ),
        },
      ]}
    />
  );
}

export function OpportunitiesBucketPage() {
  return (
    <div className="cr-panel">
      <OpportunityGrid label="Opportunities" completed />
    </div>
  );
}
