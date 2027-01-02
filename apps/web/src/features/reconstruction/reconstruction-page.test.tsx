import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { components } from "@/api/generated/schema";
import type { FileAsset } from "@/api/files";
import type {
  GeneratedProjectRevision,
  ModernizationRun,
  ReconstructionJob,
  ReconstructionProject,
} from "@/api/reconstruction";
import { ReconstructionPage } from "@/features/reconstruction/reconstruction-page";
import { useProjectAccess } from "@/features/projects/use-project-access";

vi.mock("@/features/projects/use-project-access", () => ({ useProjectAccess: vi.fn() }));

const projectId = "project-1";
const sessionId = "session-1";
const workspaceId = "workspace-1";
const jobId = "job-1";
const secondModernizationId = "modernization-2";
const missingModernizationId = "modernization-unavailable";
const timestamp = "2026-01-01T00:00:00Z";
const project = {
  id: projectId,
  workspace_id: workspaceId,
  name: "Research project",
  description: "",
  status: "active",
  created_at: timestamp,
  updated_at: timestamp,
} as const;
const workspace = { id: workspaceId, name: "Research", role: "admin" } as const;
const session: ReconstructionProject = {
  id: sessionId,
  project_id: projectId,
  created_by_user_id: "user-1",
  display_name: "Primary analysis",
  created_at: timestamp,
  updated_at: timestamp,
};
const sourceFile: FileAsset = {
  id: "file-1",
  project_id: projectId,
  ingestion_batch_id: null,
  registration_operation_id: null,
  relative_path: null,
  detected_format: "txt",
  detected_media_type: "text/plain",
  file_category: "text",
  extension_mismatch: false,
  scan_status: "clean",
  scan_engine: "ClamAV",
  scan_signature: null,
  scanned_at: timestamp,
  original_filename: "main.py",
  original_extension: ".py",
  declared_media_type: "text/x-python",
  size_bytes: 128,
  sha256: "f".repeat(64),
  status: "available",
  created_at: timestamp,
  updated_at: timestamp,
};
const report: components["schemas"]["AnalysisReportResponse"] = {
  id: "report-1",
  reconstruction_job_id: jobId,
  revision: 1,
  source_manifest_sha256: "manifest-sha256",
  payload: { behavior_ui_evidence: [{ finding: "route behavior inferred" }], limitations: ["partial coverage"] },
  content_sha256: "report-sha256",
  payload_schema_version: 1,
  canonicalization_version: 1,
  parent_report_id: null,
  parent_report_revision: null,
  parent_report_sha256: null,
  created_at: timestamp,
};
const plan: components["schemas"]["ReconstructionPlanResponse"] = {
  id: "plan-1",
  reconstruction_job_id: jobId,
  analysis_report_id: report.id,
  analysis_report_revision: report.revision,
  analysis_report_sha256: report.content_sha256,
  revision: 1,
  source_manifest_sha256: report.source_manifest_sha256,
  payload: { plan_steps: ["inspect source dependencies"] },
  content_sha256: "plan-sha256",
  payload_schema_version: 1,
  canonicalization_version: 1,
  strategy: "faithful",
  created_at: timestamp,
};
const checkpoint: components["schemas"]["ReconstructionStageCheckpointResponse"] = {
  id: "checkpoint-1",
  reconstruction_job_id: jobId,
  stage: "validation",
  status: "succeeded",
  attempt_count: 1,
  recovery_count: 0,
  checkpoint_data: null,
  last_error_code: null,
  last_error: null,
  started_at: timestamp,
  finished_at: timestamp,
  created_at: timestamp,
  updated_at: timestamp,
};

