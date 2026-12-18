/** [STEP 1 - UPLOAD] File dropzone, image preview, options, Summarize only, and Upload & Analyze. */
import { FileSpreadsheet, Trash2, Upload } from "lucide-react";
import { useEffect, useState, type DragEvent } from "react";

import type { Group } from "../sam/api";
import { SUPPORTED_IMPORT_ACCEPT, type MappingProfileModel } from "./api";
import { fileExtensionTag, formatBytes } from "./importFormatters";

const IMAGE_PREVIEW_EXTS = new Set(["png", "jpg", "jpeg", "webp", "gif", "bmp"]);

function fileExt(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? name.slice(dot + 1).toLowerCase() : "";
}

function isPreviewableImage(file: File | undefined): boolean {
  if (!file) return false;
  const ext = fileExt(file.name);
  return (
    IMAGE_PREVIEW_EXTS.has(ext) ||
    (file.type.startsWith("image/") && ext !== "tif" && ext !== "tiff")
  );
}

function CurrentFilePreview({ file }: { file: File }) {
  const isImage = isPreviewableImage(file);
  const [blobUrl, setBlobUrl] = useState("");
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
    if (!isImage || typeof URL.createObjectURL !== "function") {
      setBlobUrl("");
      return;
    }
    // Create the object URL inside the effect so React StrictMode remounts do not hold a revoked URL.
    const nextUrl = URL.createObjectURL(file);
    setBlobUrl(nextUrl);
    return () => {
      if (typeof URL.revokeObjectURL === "function") {
        URL.revokeObjectURL(nextUrl);
      }
    };
  }, [file, isImage]);

  if (!isImage || !blobUrl || imgFailed) {
    return null;
  }

  return (
    <aside className="imp-file-preview" aria-label={`Preview of ${file.name}`}>
      <img
        src={blobUrl}
        alt={`Preview of ${file.name}`}
        className="imp-file-preview-img"
        onError={() => setImgFailed(true)}
      />
    </aside>
  );
}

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
  onSummarizeOnly: () => void;
}

const POLICY_HELP: Record<string, string> = {
  enrich_missing: "Only fills blank fields on existing records; existing values stay intact.",
  skip: "Skips incoming rows that match an existing email or phone record.",
  update_existing: "Overwrites matching fields (opt-out statuses always remain locked).",
  manual_review: "Holds duplicate matches for review before importing.",
};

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
  profiles: _profiles,
  onFilesChange,
  onSourceNameChange,
  onConflictPolicyChange,
  onGroupIdChange,
  onNewGroupNameChange,
  onUploadAndAnalyze,
  onSummarizeOnly,
}: ImportUploadStepProps) {
  const [dragging, setDragging] = useState(false);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const activeIndex = files.length > 0 ? Math.min(selectedIndex, files.length - 1) : 0;
  const activeFile = files[activeIndex];

  const handleDragOver = (e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    e.stopPropagation();
    if (!busy && !dragging) setDragging(true);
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
    if (busy) return;
    const dropped = Array.from(e.dataTransfer.files ?? []);
    if (dropped.length > 0) {
      const next = [...files, ...dropped];
      setSelectedIndex(next.length - 1);
      onFilesChange(next);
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
          <strong>{dragging ? "Drop" : "Drop files"}</strong>
          <input
            type="file"
            multiple
            disabled={busy}
            accept={SUPPORTED_IMPORT_ACCEPT}
            aria-label="Choose import files"
            onChange={(e) => {
              const chosen = Array.from(e.target.files ?? []);
              if (chosen.length > 0) {
                const next = [...files, ...chosen];
                setSelectedIndex(next.length - 1);
                onFilesChange(next);
              }
              e.target.value = "";
            }}
          />
        </label>

        {files.length > 0 ? (
          <div
            className="imp-upload-loaded"
            data-has-preview={isPreviewableImage(activeFile) ? "true" : "false"}
          >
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
                    <tr
                      key={`${file.name}-${file.size}-${idx}`}
                      data-active={idx === activeIndex ? "true" : "false"}
                    >
                      <td>
                        <button
                          type="button"
                          className="imp-file-select"
                          aria-pressed={idx === activeIndex}
                          onClick={() => setSelectedIndex(idx)}
                        >
                          <FileSpreadsheet size={14} color="#004891" />
                          <strong>{file.name}</strong>
                        </button>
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
                          disabled={busy}
                          onClick={() => {
                            const next = files.filter((_, i) => i !== idx);
                            if (selectedIndex >= next.length) {
                              setSelectedIndex(Math.max(0, next.length - 1));
                            }
                            onFilesChange(next);
                          }}
                        >
                          <Trash2 size={14} />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {activeFile ? (
              <CurrentFilePreview
                key={`${activeFile.name}-${activeFile.size}-${activeFile.lastModified}`}
                file={activeFile}
              />
            ) : null}
          </div>
        ) : null}

        <div className="rp-imp-actions" style={{ justifyContent: "flex-end" }}>
          <button
            type="button"
            className="rp-imp-btn-secondary"
            disabled={busy || files.length === 0}
            title={files.length === 0 ? "Choose a file first" : undefined}
            onClick={onSummarizeOnly}
          >
            Summarize only
          </button>
        </div>

        <details className="imp-options">
          <summary>Options</summary>
        <div className="rp-imp-split">
          <div className="rp-imp-field">
            <label htmlFor="imp-source">Source / list name (optional)</label>
            <input
              id="imp-source"
              className="rp-imp-input"
              value={sourceName}
              maxLength={120}
              placeholder="e.g. Trade Show Q4"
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
        </details>

        <div className="rp-imp-actions" style={{ justifyContent: "flex-end", paddingTop: "4px" }}>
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
