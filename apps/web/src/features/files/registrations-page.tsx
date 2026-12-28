import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { batchesApi } from "@/api/registrations";
import { ErrorState } from "@/components/feedback";
import { label } from "@/features/files/inspection";
import { RegistrationList } from "@/features/files/registration-list";
import { useProjectAccess } from "@/features/projects/use-project-access";

export function RegistrationsPage() {
  const { workspaceId = "", projectId = "" } = useParams();
  const { project, workspace, canWrite } = useProjectAccess(workspaceId, projectId);
  const batches = useQuery({
    queryKey: ["batches", projectId],
    queryFn: () => batchesApi.list(projectId),
    enabled: Boolean(projectId),
  });
  const filesPath = `/workspaces/${workspaceId}/projects/${projectId}`;

  return (
    <section className="space-y-6">
      <Link
        className="text-sm font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
        to={`${filesPath}/files`}
      >
        ← Project files
      </Link>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Uploads and quarantine</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Every upload to {project?.name ?? "this project"}, including files that were stopped, quarantined or discarded.
        </p>
      </div>
      {batches.isError && <ErrorState error={batches.error} onRetry={batches.refetch} />}
      {batches.data && batches.data.items.length > 0 && (
        <section aria-labelledby="batches-heading" className="space-y-3">
          <h2 className="font-semibold" id="batches-heading">Recent batches</h2>
          <ul className="divide-y divide-border rounded-lg border border-border bg-card">
            {batches.data.items.map((batch) => (
              <li className="flex flex-wrap items-center justify-between gap-2 p-4 text-sm" key={batch.id}>
                <Link
                  className="break-all font-medium text-primary underline-offset-4 hover:underline"
                  to={`${filesPath}/batches/${batch.id}`}
                >
                  {batch.name ?? `Batch of ${new Date(batch.created_at).toLocaleString()}`}
                </Link>
                <span className="text-muted-foreground">
                  {batch.file_count} files · {label(batch.status)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section aria-labelledby="registrations-heading" className="space-y-3">
        <h2 className="font-semibold" id="registrations-heading">Registrations</h2>
        <RegistrationList
          canManageQuarantine={workspace?.role === "owner" || workspace?.role === "admin"}
          canWrite={canWrite}
          scope={{ projectId }}
          workspaceId={workspaceId}
        />
      </section>
    </section>
  );
}
