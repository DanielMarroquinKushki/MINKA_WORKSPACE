"""Presentación nivel 2 de la shell (core/shell.py, 0.2.22): encabezado, barra inferior y /status en paneles solo
con TTY + should_render; fuera de ahí la salida es la de siempre. prompt_toolkit con pipe + DummyOutput; sin red."""

from __future__ import annotations

import io

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console
from typer.testing import CliRunner

from minka import main as minka_main
from minka.config_loader import config
from minka.core import shell
from minka.core.repl_input import ReplReader
from test_repl_input import ALT_ENTER, ENTER, PASTE_END, PASTE_START, TRES_LINEAS, _Orch


def _console(width: int = 100, color: bool = True) -> Console:
    return Console(file=io.StringIO(), force_terminal=color, width=width, color_system="standard" if color else None)


def _reader(pipe, toolbar=None) -> ReplReader:
    return ReplReader(_console(), tty=True, collapse_lines=3, collapse_chars=500, warn_tokens=2000,
                      pt_input=pipe, pt_output=DummyOutput(), toolbar=toolbar)


def test_toolbar_con_dummy_output_texto_sin_barra_y_callable_que_falla():
    with create_pipe_input() as pipe:
        r = _reader(pipe, toolbar=lambda: "demo · 2 turnos · $0.10/$5.00")
        session = r.session()
        texto = "".join(t for _, t in session.bottom_toolbar())
        assert texto == "demo · 2 turnos · $0.10/$5.00" and "".join(t for _, t in r._bottom_toolbar()) == texto
        assert all(cls.startswith("class:bottom-toolbar.") for cls, _ in r._bottom_toolbar())
        assert session.style.style_rules and any("noreverse" in rule for _, rule in session.style.style_rules)  # oscura, sin invertir
        r.toolbar = None
        assert r._bottom_toolbar() is None  # sin barra

        def rota():
            raise RuntimeError("x")

        r.toolbar = rota
        assert r._bottom_toolbar() is None  # un fallo nunca rompe el prompt
        r.toolbar = lambda: ""
        assert r._bottom_toolbar() is None


def test_pegado_multilinea_y_alt_enter_siguen_funcionando_con_barra():
    with create_pipe_input() as pipe:
        r = _reader(pipe, toolbar=lambda: "barra")
        pipe.send_text(f"primera{ALT_ENTER}segunda{ENTER}")
        assert r.read() == "primera\nsegunda"
        pipe.send_text(f"{PASTE_START}{TRES_LINEAS}{PASTE_END}{ENTER}")
        assert r.read() == TRES_LINEAS  # colapsado al pegar y expandido al enviar, igual que sin barra


def test_toolbar_text_contenido_y_recorte_en_terminal_angosta():
    text = shell.toolbar_text(project="demo", repo=("motor", "main"), turns=1, session_usd=0.1234, ceiling=5.0, width=200)
    assert text == "demo · motor@main · 1 turno · $0.12/$5.00 · /ayuda /status /persona /modo /clear /detalle /tokens /blame /buscar /grep /leer /importar /adjuntar /copiar /bien /mal"
    assert shell.toolbar_text(project=None, repo=None, turns=2, session_usd=0, ceiling=0, width=200) == "sin proyecto · 2 turnos · $0.00/∞ · /ayuda /status /persona /modo /clear /detalle /tokens /blame /buscar /grep /leer /importar /adjuntar /copiar /bien /mal"
    angosto = shell.toolbar_text(project="demo", repo=("motor", "main"), turns=1, session_usd=0.1, ceiling=5.0, width=30)
    assert len(angosto) == 30 and angosto.endswith("…")
    assert shell.fit("corto", 10) == "corto" and shell.fit("x" * 50, 5) == "x" * 50  # ancho mínimo: no se recorta


@pytest.mark.parametrize("color", [True, False])
def test_encabezado_contenido_sin_red_y_no_color(monkeypatch, color):
    monkeypatch.setenv("NO_COLOR", "1") if not color else monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(config, "USE_BEDROCK", True, raising=False)
    monkeypatch.setattr(config, "AWS_PROFILE", "perfil", raising=False)
    monkeypatch.setattr(config, "DAILY_MAX_USD", 20.0, raising=False)
    c = _console(width=100, color=color)
    c.print(shell.header(config, version="0.2.22", repo=("motor", "main"), sso_minutes=42, project="demo", origin="cwd"))
    out = c.file.getvalue()
    # 0.8.1: banner con logo (la marca va en bloques) y panel; el repo del cwd ya no va aquí, sigue en la barra inferior
    for text in (shell.LOGO[0], shell.LOGO[4], shell.TAGLINE[:30], "0.2.22", "demo (cwd)", "Bedrock · perfil perfil",
                 "token SSO vigente · 42 min", "persona", "modo", "última ses.", "gasto hoy", "memoria"):
        assert text in out, text
    assert "motor@main" not in out and "╭" not in out  # sin caja
    assert "topes" not in out and "aviso diario" not in out  # 0.7.0: los topes viven en /status
    c = _console(width=100, color=color)
    c.print(shell.header(config, version="0.2.22", repo=None, sso_minutes=None, project=None, origin=None))
    assert "sin proyecto" in c.file.getvalue() and "sin token SSO vigente (aws sso login)" in c.file.getvalue()
    c = _console(width=40, color=color)
    c.print(shell.header(config, version="0.2.22", repo=None, sso_minutes=None, project=None, origin=None))  # angosta: no rompe
    out = c.file.getvalue()
    assert "minka" in out and "0.2.22 · sin proyecto · guiado" in out and len(out.strip().splitlines()) == 1  # línea compacta
    if not color:
        assert "\x1b[" not in out


