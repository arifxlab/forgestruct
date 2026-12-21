import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { extractionApi, type XlsxCellCursor } from "@/api/extractions";
import { CsvExtractionResults } from "@/features/files/csv-extraction-results";
import { ExtractionProvenanceSummary } from "@/features/files/extraction-provenance";
import { TxtExtractionResults } from "@/features/files/txt-extraction-results";
import { TransformationCapabilityDiscovery } from "@/features/csv-export/transformation-capability-discovery";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { useProjectAccess } from "@/features/projects/use-project-access";

export function ExtractionResultsPage() {
  const { workspaceId = "", projectId = "", fileAssetId = "", kind = "" } = useParams();

  if (kind === "pdf") {
    return <PdfExtractionResult fileAssetId={fileAssetId} workspaceId={workspaceId} projectId={projectId} />;
  }
  if (kind === "docx") {
    return <DocxExtractionResult fileAssetId={fileAssetId} workspaceId={workspaceId} projectId={projectId} />;
  }
  if (kind === "xlsx") {
    return <XlsxExtractionResult fileAssetId={fileAssetId} workspaceId={workspaceId} projectId={projectId} />;
  }
  if (kind === "csv") {
    return <CsvExtractionResults fileAssetId={fileAssetId} workspaceId={workspaceId} projectId={projectId} />;
  }
  if (kind === "txt") {
    return <TxtExtractionResults fileAssetId={fileAssetId} workspaceId={workspaceId} projectId={projectId} />;
  }
  return <EmptyState>This extraction format is not supported.</EmptyState>;
}

function ResultHeader({
  workspaceId,
  projectId,
  title,
}: {
  workspaceId: string;
  projectId: string;
  title: string;
}) {
  return (
    <div className="space-y-3">
      <Link
        className="text-sm font-medium text-primary underline-offset-4 hover:underline"
        to={`/workspaces/${workspaceId}/projects/${projectId}/files`}
      >
        ← Back to project files
      </Link>
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
    </div>
  );
}

function FileActivityErrorLink({
  workspaceId,
  projectId,
  fileAssetId,
}: {
  workspaceId: string;
  projectId: string;
  fileAssetId: string;
}) {
  return (
    <Link
      className="text-sm font-medium text-primary underline-offset-4 hover:underline"
      to={`/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/activity`}
    >
      Check file activity for processing status and safe failure details
    </Link>
  );
}

