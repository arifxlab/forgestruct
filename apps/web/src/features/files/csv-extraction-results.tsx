import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { extractionApi } from "@/api/extractions";
import { ExtractionProvenanceSummary } from "@/features/files/extraction-provenance";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { TransformationCapabilityDiscovery } from "@/features/csv-export/transformation-capability-discovery";
import { useProjectAccess } from "@/features/projects/use-project-access";

export function CsvExtractionResults({
  fileAssetId,
  workspaceId,
  projectId,
}: {
  fileAssetId: string;
  workspaceId: string;
  projectId: string;
}) {
  const [cursorStack, setCursorStack] = useState<number[]>([0]);
  const afterSequence = cursorStack[cursorStack.length - 1] ?? 0;
  const extraction = useQuery({
    queryKey: ["csv-extraction", fileAssetId, afterSequence],
    queryFn: () => extractionApi.csv(fileAssetId, 100, afterSequence),
    enabled: Boolean(fileAssetId),
  });
  const access = useProjectAccess(workspaceId, projectId);

  useEffect(() => {
    setCursorStack([0]);
  }, [fileAssetId]);

  function showNextPage() {
    const nextSequence = extraction.data?.next_after_sequence;
    if (nextSequence !== null && nextSequence !== undefined) {
      setCursorStack((current) => [...current, nextSequence]);
    }
  }

  function showPreviousPage() {
    setCursorStack((current) => current.slice(0, -1));
  }

  return (
    <section className="space-y-5">
      <div className="space-y-3">
        <Link
          className="text-sm font-medium text-primary underline-offset-4 hover:underline"
          to={`/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/activity`}
        >
          ← File activity
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight">CSV extraction</h1>
      </div>
      {extraction.isPending && <LoadingState label="Loading extracted CSV rows…" />}
      {extraction.isError && (
        <>
          <ErrorState error={extraction.error} onRetry={extraction.refetch} />
          <p className="text-sm text-muted-foreground">
            Check file activity for processing status and safe failure details.
          </p>
        </>
      )}
      {extraction.data && (
        <>
          <ExtractionProvenanceSummary
            extraction={extraction.data}
            fileAssetId={fileAssetId}
            projectId={projectId}
            workspaceId={workspaceId}
          />
          <dl className="grid gap-3 rounded-lg border border-border bg-card p-5 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-muted-foreground">Records</dt>
              <dd className="font-medium">{extraction.data.row_count.toLocaleString()}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Maximum columns</dt>
              <dd className="font-medium">{extraction.data.column_count.toLocaleString()}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Encoding</dt>
              <dd className="font-medium">{extraction.data.encoding}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Delimiter</dt>
              <dd className="font-medium">Comma (,)</dd>
            </div>
          </dl>
          {extraction.data.row_count === 0 ? (
            <EmptyState>This CSV file contains no records.</EmptyState>
          ) : extraction.data.items.length === 0 ? (
            <EmptyState>No records are available on this page.</EmptyState>
          ) : (
            <div
              aria-label="Scrollable extracted CSV rows"
              className="max-h-[70vh] overflow-auto rounded-lg border border-border bg-card"
              role="region"
              tabIndex={0}
            >
              <table className="min-w-full border-collapse text-left text-sm">
                <caption className="sr-only">
                  Extracted CSV rows; cell values are displayed as plain text.
                </caption>
                <thead className="sticky top-0 bg-muted text-xs uppercase tracking-wide text-muted-foreground">
                  <tr>
                    <th className="border-b border-border px-3 py-2" scope="col">Record</th>
                    {Array.from({ length: extraction.data.column_count }, (_, index) => (
                      <th className="border-b border-border px-3 py-2" key={index} scope="col">
                        Column {index + 1}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {extraction.data.items.map((row) => (
                    <tr key={row.sequence_number}>
                      <th className="px-3 py-2 font-medium text-foreground" scope="row">
                        {row.sequence_number}
                      </th>
                      {row.cells.map((cell, index) => (
                        <td className="max-w-[32rem] whitespace-pre-wrap break-words px-3 py-2" key={index}>
                          {cell}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {extraction.data.row_count > 0 && (
            <nav aria-label="CSV result pages" className="flex items-center justify-between gap-3">
              <Button
                disabled={cursorStack.length === 1 || extraction.isFetching}
                onClick={showPreviousPage}
                type="button"
                variant="outline"
              >
                Previous
              </Button>
              <p aria-live="polite" className="text-sm text-muted-foreground">
                Page {cursorStack.length}
              </p>
              <Button
                disabled={extraction.data.next_after_sequence === null || extraction.isFetching}
                onClick={showNextPage}
                type="button"
                variant="outline"
              >
                Next
              </Button>
            </nav>
          )}
        </>
      )}
      {access.hasError && (
        <div className="space-y-2">
          <p className="text-sm text-destructive" role="alert">
            Project access could not be confirmed, so transformations are unavailable.
          </p>
          <ErrorState error={access.error} onRetry={access.retry} />
        </div>
      )}
      {access.project && (
        <TransformationCapabilityDiscovery
          canWrite={access.canWrite}
          fileAssetId={fileAssetId}
          isArchived={access.isArchived}
          isViewer={access.isViewer}
          projectId={projectId}
          sourceFormat="csv"
          workspaceId={workspaceId}
        />
      )}
    </section>
  );
}