def test_status_paneles_color_por_estado_y_texto_de_siempre_intacto(monkeypatch, tmp_path):
    (tmp_path / "ok").mkdir()
    for key, value in (("USE_BEDROCK", False), ("ANTHROPIC_MODEL", "m"), ("REPOS", {"ok": str(tmp_path / "ok"), "falta": str(tmp_path / "no")}),
                       ("RAG_ENABLED", False), ("AUTONOMY_LEVEL", 3)):
        monkeypatch.setattr(config, key, value, raising=False)
    fields = minka_main._status_fields(2, 0.5, "pos@main", {"bien": 1, "mal": 0})
    assert fields["repos"] == ["✓ ok (0)", "✗ falta (no encontrado)"] and fields["aws"] == "n/a (API directa)"
    c = _console(width=120)
    for panel in shell.status_panels(fields):
        c.print(panel)
    out = c.file.getvalue()
    assert "Sesión" in out and "Proyecto y repos" in out and "Memoria y feedback" in out and "✓ ok (0)" in out and "✗ falta" in out
    assert "\x1b[32m" in out and "\x1b[31m" in out  # verde y rojo por estado
    # el panel de texto de siempre, byte a byte
    captured = _console(width=120, color=False)
    monkeypatch.setattr(minka_main, "console", captured)
    minka_main._print_status(2, 0.5, "pos@main", {"bien": 1, "mal": 0})
    text = captured.file.getvalue()
    for line in (" Sesión AWS : n/a (API directa)", " Backend    : API directa — m", " Repos Go   : ✓ ok (0) | ✗ falta (no encontrado)",
                 " Ramas      : pos@main", " Feedback   : 1 /bien · 0 /mal en la sesión", " Memoria    : 2 turnos en sesión",
                 " RAG        : desactivado (Nivel 4)", " Nivel      : 3 — ApprovalGate activo", "Estado del sistema"):
        assert line in text, line


def test_modo_plano_y_sin_tty_mantienen_el_banner_de_siempre(monkeypatch):
    orch = _Orch()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.setattr(config, "USE_BEDROCK", False)
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: orch)
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    result = CliRunner().invoke(minka_main.app, [], input="salir\n")
    assert result.exit_code == 0, result.output
    assert "dev-agent" in result.output and "Sistema multi-agente" in result.output and "minga" not in result.output
    # con TTY pero en modo plano (MINKA_PLAIN=1) tampoco cambia nada
    monkeypatch.setattr(minka_main, "_is_tty", lambda: True)
    monkeypatch.setenv("MINKA_PLAIN", "1")
    with create_pipe_input() as pipe:
        reader = _reader(pipe)
        monkeypatch.setattr(minka_main, "_make_reader", lambda: reader)
        pipe.send_text(f"salir{ENTER}")
        result = CliRunner().invoke(minka_main.app, [])
    assert result.exit_code == 0, result.output
    assert "dev-agent" in result.output and "minga" not in result.output and reader.toolbar is None


def test_nivel2_imprime_encabezado_y_activa_la_barra(monkeypatch):
    orch = _Orch()
    orch.session_usd = 0.25
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.delenv("MINKA_PLAIN", raising=False)
    monkeypatch.setattr(config, "USE_BEDROCK", False)
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: orch)
    monkeypatch.setattr(minka_main, "_is_tty", lambda: True)
    monkeypatch.setattr(minka_main.render, "should_render", lambda **k: True)
    monkeypatch.setattr(shell, "cwd_repo", lambda cwd=None: ("motor", "main"))
    with create_pipe_input() as pipe:
        reader = _reader(pipe)
        monkeypatch.setattr(minka_main, "_make_reader", lambda: reader)
        pipe.send_text(f"salir{ENTER}")
        result = CliRunner().invoke(minka_main.app, [])
    assert result.exit_code == 0, result.output
    # 0.8.1: banner con logo y lema sin "minga"; el repo del cwd ya no va en el encabezado, solo en la barra inferior
    assert shell.LOGO[4] in result.output and shell.TAGLINE in result.output and "minga" not in result.output.lower()
    assert "dev-agent" not in result.output and "motor@main" not in result.output
    assert reader.toolbar is not None and "motor@main" in reader.toolbar() and "$0.25" in reader.toolbar()
