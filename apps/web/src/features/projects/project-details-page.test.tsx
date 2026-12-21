import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useParams } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ProjectDetailsPage } from "@/features/projects/project-details-page";

const timestamp = "2026-01-01T00:00:00Z";
const workspace = { id: "workspace-1", name: "Research", role: "owner" };
const project = {
  id: "project-1",
  workspace_id: workspace.id,
  name: "Research project",
  description: "Source inventory",
  status: "active",
  created_at: timestamp,
  updated_at: timestamp,
};

function OperationRoute() {
  const { operationId = "" } = useParams();
  return <p>Operation status: {operationId}</p>;
}

function renderProjectDetails() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/workspaces/${workspace.id}/projects/${project.id}`]}>
        <Routes>
          <Route path="/workspaces/:workspaceId/projects/:projectId" element={<ProjectDetailsPage />} />
          <Route path="/jobs/:operationId" element={<OperationRoute />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("project details", () => {
  it("requires a manager confirmation and tracks the accepted asynchronous purge", async () => {
    const requests: Array<{ url: string; init?: RequestInit }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      requests.push({ url, init });
      if (url === "/api/workspaces") return new Response(JSON.stringify({ items: [workspace] }));
      if (url === `/api/workspaces/${workspace.id}/projects`) {
        return new Response(JSON.stringify({ items: [project] }));
      }
      if (url === `/api/projects/${project.id}` && init?.method === "DELETE") {
        return new Response(JSON.stringify({
          id: "purge-operation-1",
          operation_type: "project_purge",
          status: "pending",
          attempt_count: 0,
          last_error_code: null,
          created_at: timestamp,
          updated_at: timestamp,
        }), { status: 202 });
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderProjectDetails();

    fireEvent.click(await screen.findByRole("button", { name: "Delete project" }));

    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining("Delete “Research project”?"));
    expect(await screen.findByText("Operation status: purge-operation-1")).toBeVisible();
    await waitFor(() => expect(requests.some(({ url, init }) =>
      url === `/api/projects/${project.id}` && init?.method === "DELETE",
    )).toBe(true));
  });

  it("does not offer project deletion to a workspace member", async () => {
    const memberWorkspace = { ...workspace, role: "member" };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/workspaces") return new Response(JSON.stringify({ items: [memberWorkspace] }));
      if (url === `/api/workspaces/${workspace.id}/projects`) {
        return new Response(JSON.stringify({ items: [project] }));
      }
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderProjectDetails();

    expect(await screen.findByText(/deletion is available only to workspace owners and admins/i)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Delete project" })).not.toBeInTheDocument();
  });
});