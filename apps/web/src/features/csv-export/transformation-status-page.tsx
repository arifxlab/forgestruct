import { useMutation, useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { transformationsApi } from "@/api/transformations";
import { ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { getOperationPollInterval } from "@/features/processing/polling";
import { saveCsvDownload } from "@/features/csv-export/download";

export function TransformationStatusPage() {
  const { workspaceId = "", projectId = "", fileAssetId = "", transformationId = "" } = useParams();
  const transformation = useQuery({
    queryKey: ["xlsx-csv-transformation", fileAssetId, transformationId],
    queryFn: () => transformationsApi.status(fileAssetId, transformationId),
    enabled: Boolean(fileAssetId && transformationId),
    refetchInterval: (query) =>
      getOperationPollInterval(query.state.data?.processing_operation_status),
  });
  const download = useMutation({
    mutationFn: () => transformationsApi.download(fileAssetId, transformationId),
    onSuccess: saveCsvDownload,
  });

  const data = transformation.data;
  const status = data?.processing_operation_status;
  const isFailure = status === "failed" || status === "needs_attention";
  const canDownload = Boolean(
    status === "completed" &&
    data?.output_file_asset_id &&
    data.output_file_asset?.status === "available" &&
    data.output_file_asset.declared_media_type === "text/csv",
  );

  return (
    <section className="mx-auto max-w-2xl space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">CSV transformation</h1>
        <p className="mt-1 break-all text-sm text-slate-600">Transformation: {transformationId}</p>
      </div>
      {transformation.isPending && <LoadingState label="Checking transformation status…" />}
      {transformation.isError && <ErrorState error={transformation.error} onRetry={transformation.refetch} />}
      {data && (
        <div className={isFailure
          ? "space-y-3 rounded-lg border border-red-200 bg-red-50 p-5"
          : "space-y-3 rounded-lg border border-slate-200 bg-white p-5"}
        >
          <p className="font-medium text-slate-900">Worksheet: {data.worksheet_name}</p>
          <p className="text-sm capitalize text-slate-700">Status: {status?.replaceAll("_", " ")}</p>
          <p className="text-sm text-slate-600">Attempt {data.processing_operation_attempt_count}</p>
          {isFailure && data.processing_operation_last_error_code && (
            <p className="text-sm text-red-900">
              Failure code: {data.processing_operation_last_error_code}
            </p>
          )}
          {data.output_file_asset && (
            <p className="break-all text-sm text-slate-600">
              Output: {data.output_file_asset.original_filename} · {data.output_file_asset.size_bytes.toLocaleString()} bytes
            </p>
          )}
          {status && getOperationPollInterval(status) !== false && (
            <p className="text-xs text-slate-600" role="status">Status refreshes automatically while active.</p>
          )}
          {status === "completed" && !canDownload && (
            <p className="text-sm text-amber-900" role="status">
              The CSV output is not available for download yet.
            </p>
          )}
          <Button
            disabled={!canDownload || download.isPending}
            onClick={() => download.mutate()}
            type="button"
          >
            {download.isPending ? "Preparing download…" : "Download CSV"}
          </Button>
          {download.isError && <ErrorState error={download.error} onRetry={() => download.mutate()} />}
        </div>
      )}
      <Link
        className="inline-flex text-sm font-medium text-slate-700 underline-offset-4 hover:underline"
        to={`/workspaces/${workspaceId}/projects/${projectId}/files`}
      >
        Back to project files
      </Link>
    </section>
  );
}