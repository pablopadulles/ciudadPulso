"""
app/routers/cities.py
──────────────────────
CRUD de ciudades + trigger de escaneo.

Endpoints:
  GET    /cities              → lista ciudades del usuario
  POST   /cities              → crear ciudad
  GET    /cities/{id}         → detalle de ciudad
  PUT    /cities/{id}         → actualizar ciudad
  DELETE /cities/{id}         → eliminar ciudad
  POST   /cities/{id}/scan    → disparar escaneo (Celery)
  GET    /cities/{id}/results → resultados paginados (con cache)
  GET    /cities/{id}/stats   → estadísticas agregadas (con cache)
"""
import json
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from pydantic import BaseModel
from typing import Any

from app.database import get_async_db, get_async_redis, cache_set, cache_get, cache_invalidate_city
from app.models import City, CitySource, ScanJob, ScanResult, ScanStatusEnum, SourceTypeEnum
from app.routers.auth import get_current_user
from app.config import get_settings
from app.celery_app import scan_city as scan_city_task

router = APIRouter()
settings = get_settings()


# ── Schemas ──────────────────────────────────────────────────
class SourceIn(BaseModel):
    type: str
    name: str
    url: str | None = None

class CityIn(BaseModel):
    name: str
    province: str | None = None
    status: str = "new"
    city_web: str | None = None
    intendente: str
    partido: str | None = None
    mandato: str | None = None
    bio: str | None = None
    redes: dict = {}
    keywords: list[dict] = []
    temas: list[str] = []
    oposicion: list[dict] = []
    sources: list[SourceIn] = []

class CityOut(BaseModel):
    id: int
    name: str
    province: str | None
    status: str
    intendente: str
    partido: str | None
    redes: dict
    keywords: list
    temas: list
    oposicion: list
    created_at: datetime
    class Config: from_attributes = True


# ── Helpers ──────────────────────────────────────────────────
async def get_city_or_404(city_id: int, user_id: int, db: AsyncSession) -> City:
    result = await db.execute(
        select(City).where(and_(City.id == city_id, City.user_id == user_id))
    )
    city = result.scalar_one_or_none()
    if not city:
        raise HTTPException(404, "Ciudad no encontrada")
    return city


# ── CRUD ─────────────────────────────────────────────────────
@router.get("", response_model=list[CityOut])
async def list_cities(
    db: AsyncSession = Depends(get_async_db),
    user = Depends(get_current_user),
):
    result = await db.execute(select(City).where(City.user_id == user.id))
    return result.scalars().all()


@router.post("", response_model=CityOut, status_code=201)
async def create_city(
    body: CityIn,
    db: AsyncSession = Depends(get_async_db),
    user = Depends(get_current_user),
):
    city = City(
        user_id=user.id,
        name=body.name, province=body.province, status=body.status,
        city_web=body.city_web, intendente=body.intendente,
        partido=body.partido, mandato=body.mandato, bio=body.bio,
        redes=body.redes, keywords=body.keywords,
        temas=body.temas, oposicion=body.oposicion,
    )
    db.add(city)
    await db.flush()

    for src in body.sources:
        db.add(CitySource(
            city_id=city.id,
            type=SourceTypeEnum(src.type),
            name=src.name,
            url=src.url,
        ))

    await db.commit()
    await db.refresh(city)
    return city


@router.get("/{city_id}", response_model=CityOut)
async def get_city(
    city_id: int,
    db: AsyncSession = Depends(get_async_db),
    user = Depends(get_current_user),
):
    return await get_city_or_404(city_id, user.id, db)


@router.put("/{city_id}", response_model=CityOut)
async def update_city(
    city_id: int,
    body: CityIn,
    db: AsyncSession = Depends(get_async_db),
    user = Depends(get_current_user),
    redis = Depends(get_async_redis),
):
    city = await get_city_or_404(city_id, user.id, db)
    for field, value in body.model_dump(exclude={"sources"}).items():
        setattr(city, field, value)
    city.updated_at = datetime.utcnow()

    # Recrear sources
    await db.execute(
        CitySource.__table__.delete().where(CitySource.city_id == city_id)
    )
    for src in body.sources:
        db.add(CitySource(city_id=city_id, type=SourceTypeEnum(src.type), name=src.name, url=src.url))

    await db.commit()
    await db.refresh(city)
    await cache_invalidate_city(redis, city_id)
    return city


