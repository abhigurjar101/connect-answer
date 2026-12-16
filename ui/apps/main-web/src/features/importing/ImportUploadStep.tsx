import { FileSpreadsheet, ShieldCheck, Trash2, Upload } from "lucide-react";
import { useState, type DragEvent } from "react";

import type { Group } from "../sam/api";
import { SUPPORTED_IMPORT_ACCEPT, type MappingProfileModel } from "./api";
import { fileExtensionTag, formatBytes } from "./importFormatters";

interface ImportUploadStepProps {
  analyzing: boolean;
  entityType: string;
  busy: boolean;
  files: File[];
  sourceName: string;
  conflictPolicy: string;
  selectedGroupId: string;
  newGroupName: string;
  groups: Group[];
  profiles: MappingProfileModel[];
  onFilesChange: (nextFiles: File[]) => void;
  onSourceNameChange: (value: string) => void;
  onConflictPolicyChange: (value: string) => void;
  onGroupIdChange: (value: string) => void;
  onNewGroupNameChange: (value: string) => void;
  onUploadAndAnalyze: () => void;
}

const POLICY_HELP: Record<string, string> = {
  enrich_missing: "Only fills blank fields on existing records; existing values stay intact.",
  skip: "Skips incoming rows that match an existing email or phone record.",
  update_existing: "Overwrites matching fields (opt-out statuses always remain locked).",
  manual_review: "Holds duplicate matches for review before importing.",
};

function mergeFiles(existing: File[], incoming: File[]): File[] {
  const seen = new Set(existing.map((f) => `${f.name}:${f.size}`));
  const next = [...existing];
  for (const file of incoming) {
    const key = `${file.name}:${file.size}`;
    if (!seen.has(key)) {
      seen.add(key);
      next.push(file);
    }
  }
  return next;
}

