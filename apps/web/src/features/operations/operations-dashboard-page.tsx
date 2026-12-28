import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { ApiError } from "@/api/client";
import type { components } from "@/api/generated/schema";
import {
  workerOperationsApi,
  type WorkerOperation,
  type WorkerOperationStatus,
  type WorkerOperationType,
} from "@/api/worker-operations";
import { useAuth } from "@/auth/auth-context";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  RegistrationOperationsCard,
  StorageFindingsCard,
} from "@/features/operations/storage-panels";
import { getProcessingFailureGuidance } from "@/features/processing/failure-guidance";

const statuses: WorkerOperationStatus[] = [
  "pending",
  "processing",
  "retry_wait",
  "completed",
  "failed",
  "needs_attention",
  "cancelled",
];

const operationTypes = [
  "pdf_extraction",
  "docx_extraction",
  "xlsx_extraction",
  "xlsx_csv_transformation",
  "csv_extraction",
  "txt_extraction",
  "project_inventory",
  "ai_analysis",
  "file_purge",
  "project_purge",
  "reconstruction_generation",
  "reconstruction_validation",
  "reconstruction_packaging",
  "modernization_analysis",
] satisfies readonly components["schemas"]["ProcessingOperationType"][];

function label(value: string): string {
  return value.replaceAll("_", " ");
}

