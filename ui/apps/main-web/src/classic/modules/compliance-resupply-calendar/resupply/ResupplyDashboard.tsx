import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchSummary, type Summary } from "../../../../features/resupply/api";
import { LoadState, useClassicAccess, useClassicHeader } from "../../../components";
import { BUCKETS, bucketPath, RESUPPLY, type ResupplyBucket } from "./shared";
import "./resupply.css";

/** The count a bucket shows, from the resupply summary. */
export function bucketCount(bucket: ResupplyBucket, summary: Summary): number {
  if (bucket.id === "due_week") return summary.due_week;
  if (bucket.id === "due_month") return summary.due_month;
  return summary.cycles[bucket.status] ?? 0;
}

/**
 * The old Resupply Dashboard: a row of bucket cards, each a count that opens its list.
 * The old buckets were the client's resupply workflow steps; here they are the cycle
 * statuses of the new API (see `BUCKETS`).
 */
export function ResupplyDashboard() {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const canSee = access.can("resupply.see");
  const summary = useQuery({
    queryKey: ["classic", "resupply", "summary", tenant.id],
    enabled: canSee,
    retry: false,
    queryFn: () => fetchSummary(tenant.id),
  });
  const header = useMemo(
    () => ({
      actions: (
        <Link className="cc-btn cc-btn-stroked" to={`${RESUPPLY}/resupplyPtientManagement`}>
          Resupply Orders
        </Link>
      ),
    }),
    [],
  );
  useClassicHeader(header);

  if (!canSee) {
    return (
      <div className="cc-alert" data-tone="error" role="alert">
        You do not have access to the resupply orders. Ask an owner or admin for &quot;resupply.see&quot;.
      </div>
    );
  }
  return (
    <LoadState loading={summary.isPending} error={summary.error} onRetry={() => void summary.refetch()}>
      <div className="cc-buckets">
        {BUCKETS.map((bucket) => {
          const count = summary.data ? bucketCount(bucket, summary.data) : 0;
          return (
            <Link key={bucket.id} className="cc-bucket" data-tone={bucket.tone} to={bucketPath(bucket.id)}>
              <span className="cc-bucket-label">{bucket.label}</span>
              <span className="cc-bucket-count" aria-label={`${bucket.label}: ${count}`}>
                {count.toLocaleString()}
              </span>
            </Link>
          );
        })}
      </div>
    </LoadState>
  );
}
