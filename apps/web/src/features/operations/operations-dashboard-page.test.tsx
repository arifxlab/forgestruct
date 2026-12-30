import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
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
    project_id: null,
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
      <MemoryRouter>
        <OperationsDashboardPage />
      </MemoryRouter>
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
    fireEvent.change(screen.getByLabelText("Filter by type"), { target: { value: "project_inventory" } });
    await waitFor(() => expect(requests.some((request) => request.includes("operation_type=project_inventory"))).toBe(true));
    fireEvent.change(screen.getByLabelText("Filter by type"), { target: { value: "ai_analysis" } });
    await waitFor(() => expect(requests.some((request) => request.includes("operation_type=ai_analysis"))).toBe(true));

    fireEvent.click(await screen.findByRole("button", { name: "View" }));
    expect(await screen.findByText("Failure code: EXTRACTION_FAILED")).toBeVisible();
    expect(screen.queryByText("The document could not be processed.")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^Reason/), { target: { value: "Parser fixed" } });
    fireEvent.click(screen.getByRole("button", { name: "Retry failed operation" }));
    expect(await screen.findByText("The backend accepted the retry schedule.")).toBeVisible();
    expect(vi.mocked(window.confirm)).toHaveBeenCalledOnce();
    expect(requests.some((request) => request.includes("POST /api/platform/processing-operations/operation-1/retry"))).toBe(true);
  });

  it("opens project-owned failure details through the operator endpoint and hides unsupported file actions", async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "operator-1", email: "operator@example.test", created_at: "2026-01-01T00:00:00Z", is_platform_operator: true },
      isLoading: false,
      signIn: vi.fn(),
      signOut: vi.fn(),
    });
    const projectOperation = {
      ...operation,
      id: "project-operation-1",
      file_asset_id: null,
      operation_type: "project_purge",
      last_error_code: "PROJECT_PURGE_FAILED",
    };
    const projectDashboard = {
      ...dashboard,
      recent_failures: [{
        ...dashboard.recent_failures[0],
        id: projectOperation.id,
        file_asset_id: null,
        project_id: projectOperation.project_id,
        operation_type: projectOperation.operation_type,
        last_error_code: projectOperation.last_error_code,
      }],
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/dashboard")) return response(projectDashboard);
      if (url.endsWith(`/${projectOperation.id}`)) return response(projectOperation);
      if (url.includes("/platform/processing-operations?")) {
        return response({ items: [], total: 0, limit: 50, offset: 0 });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    renderDashboard();

    fireEvent.click(await screen.findByRole("button", { name: `View operation ${projectOperation.id}` }));
    expect(await screen.findByText("Project-owned operation")).toBeVisible();
    expect(screen.getByText(/file activity and file retry\/recovery controls are not available/i)).toBeVisible();
    expect(screen.getByRole("link", { name: "Open project" })).toHaveAttribute(
      "href",
      `/workspaces/${projectOperation.workspace_id}/projects/${projectOperation.project_id}`,
    );
    expect(screen.queryByRole("link", { name: "View file activity" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry failed operation" })).not.toBeInTheDocument();
  });

  it("does not make a recent failure actionable when it has no supported detail owner", async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "operator-1", email: "operator@example.test", created_at: "2026-01-01T00:00:00Z", is_platform_operator: true },
      isLoading: false,
      signIn: vi.fn(),
      signOut: vi.fn(),
    });
    const unavailableDashboard = {
      ...dashboard,
      recent_failures: [{
        ...dashboard.recent_failures[0],
        id: "orphan-operation",
        file_asset_id: null,
        project_id: null,
      }],
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/dashboard")) return response(unavailableDashboard);
      if (url.includes("/platform/processing-operations?")) {
        return response({ items: [], total: 0, limit: 50, offset: 0 });
      }
      return response({ detail: "Not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderDashboard();

    expect(await screen.findByText(/details unavailable/i)).toBeVisible();
    expect(screen.queryByRole("button", { name: "View operation orphan-operation" })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith("/orphan-operation"))).toBe(false);
  });

  it("includes and renders an unknown future operation type safely", async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "operator-1", email: "operator@example.test", created_at: "2026-01-01T00:00:00Z", is_platform_operator: true },
      isLoading: false,
      signIn: vi.fn(),
      signOut: vi.fn(),
    });
    const futureOperation = { ...operation, operation_type: "future_processing_type" };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/dashboard")) return response({ ...dashboard, recent_failures: [] });
      if (url.includes("/platform/processing-operations?")) {
        return response({ items: [futureOperation], total: 1, limit: 50, offset: 0 });
      }
      if (url.endsWith(`/${futureOperation.id}`)) return response(futureOperation);
      throw new Error(`Unexpected request: ${url}`);
    }));

    renderDashboard();

    expect(await screen.findAllByText("future processing type")).toHaveLength(2);
    expect(screen.getByRole("option", { name: "future processing type" })).toBeVisible();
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

  it("offers a retry when full storage used up the attempts, and shows why the backend refuses it", async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "operator-1", email: "operator@example.test", created_at: "2026-01-01T00:00:00Z", is_platform_operator: true },
      isLoading: false,
      signIn: vi.fn(),
      signOut: vi.fn(),
    });
    const exhausted = {
      ...operation,
      status: "needs_attention" as const,
      attempt_count: 8,
      last_error_code: "STORAGE_CAPACITY_UNAVAILABLE",
    };
    vi.stubGlobal("confirm", vi.fn(() => true));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/dashboard")) return response(dashboard);
      if (url.endsWith("/retry")) {
        return new Response(
          JSON.stringify({ error: { code: "conflict", message: "The storage volume still has too little free space." } }),
          { status: 409, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith(`/${exhausted.id}`)) return response(exhausted);
      if (url.includes("/platform/processing-operations?")) {
        return response({ items: [exhausted], total: 1, limit: 50, offset: 0 });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    renderDashboard();

    fireEvent.click(await screen.findByRole("button", { name: "View" }));
    expect(await screen.findByText(/Free up space first/)).toBeVisible();
    expect(screen.queryByText(/Retry is not available for this state/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^Reason/), { target: { value: "Volume extended" } });
    fireEvent.click(screen.getByRole("button", { name: "Retry failed operation" }));
    expect(await screen.findByText(/still has too little free space/)).toBeVisible();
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
    fireEvent.change(await screen.findByLabelText(/^Reason/), { target: { value: "Worker host was replaced" } });
    fireEvent.click(screen.getByRole("button", { name: "Recover expired operation" }));
    expect(await screen.findByText("The request could not be completed.")).toBeVisible();
    expect(vi.mocked(window.confirm)).toHaveBeenCalledOnce();
    expect(requests.some((request) => request.includes("POST /api/platform/processing-operations/operation-1/recover"))).toBe(true);
  });

  it("sends the operator's reason and shows the recorded history", async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: "operator-1", email: "operator@example.test", created_at: "2026-01-01T00:00:00Z", is_platform_operator: true },
      isLoading: false,
      signIn: vi.fn(),
      signOut: vi.fn(),
    });
    const bodies: unknown[] = [];
    vi.stubGlobal("confirm", vi.fn(() => true));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/dashboard")) return response(dashboard);
      if (url.endsWith("/retry")) {
        bodies.push(JSON.parse(String(init?.body)));
        return response({
          operation_id: operation.id,
          outcome: "retry_scheduled",
          status: "retry_wait",
          next_attempt_at: "2026-01-01T00:01:00Z",
          lease_generation: 3,
        });
      }
      if (url.includes(`/events?operation_id=${operation.id}`)) {
        const event = {
          operation_id: operation.id,
          operation_type: operation.operation_type,
          project_id: operation.project_id,
          file_asset_id: operation.file_asset_id,
          previous_status: "processing",
          previous_lease_generation: 1,
          new_lease_generation: 2,
          previous_lease_owner: "worker-1",
          attempt_count: 1,
          error_code: null,
          created_at: "2026-01-01T00:00:05Z",
        };
        return response({
          items: [
            { ...event, id: "event-2", actor_type: "operator", actor_user_id: "operator-7", action: "recovery_requested", new_status: "retry_wait", reason: "Worker host was replaced" },
            { ...event, id: "event-1", actor_type: "system", actor_user_id: null, action: "lease_reclaimed", new_status: "processing", reason: "The lease expired before its worker finished." },
          ],
          total: 2,
          limit: 25,
          offset: 0,
        });
      }
      if (url.endsWith(`/${operation.id}`)) return response(operation);
      if (url.includes("/platform/processing-operations?")) {
        return response({ items: [operation], total: 1, limit: 50, offset: 0 });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    renderDashboard();
    fireEvent.click(await screen.findByRole("button", { name: "View" }));
    expect(await screen.findByText("Worker host was replaced")).toBeVisible();
    expect(screen.getByText(/User operator-7/)).toBeVisible();
    expect(screen.getByText(/ForgeStruct \(automatic\)/)).toBeVisible();

    const reason = screen.getByLabelText("Reason (required, kept in the history)");
    const retry = screen.getByRole("button", { name: "Retry failed operation" });
    expect(reason).toBeRequired();
    expect(reason).toHaveAttribute("maxlength", "500");
    expect(retry).toBeDisabled();
    fireEvent.change(reason, { target: { value: "   " } });
    expect(retry).toBeDisabled();
    fireEvent.change(reason, { target: { value: "Parser fixed" } });
    fireEvent.click(screen.getByRole("button", { name: "Retry failed operation" }));
    expect(await screen.findByText("The backend accepted the retry schedule.")).toBeVisible();
    expect(bodies).toEqual([{ reason: "Parser fixed" }]);
    expect(reason).toHaveValue("");
  });
});
