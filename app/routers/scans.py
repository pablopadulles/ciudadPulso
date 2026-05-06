"""
app/routers/scans.py
─────────────────────
Estado de los jobs de escaneo — para polling del frontend.
"""
import json
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import get_async_db, get_async_redis, cache_get
from app.models import ScanJob
from app.routers.auth import get_current_user

router = APIRouter()


@router.get("/{job_id}")
async def get_scan_status(
    job_id: int,
    db: AsyncSession = Depends(get_async_db),
    user = Depends(get_current_user),
    redis = Depends(get_async_redis),
):
    """
    Estado del escaneo en tiempo real.
    Primero busca en Redis (actualizado por el worker cada N segundos).
    Si no está en cache, cae a la DB.

    El frontend hace polling cada 2 segundos mientras el escaneo corre.
    """
    # 1. Intentar Redis (respuesta más fresca)
    cached = await cache_get(redis, f"cp:scan:{job_id}:status")
    if cached:
        data = json.loads(cached)
        data["job_id"] = job_id
        return data

    # 2. Fallback a DB
    result = await db.execute(select(ScanJob).where(ScanJob.id == job_id))
    job = result.scalar_one_or_none()

    if not job:
        raise HTTPException(404, "Job no encontrado")

    return {
        "job_id": job_id,
        "status": job.status.value,
        "sources_done": job.sources_done,
        "total": job.sources_total,
        "results_count": job.results_count,
        "progress": int(job.sources_done / job.sources_total * 100) if job.sources_total else 0,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "error": job.error_message,
    }


@router.get("")
async def list_scans(
    city_id: int | None = None,
    limit: int = 10,
    db: AsyncSession = Depends(get_async_db),
    user = Depends(get_current_user),
):
    """Historial de escaneos de un usuario."""
    from sqlalchemy import desc
    from app.models import City
    from sqlalchemy import and_

    query = (
        select(ScanJob)
        .join(City, ScanJob.city_id == City.id)
        .where(City.user_id == user.id)
        .order_by(desc(ScanJob.created_at))
        .limit(limit)
    )
    if city_id:
        query = query.where(ScanJob.city_id == city_id)

    result = await db.execute(query)
    jobs = result.scalars().all()

    return [
        {
            "id": j.id,
            "city_id": j.city_id,
            "status": j.status.value,
            "results_count": j.results_count,
            "triggered_by": j.triggered_by,
            "created_at": j.created_at.isoformat(),
            "completed_at": j.completed_at.isoformat() if j.completed_at else None,
        }
        for j in jobs
    ]
