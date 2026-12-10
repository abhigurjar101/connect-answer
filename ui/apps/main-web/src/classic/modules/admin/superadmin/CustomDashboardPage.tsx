import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  addDashboard,
  addView,
  fetchDashboards,
  fetchReports,
  fetchViews,
  removeDashboard,
  removeView,
  saveDashboard,
  saveView,
  type Dashboard,
  type Report,
  type SavedView,
  type Tile,
} from "../../../../features/reporting/api";
import { putRecord, recordBy, recordText } from "../../../../features/reference/records";
import { Checkbox, DataGrid, Dialog, FormGrid, LoadState, SelectField, StatusChip, Tabs, TextField, useClassicAccess, useConfirm, type GridColumn } from "../../../components";
import "../admin.css";
import { GridButtons, formatDate, useAdminAction, useTenantId, words } from "../shared";
import { recordsKey, useRecords } from "../other/RecordGrid";

/**
 * The old Custom Dashboard Config: the Custom Dashboard Config tab (dashboards, with their
 * add form and its buckets) and the Custom Dashboard Bucket Config tab (the buckets a
 * dashboard can show). In the new API a dashboard is a reporting dashboard and a bucket is
 * a counter report shown as one of its tiles, or a saved view of a counter report (the
 * report with its own filter values), which "Add Bucket" makes. A dashboard's icon and
 * favicon are its setup record.
 */

const dashboardsKey = (tenantId: string) => ["classic", "admin", "dashboards", tenantId];
const reportsKey = (tenantId: string) => ["classic", "admin", "reports", tenantId];
const viewsKey = (tenantId: string) => ["classic", "admin", "bucket-views", tenantId];

export function CustomDashboardPage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Custom Dashboard Config"
        items={[
          { id: "config", label: "Custom Dashboard Config", content: <DashboardList /> },
          { id: "buckets", label: "Custom Dashboard Bucket Config", content: <BucketList /> },
        ]}
      />
    </div>
  );
}

/** One bucket: a counter report as it is, or a saved view of one. */
interface Bucket {
  key: string;
  report: Report;
  view: SavedView | null;
  title: string;
  params: Record<string, string>;
  created_at: string;
}

const sameParams = (a: Record<string, unknown> | undefined, b: Record<string, unknown> | undefined) => JSON.stringify(a ?? {}) === JSON.stringify(b ?? {});

function useBuckets() {
  const tenantId = useTenantId();
  const reports = useQuery({ queryKey: reportsKey(tenantId), queryFn: () => fetchReports(tenantId).then((found) => found.filter((report) => report.counter)) });
  const views = useQuery({ queryKey: viewsKey(tenantId), queryFn: () => fetchViews(tenantId, { limit: 200 }).then((page) => page.rows), retry: false });
  const byId = new Map((reports.data ?? []).map((report) => [report.id, report]));
  const buckets: Bucket[] = [
    ...(reports.data ?? []).map((report) => ({ key: `r:${report.id}`, report, view: null, title: report.title, params: {}, created_at: "" })),
    ...(views.data ?? []).flatMap((view) => {
      const report = byId.get(view.report_id);
      return report ? [{ key: `v:${view.id}`, report, view, title: view.name, params: { ...view.params } as Record<string, string>, created_at: view.created_at }] : [];
    }),
  ];
  return { buckets, isPending: reports.isPending, error: reports.error, refetch: () => void reports.refetch() };
}

function DashboardList() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const { run } = useAdminAction();
  const [editing, setEditing] = useState<Dashboard | "new" | null>(null);
  const dashboards = useQuery({ queryKey: dashboardsKey(tenantId), queryFn: () => fetchDashboards(tenantId, { limit: 200 }).then((page) => page.rows) });
  const canChange = access.canWrite("reporting.dashboards.change");

  const remove = async (dashboard: Dashboard) => {
    if (!(await confirm({ message: `Delete the dashboard "${dashboard.name}"?`, danger: true, confirmLabel: "Delete" }))) return;
    await run(() => removeDashboard(tenantId, dashboard.id), "Dashboard deleted successfully.", { refresh: [dashboardsKey(tenantId)] });
  };

  const columns: GridColumn<Dashboard>[] = [
    { id: "status", header: "Status", value: () => "Active", cell: () => <StatusChip status="Active" tone="success" /> },
    { id: "name", header: "Dashboard Name" },
    { id: "type", header: "Dashboard Type", value: (row) => (row.shared ? "Shared" : "Personal"), filter: { options: [{ value: "Shared", label: "Shared" }, { value: "Personal", label: "Personal" }] } },
    { id: "tiles", header: "Buckets", value: (row) => row.tiles.length, align: "right" },
    { id: "task", header: "My Task", value: () => "", sortable: false, filter: false },
    { id: "created_by", header: "Created By", value: (row) => row.owner_user_id.slice(0, 8), hidden: true },
    { id: "created_at", header: "Created On", value: (row) => formatDate(row.created_at) },
    {
      id: "action",
      header: "Action",
      value: () => "",
      sortable: false,
      filter: false,
      cell: (row) =>
        canChange ? (
          <span className="ca-admin-buttons">
            <button type="button" className="ca-admin-link" onClick={() => setEditing(row)}>
              Edit
            </button>
            <button type="button" className="ca-admin-link" onClick={() => void remove(row)}>
              Delete
            </button>
          </span>
        ) : null,
    },
  ];
  return (
    <LoadState loading={dashboards.isPending} error={dashboards.error} onRetry={() => void dashboards.refetch()}>
      <DataGrid
        label="Custom Dashboards"
        columns={columns}
        rows={dashboards.data ?? []}
        rowKey={(row) => row.id}
        storageKey="admin-custom-dashboard"
        exportName="Custom Dashboard Config"
        toolbar={
          canChange ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                Add Dashboard
              </button>
            </GridButtons>
          ) : null
        }
      />
      {editing ? <DashboardDialog dashboard={editing === "new" ? null : editing} onClose={() => setEditing(null)} /> : null}
    </LoadState>
  );
}

