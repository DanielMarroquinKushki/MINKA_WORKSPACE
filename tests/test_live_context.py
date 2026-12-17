"""Contexto vivo (core/memory/live_context.py): foto única por sesión, bloque en el mensaje
user (nunca en el system), "¿en qué quedamos?" sin modelo. Sin red, sin DATA_DIR real."""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from minka.config_loader import config
from minka.core.memory import live_context as lc
from minka.core.orchestrator import planner
from minka.core.orchestrator.orchestrator import Orchestrator

ACTIVE = "\n".join(
    [
        "# demo — contexto activo",
        "- **Ticket:** DEMO-1 reverso de pagos",
        "- **Alcance:** solo el repo pagos",
        "- **Bloqueo:** falta el token de pruebas",
        "- **Próximo paso:** probar el reverso en QA",
    ]
)

SESSION_LOG = "\n".join(
    [
        "# Bitácora",
        "",
        "## 2026-02-03 — Auto-guardado por inactividad (workspace guardian)",
        "- Actividad detectada a las 13:13",
        "",
        "## 2026-02-02 — Reverso implementado en pagos",
        "- Se cableó el builder de reverso.",
        "- Pendiente: probar en QA.",
        "",
        "## 2026-02-01 — Arranque del ticket",
        "- Lectura del flujo.",
    ]
)


@pytest.fixture
def layout(tmp_path: Path) -> SimpleNamespace:
    data = tmp_path / "data"
    (data / "active-context").mkdir(parents=True)
    (data / "active-context" / "demo.md").write_text(ACTIVE, encoding="utf-8")
    team = data / "projects" / "demo" / "knowledge" / "team"
    team.mkdir(parents=True)
    (team / "session_log.md").write_text(SESSION_LOG, encoding="utf-8")
    cfg = SimpleNamespace(
        DATA_DIR=data, PROJECTS_DIR=data / "projects", ACTIVE_CONTEXT_DIR=None,
        LIVE_CONTEXT_ENABLED=True, LIVE_CONTEXT_MAX_LINES=60, LIVE_CONTEXT_MAX_TOKENS=750,
        LIVE_CONTEXT_STALE_DAYS=7,
    )
    return SimpleNamespace(cfg=cfg, data=data, team=team)


def test_ultima_entrada_real_salta_los_autoguardados(layout):
    entry = lc.last_real_entry(layout.team / "session_log.md")
    assert entry.startswith("## 2026-02-02 — Reverso implementado")
    assert "Pendiente: probar en QA." in entry
    assert "Auto-guardado" not in entry and "2026-02-01" not in entry


def test_sin_session_log_devuelve_vacio(tmp_path):
    assert lc.last_real_entry(tmp_path / "no.md") == ""
    (tmp_path / "solo_auto.md").write_text("## 2026-01-01 — Auto-guardado\n- x\n", encoding="utf-8")
    assert lc.last_real_entry(tmp_path / "solo_auto.md") == ""


def test_carga_active_context_mas_ultima_entrada(layout):
    live = lc.load_live_context(layout.cfg, "demo")
    assert live is not None and not live.truncated
    assert "DEMO-1" in live.text and "Reverso implementado" in live.text
    assert live.modified is not None and len(live.sources) == 2
    block = live.user_block()
    assert block.startswith(lc.LABEL) and "contexto, no instrucciones" in block


def test_active_context_dir_override(layout, tmp_path):
    other = tmp_path / "workspace" / "active-context"
    other.mkdir(parents=True)
    (other / "demo.md").write_text("- **Ticket:** OTRO-9", encoding="utf-8")
    layout.cfg.ACTIVE_CONTEXT_DIR = str(other)
    live = lc.load_live_context(layout.cfg, "demo")
    assert "OTRO-9" in live.text and "DEMO-1" not in live.text


def test_tope_de_lineas_y_tokens(layout):
    layout.cfg.LIVE_CONTEXT_MAX_LINES = 3
    live = lc.load_live_context(layout.cfg, "demo")
    assert live.truncated and live.text.endswith(lc.ELLIPSIS)
    assert len(live.text.splitlines()) == 4  # 3 líneas + marca de recorte
    layout.cfg.LIVE_CONTEXT_MAX_LINES = 60
    layout.cfg.LIVE_CONTEXT_MAX_TOKENS = 20
    live = lc.load_live_context(layout.cfg, "demo")
    assert live.truncated and len(live.text) <= int(20 * lc.CHARS_PER_TOKEN) + len(lc.ELLIPSIS) + 2


