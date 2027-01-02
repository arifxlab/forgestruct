import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";

import { reconstructionApi, type ReconstructionJob } from "@/api/reconstruction";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

interface RunScope {
  projectId: string;
  sessionId: string;
  job: ReconstructionJob;
}

function label(value: string): string {
  return value.replaceAll("_", " ");
}

export function RunControls({ projectId, sessionId, job, basePath }: RunScope & { basePath: string }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const refresh = () => Promise.all(
    ["reconstruction-jobs", "reconstruction-job"]
      .map((key) => queryClient.invalidateQueries({ queryKey: [key, projectId, sessionId] }))
      .concat(queryClient.invalidateQueries({ queryKey: ["jobs"] })),
  );
  const cancel = useMutation({
    mutationFn: () => reconstructionApi.cancelJob(projectId, sessionId, job.id),
    // A refused cancellation usually means that the run ended first, so show its real state.
    onSettled: refresh,
  });
  const retry = useMutation({
    mutationFn: () => reconstructionApi.retryJob(projectId, sessionId, job.id),
    onSuccess: async (created) => {
      await refresh();
      navigate(`${basePath}/${encodeURIComponent(sessionId)}/jobs/${encodeURIComponent(created.id)}`);
    },
  });
  const error = cancel.error ?? retry.error;

  return (
    <div className="space-y-2">
      {(job.status === "queued" || job.status === "running") && (
        <Button
          disabled={cancel.isPending}
          onClick={() => {
            if (window.confirm("Cancel this run? Its work stops and it cannot be resumed.")) cancel.mutate();
          }}
          type="button"
          variant="outline"
        >
          {cancel.isPending ? "Canceling…" : "Cancel run"}
        </Button>
      )}
      {(job.status === "failed" || job.status === "canceled") && (
        <>
          <Button disabled={retry.isPending} onClick={() => retry.mutate()} type="button" variant="outline">
            {retry.isPending ? "Starting…" : "Retry as a new run"}
          </Button>
          <p className="text-xs text-muted-foreground">
            The new run uses the same source files and choices
            {job.ai_repair_enabled ? ", including permission for one AI-assisted repair" : ""}. This run keeps its record.
          </p>
        </>
      )}
      {error != null && <ErrorState error={error} />}
    </div>
  );
}

export function ValidationEvidence({ projectId, sessionId, job }: RunScope) {
  const refetchInterval = job.status === "queued" || job.status === "running" ? 5_000 : false;
  const results = useQuery({
    queryKey: ["reconstruction-validation-results", projectId, sessionId, job.id, job.status],
    queryFn: () => reconstructionApi.validationResults(projectId, sessionId, job.id),
    refetchInterval,
  });
  const repairs = useQuery({
    queryKey: ["reconstruction-repair-attempts", projectId, sessionId, job.id, job.status],
    queryFn: () => reconstructionApi.repairAttempts(projectId, sessionId, job.id),
    refetchInterval,
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Checks and repairs</CardTitle>
        <p className="text-sm text-muted-foreground">
          Every generated revision must pass its security, type and build checks before it is packaged. These checks do not
          compare how the original and the rebuilt project behave.
        </p>
      </CardHeader>
      <CardContent className="space-y-4">
        {results.isPending && <LoadingState label="Loading check results…" />}
        {results.isError && <ErrorState error={results.error} onRetry={() => void results.refetch()} />}
        {results.data?.length === 0 && <EmptyState>No check has finished yet.</EmptyState>}
        {results.data && results.data.length > 0 && (
          <ul aria-label="Check results" className="divide-y divide-border rounded-md border border-border">
            {results.data.map((result) => (
              <li className="min-w-0 space-y-1 p-3" key={result.id}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-sm font-medium">{label(result.profile)}</span>
                  <Badge variant={result.status === "succeeded" ? "success" : "warning"}>{label(result.status)}</Badge>
                </div>
                <p className="break-all font-mono text-xs text-muted-foreground">
                  Revision {result.generated_project_revision_id} · attempt {result.validation_attempt_number}
                </p>
                <Findings items={result.diagnostics} />
              </li>
            ))}
          </ul>
        )}
        {repairs.isError && <ErrorState error={repairs.error} onRetry={() => void repairs.refetch()} />}
        {repairs.data && repairs.data.length > 0 && (
          <ul aria-label="Repairs" className="divide-y divide-border rounded-md border border-border">
            {repairs.data.map((repair) => (
              <li className="min-w-0 space-y-1 p-3" key={repair.id}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-sm font-medium">Repair {repair.attempt_number} · {label(repair.reason_code)}</span>
                  <Badge variant="outline">{label(repair.status)}</Badge>
                </div>
                <Findings items={repair.triggering_findings} />
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function Findings({ items }: { items: string[] }) {
  if (items.length === 0) return null;
  return (
    <ul className="space-y-1 font-mono text-xs text-destructive">
      {items.map((item, index) => <li className="break-words [overflow-wrap:anywhere]" key={index}>{item}</li>)}
    </ul>
  );
}
