import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";

import { catalogApi, type ProjectCreateRequest } from "@/api/catalog";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export function WorkspaceProjectsPage() {
  const { workspaceId = "" } = useParams();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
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
      await queryClient.invalidateQueries({ queryKey: ["workspace-projects", workspaceId] });
    },
  });
  const workspaceRole = workspaces.data?.items.find((workspace) => workspace.id === workspaceId)?.role;
  const canManageProjects = workspaceRole === "owner" || workspaceRole === "admin";

  function submitProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    createProject.mutate({
      name: name.trim(),
      description: description.trim() || null,
    });
  }

  function retryCreateProject() {
    if (createProject.variables) {
      createProject.mutate(createProject.variables);
    }
  }

  return (
    <section className="space-y-5">
      <Link className="text-sm font-medium text-slate-700 underline-offset-4 hover:underline" to="/">
        ← All workspaces
      </Link>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Projects</h1>
        <p className="mt-1 text-sm text-slate-600">Projects available in this workspace.</p>
      </div>
      {canManageProjects && (
        <form
          aria-labelledby="create-project-heading"
          className="space-y-4 rounded-lg border border-slate-200 bg-white p-5"
          onSubmit={submitProject}
        >
          <div>
            <h2 className="font-semibold" id="create-project-heading">Create a project</h2>
            <p className="mt-1 text-sm text-slate-600">Add a project to start uploading and processing files.</p>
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
              className="min-h-20 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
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
            <p className="text-sm text-green-800" role="status">Project created.</p>
          )}
          {createProject.isError && (
            <ErrorState error={createProject.error} onRetry={retryCreateProject} />
          )}
        </form>
      )}
      {workspaces.isError && <ErrorState error={workspaces.error} onRetry={workspaces.refetch} />}
      {projects.isPending && <LoadingState label="Loading projects…" />}
      {projects.isError && <ErrorState error={projects.error} onRetry={projects.refetch} />}
      {projects.data?.items.length === 0 && (
        <EmptyState>
          {canManageProjects
            ? "This workspace does not have any projects yet. Create one above to get started."
            : "This workspace does not have any projects yet. Ask an owner or admin to create one."}
        </EmptyState>
      )}
      {projects.data && projects.data.items.length > 0 && (
        <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white">
          {projects.data.items.map((project) => (
            <li className="flex flex-wrap items-center justify-between gap-3 p-4 sm:p-5" key={project.id}>
              <div>
                <Link
                  className="font-medium text-slate-900 underline-offset-4 hover:underline"
                  to={`/workspaces/${workspaceId}/projects/${project.id}/files`}
                >
                  {project.name}
                </Link>
                {project.description && <p className="mt-1 text-sm text-slate-600">{project.description}</p>}
              </div>
              <span className={project.status === "archived"
                ? "rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-600"
                : "rounded-full bg-green-50 px-3 py-1 text-xs font-medium text-green-800"}
              >
                {project.status === "archived" ? "Archived · read only" : "Active"}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}