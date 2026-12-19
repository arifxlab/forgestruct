import { useQuery } from "@tanstack/react-query";
import { Link, useLocation, useParams } from "react-router-dom";

import { filesApi } from "@/api/files";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { getOperationPollInterval } from "@/features/processing/polling";
import { getProcessingFailureGuidance } from "@/features/processing/failure-guidance";
import { loadProjectScopes } from "@/features/projects/project-scope-picker";

interface NavigationState {
  workspaceId?: string;
  projectId?: string;
  projectName?: string;
}

function label(value: string): string {
  return value.replaceAll("_", " ");
}

export function ProcessingOperationPage() {
  const { operationId = "" } = useParams();
  const location = useLocation();
  const navigationState = location.state as NavigationState | null;
  const operation = useQuery({
    queryKey: ["processing-operation", operationId],
    queryFn: () => filesApi.processingStatus(operationId),
    enabled: Boolean(operationId),
    refetchInterval: (query) => getOperationPollInterval(query.state.data?.status),
  });
  const scopes = useQuery({
    queryKey: ["project-scopes"],
    queryFn: () => loadProjectScopes(),
    enabled: Boolean(operation.data?.project_id),
  });
  const projectScope = scopes.data?.find(({ project }) => project.id === operation.data?.project_id);
  const fallbackWorkspaceId = navigationState?.projectId === operation.data?.project_id
    ? navigationState?.workspaceId
    : undefined;
  const workspaceId = projectScope?.workspaceId ?? fallbackWorkspaceId;
  const status = operation.data?.status;
  const failed = status === "failed" || status === "needs_attention";

  if (!operationId) return <EmptyState>No operation was selected.</EmptyState>;

  return (
    <section className="mx-auto max-w-3xl space-y-5">
      <Link className="text-sm font-medium text-muted-foreground underline-offset-4 hover:underline" to="/jobs">
        ← Jobs
      </Link>
      <header>
        <h2 className="text-2xl font-semibold tracking-tight">Operation status</h2>
        <p className="mt-1 break-all font-mono text-xs text-muted-foreground">{operationId}</p>
      </header>
      {operation.isPending && <LoadingState label="Checking operation status…" />}
      {operation.isError && <ErrorState error={operation.error} onRetry={() => void operation.refetch()} />}
      {operation.data && (
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <CardTitle className="capitalize">{label(operation.data.operation_type)}</CardTitle>
              <Badge variant={failed ? "warning" : status === "completed" ? "success" : "outline"}>
                {label(status ?? "unknown")}
              </Badge>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <dl className="grid gap-3 text-sm sm:grid-cols-2">
              <div><dt className="text-muted-foreground">Attempt count</dt><dd className="mt-1">{operation.data.attempt_count}</dd></div>
              <div><dt className="text-muted-foreground">Created</dt><dd className="mt-1">{new Date(operation.data.created_at).toLocaleString()}</dd></div>
              <div><dt className="text-muted-foreground">Last updated</dt><dd className="mt-1">{new Date(operation.data.updated_at).toLocaleString()}</dd></div>
              {operation.data.project_id && <div><dt className="text-muted-foreground">Project ID</dt><dd className="mt-1 break-all font-mono text-xs">{operation.data.project_id}</dd></div>}
              {operation.data.file_asset_id && <div><dt className="text-muted-foreground">File asset ID</dt><dd className="mt-1 break-all font-mono text-xs">{operation.data.file_asset_id}</dd></div>}
              {operation.data.reconstruction_job_id && <div><dt className="text-muted-foreground">Reconstruction job ID</dt><dd className="mt-1 break-all font-mono text-xs">{operation.data.reconstruction_job_id}</dd></div>}
            </dl>
            {failed && operation.data.last_error_code && (
              <div className="space-y-2 rounded-md border border-destructive/40 bg-destructive/5 p-3" role="alert">
                <p className="text-sm font-medium text-destructive">Failure code: {operation.data.last_error_code}</p>
                <p className="text-sm text-destructive">{getProcessingFailureGuidance(operation.data.last_error_code)}</p>
              </div>
            )}
            {status && getOperationPollInterval(status) !== false && (
              <p className="text-xs text-muted-foreground" role="status">Status refreshes automatically while the operation is active.</p>
            )}
            {workspaceId && operation.data.project_id && (
              <Link
                className="inline-flex min-h-10 items-center text-sm font-medium text-primary underline-offset-4 hover:underline"
                to={`/workspaces/${workspaceId}/projects/${operation.data.project_id}`}
              >
                Open {projectScope?.project.name ?? navigationState?.projectName ?? "project"}
              </Link>
            )}
            {workspaceId && operation.data.project_id && operation.data.file_asset_id && (
              <Link
                className="ml-4 inline-flex min-h-10 items-center text-sm font-medium text-primary underline-offset-4 hover:underline"
                to={`/workspaces/${workspaceId}/projects/${operation.data.project_id}/files/${operation.data.file_asset_id}/activity`}
              >
                View file activity
              </Link>
            )}
            {scopes.isError && <p className="text-xs text-muted-foreground">Project navigation is unavailable right now.</p>}
          </CardContent>
        </Card>
      )}
    </section>
  );
}