"""0.2.23 — pie visual de una línea (core/render.py `footer`): punto por estado del verificador, barra de gasto de la
sesión, `ausencias N` solo con N > 0, solo el coste sin agente, recorte por ancho, NO_COLOR, modo crudo byte a byte y
caída al pie de texto. Solo donde should_render da verdadero. Sin red ni modelo."""

from __future__ import annotations

import io
import re
from types import SimpleNamespace

import pytest
from rich.console import Console

from minka import main as minka_main
from minka.config_loader import config
from minka.core import render
from minka.core.orchestrator.absence_check import Absence, AbsenceResult
from minka.core.orchestrator.citation_check import CitationItem
from minka.core.tools.analysis import citations as cit

GREEN, YELLOW, RED, DIM = "32", "33", "31", "2"

# Caso de referencia: architecture, perfil breve, $0.13, 19 s, 2/2 citas ok, 1 declarada sin leer.
RECORD = {"plan": ["architecture_agent"], "router": "info_direct", "cost_usd": 0.13, "duration_s": 19.2,
          "citations_total": 2, "citations_ok": 2, "citations_missing": 0, "claims_unread": 1}
ITEMS = [CitationItem("pos/gateway/credibanco_sender.go", 87, cit.STATUS_OK), CitationItem("pos/tool/common.go", 1346, cit.STATUS_OK)]
NONE = AbsenceResult(said=0, refuted=0, unclear=0, items=[])
SALUDO = {"plan": [], "router": "small_talk", "cost_usd": 0.0, "duration_s": 0.01}
REFERENCIA = "● architecture · breve │ $0.13 ▰▱▱▱▱▱▱▱▱▱ │ 19 s │ ✓ 2/2 │ /detalle"


def _console(width: int = 100, color: bool = True) -> Console:
    return Console(record=True, width=width, force_terminal=True, color_system="standard" if color else None, file=io.StringIO())


def _styled_with(ansi: str, code: str, token: str) -> bool:
    return re.search(r"\x1b\[(?:[0-9;]*;)?" + code + r"(?:;[0-9;]*)?m" + re.escape(token), ansi) is not None


def _footer(record=RECORD, profile="breve", absences=NONE, items=ITEMS, usd=0.13, ceiling=5.0, width=100) -> tuple[str, str]:
    # La consola es ancha a propósito: `width` es el ancho que el pie debe respetar, no el del renglón capturado.
    console = _console(200)
    console.print(render.footer(record, profile, absences, items=items, session_usd=usd, ceiling=ceiling, width=width))
    return console.export_text(clear=False).strip(), console.export_text(styles=True)


def test_caso_de_referencia_una_linea_exacta():
    plain, ansi = _footer()
    assert plain == REFERENCIA
    assert _styled_with(ansi, YELLOW, "●")  # 1 declarada sin leer → ámbar
    assert _styled_with(ansi, GREEN, "✓ 2/2")


@pytest.mark.parametrize(
    ("record", "items", "absences", "code"),
    [
        ({**RECORD, "claims_unread": 0}, ITEMS, NONE, GREEN),
        (RECORD, ITEMS, NONE, YELLOW),  # declarada sin leer
        ({**RECORD, "claims_unread": 0}, ITEMS + [CitationItem("pos/x.go", 3, cit.STATUS_SYMBOL_ABSENT)], NONE, YELLOW),
        ({**RECORD, "claims_unread": 0}, ITEMS + [CitationItem("pos/x.go", None, cit.STATUS_AMBIGUOUS)], NONE, YELLOW),
        ({**RECORD, "claims_unread": 0, "citations_missing": 1}, ITEMS, NONE, RED),
        ({**RECORD, "claims_unread": 0}, ITEMS + [CitationItem("pos/x.go", 999, cit.STATUS_OUT_OF_RANGE)], NONE, RED),
        ({**RECORD, "claims_unread": 0}, ITEMS, AbsenceResult(said=1, refuted=1, items=[Absence("Cola", ["pos"], "refutada", "pos")]), RED),
        ({**RECORD, "claims_unread": 0, "citations_total": 0, "citations_ok": 0}, [], NONE, DIM),
    ],
)
def test_los_cuatro_colores_del_punto(record, items, absences, code):
    plain, ansi = _footer(record=record, items=items, absences=absences)
    assert plain.startswith("● architecture · breve │ $0.13") and _styled_with(ansi, code, "●")
    assert render.footer_dot(record, items, absences)[0] == {GREEN: "green", YELLOW: "yellow", RED: "red", DIM: "dim"}[code]


