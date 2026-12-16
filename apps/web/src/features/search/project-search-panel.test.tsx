import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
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
    offset: 0,
    has_more: false,
    next_offset: null,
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
      offset: 0,
      has_more: false,
      next_offset: null,
      items: [
        {
          file_id: "file-pdf",
          file_name: "report.pdf",
          format: "pdf",
          location: "Page 2",
          excerpt: unsafeLookingExcerpt,
          score: 0.81,
          extractor_version: "pdf-v2",
          extracted_at: null,
        },
        {
          file_id: "file-docx",
          file_name: "notes.docx",
          format: "docx",
          location: "Block 4 (table)",
          excerpt: "Table excerpt",
          score: 0.72,
          extractor_version: "docx-v1",
          extracted_at: null,
        },
        {
          file_id: "file-xlsx",
          file_name: "workbook.xlsx",
          format: "xlsx",
          location: "Worksheet Data, cell B4",
          excerpt: "Cell excerpt",
          score: 0.64,
          extractor_version: "xlsx-v1",
          extracted_at: null,
        },
        {
          file_id: "file-csv",
          file_name: "records.csv",
          format: "csv",
          location: "Row 8",
          excerpt: "CSV excerpt",
          score: 0.53,
          extractor_version: "csv-v1",
          extracted_at: null,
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
      offset: 0,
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
      offset: 0,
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

  it("loads the next offset when more results are available", async () => {
    const firstPage: ProjectSearchResponse = {
      ...emptyResponse("nebula"),
      has_more: true,
      next_offset: 25,
      items: [
        {
          file_id: "file-first",
          file_name: "first.txt",
          format: "txt",
          location: "Line 1",
          excerpt: "A <b>nebula</b> result",
          score: 0.8,
          extractor_version: "txt-v1",
          extracted_at: null,
        },
      ],
    };
    const secondPage: ProjectSearchResponse = {
      ...emptyResponse("nebula"),
      offset: 25,
      items: [
        {
          file_id: "file-second",
          file_name: "second.txt",
          format: "txt",
          location: "Line 2",
          excerpt: "Another nebula result",
          score: 0.4,
          extractor_version: "txt-v1",
          extracted_at: null,
        },
      ],
    };
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const request = JSON.parse(String(init?.body)) as { offset: number };
      return jsonResponse(request.offset === 0 ? firstPage : secondPage);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderProjectSearchPanel();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search terms" }), {
      target: { value: "nebula" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("first.txt")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Load more results" }));
    expect(await screen.findByText("second.txt")).toBeVisible();

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(JSON.parse(String(fetchMock.mock.calls[1]?.[1]?.body))).toEqual({
      query: "nebula",
      limit: 25,
      offset: 25,
    });
  });

  it("cancels the previous request and ignores its stale response after a query change", async () => {
    let completeFirstRequest!: (response: Response) => void;
    let firstSignal: AbortSignal | undefined;
    const firstResponse = new Promise<Response>((resolve) => {
      completeFirstRequest = resolve;
    });
    const fetchMock = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      const request = JSON.parse(String(init?.body)) as { query: string };
      if (request.query === "old term") {
        firstSignal = init?.signal ?? undefined;
        return firstResponse;
      }
      return Promise.resolve(jsonResponse({
        ...emptyResponse("new term"),
        items: [
          {
            file_id: "file-new",
            file_name: "new-result.pdf",
            format: "pdf",
            location: "Page 1",
            excerpt: "New result",
            score: 0.5,
            extractor_version: "pdf-v1",
            extracted_at: null,
          },
        ],
      }));
    });
    vi.stubGlobal("fetch", fetchMock);
    renderProjectSearchPanel();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search terms" }), {
      target: { value: "old term" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    fireEvent.change(screen.getByRole("searchbox", { name: "Search terms" }), {
      target: { value: "new term" },
    });
    expect(firstSignal?.aborted).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("New result")).toBeVisible();

    await act(async () => {
      completeFirstRequest(jsonResponse({
        ...emptyResponse("old term"),
        items: [
          {
            file_id: "file-old",
            file_name: "old-result.pdf",
            format: "pdf",
            location: "Page 1",
            excerpt: "Old result",
            score: 0.9,
            extractor_version: "pdf-v1",
            extracted_at: null,
          },
        ],
      }));
    });
    expect(screen.queryByText("Old result")).not.toBeInTheDocument();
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