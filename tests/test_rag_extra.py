"""0.2.14 — una instalación sin el extra [rag] dejó semantic_search sin chromadb. Aquí se exige el extra en
todo `uv tool install` (scripts y CI), el doctor lo marca bloqueante con la pista, --post-instalacion dice
"no lista", semantic_search devuelve una salida útil y el orquestador avisa en una línea tenue; además la lista
de permitidos de tests/ de publicar.sh coincide con la del CI y la limpieza del búfer de la terminal. Sin red."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from minka.config_loader import config
from minka.core import doctor
from minka.core.tools.rag import chroma_client, searcher

ROOT = Path(__file__).resolve().parents[1]
INSTALL_RE = re.compile(r"uv tool install[^\n]*(?:@|\$\(ls dist)")


def test_todo_uv_tool_install_lleva_el_extra_rag():
    seen = 0
    for rel in ("scripts/publicar.sh", "scripts/release.sh", "scripts/rollback.sh", ".github/workflows/ci.yml", "README.md"):
        for n, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), 1):
            if INSTALL_RE.search(line) and "sin extra" not in line:
                seen += 1
                assert "[rag]" in line or "${EXTRAS}" in line, f"{rel}:{n} instala sin [rag]: {line.strip()}"
    assert seen >= 6
    rollback = (ROOT / "scripts" / "rollback.sh").read_text(encoding="utf-8")
    assert 'EXTRAS="${MINKA_EXTRAS-[rag]}"' in rollback  # default [rag]; MINKA_EXTRAS="" lo quita a propósito


def test_lista_de_permitidos_de_tests_coincide_con_el_ci():
    def allow(text: str) -> set[str]:
        block = text.split("ALLOW_TESTS = {", 1)[1].split("}", 1)[0]
        return set(re.findall(r'"(tests/[^"]+)"', block))

    ci = allow((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    script = allow((ROOT / "scripts" / "publicar.sh").read_text(encoding="utf-8"))
    assert ci and ci == script, sorted(ci ^ script)


def test_flush_stdin_vacia_el_bufer_sin_bloquear():
    text = (ROOT / "scripts" / "publicar.sh").read_text(encoding="utf-8")
    fn = text.split("flush_stdin() {", 1)[1].split("\n}\n", 1)[0]
    # Con un pipe (no TTY) la función no hace nada: lo pendiente sigue ahí. Con -t 0 forzado consume todo.
    probe = f"flush_stdin() {{{fn}\n}}\nflush_stdin; IFS= read -r -t 1 x && echo \"queda:$x\" || echo vacio"
    out = subprocess.run(["bash", "-c", probe], input="s\n:wq\n", capture_output=True, text=True, timeout=20).stdout
    assert out.strip() == "queda:s"
    forced = probe.replace("[[ -t 0 ]] || return 0", ":")
    out = subprocess.run(["bash", "-c", forced], input="s\n:wq\n", capture_output=True, text=True, timeout=20).stdout
    assert out.strip() == "vacio"
    assert text.index("flush_stdin\n  read -r -p") > 0 and text.count("flush_stdin\n") >= 2  # antes de preguntar y al final


def _cfg(tmp_path, **over):
    base = dict(DATA_DIR=tmp_path, PROJECTS_DIR=tmp_path / "projects", ACTIVE_CONTEXT_DIR=None, ACTIVE_PROJECT=None,
                USE_BEDROCK=False, REPOS={}, RAG_ENABLED=True, OUTPUT_DIR=tmp_path / "out")
    base.update(over)
    return SimpleNamespace(**base)


def test_doctor_chromadb_ausente_con_rag_es_bloqueante_con_pista(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "_module_available", lambda name: False if name == "chromadb" else True)
    by = {c.name: c for c in doctor.run_checks(_cfg(tmp_path), sso_cache_dir=tmp_path / "x")}
    c = by["chromadb"]
    assert not c.ok and c.critical and "BLOQUEANTE" in c.detail and c.hint.startswith("reinstala con [rag]")
    assert "✗ chromadb" in doctor.format_report(list(by.values())) and "reinstala con [rag]" in doctor.format_report(list(by.values()))
    assert "no lista: revisa los ✗ bloqueantes" in doctor.post_install_summary(list(by.values()))
    by = {c.name: c for c in doctor.run_checks(_cfg(tmp_path, RAG_ENABLED=False), sso_cache_dir=tmp_path / "x")}
    assert by["chromadb"].ok and not by["chromadb"].critical
    assert "lista para usar" in doctor.post_install_summary([doctor.Check("a", True, "d")])


@pytest.fixture
def sin_chromadb(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "chromadb", None)  # `import chromadb` → ImportError
    monkeypatch.setattr(config, "RAG_ENABLED", True, raising=False)
    monkeypatch.setattr(config, "CHROMA_PATH", tmp_path / ".chromadb", raising=False)
    chroma_client.consume_rag_unavailable()
    yield
    chroma_client.consume_rag_unavailable()


def test_semantic_search_sin_chromadb_devuelve_salida_util_y_anota(sin_chromadb):
    out = searcher.semantic_search("token", SimpleNamespace(RAG_ENABLED=True), n_results=3)
    assert out == [{"error": "índice no disponible; usa grep_code y read_file"}]
    assert chroma_client.consume_rag_unavailable() is True and chroma_client.consume_rag_unavailable() is False
    with pytest.raises(chroma_client.ChromaUnavailable):
        chroma_client.get_client()


def test_orquestador_avisa_rag_no_disponible_una_vez(sin_chromadb, monkeypatch, tmp_path):
    from minka.core.orchestrator import orchestrator as orch_mod
    from minka.core.orchestrator.orchestrator import Orchestrator

    for key, value in (("USE_BEDROCK", False), ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False),
                       ("OUTPUT_DIR", tmp_path / "out"), ("REPOS", {}), ("PROJECTS_DIR", tmp_path / "projects")):
        monkeypatch.setattr(config, key, value, raising=False)

    class _Agent:
        name = "architecture_agent"
        last_usage = {"agent": name, "model": "m", "requests": 1, "input_tokens": 1, "output_tokens": 1,
                      "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}

        def run(self, task):
            searcher.semantic_search("token", config, n_results=2)  # la tool falla por falta de chromadb
            return "resultado útil y suficientemente largo sobre el token y su flujo"

    printed: list[str] = []
    monkeypatch.setattr(orch_mod.console, "print", lambda *a, **k: printed.append(str(a[0]) if a else ""))
    o = Orchestrator()
    o.quiet = False
    monkeypatch.setattr(o, "_get_agent", lambda name: _Agent())
    o.run("analiza el flujo del token", forced_agent="architecture")
    assert sum(1 for line in printed if "RAG no disponible: reinstala con [rag]" in line) == 1
    printed.clear()
    o.quiet = True
    o.run("analiza el flujo del token", forced_agent="architecture")
    assert not any("RAG no disponible" in line for line in printed)
