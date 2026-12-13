import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { transformationsApi, type TransformationCapability } from "@/api/transformations";
import { ErrorState } from "@/components/feedback";
import { Button } from "@/components/ui/button";

interface JsonCsvTransformationActionProps {
  capability: TransformationCapability;
  fileAssetId: string;
  projectId: string;
  workspaceId: string;
}

export function JsonCsvTransformationAction({
  capability,
  fileAssetId,
  projectId,
  workspaceId,
}: JsonCsvTransformationActionProps) {
  const navigate = useNavigate();
  const [encoding, setEncoding] = useState<"utf-8" | "utf-8-sig">("utf-8-sig");
  const [delimiter, setDelimiter] = useState(",");
  const [includeHeader, setIncludeHeader] = useState(true);
  const validDelimiter = delimiter.length === 1 && !['"', "\r", "\n", "\x00"].includes(delimiter);
  const transformation = useMutation({
    mutationFn: ({
      idempotencyKey,
      options,
    }: {
      idempotencyKey: string;
      options: { encoding: "utf-8" | "utf-8-sig"; delimiter: string; include_header: boolean };
    }) => transformationsApi.createJsonCsv(fileAssetId, options, idempotencyKey),
    onSuccess: (response) => {
      navigate(
        `/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/json-csv-transformations/${response.id}`,
      );
    },
  });

  function startTransformation() {
    if (validDelimiter) {
      transformation.mutate({
        idempotencyKey: crypto.randomUUID(),
        options: { encoding, delimiter, include_header: includeHeader },
      });
    }
  }

  function retryTransformation() {
    if (transformation.variables) {
      transformation.mutate(transformation.variables);
    }
  }

  return (
    <div className="space-y-3">
      <div className="grid max-w-xl gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-sm font-medium" htmlFor="json-csv-encoding">
          Encoding
          <select
            className="h-10 w-full rounded-md border border-slate-300 bg-white px-3"
            id="json-csv-encoding"
            onChange={(event) => setEncoding(event.target.value as "utf-8" | "utf-8-sig")}
            value={encoding}
          >
            <option value="utf-8-sig">UTF-8 (BOM-aware)</option>
            <option value="utf-8">UTF-8</option>
          </select>
        </label>
        <label className="space-y-1 text-sm font-medium" htmlFor="json-csv-delimiter">
          Delimiter
          <input
            aria-invalid={!validDelimiter}
            className="h-10 w-full rounded-md border border-slate-300 px-3"
            id="json-csv-delimiter"
            maxLength={1}
            onChange={(event) => setDelimiter(event.target.value)}
            value={delimiter}
          />
        </label>
      </div>
      <label className="flex items-center gap-2 text-sm text-slate-700">
        <input
          checked={includeHeader}
          onChange={(event) => setIncludeHeader(event.target.checked)}
          type="checkbox"
        />
        Include a header row
      </label>
      {!validDelimiter && (
        <p className="text-sm text-red-700" role="alert">
          Choose one delimiter character other than a quote or line break.
        </p>
      )}
      <Button
        disabled={!validDelimiter || transformation.isPending || transformation.isError}
        onClick={startTransformation}
        type="button"
      >
        {transformation.isPending
          ? `Starting ${capability.target_format.toUpperCase()} transformation…`
          : `Convert JSON to ${capability.target_format.toUpperCase()}`}
      </Button>
      {transformation.isError && (
        <ErrorState error={transformation.error} onRetry={retryTransformation} />
      )}
    </div>
  );
}