"""0.8.9 — `minka knowledge check` avisa de fuentes desactualizadas (`fuente_desactualizada`): documentos de
`_sources.json` cuyas fuentes cambiaron desde la extracción. Es un aviso: no cambia el código de salida, y sin
manifiesto la salida es la de siempre. Repos git reales en tmp_path; sin modelo ($0.00)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from minka import main as minka_main
from minka.core import baseline
from minka.core.tools.analysis import citations as cit
from minka.core.tools.analysis import freshness
from test_freshness import _commit, _git, repo  # noqa: F401 — fixture y helpers compartidos
from test_knowledge_check import _apply
from test_knowledge_init import _run as _run_init
from test_knowledge_init import world  # noqa: F401 — fixture compartida

ROOT = Path(__file__).parents[1]
BLOQUE = "Fuentes desactualizadas"
DOC = "extracted/architecture.md"


def _project(tmp_path: Path, repo_path: Path, doc_text: str, sources: dict | None) -> SimpleNamespace:  # noqa: F811
    """Proyecto demo con un documento y, si `sources` no es None, su manifiesto."""
    projects = tmp_path / "projects"
    extracted = projects / "demo" / "knowledge" / "extracted"
    extracted.mkdir(parents=True)
    (extracted / "architecture.md").write_text(doc_text, encoding="utf-8")
    if sources is not None:
        manifest = {"schema_version": 1, "docs": {DOC: {"extracted_at": "2026-01-01", "sources": sources}}}
        (extracted / "_sources.json").write_text(json.dumps(manifest), encoding="utf-8")
    return SimpleNamespace(PROJECTS_DIR=projects, ACTIVE_PROJECT="demo", REPOS={"demo": str(repo_path)})


def _check():
    return CliRunner().invoke(minka_main.app, ["knowledge", "check"])


def _head(repo_path: Path) -> str:
    return _git(repo_path, "rev-parse", "--short=12", "HEAD")


def _solo_citas(cfg) -> str:
    """La salida de `knowledge check` antes de 0.8.9: el reporte de citas y nada más."""
    return cit.format_report(cit.check_project(cfg, "demo")) + "\n"


def test_manifiesto_al_dia_no_avisa(tmp_path, repo, monkeypatch):  # noqa: F811
    cfg = _project(tmp_path, repo, "ver gateway/sender.go:1\n", {"demo": {"commit": _head(repo), "paths": ["gateway/"]}})
    _apply(cfg, monkeypatch)
    result = _check()
    assert result.exit_code == 0, result.output
    assert BLOQUE not in result.output and result.output == _solo_citas(cfg)


def test_fuente_cambiada_avisa_y_sale_con_cero(tmp_path, repo, monkeypatch):  # noqa: F811
    base = _head(repo)
    _commit(repo, "gateway/sender.go", "package gateway\n\nfunc Send() {}\n", "cambia sender")
    _commit(repo, "gateway/extra.go", "package gateway\n", "archivo nuevo")
    cfg = _project(tmp_path, repo, "ver gateway/sender.go:1\n", {"demo": {"commit": base, "paths": ["gateway/"]}})
    _apply(cfg, monkeypatch)
    result = _check()
    assert result.exit_code == 0, result.output  # aviso, no fallo
    assert result.output.startswith(_solo_citas(cfg))  # el reporte de citas no cambia; el bloque va después
    bloque = result.output[len(_solo_citas(cfg)):]
    assert bloque.splitlines() == [
        "",
        "Fuentes desactualizadas (fuente_desactualizada; aviso, no afecta el resultado): 1 de 1 documentos",
        f"  {DOC} · extraído 2026-01-01 · 2 archivo(s) cambiado(s) · demo@{base}: 2",
    ]
    assert "sender.go" not in bloque and "extra.go" not in bloque  # compacto: nunca la lista de archivos


def test_cambio_fuera_de_las_rutas_declaradas_no_avisa(tmp_path, repo, monkeypatch):  # noqa: F811
    base = _head(repo)
    _commit(repo, "docs/nota.md", "hola\n", "fuera de gateway/")
    cfg = _project(tmp_path, repo, "ver gateway/sender.go:1\n", {"demo": {"commit": base, "paths": ["gateway/"]}})
    _apply(cfg, monkeypatch)
    result = _check()
    assert result.exit_code == 0 and result.output == _solo_citas(cfg)


def test_con_citas_rotas_el_aviso_sale_y_el_exit_sigue_en_uno(tmp_path, repo, monkeypatch):  # noqa: F811
    base = _head(repo)
    _commit(repo, "gateway/sender.go", "package gateway\n// v2\n", "cambia sender")
    cfg = _project(tmp_path, repo, "ver gateway/gone.go:1\n", {"demo": {"commit": base, "paths": ["gateway/"]}})
    _apply(cfg, monkeypatch)
    result = _check()
    assert result.exit_code == 1, result.output
    assert "inexistente=1" in result.output and BLOQUE in result.output


def test_sin_manifiesto_la_salida_es_identica_a_la_de_antes(tmp_path, repo, monkeypatch):  # noqa: F811
    _commit(repo, "gateway/sender.go", "package gateway\n// v2\n", "cambia sender")
    for texto, code in (("ver gateway/sender.go:1\n", 0), ("ver gateway/gone.go:1 y gateway/sender.go:1\n", 1)):
        cfg = _project(tmp_path / str(code), repo, texto, None)
        _apply(cfg, monkeypatch)
        monkeypatch.setattr(freshness, "check_freshness", lambda *a, **k: pytest.fail("sin manifiesto no se compara"))
        result = _check()
        assert result.exit_code == code and result.output == _solo_citas(cfg)
        assert freshness.source_notice(cfg, "demo") == ""


def test_commit_ausente_queda_sin_comparar_y_no_falla(tmp_path, repo, monkeypatch):  # noqa: F811
    cfg = _project(tmp_path, repo, "ver gateway/sender.go:1\n", {"demo": {"commit": "deadbeef", "paths": ["."]}})
    _apply(cfg, monkeypatch)
    (estado,) = freshness.check_freshness(cfg, "demo")
    assert estado.status == freshness.STATUS_UNKNOWN and "deadbeef" in estado.notes[0]
    result = _check()
    assert result.exit_code == 0 and result.exception is None
    assert result.output == _solo_citas(cfg)  # ninguna fuente cambió: sin bloque


def test_commit_ausente_se_cuenta_cuando_otro_documento_si_cambio(tmp_path, repo, monkeypatch):  # noqa: F811
    base = _head(repo)
    _commit(repo, "gateway/sender.go", "package gateway\n// v2\n", "cambia sender")
    cfg = _project(tmp_path, repo, "ver gateway/sender.go:1\n", {"demo": {"commit": base, "paths": ["gateway/"]}})
    path = freshness.manifest_path(cfg, "demo")
    data = json.loads(path.read_text())
    data["docs"]["extracted/otro.md"] = {"extracted_at": "2026-02-02", "sources": {"demo": {"commit": "deadbeef", "paths": ["."]}}}
    data["docs"]["extracted/ajeno.md"] = {"extracted_at": "2026-02-03", "sources": {"no-esta": {"commit": base, "paths": ["."]}}}
    path.write_text(json.dumps(data), encoding="utf-8")
    _apply(cfg, monkeypatch)
    result = _check()
    assert result.exit_code == 0, result.output
    assert "1 de 3 documentos" in result.output
    assert "… y 2 documento(s) sin comparar (commit de origen ausente o repo sin ruta)" in result.output
    assert "extracted/otro.md" not in result.output  # los no comparables no se listan uno a uno


@pytest.mark.parametrize("contenido", ["{no es json", json.dumps({"schema_version": 99, "docs": {}}), json.dumps({"schema_version": 1, "docs": {DOC: {"sources": {"demo": {}}}}})])
def test_manifiesto_ilegible_no_rompe_el_check(tmp_path, repo, monkeypatch, contenido):  # noqa: F811
    cfg = _project(tmp_path, repo, "ver gateway/sender.go:1\n", {})
    freshness.manifest_path(cfg, "demo").write_text(contenido, encoding="utf-8")
    _apply(cfg, monkeypatch)
    result = _check()
    assert result.exit_code == 0 and result.exception is None, result.output
    assert result.output.startswith(_solo_citas(cfg))
    assert "no se pudo leer _sources.json" in result.output and BLOQUE not in result.output


def test_init_apply_no_llama_al_aviso(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(freshness, "source_notice", lambda *a, **k: pytest.fail("init --apply no debe avisar"))
    result = _run_init(["knowledge", "init", "--project", "goproj", "--apply", "--yes"])
    assert result.exit_code == 0, result.output
    assert "rotas: 0" in result.output and BLOQUE not in result.output


def test_huellas_intactas():
    baseline.reset_cache()
    motor = (ROOT / "baseline" / "prompt_hash_motor.txt").read_text().strip()
    assert motor == "a447c50efa60" and baseline.compute_prompt_hash() == motor
    assert baseline.compute_minga_hash() == "3fe7f95c1761"
