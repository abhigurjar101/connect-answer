/** [STEP 2 - MAPPING] Column-to-field mapping and custom-field proposals. */
import { AlertTriangle, ChevronDown, ChevronRight } from "lucide-react";
import { useState } from "react";

import type {
  CustomFieldProposalShape,
  FieldDefinitionModel,
  MappingColumnShape,
} from "./api";
import { CUSTOM_DATA_TYPES, detectionLabel } from "./importFormatters";

interface ImportMappingStepProps {
  busy: boolean;
  canManage: boolean;
  mappedColumns: MappingColumnShape[];
  availableFields: FieldDefinitionModel[];
  columnTargets: Record<string, string>;
  proposals: CustomFieldProposalShape[];
  allowBlankOverwrite: boolean;
  mappingDirty: boolean;
  forceExpanded?: boolean;
  onColumnTargetChange: (sourceHeader: string, targetField: string) => void;
  onUpdateProposal: (index: number, patch: Partial<CustomFieldProposalShape>) => void;
  onAllowBlankOverwriteChange: (value: boolean) => void;
  onApplyMapping: () => void;
}

export function ImportMappingStep({
  busy,
  canManage,
  mappedColumns,
  availableFields,
  columnTargets,
  proposals,
  allowBlankOverwrite,
  mappingDirty,
  forceExpanded = false,
  onColumnTargetChange,
  onUpdateProposal,
  onAllowBlankOverwriteChange,
  onApplyMapping,
}: ImportMappingStepProps) {
  const needsAttention =
    forceExpanded ||
    proposals.length > 0 ||
    mappedColumns.some((c) => !columnTargets[c.source_header] || (c.confidence ?? 0) < 0.8);
  const [expandedState, setExpandedState] = useState(needsAttention);
  const expanded = forceExpanded || expandedState;

  const stdFields = availableFields.filter((f) => !f.is_custom);
  const existingCustomFields = availableFields.filter((f) => f.is_custom);
  const mappedCount = mappedColumns.filter((c) => Boolean(columnTargets[c.source_header])).length;

  return (
    <div style={{ display: "grid", gap: "12px" }}>
      <section className="rp-imp-card" aria-label="Column mapping">
        <div className="rp-imp-card-head">
          <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
            {forceExpanded ? (
              <span style={{ fontWeight: 600 }}>Column Mapping</span>
            ) : (
              <button
                type="button"
                className="rp-imp-link"
                aria-expanded={expanded}
                onClick={() => setExpandedState((prev) => !prev)}
                style={{ display: "inline-flex", alignItems: "center", gap: "4px" }}
              >
                {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                <span>Column Mapping</span>
              </button>
            )}
            <span className="rp-imp-badge" data-tone={mappedCount === mappedColumns.length ? "good" : "accent"}>
              {mappedCount} / {mappedColumns.length} mapped
            </span>
          </div>
          <div className="rp-imp-actions">
            {mappingDirty ? (
              <button
                type="button"
                className="rp-imp-btn-secondary"
                disabled={busy}
                onClick={onApplyMapping}
              >
                Apply mapping changes
              </button>
            ) : null}
            {!forceExpanded ? (
              <button
                type="button"
                className="rp-imp-link"
                onClick={() => setExpandedState((prev) => !prev)}
              >
                {expanded ? "Collapse" : "Edit mapping"}
              </button>
            ) : null}
          </div>
        </div>

        {expanded ? (
          <div className="rp-imp-card-body">
            <div className="rp-imp-table-wrap">
              <table className="rp-imp-table">
                <thead>
                  <tr>
                    <th scope="col">Source column</th>
                    <th scope="col">Match &amp; confidence</th>
                    <th scope="col">Target field</th>
                  </tr>
                </thead>
                <tbody>
                  {mappedColumns.map((col) => {
                    const confPct = Math.round((col.confidence ?? 0) * 100);
                    const tone = confPct >= 90 ? "good" : confPct >= 70 ? "accent" : "warn";
                    return (
                      <tr key={`${col.column_index}-${col.source_header}`}>
                        <td>
                          <strong>{col.source_header}</strong>
                          {col.reason ? (
                            <div className="rp-imp-muted" style={{ marginTop: "2px" }}>
                              {col.reason}
                            </div>
                          ) : null}
                        </td>
                        <td>
                          <span className="rp-imp-badge" data-tone={tone}>
                            {detectionLabel(col.method)} ({confPct}%)
                          </span>
                        </td>
                        <td>
                          <select
                            aria-label={`Map ${col.source_header}`}
                            className="rp-imp-select"
                            value={columnTargets[col.source_header] ?? ""}
                            onChange={(e) => onColumnTargetChange(col.source_header, e.target.value)}
                          >
                            <option value="">Ignore column</option>
                            {stdFields.length > 0 ? (
                              <optgroup label="Standard Fields">
                                {stdFields.map((f) => (
                                  <option key={f.key} value={f.key}>
                                    {f.label} ({f.key})
                                  </option>
                                ))}
                              </optgroup>
                            ) : null}
                            {existingCustomFields.length > 0 ? (
                              <optgroup label="Existing Custom Fields">
                                {existingCustomFields.map((f) => (
                                  <option key={f.key} value={f.key}>
                                    {f.label} (custom)
                                  </option>
                                ))}
                              </optgroup>
                            ) : null}
                            {proposals.some((p) => p.approved && !p.remap_to) ? (
                              <optgroup label="Proposed New Custom Fields">
                                {proposals
                                  .filter((p) => p.approved && !p.remap_to)
                                  .map((p) => (
                                    <option key={p.field_key} value={`custom.${p.field_key}`}>
                                      Custom: {p.display_label}
                                    </option>
                                  ))}
                              </optgroup>
                            ) : null}
                          </select>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <label className="rp-imp-checkbox">
              <input
                type="checkbox"
                checked={allowBlankOverwrite}
                onChange={(e) => onAllowBlankOverwriteChange(e.target.checked)}
              />
              <span>Allow blank source cells to clear existing values</span>
            </label>
          </div>
        ) : null}
      </section>

      {proposals.length > 0 ? (
        <section className="rp-imp-card" aria-labelledby="rp-custom-proposals-heading">
          <div className="rp-imp-card-head">
            <h3 id="rp-custom-proposals-heading">Proposed New Custom Fields</h3>
            <span className="rp-imp-muted">
              {proposals.filter((p) => p.approved && !p.remap_to).length} selected to create
            </span>
          </div>
          <div className="rp-imp-card-body">
            {!canManage ? (
              <div className="rp-imp-banner" data-tone="warn">
                <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                  <AlertTriangle size={15} />
                  <span>
                    Creating new tenant custom fields requires administrator permission. You can
                    uncheck these or remap them to existing fields below.
                  </span>
                </div>
              </div>
            ) : null}

            <div style={{ display: "grid", gap: "8px" }}>
              {proposals.map((prop, idx) => (
                <div key={prop.field_key} className="rp-imp-proposal-row">
                  <label className="rp-imp-checkbox">
                    <input
                      type="checkbox"
                      checked={prop.approved}
                      onChange={(e) => onUpdateProposal(idx, { approved: e.target.checked })}
                    />
                    <span>Create field</span>
                  </label>

                  <div>
                    <input
                      className="rp-imp-input"
                      aria-label={`Label for ${prop.source_header}`}
                      value={prop.display_label}
                      onChange={(e) => onUpdateProposal(idx, { display_label: e.target.value })}
                    />
                    {prop.sample_values?.length > 0 ? (
                      <div className="rp-imp-muted" style={{ marginTop: "3px" }}>
                        Samples: {prop.sample_values.slice(0, 3).join(", ")}
                      </div>
                    ) : null}
                  </div>

                  <select
                    aria-label={`Type for ${prop.source_header}`}
                    className="rp-imp-select"
                    value={prop.data_type}
                    onChange={(e) => onUpdateProposal(idx, { data_type: e.target.value })}
                  >
                    {CUSTOM_DATA_TYPES.map((dt) => (
                      <option key={dt} value={dt}>
                        {dt}
                      </option>
                    ))}
                  </select>

                  <select
                    aria-label={`Remap ${prop.source_header} to existing field`}
                    className="rp-imp-select"
                    value={prop.remap_to ?? ""}
                    onChange={(e) => {
                      const target = e.target.value;
                      onUpdateProposal(idx, {
                        remap_to: target,
                        approved: target ? false : prop.approved,
                      });
                      if (target) onColumnTargetChange(prop.source_header, target);
                    }}
                  >
                    <option value="">Create as new field</option>
                    {availableFields.map((f) => (
                      <option key={f.key} value={f.key}>
                        Remap &rarr; {f.label}
                      </option>
                    ))}
                  </select>
                </div>
              ))}
            </div>
          </div>
        </section>
      ) : null}
    </div>
  );
}
