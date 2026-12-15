import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { ProjectFilesPage } from "@/features/files/project-files-page";

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("project files page", () => {
  it("keeps the existing paginated catalog request and links each file to activity", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requests.push(url);
      if (url.endsWith("/workspaces")) {
        return new Response(JSON.stringify({
          items: [{ id: "workspace-1", name: "Workspace", role: "owner" }],
        }));
      }
      if (url.endsWith("/workspaces/workspace-1/projects")) {
        return new Response(JSON.stringify({
          items: [{
            id: "project-1",
            workspace_id: "workspace-1",
            name: "Project",
            status: "active",
          }],
        }));
      }
      if (url.endsWith("/ai/capabilities")) {
        return new Response(JSON.stringify({
          enabled: false,
          available: false,
          status: "disabled",
          capabilities: ["file_intelligence", "project_intelligence", "reconstruction_plan"],
        }));
      }
      if (url.includes("/ai/projects/project-1/ai-analyses")) {
        return new Response(JSON.stringify({ items: [], limit: 20 }));
      }
      if (url.includes("/projects/project-1/files?")) {
        return new Response(JSON.stringify({
          items: [
            {
              id: "file-1",
              original_filename: "report.pdf",
              original_extension: ".pdf",
              size_bytes: 123,
              status: "available",
              created_at: "2026-01-02T03:04:05Z",
            },
            {
              id: "file-csv",
              original_filename: "data.csv",
              original_extension: ".csv",
              size_bytes: 456,
              status: "available",
              created_at: "2026-01-03T03:04:05Z",
            },
            {
              id: "file-json",
              original_filename: "records.json",
              original_extension: ".json",
              size_bytes: 789,
              status: "available",
              created_at: "2026-01-04T03:04:05Z",
            },
          ],
          next_after_created_at: null,
          next_after_id: null,
        }));
      }
      if (url.endsWith("/files/file-csv/csv-extraction")) {
        return new Response(JSON.stringify({
          id: "csv-operation",
          file_asset_id: "file-csv",
          operation_type: "csv_extraction",
          status: "pending",
          attempt_count: 0,
          last_error_code: null,
          created_at: "2026-01-03T03:04:05Z",
          updated_at: "2026-01-03T03:04:05Z",
        }), { status: 202 });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          initialEntries={["/workspaces/workspace-1/projects/project-1/files"]}
        >
          <Routes>
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files"
              element={<ProjectFilesPage />}
            />
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/operations/:operationId"
              element={<p>CSV operation status route</p>}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("report.pdf")).toBeVisible();
    expect(await screen.findByText("data.csv")).toBeVisible();
    expect(screen.getByRole("heading", { name: "Search extracted content" })).toBeVisible();
    expect(screen.getByLabelText("Choose file")).toHaveAttribute(
      "accept",
      expect.stringContaining(".zip"),
    );
    expect(screen.getByRole("link", { name: "Transform data.csv" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-csv/transformation-capabilities?source_format=csv",
    );
    expect(screen.getByRole("link", { name: "Transform records.json" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-json/transformation-capabilities?source_format=json",
    );
    expect(screen.getAllByRole("link", { name: "Activity" })[0]).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-1/activity",
    );
    fireEvent.click(screen.getByRole("button", { name: "Extract CSV" }));
    expect(await screen.findByText("CSV operation status route")).toBeVisible();
    expect(requests).toContain("/api/projects/project-1/files?limit=100");
    expect(requests).toContain("/api/files/file-csv/csv-extraction");
    expect(requests.some((url) => url.includes("/activity"))).toBe(false);
  });

  it("starts plain-text extraction from the project file list", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requests.push(url);
      if (url.endsWith("/workspaces")) {
        return new Response(JSON.stringify({ items: [{ id: "workspace-1", name: "Workspace", role: "owner" }] }));
      }
      if (url.endsWith("/workspaces/workspace-1/projects")) {
        return new Response(JSON.stringify({
          items: [{ id: "project-1", workspace_id: "workspace-1", name: "Project", status: "active" }],
        }));
      }
      if (url.includes("/projects/project-1/files?")) {
        return new Response(JSON.stringify({
          items: [{
            id: "notes-1",
            original_filename: "notes.txt",
            original_extension: ".txt",
            size_bytes: 64,
            status: "available",
            created_at: "2026-01-02T03:04:05Z",
          }],
          next_after_created_at: null,
          next_after_id: null,
        }));
      }
      if (url.endsWith("/files/notes-1/txt-extraction")) {
        return new Response(JSON.stringify({
          id: "txt-operation",
          file_asset_id: "notes-1",
          operation_type: "txt_extraction",
          status: "pending",
          attempt_count: 0,
          last_error_code: null,
          created_at: "2026-01-02T03:04:05Z",
          updated_at: "2026-01-02T03:04:05Z",
        }), { status: 202 });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          initialEntries={["/workspaces/workspace-1/projects/project-1/files"]}
        >
          <Routes>
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files"
              element={<ProjectFilesPage />}
            />
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/operations/:operationId"
              element={<p>TXT operation status route</p>}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("notes.txt")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Extract TXT" }));
    expect(await screen.findByText("TXT operation status route")).toBeVisible();
    expect(requests).toContain("/api/files/notes-1/txt-extraction");
  });

  it("starts an inventory operation for a supported project archive", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requests.push(url);
      if (url.endsWith("/workspaces")) {
        return new Response(JSON.stringify({ items: [{ id: "workspace-1", name: "Workspace", role: "owner" }] }));
      }
      if (url.endsWith("/workspaces/workspace-1/projects")) {
        return new Response(JSON.stringify({
          items: [{ id: "project-1", workspace_id: "workspace-1", name: "Project", status: "active" }],
        }));
      }
      if (url.includes("/projects/project-1/files?")) {
        return new Response(JSON.stringify({
          items: [{
            id: "archive-1",
            original_filename: "source.zip",
            original_extension: ".zip",
            size_bytes: 123,
            status: "available",
            created_at: "2026-01-02T03:04:05Z",
          }],
          next_after_created_at: null,
          next_after_id: null,
        }));
      }
      if (url.endsWith("/files/archive-1/project-inventory")) {
        return new Response(JSON.stringify({
          id: "inventory-operation",
          file_asset_id: "archive-1",
          operation_type: "project_inventory",
          status: "pending",
          attempt_count: 0,
          last_error_code: null,
          created_at: "2026-01-02T03:04:05Z",
          updated_at: "2026-01-02T03:04:05Z",
        }), { status: 202 });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          initialEntries={["/workspaces/workspace-1/projects/project-1/files"]}
        >
          <Routes>
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files"
              element={<ProjectFilesPage />}
            />
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/project-inventory/:operationId"
              element={<p>Inventory operation status route</p>}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("source.zip")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Build inventory" }));
    expect(await screen.findByText("Inventory operation status route")).toBeVisible();
    expect(requests).toContain("/api/files/archive-1/project-inventory");
  });
});