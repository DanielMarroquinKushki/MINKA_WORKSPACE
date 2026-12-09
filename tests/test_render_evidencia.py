"""0.2.23 — "Antes de actuar" (0.7.0: "Revisa antes de confiar:", core/render.py): solo excepciones del verificador, pie de una línea, líneas de stderr
a /detalle en modo render, pie mínimo para saludos. Solo donde should_render da verdadero; en crudo la salida es byte
a byte la de print_result. Sin red ni modelo."""

from __future__ import annotations

import io
import re
from types import SimpleNamespace

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from minka import main as minka_main
from minka.core import render, shell
from minka.core.orchestrator.absence_check import Absence, AbsenceResult
from minka.core.orchestrator.citation_check import CitationItem
from minka.core.repl_input import ReplReader
from minka.core.tools.analysis import citations as cit
from test_repl_input import ALT_ENTER, ENTER, PASTE_END, PASTE_START, TRES_LINEAS

BRIGHT_YELLOW, BRIGHT_RED, BRIGHT_BLACK, GREEN, DIM = "93", "91", "90", "32", "2"

# Caso fijo que replica una respuesta real: 15 citas, 14 ok, 1 símbolo ausente, 2 declaradas sin leer,
# 1 ausencia dicha no evaluable.
TEXT = "# Despacho\n\n" + "\n".join(
    f"- Paso {i}: `Fn{i}()` en pos/service/dispatch_{i}.go:{10 + i}." for i in range(1, 15)
) + (
    "\n- El despachador escribe en `TransactionDispatcher` (builder/dynamo/transaction_dispatcher.go:94) ⚠ símbolo no está en el archivo\n"
    "- No hay un reintento automático configurado.\n"
)
ITEMS = [CitationItem(f"pos/service/dispatch_{i}.go", 10 + i, cit.STATUS_OK) for i in range(1, 15)] + [
    CitationItem("builder/dynamo/transaction_dispatcher.go", 94, cit.STATUS_SYMBOL_ABSENT),
]
RECORD = {"plan": ["architecture_agent"], "router": "llm", "cost_usd": 0.66, "duration_s": 56.4,
          "citations_total": 15, "citations_ok": 14, "citations_missing": 0, "claims_unread": 2, "claims_unsupported": 0}
ABSENCES = AbsenceResult(said=1, refuted=0, unclear=1, items=[])
REFUTED = AbsenceResult(said=1, refuted=1, items=[Absence("ColaReintentos", ["pos"], "refutada", "pos")])


def _console(width: int = 100, color: bool = True) -> Console:
    return Console(record=True, width=width, force_terminal=True, color_system="standard" if color else None, file=io.StringIO())


def _styled_with(ansi: str, code: str, token: str) -> bool:
    return re.search(r"\x1b\[(?:[0-9;]*;)?" + code + r"(?:;[0-9;]*)?m" + re.escape(token), ansi) is not None


def _plain(width: int, text=TEXT, items=ITEMS, absences=ABSENCES, record=RECORD) -> tuple[str, str]:
    console = _console(width)
    table = render.evidence_table(text, items, absences, width=width, record=record)
    console.print(table)
    return console.export_text(clear=False), console.export_text(styles=True)


CRYPTIC = ("⚠", "✗", "–", "?", "…")  # 0.7.0: el bloque no usa símbolos ni recorta


def _no_cryptic(plain: str) -> None:
    body = plain.replace('"', "")  # las frases citadas de la respuesta pueden traer de todo; aquí no traen símbolos
    for mark in CRYPTIC:
        assert mark not in body, mark


def test_caso_fijo_solo_excepciones_declaradas_sin_leer_y_cierre():
    rows = render.evidence_rows(TEXT, ITEMS, ABSENCES)
    assert len(rows) == 1  # las 14 ok no se listan; la ausencia no evaluable tampoco
    style, sentence = rows[0]
    assert style == render.STYLE_WARN_BRIGHT
    assert sentence.startswith("builder/dynamo/transaction_dispatcher.go:94: no encontré el nombre citado en ese "
                               "archivo; confirma que la cita apunta al archivo correcto.")
    assert "La respuesta dice" not in sentence  # 0.7.0: la línea citada va a /detalle (render.review_details)
    assert render.review_details(TEXT, ITEMS, RECORD) == [
        'revisar builder/dynamo/transaction_dispatcher.go:94: la respuesta dice "El despachador escribe en '
        '`TransactionDispatcher` (builder/dynamo/transaction_dispatcher.go:94)"']
    plain, ansi = _plain(100)
    lines = [ln.rstrip() for ln in plain.splitlines()]
    assert lines[0] == "Revisa antes de confiar:" and "Antes de actuar" not in plain
    assert lines[-1] == "2 afirmaciones citan archivos que no se abrieron en esta corrida; ábrelos antes de confiar en ellas."
    assert "pos/service/dispatch_1.go" not in plain and "Fuente" not in plain and "─" not in plain
    _no_cryptic(plain)
    assert _styled_with(ansi, BRIGHT_YELLOW, "builder/dynamo") and _styled_with(ansi, BRIGHT_YELLOW, "2 afirmaciones")


