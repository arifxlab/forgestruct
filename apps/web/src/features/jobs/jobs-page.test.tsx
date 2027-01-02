import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ModernizationRun, ReconstructionJob, ReconstructionProject } from "@/api/reconstruction";
import { useAuth } from "@/auth/auth-context";
import { JobsPage } from "@/features/jobs/jobs-page";
import { loadProjectScopes } from "@/features/projects/project-scope-picker";

vi.mock("@/auth/auth-context", () => ({ useAuth: vi.fn() }));
vi.mock("@/features/projects/project-scope-picker", () => ({ loadProjectScopes: vi.fn() }));

const timestamp = "2026-01-01T00:00:00Z";
const projectId = "project-1";
const session: ReconstructionProject = {
  id: "session-1",
  project_id: projectId,
  created_by_user_id: "user-1",
  display_name: "Primary session",
  created_at: timestamp,
  updated_at: timestamp,
};
const job: ReconstructionJob = {
  id: "job-1",
  reconstruction_project_id: session.id,
  strategy: "faithful",
  reconstruction_mode: "reconstruction",
  status: "running",
  outcome: null,
  analysis_report_id: null,
  reconstruction_plan_id: null,
  current_stage: "validation",
  source_count: 2,
  manifest_sha256: "manifest-sha256",
  recovery_count: 0,
  ai_repair_enabled: false,
  sources: [],
  checkpoints: [],
  created_at: timestamp,
  updated_at: timestamp,
};
const modernizationRun: ModernizationRun = {
  id: "modernization-1",
  parent_project_id: projectId,
  reconstruction_project_id: session.id,
  reconstruction_job_id: job.id,
  created_by_user_id: "user-1",
  input_revision_id: "revision-1",
  input_archive_sha256: "archive-sha256",
  input_file_manifest_sha256: "file-manifest-sha256",
  source_manifest_sha256: "source-manifest-sha256",
  analysis_report_id: "report-1",
  analysis_report_revision: 1,
  analysis_report_sha256: "report-sha256",
  reconstruction_plan_id: "plan-1",
  reconstruction_plan_revision: 1,
  reconstruction_plan_sha256: "plan-sha256",
  input_outcome: "partial",
  partial_baseline_acknowledged: true,
  acknowledged_limitation_codes: ["partial_evidence"],
  status: "succeeded",
  outcome: "analysis_only",
  attempt_count: 1,
  last_error_code: null,
  created_at: timestamp,
  updated_at: timestamp,
};

function prepareJobsPage() {
  vi.mocked(useAuth).mockReturnValue({
    user: { id: "user-1", email: "member@example.com", created_at: timestamp, is_platform_operator: false },
    isLoading: false,
    signIn: vi.fn(),
    signOut: vi.fn(),
  });
  vi.mocked(loadProjectScopes).mockResolvedValue([{
    project: {
      id: projectId,
      workspace_id: "workspace-1",
      name: "Research project",
      description: null,
      status: "active",
      created_at: timestamp,
      updated_at: timestamp,
    },
    workspaceId: "workspace-1",
    workspaceName: "Research workspace",
    workspaceRole: "member",
  }]);
}

function renderJobsPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <JobsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.mocked(useAuth).mockReset();
  vi.mocked(loadProjectScopes).mockReset();
});

describe("application Jobs page", () => {
  it("lists accessible reconstruction jobs with backend state and project navigation", async () => {
    prepareJobsPage();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === `/api/projects/${projectId}/reconstruction-projects`) {
        return new Response(JSON.stringify([session]));
      }
      if (url === `/api/projects/${projectId}/reconstruction-projects/${session.id}/jobs`) {
        return new Response(JSON.stringify([job]));
      }
      if (url === `/api/projects/${projectId}/modernization-runs`) {
        return new Response(JSON.stringify([modernizationRun]));
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderJobsPage();

    expect(await screen.findByRole("link", { name: job.id })).toHaveAttribute(
      "href",
      `/workspaces/workspace-1/projects/${projectId}/reconstruction/${session.id}/jobs/${job.id}`,
    );
    expect(screen.getByText(/reconstruction · validation · updated/i)).toBeVisible();
    expect(screen.getByText("Status: running")).toBeVisible();
    const modernizationLink = await screen.findByRole("link", { name: `Modernization ${modernizationRun.id}` });
    expect(modernizationLink).toHaveAttribute(
      "href",
      `/workspaces/workspace-1/projects/${projectId}/reconstruction/${session.id}/jobs/${job.id}?modernizationRunId=${modernizationRun.id}`,
    );
    expect(screen.getByText("Status: succeeded")).toBeVisible();
    expect(screen.getByText("Outcome: analysis only")).toBeVisible();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
    expect(screen.getByText(/application-wide processing queue.*platform operators/i)).toBeVisible();
  });

  it("keeps successful project data visible and reports partial failures", async () => {
    prepareJobsPage();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === `/api/projects/${projectId}/reconstruction-projects`) {
        return new Response(JSON.stringify({ detail: "Unavailable" }), { status: 503 });
      }
      if (url === `/api/projects/${projectId}/modernization-runs`) {
        return new Response(JSON.stringify([modernizationRun]));
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    renderJobsPage();

    expect(await screen.findByRole("link", { name: `Modernization ${modernizationRun.id}` })).toBeVisible();
    expect(screen.getByRole("status")).toHaveTextContent(/results may be incomplete/i);
    expect(screen.getByRole("button", { name: "Retry loading" })).toBeVisible();
  });

  it("shows empty and error states when project-authorized operation requests return no data or fail", async () => {
    prepareJobsPage();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === `/api/projects/${projectId}/reconstruction-projects`) return new Response(JSON.stringify([]));
      if (url === `/api/projects/${projectId}/modernization-runs`) return new Response(JSON.stringify([]));
      throw new Error(`Unexpected request: ${url}`);
    }));
    const emptyView = renderJobsPage();
    expect(await screen.findByText(/no processing, reconstruction, or modernization operations/i)).toBeVisible();
    emptyView.unmount();

    prepareJobsPage();
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "Unavailable" }), { status: 503 })));
    renderJobsPage();
    expect(await screen.findByRole("alert")).toBeVisible();
  });
});