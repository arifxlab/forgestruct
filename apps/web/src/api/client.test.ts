import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  apiGet,
  apiUpload,
  getAccessToken,
  registerUnauthorizedHandler,
  setAccessToken,
} from "@/api/client";
import { FakeXMLHttpRequest } from "@/test/fake-xhr";

afterEach(() => {
  setAccessToken(null);
  registerUnauthorizedHandler(null);
  vi.unstubAllGlobals();
});

describe("API client", () => {
  it("attaches the in-memory bearer token without persisting it", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    setAccessToken("ephemeral-token");

    await apiGet<{ ok: boolean }>("/auth/me");

    const request = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(request[0]).toBe("/api/auth/me");
    expect(new Headers(request[1].headers).get("Authorization")).toBe("Bearer ephemeral-token");
    expect(getAccessToken()).toBe("ephemeral-token");
    expect(localStorage.getItem("access_token")).toBeNull();
    expect(sessionStorage.getItem("access_token")).toBeNull();
  });

  it("maps the standard error envelope and request id", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            error: {
              code: "rate_limit_exceeded",
              message: "Too many requests.",
              request_id: "req-123",
              details: [{ field: "email", message: "Try again later." }],
            },
          }),
          { status: 429, headers: { "Retry-After": "12" } },
        ),
      ),
    );

    await expect(apiGet("/auth/me")).rejects.toMatchObject({
      status: 429,
      code: "rate_limit_exceeded",
      message: "Too many requests.",
      requestId: "req-123",
      retryAfterSeconds: 12,
    });
  });

  it("clears the token and notifies auth state on unauthorized responses", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 401 })));
    const onUnauthorized = vi.fn();
    setAccessToken("expired-token");
    registerUnauthorizedHandler(onUnauthorized);

    await expect(apiGet("/auth/me")).rejects.toBeInstanceOf(ApiError);

    expect(getAccessToken()).toBeNull();
    expect(onUnauthorized).toHaveBeenCalledOnce();
  });

  it("does not clear a reauthenticated token when an older request returns 401", async () => {
    let resolveResponse!: (response: Response) => void;
    const fetchMock = vi.fn().mockReturnValue(
      new Promise<Response>((resolve) => {
        resolveResponse = resolve;
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const onUnauthorized = vi.fn();
    setAccessToken("same-token");
    registerUnauthorizedHandler(onUnauthorized);

    const oldRequest = apiGet("/workspaces");
    setAccessToken("same-token");
    resolveResponse(new Response(null, { status: 401 }));

    await expect(oldRequest).rejects.toBeInstanceOf(ApiError);
    expect(getAccessToken()).toBe("same-token");
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it("sends an idempotency header and reports upload progress", async () => {
    FakeXMLHttpRequest.instances = [];
    vi.stubGlobal("XMLHttpRequest", FakeXMLHttpRequest);
    const progress = vi.fn();
    const formData = new FormData();
    formData.append("upload", new File(["content"], "report.pdf"));
    const result = apiUpload<{ id: string }>(
      "/projects/project-1/files",
      formData,
      { "Idempotency-Key": "logical-upload-key" },
      progress,
    );
    const request = FakeXMLHttpRequest.instances[0];

    expect(request.method).toBe("POST");
    expect(request.url).toBe("/api/projects/project-1/files");
    expect(request.headers.get("idempotency-key")).toBe("logical-upload-key");
    expect(request.withCredentials).toBe(false);
    expect(progress).toHaveBeenCalledWith({ loaded: 50, total: 100 });
    request.respond(202, { id: "registration-1" });
    await expect(result).resolves.toEqual({ id: "registration-1" });
  });
});