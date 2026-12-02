"""0.2.25 — redactar al imprimir (security.redact_for_screen, LiveContext.reply, MINKA_PRIVATE) y /ayuda contextual
(core/ayuda.py). Datos SINTÉTICOS: ningún KCV, ARN, serial, BIN ni trace real. Sin red ni modelo."""

from __future__ import annotations

import io
from datetime import datetime, timezone
from types import SimpleNamespace

from rich.console import Console
from typer.testing import CliRunner

from minka import main as minka_main
from minka.config_loader import config
from minka.core import ayuda, render, security
from minka.core.memory import live_context
from minka.core.orchestrator import router

SYNTH = (
    "Logon aprobado, KCV A1B2C3, trace 123456 (systemTrace 654321, f11 112233).\n"
    "Llave arn:aws:payment-cryptography:us-east-1:000000000000:key/abcdefgh12345678 importada.\n"
    "Datáfono Z9Y8X7W6V5U4T con BIN 12345678 y rango `312345`; ver pos/gateway/sender.go:118, ADR-035, 2026-12-02, v0.2.25.\n"
)


def test_redact_for_screen_tapa_kcv_arn_serial_bin_y_trace_y_respeta_lo_demas():
    out, counts = security.redact_for_screen(SYNTH)
    for valor in ("A1B2C3", "123456", "654321", "112233", "abcdefgh12345678", "Z9Y8X7W6V5U4T", "12345678", "312345"):
        assert valor not in out, valor
    assert "KCV [REDACTED:KCV]" in out and "trace [REDACTED:TRACE]" in out and "f11 [REDACTED:TRACE]" in out
    assert "[REDACTED:ARN]" in out and "[REDACTED:SERIAL]" in out and "BIN [REDACTED:BIN]" in out and "`[REDACTED:BIN]`" in out
    assert counts == {"KCV": 1, "TRACE": 3, "ARN": 1, "SERIAL": 1, "BIN": 2}
    for intacto in ("pos/gateway/sender.go:118", "ADR-035", "2026-12-02", "v0.2.25", "Logon aprobado"):
        assert intacto in out, intacto
    assert security.redact_for_screen("") == ("", {})
    assert security.redact_for_screen("texto normal sin nada")[0] == "texto normal sin nada"


def test_reply_del_contexto_vivo_sale_redactado():
    live = live_context.LiveContext(text=SYNTH, modified=datetime.now(timezone.utc), sources=["x"])
    reply = live.reply(stale_days=7)
    assert "A1B2C3" not in reply and "Z9Y8X7W6V5U4T" not in reply and "[REDACTED:KCV]" in reply
    assert "Última modificación del contexto" in reply
    # el texto que viaja al agente no cambia (lo redacta _redact_input al construir el payload)
    assert "A1B2C3" in live.user_block()


def _project(tmp_path, monkeypatch, *, knowledge: bool, private: bool = False):
    base = tmp_path / "dev-agent"
    proj = base / "projects" / "demo"
    (proj / "knowledge" / "team").mkdir(parents=True)
    (proj / "knowledge" / "extracted").mkdir()
    if knowledge:
        (proj / "knowledge" / "extracted" / "architecture.md").write_text("# demo\n\n## Flujo de compra\n\ntexto\n", encoding="utf-8")
    (proj / "knowledge" / "team" / "session_log.md").write_text(
        "# Log\n\n## 2026-12-01 — Auto-guardado por inactividad\n\nx\n\n## 2026-11-30 — Logon con KCV A1B2C3\n\nSerial Z9Y8X7W6V5U4T.\n",
        encoding="utf-8",
    )
    ac = base / "active-context"
    ac.mkdir()
    (ac / "demo.md").write_text(
        "# Contexto\n*Ticket: DEMO-123 — Integración*\n\n## Ticket actual\nbloque largo que no debe salir en /ayuda\n\n"
        "## Próximo paso\n1. Compra con KCV A1B2C3 desde el datáfono Z9Y8X7W6V5U4T.\n2. Confirmar trace 123456.\n\n## Bloqueos\nsecreto-de-bloqueo\n",
        encoding="utf-8",
    )
    for key, value in (("PROJECTS_DIR", base / "projects"), ("ACTIVE_PROJECT", "demo"), ("ACTIVE_CONTEXT_DIR", ac),
                       ("REPOS", {}), ("PRIVATE_MODE", private), ("LIVE_CONTEXT_ENABLED", True)):
        monkeypatch.setattr(config, key, value, raising=False)
    return proj


