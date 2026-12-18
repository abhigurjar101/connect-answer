import { useState } from "react";

import type { ImportRowModel, UpdateRowBody } from "./api";
import { CLASS_META } from "./importFormatters";

const FILTER_OPTIONS: { key: string; label: string }[] = [
  { key: "", label: "All rows" },
  { key: "new", label: "New" },
  { key: "enrich", label: "Enrich missing" },
  { key: "update", label: "Update existing" },
  { key: "potential_conflict", label: "Needs decision" },
  { key: "duplicate", label: "Duplicates" },
  { key: "stopped", label: "Protected / Stopped" },
  { key: "invalid", label: "Invalid" },
  { key: "skipped", label: "Skipped" },
];

interface ImportPreviewGridProps {
  rows: ImportRowModel[];
  total: number;
  offset: number;
  pageSize: number;
  activeFilter: string;
  uncertainOnly: boolean;
  summaryCounts: Record<string, number>;
  busy: boolean;
  onFilterChange: (classification: string, uncertainOnly: boolean, offset?: number) => void;
  onUpdateRow: (rowId: string, body: UpdateRowBody) => Promise<void>;
}

export function ImportPreviewGrid({
  rows,
  total,
  offset,
  pageSize,
  activeFilter,
  uncertainOnly,
  summaryCounts,
  busy,
  onFilterChange,
  onUpdateRow,
}: ImportPreviewGridProps) {
  const [editingRowId, setEditingRowId] = useState<string | null>(null);
  const [draftEdits, setDraftEdits] = useState<Record<string, string>>({});
  const editing = editingRowId !== null && rows.some(
    (row) => row.id === editingRowId && row.classification !== "stopped",
  );
  const navigationDisabled = busy || editing;

  const startEdit = (row: ImportRowModel) => {
    setEditingRowId(row.id);
    setDraftEdits({ ...row.normalized_payload });
  };

  const saveEdit = async (rowId: string) => {
    await onUpdateRow(rowId, { field_edits: draftEdits });
    setEditingRowId(null);
  };

  return (
    <div style={{ display: "grid", gap: "12px" }}>
      <div className="rp-imp-filter-bar" role="tablist" aria-label="Filter staged rows">
        {FILTER_OPTIONS.filter(
          (opt) => !opt.key || (summaryCounts[opt.key] ?? 0) > 0 || activeFilter === opt.key,
        ).map((opt) => {
          const count = opt.key ? (summaryCounts[opt.key] ?? 0) : (summaryCounts.total ?? total);
          const active = !uncertainOnly && activeFilter === opt.key;
          return (
            <button
              key={opt.key || "all"}
              type="button"
              role="tab"
              aria-selected={active}
              disabled={navigationDisabled}
              className="rp-imp-pill"
              onClick={() => onFilterChange(opt.key, false)}
            >
              {opt.label} ({count})
            </button>
          );
        })}
        {(summaryCounts.uncertain_ocr ?? 0) > 0 || uncertainOnly ? (
          <button
            type="button"
            role="tab"
            aria-selected={uncertainOnly}
            disabled={navigationDisabled}
            className="rp-imp-pill"
            onClick={() => onFilterChange(activeFilter, !uncertainOnly)}
          >
            Low-confidence OCR ({summaryCounts.uncertain_ocr ?? 0})
          </button>
        ) : null}
      </div>

      {total > pageSize ? (
        <nav className="rp-imp-actions" aria-label="Staged record pages">
          <button
            type="button"
            className="rp-imp-btn-secondary"
            disabled={navigationDisabled || offset === 0}
            onClick={() => onFilterChange(activeFilter, uncertainOnly, offset - pageSize)}
          >
            Previous page
          </button>
          <span className="rp-imp-muted" aria-live="polite">
            Rows {offset + 1}–{offset + rows.length} of {total}
          </span>
          <button
            type="button"
            className="rp-imp-btn-secondary"
            disabled={navigationDisabled || offset + pageSize >= total}
            onClick={() => onFilterChange(activeFilter, uncertainOnly, offset + pageSize)}
          >
            Next page
          </button>
        </nav>
      ) : null}

      {rows.length === 0 ? (
        <div className="rp-imp-banner" data-tone="neutral">
          No rows match the selected filter.
        </div>
      ) : (
        <div className="rp-imp-table-wrap">
          <table className="rp-imp-table">
            <thead>
              <tr>
                <th scope="col">Row</th>
                <th scope="col">Status</th>
                <th scope="col">Normalized details</th>
                <th scope="col">Match / Warnings</th>
                <th scope="col">Action</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const isEditing = editing && editingRowId === row.id;
                const isProtected = row.classification === "stopped";
                const meta = CLASS_META[row.classification] ?? {
                  label: row.classification,
                  tone: "quiet" as const,
                };
                const entries = Object.entries(row.normalized_payload).filter(
                  ([key, val]) => key !== "full_name" && val !== "",
                );
                return (
                  <tr key={row.id}>
                    <td>
                      <strong>#{row.row_index}</strong>
                      {row.sheet_name ? <div className="rp-imp-muted">{row.sheet_name}</div> : null}
                    </td>
                    <td>
                      <span className="rp-imp-badge" data-tone={meta.tone}>
                        {meta.label}
                      </span>
                      {row.apply_status !== "pending" ? (
                        <div className="rp-imp-muted" style={{ marginTop: "3px" }}>
                          Apply: {row.apply_status}
                        </div>
                      ) : null}
                    </td>
                    <td>
                      {isEditing ? (
                        <div className="rp-imp-inline-editor">
                          {Array.from(
                            new Set([
                              "email",
                              "first_name",
                              "last_name",
                              "company",
                              "phone",
                              "title",
                              "city",
                              ...Object.keys(row.normalized_payload),
                            ]),
                          ).map((fieldKey) => (
                              <div key={fieldKey} className="rp-imp-field">
                                <label htmlFor={`edit-${row.id}-${fieldKey}`}>
                                  {fieldKey.replace(/^custom\./, "").replace(/_/g, " ")}
                                </label>
                                <input
                                  id={`edit-${row.id}-${fieldKey}`}
                                  className="rp-imp-input"
                                  value={draftEdits[fieldKey] ?? ""}
                                  onChange={(e) =>
                                    setDraftEdits((prev) => ({
                                      ...prev,
                                      [fieldKey]: e.target.value,
                                    }))
                                  }
                                />
                              </div>
                            ))}
                          <div className="rp-imp-actions" style={{ gridColumn: "1 / -1" }}>
                            <button
                              type="button"
                              className="rp-imp-btn-primary"
                              disabled={busy}
                              onClick={() => void saveEdit(row.id)}
                            >
                              Save row
                            </button>
                            <button
                              type="button"
                              className="rp-imp-link"
                              onClick={() => setEditingRowId(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        </div>
                      ) : (
                        <dl className="rp-imp-kv">
                          {entries.slice(0, 6).map(([k, v]) => (
                            <div key={k}>
                              <dt>{k.replace(/^custom\./, "").replace(/_/g, " ")}</dt>
                              <dd>{v}</dd>
                            </div>
                          ))}
                        </dl>
                      )}
                    </td>
                    <td>
                      {row.match_method ? (
                        <div className="rp-imp-muted">
                          Matched ({row.match_method}
                          {row.match_confidence != null
                            ? `, ${Math.round(row.match_confidence * 100)}%`
                            : ""}
                          )
                        </div>
                      ) : null}
                      {row.validation_errors.map((err, idx) => (
                        <div key={`${err.field}-${idx}`} className="rp-imp-err-text">
                          {err.field}: {err.message}
                        </div>
                      ))}
                      {row.extraction_uncertainties.map((unc, idx) => (
                        <div key={`${unc.field}-${idx}`} className="rp-imp-warn-text">
                          OCR check ({Math.round(unc.confidence * 100)}%, p.{unc.page}):{" "}
                          {unc.field} {unc.quote ? `“${unc.quote}”` : ""}
                        </div>
                      ))}
                      {row.apply_error ? <div className="rp-imp-err-text">{row.apply_error}</div> : null}
                    </td>
                    <td>
                      {isProtected ? (
                        <span className="rp-imp-muted">Protected opt-out / stopped</span>
                      ) : (
                        <div className="rp-imp-actions">
                          {!isEditing ? (
                            <button
                              type="button"
                              className="rp-imp-link"
                              disabled={navigationDisabled}
                              onClick={() => startEdit(row)}
                            >
                              Edit
                            </button>
                          ) : null}
                          <select
                            aria-label={`Resolution for row ${row.row_index}`}
                            className="rp-imp-select"
                            disabled={navigationDisabled}
                            value={row.user_resolution.action}
                            onChange={(e) =>
                              void onUpdateRow(row.id, {
                                resolution_action: e.target.value,
                              })
                            }
                          >
                            <option value="">Default rule</option>
                            <option value="skip">Skip row</option>
                            {row.matched_record_id ? (
                              <option value="merge">Merge / update existing</option>
                            ) : null}
                            <option value="create_new">Create as new record</option>
                          </select>
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
