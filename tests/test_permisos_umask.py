"""Todo lo que minka crea bajo MINKA_HOME nace 0600/0700 aunque el umask sea 022; `minka doctor` revisa
MINKA_HOME completo y recursivo (archivos 0600, directorios 0700, `.DS_Store` ignorado) y `--reparar-permisos` lo
corrige; el ejecutable fija umask 077. Sin red ni modelo."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from minka import main as minka_main
from minka.config_loader import config
from minka.core import doctor, metrics, project_scaffold, trace_log
from minka.core.knowledge import extractor


def _mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture
def umask022():
    old = os.umask(0o022)
    yield
    os.umask(old)


@pytest.fixture
def home(tmp_path, monkeypatch, umask022):
    data = tmp_path / "home"
    for key, value in (("DATA_DIR", data), ("OUTPUT_DIR", data / "output"), ("PROJECTS_DIR", data / "projects"),
                       ("CHROMA_PATH", data / ".chromadb"), ("ACTIVE_CONTEXT_DIR", None), ("TRACE_ENABLED", True)):
        monkeypatch.setattr(config, key, value, raising=False)
    return data


def _all_private(root: Path) -> list[str]:
    bad = []
    for p in [root, *root.rglob("*")]:
        if p.name == ".DS_Store" or p.is_symlink():
            continue
        want = 0o700 if p.is_dir() else 0o600
        if _mode(p) != want:
            bad.append(f"{p.relative_to(root)}:{_mode(p):o}")
    return bad


def test_mkdir_private_endurece_los_padres_que_crea(home):
    deep = home / "a" / "b" / "c"
    metrics.mkdir_private(deep)
    assert _mode(home) == 0o700 and _mode(home / "a") == 0o700 and _mode(home / "a" / "b") == 0o700 and _mode(deep) == 0o700
    (home / "x").mkdir()  # creado con el umask (0755): mkdir_private sobre él lo corrige
    metrics.mkdir_private(home / "x")
    assert _mode(home / "x") == 0o700


def test_knowledge_init_apply_nace_0600_0700(home):
    draft = extractor.Draft.__new__(extractor.Draft)
    draft.architecture, draft.sources, draft.report = "# Arq\n", {"a": 1}, "ok"
    out_dir = home / "output" / "knowledge_draft" / "demo"
    paths = extractor.write_draft(draft, out_dir)
    extracted = home / "projects" / "demo" / "knowledge" / "extracted"
    applied = extractor.apply_draft(draft, extracted)
    assert paths and applied
    assert _all_private(home) == []


def test_minka_init_y_proyecto_nuevo_nacen_privados(home, monkeypatch):
    monkeypatch.setattr(config, "BASE_DIR", Path(minka_main.__file__).parent, raising=False)
    info = project_scaffold.init_data_dir()
    assert info["created"] and _mode(home / "config_local.py") == 0o600 and _mode(home / ".env") == 0o600
    project_scaffold.apply_init_answers(home, {"api": "/tmp/api"}, "anthropic", "perfil", info["created"])
    assert project_scaffold.ensure_repos_root(home, "/tmp/repos") in (True, False)
    project_scaffold.create_project("nuevo", core_module="demo-core")
    assert (home / "projects" / "nuevo" / "config.py").is_file() and _mode(home / "projects" / "nuevo") == 0o700
    assert _mode(home / "active-context") == 0o700 and _mode(home / "active-context" / "nuevo.md") == 0o600
    assert _all_private(home) == []


def test_traza_log_de_agentes_y_json_out_nacen_privados(home, monkeypatch):
    run = trace_log.RunTrace(home / "output" / "trace" / "2026-01-01" / "r1.jsonl", "r1")
    metrics.mkdir_private(run.path.parent)
    run.event("route", router="x")
    assert _mode(run.path) == 0o600
    # _log del agente: carpeta logs/ 0700 y agent_runs.jsonl 0600
    from minka.core.agents.base_agent import BaseAgent

    class _Agent(BaseAgent):
        def get_system_prompt(self) -> str:
            return ""

    agent = _Agent.__new__(_Agent)
    agent.name, agent.config, agent.iteration_count, agent.last_usage = "architecture_agent", config, 1, {}
    BaseAgent._log(agent, "tarea", "resultado")
    assert _mode(home / "output" / "logs") == 0o700 and _mode(home / "output" / "logs" / "agent_runs.jsonl") == 0o600
    # --json-out de una corrida y reporte de evals
    assert minka_main._write_json_out(home / "output" / "salidas" / "r.json", task="t", agent="a", result="r", ok=True, usage={})
    assert _mode(home / "output" / "salidas") == 0o700 and _mode(home / "output" / "salidas" / "r.json") == 0o600
    assert _all_private(home) == []


def test_doctor_revisa_minka_home_completo_e_ignora_ds_store(home):
    metrics.mkdir_private(home / "output" / "state")
    metrics.write_private(home / "output" / "state" / "ok.json", "{}")
    (home / "suelto.txt").write_text("x")  # 0644 por el umask
    (home / "carpeta").mkdir()  # 0755
    (home / "carpeta" / ".DS_Store").write_text("")  # ignorado aunque sea 0644
    os.chmod(home / "output" / "state" / "ok.json", 0o640)
    loose = doctor.loose_permissions(config)
    assert set(loose) == {"suelto.txt", "carpeta/", "output/state/ok.json"}
    check = [c for c in doctor.run_checks(config) if c.name == "Permisos de datos"][0]
    assert check.ok is False and check.critical is False and "3 ruta(s) fuera de 0600/0700" in check.detail
    changed = doctor.repair_permissions(config)
    assert {"suelto.txt → 600", "carpeta → 700", "output/state/ok.json → 600"} <= set(changed)
    assert doctor.loose_permissions(config) == [] and _mode(home / "carpeta" / ".DS_Store") == 0o644  # no se toca
    assert doctor.data_roots(config) == [home]  # output, projects y .chromadb viven dentro: una sola raíz


def test_cli_fija_umask_077(monkeypatch):
    old = os.umask(0o022)
    try:
        seen = {}
        monkeypatch.setattr(minka_main, "app", lambda: seen.setdefault("umask", os.umask(0o022)))
        minka_main.cli()
        assert seen["umask"] == 0o077
    finally:
        os.umask(old)
    import tomllib

    scripts = tomllib.loads(Path(minka_main.__file__).resolve().parents[2].joinpath("pyproject.toml").read_text())["project"]["scripts"]
    assert scripts["minka"] == "minka.main:cli"