@pytest.mark.parametrize(
    ("usd", "esperada"),
    [(0.0, "▱▱▱▱▱▱▱▱▱▱"), (0.15, "▰▱▱▱▱▱▱▱▱▱"), (2.5, "▰▰▰▰▰▱▱▱▱▱"), (5.0, "▰▰▰▰▰▰▰▰▰▰"), (7.0, "▰▰▰▰▰▰▰▰▰▰"), (0.001, "▰▱▱▱▱▱▱▱▱▱")],
)
def test_barra_de_gasto_0_3_50_100_por_ciento(usd, esperada):
    assert render.cost_bar(usd, 5.0) == esperada
    plain, _ = _footer(usd=usd)
    assert esperada in plain


def test_sin_tope_o_sin_dato_no_hay_barra():
    assert render.cost_bar(1.0, 0) == "" and render.cost_bar(None, 5.0) == ""
    plain, _ = _footer(ceiling=0)
    assert "▱" not in plain and "▰" not in plain and plain == "● architecture · breve │ $0.13 │ 19 s │ ✓ 2/2 │ /detalle"


def test_ausencias_solo_cuando_hay():
    plain, _ = _footer()
    assert "ausencias" not in plain
    plain, ansi = _footer(absences=AbsenceResult(said=2, refuted=0, unclear=2, items=[]))
    assert "│ ausencias 2 │ /detalle" in plain and not _styled_with(ansi, RED, "ausencias 2")
    plain, ansi = _footer(absences=AbsenceResult(said=1, refuted=1, items=[Absence("Cola", ["pos"], "refutada", "pos")]))
    assert "│ ausencias 1 │" in plain and _styled_with(ansi, RED, "ausencias 1") and _styled_with(ansi, RED, "●")


def test_saludo_solo_el_coste():
    plain, _ = _footer(record=SALUDO, profile=None, absences=None, items=[])
    assert plain == "$0.00"
    orch = SimpleNamespace(last_run_record=SALUDO, last_profile=None, last_absences=None, last_citation_items=[], session_usd=0.0)
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=True, text="Hola")
    assert cap.get() == ""  # 0.8.3: sin agente y a costo cero no se imprime la línea de costo (ni su línea en blanco)
    orch.last_run_record = {**SALUDO, "cost_usd": 0.02}  # sin agente pero con costo: el pie mínimo sigue
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=True, text="Hola")
    assert cap.get().strip() == "$0.02"


@pytest.mark.parametrize(("width", "con_barra", "con_segundos"), [(100, True, True), (60, False, True), (40, False, False)])
def test_anchos_100_60_40_quitan_barra_y_luego_segundos(width, con_barra, con_segundos):
    plain, _ = _footer(width=width)
    assert ("▰" in plain) is con_barra
    assert ("│ 19 s │" in plain) is con_segundos
    assert plain.startswith("● architecture · breve │ $0.13") and plain.endswith("✓ 2/2 │ /detalle")
    if width >= 60:
        assert len(plain) <= width
    else:  # a 40 columnas ya no hay más que soltar: queda el mínimo, aunque la terminal lo parta
        assert plain == "● architecture · breve │ $0.13 │ ✓ 2/2 │ /detalle"


def test_no_color_punto_y_barra_legibles_como_texto(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    console = _console(100, color=False)
    console.print(render.footer(RECORD, "breve", NONE, items=ITEMS, session_usd=0.13, ceiling=5.0, width=100))
    plain = console.export_text(clear=False).strip()
    assert plain == "● aviso architecture · breve │ $0.13 ▰▱▱▱▱▱▱▱▱▱ │ 19 s │ ✓ 2/2 │ /detalle"
    assert "\x1b[3" not in console.file.getvalue() and "\x1b[9" not in console.file.getvalue()
    for record, word in (({**RECORD, "claims_unread": 0}, "ok"), ({**RECORD, "citations_missing": 1}, "error"),
                         ({**RECORD, "claims_unread": 0, "citations_total": 0, "citations_ok": 0}, "sin citas")):
        console = _console(100, color=False)
        console.print(render.footer(record, "breve", NONE, items=[], session_usd=0.13, ceiling=5.0, width=100))
        assert console.export_text(clear=False).startswith(f"● {word} architecture")


def test_modo_crudo_byte_a_byte_y_sin_pie_fuera_de_render():
    crudo, esperado = _console(100), _console(100)
    render.print_response("Texto de prueba.\n\n## Sección\n\n- a", crudo, render=False, citations=ITEMS)
    render.print_result("Texto de prueba.\n\n## Sección\n\n- a", esperado, render=False)
    assert crudo.file.getvalue() == esperado.file.getvalue()
    orch = SimpleNamespace(last_run_record=RECORD, last_profile="breve", last_absences=NONE, last_citation_items=ITEMS, session_usd=0.13)
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=False, text="Texto")
    assert cap.get() == ""


