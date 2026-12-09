"""Capa de presentación 0.2.20 (core/render.py): paneles por sección, color por cita y por marca,
pie de cobertura. Solo donde should_render da verdadero; en modo crudo la salida es la de siempre.
Console(record=True) forzando terminal; sin red ni modelo."""

from __future__ import annotations

import io
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console
from rich.text import Text

from minka import main as minka_main
from minka.config_loader import config
from minka.core import render
from minka.core.orchestrator.citation_check import CitationItem
from minka.core.orchestrator.orchestrator import Orchestrator
from minka.core.tools.analysis import citations as cit

SAMPLE = (Path(__file__).parent / "fixtures" / "demo" / "render_sample.md").read_text(encoding="utf-8")
ITEMS = [
    CitationItem("service/token_provider.go", 42, cit.STATUS_OK),
    CitationItem("gateway/sender.go", 47, cit.STATUS_SYMBOL_MOVED),
    CitationItem("service/token_provider.go", 75, cit.STATUS_OK),
    CitationItem("gateway/sender.go", 71, cit.STATUS_OK),
    CitationItem("service/missing_file.go", 10, cit.STATUS_MISSING),
    CitationItem("handlers/auth.go", None, cit.STATUS_OK),
]
GREEN, YELLOW, RED, DIM = "32", "33", "31", "2"
CITE = "38;2;60;196;160"  # 0.8.0: la cita verificada va en verde-azulado (render.COLOR_CITE; 0.8.2: #3cc4a0), ya no en verde


def _console(width: int = 90, **kw) -> Console:
    return Console(record=True, width=width, force_terminal=True, color_system="truecolor", file=io.StringIO(), **kw)


def _styled_with(ansi: str, code: str, token: str) -> bool:
    """El token aparece justo después de un SGR que incluye `code` (p.ej. 32 = verde)."""
    return re.search(r"\x1b\[(?:[0-9;]*;)?" + code + r"(?:;[0-9;]*)?m" + re.escape(token), ansi) is not None


def _render(text: str, width: int = 90, items=ITEMS, **kw) -> tuple[str, str]:
    console = _console(width, **kw)
    render.print_response(text, console, render=True, citations=items)
    return console.export_text(clear=False), console.export_text(styles=True)


# ---------------------------------------------------------------------------
# paneles
# ---------------------------------------------------------------------------


def test_paneles_por_seccion_con_titulo_a_la_izquierda():
    plain, _ = _render(SAMPLE)
    lines = plain.splitlines()
    assert lines[1].startswith("Dónde se resuelve el token")  # el h1 va fuera de los paneles, tras la regla
    titles = [ln for ln in lines if ln.startswith("╭─ ")]
    assert [t.split("─")[1].strip() for t in titles] == ["Respuesta directa", "Evidencia", "Riesgo"]
    assert plain.count("╰") == 3 and "## " not in plain


def test_sin_encabezados_un_solo_panel_y_fence_no_parte():
    h1, sections = render.split_sections("hola\n\n```md\n## no es sección\n```\nfin")
    assert h1 is None and len(sections) == 1 and "## no es sección" in sections[0][1]
    plain, _ = _render("hola\n\n```md\n## no es sección\n```\nfin")
    assert plain.count("╭") == 1 and "## no es sección" in plain
    h1, sections = render.split_sections("# Solo título\n\n## A\ncuerpo a\n### B\ncuerpo b")
    assert h1 == "Solo título" and [t for t, _ in sections] == ["A", "B"]


def test_marcas_y_nota_busqueda_siguen_dentro_del_panel():
    text = "## Dónde\nNo hay logon en pos/x.go:3 ⚠ no existe\n\n_Búsqueda sobre: pos@feature (+2 sobre master) · archivos: *.go_"
    plain, ansi = _render(text, items=[CitationItem("pos/x.go", 3, cit.STATUS_MISSING)])
    assert "pos/x.go:3 ⚠ no existe" in plain and "Búsqueda sobre: pos@feature" in plain
    assert plain.count("╭") == 1 and plain.index("Búsqueda sobre") < plain.index("╰")
    assert _styled_with(ansi, RED, "⚠ no existe") and _styled_with(ansi, DIM, "Búsqueda sobre:")


