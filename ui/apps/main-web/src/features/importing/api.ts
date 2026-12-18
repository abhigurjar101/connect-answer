/** Frontend client wrappers over `@connect/api-contracts` for Universal Imports. */
import {
  analyzeImportJobApiV1TenantsTenantIdImportsJobsJobIdAnalyzePost,
  attachImportFileJsonApiV1TenantsTenantIdImportsJobsJobIdFilesPost,
  attachImportFileRawApiV1TenantsTenantIdImportsJobsJobIdFilesRawPost,
  cancelImportJobApiV1TenantsTenantIdImportsJobsJobIdCancelPost,
  confirmImportJobApiV1TenantsTenantIdImportsJobsJobIdConfirmPost,
  createImportJobApiV1TenantsTenantIdImportsJobsPost,
  getImportJobApiV1TenantsTenantIdImportsJobsJobIdGet,
  getTargetFieldsApiV1TenantsTenantIdImportsTargetsEntityTypeFieldsGet,
  listImportChangesApiV1TenantsTenantIdImportsJobsJobIdChangesGet,
  listImportFilesApiV1TenantsTenantIdImportsJobsJobIdFilesGet,
  listImportJobsApiV1TenantsTenantIdImportsJobsGet,
  listImportRowsApiV1TenantsTenantIdImportsJobsJobIdRowsGet,
  listMappingProfilesApiV1TenantsTenantIdImportsProfilesGet,
  retryImportJobApiV1TenantsTenantIdImportsJobsJobIdRetryPost,
  rollbackImportJobApiV1TenantsTenantIdImportsJobsJobIdRollbackPost,
  summarizeImportFileApiV1TenantsTenantIdImportsJobsJobIdFilesFileIdSummaryPost,
  updateImportMappingApiV1TenantsTenantIdImportsJobsJobIdMappingPatch,
  updateImportRowApiV1TenantsTenantIdImportsJobsJobIdRowsRowIdPatch,
  type AnalyzeImportBody,
  type ConfirmImportBody,
  type CreateImportJobBody,
  type DocumentSummaryModel,
  type FieldDefinitionModel,
  type ImportChangeModel,
  type ImportChangesResponse,
  type ImportFileModel,
  type ImportFilesResponse,
  type ImportJobModel,
  type ImportJobsResponse,
  type ImportRowModel,
  type ImportRowsResponse,
  type MappingProfileModel,
  type MappingProfilesResponse,
  type RollbackBody,
  type RollbackResponse,
  type TargetFieldsResponse,
  type UpdateMappingBody,
  type UpdateRowBody,
} from "@connect/api-contracts";

import { api, saveBlob } from "../../lib/api";

export type {
  DocumentSummaryModel,
  FieldDefinitionModel,
  ImportChangeModel,
  ImportFileModel,
  ImportJobModel,
  ImportRowModel,
  MappingProfileModel,
  RollbackResponse,
  TargetFieldsResponse,
  UpdateMappingBody,
  UpdateRowBody,
};

export const SUPPORTED_IMPORT_ACCEPT =
  ".csv,.tsv,.tab,.txt,.xlsx,.xlsm,.xls,.ods,.json,.jsonl,.ndjson,.xml,.vcf,.docx,.pdf,.html,.htm,.rtf,.md,.png,.jpg,.jpeg,.webp,.tiff,.tif,.bmp,.gif,.zip";

export interface MappingColumnShape {
  column_index: number;
  source_header: string;
  target_field: string;
  confidence: number;
  method: string;
  reason?: string;
}

export interface CustomFieldProposalShape {
  field_key: string;
  display_label: string;
  data_type: string;
  source_header: string;
  sample_values: string[];
  approved: boolean;
  remap_to?: string;
}

export const getTargetFields = (tenantId: string, entityType: string): Promise<TargetFieldsResponse> =>
  getTargetFieldsApiV1TenantsTenantIdImportsTargetsEntityTypeFieldsGet(tenantId, entityType);

export const listImportJobs = (
  tenantId: string,
  entityType = "",
  limit = 25,
  offset = 0,
): Promise<ImportJobsResponse> =>
  listImportJobsApiV1TenantsTenantIdImportsJobsGet(tenantId, {
    entity_type: entityType || undefined,
    limit,
    offset,
  });

export const createImportJob = (
  tenantId: string,
  body: CreateImportJobBody,
): Promise<ImportJobModel> => createImportJobApiV1TenantsTenantIdImportsJobsPost(tenantId, body);

export const getImportJob = (tenantId: string, jobId: string): Promise<ImportJobModel> =>
  getImportJobApiV1TenantsTenantIdImportsJobsJobIdGet(tenantId, jobId);

const CHUNK_BASE64_BYTES = 4 * 1024 * 1024;

