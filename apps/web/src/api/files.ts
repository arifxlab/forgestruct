import type { components } from "@/api/generated/schema";
import {
  apiDownload,
  apiGet,
  apiPost,
  apiRequest,
  apiUpload,
  type ApiDownload,
  type UploadProgress,
} from "@/api/client";

export type FileAsset = components["schemas"]["FileAssetResponse"];
export type FileRegistrationResponse = components["schemas"]["FileRegistrationResponse"];
export type FileRegistrationStatusResponse = components["schemas"]["FileRegistrationStatusResponse"];
export type ProcessingOperationResponse = components["schemas"]["ProcessingOperationResponse"];
export type FileActivityItem = components["schemas"]["FileActivityItem"];
export type FileActivityPageResponse = components["schemas"]["FileActivityPageResponse"];

export interface FileDeletionResponse {
  operation_id: string;
  status: ProcessingOperationResponse["status"];
  attempt_count: number;
}

export interface FilePurgeStatusResponse {
  id: string;
  file_asset_id: string;
  operation_type: "file_purge";
  status: ProcessingOperationResponse["status"];
  attempt_count: number;
  last_error_code: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectInventoryOperationResponse {
  id: string;
  file_asset_id: string;
  operation_type: "project_inventory";
  status: ProcessingOperationResponse["status"];
  attempt_count: number;
  last_error_code: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectInventoryEntry {
  path: string;
  size_bytes: number;
  sha256: string;
  file_type: string;
}

export interface ProjectInventoryResponse {
  id: string;
  file_asset_id: string;
  processing_operation_id: string;
  source_sha256: string;
  source_format: "file" | "zip";
  inventory_sha256: string;
  file_count: number;
  total_bytes: number;
  entries: ProjectInventoryEntry[];
  created_at: string;
}

export type ExtractionKind = "pdf" | "docx" | "xlsx" | "csv" | "txt";

export const filesApi = {
  upload(
    projectId: string,
    file: File,
    idempotencyKey: string,
    onProgress?: (progress: UploadProgress) => void,
    batch?: { id: string; relativePath: string | null },
  ): Promise<FileRegistrationResponse> {
    const formData = new FormData();
    if (batch) {
      formData.append("ingestion_batch_id", batch.id);
      if (batch.relativePath !== null) formData.append("relative_path", batch.relativePath);
    }
    formData.append("upload", file);
    return apiUpload(
      `/projects/${encodeURIComponent(projectId)}/files`,
      formData,
      { "Idempotency-Key": idempotencyKey },
      onProgress,
    );
  },
  download(fileAssetId: string): Promise<ApiDownload> {
    return apiDownload(`/files/${encodeURIComponent(fileAssetId)}/content`, "*/*");
  },
  registrationStatus(projectId: string, operationId: string): Promise<FileRegistrationStatusResponse> {
    return apiGet(
      `/projects/${encodeURIComponent(projectId)}/file-registrations/${encodeURIComponent(operationId)}`,
    );
  },
  startExtraction(fileAssetId: string, kind: ExtractionKind): Promise<ProcessingOperationResponse> {
    return apiPost(`/files/${encodeURIComponent(fileAssetId)}/${kind}-extraction`);
  },
  processingStatus(operationId: string): Promise<ProcessingOperationResponse> {
    return apiGet(`/processing-operations/${encodeURIComponent(operationId)}`);
  },
  startProjectInventory(fileAssetId: string): Promise<ProjectInventoryOperationResponse> {
    return apiPost(`/files/${encodeURIComponent(fileAssetId)}/project-inventory`);
  },
  projectInventory(operationId: string): Promise<ProjectInventoryResponse> {
    return apiGet(
      `/processing-operations/${encodeURIComponent(operationId)}/project-inventory`,
    );
  },
  delete(fileAssetId: string): Promise<FileDeletionResponse> {
    return apiRequest(`/files/${encodeURIComponent(fileAssetId)}`, { method: "DELETE" });
  },
  filePurgeStatus(operationId: string): Promise<FilePurgeStatusResponse> {
    return apiGet(`/processing-operations/${encodeURIComponent(operationId)}`);
  },
  activity(
    fileAssetId: string,
    limit = 50,
    cursor: string | null = null,
  ): Promise<FileActivityPageResponse> {
    const query = new URLSearchParams({ limit: String(limit) });
    if (cursor) {
      query.set("cursor", cursor);
    }
    return apiGet(`/files/${encodeURIComponent(fileAssetId)}/activity?${query.toString()}`);
  },
};