# ---------------------------------------------------------------------------
# color por cita y por marca
# ---------------------------------------------------------------------------


def test_color_por_estado_de_cita_en_prosa_y_tabla():
    _, ansi = _render(SAMPLE)
    assert _styled_with(ansi, CITE, "service/token_provider.go:42")  # verificada, en prosa y en la tabla
    assert ansi.count(f"\x1b[{CITE}mservice/token_provider.go:42") >= 1 and _styled_with(ansi, CITE, "gateway/sender.go:71")
    assert not _styled_with(ansi, GREEN, "service/token_provider.go:42") and not _styled_with(ansi, GREEN, "gateway/sender.go:71")
    assert _styled_with(ansi, YELLOW, "gateway/sender.go:47")  # símbolo lejano
    assert _styled_with(ansi, RED, "service/missing_file.go:10") and _styled_with(ansi, RED, "⚠ no existe")
    assert _styled_with(ansi, DIM, "Respuesta acotada; pide 'en detalle' para ampliar.")


def test_colorize_sin_linea_gris_marcas_ambar_desconocida_con_numero_cian_y_sin_numero_sin_color():
    styles = render.citation_styles(ITEMS)
    assert styles["handlers/auth.go"] == render.STYLE_INFO and styles["gateway/sender.go:47"] == render.STYLE_WARN
    t = Text("ver handlers/auth.go, otro/desconocido.go:9 y otro/sin_numero.go (solo knowledge: a.md:3) ⚠ sin fuente ⚠ símbolo a 7 líneas (doc: x.md)")
    render.colorize(t, styles)
    by_style = {str(s.style): t.plain[s.start:s.end] for s in t.spans}
    assert by_style[render.STYLE_INFO] in ("handlers/auth.go", "(doc: x.md)")
    assert any(t.plain[s.start:s.end] == "handlers/auth.go" and str(s.style) == render.STYLE_INFO for s in t.spans)
    assert [str(s.style) for s in t.spans if t.plain[s.start:s.end] == "otro/desconocido.go:9"] == [render.STYLE_CITE]  # 0.8.0
    assert not any(t.plain[s.start:s.end] == "otro/sin_numero.go" for s in t.spans)  # ruta sin número: sin color
    amber = {t.plain[s.start:s.end] for s in t.spans if str(s.style) == render.STYLE_WARN}
    assert amber == {"(solo knowledge: a.md:3)", "⚠ sin fuente", "⚠ símbolo a 7 líneas"}
    assert t.plain.count("⚠") == 2  # el texto no cambia


def test_no_color_conserva_las_palabras():
    """Con NO_COLOR (Console(no_color=True)) lo que llega al terminal no trae colores, pero sí las marcas."""
    console = _console(90, no_color=True)
    render.print_response(SAMPLE, console, render=True, citations=ITEMS)
    console.print(render.footer(RECORD, "breve", SimpleNamespace(said=1, refuted=1)))
    written = console.file.getvalue()
    plain = re.sub(r"\x1b\[[0-9;]*m", "", written)
    assert "service/missing_file.go:10 ⚠ no existe" in plain and "Respuesta directa" in plain
    assert "● architecture · breve │ $0.14 │ 0 s │ 2/4 citas │ ausencias 1 │ /detalle" in plain  # 0.2.23: pie visual
    assert not re.search(r"\x1b\[(?:[0-9;]*;)?3[1-7](?:;[0-9;]*)?m", written) and "\x1b[2m" in written


# ---------------------------------------------------------------------------
# modo crudo idéntico, terminales angostas
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", [SAMPLE, "# Título\n[rag] y `x`", "sin nada"])
def test_modo_crudo_es_byte_a_byte_el_de_print_result(text):
    a, b = _console(60), _console(60)
    render.print_result(text, a, render=False)
    render.print_response(text, b, render=False, citations=ITEMS)
    assert a.export_text(styles=True) == b.export_text(styles=True)
    assert "╭" not in b.export_text() and "─" not in b.export_text()


