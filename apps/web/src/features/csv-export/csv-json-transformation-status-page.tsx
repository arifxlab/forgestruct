import { useMutation, useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { useState } from "react";

import { transformationsApi } from "@/api/transformations";
import { ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { getOperationPollInterval } from "@/features/processing/polling";
import { saveCsvDownload } from "@/features/csv-export/download";

const JSON_PREVIEW_LIMIT = 10_000;

export function CsvJsonTransformationStatusPage() {
  const { workspaceId = "", projectId = "", fileAssetId = "", transformationId = "" } = useParams();
  const [preview, setPreview] = useState<string | null>(null);
  const transformation = useQuery({
    queryKey: ["csv-json-transformation", fileAssetId, transformationId],
    queryFn: () => transformationsApi.csvJsonStatus(fileAssetId, transformationId),
    enabled: Boolean(fileAssetId && transformationId),
    refetchInterval: (query) =>
      getOperationPollInterval(query.state.data?.processing_operation_status),
  });
  const previewOutput = useMutation({
    mutationFn: () => transformationsApi.downloadCsvJson(fileAssetId, transformationId),
    onSuccess: async (download) => {
      const text = await download.blob.text();
      setPreview(text.slice(0, JSON_PREVIEW_LIMIT));
    },
  });
  const downloadOutput = useMutation({
    mutationFn: () => transformationsApi.downloadCsvJson(fileAssetId, transformationId),
    onSuccess: saveCsvDownload,
  });

  const data = transformation.data;
  const status = data?.processing_operation_status;
  const isFailure = status === "failed" || status === "needs_attention";
  const canDownload = Boolean(
    status === "completed" &&
    data?.output_file_asset_id &&
    data.output_file_asset?.status === "available" &&
    data.output_file_asset.declared_media_type === "application/json",
  );

  return (
    <section className="mx-auto max-w-3xl space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">CSV to JSON transformation</h1>
        <p className="mt-1 break-all text-sm text-muted-foreground">Transformation: {transformationId}</p>
      </div>
      {transformation.isPending && <LoadingState label="Checking transformation status…" />}
      {transformation.isError && <ErrorState error={transformation.error} onRetry={transformation.refetch} />}
      {data && (
        <div className={isFailure
          ? "space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-5"
          : "space-y-3 rounded-lg border border-border bg-card p-5"}
        >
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
              The JSON output is not available for preview or download yet.
            </p>
          )}
          <div className="flex flex-wrap gap-3">
            <Button
              disabled={!canDownload || previewOutput.isPending}
              onClick={() => previewOutput.mutate()}
              type="button"
              variant="outline"
            >
              {previewOutput.isPending ? "Loading preview…" : "Preview JSON"}
            </Button>
            <Button
              disabled={!canDownload || downloadOutput.isPending}
              onClick={() => downloadOutput.mutate()}
              type="button"
            >
              {downloadOutput.isPending ? "Preparing download…" : "Download JSON"}
            </Button>
          </div>
          {previewOutput.isError && (
            <ErrorState error={previewOutput.error} onRetry={() => previewOutput.mutate()} />
          )}
          {downloadOutput.isError && (
            <ErrorState error={downloadOutput.error} onRetry={() => downloadOutput.mutate()} />
          )}
          {preview !== null && (
            <div className="space-y-2">
              <h2 className="font-medium text-foreground">JSON output preview</h2>
              <pre
                aria-label="JSON output preview"
                className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-md bg-muted p-4 text-xs text-foreground"
              >
                {preview}
              </pre>
              {preview.length === JSON_PREVIEW_LIMIT && (
                <p className="text-xs text-muted-foreground">Preview limited to the first 10,000 characters.</p>
              )}
            </div>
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