async function fileToBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
}

export async function attachImportFile(
  tenantId: string,
  jobId: string,
  file: File,
): Promise<ImportFileModel> {
  if (file.size > CHUNK_BASE64_BYTES) {
    return attachImportFileRawApiV1TenantsTenantIdImportsJobsJobIdFilesRawPost(
      tenantId,
      jobId,
      { filename: file.name },
      {
        body: file,
        headers: { "Content-Type": file.type || "application/octet-stream" },
      },
    );
  }
  return attachImportFileJsonApiV1TenantsTenantIdImportsJobsJobIdFilesPost(tenantId, jobId, {
    filename: file.name,
    content_base64: await fileToBase64(file),
    mime_type: file.type || "",
  });
}

export const listImportFiles = (tenantId: string, jobId: string): Promise<ImportFilesResponse> =>
  listImportFilesApiV1TenantsTenantIdImportsJobsJobIdFilesGet(tenantId, jobId);

export const summarizeImportFile = (
  tenantId: string,
  jobId: string,
  fileId: string,
): Promise<DocumentSummaryModel> =>
  summarizeImportFileApiV1TenantsTenantIdImportsJobsJobIdFilesFileIdSummaryPost(
    tenantId,
    jobId,
    fileId,
  );

export const analyzeImportJob = (
  tenantId: string,
  jobId: string,
  body: AnalyzeImportBody = { run_inline: true },
): Promise<ImportJobModel> =>
  analyzeImportJobApiV1TenantsTenantIdImportsJobsJobIdAnalyzePost(tenantId, jobId, body);

export const listImportRows = (
  tenantId: string,
  jobId: string,
  params: {
    classification?: string;
    apply_status?: string;
    uncertain_only?: boolean;
    limit?: number;
    offset?: number;
  } = {},
): Promise<ImportRowsResponse> =>
  listImportRowsApiV1TenantsTenantIdImportsJobsJobIdRowsGet(tenantId, jobId, {
    classification: params.classification || undefined,
    apply_status: params.apply_status || undefined,
    uncertain_only: params.uncertain_only,
    limit: params.limit ?? 100,
    offset: params.offset ?? 0,
  });

export const updateImportMapping = (
  tenantId: string,
  jobId: string,
  body: UpdateMappingBody,
): Promise<ImportJobModel> =>
  updateImportMappingApiV1TenantsTenantIdImportsJobsJobIdMappingPatch(tenantId, jobId, body);

export const updateImportRow = (
  tenantId: string,
  jobId: string,
  rowId: string,
  body: UpdateRowBody,
): Promise<ImportRowModel> =>
  updateImportRowApiV1TenantsTenantIdImportsJobsJobIdRowsRowIdPatch(tenantId, jobId, rowId, body);

export const confirmImportJob = (
  tenantId: string,
  jobId: string,
  body: ConfirmImportBody = { run_inline: true },
): Promise<ImportJobModel> =>
  confirmImportJobApiV1TenantsTenantIdImportsJobsJobIdConfirmPost(tenantId, jobId, body);

export const cancelImportJob = (tenantId: string, jobId: string): Promise<ImportJobModel> =>
  cancelImportJobApiV1TenantsTenantIdImportsJobsJobIdCancelPost(tenantId, jobId);

export const retryImportJob = (
  tenantId: string,
  jobId: string,
  body: AnalyzeImportBody = { run_inline: true },
): Promise<ImportJobModel> =>
  retryImportJobApiV1TenantsTenantIdImportsJobsJobIdRetryPost(tenantId, jobId, body);

export async function downloadRejectedCsv(tenantId: string, jobId: string): Promise<void> {
  const downloaded = await api.download(`/tenants/${tenantId}/imports/jobs/${jobId}/rejected.csv`, {
    accept: "text/csv",
  });
  saveBlob({ blob: downloaded.blob, name: downloaded.name || `import-${jobId}-rejected.csv` });
}

export const rollbackImportJob = (
  tenantId: string,
  jobId: string,
  body: RollbackBody = { dry_run: false },
): Promise<RollbackResponse> =>
  rollbackImportJobApiV1TenantsTenantIdImportsJobsJobIdRollbackPost(tenantId, jobId, body);

export const listImportChanges = (tenantId: string, jobId: string): Promise<ImportChangesResponse> =>
  listImportChangesApiV1TenantsTenantIdImportsJobsJobIdChangesGet(tenantId, jobId);

export const listMappingProfiles = (
  tenantId: string,
  entityType = "",
): Promise<MappingProfilesResponse> =>
  listMappingProfilesApiV1TenantsTenantIdImportsProfilesGet(tenantId, {
    entity_type: entityType || undefined,
  });
