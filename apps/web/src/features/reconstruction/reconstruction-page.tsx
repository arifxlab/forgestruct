import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { catalogApi, type FileCursor } from "@/api/catalog";
import {
  modernizationApi,
  reconstructionApi,
  type GeneratedProjectRevision,
  type ModernizationRun,
  type ReconstructionJob,
} from "@/api/reconstruction";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { OperationStatus } from "@/components/operation-status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useProjectAccess } from "@/features/projects/use-project-access";
import { ProjectScopePicker } from "@/features/projects/project-scope-picker";
import { RunControls, ValidationEvidence } from "@/features/reconstruction/run-evidence";

interface SelectedSource {
  fileAssetId: string;
  filename: string;
  sourcePath: string;
  role: string;
}

function label(value: string): string {
  return value.replaceAll("_", " ");
}

function dateTime(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString() : "—";
}

function isActiveRun(status: string): boolean {
  return status === "queued" || status === "running";
}

function isActiveJob(job: ReconstructionJob | undefined): boolean {
  return job?.status === "queued" || job?.status === "running";
}


function saveArchive(filename: string, blob: Blob): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

function ArtifactJson({ title, payload }: { title: string; payload: Record<string, unknown> }) {
  return (
    <details className="mt-3 rounded-md border border-border bg-muted/40 p-3">
      <summary className="cursor-pointer text-sm font-medium">{title}</summary>
      <pre className="mt-3 max-h-[32rem] overflow-auto whitespace-pre-wrap break-words text-xs leading-5 [overflow-wrap:anywhere]">
        {JSON.stringify(payload, null, 2)}
      </pre>
    </details>
  );
}

function HashValue({ labelText, value }: { labelText: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-muted-foreground">{labelText}</dt>
      <dd className="mt-1 break-all font-mono text-xs">{value}</dd>
    </div>
  );
}

export function ReconstructionPage() {
  const { workspaceId = "", projectId = "" } = useParams();
  if (!projectId || !workspaceId) return <ProjectScopePicker section="reconstruction" />;
  return <ProjectReconstructionPage workspaceId={workspaceId} projectId={projectId} />;
}

