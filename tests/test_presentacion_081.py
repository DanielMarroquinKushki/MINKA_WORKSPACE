"""0.8.1 — banner de arranque con logo y ancho adaptable (solo modo render con TTY, core/shell.py y main.py): logo +
panel de datos si cabe, una línea compacta si no; sin "minga" en el lema ni topes en el banner. Sin TTY, crudo,
--quiet, --json-out y bridge byte-idénticos a 0.8.0. Datos sintéticos."""

from __future__ import annotations

import getpass
import hashlib
import io
import json
from datetime import date
from types import SimpleNamespace

from rich.console import Console

from minka import main as minka_main
from minka.config_loader import config
from minka.core import baseline, shell
from test_minga_040 import world  # noqa: F401 — fixture compartida
from test_presentacion_070 import GOLDEN_060, _scenarios

CFG = SimpleNamespace(USE_BEDROCK=True, AWS_PROFILE="bedrock")
DATOS = dict(version="0.8.1", sso_minutes=42, project="amex-colombia", origin="cwd", user="daniel.marroquin",
             persona={"tono": "directo", "profundidad": "normal", "idioma": "es", "riesgo": "equilibrado"}, mode="guiado",
             last_session="2026-12-08 17:42", spent_today=0.42, memory="12 notas · 2 por revisar")
ANCHO = """\
   ╱╲  ╱╲                            daniel.marroquin@amex-colombia
  ╱  ╲╱  ╲                           ──────────────────────────────
  ╲  ╱╲  ╱                           versión      0.8.1
   ╲╱  ╲╱                            proyecto     amex-colombia (cwd)
█   █  ███  █   █  █   █   ███       backend      Bedrock · perfil bedrock
██ ██   █   ██  █  █  █   █   █      sesión AWS   token SSO vigente · 42 min
█ █ █   █   █ █ █  ███   █████       persona      directo · es
█   █   █   █  ██  █  █  █   █       modo         guiado
█   █  ███  █   █  █   █  █   █      última ses.  2026-12-08 17:42
personas + agentes sobre tu código   gasto hoy    $0.42
                                     memoria      12 notas · 2 por revisar"""
COMPACTA = "╱╲ minka 0.8.1 · amex-colombia · guiado · persona: directo · retomando 2026-12-08"


def _out(width: int, color: bool = False, **cambios) -> str:
    console = Console(file=io.StringIO(), width=width, force_terminal=True, color_system="standard" if color else None)
    console.print(shell.header(CFG, **{**DATOS, **cambios}))
    return console.file.getvalue()


def _lines(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.rstrip("\n").splitlines())


def test_ancho_suficiente_logo_y_panel_con_los_campos_y_sin_topes():
    banner = shell.header(CFG, **DATOS)
    assert banner.min_width() == 76  # logo 34 + 3 + panel 39 con estos datos
    for width in (76, 78, 120):
        assert _lines(_out(width)) == ANCHO, width
    assert [label for label, _ in banner.rows] == ["versión", "proyecto", "backend", "sesión AWS", "persona", "modo",
                                                   "última ses.", "gasto hoy", "memoria"]
    out = _out(120)
    assert not any(palabra in out.lower() for palabra in ("tope", "ráfaga", "aviso diario", "repo")) and "╭" not in out


def test_ancho_estrecho_una_linea_compacta():
    assert len(COMPACTA) == 81
    largo = "nota " * 12  # un valor largo hace que el banner ancho pida más de 90 columnas: sale la línea completa
    assert shell.header(CFG, **{**DATOS, "memory": largo}).min_width() > 90
    assert _out(90, memory=largo).rstrip("\n") == COMPACTA and _out(81, memory=largo).rstrip("\n") == COMPACTA
    # si no cabe caen los tramos del final (el aviso "↩ Retomando…" de abajo sigue trayendo la fecha); nunca se parte
    esperado = {80: "╱╲ minka 0.8.1 · amex-colombia · guiado · persona: directo", 75: "╱╲ minka 0.8.1 · amex-colombia · guiado · persona: directo",
                58: "╱╲ minka 0.8.1 · amex-colombia · guiado · persona: directo", 57: "╱╲ minka 0.8.1 · amex-colombia · guiado",
                30: "╱╲ minka 0.8.1 · amex-colombia", 12: "╱╲ minka 0.…"}
    for width, linea in esperado.items():
        out = _out(width, memory=largo).rstrip("\n")
        assert out == linea and "█" not in out, width
    assert _lines(_out(75)) == esperado[75]  # con los datos normales el banner ancho pide 76: a 75 va la compacta
    sin = _out(75, persona=None, last_session=None).strip()
    assert sin == "╱╲ minka 0.8.1 · amex-colombia · guiado · persona: por defecto"  # sin punto de control no hay "retomando"


def test_sin_datos_no_rompe_y_usa_valores_por_defecto():
    cfg = SimpleNamespace(USE_BEDROCK=False)
    console = Console(file=io.StringIO(), width=100, color_system=None)
    console.print(shell.header(cfg, version="0.8.1", sso_minutes=None, project=None, origin=None))
    out = console.file.getvalue()
    for texto in ("tú@sin proyecto", "API directa", "n/a (API directa)", "por defecto", "guiado", "—"):
        assert texto in out, texto


