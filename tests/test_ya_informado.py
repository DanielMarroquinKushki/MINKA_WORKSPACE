"""0.2.33 — bloque "Ya informado en esta sesión" (response_profile.reported_block) en el mensaje user del agente y nota
de no repetir en los bloques exploratorio/decisión. Modelo simulado ($0.00), datos sintéticos (serial y llave falsos)."""

from __future__ import annotations

import copy
from contextlib import contextmanager
from types import SimpleNamespace

from minka.config_loader import config
from minka.core import baseline
from minka.core.agents import base_agent
from minka.core.agents.base_agent import BaseAgent
from minka.core.memory.conversation_memory import ConversationMemory, Turn
from minka.core.memory.session_memory import SessionMemory
from minka.core.orchestrator import response_profile as rp

AWS_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
RESULT_1 = (
    "## Conclusión\nEl token se resuelve en el proveedor y se cachea 30 segundos.\n\n"
    "## Hallazgos clave\n- `ResolveToken()` arma el request en pos/gateway/token.go:42 con `TTL_SECONDS` = 30.\n"
    "- El reintento ante 408 vive en gateway/sender.go:118 y repite 3 veces.\n"
    "- La llave de prueba " + AWS_KEY + " aparece en un comentario del cliente HTTP.\n\n"
    "## Riesgos\n- 🔴 El timeout del gateway (5 s) es menor que el de la lambda (6 s), ver serverless.yml:479.\n"
    "- 🟡 El log de **Slack** incluye el PAN completo en la notificación de error.\n\n"
    "## Qué falta decidir\n- Confirmar con QA la compra de 300.\n"
)
RESULT_2 = "2) **Hallazgos clave**\n1. El dispatcher separa anulación y reverso.\n2. ok\n3) **Riesgos**\n- Ninguno observado en esta corrida.\n"


def _turn(result: str, useful: bool = True, agents=("architecture_agent",)) -> Turn:
    return Turn(request="¿dónde se resuelve el token?", agents=list(agents), result=result, useful=useful)


def test_bloque_con_temas_sin_citas_cifras_ni_identificadores():
    block = rp.reported_block([_turn(RESULT_1)])
    lines = block.splitlines()
    assert lines[0] == rp.REPORTED_HEAD
    assert lines[1:] == [
        f"- La llave de prueba {AWS_KEY} aparece en un comentario del cliente HTTP.",  # la redacción la hace el agente
        "- 🔴 El timeout del gateway es menor que el de la lambda.",
        "- 🟡 El log de Slack incluye el PAN completo en la notificación de error.",
    ]
    for prohibido in ("token.go", "sender.go", "serverless.yml", ":42", ":118", "30", "408", "5 s", "6 s", "ResolveToken",
                      "TTL_SECONDS", "`", "**", "( s)", " =", "Qué falta", "Confirmar con QA", "Conclusión", "arma el request"):
        assert prohibido not in block, prohibido
    # Las viñetas centradas en un identificador (2+ recortes y menos de 8 palabras, o más de la mitad perdida) se omiten.
    assert rp._reported_item("`ResolveToken()` arma el request en pos/gateway/token.go:42 con `TTL_SECONDS` = 30.") == ""
    assert rp._reported_item("El reintento ante 408 vive en gateway/sender.go:118 y repite 3 veces.") == ""
    assert rp._reported_item("- El dispatcher separa anulación y reverso desde la versión 2.") == "El dispatcher separa anulación y reverso desde la versión."


def test_bloque_ausente_sin_turno_util_y_tope_de_6():
    assert rp.reported_block([]) == ""
    assert rp.reported_block([_turn(RESULT_1, useful=False)]) == ""
    assert rp.reported_block([_turn(RESULT_1, agents=())]) == ""
    assert rp.reported_block([_turn("## Conclusión\nSolo conclusión, sin hallazgos.\n")]) == ""
    muchos = "## Hallazgos clave\n" + "\n".join(f"- Hallazgo distinto número {'x' * i} con detalle suficiente" for i in range(1, 11))
    block = rp.reported_block([_turn(muchos)])
    assert len(block.splitlines()) == 1 + rp.REPORTED_MAX_ITEMS
    # Títulos "a la manera del modelo" y duplicados entre turnos.
    assert rp.reported_block([_turn(RESULT_2)]).splitlines()[1:] == ["- El dispatcher separa anulación y reverso.", "- Ninguno observado en esta corrida."]
    dos = rp.reported_block([_turn(RESULT_2), _turn(RESULT_2)])
    assert len(dos.splitlines()) == 3  # sin repetidos
    # Solo los últimos max_turns turnos útiles cuentan.
    assert rp.reported_block([_turn(RESULT_2), _turn(muchos)], max_turns=1).splitlines()[1].startswith("- Hallazgo distinto")


def test_user_block_con_y_sin_nota():
    for profile in (rp.PROFILE_EXPLORE, rp.PROFILE_DECISION):
        assert rp.user_block(profile) == rp.user_block(profile, reported=False)
        assert rp.NO_REPEAT_NOTE not in rp.user_block(profile)
        assert rp.user_block(profile, reported=True) == f"{rp.user_block(profile)}\n{rp.NO_REPEAT_NOTE}"
        con_voz = rp.user_block(profile, rp.VOICE_DIRECTA, reported=True)
        assert rp.NO_REPEAT_NOTE in con_voz and con_voz.endswith(rp.voice_block(rp.VOICE_DIRECTA, profile))
    for profile in (rp.PROFILE_BRIEF, rp.PROFILE_REPORT, rp.PROFILE_FULL, ""):
        assert rp.user_block(profile, reported=True) == rp.user_block(profile)  # sin cambio fuera de exploratorio/decisión
    assert "Sin novedades respecto al turno anterior" in rp.NO_REPEAT_NOTE and "Conclusión y la recomendación final se mantienen" in rp.NO_REPEAT_NOTE


