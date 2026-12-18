/**
 * [MAIN UI] UniversalImportWizard — orchestrates the full 3-step import workflow
 * (Upload -> Review & Import -> Results / AI Document Summary).
 * See `./README.md` for the full UI code map.
 */
import { ThemeToggle, useToast } from "@connect/ui-web";
import { Files, History, Loader2, RotateCcw, Sparkles } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { useWorkspace } from "../../app/WorkspaceContext";
import { messageOf } from "../../lib/api";
import type { Group } from "../sam/api";
import { ImportChangesTab, ImportFilesTab } from "./ImportAuditViews";
import { ImportDocumentSummary } from "./ImportDocumentSummary";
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
import { JOB_STATUS_TONE, SUPPORTED_FORMAT_CHIPS, shortJobCode } from "./importFormatters";
import "./importing.css";

type WizardStep = 1 | 2 | 3;
type DetailTab = "summary" | "files" | "changes";
type UploadMode = "wizard" | "summary_only";

const REVIEW_PAGE_SIZE = 100;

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

export function UniversalImportWizard(props: UniversalImportWizardProps) {
  const { tenant } = useWorkspace();
  // Never reuse selections, responses or review state across organizations or jobs.
  return <ImportSession key={`${tenant.id}:${props.initialJobId ?? "new"}`} {...props} />;
}

