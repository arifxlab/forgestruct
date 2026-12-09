import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useParams } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import type { ProjectSearchResponse } from "@/api/search";
import { ProjectSearchPanel } from "@/features/search/project-search-panel";

const projectFilesPath = "/workspaces/workspace-1/projects/project-1/files";

function renderProjectSearchPanel() {
  const queryClient = new QueryClient({
    defaultOptions: {
      mutations: { retry: false },
      queries: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        initialEntries={[projectFilesPath]}
      >
        <Routes>
          <Route
            element={<ProjectSearchPanel projectId="project-1" workspaceId="workspace-1" />}
            path={projectFilesPath}
          />
          <Route
            element={<ExtractionResultRoute />}
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/extractions/:kind"
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function ExtractionResultRoute() {
  const { kind = "unknown" } = useParams();
  return <p>{kind.toUpperCase()} extraction result view</p>;
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    headers: { "Content-Type": "application/json" },
    status,
  });
}

function emptyResponse(query: string, format: ProjectSearchResponse["format"] = null) {
  return {
    query,
    format,
    limit: 25,
    items: [],
  } satisfies ProjectSearchResponse;
}

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("project search panel", () => {
  it("submits on form action and renders safe results with format-specific extraction links", async () => {
    const unsafeLookingExcerpt = "<img src=x onerror=alert(1)> plain text excerpt";
    const response: ProjectSearchResponse = {
      query: "nebula quartz",
      format: null,
      limit: 25,
      items: [
        {
          file_id: "file-pdf",
          file_name: "report.pdf",
          format: "pdf",
          location: "Page 2",
          excerpt: unsafeLookingExcerpt,
        },
        {
          file_id: "file-docx",
          file_name: "notes.docx",
          format: "docx",
          location: "Block 4 (table)",
          excerpt: "Table excerpt",
        },
        {
          file_id: "file-xlsx",
          file_name: "workbook.xlsx",
          format: "xlsx",
          location: "Worksheet Data, cell B4",
          excerpt: "Cell excerpt",
        },
        {
          file_id: "file-csv",
          file_name: "records.csv",
          format: "csv",
          location: "Row 8",
          excerpt: "CSV excerpt",
        },
      ],
    };
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) => jsonResponse(response),
    );
    vi.stubGlobal("fetch", fetchMock);
    setAccessToken("test-access-token");
    const { container } = renderProjectSearchPanel();

    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole("searchbox", { name: "Search terms" }), {
      target: { value: " nebula quartz " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(await screen.findByText(unsafeLookingExcerpt)).toBeVisible();
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText(/Worksheet Data, cell B4/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Open extraction results for report.pdf" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-pdf/extractions/pdf",
    );
    expect(screen.getByRole("link", { name: "Open extraction results for notes.docx" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-docx/extractions/docx",
    );
    expect(screen.getByRole("link", { name: "Open extraction results for workbook.xlsx" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-xlsx/extractions/xlsx",
    );
    fireEvent.click(screen.getByRole("link", { name: "Open extraction results for records.csv" }));
    expect(await screen.findByText("CSV extraction result view")).toBeVisible();

    const [requestUrl, requestInit] = fetchMock.mock.calls[0] ?? [];
    expect(String(requestUrl)).toBe("/api/projects/project-1/search");
    expect(JSON.parse(String(requestInit?.body))).toEqual({
      query: "nebula quartz",
      limit: 25,
    });
    expect(new Headers(requestInit?.headers).get("Authorization")).toBe("Bearer test-access-token");
  });

  it("submits the selected format filter", async () => {
    const response = emptyResponse("revenue", "xlsx");
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) => jsonResponse(response),
    );
    vi.stubGlobal("fetch", fetchMock);
    renderProjectSearchPanel();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search terms" }), {
      target: { value: "revenue" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: "File format" }), {
      target: { value: "xlsx" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(await screen.findByText("No extracted content matched your search.")).toBeVisible();
    const requestInit = fetchMock.mock.calls[0]?.[1];
    expect(JSON.parse(String(requestInit?.body))).toEqual({
      query: "revenue",
      format: "xlsx",
      limit: 25,
    });
  });

  it("shows a loading state while the submitted search is pending", async () => {
    let completeRequest!: (response: Response) => void;
    const pendingResponse = new Promise<Response>((resolve) => {
      completeRequest = resolve;
    });
    vi.stubGlobal(
      "fetch",
      vi.fn((_input: RequestInfo | URL, _init?: RequestInit) => pendingResponse),
    );
    renderProjectSearchPanel();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search terms" }), {
      target: { value: "nebula" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(await screen.findByRole("status")).toHaveTextContent("Searching extracted content");
    completeRequest(jsonResponse(emptyResponse("nebula")));
    expect(await screen.findByText("No extracted content matched your search.")).toBeVisible();
  });

  it("shows an error and allows retrying to an empty state", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({
        error: {
          code: "search_unavailable",
          message: "Search is temporarily unavailable.",
          request_id: "request-1",
          details: [],
        },
      }, 503))
      .mockResolvedValueOnce(jsonResponse(emptyResponse("nebula")));
    vi.stubGlobal("fetch", fetchMock);
    renderProjectSearchPanel();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search terms" }), {
      target: { value: "nebula" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(await screen.findByText("Search is temporarily unavailable.")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No extracted content matched your search.")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});