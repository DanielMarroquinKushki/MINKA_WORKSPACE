"""0.8.3 — /tokens, tokens de la sesión en /status y sin la línea "$0.00" en respuestas sin agente (solo modo render;
core/shell.py, core/ayuda.py, main.py). Los tokens son los del registro de corrida (los del SDK con los que se calcula
el costo): no se guarda nada nuevo. Crudo, --quiet, --json-out y bridge byte-idénticos a 0.8.2. Datos sintéticos."""

from __future__ import annotations

import hashlib
import io
import json
import re

from prompt_toolkit.input import create_pipe_input
from rich.console import Console
from typer.testing import CliRunner

from minka import main as minka_main
from minka.config_loader import config
from minka.core import ayuda, baseline, minga, pricing, shell
from test_minga_040 import world  # noqa: F401 — fixture compartida
from test_presentacion_070 import GOLDEN_060, _scenarios
from test_repl_input import ENTER
from test_shell_nivel2 import _reader


def _record(inp, out, write, read, cost, plan=("architecture_agent",)):
    return {"run_id": f"r{inp}", "plan": list(plan), "router": "llm", "cost_usd": cost, "duration_s": 12.0,
            "citations_total": 0, "citations_ok": 0,
            "tokens": {"requests": 3, "input_tokens": inp, "output_tokens": out, "cache_creation_input_tokens": write,
                       "cache_read_input_tokens": read}}


LARGA = "analiza el flujo de purchase y dime dónde se firma el request hacia Credibanco"
RUNS = [
    {"task": LARGA, "agents": "architecture", "record": _record(44, 2100, 5200, 81000, 0.31)},
    {"task": "resume los riesgos", "agents": "architecture→report",
     "record": _record(120, 900, 0, 40500, 0.09, ("architecture_agent", "report_agent"))},
]
TABLA = """\
tarea                                             agente               entrada  salida    total  costo
analiza el flujo de purchase y dime dónde se fi…  architecture          86 244   2 100   88 344  $0.31
resume los riesgos                                architecture→report   40 620     900   41 520  $0.09
total sesión                                                           126 864   3 000  129 864  $0.40
leído de caché: 121 500 tokens (prefijo reutilizado) · entrada = todo lo enviado · costo (sin planner)"""


def _plain(renderable, width: int = 110) -> str:
    console = Console(width=width, file=io.StringIO(), color_system=None)
    console.print(renderable)
    return "\n".join(line.rstrip() for line in console.file.getvalue().rstrip("\n").splitlines())


def test_tokens_tabla_por_tarea_y_total_de_sesion():
    assert _plain(shell.tokens_view(RUNS, width=110)) == TABLA
    # entrada = sin caché + escrito a caché + leído de caché; total = entrada + salida (como el resumen de corrida)
    assert shell.token_counts(RUNS[0]["record"]) == (44 + 5200 + 81000, 2100, 81000)
    assert shell.session_tokens(RUNS) == 129864 == sum(
        sum(r["record"]["tokens"][k] for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                                "cache_read_input_tokens")) for r in RUNS)
    assert "ahorro" not in TABLA and "(prefijo reutilizado)" in TABLA and "(sin planner)" in TABLA
    angosta = _plain(shell.tokens_view(RUNS, width=70), width=70).splitlines()
    assert angosta[1] == "analiza el fluj…  architecture          86 244   2 100   88 344  $0.31"  # se recorta la tarea, nunca un número
    assert angosta[3] == "total sesión                           126 864   3 000  129 864  $0.40"
    assert _plain(shell.tokens_view([])) == shell.TOKENS_EMPTY == "Sin tareas con agente en esta sesión."
    sin_precio = [{"task": "x", "agents": "architecture", "record": {**RUNS[0]["record"], "cost_usd": None}}]
    assert "$–" in _plain(shell.tokens_view(sin_precio)) and _plain(shell.tokens_view(sin_precio)).splitlines()[2].endswith("$0.00")


def test_el_costo_no_se_recalcula_ni_cambia():
    usage = {"model": "claude-sonnet-4-5", "input_tokens": 1000, "output_tokens": 500,
             "cache_creation_input_tokens": 2000, "cache_read_input_tokens": 30000}
    antes = pricing.cost_usd(dict(usage))
    shell.tokens_view([{"task": "t", "agents": "a", "record": {"cost_usd": antes, "tokens": usage}}])
    assert pricing.cost_usd(dict(usage)) == antes  # /tokens solo lee: mismo costo para el mismo usage


class _Orch083:
    """Orquestador simulado ($0.00): "hola" responde sin agente y a costo cero; lo demás, con agente y tokens."""

    last_run_ok = True
    last_usage = None
    last_citation_items = None
    last_absences = None
    last_profile = "breve"
    mode = last_mode = minga.MODE_GUIDED
    session_usd = 0.40
    feedback_counts = None
    branches = None

    def __init__(self):
        self.memory, self.last_run_record, self.n = [], None, 0

    def run(self, task, **kwargs):
        if task == "hola":
            self.last_run_record = {"run_id": "s", "plan": [], "router": "small_talk", "cost_usd": 0.0, "duration_s": 0.01}
            return "Hola, ¿en qué te ayudo?"
        self.n += 1
        self.memory.append(task)
        self.last_run_record = RUNS[self.n - 1]["record"]
        return "## Resumen\nListo."

    def clear_session(self):
        self.memory = []


