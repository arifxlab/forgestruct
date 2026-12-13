import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CsvJsonTransformationAction } from "@/features/csv-export/csv-json-transformation-action";

const capability = {
  identifier: "csv-to-json",
  source_format: "csv" as const,
  target_format: "json" as const,
  output_extension: ".json",
  output_media_type: "application/json",
};

function renderAction() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route
            path="*"
            element={(
              <CsvJsonTransformationAction
                capability={capability}
                fileAssetId="file-1"
                projectId="project-1"
                workspaceId="workspace-1"
              />
            )}
          />
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/csv-json-transformations/:transformationId"
            element={<p>CSV JSON status destination</p>}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CSV to JSON action", () => {
  it("submits the selected parser options and navigates to status", async () => {
    let requestBody = "";
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      requestBody = String(init?.body);
      return new Response(JSON.stringify({ id: "transformation-1" }), { status: 202 });
    });
    vi.stubGlobal("fetch", fetchMock);
    renderAction();

    fireEvent.change(screen.getByLabelText("Delimiter"), { target: { value: ";" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "First row contains column headers" }));
    fireEvent.click(screen.getByRole("button", { name: "Convert CSV to JSON" }));

    expect(await screen.findByText("CSV JSON status destination")).toBeVisible();
    expect(JSON.parse(requestBody)).toEqual({
      encoding: "utf-8-sig",
      delimiter: ";",
      has_header: false,
    });
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("prevents submission for an invalid delimiter", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    renderAction();

    fireEvent.change(screen.getByLabelText("Delimiter"), { target: { value: "\n" } });

    expect(screen.getByRole("alert")).toHaveTextContent("Choose one delimiter character");
    expect(screen.getByRole("button", { name: "Convert CSV to JSON" })).toBeDisabled();
    await waitFor(() => expect(fetchMock).not.toHaveBeenCalled());
  });
});