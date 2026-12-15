import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { useAuth } from "@/auth/auth-context";
import { OperationsDashboardPage } from "@/features/operations/operations-dashboard-page";

vi.mock("@/auth/auth-context", () => ({ useAuth: vi.fn() }));

const operation = {
  id: "operation-1",
  file_asset_id: "asset-1",
  project_id: "project-1",
  workspace_id: "workspace-1",
  operation_type: "pdf_extraction",
  status: "failed",
  attempt_count: 1,
  lease_generation: 2,
  lease_expires_at: null,
  next_attempt_at: null,
  last_attempt_started_at: "2026-01-01T00:00:00Z",
  last_attempt_finished_at: "2026-01-01T00:00:10Z",
  last_error_code: "EXTRACTION_FAILED",
  last_error: "The document could not be processed.",
  recovery_count: 0,
  last_recovered_at: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:10Z",
};

const dashboard = {
  counts: {
    pending: 0,
    processing: 0,
    retry_wait: 0,
    completed: 3,
    failed: 1,
    needs_attention: 0,
    cancelled: 0,
  },
  pending_count: 0,
  processing_count: 0,
  oldest_pending_age_seconds: null,
  expired_lease_count: 0,
  due_retry_count: 0,
  oldest_due_retry_age_seconds: null,
  workers: {
    active_worker_count: 0,
    stale_worker_count: 0,
    state_counts: { starting: 0, ready: 0, stopping: 0, stopped: 0 },
    by_type: {
      processing: { active_worker_count: 0, stale_worker_count: 0, state_counts: { starting: 0, ready: 0, stopping: 0, stopped: 0 } },
      registration: { active_worker_count: 0, stale_worker_count: 0, state_counts: { starting: 0, ready: 0, stopping: 0, stopped: 0 } },
    },
    workers: [],
  },
  recent_failures: [{
    id: operation.id,
    file_asset_id: operation.file_asset_id,
    operation_type: operation.operation_type,
    status: "failed",
    attempt_count: operation.attempt_count,
    last_error_code: operation.last_error_code,
    last_error: operation.last_error,
    updated_at: operation.updated_at,
  }],
};

function renderDashboard() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <OperationsDashboardPage />
    </QueryClientProvider>,
  );
  return { ...view, queryClient };
}

function response(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), { status });
}

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
  vi.mocked(useAuth).mockReset();
});

