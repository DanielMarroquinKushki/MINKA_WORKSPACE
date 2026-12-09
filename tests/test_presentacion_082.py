"""0.8.2 — pulido de presentación (solo modo render; core/render.py, core/shell.py, main.py): recuadro de sección
completo en gris fijo con un espacio tras el borde, cita más separada del identificador, "(doc: X)" en gris apagado,
barra inferior con los comandos del arranque y sin fondo, pie sin ✓ cuando hay ausencias y línea de retomar con el
"↩" y la fecha resaltados. Crudo, --quiet, --json-out y bridge byte-idénticos a 0.8.1. Datos sintéticos."""

from __future__ import annotations

import hashlib
import io
import json
import re

from rich.color import Color, ColorSystem
from rich.console import Console

from minka import main as minka_main
from minka.config_loader import config
from minka.core import baseline, render, shell
from minka.core.memory import checkpoint
from minka.core.orchestrator.absence_check import AbsenceResult
from test_checkpoint_031 import NOW, RESULT, _cfg, _open_render
from test_minga_040 import world  # noqa: F401 — fixture compartida
from test_presentacion_070 import GOLDEN_060, _scenarios

CODE, CITE, DOC, GRIS = "38;2;95;135;175", "38;2;60;196;160", "38;2;108;108;108", "90"
SECCIONES = ("Resumen", "Hallazgos", "Riesgos", "Qué falta")
GUIADO = (
    "## Resumen\nLa llave sale de `apc_hash` (doc: architecture.md:12) en pos/service/kms.go:42 (doc: session_log).\n\n"
    "## Hallazgos\n- usa `Sign`\n\n## Riesgos\nNinguno nuevo.\n\n## Qué falta\nProbar en QA."
)
RECORD = {"plan": ["architecture_agent"], "router": "llm", "cost_usd": 0.1312, "duration_s": 19.2,
          "citations_total": 2, "citations_ok": 2, "claims_unread": 0}


def _render(text: str, width: int = 90, color_system: str = "truecolor") -> tuple[str, str]:
    console = Console(record=True, width=width, force_terminal=True, color_system=color_system, file=io.StringIO())
    antes = len(render.RENDER_ERRORS)
    render.print_response(text, console, render=True, rule=False)
    assert len(render.RENDER_ERRORS) == antes
    return console.export_text(clear=False), console.file.getvalue()


def _sgr(code: str, token: str) -> str:
    return f"\x1b[{code}m{token}\x1b[0m"


def test_cada_seccion_con_recuadro_completo_en_gris_y_un_espacio_tras_el_borde():
    plain, ansi = _render(GUIADO, width=70)
    lines = plain.splitlines()
    tops = [i for i, ln in enumerate(lines) if ln.startswith("╭─")]
    bottoms = [i for i, ln in enumerate(lines) if ln.startswith("╰─")]
    assert len(tops) == len(bottoms) == len(SECCIONES)
    for titulo, top, bottom in zip(SECCIONES, tops, bottoms, strict=True):
        assert lines[top].startswith(f"╭─ {titulo} ─") and lines[top].endswith("─╮") and len(lines[top]) == 70
        assert lines[bottom] == "╰" + "─" * 68 + "╯"
        cuerpo = lines[top + 1:bottom]
        assert cuerpo and all(ln.startswith("│ ") and ln.endswith(" │") and len(ln) == 70 for ln in cuerpo)
        assert f"\x1b[1;{GRIS}m {titulo} \x1b[0m" in ansi  # título en gris, en negrita
    assert any(ln.startswith("│ La llave sale de apc_hash") for ln in lines)  # un espacio, no dos ni cero
    assert any(ln.startswith("│ • usa Sign") for ln in lines)
    assert f"\x1b[{GRIS}m╭─\x1b[0m" in ansi and f"\x1b[{GRIS}m│\x1b[0m" in ansi and f"\x1b[{GRIS}m╰" in ansi
    assert "\x1b[2m╭" not in ansi and "\x1b[2m│" not in ansi  # gris fijo: ya no depende de cómo pinte `dim` el terminal


