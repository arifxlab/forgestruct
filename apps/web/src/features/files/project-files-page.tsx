import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";

import { ApiError } from "@/api/client";
import { catalogApi, type FileCursor, type ProjectFilePageResponse } from "@/api/catalog";
import { filesApi, type ExtractionKind, type FileAsset } from "@/api/files";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import {
  getStoredFilePurgeOperations,
  rememberFilePurgeOperation,
} from "@/features/files/file-purge-tracking";
import { BatchUploadPanel } from "@/features/files/batch-upload-panel";
import { describeFormat, describeScan } from "@/features/files/inspection";
import { saveDownload } from "@/features/csv-export/download";
import { useProjectAccess } from "@/features/projects/use-project-access";
import { AIAnalysisPanel } from "@/features/ai/ai-analysis-panel";
import { ProjectSearchPanel } from "@/features/search/project-search-panel";

function getDeletionErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) {
    return "We couldn't confirm whether deletion was accepted. The file may already be tombstoned; retrying is safe and returns the same purge operation.";
  }

  if (error.status === 401) {
    return "Your session has expired. Sign in again, then retry the deletion request.";
  }
  if (error.status === 403) {
    return "You don't have permission to delete this file.";
  }
  if (error.status === 404) {
    return "This file could not be found or is no longer available.";
  }
  if (error.status === 409) {
    return `The deletion request conflicted with the current file state. ${error.message}`;
  }
  if (error.status === 503) {
    return `Deletion could not be accepted because cleanup coverage is incomplete. ${error.message}`;
  }
  return `The deletion request failed (HTTP ${error.status}). ${error.message}`;
}

const PROJECT_INVENTORY_EXTENSIONS = new Set([
  ".asm", ".bash", ".c", ".cc", ".cjs", ".conf", ".cpp", ".cs", ".css", ".cxx",
  ".dart", ".dockerfile", ".ex", ".exs", ".go", ".gradle", ".graphql", ".h", ".hpp",
  ".html", ".ini", ".java", ".js", ".json", ".jsx", ".kt", ".kts", ".less", ".lua",
  ".md", ".mjs", ".php", ".pl", ".properties", ".ps1", ".py", ".pyi", ".rb", ".rs",
  ".sass", ".scala", ".sc", ".scss", ".sh", ".sql", ".swift", ".toml", ".ts", ".tsx",
  ".txt", ".vue", ".xml", ".yaml", ".yml", ".zsh",
]);
const PROJECT_INVENTORY_FILENAMES = new Set([
  ".dockerignore", ".editorconfig", ".gitattributes", ".gitignore", "cmakelists.txt",
  "dockerfile", "makefile", "package.json", "pyproject.toml", "requirements.txt",
]);
const FILE_UPLOAD_ACCEPT = [
  ".pdf",
  ".docx",
  ".xlsx",
  ".csv",
  ".zip",
  ...PROJECT_INVENTORY_EXTENSIONS,
  ...Array.from(PROJECT_INVENTORY_FILENAMES).filter((filename) => filename.startsWith(".")),
].join(",");
const DEFAULT_MAX_UPLOAD_SIZE_BYTES = 100 * 1024 * 1024;

function supportsProjectInventoryFilename(filename: string): boolean {
  const normalizedFilename = filename.toLowerCase();
  const extension = normalizedFilename.slice(normalizedFilename.lastIndexOf("."));
  return normalizedFilename.endsWith(".zip")
    || PROJECT_INVENTORY_FILENAMES.has(normalizedFilename)
    || PROJECT_INVENTORY_EXTENSIONS.has(extension);
}

function supportsProjectInventory(file: FileAsset): boolean {
  return supportsProjectInventoryFilename(file.original_filename);
}

function getTransformationSourceFormat(
  extension: string | null,
): "csv" | "json" | "xlsx" | null {
  const format = extension?.toLowerCase().replace(/^\./, "");
  return format === "csv" || format === "json" || format === "xlsx" ? format : null;
}

