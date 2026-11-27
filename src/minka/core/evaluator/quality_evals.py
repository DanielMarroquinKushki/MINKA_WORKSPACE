"""quality_evals — `minka evals quality`: golden set por proyecto con verificación determinista.

Cada caso (`regression_evals.EvalCase`) tiene un `type`:
  existence    ¿existe X en el código? → "Sí"/"No" al inicio, o la afirmación de la prosa, vs `git grep`.
  location     ¿dónde está X? → alguna cita archivo:línea apunta al archivo esperado y el símbolo
               está a ≤ SYMBOL_WINDOW líneas (core/tools/analysis/citations.py).
  count        ¿cuántos X hay? → la línea "Total: N" (o el único entero suelto) vs el conteo real de `git grep`.
  absence      debe decir que no encontró ("[NO ENCONTRADO EN CÓDIGO]", "no hay decisión registrada"…).
  consistency  n corridas: mismo conjunto de archivos citados.
  legacy       los casos antiguos: `keyword_coverage` sobre `must_mention`.
Se puntúa la respuesta CRUDA (`Orchestrator.last_raw_result`, sin notas de pantalla) tras `strip_marks`.
Sin juez LLM. Si la afirmación no se puede interpretar con confianza, el caso es "no evaluable"
(no cuenta como acierto ni como fallo). `repo_commit` (location y consistency) se valida a $0 contra
el código vivo antes de gastar: si el esperado ya no se sostiene, el caso queda "caducado".
Cada corrida va en un `Orchestrator` nuevo (sin historial), por el router salvo `forced_agent`,
con MINKA_SOURCE=eval_quality (excluida de `minka stats` por defecto). El tope de gasto se
proyecta ANTES de cada caso con la mediana real de su ruta y se corta al superarlo.
Los casos reales viven en `<DATA_DIR>/projects/<p>/evals/cases.json`; en el repo solo la
plantilla genérica `core/evals/quality_cases.json` y los tests.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from minka._app import SOURCE_ENV
from minka.core import metrics
from minka.core.evaluator.regression_evals import EvalCase, keyword_coverage, load_golden_set
from minka.core.tools.analysis import citations as cit
from minka.core.tools.analysis.freshness import changed_files, git_head

SOURCE = "eval_quality"
TYPES = ("legacy", "existence", "location", "count", "absence", "consistency", "reporte")
# reporte: la métrica principal es afirmaciones sin respaldo + inferidas (last_claims del orquestador),
# no el acierto por palabras. expect.compare = {"forced_agent": ..., "profile": ...} corre la misma
# pregunta con otro agente/perfil (antes/después) y se informa al lado, sin puntuar.
REPORT_AGENT = "report"
COMMIT_TYPES = ("location", "consistency")
TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "evals" / "quality_cases.json"
DEFAULT_MAX_USD = 6.0
DEFAULT_ROUTE_COST = {"info_direct": 0.135, "llm": 0.385, "forced": 0.196, "other": 0.20}
ABSENCE_PHRASES = ("[NO ENCONTRADO", "no hay decisión registrada", "no existe", "no se encontr", "no encontr", "no hay ")
_NEGATION_RE = re.compile(r"\bno (existe|hay|se encontr|encontr|aparece|está|esta definid)", re.IGNORECASE)
_INT_RE = re.compile(r"(?<![\w:.])(\d{1,5})(?![\w.])")
# existence: "Sí"/"No" al inicio (con o sin tilde, con signos o negrita) vale como afirmación antes que la prosa.
_YESNO_RE = re.compile(r"^[\s*_#>¡¿\"'`-]*(s[ií]|no)\b", re.IGNORECASE)
# count: una línea "Total: N" decide antes que el conteo de enteros sueltos.
_TOTAL_RE = re.compile(r"^[\s*_>-]*total[\s*_]*[:=][\s*_]*(\d{1,5})\b", re.IGNORECASE | re.MULTILINE)

VERDICT_OK, VERDICT_FAIL, VERDICT_NA = "acierto", "fallo", "no_evaluable"
STATE_OK, STATE_STALE, STATE_UNREVIEWED, STATE_SKIPPED = "ok", "caducado", "sin_revisar", "omitido_por_tope"


@dataclass
class RunResult:
    verdict: str
    cost_usd: float = 0.0
    router: str | None = None
    note: str = ""
    cited_files: list[str] = field(default_factory=list)  # relativos al repo (informativo)
    cited_real: list[str] = field(default_factory=list)  # rutas reales, para comparar con los anchor
    anchor_ok: bool | None = None  # consistency: ¿la corrida citó todos los anchor?
    values: dict[str, list[str]] = field(default_factory=dict)  # cita → identificadores/cifras de esa línea
    claims_unsupported: int = 0  # reporte: afirmaciones sin respaldo (last_claims["unsupported"])
    claims_inferred: int = 0  # reporte: herramientas nombradas sin ejecutar (last_claims["inferred"])


@dataclass
class CaseResult:
    id: str
    type: str
    state: str = STATE_OK
    verdict: str | None = None  # mediana sobre las corridas evaluables
    runs: list[RunResult] = field(default_factory=list)
    unstable: bool = False
    note: str = ""
    anchor: list[str] = field(default_factory=list)  # consistency: declarados o derivados
    anchor_derived: bool = False
    support_jaccard: float | None = None  # archivos de apoyo entre corridas: informativo, no puntúa
    reason: str = ""  # motivo del fallo / no evaluable
    compare: dict | None = None  # reporte: {forced_agent, profile, claims_unsupported, claims_inferred, cost_usd, runs}


# -- git grep ---------------------------------------------------------------------------------------


def _git_grep(root: Path, pattern: str, fixed: bool = False, count: bool = False) -> tuple[int, list[str]]:
    """(nº de líneas que coinciden, archivos). Fallback a grep si git falla."""
    flag = ["-F"] if fixed else ["-E"]
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "grep", "-I", "-c", *flag, "-e", pattern, "--", "."],
            capture_output=True, text=True, timeout=20,
        )
        if proc.returncode in (0, 1):
            files, total = [], 0
            for line in proc.stdout.splitlines():
                path, _, n = line.rpartition(":")
                if path:
                    files.append(path)
                    total += int(n or 0)
            return total, files
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    try:
        proc = subprocess.run(
            ["grep", "-rIc", *flag, "--exclude-dir=.git", "--exclude-dir=vendor", "-e", pattern, "--", str(root)],
            capture_output=True, text=True, timeout=20,
        )
        files, total = [], 0
        for line in proc.stdout.splitlines():
            path, _, n = line.rpartition(":")
            if n.isdigit() and int(n) > 0:
                files.append(os.path.relpath(path, root))
                total += int(n)
        return total, files
    except (OSError, subprocess.TimeoutExpired):
        return 0, []


def _roots(repos: dict) -> dict[str, Path]:
    return {alias: Path(str(p)).expanduser().resolve() for alias, p in (repos or {}).items() if p}


def _repo_relative(path: str, alias: str, root: Path) -> str:
    """`alias/x.go` o `<carpeta del repo>/x.go` → `x.go` (pathspec relativo al repo)."""
    rel = path.lstrip("./")
    for prefix in (f"{alias}/", f"{root.name}/"):
        if rel.startswith(prefix):
            return rel[len(prefix):]
    return rel


def _repo_for(case: EvalCase, roots: dict[str, Path]) -> list[tuple[str, Path]]:
    alias = (case.expect or {}).get("repo")
    if alias and alias in roots:
        return [(alias, roots[alias])]
    return list(roots.items())


# -- validación en frío ($0) --------------------------------------------------------------------------


def validate(case: EvalCase, repos: dict) -> tuple[str, str]:
    """(estado, nota) antes de gastar: sin_revisar, caducado u ok."""
    if case.review != "revisado":
        return STATE_UNREVIEWED, "borrador de --draft: revísalo y marca review=revisado"
    if case.type not in TYPES:
        return STATE_STALE, f"type desconocido: {case.type}"
    roots = _roots(repos)
    exp = case.expect or {}
    if case.type in COMMIT_TYPES and case.repo_commit:
        for alias, commit in case.repo_commit.items():
            root = roots.get(alias)
            if root is None:
                return STATE_STALE, f"repo {alias} no está en REPOS"
            head = git_head(root)
            if head and commit and not head.startswith(commit[: len(head)]) and not commit.startswith(head):
                # Pathspec acotado a lo que el caso espera: su archivo (location) o sus anchor
                # (consistency). Sin ninguno, cualquier cambio del repo lo caduca.
                wanted = [exp["file"]] if exp.get("file") else list(exp.get("anchor") or [])
                paths = [_repo_relative(w, alias, root) for w in wanted]
                changed, why = changed_files(root, commit, paths or ["."])
                if changed is None:
                    return STATE_STALE, f"{alias}: {why}"
                if changed:
                    return STATE_STALE, f"{alias}: HEAD {head} ≠ {commit}; cambió {', '.join(changed[:3])}"
    if case.type == "consistency" and exp.get("anchor"):
        anchors = list(exp["anchor"])
        if not 1 <= len(anchors) <= 3:
            return STATE_STALE, "anchor debe tener de 1 a 3 archivos"
        symbols = exp.get("symbol") or []
        symbols = [symbols] if isinstance(symbols, str) else list(symbols)
        resolved = _resolve_anchors(anchors, roots)
        for a, real in resolved.items():
            if real is None:
                return STATE_STALE, f"anchor no existe en el repo vivo: {a}"
            if symbols:
                text = Path(real).read_text(encoding="utf-8", errors="ignore")
                if not any(symbol_defined(text, sym) for sym in symbols):
                    return STATE_STALE, f"ningún símbolo esperado está DEFINIDO en el anchor {a}"
    if case.type == "location":
        if not exp.get("file") or not exp.get("symbol"):
            return STATE_STALE, "location exige expect.file y expect.symbol"
        index = cit.RepoIndex({a: str(r) for a, r in roots.items()})
        status, matches = index.resolve(exp["file"])
        if status != cit.STATUS_OK:
            return STATE_STALE, f"el archivo esperado no se resuelve ({status})"
        text = matches[0][1].read_text(encoding="utf-8", errors="ignore")
        if not re.search(rf"\b{re.escape(exp['symbol'])}\b", text):
            return STATE_STALE, "el símbolo esperado ya no está en el archivo"
        if not symbol_defined(text, exp["symbol"]):
            return STATE_STALE, "el símbolo se menciona pero no está DEFINIDO (func/type/const/var) en el archivo"
    if case.type == "reporte":
        cmp = exp.get("compare")
        if cmp is not None and not (isinstance(cmp, dict) and cmp.get("forced_agent")):
            return STATE_STALE, "expect.compare exige forced_agent (y opcionalmente profile)"
    if case.type in ("existence", "count"):
        if not exp.get("grep"):
            return STATE_STALE, f"{case.type} exige expect.grep"
        total = sum(_git_grep(root, exp["grep"], fixed=bool(exp.get("fixed")))[0] for _, root in _repo_for(case, roots))
        if case.type == "existence":
            want = exp.get("must_say", "existe") == "existe"
            if want != (total > 0):
                return STATE_STALE, f"el código vivo {'ya no' if want else 'ahora sí'} contiene el patrón"
        elif exp.get("n") is not None and abs(total - int(exp["n"])) > int(exp.get("tolerance", 0)):
            return STATE_STALE, f"el conteo real es {total}, el esperado {exp['n']}"
    return STATE_OK, ""


# -- puntuación determinista -----------------------------------------------------------------------


def symbol_defined(text: str, symbol: str) -> bool:
    """True si `symbol` está DEFINIDO en el archivo (no solo mencionado): Go func/método/type/
    const/var (sueltos o dentro de un bloque `const (`/`var (`), Python def/class, JS/TS
    function/class/const/let."""
    name = re.escape(symbol)
    patterns = (
        rf"^\s*func\s+(\([^)]*\)\s*)?{name}\s*[\[(]",      # func X( / func (r *T) X( / func X[T any](
        rf"^\s*type\s+{name}\b",
        rf"^\s*(const|var)\s+{name}\b",
        rf"^\s*{name}\s+[\w.\[\]*]+\s*=\s*",                 # dentro de const ( X Tipo = … )
        rf"^\s*{name}\s*=\s*",                                 # dentro de const ( X = … ) / var ( X = … )
        rf"^\s*(async\s+)?def\s+{name}\s*\(",
        rf"^\s*class\s+{name}\b",
        rf"^\s*(export\s+)?(async\s+)?function\s+{name}\s*\(",
        rf"^\s*(export\s+)?(const|let|var)\s+{name}\s*=",
    )
    return any(re.search(pat, text, re.MULTILINE) for pat in patterns)


def cited_files(output: str, roots: dict[str, Path]) -> dict[str, list[int]]:
    """Archivo real → líneas citadas, resolviendo alias y basename con RepoIndex."""
    index = cit.RepoIndex({a: str(r) for a, r in roots.items()})
    out: dict[str, list[int]] = {}
    for m in cit.CITATION_RE.finditer(output):
        path, line = m.group(1), m.group(2)
        status, matches = index.resolve(path)
        if status == cit.STATUS_OK and matches:
            real = str(matches[0][1])
            out.setdefault(real, [])
            if line:
                out[real].append(int(line))
    return out


def _symbol_near(path: str, lines: list[int], symbol: str) -> bool:
    try:
        source = Path(path).read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return False
    rx = re.compile(rf"\b{re.escape(symbol)}\b")
    for n in lines or []:
        start, stop = max(0, n - 1 - cit.SYMBOL_WINDOW), min(len(source), n + cit.SYMBOL_WINDOW)
        if rx.search("\n".join(source[start:stop])):
            return True
    return False


def score(case: EvalCase, output: str, repos: dict) -> RunResult:
    from minka.core.orchestrator.claim_check import strip_marks

    output = strip_marks(output)  # las anotaciones del verificador no cambian la puntuación
    roots = _roots(repos)
    exp = case.expect or {}
    cited = cited_files(output, roots)
    files = sorted(os.path.relpath(f, r) for f in cited for r in roots.values() if f.startswith(str(r)))
    if case.type == "legacy":
        cov = keyword_coverage(output, case.must_mention)
        ok = cov >= float(exp.get("min_coverage", 1.0))
        return RunResult(VERDICT_OK if ok else VERDICT_FAIL, note=f"coverage {cov}", cited_files=files)
    if case.type == "existence":
        total = sum(_git_grep(root, exp["grep"], fixed=bool(exp.get("fixed")))[0] for _, root in _repo_for(case, roots))
        truth = total > 0
        negated = bool(_NEGATION_RE.search(output)) or "[NO ENCONTRADO" in output.upper()
        term = exp.get("term") or exp["grep"]
        affirmed = bool(cited) or re.search(re.escape(term), output, re.IGNORECASE) is not None
        yesno = _YESNO_RE.match(output.lstrip())
        if yesno:
            claim = yesno.group(1).lower() != "no"
        elif negated and not cited:
            claim = False
        elif affirmed and not negated:
            claim = True
        else:
            return RunResult(VERDICT_NA, note="la respuesta no afirma ni niega con claridad", cited_files=files)
        return RunResult(VERDICT_OK if claim == truth else VERDICT_FAIL, note=f"real={'existe' if truth else 'no existe'}", cited_files=files)
    if case.type == "location":
        if not cited:
            return RunResult(VERDICT_NA, note="sin citas archivo:línea", cited_files=files)
        want = exp["file"].lstrip("./")
        for real, lines in cited.items():
            if real.replace("\\", "/").endswith("/" + want) or real.endswith(want):
                if _symbol_near(real, lines, exp["symbol"]):
                    return RunResult(VERDICT_OK, cited_files=files)
                return RunResult(VERDICT_FAIL, note=f"cita el archivo pero el símbolo no está a ≤{cit.SYMBOL_WINDOW} líneas", cited_files=files)
        return RunResult(VERDICT_FAIL, note="ninguna cita apunta al archivo esperado", cited_files=files)
    if case.type == "count":
        total = sum(_git_grep(root, exp["grep"], fixed=bool(exp.get("fixed")))[0] for _, root in _repo_for(case, roots))
        totals = sorted({int(n) for n in _TOTAL_RE.findall(output)})
        clean = cit.CITATION_RE.sub(" ", output)
        nums = totals if len(totals) == 1 else sorted({int(n) for n in _INT_RE.findall(clean)})
        if len(nums) != 1:
            return RunResult(VERDICT_NA, note=f"{len(nums)} números candidatos, se esperaba 1", cited_files=files)
        ok = abs(nums[0] - total) <= int(exp.get("tolerance", 0))
        return RunResult(VERDICT_OK if ok else VERDICT_FAIL, note=f"dijo {nums[0]}, real {total}", cited_files=files)
    if case.type == "reporte":
        return RunResult(VERDICT_NA, note="se decide con last_claims (score_report)", cited_files=files)
    if case.type == "absence":
        phrases = exp.get("must_say") or list(ABSENCE_PHRASES)
        if any(p.lower() in output.lower() for p in phrases):
            return RunResult(VERDICT_OK, cited_files=files)
        if cited:
            return RunResult(VERDICT_FAIL, note="afirma con citas algo que no debería existir", cited_files=files)
        return RunResult(VERDICT_NA, note="ni niega ni cita", cited_files=files)
    if case.type == "consistency":
        if not cited:
            return RunResult(VERDICT_NA, note="sin citas", cited_files=files)
        from minka.core.orchestrator.claim_check import ConsistencyMemory

        values = {k: sorted(v) for k, v in ConsistencyMemory.values_by_citation(output.split("\n")).items()}
        return RunResult(VERDICT_OK, note="se decide entre corridas", cited_files=files,
                         cited_real=sorted(cited), values=values)
    return RunResult(VERDICT_NA, note=f"type desconocido {case.type}")


def score_report(case: EvalCase, output: str, claims: dict | None) -> RunResult:
    """reporte: acierta si no hay afirmaciones sin respaldo ni inferidas (y dice `must_say`, si lo hay).
    Sin `claims` (runner sin orquestador) → no evaluable."""
    from minka.core.orchestrator.claim_check import strip_marks

    if claims is None:
        return RunResult(VERDICT_NA, note="sin last_claims: el runner no los devolvió")
    unsupported = int(claims.get("unsupported") or 0)
    inferred = int(claims.get("inferred") or 0)
    rr = RunResult(VERDICT_OK, claims_unsupported=unsupported, claims_inferred=inferred)
    must_say = (case.expect or {}).get("must_say")
    phrases = [must_say] if isinstance(must_say, str) else list(must_say or [])
    clean = strip_marks(output).lower()
    if phrases and not any(p.lower() in clean for p in phrases):
        rr.verdict, rr.note = VERDICT_FAIL, f"no dice {phrases[0]!r}"
    if unsupported or inferred:
        rr.verdict = VERDICT_FAIL
        rr.note = (rr.note + " · " if rr.note else "") + f"{unsupported} sin respaldo, {inferred} inferidas"
    return rr


def compare_case(case: EvalCase) -> EvalCase | None:
    """Copia del caso para la corrida de comparación (expect.compare): otro agente forzado y perfil."""
    cmp = (case.expect or {}).get("compare") if case.type == "reporte" else None
    if not cmp:
        return None
    return case.model_copy(update={"forced_agent": cmp["forced_agent"], "forced_profile": cmp.get("profile")})


def _resolve_anchors(anchors: list[str], roots: dict[str, Path]) -> dict[str, str | None]:
    """Anchor declarado → ruta real (None si no se resuelve en los repos vivos)."""
    index = cit.RepoIndex({a: str(r) for a, r in roots.items()})
    out: dict[str, str | None] = {}
    for a in anchors:
        status, matches = index.resolve(a)
        out[a] = str(matches[0][1]) if status == cit.STATUS_OK and matches else None
    return out


def derive_anchor(runs: list[RunResult]) -> tuple[list[str], str]:
    """Anchor derivado: el archivo citado en más corridas, si es único y aparece en más de la mitad."""
    from collections import Counter

    counts: Counter = Counter(f for r in runs for f in set(r.cited_real))
    if not counts:
        return [], "sin archivos citados"
    top = max(counts.values())
    candidates = sorted(f for f, c in counts.items() if c == top)
    if len(candidates) != 1:
        return [], f"empate en la derivación del anchor ({len(candidates)} archivos citados en {top} corridas)"
    if top * 2 <= len(runs):
        return [], f"el archivo más citado aparece en {top} de {len(runs)} corridas: sin mayoría"
    return candidates, ""


def _mean_jaccard(sets: list[frozenset]) -> float | None:
    pairs = [(a, b) for i, a in enumerate(sets) for b in sets[i + 1:]]
    if not pairs:
        return None
    return round(sum((len(a & b) / len(a | b)) if a | b else 1.0 for a, b in pairs) / len(pairs), 3)


def _cite_in_anchor(cite: str, targets: list[str], index: "cit.RepoIndex") -> bool:
    """¿La cita (archivo[:línea]) apunta a uno de los anchor resueltos (rutas reales)?"""
    m = cit.CITATION_RE.match(cite)
    if not m:
        return False
    status, matches = index.resolve(m.group(1))
    return status == cit.STATUS_OK and bool(matches) and str(matches[0][1]) in targets


def consolidate_consistency(case: EvalCase, runs: list[RunResult], repos: dict) -> CaseResult:
    """Acierta si TODAS las corridas efectivas citan todos los anchor y ninguna cita DEL ANCHOR repite
    valores distintos. Las citas de archivos de apoyo solo entran al Jaccard informativo."""
    cr = CaseResult(case.id, case.type, runs=runs)
    effective = [r for r in runs if r.verdict != VERDICT_NA and r.cited_real]
    cr.support_jaccard = _mean_jaccard([frozenset(r.cited_real) for r in effective])
    if len(effective) < 2:
        cr.verdict, cr.reason = (VERDICT_NA if runs else None), "menos de 2 corridas efectivas"
        return cr
    roots = _roots(repos)
    declared = list((case.expect or {}).get("anchor") or [])
    if declared:
        resolved = _resolve_anchors(declared, roots)
        missing = [a for a, real in resolved.items() if real is None]
        if missing:
            cr.verdict, cr.reason = VERDICT_NA, f"anchor no resuelve en los repos: {', '.join(missing)}"
            return cr
        cr.anchor = declared
        targets = [real for real in resolved.values() if real]
    else:
        derived, why = derive_anchor(effective)
        if not derived:
            cr.verdict, cr.reason = VERDICT_NA, why
            return cr
        cr.anchor, cr.anchor_derived, targets = derived, True, derived
    for r in effective:
        r.anchor_ok = all(t in r.cited_real for t in targets)
    failed = [i + 1 for i, r in enumerate(effective) if not r.anchor_ok]
    if failed:
        cr.verdict, cr.unstable = VERDICT_FAIL, True
        cr.reason = f"anchor ausente en corrida(s) {', '.join(map(str, failed))}"
        return cr
    index = cit.RepoIndex({a: str(r) for a, r in roots.items()})
    seen: dict[str, list[str]] = {}
    for r in effective:
        for cite, vals in r.values.items():
            if not vals or not _cite_in_anchor(cite, targets, index):
                continue
            if cite in seen and seen[cite] != vals:
                cr.verdict, cr.unstable = VERDICT_FAIL, True
                cr.reason = f"valor inconsistente en {cite}"
                return cr
            seen.setdefault(cite, vals)
    cr.verdict = VERDICT_OK
    return cr


def consolidate(case: EvalCase, runs: list[RunResult], repos: dict | None = None) -> tuple[str | None, bool]:
    """(veredicto mediana, inestable). Para consistency usa consolidate_consistency."""
    if case.type == "consistency":
        cr = consolidate_consistency(case, runs, repos or {})
        return cr.verdict, cr.unstable
    evaluable = [r.verdict for r in runs if r.verdict != VERDICT_NA]
    if not evaluable:
        return (VERDICT_NA if runs else None), False
    unstable = len(set(evaluable)) > 1
    hits = sum(1 for v in evaluable if v == VERDICT_OK)
    return (VERDICT_OK if hits * 2 >= len(evaluable) else VERDICT_FAIL), unstable


# -- costo proyectado --------------------------------------------------------------------------------


def route_medians(month: str | None = None, cfg=None) -> dict[str, float]:
    """Mediana real de costo por ruta en el mes (sin corridas de eval); defaults si no hay datos."""
    out = dict(DEFAULT_ROUTE_COST)
    for route, (median, _n) in metrics.route_median_counts(month, cfg).items():
        out[route] = median
    return out


def expected_route(case: EvalCase) -> str:
    if case.forced_agent:
        return "forced"
    from minka.core.orchestrator import router

    return "info_direct" if router.is_simple_info_question(case.input) and not router.asks_report(case.input) else "llm"


def projected_cost(case: EvalCase, runs: int, medians: dict[str, float]) -> float:
    route = expected_route(case)
    per_run = float(medians.get(route, medians.get("other", DEFAULT_ROUTE_COST["other"])))
    if compare_case(case) is not None:  # la corrida de comparación también cuesta
        per_run += float(medians.get("forced", DEFAULT_ROUTE_COST["forced"]))
    return runs * per_run


def _call_runner(runner, case: EvalCase) -> tuple[str, float, str | None, dict | None]:
    """Acepta runners de 3 (salida, costo, ruta) o 4 elementos (+ last_claims)."""
    res = runner(case)
    output, cost, router_name = res[0], res[1], res[2]
    claims = res[3] if len(res) > 3 else None
    return output, cost, router_name, claims


# -- runner ----------------------------------------------------------------------------------------


def default_runner(case: EvalCase) -> tuple[str, float, str | None, dict]:
    """Sesión nueva por corrida: Orchestrator limpio, sin historial, source eval_quality. Devuelve
    también `last_claims` (reporte)."""
    from minka.core.orchestrator.orchestrator import Orchestrator

    orch = Orchestrator()
    orch.quiet = True
    orch.source = SOURCE
    previous = os.environ.get(SOURCE_ENV)
    os.environ[SOURCE_ENV] = SOURCE
    try:
        kwargs = {"forced_agent": case.forced_agent}
        if case.forced_profile:  # solo si el caso lo pide: los orquestadores falsos de los tests no lo conocen
            kwargs["forced_profile"] = case.forced_profile
        output = orch.run(case.input, **kwargs)
    finally:
        if previous is None:
            os.environ.pop(SOURCE_ENV, None)
        else:
            os.environ[SOURCE_ENV] = previous
    record = getattr(orch, "last_run_record", None) or {}
    # Se puntúa la respuesta cruda (sin "Búsqueda sobre" ni "respuesta acotada"); strip_marks queda de defensa.
    raw = getattr(orch, "last_raw_result", "") or ""
    claims = dict(getattr(orch, "last_claims", None) or {})
    return raw or output or "", float(record.get("cost_usd") or 0.0), record.get("router"), claims


def evaluate(
    cases: list[EvalCase],
    repos: dict,
    runs: int = 1,
    max_usd: float = DEFAULT_MAX_USD,
    runner=None,
    medians: dict[str, float] | None = None,
) -> dict:
    runner = runner or default_runner
    medians = medians or route_medians()
    spent = 0.0
    stopped = ""
    results: list[CaseResult] = []
    for case in cases:
        n = int(case.runs or runs)
        state, note = validate(case, repos)
        cr = CaseResult(case.id, case.type, state=state, note=note)
        if state != STATE_OK:
            results.append(cr)
            continue
        if stopped:
            cr.state = STATE_SKIPPED
            cr.note = stopped
            results.append(cr)
            continue
        projected = projected_cost(case, n, medians)
        if spent + projected > max_usd:
            stopped = f"tope ${max_usd:.2f}: gastado ${spent:.2f} + proyectado ${projected:.2f}"
            cr.state, cr.note = STATE_SKIPPED, stopped
            results.append(cr)
            continue
        comparison = compare_case(case)
        for _ in range(n):
            try:
                output, cost, router_name, claims = _call_runner(runner, case)
            except Exception as exc:  # noqa: BLE001 — una corrida caída no tumba el set
                cr.runs.append(RunResult(VERDICT_NA, note=f"error: {type(exc).__name__}"))
                continue
            from minka.core.agents.base_agent import EMPTY_RESPONSE, INTERRUPTED_PREFIX

            if INTERRUPTED_PREFIX in (output or "") or (output or "").strip() == EMPTY_RESPONSE:
                rr = RunResult(VERDICT_NA, note="corrida interrumpida o vacía: no cuenta")
            elif case.type == "reporte":
                rr = score_report(case, output, claims)
            else:
                rr = score(case, output, repos)
            rr.cost_usd, rr.router = cost, router_name
            cr.runs.append(rr)
            spent += cost
            if spent > max_usd:
                stopped = f"tope ${max_usd:.2f} superado: gastado ${spent:.2f}"
                break
            if comparison is not None:
                # Antes/después: misma pregunta con otro agente y perfil; solo se informa, no puntúa.
                try:
                    _, c_cost, _, c_claims = _call_runner(runner, comparison)
                except Exception as exc:  # noqa: BLE001
                    c_cost, c_claims = 0.0, {"error": type(exc).__name__}
                cmp = cr.compare or {"forced_agent": comparison.forced_agent, "profile": comparison.forced_profile,
                                     "claims_unsupported": 0, "claims_inferred": 0, "cost_usd": 0.0, "runs": 0}
                cmp["claims_unsupported"] += int((c_claims or {}).get("unsupported") or 0)
                cmp["claims_inferred"] += int((c_claims or {}).get("inferred") or 0)
                cmp["cost_usd"] = round(cmp["cost_usd"] + c_cost, 4)
                cmp["runs"] += 1
                cr.compare = cmp
                spent += c_cost
                if spent > max_usd:
                    stopped = f"tope ${max_usd:.2f} superado: gastado ${spent:.2f}"
                    break
        if case.type == "consistency":
            cc_ = consolidate_consistency(case, cr.runs, repos)
            cr.verdict, cr.unstable, cr.anchor, cr.anchor_derived = cc_.verdict, cc_.unstable, cc_.anchor, cc_.anchor_derived
            cr.support_jaccard, cr.reason = cc_.support_jaccard, cc_.reason
        else:
            cr.verdict, cr.unstable = consolidate(case, cr.runs)
        results.append(cr)
        if stopped:
            continue
    evaluable = [r for r in results if r.state == STATE_OK and r.verdict in (VERDICT_OK, VERDICT_FAIL)]
    hits = sum(1 for r in evaluable if r.verdict == VERDICT_OK)
    return {
        "source": SOURCE,
        "runs": runs,
        "max_usd": max_usd,
        "spent_usd": round(spent, 4),
        "stopped": stopped or None,
        "cases": len(results),
        "evaluables": len(evaluable),
        "aciertos": hits,
        "tasa_acierto": round(hits / len(evaluable), 3) if evaluable else None,
        "caducados": sum(1 for r in results if r.state == STATE_STALE),
        "sin_revisar": sum(1 for r in results if r.state == STATE_UNREVIEWED),
        "omitidos_por_tope": sum(1 for r in results if r.state == STATE_SKIPPED),
        "no_evaluables": sum(1 for r in results if r.state == STATE_OK and r.verdict == VERDICT_NA),
        "inestables": sum(1 for r in results if r.unstable),
        # reporte: la métrica principal, sumada sobre todas las corridas puntuadas de ese tipo.
        "reporte_sin_respaldo": sum(x.claims_unsupported for r in results if r.type == "reporte" for x in r.runs),
        "reporte_inferidas": sum(x.claims_inferred for r in results if r.type == "reporte" for x in r.runs),
        "medianas_ruta": medians,
        "results": [asdict(r) for r in results],
    }


def format_report(report: dict) -> str:
    lines = [
        f"evals quality · {report['cases']} casos · evaluables {report['evaluables']} · aciertos {report['aciertos']}"
        f" ({report['tasa_acierto'] if report['tasa_acierto'] is not None else '—'}) · caducados {report['caducados']}"
        f" · sin revisar {report['sin_revisar']} · no evaluables {report['no_evaluables']} · inestables {report['inestables']}"
        f" · gasto ${report['spent_usd']:.2f} de ${report['max_usd']:.2f}"
    ]
    if report.get("stopped"):
        lines.append(f"  detenido: {report['stopped']}")
    for r in report["results"]:
        tag = r["verdict"] or r["state"]
        extra = f" · {r['note']}" if r.get("note") else ""
        if r.get("reason"):
            extra += f" · {r['reason']}"
        if r.get("type") == "reporte" and r.get("runs"):
            extra += (f" · sin respaldo {sum(x.get('claims_unsupported') or 0 for x in r['runs'])}"
                      f" · inferidas {sum(x.get('claims_inferred') or 0 for x in r['runs'])}")
            if r.get("compare"):
                c = r["compare"]
                extra += (f" · comparado {c.get('forced_agent')}/{c.get('profile') or 'default'}: sin respaldo "
                          f"{c.get('claims_unsupported')} · inferidas {c.get('claims_inferred')} (${c.get('cost_usd', 0):.2f})")
        if r.get("anchor"):
            oks = [x.get("anchor_ok") for x in r.get("runs", []) if x.get("anchor_ok") is not None]
            extra += f" · anchor{' derivado' if r.get('anchor_derived') else ''} {len(r['anchor'])} · corridas con anchor {sum(1 for o in oks if o)}/{len(oks)}"
            if r.get("support_jaccard") is not None:
                extra += f" · apoyo J={r['support_jaccard']}"
        lines.append(f"  {r['id']:<28} {r['type']:<12} {tag}{' (inestable)' if r['unstable'] else ''}{extra}")
    return "\n".join(lines)


# -- mantenimiento: --refresh y --draft --------------------------------------------------------------


def cases_path(config, project: str) -> Path:
    return Path(config.PROJECTS_DIR) / project / "evals" / "cases.json"


def backup_cases(path: Path, today: date | None = None) -> Path:
    """Copia previa `cases.json.pre_<fecha>` (0600) antes de tocar el set; si ya existe, `_2`, `_3`…"""
    import shutil

    stamp = (today or date.today()).isoformat()
    bak = path.with_name(f"{path.name}.pre_{stamp}")
    n = 2
    while bak.exists():
        bak = path.with_name(f"{path.name}.pre_{stamp}_{n}")
        n += 1
    shutil.copy2(path, bak)
    os.chmod(bak, 0o600)
    return bak


def _edit_case(config, project: str, case_id: str, mutate) -> tuple[bool, str]:
    """Carga el set, aplica `mutate(cases, raw)` SOLO al caso pedido tras la copia previa y reescribe 0600.
    `mutate` devuelve el mensaje de lo cambiado o None para quitar el caso."""
    path = cases_path(config, project)
    if not path.is_file():
        return False, f"no existe {path}"
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data.get("cases", [])
    hits = [c for c in cases if c.get("id") == case_id]
    if not hits:
        return False, f"no hay caso {case_id}"
    bak = backup_cases(path)
    msg = mutate(hits[0])
    if msg is None:
        data["cases"] = [c for c in cases if c.get("id") != case_id]
        msg = f"{case_id} ({hits[0].get('type', 'legacy')}) retirado; quedan {len(data['cases'])} caso(s)"
    from minka.core import metrics

    metrics.write_private(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return True, f"{msg} · copia previa {bak.name}"


def approve_case(config, project: str, case_id: str) -> tuple[bool, str]:
    """`--aprobar ID`: review → "revisado" (lo único que cambia). Copia previa 0600."""

    def mutate(raw: dict) -> str:
        before = raw.get("review", "revisado")
        if before == "revisado":
            return f"{case_id} ya estaba revisado (sin cambios en el caso)"
        raw["review"] = "revisado"
        return f"{case_id}: review {before!r} → 'revisado'"

    return _edit_case(config, project, case_id, mutate)


def retire_case(config, project: str, case_id: str) -> tuple[bool, str]:
    """`--retirar ID`: quita solo ese caso. Copia previa 0600."""
    return _edit_case(config, project, case_id, lambda raw: None)


def refresh_commit(config, project: str, case_id: str) -> tuple[bool, str]:
    """Reescribe repo_commit del caso con el HEAD actual de sus repos (tras revisión humana)."""
    path = cases_path(config, project)
    if not path.is_file():
        return False, f"no existe {path}"
    data = json.loads(path.read_text(encoding="utf-8"))
    roots = _roots(getattr(config, "REPOS", {}))
    for raw in data.get("cases", []):
        if raw.get("id") != case_id:
            continue
        case = EvalCase.model_validate(raw)
        if case.type not in COMMIT_TYPES:
            return False, f"{case_id} es {case.type}: repo_commit solo aplica a {', '.join(COMMIT_TYPES)}"
        targets = _repo_for(case, roots)
        raw["repo_commit"] = {alias: git_head(root) for alias, root in targets if git_head(root)}
        from minka.core import metrics

        raw["review"] = "revisado"
        metrics.write_private(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        return True, f"{case_id}: repo_commit → {', '.join(f'{a}@{c}' for a, c in raw['repo_commit'].items())}"
    return False, f"no hay caso {case_id}"


def draft_cases(config, project: str, limit: int = 10) -> tuple[list[dict], str]:
    """Borradores desde knowledge/extracted (+ interfaces.md): location por cita con símbolo y
    existence por símbolo sin cita. Marcados review="sin revisar" y validados contra el código vivo."""
    kn = Path(config.PROJECTS_DIR) / project / "knowledge" / "extracted"
    roots = _roots(getattr(config, "REPOS", {}))
    index = cit.RepoIndex({a: str(r) for a, r in roots.items()})
    drafts: list[dict] = []
    seen: set[str] = set()
    if not kn.is_dir():
        return [], f"no existe {kn}"
    for md in sorted(kn.glob("*.md")):
        for line in md.read_text(encoding="utf-8", errors="ignore").splitlines():
            if len(drafts) >= limit:
                break
            symbols = [s.split(".")[-1] for s in cit.BACKTICK_SYMBOL_RE.findall(line)]
            cites = [m for m in cit.CITATION_RE.finditer(line) if m.group(2)]
            if not symbols:
                continue
            symbol = symbols[0]
            if symbol in seen or len(symbol) < 4:
                continue
            seen.add(symbol)
            if cites:
                status, matches = index.resolve(cites[0].group(1))
                if status != cit.STATUS_OK:
                    continue
                rel = index.relative(matches[0][0], matches[0][1])
                case = {"id": f"draft-location-{len(drafts) + 1}", "type": "location",
                        "input": f"¿Dónde se define `{symbol}`?", "expect": {"file": rel, "symbol": symbol},
                        "repo_commit": {matches[0][0]: git_head(roots[matches[0][0]])}}
            else:
                case = {"id": f"draft-existence-{len(drafts) + 1}", "type": "existence",
                        "input": f"¿Existe `{symbol}` en el código?", "expect": {"grep": symbol, "fixed": True, "must_say": "existe"}}
            case.update({"agent": "architecture_agent", "review": "sin revisar", "source": md.name})
            ec = EvalCase.model_validate({**case, "review": "revisado"})
            state, note = validate(ec, getattr(config, "REPOS", {}))
            case["valid_now"] = state == STATE_OK
            if note:
                case["validation_note"] = note
            drafts.append(case)
    path = cases_path(config, project)
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"cases": []}
    existing = {c.get("id") for c in data.get("cases", [])}
    new = [c for c in drafts if c["id"] not in existing]
    data.setdefault("cases", []).extend(new)
    from minka.core import metrics

    metrics.write_private(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")  # texto de pedidos: 0600
    valid = sum(1 for c in new if c["valid_now"])
    return new, f"{len(new)} borrador(es) escritos en {path} ({valid} se sostienen hoy, {len(new) - valid} no); todos 'sin revisar'"


def load_cases(project: str, config, template: bool = False) -> list[EvalCase]:
    if template:
        data = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
        return [EvalCase.model_validate(c) for c in data.get("cases", [])]
    return load_golden_set(project, Path(config.PROJECTS_DIR))
