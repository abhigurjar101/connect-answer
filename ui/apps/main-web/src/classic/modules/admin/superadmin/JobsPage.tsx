import { getJobApiV1AdminJobsCodeGet, listJobsApiV1AdminJobsGet, runJobNowApiV1AdminJobsCodeRunPost, type JobModel, type JobRunModel } from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { DataGrid, Dialog, FormGrid, LoadState, SelectField, StatusChip, Tabs, TextArea, TextField, type GridColumn } from "../../../components";
import "../admin.css";
import { formatDateTime, useAdminAction, words } from "../shared";

/**
 * The old Job screens: Job (the scheduled jobs, with Run Now), Job History (one job's runs)
 * and Job History Log (the organizations a run failed for). Jobs are run by the platform's
 * staff; anyone else sees the API's refusal.
 */

const jobsKey = ["classic", "admin", "jobs"];

/** How often a job runs, in words, where the old grid showed its cron. */
export function every(seconds: number | null): string {
  if (!seconds) return "On demand";
  if (seconds % 86400 === 0) return `Every ${seconds / 86400} day(s)`;
  if (seconds % 3600 === 0) return `Every ${seconds / 3600} hour(s)`;
  if (seconds % 60 === 0) return `Every ${seconds / 60} minute(s)`;
  return `Every ${seconds} second(s)`;
}

export function JobsPage() {
  const jobs = useQuery({ queryKey: jobsKey, queryFn: () => listJobsApiV1AdminJobsGet().then((found) => found.jobs) });
  const [job, setJob] = useState("");
  const chosen = job || jobs.data?.[0]?.code || "";
  return (
    <div className="ca-admin-page">
      <LoadState loading={jobs.isPending} error={jobs.error} onRetry={() => void jobs.refetch()}>
        <Tabs
          label="Job"
          items={[
            { id: "list", label: "Job", content: <JobList jobs={jobs.data ?? []} /> },
            { id: "history", label: "Job History", content: <JobHistory jobs={jobs.data ?? []} job={chosen} onJob={setJob} /> },
            { id: "logs", label: "Job History Log", content: <JobHistoryLog jobs={jobs.data ?? []} job={chosen} onJob={setJob} /> },
          ]}
        />
      </LoadState>
    </div>
  );
}

function JobList({ jobs }: { jobs: JobModel[] }) {
  const [running, setRunning] = useState<JobModel | null>(null);
  const columns: GridColumn<JobModel>[] = [
    {
      id: "active",
      header: "Status",
      value: (row) => (row.active ? "Active" : "Inactive"),
      cell: (row) => <StatusChip status={row.active ? "Active" : "Inactive"} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
    },
    { id: "code", header: "Name" },
    { id: "cron", header: "(✎) Cron", value: (row) => every(row.every_seconds) },
    { id: "module", header: "Module", value: (row) => words(row.module), hidden: true },
    { id: "next", header: "Next Run", value: (row) => formatDateTime(row.next_run_at) },
    { id: "pending", header: "Active Job", value: (row) => row.pending, align: "right" },
    { id: "switched_off", header: "Inactive Job", value: (row) => row.switched_off, align: "right" },
    {
      id: "action",
      header: "Action",
      value: () => "",
      sortable: false,
      filter: false,
      cell: (row) => (
        <button type="button" className="ca-admin-link" onClick={() => setRunning(row)}>
          Run Now
        </button>
      ),
    },
  ];
  return (
    <>
      <DataGrid label="Jobs" columns={columns} rows={jobs} rowKey={(row) => row.code} storageKey="admin-jobs" exportName="Job" />
      {running ? <RunNowDialog job={running} onClose={() => setRunning(null)} /> : null}
    </>
  );
}

function RunNowDialog({ job, onClose }: { job: JobModel; onClose: () => void }) {
  const { run, busy } = useAdminAction();
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const submit = () => {
    if (reason.trim().length < 3) return setError("Reason is Required");
    setError("");
    void run(() => runJobNowApiV1AdminJobsCodeRunPost(job.code, { reason: reason.trim() }), "Job queued to run.", { refresh: [jobsKey], after: onClose });
  };
  return (
    <Dialog
      title={`Run ${job.code}`}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={submit}>
            Run Now
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <TextArea label="Reason" required value={reason} maxLength={500} onChange={(event) => setReason(event.target.value)} error={error} />
    </Dialog>
  );
}

