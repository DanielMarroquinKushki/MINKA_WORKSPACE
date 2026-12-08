"""0.3.0 — persona del usuario (core/persona.py): archivo global <DATA_DIR>/persona.py, bloque al final del mensaje
user (nunca en el system), /persona de solo lectura. Modelo simulado ($0.00), datos sintéticos."""

from __future__ import annotations

import copy
from types import SimpleNamespace

from typer.testing import CliRunner

from minka import config_loader
from minka import main as minka_main
from minka._app import SOURCE_ENV
from minka.config_loader import config
from minka.core import baseline, persona, security
from minka.core.agents import base_agent
from minka.core.agents.base_agent import BaseAgent
from minka.core.memory.session_memory import SessionMemory
from minka.core.orchestrator import planner
from minka.core.orchestrator import response_profile as rp
from minka.core.orchestrator.orchestrator import Orchestrator

PERSONA_FILE = 'TONO = "directo"\nPROFUNDIDAD = "breve"\nIDIOMA = "es"\nRIESGO = "conservador"\n'
RAW = {"TONO": "directo", "PROFUNDIDAD": "breve", "IDIOMA": "es", "RIESGO": "conservador"}
AWS_KEY = "AKIA" + "P" * 16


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


class _Client:
    def __init__(self):
        self.requests, self.messages = [], self

    def create(self, **kw):
        self.requests.append(copy.deepcopy(kw))
        usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_creation_input_tokens=0,
                                cache_read_input_tokens=0, cache_creation=None)
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="ok")],
                               usage=usage, model="m")


def _agent(monkeypatch) -> _Agent:
    agent = _Agent.__new__(_Agent)
    agent.name = "architecture_agent"
    agent.config = config
    agent.client = _Client()
    agent.memory = SessionMemory(agent_name=agent.name)
    agent.vector_memory = SimpleNamespace(search=lambda *a, **k: [], add=lambda *a, **k: None)
    agent.tools = []
    agent.knowledge = SimpleNamespace(get_relevant_context=lambda: "KB")
    agent.iteration_count, agent.max_iterations = 0, 20
    agent.last_usage = agent._empty_usage()
    monkeypatch.setattr(config, "PROMPT_CACHE_ENABLED", False, raising=False)
    monkeypatch.setattr(config, "QUIET", True, raising=False)
    monkeypatch.setattr(config, "SECRET_REDACTION_ENABLED", True, raising=False)
    monkeypatch.setattr(base_agent, "trace", lambda *a, **k: _noop_ctx())
    monkeypatch.setattr(base_agent.progress, "track", lambda name: _noop_ctx())
    monkeypatch.setattr(base_agent.console, "print", lambda *a, **k: None)
    monkeypatch.setattr(agent, "_log", lambda *a, **k: None)
    security.drain_stats()
    return agent


def _user_text(agent) -> str:
    (req,) = agent.client.requests
    return req["messages"][-1]["content"]


# ---------------------------------------------------------------------------
# carga y validación
# ---------------------------------------------------------------------------


def test_sin_archivo_persona_es_none_y_con_archivo_se_carga(tmp_path, monkeypatch):
    monkeypatch.setattr(config_loader._base, "DATA_DIR", tmp_path)
    assert config_loader.load_config().PERSONA is None
    (tmp_path / "persona.py").write_text(PERSONA_FILE, encoding="utf-8")
    assert config_loader.load_config().PERSONA == RAW


def test_la_persona_es_global_ni_config_local_ni_proyecto_la_pisan(tmp_path, monkeypatch):
    monkeypatch.setattr(config_loader._base, "DATA_DIR", tmp_path)
    (tmp_path / "config_local.py").write_text('PERSONA = {"TONO": "neutral"}\n', encoding="utf-8")
    assert config_loader.load_config().PERSONA is None
    (tmp_path / "persona.py").write_text(PERSONA_FILE, encoding="utf-8")
    assert config_loader.load_config().PERSONA == RAW


def test_persona_rota_no_impide_arrancar(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config_loader._base, "DATA_DIR", tmp_path)
    (tmp_path / "persona.py").write_text("TONO = (\n", encoding="utf-8")
    assert config_loader.load_config().PERSONA is None
    assert "se sigue sin persona" in capsys.readouterr().err


def test_valores_no_validos_o_ausentes_toman_el_default():
    resolved, notes = persona.resolve({"TONO": "gritón", "IDIOMA": "ES-mx"})
    assert resolved == {"tono": "neutral", "profundidad": "normal", "idioma": "es-mx", "riesgo": "equilibrado"}
    assert notes == ["TONO: valor no válido, se usa neutral"]
    assert persona.resolve({"IDIOMA": AWS_KEY})[0]["idioma"] == "es"  # vocabulario cerrado: un secreto no entra


# ---------------------------------------------------------------------------
# mensaje user
# ---------------------------------------------------------------------------


def test_con_persona_el_bloque_va_al_final_del_mensaje_user_con_los_4_campos(monkeypatch):
    agent = _agent(monkeypatch)
    agent.response_profile, agent.voice = rp.PROFILE_BRIEF, rp.VOICE_CERCANA
    agent.persona_block = persona.user_block(RAW)
    agent.run("¿dónde se resuelve el token?")
    text = _user_text(agent)
    block = persona.user_block(RAW)
    assert text.endswith(f"\n\n{block}")
    assert text == f"¿dónde se resuelve el token?\n\n{rp.user_block(rp.PROFILE_BRIEF, rp.VOICE_CERCANA)}\n\n{block}"
    for line in ("- Tono: directo", "- Profundidad: breve", "- Idioma: es", "- Riesgo: conservador"):
        assert line in block
    (req,) = agent.client.requests
    assert req["system"] == "SYSTEM\n\n---\n\nKB"  # nunca en el system
    assert agent.persona_block == ""  # un solo uso


