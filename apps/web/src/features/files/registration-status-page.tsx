import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { ApiError } from "@/api/client";
import { filesApi } from "@/api/files";
import { registrationsApi } from "@/api/registrations";
import { ErrorState, LoadingState } from "@/components/feedback";
import {
  describeFormat,
  describeScan,
  label,
  registrationGuidance,
} from "@/features/files/inspection";
import { RegistrationActions } from "@/features/files/registration-actions";
import { useProjectAccess } from "@/features/projects/use-project-access";
import { getOperationPollInterval } from "@/features/processing/polling";

export function RegistrationStatusPage() {
  const { workspaceId = "", projectId = "", operationId = "" } = useParams();
  const queryClient = useQueryClient();
  const registration = useQuery({
    queryKey: ["file-registration", projectId, operationId],
    queryFn: () => filesApi.registrationStatus(projectId, operationId),
    enabled: Boolean(projectId && operationId),
    refetchInterval: (query) => getOperationPollInterval(query.state.data?.status),
  });

  useEffect(() => {
    if (registration.data?.status === "completed") {
      void queryClient.invalidateQueries({ queryKey: ["project-files", projectId] });
    }
  }, [projectId, queryClient, registration.data?.status]);

  const { workspace, canWrite } = useProjectAccess(workspaceId, projectId);
  const status = registration.data?.status;
  const events = useQuery({
    queryKey: ["registration-events", projectId, operationId, status],
    queryFn: () => registrationsApi.events(projectId, operationId),
    enabled: Boolean(status),
  });
  const isFailure = status === "failed" || status === "needs_attention" || status === "quarantined";
  const guidance = registrationGuidance(registration.data?.last_error_code);

  return (
    <section className="mx-auto max-w-2xl space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">File registration</h1>
        <p className="mt-1 text-sm text-muted-foreground">Registration operation: {operationId}</p>
      </div>
      {registration.isPending && <LoadingState label="Checking registration status…" />}
      {registration.isError && <ErrorState error={registration.error} onRetry={registration.refetch} />}
      {registration.data && (
        <div className={isFailure
          ? "space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-5"
          : "space-y-3 rounded-lg border border-border bg-card p-5"}
        >
          <p className="font-medium text-foreground">{registration.data.original_filename}</p>
          <p className="text-sm capitalize text-muted-foreground">Status: {status?.replaceAll("_", " ")}</p>
          <p className="text-sm text-muted-foreground">Attempt {registration.data.attempt_count}</p>
          {registration.data.relative_path && (
            <p className="break-all text-sm text-muted-foreground">Path: {registration.data.relative_path}</p>
          )}
          <p className="text-sm text-muted-foreground">
            Format: {describeFormat(registration.data)}
            {registration.data.extension_mismatch && " · does not match the file extension"}
          </p>
          <p className="text-sm text-muted-foreground">Malware scan: {describeScan(registration.data)}</p>
          {guidance && status !== "completed" && status !== "discarded" && <p className="text-sm">{guidance}</p>}
          {isFailure && registration.data.last_error_code && (
            <p className="text-sm text-destructive">Failure code: {registration.data.last_error_code}</p>
          )}
          {status && getOperationPollInterval(status) !== false && (
            <p className="text-xs text-muted-foreground" role="status">Status refreshes automatically while active.</p>
          )}
          <RegistrationActions
            canManageQuarantine={workspace?.role === "owner" || workspace?.role === "admin"}
            canWrite={canWrite}
            registration={registration.data}
            scope={{ projectId }}
          />
          {registration.error instanceof ApiError && registration.error.requestId && (
            <p className="text-xs text-muted-foreground">Request ID: {registration.error.requestId}</p>
          )}
        </div>
      )}
      {events.data && events.data.length > 0 && (
        <section aria-labelledby="history-heading" className="space-y-2">
          <h2 className="font-semibold" id="history-heading">Decisions</h2>
          <ul className="space-y-2 text-sm">
            {events.data.map((event) => (
              <li className="rounded-md border border-border p-3" key={event.id}>
                <p className="capitalize">{label(event.action)}</p>
                <p className="text-xs text-muted-foreground">
                  {new Date(event.created_at).toLocaleString()} · {event.actor_user_id ? `User ${event.actor_user_id}` : "ForgeStruct"}
                </p>
                {event.reason && <p className="mt-1 break-words">{event.reason}</p>}
              </li>
            ))}
          </ul>
        </section>
      )}
      {status === "completed" && (
        <p className="text-sm text-primary" role="status">
          Registration completed. The project file list has been refreshed.
        </p>
      )}
      <Link
        className="inline-flex text-sm font-medium text-primary underline-offset-4 hover:underline"
        to={`/workspaces/${workspaceId}/projects/${projectId}/files`}
      >
        Back to project files
      </Link>
    </section>
  );
}