function useJob(job: string) {
  return useQuery({ queryKey: [...jobsKey, job], enabled: Boolean(job), queryFn: () => getJobApiV1AdminJobsCodeGet(job) });
}

function JobPicker({ jobs, job, onJob }: { jobs: JobModel[]; job: string; onJob: (code: string) => void }) {
  return (
    <FormGrid>
      <SelectField label="Name" options={jobs.map((item) => ({ value: item.code, label: item.code }))} value={job} onChange={(event) => onJob(event.target.value)} />
    </FormGrid>
  );
}

function JobHistory({ jobs, job, onJob }: { jobs: JobModel[]; job: string; onJob: (code: string) => void }) {
  const detail = useJob(job);
  const columns: GridColumn<JobRunModel>[] = [
    { id: "name", header: "Name", value: () => job },
    { id: "tenant", header: "Tenant", value: (row) => row.tenant_id ?? "All" },
    { id: "id", header: "Instance", value: (row) => row.id.slice(0, 8) },
    { id: "state", header: "Status", value: (row) => words(row.state), cell: (row) => <StatusChip status={words(row.state)} /> },
    { id: "fired_at", header: "Start Time", value: (row) => formatDateTime(row.fired_at) },
    { id: "completed_at", header: "End Time", value: (row) => formatDateTime(row.completed_at) },
    {
      id: "details",
      header: "Details",
      value: (row) =>
        row.error ||
        (row.organizations_tried !== null ? `${row.organizations_done ?? 0} of ${row.organizations_tried} done, ${row.organizations_failed ?? 0} failed` : row.reason),
    },
  ];
  return (
    <>
      <JobPicker jobs={jobs} job={job} onJob={onJob} />
      <LoadState loading={Boolean(job) && detail.isPending} error={detail.error}>
        <DataGrid label="Job History" columns={columns} rows={detail.data?.runs ?? []} rowKey={(row) => row.id} exportName="Job History" />
      </LoadState>
    </>
  );
}

interface LogRow {
  id: string;
  run: JobRunModel;
  identifier: string;
  details: string;
}

function JobHistoryLog({ jobs, job, onJob }: { jobs: JobModel[]; job: string; onJob: (code: string) => void }) {
  const detail = useJob(job);
  const [details, setDetails] = useState("");
  const [identifier, setIdentifier] = useState("");
  const rows: LogRow[] = (detail.data?.runs ?? []).flatMap((run) =>
    run.failed_organizations.length
      ? run.failed_organizations.map((failed, index) => {
          const item = failed as Record<string, unknown>;
          return { id: `${run.id}-${index}`, run, identifier: String(item.tenant_id ?? item.id ?? ""), details: String(item.error ?? item.message ?? "") };
        })
      : run.error
        ? [{ id: run.id, run, identifier: run.tenant_id ?? "", details: run.error }]
        : [],
  );
  const shown = rows.filter((row) => row.details.toLowerCase().includes(details.toLowerCase()) && row.identifier.includes(identifier));
  const columns: GridColumn<LogRow>[] = [
    { id: "name", header: "Name", value: () => job },
    { id: "tenant", header: "Tenant", value: (row) => row.identifier || "All" },
    { id: "instance", header: "Instance", value: (row) => row.run.id.slice(0, 8) },
    { id: "status", header: "Status", value: (row) => words(row.run.state) },
    { id: "start", header: "Start Time", value: (row) => formatDateTime(row.run.fired_at) },
    { id: "end", header: "End Time", value: (row) => formatDateTime(row.run.completed_at) },
    { id: "details", header: "History Details" },
    { id: "identifier", header: "Identifier" },
  ];
  return (
    <>
      <JobPicker jobs={jobs} job={job} onJob={onJob} />
      <FormGrid>
        <TextField label="History Details" value={details} onChange={(event) => setDetails(event.target.value)} />
        <TextField label="Identifier" value={identifier} onChange={(event) => setIdentifier(event.target.value)} />
      </FormGrid>
      <div className="ca-admin-actions">
        <button
          type="button"
          className="cc-btn cc-btn-stroked"
          onClick={() => {
            setDetails("");
            setIdentifier("");
          }}
        >
          Clear
        </button>
      </div>
      <LoadState loading={Boolean(job) && detail.isPending} error={detail.error}>
        <DataGrid label="Job History Log" columns={columns} rows={shown} rowKey={(row) => row.id} exportName="Job History Log" />
      </LoadState>
    </>
  );
}
