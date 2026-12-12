import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { FilePurgeStatusPage } from "@/features/files/file-purge-status-page";

function renderStatusPage(status: string, lastErrorCode: string | null = null) {
  const requests: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    requests.push(url);
    return new Response(JSON.stringify({
      id: "purge-1",
      file_asset_id: "file-1",
      operation_type: "file_purge",
      status,
      attempt_count: 2,
      last_error_code: lastErrorCode,
      created_at: "2026-01-02T03:04:05Z",
      updated_at: "2026-01-02T03:05:05Z",
    }), { status: 200 });
  }));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        initialEntries={["/workspaces/workspace-1/projects/project-1/file-purges/purge-1"]}
      >
        <Routes>
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/file-purges/:operationId"
            element={<FilePurgeStatusPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return requests;
}

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("file purge status page", () => {
  it.each([
    ["pending", "Pending"],
    ["processing", "Processing"],
    ["retry_wait", "Waiting to retry"],
    ["completed", "Completed"],
    ["failed", "Failed"],
    ["needs_attention", "Needs attention"],
  ])("renders %s as %s", async (status, label) => {
    renderStatusPage(status);

    expect(await screen.findByText(`Status: ${label}`)).toBeVisible();
    expect(screen.getByText("Attempt 2")).toBeVisible();
    if (status === "completed") {
      expect(screen.getByText("Stored file content and derived data have been removed.")).toBeVisible();
    } else if (status === "failed" || status === "needs_attention") {
      expect(screen.getByRole("alert")).toHaveTextContent("Purge did not complete and requires attention.");
    } else {
      expect(screen.getByText("Status refreshes automatically while the purge is active.")).toBeVisible();
    }
  });

  it("supports manually refreshing a completed status", async () => {
    const requests = renderStatusPage("completed");
    expect(await screen.findByText("Status: Completed")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Refresh status" }));
    await waitFor(() => expect(requests).toHaveLength(2));
    expect(requests[0]).toBe("/api/processing-operations/purge-1");
  });

  it("shows terminal failure codes without offering a misleading purge retry", async () => {
    renderStatusPage("needs_attention", "FILE_PURGE_UNSUPPORTED_OBJECT");

    expect(await screen.findByText("Failure code: FILE_PURGE_UNSUPPORTED_OBJECT")).toBeVisible();
    expect(screen.queryByRole("button", { name: /retry purge/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh status" })).toBeVisible();
  });
});