# Sprint 14 Independent Review Package — 4 of 5

## Frontend implementation source

### `apps/web/src/api/files.ts` — complete modified API module

```typescript
import type { components } from "@/api/generated/schema";
import { apiGet, apiPost, apiUpload, type UploadProgress } from "@/api/client";

export type FileAsset = components["schemas"]["FileAssetResponse"];
export type FileRegistrationResponse = components["schemas"]["FileRegistrationResponse"];
export type FileRegistrationStatusResponse = components["schemas"]["FileRegistrationStatusResponse"];
export type ProcessingOperationResponse = components["schemas"]["ProcessingOperationResponse"];
export type FileActivityItem = components["schemas"]["FileActivityItem"];
export type FileActivityPageResponse = components["schemas"]["FileActivityPageResponse"];

export type ExtractionKind = "pdf" | "docx" | "xlsx";

export const filesApi = {
  upload(
    projectId: string,
    file: File,
    idempotencyKey: string,
    onProgress?: (progress: UploadProgress) => void,
  ): Promise<FileRegistrationResponse> {
    const formData = new FormData();
    formData.append("upload", file);
    return apiUpload(
      `/projects/${encodeURIComponent(projectId)}/files`,
      formData,
      { "Idempotency-Key": idempotencyKey },
      onProgress,
    );
  },
  registrationStatus(projectId: string, operationId: string): Promise<FileRegistrationStatusResponse> {
    return apiGet(
      `/projects/${encodeURIComponent(projectId)}/file-registrations/${encodeURIComponent(operationId)}`,
    );
  },
  startExtraction(fileAssetId: string, kind: ExtractionKind): Promise<ProcessingOperationResponse> {
    return apiPost(`/files/${encodeURIComponent(fileAssetId)}/${kind}-extraction`);
  },
  processingStatus(operationId: string): Promise<ProcessingOperationResponse> {
    return apiGet(`/processing-operations/${encodeURIComponent(operationId)}`);
  },
  activity(
    fileAssetId: string,
    limit = 50,
    cursor: string | null = null,
  ): Promise<FileActivityPageResponse> {
    const query = new URLSearchParams({ limit: String(limit) });
    if (cursor) {
      query.set("cursor", cursor);
    }
    return apiGet(`/files/${encodeURIComponent(fileAssetId)}/activity?${query.toString()}`);
  },
};
```

### `apps/web/src/api/generated/schema.d.ts` — complete Sprint 14 additions

The generated file is 2,028 lines and already contains unrelated API contracts. Below are all Sprint 14 additions in the tracked diff; no unchanged generated declarations are repeated.

#### Path declaration added under `export interface paths`

```typescript
    "/files/{file_asset_id}/activity": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get File Activity */
        get: operations["get_file_activity_files__file_asset_id__activity_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
```

#### Response schemas added under `components["schemas"]`

```typescript
        /** FileActivityItem */
        FileActivityItem: {
            /**
             * Source Type
             * @enum {string}
             */
            source_type: "registration" | "processing_operation" | "xlsx_csv_transformation";
            /**
             * Source Id
             * Format: uuid
             */
            source_id: string;
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            /** Status */
            status: string;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
            /** Attempt Count */
            attempt_count: number;
            /** Last Error Code */
            last_error_code: string | null;
            operation_type: components["schemas"]["ProcessingOperationType"] | null;
            /** Ingestion Batch Id */
            ingestion_batch_id: string | null;
            /** Processing Operation Id */
            processing_operation_id: string | null;
            /** Processing Created At */
            processing_created_at: string | null;
            /** Processing Updated At */
            processing_updated_at: string | null;
            /** Worksheet Id */
            worksheet_id: string | null;
            /** Output File Asset Id */
            output_file_asset_id: string | null;
        };
        /** FileActivityPageResponse */
        FileActivityPageResponse: {
            /** Items */
            items: components["schemas"]["FileActivityItem"][];
            /** Limit */
            limit: number;
            /** Next Cursor */
            next_cursor: string | null;
        };
```

#### Operation declaration added under `export interface operations`

```typescript
    get_file_activity_files__file_asset_id__activity_get: {
        parameters: {
            query?: {
                limit?: number;
                cursor?: string | null;
            };
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileActivityPageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
```

### `apps/web/src/app/routes.tsx` — complete modified route file

