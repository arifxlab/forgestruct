import { useMutation } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";

import { transformationsApi } from "@/api/transformations";
import { ErrorState } from "@/components/feedback";
import { Button } from "@/components/ui/button";

interface CsvExportActionProps {
  workspaceId: string;
  projectId: string;
  fileAssetId: string;
  worksheetId: string;
}

export function CsvExportAction({
  workspaceId,
  projectId,
  fileAssetId,
  worksheetId,
}: CsvExportActionProps) {
  const navigate = useNavigate();
  const transformation = useMutation({
    mutationFn: ({ idempotencyKey }: { idempotencyKey: string }) =>
      transformationsApi.create(fileAssetId, worksheetId, idempotencyKey),
    onSuccess: (response) => {
      navigate(
        `/workspaces/${workspaceId}/projects/${projectId}/files/${fileAssetId}/transformations/${response.id}`,
      );
    },
  });

  function startTransformation() {
    transformation.mutate({ idempotencyKey: crypto.randomUUID() });
  }

  function retryTransformation() {
    if (transformation.variables) {
      transformation.mutate(transformation.variables);
    }
  }

  return (
    <div className="space-y-3">
      <Button disabled={transformation.isPending || transformation.isError} onClick={startTransformation} type="button">
        {transformation.isPending ? "Starting CSV export…" : "Export worksheet to CSV"}
      </Button>
      {transformation.isError && (
        <ErrorState error={transformation.error} onRetry={retryTransformation} />
      )}
    </div>
  );
}