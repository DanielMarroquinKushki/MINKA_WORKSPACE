"""0.3.1 — punto de control por proyecto (core/memory/checkpoint.py) y aviso "↩ Retomando la sesión" al abrir el REPL
en modo render. Modelo simulado ($0.00), datos sintéticos, OUTPUT_DIR temporal."""

from __future__ import annotations

import json
import os
import stat
from datetime import datetime
from types import SimpleNamespace

from prompt_toolkit.input import create_pipe_input
from typer.testing import CliRunner

from minka import main as minka_main
from minka._app import SOURCE_ENV
from minka.config_loader import config
from minka.core import ayuda, baseline, shell
from minka.core.memory import checkpoint
from minka.core.orchestrator import planner
from minka.core.orchestrator.orchestrator import Orchestrator
from test_repl_input import ENTER, _Orch
from test_shell_nivel2 import _reader

AWS_KEY = "AKIA" + "R" * 16
PAN = "4111" + "1111" * 3  # Luhn válido (tarjeta de prueba pública)
NOW = datetime(2026, 12, 8, 9, 30)
RESULT = f"## Conclusión\nEl token se resuelve en el gateway; la llave {AWS_KEY} no debe quedar.\n\n## Hallazgos\n- x"


def _cfg(tmp_path, monkeypatch, project="demo"):
    for key, value in (("OUTPUT_DIR", tmp_path / "out"), ("ACTIVE_PROJECT", project), ("PRIVATE_MODE", False),
                       ("SECRET_REDACTION_ENABLED", True)):
        monkeypatch.setattr(config, key, value, raising=False)


def _orch(tmp_path, monkeypatch, result=RESULT):
    for key, value in (("USE_BEDROCK", False), ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False),
                       ("CITATION_CHECK_ENABLED", False), ("REPOS", {}), ("SESSION_MAX_USD", 100.0),
                       ("PLANNER_SKIP_INFO", False)):
        monkeypatch.setattr(config, key, value, raising=False)
    monkeypatch.delenv(SOURCE_ENV, raising=False)
    monkeypatch.setattr(planner, "_llm_plan", lambda task, context="": planner.LLMPlan(
        [{"agent": "architecture_agent", "task": task}], None, None, 0, None))
    fake = SimpleNamespace(name="architecture_agent", last_usage={"agent": "architecture_agent", "requests": 0},
                           run=lambda task: result)
    o = Orchestrator()
    o.source = "repl"
    o.route_medians_fn = lambda: {}
    monkeypatch.setattr(o, "_get_agent", lambda name: fake)
    monkeypatch.setattr(o, "_stderr", SimpleNamespace(print=lambda *a, **k: None))
    return o


# ---------------------------------------------------------------------------
# escritura
# ---------------------------------------------------------------------------


def test_turno_con_llave_y_pan_el_punto_de_control_en_disco_no_los_contiene(tmp_path, monkeypatch):
    _cfg(tmp_path, monkeypatch)
    o = _orch(tmp_path, monkeypatch)
    o.run(f"analiza el flujo de pagos y genera un reporte de riesgos con pan {PAN} y llave {AWS_KEY}")
    path = checkpoint.path_for(config, "demo")
    raw = path.read_text(encoding="utf-8")
    assert AWS_KEY not in raw and PAN not in raw and AWS_KEY[:8] not in raw
    assert "[REDACTED:PAN]" in raw and "[REDACTED:AWS_ACCESS_KEY]" in raw
    data = json.loads(raw)
    assert data["project"] == "demo" and data["topic"].startswith("analiza el flujo de pagos")
    assert data["conclusion"].startswith("El token se resuelve en el gateway")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600 and stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700


def test_el_recorte_nunca_deja_medio_secreto(tmp_path, monkeypatch):
    _cfg(tmp_path, monkeypatch)
    request = "x" * (checkpoint.TOPIC_CHARS - 10) + f" {AWS_KEY} fin"
    assert checkpoint.save(config, "demo", request, "Respuesta.", "repl", now=NOW)
    raw = checkpoint.path_for(config, "demo").read_text(encoding="utf-8")
    assert "AKIA" not in raw and "RRRR" not in raw


def test_el_recorte_del_aviso_no_parte_un_marcador_de_redaccion():
    topic = "y" * (checkpoint.NOTICE_TOPIC_CHARS - 15) + f" {AWS_KEY}"
    line = checkpoint.notice_line({"ts": "2026-12-08 09:30", "topic": topic})
    assert "[REDACTED:AWS" not in line and "AKIA" not in line and f"{'y' * 5}… · /ayuda para el detalle" in line


def test_no_escriben_bridge_evals_privado_ni_turnos_sin_agente(tmp_path, monkeypatch):
    _cfg(tmp_path, monkeypatch)
    assert not checkpoint.save(config, "demo", "p", "r", "bridge")
    assert not checkpoint.save(config, "demo", "p", "r", "eval_quality")
    assert not checkpoint.save(config, None, "p", "r", "repl")
    monkeypatch.setattr(config, "PRIVATE_MODE", True, raising=False)
    assert not checkpoint.save(config, "demo", "p", "r", "repl")
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    o = _orch(tmp_path, monkeypatch)
    o.run("hola")  # capa de $0: no es turno útil con agente
    assert not checkpoint.path_for(config, "demo").exists()


