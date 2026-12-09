"""0.7.0 — limpieza de presentación (solo modo render): "Revisa antes de confiar:" en lenguaje plano, línea de
enrutamiento y estimado en /detalle, topes en /status y no en el encabezado, y pie compacto/completo (PIE en
config_local). Crudo, --quiet, --json-out y bridge byte-idénticos a 0.6.0. Modelo simulado ($0.00), datos sintéticos."""

from __future__ import annotations

import hashlib
import io
import json
import re
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console
from typer.testing import CliRunner

from minka import main as minka_main
from minka._app import PLAIN_ENV, QUIET_ENV, SOURCE_ENV
from minka.config_loader import config
from minka.core import baseline, metrics, minga, render, shell
from minka.core.orchestrator import orchestrator as orch_mod
from minka.core.orchestrator import planner
from minka.core.orchestrator.absence_check import Absence, AbsenceResult
from minka.core.orchestrator.citation_check import CitationItem
from minka.core.tools.analysis import citations as cit
from test_minga_040 import _free, world  # noqa: F401 — fixture compartida

PEDIDO = "analiza el flujo de pagos y genera un reporte de riesgos"
_VOLATILE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32}|"
                       r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[+-]\d{2}:?\d{2}|Z)?|/[^\s\"']*pytest-[^\s\"']*")


def _guided(world, monkeypatch):  # noqa: F811
    for key, value in (("PROJECTS_DIR", Path(__file__).parents[1] / "src" / "minka" / "projects"),
                       ("ACTIVE_PROJECT", "_template"), ("LIVE_CONTEXT_ENABLED", False)):
        monkeypatch.setattr(config, key, value, raising=False)
    monkeypatch.setattr(planner, "_llm_plan", lambda task, context="": planner.LLMPlan(
        [{"agent": "architecture_agent", "task": task}], None, None, 0, None))
    world.orch.route_medians_fn = lambda: {metrics.route_key("llm", 1): (0.42, 9)}
    world.orch._route_medians = None
    return world.orch


def _stderr_console():
    buf = io.StringIO()
    return Console(file=buf, width=200, color_system=None), buf


# ---------------------------------------------------------------------------
# 1) "Revisa antes de confiar:"
# ---------------------------------------------------------------------------


TEXT = ("- El token lo pide `ResolveToken` (svc-api/gateway/token.go:4).\n"
        "- Lo reintenta `RetryQueue` en svc-api/gateway/retry.go:88.\n"
        "- El TTL es 45708a4b ⚠ sin respaldo: 45708a4b\n")
ITEMS = [CitationItem("svc-api/gateway/token.go", 4, cit.STATUS_OK),
         CitationItem("svc-api/gateway/retry.go", 88, cit.STATUS_OUT_OF_RANGE)]
REVIEW_RECORD = {"plan": ["architecture_agent"], "router": "llm", "cost_usd": 0.1312, "duration_s": 19.2,
                 "citations_total": 2, "citations_ok": 1, "citations_missing": 0, "claims_unsupported": 1,
                 "claims_unread": 1}
# El bloque tal cual lo fijó el dev (0.7.0): sin la línea citada ni los valores, que van a /detalle.
EXPECTED_BLOCK = [
    "Revisa antes de confiar:",
    "svc-api/gateway/retry.go:88: el archivo tiene menos líneas que la citada; busca la línea correcta antes de usarla.",
    "1 dato de la respuesta no aparece en lo que se leyó; compruébalo antes de usarlo.",
    "1 afirmación cita archivos que no se abrieron en esta corrida; ábrelos antes de confiar en ella.",
    "● architecture · breve │ 1/2 citas │ /detalle",
]


