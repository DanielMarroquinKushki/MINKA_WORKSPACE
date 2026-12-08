"""
BaseAgent — núcleo de todos los agentes del sistema.

Implementa el patrón ReAct (Reason + Act) con tool-calling nativo de Claude,
memoria de sesión, base de conocimiento inyectada y logging estructurado.

Correcciones frente al prompt original:
- ToolRegistry y KnowledgeLoader ahora existen de verdad (ver esos módulos).
- El modelo se resuelve por agente vía config.MODELS (fallback a ANTHROPIC_MODEL).
- El content del assistant se pasa como lista de bloques (formato correcto de la
  Messages API); el user tool_result también.
- Se registra la sesión en output/logs/.
"""

import hashlib
import json
import os
import re
import sys
from abc import ABC, abstractmethod
from collections import Counter
from datetime import datetime, timezone
from time import perf_counter

import anthropic
from rich.console import Console
from rich.panel import Panel

from minka._app import QUIET_ENV
from minka.config_loader import config
from minka.core import progress, security
from minka.core.knowledge.loader import KnowledgeLoader
from minka.core.memory.session_memory import SessionMemory
from minka.core.memory.vector_memory import VectorMemory
from minka.core.observability import trace
from minka.core.orchestrator import coverage_check, response_profile
from minka.core.tools.registry import ToolRegistry, resolve_repo_paths, write_tool_names

console = Console()
# Avisos al dev (p.ej. tool repetida) sin mezclarse con el resultado en stdout.
stderr_console = Console(stderr=True)


_backend_warned = False


def _warn_if_backend_inferred() -> None:
    """Avisa una vez por proceso si Bedrock se infirió de AWS_PROFILE sin LLM_BACKEND."""
    global _backend_warned
    if getattr(config, "BACKEND_INFERRED", False) and not _backend_warned:
        _backend_warned = True
        print(
            f"⚠️ LLM_BACKEND no está definido: se usa Bedrock porque hay AWS_PROFILE "
            f"({config.AWS_PROFILE}). Define LLM_BACKEND=bedrock o LLM_BACKEND=anthropic "
            "en <DATA_DIR>/.env o en config_local.py.",
            file=sys.stderr,
        )


def backend_unavailable_message() -> str | None:
    """Una línea que explica cómo configurar el backend LLM, o None si hay uno
    utilizable: Bedrock (LLM_BACKEND/AWS_PROFILE) o ANTHROPIC_API_KEY real
    (el placeholder "sk-ant-..." de .env.example no cuenta)."""
    if getattr(config, "USE_BEDROCK", False):
        return None
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if key and not key.endswith("..."):
        return None
    data_dir = config.DATA_DIR
    return (
        f"Sin backend LLM: define LLM_BACKEND/AWS_PROFILE en {data_dir}/config_local.py "
        f"o ANTHROPIC_API_KEY en {data_dir}/.env ({config.APP_NAME} --init crea ambos)."
    )


def build_llm_client():
    """Crea el cliente Anthropic según el backend configurado.

    - Bedrock: usa el perfil SSO (aws_profile/aws_region). La renovación
      automática de credenciales la maneja botocore (Capas 1-2).
    - API directa: anthropic.Anthropic() con ANTHROPIC_API_KEY.

    Módulo-nivel para que otros componentes (planner) usen el mismo backend
    que los agentes sin duplicar la lógica.
    """
    if getattr(config, "USE_BEDROCK", False):
        from minka.aws_session_manager import build_anthropic_bedrock

        _warn_if_backend_inferred()
        # Inicializa el session manager (lazy) para dejar la sesión lista.
        config.get_aws_session()
        return build_anthropic_bedrock(config)
    missing = backend_unavailable_message()
    if missing:
        raise RuntimeError(missing)
    return anthropic.Anthropic()


def resolve_model_id(model_id: str) -> str:
    """Devuelve el model ID efectivo para el backend actual.

    En Bedrock lo normaliza al inference profile regional de forma idempotente:
        'claude-opus-4-8'              → 'us.anthropic.claude-opus-4-8'
        'anthropic.claude-opus-4-8'    → 'us.anthropic.claude-opus-4-8'
        'us.anthropic.claude-opus-4-8' → (sin cambios)
    Quita cualquier prefijo de proveedor conocido y antepone el configurado
    (BEDROCK_MODEL_PREFIX), así nunca se duplica ni se apilan prefijos.
    En API directa devuelve el ID sin tocar."""
    if not getattr(config, "USE_BEDROCK", False):
        return model_id
    prefix = getattr(config, "BEDROCK_MODEL_PREFIX", "us.anthropic.")
    base = model_id
    for known in ("us.anthropic.", "eu.anthropic.", "apac.anthropic.", "anthropic."):
        if base.startswith(known):
            base = base[len(known) :]
            break
    return f"{prefix}{base}"


