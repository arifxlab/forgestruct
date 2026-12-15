import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TransformationCapabilityDiscovery } from "@/features/csv-export/transformation-capability-discovery";

function renderDiscovery(sourceFormat: "csv" | "json" | "xlsx" = "xlsx") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <TransformationCapabilityDiscovery
          canWrite
          fileAssetId="file-1"
          projectId="project-1"
          selectedWorksheetId="worksheet-1"
          sourceFormat={sourceFormat}
          workspaceId="workspace-1"
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status });
}

const xlsxCsvCapabilities = {
  items: [{
    identifier: "xlsx-to-csv",
    source_format: "xlsx",
    target_format: "csv",
    output_extension: ".csv",
    output_media_type: "text/csv",
  }],
  source_formats: ["xlsx"],
  target_formats: ["csv"],
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("transformation capability discovery", () => {
  it("shows a loading state while capabilities are requested", () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));
    renderDiscovery();

    expect(screen.getByText("Checking available transformations…")).toBeVisible();
  });

  it("shows an empty state when the source format has no capabilities", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      items: [],
      source_formats: [],
      target_formats: [],
    })));
    renderDiscovery();

    expect(await screen.findByText("No transformations are available for this file format.")).toBeVisible();
  });

  it("shows available output formats and the existing CSV action", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(xlsxCsvCapabilities)));
    renderDiscovery();

    expect(await screen.findByText("XLSX → CSV")).toBeVisible();
    expect(screen.getByText("Output: .csv · text/csv")).toBeVisible();
    expect(screen.getByRole("button", { name: "Export worksheet to CSV" })).toBeVisible();
  });

  it("shows the CSV to JSON action from discovered capabilities", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      items: [{
        identifier: "csv-to-json",
        source_format: "csv",
        target_format: "json",
        output_extension: ".json",
        output_media_type: "application/json",
      }],
      source_formats: ["csv"],
      target_formats: ["json"],
    })));
    renderDiscovery("csv");

    expect(await screen.findByText("CSV → JSON")).toBeVisible();
    expect(screen.getByLabelText("Encoding")).toBeVisible();
    expect(screen.getByLabelText("Delimiter")).toHaveValue(",");
    expect(screen.getByRole("checkbox", { name: "First row contains column headers" })).toBeChecked();
    expect(screen.getByRole("button", { name: "Convert CSV to JSON" })).toBeVisible();
  });

  it("shows the JSON to CSV action from discovered capabilities", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      items: [{
        identifier: "json-to-csv",
        source_format: "json",
        target_format: "csv",
        output_extension: ".csv",
        output_media_type: "text/csv",
      }],
      source_formats: ["json"],
      target_formats: ["csv"],
    })));
    renderDiscovery("json");

    expect(await screen.findByText("JSON → CSV")).toBeVisible();
    expect(screen.getByLabelText("Encoding")).toBeVisible();
    expect(screen.getByLabelText("Delimiter")).toHaveValue(",");
    expect(screen.getByRole("checkbox", { name: "Include a header row" })).toBeChecked();
    expect(screen.getByRole("button", { name: "Convert JSON to CSV" })).toBeVisible();
  });

  it("shows safe CSV HTML options including its header setting", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      items: [{
        identifier: "csv-to-html",
        source_format: "csv",
        target_format: "html",
        output_extension: ".html",
        output_media_type: "text/html",
      }],
      source_formats: ["csv"],
      target_formats: ["html"],
    })));
    renderDiscovery("csv");

    expect(await screen.findByText("CSV → HTML")).toBeVisible();
    expect(screen.getByLabelText("Encoding")).toBeVisible();
    expect(screen.getByLabelText("Delimiter")).toHaveValue(",");
    expect(screen.getByRole("checkbox", { name: "First CSV row contains headers" })).toBeChecked();
    expect(screen.getByRole("button", { name: "Transform to HTML" })).toBeVisible();
  });

  it("submits a newly registered transformation with an idempotency key", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL, _init?: RequestInit) => {
      if (String(input).includes("transformation-capabilities")) {
        return Promise.resolve(jsonResponse({
          items: [{
            identifier: "csv-to-xlsx",
            source_format: "csv",
            target_format: "xlsx",
            output_extension: ".xlsx",
            output_media_type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          }],
          source_formats: ["csv"],
          target_formats: ["xlsx"],
        }));
      }
      return Promise.resolve(jsonResponse({
        id: "transformation-1",
        source_file_asset_id: "file-1",
        transformation_identifier: "csv-to-xlsx",
        transformation_options: {},
        worksheet_id: null,
        worksheet_name: null,
        processing_operation_id: "operation-1",
        processing_operation_status: "queued",
        processing_operation_attempt_count: 0,
        processing_operation_last_error_code: null,
        output_file_asset_id: null,
        output_file_asset: null,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      }, 202));
    });
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("crypto", { randomUUID: () => "stable-request-key" });
    renderDiscovery("csv");

    fireEvent.click(await screen.findByRole("button", { name: "Transform to XLSX" }));

    expect(await screen.findByText("CSV → XLSX")).toBeVisible();
    const request = fetchMock.mock.calls.find(([input]) =>
      String(input) === "/api/files/file-1/transformations",
    );
    expect(request).toBeDefined();
    expect(new Headers(request?.[1]?.headers).get("Idempotency-Key")).toBe("stable-request-key");
    expect(JSON.parse(String(request?.[1]?.body))).toEqual({
      transformation_identifier: "csv-to-xlsx",
      worksheet_id: null,
      options: { encoding: "utf-8-sig", delimiter: "," },
    });
  });

  it("shows an error and retries capability discovery", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ error: "failure" }, 503))
      .mockResolvedValueOnce(jsonResponse(xlsxCsvCapabilities));
    vi.stubGlobal("fetch", fetchMock);
    renderDiscovery();

    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));

    expect(await screen.findByText("XLSX → CSV")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});