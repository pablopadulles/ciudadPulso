"""
app/models.py
─────────────
Modelos de base de datos (SQLAlchemy ORM).

Tablas:
  users         → usuarios/intendentes con acceso al sistema
  cities        → ciudades configuradas (una por cliente)
  city_sources  → fuentes configuradas por ciudad (medios, redes, grupos FB)
  scan_jobs     → cada ejecución de escaneo (una ciudad, múltiples fuentes)
  scan_results  → resultado individual por artículo/post analizado
  influencers   → actores detectados durante escaneos
"""
from datetime import datetime
from sqlalchemy import (
    Column, String, Integer, Float, Boolean, Text, DateTime,
    ForeignKey, JSON, Enum as SAEnum
)
from sqlalchemy.orm import relationship, DeclarativeBase
import enum


class Base(DeclarativeBase):
    pass


# ─────────────────────────────────────────
# ENUMS
# ─────────────────────────────────────────

class SentimentEnum(str, enum.Enum):
    positivo = "positivo"
    neutral  = "neutral"
    negativo = "negativo"


class EmotionEnum(str, enum.Enum):
    enojo        = "enojo"
    tristeza     = "tristeza"
    miedo        = "miedo"
    satisfaccion = "satisfaccion"
    esperanza    = "esperanza"
    frustracion  = "frustracion"
    sorpresa     = "sorpresa"
    indiferencia = "indiferencia"


class ScanStatusEnum(str, enum.Enum):
    pending    = "pending"
    running    = "running"
    completed  = "completed"
    failed     = "failed"


class SourceTypeEnum(str, enum.Enum):
    google_news   = "google_news"
    medio_local   = "medio_local"
    redes         = "redes"
    grupo_facebook = "grupo_facebook"
    custom        = "custom"


class CityStatusEnum(str, enum.Enum):
    active = "active"
    paused = "paused"
    new    = "new"


# ─────────────────────────────────────────
# USERS
# ─────────────────────────────────────────

