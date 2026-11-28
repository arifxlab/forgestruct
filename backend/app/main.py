from backend.app.api.health import router as health_router
from backend.app.core.lifespan import lifespan
from fastapi import FastAPI

app = FastAPI(
    title="ForgeStruct API",
    description="Universal File Intelligence and Transformation Platform",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(
    health_router,
    prefix="/health",
)