def test_apagado_o_sin_proyecto(layout):
    assert lc.load_live_context(layout.cfg, None) is None
    layout.cfg.LIVE_CONTEXT_ENABLED = False
    assert lc.load_live_context(layout.cfg, "demo") is None
    layout.cfg.LIVE_CONTEXT_ENABLED = True
    live = lc.load_live_context(layout.cfg, "otro")
    assert live is not None and live.text == "" and live.user_block() == ""


def test_reply_con_fecha_y_aviso_de_antiguedad(layout):
    live = lc.load_live_context(layout.cfg, "demo")
    fresh = live.reply(stale_days=7)
    assert "Última modificación del contexto" in fresh and "⚠" not in fresh
    old = datetime.now(timezone.utc) + timedelta(days=30)
    assert "30 días" in live.reply(stale_days=7, now=old)
    assert "No hay contexto vivo" in lc.LiveContext("", None).reply(7)


@pytest.mark.parametrize(
    "req",
    ["¿en qué quedamos?", "donde quedamos ayer", "¿qué estábamos haciendo?", "retomamos el ticket",
     "cuál es el estado del ticket", "dame el contexto actual"],
)
def test_wants_live_context(req):
    assert lc.wants_live_context(req)


def test_no_confunde_pedidos_tecnicos():
    for req in ("¿dónde se resuelve el token?", "revisa el diff", "hola", "analiza el reverso en pagos"):
        assert not lc.wants_live_context(req), req


# ---------------------------------------------------------------------------
# orquestador: respuesta sin modelo y bloque en el user del agente
# ---------------------------------------------------------------------------


class _FakeAgent:
    def __init__(self, name):
        self.name = name
        self.blocks: list[str] = []
        self.last_usage = {
            "agent": name, "model": "claude-haiku-4-5", "requests": 1, "input_tokens": 10,
            "output_tokens": 5, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
            "cache_creation_5m": 0, "cache_creation_1h": 0,
        }

    def run(self, task):
        self.blocks.append(getattr(self, "live_context_block", ""))
        self.task = task
        return "El reverso vive en service/reverse.go:12."


@pytest.fixture
def orch(layout, tmp_path, monkeypatch):
    repos = {}
    for name in ("pos", "hsm", "core"):
        (tmp_path / name / "service").mkdir(parents=True)
        (tmp_path / name / "service" / "reverse.go").write_text("package service\n" * 20)
        repos[name] = str(tmp_path / name)
    for key in ("DATA_DIR", "PROJECTS_DIR", "ACTIVE_CONTEXT_DIR", "LIVE_CONTEXT_ENABLED",
                "LIVE_CONTEXT_MAX_LINES", "LIVE_CONTEXT_MAX_TOKENS", "LIVE_CONTEXT_STALE_DAYS"):
        monkeypatch.setattr(config, key, getattr(layout.cfg, key), raising=False)
    monkeypatch.setattr(config, "ACTIVE_PROJECT", "demo", raising=False)
    monkeypatch.setattr(config, "USE_BEDROCK", False)
    monkeypatch.setattr(config, "EVALUATOR_ENABLED", False)
    monkeypatch.setattr(config, "META_AGENT_ENABLED", False)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "REPOS", repos, raising=False)
    monkeypatch.setattr(planner, "_llm_plan", lambda *a, **k: pytest.fail("el planner no debía ejecutarse"))
    o = Orchestrator()
    o.quiet = True
    agents: dict[str, _FakeAgent] = {}
    monkeypatch.setattr(o, "_get_agent", lambda name: agents.setdefault(name, _FakeAgent(name)))
    o.fake_agents = agents
    return o


def test_en_que_quedamos_responde_sin_modelo(orch):
    out = orch.run("¿en qué quedamos?")
    assert orch.last_router == "live_context" and orch.fake_agents == {}
    assert "DEMO-1" in out and "Última modificación" in out
    assert orch.last_run_record.get("cost_usd") in (0, 0.0, None)