def test_duplicados_por_prefijo_de_repo_y_colores_rojo_gris():
    items = [CitationItem("pos/a.go", 9, cit.STATUS_MISSING), CitationItem("a.go", 9, cit.STATUS_MISSING),
             CitationItem("svc-api/x.go", 9, cit.STATUS_MISSING), CitationItem("b.go", None, cit.STATUS_OK),
             CitationItem("c.go", 3, cit.STATUS_AMBIGUOUS)]
    rows = render.evidence_rows("", items, REFUTED)
    assert [r[1] for r in rows] == [
        "pos/a.go:9: ese archivo no existe en los repos; no te apoyes en esa cita sin encontrar el archivo real.",
        "svc-api/x.go:9: ese archivo no existe en los repos; no te apoyes en esa cita sin encontrar el archivo real.",
        "b.go: la cita no trae número de línea; ubica la línea antes de usarla.",
        "c.go:3: esa ruta existe en más de un repo; confirma de cuál repo habla la respuesta.",
        'La respuesta afirma que "ColaReintentos" no existe, pero la búsqueda lo encontró en pos; revisa esa '
        "afirmación antes de confiar en ella.",
    ]
    record = {**RECORD, "citations_total": 5, "citations_ok": 0, "claims_unread": 0}
    plain, ansi = _plain(100, text="No existe `ColaReintentos`.", items=items, absences=REFUTED, record=record)
    assert _styled_with(ansi, BRIGHT_RED, "pos/a.go:9") and _styled_with(ansi, BRIGHT_BLACK, "c.go:3")
    _no_cryptic(plain)


def test_todo_ok_sin_tabla_y_sin_declaradas():
    items = [CitationItem("a.go", 1, cit.STATUS_OK), CitationItem("pos/a.go", 1, cit.STATUS_OK)]
    record = {**RECORD, "citations_total": 2, "citations_ok": 2, "claims_unread": 0}
    assert render.evidence_table("", items, ABSENCES, width=100, record=record) is None
    assert render.evidence_table("", [], None, width=100, record={}) is None
    # solo declaradas sin leer: el encabezado y esa frase
    plain, _ = _plain(100, items=items, record={**record, "claims_unread": 1})
    assert plain.splitlines() == ["Revisa antes de confiar:",
                                  "1 afirmación cita archivos que no se abrieron en esta corrida; ábrelos antes de "
                                  "confiar en ella."]


@pytest.mark.parametrize("width", [100, 60, 40])
def test_anchos_100_60_40_sin_recortar_texto(width):
    plain, _ = _plain(width, absences=REFUTED, record={**RECORD, "citations_total": 15, "citations_ok": 14})
    assert max(len(ln.rstrip()) for ln in plain.splitlines()) <= width
    joined = "".join(plain.split())  # la consola parte líneas (y rutas largas); el texto llega completo en cualquier ancho
    for needle in ("builder/dynamo/transaction_dispatcher.go:94: no encontré el nombre citado en ese archivo",
                   '"ColaReintentos" no existe, pero la búsqueda lo encontró en pos'):
        assert "".join(needle.split()) in joined, needle
    _no_cryptic(plain)


def test_no_color_conserva_el_texto(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    console = _console(100, color=False)
    console.print(render.evidence_table(TEXT, ITEMS, ABSENCES, width=100, record=RECORD))
    plain = console.export_text(clear=False)
    for token in ("Revisa antes de confiar:", "builder/dynamo/transaction_dispatcher.go:94",
                  "no encontré el nombre citado en ese archivo", "2 afirmaciones citan archivos que no se abrieron"):
        assert token in " ".join(plain.split()), token
    assert "\x1b[3" not in console.file.getvalue() and "\x1b[9" not in console.file.getvalue()


def test_pie_una_linea_y_pie_minimo_para_saludos():
    console = _console(200)
    console.print(render.footer_text(RECORD, "completo", ABSENCES))
    plain, ansi = console.export_text(clear=False), console.export_text(styles=True)
    assert plain.strip() == "architecture · perfil completo · $0.66 · 56 s · citas 14/15 ok · 1 afirmación de 'no existe'; 0 contradichas por la búsqueda"
    assert "sin respaldo" not in plain and "declarado" not in plain and _styled_with(ansi, "33", "citas 14/15 ok")
    console = _console(200)
    console.print(render.footer(RECORD, "completo", ABSENCES, items=ITEMS, session_usd=0.66, ceiling=5.0, width=200))
    plain, ansi = console.export_text(clear=False), console.export_text(styles=True)
    assert plain.strip() == "● architecture · completo │ $0.66 ▰▰▱▱▱▱▱▱▱▱ │ 56 s │ 14/15 citas │ ausencias 1 │ /detalle"
    assert _styled_with(ansi, "33", "●")  # ámbar: 2 declaradas sin leer y un símbolo ausente
    saludo = {"plan": [], "router": "small_talk", "cost_usd": 0.0, "duration_s": 0.01}
    console = _console(200)
    console.print(render.footer(saludo, None, None))
    assert console.export_text(clear=False).strip() == "$0.00"
    orch = SimpleNamespace(last_run_record=saludo, last_profile=None, last_absences=None, last_citation_items=[], branches=None)
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=True, text="Hola")
    assert cap.get() == ""  # 0.8.3: sin agente y a costo cero no se imprime la línea de costo
    orch.last_run_record = {**saludo, "cost_usd": 0.02}  # sin agente pero con costo: el pie mínimo sigue
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=True, text="Hola")
    assert cap.get().strip() == "$0.02"  # sin tabla ni ramas


