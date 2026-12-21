import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";

import { extractionApi } from "@/api/extractions";
import { type TransformationFormat } from "@/api/transformations";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { TransformationCapabilityDiscovery } from "@/features/csv-export/transformation-capability-discovery";
import { useProjectAccess } from "@/features/projects/use-project-access";

const DISCOVERABLE_SOURCE_FORMATS = new Set<TransformationFormat>(["csv", "json", "xlsx"]);

interface FileTransformationDiscoveryPageProps {
  defaultSourceFormat?: TransformationFormat;
}

export function FileTransformationDiscoveryPage({
  defaultSourceFormat,
}: FileTransformationDiscoveryPageProps) {
  const { workspaceId = "", projectId = "", fileAssetId = "" } = useParams();
  const [searchParams] = useSearchParams();
  const requestedFormat = searchParams.get("source_format") ?? defaultSourceFormat;
  const sourceFormat = DISCOVERABLE_SOURCE_FORMATS.has(requestedFormat as TransformationFormat)
    ? requestedFormat as TransformationFormat
    : null;
  const access = useProjectAccess(workspaceId, projectId);
  const [selectedWorksheetId, setSelectedWorksheetId] = useState("");
  const workbook = useQuery({
    queryKey: ["xlsx-extraction", fileAssetId],
    queryFn: () => extractionApi.xlsx(fileAssetId),
    enabled: Boolean(fileAssetId && sourceFormat === "xlsx"),
  });
  const worksheets = workbook.data?.worksheets ?? [];

  useEffect(() => {
    if (worksheets.length > 0 && !worksheets.some((item) => item.id === selectedWorksheetId)) {
      setSelectedWorksheetId(worksheets[0].id);
    }
    if (worksheets.length === 0 && selectedWorksheetId) {
      setSelectedWorksheetId("");
    }
  }, [selectedWorksheetId, worksheets]);

  return (
    <section className="mx-auto max-w-3xl space-y-5">
      <Link
        className="text-sm font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
        to={`/workspaces/${workspaceId}/projects/${projectId}/files`}
      >
        Back to project files
      </Link>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">
          {sourceFormat ? `${sourceFormat.toUpperCase()} transformations` : "File transformations"}
        </h1>
        <p className="mt-1 break-all text-sm text-muted-foreground">File: {fileAssetId}</p>
      </div>
      {access.isLoading && <LoadingState label="Checking project access…" />}
      {access.hasError && (
        <div className="space-y-2">
          <p className="text-sm text-destructive" role="alert">
            Project access could not be loaded. Transformations are unavailable until access is verified.
          </p>
          <ErrorState error={access.error} onRetry={access.retry} />
        </div>
      )}
      {access.project && !sourceFormat && (
        <EmptyState>This file format has no transformations available.</EmptyState>
      )}
      {access.project && sourceFormat === "xlsx" && workbook.isPending && (
        <LoadingState label="Checking workbook extraction…" />
      )}
      {access.project && sourceFormat === "xlsx" && workbook.isError && (
        <div className="space-y-2">
          <ErrorState error={workbook.error} onRetry={workbook.refetch} />
          <p className="text-sm text-muted-foreground">
            Extract this workbook from the project files page before starting XLSX transformations.
          </p>
        </div>
      )}
      {access.project && sourceFormat === "xlsx" && workbook.data && (
        <div className="max-w-md space-y-2">
          {worksheets.length === 0 ? (
            <EmptyState>This workbook has no extracted worksheets to transform.</EmptyState>
          ) : (
            <>
              <label className="text-sm font-medium" htmlFor="transformation-worksheet-select">
                Worksheet for XLSX to CSV
              </label>
              <select
                className="min-h-10 w-full rounded-md border border-input bg-background px-3 text-sm text-foreground focus-visible:ring-2 focus-visible:ring-ring"
                id="transformation-worksheet-select"
                onChange={(event) => setSelectedWorksheetId(event.target.value)}
                value={selectedWorksheetId}
              >
                {worksheets.map((worksheet) => (
                  <option key={worksheet.id} value={worksheet.id}>
                    {worksheet.name} · {worksheet.visibility}
                  </option>
                ))}
              </select>
            </>
          )}
        </div>
      )}
      {access.project && sourceFormat && sourceFormat !== "xlsx" && (
        <TransformationCapabilityDiscovery
          canWrite={access.canWrite}
          fileAssetId={fileAssetId}
          isArchived={access.isArchived}
          isViewer={access.isViewer}
          projectId={projectId}
          sourceFormat={sourceFormat}
          workspaceId={workspaceId}
        />
      )}
      {access.project && sourceFormat === "xlsx" && workbook.data && worksheets.length > 0 && (
        <TransformationCapabilityDiscovery
          canWrite={access.canWrite}
          fileAssetId={fileAssetId}
          isArchived={access.isArchived}
          isViewer={access.isViewer}
          projectId={projectId}
          selectedWorksheetId={selectedWorksheetId}
          sourceFormat="xlsx"
          workspaceId={workspaceId}
        />
      )}
    </section>
  );
}