def test_bloque_y_pie_compacto_exactos_y_detalle_con_cita_y_valores(monkeypatch):
    monkeypatch.setattr(config, "PIE", "compacto", raising=False)
    orch = SimpleNamespace(last_run_record=REVIEW_RECORD, last_profile="breve", last_absences=AbsenceResult(),
                           last_citation_items=ITEMS, session_usd=0.5, quiet=False)
    buf = io.StringIO()
    monkeypatch.setattr(minka_main, "console", Console(file=buf, width=200, color_system=None))
    minka_main._print_footer(orch, shown=True, text=TEXT)
    assert buf.getvalue().strip().splitlines() == EXPECTED_BLOCK
    minka_main._print_run_summary(orch, quiet=False, shown=True)
    assert orch.last_detail_lines[-2:] == [
        'revisar svc-api/gateway/retry.go:88: la respuesta dice "Lo reintenta `RetryQueue` en svc-api/gateway/retry.go:88"',
        "datos sin respaldo: 45708a4b",
    ]
    minka_main._print_run_summary(orch, quiet=False, shown=True)  # de un solo turno
    assert not any(line.startswith(("revisar ", "datos sin respaldo")) for line in orch.last_detail_lines)


def test_bloque_en_lenguaje_plano_sin_simbolos_ni_recortes():
    long_path = "svc-api/builder/dynamo/transaction_dispatcher_con_un_nombre_muy_largo_para_partir.go"
    items = [CitationItem(long_path, 94, cit.STATUS_SYMBOL_MOVED), CitationItem("svc-api/a.go", 9, cit.STATUS_MISSING),
             CitationItem("b.go", 3, cit.STATUS_ELIDED)]
    absences = AbsenceResult(said=1, refuted=1, items=[Absence("ColaReintentos", ["svc-api"], "refutada", "svc-api")])
    record = {"plan": ["architecture_agent"], "claims_unsupported": 1, "claims_unread": 2}
    for width in (120, 60, 40):
        console = Console(file=io.StringIO(), width=width, color_system=None, record=True)
        console.print(render.evidence_table("x", items, absences, width=width, record=record))
        plain = console.export_text()
        assert plain.splitlines()[0] == "Revisa antes de confiar:"
        for mark in ("⚠", "✗", "–", "?", "…", "La respuesta dice"):
            assert mark not in plain, (width, mark)
        flat = "".join(plain.split())
        for sentence in (f"{long_path}:94: el nombre citado está en el archivo, pero lejos de esa línea; abre el "
                         "archivo y ubica la línea correcta antes de usarla.",
                         "svc-api/a.go:9: ese archivo no existe en los repos",
                         "b.go:3: la ruta viene abreviada; pide la ruta completa para poder comprobarla.",
                         '"ColaReintentos" no existe, pero la búsqueda lo encontró en svc-api',
                         "1 dato de la respuesta no aparece en lo que se leyó; compruébalo antes de usarlo.",
                         "2 afirmaciones citan archivos que no se abrieron en esta corrida"):
            assert "".join(sentence.split()) in flat, (width, sentence)  # completa aunque la consola la parta
    assert render.evidence_table("", [CitationItem("a.go", 1, cit.STATUS_OK)], None,
                                 record={"plan": ["x"]}) is None  # sin nada que revisar no se muestra


# ---------------------------------------------------------------------------
# 2) línea de enrutamiento y estimado → /detalle
# ---------------------------------------------------------------------------


def test_linea_de_enrutamiento_va_a_detalle_y_no_al_flujo(world, monkeypatch):  # noqa: F811
    monkeypatch.delenv(QUIET_ENV, raising=False)
    o = _guided(world, monkeypatch)
    o.quiet = False
    inner, buf = _stderr_console()
    o._stderr = minka_main._RouteLineCapture(inner)
    o.run(PEDIDO)
    assert "→" not in buf.getvalue()  # nada en el flujo principal
    minka_main._print_run_summary(o, quiet=False, shown=True)
    route = o.last_detail_lines[0]
    assert route.startswith("→ architecture (") and route.endswith("· estimado ~$0.42 (mediana de 9 corridas)")
    shown = io.StringIO()
    monkeypatch.setattr(minka_main, "console", Console(file=shown, width=200, color_system=None))
    monkeypatch.setattr(o, "investigation", lambda turn=None: None)
    minka_main._print_investigation(o, "")
    assert "→ architecture (" in shown.getvalue() and "estimado ~$0.42" in shown.getvalue()
    o._stderr.print(render.dim_line("aviso de rotación"))  # lo demás pasa tal cual
    assert "aviso de rotación" in buf.getvalue()


