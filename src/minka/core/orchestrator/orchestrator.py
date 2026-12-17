"""
orchestrator — Plan-and-Execute.

1. Recibe el pedido en lenguaje natural.
2. Planifica (planner): decide qué agente(s) y en qué orden.
3. Ejecuta los agentes en secuencia, pasando contexto entre ellos.
4. Consolida los resultados.

Las operaciones de escritura las maneja el propio development_agent vía su
ApprovalGate, así que el orquestador no necesita re-implementar el gate.
"""

import dataclasses
import json
import os
import uuid
from time import perf_counter

from rich.console import Console
from rich.panel import Panel

from minka._app import QUIET_ENV, SOURCE_ENV
from minka.config_loader import config
from minka.core import metrics, minga, persona, render, retention, security, trace_log
from minka.core.memory import checkpoint
from minka.core.memory.conversation_memory import ConversationMemory
from minka.core.memory.live_context import last_session_block, load_live_context, wants_live_context
from minka.core.orchestrator import (
    absence_check,
    approval_gate,
    budget,
    citation_check,
    claim_check,
    contradiction_check,
    coverage_check,
    response_profile,
    router,
)
from minka.core.orchestrator.state_manager import StateManager
from minka.core.schemas import ReviewDecision
from minka.core.tools.analysis.citations import RepoIndex
from minka.core.tools.git import branches as repo_branches
from minka.core.tools.rag import chroma_client

console = Console()


# Agentes disponibles (orden del saludo y claves del registro de _get_agent).
AGENT_NAMES = (
    "architecture_agent",
    "development_agent",
    "pr_review_agent",
    "debug_agent",
    "report_agent",
    "meta_agent",
)


