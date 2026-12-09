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
    assert baseline.compute_minga_hash() == "1326b8d6cd35"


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
