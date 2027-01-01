from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware

import backend.app.models.processing_operation  # noqa: F401
import backend.app.models.reconstruction  # noqa: F401
import backend.app.models.user  # noqa: F401
import backend.app.models.workspace  # noqa: F401
import backend.app.models.workspace_membership  # noqa: F401
from backend.app.api.ai_analyses import router as ai_analyses_router
from backend.app.api.auth import router as auth_router
from backend.app.api.csv_extraction import router as csv_extraction_router
from backend.app.api.csv_json_transformation import router as csv_json_transformation_router
from backend.app.api.docx_extraction import router as docx_extraction_router
from backend.app.api.file_activity import router as file_activity_router
from backend.app.api.file_content import router as file_content_router
from backend.app.api.file_registration import router as file_registration_router
from backend.app.api.health import router as health_router
from backend.app.api.ingestion_batches import router as ingestion_batches_router
from backend.app.api.modernization import router as modernization_router
from backend.app.api.pdf_extraction import router as pdf_extraction_router
from backend.app.api.processing_operations import router as processing_operations_router
from backend.app.api.project_deletion import router as project_deletion_router
from backend.app.api.project_files import router as project_files_router
from backend.app.api.project_inventory import router as project_inventory_router
from backend.app.api.project_search import router as project_search_router
from backend.app.api.reconstruction import router as reconstruction_router
from backend.app.api.registration_recovery import (
    platform_router as registration_operations_router,
)
from backend.app.api.registration_recovery import router as registration_recovery_router
from backend.app.api.security_audit import router as security_audit_router
from backend.app.api.storage_operations import router as storage_operations_router
from backend.app.api.transformation_capabilities import router as transformation_capabilities_router
from backend.app.api.transformations import router as transformations_router
from backend.app.api.txt_extraction import router as txt_extraction_router
from backend.app.api.worker_operations import router as worker_operations_router
from backend.app.api.workspace_catalog import router as workspace_catalog_router
from backend.app.api.workspace_memberships import router as workspace_memberships_router
from backend.app.api.xlsx_csv_transformation import router as xlsx_csv_transformation_router
from backend.app.api.xlsx_extraction import router as xlsx_extraction_router
from backend.app.core.config import get_settings
from backend.app.core.exceptions import register_exception_handlers
from backend.app.core.lifespan import lifespan
from backend.app.core.rate_limit import ApiRateLimiter, ApiRateLimitMiddleware, RequestClass
from backend.app.core.redis import rate_limit_redis_client
from backend.app.core.request_body_limit import BodyPace, RequestBodyLimitMiddleware
from backend.app.core.request_context import RequestContextMiddleware
from backend.app.core.transfer_admission import DownloadAdmissionMiddleware, TransferSlots

app = FastAPI(
    title="ForgeStruct API",
    description="Universal File Intelligence and Transformation Platform",
    version="0.1.0",
    lifespan=lifespan,
)

register_exception_handlers(app)

settings = get_settings()
app.state.upload_slots = TransferSlots(
    settings.api_max_concurrent_uploads,
    per_user_limit=settings.api_max_concurrent_uploads_per_user,
)
app.state.download_slots = TransferSlots(
    settings.api_max_concurrent_downloads,
    per_user_limit=settings.api_max_concurrent_downloads_per_user,
)
if settings.app_env in {"staging", "production"}:
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[host.strip() for host in settings.allowed_hosts.split(",")],
    )

app.add_middleware(
    RequestBodyLimitMiddleware,
    max_request_body_bytes=settings.api_max_request_body_bytes,
    max_upload_size_bytes=settings.max_upload_size_bytes,
    pace=BodyPace(
        idle_timeout_seconds=settings.api_body_idle_timeout_seconds,
        grace_seconds=settings.api_body_grace_seconds,
        min_bytes_per_second=settings.api_body_min_bytes_per_second,
    ),
)
app.add_middleware(DownloadAdmissionMiddleware, slots=app.state.download_slots)
app.state.api_rate_limiter = ApiRateLimiter(
    rate_limit_redis_client,
    {
        RequestClass.READ: settings.api_rate_limit_read_per_minute,
        RequestClass.WRITE: settings.api_rate_limit_write_per_minute,
        RequestClass.UPLOAD: settings.api_rate_limit_upload_per_minute,
        RequestClass.ANONYMOUS: settings.api_rate_limit_anonymous_per_minute,
    },
    process_count=settings.api_rate_limit_process_count,
)
app.add_middleware(ApiRateLimitMiddleware, limiter=app.state.api_rate_limiter)
app.add_middleware(RequestContextMiddleware)

app.include_router(
    health_router,
    prefix="/health",
)

app.include_router(auth_router, prefix="/auth")
app.include_router(workspace_catalog_router, prefix="/workspaces")
app.include_router(workspace_memberships_router, prefix="/workspaces")

app.include_router(file_registration_router)
app.include_router(registration_recovery_router)
app.include_router(ingestion_batches_router)
app.include_router(
    registration_operations_router,
    prefix="/platform/file-registrations",
)
app.include_router(storage_operations_router, prefix="/platform/storage")
app.include_router(security_audit_router, prefix="/platform/security")
app.include_router(project_deletion_router)
app.include_router(ai_analyses_router, prefix="/ai")
app.include_router(project_files_router)
app.include_router(project_search_router)
app.include_router(transformation_capabilities_router)
app.include_router(project_inventory_router)
app.include_router(reconstruction_router)
app.include_router(modernization_router)
app.include_router(file_activity_router, prefix="/files")
app.include_router(file_content_router, prefix="/files")

app.include_router(
    pdf_extraction_router,
    prefix="/files",
)

app.include_router(
    docx_extraction_router,
    prefix="/files",
)

app.include_router(
    xlsx_extraction_router,
    prefix="/files",
)

app.include_router(
    xlsx_csv_transformation_router,
    prefix="/files",
)

app.include_router(
    csv_json_transformation_router,
    prefix="/files",
)
app.include_router(
    transformations_router,
    prefix="/files",
)

app.include_router(
    csv_extraction_router,
    prefix="/files",
)

app.include_router(
    txt_extraction_router,
    prefix="/files",
)

app.include_router(
    processing_operations_router,
    prefix="/processing-operations",
)
app.include_router(
    worker_operations_router,
    prefix="/platform/processing-operations",
)
