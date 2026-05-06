"""
app/services/scanner.py
────────────────────────
Lógica central de análisis de sentimiento con IA.

──────────────────────────────────────────────────────────────
PROCESO DE ANÁLISIS DE SENTIMIENTO — DOCUMENTACIÓN COMPLETA
──────────────────────────────────────────────────────────────

1. CONSTRUCCIÓN DE FUENTES
   ─────────────────────────
   Para cada ciudad se construye una lista de fuentes a escanear:
     - Google News (siempre incluido, busca noticias generales)
     - Medios locales (si están configurados: La Opinión, InfoCiudad, etc.)
     - Redes sociales (Twitter/X e Instagram del intendente y municipio)
     - Grupos de Facebook (grupos vecinales configurados)

2. LLAMADA A LA API DE ANTHROPIC (por cada fuente)
   ──────────────────────────────────────────────────
   Se usa el modelo claude-sonnet-4 con la herramienta web_search activada.

   El sistema prompt configura al modelo como "analista de inteligencia
   política municipal" con el contexto completo de la ciudad:
     - Bio del intendente
     - Keywords positivas/negativas configuradas
     - Temas prioritarios de la gestión
     - Figuras de la oposición a monitorear
     - Instrucción específica según la fuente (qué buscar y dónde)

   La IA primero hace búsquedas web (tool_use blocks) y luego genera
   el análisis. La respuesta final debe ser únicamente JSON.

3. CLASIFICACIÓN DE SENTIMIENTO
   ─────────────────────────────
   Cada pieza de contenido recibe:

   SENTIMIENTO (3 categorías):
   ┌─────────────┬───────────────────────────────────────────────┐
   │ positivo    │ Cobertura favorable, logros, elogios,         │
   │             │ inauguraciones, premios, declaraciones        │
   │             │ constructivas, vecinos conformes              │
   ├─────────────┼───────────────────────────────────────────────┤
   │ neutral     │ Información factual sin carga emocional,      │
   │             │ anuncios de obras, convocatorias, agendas,    │
   │             │ noticias informativas sin tono evaluativo     │
   ├─────────────┼───────────────────────────────────────────────┤
   │ negativo    │ Críticas, reclamos, escándalos, problemas     │
   │             │ no resueltos, protestas, comparaciones        │
   │             │ desfavorables, declaraciones de oposición     │
   └─────────────┴───────────────────────────────────────────────┘

   PUNTUACIÓN (-100 a +100):
   ┌──────────────┬────────────────────────────────────────────┐
   │ +70 a +100   │ Muy positivo: elogios directos, premios,   │
   │              │ inauguraciones exitosas                     │
   ├──────────────┼────────────────────────────────────────────┤
   │ +30 a +70    │ Positivo: cobertura favorable, vecinos      │
   │              │ satisfechos, obras en progreso              │
   ├──────────────┼────────────────────────────────────────────┤
   │ -30 a +30    │ Neutral: información sin carga emocional    │
   ├──────────────┼────────────────────────────────────────────┤
   │ -70 a -30    │ Negativo: críticas moderadas, reclamos      │
   ├──────────────┼────────────────────────────────────────────┤
   │ -100 a -70   │ Muy negativo: escándalos, protestas,        │
   │              │ acusaciones graves                          │
   └──────────────┴────────────────────────────────────────────┘

4. DETECCIÓN DE EMOCIÓN (8 categorías)
   ─────────────────────────────────────
   Va más allá del sentimiento para capturar el estado emocional
   del contenido. Relevante para comunicación política:

   EMOCIONES DE ALTO RIESGO (movilizadoras → acción colectiva):
   ┌───────────────┬──────────────────────────────────────────────┐
   │ enojo         │ Indignación activa, críticas fuertes,        │
   │               │ "#afuera", "no me representa", protestas     │
   │               │ RIESGO: alta probabilidad de movilización    │
   ├───────────────┼──────────────────────────────────────────────┤
   │ frustracion   │ Queja recurrente sin resolución percibida,   │
   │               │ "siempre lo mismo", "prometieron y nada"     │
   │               │ RIESGO: puede escalar a enojo               │
   ├───────────────┼──────────────────────────────────────────────┤
   │ miedo         │ Preocupación, incertidumbre, sensación de    │
   │               │ inseguridad o riesgo inminente               │
   │               │ RIESGO: demanda inmediata de acción         │
   └───────────────┴──────────────────────────────────────────────┘

   EMOCIONES DE RIESGO MEDIO:
   ┌───────────────┬──────────────────────────────────────────────┐
   │ tristeza      │ Decepción, resignación, "esperaba más",      │
   │               │ pérdida de confianza                        │
   │               │ RIESGO: abstención electoral, apatía         │
   └───────────────┴──────────────────────────────────────────────┘

   EMOCIONES POSITIVAS / BAJAS:
   ┌───────────────┬──────────────────────────────────────────────┐
   │ satisfaccion  │ Aprobación, conformidad, "bien hecho"        │
   ├───────────────┼──────────────────────────────────────────────┤
   │ esperanza     │ Expectativa positiva, "ojalá", "confiamos"   │
   ├───────────────┼──────────────────────────────────────────────┤
   │ sorpresa      │ Novedad inesperada (puede ser + o -)         │
   ├───────────────┼──────────────────────────────────────────────┤
   │ indiferencia  │ Mención sin carga emocional clara            │
   └───────────────┴──────────────────────────────────────────────┘

5. ANÁLISIS POLÍTICO ESPECÍFICO
   ─────────────────────────────
   Además del sentimiento general, cada resultado incluye:

   menciona_intendente:
     → La IA detecta si el contenido nombra o hace referencia
       directa al intendente configurado

   sentimiento_intendente:
     → Si se menciona al intendente, se calcula un sentimiento
       específico hacia él (puede diferir del sentimiento general
       del artículo)

   es_oposicion:
     → Detecta si el contenido proviene de figuras configuradas
       como opositoras o si habla positivamente de la oposición

   posible_crisis:
     → Flag de alerta automático cuando:
       · El sentimiento es muy negativo (< -60)
       · Hay una concentración alta de enojo/miedo
       · Se detectan palabras de escalada en el texto

6. NET APPROVAL SCORE (NAS)
   ─────────────────────────
   Métrica resumen para el intendente:
   NAS = ((menciones_positivas - menciones_negativas) / total_menciones) × 100

   Interpretación:
   > +20 → tendencia positiva
   -20 a +20 → estable / neutro
   < -20 → bajo presión

7. SHARE OF VOICE
   ────────────────
   Distribución de la conversación:
   - % de menciones que nombran al intendente
   - % de menciones que nombran a la oposición
   - % de menciones sobre el municipio en general

8. ROBUSTEZ Y FALLBACKS
   ──────────────────────
   Si el JSON viene truncado (tokens insuficientes):
     → repairJson() extrae los objetos completos que llegaron
     → descarta el último objeto incompleto
     → procesa los resultados parciales en lugar de fallar

   Si la fuente falla (rate limit, timeout, error de red):
     → se reintenta una vez después de 15 segundos
     → si falla de nuevo, se continúa con la siguiente fuente
     → el job completa igualmente con los resultados disponibles
──────────────────────────────────────────────────────────────
"""
import json
import time
import logging
import anthropic

