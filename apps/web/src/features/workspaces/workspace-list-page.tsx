import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { catalogApi } from "@/api/catalog";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";

export function WorkspaceListPage() {
  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: catalogApi.workspaces,
  });

  return (
    <section className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Workspaces</h1>
        <p className="mt-1 text-sm text-muted-foreground">Choose a workspace to view its projects.</p>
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