class _Agent(BaseAgent):
    def get_system_prompt(self) -> str:
        return "SYSTEM"


class _Client:
    def __init__(self):
        self.requests = []
        self.messages = self

    def create(self, **kw):
        self.requests.append(copy.deepcopy(kw))
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="ok")],
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1, cache_creation_input_tokens=0,
                                                     cache_read_input_tokens=0, cache_creation=None), model="m")


@contextmanager
def _noop_ctx():
    yield SimpleNamespace(update=lambda **k: None, pause=lambda: None, resume=lambda: None)


def _make(monkeypatch, *, reported: str | None, profile: str, live: str = "## Próximo paso\n1. Compra de 300.") -> _Agent:
    a = _Agent.__new__(_Agent)
    a.name, a.config, a.client = "architecture_agent", config, _Client()
    a.memory = SessionMemory(agent_name=a.name)
    a.vector_memory = SimpleNamespace(search=lambda *x, **k: [], add=lambda *x, **k: None)
    a.tools, a.knowledge = [], SimpleNamespace(get_relevant_context=lambda: "KB")
    a.iteration_count, a.max_iterations = 0, 3
    a.last_usage = a._empty_usage()
    a.live_context_block, a.decisions_block, a.voice, a.response_profile = live, "", None, profile
    a.conversation = [{"role": "user", "content": "¿dónde se resuelve el token?"}, {"role": "assistant", "content": "ok previo"}]
    if reported is not None:
        a.reported_block = reported
    monkeypatch.setattr(config, "PROMPT_CACHE_ENABLED", False, raising=False)
    monkeypatch.setattr(config, "QUIET", True, raising=False)
    monkeypatch.setattr(base_agent, "trace", lambda *x, **k: _noop_ctx())
    monkeypatch.setattr(base_agent.progress, "track", lambda name: _noop_ctx())
    monkeypatch.setattr(base_agent.console, "print", lambda *x, **k: None)
    monkeypatch.setattr(a, "_log", lambda *x, **k: None)
    monkeypatch.setattr(a, "_recall_memories", lambda task: "")
    return a


def _user_message(agent: _Agent) -> str:
    msgs = agent.client.requests[0]["messages"]
    assert msgs[0]["content"] == "¿dónde se resuelve el token?" and msgs[1]["content"] == "ok previo"  # historial primero
    return msgs[-1]["content"]


def test_mensaje_user_con_bloque_redactado_y_sin_bloque_byte_identico(monkeypatch):
    block = rp.reported_block([_turn(RESULT_1)])
    con = _make(monkeypatch, reported=block, profile=rp.PROFILE_EXPLORE)
    assert con.run("¿y el reverso?") == "ok"
    msg = _user_message(con)
    live = "## Próximo paso\n1. Compra de 300."
    esperado = f"{live}\n\n---\n\n{block.replace(AWS_KEY, '[REDACTED:AWS_ACCESS_KEY]')}\n\n---\n\n¿y el reverso?\n\n{rp.user_block(rp.PROFILE_EXPLORE, reported=True)}"
    assert msg == esperado  # orden: contexto vivo, ya informado, pedido, perfil con la nota
    assert AWS_KEY not in msg and "[REDACTED:AWS_ACCESS_KEY]" in msg and rp.NO_REPEAT_NOTE in msg
    assert con.reported_block == ""  # un solo uso
    sin = _make(monkeypatch, reported=None, profile=rp.PROFILE_EXPLORE)  # atributo ausente (como en 0.2.32)
    sin.run("¿y el reverso?")
    vacio = _make(monkeypatch, reported="", profile=rp.PROFILE_EXPLORE)
    vacio.run("¿y el reverso?")
    formula_0232 = f"{live}\n\n---\n\n¿y el reverso?\n\n{rp.user_block(rp.PROFILE_EXPLORE)}"
    assert _user_message(sin) == _user_message(vacio) == formula_0232
    assert rp.NO_REPEAT_NOTE not in _user_message(sin) and rp.REPORTED_HEAD not in _user_message(sin)
    assert con.client.requests[0]["system"] == sin.client.requests[0]["system"]  # el system no cambia


def test_perfil_breve_con_bloque_no_lleva_nota_y_prompt_hash_intacto(monkeypatch):
    a = _make(monkeypatch, reported=rp.reported_block([_turn(RESULT_2)]), profile=rp.PROFILE_BRIEF)
    a.run("¿y el reverso?")
    msg = _user_message(a)
    assert rp.REPORTED_HEAD in msg and rp.NO_REPEAT_NOTE not in msg and msg.endswith(rp.user_block(rp.PROFILE_BRIEF))
    h = baseline.compute_prompt_hash()
    assert isinstance(h, str) and len(h) == 12  # el bloque user no entra en la línea base


def test_orquestador_construye_el_bloque_desde_la_memoria():
    from minka.core.orchestrator.orchestrator import Orchestrator

    o = Orchestrator.__new__(Orchestrator)
    o.memory = ConversationMemory(max_turns=5, result_chars=4000)
    assert o._reported_block() == ""
    o.memory.add("¿dónde se resuelve el token?", ["architecture_agent"], RESULT_1, True)
    block = o._reported_block()
    assert block.startswith(rp.REPORTED_HEAD) and "token.go" not in block and len(block.splitlines()) == 4
    o.memory.add("saludo", [], "", False)
    assert o._reported_block() == block  # un turno no útil no aporta