def test_private_mode_no_lee_team(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, knowledge=True, private=False)
    live = live_context.load_live_context(config, "demo")
    assert any(s.endswith("session_log.md") for s in live.sources) and "Última sesión registrada" in live.text
    _project(tmp_path / "p2", monkeypatch, knowledge=True, private=True)
    live = live_context.load_live_context(config, "demo")
    assert not any(s.endswith("session_log.md") for s in live.sources) and "Última sesión registrada" not in live.text
    assert ayuda.last_session_date(config, "demo") is None


def test_ayuda_con_knowledge_redacta_y_no_vuelca_el_archivo(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, knowledge=True)
    live = live_context.load_live_context(config, "demo")
    lines = ayuda.build(config, "demo", None, live)
    text = "\n".join(lines)
    assert lines[0] == "Repos: sin REPOS configurados" and "Última sesión registrada: 2026-11-30" in text
    assert "Próximo paso:" in text and "KCV [REDACTED:KCV]" in text and "[REDACTED:SERIAL]" in text and "trace [REDACTED:TRACE]" in text
    assert "A1B2C3" not in text and "Z9Y8X7W6V5U4T" not in text and "123456" not in text
    assert "bloque largo que no debe salir" not in text and "secreto-de-bloqueo" not in text  # nunca el archivo completo
    preguntas = [ln for ln in lines if ln.startswith("  · ")]
    assert preguntas == [
        "  · ¿Qué quedó pendiente de DEMO-123?",
        "  · ¿Qué cambió en demo desde 2026-11-30?",
        "  · ¿Cómo funciona Flujo de compra?",
    ]
    assert ayuda.knowledge_present(config, "demo") is True


def test_ayuda_sin_knowledge_propone_knowledge_init(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, knowledge=False)
    lines = ayuda.build(config, "demo", None, None)
    assert len(lines) == 4 and "minka knowledge init --project demo" in lines[2] and "Próximo paso" not in "\n".join(lines)
    assert ayuda.knowledge_present(config, "demo") is False
    assert ayuda.build(config, None, None, None) == [ayuda.NO_PROJECT]


def test_ayuda_en_el_repl_no_llama_al_modelo_y_esta_en_arranque_y_guard(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, knowledge=True)
    calls: list[str] = []

    class _Orch:
        memory = SimpleNamespace(turns=[])
        session_usd = 0.0
        quiet = False
        last_run_record = None

        def run(self, task, **kw):
            calls.append(task)
            return "nunca"

        def _citation_index(self):
            return None

        def live_context(self):
            return live_context.load_live_context(config, "demo")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: _Orch())
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    monkeypatch.setattr(config, "MEMORIA_ENABLED", False, raising=False)
    result = CliRunner().invoke(minka_main.app, [], input="/ayuda\n/loquesea\nsalir\n")
    assert result.exit_code == 0, result.output
    assert calls == []
    assert "Ayuda" in result.output and "Próximo paso:" in result.output and "KCV [REDACTED:KCV]" in result.output
    assert "Comandos: /ayuda, /status" in result.output  # línea de arranque
    assert "Comando desconocido. Disponibles: /ayuda" in result.output  # guard


