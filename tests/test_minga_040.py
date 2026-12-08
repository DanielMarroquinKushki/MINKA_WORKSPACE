"""0.4.0 — modo libre "Minga": agente conversacional sin router, planner ni perfiles, con huella, historial,
presupuesto y topes propios. Modelo simulado ($0.00), datos sintéticos, OUTPUT_DIR temporal."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from minka import main as minka_main
from minka._app import SOURCE_ENV
from minka.config_loader import config
from minka.core import baseline, metrics, minga, persona, security, shell, trace_log
from minka.core.agents import base_agent
from minka.core.agents.minga_agent import MingaAgent
from minka.core.orchestrator import budget, planner, router
from minka.core.orchestrator.orchestrator import AGENT_NAMES, Orchestrator
from minka.core.tools.registry import write_tool_names

AWS_KEY = "AKIA" + "M" * 16
PERSONA = {"TONO": "directo", "PROFUNDIDAD": "breve", "IDIOMA": "es", "RIESGO": "conservador"}
USAGE = {"model": "claude-haiku-4-5", "requests": 1, "input_tokens": 10, "output_tokens": 5,
         "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_5m": 0,
         "cache_creation_1h": 0}


class _noop_ctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def update(self, **k):
        return None

    def pause(self):
        return None

    def resume(self):
        return None


def _usage():
    return SimpleNamespace(input_tokens=10, output_tokens=5, cache_creation_input_tokens=0,
                           cache_read_input_tokens=0, cache_creation=None)


class _Client:
    """Texto fijo en end_turn, o tool_use (list_repos) para siempre con `loop=True`. Guarda cada request."""

    def __init__(self, text="Hola. El token se resuelve en el gateway.", loop=False):
        self.requests, self.text, self.loop, self.messages = [], text, loop, self

    def create(self, **kw):
        self.requests.append(copy.deepcopy(kw))
        if self.loop:
            block = SimpleNamespace(type="tool_use", name="list_repos", input={}, id=f"t{len(self.requests)}")
            return SimpleNamespace(stop_reason="tool_use", content=[block], usage=_usage(), model="m")
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=self.text)],
                               usage=_usage(), model="m")


@pytest.fixture
def world(tmp_path, monkeypatch):
    for key, value in (("USE_BEDROCK", False), ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False),
                       ("OUTPUT_DIR", tmp_path / "out"), ("CITATION_CHECK_ENABLED", False), ("REPOS", {}),
                       ("SESSION_MAX_USD", 100.0), ("PLANNER_SKIP_INFO", False), ("PERSONA", None),
                       ("SECRET_REDACTION_ENABLED", True), ("PROMPT_CACHE_ENABLED", False), ("QUIET", True),
                       ("VECTOR_MEMORY_ENABLED", False), ("MINGA_MAX_ITERATIONS", 12),
                       ("MINGA_SESSION_MAX_USD", 10.0), ("ACTIVE_PROJECT", None)):
        monkeypatch.setattr(config, key, value, raising=False)
    monkeypatch.delenv(SOURCE_ENV, raising=False)
    monkeypatch.setattr(metrics, "cost_usd", lambda u: 0.15)
    monkeypatch.setattr(metrics, "baseline_usd", lambda u: 0.15)
    monkeypatch.setattr(base_agent, "trace", lambda *a, **k: _noop_ctx())
    monkeypatch.setattr(base_agent.progress, "track", lambda name: _noop_ctx())
    monkeypatch.setattr(base_agent.console, "print", lambda *a, **k: None)
    client = _Client()
    monkeypatch.setattr(base_agent, "build_llm_client", lambda: client)
    monkeypatch.setattr(base_agent, "resolve_model_id", lambda m: m)
    security.drain_stats()
    baseline.reset_cache()
    o = Orchestrator()
    o.source = "repl"
    o.route_medians_fn = lambda: {}
    o.budget.clock = o.free_budget.clock = lambda: 1000.0
    monkeypatch.setattr(o, "_stderr", SimpleNamespace(print=lambda *a, **k: None))
    return SimpleNamespace(orch=o, client=client)


def _free(world):
    world.orch.mode = minga.MODE_FREE
    return world.orch


# ---------------------------------------------------------------------------
# huellas
# ---------------------------------------------------------------------------


def test_minga_no_entra_en_la_huella_del_guiado(monkeypatch):
    baseline.reset_cache()
    guided = baseline.compute_prompt_hash()
    free = baseline.compute_minga_hash()
    assert free != guided and baseline.compute_minga_hash() == free  # propia y estable
    monkeypatch.setattr(config, "MINGA_MODEL", "otro-modelo", raising=False)
    monkeypatch.setattr(config, "MINGA_TOOLS", ["read_file"], raising=False)
    assert baseline.compute_prompt_hash() == guided  # tocar lo de Minga no mueve el guiado
    assert baseline.compute_minga_hash() != free  # y sí mueve la de Minga
    assert minga.FREE_AGENT not in (getattr(config, "MODELS", {}) or {})
    assert minga.FREE_AGENT not in (getattr(config, "AGENT_TOOLS", {}) or {})
    assert minga.FREE_AGENT not in AGENT_NAMES  # el router del guiado no la ve


def test_el_registro_de_libre_lleva_su_huella_y_el_de_guiado_no(world, monkeypatch):
    o = _free(world)
    o.run("hola minga, ¿cómo va?")
    rec = o.last_run_record
    assert rec["source"] == minga.FREE_SOURCE and rec["router"] == minga.FREE_ROUTER
    assert rec["minga_hash"] == baseline.compute_minga_hash() and rec["prompt_hash"] == baseline.prompt_hash()
    monkeypatch.setattr(planner, "_llm_plan", lambda task, context="": planner.LLMPlan(
        [{"agent": "architecture_agent", "task": task}], None, None, 0, None))
    fake = SimpleNamespace(name="architecture_agent", last_usage={"agent": "architecture_agent", **USAGE},
                           run=lambda task: "Revisado en internal/x.go:1.")
    monkeypatch.setattr(o, "_get_agent", lambda name: fake)
    o.mode = minga.MODE_GUIDED
    o.run("analiza el flujo de pagos y genera un reporte de riesgos")
    rec = o.last_run_record
    assert "minga_hash" not in rec and rec["source"] == "repl" and rec["router"] == "llm"


# ---------------------------------------------------------------------------
# ruta libre
# ---------------------------------------------------------------------------


def test_libre_salta_router_y_planner(world, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("el modo libre no debe llamar al router ni al planner")

    for mod, name in ((router, "split_request"), (router, "local_decision"), (router, "plan_decision"),
                      (router, "describe"), (router, "is_useful_result"), (planner, "_llm_plan"),
                      (planner, "plan_with_router")):
        monkeypatch.setattr(mod, name, boom)
    o = _free(world)
    assert o.run("¿dónde se resuelve el token?") == "Hola. El token se resuelve en el gateway."
    (req,) = world.client.requests
    assert req["model"] == minga.model_name() and req["system"].startswith("Eres Minga")
    assert o.last_plan == [minga.FREE_AGENT] and len(o.free_memory) == 1 and len(o.memory) == 0


def test_llave_aws_en_un_mensaje_de_libre_no_llega_al_cliente(world):
    o = _free(world)
    o.run(f"te pego esto: aws_access_key_id={AWS_KEY}")
    o.run("¿y qué más ves?")  # el primer mensaje vuelve como historial
    for req in world.client.requests:
        assert AWS_KEY not in repr(req)
    assert "[REDACTED:AWS_ACCESS_KEY]" in repr(world.client.requests[1]["messages"][0])


def test_persona_aplica_en_libre(world, monkeypatch):
    monkeypatch.setattr(config, "PERSONA", PERSONA, raising=False)
    _free(world).run("hola")
    (req,) = world.client.requests
    assert req["messages"][-1]["content"] == f"hola\n\n{persona.user_block(PERSONA)}"


def test_libre_corta_en_su_tope_de_vueltas(world, monkeypatch):
    world.client.loop = True
    o = _free(world)
    o.run("lista los repos sin parar")
    assert len(world.client.requests) == 12  # MINGA_MAX_ITERATIONS por defecto
    assert o.last_usage["per_agent"][0]["iterations_capped"] == 1
    monkeypatch.setattr(config, "MINGA_MAX_ITERATIONS", 3, raising=False)
    o._agents.clear()
    world.client.requests.clear()
    o.run("otra vez")
    assert len(world.client.requests) == 3


def test_libre_corta_en_su_tope_de_usd_sin_tocar_el_del_guiado(world):
    o = _free(world)
    o.run("hola")
    assert o.free_budget.session_usd == pytest.approx(0.15) and o.budget.session_usd == 0
    o.free_budget.session_usd = 10.0
    world.client.requests.clear()
    with pytest.raises(budget.BudgetGate) as exc:
        o.run("¿sigues?")
    gate = exc.value
    assert gate.kind == budget.KIND_SESSION and gate.state is o.free_budget and world.client.requests == []
    assert "tope $10.00 (MINGA_SESSION_MAX_USD)" in gate.line() and "$20.00" in gate.question()
    assert gate.state.allow(gate) == "Tope de sesión ahora $20.00." and o.budget.ceiling == 100.0


def test_el_si_del_repl_ajusta_el_presupuesto_de_libre(world, monkeypatch):
    o = _free(world)
    o.free_budget.session_usd = 10.0
    with pytest.raises(budget.BudgetGate) as exc:
        o.run("hola")
    monkeypatch.setattr(minka_main.Confirm, "ask", lambda *a, **k: True)
    assert minka_main._resolve_budget_gate(o, exc.value, tty=True) is True
    assert o.free_budget.ceiling == 20.0 and o.budget.ceiling == 100.0


def test_el_costo_de_libre_no_entra_en_las_medianas(world, monkeypatch):
    o = _free(world)
    o.run("hola")
    monkeypatch.setattr(planner, "_llm_plan", lambda task, context="": planner.LLMPlan(
        [{"agent": "architecture_agent", "task": task}], None, None, 0, None))
    fake = SimpleNamespace(name="architecture_agent", last_usage={"agent": "architecture_agent", **USAGE},
                           run=lambda task: "Revisado en internal/x.go:1.")
    monkeypatch.setattr(o, "_get_agent", lambda name: fake)
    o.mode = minga.MODE_GUIDED
    o.run("analiza el flujo de pagos y genera un reporte de riesgos")
    sources = [r["source"] for r in metrics.read_run_records(cfg=config)]
    assert sources == [minga.FREE_SOURCE, "repl"]
    assert metrics.route_median_counts(cfg=config) == {"llm": (0.15, 1)}
    assert metrics.EXCLUDED_SOURCES == frozenset({"eval_quality"})  # SOURCE_FILTER de la salud intacto


def test_libre_no_tiene_herramientas_de_escritura(monkeypatch):
    monkeypatch.setattr(config, "MINGA_TOOLS", ["read_file", "write_file", "apply_diff", "commit_change",
                                                 "create_branch", "create_pr_description", "grep_code"], raising=False)
    assert minga.tool_names() == ["read_file", "grep_code"]
    monkeypatch.undo()
    monkeypatch.setattr(base_agent, "build_llm_client", lambda: _Client())
    names = {t["name"] for t in MingaAgent().tools}
    assert names == {"read_file", "list_files", "grep_code", "find_interface", "find_usages", "semantic_search",
                     "list_repos"}
    assert not names & write_tool_names()


def test_libre_cablea_la_traza(world, monkeypatch):
    events: list = []

    class _Trace:
        def event(self, kind, **kw):
            events.append((kind, kw))

    monkeypatch.setattr(trace_log, "open_run", lambda cfg, run_id, announce=None: _Trace())
    _free(world).run("hola")
    kinds = [k for k, _ in events]
    assert kinds[0] == "route" and events[0][1]["router"] == minga.FREE_ROUTER and kinds[-1] == "end"


# ---------------------------------------------------------------------------
# REPL: /modo, barra y pie
# ---------------------------------------------------------------------------


def test_barra_en_guiado_igual_y_en_libre_con_modo_y_gasto():
    kw = dict(project="demo", repo=("motor", "main"), turns=1, session_usd=0.1234, ceiling=5.0, width=200)
    assert shell.toolbar_text(**kw) == f"demo · motor@main · 1 turno · $0.12/$5.00 · {shell.SHORTCUTS}"
    free = shell.toolbar_text(**{**kw, "session_usd": 0.3, "ceiling": 10.0}, mode=minga.MODE_FREE)
    assert free == f"demo · modo libre · motor@main · 1 turno · $0.30/$10.00 · {shell.SHORTCUTS}"


class _ReplOrch:
    def __init__(self):
        self.memory, self.free_memory = [], []
        self.session_usd = self.free_session_usd = 0.0
        self.mode = self.last_mode = minga.MODE_GUIDED
        self.free_budget = budget.BudgetState(ceiling=10.0)
        self.quiet = False
        self.last_run_record = {"cost_usd": 0.0123, "plan": [minga.FREE_AGENT]}
        self.runs: list = []

    def run(self, task, **kw):
        self.runs.append((self.mode, task))
        self.last_mode = self.mode
        return "Respuesta de Minga."

    def _citation_index(self):
        return None


def test_modo_en_el_repl_cambia_y_libre_solo_muestra_pie_de_costo(monkeypatch):
    orch = _ReplOrch()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: orch)
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    monkeypatch.setattr(config, "MEMORIA_ENABLED", False, raising=False)
    checked: list = []
    monkeypatch.setattr(minka_main, "_check_absences", lambda o, r: checked.append(r))
    stdin = "/modo\n/modo turbo\n/modo libre\nhola\n/modo guiado\nanaliza X\nsalir\n"
    result = CliRunner().invoke(minka_main.app, [], input=stdin)
    assert result.exit_code == 0, result.output
    flat = " ".join(result.output.split())
    assert "Modo guiado. Cambia con /modo libre" in flat and "Modo desconocido: turbo." in flat
    assert "Modo libre: conversas con Minga" in flat and "Modo guiado: router y agentes" in flat
    assert orch.runs == [(minga.MODE_FREE, "hola"), (minga.MODE_GUIDED, "analiza X")]
    # 0.4.1: el pie de libre añade el conteo de citas antes del costo
    assert "libre · sin citas · todo es criterio · $0.0123 esta respuesta · $0.00/$10.00 en la sesión libre" in flat
    assert checked == ["Respuesta de Minga."]  # el verificador de ausencias solo corrió en guiado
