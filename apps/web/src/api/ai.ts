import { apiGet, apiPost } from "@/api/client";

export type AIAnalysisKind = "file_intelligence" | "project_intelligence" | "reconstruction_plan";
export type AIAnalysisStatus =
  | "pending"
  | "processing"
  | "retry_wait"
  | "completed"
  | "failed"
  | "needs_attention"
  | "cancelled";

export interface AICapabilities {
  enabled: boolean;
  available: boolean;
  status: "disabled" | "available" | "unavailable";
  max_files_per_analysis: number;
  capabilities: AIAnalysisKind[];
}

export interface AIAnalysisSource {
  file_id: string;
  filename: string;
  sha256: string;
  ordinal: number;
}

export interface AIAnalysisEvidence {
  source_file_id: string;
  label: string;
}

export interface AIAnalysisFinding {
  title: string;
  details: string;
  classification: "observed_fact" | "inference";
  confidence: number;
  evidence: AIAnalysisEvidence[];
}

export interface AIAnalysisRecommendation {
  title: string;
  details: string;
  confidence: number;
  evidence: AIAnalysisEvidence[];
}

export interface AIAnalysisResult {
  analysis_type: AIAnalysisKind;
  summary: string;
  findings: AIAnalysisFinding[];
  recommendations: AIAnalysisRecommendation[];
  limitations: string[];
}

export interface AIAnalysis {
  id: string;
  project_id: string;
  operation_id: string;
  analysis_type: AIAnalysisKind;
  status: AIAnalysisStatus;
  attempt_count: number;
  last_error_code: string | null;
  last_error: string | null;
  sources: AIAnalysisSource[];
  provider: string | null;
  model: string | null;
  result: AIAnalysisResult | null;
  usage: { input_tokens?: number; output_tokens?: number } | null;
  created_at: string;
  completed_at: string | null;
}

export interface AIAnalysisPage {
  items: AIAnalysis[];
  limit: number;
}

export interface AIAnalysisRequest {
  analysis_type: AIAnalysisKind;
  source_file_ids: string[];
}

export const aiApi = {
  capabilities(): Promise<AICapabilities> {
    return apiGet("/ai/capabilities");
  },
  list(projectId: string): Promise<AIAnalysisPage> {
    return apiGet(`/ai/projects/${encodeURIComponent(projectId)}/ai-analyses`);
  },
  submit(projectId: string, request: AIAnalysisRequest, idempotencyKey: string): Promise<AIAnalysis> {
    return apiPost(
      `/ai/projects/${encodeURIComponent(projectId)}/ai-analyses`,
      request,
      { headers: { "Idempotency-Key": idempotencyKey } },
    );
  },
};