@pytest.mark.parametrize("width", [100, 60, 40])
def test_terminal_angosta_dentro_del_ancho_sin_duplicar_filas(width):
    """Dentro del ancho (bordes incluidos); una celda puede partirse en dos líneas, nunca duplicarse."""
    plain, _ = _render(SAMPLE, width=width)
    assert all(len(ln) <= width for ln in plain.splitlines())
    for row in ("Proveedor estático", "Proveedor SSO", "Uso en el sender"):
        assert plain.count(row) <= 1, (width, row)
    assert plain.count("Proveedor") == 2 and plain.count("sender") >= 2  # las filas siguen, aunque partidas
    assert plain.count("╭") == 3 and plain.count("service/missing_file.go:10 ⚠ no existe") == (1 if width >= 60 else 0)


# ---------------------------------------------------------------------------
# pie de cobertura
# ---------------------------------------------------------------------------

RECORD = {
    "plan": ["architecture_agent"], "router": "info_direct", "cost_usd": 0.14,
    "citations_total": 4, "citations_ok": 2, "citations_missing": 1, "claims_unsupported": 1, "claims_unread": 2,
}


def test_footer_palabras_y_colores():
    absences = SimpleNamespace(said=1, refuted=1, unclear=0)
    console = _console(200)
    console.print(render.footer(RECORD, "breve", absences))
    plain, ansi = console.export_text(clear=False), console.export_text(styles=True)
    # 0.2.23: pie visual ● agente · perfil │ coste │ tiempo │ ✓ N/M │ ausencias N │ /detalle (sin respaldo y declarado van a /detalle)
    assert plain.strip() == "● architecture · breve │ $0.14 │ 0 s │ 2/4 citas │ ausencias 1 │ /detalle"
    assert _styled_with(ansi, RED, "●") and _styled_with(ansi, RED, "ausencias 1")  # cita inexistente y ausencia refutada
    verde = render.footer({**RECORD, "citations_missing": 0, "citations_ok": 4, "claims_unsupported": 0, "claims_unread": 0}, "completo", None)
    console = _console(200)
    console.print(verde)
    plain, ansi = console.export_text(clear=False), console.export_text(styles=True)
    assert plain.strip() == "● architecture · completo │ $0.14 │ 0 s │ ✓ 4/4 │ /detalle"
    assert _styled_with(ansi, GREEN, "●") and _styled_with(ansi, GREEN, "✓ 4/4") and "declarado sin leer" not in plain
    console = _console(200)
    console.print(render.footer_text(RECORD, "breve", absences))  # la caída conserva el pie de texto de 0.2.22
    assert console.export_text(clear=False).strip() == "architecture · perfil breve · $0.14 · 0 s · citas 2/4 ok · 1 afirmación de 'no existe'; 1 contradicha por la búsqueda"


def test_print_footer_solo_en_modo_render_y_con_registro():
    orch = SimpleNamespace(last_run_record=RECORD, last_profile="breve", last_absences=None)
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=False)
        minka_main._print_footer(SimpleNamespace(last_run_record={}, last_profile="breve", last_absences=None), shown=True)
    assert cap.get() == ""
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=True)
    out = cap.get()
    assert "● architecture · breve │ 2/4 citas │ /detalle" in out and "$0.14" not in out  # 0.7.0: pie compacto por defecto
    flat = " ".join(out.split())  # bloque de excepciones (sin items: solo declaradas)
    assert "Revisa antes de confiar:" in flat and "2 afirmaciones citan archivos que no se abrieron en esta corrida" in flat


# ---------------------------------------------------------------------------
# datos: last_citation_items en el orquestador
# ---------------------------------------------------------------------------


