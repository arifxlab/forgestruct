import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { ApiError } from "@/api/client";
import { filesApi } from "@/api/files";
import { ErrorState, LoadingState } from "@/components/feedback";
import { getOperationPollInterval } from "@/features/processing/polling";

export function RegistrationStatusPage() {
  const { workspaceId = "", projectId = "", operationId = "" } = useParams();
  const queryClient = useQueryClient();
  const registration = useQuery({
    queryKey: ["file-registration", projectId, operationId],
    queryFn: () => filesApi.registrationStatus(projectId, operationId),
    enabled: Boolean(projectId && operationId),
    refetchInterval: (query) => getOperationPollInterval(query.state.data?.status),
  });

  useEffect(() => {
    if (registration.data?.status === "completed") {
      void queryClient.invalidateQueries({ queryKey: ["project-files", projectId] });
    }
  }, [projectId, queryClient, registration.data?.status]);

  const status = registration.data?.status;
  const isFailure = status === "failed" || status === "needs_attention";

  return (
    <section className="mx-auto max-w-2xl space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">File registration</h1>
        <p className="mt-1 text-sm text-muted-foreground">Registration operation: {operationId}</p>
      </div>
      {registration.isPending && <LoadingState label="Checking registration status…" />}
      {registration.isError && <ErrorState error={registration.error} onRetry={registration.refetch} />}
      {registration.data && (
        <div className={isFailure
          ? "space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-5"
          : "space-y-3 rounded-lg border border-border bg-card p-5"}
        >
          <p className="font-medium text-foreground">{registration.data.original_filename}</p>
          <p className="text-sm capitalize text-muted-foreground">Status: {status?.replaceAll("_", " ")}</p>
          <p className="text-sm text-muted-foreground">Attempt {registration.data.attempt_count}</p>
          {isFailure && registration.data.last_error_code && (
            <p className="text-sm text-destructive">Failure code: {registration.data.last_error_code}</p>
          )}
          {status && getOperationPollInterval(status) !== false && (
            <p className="text-xs text-muted-foreground" role="status">Status refreshes automatically while active.</p>
          )}
          {registration.error instanceof ApiError && registration.error.requestId && (
            <p className="text-xs text-muted-foreground">Request ID: {registration.error.requestId}</p>
          )}
        </div>
      )}
      {status === "completed" && (
        <p className="text-sm text-primary" role="status">
          Registration completed. The project file list has been refreshed.
        </p>
      )}
      <Link
        className="inline-flex text-sm font-medium text-primary underline-offset-4 hover:underline"
        to={`/workspaces/${workspaceId}/projects/${projectId}/files`}
      >
        Back to project files
      </Link>
    </section>
  );
}