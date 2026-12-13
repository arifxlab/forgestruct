import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { transformationsApi, type TransformationCapability } from "@/api/transformations";
import { ErrorState } from "@/components/feedback";
import { Button } from "@/components/ui/button";

interface CsvJsonTransformationActionProps {
  capability: TransformationCapability;
  fileAssetId: string;
  projectId: string;
  workspaceId: string;
}

export function CsvJsonTransformationAction({
  capability,
  fileAssetId,
  projectId,
  workspaceId,
}: CsvJsonTransformationActionProps) {
  const navigate = useNavigate();
  const [encoding, setEncoding] = useState<"utf-8" | "utf-8-sig">("utf-8-sig");
  const [delimiter, setDelimiter] = useState(",");
  const [hasHeader, setHasHeader] = useState(true);
  const validDelimiter = delimiter.length === 1 && !['"', "\r", "\n", "\x00"].includes(delimiter);
  const transformation = useMutation({
    mutationFn: ({
      idempotencyKey,
      options,
    }: {
      idempotencyKey: string;
      options: { encoding: "utf-8" | "utf-8-sig"; delimiter: string; has_header: boolean };
    }) =>
      transformationsApi.createCsvJson(
        fileAssetId,
        options,
        idempotencyKey,
      ),
    onSuccess: (response) => {
      navigate(
        `/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/csv-json-transformations/${response.id}`,
      );
    },
  });

  function startTransformation() {
    if (validDelimiter) {
      transformation.mutate({
        idempotencyKey: crypto.randomUUID(),
        options: { encoding, delimiter, has_header: hasHeader },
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
        <label className="space-y-1 text-sm font-medium" htmlFor="csv-json-encoding">
          Encoding
          <select
            className="h-10 w-full rounded-md border border-slate-300 bg-white px-3"
            id="csv-json-encoding"
            onChange={(event) => setEncoding(event.target.value as "utf-8" | "utf-8-sig")}
            value={encoding}
          >
            <option value="utf-8-sig">UTF-8 (BOM-aware)</option>
            <option value="utf-8">UTF-8</option>
          </select>
        </label>
        <label className="space-y-1 text-sm font-medium" htmlFor="csv-json-delimiter">
          Delimiter
          <input
            aria-invalid={!validDelimiter}
            className="h-10 w-full rounded-md border border-slate-300 px-3"
            id="csv-json-delimiter"
            maxLength={1}
            onChange={(event) => setDelimiter(event.target.value)}
            value={delimiter}
          />
        </label>
      </div>
      <label className="flex items-center gap-2 text-sm text-slate-700">
        <input
          checked={hasHeader}
          onChange={(event) => setHasHeader(event.target.checked)}
          type="checkbox"
        />
        First row contains column headers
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
          : `Convert CSV to ${capability.target_format.toUpperCase()}`}
      </Button>
      {transformation.isError && (
        <ErrorState error={transformation.error} onRetry={retryTransformation} />
      )}
    </div>
  );
}