function ProjectReconstructionPage({ workspaceId, projectId }: { workspaceId: string; projectId: string }) {
  const { reconstructionProjectId = "", jobId = "" } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const {
    project,
    workspace,
    canWrite,
    isLoading: accessIsLoading,
    hasError: accessHasError,
    error: accessError,
    retry: retryAccess,
  } =
    useProjectAccess(workspaceId, projectId);
  const [sessionName, setSessionName] = useState("");
  const [reconstructionMode, setReconstructionMode] = useState<"analysis_only" | "reconstruction">("analysis_only");
  const [strategy, setStrategy] = useState<"faithful" | "modernization">("faithful");
  const [allowAiRepair, setAllowAiRepair] = useState(false);
  const [cursorStack, setCursorStack] = useState<(FileCursor | null)[]>([null]);
  const [selectedSources, setSelectedSources] = useState<SelectedSource[]>([]);
  const [selectedRevisionId, setSelectedRevisionId] = useState("");
  const [acknowledgePartial, setAcknowledgePartial] = useState(false);
  const cursor = cursorStack[cursorStack.length - 1] ?? null;
  const basePath = `/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/reconstruction`;
  const sessions = useQuery({
    queryKey: ["reconstruction-sessions", projectId],
    queryFn: () => reconstructionApi.sessions(projectId),
    enabled: Boolean(projectId),
  });
  const selectedSession = useQuery({
    queryKey: ["reconstruction-session", projectId, reconstructionProjectId],
    queryFn: () => reconstructionApi.session(projectId, reconstructionProjectId),
    enabled: Boolean(projectId && reconstructionProjectId),
  });
  const jobs = useQuery({
    queryKey: ["reconstruction-jobs", projectId, reconstructionProjectId],
    queryFn: () => reconstructionApi.jobs(projectId, reconstructionProjectId),
    enabled: Boolean(projectId && reconstructionProjectId),
    refetchInterval: (query) => query.state.data?.some(isActiveJob) ? 5_000 : false,
  });
  const currentJob = useQuery({
    queryKey: ["reconstruction-job", projectId, reconstructionProjectId, jobId],
    queryFn: () => reconstructionApi.job(projectId, reconstructionProjectId, jobId),
    enabled: Boolean(projectId && reconstructionProjectId && jobId),
    refetchInterval: (query) => isActiveJob(query.state.data) ? 5_000 : false,
  });
  const artifacts = useQuery({
    queryKey: ["reconstruction-artifacts", projectId, reconstructionProjectId, jobId],
    queryFn: () => reconstructionApi.artifacts(projectId, reconstructionProjectId, jobId),
    enabled: Boolean(projectId && reconstructionProjectId && jobId),
    refetchInterval: isActiveJob(currentJob.data) ? 5_000 : false,
  });
  const revisions = useQuery({
    queryKey: ["reconstruction-revisions", projectId, reconstructionProjectId, jobId],
    queryFn: () => reconstructionApi.revisions(projectId, reconstructionProjectId, jobId),
    enabled: Boolean(projectId && reconstructionProjectId && jobId),
    refetchInterval: isActiveJob(currentJob.data) ? 5_000 : false,
  });
  const packages = useQuery({
    queryKey: ["reconstruction-packages", projectId, reconstructionProjectId, jobId],
    queryFn: () => reconstructionApi.outputPackages(projectId, reconstructionProjectId, jobId),
    enabled: Boolean(projectId && reconstructionProjectId && jobId),
    refetchInterval: isActiveJob(currentJob.data) ? 5_000 : false,
  });
  const modernizationRuns = useQuery({
    queryKey: ["modernization-runs", projectId],
    queryFn: () => modernizationApi.runs(projectId),
    enabled: Boolean(projectId),
    refetchInterval: (query) => query.state.data?.some((run) => isActiveRun(run.status)) ? 5_000 : false,
  });
  const requestedModernizationId = searchParams.get("modernizationRunId");
  const hasRequestedModernizationId = searchParams.has("modernizationRunId");
  const selectedModernization = useMemo(
    () => {
      if (!modernizationRuns.data) return undefined;
      return hasRequestedModernizationId
        ? modernizationRuns.data.find((run) => run.id === requestedModernizationId)
        : modernizationRuns.data[0];
    },
    [hasRequestedModernizationId, modernizationRuns.data, requestedModernizationId],
  );
  const modernizationSelectionUnavailable = Boolean(
    hasRequestedModernizationId &&
    modernizationRuns.data &&
    !modernizationRuns.isFetching &&
    !modernizationRuns.isError &&
    !selectedModernization,
  );
  function selectModernization(id: string) {
    if (id ? searchParams.get("modernizationRunId") === id : !hasRequestedModernizationId) return;
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      if (id) next.set("modernizationRunId", id);
      else next.delete("modernizationRunId");
      return next;
    });
  }
  const modernizationPlan = useQuery({
    queryKey: ["modernization-plan", projectId, selectedModernization?.id],
    queryFn: () => modernizationApi.plan(projectId, selectedModernization?.id ?? ""),
    enabled: Boolean(selectedModernization?.id && selectedModernization.status === "succeeded"),
  });
  const sourceFiles = useQuery({
    queryKey: ["project-files", projectId, cursor],
    queryFn: () => catalogApi.projectFiles(projectId, 100, cursor),
    enabled: Boolean(projectId && reconstructionProjectId),
  });
  const createSession = useMutation({
    mutationFn: (displayName: string) => reconstructionApi.createSession(projectId, { display_name: displayName }),
    onSuccess: async (created) => {
      setSessionName("");
      await queryClient.invalidateQueries({ queryKey: ["reconstruction-sessions", projectId] });
      navigate(`${basePath}/${encodeURIComponent(created.id)}`);
    },
  });
  const createJob = useMutation({
    mutationFn: (request: Parameters<typeof reconstructionApi.createJob>[2]) =>
      reconstructionApi.createJob(projectId, reconstructionProjectId, request),
    onSuccess: async (created) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["reconstruction-jobs", projectId, reconstructionProjectId] }),
        queryClient.invalidateQueries({ queryKey: ["jobs"] }),
      ]);
      navigate(`${basePath}/${encodeURIComponent(reconstructionProjectId)}/jobs/${encodeURIComponent(created.id)}`);
    },
  });
  const startModernization = useMutation({
    mutationFn: (request: Parameters<typeof modernizationApi.start>[1]) => modernizationApi.start(projectId, request),
    onSuccess: async (created) => {
      selectModernization(created.id);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["modernization-runs", projectId] }),
        queryClient.invalidateQueries({ queryKey: ["jobs"] }),
      ]);
    },
  });
  const cancelModernization = useMutation({
    mutationFn: (run: ModernizationRun) => {
      if (!window.confirm("Cancel this modernization analysis run?")) {
        return Promise.reject(new Error("Action cancelled."));
      }
      return modernizationApi.cancel(projectId, run.id);
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["modernization-runs", projectId] });
    },
  });
  const downloadArchive = useMutation({
    mutationFn: async ({ kind, id }: { kind: "revision" | "package"; id: string }) => {
      if (kind === "revision") {
        return reconstructionApi.downloadRevision(projectId, reconstructionProjectId, jobId, id);
      }
      return reconstructionApi.downloadPackage(projectId, reconstructionProjectId, jobId, id);
    },
    onSuccess: ({ filename, blob }) => saveArchive(filename, blob),
  });

  useEffect(() => {
    setCursorStack([null]);
    setSelectedSources([]);
  }, [projectId]);

  function submitSession(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sessionName.trim()) createSession.mutate(sessionName.trim());
  }

  function toggleSource(file: { id: string; original_filename: string }, checked: boolean) {
    setSelectedSources((current) => checked
      ? [...current, { fileAssetId: file.id, filename: file.original_filename, sourcePath: file.original_filename, role: "source" }]
      : current.filter((source) => source.fileAssetId !== file.id));
  }

  function updateSource(fileAssetId: string, field: "sourcePath" | "role", value: string) {
    setSelectedSources((current) => current.map((source) =>
      source.fileAssetId === fileAssetId ? { ...source, [field]: value } : source,
    ));
  }

  function submitJob(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!reconstructionProjectId || selectedSources.length === 0) return;
    const generatesOutput = reconstructionMode === "reconstruction";
    createJob.mutate({
      strategy: generatesOutput ? strategy : "faithful",
      reconstruction_mode: reconstructionMode,
      ai_repair_enabled: generatesOutput && allowAiRepair,
      sources: selectedSources.map((source) => ({
        file_asset_id: source.fileAssetId,
        source_path: source.sourcePath.trim(),
        role: source.role.trim(),
      })),
    });
  }

  function submitModernization(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const revision = revisions.data?.find((item) => item.id === selectedRevisionId) ?? revisions.data?.[0];
    if (!currentJob.data || !revision) return;
    startModernization.mutate({
      reconstruction_job_id: currentJob.data.id,
      input_revision_id: revision.id,
      acknowledge_partial_baseline: revision.outcome === "partial" && acknowledgePartial,
      acknowledged_limitation_codes: revision.outcome === "partial" && acknowledgePartial
        ? revision.limitation_codes
        : [],
    });
  }

  if (accessIsLoading) return <LoadingState label="Checking project access…" />;
  if (accessHasError) return <ErrorState error={accessError} onRetry={retryAccess} />;
  if (!project || !workspace) return <EmptyState>This project is not available in the selected workspace.</EmptyState>;

  const canStart = canWrite && project.status === "active";
  const selectedSessionId = reconstructionProjectId;
  const hasSelectedJob = Boolean(jobId && currentJob.data);
  const revision = revisions.data?.find((item) => item.id === selectedRevisionId) ?? revisions.data?.[0];

  return (
    <section className="space-y-6">
      <Link
        className="text-sm font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
        to={`/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}`}
      >
        ← {project.name}
      </Link>
      <header>
        <h2 className="text-2xl font-semibold tracking-tight">Reconstruction</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Analyze a project’s registered source files, then review versioned evidence and outputs.
        </p>
      </header>

      {!canStart && (
        <p className="rounded-md border border-border bg-muted p-3 text-sm text-muted-foreground" role="status">
          {project.status === "active"
            ? "This project is read-only for your role. Ask a project writer to start a reconstruction."
            : `This project is ${label(project.status)} and cannot start reconstruction runs.`}
        </p>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Reconstruction sessions</CardTitle>
          <p className="text-sm text-muted-foreground">Sessions group durable runs for this project.</p>
        </CardHeader>
        <CardContent className="space-y-4">
          {sessions.isPending && <LoadingState label="Loading reconstruction sessions…" />}
          {sessions.isError && <ErrorState error={sessions.error} onRetry={() => void sessions.refetch()} />}
          {sessions.data?.length === 0 && <EmptyState>No reconstruction sessions have been created for this project.</EmptyState>}
          {sessions.data && sessions.data.length > 0 && (
            <ul className="divide-y divide-border rounded-md border border-border">
              {sessions.data.map((session) => (
                <li className="flex min-w-0 flex-wrap items-center justify-between gap-3 p-3" key={session.id}>
                  <div className="min-w-0">
                    <Link
                      className="break-words font-medium underline-offset-4 hover:underline"
                      to={`${basePath}/${encodeURIComponent(session.id)}`}
                    >
                      {session.display_name}
                    </Link>
                    <p className="mt-1 break-all font-mono text-xs text-muted-foreground">{session.id}</p>
                  </div>
                  <span className="text-xs text-muted-foreground">Created {dateTime(session.created_at)}</span>
                </li>
              ))}
            </ul>
          )}
          {canStart && (
            <form className="flex flex-col gap-3 border-t border-border pt-4 sm:flex-row sm:items-end" onSubmit={submitSession}>
              <div className="min-w-0 flex-1 space-y-2">
                <label className="text-sm font-medium" htmlFor="reconstruction-session-name">New session name</label>
                <Input
                  autoComplete="off"
                  id="reconstruction-session-name"
                  maxLength={150}
                  onChange={(event) => setSessionName(event.target.value)}
                  required
                  value={sessionName}
                />
              </div>
              <Button disabled={!sessionName.trim() || createSession.isPending} type="submit">
                {createSession.isPending ? "Creating…" : "Create session"}
              </Button>
            </form>
          )}
          {createSession.isError && <ErrorState error={createSession.error} />}
        </CardContent>
      </Card>

      {selectedSessionId && (
        <>
          {selectedSession.isPending && <LoadingState label="Loading session…" />}
          {selectedSession.isError && <ErrorState error={selectedSession.error} onRetry={() => void selectedSession.refetch()} />}
          {selectedSession.data && (
            <Card>
              <CardHeader>
                <CardTitle>{selectedSession.data.display_name}</CardTitle>
                <p className="break-all font-mono text-xs text-muted-foreground">Session {selectedSession.data.id}</p>
              </CardHeader>
              <CardContent>
                {jobs.isPending && <LoadingState label="Loading reconstruction runs…" />}
                {jobs.isError && <ErrorState error={jobs.error} onRetry={() => void jobs.refetch()} />}
                {jobs.data?.length === 0 && <EmptyState>This session does not have any runs yet.</EmptyState>}
                {jobs.data && jobs.data.length > 0 && (
                  <ul className="divide-y divide-border rounded-md border border-border">
                    {jobs.data.map((job) => (
                      <li className="flex min-w-0 flex-wrap items-center justify-between gap-3 p-3" key={job.id}>
                        <div className="min-w-0">
                          <Link
                            className="break-all font-mono text-xs font-medium underline-offset-4 hover:underline"
                            to={`${basePath}/${encodeURIComponent(selectedSessionId)}/jobs/${encodeURIComponent(job.id)}`}
                          >
                            Run {job.id}
                          </Link>
                          <p className="mt-1 text-sm capitalize text-muted-foreground">
                            {label(job.reconstruction_mode)} · {label(job.status)}{job.current_stage ? ` · ${label(job.current_stage)}` : ""}
                          </p>
                        </div>
                        <Badge variant={job.status === "succeeded" ? "success" : job.status === "failed" ? "warning" : "outline"}>
                          {job.outcome ? label(job.outcome) : label(job.status)}
                        </Badge>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          )}
        </>
      )}

      {selectedSession.data && canStart && (
        <Card>
          <CardHeader>
            <CardTitle>Start a reconstruction run</CardTitle>
            <p className="text-sm text-muted-foreground">
              Sources are pinned by project, path, and checksum when the backend accepts the run. Original uploads remain unchanged.
            </p>
          </CardHeader>
          <CardContent>
            <form className="space-y-5" onSubmit={submitJob}>
              <fieldset className="space-y-3">
                <legend className="text-sm font-medium">Choose available source files</legend>
                {sourceFiles.isPending && <LoadingState label="Loading project files…" />}
                {sourceFiles.isError && <ErrorState error={sourceFiles.error} onRetry={() => void sourceFiles.refetch()} />}
                {sourceFiles.data?.items.length === 0 && (
                  <div className="space-y-2">
                    <EmptyState>No files are available on this page. Upload and register source files first.</EmptyState>
                    <Link className="text-sm text-primary underline-offset-4 hover:underline" to={`/workspaces/${workspaceId}/projects/${projectId}/files`}>Open project Files</Link>
                  </div>
                )}
                {sourceFiles.data && sourceFiles.data.items.length > 0 && (
                  <>
                    <ul className="divide-y divide-border rounded-md border border-border">
                      {sourceFiles.data.items.map((file) => (
                        <li className="flex min-w-0 items-start gap-3 p-3" key={file.id}>
                          <input
                            aria-label={`Select ${file.original_filename}`}
                            checked={selectedSources.some((source) => source.fileAssetId === file.id)}
                            className="mt-1 h-4 w-4 accent-primary focus-visible:ring-2 focus-visible:ring-ring"
                            disabled={file.status !== "available"}
                            onChange={(event) => toggleSource(file, event.target.checked)}
                            type="checkbox"
                          />
                          <div className="min-w-0 flex-1">
                            <p className="break-words text-sm font-medium">{file.original_filename}</p>
                            <p className="mt-1 break-all font-mono text-xs text-muted-foreground">
                              {file.size_bytes.toLocaleString()} bytes · {label(file.status)} · SHA-256 {file.sha256}
                            </p>
                            {file.status !== "available" && <p className="mt-1 text-xs text-muted-foreground">Only available registered files can be selected.</p>}
                          </div>
                        </li>
                      ))}
                    </ul>
                    <nav aria-label="Source file pages" className="flex items-center justify-between gap-3">
                      <Button
                        disabled={cursorStack.length === 1 || sourceFiles.isFetching}
                        onClick={() => setCursorStack((current) => current.slice(0, -1))}
                        type="button"
                        variant="outline"
                      >Previous files</Button>
                      <span className="text-xs text-muted-foreground">Page {cursorStack.length}</span>
                      <Button
                        disabled={!sourceFiles.data.next_after_created_at || !sourceFiles.data.next_after_id || sourceFiles.isFetching}
                        onClick={() => {
                          const page = sourceFiles.data;
                          if (page?.next_after_created_at && page.next_after_id) {
                            setCursorStack((current) => [...current, {
                              after_created_at: page.next_after_created_at as string,
                              after_id: page.next_after_id as string,
                            }]);
                          }
                        }}
                        type="button"
                        variant="outline"
                      >Next files</Button>
                    </nav>
                  </>
                )}
              </fieldset>
              {selectedSources.length > 0 && (
                <fieldset className="space-y-3 rounded-md border border-border p-3">
                  <legend className="px-1 text-sm font-medium">Source manifest ({selectedSources.length} selected)</legend>
                  {selectedSources.map((source) => (
                    <div className="grid gap-3 sm:grid-cols-2" key={source.fileAssetId}>
                      <div className="min-w-0 space-y-2">
                        <label className="text-xs font-medium" htmlFor={`source-path-${source.fileAssetId}`}>Source path · {source.filename}</label>
                        <Input
                          autoComplete="off"
                          id={`source-path-${source.fileAssetId}`}
                          maxLength={1024}
                          onChange={(event) => updateSource(source.fileAssetId, "sourcePath", event.target.value)}
                          required
                          value={source.sourcePath}
                        />
                      </div>
                      <div className="space-y-2">
                        <label className="text-xs font-medium" htmlFor={`source-role-${source.fileAssetId}`}>Source role</label>
                        <Input
                          autoComplete="off"
                          id={`source-role-${source.fileAssetId}`}
                          maxLength={64}
                          onChange={(event) => updateSource(source.fileAssetId, "role", event.target.value)}
                          required
                          value={source.role}
                        />
                      </div>
                    </div>
                  ))}
                  {selectedSources.length > 250 && (
                    <p className="text-sm text-destructive" role="alert">The backend accepts at most 250 source files per run.</p>
                  )}
                </fieldset>
              )}
              <div className="space-y-2">
                <label className="text-sm font-medium" htmlFor="reconstruction-mode">Run mode</label>
                <select
                  className="min-h-10 w-full max-w-xl rounded-md border border-input bg-background px-3 text-sm focus-visible:ring-2 focus-visible:ring-ring"
                  id="reconstruction-mode"
                  onChange={(event) => setReconstructionMode(event.target.value as typeof reconstructionMode)}
                  value={reconstructionMode}
                >
                  <option value="analysis_only">Analysis only — produce source evidence and a plan</option>
                  <option value="reconstruction">Reconstruction — generate, validate, and package when supported</option>
                </select>
                <p className="text-xs text-muted-foreground">
                  Analysis-only runs do not generate or validate output. Reconstruction runs use the deterministic backend pipeline; validation and packaging are shown only as the backend reports them.
                </p>
              </div>
              {reconstructionMode === "reconstruction" && (
                <>
                  <div className="space-y-2">
                    <label className="text-sm font-medium" htmlFor="reconstruction-strategy">Strategy</label>
                    <select
                      className="min-h-10 w-full max-w-xl rounded-md border border-input bg-background px-3 text-sm focus-visible:ring-2 focus-visible:ring-ring"
                      id="reconstruction-strategy"
                      onChange={(event) => setStrategy(event.target.value as typeof strategy)}
                      value={strategy}
                    >
                      <option value="faithful">Faithful — keep the structure of the source</option>
                      <option value="modernization">Modernization — also share repeated regions and load pages on demand</option>
                    </select>
                  </div>
                  <div className="flex items-start gap-3">
                    <input
                      checked={allowAiRepair}
                      className="mt-1 h-4 w-4 accent-primary focus-visible:ring-2 focus-visible:ring-ring"
                      id="reconstruction-ai-repair"
                      onChange={(event) => setAllowAiRepair(event.target.checked)}
                      type="checkbox"
                    />
                    <div>
                      <label className="text-sm font-medium" htmlFor="reconstruction-ai-repair">Allow one AI-assisted repair if a check fails</label>
                      <p className="mt-1 text-xs text-muted-foreground">
                        This sends the generated files that failed, with detected secrets removed, to the AI provider of this server. An edited file must pass every check again and is marked for your review. Without a provider, or without this permission, a failed page becomes an inert copy of its source.
                      </p>
                    </div>
                  </div>
                </>
              )}
              <Button
                disabled={selectedSources.length === 0 || selectedSources.length > 250 || createJob.isPending}
                type="submit"
              >
                {createJob.isPending ? "Submitting run…" : "Start run"}
              </Button>
              {createJob.isError && (
                <ErrorState error={createJob.error} />
              )}
            </form>
          </CardContent>
        </Card>
      )}

      {hasSelectedJob && currentJob.data && (
        <ReconstructionRunDetails
          job={currentJob.data}
          projectId={projectId}
          artifacts={artifacts.data}
          artifactsError={artifacts.error}
          artifactsLoading={artifacts.isPending}
          basePath={basePath}
          downloadError={downloadArchive.error}
          downloadPending={downloadArchive.isPending}
          jobError={currentJob.error}
          jobLoading={currentJob.isPending}
          modernizationRuns={modernizationRuns.data}
          modernizationRunsError={modernizationRuns.error}
          modernizationRunsLoading={modernizationRuns.isPending}
          modernizationSelectionUnavailable={modernizationSelectionUnavailable}
          hasRequestedModernizationId={hasRequestedModernizationId}
          modernizationPlan={modernizationPlan.data}
          modernizationPlanError={modernizationPlan.error}
          modernizationPlanLoading={modernizationPlan.isPending}
          onRetryArtifacts={() => void artifacts.refetch()}
          onRetryJob={() => void currentJob.refetch()}
          onRetryModernizationPlan={() => void modernizationPlan.refetch()}
          onRetryModernizationRuns={() => void modernizationRuns.refetch()}
          onRetryPackages={() => void packages.refetch()}
          onRetryRevisions={() => void revisions.refetch()}
          onCancelModernization={() => {
            if (selectedModernization) cancelModernization.mutate(selectedModernization);
          }}
          onDownload={(kind, id) => downloadArchive.mutate({ kind, id })}
          onStartModernization={submitModernization}
          onSelectModernization={selectModernization}
          onSelectRevision={(id) => {
            setSelectedRevisionId(id);
            setAcknowledgePartial(false);
          }}
          onToggleAcknowledge={setAcknowledgePartial}
          packages={packages.data}
          packagesError={packages.error}
          packagesLoading={packages.isPending}
          revisions={revisions.data}
          revisionsError={revisions.error}
          revisionsLoading={revisions.isPending}
          selectedModernization={selectedModernization}
          requestedModernizationId={requestedModernizationId}
          selectedRevision={revision}
          acknowledgePartial={acknowledgePartial}
          canWrite={canStart}
          cancelError={cancelModernization.error}
          cancelPending={cancelModernization.isPending}
          jobQueryError={currentJob.isError}
          modernizationStartError={startModernization.error}
          modernizationStartPending={startModernization.isPending}
          sessionId={reconstructionProjectId}
          startModernizationDisabled={
            !currentJob.data || currentJob.data.status !== "succeeded" || !revision ||
            (revision.outcome === "partial" && (!acknowledgePartial || revision.limitation_codes.length === 0))
          }
        />
      )}
      {jobId && currentJob.isPending && <LoadingState label="Loading reconstruction run…" />}
      {jobId && currentJob.isError && !currentJob.data && <ErrorState error={currentJob.error} onRetry={() => void currentJob.refetch()} />}
    </section>
  );
}

function ReconstructionRunDetails({
  job,
  projectId,
  artifacts,
  artifactsError,
  artifactsLoading,
  basePath,
  downloadError,
  downloadPending,
  jobError,
  jobLoading,
  modernizationRuns,
  modernizationRunsError,
  modernizationRunsLoading,
  modernizationSelectionUnavailable,
  hasRequestedModernizationId,
  modernizationPlan,
  modernizationPlanError,
  modernizationPlanLoading,
  onRetryArtifacts,
  onRetryJob,
  onRetryModernizationPlan,
  onRetryModernizationRuns,
  onRetryPackages,
  onRetryRevisions,
  onCancelModernization,
  onDownload,
  onStartModernization,
  onSelectModernization,
  onSelectRevision,
  onToggleAcknowledge,
  packages,
  packagesError,
  packagesLoading,
  revisions,
  revisionsError,
  revisionsLoading,
  selectedModernization,
  requestedModernizationId,
  selectedRevision,
  acknowledgePartial,
  canWrite,
  cancelError,
  cancelPending,
  jobQueryError,
  modernizationStartError,
  modernizationStartPending,
  sessionId,
  startModernizationDisabled,
}: {
  job: ReconstructionJob;
  projectId: string;
  artifacts: Awaited<ReturnType<typeof reconstructionApi.artifacts>> | undefined;
  artifactsError: unknown;
  artifactsLoading: boolean;
  basePath: string;
  downloadError: unknown;
  downloadPending: boolean;
  jobError: unknown;
  jobLoading: boolean;
  modernizationRuns: ModernizationRun[] | undefined;
  modernizationRunsError: unknown;
  modernizationRunsLoading: boolean;
  modernizationSelectionUnavailable: boolean;
  hasRequestedModernizationId: boolean;
  modernizationPlan: Awaited<ReturnType<typeof modernizationApi.plan>> | undefined;
  modernizationPlanError: unknown;
  modernizationPlanLoading: boolean;
  onRetryArtifacts: () => void;
  onRetryJob: () => void;
  onRetryModernizationPlan: () => void;
  onRetryModernizationRuns: () => void;
  onRetryPackages: () => void;
  onRetryRevisions: () => void;
  onCancelModernization: () => void;
  onDownload: (kind: "revision" | "package", id: string) => void;
  onStartModernization: (event: FormEvent<HTMLFormElement>) => void;
  onSelectModernization: (id: string) => void;
  onSelectRevision: (id: string) => void;
  onToggleAcknowledge: (value: boolean) => void;
  packages: Awaited<ReturnType<typeof reconstructionApi.outputPackages>> | undefined;
  packagesError: unknown;
  packagesLoading: boolean;
  revisions: GeneratedProjectRevision[] | undefined;
  revisionsError: unknown;
  revisionsLoading: boolean;
  selectedModernization: ModernizationRun | undefined;
  requestedModernizationId: string | null;
  selectedRevision: GeneratedProjectRevision | undefined;
  acknowledgePartial: boolean;
  canWrite: boolean;
  cancelError: unknown;
  cancelPending: boolean;
  jobQueryError: boolean;
  modernizationStartError: unknown;
  modernizationStartPending: boolean;
  sessionId: string;
  startModernizationDisabled: boolean;
}) {
  const checkpointFailure = job.checkpoints.find((checkpoint) => checkpoint.status === "failed");

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <CardTitle>Reconstruction run</CardTitle>
              <p className="mt-1 break-all font-mono text-xs text-muted-foreground">{job.id}</p>
            </div>
            <OperationStatus outcome={job.outcome} status={job.status} />
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <dl className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
            <div><dt className="text-muted-foreground">Mode</dt><dd className="mt-1 capitalize">{label(job.reconstruction_mode)}</dd></div>
            <div><dt className="text-muted-foreground">Strategy</dt><dd className="mt-1 capitalize">{label(job.strategy)}</dd></div>
            <div><dt className="text-muted-foreground">Current stage</dt><dd className="mt-1">{job.current_stage ? label(job.current_stage) : "—"}</dd></div>
            <div><dt className="text-muted-foreground">Sources</dt><dd className="mt-1">{job.source_count}</dd></div>
            <div><dt className="text-muted-foreground">Created</dt><dd className="mt-1">{dateTime(job.created_at)}</dd></div>
            <div><dt className="text-muted-foreground">Last updated</dt><dd className="mt-1">{dateTime(job.updated_at)}</dd></div>
          </dl>
          <dl className="grid gap-3 border-t border-border pt-4 text-sm sm:grid-cols-2">
            <HashValue labelText="Pinned source manifest SHA-256" value={job.manifest_sha256} />
            <div><dt className="text-muted-foreground">Recovery count</dt><dd className="mt-1">{job.recovery_count}</dd></div>
          </dl>
          {jobError != null && <ErrorState error={jobError} onRetry={onRetryJob} />}
          {jobLoading && <LoadingState label="Refreshing run state…" />}
          {jobQueryError && <p className="text-xs text-muted-foreground">The current run could not be refreshed.</p>}
          {checkpointFailure?.last_error_code && (
            <p className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive" role="alert">
              Run failure code: {checkpointFailure.last_error_code}. Detailed worker diagnostics are not exposed here.
            </p>
          )}
          {activeJobNote(job)}
          {canWrite && <RunControls basePath={basePath} job={job} projectId={projectId} sessionId={sessionId} />}
          <div>
            <h3 className="text-sm font-semibold">Source manifest</h3>
            <ul className="mt-2 divide-y divide-border rounded-md border border-border">
              {job.sources.map((source) => (
                <li className="min-w-0 p-3" key={source.file_asset_id}>
                  <p className="break-words text-sm font-medium">{source.source_path}</p>
                  <p className="mt-1 break-words text-xs text-muted-foreground">{source.source_filename} · role {source.role} · {source.source_size_bytes.toLocaleString()} bytes</p>
                  <p className="mt-1 break-all font-mono text-xs text-muted-foreground">File asset {source.file_asset_id} · SHA-256 {source.source_sha256}</p>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3 className="text-sm font-semibold">Workflow checkpoints</h3>
            {job.checkpoints.length === 0 ? (
              <EmptyState>Stage checkpoints have not been reported yet.</EmptyState>
            ) : (
              <ul className="mt-2 grid gap-2 sm:grid-cols-2">
                {job.checkpoints.map((checkpoint) => (
                  <li className="min-w-0 rounded-md border border-border p-3" key={checkpoint.id}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-medium">{label(checkpoint.stage)}</span>
                      <Badge variant={checkpoint.status === "succeeded" ? "success" : checkpoint.status === "failed" ? "warning" : "outline"}>
                        {label(checkpoint.status)}
                      </Badge>
                    </div>
                    <p className="mt-2 text-xs text-muted-foreground">
                      Attempts {checkpoint.attempt_count} · recoveries {checkpoint.recovery_count}
                    </p>
                    <p className="mt-1 text-xs text-muted-foreground">Started {dateTime(checkpoint.started_at)} · finished {dateTime(checkpoint.finished_at)}</p>
                    {checkpoint.last_error_code && <p className="mt-1 text-xs text-destructive">Failure code: {checkpoint.last_error_code}</p>}
                  </li>
                ))}
              </ul>
            )}
            {job.reconstruction_mode === "analysis_only" && (
              <p className="mt-3 text-sm text-muted-foreground">Analysis-only mode does not enqueue generation, validation, repair, or packaging.</p>
            )}
            {job.reconstruction_mode === "reconstruction" && (
              <p className="mt-3 text-sm text-muted-foreground">Validation is an automated pipeline stage, not a separately startable action. The results of each check are listed below.</p>
            )}
          </div>
          <p className="text-xs text-muted-foreground">Status and stage evidence refresh from the backend while the run is active.</p>
        </CardContent>
      </Card>

      {job.reconstruction_mode === "reconstruction" && <ValidationEvidence job={job} projectId={projectId} sessionId={sessionId} />}

      <Card>
        <CardHeader>
          <CardTitle>Analysis report and reconstruction plan</CardTitle>
          <p className="text-sm text-muted-foreground">
            Payloads are returned by the project-scoped API. Findings may include observations, inferences, unknowns, and incomplete-coverage limitations.
          </p>
        </CardHeader>
        <CardContent>
          {artifactsLoading && <LoadingState label="Loading analysis artifacts…" />}
          {artifactsError != null && <ErrorState error={artifactsError} onRetry={onRetryArtifacts} />}
          {artifacts && !artifacts.report && !artifacts.plan && <EmptyState>Analysis artifacts are not available yet.</EmptyState>}
          {artifacts?.report && (
            <section className="space-y-3">
              <h3 className="font-medium">Latest analysis report · revision {artifacts.report.revision}</h3>
              <dl className="grid gap-3 text-xs sm:grid-cols-2">
                <div><dt className="text-muted-foreground">Report ID</dt><dd className="mt-1 break-all font-mono">{artifacts.report.id}</dd></div>
                <HashValue labelText="Report content SHA-256" value={artifacts.report.content_sha256} />
                <div><dt className="text-muted-foreground">Payload schema</dt><dd className="mt-1">{artifacts.report.payload_schema_version} · canonicalization {artifacts.report.canonicalization_version}</dd></div>
                <HashValue labelText="Source manifest SHA-256" value={artifacts.report.source_manifest_sha256} />
                {artifacts.report.parent_report_id && <div><dt className="text-muted-foreground">Parent report</dt><dd className="mt-1 break-all font-mono">{artifacts.report.parent_report_id} · revision {artifacts.report.parent_report_revision} · SHA-256 {artifacts.report.parent_report_sha256}</dd></div>}
              </dl>
              <p className="text-sm text-muted-foreground">The report payload contains source-analysis evidence, including behavior/UI signals and any recorded uncertainty or limitations.</p>
              <ArtifactJson payload={artifacts.report.payload} title="Review report payload" />
            </section>
          )}
          {artifacts?.plan && (
            <section className="mt-5 space-y-3 border-t border-border pt-5">
              <h3 className="font-medium">Reconstruction plan · revision {artifacts.plan.revision}</h3>
              <dl className="grid gap-3 text-xs sm:grid-cols-2">
                <div><dt className="text-muted-foreground">Plan ID</dt><dd className="mt-1 break-all font-mono">{artifacts.plan.id}</dd></div>
                <HashValue labelText="Plan content SHA-256" value={artifacts.plan.content_sha256} />
                <div><dt className="text-muted-foreground">Pinned report lineage</dt><dd className="mt-1 break-all font-mono">{artifacts.plan.analysis_report_id} · revision {artifacts.plan.analysis_report_revision}</dd></div>
                <HashValue labelText="Pinned report SHA-256" value={artifacts.plan.analysis_report_sha256} />
                <HashValue labelText="Plan source manifest SHA-256" value={artifacts.plan.source_manifest_sha256} />
                <div><dt className="text-muted-foreground">Plan schema / strategy</dt><dd className="mt-1">{artifacts.plan.payload_schema_version} · {label(artifacts.plan.strategy)}</dd></div>
              </dl>
              {artifacts.plan_report && (
                <p className="break-all rounded-md bg-muted p-3 text-xs">
                  Exact report used by this plan: {artifacts.plan_report.id} · revision {artifacts.plan_report.revision} · SHA-256 {artifacts.plan_report.content_sha256}
                </p>
              )}
              <ArtifactJson payload={artifacts.plan.payload} title="Review plan payload" />
            </section>
          )}
        </CardContent>
      </Card>

      {job.reconstruction_mode === "reconstruction" && (
        <Card>
          <CardHeader>
            <CardTitle>Generated revisions and output packages</CardTitle>
            <p className="text-sm text-muted-foreground">
              These are immutable backend artifacts. A successful package is not a claim of production readiness or behavioral equivalence.
            </p>
          </CardHeader>
          <CardContent className="space-y-5">
            {revisionsLoading && <LoadingState label="Loading generated revisions…" />}
            {revisionsError != null && <ErrorState error={revisionsError} onRetry={onRetryRevisions} />}
            {revisions?.length === 0 && <EmptyState>No generated revisions have been published for this run.</EmptyState>}
            {revisions?.map((item) => (
              <article className="space-y-3 rounded-md border border-border p-4" key={item.id}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="font-medium">Generated revision {item.revision_number}</h3>
                  <Badge variant={item.outcome === "success" ? "success" : "outline"}>{label(item.outcome)}</Badge>
                </div>
                <dl className="grid gap-3 text-xs sm:grid-cols-2">
                  <div><dt className="text-muted-foreground">Revision ID</dt><dd className="mt-1 break-all font-mono">{item.id}</dd></div>
                  <HashValue labelText="Archive SHA-256" value={item.archive_sha256} />
                  <div><dt className="text-muted-foreground">Archive size</dt><dd className="mt-1">{item.archive_size_bytes.toLocaleString()} bytes</dd></div>
                  <div><dt className="text-muted-foreground">Generator</dt><dd className="mt-1">{item.generator_version}</dd></div>
                  <div><dt className="text-muted-foreground">Report lineage</dt><dd className="mt-1 break-all font-mono">{item.analysis_report_id} · rev {item.analysis_report_revision}</dd></div>
                  <div><dt className="text-muted-foreground">Plan lineage</dt><dd className="mt-1 break-all font-mono">{item.reconstruction_plan_id} · rev {item.reconstruction_plan_revision}</dd></div>
                </dl>
                {item.limitation_codes.length > 0 && (
                  <p className="break-words text-sm text-muted-foreground">Limitations: {item.limitation_codes.map(label).join(", ")}</p>
                )}
                <Button disabled={downloadPending} onClick={() => onDownload("revision", item.id)} type="button" variant="outline">
                  {downloadPending ? "Preparing download…" : "Download generated revision"}
                </Button>
              </article>
            ))}
            {packagesLoading && <LoadingState label="Loading output packages…" />}
            {packagesError != null && <ErrorState error={packagesError} onRetry={onRetryPackages} />}
            {packages?.length === 0 && <EmptyState>No output packages are available for this run.</EmptyState>}
            {packages?.map((item) => (
              <article className="space-y-3 rounded-md border border-border p-4" key={item.id}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="font-medium">Output package · {item.package_version}</h3>
                  <Badge variant={item.outcome === "success" ? "success" : "outline"}>{label(item.outcome)}</Badge>
                </div>
                <dl className="grid gap-3 text-xs sm:grid-cols-2">
                  <div><dt className="text-muted-foreground">Package ID</dt><dd className="mt-1 break-all font-mono">{item.id}</dd></div>
                  <HashValue labelText="Package SHA-256" value={item.package_sha256} />
                  <div><dt className="text-muted-foreground">Package size</dt><dd className="mt-1">{item.package_size_bytes.toLocaleString()} bytes</dd></div>
                  <div><dt className="text-muted-foreground">Validation result IDs</dt><dd className="mt-1 break-all font-mono">{item.validation_result_ids.join(", ") || "None reported"}</dd></div>
                  <div className="sm:col-span-2"><dt className="text-muted-foreground">Mandatory profile versions</dt><dd className="mt-1 break-words">{Object.entries(item.mandatory_profile_versions).map(([name, version]) => `${label(name)} ${version}`).join(" · ") || "None reported"}</dd></div>
                </dl>
                {item.limitation_codes.length > 0 && <p className="text-sm text-muted-foreground">Limitations: {item.limitation_codes.map(label).join(", ")}</p>}
                <Button disabled={downloadPending} onClick={() => onDownload("package", item.id)} type="button" variant="outline">
                  {downloadPending ? "Preparing download…" : "Download output package"}
                </Button>
              </article>
            ))}
            {downloadError != null && <ErrorState error={downloadError} />}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Modernization analysis</CardTitle>
          <p className="text-sm text-muted-foreground">
            This is a separate analysis over a generated revision. It does not execute modernization, generate patches, or change the source project.
          </p>
        </CardHeader>
        <CardContent className="space-y-4">
          {modernizationRunsLoading && <LoadingState label="Loading modernization analyses…" />}
          {modernizationRunsError != null && <ErrorState error={modernizationRunsError} onRetry={onRetryModernizationRuns} />}
          {modernizationRuns?.length === 0 && !hasRequestedModernizationId && <EmptyState>No modernization analyses have been started for this project.</EmptyState>}
          {modernizationSelectionUnavailable && (!modernizationRuns || modernizationRuns.length === 0) && (
            <p className="rounded-md border border-border bg-muted p-3 text-sm text-muted-foreground" role="status">
              {requestedModernizationId
                ? `Modernization analysis ${requestedModernizationId} is not available for this project.`
                : "The requested modernization analysis is not available for this project."}
            </p>
          )}
          {modernizationRuns && modernizationRuns.length > 0 && (
            <div className="space-y-3">
              <label className="block space-y-2 text-sm font-medium" htmlFor="modernization-run-select">
                <span>Existing analysis</span>
                <select
                  className="min-h-10 w-full rounded-md border border-input bg-background px-3 font-normal focus-visible:ring-2 focus-visible:ring-ring"
                  id="modernization-run-select"
                  onChange={(event) => onSelectModernization(event.target.value)}
                  value={selectedModernization?.id ?? ""}
                >
                  {hasRequestedModernizationId && !selectedModernization && (
                    <option value="" disabled>Requested analysis unavailable</option>
                  )}
                  {modernizationRuns.map((run) => (
                    <option key={run.id} value={run.id}>{label(run.status)} · {run.id}</option>
                  ))}
                </select>
              </label>
              {modernizationSelectionUnavailable && (
                <p className="rounded-md border border-border bg-muted p-3 text-sm text-muted-foreground" role="status">
                  {requestedModernizationId
                    ? `Modernization analysis ${requestedModernizationId} is not available for this project.`
                    : "The requested modernization analysis is not available for this project."}
                </p>
              )}
              {selectedModernization && (
                <div className="rounded-md border border-border p-3 text-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium">{label(selectedModernization.status)}{selectedModernization.outcome ? ` · ${label(selectedModernization.outcome)}` : ""}</span>
                    {canWrite && isActiveRun(selectedModernization.status) && (
                      <Button disabled={cancelPending} onClick={onCancelModernization} type="button" variant="outline">
                        {cancelPending ? "Cancelling…" : "Cancel analysis"}
                      </Button>
                    )}
                  </div>
                  <dl className="mt-3 grid gap-2 text-xs sm:grid-cols-2">
                    <div><dt className="text-muted-foreground">Run ID</dt><dd className="mt-1 break-all font-mono">{selectedModernization.id}</dd></div>
                    <div><dt className="text-muted-foreground">Attempts</dt><dd className="mt-1">{selectedModernization.attempt_count}</dd></div>
                    <div><dt className="text-muted-foreground">Baseline job</dt><dd className="mt-1 break-all font-mono">{selectedModernization.reconstruction_job_id}</dd></div>
                    <div><dt className="text-muted-foreground">Input revision</dt><dd className="mt-1 break-all font-mono">{selectedModernization.input_revision_id}</dd></div>
                    <div><dt className="text-muted-foreground">Pinned report</dt><dd className="mt-1 break-all font-mono">{selectedModernization.analysis_report_id} · rev {selectedModernization.analysis_report_revision} · SHA-256 {selectedModernization.analysis_report_sha256}</dd></div>
                    <div><dt className="text-muted-foreground">Pinned reconstruction plan</dt><dd className="mt-1 break-all font-mono">{selectedModernization.reconstruction_plan_id} · rev {selectedModernization.reconstruction_plan_revision} · SHA-256 {selectedModernization.reconstruction_plan_sha256}</dd></div>
                    {selectedModernization.last_error_code && <div><dt className="text-muted-foreground">Failure code</dt><dd className="mt-1 text-destructive">{selectedModernization.last_error_code}</dd></div>}
                  </dl>
                </div>
              )}
              {selectedModernization?.status === "succeeded" && (
                <div>
                  {modernizationPlanLoading && <LoadingState label="Loading modernization plan…" />}
                  {modernizationPlanError != null && <ErrorState error={modernizationPlanError} onRetry={onRetryModernizationPlan} />}
                  {modernizationPlan && (
                    <>
                      <dl className="grid gap-2 rounded-md border border-border p-3 text-xs sm:grid-cols-2">
                        <div><dt className="text-muted-foreground">Plan ID</dt><dd className="mt-1 break-all font-mono">{modernizationPlan.id}</dd></div>
                        <HashValue labelText="Plan SHA-256" value={modernizationPlan.content_sha256} />
                        <div><dt className="text-muted-foreground">Revision</dt><dd className="mt-1">{modernizationPlan.revision} · schema {modernizationPlan.payload_schema_version}</dd></div>
                        <div><dt className="text-muted-foreground">Analyzer version</dt><dd className="mt-1">{modernizationPlan.analyzer_version}</dd></div>
                      </dl>
                      <ArtifactJson payload={modernizationPlan.payload} title="Review modernization plan" />
                    </>
                  )}
                </div>
              )}
            </div>
          )}
          {job.status === "succeeded" && revisions && revisions.length > 0 && canWrite && (
            <form className="space-y-3 border-t border-border pt-4" onSubmit={onStartModernization}>
              <h3 className="font-medium">Start analysis from this run</h3>
              <label className="block space-y-2 text-sm" htmlFor="modernization-revision-select">
                <span className="font-medium">Generated revision</span>
                <select
                  className="min-h-10 w-full rounded-md border border-input bg-background px-3 focus-visible:ring-2 focus-visible:ring-ring"
                  id="modernization-revision-select"
                  onChange={(event) => onSelectRevision(event.target.value)}
                  value={selectedRevision?.id ?? ""}
                >
                  {revisions.map((item) => (
                    <option key={item.id} value={item.id}>Revision {item.revision_number} · {label(item.outcome)}</option>
                  ))}
                </select>
              </label>
              {selectedRevision?.outcome === "partial" && (
                <label className="flex items-start gap-2 text-sm">
                  <input
                    checked={acknowledgePartial}
                    className="mt-1 h-4 w-4 accent-primary focus-visible:ring-2 focus-visible:ring-ring"
                    onChange={(event) => onToggleAcknowledge(event.target.checked)}
                    type="checkbox"
                  />
                  <span>
                    Acknowledge the exact partial-baseline limitation codes: {selectedRevision.limitation_codes.join(", ") || "none reported"}.
                  </span>
                </label>
              )}
              <Button disabled={startModernizationDisabled || modernizationStartPending} type="submit">
                {modernizationStartPending ? "Submitting analysis…" : "Start modernization analysis"}
              </Button>
              <p className="text-xs text-muted-foreground">The backend verifies baseline eligibility and immutable report, plan, and revision lineage before accepting the run.</p>
              {modernizationStartError != null && <ErrorState error={modernizationStartError} />}
            </form>
          )}
          {cancelError instanceof Error && cancelError.message !== "Action cancelled." && <ErrorState error={cancelError} />}
          <p className="text-xs text-muted-foreground">
            Modernization plans are analysis artifacts only. Patch generation and modernization execution are not supported by this API.
          </p>
          {sessionId && job.id && (
            <p className="text-xs text-muted-foreground">
              <Link className="underline-offset-4 hover:underline" to={`${basePath}/${encodeURIComponent(sessionId)}/jobs/${encodeURIComponent(job.id)}`}>Open this run directly</Link>
              {basePath.length === 0 ? "" : " · run state remains available at this project-scoped route"}
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function activeJobNote(job: ReconstructionJob) {
  if (job.status === "queued" || job.status === "running") {
    return <p className="rounded-md border border-border bg-muted p-3 text-sm" role="status">The backend reports this run as {label(job.status)}{job.current_stage ? ` in ${label(job.current_stage)}` : ""}. No estimated percentage is available.</p>;
  }
  if (job.status === "failed") {
    return <p className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive" role="alert">This run failed. Review the backend-reported checkpoint codes and any artifacts that were persisted.</p>;
  }
  if (job.status === "canceled") {
    return <p className="rounded-md border border-border bg-muted p-3 text-sm" role="status">The backend reports this run as canceled.</p>;
  }
  return null;
}