function makeJob(
  status: ReconstructionJob["status"],
  mode: ReconstructionJob["reconstruction_mode"],
): ReconstructionJob {
  return {
    id: jobId,
    reconstruction_project_id: sessionId,
    strategy: "faithful",
    reconstruction_mode: mode,
    status,
    outcome: status === "succeeded" ? (mode === "analysis_only" ? "analysis_only" : "partial") : null,
    analysis_report_id: report.id,
    reconstruction_plan_id: plan.id,
    current_stage: status === "queued" || status === "running" ? "intake" : null,
    source_count: 1,
    manifest_sha256: report.source_manifest_sha256,
    recovery_count: 0,
    ai_repair_enabled: false,
    sources: [{
      file_asset_id: sourceFile.id,
      source_path: "src/main.py",
      role: "source",
      source_filename: sourceFile.original_filename,
      source_sha256: sourceFile.sha256,
      source_size_bytes: sourceFile.size_bytes,
    }],
    checkpoints: status === "succeeded" && mode === "reconstruction" ? [checkpoint] : [],
    created_at: timestamp,
    updated_at: timestamp,
  };
}

const partialRevision: GeneratedProjectRevision = {
  id: "revision-1",
  parent_project_id: projectId,
  reconstruction_job_id: jobId,
  revision_number: 1,
  generation_attempt_number: 1,
  repair_attempt_number: null,
  supersedes_revision_id: null,
  source_manifest_sha256: report.source_manifest_sha256,
  analysis_report_id: report.id,
  analysis_report_revision: report.revision,
  analysis_report_sha256: report.content_sha256,
  reconstruction_plan_id: plan.id,
  reconstruction_plan_revision: plan.revision,
  reconstruction_plan_sha256: plan.content_sha256,
  generator_version: "generator-1",
  toolchain_metadata: {},
  file_manifest_sha256: "file-manifest-sha256",
  archive_sha256: "archive-sha256",
  archive_size_bytes: 1024,
  outcome: "partial",
  limitation_codes: ["unsupported_input", "uncertain_behavior"],
  created_at: timestamp,
};

const validationResult: components["schemas"]["GeneratedProjectValidationResultResponse"] = {
  id: "validation-1",
  generated_project_revision_id: partialRevision.id,
  validation_attempt_number: 1,
  profile: "generated_project_typecheck",
  profile_version: "generated-project-profile-v3",
  runtime_version: "docker-runtime-v1",
  archive_sha256: partialRevision.archive_sha256,
  input_sha256: "input-sha256",
  status: "failed",
  exit_code: 1,
  cleanup_succeeded: true,
  diagnostics: ["src/pages/home.tsx:4:7: A type error."],
  created_at: timestamp,
};
const repairAttempt: components["schemas"]["ReconstructionRepairAttemptResponse"] = {
  id: "repair-1",
  attempt_number: 1,
  source_revision_id: partialRevision.id,
  resulting_revision_id: "revision-2",
  status: "applied",
  reason_code: "ai_assisted_repair",
  triggering_findings: ["src/pages/home.tsx:4:7: A type error."],
  created_at: timestamp,
};

const modernRun: ModernizationRun = {
  id: "modernization-1",
  parent_project_id: projectId,
  reconstruction_project_id: sessionId,
  reconstruction_job_id: jobId,
  created_by_user_id: "user-1",
  input_revision_id: partialRevision.id,
  input_archive_sha256: partialRevision.archive_sha256,
  input_file_manifest_sha256: partialRevision.file_manifest_sha256,
  source_manifest_sha256: report.source_manifest_sha256,
  analysis_report_id: report.id,
  analysis_report_revision: report.revision,
  analysis_report_sha256: report.content_sha256,
  reconstruction_plan_id: plan.id,
  reconstruction_plan_revision: plan.revision,
  reconstruction_plan_sha256: plan.content_sha256,
  input_outcome: "partial",
  partial_baseline_acknowledged: true,
  acknowledged_limitation_codes: partialRevision.limitation_codes,
  status: "queued",
  outcome: null,
  attempt_count: 1,
  last_error_code: null,
  created_at: timestamp,
  updated_at: timestamp,
};

function response(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status });
}

function mockProjectAccess(canWrite = true) {
  vi.mocked(useProjectAccess).mockReturnValue({
    project,
    workspace,
    canWrite,
    isViewer: !canWrite,
    isArchived: false,
    isLoading: false,
    hasError: false,
    error: null,
    retry: vi.fn(),
  });
}

