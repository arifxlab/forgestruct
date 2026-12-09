# Sprint 14 Independent Review Package — 5 of 5

## Frontend tests

### `apps/web/src/features/files/file-activity-page.test.tsx` — complete new test file

```tsx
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
      makeActivityItem("xlsx_csv_transformation", "transformation-1", {
        operation_type: "xlsx_csv_transformation",
        processing_operation_id: "processing-1",
        processing_created_at: "2026-01-02T02:00:00Z",
        processing_updated_at: "2026-01-02T03:00:00Z",
        worksheet_id: "worksheet-1",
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
    expect(screen.getByText("SAFE_REGISTRATION_CODE")).toBeVisible();
    expect(screen.getByText("SAFE_PROCESSING_CODE")).toBeVisible();
    expect(screen.getAllByText("Attempts", { exact: true })).toHaveLength(3);
    expect(screen.getByText("1", { exact: true })).toBeVisible();
    expect(screen.getByText("2", { exact: true })).toBeVisible();
    expect(screen.getByText("3", { exact: true })).toBeVisible();
    expect(screen.getAllByText("Created", { exact: true })).toHaveLength(3);
    expect(screen.getAllByText("Updated", { exact: true })).toHaveLength(3);

    const links = screen.getAllByRole("link", { name: "View details" });
    expect(links).toHaveLength(3);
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
      "/workspaces/workspace-1/projects/project-1/files/file-1/transformations/transformation-1",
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
```

### `apps/web/src/features/files/project-files-page.test.tsx` — complete new regression test

```tsx
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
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
      if (url.includes("/projects/project-1/files?")) {
        return new Response(JSON.stringify({
          items: [{
            id: "file-1",
            original_filename: "report.pdf",
            original_extension: ".pdf",
            size_bytes: 123,
            status: "available",
            created_at: "2026-01-02T03:04:05Z",
          }],
          next_after_created_at: null,
          next_after_id: null,
        }));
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
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("report.pdf")).toBeVisible();
    expect(screen.getByRole("link", { name: "Activity" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-1/activity",
    );
    expect(requests).toContain("/api/projects/project-1/files?limit=100");
    expect(requests.some((url) => url.includes("/activity"))).toBe(false);
  });
});
```

## UI test coverage represented

- Activity-page loading, empty, retryable error, successful display, safe status/error details, source-specific workflow links, and cursor pagination/back-navigation.
- Project-files regression test verifies the existing paginated catalog URL remains `/api/projects/project-1/files?limit=100`, shows the per-file Activity link, and does not fetch activity until the user opens that route.
- The tests exercise component behavior with mocked HTTP responses; authorization enforcement itself is covered by the backend integration test and existing protected-route/API behavior.