import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { ApiError } from "@/api/client";
import { filesApi } from "@/api/files";
import { batchesApi, type BatchSourceType } from "@/api/registrations";
import { ErrorState } from "@/components/feedback";
import { Button } from "@/components/ui/button";

const PARALLEL_UPLOADS = 2;
const MAX_ATTEMPTS = 5;
const MAX_WAIT_SECONDS = 60;

type UploadState = "waiting" | "uploading" | "accepted" | "failed";

interface QueuedFile {
  /** Also the idempotency key, so that a retry can never register the file twice. */
  key: string;
  file: File;
  relativePath: string | null;
  state: UploadState;
  progress: number | null;
  error: string | null;
}

/** The wait before another attempt, if the server refused the upload only for now. */
function waitBeforeRetry(error: unknown): number | null {
  if (!(error instanceof ApiError) || (error.status !== 429 && error.status !== 503)) return null;
  if (error.retryAfterSeconds === undefined) return null;
  return Math.min(Math.max(error.retryAfterSeconds, 1), MAX_WAIT_SECONDS);
}

function errorText(error: unknown): string {
  if (error instanceof ApiError && error.status === 413) {
    return "The file is larger than this server accepts.";
  }
  return error instanceof Error ? error.message : "The upload failed.";
}

function queueFiles(files: FileList | null, sourceType: BatchSourceType): QueuedFile[] {
  return Array.from(files ?? []).map((file) => ({
    key: crypto.randomUUID(),
    file,
    relativePath: sourceType === "directory" ? file.webkitRelativePath || file.name : null,
    state: "waiting",
    progress: null,
    error: null,
  }));
}

interface BatchUploadPanelProps {
  workspaceId: string;
  projectId: string;
}

