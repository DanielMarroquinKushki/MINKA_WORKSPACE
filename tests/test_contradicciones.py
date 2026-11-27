"""Contradicciones entre pasos de un plan (contradiction_check.py): (a) negación de un símbolo que un paso
anterior citó en una línea cuyo fuente lo contiene; (b) misma cita con cifras distintas. Solo contador y
línea tenue sin ⚠; nada si N = 0. Planner y agentes falsos, sin red."""

from __future__ import annotations

import subprocess

import pytest

from minka import main as minka_main
from minka.config_loader import config
from minka.core.orchestrator import contradiction_check as cx
from minka.core.orchestrator import planner, router
from minka.core.orchestrator.orchestrator import Orchestrator
from minka.core.tools.analysis.citations import RepoIndex

ARCH, REPORT = "architecture_agent", "report_agent"
PLAN_2 = [{"agent": ARCH, "task": "t1"}, {"agent": REPORT, "task": "t2"}]
STEP_1 = "El token se resuelve en `ResolveToken()` con timeout 30 s (pos/token.go:2).\nLa cola vive en `Queue` (pos/token.go:3)."


def _git_repo(path):
    path.mkdir()
    (path / "token.go").write_text("package svc\nfunc ResolveToken() {}\nvar Queue = 1\n")
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.com"),
                 ("config", "user.name", "t"), ("add", "."), ("commit", "-q", "-m", "init")):
        subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


class _FakeAgent:
    def __init__(self, name, replies):
        self.name, self.replies = name, replies
        self.last_usage = {"agent": name, "model": "claude-haiku-4-5", "requests": 1, "input_tokens": 1, "output_tokens": 1,
                           "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_5m": 0, "cache_creation_1h": 0}

    def run(self, task):
        return self.replies[self.name]


@pytest.fixture
def world(tmp_path, monkeypatch):
    _git_repo(tmp_path / "pos")
    for key, value in (("USE_BEDROCK", False), ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False),
                       ("OUTPUT_DIR", tmp_path / "out"), ("REPOS", {"pos": str(tmp_path / "pos")}),
                       ("VERIFY_CLAIMS_ENABLED", True), ("PROJECTS_DIR", tmp_path / "projects")):
        monkeypatch.setattr(config, key, value, raising=False)
    monkeypatch.setattr(planner, "_llm_plan", lambda *a, **k: planner.LLMPlan([dict(s) for s in PLAN_2], None, None, 0, None))
    monkeypatch.setattr(router, "apply_hard_rules", lambda steps, *a, **k: (steps, []))
    printed: list[str] = []
    monkeypatch.setattr(minka_main.stderr_console, "print", lambda *a, **k: printed.append(str(a[0]) if a else ""))

    def run(step2: str):
        o = Orchestrator()
        o.quiet = True
        o.hide_investigation = True
        replies = {ARCH: STEP_1, REPORT: step2}
        monkeypatch.setattr(o, "_get_agent", lambda name: _FakeAgent(name, replies))
        o.run("genera un reporte del token")
        printed.clear()
        minka_main._print_run_summary(o, quiet=False)
        return o.last_run_record, printed

    return run


def test_contradiccion_real_negacion_y_cifra_distinta(world):
    record, printed = world("Conclusión: `ResolveToken` no existe en el repo.\nEl timeout es 45 s (pos/token.go:2).")
    assert record["claims_contradictory"] == 2
    assert any(line == "contradicciones entre pasos: 2" for line in printed)
    assert not any("⚠" in line and "contradic" in line for line in printed)


def test_sin_contradiccion_no_dice_nada(world):
    record, printed = world("Conclusión: el token se resuelve en `ResolveToken()` con timeout 30 s (pos/token.go:2).")
    assert record["claims_contradictory"] == 0
    assert not any("contradicciones" in line for line in printed)


def test_negacion_sobre_otro_simbolo_no_marca(world):
    record, printed = world("Conclusión: `FetchToken` no existe; la lectura usa `ResolveToken()` (pos/token.go:2).")
    assert record["claims_contradictory"] == 0 and not any("contradicciones" in line for line in printed)


def test_funciones_unitarias(tmp_path):
    _git_repo(tmp_path / "pos")
    index = RepoIndex({"pos": str(tmp_path / "pos")})
    assert cx.cited_symbols(STEP_1, index) == {"ResolveToken", "Queue"}
    assert cx.cited_symbols("`Nada` en pos/token.go:2", index) == set()  # el fuente no lo contiene
    assert cx.negated_symbols("no se encontró `Queue` ni `otra_cosa`") == {"Queue", "otra_cosa"}
    assert cx.numbers_by_citation("timeout 30 s y `Foo` (pos/token.go:2)") == {"pos/token.go:2": frozenset({"30 s"})}
    assert cx.count([STEP_1], "aquí no hay `Queue`", index) == 1
    assert cx.count([STEP_1], "timeout 30 s (pos/token.go:2)", index) == 0  # misma cifra: no contradice
    assert cx.count([], "no existe `Queue`", index) == 0 and cx.count([STEP_1], "", index) == 0
    assert cx.cited_symbols(STEP_1, RepoIndex({})) == set()
