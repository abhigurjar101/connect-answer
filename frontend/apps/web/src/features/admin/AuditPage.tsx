import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { messageOf } from "../auth/api";
import { formatWhen, listAudit, type AuditEntry, type Page } from "./api";
import { DataTable, type Column, type PageState } from "./DataTable";
import { useStaff } from "./staffAuth";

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

export function AuditPage() {
  const { call, can } = useStaff();
  const [paging, setPaging] = useState<PageState>({ page: 0, pageSize: 25 });
  const [data, setData] = useState<Page<AuditEntry> | null>(null);
  const [error, setError] = useState("");
  const allowed = can("audit.read");

  useEffect(() => {
    if (!allowed) return undefined;
    let current = true;
    setError("");
    listAudit(call, { limit: paging.pageSize, offset: paging.page * paging.pageSize })
      .then((found) => {
        if (current) setData(found);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [call, allowed, paging]);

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
          <DataTable
            caption="Audit log"
            columns={columns}
            rows={data ? data.items : null}
            rowKey={(entry) => entry.id}
            total={data?.total ?? 0}
            paging={paging}
            onPaging={setPaging}
            error={error}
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
