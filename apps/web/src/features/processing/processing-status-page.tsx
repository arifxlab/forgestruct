import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { filesApi } from "@/api/files";
import { ErrorState, LoadingState } from "@/components/feedback";
import { getOperationPollInterval } from "@/features/processing/polling";
import { getProcessingFailureGuidance } from "@/features/processing/failure-guidance";

export function ProcessingStatusPage() {
  const {
    workspaceId = "",
    projectId = "",
    fileAssetId = "",
    operationId = "",
  } = useParams();
  const operation = useQuery({
    queryKey: ["processing-operation", operationId],
    queryFn: () => filesApi.processingStatus(operationId),
    enabled: Boolean(operationId),
    refetchInterval: (query) => getOperationPollInterval(query.state.data?.status),
  });
  const status = operation.data?.status;
  const isFailure = status === "failed" || status === "needs_attention";
  const extractionKind = operation.data?.operation_type === "pdf_extraction"
    ? "pdf"
    : operation.data?.operation_type === "docx_extraction"
      ? "docx"
      : operation.data?.operation_type === "xlsx_extraction"
        ? "xlsx"
        : operation.data?.operation_type === "csv_extraction"
          ? "csv"
          : operation.data?.operation_type === "txt_extraction"
            ? "txt"
            : null;

  return (
    <section className="mx-auto max-w-2xl space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">File processing</h1>
        <p className="mt-1 break-all text-sm text-muted-foreground">Operation: {operationId}</p>
      </div>
      {operation.isPending && <LoadingState label="Checking processing status…" />}
      {operation.isError && <ErrorState error={operation.error} onRetry={operation.refetch} />}
      {operation.data && (
        <div className={isFailure
          ? "space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-5"
          : "space-y-3 rounded-lg border border-border bg-card p-5"}
        >
          <p className="font-medium capitalize text-foreground">
            {operation.data.operation_type.replaceAll("_", " ")}
          </p>
          <p className="text-sm capitalize text-muted-foreground">Status: {status?.replaceAll("_", " ")}</p>
          <p className="text-sm text-muted-foreground">Attempt {operation.data.attempt_count}</p>
          {isFailure && operation.data.last_error_code && (
            <div className="space-y-2">
              <p className="text-sm text-destructive">Failure code: {operation.data.last_error_code}</p>
              <p className="text-sm text-destructive">{getProcessingFailureGuidance(operation.data.last_error_code)}</p>
            </div>
          )}
          {status && getOperationPollInterval(status) !== false && (
            <p className="text-xs text-muted-foreground" role="status">Status refreshes automatically while active.</p>
          )}
        </div>
      )}
      {status === "completed" && extractionKind && (
        <Link
          className="inline-flex text-sm font-medium text-primary underline-offset-4 hover:underline"
          to={`/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/extractions/${extractionKind}`}
        >
          {extractionKind === "csv"
            ? "View extracted rows"
            : extractionKind === "txt"
              ? "View extracted text"
              : "View extraction results"}
        </Link>
      )}
      <Link
        className="inline-flex text-sm font-medium text-primary underline-offset-4 hover:underline"
        to={`/workspaces/${workspaceId}/projects/${projectId}/files`}
        state={{ fileAssetId }}
      >
        Back to project files
      </Link>
    </section>
  );
}