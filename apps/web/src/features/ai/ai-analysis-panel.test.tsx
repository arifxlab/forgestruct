import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import type { FileAsset } from "@/api/files";
import { AIAnalysisPanel } from "@/features/ai/ai-analysis-panel";

const file = {
  id: "file-1",
  original_filename: "package.json",
  original_extension: ".json",
  size_bytes: 128,
  status: "available",
  created_at: "2026-01-02T03:04:05Z",
} as FileAsset;

const secondFile = {
  ...file,
  id: "file-2",
  original_filename: "README.md",
} as FileAsset;

function renderPanel(files: FileAsset[] = [file]) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AIAnalysisPanel canWrite files={files} projectId="project-1" />
    </QueryClientProvider>,
  );
}

function response(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), { status });
}

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("AI analysis panel", () => {
  it("shows the disabled state and keeps deterministic processing available", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/ai/capabilities")) {
        return response({
          enabled: false,
          available: false,
          status: "disabled",
          max_files_per_analysis: 10,
          capabilities: ["file_intelligence", "project_intelligence", "reconstruction_plan"],
        });
      }
      if (url.endsWith("/ai/projects/project-1/ai-analyses")) {
        return response({ items: [], limit: 20 });
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPanel();

    expect(await screen.findByText(/AI analysis is disabled/)).toBeVisible();
    expect(screen.getByText(/Deterministic file processing remains available/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Request analysis" })).not.toBeInTheDocument();
  });

  it("submits selected evidence and renders completed, evidence-backed results", async () => {
    let analysis: Record<string, unknown> | null = null;
    let submittedBody: Record<string, unknown> | null = null;
    let submittedIdempotencyKey: string | null = null;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/ai/capabilities")) {
        return response({
          enabled: true,
          available: true,
          status: "available",
          max_files_per_analysis: 1,
          capabilities: ["file_intelligence", "project_intelligence", "reconstruction_plan"],
        });
      }
      if (url.endsWith("/ai/projects/project-1/ai-analyses") && init?.method === "POST") {
        submittedBody = JSON.parse(String(init.body)) as Record<string, unknown>;
        submittedIdempotencyKey = new Headers(init.headers).get("Idempotency-Key");
        analysis = {
          id: "analysis-1",
          project_id: "project-1",
          operation_id: "operation-1",
          analysis_type: "project_intelligence",
          status: "completed",
          attempt_count: 1,
          last_error_code: null,
          last_error: null,
          sources: [{ file_id: "file-1", filename: "package.json", sha256: "a".repeat(64), ordinal: 0 }],
          provider: "gemini",
          model: "gemini-3.8-flash",
          result: {
            analysis_type: "project_intelligence",
            summary: "A JavaScript project manifest was selected.",
            findings: [{
              title: "Dependency manifest",
              details: "The selected file is a dependency manifest.",
              classification: "observed_fact",
              confidence: 0.96,
              evidence: [{ source_file_id: "file-1", label: "Selected source metadata" }],
            }],
            recommendations: [{
              title: "Verify the runtime",
              details: "Check the package scripts and runtime version before rebuilding.",
              confidence: 0.75,
              evidence: [{ source_file_id: "file-1", label: "Selected source metadata" }],
            }],
            limitations: ["Only the selected source was analyzed."],
          },
          usage: { input_tokens: 300, output_tokens: 100 },
          created_at: "2026-01-02T03:04:05Z",
          completed_at: "2026-01-02T03:05:05Z",
        };
        return response(analysis, 202);
      }
      if (url.endsWith("/ai/projects/project-1/ai-analyses")) {
        return response({ items: analysis ? [analysis] : [], limit: 20 });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));
    setAccessToken("test-access-token");

    renderPanel([file, secondFile]);
    fireEvent.click(await screen.findByLabelText("package.json"));
    expect(screen.getByLabelText("README.md")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Request analysis" }));

    expect(await screen.findByText("A JavaScript project manifest was selected.")).toBeVisible();
    expect(screen.getByText("observed fact · 96% confidence")).toBeVisible();
    expect(screen.getAllByText(/Evidence: package.json — Selected source metadata/)).toHaveLength(2);
    expect(screen.getByText("Verify the runtime")).toBeVisible();
    expect(screen.getByText(/Only the selected source was analyzed/)).toBeVisible();
    await waitFor(() => {
      expect(submittedBody).toEqual({
        analysis_type: "project_intelligence",
        source_file_ids: ["file-1"],
      });
      expect(submittedIdempotencyKey).toBeTruthy();
    });
  });

  it("shows permission-denied state when capabilities are not authorized", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response({
      error: {
        code: "forbidden",
        message: "Permission denied.",
        request_id: "request-1",
        details: [],
      },
    }, 403)));

    renderPanel();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "You do not have permission to view AI analyses for this project.",
    );
  });
});