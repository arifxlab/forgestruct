import { useQuery } from "@tanstack/react-query";
import { Link, useLocation, useParams } from "react-router-dom";

import { filesApi } from "@/api/files";
import { ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { getOperationPollInterval } from "@/features/processing/polling";

export function FilePurgeStatusPage() {
  const { workspaceId = "", projectId = "", operationId = "" } = useParams();
  const location = useLocation();
  const trackingNotPersisted =
    typeof location.state === "object" &&
    location.state !== null &&
    "trackingPersisted" in location.state &&
    location.state.trackingPersisted === false;
  const operation = useQuery({
    queryKey: ["file-purge-operation", operationId],
    queryFn: () => filesApi.filePurgeStatus(operationId),
    enabled: Boolean(operationId),
    refetchInterval: (query) => getOperationPollInterval(query.state.data?.status),
  });
  const status = operation.data?.status;
  const isFailure = status === "failed" || status === "needs_attention";
  const statusLabel = status === "pending"
    ? "Pending"
    : status === "processing"
      ? "Processing"
      : status === "retry_wait"
        ? "Waiting to retry"
        : status === "completed"
          ? "Completed"
          : status === "failed"
            ? "Failed"
            : status === "needs_attention"
              ? "Needs attention"
              : "Unknown";

  return (
    <section className="mx-auto max-w-2xl space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">File deletion</h1>
        <p className="mt-1 break-all text-sm text-muted-foreground">Purge operation: {operationId}</p>
      </div>
      {trackingNotPersisted && (
        <p className="rounded-md border border-border bg-muted p-3 text-sm text-muted-foreground" role="status">
          This browser could not save a recent-status link. Bookmark this page to revisit the purge status.
        </p>
      )}
      {operation.isPending && <LoadingState label="Checking deletion status…" />}
      {operation.isError && <ErrorState error={operation.error} onRetry={operation.refetch} />}
      {operation.data && operation.data.operation_type !== "file_purge" && (
        <p className="rounded-md border border-destructive/40 bg-destructive/5 p-4 text-sm text-destructive" role="alert">
          This operation is not a file purge operation.
        </p>
      )}
      {operation.data?.operation_type === "file_purge" && (
        <div className={isFailure
          ? "space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-5"
          : "space-y-3 rounded-lg border border-border bg-card p-5"}
        >
          <p className="text-sm capitalize text-muted-foreground">Status: {statusLabel}</p>
          <p className="text-sm text-muted-foreground">Attempt {operation.data.attempt_count}</p>
          {status === "completed" && (
            <p className="text-sm text-primary" role="status">
              Stored file content and derived data have been removed.
            </p>
          )}
          {status && status !== "completed" && !isFailure && (
            <p className="text-sm text-muted-foreground" role="status">
              File access was removed immediately. Physical cleanup is still in progress.
            </p>
          )}
          {isFailure && (
            <p className="text-sm text-destructive" role="alert">
              Purge did not complete and requires attention. The file remains inaccessible while cleanup is unresolved.
            </p>
          )}
          {isFailure && operation.data.last_error_code && (
            <p className="text-sm text-destructive">Failure code: {operation.data.last_error_code}</p>
          )}
          {status && getOperationPollInterval(status) !== false && (
            <p className="text-xs text-muted-foreground" role="status">
              Status refreshes automatically while the purge is active.
            </p>
          )}
        </div>
      )}
      <Button
        disabled={operation.isFetching}
        onClick={() => void operation.refetch()}
        type="button"
        variant="outline"
      >
        {operation.isFetching ? "Refreshing…" : "Refresh status"}
      </Button>
      <Link
        className="block text-sm font-medium text-primary underline-offset-4 hover:underline"
        to={`/workspaces/${workspaceId}/projects/${projectId}/files`}
      >
        Back to project files
      </Link>
    </section>
  );
}