# Bloque user de la penúltima vuelta (ARCH_MAX_ITERATIONS): respuesta con lo recogido.
FINAL_TURN_BLOCK = (
    "---\n"
    "Última vuelta: responde ahora con lo recogido y conserva todas las citas archivo:línea. "
    "No llames más herramientas."
)
ITERATIONS_EXHAUSTED = "Máximo de iteraciones alcanzado sin respuesta final."
INTERRUPTED_PREFIX = "⚠ corrida interrumpida:"
EMPTY_RESPONSE = "⚠ el modelo no devolvió texto"
# Preámbulo del modelo antes de la respuesta final ("Tengo evidencia suficiente.", a veces seguido de
# una línea "---"): se descarta solo si mide menos de PREAMBLE_MAX_CHARS y no trae cabeceras; ver _strip_preamble.
PREAMBLE_MAX_CHARS = 600
PREAMBLE_PHRASES = (
    "Tengo evidencia suficiente", "Tengo suficiente evidencia", "Tengo lo necesario", "Con esto tengo",
    "Tengo todo lo necesario",
)
_PREAMBLE_CITATION_RE = re.compile(r"[\w./-]+\.\w{1,5}:\d+")
_PREAMBLE_HEADING_RE = re.compile(r"^\s*(?:#|\d+\))", re.M)
_PREAMBLE_DASH_LINE_RE = re.compile(r"^[ \t]*-{3,}[ \t]*$", re.M)
_PREAMBLE_PARAGRAPH_RE = re.compile(r"\n[ \t]*\n")
# Última frase del párrafo = una de las frases de la lista cerrada (con cola opcional, sin salto de línea).
_PREAMBLE_ENDING_RE = re.compile(
    r"(?:^|[.!?:…]\s+)(?:" + "|".join(re.escape(p) for p in PREAMBLE_PHRASES) + r")[^\n.!?]*[.!?:…]*\s*$",
    re.I,
)
# Códigos de botocore que significan credenciales/sesión, no servicio.
_CREDENTIAL_CODES = {"UnauthorizedException", "ExpiredToken", "ExpiredTokenException", "AccessDeniedException",
                     "UnrecognizedClientException", "InvalidSignatureException"}
_THROTTLE_CODES = {"ThrottlingException", "TooManyRequestsException", "Throttling", "RequestLimitExceeded"}


def transient_error_types() -> tuple:
    """Errores del SDK de anthropic y de botocore que se convierten en resultado parcial.
    Solo red, timeout, throttling, servicio (5xx) y credenciales; nunca errores de programación."""
    import anthropic
    from botocore import exceptions as be

    return (
        anthropic.APIConnectionError,  # incluye APITimeoutError
        anthropic.RateLimitError,
        anthropic.InternalServerError,
        anthropic.AuthenticationError,
        anthropic.PermissionDeniedError,
        be.ClientError,
        be.NoCredentialsError,
        be.TokenRetrievalError,
        be.UnauthorizedSSOTokenError,
        be.SSOTokenLoadError,
        be.EndpointConnectionError,
        be.ReadTimeoutError,
        be.ConnectTimeoutError,
    )


def classify_transient(exc: BaseException) -> str:
    """timeout | red | throttling | credenciales | servicio."""
    import anthropic
    from botocore import exceptions as be

    if isinstance(exc, (anthropic.APITimeoutError, be.ReadTimeoutError, be.ConnectTimeoutError)):
        return "timeout"
    if isinstance(exc, (anthropic.APIConnectionError, be.EndpointConnectionError)):
        return "red"
    if isinstance(exc, anthropic.RateLimitError):
        return "throttling"
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError, be.NoCredentialsError,
                        be.TokenRetrievalError, be.UnauthorizedSSOTokenError, be.SSOTokenLoadError)):
        return "credenciales"
    if isinstance(exc, be.ClientError):
        code = str(((getattr(exc, "response", None) or {}).get("Error") or {}).get("Code", ""))
        if code in _THROTTLE_CODES:
            return "throttling"
        if code in _CREDENTIAL_CODES:
            return "credenciales"
    return "servicio"


def describe_transient(exc: BaseException, profile: str | None = None) -> str:
    """Una línea para el dev, sin traceback."""
    kind = classify_transient(exc)
    line = f"{INTERRUPTED_PREFIX} {kind} ({type(exc).__name__})."
    if kind == "credenciales":
        prof = profile or getattr(config, "AWS_PROFILE", None) or "<perfil>"
        line += f" Renueva con aws sso login --profile {prof}"
    return line
# Argumentos de tools que se registran en usage.per_iteration[].tools: rutas, rangos y
# patrones. Nunca contenido (write_file, etc.) ni lo que la tool devolvió.
TOOL_LOG_ARGS = (
    "path", "start_line", "end_line", "pattern", "glob", "query", "symbol", "name",
    "repo_filter", "n_results", "collection", "max_depth", "include_ext",
)


