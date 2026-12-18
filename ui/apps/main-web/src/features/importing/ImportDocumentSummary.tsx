/** [DOCUMENT SUMMARY PANEL] Calls `/summary` per file and renders AI or extractive summaries. */
import { FileText, Loader2, RotateCw, Sparkles } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { messageOf } from "../../lib/api";
import {
  listImportFiles,
  summarizeImportFile,
  type DocumentSummaryModel,
  type ImportFileModel,
} from "./api";

type FileState =
  | { status: "loading" }
  | { status: "ready"; summary: DocumentSummaryModel }
  | { status: "error"; message: string };

const ENTITY_LABELS: Record<string, string> = {
  patients: "Patients",
  providers: "Providers",
  organizations: "Organizations",
  diagnoses: "Diagnoses",
  medications: "Medications",
  procedures: "Procedures & orders",
  dates: "Dates",
  contacts: "Contacts",
};

const TEXT_SOURCE_LABELS: Record<string, string> = {
  pdf_text: "PDF text",
  word: "Word document",
  spreadsheet: "Spreadsheet",
  markup: "HTML / XML",
  rtf: "Rich text",
  text: "Plain text",
  archive: "Archive",
  ocr: "Scan read by OCR",
  vision: "Scan read by AI vision",
};

function describeSource(textSource: string): string {
  const last = textSource.split(":").pop() ?? textSource;
  return TEXT_SOURCE_LABELS[last] ?? TEXT_SOURCE_LABELS[textSource] ?? textSource;
}