def test_sin_persona_el_mensaje_user_es_byte_identico_a_0_2_34(monkeypatch):
    for profile, voice in ((rp.PROFILE_BRIEF, rp.VOICE_CERCANA), (rp.PROFILE_FULL, None)):
        agent = _agent(monkeypatch)
        agent.response_profile, agent.voice = profile, voice
        agent.run("¿dónde se resuelve el token?")
        block = rp.user_block(profile, voice)
        expected = f"¿dónde se resuelve el token?\n\n{block}" if block else "¿dónde se resuelve el token?"
        assert _user_text(agent) == expected


def test_el_bloque_de_persona_pasa_por_la_redaccion(monkeypatch):
    agent = _agent(monkeypatch)
    agent.persona_block = f"{persona.HEAD}\n- Tono: directo {AWS_KEY}"
    agent.run("tarea")
    text = _user_text(agent)
    assert AWS_KEY not in text and "[REDACTED:AWS_ACCESS_KEY]" in text
    assert agent.last_usage["security"]["input_redacted"] == 1


def _orch(tmp_path, monkeypatch):
    for key, value in (("USE_BEDROCK", False), ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False),
                       ("OUTPUT_DIR", tmp_path / "out"), ("CITATION_CHECK_ENABLED", False), ("REPOS", {}),
                       ("SESSION_MAX_USD", 100.0), ("PLANNER_SKIP_INFO", False)):
        monkeypatch.setattr(config, key, value, raising=False)
    monkeypatch.delenv(SOURCE_ENV, raising=False)
    monkeypatch.setattr(planner, "_llm_plan", lambda task, context="": planner.LLMPlan(
        [{"agent": "architecture_agent", "task": task}], None, None, 0, None))
    seen: list[str] = []

    class _Fake:
        name = "architecture_agent"
        last_usage = {"agent": "architecture_agent", "requests": 0}
        persona_block = ""

        def run(self, task):
            seen.append(self.persona_block)
            self.persona_block = ""
            return "Revisado en internal/x.go:1."

    fake = _Fake()
    o = Orchestrator()
    o.route_medians_fn = lambda: {}
    monkeypatch.setattr(o, "_get_agent", lambda name: fake)
    monkeypatch.setattr(o, "_stderr", SimpleNamespace(print=lambda *a, **k: None))
    return o, seen


def test_el_orquestador_entrega_la_persona_de_config_al_agente(tmp_path, monkeypatch):
    o, seen = _orch(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "PERSONA", RAW, raising=False)
    o.run("analiza el flujo de pagos y genera un reporte de riesgos")
    monkeypatch.setattr(config, "PERSONA", None, raising=False)
    o.run("analiza el flujo de cobros y genera un reporte de riesgos")
    assert seen == [persona.user_block(RAW), ""]


def test_prompt_hash_no_cambia_con_persona(monkeypatch):
    monkeypatch.setattr(config, "PERSONA", None, raising=False)
    without = baseline.compute_prompt_hash()
    monkeypatch.setattr(config, "PERSONA", RAW, raising=False)
    assert baseline.compute_prompt_hash() == without


# ---------------------------------------------------------------------------
# /persona
# ---------------------------------------------------------------------------


class _ReplOrch:
    memory = SimpleNamespace(turns=[])
    session_usd = 0.0
    quiet = False
    last_run_record = None

    def __init__(self):
        self.calls = []

    def run(self, task, **kw):
        self.calls.append(task)
        return "nunca"

    def _citation_index(self):
        return None


def _snapshot(root):
    return sorted((str(p.relative_to(root)), p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob("*"))


def _repl(tmp_path, monkeypatch, raw):
    orch = _ReplOrch()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: orch)
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    monkeypatch.setattr(config, "MEMORIA_ENABLED", False, raising=False)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path, raising=False)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out", raising=False)
    monkeypatch.setattr(config, "PERSONA", raw, raising=False)
    before = _snapshot(tmp_path)
    result = CliRunner().invoke(minka_main.app, [], input="/persona\nsalir\n")
    assert result.exit_code == 0, result.output
    assert orch.calls == [] and _snapshot(tmp_path) == before  # sin modelo y sin escribir nada
    return " ".join(result.output.split())


def test_persona_en_el_repl_muestra_las_preferencias_y_no_escribe(tmp_path, monkeypatch):
    (tmp_path / "persona.py").write_text(PERSONA_FILE, encoding="utf-8")
    out = _repl(tmp_path, monkeypatch, {"TONO": "directo", "PROFUNDIDAD": "breve", "RIESGO": "atrevido"})
    assert f"Persona activa ({tmp_path / 'persona.py'}):" in out
    assert "- Tono: directo - Profundidad: breve - Idioma: es (por defecto) - Riesgo: atrevido" in out


def test_persona_sin_archivo_dice_como_crearla_y_no_escribe(tmp_path, monkeypatch):
    out = _repl(tmp_path, monkeypatch, None)
    assert f"Sin persona: no existe {tmp_path / 'persona.py'}." in out
    assert "Por defecto: tono neutral, profundidad normal, idioma es, riesgo equilibrado." in out
    assert not (tmp_path / "persona.py").exists()
