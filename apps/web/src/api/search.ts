import { apiPost } from "@/api/client";

export type ProjectSearchFormat = "pdf" | "docx" | "xlsx" | "csv";

export interface ProjectSearchRequest {
  query: string;
  format?: ProjectSearchFormat;
  limit?: number;
}

export interface ProjectSearchItem {
  file_id: string;
  file_name: string;
  format: ProjectSearchFormat;
  location: string;
  excerpt: string;
}

export interface ProjectSearchResponse {
  query: string;
  format: ProjectSearchFormat | null;
  limit: number;
  items: ProjectSearchItem[];
}

export const projectSearchApi = {
  search(projectId: string, request: ProjectSearchRequest): Promise<ProjectSearchResponse> {
    return apiPost(
      `/projects/${encodeURIComponent(projectId)}/search`,
      request,
    );
  },
};