function RouterControls() {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output aria-label="Current route">{location.pathname}{location.search}</output>
      <button onClick={() => navigate(`?modernizationRunId=${secondModernizationId}&view=timeline`)} type="button">
        Navigate to second analysis
      </button>
      <button onClick={() => navigate(`?modernizationRunId=${missingModernizationId}&view=timeline`)} type="button">
        Navigate to missing analysis
      </button>
      <button onClick={() => navigate(-1)} type="button">Browser back</button>
      <button onClick={() => navigate(1)} type="button">Browser forward</button>
    </>
  );
}

function renderReconstruction(initialEntry: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <RouterControls />
        <Routes>
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/reconstruction/:reconstructionProjectId"
            element={<ReconstructionPage />}
          />
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/reconstruction/:reconstructionProjectId/jobs/:jobId"
            element={<ReconstructionPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...view, queryClient };
}

function createFetchMock({
  existingJob = makeJob("succeeded", "reconstruction"),
  revisions = [partialRevision],
  modernizationRuns = [],
  modernizationRunsPromise,
  modernizationRunsError = false,
}: {
  existingJob?: ReconstructionJob;
  revisions?: GeneratedProjectRevision[];
  modernizationRuns?: ModernizationRun[];
  modernizationRunsPromise?: Promise<ModernizationRun[]>;
  modernizationRunsError?: boolean;
} = {}) {
  const requests: Array<{ url: string; init?: RequestInit }> = [];
  let createdModernizationRun: ModernizationRun | undefined;
  let createdJob: ReconstructionJob | undefined;
  let availableModernizationRuns = modernizationRuns;
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    requests.push({ url, init });
    if (url === `/api/projects/${projectId}/reconstruction-projects`) return response([session]);
    if (url === `/api/projects/${projectId}/reconstruction-projects/${sessionId}`) return response(session);
    if (url.endsWith(`/reconstruction-projects/${sessionId}/jobs`) && init?.method === "POST") {
      createdJob = makeJob("queued", "analysis_only");
      createdJob = { ...createdJob, id: "job-created" };
      return response(createdJob, 202);
    }
    if (url.endsWith(`/reconstruction-projects/${sessionId}/jobs`)) return response([existingJob]);
    if (url.endsWith(`/reconstruction-projects/${sessionId}/jobs/${createdJob?.id ?? jobId}`)) {
      return response(createdJob ?? existingJob);
    }
    if (url.includes(`/reconstruction-projects/${sessionId}/jobs/`) && url.endsWith("/analysis")) {
      return response({ report, plan, plan_report: report });
    }
    if (url.includes(`/reconstruction-projects/${sessionId}/jobs/`) && url.endsWith("/generated-revisions")) {
      return response(revisions);
    }
    if (url.includes(`/reconstruction-projects/${sessionId}/jobs/`) && url.endsWith("/output-packages")) {
      return response([]);
    }
    if (url.endsWith(`/jobs/${jobId}/cancel`)) return response(makeJob("canceled", "reconstruction"));
    if (url.endsWith(`/jobs/${jobId}/retry`)) {
      createdJob = { ...makeJob("queued", "reconstruction"), id: "job-retried" };
      return response(createdJob, 201);
    }
    if (url.endsWith("/validation-results")) return response([validationResult]);
    if (url.endsWith("/repair-attempts")) return response([repairAttempt]);
    if (url === `/api/projects/${projectId}/modernization-runs` && init?.method === "POST") {
      createdModernizationRun = modernRun;
      return response(createdModernizationRun, 202);
    }
    if (url === `/api/projects/${projectId}/modernization-runs`) {
      if (modernizationRunsError) return response({ detail: "Temporarily unavailable" }, 503);
      return response(
        createdModernizationRun
          ? [createdModernizationRun]
          : modernizationRunsPromise
            ? await modernizationRunsPromise
            : availableModernizationRuns,
      );
    }
    if (url.startsWith(`/api/projects/${projectId}/files?`)) {
      return response({ items: [sourceFile], limit: 100, next_after_created_at: null, next_after_id: null });
    }
    throw new Error(`Unexpected request: ${url}`);
  });
  return {
    fetchMock,
    requests,
    getCreatedJob: () => createdJob,
    setModernizationRuns: (runs: ModernizationRun[]) => { availableModernizationRuns = runs; },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.mocked(useProjectAccess).mockReset();
});

