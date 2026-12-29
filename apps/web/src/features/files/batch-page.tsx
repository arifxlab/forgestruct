import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { batchesApi } from "@/api/registrations";
import { ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { label } from "@/features/files/inspection";
import { RegistrationList } from "@/features/files/registration-list";
import { OPERATION_POLL_INTERVAL_MS } from "@/features/processing/polling";
import { useProjectAccess } from "@/features/projects/use-project-access";

const ACTIVE = ["pending", "processing", "retry_wait"];

export function BatchPage() {
  const { workspaceId = "", projectId = "", batchId = "" } = useParams();
  const { workspace, canWrite } = useProjectAccess(workspaceId, projectId);
  const queryClient = useQueryClient();
  const batch = useQuery({
    queryKey: ["batch", projectId, batchId],
    queryFn: () => batchesApi.get(projectId, batchId),
    refetchInterval: (query) =>
      ACTIVE.some((status) => query.state.data?.by_status[status])
        ? OPERATION_POLL_INTERVAL_MS
        : false,
  });
  const close = useMutation({
    mutationFn: (action: "complete" | "cancel") => batchesApi.close(projectId, batchId, action),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["batch"] });
      void queryClient.invalidateQueries({ queryKey: ["batches"] });
      void queryClient.invalidateQueries({ queryKey: ["registrations"] });
    },
  });
  const data = batch.data;
  const isOpen = data?.status === "pending" || data?.status === "processing";

  return (
    <section className="space-y-6">
      <Link
        className="text-sm font-medium text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
        to={`/workspaces/${workspaceId}/projects/${projectId}/registrations`}
      >
        ← Uploads and quarantine
      </Link>
      <h1 className="break-all text-2xl font-semibold tracking-tight">{data?.name ?? "Upload batch"}</h1>
      {batch.isPending && <LoadingState label="Loading batch…" />}
      {batch.isError && <ErrorState error={batch.error} onRetry={batch.refetch} />}
      {data && (
        <section aria-label="Batch summary" className="space-y-3 rounded-lg border border-border bg-card p-5 text-sm">
          <p>
            <span className="capitalize">{label(data.source_type)}</span> · {label(data.status)} · {data.file_count}
            {data.expected_file_count !== null && ` of ${data.expected_file_count}`} files accepted · {data.total_bytes.toLocaleString()} bytes
          </p>
          <dl className="flex flex-wrap gap-4">
            {Object.entries(data.by_status).map(([status, count]) => (
              <div key={status}>
                <dt className="capitalize text-muted-foreground">{label(status)}</dt>
                <dd className="text-lg font-semibold">{count}</dd>
              </div>
            ))}
          </dl>
          {canWrite && isOpen && (
            <div className="space-y-2">
              <div className="flex flex-wrap gap-3">
                <Button
                  disabled={close.isPending || data.status === "pending"}
                  onClick={() => close.mutate("complete")}
                  type="button"
                  variant="outline"
                >
                  Close batch
                </Button>
                <Button
                  disabled={close.isPending}
                  onClick={() => {
                    if (window.confirm("Cancel this batch? Files that are not registered yet are permanently deleted.")) {
                      close.mutate("cancel");
                    }
                  }}
                  type="button"
                  variant="outline"
                >
                  Cancel batch
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">
                Closing accepts no more files and keeps all of them. Cancelling keeps only files that are already registered or quarantined.
              </p>
            </div>
          )}
          {close.isError && <ErrorState error={close.error} />}
        </section>
      )}
      <RegistrationList
        batchId={batchId}
        canManageQuarantine={workspace?.role === "owner" || workspace?.role === "admin"}
        canWrite={canWrite}
        scope={{ projectId }}
        workspaceId={workspaceId}
      />
    </section>
  );
}
