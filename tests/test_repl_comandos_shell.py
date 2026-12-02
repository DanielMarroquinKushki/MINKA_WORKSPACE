"""Una línea del REPL que empieza por `minka ` o por un subcomando del CLI (derivados de la app de typer) no se
envía al modelo: mensaje fijo y coste cero. Orquestador falso, 0 llamadas."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from minka import main as minka_main
from minka.config_loader import config


def test_subcomandos_derivados_de_la_app():
    names = minka_main.cli_command_names()
    assert {"doctor", "stats", "trace", "init", "verificar", "memoria", "evals", "knowledge"} <= set(names)
    assert {"listar", "revisar", "proponer", "descartar"} <= names["memoria"] and names["doctor"] == set()


@pytest.mark.parametrize("line", ["minka memoria listar", "minka", "MINKA doctor", "memoria listar", "evals quality --runs 1",
                                  "knowledge check", "doctor", "doctor --post-instalacion", "stats --salud", "verificar pos", "memoria --help"])
def test_lineas_que_son_comandos(line):
    assert minka_main.is_shell_command(line, {"pos": "/tmp/pos"})


@pytest.mark.parametrize("line", ["verificar el flujo de pagos", "memoria del flujo de tokens", "analiza el flujo", "/status", "",
                                  "stats de la cola de reintentos", "init del servicio en main.go"])
def test_lineas_que_son_pedidos(line):
    assert not minka_main.is_shell_command(line, {"pos": "/tmp/pos"})


def test_repl_no_llama_al_modelo_con_un_comando_de_la_shell(monkeypatch, tmp_path):
    calls: list[str] = []

    class _Orch:
        memory = SimpleNamespace(turns=[])
        session_usd = 0.0
        quiet = False
        last_run_record = None

        def run(self, task, **kw):
            calls.append(task)
            return "nunca"

        def _citation_index(self):
            return None

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: _Orch())
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    monkeypatch.setattr(config, "REPOS", {"pos": str(tmp_path)}, raising=False)
    monkeypatch.setattr(config, "MEMORIA_ENABLED", False, raising=False)
    result = CliRunner().invoke(minka_main.app, [], input="minka memoria listar\ndoctor --post-instalacion\nverificar pos\nsalir\n")
    assert result.exit_code == 0, result.output
    assert calls == []  # el modelo (orquestador) no se llamó ni una vez
    assert result.output.count(minka_main.SHELL_COMMAND_MSG) == 3
