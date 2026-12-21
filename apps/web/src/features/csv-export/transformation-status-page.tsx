import { useMutation, useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";

import { transformationsApi } from "@/api/transformations";
import { ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { getOperationPollInterval } from "@/features/processing/polling";
import { saveCsvDownload } from "@/features/csv-export/download";

function safeTransformationOptions(
  options: Record<string, unknown>,
): Record<string, string | boolean> {
  const safeOptions: Record<string, string | boolean> = {};
  for (const [key, value] of Object.entries(options)) {
    if (typeof value === "string" || typeof value === "boolean") {
      safeOptions[key] = value;
    }
  }
  return safeOptions;
}

export function TransformationStatusPage() {
  const { workspaceId = "", projectId = "", fileAssetId = "", transformationId = "" } = useParams();
  const navigate = useNavigate();
  const transformation = useQuery({
    queryKey: ["transformation", fileAssetId, transformationId],
    queryFn: () => transformationsApi.registeredStatus(fileAssetId, transformationId),
    enabled: Boolean(fileAssetId && transformationId),
    refetchInterval: (query) =>
      getOperationPollInterval(query.state.data?.processing_operation_status),
  });
  const data = transformation.data;
  const status = data?.processing_operation_status;
  const isFailure = status === "failed" || status === "needs_attention";
  const canDownload = Boolean(
    status === "completed" &&
    data?.output_file_asset_id &&
    data.output_file_asset?.status === "available" &&
    data.output_file_asset.declared_media_type,
  );
  const download = useMutation({
    mutationFn: () =>
      transformationsApi.downloadRegistered(
        fileAssetId,
        transformationId,
        data?.output_file_asset?.declared_media_type ?? undefined,
      ),
    onSuccess: saveCsvDownload,
  });
  const retryTransformation = useMutation({
    mutationFn: (idempotencyKey: string) => {
      if (!data) {
        throw new Error("Transformation details are unavailable.");
      }
      return transformationsApi.createRegistered(
        fileAssetId,
        {
          transformation_identifier: data.transformation_identifier,
          worksheet_id: data.worksheet_id,
          options: safeTransformationOptions(data.transformation_options),
        },
        idempotencyKey,
      );
    },
    onSuccess: (response) => {
      navigate(
        `/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/transformations/${response.id}`,
      );
    },
  });
  const targetFormat = data?.transformation_identifier.split("-to-")[1]?.toUpperCase();

  return (
    <section className="mx-auto max-w-2xl space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">
          {targetFormat ?? "File"} transformation
        </h1>
        <p className="mt-1 break-all text-sm text-muted-foreground">Transformation: {transformationId}</p>
      </div>
      {transformation.isPending && <LoadingState label="Checking transformation status…" />}
      {transformation.isError && <ErrorState error={transformation.error} onRetry={transformation.refetch} />}
      {data && (
        <div className={isFailure
          ? "space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-5"
          : "space-y-3 rounded-lg border border-border bg-card p-5"}
        >
          {data.worksheet_name && (
            <p className="font-medium text-foreground">Worksheet: {data.worksheet_name}</p>
          )}
          <p className="text-sm capitalize text-muted-foreground">Status: {status?.replaceAll("_", " ")}</p>
          <p className="text-sm text-muted-foreground">Attempt {data.processing_operation_attempt_count}</p>
          {isFailure && data.processing_operation_last_error_code && (
            <p className="text-sm text-destructive">
              Failure code: {data.processing_operation_last_error_code}
            </p>
          )}
          {data.output_file_asset && (
            <p className="break-all text-sm text-muted-foreground">
              Output: {data.output_file_asset.original_filename} · {data.output_file_asset.size_bytes.toLocaleString()} bytes
            </p>
          )}
          {status && getOperationPollInterval(status) !== false && (
            <p className="text-xs text-muted-foreground" role="status">Status refreshes automatically while active.</p>
          )}
          {status === "completed" && !canDownload && (
            <p className="text-sm text-muted-foreground" role="status">
              The transformed output is not available for download yet.
            </p>
          )}
          {isFailure && (
            <Button
              disabled={retryTransformation.isPending}
              onClick={() => retryTransformation.mutate(crypto.randomUUID())}
              type="button"
              variant="outline"
            >
              {retryTransformation.isPending ? "Retrying…" : "Retry transformation"}
            </Button>
          )}
          <Button
            disabled={!canDownload || download.isPending}
            onClick={() => download.mutate()}
            type="button"
          >
            {download.isPending ? "Preparing download…" : "Download transformed file"}
          </Button>
          {download.isError && <ErrorState error={download.error} onRetry={() => download.mutate()} />}
          {retryTransformation.isError && (
            <ErrorState
              error={retryTransformation.error}
              onRetry={() => {
                if (retryTransformation.variables) {
                  retryTransformation.mutate(retryTransformation.variables);
                }
              }}
            />
          )}
        </div>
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