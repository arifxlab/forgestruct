export interface paths {
    "/health/live": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Liveness Check
         * @description Confirm that the API process is running.
         */
        get: operations["liveness_check_health_live_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/health/ready": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Readiness Check
         * @description Verify that required infrastructure dependencies are reachable.
         */
        get: operations["readiness_check_health_ready_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/health/workers": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Worker Health Check
         * @description Report database-backed worker availability separately from API readiness.
         */
        get: operations["worker_health_check_health_workers_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/health/metrics": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Metrics Snapshot
         * @description Return the complete backlog and rolling-window aggregates to platform operators.
         */
        get: operations["metrics_snapshot_health_metrics_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/health/metrics/prometheus": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Prometheus Metrics Snapshot
         * @description Expose the same diagnostics in Prometheus text exposition format.
         */
        get: operations["prometheus_metrics_snapshot_health_metrics_prometheus_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/auth/login": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Login */
        post: operations["login_auth_login_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/auth/me": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Authenticated User */
        get: operations["get_authenticated_user_auth_me_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/workspaces": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Current User Workspaces */
        get: operations["list_current_user_workspaces_workspaces_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/workspaces/{workspace_id}/projects": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Projects In Workspace */
        get: operations["list_projects_in_workspace_workspaces__workspace_id__projects_get"];
        put?: never;
        /** Create Workspace Project */
        post: operations["create_workspace_project_workspaces__workspace_id__projects_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/workspaces/{workspace_id}/members": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Workspace Members */
        get: operations["list_workspace_members_workspaces__workspace_id__members_get"];
        put?: never;
        /** Add Workspace Member */
        post: operations["add_workspace_member_workspaces__workspace_id__members_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/workspaces/{workspace_id}/members/{membership_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        post?: never;
        /** Remove Workspace Member */
        delete: operations["remove_workspace_member_workspaces__workspace_id__members__membership_id__delete"];
        options?: never;
        head?: never;
        /** Update Workspace Member */
        patch: operations["update_workspace_member_workspaces__workspace_id__members__membership_id__patch"];
        trace?: never;
    };
    "/projects/{project_id}/files": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Project File Assets */
        get: operations["list_project_file_assets_projects__project_id__files_get"];
        put?: never;
        /**
         * Register Project File Endpoint
         * @description Stage an upload and admit it as a durable registration operation.
         */
        post: operations["register_project_file_endpoint_projects__project_id__files_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get File Asset Endpoint */
        get: operations["get_file_asset_endpoint_files__file_asset_id__get"];
        put?: never;
        post?: never;
        /** Delete File Asset */
        delete: operations["delete_file_asset_files__file_asset_id__delete"];
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/file-registrations": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Project Registrations */
        get: operations["list_project_registrations_projects__project_id__file_registrations_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/file-registrations/{operation_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get File Registration Status Endpoint
         * @description Retrieve a registration operation belonging to the specified project.
         */
        get: operations["get_file_registration_status_endpoint_projects__project_id__file_registrations__operation_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/file-registrations/{operation_id}/events": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List File Registration Events */
        get: operations["list_file_registration_events_projects__project_id__file_registrations__operation_id__events_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/file-registrations/{operation_id}/retry": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Retry File Registration */
        post: operations["retry_file_registration_projects__project_id__file_registrations__operation_id__retry_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/file-registrations/{operation_id}/discard": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Discard File Registration */
        post: operations["discard_file_registration_projects__project_id__file_registrations__operation_id__discard_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/ingestion-batches": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Ingestion Batches */
        get: operations["list_ingestion_batches_projects__project_id__ingestion_batches_get"];
        put?: never;
        /** Create Ingestion Batch */
        post: operations["create_ingestion_batch_projects__project_id__ingestion_batches_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/ingestion-batches/{batch_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Ingestion Batch */
        get: operations["get_ingestion_batch_projects__project_id__ingestion_batches__batch_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/ingestion-batches/{batch_id}/complete": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Complete Ingestion Batch
         * @description Close the batch to new files; files already accepted continue on their own.
         */
        post: operations["complete_ingestion_batch_projects__project_id__ingestion_batches__batch_id__complete_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/ingestion-batches/{batch_id}/cancel": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Cancel Ingestion Batch
         * @description Close the batch and discard its unfinished files; registered files stay.
         */
        post: operations["cancel_ingestion_batch_projects__project_id__ingestion_batches__batch_id__cancel_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/platform/file-registrations": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Platform Registrations */
        get: operations["list_platform_registrations_platform_file_registrations_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/platform/file-registrations/{operation_id}/retry": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Retry Platform Registration */
        post: operations["retry_platform_registration_platform_file_registrations__operation_id__retry_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/platform/file-registrations/{operation_id}/discard": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Discard Platform Registration */
        post: operations["discard_platform_registration_platform_file_registrations__operation_id__discard_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/platform/storage/findings": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * List Storage Findings
         * @description List missing files and failed deletions from storage reconciliation.
         */
        get: operations["list_storage_findings_platform_storage_findings_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/platform/security/audit-events": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Security Audit Events
         * @description List authorized security-sensitive changes, newest first.
         */
        get: operations["security_audit_events_platform_security_audit_events_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        post?: never;
        /** Delete Project Endpoint */
        delete: operations["delete_project_endpoint_projects__project_id__delete"];
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/ai/capabilities": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Ai Capabilities */
        get: operations["ai_capabilities_ai_capabilities_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/ai/platform/diagnostics": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Ai Provider Diagnostics */
        get: operations["ai_provider_diagnostics_ai_platform_diagnostics_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/ai/projects/{project_id}/ai-analyses": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Project Ai Analyses */
        get: operations["list_project_ai_analyses_ai_projects__project_id__ai_analyses_get"];
        put?: never;
        /** Submit Ai Analysis */
        post: operations["submit_ai_analysis_ai_projects__project_id__ai_analyses_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/ai/projects/{project_id}/ai-analyses/{analysis_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Project Ai Analysis */
        get: operations["get_project_ai_analysis_ai_projects__project_id__ai_analyses__analysis_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/search": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Search Project */
        post: operations["search_project_projects__project_id__search_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/transformation-capabilities": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Transformation Capabilities */
        get: operations["list_transformation_capabilities_projects__project_id__transformation_capabilities_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/project-inventory": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Start Project Inventory Endpoint
         * @description Admit or return the durable project inventory operation for an asset.
         */
        post: operations["start_project_inventory_endpoint_files__file_asset_id__project_inventory_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/processing-operations/{operation_id}/project-inventory": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get Project Inventory Endpoint
         * @description Return the completed inventory associated with a durable operation.
         */
        get: operations["get_project_inventory_endpoint_processing_operations__operation_id__project_inventory_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Reconstruction Projects Endpoint */
        get: operations["list_reconstruction_projects_endpoint_projects__project_id__reconstruction_projects_get"];
        put?: never;
        /** Create Reconstruction Project Endpoint */
        post: operations["create_reconstruction_project_endpoint_projects__project_id__reconstruction_projects_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Reconstruction Project Endpoint */
        get: operations["get_reconstruction_project_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Reconstruction Jobs Endpoint */
        get: operations["list_reconstruction_jobs_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs_get"];
        put?: never;
        /** Create Reconstruction Job Endpoint */
        post: operations["create_reconstruction_job_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/cancel": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Cancel Reconstruction Job Endpoint */
        post: operations["cancel_reconstruction_job_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__cancel_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/retry": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Retry Reconstruction Job Endpoint */
        post: operations["retry_reconstruction_job_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__retry_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/validation-results": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Validation Results Endpoint */
        get: operations["list_validation_results_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__validation_results_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/repair-attempts": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Repair Attempts Endpoint */
        get: operations["list_repair_attempts_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__repair_attempts_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/generated-revisions": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Generated Project Revisions Endpoint */
        get: operations["list_generated_project_revisions_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__generated_revisions_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/generated-revisions/{revision_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Generated Project Revision Endpoint */
        get: operations["get_generated_project_revision_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__generated_revisions__revision_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/generated-revisions/{revision_id}/archive": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Download Generated Project Revision Endpoint */
        get: operations["download_generated_project_revision_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__generated_revisions__revision_id__archive_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/output-packages": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Output Packages Endpoint */
        get: operations["list_output_packages_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__output_packages_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/output-packages/{package_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Output Package Endpoint */
        get: operations["get_output_package_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__output_packages__package_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/output-packages/{package_id}/archive": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Download Output Package Endpoint */
        get: operations["download_output_package_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__output_packages__package_id__archive_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Reconstruction Job Endpoint */
        get: operations["get_reconstruction_job_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/analysis": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Reconstruction Analysis Artifacts Endpoint */
        get: operations["get_reconstruction_analysis_artifacts_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__analysis_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/modernization-runs": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Modernization Runs Endpoint */
        get: operations["list_modernization_runs_endpoint_projects__project_id__modernization_runs_get"];
        put?: never;
        /** Create Modernization Run Endpoint */
        post: operations["create_modernization_run_endpoint_projects__project_id__modernization_runs_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/modernization-runs/{run_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Modernization Run Endpoint */
        get: operations["get_modernization_run_endpoint_projects__project_id__modernization_runs__run_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/modernization-runs/{run_id}/cancel": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Cancel Modernization Run Endpoint */
        post: operations["cancel_modernization_run_endpoint_projects__project_id__modernization_runs__run_id__cancel_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/projects/{project_id}/modernization-runs/{run_id}/plan": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Modernization Plan Endpoint */
        get: operations["get_modernization_plan_endpoint_projects__project_id__modernization_runs__run_id__plan_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/activity": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get File Activity */
        get: operations["get_file_activity_files__file_asset_id__activity_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/content": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get File Asset Content Endpoint */
        get: operations["get_file_asset_content_endpoint_files__file_asset_id__content_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/pdf-extraction": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get File Asset Pdf Extraction Endpoint
         * @description Retrieve previously persisted PDF extraction results.
         */
        get: operations["get_file_asset_pdf_extraction_endpoint_files__file_asset_id__pdf_extraction_get"];
        put?: never;
        /**
         * Extract File Asset Pdf Endpoint
         * @description Admit a durable PDF extraction operation for an available file asset.
         */
        post: operations["extract_file_asset_pdf_endpoint_files__file_asset_id__pdf_extraction_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/docx-extraction": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get File Asset Docx Extraction Endpoint
         * @description Retrieve previously persisted DOCX extraction results.
         */
        get: operations["get_file_asset_docx_extraction_endpoint_files__file_asset_id__docx_extraction_get"];
        put?: never;
        /**
         * Extract File Asset Docx Endpoint
         * @description Admit a durable DOCX extraction operation for an available asset.
         */
        post: operations["extract_file_asset_docx_endpoint_files__file_asset_id__docx_extraction_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/xlsx-extraction": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get File Asset Xlsx Extraction Endpoint
         * @description Retrieve workbook and ordered worksheet metadata without cell payloads.
         */
        get: operations["get_file_asset_xlsx_extraction_endpoint_files__file_asset_id__xlsx_extraction_get"];
        put?: never;
        /**
         * Extract File Asset Xlsx Endpoint
         * @description Admit a durable XLSX extraction operation for an available asset.
         */
        post: operations["extract_file_asset_xlsx_endpoint_files__file_asset_id__xlsx_extraction_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/xlsx-extraction/worksheets/{worksheet_id}/cells": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get File Asset Xlsx Worksheet Cells Endpoint
         * @description Return cells in stable row/column order using a bounded keyset page.
         */
        get: operations["get_file_asset_xlsx_worksheet_cells_endpoint_files__file_asset_id__xlsx_extraction_worksheets__worksheet_id__cells_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/xlsx-csv-transformations": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Create Xlsx Csv Transformation Endpoint
         * @description Admit an idempotent export of one persisted worksheet as CSV.
         */
        post: operations["create_xlsx_csv_transformation_endpoint_files__file_asset_id__xlsx_csv_transformations_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/xlsx-csv-transformations/{transformation_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get Xlsx Csv Transformation Endpoint
         * @description Retrieve the status and artifact metadata for one worksheet export.
         */
        get: operations["get_xlsx_csv_transformation_endpoint_files__file_asset_id__xlsx_csv_transformations__transformation_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/xlsx-csv-transformations/{transformation_id}/content": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get Xlsx Csv Transformation Content Endpoint
         * @description Download a completed CSV worksheet transformation.
         */
        get: operations["get_xlsx_csv_transformation_content_endpoint_files__file_asset_id__xlsx_csv_transformations__transformation_id__content_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/csv-json-transformations": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Create Csv Json Transformation Endpoint */
        post: operations["create_csv_json_transformation_endpoint_files__file_asset_id__csv_json_transformations_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/csv-json-transformations/{transformation_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Csv Json Transformation Endpoint */
        get: operations["get_csv_json_transformation_endpoint_files__file_asset_id__csv_json_transformations__transformation_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/csv-json-transformations/{transformation_id}/content": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Csv Json Transformation Content Endpoint */
        get: operations["get_csv_json_transformation_content_endpoint_files__file_asset_id__csv_json_transformations__transformation_id__content_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/json-csv-transformations": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Create Json Csv Transformation Endpoint */
        post: operations["create_json_csv_transformation_endpoint_files__file_asset_id__json_csv_transformations_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/json-csv-transformations/{transformation_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Json Csv Transformation Endpoint */
        get: operations["get_json_csv_transformation_endpoint_files__file_asset_id__json_csv_transformations__transformation_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/json-csv-transformations/{transformation_id}/content": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Json Csv Transformation Content Endpoint */
        get: operations["get_json_csv_transformation_content_endpoint_files__file_asset_id__json_csv_transformations__transformation_id__content_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/transformations": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Create Transformation Endpoint */
        post: operations["create_transformation_endpoint_files__file_asset_id__transformations_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/transformations/{transformation_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Transformation Endpoint */
        get: operations["get_transformation_endpoint_files__file_asset_id__transformations__transformation_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/transformations/{transformation_id}/content": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Transformation Content Endpoint */
        get: operations["get_transformation_content_endpoint_files__file_asset_id__transformations__transformation_id__content_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/csv-extraction": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get File Asset Csv Extraction Endpoint
         * @description Return ordered CSV records using bounded exclusive keyset pagination.
         */
        get: operations["get_file_asset_csv_extraction_endpoint_files__file_asset_id__csv_extraction_get"];
        put?: never;
        /**
         * Extract File Asset Csv Endpoint
         * @description Admit a durable CSV extraction operation for an available asset.
         */
        post: operations["extract_file_asset_csv_endpoint_files__file_asset_id__csv_extraction_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/files/{file_asset_id}/txt-extraction": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get File Asset Txt Extraction Endpoint
         * @description Return ordered text lines using bounded exclusive keyset pagination.
         */
        get: operations["get_file_asset_txt_extraction_endpoint_files__file_asset_id__txt_extraction_get"];
        put?: never;
        /**
         * Extract File Asset Txt Endpoint
         * @description Admit a durable plain-text extraction operation for an available asset.
         */
        post: operations["extract_file_asset_txt_endpoint_files__file_asset_id__txt_extraction_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/processing-operations/{operation_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get Processing Operation Endpoint
         * @description Retrieve the public status of a durable processing operation.
         */
        get: operations["get_processing_operation_endpoint_processing_operations__operation_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/platform/processing-operations/dashboard": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Worker Dashboard */
        get: operations["worker_dashboard_platform_processing_operations_dashboard_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/platform/processing-operations": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List Operations */
        get: operations["list_operations_platform_processing_operations_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/platform/processing-operations/events": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * List Operation Events
         * @description Return the retry and recovery history, also of operations that were purged.
         */
        get: operations["list_operation_events_platform_processing_operations_events_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/platform/processing-operations/{operation_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Operation Details */
        get: operations["operation_details_platform_processing_operations__operation_id__get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/platform/processing-operations/{operation_id}/retry": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Retry Operation */
        post: operations["retry_operation_platform_processing_operations__operation_id__retry_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/platform/processing-operations/{operation_id}/recover": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Recover Operation */
        post: operations["recover_operation_platform_processing_operations__operation_id__recover_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
}
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        /** AIAnalysisAdmissionRequest */
        AIAnalysisAdmissionRequest: {
            analysis_type: components["schemas"]["AIAnalysisKind"];
            /** Source File Ids */
            source_file_ids: string[];
        };
        /** AIAnalysisFinding */
        AIAnalysisFinding: {
            /** Title */
            title: string;
            /** Details */
            details: string;
            classification: components["schemas"]["FindingClassification"];
            /** Confidence */
            confidence: number;
            /** Evidence */
            evidence: components["schemas"]["EvidenceReference"][];
        };
        /**
         * AIAnalysisKind
         * @enum {string}
         */
        AIAnalysisKind: "file_intelligence" | "project_intelligence" | "reconstruction_plan";
        /** AIAnalysisPage */
        AIAnalysisPage: {
            /** Items */
            items: components["schemas"]["AIAnalysisResponse"][];
            /** Limit */
            limit: number;
        };
        /** AIAnalysisRecommendation */
        AIAnalysisRecommendation: {
            /** Title */
            title: string;
            /** Details */
            details: string;
            /** Confidence */
            confidence: number;
            /** Evidence */
            evidence: components["schemas"]["EvidenceReference"][];
        };
        /** AIAnalysisResponse */
        AIAnalysisResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Project Id
             * Format: uuid
             */
            project_id: string;
            /**
             * Operation Id
             * Format: uuid
             */
            operation_id: string;
            analysis_type: components["schemas"]["AIAnalysisKind"];
            status: components["schemas"]["ProcessingOperationStatus"];
            /** Attempt Count */
            attempt_count: number;
            /** Last Error Code */
            last_error_code: string | null;
            /** Last Error */
            last_error: string | null;
            /** Sources */
            sources: components["schemas"]["AIAnalysisSource"][];
            /** Provider */
            provider: string | null;
            /** Model */
            model: string | null;
            result: components["schemas"]["AIAnalysisResult"] | null;
            usage: components["schemas"]["AIUsageMetadata"] | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /** Completed At */
            completed_at: string | null;
        };
        /**
         * AIAnalysisResult
         * @description Validated, evidence-backed output returned by an AI provider.
         */
        AIAnalysisResult: {
            analysis_type: components["schemas"]["AIAnalysisKind"];
            /** Summary */
            summary: string;
            /** Findings */
            findings: components["schemas"]["AIAnalysisFinding"][];
            /** Recommendations */
            recommendations: components["schemas"]["AIAnalysisRecommendation"][];
            /** Limitations */
            limitations: string[];
        };
        /** AIAnalysisSource */
        AIAnalysisSource: {
            /**
             * File Id
             * Format: uuid
             */
            file_id: string;
            /** Filename */
            filename: string;
            /** Sha256 */
            sha256: string;
            /** Ordinal */
            ordinal: number;
        };
        /** AIUsageMetadata */
        AIUsageMetadata: {
            /** Input Tokens */
            input_tokens?: number | null;
            /** Output Tokens */
            output_tokens?: number | null;
        };
        /** AccessTokenResponse */
        AccessTokenResponse: {
            /** Access Token */
            access_token: string;
            /**
             * Token Type
             * @default bearer
             */
            token_type: string;
            /** Expires In */
            expires_in: number;
        };
        /** AnalysisReportResponse */
        AnalysisReportResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Reconstruction Job Id
             * Format: uuid
             */
            reconstruction_job_id: string;
            /** Revision */
            revision: number;
            /** Source Manifest Sha256 */
            source_manifest_sha256: string;
            /** Payload */
            payload: {
                [key: string]: unknown;
            };
            /** Content Sha256 */
            content_sha256: string;
            /** Payload Schema Version */
            payload_schema_version: number;
            /** Canonicalization Version */
            canonicalization_version: number;
            /** Parent Report Id */
            parent_report_id: string | null;
            /** Parent Report Revision */
            parent_report_revision: number | null;
            /** Parent Report Sha256 */
            parent_report_sha256: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** AuthenticatedUserResponse */
        AuthenticatedUserResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** Email */
            email: string;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /** Is Platform Operator */
            is_platform_operator: boolean;
        };
        /** BatchCreateRequest */
        BatchCreateRequest: {
            source_type: components["schemas"]["IngestionSourceType"];
            /** Name */
            name?: string | null;
            /** Expected File Count */
            expected_file_count?: number | null;
        };
        /** BatchPageResponse */
        BatchPageResponse: {
            /** Items */
            items: components["schemas"]["BatchResponse"][];
            /** Total */
            total: number;
            /** Limit */
            limit: number;
            /** Offset */
            offset: number;
        };
        /**
         * BatchResponse
         * @description A batch with totals computed from its files. Each file has its own registration status.
         */
        BatchResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Project Id
             * Format: uuid
             */
            project_id: string;
            source_type: components["schemas"]["IngestionSourceType"];
            status: components["schemas"]["IngestionStatus"];
            /** Name */
            name: string | null;
            /** Expected File Count */
            expected_file_count: number | null;
            /** File Count */
            file_count: number;
            /** Total Bytes */
            total_bytes: number;
            /** By Status */
            by_status: {
                [key: string]: number;
            };
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /** Completed At */
            completed_at: string | null;
        };
        /** Body_register_project_file_endpoint_projects__project_id__files_post */
        Body_register_project_file_endpoint_projects__project_id__files_post: {
            /** Upload */
            upload: string;
            /** Ingestion Batch Id */
            ingestion_batch_id?: string | null;
            /** Relative Path */
            relative_path?: string | null;
        };
        /** CreateWorkspaceMembershipRequest */
        CreateWorkspaceMembershipRequest: {
            /** Email */
            email: string;
            role: components["schemas"]["WorkspaceRole"];
        };
        /** CsvExtractionOperationResponse */
        CsvExtractionOperationResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            operation_type: components["schemas"]["ProcessingOperationType"];
            status: components["schemas"]["ProcessingOperationStatus"];
            /** Attempt Count */
            attempt_count: number;
            /** Last Error Code */
            last_error_code: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** CsvExtractionPageResponse */
        CsvExtractionPageResponse: {
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            /** Processing Operation Id */
            processing_operation_id: string | null;
            /** Source Sha256 */
            source_sha256: string | null;
            /** Extractor Version */
            extractor_version: string;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** Encoding */
            encoding: string;
            /** Delimiter */
            delimiter: string;
            /** Row Count */
            row_count: number;
            /** Column Count */
            column_count: number;
            /** Items */
            items: components["schemas"]["CsvExtractionRowResponse"][];
            /** Limit */
            limit: number;
            /** Next After Sequence */
            next_after_sequence: number | null;
        };
        /** CsvExtractionRowResponse */
        CsvExtractionRowResponse: {
            /** Sequence Number */
            sequence_number: number;
            /** Cells */
            cells: string[];
        };
        /** CsvJsonOutputAssetResponse */
        CsvJsonOutputAssetResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Project Id
             * Format: uuid
             */
            project_id: string;
            /** Original Filename */
            original_filename: string;
            /** Original Extension */
            original_extension: string | null;
            /** Declared Media Type */
            declared_media_type: string | null;
            /** Size Bytes */
            size_bytes: number;
            /** Sha256 */
            sha256: string;
            status: components["schemas"]["FileAssetStatus"];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** CsvJsonTransformationRequest */
        CsvJsonTransformationRequest: {
            /**
             * Encoding
             * @default utf-8-sig
             * @enum {string}
             */
            encoding: "utf-8" | "utf-8-sig";
            /**
             * Delimiter
             * @default ,
             */
            delimiter: string;
            /**
             * Has Header
             * @default true
             */
            has_header: boolean;
        };
        /** CsvJsonTransformationResponse */
        CsvJsonTransformationResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Source File Asset Id
             * Format: uuid
             */
            source_file_asset_id: string;
            /** Transformation Identifier */
            transformation_identifier: string;
            /**
             * Processing Operation Id
             * Format: uuid
             */
            processing_operation_id: string;
            processing_operation_status: components["schemas"]["ProcessingOperationStatus"];
            /** Processing Operation Attempt Count */
            processing_operation_attempt_count: number;
            /** Processing Operation Last Error Code */
            processing_operation_last_error_code: string | null;
            /** Output File Asset Id */
            output_file_asset_id: string | null;
            output_file_asset: components["schemas"]["CsvJsonOutputAssetResponse"] | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** DocxExtractionBlockResponse */
        DocxExtractionBlockResponse: {
            /** Sequence Number */
            sequence_number: number;
            /** Block Type */
            block_type: string;
            /** Style */
            style: string | null;
            /** Text */
            text: string;
            /** Table Data */
            table_data: string[][] | null;
        };
        /** DocxExtractionOperationResponse */
        DocxExtractionOperationResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            operation_type: components["schemas"]["ProcessingOperationType"];
            status: components["schemas"]["ProcessingOperationStatus"];
            /** Attempt Count */
            attempt_count: number;
            /** Last Error Code */
            last_error_code: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** DocxExtractionResponse */
        DocxExtractionResponse: {
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            /** Processing Operation Id */
            processing_operation_id: string | null;
            /** Source Sha256 */
            source_sha256: string | null;
            /** Extractor Version */
            extractor_version: string;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** Title */
            title: string | null;
            /** Subject */
            subject: string | null;
            /** Author */
            author: string | null;
            /** Keywords */
            keywords: string | null;
            /** Comments */
            comments: string | null;
            /** Category */
            category: string | null;
            /** Content Status */
            content_status: string | null;
            /** Identifier */
            identifier: string | null;
            /** Language */
            language: string | null;
            /** Last Modified By */
            last_modified_by: string | null;
            /** Last Printed */
            last_printed: string | null;
            /** Document Created At */
            document_created_at: string | null;
            /** Document Modified At */
            document_modified_at: string | null;
            /** Revision */
            revision: number | null;
            /** Version */
            version: string | null;
            /** Blocks */
            blocks: components["schemas"]["DocxExtractionBlockResponse"][];
        };
        /**
         * ErrorBody
         * @description Standardized API error information.
         */
        ErrorBody: {
            /**
             * Code
             * @description Stable machine-readable error identifier.
             * @example validation_error
             * @example resource_not_found
             */
            code: string;
            /**
             * Message
             * @description Human-readable error description.
             */
            message: string;
            /**
             * Request Id
             * @description Correlation ID for tracing the originating request.
             */
            request_id?: string | null;
            /**
             * Details
             * @description Optional structured error details.
             */
            details?: components["schemas"]["ErrorDetail"][] | null;
        };
        /**
         * ErrorDetail
         * @description A structured detail associated with an API error.
         */
        ErrorDetail: {
            /**
             * Field
             * @description The field or location associated with the error.
             */
            field: string;
            /**
             * Message
             * @description A safe explanation of the validation or processing issue.
             */
            message: string;
        };
        /**
         * ErrorResponse
         * @description Standard API error response envelope.
         */
        ErrorResponse: {
            error: components["schemas"]["ErrorBody"];
        };
        /** EvidenceReference */
        EvidenceReference: {
            /**
             * Source File Id
             * Format: uuid
             */
            source_file_id: string;
            /** Label */
            label: string;
        };
        /** FileActivityItem */
        FileActivityItem: {
            /**
             * Source Type
             * @enum {string}
             */
            source_type: "registration" | "processing_operation" | "xlsx_csv_transformation";
            /** Transformation Identifier */
            transformation_identifier?: string | null;
            /**
             * Source Id
             * Format: uuid
             */
            source_id: string;
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            /** Status */
            status: string;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
            /** Attempt Count */
            attempt_count: number;
            /** Last Error Code */
            last_error_code: string | null;
            operation_type: components["schemas"]["ProcessingOperationType"] | null;
            /** Ingestion Batch Id */
            ingestion_batch_id: string | null;
            /** Processing Operation Id */
            processing_operation_id: string | null;
            /** Processing Created At */
            processing_created_at: string | null;
            /** Processing Updated At */
            processing_updated_at: string | null;
            /** Worksheet Id */
            worksheet_id: string | null;
            /** Output File Asset Id */
            output_file_asset_id: string | null;
        };
        /** FileActivityPageResponse */
        FileActivityPageResponse: {
            /** Items */
            items: components["schemas"]["FileActivityItem"][];
            /** Limit */
            limit: number;
            /** Next Cursor */
            next_cursor: string | null;
        };
        /** FileAssetResponse */
        FileAssetResponse: {
            /** Relative Path */
            relative_path: string | null;
            /** Detected Format */
            detected_format: string | null;
            /** Detected Media Type */
            detected_media_type: string | null;
            /** File Category */
            file_category: string | null;
            /** Extension Mismatch */
            extension_mismatch: boolean | null;
            scan_status: components["schemas"]["MalwareScanStatus"];
            /** Scan Engine */
            scan_engine: string | null;
            /** Scan Signature */
            scan_signature: string | null;
            /** Scanned At */
            scanned_at: string | null;
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Project Id
             * Format: uuid
             */
            project_id: string;
            /** Ingestion Batch Id */
            ingestion_batch_id: string | null;
            /** Registration Operation Id */
            registration_operation_id: string | null;
            /** Original Filename */
            original_filename: string;
            /** Original Extension */
            original_extension: string | null;
            /** Declared Media Type */
            declared_media_type: string | null;
            /** Size Bytes */
            size_bytes: number;
            /** Sha256 */
            sha256: string;
            status: components["schemas"]["FileAssetStatus"];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /**
         * FileAssetStatus
         * @enum {string}
         */
        FileAssetStatus: "registered" | "available" | "failed" | "quarantined" | "deleted";
        /** FileDeletionResponse */
        FileDeletionResponse: {
            /**
             * Operation Id
             * Format: uuid
             */
            operation_id: string;
            status: components["schemas"]["ProcessingOperationStatus"];
            /** Attempt Count */
            attempt_count: number;
        };
        /** FileRegistrationPageResponse */
        FileRegistrationPageResponse: {
            /** Items */
            items: components["schemas"]["FileRegistrationStatusResponse"][];
            /** Total */
            total: number;
            /** Limit */
            limit: number;
            /** Offset */
            offset: number;
        };
        /** FileRegistrationResponse */
        FileRegistrationResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Project Id
             * Format: uuid
             */
            project_id: string;
            /** Ingestion Batch Id */
            ingestion_batch_id: string | null;
            /** Relative Path */
            relative_path: string | null;
            status: components["schemas"]["FileRegistrationStatus"];
            /** Idempotency Key */
            idempotency_key: string;
            /** Original Filename */
            original_filename: string;
            /** Original Extension */
            original_extension: string | null;
            /** Declared Media Type */
            declared_media_type: string | null;
            /** Size Bytes */
            size_bytes: number;
            /** Sha256 */
            sha256: string;
            /** Storage Backend */
            storage_backend: string;
            /** Attempt Count */
            attempt_count: number;
        };
        /**
         * FileRegistrationStatus
         * @enum {string}
         */
        FileRegistrationStatus: "pending" | "processing" | "retry_wait" | "completed" | "failed" | "needs_attention" | "quarantined" | "discarded";
        /** FileRegistrationStatusResponse */
        FileRegistrationStatusResponse: {
            /** Relative Path */
            relative_path: string | null;
            /** Detected Format */
            detected_format: string | null;
            /** Detected Media Type */
            detected_media_type: string | null;
            /** File Category */
            file_category: string | null;
            /** Extension Mismatch */
            extension_mismatch: boolean | null;
            scan_status: components["schemas"]["MalwareScanStatus"];
            /** Scan Engine */
            scan_engine: string | null;
            /** Scan Signature */
            scan_signature: string | null;
            /** Scanned At */
            scanned_at: string | null;
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Project Id
             * Format: uuid
             */
            project_id: string;
            /** Ingestion Batch Id */
            ingestion_batch_id: string | null;
            /** File Asset Id */
            file_asset_id?: string | null;
            status: components["schemas"]["FileRegistrationStatus"];
            /** Original Filename */
            original_filename: string;
            /** Size Bytes */
            size_bytes: number;
            /** Sha256 */
            sha256: string;
            /** Attempt Count */
            attempt_count: number;
            /** Recovery Count */
            recovery_count: number;
            /** Last Recovered At */
            last_recovered_at: string | null;
            /** Next Attempt At */
            next_attempt_at: string | null;
            /** Last Error Code */
            last_error_code: string | null;
            /** Last Error */
            last_error: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /**
         * FindingClassification
         * @enum {string}
         */
        FindingClassification: "observed_fact" | "inference";
        /** GeneratedProjectRevisionResponse */
        GeneratedProjectRevisionResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Parent Project Id
             * Format: uuid
             */
            parent_project_id: string;
            /**
             * Reconstruction Job Id
             * Format: uuid
             */
            reconstruction_job_id: string;
            /** Revision Number */
            revision_number: number;
            /** Generation Attempt Number */
            generation_attempt_number: number;
            /** Repair Attempt Number */
            repair_attempt_number: number | null;
            /** Supersedes Revision Id */
            supersedes_revision_id: string | null;
            /** Source Manifest Sha256 */
            source_manifest_sha256: string;
            /**
             * Analysis Report Id
             * Format: uuid
             */
            analysis_report_id: string;
            /** Analysis Report Revision */
            analysis_report_revision: number;
            /** Analysis Report Sha256 */
            analysis_report_sha256: string;
            /**
             * Reconstruction Plan Id
             * Format: uuid
             */
            reconstruction_plan_id: string;
            /** Reconstruction Plan Revision */
            reconstruction_plan_revision: number;
            /** Reconstruction Plan Sha256 */
            reconstruction_plan_sha256: string;
            /** Generator Version */
            generator_version: string;
            /** Toolchain Metadata */
            toolchain_metadata: {
                [key: string]: unknown;
            };
            /** File Manifest Sha256 */
            file_manifest_sha256: string;
            /** Archive Sha256 */
            archive_sha256: string;
            /** Archive Size Bytes */
            archive_size_bytes: number;
            outcome: components["schemas"]["ReconstructionOutcome"];
            /** Limitation Codes */
            limitation_codes: string[];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** GeneratedProjectValidationResultResponse */
        GeneratedProjectValidationResultResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Generated Project Revision Id
             * Format: uuid
             */
            generated_project_revision_id: string;
            /** Validation Attempt Number */
            validation_attempt_number: number;
            /** Profile */
            profile: string;
            /** Profile Version */
            profile_version: string;
            /** Runtime Version */
            runtime_version: string;
            /** Archive Sha256 */
            archive_sha256: string;
            /** Input Sha256 */
            input_sha256: string;
            /** Status */
            status: string;
            /** Exit Code */
            exit_code: number | null;
            /** Cleanup Succeeded */
            cleanup_succeeded: boolean;
            /** Diagnostics */
            diagnostics: string[];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** HTTPValidationError */
        HTTPValidationError: {
            /** Detail */
            detail?: components["schemas"]["ValidationError"][];
        };
        /**
         * IngestionSourceType
         * @enum {string}
         */
        IngestionSourceType: "single_file" | "multiple_files" | "directory";
        /**
         * IngestionStatus
         * @enum {string}
         */
        IngestionStatus: "pending" | "processing" | "completed" | "failed" | "cancelled";
        /** JsonCsvTransformationRequest */
        JsonCsvTransformationRequest: {
            /**
             * Encoding
             * @default utf-8-sig
             * @enum {string}
             */
            encoding: "utf-8" | "utf-8-sig";
            /**
             * Delimiter
             * @default ,
             */
            delimiter: string;
            /**
             * Include Header
             * @default true
             */
            include_header: boolean;
        };
        /** LoginRequest */
        LoginRequest: {
            /** Email */
            email: string;
            /** Password */
            password: string;
        };
        /**
         * MalwareScanStatus
         * @enum {string}
         */
        MalwareScanStatus: "not_scanned" | "clean" | "infected";
        /**
         * ModernizationOutcome
         * @enum {string}
         */
        ModernizationOutcome: "analysis_only" | "failure" | "canceled";
        /** ModernizationPlanResponse */
        ModernizationPlanResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Modernization Run Id
             * Format: uuid
             */
            modernization_run_id: string;
            /** Revision */
            revision: number;
            /** Payload */
            payload: {
                [key: string]: unknown;
            };
            /** Content Sha256 */
            content_sha256: string;
            /** Payload Schema Version */
            payload_schema_version: number;
            /** Canonicalization Version */
            canonicalization_version: number;
            /** Analyzer Version */
            analyzer_version: string;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** ModernizationRunCreate */
        ModernizationRunCreate: {
            /**
             * Reconstruction Job Id
             * Format: uuid
             */
            reconstruction_job_id: string;
            /**
             * Input Revision Id
             * Format: uuid
             */
            input_revision_id: string;
            /**
             * Acknowledge Partial Baseline
             * @default false
             */
            acknowledge_partial_baseline: boolean;
            /** Acknowledged Limitation Codes */
            acknowledged_limitation_codes?: string[];
        };
        /** ModernizationRunResponse */
        ModernizationRunResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Parent Project Id
             * Format: uuid
             */
            parent_project_id: string;
            /**
             * Reconstruction Project Id
             * Format: uuid
             */
            reconstruction_project_id: string;
            /**
             * Reconstruction Job Id
             * Format: uuid
             */
            reconstruction_job_id: string;
            /**
             * Created By User Id
             * Format: uuid
             */
            created_by_user_id: string;
            /**
             * Input Revision Id
             * Format: uuid
             */
            input_revision_id: string;
            /** Input Archive Sha256 */
            input_archive_sha256: string;
            /** Input File Manifest Sha256 */
            input_file_manifest_sha256: string;
            /** Source Manifest Sha256 */
            source_manifest_sha256: string;
            /**
             * Analysis Report Id
             * Format: uuid
             */
            analysis_report_id: string;
            /** Analysis Report Revision */
            analysis_report_revision: number;
            /** Analysis Report Sha256 */
            analysis_report_sha256: string;
            /**
             * Reconstruction Plan Id
             * Format: uuid
             */
            reconstruction_plan_id: string;
            /** Reconstruction Plan Revision */
            reconstruction_plan_revision: number;
            /** Reconstruction Plan Sha256 */
            reconstruction_plan_sha256: string;
            /** Input Outcome */
            input_outcome: string;
            /** Partial Baseline Acknowledged */
            partial_baseline_acknowledged: boolean;
            /** Acknowledged Limitation Codes */
            acknowledged_limitation_codes: string[];
            status: components["schemas"]["ModernizationRunStatus"];
            outcome: components["schemas"]["ModernizationOutcome"] | null;
            /** Attempt Count */
            attempt_count: number;
            /** Last Error Code */
            last_error_code: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /**
         * ModernizationRunStatus
         * @enum {string}
         */
        ModernizationRunStatus: "queued" | "running" | "succeeded" | "failed" | "canceled";
        /** OperationActionRequest */
        OperationActionRequest: {
            /** Reason */
            reason: string;
        };
        /** OperationActionResponse */
        OperationActionResponse: {
            /**
             * Operation Id
             * Format: uuid
             */
            operation_id: string;
            /** Outcome */
            outcome: string;
            status: components["schemas"]["ProcessingOperationStatus"];
            /** Next Attempt At */
            next_attempt_at: string | null;
            /** Lease Generation */
            lease_generation: number | null;
        };
        /** OperationEventItem */
        OperationEventItem: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Operation Id
             * Format: uuid
             */
            operation_id: string;
            operation_type: components["schemas"]["ProcessingOperationType"];
            /** Project Id */
            project_id: string | null;
            /** File Asset Id */
            file_asset_id: string | null;
            actor_type: components["schemas"]["ProcessingOperationActor"];
            /** Actor User Id */
            actor_user_id: string | null;
            action: components["schemas"]["ProcessingOperationEventAction"];
            previous_status: components["schemas"]["ProcessingOperationStatus"];
            new_status: components["schemas"]["ProcessingOperationStatus"];
            /** Previous Lease Generation */
            previous_lease_generation: number;
            /** New Lease Generation */
            new_lease_generation: number;
            /** Previous Lease Owner */
            previous_lease_owner: string | null;
            /** Attempt Count */
            attempt_count: number;
            /** Error Code */
            error_code: string | null;
            /** Reason */
            reason: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** OperationEventPage */
        OperationEventPage: {
            /** Items */
            items: components["schemas"]["OperationEventItem"][];
            /** Total */
            total: number;
            /** Limit */
            limit: number;
            /** Offset */
            offset: number;
        };
        /** OperationItem */
        OperationItem: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** File Asset Id */
            file_asset_id: string | null;
            /**
             * Project Id
             * Format: uuid
             */
            project_id: string;
            /**
             * Workspace Id
             * Format: uuid
             */
            workspace_id: string;
            operation_type: components["schemas"]["ProcessingOperationType"];
            status: components["schemas"]["ProcessingOperationStatus"];
            /** Attempt Count */
            attempt_count: number;
            /** Lease Generation */
            lease_generation: number;
            /** Lease Expires At */
            lease_expires_at: string | null;
            /** Next Attempt At */
            next_attempt_at: string | null;
            /** Last Attempt Started At */
            last_attempt_started_at: string | null;
            /** Last Attempt Finished At */
            last_attempt_finished_at: string | null;
            /** Last Error Code */
            last_error_code: string | null;
            /** Last Error */
            last_error: string | null;
            /** Recovery Count */
            recovery_count: number;
            /** Last Recovered At */
            last_recovered_at: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** OperationPage */
        OperationPage: {
            /** Items */
            items: components["schemas"]["OperationItem"][];
            /** Total */
            total: number;
            /** Limit */
            limit: number;
            /** Offset */
            offset: number;
        };
        /** OutputPackageResponse */
        OutputPackageResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Parent Project Id
             * Format: uuid
             */
            parent_project_id: string;
            /**
             * Reconstruction Job Id
             * Format: uuid
             */
            reconstruction_job_id: string;
            /**
             * Generated Project Revision Id
             * Format: uuid
             */
            generated_project_revision_id: string;
            /** Source Manifest Sha256 */
            source_manifest_sha256: string;
            /**
             * Analysis Report Id
             * Format: uuid
             */
            analysis_report_id: string;
            /** Analysis Report Revision */
            analysis_report_revision: number;
            /** Analysis Report Sha256 */
            analysis_report_sha256: string;
            /**
             * Reconstruction Plan Id
             * Format: uuid
             */
            reconstruction_plan_id: string;
            /** Reconstruction Plan Revision */
            reconstruction_plan_revision: number;
            /** Reconstruction Plan Sha256 */
            reconstruction_plan_sha256: string;
            /** Package Version */
            package_version: string;
            /** Package Manifest Sha256 */
            package_manifest_sha256: string;
            /** Package Sha256 */
            package_sha256: string;
            /** Package Size Bytes */
            package_size_bytes: number;
            /** Validation Result Ids */
            validation_result_ids: string[];
            /** Mandatory Profile Versions */
            mandatory_profile_versions: {
                [key: string]: string;
            };
            outcome: components["schemas"]["ReconstructionOutcome"];
            /** Limitation Codes */
            limitation_codes: string[];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** PdfExtractionOperationResponse */
        PdfExtractionOperationResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            operation_type: components["schemas"]["ProcessingOperationType"];
            status: components["schemas"]["ProcessingOperationStatus"];
            /** Attempt Count */
            attempt_count: number;
            /** Last Error Code */
            last_error_code: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** PdfExtractionPageResponse */
        PdfExtractionPageResponse: {
            /** Page Number */
            page_number: number;
            /** Text */
            text: string;
        };
        /** PdfExtractionResponse */
        PdfExtractionResponse: {
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            /** Processing Operation Id */
            processing_operation_id: string | null;
            /** Source Sha256 */
            source_sha256: string | null;
            /** Extractor Version */
            extractor_version: string;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** Title */
            title: string | null;
            /** Author */
            author: string | null;
            /** Subject */
            subject: string | null;
            /** Creator */
            creator: string | null;
            /** Producer */
            producer: string | null;
            /** Page Count */
            page_count: number;
            /** Pages */
            pages: components["schemas"]["PdfExtractionPageResponse"][];
        };
        /**
         * ProcessingOperationActor
         * @enum {string}
         */
        ProcessingOperationActor: "operator" | "system";
        /**
         * ProcessingOperationEventAction
         * @enum {string}
         */
        ProcessingOperationEventAction: "retry_requested" | "recovery_requested" | "lease_reclaimed" | "attempts_exhausted";
        /**
         * ProcessingOperationResponse
         * @description Public representation of a durable processing operation.
         */
        ProcessingOperationResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** File Asset Id */
            file_asset_id?: string | null;
            /** Project Id */
            project_id?: string | null;
            /** Reconstruction Job Id */
            reconstruction_job_id?: string | null;
            operation_type: components["schemas"]["ProcessingOperationType"];
            status: components["schemas"]["ProcessingOperationStatus"];
            /** Attempt Count */
            attempt_count: number;
            /** Last Error Code */
            last_error_code: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /**
         * ProcessingOperationStatus
         * @enum {string}
         */
        ProcessingOperationStatus: "pending" | "processing" | "retry_wait" | "completed" | "failed" | "needs_attention" | "cancelled";
        /**
         * ProcessingOperationType
         * @enum {string}
         */
        ProcessingOperationType: "pdf_extraction" | "docx_extraction" | "xlsx_extraction" | "xlsx_csv_transformation" | "csv_extraction" | "txt_extraction" | "project_inventory" | "ai_analysis" | "file_purge" | "project_purge" | "reconstruction_analysis" | "reconstruction_generation" | "reconstruction_validation" | "reconstruction_packaging" | "modernization_analysis";
        /** ProjectCreateRequest */
        ProjectCreateRequest: {
            /** Name */
            name: string;
            /** Description */
            description?: string | null;
        };
        /** ProjectFilePageResponse */
        ProjectFilePageResponse: {
            /** Items */
            items: components["schemas"]["FileAssetResponse"][];
            /** Limit */
            limit: number;
            /** Next After Created At */
            next_after_created_at: string | null;
            /** Next After Id */
            next_after_id: string | null;
        };
        /** ProjectInventoryEntryResponse */
        ProjectInventoryEntryResponse: {
            /** Path */
            path: string;
            /** Size Bytes */
            size_bytes: number;
            /** Sha256 */
            sha256: string;
            /** File Type */
            file_type: string;
        };
        /** ProjectInventoryOperationResponse */
        ProjectInventoryOperationResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            operation_type: components["schemas"]["ProcessingOperationType"];
            status: components["schemas"]["ProcessingOperationStatus"];
            /** Attempt Count */
            attempt_count: number;
            /** Last Error Code */
            last_error_code: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** ProjectInventoryResponse */
        ProjectInventoryResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            /**
             * Processing Operation Id
             * Format: uuid
             */
            processing_operation_id: string;
            /** Source Sha256 */
            source_sha256: string;
            /** Source Format */
            source_format: string;
            /** Inventory Sha256 */
            inventory_sha256: string;
            /** File Count */
            file_count: number;
            /** Total Bytes */
            total_bytes: number;
            /** Entries */
            entries: components["schemas"]["ProjectInventoryEntryResponse"][];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** ProjectListResponse */
        ProjectListResponse: {
            /** Items */
            items: components["schemas"]["ProjectSummary"][];
        };
        /** ProjectSearchItem */
        ProjectSearchItem: {
            /**
             * File Id
             * Format: uuid
             */
            file_id: string;
            /** File Name */
            file_name: string;
            /**
             * Format
             * @enum {string}
             */
            format: "pdf" | "docx" | "xlsx" | "csv" | "txt";
            /** Location */
            location: string;
            /** Excerpt */
            excerpt: string;
            /** Score */
            score: number;
            /** Extractor Version */
            extractor_version: string | null;
            /** Extracted At */
            extracted_at: string | null;
        };
        /** ProjectSearchRequest */
        ProjectSearchRequest: {
            /** Query */
            query: string;
            /** Format */
            format?: ("pdf" | "docx" | "xlsx" | "csv" | "txt") | null;
            /**
             * Limit
             * @default 25
             */
            limit: number;
            /**
             * Offset
             * @default 0
             */
            offset: number;
        };
        /** ProjectSearchResponse */
        ProjectSearchResponse: {
            /** Query */
            query: string;
            /** Format */
            format: ("pdf" | "docx" | "xlsx" | "csv" | "txt") | null;
            /** Limit */
            limit: number;
            /** Offset */
            offset: number;
            /** Has More */
            has_more: boolean;
            /** Next Offset */
            next_offset: number | null;
            /** Items */
            items: components["schemas"]["ProjectSearchItem"][];
        };
        /**
         * ProjectStatus
         * @enum {string}
         */
        ProjectStatus: "active" | "archived" | "deleting" | "deleted";
        /** ProjectSummary */
        ProjectSummary: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Workspace Id
             * Format: uuid
             */
            workspace_id: string;
            /** Name */
            name: string;
            /** Description */
            description: string | null;
            status: components["schemas"]["ProjectStatus"];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** ReconciliationRunResponse */
        ReconciliationRunResponse: {
            /**
             * Started At
             * Format: date-time
             */
            started_at: string;
            /**
             * Finished At
             * Format: date-time
             */
            finished_at: string;
            /** Recognized Objects */
            recognized_objects: number;
            /** Orphans Recorded */
            orphans_recorded: number;
            /** Orphans Purged */
            orphans_purged: number;
            /** Cleanup Failures */
            cleanup_failures: number;
            /** Missing Objects */
            missing_objects: number;
            /** Unclassified Paths */
            unclassified_paths: number;
        };
        /** ReconstructionAnalysisArtifactsResponse */
        ReconstructionAnalysisArtifactsResponse: {
            report: components["schemas"]["AnalysisReportResponse"] | null;
            plan: components["schemas"]["ReconstructionPlanResponse"] | null;
            plan_report: components["schemas"]["AnalysisReportResponse"] | null;
        };
        /**
         * ReconstructionCheckpointStatus
         * @enum {string}
         */
        ReconstructionCheckpointStatus: "pending" | "running" | "succeeded" | "failed" | "skipped";
        /** ReconstructionJobCreate */
        ReconstructionJobCreate: {
            strategy: components["schemas"]["ReconstructionStrategy"];
            reconstruction_mode: components["schemas"]["ReconstructionMode"];
            /** Sources */
            sources: components["schemas"]["ReconstructionSourceCreate"][];
            /**
             * Ai Repair Enabled
             * @description Allow one AI-assisted repair of generated files that fail a check. This sends redacted content of those files to the AI provider of this server.
             * @default false
             */
            ai_repair_enabled: boolean;
        };
        /** ReconstructionJobResponse */
        ReconstructionJobResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Reconstruction Project Id
             * Format: uuid
             */
            reconstruction_project_id: string;
            strategy: components["schemas"]["ReconstructionStrategy"];
            reconstruction_mode: components["schemas"]["ReconstructionMode"];
            status: components["schemas"]["ReconstructionJobStatus"];
            outcome: components["schemas"]["ReconstructionOutcome"] | null;
            /** Analysis Report Id */
            analysis_report_id: string | null;
            /** Reconstruction Plan Id */
            reconstruction_plan_id: string | null;
            current_stage: components["schemas"]["ReconstructionStage"] | null;
            /** Source Count */
            source_count: number;
            /** Manifest Sha256 */
            manifest_sha256: string;
            /** Recovery Count */
            recovery_count: number;
            /** Ai Repair Enabled */
            ai_repair_enabled: boolean;
            /** Sources */
            sources: components["schemas"]["ReconstructionJobSourceResponse"][];
            /** Checkpoints */
            checkpoints: components["schemas"]["ReconstructionStageCheckpointResponse"][];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** ReconstructionJobSourceResponse */
        ReconstructionJobSourceResponse: {
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            /** Source Path */
            source_path: string;
            /** Role */
            role: string;
            /** Source Filename */
            source_filename: string;
            /** Source Sha256 */
            source_sha256: string;
            /** Source Size Bytes */
            source_size_bytes: number;
        };
        /**
         * ReconstructionJobStatus
         * @enum {string}
         */
        ReconstructionJobStatus: "queued" | "running" | "succeeded" | "failed" | "canceled";
        /**
         * ReconstructionMode
         * @enum {string}
         */
        ReconstructionMode: "analysis_only" | "reconstruction";
        /**
         * ReconstructionOutcome
         * @enum {string}
         */
        ReconstructionOutcome: "analysis_only" | "success" | "partial" | "failure" | "canceled";
        /** ReconstructionPlanResponse */
        ReconstructionPlanResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Reconstruction Job Id
             * Format: uuid
             */
            reconstruction_job_id: string;
            /**
             * Analysis Report Id
             * Format: uuid
             */
            analysis_report_id: string;
            /** Analysis Report Revision */
            analysis_report_revision: number;
            /** Analysis Report Sha256 */
            analysis_report_sha256: string;
            /** Revision */
            revision: number;
            /** Source Manifest Sha256 */
            source_manifest_sha256: string;
            /** Payload */
            payload: {
                [key: string]: unknown;
            };
            /** Content Sha256 */
            content_sha256: string;
            /** Payload Schema Version */
            payload_schema_version: number;
            /** Canonicalization Version */
            canonicalization_version: number;
            strategy: components["schemas"]["ReconstructionStrategy"];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** ReconstructionProjectCreate */
        ReconstructionProjectCreate: {
            /** Display Name */
            display_name: string;
        };
        /** ReconstructionProjectResponse */
        ReconstructionProjectResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Project Id
             * Format: uuid
             */
            project_id: string;
            /**
             * Created By User Id
             * Format: uuid
             */
            created_by_user_id: string;
            /** Display Name */
            display_name: string;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** ReconstructionRepairAttemptResponse */
        ReconstructionRepairAttemptResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** Attempt Number */
            attempt_number: number;
            /**
             * Source Revision Id
             * Format: uuid
             */
            source_revision_id: string;
            /** Resulting Revision Id */
            resulting_revision_id: string | null;
            status: components["schemas"]["ReconstructionRepairStatus"];
            /** Reason Code */
            reason_code: string;
            /** Triggering Findings */
            triggering_findings: string[];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /**
         * ReconstructionRepairStatus
         * @enum {string}
         */
        ReconstructionRepairStatus: "applied" | "skipped" | "failed";
        /** ReconstructionSourceCreate */
        ReconstructionSourceCreate: {
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            /** Source Path */
            source_path: string;
            /** Role */
            role: string;
        };
        /**
         * ReconstructionStage
         * @enum {string}
         */
        ReconstructionStage: "intake" | "classification" | "asset_dependency_analysis" | "behavior_ui_analysis" | "planning" | "generation" | "validation" | "repair" | "packaging";
        /** ReconstructionStageCheckpointResponse */
        ReconstructionStageCheckpointResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Reconstruction Job Id
             * Format: uuid
             */
            reconstruction_job_id: string;
            stage: components["schemas"]["ReconstructionStage"];
            status: components["schemas"]["ReconstructionCheckpointStatus"];
            /** Attempt Count */
            attempt_count: number;
            /** Recovery Count */
            recovery_count: number;
            /** Checkpoint Data */
            checkpoint_data: {
                [key: string]: unknown;
            } | null;
            /** Last Error Code */
            last_error_code: string | null;
            /** Last Error */
            last_error: string | null;
            /** Started At */
            started_at: string | null;
            /** Finished At */
            finished_at: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /**
         * ReconstructionStrategy
         * @enum {string}
         */
        ReconstructionStrategy: "faithful" | "modernization";
        /** RegistrationActionRequest */
        RegistrationActionRequest: {
            /** Reason */
            reason?: string | null;
        };
        /**
         * RegistrationEventAction
         * @enum {string}
         */
        RegistrationEventAction: "retry_requested" | "rescan_requested" | "quarantined" | "discarded" | "quarantine_expired";
        /** RegistrationEventResponse */
        RegistrationEventResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            action: components["schemas"]["RegistrationEventAction"];
            /** Actor User Id */
            actor_user_id: string | null;
            previous_status: components["schemas"]["FileRegistrationStatus"];
            new_status: components["schemas"]["FileRegistrationStatus"];
            /** Error Code */
            error_code: string | null;
            /** Reason */
            reason: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /**
         * SecurityAuditAction
         * @enum {string}
         */
        SecurityAuditAction: "workspace_member_added" | "workspace_member_role_changed" | "workspace_member_removed" | "project_deletion_requested" | "file_deletion_requested" | "ai_analysis_requested" | "reconstruction_ai_repair_allowed" | "user_created" | "workspace_created" | "platform_operator_granted";
        /**
         * SecurityAuditActor
         * @enum {string}
         */
        SecurityAuditActor: "user" | "administration_script";
        /** SecurityAuditEventItem */
        SecurityAuditEventItem: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            action: components["schemas"]["SecurityAuditAction"];
            actor_type: components["schemas"]["SecurityAuditActor"];
            /** Actor User Id */
            actor_user_id: string | null;
            /** Workspace Id */
            workspace_id: string | null;
            /** Project Id */
            project_id: string | null;
            /** File Asset Id */
            file_asset_id: string | null;
            /** Target User Id */
            target_user_id: string | null;
            previous_role: components["schemas"]["WorkspaceRole"] | null;
            new_role: components["schemas"]["WorkspaceRole"] | null;
            /** Request Id */
            request_id: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** SecurityAuditEventPage */
        SecurityAuditEventPage: {
            /** Items */
            items: components["schemas"]["SecurityAuditEventItem"][];
            /** Total */
            total: number;
            /** Limit */
            limit: number;
            /** Offset */
            offset: number;
        };
        /**
         * StorageFindingKind
         * @enum {string}
         */
        StorageFindingKind: "missing_object" | "cleanup_failed";
        /** StorageFindingPageResponse */
        StorageFindingPageResponse: {
            last_run: components["schemas"]["ReconciliationRunResponse"] | null;
            /** Items */
            items: components["schemas"]["StorageFindingResponse"][];
            /** Total */
            total: number;
            /** Limit */
            limit: number;
            /** Offset */
            offset: number;
        };
        /** StorageFindingResponse */
        StorageFindingResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            kind: components["schemas"]["StorageFindingKind"];
            object_kind: components["schemas"]["StorageWriteIntentObjectKind"];
            /** Object Key */
            object_key: string;
            /** Project Id */
            project_id: string | null;
            /** File Asset Id */
            file_asset_id: string | null;
            /** Registration Operation Id */
            registration_operation_id: string | null;
            /**
             * First Detected At
             * Format: date-time
             */
            first_detected_at: string;
            /**
             * Last Detected At
             * Format: date-time
             */
            last_detected_at: string;
            /** Occurrence Count */
            occurrence_count: number;
            /** Resolved At */
            resolved_at: string | null;
        };
        /**
         * StorageWriteIntentObjectKind
         * @enum {string}
         */
        StorageWriteIntentObjectKind: "persistent_storage" | "staging_ready" | "staging_incoming" | "storage_temporary" | "staging_temporary";
        /** TransformationCapabilitiesResponse */
        TransformationCapabilitiesResponse: {
            /** Items */
            items: components["schemas"]["TransformationCapabilityResponse"][];
            /** Source Formats */
            source_formats: components["schemas"]["TransformationFormat"][];
            /** Target Formats */
            target_formats: components["schemas"]["TransformationFormat"][];
        };
        /** TransformationCapabilityResponse */
        TransformationCapabilityResponse: {
            /** Identifier */
            identifier: string;
            source_format: components["schemas"]["TransformationFormat"];
            target_format: components["schemas"]["TransformationFormat"];
            /** Output Extension */
            output_extension: string;
            /** Output Media Type */
            output_media_type: string;
        };
        /**
         * TransformationFormat
         * @enum {string}
         */
        TransformationFormat: "pdf" | "docx" | "xlsx" | "csv" | "json" | "html";
        /** TransformationOutputAssetResponse */
        TransformationOutputAssetResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Project Id
             * Format: uuid
             */
            project_id: string;
            /** Original Filename */
            original_filename: string;
            /** Original Extension */
            original_extension: string | null;
            /** Declared Media Type */
            declared_media_type: string | null;
            /** Size Bytes */
            size_bytes: number;
            /** Sha256 */
            sha256: string;
            status: components["schemas"]["FileAssetStatus"];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** TransformationRequest */
        TransformationRequest: {
            /** Transformation Identifier */
            transformation_identifier: string;
            /** Worksheet Id */
            worksheet_id?: string | null;
            /** Options */
            options?: {
                [key: string]: string | boolean;
            };
        };
        /** TransformationResponse */
        TransformationResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Source File Asset Id
             * Format: uuid
             */
            source_file_asset_id: string;
            /** Transformation Identifier */
            transformation_identifier: string;
            /** Transformation Options */
            transformation_options: {
                [key: string]: unknown;
            };
            /** Worksheet Id */
            worksheet_id: string | null;
            /** Worksheet Name */
            worksheet_name: string | null;
            /**
             * Processing Operation Id
             * Format: uuid
             */
            processing_operation_id: string;
            processing_operation_status: components["schemas"]["ProcessingOperationStatus"];
            /** Processing Operation Attempt Count */
            processing_operation_attempt_count: number;
            /** Processing Operation Last Error Code */
            processing_operation_last_error_code: string | null;
            /** Output File Asset Id */
            output_file_asset_id: string | null;
            output_file_asset: components["schemas"]["TransformationOutputAssetResponse"] | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** TxtExtractionLineResponse */
        TxtExtractionLineResponse: {
            /** Sequence Number */
            sequence_number: number;
            /** Text */
            text: string;
        };
        /** TxtExtractionOperationResponse */
        TxtExtractionOperationResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            operation_type: components["schemas"]["ProcessingOperationType"];
            status: components["schemas"]["ProcessingOperationStatus"];
            /** Attempt Count */
            attempt_count: number;
            /** Last Error Code */
            last_error_code: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** TxtExtractionPageResponse */
        TxtExtractionPageResponse: {
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            /** Processing Operation Id */
            processing_operation_id: string | null;
            /** Source Sha256 */
            source_sha256: string | null;
            /** Extractor Version */
            extractor_version: string;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** Encoding */
            encoding: string;
            /** Line Count */
            line_count: number;
            /** Character Count */
            character_count: number;
            /** Items */
            items: components["schemas"]["TxtExtractionLineResponse"][];
            /** Limit */
            limit: number;
            /** Next After Sequence */
            next_after_sequence: number | null;
        };
        /** UpdateWorkspaceMembershipRequest */
        UpdateWorkspaceMembershipRequest: {
            role: components["schemas"]["WorkspaceRole"];
        };
        /** ValidationError */
        ValidationError: {
            /** Location */
            loc: (string | number)[];
            /** Message */
            msg: string;
            /** Error Type */
            type: string;
            /** Input */
            input?: unknown;
            /** Context */
            ctx?: Record<string, never>;
        };
        /** WorkspaceListResponse */
        WorkspaceListResponse: {
            /** Items */
            items: components["schemas"]["WorkspaceSummary"][];
        };
        /** WorkspaceMemberResponse */
        WorkspaceMemberResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** Email */
            email: string;
            role: components["schemas"]["WorkspaceRole"];
        };
        /**
         * WorkspaceRole
         * @enum {string}
         */
        WorkspaceRole: "owner" | "admin" | "member" | "viewer";
        /** WorkspaceSummary */
        WorkspaceSummary: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** Name */
            name: string;
            role: components["schemas"]["WorkspaceRole"];
        };
        /** XlsxCsvOutputAssetResponse */
        XlsxCsvOutputAssetResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Project Id
             * Format: uuid
             */
            project_id: string;
            /** Original Filename */
            original_filename: string;
            /** Original Extension */
            original_extension: string | null;
            /** Declared Media Type */
            declared_media_type: string | null;
            /** Size Bytes */
            size_bytes: number;
            /** Sha256 */
            sha256: string;
            status: components["schemas"]["FileAssetStatus"];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
        };
        /** XlsxCsvTransformationRequest */
        XlsxCsvTransformationRequest: {
            /**
             * Worksheet Id
             * Format: uuid
             */
            worksheet_id: string;
        };
        /** XlsxCsvTransformationResponse */
        XlsxCsvTransformationResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * Source File Asset Id
             * Format: uuid
             */
            source_file_asset_id: string;
            /**
             * Worksheet Id
             * Format: uuid
             */
            worksheet_id: string;
            /** Worksheet Name */
            worksheet_name: string;
            /**
             * Processing Operation Id
             * Format: uuid
             */
            processing_operation_id: string;
            processing_operation_status: components["schemas"]["ProcessingOperationStatus"];
            /** Processing Operation Attempt Count */
            processing_operation_attempt_count: number;
            /** Processing Operation Last Error Code */
            processing_operation_last_error_code: string | null;
            /** Output File Asset Id */
            output_file_asset_id: string | null;
            output_file_asset: components["schemas"]["XlsxCsvOutputAssetResponse"] | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** XlsxExtractionCellPageResponse */
        XlsxExtractionCellPageResponse: {
            /** Items */
            items: components["schemas"]["XlsxExtractionCellResponse"][];
            /** Limit */
            limit: number;
            /** Next After Row */
            next_after_row: number | null;
            /** Next After Column */
            next_after_column: number | null;
        };
        /** XlsxExtractionCellResponse */
        XlsxExtractionCellResponse: {
            /** Row Index */
            row_index: number;
            /** Column Index */
            column_index: number;
            /** Coordinate */
            coordinate: string;
            /** Value Type */
            value_type: string;
            /** Value */
            value: unknown | null;
            /** Formula */
            formula: string | null;
            /** Cached Value Type */
            cached_value_type: string | null;
            /** Cached Value */
            cached_value: unknown | null;
        };
        /** XlsxExtractionOperationResponse */
        XlsxExtractionOperationResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            operation_type: components["schemas"]["ProcessingOperationType"];
            status: components["schemas"]["ProcessingOperationStatus"];
            /** Attempt Count */
            attempt_count: number;
            /** Last Error Code */
            last_error_code: string | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /** XlsxExtractionResponse */
        XlsxExtractionResponse: {
            /**
             * File Asset Id
             * Format: uuid
             */
            file_asset_id: string;
            /** Processing Operation Id */
            processing_operation_id: string | null;
            /** Source Sha256 */
            source_sha256: string | null;
            /** Extractor Version */
            extractor_version: string;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** Title */
            title: string | null;
            /** Creator */
            creator: string | null;
            /** Workbook Created At */
            workbook_created_at: string | null;
            /** Workbook Modified At */
            workbook_modified_at: string | null;
            /** Date System */
            date_system: string;
            /** Worksheets */
            worksheets: components["schemas"]["XlsxExtractionWorksheetResponse"][];
        };
        /** XlsxExtractionWorksheetResponse */
        XlsxExtractionWorksheetResponse: {
            /**
             * Id
             * Format: uuid
             */
            id: string;
            /** Ordinal */
            ordinal: number;
            /** Name */
            name: string;
            /** Visibility */
            visibility: string;
            /** Min Row */
            min_row: number | null;
            /** Max Row */
            max_row: number | null;
            /** Min Column */
            min_column: number | null;
            /** Max Column */
            max_column: number | null;
        };
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
    liveness_check_health_live_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        [key: string]: string;
                    };
                };
            };
            /** @description An unexpected internal server error. */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    readiness_check_health_ready_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        [key: string]: unknown;
                    };
                };
            };
            /** @description An unexpected internal server error. */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
            /** @description One or more required dependencies are unavailable. */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    worker_health_check_health_workers_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        [key: string]: unknown;
                    };
                };
            };
            /** @description An unexpected internal server error. */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
            /** @description One or more worker types have no live worker. */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    metrics_snapshot_health_metrics_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        [key: string]: unknown;
                    };
                };
            };
        };
    };
    prometheus_metrics_snapshot_health_metrics_prometheus_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "text/plain": string;
                };
            };
        };
    };
    login_auth_login_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["LoginRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["AccessTokenResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_authenticated_user_auth_me_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["AuthenticatedUserResponse"];
                };
            };
        };
    };
    list_current_user_workspaces_workspaces_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkspaceListResponse"];
                };
            };
        };
    };
    list_projects_in_workspace_workspaces__workspace_id__projects_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                workspace_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProjectListResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    create_workspace_project_workspaces__workspace_id__projects_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                workspace_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ProjectCreateRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProjectSummary"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_workspace_members_workspaces__workspace_id__members_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                workspace_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkspaceMemberResponse"][];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    add_workspace_member_workspaces__workspace_id__members_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                workspace_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["CreateWorkspaceMembershipRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkspaceMemberResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    remove_workspace_member_workspaces__workspace_id__members__membership_id__delete: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                workspace_id: string;
                membership_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            204: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    update_workspace_member_workspaces__workspace_id__members__membership_id__patch: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                workspace_id: string;
                membership_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["UpdateWorkspaceMembershipRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkspaceMemberResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_project_file_assets_projects__project_id__files_get: {
        parameters: {
            query?: {
                limit?: number;
                after_created_at?: string | null;
                after_id?: string | null;
            };
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProjectFilePageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    register_project_file_endpoint_projects__project_id__files_post: {
        parameters: {
            query?: never;
            header: {
                "Idempotency-Key": string;
            };
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "multipart/form-data": components["schemas"]["Body_register_project_file_endpoint_projects__project_id__files_post"];
            };
        };
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileRegistrationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_file_asset_endpoint_files__file_asset_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileAssetResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    delete_file_asset_files__file_asset_id__delete: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileDeletionResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_project_registrations_projects__project_id__file_registrations_get: {
        parameters: {
            query?: {
                status?: components["schemas"]["FileRegistrationStatus"][] | null;
                ingestion_batch_id?: string | null;
                limit?: number;
                offset?: number;
            };
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileRegistrationPageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_file_registration_status_endpoint_projects__project_id__file_registrations__operation_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                operation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileRegistrationStatusResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_file_registration_events_projects__project_id__file_registrations__operation_id__events_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                operation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RegistrationEventResponse"][];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    retry_file_registration_projects__project_id__file_registrations__operation_id__retry_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                operation_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["RegistrationActionRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileRegistrationStatusResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    discard_file_registration_projects__project_id__file_registrations__operation_id__discard_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                operation_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["RegistrationActionRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileRegistrationStatusResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_ingestion_batches_projects__project_id__ingestion_batches_get: {
        parameters: {
            query?: {
                limit?: number;
                offset?: number;
            };
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["BatchPageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    create_ingestion_batch_projects__project_id__ingestion_batches_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["BatchCreateRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["BatchResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_ingestion_batch_projects__project_id__ingestion_batches__batch_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                batch_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["BatchResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    complete_ingestion_batch_projects__project_id__ingestion_batches__batch_id__complete_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                batch_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["BatchResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    cancel_ingestion_batch_projects__project_id__ingestion_batches__batch_id__cancel_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                batch_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["BatchResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_platform_registrations_platform_file_registrations_get: {
        parameters: {
            query?: {
                status?: components["schemas"]["FileRegistrationStatus"][] | null;
                project_id?: string | null;
                limit?: number;
                offset?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileRegistrationPageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    retry_platform_registration_platform_file_registrations__operation_id__retry_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                operation_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["RegistrationActionRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileRegistrationStatusResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    discard_platform_registration_platform_file_registrations__operation_id__discard_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                operation_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["RegistrationActionRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileRegistrationStatusResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_storage_findings_platform_storage_findings_get: {
        parameters: {
            query?: {
                include_resolved?: boolean;
                limit?: number;
                offset?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StorageFindingPageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    security_audit_events_platform_security_audit_events_get: {
        parameters: {
            query?: {
                action?: components["schemas"]["SecurityAuditAction"] | null;
                workspace_id?: string | null;
                actor_user_id?: string | null;
                limit?: number;
                offset?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SecurityAuditEventPage"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    delete_project_endpoint_projects__project_id__delete: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProcessingOperationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    ai_capabilities_ai_capabilities_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        [key: string]: unknown;
                    };
                };
            };
        };
    };
    ai_provider_diagnostics_ai_platform_diagnostics_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        [key: string]: unknown;
                    };
                };
            };
        };
    };
    list_project_ai_analyses_ai_projects__project_id__ai_analyses_get: {
        parameters: {
            query?: {
                limit?: number;
            };
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["AIAnalysisPage"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    submit_ai_analysis_ai_projects__project_id__ai_analyses_post: {
        parameters: {
            query?: never;
            header?: {
                "Idempotency-Key"?: string | null;
            };
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["AIAnalysisAdmissionRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["AIAnalysisResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_project_ai_analysis_ai_projects__project_id__ai_analyses__analysis_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                analysis_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["AIAnalysisResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    search_project_projects__project_id__search_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ProjectSearchRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProjectSearchResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_transformation_capabilities_projects__project_id__transformation_capabilities_get: {
        parameters: {
            query?: {
                source_format?: string | null;
                target_format?: string | null;
            };
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["TransformationCapabilitiesResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    start_project_inventory_endpoint_files__file_asset_id__project_inventory_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProjectInventoryOperationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_project_inventory_endpoint_processing_operations__operation_id__project_inventory_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                operation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProjectInventoryResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_reconstruction_projects_endpoint_projects__project_id__reconstruction_projects_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReconstructionProjectResponse"][];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    create_reconstruction_project_endpoint_projects__project_id__reconstruction_projects_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ReconstructionProjectCreate"];
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReconstructionProjectResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_reconstruction_project_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReconstructionProjectResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_reconstruction_jobs_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReconstructionJobResponse"][];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    create_reconstruction_job_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ReconstructionJobCreate"];
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReconstructionJobResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    cancel_reconstruction_job_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__cancel_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReconstructionJobResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    retry_reconstruction_job_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__retry_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReconstructionJobResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_validation_results_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__validation_results_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["GeneratedProjectValidationResultResponse"][];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_repair_attempts_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__repair_attempts_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReconstructionRepairAttemptResponse"][];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_generated_project_revisions_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__generated_revisions_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["GeneratedProjectRevisionResponse"][];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_generated_project_revision_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__generated_revisions__revision_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
                revision_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["GeneratedProjectRevisionResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    download_generated_project_revision_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__generated_revisions__revision_id__archive_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
                revision_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_output_packages_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__output_packages_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["OutputPackageResponse"][];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_output_package_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__output_packages__package_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
                package_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["OutputPackageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    download_output_package_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__output_packages__package_id__archive_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
                package_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_reconstruction_job_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReconstructionJobResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_reconstruction_analysis_artifacts_endpoint_projects__project_id__reconstruction_projects__reconstruction_project_id__jobs__job_id__analysis_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                reconstruction_project_id: string;
                job_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReconstructionAnalysisArtifactsResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_modernization_runs_endpoint_projects__project_id__modernization_runs_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ModernizationRunResponse"][];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    create_modernization_run_endpoint_projects__project_id__modernization_runs_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ModernizationRunCreate"];
            };
        };
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ModernizationRunResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_modernization_run_endpoint_projects__project_id__modernization_runs__run_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                run_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ModernizationRunResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    cancel_modernization_run_endpoint_projects__project_id__modernization_runs__run_id__cancel_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                run_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ModernizationRunResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_modernization_plan_endpoint_projects__project_id__modernization_runs__run_id__plan_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                project_id: string;
                run_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ModernizationPlanResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_file_activity_files__file_asset_id__activity_get: {
        parameters: {
            query?: {
                limit?: number;
                cursor?: string | null;
            };
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileActivityPageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_file_asset_content_endpoint_files__file_asset_id__content_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_file_asset_pdf_extraction_endpoint_files__file_asset_id__pdf_extraction_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["PdfExtractionResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    extract_file_asset_pdf_endpoint_files__file_asset_id__pdf_extraction_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["PdfExtractionOperationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_file_asset_docx_extraction_endpoint_files__file_asset_id__docx_extraction_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["DocxExtractionResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    extract_file_asset_docx_endpoint_files__file_asset_id__docx_extraction_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["DocxExtractionOperationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_file_asset_xlsx_extraction_endpoint_files__file_asset_id__xlsx_extraction_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["XlsxExtractionResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    extract_file_asset_xlsx_endpoint_files__file_asset_id__xlsx_extraction_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["XlsxExtractionOperationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_file_asset_xlsx_worksheet_cells_endpoint_files__file_asset_id__xlsx_extraction_worksheets__worksheet_id__cells_get: {
        parameters: {
            query?: {
                limit?: number;
                after_row?: number | null;
                after_column?: number | null;
            };
            header?: never;
            path: {
                file_asset_id: string;
                worksheet_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["XlsxExtractionCellPageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    create_xlsx_csv_transformation_endpoint_files__file_asset_id__xlsx_csv_transformations_post: {
        parameters: {
            query?: never;
            header: {
                "Idempotency-Key": string;
            };
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["XlsxCsvTransformationRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["XlsxCsvTransformationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_xlsx_csv_transformation_endpoint_files__file_asset_id__xlsx_csv_transformations__transformation_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
                transformation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["XlsxCsvTransformationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_xlsx_csv_transformation_content_endpoint_files__file_asset_id__xlsx_csv_transformations__transformation_id__content_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
                transformation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    create_csv_json_transformation_endpoint_files__file_asset_id__csv_json_transformations_post: {
        parameters: {
            query?: never;
            header: {
                "Idempotency-Key": string;
            };
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["CsvJsonTransformationRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["CsvJsonTransformationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_csv_json_transformation_endpoint_files__file_asset_id__csv_json_transformations__transformation_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
                transformation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["CsvJsonTransformationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_csv_json_transformation_content_endpoint_files__file_asset_id__csv_json_transformations__transformation_id__content_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
                transformation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    create_json_csv_transformation_endpoint_files__file_asset_id__json_csv_transformations_post: {
        parameters: {
            query?: never;
            header: {
                "Idempotency-Key": string;
            };
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["JsonCsvTransformationRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["CsvJsonTransformationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_json_csv_transformation_endpoint_files__file_asset_id__json_csv_transformations__transformation_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
                transformation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["CsvJsonTransformationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_json_csv_transformation_content_endpoint_files__file_asset_id__json_csv_transformations__transformation_id__content_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
                transformation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    create_transformation_endpoint_files__file_asset_id__transformations_post: {
        parameters: {
            query?: never;
            header: {
                "Idempotency-Key": string;
            };
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["TransformationRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["TransformationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_transformation_endpoint_files__file_asset_id__transformations__transformation_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
                transformation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["TransformationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_transformation_content_endpoint_files__file_asset_id__transformations__transformation_id__content_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
                transformation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_file_asset_csv_extraction_endpoint_files__file_asset_id__csv_extraction_get: {
        parameters: {
            query?: {
                limit?: number;
                after_sequence?: number;
            };
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["CsvExtractionPageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    extract_file_asset_csv_endpoint_files__file_asset_id__csv_extraction_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["CsvExtractionOperationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_file_asset_txt_extraction_endpoint_files__file_asset_id__txt_extraction_get: {
        parameters: {
            query?: {
                limit?: number;
                after_sequence?: number;
            };
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["TxtExtractionPageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    extract_file_asset_txt_endpoint_files__file_asset_id__txt_extraction_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                file_asset_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["TxtExtractionOperationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_processing_operation_endpoint_processing_operations__operation_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                operation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProcessingOperationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    worker_dashboard_platform_processing_operations_dashboard_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        [key: string]: unknown;
                    };
                };
            };
        };
    };
    list_operations_platform_processing_operations_get: {
        parameters: {
            query?: {
                status?: components["schemas"]["ProcessingOperationStatus"] | null;
                operation_type?: components["schemas"]["ProcessingOperationType"] | null;
                workspace_id?: string | null;
                project_id?: string | null;
                limit?: number;
                offset?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["OperationPage"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    list_operation_events_platform_processing_operations_events_get: {
        parameters: {
            query?: {
                operation_id?: string | null;
                project_id?: string | null;
                limit?: number;
                offset?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["OperationEventPage"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    operation_details_platform_processing_operations__operation_id__get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                operation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["OperationItem"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    retry_operation_platform_processing_operations__operation_id__retry_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                operation_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["OperationActionRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["OperationActionResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    recover_operation_platform_processing_operations__operation_id__recover_post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                operation_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["OperationActionRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["OperationActionResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
}
