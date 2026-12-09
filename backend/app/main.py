"""Job Hunter AI FastAPI application entrypoint."""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import router as api_router
from app.config import settings
from app.services import orchestrator_client


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: check orchestrator connection if configured
    if orchestrator_client.is_configured():
        connected = await orchestrator_client.health_check()
        if connected:
            print(f"[Job Hunter] Connected to Local AI Orchestrator at {settings.orchestrator_api_url}")
        else:
            print(f"[Job Hunter] Could not connect to Local AI Orchestrator at {settings.orchestrator_api_url}")
    yield


app = FastAPI(
    title="Job Hunter AI",
    description="Automatiza la búsqueda de empleo, análisis de ofertas, generación de CV y gestión de postulaciones.",
    version=settings.app_version,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api")


@app.get("/")
def root():
    return {
        "name": settings.app_name,
        "version": settings.app_version,
        "docs": "/docs",
        "health": "/api/health",
    }