def test_sin_modo_render_la_linea_sigue_en_stderr(world, monkeypatch):  # noqa: F811
    monkeypatch.delenv(QUIET_ENV, raising=False)
    o = _guided(world, monkeypatch)
    o.quiet = False
    inner, buf = _stderr_console()
    o._stderr = inner
    o.run(PEDIDO)
    assert "→ architecture (" in buf.getvalue() and "estimado ~$0.42 (mediana de 9 corridas)" in buf.getvalue()


# ---------------------------------------------------------------------------
# 3) topes: /status sí, encabezado no
# ---------------------------------------------------------------------------


def test_topes_en_status_y_no_en_el_encabezado(monkeypatch):
    for key, value in (("USE_BEDROCK", False), ("ANTHROPIC_MODEL", "m"), ("REPOS", {}), ("RAG_ENABLED", False),
                       ("AUTONOMY_LEVEL", 3), ("DAILY_MAX_USD", 20.0), ("SESSION_MAX_USD", 5.0),
                       ("MINGA_SESSION_MAX_USD", 10.0)):
        monkeypatch.setattr(config, key, value, raising=False)
    head = Console(file=io.StringIO(), width=160, color_system=None)
    head.print(shell.header(config, version="0.7.0", repo=None, sso_minutes=None, project="demo", origin="cwd"))
    assert "topes" not in head.file.getvalue() and "$5.00" not in head.file.getvalue()
    status = Console(file=io.StringIO(), width=200, color_system=None)
    for panel in shell.status_panels(minka_main._status_fields(0, 0.0)):
        status.print(panel)
    out = status.file.getvalue()
    assert "Topes" in out and "sesión $5.00 · ráfaga" in out and "modo libre $10.00" in out
    assert "aviso diario $20.00 (solo avisa)" in out


# ---------------------------------------------------------------------------
# 4) pie compacto / completo
# ---------------------------------------------------------------------------

RECORD = {"plan": ["architecture_agent"], "router": "llm", "cost_usd": 0.1312, "duration_s": 19.2,
          "citations_total": 2, "citations_ok": 2, "claims_unread": 0}


def _footer_out(monkeypatch, pie):
    monkeypatch.setattr(config, "PIE", pie, raising=False)
    monkeypatch.setattr(minka_main.budget, "session_max_usd", lambda: 5.0)
    orch = SimpleNamespace(last_run_record=RECORD, last_profile="breve", last_absences=None,
                           last_citation_items=[CitationItem("a.go", 1, cit.STATUS_OK)], session_usd=0.5)
    buf = io.StringIO()
    monkeypatch.setattr(minka_main, "console", Console(file=buf, width=200, color_system=None))
    minka_main._print_footer(orch, shown=True, text="")
    return buf.getvalue().strip()


def test_pie_compacto_sin_barra_ni_costo_y_completo_como_hoy(monkeypatch):
    assert minka_main.footer_compact()  # sin PIE en config_local: compacto
    compact = _footer_out(monkeypatch, "compacto")
    assert compact == "● architecture · breve │ ✓ 2/2 │ /detalle"
    assert "$" not in compact and "▰" not in compact and "▱" not in compact
    full = _footer_out(monkeypatch, "completo")
    assert full == "● architecture · breve │ $0.13 ▰▱▱▱▱▱▱▱▱▱ │ 19 s │ ✓ 2/2 │ /detalle"
    assert _footer_out(monkeypatch, "rarísimo") == compact  # valor desconocido: compacto


