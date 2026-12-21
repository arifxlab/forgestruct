import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { FakeXMLHttpRequest } from "@/test/fake-xhr";
import { ProjectFilesPage } from "@/features/files/project-files-page";
import { RegistrationStatusPage } from "@/features/files/registration-status-page";
import { ProcessingStatusPage } from "@/features/processing/processing-status-page";
import { WorkspaceProjectsPage } from "@/features/projects/workspace-projects-page";
import { WorkspaceListPage } from "@/features/workspaces/workspace-list-page";

function renderCatalog(initialEntry = "/") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter
        initialEntries={[initialEntry]}
      >
        <Routes>
          <Route path="/" element={<WorkspaceListPage />} />
          <Route path="/workspaces/:workspaceId/projects" element={<WorkspaceProjectsPage />} />
          <Route path="/workspaces/:workspaceId/projects/:projectId/files" element={<ProjectFilesPage />} />
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/registrations/:operationId"
            element={<RegistrationStatusPage />}
          />
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/operations/:operationId"
            element={<ProcessingStatusPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status });
}

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("catalog navigation screens", () => {
  it("shows loading and empty membership states", async () => {
    let resolveResponse!: (response: Response) => void;
    const delayedResponse = new Promise<Response>((resolve) => {
      resolveResponse = resolve;
    });
    vi.stubGlobal("fetch", vi.fn().mockReturnValue(delayedResponse));
    renderCatalog();

    expect(await screen.findByText("Loading workspaces…")).toBeVisible();
    resolveResponse(jsonResponse({ items: [] }));
    expect(await screen.findByText("You do not belong to any workspaces yet.")).toBeVisible();
  });

  it("navigates from a workspace to its projects and displays archived status", async () => {
    const workspaceId = "workspace-1";
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/workspaces") {
        return Promise.resolve(jsonResponse({
          items: [{ id: workspaceId, name: "Research", role: "member" }],
        }));
      }
      if (url === `/api/workspaces/${workspaceId}/projects`) {
        return Promise.resolve(jsonResponse({
          items: [{
            id: "project-1",
            workspace_id: workspaceId,
            name: "Archive",
            description: null,
            status: "archived",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          }],
        }));
      }
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderCatalog();

    fireEvent.click(await screen.findByRole("link", { name: "Research" }));

    expect(await screen.findByRole("heading", { name: "Projects" })).toBeVisible();
    expect(await screen.findByText("Archived · read only")).toBeVisible();
  });

  it("shows a recoverable API error with its request id", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({
        error: {
          code: "resource_not_found",
          message: "Catalog unavailable.",
          request_id: "req-catalog-1",
        },
      }, 404))
      .mockResolvedValueOnce(jsonResponse({ items: [] }));
    vi.stubGlobal("fetch", fetchMock);
    renderCatalog();

    expect(await screen.findByText("Catalog unavailable.")).toBeVisible();
    expect(screen.getByText(/req-catalog-1/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("You do not belong to any workspaces yet.")).toBeVisible();
  });

  it("uses keyset cursors to move through and back across file pages", async () => {
    const projectId = "project-1";
    const firstPage = {
      items: [
        {
          id: "file-1",
          project_id: projectId,
          ingestion_batch_id: null,
          registration_operation_id: null,
          original_filename: "first.pdf",
          original_extension: ".pdf",
          declared_media_type: "application/pdf",
          size_bytes: 10,
          sha256: "a".repeat(64),
          status: "available",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
      ],
      limit: 1,
      next_after_created_at: "2026-01-01T00:00:00Z",
      next_after_id: "file-1",
    };
    const secondPage = {
      ...firstPage,
      items: [{ ...firstPage.items[0], id: "file-2", original_filename: "second.pdf" }],
      next_after_created_at: null,
      next_after_id: null,
    };
    const filePages: unknown[] = [firstPage, secondPage, firstPage];
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/workspaces") {
        return Promise.resolve(jsonResponse({
          items: [{ id: "workspace-1", name: "Research", role: "owner" }],
        }));
      }
      if (url === "/api/workspaces/workspace-1/projects") {
        return Promise.resolve(jsonResponse({
          items: [{
            id: projectId,
            workspace_id: "workspace-1",
            name: "Active project",
            description: null,
            status: "active",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          }],
        }));
      }
      if (url === "/api/ai/capabilities") {
        return Promise.resolve(jsonResponse({
          enabled: false,
          available: false,
          status: "disabled",
          capabilities: ["file_intelligence", "project_intelligence", "reconstruction_plan"],
        }));
      }
      if (url === `/api/ai/projects/${projectId}/ai-analyses`) {
        return Promise.resolve(jsonResponse({ items: [], limit: 20 }));
      }
      if (url.startsWith(`/api/projects/${projectId}/files`)) {
        const page = filePages.shift();
        if (page) {
          return Promise.resolve(jsonResponse(page));
        }
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderCatalog(`/workspaces/workspace-1/projects/${projectId}/files`);

    expect(await screen.findByText("first.pdf")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("second.pdf")).toBeVisible();
    const nextPageUrl = String(
      fetchMock.mock.calls.find(([input]) => String(input).includes("after_created_at"))?.[0],
    );
    const nextPageQuery = new URLSearchParams(nextPageUrl.split("?")[1]);
    expect(nextPageQuery.get("after_created_at")).toBe("2026-01-01T00:00:00Z");
    expect(nextPageQuery.get("after_id")).toBe("file-1");

    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(await screen.findByText("first.pdf")).toBeVisible();
  });

  it("keeps the upload idempotency key when retrying the same selected file", async () => {
    const workspaceId = "workspace-1";
    const projectId = "project-1";
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/workspaces") {
        return Promise.resolve(jsonResponse({
          items: [{ id: workspaceId, name: "Research", role: "owner" }],
        }));
      }
      if (url === `/api/workspaces/${workspaceId}/projects`) {
        return Promise.resolve(jsonResponse({
          items: [{
            id: projectId,
            workspace_id: workspaceId,
            name: "Active project",
            description: null,
            status: "active",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          }],
        }));
      }
      if (url === "/api/ai/capabilities") {
        return Promise.resolve(jsonResponse({
          enabled: false,
          available: false,
          status: "disabled",
          capabilities: ["file_intelligence", "project_intelligence", "reconstruction_plan"],
        }));
      }
      if (url === `/api/ai/projects/${projectId}/ai-analyses`) {
        return Promise.resolve(jsonResponse({ items: [], limit: 20 }));
      }
      if (url.startsWith(`/api/projects/${projectId}/files`)) {
        return Promise.resolve(jsonResponse({
          items: [],
          limit: 100,
          next_after_created_at: null,
          next_after_id: null,
        }));
      }
      if (url === `/api/projects/${projectId}/file-registrations/registration-1`) {
        return Promise.resolve(jsonResponse({
          id: "registration-1",
          project_id: projectId,
          ingestion_batch_id: null,
          status: "pending",
          original_filename: "report.pdf",
          size_bytes: 7,
          sha256: "a".repeat(64),
          attempt_count: 1,
          last_error_code: null,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        }));
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    FakeXMLHttpRequest.instances = [];
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("XMLHttpRequest", FakeXMLHttpRequest);
    renderCatalog(`/workspaces/${workspaceId}/projects/${projectId}/files`);

    const file = new File(["content"], "report.pdf", { type: "application/pdf" });
    fireEvent.change(await screen.findByLabelText("Choose file"), { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(FakeXMLHttpRequest.instances).toHaveLength(1));

    const firstRequest = FakeXMLHttpRequest.instances[0];
    const idempotencyKey = firstRequest.headers.get("idempotency-key");
    expect(idempotencyKey).toBeTruthy();
    expect(await screen.findByText("Uploading report.pdf · 50%")).toBeVisible();
    firstRequest.respond(409, {
      error: {
        code: "idempotency_conflict",
        message: "The upload request conflicts with an earlier attempt.",
      },
    });

    expect(await screen.findByRole("alert")).toHaveTextContent("conflicts with an earlier attempt");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(FakeXMLHttpRequest.instances).toHaveLength(2));
    const retryRequest = FakeXMLHttpRequest.instances[1];
    expect(retryRequest.headers.get("idempotency-key")).toBe(idempotencyKey);
    retryRequest.respond(202, {
      id: "registration-1",
      project_id: projectId,
      ingestion_batch_id: null,
      status: "pending",
      idempotency_key: idempotencyKey,
      original_filename: "report.pdf",
      original_extension: ".pdf",
      declared_media_type: "application/pdf",
      size_bytes: 7,
      sha256: "a".repeat(64),
      storage_backend: "local",
      attempt_count: 1,
    });

    expect(await screen.findByRole("heading", { name: "File registration" })).toBeVisible();
    expect(await screen.findByText("Status: pending")).toBeVisible();
  });

  it("hides upload and extraction actions for a viewer", async () => {
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/workspaces") {
        return Promise.resolve(jsonResponse({
          items: [{ id: "workspace-1", name: "Research", role: "viewer" }],
        }));
      }
      if (url === "/api/workspaces/workspace-1/projects") {
        return Promise.resolve(jsonResponse({
          items: [{
            id: "project-1",
            workspace_id: "workspace-1",
            name: "Active project",
            description: null,
            status: "active",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          }],
        }));
      }
      if (url === "/api/ai/capabilities") {
        return Promise.resolve(jsonResponse({
          enabled: false,
          available: false,
          status: "disabled",
          capabilities: ["file_intelligence", "project_intelligence", "reconstruction_plan"],
        }));
      }
      if (url === "/api/ai/projects/project-1/ai-analyses") {
        return Promise.resolve(jsonResponse({ items: [], limit: 20 }));
      }
      if (url.startsWith("/api/projects/project-1/files")) {
        return Promise.resolve(jsonResponse({
          items: [{
            id: "file-1",
            project_id: "project-1",
            ingestion_batch_id: null,
            registration_operation_id: null,
            original_filename: "report.pdf",
            original_extension: ".pdf",
            declared_media_type: "application/pdf",
            size_bytes: 10,
            sha256: "a".repeat(64),
            status: "available",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          }],
          limit: 100,
          next_after_created_at: null,
          next_after_id: null,
        }));
      }
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderCatalog("/workspaces/workspace-1/projects/project-1/files");

    expect(await screen.findByText("report.pdf")).toBeVisible();
    expect(screen.getByText("This workspace is read only for your account.")).toBeVisible();
    expect(screen.getByText("Read only")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Upload" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Extract PDF" })).not.toBeInTheDocument();
  });

  it("starts extraction for an available supported file and polls its operation", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/workspaces") {
        return Promise.resolve(jsonResponse({
          items: [{ id: "workspace-1", name: "Research", role: "member" }],
        }));
      }
      if (url === "/api/workspaces/workspace-1/projects") {
        return Promise.resolve(jsonResponse({
          items: [{
            id: "project-1",
            workspace_id: "workspace-1",
            name: "Active project",
            description: null,
            status: "active",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          }],
        }));
      }
      if (url === "/api/ai/capabilities") {
        return Promise.resolve(jsonResponse({
          enabled: false,
          available: false,
          status: "disabled",
          capabilities: ["file_intelligence", "project_intelligence", "reconstruction_plan"],
        }));
      }
      if (url === "/api/ai/projects/project-1/ai-analyses") {
        return Promise.resolve(jsonResponse({ items: [], limit: 20 }));
      }
      if (url.startsWith("/api/projects/project-1/files")) {
        return Promise.resolve(jsonResponse({
          items: [{
            id: "file-1",
            project_id: "project-1",
            ingestion_batch_id: null,
            registration_operation_id: null,
            original_filename: "report.pdf",
            original_extension: ".pdf",
            declared_media_type: "application/pdf",
            size_bytes: 10,
            sha256: "a".repeat(64),
            status: "available",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          }],
          limit: 100,
          next_after_created_at: null,
          next_after_id: null,
        }));
      }
      if (url === "/api/files/file-1/pdf-extraction" && init?.method === "POST") {
        return Promise.resolve(jsonResponse({
          id: "operation-1",
          file_asset_id: "file-1",
          operation_type: "pdf_extraction",
          status: "pending",
          attempt_count: 1,
          last_error_code: null,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        }, 202));
      }
      if (url === "/api/processing-operations/operation-1") {
        return Promise.resolve(jsonResponse({
          id: "operation-1",
          file_asset_id: "file-1",
          operation_type: "pdf_extraction",
          status: "pending",
          attempt_count: 1,
          last_error_code: null,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        }));
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderCatalog("/workspaces/workspace-1/projects/project-1/files");

    fireEvent.click(await screen.findByRole("button", { name: "Extract PDF" }));

    expect(await screen.findByRole("heading", { name: "File processing" })).toBeVisible();
    expect(await screen.findByText("Status: pending")).toBeVisible();
    expect(fetchMock.mock.calls.some(([input, init]) =>
      String(input) === "/api/files/file-1/pdf-extraction" && init?.method === "POST",
    )).toBe(true);
  });

  it("lets workspace owners resubmit project creation after a failed request", async () => {
    let created = false;
    let createAttempts = 0;
    const project = {
      id: "project-new",
      workspace_id: "workspace-1",
      name: "Local demo",
      description: "Sample project",
      status: "active",
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    };
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/workspaces") {
        return Promise.resolve(jsonResponse({
          items: [{ id: "workspace-1", name: "Research", role: "owner" }],
        }));
      }
      if (url === "/api/workspaces/workspace-1/projects" && init?.method === "POST") {
        createAttempts += 1;
        if (createAttempts === 1) {
          return Promise.resolve(jsonResponse({
            error: {
              code: "project_creation_failed",
              message: "Project could not be created.",
              request_id: "req-project-create",
            },
          }, 500));
        }
        created = true;
        return Promise.resolve(jsonResponse(project, 201));
      }
      if (url === "/api/workspaces/workspace-1/projects") {
        return Promise.resolve(jsonResponse({ items: created ? [project] : [] }));
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderCatalog("/workspaces/workspace-1/projects");

    fireEvent.change(await screen.findByLabelText("Project name"), {
      target: { value: "Local demo" },
    });
    fireEvent.change(screen.getByLabelText("Description"), {
      target: { value: "Sample project" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));

    expect(await screen.findByText("Project could not be created.")).toBeVisible();
    expect(screen.getByText(/req-project-create/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    expect(await screen.findByRole("link", { name: "Local demo" })).toBeVisible();
    expect(screen.getByText("Project created.")).toBeVisible();
    const createRequest = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(createRequest?.[1]?.body))).toEqual({
      name: "Local demo",
      description: "Sample project",
    });
  });

  it("keeps project creation unavailable to workspace viewers", async () => {
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/workspaces") {
        return Promise.resolve(jsonResponse({
          items: [{ id: "workspace-1", name: "Research", role: "viewer" }],
        }));
      }
      if (url === "/api/workspaces/workspace-1/projects") {
        return Promise.resolve(jsonResponse({ items: [] }));
      }
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderCatalog("/workspaces/workspace-1/projects");

    expect(await screen.findByText(/Ask an owner or admin to create one/)).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Create a project" })).not.toBeInTheDocument();
  });
});