import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";

import { catalogApi, type ProjectSummary } from "@/api/catalog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { Icon } from "@/components/ui/icon";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";

interface RecentProject {
  project: Pick<ProjectSummary, "id" | "name" | "status">;
  workspaceId: string;
  workspaceName: string;
  workspaceRole: string;
}

interface OverviewData {
  projects: RecentProject[];
  workspaceCount: number;
  failedWorkspaceCount: number;
  canCreateProject: boolean;
}

const presentationPreview: OverviewData = {
  projects: [
    {
      project: { id: "preview-project-1", name: "Engine reconstruction", status: "active" },
      workspaceId: "preview-workspace",
      workspaceName: "Platform engineering · local preview",
      workspaceRole: "owner",
    },
    {
      project: { id: "preview-project-2", name: "Source inventory", status: "active" },
      workspaceId: "preview-workspace",
      workspaceName: "Platform engineering · local preview",
      workspaceRole: "owner",
    },
    {
      project: { id: "preview-project-3", name: "Legacy service archive", status: "archived" },
      workspaceId: "preview-workspace",
      workspaceName: "Platform engineering · local preview",
      workspaceRole: "owner",
    },
  ],
  workspaceCount: 1,
  failedWorkspaceCount: 0,
  canCreateProject: true,
};

async function loadOverview(): Promise<OverviewData> {
  const { items: workspaces } = await catalogApi.workspaces();
  const results = await Promise.all(workspaces.map(async (workspace) => {
    try {
      const { items: projects } = await catalogApi.projects(workspace.id);
      return {
        workspace,
        projects,
        failed: false,
      };
    } catch {
      return {
        workspace,
        projects: [],
        failed: true,
      };
    }
  }));

  return {
    projects: results.flatMap(({ workspace, projects }) => projects.map((project) => ({
      project: { id: project.id, name: project.name, status: project.status },
      workspaceId: workspace.id,
      workspaceName: workspace.name,
      workspaceRole: workspace.role,
    }))),
    workspaceCount: workspaces.length,
    failedWorkspaceCount: results.filter((result) => result.failed).length,
    canCreateProject: workspaces.some((workspace) => workspace.role === "owner" || workspace.role === "admin"),
  };
}

