import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import {
  modernizationApi,
  reconstructionApi,
  type ModernizationRun,
  type ReconstructionJob,
} from "@/api/reconstruction";
import { useAuth } from "@/auth/auth-context";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { OperationStatus } from "@/components/operation-status";
import { Input } from "@/components/ui/input";
import { OperationsDashboardPage } from "@/features/operations/operations-dashboard-page";
import { loadProjectScopes } from "@/features/projects/project-scope-picker";

interface AccessibleOperationScope {
  workspaceId: string;
  workspaceName: string;
  projectId: string;
  projectName: string;
}

interface AccessibleReconstructionJob extends AccessibleOperationScope {
  kind: "reconstruction";
  sessionId: string;
  sessionName: string;
  job: ReconstructionJob;
}

interface AccessibleModernizationRun extends AccessibleOperationScope {
  kind: "modernization";
  run: ModernizationRun;
}

type AccessibleOperation = AccessibleReconstructionJob | AccessibleModernizationRun;

interface AccessibleOperationsResult {
  items: AccessibleOperation[];
  hasPartialData: boolean;
}

function label(value: string): string {
  return value.replaceAll("_", " ");
}

async function loadAccessibleOperations(): Promise<AccessibleOperationsResult> {
  const scopes = await loadProjectScopes();
  let successfulRequests = 0;
  let failedRequests = 0;
  let firstError: unknown;
  const items = (await Promise.all(scopes.map(async (scope): Promise<AccessibleOperation[]> => {
    const operationScope: AccessibleOperationScope = {
      workspaceId: scope.workspaceId,
      workspaceName: scope.workspaceName,
      projectId: scope.project.id,
      projectName: scope.project.name,
    };
    const [sessionsResult, modernizationRunsResult] = await Promise.allSettled([
      reconstructionApi.sessions(scope.project.id),
      modernizationApi.runs(scope.project.id),
    ] as const);
    const projectOperations: AccessibleOperation[] = [];

    if (sessionsResult.status === "fulfilled") {
      successfulRequests += 1;
      const jobResults = await Promise.allSettled(sessionsResult.value.map(async (session) => ({
        session,
        jobs: await reconstructionApi.jobs(scope.project.id, session.id),
      })));
      for (const result of jobResults) {
        if (result.status === "fulfilled") {
          successfulRequests += 1;
          projectOperations.push(...result.value.jobs.map((job) => ({
            ...operationScope,
            kind: "reconstruction" as const,
            sessionId: result.value.session.id,
            sessionName: result.value.session.display_name,
            job,
          })));
        } else {
          failedRequests += 1;
          firstError ??= result.reason;
        }
      }
    } else {
      failedRequests += 1;
      firstError ??= sessionsResult.reason;
    }

    if (modernizationRunsResult.status === "fulfilled") {
      successfulRequests += 1;
      projectOperations.push(...modernizationRunsResult.value.map((run) => ({
        ...operationScope,
        kind: "modernization" as const,
        run,
      })));
    } else {
      failedRequests += 1;
      firstError ??= modernizationRunsResult.reason;
    }

    return projectOperations;
  }))).flat();

  if (failedRequests > 0 && successfulRequests === 0) throw firstError;

  const uniqueItems = new Map<string, AccessibleOperation>();
  for (const item of items) {
    const id = item.kind === "reconstruction" ? item.job.id : item.run.id;
    uniqueItems.set(`${item.kind}:${id}`, item);
  }
  return {
    items: [...uniqueItems.values()].sort((left, right) => {
      const leftCreatedAt = left.kind === "reconstruction" ? left.job.created_at : left.run.created_at;
      const rightCreatedAt = right.kind === "reconstruction" ? right.job.created_at : right.run.created_at;
      return rightCreatedAt.localeCompare(leftCreatedAt);
    }),
    hasPartialData: failedRequests > 0,
  };
}

function isActive(operation: AccessibleOperation): boolean {
  const status = operation.kind === "reconstruction" ? operation.job.status : operation.run.status;
  return status === "queued" || status === "running";
}

