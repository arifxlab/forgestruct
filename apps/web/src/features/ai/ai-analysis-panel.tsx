import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "@/api/client";
import {
  aiApi,
  type AIAnalysis,
  type AIAnalysisKind,
  type AIAnalysisStatus,
} from "@/api/ai";
import type { FileAsset } from "@/api/files";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";

const analysisKinds: { value: AIAnalysisKind; label: string }[] = [
  { value: "file_intelligence", label: "Explain one file" },
  { value: "project_intelligence", label: "Explain project structure" },
  { value: "reconstruction_plan", label: "Suggest a reconstruction plan" },
];

const activeStatuses: AIAnalysisStatus[] = ["pending", "processing", "retry_wait"];

function label(value: string): string {
  return value.replaceAll("_", " ");
}

function PermissionDenied() {
  return (
    <p className="rounded-md border border-border bg-muted p-4 text-sm text-foreground" role="alert">
      You do not have permission to view AI analyses for this project.
    </p>
  );
}

function isForbidden(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403;
}

function EvidenceList({
  analysis,
  evidence,
}: {
  analysis: AIAnalysis;
  evidence: { source_file_id: string; label: string }[];
}) {
  const filenames = new Map(analysis.sources.map((source) => [source.file_id, source.filename]));
  return (
    <ul className="mt-2 space-y-1 text-sm text-muted-foreground">
      {evidence.map((item, index) => (
        <li key={`${item.source_file_id}:${item.label}:${index}`}>
          Evidence: {filenames.get(item.source_file_id) ?? "Selected source"} — {item.label}
        </li>
      ))}
    </ul>
  );
}

