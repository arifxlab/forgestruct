import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { filesApi } from "@/api/files";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { getOperationPollInterval } from "@/features/processing/polling";

export function ProjectInventoryPage() {
  const { workspaceId = "", projectId = "", operationId = "" } = useParams();
  const operation = useQuery({
    queryKey: ["processing-operation", operationId],
    queryFn: () => filesApi.processingStatus(operationId),
    enabled: Boolean(operationId),
    refetchInterval: (query) => getOperationPollInterval(query.state.data?.status),
  });
  const operationIsInventory = String(operation.data?.operation_type) === "project_inventory";
  const inventoryEnabled = operation.data?.status === "completed" && operationIsInventory;
  const inventory = useQuery({
    queryKey: ["project-inventory", operationId],
    queryFn: () => filesApi.projectInventory(operationId),
    enabled: inventoryEnabled,
  });
  const status = operation.data?.status;
  const isFailure = status === "failed" || status === "needs_attention";

  return (
    <section className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Project inventory</h1>
        <p className="mt-1 break-all text-sm text-muted-foreground">Operation: {operationId}</p>
      </div>
      {operation.isPending && <LoadingState label="Checking inventory status…" />}
      {operation.isError && <ErrorState error={operation.error} onRetry={operation.refetch} />}
      {operation.data && !operationIsInventory && (
        <p className="rounded-md border border-destructive/40 bg-destructive/5 p-4 text-sm text-destructive" role="alert">
          This operation is not a project inventory operation.
        </p>
      )}
      {operationIsInventory && operation.data && (
        <div className={isFailure
          ? "space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-5"
          : "space-y-3 rounded-lg border border-border bg-card p-5"}
        >
          <p className="text-sm capitalize text-muted-foreground">
            Status: {status?.replaceAll("_", " ")}
          </p>
          <p className="text-sm text-muted-foreground">Attempt {operation.data.attempt_count}</p>
          {isFailure && operation.data.last_error_code && (
            <p className="text-sm text-destructive" role="alert">
              Inventory failed: {operation.data.last_error_code}
            </p>
          )}
          {status && getOperationPollInterval(status) !== false && (
            <p className="text-xs text-muted-foreground" role="status">
              Status refreshes automatically while inventory is active.
            </p>
          )}
        </div>
      )}
      {inventoryEnabled && inventory.isPending && <LoadingState label="Loading project inventory…" />}
      {inventoryEnabled && inventory.isError && (
        <ErrorState error={inventory.error} onRetry={inventory.refetch} />
      )}
      {inventory.data && (
        <>
          <dl className="grid gap-3 rounded-lg border border-border bg-card p-5 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-muted-foreground">Source format</dt>
              <dd className="font-medium uppercase">{inventory.data.source_format}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Files inventoried</dt>
              <dd className="font-medium">{inventory.data.file_count.toLocaleString()}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Uncompressed size</dt>
              <dd className="font-medium">{inventory.data.total_bytes.toLocaleString()} bytes</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Inventory SHA-256</dt>
              <dd className="break-all font-mono text-xs">{inventory.data.inventory_sha256}</dd>
            </div>
            <div className="sm:col-span-2">
              <dt className="text-muted-foreground">Uploaded source SHA-256</dt>
              <dd className="break-all font-mono text-xs">{inventory.data.source_sha256}</dd>
            </div>
          </dl>
          {inventory.data.entries.length === 0 ? (
            <EmptyState>The ZIP archive contains no files.</EmptyState>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-border bg-card">
              <table className="w-full min-w-[48rem] text-left text-sm">
                <caption className="sr-only">Files in the project inventory</caption>
                <thead className="border-b border-border bg-muted text-xs uppercase tracking-wide text-muted-foreground">
                  <tr>
                    <th className="px-4 py-3" scope="col">Path</th>
                    <th className="px-4 py-3" scope="col">Detected type</th>
                    <th className="px-4 py-3" scope="col">Size</th>
                    <th className="px-4 py-3" scope="col">SHA-256</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {inventory.data.entries.map((entry) => (
                    <tr key={entry.path}>
                      <th className="max-w-sm break-all px-4 py-3 font-medium text-foreground" scope="row">
                        {entry.path}
                      </th>
                      <td className="px-4 py-3 text-muted-foreground">{entry.file_type}</td>
                      <td className="px-4 py-3 text-muted-foreground">{entry.size_bytes.toLocaleString()} bytes</td>
                      <td className="break-all px-4 py-3 font-mono text-xs text-muted-foreground">
                        {entry.sha256}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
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