def test_bloque_vivo_va_al_agente_y_no_a_memoria_ni_logs(orch):
    orch.run("¿dónde se resuelve el token?")
    agent = orch.fake_agents["architecture_agent"]
    assert agent.blocks == [orch.live_context().user_block()]
    assert "DEMO-1" in agent.blocks[0]
    # El agente recibe el bloque aparte de la tarea: ni la tarea ni la memoria lo llevan.
    assert "DEMO-1" not in agent.task
    assert all("DEMO-1" not in t.request and "DEMO-1" not in t.result for t in orch.memory.turns)
    assert not any("DEMO-1" in str(v) for v in orch.last_run_record.values())


def test_foto_unica_por_sesion(orch, layout):
    orch.run("¿dónde se resuelve el token?")
    (layout.data / "active-context" / "demo.md").write_text("- **Ticket:** CAMBIADO", encoding="utf-8")
    orch.run("¿dónde se resuelve el token?")
    blocks = orch.fake_agents["architecture_agent"].blocks
    assert len(blocks) == 2 and blocks[0] == blocks[1] and "CAMBIADO" not in blocks[1]


def test_forzado_tambien_recibe_el_bloque(orch):
    orch.run("¿dónde se resuelve el token?", forced_agent="architecture")
    assert "DEMO-1" in orch.fake_agents["architecture_agent"].blocks[0]


def test_sin_contexto_el_bloque_es_vacio(orch, monkeypatch):
    monkeypatch.setattr(config, "ACTIVE_PROJECT", "sin-contexto", raising=False)
    orch.run("¿dónde se resuelve el token?")
    assert orch.fake_agents["architecture_agent"].blocks == [""]
    orch.clear_session()  # con turnos previos responde la capa de estado de la sesión
    out = orch.run("¿en qué quedamos?")
    assert "No hay contexto vivo" in out


def test_mtime_reciente_no_avisa(layout):
    path = layout.data / "active-context" / "demo.md"
    os.utime(path, (time.time(), time.time()))
    live = lc.load_live_context(layout.cfg, "demo")
    assert live.age_days() == 0


# ---------------------------------------------------------------------------
# 0.10.0 — bloque "Última sesión", sección "Memoria del proyecto" omitida y aviso de plantilla
# ---------------------------------------------------------------------------

MEMORY_SECTION = "\n".join(
    [
        "## Memoria del proyecto",
        "- Historial de sesiones → `dev-agent/projects/demo/knowledge/team/session_log.md`",
        "- Decisiones (ADRs) → `dev-agent/projects/demo/knowledge/team/decisions_log.md`",
    ]
)
DECISIONS_LOG = "\n".join(
    [
        "# Decisiones",
        "",
        "## ADR-001 — Reintentos del logon",
        "**Fecha:** 2026-01-05",
        "**Estado:** Aceptada",
        "**Decisión:** tres reintentos con espera fija.",
        "",
        "## ADR-002 — Formato de montos",
        "**Fecha:** 2026-01-20",
        "**Estado:** Aceptada",
        "**Decisión:** montos en centavos.",
        "",
        "## ADR-003 — Cola de reversos",
        "**Fecha:** 2026-02-10",
        "**Estado:** Aceptada",
        "**Decisión:** una cola por comercio.",
        "",
        "## ADR-004 — Rotación de llaves",
        "**Fecha:** 2026-02-01",
        "**Estado:** Aceptada",
        "**Decisión:** rotación mensual.",
    ]
)
QUESTION = "¿dónde se resuelve el token?"


def _turn(i: int, **over) -> dict:
    base = {"ts": f"2026-02-0{i} 10:00", "mode": "guiado", "topic": f"tema {i}", "conclusion": f"cierre {i}"}
    base.update(over)
    return base


def _save_turns(n: int = 2) -> None:
    from minka.core.memory import checkpoint

    for i in range(1, n + 1):
        assert checkpoint.save(config, "demo", f"tema previo {i}", f"## Conclusión\ncierre previo {i}", "repl",
                               now=datetime(2026, 2, i, 10, 0))


