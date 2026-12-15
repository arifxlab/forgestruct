import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { FilePurgeStatusPage } from "@/features/files/file-purge-status-page";
import { ProjectFilesPage } from "@/features/files/project-files-page";

const file = {
  id: "file-1",
  original_filename: "report.pdf",
  original_extension: ".pdf",
  size_bytes: 123,
  status: "available",
  created_at: "2026-01-02T03:04:05Z",
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status });
}

function installBaseResponses(
  onDelete: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>,
  requests: Array<{ url: string; method: string }>,
) {
  let deletionAccepted = false;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    requests.push({ url, method });

    if (url.endsWith("/workspaces")) {
      return jsonResponse({ items: [{ id: "workspace-1", name: "Workspace", role: "owner" }] });
    }
    if (url.endsWith("/workspaces/workspace-1/projects")) {
      return jsonResponse({
        items: [{
          id: "project-1",
          workspace_id: "workspace-1",
          name: "Project",
          status: "active",
        }],
      });
    }
    if (url.endsWith("/api/ai/capabilities")) {
      return jsonResponse({
        enabled: false,
        available: false,
        status: "disabled",
        capabilities: ["file_intelligence", "project_intelligence", "reconstruction_plan"],
      });
    }
    if (url.endsWith("/api/ai/projects/project-1/ai-analyses")) {
      return jsonResponse({ items: [], limit: 20 });
    }
    if (url.includes("/projects/project-1/files?")) {
      return jsonResponse({
        items: deletionAccepted ? [] : [file],
        limit: 100,
        next_after_created_at: null,
        next_after_id: null,
      });
    }
    if (url === "/api/files/file-1" && method === "DELETE") {
      const response = await onDelete(input, init);
      deletionAccepted = response.status === 202 || deletionAccepted;
      return response;
    }
    if (url === "/api/processing-operations/purge-1") {
      return jsonResponse({
        id: "purge-1",
        file_asset_id: "file-1",
        operation_type: "file_purge",
        status: "pending",
        attempt_count: 0,
        last_error_code: null,
        created_at: "2026-01-02T03:04:05Z",
        updated_at: "2026-01-02T03:04:05Z",
      });
    }
    throw new Error(`Unexpected request: ${method} ${url}`);
  }));
}

function renderFileRoutes(queryClient = new QueryClient({
  defaultOptions: { queries: { retry: false } },
})) {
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
            path="/workspaces/:workspaceId/projects/:projectId/file-purges/:operationId"
            element={<FilePurgeStatusPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return queryClient;
}

afterEach(() => {
  setAccessToken(null);
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe("file deletion workflow", () => {
  it("confirms deletion, tracks the accepted operation, invalidates caches, and can revisit status", async () => {
    const requests: Array<{ url: string; method: string }> = [];
    installBaseResponses(
      async () => jsonResponse({ operation_id: "purge-1", status: "pending", attempt_count: 0 }, 202),
      requests,
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    renderFileRoutes(queryClient);

    expect(await screen.findByText("report.pdf")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Delete report.pdf" }));
    expect(screen.getByRole("alertdialog", { name: "Delete report.pdf?" })).toBeVisible();
    expect(screen.getByText(/permanent cleanup of its stored content and derived data/i)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(requests.some((request) => request.method === "DELETE")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Delete report.pdf" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete file" }));
    expect(await screen.findByText("Status: Pending")).toBeVisible();
    expect(screen.getByText("File access was removed immediately. Physical cleanup is still in progress.")).toBeVisible();
    expect(requests).toContainEqual({ url: "/api/files/file-1", method: "DELETE" });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["project-files", "project-1"] });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["project-search", "project-1"] });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["file-activity", "file-1"] });

    fireEvent.click(screen.getByRole("link", { name: "Back to project files" }));
    expect(await screen.findByRole("heading", { name: "Recent file deletions" })).toBeVisible();
    expect(screen.getByRole("link", { name: "View purge status purge-1" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/file-purges/purge-1",
    );
  });

  it("allows a safe retry after a network interruption without claiming whether the first request succeeded", async () => {
    const requests: Array<{ url: string; method: string }> = [];
    let attempts = 0;
    installBaseResponses(async () => {
      attempts += 1;
      if (attempts === 1) {
        throw new TypeError("Failed to fetch");
      }
      return jsonResponse({ operation_id: "purge-1", status: "pending", attempt_count: 0 }, 202);
    }, requests);
    renderFileRoutes();

    expect(await screen.findByText("report.pdf")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Delete report.pdf" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete file" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/couldn't confirm whether deletion was accepted/i);
    fireEvent.click(screen.getByRole("button", { name: "Retry deletion request" }));
    expect(await screen.findByText("Status: Pending")).toBeVisible();
    expect(attempts).toBe(2);
  });

  it("explains authorization failures and leaves the confirmation available", async () => {
    const requests: Array<{ url: string; method: string }> = [];
    installBaseResponses(async () => jsonResponse({
      error: { code: "forbidden", message: "You are not allowed to perform this action." },
    }, 403), requests);
    renderFileRoutes();

    expect(await screen.findByText("report.pdf")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Delete report.pdf" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete file" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("You don't have permission to delete this file.");
    expect(screen.getByRole("alertdialog", { name: "Delete report.pdf?" })).toBeVisible();
    await waitFor(() => expect(requests.filter((request) => request.method === "DELETE")).toHaveLength(1));
  });
});