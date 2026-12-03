"""claim_check — verificador determinista de afirmaciones de la respuesta (sin modelo).

Mira tres cosas: identificadores entre backticks, bloques de código ``` y cifras relevantes
(fechas, hex/KCV, ids largos, plazos). Cada una debe tener respaldo en el pedido, en el resultado
de los pasos previos del mismo plan o en los repos (`git grep` literal, con fallback a grep).
Lo que no lo tiene se anota en la misma línea: `⚠ sin respaldo: X, Y`. Un bloque de código bajo
un encabezado de propuesta (propuesta, recomendación, sugerencia, plan, próximos pasos, ejemplo)
o con lenguaje diff/patch se marca `(propuesto)` y no cuenta como fallo. Si la última respuesta
del agente se cortó por MAX_TOKENS, se añade una línea de aviso.

Corre por paso en el orquestador (antes de guardar el resultado) con VERIFY_CLAIMS_ENABLED. Las
citas `archivo:línea` las verifica citation_check; aquí se ignoran.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from minka.core.orchestrator.citation_check import MARK_MISSING, MARK_RANGE
from minka.core.orchestrator.response_profile import BOUNDED_NOTE
from minka.core.tools.analysis import citations as cit
from minka.core.tools.filesystem.search_tools import EXTRA_HEADER

MARK_UNSUPPORTED = "⚠ sin respaldo"
MARK_DOC = "(doc"
MARK_DOC_BLOCK = "_(doc)_"
MARK_PROPOSED = "_(propuesto)_"
MARK_TRUNCATED = "_⚠ Respuesta cortada por tope de tokens (MAX_TOKENS)._"
MARK_INFERRED = "(inferido sin herramienta"
MARK_RUNTIME = "(depende de runtime)"
MARK_INCONSISTENT = "⚠ inconsistente con la corrida anterior"
MARK_NO_SOURCE = "⚠ sin fuente"  # duración/plazo que no está en los repos ni en el knowledge
MARK_DOC_ONLY = "(solo knowledge"  # duración que solo aparece en knowledge/extracted|learning
MARK_DOC_RISK = "(doc: risk_catalog.md)"
MARK_RISK_MISSING = "⚠ id inexistente en el catálogo"
MARK_STALE = "(entrada del {date}; verifica en el código)"
MARK_DOC_CONTEXT = "(doc: {source})"  # session_log / decisions_log, entrada reciente
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ENTRY_DATE_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2})\b")
_FIELD_DATE_RE = re.compile(r"^\*\*Fecha:\*\*\s*(\d{4}-\d{2}-\d{2})\b")
CONTEXT_FILES = ("team/session_log.md", "team/decisions_log.md")
_REUNION_RE = re.compile(r"reuni[oó]n", re.IGNORECASE)

MAX_TOKENS_CHECKED = 120  # tope de consultas a los repos por respuesta
GREP_TIMEOUT = 10
BLOCK_MIN_SUPPORT = 0.6  # fracción de identificadores del bloque que debe tener respaldo

_FENCE_RE = re.compile(r"^\s*(```|~~~)\s*([\w+-]*)")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*)")
_PROPOSED_RE = re.compile(
    r"propuest|recomend|sugeren|sugerid|siguientes? pasos?|pr[oó]ximos? pasos?|\bplan\b|ejemplo|"
    r"c[oó]mo (deber[ií]a|podr[ií]a)|refactor|a implementar",
    re.IGNORECASE,
)
_PROPOSED_LANGS = ("diff", "patch")
_BACKTICK_RE = re.compile(r"`([^`\n]{3,120})`")
# Cadenas armadas en ejecución: placeholders de formato o plantillas; no son hallazgos del código.
_RUNTIME_RE = re.compile(r"%[sdvq]|\$\{\w+\}|\{\w+\}|<\w+>\|<\w+>|Sprintf\(")
_IDENT_SHAPE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:[.:/-][A-Za-z0-9_]+)*(?:\(\))?$")
_WORD_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b")
_KEYWORDS = frozenset(
    "func return if else for range package import type struct interface error string int int64 "
    "bool nil true false var const map chan go defer switch case default break continue select "
    "def class None True False self print lambda with as pass raise try except finally import from "
    "while elif yield async await public private static void new this null let function export "
    "fmt err ctx context log len cap make append errors strings time json http".split()
)
# Duraciones tal como las escribe el código (Go): `N * time.Second`, `time.Duration(N) * time.Minute`,
# `ExpiresIn: N`, `"expires_in": N`, `RefreshExpiresIn: N` (estos tres en segundos). Sin `\b`: git grep
# usa ERE del sistema y se busca con -w; `[[:space:]]` por portabilidad (macOS/Linux).
_DURATION_TOKEN_RE = re.compile(r"^(\d+)\s*([a-záéíóúñ]+)$", re.IGNORECASE)
_DURATION_UNITS = {
    "ms": "Millisecond", "s": "Second", "seg": "Second", "segundo": "Second", "segundos": "Second",
    "m": "Minute", "min": "Minute", "minuto": "Minute", "minutos": "Minute",
    "h": "Hour", "hora": "Hour", "horas": "Hour",
}


def duration_code_patterns(token: str) -> list[str]:
    """Patrones ERE (para `git grep -E -w`) con los que el código escribe la duración `token`; [] si el
    token no es entero+unidad conocida (días, semanas, decimales: solo literal)."""
    m = _DURATION_TOKEN_RE.match(token.strip())
    if not m:
        return []
    n, unit = m.group(1), _DURATION_UNITS.get(m.group(2).lower())
    if unit is None:
        return []
    sp = "[[:space:]]*"
    out = [rf"{n}{sp}\*{sp}time\.{unit}", rf"time\.Duration\({n}\){sp}\*{sp}time\.{unit}"]
    if unit == "Second":
        out += [rf"ExpiresIn:{sp}{n}", rf"\"expires_in\":{sp}{n}", rf"RefreshExpiresIn:{sp}{n}"]
    return out


_NUMBER_RES = (
    ("fecha", re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b")),
    ("kcv", re.compile(r"\bKCV\b\s*[:=]?\s*`?([0-9A-Fa-f]{4,6})\b", re.IGNORECASE)),
    ("hex", re.compile(r"\b(?=[0-9A-Fa-f]*[A-Fa-f])(?=[0-9A-Fa-f]*\d)[0-9A-Fa-f]{6,}\b")),
    ("id", re.compile(r"\b\d{6,}\b")),
    # Duraciones: "300 s", "1800 s", "5 min", "2.5 h", "30s", "5m", "1h", "3 días", "2 semanas".
    (
        "plazo",
        re.compile(
            r"\b\d+(?:\.\d+)?\s*(?:s|seg|segundos?|ms|min|minutos?|h|horas?|d[ií]as?|semanas?|meses|a[ñn]os?)\b"
            r"|\b\d+[smh]\b",
            re.IGNORECASE,
        ),
    ),
)
# Marcas que añade este verificador al final de la línea, marcas de citation_check y notas de pantalla
# del orquestador ("Búsqueda sobre", "respuesta acotada") y de search_tools ("[fuera del stack: N]");
# `strip_marks` las quita (evals quality puntúa la respuesta cruda; esto es la defensa si alguna llega).
_MARKS_RE = re.compile(
    r"\s*(?:" + "|".join(re.escape(m) for m in (MARK_NO_SOURCE, MARK_RISK_MISSING, MARK_UNSUPPORTED, MARK_INCONSISTENT))
    + r")[^\n]*|\s*\((?:solo knowledge|doc|inferido sin herramienta|depende de runtime|entrada del)[^)\n]*\)"
    + r"|\s*⚠ símbolo (?:a \d+ líneas|no está en el archivo)"
    + r"|\s*(?:" + "|".join(re.escape(m) for m in (MARK_MISSING, MARK_RANGE)) + r")"
    + r"|\s*_?Búsqueda sobre:[^\n]*"
    + r"|\s*" + re.escape(BOUNDED_NOTE)
    + r"|\s*" + re.escape(EXTRA_HEADER).replace(re.escape("{n}"), r"\d+")
)


def strip_marks(text: str) -> str:
    """Texto sin las anotaciones del verificador (para puntuar evals igual que sin verificador)."""
    return _MARKS_RE.sub("", text or "")


@dataclass
class ClaimResult:
    text: str
    identifiers_checked: int = 0
    identifiers_unsupported: int = 0
    numbers_checked: int = 0
    numbers_unsupported: int = 0
    blocks_checked: int = 0
    blocks_unsupported: int = 0
    blocks_proposed: int = 0
    truncated: bool = False
    doc_supported: int = 0  # respaldados solo por el knowledge del proyecto
    decisions_checked: int = 0  # referencias ADR-nnn (con o sin fecha) comprobadas
    decisions_unsupported: int = 0
    tools_named: int = 0  # nombres de herramientas en la respuesta (no se buscan en los repos)
    claims_inferred: int = 0  # herramienta nombrada que el agente no ejecutó en este paso
    runtime_strings: int = 0  # cadenas con placeholders: "depende de runtime", no hallazgo
    claims_inconsistent: int = 0  # misma cita que una corrida anterior, valores distintos
    risks_checked: int = 0  # ids R-nn contra el risk_catalog.md del proyecto
    risks_unsupported: int = 0
    durations_checked: int = 0  # plazos/duraciones: código, solo knowledge o sin fuente
    durations_doc_only: int = 0
    durations_unsupported: int = 0
    context_dates: int = 0  # fechas/ADR respaldados por session_log o decisions_log
    context_stale: int = 0  # de esos, con más de CONTEXT_STALE_DAYS
    unsupported_tokens: list[str] = field(default_factory=list)
    # Nombres distintos sin respaldo (sin `()`): identifiers_unsupported es su tamaño, no las menciones.
    unsupported_identifiers: list[str] = field(default_factory=list)

    @property
    def checked(self) -> int:
        return self.identifiers_checked + self.numbers_checked + self.blocks_checked

    @property
    def unsupported(self) -> int:
        return self.identifiers_unsupported + self.numbers_unsupported + self.blocks_unsupported


SUPPORT_PREV, SUPPORT_REPO, SUPPORT_DOC = "prev", "repo", "doc"


class Evidence:
    """Respaldo: pedido + pasos previos, grep literal en los repos (exacto y luego sin
    distinguir mayúsculas: `workingKey` cuenta si el código tiene `WorkingKey`) y, en último
    lugar, el knowledge del proyecto (extracted + learning), que se marca "(doc)"."""

    def __init__(self, index: cit.RepoIndex | None, previous: list[str], docs: "str | list[tuple[str, int, str]]" = ""):
        self.roots = list(index.roots.values()) if index is not None else []
        self.previous = "\n".join(p for p in previous if p)
        # docs: lista (archivo relativo al knowledge, línea, texto); un str (tests) se parte en líneas.
        if isinstance(docs, str):
            self.docs = [("knowledge", i, line) for i, line in enumerate(docs.splitlines(), 1)] if docs else []
        else:
            self.docs = list(docs or [])
        self.docs_lower = "\n".join(line.lower() for _, _, line in self.docs)
        self.doc_where: dict[str, str] = {}  # token → "archivo:línea" de su primera aparición
        self._cache: dict[str, str | None] = {}
        self.lookups = 0

    def support(self, token: str) -> str | None:
        """SUPPORT_PREV / SUPPORT_REPO / SUPPORT_DOC, o None si nada lo respalda."""
        if token in self.previous:
            return SUPPORT_PREV
        if token in self._cache:
            return self._cache[token]
        if self.lookups >= MAX_TOKENS_CHECKED:
            return SUPPORT_PREV  # tope alcanzado: no se marca lo que no se pudo comprobar
        self.lookups += 1
        kind = None
        if any(_grep_repo(root, token) for root in self.roots):
            kind = SUPPORT_REPO
        elif any(_grep_repo(root, token, ignore_case=True) for root in self.roots):
            kind = SUPPORT_REPO
        elif token.lower() in self.docs_lower:
            kind = SUPPORT_DOC
            low = token.lower()
            for path, n, line in self.docs:
                if low in line.lower():
                    self.doc_where[token] = f"{path}:{n}"
                    break
        self._cache[token] = kind
        return kind

    def supports(self, token: str) -> bool:
        return self.support(token) is not None

    def support_duration(self, token: str) -> str | None:
        """Como `support`, pero una duración también es "(código)" si aparece en alguna de sus formas de
        código (`duration_code_patterns`) en los repos, tests incluidos. El código gana al knowledge."""
        kind = self.support(token)
        if kind in (SUPPORT_PREV, SUPPORT_REPO) or not self.roots:
            return kind
        key = f"plazo:{token}"
        if key in self._cache:
            return self._cache[key]
        patterns = duration_code_patterns(token)
        if patterns and self.lookups < MAX_TOKENS_CHECKED:
            self.lookups += 1
            if any(_grep_repo_regex(root, patterns) for root in self.roots):
                kind = SUPPORT_REPO
        self._cache[key] = kind
        return kind


def _grep_repo(root: Path, token: str, ignore_case: bool = False) -> bool:
    flag = ["-i"] if ignore_case else []
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "grep", "-l", "-F", "-I", *flag, "-e", token, "--", "."],
            capture_output=True, text=True, timeout=GREP_TIMEOUT,
        )
        if proc.returncode in (0, 1):
            return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc = subprocess.run(
            ["grep", "-rIlF", *flag, "--exclude-dir=.git", "--exclude-dir=vendor", "--exclude-dir=node_modules",
             "-e", token, "--", str(root)],
            capture_output=True, text=True, timeout=GREP_TIMEOUT,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _grep_repo_regex(root: Path, patterns: list[str]) -> bool:
    """¿Alguno de los patrones ERE (palabra completa) aparece en el repo? git grep y luego grep -r."""
    flags = [f for p in patterns for f in ("-e", p)]
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "grep", "-l", "-E", "-w", "-I", *flags, "--", "."],
            capture_output=True, text=True, timeout=GREP_TIMEOUT,
        )
        if proc.returncode in (0, 1):
            return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc = subprocess.run(
            ["grep", "-rIlEw", "--exclude-dir=.git", "--exclude-dir=vendor", "--exclude-dir=node_modules",
             *flags, "--", str(root)],
            capture_output=True, text=True, timeout=GREP_TIMEOUT,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def load_project_docs(
    knowledge_dir: Path | None, subdirs: tuple[str, ...] = ("extracted", "learning")
) -> list[tuple[str, int, str]]:
    """Líneas (archivo relativo al knowledge, nº de línea, texto) de los .md de
    knowledge/<extracted|learning>; [] si no hay. Solo lectura."""
    if knowledge_dir is None:
        return []
    out: list[tuple[str, int, str]] = []
    for sub in subdirs:
        base = Path(knowledge_dir) / sub
        if not base.is_dir():
            continue
        for f in sorted(base.rglob("*.md")):
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = f.relative_to(knowledge_dir).as_posix()
            out.extend((rel, i, line) for i, line in enumerate(text.splitlines(), 1))
    return out


def load_context_dates(knowledge_dir: Path | None) -> dict[str, str]:
    """{fecha ISO: "session_log"|"decisions_log"} de las entradas `## YYYY-MM-DD` y `**Fecha:**` de
    knowledge/team/. SOLO evidencia del verificador: no se inyecta al modelo ni al knowledge."""
    out: dict[str, str] = {}
    if knowledge_dir is None:
        return out
    for rel in CONTEXT_FILES:
        f = Path(knowledge_dir) / rel
        if not f.is_file():
            continue
        source = f.stem
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for line in text.splitlines():
            m = _ENTRY_DATE_RE.match(line) or _FIELD_DATE_RE.match(line.strip())
            if m:
                out.setdefault(m.group(1), source)
    return out


def _stale(date_iso: str, today: str) -> bool | None:
    """True si la fecha tiene más de CONTEXT_STALE_DAYS respecto a `today`; None si no se puede comparar."""
    try:
        from minka.config_loader import config

        limit = int(getattr(config, "CONTEXT_STALE_DAYS", 30))
        return (date.fromisoformat(today) - date.fromisoformat(date_iso)).days > limit
    except (ValueError, TypeError):
        return None


def load_risk_ids(knowledge_dir: Path | None) -> set[str] | None:
    """Ids R-nn de los risk_catalog.md bajo knowledge/; None si el proyecto no tiene catálogo
    (entonces no se marca nada)."""
    if knowledge_dir is None or not Path(knowledge_dir).is_dir():
        return None
    ids: set[str] = set()
    found = False
    for catalog in sorted(Path(knowledge_dir).rglob(cit.RISK_CATALOG_NAME)):
        found = True
        try:
            ids.update(cit.RISK_ID_RE.findall(catalog.read_text(encoding="utf-8", errors="ignore")))
        except OSError:
            continue
    return ids if found else None


def _looks_like_identifier(token: str, tool_names: frozenset[str] = frozenset()) -> bool:
    if token.rstrip("()") in tool_names:
        return False  # nombre de una herramienta del motor, no del código del proyecto
    if not _IDENT_SHAPE_RE.match(token) or cit.CITATION_RE.fullmatch(token.rstrip("()")):
        return False
    core = token.rstrip("()")
    return "_" in core or "." in core or "/" in core or token.endswith("()") or bool(
        re.search(r"[a-z][A-Z]", core)
    )


def _block_identifiers(code: str) -> set[str]:
    out = set()
    for word in _WORD_RE.findall(code):
        if word in _KEYWORDS or word.lower() in _KEYWORDS:
            continue
        if "_" in word or re.search(r"[a-z][A-Z]", word):
            out.add(word)
    return out


def _numbers_with_kind(line: str, today: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for kind, rx in _NUMBER_RES:
        for m in rx.finditer(line):
            token = m.group(1) if kind == "kcv" else m.group(0)
            if kind == "fecha" and token == today:
                continue
            if token in seen:
                continue
            seen.add(token)
            found.append((kind, token))
    return found


def _numbers_in(line: str, today: str) -> list[str]:
    return [token for _, token in _numbers_with_kind(line, today)]


def verify(
    text: str,
    index: cit.RepoIndex | None,
    previous: list[str] | None = None,
    truncated: bool = False,
    today: str | None = None,
    docs: str = "",
    decisions: dict[str, str | None] | None = None,
    tool_names: frozenset[str] | None = None,
    tools_used: set[str] | None = None,
    consistency: "ConsistencyMemory | None" = None,
    question: str | None = None,
    risk_ids: set[str] | None = None,
    run_id: str | None = None,
    context_dates: dict[str, str] | None = None,
) -> ClaimResult:
    """Texto anotado + contadores. Sin texto devuelve el mismo texto. `decisions`: id → fecha del
    historial del proyecto. `tool_names`: nombres de tools del motor (no se verifican en repos);
    `tools_used`: las que el agente ejecutó en este paso (las demás nombradas → "inferido sin
    herramienta"). `consistency` + `question`: memoria de sesión de citas → valores por pregunta."""
    result = ClaimResult(text or "", truncated=truncated)
    if not text:
        return result
    evidence = Evidence(index, previous or [], docs)
    evidence.decisions = decisions or {}
    evidence.tool_names = tool_names or frozenset()
    evidence.tools_used = tools_used
    evidence.risk_ids = risk_ids
    # Fechas del contexto del proyecto: session_log/decisions_log (índice) más las de los ADR conocidos.
    evidence.context_dates = dict(context_dates or {})
    for adr_date in (decisions or {}).values():
        if adr_date:
            evidence.context_dates.setdefault(adr_date, "decisions_log")
    today = today or date.today().isoformat()
    evidence.today = today
    lines = text.split("\n")
    out: list[str] = []
    in_fence = False
    fence_lang = ""
    block: list[str] = []
    heading = ""
    proposed_section = False
    for line in lines:
        fence = _FENCE_RE.match(line)
        if fence and not in_fence:
            in_fence, fence_lang, block = True, fence.group(2).lower(), []
            out.append(line)
            continue
        if fence and in_fence:
            in_fence = False
            out.append(line)
            mark = _check_block(block, fence_lang, proposed_section, evidence, result)
            if mark:
                out.append(mark)
            continue
        if in_fence:
            block.append(line)
            out.append(line)
            continue
        h = _HEADING_RE.match(line)
        if h:
            heading = h.group(1)
            proposed_section = bool(_PROPOSED_RE.search(heading))
        if proposed_section:
            out.append(line)
        else:
            annotated = _annotate_decisions(_annotate_line(line, evidence, result, today), evidence, result)
            out.append(_annotate_risks(annotated, evidence, result))
    if truncated:
        out.append("")
        out.append(MARK_TRUNCATED)
    if consistency is not None and question:
        out = consistency.check_and_record(question, out, result, run_id=run_id)
    result.text = "\n".join(out)
    return result


class ConsistencyMemory:
    """Por pregunta normalizada: cita archivo:línea → identificadores y cifras de esa línea.
    Solo en memoria de la sesión (nunca en disco); /clear la vacía."""

    def __init__(self) -> None:
        self._seen: dict[str, dict[str, frozenset[str]]] = {}
        self._run_of: dict[str, str | None] = {}  # pregunta → run_id de la última corrida registrada

    @staticmethod
    def normalize(question: str) -> str:
        import unicodedata

        q = unicodedata.normalize("NFKD", question or "")
        q = "".join(c for c in q if not unicodedata.combining(c)).lower()
        return " ".join(re.findall(r"[a-z0-9]+", q))

    @staticmethod
    def values_by_citation(lines: list[str]) -> dict[str, frozenset[str]]:
        out: dict[str, frozenset[str]] = {}
        for line in lines:
            if line.startswith(MARK_UNSUPPORTED) or line.startswith(MARK_INCONSISTENT):
                continue
            cites = [m.group(0) for m in cit.CITATION_RE.finditer(line) if m.group(2)]
            if not cites:
                continue
            clean = cit.CITATION_RE.sub(" ", line)
            clean = re.sub(r"\((doc|inferido|depende)[^)]*\)|⚠[^\n]*", " ", clean)
            values = set(t.strip() for t in _BACKTICK_RE.findall(clean) if _IDENT_SHAPE_RE.match(t.strip()))
            values |= set(_numbers_in(_BACKTICK_RE.sub(" ", clean), today=""))
            for c in cites:
                out[c] = frozenset(values) | out.get(c, frozenset())
        return out

    def check_and_record(
        self, question: str, lines: list[str], result: ClaimResult, run_id: str | None = None
    ) -> list[str]:
        """Compara con lo registrado por una corrida ANTERIOR de la misma pregunta. Los pasos de
        un mismo plan (mismo run_id) solo se acumulan: no son "la corrida anterior"."""
        key = self.normalize(question)
        current = self.values_by_citation(lines)
        previous = self._seen.get(key)
        same_run = run_id is not None and self._run_of.get(key) == run_id
        if previous and not same_run:
            out = []
            for line in lines:
                cites = [m.group(0) for m in cit.CITATION_RE.finditer(line) if m.group(2)]
                bad = [c for c in cites if c in previous and previous[c] and current.get(c) and current[c] != previous[c]]
                if bad and MARK_INCONSISTENT not in line:
                    result.claims_inconsistent += len(bad)
                    line = f"{line.rstrip()} {MARK_INCONSISTENT}"
                out.append(line)
            lines = out
        merged = dict(previous or {})
        merged.update(current)
        self._seen[key] = merged
        self._run_of[key] = run_id
        return lines

    def clear(self) -> None:
        self._seen.clear()
        self._run_of.clear()


def _check_block(block: list[str], lang: str, proposed: bool, evidence: Evidence, result: ClaimResult) -> str | None:
    idents = _block_identifiers("\n".join(block))
    if not idents:
        return None
    if proposed or lang in _PROPOSED_LANGS:
        result.blocks_proposed += 1
        return MARK_PROPOSED
    result.blocks_checked += 1
    kinds = {t: evidence.support(t) for t in idents}
    missing = sorted(t for t, k in kinds.items() if k is None)
    if len(idents) - len(missing) >= BLOCK_MIN_SUPPORT * len(idents):
        if any(k == SUPPORT_DOC for k in kinds.values()):
            result.doc_supported += 1
            return MARK_DOC_BLOCK
        return None
    result.blocks_unsupported += 1
    result.unsupported_tokens.extend(missing)
    shown = ", ".join(missing[:5]) + (", …" if len(missing) > 5 else "")
    return f"{MARK_UNSUPPORTED}: {len(missing)} de {len(idents)} identificadores no aparecen en los repos ni en el resultado previo ({shown})"


_ADR_REF_RE = re.compile(r"\b(ADR-\d{2,3})\b(?:\s*\((20\d{2}-\d{2}-\d{2})[^)]*\))?")
MARK_DOC_DECISION = "(doc: decisions_log.md)"


def _annotate_decisions(line: str, evidence: Evidence, result: ClaimResult) -> str:
    """Referencias a decisiones: id (y fecha, si viene) contra el decisions_log del proyecto."""
    refs = _ADR_REF_RE.findall(line)
    if not refs or MARK_DOC_DECISION in line:
        return line
    known: dict[str, str | None] = getattr(evidence, "decisions", {}) or {}
    missing: list[str] = []
    found = 0
    for adr, ref_date in refs:
        result.decisions_checked += 1
        if adr in known and (not ref_date or known[adr] in (None, ref_date)):
            found += 1
        else:
            missing.append(f"{adr} ({ref_date})" if ref_date else adr)
    out = line.rstrip()
    if found:
        out = f"{out} {MARK_DOC_DECISION}"
        today = getattr(evidence, "today", None) or date.today().isoformat()
        for adr, ref_date in refs:
            adr_date = known.get(adr)
            if adr in known and adr_date and _stale(adr_date, today) and MARK_STALE.format(date=adr_date) not in out:
                result.context_stale += 1
                out = f"{out} {MARK_STALE.format(date=adr_date)}"
    if missing:
        result.decisions_unsupported += len(missing)
        result.unsupported_tokens.extend(missing)
        out = f"{out} {MARK_UNSUPPORTED}: {', '.join(dict.fromkeys(missing))}"
    return out


def _annotate_risks(line: str, evidence: Evidence, result: ClaimResult) -> str:
    """Ids R-nn contra el risk_catalog.md del proyecto (si el proyecto tiene catálogo)."""
    known: set[str] | None = getattr(evidence, "risk_ids", None)
    if known is None or MARK_DOC_RISK in line or MARK_RISK_MISSING in line:
        return line
    ids = list(dict.fromkeys(cit.RISK_ID_RE.findall(line)))
    if not ids:
        return line
    result.risks_checked += len(ids)
    missing = [r for r in ids if r not in known]
    out = line.rstrip()
    if len(missing) < len(ids):
        out = f"{out} {MARK_DOC_RISK}"
    if missing:
        result.risks_unsupported += len(missing)
        result.unsupported_tokens.extend(missing)
        out = f"{out} {MARK_RISK_MISSING}: {', '.join(missing)}"
    return out


def _annotate_line(line: str, evidence: Evidence, result: ClaimResult, today: str) -> str:
    if MARK_UNSUPPORTED in line or MARK_NO_SOURCE in line:
        return line
    missing: list[str] = []
    doc_only: list[str] = []
    inferred: list[str] = []
    runtime: list[str] = []
    tool_names: frozenset[str] = getattr(evidence, "tool_names", frozenset())
    tools_used = getattr(evidence, "tools_used", None)
    for raw in _BACKTICK_RE.findall(line):
        token = raw.strip()
        core_name = token.rstrip("()")
        if core_name in tool_names:
            result.tools_named += 1
            if tools_used is not None and core_name not in tools_used:
                inferred.append(core_name)
            continue
        if _RUNTIME_RE.search(token):
            result.runtime_strings += 1
            runtime.append(token)
            continue
        if not _looks_like_identifier(token, tool_names):
            continue
        result.identifiers_checked += 1
        core = token.rstrip("()")
        # `pkg.Func` cuenta si existe el nombre final (el código rara vez repite el prefijo).
        tail = re.split(r"[./:]", core)[-1]
        kind = evidence.support(core) or (evidence.support(tail) if tail != core else None)
        if kind is None:
            if core not in result.unsupported_identifiers:
                result.unsupported_identifiers.append(core)
            result.identifiers_unsupported = len(result.unsupported_identifiers)
            missing.append(token)
        elif kind == SUPPORT_DOC:
            doc_only.append(token)
    masked = _BACKTICK_RE.sub(lambda m: " " * len(m.group(0)), line)
    # `ADR-nnn (fecha)` lo comprueba _annotate_decisions con id y fecha: su fecha no se cuenta aquí.
    masked = _ADR_REF_RE.sub(lambda m: " " * len(m.group(0)), masked)
    no_source: list[str] = []  # duraciones sin fuente
    doc_durations: list[str] = []  # duraciones solo en knowledge, con archivo:línea
    context_marks: list[str] = []  # fechas del session_log/decisions_log (recientes o viejas)
    skip_durations = bool(_REUNION_RE.search(line))  # "la reunión de 30 min" no es un plazo del código
    for number_kind, token in _numbers_with_kind(masked, today):
        if number_kind == "plazo":
            if skip_durations:
                continue
            result.durations_checked += 1
            kind = evidence.support_duration(token)
            if kind is None:
                result.numbers_checked += 1
                result.numbers_unsupported += 1
                result.durations_unsupported += 1
                no_source.append(token)
            elif kind == SUPPORT_DOC:
                result.numbers_checked += 1
                result.durations_doc_only += 1
                doc_durations.append(f"{token} → {evidence.doc_where.get(token, 'knowledge')}")
            else:
                result.numbers_checked += 1  # (código): sin marca
            continue
        result.numbers_checked += 1
        if number_kind == "fecha" and token in getattr(evidence, "context_dates", {}):
            # Fecha de una entrada del session_log/decisions_log: respaldada por el contexto del
            # proyecto (antes salía "sin respaldo"); si es vieja, pide verificar en el código.
            result.context_dates += 1
            if _stale(token, today):
                result.context_stale += 1
                context_marks.append(MARK_STALE.format(date=token))
            else:
                context_marks.append(MARK_DOC_CONTEXT.format(source=evidence.context_dates[token]))
            continue
        kind = evidence.support(token)
        if kind is None:
            result.numbers_unsupported += 1
            missing.append(token)
        elif kind == SUPPORT_DOC:
            doc_only.append(token)
    if not (missing or doc_only or inferred or runtime or no_source or doc_durations or context_marks):
        return line
    out = line.rstrip()
    for mark in dict.fromkeys(context_marks):
        if mark not in out:
            out = f"{out} {mark}"
    if doc_durations:
        out = f"{out} {MARK_DOC_ONLY}: {'; '.join(dict.fromkeys(doc_durations))})"
    if no_source:
        result.unsupported_tokens.extend(no_source)
        out = f"{out} {MARK_NO_SOURCE}: {', '.join(dict.fromkeys(no_source))}"
    if runtime:
        out = f"{out} {MARK_RUNTIME}"
    if inferred:
        result.claims_inferred += len(inferred)
        out = f"{out} {MARK_INFERRED}: {', '.join(dict.fromkeys(inferred))})"
    if doc_only:
        result.doc_supported += len(doc_only)
        out = f"{out} {MARK_DOC}: {', '.join(dict.fromkeys(doc_only))})"
    if missing:
        result.unsupported_tokens.extend(missing)
        out = f"{out} {MARK_UNSUPPORTED}: {', '.join(dict.fromkeys(missing))}"
    return out
