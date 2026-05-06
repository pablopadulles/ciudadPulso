"""
app/celery_app.py  +  app/tasks.py  (combinados)
─────────────────────────────────────────────────
Cola de tareas asíncronas para el escaneo de fuentes.

Arquitectura de colas:
  Queue "scans"   → tareas de escaneo de ciudades y fuentes
  Queue "default" → otras tareas generales

Flujo de un escaneo:
  1. API recibe POST /cities/{id}/scan
  2. Crea ScanJob en DB con status=pending
  3. Dispara task scan_city.delay(job_id, city_id)
  4. Celery worker toma el task de la cola "scans"
  5. scan_city llama scan_source para cada fuente (en secuencia, con delay)
  6. Cada scan_source llama a Anthropic API con web_search
  7. Resultados se guardan en scan_results
  8. Al terminar, se invalida el cache de Redis
  9. El frontend recibe actualizaciones via polling de GET /scans/{job_id}/status
"""
import time
import json
import logging
from datetime import datetime
from contextlib import contextmanager
from celery import Celery
from celery.signals import worker_ready
from kombu import Queue

from app.config import get_settings

settings = get_settings()
logger = logging.getLogger(__name__)

# ─────────────────────────────────────────
# CELERY APP
# ─────────────────────────────────────────
celery_app = Celery("ciudadpulso")

celery_app.conf.update(
    broker_url=settings.celery_broker_url,
    result_backend=settings.celery_result_backend,

    # Serialization
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],

    # Queues
    task_queues=(
        Queue("scans",   routing_key="scans"),
        Queue("default", routing_key="default"),
    ),
    task_default_queue="default",
    task_routes={
        "app.celery_app.scan_city":   {"queue": "scans"},
        "app.celery_app.scan_source": {"queue": "scans"},
    },

    # Reliability
    task_acks_late=True,             # reconoce el task solo al terminar
    task_reject_on_worker_lost=True, # re-encola si el worker muere
    worker_prefetch_multiplier=1,    # un task a la vez por worker (scans son lentos)

    # Timeouts
    task_soft_time_limit=600,        # 10 min soft limit
    task_time_limit=700,             # 11.5 min hard limit

    # Beat (escaneos programados)
    beat_scheduler="redbeat.RedBeatScheduler",
    redbeat_redis_url=settings.redbeat_redis_url,
)


# ─────────────────────────────────────────
# TASK: scan_city
# ─────────────────────────────────────────
@celery_app.task(
    bind=True,
    name="app.celery_app.scan_city",
    max_retries=2,
    default_retry_delay=60,
)
def scan_city(self, job_id: int, city_id: int) -> dict:
    """
    Tarea principal de escaneo.
    Itera sobre todas las fuentes configuradas para una ciudad
    y guarda los resultados en la base de datos.

    Args:
        job_id:   ID del ScanJob creado por la API
        city_id:  ID de la ciudad a escanear

    Returns:
        dict con resultados del escaneo
    """
    from app.database import SyncSessionLocal, get_sync_redis
    from app.models import ScanJob, City, ScanResult, ScanStatusEnum
    from app.services.scanner import build_sources, scan_source_with_anthropic

    db = SyncSessionLocal()
    redis = get_sync_redis()

    try:
        # 1. Cargar job y ciudad
        job = db.query(ScanJob).filter(ScanJob.id == job_id).first()
        city = db.query(City).filter(City.id == city_id).first()

        if not job or not city:
            raise ValueError(f"Job {job_id} o City {city_id} no encontrados")

        # 2. Marcar como running
        job.status = ScanStatusEnum.running
        job.started_at = datetime.utcnow()
        sources = build_sources(city)
        job.sources_total = len(sources)
        db.commit()

        # Actualizar estado en Redis para polling del frontend
        redis.setex(
            f"cp:scan:{job_id}:status",
            3600,
            json.dumps({"status": "running", "progress": 0, "sources_done": 0, "total": len(sources)})
        )

        results_count = 0

        # 3. Escanear cada fuente
        for i, source in enumerate(sources):
            logger.info(f"[Job {job_id}] Escaneando fuente {i+1}/{len(sources)}: {source['key']}")

            try:
                results = scan_source_with_anthropic(city, source)

                # Guardar resultados
                for r in results:
                    db_result = ScanResult(
                        job_id=job_id,
                        city_id=city_id,
                        source=source["key"],
                        fuente_nm=r.get("fuente_nm", ""),
                        fuente_url=r.get("fuente_url", ""),
                        titular=r.get("titular", ""),
                        resumen=r.get("resumen", ""),
                        temas=r.get("temas", []),
                        sentimiento=r.get("sentimiento", "neutral"),
                        puntuacion=r.get("puntuacion", 0),
                        emocion=r.get("emocion", "indiferencia"),
                        menciona_intendente=r.get("menciona_intendente", False),
                        sentimiento_intendente=r.get("sentimiento_intendente"),
                        es_oposicion=r.get("es_oposicion", False),
                        posible_crisis=r.get("posible_crisis", False),
                        crisis_motivo=r.get("crisis_motivo"),
                        influencer_nombre=r.get("influencer_nombre"),
                        influencer_tipo=r.get("influencer_tipo"),
                    )
                    db.add(db_result)
                    results_count += 1

                db.commit()

            except Exception as source_err:
                logger.error(f"[Job {job_id}] Error en fuente {source['key']}: {source_err}")
                # Continúa con la siguiente fuente, no aborta todo el job

            # Actualizar progreso
            job.sources_done = i + 1
            db.commit()

            redis.setex(
                f"cp:scan:{job_id}:status",
                3600,
                json.dumps({
                    "status": "running",
                    "progress": int((i + 1) / len(sources) * 100),
                    "sources_done": i + 1,
                    "total": len(sources),
                    "current_source": source["key"],
                })
            )

            # Delay entre fuentes (evitar rate limiting de Anthropic)
            if i < len(sources) - 1:
                time.sleep(settings.scan_delay_between_sources_s)

        # 4. Completar job
        job.status = ScanStatusEnum.completed
        job.completed_at = datetime.utcnow()
        job.results_count = results_count
        db.commit()

        # 5. Invalidar cache de la ciudad
        keys = redis.keys(f"cp:city:{city_id}:*")
        if keys:
            redis.delete(*keys)

        # 6. Actualizar estado final en Redis
        redis.setex(
            f"cp:scan:{job_id}:status",
            3600,
            json.dumps({
                "status": "completed",
                "progress": 100,
                "results_count": results_count,
            })
        )

        logger.info(f"[Job {job_id}] Completado: {results_count} resultados")
        return {"job_id": job_id, "results_count": results_count}

    except Exception as e:
        logger.exception(f"[Job {job_id}] Error fatal: {e}")

        if 'job' in locals():
            job.status = ScanStatusEnum.failed
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            db.commit()

        redis.setex(
            f"cp:scan:{job_id}:status",
            3600,
            json.dumps({"status": "failed", "error": str(e)})
        )

        raise self.retry(exc=e, countdown=60)

    finally:
        db.close()
        redis.close()


@worker_ready.connect
def on_worker_ready(sender, **kwargs):
    logger.info("CiudadPulso Celery worker listo.")