def test_pie_de_libre_compacto_y_costo_en_detalle(world, monkeypatch):  # noqa: F811
    o = _free(world)
    o.run("hola minga")
    buf = io.StringIO()
    monkeypatch.setattr(minka_main, "console", Console(file=buf, width=200, color_system=None))
    minka_main._print_free_footer(o, compact=True)
    minka_main._print_free_footer(o)
    compact, full = buf.getvalue().strip().splitlines()
    assert compact == "libre · sin citas · todo es criterio · /detalle"
    assert full == "libre · sin citas · todo es criterio · $0.1500 esta respuesta · $0.15/$10.00 en la sesión libre"
    minka_main._print_run_summary(o, quiet=False, shown=True)
    assert o.last_detail_lines[-1] == "$0.1500 esta respuesta · $0.15/$10.00 en la sesión libre"


# ---------------------------------------------------------------------------
# crudo, quiet, json-out y bridge byte-idénticos a 0.6.0
# ---------------------------------------------------------------------------


def _norm(text: str) -> str:
    return _VOLATILE.sub("<v>", text)


def _scenarios(world, tmp_path, monkeypatch) -> dict[str, str]:  # noqa: F811
    for env in (QUIET_ENV, PLAIN_ENV, SOURCE_ENV, "NO_COLOR"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    monkeypatch.setattr(orch_mod, "perf_counter", lambda: 100.0)
    monkeypatch.setattr(config, "MEMORIA_ENABLED", False, raising=False)
    monkeypatch.setattr(minka_main, "_is_tty", lambda: False)
    o = _guided(world, monkeypatch)
    o._stderr = Console(stderr=True)  # stderr real: CliRunner lo captura
    monkeypatch.setattr(minka_main, "_make_orchestrator", lambda: o)
    runner = CliRunner()
    out: dict[str, str] = {}

    def invoke(name, args, stdin=None, env=None):
        for key, value in (env or {}).items():
            monkeypatch.setenv(key, value)
        r = runner.invoke(minka_main.app, args, input=stdin)
        for key in env or {}:
            monkeypatch.delenv(key, raising=False)
        out[name] = _norm(f"exit={r.exit_code}\n{r.output}")
        o.clear_session()
        o.mode = o.last_mode = minga.MODE_GUIDED

    invoke("crudo", [], f"{PEDIDO}\n/detalle\n/modo libre\nhola minga\nsalir\n")
    invoke("quiet", ["--quiet", PEDIDO])
    target = tmp_path / "salida.json"
    invoke("json_out", ["--json-out", str(target), PEDIDO])
    out["json_out_file"] = _norm(json.dumps(json.loads(target.read_text()), sort_keys=True, ensure_ascii=False))
    invoke("bridge", [PEDIDO], env={SOURCE_ENV: "bridge"})
    return out


# sha256[:16] de cada salida con el árbol de 0.6.0 (git archive c004fca) y este mismo escenario y conftest.
GOLDEN_060 = {"crudo": "22fc3ecfb9678b18", "quiet": "41d4c21a684b70d7", "json_out": "2a17803f2aa6575a",
              "json_out_file": "fcebee7bcfdbde03", "bridge": "2a17803f2aa6575a"}


def test_crudo_quiet_json_out_y_bridge_byte_identicos_a_060(world, tmp_path, monkeypatch):  # noqa: F811
    outs = _scenarios(world, tmp_path, monkeypatch)
    assert "→ architecture (" in outs["crudo"] and "estimado ~$0.42" in outs["crudo"]  # en crudo la línea sigue
    hashes = {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in outs.items()}
    assert hashes == GOLDEN_060, json.dumps(hashes, indent=1)


def test_huellas_intactas():
    baseline.reset_cache()
    assert baseline.compute_prompt_hash() == "a447c50efa60" and baseline.compute_minga_hash() == "3fe7f95c1761"
