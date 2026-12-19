import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";

import { catalogApi } from "@/api/catalog";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

export function ProjectDetailsPage() {
  const { workspaceId = "", projectId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: catalogApi.workspaces,
  });
  const projects = useQuery({
    queryKey: ["workspace-projects", workspaceId],
    queryFn: () => catalogApi.projects(workspaceId),
    enabled: Boolean(workspaceId),
  });
  const deletion = useMutation({
    mutationFn: catalogApi.deleteProject,
    onSuccess: async (operation) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["workspace-projects", workspaceId] }),
        queryClient.invalidateQueries({ queryKey: ["project-scopes"] }),
      ]);
      navigate(`/jobs/${operation.id}`, {
        state: { workspaceId, projectId, projectName: projects.data?.items.find((item) => item.id === projectId)?.name },
      });
    },
  });
  const workspace = workspaces.data?.items.find((item) => item.id === workspaceId);
  const project = projects.data?.items.find((item) => item.id === projectId);
  const canManage = workspace?.role === "owner" || workspace?.role === "admin";

  function requestDeletion() {
    if (!project || !canManage || project.status === "deleting" || project.status === "deleted") return;
    if (window.confirm(`Delete “${project.name}”? The project will be tombstoned and purged asynchronously.`)) {
      deletion.mutate(project.id);
    }
  }

  return (
    <section className="max-w-4xl space-y-5">
      <Link
        className="text-sm font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
        to={`/workspaces/${workspaceId}/projects`}
      >
        ← Projects in {workspace?.name ?? "workspace"}
      </Link>
      {(workspaces.isPending || projects.isPending) && <LoadingState label="Loading project details…" />}
      {workspaces.isError && <ErrorState error={workspaces.error} onRetry={() => void workspaces.refetch()} />}
      {projects.isError && <ErrorState error={projects.error} onRetry={() => void projects.refetch()} />}
      {workspaces.data && projects.data && !project && (
        <EmptyState>This project is not available in the selected workspace.</EmptyState>
      )}
      {project && (
        <>
          <header className="flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-3">
                <h2 className="break-words text-2xl font-semibold tracking-tight">{project.name}</h2>
                <Badge variant={project.status === "active" ? "success" : "outline"}>
                  {project.status.replaceAll("_", " ")}
                </Badge>
              </div>
              <p className="mt-2 text-sm text-muted-foreground">
                {workspace?.name ?? "Workspace"} · your role: {workspace?.role ?? "unknown"}
              </p>
              {project.description && <p className="mt-3 break-words text-sm">{project.description}</p>}
            </div>
            {canManage && project.status !== "deleting" && project.status !== "deleted" && (
              <Button
                disabled={deletion.isPending}
                onClick={requestDeletion}
                type="button"
                variant="destructive"
              >
                {deletion.isPending ? "Requesting deletion…" : "Delete project"}
              </Button>
            )}
          </header>
          {deletion.isError && <ErrorState error={deletion.error} onRetry={() => void deletion.mutate(project.id)} />}
          {deletion.isSuccess && (
            <p className="rounded-md border border-border bg-muted p-3 text-sm" role="status">
              The project purge request was accepted. Its operation status is available in Jobs.
            </p>
          )}
          <dl className="grid gap-3 rounded-lg border border-border bg-card p-5 text-sm sm:grid-cols-2">
            <div className="min-w-0">
              <dt className="text-muted-foreground">Project ID</dt>
              <dd className="mt-1 break-all font-mono text-xs">{project.id}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Lifecycle</dt>
              <dd className="mt-1 capitalize">{project.status.replaceAll("_", " ")}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Created</dt>
              <dd className="mt-1">{new Date(project.created_at).toLocaleString()}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Last updated</dt>
              <dd className="mt-1">{new Date(project.updated_at).toLocaleString()}</dd>
            </div>
          </dl>
          <nav aria-label="Project sections" className="grid gap-3 sm:grid-cols-2">
            <Link
              className="rounded-lg border border-border bg-card p-5 font-medium text-foreground underline-offset-4 hover:bg-muted hover:underline focus-visible:ring-2 focus-visible:ring-ring"
              to={`/workspaces/${workspaceId}/projects/${projectId}/files`}
            >
              Files <span className="mt-1 block text-sm font-normal text-muted-foreground">Browse source assets and supported file operations.</span>
            </Link>
            <Link
              className="rounded-lg border border-border bg-card p-5 font-medium text-foreground underline-offset-4 hover:bg-muted hover:underline focus-visible:ring-2 focus-visible:ring-ring"
              to={`/workspaces/${workspaceId}/projects/${projectId}/reconstruction`}
            >
              Reconstruction <span className="mt-1 block text-sm font-normal text-muted-foreground">Analyze source files and inspect generated artifacts.</span>
            </Link>
          </nav>
          {!canManage && (
            <p className="text-sm text-muted-foreground">Project deletion is available only to workspace owners and admins.</p>
          )}
          {project.status === "archived" && (
            <p className="text-sm text-muted-foreground">Archived projects are read-only; the backend does not expose an archive or restore action here.</p>
          )}
        </>
      )}
    </section>
  );
}