def test_orquestador_conserva_los_items_de_cita(tmp_path, monkeypatch):
    repo = tmp_path / "svc"
    (repo / "service").mkdir(parents=True)
    (repo / "service" / "token.go").write_text("package service\n" * 50, encoding="utf-8")
    for key, value in (("USE_BEDROCK", False), ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False),
                       ("OUTPUT_DIR", tmp_path / "out"), ("REPOS", {"svc": str(repo)}), ("CITATION_CHECK_ENABLED", True)):
        monkeypatch.setattr(config, key, value, raising=False)
    o = Orchestrator()
    shown = o._record_turn("q", ["architecture_agent"], True, "Ver service/token.go:42, service/gone.go:3 y service/token.go")
    assert "service/gone.go:3 ⚠ no existe" in shown
    assert [(i.path, i.line, i.status) for i in o.last_citation_items] == [
        ("service/token.go", 42, cit.STATUS_OK), ("service/gone.go", 3, cit.STATUS_MISSING), ("service/token.go", None, cit.STATUS_OK),
    ]
    assert (o.last_citations_total, o.last_citations_missing, o.last_citations_ok) == (3, 1, 2)
    styles = render.citation_styles(o.last_citation_items)
    assert styles == {"service/token.go:42": render.STYLE_CITE, "service/gone.go:3": "red", "service/token.go": "dim"}


# -- títulos "N) **texto**" (0.2.28) -------------------------------------------------------------------

ONCE_DIEZ = (
    "El bug del dispatcher está cerrado: ahora despacha `CancelRequest` y `ReverseRequest` por separado.\n\n"
    "1) **Conclusión**\nEl bug está **cerrado en el código actual** (pos/gateway/dispatcher.go:40).\n\n"
    "2) **Hallazgos clave**\n- `BuildCancel()` devuelve su propio tipo.\n- No existen `CancelResponse` ni `PurchaseReverseResponse`.\n\n"
    "3) **Riesgos**\nNinguno observado.\n"
)


def test_titulos_numerados_en_negrita_parten_en_paneles_sin_numero_ni_negrita():
    h1, sections = render.split_sections(ONCE_DIEZ)
    assert h1 is None and [t for t, _ in sections] == [None, "Conclusión", "Hallazgos clave", "Riesgos"]
    assert sections[0][1].startswith("El bug del dispatcher está cerrado") and "1)" not in sections[1][1]
    plain, _ = _render(ONCE_DIEZ)
    titles = [ln.split("─")[1].strip() for ln in plain.splitlines() if ln.startswith("╭─ ")]
    assert titles == ["Conclusión", "Hallazgos clave", "Riesgos"] and plain.count("╰") == 4
    assert "1 Conclusión" not in plain and "**" not in plain
    # Variantes aceptadas: "N. **texto**", "**texto**", "**texto:**" y "**texto**:"; con ## sigue igual que hoy.
    variantes = "1. **Conclusión:**\na\n\n**Hallazgos clave**:\nb\n\n**Riesgos**\nc"
    assert [t for t, _ in render.split_sections(variantes)[1]] == ["Conclusión", "Hallazgos clave", "Riesgos"]
    con_hashes = ONCE_DIEZ.replace("1) **Conclusión**", "## Conclusión").replace("2) **Hallazgos clave**", "## Hallazgos clave").replace("3) **Riesgos**", "## Riesgos")
    assert [t for t, _ in render.split_sections(con_hashes)[1]] == [None, "Conclusión", "Hallazgos clave", "Riesgos"]


def test_lista_numerada_larga_negrita_aislada_y_fences_no_se_parten():
    lista = ("Pasos:\n\n1. **Leer** el gateway y confirmar que el dispatcher separa anulación de reverso.\n"
             "2. **Probar** una compra de 300 y un reverso en QA con el simulador.\n"
             "3. **Registrar** el resultado en el session_log.\n")
    assert [t for t, _ in render.split_sections(lista)[1]] == [None]  # viñetas con texto detrás: no son títulos
    aislada = "Resumen.\n\n**Importante**\nEl TTL llega por configuración.\n\nFin."
    assert [t for t, _ in render.split_sections(aislada)[1]] == [None]  # una sola negrita: no basta
    en_fence = "x\n\n```md\n**A**\n**B**\n```\n**C**\n"
    assert [t for t, _ in render.split_sections(en_fence)[1]] == [None]  # dentro del bloque no cuentan
    largo = "**" + "x" * 70 + "**\na\n\n**Corto**\nb"
    assert [t for t, _ in render.split_sections(largo)[1]] == [None]  # más de 60 caracteres: tampoco
    assert render.is_one_liner("**Solo una línea**") and render.split_sections("")[1] == [(None, "")]
