from backend.app.api.health import router as health_router
from backend.app.core.lifespan import lifespan
from backend.app.core.request_context import RequestContextMiddleware
from fastapi import FastAPI

app = FastAPI(
    title="ForgeStruct API",
    description="Universal File Intelligence and Transformation Platform",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(RequestContextMiddleware)

app.include_router(
    health_router,
    prefix="/health",
)