function ImportSession({
  entityType = "outreach.lead",
  initialJobId = null,
  targetScopeId = "",
  groups = [],
  onClose,
  onCompleted,
}: UniversalImportWizardProps) {
  const { tenant, canManage } = useWorkspace();
  const toast = useToast();
  const active = useRef(true);

  const [step, setStep] = useState<WizardStep>(1);
  const [reviewView, setReviewView] = useState<"review" | "fields">("review");
  const [uploadMode, setUploadMode] = useState<UploadMode | null>(null);
  const [detailTab, setDetailTab] = useState<DetailTab>("summary");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [sourceName, setSourceName] = useState("");
  const [conflictPolicy, setConflictPolicy] = useState("enrich_missing");
  const [allowBlankOverwrite, setAllowBlankOverwrite] = useState(false);
  const [selectedGroupId, setSelectedGroupId] = useState(targetScopeId);
  const [newGroupName, setNewGroupName] = useState("");

  const [job, setJob] = useState<ImportJobModel | null>(null);
  const [summaryJobId, setSummaryJobId] = useState<string | null>(null);
  const [stdFields, setStdFields] = useState<FieldDefinitionModel[]>([]);
  const [customFields, setCustomFields] = useState<FieldDefinitionModel[]>([]);
  const [rows, setRows] = useState<ImportRowModel[]>([]);
  const [rowsTotal, setRowsTotal] = useState(0);
  const [rowOffset, setRowOffset] = useState(0);
  const [rowFilter, setRowFilter] = useState("");
  const [uncertainOnly, setUncertainOnly] = useState(false);

  const [columnTargets, setColumnTargets] = useState<Record<string, string>>({});
  const [proposals, setProposals] = useState<CustomFieldProposalShape[]>([]);
  const [mappingDirty, setMappingDirty] = useState(false);
  const [rollbackPreview, setRollbackPreview] = useState<RollbackResponse | null>(null);

  const [profiles, setProfiles] = useState<MappingProfileModel[]>([]);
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
    async (jobId: string, filter = "", onlyUncertain = false, offset = 0) => {
      const query = {
        // Show every uncertain row while keeping the prior tab for the return trip.
        classification: onlyUncertain ? "" : filter,
        uncertain_only: onlyUncertain,
        limit: REVIEW_PAGE_SIZE,
      };
      let page = await listImportRows(tenant.id, jobId, { ...query, offset });
      if (offset > 0 && offset >= page.total) {
        // Resolving the last match on a filtered page can remove that page.
        offset = Math.max(0, Math.ceil(page.total / REVIEW_PAGE_SIZE) - 1) * REVIEW_PAGE_SIZE;
        if (page.total > 0) {
          page = await listImportRows(tenant.id, jobId, { ...query, offset });
        }
      }
      setRowOffset(offset);
      setRowFilter(filter);
      setUncertainOnly(onlyUncertain);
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
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);

  useEffect(() => {
    getTargetFields(tenant.id, entityType)
      .then((res) => {
        setStdFields(res.standard_fields);
        setCustomFields(res.custom_fields);
      })
      .catch(() => undefined);

    listMappingProfiles(tenant.id, entityType)
      .then((res) => setProfiles(res.profiles ?? []))
      .catch(() => setProfiles([]));
  }, [tenant.id, entityType]);

  useEffect(() => {
    if (!initialJobId) return;
    setBusy(true);
    getImportJob(tenant.id, initialJobId)
      .then(async (loaded) => {
        if (!active.current) return;
        syncJobState(loaded);
        if (loaded.origin === "summary_only" || loaded.status === "uploading") return;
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
    setSummaryJobId(null);
    setFiles([]);
    setRows([]);
    setRowsTotal(0);
    setRowOffset(0);
    setSourceName("");
    setSelectedGroupId(targetScopeId);
    setNewGroupName("");
    setConflictPolicy("enrich_missing");
    setAllowBlankOverwrite(false);
    setRollbackPreview(null);
    setJobFiles([]);
    setChanges([]);
    setError("");
    setRowFilter("");
    setUncertainOnly(false);
    setDetailTab("summary");
    setReviewView("review");
    setStep(1);
  };

  const startUpload = async (origin: UploadMode) => {
    if (busy || files.length === 0) return;
    setError("");
    setBusy(true);
    setUploadMode(origin);
    setSummaryJobId(null);
    let pendingSummary: string | undefined;
    try {
      const created = await createImportJob(
        tenant.id,
        origin === "summary_only"
          ? { entity_type: entityType, origin, source_name: "Document summary" }
          : {
              entity_type: entityType,
              origin,
              target_scope_id: selectedGroupId,
              source_name: sourceName.trim() || files[0]?.name || "",
              conflict_policy: conflictPolicy,
              allow_blank_overwrite: allowBlankOverwrite,
              options: newGroupName.trim() ? { new_group: newGroupName.trim() } : {},
            },
      );
      if (origin === "summary_only") pendingSummary = created.id;
      for (const file of files) {
        if (!active.current) return;
        await attachImportFile(tenant.id, created.id, file);
      }
      if (!active.current) return;
      if (origin === "summary_only") {
        resetForNewImport();
        setSummaryJobId(created.id);
        pendingSummary = undefined;
        return;
      }
      const analyzed = await analyzeImportJob(tenant.id, created.id, { run_inline: true });
      if (!active.current) return;
      syncJobState(analyzed);
      if (analyzed.status === "failed") {
        setError(analyzed.error_message || "File analysis failed.");
        setStep(1);
        return;
      }
      await loadRows(analyzed.id);
      setReviewView("review");
      setStep(2);
    } catch (err: unknown) {
      setError(messageOf(err));
      setStep(1);
    } finally {
      if (pendingSummary) {
        // Only cancel this unfinished upload. Retention still governs the stored files.
        await cancelImportJob(tenant.id, pendingSummary).catch(() => {
          if (active.current) {
            setError((message) => `${message} Could not cancel the unfinished upload.`);
          }
        });
      }
      setUploadMode(null);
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

  const handleFilterChange = async (filter: string, uncertain: boolean, offset = 0) => {
    if (!job || busy) return;
    setError("");
    setBusy(true);
    try {
      await loadRows(job.id, filter, uncertain, offset);
    } catch (err: unknown) {
      setError(`Could not load staged rows. ${messageOf(err)}`);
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
      await loadRows(job.id, rowFilter, uncertainOnly, rowOffset);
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
  const historyJob = job && job.id === initialJobId ? job : null;

  return (
    <section className="rp-imp" aria-label="Universal File Import Wizard">
      <header className="rp-imp-topbar">
        <div className="rp-imp-title-group">
          <div className="imp-title-block">
            <h2>Intelligent Document Upload</h2>
            <details className="imp-formats">
              <summary>Supported formats</summary>
              <ul className="imp-formats-list">
                {SUPPORTED_FORMAT_CHIPS.map((label) => (
                  <li key={label}>{label}</li>
                ))}
              </ul>
            </details>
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
          <ThemeToggle />
          {onClose ? (
            <button type="button" className="rp-imp-btn-secondary" onClick={onClose}>
              Close
            </button>
          ) : null}
        </div>
      </header>

      <>
          <ol className="rp-imp-rail" aria-label="Import workflow progress">
            {STEPS.map((s) => {
              const summaryOpen = s.id === 3 && Boolean(summaryJobId);
              const isActive = summaryOpen || (step === s.id && !summaryJobId);
              const state = isActive ? "active" : step > s.id ? "done" : "pending";
              const jumpToStep = () => {
                if (busy) return;
                if (s.id === 1) {
                  setError("");
                  setSummaryJobId(null);
                  setStep(1);
                  return;
                }
                if (s.id === 2) {
                  if (!job || job.origin === "summary_only" || job.status === "uploading") {
                    setError("Upload and analyze a file before opening Review & Import.");
                    return;
                  }
                  setError("");
                  setSummaryJobId(null);
                  setReviewView("review");
                  setStep(2);
                  return;
                }
                if (!job) {
                  setError(
                    files.length > 0
                      ? "Click \"Summarize only\" to summarize your selected files, or \"Upload & Analyze\" to import them."
                      : "Upload a file before opening Summary.",
                  );
                  return;
                }
                if (
                  ["completed", "partial_success", "failed", "rolled_back"].includes(job.status) &&
                  step !== 3 &&
                  !summaryJobId
                ) {
                  setError("");
                  setSummaryJobId(null);
                  setStep(3);
                  return;
                }
                setError("");
                setSummaryJobId(job.id);
              };
              return (
                <li key={s.id} data-state={state}>
                  <button
                    type="button"
                    className="rp-imp-rail-jump"
                    disabled={busy}
                    aria-current={isActive ? "step" : undefined}
                    aria-pressed={s.id === 3 ? summaryOpen : undefined}
                    onClick={jumpToStep}
                  >
                    <span className="rp-imp-rail-num">{s.id}</span>
                    <span>{s.title}</span>
                  </button>
                </li>
              );
            })}
          </ol>

          <div className="rp-imp-body">
            {step === 1 && !summaryJobId && uploadMode !== "summary_only" ? (
              <p className="imp-compliance-note">
                Business contacts only — do not upload patient information.
              </p>
            ) : null}
            {error ? (
              <div className="rp-imp-banner" data-tone="bad" role="alert">
                {error}
              </div>
            ) : null}

            {summaryJobId ? (
              <div className="imp-summary-pane">
                <ImportDocumentSummary
                  tenantId={tenant.id}
                  jobId={summaryJobId}
                  onClear={() => setSummaryJobId(null)}
                />
              </div>
            ) : historyJob && !busy && !historyJob.cancel_requested && historyJob.status !== "cancelled" ? (
              <div className="rp-imp-actions">
                <button
                  type="button"
                  className="rp-imp-btn-secondary"
                  onClick={() => setSummaryJobId(historyJob.id)}
                >
                  Summarize uploaded files
                </button>
              </div>
            ) : null}

            {uploadMode === "summary_only" ? (
              <p className="imp-loading-row" role="status">
                <Loader2 size={15} className="imp-spin" aria-hidden="true" />
                Uploading files for summaries only…
              </p>
            ) : step === 1 && !summaryJobId ? (
              <ImportUploadStep
                analyzing={uploadMode === "wizard"}
                entityType={entityType}
                busy={busy}
                files={files}
                sourceName={sourceName}
                conflictPolicy={conflictPolicy}
                selectedGroupId={selectedGroupId}
                newGroupName={newGroupName}
                groups={groups}
                profiles={profiles}
                onFilesChange={(selection) => {
                  setJob(null);
                  setSummaryJobId(null);
                  setError("");
                  setFiles(selection);
                }}
                onSourceNameChange={setSourceName}
                onConflictPolicyChange={setConflictPolicy}
                onGroupIdChange={setSelectedGroupId}
                onNewGroupNameChange={setNewGroupName}
                onUploadAndAnalyze={() => void startUpload("wizard")}
                onSummarizeOnly={() => void startUpload("summary_only")}
              />
            ) : null}

            {step === 2 && !summaryJobId ? (
              <div className="imp-review">
                {mappedColumns.length > 0 || proposals.length > 0 ? (
                  <div className="rp-imp-nav-tabs" role="tablist" aria-label="Review views">
                    <button
                      type="button"
                      role="tab"
                      aria-selected={reviewView === "review"}
                      data-active={reviewView === "review" ? "true" : "false"}
                      className="rp-imp-nav-tab"
                      onClick={() => setReviewView("review")}
                    >
                      Review ({rowsTotal})
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={reviewView === "fields"}
                      data-active={reviewView === "fields" ? "true" : "false"}
                      className="rp-imp-nav-tab"
                      onClick={() => setReviewView("fields")}
                    >
                      Fields &amp; Mapping ({mappedColumns.length}
                      {proposals.length > 0 ? ` · ${proposals.length} new` : ""})
                    </button>
                  </div>
                ) : null}

                {reviewView === "fields" && (mappedColumns.length > 0 || proposals.length > 0) ? (
                  <div className="imp-fields-pane">
                    <ImportMappingStep
                      busy={busy || job?.status !== "ready_for_review"}
                      canManage={canManage}
                      mappedColumns={mappedColumns}
                      availableFields={availableFields}
                      columnTargets={columnTargets}
                      proposals={proposals}
                      allowBlankOverwrite={allowBlankOverwrite}
                      mappingDirty={mappingDirty}
                      forceExpanded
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
                  </div>
                ) : (
                  <section className="rp-imp-card" aria-label="Staged records">
                    <div className="rp-imp-card-head">
                      <h3>2. Staged Records Preview</h3>
                      <span className="rp-imp-muted">
                        {rowsTotal} {rowsTotal === 1 ? "row" : "rows"} in this view · confirmation
                        applies to the entire import
                      </span>
                    </div>
                    <div className="rp-imp-card-body">
                      <ImportPreviewGrid
                        rows={rows}
                        total={rowsTotal}
                        offset={rowOffset}
                        pageSize={REVIEW_PAGE_SIZE}
                        activeFilter={rowFilter}
                        uncertainOnly={uncertainOnly}
                        summaryCounts={summary}
                        busy={busy || job?.status !== "ready_for_review"}
                        onFilterChange={(c, u, offset) => void handleFilterChange(c, u, offset)}
                        onUpdateRow={handleUpdateRow}
                      />
                    </div>
                  </section>
                )}

                {reviewView === "review" &&
                job?.status === "ready_for_review" &&
                (summary.potential_conflict ?? 0) > 0 && (
                  <div className="rp-imp-banner" data-tone="warn">
                    Rows marked “Needs decision” will be skipped unless you resolve them before confirming.
                  </div>
                )}
                <div className="rp-imp-actions" style={{ justifyContent: "space-between" }}>
                  <div className="rp-imp-actions">
                    {job?.status === "ready_for_review" ? (
                      <button
                        type="button"
                        className="rp-imp-btn-danger"
                        disabled={busy}
                        onClick={() => void handleCancel()}
                      >
                        Cancel import
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className="rp-imp-btn-secondary"
                      disabled={busy}
                      onClick={resetForNewImport}
                    >
                      Choose different file
                    </button>
                  </div>
                  {job?.status === "ready_for_review" ? (
                    <button
                      type="button"
                      className="rp-imp-btn-primary"
                      disabled={busy}
                      onClick={() => void handleConfirm()}
                    >
                      Confirm &amp; Import
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="rp-imp-btn-primary"
                      disabled={busy}
                      onClick={() => {
                        setError("");
                        setStep(3);
                      }}
                    >
                      Back to Summary
                    </button>
                  )}
                </div>
              </div>
            ) : null}

            {step === 3 && job && !summaryJobId ? (
              <div className="imp-step3-pane">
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

                {(summary.skipped ?? 0) > 0 && (
                  <div className="rp-imp-banner" data-tone="warn">
                    Other rows skipped: {summary.skipped}. You may have chosen to skip them, left
                    a decision unresolved, or had a match change after preview.
                  </div>
                )}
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
                        Results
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
                            (["completed", "partial_success"].includes(job.status) ||
                              (job.status === "cancelled" && (job.summary_counts?.applied ?? 0) > 0)) &&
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
                            {!historyJob &&
                            !busy &&
                            !job.cancel_requested &&
                            job.status !== "cancelled" ? (
                              <button
                                type="button"
                                className="rp-imp-btn-secondary"
                                onClick={() => setSummaryJobId(job.id)}
                              >
                                <Sparkles size={13} aria-hidden="true" />
                                Summarize uploaded files
                              </button>
                            ) : null}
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
    </section>
  );
}
