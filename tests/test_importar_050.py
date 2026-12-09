"""0.5.0 — /importar: guarda en el conocimiento del proyecto activo el resultado de una sesión externa, redactado y
con aprobación. Sin modelo ($0.00), datos sintéticos, PROJECTS_DIR temporal."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console
from typer.testing import CliRunner

from minka import main as minka_main
from minka.config_loader import config
from minka.core import ayuda, baseline, sin_modelo
from minka.core.agents import base_agent
from minka.core.knowledge import importar
from minka.core.tools.rag import chroma_client, indexer, searcher
from test_checkpoint_031 import _open_raw, _open_render

AWS_KEY = "AKIA" + "Q" * 16
PAN = "4111111111111111"  # PAN de prueba (Luhn válido)
BODY = [
    "## Hallazgo",
    "El logon del simulador renueva la llave de trabajo cada 24 h.",
    f"Credenciales usadas en la prueba: aws_access_key_id={AWS_KEY}",
    f"Tarjeta de prueba {PAN} aprobada con monto 300.",
]


class _Coll:
    """Colección chroma mínima: guarda lo upserteado y lo devuelve en query con distancia 0.1."""

    def __init__(self):
        self.rows: dict[str, tuple[str, dict]] = {}

    def get(self, where=None, include=None):
        metas = [m for _, m in self.rows.values() if all(m.get(k) == v for k, v in (where or {}).items())]
        return {"metadatas": metas}

    def upsert(self, documents, metadatas, ids):
        self.rows.update({i: (d, m) for i, d, m in zip(ids, documents, metadatas, strict=True)})

    def delete(self, where):
        self.rows = {i: r for i, r in self.rows.items() if r[1].get("file") != where["file"]}

    def count(self):
        return len(self.rows)

    def query(self, query_texts, n_results, where=None, include=None):
        rows = list(self.rows.values())[:n_results]
        return {"documents": [[d for d, _ in rows]], "metadatas": [[m for _, m in rows]],
                "distances": [[0.1] * len(rows)]}


@pytest.fixture
def proj(tmp_path, monkeypatch):
    projects = tmp_path / "projects"
    for name in ("demo", "otro"):
        (projects / name / "knowledge" / "extracted").mkdir(parents=True)
    for key, value in (("PROJECTS_DIR", projects), ("ACTIVE_PROJECT", "demo"), ("OUTPUT_DIR", tmp_path / "out"),
                       ("RAG_ENABLED", False), ("PRIVATE_MODE", False), ("SECRET_REDACTION_ENABLED", True),
                       ("CHROMA_PATH", None), ("REPOS", {})):
        monkeypatch.setattr(config, key, value, raising=False)
    monkeypatch.setenv("MINKA_USER", "dev-prueba")

    def boom(*a, **k):
        raise AssertionError("/importar no debe llamar al modelo")

    monkeypatch.setattr(base_agent, "build_llm_client", boom)
    buf = io.StringIO()
    monkeypatch.setattr(minka_main, "console", Console(file=buf, width=200, color_system=None))
    return SimpleNamespace(projects=projects, out=buf)


class _Reader:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read(self):
        if not self.chunks:
            raise EOFError
        return self.chunks.pop(0)


def _saved(proj, name="demo") -> list[Path]:
    return sorted((proj.projects / name / "knowledge" / "extracted").rglob("*.md"))


def _answer(monkeypatch, value):
    monkeypatch.setattr(minka_main.typer, "prompt", lambda *a, **k: value)


def test_aprobar_guarda_redactado_en_el_proyecto_activo(proj, monkeypatch):
    _answer(monkeypatch, "a")
    minka_main._importar(_Reader(["\n".join(BODY + ["."])]), "Logon del simulador")  # pegado largo ya expandido
    (path,) = _saved(proj)
    text = path.read_text(encoding="utf-8")
    assert AWS_KEY not in text and PAN not in text
    assert "[REDACTED:AWS_ACCESS_KEY]" in text and "[REDACTED:PAN]" in text
    assert path.parent.name == "importado" and path.name.endswith("-logon-del-simulador.md")
    head = text.splitlines()
    assert head[0] == "# Logon del simulador" and head[3] == "- Origen: importado de sesión externa"
    assert head[4] == "- Aprobado por: dev-prueba" and "renueva la llave de trabajo" in text
    assert _saved(proj, "otro") == []  # por proyecto: el otro queda intacto
    screen = proj.out.getvalue()
    assert AWS_KEY not in screen and PAN not in screen and "guardado en" in screen


def test_rechazar_o_cancelar_no_escribe_nada(proj, monkeypatch):
    _answer(monkeypatch, "r")
    minka_main._importar(_Reader(BODY + ["."]), "Logon")  # línea por línea, como en crudo
    assert _saved(proj) == [] and "descartado; no se guardó nada" in proj.out.getvalue()
    minka_main._importar(_Reader(BODY), "Logon")  # EOF sin "."
    assert _saved(proj) == [] and "cancelado" in proj.out.getvalue()
    assert not (proj.projects / "demo" / "knowledge" / "extracted" / "importado").exists()


def test_sin_titulo_sin_proyecto_o_privado_no_importa(proj, monkeypatch):
    _answer(monkeypatch, "a")
    minka_main._importar(_Reader(BODY + ["."]), "")
    monkeypatch.setattr(config, "PRIVATE_MODE", True, raising=False)
    minka_main._importar(_Reader(BODY + ["."]), "Logon")
    monkeypatch.setattr(config, "ACTIVE_PROJECT", None, raising=False)
    minka_main._importar(_Reader(BODY + ["."]), "Logon")
    out = " ".join(proj.out.getvalue().split())
    assert "Uso: /importar <título>" in out and "MINKA_PRIVATE=1" in out and "no hay proyecto activo" in out
    assert _saved(proj) == []


def test_secreto_que_sobrevive_a_la_redaccion_bloquea(monkeypatch):
    monkeypatch.setattr(config, "SECRET_REDACTION_ENABLED", True, raising=False)
    monkeypatch.setattr(importar.security, "redact", lambda text, enabled=None: (text, {}))  # redacción rota
    entry = importar.build("x", f"aws_access_key_id={AWS_KEY}", user="dev")
    assert entry.blocked == ["AWS_ACCESS_KEY"]
    with pytest.raises(ValueError):
        importar.save(config, "demo", entry)


def test_la_entrada_aparece_en_buscar(proj, monkeypatch):
    coll = _Coll()
    monkeypatch.setattr(config, "RAG_ENABLED", True, raising=False)
    for mod in (indexer, searcher):
        monkeypatch.setattr(mod, "get_client", lambda **k: object())
        monkeypatch.setattr(mod, "get_or_create_collection", lambda client, name, **k: coll)
    monkeypatch.setattr(indexer, "git_head", lambda p: "")
    monkeypatch.setattr(chroma_client, "embedding_function", lambda **k: None)
    monkeypatch.setattr(sin_modelo.importlib.util, "find_spec", lambda name: object())
    _answer(monkeypatch, "a")
    minka_main._importar(_Reader(BODY + ["."]), "Logon del simulador")
    (path,) = _saved(proj)
    assert "indexada en knowledge_docs" in proj.out.getvalue()
    assert {m["source"] for _, m in coll.rows.values()} == {"demo"}
    assert all(AWS_KEY not in d and PAN not in d for d, _ in coll.rows.values())
    found = sin_modelo.run("/buscar llave de trabajo del simulador", config).text
    assert "importado/" in found and path.name in found


def test_rag_apagado_guarda_y_avisa(proj, monkeypatch):
    _answer(monkeypatch, "a")
    minka_main._importar(_Reader(BODY + ["."]), "Logon")
    assert len(_saved(proj)) == 1 and "sin indexar: RAG_ENABLED=False" in proj.out.getvalue()


def test_slug_y_marca_de_fin():
    assert importar.slug("Logon: ¿qué cambió? (v2)") == "logon-que-cambio-v2" and importar.slug("¡¿!") == "sesion"
    assert importar.collect(["a", " . ", "b"]) == (["a"], True) and importar.collect(["a"]) == (["a"], False)


def test_repl_crudo_importa_sin_modelo_y_sin_turno(proj, monkeypatch):
    runs: list = []
    orch = SimpleNamespace(memory=[], session_usd=0.0, quiet=False, run=lambda *a, **k: runs.append(a))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: orch)
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    monkeypatch.setattr(config, "MEMORIA_ENABLED", False, raising=False)
    stdin = "/importar Logon del simulador\n" + "\n".join(BODY) + "\n.\na\nsalir\n"
    result = CliRunner().invoke(minka_main.app, [], input=stdin)
    assert result.exit_code == 0, result.output
    (path,) = _saved(proj)
    assert AWS_KEY not in path.read_text() and runs == [] and orch.session_usd == 0.0  # $0.00


def test_importar_en_el_arranque_y_la_ayuda_solo_en_render(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out", raising=False)
    monkeypatch.setattr(config, "ACTIVE_PROJECT", None, raising=False)
    out = " ".join(_open_render(tmp_path, monkeypatch).split())
    assert "/leer, /importar, /adjuntar, /copiar" in out  # 0.6.0: /adjuntar detrás de /importar
    raw = " ".join(_open_raw(monkeypatch).split())
    assert "/importar" not in raw and "/buscar, /grep, /leer, /copiar, /bien, /mal, salir." in raw
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    (tmp_path / "projects" / "demo" / "knowledge" / "extracted").mkdir(parents=True)
    (tmp_path / "projects" / "demo" / "knowledge" / "extracted" / "architecture.md").write_text("# A\ntexto\n")
    plain, shown = ayuda.build(config, "demo"), ayuda.build(config, "demo", render_mode=True)
    assert plain[-1] == "También: /status, /persona, /detalle, /bien, /mal, /buscar, /grep, /leer (sin modelo), /copiar, salir."
    assert shown[-1] == ("También: /status, /persona, /modo, /detalle, /tokens, /bien, /mal, /buscar, /grep, /leer (sin modelo), "
                         "/importar, /adjuntar, /copiar, salir.")


def test_huellas_intactas():
    baseline.reset_cache()
    assert baseline.compute_prompt_hash() == "a447c50efa60" and baseline.compute_minga_hash() == "3fe7f95c1761"
