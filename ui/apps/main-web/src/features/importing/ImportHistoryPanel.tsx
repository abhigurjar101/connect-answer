import { useToast } from "@connect/ui-web";
import { useCallback, useEffect, useState } from "react";

import { useWorkspace } from "../../app/WorkspaceContext";
import { messageOf } from "../../lib/api";
import {
  downloadRejectedCsv,
  listImportJobs,
  rollbackImportJob,
  type ImportJobModel,
  type RollbackResponse,
} from "./api";
import { JOB_STATUS_TONE, shortJobCode } from "./importFormatters";
import "./importing.css";

interface ImportHistoryPanelProps {
  entityType?: string;
  onOpenJob: (jobId: string) => void;
  onChanged?: () => void;
}

export function ImportHistoryPanel({
  entityType = "outreach.lead",
  onOpenJob,
  onChanged,
}: ImportHistoryPanelProps) {
  const { tenant, canManage } = useWorkspace();
  const toast = useToast();
  const [jobs, setJobs] = useState<ImportJobModel[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [pendingRollback, setPendingRollback] = useState<{
    jobId: string;
    preview: RollbackResponse;
  } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await listImportJobs(tenant.id, entityType, 25, 0);
      setJobs(res.jobs);
    } catch {
      setJobs([]);
    } finally {
      setLoading(false);
    }
  }, [entityType, tenant.id]);

  useEffect(() => {
    void load();
  }, [load]);

  const handlePreviewRollback = async (jobId: string) => {
    setBusyId(jobId);
    try {
      const preview = await rollbackImportJob(tenant.id, jobId, { dry_run: true });
      setPendingRollback({ jobId, preview });
    } catch (err: unknown) {
      toast.error(messageOf(err));
    } finally {
      setBusyId(null);
    }
  };

  const handleConfirmRollback = async () => {
    if (!pendingRollback) return;
    setBusyId(pendingRollback.jobId);
    try {
      const done = await rollbackImportJob(tenant.id, pendingRollback.jobId, { dry_run: false });
      toast.success(`Rolled back ${done.reverted} records (later edits preserved).`);
      setPendingRollback(null);
      await load();
      onChanged?.();
    } catch (err: unknown) {
      toast.error(messageOf(err));
    } finally {
      setBusyId(null);
    }
  };

  if (loading || jobs.length === 0) return null;

  return (
    <section className="rp-imp" aria-labelledby="universal-imports-title">
      <div className="rp-imp-card-head">
        <h3 id="universal-imports-title">Recent Imports</h3>
        <span className="rp-imp-muted">{jobs.length} recent</span>
      </div>

      {pendingRollback ? (
        <div style={{ padding: "12px 14px", borderBottom: "1px solid var(--rp-border-soft)" }}>
          <div className="rp-imp-banner" data-tone="warn">
            <div>
              <strong>Rollback #{shortJobCode(pendingRollback.jobId)}:</strong>{" "}
              {pendingRollback.preview.reverted} revertable,{" "}
              {pendingRollback.preview.partial_conflict} partial conflicts,{" "}
              {pendingRollback.preview.skipped_conflict} protected/edited rows skipped.
            </div>
            <div className="rp-imp-actions">
              <button
                type="button"
                className="rp-imp-btn-secondary"
                disabled={busyId !== null}
                onClick={() => setPendingRollback(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="rp-imp-btn-danger"
                disabled={busyId !== null}
                onClick={() => void handleConfirmRollback()}
              >
                Confirm Rollback
              </button>
            </div>
          </div>
        </div>
      ) : null}

      <div className="rp-imp-table-wrap" style={{ border: 0, borderRadius: 0 }}>
        <table className="rp-imp-table">
          <thead>
            <tr>
              <th scope="col">Source</th>
              <th scope="col">Status</th>
              <th scope="col">Summary</th>
              <th scope="col">Actions</th>
            </tr>
          </thead>
          <tbody>
            {jobs.map((job) => {
              const counts = job.summary_counts ?? {};
              const tone = JOB_STATUS_TONE[job.status] ?? "accent";
              const displaySource =
                job.source_name ||
                (job.origin && job.origin !== "wizard" ? job.origin : "Uploaded batch");
              return (
                <tr key={job.id}>
                  <td>
                    <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                      <code className="rp-imp-mono-id">#{shortJobCode(job.id)}</code>
                      <strong>{displaySource}</strong>
                    </div>
                    <div className="rp-imp-muted" style={{ marginTop: "2px" }}>
                      {new Date(job.created_at).toLocaleString()}
                    </div>
                  </td>
                  <td>
                    <span className="rp-imp-badge" data-tone={tone}>
                      {job.status.replace(/_/g, " ")}
                    </span>
                  </td>
                  <td>
                    Applied: <strong>{counts.applied ?? counts.new ?? 0}</strong> · Stopped:{" "}
                    {counts.stopped ?? 0} · Invalid: {counts.invalid ?? 0}
                  </td>
                  <td>
                    <div className="rp-imp-actions" style={{ flexWrap: "nowrap" }}>
                      <button
                        type="button"
                        className="rp-imp-link"
                        onClick={() => onOpenJob(job.id)}
                      >
                        Open
                      </button>
                      {((counts.invalid ?? 0) > 0 || (counts.failed ?? 0) > 0) && (
                        <button
                          type="button"
                          className="rp-imp-link"
                          onClick={() => void downloadRejectedCsv(tenant.id, job.id)}
                        >
                          Rejected CSV
                        </button>
                      )}
                      {canManage && ["completed", "partial_success"].includes(job.status) && (
                        <button
                          type="button"
                          className="rp-imp-link"
                          disabled={busyId === job.id}
                          onClick={() => void handlePreviewRollback(job.id)}
                        >
                          Rollback
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
