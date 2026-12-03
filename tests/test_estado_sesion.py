"""0.2.31 — respuesta fija "estado de la sesión" (router.state_reply): en render, resumen del contexto guardado vía
core/ayuda.py y redactado para pantalla; en crudo, byte-idéntica. Proyecto SINTÉTICO (serial, BIN y trace falsos)."""

from __future__ import annotations

import pytest

from minka._app import APP_NAME
from minka.config_loader import config
from minka.core.orchestrator import router

SERIAL, BIN, TRACE = "Z9Y8X7W6V5U4T", "412345", "123456"
ACTIVE = (
    "# Contexto Activo — demo\n*Ticket: DEMO-1*\n\n## Ticket actual\nAlgo.\n\n## Próximo paso\n"
    f"1. Compra de 300 con el datáfono `{SERIAL}` (trace {TRACE}).\n2. Registrar el BIN {BIN} en producción.\n\n## Bloqueos\n- Ninguno.\n"
)
SESSION_LOG = "# Session Log\n\n---\n\n## 2026-12-02 — Auditoría aplicada\n\nTexto.\n\n---\n\n## 2026-11-25 — Otra\n\nx\n"
TURNS = [{"request": f"¿dónde se usa el serial {SERIAL}?", "agents": ["architecture_agent"]}]
RAW_HEAD = f"No tengo contexto del proyecto cargado (eso vive fuera de {APP_NAME})."


@pytest.fixture
def proyecto(tmp_path, monkeypatch):
    base = tmp_path / "data"
    proj = base / "projects" / "demo"
    (proj / "knowledge" / "extracted").mkdir(parents=True)
    (proj / "knowledge" / "team").mkdir()
    (proj / "knowledge" / "extracted" / "architecture.md").write_text("## Tokens\nx\n")
    (proj / "knowledge" / "team" / "session_log.md").write_text(SESSION_LOG)
    (base / "active-context").mkdir()
    (base / "active-context" / "demo.md").write_text(ACTIVE)
    for key, value in (("DATA_DIR", base), ("PROJECTS_DIR", base / "projects"), ("ACTIVE_CONTEXT_DIR", base / "active-context"),
                       ("ACTIVE_PROJECT", "demo"), ("PRIVATE_MODE", False), ("RENDER_ACTIVE", False),
                       ("LIVE_CONTEXT_ENABLED", True)):
        monkeypatch.setattr(config, key, value, raising=False)
    return base


def test_render_con_contexto_fecha_y_proximo_paso_redactados(proyecto):
    out = router.state_reply("¿qué hicimos?", [], render=True)
    lines = out.splitlines()
    assert lines[0] == router.STATE_HEAD_RENDER
    assert lines[1] == "  Última sesión registrada: 2026-12-02"
    assert lines[2] == "  Próximo paso:" and lines[3].startswith("    1. Compra de 300 con el datáfono")
    assert lines[-1] == "En esta sesión no hay turnos todavía: pídeme una tarea concreta."
    for valor in (SERIAL, BIN, TRACE):
        assert valor not in out, valor
    assert "[REDACTED:SERIAL]" in out and "BIN [REDACTED:BIN]" in out and "trace [REDACTED:TRACE]" in out
    assert "No tengo contexto" not in out and "**" not in out
    con_turnos = router.state_reply("resumen de la sesión", TURNS, render=True)
    assert "En esta sesión:" in con_turnos and "1. ¿dónde se usa el serial [REDACTED:SERIAL]? → architecture" in con_turnos
    assert SERIAL not in con_turnos


def test_render_sin_contexto_sugiere_knowledge_init(proyecto, monkeypatch):
    monkeypatch.setattr(config, "ACTIVE_PROJECT", "vacio", raising=False)
    out = router.state_reply("¿qué hemos hecho?", [], render=True)
    assert out.splitlines()[0] == (
        f"{router.STATE_NO_MODEL}; no hay contexto guardado para vacio: empieza con `{APP_NAME} knowledge init --project vacio`."
    )
    assert out.endswith("pídeme una tarea concreta.")
    monkeypatch.setattr(config, "ACTIVE_PROJECT", None, raising=False)
    assert "no hay proyecto activo ni contexto guardado" in router.state_reply("¿dónde quedamos?", [], render=True)


def test_render_en_modo_privado_no_lee_nada(proyecto, monkeypatch):
    monkeypatch.setattr(config, "PRIVATE_MODE", True, raising=False)
    out = router.state_reply("¿qué hicimos?", TURNS, render=True)
    assert out.splitlines()[0] == f"{router.STATE_NO_MODEL}; modo privado (MINKA_PRIVATE=1): no se lee el contexto guardado."
    assert "2026-12-02" not in out and "Próximo paso" not in out and "Compra de 300" not in out
    assert "En esta sesión:" in out and SERIAL not in out


def test_modo_crudo_byte_identico(proyecto, monkeypatch):
    sin_turnos = router.state_reply("¿qué hicimos?", [], render=False)
    assert sin_turnos == f"{RAW_HEAD} En esta sesión no hay turnos todavía: pídeme una tarea concreta."
    con_turnos = router.state_reply("¿qué hicimos?", TURNS, render=False)
    assert con_turnos == f"{RAW_HEAD} En esta sesión:\n  1. ¿dónde se usa el serial {SERIAL}? → architecture"
    # Sin `render` explícito manda config.RENDER_ACTIVE (False en crudo, plain, --quiet, --json-out y bridge).
    assert router.state_reply("¿qué hicimos?", [], render=None) == sin_turnos
    monkeypatch.setattr(config, "RENDER_ACTIVE", True, raising=False)
    assert router.state_reply("¿qué hicimos?", []).startswith(router.STATE_HEAD_RENDER)
    assert router.state_reply("analiza el gateway", [], render=True) is None  # las reglas de enrutamiento no cambian
    decision = router.local_decision("¿qué hicimos?", [], ("architecture_agent",), {})
    assert decision.router == "state" and decision.reply.startswith(router.STATE_HEAD_RENDER)


def test_main_fija_render_active_segun_should_render(monkeypatch):
    from minka import main as minka_main
    from minka.core import render

    seen = {}
    monkeypatch.setattr(render, "should_render", lambda **kw: seen.update(kw) or False)
    monkeypatch.setattr(config, "RENDER_ACTIVE", True, raising=False)
    # El flag se fija en la misma línea de main donde se fijan QUIET y PROGRESS_ENABLED (ver src).
    src = open(minka_main.__file__, encoding="utf-8").read()
    assert "config.RENDER_ACTIVE = render.should_render(quiet=quiet, json_out=json_out is not None, plain=plain)" in src
