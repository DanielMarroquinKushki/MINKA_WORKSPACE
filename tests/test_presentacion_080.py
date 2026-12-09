"""0.8.0 — estilo del código en línea y margen izquierdo (solo modo render, core/render.py): identificadores en
backticks sin fondo ni negrita en azul acero, citas ruta:número en verde-azulado, texto pegado al borde del panel y
viñetas sin la columna en blanco. Crudo, --quiet, --json-out y bridge byte-idénticos a 0.7.0. Datos sintéticos."""

from __future__ import annotations

import hashlib
import io
import json

from rich.color import Color, ColorSystem
from rich.console import Console

from minka.core import baseline, render
from minka.core.orchestrator.citation_check import CitationItem
from minka.core.tools.analysis import citations as cit
from test_minga_040 import world  # noqa: F401 — fixture compartida
from test_presentacion_070 import GOLDEN_060, _scenarios

CODE, CITE, YELLOW, RED, BLUE, CYAN = "38;2;95;135;175", "38;2;60;196;160", "33", "31", "34", "36"
TEXTO = (
    "## Cifrado\n"
    "La llave sale de `apc_hash` en `kms.go` (ver pos/service/kms.go:42 y `pos/a.go:7`).\n\n"
    "- usa `Sign`\n  - detalle\n\n1. uno\n2. dos\n\n```go\nfunc A() {}\n```"
)


def _render(text: str, items=None, width: int = 90, color_system: str = "truecolor") -> tuple[str, str]:
    console = Console(record=True, width=width, force_terminal=True, color_system=color_system, file=io.StringIO())
    antes = len(render.RENDER_ERRORS)
    render.print_response(text, console, render=True, citations=items, rule=False)
    assert len(render.RENDER_ERRORS) == antes  # el dibujo nuevo no cayó al respaldo crudo
    return console.export_text(clear=False), console.export_text(styles=True)


def _sgr(code: str, token: str) -> str:
    return f"\x1b[{code}m{token}\x1b[0m"


def test_identificadores_y_cita_sin_fondo_y_con_dos_colores():
    plain, ansi = _render(TEXTO)
    assert CODE != CITE and render.COLOR_CODE != render.COLOR_CITE
    for ident in ("apc_hash", "kms.go", "Sign"):
        assert _sgr(CODE, ident) in ansi  # solo color de frente: sin negrita (1) ni fondo (40 / 48)
    assert _sgr(CITE, "pos/service/kms.go:42") in ansi and _sgr(CITE, "pos/a.go:7") in ansi  # también entre backticks
    assert "1;36;40" not in ansi  # el estilo de rich por defecto (negrita, cian, fondo negro) ya no sale
    prosa = [ln for ln in ansi.splitlines() if "apc_hash" in ln or "kms.go:42" in ln]
    assert prosa and not any("\x1b[1" in ln or "48;" in ln or ";40" in ln for ln in prosa)
    assert "`" not in plain and "func A() {}" in plain


def test_cita_verificada_en_cian_y_rota_en_su_color_de_estado():
    items = [CitationItem("pos/a.go", 7, cit.STATUS_OK), CitationItem("pos/lejos.go", 9, cit.STATUS_SYMBOL_MOVED),
             CitationItem("pos/falta.go", 3, cit.STATUS_MISSING)]
    assert render.citation_styles(items) == {"pos/a.go:7": render.STYLE_CITE, "pos/lejos.go:9": render.STYLE_WARN,
                                             "pos/falta.go:3": render.STYLE_BAD}
    _, ansi = _render("## Citas\nVer pos/a.go:7, pos/lejos.go:9, pos/falta.go:3 y pos/nueva.go:1 (pos/sin_linea.go).", items)
    assert _sgr(CITE, "pos/a.go:7") in ansi and _sgr(CITE, "pos/nueva.go:1") in ansi  # verificada y sin verificar
    assert _sgr(YELLOW, "pos/lejos.go:9") in ansi and _sgr(RED, "pos/falta.go:3") in ansi
    assert "\x1b[32m" not in ansi and "(pos/sin_linea.go)" in ansi  # sin verde; una ruta sin número no se pinta


def test_respuesta_de_una_linea_pinta_y_consume_los_backticks():
    plain, ansi = _render("Usa `kms.go` y pos/a.go:3 con ``doble`` y ` suelto")
    assert plain.strip() == "Usa kms.go y pos/a.go:3 con ``doble`` y ` suelto"
    assert _sgr(CODE, "kms.go") in ansi and _sgr(CITE, "pos/a.go:3") in ansi and "48;" not in ansi and "\x1b[1" not in ansi


