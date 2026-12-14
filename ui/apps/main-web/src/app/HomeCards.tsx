import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { BUCKETS } from "../classic/shell/buckets";
import { useAccess, type Access } from "./access";
import { useWorkspace } from "./WorkspaceContext";

/**
 * The classic dashboard's cards on `/app` home (decision D-06): each a count that opens its
 * list. A card shows when the person's permission and the organization's modules allow it,
 * and stays hidden when the API refuses its count, as in the old app.
 */
const GATES: Record<string, { permission: string; module?: string }> = {
  open: { permission: "orders.see" },
  unassigned: { permission: "orders.see" },
  approval: { permission: "orders.see" },
  hold: { permission: "orders.see" },
  "needs-you": { permission: "workqueue.see", module: "workqueue" },
  overdue: { permission: "workqueue.see", module: "workqueue" },
};

export function allowedBuckets(access: Pick<Access, "can" | "hasModule">) {
  return BUCKETS.filter((bucket) => {
    const gate = GATES[bucket.id];
    return !gate || (access.can(gate.permission) && (!gate.module || access.hasModule(gate.module)));
  });
}

export function HomeCards() {
  const access = useAccess();
  if (access.pending) return null;
  const buckets = allowedBuckets(access);
  if (buckets.length === 0) {
    return <p className="ws-cards-empty">Your role doesn&apos;t include orders or the work queue, so there are no counts to show here.</p>;
  }
  return (
    <ul className="ws-cards" aria-label="Your work">
      {buckets.map((bucket) => (
        <HomeCard key={bucket.id} bucket={bucket} />
      ))}
    </ul>
  );
}

function HomeCard({ bucket }: { bucket: (typeof BUCKETS)[number] }) {
  const { tenant } = useWorkspace();
  const count = useQuery({
    queryKey: ["app", "bucket", tenant.id, bucket.id],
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
    <li>
      <Link className="ws-card" data-tone={bucket.tone} to={bucket.to}>
        <span>{bucket.label}</span>
        <strong>{count.isPending ? "…" : count.data}</strong>
      </Link>
    </li>
  );
}
