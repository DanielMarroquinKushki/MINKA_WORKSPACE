"""
config.py — Configuración base del sistema dev-agent.

Estos valores son los defaults del proyecto. Cada dev crea su propio
`<DATA_DIR>/config_local.py` (copiando `config.example.py`) con SUS rutas de repos;
vive fuera del repo, con los datos del usuario (ver DATA_DIR más abajo).

Carga: los módulos deben usar `from config_loader import config` para obtener
la configuración efectiva (base + overrides locales). Ver config_loader.py.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

from minka._app import APP_NAME, DATA_DIR_ENV, PRIVATE_ENV

# ---------------------------------------------------------------------------
# Rutas base
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).parent
KNOWLEDGE_DIR = BASE_DIR / "core" / "knowledge"
# Plantilla de proyecto nuevo: es código del motor, no datos del usuario.
TEMPLATE_DIR = BASE_DIR / "projects" / "_template"

# Datos del usuario (proyectos, salida, índice RAG), fuera del paquete.
# El nombre (APP_NAME, DATA_DIR_ENV) vive solo en _app.py.
# DATA_DIR solo se cambia con la variable de entorno, no con config_local.py:
# las rutas derivadas se calculan aquí, antes de que config_local se aplique.
DATA_DIR = Path(os.getenv(DATA_DIR_ENV) or Path.home() / f".{APP_NAME}").expanduser()
# .env del usuario, ANTES de cualquier os.getenv de abajo. No pisa el entorno del shell.
load_dotenv(DATA_DIR / ".env", override=False)
PROJECTS_DIR = DATA_DIR / "projects"
OUTPUT_DIR = DATA_DIR / "output"
# deepeval lee esta variable al importarse; el motor lo importa después
# (core/evaluator/regression_evals.py). En pytest su plugin va desactivado.
os.environ.setdefault("DEEPEVAL_CACHE_FOLDER", str(DATA_DIR / ".deepeval"))
# Sin telemetría de deepeval ni descargas de Hugging Face (sentence-transformers/rerank): el modelo de
# embeddings local ya está en caché tras la primera vez (ver core/tools/rag/chroma_client.py).
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
# Modo privado (MINKA_PRIVATE=1, docs/SEGURIDAD.md): en disco solo contadores, ids y hashes; nunca el texto
# de tareas, pedidos, vistas previas ni notas. No cambia lo que viaja al modelo ni el prompt_hash.
PRIVATE_MODE = os.getenv(PRIVATE_ENV, "").strip().lower() in ("1", "true", "yes")

# ---------------------------------------------------------------------------
# Model routing — modelo óptimo por tipo de tarea.
# IDs "bare" (sin prefijo de proveedor): resolve_model_id() antepone
# BEDROCK_MODEL_PREFIX en modo Bedrock y los deja tal cual en API directa.
# Override por env (MODEL_*) o en config_local.py.
# ---------------------------------------------------------------------------
MAX_TOKENS = 8192
CONTEXT_WINDOW = 1_000_000  # 1M tokens — permite leer repos completos

MODELS = {
    # Razonamiento complejo — análisis profundo, código crítico
    "orchestrator": os.getenv("MODEL_ORCHESTRATOR", "claude-opus-4-8"),
    "architecture_agent": os.getenv("MODEL_ARCHITECTURE", "claude-opus-4-8"),
    "development_agent": os.getenv("MODEL_DEVELOPMENT", "claude-opus-4-8"),
    "debug_agent": os.getenv("MODEL_DEBUG", "claude-opus-4-8"),
    "meta_agent": os.getenv("MODEL_META", "claude-opus-4-8"),
    # Tareas rápidas — revisión, planeación, reportes
    "pr_review_agent": os.getenv("MODEL_PR_REVIEW", "claude-sonnet-5"),
    "planner": os.getenv("MODEL_PLANNER", "claude-sonnet-5"),
    # OJO con el sufijo -v1:0: en Bedrock los modelos nuevos son "bare"
    # (claude-opus-4-8, claude-sonnet-5) pero los snapshots con fecha exigen
    # el sufijo de versión. Sin él: 400 "The provided model identifier is
    # invalid". resolve_model_id() solo antepone el prefijo regional, no el
    # sufijo. Verificado con `aws bedrock list-inference-profiles` (2026-09-22).
    "report_agent": os.getenv("MODEL_REPORT", "claude-haiku-4-5-20251001-v1:0"),
}

# Fallback — si un agente no está en MODELS usa este.
DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "claude-sonnet-5")

# Legacy — compatibilidad con código que aún use ANTHROPIC_MODEL.
ANTHROPIC_MODEL = MODELS.get("development_agent", DEFAULT_MODEL)

# ---------------------------------------------------------------------------
# Repos del proyecto: {alias: ruta}. Viven en projects/<p>/config.py con rutas relativas
# a REPOS_ROOT; config_local.py aporta REPOS_ROOT (la carpeta de TU equipo) y, si hace
# falta, REPOS_OVERRIDES {alias: ruta} para pisar rutas puntuales. config_loader.resolve_repos
# funde las capas y deja el resultado en config.REPOS (lo que leen tools, citas, indexer,
# doctor…). El esquema viejo (REPOS en config_local) sigue funcionando; `minka doctor`
# avisa la deprecación. REPOS_SOURCE lo fija el loader: "project" | "local" | "none".
# ---------------------------------------------------------------------------
REPOS: dict = {}
REPOS_ROOT: str | None = None
REPOS_OVERRIDES: dict = {}
REPOS_SOURCE = "none"

# Stack del proyecto (core/stacks.py): "go" | "python" | "node". None = "go" y esquema
# viejo. Decide extensiones de código, comando de tests, archivo de dependencias, knowledge
# profesional por defecto y qué tools exclusivas de Go se registran.
STACK: str | None = None
# Cumplimiento opcional, p. ej. ["pci"]: habilita check_pci_compliance y la checklist PCI.
# None = esquema viejo: ["pci"] solo si STACK también es None; con STACK declarado, [].
COMPLIANCE: list | None = None

# ---------------------------------------------------------------------------
# Parametrización por proyecto (Arnés Global)
# Los valores reales viven en projects/<proyecto>/config.py. Aquí solo hay
# defaults vacíos seguros para correr sin proyecto activo (p.ej. --help).
# ---------------------------------------------------------------------------
# Nombre del módulo compartido cuya versión se compara entre repos.
CORE_MODULE_NAME = ""

# Pilares/valores del equipo que el gate y las lentes recuerdan. Vacío = se omiten.
TEAM_PILLARS: list = []
TEAM_PILLARS_HEADING = "Pilares del equipo"
TEAM_PILLARS_READABILITY = ""  # referencia en la lente de Legibilidad (4R)
TEAM_PILLARS_LINE_CAP_HINT = ""  # línea extra en el aviso de Line Cap

# Reglas de riesgo extra del proyecto: (id, severidad, regex, descripción).
# Un id que ya existe en el core lo reemplaza en su posición; si no, se agrega.
RISK_PATTERNS: list = []
# Alertas extra de validate_diff: (needle, mensaje). Mismo criterio por needle.
PR_DIFF_ALERTS: list = []

# Checklist que se incrusta en cada descripción de PR generada.
PR_CHECKLIST: list = []

# Qué archivos .md de knowledge/ ve cada agente.
AGENT_KNOWLEDGE: dict = {}

# Qué tools puede usar cada agente.
AGENT_TOOLS: dict = {}

# ---------------------------------------------------------------------------
# Autonomía
# ---------------------------------------------------------------------------
AUTONOMY_LEVEL = 3  # 3=requiere aprobación, 5=semi-autónomo, 6=autónomo
DEBUG = False  # --debug en main.py lo activa: muestra input/output de cada tool
QUIET = False  # --quiet en main.py: sin líneas de decisión, métricas ni avisos en stderr
PROGRESS_ENABLED = True  # main.py lo apaga con --json-out; core/progress.py también exige TTY
# Historial único de la sesión (core/memory/conversation_memory.py): turnos útiles que
# viajan a cada agente como pares user/assistant y tope de chars del resultado guardado.
HISTORY_MAX_TURNS = int(os.getenv("HISTORY_MAX_TURNS", "5"))
HISTORY_RESULT_CHARS = int(os.getenv("HISTORY_RESULT_CHARS", "1500"))
# Pegados en el REPL (core/repl_input.py, solo con TTY): un pegado de al menos
# PASTE_COLLAPSE_LINES líneas o PASTE_COLLAPSE_CHARS caracteres se muestra como
# "[Pegado #N +M líneas]" y se expande al enviarlo; desde PASTE_WARN_TOKENS estimados avisa.
PASTE_COLLAPSE_LINES = int(os.getenv("PASTE_COLLAPSE_LINES", "3"))
PASTE_COLLAPSE_CHARS = int(os.getenv("PASTE_COLLAPSE_CHARS", "500"))
PASTE_WARN_TOKENS = int(os.getenv("PASTE_WARN_TOKENS", "2000"))
# Contexto vivo del proyecto (core/memory/live_context.py): <proyecto>.md de
# ACTIVE_CONTEXT_DIR + última entrada real del session_log, como primer bloque del mensaje
# user (nunca en el system). None = <DATA_DIR>/active-context; se sobreescribe en
# config_local.py (o con la env ACTIVE_CONTEXT_DIR) cuando vive fuera del directorio de datos.
ACTIVE_CONTEXT_DIR = os.getenv("ACTIVE_CONTEXT_DIR") or None
LIVE_CONTEXT_ENABLED = os.getenv("LIVE_CONTEXT_ENABLED", "true").strip().lower() in ("1", "true", "yes")
# Memoria con cuarentena (core/memory/memoria.py): al cerrar el REPL o con `minka memoria proponer` se
# guardan hasta MEMORIA_MAX_PROPUESTAS afirmaciones con cita verificada en projects/<p>/memoria/pendientes/
# (MEMORIA_KEEP_DAYS); una persona las aprueba con `minka memoria revisar`. Apagada en modo privado.
MEMORIA_ENABLED = os.getenv("MEMORIA_ENABLED", "true").strip().lower() in ("1", "true", "yes")
# `knowledge init --with-model` (core/knowledge/model_draft.py): tope de gasto por corrida, tamaño por archivo
# y total de lo que se envía al modelo. El modelo es el de report_agent salvo KNOWLEDGE_MODEL.
KNOWLEDGE_MODEL_MAX_USD = float(os.getenv("KNOWLEDGE_MODEL_MAX_USD", "1.00"))
KNOWLEDGE_MODEL_MAX_FILE_BYTES = int(os.getenv("KNOWLEDGE_MODEL_MAX_FILE_BYTES", "60000"))
KNOWLEDGE_MODEL_MAX_TOTAL_CHARS = int(os.getenv("KNOWLEDGE_MODEL_MAX_TOTAL_CHARS", "120000"))
KNOWLEDGE_MODEL = os.getenv("KNOWLEDGE_MODEL", "") or None
MEMORIA_MAX_PROPUESTAS = int(os.getenv("MEMORIA_MAX_PROPUESTAS", "5"))
MEMORIA_KEEP_DAYS = int(os.getenv("MEMORIA_KEEP_DAYS", "30"))
LIVE_CONTEXT_MAX_LINES = int(os.getenv("LIVE_CONTEXT_MAX_LINES", "60"))
LIVE_CONTEXT_MAX_TOKENS = int(os.getenv("LIVE_CONTEXT_MAX_TOKENS", "750"))
LIVE_CONTEXT_STALE_DAYS = int(os.getenv("LIVE_CONTEXT_STALE_DAYS", "7"))
# Bloque "Última sesión" (0.10.0): últimos turnos del punto de control + última entrada de la bitácora, en el
# mensaje user del primer turno de la sesión (guiado y libre). Tope propio, aparte del contexto vivo.
LAST_SESSION_MAX_LINES = int(os.getenv("LAST_SESSION_MAX_LINES", "40"))
LAST_SESSION_MAX_TOKENS = int(os.getenv("LAST_SESSION_MAX_TOKENS", "900"))
# Verificador: una fecha o ADR del session_log/decisions_log citada en la respuesta con más de estos
# días lleva "(entrada del <fecha>; verifica en el código)". Esos archivos son solo evidencia del
# verificador: nunca van al prompt ni a AGENT_KNOWLEDGE.
CONTEXT_STALE_DAYS = int(os.getenv("CONTEXT_STALE_DAYS", "30"))
# Verificación de citas archivo:línea de la respuesta contra REPOS
# (core/orchestrator/citation_check.py): anota "⚠ no existe" y cuenta en métricas.
CITATION_CHECK_ENABLED = os.getenv("CITATION_CHECK_ENABLED", "true").strip().lower() in (
    "1",
    "true",
    "yes",
)
# Pregunta de información simple (sin verbo de escritura, fallo ni encadenado) →
# architecture directo, sin planner: $0 de routing y 100% determinista.
PLANNER_SKIP_INFO = os.getenv("PLANNER_SKIP_INFO", "true").strip().lower() in ("1", "true", "yes")
# Un pedido de reporte, informe o resumen ejecutivo lo atiende architecture con perfil decisión
# (router.apply_hard_rules sustituye report_agent y colapsa el plan). True restaura report_agent;
# también por proyecto. "documenta", "documento" y "minuta" siguen en report_agent (sin datos de evals).
REPORT_VIA_AGENT = os.getenv("REPORT_VIA_AGENT", "false").strip().lower() in ("1", "true", "yes")
# Veces que una misma tool con los mismos argumentos puede ejecutarse por corrida.
TOOL_REPEAT_LIMIT = int(os.getenv("TOOL_REPEAT_LIMIT", "3"))
# Freno de gasto (core/orchestrator/budget.py): tope por sesión del REPL (un "sí" lo sube otro
# escalón), ráfaga de BURST_N corridas con agente a menos de BURST_GAP_SECONDS del fin de la
# anterior, y estimado previo (router llm o plan de 2+ pasos) que pide confirmación si supera
# ESTIMATE_CONFIRM_USD. DAILY_MAX_USD solo avisa en `stats` y `doctor`. 0 = apagado.
SESSION_MAX_USD = float(os.getenv("SESSION_MAX_USD", "5.0"))
BURST_N = int(os.getenv("BURST_N", "3"))
BURST_GAP_SECONDS = float(os.getenv("BURST_GAP_SECONDS", "5"))
ESTIMATE_CONFIRM_USD = float(os.getenv("ESTIMATE_CONFIRM_USD", "0.50"))
ESTIMATE_MIN_RUNS = int(os.getenv("ESTIMATE_MIN_RUNS", "5"))
DAILY_MAX_USD = float(os.getenv("DAILY_MAX_USD", "20.0"))
# Tope de vueltas del architecture_agent por corrida (core/agents/base_agent.py): en la vuelta
# tope-1 se le pide la respuesta final con lo recogido; la corrida cuenta en iterations_capped.
ARCH_MAX_ITERATIONS = int(os.getenv("ARCH_MAX_ITERATIONS", "8"))
# Plan de varios pasos: cuántos caracteres del resultado de cada paso previo ve el siguiente
# agente (state_manager.context_for_next). Si se recorta, se avisa en la línea de decisión.
CONTEXT_NEXT_MAX_CHARS = int(os.getenv("CONTEXT_NEXT_MAX_CHARS", "12000"))
# Verificador determinista de afirmaciones (core/orchestrator/claim_check.py): identificadores
# en backticks, bloques de código y cifras contra REPOS y el resultado previo; anota "⚠ sin respaldo".
VERIFY_CLAIMS_ENABLED = os.getenv("VERIFY_CLAIMS_ENABLED", "true").strip().lower() in ("1", "true", "yes")
# Seguridad en la capa de tools (core/security.py). Ningún agente lee, lista, indexa ni muestra en
# un diff los archivos cuyo nombre o carpeta coincida con estos patrones; el proyecto los amplía
# con EXCLUDE_PATTERNS_EXTRA en projects/<p>/config.py. Cada exclusión cuenta en métricas.
EXCLUDE_PATTERNS: tuple = (
    ".env*", "*.pem", "*.key", "*.p12", "*.jks", "id_rsa*", "credentials", "secrets*", ".aws", ".ssh",
)
EXCLUDE_PATTERNS_EXTRA: tuple = ()
# Búsqueda fuera del stack (core/tools/filesystem/search_tools.py, 0.2.7): cuando grep_code/find_usages
# buscan un NOMBRE LITERAL y la pasada por el glob del stack (*.go) da 0 coincidencias, se recorre una
# sola vez el árbol con estos globs (infraestructura y scripts) y se anexa "[fuera del stack: N
# coincidencias]". *.json no entra por defecto (lockfiles enormes); el proyecto puede añadirlo en
# projects/<p>/config.py. () apaga la pasada. EXTRA_SEARCH_SKIP poda carpetas y archivos además de
# EXCLUDE_PATTERNS. Topes: archivos ≤ EXTRA_SEARCH_MAX_FILE_BYTES, 3 por archivo, 20 en total, líneas a
# 160 caracteres y redactadas. No toca schemas ni prompts (prompt_hash intacto).
EXTRA_SEARCH_GLOBS: tuple = ("serverless.yml", "*.yml", "*.yaml", "Makefile", "*.sh")
EXTRA_SEARCH_SKIP: tuple = (
    "package-lock.json", "*.lock", "go.sum", ".idea", "bin", ".serverless", "vendor", "node_modules", ".git",
)
EXTRA_SEARCH_MAX_FILE_BYTES = 1_000_000
EXTRA_SEARCH_PER_FILE = 3
EXTRA_SEARCH_MAX_HITS = 20
EXTRA_SEARCH_LINE_CHARS = 160
# Redacción de secretos de alta confianza en el resultado de cada tool antes de ir al modelo y en
# agent_runs.jsonl (claves AWS, llaves privadas, JWT, Bearer, PAN válido por Luhn). Nunca hex/KCV/alias.
SECRET_REDACTION_ENABLED = os.getenv("SECRET_REDACTION_ENABLED", "true").strip().lower() in ("1", "true", "yes")
# Voz de la respuesta (core/orchestrator/response_profile.py): "cercana" abre con 1-3 líneas en
# lenguaje natural y cierra con UNA recomendación; "directa" va a la estructura. Bloque en el
# mensaje user (no mueve el prompt_hash); por proyecto en projects/<p>/config.py. --completo,
# --debug y --plain la apagan.
VOICE = os.getenv("VOICE", "cercana").strip().lower() or "cercana"
# Persona del usuario (core/persona.py, 0.3.0): archivo GLOBAL <DATA_DIR>/persona.py con TONO (directo|neutral),
# PROFUNDIDAD (breve|normal|detallado), IDIOMA (código, p. ej. "es") y RIESGO (conservador|equilibrado|atrevido).
# Lo carga config_loader en PERSONA (None sin archivo: no se añade nada). Un campo ausente o no válido toma su valor
# de PERSONA_DEFAULTS. Viaja como bloque del mensaje user, redactado; nunca en el system (no mueve el prompt_hash).
PERSONA_FILENAME = "persona.py"
PERSONA_DEFAULTS = {"tono": "neutral", "profundidad": "normal", "idioma": "es", "riesgo": "equilibrado"}
PERSONA = None
# Modo libre "Minga" (core/minga.py, 0.4.0): agente conversacional sin router, planner ni perfiles. Su modelo, sus
# herramientas y sus topes viven aparte, FUERA de MODELS y AGENT_TOOLS: el prompt_hash del modo guiado no los lee y
# Minga tiene su propia huella (minga_hash). Herramientas solo de lectura y búsqueda; las de escritura se descartan
# aunque se listen. MINGA_MODEL vacío = DEFAULT_MODEL. Topes propios: vueltas por respuesta y USD por sesión libre.
MINGA_MODEL = os.getenv("MINGA_MODEL", "").strip() or None
MINGA_TOOLS = ["read_file", "list_files", "grep_code", "find_interface", "find_usages", "semantic_search"]
MINGA_MAX_ITERATIONS = int(os.getenv("MINGA_MAX_ITERATIONS", "12"))
MINGA_SESSION_MAX_USD = float(os.getenv("MINGA_SESSION_MAX_USD", "10.0"))
# Historial de decisiones (core/memory/decisions.py): hasta N entradas del decisions_log.md del
# proyecto elegidas por términos del pedido, con tope de tokens; va en el mensaje user.
CONTEXT_DECISIONS_ENABLED = os.getenv("CONTEXT_DECISIONS_ENABLED", "true").strip().lower() in ("1", "true", "yes")
CONTEXT_DECISIONS_MAX = int(os.getenv("CONTEXT_DECISIONS_MAX", "3"))
CONTEXT_DECISIONS_MAX_TOKENS = int(os.getenv("CONTEXT_DECISIONS_MAX_TOKENS", "600"))
# 0.10.0: títulos de las decisiones más recientes para Minga y cuando ninguna coincide con el pedido.
CONTEXT_DECISIONS_RECENT = int(os.getenv("CONTEXT_DECISIONS_RECENT", "3"))
# Coincidencia por prefijo de 5 letras en el selector (anula/anular/anulación) cuando la exacta
# devuelve < 2. Apagada por defecto: medida sobre el historial real no añadió decisiones útiles.
CONTEXT_DECISIONS_PREFIX = os.getenv("CONTEXT_DECISIONS_PREFIX", "false").strip().lower() in ("1", "true", "yes")
CONTEXT_DECISIONS_PREFIX_EXCLUDE: tuple = ("proce", "trans", "servi", "respu")
AUTO_COMMIT = False  # True solo en Nivel 5+
AUTO_BRANCH = True  # Siempre crea rama antes de escribir
BRANCH_PREFIX = "agent/"

# Prompt caching: cachea el prefijo (tools + system) entre las iteraciones del
# loop ReAct. El contexto es idéntico en cada vuelta, así que sin cache se paga
# N veces. On por defecto: no cambia el comportamiento del agente, solo el costo.
# Requiere que el prefijo supere el mínimo cacheable del modelo (1024 tokens;
# 2048 en Haiku); por debajo de eso la API simplemente no cachea, sin error.
PROMPT_CACHE_ENABLED = os.getenv("PROMPT_CACHE_ENABLED", "true").strip().lower() in (
    "1",
    "true",
    "yes",
)

# TTL del prompt cache. "5m" (default de la API) o "1h". El write de 1h cuesta
# 2.00x el input (vs 1.25x del de 5m) y las lecturas siguen a 0.10x en ambos:
# solo conviene si hay >=2 corridas al MISMO agente dentro de la hora. Por agente
# a propósito — el prefijo cacheado es distinto en cada uno (KB distinta), así que
# el patrón de reuso también lo es.
CACHE_TTL_DEFAULT = os.getenv("CACHE_TTL_DEFAULT", "5m")
CACHE_TTL_BY_AGENT = {
    # Único con huecos medidos de 5-60 min entre consultas del mismo ticket.
    "architecture_agent": os.getenv("CACHE_TTL_ARCHITECTURE", "1h"),
}

# Techo de líneas (patrón RDD): si un cambio supera este umbral, el ApprovalGate
# ADVIERTE (no bloquea) sugiriendo dividirlo. Cuenta líneas añadidas + borradas.
LINE_CAP = int(os.getenv("LINE_CAP", "150"))

# ---------------------------------------------------------------------------
# RAG — Nivel 4 (stub por ahora)
# ---------------------------------------------------------------------------
RAG_ENABLED = False
CHROMA_PATH = DATA_DIR / ".chromadb"
EMBEDDING_MODEL = "text-embedding-3-small"

# Reranking (two-stage retrieval): reordena los candidatos de ChromaDB con un
# cross-encoder local. Off por defecto; actívalo en config_local.py.
RERANK_ENABLED = os.getenv("RERANK_ENABLED", "").strip().lower() in ("1", "true", "yes")
RERANK_MODEL = os.getenv("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")  # multilingüe
RERANK_CANDIDATES = int(os.getenv("RERANK_CANDIDATES", "50"))  # candidatos antes de rerank

# Memoria semántica de largo plazo (mem0): destila sesiones en "hechos" y los
# recupera por similitud. Off por defecto; actívalo en config_local.py.
VECTOR_MEMORY_ENABLED = os.getenv("VECTOR_MEMORY_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
)
# mem0 usa un LLM para extraer hechos: debe aceptar `temperature` (los Claude más
# nuevos la deprecaron), por eso el default es un Claude 3 (temperature-compatible).
MEM0_LLM_MODEL = os.getenv("MEM0_LLM_MODEL", "us.anthropic.claude-3-haiku-20240307-v1:0")
MEM0_EMBEDDER_MODEL = os.getenv("MEM0_EMBEDDER_MODEL", "amazon.titan-embed-text-v2:0")

# DeepEval usa un LLM como juez (G-Eval); también debe aceptar `temperature` → Claude 3.
EVAL_JUDGE_MODEL = os.getenv("EVAL_JUDGE_MODEL", "us.anthropic.claude-3-haiku-20240307-v1:0")

# Traza local por corrida (`minka trace`): JSONL en <DATA_DIR>/output/trace/<día>/. Off por
# defecto; `--trace` la enciende por corrida. Rotación por días, anunciada al abrir la corrida.
TRACE_ENABLED = os.getenv("TRACE_ENABLED", "").strip().lower() in ("1", "true", "yes")
TRACE_KEEP_DAYS = int(os.getenv("TRACE_KEEP_DAYS", "7"))
# Retención de output/logs/agent_runs.jsonl (no toca las métricas de output/metrics/runs): 14 días,
# 7 en modo privado. La copia agent_runs.jsonl.1 lleva el mismo corte y se borra a los
# AGENT_LOG_COPY_KEEP_DAYS; evals/*_feedback.jsonl de cada proyecto, FEEDBACK_KEEP_DAYS. Todo con aviso.
AGENT_LOG_KEEP_DAYS = int(os.getenv("AGENT_LOG_KEEP_DAYS", "7" if PRIVATE_MODE else "14"))
AGENT_LOG_COPY_KEEP_DAYS = int(os.getenv("AGENT_LOG_COPY_KEEP_DAYS", "14"))
FEEDBACK_KEEP_DAYS = int(os.getenv("FEEDBACK_KEEP_DAYS", "90"))
# Retención de output/metrics/runs/<día>.jsonl (archivos completos más viejos que esto se retiran al
# abrir la primera corrida del proceso, con aviso). Nunca toca output/metrics/baseline_v3.json.
METRICS_KEEP_DAYS = int(os.getenv("METRICS_KEEP_DAYS", "90"))
# `minka doctor` avisa si .chromadb, logs, trace o runs superan este tamaño.
DOCTOR_SIZE_WARN_MB = int(os.getenv("DOCTOR_SIZE_WARN_MB", "500"))
# Salud (core/health.py, paso 12b): `stats --salud` y chequeos no bloqueantes de `doctor` sobre los
# últimos 7 días. Con menos de HEALTH_MIN_N registros por categoría se dice "sin datos suficientes" y
# nunca se alerta. El costo compara la mediana de 7 días contra los 7 anteriores. Las ausencias
# refutadas se muestran siempre como informativas (para revisar), sin umbral.
HEALTH_MIN_N = int(os.getenv("HEALTH_MIN_N", "20"))
# Las citas no encontradas exigen además este mínimo de corridas en la ventana: una sola corrida con
# muchas citas no es tendencia.
HEALTH_MIN_RUNS = int(os.getenv("HEALTH_MIN_RUNS", "5"))
HEALTH_CACHE_MIN = float(os.getenv("HEALTH_CACHE_MIN", "0.80"))
HEALTH_CITATIONS_MISSING_MAX = float(os.getenv("HEALTH_CITATIONS_MISSING_MAX", "0.05"))
HEALTH_COST_RISE_PCT = float(os.getenv("HEALTH_COST_RISE_PCT", "0.25"))

# Observabilidad (Langfuse): trazas del loop de agentes (tokens/costo/latencia).
# Off por defecto. Requiere credenciales LANGFUSE_* en el entorno y un servicio
# Langfuse (self-host Docker o cloud). Actívalo en config_local.py.
OBSERVABILITY_ENABLED = os.getenv("OBSERVABILITY_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
)

# Prompt versioning (Langfuse Prompts): trae los prompts de un registro versionado
# en vez de los archivos *_prompt.py. Off por defecto (usa archivos). Requiere el
# servicio Langfuse + credenciales LANGFUSE_*. Actívalo en config_local.py.
PROMPT_REGISTRY_ENABLED = os.getenv("PROMPT_REGISTRY_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
)

# ---------------------------------------------------------------------------
# Evaluador — Nivel 5+ (stub por ahora)
# ---------------------------------------------------------------------------
EVALUATOR_ENABLED = False
# Tope de costo de una corrida con fix-loop (tarifa de lista, core/pricing.py). 0 = sin tope.
FIX_LOOP_MAX_USD = float(os.getenv("FIX_LOOP_MAX_USD", "2.0"))

# ---------------------------------------------------------------------------
# Meta-agente — Nivel 6 (stub por ahora)
# ---------------------------------------------------------------------------
META_AGENT_ENABLED = False
PROMPT_OPTIMIZATION_ENABLED = False

# ---------------------------------------------------------------------------
# AWS Bedrock / SSO — backend LLM opcional (modo dual)
# ---------------------------------------------------------------------------
# LLM_BACKEND controla qué cliente usan los agentes:
#   - "bedrock"           → anthropic.AnthropicBedrock (vía perfil SSO)
#   - "anthropic" / vacío → anthropic.Anthropic() (API key directa, default)
# Si LLM_BACKEND no está seteado pero SÍ hay AWS_PROFILE, se infiere bedrock y
# build_llm_client avisa (config_loader decide tras el merge con config_local).
AWS_PROFILE = os.getenv("AWS_PROFILE", "bedrock")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")

# Constante en MAYÚSCULAS para que config_local.py pueda sobreescribirla
# (config_loader recalcula USE_BEDROCK después del merge).
LLM_BACKEND = os.getenv("LLM_BACKEND", "").strip().lower()
if LLM_BACKEND:
    USE_BEDROCK = LLM_BACKEND == "bedrock"
else:
    # Sin LLM_BACKEND explícito: usa Bedrock solo si el usuario definió AWS_PROFILE.
    USE_BEDROCK = bool(os.getenv("AWS_PROFILE"))

# Minutos antes de expirar con los que se considera un token "por vencer".
BEDROCK_REFRESH_BEFORE_MINUTES = 5
# Saludos que se responden sin LLM (pedido completo, normalizado: minúsculas, sin
# tildes ni puntuación). Ver core/orchestrator/router.py.
SMALL_TALK_MAX_WORDS = 4
SMALL_TALK_PATTERNS = [
    r"(hola|buenas|buenos dias|buenas tardes|buenas noches|hey|hi|hello)( minka)?",
    r"(muchas )?gracias( minka)?|thanks|thank you",
    r"ok|okay|vale|listo|perfecto|genial|dale|de acuerdo",
    r"adios|chao|bye|hasta luego",
]

# Origen para reinstalar con extras. Vacío = se lee del paquete instalado
# (direct_url.json, PEP 610); si no hay, queda el texto de ejemplo.
INSTALL_SOURCE = ""

# Tope para `aws sso login` (espera a que completes el login en el navegador).
SSO_LOGIN_TIMEOUT_SECONDS = 300
# Cliente Bedrock: lectura y conexión (httpx.Timeout) y reintentos del SDK.
# La conexión también se usa como timeout de la validación STS.
BEDROCK_TIMEOUT_SECONDS = 180
BEDROCK_CONNECT_TIMEOUT_SECONDS = 10
BEDROCK_MAX_RETRIES = 2

# Prefijo de proveedor para los model IDs en Bedrock. Los modelos on-demand se
# invocan vía inference profile regional: "us.anthropic.", "eu.anthropic." o
# "apac.anthropic." según tu región. Cámbialo aquí (o con BEDROCK_MODEL_PREFIX
# en el entorno) sin tocar código.
BEDROCK_MODEL_PREFIX = os.getenv("BEDROCK_MODEL_PREFIX", "us.anthropic.")

# El AWSSessionManager se crea PEREZOSAMENTE (lazy) vía get_aws_session():
# así `python main.py --help` no falla si AWS aún no está configurado, y el
# modo API-directa nunca importa boto3.
_aws_session = None


def get_aws_session():
    """AWSSessionManager compartido para el perfil y la región EFECTIVOS
    (config_local > entorno > "bedrock", resueltos por config_loader). Se recrea
    si cambian (p. ej. tras set_project). Solo se llama cuando USE_BEDROCK es True."""
    global _aws_session
    from minka.aws_session_manager import AWSSessionManager
    from minka.config_loader import config as cfg

    key = (cfg.AWS_PROFILE, cfg.AWS_REGION)
    if _aws_session is None or (_aws_session.profile_name, _aws_session.region) != key:
        _aws_session = AWSSessionManager(
            profile_name=cfg.AWS_PROFILE,
            region=cfg.AWS_REGION,
            refresh_before_minutes=cfg.BEDROCK_REFRESH_BEFORE_MINUTES,
            login_timeout_seconds=cfg.SSO_LOGIN_TIMEOUT_SECONDS,
            connect_timeout_seconds=cfg.BEDROCK_CONNECT_TIMEOUT_SECONDS,
        )
    return _aws_session
