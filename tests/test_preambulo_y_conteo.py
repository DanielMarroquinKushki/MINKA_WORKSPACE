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
# B. _extract_text: preámbulo con "---", preámbulo por frase de cierre, y respuestas legítimas intactas
# ---------------------------------------------------------------------------

PREAMBULO_LARGO = (
    "Claro: voy a revisar cómo se resuelve el token en el gateway, qué capas intervienen y dónde se cachea. "
    "Revisé el servicio, el proveedor de token, el cliente HTTP y las pruebas asociadas para confirmar el flujo "
    "de punta a punta y descartar reintentos ocultos. Tengo suficiente evidencia para confirmar el comportamiento."
)
RESPUESTA_LARGA = RESPUESTA + "\n\nRiesgos\n- Ninguno observado en esta corrida."


def test_preambulo_de_300_caracteres_con_guiones_en_el_mismo_bloque():
    assert 250 <= len(PREAMBULO_LARGO) <= 350
    assert _extract(f"{PREAMBULO_LARGO}\n---\n{RESPUESTA}") == RESPUESTA
    assert _extract(f"{PREAMBULO_LARGO}\n\n---\n\n{RESPUESTA}") == RESPUESTA  # con líneas en blanco
    assert _extract(f"{PREAMBULO}\n-----\n{RESPUESTA}") == RESPUESTA  # más de tres guiones


def test_preambulo_por_frase_de_cierre_sin_guiones():
    assert _extract(f"{PREAMBULO_LARGO}\n\n{RESPUESTA}") == RESPUESTA
    assert _extract(f"{PREAMBULO}\n\n{RESPUESTA}") == RESPUESTA
    for frase in ("Tengo lo necesario.", "Con esto tengo lo necesario para responder:", "Tengo todo lo necesario",
                  "tengo evidencia suficiente para confirmar el flujo…"):
        assert _extract(f"Revisé el gateway y el proveedor. {frase}\n\n{RESPUESTA}") == RESPUESTA, frase


def test_preambulo_en_bloque_previo_no_proporcional():
    assert _extract(PREAMBULO_LARGO, RESPUESTA) == RESPUESTA  # bloque previo más largo que la respuesta
    assert _extract(f"{PREAMBULO_LARGO}\n---", RESPUESTA) == RESPUESTA  # los guiones cierran el bloque previo
    assert _extract(PREAMBULO, RESPUESTA_LARGA) == RESPUESTA_LARGA


def test_respuesta_legitima_con_guiones_mas_adelante_no_se_recorta():
    cuerpo = "Hallazgos clave\n" + "\n".join(f"- Hallazgo {i} con detalle suficiente para la lectura." for i in range(12))
    texto = f"Conclusión: el token se resuelve en el proveedor.\n\n{cuerpo}\n\n---\n\nRiesgos\n- Ninguno."
    assert len(texto.split("\n---\n")[0]) >= base_agent.PREAMBLE_MAX_CHARS
    assert _extract(texto) == texto
    con_cabecera = "## Conclusión\nEl token se resuelve en el proveedor.\n\n---\n\n## Riesgos\n- Ninguno."
    assert _extract(con_cabecera) == con_cabecera
    numerada = "1) Resolver el token.\n2) Cachearlo.\n---\nNotas finales."
    assert _extract(numerada) == numerada


def test_respuesta_legitima_con_tengo_evidencia_en_medio_del_parrafo_no_se_recorta():
    texto = ("Tengo evidencia suficiente de que el token se cachea. El TTL, sin embargo, no está en el código "
             "que leí.\n\nHallazgos clave\n- El TTL llega por configuración.")
    assert _extract(texto) == texto  # la frase va en medio del párrafo, no lo cierra
    en_medio = f"Revisé el gateway (tengo evidencia suficiente) y el proveedor del token.\n\n{RESPUESTA}"
    assert _extract(en_medio) == en_medio
    con_cita = f"Tengo evidencia suficiente para afirmar que se resuelve en pos/token.go:2.\n\n{RESPUESTA}"
    assert _extract(con_cita) == con_cita  # el párrafo trae una cita: es contenido, no preámbulo


def test_sin_segundo_parrafo_o_demasiado_largo_se_conserva():
    assert _extract(PREAMBULO) == PREAMBULO  # solo el preámbulo: no hay nada después
    assert _extract(f"{PREAMBULO_LARGO}\n\n   ") == PREAMBULO_LARGO
    muy_largo = ("Revisé muchas cosas con detalle. " * 20) + "Tengo evidencia suficiente."
    assert len(muy_largo) >= base_agent.PREAMBLE_MAX_CHARS
    texto = f"{muy_largo}\n\n{RESPUESTA}"
    assert _extract(texto) == texto
    assert _extract(f"{muy_largo}\n---\n{RESPUESTA}") == f"{muy_largo}\n---\n{RESPUESTA}"


def test_bloque_unico_y_bloques_largos_sin_cambio():
    assert _extract(RESPUESTA) == RESPUESTA
    assert _extract("  corto  ") == "corto"
    assert _extract() == ""
    largo_a = "Primera parte de la respuesta con detalle. " * 6
    largo_b = "Segunda parte con más detalle. " * 6
    assert _extract(largo_a, largo_b) == " ".join([largo_a, largo_b]).strip()
    assert _extract("", RESPUESTA) == RESPUESTA
    assert _extract(PREAMBULO, "") == PREAMBULO


def test_recorte_que_falla_cae_al_texto_unido(monkeypatch):
    def boom(_texts):
        raise ValueError("x")

    monkeypatch.setattr(base_agent, "_final_text", boom)
    assert _extract(PREAMBULO, RESPUESTA) == f"{PREAMBULO} {RESPUESTA}"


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
    a = _make(monkeypatch, _resp(f"{PREAMBULO_LARGO}\n---\n{RESPUESTA}"))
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
