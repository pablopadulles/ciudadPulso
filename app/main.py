"""
app/main.py
───────────
FastAPI application — punto de entrada principal.

Endpoints:
  /auth          → login, registro, token
  /cities        → CRUD de ciudades
  /cities/{id}/scan    → disparar escaneo (Celery)
  /cities/{id}/results → resultados paginados con cache Redis
  /cities/{id}/stats   → estadísticas agregadas con cache Redis
  /scans/{job_id}      → estado del escaneo en tiempo real
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager
import logging

from app.config import get_settings
from app.database import async_engine
from app.models import Base

settings = get_settings()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Crea las tablas al iniciar si no existen."""
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Base de datos inicializada")
    yield
    await async_engine.dispose()


app = FastAPI(
    title="CiudadPulso API",
    description="Inteligencia municipal en tiempo real — Backend API",
    version="1.0.0",
    lifespan=lifespan,
)

# ── CORS ─────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── ROUTERS ──────────────────────────────────────────────────
from app.routers import auth, cities, scans

app.include_router(auth.router,   prefix="/auth",   tags=["Auth"])
app.include_router(cities.router, prefix="/cities", tags=["Cities"])
app.include_router(scans.router,  prefix="/scans",  tags=["Scans"])


@app.get("/health")
async def health():
    return {"status": "ok", "service": "ciudadpulso-api"}