function formatAge(seconds: number | null): string {
  if (seconds === null) return "—";
  if (seconds < 60) return `${Math.floor(seconds)}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
}

function isExpired(operation: WorkerOperation): boolean {
  return operation.status === "processing" && operation.lease_expires_at !== null &&
    new Date(operation.lease_expires_at).getTime() <= Date.now();
}

function PermissionDenied() {
  return (
    <section className="rounded-lg border border-border bg-muted p-6" role="alert">
      <h1 className="text-xl font-semibold">Permission denied</h1>
      <p className="mt-2 text-sm text-muted-foreground">
        Worker operations are available only to platform operators.
      </p>
    </section>
  );
}

export function OperationsDashboardPage() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<WorkerOperationStatus | "">("");
  const [operationType, setOperationType] = useState<WorkerOperationType | "">("");
  const [offset, setOffset] = useState(0);
  const [selectedId, setSelectedId] = useState("");
  const [actionError, setActionError] = useState<unknown>(null);
  const enabled = user?.is_platform_operator === true;
  const dashboard = useQuery({
    queryKey: ["worker-operations-dashboard"],
    queryFn: workerOperationsApi.dashboard,
    enabled,
    refetchInterval: 15_000,
  });
  const operations = useQuery({
    queryKey: ["worker-operations", status, operationType, offset],
    queryFn: () => workerOperationsApi.list({
      status: status || undefined,
      operation_type: operationType || undefined,
    }, offset),
    enabled,
    refetchInterval: 15_000,
  });
  const details = useQuery({
    queryKey: ["worker-operation", selectedId],
    queryFn: () => workerOperationsApi.details(selectedId),
    enabled: enabled && Boolean(selectedId),
    refetchInterval: 15_000,
  });
  const operationTypeOptions = [...new Set([
    ...operationTypes,
    ...(operations.data?.items ?? []).map((operation) => operation.operation_type),
    ...(dashboard.data?.recent_failures ?? []).map((failure) => failure.operation_type),
  ])].sort();
  const action = useMutation({
    mutationFn: ({ operation, kind }: { operation: WorkerOperation; kind: "retry" | "recover" }) => {
      const description = kind === "recover"
        ? "Recover this expired lease? A worker may still be running; its lease will be fenced before a retry is scheduled."
        : "Schedule this failed operation for a backoff-delayed retry?";
      if (!window.confirm(description)) return Promise.reject(new Error("Action cancelled."));
      return kind === "recover"
        ? workerOperationsApi.recover(operation.id)
        : workerOperationsApi.retry(operation.id);
    },
    onSuccess: async () => {
      setActionError(null);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["worker-operations-dashboard"] }),
        queryClient.invalidateQueries({ queryKey: ["worker-operations"] }),
        queryClient.invalidateQueries({ queryKey: ["worker-operation", selectedId] }),
      ]);
    },
    onError: (error) => {
      if (!(error instanceof Error && error.message === "Action cancelled.")) setActionError(error);
    },
  });

  if (!enabled) return <PermissionDenied />;
  if (dashboard.error instanceof ApiError && dashboard.error.status === 403) return <PermissionDenied />;
  if (operations.error instanceof ApiError && operations.error.status === 403) return <PermissionDenied />;
  if (details.error instanceof ApiError && details.error.status === 403) return <PermissionDenied />;

  async function refresh() {
    await Promise.all([dashboard.refetch(), operations.refetch(), ...(selectedId ? [details.refetch()] : [])]);
  }

  function runAction(operation: WorkerOperation, kind: "retry" | "recover") {
    setActionError(null);
    action.mutate({ operation, kind });
  }

  return (
    <section className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Worker operations</h1>
          <p className="mt-1 text-sm text-muted-foreground">Backend-reported queue health and operator recovery controls.</p>
        </div>
        <Button disabled={dashboard.isFetching || operations.isFetching} onClick={() => void refresh()} type="button" variant="outline">
          {dashboard.isFetching || operations.isFetching ? "Refreshing…" : "Refresh"}
        </Button>
      </header>

      {dashboard.isPending && <LoadingState label="Loading queue health…" />}
      {dashboard.isError && <ErrorState error={dashboard.error} onRetry={() => void dashboard.refetch()} />}
      {dashboard.data && (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <MetricCard labelText="Pending / retry wait" value={dashboard.data.pending_count} />
            <MetricCard labelText="Processing" value={dashboard.data.processing_count} />
            <MetricCard labelText="Expired leases" value={dashboard.data.expired_lease_count} />
            <MetricCard labelText="Oldest pending age" value={formatAge(dashboard.data.oldest_pending_age_seconds)} />
            <MetricCard labelText="Due retries" value={dashboard.data.due_retry_count} />
            <MetricCard labelText="Oldest due retry" value={formatAge(dashboard.data.oldest_due_retry_age_seconds)} />
          </div>
          <Card>
            <CardHeader>
              <CardTitle>Worker processes</CardTitle>
              <p className="text-sm text-muted-foreground">
                {dashboard.data.workers.by_type.processing.active_worker_count} processing ready · {dashboard.data.workers.by_type.registration.active_worker_count} registration ready · {dashboard.data.workers.stale_worker_count} stale
              </p>
            </CardHeader>
            <CardContent>
              {dashboard.data.workers.workers.length === 0
                ? <EmptyState>No worker processes have registered.</EmptyState>
                : (
                  <ul className="divide-y divide-border">
                    {dashboard.data.workers.workers.map((worker) => (
                      <li key={worker.worker_id} className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm">
                        <div>
                          <p className="font-mono text-xs text-foreground">{worker.worker_id}</p>
                          <p className="mt-1 text-muted-foreground">
                            {label(worker.worker_type)} worker · {worker.is_stale ? "stale · " : ""}{label(worker.state)} · {worker.active_operation_count} active operations
                          </p>
                        </div>
                        <span className="text-xs text-muted-foreground">Heartbeat {formatAge(worker.heartbeat_age_seconds)} ago</span>
                      </li>
                    ))}
                  </ul>
                )}
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle>Lifecycle counts</CardTitle></CardHeader>
            <CardContent>
              <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4 lg:grid-cols-7">
                {statuses.map((item) => (
                  <div key={item} className="rounded-md bg-muted p-3">
                    <dt className="capitalize text-muted-foreground">{label(item)}</dt>
                    <dd className="mt-1 text-lg font-semibold">{dashboard.data.counts[item]}</dd>
                  </div>
                ))}
              </dl>
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle>Recent failures</CardTitle></CardHeader>
            <CardContent>
              {dashboard.data.recent_failures.length === 0
                ? <EmptyState>No failed or attention-required operations.</EmptyState>
                : (
                  <ul className="divide-y divide-border">
                    {dashboard.data.recent_failures.map((failure) => (
                      <li key={failure.id} className="flex flex-wrap justify-between gap-2 py-3 text-sm">
                        {failure.file_asset_id || failure.project_id ? (
                          <button
                            aria-label={`View operation ${failure.id}`}
                            className="text-left font-medium text-foreground underline-offset-4 hover:underline"
                            onClick={() => setSelectedId(failure.id)}
                            type="button"
                          >
                            {label(failure.operation_type)} · {failure.id}
                          </button>
                        ) : (
                          <span className="font-medium text-muted-foreground">
                            {label(failure.operation_type)} · {failure.id} · Details unavailable
                          </span>
                        )}
                        <span className="text-destructive">{failure.last_error_code ?? label(failure.status)}</span>
                      </li>
                    ))}
                  </ul>
                )}
            </CardContent>
          </Card>
        </>
      )}

      <RegistrationOperationsCard />
      <StorageFindingsCard />

      <Card>
        <CardHeader><CardTitle>Operations</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap gap-3">
            <label className="space-y-1 text-sm">
              <span className="block font-medium">Status</span>
              <select aria-label="Filter by status" className="min-h-10 rounded-md border border-input bg-background px-3 text-foreground focus-visible:ring-2 focus-visible:ring-ring" onChange={(event) => { setStatus(event.target.value as WorkerOperationStatus | ""); setOffset(0); }} value={status}>
                <option value="">All statuses</option>
                {statuses.map((item) => <option key={item} value={item}>{label(item)}</option>)}
              </select>
            </label>
            <label className="space-y-1 text-sm">
              <span className="block font-medium">Type</span>
              <select aria-label="Filter by type" className="min-h-10 rounded-md border border-input bg-background px-3 text-foreground focus-visible:ring-2 focus-visible:ring-ring" onChange={(event) => { setOperationType(event.target.value as WorkerOperationType | ""); setOffset(0); }} value={operationType}>
                <option value="">All types</option>
                {operationTypeOptions.map((item) => <option key={item} value={item}>{label(item)}</option>)}
              </select>
            </label>
          </div>
          {operations.isPending && <LoadingState label="Loading operations…" />}
          {operations.isError && <ErrorState error={operations.error} onRetry={() => void operations.refetch()} />}
          {operations.data?.items.length === 0 && <EmptyState>No operations match these filters.</EmptyState>}
          {operations.data && operations.data.items.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[700px] text-left text-sm">
                <thead className="border-b border-border text-muted-foreground">
                  <tr><th className="p-2">Operation</th><th className="p-2">Type</th><th className="p-2">Status</th><th className="p-2">Attempts</th><th className="p-2">Updated</th><th className="p-2">Details</th></tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {operations.data.items.map((operation) => (
                    <tr key={operation.id}>
                      <td className="p-2 font-mono text-xs">{operation.id}</td>
                      <td className="p-2 capitalize">{label(operation.operation_type)}</td>
                      <td className="p-2 capitalize">{label(operation.status)}</td>
                      <td className="p-2">{operation.attempt_count}</td>
                      <td className="p-2">{new Date(operation.updated_at).toLocaleString()}</td>
                      <td className="p-2"><Button onClick={() => setSelectedId(operation.id)} type="button" variant="outline">View</Button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-3 text-xs text-muted-foreground">Showing {operations.data.items.length} of {operations.data.total} operations.</p>
              <nav aria-label="Operation pages" className="mt-3 flex items-center justify-between">
                <Button disabled={offset === 0 || operations.isFetching} onClick={() => setOffset((current) => Math.max(0, current - 50))} type="button" variant="outline">Previous</Button>
                <span className="text-xs text-muted-foreground">Page {Math.floor(offset / 50) + 1}</span>
                <Button disabled={offset + operations.data.items.length >= operations.data.total || operations.isFetching} onClick={() => setOffset((current) => current + 50)} type="button" variant="outline">Next</Button>
              </nav>
            </div>
          )}
        </CardContent>
      </Card>

      {details.data && (
        <Card aria-label="Operation details">
          <CardHeader><CardTitle>Operation details</CardTitle></CardHeader>
          <CardContent className="space-y-4">
            <dl className="grid gap-3 text-sm sm:grid-cols-2">
              <Detail labelText="Operation ID" value={details.data.id} />
              <Detail labelText="File asset ID" value={details.data.file_asset_id ?? "Project-owned operation"} />
              <Detail labelText="Tenant / project" value={`${details.data.workspace_id} / ${details.data.project_id}`} />
              <Detail labelText="Status" value={label(details.data.status)} />
              <Detail labelText="Attempt count" value={details.data.attempt_count} />
              <Detail labelText="Lease generation" value={details.data.lease_generation} />
              <Detail labelText="Next attempt" value={details.data.next_attempt_at ? new Date(details.data.next_attempt_at).toLocaleString() : "—"} />
              <Detail labelText="Recovery count" value={details.data.recovery_count} />
              <Detail labelText="Last recovered" value={details.data.last_recovered_at ? new Date(details.data.last_recovered_at).toLocaleString() : "—"} />
            </dl>
            <nav aria-label="Operation resources" className="flex flex-wrap gap-4 text-sm">
              <Link className="font-medium text-primary underline-offset-4 hover:underline" to={`/workspaces/${details.data.workspace_id}/projects/${details.data.project_id}`}>
                Open project
              </Link>
              {details.data.file_asset_id && (
                <Link className="font-medium text-primary underline-offset-4 hover:underline" to={`/workspaces/${details.data.workspace_id}/projects/${details.data.project_id}/files/${details.data.file_asset_id}/activity`}>
                  View file activity
                </Link>
              )}
            </nav>
            {!details.data.file_asset_id && (
              <p className="text-sm text-muted-foreground">
                This operation is owned by the project, not a file. File activity and file retry/recovery controls are not available for it.
              </p>
            )}
            {details.data.last_error_code && (
              <div className="space-y-1 rounded-md border border-destructive/40 bg-destructive/5 p-3" role="alert">
                <p className="text-sm font-medium text-destructive">Failure code: {details.data.last_error_code}</p>
                <p className="text-sm text-destructive">{getProcessingFailureGuidance(details.data.last_error_code)}</p>
              </div>
            )}
            {details.data.status === "needs_attention" && (
              <p className="rounded-md border border-border bg-muted p-3 text-sm text-muted-foreground" role="status">
                Manual intervention is required. Retry is not available for this state.
              </p>
            )}
            {details.data.status === "failed" && details.data.file_asset_id && (
              <Button disabled={action.isPending} onClick={() => runAction(details.data as WorkerOperation, "retry")} type="button">
                {action.isPending ? "Scheduling…" : "Retry failed operation"}
              </Button>
            )}
            {details.data.file_asset_id && isExpired(details.data) && (
              <Button disabled={action.isPending} onClick={() => runAction(details.data as WorkerOperation, "recover")} type="button">
                {action.isPending ? "Recovering…" : "Recover expired operation"}
              </Button>
            )}
            {actionError !== null && <ErrorState error={actionError} />}
            {action.data?.operation_id === details.data.id && <p className="rounded-md bg-muted p-3 text-sm text-foreground" role="status">{action.data.outcome === "retry_scheduled" ? "The backend accepted the retry schedule." : "The backend moved the operation to needs attention."}</p>}
          </CardContent>
        </Card>
      )}
      {details.isError && <ErrorState error={details.error} onRetry={() => void details.refetch()} />}
    </section>
  );
}

function MetricCard({ labelText, value }: { labelText: string; value: string | number }) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-sm text-muted-foreground">{labelText}</p>
        <p className="mt-1 text-2xl font-semibold">{value}</p>
      </CardContent>
    </Card>
  );
}

function Detail({ labelText, value }: { labelText: string; value: string | number }) {
  return <div><dt className="font-medium text-foreground">{labelText}</dt><dd className="mt-1 break-all text-muted-foreground">{value}</dd></div>;
}