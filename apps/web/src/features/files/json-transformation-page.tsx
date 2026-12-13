import { Link, useParams } from "react-router-dom";

import { LoadingState } from "@/components/feedback";
import { TransformationCapabilityDiscovery } from "@/features/csv-export/transformation-capability-discovery";
import { useProjectAccess } from "@/features/projects/use-project-access";

export function JsonTransformationPage() {
  const { workspaceId = "", projectId = "", fileAssetId = "" } = useParams();
  const access = useProjectAccess(workspaceId, projectId);

  return (
    <section className="mx-auto max-w-3xl space-y-5">
      <Link
        className="text-sm font-medium text-slate-700 underline-offset-4 hover:underline"
        to={`/workspaces/${workspaceId}/projects/${projectId}/files`}
      >
        Back to project files
      </Link>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">JSON transformations</h1>
        <p className="mt-1 break-all text-sm text-slate-600">File: {fileAssetId}</p>
      </div>
      {access.isLoading && <LoadingState label="Checking project access…" />}
      {access.hasError && (
        <p className="text-sm text-red-800" role="alert">
          Project access could not be loaded. Refresh the page and try again.
        </p>
      )}
      {access.project && (
        <TransformationCapabilityDiscovery
          canWrite={access.canWrite}
          fileAssetId={fileAssetId}
          isArchived={access.isArchived}
          isViewer={access.isViewer}
          projectId={projectId}
          sourceFormat="json"
          workspaceId={workspaceId}
        />
      )}
    </section>
  );
}