class Orchestrator:
    def __init__(self, config=None):
        # config se acepta por compatibilidad con el prompt; la config real
        # viene de config_loader. Se importa perezosamente para no forzar la
        # creación de clientes Anthropic en --help.
        self.state = StateManager()
        self._agents: dict = {}
        # last_run_ok: False cuando el run no pudo ejecutarse (infra), no cuando
        # el resultado no gustó. Convención del proyecto: los fallos de
        # infraestructura se comunican por valor, no por excepción — así quien
        # llama (main.py, un script) decide el exit code sin atrapar boto3.
        self.last_run_ok: bool = True
        self.last_usage: dict = {"per_agent": [], "totals": {}}
        # Métricas de la última corrida (ver core/metrics.py). `source` lo fija
        # quien crea el orquestador (main.py: repl|cli); SOURCE_ENV lo pisa.
        self.source: str = "cli"
        self.last_run_id: str | None = None
        self.trace: trace_log.RunTrace | None = None
        self.last_router: str | None = None
        self.last_plan: list[str] = []
        self.fix_loop_iters: int = 0
        self.last_run_record: dict = {}
        # Respuesta ANTES de las notas de pantalla ("Búsqueda sobre", "respuesta acotada"); la puntúa
        # `evals quality` (quality_evals.default_runner). Vacía si la corrida no llegó a un agente.
        self.last_raw_result: str = ""
        # Router (core/orchestrator/router.py): decisión del último run y turnos de
        # la sesión (pedido recortado + agentes) para estado y seguimientos.
        self.last_reason: str | None = None
        self.last_confidence: str | None = None
        self.last_decision: router.RouteDecision | None = None
        self.last_exit_code: int | None = None
        # Historial ÚNICO de la sesión, compartido por todos los agentes (solo en memoria).
        self.memory = ConversationMemory(
            max_turns=getattr(config, "HISTORY_MAX_TURNS", 5),
            result_chars=getattr(config, "HISTORY_RESULT_CHARS", 1500),
        )
        # Los fija main.py: --quiet apaga la línea de decisión (stderr);
        # --read-only (o MINKA_SOURCE=bridge) rechaza agentes que escriben.
        self.quiet: bool = False
        self.read_only: bool = False
        self._stderr = Console(stderr=True)
        # Concisión por tipo de pedido (response_profile.py). force_full lo fijan
        # --completo y --debug; los contadores del cierre van al registro de la corrida.
        self.force_full: bool = False
        self.last_profile: str = response_profile.PROFILE_FULL
        self.last_ends_with_offer: bool = False
        self.last_closings_removed: int = 0
        # Citas de la respuesta verificadas contra REPOS (citation_check.py). El índice
        # de basenames se construye una vez por sesión y se rehace si cambia REPOS.
        self._repo_index: RepoIndex | None = None
        self._repo_index_key: tuple | None = None
        self.last_citations_total: int = 0
        self.last_citations_ok: int = 0
        self.last_citations_symbol_far: int = 0
        self.last_citations_symbol_absent: int = 0
        # Una entrada por cita de la corrida (ruta, línea, estado): solo para la capa de presentación.
        self.last_citation_items: list[citation_check.CitationItem] = []
        # Ramas de REPOS (tools/git/branches.py): foto por sesión, refrescada al inicio de cada
        # corrida; solo para /status, el resumen (stderr) y la nota "Búsqueda sobre:". Nunca al modelo.
        self.branches: repo_branches.RepoBranches | None = None
        # Paso 12b: contadores para el registro siguiente (/detalle, /bien, /mal) y gate que cortó la corrida.
        self.pending_detalle_views: int = 0
        self.feedback_counts: dict[str, int] = {"bien": 0, "mal": 0}
        self.last_budget_gate: str | None = None
        self.last_response_lines: int = 0
        self.last_absences: absence_check.AbsenceResult | None = None
        self.last_claims: dict = self._empty_claims()
        # Planes de 2+ pasos: con hide_investigation se muestra solo el último paso y los
        # previos quedan aquí (memoria de la sesión, nunca en disco ni en metrics). /detalle.
        self.hide_investigation: bool = False
        # Voz de la respuesta (None = apagada: --completo, --debug, --plain). La fija main.py.
        self.voice: str | None = None
        self._decisions_cache: tuple[str | None, list] | None = None
        # Citas → valores por pregunta, para avisar inconsistencias entre corridas (solo RAM).
        self.consistency = claim_check.ConsistencyMemory()
        self.investigations: list[dict] = []
        self.last_investigation_line: str | None = None
        self._docs_cache: tuple[str | None, list] | None = None
        self._risk_ids_cache: tuple[str | None, set[str] | None] | None = None
        self._context_dates_cache: tuple[str | None, dict[str, str]] | None = None
        self.last_citations_missing: int = 0
        # Freno de gasto (budget.py): gasto de la sesión, ráfaga y estimado previo. El reloj se
        # inyecta en tests (`self.budget.clock`); las medianas por ruta se leen una vez por sesión.
        self.budget = budget.BudgetState()
        # Modo libre "Minga" (core/minga.py, 0.4.0): arranca en guiado. Libre tiene historial y presupuesto propios
        # (MINGA_SESSION_MAX_USD, escalón igual al tope) y no toca los del modo guiado.
        self.mode: str = minga.MODE_GUIDED
        self.last_mode: str = minga.MODE_GUIDED
        self.free_memory = ConversationMemory(
            max_turns=getattr(config, "HISTORY_MAX_TURNS", 5),
            result_chars=getattr(config, "HISTORY_RESULT_CHARS", 1500),
        )
        self.free_attachment = None  # adjunto.Attachment pendiente de /adjuntar (0.6.0); viaja en el próximo run libre
        self.free_budget = budget.BudgetState(
            ceiling=minga.session_max_usd(), step_usd=minga.session_max_usd(), ceiling_key="MINGA_SESSION_MAX_USD"
        )
        self.route_medians_fn = lambda: metrics.route_median_counts(by_steps=True)
        self._route_medians: dict[str, tuple[float, int]] | None = None
        self.last_estimate: float | None = None
        self.last_estimate_n: int = 0
        # Decisión ya confirmada por el dev (estimado): la siguiente corrida de la MISMA tarea la
        # reutiliza sin volver a llamar al planner.
        self._confirmed: tuple[str, router.RouteDecision] | None = None
        # Contexto vivo del proyecto (live_context.py): foto ÚNICA por sesión, perezosa.
        self._live_context = None
        self._live_context_loaded = False
        # Bloque "Última sesión" (0.10.0): foto de los turnos del punto de control al primer uso (antes de que esta
        # sesión escriba los suyos) y modos que ya lo recibieron en un turno útil.
        self._last_session_turns: list[dict] | None = None
        self._last_session_sent: set[str] = set()

    @property
    def session_usd(self) -> float:
        """Gasto acumulado de la sesión (planner e interrumpidas incluidos)."""
        return self.budget.session_usd

    def _budget_active(self) -> bool:
        return (os.getenv(SOURCE_ENV) or self.source) not in budget.EXEMPT_SOURCES

    def _medians(self) -> dict[str, tuple[float, int]]:
        if self._route_medians is None:
            try:
                self._route_medians = dict(self.route_medians_fn() or {})
            except Exception:  # noqa: BLE001 — sin medianas no hay estimado, nada más
                self._route_medians = {}
        return self._route_medians

    def _estimate(self, decision: router.RouteDecision) -> str | None:
        """Estimado previo solo para router llm o planes de 2+ pasos: mediana real de la clave
        (ruta, nº de pasos) con al menos ESTIMATE_MIN_RUNS corridas; si no, "sin estimado".
        None = no aplica."""
        self.last_estimate, self.last_estimate_n = None, 0
        if decision.router != "llm" and len(decision.agents) < 2:
            return None
        median, n = self._medians().get(metrics.route_key(decision.router, len(decision.agents)), (None, 0))
        if median is not None and n >= int(getattr(config, "ESTIMATE_MIN_RUNS", 5)):
            self.last_estimate, self.last_estimate_n = float(median), int(n)
        else:
            self.last_estimate_n = int(n)
        return budget.estimate_line(self.last_estimate, self.last_estimate_n)

    def _add_usage(self, usage: dict | None) -> None:
        """Acumula un usage (agente o planner) en self.last_usage. Best-effort."""
        if not usage or not usage.get("requests"):
            return
        self.last_usage["per_agent"].append(usage)
        totals = self.last_usage["totals"]
        for key in ("requests", "input_tokens", "output_tokens", "cache_creation_input_tokens",
                    "cache_read_input_tokens", "cache_creation_5m", "cache_creation_1h"):
            totals[key] = totals.get(key, 0) + (usage.get(key) or 0)

    @staticmethod
    def _empty_claims() -> dict:
        return {
            "checked": 0, "unsupported": 0, "blocks_proposed": 0, "truncated": 0, "doc": 0,
            "decisions_used": 0, "decisions_unsupported": 0,
            "inferred": 0, "inconsistent": 0, "risks_unsupported": 0,
            "contradictory": 0,  # contradiction_check.py: entre pasos del mismo plan
            "unread": 0,  # coverage_check.py: citas a archivos que el paso no vio
        }

    def _verify_claims(self, result: str, request: str, agent) -> str:
        """Gancho por paso (claim_check.py): anota "⚠ sin respaldo" y la salida cortada, y
        acumula contadores. El respaldo es el pedido + los pasos previos del plan + REPOS."""
        if not result or not getattr(config, "VERIFY_CLAIMS_ENABLED", True):
            return result
        try:
            previous = [request, *(s.get("result") or "" for s in self.state.steps)]
            truncated = bool((getattr(agent, "last_usage", None) or {}).get("truncated"))
            from minka.core.memory import decisions as _dec
            from minka.core.tools.registry import ToolRegistry

            usage = getattr(agent, "last_usage", None) or {}
            tools_used = {
                t.get("name") for step in usage.get("per_iteration", []) or [] for t in step.get("tools", []) or []
            } if isinstance(usage, dict) else None
            checked = claim_check.verify(
                result, self._citation_index(), previous, truncated=truncated, docs=self._knowledge_text(),
                decisions=_dec.index(self._decisions()),
                tool_names=frozenset(ToolRegistry.all_names()),
                tools_used=tools_used,
                consistency=self.consistency,
                question=request,
                risk_ids=self._risk_ids(),
                run_id=self.last_run_id,
                context_dates=self._context_dates(),
            )
        except Exception:  # noqa: BLE001 — el verificador nunca rompe la respuesta
            return result
        self.last_claims["checked"] += checked.checked
        self.last_claims["unsupported"] += checked.unsupported
        self.last_claims["blocks_proposed"] += checked.blocks_proposed
        self.last_claims["doc"] += checked.doc_supported
        self.last_claims["truncated"] += 1 if truncated else 0
        self.last_claims["decisions_unsupported"] += checked.decisions_unsupported
        self.last_claims["inferred"] += checked.claims_inferred
        self.last_claims["inconsistent"] += checked.claims_inconsistent
        self.last_claims["risks_unsupported"] += checked.risks_unsupported
        return checked.text

    def _warn_rag_unavailable(self) -> None:
        """Si semantic_search falló por falta de chromadb en este paso, una línea tenue para el dev."""
        if chroma_client.consume_rag_unavailable() and not self.quiet:
            console.print(render.dim_line(chroma_client.RAG_UNAVAILABLE_NOTE))

    def _count_contradictions(self, result: str) -> None:
        """Contradicciones del paso con los anteriores del plan (contradiction_check.py). Solo contador:
        nada se marca en el texto. Best-effort, como el verificador."""
        if not result or not self.state.steps or not getattr(config, "VERIFY_CLAIMS_ENABLED", True):
            return
        try:
            previous = [s.get("result") or "" for s in self.state.steps]
            self.last_claims["contradictory"] += contradiction_check.count(previous, result, self._citation_index())
        except Exception:  # noqa: BLE001
            pass

    def _count_unread(self, result: str, agent) -> None:
        """Citas del paso a archivos que el agente no vio (coverage_check.py): solo contador, nada se
        marca ni se relanza. Un agente sin `seen_paths` (falso) no cuenta."""
        if not result or not getattr(config, "VERIFY_CLAIMS_ENABLED", True):
            return
        try:
            seen = getattr(agent, "seen_paths", None)
            self.last_claims["unread"] += coverage_check.count_unread(result, seen, self._citation_index())
        except Exception:  # noqa: BLE001
            pass

    def _citation_index(self) -> RepoIndex:
        repos = getattr(config, "REPOS", {}) or {}
        key = tuple(sorted((k, str(v)) for k, v in repos.items()))
        if self._repo_index is None or key != self._repo_index_key:
            self._repo_index = RepoIndex(repos)
            self._repo_index_key = key
        return self._repo_index

    def live_context(self):
        """Contexto vivo del proyecto activo, cargado una sola vez por sesión."""
        if not self._live_context_loaded:
            self._live_context = load_live_context(config, getattr(config, "ACTIVE_PROJECT", None))
            self._live_context_loaded = True
        return self._live_context

    def _live_block(self) -> str:
        live = self.live_context()
        return live.user_block() if live else ""

    def _personal_session(self) -> bool:
        """La corrida es la sesión de una persona: ni bridge ni `evals quality`. Las corridas forzadas tampoco lo
        son, pero esas ni siquiera llaman a los bloques de sesión (`_run_forced` usa `_live_block` tal cual)."""
        return (os.getenv(SOURCE_ENV) or self.source) not in checkpoint.SKIP_SOURCES

    def _session_live_block(self, mode: str) -> str:
        """Contexto vivo para la sesión de una persona (0.10.0): sin la sección "Memoria del proyecto", con el aviso
        de plantilla y, hasta el primer turno útil de `mode`, seguido del bloque "Última sesión" (turnos del punto de
        control + última entrada de la bitácora, con tope propio). Bridge y evals reciben `_live_block()` sin cambios;
        sin punto de control y sin nada que quitar del contexto, el resultado también es `_live_block()`."""
        if not self._personal_session():
            return self._live_block()
        live = self.live_context()
        if live is None:
            return ""
        recall = ""
        if mode not in self._last_session_sent:
            if self._last_session_turns is None:
                self._last_session_turns = checkpoint.turns(
                    checkpoint.load(config, getattr(config, "ACTIVE_PROJECT", None))
                )
            recall = last_session_block(
                self._last_session_turns,
                live.entry,
                int(getattr(config, "LAST_SESSION_MAX_LINES", 40)),
                int(getattr(config, "LAST_SESSION_MAX_TOKENS", 900)),
            )
        # Con el bloque "Última sesión", la entrada de la bitácora va ahí y no se repite en el contexto vivo.
        return "\n\n".join(b for b in (live.agent_block(with_entry=not recall), recall) if b)

    def _decisions(self) -> list:
        """Decisiones del proyecto activo, una lectura por proyecto y sesión."""
        from minka.core.memory import decisions

        project = getattr(config, "ACTIVE_PROJECT", None)
        if self._decisions_cache is None or self._decisions_cache[0] != project:
            self._decisions_cache = (project, decisions.load_decisions(config, project))
        return self._decisions_cache[1]

    def _decisions_block(self, request: str, recent: bool = False) -> str:
        """Bloque user con hasta CONTEXT_DECISIONS_MAX decisiones relevantes y el alcance del ticket. Con `recent`
        (0.10.0, solo la sesión de una persona) y ninguna coincidencia, suma los títulos de las más recientes."""
        if not getattr(config, "CONTEXT_DECISIONS_ENABLED", True):
            return ""
        from minka.core.memory import decisions

        try:
            project = getattr(config, "ACTIVE_PROJECT", None)
            selected = decisions.select(self._decisions(), request, int(getattr(config, "CONTEXT_DECISIONS_MAX", 3)))
            scope = decisions.load_scope(config, project)
            titles = self._recent_decisions() if recent and not selected else None
        except Exception:  # noqa: BLE001 — el contexto nunca rompe el run
            return ""
        self.last_claims["decisions_used"] = len(selected)
        return decisions.user_block(
            selected, scope, int(getattr(config, "CONTEXT_DECISIONS_MAX_TOKENS", 600)), recent_titles=titles
        )

    def _recent_decisions(self) -> list:
        from minka.core.memory import decisions

        return decisions.recent(self._decisions(), int(getattr(config, "CONTEXT_DECISIONS_RECENT", 3)))

    def _recent_decisions_block(self) -> str:
        """Modo libre (0.10.0): solo los títulos de las decisiones más recientes; '' si no hay o está apagado."""
        if not getattr(config, "CONTEXT_DECISIONS_ENABLED", True):
            return ""
        from minka.core.memory import decisions

        try:
            return decisions.recent_block(self._recent_decisions())
        except Exception:  # noqa: BLE001 — el contexto nunca rompe el run
            return ""

    @staticmethod
    def _prompt_hash() -> str | None:
        """Huella de la línea base (core/baseline.py); best-effort, nunca rompe el registro."""
        try:
            from minka.core import baseline

            return baseline.prompt_hash()
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _minga_hash() -> str | None:
        try:
            from minka.core import baseline

            return baseline.minga_hash()
        except Exception:  # noqa: BLE001 — la huella nunca rompe el registro
            return None

    @property
    def free_session_usd(self) -> float:
        """Gasto acumulado del modo libre en la sesión."""
        return self.free_budget.session_usd

    def _run_free(self, task: str) -> str:
        """Modo libre (0.4.0): Minga recibe el mensaje tal cual, sin router, planner, perfil ni verificador. Frena con
        su propio BudgetGate (tope de USD y ráfaga); la redacción hacia el modelo es la de BaseAgent; la persona aplica."""
        self.last_router = minga.FREE_ROUTER
        self.last_reason = "modo libre"
        self.last_confidence = "alta"
        self.last_profile = None
        if self.trace is not None:
            self.trace.event("route", router=minga.FREE_ROUTER, reason="modo libre", confidence="alta",
                             agents=[minga.FREE_AGENT], evaluated=[], notices=[], planner_error=None, planner_retries=0)
        if not (self.quiet or os.getenv(QUIET_ENV)):
            self._stderr.print(f"modo libre → {minga.FREE_AGENT}", markup=False, highlight=False, style="dim")
        if self._budget_active():
            try:
                self.free_budget.before_agent()
            except budget.BudgetGate as gate:
                gate.state = self.free_budget  # el "sí" del REPL ajusta el presupuesto de libre, no el del guiado
                raise
        if getattr(config, "USE_BEDROCK", False):
            ok, msg = config.get_aws_session().ensure_sso_login()
            if not ok:
                self.last_run_ok = False
                return msg
        agent = self._get_agent(minga.FREE_AGENT)
        agent.conversation = self.free_memory.as_messages()
        agent.show_banner = False
        agent.response_profile = None
        agent.voice = None
        agent.persona_block = persona.user_block(getattr(config, "PERSONA", None))
        # 0.4.1: contexto vivo del proyecto activo, el mismo del guiado; lo redacta BaseAgent como el resto del user.
        # 0.10.0: en el primer turno útil lleva detrás el bloque "Última sesión"; y los títulos de las decisiones
        # más recientes. Todo en el mensaje user: el prompt de Minga no cambia.
        agent.live_context_block = self._session_live_block(minga.MODE_FREE)
        agent.decisions_block = self._recent_decisions_block()
        agent.trace = self.trace
        self.last_plan = [minga.FREE_AGENT]
        # 0.6.0: un solo uso; en el historial solo queda el marcador, nunca el contenido del adjunto.
        attached, self.free_attachment = self.free_attachment, None
        agent.attachment_blocks = list(attached.blocks) if attached else []
        result = agent.run(task)
        self._record_usage(agent)
        useful = bool((result or "").strip()) and not self._agent_failed(agent)
        self._check_free_citations(result if useful else "")
        request = f"{task}\n\n{attached.marker()}" if attached else task
        self.free_memory.add(request, [minga.FREE_AGENT], result if useful else "", useful)
        if useful:  # 0.10.0: el modo libre también deja punto de control (sin el contenido del adjunto)
            self._last_session_sent.add(minga.MODE_FREE)
            checkpoint.save(config, getattr(config, "ACTIVE_PROJECT", None), request, result,
                            os.getenv(SOURCE_ENV) or self.source, mode=minga.MODE_FREE)
        self.last_response_lines = len(result.splitlines()) if result else 0
        self.last_raw_result = result
        return result

    def _check_free_citations(self, result: str) -> None:
        """Modo libre (0.4.1): citas archivo:línea contra REPOS, solo informativo. El texto de Minga se devuelve tal
        cual (sin marcas); los conteos van al registro y al pie, y los ítems colorean las citas en modo render."""
        if not result or not getattr(config, "CITATION_CHECK_ENABLED", True):
            return
        try:
            checked = citation_check.verify(result, self._citation_index())
        except Exception:  # noqa: BLE001 — el verificador nunca rompe la respuesta
            return
        self.last_citations_total += checked.total
        self.last_citations_missing += checked.missing
        self.last_citations_ok += checked.ok
        self.last_citations_symbol_far += checked.symbol_far
        self.last_citations_symbol_absent += checked.symbol_absent
        self.last_citation_items.extend(checked.items)

    def clear_session(self) -> None:
        """Olvida el historial de la sesión (REPL /clear), incluida la investigación oculta."""
        self.memory.clear()
        self.investigations.clear()
        self.consistency.clear()
        self.free_memory.clear()
        self.free_attachment = None

    def investigation(self, turn: int | None = None) -> dict | None:
        """Investigación oculta del último pedido o del pedido `turn` (1-based en la sesión). Cada
        consulta con resultado cuenta como vista de /detalle en el registro de la corrida siguiente."""
        if not self.investigations:
            return None
        inv = self.investigations[-1] if turn is None else next((i for i in self.investigations if i["turn"] == turn), None)
        if inv is not None:
            self.pending_detalle_views += 1
        return inv

    def _knowledge_text(self) -> list[tuple[str, int, str]]:
        """Knowledge del proyecto (extracted + learning) para el verificador, como líneas
        (archivo, nº, texto); una lectura por proyecto."""
        project = getattr(config, "ACTIVE_PROJECT", None)
        if self._docs_cache is None or self._docs_cache[0] != project:
            base = config.PROJECTS_DIR / project / "knowledge" if project else None
            self._docs_cache = (project, claim_check.load_project_docs(base))
        return self._docs_cache[1]

    def _context_dates(self) -> dict[str, str]:
        """Fechas de team/session_log.md y team/decisions_log.md, solo como evidencia del verificador."""
        project = getattr(config, "ACTIVE_PROJECT", None)
        if self._context_dates_cache is None or self._context_dates_cache[0] != project:
            base = config.PROJECTS_DIR / project / "knowledge" if project else None
            self._context_dates_cache = (project, claim_check.load_context_dates(base))
        return self._context_dates_cache[1]

    def _reported_block(self) -> str:
        """Bloque "Ya informado en esta sesión" (0.2.33) con los turnos previos útiles, hasta HISTORY_MAX_TURNS;
        vacío sin turno útil. Nunca rompe la corrida."""
        try:
            return response_profile.reported_block(self.memory.turns, max_turns=self.memory.max_turns)
        except Exception:  # noqa: BLE001
            return ""

    def refresh_branches(self) -> repo_branches.RepoBranches:
        """Foto de ramas de REPOS (git de solo lectura, sin red); se renueva una vez por corrida."""
        self.branches = repo_branches.RepoBranches(getattr(config, "REPOS", {}) or {})
        return self.branches

    def check_absences(self, shown_text: str) -> "absence_check.AbsenceResult | None":
        """Paso 12b parte 2: cuenta las ausencias de la respuesta YA mostrada y las contrasta con REPOS
        (git grep, ≤ 1 s, ≤ 3 nombres). Solo conteo: completa absences_* en el registro de la corrida;
        nunca marca la respuesta ni avisa al modelo. None si no hay texto o la corrida no se registró."""
        record = self.last_run_record or {}
        if not shown_text or not record.get("run_id"):
            return None
        try:
            result = absence_check.check(shown_text, getattr(config, "REPOS", {}) or {})
        except Exception:  # noqa: BLE001 — nunca rompe el flujo
            return None
        record.update(result.as_fields())
        if result.said:
            metrics.amend_run_record(record["run_id"], result.as_fields())
        self.last_absences = result
        return result

    _SEARCH_TOOLS = ("grep_code", "find_usages", "find_interface", "list_files", "scan_directory")

    def searched_globs(self) -> list[str]:
        """Globs/patrones de archivos que las tools de búsqueda recorrieron en la corrida, según los args
        registrados en usage.per_iteration[].tools (base_agent.TOOL_LOG_ARGS). None/ausente = glob del
        stack. Si EXTRA_SEARCH_GLOBS está activa y hubo un grep literal o find_usages, esos globs también
        cuentan: la pasada fuera del stack corre exactamente cuando el literal no apareció en el stack."""
        from minka.core import stacks
        from minka.core.tools.filesystem import search_tools

        stack_glob = stacks.profile().glob
        globs: list[str] = []
        literal = False

        def add(g: str | None) -> None:
            value = (g or "").strip() or stack_glob
            if value not in globs:
                globs.append(value)

        for u in self.last_usage.get("per_agent") or []:
            for step in (u.get("per_iteration") or []) if isinstance(u, dict) else []:
                for t in step.get("tools") or []:
                    name, args = t.get("name"), t.get("args") or {}
                    if name not in self._SEARCH_TOOLS:
                        continue
                    if name == "grep_code":
                        add(args.get("glob"))
                        literal = literal or (search_tools.is_literal(str(args.get("pattern") or "")) and not args.get("glob"))
                    elif name in ("find_usages", "find_interface"):
                        add(None)
                        literal = literal or name == "find_usages"
                    elif name == "list_files":
                        add(args.get("pattern"))
                    else:
                        ext = args.get("include_ext")
                        add(f"*{ext}" if ext else (stack_glob if ext is None else "*"))
        if literal:
            for g in getattr(config, "EXTRA_SEARCH_GLOBS", ()) or ():
                add(g)
        return globs

    def _with_branch_note(self, text: str) -> str:
        """Solo para mostrar: si la respuesta niega algo, dice sobre qué ramas y archivos se buscó (cuando
        algún repo no está en su base) y avisa "no se buscó en YAML/config" si niega un nombre con pinta de
        infraestructura sin haber recorrido YAML/config. No va a la memoria ni al modelo."""
        if not text or self.branches is None or not repo_branches.mentions_absence(text):
            return text
        try:
            globs = self.searched_globs()
            warning = None
            if absence_check.infra_absences(text) and not any(absence_check.is_config_glob(g) for g in globs):
                warning = absence_check.NO_CONFIG_WARNING
            note = self.branches.search_note(files=", ".join(globs) if globs else None, warning=warning)
        except Exception:  # noqa: BLE001 — la nota nunca rompe la respuesta
            note = self.branches.search_note()
        return f"{text.rstrip()}\n\n_{note}_" if note else text

    def _risk_ids(self) -> set[str] | None:
        """Ids R-nn del risk_catalog.md del proyecto (None si no hay catálogo); una lectura por proyecto."""
        project = getattr(config, "ACTIVE_PROJECT", None)
        if self._risk_ids_cache is None or self._risk_ids_cache[0] != project:
            base = config.PROJECTS_DIR / project / "knowledge" if project else None
            self._risk_ids_cache = (project, claim_check.load_risk_ids(base))
        return self._risk_ids_cache[1]

    def _hide_steps(self, final: str, plan: list[dict], request: str) -> str:
        """Separa el último paso (se muestra) de la investigación previa (se guarda)."""
        marker = f"### [{plan[-1]['agent']}]\n"
        idx = final.rfind(marker)
        if idx < 0:
            return final
        shown, hidden = final[idx + len(marker):], final[:idx].rstrip()
        agents = [s["agent"].replace("_agent", "") for s in plan[:-1]]
        per_agent = self.last_usage.get("per_agent") or []
        turns = sum(int(u.get("requests") or 0) for u in per_agent[:-1])
        line = (
            f"Investigación oculta: {', '.join(agents)} · {turns} vueltas · "
            f"{self.last_citations_total} citas verificadas, {self.last_citations_missing} no encontradas, "
            f"{self.last_claims['unsupported']} sin respaldo · /detalle"
        )
        self.investigations.append(
            {"turn": len(self.memory), "request": request[:80], "agents": agents, "text": hidden, "line": line}
        )
        self.last_investigation_line = line
        console.print(render.dim_line(line))
        return shown

    @property
    def session_turns(self) -> list[dict]:
        """Vista para el router: pedido recortado, agentes, si fue útil y sus citas."""
        return [
            {
                "request": t.request[:120],
                "agents": list(t.agents),
                "useful": t.useful,
                "citations": list(t.citations),
            }
            for t in self.memory.turns
        ]

    @session_turns.setter
    def session_turns(self, turns: list[dict]) -> None:
        self.memory.clear()
        for t in turns:
            self.memory.add(t.get("request", ""), t.get("agents") or [], t.get("result", ""), t.get("useful", True))

    def _record_turn(self, request: str, agents: list[str], useful: bool, result: str = "") -> str:
        """Gancho post-respuesta. Todo turno cuenta (también los de $0): la herencia mira
        el inmediatamente anterior. Aquí se recorta el cierre "¿Quieres que…?" (una línea,
        patrón cerrado, nunca con cita) y se guarda el resultado recortado y sin cabeceras
        `### [agente]`. Devuelve el texto que debe mostrarse."""
        result, offered, removed = response_profile.strip_closing_offer(result)
        self.last_ends_with_offer = self.last_ends_with_offer or offered
        self.last_closings_removed += removed
        # Citas archivo:línea contra REPOS: el texto anotado ("⚠ no existe") es el que se
        # muestra y el que hereda la memoria, para no repetir una cita falsa como cierta.
        if result and getattr(config, "CITATION_CHECK_ENABLED", True):
            checked = citation_check.verify(result, self._citation_index())
            result = checked.text
            self.last_citations_total += checked.total
            self.last_citations_missing += checked.missing
            self.last_citations_ok += checked.ok
            self.last_citations_symbol_far += checked.symbol_far
            self.last_citations_symbol_absent += checked.symbol_absent
            self.last_citation_items.extend(checked.items)
        self.last_response_lines = len(result.splitlines()) if result else 0
        claims = dict(self.last_claims)
        # Señal estructurada para la memoria con cuarentena: ausencias dichas en este turno (sin git grep).
        claims["absences_said"] = (
            absence_check.extract(claim_check.strip_marks(result), getattr(config, "REPOS", {}) or {}).said if result else 0
        )
        self.memory.add(request, agents, result, useful, claims=claims)
        if useful and agents and result:  # punto de control por proyecto para retomar al abrir (0.3.1)
            self._last_session_sent.add(minga.MODE_GUIDED)  # el historial ya lleva lo que aportó "Última sesión"
            checkpoint.save(config, getattr(config, "ACTIVE_PROJECT", None), request, result,
                            os.getenv(SOURCE_ENV) or self.source, mode=minga.MODE_GUIDED)
        return result

    def _get_agent(self, name: str):
        """Lazy-init de agentes: solo se crean cuando se usan (evita crear el
        cliente Anthropic al importar / en --help)."""
        if name in self._agents:
            return self._agents[name]
        if name == minga.FREE_AGENT:  # modo libre: fuera de AGENT_NAMES, que alimenta al router del guiado
            from minka.core.agents.minga_agent import MingaAgent

            self._agents[name] = MingaAgent()
            return self._agents[name]

        from minka.core.agents.architecture_agent import ArchitectureAgent
        from minka.core.agents.debug_agent import DebugAgent
        from minka.core.agents.development_agent import DevelopmentAgent
        from minka.core.agents.meta_agent import MetaAgent
        from minka.core.agents.pr_review_agent import PRReviewAgent
        from minka.core.agents.report_agent import ReportAgent

        classes = (ArchitectureAgent, DevelopmentAgent, PRReviewAgent, DebugAgent, ReportAgent, MetaAgent)
        registry = dict(zip(AGENT_NAMES, classes))
        cls = registry.get(name)
        if cls is None:
            raise KeyError(f"Agente desconocido: {name}")
        self._agents[name] = cls()
        return self._agents[name]

    # -- Persistencia del run (checkpoint/resume, best-effort) ----------------
    def _state_path(self):
        return config.OUTPUT_DIR / "state" / "current_run.json"

    def _save_state(self, task, plan, results, completed, fix_loop_ran) -> None:
        """Persiste el progreso del run. Best-effort: nunca rompe el flujo."""
        if getattr(config, "PRIVATE_MODE", False):
            return  # modo privado: la tarea y los resultados no tocan disco (se pierde el resume)
        try:
            path = self._state_path()
            # Redactado y 0600 en carpeta 0700: lleva la tarea y los resultados completos.
            payload = security.redact(
                json.dumps(
                    {
                        "task": task,
                        "plan": plan,
                        "results": results,
                        "state_history": self.state.steps,
                        "completed": completed,
                        "fix_loop_ran": fix_loop_ran,
                    },
                    ensure_ascii=False,
                )
            )[0]
            metrics.write_private(path, payload)
        except Exception:  # noqa: BLE001 — persistencia best-effort
            pass

    def _load_state(self):
        try:
            path = self._state_path()
            if path.is_file():
                return json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
        return None

    def _clear_state(self) -> None:
        try:
            self._state_path().unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    def _record_usage(self, agent) -> None:
        """Acumula el usage real del agente en self.last_usage.

        Best-effort: la contabilidad de tokens nunca debe romper un run.
        """
        try:
            usage = getattr(agent, "last_usage", None)
            if not usage:
                return
            self.last_usage["per_agent"].append(usage)
            totals = self.last_usage["totals"]
            for key in (
                "requests",
                "input_tokens",
                "output_tokens",
                "cache_creation_input_tokens",
                "cache_read_input_tokens",
                # Desglose del write por TTL: sin esto el costo del cache de 1h
                # se tarifa a 1.25x en bridge.py y queda subestimado.
                "cache_creation_5m",
                "cache_creation_1h",
                "repeated_tool_calls",
                "iterations_capped",
                "truncated",
                "interrupted",
                "empty_response",
            ):
                totals[key] = totals.get(key, 0) + usage.get(key, 0)
            sec = usage.get("security") or {}
            totals["security_excluded"] = totals.get("security_excluded", 0) + int(sec.get("excluded") or 0)
            totals["security_input_redacted"] = totals.get("security_input_redacted", 0) + int(sec.get("input_redacted") or 0)
            red = totals.setdefault("redactions", {})
            for kind, n in (sec.get("redacted") or {}).items():
                red[kind] = red.get(kind, 0) + int(n)
        except Exception:  # noqa: BLE001 — métricas best-effort
            pass

    def _run_forced(self, task: str, request: str, forced_agent: str) -> str:
        """Ejecuta un solo agente, saltando el router (override --agent).

        Existe para llamadas programáticas: sin planner no hay una llamada extra
        al LLM para decidir el routing, y el resultado es determinista.
        Devuelve un string de error (no lanza) si el agente no existe, para que
        quien llama nunca reciba un KeyError desde adentro del orquestador.
        """
        name = forced_agent if forced_agent.endswith("_agent") else f"{forced_agent}_agent"
        try:
            agent = self._get_agent(name)
        except KeyError:
            self.last_run_ok = False
            return f"Agente desconocido: {forced_agent}"
        agent.trace = self.trace

        # Forzado (--agent, bridge): completo, salvo que el pedido sea una consulta de
        # información simple (misma regla que info_direct): entonces perfil breve. --completo,
        # --debug y "en detalle" lo apagan. El router sigue siendo "forced".
        brief = (
            not self.force_full
            and not response_profile.wants_full(request)
            and router.is_simple_info_question(request)
            and not router.asks_report(request)
        )
        reason = "override --agent · consulta breve" if brief else "override --agent"
        self._apply_decision(router.RouteDecision("forced", reason, [name], confidence="alta"))
        self.last_plan = [name]
        self.state.reset()
        agent.conversation = self.memory.as_messages()
        console.print(render.dim_line(f"{name} · {request[:80]}"))
        agent.show_banner = False
        agent.live_context_block = self._live_block()
        agent.reported_block = self._reported_block()
        agent.decisions_block = self._decisions_block(request)
        agent.voice = None  # forzado: sin voz
        self.last_profile = getattr(self, "forced_profile", None) or response_profile.profile_for(
            "info_direct" if brief else "forced", name, force_full=not brief
        )
        agent.response_profile = self.last_profile
        result = agent.run(task)
        self._warn_rag_unavailable()
        result = self._verify_claims(result, request, agent)
        self._count_unread(result, agent)
        self.state.record_step(name, task, result)
        self._record_usage(agent)
        useful = router.is_useful_result(result) and not self._agent_failed(agent)
        result = self._record_turn(request, [name], useful, result)
        self.last_raw_result = result
        # Solo para mostrar (perfil breve, ramas): no va a la memoria ni al modelo; nada en un fallo.
        return response_profile.with_bounded_note(self._with_branch_note(result), self.last_profile) if useful else result

    def _agent_failed(self, agent) -> bool:
        """Corrida interrumpida (parcial) o respuesta vacía: el turno no es útil y la corrida no es ok."""
        usage = getattr(agent, "last_usage", None) or {}
        failed = bool(usage.get("interrupted") or usage.get("empty_response"))
        if failed:
            self.last_run_ok = False
            self.last_exit_code = 1
        return failed

    def run(
        self,
        task: str,
        use_llm_planner: bool = True,
        resume: bool = True,
        forced_agent: str = None,
        forced_profile: str | None = None,
    ) -> str:
        self.last_run_ok = True
        self.last_mode = minga.MODE_FREE if (self.mode == minga.MODE_FREE and not forced_agent) else minga.MODE_GUIDED
        # Solo con forced_agent (evals reporte): perfil de respuesta fijado por el llamador. Va en el
        # bloque user, nunca en el system: prompt_hash intacto.
        self.forced_profile = forced_profile if forced_profile in response_profile.PROFILES else None
        self.last_usage = {"per_agent": [], "totals": {}}
        self.last_run_id = uuid.uuid4().hex
        self._rotate_agent_log_once()
        self.trace = trace_log.open_run(config, self.last_run_id, announce=self._announce)
        self.last_router = None
        self.last_reason = None
        self.last_confidence = None
        self.last_decision = None
        self.last_exit_code = None
        self.last_plan = []
        self.fix_loop_iters = 0
        self.last_raw_result = ""
        self.last_profile = response_profile.PROFILE_FULL
        self.last_ends_with_offer = False
        self.last_closings_removed = 0
        self.last_citations_total = 0
        self.last_citations_missing = 0
        self.last_citations_ok = 0
        self.last_citations_symbol_far = 0
        self.last_citations_symbol_absent = 0
        self.last_citation_items = []
        self.last_response_lines = 0
        self.last_claims = self._empty_claims()
        self.last_investigation_line = None
        self.last_budget_gate = None
        started = perf_counter()
        try:
            return self._run(task, use_llm_planner, resume, forced_agent)
        except budget.BudgetGate as gate:
            self.last_run_ok = False
            self.last_exit_code = budget.EXIT_CODE
            self.last_budget_gate = gate.kind
            raise
        except BaseException:
            self.last_run_ok = False
            raise
        finally:
            self.last_run_record = self._close_run_record(started)
            if self.trace is not None:
                totals = self.last_usage.get("totals") or {}
                self.trace.event(
                    "end",
                    ok=self.last_run_ok,
                    response_lines=self.last_response_lines,
                    interrupted=int(totals.get("interrupted") or 0),
                    empty_response=int(totals.get("empty_response") or 0),
                    duration_ms=int((perf_counter() - started) * 1000),
                )

    _agent_log_rotated = False

    def _rotate_agent_log_once(self) -> None:
        """Rotación de output/logs/agent_runs.jsonl y de output/metrics/runs una vez por proceso, con
        aviso. Nunca toca output/metrics/baseline_v3.json."""
        if Orchestrator._agent_log_rotated:
            return
        Orchestrator._agent_log_rotated = True
        try:
            removed = retention.rotate_agent_runs(config)
        except Exception:  # noqa: BLE001 — la retención nunca bloquea una corrida
            removed = 0
        if removed:
            self._announce(retention.rotation_notice(removed, config))
        try:
            fb_files, fb_lines = retention.rotate_feedback(config)
        except Exception:  # noqa: BLE001
            fb_files = fb_lines = 0
        if fb_files:
            self._announce(retention.feedback_rotation_notice(fb_files, fb_lines, config))
        try:
            files, lines = metrics.rotate_runs(config)
        except Exception:  # noqa: BLE001
            return
        if files:
            self._announce(metrics.rotation_notice(files, lines, config))

    def _announce(self, line: str) -> None:
        if self.quiet or os.getenv(QUIET_ENV):
            return
        self._stderr.print(render.dim_line(line))

    def _close_run_record(self, started: float) -> dict:
        """Registro de la corrida: números y nombres, nunca la tarea ni el resultado.

        Best-effort: si falla devuelve {} y el run ya terminó igual.
        """
        free = getattr(self, "last_mode", minga.MODE_GUIDED) == minga.MODE_FREE
        try:
            record = metrics.build_run_record(
                run_id=self.last_run_id,
                source=minga.FREE_SOURCE if free else (os.getenv(SOURCE_ENV) or self.source),
                project=getattr(config, "ACTIVE_PROJECT", None),
                cwd=metrics.safe_cwd(os.getcwd()),
                router=self.last_router,
                plan=self.last_plan,
                fix_loop_iters=self.fix_loop_iters,
                ok=self.last_run_ok,
                duration_s=perf_counter() - started,
                usage=self.last_usage,
                reason=self.last_reason,
                confidence=self.last_confidence,
                planner_error=getattr(self.last_decision, "planner_error", None),
                reasoning=security.redact(getattr(self.last_decision, "reasoning", None) or "")[0] or None,
                planner_retries=getattr(self.last_decision, "retries", 0),
                ends_with_offer=self.last_ends_with_offer,
                closings_removed=self.last_closings_removed,
                citations_total=self.last_citations_total,
                citations_missing=self.last_citations_missing,
                citations_ok=self.last_citations_ok,
                citations_symbol_far=self.last_citations_symbol_far,
                citations_symbol_absent=self.last_citations_symbol_absent,
                prompt_hash=self._prompt_hash(),
                response_lines=self.last_response_lines,
                claims=self.last_claims,
                detalle_views=self.pending_detalle_views,
                branches_off_base=len(self.branches.off_base()) if self.branches is not None else 0,
                budget_gate=self.last_budget_gate,
                estimate_shown=self.last_estimate is not None,
                profile=self.last_profile,
                minga_hash=self._minga_hash() if free else None,
            )
            self.pending_detalle_views = 0
        except Exception:  # noqa: BLE001
            return {}
        metrics.write_run_record(record)
        (self.free_budget if free else self.budget).after_run(record.get("cost_usd"), had_agent=bool(self.last_plan))
        return record

    def _apply_decision(self, decision: router.RouteDecision) -> None:
        """Guarda la decisión del router y la anuncia en una línea (stderr)."""
        self.last_decision = decision
        self.last_router = decision.router
        self.last_reason = decision.reason
        self.last_confidence = decision.confidence
        # Tokens del planner LLM: parte del costo de la corrida (y del gasto de la sesión).
        if decision.usage:
            self._add_usage({"agent": "planner", **decision.usage})
        estimate = self._estimate(decision)
        if self.trace is not None:
            self.trace.event(
                "route",
                router=decision.router,
                reason=decision.reason,
                confidence=decision.confidence,
                agents=list(decision.agents),
                evaluated=list(decision.evaluated),
                notices=list(decision.notices),
                planner_error=(decision.planner_error or {}).get("kind") if decision.planner_error else None,
                planner_retries=decision.retries,
            )
        if self.quiet or os.getenv(QUIET_ENV):
            return
        line = router.describe(decision)
        if estimate:
            line += f" · {estimate}"
        self._stderr.print(line, markup=False, highlight=False, soft_wrap=True, style="dim")

    def _run(
        self,
        task: str,
        use_llm_planner: bool,
        resume: bool,
        forced_agent: str | None,
    ) -> str:
        # Modo libre (0.4.0): sin router ni planner; el mensaje va directo a Minga.
        if self.last_mode == minga.MODE_FREE:
            return self._run_free(task)
        # El historial que antepone main.py no se enruta: solo el pedido actual.
        context, request = router.split_request(task)
        repos = getattr(config, "REPOS", {})
        self.refresh_branches()

        # Un run interrumpido de la MISMA tarea se reanuda tal cual, sin re-enrutar.
        saved = self._load_state() if (resume and not forced_agent) else None
        resuming = bool(saved and saved.get("task") == task)

        # "¿En qué quedamos?" al abrir la sesión: contexto vivo del proyecto, sin modelo
        # (costo 0). Con turnos previos responde la capa de estado de la sesión (router).
        if not forced_agent and not resuming and not self.memory.turns and wants_live_context(request):
            live = self.live_context()
            stale_days = int(getattr(config, "LIVE_CONTEXT_STALE_DAYS", 7))
            reply = (
                live.reply(stale_days)
                if live
                else "No hay proyecto activo o el contexto vivo está apagado."
            )
            self._apply_decision(
                router.RouteDecision("live_context", "contexto vivo del proyecto", reply=reply, confidence="alta")
            )
            self._record_turn(request, [], useful=False)
            return reply

        # Capas 1 y 4 (costo 0, sin sesión AWS): saludo, estado, meta, ambigüedad.
        decision = None
        if not forced_agent and not resuming:
            decision = router.local_decision(request, self.session_turns, AGENT_NAMES, repos)
            if decision is not None and decision.reply is not None:
                self._apply_decision(decision)
                self._record_turn(request, [], useful=False)
                return decision.reply

        # Freno de gasto: tope de sesión y ráfaga, antes del planner y de cualquier agente (las
        # capas de $0 ya respondieron arriba). Levanta BudgetGate; quien llama decide.
        if self._budget_active() and (
            forced_agent or resuming or decision is None or decision.agents
        ):
            self.budget.before_agent()

        # Antes de una tarea: sesión AWS utilizable (solo Bedrock). Login solo si
        # el token venció; sin TTY o sin red devuelve el mensaje, sin esperar.
        if getattr(config, "USE_BEDROCK", False):
            ok, msg = config.get_aws_session().ensure_sso_login()
            if not ok:
                self.last_run_ok = False
                return msg

        # Agente forzado: un solo paso, sin planner ni checkpoint/resume.
        if forced_agent:
            return self._run_forced(task, request, forced_agent)

        # Reanudar un run interrumpido de la MISMA tarea, o arrancar fresco.
        if resuming:
            plan = saved["plan"]
            results: list[str] = list(saved.get("results", []))
            self.state.restore(saved.get("state_history", []))
            done = int(saved.get("completed", 0))
            fix_loop_ran = bool(saved.get("fix_loop_ran", False))
            self._apply_decision(
                router.RouteDecision("resume", "run reanudado", [s["agent"] for s in plan])
            )
            console.print(f"[dim]Reanudando run: {done}/{len(plan)} pasos ya completados.[/dim]")
        else:
            self.state.reset()
            confirmed = False
            if decision is None and self._confirmed and self._confirmed[0] == task:
                # El dev ya aceptó el estimado de esta misma tarea: sin segunda llamada al planner.
                decision = dataclasses.replace(self._confirmed[1], usage=None)
                self._confirmed, confirmed = None, True
            if decision is None:  # capas 2 y 3: planner + reglas duras
                decision = router.plan_decision(
                    request,
                    context or self.memory.planner_context(),
                    use_llm_planner,
                    self.session_turns,
                    repos,
                )
            self._apply_decision(decision)
            if decision.reply is not None:  # planner sin plan: pide precisar
                self._record_turn(request, [], useful=False)
                return decision.reply
            if self._budget_active() and not confirmed and decision.agents:
                try:
                    self.budget.check_estimate(self.last_estimate, self.last_estimate_n)
                except budget.BudgetGate:
                    self._confirmed = (task, decision)
                    raise
            if self.read_only and any(a not in router.READONLY_AGENTS for a in decision.agents):
                self.last_run_ok = False
                self.last_exit_code = 2
                self._record_turn(request, [], useful=False)
                return router.read_only_message(decision.agents)
            # Solo el plan del LLM trae tareas propias; keyword/herencia/directo reciben la
            # tarea completa (con historial) más el sufijo del router, si lo hay.
            if decision.router == "llm":
                plan = decision.steps
            else:
                suffix = f"\n\n{decision.task_suffix}" if decision.task_suffix else ""
                plan = [{"agent": a, "task": f"{task}{suffix}"} for a in decision.agents]
            results = []
            done = 0
            fix_loop_ran = False
        self.last_plan = [step["agent"] for step in plan]

        if len(plan) == 1:
            # Plan de un paso: una línea atenuada en vez del panel + banner del agente.
            console.print(
                render.dim_line(f"{plan[0]['agent']} · {router.split_request(plan[0]['task'])[1][:80]}")
            )
        else:
            console.print(
                Panel(
                    "\n".join(
                        # Solo el pedido, sin el prefijo de historial que antepone main.py.
                        f"{i}. [cyan]{s['agent']}[/cyan] — {router.split_request(s['task'])[1][:80]}"
                        for i, s in enumerate(plan, 1)
                    ),
                    title="Plan de ejecución",
                    border_style="green",
                )
            )

        for i in range(done, len(plan)):
            step = plan[i]
            # Si el fix-loop ya corrió, el pr_review interno ya revisó el
            # cambio — un step de pr_review inmediatamente después duplicaría
            # la revisión (y el costo).
            if fix_loop_ran and step["agent"] == "pr_review_agent":
                console.print(
                    "[dim]pr_review_agent del plan omitido: "
                    "el fix-loop ya incluyó la revisión.[/dim]"
                )
                fix_loop_ran = False
                self._save_state(task, plan, results, i + 1, fix_loop_ran)
                continue
            fix_loop_ran = False

            # Nivel 5+: fix-loop solo con decisión de confianza alta y verbo de
            # escritura explícito; si no, development corre una vez, sin revisión.
            fix_loop_ok = (
                step["agent"] == "development_agent"
                and getattr(config, "EVALUATOR_ENABLED", False)
                and self.last_confidence == "alta"
                and router.has_write_verb(request)
            )
            if fix_loop_ok:
                # development → revisión → fix, max 3 iteraciones.
                # El registro de steps lo hace _fix_loop internamente.
                result = self._fix_loop(step["task"])
                fix_loop_ran = True
            else:
                agent = self._get_agent(step["agent"])
                # Inyecta el resultado completo de los pasos previos (tope CONTEXT_NEXT_MAX_CHARS).
                prev = self.state.context_for_next(getattr(config, "CONTEXT_NEXT_MAX_CHARS", None))
                if self.state.last_truncated_steps and not self.quiet:
                    cut = ", ".join(str(i) for i in self.state.last_truncated_steps)
                    console.print(render.dim_line(f"contexto del paso {cut} recortado a CONTEXT_NEXT_MAX_CHARS"))
                task_with_ctx = f"{prev}\n\n---\n\nTarea: {step['task']}" if prev else step["task"]

                agent.conversation = self.memory.as_messages()
                agent.show_banner = len(plan) > 1
                # 0.10.0: bloques de sesión (sin el anzuelo, con "Última sesión" y títulos recientes); con bridge o
                # evals son los de siempre, igual que en `_run_forced`.
                agent.live_context_block = self._session_live_block(minga.MODE_GUIDED)
                agent.reported_block = self._reported_block()
                agent.decisions_block = self._decisions_block(request, recent=self._personal_session())
                agent.voice = self.voice
                agent.persona_block = persona.user_block(getattr(config, "PERSONA", None))
                agent.trace = self.trace
                # Perfil por tipo de pedido: info_direct → breve; planner con plan de solo
                # architecture → exploratorio; lo demás completo. "en detalle"/"completo"
                # en el pedido, --completo y --debug fuerzan el completo.
                # Un paso con `profile` fijado por las reglas duras (reporte vía architecture) manda.
                self.last_profile = step.get("profile") or response_profile.profile_for(
                    self.last_router,
                    step["agent"],
                    force_full=self.force_full or response_profile.wants_full(request),
                    plan_agents=[s["agent"] for s in plan],
                    last_of_plan=i == len(plan) - 1,
                )
                agent.response_profile = self.last_profile
                result = agent.run(task_with_ctx)
                self._warn_rag_unavailable()
                result = self._verify_claims(result, request, agent)
                self._count_contradictions(result)
                self._count_unread(result, agent)
                self.state.record_step(step["agent"], step["task"], result)
                self._record_usage(agent)
                if self._agent_failed(agent):
                    # Parcial o vacío: no se encadenan más pasos (gastarían sobre una base rota).
                    results.append(f"### [{step['agent']}]\n{result}" if len(plan) > 1 else result)
                    self._save_state(task, plan, results, i + 1, fix_loop_ran)
                    break
            # La cabecera `### [agente]` solo aporta con 2+ agentes; la memoria la quita igual.
            results.append(f"### [{step['agent']}]\n{result}" if len(plan) > 1 else result)
            self._save_state(task, plan, results, i + 1, fix_loop_ran)

        self._clear_state()
        final = "\n\n".join(results)
        # Se guarda la salida consolidada SIN cabeceras (las quita la memoria); se muestra con ellas.
        failed = not self.last_run_ok
        final = self._record_turn(request, list(self.last_plan), router.is_useful_result(result) and not failed, final)
        # Plan de 2+ pasos con TTY: solo se muestra el último paso; lo demás queda en /detalle.
        if len(plan) > 1 and self.hide_investigation:
            final = self._hide_steps(final, plan, request)
        self.last_raw_result = final
        # Las notas "Búsqueda sobre:" y "respuesta acotada" son solo para mostrar: no van a la memoria ni al modelo.
        final = response_profile.with_bounded_note(self._with_branch_note(final), self.last_profile)

        if getattr(config, "META_AGENT_ENABLED", False) and len(self.state.steps) >= 5:
            console.print(
                "[dim]Meta-agente disponible: escribe 'evalúa esta sesión' "
                "para obtener análisis de performance.[/dim]"
            )

        return final

    def _fix_loop(self, original_task: str, max_iterations: int = 3) -> str:
        """
        Loop de corrección: development → pr_review → fix si hay bloqueantes.
        Máximo max_iterations intentos antes de reportar convergence_failure.
        """
        # Paridad con run(): el primer intento recibe el contexto de los
        # steps previos del plan (p.ej. análisis del architecture_agent).
        prev = self.state.context_for_next()
        if prev:
            original_task = f"{prev}\n\n---\n\nTarea: {original_task}"

        iteration = 0
        pending_findings = []
        consecutive_fixes = 0
        max_usd = float(getattr(config, "FIX_LOOP_MAX_USD", 0) or 0)
        # Los intentos previos de este mismo fix-loop viajan como historial intra-corrida.
        base_history = self.memory.as_messages()
        intra_history: list[dict] = []

        while iteration < max_iterations:
            iteration += 1
            self.fix_loop_iters = iteration

            # 1. Development agent implementa
            dev_task = original_task
            if pending_findings:
                dev_task += "\n\nHallazgos a corregir de la iteración anterior:\n"
                dev_task += "\n".join(f"- {f}" for f in pending_findings)

            approval_gate.reset_request_count()
            dev_agent = self._get_agent("development_agent")
            dev_agent.conversation = base_history + intra_history
            dev_result = dev_agent.run(dev_task)
            intra_history += [
                {"role": "user", "content": dev_task},
                {"role": "assistant", "content": dev_result},
            ]
            self.state.record_step("development_agent", dev_task, dev_result)
            self._record_usage(dev_agent)

            # Sin diff propuesto no hay cambio que revisar: la revisión costaría
            # cuatro llamadas sobre texto.
            if approval_gate.request_count() == 0:
                return dev_result
            if max_usd and metrics.run_cost_usd(self.last_usage) > max_usd:
                return (
                    f"⚠️ Fix-loop detenido: la corrida supera FIX_LOOP_MAX_USD "
                    f"(${max_usd:.2f}). Revisa manualmente.\n\n{dev_result}"
                )

            # 2. Revisión del candidato: 4R structured (Nivel 5+) sobre el dev_result,
            #    con fallback a pr_review_agent + _review_decision.
            from minka.core.agents.base_agent import build_llm_client
            from minka.core.orchestrator.four_r_review import run_four_r_review

            four_r = run_four_r_review(dev_result, build_llm_client())
            if four_r is not None:
                # La decisión de routing es interna: al dev solo el conteo (detalle con --debug).
                if getattr(config, "DEBUG", False):
                    console.print(
                        Panel(
                            four_r.summary,
                            title="[magenta]Revisión 4R[/magenta]",
                            border_style="magenta",
                        )
                    )
                else:
                    console.print(
                        f"[dim]Revisión 4R: {len(four_r.blockers)} hallazgo(s) bloqueante(s).[/dim]"
                    )
                self.state.record_step("four_r_review", "Revisión 4R del candidato", four_r.summary)
                routing = four_r.routing_decision
                review_result = four_r.summary
                pending = four_r.blockers
            else:
                review_task = f"Revisa el último cambio aplicado. Contexto: {original_task}"
                review_agent = self._get_agent("pr_review_agent")
                review_agent.conversation = base_history
                review_result = review_agent.run(review_task)
                self.state.record_step("pr_review_agent", review_task, review_result)
                self._record_usage(review_agent)
                decision = self._review_decision(review_result)
                routing = decision.routing_decision
                pending = decision.blockers

            if routing == "aprobar":
                return f"✅ Completado en {iteration} iteración(es).\n\n{dev_result}"

            if routing == "escalar":
                return (
                    f"⚠️ Revisión escala este cambio — requiere revisión humana.\n\n"
                    f"Hallazgos:\n{review_result}"
                )

            # routing == "corregir" → usa los hallazgos y reintenta
            pending_findings = pending or ["Revisar hallazgos de la revisión"]
            consecutive_fixes += 1
            if consecutive_fixes >= 2:
                return (
                    "⚠️ Dos revisiones seguidas pidieron correcciones — requiere revisión humana.\n\n"
                    "Hallazgos pendientes:\n" + "\n".join(f"- {f}" for f in pending_findings)
                )

            if iteration < max_iterations:
                console.print(
                    f"[yellow]Iteración {iteration}/{max_iterations} — "
                    f"{len(pending_findings)} hallazgos a corregir[/yellow]"
                )

        # Convergence failure
        return (
            f"❌ No convergió en {max_iterations} iteraciones.\n"
            f"Últimos hallazgos pendientes:\n"
            + "\n".join(f"- {f}" for f in pending_findings)
            + "\n\nRevisa manualmente y aplica los cambios necesarios."
        )

    def _review_decision(self, review_result: str) -> ReviewDecision:
        """Decisión de routing del pr_review vía salida estructurada; si falla,
        cae al heurístico por strings (comportamiento previo)."""
        try:
            from minka.core.agents.base_agent import build_llm_client, resolve_model_id
            from minka.core.structured import call_structured

            client = build_llm_client()
            model = resolve_model_id(
                config.MODELS.get(
                    "pr_review_agent", getattr(config, "DEFAULT_MODEL", config.ANTHROPIC_MODEL)
                )
            )
            decision = call_structured(
                client,
                model,
                system=(
                    "Extrae la decisión de routing de una revisión de PR. "
                    "aprobar = sin bloqueantes; corregir = hay hallazgos bloqueantes "
                    "a arreglar; escalar = requiere revisión humana."
                ),
                messages=[
                    {"role": "user", "content": f"Revisión del pr_review_agent:\n\n{review_result}"}
                ],
                schema_model=ReviewDecision,
                tool_name="submit_review_decision",
                tool_description="Decisión de routing y hallazgos bloqueantes de la revisión.",
            )
            if decision is not None:
                return decision
        except Exception:  # noqa: BLE001 — cae al heurístico
            pass
        # Fallback: heurístico por strings (comportamiento previo).
        return ReviewDecision(
            routing_decision=self._extract_routing_decision(review_result),
            blockers=self._extract_blockers(review_result),
        )

    def _extract_routing_decision(self, review_result: str) -> str:
        """Fallback heurístico: extrae routing_decision del texto del pr_review
        cuando la extracción estructurada (_review_decision) no está disponible."""
        result_lower = review_result.lower()
        if "routing_decision: aprobar" in result_lower:
            return "aprobar"
        if "routing_decision: escalar" in result_lower:
            return "escalar"
        if "routing_decision: corregir" in result_lower:
            return "corregir"
        # Default: si hay BLOQUEANTE → corregir, si no → aprobar
        if "bloqueante" in result_lower:
            return "corregir"
        return "aprobar"

    def _extract_blockers(self, review_result: str) -> list[str]:
        """Fallback heurístico: extrae hallazgos BLOQUEANTES del texto del
        pr_review cuando la extracción estructurada no está disponible."""
        blockers = []
        lines = review_result.split("\n")
        for i, line in enumerate(lines):
            if "BLOQUEANTE" in line.upper():
                # Incluye la línea del bloqueante y la siguiente si existe
                blockers.append(line.strip())
                if i + 1 < len(lines) and lines[i + 1].strip():
                    blockers.append(lines[i + 1].strip())
        return blockers or ["Revisar hallazgos del pr_review_agent"]