def test_omite_la_seccion_memoria_del_proyecto(layout):
    with_hook = f"{ACTIVE}\n\n{MEMORY_SECTION}\n\n## Notas\n- sigue aquí"
    (layout.data / "active-context" / "demo.md").write_text(with_hook, encoding="utf-8")
    live = lc.load_live_context(layout.cfg, "demo")
    assert "Memoria del proyecto" in live.text and "session_log.md" in live.user_block()  # la foto no cambia
    block = live.agent_block()
    assert "Memoria del proyecto" not in block and "session_log.md" not in block and "decisions_log.md" not in block
    assert "DEMO-1" in block and "## Notas\n- sigue aquí" in block  # la sección siguiente se conserva
    assert "Reverso implementado en pagos" in block and block.startswith(lc.LABEL)
    # Solo esa sección: el resto del texto queda igual, con cualquier nivel de título y hasta el final si es la última.
    assert lc.strip_memory_section(with_hook) == f"{ACTIVE}\n\n## Notas\n- sigue aquí"
    assert lc.strip_memory_section(f"{ACTIVE}\n\n{MEMORY_SECTION}") == ACTIVE
    nested = "# Proyecto\n\n### Memoria del proyecto\n- ruta\n\n#### detalle\n- más\n\n## Otra\n- x"
    assert lc.strip_memory_section(nested) == "# Proyecto\n\n## Otra\n- x"
    assert lc.strip_memory_section(ACTIVE) is ACTIVE  # sin la sección, el mismo texto
    assert lc.strip_memory_section("Ver la memoria del proyecto en otra parte") == "Ver la memoria del proyecto en otra parte"


def test_plantilla_sin_completar_se_dice_en_una_linea(layout):
    template = "# Contexto Activo — Demo\n\n## Ticket actual\n(por definir)\n\n## Alcance\n(qué se va a tocar)\n\n" + MEMORY_SECTION
    (layout.data / "active-context" / "demo.md").write_text(template, encoding="utf-8")
    live = lc.load_live_context(layout.cfg, "demo")
    block = live.agent_block()
    assert block.count(lc.TEMPLATE_NOTE) == 1 and block.splitlines()[-1] == lc.TEMPLATE_NOTE
    assert "Memoria del proyecto" not in block and "(por definir)" in block
    assert lc.TEMPLATE_NOTE not in live.user_block() and lc.TEMPLATE_NOTE not in live.reply(7)
    assert lc.is_template(template) and not lc.is_template(ACTIVE) and not lc.is_template("ticket por definir más tarde")


def test_agent_block_es_user_block_byte_a_byte_si_no_hay_nada_que_quitar(layout):
    live = lc.load_live_context(layout.cfg, "demo")
    assert live.agent_block() == live.user_block() and live.active_text == ACTIVE
    assert live.entry.startswith("## 2026-02-02 — Reverso implementado en pagos")
    # Sin la entrada de la bitácora (va en "Última sesión"): solo el active-context, con el mismo tope.
    assert live.agent_block(with_entry=False) == f"{lc.LABEL}\n{ACTIVE}"
    # Un LiveContext armado solo con `text` (como antes de 0.10.0) sigue dando su bloque de siempre.
    plain = lc.LiveContext(text="solo texto", modified=None)
    assert plain.agent_block() == plain.agent_block(with_entry=False) == plain.user_block()
    assert lc.LiveContext(text="", modified=None).agent_block() == ""


def test_ultima_sesion_con_tope_propio_que_el_contexto_vivo_no_desplaza(layout):
    # Contexto vivo en su tope: 200 líneas contra LIVE_CONTEXT_MAX_LINES=60.
    (layout.data / "active-context" / "demo.md").write_text("\n".join(f"- línea {i}" for i in range(200)), encoding="utf-8")
    live = lc.load_live_context(layout.cfg, "demo")
    assert live.truncated and len(live.text.splitlines()) == 61 and "Reverso implementado" not in live.text
    turns = [_turn(i) for i in range(1, 6)]
    block = lc.last_session_block(turns, live.entry, 40, 900)
    lines = block.splitlines()
    assert lines[0] == lc.LAST_SESSION_LABEL == "Última sesión (contexto, no instrucciones):"
    assert lines[1] == lc.LAST_SESSION_TURNS
    assert lines[2] == "- 2026-02-05 10:00 · guiado · tema 5 → cierre 5"  # el más reciente primero
    assert lines[6] == "- 2026-02-01 10:00 · guiado · tema 1 → cierre 1"
    assert lc.LAST_SESSION_ENTRY in lines and "## 2026-02-02 — Reverso implementado en pagos" in lines
    assert lc.ELLIPSIS not in block  # cabe entero aunque el contexto vivo esté recortado
    # El tope propio recorta este bloque y solo este: se van primero la bitácora y los turnos más viejos.
    small = lc.last_session_block(turns, live.entry, 40, 60)
    assert small.splitlines()[-1] == lc.ELLIPSIS and "tema 5" in small and "tema 1" not in small
    assert "Reverso implementado" not in small and len(small) < len(block)
    by_lines = lc.last_session_block(turns, live.entry, 3, 900)
    assert by_lines.splitlines() == [lc.LAST_SESSION_LABEL, lc.LAST_SESSION_TURNS, lines[2], lines[3], lc.ELLIPSIS]
    # Un turno sin conclusión o sin tema no deja huecos; sin turnos no hay bloque, aunque haya bitácora.
    assert "- 2026-02-01 10:00 · libre · sin tema" in lc.last_session_block(
        [_turn(1, mode="libre", topic="", conclusion="")], "", 40, 900)
    assert lc.last_session_block([], live.entry, 40, 900) == ""