describe("worker operations dashboard", () => {
  it("loads health and diagnostics, filters operations, and confirms a retry", async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "operator-1", email: "operator@example.test", created_at: "2026-01-01T00:00:00Z", is_platform_operator: true },
      isLoading: false,
      signIn: vi.fn(),
      signOut: vi.fn(),
    });
    const requests: string[] = [];
    vi.stubGlobal("confirm", vi.fn(() => true));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      requests.push(`${init?.method ?? "GET"} ${url}`);
      if (url.endsWith("/dashboard")) return response(dashboard);
      if (url.includes("/retry")) {
        return response({
          operation_id: operation.id,
          outcome: "retry_scheduled",
          status: "retry_wait",
          next_attempt_at: "2026-01-01T00:01:00Z",
          lease_generation: 3,
        });
      }
      if (url.endsWith(`/${operation.id}`)) return response(operation);
      if (url.includes("/platform/processing-operations?")) {
        return response({ items: [operation], total: 1, limit: 50, offset: 0 });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    renderDashboard();
    expect(await screen.findByText("Pending / retry wait")).toBeVisible();
    expect(screen.getByText("Worker processes")).toBeVisible();
    expect(screen.getByText("0 processing ready · 0 registration ready · 0 stale")).toBeVisible();
    expect(screen.getByText("No worker processes have registered.")).toBeVisible();
    expect(await screen.findByText("EXTRACTION_FAILED")).toBeVisible();
    fireEvent.change(screen.getByLabelText("Filter by status"), { target: { value: "failed" } });
    await waitFor(() => expect(requests.some((request) => request.includes("status=failed"))).toBe(true));

    fireEvent.click(await screen.findByRole("button", { name: "View" }));
    expect(await screen.findByText("The document could not be processed.")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Retry failed operation" }));
    expect(await screen.findByText("Retry scheduled with the configured backoff.")).toBeVisible();
    expect(vi.mocked(window.confirm)).toHaveBeenCalledOnce();
    expect(requests.some((request) => request.includes("POST /api/platform/processing-operations/operation-1/retry"))).toBe(true);
  });

  it("shows permission denied without requesting operator data for a non-operator", () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "user-1", email: "user@example.test", created_at: "2026-01-01T00:00:00Z", is_platform_operator: false },
      isLoading: false,
      signIn: vi.fn(),
      signOut: vi.fn(),
    });
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    renderDashboard();

    expect(screen.getByRole("heading", { name: "Permission denied" })).toBeVisible();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("shows an empty state when no operations match", async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "operator-1", email: "operator@example.test", created_at: "2026-01-01T00:00:00Z", is_platform_operator: true },
      isLoading: false,
      signIn: vi.fn(),
      signOut: vi.fn(),
    });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/dashboard")) return response({ ...dashboard, recent_failures: [] });
      if (url.includes("/platform/processing-operations?")) return response({ items: [], total: 0, limit: 50, offset: 0 });
      return response({ code: "forbidden", message: "Forbidden" }, 403);
    }));

    renderDashboard();

    expect(await screen.findByText("No operations match these filters.")).toBeVisible();
    expect(screen.getByText("No failed or attention-required operations.")).toBeVisible();
  });

  it("requires manual intervention for needs-attention operations", async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "operator-1", email: "operator@example.test", created_at: "2026-01-01T00:00:00Z", is_platform_operator: true },
      isLoading: false,
      signIn: vi.fn(),
      signOut: vi.fn(),
    });
    const attentionOperation = {
      ...operation,
      status: "needs_attention" as const,
      attempt_count: 8,
      last_error_code: "PROCESSING_ATTEMPTS_EXHAUSTED",
    };
    const attentionDashboard = {
      ...dashboard,
      recent_failures: [{
        ...dashboard.recent_failures[0],
        status: "needs_attention" as const,
        last_error_code: attentionOperation.last_error_code,
      }],
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/dashboard")) return response(attentionDashboard);
      if (url.endsWith(`/${attentionOperation.id}`)) return response(attentionOperation);
      if (url.includes("/platform/processing-operations?")) {
        return response({ items: [attentionOperation], total: 1, limit: 50, offset: 0 });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    renderDashboard();

    expect(await screen.findByText("PROCESSING_ATTEMPTS_EXHAUSTED")).toBeVisible();
    fireEvent.click(await screen.findByRole("button", { name: "View" }));
    expect(await screen.findByText(/Manual intervention is required/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Retry failed operation" })).not.toBeInTheDocument();
  });

  it("shows permission denied when the server rejects an operator request", async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "operator-1", email: "operator@example.test", created_at: "2026-01-01T00:00:00Z", is_platform_operator: true },
      isLoading: false,
      signIn: vi.fn(),
      signOut: vi.fn(),
    });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/dashboard")) return response(dashboard);
      if (url.includes("/platform/processing-operations?")) {
        return response({ items: [operation], total: 1, limit: 50, offset: 0 });
      }
      return response({ code: "forbidden", message: "Forbidden" }, 403);
    }));

    renderDashboard();

    fireEvent.click(await screen.findByRole("button", { name: "View" }));
    expect(await screen.findByRole("heading", { name: "Permission denied" })).toBeVisible();
  });

  it("confirms recovery and reports a conflict when the lease is no longer recoverable", async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "operator-1", email: "operator@example.test", created_at: "2026-01-01T00:00:00Z", is_platform_operator: true },
      isLoading: false,
      signIn: vi.fn(),
      signOut: vi.fn(),
    });
    const expiredOperation = {
      ...operation,
      status: "processing",
      lease_expires_at: "2026-01-01T00:00:00Z",
    };
    const requests: string[] = [];
    vi.stubGlobal("confirm", vi.fn(() => true));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      requests.push(`${init?.method ?? "GET"} ${url}`);
      if (url.endsWith("/dashboard")) return response(dashboard);
      if (url.endsWith(`/${operation.id}`)) return response(expiredOperation);
      if (url.includes("/recover")) {
        return response({
          error: {
            code: "conflict",
            message: "The request could not be completed.",
            request_id: "request-1",
            details: [],
          },
        }, 409);
      }
      if (url.includes("/platform/processing-operations?")) {
        return response({ items: [expiredOperation], total: 1, limit: 50, offset: 0 });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    renderDashboard();

    fireEvent.click(await screen.findByRole("button", { name: "View" }));
    fireEvent.click(await screen.findByRole("button", { name: "Recover expired operation" }));
    expect(await screen.findByText("The request could not be completed.")).toBeVisible();
    expect(vi.mocked(window.confirm)).toHaveBeenCalledOnce();
    expect(requests.some((request) => request.includes("POST /api/platform/processing-operations/operation-1/recover"))).toBe(true);
  });
});