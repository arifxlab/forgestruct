import { useQuery } from "@tanstack/react-query";

import { catalogApi } from "@/api/catalog";

export function useProjectAccess(workspaceId: string, projectId: string) {
  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: catalogApi.workspaces,
  });
  const projects = useQuery({
    queryKey: ["workspace-projects", workspaceId],
    queryFn: () => catalogApi.projects(workspaceId),
    enabled: Boolean(workspaceId),
  });
  const workspace = workspaces.data?.items.find((item) => item.id === workspaceId);
  const project = projects.data?.items.find((item) => item.id === projectId);

  return {
    workspace,
    project,
    canWrite: Boolean(workspace && workspace.role !== "viewer" && project?.status === "active"),
    isViewer: workspace?.role === "viewer",
    isArchived: project?.status === "archived",
    isLoading: workspaces.isPending || projects.isPending,
    hasError: workspaces.isError || projects.isError,
    error: workspaces.error ?? projects.error,
    retry: () => {
      void Promise.all([workspaces.refetch(), projects.refetch()]);
    },
  };
}