def _repl(monkeypatch, tmp_path, lines, render=True):
    orch = _Orch083()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.delenv("MINKA_PLAIN", raising=False)
    for key, value in (("USE_BEDROCK", False), ("ANTHROPIC_MODEL", "m"), ("REPOS", {}), ("RAG_ENABLED", False),
                       ("AUTONOMY_LEVEL", 3), ("OUTPUT_DIR", tmp_path / "out"), ("ACTIVE_PROJECT", None)):
        monkeypatch.setattr(config, key, value, raising=False)
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: orch)
    monkeypatch.setattr(minka_main, "_check_absences", lambda *a, **k: None)
    if not render:
        monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
        result = CliRunner().invoke(minka_main.app, [], input="".join(f"{ln}\n" for ln in lines))
        assert result.exit_code == 0, result.output
        return result.output
    monkeypatch.setattr(minka_main, "_is_tty", lambda: True)
    monkeypatch.setattr(minka_main.render, "should_render", lambda **k: True)
    monkeypatch.setattr(shell, "cwd_repo", lambda cwd=None: None)
    with create_pipe_input() as pipe:
        reader = _reader(pipe)
        monkeypatch.setattr(minka_main, "_make_reader", lambda: reader)
        pipe.send_text("".join(f"{ln}{ENTER}" for ln in lines))
        result = CliRunner().invoke(minka_main.app, [])
    assert result.exit_code == 0, result.output
    return result.output


def test_repl_tokens_status_y_respuesta_sin_agente_sin_linea_de_costo(tmp_path, monkeypatch):
    out = _repl(monkeypatch, tmp_path, ["hola", "/tokens", LARGA, "resume los riesgos", "/tokens", "/status", "/clear", "/tokens", "salir"])
    lines = [ln.rstrip() for ln in out.splitlines()]
    # 6) la respuesta sin agente sale sola: ni "$0.00" ni otra línea de costo debajo
    hola = lines.index("Hola, ¿en qué te ayudo?")
    siguiente = next(ln for ln in lines[hola + 1:] if ln.strip())
    assert siguiente == shell.TOKENS_EMPTY  # lo siguiente ya es la salida del primer /tokens: aún no hay tareas con agente
    assert not any(ln.strip() == "$0.00" for ln in lines)
    # 2) /tokens tras dos tareas con agente: las filas, el total con su costo y la nota de caché
    flat = " ".join(out.split())
    for fila in ("86 244 2 100 88 344 $0.31", "architecture→report 40 620 900 41 520 $0.09",
                 "total sesión 126 864 3 000 129 864 $0.40", "leído de caché: 121 500 tokens (prefijo reutilizado)"):
        assert fila in flat, fila
    assert flat.count("total sesión 126 864 3 000 129 864 $0.40") == 2  # /clear no borra las tareas de la sesión
    # 3) /status en paneles
    assert re.search(r"Tokens\s+129 864 esta sesión", out)
    assert "runs" not in minka_main._LIVE_SESSION  # la lista muere con la sesión


def test_tokens_en_el_arranque_la_barra_y_la_ayuda_solo_en_render(tmp_path, monkeypatch):
    out = " ".join(_repl(monkeypatch, tmp_path, ["salir"]).split())
    arranque = re.findall(r"/\w+", re.search(r"Comandos: (.*?) salir\.", out).group(1))
    assert "/tokens" in arranque and arranque == shell.SHORTCUTS.split()  # misma lista en el arranque y en la barra
    assert "/clear, /detalle, /tokens, /blame" in out and "/clear /detalle /tokens /blame" in shell.SHORTCUTS
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    (tmp_path / "projects" / "demo" / "knowledge" / "extracted").mkdir(parents=True)
    (tmp_path / "projects" / "demo" / "knowledge" / "extracted" / "architecture.md").write_text("# A\ntexto\n")
    shown = ayuda.build(config, "demo", None, None, render_mode=True)
    plain = ayuda.build(config, "demo", None, None, render_mode=False)
    assert "/detalle, /tokens, /bien" in shown[-1] and "/tokens" not in plain[-1]


def test_en_crudo_tokens_no_existe_y_nada_cambia(tmp_path, monkeypatch):
    raw = _repl(monkeypatch, tmp_path, ["hola", "/tokens", "/status", "salir"], render=False)
    assert "/tokens" not in raw.replace("Comando desconocido", "")  # ni en el arranque ni en ninguna lista
    assert "Comando desconocido. Disponibles: /ayuda, /status, /persona, /clear, /detalle, /blame," in " ".join(raw.split())
    assert shell.TOKENS_EMPTY not in raw and "esta sesión" not in raw and "Tokens" not in raw
    assert "Comandos: /ayuda, /status, /persona, /clear, /detalle, /blame, /buscar" in " ".join(raw.split())


def test_crudo_quiet_json_out_y_bridge_byte_identicos_a_082(world, tmp_path, monkeypatch):  # noqa: F811
    # 0.8.2 (git archive 0be305d) da estos mismos hashes, que vienen de 0.6.0: una sola referencia.
    outs = _scenarios(world, tmp_path, monkeypatch)
    hashes = {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in outs.items()}
    assert hashes == GOLDEN_060, json.dumps(hashes, indent=1)


def test_huellas_intactas():
    baseline.reset_cache()
    assert baseline.compute_prompt_hash() == "a447c50efa60" and baseline.compute_minga_hash() == "1326b8d6cd35"