export function OverviewDashboardPage({ presentationMode = false }: { presentationMode?: boolean }) {
  const navigate = useNavigate();
  const overview = useQuery({
    queryKey: ["overview-projects", presentationMode ? "presentation" : "live"],
    queryFn: presentationMode ? async () => presentationPreview : loadOverview,
  });
  const projects = overview.data?.projects ?? [];
  const uploadProject = projects.find(({ project, workspaceRole }) => (
    project.status === "active" && workspaceRole !== "viewer"
  ));
  const recentProjects = projects.slice(0, 5);

  return (
    <div className="space-y-7">
      <section className="flex flex-col gap-5 sm:flex-row sm:items-end sm:justify-between">
        <div className="max-w-2xl">
          <p className="text-sm font-medium text-accent-foreground">File intelligence workspace</p>
          <h2 className="mt-2 text-2xl font-semibold tracking-tight sm:text-3xl">Welcome to ForgeStruct</h2>
          <p className="mt-2 max-w-xl text-sm leading-6 text-muted-foreground sm:text-base">
            Explore projects and continue working with your files.
          </p>
        </div>
        {overview.data && (
          <div className="flex flex-wrap gap-2">
            {uploadProject && (
              <Button onClick={() => navigate(`/workspaces/${uploadProject.workspaceId}/projects/${uploadProject.project.id}/files`)} type="button">
                <Icon className="h-4 w-4" name="upload" />
                Upload files
              </Button>
            )}
            {overview.data.canCreateProject ? (
              <Button onClick={() => navigate("/projects")} type="button" variant="outline">
                <Icon className="h-4 w-4" name="plus" />
                Create project
              </Button>
            ) : (
              <Button onClick={() => navigate("/projects")} type="button" variant={uploadProject ? "ghost" : "default"}>
                Browse projects
                <Icon className="h-4 w-4" name="arrow" />
              </Button>
            )}
          </div>
        )}
      </section>

      {presentationMode && (
        <p className="rounded-md border border-border bg-muted px-4 py-3 text-sm text-muted-foreground" role="note">
          Local presentation data · This development preview is not connected to ForgeStruct services.
        </p>
      )}

      <section aria-labelledby="recent-projects-title">
        <Card className="overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-4 sm:px-6">
            <div>
              <h2 className="text-base font-semibold" id="recent-projects-title">Recent projects</h2>
              <p className="mt-1 text-sm text-muted-foreground">Projects available in your workspaces.</p>
            </div>
            <Button className="px-2" onClick={() => navigate("/projects")} type="button" variant="ghost">
              All projects
              <Icon className="h-4 w-4" name="arrow" />
            </Button>
          </div>

          <div className="p-4 sm:p-5">
            {overview.isPending && <LoadingState label="Loading your projects…" />}
            {overview.isError && <ErrorState error={overview.error} onRetry={() => void overview.refetch()} />}
            {overview.data && overview.data.failedWorkspaceCount > 0 && (
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3" role="alert">
                <p className="text-sm text-destructive">Some workspace projects could not be loaded.</p>
                <Button onClick={() => void overview.refetch()} type="button" variant="outline">Retry</Button>
              </div>
            )}
            {overview.data && recentProjects.length > 0 && (
              <div className="overflow-hidden rounded-md border border-border">
                <Table aria-label="Recent projects">
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-[36%]">Project</TableHead>
                      <TableHead className="w-[39%]">Workspace</TableHead>
                      <TableHead className="w-[25%] text-right">Status</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {recentProjects.map(({ project, workspaceId, workspaceName }) => (
                      <TableRow key={project.id}>
                        <TableCell className="max-w-0">
                          <Link
                            aria-label={project.name}
                            className="block truncate font-medium text-foreground underline-offset-4 hover:underline focus-visible:rounded-sm"
                            title={project.name}
                            to={`/workspaces/${workspaceId}/projects/${project.id}/files`}
                          >
                            {project.name}
                          </Link>
                        </TableCell>
                        <TableCell aria-label={workspaceName} className="max-w-0 truncate text-muted-foreground" title={workspaceName}>
                          {workspaceName}
                        </TableCell>
                        <TableCell className="text-right">
                          <Badge
                            aria-label={project.status === "archived" ? "Archived, read only" : undefined}
                            variant={project.status === "active" ? "success" : project.status === "archived" ? "outline" : "warning"}
                          >
                            {project.status === "active" ? "Active" : project.status === "archived" ? "Archived" : project.status === "deleting" ? "Deletion pending" : "Deleted"}
                          </Badge>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
            {overview.data && overview.data.workspaceCount === 0 && (
              <EmptyState>You do not belong to any workspaces yet.</EmptyState>
            )}
            {overview.data && overview.data.workspaceCount > 0 && recentProjects.length === 0 && overview.data.failedWorkspaceCount === 0 && (
              <EmptyState>No projects are available in your workspaces yet. Browse projects to get started.</EmptyState>
            )}
            {overview.data && overview.data.workspaceCount > 0 && recentProjects.length === 0 && overview.data.failedWorkspaceCount > 0 && (
              <p className="py-6 text-center text-sm text-muted-foreground" role="status">
                Project details are temporarily unavailable. Retry to check again.
              </p>
            )}
          </div>
        </Card>
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="p-5 sm:p-6">
          <h2 className="text-base font-semibold">Recent activity</h2>
          <p className="mt-3 text-sm leading-6 text-muted-foreground">
            A workspace activity feed is not available here yet. Open a project to inspect file processing details.
          </p>
          <Button className="mt-4 px-2" onClick={() => navigate("/projects")} type="button" variant="ghost">
            Browse projects
            <Icon className="h-4 w-4" name="arrow" />
          </Button>
        </Card>
        <Card className="p-5 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-base font-semibold">System status</h2>
            <Badge variant="outline">Not reported</Badge>
          </div>
          <p className="mt-3 text-sm leading-6 text-muted-foreground">
            Platform health is not reported to this dashboard, so no service status is inferred.
          </p>
        </Card>
      </div>
    </div>
  );
}