from app.config import get_settings

settings = get_settings()
logger = logging.getLogger(__name__)

client = anthropic.Anthropic(api_key=settings.anthropic_api_key)


def san(s: str) -> str:
    """Sanitiza strings que van dentro del system prompt para evitar romper el JSON."""
    return (s or "").replace('"', "'").replace("\n", " ").replace("\r", "").strip()


def build_sources(city) -> list[dict]:
    """
    Construye la lista de fuentes a escanear para una ciudad.

    Orden de prioridad:
    1. Google News (siempre, más confiable)
    2. Medios locales configurados
    3. Redes sociales (si están configuradas)
    4. Grupos de Facebook (si están configurados)
    """
    sources = []
    redes = city.redes or {}

    # 1. Google News — siempre incluido
    sources.append({
        "key": "Google News",
        "icon": "🔍",
        "context": f'Busca en Google News noticias sobre "{san(city.name)}" y "{san(city.intendente)}" de los ultimos 7 dias.'
    })

    # 2. Medios locales
    if city.sources:
        medios = [s for s in city.sources if s.type.value == "medio_local" and s.is_active]
        if medios:
            medios_str = ", ".join([f"{san(m.name)} ({san(m.url)})" for m in medios])
            sources.append({
                "key": "Medios locales",
                "icon": "📰",
                "context": f"Busca noticias recientes (ultimas 72hs) en estos medios locales: {medios_str}."
            })

    # 3. Redes sociales
    red_desc = []
    if redes.get("itw"): red_desc.append(f"Twitter: {redes['itw']}")
    if redes.get("iig"): red_desc.append(f"Instagram: @{redes['iig']}")
    if redes.get("mtw"): red_desc.append(f"Twitter municipio: {redes['mtw']}")
    if red_desc:
        sources.append({
            "key": "Redes sociales",
            "icon": "📱",
            "context": f"Busca menciones recientes de {', '.join(red_desc)} en Twitter e Instagram."
        })

    # 4. Grupos de Facebook
    if city.sources:
        grupos = [s for s in city.sources if s.type.value == "grupo_facebook" and s.is_active]
        if grupos:
            grupos_str = ", ".join([san(g.name) for g in grupos])
            sources.append({
                "key": "Grupos Facebook",
                "icon": "👥",
                "context": f'Busca publicaciones en estos grupos de Facebook: {grupos_str}. Usa terminos como "{san(city.name)} vecinos".'
            })

    return sources