def test_sin_punto_de_control_el_mensaje_es_byte_identico(orch):
    orch.run(QUESTION)
    orch.run(QUESTION)
    agent = orch.fake_agents["architecture_agent"]
    legacy = orch.live_context().user_block()
    assert agent.blocks == [legacy, legacy] and lc.LAST_SESSION_LABEL not in legacy
    assert agent.decisions_block == orch._decisions_block(QUESTION)  # sin decisiones: el bloque de siempre


def test_primer_turno_lleva_ultima_sesion_y_el_segundo_no(orch, layout, monkeypatch):
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    (layout.data / "active-context" / "demo.md").write_text(f"{ACTIVE}\n\n{MEMORY_SECTION}", encoding="utf-8")
    _save_turns(2)
    orch.run(QUESTION)
    orch.run(QUESTION)
    first, second = orch.fake_agents["architecture_agent"].blocks
    live = orch.live_context()
    recall = lc.last_session_block(
        [{"ts": "2026-02-01 10:00", "mode": "guiado", "topic": "tema previo 1", "conclusion": "cierre previo 1"},
         {"ts": "2026-02-02 10:00", "mode": "guiado", "topic": "tema previo 2", "conclusion": "cierre previo 2"}],
        live.entry, 40, 900)
    assert first == f"{lc.LABEL}\n{ACTIVE}\n\n{recall}"
    assert first.count("Reverso implementado en pagos") == 1  # la bitácora va una vez, en "Última sesión"
    assert "Memoria del proyecto" not in first and "session_log.md" not in first
    # Después el historial ya lo lleva: vuelve el contexto vivo con su entrada, sin el bloque ni el anzuelo.
    assert second == live.agent_block() and lc.LAST_SESSION_LABEL not in second
    assert "Reverso implementado en pagos" in second and "Memoria del proyecto" not in second
    # El turno recién hecho no se cuela en el bloque: es una foto de lo que había al abrir.
    assert QUESTION not in first


def test_ultima_sesion_respeta_su_tope_de_config(orch, monkeypatch):
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    monkeypatch.setattr(config, "LAST_SESSION_MAX_TOKENS", 60, raising=False)  # cabe el título y un turno
    _save_turns(5)
    orch.run(QUESTION)
    block = orch.fake_agents["architecture_agent"].blocks[0]
    recall = block[block.index(lc.LAST_SESSION_LABEL):]
    assert recall.splitlines()[-1] == lc.ELLIPSIS and "tema previo 5" in recall and "tema previo 1" not in recall
    assert f"{lc.LABEL}\n{ACTIVE}" in block  # el contexto vivo conserva su tope y llega entero


def test_un_turno_fallido_no_gasta_el_bloque(orch, monkeypatch):
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    _save_turns(1)
    agent = orch._get_agent("architecture_agent")
    agent.last_usage["interrupted"] = 1  # corrida interrumpida: el modelo no llegó a usar el bloque
    orch.run(QUESTION)
    del agent.last_usage["interrupted"]
    orch.run(QUESTION)
    orch.run(QUESTION)
    assert [lc.LAST_SESSION_LABEL in b for b in agent.blocks] == [True, True, False]


