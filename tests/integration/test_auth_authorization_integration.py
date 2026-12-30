from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from backend.app.core.auth import (
    create_access_token,
    hash_password,
)
from backend.app.core.config import get_settings
from backend.app.core.redis import redis_client
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.main import app
from backend.app.models.ai_analysis import AIAnalysis
from backend.app.models.enums import (
    FileAssetStatus,
    FileRegistrationStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.pdf_extraction import PdfExtraction, PdfExtractionPage
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)
from fastapi_limiter import FastAPILimiter
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select


@pytest.mark.asyncio(loop_scope="module")
async def test_authentication_roles_and_cross_tenant_resource_isolation() -> None:
    password = "sprint nine integration password"
    owner_a = User(
        email=f"owner-a-{uuid4()}@example.test",
        password_hash=hash_password(password),
        is_platform_operator=True,
    )
    owner_b = User(email=f"owner-b-{uuid4()}@example.test", password_hash=hash_password(password))
    viewer_b = User(email=f"viewer-b-{uuid4()}@example.test", password_hash=hash_password(password))
    member_c = User(email=f"member-c-{uuid4()}@example.test", password_hash=hash_password(password))
    workspace_a = Workspace(name=f"Auth workspace A {uuid4()}")
    workspace_b = Workspace(name=f"Auth workspace B {uuid4()}")
    project_a = Project(workspace=workspace_a, name=f"Auth project A {uuid4()}")
    project_b = Project(workspace=workspace_b, name=f"Auth project B {uuid4()}")
    operation_id = uuid4()
    registration_id = uuid4()
    asset_id = uuid4()
    asset_a_id = uuid4()
    ai_asset_id = uuid4()
    extraction_id = uuid4()
    xlsx_operation_id = uuid4()
    purge_operation_id = uuid4()
    xlsx_extraction_id = uuid4()
    xlsx_worksheet_id = uuid4()
    ai_analysis_id = uuid4()
    ai_analysis_operation_id = uuid4()
    try:
        async with AsyncSessionFactory() as setup_session, setup_session.begin():
            owner_a.id = uuid4()
            owner_b.id = uuid4()
            viewer_b.id = uuid4()
            member_c.id = uuid4()
            workspace_a.id = uuid4()
            workspace_b.id = uuid4()
            project_a.id = uuid4()
            project_b.id = uuid4()
            project_a.workspace = workspace_a
            project_b.workspace = workspace_b
            setup_session.add_all(
                [
                    owner_a,
                    owner_b,
                    viewer_b,
                    member_c,
                    workspace_a,
                    workspace_b,
                    WorkspaceMembership(
                        workspace=workspace_a,
                        user=owner_a,
                        role=WorkspaceRole.OWNER,
                    ),
                    WorkspaceMembership(
                        workspace=workspace_a,
                        user=owner_b,
                        role=WorkspaceRole.ADMIN,
                    ),
                    WorkspaceMembership(
                        workspace=workspace_b,
                        user=owner_b,
                        role=WorkspaceRole.OWNER,
                    ),
                    WorkspaceMembership(
                        workspace=workspace_b,
                        user=viewer_b,
                        role=WorkspaceRole.VIEWER,
                    ),
                    project_a,
                    project_b,
                ]
            )
            await setup_session.flush()

        registration = FileRegistrationOperation(
            id=registration_id,
            project_id=project_b.id,
            idempotency_key=f"auth-{uuid4()}",
            request_fingerprint="a" * 64,
            staging_key=str(uuid4()),
            original_filename="report.pdf",
            size_bytes=1,
            sha256="b" * 64,
            storage_key=str(uuid4()),
        )
        asset = FileAsset(
            id=asset_id,
            project_id=project_b.id,
            original_filename="report.pdf",
            size_bytes=1,
            sha256="c" * 64,
            storage_key=str(uuid4()),
            status=FileAssetStatus.AVAILABLE,
        )
        asset_a = FileAsset(
            id=asset_a_id,
            project_id=project_a.id,
            original_filename="member-report.pdf",
            size_bytes=1,
            sha256="d" * 64,
            storage_key=str(uuid4()),
            status=FileAssetStatus.AVAILABLE,
        )
        ai_asset = FileAsset(
            id=ai_asset_id,
            project_id=project_a.id,
            original_filename="ai-analysis-source.txt",
            size_bytes=1,
            sha256="9" * 64,
            storage_key=str(uuid4()),
            status=FileAssetStatus.AVAILABLE,
        )
        processing_operation = ProcessingOperation(
            id=operation_id,
            file_asset_id=asset.id,
            operation_type=ProcessingOperationType.PDF_EXTRACTION,
        )
        extraction = PdfExtraction(
            id=extraction_id,
            file_asset_id=asset.id,
            page_count=1,
            title="Private result",
            pages=[PdfExtractionPage(page_number=1, text="Private extracted text")],
        )
        xlsx_operation = ProcessingOperation(
            id=xlsx_operation_id,
            file_asset_id=asset.id,
            operation_type=ProcessingOperationType.XLSX_EXTRACTION,
        )
        purge_operation = ProcessingOperation(
            id=purge_operation_id,
            file_asset_id=asset.id,
            operation_type=ProcessingOperationType.FILE_PURGE,
        )
        ai_analysis_operation = ProcessingOperation(
            id=ai_analysis_operation_id,
            file_asset_id=ai_asset.id,
            operation_type=ProcessingOperationType.AI_ANALYSIS,
            operation_key=f"ai-auth-{uuid4()}",
            status=ProcessingOperationStatus.COMPLETED,
        )
        ai_analysis = AIAnalysis(
            id=ai_analysis_id,
            project_id=project_a.id,
            processing_operation_id=ai_analysis_operation_id,
            analysis_type="file_intelligence",
            idempotency_key=f"ai-auth-{uuid4()}",
            request_fingerprint="e" * 64,
            sources=[
                {
                    "file_id": str(ai_asset.id),
                    "filename": ai_asset.original_filename,
                    "sha256": ai_asset.sha256,
                    "ordinal": 0,
                }
            ],
            context_sha256="f" * 64,
            provider="gemini",
            model="gemini-3.8-flash",
            result={
                "analysis_type": "file_intelligence",
                "summary": "Private project analysis.",
                "findings": [
                    {
                        "title": "Selected source",
                        "details": "The authorized analysis includes its selected source.",
                        "classification": "observed_fact",
                        "confidence": 1.0,
                        "evidence": [
                            {
                                "source_file_id": str(ai_asset.id),
                                "label": "Seeded source",
                            }
                        ],
                    }
                ],
                "recommendations": [],
                "limitations": [],
            },
            usage={"input_tokens": 30, "output_tokens": 20},
        )
        xlsx_extraction = XlsxExtraction(
            id=xlsx_extraction_id,
            file_asset_id=asset.id,
            title="Private workbook result",
            date_system="1900",
            worksheets=[
                XlsxExtractionWorksheet(
                    id=xlsx_worksheet_id,
                    ordinal=0,
                    name="Private sheet",
                    visibility="visible",
                    min_row=1,
                    max_row=1,
                    min_column=1,
                    max_column=1,
                    cells=[
                        XlsxExtractionCell(
                            row_index=1,
                            column_index=1,
                            coordinate="A1",
                            value_type="string",
                            value="Private cell value",
                        )
                    ],
                )
            ],
        )
        async with AsyncSessionFactory() as setup_session, setup_session.begin():
            setup_session.add_all(
                [
                    registration,
                    asset,
                    asset_a,
                    ai_asset,
                    processing_operation,
                    extraction,
                    xlsx_operation,
                    purge_operation,
                    ai_analysis_operation,
                    xlsx_extraction,
                ]
            )
            await setup_session.flush()
            setup_session.add(ai_analysis)
            await setup_session.flush()
        settings = get_settings()
        owner_a_token = create_access_token(owner_a.id, settings)
        owner_b_token = create_access_token(owner_b.id, settings)
        viewer_b_token = create_access_token(viewer_b.id, settings)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/auth/login",
                json={"email": owner_a.email.upper(), "password": password},
            )
            assert login.status_code == 200
            assert login.json()["token_type"] == "bearer"
            assert login.json()["expires_in"] == settings.access_token_expire_minutes * 60
            valid_token = login.json()["access_token"]
            assert (
                await client.get("/auth/me", headers={"Authorization": f"Bearer {valid_token}"})
            ).status_code == 200

            expired_token = jwt.encode(
                {
                    "sub": str(owner_a.id),
                    "iss": settings.auth_token_issuer,
                    "iat": 1,
                    "exp": 2,
                    "token_type": "access",
                },
                settings.secret_key.get_secret_value(),
                algorithm="HS256",
            )
            expired_auth = await client.get(
                "/auth/me",
                headers={"Authorization": f"Bearer {expired_token}"},
            )
            assert expired_auth.status_code == 401

            bad_password = await client.post(
                "/auth/login",
                json={"email": owner_a.email, "password": "incorrect password"},
            )
            unknown_user = await client.post(
                "/auth/login",
                json={"email": f"unknown-{uuid4()}@example.test", "password": password},
            )
            assert bad_password.status_code == unknown_user.status_code == 401
            assert bad_password.json()["error"]["code"] == unknown_user.json()["error"]["code"]
            assert (
                bad_password.json()["error"]["message"] == unknown_user.json()["error"]["message"]
            )

            missing_auth = await client.get(f"/files/{asset.id}")
            unauthenticated_content = await client.get(f"/files/{asset.id}/content")
            unauthenticated_xlsx_result = await client.get(f"/files/{asset.id}/xlsx-extraction")
            unauthenticated_xlsx_admission = await client.post(f"/files/{asset.id}/xlsx-extraction")
            invalid_auth = await client.get(
                f"/files/{asset.id}",
                headers={"Authorization": "Bearer invalid.token.value"},
            )
            assert (
                missing_auth.status_code
                == unauthenticated_content.status_code
                == invalid_auth.status_code
                == 401
            )
            assert (
                unauthenticated_xlsx_result.status_code
                == unauthenticated_xlsx_admission.status_code
                == 401
            )
            assert missing_auth.json()["error"]["code"] == invalid_auth.json()["error"]["code"]
            assert (
                missing_auth.json()["error"]["message"] == invalid_auth.json()["error"]["message"]
            )

            owner_headers = {"Authorization": f"Bearer {owner_a_token}"}
            viewer_headers = {"Authorization": f"Bearer {viewer_b_token}"}
            disabled_settings = get_settings().model_copy(
                update={"ai_provider": "none", "gemini_api_key": None}
            )
            app.dependency_overrides[get_settings] = lambda: disabled_settings
            try:
                capabilities = await client.get("/ai/capabilities", headers=owner_headers)
                assert capabilities.status_code == 200
                assert capabilities.json()["status"] == "disabled"
                operator_diagnostics = await client.get(
                    "/ai/platform/diagnostics",
                    headers=owner_headers,
                )
                non_operator_diagnostics = await client.get(
                    "/ai/platform/diagnostics",
                    headers={"Authorization": f"Bearer {owner_b_token}"},
                )
                assert operator_diagnostics.status_code == 200
                assert non_operator_diagnostics.status_code == 403

                visible_analyses = await client.get(
                    f"/ai/projects/{project_a.id}/ai-analyses",
                    headers=owner_headers,
                )
                hidden_project_analyses = await client.get(
                    f"/ai/projects/{project_a.id}/ai-analyses",
                    headers=viewer_headers,
                )
                hidden_analysis_detail = await client.get(
                    f"/ai/projects/{project_b.id}/ai-analyses/{ai_analysis_id}",
                    headers=viewer_headers,
                )
                assert visible_analyses.status_code == 200
                assert visible_analyses.json()["items"][0]["id"] == str(ai_analysis_id)
                assert hidden_project_analyses.status_code == 404
                assert hidden_analysis_detail.status_code == 404

                unavailable_submission = await client.post(
                    f"/ai/projects/{project_a.id}/ai-analyses",
                    headers={**owner_headers, "Idempotency-Key": "auth-ai-disabled"},
                    json={
                        "analysis_type": "file_intelligence",
                        "source_file_ids": [str(ai_asset.id)],
                    },
                )
                unauthorized_submission = await client.post(
                    f"/ai/projects/{project_b.id}/ai-analyses",
                    headers=viewer_headers,
                    json={
                        "analysis_type": "file_intelligence",
                        "source_file_ids": [str(asset.id)],
                    },
                )
                assert unavailable_submission.status_code == 503
                assert unauthorized_submission.status_code == 403
            finally:
                app.dependency_overrides.pop(get_settings, None)

            metrics = await client.get("/health/metrics", headers=owner_headers)
            assert metrics.status_code == 200
            metrics_payload = metrics.json()
            assert set(metrics_payload) == {
                "window_days",
                "discarded_registration_objects",
                "volumes",
                "transfers",
                "storage_reconciliation",
                "registration_operations",
                "operation_backlog",
                "processing_operations",
                "expired_processing_leases",
                "registration_staging_cleanup",
                "worker_processes",
            }
            assert metrics_payload["window_days"] == 30
            assert metrics_payload["worker_processes"]["active_worker_count"] >= 0
            assert metrics_payload["worker_processes"]["stale_worker_count"] >= 0
            assert metrics_payload["registration_operations"]["by_status"].get("pending", 0) >= 1
            assert metrics_payload["processing_operations"]["by_status"].get("pending", 0) >= 1
            assert (
                metrics_payload["registration_operations"]["oldest_pending_age_seconds"] is not None
            )
            assert (
                metrics_payload["processing_operations"]["oldest_pending_age_seconds"] is not None
            )
            assert metrics_payload["registration_operations"]["retry_count"] >= 0
            assert metrics_payload["processing_operations"]["retry_count"] >= 0

            admin_metrics = await client.get(
                "/health/metrics",
                headers={"Authorization": f"Bearer {owner_b_token}"},
            )
            viewer_metrics = await client.get("/health/metrics", headers=viewer_headers)
            assert admin_metrics.status_code == viewer_metrics.status_code == 403

            old_created_at = datetime.now(UTC) - timedelta(days=31)
            old_registration = FileRegistrationOperation(
                id=uuid4(),
                project_id=project_a.id,
                status=FileRegistrationStatus.NEEDS_ATTENTION,
                idempotency_key=f"old-metrics-{uuid4()}",
                request_fingerprint="f" * 64,
                staging_key=str(uuid4()),
                original_filename="old.pdf",
                size_bytes=1,
                sha256="e" * 64,
                storage_key=str(uuid4()),
                attempt_count=9,
                created_at=old_created_at,
            )
            old_processing = ProcessingOperation(
                id=uuid4(),
                file_asset_id=asset_a.id,
                operation_type=ProcessingOperationType.PDF_EXTRACTION,
                status=ProcessingOperationStatus.NEEDS_ATTENTION,
                attempt_count=9,
                created_at=old_created_at,
            )
            async with AsyncSessionFactory() as setup_session, setup_session.begin():
                setup_session.add_all([old_registration, old_processing])

            after_old_operations = await client.get("/health/metrics", headers=owner_headers)
            assert after_old_operations.status_code == 200
            after_metrics_payload = after_old_operations.json()
            for category in ("registration_operations", "processing_operations"):
                assert (
                    after_metrics_payload[category]["by_status"]
                    == metrics_payload[category]["by_status"]
                )
                assert (
                    after_metrics_payload[category]["retry_count"]
                    == metrics_payload[category]["retry_count"]
                )
                assert (
                    after_metrics_payload[category]["last_attempt_duration"]
                    == metrics_payload[category]["last_attempt_duration"]
                )
                original_pending_age = metrics_payload[category]["oldest_pending_age_seconds"]
                updated_pending_age = after_metrics_payload[category]["oldest_pending_age_seconds"]
                if original_pending_age is not None and updated_pending_age is not None:
                    assert abs(updated_pending_age - original_pending_age) < 10
            assert (
                after_metrics_payload["expired_processing_leases"]
                == metrics_payload["expired_processing_leases"]
            )
            async with (
                AsyncSessionFactory() as cleanup_metrics_session,
                cleanup_metrics_session.begin(),
            ):
                await cleanup_metrics_session.execute(
                    delete(ProcessingOperation).where(ProcessingOperation.id == old_processing.id)
                )
            unknown_project_id = uuid4()
            unknown_asset_id = uuid4()
            unknown_operation_id = uuid4()

            hidden_responses = [
                await client.get(
                    f"/projects/{project_b.id}/file-registrations/{registration.id}",
                    headers=owner_headers,
                ),
                await client.get(
                    f"/projects/{unknown_project_id}/file-registrations/{registration.id}",
                    headers=owner_headers,
                ),
                await client.get(f"/files/{asset.id}", headers=owner_headers),
                await client.get(f"/files/{asset.id}/content", headers=owner_headers),
                await client.get(f"/files/{unknown_asset_id}", headers=owner_headers),
                await client.delete(f"/files/{asset.id}", headers=owner_headers),
                await client.get(
                    f"/processing-operations/{processing_operation.id}", headers=owner_headers
                ),
                await client.get(
                    f"/processing-operations/{unknown_operation_id}", headers=owner_headers
                ),
                await client.get(
                    f"/processing-operations/{xlsx_operation_id}", headers=owner_headers
                ),
                await client.get(
                    f"/processing-operations/{purge_operation_id}", headers=owner_headers
                ),
                await client.get(f"/files/{asset.id}/pdf-extraction", headers=owner_headers),
                await client.get(
                    f"/files/{unknown_asset_id}/pdf-extraction", headers=owner_headers
                ),
                await client.get(f"/files/{asset.id}/xlsx-extraction", headers=owner_headers),
                await client.get(
                    f"/files/{asset_a.id}/xlsx-extraction/worksheets/{xlsx_worksheet_id}/cells",
                    headers=owner_headers,
                ),
                await client.post(
                    f"/files/{asset.id}/pdf-extraction",
                    headers=owner_headers,
                ),
                await client.post(
                    f"/files/{asset.id}/xlsx-extraction",
                    headers=owner_headers,
                ),
                await client.post(
                    f"/projects/{project_b.id}/files",
                    headers={**owner_headers, "Idempotency-Key": f"auth-{uuid4()}"},
                    files={"upload": ("report.pdf", b"untrusted", "application/pdf")},
                ),
            ]
            assert all(response.status_code == 404 for response in hidden_responses)
            hidden_response_details = {
                (response.json()["error"]["code"], response.json()["error"]["message"])
                for response in hidden_responses
            }
            assert len(hidden_response_details) == 1

            viewer_read = await client.get(f"/files/{asset.id}", headers=viewer_headers)
            viewer_delete = await client.delete(f"/files/{asset.id}", headers=viewer_headers)
            viewer_txt_write = await client.post(
                f"/files/{asset.id}/txt-extraction",
                headers=viewer_headers,
            )
            viewer_xlsx_read = await client.get(
                f"/files/{asset.id}/xlsx-extraction",
                headers=viewer_headers,
            )
            viewer_xlsx_cells = await client.get(
                f"/files/{asset.id}/xlsx-extraction/worksheets/{xlsx_worksheet_id}/cells",
                headers=viewer_headers,
            )
            viewer_write = await client.post(
                f"/files/{asset.id}/pdf-extraction",
                headers=viewer_headers,
            )
            viewer_xlsx_write = await client.post(
                f"/files/{asset.id}/xlsx-extraction",
                headers=viewer_headers,
            )
            viewer_members = await client.get(
                f"/workspaces/{workspace_b.id}/members",
                headers=viewer_headers,
            )
            assert viewer_read.status_code == 200
            assert viewer_delete.status_code == 403
            assert viewer_txt_write.status_code == 403
            assert viewer_xlsx_read.status_code == 200
            assert viewer_xlsx_cells.status_code == 200
            assert viewer_xlsx_cells.json()["items"][0]["value"] == "Private cell value"
            assert viewer_write.status_code == 403
            assert viewer_xlsx_write.status_code == 403
            assert viewer_members.status_code == 403

            owner_members = await client.get(
                f"/workspaces/{workspace_a.id}/members",
                headers=owner_headers,
            )
            assert owner_members.status_code == 200
            assert owner_members.json()[0]["role"] == WorkspaceRole.OWNER.value

            add_member = await client.post(
                f"/workspaces/{workspace_a.id}/members",
                headers=owner_headers,
                json={"email": member_c.email, "role": WorkspaceRole.MEMBER.value},
            )
            assert add_member.status_code == 201
            member_id = add_member.json()["id"]
            member_headers = {
                "Authorization": f"Bearer {create_access_token(member_c.id, settings)}"
            }
            member_purge_status = await client.get(
                f"/processing-operations/{purge_operation_id}", headers=member_headers
            )
            member_purge_details = await client.get(
                f"/platform/processing-operations/{purge_operation_id}", headers=member_headers
            )
            member_purge_retry = await client.post(
                f"/platform/processing-operations/{purge_operation_id}/retry",
                headers=member_headers,
            )
            member_purge_recover = await client.post(
                f"/platform/processing-operations/{purge_operation_id}/recover",
                headers=member_headers,
            )
            assert member_purge_status.status_code == 404
            assert member_purge_details.status_code == 403
            assert member_purge_retry.status_code == member_purge_recover.status_code == 403
            member_txt_read = await client.get(
                f"/files/{asset.id}/txt-extraction",
                headers=member_headers,
            )
            member_txt_write = await client.post(
                f"/files/{asset.id}/txt-extraction",
                headers=member_headers,
            )
            assert member_txt_read.status_code == member_txt_write.status_code == 404
            member_read = await client.get(f"/files/{asset_a.id}", headers=member_headers)
            async with AsyncSessionFactory() as inspection_session:
                persisted_asset = await inspection_session.get(FileAsset, asset_a.id)
                existing_processing = await inspection_session.scalar(
                    select(ProcessingOperation.id).where(
                        ProcessingOperation.file_asset_id == asset_a.id
                    )
                )
                existing_extraction = await inspection_session.scalar(
                    select(PdfExtraction.id).where(PdfExtraction.file_asset_id == asset_a.id)
                )
            assert asset_a.id != asset.id
            assert persisted_asset is not None
            assert persisted_asset.status == FileAssetStatus.AVAILABLE
            assert existing_processing is None
            assert existing_extraction is None
            member_write = await client.post(
                f"/files/{asset_a.id}/pdf-extraction",
                headers=member_headers,
            )
            member_txt_write_same_workspace = await client.post(
                f"/files/{asset_a.id}/txt-extraction",
                headers=member_headers,
            )
            assert member_read.status_code == 200
            assert member_write.status_code == 202, member_write.text
            assert member_txt_write_same_workspace.status_code == 202
            admin_headers = {"Authorization": f"Bearer {create_access_token(owner_b.id, settings)}"}
            admin_members = await client.get(
                f"/workspaces/{workspace_a.id}/members",
                headers=admin_headers,
            )
            assert admin_members.status_code == 200, admin_members.text
            denied_admin_promotion = await client.post(
                f"/workspaces/{workspace_a.id}/members",
                headers=admin_headers,
                json={"email": member_c.email, "role": WorkspaceRole.ADMIN.value},
            )
            denied_owner_removal = await client.delete(
                f"/workspaces/{workspace_a.id}/members/{owner_members.json()[0]['id']}",
                headers=admin_headers,
            )
            assert denied_admin_promotion.status_code == 403
            assert denied_owner_removal.status_code == 403

            remove_last_owner = await client.delete(
                f"/workspaces/{workspace_a.id}/members/{owner_members.json()[0]['id']}",
                headers=owner_headers,
            )
            assert remove_last_owner.status_code == 409

            update_member = await client.patch(
                f"/workspaces/{workspace_a.id}/members/{member_id}",
                headers=owner_headers,
                json={"role": WorkspaceRole.VIEWER.value},
            )
            assert update_member.status_code == 200
            assert update_member.json()["role"] == WorkspaceRole.VIEWER.value

            removed_member = await client.delete(
                f"/workspaces/{workspace_a.id}/members/{member_id}",
                headers=owner_headers,
            )
            assert removed_member.status_code == 204

    finally:
        async with AsyncSessionFactory() as cleanup_session, cleanup_session.begin():
            await cleanup_session.execute(
                delete(ProcessingOperation).where(
                    ProcessingOperation.file_asset_id.in_([asset_id, asset_a_id, ai_asset_id])
                )
            )
            await cleanup_session.execute(
                delete(PdfExtraction).where(PdfExtraction.id == extraction_id)
            )
            await cleanup_session.execute(
                delete(FileAsset).where(FileAsset.id.in_([asset_id, asset_a_id, ai_asset_id]))
            )
            await cleanup_session.execute(
                delete(FileRegistrationOperation).where(
                    FileRegistrationOperation.project_id.in_([project_a.id, project_b.id])
                )
            )
            await cleanup_session.execute(
                delete(Project).where(Project.id.in_([project_a.id, project_b.id]))
            )
            await cleanup_session.execute(
                delete(WorkspaceMembership).where(
                    WorkspaceMembership.workspace_id.in_([workspace_a.id, workspace_b.id])
                )
            )
            await cleanup_session.execute(
                delete(Workspace).where(Workspace.id.in_([workspace_a.id, workspace_b.id]))
            )
            await cleanup_session.execute(
                delete(User).where(User.id.in_([owner_a.id, owner_b.id, viewer_b.id, member_c.id]))
            )
        await redis_client.connection_pool.disconnect()
        FastAPILimiter.redis = None
        FastAPILimiter.lua_sha = None
        await dispose_database_engine()
