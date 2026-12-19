import { Link } from "react-router-dom";

export interface ExtractionProvenance {
  processing_operation_id: string | null;
  source_sha256: string | null;
  extractor_version: string;
  created_at: string;
}

export function ExtractionProvenanceSummary({
  extraction,
  workspaceId,
  projectId,
  fileAssetId,
}: {
  extraction: ExtractionProvenance;
  workspaceId: string;
  projectId: string;
  fileAssetId: string;
}) {
  return (
    <dl className="grid gap-3 rounded-lg border border-border bg-card p-5 text-sm sm:grid-cols-2">
      <div>
        <dt className="text-muted-foreground">Extractor version</dt>
        <dd className="font-medium">{extraction.extractor_version}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground">Extracted</dt>
        <dd><time dateTime={extraction.created_at}>{new Date(extraction.created_at).toLocaleString()}</time></dd>
      </div>
      <div>
        <dt className="text-muted-foreground">Source SHA-256</dt>
        <dd className="break-all font-mono text-xs">{extraction.source_sha256 ?? "Not recorded"}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground">Processing operation</dt>
        <dd>
          {extraction.processing_operation_id ? (
            <Link
              className="font-medium text-primary underline-offset-4 hover:underline"
              to={`/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/operations/${extraction.processing_operation_id}`}
            >
              {extraction.processing_operation_id}
            </Link>
          ) : (
            "Legacy extraction"
          )}
        </dd>
      </div>
    </dl>
  );
}
