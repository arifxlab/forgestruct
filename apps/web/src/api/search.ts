import { apiPost } from "@/api/client";

export type ProjectSearchFormat = "pdf" | "docx" | "xlsx" | "csv" | "txt";

export interface ProjectSearchRequest {
  query: string;
  format?: ProjectSearchFormat;
  limit?: number;
  offset?: number;
}

export interface ProjectSearchItem {
  file_id: string;
  file_name: string;
  format: ProjectSearchFormat;
  location: string;
  excerpt: string;
  score: number;
  extractor_version: string | null;
  extracted_at: string | null;
}

export interface ProjectSearchResponse {
  query: string;
  format: ProjectSearchFormat | null;
  limit: number;
  offset: number;
  has_more: boolean;
  next_offset: number | null;
  items: ProjectSearchItem[];
}

export const projectSearchApi = {
  search(
    projectId: string,
    request: ProjectSearchRequest,
    signal?: AbortSignal,
  ): Promise<ProjectSearchResponse> {
    return apiPost(
      `/projects/${encodeURIComponent(projectId)}/search`,
      request,
      { signal },
    );
  },
};