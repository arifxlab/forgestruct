import { afterEach, describe, expect, it, vi } from "vitest";

import { apiRequest } from "@/api/client";
import { modernizationApi, reconstructionApi } from "@/api/reconstruction";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("reconstruction API client", () => {
  it("keeps reconstruction queries and mutations scoped to the encoded project and session", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) =>
      new Response(JSON.stringify({ accepted: true }), { status: 201 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await reconstructionApi.sessions("project/one");
    await reconstructionApi.createJob("project/one", "session/one", {
      strategy: "faithful",
      reconstruction_mode: "analysis_only",
      ai_repair_enabled: false,
      sources: [{ file_asset_id: "file-1", source_path: "src/main.py", role: "source" }],
    });

    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      "/api/projects/project%2Fone/reconstruction-projects",
      "/api/projects/project%2Fone/reconstruction-projects/session%2Fone/jobs",
    ]);
    const request = fetchMock.mock.calls[1]?.[1] as RequestInit;
    expect(JSON.parse(String(request.body))).toEqual({
      strategy: "faithful",
      reconstruction_mode: "analysis_only",
      ai_repair_enabled: false,
      sources: [{ file_asset_id: "file-1", source_path: "src/main.py", role: "source" }],
    });
  });

  it("uses the project modernization endpoints and downloads archive content through the shared client", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") return new Response(JSON.stringify({ accepted: true }), { status: 202 });
      if (String(input).endsWith("/archive")) {
        return new Response(new Blob(["archive"]), {
          status: 200,
          headers: { "Content-Disposition": 'attachment; filename="revision.zip"' },
        });
      }
      return new Response(JSON.stringify({ accepted: true }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    await modernizationApi.start("project-1", {
      reconstruction_job_id: "job-1",
      input_revision_id: "revision-1",
      acknowledge_partial_baseline: true,
      acknowledged_limitation_codes: ["unsupported_input"],
    });
    await modernizationApi.cancel("project-1", "run-1");
    const archive = await reconstructionApi.downloadRevision("project-1", "session-1", "job-1", "revision-1");

    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      "/api/projects/project-1/modernization-runs",
      "/api/projects/project-1/modernization-runs/run-1/cancel",
      "/api/projects/project-1/reconstruction-projects/session-1/jobs/job-1/generated-revisions/revision-1/archive",
    ]);
    expect(new Headers(fetchMock.mock.calls[2]?.[1]?.headers).get("Accept")).toBe("application/zip");
    expect(archive.filename).toBe("revision.zip");
    expect(archive.blob.size).toBeGreaterThan(0);
  });

  it("routes operation lookups through the existing API client", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: "job-1" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await apiRequest("/projects/project-1/reconstruction-projects/session-1/jobs/job-1/analysis");

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/projects/project-1/reconstruction-projects/session-1/jobs/job-1/analysis",
      expect.objectContaining({ credentials: "omit" }),
    );
  });
});