```tsx
import { Navigate, Route, Routes } from "react-router-dom";

import { AppShell } from "@/app/app-shell";
import { ProtectedRoute } from "@/auth/protected-route";
import { ProjectFilesPage } from "@/features/files/project-files-page";
import { FileActivityPage } from "@/features/files/file-activity-page";
import { ExtractionResultsPage } from "@/features/files/extraction-results-page";
import { RegistrationStatusPage } from "@/features/files/registration-status-page";
import { TransformationStatusPage } from "@/features/csv-export/transformation-status-page";
import { LoginPage } from "@/features/login/login-page";
import { ProcessingStatusPage } from "@/features/processing/processing-status-page";
import { WorkspaceProjectsPage } from "@/features/projects/workspace-projects-page";
import { WorkspaceListPage } from "@/features/workspaces/workspace-list-page";

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        element={
          <ProtectedRoute>
            <AppShell />
          </ProtectedRoute>
        }
      >
        <Route path="/" element={<WorkspaceListPage />} />
        <Route path="/workspaces/:workspaceId/projects" element={<WorkspaceProjectsPage />} />
        <Route path="/workspaces/:workspaceId/projects/:projectId/files" element={<ProjectFilesPage />} />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/activity"
          element={<FileActivityPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/registrations/:operationId"
          element={<RegistrationStatusPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/operations/:operationId"
          element={<ProcessingStatusPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/extractions/:kind"
          element={<ExtractionResultsPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/transformations/:transformationId"
          element={<TransformationStatusPage />}
        />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
```

### `apps/web/src/features/files/project-files-page.tsx` — complete modified file

