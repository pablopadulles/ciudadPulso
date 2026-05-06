# CiudadPulso — Backend + Frontend

## Arquitectura

```
┌─────────────────────────────────────────────────────────┐
│  Browser (frontend/index.html)                          │
│  └── fetch() → FastAPI (port 8000)                      │
└─────────────────────────────────────────────────────────┘
         │ JWT Auth + REST API
┌────────▼─────────────────────────────────────────────────┐
│  FastAPI (app/main.py)                                   │
│  ├── /auth    → login, register                          │
│  ├── /cities  → CRUD + trigger scan                      │
│  └── /scans   → estado del job (polling)                 │
└──────────┬──────────────────┬────────────────────────────┘
           │                  │
    ┌──────▼──────┐    ┌──────▼──────┐
    │  PostgreSQL  │    │    Redis     │
    │  (datos)     │    │  DB 0: cache │
    │              │    │  DB 1: broker│
    └─────────────┘    │  DB 2: result│
                        │  DB 3: beat  │
                        └──────┬───────┘
                               │ Celery broker
                    ┌──────────▼──────────┐
                    │   Celery Worker      │
                    │   (app/celery_app.py)│
                    │   └── scan_city()    │
                    │       └── scan_source│
                    │           └── Anthropic API │
                    └─────────────────────┘
                    ┌──────────────────────┐
                    │   Celery Beat        │
                    │   (escaneos agendados│
                    └──────────────────────┘
                    ┌──────────────────────┐
                    │   Flower (monitor)   │
                    │   port 5555          │
                    └──────────────────────┘
```

## Setup rápido

### 1. Variables de entorno
```bash
cp .env.example .env
# Editar .env con tu ANTHROPIC_API_KEY
```

### 2. Levantar servicios
```bash
docker-compose up -d
```

### 3. Correr migraciones
```bash
docker-compose exec api alembic upgrade head
```

### 4. Abrir el frontend
```
frontend/index.html → abrir en browser
Apunta a http://localhost:8000 por defecto
```

### 5. Ver monitor de Celery
```
http://localhost:5555 (Flower)
```

---

## Flujo de un escaneo

1. Usuario hace click en **Escanear ahora**
2. Frontend llama `POST /cities/{id}/scan`
3. API crea `ScanJob` en PostgreSQL con `status=pending`
4. API dispara `scan_city.delay(job_id, city_id)` → Redis broker
5. Worker de Celery toma el task de la cola `scans`
6. Worker itera sobre fuentes configuradas (Google News, Medios, Redes, Grupos)
7. Por cada fuente: llama a Anthropic API con `web_search` tool
8. Resultados se guardan en `scan_results` (PostgreSQL)
9. Estado del job se actualiza en Redis cada N segundos
10. Frontend hace polling a `GET /scans/{job_id}` cada 2 segundos
11. Al completar: cache de Redis se invalida, frontend recarga stats

## Análisis de sentimiento — resumen

Ver `app/services/scanner.py` para la documentación completa.

**3 dimensiones de análisis:**
- `sentimiento`: positivo / neutral / negativo (clasificación general)
- `puntuacion`: -100 a +100 (intensidad numérica)
- `emocion`: 8 categorías (enojo, tristeza, miedo, satisfaccion, esperanza, frustracion, sorpresa, indiferencia)

**Métricas políticas:**
- `Net Approval Score (NAS)`: ((pos - neg) / total) × 100
- `Share of Voice`: % intendente vs oposición vs general
- `Risk Score`: % de emociones movilizadoras (enojo + frustración + miedo)

## Archivos principales

```
app/
├── main.py          → FastAPI app
├── config.py        → Settings (env vars)
├── models.py        → SQLAlchemy models (PostgreSQL)
├── database.py      → Conexiones DB + Redis + helpers cache
├── celery_app.py    → Celery app + task scan_city
├── routers/
│   ├── auth.py      → JWT login/register
│   ├── cities.py    → CRUD ciudades + trigger scan + stats
│   └── scans.py     → Estado de jobs (polling)
└── services/
    └── scanner.py   → Lógica de análisis IA (DOCUMENTADO)

frontend/
└── index.html       → SPA HTML/JS que consume la API

docker-compose.yml   → PostgreSQL + Redis + API + Worker + Beat + Flower
requirements.txt     → Dependencias Python
```
