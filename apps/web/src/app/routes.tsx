import { Navigate, Route, Routes } from "react-router-dom";

import { AppShell } from "@/app/app-shell";
import { ProtectedRoute } from "@/auth/protected-route";
import { ProjectFilesPage } from "@/features/files/project-files-page";
import { FileActivityPage } from "@/features/files/file-activity-page";
import { ExtractionResultsPage } from "@/features/files/extraction-results-page";
import { FilePurgeStatusPage } from "@/features/files/file-purge-status-page";
import { ProjectInventoryPage } from "@/features/files/project-inventory-page";
import { RegistrationStatusPage } from "@/features/files/registration-status-page";
import { TransformationStatusPage } from "@/features/csv-export/transformation-status-page";
import { CsvJsonTransformationStatusPage } from "@/features/csv-export/csv-json-transformation-status-page";
import { JsonCsvTransformationStatusPage } from "@/features/csv-export/json-csv-transformation-status-page";
import { JsonTransformationPage } from "@/features/files/json-transformation-page";
import { FileTransformationDiscoveryPage } from "@/features/files/file-transformation-discovery-page";
import { LoginPage } from "@/features/login/login-page";
import { ProcessingStatusPage } from "@/features/processing/processing-status-page";
import { WorkspaceProjectsPage } from "@/features/projects/workspace-projects-page";
import { WorkspaceListPage } from "@/features/workspaces/workspace-list-page";
import { OperationsDashboardPage } from "@/features/operations/operations-dashboard-page";
import { OverviewDashboardPage } from "@/features/overview/overview-dashboard-page";

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        element={
          <ProtectedRoute>
            <AppShell />
          </ProtectedRoute>
        }
      >
        <Route path="/" element={<OverviewDashboardPage />} />
        <Route path="/projects" element={<WorkspaceListPage />} />
        <Route path="/operations" element={<OperationsDashboardPage />} />
        <Route path="/workspaces/:workspaceId/projects" element={<WorkspaceProjectsPage />} />
        <Route path="/workspaces/:workspaceId/projects/:projectId/files" element={<ProjectFilesPage />} />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/transformation-capabilities"
          element={<FileTransformationDiscoveryPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/json-transformations"
          element={<JsonTransformationPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/file-purges/:operationId"
          element={<FilePurgeStatusPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/activity"
          element={<FileActivityPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/registrations/:operationId"
          element={<RegistrationStatusPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/operations/:operationId"
          element={<ProcessingStatusPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/project-inventory/:operationId"
          element={<ProjectInventoryPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/extractions/:kind"
          element={<ExtractionResultsPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/transformations/:transformationId"
          element={<TransformationStatusPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/csv-json-transformations/:transformationId"
          element={<CsvJsonTransformationStatusPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/json-csv-transformations/:transformationId"
          element={<JsonCsvTransformationStatusPage />}
        />
      </Route>
      <Route element={import.meta.env.DEV ? <AppShell /> : <Navigate to="/login" replace />}>
        <Route path="/__design-preview" element={<OverviewDashboardPage presentationMode />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}