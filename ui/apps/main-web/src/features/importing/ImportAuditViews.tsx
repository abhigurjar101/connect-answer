import { ChevronDown, ChevronRight, FileCheck2, ShieldAlert } from "lucide-react";
import { Fragment, useState } from "react";

import type { ImportChangeModel, ImportFileModel, MappingProfileModel } from "./api";
import { fileExtensionTag, formatBytes } from "./importFormatters";

export function ImportFilesTab({
  files,
  loading,
}: {
  files: ImportFileModel[];
  loading: boolean;
}) {
  if (loading) return <p className="rp-imp-muted">Loading uploaded file metadata...</p>;
  if (files.length === 0) {
    return (
      <div className="rp-imp-banner" data-tone="neutral">
        No uploaded files recorded yet for this job.
      </div>
    );
  }
  return (
    <div className="rp-imp-table-wrap">
      <table className="rp-imp-table">
        <thead>
          <tr>
            <th scope="col">Filename</th>
            <th scope="col">Format / Encoding</th>
            <th scope="col">Size &amp; SHA-256</th>
            <th scope="col">Security Scan</th>
            <th scope="col">Sheets / Tables</th>
          </tr>
        </thead>
        <tbody>
          {files.map((file) => (
            <tr key={file.id}>
              <td>
                <strong>{file.original_filename}</strong>
                <div className="rp-imp-muted">{file.mime_type || "application/octet-stream"}</div>
              </td>
              <td>
                <span className="rp-imp-format-tag">{fileExtensionTag(file.original_filename)}</span>{" "}
                <span className="rp-imp-muted">{file.detected_encoding || "utf-8"}</span>
              </td>
              <td>
                <div>{formatBytes(file.size_bytes)}</div>
                <code className="rp-imp-mono-id">{file.file_sha256.slice(0, 12)}</code>
              </td>
              <td>
                <span
                  className="rp-imp-badge"
                  data-tone={file.av_scan_status === "clean" ? "good" : "warn"}
                >
                  {file.av_scan_status === "clean" ? (
                    <FileCheck2 size={12} />
                  ) : (
                    <ShieldAlert size={12} />
                  )}
                  {file.av_scan_status || "scanned"}
                </span>
              </td>
              <td>
                {file.sheet_metadata.length > 0 ? (
                  file.sheet_metadata.map((sh) => (
                    <div key={sh.name}>
                      <strong>{sh.name}</strong> ({sh.row_count} rows · {sh.headers.length} cols)
                    </div>
                  ))
                ) : (
                  <span className="rp-imp-muted">Primary table</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ImportChangesTab({
  changes,
  loading,
}: {
  changes: ImportChangeModel[];
  loading: boolean;
}) {
  const [expandedId, setExpandedId] = useState<string | null>(null);

  if (loading) return <p className="rp-imp-muted">Loading change audit ledger...</p>;
  if (changes.length === 0) {
    return (
      <div className="rp-imp-banner" data-tone="neutral">
        No record-level mutations have been committed yet. Complete Step 6 to populate the audit
        ledger.
      </div>
    );
  }

  return (
    <div className="rp-imp-table-wrap">
      <table className="rp-imp-table">
        <thead>
          <tr>
            <th scope="col">Record ID</th>
            <th scope="col">Operation</th>
            <th scope="col">Changed Fields</th>
            <th scope="col">Rollback State</th>
            <th scope="col">Snapshot</th>
          </tr>
        </thead>
        <tbody>
          {changes.map((chg) => {
            const isOpen = expandedId === chg.id;
            const rbTone =
              chg.rollback_status === "reverted"
                ? "warn"
                : chg.rollback_status === "skipped_conflict"
                  ? "bad"
                  : "good";
            return (
              <Fragment key={chg.id}>
                <tr>
                  <td>
                    <code className="rp-imp-mono-id">{chg.record_id}</code>
                  </td>
                  <td>
                    <span
                      className="rp-imp-badge"
                      data-tone={chg.operation === "create" ? "good" : "accent"}
                    >
                      {chg.operation}
                    </span>
                  </td>
                  <td>
                    {chg.changed_fields.length > 0
                      ? chg.changed_fields.join(", ")
                      : "Full record snapshot"}
                  </td>
                  <td>
                    <span className="rp-imp-badge" data-tone={rbTone}>
                      {chg.rollback_status.replace(/_/g, " ")}
                    </span>
                    {chg.rollback_note ? (
                      <div className="rp-imp-muted" style={{ marginTop: "2px" }}>
                        {chg.rollback_note}
                      </div>
                    ) : null}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="rp-imp-link"
                      onClick={() => setExpandedId(isOpen ? null : chg.id)}
                    >
                      {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />} Diff
                    </button>
                  </td>
                </tr>
                {isOpen ? (
                  <tr className="rp-imp-subrow">
                    <td colSpan={5}>
                      <div className="rp-imp-diff-grid">
                        <div className="rp-imp-diff-box">
                          <h4 className="rp-imp-diff-title">Before Snapshot</h4>
                          <dl className="rp-imp-kv">
                            {Object.entries(chg.before_snapshot ?? {}).length === 0 ? (
                              <span className="rp-imp-muted">New record (no prior state)</span>
                            ) : (
                              Object.entries(chg.before_snapshot ?? {}).map(([k, v]) => (
                                <div key={k}>
                                  <dt>{k}</dt>
                                  <dd>{String(v ?? "")}</dd>
                                </div>
                              ))
                            )}
                          </dl>
                        </div>
                        <div className="rp-imp-diff-box">
                          <h4 className="rp-imp-diff-title">After Snapshot</h4>
                          <dl className="rp-imp-kv">
                            {Object.entries(chg.after_snapshot ?? {}).map(([k, v]) => (
                              <div key={k}>
                                <dt>{k}</dt>
                                <dd>{String(v ?? "")}</dd>
                              </div>
                            ))}
                          </dl>
                        </div>
                      </div>
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function ImportProfilesTab({
  profiles,
  loading,
}: {
  profiles: MappingProfileModel[];
  loading: boolean;
}) {
  if (loading) return <p className="rp-imp-muted">Loading saved mapping templates...</p>;
  if (profiles.length === 0) {
    return (
      <div className="rp-imp-banner" data-tone="neutral">
        No saved mapping templates yet. Confirming an import automatically remembers header
        mappings for future uploads with matching columns.
      </div>
    );
  }
  return (
    <div className="rp-imp-table-wrap">
      <table className="rp-imp-table">
        <thead>
          <tr>
            <th scope="col">Template Name</th>
            <th scope="col">Entity Type</th>
            <th scope="col">Matched Headers</th>
            <th scope="col">Runs</th>
            <th scope="col">Last Used</th>
          </tr>
        </thead>
        <tbody>
          {profiles.map((prof) => (
            <tr key={prof.id}>
              <td>
                <strong>{prof.name || "Standard Template"}</strong>
                <div className="rp-imp-muted">Signature: {prof.header_signature.slice(0, 12)}</div>
              </td>
              <td>
                <code className="rp-imp-mono-id">{prof.entity_type}</code>
              </td>
              <td>{prof.headers.slice(0, 5).join(", ")}</td>
              <td>{prof.usage_count}</td>
              <td>{prof.last_used_at ? new Date(prof.last_used_at).toLocaleDateString() : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