function PdfExtractionResult({
  fileAssetId,
  workspaceId,
  projectId,
}: {
  fileAssetId: string;
  workspaceId: string;
  projectId: string;
}) {
  const extraction = useQuery({
    queryKey: ["pdf-extraction", fileAssetId],
    queryFn: () => extractionApi.pdf(fileAssetId),
    enabled: Boolean(fileAssetId),
  });

  return (
    <section className="space-y-5">
      <ResultHeader workspaceId={workspaceId} projectId={projectId} title="PDF extraction" />
      {extraction.isPending && <LoadingState label="Loading PDF extraction…" />}
      {extraction.isError && (
        <>
          <ErrorState error={extraction.error} onRetry={extraction.refetch} />
          <FileActivityErrorLink
            fileAssetId={fileAssetId}
            projectId={projectId}
            workspaceId={workspaceId}
          />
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
            <div><dt className="text-muted-foreground">Pages</dt><dd className="font-medium">{extraction.data.page_count}</dd></div>
            {extraction.data.title && <div><dt className="text-muted-foreground">Title</dt><dd className="font-medium">{extraction.data.title}</dd></div>}
            {extraction.data.author && <div><dt className="text-muted-foreground">Author</dt><dd className="font-medium">{extraction.data.author}</dd></div>}
          </dl>
          {extraction.data.pages.length === 0 ? (
            <EmptyState>No text pages were returned for this PDF.</EmptyState>
          ) : (
            <ol className="space-y-4">
              {extraction.data.pages.map((page) => (
                <li className="rounded-lg border border-border bg-card p-5" key={page.page_number}>
                  <h2 className="mb-3 text-sm font-semibold">Page {page.page_number}</h2>
                  <p className="whitespace-pre-wrap break-words text-sm leading-6 text-muted-foreground">
                    {page.text || "No text on this page."}
                  </p>
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </section>
  );
}

function DocxExtractionResult({
  fileAssetId,
  workspaceId,
  projectId,
}: {
  fileAssetId: string;
  workspaceId: string;
  projectId: string;
}) {
  const extraction = useQuery({
    queryKey: ["docx-extraction", fileAssetId],
    queryFn: () => extractionApi.docx(fileAssetId),
    enabled: Boolean(fileAssetId),
  });
  const blocks = extraction.data?.blocks
    ? [...extraction.data.blocks].sort((left, right) => left.sequence_number - right.sequence_number)
    : undefined;

  return (
    <section className="space-y-5">
      <ResultHeader workspaceId={workspaceId} projectId={projectId} title="DOCX extraction" />
      {extraction.isPending && <LoadingState label="Loading DOCX extraction…" />}
      {extraction.isError && (
        <>
          <ErrorState error={extraction.error} onRetry={extraction.refetch} />
          <FileActivityErrorLink
            fileAssetId={fileAssetId}
            projectId={projectId}
            workspaceId={workspaceId}
          />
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
            {extraction.data.title && <div><dt className="text-muted-foreground">Title</dt><dd className="font-medium">{extraction.data.title}</dd></div>}
            {extraction.data.author && <div><dt className="text-muted-foreground">Author</dt><dd className="font-medium">{extraction.data.author}</dd></div>}
            {extraction.data.language && <div><dt className="text-muted-foreground">Language</dt><dd className="font-medium">{extraction.data.language}</dd></div>}
            <div><dt className="text-muted-foreground">Blocks</dt><dd className="font-medium">{blocks?.length ?? 0}</dd></div>
          </dl>
          {!blocks?.length ? (
            <EmptyState>This document does not contain any extracted blocks.</EmptyState>
          ) : (
            <ol className="space-y-3">
              {blocks.map((block) => (
                <li className="rounded-lg border border-border bg-card p-5" key={block.sequence_number}>
                  <p className="mb-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">
                    {block.block_type}{block.style ? ` · ${block.style}` : ""}
                  </p>
                  {block.table_data ? (
                    <div className="overflow-x-auto">
                      <table className="min-w-full border-collapse text-sm">
                        <caption className="sr-only">Document table block {block.sequence_number + 1}</caption>
                        <tbody className="divide-y divide-border">
                          {block.table_data.map((row, rowIndex) => (
                            <tr key={rowIndex}>
                              {row.map((cell, cellIndex) => (
                                <td className="border border-border px-3 py-2" key={cellIndex}>{cell}</td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <p className="whitespace-pre-wrap break-words text-sm leading-6 text-muted-foreground">
                      {block.text || " "}
                    </p>
                  )}
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </section>
  );
}

function formatCellValue(value: unknown): string {
  if (value === null || value === undefined) {
    return "";
  }
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value) ?? "";
}

function XlsxExtractionResult({
  fileAssetId,
  workspaceId,
  projectId,
}: {
  fileAssetId: string;
  workspaceId: string;
  projectId: string;
}) {
  const [selectedWorksheetId, setSelectedWorksheetId] = useState("");
  const [cursorStack, setCursorStack] = useState<(XlsxCellCursor | null)[]>([null]);
  const extraction = useQuery({
    queryKey: ["xlsx-extraction", fileAssetId],
    queryFn: () => extractionApi.xlsx(fileAssetId),
    enabled: Boolean(fileAssetId),
  });
  const access = useProjectAccess(workspaceId, projectId);
  const cursor = cursorStack[cursorStack.length - 1] ?? null;
  const cells = useQuery({
    queryKey: ["xlsx-cells", fileAssetId, selectedWorksheetId, cursor],
    queryFn: () => extractionApi.xlsxCells(fileAssetId, selectedWorksheetId, 100, cursor),
    enabled: Boolean(fileAssetId && selectedWorksheetId),
  });
  const worksheets = extraction.data?.worksheets ?? [];

  useEffect(() => {
    if (worksheets.length > 0 && !worksheets.some((worksheet) => worksheet.id === selectedWorksheetId)) {
      setSelectedWorksheetId(worksheets[0].id);
      setCursorStack([null]);
    }
    if (worksheets.length === 0 && selectedWorksheetId) {
      setSelectedWorksheetId("");
      setCursorStack([null]);
    }
  }, [selectedWorksheetId, worksheets]);

  const selectedWorksheet = worksheets.find((worksheet) => worksheet.id === selectedWorksheetId);

  function showNextCellPage() {
    const afterRow = cells.data?.next_after_row;
    const afterColumn = cells.data?.next_after_column;
    if (afterRow !== null && afterRow !== undefined && afterColumn !== null && afterColumn !== undefined) {
      setCursorStack((current) => [...current, { after_row: afterRow, after_column: afterColumn }]);
    }
  }

  function showPreviousCellPage() {
    setCursorStack((current) => current.slice(0, -1));
  }

  return (
    <section className="space-y-5">
      <ResultHeader workspaceId={workspaceId} projectId={projectId} title="XLSX extraction" />
      {extraction.isPending && <LoadingState label="Loading workbook metadata…" />}
      {extraction.isError && (
        <>
          <ErrorState error={extraction.error} onRetry={extraction.refetch} />
          <FileActivityErrorLink
            fileAssetId={fileAssetId}
            projectId={projectId}
            workspaceId={workspaceId}
          />
        </>
      )}
      {access.hasError && <ErrorState error={access.error} onRetry={access.retry} />}
      {extraction.data && (
        <>
          <ExtractionProvenanceSummary
            extraction={extraction.data}
            fileAssetId={fileAssetId}
            projectId={projectId}
            workspaceId={workspaceId}
          />
          <dl className="grid gap-3 rounded-lg border border-border bg-card p-5 text-sm sm:grid-cols-2">
            {extraction.data.title && <div><dt className="text-muted-foreground">Title</dt><dd className="font-medium">{extraction.data.title}</dd></div>}
            {extraction.data.creator && <div><dt className="text-muted-foreground">Creator</dt><dd className="font-medium">{extraction.data.creator}</dd></div>}
            <div><dt className="text-muted-foreground">Date system</dt><dd className="font-medium">{extraction.data.date_system}</dd></div>
            <div><dt className="text-muted-foreground">Worksheets</dt><dd className="font-medium">{worksheets.length}</dd></div>
          </dl>
          {worksheets.length === 0 ? (
            <EmptyState>This workbook does not contain any extracted worksheets.</EmptyState>
          ) : (
            <div className="space-y-5">
              <div className="max-w-md space-y-2">
                <label className="text-sm font-medium" htmlFor="worksheet-select">Worksheet</label>
                <select
                  className="min-h-10 w-full rounded-md border border-input bg-background px-3 text-sm text-foreground focus-visible:ring-2 focus-visible:ring-ring"
                  id="worksheet-select"
                  onChange={(event) => {
                    setSelectedWorksheetId(event.target.value);
                    setCursorStack([null]);
                  }}
                  value={selectedWorksheetId}
                >
                  {worksheets.map((worksheet) => (
                    <option key={worksheet.id} value={worksheet.id}>
                      {worksheet.name} · {worksheet.visibility}
                    </option>
                  ))}
                </select>
                {selectedWorksheet && (
                  <p className="text-xs text-muted-foreground">
                    {selectedWorksheet.min_row === null || selectedWorksheet.max_row === null
                      ? "No dimension metadata"
                      : `Rows ${selectedWorksheet.min_row}–${selectedWorksheet.max_row}`}
                    {selectedWorksheet.min_column !== null && selectedWorksheet.max_column !== null
                      ? ` · columns ${selectedWorksheet.min_column}–${selectedWorksheet.max_column}`
                      : ""}
                  </p>
                )}
              </div>
              {cells.isPending && <LoadingState label="Loading worksheet cells…" />}
              {cells.isError && <ErrorState error={cells.error} onRetry={cells.refetch} />}
              {cells.data?.items.length === 0 && <EmptyState>This worksheet has no extracted cells.</EmptyState>}
              {cells.data && cells.data.items.length > 0 && (
                <>
                  <div className="overflow-x-auto rounded-lg border border-border bg-card">
                    <table className="w-full min-w-[36rem] text-left text-sm">
                      <caption className="sr-only">Cells from worksheet {selectedWorksheet?.name}</caption>
                      <thead className="border-b border-border bg-muted text-xs uppercase tracking-wide text-muted-foreground">
                        <tr>
                          <th className="px-4 py-3" scope="col">Cell</th>
                          <th className="px-4 py-3" scope="col">Type</th>
                          <th className="px-4 py-3" scope="col">Value</th>
                          <th className="px-4 py-3" scope="col">Formula</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {cells.data.items.map((cell) => (
                          <tr key={cell.coordinate}>
                            <th className="px-4 py-3 font-medium" scope="row">{cell.coordinate}</th>
                            <td className="px-4 py-3 text-muted-foreground">{cell.value_type}</td>
                            <td className="max-w-md whitespace-pre-wrap break-all px-4 py-3">{formatCellValue(cell.value)}</td>
                            <td className="max-w-md whitespace-pre-wrap break-all px-4 py-3 text-muted-foreground">{cell.formula ?? "—"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <nav aria-label="Worksheet cell pages" className="flex items-center justify-between gap-3">
                    <Button disabled={cursorStack.length === 1 || cells.isFetching} onClick={showPreviousCellPage} type="button" variant="outline">
                      Previous
                    </Button>
                    <p className="text-sm text-muted-foreground" aria-live="polite">Page {cursorStack.length}</p>
                    <Button
                      disabled={cells.data.next_after_row === null || cells.isFetching}
                      onClick={showNextCellPage}
                      type="button"
                      variant="outline"
                    >
                      Next
                    </Button>
                  </nav>
                </>
              )}
              <TransformationCapabilityDiscovery
                canWrite={access.canWrite}
                fileAssetId={fileAssetId}
                isArchived={access.isArchived}
                isViewer={access.isViewer}
                projectId={projectId}
                selectedWorksheetId={selectedWorksheetId}
                workspaceId={workspaceId}
              />
            </div>
          )}
        </>
      )}
    </section>
  );
}