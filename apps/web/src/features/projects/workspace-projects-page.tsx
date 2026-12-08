import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { catalogApi } from "@/api/catalog";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";

export function WorkspaceProjectsPage() {
  const { workspaceId = "" } = useParams();
  const projects = useQuery({
    queryKey: ["workspace-projects", workspaceId],
    queryFn: () => catalogApi.projects(workspaceId),
    enabled: Boolean(workspaceId),
  });

  return (
    <section className="space-y-5">
      <Link className="text-sm font-medium text-slate-700 underline-offset-4 hover:underline" to="/">
        ← All workspaces
      </Link>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Projects</h1>
        <p className="mt-1 text-sm text-slate-600">Projects available in this workspace.</p>
      </div>
      {projects.isPending && <LoadingState label="Loading projects…" />}
      {projects.isError && <ErrorState error={projects.error} onRetry={projects.refetch} />}
      {projects.data?.items.length === 0 && (
        <EmptyState>This workspace does not have any projects yet.</EmptyState>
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