def _tool_log_entry(name: str, args: dict, blocked: bool = False) -> dict:
    kept = {}
    for key in TOOL_LOG_ARGS:
        if key in args:
            value = args[key]
            kept[key] = value if isinstance(value, (int, float, bool)) else str(value)[:200]
    entry = {"name": name, "args": kept}
    if blocked:
        entry["blocked"] = True
    return entry



def _is_preamble_paragraph(paragraph: str) -> bool:
    """Párrafo corto, sin cabeceras ni citas, cuya última frase es una de PREAMBLE_PHRASES."""
    text = paragraph.strip()
    return bool(
        text and len(text) < PREAMBLE_MAX_CHARS
        and not _PREAMBLE_HEADING_RE.search(text)
        and not _PREAMBLE_CITATION_RE.search(text)
        and _PREAMBLE_ENDING_RE.search(text)
    )


def _strip_preamble(text: str) -> str:
    """Quita el preámbulo del modelo al inicio del texto final. (1) Si hay una línea de solo guiones
    ("---") y lo anterior mide menos de PREAMBLE_MAX_CHARS sin cabeceras, se descarta lo anterior y la
    línea. (2) Si no hay "---", se descarta el primer párrafo solo si es corto, sin cabeceras ni citas,
    termina en una frase de PREAMBLE_PHRASES y queda al menos un párrafo después. (3) Si no, intacto."""
    dash = _PREAMBLE_DASH_LINE_RE.search(text)
    if dash:
        before = text[:dash.start()].strip()
        if len(before) < PREAMBLE_MAX_CHARS and not _PREAMBLE_HEADING_RE.search(before):
            return text[dash.end():].strip()
        return text
    parts = _PREAMBLE_PARAGRAPH_RE.split(text.strip(), maxsplit=1)
    if len(parts) == 2 and parts[1].strip() and _is_preamble_paragraph(parts[0]):
        return parts[1].strip()
    return text


def _final_text(texts: list[str]) -> str:
    """Texto final a partir de los bloques de texto de la respuesta: el preámbulo puede venir en el mismo
    bloque que la respuesta o en un bloque previo; en ambos casos se quita con _strip_preamble."""
    blocks = [t for t in texts if t and t.strip()]
    if len(blocks) > 1:
        first = _strip_preamble(blocks[0])
        if not first.strip() or _is_preamble_paragraph(first):
            return _strip_preamble(" ".join(blocks[1:]).strip())
    return _strip_preamble(" ".join(texts).strip())


