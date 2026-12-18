"""`minka --new-project` completo: STACK detectado, COMPLIANCE, repos (relativos a REPOS_ROOT
o absolutos), modo no interactivo, colisión, ruta inexistente y doctor al final. Sin red."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from minka import config_loader
from minka import main as minka_main
from minka.config_loader import config
from minka.core import project_scaffold as ps


@pytest.fixture
def world(tmp_path, monkeypatch):
    # El flujo llama a set_project(), que muta `config` in place: se restaura entero al salir
    # para que el resto de la suite no herede el proyecto temporal (STACK, REPOS…).
    saved = dict(config.__dict__)
    yield _build_world(tmp_path, monkeypatch)
    config.__dict__.clear()
    config.__dict__.update(saved)


def _build_world(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "config_local.py").write_text('LLM_BACKEND = "anthropic"\n', encoding="utf-8")
    (data / ".env").write_text("", encoding="utf-8")
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(config, "PROJECTS_DIR", data / "projects", raising=False)
    monkeypatch.setattr(config, "ACTIVE_CONTEXT_DIR", None, raising=False)
    monkeypatch.setattr(config, "REPOS_ROOT", None, raising=False)
    monkeypatch.setattr(config, "USE_BEDROCK", False, raising=False)
    # set_project (doctor del proyecto nuevo) relee config_local desde el DATA_DIR base.
    monkeypatch.setattr(config_loader._base, "DATA_DIR", data)
    monkeypatch.setattr(config_loader._base, "PROJECTS_DIR", data / "projects")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")

    clones = tmp_path / "clones"
    repos = {}
    for name, marker in (("svc-go", "go.mod"), ("svc-py", "pyproject.toml"), ("svc-node", "package.json")):
        (clones / name / "src").mkdir(parents=True)
        (clones / name / marker).write_text("x\n", encoding="utf-8")
        repos[name] = clones / name
    elsewhere = tmp_path / "elsewhere" / "svc-other"
    (elsewhere / "src").mkdir(parents=True)
    (elsewhere / "go.mod").write_text("x\n", encoding="utf-8")
    repos["other"] = elsewhere
    return dict(data=data, repos=repos, clones=clones)


def _run(args, **kw):
    return CliRunner().invoke(minka_main.app, args, **kw)


def _cfg(world, name) -> str:
    return (world["data"] / "projects" / name / "config.py").read_text(encoding="utf-8")


def test_detect_stack():
    assert ps.detect_stack(Path("/no/existe")) is None


def test_detect_stack_por_marcadores(world):
    r = world["repos"]
    assert ps.detect_stack(r["svc-go"]) == "go"
    assert ps.detect_stack(r["svc-py"]) == "python"
    assert ps.detect_stack(r["svc-node"]) == "node"
    assert ps.detect_stack(world["clones"]) is None


def test_plan_repos_relativo_absoluto(world):
    r = world["repos"]
    rel, root = ps.plan_repos({"a": str(r["svc-go"]), "b": str(r["svc-py"])}, None)
    assert rel == {"a": "svc-go", "b": "svc-py"} and root == str(world["clones"])
    rel2, root2 = ps.plan_repos({"a": str(r["svc-go"])}, str(world["clones"]))
    assert rel2 == {"a": "svc-go"} and root2 is None
    abs_, root3 = ps.plan_repos({"a": str(r["svc-go"]), "o": str(r["other"])}, None)
    assert abs_ == {"a": str(r["svc-go"]), "o": str(r["other"])} and root3 is None
    # Raíz configurada real pero distinta → absolutas y nada que fijar.
    abs2, root4 = ps.plan_repos({"a": str(r["svc-go"])}, str(r["other"].parent))
    assert abs2["a"] == str(r["svc-go"]) and root4 is None
    # Raíz configurada inexistente (placeholder de la plantilla) → como si no existiera.
    rel3, root5 = ps.plan_repos({"a": str(r["svc-go"])}, "/no/existe/raiz")
    assert rel3 == {"a": "svc-go"} and root5 == str(world["clones"])


def test_no_interactivo_python_detectado_y_relativo(world):
    result = _run(["--new-project", "py-demo", "--repo", f"app={world['repos']['svc-py']}", "--yes"])
    assert result.exit_code == 0, result.output
    text = _cfg(world, "py-demo")
    assert 'STACK = "python"' in text and "COMPLIANCE = []" in text
    assert "'app': 'svc-py'" in text and "svc-pos" not in text
    local = (world["data"] / "config_local.py").read_text(encoding="utf-8")
    assert "REPOS_ROOT = " in local and str(world["clones"]) in local
    assert "REPOS_ROOT" in result.output  # el panel de Rich puede partir la frase
    # doctor del proyecto y siguiente paso, sin lanzar el indexado
    assert "✓ Repos" in result.output and "--index-repos --project py-demo" in result.output
    assert "Proyecto activo" in result.output


def test_no_interactivo_go_con_pci_y_node(world):
    result = _run(["--new-project", "go-demo", "--repo", f"pos={world['repos']['svc-go']}", "--compliance", "pci", "--yes"])
    assert result.exit_code == 0, result.output
    text = _cfg(world, "go-demo")
    assert 'STACK = "go"' in text and 'COMPLIANCE = ["pci"]' in text
    result = _run(["--new-project", "node-demo", "--repo", f"web={world['repos']['svc-node']}", "--yes"])
    assert result.exit_code == 0, result.output
    assert 'STACK = "node"' in _cfg(world, "node-demo")


def test_repos_en_carpetas_distintas_quedan_absolutos(world):
    r = world["repos"]
    result = _run(
        ["--new-project", "mix", "--repo", f"a={r['svc-go']}", "--repo", f"o={r['other']}", "--stack", "go", "--yes"]
    )
    assert result.exit_code == 0, result.output
    text = _cfg(world, "mix")
    assert str(r["svc-go"]) in text and str(r["other"]) in text
    assert "REPOS_ROOT" not in (world["data"] / "config_local.py").read_text(encoding="utf-8")


def test_stack_explicito_gana_y_stack_invalido_falla(world):
    result = _run(["--new-project", "forzado", "--repo", f"app={world['repos']['svc-py']}", "--stack", "go", "--yes"])
    assert result.exit_code == 0 and 'STACK = "go"' in _cfg(world, "forzado")
    result = _run(["--new-project", "malo", "--repo", f"app={world['repos']['svc-py']}", "--stack", "rust", "--yes"])
    assert result.exit_code == 2 and "STACK inválido" in result.output
    assert not (world["data"] / "projects" / "malo").exists()


def test_colision_no_sobrescribe(world):
    assert _run(["--new-project", "dup", "--repo", f"app={world['repos']['svc-py']}", "--yes"]).exit_code == 0
    before = _cfg(world, "dup")
    result = _run(["--new-project", "dup", "--repo", f"app={world['repos']['svc-go']}", "--yes"])
    assert result.exit_code == 1 and "ya existe" in result.output
    assert _cfg(world, "dup") == before


def test_ruta_inexistente_no_crea_nada(world):
    result = _run(["--new-project", "roto", "--repo", "app=/no/existe", "--yes"])
    assert result.exit_code == 2 and "no existe" in result.output
    assert not (world["data"] / "projects" / "roto").exists()
    result = _run(["--new-project", "roto", "--repo", "sin-igual", "--yes"])
    assert result.exit_code == 2 and "alias=ruta" in result.output


def test_sin_nombre_con_yes_falla(world):
    result = _run(["--new-project", "--yes"])
    assert result.exit_code == 2


def test_interactivo_pregunta_y_valida_rutas(world):
    entrada = "\n".join(
        [
            "app",  # alias
            "/no/existe",  # ruta inválida → vuelve a pedir
            str(world["repos"]["svc-py"]),  # ruta válida
            "",  # fin de repos
            "",  # STACK: Enter = detectado (python)
            "s",  # PCI sí
            "",  # RAG: Enter = sí
            "",  # resumen: Enter = crear
        ]
    ) + "\n"
    result = _run(["--new-project", "inter"], input=entrada)
    assert result.exit_code == 0, result.output
    text = _cfg(world, "inter")
    assert 'STACK = "python"' in text and 'COMPLIANCE = ["pci"]' in text and "'app': 'svc-py'" in text
    assert "esa ruta no existe" in result.output and "detectado: python" in result.output


def test_interactivo_go_pregunta_core_module(world):
    # repos → STACK (Enter = go) → PCI no → RAG (Enter = sí) → CORE_MODULE_NAME → resumen (Enter = crear)
    entrada = "\n".join(["pos", str(world["repos"]["svc-go"]), "", "", "n", "", "svc-core", ""]) + "\n"
    result = _run(["--new-project", "gointer"], input=entrada)
    assert result.exit_code == 0, result.output
    text = _cfg(world, "gointer")
    assert 'STACK = "go"' in text and "COMPLIANCE = []" in text and 'CORE_MODULE_NAME = "svc-core"' in text


def test_placeholder_de_repos_root_se_reemplaza(world, monkeypatch):
    """`minka init` deja REPOS_ROOT con una carpeta de ejemplo inexistente: --new-project la
    sustituye por la carpeta real y deja los repos relativos."""
    local = world["data"] / "config_local.py"
    local.write_text('LLM_BACKEND = "anthropic"\nREPOS_ROOT = "~/ruta/donde/clonas/los/repos"\n', encoding="utf-8")
    result = _run(["--new-project", "ph", "--repo", f"app={world['repos']['svc-py']}", "--yes"])
    assert result.exit_code == 0, result.output
    text = local.read_text(encoding="utf-8")
    assert text.count("REPOS_ROOT = ") == 1 and str(world["clones"]) in text and "~/ruta" not in text
    assert "'app': 'svc-py'" in _cfg(world, "ph")
    # Una raíz real distinta se respeta: los repos quedan absolutos.
    other = world["repos"]["other"].parent
    local.write_text(f'LLM_BACKEND = "anthropic"\nREPOS_ROOT = {str(other)!r}\n', encoding="utf-8")
    monkeypatch.setattr(config, "REPOS_ROOT", str(other), raising=False)
    result = _run(["--new-project", "ph2", "--repo", f"app={world['repos']['svc-py']}", "--yes"])
    assert result.exit_code == 0, result.output
    assert str(world["repos"]["svc-py"]) in _cfg(world, "ph2")
    assert local.read_text(encoding="utf-8").count("REPOS_ROOT = ") == 1


def test_rag_por_defecto_si_y_no_rag(world):
    result = _run(["--new-project", "rag-si", "--repo", f"app={world['repos']['svc-py']}", "--yes"])
    assert result.exit_code == 0, result.output
    assert "RAG_ENABLED = True" in _cfg(world, "rag-si") and "--index-repos --project rag-si" in result.output
    result = _run(["--new-project", "rag-no", "--repo", f"app={world['repos']['svc-py']}", "--yes", "--no-rag"])
    assert result.exit_code == 0, result.output
    assert "RAG_ENABLED = False" in _cfg(world, "rag-no")
    assert "RAG desactivado" in result.output and "RAG_ENABLED = True" in result.output


def test_rag_interactivo(world):
    entrada = "\n".join(["app", str(world["repos"]["svc-py"]), "", "", "n", "n", ""]) + "\n"  # último: crear
    result = _run(["--new-project", "rag-inter"], input=entrada)
    assert result.exit_code == 0, result.output
    assert "RAG_ENABLED = False" in _cfg(world, "rag-inter") and "RAG: no" in result.output
    entrada = "\n".join(["app", str(world["repos"]["svc-py"]), "", "", "n", "", ""]) + "\n"  # Enter = sí; crear
    result = _run(["--new-project", "rag-default"], input=entrada)
    assert result.exit_code == 0 and "RAG_ENABLED = True" in _cfg(world, "rag-default")


def test_index_repos_con_rag_apagado_falla_claro(world, monkeypatch):
    monkeypatch.setattr(config, "RAG_ENABLED", False, raising=False)
    for flag in ("--index-repos", "--index-knowledge"):
        result = _run([flag])
        assert result.exit_code == 1, result.output
        assert "RAG desactivado" in result.output and "RAG_ENABLED = True" in result.output
        assert "completado" not in result.output and "Indexado" not in result.output


def test_index_repos_reporta_error_del_indexer(world, monkeypatch):
    monkeypatch.setattr(config, "RAG_ENABLED", True, raising=False)
    from minka.core.tools.rag import indexer

    monkeypatch.setattr(indexer, "index_repos", lambda cfg, only_changed=True, **kw: {"error": "sin chromadb"})
    result = _run(["--index-repos"])
    assert result.exit_code == 1 and "no se completó" in result.output and "completado." not in result.output
    monkeypatch.setattr(indexer, "index_repos", lambda cfg, only_changed=True, **kw: {"files": 2, "chunks": 5, "errors": 0, "repos": {}})
    result = _run(["--index-repos"])
    assert result.exit_code == 0 and "Indexado de código completado" in result.output


def test_create_project_sin_repos_mantiene_plantilla(world):
    r = ps.create_project("plain")
    text = _cfg(world, "plain")
    assert "# STACK" in text and "# COMPLIANCE" in text and "svc-pos" in text
    assert r["repos"] == {} and r["repos_root"] is None
    assert any("REPOS_ROOT" in s for s in r["next_steps"])


# --- 0.9.0: onboarding (opciones visibles, validación al teclear, resumen y stack sin go en silencio) ---


def _flat(result) -> str:
    """Salida sin los saltos que mete el ancho de la terminal de prueba."""
    return " ".join(result.output.split())


def _bare_repo(world, name: str, *markers: str) -> Path:
    repo = world["clones"] / name
    repo.mkdir()
    for marker in markers:
        (repo / marker).write_text("x\n", encoding="utf-8")
    return repo


def _exists(world, name: str) -> bool:
    return (world["data"] / "projects" / name).exists()


def test_opciones_visibles_al_renderizar():
    import io

    from rich.console import Console

    for options in ("go/python/node", "s/N", "S/n", "bedrock/anthropic"):
        out = io.StringIO()
        Console(file=out, width=80).print(f"[bold]Pregunta[/bold] {minka_main._opts(options)}: ")
        assert out.getvalue().strip() == f"Pregunta [{options}]:"


def test_opciones_visibles_en_el_alta(world):
    entrada = "\n".join(["app", str(world["repos"]["svc-py"]), "", "", "", "", ""]) + "\n"
    result = _run(["--new-project", "visibles"], input=entrada)
    assert result.exit_code == 0, result.output
    for hint in ("[go/python/node]", "[s/N]", "[S/n]"):
        assert hint in result.output, hint


def test_opciones_visibles_en_init(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "nuevo")
    result = _run(["init"], input="\n\n\n")  # sin repos, backend y perfil por Enter
    assert result.exit_code == 0, result.output
    assert "[bedrock/anthropic]" in result.output


def test_nombre_invalido_se_repregunta_al_teclearlo(world):
    assert _run(["--new-project", "ya-esta", "--repo", f"app={world['repos']['svc-py']}", "--yes"]).exit_code == 0
    entrada = "\n".join(
        ["Mi Proyecto", "", "_template", "ya-esta", "bueno", "app", str(world["repos"]["svc-py"]), "", "", "", "", ""]
    ) + "\n"
    result = _run(["--new-project"], input=entrada)
    assert result.exit_code == 0, result.output
    flat = _flat(result)
    assert "Nombre inválido: 'Mi Proyecto'" in flat and "Nombre inválido: ''" in flat
    assert "Nombre inválido: '_template'" in flat and "El proyecto 'ya-esta' ya existe." in flat
    assert "'app': 'svc-py'" in _cfg(world, "bueno")
    assert flat.index("Nombre inválido: 'Mi Proyecto'") < flat.index("Repos del proyecto")  # antes de pedir lo demás


def test_nombre_invalido_por_argumento(world):
    # Interactivo: se repregunta antes de pedir repos. Con --yes: falla como siempre, sin crear nada.
    entrada = "\n".join(["arreglado", "app", str(world["repos"]["svc-py"]), "", "", "", "", ""]) + "\n"
    result = _run(["--new-project", "Mal Nombre"], input=entrada)
    assert result.exit_code == 0, result.output
    assert _exists(world, "arreglado") and "Nombre inválido: 'Mal Nombre'" in _flat(result)
    result = _run(["--new-project", "Mal Nombre", "--repo", f"app={world['repos']['svc-py']}", "--yes"])
    assert result.exit_code == 1 and "Nombre inválido" in result.output
    assert sorted(p.name for p in (world["data"] / "projects").iterdir()) == ["arreglado"]


def test_alias_rechaza_rutas_espacios_y_duplicados(world):
    py, go = str(world["repos"]["svc-py"]), str(world["repos"]["svc-go"])
    entrada = "\n".join(
        [
            py,  # una ruta donde va el alias
            "mi repo",  # espacios
            "=" + py,  # alias vacío
            "app",
            py,
            "app",  # duplicado
            f"app={go}",  # duplicado en una línea
            "",  # fin de repos
            "",  # STACK: Enter = python
            "",  # PCI
            "",  # RAG
            "",  # crear
        ]
    ) + "\n"
    result = _run(["--new-project", "alias-demo"], input=entrada)
    assert result.exit_code == 0, result.output
    flat = _flat(result)
    assert "eso parece una ruta" in flat and "el alias no lleva espacios" in flat
    assert "falta el alias" in flat and flat.count("el alias 'app' ya está en la lista") == 2
    text = _cfg(world, "alias-demo")
    assert "'app': 'svc-py'" in text and "svc-go" not in text and "mi repo" not in text


def test_alias_igual_ruta_en_una_linea_y_confirmacion_por_repo(world):
    py, node = str(world["repos"]["svc-py"]), str(world["repos"]["svc-node"])
    entrada = "\n".join(
        [
            f"app={py}",
            "web = /no/existe",  # alias válido, ruta no: pide solo la ruta
            node,
            "",  # fin de repos
            "python",  # stacks distintos: hay que elegir
            "",  # PCI
            "",  # RAG
            "",  # crear
        ]
    ) + "\n"
    result = _run(["--new-project", "una-linea"], input=entrada)
    assert result.exit_code == 0, result.output
    flat = _flat(result)
    assert "✓ app →" in flat and "✓ web →" in flat and "ruta de web:" in flat
    assert flat.count("otro alias (Enter para terminar):") == 2 and flat.count(" alias: ") == 1
    text = _cfg(world, "una-linea")
    assert "'app': 'svc-py'" in text and "'web': 'svc-node'" in text


def test_stack_sin_marcador_exige_eleccion(world):
    repo = _bare_repo(world, "svc-raro")
    entrada = "\n".join(["api", str(repo), "", "", "java", "python", "", "", ""]) + "\n"
    result = _run(["--new-project", "sin-marca"], input=entrada)
    assert result.exit_code == 0, result.output
    flat = _flat(result)
    assert "Ningún repo tiene un marcador de stack reconocido" in flat
    assert "Hace falta elegir uno: go, python, node." in flat  # Enter no vale
    assert "'java' no es una opción: go, python, node." in flat  # se repregunta, no aborta
    assert "Enter = " not in flat and "detectado:" not in flat
    assert 'STACK = "python"' in _cfg(world, "sin-marca")


def test_stacks_distintos_exigen_eleccion(world):
    r = world["repos"]
    entrada = "\n".join([f"a={r['svc-go']}", f"b={r['svc-py']}", "", "", "go", "", "", "", ""]) + "\n"
    result = _run(["--new-project", "mezcla"], input=entrada)
    assert result.exit_code == 0, result.output
    flat = _flat(result)
    assert "Los repos tienen stacks distintos (a=go, b=python)" in flat and "Hace falta elegir uno" in flat
    assert "aviso: STACK = go, pero los marcadores dicen otra cosa en: b=python." in flat
    assert 'STACK = "go"' in _cfg(world, "mezcla")


def test_detecta_en_todos_los_repos_no_solo_el_primero(world):
    repo = _bare_repo(world, "svc-docs")
    entrada = "\n".join([f"docs={repo}", f"app={world['repos']['svc-py']}", "", "", "", "", ""]) + "\n"
    result = _run(["--new-project", "todos"], input=entrada)
    assert result.exit_code == 0, result.output
    assert "detectado: python" in result.output and 'STACK = "python"' in _cfg(world, "todos")


def test_pci_y_rag_repreguntan_ante_un_valor_no_reconocido(world):
    entrada = "\n".join(["app", str(world["repos"]["svc-py"]), "", "", "java", "s", "quizá", "n", ""]) + "\n"
    result = _run(["--new-project", "repregunta"], input=entrada)
    assert result.exit_code == 0, result.output
    assert _flat(result).count("No entendí la respuesta: escribe s o n.") == 2
    text = _cfg(world, "repregunta")
    assert 'COMPLIANCE = ["pci"]' in text and "RAG_ENABLED = False" in text


def test_resumen_antes_de_crear_y_cancelacion(world):
    base = ["app", str(world["repos"]["svc-py"]), "", "", "s", "n"]
    result = _run(["--new-project", "resumen"], input="\n".join(base + ["tal vez", "n"]) + "\n")
    assert result.exit_code == 1, result.output
    flat = _flat(result)
    for piece in ("Resumen", "Nombre : resumen", "Repos : app →", "STACK : python", "PCI : sí", "RAG : no"):
        assert piece in flat, piece
    assert "No entendí la respuesta" in flat and "Cancelado: no se creó nada." in flat
    assert flat.index("Resumen") < flat.index("¿Crear el proyecto?")
    assert not _exists(world, "resumen") and "Proyecto 'resumen' creado" not in result.output
    result = _run(["--new-project", "resumen"], input="\n".join(base + ["s"]) + "\n")
    assert result.exit_code == 0 and _exists(world, "resumen")


def test_todo_por_flags_no_pregunta_ni_confirma(world):
    args = ["--repo", f"app={world['repos']['svc-py']}", "--stack", "python", "--compliance", "pci"]
    result = _run(["--new-project", "flags-rag", *args, "--rag"], input="")
    assert result.exit_code == 0, result.output
    assert "Resumen" not in result.output and "¿Crear el proyecto?" not in result.output
    result = _run(["--new-project", "flags-yes", *args, "--yes"], input="")
    assert result.exit_code == 0, result.output
    assert "Resumen" not in result.output and "¿Crear el proyecto?" not in result.output and "aviso:" not in result.output
    assert 'STACK = "python"' in _cfg(world, "flags-yes") and 'COMPLIANCE = ["pci"]' in _cfg(world, "flags-yes")


def test_yes_sin_marcador_mantiene_go_con_aviso(world):
    repo = _bare_repo(world, "svc-nada")
    result = _run(["--new-project", "yes-go", "--repo", f"api={repo}", "--yes"])
    assert result.exit_code == 0, result.output
    assert 'STACK = "go"' in _cfg(world, "yes-go")
    flat = _flat(result)
    assert "aviso: ningún repo tiene un marcador de stack reconocido: se usa STACK = go por defecto" in flat
    assert "--stack python|node" in flat


def test_yes_usa_el_marcador_de_otro_repo_si_el_primero_no_tiene(world):
    repo = _bare_repo(world, "svc-vacio")
    args = ["--repo", f"docs={repo}", "--repo", f"app={world['repos']['svc-py']}", "--yes"]
    result = _run(["--new-project", "yes-otro", *args])
    assert result.exit_code == 0, result.output
    assert 'STACK = "python"' in _cfg(world, "yes-otro")
    assert "se usa STACK = python, detectado en app." in _flat(result)
    # El primer repo con marcador sigue mandando, como siempre; la mezcla solo añade el aviso.
    r = world["repos"]
    result = _run(["--new-project", "yes-mix", "--repo", f"a={r['svc-go']}", "--repo", f"b={r['svc-py']}", "--yes"])
    assert result.exit_code == 0 and 'STACK = "go"' in _cfg(world, "yes-mix")
    assert "los marcadores dicen otra cosa en: b=python." in _flat(result)


def test_aviso_si_el_stack_elegido_difiere_del_detectado(world):
    result = _run(["--new-project", "difiere", "--repo", f"app={world['repos']['svc-py']}", "--stack", "go", "--yes"])
    assert result.exit_code == 0 and 'STACK = "go"' in _cfg(world, "difiere")
    assert "aviso: STACK = go, pero los marcadores dicen otra cosa en: app=python." in _flat(result)
    result = _run(["--new-project", "coincide", "--repo", f"app={world['repos']['svc-py']}", "--stack", "python", "--yes"])
    assert result.exit_code == 0 and "aviso:" not in result.output


@pytest.mark.parametrize("marker", ["pom.xml", "build.gradle", "build.gradle.kts", "Cargo.toml"])
def test_aviso_de_marcador_no_soportado(world, marker):
    repo = _bare_repo(world, "svc-otro", marker)
    result = _run(["--new-project", "no-soportado", "--repo", f"api={repo}", "--yes"])
    assert result.exit_code == 0, result.output  # no falla: los scripts existentes siguen pasando
    flat = _flat(result)
    assert f"aviso: api tiene {marker}:" in flat and "solo go, python y node" in flat
    assert 'STACK = "go"' in _cfg(world, "no-soportado")
    entrada = "\n".join(["api", str(repo), "", "node", "", "", ""]) + "\n"
    result = _run(["--new-project", "no-soportado-i"], input=entrada)
    assert result.exit_code == 0, result.output
    assert f"aviso: api tiene {marker}:" in _flat(result) and 'STACK = "node"' in _cfg(world, "no-soportado-i")


def test_survey_stacks(world):
    r = world["repos"]
    raro = _bare_repo(world, "svc-jvm", "pom.xml", "build.gradle")
    survey = ps.survey_stacks({"a": str(r["svc-go"]), "b": str(r["svc-py"]), "j": str(raro)})
    assert survey.detected == {"a": "go", "b": "python", "j": None}
    assert survey.stacks == ["go", "python"] and survey.single is None
    assert survey.mismatches("go") == {"b": "python"} and survey.mismatches("node") == {"a": "go", "b": "python"}
    assert survey.unsupported == {"j": ["pom.xml", "build.gradle"]} and survey.unsupported_only() == survey.unsupported
    solo = ps.survey_stacks({"b": str(r["svc-py"]), "j": str(raro)})
    assert solo.single == "python" and solo.mismatches("python") == {}
    vacio = ps.survey_stacks({})
    assert vacio.stacks == [] and vacio.single is None and vacio.mismatches("go") == {}
    # Un repo con marcador soportado y otro que no lo es: se avisa, pero no cuenta como "solo no soportado".
    mixto = _bare_repo(world, "svc-mixto", "go.mod", "Cargo.toml")
    both = ps.survey_stacks({"m": str(mixto)})
    assert both.detected == {"m": "go"} and both.unsupported == {"m": ["Cargo.toml"]} and both.unsupported_only() == {}


def test_validate_project_name():
    assert ps.validate_project_name("mi-proyecto") is None and ps.validate_project_name("a1") is None
    for bad in ("", "Mi Proyecto", "mi_proyecto", "-x", "x-", "x--y", "_template"):
        assert "Nombre inválido" in ps.validate_project_name(bad)


def test_minka_new_es_alias_de_new_project(world, monkeypatch):
    """0.10.1: `minka new` entra al mismo `_new_project_flow` con los mismos argumentos que --new-project."""
    repo = f"app={world['repos']['svc-py']}"
    llamadas: list[dict] = []
    real = minka_main._new_project_flow
    monkeypatch.setattr(minka_main, "_new_project_flow", lambda **kw: llamadas.append(kw))
    cola = ["alias-a", "--repo", repo, "--stack", "python", "--compliance", "pci", "--yes", "--no-rag"]
    viejo, nuevo = _run(["--new-project", *cola]), _run(["new", *cola])
    assert viejo.exit_code == 0 and nuevo.exit_code == 0, nuevo.output
    assert len(llamadas) == 2 and llamadas[0] == llamadas[1] and llamadas[0]["name"] == "alias-a"
    assert nuevo.output == viejo.output and "dev-agent" in nuevo.output  # mismo banner
    assert _run(["--new-project"]).exit_code == 0 and _run(["new"]).exit_code == 0
    assert llamadas[2] == llamadas[3] and llamadas[3]["name"] == "" and llamadas[3]["rag"] is None

    # De punta a punta con el flujo real: crea el proyecto y conserva los códigos de error.
    monkeypatch.setattr(minka_main, "_new_project_flow", real)
    result = _run(["new", "alias-b", "--repo", repo, "--compliance", "pci", "--yes"])
    assert result.exit_code == 0, result.output
    assert 'STACK = "python"' in _cfg(world, "alias-b") and 'COMPLIANCE = ["pci"]' in _cfg(world, "alias-b")
    assert "✓ Repos" in result.output and "--index-repos --project alias-b" in result.output
    assert _run(["new", "--yes"]).exit_code == 2  # nombre obligatorio con --yes
    assert _run(["new", "alias-b", "--repo", repo, "--yes"]).exit_code == 1  # ya existe


def test_minka_new_aparece_en_la_ayuda_y_es_comando_del_repl(world):
    ayuda = _run(["--help"])
    assert ayuda.exit_code == 0 and "new" in minka_main.cli_command_names()
    assert any(line.split()[1:2] == ["new"] for line in ayuda.output.splitlines() if line.startswith("│"))
    assert minka_main.is_shell_command("new") and not minka_main.is_shell_command("new endpoint para pagos")
