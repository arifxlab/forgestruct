import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { ProcessingStatusPage } from "@/features/processing/processing-status-page";

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("processing status page", () => {
  it("shows terminal failure codes and does not display active polling", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({
          id: "operation-1",
          file_asset_id: "asset-1",
          operation_type: "pdf_extraction",
          status: "failed",
          attempt_count: 2,
          last_error_code: "pdf_parse_failed",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        }), { status: 200 }),
      ),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          initialEntries={[
            "/workspaces/workspace-1/projects/project-1/files/asset-1/operations/operation-1",
          ]}
        >
          <Routes>
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/operations/:operationId"
              element={<ProcessingStatusPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Failure code: pdf_parse_failed")).toBeVisible();
    expect(screen.queryByText("Status refreshes automatically while active.")).not.toBeInTheDocument();
  });
});