function DashboardDialog({ dashboard, onClose }: { dashboard: Dashboard | null; onClose: () => void }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const { buckets, isPending, error: bucketsError } = useBuckets();
  const extras = useRecords("reporting", "dashboard_extras");
  const extra = dashboard ? recordBy(extras.data?.records, "dashboard_id", dashboard.id) : undefined;
  const { run, busy } = useAdminAction();
  const [name, setName] = useState(dashboard?.name ?? "");
  const [shared, setShared] = useState(dashboard?.shared ?? true);
  const [icons, setIcons] = useState<{ icon: string; favicon: string } | null>(null);
  const shownIcons = icons ?? { icon: recordText(extra?.values.icon), favicon: recordText(extra?.values.favicon) };
  /** A tile is the bucket with the same report and the same filter values. */
  const keyOf = (tile: Tile) =>
    buckets.find((bucket) => bucket.view && bucket.report.id === tile.report_id && sameParams(bucket.params, tile.params))?.key ?? `r:${tile.report_id}`;
  const [chosen, setChosen] = useState<string[] | null>(null);
  const picked = chosen ?? (dashboard?.tiles ?? []).map(keyOf);
  const [error, setError] = useState("");

  const submit = async () => {
    if (!name.trim()) return setError("Dashboard Name is Required");
    setError("");
    const tiles: Tile[] = picked.flatMap((key) => {
      const bucket = buckets.find((item) => item.key === key);
      if (!bucket) return dashboard?.tiles.filter((tile) => keyOf(tile) === key) ?? [];
      return [{ report_id: bucket.report.id, title: bucket.title, params: bucket.params }];
    });
    await run(
      async () => {
        const saved = dashboard ?? (await addDashboard(tenantId, name, shared));
        const result = await saveDashboard(tenantId, { id: saved.id, name, shared, tiles });
        if (icons) await putRecord(tenantId, "reporting", "dashboard_extras", extra, { values: { dashboard_id: saved.id, icon: icons.icon.trim(), favicon: icons.favicon.trim() } });
        return result;
      },
      "Dashboard saved successfully.",
      { refresh: [dashboardsKey(tenantId), recordsKey(tenantId, "reporting", "dashboard_extras")], after: onClose },
    );
  };

  const toggle = (bucket: Bucket, on: boolean) => setChosen(on ? [...picked, bucket.key] : picked.filter((key) => key !== bucket.key));
  const canIcons = access.canWrite("reference.lists.change");

  return (
    <Dialog
      title={dashboard ? "Edit Dashboard" : "Add Dashboard"}
      onClose={onClose}
      width={800}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void submit()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Dashboard Name" required placeholder="Enter Dashboard Name" value={name} maxLength={80} onChange={(event) => setName(event.target.value)} error={error} />
        <TextField
          label="Dashboard Icon"
          placeholder="Icon Class"
          maxLength={80}
          disabled={!canIcons}
          value={shownIcons.icon}
          onChange={(event) => setIcons({ ...shownIcons, icon: event.target.value })}
        />
        <TextField
          label="Dashboard Favicon Icon"
          placeholder="Favicon Icon"
          maxLength={80}
          disabled={!canIcons}
          value={shownIcons.favicon}
          onChange={(event) => setIcons({ ...shownIcons, favicon: event.target.value })}
        />
        <Checkbox label="Shared with everyone" checked={shared} onChange={(event) => setShared(event.target.checked)} />
      </FormGrid>
      <h3 className="ca-admin-section-title">Bucket</h3>
      <LoadState loading={isPending} error={bucketsError}>
        <FormGrid>
          {buckets.map((bucket) => (
            <Checkbox key={bucket.key} label={bucket.title} checked={picked.includes(bucket.key)} onChange={(event) => toggle(bucket, event.target.checked)} />
          ))}
        </FormGrid>
      </LoadState>
    </Dialog>
  );
}

