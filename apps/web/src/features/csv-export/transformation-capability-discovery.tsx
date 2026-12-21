import { useQuery } from "@tanstack/react-query";

import {
  transformationsApi,
  CSV_TO_JSON_TRANSFORMATION_ID,
  JSON_TO_CSV_TRANSFORMATION_ID,
  XLSX_TO_CSV_TRANSFORMATION_ID,
  type TransformationCapability,
  type TransformationFormat,
} from "@/api/transformations";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { CsvExportAction } from "@/features/csv-export/csv-export-action";
import { CsvJsonTransformationAction } from "@/features/csv-export/csv-json-transformation-action";
import { JsonCsvTransformationAction } from "@/features/csv-export/json-csv-transformation-action";
import { RegisteredTransformationAction } from "@/features/csv-export/registered-transformation-action";

interface TransformationCapabilityDiscoveryProps {
  canWrite: boolean;
  fileAssetId: string;
  isArchived?: boolean;
  isViewer?: boolean;
  projectId: string;
  selectedWorksheetId?: string | null;
  sourceFormat?: TransformationFormat;
  workspaceId: string;
}

function TransformationCapabilityCard({
  capability,
  canWrite,
  fileAssetId,
  isArchived,
  isViewer,
  projectId,
  selectedWorksheetId,
  workspaceId,
}: {
  capability: TransformationCapability;
  canWrite: boolean;
  fileAssetId: string;
  isArchived: boolean;
  isViewer: boolean;
  projectId: string;
  selectedWorksheetId: string | null | undefined;
  workspaceId: string;
}) {
  const canStartXlsxCsv = capability.identifier === XLSX_TO_CSV_TRANSFORMATION_ID;
  const canStartCsvJson = capability.identifier === CSV_TO_JSON_TRANSFORMATION_ID;
  const canStartJsonCsv = capability.identifier === JSON_TO_CSV_TRANSFORMATION_ID;
  const canStartRegistered = !canStartXlsxCsv && !canStartCsvJson && !canStartJsonCsv;

  return (
    <li className="space-y-3 rounded-lg border border-border bg-card p-5">
      <div>
        <h3 className="font-medium text-foreground">
          {capability.source_format.toUpperCase()} → {capability.target_format.toUpperCase()}
        </h3>
        <p className="mt-1 text-sm text-muted-foreground">Transformation ID: {capability.identifier}</p>
        <p className="text-sm text-muted-foreground">
          Output: {capability.output_extension} · {capability.output_media_type}
        </p>
      </div>
      {canStartXlsxCsv && canWrite && selectedWorksheetId && (
        <CsvExportAction
          capability={capability}
          fileAssetId={fileAssetId}
          key={selectedWorksheetId}
          projectId={projectId}
          worksheetId={selectedWorksheetId}
          workspaceId={workspaceId}
        />
      )}
      {canStartXlsxCsv && canWrite && !selectedWorksheetId && (
        <p className="text-sm text-muted-foreground" role="status">Select a worksheet to start this transformation.</p>
      )}
      {canStartCsvJson && canWrite && (
        <CsvJsonTransformationAction
          capability={capability}
          fileAssetId={fileAssetId}
          projectId={projectId}
          workspaceId={workspaceId}
        />
      )}
      {canStartJsonCsv && canWrite && (
        <JsonCsvTransformationAction
          capability={capability}
          fileAssetId={fileAssetId}
          projectId={projectId}
          workspaceId={workspaceId}
        />
      )}
      {canStartRegistered && canWrite && (
        <RegisteredTransformationAction
          capability={capability}
          fileAssetId={fileAssetId}
          projectId={projectId}
          workspaceId={workspaceId}
        />
      )}
      {canStartXlsxCsv && !canWrite && isViewer && (
        <p className="text-sm text-muted-foreground" role="status">CSV transformation is unavailable to viewers.</p>
      )}
      {canStartXlsxCsv && !canWrite && isArchived && (
        <p className="text-sm text-muted-foreground" role="status">This archived project is read only.</p>
      )}
      {canStartCsvJson && !canWrite && isViewer && (
        <p className="text-sm text-muted-foreground" role="status">CSV transformation is unavailable to viewers.</p>
      )}
      {canStartCsvJson && !canWrite && isArchived && (
        <p className="text-sm text-muted-foreground" role="status">This archived project is read only.</p>
      )}
      {canStartJsonCsv && !canWrite && isViewer && (
        <p className="text-sm text-muted-foreground" role="status">JSON transformation is unavailable to viewers.</p>
      )}
      {canStartJsonCsv && !canWrite && isArchived && (
        <p className="text-sm text-muted-foreground" role="status">This archived project is read only.</p>
      )}
      {canStartRegistered && !canWrite && isViewer && (
        <p className="text-sm text-muted-foreground" role="status">Transformation is unavailable to viewers.</p>
      )}
      {canStartRegistered && !canWrite && isArchived && (
        <p className="text-sm text-muted-foreground" role="status">This archived project is read only.</p>
      )}
      {!canStartXlsxCsv && !canStartCsvJson && !canStartJsonCsv && !canStartRegistered && (
        <p className="text-sm text-muted-foreground" role="status">
          This transformation can be discovered but cannot yet be started from this interface.
        </p>
      )}
    </li>
  );
}

export function TransformationCapabilityDiscovery({
  canWrite,
  fileAssetId,
  isArchived = false,
  isViewer = false,
  projectId,
  selectedWorksheetId,
  sourceFormat = "xlsx",
  workspaceId,
}: TransformationCapabilityDiscoveryProps) {
  const capabilities = useQuery({
    queryKey: ["transformation-capabilities", projectId, sourceFormat],
    queryFn: () => transformationsApi.capabilities(projectId, sourceFormat),
    enabled: Boolean(projectId),
  });

  return (
    <section className="space-y-3" aria-labelledby="available-transformations-heading">
      <h2 id="available-transformations-heading" className="text-lg font-semibold">
        Available transformations
      </h2>
      {capabilities.isPending && (
        <LoadingState label="Checking available transformations…" />
      )}
      {capabilities.isError && (
        <ErrorState error={capabilities.error} onRetry={() => void capabilities.refetch()} />
      )}
      {capabilities.data?.items.length === 0 && (
        <EmptyState>No transformations are available for this file format.</EmptyState>
      )}
      {capabilities.data && capabilities.data.items.length > 0 && (
        <ul className="space-y-3">
          {capabilities.data.items.map((capability) => (
            <TransformationCapabilityCard
              canWrite={canWrite}
              capability={capability}
              fileAssetId={fileAssetId}
              isArchived={isArchived}
              isViewer={isViewer}
              key={capability.identifier}
              projectId={projectId}
              selectedWorksheetId={selectedWorksheetId}
              workspaceId={workspaceId}
            />
          ))}
        </ul>
      )}
    </section>
  );
}