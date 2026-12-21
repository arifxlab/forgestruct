import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  catalogApi,
  type ProjectListResponse,
  type WorkspaceListResponse,
} from "@/api/catalog";
import { OverviewDashboardPage } from "@/features/overview/overview-dashboard-page";

vi.mock("@/api/catalog", () => ({
  catalogApi: {
    workspaces: vi.fn(),
    projects: vi.fn(),
  },
}));

function renderDashboard(presentationMode = false) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <OverviewDashboardPage presentationMode={presentationMode} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function workspaces(role = "owner") {
  vi.mocked(catalogApi.workspaces).mockResolvedValue({
    items: [{ id: "workspace-1", name: "Engineering", role }],
  } as unknown as WorkspaceListResponse);
}

describe("overview dashboard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows real projects and only offers supported actions for an editor", async () => {
    workspaces("editor");
    vi.mocked(catalogApi.projects).mockResolvedValue({
      items: [
        { id: "project-active", name: "Source analysis", status: "active" },
        { id: "project-archived", name: "Archived source", status: "archived" },
      ],
    } as unknown as ProjectListResponse);

    renderDashboard();

    expect(await screen.findByRole("link", { name: "Source analysis" }))
      .toHaveAttribute("href", "/workspaces/workspace-1/projects/project-active/files");
    expect(screen.getByLabelText("Archived, read only")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upload files" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create project" })).not.toBeInTheDocument();
    expect(screen.getByText(/activity feed is not available here yet/i)).toBeInTheDocument();
    expect(screen.getByText("Not reported")).toBeInTheDocument();
  });

  it("shows an empty state without fabricating projects", async () => {
    vi.mocked(catalogApi.workspaces).mockResolvedValue({ items: [] } as unknown as WorkspaceListResponse);

    renderDashboard();

    expect(await screen.findByText("You do not belong to any workspaces yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload files" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Browse projects" })).toHaveLength(2);
  });

  it("marks development presentation fixtures as local and does not request live data", async () => {
    renderDashboard(true);

    const projectLink = await screen.findByRole("link", { name: "Engine reconstruction" });
    expect(projectLink).toHaveAttribute("aria-label", "Engine reconstruction");
    expect(projectLink).toHaveAttribute("title", "Engine reconstruction");
    const workspaceCells = screen.getAllByRole("cell", { name: "Platform engineering · local preview" });
    expect(workspaceCells).toHaveLength(3);
    workspaceCells.forEach((workspaceCell) => {
      expect(workspaceCell).toHaveAttribute("aria-label", "Platform engineering · local preview");
      expect(workspaceCell).toHaveAttribute("title", "Platform engineering · local preview");
    });
    expect(screen.getByRole("note")).toHaveTextContent("Local presentation data");
    expect(catalogApi.workspaces).not.toHaveBeenCalled();
    expect(catalogApi.projects).not.toHaveBeenCalled();
  });

  it("shows loading and retryable error states for workspace project requests", async () => {
    workspaces("viewer");
    let rejectProjects: (error: Error) => void = () => undefined;
    vi.mocked(catalogApi.projects).mockImplementation(() => new Promise((_resolve, reject) => {
      rejectProjects = reject;
    }));

    renderDashboard();
    expect(screen.getByRole("status")).toHaveTextContent("Loading your projects");

    await waitFor(() => expect(catalogApi.projects).toHaveBeenCalledOnce());
    await act(async () => rejectProjects(new Error("request failed")));
    await waitFor(() => expect(screen.getByText(/project details are temporarily unavailable/i)).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });
});