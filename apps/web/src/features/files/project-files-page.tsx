import { useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";

import { catalogApi, type FileCursor } from "@/api/catalog";
import { filesApi, type ExtractionKind } from "@/api/files";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { useProjectAccess } from "@/features/projects/use-project-access";
import { ProjectSearchPanel } from "@/features/search/project-search-panel";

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
      case ".csv":
        return "csv";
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
      <ProjectSearchPanel key={projectId} projectId={projectId} workspaceId={workspaceId} />
      {canWrite && (
        <section className="space-y-3 rounded-lg border border-slate-200 bg-white p-5" aria-labelledby="upload-heading">
          <div>
            <h2 className="font-semibold" id="upload-heading">Upload a file</h2>
            <p className="mt-1 text-sm text-slate-600">PDF, DOCX, XLSX, and CSV files are supported.</p>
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
                accept=".pdf,.docx,.xlsx,.csv"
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