describe("project reconstruction workflow", () => {
  it("starts an analysis-only run with selected project sources and opens its durable status", async () => {
    mockProjectAccess(true);
    const { fetchMock, requests, getCreatedJob } = createFetchMock();
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(`/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}`);

    fireEvent.click(await screen.findByRole("checkbox", { name: "Select main.py" }));
    fireEvent.click(screen.getByRole("button", { name: "Start run" }));

    expect(await screen.findByText(/backend reports this run as queued in intake/i)).toBeVisible();
    expect(screen.queryByText(/% complete/i)).not.toBeInTheDocument();
    const request = requests.find(({ url, init }) =>
      url === `/api/projects/${projectId}/reconstruction-projects/${sessionId}/jobs` && init?.method === "POST",
    );
    expect(JSON.parse(String(request?.init?.body))).toEqual({
      strategy: "faithful",
      reconstruction_mode: "analysis_only",
      sources: [{ file_asset_id: sourceFile.id, source_path: "main.py", role: "source" }],
      ai_repair_enabled: false,
    });
    expect(getCreatedJob()?.status).toBe("queued");
  });

  it("offers the strategy and AI repair only for a run that generates output", async () => {
    mockProjectAccess(true);
    const { fetchMock, requests } = createFetchMock();
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(`/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}`);

    fireEvent.click(await screen.findByRole("checkbox", { name: "Select main.py" }));
    expect(screen.queryByLabelText("Strategy")).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: /Allow one AI-assisted repair/ })).not.toBeInTheDocument();

    const mode = screen.getByLabelText("Run mode");
    fireEvent.change(mode, { target: { value: "reconstruction" } });
    expect(screen.getByLabelText("Strategy")).toHaveValue("faithful");
    const allowAi = screen.getByRole("checkbox", { name: /Allow one AI-assisted repair/ });
    expect(allowAi).not.toBeChecked();
    fireEvent.change(screen.getByLabelText("Strategy"), { target: { value: "modernization" } });
    fireEvent.click(allowAi);

    const post = () => requests.filter(({ url, init }) => url.endsWith("/jobs") && init?.method === "POST");
    fireEvent.click(screen.getByRole("button", { name: "Start run" }));
    await waitFor(() => expect(post()).toHaveLength(1));
    expect(JSON.parse(String(post()[0]?.init?.body))).toMatchObject({
      strategy: "modernization",
      reconstruction_mode: "reconstruction",
      ai_repair_enabled: true,
    });
  });

  it("never sends the hidden choices of an analysis-only run", async () => {
    mockProjectAccess(true);
    const { fetchMock, requests } = createFetchMock();
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(`/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}`);

    fireEvent.click(await screen.findByRole("checkbox", { name: "Select main.py" }));
    const mode = screen.getByLabelText("Run mode");
    fireEvent.change(mode, { target: { value: "reconstruction" } });
    fireEvent.change(screen.getByLabelText("Strategy"), { target: { value: "modernization" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /Allow one AI-assisted repair/ }));
    fireEvent.change(mode, { target: { value: "analysis_only" } });
    fireEvent.click(screen.getByRole("button", { name: "Start run" }));

    await waitFor(() => expect(requests.some(({ init }) => init?.method === "POST")).toBe(true));
    const request = requests.find(({ init }) => init?.method === "POST");
    expect(JSON.parse(String(request?.init?.body))).toMatchObject({
      strategy: "faithful",
      ai_repair_enabled: false,
    });
  });

  it("cancels an active run only after confirmation", async () => {
    mockProjectAccess(true);
    const { fetchMock, requests } = createFetchMock({ existingJob: makeJob("running", "reconstruction") });
    vi.stubGlobal("fetch", fetchMock);
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    renderReconstruction(`/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}`);

    const cancel = await screen.findByRole("button", { name: "Cancel run" });
    expect(screen.queryByRole("button", { name: "Retry as a new run" })).not.toBeInTheDocument();
    fireEvent.click(cancel);
    expect(requests.some(({ url }) => url.endsWith("/cancel"))).toBe(false);

    confirm.mockReturnValue(true);
    fireEvent.click(cancel);
    await waitFor(() => expect(requests.some(({ url, init }) =>
      url.endsWith(`/jobs/${jobId}/cancel`) && init?.method === "POST",
    )).toBe(true));
  });

  it("retries a failed run and opens the new one", async () => {
    mockProjectAccess(true);
    const { fetchMock } = createFetchMock({ existingJob: makeJob("failed", "reconstruction") });
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(`/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}`);

    fireEvent.click(await screen.findByRole("button", { name: "Retry as a new run" }));

    await waitFor(() => expect(screen.getByLabelText("Current route")).toHaveTextContent("/jobs/job-retried"));
  });

  it("says why a run failed, and that a retry of the same files cannot help", async () => {
    mockProjectAccess(true);
    const message = "The project has 300 files, and the file count limit is 256.";
    const existingJob = {
      ...makeJob("failed", "reconstruction"),
      checkpoints: [{
        ...checkpoint,
        status: "failed" as const,
        last_error_code: "GENERATED_PROJECT_FILE_COUNT_LIMIT_EXCEEDED",
        last_error: message,
      }],
    };
    vi.stubGlobal("fetch", createFetchMock({ existingJob }).fetchMock);
    renderReconstruction(`/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}`);

    expect(await screen.findByText(new RegExp(message))).toHaveTextContent(
      "Failure code: GENERATED_PROJECT_FILE_COUNT_LIMIT_EXCEEDED.",
    );
  });

  it("shows a viewer the check results and repairs, but no run controls", async () => {
    mockProjectAccess(false);
    const { fetchMock } = createFetchMock({ existingJob: makeJob("failed", "reconstruction") });
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(`/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}`);

    expect(await screen.findByText("generated project typecheck")).toBeVisible();
    expect(screen.getAllByText("src/pages/home.tsx:4:7: A type error.").length).toBeGreaterThan(0);
    expect(await screen.findByText(/Repair 1 · ai assisted repair/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Retry as a new run" })).not.toBeInTheDocument();
  });

  it("shows deterministic report/plan lineage and requires exact partial-baseline acknowledgement", async () => {
    mockProjectAccess(true);
    const { fetchMock, requests } = createFetchMock();
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(`/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}`);

    expect(await screen.findByText("Review report payload")).toBeVisible();
    expect(screen.getByLabelText("Operation status: succeeded, outcome: partial")).toBeVisible();
    expect(screen.getByText(/Exact report used by this plan: report-1 · revision 1 · SHA-256 report-sha256/)).toBeVisible();
    expect(screen.getAllByText("report-sha256")).toHaveLength(2);
    expect(screen.getByText("plan-sha256")).toBeVisible();
    const acknowledge = await screen.findByRole("checkbox", { name: /Acknowledge the exact partial-baseline limitation codes/ });
    const startButton = screen.getByRole("button", { name: "Start modernization analysis" });
    expect(startButton).toBeDisabled();
    fireEvent.click(acknowledge);
    expect(startButton).toBeEnabled();
    fireEvent.click(startButton);

    await waitFor(() => expect(requests.some(({ url, init }) =>
      url === `/api/projects/${projectId}/modernization-runs` && init?.method === "POST",
    )).toBe(true));
    const request = requests.find(({ url, init }) =>
      url === `/api/projects/${projectId}/modernization-runs` && init?.method === "POST",
    );
    expect(JSON.parse(String(request?.init?.body))).toEqual({
      reconstruction_job_id: jobId,
      input_revision_id: partialRevision.id,
      acknowledge_partial_baseline: true,
      acknowledged_limitation_codes: ["unsupported_input", "uncertain_behavior"],
    });
    expect(await screen.findByText("queued")).toBeVisible();
    await waitFor(() => {
      const currentSearch = new URLSearchParams(
        screen.getByLabelText("Current route").textContent?.split("?")[1],
      );
      expect(currentSearch.get("modernizationRunId")).toBe(modernRun.id);
    });
  });

  it("hides session and run creation for a read-only project member", async () => {
    mockProjectAccess(false);
    const { fetchMock } = createFetchMock();
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(`/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}`);

    expect(await screen.findByText(/read-only for your role/i)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Create session" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start run" })).not.toBeInTheDocument();
  });

  it("selects the first modernization run by default when no run ID is requested", async () => {
    mockProjectAccess(true);
    const firstRun = modernRun;
    const secondRun = { ...modernRun, id: "modernization-2" };
    const { fetchMock } = createFetchMock({ modernizationRuns: [firstRun, secondRun] });
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(
      `/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}`,
    );

    expect(await screen.findByLabelText("Existing analysis")).toHaveValue(firstRun.id);
    expect(screen.getByText(firstRun.id, { selector: "dd" })).toBeVisible();
  });

  it("selects the exact requested modernization run when it is not first", async () => {
    mockProjectAccess(true);
    const firstRun = modernRun;
    const secondRun = { ...modernRun, id: "modernization-2" };
    const { fetchMock } = createFetchMock({ modernizationRuns: [firstRun, secondRun] });
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(
      `/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}?modernizationRunId=${secondRun.id}`,
    );

    expect(await screen.findByLabelText("Existing analysis")).toHaveValue(secondRun.id);
    expect(screen.getByText(secondRun.id, { selector: "dd" })).toBeVisible();
  });

  it("shows an unavailable state instead of selecting another run for a missing deep link", async () => {
    mockProjectAccess(true);
    const firstRun = modernRun;
    const requestedId = "modernization-unavailable";
    const { fetchMock } = createFetchMock({ modernizationRuns: [firstRun] });
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(
      `/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}?modernizationRunId=${requestedId}`,
    );

    expect(await screen.findByText(
      `Modernization analysis ${requestedId} is not available for this project.`,
    )).toBeVisible();
    expect(screen.getByLabelText("Existing analysis")).toHaveValue("");
    expect(screen.queryByText(firstRun.id, { selector: "dd" })).not.toBeInTheDocument();
  });

  it("selects a newly requested modernization run when the mounted page URL changes", async () => {
    mockProjectAccess(true);
    const firstRun = modernRun;
    const secondRun = { ...modernRun, id: secondModernizationId };
    const { fetchMock } = createFetchMock({ modernizationRuns: [firstRun, secondRun] });
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(
      `/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}?modernizationRunId=${firstRun.id}`,
    );

    expect(await screen.findByText(firstRun.id, { selector: "dd" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Navigate to second analysis" }));

    expect(await screen.findByText(secondRun.id, { selector: "dd" })).toBeVisible();
    expect(screen.queryByText(firstRun.id, { selector: "dd" })).not.toBeInTheDocument();
  });

  it("clears the previous selection when a mounted page URL requests an unavailable run", async () => {
    mockProjectAccess(true);
    const firstRun = modernRun;
    const secondRun = { ...modernRun, id: secondModernizationId };
    const { fetchMock } = createFetchMock({ modernizationRuns: [firstRun, secondRun] });
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(
      `/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}?modernizationRunId=${firstRun.id}`,
    );

    expect(await screen.findByText(firstRun.id, { selector: "dd" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Navigate to missing analysis" }));

    expect(await screen.findByText(
      `Modernization analysis ${missingModernizationId} is not available for this project.`,
    )).toBeVisible();
    expect(screen.getByLabelText("Existing analysis")).toHaveValue("");
    expect(screen.queryByText(firstRun.id, { selector: "dd" })).not.toBeInTheDocument();
    expect(screen.queryByText(secondRun.id, { selector: "dd" })).not.toBeInTheDocument();
  });

  it("updates the URL on manual selection and preserves unrelated query parameters", async () => {
    mockProjectAccess(true);
    const firstRun = modernRun;
    const secondRun = { ...modernRun, id: secondModernizationId };
    const { fetchMock } = createFetchMock({ modernizationRuns: [firstRun, secondRun] });
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(
      `/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}?view=timeline&modernizationRunId=${firstRun.id}`,
    );

    fireEvent.change(await screen.findByLabelText("Existing analysis"), { target: { value: secondRun.id } });

    expect(await screen.findByText(secondRun.id, { selector: "dd" })).toBeVisible();
    const currentRoute = screen.getByLabelText("Current route").textContent ?? "";
    const currentSearch = new URLSearchParams(currentRoute.split("?")[1]);
    expect(currentSearch.get("modernizationRunId")).toBe(secondRun.id);
    expect(currentSearch.get("view")).toBe("timeline");
  });

  it("restores modernization selection through browser back and forward navigation", async () => {
    mockProjectAccess(true);
    const firstRun = modernRun;
    const secondRun = { ...modernRun, id: secondModernizationId };
    const { fetchMock } = createFetchMock({ modernizationRuns: [firstRun, secondRun] });
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(
      `/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}?view=timeline&modernizationRunId=${firstRun.id}`,
    );
    const selector = await screen.findByLabelText("Existing analysis");

    fireEvent.change(selector, { target: { value: secondRun.id } });
    await waitFor(() => expect(selector).toHaveValue(secondRun.id));

    fireEvent.click(screen.getByRole("button", { name: "Browser back" }));
    await waitFor(() => expect(selector).toHaveValue(firstRun.id));
    expect(screen.getByText(firstRun.id, { selector: "dd" })).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Browser forward" }));
    await waitFor(() => expect(selector).toHaveValue(secondRun.id));
    expect(screen.getByText(secondRun.id, { selector: "dd" })).toBeVisible();
  });

  it("selects a requested modernization run when it appears after a data refresh", async () => {
    mockProjectAccess(true);
    const firstRun = modernRun;
    const secondRun = { ...modernRun, id: "modernization-2" };
    const { fetchMock, setModernizationRuns } = createFetchMock({ modernizationRuns: [firstRun] });
    vi.stubGlobal("fetch", fetchMock);
    const view = renderReconstruction(
      `/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}?modernizationRunId=${secondRun.id}`,
    );

    expect(await screen.findByText(
      `Modernization analysis ${secondRun.id} is not available for this project.`,
    )).toBeVisible();
    setModernizationRuns([firstRun, secondRun]);
    await view.queryClient.invalidateQueries({ queryKey: ["modernization-runs", projectId] });

    expect(await screen.findByLabelText("Existing analysis")).toHaveValue(secondRun.id);
    expect(screen.getByText(secondRun.id, { selector: "dd" })).toBeVisible();
    expect(screen.queryByText(/is not available for this project/i)).not.toBeInTheDocument();
  });

  it("does not report a requested modernization run unavailable while the request errors", async () => {
    mockProjectAccess(true);
    const requestedId = "modernization-unavailable";
    const { fetchMock } = createFetchMock({ modernizationRunsError: true });
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(
      `/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}?modernizationRunId=${requestedId}`,
    );

    expect(await screen.findByRole("alert")).toBeVisible();
    expect(screen.queryByText(/is not available for this project/i)).not.toBeInTheDocument();
  });

  it("keeps a requested modernization run in a loading state until the list request resolves", async () => {
    mockProjectAccess(true);
    let resolveModernizationRuns!: (runs: ModernizationRun[]) => void;
    const modernizationRunsPromise = new Promise<ModernizationRun[]>((resolve) => {
      resolveModernizationRuns = resolve;
    });
    const { fetchMock } = createFetchMock({ modernizationRunsPromise });
    vi.stubGlobal("fetch", fetchMock);
    renderReconstruction(
      `/workspaces/${workspaceId}/projects/${projectId}/reconstruction/${sessionId}/jobs/${jobId}?modernizationRunId=${modernRun.id}`,
    );

    expect(await screen.findByText("Loading modernization analyses…")).toBeVisible();
    expect(screen.queryByText(/is not available for this project/i)).not.toBeInTheDocument();
    resolveModernizationRuns([modernRun]);

    expect(await screen.findByLabelText("Existing analysis")).toHaveValue(modernRun.id);
  });
});