@router.delete("/{city_id}", status_code=204)
async def delete_city(
    city_id: int,
    db: AsyncSession = Depends(get_async_db),
    user = Depends(get_current_user),
):
    city = await get_city_or_404(city_id, user.id, db)
    await db.delete(city)
    await db.commit()


# ── SCAN TRIGGER ──────────────────────────────────────────────
@router.post("/{city_id}/scan", status_code=202)
async def trigger_scan(
    city_id: int,
    db: AsyncSession = Depends(get_async_db),
    user = Depends(get_current_user),
):
    """
    Dispara un escaneo asíncrono de la ciudad.
    Crea un ScanJob y envía el task a Celery.
    El cliente puede hacer polling a GET /scans/{job_id} para ver el progreso.
    """
    city = await get_city_or_404(city_id, user.id, db)

    # Verificar que no haya un escaneo corriendo
    result = await db.execute(
        select(ScanJob).where(
            and_(ScanJob.city_id == city_id, ScanJob.status == ScanStatusEnum.running)
        )
    )
    if result.scalar_one_or_none():
        raise HTTPException(409, "Ya hay un escaneo en progreso para esta ciudad")

    # Crear job en DB
    job = ScanJob(city_id=city_id, triggered_by="manual")
    db.add(job)
    await db.commit()
    await db.refresh(job)

    # Disparar task de Celery
    task = scan_city_task.delay(job.id, city_id)
    job.celery_task_id = task.id
    await db.commit()

    return {"job_id": job.id, "task_id": task.id, "status": "queued"}


# ── RESULTS ──────────────────────────────────────────────────
@router.get("/{city_id}/results")
async def get_results(
    city_id: int,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    days: int = Query(7, ge=1, le=365),
    source: str | None = None,
    sentiment: str | None = None,
    db: AsyncSession = Depends(get_async_db),
    user = Depends(get_current_user),
    redis = Depends(get_async_redis),
):
    """
    Resultados paginados con cache Redis.
    Cache TTL: 2 minutos (se invalida al completar un escaneo).
    """
    cache_key = f"cp:city:{city_id}:results:p{page}:d{days}:src{source}:s{sentiment}"
    cached = await cache_get(redis, cache_key)
    if cached:
        return json.loads(cached)

    await get_city_or_404(city_id, user.id, db)

    from sqlalchemy import desc
    from datetime import timedelta
    since = datetime.utcnow() - timedelta(days=days)

    query = select(ScanResult).where(
        and_(ScanResult.city_id == city_id, ScanResult.scanned_at >= since)
    )
    if source:
        query = query.where(ScanResult.source == source)
    if sentiment:
        query = query.where(ScanResult.sentimiento == sentiment)

    count_result = await db.execute(select(func.count()).select_from(query.subquery()))
    total = count_result.scalar()

    query = query.order_by(desc(ScanResult.scanned_at))
    query = query.offset((page - 1) * per_page).limit(per_page)
    result = await db.execute(query)
    items = result.scalars().all()

    response = {
        "total": total,
        "page": page,
        "per_page": per_page,
        "items": [
            {
                "id": r.id,
                "source": r.source,
                "fuente_nm": r.fuente_nm,
                "fuente_url": r.fuente_url,
                "titular": r.titular,
                "resumen": r.resumen,
                "temas": r.temas,
                "sentimiento": r.sentimiento.value if r.sentimiento else None,
                "emocion": r.emocion.value if r.emocion else None,
                "puntuacion": r.puntuacion,
                "menciona_intendente": r.menciona_intendente,
                "sentimiento_intendente": r.sentimiento_intendente.value if r.sentimiento_intendente else None,
                "es_oposicion": r.es_oposicion,
                "posible_crisis": r.posible_crisis,
                "scanned_at": r.scanned_at.isoformat(),
            }
            for r in items
        ]
    }

    await cache_set(redis, cache_key, json.dumps(response), settings.cache_ttl_results_s)
    return response


