import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";

import { catalogApi, type ProjectCreateRequest } from "@/api/catalog";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export function WorkspaceProjectsPage() {
  const { workspaceId = "" } = useParams();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "archived">("all");
  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: catalogApi.workspaces,
  });
  const projects = useQuery({
    queryKey: ["workspace-projects", workspaceId],
    queryFn: () => catalogApi.projects(workspaceId),
    enabled: Boolean(workspaceId),
  });
  const createProject = useMutation({
    mutationFn: (request: ProjectCreateRequest) => catalogApi.createProject(workspaceId, request),
    onSuccess: async () => {
      setName("");
      setDescription("");
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["workspace-projects", workspaceId] }),
        queryClient.invalidateQueries({ queryKey: ["project-scopes"] }),
      ]);
    },
  });
  const workspaceRole = workspaces.data?.items.find((workspace) => workspace.id === workspaceId)?.role;
  const canManageProjects = workspaceRole === "owner" || workspaceRole === "admin";
  const filteredProjects = (projects.data?.items ?? []).filter((project) => {
    const matchesSearch = `${project.name} ${project.description ?? ""}`
      .toLocaleLowerCase()
      .includes(search.trim().toLocaleLowerCase());
    return matchesSearch && (statusFilter === "all" || project.status === statusFilter);
  });

  function submitProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    createProject.mutate({
      name: name.trim(),
      description: description.trim() || null,
    });
  }


  return (
    <section className="space-y-5">
      <Link className="text-sm font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline" to="/projects">
        ← All workspaces
      </Link>
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Projects</h1>
        <p className="mt-1 text-sm text-muted-foreground">Projects available in this workspace.</p>
      </div>
      {canManageProjects && (
        <form
          aria-labelledby="create-project-heading"
          className="space-y-4 rounded-lg border border-border bg-card p-5 shadow-panel"
          onSubmit={submitProject}
        >
          <div>
            <h2 className="font-semibold" id="create-project-heading">Create a project</h2>
            <p className="mt-1 text-sm text-muted-foreground">Add a project to start uploading and processing files.</p>
          </div>
          <div className="space-y-2">
            <label className="text-sm font-medium" htmlFor="project-name">Project name</label>
            <Input
              autoComplete="off"
              id="project-name"
              maxLength={150}
              onChange={(event) => setName(event.target.value)}
              required
              value={name}
            />
          </div>
          <div className="space-y-2">
            <label className="text-sm font-medium" htmlFor="project-description">Description</label>
            <textarea
              className="min-h-20 w-full rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground focus-visible:ring-2 focus-visible:ring-ring"
              id="project-description"
              maxLength={2000}
              onChange={(event) => setDescription(event.target.value)}
              value={description}
            />
          </div>
          <Button disabled={!name.trim() || createProject.isPending} type="submit">
            {createProject.isPending ? "Creating project…" : "Create project"}
          </Button>
          {createProject.isSuccess && (
            <p className="text-sm text-accent-foreground" role="status">Project created.</p>
          )}
          {createProject.isError && (
            <ErrorState error={createProject.error} />
          )}
        </form>
      )}
      {workspaces.isError && <ErrorState error={workspaces.error} onRetry={workspaces.refetch} />}
      {projects.isPending && <LoadingState label="Loading projects…" />}
      {projects.isError && <ErrorState error={projects.error} onRetry={projects.refetch} />}
      {projects.data && projects.data.items.length > 0 && (
        <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_12rem]">
          <div className="space-y-2">
            <label className="text-sm font-medium" htmlFor="project-search">Search projects</label>
            <Input
              autoComplete="off"
              id="project-search"
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Name or description"
              type="search"
              value={search}
            />
          </div>
          <div className="space-y-2">
            <label className="text-sm font-medium" htmlFor="project-status-filter">Status</label>
            <select
              className="min-h-10 w-full rounded-md border border-input bg-card px-3 text-foreground focus-visible:ring-2 focus-visible:ring-ring"
              id="project-status-filter"
              onChange={(event) => setStatusFilter(event.target.value as typeof statusFilter)}
              value={statusFilter}
            >
              <option value="all">All projects</option>
              <option value="active">Active</option>
              <option value="archived">Archived</option>
            </select>
          </div>
        </div>
      )}
      {projects.data?.items.length === 0 && (
        <EmptyState>
          {canManageProjects
            ? "This workspace does not have any projects yet. Create one above to get started."
            : "This workspace does not have any projects yet. Ask an owner or admin to create one."}
        </EmptyState>
      )}
      {projects.data && projects.data.items.length > 0 && filteredProjects.length === 0 && (
        <EmptyState>No projects match these filters.</EmptyState>
      )}
      {filteredProjects.length > 0 && (
        <ul className="divide-y divide-border rounded-lg border border-border bg-card">
          {filteredProjects.map((project) => (
            <li className="flex flex-wrap items-center justify-between gap-3 p-4 sm:p-5" key={project.id}>
              <div className="min-w-0">
                <Link
                  className="font-medium text-foreground underline-offset-4 hover:underline"
                  to={`/workspaces/${workspaceId}/projects/${project.id}`}
                >
                  {project.name}
                </Link>
                {project.description && <p className="mt-1 text-sm text-muted-foreground">{project.description}</p>}
                <div className="mt-2 flex flex-wrap gap-3 text-sm">
                  <Link className="text-primary underline-offset-4 hover:underline" to={`/workspaces/${workspaceId}/projects/${project.id}/files`}>Files</Link>
                  <Link className="text-primary underline-offset-4 hover:underline" to={`/workspaces/${workspaceId}/projects/${project.id}/reconstruction`}>Reconstruction</Link>
                </div>
              </div>
              <Badge variant={project.status === "archived" ? "outline" : "success"}>
                {project.status === "archived" ? "Archived · read only" : "Active"}
              </Badge>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}