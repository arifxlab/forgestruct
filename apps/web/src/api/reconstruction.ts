import type { components } from "@/api/generated/schema";
import { apiDownload, apiGet, apiPost, type ApiDownload } from "@/api/client";

export type ReconstructionProject = components["schemas"]["ReconstructionProjectResponse"];
export type ReconstructionProjectCreate = components["schemas"]["ReconstructionProjectCreate"];
export type ReconstructionJob = components["schemas"]["ReconstructionJobResponse"];
export type ReconstructionJobCreate = components["schemas"]["ReconstructionJobCreate"];
export type ReconstructionArtifacts = components["schemas"]["ReconstructionAnalysisArtifactsResponse"];
export type GeneratedProjectRevision = components["schemas"]["GeneratedProjectRevisionResponse"];
export type ReconstructionOutputPackage = components["schemas"]["OutputPackageResponse"];
export type ReconstructionValidationResult = components["schemas"]["GeneratedProjectValidationResultResponse"];
export type ReconstructionRepairAttempt = components["schemas"]["ReconstructionRepairAttemptResponse"];
export type ModernizationRun = components["schemas"]["ModernizationRunResponse"];
export type ModernizationRunCreate = components["schemas"]["ModernizationRunCreate"];
export type ModernizationPlan = components["schemas"]["ModernizationPlanResponse"];

function sessionPath(projectId: string, sessionId?: string): string {
  const projectPath = `/projects/${encodeURIComponent(projectId)}/reconstruction-projects`;
  return sessionId ? `${projectPath}/${encodeURIComponent(sessionId)}` : projectPath;
}

function jobPath(projectId: string, sessionId: string, jobId?: string): string {
  const path = `${sessionPath(projectId, sessionId)}/jobs`;
  return jobId ? `${path}/${encodeURIComponent(jobId)}` : path;
}

export const reconstructionApi = {
  sessions(projectId: string): Promise<ReconstructionProject[]> {
    return apiGet(sessionPath(projectId));
  },
  session(projectId: string, sessionId: string): Promise<ReconstructionProject> {
    return apiGet(sessionPath(projectId, sessionId));
  },
  createSession(projectId: string, request: ReconstructionProjectCreate): Promise<ReconstructionProject> {
    return apiPost(sessionPath(projectId), request);
  },
  jobs(projectId: string, sessionId: string): Promise<ReconstructionJob[]> {
    return apiGet(jobPath(projectId, sessionId));
  },
  job(projectId: string, sessionId: string, jobId: string): Promise<ReconstructionJob> {
    return apiGet(jobPath(projectId, sessionId, jobId));
  },
  createJob(
    projectId: string,
    sessionId: string,
    request: ReconstructionJobCreate,
  ): Promise<ReconstructionJob> {
    return apiPost(jobPath(projectId, sessionId), request);
  },
  cancelJob(projectId: string, sessionId: string, jobId: string): Promise<ReconstructionJob> {
    return apiPost(`${jobPath(projectId, sessionId, jobId)}/cancel`);
  },
  retryJob(projectId: string, sessionId: string, jobId: string): Promise<ReconstructionJob> {
    return apiPost(`${jobPath(projectId, sessionId, jobId)}/retry`);
  },
  validationResults(projectId: string, sessionId: string, jobId: string): Promise<ReconstructionValidationResult[]> {
    return apiGet(`${jobPath(projectId, sessionId, jobId)}/validation-results`);
  },
  repairAttempts(projectId: string, sessionId: string, jobId: string): Promise<ReconstructionRepairAttempt[]> {
    return apiGet(`${jobPath(projectId, sessionId, jobId)}/repair-attempts`);
  },
  artifacts(projectId: string, sessionId: string, jobId: string): Promise<ReconstructionArtifacts> {
    return apiGet(`${jobPath(projectId, sessionId, jobId)}/analysis`);
  },
  revisions(projectId: string, sessionId: string, jobId: string): Promise<GeneratedProjectRevision[]> {
    return apiGet(`${jobPath(projectId, sessionId, jobId)}/generated-revisions`);
  },
  outputPackages(projectId: string, sessionId: string, jobId: string): Promise<ReconstructionOutputPackage[]> {
    return apiGet(`${jobPath(projectId, sessionId, jobId)}/output-packages`);
  },
  downloadRevision(
    projectId: string,
    sessionId: string,
    jobId: string,
    revisionId: string,
  ): Promise<ApiDownload> {
    return apiDownload(
      `${jobPath(projectId, sessionId, jobId)}/generated-revisions/${encodeURIComponent(revisionId)}/archive`,
      "application/zip",
    );
  },
  downloadPackage(
    projectId: string,
    sessionId: string,
    jobId: string,
    packageId: string,
  ): Promise<ApiDownload> {
    return apiDownload(
      `${jobPath(projectId, sessionId, jobId)}/output-packages/${encodeURIComponent(packageId)}/archive`,
      "application/zip",
    );
  },
};

export const modernizationApi = {
  runs(projectId: string): Promise<ModernizationRun[]> {
    return apiGet(`/projects/${encodeURIComponent(projectId)}/modernization-runs`);
  },
  run(projectId: string, runId: string): Promise<ModernizationRun> {
    return apiGet(`/projects/${encodeURIComponent(projectId)}/modernization-runs/${encodeURIComponent(runId)}`);
  },
  start(projectId: string, request: ModernizationRunCreate): Promise<ModernizationRun> {
    return apiPost(`/projects/${encodeURIComponent(projectId)}/modernization-runs`, request);
  },
  cancel(projectId: string, runId: string): Promise<ModernizationRun> {
    return apiPost(
      `/projects/${encodeURIComponent(projectId)}/modernization-runs/${encodeURIComponent(runId)}/cancel`,
    );
  },
  plan(projectId: string, runId: string): Promise<ModernizationPlan> {
    return apiGet(
      `/projects/${encodeURIComponent(projectId)}/modernization-runs/${encodeURIComponent(runId)}/plan`,
    );
  },
};