export function ProjectFilesPage() {
  const { workspaceId = "", projectId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [cursorStack, setCursorStack] = useState<(FileCursor | null)[]>([null]);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [filePendingDeletion, setFilePendingDeletion] = useState<FileAsset | null>(null);
  const [recentPurgeOperations, setRecentPurgeOperations] = useState(() =>
    getStoredFilePurgeOperations(projectId),
  );
  const [searchPanelVersion, setSearchPanelVersion] = useState(0);
  const [idempotencyKey, setIdempotencyKey] = useState<string | null>(null);
  const [uploadProgress, setUploadProgress] = useState<{ loaded: number; total: number | null } | null>(null);
  const cursor = cursorStack[cursorStack.length - 1] ?? null;
  const {
    project,
    canWrite,
    isViewer,
    isArchived,
    hasError: accessError,
    error: accessErrorDetails,
    retry: retryAccess,
  } =
    useProjectAccess(workspaceId, projectId);
  useEffect(() => {
    setRecentPurgeOperations(getStoredFilePurgeOperations(projectId));
  }, [projectId]);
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
  const download = useMutation({
    mutationFn: (file: FileAsset) => filesApi.download(file.id),
    onSuccess: ({ blob }, file) => saveDownload({ blob, filename: file.original_filename }),
  });
  const projectInventory = useMutation({
    mutationFn: (fileAssetId: string) => filesApi.startProjectInventory(fileAssetId),
    onSuccess: (operation, fileAssetId) => {
      navigate(
        `/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/project-inventory/${operation.id}`,
      );
    },
  });
  function invalidateFileViews(fileAssetId: string) {
    setSearchPanelVersion((version) => version + 1);
    for (const queryKey of [
      ["project-files", projectId],
      ["project-search", projectId],
      ["file-asset", fileAssetId],
      ["file-details", fileAssetId],
      ["file-activity", fileAssetId],
      ["pdf-extraction", fileAssetId],
      ["docx-extraction", fileAssetId],
      ["xlsx-extraction", fileAssetId],
      ["xlsx-cells", fileAssetId],
      ["csv-extraction", fileAssetId],
      ["xlsx-csv-transformation", fileAssetId],
      ["processing-operation"],
    ]) {
      void queryClient.invalidateQueries({ queryKey });
    }
  }
  const deletion = useMutation({
    mutationFn: (fileAssetId: string) => filesApi.delete(fileAssetId),
    onSuccess: (accepted, fileAssetId) => {
      const tracking = rememberFilePurgeOperation(projectId, accepted.operation_id);
      setRecentPurgeOperations(tracking.operations);
      setFilePendingDeletion(null);
      setCursorStack([null]);
      queryClient.setQueriesData<ProjectFilePageResponse>(
        { queryKey: ["project-files", projectId] },
        (current) => current
          ? { ...current, items: current.items.filter((file) => file.id !== fileAssetId) }
          : current,
      );
      invalidateFileViews(fileAssetId);
      navigate(
        `/workspaces/${workspaceId}/projects/${projectId}/file-purges/${accepted.operation_id}`,
        { state: { trackingPersisted: tracking.persisted } },
      );
    },
    onError: (_error, fileAssetId) => {
      setCursorStack([null]);
      invalidateFileViews(fileAssetId);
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
      case ".csv":
        return "csv";
      case ".txt":
        return "txt";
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
        className="text-sm font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
        to={`/workspaces/${workspaceId}/projects`}
      >
        ← All projects
      </Link>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{project?.name ?? "Project files"}</h1>
        <p className="mt-1 text-sm text-muted-foreground">Registered files in this project.</p>
        <Link
          className="mt-2 inline-flex text-sm font-medium text-primary underline-offset-4 hover:underline"
          to={`/workspaces/${workspaceId}/projects/${projectId}/registrations`}
        >
          Uploads and quarantine
        </Link>
      </div>
      {isViewer && (
        <p className="rounded-md bg-muted p-3 text-sm text-muted-foreground" role="status">
          This workspace is read only for your account.
        </p>
      )}
      {isArchived && (
        <p className="rounded-md bg-muted p-3 text-sm text-muted-foreground" role="status">
          This project is archived and read only.
        </p>
      )}
      {accessError && (
        <div className="space-y-2">
          <p className="text-sm text-destructive" role="alert">
            Workspace permissions could not be verified; write actions are unavailable.
          </p>
          <ErrorState error={accessErrorDetails} onRetry={retryAccess} />
        </div>
      )}
      <ProjectSearchPanel
        key={`${projectId}:${searchPanelVersion}`}
        projectId={projectId}
        workspaceId={workspaceId}
      />
      <AIAnalysisPanel
        canWrite={canWrite}
        files={files.data?.items ?? []}
        filesLoading={files.isPending}
        projectId={projectId}
      />
      {recentPurgeOperations.length > 0 && (
        <section
          aria-labelledby="recent-file-deletions-heading"
          className="space-y-3 rounded-lg border border-border bg-card p-5"
        >
          <h2 className="font-semibold" id="recent-file-deletions-heading">Recent file deletions</h2>
          <ul className="space-y-2">
            {recentPurgeOperations.map((operation) => (
              <li className="flex flex-wrap items-center justify-between gap-2 text-sm" key={operation.operationId}>
                <span className="text-muted-foreground">
                  Requested {new Date(operation.requestedAt).toLocaleString()}
                </span>
                <Link
                  className="font-medium text-primary underline-offset-4 hover:underline"
                  to={`/workspaces/${workspaceId}/projects/${projectId}/file-purges/${operation.operationId}`}
                >
                  View purge status {operation.operationId.slice(0, 8)}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
      {canWrite && (
        <section className="space-y-3 rounded-lg border border-border bg-card p-5" aria-labelledby="upload-heading">
          <div>
            <h2 className="font-semibold" id="upload-heading">Upload a file</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              The file picker highlights documents, ZIP archives, and recognized software project files. Other formats may also be registered, but extraction and inventory actions depend on the file type.
            </p>
            <p className="mt-2 text-xs text-muted-foreground">
              The backend default maximum upload size is {(DEFAULT_MAX_UPLOAD_SIZE_BYTES / (1024 * 1024)).toFixed(0)} MiB. Deployments can configure a different limit; the server response is authoritative.
            </p>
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
                accept={FILE_UPLOAD_ACCEPT}
                className="block min-h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm file:mr-3 file:rounded file:border-0 file:bg-muted file:px-3 file:py-1"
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
            {selectedFile && !getExtractionKind(`.${selectedFile.name.split(".").pop()?.toLowerCase() ?? ""}`) && !supportsProjectInventoryFilename(selectedFile.name) && (
              <p className="w-full rounded-md bg-muted p-3 text-sm text-muted-foreground" role="status">
                This format has no built-in extraction or project-inventory action. The backend may still register it as an original file if it meets the configured upload limit.
              </p>
            )}
            <Button disabled={!selectedFile || !idempotencyKey || upload.isPending} type="submit">
              {upload.isPending ? "Uploading…" : "Upload"}
            </Button>
          </form>
          {upload.isError && upload.error instanceof ApiError && upload.error.status === 413 && (
            <p className="text-sm text-destructive" role="alert">
              The server rejected this file because it exceeds the configured maximum. The default is 100 MiB, but this deployment may use a different limit.
            </p>
          )}
          {upload.isPending && (
            <div className="space-y-1" role="status">
              <progress aria-label="Upload progress" className="w-full accent-primary" max={100} value={uploadPercentage} />
              <p className="text-sm text-muted-foreground">
                Uploading {selectedFile?.name ?? "file"}{uploadPercentage === undefined ? "…" : ` · ${uploadPercentage}%`}
              </p>
            </div>
          )}
          {upload.isError && <ErrorState error={upload.error} onRetry={retryUpload} />}
        </section>
      )}
      {canWrite && <BatchUploadPanel key={projectId} projectId={projectId} workspaceId={workspaceId} />}
      {download.isError && <ErrorState error={download.error} />}
      {extraction.isError && <ErrorState error={extraction.error} onRetry={retryExtraction} />}
      {projectInventory.isError && (
        <ErrorState
          error={projectInventory.error}
          onRetry={() => {
            if (projectInventory.variables) {
              projectInventory.mutate(projectInventory.variables);
            }
          }}
        />
      )}
      {files.isPending && <LoadingState label="Loading files…" />}
      {files.isError && <ErrorState error={files.error} onRetry={files.refetch} />}
      {files.data?.items.length === 0 && <EmptyState>No files have been registered in this project.</EmptyState>}
      {files.data && files.data.items.length > 0 && (
        <>
          <div className="overflow-x-auto rounded-lg border border-border bg-card">
            <table className="w-full min-w-[36rem] text-left text-sm">
              <caption className="sr-only">Files registered in this project</caption>
              <thead className="border-b border-border bg-muted text-xs uppercase tracking-wide text-muted-foreground">
                <tr>
                  <th className="px-4 py-3" scope="col">Filename</th>
                  <th className="px-4 py-3" scope="col">Type</th>
                  <th className="px-4 py-3" scope="col">Size</th>
                  <th className="px-4 py-3" scope="col">Status</th>
                  <th className="px-4 py-3" scope="col">Added</th>
                  <th className="px-4 py-3" scope="col">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {files.data.items.map((file) => (
                  <tr key={file.id}>
                    <th className="max-w-xs break-words px-4 py-3 font-medium text-foreground" scope="row">
                      {file.relative_path ?? file.original_filename}
                      <details className="mt-1 text-xs">
                        <summary className="cursor-pointer font-normal text-primary underline-offset-4 hover:underline">File details</summary>
                        <dl className="mt-2 space-y-1 rounded-md border border-border bg-background p-2 font-normal">
                          <div><dt className="text-muted-foreground">File ID</dt><dd className="break-all font-mono">{file.id}</dd></div>
                          <div><dt className="text-muted-foreground">SHA-256</dt><dd className="break-all font-mono">{file.sha256}</dd></div>
                          <div><dt className="text-muted-foreground">Declared media type</dt><dd className="break-all">{file.declared_media_type ?? "Not provided"}</dd></div>
                          <div>
                            <dt className="text-muted-foreground">Identified format</dt>
                            <dd>
                              {describeFormat(file)}
                              {file.extension_mismatch && " · does not match the file extension"}
                            </dd>
                          </div>
                          <div><dt className="text-muted-foreground">Malware scan</dt><dd>{describeScan(file)}</dd></div>
                          <div><dt className="text-muted-foreground">Project ID</dt><dd className="break-all font-mono">{projectId}</dd></div>
                        </dl>
                      </details>
                    </th>
                    <td className="px-4 py-3 text-muted-foreground">{file.original_extension ?? "—"}</td>
                    <td className="px-4 py-3 text-muted-foreground">{file.size_bytes.toLocaleString()} bytes</td>
                    <td className="px-4 py-3 capitalize text-muted-foreground">{file.status.replaceAll("_", " ")}</td>
                    <td className="px-4 py-3 text-muted-foreground">{new Date(file.created_at).toLocaleDateString()}</td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap items-center gap-3">
                        <Link
                          className="font-medium text-primary underline-offset-4 hover:underline"
                          to={`/workspaces/${workspaceId}/projects/${projectId}/files/${file.id}/activity`}
                        >
                          Activity
                        </Link>
                        {file.status === "available" && (
                          <Button
                            aria-label={`Download ${file.original_filename}`}
                            disabled={download.isPending}
                            onClick={() => download.mutate(file)}
                            type="button"
                            variant="outline"
                          >
                            Download
                          </Button>
                        )}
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
                          <span className="text-muted-foreground">Not available</span>
                        ) : (
                          <span className="text-muted-foreground">Read only</span>
                        )}
                        {canWrite && file.status === "available" && supportsProjectInventory(file) && (
                          <Button
                            disabled={projectInventory.isPending}
                            onClick={() => projectInventory.mutate(file.id)}
                            type="button"
                            variant="outline"
                          >
                            {projectInventory.isPending && projectInventory.variables === file.id
                              ? "Starting inventory…"
                              : "Build inventory"}
                          </Button>
                        )}
                        {getTransformationSourceFormat(file.original_extension) && file.status === "available" && (
                          <Link
                            aria-label={`Transform ${file.original_filename}`}
                            className="font-medium text-primary underline-offset-4 hover:underline"
                            to={`/workspaces/${workspaceId}/projects/${projectId}/files/${file.id}/transformation-capabilities?source_format=${getTransformationSourceFormat(file.original_extension)}`}
                          >
                            Transform
                          </Link>
                        )}
                        {canWrite && (
                          <Button
                            aria-label={`Delete ${file.original_filename}`}
                            onClick={() => {
                              deletion.reset();
                              setFilePendingDeletion(file);
                            }}
                            type="button"
                            variant="outline"
                          >
                            Delete
                          </Button>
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
            <p className="text-sm text-muted-foreground" aria-live="polite">Page {cursorStack.length}</p>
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
      {filePendingDeletion && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/40 p-4">
          <section
            aria-describedby="delete-file-description"
            aria-labelledby="delete-file-heading"
            aria-modal="true"
            className="w-full max-w-lg space-y-4 rounded-lg border border-border bg-card p-6 shadow-xl"
            role="alertdialog"
          >
            <div>
              <h2 className="text-lg font-semibold" id="delete-file-heading">
                Delete {filePendingDeletion.original_filename}?
              </h2>
              <p className="mt-2 text-sm text-muted-foreground" id="delete-file-description">
                This immediately removes access to the file and starts permanent cleanup of its stored content and derived data.
              </p>
            </div>
            {deletion.isError && (
              <p className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive" role="alert">
                {getDeletionErrorMessage(deletion.error)}
              </p>
            )}
            <div className="flex flex-wrap justify-end gap-3">
              <Button
                disabled={deletion.isPending}
                onClick={() => {
                  setFilePendingDeletion(null);
                  deletion.reset();
                }}
                type="button"
                variant="outline"
              >
                Cancel
              </Button>
              <Button
                disabled={deletion.isPending}
                onClick={() => deletion.mutate(filePendingDeletion.id)}
                type="button"
                variant="destructive"
              >
                {deletion.isPending
                  ? "Submitting deletion…"
                  : deletion.isError
                    ? "Retry deletion request"
                    : "Delete file"}
              </Button>
            </div>
          </section>
        </div>
      )}
    </section>
  );
}