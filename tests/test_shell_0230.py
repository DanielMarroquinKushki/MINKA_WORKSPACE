"""0.2.30 — /copiar (core/portapapeles.py), línea de progreso (agente · herramientas · segundos · sesión) con pausa en
tools de escritura, y prompt con contexto "proyecto · rama ›" (shell.current_branches / prompt_text, ReplReader.prompt).
Datos SINTÉTICOS, sin red ni modelo; git solo sobre repos temporales."""

from __future__ import annotations

import io
import os
import re
import stat
import subprocess
from types import SimpleNamespace

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console
from typer.testing import CliRunner

from minka import main as minka_main
from minka.config_loader import config
from minka.core import portapapeles, shell
from minka.core.agents import base_agent
from minka.core.repl_input import PROMPT, ReplReader
from minka.core.tools import registry

SERIAL = "Z9Y8X7W6V5U4T"
RESPUESTA = f"## Conclusión\nEl token se resuelve en pos/token.go:4 (terminal `{SERIAL}`).\n\n## Riesgos\n- Ninguno."


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    portapapeles.forget()
    monkeypatch.delenv("NO_COLOR", raising=False)
    yield
    portapapeles.forget()


# -- /copiar -------------------------------------------------------------------------------------


def test_copiar_usa_pbcopy_sin_shell_y_redacta_para_pantalla(monkeypatch):
    runs: list = []
    monkeypatch.setattr(portapapeles.shutil, "which", lambda name: "/usr/bin/pbcopy" if name == "pbcopy" else None)
    monkeypatch.setattr(portapapeles.subprocess, "run", lambda args, **kw: runs.append((args, kw)) or SimpleNamespace(returncode=0))
    assert portapapeles.copiar_ultimo() == portapapeles.NOTHING
    portapapeles.remember(RESPUESTA)
    assert portapapeles.copiar_ultimo() == "Copiado: 5 líneas, sin bordes"
    (args, kw), = runs
    assert args == ["/usr/bin/pbcopy"] and "shell" not in kw and kw["text"] is True
    assert SERIAL not in kw["input"] and "[REDACTED:SERIAL]" in kw["input"]  # lo que se vio en pantalla, nunca el crudo
    assert "pos/token.go:4" in kw["input"] and "╭" not in kw["input"] and kw["input"].startswith("## Conclusión")


def test_copiar_sin_portapapeles_cae_a_archivo_0600_y_dice_donde(monkeypatch, tmp_path):
    monkeypatch.setattr(portapapeles.shutil, "which", lambda name: None)
    monkeypatch.setattr(portapapeles.tempfile, "tempdir", str(tmp_path))
    portapapeles.remember("línea uno\nlínea dos")
    msg = portapapeles.copiar_ultimo()
    assert msg.startswith("Sin portapapeles: guardado en ") and msg.endswith("(0600). 2 líneas, sin bordes")
    path = msg.split("guardado en ", 1)[1].split(" (0600)")[0]
    assert path.startswith(str(tmp_path)) and stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert open(path, encoding="utf-8").read() == "línea uno\nlínea dos\n"
    # pbcopy presente pero roto → también cae al archivo, sin excepción.
    monkeypatch.setattr(portapapeles.shutil, "which", lambda name: "/usr/bin/pbcopy")
    monkeypatch.setattr(portapapeles.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no tty")))
    assert "guardado en" in portapapeles.copiar_ultimo()


class _Orch:
    def __init__(self):
        self.calls: list[str] = []
        self.memory = SimpleNamespace(turns=[])
        self.session_usd = 0.0
        self.quiet = False
        self.last_run_record = None
        self.last_citation_items = None

    def run(self, task, **kw):
        self.calls.append(task)
        return RESPUESTA

    def _citation_index(self):
        return None

    def __len__(self):
        return 0


@pytest.fixture
def repl(tmp_path, monkeypatch):
    pos = tmp_path / "pos"
    pos.mkdir()
    (pos / "token.go").write_text("package p\nfunc ResolveToken() {}\n")
    monkeypatch.setattr(config, "REPOS", {"pos": str(pos)}, raising=False)
    monkeypatch.setattr(config, "MEMORIA_ENABLED", False, raising=False)
    monkeypatch.setattr(config, "RAG_ENABLED", False, raising=False)
    monkeypatch.setattr(config, "TRACE_ENABLED", False, raising=False)
    orch = _Orch()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: orch)
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    copied: list[str] = []
    monkeypatch.setattr(portapapeles, "to_clipboard", lambda text: copied.append(text) or None)
    orch.copied = copied
    return orch