def test_identificadores_y_citas_en_colores_distintos_y_mas_separados():
    _, ansi = _render(GUIADO)
    assert _sgr(CODE, "apc_hash") in ansi and _sgr(CODE, "Sign") in ansi and _sgr(CITE, "pos/service/kms.go:42") in ansi
    assert (render.COLOR_CODE, render.COLOR_CITE) == ("#5f87af", "#3cc4a0")
    code, cite = Color.parse(render.COLOR_CODE), Color.parse(render.COLOR_CITE)
    assert (code.downgrade(ColorSystem.EIGHT_BIT).number, cite.downgrade(ColorSystem.EIGHT_BIT).number) == (67, 79)
    r, g, b = cite.triplet
    assert g > b > r and g - code.triplet.green > 50  # la cita es verdosa y más clara que el azul acero


def test_etiqueta_doc_en_gris_apagado_entera_y_con_el_mismo_texto():
    plain, ansi = _render(GUIADO, width=140)
    assert "(doc: architecture.md:12)" in plain and "(doc: session_log)" in plain  # solo color: el texto no cambia
    assert _sgr(DOC, "(doc: architecture.md:12)") in ansi and _sgr(DOC, "(doc: session_log)") in ansi
    assert _sgr(CITE, "architecture.md:12") not in ansi  # la ruta de la etiqueta ya no compite en color de cita
    assert render.COLOR_DOC == "#6c6c6c" and Color.parse(render.COLOR_DOC).downgrade(ColorSystem.EIGHT_BIT).number == 242
    _, ansi16 = _render(GUIADO, width=140, color_system="standard")
    assert _sgr(GRIS, "(doc: architecture.md:12)") in ansi16 and _sgr("36", "pos/service/kms.go:42") in ansi16
    _, linea = _render("Listo (doc: x.md:3) en pos/a.go:7")  # respuesta de una línea
    assert _sgr(DOC, "(doc: x.md:3)") in linea and _sgr(CITE, "pos/a.go:7") in linea


def test_barra_inferior_lista_los_mismos_comandos_que_el_arranque(tmp_path, monkeypatch):
    _cfg(tmp_path, monkeypatch)
    out = " ".join(_open_render(tmp_path, monkeypatch).split())
    arranque = re.findall(r"/\w+", re.search(r"Comandos: (.*?) salir\.", out).group(1))
    assert arranque == shell.SHORTCUTS.split()  # mismos comandos y mismo orden
    for cmd in ("/importar", "/adjuntar", "/persona", "/tokens"):
        assert cmd in shell.SHORTCUTS.split()
    assert "/tokens" in shell.SHORTCUTS.split()  # 0.8.3: el comando ya existe y va en las dos listas
    barra = shell.toolbar_text(project="demo", repo=("motor", "main"), turns=1, session_usd=0.1, ceiling=5.0, width=200)
    assert barra == f"demo · motor@main · 1 turno · $0.10/$5.00 · {shell.SHORTCUTS}"
    angosta = shell.toolbar_text(project="demo", repo=("motor", "main"), turns=1, session_usd=0.1, ceiling=5.0, width=80)
    assert len(angosta) == 80 and angosta.endswith("…")


