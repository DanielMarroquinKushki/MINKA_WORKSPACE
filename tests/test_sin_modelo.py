"""0.2.28 — comandos del REPL sin modelo (/buscar, /grep, /leer; core/sin_modelo.py). Repo y datos
SINTÉTICOS (ningún serial, KCV ni ruta real). Sin red ni modelo."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from minka import main as minka_main
from minka.config_loader import config
from minka.core import ayuda, shell, sin_modelo, trace_log
from minka.core.tools import registry

TOKEN_GO = (
    "package gateway\n\n// ResolveToken resuelve el token del comercio.\nfunc ResolveToken(id string) string {\n"
    "\treturn lookup(id)\n}\n\nfunc lookup(id string) string { return id }\n"
)
SERIAL_GO = "package k\n\n// terminal `Z9Y8X7W6V5U4T` de pruebas\nconst Serial = \"Z9Y8X7W6V5U4T\"\n"


@pytest.fixture
def repos(tmp_path, monkeypatch):
    pos = tmp_path / "pos"
    (pos / "gateway").mkdir(parents=True)
    (pos / "gateway" / "token.go").write_text(TOKEN_GO)
    (pos / "gateway" / "serial.go").write_text(SERIAL_GO)
    (pos / "gateway" / "largo.go").write_text("".join(f"// línea {i}\n" for i in range(1, 121)))
    (pos / ".env").write_text("SECRET=sintetico\n")
    hsm = tmp_path / "hsm"
    hsm.mkdir()
    (hsm / "kms.go").write_text("package hsm\nfunc lookup() {}\n")
    monkeypatch.setattr(config, "REPOS", {"pos": str(pos), "hsm": str(hsm)}, raising=False)
    monkeypatch.setattr(config, "RAG_ENABLED", False, raising=False)
    monkeypatch.setattr(config, "TRACE_ENABLED", False, raising=False)
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    return {"pos": pos, "hsm": hsm}


def _run(line: str) -> sin_modelo.LocalResult:
    return sin_modelo.run(line, config)


# -- /grep ---------------------------------------------------------------------------------------


def test_grep_en_un_repo_por_alias_y_en_todos(repos):
    r = _run("/grep ResolveToken pos")
    assert r.text.splitlines() == [
        "pos/gateway/token.go:3: // ResolveToken resuelve el token del comercio.",
        "pos/gateway/token.go:4: func ResolveToken(id string) string {",
    ]
    assert not r.is_error and not r.truncated and str(repos["pos"]) not in r.text  # ruta real → alias
    todos = _run("/grep lookup").text
    assert "## pos" in todos and "## hsm" in todos and "hsm/kms.go:2:" in todos and "pos/gateway/token.go:5:" in todos


def test_grep_sin_argumento_y_sin_repos(repos, monkeypatch):
    assert _run("/grep").text.startswith("Uso: /grep")
    monkeypatch.setattr(config, "REPOS", {}, raising=False)
    assert _run("/grep x").text.startswith("ERROR: no hay REPOS")


# -- /leer ---------------------------------------------------------------------------------------


def test_leer_por_alias_con_rango_y_una_linea(repos):
    r = _run("/leer pos/gateway/token.go:3-5")
    assert [ln.split("\t", 1)[0] for ln in r.text.splitlines()] == ["3", "4", "5"]
    assert "ResolveToken" in r.text and "package gateway" not in r.text
    assert _run("/leer pos/gateway/token.go:4").text.splitlines()[0].startswith("4\t")
    assert "package gateway" in _run("/leer pos/gateway/token.go").text


def test_leer_fuera_de_repos_y_excluido_se_rechazan(repos, tmp_path):
    fuera = tmp_path / "fuera.go"
    fuera.write_text("package fuera\n")
    r = _run(f"/leer {fuera}")
    assert r.is_error and "fuera de los repos configurados" in r.text and "package fuera" not in r.text
    r2 = _run("/leer pos/.env")
    assert r2.is_error and "excluido por política de seguridad" in r2.text and "sintetico" not in r2.text
    assert "fuera de los repos" in _run("/leer pos/../fuera.go").text or "sale del repo" in _run("/leer pos/../fuera.go").text


def test_serial_sintetico_sale_redactado_en_grep_y_leer(repos):
    for line in ("/leer pos/gateway/serial.go", "/grep Serial pos"):
        r = _run(line)
        assert "Z9Y8X7W6V5U4T" not in r.text and "[REDACTED:SERIAL]" in r.text, line


def test_recorte_a_60_lineas_y_a_4000_caracteres(repos, monkeypatch):
    r = _run("/leer pos/gateway/largo.go")
    assert r.truncated and r.text.endswith(sin_modelo.TRUNCATED)
    assert len(r.text.splitlines()) == sin_modelo.MAX_LINES + 1 and "línea 61" not in r.text
    monkeypatch.setattr(sin_modelo, "MAX_LINES", 1000)
    (repos["pos"] / "gateway" / "ancho.go").write_text("// " + "x" * 5000 + "\n")
    r2 = _run("/leer pos/gateway/ancho.go")
    assert r2.truncated and r2.chars <= sin_modelo.MAX_CHARS + len(sin_modelo.TRUNCATED) + 1


# -- /buscar -------------------------------------------------------------------------------------


def test_buscar_sin_rag_sin_chromadb_e_indice_vacio_dan_causa_y_sugieren_grep(repos, monkeypatch):
    r = _run("/buscar token del comercio")
    assert "RAG_ENABLED=False" in r.text and "/grep" in r.text and not r.is_error
    monkeypatch.setattr(config, "RAG_ENABLED", True, raising=False)
    monkeypatch.setattr(sin_modelo.importlib.util, "find_spec", lambda name: None)
    r2 = _run("/buscar token del comercio")
    assert "chromadb no está instalado" in r2.text and "/grep" in r2.text
    monkeypatch.setattr(sin_modelo.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setitem(registry._TOOLS, "semantic_search", SimpleNamespace(
        fn=lambda **kw: [{"error": f"Índice '{kw['collection']}' vacío — ejecuta --index-repos primero"}]))
    r3 = _run("/buscar token del comercio")
    assert "codebase: Índice 'codebase' vacío" in r3.text and "knowledge_docs:" in r3.text and "/grep" in r3.text
    monkeypatch.setitem(registry._TOOLS, "semantic_search", SimpleNamespace(fn=lambda **kw: (_ for _ in ()).throw(RuntimeError("roto"))))
    r4 = _run("/buscar algo")
    assert "no disponible (RuntimeError: roto)" in r4.text and "/grep" in r4.text


def test_buscar_con_resultados_muestra_alias_corto_y_knowledge_relativo(repos, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RAG_ENABLED", True, raising=False)
    monkeypatch.setattr(sin_modelo.importlib.util, "find_spec", lambda name: object())
    kn = tmp_path / "projects" / "demo" / "knowledge" / "extracted" / "architecture.md"

    def fake(**kw):
        if kw["collection"] == "codebase":
            return [{"file": str(repos["pos"] / "gateway" / "token.go"), "name": "ResolveToken", "repo": "pos",
                     "start_line": 4, "relevance": 0.91},
                    {"file": str(repos["hsm"] / "kms.go"), "name": "lookup", "repo": "hsm", "relevance": 0.42}]
        return [{"file": str(kn), "source": "demo", "name": "Tokens", "relevance": 0.7}]

    monkeypatch.setitem(registry._TOOLS, "semantic_search", SimpleNamespace(fn=fake))
    r = _run("/buscar token")
    assert "codebase: 2 resultado(s)" in r.text and "  pos/gateway/token.go:4  ResolveToken · pos · rel 0.91" in r.text
    assert "  hsm/kms.go  lookup · hsm · rel 0.42" in r.text
    assert "knowledge_docs: 1 resultado(s)" in r.text and "  knowledge/extracted/architecture.md  Tokens · rel 0.7" in r.text
    assert str(tmp_path) not in r.text and "/grep" not in r.text  # ninguna ruta absoluta


def test_buscar_descarta_baja_relevancia_y_autoguardados_y_sugiere_grep(repos, monkeypatch):
    monkeypatch.setattr(config, "RAG_ENABLED", True, raising=False)
    monkeypatch.setattr(sin_modelo.importlib.util, "find_spec", lambda name: object())

    def fake(**kw):
        if kw["collection"] == "codebase":
            return [{"file": str(repos["pos"] / "gateway" / "token.go"), "name": "lookup", "repo": "pos", "relevance": 0.29}]
        return [{"file": "/x/knowledge/team/session_log.md", "name": "2026-12-02 — Auto-guardado por inactividad (workspace guardian)", "relevance": 0.95},
                {"file": "/x/knowledge/team/session_log.md", "name": "2026-12-01 — auto-guardado por inactividad", "relevance": 0.80}]

    monkeypatch.setitem(registry._TOOLS, "semantic_search", SimpleNamespace(fn=fake))
    r = _run("/buscar token")
    assert r.text.splitlines() == [
        f"codebase: {sin_modelo.NO_RELEVANT}", f"knowledge_docs: {sin_modelo.NO_RELEVANT}", sin_modelo.SEARCH_HINT,
    ]
    # Justo en el umbral se conserva; sin relevancia (None) también; una sección normal del session_log también.
    def fake2(**kw):
        if kw["collection"] == "codebase":
            return [{"file": str(repos["pos"] / "gateway" / "token.go"), "name": "lookup", "repo": "pos", "relevance": 0.30},
                    {"file": str(repos["pos"] / "gateway" / "token.go"), "name": "sin_rel", "repo": "pos"}]
        return [{"file": "/x/knowledge/team/session_log.md", "name": "2026-11-25 — Intercambio de WK", "relevance": 0.5},
                {"file": "/x/knowledge/team/session_log.md", "name": "Auto-guardado por inactividad", "relevance": 0.9}]

    monkeypatch.setitem(registry._TOOLS, "semantic_search", SimpleNamespace(fn=fake2))
    r2 = _run("/buscar token")
    assert "codebase: 2 resultado(s)" in r2.text and "  pos/gateway/token.go  sin_rel · pos" in r2.text
    assert "knowledge_docs: 1 resultado(s)" in r2.text and "  knowledge/team/session_log.md  2026-11-25 — Intercambio de WK · rel 0.5" in r2.text
    assert "Auto-guardado" not in r2.text and "/grep" not in r2.text


def test_short_path_alias_resuelto_knowledge_y_sin_coincidencia(repos, tmp_path):
    link = tmp_path / "enlace"
    link.symlink_to(repos["pos"])
    assert sin_modelo._short_path(str(repos["pos"] / "gateway" / "token.go"), {"pos": str(link)}) == "pos/gateway/token.go"
    assert sin_modelo._short_path(str(link / "gateway" / "token.go"), {"pos": str(repos["pos"])}) == "pos/gateway/token.go"
    assert sin_modelo._short_path(str(repos["pos"]), {"pos": str(repos["pos"])}) == "pos"
    assert sin_modelo._short_path("/a/b/knowledge/extracted/x.md", {}) == "knowledge/extracted/x.md"
    assert sin_modelo._short_path("/otro/sitio/x.go", {"pos": str(repos["pos"]), "vacio": ""}) == "/otro/sitio/x.go"


# -- registro ------------------------------------------------------------------------------------


def test_trace_guarda_argumento_redactado_y_en_privado_solo_conteos(repos, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out", raising=False)
    assert trace_log.list_runs(config) == []
    _run("/grep ResolveToken pos")  # TRACE_ENABLED=False: nada en disco
    assert trace_log.list_runs(config) == []
    monkeypatch.setattr(config, "TRACE_ENABLED", True, raising=False)
    _run("/grep ResolveToken pos")
    runs = trace_log.list_runs(config)
    assert len(runs) == 1 and runs[0].name.startswith("local-")
    ev = json.loads(runs[0].read_text().splitlines()[0])
    assert ev["event"] == "tool" and ev["agent"] == "repl" and ev["name"] == "grep"
    assert ev["args"] == {"arg": "ResolveToken pos"} and ev["result_lines"] == 2 and ev["is_error"] is False
    monkeypatch.setattr(config, "PRIVATE_MODE", True, raising=False)
    _run("/leer pos/gateway/token.go:3-5")
    newest = [p for p in trace_log.list_runs(config) if p not in runs][0]
    ev2 = json.loads(newest.read_text().splitlines()[0])
    assert ev2["args"] == {"chars": len("pos/gateway/token.go:3-5")} and ev2["result_lines"] == 3
    assert "token.go" not in newest.read_text() and "ResolveToken" not in newest.read_text()


def test_nunca_lanza(repos, monkeypatch):
    monkeypatch.setitem(registry._TOOLS, "read_file", SimpleNamespace(fn=lambda **kw: (_ for _ in ()).throw(OSError("disco"))))
    r = _run("/leer pos/gateway/token.go")
    assert r.is_error and "OSError: disco" in r.text
    assert _run("/otro x").is_error and _run("").is_error
    assert sin_modelo.is_local_command("/GREP x") and not sin_modelo.is_local_command("grep x") and not sin_modelo.is_local_command("")


# -- REPL ----------------------------------------------------------------------------------------


class _Orch:
    def __init__(self):
        self.calls: list[str] = []
        self.memory = SimpleNamespace(turns=[])
        self.session_usd = 0.0
        self.quiet = False
        self.last_run_record = None
        self.budget = SimpleNamespace(ceiling=5.0)

    def run(self, task, **kw):
        self.calls.append(task)
        return "nunca"

    def _citation_index(self):
        return None

    def __len__(self):
        return len(self.memory.turns)


@pytest.fixture
def repl(repos, monkeypatch):
    orch = _Orch()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: orch)
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    monkeypatch.setattr(config, "MEMORIA_ENABLED", False, raising=False)
    return orch


def test_repl_ejecuta_los_tres_comandos_sin_modelo_ni_turnos(repl):
    result = CliRunner().invoke(
        minka_main.app, [], input="/grep ResolveToken pos\n/leer pos/gateway/token.go:4\n/buscar token\n/otro\nsalir\n"
    )
    assert result.exit_code == 0, result.output
    assert repl.calls == [] and repl.memory.turns == [] and repl.session_usd == 0.0
    assert "pos/gateway/token.go:4: func ResolveToken" in result.output
    assert re.search(r"\b4\s+func ResolveToken", result.output)  # Rich expande el tabulador; el prompt "> " precede
    assert "RAG_ENABLED=False" in result.output
    assert result.output.count(sin_modelo.LABEL) == 3
    assert "Comandos: /ayuda, /status" in result.output and "/buscar, /grep, /leer, /copiar, /bien" in result.output  # arranque
    assert "Comando desconocido. Disponibles: /ayuda" in result.output and "/buscar, /grep, /leer" in result.output.split("Comando desconocido")[1]


def test_repl_dibujo_roto_cae_a_print(repl, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("consola rota")

    original = minka_main.console.print
    monkeypatch.setattr(minka_main.console, "print", lambda *a, **k: boom() if a and a[0] == sin_modelo.LABEL else original(*a, **k))
    result = CliRunner().invoke(minka_main.app, [], input="/grep lookup hsm\nsalir\n")
    assert result.exit_code == 0 and "hsm/kms.go:2:" in result.output and sin_modelo.LABEL in result.output


def test_shortcuts_y_ayuda_mencionan_los_comandos():
    assert shell.SHORTCUTS.startswith("/ayuda ") and "/buscar /grep /leer" in shell.SHORTCUTS
    assert any("/buscar, /grep, /leer" in ln for ln in ayuda.build(config, None, None, None)) or ayuda.build(config, None, None, None) == [ayuda.NO_PROJECT]


def test_modo_crudo_un_pedido_no_intercepta_la_barra(repos, monkeypatch):
    orch = _Orch()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: orch)
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    result = CliRunner().invoke(minka_main.app, ["/grep ResolveToken pos", "--plain"])
    assert result.exit_code == 0, result.output
    assert orch.calls == ["/grep ResolveToken pos"] and sin_modelo.LABEL not in result.output
