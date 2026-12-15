import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { FileTransformationDiscoveryPage } from "@/features/files/file-transformation-discovery-page";

function renderPage(entry: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/transformation-capabilities"
            element={<FileTransformationDiscoveryPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status });
}

function projectResponse() {
  return jsonResponse({
    items: [{ id: "project-1", workspace_id: "workspace-1", name: "Project", status: "active" }],
  });
}

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("file transformation discovery page", () => {
  it("discovers CSV transformations directly without requiring CSV extraction", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requests.push(url);
      if (url.endsWith("/workspaces")) {
        return jsonResponse({ items: [{ id: "workspace-1", name: "Workspace", role: "owner" }] });
      }
      if (url.endsWith("/workspaces/workspace-1/projects")) {
        return projectResponse();
      }
      if (url.includes("transformation-capabilities?source_format=csv")) {
        return jsonResponse({
          items: [{
            identifier: "csv-to-xlsx",
            source_format: "csv",
            target_format: "xlsx",
            output_extension: ".xlsx",
            output_media_type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          }],
          source_formats: ["csv"],
          target_formats: ["xlsx"],
        });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    renderPage(
      "/workspaces/workspace-1/projects/project-1/files/file-csv/transformation-capabilities?source_format=csv",
    );

    expect(await screen.findByText("CSV → XLSX")).toBeVisible();
    expect(screen.getByRole("button", { name: "Transform to XLSX" })).toBeVisible();
    expect(requests.some((url) => url.includes("/csv-extraction"))).toBe(false);
  });

  it("explains that XLSX transformations require an extraction", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/workspaces")) {
        return jsonResponse({ items: [{ id: "workspace-1", name: "Workspace", role: "owner" }] });
      }
      if (url.endsWith("/workspaces/workspace-1/projects")) {
        return projectResponse();
      }
      if (url.endsWith("/files/file-xlsx/xlsx-extraction")) {
        return jsonResponse({ error: { code: "resource_not_found", message: "Not Found" } }, 404);
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    renderPage(
      "/workspaces/workspace-1/projects/project-1/files/file-xlsx/transformation-capabilities?source_format=xlsx",
    );

    expect(
      await screen.findByText(
        "Extract this workbook from the project files page before starting XLSX transformations.",
      ),
    ).toBeVisible();
    expect(screen.queryByRole("button", { name: "Transform to JSON" })).not.toBeInTheDocument();
  });

  it("shows unsupported source formats as unavailable", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/workspaces")) {
        return jsonResponse({ items: [{ id: "workspace-1", name: "Workspace", role: "owner" }] });
      }
      if (url.endsWith("/workspaces/workspace-1/projects")) {
        return projectResponse();
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    renderPage(
      "/workspaces/workspace-1/projects/project-1/files/file-html/transformation-capabilities?source_format=html",
    );

    expect(await screen.findByText("This file format has no transformations available.")).toBeVisible();
  });
});