class BaseAgent(ABC):
    def __init__(self, name: str):
        self.name = name
        self.config = config
        self.client = self._build_client()
        # SessionMemory queda sin uso: el historial lo pone el orquestador en
        # `self.conversation` (ConversationMemory única, pares user/assistant).
        self.memory = SessionMemory(agent_name=name)
        self.conversation: list[dict] = []
        # Perfil de concisión de UN run (lo fija el orquestador; ver response_profile.py).
        self.response_profile: str | None = None
        # Voz (cercana|directa|None) y bloque de decisiones/alcance de UN run; van en el user.
        self.voice: str | None = None
        self.decisions_block: str = ""
        # Persona del usuario (core/persona.py, 0.3.0): bloque de UN run al final del mensaje user.
        self.persona_block: str = ""
        # Adjuntos de /adjuntar (core/adjunto.py, 0.6.0, solo libre): bloques de UN run antes del texto del user.
        self.attachment_blocks: list[dict] = []
        # Los fija el orquestador por run: banner "recibió tarea" solo en planes de 2+ pasos;
        # contexto vivo del proyecto como primer bloque del mensaje user (live_context.py).
        self.show_banner: bool = True
        self.live_context_block: str = ""
        self.vector_memory = VectorMemory(
            namespace=getattr(config, "ACTIVE_PROJECT", None) or "global"
        )
        self.tools = ToolRegistry.get_tools_for_agent(name)
        self.knowledge = KnowledgeLoader.load_for_agent(name)
        # Rutas vistas en el run (args de read_file/grep_code y rutas en resultados), solo en memoria:
        # coverage_check cuenta las citas de la respuesta a archivos que no están aquí.
        self.seen_paths = coverage_check.SeenPaths()
        self.iteration_count = 0
        self.max_iterations = 20  # backstop anti loop infinito
        # Tokens reales del último run(). Se inicializa aquí para que exista
        # incluso si nadie llamó a run() todavía.
        self.last_usage = self._empty_usage()

    def _empty_usage(self) -> dict:
        """Acumulador de tokens en cero para un run nuevo."""
        return {
            "agent": self.name,
            "model": None,
            "requests": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0,
            # Desglose del write por TTL: confirma cuál se usó de verdad.
            "cache_creation_5m": 0,
            "cache_creation_1h": 0,
            # Llamadas idénticas a una tool bloqueadas por TOOL_REPEAT_LIMIT.
            "repeated_tool_calls": 0,
            # 1 si la corrida llegó a la vuelta tope-1 y se le pidió la respuesta final.
            "iterations_capped": 0,
            # 1 si la respuesta final se cortó por MAX_TOKENS (stop_reason max_tokens).
            "truncated": 0,
            # 1 si la corrida se interrumpió por red/timeout/throttling/credenciales (parcial) o
            # si el modelo devolvió texto vacío.
            "interrupted": 0,
            "empty_response": 0,
            # Archivos excluidos por política y redacciones por tipo (core/security.py), sin valores.
            # `input_redacted`: cuántas de esas redacciones fueron sobre la entrada (knowledge,
            # contexto vivo, decisiones, recuerdos) y no sobre resultados de tools.
            "security": {"excluded": 0, "redacted": {}, "input_redacted": 0},
            # Una entrada por respuesta del modelo: tokens de la vuelta y, si hubo tool_use,
            # `tools` = [{name, args}] con rutas, rangos y patrones (nunca lo que devolvieron).
            "per_iteration": [],
        }

    def _accumulate_usage(self, response) -> None:
        """Suma el usage de una respuesta al acumulado del run.

        Un run del loop ReAct hace N llamadas al LLM (una por iteración), así que
        el costo real es la suma de todas, no la de la última. Best-effort: la
        contabilidad nunca debe romper el loop del agente.
        """
        try:
            usage = getattr(response, "usage", None)
            if usage is None:
                return
            self.last_usage["requests"] += 1
            self.last_usage["model"] = getattr(response, "model", None) or self.last_usage["model"]
            step = {}
            for key in (
                "input_tokens",
                "output_tokens",
                "cache_creation_input_tokens",
                "cache_read_input_tokens",
            ):
                step[key] = getattr(usage, key, 0) or 0
                self.last_usage[key] += step[key]
            self.last_usage.setdefault("per_iteration", []).append(step)
            # usage.cache_creation desglosa el write por TTL. Puede no venir
            # (backend viejo / sin caching): por eso getattr encadenado.
            breakdown = getattr(usage, "cache_creation", None)
            if breakdown is not None:
                self.last_usage["cache_creation_5m"] += (
                    getattr(breakdown, "ephemeral_5m_input_tokens", 0) or 0
                )
                self.last_usage["cache_creation_1h"] += (
                    getattr(breakdown, "ephemeral_1h_input_tokens", 0) or 0
                )
        except Exception:  # noqa: BLE001 — métricas best-effort
            pass

    @abstractmethod
    def get_system_prompt(self) -> str:
        """Cada agente define su identidad, rol y reglas."""

    # -- Cliente LLM (modo dual: Bedrock vía SSO / API directa) ---------------
    def _build_client(self):
        """Delegado a build_llm_client() (módulo-nivel, compartido con planner)."""
        return build_llm_client()

    # -- Loop ReAct ------------------------------------------------------------
    def run(self, task: str) -> str:
        if getattr(self, "show_banner", True):
            console.print(Panel(f"[bold]{self.name}[/bold] recibió tarea", style="blue"))

        with trace(f"agent:{self.name}", agent=self.name), progress.track(self.name) as prog:
            self._progress = prog
            # Lo que entra al modelo sin pasar por una tool se redacta igual que un tool_result
            # (core/security.py); los conteos se vuelcan a last_usage tras construir el system.
            self._input_redactions = Counter()
            # El pedido del usuario se redacta antes de viajar al modelo y a la memoria vectorial (0.2.34).
            safe_task = self._redact_input(task)
            recalled = self._redact_input(self._recall_memories(safe_task))
            user_content = f"{recalled}\n\n{safe_task}" if recalled else safe_task
            # Contexto vivo del proyecto: primer bloque del mensaje user, nunca en el system.
            # Un solo uso por run; no entra en _log, _remember ni en la memoria compartida.
            # "Ya informado en esta sesión" (response_profile.reported_block): junto al contexto vivo, después del
            # historial (self.conversation) y antes del pedido; un solo uso, redactado, fuera de logs y métricas.
            reported = self._redact_input(getattr(self, "reported_block", "") or "")
            self.reported_block = ""
            if reported:
                user_content = f"{reported}\n\n---\n\n{user_content}"
            live = self._redact_input(getattr(self, "live_context_block", "") or "")
            self.live_context_block = ""
            if live:
                user_content = f"{live}\n\n---\n\n{user_content}"
            # Historial de decisiones y alcance del ticket (core/memory/decisions.py): mismo
            # tratamiento que el contexto vivo: user, un solo uso, fuera de logs y métricas.
            decisions = self._redact_input(getattr(self, "decisions_block", "") or "")
            self.decisions_block = ""
            if decisions:
                user_content = f"{decisions}\n\n---\n\n{user_content}"
            # Perfil breve + voz: bloque al final del mensaje user, nunca en el system (el prefijo
            # cacheado y la línea base de prompts quedan intactos). Un solo uso por run.
            block = response_profile.user_block(
                getattr(self, "response_profile", None) or "", getattr(self, "voice", None), reported=bool(reported)
            )
            self.response_profile = None
            if block:
                user_content = f"{user_content}\n\n{block}"
            # Persona (0.3.0): después del perfil y la voz, redactada, un solo uso; sin persona, nada cambia.
            persona_text = self._redact_input(getattr(self, "persona_block", "") or "")
            self.persona_block = ""
            if persona_text:
                user_content = f"{user_content}\n\n{persona_text}"
            # Copias: el marcador móvil de caché se pone sobre estos dicts, nunca sobre
            # los del historial compartido que el orquestador deja en self.conversation.
            # Los pedidos previos (mensajes user de texto del historial) se redactan en la copia (0.2.34).
            messages = [self._redact_history_message(m) for m in (getattr(self, "conversation", None) or [])]
            attached = list(getattr(self, "attachment_blocks", None) or [])
            self.attachment_blocks = []
            # Sin adjuntos, el mensaje es el string de siempre (request byte-idéntico a 0.5.0).
            messages.append({"role": "user", "content": [*attached, {"type": "text", "text": user_content}]
                             if attached else user_content})
            self.iteration_count = 0
            self.last_usage = self._empty_usage()
            self._tool_calls_seen = Counter()
            self.seen_paths = coverage_check.SeenPaths()
            self._cached_block = None

            # Se construye UNA vez, fuera del loop: el prefijo cacheado debe ser
            # byte-idéntico en cada iteración o el cache no acierta.
            system = self._system_param()
            self._flush_input_redactions()

            while self.iteration_count < self.max_iterations:
                self.iteration_count += 1
                prog.update(iteration=self.iteration_count, status="esperando al modelo")
                self._mark_cache_tail(messages)

                turn_started = perf_counter()
                try:
                    response = self.client.messages.create(
                        model=self._model(),
                        max_tokens=self.config.MAX_TOKENS,
                        system=system,
                        tools=self.tools,
                        messages=messages,
                    )
                except transient_error_types() as exc:
                    # Red, timeout, throttling o credenciales (tras los reintentos del SDK):
                    # resultado parcial con lo ya obtenido. Lo demás (TypeError, Ctrl-C) sube.
                    return self._interrupted(task, messages, exc)
                self._accumulate_usage(response)
                usage = getattr(response, "usage", None)
                if getattr(self, "trace", None) is not None:
                    self._trace_turn(response, usage, turn_started)
                prog.update(
                    tokens_in=getattr(usage, "input_tokens", None),
                    tokens_out=getattr(usage, "output_tokens", None),
                )

                if response.stop_reason == "tool_use":
                    tool_results = self._execute_tools(response)
                    if self.iteration_count == self.max_iterations - 1:
                        # Penúltima vuelta: la siguiente debe ser la respuesta, con lo recogido.
                        tool_results.append({"type": "text", "text": FINAL_TURN_BLOCK})
                        self.last_usage["iterations_capped"] = 1
                        self._warn_iteration_cap()
                    messages.append({"role": "assistant", "content": response.content})
                    messages.append({"role": "user", "content": tool_results})
                    continue

                # end_turn u otro → respuesta final
                if response.stop_reason == "max_tokens":
                    self.last_usage["truncated"] = 1
                result = self._extract_text(response)
                if not result.strip():
                    # Respuesta vacía: fallo explícito, no se memoriza como útil.
                    self.last_usage["empty_response"] = 1
                    self._log(task, EMPTY_RESPONSE)
                    return EMPTY_RESPONSE
                self._remember(safe_task, result)
                self._log(task, result)
                return result

            # Agotó las vueltas pidiendo tools: se entrega el texto que acompañara a la última.
            result = self._extract_text(response) or ITERATIONS_EXHAUSTED
            self._log(task, result)
            return result

    def _trace_turn(self, response, usage, started: float) -> None:
        self.trace.event(
            "turn",
            agent=self.name,
            iteration=self.iteration_count,
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
            cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
            cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
            stop_reason=getattr(response, "stop_reason", None),
            tool_calls=sum(1 for b in (getattr(response, "content", None) or []) if getattr(b, "type", "") == "tool_use"),
            ms=int((perf_counter() - started) * 1000),
        )

    def _trace_tool(self, entry: dict, content: str, started: float, blocked: bool) -> None:
        self.trace.event(
            "tool",
            agent=self.name,
            name=entry.get("name"),
            args=entry.get("args") or {},
            result_chars=len(content),
            result_lines=content.count("\n") + 1 if content else 0,
            is_error=content.startswith("ERROR:"),
            blocked=bool(blocked),
            ms=int((perf_counter() - started) * 1000),
        )

    def _interrupted(self, task: str, messages: list[dict], exc: BaseException) -> str:
        """Texto de las vueltas completadas + línea de interrupción. Marca el usage (el costo de
        las vueltas previas ya está acumulado) y no memoriza nada como recuerdo útil."""
        kind = classify_transient(exc)
        completed = max(self.iteration_count - 1, 0)
        self.last_usage["interrupted"] = 1
        self.last_usage["interrupted_kind"] = kind
        partial = []
        for m in messages:
            if m.get("role") != "assistant":
                continue
            for block in m.get("content") or []:
                text = getattr(block, "text", None) if not isinstance(block, dict) else block.get("text")
                if text:
                    partial.append(text)
        line = f"{INTERRUPTED_PREFIX} {kind}, {completed} vueltas completadas."
        if kind == "credenciales":
            prof = getattr(self.config, "AWS_PROFILE", None) or "<perfil>"
            line += f" Renueva con aws sso login --profile {prof}"
        if not (getattr(self.config, "QUIET", False) or os.getenv(QUIET_ENV)):
            stderr_console.print(f"{self.name}: {line} ({type(exc).__name__})", markup=False, highlight=False, style="yellow")
        result = ("\n\n".join(partial).strip() + "\n\n" + line).strip()
        self._log(task, result)
        return result

    def _warn_iteration_cap(self) -> None:
        if getattr(self.config, "QUIET", False) or os.getenv(QUIET_ENV):
            return
        stderr_console.print(
            f"⚠ {self.name}: vuelta {self.iteration_count} de {self.max_iterations}; "
            "pido la respuesta final con lo recogido.",
            markup=False,
            highlight=False,
            style="yellow",
        )

    # -- Helpers ---------------------------------------------------------------
    def _recall_memories(self, task: str) -> str:
        """Recuerdos de largo plazo relevantes (mem0) como contexto. '' si off/none."""
        mems = self.vector_memory.search(task, limit=3)
        lines = [(m.get("memory", "") if isinstance(m, dict) else str(m)) for m in mems]
        lines = [x for x in lines if x]
        if not lines:
            return ""
        return "Recuerdos relevantes de sesiones anteriores:\n" + "\n".join(
            f"- {x}" for x in lines
        )

    def _remember(self, task: str, result: str) -> None:
        """Guarda el intercambio como recuerdo de largo plazo (mem0). No-op si off."""
        self.vector_memory.add(f"Tarea: {task}\nResultado: {result[:1000]}")

    def _model(self) -> str:
        """Modelo para este agente (config.MODELS[self.name] → DEFAULT_MODEL)."""
        models = getattr(self.config, "MODELS", {})
        default = getattr(self.config, "DEFAULT_MODEL", self.config.ANTHROPIC_MODEL)
        return resolve_model_id(models.get(self.name, default))

    def _build_system_prompt(self) -> str:
        """Identidad (sin tocar) + knowledge redactado. Determinista: el mismo knowledge da el
        mismo texto, así que el prefijo cacheado sigue byte-idéntico entre iteraciones."""
        knowledge = self._redact_input(self.knowledge.get_relevant_context())
        return f"{self.get_system_prompt()}\n\n---\n\n{knowledge}"

    def _redact_input(self, text: str) -> str:
        """Redacta texto que entra al modelo sin pasar por una tool (knowledge, contexto vivo,
        decisiones, recuerdos). Los conteos van a `_input_redactions`, no al acumulador global de
        las tools (se vacía aquí para no contarlos dos veces en `_note_security`)."""
        if not text:
            return text
        out, counts = security.redact(text)
        if counts:
            security.drain_stats()
            acc = getattr(self, "_input_redactions", None)
            if acc is None:
                acc = self._input_redactions = Counter()
            acc.update(counts)
        return out

    def _redact_history_message(self, message: dict) -> dict:
        """Copia del mensaje; si es user con texto, redactado. Los bloques (tool_result) ya vienen redactados."""
        out = dict(message)
        if out.get("role") == "user" and isinstance(out.get("content"), str):
            out["content"] = self._redact_input(out["content"])
        return out

    def _flush_input_redactions(self) -> None:
        """Vuelca `_input_redactions` en last_usage["security"] (por tipo y total de entrada)."""
        counts = getattr(self, "_input_redactions", None) or Counter()
        sec = self.last_usage.setdefault("security", {"excluded": 0, "redacted": {}, "input_redacted": 0})
        for kind, n in counts.items():
            sec["redacted"][kind] = sec["redacted"].get(kind, 0) + n
        sec["input_redacted"] = sec.get("input_redacted", 0) + sum(counts.values())
        self._input_redactions = Counter()

    def _system_param(self) -> str | list[dict]:
        """El system como lo espera la Messages API, con prompt caching.

        El loop ReAct reenvía identidad + knowledge base en CADA iteración: sin
        cache se paga el prefijo completo N veces (medido: 68% del costo de un
        run del architecture_agent). Marcar el bloque con cache_control hace que
        la 1a llamada lo escriba (1.25x) y las N-1 restantes lo lean (0.10x).

        El breakpoint va al final del system porque el prefijo cacheable es, en
        orden: tools -> system -> messages. Así una sola marca cubre también los
        schemas de las tools, que son parte del prefijo.

        Con PROMPT_CACHE_ENABLED=False devuelve el string plano (comportamiento
        anterior), para poder desactivarlo desde config_local.py sin tocar código.
        """
        text = self._build_system_prompt()
        if not getattr(self.config, "PROMPT_CACHE_ENABLED", True):
            return text
        cache_control = {"type": "ephemeral"}
        ttl = self._cache_ttl()
        # "5m" es el default de la API: no se manda, así el payload de los agentes
        # sin override queda byte-idéntico al de antes de este cambio.
        if ttl != "5m":
            cache_control["ttl"] = ttl
        return [{"type": "text", "text": text, "cache_control": cache_control}]

    def _mark_cache_tail(self, messages: list[dict]) -> None:
        """Marcador móvil: cache_control (TTL 5m) en el último bloque del último mensaje
        `user`, quitando el de la vuelta anterior. Así cada vuelta lee del caché todo el
        historial previo y solo escribe el delta (tool_use + tool_result nuevos).

        Siempre 5m aunque el system vaya a 1h: las vueltas van segundos aparte y la API
        exige que las entradas de 1h precedan a las de 5m (system → mensajes cumple).
        Nunca se marcan bloques `assistant` (objetos del SDK). Con PROMPT_CACHE_ENABLED=False
        no marca nada. No cambia el texto que ve el modelo.
        """
        previous = getattr(self, "_cached_block", None)
        if isinstance(previous, dict):
            previous.pop("cache_control", None)
        self._cached_block = None
        if not getattr(self.config, "PROMPT_CACHE_ENABLED", True) or not messages:
            return
        last = messages[-1]
        if last.get("role") != "user":
            return
        content = last.get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
            last["content"] = content
        if not isinstance(content, list) or not content or not isinstance(content[-1], dict):
            return
        content[-1]["cache_control"] = {"type": "ephemeral"}
        self._cached_block = content[-1]

    def _cache_ttl(self) -> str:
        """TTL del cache para este agente (CACHE_TTL_BY_AGENT → CACHE_TTL_DEFAULT).

        Solo "5m" y "1h" son válidos para la API; cualquier otro valor cae a "5m"
        con aviso visible — un typo en config no debe romper todas las corridas,
        pero tampoco debe pasar en silencio haciéndonos creer que el 1h está on.
        """
        by_agent = getattr(self.config, "CACHE_TTL_BY_AGENT", {}) or {}
        ttl = by_agent.get(self.name) or getattr(self.config, "CACHE_TTL_DEFAULT", "5m")
        if ttl not in ("5m", "1h"):
            console.print(f"[yellow]CACHE_TTL inválido ({ttl!r}) para {self.name}; uso 5m.[/yellow]")
            return "5m"
        return ttl

    def _execute_tools(self, response) -> list:
        results = []
        logged = []
        seen = getattr(self, "_tool_calls_seen", None)
        if seen is None:
            seen = self._tool_calls_seen = Counter()
        seen_paths = getattr(self, "seen_paths", None)
        if seen_paths is None:
            seen_paths = self.seen_paths = coverage_check.SeenPaths()
        limit = int(getattr(self.config, "TOOL_REPEAT_LIMIT", 3) or 0)
        prog = getattr(self, "_progress", None)
        for block in response.content:
            if block.type != "tool_use":
                continue
            # La línea "→ Tool" va a stderr y nunca con el progreso vivo (que ya muestra la
            # tool en curso) ni con --quiet: la respuesta en stdout queda limpia.
            if not progress.enabled() and not (
                os.getenv(QUIET_ENV) or getattr(self.config, "QUIET", False)
            ):
                stderr_console.print(f"  → Tool: {block.name}", style="dim", markup=False)
            if prog is not None:
                prog.update(status=f"tool {block.name}")
            # Tope de llamadas idénticas (misma tool, mismos argumentos) por corrida:
            # corta los loops en que el modelo repite la misma lectura.
            key = (block.name, json.dumps(dict(block.input), sort_keys=True, default=str))
            seen[key] += 1
            blocked = bool(limit and seen[key] > limit)
            entry = _tool_log_entry(block.name, dict(block.input), blocked=blocked)
            logged.append(entry)
            tracing = getattr(self, "trace", None) is not None
            tool_started = perf_counter()
            if limit and seen[key] > limit:
                self.last_usage["repeated_tool_calls"] = (
                    self.last_usage.get("repeated_tool_calls", 0) + 1
                )
                msg = (
                    f"Llamada repetida: {block.name} con los mismos argumentos ya se ejecutó "
                    f"{limit} veces en esta corrida. Usa el resultado anterior."
                )
                if not (getattr(self.config, "QUIET", False) or os.getenv(QUIET_ENV)):
                    stderr_console.print(
                        f"⚠ {self.name}: {msg}",
                        markup=False,
                        highlight=False,
                        soft_wrap=True,
                        style="yellow",
                    )
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": f"ERROR: {msg}",
                        "is_error": True,
                    }
                )
                if tracing:
                    self._trace_tool(entry, f"ERROR: {msg}", tool_started, blocked=True)
                continue
            if getattr(self.config, "DEBUG", False):
                console.print(
                    f"    [dim]input:[/dim] {json.dumps(dict(block.input), ensure_ascii=False)[:600]}"
                )
            try:
                tool_fn = ToolRegistry.get(block.name)
                kwargs = dict(block.input)
                # Inyección de config para tools que la necesitan.
                # También si el LLM mandó un dict vacío (falso negativo de drift).
                if block.name == "check_version_drift" and not kwargs.get("repos"):
                    kwargs["repos"] = self.config.REPOS
                # Alias de REPOS → ruta real ANTES de la tool (y del ApprovalGate).
                kwargs, path_error = resolve_repo_paths(
                    block.name, kwargs, getattr(self.config, "REPOS", {})
                )
                if not path_error:
                    seen_paths.add_args(block.name, kwargs)
                if path_error:
                    output = path_error
                elif prog is not None and block.name in write_tool_names():
                    # La tool puede pedir aprobación por stdin: la línea de progreso se borra mientras tanto.
                    prog.pause()
                    try:
                        output = tool_fn(**kwargs)
                    finally:
                        prog.resume()
                else:
                    output = tool_fn(**kwargs)
                # Redacción antes de que el resultado viaje al modelo (core/security.py).
                content, _ = security.redact(str(output))
                if getattr(self.config, "DEBUG", False):
                    console.print(f"    [dim]result:[/dim] {content[:600]}")
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": content,
                    }
                )
            except Exception as exc:  # noqa: BLE001
                content, _ = security.redact(f"ERROR: {exc}")
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": content,
                        "is_error": True,
                    }
                )
            seen_paths.add_result(content)
            if tracing:
                self._trace_tool(entry, content, tool_started, blocked=False)
            self._note_security()
        # Se cuelga de la vuelta que pidió las tools (la última entrada de per_iteration).
        usage = getattr(self, "last_usage", None)
        if logged and usage and usage.get("per_iteration"):
            usage["per_iteration"][-1]["tools"] = logged
        return results

    def _note_security(self) -> None:
        """Acumula exclusiones y redacciones de la tool recién ejecutada en last_usage."""
        stats = security.drain_stats()
        usage = getattr(self, "last_usage", None)
        if not isinstance(usage, dict):
            return
        sec = usage.setdefault("security", {"excluded": 0, "redacted": {}})
        sec["excluded"] = sec.get("excluded", 0) + stats["excluded"]
        for kind, n in stats["redacted"].items():
            sec["redacted"][kind] = sec["redacted"].get(kind, 0) + n

    def _extract_text(self, response) -> str:
        texts = [b.text for b in response.content if hasattr(b, "text")]
        try:
            return _final_text(texts)
        except Exception:  # noqa: BLE001 — el recorte del preámbulo nunca rompe la respuesta
            return " ".join(texts).strip()

    def _log(self, task: str, result: str) -> None:
        """Registra la ejecución en output/logs/ (JSONL). No falla si no puede."""
        try:
            log_dir = self.config.OUTPUT_DIR / "logs"
            from minka.core import metrics as _metrics

            _metrics.mkdir_private(log_dir)
            # Lo que toca disco pasa por la misma redacción que lo que va al modelo. En modo privado
            # (MINKA_PRIVATE=1) solo el hash y la longitud de la tarea, sin vista previa de la respuesta.
            entry = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "agent": self.name,
                "iterations": self.iteration_count,
            }
            if getattr(self.config, "PRIVATE_MODE", False):
                entry["task_sha"] = hashlib.sha256(task.encode("utf-8")).hexdigest()[:16]
                entry["task_len"] = len(task)
                entry["result_len"] = len(result)
            else:
                entry["task"] = security.redact(task)[0]
                entry["result_preview"] = security.redact(result[:500])[0]
            entry["usage"] = self.last_usage
            _metrics.append_private(log_dir / "agent_runs.jsonl", json.dumps(entry, ensure_ascii=False))
        except Exception:  # noqa: BLE001 — el logging nunca debe romper el flujo
            pass