def test_print_footer_pasa_gasto_de_sesion_y_tope(monkeypatch):
    monkeypatch.setattr(config, "PIE", "completo", raising=False)  # 0.7.0: la barra solo va en el pie completo
    monkeypatch.setattr(minka_main.budget, "session_max_usd", lambda: 5.0)
    record = {**RECORD, "claims_unread": 0}  # sin excepciones del verificador: sin tabla, solo el pie
    orch = SimpleNamespace(last_run_record=record, last_profile="breve", last_absences=NONE, last_citation_items=ITEMS, session_usd=2.5)
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=True, text="Texto")
    assert "$0.13 ▰▰▰▰▰▱▱▱▱▱ │" in cap.get() and "Revisa antes de confiar" not in cap.get()


def test_fallo_forzado_cae_al_pie_de_texto(monkeypatch):
    monkeypatch.setattr(config, "PIE", "completo", raising=False)  # el pie compacto no dibuja la barra
    render.RENDER_ERRORS.clear()
    monkeypatch.setattr(render, "cost_bar", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("barra")))
    orch = SimpleNamespace(last_run_record=RECORD, last_profile="breve", last_absences=NONE, last_citation_items=ITEMS, session_usd=0.13)
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=True, text="Texto")
    out = cap.get()
    assert "RuntimeError" not in out and "●" not in out and "/detalle" not in out
    assert "architecture · perfil breve · $0.13" in out and "citas 2/2 ok" in out  # el pie de texto de 0.2.22
    assert render.RENDER_ERRORS == ["footer: RuntimeError"]


# ---------------------------------------------------------------------------
# pulido 0.2.24: sin respaldo, N/M sin check, lista compacta, espacio tras la barra, línea en blanco
# ---------------------------------------------------------------------------

TEXT_UNSUPPORTED = (
    "# Reverso\n\n"
    "- El reverso de `100362` se encoló con id `45708a4b` ⚠ sin respaldo: 100362, 45708a4b\n"
    "- Lo procesa `reverseBillpocket` (pos/service/put_reverse_billpocket_service.go:131).\n"
)
UNSUPPORTED_RECORD = {**RECORD, "claims_unsupported": 2}
TEXT_BLOCK = "```go\nfoo()\n```\n⚠ sin respaldo: 2 de 3 identificadores no aparecen en los repos ni en el resultado previo (foo, bar)\n"


def test_unsupported_values_lee_las_tres_formas_de_la_marca():
    assert render.unsupported_values(TEXT_UNSUPPORTED) == ["100362", "45708a4b"]
    assert render.unsupported_values(TEXT_BLOCK) == ["foo", "bar"]
    assert render.unsupported_values("x ⚠ sin respaldo: ADR-099 ⚠ inconsistente con la corrida anterior\n") == ["ADR-099"]
    assert render.unsupported_values("sin marcas") == [] and render.unsupported_values("") == []


def test_sin_respaldo_en_panel_punto_y_pie():
    rows = render.evidence_rows(TEXT_UNSUPPORTED, ITEMS, NONE, unsupported=2)
    assert rows == [(render.STYLE_WARN_BRIGHT, "2 datos de la respuesta no aparecen en lo que se leyó; compruébalos "
                                               "antes de usarlos.")]
    assert render.review_details(TEXT_UNSUPPORTED, ITEMS, UNSUPPORTED_RECORD) == ["datos sin respaldo: 100362, 45708a4b"]
    console = _console(100)
    console.print(render.evidence_table(TEXT_UNSUPPORTED, ITEMS, NONE, width=100, record=UNSUPPORTED_RECORD))
    plain, ansi = console.export_text(clear=False), console.export_text(styles=True)
    assert "2 datos de la respuesta no aparecen" in plain and "100362" not in plain and _styled_with(ansi, "93", "2 datos")
    assert "⚠" not in plain and "—" not in plain
    assert render.footer_dot({**UNSUPPORTED_RECORD, "claims_unread": 0}, ITEMS, NONE) == render.DOT_WARN  # al menos ámbar
    plain, ansi = _footer(record={**UNSUPPORTED_RECORD, "claims_unread": 0})
    assert plain == REFERENCIA and _styled_with(ansi, YELLOW, "●")
    # sin valores en el texto: la fila queda con el conteo y la Frase vacía, nada inventado
    rows = render.evidence_rows("texto sin marcas", ITEMS, NONE, unsupported=1)
    assert rows == [(render.STYLE_WARN_BRIGHT, "1 dato de la respuesta no aparece en lo que se leyó; compruébalo "
                                               "antes de usarlo.")]


