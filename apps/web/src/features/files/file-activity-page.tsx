import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { filesApi, type FileActivityItem } from "@/api/files";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";

const transformationStatusRouteSegments: Record<string, string> = {
  "xlsx-to-csv": "transformations",
  "csv-to-json": "csv-json-transformations",
  "json-to-csv": "json-csv-transformations",
  "csv-to-xlsx": "transformations",
  "json-to-xlsx": "transformations",
  "xlsx-to-json": "transformations",
  "json-to-html": "transformations",
  "csv-to-html": "transformations",
};

function getActivityTitle(item: FileActivityItem): string {
  if (item.source_type === "registration") {
    return "File registration";
  }
  if (item.source_type === "xlsx_csv_transformation") {
    return item.transformation_identifier
      ? `${item.transformation_identifier.replaceAll("-", " ")} transformation`
      : "File transformation";
  }
  return item.operation_type?.replaceAll("_", " ") ?? "File processing";
}

function getActivityHref(
  item: FileActivityItem,
  workspaceId: string,
  projectId: string,
  fileAssetId: string,
): string {
  if (item.source_type === "registration") {
    return `/workspaces/${workspaceId}/projects/${projectId}/registrations/${item.source_id}`;
  }
  if (item.source_type === "xlsx_csv_transformation") {
    const routeSegment = item.transformation_identifier
      ? transformationStatusRouteSegments[item.transformation_identifier]
      : undefined;
    if (routeSegment) {
      return `/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/${routeSegment}/${item.source_id}`;
    }
    return `/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/operations/${item.processing_operation_id ?? item.source_id}`;
  }
  return `/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/operations/${item.source_id}`;
}

function formatTimestamp(timestamp: string): string {
  return new Date(timestamp).toLocaleString();
}

export function FileActivityPage() {
  const {
    workspaceId = "",
    projectId = "",
    fileAssetId = "",
  } = useParams();
  const [cursorStack, setCursorStack] = useState<(string | null)[]>([null]);
  const cursor = cursorStack[cursorStack.length - 1] ?? null;
  const activity = useQuery({
    queryKey: ["file-activity", fileAssetId, cursor],
    queryFn: () => filesApi.activity(fileAssetId, 50, cursor),
    enabled: Boolean(fileAssetId),
  });

  useEffect(() => {
    setCursorStack([null]);
  }, [fileAssetId]);

  function showNextPage() {
    if (activity.data?.next_cursor) {
      setCursorStack((current) => [...current, activity.data?.next_cursor ?? null]);
    }
  }

  function showPreviousPage() {
    setCursorStack((current) => current.slice(0, -1));
  }

  return (
    <section className="mx-auto max-w-3xl space-y-5">
      <Link
        className="text-sm font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
        to={`/workspaces/${workspaceId}/projects/${projectId}/files`}
      >
        Back to project files
      </Link>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">File activity</h1>
        <p className="mt-1 break-all text-sm text-muted-foreground">
          Durable registration, processing, and transformation operations for this file.
        </p>
      </div>
      {activity.isPending && <LoadingState label="Loading file activity…" />}
      {activity.isError && <ErrorState error={activity.error} onRetry={activity.refetch} />}
      {activity.data?.items.length === 0 && (
        <EmptyState>No activity has been recorded for this file yet.</EmptyState>
      )}
      {activity.data && activity.data.items.length > 0 && (
        <>
          <ol aria-label="File activity" className="space-y-3">
            {activity.data.items.map((item) => {
              const title = getActivityTitle(item);
              return (
                <li key={`${item.source_type}-${item.source_id}`}>
                  <article className="space-y-3 rounded-lg border border-border bg-card p-5">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <h2 className="font-semibold capitalize text-foreground">{title}</h2>
                        <p className="mt-1 text-sm capitalize text-muted-foreground">
                          Status: {item.status.replaceAll("_", " ")}
                        </p>
                      </div>
                      <Link
                        className="text-sm font-medium text-primary underline-offset-4 hover:underline"
                        to={getActivityHref(item, workspaceId, projectId, fileAssetId)}
                      >
                        View details
                      </Link>
                    </div>
                    <dl className="grid gap-2 text-sm text-muted-foreground sm:grid-cols-2">
                      <div>
                        <dt className="font-medium text-foreground">Created</dt>
                        <dd><time dateTime={item.created_at}>{formatTimestamp(item.created_at)}</time></dd>
                      </div>
                      <div>
                        <dt className="font-medium text-foreground">Updated</dt>
                        <dd><time dateTime={item.updated_at}>{formatTimestamp(item.updated_at)}</time></dd>
                      </div>
                      <div>
                        <dt className="font-medium text-foreground">Attempts</dt>
                        <dd>{item.attempt_count}</dd>
                      </div>
                      {item.last_error_code && (
                        <div>
                          <dt className="font-medium text-foreground">Failure code</dt>
                          <dd className="break-all text-destructive">{item.last_error_code}</dd>
                        </div>
                      )}
                    </dl>
                  </article>
                </li>
              );
            })}
          </ol>
          <nav aria-label="Activity pages" className="flex items-center justify-between gap-3">
            <Button
              disabled={cursorStack.length === 1 || activity.isFetching}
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
              disabled={!activity.data.next_cursor || activity.isFetching}
              onClick={showNextPage}
              type="button"
              variant="outline"
            >
              Next
            </Button>
          </nav>
        </>
      )}
    </section>
  );
}