function AnalysisCard({ analysis }: { analysis: AIAnalysis }) {
  const filenameList = analysis.sources.map((source) => source.filename).join(", ");
  return (
    <article className="rounded-lg border border-border bg-card p-4" aria-label={`${label(analysis.analysis_type)} analysis`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="font-semibold text-foreground">{label(analysis.analysis_type)}</h3>
          <p className="mt-1 text-xs text-muted-foreground">Sources: {filenameList}</p>
        </div>
        <span className="rounded-full bg-muted px-2.5 py-1 text-xs font-medium capitalize text-foreground">
          {label(analysis.status)}
        </span>
      </div>

      {activeStatuses.includes(analysis.status) && (
        <p className="mt-3 text-sm text-muted-foreground" role="status">
          Attempt {analysis.attempt_count}; transient provider errors are retried by the worker.
        </p>
      )}
      {(analysis.status === "failed" || analysis.status === "needs_attention") && (
        <div className="mt-3 rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive" role="alert">
          <p>The analysis did not complete. Review the failure code below or contact a platform operator for assistance.</p>
          {analysis.last_error_code && <p className="mt-1 text-xs">Code: {analysis.last_error_code}</p>}
          <p className="mt-1 text-xs">Check the selected sources and provider configuration before submitting a new analysis.</p>
        </div>
      )}

      {analysis.result && (
        <div className="mt-4 space-y-4">
          <div>
            <h4 className="text-sm font-semibold">Summary</h4>
            <p className="mt-1 text-sm text-muted-foreground">{analysis.result.summary}</p>
          </div>
          {analysis.result.findings.length > 0 && (
            <section aria-label="Findings">
              <h4 className="text-sm font-semibold">Findings</h4>
              <ul className="mt-2 space-y-3">
                {analysis.result.findings.map((finding, index) => (
                  <li className="rounded-md bg-muted/50 p-3" key={`${finding.title}:${index}`}>
                    <p className="font-medium">{finding.title}</p>
                    <p className="mt-1 text-sm text-muted-foreground">{finding.details}</p>
                    <p className="mt-1 text-xs capitalize text-muted-foreground">
                      {label(finding.classification)} · {Math.round(finding.confidence * 100)}% confidence
                    </p>
                    <ul className="mt-2 space-y-1 text-sm text-muted-foreground">
                      {finding.evidence.map((item, evidenceIndex) => (
                        <li key={`${item.source_file_id}:${item.label}:${evidenceIndex}`}>
                          Evidence: {filenames(item.source_file_id, analysis)} — {item.label}
                        </li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {analysis.result.recommendations.length > 0 && (
            <section aria-label="Recommendations">
              <h4 className="text-sm font-semibold">Recommendations</h4>
              <ul className="mt-2 space-y-2">
                {analysis.result.recommendations.map((recommendation, index) => (
                  <li className="rounded-md border-l-2 border-primary/50 pl-3" key={`${recommendation.title}:${index}`}>
                    <p className="font-medium">{recommendation.title}</p>
                    <p className="mt-1 text-sm text-muted-foreground">{recommendation.details}</p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      Recommendation · {Math.round(recommendation.confidence * 100)}% confidence
                    </p>
                    <EvidenceList analysis={analysis} evidence={recommendation.evidence} />
                  </li>
                ))}
              </ul>
            </section>
          )}
          {analysis.result.limitations.length > 0 && (
            <section aria-label="Limitations">
              <h4 className="text-sm font-semibold">Limitations</h4>
              <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                {analysis.result.limitations.map((limitation, index) => <li key={`${limitation}:${index}`}>{limitation}</li>)}
              </ul>
            </section>
          )}
          <p className="text-xs text-muted-foreground">
            AI-generated analysis is advisory. Verify inferences before taking action.
            {analysis.provider && analysis.model ? ` Provider: ${analysis.provider} · ${analysis.model}` : ""}
          </p>
        </div>
      )}
    </article>
  );
}

function filenames(sourceId: string, analysis: AIAnalysis): string {
  return analysis.sources.find((source) => source.file_id === sourceId)?.filename ?? "Selected source";
}

export function AIAnalysisPanel({
  projectId,
  files,
  canWrite,
  filesLoading = false,
}: {
  projectId: string;
  files: FileAsset[];
  canWrite: boolean;
  filesLoading?: boolean;
}) {
  const queryClient = useQueryClient();
  const [analysisType, setAnalysisType] = useState<AIAnalysisKind>("project_intelligence");
  const [selectedFileIds, setSelectedFileIds] = useState<string[]>([]);
  const [selectedFileNames, setSelectedFileNames] = useState<Record<string, string>>({});
  const [idempotencyKey, setIdempotencyKey] = useState(() => crypto.randomUUID());
  const capabilities = useQuery({
    queryKey: ["ai-capabilities"],
    queryFn: aiApi.capabilities,
    retry: false,
  });
  const analyses = useQuery({
    queryKey: ["ai-analyses", projectId],
    queryFn: () => aiApi.list(projectId),
    enabled: Boolean(projectId),
    retry: false,
    refetchInterval: (query) => query.state.data?.items.some((item) =>
      activeStatuses.includes(item.status)) ? 2500 : false,
  });
  const submit = useMutation({
    mutationFn: ({ key, ...request }: {
      analysis_type: AIAnalysisKind;
      source_file_ids: string[];
      key: string;
    }) => aiApi.submit(projectId, request, key),
    onSuccess: async () => {
      setIdempotencyKey(crypto.randomUUID());
      await queryClient.invalidateQueries({ queryKey: ["ai-analyses", projectId] });
    },
  });
  const availableFiles = files.filter((file) => file.status === "available");
  const providerAvailable = capabilities.data?.available === true;
  const selectedCountValid = analysisType !== "file_intelligence" || selectedFileIds.length === 1;

  if (capabilities.isPending) return <LoadingState label="Checking AI analysis availability…" />;
  if (capabilities.isError && isForbidden(capabilities.error)) return <PermissionDenied />;
  if (capabilities.isError) {
    return <ErrorState error={capabilities.error} onRetry={() => void capabilities.refetch()} />;
  }

  return (
    <section className="space-y-4 rounded-lg border border-border bg-muted/40 p-5" aria-labelledby="ai-analysis-heading">
      <div>
        <h2 className="text-lg font-semibold" id="ai-analysis-heading">AI file and project intelligence</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Uses bounded, deterministic extraction evidence. Uploaded content is treated as untrusted data; results are advisory.
        </p>
      </div>

      {!providerAvailable && (
        <p className="rounded-md border border-border bg-muted p-3 text-sm text-muted-foreground" role="status">
          {capabilities.data.status === "disabled"
            ? "AI analysis is disabled. Deterministic file processing remains available."
            : "AI analysis is currently unavailable. Provider credentials or service configuration may be missing."}
        </p>
      )}

      {canWrite && providerAvailable && (
        <form
          className="space-y-3 rounded-md border border-border bg-card p-4"
          onSubmit={(event) => {
            event.preventDefault();
            submit.mutate({
              analysis_type: analysisType,
              source_file_ids: selectedFileIds,
              key: idempotencyKey,
            });
          }}
        >
          <label className="block space-y-1 text-sm font-medium" htmlFor="ai-analysis-type">
            <span>Analysis type</span>
            <select
              className="block min-h-10 w-full rounded-md border border-input bg-background px-3 text-foreground focus-visible:ring-2 focus-visible:ring-ring"
              id="ai-analysis-type"
              onChange={(event) => setAnalysisType(event.target.value as AIAnalysisKind)}
              value={analysisType}
            >
              {analysisKinds.map((kind) => <option key={kind.value} value={kind.value}>{kind.label}</option>)}
            </select>
          </label>
          {filesLoading ? <LoadingState label="Loading project files…" /> : availableFiles.length === 0 ? (
            <EmptyState>Register available project files before requesting an AI analysis.</EmptyState>
          ) : (
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium">Select source files</legend>
              {availableFiles.map((file) => (
                <label className="flex items-center gap-2 text-sm" key={file.id}>
                  <input
                    checked={selectedFileIds.includes(file.id)}
                    disabled={
                      !selectedFileIds.includes(file.id)
                      && selectedFileIds.length >= capabilities.data.max_files_per_analysis
                    }
                    onChange={(event) => {
                      if (event.target.checked) {
                        setSelectedFileIds((current) => current.includes(file.id)
                          ? current
                          : [...current, file.id]);
                        setSelectedFileNames((current) => ({
                          ...current,
                          [file.id]: file.original_filename,
                        }));
                      } else {
                        setSelectedFileIds((current) => current.filter((id) => id !== file.id));
                        setSelectedFileNames((current) => {
                          const next = { ...current };
                          delete next[file.id];
                          return next;
                        });
                      }
                    }}
                    type="checkbox"
                    value={file.id}
                  />
                  <span>{file.original_filename}</span>
                </label>
              ))}
            </fieldset>
          )}
          {selectedFileIds.length > 0 && (
            <section aria-label="Selected sources" className="space-y-1">
              <h3 className="text-sm font-medium">Selected sources</h3>
              <ul className="space-y-1">
                {selectedFileIds.map((fileId) => (
                  <li className="flex items-center justify-between gap-2 text-sm" key={fileId}>
                    <span>{selectedFileNames[fileId] ?? "Selected project file"}</span>
                    <button
                      className="text-xs underline"
                      onClick={() => {
                        setSelectedFileIds((current) => current.filter((id) => id !== fileId));
                        setSelectedFileNames((current) => {
                          const next = { ...current };
                          delete next[fileId];
                          return next;
                        });
                      }}
                      type="button"
                    >
                      Remove
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {selectedFileIds.length >= capabilities.data.max_files_per_analysis && (
            <p className="text-xs text-muted-foreground">
              This request is limited to {capabilities.data.max_files_per_analysis} selected files.
            </p>
          )}
          <Button
            disabled={!providerAvailable || selectedFileIds.length === 0 || !selectedCountValid || submit.isPending}
            type="submit"
          >
            {submit.isPending ? "Submitting…" : "Request analysis"}
          </Button>
          {analysisType === "file_intelligence" && selectedFileIds.length !== 1 && (
            <p className="text-xs text-muted-foreground">File explanation requires exactly one selected source.</p>
          )}
          {submit.isError && (
            <div className="space-y-2" role="alert">
              <p className="text-sm text-destructive">
                {submit.error instanceof ApiError ? submit.error.message : "The analysis request could not be submitted."}
              </p>
              <Button
                onClick={() => submit.mutate(submit.variables!)}
                type="button"
                variant="outline"
              >
                Retry same request
              </Button>
            </div>
          )}
        </form>
      )}
      {!canWrite && (
        <p className="rounded-md bg-muted p-3 text-sm text-muted-foreground" role="status">
          This project is read only for your account. Existing analyses remain visible.
        </p>
      )}

      <section aria-labelledby="ai-analysis-results-heading" className="space-y-3">
        <h3 className="font-semibold" id="ai-analysis-results-heading">Project analyses</h3>
        {analyses.isPending ? <LoadingState label="Loading project analyses…" /> : analyses.isError ? (
          isForbidden(analyses.error)
            ? <PermissionDenied />
            : <ErrorState error={analyses.error} onRetry={() => void analyses.refetch()} />
        ) : analyses.data.items.length === 0 ? (
          <EmptyState>No AI analyses have been requested for this project.</EmptyState>
        ) : (
          <ul className="space-y-3">
            {analyses.data.items.map((analysis) => (
              <li key={analysis.id}><AnalysisCard analysis={analysis} /></li>
            ))}
          </ul>
        )}
      </section>
    </section>
  );
}