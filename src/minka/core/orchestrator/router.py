"""router — decide qué agente atiende el pedido ANTES de gastar tokens.

Capas, en orden:
1. Respuestas deterministas a costo 0: saludo, estado de la sesión, meta sobre la app.
2. Planner (LLM con fallback por keywords) SOLO sobre el pedido actual; el historial
   va aparte, rotulado "contexto, no enrutar", solo para resolver seguimientos.
3. Reglas duras post-planner: cada agente exige su evidencia en el pedido.
4. Ambigüedad: con turnos previos hereda el agente; sin ellos pide precisar.

main.py antepone el historial al pedido separado por CURRENT_REQUEST_MARKER; aquí se
separa y el historial nunca se enruta.
"""

import re
import unicodedata
from dataclasses import dataclass, field

from minka._app import APP_NAME, PRIVATE_ENV
from minka.config_loader import config
from minka.core.orchestrator.planner import _ROUTING, plan_with_router
from minka.core.tools.git import git_tools

CURRENT_REQUEST_MARKER = "Pedido actual del dev:"

# Agentes que no escriben ni pasan por el ApprovalGate (modo --read-only / bridge).
READONLY_AGENTS = ("architecture_agent", "report_agent", "pr_review_agent")

REASONS = {
    "architecture_agent": "consulta de código",
    "development_agent": "cambio de código",
    "debug_agent": "diagnóstico de fallo",
    "pr_review_agent": "revisión de cambios",
    "report_agent": "reporte",
    "meta_agent": "evaluación de la sesión",
}

# Frases (no palabras sueltas): "estado" solo no es una pregunta de estado.
_STATE_PHRASES = (
    r"en que quedamos",
    r"lo ultimo que vimos",
    r"que hicimos",
    r"que hemos hecho",
    r"donde (nos )?quedamos",
    r"que estabamos haciendo",
    r"resumen de (la|esta) sesion",
)
_META_PHRASES = (
    r"^(que|quien) eres",
    r"que (puedes|sabes) hacer",
    r"como (funcionas|te uso|se usa)",
    r"que agentes (tienes|hay)",
    r"para que sirves",
    r"^(ayuda|help)$",
    r"que comandos",
    rf"(que es|como funciona) {APP_NAME}",
)
_QUERY_WORDS = (
    r"\b(donde|como|que hace[n]?|cual(es)?|por que|flujo|riesgos?|explica|muestra|lista|"
    r"analiza|revisa|describe|compara|busca|cuant[oa]s?|quien)\b"
)
_FOLLOWUP_START = r"^(y|entonces|ahora|tambien|lo mismo|eso|esto|otra vez|de nuevo|igual|el otro|la otra)\b"
# Pregunta de información sobre el proyecto: va a architecture aunque el planner no dé plan.
_INFO_WORDS = (
    r"\b(donde|como|que (hace|hacen|es|son|significa|pasa|ocurre)|por que|cual(es)?|cuant[oa]s?|"
    r"quien|lista|explica|muestra|describe|flujo|riesgos?|dependencias|arquitectura)\b"
)
_PRONOUNS = {"eso", "esto", "aquello", "ello", "lo", "entonces", "ahora", "ya", "y", "o", "de", "el", "la"}
# Forma de error, no la palabra suelta: "configura el timeout" no es un fallo; "falla por
# timeout", "da timeout" o "timed out" sí.
_FAILURE = (
    r"(stack ?trace|traceback|panic|\berror(es)?\b|excepci[oó]n|exception|\bfalla[n]?\b|"
    r"\bfall[oó]\b|no funciona|nil pointer|segfault|\b(por|da|dio|de) timeout\b|timed out|"
    r"time out)"
)
# Encadenado: el pedido pide más de una cosa → planner (puede devolver varios pasos).
_CHAIN_WORDS = r"\b(y luego|luego|despues|ademas|y tambien|y despues|y entonces|y a continuacion)\b"
_DIFF = r"\b(diff|pull request|pr|mr|rama|branch|commit|merge|cambios propuestos)\b"
_REPORT = r"\b(reporte|informe|documenta|documentar|documento|minuta|resumen ejecutivo)\b"
# Subconjunto que, con REPORT_VIA_AGENT=False, atiende architecture con perfil decisión (medido en evals:
# empate o mejor y más barato). "documenta", "documento" y "minuta" no tienen datos: siguen en report_agent.
_REPORT_VIA_ARCH = r"\b(reporte|informe|resumen ejecutivo)\b"
REPORT_VIA_ARCH_PROFILE = "decision"  # response_profile.PROFILE_DECISION, sin importar el módulo aquí
REPORT_VIA_ARCH_NOTICE = "reporte vía architecture (REPORT_VIA_AGENT=False)"
_WRITE_VERBS = sorted(
    {kw for agent, kws in _ROUTING if agent == "development_agent" for kw in kws}
    | {
        "modifica", "modificar", "cambia", "cambiar", "anade", "añade", "agregar",
        "elimina", "eliminar", "borra", "borrar", "renombra", "mueve", "actualiza",
        "actualizar", "arregla", "arreglar",
    }
)
# Sobre el texto original (camelCase se pierde al normalizar).
_CODE_REF = (
    r"(?=\S*[A-Za-z])[\w.-]+/[\w./-]+",  # ruta o rama
    r"\b\w+\.(go|py|ts|js|java|rs|rb|yml|yaml|json|toml|md|sql|proto|sh)\b",  # archivo
    r"\b\w+\(\)",  # función()
    r"`[^`]+`",  # código inline
    r"\b[a-z]+_[a-z_]+\b",  # snake_case
    r"\b[a-z]+[A-Z]\w+\b",  # camelCase
    r"\b(funci[oó]n|archivo|m[eé]todo|clase|m[oó]dulo|paquete|handler|endpoint|lambda|struct|"
    r"interfaz|servicio|tabla|repo|repositorio)\s+[\w./-]{3,}",
)