def build_system_prompt(city, source: dict) -> str:
    """
    Construye el system prompt para la llamada a Anthropic.

    El prompt define el rol de la IA, el contexto de la ciudad,
    las keywords configuradas, y el formato JSON de respuesta exacto.
    """
    keywords = ", ".join([san(k["text"]) for k in (city.keywords or [])])
    temas = ", ".join([san(t) for t in (city.temas or [])])
    oposicion = ", ".join([san(o["nm"]) for o in (city.oposicion or [])])

    return " ".join([
        f"Sos un analista de inteligencia politica municipal para {san(city.name)}, {san(city.province)}, Argentina.",
        f"Intendente: {san(city.intendente)} ({san(city.partido)}).",
        f"Bio: {san(city.bio)}",
        f"Temas prioritarios: {temas}." if temas else "",
        f"Keywords clave: {keywords}." if keywords else "",
        f"Figuras opositoras: {oposicion}." if oposicion else "",
        source["context"],
        "Usa web_search para encontrar contenido real y reciente.",
        "Responde SOLO con JSON valido, sin markdown ni texto adicional.",
        'Formato exacto: {"resultados":[{'
        '"titular":"str",'
        '"fuente_nm":"str",'
        '"fuente_url":"str",'
        '"sentimiento":"positivo|neutral|negativo",'
        '"emocion":"enojo|tristeza|miedo|satisfaccion|esperanza|frustracion|sorpresa|indiferencia",'
        '"puntuacion":0,'
        '"resumen":"str",'
        '"temas":["t1"],'
        '"menciona_intendente":true,'
        '"sentimiento_intendente":"positivo|neutral|negativo|null",'
        '"es_oposicion":false,'
        '"posible_crisis":false,'
        '"crisis_motivo":null,'
        '"influencer_nombre":null,'
        '"influencer_tipo":null'
        "}]}",
        f"Devuelve {settings.scan_max_results_per_source} a 5 resultados reales recientes. RESPONDE UNICAMENTE CON EL JSON.",
    ])


