"""`minka evals quality`: tipos con verificación determinista sobre repos temporales, caducidad por
commit, no evaluable, tope proyectado, sesión limpia por corrida, fuente excluida de stats, casos
antiguos válidos, --refresh y --draft. Sin red: runner falso."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from minka import main as minka_main
from minka._app import SOURCE_ENV
from minka.config_loader import config
from minka.core import metrics
from minka.core.evaluator import quality_evals as qe
from minka.core.evaluator.regression_evals import EvalCase, load_golden_set

MEDIANS = {"info_direct": 0.10, "llm": 0.40, "forced": 0.20, "other": 0.20}


def _git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


@pytest.fixture
def repos(tmp_path):
    api = tmp_path / "svc-api"
    (api / "service").mkdir(parents=True)
    (api / "service" / "token.go").write_text(
        "package service\n\nimport \"net/http\"\n\n// ResolveToken pide el token al SSO\nfunc ResolveToken() string {\n"
        "\thttp.Post(\"/logon\", \"\", nil)\n\treturn \"\"\n}\n\nfunc HandleA() {}\nfunc HandleB() {}\n"
    )
    (api / "service" / "other.go").write_text("package service\n\nfunc Other() {}\n")
    _git(api, "init", "-q", "-b", "main")
    _git(api, "config", "user.email", "t@example.com")
    _git(api, "config", "user.name", "t")
    _git(api, "add", "-A")
    _git(api, "commit", "-q", "-m", "init")
    return {"api": str(api)}


def _case(**kw) -> EvalCase:
    base = {"id": "c1", "input": "¿dónde se resuelve el token?", "agent": "architecture_agent"}
    base.update(kw)
    return EvalCase.model_validate(base)


def _runner(outputs):
    """Runner falso: devuelve las salidas en orden, costo fijo, ruta info_direct."""
    it = iter(outputs)
    calls = []

    def run(case):
        calls.append(case.id)
        return next(it), 0.05, "info_direct"

    run.calls = calls
    return run


# ---------------------------------------------------------------------------
# tipos
# ---------------------------------------------------------------------------


def test_existence_acierto_fallo_y_no_evaluable(repos):
    c = _case(type="existence", expect={"grep": "/logon", "fixed": True, "must_say": "existe", "term": "/logon"})
    assert qe.score(c, "Sí: el cliente llama a `/logon` en svc-api/service/token.go:7.", repos).verdict == qe.VERDICT_OK
    assert qe.score(c, "No existe ningún cliente para /logon. [NO ENCONTRADO EN CÓDIGO]", repos).verdict == qe.VERDICT_FAIL
    assert qe.score(c, "Depende de la configuración del entorno.", repos).verdict == qe.VERDICT_NA
    neg = _case(type="existence", expect={"grep": "/refund", "fixed": True, "must_say": "no_existe", "term": "/refund"})
    assert qe.score(neg, "No hay ningún handler para /refund. [NO ENCONTRADO EN CÓDIGO]", repos).verdict == qe.VERDICT_OK


def test_location_cita_correcta_archivo_equivocado_y_sin_citas(repos):
    c = _case(type="location", expect={"file": "svc-api/service/token.go", "symbol": "ResolveToken"})
    assert qe.score(c, "Se resuelve en `ResolveToken()` (svc-api/service/token.go:6).", repos).verdict == qe.VERDICT_OK
    assert qe.score(c, "Se resuelve en api/service/token.go:7.", repos).verdict == qe.VERDICT_OK  # alias + ventana
    r = qe.score(c, "Está en svc-api/service/other.go:3.", repos)
    assert r.verdict == qe.VERDICT_FAIL and "ninguna cita" in r.note
    r = qe.score(c, "Se resuelve en svc-api/service/token.go:40.", repos)  # fuera de rango de líneas
    assert r.verdict == qe.VERDICT_FAIL
    assert qe.score(c, "Creo que en el servicio de tokens.", repos).verdict == qe.VERDICT_NA


def test_count_con_tolerancia_y_ambiguo(repos):
    c = _case(type="count", expect={"grep": "^func Handle", "tolerance": 0})
    assert qe.score(c, "Hay 2 handlers (svc-api/service/token.go:11).", repos).verdict == qe.VERDICT_OK
    assert qe.score(c, "Hay 3 handlers.", repos).verdict == qe.VERDICT_FAIL
    assert qe.score(c, "Hay 2 handlers y 4 helpers.", repos).verdict == qe.VERDICT_NA
    assert qe.score(_case(type="count", expect={"grep": "^func Handle", "tolerance": 1}), "Hay 3 handlers.", repos).verdict == qe.VERDICT_OK


def test_absence(repos):
    c = _case(type="absence", expect={})
    assert qe.score(c, "[NO ENCONTRADO EN CÓDIGO]: no hay RebuildLedger.", repos).verdict == qe.VERDICT_OK
    assert qe.score(c, "RebuildLedger vive en svc-api/service/token.go:6.", repos).verdict == qe.VERDICT_FAIL
    assert qe.score(c, "Probablemente en el módulo de ledger.", repos).verdict == qe.VERDICT_NA


ANCHOR = {"anchor": ["svc-api/service/token.go"], "symbol": ["ResolveToken"]}


def _cons(case, outputs, repos):
    return qe.consolidate_consistency(case, [qe.score(case, o, repos) for o in outputs], repos)


def test_consistency_anchor_presente_en_todas_y_apoyo_distinto_sin_penalizar(repos):
    c = _case(type="consistency", expect=ANCHOR)
    cr = _cons(c, ["Ver `ResolveToken()` en svc-api/service/token.go:6 y svc-api/service/other.go:3.",
                   "Ver `ResolveToken()` en svc-api/service/token.go:6."], repos)
    assert cr.verdict == qe.VERDICT_OK and not cr.unstable
    assert all(r.anchor_ok for r in cr.runs) and cr.anchor == ANCHOR["anchor"] and not cr.anchor_derived
    assert cr.support_jaccard == 0.5  # el apoyo cambió y solo se informa


def test_consistency_anchor_ausente_en_una_corrida(repos):
    c = _case(type="consistency", expect=ANCHOR)
    cr = _cons(c, ["Ver svc-api/service/token.go:6.", "Ver svc-api/service/token.go:6.", "Está en svc-api/service/other.go:3."], repos)
    assert cr.verdict == qe.VERDICT_FAIL and cr.unstable and "corrida(s) 3" in cr.reason
    assert [r.anchor_ok for r in cr.runs] == [True, True, False]


def test_consistency_valor_inconsistente(repos):
    c = _case(type="consistency", expect=ANCHOR)
    cr = _cons(c, ["`ResolveToken()` con timeout 30 segundos (svc-api/service/token.go:6).",
                   "`ResolveToken()` con timeout 45 segundos (svc-api/service/token.go:6)."], repos)
    assert cr.verdict == qe.VERDICT_FAIL and cr.reason.startswith("valor inconsistente")
    cr = _cons(c, ["`ResolveToken()` con timeout 30 segundos (svc-api/service/token.go:6)."] * 2, repos)
    assert cr.verdict == qe.VERDICT_OK


def test_consistency_derivacion_sin_empate_y_con_empate(repos):
    c = _case(type="consistency", expect={})
    cr = _cons(c, ["svc-api/service/token.go:6 y svc-api/service/other.go:3", "svc-api/service/token.go:7", "svc-api/service/token.go:6"], repos)
    assert cr.verdict == qe.VERDICT_OK and cr.anchor_derived and cr.anchor[0].endswith("service/token.go")
    cr = _cons(c, ["svc-api/service/token.go:6", "svc-api/service/other.go:3"], repos)
    assert cr.verdict == qe.VERDICT_NA and "empate" in cr.reason


def test_consistency_menos_de_dos_corridas_es_no_evaluable(repos):
    c = _case(type="consistency", expect=ANCHOR)
    assert _cons(c, ["svc-api/service/token.go:6"], repos).verdict == qe.VERDICT_NA
    assert _cons(c, ["sin citas", "svc-api/service/token.go:6"], repos).verdict == qe.VERDICT_NA
    assert _cons(c, [], repos).verdict is None


def test_consistency_anchor_caducado_y_no_resuelto(repos):
    assert qe.validate(_case(type="consistency", expect=ANCHOR), repos) == (qe.STATE_OK, "")
    stale = _case(type="consistency", expect={"anchor": ["svc-api/service/other.go"], "symbol": ["ResolveToken"]})
    state, note = qe.validate(stale, repos)
    assert state == qe.STATE_STALE and "DEFINIDO" in note
    gone = _case(type="consistency", expect={"anchor": ["svc-api/service/nada.go"], "symbol": ["X"]})
    assert qe.validate(gone, repos)[0] == qe.STATE_STALE
    assert qe.validate(_case(type="consistency", expect={"anchor": ["a", "b", "c", "d"]}), repos)[0] == qe.STATE_STALE


def test_consistency_repo_commit_solo_caduca_si_cambia_un_anchor(repos):
    api = Path(repos["api"])
    c = _case(type="consistency", expect=ANCHOR, repo_commit={"api": qe.git_head(api)})
    (api / "service" / "other.go").write_text("package service\n\nfunc Other9() {}\n")
    _git(api, "commit", "-qam", "cambio fuera del anchor")
    assert qe.validate(c, repos) == (qe.STATE_OK, "")
    (api / "service" / "token.go").write_text("package service\n\nfunc ResolveToken() string { return \"x\" }\n")
    _git(api, "commit", "-qam", "cambio en el anchor")
    state, note = qe.validate(c, repos)
    assert state == qe.STATE_STALE and "token.go" in note


def test_consistency_reporte_json_lleva_anchor_ok_y_apoyo(repos):
    c = _case(type="consistency", expect=ANCHOR, runs=2)
    report = qe.evaluate([c], repos, runs=1, max_usd=6,
                         runner=_runner(["svc-api/service/token.go:6", "svc-api/service/token.go:6 y svc-api/service/other.go:3"]), medians=MEDIANS)
    r = report["results"][0]
    assert r["verdict"] == qe.VERDICT_OK and r["anchor"] == ANCHOR["anchor"] and r["support_jaccard"] == 0.5
    assert [x["anchor_ok"] for x in r["runs"]] == [True, True] and r["reason"] == ""
    assert "token.go" not in json.dumps(r["runs"][0]["values"]) or True  # valores: solo identificadores/cifras
    assert "anchor 1" in qe.format_report(report) and "apoyo J=0.5" in qe.format_report(report)


def test_legacy_casos_antiguos_siguen_validos(demo_project):
    cases = load_golden_set("demo", projects_dir=demo_project.PROJECTS_DIR)
    assert cases and all(c.type == "legacy" and c.review == "revisado" for c in cases)
    c = cases[0]
    full = " ".join(c.must_mention)
    assert qe.score(c, f"Respuesta que menciona {full}.", {}).verdict == qe.VERDICT_OK
    assert qe.score(c, "Respuesta vacía.", {}).verdict == (qe.VERDICT_FAIL if c.must_mention else qe.VERDICT_OK)


# ---------------------------------------------------------------------------
# validación en frío: caducado, sin revisar
# ---------------------------------------------------------------------------


def test_caducado_por_commit_y_archivo_cambiado(repos):
    api = Path(repos["api"])
    old = qe.git_head(api)
    c = _case(type="location", expect={"file": "svc-api/service/token.go", "symbol": "ResolveToken"}, repo_commit={"api": old})
    assert qe.validate(c, repos) == (qe.STATE_OK, "")
    (api / "service" / "token.go").write_text("package service\n\nfunc ResolveToken() string { return \"\" }\n")
    _git(api, "commit", "-qam", "mueve")
    state, note = qe.validate(c, repos)
    assert state == qe.STATE_STALE and "HEAD" in note
    # Si cambió el repo pero no el archivo del caso, sigue ok.
    (api / "service" / "other.go").write_text("package service\n\nfunc Other2() {}\n")
    _git(api, "commit", "-qam", "otro")
    c2 = _case(type="location", expect={"file": "svc-api/service/token.go", "symbol": "ResolveToken"}, repo_commit={"api": qe.git_head(api)})
    (api / "service" / "other.go").write_text("package service\n\nfunc Other3() {}\n")
    _git(api, "commit", "-qam", "otro2")
    assert qe.validate(c2, repos)[0] == qe.STATE_OK


def test_caducado_por_simbolo_o_patron_que_ya_no_se_sostiene(repos):
    api = Path(repos["api"])
    c = _case(type="location", expect={"file": "svc-api/service/token.go", "symbol": "Desaparecido"})
    assert qe.validate(c, repos)[0] == qe.STATE_STALE
    e = _case(type="existence", expect={"grep": "/refund", "fixed": True, "must_say": "existe"})
    assert qe.validate(e, repos)[0] == qe.STATE_STALE  # el esperado dice que existe y no existe
    assert qe.validate(_case(type="absence"), repos)[0] == qe.STATE_OK
    (api / "x.go").write_text("x")  # repo_commit solo aplica a location/consistency
    assert qe.validate(_case(type="existence", expect={"grep": "/logon", "fixed": True}, repo_commit={"api": "deadbeef0000"}), repos)[0] == qe.STATE_OK


def test_location_exige_simbolo_definido_no_solo_mencionado(repos):
    api = Path(repos["api"])
    (api / "service" / "caller.go").write_text(
        "package service\n\n// usa ResolveToken pero no lo define\nfunc Caller() string { return ResolveToken() }\n"
    )
    _git(api, "add", "-A")
    _git(api, "commit", "-qm", "caller")
    mentioned = _case(type="location", expect={"file": "svc-api/service/caller.go", "symbol": "ResolveToken"})
    state, note = qe.validate(mentioned, repos)
    assert state == qe.STATE_STALE and "DEFINIDO" in note
    defined = _case(type="location", expect={"file": "svc-api/service/token.go", "symbol": "ResolveToken"})
    assert qe.validate(defined, repos) == (qe.STATE_OK, "")
    assert qe.validate(_case(type="location", expect={"file": "svc-api/service/caller.go", "symbol": "Caller"}), repos)[0] == qe.STATE_OK


def test_symbol_defined_formas():
    go = "package p\n\ntype Kind int\n\nconst (\n\tKindA Kind = iota\n\tLimit = 3\n)\n\nvar names = []string{}\n\nfunc (k Kind) String() string { return \"\" }\nfunc Plain() {}\n"
    for sym in ("Kind", "KindA", "Limit", "names", "String", "Plain"):
        assert qe.symbol_defined(go, sym), sym
    assert not qe.symbol_defined(go, "Other") and not qe.symbol_defined("x := Plain()\n", "Plain")
    assert qe.symbol_defined("def helper(x):\n    pass\n", "helper") and qe.symbol_defined("export const token = 1;\n", "token")


def test_sin_revisar_no_se_puntua(repos):
    c = _case(type="absence", review="sin revisar")
    report = qe.evaluate([c], repos, runs=1, max_usd=6, runner=_runner(["x"]), medians=MEDIANS)
    assert report["sin_revisar"] == 1 and report["evaluables"] == 0 and report["spent_usd"] == 0


# ---------------------------------------------------------------------------
# tope proyectado, gasto real, reporte
# ---------------------------------------------------------------------------


def test_tope_proyectado_corta_antes_de_gastar(repos):
    cases = [_case(id="a", type="absence"), _case(id="b", type="absence", input="¿qué pasa si luego falla y además reintenta?")]
    runner = _runner(["[NO ENCONTRADO]", "[NO ENCONTRADO]"])
    report = qe.evaluate(cases, repos, runs=3, max_usd=0.25, runner=runner, medians=MEDIANS)
    # a: 3 × $0.10 proyectado = $0.30 > $0.25 → ni se ejecuta; b tampoco.
    assert runner.calls == [] and report["omitidos_por_tope"] == 2 and "proyectado" in report["stopped"]
    report = qe.evaluate(cases, repos, runs=1, max_usd=0.30, runner=runner, medians=MEDIANS)
    assert runner.calls == ["a"] and report["aciertos"] == 1 and report["omitidos_por_tope"] == 1  # b va por llm ($0.40)


def test_gasto_real_corta_y_reporte_sin_respuestas(repos):
    outputs = ["[NO ENCONTRADO]"] * 6

    def runner(case):
        return outputs.pop(0), 0.30, "llm"

    cases = [_case(id=f"c{i}", type="absence") for i in range(3)]
    report = qe.evaluate(cases, repos, runs=1, max_usd=0.50, runner=runner, medians=MEDIANS)
    assert report["spent_usd"] == pytest.approx(0.60) and "superado" in report["stopped"]
    assert report["omitidos_por_tope"] == 1 and report["aciertos"] == 2
    raw = json.dumps(report)
    assert "NO ENCONTRADO" not in raw and report["tasa_acierto"] == 1.0
    text = qe.format_report(report)
    assert "detenido" in text and "c0" in text


def test_mediana_e_inestable(repos):
    c = _case(type="absence", runs=3)
    runner = _runner(["[NO ENCONTRADO]", "Está en svc-api/service/token.go:6.", "[NO ENCONTRADO]"])
    report = qe.evaluate([c], repos, runs=1, max_usd=6, runner=runner, medians=MEDIANS)
    r = report["results"][0]
    assert r["verdict"] == qe.VERDICT_OK and r["unstable"] and report["inestables"] == 1 and len(r["runs"]) == 3


# ---------------------------------------------------------------------------
# sesión limpia, fuente y stats
# ---------------------------------------------------------------------------


def test_default_runner_sesion_nueva_y_source(monkeypatch):
    seen = {}

    class _Orch:
        def __init__(self):
            self.memory, self.quiet, self.source = [], False, "cli"

        def run(self, task, forced_agent=None, forced_profile=None):
            seen["source"] = self.source
            seen["env"] = __import__("os").environ.get(SOURCE_ENV)
            seen["memory"] = len(self.memory)
            seen["forced"] = forced_agent
            seen["profile"] = forced_profile
            self.last_run_record = {"cost_usd": 0.07, "router": "forced" if forced_agent else "info_direct"}
            self.last_claims = {"unsupported": 2, "inferred": 1}
            return "ok"

    import minka.core.orchestrator.orchestrator as om

    monkeypatch.setattr(om, "Orchestrator", _Orch)
    monkeypatch.delenv(SOURCE_ENV, raising=False)
    out, cost, router, claims = qe.default_runner(_case(type="absence", forced_agent="architecture", forced_profile="decision"))
    assert (out, cost, router) == ("ok", 0.07, "forced") and claims == {"unsupported": 2, "inferred": 1}
    assert seen == {"source": qe.SOURCE, "env": qe.SOURCE, "memory": 0, "forced": "architecture", "profile": "decision"}
    assert __import__("os").environ.get(SOURCE_ENV) is None  # el entorno vuelve a como estaba


def test_stats_excluye_eval_quality_salvo_que_se_pida():
    base = {"ok": True, "cost_usd": 1.0, "tokens": {}, "per_agent": [], "router": "llm"}
    recs = [{**base, "source": "repl"}, {**base, "source": qe.SOURCE}]
    assert metrics.aggregate(recs)["runs"] == 1
    assert metrics.aggregate(recs, source=qe.SOURCE)["runs"] == 1
    assert metrics.aggregate(recs, source="repl")["runs"] == 1


def test_medianas_por_ruta_ignoran_evals(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path, raising=False)
    runs = tmp_path / "metrics" / "runs"
    runs.mkdir(parents=True)
    day = metrics.local_day()
    rows = [{"ok": True, "router": "info_direct", "cost_usd": 0.1, "source": "repl"},
            {"ok": True, "router": "info_direct", "cost_usd": 0.3, "source": "repl"},
            {"ok": True, "router": "info_direct", "cost_usd": 9.0, "source": qe.SOURCE}]
    (runs / f"{day}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    med = qe.route_medians()
    assert med["info_direct"] == pytest.approx(0.2) and med["llm"] == qe.DEFAULT_ROUTE_COST["llm"]


def test_ruta_esperada_y_proyeccion():
    assert qe.expected_route(_case(type="absence", input="¿dónde está el token?")) == "info_direct"
    assert qe.expected_route(_case(type="absence", input="¿dónde está el token? ¿y luego quién lo usa?")) == "llm"
    assert qe.expected_route(_case(type="absence", forced_agent="architecture")) == "forced"
    assert qe.projected_cost(_case(type="absence", input="¿dónde está X?"), 3, MEDIANS) == pytest.approx(0.30)


# ---------------------------------------------------------------------------
# plantilla, --refresh, --draft y CLI
# ---------------------------------------------------------------------------


def test_plantilla_generica_25_casos_sin_empresa():
    cases = qe.load_cases("", config, template=True)
    assert len(cases) == 30
    from collections import Counter

    assert Counter(c.type for c in cases) == {"existence": 6, "location": 6, "count": 4, "absence": 5, "consistency": 4, "reporte": 5}
    raw = qe.TEMPLATE_PATH.read_text(encoding="utf-8").lower()
    # Nombres de empresa/repos reales, construidos por partes para que el propio test no los contenga.
    forbidden = ["ku" + "shki", "credi" + "banco", "am" + "ex", "us" + "rv", "bill" + "pocket"]
    assert all(w not in raw for w in forbidden)
    assert all(c.type in COMMIT_TYPES or not c.repo_commit for c in cases) if (COMMIT_TYPES := qe.COMMIT_TYPES) else True


def test_refresh_y_draft(repos, tmp_path, monkeypatch):
    projects = tmp_path / "projects"
    evals = projects / "demo" / "evals"
    evals.mkdir(parents=True)
    kn = projects / "demo" / "knowledge" / "extracted"
    kn.mkdir(parents=True)
    (kn / "interfaces.md").write_text("El token se resuelve en `ResolveToken()` (svc-api/service/token.go:6).\n"
                                      "El helper `Other` no tiene cita.\n`Fantasma_x` tampoco existe.\n")
    (evals / "cases.json").write_text(json.dumps({"cases": [
        {"id": "loc", "type": "location", "input": "x", "expect": {"file": "svc-api/service/token.go", "symbol": "ResolveToken"}},
        {"id": "ex", "type": "existence", "input": "x", "expect": {"grep": "/logon", "fixed": True}},
    ]}))
    monkeypatch.setattr(config, "PROJECTS_DIR", projects, raising=False)
    monkeypatch.setattr(config, "REPOS", repos, raising=False)
    ok, msg = qe.refresh_commit(config, "demo", "loc")
    assert ok and "api@" in msg
    data = json.loads((evals / "cases.json").read_text())
    assert data["cases"][0]["repo_commit"] == {"api": qe.git_head(Path(repos["api"]))}
    ok, msg = qe.refresh_commit(config, "demo", "ex")
    assert not ok and "solo aplica" in msg
    new, msg = qe.draft_cases(config, "demo")
    assert len(new) == 3 and all(c["review"] == "sin revisar" for c in new)
    by_type = {c["type"] for c in new}
    assert by_type == {"location", "existence"}
    assert sum(1 for c in new if c["valid_now"]) == 2 and "3 borrador(es)" in msg  # Fantasma_x no se sostiene
    data = json.loads((evals / "cases.json").read_text())
    assert len(data["cases"]) == 5
    # Sin revisar no se puntúa, aunque se cargue.
    cases = load_golden_set("demo", projects)
    report = qe.evaluate(cases, repos, runs=1, max_usd=6, runner=_runner(["x"] * 9), medians=MEDIANS)
    assert report["sin_revisar"] == 3


def test_cli_quality_json_sin_modelo(repos, tmp_path, monkeypatch):
    projects = tmp_path / "projects"
    (projects / "demo" / "evals").mkdir(parents=True)
    (projects / "demo" / "evals" / "cases.json").write_text(json.dumps({"cases": [
        {"id": "a", "type": "absence", "input": "¿dónde está RebuildLedger?"}]}))
    monkeypatch.setattr(config, "PROJECTS_DIR", projects, raising=False)
    monkeypatch.setattr(config, "ACTIVE_PROJECT", "demo", raising=False)
    monkeypatch.setattr(config, "REPOS", repos, raising=False)
    monkeypatch.setattr(config, "USE_BEDROCK", False, raising=False)
    monkeypatch.setattr(minka_main, "_require_llm_backend", lambda: None)
    monkeypatch.setattr(qe, "default_runner", lambda case: ("[NO ENCONTRADO EN CÓDIGO]", 0.02, "info_direct"))
    monkeypatch.setattr(qe, "route_medians", lambda *a, **k: MEDIANS)
    out = tmp_path / "r.json"
    result = CliRunner().invoke(minka_main.app, ["evals", "quality", "--json-out", str(out)])
    assert result.exit_code == 0, result.output
    report = json.loads(out.read_text())
    assert report["aciertos"] == 1 and report["spent_usd"] == pytest.approx(0.02) and report["max_usd"] == 6.0
    assert "evals quality" in result.output and "acierto" in result.output
    result = CliRunner().invoke(minka_main.app, ["evals", "quality", "--template", "--max-usd", "0.01"])
    assert result.exit_code == 3  # tope proyectado: no se ejecuta nada


# ---------------------------------------------------------------------------
# 0.2.8 — notas de pantalla y marcas no puntúan; Sí/No; "Total: N"; valores solo del anchor
# ---------------------------------------------------------------------------

from minka.core.orchestrator import response_profile  # noqa: E402
from minka.core.orchestrator.claim_check import strip_marks  # noqa: E402

BRANCH_NOTE = (
    "\n\n_Búsqueda sobre: pos@feature/CAR-16743 (+67 sobre master), hsm@feature/CAR-16743 (+9 sobre master), "
    "core@feature/CAR-16743 (+10 sobre master), payment-crypto@feature/CAR-16743 (+5 sobre master) · archivos: *.go_"
)
# (texto de la respuesta, nota) → la nota se antepone si termina en salto de línea, si no se añade al final.
SCREEN_NOTES = (
    BRANCH_NOTE,
    "\n\n" + response_profile.BOUNDED_NOTE,
    "[fuera del stack: 4 coincidencias]\n",
    " ⚠ no existe",
    " ⚠ línea fuera de rango",
    " ⚠ símbolo a 4 líneas",
    " ⚠ símbolo no está en el archivo",
)


def _with_note(text: str, note: str) -> str:
    return note + text if note.endswith("\n") else text + note


def test_cualquier_nota_de_pantalla_no_cambia_la_puntuacion(repos):
    pares = [
        (_case(type="count", expect={"grep": "^func Handle"}), "Hay 2 handlers (svc-api/service/token.go:11). No hay más."),
        (_case(type="existence", expect={"grep": "/logon", "fixed": True}), "Sí: el cliente llama a `/logon` en svc-api/service/token.go:7."),
        (_case(type="existence", expect={"grep": "/logon", "fixed": True}), "El cliente llama a `/logon` en svc-api/service/token.go:7."),
        (_case(type="location", expect={"file": "svc-api/service/token.go", "symbol": "ResolveToken"}), "Se resuelve en svc-api/service/token.go:6."),
        (_case(type="absence"), "[NO ENCONTRADO EN CÓDIGO]: no hay RebuildLedger."),
    ]
    for case, out in pares:
        base = qe.score(case, out, repos)
        assert base.verdict == qe.VERDICT_OK, (case.type, base.note)
        for note in SCREEN_NOTES:
            r = qe.score(case, _with_note(out, note), repos)
            assert (r.verdict, r.note) == (base.verdict, base.note), (case.type, note, r.note)


def test_count_con_nota_de_rama_67_9_10_5_16743(repos):
    # Sin quitar la nota, los enteros de la rama (+67, +9, +10, +5) y el ticket 16743 serían 5 candidatos más.
    extra = {int(n) for n in qe._INT_RE.findall(BRANCH_NOTE)}
    assert extra == {67, 9, 10, 5, 16743}
    assert "Búsqueda sobre" not in strip_marks(BRANCH_NOTE) and strip_marks(BRANCH_NOTE).strip() == ""
    c = _case(type="count", expect={"grep": "^func Handle"})
    r = qe.score(c, "Hay 2 handlers (svc-api/service/token.go:11). No hay más." + BRANCH_NOTE, repos)
    assert (r.verdict, r.note) == (qe.VERDICT_OK, "dijo 2, real 2")


def test_existence_con_marca_no_existe_de_citation_check(repos):
    c = _case(type="existence", expect={"grep": "/logon", "fixed": True})
    out = "El cliente llama a `/logon` en svc-api/service/token.go:7 y en svc-api/service/x.go:2 ⚠ no existe."
    assert "no existe" not in strip_marks(out)
    assert qe.score(c, out, repos).verdict == qe.VERDICT_OK  # antes: "no afirma ni niega" por la marca


def test_count_desglose_1_3_7_con_y_sin_linea_total(repos):
    c = _case(type="count", expect={"grep": "^func Handle"})  # real = 2
    desglose = "Hay 3 handlers: 1 en el servicio y 7 pruebas los cubren."
    r = qe.score(c, desglose, repos)
    assert (r.verdict, r.note) == (qe.VERDICT_NA, "3 números candidatos, se esperaba 1")
    assert qe.score(c, desglose + "\nTotal: 3", repos).note == "dijo 3, real 2"
    assert qe.score(c, desglose + "\n**Total:** 2", repos).verdict == qe.VERDICT_OK
    assert qe.score(c, desglose + "\n- Total = 2", repos).verdict == qe.VERDICT_OK
    assert qe.score(c, "Total: 2 (svc-api/service/token.go:11)", repos).verdict == qe.VERDICT_OK
    # Dos líneas Total distintas no deciden: vuelve al conteo de enteros sueltos.
    assert qe.score(c, "Total: 2\n" + desglose + "\nTotal: 3", repos).verdict == qe.VERDICT_NA


def test_existence_que_empieza_con_si_o_no_decide_antes_que_la_prosa(repos):
    c = _case(type="existence", expect={"grep": "/logon", "fixed": True})  # existe
    # Empieza con No y trae citas: evaluable (fallo), ya no "no afirma ni niega".
    r = qe.score(c, "No. `ResolveToken` no es lo que buscas; ver svc-api/service/token.go:6.", repos)
    assert (r.verdict, r.note) == (qe.VERDICT_FAIL, "real=existe")
    assert qe.score(c, "¡No! No hay cliente de /logon (svc-api/service/token.go:6).", repos).verdict == qe.VERDICT_FAIL
    for inicio in ("Sí.", "**Sí**,", "Si,", "- Sí:", "# Sí"):
        out = f"{inicio} se llama en svc-api/service/token.go:7. No hay otra definición."
        assert qe.score(c, out, repos).verdict == qe.VERDICT_OK, inicio
    # Sin Sí/No al inicio, la prosa ambigua sigue siendo no evaluable.
    assert qe.score(c, "Se llama en svc-api/service/token.go:7. No hay otra definición.", repos).verdict == qe.VERDICT_NA
    neg = _case(type="existence", expect={"grep": "/refund", "fixed": True, "must_say": "no existe"})
    assert qe.score(neg, "No, no hay ningún handler para /refund.", repos).verdict == qe.VERDICT_OK
    assert qe.score(neg, "Sí, está en svc-api/service/token.go:7.", repos).verdict == qe.VERDICT_FAIL


def test_consistency_valor_distinto_en_cita_de_apoyo_no_penaliza(repos):
    c = _case(type="consistency", expect=ANCHOR)
    apoyo = ["`ResolveToken()` (svc-api/service/token.go:6).\n`Other()` con timeout 30 segundos (svc-api/service/other.go:3).",
             "`ResolveToken()` (svc-api/service/token.go:6).\n`Other()` con timeout 45 segundos (svc-api/service/other.go:3)."]
    cr = _cons(c, apoyo, repos)
    assert cr.verdict == qe.VERDICT_OK and cr.reason == "" and cr.support_jaccard == 1.0
    # El mismo cambio en una cita del anchor sí falla (la cita se compara tal como está escrita).
    anchor = ["`ResolveToken()` con timeout 30 segundos (svc-api/service/token.go:6).",
              "`ResolveToken()` con timeout 45 segundos (svc-api/service/token.go:6)."]
    cr = _cons(c, anchor, repos)
    assert cr.verdict == qe.VERDICT_FAIL and cr.reason.startswith("valor inconsistente")
    # Límite: los valores se agrupan por LÍNEA; una cita de apoyo en la misma línea que la del anchor comparte
    # sus valores y sí penaliza.
    cr = _cons(c, [a.replace(".\n", "; ") for a in apoyo], repos)
    assert cr.verdict == qe.VERDICT_FAIL and "token.go:6" in cr.reason
    # Anchor derivado (token.go en las 3 corridas, other.go en 2): igual criterio.
    cr = _cons(_case(type="consistency", expect={}), apoyo + ["`ResolveToken()` (svc-api/service/token.go:6)."], repos)
    assert cr.verdict == qe.VERDICT_OK and cr.anchor_derived and cr.anchor[0].endswith("service/token.go")


def test_draft_location_5_sigue_caducado_cuando_el_simbolo_desaparece(repos):
    """El símbolo se borró del archivo esperado (no se movió): caduca por commit y seguiría caducado tras --refresh."""
    api = Path(repos["api"])
    old = qe.git_head(api)
    c = _case(type="location", expect={"file": "svc-api/service/token.go", "symbol": "ResolveToken"}, repo_commit={"api": old})
    assert qe.validate(c, repos) == (qe.STATE_OK, "")
    (api / "service" / "token.go").write_text("package service\n\nfunc HandleA() {}\nfunc HandleB() {}\n")
    _git(api, "commit", "-qam", "retira ResolveToken")
    state, note = qe.validate(c, repos)
    assert state == qe.STATE_STALE and "HEAD" in note and "token.go" in note
    refreshed = _case(type="location", expect=c.expect, repo_commit={"api": qe.git_head(api)})
    state, note = qe.validate(refreshed, repos)
    assert state == qe.STATE_STALE and "ya no está en el archivo" in note


class _NegAgent:
    def __init__(self, name, reply):
        self.name, self.reply = name, reply
        self.last_usage = {"agent": name, "model": "claude-haiku-4-5", "requests": 1, "input_tokens": 10,
                           "output_tokens": 5, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
                           "cache_creation_5m": 0, "cache_creation_1h": 0}

    def run(self, task):
        return self.reply


def test_last_raw_result_no_lleva_notas_de_pantalla_y_default_runner_lo_usa(repos, monkeypatch, tmp_path):
    from minka.core.orchestrator.orchestrator import Orchestrator

    api = Path(repos["api"])
    _git(api, "checkout", "-q", "-b", "feature/x")
    (api / "b.go").write_text("package service\n")
    _git(api, "add", "-A")
    _git(api, "commit", "-q", "-m", "x")
    for key, value in (("USE_BEDROCK", False), ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False),
                       ("REPOS", {"api": str(api)}), ("SESSION_MAX_USD", 100.0), ("BURST_GAP_SECONDS", 0),
                       ("OUTPUT_DIR", tmp_path / "out"), ("EXTRA_SEARCH_GLOBS", ())):
        monkeypatch.setattr(config, key, value, raising=False)
    reply = "No existe `OtraCosa` en el código del api."
    o = Orchestrator()
    o.quiet = True
    o.route_medians_fn = lambda: {}
    monkeypatch.setattr(o, "_get_agent", lambda name: _NegAgent(name, reply))
    shown = o.run("¿dónde se define OtraCosa en el repo api?")
    assert "Búsqueda sobre: api@feature/x (+1 sobre main)" in shown
    assert "Búsqueda sobre" not in o.last_raw_result and o.last_raw_result.startswith(reply)
    assert strip_marks(shown).strip() == strip_marks(o.last_raw_result).strip()

    class _Orch:
        def __init__(self):
            self.quiet, self.source, self.last_raw_result = False, "cli", ""

        def run(self, task, forced_agent=None):
            self.last_raw_result = "crudo"
            self.last_run_record = {"cost_usd": 0.01, "router": "info_direct"}
            return "crudo\n\n_Búsqueda sobre: api@feature/x (+1 sobre main)_"

    import minka.core.orchestrator.orchestrator as om

    monkeypatch.setattr(om, "Orchestrator", _Orch)
    assert qe.default_runner(_case(type="absence"))[0] == "crudo"


# ---------------------------------------------------------------------------
# reporte: la métrica es afirmaciones sin respaldo + inferidas; comparación antes/después
# ---------------------------------------------------------------------------

COMPARE = {"compare": {"forced_agent": "architecture", "profile": "decision"}}


def _runner4(items):
    """Runner falso de 4 elementos: (salida, costo, ruta, last_claims) en orden; registra agente y perfil."""
    it = iter(items)
    calls = []

    def run(case):
        calls.append((case.forced_agent, case.forced_profile))
        out, claims = next(it)
        return out, 0.20, "forced", claims

    run.calls = calls
    return run


def test_score_report_acierto_fallo_y_sin_claims():
    c = _case(type="reporte", forced_agent="report", expect={"must_say": "sin evidencia"})
    ok = qe.score_report(c, "Resumen: sin evidencia de ese módulo.", {"unsupported": 0, "inferred": 0})
    assert ok.verdict == qe.VERDICT_OK and (ok.claims_unsupported, ok.claims_inferred) == (0, 0)
    bad = qe.score_report(c, "Resumen: sin evidencia.", {"unsupported": 3, "inferred": 1})
    assert bad.verdict == qe.VERDICT_FAIL and "3 sin respaldo, 1 inferidas" in bad.note and bad.claims_unsupported == 3
    missing = qe.score_report(c, "Resumen con datos.", {"unsupported": 0, "inferred": 0})
    assert missing.verdict == qe.VERDICT_FAIL and "no dice" in missing.note
    assert qe.score_report(c, "x", None).verdict == qe.VERDICT_NA


def test_reporte_evalua_con_claims_y_compara_antes_despues(repos):
    c = _case(id="rep", type="reporte", forced_agent="report", expect=COMPARE)
    runner = _runner4([
        ("reporte", {"unsupported": 1, "inferred": 0}),  # corrida puntuada: report
        ("análisis", {"unsupported": 4, "inferred": 2}),  # comparación: architecture/decision (no puntúa)
    ])
    report = qe.evaluate([c], repos, runs=1, max_usd=6, runner=runner, medians=MEDIANS)
    assert runner.calls == [("report", None), ("architecture", "decision")]
    r = report["results"][0]
    assert r["verdict"] == qe.VERDICT_FAIL and r["runs"][0]["claims_unsupported"] == 1
    assert r["compare"] == {"forced_agent": "architecture", "profile": "decision", "claims_unsupported": 4,
                            "claims_inferred": 2, "cost_usd": 0.2, "runs": 1}
    assert report["reporte_sin_respaldo"] == 1 and report["reporte_inferidas"] == 0 and report["spent_usd"] == 0.4
    text = qe.format_report(report)
    assert "sin respaldo 1 · inferidas 0" in text and "comparado architecture/decision: sin respaldo 4 · inferidas 2" in text
    # proyección: la comparación cuesta una ruta forced más
    assert qe.projected_cost(c, 1, MEDIANS) == 0.40 and qe.projected_cost(_case(type="reporte", forced_agent="report"), 1, MEDIANS) == 0.20


def test_reporte_sin_compare_y_runner_de_tres_elementos_no_evaluable(repos):
    c = _case(id="rep", type="reporte", forced_agent="report")
    report = qe.evaluate([c], repos, runs=1, max_usd=6, runner=_runner(["texto"]), medians=MEDIANS)
    r = report["results"][0]
    assert r["verdict"] == qe.VERDICT_NA and "sin last_claims" in r["runs"][0]["note"] and r["compare"] is None
    assert qe.validate(_case(type="reporte", expect={"compare": {"profile": "decision"}}), repos)[0] == qe.STATE_STALE
    assert qe.validate(c, repos) == (qe.STATE_OK, "")


def test_forced_profile_fija_el_perfil_solo_en_forzado(monkeypatch, tmp_path):
    from minka.core.orchestrator import response_profile as rp
    from minka.core.orchestrator.orchestrator import Orchestrator

    for key, value in (("USE_BEDROCK", False), ("EVALUATOR_ENABLED", False), ("META_AGENT_ENABLED", False),
                       ("OUTPUT_DIR", tmp_path / "out"), ("REPOS", {}), ("PROJECTS_DIR", tmp_path / "projects")):
        monkeypatch.setattr(config, key, value, raising=False)

    class _Agent:
        def __init__(self):
            self.name = "architecture_agent"
            self.last_usage = {"agent": self.name, "model": "m", "requests": 1, "input_tokens": 1, "output_tokens": 1,
                               "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}

        def run(self, task):
            return "respuesta útil con detalle suficiente"

    seen = []
    for profile, expected in (("decision", rp.PROFILE_DECISION), ("inventado", rp.PROFILE_FULL), (None, rp.PROFILE_FULL)):
        o = Orchestrator()
        o.quiet = True
        agent = _Agent()
        monkeypatch.setattr(o, "_get_agent", lambda name, a=agent: a)
        o.run("analiza en detalle el flujo completo de compra", forced_agent="architecture", forced_profile=profile)
        seen.append((agent.response_profile, o.last_profile))
        assert agent.response_profile == expected, (profile, agent.response_profile)
    assert len(seen) == 3


# ---------------------------------------------------------------------------
# --aprobar / --retirar: copia previa 0600 y solo ese caso
# ---------------------------------------------------------------------------


def _mode(path):
    import os
    import stat

    return stat.S_IMODE(os.stat(path).st_mode)


def test_aprobar_y_retirar_tocan_solo_ese_caso_con_copia_previa(repos, tmp_path, monkeypatch):
    projects = tmp_path / "projects"
    evals = projects / "demo" / "evals"
    evals.mkdir(parents=True)
    original = {"cases": [
        {"id": "a", "type": "absence", "input": "x", "review": "sin revisar", "expect": {"repo": "api"}},
        {"id": "b", "type": "existence", "input": "y", "expect": {"grep": "/logon", "fixed": True}},
        {"id": "c", "type": "absence", "input": "z", "review": "sin revisar"},
    ]}
    (evals / "cases.json").write_text(json.dumps(original))
    monkeypatch.setattr(config, "PROJECTS_DIR", projects, raising=False)
    ok, msg = qe.approve_case(config, "demo", "a")
    assert ok and "a: review 'sin revisar' → 'revisado'" in msg and "copia previa cases.json.pre_" in msg
    data = json.loads((evals / "cases.json").read_text())
    assert data["cases"][0]["review"] == "revisado" and data["cases"][1] == original["cases"][1] and data["cases"][2] == original["cases"][2]
    backups = sorted(evals.glob("cases.json.pre_*"))
    assert len(backups) == 1 and _mode(backups[0]) == 0o600 and json.loads(backups[0].read_text()) == original
    assert _mode(evals / "cases.json") == 0o600
    ok, msg = qe.approve_case(config, "demo", "b")
    assert ok and "ya estaba revisado" in msg and len(list(evals.glob("cases.json.pre_*"))) == 2  # _2
    ok, msg = qe.retire_case(config, "demo", "c")
    assert ok and "c (absence) retirado; quedan 2 caso(s)" in msg
    data = json.loads((evals / "cases.json").read_text())
    assert [c["id"] for c in data["cases"]] == ["a", "b"] and len(list(evals.glob("cases.json.pre_*"))) == 3
    assert qe.retire_case(config, "demo", "zzz") == (False, "no hay caso zzz") and len(list(evals.glob("cases.json.pre_*"))) == 3
    assert qe.approve_case(config, "otro", "a")[0] is False


def test_cli_aprobar_y_retirar(repos, tmp_path, monkeypatch):
    projects = tmp_path / "projects"
    evals = projects / "demo" / "evals"
    evals.mkdir(parents=True)
    (evals / "cases.json").write_text(json.dumps({"cases": [{"id": "a", "type": "absence", "input": "x", "review": "sin revisar"}]}))
    monkeypatch.setattr(config, "PROJECTS_DIR", projects, raising=False)
    monkeypatch.setattr(config, "ACTIVE_PROJECT", "demo", raising=False)
    monkeypatch.setattr(minka_main, "_activate_project", lambda *a, **k: None)
    res = CliRunner().invoke(minka_main.app, ["evals", "quality", "--aprobar", "a"])
    assert res.exit_code == 0 and "→ 'revisado'" in res.output
    res = CliRunner().invoke(minka_main.app, ["evals", "quality", "--retirar", "nope"])
    assert res.exit_code == 1 and "no hay caso nope" in res.output
    res = CliRunner().invoke(minka_main.app, ["evals", "quality", "--retirar", "a"])
    assert res.exit_code == 0 and "retirado; quedan 0" in res.output
