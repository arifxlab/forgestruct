import type { components } from "@/api/generated/schema";
import { apiGet, apiPost } from "@/api/client";

export type Registration = components["schemas"]["FileRegistrationStatusResponse"];
export type RegistrationStatus = components["schemas"]["FileRegistrationStatus"];
export type RegistrationPage = components["schemas"]["FileRegistrationPageResponse"];
export type RegistrationEvent = components["schemas"]["RegistrationEventResponse"];
export type Batch = components["schemas"]["BatchResponse"];
export type BatchPage = components["schemas"]["BatchPageResponse"];
export type BatchSourceType = components["schemas"]["IngestionSourceType"];
export type StorageFindingPage = components["schemas"]["StorageFindingPageResponse"];

export type RegistrationAction = "retry" | "discard";
/** One project, or every project for a platform operator. */
export type RegistrationScope = { projectId: string } | "platform";

export interface RegistrationFilters {
  statuses?: readonly RegistrationStatus[];
  batchId?: string;
  offset?: number;
}

export const REGISTRATION_PAGE_SIZE = 25;

function registrationsPath(scope: RegistrationScope): string {
  return scope === "platform"
    ? "/platform/file-registrations"
    : `/projects/${encodeURIComponent(scope.projectId)}/file-registrations`;
}

function batchesPath(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/ingestion-batches`;
}

export const registrationsApi = {
  list(scope: RegistrationScope, filters: RegistrationFilters = {}): Promise<RegistrationPage> {
    const query = new URLSearchParams({
      limit: String(REGISTRATION_PAGE_SIZE),
      offset: String(filters.offset ?? 0),
    });
    for (const status of filters.statuses ?? []) query.append("status", status);
    if (filters.batchId) query.set("ingestion_batch_id", filters.batchId);
    return apiGet(`${registrationsPath(scope)}?${query.toString()}`);
  },
  events(projectId: string, registrationId: string): Promise<RegistrationEvent[]> {
    return apiGet(
      `${registrationsPath({ projectId })}/${encodeURIComponent(registrationId)}/events`,
    );
  },
  act(
    scope: RegistrationScope,
    registrationId: string,
    action: RegistrationAction,
    reason: string,
  ): Promise<Registration> {
    return apiPost(
      `${registrationsPath(scope)}/${encodeURIComponent(registrationId)}/${action}`,
      { reason: reason.trim() || null },
    );
  },
};

export const batchesApi = {
  create(
    projectId: string,
    sourceType: BatchSourceType,
    name: string | null,
    expectedFileCount: number,
  ): Promise<Batch> {
    return apiPost(batchesPath(projectId), {
      source_type: sourceType,
      name,
      expected_file_count: expectedFileCount,
    });
  },
  list(projectId: string): Promise<BatchPage> {
    return apiGet(batchesPath(projectId));
  },
  get(projectId: string, batchId: string): Promise<Batch> {
    return apiGet(`${batchesPath(projectId)}/${encodeURIComponent(batchId)}`);
  },
  close(projectId: string, batchId: string, action: "complete" | "cancel"): Promise<Batch> {
    return apiPost(`${batchesPath(projectId)}/${encodeURIComponent(batchId)}/${action}`);
  },
};

export const storageFindingsApi = {
  list(offset = 0): Promise<StorageFindingPage> {
    return apiGet(`/platform/storage/findings?limit=25&offset=${offset}`);
  },
};