@dataclass
class RouteDecision:
    router: str
    reason: str
    agents: list[str] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    reply: str | None = None
    confidence: str = "media"
    notices: list[str] = field(default_factory=list)
    # Del planner LLM: por qué no hubo plan (kind/class/message), su reasoning y reintentos.
    planner_error: dict | None = None
    reasoning: str | None = None
    retries: int = 0
    # Texto que el orquestador añade a la tarea del agente (p.ej. qué repos revisar).
    task_suffix: str | None = None
    # Tokens de la(s) llamada(s) al planner LLM: el orquestador los suma al costo de la corrida.
    usage: dict | None = None
    # Reglas locales (capas 1 y 4) evaluadas y descartadas antes de esta decisión; solo informa
    # (`minka trace`), no cambia el routing.
    evaluated: list[str] = field(default_factory=list)


# Orden de las reglas locales de `local_decision`; si ninguna aplica, el pedido va al planner.
LOCAL_RULES = (
    "small_talk", "greeting", "state", "meta", "review", "followup_change", "inherit_repo", "aws_logs",
    "failure_direct", "ambiguous", "info_direct",
)

# 0.2.32 — fallo descrito con palabras: con FAILURE_DIRECT_MIN_WORDS o más palabras, sin ruta ni símbolo y sin verbo
# de escritura, va a debug directo (la regla dura de debug ya admite "fallo"); más corto sigue siendo ambiguo.
FAILURE_DIRECT_MIN_WORDS = 6
# 0.2.32 — leer o validar logs de AWS/CloudWatch: minka no accede a AWS; respuesta fija a $0 salvo que cite código.
_AWS_LOGS = r"\b(cloudwatch|log group|logs? de aws)\b"
_AWS_FROM = r"\bdesde aws\b"
AWS_LOGS_REPLY = (
    f"{APP_NAME} no accede a AWS ni a CloudWatch: solo lee código y conocimiento del proyecto.\n"
    "Extrae las líneas con la CLI (aws logs filter-log-events …) y enmascara los datos de tarjeta antes de pegarlas aquí.\n"
    "O pídeme el análisis del código que genera ese log, citando el archivo o la función."
)


ASK_AMBIGUOUS = (
    "Tu pedido es ambiguo. Dime qué quieres (analizar, revisar un diff, depurar un fallo, "
    "implementar un cambio o un reporte) y sobre qué código (ruta, archivo, función o repo), o escribe /ayuda."
)
ASK_NO_PLAN = (
    "No identifiqué una tarea en tu pedido. Dime qué quieres (analizar, revisar un diff, "
    "depurar un fallo, implementar un cambio o un reporte) y sobre qué código."
)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def split_request(task: str) -> tuple[str, str]:
    """(historial, pedido actual). Sin marcador, todo es el pedido."""
    if CURRENT_REQUEST_MARKER in task:
        context, request = task.rsplit(CURRENT_REQUEST_MARKER, 1)
        return context.strip(), request.strip()
    return "", task.strip()


def _short(agent: str) -> str:
    return agent.removesuffix("_agent")


# -- Evidencia en el pedido ------------------------------------------------------
def has_code_reference(request: str, repos: dict | None = None) -> bool:
    if any(re.search(p, request) for p in _CODE_REF):
        return True
    low = _normalize(request)
    return any(re.search(rf"\b{re.escape(_normalize(alias))}\b", low) for alias in (repos or {}))


