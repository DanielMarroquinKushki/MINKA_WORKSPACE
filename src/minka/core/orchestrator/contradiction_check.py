"""contradiction_check — contradicciones entre pasos de un mismo plan. Post-respuesta y determinista:
no toca prompts, schemas ni el texto mostrado (prompt_hash intacto). Solo cuenta.

(a) Un paso niega ("no existe", "no hay", "no se encontró"…) un símbolo en backticks que un paso
    anterior citó en una línea `archivo:línea` cuyo texto fuente contiene ese símbolo.
(b) La misma cita `archivo:línea` aparece en dos pasos con cifras distintas (variante intra-run de
    `ConsistencyMemory`, que a propósito ignora los pasos de un mismo run).

Salida: `claims_contradictory` en el registro de la corrida y la línea tenue "contradicciones entre
pasos: N" (sin ⚠) solo si N > 0. Ruido no medido: 10 de 371 corridas guardadas tienen plan de 2+ pasos.
"""

from __future__ import annotations

import re
from pathlib import Path

from minka.core.orchestrator.claim_check import ConsistencyMemory, strip_marks
from minka.core.tools.analysis import citations as cit

NEGATION_RE = re.compile(
    r"\bno (?:existe|hay|se encontr\w*|encontr\w*|aparece|est[aá]|se llama|se usa|se define|se implementa)\b",
    re.IGNORECASE,
)
_NUMBER_VALUE_RE = re.compile(r"^\d")


def cited_symbols(text: str, index: cit.RepoIndex | None) -> set[str]:
    """Símbolos en backticks de líneas con cita `archivo:línea` cuyo texto fuente (la línea o el rango
    citado) los contiene. Sin repos resolubles → set vacío."""
    out: set[str] = set()
    if index is None or index.empty:
        return out
    cache: dict[Path, list[str]] = {}
    for line in strip_marks(text).split("\n"):
        cites = [m for m in cit.CITATION_RE.finditer(line) if m.group(2)]
        if not cites:
            continue
        symbols = cit.symbols_for_citation(line)
        if not symbols:
            continue
        for m in cites:
            status, matches = index.resolve(m.group(1))
            if status != cit.STATUS_OK or not matches:
                continue
            real = matches[0][1]
            if real not in cache:
                try:
                    cache[real] = real.read_text(encoding="utf-8", errors="ignore").splitlines()
                except OSError:
                    cache[real] = []
            lines = cache[real]
            start = int(m.group(2))
            end = int(m.group(3)) if m.group(3) else start
            window = "\n".join(lines[max(0, start - 1) : min(len(lines), end)])
            for s in symbols:
                if re.search(rf"\b{re.escape(s)}\b", window):
                    out.add(s)
    return out


_CLAUSE_SPLIT_RE = re.compile(r"[;:.]\s|\s[—–]\s")


def negated_symbols(text: str) -> set[str]:
    """Símbolos en backticks de la MISMA cláusula que la negación (se parte por `;`, `:`, `.` y rayas):
    en "`A` no existe; la lectura usa `B`" solo `A` queda negado."""
    out: set[str] = set()
    for line in strip_marks(text).split("\n"):
        for clause in _CLAUSE_SPLIT_RE.split(line):
            if NEGATION_RE.search(clause):
                out.update(cit.symbols_for_citation(clause))
    return out


def numbers_by_citation(text: str) -> dict[str, frozenset[str]]:
    """cita `archivo:línea` → cifras (fechas, ids, plazos, KCV…) de esa línea; identificadores fuera."""
    values = ConsistencyMemory.values_by_citation(strip_marks(text).split("\n"))
    return {c: frozenset(v for v in vs if _NUMBER_VALUE_RE.match(v)) for c, vs in values.items()}


def count(previous: list[str], current: str, index: cit.RepoIndex | None) -> int:
    """Contradicciones del paso `current` con los pasos `previous` del mismo plan."""
    if not previous or not current:
        return 0
    n = 0
    negated = negated_symbols(current)
    if negated:
        cited: set[str] = set()
        for p in previous:
            cited |= cited_symbols(p, index)
        n += len(negated & cited)
    current_values = numbers_by_citation(current)
    if current_values:
        before: dict[str, frozenset[str]] = {}
        for p in previous:
            for c, vs in numbers_by_citation(p).items():
                before[c] = before.get(c, frozenset()) | vs
        for c, vs in current_values.items():
            prev = before.get(c)
            if prev and vs and vs != prev:
                n += 1
    return n