function BucketList() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const { run } = useAdminAction();
  const { buckets, isPending, error, refetch } = useBuckets();
  const [editing, setEditing] = useState<Bucket | "new" | null>(null);
  const canChange = access.canWrite("reporting.see");

  const remove = async (bucket: Bucket) => {
    if (!bucket.view || !(await confirm({ message: `Delete the bucket "${bucket.title}"?`, danger: true, confirmLabel: "Delete" }))) return;
    const id = bucket.view.id;
    await run(() => removeView(tenantId, id), "Bucket deleted successfully.", { refresh: [viewsKey(tenantId)] });
  };

  const columns: GridColumn<Bucket>[] = [
    { id: "status", header: "Status", value: () => "Active", cell: () => <StatusChip status="Active" tone="success" /> },
    { id: "title", header: "Bucket Name" },
    { id: "report", header: "Counter", value: (row) => row.report.title },
    { id: "owner", header: "Created By", value: (row) => (row.view ? "You" : words(row.report.owner)) },
    { id: "created", header: "Created On", value: (row) => (row.created_at ? formatDate(row.created_at) : "") },
    {
      id: "action",
      header: "Action",
      value: () => "",
      sortable: false,
      filter: false,
      cell: (row) =>
        row.view && canChange ? (
          <span className="ca-admin-buttons">
            <button type="button" className="ca-admin-link" onClick={() => setEditing(row)}>
              Edit
            </button>
            <button type="button" className="ca-admin-link" onClick={() => void remove(row)}>
              Delete
            </button>
          </span>
        ) : null,
    },
  ];
  return (
    <LoadState loading={isPending} error={error} onRetry={refetch}>
      <DataGrid
        label="Custom Dashboard Buckets"
        columns={columns}
        rows={buckets}
        rowKey={(row) => row.key}
        storageKey="admin-custom-dashboard-bucket"
        exportName="Custom Dashboard Bucket Config"
        toolbar={
          canChange ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                Add Bucket
              </button>
            </GridButtons>
          ) : null
        }
      />
      {editing ? (
        <BucketDialog reports={buckets.filter((bucket) => !bucket.view).map((bucket) => bucket.report)} bucket={editing === "new" ? null : editing} onClose={() => setEditing(null)} />
      ) : null}
    </LoadState>
  );
}

/** A bucket of its own: a counter report with filter values, kept as a saved view. */
function BucketDialog({ reports, bucket, onClose }: { reports: Report[]; bucket: Bucket | null; onClose: () => void }) {
  const tenantId = useTenantId();
  const { run, busy } = useAdminAction();
  const [reportId, setReportId] = useState(bucket?.report.id ?? "");
  const [name, setName] = useState(bucket?.title ?? "");
  const [params, setParams] = useState<Record<string, string>>(bucket?.params ?? {});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const report = reports.find((item) => item.id === reportId) ?? bucket?.report;

  const submit = async () => {
    const found: Record<string, string> = {};
    if (!report) found.report = "Counter is Required";
    if (!name.trim()) found.name = "Bucket Name is Required";
    for (const param of report?.params ?? []) if (param.required && !(params[param.name] ?? "").trim()) found[param.name] = `${param.label} is Required`;
    setErrors(found);
    if (Object.keys(found).length || !report) return;
    const ask = { params, columns: [], sort: "", descending: false };
    await run(() => (bucket?.view ? saveView(tenantId, bucket.view.id, report, name, ask) : addView(tenantId, report, name, ask)), "Bucket saved successfully.", {
      refresh: [viewsKey(tenantId)],
      after: onClose,
    });
  };

  return (
    <Dialog
      title={bucket ? "Edit Bucket" : "Add Bucket"}
      onClose={onClose}
      width={720}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void submit()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Counter"
          required
          placeholder="Select"
          disabled={Boolean(bucket)}
          options={reports.map((item) => ({ value: item.id, label: item.title }))}
          value={reportId}
          error={errors.report}
          onChange={(event) => {
            setReportId(event.target.value);
            setParams({});
          }}
        />
        <TextField label="Bucket Name" required maxLength={120} value={name} error={errors.name} onChange={(event) => setName(event.target.value)} />
        {(report?.params ?? []).map((param) =>
          param.type === "choice" ? (
            <SelectField
              key={param.name}
              label={param.label}
              required={param.required}
              placeholder="Select"
              options={param.choices.map((choice) => ({ value: choice, label: words(choice) }))}
              value={params[param.name] ?? ""}
              error={errors[param.name]}
              onChange={(event) => setParams({ ...params, [param.name]: event.target.value })}
            />
          ) : (
            <TextField
              key={param.name}
              label={param.label}
              required={param.required}
              type={param.type === "date" ? "date" : param.type === "integer" ? "number" : "text"}
              value={params[param.name] ?? ""}
              error={errors[param.name]}
              onChange={(event) => setParams({ ...params, [param.name]: event.target.value })}
            />
          ),
        )}
      </FormGrid>
    </Dialog>
  );
}