```tsx
import { useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";

import { catalogApi, type FileCursor } from "@/api/catalog";
import { filesApi, type ExtractionKind } from "@/api/files";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { useProjectAccess } from "@/features/projects/use-project-access";

export function ProjectFilesPage() {
  const { workspaceId = "", projectId = "" } = useParams();
  const navigate = useNavigate();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [cursorStack, setCursorStack] = useState<(FileCursor | null)[]>([null]);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [idempotencyKey, setIdempotencyKey] = useState<string | null>(null);
  const [uploadProgress, setUploadProgress] = useState<{ loaded: number; total: number | null } | null>(null);
  const cursor = cursorStack[cursorStack.length - 1] ?? null;
  const { project, canWrite, isViewer, isArchived, hasError: accessError } =
    useProjectAccess(workspaceId, projectId);
  const files = useQuery({
    queryKey: ["project-files", projectId, cursor],
    queryFn: () => catalogApi.projectFiles(projectId, 100, cursor),
    enabled: Boolean(projectId),
  });
  const upload = useMutation({
    mutationFn: ({ file, key }: { file: File; key: string }) =>
      filesApi.upload(projectId, file, key, setUploadProgress),
    onSuccess: (registration) => {
      setSelectedFile(null);
      setIdempotencyKey(null);
      setUploadProgress(null);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
      navigate(
        `/workspaces/${workspaceId}/projects/${projectId}/registrations/${registration.id}`,
      );
    },
  });
  const extraction = useMutation({
    mutationFn: ({ fileAssetId, kind }: { fileAssetId: string; kind: ExtractionKind }) =>
      filesApi.startExtraction(fileAssetId, kind),
    onSuccess: (operation, variables) => {
      navigate(
        `/workspaces/${workspaceId}/projects/${projectId}/files/${variables.fileAssetId}/operations/${operation.id}`,
      );
    },
  });

  function showNextPage() {
    const page = files.data;
    const afterCreatedAt = page?.next_after_created_at;
    const afterId = page?.next_after_id;
    if (afterCreatedAt && afterId) {
      setCursorStack((current) => [
        ...current,
        {
          after_created_at: afterCreatedAt,
          after_id: afterId,
        },
      ]);
    }
  }

  function showPreviousPage() {
    setCursorStack((current) => current.slice(0, -1));
  }

  function getExtractionKind(extension: string | null): ExtractionKind | null {
    switch (extension?.toLowerCase()) {
      case ".pdf":
        return "pdf";
      case ".docx":
        return "docx";
      case ".xlsx":
        return "xlsx";
      default:
        return null;
    }
  }

  function retryUpload() {
    if (upload.variables) {
      upload.mutate(upload.variables);
    }
  }

  function retryExtraction() {
    if (extraction.variables) {
      extraction.mutate(extraction.variables);
    }
  }

  const uploadPercentage = uploadProgress?.total
    ? Math.min(100, Math.round((uploadProgress.loaded / uploadProgress.total) * 100))
    : undefined;

  return (
    <section className="space-y-5">
      <Link
        className="text-sm font-medium text-slate-700 underline-offset-4 hover:underline"
        to={`/workspaces/${workspaceId}/projects`}
      >
        ← All projects
      </Link>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{project?.name ?? "Project files"}</h1>
        <p className="mt-1 text-sm text-slate-600">Registered files in this project.</p>
      </div>
      {isViewer && (
        <p className="rounded-md bg-slate-100 p-3 text-sm text-slate-700" role="status">
          This workspace is read only for your account.
        </p>
      )}
      {isArchived && (
        <p className="rounded-md bg-slate-100 p-3 text-sm text-slate-700" role="status">
          This project is archived and read only.
        </p>
      )}
      {accessError && (
        <p className="rounded-md bg-amber-50 p-3 text-sm text-amber-900" role="alert">
          Workspace permissions could not be verified; write actions are unavailable.
        </p>
      )}
      {canWrite && (
        <section className="space-y-3 rounded-lg border border-slate-200 bg-white p-5" aria-labelledby="upload-heading">
          <div>
            <h2 className="font-semibold" id="upload-heading">Upload a file</h2>
            <p className="mt-1 text-sm text-slate-600">PDF, DOCX, and XLSX files are supported.</p>
          </div>
          <form
            className="flex flex-col items-start gap-3 sm:flex-row sm:items-end"
            onSubmit={(event) => {
              event.preventDefault();
              if (selectedFile && idempotencyKey) {
                setUploadProgress(null);
                upload.mutate({ file: selectedFile, key: idempotencyKey });
              }
            }}
          >
            <div className="w-full space-y-2">
              <label className="text-sm font-medium" htmlFor="project-file-upload">Choose file</label>
              <input
                accept=".pdf,.docx,.xlsx"
                className="block min-h-10 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm file:mr-3 file:rounded file:border-0 file:bg-slate-100 file:px-3 file:py-1"
                id="project-file-upload"
                onChange={(event) => {
                  const file = event.target.files?.[0] ?? null;
                  setSelectedFile(file);
                  setIdempotencyKey(file ? crypto.randomUUID() : null);
                  setUploadProgress(null);
                  upload.reset();
                }}
                ref={fileInputRef}
                type="file"
              />
            </div>
            <Button disabled={!selectedFile || !idempotencyKey || upload.isPending} type="submit">
              {upload.isPending ? "Uploading…" : "Upload"}
            </Button>
          </form>
          {upload.isPending && (
            <div className="space-y-1" role="status">
              <progress aria-label="Upload progress" className="w-full accent-slate-900" max={100} value={uploadPercentage} />
              <p className="text-sm text-slate-600">
                Uploading {selectedFile?.name ?? "file"}{uploadPercentage === undefined ? "…" : ` · ${uploadPercentage}%`}
              </p>
            </div>
          )}
          {upload.isError && <ErrorState error={upload.error} onRetry={retryUpload} />}
        </section>
      )}
      {extraction.isError && <ErrorState error={extraction.error} onRetry={retryExtraction} />}
      {files.isPending && <LoadingState label="Loading files…" />}
      {files.isError && <ErrorState error={files.error} onRetry={files.refetch} />}
      {files.data?.items.length === 0 && <EmptyState>No files have been registered in this project.</EmptyState>}
      {files.data && files.data.items.length > 0 && (
        <>
          <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
            <table className="w-full min-w-[36rem] text-left text-sm">
              <caption className="sr-only">Files registered in this project</caption>
              <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase tracking-wide text-slate-600">
                <tr>
                  <th className="px-4 py-3" scope="col">Filename</th>
                  <th className="px-4 py-3" scope="col">Type</th>
                  <th className="px-4 py-3" scope="col">Size</th>
                  <th className="px-4 py-3" scope="col">Status</th>
                  <th className="px-4 py-3" scope="col">Added</th>
                  <th className="px-4 py-3" scope="col">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {files.data.items.map((file) => (
                  <tr key={file.id}>
                    <th className="px-4 py-3 font-medium text-slate-900" scope="row">{file.original_filename}</th>
                    <td className="px-4 py-3 text-slate-600">{file.original_extension ?? "—"}</td>
                    <td className="px-4 py-3 text-slate-600">{file.size_bytes.toLocaleString()} bytes</td>
                    <td className="px-4 py-3 capitalize text-slate-600">{file.status.replaceAll("_", " ")}</td>
                    <td className="px-4 py-3 text-slate-600">{new Date(file.created_at).toLocaleDateString()}</td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap items-center gap-3">
                        <Link
                          className="font-medium text-slate-700 underline-offset-4 hover:underline"
                          to={`/workspaces/${workspaceId}/projects/${projectId}/files/${file.id}/activity`}
                        >
                          Activity
                        </Link>
                        {canWrite && file.status === "available" && getExtractionKind(file.original_extension) ? (
                          <Button
                            disabled={extraction.isPending}
                            onClick={() => {
                              const kind = getExtractionKind(file.original_extension);
                              if (kind) {
                                extraction.mutate({ fileAssetId: file.id, kind });
                              }
                            }}
                            type="button"
                            variant="outline"
                          >
                            Extract {getExtractionKind(file.original_extension)?.toUpperCase()}
                          </Button>
                        ) : canWrite ? (
                          <span className="text-slate-500">Not available</span>
                        ) : (
                          <span className="text-slate-500">Read only</span>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <nav aria-label="File pages" className="flex items-center justify-between gap-3">
            <Button disabled={cursorStack.length === 1 || files.isFetching} onClick={showPreviousPage} type="button" variant="outline">
              Previous
            </Button>
            <p className="text-sm text-slate-600" aria-live="polite">Page {cursorStack.length}</p>
            <Button
              disabled={!files.data.next_after_id || files.isFetching}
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
```

