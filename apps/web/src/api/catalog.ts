import type { components } from "@/api/generated/schema";
import { apiGet, apiPost, apiRequest } from "@/api/client";

export type WorkspaceListResponse = components["schemas"]["WorkspaceListResponse"];
export type ProjectListResponse = components["schemas"]["ProjectListResponse"];
export type ProjectSummary = components["schemas"]["ProjectSummary"];
export type ProjectFilePageResponse = components["schemas"]["ProjectFilePageResponse"];
export type ProcessingOperation = components["schemas"]["ProcessingOperationResponse"];

export interface ProjectCreateRequest {
  name: string;
  description: string | null;
}

export interface FileCursor {
  after_created_at: string;
  after_id: string;
}

export const catalogApi = {
  workspaces(): Promise<WorkspaceListResponse> {
    return apiGet("/workspaces");
  },
  projects(workspaceId: string): Promise<ProjectListResponse> {
    return apiGet(`/workspaces/${encodeURIComponent(workspaceId)}/projects`);
  },
  createProject(workspaceId: string, request: ProjectCreateRequest): Promise<ProjectSummary> {
    return apiPost(
      `/workspaces/${encodeURIComponent(workspaceId)}/projects`,
      request,
    );
  },
  deleteProject(projectId: string): Promise<ProcessingOperation> {
    return apiRequest(`/projects/${encodeURIComponent(projectId)}`, { method: "DELETE" });
  },
  projectFiles(
    projectId: string,
    limit = 100,
    cursor: FileCursor | null = null,
  ): Promise<ProjectFilePageResponse> {
    const query = new URLSearchParams({ limit: String(limit) });
    if (cursor) {
      query.set("after_created_at", cursor.after_created_at);
      query.set("after_id", cursor.after_id);
    }
    return apiGet(`/projects/${encodeURIComponent(projectId)}/files?${query.toString()}`);
  },
};