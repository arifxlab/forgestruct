import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import {
  transformationsApi,
  type TransformationCapability,
} from "@/api/transformations";
import { ErrorState } from "@/components/feedback";
import { Button } from "@/components/ui/button";

interface RegisteredTransformationActionProps {
  capability: TransformationCapability;
  fileAssetId: string;
  projectId: string;
  workspaceId: string;
}

export function RegisteredTransformationAction({
  capability,
  fileAssetId,
  projectId,
  workspaceId,
}: RegisteredTransformationActionProps) {
  const navigate = useNavigate();
  const [encoding, setEncoding] = useState<"utf-8" | "utf-8-sig">("utf-8-sig");
  const [delimiter, setDelimiter] = useState(",");
  const [hasHeader, setHasHeader] = useState(true);
  const hasCsvInput = capability.source_format === "csv";
  const hasJsonInput = capability.source_format === "json";
  const supportsHeader = capability.identifier === "csv-to-html";
  const validDelimiter = delimiter.length === 1 && !['"', "\r", "\n", "\x00"].includes(delimiter);
  const transformation = useMutation({
    mutationFn: ({
      idempotencyKey,
      options,
    }: {
      idempotencyKey: string;
      options: Record<string, string | boolean>;
    }) =>
      transformationsApi.createRegistered(
        fileAssetId,
        {
          transformation_identifier: capability.identifier,
          worksheet_id: null,
          options,
        },
        idempotencyKey,
      ),
    onSuccess: (response) => {
      navigate(
        `/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/transformations/${response.id}`,
      );
    },
  });

  function startTransformation() {
    if (!validDelimiter) {
      return;
    }
    const options: Record<string, string | boolean> = {};
    if (hasCsvInput || hasJsonInput) {
      options.encoding = encoding;
    }
    if (hasCsvInput) {
      options.delimiter = delimiter;
    }
    if (supportsHeader) {
      options.has_header = hasHeader;
    }
    transformation.mutate({ idempotencyKey: crypto.randomUUID(), options });
  }

  function retryTransformation() {
    if (transformation.variables) {
      transformation.mutate(transformation.variables);
    }
  }

  return (
    <div className="space-y-3">
      {(hasCsvInput || hasJsonInput) && (
        <label
          className="block max-w-sm space-y-1 text-sm font-medium"
          htmlFor={`registered-${capability.identifier}-encoding`}
        >
          Encoding
          <select
            className="h-10 w-full rounded-md border border-slate-300 bg-white px-3"
            id={`registered-${capability.identifier}-encoding`}
            onChange={(event) => setEncoding(event.target.value as "utf-8" | "utf-8-sig")}
            value={encoding}
          >
            <option value="utf-8-sig">UTF-8 (BOM-aware)</option>
            <option value="utf-8">UTF-8</option>
          </select>
        </label>
      )}
      {hasCsvInput && (
        <label
          className="block max-w-sm space-y-1 text-sm font-medium"
          htmlFor={`registered-${capability.identifier}-delimiter`}
        >
          Delimiter
          <input
            aria-invalid={!validDelimiter}
            className="h-10 w-full rounded-md border border-slate-300 px-3"
            id={`registered-${capability.identifier}-delimiter`}
            maxLength={1}
            onChange={(event) => setDelimiter(event.target.value)}
            value={delimiter}
          />
        </label>
      )}
      {supportsHeader && (
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input
            checked={hasHeader}
            onChange={(event) => setHasHeader(event.target.checked)}
            type="checkbox"
          />
          First CSV row contains headers
        </label>
      )}
      {!validDelimiter && hasCsvInput && (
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
          : `Transform to ${capability.target_format.toUpperCase()}`}
      </Button>
      {transformation.isError && (
        <ErrorState error={transformation.error} onRetry={retryTransformation} />
      )}
    </div>
  );
}