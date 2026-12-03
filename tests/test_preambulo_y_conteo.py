"""0.2.27: el texto final descarta el preámbulo corto del modelo (solo ese caso) y el verificador
cuenta nombres distintos sin respaldo, no menciones. Datos sintéticos, sin red."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from minka.config_loader import config
from minka.core.agents import base_agent
from minka.core.agents.base_agent import BaseAgent
from minka.core.memory.session_memory import SessionMemory
from minka.core.orchestrator import claim_check as cc
from minka.core.tools.analysis.citations import RepoIndex

PREAMBULO = "Tengo evidencia suficiente."
RESPUESTA = (
    "Conclusión: el token se resuelve en `ResolveToken()` (pos/token.go:2) y se cachea 30 segundos.\n\n"
    "Hallazgos clave\n- El gateway arma el request en `Build()`.\n- No hay reintentos."
)


def _resp(*texts: str, stop_reason: str = "end_turn"):
    content = [SimpleNamespace(type="text", text=t) for t in texts]
    return SimpleNamespace(stop_reason=stop_reason, content=content, model="m",
                           usage=SimpleNamespace(input_tokens=1, output_tokens=1, cache_creation_input_tokens=0,
                                                 cache_read_input_tokens=0, cache_creation=None))


def _extract(*texts: str) -> str:
    return BaseAgent._extract_text(SimpleNamespace(), _resp(*texts))


# ---------------------------------------------------------------------------
# B. _extract_text
# ---------------------------------------------------------------------------


def test_preambulo_corto_mas_respuesta_devuelve_solo_la_respuesta():
    assert _extract(PREAMBULO, RESPUESTA) == RESPUESTA
    assert _extract("Claro:", "Voy a revisarlo.", RESPUESTA) == RESPUESTA  # varios bloques cortos previos


def test_dos_bloques_largos_se_unen_como_antes():
    largo_a = "Primera parte de la respuesta con detalle. " * 6
    largo_b = "Segunda parte con más detalle. " * 6
    assert _extract(largo_a, largo_b) == " ".join([largo_a, largo_b]).strip()


def test_bloque_unico_sin_cambio():
    assert _extract(RESPUESTA) == RESPUESTA
    assert _extract("  corto  ") == "corto"
    assert _extract() == ""


def test_preambulo_con_cita_o_cabecera_no_se_descarta():
    con_cita = "Lo vi en pos/token.go:2."
    assert _extract(con_cita, RESPUESTA) == f"{con_cita} {RESPUESTA}"
    con_cabecera = "## Resumen"
    assert _extract(con_cabecera, RESPUESTA) == f"{con_cabecera} {RESPUESTA}"


def test_preambulo_sin_la_proporcion_minima_se_une():
    corto = "Respuesta breve: sí, existe."  # el último no triplica al preámbulo
    assert _extract(PREAMBULO, corto) == f"{PREAMBULO} {corto}"
    largo = "x" * base_agent.PREAMBLE_MAX_CHARS  # preámbulo en el tope: se une
    assert _extract(largo, "y" * (3 * base_agent.PREAMBLE_MAX_CHARS)).startswith(largo)


def test_bloques_vacios_no_cuentan_como_preambulo():
    assert _extract("", RESPUESTA) == RESPUESTA
    assert _extract(PREAMBULO, "") == PREAMBULO


class _Agent(BaseAgent):
    def get_system_prompt(self) -> str:
        return "SYSTEM"


@contextmanager
def _noop_ctx():
    yield SimpleNamespace(update=lambda **k: None)


def _make(monkeypatch, response):
    a = _Agent.__new__(_Agent)
    a.name, a.config = "architecture_agent", config
    a.client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: response), create=lambda **kw: response)
    a.memory = SessionMemory(agent_name=a.name)
    a.vector_memory = SimpleNamespace(search=lambda *x, **k: [], add=lambda *x, **k: None)
    a.tools = []
    a.knowledge = SimpleNamespace(get_relevant_context=lambda: "KB")
    a.iteration_count, a.max_iterations = 0, 3
    a.last_usage = a._empty_usage()
    a.live_context_block, a.decisions_block, a.voice, a.response_profile = "", "", None, None
    monkeypatch.setattr(config, "PROMPT_CACHE_ENABLED", False, raising=False)
    monkeypatch.setattr(config, "QUIET", True, raising=False)
    monkeypatch.setattr(base_agent, "trace", lambda *x, **k: _noop_ctx())
    monkeypatch.setattr(base_agent.progress, "track", lambda name: _noop_ctx())
    monkeypatch.setattr(base_agent.console, "print", lambda *x, **k: None)
    monkeypatch.setattr(a, "_log", lambda *x, **k: None)
    return a


def test_run_entrega_y_memoriza_solo_la_respuesta(monkeypatch):
    a = _make(monkeypatch, _resp(PREAMBULO, RESPUESTA))
    assert a.run("¿dónde se resuelve el token?") == RESPUESTA
    assert a.last_usage.get("empty_response", 0) == 0


def test_interrupcion_conserva_los_textos_parciales(monkeypatch):
    a = _make(monkeypatch, _resp(PREAMBULO, RESPUESTA))
    a.iteration_count = 2
    messages = [
        {"role": "assistant", "content": [SimpleNamespace(type="text", text=PREAMBULO)]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]},
        {"role": "assistant", "content": [SimpleNamespace(type="text", text="Vuelta dos.")]},
    ]
    out = a._interrupted("tarea", messages, TimeoutError("t"))
    assert out.startswith(f"{PREAMBULO}\n\nVuelta dos.") and base_agent.INTERRUPTED_PREFIX in out


# ---------------------------------------------------------------------------
# A. conteo por nombre
# ---------------------------------------------------------------------------


def test_dos_nombres_repetidos_en_dos_lineas_cuentan_2():
    text = ("No existen `CancelResponse` ni `PurchaseReverseResponse`.\n"
            "Buscar `CancelResponse` y `PurchaseReverseResponse()` no da resultados.")
    r = cc.verify(text, RepoIndex({}), previous=[], docs="")
    assert r.identifiers_checked == 4  # las menciones siguen contándose como comprobadas
    assert r.identifiers_unsupported == 2 and r.unsupported == 2
    assert r.unsupported_identifiers == ["CancelResponse", "PurchaseReverseResponse"]
    assert r.text.count(cc.MARK_UNSUPPORTED) == 2  # la marca por línea no cambia
    assert len(r.unsupported_tokens) == 4  # la lista de menciones para mostrar tampoco


def test_nombres_distintos_siguen_sumando_uno_cada_uno():
    r = cc.verify("Ver `Alfa_x()`, `Beta_y` y `Alfa_x`.", RepoIndex({}), previous=[], docs="")
    assert (r.identifiers_checked, r.identifiers_unsupported) == (3, 2)


def test_orchestrator_suma_el_conteo_por_nombre(monkeypatch):
    from minka.core.orchestrator.orchestrator import Orchestrator

    monkeypatch.setattr(config, "VERIFY_CLAIMS_ENABLED", True, raising=False)
    o = Orchestrator.__new__(Orchestrator)
    o.state = SimpleNamespace(steps=[])
    o.consistency, o.last_run_id = cc.ConsistencyMemory(), "run-test"
    o.last_claims = Orchestrator._empty_claims()
    o._citation_index = lambda: RepoIndex({})
    o._knowledge_text = lambda: ""
    o._decisions = lambda: []
    o._risk_ids = lambda: frozenset()
    o._context_dates = lambda: {}
    agent = SimpleNamespace(last_usage={})
    out = o._verify_claims("`Fantasma_z` aquí.\n`Fantasma_z` otra vez.", "pregunta", agent)
    assert out.count(cc.MARK_UNSUPPORTED) == 2  # cada línea sigue marcada
    assert o.last_claims["unsupported"] == 1  # un nombre, no dos menciones
