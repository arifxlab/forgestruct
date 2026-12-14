import { apiGet, apiPost } from "@/api/client";

export type WorkerOperationStatus =
  | "pending"
  | "processing"
  | "retry_wait"
  | "completed"
  | "failed"
  | "needs_attention"
  | "cancelled";

export type WorkerOperationType =
  | "pdf_extraction"
  | "docx_extraction"
  | "xlsx_extraction"
  | "xlsx_csv_transformation"
  | "csv_extraction"
  | "txt_extraction"
  | "file_purge";

export interface WorkerOperation {
  id: string;
  file_asset_id: string;
  project_id: string;
  workspace_id: string;
  operation_type: WorkerOperationType;
  status: WorkerOperationStatus;
  attempt_count: number;
  lease_generation: number;
  lease_expires_at: string | null;
  next_attempt_at: string | null;
  last_attempt_started_at: string | null;
  last_attempt_finished_at: string | null;
  last_error_code: string | null;
  last_error: string | null;
  recovery_count: number;
  last_recovered_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkerDashboard {
  counts: Record<WorkerOperationStatus, number>;
  pending_count: number;
  processing_count: number;
  oldest_pending_age_seconds: number | null;
  expired_lease_count: number;
  recent_failures: Array<{
    id: string;
    file_asset_id: string;
    operation_type: WorkerOperationType;
    status: "failed" | "needs_attention";
    attempt_count: number;
    last_error_code: string | null;
    last_error: string | null;
    updated_at: string;
  }>;
}

export interface WorkerOperationPage {
  items: WorkerOperation[];
  total: number;
  limit: number;
  offset: number;
}

export interface WorkerOperationAction {
  operation_id: string;
  outcome: string;
  status: WorkerOperationStatus;
  next_attempt_at: string | null;
  lease_generation: number | null;
}

export interface WorkerOperationFilters {
  status?: WorkerOperationStatus;
  operation_type?: WorkerOperationType;
}

const basePath = "/platform/processing-operations";

export const workerOperationsApi = {
  dashboard(): Promise<WorkerDashboard> {
    return apiGet(`${basePath}/dashboard`);
  },
  list(filters: WorkerOperationFilters = {}, offset = 0): Promise<WorkerOperationPage> {
    const query = new URLSearchParams({ limit: "50", offset: String(offset) });
    if (filters.status) query.set("status", filters.status);
    if (filters.operation_type) query.set("operation_type", filters.operation_type);
    return apiGet(`${basePath}?${query.toString()}`);
  },
  details(operationId: string): Promise<WorkerOperation> {
    return apiGet(`${basePath}/${encodeURIComponent(operationId)}`);
  },
  retry(operationId: string): Promise<WorkerOperationAction> {
    return apiPost(`${basePath}/${encodeURIComponent(operationId)}/retry`);
  },
  recover(operationId: string): Promise<WorkerOperationAction> {
    return apiPost(`${basePath}/${encodeURIComponent(operationId)}/recover`);
  },
};