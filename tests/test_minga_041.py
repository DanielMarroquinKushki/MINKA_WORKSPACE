"""0.4.1 — modo libre completo: contexto vivo en el mensaje user de Minga, verificador de citas informativo con pie
"N/M citas ✓ · resto: criterio" y /modo visible en modo render. Modelo simulado ($0.00), datos sintéticos."""

from __future__ import annotations

import io
from pathlib import Path

from rich.console import Console

from minka import main as minka_main
from minka.config_loader import config
from minka.core import ayuda, baseline, minga, shell
from test_checkpoint_031 import _open_raw, _open_render
from test_minga_040 import _free, world  # noqa: F401 — fixture compartida

AWS_KEY = "AKIA" + "V" * 16
GO = "package gateway\n\n// ResolveToken pide el token al proveedor.\nfunc ResolveToken() string {\n\treturn \"\"\n}\n"
ANSWER = ("El token lo pide `ResolveToken` en svc-api/gateway/token.go:4. También aparece en "
          "svc-api/gateway/nada.go:9. Creo que el TTL ronda los 30 segundos, pero no lo verifiqué.")


def _project(tmp_path, monkeypatch, live_text: str):
    repo = tmp_path / "svc-api"
    (repo / "gateway").mkdir(parents=True)
    (repo / "gateway" / "token.go").write_text(GO, encoding="utf-8")
    ctx = tmp_path / "active-context"
    ctx.mkdir()
    (ctx / "demo.md").write_text(live_text, encoding="utf-8")
    (tmp_path / "projects" / "demo" / "knowledge" / "team").mkdir(parents=True)
    for key, value in (("ACTIVE_PROJECT", "demo"), ("ACTIVE_CONTEXT_DIR", str(ctx)), ("LIVE_CONTEXT_ENABLED", True),
                       ("PROJECTS_DIR", tmp_path / "projects"), ("REPOS", {"svc-api": str(repo)}),
                       ("CITATION_CHECK_ENABLED", True)):
        monkeypatch.setattr(config, key, value, raising=False)


# ---------------------------------------------------------------------------
# huellas
# ---------------------------------------------------------------------------


def test_huellas_del_guiado_y_de_minga_no_se_mueven():
    baseline.reset_cache()
    motor = (Path(__file__).parents[1] / "baseline" / "prompt_hash_motor.txt").read_text().strip()
    assert motor == "a447c50efa60" and baseline.compute_prompt_hash() == motor
    assert baseline.compute_minga_hash() == "3fe7f95c1761"


# ---------------------------------------------------------------------------
# contexto vivo en libre
# ---------------------------------------------------------------------------


def test_contexto_vivo_llega_a_minga_redactado(world, tmp_path, monkeypatch):  # noqa: F811
    _project(tmp_path, monkeypatch, f"# demo\n\n## Próximo paso\n- Probar el logon con la llave {AWS_KEY}\n")
    o = _free(world)
    o.run("¿en qué estábamos?")
    (req,) = world.client.requests
    user = req["messages"][-1]["content"]
    assert AWS_KEY not in repr(req) and "[REDACTED:AWS_ACCESS_KEY]" in user
    assert "Probar el logon con la llave" in user and user.rstrip().endswith("¿en qué estábamos?")
    assert "Probar el logon" not in str(req["system"])  # nunca en el system: la huella de Minga no se mueve


# ---------------------------------------------------------------------------
# citas informativas
# ---------------------------------------------------------------------------


def test_pie_de_libre_cuenta_citas_y_lo_no_verificable_no_bloquea(world, tmp_path, monkeypatch):  # noqa: F811
    _project(tmp_path, monkeypatch, "# demo\n")
    world.client.text = ANSWER
    o = _free(world)
    assert o.run("¿dónde se pide el token?") == ANSWER  # texto intacto: sin marcas ni bloqueo
    rec = o.last_run_record
    assert (rec["citations_total"], rec["citations_ok"], rec["citations_missing"]) == (2, 1, 1)
    assert minka_main.free_citations_text(rec) == "1/2 citas ✓ · 1 no encontrada · resto: criterio"
    assert o.free_memory.turns[-1].result.startswith("El token lo pide")
    buf = io.StringIO()
    monkeypatch.setattr(minka_main, "console", Console(file=buf, width=200, color_system=None))
    minka_main._print_free_footer(o)
    assert buf.getvalue().strip() == (
        "libre · 1/2 citas ✓ · 1 no encontrada · resto: criterio · $0.1500 esta respuesta · "
        "$0.15/$10.00 en la sesión libre"
    )