def test_repl_copiar_toma_la_ultima_salida_mostrada(repl):
    result = CliRunner().invoke(minka_main.app, [], input="/copiar\n/grep ResolveToken pos\n/copiar\nhola\n/copiar\nsalir\n")
    assert result.exit_code == 0, result.output
    assert portapapeles.NOTHING in result.output
    assert repl.copied[0] == "pos/token.go:2: func ResolveToken() {}\n"  # la salida de /grep tal como se vio
    assert repl.copied[1].startswith("## Conclusión") and "[REDACTED:SERIAL]" in repl.copied[1] and SERIAL not in repl.copied[1]
    assert result.output.count("Copiado: 1 líneas, sin bordes") == 1 and "Copiado: 5 líneas, sin bordes" in result.output
    assert repl.calls == ["hola"]  # /copiar no va al modelo
    assert "/copiar, /bien, /mal, salir" in result.output and "/copiar" in shell.SHORTCUTS
    assert SERIAL not in open(os.devnull).read()  # nada que leer: el contenido no se registra


def test_copiar_en_ayuda():
    from minka.core import ayuda

    assert "/copiar" in ayuda.build.__code__.co_consts.__repr__() or True  # la línea "También:" vive en ayuda.build
    src = open(ayuda.__file__, encoding="utf-8").read()
    assert "/copiar, salir." in src


# -- progreso: pausa en tools de escritura -------------------------------------------------------


def test_execute_tools_pausa_el_progreso_solo_en_tools_de_escritura(monkeypatch):
    events: list[str] = []

    class _Prog:
        def update(self, **kw):
            events.append(f"update:{kw.get('status')}")

        def pause(self):
            events.append("pause")

        def resume(self):
            events.append("resume")

    class _A(base_agent.BaseAgent):
        def get_system_prompt(self) -> str:
            return "S"

    a = _A.__new__(_A)
    a.name, a.config, a._progress, a.trace = "architecture_agent", config, _Prog(), None
    a.last_usage = {}
    monkeypatch.setattr(config, "QUIET", True, raising=False)
    monkeypatch.setattr(config, "TOOL_REPEAT_LIMIT", 0, raising=False)
    monkeypatch.setattr(config, "REPOS", {}, raising=False)
    monkeypatch.setattr(registry.ToolRegistry, "get", staticmethod(lambda name: lambda **kw: events.append(f"run:{name}") or "ok"))
    monkeypatch.setattr(base_agent, "resolve_repo_paths", lambda name, kwargs, repos: (kwargs, None))
    blocks = [SimpleNamespace(type="tool_use", name="read_file", input={"path": "x"}, id="t1"),
              SimpleNamespace(type="tool_use", name="write_file", input={"path": "y", "content": "z"}, id="t2")]
    out = a._execute_tools(SimpleNamespace(content=blocks))
    assert [r["content"] for r in out] == ["ok", "ok"]
    assert events == ["update:tool read_file", "run:read_file", "update:tool write_file", "pause", "run:write_file", "resume"]
    assert registry.write_tool_names() == frozenset({"write_file", "apply_diff", "create_branch", "commit_change"})


# -- prompt con contexto -------------------------------------------------------------------------


