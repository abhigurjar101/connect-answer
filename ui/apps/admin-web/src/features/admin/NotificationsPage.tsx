import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router";

import { messageOf } from "../../lib/api";
import { acknowledgeAlert, formatWhen, listAlerts, type AlertPage, type StaffAlert } from "./api";
import { EnterpriseDataGrid, type Column, type PageState } from "@connect/data-grid";
import { useStaff } from "../../app/staffAuth";

const severityLabels: Record<string, string> = {
  critical: "Critical",
  warning: "Warning",
  info: "Info",
};

const severityTones: Record<string, string> = {
  critical: "attention",
  warning: "progress",
  info: "off",
};

const states = [
  { value: "open", label: "Open" },
  { value: "resolved", label: "Resolved" },
  { value: "all", label: "All" },
];

function status(alert: StaffAlert): string {
  if (alert.resolved_at) return `Resolved ${formatWhen(alert.resolved_at)}`;
  if (alert.acknowledged_at) return `Acknowledged by ${alert.acknowledged_email}`;
  return "Open";
}

export function NotificationsPage() {
  const { call, can } = useStaff();
  const [state, setState] = useState("open");
  const [paging, setPaging] = useState<PageState>({ page: 0, pageSize: 25 });
  const [data, setData] = useState<AlertPage | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const mayManage = can("alerts.manage");

  const load = useCallback(
    () =>
      listAlerts(call, state, { limit: paging.pageSize, offset: paging.page * paging.pageSize }),
    [call, state, paging],
  );

  useEffect(() => {
    let current = true;
    setError("");
    load()
      .then((found) => {
        if (current) setData(found);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [load]);

  const acknowledge = useCallback(
    async (alert: StaffAlert) => {
      setBusy(alert.id);
      setError("");
      try {
        await acknowledgeAlert(call, alert.id);
        setData(await load());
      } catch (caught) {
        setError(messageOf(caught));
      } finally {
        setBusy("");
      }
    },
    [call, load],
  );

  const columns = useMemo<Column<StaffAlert>[]>(
    () => [
      {
        key: "severity",
        header: "Severity",
        render: (alert) => (
          <span className="ad-chip" data-tone={severityTones[alert.severity]}>
            {severityLabels[alert.severity] ?? alert.severity}
          </span>
        ),
      },
      {
        key: "alert",
        header: "What is wrong",
        render: (alert) => (
          <>
            <strong>{alert.title}</strong>
            <br />
            <span className="ad-muted">{alert.detail}</span>
            {alert.tenant_id ? (
              <>
                {" "}
                <Link to={`/admin/tenants/${alert.tenant_id}`}>Open the organization</Link>
              </>
            ) : null}
          </>
        ),
      },
      { key: "rule", header: "Rule", render: (alert) => alert.rule_label },
      { key: "first", header: "First seen", render: (alert) => formatWhen(alert.first_seen_at) },
      { key: "last", header: "Last seen", render: (alert) => formatWhen(alert.last_seen_at) },
      { key: "status", header: "Status", render: status },
      {
        key: "action",
        header: "Action",
        align: "end",
        render: (alert) =>
          mayManage && alert.state === "open" ? (
            <button
              type="button"
              className="ad-link"
              disabled={busy === alert.id}
              onClick={() => void acknowledge(alert)}
            >
              Acknowledge<span className="visually-hidden">: {alert.title}</span>
            </button>
          ) : null,
      },
    ],
    [mayManage, busy, acknowledge],
  );

  const open = data?.open ?? {};
  const openTotal = Object.values(open).reduce((sum, count) => sum + count, 0);
  const stats = [
    { label: "Open", value: openTotal },
    { label: "Critical", value: open.critical ?? 0 },
    { label: "Warning", value: open.warning ?? 0 },
    { label: "Info", value: open.info ?? 0 },
  ];

  return (
    <>
      <div className="ad-head">
        <div>
          <h1>Notifications</h1>
          <p className="ad-sub">
            Things that are broken or overdue. The system checks every five minutes and closes
            each one when it is fixed. Acknowledge one to show you are on it.
          </p>
        </div>
      </div>

      <dl className="ad-kpis">
        {stats.map((item) => (
          <div key={item.label} className="ad-kpi ad-stat">
            <dt>{item.label}</dt>
            <dd>{data ? item.value : "–"}</dd>
          </div>
        ))}
      </dl>

      <div className="ad-card">
        <div className="ad-toolbar">
          <label className="visually-hidden" htmlFor="alert-state">
            Show
          </label>
          <select
            id="alert-state"
            value={state}
            onChange={(event) => {
              setState(event.target.value);
              setPaging((existing) => ({ ...existing, page: 0 }));
            }}
          >
            {states.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
        </div>
        <EnterpriseDataGrid
          caption="Notifications"
          columns={columns}
          rows={data ? data.items : null}
          rowKey={(alert) => alert.id}
          total={data?.total ?? 0}
          paging={paging}
          onPaging={setPaging}
          error={error}
          empty={state === "open" ? "Nothing is wrong right now." : "No notifications."}
        />
      </div>
    </>
  );
}
