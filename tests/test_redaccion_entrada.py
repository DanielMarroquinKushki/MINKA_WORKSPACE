"""Redacción de lo que entra al modelo sin pasar por una tool: knowledge del system, contexto vivo,
decisiones y recuerdos (`BaseAgent._redact_input`). Cliente falso que captura cada request; sin red.
Invariantes: sin secretos el system es el de siempre; con ellos el modelo no los ve, el system sigue
byte-idéntico entre iteraciones del mismo run y los contadores suben; `prompt_hash` no se mueve."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from minka import main as minka_main
from minka.config_loader import config
from minka.core import baseline, security
from minka.core.agents import base_agent
from minka.core.agents.base_agent import BaseAgent
from minka.core.memory.session_memory import SessionMemory
from minka.core.orchestrator.orchestrator import Orchestrator

# Construidos en runtime: ningún valor con forma de secreto queda literal en el repo.
AWS_KEY = "AKIA" + "Z" * 16
JWT = "eyJ" + "a" * 12 + "." + "b" * 12 + "." + "c" * 12
PAN_OK = "4111" + "1111" * 3  # Luhn válido (tarjeta de prueba pública)
IV_CEROS = "0" * 16  # pasa Luhn, pero es un vector de inicialización, no un PAN
KCV_LIKE = "378282246310005=0123456789ABCDEF"  # 15 dígitos válidos por Luhn pegados a '='


class _Agent(BaseAgent):
    def get_system_prompt(self) -> str:
        return "SYSTEM"


class _noop_ctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def update(self, **k):
        return None


def _usage():
    return SimpleNamespace(input_tokens=1, output_tokens=1, cache_creation_input_tokens=0,
                           cache_read_input_tokens=0, cache_creation=None)


class _Client:
    """`n_tools` vueltas con tool_use y luego end_turn; guarda cada request tal cual."""

    def __init__(self, n_tools=2):
        self.requests, self.n_tools, self.messages = [], n_tools, self

    def create(self, **kw):
        self.requests.append(copy.deepcopy(kw))
        i = len(self.requests)
        if i <= self.n_tools:
            block = SimpleNamespace(type="tool_use", name="read_file", input={"path": f"f{i}.go"}, id=f"t{i}")
            return SimpleNamespace(stop_reason="tool_use", content=[block], usage=_usage(), model="m")
        text = SimpleNamespace(type="text", text="respuesta final")
        return SimpleNamespace(stop_reason="end_turn", content=[text], usage=_usage(), model="m")


def _agent(monkeypatch, knowledge: str, cache: bool = True) -> _Agent:
    agent = _Agent.__new__(_Agent)
    agent.name = "architecture_agent"
    agent.config = config
    agent.client = _Client()
    agent.memory = SessionMemory(agent_name=agent.name)
    agent.vector_memory = SimpleNamespace(search=lambda *a, **k: [], add=lambda *a, **k: None)
    agent.tools = [{"name": "read_file", "description": "d", "input_schema": {"type": "object"}}]
    agent.knowledge = SimpleNamespace(get_relevant_context=lambda: knowledge)
    agent.iteration_count, agent.max_iterations = 0, 20
    agent.last_usage = agent._empty_usage()
    monkeypatch.setattr(config, "PROMPT_CACHE_ENABLED", cache, raising=False)
    monkeypatch.setattr(config, "CACHE_TTL_BY_AGENT", {}, raising=False)
    monkeypatch.setattr(config, "QUIET", True, raising=False)
    monkeypatch.setattr(config, "TOOL_REPEAT_LIMIT", 3, raising=False)
    monkeypatch.setattr(config, "SECRET_REDACTION_ENABLED", True, raising=False)
    monkeypatch.setattr(base_agent, "trace", lambda *a, **k: _noop_ctx())
    monkeypatch.setattr(base_agent.progress, "track", lambda name: _noop_ctx())
    monkeypatch.setattr(base_agent.console, "print", lambda *a, **k: None)
    monkeypatch.setattr(agent, "_log", lambda *a, **k: None)
    security.drain_stats()
    return agent


def _system_text(request: dict) -> str:
    system = request["system"]
    return system if isinstance(system, str) else system[0]["text"]


# ---------------------------------------------------------------------------
# security._pan
# ---------------------------------------------------------------------------


def test_pan_un_mismo_digito_repetido_no_es_pan():
    out, counts = security.redact(f"initVector = {IV_CEROS} y {'0' * 13}", enabled=True)
    assert IV_CEROS in out and "0" * 13 in out and not counts


def test_pan_valido_por_luhn_se_redacta():
    out, counts = security.redact(f"pan {PAN_OK}", enabled=True)
    assert PAN_OK not in out and dict(counts) == {"PAN": 1}


def test_pan_pegado_a_igual_en_token_tipo_kcv_se_redacta_limite_conocido():
    """Documentado, no corregido: `=` no es \\w ni `.`, así que los 15 dígitos cuentan como PAN si pasan
    Luhn. Falso positivo por forma; el resto del token (tras el `=`) se conserva."""
    out, counts = security.redact(f"llave `{KCV_LIKE}` cargada", enabled=True)
    assert "[REDACTED:PAN]=0123456789ABCDEF" in out and dict(counts) == {"PAN": 1}


# ---------------------------------------------------------------------------
# entrada al modelo
# ---------------------------------------------------------------------------


def test_sin_secretos_el_system_es_identico_al_de_siempre(monkeypatch):
    agent = _agent(monkeypatch, "KB con kcv 10E3 y alias/WORKINGKEY", cache=False)
    assert agent._system_param() == "SYSTEM\n\n---\n\nKB con kcv 10E3 y alias/WORKINGKEY"
    agent.run("tarea")
    sec = agent.last_usage["security"]
    assert sec["input_redacted"] == 0 and sec["redacted"] == {}
    for req in agent.client.requests:
        assert _system_text(req) == "SYSTEM\n\n---\n\nKB con kcv 10E3 y alias/WORKINGKEY"


def test_clave_aws_en_knowledge_no_llega_al_modelo_y_cuenta(monkeypatch):
    agent = _agent(monkeypatch, f"# Doc\nclave de ejemplo {AWS_KEY} fin")
    agent.live_context_block = f"contexto vivo con jwt {JWT}"
    agent.decisions_block = f"ADR-1: pan {PAN_OK}"
    agent.run("tarea")
    reqs = agent.client.requests
    assert len(reqs) == 3
    for req in reqs:
        todo = repr(req)
        for secret in (AWS_KEY, JWT, PAN_OK):
            assert secret not in todo
        assert _system_text(req).startswith("SYSTEM\n\n---\n\n# Doc\nclave de ejemplo [REDACTED:AWS_ACCESS_KEY]")
    # El system es byte-idéntico entre las iteraciones del mismo run (incluido el cache_control).
    assert reqs[0]["system"] == reqs[1]["system"] == reqs[2]["system"]
    first_user = reqs[0]["messages"][0]["content"]
    first_text = first_user if isinstance(first_user, str) else first_user[0]["text"]
    assert "[REDACTED:PAN]" in first_text and "[REDACTED:JWT]" in first_text and "tarea" in first_text
    sec = agent.last_usage["security"]
    assert sec["input_redacted"] == 3
    assert sec["redacted"] == {"AWS_ACCESS_KEY": 1, "JWT": 1, "PAN": 1}
    # Los bloques son de un solo uso y el acumulador global de las tools quedó vacío.
    assert agent.live_context_block == "" and agent.decisions_block == ""
    assert security.drain_stats()["redacted"] == {}


def test_redaccion_de_entrada_no_se_cuenta_dos_veces_con_las_tools(monkeypatch):
    agent = _agent(monkeypatch, f"doc {AWS_KEY}")
    agent.run("tarea")
    assert agent.last_usage["security"]["redacted"] == {"AWS_ACCESS_KEY": 1}


def test_redaccion_apagada_deja_pasar_el_knowledge(monkeypatch):
    agent = _agent(monkeypatch, f"doc {AWS_KEY}", cache=False)
    monkeypatch.setattr(config, "SECRET_REDACTION_ENABLED", False, raising=False)
    assert AWS_KEY in agent._system_param()
    agent.run("tarea")
    assert agent.last_usage["security"]["input_redacted"] == 0


def test_prompt_hash_no_depende_de_la_redaccion(monkeypatch):
    baseline.reset_cache()
    monkeypatch.setattr(config, "SECRET_REDACTION_ENABLED", True, raising=False)
    h_on = baseline.compute_prompt_hash()
    monkeypatch.setattr(config, "SECRET_REDACTION_ENABLED", False, raising=False)
    assert baseline.compute_prompt_hash() == h_on == baseline.prompt_hash()
    baseline.reset_cache()


# ---------------------------------------------------------------------------
# totales y resumen de la corrida
# ---------------------------------------------------------------------------


def test_totales_y_linea_tenue_del_resumen(monkeypatch):
    orch = Orchestrator.__new__(Orchestrator)
    orch.last_usage = {"per_agent": [], "totals": {}}
    agent = SimpleNamespace(last_usage={"security": {"excluded": 1, "redacted": {"JWT": 2}, "input_redacted": 2}})
    orch._record_usage(agent)
    totals = orch.last_usage["totals"]
    assert totals["security_input_redacted"] == 2 and totals["redactions"] == {"JWT": 2}

    printed: list[str] = []
    monkeypatch.setattr(minka_main.stderr_console, "print", lambda *a, **k: printed.append(str(a[0])))
    fake = SimpleNamespace(last_run_record={"tokens": {}, "security_input_redacted": 2}, branches=None, last_absences=None)
    minka_main._print_run_summary(fake, quiet=False)
    assert any(line == "redactado en entrada: 2" for line in printed)
    printed.clear()
    fake.last_run_record = {"tokens": {}, "security_input_redacted": 0}
    minka_main._print_run_summary(fake, quiet=False)
    assert not any("redactado en entrada" in line for line in printed)


@pytest.mark.parametrize("value", [IV_CEROS, "0" * 13])
def test_luhn_sigue_aceptando_ceros_pero_pan_los_descarta(value):
    assert security._luhn_ok(value)
    assert security.redact(value, enabled=True) == (value, {})
