import type { components } from "@/api/generated/schema";
import { apiGet, apiPost } from "@/api/client";

export type WorkerOperationStatus = components["schemas"]["ProcessingOperationStatus"];
export type WorkerOperationType = components["schemas"]["ProcessingOperationType"] | (string & {});
export type WorkerOperation = components["schemas"]["OperationItem"];

export interface WorkerDashboard {
  counts: Record<WorkerOperationStatus, number>;
  pending_count: number;
  processing_count: number;
  oldest_pending_age_seconds: number | null;
  expired_lease_count: number;
  due_retry_count: number;
  oldest_due_retry_age_seconds: number | null;
  workers: ProcessingWorkerHealth;
  recent_failures: Array<{
    id: string;
    file_asset_id: string | null;
    project_id: string | null;
    operation_type: WorkerOperationType;
    status: "failed" | "needs_attention";
    attempt_count: number;
    last_error_code: string | null;
    last_error: string | null;
    updated_at: string;
  }>;
}

export interface ProcessingWorkerHealth {
  active_worker_count: number;
  stale_worker_count: number;
  state_counts: Record<"starting" | "ready" | "stopping" | "stopped", number>;
  by_type: Record<"registration" | "processing", {
    active_worker_count: number;
    stale_worker_count: number;
    state_counts: Record<"starting" | "ready" | "stopping" | "stopped", number>;
  }>;
  workers: Array<{
    worker_id: string;
    worker_type: "registration" | "processing";
    state: "starting" | "ready" | "stopping" | "stopped";
    started_at: string;
    heartbeat_at: string;
    stopped_at: string | null;
    heartbeat_age_seconds: number;
    is_stale: boolean;
    has_free_space: boolean | null;
    active_operation_count: number;
  }>;
}

export type WorkerOperationPage = components["schemas"]["OperationPage"];
export type WorkerOperationAction = components["schemas"]["OperationActionResponse"];

export type WorkerOperationEventPage = components["schemas"]["OperationEventPage"];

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
  events(operationId: string): Promise<WorkerOperationEventPage> {
    const query = new URLSearchParams({ operation_id: operationId });
    return apiGet(`${basePath}/events?${query.toString()}`);
  },
  retry(operationId: string, reason: string): Promise<WorkerOperationAction> {
    return apiPost(`${basePath}/${encodeURIComponent(operationId)}/retry`, {
      reason: reason.trim(),
    });
  },
  recover(operationId: string, reason: string): Promise<WorkerOperationAction> {
    return apiPost(`${basePath}/${encodeURIComponent(operationId)}/recover`, {
      reason: reason.trim(),
    });
  },
};