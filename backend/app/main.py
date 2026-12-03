from fastapi import FastAPI

from backend.app.api.health import router as health_router
from backend.app.api.pdf_extraction import router as pdf_extraction_router
from backend.app.core.exceptions import register_exception_handlers
from backend.app.core.lifespan import lifespan
from backend.app.core.request_context import RequestContextMiddleware

app = FastAPI(
    title="ForgeStruct API",
    description="Universal File Intelligence and Transformation Platform",
    version="0.1.0",
    lifespan=lifespan,
)

register_exception_handlers(app)

app.add_middleware(RequestContextMiddleware)

app.include_router(
    health_router,
    prefix="/health",
)

app.include_router(
    pdf_extraction_router,
    prefix="/files",
)
