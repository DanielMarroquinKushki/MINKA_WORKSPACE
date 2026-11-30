"""Cobertura declarada (core/orchestrator/coverage_check.py): citas de la respuesta a archivos que el agente
no vio en la corrida → `claims_unread` y la línea tenue "declarado sin leer: N" (sin ⚠, nada si N = 0).
Rutas vistas = args de read_file/grep_code + rutas en resultados de tools, solo en memoria. Sin modelo."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from minka import main as minka_main
from minka.config_loader import config
from minka.core import metrics
from minka.core.agents import base_agent
from minka.core.agents.base_agent import BaseAgent
from minka.core.orchestrator import coverage_check as cov
from minka.core.orchestrator import planner, router
from minka.core.orchestrator.orchestrator import Orchestrator
from minka.core.tools.analysis.citations import RepoIndex
from minka.core.tools.registry import ToolRegistry

ARCH = "architecture_agent"


def _git_repo(path: Path) -> Path:
    (path / "svc").mkdir(parents=True)
    (path / "token.go").write_text("package svc\nfunc ResolveToken() {}\nvar Queue = 1\n")
    (path / "svc" / "other.go").write_text("package svc\nfunc Other() {}\n")
    (path / "svc" / "never.go").write_text("package svc\nfunc Never() {}\n")
    for args in (("init", "-q", "-b", "main"), ("add", "."), ("commit", "-q", "-m", "init")):
        subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)
    return path


@pytest.fixture
def repo(tmp_path) -> Path:
    return _git_repo(tmp_path / "pos")


@pytest.fixture
def index(repo) -> RepoIndex:
    return RepoIndex({"pos": str(repo)})


# ---------------------------------------------------------------------------------------------------
# unidad: las 4 situaciones pedidas
# ---------------------------------------------------------------------------------------------------


def test_cita_a_archivo_leido_no_cuenta(repo, index):
    seen = cov.SeenPaths()
    seen.add_args("read_file", {"path": str((repo / "token.go").resolve()), "start_line": 1})  # ruta ya resuelta
    assert cov.count_unread("El token se resuelve en `ResolveToken` (pos/token.go:2).", seen, index) == 0


def test_cita_a_archivo_visto_solo_en_resultado_de_grep_no_cuenta(repo, index):
    seen = cov.SeenPaths()
    seen.add_args("grep_code", {"path": str(repo.resolve()), "pattern": "Other"})  # directorio: no es un archivo
    seen.add_result(f"{(repo / 'svc' / 'other.go').resolve()}:2: func Other() {{}}")
    assert cov.count_unread("`Other` vive en pos/svc/other.go:2 y también en svc/other.go.", seen, index) == 0


def test_cita_a_archivo_jamas_abierto_cuenta(repo, index):
    seen = cov.SeenPaths()
    seen.add_args("read_file", {"path": str((repo / "token.go").resolve())})
    seen.add_result(f"{(repo / 'svc' / 'other.go').resolve()}:2: func Other() {{}}")
    text = "`Never` está en pos/svc/never.go:2; `ResolveToken` en pos/token.go:2."
    assert cov.count_unread(text, seen, index) == 1
    assert cov.count_unread("dos veces: svc/never.go:2 y svc/never.go:1", seen, index) == 2  # por cita, no por archivo


def test_cita_al_knowledge_sin_ruta_de_repo_no_cuenta(repo, index):
    seen = cov.SeenPaths()
    text = (
        "Según knowledge/extracted/architecture.md:12 y risk_catalog.md:3 el flujo es X; "
        "ver también docs/inexistente.go:4 y `pos/token.go:2` dentro de un literal \"a/b.go:1\"."
    )
    # architecture.md/risk_catalog.md no son citas de código; inexistente.go no resuelve; el literal se enmascara.
    assert cov.count_unread(text, seen, index) == 1  # solo pos/token.go:2, jamás vista
    assert cov.count_unread("```\npos/token.go:2\n```", seen, index) == 0  # bloques de código fuera
    assert cov.count_unread(text, None, index) == 0  # agente sin registro de rutas: no se cuenta
    assert cov.count_unread(text, seen, RepoIndex({})) == 0  # sin repos resolubles


def test_tope_de_rutas_y_rutas_ambiguas_cuentan_como_vistas(repo, index, monkeypatch):
    monkeypatch.setattr(cov, "MAX_SEEN", 2)
    seen = cov.SeenPaths()
    seen.add_result("a.go b.go c.go")
    assert len(seen.raw) == 2
    seen2 = cov.SeenPaths()
    seen2.add_result("other.go")  # relativa, por basename → vista
    assert cov.resolve_seen(seen2.raw, index) == {(repo / "svc" / "other.go").resolve()}


# ---------------------------------------------------------------------------------------------------
# base_agent: _execute_tools alimenta seen_paths (args resueltos + resultados), solo en memoria
# ---------------------------------------------------------------------------------------------------


class _Agent(BaseAgent):
    def get_system_prompt(self) -> str:
        return ""


def test_execute_tools_registra_args_y_resultados(repo, monkeypatch):
    agent = _Agent.__new__(_Agent)  # sin __init__: sin cliente, knowledge ni tools
    agent.name, agent.config = "demo_agent", config
    agent.last_usage = agent._empty_usage()
    monkeypatch.setattr(config, "REPOS", {"pos": str(repo)}, raising=False)
    monkeypatch.setattr(config, "QUIET", True, raising=False)
    monkeypatch.setattr(base_agent.console, "print", lambda *a, **k: None)
    tools = {
        "read_file": lambda **kw: "1: package svc",
        "grep_code": lambda **kw: f"{(repo / 'svc' / 'other.go').resolve()}:2: func Other() {{}}",
    }
    monkeypatch.setattr(ToolRegistry, "get", staticmethod(lambda name: tools[name]))
    response = SimpleNamespace(content=[
        SimpleNamespace(type="tool_use", name="read_file", input={"path": "pos/token.go"}, id="t1"),
        SimpleNamespace(type="tool_use", name="grep_code", input={"path": "pos", "pattern": "Other"}, id="t2"),
        SimpleNamespace(type="tool_use", name="read_file", input={"path": "/etc/passwd.go"}, id="t3"),  # fuera de REPOS
    ])
    agent._execute_tools(response)
    raw = agent.seen_paths.raw
    assert str((repo / "token.go").resolve()) in raw  # arg resuelto por resolve_repo_paths
    assert str((repo / "svc" / "other.go").resolve()) in raw  # ruta del resultado de grep
    # La guardia rechazó la ruta; aunque el mensaje de error la repita, fuera de REPOS no es un archivo visto.
    assert Path("/etc/passwd.go") not in cov.resolve_seen(raw, RepoIndex({"pos": str(repo)}))
    assert not any("seen" in k for k in agent.last_usage)  # nada en el usage ni en disco


# ---------------------------------------------------------------------------------------------------
# orquestador: registro, línea tenue, agregado y stats
# ---------------------------------------------------------------------------------------------------


class _FakeAgent:
    def __init__(self, reply: str, seen: cov.SeenPaths | None):
        self.name, self.reply, self.seen_paths = ARCH, reply, seen
        self.last_usage = {"agent": ARCH, "model": "claude-haiku-4-5", "requests": 1, "input_tokens": 1, "output_tokens": 1,
                           "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_5m": 0, "cache_creation_1h": 0}

    def run(self, task):
        return self.reply


@pytest.fixture
def world(repo, tmp_path, monkeypatch):
    for key, value in (("USE_BEDROCK", False), ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False),
                       ("OUTPUT_DIR", tmp_path / "out"), ("REPOS", {"pos": str(repo)}),
                       ("VERIFY_CLAIMS_ENABLED", True), ("PROJECTS_DIR", tmp_path / "projects")):
        monkeypatch.setattr(config, key, value, raising=False)
    monkeypatch.setattr(planner, "_llm_plan", lambda *a, **k: planner.LLMPlan([{"agent": ARCH, "task": "t"}], None, None, 0, None))
    monkeypatch.setattr(router, "apply_hard_rules", lambda steps, *a, **k: (steps, []))
    printed: list[str] = []
    monkeypatch.setattr(minka_main.stderr_console, "print", lambda *a, **k: printed.append(str(a[0]) if a else ""))

    def run(reply: str, seen: cov.SeenPaths | None, forced: bool = False):
        o = Orchestrator()
        o.quiet = True
        monkeypatch.setattr(o, "_get_agent", lambda name: _FakeAgent(reply, seen))
        if forced:
            o.run("explica el token en detalle", forced_agent="architecture")
        else:
            o.run("explica cómo se resuelve el token en el repo")
        printed.clear()
        minka_main._print_run_summary(o, quiet=False)
        return o.last_run_record, printed

    return run


def test_registro_y_linea_tenue(world, repo):
    seen = cov.SeenPaths()
    seen.add_args("read_file", {"path": str((repo / "token.go").resolve())})
    record, printed = world("`ResolveToken` (pos/token.go:2) llama a `Never` (pos/svc/never.go:2).", seen)
    assert record["claims_unread"] == 1
    assert any(line == "declarado sin leer: 1" for line in printed)
    assert not any("⚠" in line and "sin leer" in line for line in printed)
    on_disk = metrics.read_run_records(day=metrics.local_day())
    assert on_disk and on_disk[-1]["claims_unread"] == 1
    assert metrics.aggregate(on_disk)["claims_unread"] >= 1


def test_cero_no_dice_nada_y_forzado_tambien_cuenta(world, repo):
    seen = cov.SeenPaths()
    seen.add_args("read_file", {"path": str((repo / "token.go").resolve())})
    record, printed = world("`ResolveToken` vive en pos/token.go:2.", seen)
    assert record["claims_unread"] == 0 and not any("sin leer" in line for line in printed)
    record, printed = world("`Never` vive en pos/svc/never.go:2.", seen, forced=True)
    assert record["claims_unread"] == 1 and any(line == "declarado sin leer: 1" for line in printed)


def test_agente_sin_registro_de_rutas_no_cuenta(world):
    record, printed = world("`Never` vive en pos/svc/never.go:2.", None)
    assert record["claims_unread"] == 0 and not any("sin leer" in line for line in printed)