def repair_json(raw: str) -> dict | None:
    """
    Intenta recuperar un JSON truncado extrayendo los objetos completos.

    Si la API devuelve el JSON cortado a mitad (por límite de tokens),
    esta función extrae los objetos que llegaron completos.
    """
    try:
        arr_start = raw.find("[")
        if arr_start == -1:
            return None

        items = []
        depth = 0
        in_str = False
        escape = False
        obj_start = -1

        for i, ch in enumerate(raw[arr_start + 1:], arr_start + 1):
            if escape:
                escape = False
                continue
            if ch == "\\" and in_str:
                escape = True
                continue
            if ch == '"' and not escape:
                in_str = not in_str
                continue
            if in_str:
                continue

            if ch == "{":
                if depth == 0:
                    obj_start = i
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0 and obj_start != -1:
                    try:
                        obj = json.loads(raw[obj_start:i + 1])
                        items.append(obj)
                    except json.JSONDecodeError:
                        pass
                    obj_start = -1
            elif ch == "]" and depth == 0:
                break

        return {"resultados": items} if items else None
    except Exception:
        return None


def scan_source_with_anthropic(city, source: dict) -> list[dict]:
    """
    Llama a Anthropic con web_search para escanear una fuente específica.

    Proceso:
    1. Construye el system prompt con contexto de la ciudad
    2. Llama a la API con web_search habilitado
    3. Extrae el bloque de texto final (después de tool_use)
    4. Parsea el JSON (con repair como fallback)
    5. Devuelve lista de resultados

    Raises:
        anthropic.RateLimitError: rate limit de la API (el caller hace retry)
        ValueError: si no hay JSON válido en la respuesta
        TimeoutError: si la llamada supera el tiempo límite
    """
    system_prompt = build_system_prompt(city, source)
    user_message = (
        f"Busca y analiza contenido de la fuente: {source['key']}. "
        f"Ciudad: {san(city.name)}. "
        f"Intendente: {san(city.intendente)}. "
        "Devuelve el JSON solicitado."
    )

    logger.info(f"Llamando a Anthropic para [{source['key']}] - ciudad: {city.name}")

    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=4000,
        tools=[{"type": "web_search_20250305", "name": "web_search"}],
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
        timeout=settings.scan_timeout_s,
    )

    logger.info(f"[{source['key']}] {len(response.content)} bloques, stop_reason: {response.stop_reason}")

    # Extraer texto de los bloques de respuesta
    # La respuesta puede tener: texto_intro + tool_use + tool_result + texto_final
    text_parts = [
        block.text.strip()
        for block in response.content
        if block.type == "text" and block.text
    ]

    if not text_parts:
        raise ValueError(f"Sin texto en respuesta de [{source['key']}]. stop_reason: {response.stop_reason}")

    raw = " ".join(text_parts)
    raw = raw.replace("```json", "").replace("```", "").strip()

    # Encontrar el JSON en el texto
    si = raw.index("{") if "{" in raw else -1
    ei = raw.rindex("}") if "}" in raw else -1

    if si == -1 or ei == -1:
        raise ValueError(f"Sin JSON en respuesta de [{source['key']}]")

    json_str = raw[si:ei + 1]

    try:
        parsed = json.loads(json_str)
    except json.JSONDecodeError as e:
        logger.warning(f"[{source['key']}] JSON parse failed, intentando repair: {e}")
        parsed = repair_json(json_str)
        if not parsed:
            raise ValueError(f"JSON inválido de [{source['key']}]: {e}")
        logger.info(f"[{source['key']}] JSON reparado: {len(parsed.get('resultados', []))} items")

    results = parsed.get("resultados", [])
    logger.info(f"[{source['key']}] {len(results)} resultados encontrados")
    return results
