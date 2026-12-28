import { useQuery } from "@tanstack/react-query";

import { storageFindingsApi } from "@/api/registrations";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { label } from "@/features/files/inspection";
import { RegistrationList } from "@/features/files/registration-list";

export function RegistrationOperationsCard() {
  return (
    <Card>
      <CardHeader><CardTitle>File registrations</CardTitle></CardHeader>
      <CardContent>
        <RegistrationList canManageQuarantine canWrite initialView="stopped" scope="platform" />
      </CardContent>
    </Card>
  );
}

export function StorageFindingsCard() {
  const findings = useQuery({
    queryKey: ["storage-findings"],
    queryFn: () => storageFindingsApi.list(),
    refetchInterval: 60_000,
  });
  const run = findings.data?.last_run;

  return (
    <Card>
      <CardHeader><CardTitle>Storage consistency</CardTitle></CardHeader>
      <CardContent className="space-y-3 text-sm">
        {findings.isPending && <LoadingState label="Loading storage findings…" />}
        {findings.isError && <ErrorState error={findings.error} onRetry={findings.refetch} />}
        {findings.data && (
          <p className="text-muted-foreground">
            {run
              ? `Last check ${new Date(run.finished_at).toLocaleString()}: ${run.recognized_objects} stored objects, ${run.missing_objects} missing, ${run.cleanup_failures} failed deletions.`
              : "Storage has never been checked. Run the storage reconciliation service."}
          </p>
        )}
        {findings.data?.items.length === 0 && run && (
          <EmptyState>No missing files and no failed deletions.</EmptyState>
        )}
        {findings.data && findings.data.items.length > 0 && (
          <>
            <ul aria-label="Storage findings" className="divide-y divide-border">
              {findings.data.items.map((finding) => (
                <li className="space-y-1 py-3" key={finding.id}>
                  <p className="font-medium text-destructive">
                    {finding.kind === "missing_object" ? "Missing file" : "Deletion failed"} · {label(finding.object_kind)}
                  </p>
                  <p className="break-all font-mono text-xs">{finding.object_key}</p>
                  <p className="text-xs text-muted-foreground">
                    Found {finding.occurrence_count} times since {new Date(finding.first_detected_at).toLocaleString()}
                    {finding.file_asset_id && ` · File ${finding.file_asset_id}`}
                    {finding.project_id && ` · Project ${finding.project_id}`}
                  </p>
                </li>
              ))}
            </ul>
            <p className="text-xs text-muted-foreground">
              Showing {findings.data.items.length} of {findings.data.total}. Nothing is repaired automatically; see the operations guide.
            </p>
          </>
        )}
      </CardContent>
    </Card>
  );
}
