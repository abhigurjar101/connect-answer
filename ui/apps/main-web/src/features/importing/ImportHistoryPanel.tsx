import { useCallback, useEffect, useState } from "react";

import { useWorkspace } from "../../app/WorkspaceContext";
import { listImportFiles, listImportJobs } from "./api";
import "./importing.css";

interface ImportHistoryPanelProps {
  entityType?: string;
  onOpenJob: (jobId: string) => void;
  onChanged?: () => void;
}

interface AnalyzedFile {
  jobId: string;
  name: string;
}

export function ImportHistoryPanel(props: ImportHistoryPanelProps) {
  const { tenant } = useWorkspace();
  return <TenantHistory key={`${tenant.id}:${props.entityType ?? "outreach.lead"}`} {...props} />;
}

function TenantHistory({
  entityType = "outreach.lead",
  onOpenJob,
}: ImportHistoryPanelProps) {
  const { tenant } = useWorkspace();
  const [files, setFiles] = useState<AnalyzedFile[]>([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await listImportJobs(tenant.id, entityType, 25, 0);
      const entries = await Promise.all(
        res.jobs.map(async (job) => {
          try {
            const listed = await listImportFiles(tenant.id, job.id);
            const names = listed.files
              .map((file) => file.original_filename.trim())
              .filter(Boolean);
            if (names.length > 0) {
              return names.map((name) => ({ jobId: job.id, name }));
            }
          } catch {
            /* fall through to source name */
          }
          const fallback = job.source_name.trim();
          return fallback ? [{ jobId: job.id, name: fallback }] : [];
        }),
      );
      const seen = new Set<string>();
      const unique: AnalyzedFile[] = [];
      for (const entry of entries.flat()) {
        const key = entry.name.toLowerCase();
        if (seen.has(key)) continue;
        seen.add(key);
        unique.push(entry);
      }
      setFiles(unique);
    } catch {
      setFiles([]);
    } finally {
      setLoading(false);
    }
  }, [entityType, tenant.id]);

  useEffect(() => {
    void load();
  }, [load]);

  if (loading || files.length === 0) return null;

  return (
    <section className="rp-imp imp-history" aria-labelledby="universal-imports-title">
      <div className="rp-imp-card-head">
        <h3 id="universal-imports-title">Analyzed files</h3>
      </div>
      <ul className="imp-history-list">
        {files.map((file, index) => (
          <li key={`${file.jobId}:${index}:${file.name}`}>
            <button
              type="button"
              className="imp-history-file"
              onClick={() => onOpenJob(file.jobId)}
            >
              {file.name}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