def sole_repo_alias(request: str, repos: dict | None) -> str | None:
    """Alias de REPOS citado como palabra exacta cuando es la ÚNICA referencia a código del
    pedido ("¿y en el repo hsm?" → "hsm"); None si no cita alias, cita dos o cita algo más."""
    low = _normalize(request)
    hits = [a for a in (repos or {}) if re.search(rf"\b{re.escape(_normalize(a))}\b", low)]
    if len(hits) != 1:
        return None
    rest = re.sub(rf"\b{re.escape(hits[0])}\b", " ", request, flags=re.IGNORECASE)
    return None if any(re.search(p, rest) for p in _CODE_REF) else hits[0]


def is_repo_followup(request: str, repos: dict | None) -> str | None:
    """Seguimiento que solo cambia el repo: pedido corto (≤6 palabras o arranque de
    seguimiento), sin pregunta propia ni verbo de escritura, fallo, diff o reporte, y cuya única
    referencia a código es un alias de REPOS. Devuelve el alias o None."""
    alias = sole_repo_alias(request, repos)
    if alias is None:
        return None
    low = _normalize(request)
    if not (len(low.split()) <= 6 or re.match(_FOLLOWUP_START, low)):
        return None
    if (
        is_information_question(request)
        or has_write_verb(request)
        or has_failure(request)
        or has_diff_reference(request)
        or asks_report(request)
    ):
        return None
    return alias


def has_failure(request: str) -> bool:
    return re.search(_FAILURE, _normalize(request)) is not None


def has_write_verb(request: str) -> bool:
    low = _normalize(request)
    return any(re.search(rf"\b{re.escape(_normalize(v))}\b", low) for v in _WRITE_VERBS)


def has_diff_reference(request: str) -> bool:
    return re.search(_DIFF, _normalize(request)) is not None


def asks_report(request: str) -> bool:
    return re.search(_REPORT, _normalize(request)) is not None


def report_via_architecture(request: str) -> bool:
    """True si el pedido es de reporte/informe/resumen ejecutivo y REPORT_VIA_AGENT está apagado."""
    return not getattr(config, "REPORT_VIA_AGENT", False) and re.search(_REPORT_VIA_ARCH, _normalize(request)) is not None


def _keyword_hit(request: str) -> str | None:
    low = request.lower()
    for agent, keywords in _ROUTING:
        if any(kw in low for kw in keywords):
            return agent
    return None


def is_information_question(request: str) -> bool:
    """Interrogativa o con dónde/cómo/qué/por qué/lista/explica/muestra… y con algún
    sustantivo real: "¿qué opinas de eso?" no lo es, "¿dónde se resuelve el token?" sí."""
    low = _normalize(request)
    m = re.search(_INFO_WORDS, low)
    if not m:
        return False
    rest = low[: m.start()] + low[m.end() :]
    content = [w for w in rest.split() if len(w) >= 4 and w not in _PRONOUNS]
    return bool(content)


def is_simple_info_question(request: str) -> bool:
    """Una sola pregunta de información, sin verbo de escritura, fallo ni encadenado:
    se puede enrutar a architecture sin planner."""
    low = _normalize(request)
    if not is_information_question(request):
        return False
    if has_write_verb(request) or has_failure(request) or re.search(_CHAIN_WORDS, low):
        return False
    return request.count("?") <= 1 and request.count("¿") <= 1


def asks_aws_logs(request: str, repos: dict | None = None) -> bool:
    """Leer o validar logs de AWS/CloudWatch ("cloudwatch", "log group", "logs de aws", "… logs desde aws") sin
    citar archivo ni función: fuera del alcance de minka, respuesta fija a $0. Con código citado sigue su ruta."""
    low = _normalize(request)
    hit = re.search(_AWS_LOGS, low) is not None or (re.search(_AWS_FROM, low) is not None and re.search(r"\blogs?\b", low))
    return bool(hit) and not has_code_reference(request, repos)


def _cites_symbol_or_path(request: str, repos: dict | None = None) -> bool:
    """Ruta, archivo, `func()`, código inline, snake_case, camelCase o alias de REPOS. No cuenta la forma débil
    "servicio/handler/… + palabra" de _CODE_REF: "el servicio falla" no cita código."""
    if any(re.search(p, request) for p in _CODE_REF[:-1]):
        return True
    low = _normalize(request)
    return any(re.search(rf"\b{re.escape(_normalize(alias))}\b", low) for alias in (repos or {}))