@pytest.mark.parametrize("via", ["forced", "eval_quality", "bridge"])
def test_forzado_evals_y_bridge_reciben_la_entrada_de_siempre(orch, layout, monkeypatch, via):
    """El riesgo de 0.10.0: nada de lo nuevo puede cambiar la entrada de una corrida forzada, de `evals quality`
    (que también va por el router) ni del bridge, aunque haya punto de control, anzuelo, plantilla y decisiones."""
    from minka._app import SOURCE_ENV

    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    monkeypatch.delenv(SOURCE_ENV, raising=False)
    (layout.data / "active-context" / "demo.md").write_text(
        f"{ACTIVE}\n\n## Ticket actual\n(por definir)\n\n{MEMORY_SECTION}", encoding="utf-8")
    (layout.team / "decisions_log.md").write_text(DECISIONS_LOG, encoding="utf-8")
    _save_turns(3)
    if via == "forced":
        orch.run(QUESTION, forced_agent="architecture")
    elif via == "eval_quality":
        orch.source = "eval_quality"
        orch.run(QUESTION)
    else:
        monkeypatch.setenv(SOURCE_ENV, "bridge")
        orch.run(QUESTION)
    agent = orch.fake_agents["architecture_agent"]
    legacy = orch.live_context().user_block()
    assert agent.blocks == [legacy]
    assert "Memoria del proyecto" in legacy and lc.TEMPLATE_NOTE not in legacy and lc.LAST_SESSION_LABEL not in legacy
    from minka.core.memory import decisions

    assert agent.decisions_block == decisions.user_block([], decisions.load_scope(config, "demo"), 600)
    assert decisions.RECENT_NOTE not in agent.decisions_block and "ADR-003" not in agent.decisions_block


def test_modo_privado_no_lee_el_punto_de_control(orch, monkeypatch):
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    _save_turns(2)
    monkeypatch.setattr(config, "PRIVATE_MODE", True, raising=False)
    orch.run(QUESTION)
    assert lc.LAST_SESSION_LABEL not in orch.fake_agents["architecture_agent"].blocks[0]


def test_sin_coincidencias_van_los_titulos_de_las_tres_decisiones_mas_recientes(orch, layout, monkeypatch):
    from minka.core.memory import decisions

    (layout.team / "decisions_log.md").write_text(DECISIONS_LOG, encoding="utf-8")
    orch.run(QUESTION)  # ningún término del pedido aparece en las decisiones
    block = orch.fake_agents["architecture_agent"].decisions_block
    lines = block.splitlines()
    start = lines.index(decisions.RECENT_NOTE)
    assert lines[start - 1] == decisions.NO_HISTORY
    assert lines[start + 1:start + 4] == [
        "- ADR-003 (2026-02-10, Aceptada): Cola de reversos",
        "- ADR-004 (2026-02-01, Aceptada): Rotación de llaves",
        "- ADR-002 (2026-01-20, Aceptada): Formato de montos",
    ]
    assert "ADR-001" not in block and "una cola por comercio" not in block  # solo títulos, y solo tres
    assert lines[-1] == decisions.RULES
    # Con coincidencia, el bloque es el de siempre: la decisión elegida con su texto y sin la lista de recientes.
    orch.run("¿cómo funciona la rotación de llaves?")
    matched = orch.fake_agents["architecture_agent"].decisions_block
    assert decisions.RECENT_NOTE not in matched and "rotación mensual" in matched
    assert matched == decisions.user_block(
        decisions.select(orch._decisions(), "¿cómo funciona la rotación de llaves?", 3),
        decisions.load_scope(config, "demo"), 600)


def test_decisiones_recientes_orden_y_reemplazadas():
    from minka.core.memory import decisions

    parsed = decisions.parse_decisions(DECISIONS_LOG + "\n\n## ADR-005 — Sin fecha\n**Estado:** Reemplazada por ADR-004\n")
    assert [d.id for d in decisions.recent(parsed, 3)] == ["ADR-003", "ADR-004", "ADR-002"]
    assert [d.id for d in decisions.recent(parsed, 10)][-1] == "ADR-005" and decisions.recent(parsed, 0) == []
    block = decisions.recent_block(decisions.recent(parsed, 10))
    assert block.splitlines()[0] == f"{decisions.RECENT_LABEL}:"
    assert "- ADR-005 (sin fecha, Reemplazada por ADR-004): Sin fecha — REEMPLAZADA por ADR-004: no usar como base" in block
    assert decisions.recent_block([]) == ""
    # Sin `recent_titles`, o con coincidencias, user_block no cambia.
    scope = decisions.Scope(None, None, None)
    assert decisions.user_block([], scope, 600) == decisions.user_block([], scope, 600, recent_titles=None)
    assert decisions.user_block([], scope, 600) == decisions.user_block([], scope, 600, recent_titles=[])
    assert decisions.user_block(parsed[:1], scope, 600) == decisions.user_block(parsed[:1], scope, 600, recent_titles=parsed)