class User(Base):
    """
    Usuario del sistema. Cada intendente/equipo tiene su cuenta.
    Puede administrar múltiples ciudades.
    """
    __tablename__ = "users"

    id              = Column(Integer, primary_key=True)
    email           = Column(String(255), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    name            = Column(String(255))
    is_active       = Column(Boolean, default=True)
    plan            = Column(String(50), default="basic")  # basic | professional | gubernamental
    created_at      = Column(DateTime, default=datetime.utcnow)

    cities = relationship("City", back_populates="owner", cascade="all, delete-orphan")


# ─────────────────────────────────────────
# CITIES
# ─────────────────────────────────────────

class City(Base):
    """
    Municipio configurado. Contiene toda la info del intendente
    y la configuración de fuentes/keywords para el escaneo.
    """
    __tablename__ = "cities"

    id          = Column(Integer, primary_key=True)
    user_id     = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name        = Column(String(255), nullable=False)
    province    = Column(String(255))
    status      = Column(SAEnum(CityStatusEnum), default=CityStatusEnum.new)
    city_web    = Column(String(500))

    # Intendente
    intendente  = Column(String(255), nullable=False)
    partido     = Column(String(255))
    mandato     = Column(String(50))   # "2023-2027"
    bio         = Column(Text)

    # Redes del intendente (JSON)
    redes       = Column(JSON, default=dict)
    # {"itw": "@handle", "iig": "handle", "iyt": "", "mtw": "", "mfb": "", "mig": ""}

    # Keywords y temas (JSON arrays)
    keywords    = Column(JSON, default=list)
    # [{"text": "obras viales", "type": "positive"}, ...]
    temas       = Column(JSON, default=list)
    # ["Infraestructura vial", "Seguridad", ...]

    oposicion   = Column(JSON, default=list)
    # [{"nm": "Juan Pérez", "role": "Concejal", "tw": "@handle"}, ...]

    created_at  = Column(DateTime, default=datetime.utcnow)
    updated_at  = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relaciones
    owner       = relationship("User", back_populates="cities")
    sources     = relationship("CitySource", back_populates="city", cascade="all, delete-orphan")
    scan_jobs   = relationship("ScanJob", back_populates="city", cascade="all, delete-orphan")


class CitySource(Base):
    """
    Fuente de datos configurada para una ciudad.
    Puede ser un medio local, red social o grupo de Facebook.
    """
    __tablename__ = "city_sources"

    id          = Column(Integer, primary_key=True)
    city_id     = Column(Integer, ForeignKey("cities.id"), nullable=False, index=True)
    type        = Column(SAEnum(SourceTypeEnum), nullable=False)
    name        = Column(String(255), nullable=False)   # "La Opinión", "Vecinos SM", etc.
    url         = Column(String(1000))                  # URL del medio o grupo
    is_active   = Column(Boolean, default=True)
    created_at  = Column(DateTime, default=datetime.utcnow)

    city        = relationship("City", back_populates="sources")


# ─────────────────────────────────────────
# SCAN JOBS
# ─────────────────────────────────────────

class ScanJob(Base):
    """
    Una ejecución de escaneo para una ciudad.
    Contiene el estado global del proceso y los resultados agregados.
    Un job tiene múltiples ScanResults (uno por artículo/post encontrado).
    """
    __tablename__ = "scan_jobs"

    id              = Column(Integer, primary_key=True)
    city_id         = Column(Integer, ForeignKey("cities.id"), nullable=False, index=True)
    celery_task_id  = Column(String(255), index=True)  # ID del task de Celery
    status          = Column(SAEnum(ScanStatusEnum), default=ScanStatusEnum.pending)
    triggered_by    = Column(String(50), default="manual")  # manual | scheduled
    sources_total   = Column(Integer, default=0)
    sources_done    = Column(Integer, default=0)
    results_count   = Column(Integer, default=0)
    error_message   = Column(Text)
    started_at      = Column(DateTime)
    completed_at    = Column(DateTime)
    created_at      = Column(DateTime, default=datetime.utcnow)

    city            = relationship("City", back_populates="scan_jobs")
    results         = relationship("ScanResult", back_populates="job", cascade="all, delete-orphan")


# ─────────────────────────────────────────
# SCAN RESULTS
# ─────────────────────────────────────────

class ScanResult(Base):
    """
    Resultado individual: un artículo, post o mención analizado por la IA.

    Campos de análisis de sentimiento:
    ─────────────────────────────────
    sentimiento    → clasificación global (positivo / neutral / negativo)
    emocion        → emoción dominante detectada (ver EmotionEnum)
    puntuacion     → score numérico de -100 a +100
                      < -30  = muy negativo
                     -30..0  = levemente negativo
                      0      = neutral puro
                       0..30 = levemente positivo
                       > 30  = muy positivo
    menciona_intendente       → si el contenido nombra al intendente
    sentimiento_intendente    → sentimiento específico hacia el intendente
    es_oposicion              → si el contenido proviene o habla de la oposición
    posible_crisis            → flag de alerta (pico de negatividad detectado)
    """
    __tablename__ = "scan_results"

    id                       = Column(Integer, primary_key=True)
    job_id                   = Column(Integer, ForeignKey("scan_jobs.id"), nullable=False, index=True)
    city_id                  = Column(Integer, ForeignKey("cities.id"), nullable=False, index=True)

    # Metadata de la fuente
    source                   = Column(String(100))    # "Google News", "Medios locales", etc.
    fuente_nm                = Column(String(500))    # nombre del medio específico
    fuente_url               = Column(String(2000))   # URL del artículo

    # Contenido
    titular                  = Column(Text)
    resumen                  = Column(Text)           # resumen generado por la IA
    temas                    = Column(JSON, default=list)  # ["seguridad", "obras"]

    # ── ANÁLISIS DE SENTIMIENTO ──────────────────────────
    sentimiento              = Column(SAEnum(SentimentEnum))
    puntuacion               = Column(Integer)        # -100 a +100
    emocion                  = Column(SAEnum(EmotionEnum))

    # ── ANÁLISIS POLÍTICO ────────────────────────────────
    menciona_intendente      = Column(Boolean, default=False)
    sentimiento_intendente   = Column(SAEnum(SentimentEnum), nullable=True)
    es_oposicion             = Column(Boolean, default=False)
    posible_crisis           = Column(Boolean, default=False)
    crisis_motivo            = Column(Text, nullable=True)

    # ── INFLUENCER DETECTADO ─────────────────────────────
    influencer_nombre        = Column(String(255), nullable=True)
    influencer_tipo          = Column(String(50), nullable=True)  # periodista|politico|vecino|medio

    scanned_at               = Column(DateTime, default=datetime.utcnow)

    job                      = relationship("ScanJob", back_populates="results")
