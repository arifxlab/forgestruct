import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { ProjectInventoryPage } from "@/features/files/project-inventory-page";

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

function renderInventoryPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        initialEntries={[
          "/workspaces/workspace-1/projects/project-1/files/asset-1/project-inventory/operation-1",
        ]}
      >
        <Routes>
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/project-inventory/:operationId"
            element={<ProjectInventoryPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("project inventory page", () => {
  it("shows the completed inventory and file provenance", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((input: RequestInfo | URL) => {
        const path = String(input);
        const body = path.includes("/project-inventory")
          ? {
              id: "inventory-1",
              file_asset_id: "asset-1",
              processing_operation_id: "operation-1",
              source_sha256: "source-hash",
              source_format: "zip",
              inventory_sha256: "inventory-hash",
              file_count: 1,
              total_bytes: 12,
              entries: [
                {
                  path: "src/main.py",
                  size_bytes: 12,
                  sha256: "file-hash",
                  file_type: "python",
                },
              ],
              created_at: "2026-01-01T00:01:00Z",
            }
          : {
              id: "operation-1",
              file_asset_id: "asset-1",
              operation_type: "project_inventory",
              status: "completed",
              attempt_count: 1,
              last_error_code: null,
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:01:00Z",
            };
        return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
      }),
    );

    renderInventoryPage();

    expect(await screen.findByText("src/main.py")).toBeVisible();
    expect(screen.getByText("source-hash")).toBeVisible();
    expect(screen.getByText("inventory-hash")).toBeVisible();
    expect(screen.getByText("python")).toBeVisible();
  });

  it("shows terminal operation failures without requesting an inventory", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          id: "operation-1",
          file_asset_id: "asset-1",
          operation_type: "project_inventory",
          status: "failed",
          attempt_count: 1,
          last_error_code: "PROJECT_INVENTORY_INVALID_ARCHIVE",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:01:00Z",
        }),
        { status: 200 },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    renderInventoryPage();

    expect(await screen.findByText("Inventory failed: PROJECT_INVENTORY_INVALID_ARCHIVE"))
      .toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});