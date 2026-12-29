import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import {
  REGISTRATION_PAGE_SIZE,
  registrationsApi,
  type RegistrationScope,
  type RegistrationStatus,
} from "@/api/registrations";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  describeFormat,
  describeScan,
  label,
  registrationGuidance,
} from "@/features/files/inspection";
import { RegistrationActions } from "@/features/files/registration-actions";
import { getOperationPollInterval } from "@/features/processing/polling";

const VIEWS: Record<string, { name: string; statuses: RegistrationStatus[] }> = {
  all: { name: "All", statuses: [] },
  active: { name: "In progress", statuses: ["pending", "processing", "retry_wait"] },
  stopped: { name: "Needs attention", statuses: ["needs_attention", "failed"] },
  quarantined: { name: "Quarantined", statuses: ["quarantined"] },
  completed: { name: "Completed", statuses: ["completed"] },
  discarded: { name: "Discarded", statuses: ["discarded"] },
};

function statusVariant(status: RegistrationStatus) {
  if (status === "completed") return "success";
  return ["needs_attention", "failed", "quarantined"].includes(status) ? "warning" : "secondary";
}

interface RegistrationListProps {
  scope: RegistrationScope;
  /** Needed for links to a registration's own page; operators have no workspace route. */
  workspaceId?: string;
  batchId?: string;
  canWrite: boolean;
  canManageQuarantine: boolean;
  initialView?: keyof typeof VIEWS;
}

export function RegistrationList({
  scope,
  workspaceId,
  batchId,
  canWrite,
  canManageQuarantine,
  initialView = "all",
}: RegistrationListProps) {
  const [view, setView] = useState(initialView);
  const [offset, setOffset] = useState(0);
  const registrations = useQuery({
    queryKey: ["registrations", scope, batchId ?? null, view, offset],
    queryFn: () => registrationsApi.list(scope, {
      statuses: VIEWS[view]?.statuses,
      batchId,
      offset,
    }),
    refetchInterval: (query) => {
      const active = query.state.data?.items.find((item) => getOperationPollInterval(item.status));
      return getOperationPollInterval(active?.status);
    },
  });
  const page = registrations.data;

  return (
    <div className="space-y-4">
      <label className="block space-y-1 text-sm">
        <span className="block font-medium">Show</span>
        <select
          className="min-h-10 rounded-md border border-input bg-background px-3 text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          onChange={(event) => {
            setView(event.target.value);
            setOffset(0);
          }}
          value={view}
        >
          {Object.entries(VIEWS).map(([key, { name }]) => <option key={key} value={key}>{name}</option>)}
        </select>
      </label>
      {registrations.isPending && <LoadingState label="Loading registrations…" />}
      {registrations.isError && (
        <ErrorState error={registrations.error} onRetry={registrations.refetch} />
      )}
      {page?.items.length === 0 && <EmptyState>No registrations match this view.</EmptyState>}
      {page && page.items.length > 0 && (
        <>
          <ul aria-label="File registrations" className="divide-y divide-border rounded-lg border border-border bg-card">
            {page.items.map((item) => {
              const guidance = registrationGuidance(item.last_error_code);
              const name = item.relative_path ?? item.original_filename;
              return (
                <li className="space-y-2 p-4" key={item.id}>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    {workspaceId ? (
                      <Link
                        className="break-all font-medium text-primary underline-offset-4 hover:underline"
                        to={`/workspaces/${workspaceId}/projects/${item.project_id}/registrations/${item.id}`}
                      >
                        {name}
                      </Link>
                    ) : <span className="break-all font-medium">{name}</span>}
                    <Badge className="capitalize" variant={statusVariant(item.status)}>
                      {label(item.status)}
                    </Badge>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {item.size_bytes.toLocaleString()} bytes · {describeFormat(item)} · {describeScan(item)} · Attempt {item.attempt_count}
                    {scope === "platform" && ` · Project ${item.project_id}`}
                  </p>
                  {item.last_error_code && !["completed", "discarded"].includes(item.status) && (
                    <p className="text-sm text-destructive">
                      {guidance ?? `Failure code: ${item.last_error_code}`}
                    </p>
                  )}
                  <RegistrationActions
                    canManageQuarantine={canManageQuarantine}
                    canWrite={canWrite}
                    registration={item}
                    scope={scope}
                  />
                </li>
              );
            })}
          </ul>
          <nav aria-label="Registration pages" className="flex items-center justify-between gap-3">
            <Button
              disabled={offset === 0 || registrations.isFetching}
              onClick={() => setOffset(Math.max(0, offset - REGISTRATION_PAGE_SIZE))}
              type="button"
              variant="outline"
            >
              Previous
            </Button>
            <p aria-live="polite" className="text-sm text-muted-foreground">
              {offset + 1}–{offset + page.items.length} of {page.total}
            </p>
            <Button
              disabled={offset + page.items.length >= page.total || registrations.isFetching}
              onClick={() => setOffset(offset + REGISTRATION_PAGE_SIZE)}
              type="button"
              variant="outline"
            >
              Next
            </Button>
          </nav>
        </>
      )}
    </div>
  );
}
