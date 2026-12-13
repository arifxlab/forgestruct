import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { JsonCsvTransformationAction } from "@/features/csv-export/json-csv-transformation-action";

const capability = {
  identifier: "json-to-csv",
  source_format: "json" as const,
  target_format: "csv" as const,
  output_extension: ".csv",
  output_media_type: "text/csv",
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
              <JsonCsvTransformationAction
                capability={capability}
                fileAssetId="file-1"
                projectId="project-1"
                workspaceId="workspace-1"
              />
            )}
          />
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/json-csv-transformations/:transformationId"
            element={<p>JSON CSV status destination</p>}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("JSON to CSV action", () => {
  it("submits selected output options and navigates to status", async () => {
    let requestBody = "";
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      requestBody = String(init?.body);
      return new Response(JSON.stringify({ id: "transformation-1" }), { status: 202 });
    });
    vi.stubGlobal("fetch", fetchMock);
    renderAction();

    fireEvent.change(screen.getByLabelText("Delimiter"), { target: { value: ";" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Include a header row" }));
    fireEvent.click(screen.getByRole("button", { name: "Convert JSON to CSV" }));

    expect(await screen.findByText("JSON CSV status destination")).toBeVisible();
    expect(JSON.parse(requestBody)).toEqual({
      encoding: "utf-8-sig",
      delimiter: ";",
      include_header: false,
    });
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("prevents submission for an invalid delimiter", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    renderAction();

    fireEvent.change(screen.getByLabelText("Delimiter"), { target: { value: "\n" } });

    expect(screen.getByRole("alert")).toHaveTextContent("Choose one delimiter character");
    expect(screen.getByRole("button", { name: "Convert JSON to CSV" })).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});