# ---------------------------------------------------------------------------
# aviso al abrir
# ---------------------------------------------------------------------------


def _open_render(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.delenv("MINKA_PLAIN", raising=False)
    monkeypatch.setattr(config, "USE_BEDROCK", False)
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: _Orch())
    monkeypatch.setattr(minka_main, "_is_tty", lambda: True)
    monkeypatch.setattr(minka_main.render, "should_render", lambda **k: True)
    monkeypatch.setattr(shell, "cwd_repo", lambda cwd=None: ("motor", "main"))
    with create_pipe_input() as pipe:
        reader = _reader(pipe)
        monkeypatch.setattr(minka_main, "_make_reader", lambda: reader)
        pipe.send_text(f"salir{ENTER}")
        result = CliRunner().invoke(minka_main.app, [])
    assert result.exit_code == 0, result.output
    return result.output


def _open_raw(monkeypatch, bridge=False):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.setattr(config, "USE_BEDROCK", False)
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: _Orch())
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    if bridge:
        monkeypatch.setenv(SOURCE_ENV, "bridge")
    result = CliRunner().invoke(minka_main.app, [], input="salir\n")
    assert result.exit_code == 0, result.output
    return result.output


def test_aviso_al_abrir_con_punto_de_control_y_nada_sin_el(tmp_path, monkeypatch):
    _cfg(tmp_path, monkeypatch)
    without = _open_render(tmp_path, monkeypatch)
    assert "Retomando" not in without
    checkpoint.save(config, "demo", f"¿dónde se resuelve el token? llave {AWS_KEY}", RESULT, "repl", now=NOW)
    out = _open_render(tmp_path, monkeypatch)
    line = next(ln for ln in out.splitlines() if "Retomando" in ln).strip()
    assert line == ("↩ Retomando la sesión del 2026-12-08 09:30 · último tema: ¿dónde se resuelve el token? llave "
                    "[REDACTED:AWS_ACCESS_KEY] · /ayuda para el detalle")
    # 0.8.1: el banner trae la fila "última ses." con la fecha del punto de control ("—" sin él)
    fila = next(ln for ln in out.splitlines() if "última ses." in ln)
    fila_sin = next(ln for ln in without.splitlines() if "última ses." in ln)
    assert fila.split("última ses.")[1].strip() == "2026-12-08 09:30" and fila_sin.split("última ses.")[1].strip() == "—"
    # la línea de retomar y esa fila son las únicas diferencias; el resto del arranque es el de siempre
    assert out.replace(line + "\n", "", 1).replace(fila + "\n", fila_sin + "\n", 1) == without


def test_crudo_y_bridge_byte_identicos_con_punto_de_control(tmp_path, monkeypatch):
    _cfg(tmp_path, monkeypatch)
    raw_before, bridge_before = _open_raw(monkeypatch), _open_raw(monkeypatch, bridge=True)
    checkpoint.save(config, "demo", "¿dónde se resuelve el token?", RESULT, "repl", now=NOW)
    monkeypatch.delenv(SOURCE_ENV, raising=False)
    assert _open_raw(monkeypatch) == raw_before
    assert _open_raw(monkeypatch, bridge=True) == bridge_before


def test_el_punto_de_control_de_a_no_sale_al_abrir_b(tmp_path, monkeypatch):
    _cfg(tmp_path, monkeypatch, project="proyecto-a")
    checkpoint.save(config, "proyecto-a", "tema del proyecto A", RESULT, "repl", now=NOW)
    assert checkpoint.load(config, "proyecto-a")["topic"] == "tema del proyecto A"
    monkeypatch.setattr(config, "ACTIVE_PROJECT", "proyecto-b", raising=False)
    assert checkpoint.load(config, "proyecto-b") is None
    assert "Retomando" not in _open_render(tmp_path, monkeypatch)
    # un archivo copiado a mano con el proyecto equivocado tampoco cuenta
    src = checkpoint.path_for(config, "proyecto-a")
    checkpoint.path_for(config, "proyecto-b").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    assert checkpoint.load(config, "proyecto-b") is None


# ---------------------------------------------------------------------------
# /ayuda y línea base
# ---------------------------------------------------------------------------


def test_ayuda_muestra_el_detalle_y_sin_punto_de_control_no_cambia(tmp_path, monkeypatch):
    _cfg(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    before = ayuda.build(config, "demo")
    checkpoint.save(config, "demo", "¿dónde se resuelve el token?", RESULT, "repl", now=NOW)
    after = ayuda.build(config, "demo")
    assert after[: len(before)] == before
    assert after[len(before):] == [
        "Punto de control: 2026-12-08 09:30 · último tema: ¿dónde se resuelve el token?",
        "  Conclusión: El token se resuelve en el gateway; la llave [REDACTED:AWS_ACCESS_KEY] no debe quedar.",
    ]


def test_prompt_hash_no_cambia_con_punto_de_control(tmp_path, monkeypatch):
    _cfg(tmp_path, monkeypatch)
    without = baseline.compute_prompt_hash()
    checkpoint.save(config, "demo", "tema", RESULT, "repl", now=NOW)
    assert baseline.compute_prompt_hash() == without