def test_barra_inferior_sin_fondo(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    style = shell.toolbar_style()
    assert style["bottom-toolbar"] == "noreverse ansigray"
    assert all("bg:" not in value and "reverse" not in value.replace("noreverse", "") for value in style.values())
    assert all(value.startswith("noreverse") for value in style.values())  # tampoco el fondo invertido por defecto
    monkeypatch.setenv("NO_COLOR", "1")
    assert set(shell.toolbar_style().values()) == {"noreverse"}


def _pie(absences=None, compact=False) -> tuple[str, str]:
    console = Console(record=True, width=200, force_terminal=True, color_system="standard", file=io.StringIO())
    console.print(render.footer(RECORD, "breve", absences, items=[], session_usd=0.13, ceiling=5.0, width=100, compact=compact))
    return console.export_text(clear=False).strip(), console.file.getvalue()


def test_pie_sin_check_cuando_hay_ausencias():
    plain, ansi = _pie()
    assert plain == "● architecture · breve │ $0.13 ▰▱▱▱▱▱▱▱▱▱ │ 19 s │ ✓ 2/2 │ /detalle" and "\x1b[2;32m✓ 2/2" in ansi
    assert _pie(compact=True)[0] == "● architecture · breve │ ✓ 2/2 │ /detalle"
    assert ansi.startswith("\x1b[2;32m●") and render.footer_dot(RECORD, [], None) == render.DOT_OK  # sin ausencias: verde
    for said in (1, 3):
        ausencias = AbsenceResult(said=said, refuted=0, unclear=said, items=[])
        plain, ansi = _pie(ausencias)
        assert plain == f"● architecture · breve │ $0.13 ▰▱▱▱▱▱▱▱▱▱ │ 19 s │ 2/2 citas │ ausencias {said} │ /detalle"
        assert "✓" not in plain and "32m2/2" not in ansi and "\x1b[2m2/2 citas\x1b[0m" in ansi  # ni la marca ni el verde
        assert _pie(ausencias, compact=True)[0] == f"● architecture · breve │ 2/2 citas │ ausencias {said} │ /detalle"
        # el punto pasa a ámbar: nada verde junto a una ausencia, tampoco en el pie compacto
        assert render.footer_dot(RECORD, [], ausencias) == render.DOT_WARN
        assert ansi.startswith("\x1b[2;33m●") and "32m" not in ansi
        assert _pie(ausencias, compact=True)[1].startswith("\x1b[2;33m●") and "32m" not in _pie(ausencias, compact=True)[1]
    refutada = AbsenceResult(said=1, refuted=1, unclear=0, items=[])
    assert render.footer_dot(RECORD, [], refutada) == render.DOT_BAD and _pie(refutada)[1].startswith("\x1b[2;31m●")  # rojo manda
    sin_citas = {**RECORD, "citations_total": 0, "citations_ok": 0}
    assert render.footer_dot(sin_citas, [], None) == render.DOT_NONE
    assert render.footer_dot(sin_citas, [], AbsenceResult(said=1, refuted=0, unclear=1, items=[])) == render.DOT_WARN
    assert "✓ 2/2" in _pie(AbsenceResult(said=0, refuted=0, unclear=0, items=[]))[0]


def test_linea_de_retomar_resalta_flecha_y_fecha_sin_fondo(tmp_path, monkeypatch):
    _cfg(tmp_path, monkeypatch)
    checkpoint.save(config, "demo", "¿dónde se resuelve el token?", RESULT, "repl", now=NOW)
    esperado = "↩ Retomando la sesión del 2026-12-08 09:30 · último tema: ¿dónde se resuelve el token? · /ayuda para el detalle"
    for color_system, tono in (("truecolor", CODE), ("standard", "34")):
        console = Console(record=True, width=160, force_terminal=True, color_system=color_system, file=io.StringIO())
        monkeypatch.setattr(minka_main, "console", console)
        minka_main._print_resume_notice()
        ansi = console.file.getvalue()
        assert console.export_text().strip() == esperado  # mismo texto
        assert ansi.startswith(_sgr(tono, "↩")) and _sgr(tono, "2026-12-08 09:30") in ansi  # sin atenuar
        assert "\x1b[2m Retomando la sesión del \x1b[0m" in ansi and "\x1b[2m · último tema:" in ansi  # el resto, tenue
        assert not re.search(r"\x1b\[(?:[0-9;]*;)?(?:4[0-8]|10[0-7])(?:;[0-9;]*)?m", ansi)  # sin fondo
    monkeypatch.setenv("NO_COLOR", "1")
    console = Console(record=True, width=160, force_terminal=True, file=io.StringIO())
    monkeypatch.setattr(minka_main, "console", console)
    minka_main._print_resume_notice()
    assert "\x1b[3" not in console.file.getvalue() and console.export_text().strip() == esperado


def test_crudo_quiet_json_out_y_bridge_byte_identicos_a_081(world, tmp_path, monkeypatch):  # noqa: F811
    # 0.8.1 (git archive 08e7b57) da estos mismos hashes, que vienen de 0.6.0: una sola referencia.
    outs = _scenarios(world, tmp_path, monkeypatch)
    hashes = {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in outs.items()}
    assert hashes == GOLDEN_060, json.dumps(hashes, indent=1)


def test_huellas_intactas():
    baseline.reset_cache()
    assert baseline.compute_prompt_hash() == "a447c50efa60" and baseline.compute_minga_hash() == "1326b8d6cd35"
