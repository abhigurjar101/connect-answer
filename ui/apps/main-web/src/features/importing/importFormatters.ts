/** Shared formatting and metadata helpers for the RunPayments-styled Import Workbench. */

export type BadgeTone = "good" | "accent" | "warn" | "bad" | "quiet";

export const SUPPORTED_FORMAT_CHIPS = [
  "CSV / TSV / TAB / TXT",
  "Excel (.xlsx / .xlsm / .xls)",
  "ODS",
  "JSON / JSONL / NDJSON",
  "XML",
  "vCard (.vcf)",
  "Word (.docx)",
  "PDF",
  "HTML / HTM",
  "RTF / Markdown",
  "Images (PNG JPG JPEG WEBP TIFF BMP GIF)",
  "ZIP",
];

export const CUSTOM_DATA_TYPES = [
  "text",
  "number",
  "currency",
  "date",
  "boolean",
  "email",
  "phone",
  "url",
  "enum",
] as const;

export const CLASS_META: Record<string, { label: string; tone: BadgeTone }> = {
  new: { label: "New", tone: "good" },
  enrich: { label: "Enrich", tone: "accent" },
  update: { label: "Update", tone: "accent" },
  potential_conflict: { label: "Review needed", tone: "warn" },
  duplicate: { label: "Duplicate", tone: "quiet" },
  stopped: { label: "Stopped (protected)", tone: "bad" },
  invalid: { label: "Invalid", tone: "bad" },
  skipped: { label: "Skipped", tone: "quiet" },
};

export const JOB_STATUS_TONE: Record<string, BadgeTone> = {
  uploading: "accent",
  analyzing: "accent",
  ready_for_review: "accent",
  confirming: "accent",
  applying: "accent",
  completed: "good",
  partial_success: "warn",
  failed: "bad",
  cancelled: "quiet",
  rolled_back: "warn",
};

const METHOD_LABELS: Record<string, string> = {
  exact: "Exact header",
  alias: "Header alias",
  profile: "Saved template",
  pattern: "Value pattern",
  semantic: "Suggested match",
  custom: "New custom field",
  manual: "Manual map",
  ignored: "Ignored",
};

export function detectionLabel(method: string): string {
  return METHOD_LABELS[method] ?? (method ? method.replace(/_/g, " ") : "Unmapped");
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "1 KB";
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function fileExtensionTag(filename: string): string {
  const parts = filename.split(".");
  const ext = parts.length > 1 ? parts[parts.length - 1]?.toUpperCase() : "FILE";
  return (ext || "FILE").slice(0, 6);
}

export function shortJobCode(jobId: string): string {
  return jobId.replace(/[^a-zA-Z0-9]/g, "").slice(0, 8).toUpperCase() || "NEW";
}
