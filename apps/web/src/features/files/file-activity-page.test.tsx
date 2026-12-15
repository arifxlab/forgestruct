import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import type { FileActivityItem } from "@/api/files";
import { FileActivityPage } from "@/features/files/file-activity-page";

const activityPath = "/workspaces/workspace-1/projects/project-1/files/file-1/activity";

function renderActivity(path = activityPath) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        initialEntries={[path]}
      >
        <Routes>
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/activity"
            element={<FileActivityPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    headers: { "Content-Type": "application/json" },
    status,
  });
}

function makeActivityItem(
  sourceType: FileActivityItem["source_type"],
  sourceId: string,
  overrides: Partial<FileActivityItem> = {},
): FileActivityItem {
  return {
    source_type: sourceType,
    source_id: sourceId,
    file_asset_id: "file-1",
    status: "completed",
    created_at: "2026-01-02T03:04:05Z",
    updated_at: "2026-01-02T03:06:07Z",
    attempt_count: 1,
    last_error_code: null,
    operation_type: null,
    ingestion_batch_id: null,
    processing_operation_id: null,
    processing_created_at: null,
    processing_updated_at: null,
    worksheet_id: null,
    output_file_asset_id: null,
    ...overrides,
  };
}

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("file activity page", () => {
  it("shows a loading state while the activity request is pending", () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));
    renderActivity();

    expect(screen.getByRole("status")).toHaveTextContent("Loading file activity");
  });

  it("shows an empty state when a file has no activity", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      items: [],
      limit: 50,
      next_cursor: null,
    })));
    renderActivity();

    expect(await screen.findByText("No activity has been recorded for this file yet.")).toBeVisible();
    expect(screen.queryByRole("navigation", { name: "Activity pages" })).not.toBeInTheDocument();
  });

  it("shows a retryable error when activity cannot be loaded", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({
        error: {
          code: "activity_unavailable",
          message: "Activity is temporarily unavailable.",
          request_id: "request-1",
          details: [],
        },
      }, 503))
      .mockResolvedValueOnce(jsonResponse({ items: [], limit: 50, next_cursor: null }));
    vi.stubGlobal("fetch", fetchMock);
    renderActivity();

    expect(await screen.findByText("Activity is temporarily unavailable.")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No activity has been recorded for this file yet.")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["csv-to-xlsx", "csv-xlsx-transformation"],
    ["json-to-xlsx", "json-xlsx-transformation"],
    ["xlsx-to-json", "xlsx-json-transformation"],
    ["json-to-html", "json-html-transformation"],
    ["csv-to-html", "csv-html-transformation"],
  ])("routes %s activity to registered transformation details", async (identifier, transformationId) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      items: [makeActivityItem("xlsx_csv_transformation", transformationId, {
        transformation_identifier: identifier,
      })],
      limit: 50,
      next_cursor: null,
    })));
    renderActivity();

    expect(await screen.findByRole("link", { name: "View details" })).toHaveAttribute(
      "href",
      `/workspaces/workspace-1/projects/project-1/files/file-1/transformations/${transformationId}`,
    );
  });

  it("displays safe lifecycle details and links each source to its existing workflow", async () => {
    const items = [
      makeActivityItem("registration", "registration-1", {
        status: "needs_attention",
        attempt_count: 2,
        last_error_code: "SAFE_REGISTRATION_CODE",
      }),
      makeActivityItem("processing_operation", "operation-1", {
        operation_type: "pdf_extraction",
        status: "failed",
        attempt_count: 3,
        last_error_code: "SAFE_PROCESSING_CODE",
      }),
      makeActivityItem("processing_operation", "csv-operation", {
        operation_type: "csv_extraction",
      }),
      makeActivityItem("xlsx_csv_transformation", "transformation-1", {
        operation_type: "xlsx_csv_transformation",
        transformation_identifier: "xlsx-to-csv",
        processing_operation_id: "processing-1",
        processing_created_at: "2026-01-02T02:00:00Z",
        processing_updated_at: "2026-01-02T03:00:00Z",
        worksheet_id: "worksheet-1",
      }),
      makeActivityItem("xlsx_csv_transformation", "csv-json-transformation", {
        operation_type: "xlsx_csv_transformation",
        transformation_identifier: "csv-to-json",
        processing_operation_id: "processing-csv-json",
      }),
      makeActivityItem("xlsx_csv_transformation", "json-csv-transformation", {
        operation_type: "xlsx_csv_transformation",
        transformation_identifier: "json-to-csv",
        processing_operation_id: "processing-json-csv",
      }),
    ];
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      items,
      limit: 50,
      next_cursor: null,
    })));
    renderActivity();

    expect(await screen.findByText("Status: needs attention")).toBeVisible();
    expect(screen.getByText("Status: failed")).toBeVisible();
    expect(screen.getByText("csv extraction")).toBeVisible();
    expect(screen.getByRole("heading", { name: "xlsx to csv transformation" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "csv to json transformation" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "json to csv transformation" })).toBeVisible();
    expect(screen.getByText("SAFE_REGISTRATION_CODE")).toBeVisible();
    expect(screen.getByText("SAFE_PROCESSING_CODE")).toBeVisible();
    expect(screen.getAllByText("Attempts", { exact: true })).toHaveLength(6);
    expect(screen.getAllByText("1", { exact: true })).toHaveLength(4);
    expect(screen.getByText("2", { exact: true })).toBeVisible();
    expect(screen.getByText("3", { exact: true })).toBeVisible();
    expect(screen.getAllByText("Created", { exact: true })).toHaveLength(6);
    expect(screen.getAllByText("Updated", { exact: true })).toHaveLength(6);

    const links = screen.getAllByRole("link", { name: "View details" });
    expect(links).toHaveLength(6);
    expect(links[0]).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/registrations/registration-1",
    );
    expect(links[1]).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-1/operations/operation-1",
    );
    expect(links[2]).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-1/operations/csv-operation",
    );
    expect(links[3]).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-1/transformations/transformation-1",
    );
    expect(links[4]).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-1/csv-json-transformations/csv-json-transformation",
    );
    expect(links[5]).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-1/json-csv-transformations/json-csv-transformation",
    );
    expect(screen.queryByText(/raw error|storage key|file contents/i)).not.toBeInTheDocument();
  });

  it("paginates with the returned cursor and can return to the previous page", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({
        items: [makeActivityItem("processing_operation", "operation-1", {
          operation_type: "pdf_extraction",
        })],
        limit: 1,
        next_cursor: "next-page-token",
      }))
      .mockResolvedValueOnce(jsonResponse({
        items: [makeActivityItem("processing_operation", "operation-2", {
          operation_type: "docx_extraction",
        })],
        limit: 1,
        next_cursor: null,
      }));
    vi.stubGlobal("fetch", fetchMock);
    renderActivity();

    expect(await screen.findByText("pdf extraction")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("docx extraction")).toBeVisible();
    expect(String(fetchMock.mock.calls[1][0])).toContain("cursor=next-page-token");
    expect(screen.getByText("Page 2")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    await waitFor(() => expect(screen.getByText("Page 1")).toBeVisible());
    expect(screen.getByText("pdf extraction")).toBeVisible();
  });
});