def is_failure_description(request: str, repos: dict | None = None) -> bool:
    """Fallo descrito con palabras: forma de error (_FAILURE), FAILURE_DIRECT_MIN_WORDS palabras o más, sin ruta ni
    símbolo (_cites_symbol_or_path) y sin verbo de escritura. Va a debug directo; con menos palabras sigue ambiguo."""
    low = _normalize(request)
    return (
        has_failure(request)
        and not has_write_verb(request)
        and not _cites_symbol_or_path(request, repos)
        and len(low.split()) >= FAILURE_DIRECT_MIN_WORDS
    )


def is_ambiguous(request: str, repos: dict | None = None) -> bool:
    """Ambiguo si: verbo de escritura o fallo SIN código citado ni pregunta de información
    ("arregla el bug"); o sin verbo, pregunta, código, fallo, diff ni reporte y ≤2 palabras
    o arranque de seguimiento. Un fallo descrito con 6+ palabras (is_failure_description) no es ambiguo."""
    low = _normalize(request)
    if not low:
        return True
    code = has_code_reference(request, repos)
    if (
        (has_write_verb(request) or has_failure(request))
        and not code
        and not is_information_question(request)
        and not is_failure_description(request, repos)
    ):
        return True
    if (
        _keyword_hit(request)
        or re.search(_QUERY_WORDS, low)
        or code
        or has_diff_reference(request)
        or asks_report(request)
    ):
        return False
    return len(low.split()) <= 2 or re.match(_FOLLOWUP_START, low) is not None


# -- Capa (a): ¿hay algo que revisar antes de lanzar pr_review? -------------------------
_FILE_EXT = r"\.(?:go|py|ts|js|java|rs|rb|yml|yaml|json|toml|md|sql|proto|sh)\b"
_REF_WORD = r"\b(?:rama|branch|commit|tag|pr|pull request|merge request)\s+#?([\w./-]{2,})"
_HEX_REF = r"\b[0-9a-f]{7,40}\b"
_BRANCH_LIKE = r"\b[\w.-]+/[\w./-]+"