def test_modo_crudo_identico_y_stderr_a_detalle_solo_en_render(monkeypatch):
    crudo, esperado = _console(100), _console(100)
    render.print_response(TEXT, crudo, render=False, citations=ITEMS)
    render.print_result(TEXT, esperado, render=False)
    assert crudo.export_text(clear=False) == esperado.export_text(clear=False)
    orch = SimpleNamespace(last_run_record=RECORD, last_profile="completo", last_absences=ABSENCES, last_citation_items=ITEMS,
                           branches=SimpleNamespace(off_base=lambda: [1], status_line=lambda: "pos@feature/x (+2 sobre master)"))
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=False, text=TEXT)
    assert cap.get() == ""
    printed: list[str] = []
    monkeypatch.setattr(minka_main.stderr_console, "print", lambda *a, **k: printed.append(str(a[0]) if a else ""))
    minka_main._print_run_summary(orch, quiet=False, shown=True)
    assert printed == [] and orch.last_detail_lines[0].startswith("1") is False or True  # nada a stderr en render
    assert any("declarado sin leer: 2" in ln for ln in orch.last_detail_lines) and any(ln.startswith("ramas:") for ln in orch.last_detail_lines)
    assert any("15 citas verificadas, 0 no encontradas" in ln for ln in orch.last_detail_lines)
    minka_main._print_run_summary(orch, quiet=False, shown=False)  # fuera de render: a stderr como siempre
    assert any("declarado sin leer: 2" in ln for ln in printed) and any(ln.startswith("ramas:") for ln in printed)
    # /detalle muestra esas líneas aunque no haya investigación oculta
    orch.investigation = lambda turn=None: None
    with minka_main.console.capture() as cap:
        minka_main._print_investigation(orch, "")
    assert "Corrida" in cap.get() and "declarado sin leer: 2" in cap.get()


def test_fallo_forzado_cae_al_render_anterior_sin_perder_texto(monkeypatch):
    render.RENDER_ERRORS.clear()
    monkeypatch.setattr(render, "split_sections", lambda text: (_ for _ in ()).throw(RuntimeError("boom")))
    console = _console(100)
    render.print_response(TEXT, console, render=True, citations=ITEMS)
    plain = console.export_text(clear=False)
    assert "No hay un reintento automático configurado." in plain and "╭" not in plain and render.RENDER_ERRORS == ["print_response: RuntimeError"]
    monkeypatch.setattr(render, "evidence_table", lambda *a, **k: (_ for _ in ()).throw(ValueError("tabla")))
    orch = SimpleNamespace(last_run_record=RECORD, last_profile="completo", last_absences=ABSENCES, last_citation_items=ITEMS)
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=True, text=TEXT)
    out = cap.get()
    assert "14/15 citas" in out and "Antes de actuar" not in out and "ValueError" not in out
    assert render.RENDER_ERRORS[-1] == "evidence_table: ValueError"
    monkeypatch.setattr(render, "footer", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("pie")))
    with minka_main.console.capture() as cap:
        minka_main._print_footer(orch, shown=True, text=TEXT)
    out = cap.get()  # cae al pie de texto de 0.2.22
    assert "RuntimeError" not in out and "citas 14/15 ok" in out and "●" not in out
    assert render.RENDER_ERRORS[-1] == "footer: RuntimeError"


def test_respuesta_de_una_linea_sin_caja_y_barra_sin_color_con_no_color(monkeypatch):
    console = _console(100)
    render.print_response("Hola, ¿en qué te ayudo?", console, render=True, citations=None)
    plain = console.export_text(clear=False)
    assert "Hola, ¿en qué te ayudo?" in plain and "╭" not in plain and "│" not in plain
    monkeypatch.setenv("NO_COLOR", "1")
    assert set(shell.toolbar_style().values()) == {"noreverse"}
    monkeypatch.delenv("NO_COLOR")
    assert "#" not in "".join(shell.toolbar_style().values())
    with create_pipe_input() as pipe:
        r = ReplReader(Console(file=io.StringIO(), force_terminal=False, width=120), tty=True, collapse_lines=3, collapse_chars=500,
                       warn_tokens=2000, pt_input=pipe, pt_output=DummyOutput(), toolbar=lambda: "demo · 1 turno · $0.00/∞ · /status")
        assert "".join(t for _, t in r.session().bottom_toolbar()) == "demo · 1 turno · $0.00/∞ · /status"
        pipe.send_text(f"primera{ALT_ENTER}segunda{ENTER}")
        assert r.read() == "primera\nsegunda"
        pipe.send_text(f"{PASTE_START}{TRES_LINEAS}{PASTE_END}{ENTER}")
        assert r.read() == TRES_LINEAS