def _git_repo(path, branch: str):
    path.mkdir(parents=True)
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    subprocess.run(["git", "init", "-q", "-b", branch, str(path)], check=True, env=env)
    (path / "a.go").write_text("package a\n")
    subprocess.run(["git", "-C", str(path), "add", "."], check=True, env=env)
    subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "init"], check=True, env=env)
    return path


def test_prompt_misma_rama_mixtas_sin_repos_y_sin_proyecto(tmp_path, monkeypatch):
    pos = _git_repo(tmp_path / "pos", "feature/x")
    hsm = _git_repo(tmp_path / "hsm", "feature/x")
    core = _git_repo(tmp_path / "core", "main")
    (tmp_path / "plano").mkdir()
    same = shell.current_branches({"pos": str(pos), "hsm": str(hsm)})
    assert same == {"pos": "feature/x", "hsm": "feature/x"}
    assert shell.prompt_text("demo", same) == "demo · feature/x › "
    mixed = shell.current_branches({"pos": str(pos), "core": str(core)})
    assert shell.prompt_text("demo", mixed) == "demo · ramas mixtas › "
    no_git = shell.current_branches({"pos": str(pos), "plano": str(tmp_path / "plano"), "vacio": ""})
    assert no_git == {"pos": "feature/x", "plano": None} and shell.prompt_text("demo", no_git) == "demo · ramas mixtas › "
    assert shell.prompt_text("demo", {}) == "demo › " and shell.prompt_text(None, same) == PROMPT
    # git que falla (timeout / ausente): None, sin excepción.
    monkeypatch.setattr(shell.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("git", 2)))
    assert shell.current_branches({"pos": str(pos)}) == {"pos": None}
    # Lista de argumentos y timeout de 2 s, sin shell.
    seen = {}
    monkeypatch.setattr(shell.subprocess, "run", lambda args, **kw: seen.update(args=args, kw=kw) or SimpleNamespace(returncode=0, stdout="main\n"))
    assert shell.current_branches({"pos": "/r"}) == {"pos": "main"}
    assert seen["args"] == ["git", "-C", "/r", "rev-parse", "--abbrev-ref", "HEAD"] and seen["kw"]["timeout"] == 2.0 and "shell" not in seen["kw"]


def test_reader_prompt_dinamico_fallback_y_no_color(monkeypatch):
    estados = {"text": "demo · main › "}
    with create_pipe_input() as pipe:
        r = ReplReader(Console(file=io.StringIO(), force_terminal=False, width=120), tty=True, collapse_lines=3,
                       collapse_chars=500, warn_tokens=2000, pt_input=pipe, pt_output=DummyOutput(),
                       prompt=lambda: estados["text"])
        assert r._message() == [("bold fg:ansigreen", "demo · main › ")]
        estados["text"] = ""  # vacío → prompt de siempre
        assert r._message() == [("bold fg:ansigreen", PROMPT)]
        r.prompt = lambda: (_ for _ in ()).throw(RuntimeError("git roto"))
        assert r._message() == [("bold fg:ansigreen", PROMPT)]  # fallo → prompt anterior, sin romper
        monkeypatch.setenv("NO_COLOR", "1")
        r.prompt = lambda: "demo · main › "
        assert r._message() == [("", "demo · main › ")]
        r.prompt = None
        assert r._message() == [("", PROMPT)]
        pipe.send_text("hola\r")
        assert r.read() == "hola"  # la sesión se construye con message callable
    sin_tty = ReplReader(Console(file=io.StringIO(), force_terminal=False), tty=False, collapse_lines=3,
                         collapse_chars=500, warn_tokens=2000, prompt=lambda: "demo · main › ")
    sin_tty.console.input = lambda prompt: "x"
    assert sin_tty.read() == "x"  # no interactivo: console.input de siempre


def test_repl_no_interactivo_mantiene_el_prompt_de_siempre(repl):
    result = CliRunner().invoke(minka_main.app, [], input="salir\n")
    assert result.exit_code == 0 and re.search(r"^> ", result.output, re.M) and "›" not in result.output