def cited_ref(request: str) -> str | None:
    """Rama, commit o PR citados en el pedido: eso es lo que pr_review debe revisar."""
    m = re.search(_REF_WORD, request, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.search(_HEX_REF, request.lower())
    if m:
        return m.group(0)
    for m in re.finditer(_BRANCH_LIKE, request):
        if not re.search(_FILE_EXT, m.group(0)):
            return m.group(0)
    return None


def _target_repos(request: str, repos: dict | None) -> list[tuple[str, str]]:
    """(alias, ruta) de los repos citados en el pedido; si no cita ninguno, todos los configurados."""
    configured = [(a, p) for a, p in (repos or {}).items() if p]
    low = _normalize(request)
    hits = [(a, p) for a, p in configured if re.search(rf"\b{re.escape(_normalize(a))}\b", low)]
    return hits or configured


def review_decision(request: str, repos: dict | None) -> RouteDecision | None:
    """Pedido de revisión (diff/PR/revisar) sin rama ni commit citados: mira git (solo
    lectura) en los repos citados o en todos. Todos limpios → respuesta a $0; algunos con
    cambios → pr_review limitado a esos; si algún repo no se pudo comprobar → None (planner)."""
    if cited_ref(request):
        return None
    targets = _target_repos(request, repos)
    if not targets:
        return None
    status = {alias: git_tools.has_pending_changes(path) for alias, path in targets}
    dirty = [alias for alias, pending in status.items() if pending is True]
    if dirty:
        clean = [alias for alias, pending in status.items() if pending is False]
        suffix = f"Repos con cambios pendientes: {', '.join(dirty)}."
        if clean:
            suffix += f" Los repos {', '.join(clean)} están limpios: no ejecutes show_diff sobre ellos."
        return RouteDecision(
            "review_direct",
            f"cambios pendientes en {', '.join(dirty)}, directo",
            agents=["pr_review_agent"],
            confidence="alta",
            task_suffix=suffix,
        )
    if all(pending is False for pending in status.values()):
        return RouteDecision(
            "no_changes",
            "sin cambios que revisar",
            reply=(
                f"No hay cambios en {', '.join(status)}: árbol limpio y sin diff contra HEAD. "
                "Cita una rama o commit si quieres revisar algo ya integrado."
            ),
            confidence="alta",
        )
    return None


# Agentes cuyo turno nunca se hereda: una revisión o un cambio no es "contexto" para la
# siguiente pregunta ambigua.
_NO_INHERIT = ("pr_review_agent", "development_agent")
_NOT_USEFUL_PREFIXES = ("⚠️", "❌", "Máximo de iteraciones", "Agente desconocido", "Modo solo lectura")


def is_useful_result(text: str) -> bool:
    """Resultado de agente que sirve como contexto: no es negativa, error ni aviso."""
    head = (text or "").strip()
    return bool(head) and not head.startswith(_NOT_USEFUL_PREFIXES)


# -- Capa 1: respuestas deterministas ------------------------------------------
_GREETING_RE = re.compile(
    r"^\s*(?:hola|buenas|buenos d[ií]as|buenas tardes|buenas noches|hey|hi|hello)"
    rf"(?:\s+{re.escape(APP_NAME)})?(?:\s+(?:equipo|a todos|de nuevo))?[\s,.;:!¡\-–—]+",
    re.IGNORECASE,
)


def strip_greeting(request: str) -> str | None:
    """Texto que sigue a un saludo inicial ("hola, ¿dónde…?" → "¿dónde…?"); None si no hay
    saludo o si no hay nada detrás (eso lo atiende small_talk)."""
    m = _GREETING_RE.match(request or "")
    if not m:
        return None
    rest = request[m.end():].strip()
    return rest or None


def has_task_signal(request: str, repos: dict | None = None) -> bool:
    """Algo que enrutar: palabra clave, pregunta, código, diff, reporte, verbo o fallo."""
    low = _normalize(request)
    return bool(
        _keyword_hit(request)
        or re.search(_QUERY_WORDS, low)
        or is_information_question(request)
        or has_code_reference(request, repos)
        or has_diff_reference(request)
        or asks_report(request)
        or has_write_verb(request)
        or has_failure(request)
    )


def small_talk_reply(request: str, agent_names: tuple[str, ...]) -> str | None:
    """Texto fijo si el pedido es solo un saludo/agradecimiento; None si no."""
    text = _normalize(request)
    if not text or len(text.split()) > getattr(config, "SMALL_TALK_MAX_WORDS", 4):
        return None
    patterns = getattr(config, "SMALL_TALK_PATTERNS", [])
    if not any(re.fullmatch(p, text) for p in patterns):
        return None
    # meta_agent solo se puede crear con META_AGENT_ENABLED (MetaAgent.__init__): sin el flag no se lista.
    meta_on = getattr(config, "META_AGENT_ENABLED", False)
    agents = ", ".join(_short(n) for n in agent_names if meta_on or n != "meta_agent")
    return (
        f"¡Hola! Soy {APP_NAME}. Pídeme una tarea concreta (analizar, revisar, "
        f"depurar, documentar o desarrollar). Agentes disponibles: {agents}. "
        "Para ver qué puedes hacer en este proyecto usa /ayuda."
    )


STATE_HEAD_RENDER = "Esta respuesta no consulta el modelo; resumen del contexto guardado:"
STATE_NO_MODEL = "Esta respuesta no consulta el modelo"


def _state_context_lines() -> list[str]:
    """Modo render (0.2.31): resumen del contexto guardado con las funciones de core/ayuda.py (fecha de la
    última sesión y "Próximo paso"), redactado para pantalla. Con MINKA_PRIVATE=1 no se lee nada y se dice."""
    from minka.core import ayuda, security
    from minka.core.memory.live_context import load_live_context

    if getattr(config, "PRIVATE_MODE", False):
        return [f"{STATE_NO_MODEL}; modo privado ({PRIVATE_ENV}=1): no se lee el contexto guardado."]
    project = getattr(config, "ACTIVE_PROJECT", None)
    if not project:
        return [f"{STATE_NO_MODEL}; no hay proyecto activo ni contexto guardado. {ayuda.NO_PROJECT}"]
    live = load_live_context(config, project)
    live_text = getattr(live, "text", "") or ""
    since = ayuda.last_session_date(config, project)
    steps = ayuda.next_step(live_text)
    if not (since or live_text.strip() or ayuda.knowledge_present(config, project)):
        return [
            f"{STATE_NO_MODEL}; no hay contexto guardado para {project}: "
            f"empieza con `{APP_NAME} knowledge init --project {project}`."
        ]
    lines = [STATE_HEAD_RENDER, f"  Última sesión registrada: {since or 'sin session_log'}"]
    if steps:
        lines.append("  Próximo paso:")
        lines.extend(f"    {s}" for s in steps)
    else:
        lines.append("  Próximo paso: sin sección en el contexto vivo (active-context/<proyecto>.md).")
    return [security.redact_for_screen(ayuda.plain(ln))[0] for ln in lines]


def state_reply(request: str, session_turns: list[dict], render: bool | None = None) -> str | None:
    """Respuesta fija de "estado de la sesión" ($0, sin agente). En modo render (config.RENDER_ACTIVE, que
    main fija solo con TTY y sin --plain/--quiet/--json-out/bridge) antepone el resumen del contexto guardado;
    en modo crudo el texto es byte-idéntico al de siempre."""
    text = _normalize(request)
    if not any(re.search(p, text) for p in _STATE_PHRASES):
        return None
    if render is None:
        render = bool(getattr(config, "RENDER_ACTIVE", False))
    if render:
        from minka.core import security

        lines = _state_context_lines()
        if not session_turns:
            lines.append("En esta sesión no hay turnos todavía: pídeme una tarea concreta.")
        else:
            lines.append("En esta sesión:")
            for i, turn in enumerate(session_turns, 1):
                agents = " → ".join(_short(a) for a in turn.get("agents", [])) or "sin agente"
                request_shown = security.redact_for_screen(turn.get("request", "")[:80])[0]
                lines.append(f"  {i}. {request_shown} → {agents}")
        return "\n".join(lines)
    head = f"No tengo contexto del proyecto cargado (eso vive fuera de {APP_NAME})."
    if not session_turns:
        return f"{head} En esta sesión no hay turnos todavía: pídeme una tarea concreta."
    lines = [f"{head} En esta sesión:"]
    for i, turn in enumerate(session_turns, 1):
        agents = " → ".join(_short(a) for a in turn.get("agents", [])) or "sin agente"
        lines.append(f"  {i}. {turn.get('request', '')[:80]} → {agents}")
    return "\n".join(lines)


def meta_reply(request: str, agent_names: tuple[str, ...]) -> str | None:
    """Texto fijo ($0.00) para "¿qué eres?" y similares (_META_PHRASES). Desde 0.8.5 no lista agentes (`agent_names`
    se conserva por la firma): dice qué es, los dos modos y remite a /ayuda y a docs/minka.md, como Minga en libre."""
    text = _normalize(request)
    if not any(re.search(p, text) for p in _META_PHRASES):
        return None
    return (
        f"Soy {APP_NAME}: respondo sobre tu código con citas archivo:línea comprobadas contra los repos del proyecto. "
        "Tengo dos modos: guiado (por defecto; un router elige el agente que atiende cada pedido) y libre "
        "(conversación directa con Minga, que solo lee y busca). En el REPL se cambia con /modo libre o /modo guiado. "
        f"Para ver qué puedes hacer en este proyecto usa /ayuda; la guía completa está en docs/{APP_NAME}.md."
    )


def local_decision(
    request: str,
    session_turns: list[dict],
    agent_names: tuple[str, ...],
    repos: dict | None = None,
) -> RouteDecision | None:
    """Capas 1 y 4. None si el pedido debe ir al planner."""
    tried: list[str] = []
    reply = small_talk_reply(request, agent_names)
    if reply:
        return RouteDecision("small_talk", "saludo", reply=reply, confidence="alta", evaluated=tried)
    tried.append("small_talk")
    # Saludo + texto ("hola minka, estoy de vuelta"): se enruta lo que sigue al saludo; si no trae
    # ninguna señal de tarea, pide precisar ($0) en vez de ir al planner.
    rest = strip_greeting(request)
    if rest is not None:
        inner = local_decision(rest, session_turns, agent_names, repos)
        if inner is not None:
            inner.evaluated = tried + ["greeting"] + inner.evaluated
            return inner
        if not has_task_signal(rest, repos):
            return RouteDecision(
                "ambiguous", "saludo sin tarea: precisa el pedido", reply=ASK_AMBIGUOUS, confidence="baja",
                evaluated=tried + ["greeting"],
            )
    tried.append("greeting")
    reply = state_reply(request, session_turns)
    if reply:
        return RouteDecision("state", "estado de la sesión", reply=reply, confidence="alta", evaluated=tried)
    tried.append("state")
    reply = meta_reply(request, agent_names)
    if reply:
        return RouteDecision("meta", f"meta sobre {APP_NAME}", reply=reply, confidence="alta", evaluated=tried)
    tried.append("meta")
    # (b) revisión sin rama/commit citados: git decide antes del planner ($0 si todo limpio,
    # pr_review limitado a los repos con cambios si los hay).
    if has_diff_reference(request):
        decision = review_decision(request, repos)
        if decision is not None:
            decision.evaluated = list(tried)
            return decision
    tried.append("review")
    # "arregla eso" tras una consulta útil con citas: el código citado en el turno previo es
    # la referencia; development lo recibe como historial.
    last = session_turns[-1] if session_turns else None
    if (
        has_write_verb(request)
        and not has_code_reference(request, repos)
        and last is not None
        and last.get("useful", True)
        and last.get("citations")
        and (last.get("agents") or [""])[-1] not in _NO_INHERIT
    ):
        return RouteDecision(
            "followup_change",
            "cambio sobre el resultado previo, directo",
            agents=["development_agent"],
            confidence="alta",
            evaluated=tried,
        )
    tried.append("followup_change")
    # "¿y en el repo hsm?" tras una consulta útil de architecture con citas: el mismo pedido
    # sobre otro repo, sin planner. Sin turno previo no hay nada que repetir: pide precisar.
    # Tras pr_review/development o sin citas sigue al planner (recibe el historial).
    alias = is_repo_followup(request, repos)
    if alias is not None:
        if (
            last is not None
            and last.get("useful", True)
            and last.get("citations")
            and (last.get("agents") or [""])[-1] == "architecture_agent"
        ):
            return RouteDecision(
                "inherit_repo",
                "mismo pedido, otro repo",
                agents=[last["agents"][-1]],
                confidence="media",
                notices=[f"repo {alias}"],
                task_suffix=f"Repite el análisis anterior sobre el repo {alias}",
                evaluated=tried,
            )
        if last is None:
            return _fallback_decision(
                session_turns, "ambiguous", "ambiguo: precisa el pedido", ASK_AMBIGUOUS, evaluated=tried
            )
    tried.append("inherit_repo")
    # Logs de AWS/CloudWatch sin código citado: fuera del alcance, respuesta fija ($0, sin agente).
    if asks_aws_logs(request, repos):
        return RouteDecision(
            "aws_logs", "logs de AWS: fuera del alcance", reply=AWS_LOGS_REPLY, confidence="alta", evaluated=tried
        )
    tried.append("aws_logs")
    # Fallo descrito con palabras (6+), sin ruta ni símbolo ni verbo de escritura: debug directo.
    if is_failure_description(request, repos):
        return RouteDecision(
            "failure_direct", "fallo descrito, directo", agents=["debug_agent"], confidence="media", evaluated=tried
        )
    tried.append("failure_direct")
    if is_ambiguous(request, repos):
        return _fallback_decision(
            session_turns, "ambiguous", "ambiguo: precisa el pedido", ASK_AMBIGUOUS, evaluated=tried
        )
    tried.append("ambiguous")
    # Pregunta de información simple → architecture directo, sin planner (PLANNER_SKIP_INFO).
    # Un pedido de reporte va al planner aunque traiga palabras de información.
    if (
        getattr(config, "PLANNER_SKIP_INFO", True)
        and is_simple_info_question(request)
        and not asks_report(request)
    ):
        return RouteDecision(
            "info_direct",
            "consulta de información, directo",
            agents=["architecture_agent"],
            confidence="alta",
            evaluated=tried,
        )
    return None


def _fallback_decision(
    session_turns: list[dict],
    router: str,
    reason: str,
    ask_text: str,
    inherit_notices: list[str] | None = None,
    **extra,
) -> RouteDecision:
    """Capa 4: hereda el agente del turno inmediatamente anterior solo si ese turno terminó
    con un resultado útil (no negativa, no "sin cambios", no pregunta de aclaración) y su
    agente no fue pr_review ni development; si no, una línea pidiendo precisar ($0)."""
    last = session_turns[-1] if session_turns else None
    agents = (last or {}).get("agents") or []
    if last and last.get("useful", True) and agents and agents[-1] not in _NO_INHERIT:
        return RouteDecision(
            "inherit",
            "hereda turno previo",
            agents=[agents[-1]],
            notices=list(inherit_notices or []),
            **extra,
        )
    return RouteDecision(router, reason, reply=ask_text, confidence="baja", **extra)


# -- Capa 3: reglas duras ------------------------------------------------------------
def apply_hard_rules(
    steps: list[dict], request: str, has_prev_result: bool, repos: dict | None = None
) -> tuple[list[dict], list[str]]:
    """Cada agente exige su evidencia en el pedido; si falta, el paso pasa a architecture.
    Excepción: un report_agent sin pedido de reporte ni resultado previo se ELIMINA del plan
    (no se convierte en análisis); si el plan queda vacío, cae a architecture.
    Con REPORT_VIA_AGENT=False, un report_agent que sí pidieron (reporte/informe/resumen ejecutivo) pasa a
    architecture con `profile: decision`; si colapsa con el architecture anterior, el perfil se transfiere."""
    rules = {
        "development_agent": (
            lambda: has_write_verb(request) and has_code_reference(request, repos),
            "development exige verbo de escritura y código citado",
        ),
        "debug_agent": (
            lambda: has_failure(request) or has_code_reference(request, repos),
            "debug exige un fallo o código citado",
        ),
        "pr_review_agent": (
            lambda: has_diff_reference(request),
            "pr_review exige diff, PR o rama",
        ),
        "report_agent": (
            lambda: asks_report(request) or has_prev_result,
            "report exige pedir un reporte o un resultado previo",
        ),
    }
    out: list[dict] = []
    notices: list[str] = []
    via_arch = report_via_architecture(request)
    for step in steps:
        agent = step["agent"]
        rule = rules.get(agent)
        profile = step.get("profile")
        if agent == "report_agent" and rule and not rule[0]():
            notices.append(f"regla: {rule[1]} → paso eliminado")
            continue
        if rule and not rule[0]():
            notices.append(f"regla: {rule[1]} → architecture")
            agent = "architecture_agent"
        elif agent == "report_agent" and via_arch:
            agent, profile = "architecture_agent", REPORT_VIA_ARCH_PROFILE
            if REPORT_VIA_ARCH_NOTICE not in notices:
                notices.append(REPORT_VIA_ARCH_NOTICE)
        if out and agent == "architecture_agent" and out[-1]["agent"] == agent:
            if profile:  # el reporte colapsa con el análisis previo: se queda con el perfil decisión
                out[-1]["profile"] = profile
            continue  # dos análisis seguidos sobre el mismo pedido no suman
        new = {**step, "agent": agent}
        if profile:
            new["profile"] = profile
        out.append(new)
    if steps and not out:
        notices.append("regla: plan sin pasos válidos → architecture")
        out.append({**steps[0], "agent": "architecture_agent"})
    return out, notices


# -- Capas 2 + 3 -------------------------------------------------------------------
def plan_decision(
    request: str,
    context: str,
    use_llm: bool,
    session_turns: list[dict],
    repos: dict | None = None,
) -> RouteDecision:
    result = plan_with_router(request, use_llm=use_llm, context=context)
    extra = {
        "planner_error": result.planner_error,
        "reasoning": result.reasoning,
        "retries": result.retries,
        "usage": result.usage,
        # Llegar al planner significa que ninguna regla local aplicó.
        "evaluated": list(LOCAL_RULES),
    }
    if result.router == "no_plan":
        # El LLM respondió sin pasos o con algo que no valida. Una pregunta de
        # información va igual a architecture (solo lectura); lo demás es capa 4.
        # Nunca keywords.
        kind = (result.planner_error or {}).get("kind")
        why = "planner: respuesta inválida" if kind == "validation" else "planner: sin plan"
        if is_information_question(request):
            return RouteDecision(
                "no_plan",
                "pregunta de información",
                agents=["architecture_agent"],
                notices=[f"{why} → architecture"],
                **extra,
            )
        return _fallback_decision(
            session_turns, "no_plan", why, ASK_NO_PLAN, inherit_notices=[why], **extra
        )
    steps = result.steps
    keyword_agent = _keyword_hit(request)
    first = steps[0]["agent"] if steps else None
    if result.router == "llm":
        confidence = "alta" if keyword_agent and first == keyword_agent else "media"
    else:
        confidence = "baja" if result.planner_error else "media"
    has_prev_result = any(t.get("useful", True) and t.get("agents") for t in session_turns)
    steps, notices = apply_hard_rules(steps, request, has_prev_result, repos)
    if any(n != REPORT_VIA_ARCH_NOTICE for n in notices):  # la sustitución del reporte no es una duda
        confidence = "baja"
    if result.planner_error:
        notices.insert(0, f"planner LLM: {result.planner_error['kind']}, keywords")
    agents = [s["agent"] for s in steps]
    reason = REASONS.get(agents[0], "plan") if len(agents) == 1 else f"plan de {len(agents)} pasos"
    return RouteDecision(
        result.router,
        reason,
        agents=agents,
        steps=steps,
        confidence=confidence,
        notices=notices,
        **extra,
    )


def describe(decision: RouteDecision) -> str:
    """Una línea para el dev: `→ architecture (consulta de código) · aviso`.

    Con DEBUG añade el error del planner (clase y mensaje) y su reasoning.
    """
    head = " → ".join(_short(a) for a in decision.agents) or "sin agente"
    line = f"→ {head} ({decision.reason})"
    if decision.notices:
        line += " · " + " · ".join(decision.notices)
    if getattr(config, "DEBUG", False):
        if decision.planner_error:
            err = decision.planner_error
            detail = " ".join(x for x in (err.get("kind"), err.get("class")) if x)
            line += f" · planner_error: {detail}: {err.get('message', '')}"
        if decision.reasoning:
            line += f" · reasoning: {decision.reasoning[:120]}"
    return line


def read_only_message(agents: list[str]) -> str:
    needed = ", ".join(_short(a) for a in agents if a not in READONLY_AGENTS)
    return (
        f"Modo solo lectura: el pedido requiere {needed}, que escribe o depura con el "
        f"ApprovalGate interactivo. Úsalo en el modo conversacional de {APP_NAME}."
    )
