"""0.8.7 — el indexador resuelve la ruta real del repo (symlink) antes de guardar: los chunks llevan la misma ruta
canónica que read_file, grep_code y el verificador de citas. Solo cambia `indexer.index_repos`; nada de prompts,
schemas de tools, router ni agentes. Sin modelo ($0.00)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from minka.core import baseline
from minka.core.tools.rag.indexer import index_repos
from minka.core.tools.registry import ToolRegistry, _repo_roots
from test_indexer import _config, _repo, fake_chroma  # noqa: F401 — fixture compartida
from test_minga_040 import world  # noqa: F401 — fixture compartida
from test_presentacion_070 import GOLDEN_060, _scenarios

ROOT = Path(__file__).parents[1]


def _linked(tmp_path: Path) -> tuple[Path, Path]:
    """(ruta real del repo, symlink que apunta a ella), como `repos/<proyecto>/<repo>` del workspace."""
    real_dir = tmp_path / "clones"
    real_dir.mkdir()
    real = Path(os.path.realpath(_repo(real_dir)))
    links = tmp_path / "workspace" / "repos"
    links.mkdir(parents=True)
    link = links / "svc-demo"
    link.symlink_to(real, target_is_directory=True)
    return real, link


def test_una_raiz_symlink_se_indexa_con_la_ruta_real(fake_chroma, tmp_path):  # noqa: F811
    real, link = _linked(tmp_path)
    stats = index_repos(_config(link))
    assert stats["files"] == 2 and stats["errors"] == 0
    assert fake_chroma.files() == {str(real / "a.go"), str(real / "b.go")}
    assert not any(str(link) in f for f in fake_chroma.files())  # ninguna ruta del symlink
    assert not any("vendor" in f for f in fake_chroma.files())


def test_el_id_usa_la_ruta_resuelta(fake_chroma, tmp_path):  # noqa: F811
    real, link = _linked(tmp_path)
    index_repos(_config(link))
    assert fake_chroma.docs
    for id_, (_, meta) in fake_chroma.docs.items():
        assert id_ == f"demo:{meta['file']}:{meta['start_line']}"
        assert meta["file"].startswith(str(real) + os.sep) and str(link) not in id_


def test_la_ruta_indexada_es_la_misma_que_resuelven_las_tools(fake_chroma, tmp_path):  # noqa: F811
    real, link = _linked(tmp_path)
    index_repos(_config(link))
    root = _repo_roots({"demo": str(link)})["demo"]  # la raíz que usan read_file y grep_code
    assert root == real and all(Path(f).is_relative_to(root) for f in fake_chroma.files())


def test_reindexar_un_indice_viejo_purga_las_rutas_del_symlink_sin_duplicar(fake_chroma, tmp_path):  # noqa: F811
    real, link = _linked(tmp_path)
    for name in ("a.go", "b.go"):  # índice previo a 0.8.7: ruta del symlink en `file` y en el id
        old = str(link / name)
        fake_chroma.upsert(documents=["viejo"], ids=[f"demo:{old}:3"],
                           metadatas=[{"repo": "demo", "file": old, "start_line": 3, "blob_sha": "x"}])
    stats = index_repos(_config(link))
    assert stats["files"] == 2 and stats["purged"] == 2
    assert fake_chroma.files() == {str(real / "a.go"), str(real / "b.go")}
    assert not any(str(link) in id_ for id_ in fake_chroma.docs)
    again = index_repos(_config(link))  # la segunda corrida ya no tiene nada que hacer
    assert again["files"] == 0 and again["skipped"] == 2 and again["purged"] == 0


def test_symlink_y_ruta_real_dan_el_mismo_indice(fake_chroma, tmp_path):  # noqa: F811
    real, link = _linked(tmp_path)
    index_repos(_config(link))
    ids = set(fake_chroma.docs)
    again = index_repos(_config(real))
    assert again["skipped"] == 2 and again["files"] == 0 and set(fake_chroma.docs) == ids


def test_schema_de_semantic_search_y_huellas_intactos():
    schema = next(t for t in ToolRegistry.schemas_for(["semantic_search"]) if t["name"] == "semantic_search")
    assert sorted(schema["input_schema"]["properties"]) == ["collection", "n_results", "query", "repo_filter"]
    baseline.reset_cache()
    motor = (ROOT / "baseline" / "prompt_hash_motor.txt").read_text().strip()
    assert motor == "a447c50efa60" and baseline.compute_prompt_hash() == motor
    assert baseline.compute_minga_hash() == "3fe7f95c1761"


def test_crudo_quiet_json_out_y_bridge_byte_identicos_a_086(world, tmp_path, monkeypatch):  # noqa: F811
    outs = _scenarios(world, tmp_path, monkeypatch)
    hashes = {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in outs.items()}
    assert hashes == GOLDEN_060, json.dumps(hashes, indent=1)