### `apps/web/src/features/files/file-activity-page.tsx` — complete new activity page

```tsx
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { filesApi, type FileActivityItem } from "@/api/files";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";

function getActivityTitle(item: FileActivityItem): string {
  if (item.source_type === "registration") {
    return "File registration";
  }
  if (item.source_type === "xlsx_csv_transformation") {
    return "XLSX-to-CSV transformation";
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
    return `/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/transformations/${item.source_id}`;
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
        className="text-sm font-medium text-slate-700 underline-offset-4 hover:underline"
        to={`/workspaces/${workspaceId}/projects/${projectId}/files`}
      >
        Back to project files
      </Link>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">File activity</h1>
        <p className="mt-1 break-all text-sm text-slate-600">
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
                  <article className="space-y-3 rounded-lg border border-slate-200 bg-white p-5">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <h2 className="font-semibold capitalize text-slate-900">{title}</h2>
                        <p className="mt-1 text-sm capitalize text-slate-700">
                          Status: {item.status.replaceAll("_", " ")}
                        </p>
                      </div>
                      <Link
                        className="text-sm font-medium text-slate-700 underline-offset-4 hover:underline"
                        to={getActivityHref(item, workspaceId, projectId, fileAssetId)}
                      >
                        View details
                      </Link>
                    </div>
                    <dl className="grid gap-2 text-sm text-slate-600 sm:grid-cols-2">
                      <div>
                        <dt className="font-medium text-slate-700">Created</dt>
                        <dd><time dateTime={item.created_at}>{formatTimestamp(item.created_at)}</time></dd>
                      </div>
                      <div>
                        <dt className="font-medium text-slate-700">Updated</dt>
                        <dd><time dateTime={item.updated_at}>{formatTimestamp(item.updated_at)}</time></dd>
                      </div>
                      <div>
                        <dt className="font-medium text-slate-700">Attempts</dt>
                        <dd>{item.attempt_count}</dd>
                      </div>
                      {item.last_error_code && (
                        <div>
                          <dt className="font-medium text-slate-700">Failure code</dt>
                          <dd className="break-all text-red-900">{item.last_error_code}</dd>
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
            <p aria-live="polite" className="text-sm text-slate-600">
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
```

## Frontend behavior

- The activity route is nested under the existing `ProtectedRoute`/`AppShell` branch.
- The file list adds navigation only; `catalogApi.projectFiles(projectId, 100, cursor)` and its pagination response remain unchanged.
- The API wrapper URL-encodes the file ID, includes the page limit, and adds a cursor only when present.
- The page uses TanStack Query, shows loading/empty/error states, retains cursors for backward navigation, renders timestamps/attempts/safe error codes, and links each source type to its established workflow screen.