def test_ayuda_mismo_texto_con_y_sin_color_y_fallo_forzado(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, knowledge=True)
    lines = ayuda.build(config, "demo", None, live_context.load_live_context(config, "demo"))
    plano, color = Console(record=True, width=120, color_system=None, file=io.StringIO()), Console(record=True, width=120, force_terminal=True, color_system="standard", file=io.StringIO())
    for c in (plano, color):
        for ln in lines:
            c.print(ln, markup=False, highlight=False)
    assert plano.export_text(clear=False) == color.export_text(clear=False)
    render.RENDER_ERRORS.clear()
    monkeypatch.setattr(ayuda, "build", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with minka_main.console.capture() as cap:
        minka_main._print_ayuda(SimpleNamespace())
    assert cap.get().strip() == minka_main.AYUDA_FALLBACK and render.RENDER_ERRORS == ["ayuda: RuntimeError"]


def test_seriales_de_8_y_tras_etiqueta_se_tapan_y_lo_demas_no(tmp_path, monkeypatch):
    texto = (
        "Terminal QA12B3CD con serial `X9Y8Z7W6` y S/N `ABC123`; la terminal maestra `000Z9ZZZ` y el repo pos/gateway/sender.go:118.\n"
        "Ver ADR-035, 2026-12-02, v0.2.25, REDACTED y HTTP 503; el commit 4b459149 no es serial.\n"
    )
    out, counts = security.redact_for_screen(texto)
    for valor in ("QA12B3CD", "X9Y8Z7W6", "ABC123", "000Z9ZZZ"):
        assert valor not in out, valor
    assert "serial `[REDACTED:SERIAL]`" in out and "S/N `[REDACTED:SERIAL]`" in out and "terminal maestra `[REDACTED:SERIAL]`" in out
    assert out.startswith("Terminal [REDACTED:SERIAL] con")
    assert counts["SERIAL"] == 4
    for intacto in ("pos/gateway/sender.go:118", "ADR-035", "2026-12-02", "v0.2.25", "REDACTED y HTTP 503", "4b459149"):
        assert intacto in out, intacto
    # en las dos rutas de pantalla: "¿en qué quedamos?" y /ayuda
    _project(tmp_path, monkeypatch, knowledge=True)
    ac = tmp_path / "dev-agent" / "active-context" / "demo.md"
    ac.write_text(ac.read_text(encoding="utf-8").replace("2. Confirmar trace 123456.", "2. Probar en el datáfono QA12B3CD, serial `X9Y8Z7W6`."), encoding="utf-8")
    live = live_context.load_live_context(config, "demo")
    assert "QA12B3CD" not in live.reply(7) and "X9Y8Z7W6" not in live.reply(7)
    texto_ayuda = "\n".join(ayuda.build(config, "demo", None, live))
    assert "QA12B3CD" not in texto_ayuda and "X9Y8Z7W6" not in texto_ayuda and "[REDACTED:SERIAL]" in texto_ayuda


def test_ayuda_sin_asteriscos_y_salta_encabezados_genericos(tmp_path, monkeypatch):
    proj = _project(tmp_path, monkeypatch, knowledge=True)
    (proj / "knowledge" / "extracted" / "architecture.md").write_text(
        "# demo\n\n## Vista general\n\ntexto\n\n## Resumen\n\n## **Flujo de reverso**\n\nmás\n", encoding="utf-8"
    )
    ac = tmp_path / "dev-agent" / "active-context" / "demo.md"
    ac.write_text(ac.read_text(encoding="utf-8").replace("1. Compra con", "1. **Compra** con"), encoding="utf-8")
    lines = ayuda.build(config, "demo", None, live_context.load_live_context(config, "demo"))
    texto = "\n".join(lines)
    assert "**" not in texto and "  1. Compra con KCV [REDACTED:KCV]" in texto
    assert "  · ¿Cómo funciona Flujo de reverso?" in texto and "Vista general" not in texto and "Resumen" not in texto
    (proj / "knowledge" / "extracted" / "architecture.md").write_text("# demo\n\n## Vista general\n\ntexto\n", encoding="utf-8")
    assert ayuda.first_heading(config, "demo") is None
    assert "  · ¿Qué riesgos tiene el código de demo?" in "\n".join(ayuda.build(config, "demo", None, None))


def test_barra_inferior_lleva_ayuda():
    from minka.core import shell

    assert shell.SHORTCUTS.startswith("/ayuda ")
    assert "/ayuda" in shell.toolbar_text(project="demo", repo=None, turns=0, session_usd=0.0, ceiling=5.0, width=200)


def test_saludo_ambiguo_sugiere_ayuda_sin_cambiar_el_enrutado():
    assert router.ASK_AMBIGUOUS.endswith(", o escribe /ayuda.")
    decision = router.local_decision("hola", [], ["architecture_agent"], {})
    assert decision is not None and decision.router in ("small_talk", "ambiguous")