export function BatchUploadPanel({ workspaceId, projectId }: BatchUploadPanelProps) {
  const queryClient = useQueryClient();
  const [queue, setQueue] = useState<QueuedFile[]>([]);
  const [sourceType, setSourceType] = useState<BatchSourceType>("multiple_files");
  const [batchId, setBatchId] = useState<string | null>(null);
  const [isRunning, setIsRunning] = useState(false);
  const [isClosed, setIsClosed] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const isMounted = useRef(true);

  useEffect(() => {
    isMounted.current = true;
    return () => {
      // Files that have not started stay unsent; the batch page shows what was accepted.
      isMounted.current = false;
    };
  }, []);
  useEffect(() => {
    if (!isRunning) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [isRunning]);

  function select(files: FileList | null, chosen: BatchSourceType) {
    setSourceType(chosen);
    setQueue(queueFiles(files, chosen));
    setBatchId(null);
    setIsClosed(false);
    setError(null);
  }

  function update(key: string, change: Partial<QueuedFile>) {
    setQueue((current) =>
      current.map((item) => (item.key === key ? { ...item, ...change } : item)));
  }

  async function uploadOne(item: QueuedFile, batch: string, attempt = 1): Promise<boolean> {
    update(item.key, { state: "uploading", progress: 0, error: null });
    try {
      await filesApi.upload(
        projectId,
        item.file,
        item.key,
        ({ loaded, total }) =>
          update(item.key, { progress: total ? Math.round((loaded / total) * 100) : null }),
        { id: batch, relativePath: item.relativePath },
      );
      update(item.key, { state: "accepted", progress: 100 });
      return true;
    } catch (failure) {
      const seconds = attempt < MAX_ATTEMPTS ? waitBeforeRetry(failure) : null;
      if (seconds !== null) {
        update(item.key, { state: "waiting", progress: null });
        await new Promise((resolve) => setTimeout(resolve, seconds * 1000));
        if (isMounted.current) return uploadOne(item, batch, attempt + 1);
      }
      update(item.key, { state: "failed", progress: null, error: errorText(failure) });
      return false;
    }
  }

  async function closeBatch(batch: string) {
    await batchesApi.close(projectId, batch, "complete");
    setIsClosed(true);
  }

  async function run() {
    setIsRunning(true);
    setError(null);
    try {
      let batch = batchId;
      if (batch === null) {
        const folder = queue[0]?.relativePath?.split("/")[0] ?? null;
        batch = (await batchesApi.create(projectId, sourceType, folder, queue.length)).id;
        setBatchId(batch);
      }
      const target = batch;
      const remaining = queue.filter((item) => item.state !== "accepted");
      let failures = 0;
      await Promise.all(Array.from({ length: PARALLEL_UPLOADS }, async () => {
        for (let next = remaining.shift(); next && isMounted.current; next = remaining.shift()) {
          if (!await uploadOne(next, target)) failures += 1;
        }
      }));
      // Leaving the page stops files that have not started, but not the end of a finished batch.
      if (failures === 0 && remaining.length === 0) await closeBatch(target);
    } catch (failure) {
      setError(failure);
    } finally {
      setIsRunning(false);
      for (const key of ["project-files", "registrations", "batches"]) {
        void queryClient.invalidateQueries({ queryKey: [key] });
      }
    }
  }

  async function finishWithoutFailed() {
    if (!batchId) return;
    setError(null);
    try {
      await closeBatch(batchId);
    } catch (failure) {
      setError(failure);
    }
  }

  const count = (state: UploadState) => queue.filter((item) => item.state === state).length;
  const accepted = count("accepted");
  const failed = count("failed");
  const inputClass = "block min-h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm file:mr-3 file:rounded file:border-0 file:bg-muted file:px-3 file:py-1";

  return (
    <section aria-labelledby="batch-upload-heading" className="space-y-4 rounded-lg border border-border bg-card p-5">
      <div>
        <h2 className="font-semibold" id="batch-upload-heading">Upload several files or a folder</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Each file is registered on its own, so one failure does not affect the others. A folder keeps the path of every file. Browsers leave out empty folders.
        </p>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="space-y-2 text-sm font-medium">
          <span className="block">Select several files</span>
          <input
            className={inputClass}
            disabled={isRunning}
            multiple
            onChange={(event) => select(event.target.files, "multiple_files")}
            type="file"
          />
        </label>
        <label className="space-y-2 text-sm font-medium">
          <span className="block">Select a folder</span>
          <input
            className={inputClass}
            disabled={isRunning}
            onChange={(event) => select(event.target.files, "directory")}
            type="file"
            webkitdirectory=""
          />
        </label>
      </div>
      {queue.length > 0 && (
        <>
          <p className="text-sm" role="status">
            {accepted} of {queue.length} files uploaded{failed > 0 && `, ${failed} failed`}
            {isClosed && ". The batch is complete; registration continues in the background."}
          </p>
          <ul aria-label="Selected files" className="max-h-80 divide-y divide-border overflow-y-auto rounded-md border border-border text-sm">
            {queue.map((item) => (
              <li className="flex flex-wrap items-center justify-between gap-2 px-3 py-2" key={item.key}>
                <span className="break-all">{item.relativePath ?? item.file.name}</span>
                <span className={item.state === "failed" ? "text-destructive" : "text-muted-foreground"}>
                  {item.state === "uploading"
                    ? `Uploading${item.progress === null ? "…" : ` ${item.progress}%`}`
                    : item.state === "failed" ? `Failed: ${item.error}` : item.state === "accepted" ? "Uploaded" : "Waiting"}
                </span>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-center gap-3">
            {accepted < queue.length && !isClosed && (
              <Button disabled={isRunning} onClick={() => void run()} type="button">
                {isRunning ? "Uploading…" : failed > 0 ? "Retry failed files" : `Upload ${queue.length} ${queue.length === 1 ? "file" : "files"}`}
              </Button>
            )}
            {!isRunning && failed > 0 && accepted > 0 && !isClosed && (
              <Button onClick={() => void finishWithoutFailed()} type="button" variant="outline">
                Finish without failed files
              </Button>
            )}
            {batchId && !isRunning && (
              <Link
                className="text-sm font-medium text-primary underline-offset-4 hover:underline"
                to={`/workspaces/${workspaceId}/projects/${projectId}/batches/${batchId}`}
              >
                View batch
              </Link>
            )}
          </div>
        </>
      )}
      {error !== null && <ErrorState error={error} />}
    </section>
  );
}