def test_check_solo_cuando_todas_las_citas_ok():
    plain, ansi = _footer()
    assert "│ ✓ 2/2 │" in plain and _styled_with(ansi, GREEN, "✓ 2/2")
    plain, ansi = _footer(record={**RECORD, "citations_ok": 1})
    assert "│ 1/2 citas │" in plain and "✓" not in plain
    plain, _ = _footer(record={**RECORD, "citations_total": 0, "citations_ok": 0}, items=[])
    assert "│ 0/0 citas │" in plain


def test_espacio_antes_de_cada_separador_tambien_tras_la_barra():
    plain, _ = _footer()
    assert "▱ │ " in plain and "│" not in plain.replace(" │ ", "")  # cada │ va entre espacios
    plain, _ = _footer(absences=AbsenceResult(said=1, refuted=0, unclear=1, items=[]))
    assert "│" not in plain.replace(" │ ", "")


def test_una_frase_por_hallazgo_sin_tabla_con_dos_o_tres_filas():
    def block(items):
        console = _console(200)  # ancho de sobra: una línea de pantalla por hallazgo
        console.print(render.evidence_table("", items, None, width=200, record={**RECORD, "claims_unread": 0}))
        return console.export_text(clear=False).splitlines()

    dos = block([CitationItem("pos/a.go", 9, cit.STATUS_MISSING), CitationItem("pos/b.go", 3, cit.STATUS_SYMBOL_ABSENT)])
    tres = block([CitationItem("pos/a.go", 9, cit.STATUS_MISSING), CitationItem("pos/b.go", 3, cit.STATUS_SYMBOL_ABSENT),
                  CitationItem("pos/c.go", 5, cit.STATUS_OUT_OF_RANGE)])
    assert dos[0] == tres[0] == "Revisa antes de confiar:" and len(dos) == 3 and len(tres) == 4  # 0.7.0: sin tabla
    assert tres[3] == "pos/c.go:5: el archivo tiene menos líneas que la citada; busca la línea correcta antes de usarla."
    assert not any(tok in "\n".join(tres) for tok in ("Fuente", "Estado", "─", "✗", "⚠"))


def test_linea_en_blanco_tras_el_pie_solo_en_render(monkeypatch):
    monkeypatch.setattr(minka_main.budget, "session_max_usd", lambda: 5.0)
    orch = SimpleNamespace(last_run_record={**RECORD, "claims_unread": 0}, last_profile="breve", last_absences=NONE,
                           last_citation_items=ITEMS, session_usd=0.13)
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=True, text="Texto")
    assert cap.get().endswith("/detalle\n\n")
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=False, text="Texto")
    assert cap.get() == ""


@pytest.mark.parametrize("width", [100, 60, 40])
def test_anchos_con_sin_respaldo_y_no_color(width, monkeypatch):
    console = _console(200, color=False)
    monkeypatch.setenv("NO_COLOR", "1")
    console.print(render.evidence_table(TEXT_UNSUPPORTED, ITEMS, NONE, width=width, record=UNSUPPORTED_RECORD))
    console.print(render.footer(UNSUPPORTED_RECORD, "breve", NONE, items=ITEMS, session_usd=0.13, ceiling=5.0, width=width))
    plain = console.export_text(clear=False)
    flat = "".join(plain.split())
    assert "2datosdelarespuestanoaparecen" in flat and "⚠" not in plain and "…" not in plain
    assert "1afirmacióncitaarchivosquenoseabrieronenestacorrida" in flat
    assert "● aviso architecture · breve │ $0.13" in plain and "\x1b[3" not in console.file.getvalue()
    pie = plain.strip().splitlines()[-1]
    # con la palabra de NO_COLOR ("aviso") el pie mide 6 columnas más: a 60 también se van los segundos
    assert ("▰" in pie) is (width >= 100) and ("19 s" in pie) is (width >= 100)
    assert pie.endswith("✓ 2/2 │ /detalle")