function SummaryBody({ summary }: { summary: DocumentSummaryModel }) {
  const entityRows = Object.entries(summary.entities).filter(([, values]) => values.length > 0);
  return (
    <div style={{ display: "grid", gap: "12px" }}>
      <div>
        <div className="rp-imp-actions" style={{ marginBottom: 6 }}>
          <span className="rp-imp-badge" data-tone="accent">
            {summary.document_type}
          </span>
          {summary.source === "extractive" ? (
            <span className="rp-imp-badge" data-tone="warn">
              Plain extract (AI unavailable)
            </span>
          ) : (
            <span className="rp-imp-badge" data-tone="good">
              <Sparkles size={12} />
              AI summary
            </span>
          )}
        </div>
        {summary.title ? <h4 style={{ margin: "0 0 4px" }}>{summary.title}</h4> : null}
        <p style={{ margin: 0, lineHeight: 1.5 }}>{summary.overview}</p>
      </div>

      {summary.key_points.length > 0 ? (
        <div>
          <strong>Key points</strong>
          <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
            {summary.key_points.map((point) => (
              <li key={point}>{point}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {summary.sections.length > 0 ? (
        <div>
          <strong>By section</strong>
          <dl style={{ margin: "4px 0 0", display: "grid", gap: 6 }}>
            {summary.sections.map((section) => (
              <div key={section.heading}>
                <dt style={{ fontWeight: 600 }}>{section.heading}</dt>
                <dd style={{ margin: 0 }}>{section.summary}</dd>
              </div>
            ))}
          </dl>
        </div>
      ) : null}

      {entityRows.length > 0 ? (
        <div>
          <strong>Names, codes & dates found</strong>
          <dl style={{ margin: "4px 0 0", display: "grid", gap: 6 }}>
            {entityRows.map(([key, values]) => (
              <div key={key} className="rp-imp-actions" style={{ alignItems: "baseline" }}>
                <dt className="rp-imp-muted" style={{ minWidth: 130 }}>
                  {ENTITY_LABELS[key] ?? key}
                </dt>
                <dd style={{ margin: 0 }}>{values.join(" · ")}</dd>
              </div>
            ))}
          </dl>
        </div>
      ) : null}

      {summary.action_items.length > 0 ? (
        <div className="rp-imp-banner" data-tone="warn">
          <div>
            <strong>Follow-ups mentioned</strong>
            <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
              {summary.action_items.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}

      {summary.truncated || summary.warnings.length > 0 ? (
        <div className="rp-imp-banner" data-tone="warn">
          <div>
            <strong>Review the original document.</strong>
            {summary.truncated ? <div>Incomplete preview: some content is missing.</div> : null}
            {summary.warnings.map((warning) => (
              <div key={warning}>{warning}</div>
            ))}
          </div>
        </div>
      ) : null}

      <p className="rp-imp-muted" style={{ margin: 0 }}>
        Read from: {describeSource(summary.text_source)} · {summary.characters_read.toLocaleString()}{" "}
        characters
        {summary.model ? ` · ${summary.model}` : ""}. Check important details against the original
        document.
      </p>
    </div>
  );
}

interface SummaryProps {
  tenantId: string;
  jobId: string;
  onClear?: () => void;
}

/** Only mount after an explicit request. In-flight retries belong to this job alone. */
export function ImportDocumentSummary(props: SummaryProps) {
  return <JobSummaries key={`${props.tenantId}:${props.jobId}`} {...props} />;
}

function JobSummaries({ tenantId, jobId, onClear }: SummaryProps) {
  const [files, setFiles] = useState<ImportFileModel[] | null>(null);
  const [states, setStates] = useState<Record<string, FileState>>({});
  const [listError, setListError] = useState("");

  const summarize = useCallback(
    async (fileId: string) => {
      setStates((prev) => ({ ...prev, [fileId]: { status: "loading" } }));
      try {
        const summary = await summarizeImportFile(tenantId, jobId, fileId);
        if (summary.file_id !== fileId) {
          throw new Error("The summary did not match the requested document.");
        }
        setStates((prev) => ({ ...prev, [fileId]: { status: "ready", summary } }));
      } catch (err: unknown) {
        setStates((prev) => ({
          ...prev,
          [fileId]: { status: "error", message: messageOf(err) },
        }));
      }
    },
    [tenantId, jobId],
  );

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      let listed: ImportFileModel[] = [];
      try {
        const res = await listImportFiles(tenantId, jobId);
        listed = res?.files ?? [];
      } catch (err: unknown) {
        if (!cancelled) setListError(messageOf(err));
        return;
      }
      if (cancelled) return;
      setFiles(listed);
      for (const file of listed) {
        if (cancelled) return;
        await summarize(file.id);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [tenantId, jobId, summarize]);

  if (listError) {
    return (
      <div className="rp-imp-banner" data-tone="bad" role="alert">
        Could not load the uploaded files: {listError}
      </div>
    );
  }
  if (!files) {
    return (
      <p className="imp-loading-row" role="status">
        <Loader2 size={15} className="imp-spin" aria-hidden="true" />
        Loading uploaded files…
      </p>
    );
  }
  if (files.length === 0) return <p role="status">No uploaded files to summarize.</p>;

  return (
    <section className="rp-imp-card" aria-label="Document summary">
      <div className="rp-imp-card-head">
        <h3>Document Summary</h3>
        <div className="rp-imp-actions">
          <span className="rp-imp-muted">
            {files.length} {files.length === 1 ? "file" : "files"} · Summaries are not saved.
          </span>
          {onClear ? (
            <button type="button" className="rp-imp-btn-secondary" onClick={onClear}>
              Clear summaries
            </button>
          ) : null}
        </div>
      </div>
      <div className="rp-imp-card-body" style={{ display: "grid", gap: "18px" }}>
        {files.map((file) => {
          const state = states[file.id] ?? { status: "loading" };
          return (
            <article key={file.id} aria-label={`Summary of ${file.original_filename}`}>
              <div className="rp-imp-actions" style={{ justifyContent: "space-between" }}>
                <strong>
                  <FileText size={14} style={{ verticalAlign: "-2px" }} /> {file.original_filename}
                </strong>
                {state.status !== "loading" ? (
                  <button
                    type="button"
                    className="rp-imp-btn-secondary"
                    onClick={() => void summarize(file.id)}
                  >
                    <RotateCw size={12} />
                    {state.status === "error" ? "Try again" : "Summarize again"}
                  </button>
                ) : null}
              </div>
              {state.status === "loading" ? (
                <p className="rp-imp-muted imp-loading-row" role="status">
                  <Loader2 size={14} className="imp-spin" aria-hidden="true" />
                  Reading the document and writing a summary...
                </p>
              ) : null}
              {state.status === "error" ? (
                <div className="rp-imp-banner" data-tone="bad" role="alert">
                  {state.message}
                </div>
              ) : null}
              {state.status === "ready" ? <SummaryBody summary={state.summary} /> : null}
            </article>
          );
        })}
      </div>
    </section>
  );
}