export function ImportUploadStep({
  analyzing,
  entityType,
  busy,
  files,
  sourceName,
  conflictPolicy,
  selectedGroupId,
  newGroupName,
  groups,
  profiles,
  onFilesChange,
  onSourceNameChange,
  onConflictPolicyChange,
  onGroupIdChange,
  onNewGroupNameChange,
  onUploadAndAnalyze,
}: ImportUploadStepProps) {
  const [dragging, setDragging] = useState(false);

  const handleDragOver = (e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    e.stopPropagation();
    if (!dragging) setDragging(true);
  };

  const handleDragLeave = (e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setDragging(false);
  };

  const handleDrop = (e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setDragging(false);
    const dropped = Array.from(e.dataTransfer.files ?? []);
    if (dropped.length > 0) {
      onFilesChange(mergeFiles(files, dropped));
    }
  };

  if (analyzing) {
    return (
      <section className="rp-imp-card" aria-live="polite">
        <div className="rp-imp-card-head">
          <h3>Scanning &amp; Parsing Documents</h3>
          <span className="rp-imp-badge" data-tone="accent">
            Processing
          </span>
        </div>
        <div className="rp-imp-card-body">
          <p className="rp-imp-muted" style={{ margin: 0 }}>
            Checking {files.length} {files.length === 1 ? "file" : "files"}, detecting columns, and
            matching against existing records...
          </p>
        </div>
      </section>
    );
  }

  return (
    <section className="rp-imp-card" aria-label="Upload documents">
      <div className="rp-imp-card-head">
        <h3>1. Select Document</h3>
        {profiles.length > 0 ? (
          <span className="rp-imp-badge" data-tone="good">
            {profiles.length} saved template{profiles.length === 1 ? "" : "s"}
          </span>
        ) : (
          <span className="rp-imp-muted">Up to 50 MB per file</span>
        )}
      </div>

      <div className="rp-imp-card-body">
        <label
          className="rp-imp-dropzone"
          data-has-files={files.length > 0 ? "true" : "false"}
          data-dragging={dragging ? "true" : "false"}
          onDragEnter={handleDragOver}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
        >
          <Upload size={20} strokeWidth={1.75} color="#004891" />
          <strong>{dragging ? "Drop files to add them" : "Select or drop files"}</strong>
          <span className="rp-imp-muted">
            CSV, Excel, ODS, JSON, XML, vCard, Word, PDF, Images, or ZIP
          </span>
          <input
            type="file"
            multiple
            accept={SUPPORTED_IMPORT_ACCEPT}
            aria-label="Choose import files"
            onChange={(e) => {
              const chosen = Array.from(e.target.files ?? []);
              if (chosen.length > 0) onFilesChange(mergeFiles(files, chosen));
              e.target.value = "";
            }}
          />
        </label>

        {files.length > 0 ? (
          <div className="rp-imp-table-wrap">
            <table className="rp-imp-table">
              <thead>
                <tr>
                  <th scope="col">Queued File</th>
                  <th scope="col">Type</th>
                  <th scope="col">Size</th>
                  <th scope="col">
                    <span className="visually-hidden">Remove</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {files.map((file, idx) => (
                  <tr key={`${file.name}-${file.size}-${idx}`}>
                    <td>
                      <span style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}>
                        <FileSpreadsheet size={14} color="#004891" />
                        <strong>{file.name}</strong>
                      </span>
                    </td>
                    <td>
                      <span className="rp-imp-format-tag">{fileExtensionTag(file.name)}</span>
                    </td>
                    <td>{formatBytes(file.size)}</td>
                    <td style={{ textAlign: "right" }}>
                      <button
                        type="button"
                        className="rp-imp-link"
                        aria-label={`Remove ${file.name}`}
                        onClick={() => onFilesChange(files.filter((_, i) => i !== idx))}
                      >
                        <Trash2 size={14} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}

        <div className="rp-imp-split">
          <div className="rp-imp-field">
            <label htmlFor="imp-source">Source / list name (optional)</label>
            <input
              id="imp-source"
              className="rp-imp-input"
              value={sourceName}
              maxLength={120}
              placeholder="e.g. Clinic Referral List Q4"
              onChange={(e) => onSourceNameChange(e.target.value)}
            />
          </div>

          <div className="rp-imp-field">
            <label htmlFor="imp-policy">Duplicate handling</label>
            <select
              id="imp-policy"
              className="rp-imp-select"
              value={conflictPolicy}
              onChange={(e) => onConflictPolicyChange(e.target.value)}
            >
              <option value="enrich_missing">Enrich missing fields only (Recommended)</option>
              <option value="skip">Skip existing matches</option>
              <option value="update_existing">Update existing with incoming values</option>
              <option value="manual_review">Hold conflicts for manual review</option>
            </select>
            <span className="rp-imp-muted">{POLICY_HELP[conflictPolicy] ?? ""}</span>
          </div>
        </div>

        {entityType === "outreach.lead" ? (
          <div className="rp-imp-split">
            <div className="rp-imp-field">
              <label htmlFor="imp-group">Assign to group (optional)</label>
              <select
                id="imp-group"
                className="rp-imp-select"
                value={selectedGroupId}
                onChange={(e) => onGroupIdChange(e.target.value)}
              >
                <option value="">No group</option>
                {groups.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.name}
                  </option>
                ))}
              </select>
            </div>
            {!selectedGroupId ? (
              <div className="rp-imp-field">
                <label htmlFor="imp-new-group">Or create new group (optional)</label>
                <input
                  id="imp-new-group"
                  className="rp-imp-input"
                  aria-label="Or new group name"
                  placeholder="New group name..."
                  value={newGroupName}
                  onChange={(e) => onNewGroupNameChange(e.target.value)}
                />
              </div>
            ) : null}
          </div>
        ) : null}

        <div
          className="rp-imp-actions"
          style={{ justifyContent: "space-between", paddingTop: "4px" }}
        >
          <span
            className="rp-imp-muted"
            style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}
          >
            <ShieldCheck size={14} color="#059669" />
            Protected opt-out / stopped records stay locked.
          </span>
          <button
            type="button"
            className="rp-imp-btn-primary"
            disabled={busy || files.length === 0}
            onClick={onUploadAndAnalyze}
          >
            Upload &amp; Analyze
          </button>
        </div>
      </div>
    </section>
  );
}
