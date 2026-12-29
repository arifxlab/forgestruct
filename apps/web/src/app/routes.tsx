import { lazy } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { AppShell } from "@/app/app-shell";
import { ProtectedRoute } from "@/auth/protected-route";
import { LoginPage } from "@/features/login/login-page";

const ProjectFilesPage = lazy(() => import("@/features/files/project-files-page").then((module) => ({ default: module.ProjectFilesPage })));
const FilesHomePage = lazy(() => import("@/features/files/files-home-page").then((module) => ({ default: module.FilesHomePage })));
const FileActivityPage = lazy(() => import("@/features/files/file-activity-page").then((module) => ({ default: module.FileActivityPage })));
const ExtractionResultsPage = lazy(() => import("@/features/files/extraction-results-page").then((module) => ({ default: module.ExtractionResultsPage })));
const FilePurgeStatusPage = lazy(() => import("@/features/files/file-purge-status-page").then((module) => ({ default: module.FilePurgeStatusPage })));
const ProjectInventoryPage = lazy(() => import("@/features/files/project-inventory-page").then((module) => ({ default: module.ProjectInventoryPage })));
const RegistrationStatusPage = lazy(() => import("@/features/files/registration-status-page").then((module) => ({ default: module.RegistrationStatusPage })));
const RegistrationsPage = lazy(() => import("@/features/files/registrations-page").then((module) => ({ default: module.RegistrationsPage })));
const BatchPage = lazy(() => import("@/features/files/batch-page").then((module) => ({ default: module.BatchPage })));
const TransformationStatusPage = lazy(() => import("@/features/csv-export/transformation-status-page").then((module) => ({ default: module.TransformationStatusPage })));
const CsvJsonTransformationStatusPage = lazy(() => import("@/features/csv-export/csv-json-transformation-status-page").then((module) => ({ default: module.CsvJsonTransformationStatusPage })));
const JsonCsvTransformationStatusPage = lazy(() => import("@/features/csv-export/json-csv-transformation-status-page").then((module) => ({ default: module.JsonCsvTransformationStatusPage })));
const JsonTransformationPage = lazy(() => import("@/features/files/json-transformation-page").then((module) => ({ default: module.JsonTransformationPage })));
const FileTransformationDiscoveryPage = lazy(() => import("@/features/files/file-transformation-discovery-page").then((module) => ({ default: module.FileTransformationDiscoveryPage })));
const ProcessingStatusPage = lazy(() => import("@/features/processing/processing-status-page").then((module) => ({ default: module.ProcessingStatusPage })));
const WorkspaceProjectsPage = lazy(() => import("@/features/projects/workspace-projects-page").then((module) => ({ default: module.WorkspaceProjectsPage })));
const ProjectDetailsPage = lazy(() => import("@/features/projects/project-details-page").then((module) => ({ default: module.ProjectDetailsPage })));
const WorkspaceListPage = lazy(() => import("@/features/workspaces/workspace-list-page").then((module) => ({ default: module.WorkspaceListPage })));
const OperationsDashboardPage = lazy(() => import("@/features/operations/operations-dashboard-page").then((module) => ({ default: module.OperationsDashboardPage })));
const OverviewDashboardPage = lazy(() => import("@/features/overview/overview-dashboard-page").then((module) => ({ default: module.OverviewDashboardPage })));
const ReconstructionPage = lazy(() => import("@/features/reconstruction/reconstruction-page").then((module) => ({ default: module.ReconstructionPage })));
const JobsPage = lazy(() => import("@/features/jobs/jobs-page").then((module) => ({ default: module.JobsPage })));
const ProcessingOperationPage = lazy(() => import("@/features/jobs/processing-operation-page").then((module) => ({ default: module.ProcessingOperationPage })));
const SettingsPage = lazy(() => import("@/features/settings/settings-page").then((module) => ({ default: module.SettingsPage })));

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
        <Route path="/files" element={<FilesHomePage />} />
        <Route path="/reconstruction" element={<ReconstructionPage />} />
        <Route path="/jobs" element={<JobsPage />} />
        <Route path="/jobs/:operationId" element={<ProcessingOperationPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/operations" element={<OperationsDashboardPage />} />
        <Route path="/workspaces/:workspaceId/projects" element={<WorkspaceProjectsPage />} />
        <Route path="/workspaces/:workspaceId/projects/:projectId" element={<ProjectDetailsPage />} />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/reconstruction"
          element={<ReconstructionPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/reconstruction/:reconstructionProjectId"
          element={<ReconstructionPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/reconstruction/:reconstructionProjectId/jobs/:jobId"
          element={<ReconstructionPage />}
        />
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
          path="/workspaces/:workspaceId/projects/:projectId/registrations"
          element={<RegistrationsPage />}
        />
        <Route
          path="/workspaces/:workspaceId/projects/:projectId/batches/:batchId"
          element={<BatchPage />}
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