def test_margen_izquierdo_pegado_al_borde_con_paneles():
    plain, _ = _render(TEXTO, width=60)
    lines = plain.splitlines()
    assert lines[0].startswith("╭─ Cifrado ─") and lines[-1].startswith("╰─")  # la caja del panel se conserva
    body = lines[1:-1]
    assert all(ln.startswith("│") and ln.endswith("│") for ln in body)
    # 0.8.2: exactamente un espacio tras el borde; las viñetas siguen sin la columna en blanco extra de rich
    for esperado in ("│ La llave sale de apc_hash", "│ • usa Sign", "│   • detalle", "│ 1 uno", "│ 2 dos"):
        assert any(ln.startswith(esperado) for ln in body), esperado
    assert any(ln.startswith("│  func A() {}") for ln in body)  # el bloque de código conserva su espacio
    assert not any(ln.startswith(("│  La", "│  •", "│  1", "│La", "│•", "│1")) for ln in body)
    largo, _ = _render("## L\n- " + "palabra " * 12, width=40)
    cuerpo = [ln for ln in largo.splitlines()[1:-1] if ln.strip("│ ")]
    assert [ln[:4] for ln in cuerpo] == ["│ • ", "│   ", "│   "]  # la continuación alinea con el texto


def test_no_color_sin_escapes_de_color_y_texto_igual(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    console = Console(record=True, width=90, force_terminal=True, file=io.StringIO())
    render.print_response(TEXTO, console, render=True, rule=False)
    render.print_response("Usa `kms.go` y pos/a.go:3", console, render=True, rule=False)
    out, plain = console.file.getvalue(), console.export_text()
    assert "\x1b[3" not in out and "\x1b[4" not in out and "\x1b[9" not in out  # sin color (0.8.2: tampoco el gris del borde)
    assert "\x1b[1m Cifrado " in out and "╭─" in plain and "╰─" in plain  # la caja y el título en negrita siguen
    assert "│ La llave sale de apc_hash en kms.go (ver pos/service/kms.go:42 y pos/a.go:7)." in plain
    assert "Usa kms.go y pos/a.go:3" in plain


def test_256_colores_baja_al_ansi_mas_cercano():
    code, cite = Color.parse(render.COLOR_CODE), Color.parse(render.COLOR_CITE)
    assert (code.downgrade(ColorSystem.EIGHT_BIT).number, cite.downgrade(ColorSystem.EIGHT_BIT).number) == (67, 79)
    c256 = Console(force_terminal=True, color_system="256", file=io.StringIO())
    assert render.render_theme(c256) is render.RENDER_THEME


def test_16_colores_identificadores_en_azul_y_citas_en_cian():
    assert Color.parse(render.COLOR_CODE).downgrade(ColorSystem.STANDARD).number == 7  # el más cercano sería gris claro
    items = [CitationItem("pos/a.go", 7, cit.STATUS_OK), CitationItem("pos/falta.go", 3, cit.STATUS_MISSING)]
    _, ansi = _render(TEXTO + "\n\nRota: pos/falta.go:3", items, color_system="standard")
    for ident in ("apc_hash", "kms.go", "Sign"):
        assert _sgr(BLUE, ident) in ansi
    assert _sgr(CYAN, "pos/service/kms.go:42") in ansi and _sgr(CYAN, "pos/a.go:7") in ansi
    assert _sgr(RED, "pos/falta.go:3") in ansi and "\x1b[37m" not in ansi and "38;2;95" not in ansi
    _, linea = _render("Usa `kms.go` y pos/a.go:3", color_system="standard")
    assert _sgr(BLUE, "kms.go") in linea and _sgr(CYAN, "pos/a.go:3") in linea


def test_modo_crudo_no_pinta_ni_consume_backticks():
    console = Console(width=90, file=io.StringIO())  # sin TTY, como la salida cruda real
    render.print_response(TEXTO, console, render=False, rule=False)
    render.print_response("Usa `kms.go` y pos/a.go:3", console, render=False, rule=False)
    assert console.file.getvalue() == TEXTO + "\nUsa `kms.go` y pos/a.go:3\n"


def test_crudo_quiet_json_out_y_bridge_byte_identicos_a_070(world, tmp_path, monkeypatch):  # noqa: F811
    # 0.7.0 (git archive f2cff6d) da los mismos hashes que 0.6.0 con este escenario: una sola referencia.
    outs = _scenarios(world, tmp_path, monkeypatch)
    hashes = {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in outs.items()}
    assert hashes == GOLDEN_060, json.dumps(hashes, indent=1)


def test_huellas_intactas():
    baseline.reset_cache()
    assert baseline.compute_prompt_hash() == "a447c50efa60" and baseline.compute_minga_hash() == "1326b8d6cd35"
