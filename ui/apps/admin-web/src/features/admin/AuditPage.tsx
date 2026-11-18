import { tenantKey } from "@connect/cache-policy";
import { EnterpriseDataGrid, type Column, type PageState } from "@connect/data-grid";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { useStaff } from "../../app/staffAuth";
import { messageOf } from "../../lib/api";
import { formatWhen, listAudit, type AuditEntry } from "./api";

const columns: Column<AuditEntry>[] = [
  { key: "when", header: "When", render: (entry) => formatWhen(entry.occurred_at) },
  { key: "who", header: "Who", render: (entry) => entry.actor_email },
  { key: "action", header: "Action", render: (entry) => <strong>{entry.action}</strong> },
  {
    key: "subject",
    header: "About",
    render: (entry) =>
      entry.tenant_id ? (
        <Link to={`/admin/tenants/${entry.tenant_id}`}>{entry.subject}</Link>
      ) : (
        entry.subject
      ),
  },
  { key: "reason", header: "Reason", render: (entry) => entry.reason },
];

/** The staff audit log: a server-paged EnterpriseDataGrid fed by TanStack Query. */
export function AuditPage() {
  const { call, can } = useStaff();
  const [paging, setPaging] = useState<PageState>({ page: 0, pageSize: 25 });
  const allowed = can("audit.read");

  const audit = useQuery({
    queryKey: tenantKey("platform", "audit", paging),
    queryFn: () => listAudit(call, { limit: paging.pageSize, offset: paging.page * paging.pageSize }),
    enabled: allowed,
    placeholderData: keepPreviousData,
  });

  return (
    <>
      <div className="ad-head">
        <div>
          <h1>Audit log</h1>
          <p className="ad-sub">
            Every staff action: who, what, when, and why. Entries cannot be edited or removed.
          </p>
        </div>
      </div>
      {allowed ? (
        <div className="ad-card">
          <EnterpriseDataGrid
            caption="Audit log"
            columns={columns}
            rows={audit.data ? audit.data.items : null}
            rowKey={(entry) => entry.id}
            total={audit.data?.total ?? 0}
            paging={paging}
            onPaging={setPaging}
            error={audit.error ? messageOf(audit.error) : ""}
            empty="No entries yet."
          />
        </div>
      ) : (
        <div className="ad-card ad-card-pad">
          <p className="ad-muted">Your role cannot read the audit log.</p>
        </div>
      )}
    </>
  );
}