export function JobsPage() {
  const { user } = useAuth();
  const [search, setSearch] = useState("");
  const jobs = useQuery({
    queryKey: ["jobs", user?.id],
    queryFn: loadAccessibleOperations,
    refetchInterval: (query) => query.state.data?.items.some(isActive) ? 10_000 : false,
  });
  const filteredJobs = (jobs.data?.items ?? []).filter((operation) => {
    const text = operation.kind === "reconstruction"
      ? `${operation.workspaceName} ${operation.projectName} ${operation.sessionName} ${operation.job.id} ${operation.job.status} ${operation.job.outcome ?? ""} ${operation.job.current_stage ?? ""}`
      : `${operation.workspaceName} ${operation.projectName} modernization ${operation.run.id} ${operation.run.status} ${operation.run.outcome ?? ""}`;
    return text
      .toLocaleLowerCase()
      .includes(search.trim().toLocaleLowerCase());
  });

  return (
    <section className="space-y-6">
      <header>
        <h2 className="text-2xl font-semibold tracking-tight">Jobs</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Project-authorized processing, reconstruction, and modernization operations and their backend-reported state.
        </p>
      </header>
      <section aria-labelledby="reconstruction-jobs-heading" className="space-y-4">
        <div>
          <h3 className="text-lg font-semibold" id="reconstruction-jobs-heading">Project operations</h3>
          <p className="mt-1 text-sm text-muted-foreground">
            Reconstruction jobs and modernization analyses are loaded through each accessible project; active work refreshes automatically.
          </p>
        </div>
        {jobs.data && jobs.data.items.length > 0 && (
          <div className="max-w-md space-y-2">
            <label className="text-sm font-medium" htmlFor="job-search">Search runs</label>
            <Input
              autoComplete="off"
              id="job-search"
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Project, session, status, or operation ID"
              type="search"
              value={search}
            />
          </div>
        )}
        {jobs.isPending && <LoadingState label="Loading accessible project operations…" />}
        {jobs.isError && <ErrorState error={jobs.error} onRetry={() => void jobs.refetch()} />}
        {jobs.data?.hasPartialData && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-border bg-muted p-3 text-sm" role="status">
            <span>Some project operations could not be loaded. The results may be incomplete.</span>
            <button className="font-medium text-primary underline-offset-4 hover:underline focus-visible:ring-2 focus-visible:ring-ring" onClick={() => void jobs.refetch()} type="button">
              Retry loading
            </button>
          </div>
        )}
        {jobs.data?.items.length === 0 && (
          <EmptyState>No processing, reconstruction, or modernization operations are available in your accessible projects yet.</EmptyState>
        )}
        {jobs.data && jobs.data.items.length > 0 && filteredJobs.length === 0 && <EmptyState>No operations match this search.</EmptyState>}
        {filteredJobs.length > 0 && (
          <ul className="divide-y divide-border rounded-lg border border-border bg-card">
            {filteredJobs.map((operation) => {
              const operationId = operation.kind === "reconstruction" ? operation.job.id : operation.run.id;
              const status = operation.kind === "reconstruction" ? operation.job.status : operation.run.status;
              const outcome = operation.kind === "reconstruction" ? operation.job.outcome : operation.run.outcome;
              const updatedAt = operation.kind === "reconstruction" ? operation.job.updated_at : operation.run.updated_at;
              const operationPath = operation.kind === "reconstruction"
                ? `/workspaces/${operation.workspaceId}/projects/${operation.projectId}/reconstruction/${operation.sessionId}/jobs/${operation.job.id}`
                : `/workspaces/${operation.workspaceId}/projects/${operation.projectId}/reconstruction/${operation.run.reconstruction_project_id}/jobs/${operation.run.reconstruction_job_id}?modernizationRunId=${encodeURIComponent(operation.run.id)}`;

              return (
                <li className="flex min-w-0 flex-wrap items-center justify-between gap-3 p-4" key={`${operation.kind}:${operationId}`}>
                  <div className="min-w-0 flex-1">
                    <Link className="break-all font-mono text-sm font-medium underline-offset-4 hover:underline" to={operationPath}>
                      {operation.kind === "modernization" ? `Modernization ${operationId}` : operationId}
                    </Link>
                    <p className="mt-1 min-w-0 break-words text-sm text-muted-foreground">
                      <Link className="underline-offset-4 hover:underline" to={`/workspaces/${operation.workspaceId}/projects/${operation.projectId}`}>
                        {operation.projectName}
                      </Link>
                      {` · ${operation.workspaceName}`}
                      {operation.kind === "reconstruction" && ` · ${operation.sessionName}`}
                    </p>
                    <p className="mt-1 text-xs capitalize text-muted-foreground">
                      {operation.kind === "reconstruction"
                        ? `${label(operation.job.reconstruction_mode)}${operation.job.current_stage ? ` · ${label(operation.job.current_stage)}` : ""}`
                        : "Modernization analysis"}
                      {` · updated ${new Date(updatedAt).toLocaleString()}`}
                    </p>
                  </div>
                  <OperationStatus outcome={outcome} status={status} />
                </li>
              );
            })}
          </ul>
        )}
      </section>
      {user?.is_platform_operator ? (
        <OperationsDashboardPage />
      ) : (
        <p className="rounded-md border border-border bg-muted p-4 text-sm text-muted-foreground">
          File registration and processing history is available from each file’s activity page. The application-wide processing queue and retry/recovery controls are restricted to platform operators.
        </p>
      )}
    </section>
  );
}