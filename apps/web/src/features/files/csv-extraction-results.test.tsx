import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { CsvExtractionResults } from "@/features/files/csv-extraction-results";

function renderResults() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <CsvExtractionResults
          fileAssetId="file-1"
          workspaceId="workspace-1"
          projectId="project-1"
        />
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

function extractionPage(
  items: Array<{ sequence_number: number; cells: string[] }>,
  rowCount: number,
  nextAfterSequence: number | null,
) {
  return {
    id: "extraction-1",
    file_asset_id: "file-1",
    encoding: "utf-8",
    delimiter: ",",
    row_count: rowCount,
    column_count: 3,
    items,
    limit: 2,
    next_after_sequence: nextAfterSequence,
  };
}

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("CSV extraction results", () => {
  it("shows a loading state while rows are requested", () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));
    renderResults();

    expect(screen.getByRole("status")).toHaveTextContent("Loading extracted CSV rows");
  });

  it("shows an empty state for an empty CSV", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(extractionPage([], 0, null))));
    renderResults();

    expect(await screen.findByText("This CSV file contains no records.")).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("renders escaped cell text in an accessible scrollable table", async () => {
    const payload = extractionPage(
      [{ sequence_number: 1, cells: ["=SUM(1,2)", "<script>alert(1)</script>", "quoted\nvalue"] }],
      1,
      null,
    );
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(payload)));
    const { container } = renderResults();

    expect(await screen.findByRole("table")).toBeVisible();
    expect(screen.getByText("=SUM(1,2)")).toBeVisible();
    expect(screen.getByText("<script>alert(1)</script>")).toBeVisible();
    expect(container.querySelector("script")).toBeNull();
    expect(screen.getByRole("region", { name: "Scrollable extracted CSV rows" })).toHaveClass(
      "overflow-auto",
    );
  });

  it("pages by the exclusive sequence cursor and returns to the previous page", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(extractionPage(
        [{ sequence_number: 1, cells: ["first"] }],
        3,
        1,
      )))
      .mockResolvedValueOnce(jsonResponse(extractionPage(
        [{ sequence_number: 2, cells: ["second"] }],
        3,
        null,
      )));
    vi.stubGlobal("fetch", fetchMock);
    renderResults();

    expect(await screen.findByText("first")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("second")).toBeVisible();
    expect(String(fetchMock.mock.calls[1][0])).toContain("after_sequence=1");
    expect(screen.getByText("Page 2")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(await screen.findByText("first")).toBeVisible();
    expect(screen.getByText("Page 1")).toBeVisible();
  });

  it("shows retry guidance and a file activity link when rows are not available", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({
        error: {
          code: "conflict",
          message: "Conflict",
          request_id: "request-1",
          details: [],
        },
      }, 409))
      .mockResolvedValueOnce(jsonResponse(extractionPage([], 0, null)));
    vi.stubGlobal("fetch", fetchMock);
    renderResults();

    expect(await screen.findByText("Conflict")).toBeVisible();
    expect(screen.getByText("Check file activity for processing status and safe failure details.")).toBeVisible();
    expect(screen.getByRole("link", { name: "← File activity" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/file-1/activity",
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("This CSV file contains no records.")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});