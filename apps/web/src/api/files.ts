import type { components } from "@/api/generated/schema";
import { apiGet, apiPost, apiUpload, type UploadProgress } from "@/api/client";

export type FileAsset = components["schemas"]["FileAssetResponse"];
export type FileRegistrationResponse = components["schemas"]["FileRegistrationResponse"];
export type FileRegistrationStatusResponse = components["schemas"]["FileRegistrationStatusResponse"];
export type ProcessingOperationResponse = components["schemas"]["ProcessingOperationResponse"];

export type ExtractionKind = "pdf" | "docx" | "xlsx";

export const filesApi = {
  upload(
    projectId: string,
    file: File,
    idempotencyKey: string,
    onProgress?: (progress: UploadProgress) => void,
  ): Promise<FileRegistrationResponse> {
    const formData = new FormData();
    formData.append("upload", file);
    return apiUpload(
      `/projects/${encodeURIComponent(projectId)}/files`,
      formData,
      { "Idempotency-Key": idempotencyKey },
      onProgress,
    );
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
};