# ── STATS ──────────────────────────────────────────────────
@router.get("/{city_id}/stats")
async def get_stats(
    city_id: int,
    days: int = Query(7, ge=1, le=365),
    db: AsyncSession = Depends(get_async_db),
    user = Depends(get_current_user),
    redis = Depends(get_async_redis),
):
    """
    Estadísticas agregadas: NAS, distribución de sentimiento,
    Share of Voice, top temas, emociones.
    Cache TTL: 5 minutos.
    """
    cache_key = f"cp:city:{city_id}:stats:d{days}"
    cached = await cache_get(redis, cache_key)
    if cached:
        return json.loads(cached)

    await get_city_or_404(city_id, user.id, db)

    from datetime import timedelta
    since = datetime.utcnow() - timedelta(days=days)

    result = await db.execute(
        select(ScanResult).where(
            and_(ScanResult.city_id == city_id, ScanResult.scanned_at >= since)
        )
    )
    items = result.scalars().all()

    if not items:
        return {"total": 0}

    total = len(items)
    pos   = sum(1 for i in items if i.sentimiento and i.sentimiento.value == "positivo")
    neg   = sum(1 for i in items if i.sentimiento and i.sentimiento.value == "negativo")
    neu   = sum(1 for i in items if i.sentimiento and i.sentimiento.value == "neutral")

    # NAS
    nas = round((pos - neg) / total * 100) if total else 0

    # Intendente
    int_items = [i for i in items if i.menciona_intendente]
    int_pos = sum(1 for i in int_items if i.sentimiento_intendente and i.sentimiento_intendente.value == "positivo")
    int_neg = sum(1 for i in int_items if i.sentimiento_intendente and i.sentimiento_intendente.value == "negativo")
    int_neu = len(int_items) - int_pos - int_neg
    int_total = len(int_items)
    int_nas = round((int_pos - int_neg) / int_total * 100) if int_total else 0

    # Emociones
    emo_counts: dict[str, int] = {}
    for i in items:
        if i.emocion:
            emo_counts[i.emocion.value] = emo_counts.get(i.emocion.value, 0) + 1

    # Temas
    topic_counts: dict[str, int] = {}
    for i in items:
        for t in (i.temas or []):
            topic_counts[t] = topic_counts.get(t, 0) + 1
    top_topics = sorted(topic_counts.items(), key=lambda x: x[1], reverse=True)[:15]

    # Share of Voice
    sov_int  = len(int_items)
    sov_ops  = sum(1 for i in items if i.es_oposicion)
    sov_otros = total - sov_int - sov_ops

    # Por fuente
    by_source: dict[str, Any] = {}
    for i in items:
        src = i.source or "unknown"
        if src not in by_source:
            by_source[src] = {"total": 0, "pos": 0, "neg": 0, "neu": 0}
        by_source[src]["total"] += 1
        if i.sentimiento:
            by_source[src][i.sentimiento.value[:3]] += 1

    stats = {
        "total": total,
        "positivo": pos,
        "negativo": neg,
        "neutral": neu,
        "nas": nas,
        "intendente": {
            "total_menciones": int_total,
            "positivo": int_pos,
            "negativo": int_neg,
            "neutral": int_neu,
            "nas": int_nas,
        },
        "sov": {
            "intendente": sov_int,
            "oposicion": sov_ops,
            "otros": sov_otros,
        },
        "emociones": emo_counts,
        "top_temas": [{"tema": t, "count": c} for t, c in top_topics],
        "por_fuente": by_source,
        "alertas": sum(1 for i in items if i.posible_crisis),
    }

    await cache_set(redis, cache_key, json.dumps(stats), settings.cache_ttl_stats_s)
    return stats
