"""REPORT_VIA_AGENT (0.2.13): un pedido de reporte/informe/resumen ejecutivo lo atiende architecture con perfil
decisión (sustitución en router.apply_hard_rules); "documenta" sigue en report_agent; --agent report no cambia;
True restaura el comportamiento anterior; la guarda "report exige pedir un reporte" sigue. Sin red ni modelo."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from minka.config_loader import config
from minka.core.orchestrator import planner, router
from minka.core.orchestrator import response_profile as rp
from minka.core.orchestrator.orchestrator import Orchestrator

ARCH, REPORT = "architecture_agent", "report_agent"
NOTICE = "reporte vía architecture (REPORT_VIA_AGENT=False)"


class _FakeAgent:
    def __init__(self, name):
        self.name, self.profiles = name, []
        self.last_usage = {"agent": name, "model": "claude-haiku-4-5", "requests": 1, "input_tokens": 1, "output_tokens": 1,
                           "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}

    def run(self, task):
        self.profiles.append(getattr(self, "response_profile", None))
        return f"resultado útil y suficientemente largo de {self.name} sobre el flujo pedido"


@pytest.fixture
def harness(monkeypatch, tmp_path):
    for key, value in (("USE_BEDROCK", False), ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False),
                       ("OUTPUT_DIR", tmp_path / "out"), ("REPOS", {"pagos": str(tmp_path / "pagos")}),
                       ("PROJECTS_DIR", tmp_path / "projects"), ("REPORT_VIA_AGENT", False)):
        monkeypatch.setattr(config, key, value, raising=False)
    state = SimpleNamespace(llm_plan=[REPORT], ran=[], lines=[], agents={})
    monkeypatch.setattr(planner, "_llm_plan", lambda task, context="": planner.LLMPlan(
        [{"agent": a, "task": f"paso para {a}"} for a in state.llm_plan]))
    monkeypatch.setattr(router.git_tools, "has_pending_changes", lambda path: None)
    orch = Orchestrator()
    orch.quiet = False

    def get_agent(name):
        state.ran.append(name)
        return state.agents.setdefault(name, _FakeAgent(name))

    monkeypatch.setattr(orch, "_get_agent", get_agent)
    monkeypatch.setattr(orch, "_stderr", SimpleNamespace(print=lambda text, **kw: state.lines.append(text)))
    state.orch = orch
    return state


def test_genera_un_reporte_va_a_architecture_con_perfil_decision(harness):
    harness.orch.run("genera un reporte del flujo de compra")
    assert harness.ran == [ARCH] and harness.orch.last_plan == [ARCH]
    assert harness.agents[ARCH].profiles == [rp.PROFILE_DECISION] and harness.orch.last_profile == rp.PROFILE_DECISION
    assert harness.orch.last_router == "llm" and harness.orch.last_confidence != "baja"
    assert any(NOTICE in line and "→ architecture" in line for line in harness.lines), harness.lines


def test_plan_architecture_mas_report_colapsa_en_uno_con_decision(harness):
    harness.llm_plan = [ARCH, REPORT]
    harness.orch.run("¿dónde se valida el token? después genera un informe")
    assert harness.ran == [ARCH] and harness.agents[ARCH].profiles == [rp.PROFILE_DECISION]
    assert any(NOTICE in line for line in harness.lines)


def test_agent_report_forzado_no_cambia(harness):
    harness.orch.run("genera un reporte del flujo de compra", forced_agent="report")
    assert harness.ran == [REPORT] and harness.orch.last_router == "forced"
    assert harness.agents[REPORT].profiles == [rp.PROFILE_REPORT]


def test_report_via_agent_true_restaura(harness, monkeypatch):
    monkeypatch.setattr(config, "REPORT_VIA_AGENT", True, raising=False)
    harness.llm_plan = [ARCH, REPORT]
    harness.orch.run("genera un reporte del flujo de compra")
    assert harness.ran == [ARCH, REPORT] and harness.agents[REPORT].profiles == [rp.PROFILE_DECISION]
    assert not any(NOTICE in line for line in harness.lines)


def test_documenta_sigue_en_report_agent(harness):
    harness.orch.run("documenta el flujo de compra")
    assert harness.ran == [REPORT] and harness.agents[REPORT].profiles == [rp.PROFILE_REPORT]
    assert not any(NOTICE in line for line in harness.lines)


def test_guarda_report_exige_pedir_un_reporte_sigue(harness):
    harness.orch.run("resume qué cubre el módulo de pagos")
    assert harness.ran == [ARCH] and harness.agents[ARCH].profiles == [rp.PROFILE_EXPLORE]  # sin perfil de reporte
    assert any("report exige pedir un reporte o un resultado previo → paso eliminado" in line for line in harness.lines)
    assert harness.orch.last_confidence == "baja"


def test_apply_hard_rules_sustituye_y_transfiere_el_perfil(monkeypatch):
    monkeypatch.setattr(config, "REPORT_VIA_AGENT", False, raising=False)
    steps = [{"agent": ARCH, "task": "a"}, {"agent": REPORT, "task": "r"}]
    out, notices = router.apply_hard_rules(steps, "genera un resumen ejecutivo", has_prev_result=False)
    assert out == [{"agent": ARCH, "task": "a", "profile": "decision"}] and notices == [NOTICE]
    out, notices = router.apply_hard_rules([{"agent": REPORT, "task": "r"}], "informe del módulo", has_prev_result=True)
    assert out == [{"agent": ARCH, "task": "r", "profile": "decision"}]
    # con resultado previo pero sin pedir reporte: se conserva report_agent (no es reporte/informe/resumen ejecutivo)
    out, notices = router.apply_hard_rules([{"agent": REPORT, "task": "r"}], "minuta de lo anterior", has_prev_result=True)
    assert out == [{"agent": REPORT, "task": "r"}] and notices == []
    monkeypatch.setattr(config, "REPORT_VIA_AGENT", True, raising=False)
    out, notices = router.apply_hard_rules(steps, "genera un reporte", has_prev_result=False)
    assert [s["agent"] for s in out] == [ARCH, REPORT] and notices == [] and "profile" not in out[1]
    assert router.asks_report("documenta X") and not router.report_via_architecture("documenta X")
