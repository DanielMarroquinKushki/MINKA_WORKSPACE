"""coverage_check — "declarado sin leer": citas `archivo:línea` de la respuesta a archivos que el agente no
vio en la corrida. Post-respuesta y determinista: no toca prompts, schemas ni el texto (prompt_hash intacto).

Rutas VISTAS en un paso (solo en memoria, nunca a disco): los argumentos `path` de `read_file` y `grep_code`
(ya resueltos a la ruta real) y toda ruta con extensión del stack que aparezca en el RESULTADO de cualquier
tool (grep, listados, búsqueda semántica…). Una cita cuenta como "sin leer" si su archivo se resuelve a un
repo de REPOS y no está entre las vistas. Lo que no se resuelve (knowledge, rutas inexistentes) no cuenta.

Salida: `claims_unread` en el registro, el agregado y `minka stats`, y la línea tenue "declarado sin leer: N"
(sin ⚠) solo si N > 0. Heurístico: una ruta vista en un listado cuenta como vista aunque no se haya abierto;
no hay "leído sin usar" ni relanzado del agente.
"""

from __future__ import annotations

import re
from pathlib import Path

from minka.core.orchestrator.citation_check import _FENCE_RE, _QUOTED_RE
from minka.core.orchestrator.claim_check import strip_marks
from minka.core.tools.analysis import citations as cit

PATH_TOOLS = ("read_file", "grep_code")
MAX_SEEN = 20_000  # tope de rutas distintas por paso (memoria)
_RESULT_SCAN_CHARS = 400_000

_EXT = "|".join(cit.CITED_EXTENSIONS)
# Como cit.CITATION_RE pero admite la barra inicial: los resultados de grep traen rutas absolutas.
_PATH_RE = re.compile(rf"(/?(?:[\w.-]+/)*[\w.-]+\.(?:{_EXT}))\b")


class SeenPaths:
    """Rutas vistas durante UN run de un agente (cadenas crudas; se resuelven al contar)."""

    def __init__(self) -> None:
        self.raw: set[str] = set()

    def add_args(self, tool: str, kwargs: dict) -> None:
        if tool not in PATH_TOOLS or len(self.raw) >= MAX_SEEN:
            return
        path = kwargs.get("path")
        if isinstance(path, str) and path:
            self.raw.add(path)

    def add_result(self, text: str) -> None:
        if not text or len(self.raw) >= MAX_SEEN:
            return
        for m in _PATH_RE.finditer(text[:_RESULT_SCAN_CHARS]):
            self.raw.add(m.group(1))
            if len(self.raw) >= MAX_SEEN:
                return


def resolve_seen(raw: set[str], index: cit.RepoIndex | None) -> set[Path]:
    """Rutas vistas → archivos reales dentro de REPOS. Absolutas: directo; relativas: `RepoIndex.resolve`
    (una cita ambigua suma todos sus candidatos: ante la duda, se da por vista)."""
    out: set[Path] = set()
    if index is None or index.empty:
        return out
    for token in raw:
        if token.startswith("/") or token.startswith("~"):
            try:
                real = Path(token).expanduser().resolve()
            except (OSError, RuntimeError):
                continue
            if real.is_file() and index.contains(real):
                out.add(real)
            continue
        status, matches = index.resolve(token)
        if status in (cit.STATUS_OK, cit.STATUS_AMBIGUOUS):
            out.update(real for _, real in matches)
    return out


def cited_files(text: str, index: cit.RepoIndex | None) -> list[Path]:
    """Archivo real de cada cita de la respuesta que se resuelve en REPOS (una entrada por cita; fuera de
    bloques ``` y de literales entre comillas). Lo que no se resuelve no entra."""
    out: list[Path] = []
    if not text or index is None or index.empty:
        return out
    cache: dict[str, Path | None] = {}
    in_fence = False
    for line in strip_marks(text).split("\n"):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        masked = _QUOTED_RE.sub(lambda m: " " * len(m.group(0)), line)
        for m in cit.CITATION_RE.finditer(masked):
            path = m.group(1)
            if path not in cache:
                status, matches = index.resolve(path)
                cache[path] = matches[0][1] if status == cit.STATUS_OK and matches else None
            if cache[path] is not None:
                out.append(cache[path])
    return out


def count_unread(result: str, seen: SeenPaths | None, index: cit.RepoIndex | None) -> int:
    """Citas de `result` cuyo archivo (resuelto en REPOS) no está entre las rutas vistas. Sin registro de
    rutas (agente sin `seen_paths`) no se cuenta nada."""
    if seen is None or not result:
        return 0
    cited = cited_files(result, index)
    if not cited:
        return 0
    known = resolve_seen(seen.raw, index)
    return sum(1 for real in cited if real not in known)
