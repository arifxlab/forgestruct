import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { catalogApi, type ProjectSummary, type WorkspaceListResponse } from "@/api/catalog";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";

export interface ProjectScope {
  project: ProjectSummary;
  workspaceId: string;
  workspaceName: string;
  workspaceRole: string;
}

export async function loadProjectScopes(
  authorizedWorkspaces?: WorkspaceListResponse["items"],
): Promise<ProjectScope[]> {
  const workspaces = authorizedWorkspaces ?? (await catalogApi.workspaces()).items;
  const projectLists = await Promise.all(
    workspaces.map(async (workspace) => ({
      workspace,
      projects: (await catalogApi.projects(workspace.id)).items,
    })),
  );

  return projectLists.flatMap(({ workspace, projects }) =>
    projects.map((project) => ({
      project,
      workspaceId: workspace.id,
      workspaceName: workspace.name,
      workspaceRole: workspace.role,
    })),
  );
}

export function ProjectScopePicker({
  section,
}: {
  section: "files" | "reconstruction";
}) {
  const [search, setSearch] = useState("");
  const projects = useQuery({
    queryKey: ["project-scopes"],
    queryFn: () => loadProjectScopes(),
  });
  const filteredProjects = (projects.data ?? []).filter(({ project, workspaceName }) =>
    `${project.name} ${project.description ?? ""} ${workspaceName}`
      .toLocaleLowerCase()
      .includes(search.trim().toLocaleLowerCase()),
  );
  const sectionName = section === "files" ? "Files" : "Reconstruction";

  return (
    <section className="space-y-5">
      <div>
        <h2 className="text-xl font-semibold tracking-tight">Choose a project</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          {section === "files"
            ? "Files are organized within their authorized project."
            : "Reconstruction sessions and source files are scoped to a project."}
        </p>
      </div>
      {projects.data && projects.data.length > 0 && (
        <div className="max-w-md space-y-2">
          <label className="text-sm font-medium" htmlFor={`${section}-project-search`}>Search projects</label>
          <Input
            autoComplete="off"
            id={`${section}-project-search`}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Project or workspace name"
            type="search"
            value={search}
          />
        </div>
      )}
      {projects.isPending && <LoadingState label="Loading your projects…" />}
      {projects.isError && <ErrorState error={projects.error} onRetry={() => void projects.refetch()} />}
      {projects.data?.length === 0 && <EmptyState>You do not have access to any projects yet.</EmptyState>}
      {projects.data && projects.data.length > 0 && filteredProjects.length === 0 && (
        <EmptyState>No projects match this search.</EmptyState>
      )}
      {filteredProjects.length > 0 && (
        <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {filteredProjects.map(({ project, workspaceId, workspaceName, workspaceRole }) => (
            <li className="min-w-0 rounded-lg border border-border bg-card p-5 shadow-panel" key={project.id}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <Link
                  className="break-words font-semibold text-foreground underline-offset-4 hover:underline focus-visible:ring-2 focus-visible:ring-ring"
                  to={`/workspaces/${workspaceId}/projects/${project.id}/${section}`}
                >
                  {project.name}
                </Link>
                <Badge variant={project.status === "active" ? "success" : "outline"}>
                  {project.status === "active" ? "Active" : project.status.replaceAll("_", " ")}
                </Badge>
              </div>
              <p className="mt-2 break-words text-sm text-muted-foreground">{workspaceName}</p>
              <p className="mt-1 text-xs capitalize text-muted-foreground">Your role: {workspaceRole}</p>
              {project.description && (
                <p className="mt-3 break-words text-sm text-muted-foreground">{project.description}</p>
              )}
              <Link
                className="mt-4 inline-flex min-h-10 items-center text-sm font-medium text-primary underline-offset-4 hover:underline focus-visible:ring-2 focus-visible:ring-ring"
                to={`/workspaces/${workspaceId}/projects/${project.id}/${section}`}
              >
                Open {sectionName.toLocaleLowerCase()}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}