def test_colores_de_siempre_y_no_color(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    color = _out(100, color=True)
    assert "\x1b[33m   ╱╲  ╱╲" in color and "\x1b[32m█   █  ███" in color  # tejido ámbar, marca verde
    assert "\x1b[2mpersonas + agentes sobre tu código" in color and "\x1b[32mtoken SSO vigente · 42 min" in color
    assert "\x1b[2mversión" in color  # etiqueta tenue, valor claro
    assert "\x1b[33m╱╲\x1b[0m \x1b[1;32mminka\x1b[0m" in _out(60, color=True)
    monkeypatch.setenv("NO_COLOR", "1")
    for width in (100, 60):
        console = Console(file=io.StringIO(), width=width, force_terminal=True)
        console.print(shell.header(CFG, **DATOS))
        out = console.file.getvalue()
        assert "\x1b[3" not in out and "\x1b[1;3" not in out and ("╱╲" in out and "minka" in out.lower() or "█" in out)


def test_minga_ya_no_aparece_en_el_lema():
    assert shell.TAGLINE == "personas + agentes sobre tu código" and shell.LOGO[-1] == shell.TAGLINE
    assert "minga" not in (_out(120) + _out(60)).lower()


def test_campos_del_banner_desde_datos_locales(tmp_path, monkeypatch):
    project = "demo"
    for key, value in (("PROJECTS_DIR", tmp_path / "projects"), ("OUTPUT_DIR", tmp_path / "out"), ("ACTIVE_PROJECT", project),
                       ("PROJECT_ORIGIN", "cwd"), ("USE_BEDROCK", False), ("MEMORIA_ENABLED", True), ("PRIVATE_MODE", False),
                       ("PERSONA", {"TONO": "directo", "IDIOMA": "es"})):
        monkeypatch.setattr(config, key, value, raising=False)
    team = tmp_path / "projects" / project / "knowledge" / "team"
    team.mkdir(parents=True)
    (team / "session_log.md").write_text(
        "## 2026-12-08 — Memoria aprobada por x\n\n- nota uno _(aprobada 10:01)_\n- nota dos _(aprobada 10:02)_\n- viñeta normal\n", encoding="utf-8")
    pend = tmp_path / "projects" / project / "memoria" / "pendientes"
    pend.mkdir(parents=True)
    (pend / "a.json").write_text(json.dumps({"id": "a", "fecha": date.today().isoformat(), "proyecto": project, "texto": "t"}), encoding="utf-8")
    (pend / "vieja.json").write_text(json.dumps({"id": "v", "fecha": "2020-01-01", "proyecto": project, "texto": "t"}), encoding="utf-8")
    state = tmp_path / "out" / "state"
    state.mkdir(parents=True)
    (state / f"checkpoint_{project}.json").write_text(json.dumps({"ts": "2026-12-08 17:42", "project": project, "topic": "t"}), encoding="utf-8")

    fields = minka_main._banner_fields(project)
    assert fields["user"] == getpass.getuser()  # el usuario real de la máquina, completo
    assert fields["persona"]["tono"] == "directo" and fields["persona"]["idioma"] == "es" and fields["mode"] == "guiado"
    assert fields["last_session"] == "2026-12-08 17:42" and fields["spent_today"] == 0.0
    assert fields["memory"] == "2 notas · 1 por revisar" and (pend / "vieja.json").is_file()  # cuenta sin borrar
    monkeypatch.setenv("MINKA_USER", "otra.dev")
    assert minka_main._banner_fields(project)["user"] == "otra.dev"
    monkeypatch.setattr(config, "MEMORIA_ENABLED", False, raising=False)
    monkeypatch.setattr(config, "PERSONA", None, raising=False)
    fields = minka_main._banner_fields(project)
    assert fields["memory"] == "desactivada" and fields["persona"] is None

    captured = Console(file=io.StringIO(), width=120, color_system=None)
    monkeypatch.setattr(minka_main, "console", captured)
    minka_main._print_header_nivel2()
    out = captured.file.getvalue()
    assert "otra.dev@demo" in out and "demo (cwd)" in out and "2026-12-08 17:42" in out and "$0.00" in out
    assert "desactivada" in out and "por defecto" in out and "tope" not in out.lower()


def test_sin_tty_crudo_quiet_json_out_y_bridge_byte_identicos_a_080(world, tmp_path, monkeypatch):  # noqa: F811
    # El escenario corre sin TTY (crudo por stdin, quiet, json-out y bridge). 0.8.0 (git archive 813d158) da estos
    # mismos hashes, que vienen de 0.6.0: una sola referencia.
    outs = _scenarios(world, tmp_path, monkeypatch)
    assert "╱╲" not in outs["crudo"] and "█" not in outs["crudo"]  # el banner nuevo no sale fuera de render
    hashes = {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in outs.items()}
    assert hashes == GOLDEN_060, json.dumps(hashes, indent=1)


def test_huellas_intactas():
    baseline.reset_cache()
    assert baseline.compute_prompt_hash() == "a447c50efa60" and baseline.compute_minga_hash() == "3fe7f95c1761"
