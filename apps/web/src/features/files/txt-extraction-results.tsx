import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { extractionApi } from "@/api/extractions";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { ExtractionProvenanceSummary } from "@/features/files/extraction-provenance";

export function TxtExtractionResults({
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
    queryKey: ["txt-extraction", fileAssetId, afterSequence],
    queryFn: () => extractionApi.txt(fileAssetId, 100, afterSequence),
    enabled: Boolean(fileAssetId),
  });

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
        <h1 className="text-2xl font-semibold tracking-tight">Plain-text extraction</h1>
      </div>
      {extraction.isPending && <LoadingState label="Loading extracted text…" />}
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
          <dl className="grid gap-3 rounded-lg border border-border bg-card p-5 text-sm sm:grid-cols-3">
            <div><dt className="text-muted-foreground">Encoding</dt><dd className="font-medium">{extraction.data.encoding}</dd></div>
            <div><dt className="text-muted-foreground">Lines</dt><dd className="font-medium">{extraction.data.line_count.toLocaleString()}</dd></div>
            <div><dt className="text-muted-foreground">Characters</dt><dd className="font-medium">{extraction.data.character_count.toLocaleString()}</dd></div>
          </dl>
          <ExtractionProvenanceSummary
            extraction={extraction.data}
            fileAssetId={fileAssetId}
            projectId={projectId}
            workspaceId={workspaceId}
          />
          {extraction.data.line_count === 0 ? (
            <EmptyState>This text file is empty.</EmptyState>
          ) : extraction.data.items.length === 0 ? (
            <EmptyState>No text lines are available on this page.</EmptyState>
          ) : (
            <ol aria-label="Extracted text lines" className="max-h-[70vh] space-y-0 overflow-auto rounded-lg border border-border bg-card font-mono text-sm">
              {extraction.data.items.map((line) => (
                <li className="grid grid-cols-[4rem_minmax(0,1fr)] border-b border-border last:border-b-0" key={line.sequence_number}>
                  <span className="select-none border-r border-border px-3 py-2 text-right text-xs text-muted-foreground">
                    {line.sequence_number}
                  </span>
                  <pre className="overflow-x-auto whitespace-pre-wrap break-words px-3 py-2">{line.text || "\u00a0"}</pre>
                </li>
              ))}
            </ol>
          )}
          {extraction.data.line_count > 0 && (
            <nav aria-label="Text result pages" className="flex items-center justify-between gap-3">
              <Button
                disabled={cursorStack.length === 1 || extraction.isFetching}
                onClick={showPreviousPage}
                type="button"
                variant="outline"
              >
                Previous
              </Button>
              <p aria-live="polite" className="text-sm text-muted-foreground">Page {cursorStack.length}</p>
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
    </section>
  );
}
