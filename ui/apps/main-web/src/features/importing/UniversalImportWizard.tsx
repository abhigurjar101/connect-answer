import { useToast } from "@connect/ui-web";
import { FileSpreadsheet, Files, History, RotateCcw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { useWorkspace } from "../../app/WorkspaceContext";
import { messageOf } from "../../lib/api";
import type { Group } from "../sam/api";
import { ImportChangesTab, ImportFilesTab, ImportProfilesTab } from "./ImportAuditViews";
import { ImportMappingStep } from "./ImportMappingStep";
import { ImportPreviewGrid } from "./ImportPreviewGrid";
import { ImportUploadStep } from "./ImportUploadStep";
import {
  analyzeImportJob,
  attachImportFile,
  cancelImportJob,
  confirmImportJob,
  createImportJob,
  downloadRejectedCsv,
  getImportJob,
  getTargetFields,
  listImportChanges,
  listImportFiles,
  listImportRows,
  listMappingProfiles,
  retryImportJob,
  rollbackImportJob,
  updateImportMapping,
  updateImportRow,
  type CustomFieldProposalShape,
  type FieldDefinitionModel,
  type ImportChangeModel,
  type ImportFileModel,
  type ImportJobModel,
  type ImportRowModel,
  type MappingColumnShape,
  type MappingProfileModel,
  type RollbackResponse,
  type UpdateRowBody,
} from "./api";
import { JOB_STATUS_TONE, shortJobCode } from "./importFormatters";
import "./importing.css";

type WizardStep = 1 | 2 | 3;
type DetailTab = "summary" | "files" | "changes";

const STEPS: { id: WizardStep; title: string }[] = [
  { id: 1, title: "Upload" },
  { id: 2, title: "Review & Import" },
  { id: 3, title: "Summary" },
];

interface UniversalImportWizardProps {
  entityType?: string;
  initialJobId?: string | null;
  targetScopeId?: string;
  groups?: Group[];
  onClose?: () => void;
  onCompleted?: () => void;
}

export function UniversalImportWizard({
  entityType = "outreach.lead",
  initialJobId = null,
  targetScopeId = "",
  groups = [],
  onClose,
  onCompleted,
}: UniversalImportWizardProps) {
  const { tenant, canManage } = useWorkspace();
  const toast = useToast();

  const [step, setStep] = useState<WizardStep>(1);
  const [analyzing, setAnalyzing] = useState(false);
  const [detailTab, setDetailTab] = useState<DetailTab>("summary");
  const [showTemplates, setShowTemplates] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [sourceName, setSourceName] = useState("");
  const [conflictPolicy, setConflictPolicy] = useState("enrich_missing");
  const [allowBlankOverwrite, setAllowBlankOverwrite] = useState(false);
  const [selectedGroupId, setSelectedGroupId] = useState(targetScopeId);
  const [newGroupName, setNewGroupName] = useState("");

  const [job, setJob] = useState<ImportJobModel | null>(null);
  const [stdFields, setStdFields] = useState<FieldDefinitionModel[]>([]);
  const [customFields, setCustomFields] = useState<FieldDefinitionModel[]>([]);
  const [rows, setRows] = useState<ImportRowModel[]>([]);
  const [rowsTotal, setRowsTotal] = useState(0);
  const [rowFilter, setRowFilter] = useState("");
  const [uncertainOnly, setUncertainOnly] = useState(false);

  const [columnTargets, setColumnTargets] = useState<Record<string, string>>({});
  const [proposals, setProposals] = useState<CustomFieldProposalShape[]>([]);
  const [mappingDirty, setMappingDirty] = useState(false);
  const [rollbackPreview, setRollbackPreview] = useState<RollbackResponse | null>(null);

  const [profiles, setProfiles] = useState<MappingProfileModel[]>([]);
  const [profilesLoading, setProfilesLoading] = useState(false);
  const [jobFiles, setJobFiles] = useState<ImportFileModel[]>([]);
  const [jobFilesLoading, setJobFilesLoading] = useState(false);
  const [changes, setChanges] = useState<ImportChangeModel[]>([]);
  const [changesLoading, setChangesLoading] = useState(false);

  const syncJobState = useCallback((loaded: ImportJobModel) => {
    setJob(loaded);
    setConflictPolicy(loaded.conflict_policy);
    setAllowBlankOverwrite(loaded.allow_blank_overwrite);
    const cols = ((loaded.mapping_config?.columns ?? []) as unknown as MappingColumnShape[]) || [];
    const nextTargets: Record<string, string> = {};
    for (const c of cols) {
      if (c.source_header) nextTargets[c.source_header] = c.target_field || "";
    }
    setColumnTargets(nextTargets);
    const props =
      ((loaded.mapping_config?.proposed_custom_fields ?? []) as unknown as CustomFieldProposalShape[]) ||
      [];
    setProposals(props);
    setMappingDirty(false);
  }, []);

  const loadRows = useCallback(
    async (jobId: string, filter = "", onlyUncertain = false) => {
      const page = await listImportRows(tenant.id, jobId, {
        classification: filter,
        uncertain_only: onlyUncertain,
        limit: 100,
      });
      setRows(page.rows);
      setRowsTotal(page.total);
    },
    [tenant.id],
  );

  const loadAuditDetails = useCallback(
    async (tab: DetailTab, targetJobId: string) => {
      if (tab === "files") {
        setJobFilesLoading(true);
        try {
          const res = await listImportFiles(tenant.id, targetJobId);
          setJobFiles(res.files ?? []);
        } catch {
          setJobFiles([]);
        } finally {
          setJobFilesLoading(false);
        }
      } else if (tab === "changes") {
        setChangesLoading(true);
        try {
          const res = await listImportChanges(tenant.id, targetJobId);
          setChanges(res.changes ?? []);
        } catch {
          setChanges([]);
        } finally {
          setChangesLoading(false);
        }
      }
    },
    [tenant.id],
  );

  useEffect(() => {
    getTargetFields(tenant.id, entityType)
      .then((res) => {
        setStdFields(res.standard_fields);
        setCustomFields(res.custom_fields);
      })
      .catch(() => undefined);

    setProfilesLoading(true);
    listMappingProfiles(tenant.id, entityType)
      .then((res) => setProfiles(res.profiles ?? []))
      .catch(() => setProfiles([]))
      .finally(() => setProfilesLoading(false));
  }, [tenant.id, entityType]);

  useEffect(() => {
    if (!initialJobId) return;
    setBusy(true);
    setShowTemplates(false);
    getImportJob(tenant.id, initialJobId)
      .then(async (loaded) => {
        syncJobState(loaded);
        await loadRows(loaded.id);
        if (["completed", "partial_success", "failed", "rolled_back"].includes(loaded.status)) {
          setStep(3);
          setDetailTab("summary");
        } else if (loaded.status === "ready_for_review") {
          setStep(2);
        } else {
          setStep(1);
        }
      })
      .catch((err: unknown) => setError(messageOf(err)))
      .finally(() => setBusy(false));
  }, [initialJobId, loadRows, syncJobState, tenant.id]);

  const resetForNewImport = () => {
    setJob(null);
    setFiles([]);
    setRows([]);
    setRowsTotal(0);
    setSourceName("");
    setRollbackPreview(null);
    setJobFiles([]);
    setChanges([]);
    setError("");
    setRowFilter("");
    setUncertainOnly(false);
    setDetailTab("summary");
    setShowTemplates(false);
    setStep(1);
  };

  const startUploadAndAnalyze = async () => {
    if (files.length === 0) return;
    setError("");
    setBusy(true);
    setAnalyzing(true);
    setShowTemplates(false);
    try {
      const effectiveSource = sourceName.trim() || files[0]?.name || "";
      const created = await createImportJob(tenant.id, {
        entity_type: entityType,
        target_scope_id: selectedGroupId || "",
        origin: "wizard",
        source_name: effectiveSource,
        conflict_policy: conflictPolicy,
        allow_blank_overwrite: allowBlankOverwrite,
        options: newGroupName.trim() ? { new_group: newGroupName.trim() } : {},
      });
      for (const file of files) {
        await attachImportFile(tenant.id, created.id, file);
      }
      const analyzed = await analyzeImportJob(tenant.id, created.id, { run_inline: true });
      syncJobState(analyzed);
      if (analyzed.status === "failed") {
        setError(analyzed.error_message || "File analysis failed.");
        setStep(1);
        return;
      }
      await loadRows(analyzed.id);
      setStep(2);
    } catch (err: unknown) {
      setError(messageOf(err));
      setStep(1);
    } finally {
      setAnalyzing(false);
      setBusy(false);
    }
  };

  const persistMapping = async (): Promise<ImportJobModel | null> => {
    if (!job) return null;
    const updated = await updateImportMapping(tenant.id, job.id, {
      column_targets: columnTargets,
      custom_field_decisions: proposals.map((p) => ({
        field_key: p.field_key,
        display_label: p.display_label,
        data_type: p.data_type,
        approved: p.approved,
        remap_to: p.remap_to ?? "",
      })),
      conflict_policy: conflictPolicy,
      allow_blank_overwrite: allowBlankOverwrite,
      expected_token: job.concurrency_token,
    });
    syncJobState(updated);
    await loadRows(updated.id, rowFilter, uncertainOnly);
    return updated;
  };

  const handleApplyMapping = async () => {
    if (!job) return;
    setError("");
    setBusy(true);
    try {
      await persistMapping();
      toast.success("Column mapping updated.");
    } catch (err: unknown) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };

  const handleFilterChange = async (filter: string, uncertain: boolean) => {
    if (!job) return;
    setRowFilter(filter);
    setUncertainOnly(uncertain);
    setBusy(true);
    try {
      await loadRows(job.id, filter, uncertain);
    } finally {
      setBusy(false);
    }
  };

  const handleUpdateRow = async (rowId: string, body: UpdateRowBody) => {
    if (!job) return;
    setBusy(true);
    try {
      await updateImportRow(tenant.id, job.id, rowId, body);
      const refreshed = await getImportJob(tenant.id, job.id);
      syncJobState(refreshed);
      await loadRows(job.id, rowFilter, uncertainOnly);
    } catch (err: unknown) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };

  const handleConfirm = async () => {
    if (!job) return;
    setBusy(true);
    try {
      let activeJob = job;
      if (mappingDirty) {
        const updated = await persistMapping();
        if (updated) activeJob = updated;
      }
      const committed = await confirmImportJob(tenant.id, activeJob.id, {
        idempotency_key: `ui-${activeJob.id}`,
        expected_token: activeJob.concurrency_token,
        run_inline: true,
      });
      syncJobState(committed);
      await loadRows(committed.id);
      setDetailTab("summary");
      setStep(3);
      toast.success("Import completed. No outbound messages were triggered.");
      onCompleted?.();
    } catch (err: unknown) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };

  const handleRetry = async () => {
    if (!job) return;
    setBusy(true);
    try {
      const retried = await retryImportJob(tenant.id, job.id, { run_inline: true });
      syncJobState(retried);
      await loadRows(retried.id);
      toast.success("Failed rows retried.");
      onCompleted?.();
    } catch (err: unknown) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };

  const handleCancel = async () => {
    if (!job) {
      if (onClose) onClose();
      else resetForNewImport();
      return;
    }
    setBusy(true);
    try {
      await cancelImportJob(tenant.id, job.id);
      toast.success("Import cancelled.");
      if (onClose) onClose();
      else resetForNewImport();
    } catch (err: unknown) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };

  const handleDryRunRollback = async () => {
    if (!job) return;
    setBusy(true);
    try {
      setRollbackPreview(await rollbackImportJob(tenant.id, job.id, { dry_run: true }));
    } catch (err: unknown) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };

  const handleExecuteRollback = async () => {
    if (!job) return;
    setBusy(true);
    try {
      const summary = await rollbackImportJob(tenant.id, job.id, { dry_run: false });
      const refreshed = await getImportJob(tenant.id, job.id);
      syncJobState(refreshed);
      setRollbackPreview(summary);
      toast.success(`Rolled back ${summary.reverted} records (post-import edits preserved).`);
      onCompleted?.();
    } catch (err: unknown) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };

  const openDetailTab = (tab: DetailTab) => {
    setDetailTab(tab);
    if (job && (tab === "files" || tab === "changes")) {
      void loadAuditDetails(tab, job.id);
    }
  };

  const availableFields = [...stdFields, ...customFields];
  const mappedColumns = (job?.mapping_config?.columns ?? []) as unknown as MappingColumnShape[];
  const summary = job?.summary_counts ?? {};
  const statusTone = job ? (JOB_STATUS_TONE[job.status] ?? "accent") : "accent";

  return (
    <section className="rp-imp" aria-label="Universal File Import Wizard">
      <header className="rp-imp-topbar">
        <div className="rp-imp-title-group">
          <div className="rp-imp-emblem" aria-hidden="true">
            <FileSpreadsheet size={18} strokeWidth={2} />
          </div>
          <div>
            <h2>Document &amp; Data Import</h2>
            <p className="rp-imp-subtitle">
              Upload spreadsheets, PDFs, or contacts — review and import safely.
            </p>
          </div>
        </div>
        <div className="rp-imp-topbar-right">
          {job ? (
            <>
              <code className="rp-imp-mono-id">#{shortJobCode(job.id)}</code>
              <span className="rp-imp-badge" data-tone={statusTone}>
                {job.status.replace(/_/g, " ")}
              </span>
            </>
          ) : null}
          {profiles.length > 0 ? (
            <button
              type="button"
              className="rp-imp-btn-secondary"
              aria-pressed={showTemplates}
              onClick={() => setShowTemplates((v) => !v)}
            >
              {showTemplates ? "Back to Import" : `Templates (${profiles.length})`}
            </button>
          ) : null}
          {onClose ? (
            <button type="button" className="rp-imp-btn-secondary" onClick={onClose}>
              Close
            </button>
          ) : null}
        </div>
      </header>

      {showTemplates ? (
        <div className="rp-imp-body">
          <section className="rp-imp-card">
            <div className="rp-imp-card-head">
              <h3>Saved Mapping Templates</h3>
              <button
                type="button"
                className="rp-imp-link"
                onClick={() => setShowTemplates(false)}
              >
                Done
              </button>
            </div>
            <div className="rp-imp-card-body">
              <ImportProfilesTab profiles={profiles} loading={profilesLoading} />
            </div>
          </section>
        </div>
      ) : (
        <>
          <ol className="rp-imp-rail" aria-label="Import workflow progress">
            {STEPS.map((s) => (
              <li
                key={s.id}
                data-state={step === s.id ? "active" : step > s.id ? "done" : "pending"}
              >
                <span className="rp-imp-rail-num">{s.id}</span>
                <span>{s.title}</span>
              </li>
            ))}
          </ol>

          <div className="rp-imp-body">
            {error ? (
              <div className="rp-imp-banner" data-tone="bad" role="alert">
                {error}
              </div>
            ) : null}

            {step === 1 ? (
              <ImportUploadStep
                analyzing={analyzing}
                entityType={entityType}
                busy={busy}
                files={files}
                sourceName={sourceName}
                conflictPolicy={conflictPolicy}
                selectedGroupId={selectedGroupId}
                newGroupName={newGroupName}
                groups={groups}
                profiles={profiles}
                onFilesChange={setFiles}
                onSourceNameChange={setSourceName}
                onConflictPolicyChange={setConflictPolicy}
                onGroupIdChange={setSelectedGroupId}
                onNewGroupNameChange={setNewGroupName}
                onUploadAndAnalyze={() => void startUploadAndAnalyze()}
              />
            ) : null}

            {step === 2 ? (
              <div style={{ display: "grid", gap: "14px" }}>
                <div className="rp-imp-kpis">
                  <div className="rp-imp-kpi" data-tone="good">
                    <div className="rp-imp-kpi-label">New</div>
                    <div className="rp-imp-kpi-value">{summary.new ?? 0}</div>
                  </div>
                  <div className="rp-imp-kpi">
                    <div className="rp-imp-kpi-label">Enrich / Update</div>
                    <div className="rp-imp-kpi-value">
                      {(summary.enrich ?? 0) + (summary.update ?? 0)}
                    </div>
                  </div>
                  <div className="rp-imp-kpi" data-tone="warn">
                    <div className="rp-imp-kpi-label">Needs Decision</div>
                    <div className="rp-imp-kpi-value">{summary.potential_conflict ?? 0}</div>
                  </div>
                  <div className="rp-imp-kpi" data-tone="bad">
                    <div className="rp-imp-kpi-label">Stopped / Invalid</div>
                    <div className="rp-imp-kpi-value">
                      {(summary.stopped ?? 0) + (summary.invalid ?? 0)}
                    </div>
                  </div>
                </div>

                {mappedColumns.length > 0 || proposals.length > 0 ? (
                  <ImportMappingStep
                    busy={busy}
                    canManage={canManage}
                    mappedColumns={mappedColumns}
                    availableFields={availableFields}
                    columnTargets={columnTargets}
                    proposals={proposals}
                    allowBlankOverwrite={allowBlankOverwrite}
                    mappingDirty={mappingDirty}
                    onColumnTargetChange={(header, target) => {
                      setColumnTargets((prev) => ({ ...prev, [header]: target }));
                      setMappingDirty(true);
                    }}
                    onUpdateProposal={(idx, patch) => {
                      setProposals((prev) =>
                        prev.map((item, i) => (i === idx ? { ...item, ...patch } : item)),
                      );
                      setMappingDirty(true);
                    }}
                    onAllowBlankOverwriteChange={(val) => {
                      setAllowBlankOverwrite(val);
                      setMappingDirty(true);
                    }}
                    onApplyMapping={() => void handleApplyMapping()}
                  />
                ) : null}

                <section className="rp-imp-card" aria-label="Staged records">
                  <div className="rp-imp-card-head">
                    <h3>2. Staged Records Preview</h3>
                    <span className="rp-imp-muted">
                      {rowsTotal} {rowsTotal === 1 ? "row" : "rows"} ready · no messages sent on
                      import
                    </span>
                  </div>
                  <div className="rp-imp-card-body">
                    <ImportPreviewGrid
                      rows={rows}
                      total={rowsTotal}
                      activeFilter={rowFilter}
                      uncertainOnly={uncertainOnly}
                      summaryCounts={summary}
                      busy={busy}
                      onFilterChange={(c, u) => void handleFilterChange(c, u)}
                      onUpdateRow={handleUpdateRow}
                    />
                  </div>
                </section>

                <div className="rp-imp-actions" style={{ justifyContent: "space-between" }}>
                  <div className="rp-imp-actions">
                    <button
                      type="button"
                      className="rp-imp-btn-danger"
                      disabled={busy}
                      onClick={() => void handleCancel()}
                    >
                      Cancel import
                    </button>
                    <button
                      type="button"
                      className="rp-imp-btn-secondary"
                      disabled={busy}
                      onClick={resetForNewImport}
                    >
                      Choose different file
                    </button>
                  </div>
                  <button
                    type="button"
                    className="rp-imp-btn-primary"
                    disabled={busy}
                    onClick={() => void handleConfirm()}
                  >
                    Confirm &amp; Import
                  </button>
                </div>
              </div>
            ) : null}

            {step === 3 && job ? (
              <div style={{ display: "grid", gap: "14px" }}>
                <div className="rp-imp-kpis">
                  <div className="rp-imp-kpi" data-tone="good">
                    <div className="rp-imp-kpi-label">Applied</div>
                    <div className="rp-imp-kpi-value">{summary.applied ?? 0}</div>
                  </div>
                  <div className="rp-imp-kpi">
                    <div className="rp-imp-kpi-label">Duplicates Skipped</div>
                    <div className="rp-imp-kpi-value">{summary.duplicate ?? 0}</div>
                  </div>
                  <div className="rp-imp-kpi" data-tone="warn">
                    <div className="rp-imp-kpi-label">Protected Stopped</div>
                    <div className="rp-imp-kpi-value">{summary.stopped ?? 0}</div>
                  </div>
                  <div className="rp-imp-kpi" data-tone="bad">
                    <div className="rp-imp-kpi-label">Invalid / Failed</div>
                    <div className="rp-imp-kpi-value">
                      {(summary.invalid ?? 0) + (summary.failed ?? 0)}
                    </div>
                  </div>
                </div>

                <section className="rp-imp-card">
                  <div className="rp-imp-card-head">
                    <h3>Import Summary ({job.status.replace(/_/g, " ")})</h3>
                    <div className="rp-imp-nav-tabs" role="tablist" aria-label="Import details">
                      <button
                        type="button"
                        role="tab"
                        aria-selected={detailTab === "summary"}
                        data-active={detailTab === "summary" ? "true" : "false"}
                        className="rp-imp-nav-tab"
                        onClick={() => openDetailTab("summary")}
                      >
                        Summary
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={detailTab === "files"}
                        data-active={detailTab === "files" ? "true" : "false"}
                        className="rp-imp-nav-tab"
                        onClick={() => openDetailTab("files")}
                      >
                        <Files size={13} />
                        Uploaded Files
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={detailTab === "changes"}
                        data-active={detailTab === "changes" ? "true" : "false"}
                        className="rp-imp-nav-tab"
                        onClick={() => openDetailTab("changes")}
                      >
                        <History size={13} />
                        Change Audit
                      </button>
                    </div>
                  </div>

                  <div className="rp-imp-card-body">
                    {detailTab === "summary" ? (
                      <>
                        {rollbackPreview ? (
                          <div
                            className="rp-imp-banner"
                            data-tone={rollbackPreview.dry_run ? "warn" : "good"}
                          >
                            <div>
                              <strong>
                                {rollbackPreview.dry_run
                                  ? "Rollback Dry-Run Preview:"
                                  : "Rollback Completed:"}
                              </strong>{" "}
                              {rollbackPreview.reverted} reverted,{" "}
                              {rollbackPreview.partial_conflict} partial conflicts (post-import
                              edits preserved), {rollbackPreview.skipped_conflict} skipped due to
                              later edits/status changes.
                            </div>
                            {rollbackPreview.dry_run ? (
                              <button
                                type="button"
                                className="rp-imp-btn-danger"
                                disabled={busy}
                                onClick={() => void handleExecuteRollback()}
                              >
                                Confirm Safe Rollback
                              </button>
                            ) : null}
                          </div>
                        ) : (
                          <p className="rp-imp-muted" style={{ margin: 0 }}>
                            Records committed safely. Use Uploaded Files or Change Audit to inspect
                            per-record history, or safely roll back untouched records anytime.
                          </p>
                        )}

                        <div
                          className="rp-imp-actions"
                          style={{ justifyContent: "space-between" }}
                        >
                          <div className="rp-imp-actions">
                            {((summary.invalid ?? 0) > 0 || (summary.failed ?? 0) > 0) && (
                              <button
                                type="button"
                                className="rp-imp-btn-secondary"
                                disabled={busy}
                                onClick={() => void downloadRejectedCsv(tenant.id, job.id)}
                              >
                                Download Rejected Rows CSV
                              </button>
                            )}
                            {(job.status === "partial_success" || job.status === "failed") && (
                              <button
                                type="button"
                                className="rp-imp-btn-secondary"
                                disabled={busy}
                                onClick={() => void handleRetry()}
                              >
                                Retry Failed Rows
                              </button>
                            )}
                            {canManage &&
                            ["completed", "partial_success"].includes(job.status) &&
                            !rollbackPreview ? (
                              <button
                                type="button"
                                className="rp-imp-btn-secondary"
                                disabled={busy}
                                onClick={() => void handleDryRunRollback()}
                              >
                                Rollback Import (Preview)
                              </button>
                            ) : null}
                          </div>

                          <div className="rp-imp-actions">
                            <button
                              type="button"
                              className="rp-imp-btn-secondary"
                              onClick={resetForNewImport}
                            >
                              <RotateCcw size={13} />
                              Import Another File
                            </button>
                            {onClose ? (
                              <button
                                type="button"
                                className="rp-imp-btn-primary"
                                onClick={onClose}
                              >
                                Done
                              </button>
                            ) : null}
                          </div>
                        </div>
                      </>
                    ) : null}

                    {detailTab === "files" ? (
                      <ImportFilesTab files={jobFiles} loading={jobFilesLoading} />
                    ) : null}

                    {detailTab === "changes" ? (
                      <ImportChangesTab changes={changes} loading={changesLoading} />
                    ) : null}
                  </div>
                </section>
              </div>
            ) : null}
          </div>
        </>
      )}
    </section>
  );
}
