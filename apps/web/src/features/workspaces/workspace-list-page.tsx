import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { catalogApi } from "@/api/catalog";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { loadProjectScopes } from "@/features/projects/project-scope-picker";

export function WorkspaceListPage() {
  const [search, setSearch] = useState("");
  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: catalogApi.workspaces,
  });
  const projects = useQuery({
    queryKey: ["project-scopes"],
    queryFn: () => loadProjectScopes(workspaces.data?.items ?? []),
    enabled: workspaces.isSuccess,
  });
  const filteredProjects = (projects.data ?? []).filter(({ project, workspaceName }) =>
    `${project.name} ${project.description ?? ""} ${workspaceName}`
      .toLocaleLowerCase()
      .includes(search.trim().toLocaleLowerCase()),
  );

  return (
    <section className="space-y-5">
      <div>
        <h2 className="text-xl font-semibold tracking-tight">Projects</h2>
        <p className="mt-1 text-sm text-muted-foreground">Browse projects across your authorized workspaces.</p>
      </div>
      {projects.data && projects.data.length > 0 && (
        <div className="max-w-md space-y-2">
          <label className="text-sm font-medium" htmlFor="all-project-search">Search projects</label>
          <Input
            autoComplete="off"
            id="all-project-search"
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Project or workspace name"
            type="search"
            value={search}
          />
        </div>
      )}
      {projects.isPending && <LoadingState label="Loading projects…" />}
      {projects.isError && <ErrorState error={projects.error} onRetry={() => void projects.refetch()} />}
      {projects.data?.length === 0 && workspaces.data && workspaces.data.items.length > 0 && (
        <EmptyState>No projects are available in your workspaces yet.</EmptyState>
      )}
      {projects.data && projects.data.length > 0 && filteredProjects.length === 0 && (
        <EmptyState>No projects match this search.</EmptyState>
      )}
      {filteredProjects.length > 0 && (
        <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {filteredProjects.map(({ project, workspaceId, workspaceName }) => (
            <li className="min-w-0 rounded-lg border border-border bg-card p-5 shadow-panel" key={project.id}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <Link className="break-words font-semibold text-foreground underline-offset-4 hover:underline" to={`/workspaces/${workspaceId}/projects/${project.id}`}>
                  {project.name}
                </Link>
                <Badge variant={project.status === "active" ? "success" : "outline"}>{project.status.replaceAll("_", " ")}</Badge>
              </div>
              <p className="mt-2 text-sm text-muted-foreground">{workspaceName}</p>
              {project.description && <p className="mt-2 break-words text-sm text-muted-foreground">{project.description}</p>}
              <div className="mt-4 flex flex-wrap gap-3 text-sm">
                <Link className="text-primary underline-offset-4 hover:underline" to={`/workspaces/${workspaceId}/projects/${project.id}/files`}>Files</Link>
                <Link className="text-primary underline-offset-4 hover:underline" to={`/workspaces/${workspaceId}/projects/${project.id}/reconstruction`}>Reconstruction</Link>
              </div>
            </li>
          ))}
        </ul>
      )}
      <div>
        <h3 className="font-semibold">Workspaces</h3>
        <p className="mt-1 text-sm text-muted-foreground">Open a workspace to create or filter its projects.</p>
      </div>
      {workspaces.isPending && <LoadingState label="Loading workspaces…" />}
      {workspaces.isError && <ErrorState error={workspaces.error} onRetry={workspaces.refetch} />}
      {workspaces.data?.items.length === 0 && (
        <EmptyState>You do not belong to any workspaces yet.</EmptyState>
      )}
      {workspaces.data && workspaces.data.items.length > 0 && (
        <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {workspaces.data.items.map((workspace) => (
            <li className="rounded-lg border border-border bg-card p-5 shadow-panel" key={workspace.id}>
              <Link
                className="text-base font-semibold text-foreground underline-offset-4 hover:underline"
                to={`/workspaces/${workspace.id}/projects`}
              >
                {workspace.name}
              </Link>
              <p className="mt-2 text-sm capitalize text-muted-foreground">Your role: {workspace.role}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}