def test_pie_sin_citas_es_todo_criterio():
    assert minka_main.free_citations_text({"citations_total": 0}) == "sin citas · todo es criterio"
    assert minka_main.free_citations_text({"citations_total": 3, "citations_ok": 3}) == "3/3 citas ✓ · resto: criterio"


# ---------------------------------------------------------------------------
# /modo visible solo en modo render
# ---------------------------------------------------------------------------


def test_modo_en_la_barra_el_arranque_y_la_ayuda_solo_en_render(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out", raising=False)
    monkeypatch.setattr(config, "ACTIVE_PROJECT", None, raising=False)
    assert "/modo" in shell.SHORTCUTS and shell.SHORTCUTS.startswith("/ayuda ")
    out = " ".join(_open_render(tmp_path, monkeypatch).split())
    assert "Comandos: /ayuda, /status, /persona, /modo, /clear" in out
    raw = " ".join(_open_raw(monkeypatch).split())
    assert "/modo" not in raw and "Comandos: /ayuda, /status, /persona, /clear, /detalle" in raw


def test_ayuda_con_modo_solo_en_render(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out", raising=False)
    (tmp_path / "projects" / "demo" / "knowledge" / "extracted").mkdir(parents=True)
    (tmp_path / "projects" / "demo" / "knowledge" / "extracted" / "architecture.md").write_text("# A\ntexto\n")
    plain = ayuda.build(config, "demo")
    shown = ayuda.build(config, "demo", render_mode=True)
    assert plain[-1] == "También: /status, /persona, /detalle, /bien, /mal, /buscar, /grep, /leer (sin modelo), /copiar, salir."
    assert shown[-1] == ("También: /status, /persona, /modo, /detalle, /tokens, /bien, /mal, /buscar, /grep, /leer (sin modelo), "
                         "/importar, /adjuntar, /copiar, salir.")  # 0.5.0 y 0.6.0: solo en render
    assert shown[:-1] == plain[:-1]


def test_barra_colorea_el_segmento_del_modo():
    text = shell.toolbar_text(project="demo", repo=("svc", "main"), turns=1, session_usd=0.1, ceiling=10.0,
                              width=200, mode=minga.MODE_FREE)
    classes = [c.split(".")[-1] for c, _ in shell.toolbar_segments(text) if not c.endswith("sep")]
    assert classes == ["project", "mode", "repo", "turns", "cost", "keys"]
    guided = shell.toolbar_text(project="demo", repo=None, turns=1, session_usd=0.1, ceiling=5.0, width=200)
    assert [c.split(".")[-1] for c, _ in shell.toolbar_segments(guided) if not c.endswith("sep")] == [
        "project", "turns", "cost", "keys"]


# ---------------------------------------------------------------------------
# 0.10.0 — "Última sesión" y decisiones recientes en el mensaje user de Minga; el system no cambia
# ---------------------------------------------------------------------------

HOOK = ("## Memoria del proyecto\n- Historial de sesiones → `dev-agent/projects/demo/knowledge/team/session_log.md`\n"
        "- Decisiones (ADRs) → `dev-agent/projects/demo/knowledge/team/decisions_log.md`\n")
ADRS = ("# Decisiones\n\n## ADR-001 — Reintentos del logon\n**Fecha:** 2026-01-05\n**Estado:** Aceptada\n"
        "**Decisión:** tres reintentos.\n\n## ADR-002 — Formato de montos\n**Fecha:** 2026-01-20\n"
        "**Estado:** Aceptada\n**Decisión:** montos en centavos.\n")


def test_ultima_sesion_llega_a_minga_en_el_user_y_el_system_no_cambia(world, tmp_path, monkeypatch):  # noqa: F811
    from datetime import datetime

    from minka.core.memory import checkpoint, decisions
    from minka.core.memory import live_context as lc

    _project(tmp_path, monkeypatch, f"# demo\n\n## Próximo paso\n- Probar el logon\n\n{HOOK}")
    team = tmp_path / "projects" / "demo" / "knowledge" / "team"
    (team / "session_log.md").write_text("# Bitácora\n\n## 2026-12-01 — Logon cableado\n- Falta probar en QA.\n", encoding="utf-8")
    (team / "decisions_log.md").write_text(ADRS, encoding="utf-8")
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    assert checkpoint.save(config, "demo", f"revisa el logon con la llave {AWS_KEY}", "## Conclusión\nEl logon reintenta 3 veces.",
                           "repl", now=datetime(2026, 12, 1, 18, 5))
    assert checkpoint.save(config, "demo", "¿y el reverso?", "Va por la cola de reversos.", "repl",
                           now=datetime(2026, 12, 1, 18, 20), mode="libre")
    baseline.reset_cache()
    before = (baseline.compute_prompt_hash(), baseline.compute_minga_hash())

    o = _free(world)
    o.run("¿qué hicimos la última vez?")
    o.run("¿y qué sigue?")
    first, second = world.client.requests
    user = first["messages"][-1]["content"]
    assert isinstance(user, str) and user.rstrip().endswith("¿qué hicimos la última vez?")
    # El bloque llega en el mensaje user, redactado, con los turnos (el más reciente primero) y la bitácora.
    assert lc.LAST_SESSION_LABEL in user and AWS_KEY not in repr(first) and "[REDACTED:AWS_ACCESS_KEY]" in user
    assert user.index("2026-12-01 18:20 · libre · ¿y el reverso? → Va por la cola de reversos.") < user.index(
        "2026-12-01 18:05 · guiado · revisa el logon")
    assert "→ El logon reintenta 3 veces." in user and "## 2026-12-01 — Logon cableado" in user
    assert user.index(lc.LABEL) < user.index(lc.LAST_SESSION_LABEL) < user.index("¿qué hicimos la última vez?")
    # Sin el anzuelo: Minga no ve rutas a archivos que no puede leer.
    assert "Memoria del proyecto" not in user and "session_log.md" not in user and "Probar el logon" in user
    # Títulos de las decisiones más recientes, solo títulos.
    assert f"{decisions.RECENT_LABEL}:" in user and "montos en centavos" not in user
    assert user.index("- ADR-002 (2026-01-20, Aceptada): Formato de montos") < user.index(
        "- ADR-001 (2026-01-05, Aceptada): Reintentos del logon")
    # El system es el mismo con y sin bloque, y nada de esto está en él: la huella de Minga no se mueve.
    assert first["system"] == second["system"]
    for piece in (lc.LAST_SESSION_LABEL, "Logon cableado", "ADR-002", "Probar el logon", "El logon reintenta"):
        assert piece not in str(first["system"]), piece
    baseline.reset_cache()
    assert (baseline.compute_prompt_hash(), baseline.compute_minga_hash()) == before
    assert before[1] == "3fe7f95c1761"
    # Solo en el primer turno: después lo lleva el historial. Las decisiones recientes siguen en cada turno.
    later = second["messages"][-1]["content"]
    assert lc.LAST_SESSION_LABEL not in later and "2026-12-01 18:05" not in later
    assert f"{decisions.RECENT_LABEL}:" in later and later.rstrip().endswith("¿y qué sigue?")
    # Y el turno de Minga queda en el anillo para la próxima sesión.
    ring = checkpoint.turns(checkpoint.load(config, "demo"))
    assert [t["mode"] for t in ring] == ["guiado", "libre", "libre", "libre"]


def test_sin_punto_de_control_ni_decisiones_el_mensaje_de_minga_es_el_de_siempre(world, tmp_path, monkeypatch):  # noqa: F811
    from minka.core.memory import live_context as lc

    _project(tmp_path, monkeypatch, "# demo\n\n## Próximo paso\n- Probar el logon\n")
    monkeypatch.setattr(config, "PRIVATE_MODE", False, raising=False)
    o = _free(world)
    o.run("¿en qué estábamos?")
    (req,) = world.client.requests
    live = o.live_context()
    assert req["messages"][-1]["content"] == f"{live.user_block()}\n\n---\n\n¿en qué estábamos?"
    assert lc.LAST_SESSION_LABEL not in repr(req) and "Decisiones más recientes" not in repr(req)
